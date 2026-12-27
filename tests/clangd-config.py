#!/usr/bin/env python3
"""Hold the paths that lib/index/clangd.py silences in clangd's configuration to
the files and directories it was given, one pattern per directory that begins
with the directory's name.  Starts no clangd."""

import os
import re
import sys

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


KERNEL = "/w/linux-7.3/kernel/"
DIRS = ["arch/alpha/", "arch/arm/include/", "tools/"]
FILES = ["drivers/a/x.c", "drivers/a/c++.h", "drivers/a/sub/y.c", "block/ibm.c", "top.c"]
patterns = clangd.path_patterns(re.escape(KERNEL), DIRS, FILES)

for path, silenced in (
    ("arch/alpha/kernel/irq.c", True),
    ("arch/arm/include/asm/page.h", True),
    ("arch/arm/xen/p2m.c", False),
    ("tools/perf/perf.c", True),
    ("toolsmith.c", False),
    ("drivers/a/x.c", True),
    ("drivers/a/xyc", False),
    ("drivers/a/x.c.h", False),
    ("drivers/a/c++.h", True),
    ("drivers/a/y.c", False),
    ("drivers/a/sub/y.c", True),
    ("block/ibm.c", True),
    ("block/bio.c", False),
    ("top.c", True),
    ("drivers/top.c", False),
):
    # clangd matches a pattern against the whole path.
    check(path, any(re.fullmatch(p, KERNEL + path) for p in patterns), silenced)
check("another tree", any(re.fullmatch(p, "/w/other/kernel/tools/a.c") for p in patterns), False)

starts = [re.escape(KERNEL + d) for d in (*DIRS, "drivers/a/", "drivers/a/sub/", "block/", "")]
check("one pattern per directory", len(patterns), len(starts))
check("a directory's name first", [p for p, s in zip(patterns, starts) if not p.startswith(s)], [])

print("clangd-config: the silenced paths are the given ones" if not failed else f"clangd-config: {failed} failed")
sys.exit(1 if failed else 0)
