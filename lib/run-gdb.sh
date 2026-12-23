#!/usr/bin/env bash
# Attach a debugger to a running guest, handing the debugger everything it
# needs to know about this tree.
#
# What this does NOT do is decide anything on the debugger's behalf.  It states
# what the tree says and stops if the tree does not say it.
set -uo pipefail
_self="$(readlink -f "${BASH_SOURCE[0]}")"
KBL_REPO="$(cd -P "$(dirname "$_self")/.." && pwd)"
# shellcheck source=/dev/null
source "${KBL_REPO}/lib/common.sh"

PORT=""
PORT_SET=0
BOOTBREAK=1
STOP=""
STOP_AT=""
LIST=0
FIRST=0
JSON=0
FW_RELOCATED=0
KERNEL_SCRIPTS=0
FULL_SYMBOLS=0
declare -a REST=() PASS=()
_usage() {
    cat <<USAGE
kbuildlab attach [TREE] [options] [-- GDB ARGS]
  attach gdb to a running guest, stopped at head.S _text by default

  --no-bootbreak|--raw   attach without running to _text (already-booted guest)
  --stop WHERE           text (default) | firmware | relocated | start_kernel
  --kernel-scripts      load GDB's kernel Python scripts during RISC-V early attach
  --full-symbols         read a riscv64 vmlinux itself, with its macros and assembler
                         labels: over 6 GB of memory (default: a copy without them)
  --port|-p N            attach by gdb port; the tree is recovered from the
                         guest's own run state, so TREE may be omitted
  --list|-l              list live guests and exit; never prompts
  --first                with several matches, take the lowest port instead of
                         asking (for scripts)
  --json                 print the session as JSON instead of starting gdb (with
                         --list: the live guests) -- what the nvim adapter reads
  -- GDB ARGS            pass the rest straight to gdb (to lldb for a clang tree)

  A tree built with clang attaches with LLDB: pwndbg-lldb when it is installed,
  else lldb (\$KBL_LLDB names another).  The run to _text, --stop relocated and
  --json are gdb's and gdbtools', so there they are skipped or refused.

  TREE is a tree's ID (or a unique prefix of 4+ hex digits), or a path inside its
  source; omitted, the current tree.
  TREE and --port may be given together and must then agree.

  With one live guest this behaves exactly as it always has.  With several of the
  same tree -- which is normal, since 'run' advances to a free port rather than
  refusing -- it asks which.  The tree's GDB_PORT is 'run's default and not
  'attach's: once a second guest exists that number no longer identifies one.
USAGE
}
while [[ $# -gt 0 ]]; do
    case "$1" in
        -h | --help)
            _usage
            exit 0
            ;;
        --port | -p)
            PORT="${2:?--port needs a number}"
            PORT_SET=1
            shift 2
            ;;
        --list | -l)
            LIST=1
            shift
            ;;
        --first)
            FIRST=1
            shift
            ;;
        --json)
            JSON=1
            shift
            ;;
        --no-bootbreak | --raw)
            BOOTBREAK=0
            shift
            ;; # attach raw (no run-to-_text)
        --bootbreak)
            BOOTBREAK=1
            shift
            ;;
        --kernel-scripts)
            KERNEL_SCRIPTS=1
            shift
            ;;
        --full-symbols)
            FULL_SYMBOLS=1
            shift
            ;;
        --stop)
            STOP="${2:?--stop needs text|firmware|start_kernel}"
            shift 2
            ;;
        --)
            shift
            PASS=("$@")
            break
            ;;
        -*) die "attach: unknown option '$1' (pass gdb arguments after --)" ;;
        *)
            REST+=("$1")
            shift
            ;;
    esac
done
# Stop point: text (default, head.S _text) | firmware (raw, land at firmware
# _start) | start_kernel (past _text, run on to start_kernel).
case "$STOP" in
    "" | text | _text) : ;;
    firmware | _start | raw | fw) BOOTBREAK=0 ;;
    relocated)
        BOOTBREAK=0
        FW_RELOCATED=1
        ;;
    start_kernel | start-kernel) STOP_AT="start_kernel" ;;
    *) die "attach --stop: unknown '$STOP' (text|firmware|relocated|start_kernel)" ;;
esac

# --------------------------------------------------------------- which guest
# A tree name no longer names ONE guest.  `run` advances to a free port rather
# than refusing, so a second guest of the same tree is normal and its port is a
# number that appears nowhere in tree.conf.  Attach therefore discovers instead
# of assuming, and asks when the answer is genuinely ambiguous.  The discovery
# itself is kbl_pick_guest in common.sh: `drgn` asks the same question in the
# same terms, and two copies of it would drift.

# A tree given on the command line filters; a row that recorded no tree is not
# claimed by any name, because guessing which tree an unlabelled guest belongs to
# is how a session comes up with the wrong symbols and no sign of it.
_want_tree=""
if [[ -n "${REST[0]:-}" ]]; then
    _want_tree="$(kbl_tree "${REST[0]}")" || exit 1
elif [[ $PORT_SET -eq 0 ]]; then
    # No tree named and no port: the current directory decides, exactly as before.
    _want_tree="$(kbl_tree "" 2>/dev/null)" || _want_tree=""
fi

# --json writes JSON and nothing else to stdout; everything else goes to stderr.
[[ $JSON -eq 1 ]] && exec 3>&1 1>&2
if [[ $JSON -eq 1 && $LIST -eq 1 ]]; then
    while IFS= read -r _row; do
        [[ -n "$_row" ]] || continue
        kbl_row_fields "$_row"
        _bnd="$(kbl_qemu_gdb_bind "$_r_pid")"
        printf '%s\x1f%s\x1f%s\n' "$_row" "$_bnd" "$(kbl_gdb_attached "$_r_port" "$_r_pid" "$_bnd")"
    done < <(kbl_instances) | python3 -c '
import json, os, sys
keys = ("port", "pid", "start", "frozen", "qbin", "state", "tree", "label", "boot", "kaslr", "ssh",
        "bind", "dbg")
rows = []
for line in sys.stdin:
    f = dict(zip(keys, line.rstrip("\n").split("\x1f")))
    for k in ("port", "pid", "ssh"):
        f[k] = int(f[k]) if f.get(k, "").isdigit() else None
    f["frozen"] = f.get("frozen") == "1"
    f["id"] = os.path.basename(f["tree"]) if f.get("tree") else ""
    f["kaslr"] = {"1": True, "0": False}.get(f.get("kaslr"))
    host = f.get("bind") or ""
    f["target"] = "%s:%s" % ("localhost" if host in ("", "0.0.0.0", "::", "[::]") else host, f["port"])
    rows.append({k: (v if v != "" else None) for k, v in f.items()})
json.dump(rows, sys.stdout, indent=1)
print()' >&3 || die "attach --list --json: the guests could not be written as JSON"
    exit 0
fi

# 2 means --list printed its table and there is nothing to attach to.  Not a
# command substitution: kbl_pick_guest prompts on this terminal and dies on this
# script, and a subshell would take both away.
kbl_pick_guest attach "$_want_tree" "$PORT" "$PORT_SET" "$FIRST" "$LIST"
_rc=$?
[[ $_rc -eq 2 ]] && exit 0
[[ $_rc -eq 0 ]] || exit $_rc

kbl_row_fields "$KBL_GUEST_ROW"
PORT="$_r_port"
if [[ -n "$_r_tree" ]]; then
    if [[ -n "$_want_tree" && "$(readlink -f "$_r_tree")" != "$(readlink -f "$_want_tree")" ]]; then
        die "attach: --port $PORT is running $(basename "$_r_tree"), not $(basename "$_want_tree")
       (recorded in $_r_sf when that port was started)"
    fi
    tree="$_r_tree"
elif [[ -n "$_want_tree" ]]; then
    tree="$_want_tree"
else
    die "attach: :$PORT has a live $_r_qbin (pid $_r_pid) but nothing recorded which
       tree it is.  Name it:  kbuildlab attach <tree> --port $PORT"
fi

# The stub serves one client; a second waits in the accept queue rather than
# being refused.  Say so instead of appearing to hang.
_dbg="$(kbl_gdb_attached "$PORT" "$_r_pid" "$(kbl_qemu_gdb_bind "$_r_pid")")"
case "$_dbg" in
    attached*) warn "attach: :$PORT already has a debugger attached, and the gdbstub serves
       exactly one client.  This gdb will NOT queue usefully: the kernel completes
       the handshake, qemu never accepts the socket, and the packets this gdb sends
       sit unread until its timeout -- after which, if the first client leaves, the
       late replies arrive one packet out of step and the session fails with a
       protocol error rather than attaching.  Detach the other client first, or
       start a second guest:  kbuildlab run $(kbl_tree_label "$tree")" ;;
esac

arch="$(kbl_tree_arch "$tree")" || exit 1
src="$(kbl_tree_src "$tree")" || exit 1
vmlinux="$src/vmlinux"
[[ -f "$vmlinux" ]] || die "no vmlinux at $vmlinux
       build it first: kbuildlab build $(kbl_tree_label "$tree")"
if [[ -r "${_r_sf:-}" ]]; then
    _built_id="$(kbl_state_get "$_r_sf" KBL_VMLINUX_BUILD_ID)"
    if [[ -n "$_built_id" ]]; then
        _symbols_id="$(kbl_elf_build_id "$vmlinux")" || _symbols_id=""
        if [[ -n "$_symbols_id" && "$_built_id" != "$_symbols_id" ]]; then
            die "attach: $vmlinux has build ID $_symbols_id, but this guest started with $_built_id
       restart the guest or restore its matching vmlinux before setting breakpoints"
        fi
    fi
fi

# A kernel built with clang attaches with LLDB, pwndbg's LLDB mode when it is
# installed, until lldbtools brings gdbtools to LLDB.  The .config says which
# compiler built this vmlinux, whatever tree.conf says now.  Everything after
# this block is gdb's: gdbtools' settings, the run to _text, the firmware stages
# and the --json session the editor starts gdb from.
if grep -qx 'CONFIG_CC_IS_CLANG=y' "$src/.config" 2>/dev/null; then
    _label="$(kbl_tree_label "$tree")"
    [[ $KERNEL_SCRIPTS -eq 0 ]] || die "attach --kernel-scripts requires GDB; $_label attaches with LLDB"
    [[ $JSON -eq 0 ]] || die "attach --json describes a gdb session, and $_label is built with clang,
       which attaches with LLDB; the editor's adapter has no LLDB session yet"
    [[ $FW_RELOCATED -eq 0 ]] \
        || die "attach --stop relocated runs gdb's firmware script; $_label is built with clang and attaches with LLDB"
    if [[ -n "${_r_sf:-}" && -r "$_r_sf" ]]; then
        _b="$(sed -n 's/^KBL_BOARD=//p' "$_r_sf" | head -1)"
        [[ -n "$_b" && -r "$KBL_REPO/boards/$_b.conf" && -n "$(kbl_conf_get "$KBL_REPO/boards/$_b.conf" GDB_INFERIOR)" ]] \
            && die "attach: on $_b the kernel runs on a second CPU cluster, which only gdb's extended-remote session
       reaches; $_label is built with clang and attaches with LLDB"
    fi
    # The address the stub was bound to, by the same rule as gdb's below.
    _host=""
    [[ -n "${_r_sf:-}" && -r "$_r_sf" ]] && _host="$(sed -n 's/^KBL_GDB_BIND=//p' "$_r_sf" | head -1)"
    if [[ -z "$_host" && -n "${_r_pid:-}" ]]; then
        _gdev="$(kbl_qemu_arg "$_r_pid" -gdb 2>/dev/null)"
        [[ "$_gdev" == tcp:* ]] && {
            _host="${_gdev#tcp:}"
            _host="${_host%:*}"
        }
    fi
    case "$_host" in "" | "0.0.0.0" | "::" | "[::]") _host="localhost" ;; esac
    # A hardware breakpoint, as the guest is frozen before the MMU maps STOP_AT,
    # and a software one is a write to that address.
    declare -a _then=()
    [[ -n "$STOP_AT" ]] && _then=("breakpoint set --hardware --name $STOP_AT" "process continue")
    [[ $BOOTBREAK -eq 1 && -z "$STOP_AT" ]] \
        && say "bootbreak    off: stopping at head.S _text takes gdbtools' kearly, which has no LLDB side yet"
    _lldb="${KBL_LLDB:-}"
    if [[ -z "$_lldb" ]]; then
        _lldb=lldb
        [[ ${#PASS[@]} -eq 0 ]] && command -v pwndbg-lldb >/dev/null 2>&1 && _lldb=pwndbg-lldb
    fi
    command -v "$_lldb" >/dev/null 2>&1 \
        || die "attach: '$_lldb' is not installed; $_label is built with clang and attaches with LLDB (\$KBL_LLDB names the one to run)"
    if [[ "$(basename "$_lldb")" == pwndbg-lldb ]]; then
        [[ ${#PASS[@]} -eq 0 ]] || die "attach: pwndbg-lldb takes no LLDB arguments; KBL_LLDB=lldb runs lldb with them"
        # pwndbg-lldb takes a target and nothing to run after it, so its launch() is
        # run with the commands, by the Python its own script names.
        read -r -a _py <<<"$(sed -n '1s/^#![[:space:]]*//p' "$(command -v "$_lldb")")"
        _q="${vmlinux//\\/\\\\}"
        if [[ ${#_py[@]} -gt 0 ]] && "${_py[@]}" -c 'from pwndbginit.pwndbg_lldb import launch, prepend_venv_bin_to_path
from pwndbg.dbg_mod.lldb.repl import UserCancelledError' 2>/dev/null; then
            say "attaching    pwndbg-lldb -> $_host:$PORT ($_label is built with clang)"
            exec "${_py[@]}" "$KBL_REPO/lib/pwndbg-lldb-attach.py" "target create \"${_q//\"/\\\"}\"" \
                "gdb-remote $_host:$PORT" "${_then[@]+"${_then[@]}"}"
        fi
        warn "attach: this pwndbg-lldb cannot be started with commands; attaching with lldb"
        _lldb=lldb
        command -v lldb >/dev/null 2>&1 || die "attach: lldb is not installed either"
    fi
    declare -a _args=("$vmlinux" -o "gdb-remote $_host:$PORT")
    for _c in "${_then[@]+"${_then[@]}"}"; do _args+=(-o "$_c"); done
    say "attaching    $_lldb -> $_host:$PORT ($_label is built with clang)"
    exec "$_lldb" "${_args[@]}" "${PASS[@]+"${PASS[@]}"}"
fi

# The gdb to run: stated ($KBL_GDB, or GDB= in tree.conf), else the first of
# the distribution spellings that has a working Python.
gdb="${KBL_GDB:-$(kbl_tree_get "$tree" GDB)}"
if [[ -n "$gdb" ]]; then
    command -v "$gdb" >/dev/null 2>&1 || die "the stated gdb '$gdb' is not found (\$KBL_GDB or GDB= in $tree/tree.conf)"
    kbl_gdb_python "$gdb" || die "the stated gdb '$gdb' has no working Python"
else
    gdb="$(kbl_gdb "$arch")" || exit 1
fi

# A riscv64 vmlinux takes gdb over 6 GB, so gdb gets a copy without the two parts
# that cost it (lib/gdb-symbols.py).  The kernel's gdb scripts are found from the
# directory of the file gdb loads, so links beside the copy lead to them.
if [[ "$arch" == riscv64 && $FULL_SYMBOLS -eq 0 ]]; then
    _symdir="$(kbl_tree_data "$tree")/gdb"
    say "symbols      $_symdir/vmlinux, without macros and assembler labels (--full-symbols keeps them)"
    _why="$(python3 "$KBL_REPO/lib/gdb-symbols.py" "$vmlinux" "$_symdir/vmlinux" 2>&1)" \
        || die "attach: the copy of vmlinux for gdb could not be written: $_why
       --full-symbols reads vmlinux itself, which takes over 6 GB of memory"
    ln -sfn "$src/scripts" "$_symdir/scripts" && ln -sfn "$src/vmlinux-gdb.py" "$_symdir/vmlinux-gdb.py" \
        || die "attach: the links to the kernel's gdb scripts could not be made in $_symdir"
    vmlinux="$_symdir/vmlinux"
fi

# gdbtools, if it is installed, is what makes symbols work before the MMU is on.
# Absent is a normal answer; a location that is stated and wrong is not.
tool=""
_root_file="${XDG_CONFIG_HOME:-$HOME/.config}/gdbtools/root"
if [[ -n "${GDBTOOLS_PATH:-}" ]]; then
    [[ -f "$GDBTOOLS_PATH" ]] || die "GDBTOOLS_PATH=$GDBTOOLS_PATH is not a file"
    tool="$GDBTOOLS_PATH"
elif [[ -r "$_root_file" ]]; then
    _r="$(<"$_root_file")"
    [[ -f "$_r/gdbtools.py" ]] || die "$_root_file names $_r, which has no gdbtools.py
       (re-run gdbtools' setup.sh, or remove the file)"
    tool="$_r/gdbtools.py"
fi

# The machine description this tree states, read by kbl_tree_get's grammar and
# handed over as-is; a value already in the environment wins, even an empty one
# (which gdbtools reads as unset).  GDBTOOLS_ENTRY_PA
# describes the tree's DEFAULT boot mode and this port may run another, so it is
# held back and applied below only if no run state says better.  GDBTOOLS_AUTO
# arms the session, which is what this launcher is for, unless stated otherwise.
_op_entry="${GDBTOOLS_ENTRY_PA:-}" # an operator pin; it outranks everything below
_tree_entry=""                     # what tree.conf states, applied only as a fallback
while IFS= read -r k; do
    v="$(kbl_tree_get "$tree" "$k")"
    [[ "$k" == GDBTOOLS_ENTRY_PA ]] && {
        _tree_entry="$v"
        continue
    }
    [[ -n "${!k+x}" ]] || export "$k=$v"
done < <(kbl_tree_keys "$tree" | grep -E '^GDBTOOLS_[A-Z0-9_]*$')
[[ -n "${GDBTOOLS_AUTO:-}" ]] || export GDBTOOLS_AUTO=1

# What an attached session does beyond arming it.  gdbtools does none of this
# unless told, so the session that `attach` has always opened is stated here:
# the memory guard, pwndbg's guards, the three context panels, the quiet page
# scan, the arm64 disassembly guard, shadow symbols, and plain breakpoints
# given their physical twins.  The environment and tree.conf win,
# and an empty value there (GDBTOOLS_PANELS=) turns that behaviour off.
for _kv in SAFEMEM=auto PWNDBG_GUARDS=1 "PANELS=kgdb flow msysreg" EXPLORE_PAGES=off \
    SAFERENDER=auto SHADOW=1 ADOPT=1; do
    _k="GDBTOOLS_${_kv%%=*}"
    [[ -n "${!_k+x}" ]] || export "$_k=${_kv#*=}"
done

# Match the exact boot combination `run` recorded for this gdb port (mode + load
# address). In a firmware chain the bootloader lands the kernel entry at a known
# address; point gdbtools' bootbreak HW breakpoint there. Parsed, never sourced.
# The state file kbl_instances ACCEPTED for this row, and nothing else.  The `:-`
# default used to point at the same path kbl_instances had just blanked after
# finding its recorded pid/starttime did not match the process on that port -- so
# `--list` called the file stale while `attach` calibrated to it, which is how a
# session ends up loading u-boot symbols into a guest that never ran u-boot.
# Blank means there is no usable state, exactly as for a guest started elsewhere.
_st="${_r_sf:-}"
FWSYM=""  # firmware ELF symbols (u-boot) for the pre-kernel stages
_bmode="" # boot mode this port is actually running; empty when nothing recorded it
_kaslr="" # whether it was booted with KASLR on; only the run state knows
if [[ -r "$_st" ]]; then
    _bmode="$(sed -n 's/^KBL_BOOT=//p' "$_st" | head -1)"
    _bla="$(sed -n 's/^KBL_LOADADDR=//p' "$_st" | head -1)"
    _kaslr="$(sed -n 's/^KBL_KASLR=//p' "$_st" | head -1)"
    if [[ "$_bmode" == uefi && $BOOTBREAK -eq 1 && -z "$_bla${GDBTOOLS_ENTRY_PA:-}" ]]; then
        die "attach: this UEFI guest recorded no UEFI_ENTRY for an early kernel stop
       use --raw to attach at the current instruction, or set UEFI_ENTRY to the
       measured physical kernel image base and restart the guest"
    fi
    if [[ ("$_bmode" == uboot || "$_bmode" == uefi) && -n "$_bla" ]]; then
        # `_bla` is the image base -- where the firmware lands _text.  gdbtools shifts
        # it to the ELF entry (startup_64) itself when the two differ (newer x86), so
        # hand over the image base as-is and let the symbol offset be applied there,
        # where the vmlinux is loaded.  x86 KASLR takes it away again below.
        [[ -n "${GDBTOOLS_ENTRY_PA:-}" ]] || export GDBTOOLS_ENTRY_PA="$_bla"
        say "combo        $_bmode: kernel image base $_bla (firmware bootbreak via hw-bp)"
        [[ -n "${GDBTOOLS_BREAK_KIND:-}" ]] || export GDBTOOLS_BREAK_KIND=hw
        # The u-boot ELF (u-boot.bin -> u-boot) symbolizes the firmware stages
        # (reset _start, pre-relocation). Kernel symbols come from vmlinux; their
        # address ranges do not overlap, so both resolve.
        if [[ "$_bmode" == uboot ]]; then
            _ub="$(sed -n 's/^KBL_FIRMWARE=//p' "$_st" | head -1)"
            _fwof="$( (
                kbl_tree_firmware "$tree"
                printf '%s\n%s\n' "$_fw_image" "$_fw_symbols"
            ) 2>/dev/null)" || _fwof=""
            if [[ -n "$_ub" && "$_ub" == "$(head -1 <<<"$_fwof")" ]]; then
                FWSYM="$(tail -n +2 <<<"$_fwof")"
                if [[ -z "$FWSYM" || ! -f "$FWSYM" ]]; then
                    FWSYM=""
                    say "firmware     no symbols: its settings name no SYMBOLS file that exists"
                elif [[ "$_ub" -nt "$_st" ]]; then
                    FWSYM=""
                    say "firmware     no symbols: $_ub was built again after this guest started"
                fi
            else
                say "firmware     no symbols: this guest boots ${_ub:-a firmware its run did not record}, not the tree's"
            fi
            # u-boot linked over the kernel's own entry (riscv64: RAM base +
            # text_offset, where booti moves the kernel) leaves its symbols bound to
            # the kernel-stage breakpoints the run-to-_text sets, and gdb 18.1 aborts
            # in breakpoint_free_objfile when that file is dropped.  On that run they
            # would only ever describe kernel memory, so they are not loaded at all.
            if [[ -n "$FWSYM" && $BOOTBREAK -eq 1 ]] && command -v readelf >/dev/null 2>&1; then
                while read -r _t _off _va _pa _fsz _msz _rest; do
                    [[ "$_t" == LOAD ]] || continue
                    ((_bla >= _va && _bla < _va + _msz)) && {
                        FWSYM=""
                        break
                    }
                done < <(readelf -lW "$FWSYM" 2>/dev/null)
            fi
        fi
    fi
fi

_kaslr_apply=auto
_crossing=1
if [[ "$arch" == riscv64 && "$_kaslr" == 0 ]]; then
    _kaslr_apply=off
    _crossing=0
fi
[[ -n "${GDBTOOLS_KASLR_APPLY+x}" ]] || export GDBTOOLS_KASLR_APPLY="$_kaslr_apply"
[[ -n "${GDBTOOLS_CROSSING+x}" ]] || export GDBTOOLS_CROSSING="$_crossing"

# A board whose kernel runs on a second CPU cluster (sifive_u: the E51, then the
# U54s) shows each cluster to gdb as an inferior of its own, and only an
# extended-remote session that attaches that one can stop the kernel.  pwndbg,
# which the init file loads, aborts gdb 18.1 on the switch to an inferior that has
# no thread yet, so that session skips the init file and keeps gdbtools.
_board=""
_binf=""
if [[ -r "$_st" ]]; then
    _board="$(sed -n 's/^KBL_BOARD=//p' "$_st" | head -1)"
    [[ -n "$_board" && -r "$KBL_REPO/boards/$_board.conf" ]] \
        && _binf="$(kbl_conf_get "$KBL_REPO/boards/$_board.conf" GDB_INFERIOR)"
    [[ -z "$_binf" || "$_binf" =~ ^[1-9][0-9]*$ ]] \
        || die "GDB_INFERIOR in $KBL_REPO/boards/$_board.conf is '$_binf'; it is the gdb inferior that runs the kernel, from 1"
fi

# Nothing recorded for this port, or a direct boot: the tree's own address is the
# only evidence left.  It describes the tree's DEFAULT mode, so it holds only while
# that is what is running.
if [[ -z "${GDBTOOLS_ENTRY_PA:-}" && -n "$_tree_entry" ]]; then
    _sboot="$(kbl_tree_boot "$tree")"
    [[ "${_bmode:-$_sboot}" == "$_sboot" ]] && export GDBTOOLS_ENTRY_PA="$_tree_entry"
fi

# With no run state -- a guest something else started -- score KASLR from what is
# left, in a fixed order: the guest's own command line first, the build's .config
# next, and anything still undecided counts as ON.  An editor gets this verdict
# through --json, so the terminal and the editor cannot disagree about one guest.
# The asymmetry is deliberate: a wrong "off" silently skips the base recovery and
# the session breaks at an address the kernel never uses, while a wrong "on" only
# runs a recovery that was not needed.
#
# The qemu pid is the one discovery already established for this row, not a fresh
# search.  A command-line pattern broad enough to catch qemu also catches any
# shell holding that pattern as an argument -- including this script's own -- and
# `head -1` then picks whichever has the lower pid.  Discovery found this process
# by argv[0], which a shell cannot fake, so re-finding it here can only be worse.
if [[ -z "$_kaslr" ]]; then
    # Only the -append VALUE decides, and it is read from /proc so argument
    # boundaries survive: matching the whole command line would
    # let a path like /srv/vm/nokaslr-disk.img answer a question it has nothing to
    # do with.  A firmware chain has no -append at all, which is why the run state
    # records the command line and is consulted first, above.
    _qpid="${_r_pid:-}"
    _app=""
    if [[ -n "$_qpid" && -r "/proc/$_qpid/cmdline" ]]; then
        mapfile -d '' -t _argv <"/proc/$_qpid/cmdline" 2>/dev/null || _argv=()
        for ((_i = 0; _i < ${#_argv[@]}; _i++)); do
            [[ "${_argv[_i]}" == "-append" ]] && {
                _app="${_argv[_i + 1]:-}"
                break
            }
        done
    fi
    if [[ " $_app " == *" nokaslr "* ]]; then
        _kaslr=0
    elif [[ " $_app " == *" kaslr "* ]]; then
        _kaslr=1
    elif grep -qx '# CONFIG_RANDOMIZE_BASE is not set' "$src/.config" 2>/dev/null; then
        _kaslr=0
    else
        _kaslr=1
    fi
fi

# x86 randomizes the PHYSICAL base (arm64 and riscv randomize only the virtual one),
# so every address derived above describes a boot that is not this one -- and stating
# one SUPPRESSES the recovery, which gdbtools runs only while ENTRY_PA is unset.  Take
# it back, whichever source produced it.  An operator pin is left alone: that is the
# documented way to override the recovery.
if [[ "$arch" == "x86_64" && "$_kaslr" == 1 && -z "$_op_entry" && -n "${GDBTOOLS_ENTRY_PA:-}" ]]; then
    say "combo        KASLR on: base measured per run (the stated $GDBTOOLS_ENTRY_PA is a no-KASLR boot)"
    unset GDBTOOLS_ENTRY_PA
fi

# How this guest was booted: its run state, else the tree's default
# (kbl_tree_boot).  gdbtools derives from it the hw entry break a firmware chain
# needs and, on x86, the boot protocol's decompressor address for a direct boot,
# when nothing states them; both are also stated here, so a gdbtools older than
# GDBTOOLS_BOOT gets them too.
_eboot="${_bmode:-$(kbl_tree_boot "$tree")}"
[[ -n "${GDBTOOLS_BOOT:-}" ]] || export GDBTOOLS_BOOT="$_eboot"

# x86 KASLR recovery reads the decompressor's vmlinux; hand its path over so
# `kearly kaslr` works.
if [[ "$arch" == "x86_64" ]]; then
    # The recovery is opt-in, and only this launcher knows how the guest was booted:
    # a firmware chain passes the kernel command line itself, so it is not on QEMU's
    # own command line to be read back.  Stated for every x86 attach -- whether the
    # decompressor's vmlinux happens to be on disk is a separate fact, carried
    # separately below.
    if [[ "${_kaslr:-}" == 1 ]]; then
        [[ -z "${GDBTOOLS_X86_KASLR:-}" ]] && export GDBTOOLS_X86_KASLR=1
    fi
    _decomp="$src/arch/x86/boot/compressed/vmlinux"
    if [[ -f "$_decomp" ]]; then
        [[ -z "${GDBTOOLS_X86_DECOMP_VMLINUX:-}" ]] && export GDBTOOLS_X86_DECOMP_VMLINUX="$_decomp"
        # The switch between gdbtools' two x86 recoveries: only a direct boot has
        # a decompressor at the address the boot protocol fixes, while a firmware
        # chain enters the EFI stub and never runs those stages.
        if [[ "$_eboot" == direct ]]; then
            [[ -z "${GDBTOOLS_X86_DECOMP_PA:-}" ]] && export GDBTOOLS_X86_DECOMP_PA=0x100000
        fi
    fi
fi

# gdb's own working directory is the kernel source tree.  The kernel's
# scripts/gdb commands expect it: lx-symbols reloads the image with a bare
# `symbol-file vmlinux`, and lx-dmesg / lx-lsmod resolve module .ko paths the same
# relative way, so from anywhere else they fail with "vmlinux: No such file or
# directory" -- which is what happens today.  Documentation/dev-tools/gdb-kernel-
# debugging.rst says to run gdb from the build directory for exactly this reason.
# Every path this launcher passes is already absolute, so nothing else moves.
# -iex, so both are in force before ANY command runs -- including the kernel's
# own scripts/gdb, which resolve `vmlinux` and module paths relative to gdb's
# working directory.  The log file is pinned to the directory the command was
# typed in, since the chdir would otherwise put gdb.txt inside the kernel tree.
# The kernel's own scripts/gdb (lx-*) load from <src>/vmlinux-gdb.py only from a
# directory gdb trusts; this source is trusted for this session, and nothing is
# added to any init file.
declare -a IEX=("set pagination off" "add-auto-load-safe-path $src" "cd $src"
    "set logging file $PWD/gdb.txt")
if "$gdb" -nx -batch -ex 'show index-cache enabled' >/dev/null 2>&1; then
    IEX+=("set index-cache enabled on")
fi
if [[ $KERNEL_SCRIPTS -eq 1 ]]; then
    IEX+=("set auto-load python-scripts on")
elif [[ "$arch" == riscv64 && $BOOTBREAK -eq 1 && -f "$src/vmlinux-gdb.py" ]]; then
    IEX+=("set auto-load python-scripts off")
    say "kernel scripts deferred for RISC-V early attach (use --kernel-scripts to autoload)"
fi
declare -a ARGS=(-q)
if [[ -n "$_binf" ]]; then
    ARGS+=(-nx)
    say "init file    skipped: on $_board the kernel runs in gdb inferior $_binf, and pwndbg aborts gdb on the switch to it"
fi
for _x in "${IEX[@]}"; do ARGS+=(-iex "$_x"); done
[[ -n "$tool" ]] && ARGS+=(-ex "source $tool")
# Connect to the address the stub was BOUND to, not to an assumed loopback.  The
# launcher records it (KBL_GDB_BIND) and qemu's own `-gdb tcp:HOST:PORT` carries
# it; without this a tree that set GDB_BIND to be reachable from another machine
# is reported as listening by everything here and connectable by nothing.  A
# wildcard bind means every interface, and loopback is then the way in.
_gbind=""
[[ -n "$_st" && -r "$_st" ]] && _gbind="$(sed -n 's/^KBL_GDB_BIND=//p' "$_st" | head -1)"
if [[ -z "$_gbind" && -n "${_r_pid:-}" ]]; then
    _gdev="$(kbl_qemu_arg "$_r_pid" -gdb 2>/dev/null)"
    [[ "$_gdev" == tcp:* ]] && {
        _gbind="${_gdev#tcp:}"
        _gbind="${_gbind%:*}"
    }
fi
case "$_gbind" in "" | "0.0.0.0" | "::" | "[::]") _gbind="localhost" ;; esac
if [[ -n "$_binf" ]]; then
    # vmlinux goes into that inferior only: a copy in the other one puts a second
    # location at every address, qemu's breakpoints stop every CPU, and the thread
    # stepping over its own location hit the twin and stopped there again.
    ARGS+=(-ex "target extended-remote ${_gbind}:${PORT}" -ex "add-inferior"
        -ex "inferior $_binf" -ex "attach $_binf" -ex "file $vmlinux"
        -ex "set schedule-multiple on")
else
    ARGS+=("$vmlinux" -ex "target remote ${_gbind}:${PORT}")
fi
[[ $FW_RELOCATED -eq 0 || -n "$FWSYM" ]] \
    || die "attach --stop relocated: no firmware symbols for this guest (it must boot the tree's firmware through uboot)"
if [[ -n "$FWSYM" && $BOOTBREAK -eq 0 ]]; then
    ARGS+=(-ex "source ${KBL_REPO}/lib/gdb-firmware.py" -ex "fw-symbols $FWSYM")
    [[ $FW_RELOCATED -eq 1 ]] && ARGS+=(-ex "fw-relocated")
elif [[ -n "$FWSYM" && -z "$tool" ]]; then
    ARGS+=(-ex "add-symbol-file $FWSYM -o 0")
fi
# Default: run straight to the kernel's very first instruction (head.S _text),
# past the QEMU reset shim -- where early-boot debugging begins, and where the
# pre-MMU physical regime is symbolized so pwndbg's context stops erroring.
# Needs gdbtools (kearly) and a guest frozen at reset; --no-bootbreak skips it
# (e.g. attaching to an already-booted guest, where running to _text never
# returns). x86 lands at the decompressor entry; add `kearly kaslr auto` there.
_bootbreak=0
[[ $BOOTBREAK -eq 1 && -n "$tool" ]] && {
    ARGS+=(-ex "kearly bootbreak")
    _bootbreak=1
}
# --stop start_kernel: from _text, run on to start_kernel (gdbtools applies the
# KASLR slide as the high-VA symbol is reached).
[[ -n "$STOP_AT" ]] && ARGS+=(-ex "break $STOP_AT" -ex "continue")
# gdb's working directory has to BE the kernel source, and it has to be that
# BEFORE anything runs: lx-symbols reloads the image with a bare
# `symbol-file vmlinux`, and lx-dmesg / lx-lsmod resolve module paths the same
# relative way, so from anywhere else they fail with "vmlinux: No such file or
# directory".  Documentation/dev-tools/gdb-kernel-debugging.rst says to run gdb
# from the build directory for exactly this reason.
#
# That silently re-rooted every relative path the caller passed after `--`.  So
# the caller's own file arguments are made absolute FIRST -- and not by guessing
# which ones are paths, but by asking: a relative argument that names a file
# existing here, in the directory the command was typed in, is that file.  One
# that does not is left exactly as written, because then it is not a path this
# code has any business rewriting.
# Only the positions gdb's own syntax says are paths.  A catch-all "if a file by
# that name exists here, it is a path" is a guess, and a wrong one: `-ex version`
# in a directory that happens to contain a file called `version` would be
# rewritten into an absolute path and stop being a gdb command.
_relabs() { # _relabs VALUE -> absolute if it names a file here, else unchanged
    [[ "$1" != /* && -e "$PWD/$1" ]] && printf '%s\n' "$PWD/$1" || printf '%s\n' "$1"
}
for ((_i = 0; _i < ${#PASS[@]}; _i++)); do
    case "${PASS[_i]}" in
        # OPTION VALUE forms
        -x | --command | -s | --symbols | -e | --exec | -c | --core | -d | --directory | --se | --se=*)
            [[ "${PASS[_i]}" == --se=* ]] \
                && PASS[_i]="--se=$(_relabs "${PASS[_i]#--se=}")" \
                || { [[ -n "${PASS[_i + 1]:-}" ]] && PASS[_i + 1]="$(_relabs "${PASS[_i + 1]}")"; }
            ;;
        # OPTION=VALUE forms
        --command=* | --symbols=* | --exec=* | --core=* | --directory=*)
            _o="${PASS[_i]%%=*}"
            PASS[_i]="$_o=$(_relabs "${PASS[_i]#*=}")"
            ;;
        # A bare first argument is the symbol file; every later one is gdb's own
        # positional grammar and is left alone.
        -*) : ;;
        *) [[ $_i -eq 0 ]] && PASS[_i]="$(_relabs "${PASS[_i]}")" ;;
    esac
done
ARGS+=("${PASS[@]+"${PASS[@]}"}")

# The session as data, for a front end that starts gdb itself (the nvim adapter
# runs it under DAP): the same gdb, the same -iex lines, the same environment
# and the same facts, so the two cannot drift apart.
if [[ $JSON -eq 1 ]]; then
    # NUL-separated: the KEY VALUE pairs, then each list as its length and items,
    # so an argument that looks like a marker (`-- --args`) is still an argument.
    mapfile -d '' -t _envs < <(env -0 | grep -zE '^GDBTOOLS_[A-Z0-9_]*=')
    {
        printf '%s\0' gdb "$gdb" tree "$tree" id "$(kbl_tree_id "$tree")" \
            label "$(kbl_tree_label "$tree")" src "$src" \
            vmlinux "$vmlinux" arch "$arch" port "$PORT" host "$_gbind" \
            target "${_gbind}:${PORT}" boot "$_eboot" kaslr "${_kaslr:-}" pid "${_r_pid:-}" \
            state "${_st:-}" gdbtools "$tool" fwsym "$FWSYM" bootbreak "$_bootbreak" \
            stop "${STOP:-text}" stop_at "$STOP_AT" --
        printf '%s\0' "${#IEX[@]}" "${IEX[@]}"
        printf '%s\0' "${#ARGS[@]}" "${ARGS[@]}"
        printf '%s\0' "${#_envs[@]}" "${_envs[@]+"${_envs[@]}"}"
    } | python3 -c '
import json, sys
f = [x.decode() for x in sys.stdin.buffer.read().split(b"\0")[:-1]]
i, out = 0, {}
while f[i] != "--":
    out[f[i]] = f[i + 1] or None
    i += 2
i += 1
def take():
    global i
    n = int(f[i])
    items = f[i + 1:i + 1 + n]
    i += 1 + n
    return items
out["iex"], out["args"] = take(), take()
out["env"] = dict(x.partition("=")[::2] for x in take())
for k in ("port", "pid"):
    out[k] = int(out[k]) if out.get(k) and out[k].isdigit() else None
out["bootbreak"] = out.get("bootbreak") == "1"
out["kaslr"] = {"1": True, "0": False}.get(out.get("kaslr") or "")
json.dump(out, sys.stdout, indent=1)
print()' >&3 || die "attach --json: the session could not be written as JSON"
    exit 0
fi

say "attaching    $gdb -> :$PORT"
[[ -n "$tool" ]] && say "gdbtools     $tool" || say "gdbtools     not installed (plain gdb; pre-MMU symbols will not resolve)"
[[ $_bootbreak -eq 1 ]] && say "bootbreak    on -> stops at head.S _text (pass --no-bootbreak to attach raw)"
exec "$gdb" "${ARGS[@]}"
