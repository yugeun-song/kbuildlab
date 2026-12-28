import contextlib
import functools
import struct
import sys

import gdb
import gdb.types
from linux import cpus, modules, symbols, utils

MASK = (1 << 64) - 1
SHF_ALLOC, SHF_EXECINSTR = 2, 4
ALIGNED = 64
READ_AT_ONCE = 4096  # bytes, below gdb's smallest usual max-value-size
PERCPU = ".data..percpu"
BUILD_ID = ".note.gnu.build-id"
# Where gdb gets the sections that the guest does not have in memory, such as a module's
# init code after it ran.  No CPU can use these addresses: bit 57 is too high for x86-64
# and RISC-V, and bit 52 for arm64, which ignores the top byte.
NOWHERE = (0x0210 << 48, 0x0211 << 48)
# gdb clears the unused bits of a breakpoint's address on arm64, so code needs an address
# without any.  The kernel maps nothing in the last 8 MiB.
NOWHERE_ARM64_CODE = (MASK + 1 - (8 << 20) + (1 << 16), MASK + 1 - (2 << 20))
# A user process of arm64 and riscv64 has no right to read the kernel's memory.
IN_USER_MODE = {
    "i386:x86-64": "($cs & 3) == 3",
    "aarch64": "($cpsr & 0xc) == 0",
    "riscv:rv64": "$priv == 0",
}


def read_memoryview(_inferior, start, length):
    """The kernel's scripts read memory with this function.  Theirs asks gdb for any CPU,
    and QEMU takes its first one, which may not read the kernel while it is in user mode."""
    byte = gdb.selected_frame().architecture().integer_type(8, False)
    found = b""
    while len(found) < length:
        step = min(length - len(found), READ_AT_ONCE)
        place = gdb.Value((int(start) + len(found)) & MASK).cast(byte.array(step - 1).pointer())
        found += place.dereference().bytes
    return memoryview(found)


number_of_thread = cpus.get_current_cpu


def get_current_cpu():
    """The kernel's scripts take gdb's number of the thread for the CPU's.  Any CPU can boot a
    riscv64 kernel though, and it is CPU 0 then, so there the current task says the number.
    tp points to that task in the kernel, and sscratch in user mode, where tp is the process's."""
    if not utils.is_target_arch("riscv"):
        return number_of_thread()
    task = max(int(gdb.parse_and_eval(register)) & MASK for register in ("$tp", "$sscratch"))
    task = gdb.Value(task).cast(gdb.lookup_type("struct task_struct").pointer())
    return int(task["thread_info"]["cpu"])


def file_sections(path):
    """Name, size, file offset and flags of each section that belongs in the guest's memory."""
    with open(path, "rb") as f:
        header = f.read(64)
        (table,) = struct.unpack_from("<Q", header, 40)
        entry_size, count, names = struct.unpack_from("<HHH", header, 58)
        f.seek(table)
        entries = [struct.unpack_from("<IIQQQQ", f.read(entry_size)) for _ in range(count)]
        f.seek(entries[names][4])
        strings = f.read(entries[names][5])
    return [
        (strings[name : strings.index(b"\0", name)].decode(), size, offset, flags)
        for name, _kind, flags, _address, offset, size in entries
        if flags & SHF_ALLOC
    ]


def guest_sections(module):
    """The address of each section, as /sys/module/NAME/sections shows it."""
    shown = module["sect_attrs"].dereference()
    found = {}
    if not gdb.types.has_field(shown.type, "nsections"):  # Linux 6.14 and newer
        entry = shown["grp"]["bin_attrs"]
        while entry.dereference():
            attribute = entry.dereference().dereference()
            found[attribute["attr"]["name"].string()] = int(attribute["private"]) & MASK
            entry += 1
    else:
        for n in range(int(shown["nsections"])):
            attribute = shown["attrs"][n]
            named = attribute["battr"]["attr"] if gdb.types.has_field(attribute.type, "battr") else attribute
            found[named["name"].string()] = int(attribute["address"]) & MASK
    if gdb.types.has_field(module.dereference().type, "percpu"):
        found[PERCPU] = int(module["percpu"]) & MASK
    return found


def guest_memory(module):
    """Start and end of each piece of memory that a module has now."""
    if gdb.types.has_field(module.dereference().type, "mem"):  # Linux 6.4 and newer
        pieces = module["mem"]
        pieces.fetch_lazy()
        first, last = pieces.type.range()
        pieces = [pieces[n] for n in range(first, last + 1)]
    else:
        pieces = [module["core_layout"], module["init_layout"]]
    spans = [(int(piece["base"]) & MASK, int(piece["size"])) for piece in pieces]
    return [(start, start + size) for start, size in spans if start and size]


def is_in(address, spans):
    return any(start <= address < end for start, end in spans)


def is_nowhere(address):
    return is_in(address, (NOWHERE, NOWHERE_ARM64_CODE))


def places(breakpoint):
    return [place for place in breakpoint.locations if place.address is not None]


@contextlib.contextmanager
def breakpoints_out():
    """Keep the breakpoints out of the guest while a stop() method changes the symbols.
    Under KVM, QEMU writes a trap instruction into the guest's memory for each of them.
    gdb looks at its breakpoints again after a change of the symbols, takes the instruction
    for the kernel's own, and later lets the guest run on behind it, inside the instruction
    that was there.  gdb also forgets the breakpoints of a file that it drops, without
    taking them out of the guest."""
    out = [found for found in gdb.breakpoints() or () if found.enabled and found.type == gdb.BP_BREAKPOINT]
    table = gdb.execute_mi("-break-list")["BreakpointTable"]
    dprintfs = [str(row["number"]) for row in table if row["type"] == "dprintf" and row["enabled"] == "y"]
    for breakpoint in out:
        breakpoint.enabled = False
    if dprintfs:  # gdb's Python interface does not have them
        gdb.execute("disable " + " ".join(dprintfs))
    try:
        yield
    finally:
        for breakpoint in out:
            breakpoint.enabled = True
        if dprintfs:
            gdb.execute("enable " + " ".join(dprintfs))


def list_reads():
    """Whether the kernel's list of modules can be read and is whole.  It cannot before the
    kernel runs, in a user process, and while vmlinux's symbols are at other addresses."""
    try:
        head = gdb.parse_and_eval("&modules")
        return bool(head["next"]["prev"] == head)
    except gdb.error:
        return False


@functools.cache
def under_kvm():
    return "enabled" in gdb.execute("monitor info kvm", to_string=True)


gdb.events.connection_removed.connect(lambda _event: under_kvm.cache_clear())  # the next guest can differ


def can_follow():
    """Whether gdb can set a breakpoint in the kernel's code.  Under KVM it cannot before the
    kernel has mapped that code, because QEMU writes the breakpoint into the guest's memory.
    gdbtools keeps such a breakpoint off until then."""
    if list_reads() or not under_kvm():
        return True
    gdbtools = getattr(gdb, "_gdbtools_session", None)
    return hasattr(gdbtools, "holds_breakpoints_back") and gdbtools.holds_breakpoints_back()


def listed():
    """The guest's modules by the address of their struct module."""
    unformed = gdb.parse_and_eval("MODULE_STATE_UNFORMED")
    return {
        int(module) & MASK: module
        for module in modules.module_list()
        if module["state"] != unformed and module["sect_attrs"]
    }


class Module:
    """What gdb was told about a module of the guest."""

    def __init__(self, module):
        self.name = module["name"].string()
        self.memory = guest_memory(module)
        self.path = None
        self.objfile = None
        self.sections = []

    def is_current(self, module):
        readable = self.objfile is None or self.objfile.is_valid()
        return readable and self.name == module["name"].string() and self.memory == guest_memory(module)


kernel_stop = symbols.LoadModuleBreakpoint.stop


def stop_at_new_module(breakpoint):
    """Other code can run at this breakpoint while vmlinux's symbols are at other addresses."""
    return list_reads() and kernel_stop(breakpoint)


class RemovedModule(gdb.Breakpoint):
    """Where the kernel starts to free a module."""

    def __init__(self, spec, command):
        super().__init__(spec, internal=True)
        self.silent = True
        self.command = command

    def stop(self):
        if list_reads():
            module = int(gdb.parse_and_eval("mod")) & MASK
            with breakpoints_out():
                self.command.drop(module)
        return False


class ModuleSymbols(symbols.LxSymbols):
    """Read the symbols of the guest's modules, and keep them true to the guest.

    lx-symbols [DIR...]

    A module's file is looked for in DIR, in the tree's EXT_MODULES and in the kernel tree.
    The symbols of a module that the guest removes go with it.  Those of its init code go
    once that code has run.  gdb runs this command by itself at its first prompt, and under
    KVM without gdbtools at the first one in the running kernel.  vmlinux's symbols stay as
    they are."""

    # The kernel's breakpoint on a new module reads all symbol files again for a module that
    # is in this list.  load_module_symbols needs no such list.
    loaded_modules = ()

    def __init__(self, directories):
        self.__doc__ = ModuleSymbols.__doc__
        super().__init__()
        self.directories = directories
        self.known = {}  # by the address of the struct module
        self.free, _ = NOWHERE
        self.free_for_code, _ = NOWHERE_ARM64_CODE
        self.removal = None
        self.following = False
        self.moved = False
        gdb.events.stop.connect(self.on_stop)
        gdb.events.before_prompt.connect(self.at_prompt)
        gdb.events.breakpoint_created.connect(self.on_breakpoint)

    def invoke(self, arg, from_tty):
        if not can_follow():
            raise gdb.GdbError("lx-symbols: under KVM, this works once the kernel has mapped its code")
        self.unfollow()
        self.known = {address: known for address, known in self.known.items() if known.objfile}
        super().invoke(" ".join([*self.directories, arg]), from_tty)
        source_file = self.breakpoint.location.rpartition(":")[0]
        self.removal = RemovedModule(source_file + ":free_module", self)
        self.following = True

    def unfollow(self):
        for breakpoint in (self.breakpoint, self.removal):
            if breakpoint is not None:
                breakpoint.delete()
        self.breakpoint = self.removal = None
        self.following = False

    def load_all_symbols(self):
        self.follow()
        if not hasattr(self, "bpf_debug_objs"):  # lx-symbols -bpf came with Linux 7.0
            return
        for debug_object in self.bpf_debug_objs.values():
            gdb.execute("remove-symbol-file " + debug_object.name, to_string=True)
        self.cleanup_bpf()
        for monitor in (self.bpf_prog_monitor, self.bpf_ksym_monitor):
            if monitor is not None:
                monitor.notify_initial()

    def load_module_symbols(self, module):
        """The kernel's breakpoint calls this for a new module, before its init code runs."""
        with breakpoints_out():
            self.follow()

    def follow(self):
        """Have the symbols of exactly the modules that the guest has now."""
        if list_reads():
            self.match(listed())
            return
        stopped, frame = gdb.selected_thread(), gdb.selected_frame()
        user_mode = IN_USER_MODE[frame.architecture().name()]
        in_user_mode = False
        try:
            for thread in gdb.selected_inferior().threads():
                thread.switch()
                if list_reads():
                    self.match(listed())
                    return
                in_user_mode |= bool(gdb.parse_and_eval(user_mode))
        finally:
            stopped.switch()
            if frame.is_valid():
                frame.select()
        if not in_user_mode:  # no CPU has the kernel mapped: it has not started
            self.match({})
            if not can_follow():
                self.unfollow()

    def match(self, present):
        for address in [address for address in self.known if address not in present]:
            self.drop(address)
        for address, module in present.items():
            known = self.known.get(address)
            if known is None or not known.is_current(module):
                ran_init = known is not None and known.name == module["name"].string()
                self.drop(address, quiet=ran_init)
                self.known[address] = Module(module)
                self.read(self.known[address], module, quiet=ran_init)

    def read(self, known, module, quiet):
        known.path = self._get_module_file(known.name)
        if not known.path and not self.module_files_updated:
            self._update_module_files()
            known.path = self._get_module_file(known.name)
        if known.path:
            result = "loading @%#x: %s" % (known.memory[0][0], known.path)
            try:
                self.place(known, guest_sections(module))
            except (gdb.error, OSError) as problem:
                result = "no symbols for '%s': %s" % (known.name, problem)
        else:
            result = "no module object found for '%s'" % known.name
        if not quiet:
            gdb.write(result + "\n")

    def place(self, known, guest):
        arguments = []
        for name, size, offset, flags in file_sections(known.path):
            start = guest.get(name)
            if start is None or name != PERCPU and not is_in(start, known.memory):
                start = self.nowhere(size, flags & SHF_EXECINSTR)
            elif name == BUILD_ID:
                self.check_build(known, start, size, offset)
            known.sections.append((start, start + size))
            arguments.append("-s %s %#x" % (name, start))
        before = gdb.objfiles()
        gdb.execute('add-symbol-file "%s" %s' % (known.path, " ".join(arguments)), to_string=True)
        (known.objfile,) = [objfile for objfile in gdb.objfiles() if objfile not in before]
        for breakpoint in gdb.breakpoints() or ():
            self.on_breakpoint(breakpoint)

    def nowhere(self, size, is_code):
        """An address for a section that the guest does not have in memory."""
        size = (size // ALIGNED + 1) * ALIGNED
        if is_code and gdb.selected_frame().architecture().name() == "aarch64":
            first, end = NOWHERE_ARM64_CODE
            start = self.free_for_code if self.free_for_code + size <= end else first
            self.free_for_code = start + size
            return start
        self.free += size
        return self.free - size

    def check_build(self, known, start, size, offset):
        with open(known.path, "rb") as f:
            f.seek(offset)
            built = f.read(size)
        if read_memoryview(None, start, size) != built:
            raise gdb.error("the guest loaded another build than " + known.path)

    def drop(self, address, quiet=False):
        known = self.known.pop(address, None)
        if known is None or known.objfile is None or not known.objfile.is_valid():
            return
        if not quiet:
            gdb.write("unloading @%#x: %s\n" % (known.memory[0][0], known.path))
        for place in [place for breakpoint in gdb.breakpoints() or () for place in places(breakpoint)]:
            if is_nowhere(place.address) and is_in(place.address, known.sections):
                place.enabled = True  # gdb would keep the next place disabled as well
        gdb.execute('remove-symbol-file "%s"' % known.objfile.filename, to_string=True)

    def on_stop(self, _event):
        self.moved = True
        if self.following:
            self.follow()
        if "gdb.dap" in sys.modules:  # an editor's session has no prompt
            gdb.post_event(self.at_prompt)

    def at_prompt(self):
        if gdb.selected_thread() is None:  # the guest has ended
            self.match({})
            self.unfollow()
        elif not self.following:
            if can_follow():
                self.invoke("", False)
        elif self.moved or not list_reads():
            self.follow()
        self.moved = False

    def on_breakpoint(self, breakpoint):
        """Disable the place of a breakpoint that is in code the guest no longer has, and say
        so.  Under KVM the guest could not run on with it, because QEMU writes it to memory."""
        gone = [place for place in places(breakpoint) if place.enabled and is_nowhere(place.address)]
        for place in gone:
            place.enabled = False
        if gone:
            gdb.write(
                "breakpoint %d is in init code that the guest has freed: it hits when the module is loaded again\n"
                % breakpoint.number
            )


utils.read_memoryview = read_memoryview
cpus.get_current_cpu = get_current_cpu
symbols.LoadModuleBreakpoint.stop = stop_at_new_module
