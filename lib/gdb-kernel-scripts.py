import contextlib
import os
import runpy

import gdb

MODULE_SYMBOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gdb-module-symbols.py")
# A function of the source file that has the typedefs in the scripts' constants (mm/slub.c).
WITH_TYPEDEFS = "kmem_cache_free"
# Where a bare `list` starts afterwards, as it starts at main() in a program.
LISTED_FIRST = "start_kernel"


def _go_to(function):
    with contextlib.suppress(gdb.error):
        gdb.execute("list " + function, to_string=True)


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
            runpy.run_path(MODULE_SYMBOLS)["ModuleSymbols"](directories)
            _go_to(LISTED_FIRST)

        gdb.execute("set auto-load python-scripts off")
        gdb.events.new_objfile.connect(load)


KernelScripts()
