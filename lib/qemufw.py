#!/usr/bin/env python3
"""The firmware QEMU's packages describe for a machine, read from QEMU's firmware
descriptors (docs/interop/firmware.json in QEMU): a tree that states no firmware of
its own boots the one this system's QEMU says it has, wherever the system keeps it.

qemufw.py uefi QEMU MACHINE    the UEFI firmware QEMU (a qemu-system-* binary) has for
                               MACHINE (its -machine value), as two lines: the code image
                               and the template of its variable store.  Status 1 when no
                               descriptor offers one.

Only split flash images in raw format are taken, the way run attaches them; builds
for Secure Boot, with enrolled keys or needing SMM are passed over, since they refuse
an unsigned boot loader or want a machine set up for them.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys

REFUSED_FEATURES = {"secure-boot", "enrolled-keys", "requires-smm"}


def descriptor_dirs(qemu: str) -> list[str]:
    """Where descriptors live, the first winning a name the later ones share: the
    system's configuration, the user's, then each data directory QEMU names itself."""
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    dirs = ["/etc/qemu/firmware", os.path.join(config, "qemu", "firmware")]
    out = subprocess.run([qemu, "-L", "help"], capture_output=True, text=True).stdout
    dirs += [os.path.join(line.strip(), "firmware") for line in out.splitlines() if line.strip()]
    return [os.path.realpath(d) for d in dirs if os.path.isdir(d)]


def descriptors(qemu: str) -> list[dict]:
    """Every descriptor in name order; a name found twice is the earlier directory's,
    and an empty file masks the name."""
    chosen: dict[str, str] = {}
    for d in descriptor_dirs(qemu):
        for name in os.listdir(d):
            if name.endswith(".json") and name not in chosen:
                chosen[name] = os.path.join(d, name)
    found = []
    for name in sorted(chosen):
        path = chosen[name]
        if os.path.getsize(path) == 0:
            continue
        with open(path) as f:
            found.append(json.load(f))
    return found


def machine_names(qemu: str, machine: str) -> list[str]:
    """The machine type MACHINE names, and the versioned type an alias stands for."""
    kind = machine.split(",", 1)[0]
    names = [kind]
    out = subprocess.run([qemu, "-machine", "help"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.split(" ", 1)[0] == kind:
            alias = re.search(r"\(alias of ([^)\s]+)\)", line)
            if alias:
                names.append(alias.group(1))
    return names


def uefi(qemu: str, machine: str) -> tuple[str, str] | None:
    arch = os.path.basename(qemu).removeprefix("qemu-system-")
    names = machine_names(qemu, machine)
    for d in descriptors(qemu):
        mapping = d.get("mapping", {})
        if "uefi" not in d.get("interface-types", []) or mapping.get("device") != "flash":
            continue
        if mapping.get("mode", "split") != "split" or REFUSED_FEATURES & set(d.get("features", [])):
            continue
        code = mapping.get("executable", {})
        store = mapping.get("nvram-template", {})
        if code.get("format") != "raw" or store.get("format") != "raw":
            continue
        for target in d.get("targets", []):
            if target.get("architecture") != arch:
                continue
            if any(fnmatch.fnmatchcase(n, g) for n in names for g in target.get("machines", [])):
                return code["filename"], store["filename"]
    return None


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[0] != "uefi":
        print(__doc__.strip(), file=sys.stderr)
        return 2
    found = uefi(argv[1], argv[2])
    if found is None:
        return 1
    print("\n".join(found))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
