#!/usr/bin/env bash
# Attach drgn to a running guest over QEMU's QMP monitor.
#
# run-gdb.sh's counterpart, same discovery and same chooser.  The channel is what
# differs: the gdbstub serves one client and pauses the guest on connect, QMP
# does neither, so drgn can sit alongside an attached gdb on a running guest.
set -uo pipefail
_self="$(readlink -f "${BASH_SOURCE[0]}")"
KBL_REPO="$(cd -P "$(dirname "$_self")/.." && pwd)"
# shellcheck source=/dev/null
source "${KBL_REPO}/lib/common.sh"

PORT=""
PORT_SET=0
QMPPORT=""
QMPPORT_SET=0
LIST=0
FIRST=0
SYMBOLS=1
TCP=0
WAIT=0
declare -a REST=() PASS=()
_usage() {
    cat <<USAGE
kbuildlab drgn [TREE] [options] [-- DRGN ARGS]
  attach drgn to a running guest over QMP, with the tree's vmlinux as symbols

  --port|-p N        pick the guest by its GDB port -- the same identity
                     'attach' uses, and what the run state is keyed on
  --qmp-port N       pick it by its QMP port instead
  --tcp              connect over the QMP TCP port rather than the unix socket.
                     The port binds to loopback
  --wait [SECONDS]   drgn looks for the kernel once, when it connects: wait until
                     the guest's kernel is up, and attach then (default 300s;
                     Ctrl-C stops it)
  --no-symbols       do not pass the tree's vmlinux to drgn
  --list|-l          list live guests and exit; never prompts
  --first            with several matches, take the lowest port instead of asking
  -- DRGN ARGS       passed straight to drgn (a script and its arguments, -e ...)

  TREE is a tree's ID (or a unique prefix of 4+ hex digits), or a path inside its
  source; omitted, the current tree.

  drgn reads a kernel from start_kernel on.  A guest still frozen at its reset
  vector or in its firmware has none yet; this says so rather than letting drgn
  fail at it.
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
        --qmp-port)
            QMPPORT="${2:?--qmp-port needs a number}"
            QMPPORT_SET=1
            shift 2
            ;;
        --tcp)
            TCP=1
            shift
            ;;
        --wait) if [[ "${2:-}" =~ ^[0-9]+$ ]]; then
            [[ ${#2} -le 9 ]] || die "drgn: --wait is too large"
            WAIT=$((10#$2))
            shift 2
        else
            WAIT=300
            shift
        fi ;;
        --no-symbols)
            SYMBOLS=0
            shift
            ;;
        --list | -l)
            LIST=1
            shift
            ;;
        --first)
            FIRST=1
            shift
            ;;
        --)
            shift
            PASS=("$@")
            break
            ;;
        -*) die "drgn: unknown option '$1' (pass drgn arguments after --)" ;;
        *)
            REST+=("$1")
            shift
            ;;
    esac
done

# --------------------------------------------------------------- which guest
_want_tree=""
if [[ -n "${REST[0]:-}" ]]; then
    _want_tree="$(kbl_tree "${REST[0]}")" || exit 1
elif [[ $PORT_SET -eq 0 && $QMPPORT_SET -eq 0 ]]; then
    _want_tree="$(kbl_tree "" 2>/dev/null)" || _want_tree=""
fi

if [[ $QMPPORT_SET -eq 1 ]]; then
    QMPPORT="$(kbl_port "$QMPPORT")" || die "drgn: the QMP port must be between 1 and 65535"
    _found=""
    while IFS= read -r _row; do
        kbl_row_fields "$_row"
        [[ -n "$_r_sf" && "$(kbl_state_get "$_r_sf" KBL_QMP_PORT)" == "$QMPPORT" ]] || continue
        _found="$_r_port"
        break
    done < <(kbl_instances)
    [[ -n "$_found" ]] || die "drgn: no live guest recorded QMP port $QMPPORT. Use 'kbuildlab drgn --list'."
    if [[ $PORT_SET -eq 1 && "$(kbl_port "$PORT")" != "$_found" ]]; then
        die "drgn: --qmp-port $QMPPORT belongs to the guest on gdb port $_found, not $PORT"
    fi
    PORT="$_found"
    PORT_SET=1
fi

kbl_pick_guest drgn "$_want_tree" "$PORT" "$PORT_SET" "$FIRST" "$LIST"
_rc=$?
[[ $_rc -eq 2 ]] && exit 0
[[ $_rc -eq 0 ]] || exit $_rc

command -v drgn >/dev/null 2>&1 || die "drgn is not installed
       Arch: pacman -S drgn   others: pip install drgn"

kbl_row_fields "$KBL_GUEST_ROW"
PORT="$_r_port"
if [[ -n "$_r_tree" ]]; then
    if [[ -n "$_want_tree" && "$(readlink -f "$_r_tree")" != "$(readlink -f "$_want_tree")" ]]; then
        die "drgn: --port $PORT is running $(basename "$_r_tree"), not $(basename "$_want_tree")
       (recorded in $_r_sf when that port was started)"
    fi
    tree="$_r_tree"
elif [[ -n "$_want_tree" ]]; then
    tree="$_want_tree"
else
    die "drgn: :$PORT has a live $_r_qbin (pid $_r_pid) but nothing recorded which
       tree it is.  Name it:  kbuildlab drgn <tree> --port $PORT"
fi

# --------------------------------------------------------------- the channel
# Read out of the run state, never reconstructed.
[[ -n "$_r_sf" && -r "$_r_sf" ]] || die "drgn: :$PORT has a live guest but no readable run state,
       so there is nothing that records where its QMP monitor is.  Only a guest
       started by 'kbuildlab run' carries one."
qmpsock="$(kbl_state_get "$_r_sf" KBL_QMP_SOCK)"
qmpport="$(kbl_state_get "$_r_sf" KBL_QMP_PORT)"
[[ -n "$qmpsock$qmpport" ]] || die "drgn: the guest on :$PORT was started without a QMP monitor
       (--no-qmp, or before this tool grew one), and drgn has no other way in.
       Restart it:  kbuildlab run $(kbl_tree_label "$tree")"

if [[ $TCP -eq 1 ]]; then
    [[ -n "$qmpport" ]] || die "drgn: --tcp, but that run recorded no QMP TCP port"
    addr="127.0.0.1:$qmpport"
    _status="$(python3 -I "${KBL_REPO}/lib/qmp.py" --port "$qmpport" --peer-pid "$_r_pid" --timeout 3 query-status 2>&1)" \
        || die "drgn: QMP is unavailable: $_status"
else
    [[ -n "$qmpsock" && -S "$qmpsock" ]] || die "drgn: the QMP unix socket this run recorded is gone
       (${qmpsock:-none recorded}).  --tcp uses the TCP port instead."
    addr="$qmpsock"
fi

arch="$(kbl_tree_arch "$tree")" || exit 1
src="$(kbl_tree_src "$tree")" || exit 1
vmlinux="$src/vmlinux"
if [[ $SYMBOLS -eq 1 ]]; then
    [[ -f "$vmlinux" ]] || die "no vmlinux at $vmlinux
       build it first: kbuildlab build $(kbl_tree_label "$tree")"
fi

# Whether drgn knows the kernel is asked, not inferred.  A drgn that only identifies
# -- no symbols -- answers in 0.1s, and it is the same question the session is about
# to ask.
_identify() {
    local output
    if ! output="$(timeout --kill-after=1 "$1" drgn --qemu "$qmpsock" --no-default-symbols \
        -e 'import drgn; print("KBL_KERNEL=%d" % bool(prog.flags & drgn.ProgramFlags.IS_LINUX_KERNEL))' 2>&1)"; then
        printf '%s\n' "$output"
        return 1
    fi
    if [[ "$output" =~ (^|$'\n')KBL_KERNEL=([01])($|$'\n') ]]; then
        printf '%s\n' "${BASH_REMATCH[2]}"
        return 0
    fi
    printf 'unexpected kernel identification output: %s\n' "$output"
    return 1
}

# drgn knows a kernel by the note that the kernel hands to QEMU.  It never sees that
# note over TCP.  A board, a kernel before 4.17 and one that still starts hand out none.
# lib/findkernel.py then finds the kernel itself.
_note=""
_why=""
_found() { # _found [--running]: is there a kernel that drgn can read?
    local seen
    if [[ $TCP -eq 0 ]]; then
        seen="$(_identify 10)" || die "drgn: QMP kernel identification failed or timed out${seen:+: $seen}"
        [[ "$seen" != 1 ]] || return 0
    fi
    _why="no vmlinux to know the kernel by"
    [[ -f "$vmlinux" ]] || return 1
    local -a channel=(--qmp "$qmpsock")
    [[ $TCP -eq 0 ]] || channel=(--qmp-port "$qmpport")
    if ! seen="$(python3 -B "$KBL_REPO/lib/findkernel.py" "${channel[@]}" --vmlinux "$vmlinux" "$@")"; then
        _why="$seen"
        return 1
    fi
    _note="$seen"
}

if [[ $WAIT -gt 0 ]]; then
    _end=$((SECONDS + WAIT))
    until _found --running; do
        [[ $SECONDS -lt $_end ]] || die "drgn: no kernel came up within ${WAIT}s: $_why"
        [[ -n "${_told:-}" ]] || say "waiting      for the guest's kernel (up to ${WAIT}s, Ctrl-C to stop)"
        _told=1
        sleep 0.5
    done
elif ! _found; then
    warn "drgn: the guest on :$PORT has no kernel to read: $_why.
       Every symbol lookup in this session raises ObjectNotFoundError, also after the
       guest has booted, because drgn looks for the kernel once, when it connects.
       Quit and run this again then, or use --wait to have it attach by itself."
fi

# Unwinding a stack is part of drgn itself, and drgn 0.3.0 has none for riscv64.
declare -a _plugins=()
if [[ "$arch" == riscv64 ]]; then
    _plugins+=("kbuildlab-riscv64=$KBL_REPO/lib/drgn-riscv64.py")
    say "riscv64      no stack traces: $(drgn --version 2>/dev/null | awk 'NR == 1 {print $1, $2}') cannot unwind a stack there; 'kbuildlab attach' can"
fi
if [[ -n "$_note" ]]; then
    export KBL_VMCOREINFO="$_note"
    _plugins+=("kbuildlab-kernel=$KBL_REPO/lib/drgn-kernel.py")
    say "kernel       $(sed -n 's/^OSRELEASE=//p' <<<"$_note"), found in the guest's memory"
fi
for _p in ${_plugins[@]+"${_plugins[@]}"}; do
    export DRGN_PLUGINS="${DRGN_PLUGINS:+$DRGN_PLUGINS,}$_p"
done

declare -a ARGS=(--qemu "$addr")
[[ $SYMBOLS -eq 1 ]] && ARGS+=(-s "$vmlinux")
ARGS+=("${PASS[@]+"${PASS[@]}"}")

say "guest        $(kbl_tree_label "$tree") ($arch) on gdb :$PORT"
# One client per -qmp chardev: a second session queues in the listen backlog and
# looks like a hang.  Worth saying where the address is already on screen.
say "qmp          $addr (one drgn at a time; a second waits for this one to quit)"
[[ $SYMBOLS -eq 1 ]] && say "symbols      $vmlinux" || say "symbols      none (--no-symbols)"
# No chdir, unlike `attach`: drgn resolves no path relatively, so a script path
# on this command line means what it says.
exec drgn "${ARGS[@]}"
