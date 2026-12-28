#!/usr/bin/env python3
"""Which stages an edit of kbuildlab itself repeats.

A stage's stamp names the files of boards/, lib/ and presets/ that the stage reads.  The
debuggers' files are in no stamp, the boards' and the guest launcher's only in that of the
boot check, the indexes' only in theirs, and a new file is in every stamp.
Run it as python3 -B tests/stamps.py."""

import os
import shutil
import subprocess
import sys
import tempfile

repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = """
source "$KBL_REPO/lib/common.sh"; source "$KBL_REPO/lib/build.sh"; source "$KBL_REPO/lib/tags.sh"
kbl_tree_src() { echo "$KBL_REPO"; }
kbl_tree_get() { echo t; }
kbl_container() { echo true; }
_tree_image() { echo image; }
_ext_dirs() { _KBL_EXT=(); }
_stamp() { echo "$KBL_REPO/$2.stamp"; }
_build_inputs t >"$KBL_REPO/build.stamp"
sed 's/^/build /' "$KBL_REPO/build.stamp"
_boot_inputs t | sed 's/^/boot /'
for part in tags clangd kmx; do _part_inputs t "$part" | sed "s/^/$part /"; done
"""
STAGES = ("build", "boot", "tags", "clangd", "kmx")
EDITS = {
    "lib/run-gdb.sh": (),
    "lib/gdb-firmware.py": (),
    "lib/gdb-of-a-later-day.py": (),
    "lib/drgn-of-a-later-day.py": (),
    "lib/cli.py": (),
    "presets/editor/vscode-settings.json": (),
    "boards/imx8mp-evk.conf": ("boot",),
    "lib/run-qemu.sh": ("boot",),
    "lib/qmp.py": ("boot",),
    "lib/findkernel.py": ("boot",),
    "lib/drgn-riscv64.py": ("boot",),
    "presets/firmware/riscv64.conf": ("boot",),
    "lib/index/clangd.py": ("tags", "clangd"),
    "presets/clangd/workspace.yaml": ("tags", "clangd"),
    "lib/tags.sh": ("tags", "clangd", "kmx"),
    "lib/index/build_outputs.py": STAGES,
    "lib/index/kbuildinfo.py": STAGES,
    "lib/build.sh": STAGES,
    "lib/drivers.sh": STAGES,
    "lib/of-a-later-day.sh": STAGES,
    "presets/common.config": STAGES,
}
failed = 0


def inputs(copy):
    """The lines of each stage's stamp."""
    env = dict(os.environ, KBL_REPO=copy)
    ran = subprocess.run(["bash", "-c", SCRIPT], capture_output=True, text=True, env=env, check=True)
    lines = [line.split(" ", 1) for line in ran.stdout.splitlines()]
    return {stage: [line for name, line in lines if name == stage] for stage in STAGES}


with tempfile.TemporaryDirectory() as d:
    copy = os.path.join(d, "kbuildlab")
    for name in ("boards", "lib", "presets"):
        shutil.copytree(os.path.join(repo, name), os.path.join(copy, name))
    before = inputs(copy)
    for path, wanted in EDITS.items():
        with open(os.path.join(copy, path), "a+") as f:
            size = f.tell()
            f.write("\n")
        after = inputs(copy)
        if size:
            os.truncate(os.path.join(copy, path), size)
        else:
            os.remove(os.path.join(copy, path))
        repeated = tuple(stage for stage in STAGES if after[stage] != before[stage])
        if repeated != wanted:
            failed += 1
            print(f"FAIL an edit of {path} repeats {repeated}, not {wanted}")
    if inputs(copy) != before:
        failed += 1
        print("FAIL the stamps differ without an edit")
print("stamps: each edit repeats the stages that read the file" if not failed else f"stamps: {failed} failed")
sys.exit(1 if failed else 0)
