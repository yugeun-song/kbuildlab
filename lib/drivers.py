#!/usr/bin/env python3
"""Build the device drivers a tree's guests use, and leave the rest unbuilt.

    drivers.py trim   --source SRC --srcarch A --config FULL --work DIR --olddefconfig CMD
                      [--needs FILE] [--named FILE...]
    drivers.py untrim --config FILE --work DIR
    drivers.py needs  --source SRC --srcarch A --config FULL --profile NAME --walk JSON --bound FILE [-- OPTION...]
    drivers.py check  --needs FILE --profile NAME --bound FILE
    drivers.py gone   --old FILE --new FILE
    drivers.py dmesg  --source SRC --profile NAME --console FILE --scan FILE --new FILE
    drivers.py show   --work DIR [--dropped|--json]
    drivers.py why    --source SRC --srcarch A --config CFG --work DIR --symbol S [--needs FILE] [--named FILE...]
    drivers.py reference --source SRC --ref OBJTREE --dry FILE --out FILE

A hardware driver is a symbol defined under drivers/ or sound/ whose objects
declare a device ID table, register no bus and bind by more than
driver_override.  trim turns off each one no guest bound and no preset or
fragment names, then each library or driver core that can be a module and whose
every user is off, lets olddefconfig settle the rest, and gives back any it must keep so that
nothing outside drivers/ and sound/ and nothing bound or named changes.
What belongs to a subsystem rather than to a vendor stays: a driver that binds
by a standard's own IDs or lies in a core subsystem's directory, and a library
that many directories use (Model.subsystem).
"""

import argparse
import bisect
import glob
import hashlib
import json
import mmap
import os
import re
import shlex
import struct
import subprocess
import sys

AREAS = ("drivers/", "sound/")
ON = ("y", "m")
TOKEN = re.compile(r"[A-Za-z0-9_]+")
NOT_SYMBOL = re.compile(r"[0-9]+|0[xX][0-9a-fA-F]+|[ymn]|on|if")
QUOTED = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'")
MACRO = re.compile(r"\$\([^()]*\)")
LINE_ON = re.compile(r"^CONFIG_([A-Za-z0-9_]+)=(.*)$")
LINE_OFF = re.compile(r"^# CONFIG_([A-Za-z0-9_]+) is not set$")
TYPES = {"bool", "boolean", "tristate", "string", "hex", "int", "def_bool", "def_tristate"}
SOURCES = {"source": (False, False), "rsource": (True, False), "osource": (False, True), "orsource": (True, True)}
CONFIG_REF = re.compile(r"CONFIG_([A-Za-z0-9_]+)")
TABLE = re.compile(
    rb"\bMODULE_DEVICE_TABLE\s*\(|\.(?:of|acpi)_match_table\s*=\s*(?!NULL\b)\w|\b\w*device_table!\s*[({\[]|\bdevice_table:\s*\["
)
BUS = re.compile(rb"\bbus_register\s*\(")
OVERRIDE = re.compile(rb"\boverride_only\b|\bPCI_DRIVER_OVERRIDE_DEVICE_\w+\s*\(")
# What a standard defines and no vendor does: a virtio device, an input handler
# or serio port, an ACPI or PNP ID of the specification's own, a PCI or USB class.
STANDARD = re.compile(
    rb"\bMODULE_DEVICE_TABLE\s*\(\s*(?:virtio|input|serio)\b|\"(?:ACPI|PNP)[0-9A-F]{4}\""
    rb"|\bPCI_DEVICE_CLASS\s*\(\s*PCI_CLASS_|\bUSB_INTERFACE_INFO\s*\(\s*USB_CLASS_"
)
# The names that a header gives to such an ID, and the entry of a match table that uses one.
ID_NAME = re.compile(rb"^[ \t]*#[ \t]*define[ \t]+(\w+)[ \t]+\"(?:ACPI|PNP)[0-9A-F]{4}\"", re.M)
ID_ENTRY = re.compile(rb"\{\s*(?:\.id\s*=\s*)?([A-Z]\w+)\s*[,}]")
COMPATIBLE = re.compile(rb"\.compatible\s*=\s*\"([^\"]+)\"")
CORE_DIRS = re.compile(r"drivers/(?:acpi|cxl|dax|firmware/efi|nvdimm|nvme|pci|pnp)/")
VENDOR_DIRS = re.compile(
    r"drivers/(?:mfd|misc|platform|soc|staging|pci/(?:controller|dwc|host|switch)|media/(?:dvb-frontends|i2c|tuners))/"
)
WIDE = 8  # directories whose Kconfig uses a library, from which it counts as a subsystem's
HOST_UNITS = 4  # the most driver units worth building for a library that has no prompt of its own
SKIP_TOP = {"Documentation", "LICENSES", "arch", "include", "scripts", "tools"}
NOT_COMPOSITE = {"obj", "lib", "subdir", "always", "extra", "targets", "hostprogs", "userprogs", "clean", "dtb", "dtbo"}


def expr_symbols(text):
    text = QUOTED.sub(" ", text)
    while "$(" in text:
        shorter = MACRO.sub(" ", text)
        if shorter == text:
            break
        text = shorter
    return {t for t in TOKEN.findall(text) if not NOT_SYMBOL.fullmatch(t)}


def split_if(text):
    text = text.strip()
    prompt = QUOTED.match(text)
    rest = text[prompt.end() :] if prompt else text
    m = re.search(r"\bif\b", rest)
    return (bool(prompt), rest, "") if not m else (bool(prompt), rest[: m.start()], rest[m.end() :])


def is_on(value):
    return value in ON


class Config:
    def __init__(self, path):
        with open(path, encoding="utf-8", errors="replace") as f:
            self.lines = f.read().splitlines()
        self.value = {}
        for line in self.lines:
            m = LINE_ON.match(line)
            if m:
                self.value[m.group(1)] = m.group(2)
                continue
            m = LINE_OFF.match(line)
            if m:
                self.value[m.group(1)] = "n"

    def on(self, sym):
        return is_on(self.value.get(sym))

    def state(self, sym):
        v = self.value.get(sym)
        return "n" if v is None else v

    def text(self, off=()):
        out = []
        for line in self.lines:
            m = LINE_ON.match(line)
            out.append("# CONFIG_%s is not set" % m.group(1) if m and m.group(1) in off else line)
        return "\n".join(out) + "\n"

    def digest(self):
        return hashlib.sha1(("\n".join(self.lines) + "\n").encode()).hexdigest()


class Symbol:
    __slots__ = ("name", "type", "prompted", "files", "deps", "defaults", "selected_by", "implied_by")

    def __init__(self, name):
        self.name = name
        self.type = None
        self.prompted = False
        self.files = set()
        self.deps = set()
        self.defaults = set()
        self.selected_by = set()
        self.implied_by = set()


class Kconfig:
    def __init__(self, src, srcarch):
        self.src = src
        self.env = {"SRCARCH": srcarch, "ARCH": srcarch, "HEADER_ARCH": srcarch, "srctree": src}
        self.syms = {}
        self.read("Kconfig", [])

    def sym(self, name):
        s = self.syms.get(name)
        if s is None:
            s = self.syms[name] = Symbol(name)
        return s

    def paths(self, raw, here, relative):
        raw = QUOTED.match(raw.strip())
        raw = raw.group(0)[1:-1] if raw else ""
        raw = re.sub(r"\$\((\w+)\)|\$(\w+)", lambda m: self.env.get(m.group(1) or m.group(2), ""), raw)
        base = raw if os.path.isabs(raw) else os.path.join(self.src, os.path.dirname(here) if relative else "", raw)
        return [os.path.relpath(p, self.src) for p in sorted(glob.glob(base))]

    def read(self, rel, stack):
        try:
            with open(os.path.join(self.src, rel), encoding="utf-8", errors="replace") as f:
                lines = f.read().replace("\\\n", " ").split("\n")
        except OSError:
            return
        cur = None
        i = 0
        while i < len(lines):
            text = lines[i].strip()
            i += 1
            if not text or text.startswith("#"):
                continue
            parts = text.split(None, 1)
            word, rest = parts[0], parts[1].strip() if len(parts) > 1 else ""
            if word in ("help", "---help---"):
                i = self.skip_help(lines, i)
                continue
            if word in ("config", "menuconfig"):
                cur = self.sym(rest.split()[0])
                cur.files.add(rel)
                for frame in stack:
                    cur.deps |= frame[1]
            elif word in ("choice", "menu"):
                cur = (word, set())
                stack.append(cur)
            elif word == "if":
                stack.append(("if", expr_symbols(rest)))
                cur = None
            elif word in ("endchoice", "endmenu", "endif"):
                kind = {"endchoice": "choice", "endmenu": "menu", "endif": "if"}[word]
                for j in range(len(stack) - 1, -1, -1):
                    if stack[j][0] == kind:
                        del stack[j]
                        break
                cur = None
            elif word in SOURCES:
                relative, _ = SOURCES[word]
                for p in self.paths(rest, rel, relative):
                    self.read(p, stack)
                cur = None
            elif word in ("comment", "mainmenu"):
                cur = ("comment", set())
            else:
                self.prop(cur, word, rest)

    @staticmethod
    def skip_help(lines, i):
        first = None
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
                continue
            width = len(line.expandtabs(8)) - len(line.expandtabs(8).lstrip())
            if first is None:
                first = width
            if width < first or width == 0:
                return i
            i += 1
        return i

    def prop(self, cur, word, rest):
        if cur is None:
            return
        if isinstance(cur, tuple):
            if word == "depends" or word == "visible":
                cur[1].update(expr_symbols(re.sub(r"^(on|if)\b", "", rest)))
            return
        if word in TYPES:
            cur.type = cur.type or ("bool" if word in ("boolean", "def_bool") else word.replace("def_", ""))
            if word.startswith("def_"):
                cur.defaults |= expr_symbols(rest)
            else:
                prompted, _, cond = split_if(rest)
                cur.prompted |= prompted
                cur.deps |= expr_symbols(cond)
        elif word == "prompt":
            cur.prompted = True
            cur.deps |= expr_symbols(split_if(rest)[2])
        elif word == "depends":
            cur.deps |= expr_symbols(re.sub(r"^on\b", "", rest))
        elif word == "default":
            cur.defaults |= expr_symbols(rest)
        elif word in ("select", "imply"):
            target = rest.split()[0] if rest.split() else ""
            if TOKEN.fullmatch(target):
                t = self.sym(target)
                (t.selected_by if word == "select" else t.implied_by).add(cur.name)
                t.defaults |= expr_symbols(split_if(rest)[2])

    def area(self, name):
        s = self.syms.get(name)
        return bool(s and s.files) and all(f.startswith(AREAS) for f in s.files)


class Kbuild:
    def __init__(self, src, srcarch):
        self.src = src
        self.comps = {}
        self.members = {}
        self.parents = {}
        roots = [
            d
            for d in sorted(os.listdir(src))
            if d not in SKIP_TOP and not d.startswith(".") and os.path.isdir(os.path.join(src, d))
        ]
        roots.append("arch/" + srcarch)
        todo = []
        for r in roots:
            self.parents.setdefault(r, []).append((None, frozenset()))
            todo.append(r)
        while todo:
            d = todo.pop()
            if d in self.comps:
                continue
            subdirs = self.parse(d)
            for gate, sub in subdirs:
                self.parents.setdefault(sub, []).append((d, gate))
                todo.append(sub)
        self.owners_memo = {}
        self.flags_memo = {}
        self.by_sym = {}
        self.dirs_by_sym = {}
        for d, comps in self.comps.items():
            for name, gates in comps.items():
                for s in self.owners((d, name)):
                    self.by_sym.setdefault(s, set()).add((d, name))
        for d, ps in self.parents.items():
            for _, gate in ps:
                for s in gate:
                    self.dirs_by_sym.setdefault(s, set()).add(d)
        self.members_by_sym = {}
        for d, comp in self.members.items():
            for name, ms in comp.items():
                for gate, m in ms:
                    for s in gate:
                        self.members_by_sym.setdefault(s, set()).add((d, name + ".o", m))

    def parse(self, d):
        comps, members, subdirs = {}, {}, []
        self.comps[d] = comps
        self.members[d] = members
        path = next(
            (p for p in (os.path.join(self.src, d, n) for n in ("Kbuild", "Makefile")) if os.path.isfile(p)), None
        )
        if path is None:
            return subdirs
        values = {}
        self.read_make(path, d, [], values, 0)
        for key in ("obj-y", "lib-y", "core-y", "drivers-y", "libs-y", "net-y", "init-y", "virt-y"):
            for gate, t in self.expand(values, key, d):
                if t.endswith("/"):
                    subdirs.append((gate, os.path.normpath(os.path.join(d, t))))
                elif t.endswith(".o"):
                    comps.setdefault(t, []).append(gate)
        for name in list(comps):
            prefix = name[:-2]
            ms = self.expand(values, prefix + "-y", d) + self.expand(values, prefix + "-objs", d)
            if ms:
                members[prefix] = [(g, t) for g, t in ms if t.endswith(".o")]
        return subdirs

    def read_make(self, path, d, frames, values, depth):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read().replace("\\\n", " ")
        except OSError:
            return
        for line in text.split("\n"):
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            word = line.split(None, 1)[0]
            if word in ("ifdef", "ifndef", "ifeq", "ifneq"):
                frames.append(self.condition(word, line))
                continue
            if word == "else":
                if frames:
                    frames[-1] = frozenset()
                continue
            if word == "endif":
                if frames:
                    frames.pop()
                continue
            if word in ("include", "-include", "sinclude") and depth < 8:
                for raw in line.split()[1:]:
                    inc = self.string(values, raw, d)
                    if "$" in inc:
                        continue
                    inc = inc if inc.startswith(self.src) else os.path.join(self.src, inc)
                    if os.path.isfile(inc):
                        self.read_make(inc, d, frames, values, depth + 1)
                continue
            m = re.match(r"^([^\s=:+?]+(?:\s[^\s=:+?]+)*?)\s*(\+=|:=|\?=|=)\s*(.*)$", line)
            if not m:
                continue
            name = m.group(1).strip()
            prefix, cond = self.split_var(name)
            if prefix is not None:
                if cond == "n":
                    continue
                key = prefix + ("-objs" if cond == "objs" else "-y")
                gate = frozenset(CONFIG_REF.findall(cond))
            else:
                key, gate = name, frozenset()
            for f in frames:
                gate |= f
            if m.group(2) in (":=", "=") and not gate and prefix is None:
                values[key] = []
            values.setdefault(key, []).extend((gate, w) for w in self.words(m.group(3)))

    @staticmethod
    def words(text):
        out, cur, depth = [], "", 0
        for ch in text:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            if ch.isspace() and depth <= 0:
                if cur:
                    out.append(cur)
                cur = ""
            else:
                cur += ch
        if cur:
            out.append(cur)
        return out

    def string(self, values, text, d, depth=0):
        def ref(m):
            name = m.group(1) or m.group(2)
            if name in ("src", "obj"):
                return d
            if name == "srctree":
                return self.src
            if depth < 8 and name in values:
                return " ".join(self.string(values, w, d, depth + 1) for _, w in values[name])
            return m.group(0)

        return re.sub(r"\$\(([A-Za-z0-9_.-]+)\)|\$\{([A-Za-z0-9_.-]+)\}", ref, text)

    def expand(self, values, key, d, gate=frozenset(), depth=0):
        out = []
        if depth > 8:
            return out
        for g, w in values.get(key, ()):
            out += self.word(values, w, d, gate | g, depth)
        return out

    def word(self, values, w, d, gate, depth):
        m = re.fullmatch(r"\$[({]([A-Za-z0-9_.-]+)[)}]", w)
        if m:
            return self.expand(values, m.group(1), d, gate, depth + 1)
        m = re.fullmatch(r"\$\(addprefix\s+([^,]*),(.*)\)", w, re.S)
        if m:
            pre = self.string(values, m.group(1).strip(), d)
            inner = []
            for x in self.words(m.group(2)):
                inner += self.word(values, x, d, gate, depth + 1)
            return [(g, pre + t) for g, t in inner] if "$" not in pre else []
        w = self.string(values, w, d)
        if "$" in w:
            return []
        for lead in (d + "/", "./"):
            if w.startswith(lead):
                w = w[len(lead) :]
        return [(gate, t) for t in w.split()]

    @staticmethod
    def condition(word, line):
        syms = CONFIG_REF.findall(line)
        if not syms or word == "ifndef":
            return frozenset()
        if word == "ifdef":
            return frozenset(syms)
        m = re.match(r"(ifeq|ifneq)\s*\(\s*\$\(CONFIG_(\w+)\)\s*,\s*(\w*)\s*\)", line)
        if m and ((m.group(1) == "ifeq" and m.group(3) in ON) or (m.group(1) == "ifneq" and m.group(3) in ("", "n"))):
            return frozenset([m.group(2)])
        return frozenset()

    @staticmethod
    def split_var(var):
        var = var.strip()
        i = var.find("-$(")
        if i > 0:
            return var[:i], var[i + 1 :]
        m = re.fullmatch(r"(.+)-(y|m|objs|n)", var)
        return (m.group(1), m.group(2)) if m else (None, None)

    def dir_owners(self, d, seen=None):
        seen = seen or set()
        if d in seen:
            return set()
        seen.add(d)
        out = set()
        for parent, gate in self.parents.get(d, ()):
            out |= gate if gate else (self.dir_owners(parent, seen) if parent else set())
        return out

    def owners(self, comp):
        if comp in self.owners_memo:
            return self.owners_memo[comp]
        d, name = comp
        gates = self.comps[d].get(name, [])
        out = set()
        for g in gates:
            out |= g if g else self.dir_owners(d)
        self.owners_memo[comp] = out
        return out

    def dir_on(self, d, cfg, memo):
        if d in memo:
            return memo[d]
        memo[d] = False
        memo[d] = any(
            all(cfg.on(s) for s in g) and (p is None or self.dir_on(p, cfg, memo)) for p, g in self.parents.get(d, ())
        )
        return memo[d]

    def built(self, cfg):
        memo = {}
        out = {}
        for d, comps in self.comps.items():
            if not self.dir_on(d, cfg, memo):
                continue
            for name, gates in comps.items():
                if any(all(cfg.on(s) for s in g) for g in gates):
                    out[(d, name)] = self.units((d, name), cfg)
        return out

    def units(self, comp, cfg):
        d, name = comp
        ms = self.members[d].get(name[:-2])
        if ms is None:
            return [os.path.join(d, name)]
        seen = []
        for g, m in ms:
            if all(cfg.on(s) for s in g):
                u = os.path.normpath(os.path.join(d, m))
                if u not in seen:
                    seen.append(u)
        return seen

    def source(self, unit):
        stem = unit[:-2]
        for ext in (".c", ".S", ".rs"):
            if os.path.isfile(os.path.join(self.src, stem + ext)):
                return stem + ext
        return None

    def flags(self, unit):
        if unit in self.flags_memo:
            return self.flags_memo[unit]
        src = self.source(unit)
        found = (False, False, False)
        if src:
            try:
                with open(os.path.join(self.src, src), "rb") as f:
                    data = f.read()
                found = (bool(TABLE.search(data)), bool(BUS.search(data)), bool(OVERRIDE.search(data)))
            except OSError:
                pass
        self.flags_memo[unit] = found
        return found


class Model:
    def __init__(self, src, srcarch, full):
        self.src = src
        self.kc = Kconfig(src, srcarch)
        self.kb = Kbuild(src, srcarch)
        self.full = full
        self.built_full = self.kb.built(full)
        self.unit_comp = {}
        for comp, units in self.built_full.items():
            for u in units:
                self.unit_comp.setdefault(u, comp)
        self.hw_memo = {}
        self.cost_memo = {}
        self.req_memo = {}
        self.users_memo = None
        self.reach_memo = None
        self.ids_memo = None

    def gated(self, sym):
        return [c for c in self.kb.by_sym.get(sym, ()) if c in self.built_full]

    def hardware(self, sym):
        if sym in self.hw_memo:
            return self.hw_memo[sym]
        ok = False
        if self.kc.area(sym):
            comps = self.gated(sym)
            flags = [[self.kb.flags(u) for u in self.built_full[c]] for c in comps]
            ok = (
                bool(flags)
                and all(any(f[0] for f in fs) for fs in flags)
                and not any(f[1] or f[2] for fs in flags for f in fs)
            )
        self.hw_memo[sym] = ok
        return ok

    def cost(self, sym):
        if sym not in self.cost_memo:
            units = {u for c in self.gated(sym) for u in self.built_full[c]}
            for d in self.kb.dirs_by_sym.get(sym, ()):
                units |= {u for c, us in self.built_full.items() if c[0] == d or c[0].startswith(d + "/") for u in us}
            units |= {os.path.normpath(os.path.join(d, m)) for d, _, m in self.kb.members_by_sym.get(sym, ())}
            self.cost_memo[sym] = len(units)
        return self.cost_memo[sym]

    def gates_anything(self, sym):
        return bool(self.kb.by_sym.get(sym) or self.kb.dirs_by_sym.get(sym) or self.kb.members_by_sym.get(sym))

    def required_by_built(self, sym, deps):
        """Whether any built C unit owned by deps asserts CONFIG_<sym> via
        WARN_ON/BUG_ON/BUILD_BUG_ON(!IS_ENABLED(...))."""
        key = (sym, tuple(sorted(deps)))
        if key in self.req_memo:
            return self.req_memo[key]
        rx = re.compile(
            rb"\b(?:WARN_ON|BUG_ON|BUILD_BUG_ON)\w*\s*\([^;\n]*!\s*IS_ENABLED\s*\(\s*CONFIG_"
            + sym.encode("ascii")
            + rb"\b"
        )
        found = False
        seen = set()
        for d in deps:
            for c in self.gated(d):
                for u in self.built_full[c]:
                    if not u.endswith(".o") or u in seen:
                        continue
                    seen.add(u)
                    path = os.path.join(self.src, u[:-2] + ".c")
                    try:
                        with open(path, "rb") as f:
                            if rx.search(f.read()):
                                found = True
                                break
                    except OSError:
                        pass
                if found:
                    break
            if found:
                break
        self.req_memo[key] = found
        return found

    def submember_only(self, sym, accepted):
        if self.kb.by_sym.get(sym) or self.kb.dirs_by_sym.get(sym):
            return False
        for d, comp, _ in self.kb.members_by_sym.get(sym, ()):
            if not self.kb.owners((d, comp)) & accepted:
                return False
        return True

    def users(self, sym):
        if self.users_memo is None:
            memo = self.users_memo = {}
            for y in self.kc.syms.values():
                if not self.full.on(y.name):
                    continue
                if y.prompted or any(self.full.on(z) for z in y.selected_by):
                    for x in y.deps:
                        memo.setdefault(x, set()).add(y.name)
            for x in self.kc.syms.values():
                for y in x.selected_by | x.implied_by:
                    if self.full.on(y):
                        memo.setdefault(x.name, set()).add(y)
        return self.users_memo.get(sym, set())

    def reach(self, sym):
        """How many directories' Kconfig files depend on, select or imply sym."""
        if self.reach_memo is None:
            memo = self.reach_memo = {}
            for y in self.kc.syms.values():
                dirs = {os.path.dirname(f) for f in y.files}
                for x in y.deps:
                    memo.setdefault(x, set()).update(dirs)
                for x in y.selected_by | y.implied_by:
                    if x in self.kc.syms:
                        memo.setdefault(y.name, set()).update(os.path.dirname(f) for f in self.kc.syms[x].files)
        return len(self.reach_memo.get(sym, ()))

    def standard_ids(self):
        if self.ids_memo is None:
            self.ids_memo = set()
            for path in glob.glob(os.path.join(glob.escape(self.src), "include/acpi/**/*.h"), recursive=True):
                with open(path, "rb") as f:
                    self.ids_memo.update(ID_NAME.findall(f.read()))
        return self.ids_memo

    def binds(self, sym):
        """What a driver's match tables name: "standard", "vendor" (device tree
        names with a vendor's prefix and nothing standard), or None."""
        names = set()
        for comp in self.gated(sym):
            for u in self.built_full[comp]:
                path = self.kb.source(u)
                if not path:
                    continue
                with open(os.path.join(self.src, path), "rb") as f:
                    data = f.read()
                if STANDARD.search(data) or self.standard_ids().intersection(ID_ENTRY.findall(data)):
                    return "standard"
                names.update(COMPATIBLE.findall(data))
        if not names:
            return None
        return "vendor" if any(b"," in n and not n.startswith(b"pciclass,") for n in names) else "standard"

    def subsystem(self, sym):
        """Why sym is a subsystem's own code rather than a vendor's, or None."""
        s = self.kc.syms.get(sym)
        if s is None or not self.kc.area(sym) or "_VENDOR_" in sym or any(VENDOR_DIRS.match(f) for f in s.files):
            return None
        if self.hardware(sym):
            binds = self.binds(sym)
            if binds == "standard":
                return "it binds by a standard's IDs, not a vendor's"
            if binds is None and all(CORE_DIRS.match(f) for f in s.files):
                return "it belongs to %s" % os.path.dirname(sorted(s.files)[0])
            return None
        if self.gates_anything(sym) and self.reach(sym) >= WIDE:
            return "%d directories use it" % self.reach(sym)
        return None

    def libraries(self, keep):
        return {
            s
            for s, sym in self.kc.syms.items()
            if sym.prompted
            and sym.type == "tristate"
            and s not in keep
            and self.full.on(s)
            and self.kc.area(s)
            and self.gates_anything(s)
            and not self.hardware(s)
            and self.users(s)
        }


def named_symbols(paths):
    out = set()
    for p in paths:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.lstrip().startswith("KCONFIG="):
                    out |= set(CONFIG_REF.findall(line.split("#", 1)[0]))
                    continue
                m = re.match(r"^\s*CONFIG_([A-Za-z0-9_]+)\s*=\s*(\S+)", line)
                if m and m.group(2).strip("\"'") in ON:
                    out.add(m.group(1))
    return out


NEED_KINDS = ("driver", "use", "module")


def read_needs(path, kinds=NEED_KINDS):
    rows = []
    if not path or not os.path.isfile(path):
        return rows
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t") if "\t" in line else line.split()
            if parts and parts[0] in kinds:
                rows.append(parts + ["-"] * (7 - len(parts)))
    return rows


def read_bound(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) == 3:
                rows.append(p)
    return rows


def resolve_needs(model, rows):
    syms, unresolved = set(), []
    for row in rows:
        named = [s for s in row[5].split(",") if s != "-"]
        found = {s for s in named if s in model.kc.syms and model.kc.syms[s].files}
        if not found and row[6] != "-":
            for obj in row[6].split(","):
                comp = model.unit_comp.get(obj) or (os.path.dirname(obj), os.path.basename(obj))
                if comp[1] in model.kb.comps.get(comp[0], {}):
                    found |= {s for s in model.kb.owners(comp) if model.full.on(s)}
        if named and not found:
            unresolved.append(row)
        syms |= found
    return syms, unresolved


class Trim:
    def __init__(self, model, keep, needs, named, run):
        self.m = model
        self.keep = keep
        self.needs = needs
        self.named = named
        self.run = run
        self.restored = {}
        self.rounds = 0
        self.orphans = 0
        self.libraries = set()
        self.core = {}

    def price(self, sym, T, drop, memo):
        """The drivers of drop whose return turns sym on, those of the fewest
        units where Kconfig offers a choice, or None when no return does."""
        if T.on(sym):
            return frozenset()
        if sym in memo:
            return memo[sym]
        memo[sym] = None
        s = self.m.kc.syms[sym]
        back = frozenset({sym} & drop)
        if not back and not s.prompted:
            offers = [self.price(x, T, drop, memo) for x in sorted(s.selected_by | s.implied_by) if self.m.full.on(x)]
            offers = [o for o in offers if o is not None]
            if not offers:
                return None
            back = min(offers, key=lambda o: (self.units(o), sorted(o)))
        for d in sorted(s.deps):
            if self.m.full.on(d):
                more = self.price(d, T, drop, memo)
                if more is None:
                    return None
                back |= more
        memo[sym] = back
        return back

    def units(self, syms):
        return sum(self.m.cost(x) for x in syms)

    def hosts(self, T, drop):
        """The drivers to give back for the subsystem libraries T has off: one
        without a prompt is on only while some driver selects it, so it stays
        when a driver of at most HOST_UNITS units does."""
        out = {}
        memo = {}
        for s in sorted(self.core):
            if T.on(s) or self.m.hardware(s) or self.m.kc.syms[s].prompted:
                continue
            back = self.price(s, T, drop, memo)
            if back and self.units(back) <= HOST_UNITS:
                for x in back:
                    out.setdefault(x, "shared %s" % s)
        return out

    def helper(self, s, accepted, pending):
        """Whether s, outside drivers/ and sound/, is a helper only drivers that
        went asked for: no prompt, no object but a library routine's of lib/,
        and no other selector."""
        sym = self.m.kc.syms[s]
        if sym.prompted or (self.m.gates_anything(s) and not all(f.startswith("lib/") for f in sym.files)):
            return False
        by = {x for x in sym.selected_by | sym.implied_by if self.m.full.on(x)}
        if not by or not by <= accepted | pending:
            return False
        return "wait" if by & pending else "ok"

    def blame(self, sym, T, drop, changed, seen):
        if sym in seen:
            return set()
        seen.add(sym)
        s = self.m.kc.syms.get(sym)
        if s is None:
            return set()
        lost = s.deps & changed
        if lost:
            out = set()
            for x in sorted(lost):
                out |= {x} if x in drop else self.blame(x, T, drop, changed, seen)
            return out
        selectors = sorted(
            (x for x in (s.selected_by | s.implied_by) if self.m.full.on(x) and (x in drop or x in changed)),
            key=lambda x: (self.m.cost(x), x),
        )
        for x in selectors:
            out = {x} if x in drop else self.blame(x, T, drop, changed, seen)
            if out:
                return out
        out = set()
        for x in sorted(s.defaults & changed):
            out |= {x} if x in drop else self.blame(x, T, drop, changed, seen)
        return out

    def judge(self, T, drop):
        F = self.m.full
        changed = {s for s in set(F.value) | set(T.value) if F.state(s) != T.state(s)}
        accepted = set(drop) & changed
        verdict = {}
        pending = sorted(changed - set(drop))
        while pending:
            progress = False
            later = []
            for s in pending:
                v = self.verdict(s, F, T, accepted, set(pending))
                if v == "wait":
                    later.append(s)
                    continue
                progress = True
                verdict[s] = v
                if v == "ok":
                    accepted.add(s)
            pending = later
            if not progress:
                for s in pending:
                    verdict[s] = "unresolved"
                break
        restore = {}
        for s, v in sorted(verdict.items()):
            if v == "ok":
                continue
            why = self.blame(s, T, drop, changed, set())
            if not why:
                raise SystemExit("drivers: %s changed (%s) and nothing turned off explains it" % (s, v))
            for x in why:
                restore.setdefault(x, "%s %s" % (v, s))
        if restore:
            return restore, changed, accepted, None
        built = self.m.kb.built(T)
        self.orphans = 0
        for comp in self.m.built_full:
            owners = self.m.kb.owners(comp)
            if comp in built or not owners or not all(T.on(s) for s in owners):
                continue
            chain = self.m.kb.dir_owners(comp[0])
            if chain & accepted:
                self.orphans += 1
                continue
            raise SystemExit("drivers: %s/%s is no longer built and nothing turned off explains it" % comp)
        return restore, changed, accepted, built

    def verdict(self, s, F, T, accepted, pending):
        if s in self.keep:
            return "keeps"
        if not F.on(s) and T.on(s):
            return "enables"
        sym = self.m.kc.syms.get(s)
        if sym is None:
            return "ok"
        if not self.m.kc.area(s):
            if F.state(s) == "y" and T.state(s) == "m":
                return "ok"
            return (not T.on(s) and self.helper(s, accepted, pending)) or "outside"
        if s in self.core and sym.prompted and not T.on(s):
            return "shared"
        if self.m.hardware(s):
            return "ok"
        if sym.deps & accepted:
            return "ok"
        if sym.deps & pending:
            return "wait"
        if not self.m.gates_anything(s) or T.on(s):
            if not T.on(s) and not sym.prompted and sym.selected_by and sym.deps:
                alive = [d for d in sym.deps if T.on(d)]
                if alive and self.m.required_by_built(s, alive):
                    return "invariant"
            return "ok"
        if self.m.submember_only(s, accepted):
            return "ok"
        self.libraries.add(s)
        return "ok"

    def settle(self, drop):
        drop = set(drop)
        while True:
            self.rounds += 1
            if self.rounds > 64:
                raise SystemExit("drivers: no settled configuration after 64 rounds")
            T = self.run(drop)
            restore, changed, accepted, built = self.judge(T, drop)
            if not restore:
                return T, drop, changed, accepted, built
            for x, why in restore.items():
                drop.discard(x)
                self.restored[x] = why


def olddefconfig_runner(command, work, full):
    cand = os.path.join(work, "candidate.config")

    def run(drop):
        with open(cand, "w") as f:
            f.write(full.text(drop))
        r = subprocess.run(
            shlex.split(command) + ["KCONFIG_CONFIG=" + cand, "KCONFIG_OVERWRITECONFIG=1", "olddefconfig"],
            stdout=subprocess.DEVNULL,
        )
        if r.returncode:
            raise SystemExit("drivers: olddefconfig failed with status %d" % r.returncode)
        return Config(cand)

    return run


def modules(built):
    return sum(1 for c in built if c[1].endswith(".o"))


def cmd_trim(a):
    os.makedirs(a.work, exist_ok=True)
    given = Config(a.config)
    full = olddefconfig_runner(a.olddefconfig, a.work, given)(set())
    if full.digest() != given.digest():
        print("settled      the full .config moved under olddefconfig; trimmed from what it settled to")
    model = Model(a.source, a.srcarch, full)
    needs, unresolved = resolve_needs(model, read_needs(a.needs))
    named = named_symbols(a.named or [])
    hw = sorted(s for s in model.kc.syms if full.on(s) and model.hardware(s))
    keep = {s for s in needs | named if full.on(s)}
    trim = Trim(model, keep, needs, named, olddefconfig_runner(a.olddefconfig, a.work, full))
    trim.core = {s: why for s in model.kc.syms if full.on(s) and s not in keep for why in [model.subsystem(s)] if why}
    libs = model.libraries(keep | set(trim.core))
    drop = set(hw) - keep - set(trim.core)
    while True:
        T, drop, changed, accepted, built = trim.settle(drop)
        unused = {s for s in libs - drop - set(trim.restored) if T.on(s) and not any(T.on(u) for u in model.users(s))}
        if unused:
            trim.libraries |= unused
            drop |= unused
            continue
        back = trim.hosts(T, drop)
        if not back:
            break
        trim.restored.update(back)
        trim.libraries -= set(back)
        drop -= set(back)
    hwset = set(hw)
    held = sorted(s for s in drop & hwset if T.on(s))
    dropped = sorted(s for s in drop & hwset if not T.on(s))
    area_units = lambda b: sum(len(u) for c, u in b.items() if (c[0] + "/").startswith(AREAS))  # noqa: E731
    with open(os.path.join(a.work, "full.config"), "w") as f:
        f.write("\n".join(full.lines) + "\n")
    with open(os.path.join(a.work, "guest.config"), "w") as f:
        f.write("\n".join(T.lines) + "\n")
    summary = {
        "full": full.digest(),
        "guest": T.digest(),
        "hardware": len(hw),
        "standard": sum(1 for s in trim.core if s in hwset and T.on(s)),
        "needed": sorted(needs & set(hw)),
        "named": sorted(named & set(hw)),
        "subsystem": {s: why for s, why in sorted(trim.core.items()) if T.on(s)},
        "held": {s: sorted(x for x in model.kc.syms[s].selected_by if T.on(x)) for s in held},
        "restored": {k: v for k, v in sorted(trim.restored.items()) if k in hwset},
        "dropped": dropped,
        "libraries": sorted(s for s in trim.libraries if not T.on(s)),
        "kept_libraries": {k: v for k, v in sorted(trim.restored.items()) if k not in hwset},
        "collateral": sorted(changed - set(drop)),
        "unresolved": [" ".join(r) for r in unresolved],
        "units": [area_units(model.built_full), area_units(built)],
        "objects": [modules(model.built_full), modules(built)],
        "rounds": trim.rounds,
        "orphans": trim.orphans,
        "costs": {k: model.cost(k) for k in trim.restored},
    }
    with open(os.path.join(a.work, "trim.json"), "w") as f:
        json.dump(summary, f, indent=1)
        f.write("\n")
    os.unlink(os.path.join(a.work, "candidate.config"))
    print(report_line(summary))
    hand_path = os.path.join(a.work, "hand.json")
    if os.path.isfile(hand_path):
        with open(hand_path) as f:
            hand = json.load(f)
        os.unlink(hand_path)
        for sym, v in sorted(hand.items()):
            if is_on(v) and not T.on(sym):
                print(
                    "hand-set     CONFIG_%s=%s is off again: nothing bound or named needs it; "
                    "apply it with kbuildlab config --fragment to keep it" % (sym, v)
                )
    for r in unresolved:
        print("unresolved   %s: %s is gone from this kernel; its device is held by the boot check" % (r[3], r[5]))
    return 0


def report_line(s):
    libs = s.get("libraries", [])
    return (
        "drivers      %d hardware driver(s): %d kept (%d bound, %d named, %d of subsystems, %d held on by Kconfig, %d given back), %d off%s; %d -> %d units in drivers/ and sound/"
        % (
            s["hardware"],
            s["hardware"] - len(s["dropped"]),
            len(s["needed"]),
            len(set(s["named"]) - set(s["needed"])),
            s.get("standard", 0),
            len(s["held"]),
            len(s["restored"]),
            len(s["dropped"]),
            " along with %d librar%s only they used" % (len(libs), "y" if len(libs) == 1 else "ies") if libs else "",
            s["units"][0],
            s["units"][1],
        )
    )


def cmd_untrim(a):
    summary_path = os.path.join(a.work, "trim.json")
    full_path = os.path.join(a.work, "full.config")
    guest_path = os.path.join(a.work, "guest.config")
    if not (os.path.isfile(summary_path) and os.path.isfile(full_path) and os.path.isfile(guest_path)):
        return 0
    cur = Config(a.config)
    guest = Config(guest_path)
    full = Config(full_path)
    if cur.digest() == full.digest():
        return 0
    edits = {s: cur.state(s) for s in set(cur.value) | set(guest.value) if cur.state(s) != guest.state(s)}
    lines = []
    seen = set()
    for line in full.lines:
        m = LINE_ON.match(line) or LINE_OFF.match(line)
        if m and m.group(1) in edits:
            s = m.group(1)
            seen.add(s)
            v = edits[s]
            lines.append("# CONFIG_%s is not set" % s if v == "n" else "CONFIG_%s=%s" % (s, v))
        else:
            lines.append(line)
    lines += ["CONFIG_%s=%s" % (s, v) for s, v in sorted(edits.items()) if s not in seen and v != "n"]
    with open(a.config, "w") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(a.work, "hand.json"), "w") as f:
        json.dump(edits, f)
    for s, v in sorted(edits.items()):
        print("hand-set     CONFIG_%s=%s in the trimmed .config, carried into the full one" % (s, v))
    return 0


class ElfSymbols:
    def __init__(self, path, wanted):
        self.found = {}
        with open(path, "rb") as f:
            m = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            shoff = struct.unpack_from("<Q", m, 0x28)[0]
            shentsize, shnum = struct.unpack_from("<HH", m, 0x3A)
            secs = [struct.unpack_from("<IIQQQQIIQQ", m, shoff + i * shentsize) for i in range(shnum)]
            tab = next(s for s in secs if s[1] == 2)
            strings = secs[tab[6]][4]
            targets = sorted(wanted)
            last_file = None

            def name_at(off):
                end = m.find(b"\0", strings + off)
                return m[strings + off : end].decode(errors="replace")

            view = memoryview(m)[tab[4] : tab[4] + tab[5]]
            for name, info, _, _, value, size in struct.iter_unpack("<IBBHQQ", view):
                kind = info & 0xF
                if kind == 4:
                    last_file = name_at(name)
                    continue
                if kind != 1 or not size:
                    continue
                i = bisect.bisect_left(targets, value)
                while i < len(targets) and targets[i] < value + size:
                    self.found[targets[i]] = (name_at(name), size, last_file if info >> 4 == 0 else None)
                    i += 1
            view.release()
        finally:
            m.close()


def defines(path, name, size):
    try:
        with open(path, "rb") as f:
            m = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    except (OSError, ValueError):
        return False
    try:
        if m[:4] != b"\x7fELF":
            return False
        shoff = struct.unpack_from("<Q", m, 0x28)[0]
        shentsize, shnum = struct.unpack_from("<HH", m, 0x3A)
        secs = [struct.unpack_from("<IIQQQQIIQQ", m, shoff + i * shentsize) for i in range(shnum)]
        tab = next((s for s in secs if s[1] == 2), None)
        if tab is None:
            return False
        strings = secs[tab[6]][4]
        want = name.encode()
        for nm, info, _, shndx, _, sz in struct.iter_unpack("<IBBHQQ", m[tab[4] : tab[4] + tab[5]]):
            if (
                (info & 0xF) == 1
                and shndx
                and sz == size
                and m[strings + nm : strings + nm + len(want) + 1] == want + b"\0"
            ):
                return True
        return False
    finally:
        m.close()


def module_paths(src):
    out = {}
    try:
        with open(os.path.join(src, "modules.order"), encoding="utf-8") as f:
            for line in f:
                p = line.strip()
                if p.startswith("kernel/"):
                    p = p[len("kernel/") :]
                p = re.sub(r"\.ko$", ".o", p)
                out[os.path.basename(p)[:-2].replace("-", "_")] = p
    except OSError:
        pass
    return out


def objects_named(src, base):
    out = []
    for d, dirs, files in os.walk(src):
        dirs[:] = [x for x in dirs if not x.startswith(".") and x not in ("Documentation", "tools", "scripts")]
        if base in files:
            out.append(os.path.relpath(os.path.join(d, base), src))
    return out


def cmd_needs(a):
    full = Config(a.config)
    model = Model(a.source, a.srcarch, full)
    with open(a.walk, encoding="utf-8") as f:
        walk = json.load(f)
    mods = module_paths(a.source)
    entries = [d for d in walk["drivers"] if d["devices"]] + walk.get("uses", [])
    syms = ElfSymbols(os.path.join(a.source, "vmlinux"), {d["addr"] for d in entries if not d.get("owner")})
    by_base = {}
    for u in model.unit_comp:
        src = model.kb.source(u)
        if src:
            by_base.setdefault(os.path.basename(src), []).append(u)
    globals_ = sorted({h[0] for h in syms.found.values() if h[2] is None})
    holders = {}
    if globals_:
        r = subprocess.run(
            ["grep", "-rlF", "--include=*.o"] + [x for g in globals_ for x in ("-e", g)] + [".", "--exclude=*.mod.o"],
            cwd=a.source,
            capture_output=True,
            text=True,
        )
        files = [os.path.normpath(p) for p in r.stdout.split() if not p.endswith((".mod.o", "built-in.o"))]
        for g in globals_:
            holders[g] = [p for p in files if p in model.unit_comp]

    def locate(entry):
        if entry.get("owner"):
            p = mods.get(entry["owner"].replace("-", "_"))
            return [p] if p else []
        hit = syms.found.get(entry["addr"])
        if not hit:
            return []
        name, size, file = hit
        pool = by_base.get(file, []) if file else holders.get(name, [])
        found = [u for u in pool if defines(os.path.join(a.source, u), name, size)][:1]
        if not found and file:
            found = [
                u for u in objects_named(a.source, file[:-2] + ".o") if defines(os.path.join(a.source, u), name, size)
            ][:1]
        return found

    def symbols_of(objs):
        out = set()
        for o in objs:
            comp = model.unit_comp.get(o) or (os.path.dirname(o), os.path.basename(o))
            if comp[1] in model.kb.comps.get(comp[0], {}):
                out |= {s for s in model.kb.owners(comp) if full.on(s)}
        return ",".join(sorted(out)) or "-"

    out = ["\t".join(("profile", a.profile, " ".join(a.options) or "-"))]
    unmapped = []
    for d in sorted(walk["drivers"], key=lambda x: (x["bus"], x["driver"])):
        if d["devices"]:
            objs = locate(d)
            if not objs:
                unmapped.append("%s/%s" % (d["bus"], d["driver"]))
            out.append(
                "\t".join(
                    (
                        "driver",
                        a.profile,
                        d["bus"],
                        d["driver"],
                        str(len(d["devices"])),
                        symbols_of(objs),
                        ",".join(objs) or "-",
                    )
                )
            )
    for u in walk.get("uses", []):
        objs = locate(u)
        out.append("\t".join(("use", a.profile, u["kind"], u["name"], "-", symbols_of(objs), ",".join(objs) or "-")))
    for name in sorted(walk.get("modules", [])):
        p = mods.get(name.replace("-", "_"))
        out.append("\t".join(("module", a.profile, "module", name, "-", symbols_of([p] if p else []), p or "-")))
    for bus, dev, driver in read_bound(a.bound):
        out.append("\t".join(("bound", a.profile, bus, dev, driver, "-", "-")))
    print("\n".join(out))
    for x in unmapped:
        print("drivers: %s is bound, and no object of this build defines it" % x, file=sys.stderr)
    return 1 if unmapped else 0


# Devices on the kernel's faux bus (drivers/base/faux.c) are software-only
# placeholders that always bind to the built-in faux_driver. They disappear
# whenever the subsystem that registers them (e.g. SND_SOC for snd-soc-dummy)
# is trimmed because no real hardware uses it, which is not a missing driver.
def bound_table(rows):
    devices, counts = {}, {}
    for _, profile, bus, dev, driver in rows:
        if bus == "faux":
            continue
        devices[(profile, bus, dev)] = driver
        counts[(profile, bus, driver)] = counts.get((profile, bus, driver), 0) + 1
    return devices, counts


def lost_between(need, got):
    nd, nc = bound_table(need)
    gd, gc = bound_table(got)
    return [
        (profile, "%s %s (%s)" % (bus, dev, driver))
        for (profile, bus, dev), driver in sorted(nd.items())
        if (profile, bus, dev) not in gd and gc.get((profile, bus, driver), 0) < nc[(profile, bus, driver)]
    ]


def cmd_check(a):
    need = [r[:5] for r in read_needs(a.needs, ("bound",)) if r[1] == a.profile]
    got = [("bound", a.profile, bus, dev, driver) for bus, dev, driver in read_bound(a.bound)]
    nd, nc = bound_table(need)
    gd, gc = bound_table(got)
    lost = [x for _, x in lost_between(need, got)]
    fresh = sorted("%s %s (%s)" % (k[1], k[2], v) for k, v in gd.items() if k not in nd and (k[0], k[1], v) not in nc)
    print(
        "bound        %s: %d of the %d device(s) the scan saw bound are bound%s"
        % (a.profile, len(nd) - len(lost), len(nd), ", and %d more" % len(fresh) if fresh else "")
    )
    for x in lost:
        print("lost         " + x)
    for x in fresh:
        print("new          " + x)
    return 1 if lost or not nd else 0


def cmd_gone(a):
    old = [r[:5] for r in read_needs(a.old, ("bound",))]
    new = [r[:5] for r in read_needs(a.new, ("bound",))]
    machines = {r[1] for r in new}
    gone = lost_between([r for r in old if r[1] in machines], new)
    for profile, x in gone:
        print("gone         %s: %s" % (profile, x))
    return 1 if gone else 0


STAMP = re.compile(r"\[\s*\d+\.\d+\]")
PRINTING = 0.02  # seconds
CUT_HERE = re.compile(r"-+\[ cut here \]-+")
DUMP = re.compile(r"\bCPU: \d+ (?:UID: \d+ )?PID: \d+ Comm: ")
DUMP_BODY = re.compile(
    r"(?:Modules linked in|Code|Hardware name|Tainted|task|Workqueue|Call [Tt]race):|-+\[ (?:cut here|end trace)\b"
    r"|(?:PC|LR) is at |(?:\[<[0-9a-f]+>\] )?(?:\? )?[\w.$]+\+0x[0-9a-f]+/0x[0-9a-f]+"
    r"|R[IS]P: [0-9a-f]{4}:|FS: +[0-9a-f]+\(|</?(?:TASK|IRQ|NMI|SOFTIRQ|EOI|#\w+)>"
)
REGISTER = re.compile(r"[A-Za-z][\w.]{0,9}\s*:\s*(?:\[<)?[0-9a-fA-F]{4,}(?:>\])?(?:\s+|$)")
TAINTED = re.compile(r"\bKBLT\|(\d+)\s*$")
TROUBLE = (
    ("panic", re.compile(r"Kernel panic")),
    ("virtio", re.compile(r"refuses features")),
    (
        "iommu fault",
        re.compile(r"DMAR: ?\[(?:DMA (?:Read|Write)|INTR-REMAP)|IO_PAGE_FAULT|smmu.*\bevent\b|iommu.*\bfault\b", re.I),
    ),
    ("deprecated", re.compile(r"deprecat", re.I)),
)


def taint_names(src):
    """Each taint bit's letter and name, as the kernel's own source states them."""
    bits, letters = {}, {}
    for rel in ("include/linux/panic.h", "include/linux/kernel.h", "kernel/panic.c"):
        try:
            with open(os.path.join(src, rel), encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        bits.update((n, int(b)) for n, b in re.findall(r"#define TAINT_(\w+)\s+(\d+)\b", text))
        letters.update(re.findall(r"(?:\{\s*TAINT_|TAINT_FLAG\()(\w+),\s*'(.)'", text))
    return {bits[n]: "%s (%s)" % (c, n) for n, c in letters.items() if n in bits}


def stamped(path):
    """A console's lines and the time of each (None where the kernel gave none)."""
    lines, times = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = STAMP.split(line)
            for part, at in zip(parts, [None] + [float(t.strip("[] ")) for t in STAMP.findall(line)]):
                if part.strip():
                    lines.append(part.strip())
                    times.append(at)
    return lines, times


def dump_line(line):
    """Whether a line is a dump's own.  Two CPUs print at once, so what the other
    one says can follow a register on the same line."""
    while line:
        if DUMP_BODY.match(line) or DUMP.search(line):
            return True
        register = REGISTER.match(line)
        if not register:
            return False
        line = line[register.end() :]
    return True


def warning_text(lines, times, at):
    """What the WARN() at line `at` was given to say.  A newer kernel prints it
    after its cut-here line, an older one right before it, so there a line that
    came earlier than an emulated console takes to print one is another's."""
    if not lines[at].startswith("WARNING: ") or at < 2:
        return None
    above = lines[at - 1]
    if CUT_HERE.match(lines[at - 2]):
        return above
    if CUT_HERE.match(above) and None not in (times[at], times[at - 2]) and times[at] - times[at - 2] <= PRINTING:
        return None if dump_line(lines[at - 2]) else lines[at - 2]
    return None


def console_trouble(path, names, said=None):
    """What a boot's console shows of trouble, as (kind, text): each stack dump
    by the line that caused it (the nearest above its header that is no dump's
    own, as two CPUs' dumps interleave), a panic, a virtio feature refused, an
    IOMMU fault, a deprecation, and the taint the guest reported.  said takes
    the text that comes with a warning."""
    lines, times = stamped(path)
    out = []
    for i, line in enumerate(lines):
        m = TAINTED.search(line)
        if m:
            v = int(m.group(1))
            if v:
                out.append(("taint", " ".join(names.get(b, "bit %d" % b) for b in range(v.bit_length()) if v >> b & 1)))
            continue
        if DUMP.search(line):
            j = i - 1
            while j >= 0 and dump_line(lines[j]):
                j -= 1
            out.append(("stack dump", lines[j] if j >= 0 else line))
            text = warning_text(lines, times, j)
            if text and said is not None:
                said[out[-1]] = text
            continue
        out += [(kind, line) for kind, rx in TROUBLE if rx.search(line)][:1]
    return out


UNKNOWN_SYSCALL = re.compile(r"^\S+\[\d+\]: syscall \d+$")


def trouble_key(kind, text):
    """What two boots' troubles share when they are one: the line without its
    numbers.  An unknown syscall's report, comm[pid]: syscall N, loses its task
    as well: whichever task hits the rate limit first reports it, under its own
    syscall number.  Any other line keeps its task, so another task's fault is
    new."""
    if UNKNOWN_SYSCALL.match(text):
        return (kind, "#[#]: syscall #")
    return (kind, re.sub(r"\d+", "#", text))


def cmd_dmesg(a):
    names = taint_names(a.source)
    said = {}
    now = console_trouble(a.console, names, said)
    try:
        before = {trouble_key(k, t) for k, t in console_trouble(a.scan, names)}
    except OSError:
        before = set()
    new, old = {}, {}
    for kind, text in now:
        to = old if trouble_key(kind, text) in before else new
        to[(kind, text)] = to.get((kind, text), 0) + 1
    with open(a.new + ".tmp", "w", encoding="utf-8") as f:
        f.writelines(
            "%s: %s%s%s\n"
            % (k, t, ", just after: " + said[k, t] if (k, t) in said else "", " (%d times)" % n if n > 1 else "")
            for (k, t), n in new.items()
        )
    os.replace(a.new + ".tmp", a.new)
    kinds = {}
    for (k, _), n in old.items():
        kinds[k] = kinds.get(k, 0) + n
    if kinds:
        print(
            "kernel       %s: %d line(s) the scan's boot printed too, so not the trim's (%s)"
            % (a.profile, sum(kinds.values()), ", ".join("%s %d" % kv for kv in sorted(kinds.items())))
        )
    elif not new:
        print(
            "kernel       %s: no stack dump, panic, refused virtio feature, IOMMU fault, deprecation or taint"
            % a.profile
        )
    return 0


REASONS = {
    "outside": "keeps %s, which lies outside drivers/ and sound/",
    "keeps": "%s, which a guest binds or a preset names, needs it",
    "shared": "keeps %s, a library that drivers in many directories use",
    "invariant": "keeps %s, which a built subsystem requires",
    "enables": "turning it off would turn %s on",
    "unresolved": "%s moves with it and could not be judged",
}


def reason(text):
    verdict, _, sym = text.partition(" ")
    return REASONS[verdict] % sym if verdict in REASONS else text


def held(selectors):
    if not selectors:
        return "its default keeps it on"
    return "%s select%s it" % (" and ".join(selectors), "s" if len(selectors) == 1 else "")


def cmd_show(a):
    with open(os.path.join(a.work, "trim.json"), encoding="utf-8") as f:
        s = json.load(f)
    if a.json:
        print(json.dumps(s, indent=1))
        return 0
    print(report_line(s))
    for k, label in (("needed", "bound"), ("named", "named")):
        if s[k]:
            print("%-12s %s" % (label, " ".join(s[k])))
    for k, v in s.get("subsystem", {}).items():
        print("subsystem    %s: %s" % (k, v))
    for k, v in s["held"].items():
        print("held         %s: %s" % (k, held(v)))
    for k, v in sorted(s["restored"].items(), key=lambda kv: (-s["costs"].get(kv[0], 0), kv[0])):
        n = s["costs"].get(k, 0)
        print("given back   %s (%d unit%s): %s" % (k, n, "" if n == 1 else "s", reason(v)))
    for k, v in s.get("kept_libraries", {}).items():
        print("kept         %s: %s" % (k, reason(v)))
    libs = s.get("libraries", [])
    if a.dropped:
        for k in s["dropped"]:
            print("off          " + k)
        for k in libs:
            print("off          %s, a library" % k)
    else:
        print(
            "off          %d driver(s) and %d librar%s; --dropped lists them"
            % (len(s["dropped"]), len(libs), "y" if len(libs) == 1 else "ies")
        )
    for r in s["unresolved"]:
        print("unresolved   " + r)
    return 0


def cmd_why(a):
    sym = a.symbol[len("CONFIG_") :] if a.symbol.startswith("CONFIG_") else a.symbol
    trim = None
    path = os.path.join(a.work, "trim.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            trim = json.load(f)
    cur = Config(a.config)
    full_path = os.path.join(a.work, "full.config")
    full = Config(full_path) if trim and os.path.isfile(full_path) else cur
    print(
        "CONFIG_%s    %s in .config%s"
        % (sym, cur.state(sym), "" if full is cur else ", %s in the full configuration" % full.state(sym))
    )
    said = False
    for row in read_needs(a.needs):
        if sym in row[5].split(","):
            what = (
                "%s %s, %s device(s)" % (row[2], row[3], row[4]) if row[0] == "driver" else "%s %s" % (row[2], row[3])
            )
            print("bound        on %s: %s (%s)" % (row[1], what, row[6]))
            said = True
    for p in a.named or []:
        if sym in named_symbols([p]):
            print("named        by %s" % p)
            said = True
    if trim:
        if sym in trim.get("subsystem", {}):
            print("subsystem    kept: %s" % trim["subsystem"][sym])
            said = True
        if sym in trim["held"]:
            print("held         turned off, but %s" % held(trim["held"][sym]))
            said = True
        if sym in trim["restored"]:
            print("given back   %s" % reason(trim["restored"][sym]))
            said = True
        if sym in trim["dropped"]:
            print("off          a hardware driver no guest binds and nothing names")
            said = True
        if sym in trim.get("libraries", []) and sym not in trim["collateral"]:
            print("off          a library or driver core whose every user is off")
            said = True
        if sym in trim.get("kept_libraries", {}):
            print("kept         %s" % reason(trim["kept_libraries"][sym]))
            said = True
    if said and not (trim and sym in trim["collateral"]):
        return 0
    model = Model(a.source, a.srcarch, full)
    s = model.kc.syms.get(sym)
    if s is None or not s.files:
        print("unknown      no Kconfig of this tree defines it")
        return 1
    print("defined      in %s" % ", ".join(sorted(s.files)))
    if trim and sym in trim["collateral"]:
        off = sorted(d for d in s.deps if d in trim["dropped"] or d in trim["collateral"])
        sel = sorted(x for x in s.selected_by | s.implied_by if x in trim["dropped"] or x in trim["collateral"])
        print("off          with %s" % ", ".join(off or sel or ["what it follows"]))
        return 0
    if not full.on(sym):
        print("built        no: the full configuration has it off")
        return 0
    if not model.kc.area(sym):
        print("built        yes: it lies outside drivers/ and sound/, which no trim touches")
        return 0
    comps = model.gated(sym)
    if not comps:
        print("built        yes: it gates no object of its own, so it is not a driver to turn off")
        return 0
    for c in sorted(comps):
        flags = [model.kb.flags(u) for u in model.built_full[c]]
        why = (
            "registers a bus"
            if any(f[1] for f in flags)
            else "binds by driver_override alone"
            if any(f[2] for f in flags)
            else "declares a device ID table"
            if any(f[0] for f in flags)
            else "declares no device ID table"
        )
        print("object       %s/%s %s" % (c[0], c[1], why))
    if model.hardware(sym):
        print("built        yes: a hardware driver a guest binds or a preset names")
        return 0
    users = sorted(u for u in model.users(sym) if cur.on(u))
    if users:
        print(
            "built        yes: %s use%s it"
            % (", ".join(users[:4]) + (" ..." if len(users) > 4 else ""), "s" if len(users) == 1 else "")
        )
    else:
        print("built        yes: nothing depends on it, so it stays as a feature of its own")
    return 0


def split_commands(line):
    parts, cur, quote, i = [], [], None, 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and i + 1 < len(line):
                cur.append(ch)
                i += 1
                ch = line[i]
        elif ch in "'\"":
            quote = ch
        elif ch == "\\" and i + 1 < len(line):
            cur.append(ch)
            i += 1
            ch = line[i]
        elif ch == ";":
            parts.append("".join(cur))
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def reference_units(dry, ksrc, ref):
    units, seen = [], set()
    with open(dry, encoding="utf-8", errors="replace") as f:
        for line in f:
            if " -c -o " not in line:
                continue
            for part in split_commands(line):
                try:
                    words = shlex.split(part)
                except ValueError:
                    continue
                if len(words) < 4 or "-c" not in words or "-o" not in words[:-1] or "-nostdinc" not in words:
                    continue
                src = words[-1]
                if not src.endswith(".c") or not os.path.isabs(src) or not src.startswith(ksrc + "/"):
                    continue
                rel = os.path.relpath(src, ksrc)
                if not rel.startswith(AREAS) or src in seen:
                    continue
                seen.add(src)
                fixed = [words[0], "-I" + os.path.join(ref, "include")]
                i = 1
                while i < len(words):
                    w = words[i]
                    for flag in ("-I", "-isystem", "-iquote", "-include"):
                        if w == flag and i + 1 < len(words):
                            path = words[i + 1]
                            fixed += [w, path if os.path.isabs(path) else os.path.normpath(os.path.join(ref, path))]
                            i += 2
                            break
                        if flag == "-I" and w.startswith("-I") and len(w) > 2:
                            path = w[2:]
                            fixed.append(
                                "-I" + (path if os.path.isabs(path) else os.path.normpath(os.path.join(ref, path)))
                            )
                            i += 1
                            break
                    else:
                        fixed.append(w)
                        i += 1
                units.append({"directory": ksrc, "file": src, "command": shlex.join(fixed)})
    return units


def cmd_reference(a):
    units = reference_units(a.dry, os.path.realpath(a.source), os.path.realpath(a.ref))
    with open(a.out + ".tmp", "w", encoding="utf-8") as f:
        json.dump(units, f)
    os.replace(a.out + ".tmp", a.out)
    print(
        "reference    %d compile(s) under %s, for what the build does not compile" % (len(units), " and ".join(AREAS))
    )
    return 0 if units else 1


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("trim")
    for o in ("--source", "--srcarch", "--config", "--work", "--olddefconfig"):
        t.add_argument(o, required=True)
    t.add_argument("--needs")
    t.add_argument("--named", nargs="*")
    u = sub.add_parser("untrim")
    u.add_argument("--config", required=True)
    u.add_argument("--work", required=True)
    n = sub.add_parser("needs")
    for o in ("--source", "--srcarch", "--config", "--profile", "--walk", "--bound"):
        n.add_argument(o, required=True)
    n.add_argument("options", nargs="*")
    c = sub.add_parser("check")
    for o in ("--needs", "--profile", "--bound"):
        c.add_argument(o, required=True)
    g = sub.add_parser("gone")
    for o in ("--old", "--new"):
        g.add_argument(o, required=True)
    k = sub.add_parser("dmesg")
    for o in ("--source", "--profile", "--console", "--scan", "--new"):
        k.add_argument(o, required=True)
    s = sub.add_parser("show")
    s.add_argument("--work", required=True)
    s.add_argument("--dropped", action="store_true")
    s.add_argument("--json", action="store_true")
    y = sub.add_parser("why")
    for o in ("--source", "--srcarch", "--config", "--work", "--symbol"):
        y.add_argument(o, required=True)
    y.add_argument("--needs")
    y.add_argument("--named", nargs="*")
    r = sub.add_parser("reference")
    for o in ("--source", "--ref", "--dry", "--out"):
        r.add_argument(o, required=True)
    a = ap.parse_args(argv)
    return {
        "trim": cmd_trim,
        "untrim": cmd_untrim,
        "needs": cmd_needs,
        "check": cmd_check,
        "gone": cmd_gone,
        "dmesg": cmd_dmesg,
        "show": cmd_show,
        "why": cmd_why,
        "reference": cmd_reference,
    }[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
