# Shared resolution and validation.  Source, do not run.
#
# The contract this file enforces: kbuildlab is handed a workspace and a tree
# name, and it validates them.  It does not search the host for something it was
# not given, and it does not substitute a default for a value that is missing --
# it says which value is missing and stops.  A guess here produces a build that
# looks right and is not.

set -uo pipefail

kbl_repo() {
    local self
    self="$(readlink -f "${BASH_SOURCE[0]}")"
    (cd -P "$(dirname "$self")/.." && pwd)
}
KBL_REPO="${KBL_REPO:-$(kbl_repo)}"

# --- output ------------------------------------------------------------------
# Colour only on a terminal, never under NO_COLOR (no-color.org) or TERM=dumb;
# the marks fall back to ASCII outside a UTF-8 locale.  A line printed by say()
# is "label   value": the label is coloured, the value is left as it is.
_kbl_tty() { [[ -t "$1" && -z "${NO_COLOR:-}" && "${TERM:-dumb}" != dumb ]]; }
if _kbl_tty 1; then
    KBL_B=$'\e[1m' KBL_D=$'\e[2m' KBL_R=$'\e[31m' KBL_G=$'\e[32m' KBL_Y=$'\e[33m'
    KBL_C=$'\e[36m' KBL_0=$'\e[0m'
else
    KBL_B="" KBL_D="" KBL_R="" KBL_G="" KBL_Y="" KBL_C="" KBL_0=""
fi
if _kbl_tty 2; then
    KBL_ER=$'\e[1;31m' KBL_EY=$'\e[1;33m' KBL_E0=$'\e[0m'
else KBL_ER="" KBL_EY="" KBL_E0=""; fi
case "${LC_ALL:-${LC_CTYPE:-${LANG:-}}}" in
    *[Uu][Tt][Ff]-8* | *[Uu][Tt][Ff]8*) KBL_OK="✓" KBL_NO="✗" ;;
    *) KBL_OK="+" KBL_NO="x" ;;
esac

die() {
    printf '%skbuildlab:%s %s\n' "$KBL_ER" "$KBL_E0" "$*" >&2
    exit 1
}
warn() { printf '%skbuildlab:%s %s\n' "$KBL_EY" "$KBL_E0" "$*" >&2; }
# The refusals of a command's option loop.  lib/cli.py, which knows every option,
# says what would have been right.
kbl_unknown() { # kbl_unknown COMMAND WORD [NOTE]
    local more
    more="$(python3 "$KBL_REPO/lib/cli.py" option "$1" "$2" 2>/dev/null)"
    die "$1: unknown option '$2'${3:+ ($3)}${more:+$'\n'$more}"
}
kbl_need() { # kbl_need COMMAND OPTION [VALUE]...: OPTION must be followed by its value
    local more
    [[ -z "${3:-}" || "$3" == --[a-z]* ]] || return 0
    more="$(python3 "$KBL_REPO/lib/cli.py" needs "$1" "$2" 2>/dev/null)"
    die "$1: $2 needs ${more:-a value}${3:+, not the option $3}"
}
say() {
    local s="$*"
    if [[ -n "$KBL_C" && "$s" =~ ^([^[:space:]]+([[:space:]][^[:space:]]+){0,2})([[:space:]]{2,}.*)$ ]]; then
        printf '  %s%s%s%s\n' "$KBL_C" "${BASH_REMATCH[1]}" "$KBL_0" "${BASH_REMATCH[3]}"
    else
        printf '  %s\n' "$s"
    fi
}
ok() { printf '  %s%s%s %s\n' "$KBL_G" "$KBL_OK" "$KBL_0" "$*"; }
bad() { printf '  %s%s%s %s\n' "$KBL_R" "$KBL_NO" "$KBL_0" "$*"; }
head1() { printf '%s%s%s\n' "$KBL_B" "$*" "$KBL_0"; }

# --- host prerequisites ------------------------------------------------------
# Reported by name and never installed.  Changing a machine's packages or its
# sysctls is not this tool's business; saying precisely what is absent is.
#
# The distribution family, from /etc/os-release, only to name the package that
# provides a missing program: arch, debian (Ubuntu too), fedora (RHEL and its
# rebuilds), void, suse, or unknown.
kbl_distro() {
    local id="" like="" w
    if [[ -r /etc/os-release ]]; then
        id="$(sed -n 's/^ID=//p' /etc/os-release | tr -d '"' | head -1)"
        like="$(sed -n 's/^ID_LIKE=//p' /etc/os-release | tr -d '"' | head -1)"
    fi
    for w in $id $like; do
        case "$w" in
            arch | manjaro | endeavouros | cachyos)
                echo arch
                return
                ;;
            debian | ubuntu | linuxmint | pop)
                echo debian
                return
                ;;
            fedora | rhel | centos | rocky | almalinux)
                echo fedora
                return
                ;;
            void)
                echo void
                return
                ;;
            suse | opensuse | opensuse-leap | opensuse-tumbleweed | sles)
                echo suse
                return
                ;;
        esac
    done
    echo unknown
}

# " -- install: <command>" for a program, or nothing when the family is unknown.
kbl_pkg_hint() { # kbl_pkg_hint PROGRAM
    local fam pkg="" cmd=""
    fam="$(kbl_distro)"
    case "$fam" in
        arch) cmd="pacman -S" ;;
        debian) cmd="apt install" ;;
        fedora) cmd="dnf install" ;;
        void) cmd="xbps-install" ;;
        suse) cmd="zypper install" ;;
        *) return 0 ;;
    esac
    case "$fam:$1" in
        arch:qemu-system-aarch64) pkg=qemu-system-aarch64 ;;
        arch:qemu-system-riscv64) pkg=qemu-system-riscv ;;
        arch:qemu-system-x86_64) pkg=qemu-system-x86 ;;
        debian:qemu-system-aarch64) pkg=qemu-system-arm ;;
        debian:qemu-system-riscv64) pkg=qemu-system-misc ;;
        debian:qemu-system-x86_64) pkg=qemu-system-x86 ;;
        fedora:qemu-system-aarch64) pkg=qemu-system-aarch64 ;;
        fedora:qemu-system-riscv64) pkg=qemu-system-riscv ;;
        fedora:qemu-system-x86_64) pkg=qemu-system-x86 ;;
        void:qemu-system-*) pkg=qemu ;;
        suse:qemu-system-aarch64) pkg=qemu-arm ;;
        suse:qemu-system-riscv64) pkg=qemu-extra ;;
        suse:qemu-system-x86_64) pkg=qemu-x86 ;;
        arch:gdb | fedora:gdb | suse:gdb) pkg=gdb ;;
        debian:gdb | void:gdb) pkg=gdb-multiarch ;;
        arch:python3) pkg=python ;;
        *:python3) pkg=python3 ;;
        fedora:ss) pkg=iproute ;;
        *:ss) pkg=iproute2 ;;
        *:flock) pkg=util-linux ;;
        *:timeout) pkg=coreutils ;;
        arch:mkimage | fedora:mkimage) pkg=uboot-tools ;;
        *:mkimage) pkg=u-boot-tools ;;
        *:mcopy) pkg=mtools ;;
        debian:dtc) pkg=device-tree-compiler ;;
        *:dtc) pkg=dtc ;;
        arch:clangd) pkg=clang ;;
        debian:clangd) pkg=clangd ;;
        fedora:clangd | void:clangd) pkg=clang-tools-extra ;;
        suse:clangd) pkg=clang-tools ;;
        arch:ovmf | fedora:ovmf | void:ovmf) pkg=edk2-ovmf ;;
        debian:ovmf) pkg=ovmf ;;
        suse:ovmf) pkg=qemu-ovmf-x86_64 ;;
        *:git | *:podman | *:drgn) pkg="$1" ;;
    esac
    [[ -n "$pkg" ]] && printf ' -- install: %s %s\n' "$cmd" "$pkg"
}

# podman first, then docker.  Rootless podman needs no daemon at all, so a machine
# that keeps dockerd off -- a laptop, say -- builds without starting a service or
# asking for root.  $KBL_CONTAINER still wins over both when a machine wants one.
kbl_container() {
    local c
    for c in ${KBL_CONTAINER:-} podman docker nerdctl; do
        [[ -n "$c" ]] && command -v "$c" >/dev/null 2>&1 && {
            printf '%s\n' "$c"
            return 0
        }
    done
    die "no container runtime found. Need one of: podman, docker, nerdctl
       (or set \$KBL_CONTAINER to the one you use)"
}

# A tree's source and data are bind-mounted into the build container at the SAME
# paths they have here, so one that resolved to a system directory would hand an
# Ubuntu container write access to this host's package-managed files -- and the
# package manager would then find them changed underneath it.  Refuse before
# mounting; print the resolved path so the caller mounts exactly what was checked.
#
# The list is what a distribution actually owns, not everything outside $HOME:
# /run is tmpfs and /run/media is where removable drives land, /var is mostly
# state, so neither is banned wholesale -- only the package databases inside /var
# are.  $KBL_ALLOW_SYSTEM_MOUNT=1 overrides the whole check for the case this
# judgement gets wrong; it says what it is allowing.
kbl_assert_mountable() {
    local p sys
    p="$(readlink -f "${1:-}" 2>/dev/null)"
    [[ -n "$p" ]] || die "'${1:-}' does not resolve to a path"
    [[ "$p" != "/" ]] \
        || die "'${1:-}' resolves to the filesystem root; refusing to mount it into a container"
    if [[ "${KBL_ALLOW_SYSTEM_MOUNT:-}" == 1 ]]; then
        warn "mounting '$p' into a container because \$KBL_ALLOW_SYSTEM_MOUNT=1"
        printf '%s\n' "$p"
        return 0
    fi
    for sys in /usr /etc /boot /opt /bin /sbin /lib /lib64 /proc /sys /dev \
        /var/lib/pacman /var/cache/pacman /var/lib/dpkg /var/lib/rpm /var/db; do
        [[ "$p" == "$sys" || "$p" == "$sys"/* ]] \
            && die "'$p' is inside $sys, which the system owns; refusing to mount it into a container (set \$KBL_ALLOW_SYSTEM_MOUNT=1 if you mean it)"
    done
    printf '%s\n' "$p"
}

kbl_qemu() {
    local arch="$1" bin
    case "$arch" in
        arm64 | aarch64) bin=qemu-system-aarch64 ;;
        riscv64) bin=qemu-system-riscv64 ;;
        x86_64 | amd64) bin=qemu-system-x86_64 ;;
        *) die "unknown architecture '$arch'" ;;
    esac
    command -v "$bin" >/dev/null 2>&1 || die "$bin not found; install QEMU for $arch"
    printf '%s\n' "$bin"
}

kbl_gdb_python() {
    local err why rc detail
    err="$("$1" -nx -batch -ex 'python gdb.VERSION' 2>&1 >/dev/null)"
    rc=$?
    [[ $rc -eq 0 ]] && return 0
    why="$(grep -E '^(Python Exception|Could not load)|not supported' <<<"$err" | head -2)"
    [[ -n "$why" ]] || why="$(grep -m1 '[^[:space:]]' <<<"$err")"
    detail="$({
        "$1" --version 2>/dev/null | head -1
        printf '%s\n' "$why"
    } | sed '/^[[:space:]]*$/d; s/^/       /')"
    warn "skipping $1: 'python gdb.VERSION' exited with status $rc${detail:+
$detail}"
    return 1
}

# A cross gdb, or the host one if it was built for every target.  Names differ
# between distributions, so the candidates are probed rather than assumed.
kbl_gdb() {
    local arch="$1" c hint="
       The host gdb is only usable if it was built --enable-targets=all"
    local -a cands bad=()
    case "$arch" in
        arm64 | aarch64) cands=(aarch64-linux-gnu-gdb aarch64-none-linux-gnu-gdb
            aarch64-none-elf-gdb gdb-multiarch) ;;
        riscv64) cands=(riscv64-linux-gnu-gdb riscv64-unknown-linux-gnu-gdb
            riscv64-unknown-elf-gdb gdb-multiarch) ;;
        x86_64 | amd64) cands=(gdb-multiarch gdb) ;;
        *) die "unknown architecture '$arch'" ;;
    esac
    for c in "${cands[@]}"; do
        command -v "$c" >/dev/null 2>&1 || continue
        kbl_gdb_python "$c" && {
            printf '%s\n' "$c"
            return 0
        }
        bad+=("$c")
    done
    if [[ " ${cands[*]} " == *" gdb "* ]]; then
        hint=""
    elif command -v gdb >/dev/null 2>&1 \
        && gdb --configuration 2>/dev/null | grep -q -- '--enable-targets=all'; then
        kbl_gdb_python gdb && {
            printf '%s\n' gdb
            return 0
        }
        cands+=(gdb)
        bad+=(gdb)
        hint=""
    fi
    die "no gdb that can debug $arch. Tried: ${cands[*]}${bad[*]:+
       Present but rejected (see above): ${bad[*]}}$hint"
}

# --- where kbuildlab keeps things ---------------------------------------------
# kbuildlab's own records never live in or beside a kernel tree; only what the
# kernel's own make writes (the build, its tag indexes) lands in the source.
# Each tree is one directory in the registry, holding its tree.conf (and
# config-fragment) -- plain text, edited by hand or with `kbuildlab set`, and
# read afresh by every command, so an edit takes effect on the next one.  Files
# a tree's runs and builds produce (boot disks, the persistent disk, the module
# archive) live in the tree's data directory.  The XDG variables move both.
KBL_CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}/kbuildlab"
KBL_DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/kbuildlab"
KBL_IMAGE="${KBL_IMAGE:-kbuildlab:latest}"
KBL_LEGACY_IMAGE="${KBL_LEGACY_IMAGE:-kbuildlab-legacy:latest}"
KBL_DEFAULT_MEM=1G
KBL_DEFAULT_SMP=2

kbl_mem_bytes() { # kbl_mem_bytes VALUE: the leading size of a -m value, as qemu reads it
    local m="${1#size=}"
    m="${m%%,*}"
    awk -v m="$m" 'BEGIN {
        if (m !~ /^[0-9]+(\.[0-9]+)?[KkMmGgTt]?$/) exit 1
        u = toupper(substr(m, length(m))); n = m + 0
        if (u == "K") n *= 1024; else if (u == "G") n *= 1024 ^ 3
        else if (u == "T") n *= 1024 ^ 4; else n *= 1024 ^ 2
        step = 8192  # qemu rounds up to a multiple of this
        printf "%.0f\n", int((n + step - 1) / step) * step
    }'
}
kbl_smp_count() { # kbl_smp_count VALUE: the number of CPUs at the head of a -smp value, as qemu reads it
    local n="${1%%,*}"
    n="${n#cpus=}"
    [[ "$n" =~ ^[0-9]+$ ]] && printf '%s\n' "$n"
}
KBL_TREES="$KBL_CONFIG_HOME/trees"

_KBL_FW_KEYS="NAME URL SRC BUILD IMAGE SYMBOLS VERSION DEFCONFIG FRAGMENTS MAKE_ARGS"

kbl_firmware_own() { [[ -f "$(kbl_tree_data "$1")/firmware.registered" ]]; }

kbl_tree_firmware() { # kbl_tree_firmware TREE: sets the _fw_ variables
    local tree="$1" label reg name v k
    label="$(kbl_tree_label "$tree")"
    _fw_arch="$(kbl_tree_arch "$tree")" || exit 1
    [[ -z "$(kbl_tree_get "$tree" UBOOT)" ]] || die "$tree/tree.conf states UBOOT, which is no longer read:
       a tree boots kbuildlab's global firmware, or its own once that is registered
       kbuildlab unset $label UBOOT; then kbuildlab firmware $label says which it boots"
    reg="$(kbl_tree_data "$tree")/firmware.registered"
    if [[ -f "$reg" ]]; then
        _fw_origin=own
        _fw_conf="$tree/firmware.conf"
        [[ -f "$_fw_conf" ]] || die "$label's own firmware is registered and $_fw_conf is gone
       put it back, or boot the global firmware again: kbuildlab firmware global $label"
        [[ "$(sha256sum <"$_fw_conf" | cut -c1-64)" == "$(head -1 "$reg")" ]] \
            || die "$_fw_conf changed since it was registered
       kbuildlab firmware own $label checks and builds it again"
        _fw_src="$(kbl_norm_src "$(kbl_conf_get "$_fw_conf" SRC)")" || die "$_fw_conf: SRC is not an absolute path"
        _fw_build="$(kbl_norm_src "$(kbl_conf_get "$_fw_conf" BUILD)")" || die "$_fw_conf: BUILD is not an absolute path"
        _fw_stamp="$(kbl_tree_data "$tree")/firmware.stamp"
        _fw_log="$(kbl_tree_data "$tree")/firmware.log"
    else
        _fw_origin=global
        _fw_conf="$KBL_REPO/presets/firmware/$_fw_arch.conf"
        [[ -f "$_fw_conf" ]] || die "kbuildlab has no global firmware for $_fw_arch (no $_fw_conf)
       give $label its own: write $tree/firmware.conf, then kbuildlab firmware own $label"
        name="$(kbl_conf_get "$_fw_conf" NAME)"
        [[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die "$_fw_conf: NAME is '$name'; it names the source's directory"
        _fw_src="$KBL_DATA_HOME/firmware/$name/src"
        _fw_build="$KBL_DATA_HOME/firmware/$name/$_fw_arch"
        _fw_stamp="$KBL_DATA_HOME/firmware/$name/$_fw_arch.stamp"
        _fw_log="$KBL_DATA_HOME/firmware/$name/$_fw_arch.log"
    fi
    for k in $(sed -n 's/^[[:space:]]*\([A-Za-z_][A-Za-z0-9_]*\)[[:space:]]*=.*/\1/p' "$_fw_conf"); do
        [[ " $_KBL_FW_KEYS " == *" $k "* ]] || die "$_fw_conf states $k, which is not a firmware key ($_KBL_FW_KEYS)"
    done
    v="$(kbl_conf_get "$_fw_conf" IMAGE)"
    [[ -n "$v" && "$v" != /* && "$v" != *..* ]] || die "$_fw_conf: IMAGE is '$v'; it is the file make builds, named from BUILD"
    _fw_image="$_fw_build/$v"
    v="$(kbl_conf_get "$_fw_conf" SYMBOLS)"
    [[ "$v" != /* && "$v" != *..* ]] || die "$_fw_conf: SYMBOLS is '$v'; it is a file make builds, named from BUILD"
    _fw_symbols="${v:+$_fw_build/$v}"
}

# The workspace is where `init` clones new trees and `sync` keeps its mirror.
# Handed in, or recorded once.  Never searched for.  Commands that work on a
# registered tree do not need one.
kbl_workspace() {
    local d
    if [[ -n "${KBL_WORKSPACE:-}" ]]; then
        d="$KBL_WORKSPACE"
    elif [[ -r "$KBL_CONFIG_HOME/workspace" ]]; then
        d="$(<"$KBL_CONFIG_HOME/workspace")"
    else
        die "no workspace. Set \$KBL_WORKSPACE, or record one:
       kbuildlab init --workspace DIR"
    fi
    [[ -d "$d" ]] || die "workspace does not exist: $d"
    (cd -P "$d" && pwd)
}

# The workspace if one is recorded, else nothing and status 1, without a message.
kbl_workspace_opt() {
    local d="${KBL_WORKSPACE:-}"
    [[ -z "$d" && -r "$KBL_CONFIG_HOME/workspace" ]] && d="$(<"$KBL_CONFIG_HOME/workspace")"
    [[ -n "$d" && -d "$d" ]] || return 1
    (cd -P "$d" && pwd)
}

# A directory is a tree when it holds a tree.conf.  One rule, so every command
# answers the same way.
kbl_is_tree() { [[ -f "$1/tree.conf" ]]; }

# A kernel source root, recognised by content and not by name: the clone may sit
# in a directory called anything ('kernel', 'linux', 'dummy').  The top-level
# kernel Makefile carries the VERSION/PATCHLEVEL/SUBLEVEL block, and a real tree
# also has arch/ and a top-level Kbuild -- together an unambiguous fingerprint.
kbl_is_ksrc() {
    local d="$1"
    [[ -d "$d/arch" && -f "$d/Kbuild" && -f "$d/Makefile" ]] || return 1
    grep -qE '^[[:space:]]*VERSION[[:space:]]*=' "$d/Makefile" 2>/dev/null \
        && grep -qE '^[[:space:]]*PATCHLEVEL[[:space:]]*=' "$d/Makefile" 2>/dev/null \
        && grep -qE '^[[:space:]]*SUBLEVEL[[:space:]]*=' "$d/Makefile" 2>/dev/null
}

# A tree's ID is the name of its registry directory: 16 lowercase hex digits,
# drawn at random when the tree is registered and never changed after, so moving
# the source keeps it.
kbl_valid_id() { [[ "$1" =~ ^[0-9a-f]{16}$ ]]; }

kbl_new_id() {
    local id
    while :; do
        id="$(od -An -N8 -tx8 /dev/urandom | tr -d ' \n')"
        kbl_valid_id "$id" || die "cannot read random bytes from /dev/urandom"
        [[ -e "$KBL_TREES/$id" || -e "$KBL_DATA_HOME/trees/$id" || -e "$KBL_LAB/trees/$id" ]] || break
    done
    printf '%s\n' "$id"
}

kbl_trees() {
    local d
    [[ -d "$KBL_TREES" ]] || return 0
    for d in "$KBL_TREES"/*/; do kbl_is_tree "${d%/}" && basename "${d%/}"; done
}

kbl_tree_id() { basename "$1"; }
kbl_tree_data() { printf '%s\n' "$KBL_DATA_HOME/trees/$(basename "$1")"; }

kbl_tree_label() { # kbl_tree_label TREE
    local id n=12 o clash
    id="$(basename "$1")"
    while ((n < ${#id})); do
        clash=0
        for o in $(kbl_trees); do
            [[ "$o" != "$id" && "${o:0:n}" == "${id:0:n}" ]] && {
                clash=1
                break
            }
        done
        ((clash)) || break
        n=$((n + 1))
    done
    printf '%s\n' "${id:0:n}"
}

_kbl_labels() { # _kbl_labels ID...
    local id out=""
    for id in "$@"; do out+="${out:+ }$(kbl_tree_label "$KBL_TREES/$id")"; done
    printf '%s\n' "$out"
}

kbl_trees_by_id() { # kbl_trees_by_id PREFIX
    local want="${1,,}" t
    [[ "$want" =~ ^[0-9a-f]{4,16}$ ]] || return 0
    for t in $(kbl_trees); do [[ "$t" == "$want"* ]] && printf '%s\n' "$t"; done
    return 0
}

# A tree's NAME (tree.conf) tells trees of one kernel version apart in `trees`
# and names the tree wherever an ID does.  It is up to 32 letters, digits, '.',
# '_', '+' or '-', not starting with '-' and not 4 to 16 hex digits, which would
# read as an ID prefix.  kmx accepts every such name.
KBL_NAME_MAX=32
kbl_valid_name() { # kbl_valid_name NAME
    local n="$1"
    ((${#n} >= 1 && ${#n} <= KBL_NAME_MAX)) || return 1
    [[ "$n" =~ ^[A-Za-z0-9._+][A-Za-z0-9._+-]*$ ]] || return 1
    ! [[ "$n" =~ ^[0-9a-fA-F]{4,16}$ ]]
}

kbl_trees_by_name() { # kbl_trees_by_name NAME
    local t
    kbl_valid_name "$1" || return 0
    for t in $(kbl_trees); do [[ "$(kbl_tree_get "$KBL_TREES/$t" NAME)" == "$1" ]] && printf '%s\n' "$t"; done
    return 0
}

# SRC as one absolute path: a leading ~ expanded, then symlinks, . and ..
# resolved whether or not it exists yet.  Nothing and status 1 when it is empty
# or relative.  Every reader of SRC goes through here, so none can disagree.
kbl_norm_src() { # kbl_norm_src VALUE
    local s="${1:-}"
    case "$s" in "~") s="$HOME" ;; "~"/*) s="$HOME/${s#\~/}" ;; esac
    [[ "$s" == /* ]] || return 1
    readlink -m -- "$s"
}

# The registered tree whose source holds PATH (the longest source wins).
_kbl_owning_tree() {
    local p t s best="" bestlen=0
    p="$(readlink -f -- "$1" 2>/dev/null)" || return 1
    [[ -n "$p" ]] || return 1
    for t in $(kbl_trees); do
        s="$(kbl_norm_src "$(kbl_tree_get "$KBL_TREES/$t" SRC)")" || continue
        if [[ "$p" == "$s" || "$p" == "$s"/* ]] && [[ ${#s} -gt $bestlen ]]; then
            best="$KBL_TREES/$t"
            bestlen=${#s}
        fi
    done
    [[ -n "$best" ]] && printf '%s\n' "$best"
}

# The registered tree whose source is DIR's immediate child, when exactly one
# is: the directory a source was cloned into, such as <tree>/ for <tree>/kernel.
_kbl_child_tree() { # _kbl_child_tree DIR
    local p t s hit="" n=0
    p="$(readlink -f -- "$1" 2>/dev/null)" && [[ -n "$p" && -d "$p" ]] || return 1
    for t in $(kbl_trees); do
        s="$(kbl_norm_src "$(kbl_tree_get "$KBL_TREES/$t" SRC)")" || continue
        [[ "$(dirname "$s")" == "$p" ]] && {
            hit="$KBL_TREES/$t"
            n=$((n + 1))
        }
    done
    [[ $n -eq 1 ]] && printf '%s\n' "$hit"
}

_kbl_no_tree() {
    local -a have=()
    mapfile -t have < <(kbl_trees)
    die "$1${have[0]:+
       trees: $(_kbl_labels "${have[@]}") (kbuildlab trees describes them)}"
}

# Resolve what the user named to a tree: an ID or a unique prefix of one (4 or
# more hex digits), its NAME, a path inside a registered source (or the registry
# directory itself, or the directory holding exactly one source), or, given
# nothing, the tree the current directory belongs to and then the only tree there
# is.  A word that is an existing path is read as the path.  Prints the registry
# directory.
kbl_tree() {
    local want="${1:-}" t n
    local -a all=() hits=()
    if [[ -n "$want" ]]; then
        if [[ ! -e "$want" ]]; then
            mapfile -t hits < <(kbl_trees_by_id "$want")
            [[ ${#hits[@]} -gt 1 ]] && die "the ID prefix '$want' matches several trees: $(_kbl_labels "${hits[@]}")"
            [[ ${#hits[@]} -eq 0 ]] && mapfile -t hits < <(kbl_trees_by_name "$want")
            case ${#hits[@]} in
                1)
                    printf '%s\n' "$KBL_TREES/${hits[0]}"
                    return 0
                    ;;
                0) _kbl_no_tree "'$want' is neither the ID or NAME of a registered tree nor a path" ;;
                *) die "the NAME '$want' belongs to several trees: $(_kbl_labels "${hits[@]}"); give one's ID" ;;
            esac
        fi
        t="$(readlink -f -- "$want")"
        if [[ "$(dirname "$t")" == "$(readlink -f -- "$KBL_TREES" 2>/dev/null)" ]] && kbl_is_tree "$t"; then
            printf '%s\n' "$KBL_TREES/$(basename "$t")"
            return 0
        fi
        t="$(_kbl_owning_tree "$want")" && {
            printf '%s\n' "$t"
            return 0
        }
        t="$(_kbl_child_tree "$want")" && {
            printf '%s\n' "$t"
            return 0
        }
        _kbl_no_tree "'$want' is not inside the source of any registered tree"
    fi
    t="$(_kbl_owning_tree "$PWD")" && {
        printf '%s\n' "$t"
        return 0
    }
    t="$(_kbl_child_tree "$PWD")" && {
        printf '%s\n' "$t"
        return 0
    }
    mapfile -t all < <(kbl_trees)
    case ${#all[@]} in
        0) die "no trees are registered. Create one: kbuildlab init DIR --arch ARCH,
       or register a kernel source you have: kbuildlab add DIR" ;;
        1) printf '%s\n' "$KBL_TREES/${all[0]}" ;;
        *)
            n="$(_kbl_labels "${all[@]}")"
            die "several trees are registered -- give one's ID: $n"
            ;;
    esac
}

# A path from tree.conf: absolute, ~/-relative, or relative to the tree's data
# directory, where the files a tree's runs produce live.
kbl_tree_path() { # kbl_tree_path TREE VALUE
    local v="$2"
    case "$v" in
        "") return 0 ;;
        /*) printf '%s\n' "$v" ;;
        "~"/*) printf '%s\n' "$HOME/${v#\~/}" ;;
        *) printf '%s\n' "$(kbl_tree_data "$1")/$v" ;;
    esac
}

# --- the tree's own description ----------------------------------------------
# Read from the tree, never inferred from its directory name: renaming a
# directory must not change what gets built.
#
# tree.conf grammar.  kbl_tree_get is the reference, and the other reader
# (treeinfo.py's conf_get, which clangd.py's tree_conf_get calls) must give the
# same answers on tests/tree-conf-vectors.json:
#   KEY, optional blanks, '=', optional blanks, VALUE; the first such line wins.
#   A VALUE that starts with '"' runs to the next '"'; any other ends at the
#   first '#', trailing blanks stripped.
# kbl_conf_get reads any file in that grammar, such as a boards/<name>.conf.
kbl_tree_get() { kbl_conf_get "$1/tree.conf" "$2"; }
kbl_conf_get() { # kbl_conf_get FILE KEY
    local file="$1" key="$2" v
    v="$(sed -n "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*//p" "$file" | head -1)"
    if [[ "$v" == \"* ]]; then
        v="${v#\"}"
        v="${v%%\"*}"
    else
        v="${v%%#*}"
        v="${v%"${v##*[![:space:]]}"}"
    fi
    printf '%s\n' "$v"
}

# A board's DTB may name several device trees, because kernel versions build the
# same board under different names: the first one this source has built counts.
kbl_board_dtb() { # kbl_board_dtb BOARD_CONF SOURCE
    local -a names
    local name
    read -r -a names <<<"$(kbl_conf_get "$1" DTB)"
    for name in ${names[@]+"${names[@]}"}; do
        [[ "$name" == /* ]] || name="$2/$name"
        [[ -f "$name" ]] || continue
        printf '%s\n' "$name"
        return 0
    done
    return 1
}

# Every key tree.conf states, each once, in order of first appearance.
kbl_tree_keys() {
    sed -n 's/^[[:space:]]*\([A-Za-z_][A-Za-z0-9_]*\)[[:space:]]*=.*/\1/p' "$1/tree.conf" \
        | awk '!seen[$0]++'
}

# The architecture as kbuildlab names it everywhere else: aarch64 is read as arm64.
kbl_tree_arch() {
    local a
    a="$(kbl_tree_get "$1" ARCH)"
    case "$a" in
        arm64 | aarch64) printf 'arm64\n' ;;
        riscv64 | x86_64) printf '%s\n' "$a" ;;
        "") die "$1/tree.conf states no ARCH" ;;
        *) die "$1/tree.conf states ARCH=$a, which is not one of arm64, riscv64, x86_64" ;;
    esac
}

# How a tree's runs boot when no --boot says: its BOOT, else the BOOT its arch's
# template states (templates/tree.conf.ARCH: the firmware a board of that arch
# boots through), else direct.  run, attach, dt, drivers and trees all ask here.
kbl_tree_boot() { # kbl_tree_boot TREE
    local b arch
    b="$(kbl_tree_get "$1" BOOT)"
    if [[ -z "$b" ]]; then
        arch="$(kbl_tree_arch "$1")" || exit 1
        b="$(kbl_conf_get "${KBL_REPO}/templates/tree.conf.$arch" BOOT)"
    fi
    printf '%s\n' "${b:-direct}"
}

# The kernel source a tree builds: SRC in its tree.conf, an absolute path.
kbl_tree_src() {
    local tree="$1" s n
    s="$(kbl_tree_get "$tree" SRC)"
    [[ -n "$s" ]] || die "$tree/tree.conf states no SRC (the kernel source directory)
       kbuildlab set $(kbl_tree_label "$tree") SRC=/path/to/linux"
    n="$(kbl_norm_src "$s")" || die "$tree/tree.conf states SRC=$s, which is not an absolute path"
    printf '%s\n' "$n"
}

# The kernel source of a tree, for a command that reads or builds it.  A source
# that is gone is reported as gone, with the two ways out, instead of as the
# first file a later step misses.
kbl_tree_ksrc() { # kbl_tree_ksrc TREE
    local tree="$1" src label
    src="$(kbl_tree_src "$tree")" || exit 1
    label="$(kbl_tree_label "$tree")"
    [[ -d "$src" ]] || die "the source of $label is gone: $src
       kbuildlab sync $label clones it again; kbuildlab rm $label unregisters the tree"
    kbl_is_ksrc "$src" || die "the SRC of $label is not a kernel source: $src
       kbuildlab set $label SRC=/path/to/linux"
    printf '%s\n' "$src"
}

# --- per-run state -----------------------------------------------------------
# Where `run` records what it started and `attach`, `drgn`, `resume` and
# `trees` read it back.  A path, not a constant, because it is a contract
# between them and moving it must be one coordinated change.
#
# The default stays /dev/shm rather than $XDG_RUNTIME_DIR, and that is a
# measured choice: /run/user/<uid> is 1.55 GB on this host while /dev/shm is
# 7.6 GB, and a run copies an 88-139 MB boot image beside the state file.  A
# dozen guests would fill XDG_RUNTIME_DIR, and the damage would land on the
# user's other services rather than on this tool.  XDG_RUNTIME_DIR is also
# removed at last logout, which would delete the state out from under a guest
# started with nohup.
kbl_statedir() {
    local d="${KBL_STATE_DIR:-/dev/shm}"
    [[ -d "$d" ]] || die "state directory does not exist: $d (set \$KBL_STATE_DIR)"
    d="$(cd -P -- "$d" && pwd)" || return 1
    kbl_state_safe "the state directory" "$d"
    printf '%s\n' "$d"
}

kbl_port() {
    [[ "$1" =~ ^[0-9]{1,5}$ ]] && ((10#$1 >= 1 && 10#$1 <= 65535)) || return 1
    printf '%d\n' "$((10#$1))"
}

kbl_run_record() {
    [[ -f "$1" && -O "$1" && ! -L "$1" && -r "$1" ]]
}

kbl_elf_build_id() {
    [[ -f "$1" ]] && command -v readelf >/dev/null 2>&1 || return 1
    LC_ALL=C readelf -n -- "$1" 2>/dev/null | awk '!found && $1 == "Build" && $2 == "ID:" {print $3; found=1}'
}

# The gdb port a running qemu-system process carries, or nothing.  Read from
# /proc, never from a state file: a process is the only first-hand evidence that
# a guest is alive, and the state file can outlive it.
#
# Both spellings qemu accepts: `-gdb tcp::PORT`, `-gdb tcp:HOST:PORT`, and on
# 1234 the `-s` shorthand.  argv is read NUL-separated so an argument boundary is
# never guessed from spacing.
kbl_qemu_gdb_port() {
    local pid="$1" f="/proc/$1/cmdline"
    [[ -r "$f" ]] || return 1
    local -a argv=()
    mapfile -d '' -t argv <"$f" 2>/dev/null || return 1
    [[ ${#argv[@]} -gt 0 ]] || return 1
    [[ "$(basename -- "${argv[0]}")" == qemu-system-* ]] || return 1
    local i
    for ((i = 0; i < ${#argv[@]}; i++)); do
        case "${argv[i]}" in
            -gdb)
                local v="${argv[i + 1]:-}"
                [[ "$v" == tcp:* ]] && {
                    kbl_port "${v##*:}"
                    return $?
                }
                ;;
            -s)
                printf '1234\n'
                return 0
                ;;
        esac
    done
    return 1
}

# The ADDRESS a live qemu's gdbstub is bound to, from its own `-gdb tcp:HOST:PORT`.
# Empty means it was spelled without a host, which binds every interface.
kbl_qemu_gdb_bind() {
    local v
    v="$(kbl_qemu_arg "$1" -gdb 2>/dev/null)" || return 0
    [[ "$v" == tcp:* ]] || return 0
    v="${v#tcp:}"
    printf '%s\n' "${v%:*}"
}

# One argv value by option name, for a live qemu (e.g. -machine, -smp).
kbl_qemu_arg() {
    local pid="$1" want="$2" f="/proc/$1/cmdline"
    [[ -r "$f" ]] || return 1
    local -a argv=()
    mapfile -d '' -t argv <"$f" 2>/dev/null || return 1
    local i
    for ((i = 0; i < ${#argv[@]}; i++)); do
        [[ "${argv[i]}" == "$want" ]] && {
            printf '%s\n' "${argv[i + 1]:-}"
            return 0
        }
    done
    return 1
}

kbl_qemu_has_flag() {
    local pid="$1" want="$2" f="/proc/$1/cmdline" a
    [[ -r "$f" ]] || return 1
    local -a argv=()
    mapfile -d '' -t argv <"$f" 2>/dev/null || return 1
    for a in "${argv[@]}"; do [[ "$a" == "$want" ]] && return 0; done
    return 1
}

# /proc/PID/stat field 22 (starttime).  Together with the pid this is a key that
# survives pid reuse, which "is that pid still alive?" alone does not.
#
# Parsed from after the LAST ') ' rather than by column number: comm sits in
# parentheses and may contain BOTH spaces and parentheses, so a shortest-match
# cut lands inside comm and shifts every field after it -- which this did, and
# then returned 0 for the very key that exists to survive pid reuse.  qemu's
# comm is truncated to 15 characters ("qemu-system-aar") and has none today, but
# a rule that happens to work is not a rule.
kbl_proc_starttime() {
    local f="/proc/$1/stat" line rest
    [[ -r "$f" ]] || return 1
    { read -r line <"$f"; } 2>/dev/null || return 1
    rest="${line##*) }"
    local -a fields
    read -ra fields <<<"$rest"
    [[ "${fields[0]:-}" != Z && "${fields[0]:-}" != X && -n "${fields[19]:-}" ]] || return 1
    printf '%s\n' "${fields[19]}"
}

# Is a debugger already on this gdbstub?  Answered from /proc alone.
#
# NOT by connecting.  A bare TCP connect -- not one RSP byte sent -- PAUSES a
# running guest: measured on qemu 11.1.1, QMP query-status goes from
# running:true to status:paused and stays paused after the socket is closed.  A
# probe that asks "is anyone attached?" would therefore stop the user's guest
# and leave it stopped.  Nothing in this file may open that port.
#
# The evidence is an intersection.  Take the socket inodes qemu's own fds hold,
# and the inodes of ESTABLISHED rows on this port in /proc/net/tcp{,6}: an inode
# in both means qemu accepted that connection.  Ownership matters because the
# gdbstub listens with a backlog and keeps listening after it accepts, so a
# SECOND client completes its handshake and shows as ESTABLISHED while qemu does
# not hold it -- it is queued, waiting for the first to leave.  Counting bare
# ESTABLISHED rows reports that queued client as attached.
#
# Both address families are read: `-gdb tcp::N` binds 0.0.0.0 and [::], so a
# client from ::1 appears only in /proc/net/tcp6.
#
# Prints one of: attached | attached +N waiting | waiting | - | unknown
# `bind` is the address the stub is on ("" or a wildcard means any).  It matters:
# the stub now binds 127.0.0.1 by default, so an ESTABLISHED socket whose LOCAL
# port happens to be the same number on a different address has nothing to do
# with it -- and counting it reported a waiting client on a guest nobody had
# touched.
# Is the run that claimed this port still setting it up?  pid AND start time,
# because a pid alone is not an identity: a reused one would make a dead run's
# claim look live for ever, and its 88-139 MB boot image would never be reclaimed.
kbl_launcher_alive() {
    local f="$1" lp ls now
    lp="$(kbl_state_get "$f" KBL_LAUNCHER_PID)" || return 1
    [[ "$lp" =~ ^[1-9][0-9]*$ ]] && kill -0 "$lp" 2>/dev/null || return 1
    ls="$(kbl_state_get "$f" KBL_LAUNCHER_START)"
    [[ -n "$ls" ]] || return 0 # older record: pid is all there is
    now="$(kbl_proc_starttime "$lp")" || return 1
    [[ "$now" == "$ls" ]]
}

kbl_gdb_attached() {
    local port="$1" pid="${2:-}" bind="${3:-}" hexport hexaddr=""
    hexport="$(printf '%04X' "$port")"
    case "$bind" in
        "" | "0.0.0.0" | "::" | "[::]" | "*") hexaddr="" ;; # any address
        "127.0.0.1" | "localhost") hexaddr="0100007F" ;;    # LE, as /proc prints it
        *) if [[ "$bind" =~ ^([0-9]+)\.([0-9]+)\.([0-9]+)\.([0-9]+)$ ]]; then
            hexaddr="$(printf '%02X%02X%02X%02X' "${BASH_REMATCH[4]}" "${BASH_REMATCH[3]}" \
                "${BASH_REMATCH[2]}" "${BASH_REMATCH[1]}")"
        fi ;;
    esac
    local -A own=()
    if [[ -n "$pid" && -r "/proc/$pid/fd" ]]; then
        local l t
        for l in /proc/$pid/fd/*; do
            t="$(readlink -- "$l" 2>/dev/null)" || continue
            [[ "$t" == socket:\[*\] ]] || continue
            t="${t#socket:[}"
            t="${t%]}"
            own["$t"]=1
        done
    elif [[ -n "$pid" ]]; then
        printf 'unknown\n'
        return 0 # another uid's process; do not guess
    else
        printf 'unknown\n'
        return 0 # no owning qemu found for this port
    fi
    local mine=0 queued=0 f line local_a st ino rest
    for f in /proc/net/tcp /proc/net/tcp6; do
        [[ -r "$f" ]] || continue
        while read -r _sl local_a _rem st rest; do
            [[ "$st" == "01" ]] || continue # 01 = ESTABLISHED
            [[ "${local_a##*:}" == "$hexport" ]] || continue
            # tcp6 rows print an IPv4-mapped address as a 32-hex-digit value, so
            # only compare when the widths match; a mismatch there is not evidence
            # of anything and the row is kept rather than silently dropped.
            if [[ -n "$hexaddr" && ${#local_a} -eq 13 && "${local_a%%:*}" != "$hexaddr" ]]; then
                continue
            fi
            # inode is the 10th field overall, i.e. the 6th of what is left
            # after sl/local/rem/st have been consumed above.
            set -- $rest
            ino="${6:-}"
            [[ -n "$ino" ]] || continue
            if [[ -n "${own[$ino]:-}" ]]; then mine=$((mine + 1)); else queued=$((queued + 1)); fi
        done < <(tail -n +2 "$f")
    done
    if [[ $mine -gt 0 && $queued -gt 0 ]]; then
        printf 'attached +%d waiting\n' "$queued"
    elif [[ $mine -gt 0 ]]; then
        printf 'attached\n'
    elif [[ $queued -gt 0 ]]; then
        printf 'waiting\n'
    else printf -- '-\n'; fi
}

# Every live guest that exposes a gdbstub, one record per line, fields separated
# by \x1f (ASCII US):  port pid starttime frozen qbin statefile tree name boot kaslr ssh
#
# Not tab.  Tab is an IFS *whitespace* character, so `read` collapses a run of
# them into one delimiter -- and a record with an empty middle field (a guest
# with no ssh port, or one this tool did not start and so has no boot mode for)
# would silently shift every field after it.  The symptom is a table that reads
# plausibly with the wrong values in the wrong columns.  US is not whitespace,
# and cannot occur in a path or a tree name.
#
# Liveness comes from /proc and only from /proc.  A state file is then joined to
# a live row and used for the facts /proc cannot carry -- which tree this is, and
# what the firmware chain was told -- but it never creates a row of its own, so a
# file left behind by a dead guest cannot invent an instance.  A file whose
# recorded pid+starttime disagrees with the process actually on that port
# describes a previous run and is ignored rather than trusted.
# A value that would not survive the line-oriented state file.  The record format
# is one KEY=VALUE per line, so a newline inside a value ends the value early and
# the reader takes the first line as the whole thing -- a tree path silently
# truncated to its first line, which then matches nothing and leaves the operator
# unable to attach to their own guest by any name.  Refused where it is written,
# not discovered where it is read.
kbl_state_safe() { # kbl_state_safe WHAT VALUE
    case "$2" in *$'\n'* | *$'\r'* | *$'\x1f'*)
        die "$1 contains a control character, which the run state cannot carry"
        ;;
    esac
}

kbl_instances() {
    local sd
    sd="$(kbl_statedir)" || return 1
    local d pid port start frozen qbin sf tree name boot kaslr ssh
    for d in /proc/[0-9]*; do
        { IFS= read -r -d '' qbin <"$d/cmdline"; } 2>/dev/null || continue
        qbin="${qbin##*/}"
        [[ "$qbin" == qemu-system-* ]] || continue
        pid="${d#/proc/}"
        port="$(kbl_qemu_gdb_port "$pid")" || continue
        start="$(kbl_proc_starttime "$pid")" || continue
        kbl_qemu_has_flag "$pid" -S && frozen=1 || frozen=0
        sf="$sd/kbl-run-${port}.env"
        if [[ "$(kbl_state_get "$sf" KBL_SETTING_UP)" == 1 ]] && kbl_launcher_alive "$sf"; then
            continue
        fi
        tree=""
        name=""
        boot=""
        kaslr=""
        ssh=""
        local spid sstart
        spid="$(kbl_state_get "$sf" KBL_QEMU_PID)"
        sstart="$(kbl_state_get "$sf" KBL_QEMU_START)"
        if [[ "$spid" == "$pid" && (-z "$sstart" || "$sstart" == "$start") ]]; then
            tree="$(kbl_state_get "$sf" KBL_TREE)"
            boot="$(kbl_state_get "$sf" KBL_BOOT)"
            kaslr="$(kbl_state_get "$sf" KBL_KASLR)"
            ssh="$(kbl_state_get "$sf" KBL_SSH_PORT)"
        else
            sf=""
        fi
        name="$([[ -n "$tree" ]] && kbl_tree_label "$tree")"
        printf '%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\n' \
            "$port" "$pid" "$start" "$frozen" "$qbin" "$sf" "$tree" "$name" \
            "$boot" "$kaslr" "$ssh"
    done | sort -t"$(printf '\x1f')" -k1,1n
}

# The caller holds the state directory lock while pruning or claiming ports.
kbl_prune_state() {
    local sd="$1"
    local -A live=()
    local p f fp
    while IFS=$'\x1f' read -r p _; do [[ -n "$p" ]] && live["$p"]=1; done < <(kbl_instances)
    for f in "$sd"/kbl-run-*.env "$sd"/kbl-boot-*.img "$sd"/kbl-vars-*.fd \
        "$sd"/kbl-qmp-*.sock "$sd"/kbl-wsz-*.sock "$sd"/kbl-initrd-*.cpio.gz "$sd"/kbl-tmp-* \
        "$sd"/kbl-work-*; do
        [[ -O "$f" && ! -L "$f" ]] || continue
        fp="${f##*/kbl-}"
        fp="${fp#*-}"
        fp="${fp%%.*}"
        [[ "$fp" =~ ^[0-9]+$ ]] || continue
        [[ -n "${live[$fp]:-}" ]] && continue
        kbl_launcher_alive "$sd/kbl-run-${fp}.env" && continue
        if [[ -d "$f" && "${f##*/}" == kbl-work-"$fp".* ]]; then
            rm -rf -- "$f"
        else
            rm -f -- "$f"
        fi
    done
    for f in "$sd"/kbl-ssh-*.claim "$sd"/kbl-qmp-*.claim "$sd"/kbl-persist-*.claim \
        "$sd"/kbl-sysdisk-*.claim; do
        kbl_run_record "$f" || continue
        kbl_launcher_alive "$f" || rm -f -- "$f"
    done
}

# --- which guest ------------------------------------------------------------
# `attach` and `drgn` ask the same question in the same terms, so it is answered
# once, here.  Nothing below opens the gdb port: a bare TCP connect pauses a
# running guest and leaves it paused (qemu 11.1.1, via QMP query-status).

kbl_row_fields() { # sets the _r_* variables from one kbl_instances line
    # \x1f, not tab: see kbl_instances -- tab collapses empty middle fields.
    IFS=$'\x1f' read -r _r_port _r_pid _r_start _r_frozen _r_qbin _r_sf \
        _r_tree _r_name _r_boot _r_kaslr _r_ssh <<<"$1"
}

kbl_uptime_of() { ps -o etime= -p "$1" 2>/dev/null | tr -d ' '; }

# The guest's own runstate, read from QMP.  This is the question the -S flag
# cannot answer -- how the guest was STARTED is not how it is now -- and until
# there was a QMP monitor the only way to ask was to touch the gdbstub, which
# pauses a running guest.  Empty when the run recorded no QMP port.
kbl_qmp_runstate() { # kbl_qmp_runstate STATEFILE
    local port
    port="$(kbl_state_get "$1" KBL_QMP_PORT 2>/dev/null)"
    [[ -n "$port" ]] && command -v python3 >/dev/null 2>&1 || return 0
    python3 "${KBL_REPO}/lib/qmp.py" --port "$port" --timeout 2 query-status 2>/dev/null
}

kbl_guest_table() { # kbl_guest_table ROW...
    printf '  %-3s %-6s %-6s %-16s %-7s %-6s %-8s %-10s %-20s %-8s %s\n' \
        '#' port ssh tree boot kaslr started now dbg pid uptime
    local i=0 r
    for r in "$@"; do
        i=$((i + 1))
        kbl_row_fields "$r"
        printf '  %-3s %-6s %-6s %-16s %-7s %-6s %-8s %-10s %-20s %-8s %s\n' \
            "$i" "$_r_port" "${_r_ssh:--}" "${_r_name:-?}" "${_r_boot:-?}" \
            "$(case "$_r_kaslr" in 1) echo on ;; 0) echo off ;; *) echo '?' ;; esac)" \
            "$([[ "$_r_frozen" == 1 ]] && echo frozen || echo running)" \
            "$(kbl_qmp_runstate "$_r_sf" || echo)" \
            "$(kbl_gdb_attached "$_r_port" "$_r_pid" "$(kbl_qemu_gdb_bind "$_r_pid")")" \
            "$_r_pid" "$(kbl_uptime_of "$_r_pid")"
    done
}

# The chosen kbl_instances row lands in KBL_GUEST_ROW; returns 2 when --list has
# printed its table instead.
#
# A global rather than stdout: under command substitution the function would run
# in a subshell with stdout on a pipe, so `[[ -t 1 ]]` goes false and the
# interactive chooser never runs, and `die` would exit the subshell only.
#
#   CMD        subcommand name, for messages
#   WANT_TREE  tree directory to filter by, or ""
#   PORT       gdb port to filter by, or ""
#   PORT_SET   1 if the caller was GIVEN that port rather than defaulting to it
#   FIRST      1 to take the lowest port instead of asking
#   LIST       1 to list and return 2 without choosing
kbl_pick_guest() {
    local cmd="$1" _want_tree="$2" PORT="$3" PORT_SET="$4" FIRST="$5" LIST="$6"
    KBL_GUEST_ROW=""
    if [[ $PORT_SET -eq 1 ]]; then
        PORT="$(kbl_port "$PORT")" || die "$cmd: the gdb port must be between 1 and 65535"
    fi
    local _r _treeport _n _try _pick _ports
    local -a _rows=() _byport=() _cand=()
    mapfile -t _rows < <(kbl_instances)

    # Two passes: "the port matched but the tree did not" and "nothing is on that
    # port" are different failures and get different messages.
    for _r in "${_rows[@]+"${_rows[@]}"}"; do
        kbl_row_fields "$_r"
        [[ $PORT_SET -eq 1 && "$_r_port" != "$PORT" ]] && continue
        _byport+=("$_r")
    done
    _treeport=""
    [[ -n "$_want_tree" ]] && _treeport="$(kbl_tree_get "$_want_tree" GDB_PORT)"
    for _r in "${_byport[@]+"${_byport[@]}"}"; do
        kbl_row_fields "$_r"
        if [[ -n "$_want_tree" ]]; then
            if [[ -n "$_r_tree" ]]; then
                [[ "$(readlink -f "$_r_tree")" == "$(readlink -f "$_want_tree")" ]] || continue
            else
                # A guest this tool did not start records no tree.  Only two
                # things name it: a tree AND --port given together, which is the
                # assertion that they go together, or the tree's own GDB_PORT.
                # Anything else is claimed by no name.
                if [[ $PORT_SET -eq 1 && "$_r_port" == "$PORT" ]]; then
                    :
                elif [[ -n "$_treeport" && "$_r_port" == "$_treeport" ]]; then
                    :
                else
                    continue
                fi
                _r_name="${_r_name:-$(kbl_tree_label "$_want_tree")}"
                _r="$(printf '%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s' \
                    "$_r_port" "$_r_pid" "$_r_start" "$_r_frozen" "$_r_qbin" "$_r_sf" \
                    "$_want_tree" "$_r_name" "$_r_boot" "$_r_kaslr" "$_r_ssh")"
            fi
        fi
        _cand+=("$_r")
    done

    if [[ $LIST -eq 2 ]]; then
        if [[ ${#_cand[@]} -gt 0 ]]; then
            printf '%s\n' "${_cand[@]}"
        fi
        return 0
    fi
    if [[ $LIST -eq 1 ]]; then
        if [[ ${#_cand[@]} -eq 0 ]]; then
            echo "no live guest${_want_tree:+ of $(basename "$_want_tree")}"
        else
            echo "live guests${_want_tree:+ of $(basename "$_want_tree")}:"
            kbl_guest_table "${_cand[@]}"
            # `started` is qemu's own -S flag; `now` is the live runstate, read
            # from QMP, which reaches it without touching the stub.  A guest that
            # is `paused` with no debugger on it is one a dead gdb left behind:
            # kbuildlab resume gets it back.
            echo "  started = how it was launched (-S); now = live runstate from QMP."
            echo "  paused with no dbg means a debugger died holding it: kbuildlab resume"
        fi
        return 2
    fi

    case ${#_cand[@]} in
        0)
            # A guest IS on the port that was NAMED; it is just not the tree that was
            # named with it.  Only reachable when --port was given: without it _byport
            # is every live guest on the host, and taking its first element blamed an
            # unrelated tree's guest and quoted a --port the caller never typed.
            if [[ $PORT_SET -eq 1 && ${#_byport[@]} -gt 0 ]]; then
                kbl_row_fields "${_byport[0]}"
                if [[ -n "$_r_tree" ]]; then
                    die "$cmd: --port $_r_port is running $(basename "$_r_tree"), not $(basename "$_want_tree")
       (recorded in $_r_sf when that port was started)"
                fi
                die "$cmd: :$_r_port has a live $_r_qbin (pid $_r_pid) but nothing recorded which
       tree it is, so it cannot be matched against $(basename "$_want_tree").  Name it:
       kbuildlab $cmd <tree> --port $_r_port"
            fi
            if [[ $PORT_SET -eq 1 ]]; then
                if [[ -n "$(ss -ltnH "sport = :${PORT}" 2>/dev/null)" ]]; then
                    die "$cmd: :$PORT is listening but no readable qemu-system process holds it
       (another user's, or not a guest).  Refusing to guess which tree that is."
                fi
                die "$cmd: nothing on :$PORT -- no qemu-system process carries -gdb for it,
       and nothing is listening there"
            fi
            die "$cmd: no live guest${_want_tree:+ of $(basename "$_want_tree")} -- no qemu-system
       process carries a gdb port recorded as this tree.  Start one:
       kbuildlab run ${_want_tree:+$(basename "$_want_tree")}"
            ;;
        1)
            KBL_GUEST_ROW="${_cand[0]}"
            return 0
            ;;
        *)
            if [[ $FIRST -eq 1 ]]; then
                KBL_GUEST_ROW="${_cand[0]}"
                return 0 # kbl_instances sorts by port
            elif [[ -t 0 && -t 1 ]]; then
                echo "several live guests${_want_tree:+ of $(basename "$_want_tree")}:"
                kbl_guest_table "${_cand[@]}"
                if command -v fzf >/dev/null 2>&1; then
                    _pick="$({ kbl_guest_table "${_cand[@]}"; } | fzf --header-lines=1 --no-multi \
                        --prompt="$cmd which? " --height=40% --reverse)" || _pick=""
                    [[ -n "$_pick" ]] || die "$cmd: cancelled"
                    _n="$(awk '{print $1}' <<<"$_pick")"
                else
                    _n=""
                    for _try in 1 2 3; do
                        read -r -p "  $cmd which? [1-${#_cand[@]}, q to cancel] " _n || _n=q
                        [[ "$_n" == q || -z "$_n" ]] && die "$cmd: cancelled"
                        [[ "$_n" =~ ^[0-9]+$ && "$_n" -ge 1 && "$_n" -le ${#_cand[@]} ]] && break
                        _n=""
                        echo "  not one of 1-${#_cand[@]}"
                    done
                fi
                [[ -n "$_n" ]] || die "$cmd: no choice made"
                KBL_GUEST_ROW="${_cand[$((_n - 1))]}"
                return 0
            else
                _ports=""
                for _r in "${_cand[@]}"; do
                    kbl_row_fields "$_r"
                    _ports="$_ports --port $_r_port"
                done
                die "$cmd: ${#_cand[@]} live instances${_want_tree:+ of $(basename "$_want_tree")} and stdin
       is not a terminal, so the chooser cannot run.  Name one:$_ports"
            fi
            ;;
    esac
}

# One KBL_ key out of a run-state file.  Read, never sourced.
kbl_state_get() { # kbl_state_get FILE KEY
    kbl_run_record "$1" || return 1
    local line
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" == "$2="* ]] || continue
        printf '%s\n' "${line#*=}"
        return 0
    done <"$1"
    return 0
}
