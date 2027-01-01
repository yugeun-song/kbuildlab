#!/usr/bin/env python3
"""Hold a tree's NAME to what README.md ("Trees") says: two trees of one kernel
version and commit differ in `trees` by NAME and by the hash of their .config,
a NAME names its tree wherever an ID does (never for rm and mv), and a NAME
that is no name or that two trees share is refused or flagged.  `trees` also
shows in CC the compiler each .config was made with.  Runs against a registry
of its own in a temporary directory, with kmx off; nothing is built, booted or
fetched."""

import json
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
    r"ambiguous redirect|integer expression|Traceback"
)
A, B, C, D, E = "a" * 16, "b" * 16, "c" * 16, "d" * 16, "e" * 16

failed = 0
checked = 0


def run(env, *args):
    r = subprocess.run([KBL, *args], env=env, capture_output=True, text=True, timeout=120)
    return r.returncode, re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", r.stdout + r.stderr)


def expect(env, args, status, *words, absent=()):
    global failed, checked
    checked += 1
    rc, out = run(env, *args)
    why = []
    if (rc == 0) != (status == 0):
        why.append("status %d" % rc)
    why += ["no %r" % w for w in words if w not in out]
    why += ["%r" % w for w in absent if w in out]
    m = SHELL_ERROR.search(out)
    if m:
        why.append("a shell error (%s)" % m.group(0))
    if why:
        failed += 1
        print(
            "FAIL kbuildlab %s: %s\n     %s"
            % (" ".join(args), ", ".join(why), out.strip().replace("\n", "\n     ")[:800])
        )
    return out


def tree(root, tid, config):
    """A registered arm64 tree whose source looks like kernel 7.4.0-rc5 with this .config."""
    d = os.path.join(root, "config", "kbuildlab", "trees", tid)
    src = os.path.join(root, "src", tid)
    os.makedirs(d)
    os.makedirs(os.path.join(src, "arch"))
    with open(os.path.join(src, "Makefile"), "w") as f:
        f.write("VERSION = 7\nPATCHLEVEL = 4\nSUBLEVEL = 0\nEXTRAVERSION = -rc5\n")
    with open(os.path.join(src, ".config"), "w") as f:
        f.write(config)
    with open(os.path.join(d, "tree.conf"), "w") as f:
        f.write("ARCH=arm64\nSRC=%s\nVERSION=master\nUPSTREAM=mainline\n" % src)
    return d


def row(listing, label):
    for line in listing.splitlines():
        if line.startswith(label):
            return line.split()
    return []


def check(what, ok, detail=""):
    global failed, checked
    checked += 1
    if not ok:
        failed += 1
        print("FAIL %s%s" % (what, ("\n     " + detail.replace("\n", "\n     ")) if detail else ""))


def main():
    with tempfile.TemporaryDirectory() as root:
        env = dict(
            os.environ,
            XDG_CONFIG_HOME=os.path.join(root, "config"),
            XDG_DATA_HOME=os.path.join(root, "data"),
            KBL_STATE_DIR=root,
            KBL_LAB=os.path.join(root, "lab"),
            KBL_KMX="0",
            KMX_HOME=os.path.join(root, "kmx"),
            NO_COLOR="1",
            COLUMNS="250",
            EDITOR="",
            VISUAL="",
        )
        env.pop("KBL_WORKSPACE", None)
        tree(root, A, "CONFIG_ARM64_VA_BITS_39=y\n")
        tree(root, B, "CONFIG_ARM64_VA_BITS_52=y\n")
        c = tree(root, C, "CONFIG_ARM64_VA_BITS_39=y\n")
        tree(root, D, "CONFIG_CC_IS_CLANG=y\nCONFIG_GCC_VERSION=0\nCONFIG_CLANG_VERSION=210108\n")
        tree(root, E, "CONFIG_CC_IS_GCC=y\nCONFIG_GCC_VERSION=160001\nCONFIG_CLANG_VERSION=0\n")

        listing = expect(env, ["trees"], 0, "NAME", "CONFIG")
        a, b, cc = row(listing, A[:12]), row(listing, B[:12]), row(listing, C[:12])
        head = listing.splitlines()[0].split()
        check("trees header", head[:8] == ["ID", "NAME", "ARCH", "CC", "KERNEL", "REF", "COMMIT", "CONFIG"], listing)
        check("unnamed trees show '-'", a[1:2] == ["-"] and b[1:2] == ["-"], listing)
        check("no compiler version, no CC", a[3:4] == ["-"], listing)
        check("LLVM in CC", row(listing, D[:12])[3:6] == ["LLVM", "clang", "21.1.8"], listing)
        check("GNU in CC", row(listing, E[:12])[3:6] == ["GNU", "gcc", "16.0.1"], listing)
        check("one kernel version", a[4:5] == b[4:5] == ["7.4.0-rc5"], listing)
        check("different .config, different CONFIG", a[7:8] != b[7:8], listing)
        check("same .config, same CONFIG", a[7:8] == cc[7:8], listing)

        expect(env, ["set", A, "NAME=preset"], 0, "NAME=preset")
        expect(env, ["set", A, "UEFI_ENTRY=0x1800000"], 0, "UEFI_ENTRY=0x1800000")
        expect(env, ["unset", A, "UEFI_ENTRY"], 0, "UEFI_ENTRY unset")
        expect(env, ["set", B, "NAME=defconfig"], 0, "NAME=defconfig")
        expect(env, ["set", A, "NAME=preset"], 0, "NAME=preset")
        expect(env, ["set", C, "NAME=preset"], 1, "already belongs to " + A[:12])
        for bad in ("a b", "-dash", "deadbeef", "0123", "x" * 33, "", "ab/c"):
            expect(env, ["set", C, "NAME=" + bad], 1, "is not a name")
        expect(env, ["set", C, "NAME=fade"], 1, "is not a name")
        expect(env, ["set", C, "NAME=" + "x" * 32], 0)
        expect(env, ["unset", C, "NAME"], 0, "NAME unset")

        listing = expect(env, ["trees"], 0, "preset", "defconfig")
        check("names in their column", row(listing, A[:12])[1:2] == ["preset"], listing)
        check("names in their column", row(listing, B[:12])[1:2] == ["defconfig"], listing)
        expect(env, ["trees", "--narrow"], 0, "preset", "├─ config", absent=("Traceback",))

        expect(env, ["inspect", "defconfig"], 0, B, "name", "defconfig", ".config", "sha256")
        expect(env, ["inspect", "preset", "--format", "id"], 0, A)
        expect(env, ["get", "defconfig", "ARCH"], 0, "arm64")
        expect(env, ["get", "nosuchname", "ARCH"], 1, "neither the ID or NAME of a registered tree nor a path")
        expect(env, ["rm", "defconfig"], 1, "is not the ID of a registered tree")

        rc, out = run(env, "trees", "--json")
        data = json.loads(out) if rc == 0 else []
        by_id = {d["id"]: d for d in data}
        check(
            "trees --json names and hashes",
            by_id.get(B, {}).get("name") == "defconfig" and len(by_id.get(B, {}).get("config_hash") or "") == 64,
            out[:400],
        )
        check("trees --json compiler", by_id.get(D, {}).get("cc") == "clang 21.1.8", out[:400])
        src = by_id[D]["src"]
        subprocess.run(["git", "init", "-q", src], check=True)
        subprocess.run(["git", "-C", src, "add", "Makefile"], check=True)
        subprocess.run(
            [
                "git",
                "-C",
                src,
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-qm",
                "kernel",
            ],
            check=True,
        )
        head = subprocess.check_output(["git", "-C", src, "rev-parse", "HEAD"], text=True).strip()
        probe_bin = os.path.join(root, "probe-bin")
        os.mkdir(probe_bin)
        git_probe = os.path.join(probe_bin, "git")
        git_calls = os.path.join(root, "git-calls")
        with open(git_probe, "w") as f:
            f.write('#!/bin/sh\nprintf "%s\\n" "$4" >>"$KBL_TEST_GIT_CALLS"\nexec "$KBL_TEST_GIT" "$@"\n')
        os.chmod(git_probe, 0o755)
        probe_env = dict(
            env,
            PATH=probe_bin + os.pathsep + env["PATH"],
            KBL_TEST_GIT=shutil.which("git"),
            KBL_TEST_GIT_CALLS=git_calls,
        )
        expect(probe_env, ["inspect", D, "--format", "commit"], 0, head)
        with open(git_calls) as f:
            check("formatted commit only queries the Git revision", f.read().splitlines() == ["rev-parse"])
        rc, detail = run(env, "inspect", D, "--json")
        inspected = json.loads(detail) if rc == 0 else {}
        for key in ("describe", "dirty", "settings", "drivers"):
            rc, value = run(env, "inspect", D, "--format", key)
            decoded = json.loads(value) if rc == 0 and key in ("settings", "drivers") else value.strip()
            expected = str(inspected.get(key)) if key == "dirty" else inspected.get(key)
            check("inspect --format %s agrees with JSON" % key, rc == 0 and decoded == expected, value)
        image = os.path.join(src, "vmlinux")
        open(image, "w").close()
        os.utime(image, (100, 100))
        data_dir = by_id[D]["data"]
        os.makedirs(data_dir)
        built = "1" * 40
        for name, value in (("built-from", built), ("built-with", "arch arm64\narm-linux-gnu-gcc 12.3.0")):
            with open(os.path.join(data_dir, name), "w") as f:
                f.write(value + "\n")
        expect(env, ["ls", "--no-trunc"], 0, D, head + "/" + built, "GNU gcc 12.3.0", by_id[D]["config_hash"])
        expect(env, ["inspect", D, "--format", "build_commit"], 0, built)
        expect(env, ["__complete", "build", ""], 0, "GNU gcc 12.3.0", "commit " + head[:12])
        expect(env, ["__complete", "attach", ""], 0, "@message\tno live guest", absent=("tree\t",))
        for command, prefix, values in (
            ("run", "", ["preset", "defconfig", C[:12], D[:12], E[:12]]),
            ("build", "pres", ["preset", "defconfig", C[:12], D[:12], E[:12]]),
            ("build", A[:4], [A[:12], "defconfig", C[:12], D[:12], E[:12]]),
            ("build", A[:13].upper(), [A[:13].upper() + A[13:], "defconfig", C[:12], D[:12], E[:12]]),
            ("rm", "", [t[:12] for t in (A, B, C, D, E)]),
        ):
            rc, out = run(env, "__complete", command, prefix)
            offered = [line.split("\t")[1] for line in out.splitlines() if line.startswith("tree\t")]
            check("one candidate per tree for %s %r" % (command, prefix), rc == 0 and offered == values, out)
        expect(env, ["__complete", "run", ""], 0, "tree\tpreset\t" + A[:12])
        expect(env, ["__complete", "ls", "--no-"], 0, "--no-trunc")
        expect(env, ["ls", "-q", "--no-trunc"], 0, D)
        os.utime(image, (2**31, 2**31))
        expect(env, ["inspect", D, "--format", "build_commit"], 1)
        expect(env, ["ls"], 0, "LLVM clang 21.1.8 (config)", absent=("GNU gcc 12.3.0",))

        with open(os.path.join(c, "tree.conf"), "a") as f:
            f.write("NAME=preset\n")
        expect(env, ["trees"], 0, "NAME preset is also the NAME of " + A[:12])
        expect(env, ["inspect", A], 0, "NAME preset is also the NAME of " + C[:12])
        expect(env, ["get", "preset", "ARCH"], 1, "belongs to several trees")
        expect(
            env,
            ["__complete", "run", ""],
            0,
            "tree\t" + A[:12] + "\tpreset",
            "tree\t" + C[:12] + "\tpreset",
            absent=("tree\tpreset\t",),
        )
        with open(os.path.join(c, "tree.conf")) as f:
            conf = f.read()
        with open(os.path.join(c, "tree.conf"), "w") as f:
            f.write(conf.replace("NAME=preset\n", "NAME=a b\n"))
        expect(env, ["trees"], 0, "is not a name")

    print("tree-names: %d checks, %d failed" % (checked, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
