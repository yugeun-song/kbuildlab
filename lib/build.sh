# Building a tree: the container a build runs in and its toolchain, then sync,
# config, build and module staging.  Sourced by bin/kbuildlab after lib/common.sh.

# ---------------------------------------------------------------- helpers
# The command prefix that runs a program in the active image with WORKDIR as
# its working directory, left in _KBL_RUN; RUN-OPTIONs go to `run` itself.
_container_run() { # _container_run WORKDIR [RUN-OPTION...]
    local c wd img p q
    c="$(kbl_container)"
    wd="$1"
    shift
    # A tree that pins IMAGE= builds in that one; everything else in $KBL_IMAGE.
    # The caller sets _KBL_ACTIVE_IMAGE because only a caller holding a tree can
    # know which, and _in_container is also called with no tree in hand.
    img="${_KBL_ACTIVE_IMAGE:-$KBL_IMAGE}"
    "$c" image inspect "$img" >/dev/null 2>&1 \
        || die "container image $img is missing. Build it: kbuildlab image"
    # Run as the host user so build artifacts aren't root-owned; HOME to a
    # writable path (mapped uid has no passwd entry).  Rootless podman already maps
    # the invoking user onto the container's root, so --user there would put the
    # build on a subuid instead and the tree would come back owned by nobody.
    # KBL_DOCKER_USER states one explicitly; KBL_DOCKER_USER="" opts out entirely.
    local -a _idopt=()
    if [[ -z "${KBL_DOCKER_USER+x}" ]]; then
        if [[ "$(basename "$c")" != podman || "$(id -u)" -eq 0 ]]; then
            _idopt=(--user "$(id -u):$(id -g)" -e HOME=/tmp)
        fi
    elif [[ -n "${KBL_DOCKER_USER}" ]]; then
        _idopt=(--user "${KBL_DOCKER_USER}" -e HOME=/tmp)
    fi
    local -a _logopt=()
    [[ "$(basename "$c")" == podman ]] && _logopt=(--log-driver=none)
    # What the container may write is what the build writes: the active tree's
    # source and data directory, and the working directory when it lies outside
    # both.  The tree's registry directory and this
    # repository (the presets) are read-only, and so is any object store the
    # source borrows through git alternates.  Each is mounted at the path it
    # resolves to and, when the caller spells it through a symlink, at that
    # spelling too, so every path handed in (-w, make arguments) names it there.
    # Only a writable mount must pass the system-directory guard.
    local -a rw=() ro=("${KBL_REPO}") mounts=() taken=()
    if [[ -n "${_KBL_ACTIVE_TREE:-}" ]]; then
        p="$(kbl_tree_src "$_KBL_ACTIVE_TREE")" || exit 1
        rw+=("$p")
        q="$(kbl_tree_data "$_KBL_ACTIVE_TREE")"
        mkdir -p "$q" && rw+=("$q")
        ro+=("$_KBL_ACTIVE_TREE")
        if [[ -r "$p/.git/objects/info/alternates" ]]; then
            while IFS= read -r q; do [[ -d "$q" ]] && ro+=("$q"); done <"$p/.git/objects/info/alternates"
        fi
    fi
    rw+=("$wd")
    # A destination the caller mounts itself (the tags view overlays the source)
    # is not mounted a second time, under either spelling.
    local -a args=("$@")
    local i
    for ((i = 0; i < ${#args[@]}; i++)); do
        [[ "${args[i]}" == -v ]] && {
            q="${args[i + 1]#*:}"
            taken+=("${q%%:*}")
        }
    done
    _kbl_covered() { # is $1 inside something already mounted?
        local m
        for m in "${taken[@]+"${taken[@]}"}"; do [[ "$1" == "$m" || "$1" == "$m"/* ]] && return 0; done
        return 1
    }
    _kbl_mount() { # _kbl_mount PATH rw|ro
        local given real d opt=""
        given="$(realpath -m -s -- "$1")"
        if [[ "$2" == rw ]]; then
            real="$(kbl_assert_mountable "$1")" || exit 1
        else
            real="$(readlink -f -- "$1" 2>/dev/null)"
            opt=":ro"
            [[ -n "$real" && "$real" != / ]] || die "'$1' does not resolve to a path that can be mounted"
        fi
        _kbl_covered "$given" && return 0
        for d in "$real" "$given"; do
            _kbl_covered "$d" && continue
            mounts+=(-v "$real:$d$opt")
            taken+=("$d")
        done
    }
    for p in "${rw[@]}"; do _kbl_mount "$p" rw; done
    for p in "${ro[@]}"; do _kbl_mount "$p" ro; done
    _KBL_RUN=("$c" run --rm --label "kbuildlab.run=${KBL_RUN_ID:-$$}" "${_logopt[@]+"${_logopt[@]}"}"
        -e KBUILD_BUILD_HOST="${KBUILD_BUILD_HOST:-kbuildlab}"
        "$@" "${_idopt[@]+"${_idopt[@]}"}" "${mounts[@]}" -w "$wd" "$img")
}

_in_container() { # _in_container WORKDIR CMD...
    local wd="$1"
    shift
    _container_run "$wd" || exit 1
    "${_KBL_RUN[@]}" "$@"
}

# The -v argument that shows SRC as an out-of-tree build needs it: an overlay
# whose upper layer, made in DIR before the mount, holds whiteouts over the
# in-tree build's .config and generated headers.  Nothing is copied up or
# removed, so it works when a file there carries a group the user namespace
# cannot map (removing it in the view fails with EOVERFLOW).
_clean_view() { # _clean_view SRC DIR
    local src="$1" dir="$2" p
    rm -rf -- "${dir:?}" && mkdir -p "$dir/upper" "$dir/work" || return 1
    for p in "$src/.config" "$src/.config.old" "$src/include/config" "$src/include/generated" \
        "$src"/arch/*/include/generated; do
        [[ -e "$p" || -L "$p" ]] || continue
        p="${p#"$src"/}"
        mkdir -p "$dir/upper/$(dirname -- "$p")" && mknod "$dir/upper/$p" c 0 0 || return 1
    done
    printf '%s\n' "$src:$src:O,upperdir=$dir/upper,workdir=$dir/work"
}

_cross() {
    case "$1" in
        arm64 | aarch64) echo "aarch64-linux-gnu-" ;;
        riscv64) echo "riscv64-linux-gnu-" ;;
        x86_64) echo "" ;;
    esac
}
_karch() { case "$1" in arm64 | aarch64) echo arm64 ;; riscv64) echo riscv ;; x86_64) echo x86_64 ;; esac; }

# Which image, and which compiler inside it, a tree builds with.
#
# Two optional tree.conf keys: IMAGE names the container image, GCC names the
# compiler version within it.  They exist because "the newest toolchain" is not
# one answer across seven kernels.  gcc-10 turned -fno-common on by default and
# a pre-5.6 kernel does not link under it; mainline tracks compilers a stable
# series was never tested against.  So the ceiling belongs to the tree, and a
# tree that has a reason to pin one says so where the rest of its build is
# described rather than in an environment variable someone has to remember.
#
# Unset means the image default -- the unversioned gcc/g++ the image symlinks.
_tree_image() {
    local v
    v="$(kbl_tree_get "$1" IMAGE)"
    printf '%s\n' "${v:-$KBL_IMAGE}"
}
_tree_gcc() { kbl_tree_get "$1" GCC; }

# A third key, LLVM, builds with clang instead, and takes kbuild's own LLVM=
# values: 1 for the image's clang, ld.lld and llvm binutils, -22 for their
# versioned names (clang-22, ld.lld-22, ...), and /usr/lib/llvm-22/bin/ for the
# ones in that directory.  A tree builds with one compiler, so LLVM and GCC
# exclude each other.  kbuild reads LLVM=0 as LLVM=1, so 0 is refused, not off.
_tree_llvm() { # _tree_llvm TREE
    local v
    v="$(kbl_tree_get "$1" LLVM)"
    # Only the letters of a path or a version: the value reaches make, which
    # would expand a $(...) in it.
    [[ -z "$v" || "$v" == 1 || "$v" =~ ^-[A-Za-z0-9._+-]+$ || "$v" =~ ^/[A-Za-z0-9._+/-]*/$ ]] \
        || die "LLVM=$v in $1/tree.conf: write LLVM=1, LLVM=-<suffix> or LLVM=/<directory>/, as kbuild takes them"
    [[ -z "$v" || -z "$(_tree_gcc "$1")" ]] \
        || die "$1/tree.conf names both GCC= and LLVM=; a tree builds with one compiler"
    printf '%s\n' "$v"
}

# The name of an LLVM tool under an LLVM value, by kbuild's rule: a directory
# is put before it, a suffix after it.
_llvm_tool() { # _llvm_tool NAME LLVM
    case "$2" in
        */) printf '%s%s\n' "$2" "$1" ;;
        -*) printf '%s%s\n' "$1" "$2" ;;
        *) printf '%s\n' "$1" ;;
    esac
}
_llvm_cc() { _llvm_tool clang "$1"; }

# An image built before the Containerfile installed lld has clang but no
# ld.lld, and kbuild then stops at "linker is not supported" without naming
# the image.  Asked once per config or build, and only of a tree with LLVM.
_llvm_tools() { # _llvm_tools TREE
    local llvm cc ld src _KBL_ACTIVE_IMAGE _KBL_ACTIVE_TREE="$1"
    llvm="$(_tree_llvm "$1")" || exit 1
    [[ -n "$llvm" ]] || return 0
    cc="$(_llvm_cc "$llvm")"
    ld="$(_llvm_tool ld.lld "$llvm")"
    src="$(kbl_tree_src "$1")" || exit 1
    _KBL_ACTIVE_IMAGE="$(_tree_image "$1")"
    _in_container "$src" sh -c 'command -v "$1" && command -v "$2"' sh "$cc" "$ld" >/dev/null \
        || die "LLVM=$llvm builds with $cc and $ld, and $_KBL_ACTIVE_IMAGE lacks one: kbuildlab image builds it anew"
}

# The make arguments that select it, one per line, or nothing when the tree
# names no version.  Only the compiler is versioned: CROSS_COMPILE still
# supplies ld/as/objcopy, which the distribution ships in one version per
# target.  HOSTCC moves with CC so the host tools that parse the kernel's own
# output (fixdep, modpost, the BTF pass) are not a generation apart from it.
#
# HOSTCC_FLAGS is appended to HOSTCC rather than set as HOSTCFLAGS, because
# overriding HOSTCFLAGS on the command line replaces the kernel's own list
# (-O2, -std=, the warning set) instead of adding to it, and a host tool built
# without those is a second difference nobody asked for.  It exists for one
# real case: a kernel older than 5.6 has tentative definitions its host tools
# cannot link under gcc-10's -fno-common default, and `-fcommon` there raises
# the whole tree by several compiler generations while leaving the kernel's own
# code generation untouched -- which is the property that makes it acceptable.
# KCFLAGS is the kernel's own append-to-KBUILD_CFLAGS variable, so a value here
# lands after everything the tree's Makefile set and wins where the two conflict.
# That is the point: it is how a flag the kernel hard-codes gets undone without
# editing the kernel.  Keep it to flags that change only debug information --
# gcc guarantees those do not change code generation -- because anything that
# changes the objects belongs in the config, where the read-back check sees it.
# One such flag needs no tree to ask for it: a kernel whose Makefile turns off
# var-tracking-assignments, as older ones did for compilers long gone, gets it
# back, since it is what lets gdb say where a local lives after optimisation.
# Whenever CONFIG_DEBUG_INFO=y is enabled in .config, kbuildlab also adds -g3
# (unless KCFLAGS already specifies another -g* debug level), so gdb receives
# DWARF macro definitions without changing code generation.
# The one exception to the rule above is also read off the Makefile: a kernel
# that never turns PIE off was written for compilers that did not default to
# it, and under one that does its arm64 modules cannot build at all
# (-mcmodel=large has no PIC form).  It gets the -fno-PIE later kernels give
# themselves, which puts back the code generation it was written for.
#
# riscv64 needs two more, or the last link steps run a 16 GB host out of memory.
# Its assembler keeps a local label for every debug string of every object, and a
# relocatable kernel is linked with --emit-relocs --discard-none, which keeps all
# of them: 69 million symbols that ld, nm and two objcopy runs at a time hold in
# memory.  --discard-locals after --discard-none leaves only the labels that a
# relocation names.  The kernel has --discard-none for an ld.lld that dropped
# those as well (7c21383f3429), which GNU ld never did.  The second one is for
# dynamic ftrace, which links the kernel with --no-relax: the relocations that
# only relaxation uses are dead weight then, and -mno-relax, which the kernel
# itself gives its modules, leaves them out.  Neither changes an instruction.
# With gcc's macro definitions the labels do a third harm: ld loses most
# references to a header's shared macros, and gdb needs ten seconds and
# gigabytes for each source file it reads.  -B makes gcc run lib/as-shim/as,
# which puts the labels right after the assembler.
#
# One make variable is read off the tree the same way.  A kernel whose
# Kbuild.include escapes '#' in .cmd files as make 4.2 wanted has every command
# read back cut short by make 4.3 and later, so each build finds every command
# changed and compiles everything again.  Later kernels fixed make-cmd with a
# $(pound); given on the command line, that definition fixes this kernel too.
#
# Under LLVM the same rules hold with clang's spelling: -g3 writes no macro
# definitions until -fdebug-macro asks for them, and clang has no
# -fvar-tracking-assignments at all (it refuses the option).
_cc_args() { # _cc_args TREE ARCH LLVM
    local g pre hf kf src mk
    g="$(_tree_gcc "$1")"
    kf="$(kbl_tree_get "$1" KCFLAGS)"
    hf="$(kbl_tree_get "$1" HOSTCC_FLAGS)"
    src="$(kbl_tree_src "$1")"
    mk="$src/Makefile"
    if grep -qx 'CONFIG_DEBUG_INFO=y' "$src/.config" 2>/dev/null; then
        if [[ ! " $kf " =~ [[:space:]]-g([0-3]|gdb[0-3]?)[[:space:]] ]]; then
            kf="-g3${kf:+ $kf}"
        fi
        if ! grep -qx 'CONFIG_DEBUG_INFO_REDUCED=y' "$src/.config"; then
            if [[ -n "$3" ]]; then
                if [[ ! " $kf " =~ [[:space:]]-f((no-)?standalone-debug|(no-)?limit-debug-info)[[:space:]] ]]; then
                    kf="$kf -fstandalone-debug"
                fi
            elif grep -q -- '-fno-var-tracking-assignments' "$mk" 2>/dev/null \
                && [[ ! " $kf " =~ [[:space:]]-f((no-)?var-tracking-assignments|no-var-tracking)[[:space:]] ]]; then
                kf="$kf -fvar-tracking-assignments"
            fi
        fi
    fi
    # Whether kbuildlab or the tree.conf asked for -g3, it means the macros too.
    if [[ -n "$3" && " $kf " =~ [[:space:]]-g(gdb)?3[[:space:]] && " $kf " != *" -fdebug-macro "* ]]; then
        kf="$kf -fdebug-macro"
    fi
    if [[ -f "$mk" ]] && ! grep -q -- '-fno-PIE' "$mk" && [[ " $kf " != *" -fno-PIE "* ]]; then
        kf="${kf:+$kf }-fno-PIE"
    fi
    if [[ "$2" == riscv64 && ! " $kf " =~ [[:space:]]-m(no-)?relax[[:space:]] ]] \
        && grep -qx 'CONFIG_DYNAMIC_FTRACE=y' "$src/.config" 2>/dev/null \
        && grep -qE '^[[:space:]]*LDFLAGS_vmlinux.*--no-relax$' "$src/arch/riscv/Makefile" 2>/dev/null; then
        kf="${kf:+$kf }-mno-relax"
    fi
    if [[ "$2" == riscv64 && -z "$3" && " $kf " =~ [[:space:]]-g(gdb)?3[[:space:]] ]]; then
        kf="$kf -B$KBL_REPO/lib/as-shim/"
    fi
    # Each key stands on its own.  HOSTCC_FLAGS in particular must not need GCC= to
    # take effect: a tree can want -fcommon on the image's own compiler without
    # naming a version, and a flag that is read, accepted and then dropped is worse
    # than one that is refused.  LLVM= alone sets kbuild's CC, LD, binutils and
    # HOSTCC, so only HOSTCC_FLAGS needs HOSTCC spelled out, as that clang.
    if [[ -n "$3" ]]; then
        printf '%s\n' "LLVM=$3"
        [[ -n "$hf" ]] && printf '%s\n' "HOSTCC=$(_llvm_cc "$3") $hf"
    elif [[ -n "$g" ]]; then
        pre="$(_cross "$2")"
        printf '%s\n' "CC=${pre}gcc-${g}" "HOSTCC=gcc-${g}${hf:+ $hf}" "HOSTCXX=g++-${g}"
    elif [[ -n "$hf" ]]; then
        printf '%s\n' "HOSTCC=gcc $hf"
    fi
    [[ -n "$kf" ]] && printf '%s\n' "KCFLAGS=$kf"
    # Kbuild strips DEBUG_CFLAGS when generating .s files (bounds.s,
    # asm-offsets.s, rq-offsets.s), but KCFLAGS bypasses that filter. With -g3,
    # GCC splits long .debug_macro strings across .ascii lines; a line starting
    # with "->" matches sed-offsets and corrupts the generated header.  clang's
    # -fdebug-macro asks for the same macro strings, so it is dropped with -g3.
    if [[ " $kf " =~ [[:space:]]-g ]]; then
        printf '%s\n' 'cmd_cc_s_c=$(CC) $(filter-out $(DEBUG_CFLAGS) $(CC_FLAGS_LTO) -g% -fdebug-macro, $(c_flags)) $(DISABLE_LTO) -fverbose-asm -S -o $@ $<'
    fi
    local inc
    inc="$(kbl_tree_src "$1")/scripts/Kbuild.include"
    if grep -qF 'subst \#,\\\#,' "$inc" 2>/dev/null && ! grep -q '^pound' "$inc"; then
        printf '%s\n' 'pound=#' \
            'make-cmd=$(call escsq,$(subst $(pound),$$(pound),$(subst $$,$$$$,$(cmd_$(1)))))'
    fi
    if [[ "$2" == riscv64 ]] && grep -qx 'CONFIG_LD_IS_BFD=y' "$src/.config" 2>/dev/null \
        && grep -qx 'CONFIG_ARCH_VMLINUX_NEEDS_RELOCS=y' "$src/.config" 2>/dev/null; then
        printf '%s\n' '--eval=vmlinux.unstripped: LDFLAGS_vmlinux += --discard-locals'
    fi
    return 0
}

# The make command line for a tree's arch and compiler, left in _KBL_MAKE.
_kmake_args() { # _kmake_args TREE
    local arch llvm
    arch="$(kbl_tree_arch "$1")" || exit 1
    # Read here, not in _cc_args: a refusal inside the process substitution
    # below would only cut the argument list short.
    llvm="$(_tree_llvm "$1")" || exit 1
    local -a cc=()
    mapfile -t cc < <(_cc_args "$1" "$arch" "$llvm")
    _KBL_MAKE=(make ARCH="$(_karch "$arch")" CROSS_COMPILE="$(_cross "$arch")" "${cc[@]+"${cc[@]}"}")
}

# That make, run in the tree's image with its source as the working directory.
_kmake() { # _kmake TREE MAKE-ARG...
    local tree="$1" src _KBL_ACTIVE_IMAGE _KBL_ACTIVE_TREE
    shift
    src="$(kbl_tree_src "$tree")" || exit 1
    _KBL_ACTIVE_IMAGE="$(_tree_image "$tree")"
    _KBL_ACTIVE_TREE="$tree"
    _kmake_args "$tree"
    _in_container "$src" "${_KBL_MAKE[@]}" "$@"
}

# ---------------------------------------------------------------- sync
cmd_sync() {
    local tree
    tree="$(kbl_tree "${1:-}")" || exit 1
    local ver url src
    ver="$(kbl_tree_get "$tree" VERSION)"
    [[ -n "$ver" ]] || die "$tree/tree.conf states no VERSION"
    case "$(kbl_tree_get "$tree" UPSTREAM)" in
        mainline) url="$MAINLINE_URL" ;;
        *) url="$STABLE_URL" ;;
    esac
    src="$(kbl_tree_src "$tree")" || exit 1

    if [[ ! -d "$src/.git" ]]; then
        say "cloning      $ver from $url"
        # KBL_FULL_HISTORY: full clone (keeps git log/blame/diffs); borrow a local
        # KBL_MIRROR to skip re-downloading, then dissociate. Else depth-1.
        if [[ -n "${KBL_FULL_HISTORY:-}" ]]; then
            local -a _refopt=()
            [[ -n "${KBL_MIRROR:-}" && -d "$KBL_MIRROR" ]] && _refopt=(--reference-if-able "$KBL_MIRROR" --dissociate)
            git clone "${_refopt[@]+"${_refopt[@]}"}" --branch "$ver" "$url" "$src" \
                || die "clone failed: is '$ver' a real tag or branch?"
        else
            git clone --depth 1 --branch "$ver" "$url" "$src" \
                || die "clone failed: is '$ver' a real tag or branch?"
        fi
        return 0
    fi

    if git -C "$src" rev-parse --verify --quiet "refs/tags/$ver" >/dev/null; then
        say "pinned       $ver is a tag this clone already has; nothing to fetch"
        return 0
    fi
    say "fetching     $ver"
    # depth-1 onto a full clone would shallow-truncate its history; keep depth-1
    # only when the repo is already shallow.
    local shallow=0 tracked=""
    if [[ "$(git -C "$src" rev-parse --is-shallow-repository 2>/dev/null)" == "true" ]]; then
        shallow=1
        tracked="$(git -C "$src" rev-parse --verify --quiet "refs/remotes/origin/$ver")"
        git -C "$src" fetch --depth 1 origin "$ver" || die "fetch failed"
    else
        git -C "$src" fetch --tags origin "$ver" || die "fetch failed"
    fi
    # A tag never moves, so fetching one is a no-op; a stable BRANCH does move,
    # and that is the follow-up-patch case this command exists for.
    if git -C "$src" rev-parse --verify --quiet "refs/tags/$ver" >/dev/null; then
        say "pinned       $ver is a tag; nothing to advance"
    else
        local before after
        before="$(git -C "$src" rev-parse HEAD)"
        if [[ $shallow -eq 1 ]] && ! git -C "$src" merge-base --is-ancestor HEAD FETCH_HEAD 2>/dev/null \
            && ! git -C "$src" merge-base --is-ancestor FETCH_HEAD HEAD 2>/dev/null; then
            # A depth-1 fetch cuts history at the new tip, so ancestry cannot be
            # shown; HEAD moves only if it is exactly what the last fetch brought.
            [[ -n "$tracked" && "$before" == "$tracked" ]] \
                || die "$src is shallow and its HEAD is not origin/$ver as last fetched, so it may
       carry local commits; nothing was changed.  git -C $src fetch --unshallow, then sync"
            git -C "$src" reset --keep FETCH_HEAD || die "local changes in $src conflict with the new $ver"
        else
            git -C "$src" merge --ff-only FETCH_HEAD || die "not a fast-forward -- the tree has local commits"
        fi
        after="$(git -C "$src" rev-parse HEAD)"
        if [[ "$before" == "$after" ]]; then
            say "up to date   $(git -C "$src" describe --tags 2>/dev/null || echo "$after")"
        else say "advanced     $(git -C "$src" describe --tags 2>/dev/null || echo "$after")"; fi
    fi
}

# ---------------------------------------------------------------- config
cmd_config() {
    local tree="" release="" fragment
    local -a options=()
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --preset) shift ;;
            --preset-version)
                [[ -n "${2:-}" && "$2" != -* ]] || die "config: --preset-version needs a release"
                release="$2"
                shift 2
                ;;
            --fragment)
                [[ -n "${2:-}" && "$2" != -* ]] || die "config: --fragment needs a file"
                fragment="$(realpath -e -- "$2")" || die "config: cannot find fragment $2"
                [[ -f "$fragment" && -r "$fragment" ]] || die "config: cannot read fragment $2"
                options+=(--fragment "$fragment")
                shift 2
                ;;
            --reset-fragments)
                options+=(--reset)
                shift
                ;;
            -*) die "config: unknown option '$1'" ;;
            *)
                [[ -z "$tree" ]] || die "config: expected one tree"
                tree="$1"
                shift
                ;;
        esac
    done
    [[ -z "$release" ]] || options+=(--release "$release")
    tree="$(kbl_tree "$tree")" || return 1
    _config_apply "$tree" profile "${options[@]}"
}

_config_state() { printf '%s\n' "$(kbl_tree_data "$1")/config-policy.json"; }

_config_policy() { # _config_policy COMMAND TREE CONFIG [OPTION...]
    local action="$1" tree="$2" config="$3"
    shift 3
    python3 -B "$KBL_REPO/lib/preset.py" "$action" --source "$(kbl_tree_src "$tree")" \
        --state "$(_config_state "$tree")" --config "$config" "$@"
}

_config_plan() { # _config_plan plan|changed TREE [OPTION...]: what of a tree picks its settings
    local action="$1" tree="$2" storage llvm
    local -a options=()
    shift 2
    storage="$(kbl_tree_get "$tree" STORAGE)"
    llvm="$(_tree_llvm "$tree")" || return 1
    [[ -z "$llvm" ]] || options+=(--llvm)
    python3 -B "$KBL_REPO/lib/preset.py" "$action" --source "$(kbl_tree_src "$tree")" \
        --arch "$(kbl_tree_arch "$tree")" --storage "$storage" "${options[@]+"${options[@]}"}" "$@"
}

# A .config is made of what the presets asked for that day.  They change with
# kbuildlab, and so does what a tree picks from them (STORAGE, LLVM, its release).
_config_outdated() { # _config_outdated TREE: "new|gone|changed CONFIG_X" lines
    _config_plan changed "$1" --state "$(_config_state "$1")"
}

_config_kinds() { # _config_kinds LINES: "3 new: CONFIG_A ...; 1 gone: CONFIG_B"
    local kind out=""
    local -a names=()
    for kind in new gone changed; do
        mapfile -t names < <(sed -n "s/^$kind //p" <<<"$1")
        [[ ${#names[@]} -eq 0 ]] || out+="${out:+; }${#names[@]} $kind: ${names[*]:0:8}${names[8]:+ ...}"
    done
    printf '%s\n' "$out"
}

_config_apply() ( # _config_apply TREE profile|refresh [PLAN-OPTION...]
    local tree="$1" mode="$2" src arch data scratch cfg state record drvfile file outdated
    shift 2
    src="$(kbl_tree_ksrc "$tree")" || exit 1
    arch="$(kbl_tree_arch "$tree")" || exit 1
    data="$(kbl_tree_data "$tree")"
    mkdir -p -- "$data" || die "config: cannot write tree data"
    scratch="$(mktemp -d -p "$src" .kbl-config.XXXXXX)" || die "config: cannot create a staging directory in $src"
    record=""
    trap 'rm -rf -- "$scratch"; [[ -z "$record" ]] || rm -f -- "$record"' EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
    cfg="$scratch/.config"
    state="$scratch/policy.json"
    _llvm_tools "$tree"

    if [[ "$mode" == refresh && -f "$src/.config" ]]; then
        _config_policy guard "$tree" "$src/.config" --refresh || exit 1
        outdated="$(_config_outdated "$tree")" || exit 1
        if [[ -n "$outdated" ]]; then
            say "config       made again: the presets ask for other settings than it was made of
               $(_config_kinds "$outdated")"
            mode=profile
            set -- --keep-release
        fi
    fi
    if [[ "$mode" == refresh && -f "$src/.config" ]]; then
        cp -- "$src/.config" "$cfg" && cp -- "$(_config_state "$tree")" "$state" || exit 1
        local olddrv="$(_drv_work "$tree")"
        if [[ -f "$olddrv/trim.json" ]]; then
            mkdir -- "$scratch/previous-drivers" || exit 1
            cp -- "$olddrv"/{trim.json,full.config,guest.config} "$scratch/previous-drivers/" || exit 1
            _drv_untrim "$tree" "$cfg" "$scratch/previous-drivers" || exit 1
        fi
    else
        _config_plan plan "$tree" --previous "$(_config_state "$tree")" --state "$state" \
            --output "$scratch/fragment" "$@" || exit 1
        _kmake "$tree" "KCONFIG_CONFIG=$cfg" defconfig || die "config: $arch defconfig failed"
        local _KBL_ACTIVE_TREE="$tree" _KBL_ACTIVE_IMAGE
        _KBL_ACTIVE_IMAGE="$(_tree_image "$tree")"
        _in_container "$scratch" env "KCONFIG_CONFIG=$cfg" "$src/scripts/kconfig/merge_config.sh" \
            -m "$cfg" "$scratch/fragment" || die "config: fragment merge failed for $arch"
    fi

    _kmake "$tree" "KCONFIG_CONFIG=$cfg" olddefconfig || die "config: olddefconfig failed for $arch"
    local -a verify=(python3 -B "$KBL_REPO/lib/preset.py" verify --source "$src" --state "$state" --config "$cfg")
    "${verify[@]}" --stage olddefconfig || exit 1

    cp -- "$cfg" "$scratch/full.config" || exit 1
    _drv_trim "$tree" "$cfg" "$scratch/drivers" "$state" || die "config: driver trimming failed"
    "${verify[@]}" --stage "final configuration" --seal || exit 1
    record="$(mktemp -p "$data" .config-policy.XXXXXX)" || exit 1
    cp -- "$state" "$record" || exit 1
    if [[ -f "$src/.config" ]]; then
        cp -p -- "$src/.config" "$scratch/previous" || die "config: cannot save the existing .config"
    fi
    if ! cmp -s "$cfg" "$src/.config"; then
        mv -fT -- "$cfg" "$src/.config" || die "config: cannot install .config"
    fi
    if ! mv -fT -- "$record" "$(_config_state "$tree")"; then
        if [[ -f "$scratch/previous" ]]; then
            mv -fT -- "$scratch/previous" "$src/.config"
        else
            rm -f -- "$src/.config"
        fi
        die "config: cannot install the verification record"
    fi
    record=""
    drvfile="$(_drv_work "$tree")"
    mkdir -p -- "$drvfile" || die "config: cannot write driver state"
    for file in trim.json full.config guest.config requested.config; do
        if [[ -f "$scratch/drivers/$file" ]]; then
            mv -fT -- "$scratch/drivers/$file" "$drvfile/$file" || die "config: cannot install $file"
        else
            rm -f -- "$drvfile/$file"
        fi
    done
    _record "$tree" "$scratch/full.config"
)

# ---------------------------------------------------------------- build
_kbl_jobs() {
    local j="${KBL_JOBS:-$(nproc)}"
    [[ "$j" =~ ^[1-9][0-9]*$ ]] || die "KBL_JOBS=$j is not a positive whole number"
    printf '%s\n' "$j"
}

_built_rec() { printf '%s\n' "$(kbl_tree_data "$1")/built-from"; }
_keep_dir() { printf '%s\n' "$(kbl_tree_data "$1")/.build-keep"; }
_src_head() { git -C "$1" rev-parse --verify --quiet HEAD 2>/dev/null; }
_stamp() { printf '%s\n' "$(kbl_tree_data "$1")/$2.stamp"; }

# A stage runs again when one of kbuildlab's own files changed that it reads.
# These belong to no stage, to the boot check alone, or to the indexes alone; every
# other file counts as read by the build.
_KBL_NO_STAGE=(lib/cli.py lib/resume.sh lib/run-gdb.sh lib/run-drgn.sh 'lib/gdb-*.py' 'lib/drgn-*.py'
    lib/pwndbg-lldb-attach.py 'presets/editor/*')
_KBL_BOOT_ONLY=('boards/*' lib/run-qemu.sh lib/cmdline.sh lib/dt.sh lib/firmware.sh lib/drvlive.py
    lib/dtcap.py lib/fdt.py lib/findkernel.py lib/drgn-riscv64.py lib/guestpty.py lib/live.py
    lib/qemufw.py lib/qmp.py lib/winsize.py 'presets/firmware/*')
_KBL_INDEX_ONLY=(lib/tags.sh lib/index/build_symbols.py lib/index/clangd.py 'lib/index/ctags-shim/*'
    lib/index/inactive_regions.py lib/index/tags-index.sh lib/index/tags-merge.sh
    lib/index/tagview.py 'presets/clangd/*')

_own_sum() { # _own_sum FIND-TEST...
    (cd "$KBL_REPO" && find boards lib presets -type f ! -path '*/__pycache__/*' "$@" -print0 \
        | LC_ALL=C sort -z | xargs -0 sha1sum | sha1sum | cut -c1-40)
}

_build_inputs() { # _build_inputs TREE
    local tree="$1" src c d e
    local -a others=()
    src="$(kbl_tree_src "$tree")" || return 1
    c="$(kbl_container)" || return 1
    printf 'head %s\n' "$(_src_head "$src")"
    printf 'edits %s\n' "$(git -C "$src" status --porcelain=v1 -z --no-renames --untracked-files=normal 2>/dev/null \
        | while IFS= read -r -d '' e; do printf '%s %s\n' "$e" "$(stat -c '%s %Y' -- "$src/${e:3}" 2>/dev/null)"; done \
        | sha1sum | cut -c1-40)"
    printf 'config %s\n' "$(sha1sum <"$src/.config" 2>/dev/null | cut -c1-40)"
    printf 'tree %s\n' "$(sha1sum <"$tree/tree.conf" | cut -c1-40)"
    printf 'image %s\n' "$("$c" image inspect --format '{{.Id}}' "$(_tree_image "$tree")" 2>/dev/null)"
    _ext_dirs "$tree"
    for d in ${_KBL_EXT[@]+"${_KBL_EXT[@]}"}; do
        printf 'ext %s %s\n' "$d" "$(find "$d" -type f \( -name '*.[chS]' -o -name Kbuild -o -name Makefile -o -name 'Kconfig*' \) \
            ! -name '*.mod.c' -printf '%P %s %T@\n' 2>/dev/null | LC_ALL=C sort | sha1sum | cut -c1-40)"
    done
    for d in "${_KBL_NO_STAGE[@]}" "${_KBL_BOOT_ONLY[@]}" "${_KBL_INDEX_ONLY[@]}"; do others+=(! -path "$d"); done
    printf 'kbuildlab %s\n' "$(_own_sum "${others[@]}")"
}

_boot_inputs() { # _boot_inputs TREE: the build that was made, and what boots it
    local f
    local -a own=(-false)
    for f in "${_KBL_BOOT_ONLY[@]}"; do own+=(-o -path "$f"); done
    cat "$(_stamp "$1" build)" && printf 'booting %s\n' "$(_own_sum \( "${own[@]}" \))"
}

_build_current() { # _build_current TREE
    local tree="$1" src rel rec
    rec="$(_stamp "$tree" build)"
    [[ -s "$rec" ]] || return 1
    src="$(kbl_tree_src "$tree")" || return 1
    rel="$(kbl_tree_get "$tree" KERNEL_IMAGE_REL)"
    [[ -f "$src/vmlinux" && (-z "$rel" || -f "$src/$rel") ]] || return 1
    [[ ! -s "$src/modules.order" || -f "$(kbl_tree_data "$tree")/modules.cpio.gz" ]] || return 1
    [[ "$(_build_inputs "$tree")" == "$(cat "$rec")" ]]
}

_build_moved() { # _build_moved TREE
    local head
    head="$(_src_head "$(kbl_tree_src "$1")")"
    [[ -z "$head" || "$(cat "$(_built_rec "$1")" 2>/dev/null)" != "$head" ]]
}

_built_with() { printf '%s\n' "$(kbl_tree_data "$1")/built-with"; }

# What every object depends on and kbuild does not track.
_build_identity() { # _build_identity TREE
    local tree="$1" arch a cc="" src _KBL_ACTIVE_IMAGE _KBL_ACTIVE_TREE="$tree"
    arch="$(kbl_tree_arch "$tree")" || exit 1
    src="$(kbl_tree_src "$tree")" || exit 1
    _KBL_ACTIVE_IMAGE="$(_tree_image "$tree")"
    _kmake_args "$tree"
    for a in "${_KBL_MAKE[@]}"; do
        case "$a" in
            CC=*) cc="${a#CC=}" ;;
            LLVM=*) cc="$(_llvm_cc "${a#LLVM=}")" ;;
        esac
    done
    a="$(_in_container "$src" sh -c "${cc:-$(_cross "$arch")gcc} --version | head -1")" && [[ -n "$a" ]] || return 0
    printf 'arch %s\n%s\n' "$arch" "$a"
}

_kmake_logged() { # _kmake_logged TREE LOG MAKE-ARG...
    local tree="$1" log="$2"
    shift 2
    _kmake "$tree" "$@" 2>&1 | tee "$log"
    return "${PIPESTATUS[0]}"
}

# A step that was killed ran out of memory.  That says nothing against what is
# built already, and building everything again would end in the same place.
_die_if_killed() { # _die_if_killed LOG NAME
    ! grep -qaE '\] Error 137$|: Killed( signal terminated program |$)' "$1" \
        || die "a step of the build of $2 was killed (above), which is what the kernel does when memory
       runs out.  What is built is kept: free some memory, then build $2 again"
}

# The middle of the ladder: what the failed build names for as long as that makes
# progress, then what lies beside it.  A set discarded before did not help.
_build_retry_failed() { # _build_retry_failed TREE JOBS LOG
    local tree="$1" jobs="$2" log="$3" src what=failed key
    local -a gone=()
    local -A tried=()
    src="$(kbl_tree_src "$tree")" || exit 1
    while :; do
        mapfile -t gone < <(python3 "${KBL_REPO}/lib/index/build_outputs.py" "$what" "$src" "$log")
        key="$what ${gone[*]}"
        if [[ ${#gone[@]} -eq 0 || -n "${tried[$key]:-}" ]]; then
            [[ "$what" == failed ]] || return 1
            what=failed-directories
            continue
        fi
        tried[$key]=1
        say "discarding   ${#gone[@]} generated file(s) of what failed: ${gone[*]:0:5}${gone[5]:+ ...}"
        _kmake_logged "$tree" "$log" -k -j"$jobs" && return 0
        what=failed
    done
}

_build_moved_why() { # _build_moved_why TREE
    local was now
    now="$(_src_head "$(kbl_tree_src "$1")")"
    was="$(cat "$(_built_rec "$1")" 2>/dev/null)"
    if [[ -z "$now" ]]; then
        printf 'its source is no git checkout, so nothing shows it unchanged\n'
    elif [[ -z "$was" ]]; then
        printf 'no good build of it is recorded\n'
    else printf 'its source moved from %s to %s since its last good build\n' "${was:0:12}" "${now:0:12}"; fi
}

_unkeep() { # _unkeep TREE
    local src keep f
    local -a back=()
    src="$(kbl_tree_src "$1")" || exit 1
    keep="$(_keep_dir "$1")"
    [[ -d "$keep" ]] || return 0
    while IFS= read -r -d '' f; do
        [[ -e "$src/$f" ]] && continue
        mv -f -- "$keep/$f" "$src/$f" || {
            warn "cannot put $f back into $src from $keep"
            return 1
        }
        back+=("$f")
    done < <(find "$keep" -mindepth 1 -maxdepth 1 -type f -printf '%f\0')
    [[ ${#back[@]} -gt 0 ]] && say "restored     ${back[*]} into $src"
    rm -rf -- "$keep"
}

_wipe_build() { # _wipe_build TREE
    local tree="$1" src keep f
    src="$(kbl_tree_src "$tree")" || exit 1
    keep="$(_keep_dir "$tree")"
    local -a files=(.config)
    command -v python3 >/dev/null 2>&1 \
        && mapfile -t -O 1 files < <(python3 "${KBL_REPO}/lib/index/tagview.py" outputs)
    if ! { rm -rf -- "$keep" && mkdir -p "$keep"; }; then
        warn "cannot write $keep"
        return 1
    fi
    for f in "${files[@]}"; do
        [[ -f "$src/$f" && ! -L "$src/$f" ]] || continue
        cp --reflink=auto -p -- "$src/$f" "$keep/$f" || {
            warn "cannot keep $src/$f aside"
            return 1
        }
    done
    say "wiping       $(kbl_tree_label "$tree"): make mrproper, with .config and the indexes kept aside"
    _kmake "$tree" mrproper || {
        warn "make mrproper failed (above)"
        return 1
    }
    _unkeep "$tree" || return 1
    _kmake "$tree" olddefconfig >/dev/null || {
        warn "olddefconfig failed after the wipe"
        return 1
    }
}

# What a machine that lost power during a build left empty or half-written.  make
# takes such a file for finished, and the link then fails or, worse, does not.
_discard_torn() { # _discard_torn SRC
    local -a torn=()
    mapfile -t torn < <(python3 "${KBL_REPO}/lib/index/build_outputs.py" torn "$1")
    [[ ${#torn[@]} -eq 0 ]] \
        || say "discarded    ${#torn[@]} output(s) an interrupted build left half-written: ${torn[*]:0:5}${torn[5]:+ ...}"
}

cmd_build() {
    local tree extonly=0 fresh=0
    local -a mkargs=()
    local -a rest=()
    while [[ $# -gt 0 ]]; do
        if [[ "$1" == "--" ]]; then
            shift
            mkargs=("$@")
            break
        fi
        if [[ "$1" == --ext-only ]]; then
            extonly=1
            shift
            continue
        fi
        if [[ "$1" == --fresh ]]; then
            fresh=1
            shift
            continue
        fi
        rest+=("$1")
        shift
    done
    [[ $fresh -eq 1 && $extonly -eq 1 ]] && die "build: --ext-only builds against the last build, which --fresh wipes"
    [[ $fresh -eq 1 && ${#mkargs[@]} -gt 0 ]] && die "build: --fresh builds the whole tree, so it takes no make arguments"
    tree="$(kbl_tree "${rest[0]:-}")" || exit 1
    local arch src jobs name moved=0 wiped=0 why=""
    arch="$(kbl_tree_arch "$tree")" || exit 1
    src="$(kbl_tree_ksrc "$tree")" || exit 1
    name="$(kbl_tree_label "$tree")"
    _unkeep "$tree" || exit 1
    [[ -f "$src/.config" ]] || die "no .config in $src -- run: kbuildlab config $name"
    local arg
    for arg in "${mkargs[@]}"; do
        case "$arg" in
            *config | CONFIG_*=* | KCONFIG_*=* | KBUILD_KCONFIG=* | KBUILD_OUTPUT=* | O=* | ARCH=* | SRCARCH=*)
                die "build: '$arg' changes the configuration or its location; use kbuildlab config --fragment"
                ;;
        esac
    done
    _config_policy guard "$tree" "$src/.config" || exit 1
    why="$(_config_outdated "$tree")" || why=""
    [[ -z "$why" ]] || warn "the .config of $name is not what the presets ask for now ($(_config_kinds "$why"));
       kbuildlab config $name and kbuildlab update $name make it again"
    why=""
    _llvm_tools "$tree"
    jobs="$(_kbl_jobs)" || exit 1
    if _build_moved "$tree"; then
        moved=1
        why="$(_build_moved_why "$tree")"
    fi
    local inputs=""
    if [[ $extonly -eq 0 && ${#mkargs[@]} -eq 0 ]]; then
        rm -f "$(_stamp "$tree" build)"
        inputs="$(_build_inputs "$tree")"
    fi
    _kmake_args "$tree"
    if [[ $extonly -eq 0 ]]; then
        local identity="" log="$(kbl_tree_data "$tree")/build.log"
        mkdir -p "$(kbl_tree_data "$tree")" || die "cannot write $(kbl_tree_data "$tree")"
        if [[ ${#mkargs[@]} -eq 0 ]]; then
            identity="$(_build_identity "$tree")"
            if [[ $fresh -eq 0 && -f "$src/vmlinux" && -n "$identity" && -s "$(_built_with "$tree")"
                && "$identity" != "$(cat "$(_built_with "$tree")")" ]]; then
                say "discarding   the build of $name: its compiler or architecture changed, which kbuild does not track"
                fresh=1
            fi
        fi
        if [[ $fresh -eq 1 ]]; then
            _wipe_build "$tree" || die "the wipe of $name failed (above)"
            wiped=1
        fi
        _discard_torn "$src"
        say "building     $name ($arch, -j$jobs${_KBL_MAKE[3]+, ${_KBL_MAKE[3]#CC=}})"
        local -a keep_going=()
        [[ $moved -eq 1 && $wiped -eq 0 && ${#mkargs[@]} -eq 0 ]] && keep_going=(-k)
        if ! _kmake_logged "$tree" "$log" "${keep_going[@]+"${keep_going[@]}"}" -j"$jobs" "${mkargs[@]+"${mkargs[@]}"}"; then
            [[ ${#mkargs[@]} -eq 0 ]] || die "build failed"
            _die_if_killed "$log" "$name"
            [[ $wiped -eq 0 ]] || die "the build of $name from scratch failed (above)"
            [[ $moved -eq 1 ]] || die "build failed (above); $name is still at the commit of its last good build,
       so the cause is in what changed since and the build is kept (kbuildlab build $name --fresh wipes it)"
            warn "the incremental build of $name failed (above) and $why"
            if ! _build_retry_failed "$tree" "$jobs" "$log"; then
                _die_if_killed "$log" "$name"
                warn "discarding what failed did not help; wiping the build of $name and building it from scratch"
                _wipe_build "$tree" || die "the wipe of $name failed (above)"
                wiped=1
                say "building     $name from scratch ($arch, -j$jobs${_KBL_MAKE[3]+, ${_KBL_MAKE[3]#CC=}})"
                _kmake "$tree" -j"$jobs" || die "the build of $name from scratch failed too (above)"
            fi
        fi
        [[ -f "$src/vmlinux" ]] || die "build reported success but produced no vmlinux"
        _config_policy guard "$tree" "$src/.config" || exit 1
        if [[ ${#mkargs[@]} -eq 0 ]]; then
            _src_head "$src" >"$(_built_rec "$tree")"
            [[ -z "$identity" ]] || printf '%s\n' "$identity" >"$(_built_with "$tree")"
            local -a gone=()
            mapfile -t gone < <(python3 "${KBL_REPO}/lib/index/build_outputs.py" stale "$src")
            [[ ${#gone[@]} -eq 0 ]] \
                || say "discarded    ${#gone[@]} output(s) this build no longer makes: ${gone[*]:0:5}${gone[5]:+ ...}"
        fi
        say "vmlinux      $src/vmlinux"
    else
        [[ -f "$src/Module.symvers" ]] \
            || die "$name has no build to build modules against: kbuildlab build $name"
    fi
    local d
    _ext_dirs "$tree"
    for d in ${_KBL_EXT[@]+"${_KBL_EXT[@]}"}; do
        if [[ $wiped -eq 1 ]]; then _ext_make "$tree" "$d" clean >/dev/null || die "cleaning $d failed"; fi
        say "building     $d (out of tree)"
        _ext_make "$tree" "$d" -j"$jobs" "${mkargs[@]+"${mkargs[@]}"}" modules && continue
        [[ ${#mkargs[@]} -eq 0 && $wiped -eq 0 && $moved -eq 1 ]] || die "building $d failed"
        warn "building $d failed (above) and $why; cleaning it and building it again"
        { _ext_make "$tree" "$d" clean >/dev/null && _ext_make "$tree" "$d" -j"$jobs" modules; } \
            || die "building $d failed again (above)"
    done
    _stage_modules "$tree" || return 1
    if [[ -n "$inputs" && "$(_build_inputs "$tree")" == "$inputs" ]]; then
        # The stamp must not outlive, in a power loss, the outputs it vouches for.
        sync -f "$src" 2>/dev/null || sync
        mkdir -p "$(kbl_tree_data "$tree")" && printf '%s\n' "$inputs" >"$(_stamp "$tree" build)"
    fi
    return 0
}

_ext_dirs() {
    local d
    local -a dirs=()
    read -r -a dirs <<<"$(kbl_tree_get "$1" EXT_MODULES)"
    _KBL_EXT=()
    for d in ${dirs[@]+"${dirs[@]}"}; do
        d="$(kbl_tree_path "$1" "$d")"
        [[ -f "$d/Kbuild" || -f "$d/Makefile" ]] \
            || die "EXT_MODULES in $1/tree.conf names $d, which holds no Kbuild or Makefile"
        _KBL_EXT+=("$d")
    done
}

_ext_make() {
    local tree="$1" dir="$2" src _KBL_ACTIVE_IMAGE _KBL_ACTIVE_TREE
    shift 2
    src="$(kbl_tree_src "$tree")" || exit 1
    _KBL_ACTIVE_IMAGE="$(_tree_image "$tree")"
    _KBL_ACTIVE_TREE="$tree"
    _kmake_args "$tree"
    _in_container "$dir" "${_KBL_MAKE[@]}" -C "$src" M="$dir" "$@"
}

# The guests boot a rootfs that carries none of this build's modules, so the
# build leaves them beside the tree as a cpio archive that run appends to the
# initramfs; the kernel unpacks concatenated archives as one.  Stripped, since
# the guest only loads them and gdb reads the build's own copies.  With them
# goes an init script that loads what the devices present at boot ask for, as
# udev would, so an emulated controller whose driver is a module binds.  A root
# disk still has the modules of an earlier build of this version, and they would
# load into this one, so the script removes them first.  Only
# lib/modules and that script are named, never a directory the rootfs already
# has: the kernel replaces a path whose type differs, so a rootfs whose /lib
# is a symlink would lose it.
_stage_modules() { # _stage_modules TREE
    local tree="$1" src out rec stage hook=etc/init.d/S10kbuildlab-coldplug
    src="$(kbl_tree_src "$tree")" || exit 1
    out="$(kbl_tree_data "$tree")/modules.cpio.gz"
    rec="$(kbl_tree_data "$tree")/modules.ext"
    mkdir -p "$(dirname "$out")" || {
        warn "modules: cannot write $(dirname "$out")"
        return 1
    }
    _ext_dirs "$tree"
    local exts
    exts="$(printf '%s\n' ${_KBL_EXT[@]+"${_KBL_EXT[@]}"})"
    if [[ ! -s "$src/modules.order" && -z "$exts" ]]; then
        rm -f "$out" "$rec"
        return 0
    fi
    [[ -f "$out" && ! "$src/modules.order" -nt "$out" && ! "${BASH_SOURCE[0]}" -nt "$out" && "$(cat "$rec" 2>/dev/null)" == "$exts"
        && -z "$(find "$src" ${_KBL_EXT[@]+"${_KBL_EXT[@]}"} -name '*.ko' -newer "$out" -print -quit)" ]] \
        && return 0
    stage="$(kbl_tree_data "$tree")/.modules-stage"
    local _KBL_ACTIVE_IMAGE _KBL_ACTIVE_TREE="$tree"
    _KBL_ACTIVE_IMAGE="$(_tree_image "$tree")"
    rm -rf "$stage" && mkdir -p "$stage/$(dirname "$hook")" \
        || {
            warn "modules: cannot write $stage"
            return 1
        }
    cat >"$stage/$hook" <<'EOF'
#!/bin/sh
[ "$1" = start ] || exit 0
now=/run/kbuildlab-modules
if cd "/lib/modules/$(uname -r)" 2>/dev/null && [ -s modules.dep ]; then
    sed 's/:.*//' modules.dep >"$now"
    find kernel -name '*.ko*' | grep -vxFf "$now" | xargs -r rm -f
    rm -f "$now"
fi
# The rootfs records the archive that it installed before the files are on the disk.  A guest
# killed then would keep empty modules for good, so the record is away until they are written.
record=/lib/modules/.kbl-boot.sha256
written=/lib/modules/.kbuildlab-written
if [ -s "$record" ] && ! cmp -s "$record" "$written"; then
    mv "$record" "$written.next"
    (sync && cp "$written.next" "$written" && mv "$written.next" "$record") &
fi
printf 'Loading modules for the devices present: '
find /sys/devices -name modalias -exec cat {} + 2>/dev/null | sort -u | xargs -r modprobe -a -q 2>/dev/null
echo OK
EOF
    chmod 755 "$stage/$hook"
    local rc=0 d jobs
    jobs="$(_kbl_jobs)" || return 1
    _kmake "$tree" -j"$jobs" INSTALL_MOD_PATH="$stage" INSTALL_MOD_STRIP=1 modules_install >/dev/null || rc=1
    for d in ${_KBL_EXT[@]+"${_KBL_EXT[@]}"}; do
        [[ $rc -eq 0 ]] || break
        _ext_make "$tree" "$d" -j"$jobs" INSTALL_MOD_PATH="$stage" INSTALL_MOD_STRIP=1 modules_install >/dev/null || rc=1
    done
    if [[ $rc -ne 0 ]]; then
        warn "modules: modules_install failed (above); the guest gets none of this build's modules"
    elif [[ -z "$(find "$stage/lib/modules" -name '*.ko*' -print -quit 2>/dev/null)" ]]; then
        warn "modules: modules_install wrote no module into $stage, though $src/modules.order
       lists $(grep -c . "$src/modules.order"); the guest gets none of this build's modules"
        rc=1
    elif _in_container "$stage" sh -c "find lib/modules $hook | cpio -o -H newc -R 0:0 --quiet | \$(command -v pigz || echo gzip) -9" \
        >"$out.tmp"; then
        mv -f "$out.tmp" "$out"
        if [[ -n "$exts" ]]; then printf '%s\n' "$exts" >"$rec"; else rm -f "$rec"; fi
        say "modules      $out ($(find "$stage/lib/modules" -name '*.ko*' | wc -l) for the guest, $(du -h "$out" | cut -f1))"
    else
        warn "modules: the archive could not be written (above); the guest gets none of this build's modules"
        rc=1
    fi
    rm -f "$out.tmp"
    rm -rf "$stage"
    return $rc
}
