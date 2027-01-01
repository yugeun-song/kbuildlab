#!/usr/bin/env python3
"""Select a tested kernel preset and verify the values that Kconfig resolved."""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent / "index"))
from kbuildinfo import index_kconfig

PRESETS = Path(__file__).resolve().parents[1] / "presets"
VERSION = re.compile(r"v?(\d+)\.(\d+)")
ASSIGN = re.compile(r'CONFIG_([A-Za-z0-9_]+)=(y|m|n|-?[0-9]+|0[xX][0-9A-Fa-f]+|"(?:[^"\\]|\\.)*")')
DISABLE = re.compile(r"# CONFIG_([A-Za-z0-9_]+) is not set")
CORE = (
    "PRINTK",
    "PRINTK_TIME",
    "DYNAMIC_DEBUG",
    "FTRACE",
    "FUNCTION_TRACER",
    "DYNAMIC_FTRACE",
    "BPF_SYSCALL",
    "BPF_JIT",
    "DEBUG_INFO_BTF",
)


@dataclass
class Request:
    value: str
    source: str
    custom: bool = False

    def line(self, name):
        return f"# CONFIG_{name} is not set" if self.value == "n" else f"CONFIG_{name}={self.value}"


def settings(path, custom=False):
    requested = {}
    for number, raw in enumerate(path.read_text().splitlines(), 1):
        line = raw.strip()
        source = f"{path}:{number}"
        if match := ASSIGN.fullmatch(line):
            requested[match[1]] = Request(match[2], source, custom)
        elif match := DISABLE.fullmatch(line):
            requested[match[1]] = Request("n", source, custom)
        elif custom and line and not line.startswith("#"):
            raise ValueError(f"{source}: expected CONFIG_NAME=<value> or # CONFIG_NAME is not set")
        elif custom and line.startswith("# CONFIG_") and "not set" in line:
            raise ValueError(f"{source}: malformed disabled option")
    return requested


def kernel_version(source):
    fields = dict(
        re.findall(r"^(VERSION|PATCHLEVEL|SUBLEVEL)\s*=\s*(\d+)\s*$", (source / "Makefile").read_text(), re.MULTILINE)
    )
    if not {"VERSION", "PATCHLEVEL", "SUBLEVEL"} <= fields.keys():
        raise ValueError(f"{source / 'Makefile'}: cannot read the kernel release")
    return ".".join(fields[k] for k in ("VERSION", "PATCHLEVEL", "SUBLEVEL"))


def version_key(release):
    match = VERSION.match(release)
    if not match:
        raise ValueError(f"expected kernel release major.minor, got {release!r}")
    return tuple(map(int, match.groups()))


def choose(profiles, kernel, arch, explicit):
    offered = {version: profile[arch] for version, profile in profiles.items() if arch in profile}
    series = kernel.rsplit(".", 1)[0]
    if explicit:
        if not VERSION.fullmatch(explicit) or explicit.removeprefix("v") not in offered:
            raise ValueError(f"no {arch} preset for {explicit}; choose from {', '.join(offered)}")
        series = explicit.removeprefix("v")
    elif series not in offered:
        target = version_key(series)

        def distance(release):
            ref = version_key(release)
            return abs(ref[0] - target[0]), abs(ref[1] - target[1]), ref > target

        series = min(offered, key=distance)
    return series, offered[series]


def write_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", prefix=f".{path.name}-", dir=path.parent, delete=False) as file:
        tmp = Path(file.name)
        try:
            json.dump(value, file, indent=2)
            file.write("\n")
            file.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def recorded_release(state, catalog):
    """The release whose preset the user named for this configuration, or None."""
    if "release" in state:
        return state["release"]
    nearest, _ = choose(catalog, state["kernel"], state["arch"], None)
    return None if nearest == state["profile"] else state["profile"]


def compose(args):
    """What the presets and the saved choices ask of this kernel, and what to say of it."""
    srcarch = {"x86_64": "x86", "arm64": "arm64", "riscv64": "riscv"}[args.arch]
    kernel = kernel_version(args.source)
    if not (args.source / "arch" / srcarch / "Kconfig").is_file():
        raise ValueError(f"Linux {kernel} has no {args.arch} Kconfig under arch/{srcarch}")
    catalog = json.loads((PRESETS / "releases.json").read_text())
    saved = json.loads(args.previous.read_text()) if args.previous.is_file() else {}
    release = args.release
    if saved and not release and getattr(args, "keep_release", False):
        release = recorded_release(saved, catalog)
    version, profile = choose(catalog, kernel, args.arch, release)
    heading = f"Linux {kernel} {args.arch}, preset {version}"
    requested = settings(PRESETS / "common.config")
    requested.update(settings(PRESETS / "arch" / profile["arch"]))
    for frag in sorted((PRESETS / "soft").glob("*.config")):
        for name, option in settings(frag).items():
            requested.setdefault(name, option)
    soft_arch = PRESETS / "arch" / f"{args.arch}.soft.config"
    if soft_arch.is_file():
        for name, option in settings(soft_arch).items():
            requested.setdefault(name, option)

    omitted = []
    for name, value in profile["adjust"].items():
        if value is None:
            requested.pop(name, None)
            omitted.append("CONFIG_" + name)
        else:
            if value == "n" and name in requested and requested[name].value != "n":
                omitted.append("CONFIG_" + name)
            requested[name] = Request(value, f"preset {version} {args.arch} compatibility")
    gcc_only = []
    if getattr(args, "llvm", False):
        for name in ("DEBUG_SECTION_MISMATCH", "READABLE_ASM"):
            option = requested.get(name)
            if option and option.value == "y":
                del requested[name]
                gcc_only.append("CONFIG_" + name)
    if args.storage:
        storage = PRESETS / "storage" / (args.storage + ".config")
        if "/" in args.storage or not storage.is_file():
            raise ValueError(f"invalid STORAGE={args.storage!r}")
        requested.update(settings(storage))

    custom = {}
    if not args.reset:
        custom.update({name: Request(**value) for name, value in saved.get("custom", {}).items()})
    for path in args.fragment:
        options = settings(path, custom=True)
        if not options:
            raise ValueError(f"{path}: contains no kernel options")
        custom.update(options)
    requested.update(custom)

    state = {
        "heading": heading,
        "kernel": kernel,
        "arch": args.arch,
        "profile": version,
        "release": release,
        "requested": {name: vars(req) for name, req in requested.items()},
        "custom": {name: vars(req) for name, req in custom.items()},
    }
    notes = [f"preset       {heading}"]
    if omitted:
        core = [name for name in CORE if "CONFIG_" + name in omitted]
        notes.append(
            f"preset       {len(omitted)} unavailable reference settings omitted"
            + (f" (core: {', '.join(core)})" if core else "")
        )
    if gcc_only:
        notes.append(f"preset       GCC-only settings omitted for Clang: {', '.join(gcc_only)}")
    return state, notes


def plan(args):
    state, notes = compose(args)
    args.output.write_text("".join(Request(**raw).line(name) + "\n" for name, raw in state["requested"].items()))
    write_json(args.state, state)
    print("\n".join(notes))


def changed(args):
    """How what the presets ask for now differs from what the configuration was made of,
    one "new|gone|changed CONFIG_NAME" per line."""
    was = json.loads(args.state.read_text())["requested"]
    now = compose(args)[0]["requested"]
    for name in sorted(was.keys() | now.keys()):
        before, after = (requests.get(name, {}).get("value") for requests in (was, now))
        if before != after:
            print("new" if before is None else "gone" if after is None else "changed", "CONFIG_" + name)


def verification(state, source, config, stage):
    got = settings(config)
    failures = []
    count = 0
    index = None
    for name, raw in state["requested"].items():
        want = Request(**raw)
        actual = got.get(name)
        if actual and actual.value == want.value:
            continue
        if actual is None and want.value == "n" and not want.custom:
            continue
        if index is None:
            index = index_kconfig(str(source))
        definitions = index.get(name, [])
        if actual is None and want.value == "n" and definitions:
            continue
        value = actual.value if actual else "absent"
        count += 1
        failures.append(f"  CONFIG_{name}: requested {want.value}, got {value} ({want.source})")
        if not definitions:
            failures.append(f"    This kernel does not define CONFIG_{name}.")
        else:
            for sym in definitions:
                conditions = []
                for dep in sym.depends:
                    names = sorted(set(re.findall(r"\b[A-Z][A-Z0-9_]*\b", dep)) & got.keys())
                    values = ", ".join(f"CONFIG_{key}={got[key].value}" for key in names)
                    conditions.append(f"depends on {dep}" + (f" ({values})" if values else ""))
                reason = "; ".join(conditions)
                reason = reason or (
                    "no prompt; Kconfig derives its value"
                    if not sym.prompt
                    else "check its Kconfig choice and inherited conditions"
                )
                failures.append(f"    {sym.where}: {reason}")
    if failures:
        where = f"Linux {kernel_version(source)} {state['arch']}, preset {state['profile']}"
        raise ValueError(f"{stage} for {where}: {count} requested options did not survive\n" + "\n".join(failures))
    return {name: req.value for name, req in got.items()}


def verify(args):
    state = json.loads(args.state.read_text())
    resolved = verification(state, args.source, args.config, args.stage)
    if args.seal:
        state["resolved"] = resolved
        state["kernel"] = kernel_version(args.source)
        state["heading"] = f"Linux {state['kernel']} {state['arch']}, preset {state['profile']}"
        write_json(args.state, state)
    print(f"config       verified {len(state['requested'])} settings for {state['heading']}")


def guard(args):
    if not args.state.is_file():
        raise ValueError(
            "no managed kernel configuration; run kbuildlab config and pass custom options with --fragment"
        )
    state = json.loads(args.state.read_text())
    current = {name: req.value for name, req in settings(args.config).items()}
    saved = state["resolved"]
    if current != saved:
        verification(state, args.source, args.config, "configuration changed outside kbuildlab")
        differences = []
        for name in sorted(current.keys() | saved.keys()):
            before, after = saved.get(name, "absent"), current.get(name, "absent")
            if before != after:
                differences.append(f"  CONFIG_{name}: approved {before}, got {after}")
        raise ValueError(
            "configuration changed outside kbuildlab; reapply with config --fragment\n" + "\n".join(differences)
        )
    current_kernel = kernel_version(args.source)
    if not args.refresh and current_kernel != state["kernel"]:
        raise ValueError(
            f".config was verified with Linux {state['kernel']}; run kbuildlab config for Linux {current_kernel}"
        )


def fragment(args):
    state = json.loads(args.state.read_text())
    for name, raw in state["requested"].items():
        print(Request(**raw).line(name))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    select = sub.add_parser("plan")
    select.add_argument("--release")
    select.add_argument("--keep-release", action="store_true")
    select.add_argument("--fragment", type=Path, action="append", default=[])
    select.add_argument("--reset", action="store_true")
    select.add_argument("--previous", type=Path, required=True)
    select.add_argument("--output", type=Path, required=True)
    compare = sub.add_parser("changed")
    compare.set_defaults(release=None, keep_release=True, fragment=[], reset=False)
    for p in (select, compare):
        p.add_argument("--arch", choices=("x86_64", "arm64", "riscv64"), required=True)
        p.add_argument("--storage")
        p.add_argument("--llvm", action="store_true")
    check = sub.add_parser("verify")
    check.add_argument("--stage", default="Kconfig read-back")
    check.add_argument("--seal", action="store_true")
    gate = sub.add_parser("guard")
    gate.add_argument("--refresh", action="store_true")
    show = sub.add_parser("fragment")
    show.add_argument("--state", type=Path, required=True)
    for p in (check, gate):
        p.add_argument("--config", type=Path, required=True)
    for p in (select, compare, check, gate):
        p.add_argument("--source", type=Path, required=True)
        p.add_argument("--state", type=Path, required=True)
    args = parser.parse_args()
    if args.cmd == "changed":
        args.previous = args.state
    try:
        {"plan": plan, "changed": changed, "verify": verify, "guard": guard, "fragment": fragment}[args.cmd](args)
    except (KeyError, OSError, ValueError) as e:
        print(f"config: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
