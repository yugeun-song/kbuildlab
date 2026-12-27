#!/usr/bin/env python3
"""Check which clang runs lib/index/inactive_regions.py keeps the result of: one that
read its input to the end, also past an #error, and not one that was killed.
Starts no clangd."""

import os
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(here), "lib", "index"))
import inactive_regions  # noqa: E402

failed = 0


def check(name, got, want):
    global failed
    if got != want:
        failed += 1
        print(f"FAIL {name}: want {want!r}, got {got!r}")


FILES = {
    "parts.h": """\
#define FIRST 1
#ifndef INCLUDED_BY_WHOLE_H
#error "include whole.h instead"
#endif
#define LAST 2
""",
    "opened.h": "#define FIRST 3\n",
    "empty.h": "",
}

if shutil.which("clang") is None:
    raise SystemExit("clangd-runs: clang is not installed")

with tempfile.TemporaryDirectory() as tmp:
    for name, text in FILES.items():
        with open(os.path.join(tmp, name), "w") as f:
            f.write(text)
    opened, empty = os.path.join(tmp, "opened.h"), os.path.join(tmp, "empty.h")

    def preamble(argv):
        return inactive_regions._preamble((argv, opened, tmp, {"FIRST", "LAST"}, tmp, empty))

    defined = {"FIRST": "#define FIRST 1", "LAST": "#define LAST 2"}
    check("a clean run", preamble(["clang", "-DINCLUDED_BY_WHOLE_H", "-include", "parts.h"]), (defined, True))
    check("a run past an #error", preamble(["clang", "-include", "parts.h"]), (defined, True))
    check("a killed run", preamble(["sh", "-c", "echo '#define FIRST 1'; kill -KILL $$"])[1], False)

print("clangd-runs: only a finished run is kept" if not failed else f"clangd-runs: {failed} failed")
sys.exit(1 if failed else 0)
