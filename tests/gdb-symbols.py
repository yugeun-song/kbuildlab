"""lib/gdb-symbols.py, on a small program built here with -g3 and kept .L labels.

The copy loses the labels and nothing else, tools read it without a complaint, and
it is written again only when the program changed.  Macros go too when ld lost
references among them.
"""

import os
import shutil
import subprocess
import sys
import tempfile

TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib", "gdb-symbols.py")
SOURCE = """
#define ANSWER 42
struct item { int id; struct item *next; };
static int helper(struct item *i) { return i->next ? i->next->id : ANSWER; }
int main(int argc, char **argv) { struct item a = { argc, 0 }; return helper(&a); }
"""
LOST_REFERENCE = b"\x07\0\0\0\0"  # DW_MACRO_import of offset 0
failed = 0


def check(ok, what, detail=""):
    global failed
    failed += not ok
    print("%s  %s%s" % ("ok  " if ok else "FAIL", what, "\n" + detail if detail and not ok else ""))


def out(*cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})


def symbols(path):
    lines = out("readelf", "-sW", path).stdout.splitlines()
    return [f[1:] for f in map(str.split, lines) if len(f) >= 7 and f[0].rstrip(":").isdigit()]


def sections(path):
    names = (line[6:].split() for line in out("readelf", "-SW", path).stdout.splitlines() if line.startswith("  ["))
    return {f[0]: f[1:5] for f in names if f and f[0].startswith(".")}


with tempfile.TemporaryDirectory() as d:
    source, program, copy = (os.path.join(d, n) for n in ("a.c", "vmlinux", "gdb/vmlinux"))
    with open(source, "w") as f:
        f.write(SOURCE)
    out("gcc", "-g3", "-O0", "-Wa,--keep-locals", "-Wl,--discard-none", "-Wl,--build-id", "-o", program, source)
    said = out(sys.executable, TOOL, program, copy).stdout
    check(said == "", "nothing is said about macros that are intact", said)

    before, after = symbols(program), symbols(copy)
    labels = [s for s in before if s[-1].startswith(".L")]
    check(len(labels) > 0, "the program has .L labels to leave out")
    check(after == [s for s in before if s not in labels], "every other symbol is kept, in order")

    old, new = sections(program), sections(copy)
    start, size = (int(new[".debug_macro"][n], 16) for n in (2, 3))
    del old[".symtab"], new[".symtab"]
    check(old == new, "every other section keeps its place", "%s\n%s" % (old, new))
    for name in (".text", ".debug_info", ".debug_line", ".debug_macro", ".note.gnu.build-id"):
        dumps = [out("readelf", "-x", name, p).stdout for p in (program, copy)]
        check(dumps[0] == dumps[1], "%s has the same content" % name)
    warnings = out("readelf", "-aW", copy).stderr
    check(warnings == out("readelf", "-aW", program).stderr, "readelf has no complaint about it", warnings)

    inode = os.stat(copy).st_ino
    out(sys.executable, TOOL, program, copy)
    check(os.stat(copy).st_ino == inode, "a current copy is not written again")
    os.utime(program, ns=(0, 1))
    out(sys.executable, TOOL, program, copy)
    check(os.stat(copy).st_ino != inode, "a changed program gets a new copy")

    with tempfile.TemporaryDirectory(dir="/dev/shm") as shm:
        other = os.path.join(shm, "vmlinux")
        out(sys.executable, TOOL, program, other)
        same = open(other, "rb").read() == open(copy, "rb").read()
        check(same, "a copy on another filesystem is the same (%d, %d)" % (os.stat(d).st_dev, os.stat(shm).st_dev))

    damaged, without = os.path.join(d, "damaged"), os.path.join(d, "without")
    shutil.copy(program, damaged)
    with open(damaged, "r+b") as f:
        f.seek(start + size - len(LOST_REFERENCE))
        f.write(LOST_REFERENCE)
    for when in ("a new copy", "a current copy"):
        said = out(sys.executable, TOOL, damaged, without).stdout
        check("left out" in said and ".debug_macro" not in sections(without), "damaged macros go: " + when, said)

    bad = subprocess.run([sys.executable, TOOL, source, copy], capture_output=True, text=True)
    check(bad.returncode != 0 and "ELF64" in bad.stderr, "a file that is no ELF64 is refused", bad.stderr)
    check(os.listdir(os.path.dirname(copy)) == ["vmlinux"], "no temporary file is left")

sys.exit(1 if failed else 0)
