#!/usr/bin/env python3
"""Check which files clangd indexes on their own, and that what the build compiles
comes first.  Starts no clangd."""

import json
import os
import re
import sys
import tempfile

sys.dont_write_bytecode = True
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(here), "lib", "index"))
top = tempfile.TemporaryDirectory(prefix="kbl-clangd-index-")
os.environ["XDG_CACHE_HOME"] = os.path.join(top.name, "cache")
os.environ["XDG_CONFIG_HOME"] = os.path.join(top.name, "config")
import clangd  # noqa: E402

failed = 0


def check(name, got, want):
    global failed
    if got != want:
        failed += 1
        print(f"FAIL {name}: want {want!r}, got {got!r}")


TREE = "test"
KERNEL = os.path.join(top.name, "kernel")
for directory in ("arch/x86", "include/linux", "mm", "drivers/a"):
    os.makedirs(os.path.join(KERNEL, directory))
clangd.kernel_root = lambda tree: KERNEL
clangd.srcarch = lambda tree: "x86"
clangd.kernel_warning_opinions = lambda argv, jobs: []
clangd.unparseable_sources = lambda tree, entries, verbose: []


def entry(rel, *words):
    return {"directory": KERNEL, "file": os.path.join(KERNEL, rel), "arguments": ["clang", *words, rel]}


BUILT = [entry("mm/slab.c", "-c")]
INCLUDED = [entry("mm/inner.c", "-x", "c")]
HEADERS = [entry("include/linux/read.h", "-x", "c"), entry("include/linux/unread.h", "-x", "c")]
UNBUILT = [entry("drivers/a/off.c", "-c") | {"reference": True}]
READ = [os.path.join(KERNEL, rel) for rel in ("mm/slab.c", "mm/inner.c", "include/linux/read.h")]

# --- the files that are indexed on their own ----------------------------------

fragments = clangd.tree_fragments(
    TREE, BUILT + INCLUDED + HEADERS + UNBUILT, False, "linux/types.h", ["clang"], READ, 1, placed=["mm/inner.c"]
)


def background(rel):
    """What the fragments say of a path.  In clangd the last one that matches decides."""
    said = "Build"
    for text in fragments:
        setting = re.search(r"^  Background: (\w+)$", text, re.M)
        condition = re.search(r"^  PathMatch:(.*(?:\n    - .*)*)", text, re.M)
        patterns = re.sub(r"^\s*- ", "", condition.group(1).strip(), flags=re.M).split("\n")
        if setting and any(re.fullmatch(p, os.path.join(KERNEL, rel)) for p in patterns):
            said = setting.group(1)
    return said


for rel, want in (
    ("mm/slab.c", "Build"),
    ("drivers/a/off.c", "Build"),
    ("include/linux/read.h", "Skip"),
    ("include/linux/unread.h", "Build"),
    ("mm/inner.c", "Skip"),
):
    check(f"indexing {rel} on its own", background(rel), want)

# --- what the first of the two runs sees --------------------------------------

os.makedirs(clangd.cache_dir(TREE))
clangd.write_cdb(TREE, BUILT + INCLUDED + HEADERS + UNBUILT)
clangd.write_tree_block(TREE, fragments)
with clangd.only_built(TREE) as env:
    with open(os.path.join(env["XDG_CONFIG_HOME"], "clangd", "config.yaml")) as f:
        config = f.read()
    database = re.findall(r"^  CompilationDatabase: (.*)$", config, re.M)[0]
    with open(os.path.join(database, "compile_commands.json")) as f:
        check("the first run's sources", [e["file"] for e in json.load(f)], [e["file"] for e in BUILT])
    check(
        "the first run's index",
        os.path.realpath(os.path.join(database, clangd.INDEX_DIR)),
        os.path.realpath(os.path.join(clangd.cache_dir(TREE), clangd.INDEX_DIR)),
    )
    check("the rest of the configuration", config.replace(database, clangd.cache_dir(TREE)), clangd.read_user_config())
check("the first run's directory is gone", os.path.exists(env["XDG_CONFIG_HOME"]), False)

print(
    "clangd-index: the sources that the build compiles come first" if not failed else f"clangd-index: {failed} failed"
)
sys.exit(1 if failed else 0)
