#!/usr/bin/env python3
"""kbuildlab's two tree.conf readers -- kbl_tree_get (lib/common.sh), the reference,
and clangd.py's tree_conf_get -- against tree-conf-vectors.json.  A "value" of
null means the key is unset: kbl_tree_get prints nothing, tree_conf_get returns None.
Then kbl_board_dtb, which picks the first device tree a board names and a source has.
Run it as python3 -B tests/tree-conf.py."""

import json
import os
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.dirname(here)
sys.path.insert(0, os.path.join(repo, "lib", "index"))
import clangd  # noqa: E402

failed = 0
with open(os.path.join(here, "tree-conf-vectors.json")) as f:
    cases = json.load(f)
with tempfile.TemporaryDirectory() as d:
    for case in cases:
        with open(os.path.join(d, "tree.conf"), "w", newline="") as f:
            f.write(case["conf"])
        sh = subprocess.run(
            ["bash", "-c", 'source "$1/lib/common.sh"; kbl_tree_get "$2" "$3"', "-", repo, d, case["key"]],
            capture_output=True,
            text=True,
        ).stdout
        sh = sh[:-1] if sh.endswith("\n") else sh
        py = clangd.tree_conf_get(d, case["key"])
        want = case["value"]
        if sh != (want or "") or py != want:
            failed += 1
            print(f"FAIL {case['name']}: want {want!r}, kbl_tree_get {sh!r}, tree_conf_get {py!r}")
print(f"{len(cases) - failed}/{len(cases)} tree.conf cases agree")
with tempfile.TemporaryDirectory() as d:
    board, source = os.path.join(d, "board.conf"), os.path.join(d, "source")
    os.mkdir(source)
    elsewhere = os.path.join(d, "elsewhere.dtb")
    for names, built, want in (
        ("new.dtb old.dtb   # by version", (), None),
        ("new.dtb old.dtb   # by version", ("old.dtb",), "old.dtb"),
        ("new.dtb old.dtb   # by version", ("old.dtb", "new.dtb"), "new.dtb"),
        ("new.dtb " + elsewhere, (elsewhere,), elsewhere),
        ("", ("old.dtb",), None),
    ):
        with open(board, "w") as f:
            f.write("ARCH=arm64\nDTB=%s\n" % names)
        made = [os.path.join(source, b) for b in built]
        for path in made:
            open(path, "w").close()
        r = subprocess.run(
            ["bash", "-uc", 'source "$1/lib/common.sh"; kbl_board_dtb "$2" "$3"', "-", repo, board, source],
            capture_output=True,
            text=True,
        )
        for path in made:
            os.unlink(path)
        got = r.stdout.strip() if r.returncode == 0 else None
        if got != (want and os.path.join(source, want)) or r.stderr:
            failed += 1
            print(f"FAIL DTB={names!r} with {built} built: want {want!r}, got {got!r} {r.stderr}")
print("a board's DTB: the first one built is used" if not failed else "a board's DTB: see above")
sys.exit(1 if failed else 0)
