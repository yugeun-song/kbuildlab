#!/usr/bin/env bash
# Resume a guest a dead debugger left paused, through QMP.
#
# A gdb that is killed while it has the guest stopped releases the gdbstub at
# once -- qemu notices the closed socket -- but the guest stays paused, and
# nothing on the gdbstub side will ever start it again.  Measured on
# upstream-arm64: paused at +2s, +10s, +30s and +60s after SIGKILL, with the
# stub already free.  QMP is the other channel, and `cont` is the way back; a
# fresh gdb attaches normally afterwards.
set -uo pipefail
_self="$(readlink -f "${BASH_SOURCE[0]}")"
KBL_REPO="$(cd -P "$(dirname "$_self")/.." && pwd)"
# shellcheck source=/dev/null
source "${KBL_REPO}/lib/common.sh"

PORT=""
PORT_SET=0
LIST=0
FIRST=0
FORCE=0
declare -a REST=()
_usage() {
    cat <<USAGE
kbuildlab resume [TREE] [options]
  resume a guest that is paused with no debugger on it, over QMP

  --port|-p N   pick the guest by its GDB port
  --list|-l     list live guests and exit; never prompts
  --first       with several matches, take the lowest port instead of asking
  --force       resume even while a debugger is attached.  That debugger still
                believes it stopped the guest, and its next packet will disagree
                with reality -- detach it instead if you can

  TREE is a tree's ID (or a unique prefix of 4+ hex digits), or a path inside its
  source; omitted, the current tree.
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
        --force)
            FORCE=1
            shift
            ;;
        -*) die "resume: unknown option '$1'" ;;
        *)
            REST+=("$1")
            shift
            ;;
    esac
done

_want_tree=""
if [[ -n "${REST[0]:-}" ]]; then
    _want_tree="$(kbl_tree "${REST[0]}")" || exit 1
elif [[ $PORT_SET -eq 0 ]]; then
    _want_tree="$(kbl_tree "" 2>/dev/null)" || _want_tree=""
fi

kbl_pick_guest resume "$_want_tree" "$PORT" "$PORT_SET" "$FIRST" "$LIST"
_rc=$?
[[ $_rc -eq 2 ]] && exit 0
[[ $_rc -eq 0 ]] || exit $_rc

kbl_row_fields "$KBL_GUEST_ROW"
PORT="$_r_port"
[[ -n "$_r_sf" && -r "$_r_sf" ]] || die "resume: :$PORT has a live guest but no readable run
       state, so there is nothing that records where its QMP monitor is."
qmpport="$(kbl_state_get "$_r_sf" KBL_QMP_PORT)"
[[ -n "$qmpport" ]] || die "resume: the guest on :$PORT was started without a QMP monitor
       (--no-qmp), and the gdbstub cannot be asked to resume it from out here."

[[ "$(kbl_state_get "$_r_sf" KBL_QEMU_PID)" == "$_r_pid"
    && "$(kbl_proc_starttime "$_r_pid")" == "$_r_start" ]] \
    || die "resume: the guest on :$PORT changed or exited during discovery"

dbg="$(kbl_gdb_attached "$PORT" "$_r_pid" "$(kbl_qemu_gdb_bind "$_r_pid")")"
say "guest        ${_r_name:-?} on :$PORT -- debugger $dbg"
case "$dbg" in
    -) ;;
    *)
        [[ $FORCE -eq 1 ]] || die "resume: the debugger on :$PORT is $dbg.
       Detach it or wait for it to finish, or use --force."
        warn "resume: proceeding with debugger status '$dbg' (--force)"
        ;;
esac

out="$(python3 -I "${KBL_REPO}/lib/qmp.py" --port "$qmpport" --peer-pid "$_r_pid" --timeout 5 resume 2>&1)" \
    || die "resume: QMP could not confirm the guest is running: $out"
say "resume       $out"
