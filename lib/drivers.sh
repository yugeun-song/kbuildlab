# `drivers`: a tree builds every device driver its source has (DRIVERS=all), or
# only those its guests bind (DRIVERS=guest, the default).  Sourced by
# bin/kbuildlab after lib/build.sh.

_drv_mode() { # _drv_mode TREE: its DRIVERS (guest unless stated) in _KBL_DRV_MODE
    _KBL_DRV_MODE="$(kbl_tree_get "$1" DRIVERS)"
    _KBL_DRV_MODE="${_KBL_DRV_MODE:-guest}"
    [[ "$_KBL_DRV_MODE" == guest || "$_KBL_DRV_MODE" == all ]] \
        || die "DRIVERS in $1/tree.conf is '$_KBL_DRV_MODE'; it is guest or all (kbuildlab drivers guest|all sets it)"
}

_drv_work() { printf '%s\n' "$(kbl_tree_data "$1")/drivers"; }
_drv_record() { printf '%s\n' "${KBL_LAB}/trees/$(kbl_tree_id "$1")/drivers"; }
_drv_srcarch() { case "$1" in x86_64) echo x86 ;; riscv64) echo riscv ;; *) echo "$1" ;; esac; }

_drv_boards() { # _drv_boards TREE: the boards whose KCONFIG its .config carries
    local tree="$1" arch src b s ok config="${2:-}"
    arch="$(kbl_tree_arch "$tree")" || exit 1
    src="$(kbl_tree_src "$tree")" || exit 1
    config="${config:-$src/.config}"
    for b in "$KBL_REPO"/boards/*.conf; do
        [[ -f "$b" && "$(kbl_conf_get "$b" ARCH)" == "$arch" ]] || continue
        ok=1
        for s in $(kbl_conf_get "$b" KCONFIG); do grep -Eqx "${s}=[ym]" "$config" 2>/dev/null || ok=0; done
        [[ $ok -eq 1 ]] && basename "$b" .conf
    done
    return 0
}

_drv_named() { # _drv_named TREE [CONFIG REQUESTED]
    local tree="$1" config="${2:-}" requested="${3:-}" board
    requested="${requested:-$(_drv_work "$tree")/requested.config}"
    [[ ! -f "$requested" ]] || printf '%s\n' "$requested"
    while IFS= read -r board; do
        printf '%s\n' "$KBL_REPO/boards/$board.conf"
    done < <(_drv_boards "$tree" "$config")
}

# The machines a scan boots: the tree's own with every controller kbuildlab
# attaches and, where the machine and the .config have one, its IOMMU; a tree
# that turned its IOMMU off but carries its own device tree is booted on that
# tree without the IOMMU and once more on the machine's with it; each board.
_drv_profiles() { # _drv_profiles TREE
    local tree="$1" arch machine iommu=0 own=0 boot b sym="" src
    arch="$(kbl_tree_arch "$tree")" || exit 1
    src="$(kbl_tree_src "$tree")" || exit 1
    machine="$(kbl_tree_get "$tree" MACHINE)"
    case "$arch:${machine%%,*}" in
        x86_64:q35 | x86_64:pc-q35-*) sym=CONFIG_INTEL_IOMMU ;;
        arm64:virt | arm64:virt-*) sym=CONFIG_ARM_SMMU_V3 ;;
        riscv64:virt | riscv64:virt-*) [[ ",$machine," == *,aia=aplic-imsic,* ]] && sym=CONFIG_RISCV_IOMMU_PCI ;;
    esac
    [[ -n "$sym" ]] && grep -Eqx "${sym}=y" "$src/.config" 2>/dev/null && iommu=1
    boot="$(kbl_tree_boot "$tree")"
    [[ -f "$(kbl_tree_data "$tree")/dt/$boot/attached" ]] && own=1
    # Such a kernel reaches the IOMMU only through the tree's own device tree, and
    # that states the IOMMU only when tree.conf does.
    if [[ $iommu -eq 1 && "$arch" != x86_64 ]] && ! _dt_reads_iommu_map "$src"; then
        [[ $own -eq 1 && "$(kbl_tree_get "$tree" IOMMU)" == 1 ]] || iommu=0
    fi
    if [[ $iommu -eq 1 && "$(kbl_tree_get "$tree" IOMMU)" != 1 && $own -eq 1 ]]; then
        printf '%s\n' "machine --emulate" "machine-iommu --emulate --iommu --no-dtb"
    elif [[ $iommu -eq 1 ]]; then
        printf '%s\n' "machine --emulate --iommu"
    else
        printf '%s\n' "machine --emulate"
    fi
    while IFS= read -r b; do printf '%s\n' "board-$b --board $b"; done < <(_drv_boards "$tree")
}

_drv_idle() { # _drv_idle TREE: no guest of it runs on the disks a boot here takes
    local port _p _s _f _q _sf t _rest
    while IFS=$'\x1f' read -r port _p _s _f _q _sf t _rest; do
        [[ -n "$t" && "$(basename "$t")" == "$(kbl_tree_id "$1")" ]] \
            && die "a guest of $(kbl_tree_label "$1") runs (gdb port $port); stop it first, it holds the disks this boots"
    done < <(kbl_instances)
    return 0
}

# Keep the complete configuration when there is no scan. Apply a scanned
# profile only after Kconfig settles it and the requested values survive.
_drv_trim() { # _drv_trim TREE [CONFIG WORK STATE]
    local tree="$1" src arch work rec config="${2:-}" state="${4:-}" _KBL_ACTIVE_IMAGE _KBL_ACTIVE_TREE="$1"
    local -a named=()
    src="$(kbl_tree_src "$tree")" || exit 1
    arch="$(kbl_tree_arch "$tree")" || exit 1
    config="${config:-$src/.config}"
    work="${3:-$(_drv_work "$tree")}"
    state="${state:-$(_config_state "$tree")}"
    rec="$(_drv_record "$tree")"
    rm -f "$work/trim.json" "$work/full.config" "$work/guest.config"
    _drv_mode "$tree"
    if [[ "$_KBL_DRV_MODE" == all ]]; then
        say "drivers      every one the source has (DRIVERS=all)"
        return 0
    fi
    if [[ ! -s "$rec" ]]; then
        say "drivers      every one: no guest of $(kbl_tree_label "$tree") was scanned yet (kbuildlab drivers scan $(kbl_tree_label "$tree"))"
        return 0
    fi
    mkdir -p "$work" || die "cannot write $work"
    python3 -B "$KBL_REPO/lib/preset.py" fragment --state "$state" >"$work/requested.config" || return 1
    _KBL_ACTIVE_IMAGE="$(_tree_image "$tree")"
    _container_run "$src" || exit 1
    _kmake_args "$tree"
    mapfile -t named < <(_drv_named "$tree" "$config" "$work/requested.config")
    if ! python3 "$KBL_REPO/lib/drivers.py" trim --source "$src" --srcarch "$(_drv_srcarch "$arch")" \
        --config "$config" --work "$work" --needs "$rec" --named "${named[@]}" \
        --olddefconfig "$(printf '%q ' "${_KBL_RUN[@]}" "${_KBL_MAKE[@]}")" | sed 's/^/  /'; then
        rm -f "$work/trim.json" "$work/full.config" "$work/guest.config"
        warn "drivers: Kconfig could not settle the guest profile for $(kbl_tree_label "$tree") (above)"
        return 1
    fi
    python3 -B "$KBL_REPO/lib/preset.py" verify --source "$src" --state "$state" --config "$work/guest.config" \
        --stage "driver trimming" || return 1
    cp -f "$work/guest.config" "$config" || die "cannot write $config"
    if [[ -z "${2:-}" ]]; then _config_policy verify "$tree" "$config" --seal || return 1; fi
}

# Put the full answers back into .config, with what was set there by hand since.
_drv_untrim() { # _drv_untrim TREE [CONFIG WORK]
    local src work config
    src="$(kbl_tree_src "$1")" || exit 1
    work="${3:-$(_drv_work "$1")}"
    config="${2:-$src/.config}"
    [[ -f "$work/trim.json" && -f "$config" ]] || return 0
    python3 "$KBL_REPO/lib/drivers.py" untrim --config "$config" --work "$work" \
        || die "cannot put the full configuration back into $config"
    if [[ -z "${2:-}" ]]; then _config_policy verify "$1" "$config" --seal || return 1; fi
}

_drv_boot() { # _drv_boot TREE OUT NAME WALK OPTION...: boot one profile
    local tree="$1" out="$2" name="$3" walk="$4" src
    shift 4
    src="$(kbl_tree_src "$tree")" || exit 1
    say "booting      $(kbl_tree_label "$tree") on $name ($*)"
    KBL_DRIVERS_BOOT=1 python3 "$KBL_REPO/lib/drvlive.py" boot --tree "$tree" --qmp-port 0 --vmlinux "$src/vmlinux" \
        --bound "$out/$name.bound" --log "$out/$name.console" ${walk:+--walk "$out/$name.walk.json"} -- "$@"
}

_drv_scan() { # _drv_scan TREE
    local tree="$1" src arch work out line name rc=0 head
    local -a opts=()
    src="$(kbl_tree_src "$tree")" || exit 1
    arch="$(kbl_tree_arch "$tree")" || exit 1
    work="$(_drv_work "$tree")"
    out="$work/scan"
    _drv_idle "$tree"
    _config_policy guard "$tree" "$src/.config" || return 1
    _drv_untrim "$tree" || return 1
    rm -f "$work/trim.json" "$work/full.config" "$work/guest.config"
    say "drivers      scanning $(kbl_tree_label "$tree"): every driver built, then each machine booted"
    cmd_build "$tree" || return 1
    rm -rf "$out"
    mkdir -p "$out" || die "cannot write $out"
    while IFS= read -r line; do
        name="${line%% *}"
        read -r -a opts <<<"${line#* }"
        _drv_boot "$tree" "$out" "$name" 1 "${opts[@]}" </dev/null || die "$(kbl_tree_label "$tree") did not boot on $name; the console is in $out/$name.console"
        python3 "$KBL_REPO/lib/drivers.py" needs --source "$src" --srcarch "$(_drv_srcarch "$arch")" \
            --config "$src/.config" --profile "$name" --walk "$out/$name.walk.json" --bound "$out/$name.bound" \
            -- "${opts[@]}" >>"$out/needs" || rc=1
    done < <(_drv_profiles "$tree")
    [[ $rc -eq 0 ]] || die "a driver bound on $(kbl_tree_label "$tree") is not one this build's objects define (above); nothing was recorded"
    head="$(_src_head "$src")"
    mkdir -p "$(dirname "$(_drv_record "$tree")")" || die "cannot write $(_drv_record "$tree")"
    {
        printf '# kbuildlab drivers scan of %s (%s)\n' "$(git -C "$src" describe --tags 2>/dev/null || echo "${head:0:12}")" "${head:0:12}"
        cat "$out/needs"
    } >"$(_drv_record "$tree")"
    say "recorded     $(_drv_record "$tree") ($(grep -c $'^driver\t' "$out/needs") bound driver(s) on $(grep -c $'^profile\t' "$out/needs") machine(s))"
    _drv_mode "$tree"
    [[ "$_KBL_DRV_MODE" == guest ]] || return 0
    _drv_trim "$tree" || return 1
    cmd_build "$tree" || return 1
    _drv_check "$tree"
}

_drv_stale() { # _drv_stale TREE: are the machines a scan would boot others than the record's?
    local have want
    have="$(awk -F'\t' '$1 == "profile" { print $2 ($3 == "-" ? "" : " " $3) }' "$(_drv_record "$1")" | sort)"
    want="$(_drv_profiles "$1" | sort)"
    [[ "$have" != "$want" ]]
}

_drv_scanned() { # _drv_scanned TREE: does a scan of the machines it boots on today exist?
    _drv_mode "$1"
    [[ "$_KBL_DRV_MODE" != all && -s "$(_drv_record "$1")" ]] && ! _drv_stale "$1"
}

_drv_verified() { # _drv_verified TREE: did every scanned machine boot this very build, all bound?
    local b
    [[ "$(kbl_tree_get "$1" DRIVERS)" == all ]] && return 0
    b="$(_stamp "$1" build)"
    [[ -s "$b" ]] && cmp -s <(_boot_inputs "$1") "$(_stamp "$1" boot)"
}

# What the kernel printed on the way is held against the scan's boot of the same
# machine (drivers.py dmesg): what that boot did not print is warned of, and
# written to _KBL_NOTES for update's summary.
_drv_check() { # _drv_check TREE: boot each scanned machine; is everything still bound?
    local tree="$1" rec out kind name rest line src inputs="" rc=0
    local -a opts=()
    src="$(kbl_tree_src "$tree")" || exit 1
    rec="$(_drv_record "$tree")"
    [[ -s "$rec" ]] || {
        say "drivers      no scan of $(kbl_tree_label "$tree") to check against"
        return 0
    }
    _drv_idle "$tree"
    [[ ! -s "$(_stamp "$tree" build)" ]] || inputs="$(_boot_inputs "$tree")"
    out="$(_drv_work "$tree")/check"
    rm -rf "$out"
    mkdir -p "$out" || die "cannot write $out"
    while read -r kind name rest; do
        [[ "$kind" == profile ]] || continue
        opts=()
        [[ "$rest" == - ]] || read -r -a opts <<<"$rest"
        if ! _drv_boot "$tree" "$out" "$name" "" "${opts[@]}" </dev/null; then
            warn "$(kbl_tree_label "$tree") did not boot on $name; the console is in $out/$name.console"
            rc=1
            continue
        fi
        python3 "$KBL_REPO/lib/drivers.py" check --needs "$rec" --profile "$name" --bound "$out/$name.bound" | sed 's/^/  /' || rc=1
        if ! python3 "$KBL_REPO/lib/drivers.py" dmesg --source "$src" --profile "$name" --console "$out/$name.console" \
            --scan "$(_drv_work "$tree")/scan/$name.console" --new "$out/$name.kernel" | sed 's/^/  /'; then
            warn "$(kbl_tree_label "$tree") on $name: the kernel's messages in $out/$name.console could not be read"
        elif [[ -s "$out/$name.kernel" ]]; then
            while IFS= read -r line; do
                warn "$(kbl_tree_label "$tree") on $name printed what the scan's boot did not: $line"
            done <"$out/$name.kernel"
            cat "$out/$name.kernel" >>"${_KBL_NOTES:-/dev/null}"
        fi
    done <"$rec"
    [[ $rc -eq 0 && -n "$inputs" ]] && printf '%s\n' "$inputs" >"$(_stamp "$tree" boot)"
    return $rc
}

# The compiles of the full answers (full.config) under drivers/ and sound/, for
# the indexes, which read what a build compiles: each takes those the build
# lacks, the drivers the trim turned off, so they hold what they held before the
# trim.  Prepared and dry-run (make -n) in an objtree of their own, so nothing is
# compiled; kbuild refuses O= over a source an in-tree build has configured, so
# the source is overlaid without that state.  Done again only when what decides
# those compiles moves (a Kconfig, Makefile or Kbuild file, scripts/, either
# .config); leaves the units in _KBL_DRV_REF.
_drv_reference() { # _drv_reference TREE
    local tree="$1" src work ref inputs view rc=0 _KBL_ACTIVE_IMAGE _KBL_ACTIVE_TREE="$1"
    _KBL_DRV_REF=""
    [[ "${KBL_DRIVERS_INDEX:-1}" == 1 ]] || return 0
    src="$(kbl_tree_src "$tree")" || exit 1
    work="$(_drv_work "$tree")"
    ref="$work/ref"
    if [[ ! -f "$work/trim.json" || ! -s "$work/full.config" || ! -f "$src/.config" ]]; then
        rm -rf "$ref"
        return 0
    fi
    local -a decides=(':(glob)**/Kconfig*' ':(glob)**/Makefile*' ':(glob)**/Kbuild*' ':(glob)**/*.mk' scripts)
    inputs="$(printf '%s\n' "$(git -C "$src" ls-files -s -- "${decides[@]}" 2>/dev/null | sha1sum)" \
        "$(git -C "$src" status --porcelain=v1 --untracked-files=no -- "${decides[@]}" 2>/dev/null | sha1sum)" \
        "$(sha1sum <"$src/.config")" "$(sha1sum <"$work/full.config")" "$(sha1sum <"$KBL_REPO/lib/drivers.py")" \
        "$(_tree_image "$tree")" "$(declare -f _drv_reference _clean_view _kmake_args | sha1sum)")"
    if [[ -s "$ref/units.json" && "$(cat "$ref/inputs" 2>/dev/null)" == "$inputs" ]]; then
        _KBL_DRV_REF="$ref/units.json"
        return 0
    fi
    rm -rf "$ref"
    mkdir -p "$ref/out" && cp -f "$work/full.config" "$ref/out/.config" || die "cannot write $ref"
    _KBL_ACTIVE_IMAGE="$(_tree_image "$tree")"
    view="$(_clean_view "$src" "$ref/view")" || {
        warn "drivers: no clean view of $(kbl_tree_label "$tree") in $ref/view; the indexes see only what is built"
        return 0
    }
    _container_run "$src" -v "$view" -e "KBL_REF=$ref" -e "KBL_JOBS=$(_kbl_jobs)" || return 0
    _kmake_args "$tree"
    say "reference    the compiles of the drivers the trim turned off, dry-run in $ref/out"
    # shellcheck disable=SC2016
    "${_KBL_RUN[@]}" sh -c '
        "$@" O="$KBL_REF/out" olddefconfig >"$KBL_REF/log" 2>&1 || exit 1
        "$@" O="$KBL_REF/out" -j"$KBL_JOBS" prepare >>"$KBL_REF/log" 2>&1 || exit 1
        "$@" O="$KBL_REF/out" -n -k drivers/ sound/ >"$KBL_REF/dry.txt" 2>>"$KBL_REF/log"
        exit 0' sh "${_KBL_MAKE[@]}" || rc=1
    rm -rf "$ref/view"
    if [[ $rc -ne 0 ]] || ! python3 "$KBL_REPO/lib/drivers.py" reference --source "$src" --ref "$ref/out" \
        --dry "$ref/dry.txt" --out "$ref/units.json"; then
        warn "drivers: no reference compiles for $(kbl_tree_label "$tree") (log: $ref/log); the indexes see only what is built"
        return 0
    fi
    rm -f "$ref/dry.txt"
    printf '%s\n' "$inputs" >"$ref/inputs"
    _KBL_DRV_REF="$ref/units.json"
}

_drv_show() { # _drv_show TREE [--dropped|--json]
    local tree="$1" rec work n rest
    shift
    rec="$(_drv_record "$tree")"
    work="$(_drv_work "$tree")"
    if [[ " $* " == *" --json "* ]]; then
        [[ -f "$work/trim.json" ]] || die "$(kbl_tree_label "$tree") builds every driver its configuration has; nothing to show as JSON"
        python3 "$KBL_REPO/lib/drivers.py" show --work "$work" --json
        return
    fi
    head1 "== $(kbl_tree_label "$tree") ($(kbl_tree_arch "$tree"))"
    _drv_mode "$tree"
    say "mode         DRIVERS=$_KBL_DRV_MODE"
    if [[ -s "$rec" ]]; then
        say "scan         $(head -1 "$rec" | sed 's/^# kbuildlab drivers scan of //'), $rec"
        while read -r _ n rest; do
            [[ "$rest" == - ]] && rest="the tree's own run"
            say "machine      $n: $rest"
        done < <(grep $'^profile\t' "$rec")
    else
        say "scan         none yet: kbuildlab drivers scan $(kbl_tree_label "$tree")"
    fi
    if [[ -f "$work/trim.json" ]]; then
        python3 "$KBL_REPO/lib/drivers.py" show --work "$work" "$@" | sed 's/^/  /'
    else
        say "built        every driver its configuration has"
    fi
}

_drv_why() { # _drv_why TREE SYMBOL
    local tree="$1" src arch
    local -a named=()
    src="$(kbl_tree_ksrc "$tree")" || exit 1
    arch="$(kbl_tree_arch "$tree")" || exit 1
    [[ -f "$src/.config" ]] || die "no .config in $src"
    mapfile -t named < <(_drv_named "$tree")
    python3 "$KBL_REPO/lib/drivers.py" why --source "$src" --srcarch "$(_drv_srcarch "$arch")" --config "$src/.config" \
        --work "$(_drv_work "$tree")" --needs "$(_drv_record "$tree")" --symbol "$2" --named "${named[@]}" | sed 's/^/  /'
    return "${PIPESTATUS[0]}"
}

_drv_set_mode() { # _drv_set_mode TREE guest|all
    local tree="$1" mode="$2"
    if [[ "$(kbl_tree_get "$tree" DRIVERS)" == "$mode" ]]; then
        say "mode         $(kbl_tree_label "$tree") already builds DRIVERS=$mode"
    else
        _kbl_conf_set "$tree/tree.conf" DRIVERS "$mode"
        ok "$(kbl_tree_label "$tree") DRIVERS=$mode"
    fi
    _config_apply "$tree" refresh || return 1
    say "next         kbuildlab build $(kbl_tree_label "$tree"), or kbuildlab update"
}

cmd_drivers() {
    local action=show all=0 sym="" t rc=0
    local -a names=() trees=() flags=()
    while [[ $# -gt 0 ]]; do
        case "$1" in
            show | scan | check | guest | all)
                [[ "$action" == show && ${#names[@]} -eq 0 ]] || die "drivers: the action comes first: kbuildlab drivers $1 [TREE...]"
                action="$1"
                shift
                ;;
            why)
                [[ -n "${2:-}" ]] || die "drivers why: which Kconfig symbol (ICE, CONFIG_ICE)?"
                action=why
                sym="$2"
                shift 2
                ;;
            --all)
                all=1
                shift
                ;;
            --dropped | --json)
                flags+=("$1")
                shift
                ;;
            -*) kbl_unknown drivers "$1" ;;
            *)
                names+=("$1")
                shift
                ;;
        esac
    done
    [[ ${#flags[@]} -eq 0 || "$action" == show ]] || die "drivers: ${flags[*]} belongs to show"
    if [[ $all -eq 1 ]]; then
        [[ ${#names[@]} -eq 0 ]] || die "drivers: --all or trees, not both"
        mapfile -t names < <(kbl_trees)
        [[ ${#names[@]} -gt 0 ]] || die "drivers: no trees are registered"
    fi
    [[ ${#names[@]} -gt 0 ]] || names=("")
    for t in "${names[@]}"; do
        t="$(kbl_tree "$t")" || exit 1
        trees+=("$t")
    done
    [[ "$action" != why || ${#trees[@]} -eq 1 ]] || die "drivers why: one tree at a time"
    for t in "${trees[@]}"; do
        case "$action" in
            show) _drv_show "$t" ${flags[@]+"${flags[@]}"} ;;
            why) _drv_why "$t" "$sym" || rc=1 ;;
            scan)
                head1 "== $(kbl_tree_label "$t")"
                _drv_scan "$t" || rc=1
                ;;
            check)
                head1 "== $(kbl_tree_label "$t")"
                _drv_check "$t" || rc=1
                ;;
            guest | all)
                head1 "== $(kbl_tree_label "$t")"
                _drv_set_mode "$t" "$action"
                ;;
        esac
    done
    return $rc
}
