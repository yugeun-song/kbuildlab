import contextlib
import sys

import gdb


@contextlib.contextmanager
def _pwndbg_paused():
    """gdb 18.1 ends with an internal error when a command asks for a stack before the new
    inferior has a selected thread, and pwndbg does so as soon as gdb adds the thread."""
    events = sys.modules.get("pwndbg.gdblib.events")
    if events is None:
        yield
        return
    events.pause(gdb.events.suspend_all)
    try:
        yield
    finally:
        events.unpause(gdb.events.suspend_all)
    events.after_reload()


class KernelInferior(gdb.Command):
    """kernel-inferior HOST:PORT N VMLINUX: connect to a machine that shows gdb an inferior for
    each cluster of its CPUs, and select inferior N, which runs VMLINUX."""

    def __init__(self):
        super().__init__("kernel-inferior", gdb.COMMAND_RUNNING)

    def invoke(self, arg, from_tty):
        address, number, vmlinux = gdb.string_to_argv(arg)
        with _pwndbg_paused():
            gdb.execute("target extended-remote " + address)
            gdb.execute("add-inferior")
            gdb.execute("inferior " + number)
            gdb.execute("attach " + number)
            # In that inferior only: a copy in the other one puts a second location at every
            # address, qemu's breakpoints stop every CPU, and the thread stepping over its own
            # location hit the twin and stopped there again.
            gdb.execute("file " + vmlinux)
        gdb.execute("set schedule-multiple on")


KernelInferior()
