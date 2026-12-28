"""Write the copy of a riscv64 vmlinux that gdb can hold in memory.

    gdb-symbols.py VMLINUX COPY

The assembler keeps its local labels (.L*) in a riscv64 object, because the
linker still moves code there.  With -g3 debug information they are nearly all of
the symbol table, 24 million entries, and gdb reads every entry.  The copy leaves
them out.  Addresses, types, variables, lines and the build ID are the same.

The macros stay, unless ld lost references among them, as it does without
lib/as-shim/as.  gdb then reads over 1 GB of wrong macros for one source file.  The
copy leaves such macros out, and a line on stdout says so.

The copy has vmlinux's size and modification time, which is how the next call
knows that it is current.
"""

import array
import itertools
import os
import re
import struct
import sys
import tempfile

HEADER = struct.Struct("<IIQQQQIIQQ")  # Elf64_Shdr
NAME, TYPE, _FLAGS, _ADDR, OFFSET, SIZE, LINK, INFO, _ALIGN, _ENTSIZE = range(10)
SHT_NULL, SHT_SYMTAB, SHT_SYMTAB_SHNDX = 0, 2, 18
SYMBOL_SIZE = 24  # Elf64_Sym; its first 4 bytes are the name's offset
SYMBOLS_AT_ONCE = 1 << 20
MACROS = b".debug_macro"
# DW_MACRO_import of the unit at offset 0.  That unit holds what one source file
# defines, and no other file refers to it: ld writes 0 where it lost a reference.
LOST_REFERENCE = b"\x07\0\0\0\0"


def is_current(vmlinux, copy):
    try:
        have = os.stat(copy)
    except FileNotFoundError:
        return False
    want = os.stat(vmlinux)
    written_by_this = have.st_ctime_ns > os.stat(__file__).st_mtime_ns
    return written_by_this and (have.st_size, have.st_mtime_ns) == (want.st_size, want.st_mtime_ns)


def read_at(f, offset, size):
    f.seek(offset)
    data = f.read(size)
    if len(data) != size:
        raise ValueError("the file ends inside a section")
    return data


def copy_range(src, dst, start, end):
    os.lseek(dst.fileno(), start, os.SEEK_SET)
    while start < end:
        done = os.sendfile(dst.fileno(), src.fileno(), start, end - start)
        if done == 0:
            raise ValueError("the file became shorter while it was read")
        start += done


def write_symbols(src, dst, symtab, names):
    """Copy the symbols that are no .L label, and correct the section's header."""
    wanted = bytearray(b"\1") * len(names)
    for label in re.finditer(rb"\.L", names):
        wanted[label.start()] = 0

    total = symtab[SIZE] // SYMBOL_SIZE
    kept = kept_local = 0
    dst.seek(symtab[OFFSET])
    for first in range(0, total, SYMBOLS_AT_ONCE):
        count = min(SYMBOLS_AT_ONCE, total - first)
        data = read_at(src, symtab[OFFSET] + first * SYMBOL_SIZE, count * SYMBOL_SIZE)
        name_offsets = array.array("I", data)[:: SYMBOL_SIZE // 4]
        keep = bytes(map(wanted.__getitem__, name_offsets))
        symbols = (symbol for (symbol,) in struct.iter_unpack("%ds" % SYMBOL_SIZE, data))
        dst.write(b"".join(itertools.compress(symbols, keep)))
        kept += sum(keep)
        # Local symbols come first, and the header counts them.
        kept_local += sum(keep[: max(0, symtab[INFO] - first)])

    symtab[SIZE] = kept * SYMBOL_SIZE
    symtab[INFO] = kept_local


def read_sections(src):
    """The offset of the section headers, the headers, and the sections' names."""
    head = read_at(src, 0, 64)
    if head[:6] != b"\x7fELF\x02\x01":
        raise ValueError("not a little-endian ELF64 file")
    (table,) = struct.unpack_from("<Q", head, 40)
    entry_size, count, names_index = struct.unpack_from("<HHH", head, 58)
    if entry_size != HEADER.size:
        raise ValueError("its section headers have %d bytes, not %d" % (entry_size, HEADER.size))

    headers = [list(h) for h in HEADER.iter_unpack(read_at(src, table, count * HEADER.size))]
    strings = read_at(src, headers[names_index][OFFSET], headers[names_index][SIZE])
    return table, headers, [strings[h[NAME] :].split(b"\0", 1)[0] for h in headers]


def has_macros(path):
    with open(path, "rb") as f:
        return MACROS in read_sections(f)[2]


def write_copy(src, dst):
    table, headers, names = read_sections(src)
    symtabs = [h for h in headers if h[TYPE] == SHT_SYMTAB]
    if len(symtabs) != 1 or any(h[TYPE] == SHT_SYMTAB_SHNDX for h in headers):
        raise ValueError("it does not have exactly one plain symbol table")
    symtab = symtabs[0]
    macros = [h for h, name in zip(headers, names) if name == MACROS]
    broken = [h for h in macros if LOST_REFERENCE in read_at(src, h[OFFSET], h[SIZE])]

    # What is not copied stays a hole, so no other section moves.
    size = os.fstat(src.fileno()).st_size
    dst.truncate(size)
    start = 0
    for hole in sorted([symtab, *broken], key=lambda h: h[OFFSET]):
        copy_range(src, dst, start, hole[OFFSET])
        start = hole[OFFSET] + hole[SIZE]
    copy_range(src, dst, start, size)

    strings = headers[symtab[LINK]]
    write_symbols(src, dst, symtab, read_at(src, strings[OFFSET], strings[SIZE]))
    for h in broken:
        h[:] = [SHT_NULL] * len(h)
    dst.seek(table)
    dst.write(b"".join(HEADER.pack(*h) for h in headers))


def write_new(vmlinux, copy):
    directory = os.path.dirname(copy)
    os.makedirs(directory, exist_ok=True)
    # Renamed when complete: a gdb that has the old copy open keeps it.
    with (
        open(vmlinux, "rb") as src,
        tempfile.NamedTemporaryFile(dir=directory, prefix=".vmlinux.", delete=False) as dst,
    ):
        try:
            before = os.fstat(src.fileno())
            write_copy(src, dst)
            dst.flush()
            os.fchmod(dst.fileno(), 0o644)
            os.utime(dst.fileno(), ns=(before.st_atime_ns, before.st_mtime_ns))
            os.replace(dst.name, copy)
        except BaseException:
            os.unlink(dst.name)
            raise


def main(vmlinux, copy):
    if not is_current(vmlinux, copy):
        write_new(vmlinux, copy)
    if has_macros(vmlinux) and not has_macros(copy):
        print("left out, because ld lost references among them; a kernel that is built now keeps them")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (OSError, ValueError) as e:
        sys.exit("%s: %s" % (sys.argv[1], e))
