#!/usr/bin/env python3
"""Attach drgn to a guest at each stage.  `kbuildlab drgn` must read the kernel when one is
up, also one that hands QEMU no VMCOREINFO, and must not take the dead kernel that a reset
leaves in RAM for a running one.

    drgn-guest.py TREE [RUN-OPTION...]

For example: drgn-guest.py v7.3-arm64 --board imx8mp-evk

The guest is driven as tests/guest.py drives it, and the same environment variables apply.
"""

import os
import subprocess
import sys
import tempfile
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(here), "lib"))
from drvlive import free_port  # noqa: E402
from guestpty import KBL, Guest  # noqa: E402
import qmp  # noqa: E402

TIMEOUT = float(os.environ.get("KBL_GUEST_TIMEOUT", "900"))
REPLY_TIMEOUT = 10.0
SCRIPT = """
import drgn
from drgn.helpers.linux.pid import find_task
from drgn.helpers.linux.printk import get_dmesg
if prog.flags & drgn.ProgramFlags.IS_LINUX_KERNEL:
    print("release", prog["UTS_RELEASE"].string_().decode())
    print("PID 2", find_task(prog, 2).comm.string_().decode())
    print("log", len(get_dmesg(prog).splitlines()) > 10)
"""
READ = "release %s\nPID 2 kthreadd\nlog True\n"
failed = 0


def check(ok, what, detail):
    global failed
    failed += not ok
    print("%s  %s%s" % ("ok  " if ok else "FAIL", what, "" if ok else "\n" + detail), flush=True)


class Drgn:
    """`kbuildlab drgn` with SCRIPT.  The guest's console is read meanwhile, because QEMU
    stops when it cannot write there."""

    def __init__(self, tree, guest, port, directory, *options):
        self.guest = guest
        script = os.path.join(directory, "script.py")
        with open(script, "w") as f:
            f.write(SCRIPT)
        argv = [KBL, "drgn", tree, "--qmp-port", str(port), *options, "--", "-q", script]
        self.output = os.path.join(directory, "output")
        with open(self.output, "w") as f:
            self.process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)

    def said(self, until=None):
        while True:
            ended = self.process.poll() is not None
            with open(self.output) as f:
                text = f.read()
            if ended or (until and until in text):
                return text
            if time.monotonic() > self.guest.deadline:
                self.process.kill()
                raise RuntimeError("timed out waiting for drgn, which said:\n" + text)
            self.guest.pump(0.1)


def ask(port, *commands):
    deadline = qmp.deadline_after(REPLY_TIMEOUT)
    with qmp.Monitor(("127.0.0.1", port), deadline) as monitor:
        for command in commands:
            monitor.ask(command, deadline)


def attach_at_each_stage(tree, guest, port, directory):
    guest.login()
    read = READ % guest.run(1, "uname -r")[1].strip()
    text = Drgn(tree, guest, port, directory).said()
    check(read in text, "reads the running kernel", text)
    text = Drgn(tree, guest, port, directory, "--tcp").said()
    check(read in text, "and over TCP", text)

    ask(port, "stop", "system_reset")
    text = Drgn(tree, guest, port, directory).said()
    check("has no kernel to read" in text and "release" not in text, "finds no kernel after a reset", text)

    waiting = Drgn(tree, guest, port, directory, "--wait")
    waiting.said(until="waiting")
    ask(port, "cont")
    text = waiting.said()
    check("waiting" in text and read in text, "--wait attaches when the kernel is up", text)


def main(argv):
    if not argv or argv[0].startswith("-"):
        print(__doc__.strip())
        return 2
    tree, *options = argv
    port = free_port()
    # Not the tree's gdb port: a program that polls it, as some look for LM Studio at 1234, stops the guest.
    guest = Guest(tree, ["--qmp-port", str(port), "--port", str(free_port()), *options], TIMEOUT)
    try:
        with tempfile.TemporaryDirectory() as directory:
            attach_at_each_stage(tree, guest, port, directory)
    finally:
        guest.kill()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
