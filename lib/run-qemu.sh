#!/usr/bin/env bash
# Boot a built tree under QEMU, frozen at the reset vector so a debugger can
# attach before the first instruction.
set -uo pipefail
_self="$(readlink -f "${BASH_SOURCE[0]}")"
KBL_REPO="$(cd -P "$(dirname "$_self")/.." && pwd)"
# shellcheck source=/dev/null
source "${KBL_REPO}/lib/common.sh"
# shellcheck source=/dev/null
source "${KBL_REPO}/lib/cmdline.sh"

# One brace group, parsed whole before any of it runs: editing this file while a
# guest runs cannot change what the launcher does when the guest exits.
{
    RUN=0
    PORT=""
    PORT_SET=0
    MEM=""
    MEM_GIVEN=0
    SMP=""
    SMP_GIVEN=0
    KVM=0
    KASLR=""
    NET=1
    QMP=1
    QMPPORT=""
    QMPPORT_SET=0 # QMP monitor: what drgn attaches through
    INITRD=""
    INITRD_SET=0
    NO_INITRD=0
    SSHPORT=""
    SSHPORT_SET=0
    ROOT=""
    RESET_SYSDISK=0 # root fs (initramfs|disk); --reset-sysdisk remakes its disk
    BOOT=""
    BIOS=""                    # boot mode (direct|uboot); --bios overrides the firmware
    declare -a APPEND_EXTRA=() # extra kernel command-line words (--append, CMDLINE_EXTRA)
    PERSIST=""
    PERSIST_SET=0 # per-tree persistent writable disk (survives reboot)
    EMULATE=""
    EMULATE_SET=0 # emulated controllers for the preset's drivers to bind
    MODULES=1     # append the modules kbuildlab build staged to the initramfs
    BOARD=""
    BOARD_SET=0 # --board: a real SoC's machine model (boards/NAME.conf)
    IOMMU=""
    IOMMU_SET=0
    DTB=""
    NO_DTB=0
    PROBE="${KBL_DT_PROBE:-}"
    declare -a PCIE_EXTRA=()
    declare -a EXTRA=()
    declare -a REST=()
    _usage() {
        cat <<'USAGE'
kbuildlab run [TREE] [options] [-- QEMU ARGS]
  boot a built tree under QEMU, frozen at reset for a debugger (--run to boot now)

  --run              boot now instead of freezing at reset
  --boot MODE        direct | uboot | uefi (default: the tree's BOOT, else its
                     arch's: uboot on arm64, OpenSBI then uboot on riscv64,
                     uefi -- OVMF, then GRUB -- on x86_64)
  --kaslr|--no-kaslr randomized vs deterministic base (default: the tree's
                     KASLR, else off); --nokaslr is --no-kaslr.  The words
                     kaslr and nokaslr in --append, in a qemu -append after --,
                     in CMDLINE_EXTRA or in QEMU_ARGS ask the same; this run's
                     answer beats the tree's, and two that differ are refused
  --kvm|--no-kvm     x86 only; default TCG for deterministic early-boot HW bp
  --initrd PATH | --no-initrd    root fs image, or none (early-boot only)
  --root KIND        initramfs | disk (default: the tree's ROOT, else initramfs);
                     disk boots partition 2 of the tree's GPT system disk
  --reset-sysdisk    delete the system disk and make it again from ROOTFS_IMAGE
  --append WORDS     extra kernel command-line words, repeatable; added after
                     the tree's CMDLINE_EXTRA. Reaches the guest in every boot
                     mode: -append (direct), boot.scr bootargs (u-boot),
                     grub.cfg linux (uefi).  A qemu -append after -- (or in
                     QEMU_ARGS) is added the same way, after these
  --net|--no-net     user/virtio NIC with ssh forward, or none
  --ssh-port N       host port forwarded to guest :22 (default: the tree's
                     SSH_PORT, else 2222; a busy default moves on)
  --persist|--no-persist   attach the tree's writable disk (default: tree PERSIST)
  --emulate|--no-emulate   attach what the soft presets turn on has to work with:
                     NVMe, virtio-scsi and USB disks, USB and virtio input,
                     virtio-gpu, virtio sound, virtio crypto/balloon/console, a
                     CTU CAN FD whose two channels share one bus, edu, igb, an
                     NVMe disk with SR-IOV and zones, an empty hotplug port and,
                     on x86_64, virtio-mem, virtio-pmem and CXL memory (default:
                     the tree's EMULATE, else attached; not on a --board)
  --pcie-device SPEC a qemu -device SPEC behind a PCIe root port of its own,
                     repeatable; added after the tree's PCIE_DEVICES
  --iommu|--no-iommu DMA through the machine's IOMMU: intel-iommu on q35,
                     SMMUv3 on arm64 virt, riscv-iommu-pci on a riscv64 virt
                     with aia=aplic-imsic (default: the tree's IOMMU)
  --modules|--no-modules   append the modules `kbuildlab build` staged to the
                     initramfs (with ROOT=disk, put them on the boot partition),
                     those the devices present ask for loaded at boot
                     (default: on whenever the build has modules)
  --dtb PATH | --no-dtb    boot on the device tree blob PATH, or without the
                     tree's own (kbuildlab dt attaches one; default: that one,
                     else what the machine and its firmware hand on)
  --board [NAME]     boot on a real SoC's machine model, boards/NAME.conf, in
                     place of the tree's machine: direct boot, the tree's
                     initramfs; without NAME, list the boards for the tree's arch
  --port|-g N        gdb port (default: the tree's GDB_PORT)
  --qmp-port N       QMP port (default: the tree's QMP_PORT); this is drgn's
                     way in -- `kbuildlab drgn` uses it, and unlike the gdbstub
                     a QMP client does not pause the guest or displace gdb
  --no-qmp           no QMP monitor and no vmcoreinfo device
  --mem|-m SIZE  --smp N   (default: the tree's MEM and SMP, else 1G and 2;
                     handed to qemu's -m and -smp as written; with the tree's
                     own device tree attached, both are what that tree states)
  --bios PATH        the firmware of --boot uboot or uefi, instead of the tree's;
                     a relative PATH here is from the current directory, in
                     tree.conf from the tree's data directory
  The console is the guest's serial line: Ctrl-C goes to the guest, Ctrl-A X
  quits qemu, Ctrl-A C switches to qemu's monitor and back.
  TREE is a tree's ID (or a unique prefix of 4+ hex digits) or a path inside its source; omitted, the current tree.
USAGE
    }
    while [[ $# -gt 0 ]]; do
        case "$1" in
            -h | --help)
                _usage
                exit 0
                ;;
            --run)
                RUN=1
                shift
                ;;
            --port | -g)
                kbl_need run "$@"
                PORT="$2"
                PORT_SET=1
                shift 2
                ;;
            --qmp-port)
                kbl_need run "$@"
                QMPPORT="$2"
                QMPPORT_SET=1
                shift 2
                ;;
            --qmp)
                QMP=1
                shift
                ;;
            --no-qmp)
                QMP=0
                shift
                ;;
            --mem | -m)
                kbl_need run "$@"
                MEM="$2"
                MEM_GIVEN=1
                shift 2
                ;;
            --smp)
                kbl_need run "$@"
                SMP="$2"
                SMP_GIVEN=1
                shift 2
                ;;
            --kvm)
                KVM=1
                shift
                ;; # opt in to KVM (x86 only, faster, less deterministic)
            --no-kvm)
                KVM=0
                shift
                ;; # default: TCG, deterministic early-boot HW breakpoints
            --kaslr)
                kbl_kaslr_ask run "$1" 1
                shift
                ;; # boot with KASLR active
            --no-kaslr | --nokaslr)
                kbl_kaslr_ask run "$1" 0
                shift
                ;; # default: nokaslr, deterministic
            --initrd)
                kbl_need run "$@"
                INITRD="$2"
                INITRD="$(realpath -m -s -- "$INITRD")"
                INITRD_SET=1
                shift 2
                ;;
            --no-initrd)
                NO_INITRD=1
                shift
                ;; # boot without a root fs (early-boot debug)
            --root)
                kbl_need run "$@"
                ROOT="$2"
                shift 2
                ;;
            --reset-sysdisk)
                RESET_SYSDISK=1
                shift
                ;;
            --append)
                kbl_need run "$@"
                APPEND_EXTRA+=("$2")
                shift 2
                ;;
            --net)
                NET=1
                shift
                ;;
            --no-net)
                NET=0
                shift
                ;; # no NIC at all
            --ssh-port)
                kbl_need run "$@"
                SSHPORT="$2"
                SSHPORT_SET=1
                shift 2
                ;;
            --boot)
                kbl_need run "$@"
                BOOT="$2"
                shift 2
                ;;
            --bios)
                kbl_need run "$@"
                BIOS="$2"
                BIOS="$(realpath -m -s -- "$BIOS")"
                shift 2
                ;;
            --persist)
                PERSIST=1
                PERSIST_SET=1
                shift
                ;; # attach the tree's writable disk
            --no-persist)
                PERSIST=0
                PERSIST_SET=1
                shift
                ;; # boot without it (volatile rootfs)
            --emulate)
                EMULATE=1
                EMULATE_SET=1
                shift
                ;;
            --no-emulate)
                EMULATE=0
                EMULATE_SET=1
                shift
                ;;
            --pcie-device)
                kbl_need run "$@"
                PCIE_EXTRA+=("$2")
                shift 2
                ;;
            --iommu)
                IOMMU=1
                IOMMU_SET=1
                shift
                ;;
            --no-iommu)
                IOMMU=0
                IOMMU_SET=1
                shift
                ;;
            --modules)
                MODULES=1
                shift
                ;;
            --no-modules)
                MODULES=0
                shift
                ;;
            --dtb)
                kbl_need run "$@"
                DTB="$2"
                DTB="$(realpath -m -s -- "$DTB")"
                shift 2
                ;;
            --no-dtb)
                NO_DTB=1
                shift
                ;;
            --board)
                BOARD_SET=1
                if [[ $# -gt 1 && "$2" != -* ]]; then
                    BOARD="$2"
                    shift
                fi
                shift
                ;;
            --)
                shift
                EXTRA=("$@")
                break
                ;;
            -*) kbl_unknown run "$1" 'pass QEMU arguments after --' ;;
            *)
                REST+=("$1")
                shift
                ;;
        esac
    done

    [[ -z "$DTB" || $NO_DTB -eq 0 ]] || die "--dtb contradicts --no-dtb"
    if [[ -n "$PROBE" ]]; then
        [[ -d "$PROBE" && -z "$DTB" ]] || die "KBL_DT_PROBE names the directory a probe writes to; it is set by kbuildlab dt"
        RUN=1
        QMP=1
        NO_INITRD=1
        PERSIST=0
        PERSIST_SET=1
        NO_DTB=1
    fi
    tree="$(kbl_tree "${REST[0]:-}")" || exit 1
    arch="$(kbl_tree_arch "$tree")" || exit 1
    src="$(kbl_tree_ksrc "$tree")" || exit 1
    _statedir="$(kbl_statedir)" || exit 1

    # --board NAME: a real SoC's machine model in place of the tree's machine, so its
    # embedded buses run on real controllers.  boards/NAME.conf states it in the
    # tree.conf grammar, and its values win over the tree's for this run.
    board=""
    _bconf=""
    _buart=0
    _bdtb=""
    _bnic=""
    _bpdrive=""
    _nofwcfg=0
    _nopci=0
    _bdrop=()
    _bget() { kbl_conf_get "$_bconf" "$1"; }
    if [[ $BOARD_SET -eq 1 ]]; then
        _bl=()
        for _f in "$KBL_REPO"/boards/*.conf; do
            [[ -f "$_f" && "$(kbl_conf_get "$_f" ARCH)" == "$arch" ]] && _bl+=("$(basename "$_f" .conf)")
        done
        if [[ -z "$BOARD" ]]; then
            [[ ${#_bl[@]} -gt 0 ]] || die "no board in $KBL_REPO/boards serves $arch"
            printf 'boards for %s (kbuildlab run %s --board NAME):\n' "$arch" "$(kbl_tree_label "$tree")"
            printf '  %s\n' "${_bl[@]}"
            exit 0
        fi
        _bconf="$KBL_REPO/boards/$BOARD.conf"
        [[ "$BOARD" =~ ^[A-Za-z0-9._-]+$ && -f "$_bconf" ]] \
            || die "no board '$BOARD'; boards for $arch: ${_bl[*]:-none}"
        _barch="$(_bget ARCH)"
        [[ "$_barch" == "$arch" ]] || die "board $BOARD is for ${_barch:-no stated ARCH}, and $(kbl_tree_label "$tree") is $arch
       boards for $arch: ${_bl[*]:-none}"
        board="$BOARD"
        [[ -z "$BOOT" || "$BOOT" == direct ]] || die "--boot $BOOT: a board boots directly (--board $board)"
        [[ "$ROOT" != disk ]] || die "--root disk: a board boots the tree's initramfs (--board $board)"
        BOOT=direct
        _bmachine="$(_bget MACHINE)"
        [[ -n "$_bmachine" ]] || die "$_bconf states no MACHINE"
        _bcpu="$(_bget CPU)"
        _bconsole="$(_bget CONSOLE)"
        [[ -n "$_bconsole" ]] || die "$_bconf states no CONSOLE"
        _buart="$(_bget CONSOLE_UART)"
        _buart="${_buart:-0}"
        [[ "$_buart" =~ ^[0-9]+$ ]] || die "CONSOLE_UART in $_bconf is '$_buart'; it is a UART's index, from 0"
        for _k in FW_CFG PCI; do
            _v="$(_bget "$_k")"
            [[ "$_v" == 0 || "$_v" == 1 ]] || die "$_k in $_bconf is '$_v'; it is 1 when the machine has one, else 0"
        done
        [[ "$(_bget FW_CFG)" == 1 ]] || _nofwcfg=1
        [[ "$(_bget PCI)" == 1 ]] || _nopci=1
        _bnic="$(_bget NIC_MODEL)"
        [[ $NET -eq 0 || -n "$_bnic" ]] || die "$_bconf states no NIC_MODEL (the board's own NIC); pass --no-net"
        _bpdrive="$(_bget PERSIST_DRIVE)"
        [[ -n "$MEM" ]] || MEM="$(_bget MEM)"
        [[ -n "$SMP" ]] || SMP="$(_bget SMP)"
        read -r -a _bkc <<<"$(_bget KCONFIG)"
        if [[ ${#_bkc[@]} -gt 0 ]]; then
            [[ -f "$src/.config" ]] || die "no .config in $src to check $board's KCONFIG against"
            _miss=()
            for _s in "${_bkc[@]}"; do
                [[ "$_s" =~ ^CONFIG_[A-Za-z0-9_]+$ ]] || die "KCONFIG in $_bconf names '$_s', which is not a CONFIG_ symbol"
                grep -Eqx "${_s}=[ym]" "$src/.config" || _miss+=("$_s")
            done
            [[ ${#_miss[@]} -eq 0 ]] || die "$(kbl_tree_label "$tree") cannot run on $board: its .config lacks
       ${_miss[*]} (KCONFIG in $_bconf)"
        fi
        if [[ -n "$(_bget DTB)" ]]; then
            _bdtb="$(kbl_board_dtb "$_bconf" "$src")" \
                || die "$src has built no device tree that DTB in $_bconf names: $(_bget DTB)
       build it first: kbuildlab build $(kbl_tree_label "$tree")"
        fi
    fi

    # What the tree states for its runs; a flag wins over it, and the values after
    # :- are the defaults when neither says.
    _owned=""
    _ownedsmp=""
    if [[ $NO_DTB -eq 0 && -z "$DTB" ]]; then
        _own="${BOOT:-$(kbl_tree_boot "$tree")}"
        _own="$(kbl_tree_data "$tree")/dt/$([[ -n "$board" ]] && echo "board-$board" || echo "$_own")"
        if [[ -f "$_own/attached" && -s "$_own/custom.machine" ]]; then
            _owned="$(sed -n 's/^mem //p' "$_own/custom.machine" | head -1)"
            _ownedsmp="$(sed -n 's/^smp //p' "$_own/custom.machine" | head -1)"
        fi
    fi
    if [[ -n "$_owned" ]]; then
        [[ $MEM_GIVEN -eq 0 || "$MEM" == "$_owned" ]] || die "--mem $MEM is not the memory $(kbl_tree_label "$tree")'s own device tree states, $_owned
       the machine takes its memory from that tree: kbuildlab dt edit changes it, and --no-dtb boots without the tree"
        MEM="$_owned"
    fi
    if [[ -n "$_ownedsmp" ]]; then
        [[ $SMP_GIVEN -eq 0 || "$SMP" == "$_ownedsmp" ]] || die "--smp $SMP is not the number of CPUs $(kbl_tree_label "$tree")'s own device tree states, $_ownedsmp
       the machine takes its CPUs from that tree: kbuildlab dt edit changes them, and --no-dtb boots without the tree"
        SMP="$_ownedsmp"
    fi
    [[ -n "$MEM" ]] || MEM="$(kbl_tree_get "$tree" MEM)"
    MEM="${MEM:-$KBL_DEFAULT_MEM}"
    [[ -n "$SMP" ]] || SMP="$(kbl_tree_get "$tree" SMP)"
    SMP="${SMP:-$KBL_DEFAULT_SMP}"
    # MEM and SMP go to qemu as written, so every form it takes works (2G,maxmem=8G;
    # 4,cores=2) and qemu judges them; only a blank would split its command line.
    [[ "$MEM" != *[[:space:]]* ]] || die "MEM is '$MEM'; it may not contain blanks"
    [[ "$SMP" != *[[:space:]]* ]] || die "SMP is '$SMP'; it may not contain blanks"
    _membytes="$(kbl_mem_bytes "$MEM")" || _membytes=""

    # A persistent disk must not be opened read-write by two guests at once, or the
    # ext4 on it corrupts. QEMU's own image lock would refuse the second guest and
    # abort its boot; check first so the second run degrades gracefully (boots without
    # persistence) instead. Matches the exact -drive file= a live QEMU would carry.
    # The system disk of ROOT=disk is checked the same way, under its drive id hd0.
    _persist_busy() { # _persist_busy DISK [DRIVE-ID]
        # The live -drive argument is "if=none,file=DISK,format=raw,id=ID"; its end is
        # matched.  grep reads the pattern from its input, so its own command line, or
        # another launcher's grep, never holds it.
        grep -qsF -f - /proc/[0-9]*/cmdline <<<"file=$1,format=raw,id=${2:-kblpersist}"
    }

    image_rel="$(kbl_tree_get "$tree" KERNEL_IMAGE_REL)"
    [[ -n "$image_rel" ]] || die "$tree/tree.conf states no KERNEL_IMAGE_REL"
    image="$src/$image_rel"
    _vmlinux_build_id="$(kbl_elf_build_id "$src/vmlinux")" || _vmlinux_build_id=""
    [[ -f "$image" ]] || die "no kernel image at $image
       build it first: kbuildlab build $(kbl_tree_label "$tree")"

    # QEMU_ARGS: the tree's extra qemu arguments, split on blanks, before -- ARGS.  A
    # board's own replace them: they attach its peripherals, the tree's suit its
    # machine.  A -append among either is taken out here and joins the kernel's
    # command line below, the way --append does (lib/cmdline.sh).
    if [[ -n "$board" ]]; then
        read -r -a _qargs <<<"$(_bget QEMU_ARGS)"
        _qsource="QEMU_ARGS of board $board"
        [[ -n "$(kbl_tree_get "$tree" QEMU_ARGS)" ]] \
            && _bdrop+=("qemu args    the tree's QEMU_ARGS left out on $board; -- ARGS still apply")
    else
        read -r -a _qargs <<<"$(kbl_tree_get "$tree" QEMU_ARGS)"
        _qsource="QEMU_ARGS in $tree/tree.conf"
    fi
    kbl_qemu_take_append ${_qargs[@]+"${_qargs[@]}"}
    _qargs=(${_KBL_QEMU_REST[@]+"${_KBL_QEMU_REST[@]}"})
    _tappend=(${_KBL_QEMU_APPEND[@]+"${_KBL_QEMU_APPEND[@]}"})
    kbl_qemu_take_append ${EXTRA[@]+"${EXTRA[@]}"}
    EXTRA=(${_KBL_QEMU_REST[@]+"${_KBL_QEMU_REST[@]}"})
    _rappend=(${_KBL_QEMU_APPEND[@]+"${_KBL_QEMU_APPEND[@]}"})
    _ownram=0 # whether these arguments arrange the guest's memory themselves
    for _arg in "${_qargs[@]}" "${EXTRA[@]}"; do
        case "$_arg" in
            -daemonize | --daemonize) die "QEMU -daemonize cannot be used with the guest launcher" ;;
            -gdb | --gdb | -s) die "set the GDB endpoint with --port and GDB_BIND" ;;
            -m | --m | -mem-path | --mem-path | -numa | --numa | *memory-backend*) _ownram=1 ;;
        esac
    done
    # KASLR, from everything that may ask for it (lib/cmdline.sh): --kaslr and
    # --no-kaslr were recorded as the options were read.
    _cmdx="$(kbl_tree_get "$tree" CMDLINE_EXTRA)"
    kbl_kaslr_ask tree "KASLR in $tree/tree.conf" "$(kbl_tree_get "$tree" KASLR)"
    kbl_kaslr_ask_words tree "CMDLINE_EXTRA in $tree/tree.conf" "$_cmdx"
    kbl_kaslr_ask_words tree "-append in $_qsource" ${_tappend[@]+"${_tappend[@]}"}
    kbl_kaslr_ask_words run "--append" ${APPEND_EXTRA[@]+"${APPEND_EXTRA[@]}"}
    kbl_kaslr_ask_words run "qemu -append after --" ${_rappend[@]+"${_rappend[@]}"}
    kbl_kaslr_decide
    KASLR="$_KBL_KASLR"
    _kaslr_word="$(kbl_kaslr_word "$src" "$image_rel" "$KASLR")" || exit 1

    qemu="$(kbl_tree_get "$tree" QEMU_BIN)"
    qemu="${qemu:-$(kbl_qemu "$arch")}"
    command -v "$qemu" >/dev/null 2>&1 || die "$qemu not found (stated by $tree/tree.conf)"
    machine="$(kbl_tree_get "$tree" MACHINE)"
    [[ -n "$machine" ]] || die "$tree/tree.conf states no MACHINE"
    cpu="$(kbl_tree_get "$tree" CPU)"
    console="$(kbl_tree_get "$tree" CONSOLE)"
    [[ -n "$console" ]] || die "$tree/tree.conf states no CONSOLE"
    [[ -n "$board" ]] && {
        machine="$_bmachine"
        cpu="$_bcpu"
        console="$_bconsole"
    }
    [[ -n "$PORT" ]] || PORT="$(kbl_tree_get "$tree" GDB_PORT)"
    [[ -n "$PORT" ]] || die "no gdb port: state GDB_PORT in $tree/tree.conf or pass --port"

    # Same guest can run more than once; give each a distinct gdb port. An explicit
    # --port must be honoured or refused; a tree default that is busy auto-advances.
    PORT="$(kbl_port "$PORT")" || die "gdb port must be between 1 and 65535"
    for _tool in ss flock; do
        command -v "$_tool" >/dev/null 2>&1 || die "$_tool is required to reserve guest ports$(kbl_pkg_hint "$_tool")"
    done
    _launcher_start="$(kbl_proc_starttime "$$")" || die "cannot identify the launcher process"
    (
        flock -w 10 9 || exit 1
        kbl_prune_state "$_statedir"
    ) 9<"$_statedir" || die "cannot prune run state in $_statedir"

    _claim() (
        local kind="$1" key="$2" file tmp listeners
        flock -w 10 9 || exit 1
        if [[ "$kind" != sysdisk && "$kind" != persist ]]; then
            for file in "$_statedir/kbl-run-$key.env" "$_statedir/kbl-ssh-$key.claim" "$_statedir/kbl-qmp-$key.claim"; do
                [[ ! -e "$file" && ! -L "$file" ]] || exit 1
            done
            listeners="$(ss -ltnH "sport = :$key")" || exit 1
            [[ -z "$listeners" ]] || exit 1
        fi
        if [[ "$kind" == run ]]; then
            file="$_statedir/kbl-run-$key.env"
        else
            file="$_statedir/kbl-$kind-$key.claim"
        fi
        [[ ! -e "$file" && ! -L "$file" ]] || exit 1
        tmp="$(mktemp -p "$_statedir" "kbl-tmp-$PORT.XXXXXX")" || exit 1
        if {
            printf 'KBL_LAUNCHER_PID=%s\nKBL_LAUNCHER_START=%s\n' "$$" "$_launcher_start"
            if [[ "$kind" == run ]]; then
                printf 'KBL_SCHEMA=2\nKBL_GDB_PORT=%s\nKBL_SETTING_UP=1\n' "$key"
            fi
        } >"$tmp" && mv -fT -- "$tmp" "$file"; then
            exit 0
        fi
        rm -f -- "$tmp"
        exit 1
    ) 9<"$_statedir"

    _claim_aux() {
        _claim "$1" "$2" || return 1
        _claims+=("$_statedir/kbl-$1-$2.claim")
    }

    _orig="$PORT"
    _span=128
    _end_port=$((PORT + _span < 65535 ? PORT + _span : 65535))
    if [[ $PORT_SET -eq 1 ]]; then
        _claim run "$PORT" \
            || die "gdb port $PORT already has a listener or a reservation; pick another with --port"
    else
        while ((PORT <= _end_port)); do
            _claim run "$PORT" && break
            PORT=$((PORT + 1))
        done
        [[ "$PORT" -le $_end_port ]] || die "no free gdb port in $_orig..$_end_port"
        [[ "$PORT" == "$_orig" ]] \
            || say "port         $_orig busy -> using $PORT (attach with --port $PORT)"
    fi

    # The claim exists from here on, so the thing that releases it must exist from
    # here on too.  Every `die` between the claim and the launch -- an unbuildable
    # command line, a missing firmware file, a full tmpfs -- used to leave the claim
    # behind and make that port unusable until something pruned it.
    _state="$_statedir/kbl-run-${PORT}.env"
    _work=""
    _loadaddr="" # set by a firmware chain below; recorded with the rest of the state
    shmdisk=""
    shmvars=""
    _bc=""
    _bs=""
    _gc=""
    _qpid=""
    _qstart=""
    _ird=""    # per-run scratch
    qmpsock="" # QMP unix socket, same
    wsock=""
    _wpid=""
    _wstart=""
    _claims=()
    # A throwaway copy of a busy system disk, and a system disk being made; neither
    # ever names SYSDISK itself, so the cleanup cannot remove it.
    _sdcopy=""
    _sdnew=""

    # The terminal `-nographic` is about to put into raw mode, saved here so it can be
    # put back.  qemu restores it itself when it exits normally and cannot restore it
    # at all when it dies of a signal -- and dying of a signal is not hypothetical on a
    # guest being debugged: a debug read that QEMU dispatches into a device model SEGVs
    # it outright (hw/intc/arm_gic.c's gic_get_current_cpu() reads current_cpu->cpu_index,
    # and current_cpu is NULL on the gdbstub's thread, whenever the guest has more than
    # one core).  What that left behind was a shell with no echo, no line editing and no
    # Ctrl-C -- measured on a pty: ECHO, ICANON, ISIG, IEXTEN, ICRNL and IXON all cleared
    # -- and nothing on screen to say why, or that `reset` would undo it.
    _tty_saved=""
    [[ -t 0 ]] && _tty_saved="$(stty -g 2>/dev/null || echo)"

    # Installed HERE, before anything below creates any of it.  The boot-disk copy is
    # 88-139 MB in tmpfs and every `die` between its creation and the launch used to
    # leave it there -- a failure path that fills /dev/shm and reports a build error
    # as the reason.  Empty variables expand to nothing, so this is safe to arm
    # before the files exist.
    _same_process() {
        [[ -n "$1" && -n "$2" && "$(kbl_proc_starttime "$1")" == "$2" ]]
    }

    _cleanup() {
        # The guest goes down FIRST.  Its boot disk and OVMF variable store are among
        # the files below, so removing them while qemu is still running leaves a guest
        # whose block device has no backing file and whose run state no longer exists
        # -- `attach` cannot even name it, and nothing on screen says what happened.
        # `exec` made this case impossible by replacing this shell; running qemu as a
        # child (which is what lets the state file carry its pid, and what makes the
        # trap fire on a direct boot at all) brought the case with it.
        if [[ -n "$_wpid" ]]; then
            if _same_process "$_wpid" "$_wstart"; then kill -TERM "$_wpid" 2>/dev/null; fi
            wait "$_wpid" 2>/dev/null
        fi
        if _same_process "$_qpid" "$_qstart"; then
            kill -TERM "$_qpid" 2>/dev/null
            local _i
            for _i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
                _same_process "$_qpid" "$_qstart" || break
                sleep 0.2
            done
            if _same_process "$_qpid" "$_qstart"; then kill -KILL "$_qpid" 2>/dev/null; fi
        fi
        if [[ -n "${_qpid:-}" ]]; then
            wait "$_qpid" 2>/dev/null
        fi
        if [[ -n "${_dpid:-}" ]]; then
            wait "$_dpid" 2>/dev/null
        fi
        [[ -z "$_work" ]] || rm -rf -- "$_work"
        rm -f -- ${_sdcopy:+"$_sdcopy"} ${_sdnew:+"$_sdnew"} ${_claims[@]+"${_claims[@]}"}
        if [[ "$(kbl_state_get "$_state" KBL_LAUNCHER_PID)" == "$$" ]]; then
            rm -f -- "$_state"
        fi
        # Last, and only once the guest that owns the terminal is gone.  A no-op on
        # every path where qemu put it back itself, and the difference between a
        # usable shell and an apparently dead one where it did not.
        #
        # SIGTTOU is ignored across it because setting terminal attributes from a
        # BACKGROUND process group raises it, and its default action stops the shell --
        # so `kbl run &` from an interactive shell would freeze here instead of tidying
        # up.  With the signal ignored, POSIX lets the call simply complete.  Reading
        # them with `stty -g` above needs no such guard; only writing them does.
        if [[ -n "${_tty_saved:-}" ]]; then
            trap '' TTOU
            stty "$_tty_saved" 2>/dev/null
            trap - TTOU
        fi
        return 0
    }
    # HUP is here because closing the terminal a guest runs in is a real way for this
    # to end, and the one where an orphan is least likely to be noticed.  INT is
    # listed for completeness: a shell that starts this asynchronously sets SIGINT to
    # SIG_IGN in the child, and an ignored signal cannot be trapped, so that entry
    # takes effect only for a foreground run -- which is the case where Ctrl-C is
    # actually typed.
    trap 'trap "" HUP INT TERM; _cleanup' EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
    _work="$(mktemp -d -p "$_statedir" "kbl-work-${PORT}.XXXXXX")" || die "cannot create run scratch in $_statedir"

    # What the root file system is: an initramfs (below), or with ROOT=disk
    # partition 2 of a GPT system disk, as on a device.  --initrd and --no-initrd
    # keep their meaning, so with either one this run boots no system disk.
    [[ "$ROOT" == disk && ($INITRD_SET -eq 1 || $NO_INITRD -eq 1) ]] \
        && die "--root disk contradicts --initrd and --no-initrd"
    [[ -n "$ROOT" ]] || ROOT="$(kbl_tree_get "$tree" ROOT)"
    ROOT="${ROOT:-initramfs}"
    [[ "$ROOT" == initramfs || "$ROOT" == disk ]] \
        || die "ROOT is '$ROOT' ($tree/tree.conf or --root); it is initramfs or disk"
    [[ $INITRD_SET -eq 1 || $NO_INITRD -eq 1 ]] && ROOT=initramfs
    if [[ -n "$board" && "$ROOT" == disk ]]; then
        ROOT=initramfs
        say "root         initramfs: $board boots the tree's INITRD (its ROOT=disk needs a system disk)"
    fi
    [[ $RESET_SYSDISK -eq 0 || "$ROOT" == disk ]] \
        || die "--reset-sysdisk: this run boots no system disk (ROOT=initramfs, --initrd or --no-initrd)"

    # Root filesystem, handed to the kernel as an initramfs.  Stated per tree with
    # INITRD= in tree.conf (absolute, or relative to the tree's data directory); overridden by
    # --initrd, suppressed by --no-initrd.  Without one the kernel panics at "mount
    # root" the moment it is continued, so a missing-but-requested initrd is fatal
    # here, not a surprise 30 seconds into boot.
    if [[ $NO_INITRD -eq 0 && "$ROOT" == initramfs ]]; then
        [[ $INITRD_SET -eq 1 ]] || INITRD="$(kbl_tree_get "$tree" INITRD)"
        if [[ -n "$INITRD" ]]; then
            INITRD="$(kbl_tree_path "$tree" "$INITRD")"
            [[ -f "$INITRD" ]] || die "initrd not found: $INITRD
       build the rootfs, fix INITRD in $tree/tree.conf, or pass --no-initrd"
        fi
    fi

    # The build's modules, staged beside the tree by `kbuildlab build`, follow the
    # rootfs as a second archive: the kernel unpacks concatenated archives as one.
    # With ROOT=disk there is no initramfs to follow, so the archive rides on the
    # system disk's boot partition beside the kernel, and the rootfs installs it from
    # there.  (Not fw_cfg: the kernel reads a fw_cfg file a page at a time, skipping
    # to each page byte by byte, which takes hours for a 30 MB archive.)
    # An archive older than the build's own modules would not load into this
    # kernel, so it is left out and said so.
    rootfs="$INITRD"
    mods=""
    _mfw=""
    _marc="$(kbl_tree_data "$tree")/modules.cpio.gz"
    if [[ (-n "$INITRD" || "$ROOT" == disk) && $MODULES -eq 1 && -f "$_marc" ]]; then
        if [[ "$src/modules.order" -nt "$_marc"
            || -n "$(find "$src" -name '*.ko' -newer "$_marc" -print -quit 2>/dev/null)" ]]; then
            warn "$_marc is older than the build's modules; booting without them
       (kbuildlab build $(kbl_tree_label "$tree") stages them again)"
        elif [[ "$ROOT" == disk ]]; then
            _mfw="$_marc"
            mods="$_marc"
        else
            _ird="$_work/initrd.cpio.gz"
            cat "$INITRD" "$_marc" >"$_ird" || die "could not write $_ird"
            INITRD="$_ird"
            mods="$_marc"
        fi
    fi

    # Boot mode: direct (-kernel, fast, immediate head.S _text) or a firmware chain.
    # Stated per tree with BOOT= in tree.conf; --boot overrides; a tree that states
    # none boots as its arch's template says (kbl_tree_boot).
    [[ -n "$BOOT" ]] || BOOT="$(kbl_tree_boot "$tree")"
    # OVMF/UEFI wants the modern q35 chipset on x86.
    if [[ "$BOOT" == uefi && "$arch" == x86_64 && "$machine" == pc ]]; then
        machine=q35
        say "machine      q35 for this UEFI boot (the tree states pc; OVMF wants q35)"
    fi

    _dt() { python3 "${KBL_REPO}/lib/fdt.py" "$@"; }

    # The board's device tree as this run hands it on.
    _bdthand="$_bdtb"
    _bwithout=()
    [[ -z "$_bdtb" ]] || read -r -a _bwithout <<<"$(_bget DTB_WITHOUT)"
    if [[ ${#_bwithout[@]} -gt 0 ]]; then
        _bdthand="$_work/board.dtb"
        _dt without "$_bdtb" "$_bdthand" "${_bwithout[@]}" \
            || die "cannot leave DTB_WITHOUT in $_bconf out of $_bdtb: ${_bwithout[*]}"
    fi
    _overlaps() { (($1 < $3 + $4 && $3 < $1 + $2)); } # _overlaps START SIZE START SIZE
    # shellcheck source=/dev/null
    source "${KBL_REPO}/lib/dt.sh"
    _dt_context "$tree" "$BOOT" "$board"
    _dtctx="$_dt_ctx"
    _dtdir="$_dt_dir"
    _dtb=""
    _dtown=0
    _loads=()
    _dtname="devicetree.dtb"
    _fa=""
    _dtroom=""
    _dpid=""
    _dtmp=""
    if [[ -n "$DTB" ]]; then
        [[ -f "$DTB" ]] || die "--dtb: no file $DTB"
        _dtb="$DTB"
    elif [[ $NO_DTB -eq 0 && -f "$_dtdir/attached" ]]; then
        _dtb="$_dtdir/custom.dtb"
        _dtown=1
        [[ -f "$_dtb" ]] || die "$(kbl_tree_label "$tree")'s own device tree is attached to its $_dtctx boot and $_dtb is gone
       kbuildlab dt apply $(kbl_tree_label "$tree") builds it again; kbuildlab dt detach, or --no-dtb for one run, boots without it"
        [[ "$(sed -n 's/^source //p' "$_dtdir/custom.id" 2>/dev/null)" == "$(sha256sum <"$_dt_src" 2>/dev/null | cut -c1-64)" ]] \
            || die "$_dt_src changed since $_dtb was built from it
       kbuildlab dt apply $(kbl_tree_label "$tree") builds and attaches the source; --no-dtb boots without the tree's own for one run"
    fi
    # With KASLR, arm64 and riscv64 kernels read a seed from their device tree.  A tree's own
    # states the same one in every run, and a board's states none.
    _seeddtb=""
    _seeded() { # _seeded DTB: $_seeddtb is the tree to hand on in this run
        _seeddtb="$1"
        [[ $KASLR -eq 1 && -z "$PROBE" ]] || return 0
        _seeddtb="$_work/seeded.dtb"
        _dt reseed "$1" "$_seeddtb" || die "cannot give $1 a seed for KASLR"
    }
    if [[ -n "$_dtb" ]]; then
        _dt check "$_dtb" || die "$_dtb is not a well-formed device tree blob"
        [[ "$BOOT" != uefi ]] || die "a uefi boot takes no device tree from kbuildlab ($_dtb): pass --no-dtb, or boot direct or uboot"
        if [[ "$BOOT" == uboot ]] && _dt prop "$_dtb" /chosen bootargs >/dev/null; then
            die "$_dtb states /chosen bootargs, and a uboot boot sets the kernel command line itself
       remove the property; CMDLINE_EXTRA in tree.conf and --append add words to the command line"
        fi
    fi

    # The bus of every disk this run attaches (STORAGE): virtio as always; nvme, one
    # controller with a namespace per disk; or emmc, an eMMC for the system or boot
    # disk and an SD card for the persistent one, each behind its own PCI SD host on
    # a PCIe root port (chassis 101 and 102), so no machine's root bus is named.
    STORAGE="$(kbl_tree_get "$tree" STORAGE)"
    STORAGE="${STORAGE:-virtio}"
    [[ "$STORAGE" == virtio || "$STORAGE" == nvme || "$STORAGE" == emmc ]] \
        || die "STORAGE in $tree/tree.conf is '$STORAGE'; it is virtio, nvme or emmc"
    _chassis=100
    _root_port() { # _root_port ID [PROPERTY]
        _chassis=$((_chassis + 1))
        CMD+=(-device "pcie-root-port,id=$1,chassis=$_chassis${2:+,$2}")
    }
    _nvmens=0
    _disk() { # _disk sys|persist DRIVE-ID FILE VIRTIO-DEVICE [VIRTIO-PROPERTIES]
        local n=0 dev=emmc
        CMD+=(-drive "if=none,file=$3,format=raw,id=$2")
        case "$STORAGE" in
            virtio) CMD+=(-device "$4,drive=$2${5:+,$5}") ;;
            nvme)
                [[ $_nvmens -gt 0 ]] || CMD+=(-device nvme,id=kblnvme,serial=kblnvme)
                _nvmens=$((_nvmens + 1))
                CMD+=(-device "nvme-ns,drive=$2,bus=kblnvme,nsid=$_nvmens")
                ;;
            emmc)
                [[ "$1" == sys ]] || {
                    n=1
                    dev=sd-card
                }
                _root_port "kblrp$n"
                CMD+=(-device "sdhci-pci,id=kblmmc$n,bus=kblrp$n"
                    -device "$dev,drive=$2,bus=kblrp$n/kblmmc$n/sd-bus")
                ;;
        esac
    }

    # ROOT=disk: a GPT system disk, as on a device.  Partition 1 "boot" (FAT32)
    # takes the kernel and the boot configuration on every run; partition 2
    # "rootfs" holds a copy of the ext4 image ROOTFS_IMAGE.  Made when SYSDISK does
    # not exist and never overwritten; --reset-sysdisk makes it again.  Offsets and
    # the PARTUUID are always read back from the disk itself.
    _sdboot=""
    _p1off=""
    _puuid=""
    _part() { # _part DISK N: partition N's byte offset, byte size and PARTUUID
        sfdisk --json -- "$1" 2>/dev/null | python3 -I -c 'if True:
        import json, sys
        t = json.load(sys.stdin)["partitiontable"]; s = t.get("sectorsize", 512)
        p = t["partitions"][int(sys.argv[1]) - 1]
        print(p["start"] * s, p["size"] * s, p.get("uuid", "").lower())' "$2" 2>/dev/null
    }
    # Built under a temporary name and renamed into place, so a failure halfway
    # leaves no disk that a later run would trust.
    _mksysdisk() {
        local bps rsz ptype out p1off p1size p2off p2size
        local -a attr=(-A 1:set:2)
        bps="$(kbl_tree_get "$tree" BOOTPART_SIZE)"
        [[ -n "$bps" ]] || die "ROOT=disk: state BOOTPART_SIZE (the size of the FAT32 boot partition,
       e.g. 256M) in $tree/tree.conf"
        [[ "$bps" =~ ^[1-9][0-9]*[KMGT]$ ]] \
            || die "BOOTPART_SIZE in $tree/tree.conf is '$bps'; it is a whole number of K, M, G or T"
        [[ -f "$_rimg" ]] || die "rootfs image not found: $_rimg (ROOTFS_IMAGE in $tree/tree.conf)"
        rsz="$(stat -L -c%s "$_rimg")" || rsz=0 # Buildroot's rootfs.ext4 is a symlink
        ((rsz > 0 && rsz % 512 == 0)) || die "$_rimg is not a whole number of 512-byte sectors"
        command -v sgdisk >/dev/null 2>&1 || die "sgdisk (gptfdisk) required to make the system disk"
        command -v mformat >/dev/null 2>&1 || die "mtools (mformat) required to make the system disk"
        ptype=0700
        [[ "$BOOT" == uefi ]] && {
            ptype=EF00
            attr=()
        }
        _sdnew="$(mktemp -p "$(dirname "$_sysdisk")" ".$(basename "$_sysdisk").XXXXXX")" \
            || die "cannot create a file beside $_sysdisk"
        { truncate -s "$bps" "$_sdnew" && truncate -s "+$rsz" "$_sdnew" && truncate -s +2M "$_sdnew"; } \
            || die "cannot size $_sdnew"
        # Alignment 1, so partition 2 ends exactly where the image does; partition 1
        # starts at 1 MiB all the same.
        out="$(sgdisk -o -a 1 -n "1:2048:+$bps" -t "1:$ptype" -c 1:boot ${attr[@]+"${attr[@]}"} \
            -n "2:0:+$((rsz / 512))" -t 2:8300 -c 2:rootfs "$_sdnew" 2>&1)" \
            || die "sgdisk could not partition $_sdnew: $out"
        read -r p1off p1size _ < <(_part "$_sdnew" 1)
        read -r p2off p2size _ < <(_part "$_sdnew" 2)
        [[ -n "$p1off" && -n "$p2off" ]] || die "sfdisk --json reads no partitions back from $_sdnew"
        [[ "$p2size" == "$rsz" ]] || die "partition 2 of $_sdnew is $p2size bytes; $_rimg is $rsz"
        out="$(mformat -i "${_sdnew}@@${p1off}" -F -T "$((p1size / 512))" -h 64 -s 32 -v BOOT :: 2>&1)" \
            || die "mformat could not make FAT32 in partition 1 (BOOTPART_SIZE=$bps; FAT32 needs about 33M): $out"
        dd if="$_rimg" of="$_sdnew" bs=64K seek="$p2off" oflag=seek_bytes conv=notrunc,sparse status=none \
            || die "could not copy $_rimg into partition 2 of $_sdnew"
        mv -f "$_sdnew" "$_sysdisk" || die "could not rename $_sdnew to $_sysdisk"
        _sdnew=""
        say "sysdisk      made $_sysdisk: boot $bps FAT32 (type $ptype), rootfs from $_rimg"
    }
    if [[ "$ROOT" == disk ]]; then
        _rimg="$(kbl_tree_get "$tree" ROOTFS_IMAGE)"
        [[ -n "$_rimg" ]] || die "ROOT=disk: state ROOTFS_IMAGE (an ext4 file-system image) in $tree/tree.conf"
        _rimg="$(kbl_tree_path "$tree" "$_rimg")"
        _sysdisk="$(kbl_tree_get "$tree" SYSDISK)"
        _sysdisk="$(kbl_tree_path "$tree" "${_sysdisk:-disk/system.img}")"
        if [[ "$BOOT" == uefi ]]; then
            _efil="$(kbl_tree_get "$tree" EFI_LOADER)"
            [[ -n "$_efil" ]] || die "ROOT=disk with boot uefi: state EFI_LOADER (a GRUB EFI binary whose
       embedded config loads /grub.cfg) in $tree/tree.conf"
            _efil="$(kbl_tree_path "$tree" "$_efil")"
            [[ -f "$_efil" ]] || die "EFI loader not found: $_efil (EFI_LOADER in $tree/tree.conf)"
        fi
        command -v sfdisk >/dev/null 2>&1 || die "sfdisk (util-linux) required for ROOT=disk"
        command -v mcopy >/dev/null 2>&1 || die "mtools (mcopy) required for ROOT=disk"
        command -v python3 >/dev/null 2>&1 || die "python3 required for ROOT=disk (it reads sfdisk --json)"
        mkdir -p "$(dirname "$_sysdisk")" || die "cannot create $(dirname "$_sysdisk")"
        # Claimed like the persistent disk.  When another run holds it, this run
        # boots a throwaway copy, which the cleanup removes.
        if ! _persist_busy "$_sysdisk" hd0 \
            && _claim_aux sysdisk "$(printf '%s' "$_sysdisk" | sha1sum | cut -c1-16)"; then
            if [[ $RESET_SYSDISK -eq 1 ]]; then rm -f "$_sysdisk" || die "could not remove $_sysdisk"; fi
            [[ -e "$_sysdisk" ]] || _mksysdisk
            _sdboot="$_sysdisk"
        else
            [[ $RESET_SYSDISK -eq 0 ]] || die "--reset-sysdisk: $_sysdisk is in use by another run"
            _tdata="$(kbl_tree_data "$tree")"
            mkdir -p "$_tdata" || die "cannot create $_tdata"
            _sdcopy="$(mktemp -p "$_tdata" --suffix=.img "sysdisk-${PORT}.XXXXXX")" \
                || die "cannot create a throwaway copy of $_sysdisk in $_tdata"
            cp --reflink=auto --sparse=always -f "$_sysdisk" "$_sdcopy" \
                || die "could not copy $_sysdisk to $_sdcopy"
            say "sysdisk      $_sysdisk is in use by another run -- booting a throwaway copy"
            _sdboot="$_sdcopy"
        fi
        [[ -f "$_rimg" && "$_rimg" -nt "$_sysdisk" ]] \
            && say "sysdisk      $_rimg is newer than $_sysdisk; --reset-sysdisk makes the disk again from it"
        read -r _p1off _ _ < <(_part "$_sdboot" 1)
        read -r _ _ _puuid < <(_part "$_sdboot" 2)
        [[ -n "$_p1off" && -n "$_puuid" ]] || die "sfdisk --json reads no boot and rootfs partitions from
       $_sdboot; make the disk again with --reset-sysdisk"
    fi

    # Persistent per-tree disk: a writable virtio-blk image on SSD, kept between runs
    # (and reboots) so the guest's /persist survives. Opt-in (--persist, or PERSIST=1
    # in tree.conf); its path/size are stated by the tree, never hardcoded here. The
    # guest's S45persist init script finds it by the serial set below and mounts it.
    # Every failure here is non-fatal -- the guest just boots without /persist --
    # except a size an SD card (STORAGE=emmc, or a board's SD slot) cannot have.
    persist_ok=0
    persist_disk=""
    persist_dev=""
    [[ $PERSIST_SET -eq 1 ]] || PERSIST="$(kbl_tree_get "$tree" PERSIST)"
    if [[ "$PERSIST" == 1 ]]; then
        persist_disk="$(kbl_tree_get "$tree" PERSIST_DISK)"
        persist_disk="${persist_disk:-disk/persist.img}"
        persist_disk="$(kbl_tree_path "$tree" "$persist_disk")"
        _psize="$(kbl_tree_get "$tree" PERSIST_SIZE)"
        _psize="${_psize:-2G}"
        if [[ -n "$board" && -z "$_bpdrive" ]]; then
            say "persist      $board states no PERSIST_DRIVE -- booting without /persist"
        elif ! mkdir -p "$(dirname "$persist_disk")" 2>/dev/null; then
            say "persist      cannot create $(dirname "$persist_disk") -- booting without /persist"
        elif _persist_busy "$persist_disk" \
            || ! _claim_aux persist "$(printf '%s' "$persist_disk" | sha1sum | cut -c1-16)"; then
            say "persist      $persist_disk is in use by another run -- booting without /persist"
        else
            _pfresh=0
            if [[ ! -f "$persist_disk" ]]; then
                if truncate -s "$_psize" "$persist_disk" 2>/dev/null; then
                    _pfresh=1
                else
                    say "persist      cannot create $persist_disk (${_psize}) -- booting without /persist"
                    rm -f "$persist_disk" 2>/dev/null
                fi
            fi
            if [[ -f "$persist_disk" ]]; then
                # QEMU's sd-card takes only a power-of-two size, and rounding would
                # change the disk, so any other size is refused.
                _sdwhy=""
                if [[ -n "$board" ]]; then
                    [[ ",$_bpdrive," == *,if=sd,* ]] && _sdwhy="on $board"
                elif [[ "$STORAGE" == emmc ]]; then _sdwhy="with STORAGE=emmc"; fi
                if [[ -n "$_sdwhy" ]]; then
                    _pb="$(stat -c%s "$persist_disk" 2>/dev/null)" || _pb=0
                    if ((_pb == 0 || (_pb & (_pb - 1)) != 0)); then
                        if [[ $_pfresh -eq 1 ]]; then
                            rm -f "$persist_disk"
                            die "PERSIST_SIZE in $tree/tree.conf is $_psize; $_sdwhy the persistent
       disk is an SD card, whose size QEMU wants a power of two"
                        fi
                        die "$persist_disk is $_pb bytes; $_sdwhy it is an SD card, whose size
       QEMU wants a power of two (resize it, or remove it and state such a PERSIST_SIZE)"
                    fi
                fi
                # Format a freshly created image now, so the guest only ever mounts it.
                # If the host has no mkfs.ext4 the guest's S45persist formats on first
                # boot instead -- both paths converge on a labelled ext4.
                if [[ $_pfresh -eq 1 ]] && command -v mkfs.ext4 >/dev/null 2>&1; then
                    mkfs.ext4 -q -L kblpersist -F "$persist_disk" >/dev/null 2>&1 \
                        || say "persist      host mkfs failed; the guest will format $persist_disk"
                fi
                # virtio over PCIe, as everywhere: every machine here has a PCIe host.
                persist_dev="virtio-blk-pci"
                persist_ok=1
            fi
        fi
    fi

    [[ $IOMMU_SET -eq 1 ]] || IOMMU="$(kbl_tree_get "$tree" IOMMU)"
    IOMMU="${IOMMU:-0}"
    [[ "$IOMMU" == 0 || "$IOMMU" == 1 ]] || die "IOMMU in $tree/tree.conf is '$IOMMU'; it is 0 or 1"
    _iommu=""
    if [[ "$IOMMU" == 1 && -n "$board" ]]; then
        IOMMU=0
        _bdrop+=("iommu        none: kbuildlab knows no IOMMU of $board")
    elif [[ "$IOMMU" == 1 ]]; then
        case "$arch:${machine%%,*}" in
            x86_64:q35 | x86_64:pc-q35-*)
                _iommu=intel-iommu
                _isym=CONFIG_INTEL_IOMMU
                ;;
            arm64:virt | arm64:virt-*)
                _iommu=smmuv3
                _isym=CONFIG_ARM_SMMU_V3
                ;;
            riscv64:virt | riscv64:virt-*)
                [[ ",$machine," == *,aia=aplic-imsic,* ]] \
                    || die "IOMMU: riscv-iommu-pci signals only through MSIs, and $machine has no IMSIC
       to take them (MACHINE=virt,aia=aplic-imsic with a CPU that has Ssaia adds one)"
                _iommu=riscv-iommu-pci
                _isym=CONFIG_RISCV_IOMMU_PCI
                ;;
            *) die "IOMMU: kbuildlab knows no IOMMU of the $arch machine $machine" ;;
        esac
        [[ -f "$src/.config" ]] && grep -Eqx "${_isym}=y" "$src/.config" \
            || die "$(kbl_tree_label "$tree") cannot use $_iommu: its .config lacks ${_isym}=y"
        [[ "$_iommu" == smmuv3 ]] && machine="$machine,iommu=smmuv3"
    fi

    use_kvm=0
    [[ "$arch" == "x86_64" && "$KVM" -eq 1 && -r /dev/kvm && -w /dev/kvm ]] && use_kvm=1
    append="console=$console"
    _timer_word="$(kbl_timer_word "$arch" "$use_kvm")"
    [[ -n "$_kaslr_word" ]] && append="$append $_kaslr_word"
    [[ -n "$_timer_word" ]] && append="$append $_timer_word"
    [[ "$_iommu" == intel-iommu ]] && append="$append intel_iommu=on"
    [[ "$ROOT" == disk ]] && append="$append root=PARTUUID=$_puuid rootwait rw"
    # Extra command-line words.  Stated per tree with CMDLINE_EXTRA= in tree.conf and
    # added to with --append; never hardcoded here, because what a guest needs on its
    # command line is a property of that guest, not of the launcher.
    #
    # One thing this carries that is not a kernel parameter: the kernel hands any
    # unrecognised key=value on its command line to init as an ENVIRONMENT VARIABLE
    # (init/main.c unknown_bootoption).  That is the only place early enough to reach
    # PID 1 itself, which is why the rootfs alone cannot do it -- but it is also not
    # sufficient, because busybox init does not pass its environment on to what it
    # starts.  Measured: /proc/1/environ carries the value while a login shell's own
    # copy is empty.  The rootfs therefore re-exports it (rootfs/post-build.sh writes
    # the two lines into /etc/init.d/rcS and /etc/profile.d), and the two halves
    # together are what make it reach the processes that would otherwise trap.
    # v4.6-arm64/tree.conf carries the measured before/after and what still escapes.
    _cmdline_ok() { # _cmdline_ok VALUE SOURCE
        [[ "$1" != *[$'\n\r']* ]] || die "$2 contains a newline, which cannot be written into the run state"
        if [[ "$BOOT" == uefi ]]; then
            case "$1" in
                *\'* | *'"'* | *\\*) die "$2 contains a quote or backslash unsupported in a UEFI kernel argument" ;;
            esac
            return 0
        fi
        case "$1" in
            *\'*) die "$2 contains a single quote.  u-boot's 'setenv bootargs' argument ends
       at that quote and the rest is run as u-boot commands: $1" ;;
            *'"'* | *';'* | *'$'* | *'`'*) die "$2 contains quoting or shell syntax unsupported in a $BOOT boot: $1" ;;
        esac
    }
    # The tree's words first, then this run's.  kaslr and nokaslr are left out of
    # them: the one word KASLR needs is on the line already.
    _add_words() { # _add_words SOURCE TEXT...
        local source="$1" t w
        shift
        for t in "$@"; do
            [[ -n "$t" ]] || continue
            _cmdline_ok "$t" "$source"
            while IFS= read -r w; do append="$append $w"; done < <(kbl_cmdline_drop_kaslr "$t")
        done
    }
    _add_words "CMDLINE_EXTRA in $tree/tree.conf" "$_cmdx"
    _add_words "-append in $_qsource" ${_tappend[@]+"${_tappend[@]}"}
    _add_words "--append" ${APPEND_EXTRA[@]+"${APPEND_EXTRA[@]}"}
    _add_words "qemu -append after --" ${_rappend[@]+"${_rappend[@]}"}
    # The console is the guest's serial line, multiplexed with qemu's monitor on
    # this terminal and with signals off: Ctrl-C is a byte for the guest (it stops a
    # `ping` there instead of killing qemu), Ctrl-A X quits qemu, Ctrl-A C reaches
    # the monitor.  Stated rather than left to -nographic, whose own default is a
    # console WITH signals, and no monitor at all once QMP below takes the monitor
    # slot -- which is how Ctrl-C came to end the whole guest.  -nodefaults, because
    # every device the guest has is stated here: it drops QEMU's default CD-ROM,
    # floppy, parallel port and VGA.
    declare -a CMD=("$qemu" -machine "$machine" -m "$MEM" -smp "$SMP" -nographic -nodefaults
        -chardev stdio,id=kblcon,mux=on,signal=off)
    # Under UEFI, x86 KASLR puts the kernel at an address that only the guest's RAM tells.
    # attach looks for it there, in 4 seconds instead of 47 on a guest with 4 GiB when the
    # RAM is a file.
    _sharedram=0
    if [[ "$arch:$BOOT:$KASLR:$_ownram" == x86_64:uefi:1:0 && -n "$_membytes" ]]; then
        _sharedram=1
        CMD+=(-object "memory-backend-memfd,id=kblram,size=$_membytes,share=on" -machine memory-backend=kblram)
    fi
    # On a board the console is one of its UARTs; the UARTs before it get a null backend.
    for ((_u = 0; _u < _buart; _u++)); do CMD+=(-serial null); done
    CMD+=(-serial chardev:kblcon -object monitor-hmp,id=kblhmp,chardev=kblcon,readline=on)
    case "$_iommu" in
        intel-iommu) CMD+=(-device intel-iommu) ;;
        riscv-iommu-pci) CMD+=(-device riscv-iommu-pci,off=off) ;;
    esac

    # An entropy source.  A headless guest has no keyboard, no disk seek noise and no
    # hardware RNG, so its CRNG is seeded by whatever the kernel can manufacture on
    # its own -- and only kernels from 5.4 can (try_to_generate_entropy, jitter
    # entropy).  virtio-rng-pci exists on every machine kbuildlab drives (checked with
    # `-device help` on all three qemu-system binaries) and costs nothing; the guest
    # still needs CONFIG_HW_RANDOM_VIRTIO to use it, which the preset sets.
    #
    # This device is necessary and not sufficient on a pre-4.8 kernel, and the
    # difference was measured rather than assumed.  On v4.6.7/arm64 the driver binds,
    # khwrngd runs, and /proc/sys/kernel/random/entropy_avail reads ~1300 by t=2s --
    # yet getrandom() still blocked until t=110s.  The reason is that 4.6 has two
    # pools: khwrngd feeds the INPUT pool, while getrandom() waits on the NONBLOCKING
    # one, which is refilled only by a READ of /dev/urandom and only once per
    # kernel.random.urandom_min_reseed_secs (60).  Nothing reads urandom in that
    # window, so the guest waits with a full pool.  The rootfs's S00entropy drops the
    # interval and forces one refill; that is the half of the fix the launcher cannot
    # do, because there is no way to set a sysctl from a 4.6 kernel command line.
    if [[ $_nopci -eq 0 ]]; then
        CMD+=(-device virtio-rng-pci)
    else _bdrop+=("rng          none: $board has no PCI bus for virtio-rng-pci"); fi

    # Enough room for the copy before making it, with the size read from the file
    # rather than assumed.  `cp` onto a full tmpfs produces a truncated image that
    # boots into a firmware prompt with no explanation.
    _shm_room_for() {
        local src="$1" need avail
        need="$(stat -c%s "$src" 2>/dev/null)" || return 0
        avail="$(df -B1 --output=avail "$_statedir" 2>/dev/null | tail -1 | tr -dc 0-9)"
        [[ -n "$avail" ]] || return 0
        ((avail > need + (need / 4))) || die "$_statedir has $((avail / 1048576)) MiB free; this run needs \
$((need / 1048576)) MiB for the boot-disk copy. Free some, or point \$KBL_STATE_DIR elsewhere."
    }
    _bdisk=""
    _bvirt=""  # the disk the boot reads first, and its virtio device
    _usedtb="" # the device tree of a direct boot, unless qemu makes it
    case "$BOOT" in
        direct)
            [[ -z "$BIOS" ]] || die "--bios: a direct boot has no firmware of the tree's to replace; add --boot uboot or
       --boot uefi, or give QEMU its own firmware after --: -- -bios $BIOS"
            CMD+=(-kernel "$image")
            [[ -n "$PROBE" ]] || CMD+=(-append "$append")
            [[ -n "$INITRD" ]] && CMD+=(-initrd "$INITRD")
            _usedtb="${_dtb:-$_bdthand}"
            if [[ -n "$_usedtb" ]]; then
                _seeded "$_usedtb"
                CMD+=(-dtb "$_seeddtb")
            fi
            if [[ "$ROOT" == disk ]]; then
                _bdisk="$_sdboot"
                _bvirt="virtio-blk-pci"
            fi
            ;;
        uboot)
            _fwcfg=""
            if [[ -n "$BIOS" ]]; then
                ub="$BIOS"
            else
                kbl_tree_firmware "$tree"
                ub="$_fw_image"
                _fwcfg="$_fw_build/.config"
            fi
            [[ -f "$ub" ]] || die "firmware image not found: $ub
       kbuildlab firmware update $(kbl_tree_label "$tree") builds it"
            if [[ -z "$BIOS" ]]; then
                # shellcheck source=/dev/null
                source "${KBL_REPO}/lib/firmware.sh"
                _fw_fragments
                _fw_as_stated || die "$ub is not built from its source and settings as they are now
       kbuildlab firmware update $(kbl_tree_label "$tree") builds it again, and so does kbuildlab update"
            fi
            if [[ "$ROOT" != disk && -z "$PROBE" ]]; then
                bd="$(kbl_tree_get "$tree" BOOTDISK)"
                bd="$(kbl_tree_path "$tree" "${bd:-boot/uboot.img}")"
                [[ -f "$bd" ]] || die "no boot disk: $bd -- build it first with your workspace's firmware/build-bootdisk.sh (not shipped with kbuildlab; see README)"
            fi
            # Where boot.scr loads the image and the initramfs, which is also where
            # the kernel is entered (attach's hardware breakpoint).  On QEMU's virt
            # machine the defaults are its own: RAM at 1 GiB on arm64, at 2 GiB on
            # riscv64.  riscv64 enters at RAM base + text_offset whatever the load
            # address, because u-boot's booti moves every image in RAM there; u-boot
            # itself was loaded there too, but has relocated by the time boot.scr
            # runs.  Any other machine states both, and states RAM_BASE for the check
            # that they lie in the guest's RAM; virt's RAM base is its own.
            _ramb=""
            _dla=""
            _dra=""
            case "$arch:${machine%%,*}" in
                arm64:virt | arm64:virt-*)
                    _ramb=0x40000000
                    _dla=0x40200000
                    _dra=0x48000000
                    ;;
                riscv64:virt | riscv64:virt-*)
                    _ramb=0x80000000
                    _dla=0x80200000
                    _dra=0x88000000
                    ;;
            esac
            _rb="$(kbl_tree_get "$tree" RAM_BASE)"
            if [[ -n "$_rb" ]]; then
                [[ "$_rb" =~ ^0x[0-9a-fA-F]+$ ]] || die "RAM_BASE in $tree/tree.conf is '$_rb'; it is a hex address"
                _ramb="$_rb"
            fi
            la="$(kbl_tree_get "$tree" UBOOT_LOADADDR)"
            la="${la:-$_dla}"
            ra="$(kbl_tree_get "$tree" UBOOT_RDADDR)"
            ra="${ra:-$_dra}"
            [[ -n "$la" && -n "$ra" ]] || die "boot uboot on $arch $machine: state UBOOT_LOADADDR and UBOOT_RDADDR in
       $tree/tree.conf (only QEMU's virt machine has defaults)"
            for _a in "$la" "$ra"; do
                [[ "$_a" =~ ^0x[0-9a-fA-F]+$ ]] || die "boot uboot: '$_a' is not a hex address (UBOOT_LOADADDR / UBOOT_RDADDR)"
                [[ -n "$_ramb" ]] || continue
                ((_a >= _ramb)) && { [[ -z "$_membytes" ]] || ((_a < _ramb + _membytes)); } \
                    || die "boot uboot: $_a lies outside this guest's RAM ($_ramb + $MEM); fix UBOOT_LOADADDR / UBOOT_RDADDR"
            done
            command -v mkimage >/dev/null 2>&1 || die "mkimage (uboot-tools) required for boot uboot"
            command -v mcopy >/dev/null 2>&1 || die "mtools (mcopy) required for boot uboot"
            _loadaddr="$la" # attach's HW-bp goes here
            if [[ -n "$_dtb" || -n "$PROBE" ]]; then
                _fa="$(kbl_tree_get "$tree" UBOOT_FDTADDR)"
                [[ -n "$_fa" ]] || die "boot uboot with a device tree: state UBOOT_FDTADDR in $tree/tree.conf, the RAM address
       the firmware puts it at, clear of the kernel at $la and the initramfs at $ra"
                [[ "$_fa" =~ ^0x[0-9a-fA-F]+$ ]] || die "UBOOT_FDTADDR in $tree/tree.conf is '$_fa'; it is a hex address"
                [[ -n "$_ramb" && -n "$_membytes" ]] || die "boot uboot with a device tree: state RAM_BASE in $tree/tree.conf and a MEM
       kbuildlab can read, so that UBOOT_FDTADDR can be held against the guest's RAM"
                ((_fa >= _ramb && _fa < _ramb + _membytes)) \
                    || die "boot uboot: UBOOT_FDTADDR $_fa lies outside this guest's RAM ($_ramb + $MEM)"
                _dtroom=$((_ramb + _membytes - _fa))
            fi
            if [[ -n "$_dtb" ]]; then
                _seeddtb="$_dtb"
                # The firmware adds a seed at every boot to a tree that states none.
                ! _dt prop "$_dtb" /chosen kaslr-seed >/dev/null || _seeded "$_dtb"
                _dsz="$(stat -c%s "$_seeddtb")"
                _pad="$(sed -n 's/^CONFIG_SYS_FDT_PAD=//p' "$_fwcfg" 2>/dev/null | head -1)"
                [[ "$_pad" =~ ^(0x[0-9a-fA-F]+|[0-9]+)$ ]] && _dsz=$((_dsz + _pad))
                _ksz="$(_dt image-size "$image")" || _ksz="$(stat -c%s "$image")"
                _overlaps "$_fa" "$_dsz" "$la" "$_ksz" \
                    && die "boot uboot: the device tree at UBOOT_FDTADDR $_fa (up to $_dsz bytes) would lie in the kernel,
       which occupies $_ksz bytes from $la; state another UBOOT_FDTADDR in $tree/tree.conf"
                [[ -n "$INITRD" ]] && _overlaps "$_fa" "$_dsz" "$ra" "$(stat -c%s "$INITRD")" \
                    && die "boot uboot: the device tree at UBOOT_FDTADDR $_fa (up to $_dsz bytes) would lie in the initramfs,
       which occupies $(stat -c%s "$INITRD") bytes from $ra; state another UBOOT_FDTADDR in $tree/tree.conf"
                ((_dsz <= _dtroom)) || die "boot uboot: the device tree at UBOOT_FDTADDR $_fa (up to $_dsz bytes) runs past the end of RAM"
                _loads=(--load kernel "$la" "$_ksz" --load "device tree" "$_fa" "$_dsz")
                [[ -z "$INITRD" ]] || _loads+=(--load initramfs "$ra" "$(stat -c%s "$INITRD")")
            fi
            if [[ -n "$PROBE" ]]; then
                command -v sfdisk >/dev/null 2>&1 || die "sfdisk (util-linux) required to ask the firmware for its device tree"
                command -v mformat >/dev/null 2>&1 || die "mtools (mformat) required to ask the firmware for its device tree"
                shmdisk="$_work/boot.img"
                { truncate -s 2M "$shmdisk" \
                    && printf 'label: dos\nstart=2048, type=0c, bootable\n' | sfdisk "$shmdisk" >/dev/null 2>&1 \
                    && mformat -i "${shmdisk}@@1M" -v KBLBOOT ::; } || die "could not make the boot disk $shmdisk"
                _bdisk="$shmdisk"
                _fat="${shmdisk}@@1M"
                _bfull="$shmdisk is full"
            elif [[ "$ROOT" == disk ]]; then
                _bdisk="$_sdboot"
                _fat="${_sdboot}@@${_p1off}"
                _bfull="larger than partition 1? raise BOOTPART_SIZE and pass --reset-sysdisk"
            else
                _shm_room_for "$bd"
                shmdisk="$_work/boot.img"
                cp -f "$bd" "$shmdisk" || die "could not copy $bd to $shmdisk"
                _bdisk="$shmdisk"
                _fat="${shmdisk}@@1M"
                _bfull="larger than the free space in $bd? rebuild it: firmware/build-bootdisk.sh"
            fi
            # QEMU reads an eMMC at 5 MB/s, because it handles every byte on its own.  The
            # kernel goes there gzipped, and the firmware unpacks it from the page behind
            # the place it is loaded to.
            _kgz=""
            if [[ "$STORAGE" == emmc ]] && grep -qsx 'CONFIG_CMD_UNZIP=y' "$_fwcfg"; then
                _page="$(getconf PAGESIZE)"
                _kgz="$(printf '%#x' $(((la + $(stat -L -c%s "$image") + _page - 1) / _page * _page)))"
            fi
            # u-boot ignores QEMU -append, so this run's bootargs ride in boot.scr.
            # The initrd is loaded, and named to booti, only when there is one: `-`
            # in its place is how booti is told there is none.  Loading it anyway
            # under --no-initrd would boot a root filesystem the caller asked not to
            # have, and the flag would look like it did nothing.
            # U-Boot's script boot method exports where it found boot.scr; only the
            # virtio boot disk keeps the fixed address it has always had.
            # shellcheck disable=SC2016
            _ldev='${devtype} ${devnum}:${distro_bootpart}'
            [[ "$ROOT" != disk && "$STORAGE" == virtio ]] && _ldev="virtio 0:1"
            _bc="$(mktemp -p "$_work")"
            _bs="$(mktemp -p "$_work")"
            # shellcheck disable=SC2016
            _fdt='${fdtcontroladdr}'
            [[ -n "$_dtb" ]] && _fdt="$_fa"
            if [[ -n "$PROBE" ]]; then
                # shellcheck disable=SC2016
                printf 'fdt addr ${fdtcontroladdr}\nfdt header get kbl_fdt_size totalsize\ncp.b ${fdtcontroladdr} %s ${kbl_fdt_size}\n' \
                    "$_fa" >"$_bc"
            else
                {
                    if [[ -n "$_kgz" ]]; then
                        printf 'load %s %s /Image.gz\nunzip %s %s\n' "$_ldev" "$_kgz" "$_kgz" "$la"
                    else
                        printf 'load %s %s /Image\n' "$_ldev" "$la"
                    fi
                    [[ -n "$_dtb" ]] && printf 'load %s %s /%s\nsetenv fdt_high 0xffffffffffffffff\n' "$_ldev" "$_fa" "$_dtname"
                    [[ -n "$INITRD" ]] && printf 'load %s %s /rootfs.cpio.gz\n' "$_ldev" "$ra"
                    printf "setenv bootargs '%s'\n" "$append"
                    if [[ -n "$INITRD" ]]; then
                        printf 'booti %s %s:${filesize} %s\n' "$la" "$ra" "$_fdt"
                    else
                        printf 'booti %s - %s\n' "$la" "$_fdt"
                    fi
                } >"$_bc"
            fi
            # mkimage's arch name for riscv is "riscv", not the tree's "riscv64".
            _mka="$arch"
            [[ "$arch" == riscv64 ]] && _mka="riscv"
            mkimage -A "$_mka" -O linux -T script -C none -d "$_bc" "$_bs" >/dev/null 2>&1 \
                || die "mkimage failed to build boot.scr"
            mcopy -o -i "$_fat" "$_bs" ::/boot.scr \
                || die "could not write boot.scr into $_bdisk"
            rm -f "$_bc" "$_bs"
            _bc=""
            _bs=""
            # The boot disk carries the kernel and the initramfs as files, put there
            # by firmware/build-bootdisk.sh on the day it ran.  Copy today's in over
            # them.  What this writes to is the per-run /dev/shm copy, so the
            # on-disk image is untouched -- and a kernel rebuilt since then cannot
            # be shadowed by the one baked in.  That failure has no symptom: the
            # guest boots either way, and only the version string says which.
            if [[ -z "$PROBE" ]]; then
                if [[ -n "$_kgz" ]]; then
                    mdel -i "$_fat" ::/Image >/dev/null 2>&1 || true
                    gzip -1 -c "$image" | mcopy -o -i "$_fat" - ::/Image.gz
                else
                    mdel -i "$_fat" ::/Image.gz >/dev/null 2>&1 || true
                    mcopy -o -i "$_fat" "$image" ::/Image
                fi || die "could not write $image into $_bdisk -- $_bfull"
                if [[ -n "$INITRD" ]]; then
                    mcopy -o -i "$_fat" "$INITRD" ::/rootfs.cpio.gz \
                        || die "could not write $INITRD into the boot-disk copy (see above)"
                else
                    mdel -i "$_fat" ::/rootfs.cpio.gz >/dev/null 2>&1 || true
                fi
                if [[ -n "$_dtb" ]]; then
                    mcopy -o -i "$_fat" "$_seeddtb" "::/$_dtname" \
                        || die "could not write $_dtb into $_bdisk -- $_bfull"
                    mcopy -i "$_fat" "::/$_dtname" - 2>/dev/null | cmp -s - "$_seeddtb" \
                        || die "$_bdisk does not hold $_dtb as it was written: /$_dtname reads back different"
                else
                    mdel -i "$_fat" "::/$_dtname" >/dev/null 2>&1 || true
                fi
            fi
            _bvirt="virtio-blk-pci"
            # Firmware placement differs: on arm64 u-boot IS the -bios firmware; on
            # riscv the M-mode firmware is OpenSBI (QEMU's default -bios) and u-boot
            # is its S-mode payload, loaded via -kernel.
            case "$arch" in
                riscv64) CMD+=(-kernel "$ub") ;;
                *) CMD+=(-bios "$ub") ;;
            esac
            ;;
        uefi)
            # UEFI: OVMF firmware (pflash CODE read-only + a per-run writable VARS
            # copy) boots grub2 from an ESP disk. Paths per tree; --bios overrides CODE.
            code="${BIOS:-$(kbl_tree_get "$tree" OVMF_CODE)}"
            vars="$(kbl_tree_get "$tree" OVMF_VARS)"
            # A tree that states no OVMF boots the one QEMU's own firmware
            # descriptors name for this machine (lib/qemufw.py).
            if [[ -z "$code" || -z "$vars" ]]; then
                mapfile -t _ovmf < <(python3 "${KBL_REPO}/lib/qemufw.py" uefi "$qemu" "$machine")
                if [[ ${#_ovmf[@]} -eq 2 ]]; then
                    code="${code:-${_ovmf[0]}}"
                    vars="${vars:-${_ovmf[1]}}"
                    say "firmware     ${_ovmf[0]}, as QEMU's firmware descriptors name it for $machine"
                fi
            fi
            [[ -n "$code" && -n "$vars" ]] || die "boot uefi: no OVMF: state OVMF_CODE= and OVMF_VARS= in $tree/tree.conf
       (QEMU's firmware descriptors name none for $machine)"
            code="$(kbl_tree_path "$tree" "$code")"
            vars="$(kbl_tree_path "$tree" "$vars")"
            [[ -f "$code" && -f "$vars" ]] || die "OVMF firmware not found: $code / $vars"
            if [[ "$ROOT" != disk ]]; then
                bd="$(kbl_tree_get "$tree" BOOTDISK)"
                bd="$(kbl_tree_path "$tree" "${bd:-boot/esp.img}")"
                [[ -f "$bd" ]] || die "no ESP disk: $bd -- build it first with your workspace's firmware/build-esp.sh (not shipped with kbuildlab; see README)"
            fi
            _loadaddr="$(kbl_tree_get "$tree" UEFI_ENTRY)"
            command -v mcopy >/dev/null 2>&1 || die "mtools (mcopy) required for boot uefi"
            if [[ "$ROOT" == disk ]]; then
                _bdisk="$_sdboot"
                _fat="${_sdboot}@@${_p1off}"
                _bfull="larger than partition 1? raise BOOTPART_SIZE and pass --reset-sysdisk"
            else
                _shm_room_for "$bd"
                shmdisk="$_work/boot.img"
                cp -f "$bd" "$shmdisk" || die "could not copy $bd to $shmdisk"
                _bdisk="$shmdisk"
                _fat="${shmdisk}@@1M"
                _bfull="larger than the free space in $bd? rebuild it: firmware/build-esp.sh"
            fi
            shmvars="$_work/vars.fd"
            cp -f "$vars" "$shmvars" || die "could not copy $vars to $shmvars"
            # Rewrite grub.cfg with this run's bootargs (kaslr/console).  The initrd
            # line is written only when there is one: grub loads what the config
            # names, so leaving it in under --no-initrd would boot a root filesystem
            # the caller asked not to have, and the flag would look like it did
            # nothing.
            # OVMF's console leaves SGR 40 in force, which bands every kernel line on a
            # palette whose color0 is not the background.  On its own serial terminal
            # grub answers a color_normal write with ESC[m, which clears it.
            _gc="$(mktemp -p "$_work")"
            _cmdline_ok "$append" "the kernel command line"
            read -r -a _grub_args <<<"$append"
            {
                [[ "$console" =~ ^ttyS([0-9]+)$ ]] \
                    && printf 'serial --unit=%s\nterminal_output serial\nset color_normal=$color_normal\n' "${BASH_REMATCH[1]}"
                printf 'if [ ! -f /vmlinuz ]; then search --no-floppy --set=root --file /vmlinuz; fi\n'
                printf 'linux /vmlinuz'
                printf " '%s'" "${_grub_args[@]}"
                printf '\n'
                [[ -n "$INITRD" ]] && printf 'initrd /rootfs.cpio.gz\n'
                printf 'boot\n'
            } >"$_gc"
            mcopy -o -i "$_fat" "$_gc" ::/grub.cfg \
                || die "could not write grub.cfg into $_bdisk"
            rm -f "$_gc"
            _gc=""
            # The ESP carries the kernel and the initramfs as files, and
            # firmware/build-esp.sh put whatever was current the day it ran into
            # them.  Copy today's in over them.  What this writes to is the per-run
            # /dev/shm copy, so the on-disk ESP is untouched, and a kernel rebuilt
            # since then cannot be shadowed by the one baked in -- a failure with no
            # symptom, because the guest boots either way and only the version
            # string says which.
            mcopy -o -i "$_fat" "$image" ::/vmlinuz \
                || die "could not write $image into $_bdisk -- $_bfull"
            if [[ -n "$INITRD" ]]; then
                mcopy -o -i "$_fat" "$INITRD" ::/rootfs.cpio.gz \
                    || die "could not write $INITRD into the ESP copy (see above)"
            else
                # Nothing names it now, but an unreferenced file is still a file a
                # future grub.cfg could pick up.  Best effort; absence is fine.
                mdel -i "$_fat" ::/rootfs.cpio.gz >/dev/null 2>&1 || true
            fi
            # The system disk's partition 1 is its ESP, so the loader goes there too.
            # -D s skips a directory that is there; without it mtools asks on a terminal.
            if [[ "$ROOT" == disk ]]; then
                mmd -D s -i "$_fat" ::/EFI >/dev/null 2>&1
                mmd -D s -i "$_fat" ::/EFI/BOOT >/dev/null 2>&1
                mcopy -o -i "$_fat" "$_efil" ::/EFI/BOOT/BOOTX64.EFI \
                    || die "could not write $_efil into $_bdisk"
            fi
            CMD+=(-drive "if=pflash,format=raw,readonly=on,file=${code}"
                -drive "if=pflash,format=raw,file=${shmvars}")
            _bvirt="virtio-blk-pci"
            ;;
        *) die "unknown boot mode '$BOOT' (known: direct, uboot, uefi)" ;;
    esac
    # The disk the boot reads first: a firmware chain's boot disk, or the system disk.
    # QEMU's eMMC refuses some sizes a boot disk has (113 MiB: not a power of two)
    # and takes every power of two, so the copy this run made for itself grows to
    # the next one; the space past its partitions stays empty and costs nothing on
    # disk.  A disk the tree keeps is never resized here.
    if [[ -n "$_bdisk" && "$_bdisk" == "$shmdisk" && "$STORAGE" == emmc ]]; then
        _bsz="$(stat -c%s "$_bdisk")" || die "cannot read the size of $_bdisk"
        _p2=1
        while ((_p2 < _bsz)); do _p2=$((_p2 * 2)); done
        truncate -s "$_p2" "$_bdisk" || die "could not grow $_bdisk to $_p2 bytes for the eMMC"
    fi
    [[ -n "$_bdisk" ]] && _disk sys hd0 "$_bdisk" "$_bvirt"
    # Attach the persistent disk (after any boot disk, so it never displaces hd0). The
    # serial is how the guest tells it apart from the boot disk regardless of which
    # /dev/vdX each lands on; nvme, emmc and a board's slot carry none, and there the guest
    # finds it by its ext4 label kblpersist. Not in the cleanup trap: this image is meant
    # to persist.
    if [[ $persist_ok -eq 1 && -n "$board" ]]; then
        CMD+=(-drive "file=${persist_disk},format=raw,id=kblpersist,${_bpdrive}")
    elif [[ $persist_ok -eq 1 ]]; then
        _disk persist kblpersist "$persist_disk" "$persist_dev" serial=kblpersist
    fi
    # ROOT=disk: today's modules archive goes on the boot partition as
    # /modules.cpio.gz; without a current one, an old archive there is removed so the
    # guest cannot install modules of another build.
    if [[ "$ROOT" == disk ]]; then
        if [[ -n "$_mfw" ]]; then
            mcopy -o -i "${_sdboot}@@${_p1off}" "$_mfw" ::/modules.cpio.gz \
                || die "could not write $_mfw into the boot partition of $_sdboot -- larger than
       partition 1? raise BOOTPART_SIZE and pass --reset-sysdisk"
        else
            mdel -i "${_sdboot}@@${_p1off}" ::/modules.cpio.gz >/dev/null 2>&1 || true
        fi
    fi
    # User-mode (SLIRP) networking on a virtio NIC: no host setup, gives the guest
    # DHCP + DNS + outbound (ping/tcpdump/apt), 10.0.2.15 behind gateway 10.0.2.2.
    # virtio-net-pci works on every machine here (pc, arm64 virt, riscv virt all PCIe).
    # A host->guest:22 forward lets neovim edit files in the guest over SSH
    # (nvim scp://root@localhost:<sshport>//path, password "root").
    _lan=()
    if [[ $NET -eq 1 ]]; then
        [[ -n "$SSHPORT" ]] || SSHPORT="$(kbl_tree_get "$tree" SSH_PORT)"
        SSHPORT="${SSHPORT:-2222}"
        SSHPORT="$(kbl_port "$SSHPORT")" || die "ssh port must be between 1 and 65535"
        if [[ $SSHPORT_SET -eq 1 ]]; then
            _claim_aux ssh "$SSHPORT" \
                || die "ssh port $SSHPORT is in use (you asked for it); pick another with --ssh-port"
        else
            _so="$SSHPORT"
            SSHPORT=""
            _end_port=$((_so + _span < 65535 ? _so + _span : 65535))
            for ((_p = _so; _p <= _end_port; _p++)); do
                _claim_aux ssh "$_p" || continue
                SSHPORT="$_p"
                break
            done
            [[ -n "$SSHPORT" ]] || die "no free ssh-forward port near $_so"
        fi
        # The primary NIC is virtio over PCIe unless NIC_DEVICE in tree.conf names
        # another device type.
        _nicdev="$(kbl_tree_get "$tree" NIC_DEVICE)"
        _nicsay="${_nicdev:-virtio}"
        _nicdev="${_nicdev:-virtio-net-pci}"
        # A board's NIC is on the SoC, so it takes its backend from -nic.
        if [[ -n "$board" ]]; then
            _nicsay="$_bnic"
            CMD+=(-nic "user,model=${_bnic},hostfwd=tcp:127.0.0.1:${SSHPORT}-:22")
        else
            CMD+=(-netdev "user,id=net0,hostfwd=tcp:127.0.0.1:${SSHPORT}-:22"
                -device "${_nicdev},netdev=net0")
        fi
        # LAN_NICS: more ports of the guest's own on one private segment (hub 1; the
        # legacy -net options use hub 0), so XDP and RDMA can run between them; qemu
        # warns that this hub reaches no host network, which is the point.
        read -r -a _lan <<<"$(kbl_tree_get "$tree" LAN_NICS)"
        if [[ $_nopci -eq 1 && ${#_lan[@]} -gt 0 ]]; then
            _bdrop+=("lan          none: $board has no PCI bus for ${_lan[*]}")
            _lan=()
        fi
        _n=0
        for _t in ${_lan[@]+"${_lan[@]}"}; do
            CMD+=(-netdev "hubport,id=kbllan${_n},hubid=1" -device "${_t},netdev=kbllan${_n}")
            _n=$((_n + 1))
        done
    else
        # Omitting our NIC is not the same as having none: qemu creates its DEFAULT
        # user-mode NIC on any machine that has one, so --no-net used to print
        # "net none" over a guest that had a working DHCP lease.  `-nic none` is what
        # actually suppresses it, and any measurement taken under --no-net -- boot
        # timing, entropy, syscall counts -- depended on this being true.
        CMD+=(-nic none)
    fi
    # `-cpu host` needs KVM; under TCG (the default, wanted for deterministic early
    # -boot HW breakpoints) fall back to a fully-featured emulated CPU.
    if [[ "$cpu" == "host" && $use_kvm -eq 0 ]]; then
        cpu="max"
        say "cpu          max (the tree states host, which needs KVM; this run uses TCG)"
    fi
    # Paging profile as CPU features (stated per tree, never hardcoded): the kernel
    # uses the widest paging the CPU advertises, so e.g. CPU_PAGING="la57=off" pins
    # x86 to 4-level and "sv48=off,sv57=off" pins riscv to Sv39 -- no kernel rebuild.
    cpu_paging="$(kbl_tree_get "$tree" CPU_PAGING)"
    [[ -n "$cpu" && -n "$cpu_paging" ]] && cpu="${cpu},${cpu_paging}"
    # A riscv64 kernel first asks the CPU for the seed of its KASLR (Zkr).  In a direct boot
    # nothing else has one: no firmware adds it, and QEMU refuses its own device tree with a
    # seed added when the machine has the IOMMU (FDT_ERR_EXISTS).
    [[ -n "$cpu" && $KASLR -eq 1 && "$arch:$BOOT:$_usedtb" == riscv64:direct: ]] && cpu="${cpu},zkr=on"
    [[ -n "$cpu" ]] && CMD+=(-cpu "$cpu")
    [[ $use_kvm -eq 1 ]] && CMD+=(-enable-kvm)
    # Where the gdbstub listens.  `-gdb tcp::N` binds 0.0.0.0 AND [::], and a gdbstub
    # is an unauthenticated read/write channel into the guest's memory -- so the
    # default is the loopback address, and a tree that genuinely wants to be reached
    # from another machine says so with GDB_BIND= rather than every tree being
    # exposed because one of them needed it.  run-gdb.sh, the one reader of this,
    # parses the tcp:HOST:PORT form.
    _gbind="${KBL_GDB_BIND:-$(kbl_tree_get "$tree" GDB_BIND)}"
    _gbind="${_gbind:-127.0.0.1}"
    CMD+=(-gdb "tcp:${_gbind}:${PORT}")

    # drgn's way in (`kbuildlab drgn`).  Both transports: drgn identifies a Linux
    # guest by itself only over the unix socket, and the TCP port is what makes the
    # guest reachable the way the gdb port is.  Neither pauses the guest nor
    # displaces the one client the gdbstub serves.
    #
    # QMP_PORT is stated by the tree, never derived from GDB_PORT: a computed port is
    # a contract nobody wrote down, and it collides the first time two trees are
    # given adjacent gdb ports.
    if [[ $QMP -eq 1 ]]; then
        [[ -n "$QMPPORT" ]] || QMPPORT="$(kbl_tree_get "$tree" QMP_PORT)"
        [[ -n "$QMPPORT" ]] || die "no qmp port: state QMP_PORT in $tree/tree.conf, pass
       --qmp-port, or run with --no-qmp (which also drops the vmcoreinfo device
       and leaves drgn no way in)"
        QMPPORT="$(kbl_port "$QMPPORT")" || die "qmp port must be between 1 and 65535"
        if [[ $QMPPORT_SET -eq 1 ]]; then
            _claim_aux qmp "$QMPPORT" \
                || die "qmp port $QMPPORT is in use (you asked for it); pick another with --qmp-port"
        else
            _qo="$QMPPORT"
            QMPPORT=""
            _end_port=$((_qo + _span < 65535 ? _qo + _span : 65535))
            for ((_p = _qo; _p <= _end_port; _p++)); do
                _claim_aux qmp "$_p" || continue
                QMPPORT="$_p"
                break
            done
            [[ -n "$QMPPORT" ]] || die "no free qmp port in $_qo..$_end_port"
            [[ "$QMPPORT" == "$_qo" ]] || say "qmp          $_qo busy -> using $QMPPORT"
        fi
        qmpsock="$_work/qmp.sock"
        CMD+=(-chardev "socket,id=kblqmpunix,path=${qmpsock//,/,,},server=on,wait=off"
            -object monitor-qmp,id=kblqmp0,chardev=kblqmpunix
            -chardev "socket,id=kblqmptcp,host=127.0.0.1,port=${QMPPORT},server=on,wait=off"
            -object monitor-qmp,id=kblqmp1,chardev=kblqmptcp)
        # advertises the guest's VMCOREINFO note; the guest half is
        # CONFIG_FW_CFG_SYSFS + CONFIG_VMCORE_INFO
        if [[ $_nofwcfg -eq 0 ]]; then
            CMD+=(-device vmcoreinfo)
        else _bdrop+=("vmcoreinfo   none: $board has no fw_cfg -- drgn has no way in"); fi
    fi
    # Hardware the guest can have without owning any: controllers QEMU emulates,
    # each driven by its real driver (presets/soft/emulated.config builds them), so
    # probe, DMA and interrupt paths are all there to trace.  Disks are null-co --
    # reads return zeros, writes vanish -- so nothing is created on the host; the
    # CTU CAN FD's two channels share one bus and hear each other.  All PCI, so a
    # board without a PCI bus has none.  A machine known to have PCI Express has them
    # unless told otherwise.
    _express=0
    case "$arch:${machine%%,*}" in
        x86_64:q35 | x86_64:pc-q35-* | arm64:virt | arm64:virt-* | riscv64:virt | riscv64:virt-*)
            [[ -n "$board" ]] || _express=1
            ;;
    esac
    [[ $EMULATE_SET -eq 1 ]] || EMULATE="$(kbl_tree_get "$tree" EMULATE)"
    EMULATE="${EMULATE:-$_express}"
    if [[ "$EMULATE" == 1 && $_nopci -eq 1 ]]; then
        EMULATE=0
        _bdrop+=("emulate      none: $board has no PCI bus for the emulated controllers")
    fi
    _emulated=()
    _without=()
    _bench=()
    _room=""
    _cxl=""
    _cxlnode=""
    _models=""
    _model() { [[ "$_models" == *"name \"$1\""* ]]; }
    _emulate() { # _emulate WHAT MODEL ARGUMENT...: unless this QEMU has no such device
        if _model "$2"; then
            _emulated+=("$1")
            CMD+=("${@:3}")
        else _without+=("$1 (not in this QEMU)"); fi
    }
    _property() { [[ "$("$qemu" -device "$1,help" 2>/dev/null)" == *" $2="* ]]; }
    _built() { grep -Eqx "CONFIG_$1=[ym]" "$src/.config" 2>/dev/null; }
    if [[ "$EMULATE" == 1 ]]; then
        _models="$("$qemu" -machine none -device help 2>/dev/null)" || _models=""
        # A memory device lies above the RAM, in room that only maxmem makes.  On
        # x86_64 this run makes it.  The room moves the PCI windows, which a device
        # tree attached to the tree states, so elsewhere MEM has to ask for it.
        if [[ "$MEM" == *maxmem=* ]]; then
            _room="$MEM"
        elif [[ "$arch:$_ownram" == x86_64:0 && -n "$_membytes" ]] && _built MEMORY_HOTPLUG; then
            _room="slots=4,maxmem=$((_membytes + 8 * 1024 * 1024 * 1024))"
        fi
        # Linux finds a CXL host bridge by ACPI alone, which q35 has in every boot.
        # One that the tree or this run attaches itself takes the place of ours.
        if [[ $_express -eq 0 || "${_qargs[*]-} ${EXTRA[*]-}" == *pxb-cxl* ]]; then
            :
        elif ! _built CXL_ACPI; then
            _without+=("CXL (not in this kernel)")
        elif [[ "$arch" != x86_64 ]]; then
            _without+=("CXL (Linux finds it by ACPI only)")
        elif _model pxb-cxl && _property cxl-type3 volatile-memdev; then
            _cxl=1
            # With slots for memory QEMU describes NUMA node 0, and Linux adds one for
            # the CXL window.  A device on pcie.0 has no node, and the driver of
            # virtio-crypto wants one where there are two: it goes below the bridge.
            [[ "$_room" != *slots=[1-9]* ]] || _cxlnode=,numa_node=0
        else _without+=("CXL (not in this QEMU)"); fi
        # Beside STORAGE=nvme's controller this one needs a serial of its own: QEMU
        # derives the subsystem NQN from it, and Linux rejects a second controller
        # of one subsystem.
        _ens=kblnvme
        [[ "$STORAGE" == nvme ]] && _ens=kblnvme-null
        _emulate nvme nvme -blockdev node-name=kblnvme,driver=null-co -device "nvme,serial=${_ens},drive=kblnvme"
        _emulate virtio-scsi virtio-scsi-pci -device virtio-scsi-pci,id=kblscsi \
            -blockdev node-name=kblscsid,driver=null-co -device scsi-hd,bus=kblscsi.0,drive=kblscsid
        _emulate usb qemu-xhci -device qemu-xhci,id=kblxhci \
            -device usb-kbd,bus=kblxhci.0 -device usb-tablet,bus=kblxhci.0 \
            -blockdev node-name=kblusb,driver=null-co -device usb-storage,bus=kblxhci.0,drive=kblusb
        _emulate "virtio input" virtio-keyboard-pci -device virtio-keyboard-pci -device virtio-tablet-pci
        _emulate virtio-gpu virtio-gpu-pci -device virtio-gpu-pci
        _emulate virtio-sound virtio-sound-pci -audiodev none,id=kblvsnd -device virtio-sound-pci,audiodev=kblvsnd
        [[ -n "$_cxlnode" ]] || _emulate virtio-crypto virtio-crypto-pci \
            -object cryptodev-backend-builtin,id=kblcrypto -device virtio-crypto-pci,cryptodev=kblcrypto
        _emulate virtio-balloon virtio-balloon-pci -device virtio-balloon-pci
        _emulate virtio-console virtconsole -chardev null,id=kblvcon -device virtio-serial-pci \
            -device virtconsole,chardev=kblvcon
        _emulate "can x2" ctucan_pci -object can-bus,id=kblcan -device ctucan_pci,canbus0=kblcan,canbus1=kblcan
    fi
    read -r -a _pcie <<<"$(kbl_tree_get "$tree" PCIE_DEVICES)"
    _pcie+=(${PCIE_EXTRA[@]+"${PCIE_EXTRA[@]}"})
    if [[ $_nopci -eq 1 && ${#_pcie[@]} -gt 0 ]]; then
        _bdrop+=("pcie         none: $board has no PCI bus for ${_pcie[*]}")
        _pcie=()
    fi
    _n=0
    for _d in ${_pcie[@]+"${_pcie[@]}"}; do
        _root_port "kblpcie$_n"
        CMD+=(-device "$_d,bus=kblpcie$_n")
        _n=$((_n + 1))
    done
    wsock=""
    if [[ -t 0 && $_nopci -eq 1 ]]; then
        _bdrop+=("winsize      none: $board has no PCI bus for the virtio-serial port")
    elif [[ -t 0 ]]; then
        wsock="$_work/wsz.sock"
        _wsdev="virtio-serial-pci"
        CMD+=(-chardev "socket,id=kblwsz,path=${wsock//,/,,},server=on,wait=off"
            -device "${_wsdev},id=kblwszbus"
            -device "virtserialport,bus=kblwszbus.0,chardev=kblwsz,name=org.kbuildlab.winsize")
    fi
    [[ $RUN -eq 1 ]] || CMD+=(-S)
    # QEMU_ARGS (or the board's), without the -append taken out above.
    CMD+=(${_qargs[@]+"${_qargs[@]}"})
    CMD+=("${EXTRA[@]+"${EXTRA[@]}"}")

    # The rest of --emulate, on PCI Express or in the memory map: what the subsystems
    # of presets/soft/subsystems.config work on.  It comes after every other device,
    # so that none of those gets another PCI address than it has without these.  Each
    # names its bus: QEMU puts one that does not behind a host bridge of the caller's.
    if [[ "$EMULATE" == 1 && $_express -eq 0 ]]; then
        _without+=("edu, igb, SR-IOV, hotplug, virtio-mem, virtio-pmem, CXL (${board:+--board }${board:-MACHINE=$machine})")
    elif [[ "$EMULATE" == 1 ]]; then
        # edu and igb have no driver in a tree: they are there for VFIO and for a
        # driver of your own.  A scan would find igb's and build it (lib/drivers.sh).
        # One that the tree or this run attaches itself takes the place of ours.
        if [[ " ${_pcie[*]-}" == *" edu"* ]]; then
            :
        elif _model edu; then
            _root_port kbledu bus=pcie.0
            CMD+=(-device edu,bus=kbledu)
            _bench+=(edu)
        else _without+=("edu (not in this QEMU)"); fi
        if [[ " ${_pcie[*]-}" == *" igb"* || -n "${KBL_DRIVERS_BOOT:-}" ]]; then
            :
        elif _model igb; then
            _root_port kbligb bus=pcie.0
            _igb=igb,bus=kbligb
            if [[ $NET -eq 1 ]]; then
                CMD+=(-netdev hubport,id=kbligbnet,hubid=1)
                _igb+=,netdev=kbligbnet
            fi
            CMD+=(-device "$_igb")
            _bench+=(igb)
        else _without+=("igb (not in this QEMU)"); fi
        if ! grep -q sriov_configure "$src/drivers/nvme/host/pci.c" 2>/dev/null; then
            _without+=("nvme with SR-IOV (not in this kernel)")
        elif _model nvme-ns && _property nvme sriov_vq_flexible; then
            _root_port kblnvmevf bus=pcie.0
            CMD+=(-device nvme-subsys,id=kblnvmesub
                -device "nvme,id=kblnvmepf,serial=kblsriov,subsys=kblnvmesub,bus=kblnvmevf,sriov_max_vfs=2,sriov_vq_flexible=4,sriov_vi_flexible=2"
                -blockdev driver=null-co,node-name=kblzones,size=67108864,read-zeroes=on
                -device nvme-ns,bus=kblnvmepf,drive=kblzones,nsid=1,zoned=on,zoned.zone_size=4M,zoned.zone_capacity=4M)
            _bench+=("nvme with SR-IOV and zones")
        else _without+=("nvme with SR-IOV (not in this QEMU)"); fi
        _root_port kblhotplug bus=pcie.0
        _bench+=("a free hotplug port (kblhotplug)")
        [[ -z "$_room" || "$_room" == "$MEM" ]] || CMD+=(-m "$_room")
        for _d in mem pmem; do
            if ! _built "VIRTIO_${_d^^}"; then
                _without+=("virtio-$_d (not in this kernel)")
            elif ! _model "virtio-$_d-pci"; then
                _without+=("virtio-$_d (not in this QEMU)")
            elif [[ -z "$_room" ]]; then
                _without+=("virtio-$_d (needs ${_dtb:+--no-dtb }--mem $MEM,slots=4,maxmem=SIZE)")
            elif [[ "$_d" == mem ]]; then
                CMD+=(-object memory-backend-ram,id=kblvmemram,size=2G,reserve=off
                    -device virtio-mem-pci,bus=pcie.0,id=kblvmem,memdev=kblvmemram,requested-size=0)
                _bench+=("virtio-mem (kblvmem, 2G to plug)")
            else
                CMD+=(-object memory-backend-ram,id=kblpmemram,size=256M,share=on
                    -device virtio-pmem-pci,bus=pcie.0,memdev=kblpmemram)
                _bench+=("virtio-pmem 256M")
            fi
        done
        if [[ -n "$_cxl" ]]; then
            CMD+=(-machine cxl=on -object memory-backend-ram,id=kblcxlram,share=on,size=512M
                -device "pxb-cxl,bus_nr=128,bus=pcie.0,id=kblcxl$_cxlnode" -device cxl-rp,port=0,bus=kblcxl,id=kblcxlrp,chassis=99,slot=9
                -device cxl-type3,bus=kblcxlrp,volatile-memdev=kblcxlram,id=kblcxlmem
                -machine cxl-fmw.0.targets.0=kblcxl,cxl-fmw.0.size=4G)
            _bench+=("CXL memory 512M")
            [[ -z "$_cxlnode" ]] || _emulate virtio-crypto virtio-crypto-pci \
                -device pcie-root-port,bus=kblcxl,id=kblcryptorp,chassis=98,slot=8 \
                -object cryptodev-backend-builtin,id=kblcrypto -device virtio-crypto-pci,bus=kblcryptorp,cryptodev=kblcrypto
        fi
    fi

    # Every virtio PCI device is a modern one (virtio 1.0, which every kernel
    # here drives), never the legacy interface.  It reaches memory around the
    # IOMMU unless it negotiates VIRTIO_F_ACCESS_PLATFORM, which a kernel that
    # does not know the flag (before Linux 4.8) refuses, and so does a driver
    # that clears it, as the balloon's does: it hands the host guest-physical
    # pages.  qemu fails such a device when the flag is offered, so it is not.
    _viommu=0
    _vaccess=0
    _vrefuse=" "
    _vout=()
    if [[ -n "$_iommu" ]] && grep -qE '^#define VIRTIO_F_(ACCESS|IOMMU)_PLATFORM\b' \
        "$src/include/uapi/linux/virtio_config.h" 2>/dev/null; then
        _vaccess=1
        _vrefuse=" $(grep -lE '__virtio_clear_bit\([^,]+, *VIRTIO_F_(ACCESS|IOMMU)_PLATFORM\)' "$src"/drivers/virtio/*.c 2>/dev/null \
            | xargs -r sed -nE 's/.*\{ *VIRTIO_ID_([A-Z0-9_]+) *,.*/\1/p' | tr 'A-Z_' 'a-z-' | sort -u | tr '\n' ' ')"
    fi
    # With ioeventfd, qemu registers each queue again whenever the guest stops and
    # goes on, for example at a breakpoint.  That takes ten times as long as all
    # the rest of such a stop does under KVM.
    declare -A _vioeventfd=()
    for ((_i = 0; _i < ${#CMD[@]} - 1; _i++)); do
        _d="${CMD[_i + 1]}"
        [[ "${CMD[_i]}" == -device && "${_d%%,*}" == virtio-* && "${_d%%,*}" != *-device ]] || continue
        [[ ",$_d," == *,disable-legacy=* ]] || _d="$_d,disable-legacy=on"
        _n="${_d%%,*}"
        [[ -n "${_vioeventfd[$_n]:-}" ]] || _vioeventfd[$_n]="$("${CMD[0]}" -device "$_n,help" 2>/dev/null | grep -c '^ *ioeventfd=')"
        [[ "${_vioeventfd[$_n]}" == 0 || ",$_d," == *,ioeventfd=* ]] || _d="$_d,ioeventfd=off"
        _n="${_n#virtio-}"
        if [[ $_vaccess -eq 0 || ",$_d," == *,iommu_platform=* ]]; then
            :
        elif [[ "$_vrefuse" == *" ${_n%%-pci*} "* ]]; then
            _vout+=("${_d%%,*}")
        else
            _d="$_d,iommu_platform=on"
            _viommu=$((_viommu + 1))
        fi
        CMD[_i + 1]="$_d"
    done

    # Without DTB, qemu gets the device tree of this run.  An empty DTB means none.
    _dumpdtb() { # _dumpdtb OUT [DTB]
        local out="$1" i
        local -a c=()
        for ((i = 0; i < ${#CMD[@]}; i++)); do
            if [[ $# -gt 1 && "${CMD[i]}" == -dtb ]]; then
                i=$((i + 1))
                continue
            fi
            c+=("${CMD[i]}")
        done
        [[ -z "${2:-}" ]] || c+=(-dtb "$2")
        rm -f "$out" "$out.err"
        "${c[@]}" -machine "dumpdtb=${out//,/,,}" </dev/null >/dev/null 2>"$out.err" && [[ -s "$out" ]]
    }
    _publish_booted() (
        local source="$1" how="$2" lost="${3:-}" stage
        stage="$(mktemp -d -p "$_dtdir" .booted.XXXXXX)" || exit 1
        trap 'rm -rf -- "$stage"' EXIT
        cp -- "$source" "$stage/booted.dtb" || exit 1
        dtc -q -I dtb -O dts -o "$stage/booted.dts" "$stage/booted.dtb" || exit 1
        printf 'captured %s\nport %s\nhow %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$PORT" "$how" \
            >"$stage/booted.id" || exit 1
        flock -w 5 9 || exit 1
        mv -fT -- "$stage/booted.dtb" "$_dtdir/booted.dtb" \
            && mv -fT -- "$stage/booted.dts" "$_dtdir/booted.dts" \
            && mv -fT -- "$stage/booted.id" "$_dtdir/booted.id" || exit 1
        if [[ -n "$lost" ]]; then
            cp -- "$lost" "$stage/booted.lost" \
                && mv -fT -- "$stage/booted.lost" "$_dtdir/booted.lost"
        else
            rm -f -- "$_dtdir/booted.lost"
        fi
    ) 9>>"$_dtdir/.lock"
    if [[ -n "$PROBE" ]]; then
        if ! _dumpdtb "$PROBE/machine.dtb"; then
            cat "$PROBE/machine.dtb.err" 2>/dev/null
            exit 3
        fi
        [[ "$BOOT" == uboot ]] || exit 0
    elif [[ -n "$_dtb" ]]; then
        _dtl="$(kbl_tree_label "$tree")"
        _dtmp="$(mktemp -p "$_work")" || die "cannot write $_statedir"
        # The machine's own tree, which $_dtb is held against.  A board's is the one that
        # the run would hand on without $_dtb.
        _instead=()
        [[ "$BOOT" != direct ]] || _instead=("$_bdthand")
        _dumpdtb "$_dtmp" ${_instead[@]+"${_instead[@]}"} \
            || die "qemu does not start with this run's command line: $(cat "$_dtmp.err" 2>/dev/null)"
        if [[ "$BOOT" == uboot && -n "$BIOS" ]]; then
            kbl_tree_firmware "$tree"
            [[ "$(readlink -f "$BIOS")" == "$(readlink -f "$_fw_image")" ]] \
                || die "--bios boots another firmware than $_fw_image, which $_dtl's device tree stands on
       --no-dtb boots this firmware without the tree"
        fi
        [[ $_dtown -eq 1 ]] || _dt_want=""
        _dt_ensure_base || die "$_dtl has no device tree in a $_dtctx boot to hold $_dtb against: $(_dt_why_none)"
        _dt_unlock
        [[ "$(_dt id "$_dtmp")" == "$(_dt id "$_dt_dir/machine.dtb")" ]] \
            || die "this run's machine is not the one $_dtl's device tree was held against:
$(_dt diff "$_dt_dir/machine.dtb" "$_dtmp" | head -8 | sed 's/^/         /')
       an option of this run that changes the machine does not go with a device tree of the tree's own:
       state it in tree.conf or in the tree, or pass --no-dtb"
        _lost="$(_dt agrees "$_dt_dir/$_dt_base.dtb" "$_dtb" ${_dt_iommus:+"$_dt_iommus"} ${_loads[@]+"${_loads[@]}"})"
        case $? in
            0) ;;
            1) die "$_dtb does not agree with the machine $_dtl boots on, in $(wc -l <<<"$_lost") place(s):
$(head -12 <<<"$_lost" | sed 's/^/         /')
$(_dt_rule "$_lost")
       --no-dtb boots without the tree" ;;
            *) die "cannot hold $_dtb against $_dt_dir/$_dt_base.dtb" ;;
        esac
        if [[ -n "$_iommu" && -n "$_dt_iommus" ]] && ! _lost="$(_dt unstated "$_dtb")"; then
            die "$(_dt_unstated "$tree" "$_dtb" "$_lost")
       add it to $_dt_src (kbuildlab dt edit $_dtl), or pass --no-iommu"
        fi
        if [[ "$BOOT" == direct ]]; then
            _dumpdtb "$_dtmp" || die "qemu does not start with $_dtb: $(cat "$_dtmp.err" 2>/dev/null)"
            _lost="$(_dt carried "$_dtb" "$_dtmp")" || die "qemu does not hand $_dtb on to the kernel as it is:
$(head -12 <<<"$_lost" | sed 's/^/         /')
       a direct boot cannot carry that; boot through the firmware (--boot uboot), or pass --no-dtb"
            if [[ $_dtown -eq 1 ]]; then
                _publish_booted "$_dtmp" "as qemu hands it on" || die "cannot save the booted device tree in $_dtdir"
                say "dt           verified that qemu hands $_dtb to the kernel as it is"
            fi
        fi
        rm -f "$_dtmp" "$_dtmp.err"
        _dtmp=""
    elif [[ -n "$_iommu" && -n "$_dt_iommus" && "$arch" != x86_64 && "$BOOT" != uefi ]]; then
        _dtmp="$(mktemp -p "$_work")" || die "cannot write $_statedir"
        _dumpdtb "$_dtmp" || die "qemu does not start with this run's command line: $(cat "$_dtmp.err" 2>/dev/null)"
        _lost="$(_dt unstated "$_dtmp")" || die "$(_dt_unstated "$tree" "the machine's own tree" "$_lost")
       kbuildlab dt edit $(kbl_tree_label "$tree") makes a tree of its own that does (VISUAL=true takes it as made)
       and attaches it; --no-iommu boots without the IOMMU"
        rm -f "$_dtmp" "$_dtmp.err"
        _dtmp=""
    fi
    # The tree that QEMU makes for a board states no seed either.
    if [[ -n "$board" && "$arch" != x86_64 && -z "$_usedtb" && $KASLR -eq 1 && -z "$PROBE" ]]; then
        _dumpdtb "$_work/board.dtb" \
            || die "qemu does not start with this run's command line: $(cat "$_work/board.dtb.err" 2>/dev/null)"
        _seeded "$_work/board.dtb"
        CMD+=(-dtb "$_seeddtb")
    fi

    # Record this run so `attach` (and through it an editor's adapter) can match
    # the exact boot combination on this gdb port.  Written here, not earlier,
    # because the ssh port and the final command line are only settled once the NIC
    # and the boot mode have been resolved, and a state file that says "" for a port
    # that was in fact allocated is worse than one that does not exist.
    #
    # The file name and the KBL_ key format are a contract with the readers (attach,
    # drgn, resume, trees), each of which parses `KBL_[A-Z0-9_]+=` lines.  Keys are
    # therefore only ADDED here, never renamed, so a reader that knows the older set
    # keeps working against a file a newer launcher wrote.
    _await_guest() {
        local until=$((SECONDS + 10)) listeners
        while _same_process "$_qpid" "$_qstart"; do
            listeners="$(ss -ltnHp "sport = :$PORT")" || die "cannot check the GDB listener on :$PORT"
            [[ "$listeners" == *"pid=$_qpid,"* ]] && return 0
            [[ $SECONDS -lt $until ]] || die "QEMU pid $_qpid did not open the GDB listener on :$PORT"
            sleep 0.05
        done
        return 1
    }

    _write_state() {
        local qpid="$1" tmp
        _same_process "$qpid" "$_qstart" || return 1
        # The record is line-oriented, so a value containing a newline would end its
        # own line and every reader would take the first line as the whole value -- a
        # tree path silently truncated, after which the operator cannot attach to
        # their own guest by name or by path.  Refuse where it is written.
        kbl_state_safe "the tree path" "$tree"
        kbl_state_safe "the kernel command line" "$append"
        local -a rec=(
            "KBL_SCHEMA=2"
            "KBL_TREE=$tree" "KBL_ARCH=$arch"
            "KBL_BOOT=$BOOT" "KBL_KASLR=$KASLR" "KBL_GDB_PORT=$PORT"
            "KBL_GDB_BIND=$_gbind" "KBL_FROZEN=$((RUN == 0))"
            # A firmware chain passes the cmdline itself, so it never appears on
            # qemu's own command line; recording it is the only way anything else can
            # read back what this guest was actually booted with.
            "KBL_CMDLINE=$append"
            "KBL_MACHINE=$machine" "KBL_SMP=$SMP" "KBL_MEM=$MEM"
            "KBL_LAUNCHER_PID=$$" "KBL_LAUNCHER_START=$_launcher_start"
            "KBL_QEMU_PID=$qpid" "KBL_QEMU_START=$_qstart"
            "KBL_STARTED=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        )
        [[ -n "$_loadaddr" ]] && rec+=("KBL_LOADADDR=$_loadaddr")
        [[ -n "$_vmlinux_build_id" ]] && rec+=("KBL_VMLINUX_BUILD_ID=$_vmlinux_build_id")
        [[ $NET -eq 1 ]] && rec+=("KBL_SSH_PORT=$SSHPORT")
        [[ $QMP -eq 1 ]] && rec+=("KBL_QMP_PORT=$QMPPORT" "KBL_QMP_SOCK=$qmpsock")
        [[ $persist_ok -eq 1 ]] && rec+=("KBL_PERSIST=$persist_disk")
        rec+=("KBL_ROOT=$ROOT")
        [[ "$BOOT" == uboot ]] && rec+=("KBL_FIRMWARE=$ub")
        [[ -n "$_dtb" ]] && rec+=("KBL_DTB=$_dtb")
        [[ -n "$_dtb" && -n "$_fa" ]] && rec+=("KBL_DTB_ADDR=$_fa")
        [[ -n "$_sdboot" ]] && rec+=("KBL_SYSDISK=$_sdboot")
        [[ -n "$board" ]] && rec+=("KBL_BOARD=$board")
        [[ $_sharedram -eq 1 ]] && rec+=("KBL_RAM_FILE=$(find "/proc/$qpid/fd" -lname '/memfd:memory-backend-memfd*' -print -quit)")
        # Written whole and renamed into place.  Appending KBL_LOADADDR separately, as
        # this used to, left a window of several hundred milliseconds (mkimage, mcopy,
        # a 90 MB cp) in which `attach` could read a record that said BOOT=uboot with
        # no load address -- and then skip the hardware breakpoint and stop somewhere
        # the kernel never runs, with nothing on screen to say why.  rename(2) is
        # atomic, so a reader sees either the old record or the new one.
        tmp="$(mktemp -p "$_work")" || return 1
        printf '%s\n' "${rec[@]}" >"$tmp" && mv -fT -- "$tmp" "$_state"
    }

    say "guest        $(kbl_tree_label "$tree") ($arch) on :$PORT"
    [[ -n "$board" ]] && say "board        $board (-M $machine${_bdtb:+, -dtb $_bdtb})"
    [[ ${#_bwithout[@]} -eq 0 || -n "$_dtb" ]] || say "device tree  without ${_bwithout[*]} (DTB_WITHOUT in $_bconf)"
    for _d in "${_bdrop[@]+"${_bdrop[@]}"}"; do say "$_d"; done
    if [[ "$BOOT" == direct ]]; then
        say "boot         direct (-kernel; head.S _text immediately)"
        if [[ "$ROOT" == initramfs ]]; then
            [[ -n "$INITRD" ]] && say "initrd       $rootfs" \
                || say "initrd       none -- kernel panics at mount-root if continued (early-boot only)"
        fi
    else
        # The stages, as the boot modes above put them together.
        case "$BOOT:$arch" in
            uboot:riscv64) _chain="OpenSBI (qemu's -bios), then U-Boot" ;;
            uboot:*) _chain="U-Boot" ;;
            uefi:*) _chain="OVMF, then GRUB" ;;
        esac
        if [[ "$ROOT" == disk ]]; then
            say "boot         $BOOT: $_chain; kernel on the system disk's partition 1"
        else
            say "boot         $BOOT: $_chain; rootfs on boot disk"
        fi
    fi
    [[ "$ROOT" == disk ]] && say "root         disk $_sdboot (PARTUUID $_puuid)"
    if [[ "$BOOT" == uefi && -z "$_loadaddr" && $RUN -eq 0 ]]; then
        say "debug        UEFI_ENTRY is unset: use attach --raw or resume the guest"
    fi
    [[ -z "$_owned" ]] || say "memory       $MEM, the size the tree's own device tree states"
    [[ -z "$_ownedsmp" ]] || say "cpus         $SMP, the number the tree's own device tree states"
    if [[ -n "$_dtb" && "$BOOT" == uboot ]]; then
        say "dt           $_dtb, which the firmware loads to $_fa"
    elif [[ -n "$_dtb" ]]; then say "dt           $_dtb, which qemu hands to the kernel"; fi
    [[ -z "$board" && "$STORAGE" != virtio ]] && say "storage      $STORAGE (every disk this run attaches)"
    [[ -n "$mods" && -z "$_mfw" ]] && say "modules      $mods appended; loaded at boot for the devices present"
    [[ -n "$_mfw" ]] && say "modules      $mods on the boot partition (/modules.cpio.gz); the rootfs installs it"
    [[ $NET -eq 1 ]] && say "net          user/$_nicsay (guest 10.0.2.15); ssh -p $SSHPORT root@localhost (pw: root)" \
        || say "net          none (--no-net)"
    [[ ${#_lan[@]} -gt 0 ]] && say "lan          ${_lan[*]} on one private segment inside the guest"
    [[ $persist_ok -eq 1 ]] && say "persist      $persist_disk -> guest /persist (survives reboot)"
    _list() { # _list LABEL ITEM...
        local said
        printf -v said ', %s' "${@:2}"
        say "$(printf '%-12s ' "$1")${said:2}"
    }
    [[ ${#_emulated[@]} -eq 0 ]] || _list emulate "${_emulated[@]}"
    [[ ${#_bench[@]} -eq 0 ]] || _list "" "${_bench[@]}"
    [[ ${#_without[@]} -eq 0 ]] || _list without "${_without[@]}"
    [[ ${#_pcie[@]} -gt 0 ]] && say "pcie         ${_pcie[*]}, each behind a root port of its own"
    # Whether the kernel's own DMA API maps through the IOMMU, read from the kernel:
    # not without dma-iommu (CONFIG_IOMMU_DMA, which riscv lacks), not in identity
    # domains by default, and not where a device tree names the IOMMU to a driver
    # with no of_xlate to read it (v4.6's SMMUv3).  VFIO's domains translate anyway.
    _iwhy=""
    if [[ -z "$_iommu" ]]; then
        :
    elif ! grep -qx 'CONFIG_IOMMU_DMA=y' "$src/.config"; then
        _iwhy="no CONFIG_IOMMU_DMA"
    elif grep -qx 'CONFIG_IOMMU_DEFAULT_PASSTHROUGH=y' "$src/.config"; then
        _iwhy="CONFIG_IOMMU_DEFAULT_PASSTHROUGH"
    elif [[ " $append " =~ \ (iommu=pt|iommu\.passthrough=(1|y|Y|on|true))\  ]]; then
        _iwhy="${BASH_REMATCH[1]}"
    elif [[ "$arch" != x86_64 ]]; then
        _ifiles=()
        while IFS= read -r _mk; do
            _d="${_mk%/*}"
            for _o in $(sed -nE "s/^obj-\\\$\\($_isym\\)[[:space:]]*\\+?=//p" "$_mk"); do
                if [[ "$_d" != "$src/drivers/iommu" ]]; then
                    _ifiles+=("$_d")
                elif [[ "$_o" == */ ]]; then
                    _ifiles+=("$_d/${_o%/}")
                elif [[ -f "$_d/${_o%.o}.c" ]]; then
                    _ifiles+=("$_d/${_o%.o}.c")
                else
                    for _m in $(sed -nE "s/^${_o%.o}-(y|objs)[[:space:]]*[:+]?=//p" "$_mk"); do _ifiles+=("$_d/${_m%.o}.c"); done
                fi
            done
        done < <(grep -rlE --include=Makefile --include=Kbuild "^obj-\\\$\\($_isym\\)" "$src/drivers/iommu" 2>/dev/null)
        [[ ${#_ifiles[@]} -eq 0 ]] || grep -rqsE '\.of_xlate[[:space:]]*=' "${_ifiles[@]}" </dev/null \
            || _iwhy="its driver has no of_xlate"
    fi
    _vsay=""
    [[ $_viommu -gt 0 ]] && _vsay=", virtio's too ($_viommu device(s), iommu_platform=on)"
    [[ ${#_vout[@]} -gt 0 ]] && _vsay="$_vsay; not ${_vout[*]}, whose kernel driver refuses VIRTIO_F_ACCESS_PLATFORM"
    if [[ -n "$_iommu" && -z "$_iwhy" ]]; then
        say "iommu        $_iommu: device DMA goes through IOVA mappings$_vsay"
    elif [[ -n "$_iommu" ]]; then
        say "iommu        $_iommu: devices sit behind it$_vsay; the DMA API maps around it ($_iwhy), so only VFIO's domains translate"
    fi
    [[ $QMP -eq 1 ]] && say "qmp          :$QMPPORT and $qmpsock$([[ $_nofwcfg -eq 0 ]] && echo ' (drgn reads the guest here; it does not pause it)')" \
        || say "qmp          none (--no-qmp) -- drgn has no way in"
    _kby="$_KBL_KASLR_BY"
    [[ "$_kby" == "the default" ]] || _kby="asked by $_kby"
    if [[ $KASLR -eq 1 ]]; then
        say "kaslr        on (${_kby}${_kaslr_word:+, passing $_kaslr_word}; randomized: 'kearly kaslr auto' calibrates the slide)"
    else
        say "kaslr        off (${_kby}${_kaslr_word:+, passing $_kaslr_word}; deterministic)"
    fi
    # Copy-pasteable: the name is quoted (it may contain spaces) and the port is
    # named whenever it is not the tree's default -- which is exactly when a second
    # guest of this tree exists and the bare name would land in the chooser.
    _atree="$(printf '%q' "$(kbl_tree_label "$tree")")"
    [[ "$PORT" == "$(kbl_tree_get "$tree" GDB_PORT)" ]] \
        && _acmd="kbuildlab attach $_atree" \
        || _acmd="kbuildlab attach $_atree --port $PORT"
    [[ $RUN -eq 1 ]] || say "frozen       attach with: $_acmd"
    say "console      Ctrl-C goes to the guest; Ctrl-A X quits qemu, Ctrl-A C its monitor"
    [[ -n "$wsock" ]] && say "winsize      the guest console follows this terminal's rows and columns"
    # Printed frozen or not: drgn reads a booted kernel, so this is what to run once
    # the guest is up, not instead of the attach above.
    if [[ $QMP -eq 1 && $_nofwcfg -eq 0 ]]; then
        [[ "$QMPPORT" == "$(kbl_tree_get "$tree" QMP_PORT)" ]] \
            && _dcmd="kbuildlab drgn $_atree" \
            || _dcmd="kbuildlab drgn $_atree --qmp-port $QMPPORT"
        say "drgn         once booted: $_dcmd"
    fi
    # Run qemu as a child rather than exec'ing it.  Two things need that.  The
    # cleanup trap has to fire in EVERY boot mode -- `exec` replaces this shell and
    # runs no trap, which is why a direct boot used to leave its state file behind
    # for `attach` to read against a later guest on the same port.  And the state
    # file has to carry qemu's own pid, which only exists once it is forked.
    #
    # `<&0` is what keeps the serial console usable, and it is not decoration.  With
    # job control off -- which it is in every non-interactive shell, and this is one
    # -- POSIX assigns an asynchronous command's stdin to /dev/null unless stdin was
    # EXPLICITLY redirected.  Without it, qemu's -nographic serial chardev reads EOF
    # for ever: the guest prints and accepts nothing, and nobody can log in.
    # Measured: a plain `&` child has /proc/PID/fd/0 -> /dev/null, with `<&0` it is
    # the terminal; and with it in place, typing root/root at a `kbl run` guest logs
    # in and the guest answers.
    #
    # Job control being off also means the child stays in this shell's process
    # group -- measured inside a pty, same pgid, state S+ -- so the console's
    # raw-mode handling is what it was under `exec`.  With signal=off, Ctrl-C reaches
    # neither qemu nor this script; it is a byte on the guest's serial line.
    if [[ -n "$PROBE" ]]; then
        "${CMD[@]}" </dev/null >"$PROBE/console.log" 2>&1 &
        _qpid=$!
        _qstart="$(kbl_proc_starttime "$_qpid")"
        python3 -IB "${KBL_REPO}/lib/dtcap.py" --qmp "$qmpsock" --addr "$_fa" --limit "$_dtroom" \
            --out "$PROBE/firmware.dtb" --pid "$_qpid" --timeout "${KBL_DT_PROBE_TIMEOUT:-120}" || exit 4
        exit 0
    fi
    "${CMD[@]}" <&0 &
    _qpid=$!
    _qstart="$(kbl_proc_starttime "$_qpid")"
    if [[ $_dtown -eq 1 && "$BOOT" == uboot && $QMP -eq 1 ]]; then
        (
            python3 -IB "${KBL_REPO}/lib/dtcap.py" --qmp "$qmpsock" --addr "$_fa" --limit "$_dtroom" \
                --out "$_work/booted.dtb" --bootargs "$append" --pid "$_qpid" || exit 0
            _lost=""
            if ! python3 -IB "${KBL_REPO}/lib/fdt.py" carried "$_dtb" "$_work/booted.dtb" \
                >"$_work/booted.lost" 2>&1; then
                _lost="$_work/booted.lost"
                [[ -s "$_lost" ]] || printf 'The device tree comparison failed.\n' >"$_lost"
                if _same_process "$_qpid" "$_qstart"; then kill -TERM "$_qpid" 2>/dev/null; fi
            else
                rm -f -- "$_work/booted.lost"
            fi
            _publish_booted "$_work/booted.dtb" "read from guest memory at $_fa" "$_lost" \
                || warn "could not save the booted device tree from :$PORT to $_dtdir"
        ) </dev/null >/dev/null &
        _dpid=$!
    fi
    if [[ -n "$wsock" ]]; then
        python3 -IB "${KBL_REPO}/lib/winsize.py" "$wsock" "$_qpid" 3 3<&0 </dev/null >/dev/null 2>&1 &
        _wpid=$!
        _wstart="$(kbl_proc_starttime "$_wpid")"
    fi
    if _await_guest && ! _write_state "$_qpid"; then
        kbl_proc_starttime "$_qpid" >/dev/null && die "cannot record the guest in $_state"
    fi
    # 2>/dev/null drops bash's own job-termination line, which reports a guest dying as
    # `run-qemu.sh: line NNN: 60816 Segmentation fault (core dumped) "${CMD[@]}" 0<&0`:
    # this script's internal line number, this script's variable name, and not one word
    # about the guest.  The status still carries the signal, so the report below is the
    # launcher's own and says what actually happened.
    wait "$_qpid" 2>/dev/null
    _rc=$?
    _qpid=""
    if [[ $_dtown -eq 1 && "$BOOT" == uboot ]]; then
        [[ -n "$_dpid" ]] && wait "$_dpid" 2>/dev/null
        _dpid=""
        if [[ -s "$_work/booted.lost" ]]; then
            warn "the firmware did not hand $_dtb to the kernel as it is, so the guest was stopped:"
            head -12 "$_work/booted.lost" | sed 's/^/       /' >&2
            warn "       kbuildlab dt diff $(kbl_tree_label "$tree") custom booted shows every difference"
            [[ $_rc -ne 0 && $_rc -ne 143 ]] || _rc=1
        elif [[ -s "$_work/booted.dtb" ]]; then
            say "dt           the kernel on :$PORT was handed $_dtb as it is"
        elif [[ $QMP -eq 1 ]]; then
            warn "the guest on :$PORT ended before its booted device tree could be captured"
        else
            warn "the device tree the kernel was handed was not captured: --no-qmp leaves no way to read it"
        fi
    fi
    if [[ $_rc -gt 128 ]]; then
        _sig="$(kill -l "$((_rc - 128))" 2>/dev/null || echo "$((_rc - 128))")"
        case "$_sig" in
            # How a guest is ENDED, not how it dies: Ctrl-C in a foreground run reaches
            # qemu through the process group, and the cleanup above ends it with TERM
            # then KILL.  Reporting those as a crash would cry wolf on every exit.
            INT | TERM | HUP | QUIT) : ;;
            *)
                warn "guest on :$PORT died of SIG$_sig -- it did not shut down."
                [[ "$_sig" == SEGV ]] && warn \
                    "       A debugger can do this from the outside, and on this machine it is the
       likeliest cause: a debug read of an address that translates to a device
       region makes qemu dispatch into the device model, and arm_gic.c reads
       current_cpu->cpu_index there -- NULL on the gdbstub's thread -- whenever the
       guest has more than one core (--smp $SMP here).  gdbtools' safemem guard keeps
       a debugger off those addresses; \`kearly safemem status\` says whether it was
       armed.  The terminal has been restored; the guest and its run state are gone."
                ;;
        esac
    fi
    exit $_rc
}
