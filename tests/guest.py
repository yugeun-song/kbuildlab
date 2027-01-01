#!/usr/bin/env python3
"""Boot a tree with `kbuildlab run --run` on a pseudo-terminal, log in on its
console, run commands there, power it off, and print what each command said.

    guest.py TREE [RUN-OPTION...] [-- COMMAND...]

    KBL_GUEST_TIMEOUT   seconds the whole boot may take (default 900)
    KBL_GUEST_LOGIN     user and password, as USER:PASSWORD (default root:root)
    KBL_GUEST_PREFIX    words put before the kbuildlab command (taskset, nice)
    KBL_GUEST_LOG       file that receives the whole console

Status 0 when the guest reached a shell, every command ended with status 0 and
the guest powered off; the launcher's own lines are part of the output.
"""

import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(here), "lib"))
from drvlive import free_port  # noqa: E402
from guestpty import ANSI, KBL, PANIC, Guest  # noqa: E402,F401


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    commands = []
    if "--" in argv:
        at = argv.index("--")
        argv, commands = argv[:at], argv[at + 1 :]
    # A program that polls the tree's gdb port, as some look for LM Studio at 1234, stops the guest.
    options = ["--port", str(free_port()), *argv[1:]]
    guest = Guest(argv[0], options, float(os.environ.get("KBL_GUEST_TIMEOUT", "900")))
    rc, error = 0, None
    try:
        guest.login()
        for n, command in enumerate(commands):
            status, out = guest.run(n, command)
            print("== %s (status %d)\n%s" % (command, status, out.rstrip("\n")))
            rc = rc or (1 if status else 0)
        if guest.off() != 0:
            rc = rc or 1
            error = "kbuildlab run ended with status %d" % guest.status
    except RuntimeError as e:
        rc, error = 1, str(e)
    finally:
        guest.kill()
        log = os.environ.get("KBL_GUEST_LOG")
        if log:
            with open(log, "w") as f:
                f.write(guest.text)
    if error:
        print("guest.py: %s\n%s" % (error, "\n".join(guest.text.splitlines()[-25:])), file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
