"""A drgn plugin for a kernel that hands QEMU no VMCOREINFO note.

lib/findkernel.py made the note, and lib/run-drgn.sh puts it in KBL_VMCOREINFO.  drgn has an
option for such a note, --vmcoreinfo, but drgn 0.3.0 does not use it together with --qemu."""

import os

import drgn


def drgn_prog_set(prog):
    if not prog.flags & drgn.ProgramFlags.IS_LINUX_KERNEL:
        prog.set_linux_kernel_custom(os.environ["KBL_VMCOREINFO"] + "\n", True)
