#!/usr/bin/env python3
"""Type at real shells and press Tab: what completions/ inserts and lists in bash
and zsh, and in fish where it is installed.  The registry is a temporary one, and
a stand-in for kbuildlab answers __complete with the real one and prints the
arguments of any other call, so nothing is built, booted or written."""

import os
import pty
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time

here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.dirname(here)
ARM, X86 = "a" * 16, "c" * 16
failed = 0
checked = 0


def check(ok, what):
    global failed, checked
    checked += 1
    if not ok:
        failed += 1
        print("FAIL " + what)


class Shell:
    """An interactive shell on a terminal of its own."""

    START = {
        "bash": (["bash", "--norc", "--noprofile", "-i"], "PS1='@@ '; bind 'set bell-style none'; . %s\n"),
        "zsh": (
            ["zsh", "-f", "-i"],
            "PS1='@@ '; unsetopt beep zle_bracketed_paste; fpath=(%s $fpath); autoload -Uz compinit; compinit -u -D\n",
        ),
        "fish": (["fish", "--no-config", "-i"], "function fish_prompt; echo -n '@@ '; end; source %s\n"),
    }

    def __init__(self, name, env, cwd, asked):
        self.name, self.asked = name, asked
        argv, setup = self.START[name]
        script = {"bash": "kbuildlab.bash", "zsh": "", "fish": "kbuildlab.fish"}[name]
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(cwd)
            os.execvpe(argv[0], argv, env)
        subprocess.run(["stty", "-F", "/proc/self/fd/0", "cols", "150", "rows", "60"], stdin=self.fd, check=True)
        self.read(1.0)
        self.send(setup % os.path.join(repo, "completions", script).rstrip("/"))
        self.send("kbuildlab ready\n")
        self.shows(r"ARGS <ready>")
        self.read(0.5)

    def send(self, text):
        os.write(self.fd, text.encode())

    def read(self, quiet, limit=15.0):
        """What the terminal shows until it has been quiet for so long."""
        out, end = b"", time.time() + limit
        while time.time() < end and select.select([self.fd], [], [], quiet)[0]:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                break
            if b"\x1b[c" in data or b"\x1b[0c" in data:
                self.send("\x1b[?62;c")
            out += data
        text = re.sub(
            r"\x1b(?:\[[0-9;?>=]*[A-Za-z]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[()][A-Z0-9]|[=>])",
            "",
            out.decode(errors="replace"),
        )
        return text.replace("\r", "")

    def shows(self, pattern, limit=30.0):
        """What the terminal shows until the pattern is there."""
        text, end = "", time.time() + limit
        while time.time() < end and not re.search(pattern, text):
            text += self.read(0.1)
        return text

    def answers(self):
        """How often kbuildlab was asked, and how often it has answered."""
        with open(self.asked) as f:
            said = f.read()
        return said.count("?"), said.count("!")

    def tab(self, line, tabs=1):
        """The arguments the line has once completed, and what was listed."""
        self.send("\x15" + line)
        self.read(0.2)
        shown = ""
        for n in range(tabs):
            before, began = self.answers()[0], time.time()
            self.send("\t")
            # The shell asks at the first Tab, and may list what it knows at the second.
            asked, answered = before, 0
            while time.time() < began + (3 if n and asked == before else 30):
                asked, answered = self.answers()
                if asked > before and answered == asked:
                    break
                shown += self.read(0.1)
            shown += self.read(0.4)
        self.send("\n")
        ran = self.shows(r"ARGS.*\n")
        m = re.search(r"ARGS((?: <[^>]*>)*)", ran)
        return re.findall(r"<([^>]*)>", m.group(1)) if m else None, shown

    def close(self):
        os.close(self.fd)
        os.waitpid(self.pid, 0)


def main():
    with tempfile.TemporaryDirectory(prefix="kbl-tab-") as root:
        for tid, arch, name in ((ARM, "arm64", "arm-tree"), (X86, "x86_64", "pc-tree")):
            d = os.path.join(root, "config", "kbuildlab", "trees", tid)
            os.makedirs(d)
            os.makedirs(os.path.join(root, "src", tid))
            with open(os.path.join(d, "tree.conf"), "w") as f:
                f.write("ARCH=%s\nSRC=%s/src/%s\nNAME=%s\nBOOT=direct\n" % (arch, root, tid, name))
        os.makedirs(os.path.join(root, "bin"))
        os.makedirs(os.path.join(root, "cwd", "onlydir", "inner"))
        open(os.path.join(root, "cwd", "piece.config"), "w").close()
        stub, asked = os.path.join(root, "bin", "kbuildlab"), os.path.join(root, "asked")
        open(asked, "w").close()
        with open(stub, "w") as f:
            f.write(
                '#!/bin/bash\nif [[ "$1" == __complete ]]; then\n'
                '    printf "?" >>"%s"; "%s/bin/kbuildlab" "$@"; printf "!" >>"%s"; exit\nfi\n'
                "printf 'ARGS'; printf ' <%%s>' \"$@\"; echo\n" % (asked, repo, asked)
            )
        os.chmod(stub, 0o755)
        env = dict(
            os.environ,
            PATH="%s:%s" % (os.path.join(root, "bin"), os.environ["PATH"]),
            HOME=root,
            XDG_CONFIG_HOME=os.path.join(root, "config"),
            XDG_DATA_HOME=os.path.join(root, "data"),
            XDG_CACHE_HOME=os.path.join(root, "cache"),
            TERM="xterm",
            HISTFILE="",
        )
        ran = []
        for name in ("bash", "zsh", "fish"):
            if not shutil.which(name):
                continue
            ran.append(name)
            sh = Shell(name, env, os.path.join(root, "cwd"), asked)
            for line, want in (
                ("kbuildlab doc", ["doctor"]),
                ("kbuildlab build arm", ["build", "arm-tree"]),
                ("kbuildlab set arm-tree BOOT=ub", ["set", "arm-tree", "BOOT=uboot"]),
                ("kbuildlab set arm-tree STORAG", ["set", "arm-tree", "STORAGE="]),
                ("kbuildlab set arm-tree STORAGE=nv", ["set", "arm-tree", "STORAGE=nvme"]),
                ("kbuildlab set arm-tree DT_DIR=only", ["set", "arm-tree", "DT_DIR=onlydir/"]),
                ("kbuildlab config arm-tree --fragment pie", ["config", "arm-tree", "--fragment", "piece.config"]),
                ("kbuildlab config arm-tree --preset-version 7.", None),
                ("kbuildlab run arm-tree --kv", ["run", "arm-tree", "--kv"]),
                ("kbuildlab run pc-tree --kv", ["run", "pc-tree", "--kvm"]),
                ("kbuildlab containers cl", ["containers", "clean"]),
            ):
                got, shown = sh.tab(line)
                if want is None:
                    check(got and got[-1].startswith("7."), "%s: %s<Tab>: %r" % (name, line, got))
                else:
                    # zsh takes the slash after a directory back when the line ends there.
                    got = [w.rstrip("/") for w in got or []]
                    check(
                        got == [w.rstrip("/") for w in want],
                        "%s: %s<Tab> gives %r, not %r (%r)" % (name, line, got, want, shown[-300:]),
                    )
            listed = {
                "kbuildlab set arm-tree BOOT=": ("uboot", "boot kernel through U-Boot firmware"),
                "kbuildlab drivers ": ("scan", "record bindings"),
                "kbuildlab containers ": ("clean", "remove stopped kbuildlab containers"),
            }
            for line, words in listed.items():
                _, shown = sh.tab(line, 2)
                check(
                    all(w in shown for w in words), "%s: %s<Tab><Tab> lists %r: %r" % (name, line, words, shown[-600:])
                )
            if name != "fish":  # fish shows no text that is not a candidate
                for line, words in (
                    ("kbuildlab buidl ", "did you mean build?"),
                    ("kbuildlab attach arm", "no live guest"),
                    ("kbuildlab doctor ", "takes nothing more"),
                    ("kbuildlab rm zzz", "nothing here starts with 'zzz'"),
                ):
                    got, shown = sh.tab(line, 2)
                    check(words in shown, "%s: %s<Tab><Tab> says %r: %r" % (name, line, words, shown[-400:]))
                    check(got == line.split()[1:], "%s: a message is not inserted: %r" % (name, got))
            sh.close()
    print("%d checks in %s, %s" % (checked, ", ".join(ran), "all hold" if not failed else "%d failed" % failed))
    return 1 if failed or not ran else 0


if __name__ == "__main__":
    sys.exit(main())
