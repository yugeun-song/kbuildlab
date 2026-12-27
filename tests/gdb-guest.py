#!/usr/bin/env python3
"""Hold gdb's symbols to what a guest has in memory.  A module's and U-Boot's symbols must
be there while their code is, and only then.

    gdb-guest.py TREE MODULE FUNCTION [PARAMETER...] [-- RUN-OPTION...]

MODULE is one that TREE builds and FUNCTION is its init function, for example
i2c_stub i2c_stub_init chip_addr=0x1c.  The guest boots, gdb resets it, and MODULE is loaded
and removed after the second boot, without another stop in between.
"""

import os
import pty
import re
import select
import signal
import socket
import subprocess
import sys
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(here), "lib"))
from guestpty import ANSI, KBL, Guest  # noqa: E402

TIMEOUT = float(os.environ.get("KBL_GUEST_TIMEOUT", "900"))
INTERRUPT = b"\x03"
OBJECTS = "python print([o.filename for o in gdb.objfiles()])"
failed = 0


def check(ok, what, detail):
    global failed
    failed += not ok
    print("%s  %s%s" % ("ok  " if ok else "FAIL", what, "" if ok else "\n" + detail), flush=True)


class Gdb:
    """`kbuildlab attach` on a pseudo-terminal, because gdb follows the guest at its prompt."""

    def __init__(self, tree, port):
        self.text = ""
        self.asked = 0
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.execv(KBL, [KBL, "attach", tree, "--port", str(port), "--no-bootbreak"])
        for setting in ("pagination off", "confirm off", "breakpoint pending on"):
            self.ask("set " + setting)

    def send(self, line):
        os.write(self.fd, line.encode() + b"\n")

    def answer(self):
        """What gdb prints until it has a prompt again."""
        self.asked += 1
        self.send('python print("KBL" + "END%d")' % self.asked)
        end = time.monotonic() + TIMEOUT
        while "KBLEND%d" % self.asked not in self.text:
            if time.monotonic() > end:
                raise RuntimeError("gdb gave no prompt:\n" + self.text[-2000:])
            if select.select([self.fd], [], [], 1)[0]:
                self.text += ANSI.sub("", os.read(self.fd, 65536).decode("utf-8", "replace"))
        said, _, self.text = self.text.partition("KBLEND%d" % self.asked)
        return said

    def ask(self, command):
        self.send(command)
        return self.answer()

    def quit(self):
        self.send("detach")
        self.send("quit")
        end = time.monotonic() + 10
        while os.waitpid(self.pid, os.WNOHANG) == (0, 0):
            if time.monotonic() > end:
                os.kill(self.pid, signal.SIGKILL)
            time.sleep(0.1)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def follow(gdb, guest, uboot, module, function, parameters):
    said = gdb.ask("monitor system_reset")
    if uboot:
        said = gdb.ask("fw-symbols")
        check("firmware symbols at its link address" in said, "U-Boot has symbols after a reset", said)
    said = gdb.ask("break " + function)
    check("pending" in said, "a breakpoint in a module that is not loaded waits", said)
    gdb.send("continue")
    guest.login()
    guest.send("modprobe %s" % " ".join([module, *parameters]))
    said = gdb.answer()
    line = gdb.ask("info line *$pc")
    check(re.search(r"<%s(\+\d+)?>" % function, line) is not None, "and hits when the module is loaded", said + line)
    if uboot:
        said = gdb.ask(OBJECTS)
        check("u-boot'" not in said, "U-Boot's symbols are gone in the kernel", said)
    gdb.ask("delete")
    gdb.send("continue")
    guest.until(r"[#$] $", "a shell")
    status, _ = guest.run(1, "rmmod " + module)
    os.write(gdb.fd, INTERRUPT)
    gdb.answer()
    said = gdb.ask(OBJECTS)
    check(status == 0 and ".ko'" not in said, "rmmod takes the module's symbols away", said)


def main(argv):
    options = argv[argv.index("--") + 1 :] if "--" in argv else []
    words = argv[: argv.index("--")] if "--" in argv else argv
    if len(words) < 3:
        print(__doc__.strip())
        return 2
    tree, module, function, *parameters = words
    boot = subprocess.run([KBL, "get", tree, "BOOT"], check=True, capture_output=True, text=True).stdout.strip()
    port = free_port()
    guest = Guest(tree, ["--port", str(port), *options], TIMEOUT)
    gdb = None
    try:
        guest.login()
        gdb = Gdb(tree, port)
        follow(gdb, guest, boot == "uboot", module, function, parameters)
    finally:
        if gdb is not None:
            gdb.quit()
        guest.kill()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
