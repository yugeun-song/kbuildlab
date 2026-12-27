"""A drgn plugin that reads the kernel's virtual memory on riscv64.

drgn 0.3.0 translates kernel addresses on every other architecture that kbuildlab builds.
This walks the kernel's page tables, which its vmcoreinfo states since v6.5.
lib/run-drgn.sh loads it through DRGN_PLUGINS."""

import drgn

MASK = (1 << 64) - 1
PAGE_SHIFT = 12
INDEX_BITS = 9  # of a virtual address, for each level of the tables
VALID, LEAF = 1 << 0, 7 << 1  # an entry with a right to read, write or run maps memory
PPN, PPN_SHIFT = (1 << 44) - 1, 10  # the physical page number in an entry
NAPOT, NAPOT_SHIFT = 1 << 63, 16  # Svnapot: 16 equal entries map 64 KiB


def drgn_prog_set(prog):
    if not prog.flags & drgn.ProgramFlags.IS_LINUX_KERNEL:
        return
    lines = prog["VMCOREINFO"].string_().decode().splitlines()
    stated = dict(line.split("=", 1) for line in lines if "=" in line)
    va_bits = int(stated["NUMBER(VA_BITS)"])
    root = int(stated["SYMBOL(swapper_pg_dir)"], 16) - int(stated["NUMBER(va_kernel_pa_offset)"], 16) & MASK

    def translate(address):
        """The physical address, and how many bytes from there are mapped in one piece."""
        table = root
        for shift in reversed(range(PAGE_SHIFT, va_bits, INDEX_BITS)):
            index = address >> shift & (1 << INDEX_BITS) - 1
            entry = prog.read_u64(table + index * 8, True)
            if not entry & VALID:
                break
            physical = (entry >> PPN_SHIFT & PPN) << PAGE_SHIFT
            if entry & LEAF:
                size = 1 << (NAPOT_SHIFT if entry & NAPOT else shift)
                offset = address & size - 1
                return physical & -size | offset, size - offset
            table = physical
        raise drgn.FaultError("the kernel has not mapped this address", address)

    def read(address, count, _offset, _physical):
        found = bytearray()
        while len(found) < count:
            physical, size = translate(address + len(found))
            found += prog.read(physical, min(size, count - len(found)), True)
        return bytes(found)

    kernel_half = 1 << va_bits - 1
    prog.add_memory_segment(MASK + 1 - kernel_half, kernel_half, read)
