#!/usr/bin/env python3
"""Hold the kernel command line of `kbuildlab run` (lib/cmdline.sh) to README.md
("run and attach"): KASLR is asked for by --kaslr/--no-kaslr, the tree's KASLR,
and the words kaslr and nokaslr wherever command-line words come from; this
run's answer beats the tree's, two answers of one level that differ are refused,
and the kernel is handed the one word its own arch code reads for the answer.  A
qemu -append is taken out of qemu's arguments to join the command line.  Runs
against kernel sources made up in a temporary directory; nothing is built or
booted."""

import os
import re
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.dirname(here)
SHELL_ERROR = re.compile(
    r"unbound variable|syntax error|command not found|bad substitution|"
    r"ambiguous redirect|integer expression|Traceback"
)
failed = 0
checked = 0


def check(ok, what):
    global failed, checked
    checked += 1
    if not ok:
        failed += 1
        print("FAIL " + what)


def bash(script, *args):
    head = 'KBL_REPO="$1"; shift; source "$KBL_REPO/lib/common.sh"; source "$KBL_REPO/lib/cmdline.sh"; '
    r = subprocess.run(["bash", "-c", head + script, "-", repo, *args], capture_output=True, text=True)
    check(not SHELL_ERROR.search(r.stderr), "no shell error in %r: %s" % (script, r.stderr.strip()))
    return r


def put(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def take_append(*args):
    r = bash(
        'kbl_qemu_take_append "$@" || exit 1; for x in ${_KBL_QEMU_APPEND[@]+"${_KBL_QEMU_APPEND[@]}"}; '
        'do printf "A %s\\n" "$x"; done; for x in ${_KBL_QEMU_REST[@]+"${_KBL_QEMU_REST[@]}"}; '
        'do printf "R %s\\n" "$x"; done',
        *args,
    )
    lines = r.stdout.splitlines()
    return r, [x[2:] for x in lines if x.startswith("A ")], [x[2:] for x in lines if x.startswith("R ")]


r, app, rest = take_append("-device", "x", "-append", "a b", "--append", "nokaslr", "-no-reboot")
check(app == ["a b", "nokaslr"], "-append and --append values are taken out: %r" % app)
check(rest == ["-device", "x", "-no-reboot"], "the other qemu arguments stay, in order: %r" % rest)
r, app, rest = take_append()
check(r.returncode == 0 and app == [] and rest == [], "no qemu arguments give nothing")
r, app, rest = take_append("-device", "x", "-append")
check(r.returncode != 0 and "needs the command-line words" in r.stderr, "a -append with nothing after it is refused")


def decide(*asks):
    """asks: (kind, level, source, value) with kind ask (0/1/"") or words (text)."""
    script = ""
    args = []
    for kind, level, source, value in asks:
        n = len(args)
        script += 'kbl_kaslr_%s "${%d}" "${%d}" "${%d}"; ' % (
            "ask" if kind == "ask" else "ask_words",
            n + 1,
            n + 2,
            n + 3,
        )
        args += [level, source, value]
    r = bash(script + 'kbl_kaslr_decide && printf "%s|%s\\n" "$_KBL_KASLR" "$_KBL_KASLR_BY"', *args)
    return r, r.stdout.strip()


r, out = decide()
check(out == "0|the default", "nothing asked is off, by default: %r" % out)
r, out = decide(("ask", "tree", "KASLR in t", "1"))
check(out == "1|KASLR in t", "the tree's KASLR=1 is on: %r" % out)
r, out = decide(("ask", "tree", "KASLR in t", "1"), ("ask", "run", "--no-kaslr", "0"))
check(out == "0|--no-kaslr", "this run's --no-kaslr beats the tree's KASLR=1: %r" % out)
r, out = decide(("words", "tree", "CMDLINE_EXTRA", "quiet kaslr"), ("ask", "run", "--no-kaslr", "0"))
check(out == "0|--no-kaslr", "this run's --no-kaslr beats the tree's kaslr word: %r" % out)
r, out = decide(("words", "run", "qemu -append after --", "loglevel=8 kaslr"))
check(out == "1|qemu -append after -- kaslr", "a qemu -append kaslr turns it on: %r" % out)
r, out = decide(("ask", "run", "--kaslr", "1"), ("words", "run", "--append", "kaslr"))
check(out == "1|--kaslr", "two asks of one level that agree are taken: %r" % out)
r, out = decide(("ask", "run", "--kaslr", "1"), ("words", "run", "--append", "nokaslr"))
check(
    r.returncode != 0 and "--kaslr asks for it on" in r.stderr and "--append nokaslr asks for it off" in r.stderr,
    "--kaslr against --append nokaslr is refused, naming both: %r" % r.stderr.strip(),
)
r, out = decide(("ask", "tree", "KASLR in t", "1"), ("words", "tree", "CMDLINE_EXTRA in t", "nokaslr"))
check(r.returncode != 0 and "give one" in r.stderr, "the tree's KASLR=1 against its own nokaslr is refused")
r, out = decide(("ask", "tree", "KASLR in t", "yes"))
check(r.returncode != 0 and "KASLR in t is 'yes'; it is 0 or 1" in r.stderr, "KASLR=yes is refused")


def word(src, rel, on):
    r = bash('kbl_kaslr_word "$1" "$2" "$3"', src, rel, on)
    return r, r.stdout.strip()


with tempfile.TemporaryDirectory() as root:
    built = "CONFIG_RANDOMIZE_BASE=y\n"
    # A kernel that randomizes unless told nokaslr (arm64, riscv, x86 since v4.12).
    modern = os.path.join(root, "modern")
    put(os.path.join(modern, ".config"), built)
    put(os.path.join(modern, "arch/riscv/kernel/pi/cmdline_early.c"), 'return strstr(cmdline, "nokaslr");\n')
    put(os.path.join(modern, "arch/x86/boot/compressed/aslr.c"), 'cmdline_find_option_bool("kaslr");\n')
    r, out = word(modern, "arch/riscv/boot/Image", "1")
    check(r.returncode == 0 and out == "", "on, where it is the default, passes no word: %r" % out)
    r, out = word(modern, "arch/riscv/boot/Image", "0")
    check(out == "nokaslr", "off passes nokaslr: %r" % out)
    # x86 around v4.6: kaslr turns it on under CONFIG_HIBERNATION, nokaslr off without.
    old = os.path.join(root, "old-x86")
    put(os.path.join(old, ".config"), built)
    put(
        os.path.join(old, "arch/x86/boot/compressed/aslr.c"),
        '#ifdef CONFIG_HIBERNATION\nif (!cmdline_find_option_bool("kaslr"))\n'
        '#else\nif (cmdline_find_option_bool("nokaslr"))\n#endif\n',
    )
    r, out = word(old, "arch/x86/boot/bzImage", "1")
    check(out == "kaslr", "on, for a kernel that reads kaslr, passes kaslr: %r" % out)
    r, out = word(old, "arch/x86/boot/bzImage", "0")
    check(out == "nokaslr", "off, for a kernel that also reads nokaslr, passes nokaslr: %r" % out)
    # A kernel that only ever randomizes when asked.
    asked = os.path.join(root, "asked")
    put(os.path.join(asked, ".config"), built)
    put(os.path.join(asked, "arch/x86/boot/compressed/aslr.c"), 'cmdline_find_option_bool("kaslr");\n')
    r, out = word(asked, "arch/x86/boot/bzImage", "0")
    check(r.returncode == 0 and out == "", "off, where it is the default, passes no word: %r" % out)
    # A kernel whose arch code reads neither word cannot be steered either way.
    mute = os.path.join(root, "mute")
    put(os.path.join(mute, ".config"), built)
    put(os.path.join(mute, "arch/arm64/kernel/kaslr.c"), "/* nokaslr in a comment is no literal */\n")
    for on in ("0", "1"):
        r, out = word(mute, "arch/arm64/boot/Image", on)
        check(r.returncode != 0 and "reads neither" in r.stderr, "no KASLR word in the arch code is refused (%s)" % on)
    # Built without KASLR: off is what it does, on cannot happen.
    plain = os.path.join(root, "plain")
    put(os.path.join(plain, ".config"), "# CONFIG_RANDOMIZE_BASE is not set\n")
    put(os.path.join(plain, "arch/arm64/kernel/kaslr.c"), 'early_param("nokaslr", parse_nokaslr);\n')
    r, out = word(plain, "arch/arm64/boot/Image", "0")
    check(r.returncode == 0 and out == "", "off, for a kernel built without KASLR, passes no word: %r" % out)
    r, out = word(plain, "arch/arm64/boot/Image", "1")
    check(r.returncode != 0 and "built without it" in r.stderr, "on, for a kernel built without KASLR, is refused")
    # An image outside arch/: the arch is the one kbuild generated headers for.
    gen = os.path.join(root, "generated")
    put(os.path.join(gen, ".config"), built)
    put(os.path.join(gen, "arch/arm64/kernel/kaslr.c"), 'early_param("nokaslr", parse_nokaslr);\n')
    put(os.path.join(gen, "arch/arm64/include/generated/asm/x.h"))
    put(os.path.join(gen, "arch/x86/boot/compressed/aslr.c"), 'cmdline_find_option_bool("kaslr");\n')
    r, out = word(gen, "vmlinux", "0")
    check(out == "nokaslr", "an image outside arch/ reads the arch with generated headers: %r" % out)
    put(os.path.join(gen, "arch/x86/include/generated/asm/y.h"))
    r, out = word(gen, "vmlinux", "0")
    check(r.returncode != 0 and "cannot tell which arch" in r.stderr, "two arches with generated headers are refused")

r = bash('kbl_cmdline_drop_kaslr "$@"', "console=ttyS0 kaslr quiet", "nokaslr", "loglevel=8")
check(r.stdout.split() == ["console=ttyS0", "quiet", "loglevel=8"], "the KASLR words are left out: %r" % r.stdout)

for arch, kvm, want in (
    ("x86_64", "0", "no_timer_check"),
    ("x86_64", "1", ""),
    ("arm64", "0", ""),
    ("riscv64", "0", ""),
):
    r = bash('kbl_timer_word "$@"', arch, kvm)
    check(r.returncode == 0 and r.stdout.strip() == want, "the timer word of %s, KVM %s: %r" % (arch, kvm, r.stdout))

if failed:
    print("%d of %d checks failed" % (failed, checked))
    sys.exit(1)
print("ok: %d checks" % checked)
