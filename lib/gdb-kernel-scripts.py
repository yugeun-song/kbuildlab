import contextlib
import os
import runpy
import struct

import gdb

MODULE_SYMBOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gdb-module-symbols.py")
# A function of the source file that has the typedefs in the scripts' constants (mm/slub.c).
WITH_TYPEDEFS = "kmem_cache_free"
# Where a bare `list` starts afterwards, as it starts at main() in a program.
LISTED_FIRST = "start_kernel"
# struct printk_log begins with the time and the lengths of the record and of its text.
LOG_RECORD = struct.Struct("<QHH")


def _go_to(function):
    with contextlib.suppress(gdb.error):
        gdb.execute("list " + function, to_string=True)


class OldDmesg(gdb.Command):
    """Print Linux kernel log buffer.  The script of a kernel such as v4.6 needs Python 2."""

    def __init__(self, read_memory):
        super().__init__("lx-dmesg", gdb.COMMAND_DATA)
        self._read_memory = read_memory

    def invoke(self, arg, from_tty):
        buffer, size, at, end = (
            int(gdb.parse_and_eval("'printk.c'::log_" + name)) for name in ("buf", "buf_len", "first_idx", "next_idx")
        )
        log = bytes(self._read_memory(None, buffer, size))
        header = gdb.lookup_type("struct printk_log").sizeof
        while at != end:
            time, length, text_length = LOG_RECORD.unpack_from(log, at)
            if length:
                text = log[at + header :][:text_length].decode(errors="replace")
                for line in text.splitlines():
                    gdb.write("[%12.6f] %s\n" % (time / 1e9, line))
                at += length
            elif at:  # the next record had no room behind this one
                at = 0
            else:
                raise gdb.GdbError("the log buffer is corrupt")


class KernelScripts(gdb.Command):
    """kernel-scripts VMLINUX [DIR...]: once gdb has read VMLINUX, source VMLINUX-gdb.py,
    the kernel's own scripts with the lx-* commands, in place of gdb's automatic loading.
    gdb would load them without a current source file.  The scripts compute constants
    such as (slab_flags_t)1, and gdb would then read the debug information of every
    source file that uses the typedef.  lx-symbols then looks for modules in each DIR too."""

    def __init__(self):
        super().__init__("kernel-scripts", gdb.COMMAND_SUPPORT, gdb.COMPLETE_FILENAME)

    def invoke(self, arg, from_tty):
        vmlinux, *directories = gdb.string_to_argv(arg) or [None]
        if not vmlinux:
            raise gdb.GdbError("kernel-scripts VMLINUX [DIR...]")
        if not gdb.parameter("auto-load python-scripts"):
            return

        def load(event):
            if event.new_objfile.username != vmlinux:
                return
            gdb.events.new_objfile.disconnect(load)
            _go_to(WITH_TYPEDEFS)
            gdb.execute("source %s-gdb.py" % vmlinux)
            from linux import utils

            needs_python2 = not hasattr(utils, "read_memoryview")
            following = runpy.run_path(MODULE_SYMBOLS)
            following["ModuleSymbols"](directories)
            if needs_python2:
                OldDmesg(following["read_memoryview"])
            _go_to(LISTED_FIRST)

        gdb.execute("set auto-load python-scripts off")
        gdb.events.new_objfile.connect(load)


KernelScripts()
