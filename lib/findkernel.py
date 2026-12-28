#!/usr/bin/env python3
"""Find the running kernel in a guest's memory, through QEMU's monitor.

    findkernel.py [--qmp SOCKET] [--qmp-port N] --vmlinux FILE [--running]

The kernel is known by the build ID of vmlinux.  Its init_mm.pgd holds the address of its page
tables as the running kernel knows it, and that gives the KASLR slide.  Nothing runs in the
guest and nothing stops it.  A monitor serves one client at a time, so the TCP one on
127.0.0.1 is asked when the socket's is taken.

Prints the kernel's VMCOREINFO, by which drgn knows a kernel.  Since Linux 4.17 a kernel hands
this note to QEMU through fw_cfg, once its drivers start.  A board without fw_cfg, an older
kernel, and a kernel that still starts do not.  What drgn reads and the kernel's own note does
not state is added.

Exit status 0 with the note on standard output.  Exit status 1 with the reason there when no
kernel of vmlinux is up in the guest or, with --running, when it has started no process yet.
"""

import argparse
import os
import re
import runpy
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import qmp  # noqa: E402

try:
    import drgn
except ImportError:
    print("? %-12s python's drgn module is not installed, so no running kernel is read" % "running")
    sys.exit(2)

PAGE = 4096
TRIES = 20
PAUSE = 0.05
GREETING_TIMEOUT = 3.0
REPLY_TIMEOUT = 10.0
# The kernels map their image in blocks of this size, so it lies in RAM as it was linked.
IMAGE_ALIGN = 2 << 20
BANNER_LIMIT = 512
NOTE_LIMIT = 4096  # VMCOREINFO_BYTES
PAGE_TABLES = ("swapper_pg_dir", "init_top_pgt", "init_level4_pgt")
X86_IMAGE_MAP = 0xFFFFFFFF80000000  # __START_KERNEL_map
ARM64, RISCV64, X86_64 = drgn.Architecture.AARCH64, drgn.Architecture.RISCV64, drgn.Architecture.X86_64
USER_MODE = {ARM64: r"\bEL0t\b", RISCV64: r"\bpriv\s+U\b", X86_64: r"\bCPL=3\b"}


class Unread(Exception):
    pass


class Memory:
    """A guest's memory by physical address.  A page keeps what it held when it was first read."""

    def __init__(self, endpoints, scratch):
        self.scratch = scratch
        self.pages = {}
        why = "none is recorded"
        for endpoint in endpoints:
            try:
                self.monitor = qmp.Monitor(endpoint, qmp.deadline_after(GREETING_TIMEOUT))
            except (OSError, ValueError) as e:
                why = str(e)
            else:
                self.ram = self.find_ram()
                return
        raise Unread("its monitor does not answer: %s" % why)

    def close(self):
        self.monitor.close()
        try:
            os.unlink(self.scratch)
        except OSError:
            pass

    def ask(self, name, **arguments):
        return self.monitor.ask(name, qmp.deadline_after(REPLY_TIMEOUT), **arguments)

    def hmp(self, command):
        return self.ask("human-monitor-command", **{"command-line": command})

    def find_ram(self):
        views = self.hmp("info mtree -f").split("FlatView #")
        system = next((view for view in views if '\n AS "memory"' in view), "")
        found = re.findall(r"^\s+([0-9a-f]+)-([0-9a-f]+) \(prio \d+, ram\)", system, re.MULTILINE)
        return sorted({(int(first, 16), int(last, 16) + 1) for first, last in found})

    def saved(self, command, address, count, **arguments):
        self.ask(command, val=address, size=count, filename=self.scratch, **arguments)
        with open(self.scratch, "rb") as f:
            data = f.read()
        if len(data) != count:
            raise drgn.FaultError("qemu read %d of %d bytes" % (len(data), count), address)
        return data

    def read(self, address, count, offset=0, physical=True):
        out = bytearray()
        while len(out) < count:
            base, skip = (address + len(out)) // PAGE * PAGE, (address + len(out)) % PAGE
            if base not in self.pages:
                self.pages[base] = self.saved("pmemsave", base, PAGE)
            out += self.pages[base][skip : skip + count - len(out)]
        return bytes(out)


class Vmlinux:
    def __init__(self, path):
        self.prog = drgn.Program()
        made = self.prog.extra_module("vmlinux", create=True)
        module = made[0] if isinstance(made, tuple) else made
        module.try_file(path, force=True)
        if not module.build_id:
            raise Unread("%s carries no build ID to know its kernel by" % path)
        self.build_id = module.build_id
        self.start = self.label("_text")

    def label(self, *names):
        for name in names:
            try:
                return self.prog.symbol(name).address
            except LookupError:
                continue
        raise LookupError("vmlinux has no %s" % " or ".join(names))

    def variable(self, name):
        return self.prog[name].address_


def images(memory, vmlinux):
    """Where in RAM an image with vmlinux's build ID begins.  A boot loader can leave a copy."""
    notes, end_of_notes = (vmlinux.label(name) - vmlinux.start for name in ("__start_notes", "__stop_notes"))
    for start, end in memory.ram:
        for base in range(start - start % IMAGE_ALIGN + vmlinux.start % IMAGE_ALIGN, end, IMAGE_ALIGN):
            if base < start or base + end_of_notes > end:
                continue
            if vmlinux.build_id in memory.saved("pmemsave", base + notes, end_of_notes - notes):
                yield base


def layouts(arch, distance):
    """The page size and the lines that say how to walk the page tables, for each layout that a
    kernel of ARCH can have.  DISTANCE is its image's virtual address less the physical one."""
    if arch == ARM64:
        for page in (4096, 16384, 65536):
            for bits in (52, 48, 47, 42, 39, 36):
                yield page, "NUMBER(VA_BITS)=%d\nNUMBER(kimage_voffset)=%#x\n" % (bits, distance)
    elif arch == RISCV64:
        for bits in (57, 48, 39):
            yield PAGE, "NUMBER(VA_BITS)=%d\nNUMBER(va_kernel_pa_offset)=%#x\n" % (bits, distance)
    else:
        for five_levels in (1, 0):
            lines = "NUMBER(pgtable_l5_enabled)=%d\nNUMBER(phys_base)=%d\n"
            yield PAGE, lines % (five_levels, X86_IMAGE_MAP - distance)


def program(memory, platform, note):
    """The guest as drgn sees it with this note, or None when the note makes no sense."""
    prog = drgn.Program(platform)
    for start, end in memory.ram:
        prog.add_memory_segment(start, end - start, memory.read, True)
    try:
        prog.set_linux_kernel_custom(note, True)
    except ValueError:
        return None
    if platform.arch == RISCV64:
        runpy.run_path(os.path.join(HERE, "drgn-riscv64.py"))["drgn_prog_set"](prog)
    return prog


def in_use(memory, arch, address, text):
    """Does a CPU run on this kernel's page tables?  A reset leaves the last kernel in RAM.  A
    CPU in user mode may not read the kernel, but only a kernel that runs puts one there.  One
    in the firmware for a moment reads nothing, so each is asked again."""
    for attempt in range(TRIES):
        if attempt:
            time.sleep(PAUSE)
        if re.search(USER_MODE[arch], memory.hmp("info registers -a")):
            return True
        for cpu in memory.ask("query-cpus-fast"):
            try:
                if memory.saved("memsave", address, len(text), **{"cpu-index": cpu["cpu-index"]}) == text:
                    return True
            except (qmp.CommandError, drgn.FaultError):
                continue
    return False


def made_notes(memory, vmlinux):
    """A note for each image and each layout of its page tables, with the address and the text
    of the kernel's banner, which only the right one reads."""
    pgd = vmlinux.variable("init_mm") + drgn.offsetof(vmlinux.prog.type("struct mm_struct"), "pgd")
    tables, banner = vmlinux.label(*PAGE_TABLES), vmlinux.variable("linux_banner")
    sections = vmlinux.prog["mem_section"].type_
    for base in images(memory, vmlinux):
        slide = int.from_bytes(memory.read(base + pgd - vmlinux.start, 8), "little") - tables
        if slide < 0:
            continue
        text = memory.read(base + banner - vmlinux.start, BANNER_LIMIT).split(b"\0")[0]
        note = "OSRELEASE=%s\nBUILD-ID=%s\n" % (text.split()[2].decode(), vmlinux.build_id.hex())
        note += "SYMBOL(swapper_pg_dir)=%x\nKERNELOFFSET=%x\n" % (tables + slide, slide)
        if sections.kind == drgn.TypeKind.ARRAY:
            note += "LENGTH(mem_section)=%d\n" % sections.length
        for page, layout in layouts(vmlinux.prog.platform.arch, vmlinux.start + slide - base):
            yield note + "PAGESIZE=%d\n" % page + layout, banner + slide, text


def completed(prog, made):
    """The kernel's own note, with those lines of the one made here that it does not state."""
    try:
        at, size = int(prog["vmcoreinfo_data"]), int(prog["vmcoreinfo_size"])
    except LookupError:
        return made
    if not at or not 0 < size <= NOTE_LIMIT:
        return made
    own = prog.read(at, size).decode()
    stated = {line.split("=")[0] for line in own.splitlines()}
    return own + "".join(line + "\n" for line in made.splitlines() if line.split("=")[0] not in stated)


def find(memory, path):
    """The running kernel of the vmlinux at PATH: a drgn program with its symbols, and its note."""
    vmlinux = Vmlinux(path)
    platform = vmlinux.prog.platform
    for made, address, text in made_notes(memory, vmlinux):
        prog = program(memory, platform, made)
        try:
            if prog is None or prog.read(address, len(text)) != text:
                continue
        except drgn.FaultError:
            continue
        if not in_use(memory, platform.arch, address, text):
            break
        prog.load_debug_info([path])
        note = completed(prog, made)
        prog = program(memory, platform, note)
        prog.load_debug_info([path])
        return prog, note
    raise Unread("no kernel of %s is up in it" % path)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--qmp")
    ap.add_argument("--qmp-port", type=int)
    ap.add_argument("--vmlinux", required=True)
    ap.add_argument("--running", action="store_true")
    args = ap.parse_args(argv)
    endpoints = [args.qmp] if args.qmp else []
    if args.qmp_port:
        endpoints.append(("127.0.0.1", args.qmp_port))
    with tempfile.TemporaryDirectory(prefix="kbl-findkernel-") as scratch:
        try:
            memory = Memory(endpoints, os.path.join(scratch, "memory"))
            try:
                prog, note = find(memory, args.vmlinux)
                if args.running and int(prog["system_state"]) < int(prog.constant("SYSTEM_RUNNING")):
                    raise Unread("its kernel has started no process yet")
            finally:
                memory.close()
        except (Unread, OSError, ValueError, LookupError, drgn.FaultError) as e:
            print(e)
            return 1
    print(note, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
