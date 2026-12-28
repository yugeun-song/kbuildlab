import struct

import gdb

MASK = (1 << 64) - 1
KERNEL_HALF = 1 << 63
PAGE = 4096
PT_LOAD = 1
COMPARED = 32  # bytes of code that tell the firmware from anything else at an address
# The header of an arm64 or riscv64 kernel image has its size and a magic number here.
IMAGE_SIZE, IMAGE_MAGIC, IMAGE_HEADER = 16, 56, 64
MAGICS = (b"ARM\x64", b"RSC\x05")
# The privilege level in which neither the firmware nor the kernel runs.
IN_USER_MODE = {"aarch64": "($cpsr & 0xc) == 0", "riscv:rv64": "$priv == 0"}


def segments(path):
    """The link address and the content of each part of an ELF file that is loaded."""
    with open(path, "rb") as f:
        header = f.read(64)
        if header[:6] != b"\x7fELF\x02\x01":
            raise gdb.GdbError("%s is not a 64-bit little-endian ELF file" % path)
        (table,) = struct.unpack_from("<Q", header, 32)
        entry_size, count = struct.unpack_from("<HH", header, 54)
        f.seek(table)
        entries = [struct.unpack_from("<IIQQQQ", f.read(entry_size)) for _ in range(count)]
        found = []
        for kind, _flags, offset, address, _physical, size in entries:
            if kind == PT_LOAD and size:
                f.seek(offset)
                found.append((address, f.read(size)))
    if not found:
        raise gdb.GdbError("%s has no loadable segment" % path)
    return found


def memory(address, size):
    """What the stopped CPU has at an address.  gdb's Inferior.read_memory would ask QEMU
    for any CPU, and that is always the first one."""
    try:
        byte = gdb.selected_frame().architecture().integer_type(8, False)
        place = gdb.Value(address).cast(byte.array(size - 1).pointer())
        return place.dereference().bytes
    except gdb.error:
        return b""


def number(expression):
    try:
        return int(gdb.parse_and_eval(expression)) & MASK
    except gdb.error:
        return None


class Handover(gdb.Breakpoint):
    """Drops the firmware's symbols at the first instruction of the kernel.  They could go at
    the first stop in the kernel, but gdb looks up its breakpoints again when a symbol file
    goes, and then warns after each command that it does not find the one that stopped it."""

    def stop(self):
        firmware.leave()
        return False


class Firmware:
    """The symbols of the firmware, at the address where it runs, while it runs."""

    def __init__(self):
        self.path = None
        self.segments = []
        self.kernel = None  # the address where the firmware puts the kernel image
        self.offset = None  # how far the symbols are from their link address
        self.objfile = None
        self.handover = None

    def follow(self, path, kernel):
        if self.path is None:
            # attach reads this file before gdbtools and runs fw-symbols after it.  gdb
            # calls the handlers of a stop in the order in which they were connected.  So
            # the firmware's symbols go before gdbtools loads the kernel's at the same
            # addresses, and come after gdbtools has dropped those.  gdb 18.1 can abort
            # when it drops one of two files that share an address.
            gdb.events.stop.connect(self.enter)
            # `monitor system_reset` moves the CPUs without a stop.
            gdb.events.before_prompt.connect(self.leave)
            gdb.events.before_prompt.connect(self.enter)
        elif path != self.path and self.objfile is not None:
            self.remove()
        if kernel != self.kernel and self.handover is not None:
            self.handover.delete()
            self.handover = None
        if kernel is not None and self.handover is None:
            self.handover = Handover("*%#x" % kernel, gdb.BP_HARDWARE_BREAKPOINT, internal=True)
        self.path, self.segments, self.kernel = path, segments(path), kernel
        self.leave()
        self.enter()

    def leave(self, _event=None):
        """Drop the symbols when the firmware does not run where they are."""
        if self.objfile is not None and not self.objfile.is_valid():
            self.objfile = self.offset = None
        if self.objfile is not None and self.runs_at() != self.offset:
            self.remove()

    def enter(self, _event=None):
        """Read the symbols when the firmware runs."""
        if self.objfile is None:
            offset = self.runs_at()
            if offset is not None:
                self.add(offset)

    def runs_at(self):
        """How far from its link address the firmware runs, or None when it does not.  A
        stop that does not tell, such as one in the SBI firmware, changes nothing."""
        pc = number("$pc")
        if pc is None:
            return self.offset
        offset = self.offset_at(pc)
        if offset is not None:
            return offset
        if self.kernel_runs(pc):
            return None
        address, content = self.segments[0]
        if self.objfile is None and memory(address, COMPARED) == content[:COMPARED]:
            return 0  # loaded, and about to run
        return self.offset

    def offset_at(self, pc):
        """The offset at which the firmware has the code that is at `pc` in the guest.  It
        moves itself by whole pages."""
        code = memory(pc, COMPARED)
        if len(code) < COMPARED:
            return None
        offsets = {
            (pc - start - at) & MASK
            for start, content in self.segments
            for at in range((pc - start) % PAGE, len(content), PAGE)
            if content.startswith(code, at)
        }
        if 0 in offsets:
            return 0
        return offsets.pop() if len(offsets) == 1 else None

    def kernel_runs(self, pc):
        if pc & KERNEL_HALF or number(IN_USER_MODE[gdb.selected_frame().architecture().name()]):
            return True
        header = b"" if self.kernel is None else memory(self.kernel, IMAGE_HEADER)
        if header[IMAGE_MAGIC : IMAGE_MAGIC + 4] not in MAGICS:
            return False
        (size,) = struct.unpack_from("<Q", header, IMAGE_SIZE)
        return self.kernel <= pc < self.kernel + size

    def add(self, offset):
        before = gdb.objfiles()
        gdb.execute('add-symbol-file "%s" -o %#x' % (self.path, offset), to_string=True)
        (self.objfile,) = [objfile for objfile in gdb.objfiles() if objfile not in before]
        self.offset = offset
        gdb.write("firmware symbols at %s\n" % self.place())

    def remove(self):
        shared = [b.number for b in gdb.breakpoints() or () if any(self.is_shared(p.address) for p in b.locations)]
        if shared:
            gdb.write(
                "firmware symbols stay at %s: breakpoint %d is where another file has code too\n"
                % (self.place(), shared[0])
            )
            return
        gdb.execute('remove-symbol-file "%s"' % self.objfile.filename, to_string=True)
        self.objfile = self.offset = None

    def is_shared(self, address):
        """Whether gdb takes the section at an address from the firmware's file and the
        line from another file, or the other way round."""
        if address is None:
            return False
        symtab = gdb.find_pc_line(address).symtab
        owners = {gdb.current_progspace().objfile_for_address(address), symtab and symtab.objfile}
        return self.objfile in owners and len(owners - {None}) > 1

    def place(self):
        return "its link address" + (" + %#x" % self.offset if self.offset else "")


class Symbols(gdb.Command):
    """fw-symbols ELF [KERNEL]

    Read the firmware's symbols from ELF while the firmware runs, at the address where it
    runs.  It moves itself early in its run.  The symbols go when the kernel runs, and come
    back after a reset.  KERNEL is the address where the firmware puts the kernel image.
    Without arguments, say where the symbols are."""

    def __init__(self):
        super().__init__("fw-symbols", gdb.COMMAND_FILES, gdb.COMPLETE_FILENAME)

    def invoke(self, arg, from_tty):
        words = gdb.string_to_argv(arg)
        if words:
            firmware.follow(words[0], number(words[1]) if len(words) > 1 else None)
        elif firmware.path is None:
            raise gdb.GdbError("fw-symbols ELF [KERNEL]")
        elif firmware.objfile is not None:
            gdb.write("firmware symbols at %s: %s\n" % (firmware.place(), firmware.path))
        else:
            gdb.write("firmware symbols: none while the firmware does not run (%s)\n" % firmware.path)


class Relocated(gdb.Command):
    """fw-relocated: run the firmware until it has moved itself and stop at
    board_init_r, the first function it runs there, with its symbols in place."""

    def __init__(self):
        super().__init__("fw-relocated", gdb.COMMAND_RUNNING)

    def invoke(self, arg, from_tty):
        if firmware.objfile is None:
            raise gdb.GdbError("fw-relocated: no firmware runs here with symbols (fw-symbols ELF reads them)")
        if firmware.offset:
            gdb.write("the firmware already runs at %s\n" % firmware.place())
            return
        for name in ("&relocate_code", "&board_init_r", "sizeof(*gd)"):
            if number("(unsigned long)" + name) is None:
                raise gdb.GdbError(
                    "fw-relocated: %s has no %s; it does not move itself the way this follows" % (firmware.path, name)
                )
        gdb.execute("thbreak relocate_code")
        gdb.execute("continue")
        offset = number("gd->reloc_off")
        if not offset:
            raise gdb.GdbError("fw-relocated: stopped before the move and gd->reloc_off is not set")
        gdb.execute("thbreak *%#x" % ((number("(unsigned long)&board_init_r") + offset) & MASK))
        gdb.execute("continue")


firmware = Firmware()
gdb.events.stop.connect(firmware.leave)
Symbols()
Relocated()
