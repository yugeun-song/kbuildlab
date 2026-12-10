"""Start pwndbg's LLDB mode with LLDB commands to run first.

pwndbg-lldb takes a target file or a process to attach to, and no commands, so
it cannot be told `gdb-remote HOST:PORT` for a QEMU guest.  This runs the same
launch() as pwndbg-lldb, with the commands given as arguments, and then
pwndbg's prompt, as pwndbg-lldb's own main() does.  run-gdb.sh checks that
these pwndbg names exist before it runs this, and runs plain lldb when not.
"""

import sys

from pwndbginit.pwndbg_lldb import launch, prepend_venv_bin_to_path


def driver(commands):
    async def drive(controller):
        from pwndbg.dbg_mod.lldb.repl import UserCancelledError

        for line in commands:
            await controller.execute(line)
        while True:
            try:
                await controller.interactive()
            except UserCancelledError:
                print("^C")

    return drive


def main():
    commands = sys.argv[1:]
    # pwndbg's command parsers expect sys.argv as pwndbg-lldb leaves it: its own
    # name and no arguments.  Anything else fails pwndbg's parser checks.
    sys.argv = ["pwndbg-lldb"]
    prepend_venv_bin_to_path()
    launch(driver(commands))


if __name__ == "__main__":
    main()
