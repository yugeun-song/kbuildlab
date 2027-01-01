#!/usr/bin/env python3
"""Drive a guest that `kbuildlab run --run` boots on a pseudo-terminal: log in on
its console, run commands there and power it off."""

import codecs
import errno
import fcntl
import os
import pty
import re
import select
import signal
import struct
import termios
import time

here = os.path.dirname(os.path.abspath(__file__))
KBL = os.path.join(os.path.dirname(here), "bin", "kbuildlab")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][0-9A-Za-z]|\r")
CUT = re.compile(r"\x1b(?:\[[0-9;?]*|[()])?\Z")
PANIC = re.compile(r"Kernel panic|Unable to mount root|Attempted to kill init")


class Plain:
    """What a terminal is sent without its escape sequences, also where one read ends
    within a sequence or a character and the next goes on with it."""

    def __init__(self):
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.rest = ""

    def feed(self, data):
        text = self.rest + self.decoder.decode(data)
        cut = CUT.search(text)
        self.rest = cut.group() if cut else ""
        return ANSI.sub("", text[: len(text) - len(self.rest)])


class Guest:
    def __init__(self, tree, options, timeout):
        self.deadline = time.monotonic() + timeout
        self.text = ""
        self.plain = Plain()
        self.seen = 0
        prefix = os.environ.get("KBL_GUEST_PREFIX", "").split()
        argv = prefix + [KBL, "run", tree, "--run"] + list(options)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.execvp(argv[0], argv)
        self.status = None
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 250, 0, 0))
        except OSError:
            self.kill()
            raise

    def pump(self, wait):
        ready, _, _ = select.select([self.fd], [], [], wait)
        if not ready:
            return True
        try:
            data = os.read(self.fd, 65536)
        except OSError as e:
            if e.errno != errno.EIO:
                raise
            return False
        if not data:
            return False
        self.text += self.plain.feed(data)
        return True

    def until(self, pattern, what):
        rx = re.compile(pattern)
        while True:
            m = rx.search(self.text, self.seen)
            if m:
                self.seen = m.end()
                return m
            if PANIC.search(self.text, self.seen):
                raise RuntimeError("the kernel panicked before %s" % what)
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("timed out waiting for %s" % what)
            if not self.pump(min(1.0, remaining)):
                raise RuntimeError("the guest ended before %s" % what)

    def send(self, line):
        data = memoryview(line.encode() + b"\n")
        try:
            while data:
                data = data[os.write(self.fd, data) :]
        except OSError as e:
            raise RuntimeError("could not write to the guest console: %s" % e) from e

    def login(self):
        user, _, password = os.environ.get("KBL_GUEST_LOGIN", "root:root").partition(":")
        self.until(r"login: ", "a login prompt")
        self.send(user)
        m = self.until(r"Password: |[#$] $", "a password prompt or a shell")
        if m.group(0).startswith("Password"):
            self.send(password)
            self.until(r"[#$] $", "a shell")

    def run(self, n, command):
        self.send("echo KBL''BEGIN%d; %s; echo KBL''END%d $?" % (n, command, n))
        self.until(r"KBLBEGIN%d\n" % n, "command %d to start" % n)
        start = self.seen
        m = self.until(r"KBLEND%d (\d+)\n" % n, "command %d to end" % n)
        return int(m.group(1)), self.text[start : m.start()]

    def wait(self):
        while True:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                return self.finish(status)
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("timed out waiting for the launcher to exit")
            time.sleep(min(0.05, remaining))

    def finish(self, status):
        os.close(self.fd)
        self.status = os.waitstatus_to_exitcode(status)
        return self.status

    def off(self):
        self.send("poweroff")
        while True:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("timed out waiting for the guest to power off")
            if not self.pump(min(1.0, remaining)):
                return self.wait()

    def kill(self):
        if self.status is not None:
            return
        try:
            os.kill(self.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        end = time.monotonic() + 10
        while True:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.finish(status)
                return
            if time.monotonic() >= end:
                break
            if not self.pump(0.1):
                time.sleep(0.05)
        try:
            os.kill(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        _, status = os.waitpid(self.pid, 0)
        self.finish(status)
