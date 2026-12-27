#!/usr/bin/env python3
"""Check what lib/index/clangd.py shows clangd before a source that another source
includes: the text its parents hold above the #include line, and nothing after it.
Starts no clangd; the last part compiles a small parent and child with clang."""

import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(here), "lib", "index"))
import clangd  # noqa: E402

failed = 0


def check(name, got, want):
    global failed
    if got != want:
        failed += 1
        print(f"FAIL {name}: want {want!r}, got {got!r}")


# --- the #include lines that lead to a source -------------------------------

GRAPH = {
    "a.c": [(1, "a.h"), (9, "b.c"), (12, "d.c")],
    "a.h": [(3, "common.h")],
    "b.c": [(2, "common.h"), (5, "c.c")],
    "c.c": [(1, "a.c")],
}


def includes(rel):
    return GRAPH.get(rel, ())


for target, want in (
    ("b.c", [("a.c", 9)]),
    ("c.c", [("a.c", 9), ("b.c", 5)]),
    ("common.h", [("a.c", 1), ("a.h", 3)]),
    ("absent.c", []),
    ("a.c", []),
):
    check(f"the way to {target}", clangd.include_sites("a.c", target, includes), want)

# --- a parent's text above a line -------------------------------------------

PARENT = """\
#include "first.h"
#ifdef CONFIG_ONE
#if defined(CONFIG_TWO) && \\
    defined(CONFIG_THREE)
#include "two.c"
#else
#include "one.c"
#endif
#endif
#include "last.c"
"""


def before(line):
    return clangd.text_before(PARENT, line)


check("nothing above the first line", before(1).strip(), "")
check("no group open", before(2), '#include "first.h"\n')
check("two groups open", before(5).count("#endif"), 2)
check("two groups open after #else", before(7).count("#endif"), 2)
check("one group open", before(9).count("#endif"), 2)
check("every group closed already", before(10).count("#endif"), 2)
for line in range(1, PARENT.count("\n") + 1):
    text = before(line)
    check(f"the lines above line {line}", text.split("\n")[: line - 1], PARENT.split("\n")[: line - 1])
    check(f"balanced above line {line}", text.count("#if"), text.count("#endif"))

# --- a child behind its parents, as the compiler reads it --------------------

SOURCES = {
    "outer.c": """\
#define LIMIT 4
static int declared_here(int n);
static int helper(int n)
{
    return n + LIMIT;
}
#ifndef CONFIG_OTHER
#include "middle.c"
#endif
static int declared_here(int n)
{
    return own(n);
}
int later(void)
{
    return declared_here(1) + middle_end();
}
""",
    "middle.c": """\
struct pair {
    int a, b;
};
#include "inner.c"
static int middle_end(void)
{
    return own(3);
}
""",
    "inner.c": """\
static int own(int n)
{
    struct pair p = { .a = helper(n), .b = LIMIT };

    return declared_here(p.a) + p.b;
}
int entry(void)
{
    return own(2);
}
""",
}
COMPILE = ["-fsyntax-only", "-Wall", "-Wundefined-internal", "-Werror", "-I."]

if shutil.which("clang") is None:
    raise SystemExit("clangd-parents: clang is not installed")

with tempfile.TemporaryDirectory() as tmp:
    for name, text in SOURCES.items():
        with open(os.path.join(tmp, name), "w") as f:
            f.write(text)
    store = os.path.join(tmp, "store")
    os.mkdir(store)

    def lines_of(rel):
        with open(os.path.join(tmp, rel)) as f:
            for no, line in enumerate(f, 1):
                if line.startswith('#include "'):
                    yield no, line.split('"')[1]

    def clang(*words):
        return subprocess.run(["clang", *words], cwd=tmp, capture_output=True, text=True)

    sites = clangd.include_sites("outer.c", "inner.c", lines_of)
    check("the way through two parents", sites, [("outer.c", 8), ("middle.c", 4)])
    behind = clangd.after_parents(tmp, store, "inner.c", sites)

    check("the whole unit compiles", clang(*COMPILE, "outer.c").stderr, "")
    check("alone, the child misses its parents", clang(*COMPILE, "inner.c").returncode, 1)
    done = clang(*COMPILE, *behind, "inner.c")
    check("behind its parents, the child compiles", (done.returncode, done.stderr), (0, ""))
    whole = clang(*COMPILE, "-include", "outer.c", "inner.c")
    check("behind a whole parent, it does not", whole.returncode, 1)

    marks = clang("-E", *behind, "inner.c").stdout
    check("a parent keeps its own path", '"./outer.c"' in marks or '"outer.c"' in marks, True)
    check("the copies stay out of sight", store in marks, False)
    check("what follows the #include stays out", "int later(void)" in marks, False)

print("clangd-parents: a source sees its parents' text" if not failed else f"clangd-parents: {failed} failed")
sys.exit(1 if failed else 0)
