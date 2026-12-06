#!/usr/bin/env python3
"""Hold `kbuildlab rm` and `kbuildlab prune` to what they delete, and the
commands that read a source to their message when it is gone.  `rm --purge`
leaves nothing of the tree behind: its registry entry, lab record, data, clangd
database and config block, tag view, kmx index, source, and the directory that
held the source when that is empty and inside the workspace.  Runs against a
registry of its own in a temporary directory, with a stand-in kmx; nothing is
built, booted or fetched."""

import os
import re
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.dirname(here)
KBL = os.path.join(repo, "bin", "kbuildlab")
SHELL_ERROR = re.compile(
    r"unbound variable|syntax error|command not found|bad substitution|"
    r"No such file or directory|ambiguous redirect|integer expression|Traceback"
)
FAKE_KMX = """#!/bin/sh
case "$1" in
    inspect) grep -qxF "$2" "$KMX_TEST_INDEXED" ;;
    rm)
        echo "rm $2" >>"$KMX_TEST_LOG"
        grep -vxF "$2" "$KMX_TEST_INDEXED" >"$KMX_TEST_INDEXED.new"
        mv "$KMX_TEST_INDEXED.new" "$KMX_TEST_INDEXED"
        ;;
esac
"""

failed = 0
checked = 0


def check(what, ok, detail=""):
    global failed, checked
    checked += 1
    if not ok:
        failed += 1
        print("FAIL %s%s" % (what, ("\n     " + detail.strip().replace("\n", "\n     ")[:600]) if detail else ""))


def run(env, *args):
    r = subprocess.run([KBL, *args], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
    return r.returncode, re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", r.stdout + r.stderr)


def expect(env, args, status, *words):
    rc, out = run(env, *args)
    why = []
    if (rc == 0) != (status == 0):
        why.append("status %d" % rc)
    why += ["no %r" % w for w in words if w not in out]
    m = SHELL_ERROR.search(out)
    if m:
        why.append("a shell error (%s)" % m.group(0))
    check("kbuildlab %s: %s" % (" ".join(args), ", ".join(why)), not why, out)
    return out


class Lab:
    """One registry, workspace and cache in a temporary directory."""

    def __init__(self, root):
        self.root = root
        self.ws = os.path.join(root, "ws")
        self.kmx_log = os.path.join(root, "kmx.log")
        self.indexed = os.path.join(root, "kmx.indexed")
        bindir = os.path.join(root, "bin")
        for d in (self.ws, bindir, os.path.join(root, "lab", "trees")):
            os.makedirs(d)
        kmx = os.path.join(bindir, "kmx")
        with open(kmx, "w") as f:
            f.write(FAKE_KMX)
        os.chmod(kmx, 0o755)
        open(self.indexed, "w").close()
        open(self.kmx_log, "w").close()
        self.env = dict(
            os.environ,
            PATH=bindir + os.pathsep + os.environ["PATH"],
            XDG_CONFIG_HOME=self.path("config"),
            XDG_DATA_HOME=self.path("data"),
            XDG_CACHE_HOME=self.path("cache"),
            KBL_STATE_DIR=root,
            KBL_LAB=self.path("lab"),
            KBL_WORKSPACE=self.ws,
            KMX_TEST_LOG=self.kmx_log,
            KMX_TEST_INDEXED=self.indexed,
            NO_COLOR="1",
        )

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def tree(self, tid, src):
        """Register a made-up arm64 kernel source at SRC with everything kbuildlab
        keeps for a tree it has built and indexed."""
        os.makedirs(os.path.join(src, "arch", "arm64"))
        open(os.path.join(src, "Kbuild"), "w").close()
        with open(os.path.join(src, "Makefile"), "w") as f:
            f.write("VERSION = 6\nPATCHLEVEL = 18\nSUBLEVEL = 0\n")
        with open(os.path.join(src, ".config"), "w") as f:
            f.write("CONFIG_ARM64=y\n")
        reg = self.path("config", "kbuildlab", "trees", tid)
        os.makedirs(reg)
        with open(os.path.join(reg, "tree.conf"), "w") as f:
            f.write("ARCH=arm64\nSRC=%s\nVERSION=v6.18\nKERNEL_IMAGE_REL=arch/arm64/boot/Image\n" % src)
        for d in (
            self.path("lab", "trees", tid),
            self.path("data", "kbuildlab", "trees", tid, "disk-images"),
            self.path("cache", "kbuildlab", "clangd", tid),
            self.path("cache", "kbuildlab", "view", tid),
            self.path("config", "clangd"),
        ):
            os.makedirs(d, exist_ok=True)
        with open(self.path("lab", "trees", tid, "tree.conf"), "w") as f:
            f.write("ARCH=arm64\n")
        with open(self.path("config", "clangd", "config.yaml"), "a") as f:
            f.write(
                "---\n# >>> kbuildlab clangd: %s >>>\n# %s\nIf:\n  PathMatch: %s/.*\nCompileFlags:\n"
                "  CompilationDatabase: %s\n# <<< kbuildlab clangd: %s <<<\n"
                % (tid, tid, src, self.path("cache", "kbuildlab", "clangd", tid), tid)
            )
        with open(self.indexed, "a") as f:
            f.write(src + "\n")

    def left(self, tid, src):
        """What of a tree is still there, by name."""
        have = {
            "registry entry": self.path("config", "kbuildlab", "trees", tid),
            "lab record": self.path("lab", "trees", tid),
            "data": self.path("data", "kbuildlab", "trees", tid),
            "clangd database": self.path("cache", "kbuildlab", "clangd", tid),
            "tag view": self.path("cache", "kbuildlab", "view", tid),
            "source": src,
        }
        out = {k for k, p in have.items() if os.path.exists(p)}
        conf = self.path("config", "clangd", "config.yaml")
        if os.path.exists(conf):
            with open(conf) as f:
                if tid in f.read():
                    out.add("clangd config block")
        with open(self.indexed) as f:
            if src in f.read().split("\n"):
                out.add("kmx index")
        return out

    def kmx_removed(self):
        with open(self.kmx_log) as f:
            return f.read().split("\n")


def scenario(test):
    root = tempfile.mkdtemp()
    try:
        test(Lab(root))
    finally:
        shutil.rmtree(root)


def gone_source(lab):
    tid = "a" * 16
    src = os.path.join(lab.ws, "gone", "kernel")
    lab.tree(tid, src)
    shutil.rmtree(src)
    for args in (["build"], ["run"], ["tags"], ["drivers", "why", "FOO"]):
        expect(lab.env, [*args, tid[:12]], 1, "the source of %s is gone" % tid[:12], "kbuildlab sync", "kbuildlab rm")


def purge(lab):
    tid = "b" * 16
    src = os.path.join(lab.ws, "v6.18-x86_64", "kernel")
    lab.tree(tid, src)
    expect(lab.env, ["rm", tid[:12], "--purge", "--yes"], 0, "deleted its lab record", "deleted the empty")
    left = lab.left(tid, src)
    check("rm --purge leaves nothing of the tree: %s left" % sorted(left), not left)
    check("rm --purge deletes the emptied directory that held the source", not os.path.exists(os.path.dirname(src)))
    check("rm --purge keeps the workspace", os.path.isdir(lab.ws))
    check("rm --purge asks kmx to drop the index", "rm " + src in lab.kmx_removed())


def purge_keeps_busy_parent(lab):
    tid = "c" * 16
    src = os.path.join(lab.ws, "v6.18-arm64", "kernel")
    lab.tree(tid, src)
    os.makedirs(os.path.join(lab.ws, "v6.18-arm64", "dt"))
    expect(lab.env, ["rm", tid[:12], "--purge", "--yes"], 0)
    check("rm --purge keeps a directory that holds more than the source", os.path.isdir(os.path.dirname(src)))


def purge_outside_workspace(lab):
    tid = "d" * 16
    src = lab.path("elsewhere", "linux", "kernel")
    lab.tree(tid, src)
    expect(lab.env, ["rm", tid[:12], "--purge", "--yes"], 0)
    check("rm --purge keeps an empty directory outside the workspace", os.path.isdir(os.path.dirname(src)))


def unregister(lab):
    tid = "e" * 16
    src = os.path.join(lab.ws, "keep", "kernel")
    lab.tree(tid, src)
    expect(lab.env, ["rm", tid[:12]], 0, "deleted its lab record", "kept")
    left = lab.left(tid, src)
    want = {"data", "clangd database", "tag view", "clangd config block", "kmx index", "source"}
    check("rm without --purge drops the registry entry and lab record only: %s left" % sorted(left), left == want)


def prune(lab):
    tid = "f" * 16
    src = os.path.join(lab.ws, "lost", "kernel")
    lab.tree(tid, src)
    shutil.rmtree(src)
    expect(lab.env, ["prune", "--yes"], 0, "is gone", "unregistered", "init --restore")
    left = lab.left(tid, src)
    check("prune drops the indexes and keeps the lab record: %s left" % sorted(left), left == {"lab record", "data"})


def kmx_off(lab):
    tid = "0" * 15 + "1"
    src = os.path.join(lab.ws, "nokmx", "kernel")
    lab.tree(tid, src)
    env = dict(lab.env, KBL_KMX="0")
    expect(env, ["rm", tid[:12], "--purge", "--yes"], 0)
    check("rm --purge with KBL_KMX=0 leaves the kmx index alone", "rm " + src not in lab.kmx_removed())


def main():
    for test in (gone_source, purge, purge_keeps_busy_parent, purge_outside_workspace, unregister, prune, kmx_off):
        scenario(test)
    print("%d checks, %s" % (checked, "%d failed" % failed if failed else "all hold"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
