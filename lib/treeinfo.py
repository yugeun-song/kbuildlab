#!/usr/bin/env python3
"""What kbuildlab knows about its registered trees, read afresh from each tree
every time: the registry holds only tree.conf, and everything else -- the
kernel version, the commit, whether it is built, which guests run it -- is a
fact of the tree or of the host, so it is looked up rather than remembered.

    treeinfo.py list    [--json] [-q] [--narrow]
    treeinfo.py inspect ID [--json] [--format KEY]

A tree is named by its ID, the 16 hex digits of its registry directory, shown
as its first 12 or as many more as it takes to differ from every other tree,
or by its NAME from tree.conf (lib/common.sh's kbl_valid_name).

The registry, data and state directories come from the environment kbuildlab
sets (KBL_TREES, KBL_DATA_HOME, KBL_STATE_DIR)."""

import concurrent.futures
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time

TREES = os.environ.get("KBL_TREES") or os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kbuildlab", "trees"
)
DATA = os.environ.get("KBL_DATA_HOME") or os.path.join(
    os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "kbuildlab"
)
STATE = os.environ.get("KBL_STATE_DIR") or "/dev/shm"

ARCHES = {"arm64": "arm64", "aarch64": "arm64", "riscv64": "riscv64", "x86_64": "x86_64"}
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME_MAX = 32
NAME_RE = re.compile(r"[A-Za-z0-9._+][A-Za-z0-9._+-]*")
ID_LIKE = re.compile(r"[0-9a-fA-F]{4,16}")


def _tty():
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM", "dumb") != "dumb"


def _utf8():
    loc = os.environ.get("LC_ALL") or os.environ.get("LC_CTYPE") or os.environ.get("LANG") or ""
    return "utf-8" in loc.lower() or "utf8" in loc.lower()


COLOR = _tty()
OK, NO = ("✓", "✗") if _utf8() else ("+", "x")


def c(code, text):
    return "\033[%sm%s\033[0m" % (code, text) if COLOR else text


def conf_get(tree_dir, key):
    """kbl_tree_get's grammar (lib/common.sh), held to it by tests/tree-conf-vectors.json."""
    return conf_file_get(os.path.join(tree_dir, "tree.conf"), key)


def tree_boot(tree_dir, arch):
    """kbl_tree_boot (lib/common.sh): the tree's BOOT, else its arch's template's, else direct."""
    template = os.path.join(REPO, "templates", "tree.conf.%s" % arch)
    return conf_get(tree_dir, "BOOT") or (arch and conf_file_get(template, "BOOT")) or "direct"


def conf_file_get(path, key):
    """conf_get on any file in that grammar, such as a boards/<name>.conf."""
    line_re = re.compile(rf"^[ \t\r\f\v]*{re.escape(key)}[ \t\r\f\v]*=[ \t\r\f\v]*(.*)$")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = line_re.match(line.rstrip("\n"))
                if m:
                    v = m.group(1)
                    if v.startswith('"'):
                        return v[1:].split('"', 1)[0]
                    return v.split("#", 1)[0].rstrip(" \t\r\f\v")
    except OSError:
        pass
    return None


def conf_keys(tree_dir):
    out = []
    try:
        with open(os.path.join(tree_dir, "tree.conf"), encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
                if m and m.group(1) not in out:
                    out.append(m.group(1))
    except OSError:
        pass
    return out


def ids():
    try:
        return sorted(d for d in os.listdir(TREES) if os.path.isfile(os.path.join(TREES, d, "tree.conf")))
    except OSError:
        return []


def label(tid, every=None):
    every = ids() if every is None else every
    n = 12
    while n < len(tid) and any(o != tid and o[:n] == tid[:n] for o in every):
        n += 1
    return tid[:n]


def valid_name(name):
    """kbl_valid_name (lib/common.sh): what NAME may be."""
    return bool(name) and len(name) <= NAME_MAX and bool(NAME_RE.fullmatch(name)) and not ID_LIKE.fullmatch(name)


def resolve(word):
    w = word.lower()
    if re.fullmatch(r"[0-9a-f]{4,16}", w):
        hits = [t for t in ids() if t.startswith(w)]
        return hits[0] if len(hits) == 1 else None
    if not valid_name(word):
        return None
    hits = [t for t in ids() if conf_get(os.path.join(TREES, t), "NAME") == word]
    return hits[0] if len(hits) == 1 else None


def _git(src, *args):
    try:
        r = subprocess.run(["git", "--no-optional-locks", "-C", src, *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def makefile_version(src):
    v = {}
    try:
        with open(os.path.join(src, "Makefile"), encoding="utf-8", errors="replace") as f:
            for line in f.read(4096).splitlines():
                m = re.match(r"^\s*(VERSION|PATCHLEVEL|SUBLEVEL|EXTRAVERSION)\s*=\s*(.*?)\s*$", line)
                if m:
                    v[m.group(1)] = m.group(2)
    except OSError:
        return None
    if "VERSION" not in v:
        return None
    s = "%s.%s.%s" % (v.get("VERSION", "?"), v.get("PATCHLEVEL", "?"), v.get("SUBLEVEL", "0"))
    return s + v.get("EXTRAVERSION", "")


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def config_hash(cfg):
    """SHA-256 of a .config, or None when there is none."""
    try:
        with open(cfg, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def _config_value(cfg, key):
    try:
        with open(cfg, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith(key + "="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return None


def cc_label(cfg):
    """The compiler a .config was made with, as "gcc 16.0.1" or "clang 21.1.8".

    Kconfig writes the version of the compiler it ran as a number (160001), and
    0 for the other compiler.  A kernel older than 4.19 writes neither."""
    for family, key in (("clang", "CONFIG_CLANG_VERSION"), ("gcc", "CONFIG_GCC_VERSION")):
        code = _config_value(cfg, key) or ""
        if code.isdigit() and int(code):
            n = int(code)
            return "%s %d.%d.%d" % (family, n // 10000, n // 100 % 100, n % 100)
    return None


def _starttime(pid):
    try:
        with open("/proc/%s/stat" % pid) as f:
            rest = f.read().rsplit(") ", 1)[1].split()
        return None if rest[0] in ("Z", "X") else rest[19]
    except (OSError, IndexError):
        return None


def guests():
    """Live guests started by kbuildlab, by tree directory: the run-state files
    whose recorded qemu is still that process (pid and start time)."""
    out = {}
    try:
        files = [f for f in os.listdir(STATE) if f.startswith("kbl-run-") and f.endswith(".env")]
    except OSError:
        return out
    for f in files:
        st = {}
        try:
            fd = os.open(os.path.join(STATE, f), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, encoding="utf-8", errors="replace") as fh:
                record = os.fstat(fh.fileno())
                if record.st_uid != os.geteuid() or not stat.S_ISREG(record.st_mode):
                    continue
                for line in fh:
                    k, _, v = line.rstrip("\n").partition("=")
                    if k.startswith("KBL_"):
                        st[k] = v
        except OSError:
            continue
        pid = st.get("KBL_QEMU_PID")
        if not pid or re.fullmatch(r"[1-9][0-9]*", pid) is None:
            continue
        start = _starttime(pid)
        if start is None or (st.get("KBL_QEMU_START") and start != st["KBL_QEMU_START"]):
            continue
        tree = os.path.realpath(st.get("KBL_TREE", "")) if st.get("KBL_TREE") else ""
        out.setdefault(tree, []).append(
            {
                "port": int(st["KBL_GDB_PORT"]) if st.get("KBL_GDB_PORT", "").isdigit() else None,
                "pid": int(pid),
                "boot": st.get("KBL_BOOT") or None,
                "frozen": st.get("KBL_FROZEN") == "1",
                "ssh": int(st["KBL_SSH_PORT"]) if st.get("KBL_SSH_PORT", "").isdigit() else None,
                "qmp": int(st["KBL_QMP_PORT"]) if st.get("KBL_QMP_PORT", "").isdigit() else None,
            }
        )
    return out


def _du(path):
    try:
        r = subprocess.run(["du", "-sh", path], capture_output=True, text=True, timeout=60)
        return r.stdout.split()[0] if r.returncode == 0 and r.stdout else None
    except (OSError, subprocess.TimeoutExpired, IndexError):
        return None


def norm_src(value):
    """SRC as lib/common.sh's kbl_norm_src reads it: ~ expanded, then made
    canonical; None when it is empty or relative."""
    if not value:
        return None
    if value == "~" or value.startswith("~/"):
        value = os.path.expanduser(value)
    return os.path.realpath(value) if os.path.isabs(value) else None


def basic(tid, every=None):
    """What tree.conf alone says, with no look at the source."""
    tdir = os.path.join(TREES, tid)
    raw = conf_get(tdir, "SRC")
    arch = ARCHES.get(conf_get(tdir, "ARCH") or "", conf_get(tdir, "ARCH"))
    return {
        "id": tid,
        "label": label(tid, every),
        "name": conf_get(tdir, "NAME") or None,
        "config": tdir,
        "data": os.path.join(DATA, "trees", tid),
        "src": norm_src(raw),
        "src_stated": raw,
        "arch": arch,
        "ref": conf_get(tdir, "VERSION"),
        "upstream": conf_get(tdir, "UPSTREAM") or "stable",
        "boot": tree_boot(tdir, arch),
        "gdb_port": conf_get(tdir, "GDB_PORT"),
        "qmp_port": conf_get(tdir, "QMP_PORT"),
        "problems": [],
    }


def built_metadata(data, arch, image_mtime):
    commit = compiler = None
    if image_mtime is None:
        return commit, compiler
    for key in ("built-from", "built-with"):
        path = os.path.join(data, key)
        try:
            value = _read(path) if os.stat(path).st_mtime_ns >= image_mtime else None
        except OSError:
            continue
        if key == "built-from" and value and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value):
            commit = value
        elif key == "built-with" and value:
            header, _, version = value.partition("\n")
            if header == "arch %s" % arch and version and "\n" not in version:
                compiler = version
    return commit, compiler


def compiler_label(text):
    if not text:
        return None
    family = re.search(r"\b(clang|gcc)(?:-\d+)?\b", text, re.IGNORECASE)
    if not family:
        return None
    version = re.search(r"\b\d+\.\d+(?:\.\d+)?\b", re.sub(r"\([^)]*\)", "", text[family.end() :]))
    return family[1].lower() + ((" " + version[0]) if version else "")


def display_cc(d):
    label = d["build_cc"] or d["cc"]
    if not label:
        return "-"
    family = "LLVM" if label.startswith("clang") else "GNU"
    return "%s %s%s" % (family, label, " (config)" if d["built"] and not d["build_cc"] else "")


def info(tid, live=None, deep=False, every=None, describe=True):
    d = basic(tid, every)
    tdir, src = d["config"], d["src"] or ""
    arch = d["arch"]
    is_src = bool(src) and os.path.isfile(os.path.join(src, "Makefile")) and os.path.isdir(os.path.join(src, "arch"))
    if not d["src_stated"]:
        d["problems"].append("tree.conf states no SRC")
    elif not src:
        d["problems"].append("SRC is not an absolute path: " + d["src_stated"])
    elif not os.path.isdir(src):
        d["problems"].append("SRC does not exist: " + src)
    elif not is_src:
        d["problems"].append("SRC is not a kernel source: " + src)
    if arch not in ("arm64", "riscv64", "x86_64"):
        d["problems"].append("ARCH is %r" % arch)
    if d["name"] is not None and not valid_name(d["name"]):
        d["problems"].append(
            "NAME %r is not a name (kbuildlab set %s NAME=... says what one is)" % (d["name"], d["label"])
        )
    d["version"] = makefile_version(src) if is_src else None
    d["release"] = _read(os.path.join(src, "include/config/kernel.release")) if is_src else None
    git = is_src and os.path.exists(os.path.join(src, ".git"))
    heads = (_git(src, "rev-parse", "HEAD", "--abbrev-ref", "HEAD") or "").splitlines() if git else []
    d["commit"] = heads[0] if len(heads) == 2 else None
    d["branch"] = heads[1] if len(heads) == 2 else None
    d["describe"] = _git(src, "describe", "--tags", "--always") if git and describe else None
    vm = os.path.join(src, "vmlinux") if is_src else None
    try:
        image_mtime = os.stat(vm).st_mtime_ns if vm else None
    except OSError:
        image_mtime = None
    d["built"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(image_mtime / 1e9)) if image_mtime else None
    d["build_commit"], d["build_compiler"] = built_metadata(d["data"], arch, image_mtime)
    d["build_cc"] = compiler_label(d["build_compiler"])
    d["config_present"] = bool(is_src and os.path.isfile(os.path.join(src, ".config")))
    d["config_hash"] = config_hash(os.path.join(src, ".config")) if is_src else None
    d["compiler"] = _config_value(os.path.join(src, ".config"), "CONFIG_CC_VERSION_TEXT") if is_src else None
    d["cc"] = cc_label(os.path.join(src, ".config")) if is_src else None
    live = guests() if live is None else live
    d["guests"] = live.get(os.path.realpath(tdir), [])
    if deep:
        d["origin"] = _git(src, "remote", "get-url", "origin") if git else None
        d["dirty"] = bool(_git(src, "status", "--porcelain", "--untracked-files=no")) if git else None
        d["data_size"] = _du(d["data"]) if os.path.isdir(d["data"]) else None
        d["settings"] = {k: conf_get(tdir, k) for k in conf_keys(tdir)}
        d["drivers"] = drivers(tdir, d["data"])
    return d


def drivers(tdir, data):
    """DRIVERS and what its last trim turned off, from the data directory."""
    out = {"mode": conf_get(tdir, "DRIVERS") or "guest"}
    try:
        with open(os.path.join(data, "drivers", "trim.json")) as f:
            trim = json.load(f)
        out.update(hardware=trim["hardware"], off=len(trim["dropped"]), units=trim["units"])
    except (OSError, ValueError, KeyError):
        pass
    return out


def _age(stamp):
    return stamp or "-"


def cmd_list(args):
    rows = ids()
    long = "--no-trunc" in args
    if "-q" in args:
        print("\n".join(t if long else label(t, rows) for t in rows))
        return 0
    live = guests()
    full = "--json" in args
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(16, len(rows)))) as pool:
        infos = list(pool.map(lambda t: info(t, live, every=rows, describe=full), rows))
    _shared_names(infos)
    if "--json" in args:
        json.dump(infos, sys.stdout, indent=1)
        print()
        return 0
    if not infos:
        print("no trees are registered (kbuildlab init DIR --arch ARCH, or kbuildlab add DIR)")
        return 0
    if "--narrow" in args:
        _list_blocks(infos, long)
        return 0
    head = ["ID", "NAME", "ARCH", "CC", "KERNEL", "REF", "COMMIT", "CONFIG", "BUILT", "GUESTS", "SOURCE"]
    table: list[list[str]] = []
    flagged: list[bool] = []
    size = None if long else 12
    for d in infos:
        bad = bool(d["problems"])
        commit = (d["commit"] or "-")[:size]
        if d["build_commit"] and d["build_commit"] != d["commit"]:
            commit += "/" + d["build_commit"][:size]
        table.append(
            [
                d["id"] if long else d["label"],
                d["name"] or "-",
                d["arch"] or "?",
                display_cc(d),
                d["release"] or d["version"] or "-",
                d["ref"] or "-",
                commit,
                (d["config_hash"] or "-")[:size],
                _age(d["built"]),
                str(len(d["guests"])) if d["guests"] else "-",
                d["src"] or "-",
            ]
        )
        flagged.append(bad)
    width = [max(len(head[i]), *(len(r[i]) for r in table)) for i in range(len(head) - 1)]
    print("  ".join(c("1", h.ljust(width[i])) for i, h in enumerate(head[:-1])) + "  " + c("1", head[-1]))
    for r, bad in zip(table, flagged):
        cells = []
        for i, v in enumerate(r):
            cell = v.ljust(width[i]) if i < len(width) else v
            if i == 0:
                cell = c("1;31" if bad else "1", cell)
            elif i == 8:
                cell = c("2", cell) if v == "-" else c("32", cell)
            elif i == 9 and v != "-":
                cell = c("33", cell)
            elif i in (6, 7):
                cell = c("36", cell)
            cells.append(cell)
        print("  ".join(cells))
    _problems(infos)
    return 0


def _shared_names(infos):
    """A NAME that several trees state names none of them."""
    by_name = {}
    for d in infos:
        if d["name"]:
            by_name.setdefault(d["name"], []).append(d)
    for name, ds in by_name.items():
        if len(ds) > 1:
            for d in ds:
                others = ", ".join(o["label"] for o in ds if o is not d)
                d["problems"].append("NAME %s is also the NAME of %s" % (name, others))


def _problems(infos):
    for d in infos:
        for p in d["problems"]:
            print(c("31", "%s %s: %s" % (NO, d["label"], p)))


def _home(path):
    home = os.path.expanduser("~")
    if path and home != "/" and (path == home or path.startswith(home + "/")):
        return "~" + path[len(home) :]
    return path


def _list_blocks(infos, long):
    for d in infos:
        print(
            "  ".join(
                [
                    c("1;31" if d["problems"] else "1", d["id"] if long else d["label"]),
                    d["name"] or "-",
                    d["arch"] or "?",
                    display_cc(d),
                    d["release"] or d["version"] or "-",
                ]
            )
        )
        built = c("32", d["built"]) if d["built"] else c("2", "-")
        if d["guests"]:
            built += "  " + c("33", "guests %d" % len(d["guests"]))
        head = ([c("36", d["commit"])] if d["commit"] else []) + ([d["ref"]] if d["ref"] else [])
        rows = [
            ("commit", "  ".join(head) or "-"),
            ("build commit", d["build_commit"] or "-"),
            ("config", c("36", d["config_hash"][: None if long else 12]) if d["config_hash"] else "-"),
            ("built", built),
            ("source", _home(d["src"]) or "-"),
        ]
        width = max(len(k) for k, _ in rows) + 1
        for i, (k, v) in enumerate(rows):
            print(_tree_line("", i == len(rows) - 1, k, v, width))
    _problems(infos)


def _tree_line(prefix, last, key, value, width):
    branch = ("└─ " if last else "├─ ") if _utf8() else ("`- " if last else "|- ")
    return "%s%s%s %s" % (prefix, c("2", branch), c("36", key.ljust(width)), value)


def cmd_inspect(args):
    if not args:
        print("usage: treeinfo.py inspect ID [--json] [--format KEY]", file=sys.stderr)
        return 2
    tid = args[0] if args[0] in ids() else resolve(args[0])
    if tid is None:
        print("kbuildlab: no tree has the ID '%s'" % args[0], file=sys.stderr)
        return 1
    if "--format" in args:
        i = args.index("--format")
        key = args[i + 1] if i + 1 < len(args) else ""
        d = basic(tid)
        if key not in d or key == "problems":
            tdir = d["config"]
            if key in conf_keys(tdir):
                d = {key: conf_get(tdir, key)}
            else:
                deep = key in ("origin", "dirty", "data_size", "settings", "drivers")
                d = info(tid, deep=deep, describe=key == "describe")
        v = d.get(key)
        if v is None:
            return 1
        print(v if not isinstance(v, (dict, list)) else json.dumps(v))
        return 0
    d = info(tid, deep=True)
    if d["name"]:
        every = ids()
        twins = [label(t, every) for t in every if t != tid and conf_get(os.path.join(TREES, t), "NAME") == d["name"]]
        if twins:
            d["problems"].append("NAME %s is also the NAME of %s" % (d["name"], ", ".join(twins)))
    if "--json" in args:
        json.dump(d, sys.stdout, indent=1)
        print()
        return 0
    print(
        c("1", d["label"])
        + "  "
        + (c("32", OK + " ok") if not d["problems"] else c("31", NO + " " + "; ".join(d["problems"])))
    )
    git = "%s%s" % (d["describe"] or "-", c("33", " (modified)") if d.get("dirty") else "")
    dv = d["drivers"]
    if "off" in dv:
        dtext = "%s  %d of %d hardware drivers off, %d of %d driver units built" % (
            dv["mode"],
            dv["off"],
            dv["hardware"],
            dv["units"][1],
            dv["units"][0],
        )
    elif dv["mode"] == "all":
        dtext = "all  every driver the configuration has"
    else:
        dtext = "guest  not scanned yet, so every driver is built (kbuildlab drivers scan)"
    rows = [
        ("id", d["id"]),
        ("name", d["name"] or "-  (kbuildlab set %s NAME=...)" % d["label"]),
        ("kernel", "%s%s" % (d["version"] or "-", ("  release " + d["release"]) if d["release"] else "")),
        ("arch", d["arch"] or "-"),
        ("source", d["src"] or "-"),
        ("commit", "%s  %s" % (d["commit"] or "-", git)),
        ("build commit", d["build_commit"] or "-"),
        (
            "tracks",
            "%s (%s)%s" % (d["ref"] or "-", d["upstream"], ("  origin " + d["origin"]) if d.get("origin") else ""),
        ),
        ("built", "%s  %s" % (d["built"] or "no vmlinux", display_cc(d))),
        ("compiler", d["build_compiler"] or d["compiler"] or "-"),
        (".config", "sha256 %s" % d["config_hash"] if d["config_hash"] else "none"),
        ("drivers", dtext),
        ("boot", "%s  gdb :%s  qmp :%s" % (d["boot"], d["gdb_port"] or "-", d["qmp_port"] or "-")),
        ("config", d["config"] + "/tree.conf"),
        ("data", "%s%s" % (d["data"], ("  " + d["data_size"]) if d.get("data_size") else "  (empty)")),
    ]
    if d["guests"]:
        rows.append(
            (
                "guests",
                ", ".join(
                    ":%s pid %s %s%s" % (g["port"], g["pid"], g["boot"] or "?", " frozen" if g["frozen"] else "")
                    for g in d["guests"]
                ),
            )
        )
    else:
        rows.append(("guests", "none running"))
    width = max(len(k) for k, _ in rows) + 3
    for i, (k, v) in enumerate(rows):
        print(_tree_line("", i == len(rows) - 1, k, v, width))
    return 0


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "list":
        return cmd_list(argv[1:])
    if argv[0] == "inspect":
        return cmd_inspect(argv[1:])
    if argv[0] == "guests":
        json.dump(guests(), sys.stdout, indent=1)
        print()
        return 0
    print("treeinfo.py: unknown command %r" % argv[0], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
