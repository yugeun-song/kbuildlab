"""lib/gdb-kernel-scripts.py, on a small program built here in place of a vmlinux.

The scripts run once, when gdb has read the program, with a current source file that has
the typedefs in their constants.  A user's `set auto-load python-scripts off` still holds.
gdb-guest.py checks the lx-symbols command that replaces the kernel's.
"""

import os
import subprocess
import sys
import tempfile

LOADER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib", "gdb-kernel-scripts.py")
SOURCES = {
    "main.c": """
typedef unsigned slab_flags_t;
slab_flags_t kmem_cache_free(slab_flags_t);
int start_kernel(slab_flags_t flags) { return kmem_cache_free(flags); }
int main(void) { return start_kernel(1); }
""",
    "slub.c": """
typedef unsigned slab_flags_t;
slab_flags_t kmem_cache_free(slab_flags_t flags) { return flags + 1; }
""",
    # A log that has wrapped: the oldest record is the second one here.
    "printk.c": """
struct printk_log { unsigned long long ts_nsec; unsigned short len, text_len, dict_len; };
static struct {
    struct printk_log newest; char newest_text[16];
    struct printk_log gone; char gone_text[16];
    struct printk_log oldest; char oldest_text[16];
    struct printk_log end;
} log = {{2500000000, 32, 6}, "newest", {0, 32, 4}, "gone", {1000000000, 32, 10}, "oldest\\none"};
static char *log_buf = (char *)&log;
static unsigned log_buf_len = sizeof(log), log_first_idx = 64, log_next_idx = 32;
unsigned printk(void) { return log_buf[log_first_idx] + log_buf_len + log_next_idx; }
""",
}
SCRIPTS = """
import os
import sys
import gdb
sys.path.insert(0, os.path.dirname(__file__))
value = gdb.parse_and_eval("(slab_flags_t)(1U << 5)")
symtabs = gdb.execute("maint info symtabs", to_string=True)
print("scripts:", value, " ".join(n for n in ("main.c", "slub.c") if "symtab %s" % n in symtabs))
"""
# What lib/gdb-module-symbols.py uses of the kernel's scripts when it starts.
PACKAGE = {
    "__init__.py": "",
    "cpus.py": "def get_current_cpu(): return 0",
    "modules.py": "",
    "utils.py": "",
    "symbols.py": """
import gdb

class LoadModuleBreakpoint(gdb.Breakpoint):
    def stop(self):
        return False

class LxSymbols(gdb.Command):
    def __init__(self):
        super().__init__("lx-symbols", gdb.COMMAND_FILES)
""",
}
failed = 0


def check(ok, what, detail=""):
    global failed
    failed += not ok
    print("%s  %s%s" % ("ok  " if ok else "FAIL", what, "\n" + detail if detail and not ok else ""))


def session(directory, program, before=(), after=()):
    commands = ["add-auto-load-safe-path " + directory, *before, "source " + LOADER, "kernel-scripts " + program]
    args = [word for c in commands for word in ("-iex", c)]
    args += [program, *(word for c in after for word in ("-ex", c))]
    ran = subprocess.run(["gdb", "-nx", "-batch", *args], capture_output=True, text=True)
    return ran.stdout + ran.stderr


with tempfile.TemporaryDirectory() as d:
    program = os.path.join(d, "vmlinux")
    for name, text in SOURCES.items():
        with open(os.path.join(d, name), "w") as f:
            f.write(text)
    os.mkdir(os.path.join(d, "linux"))
    for name, text in PACKAGE.items():
        with open(os.path.join(d, "linux", name), "w") as f:
            f.write(text)
    with open(program + "-gdb.py", "w") as f:
        f.write(SCRIPTS)
    subprocess.run(["gcc", "-g", "-o", program, *SOURCES], check=True, cwd=d)

    text = session(d, program, after=["info source"])
    check(text.count("scripts:") == 1, "the scripts run once", text)
    check("scripts: 32 slub.c\n" in text, "their constants need only the file that has the typedef", text)
    check("Current source file is main.c" in text, "the current source file is then start_kernel's", text)
    text = session(d, program, after=["help lx-symbols"])
    check("EXT_MODULES" in text, "lx-symbols is kbuildlab's", text)

    text = session(d, program, before=["set debuginfod enabled off"], after=["break start_kernel", "run", "lx-dmesg"])
    log = [line for line in text.splitlines() if line.startswith("[ ")]
    check(
        log == ["[    1.000000] oldest", "[    1.000000] one", "[    2.500000] newest"],
        "lx-dmesg reads the log of an old kernel",
        text,
    )

    text = session(d, program, before=["set auto-load python-scripts off"])
    check("scripts:" not in text, "a gdb that is told to load no scripts loads none", text)

    text = session(d, program, after=["symbol-file", "symbol-file " + program])
    check(text.count("scripts:") == 1, "reading the program again does not run them again", text)

    text = session(d, os.path.join(d, "other"), after=["file " + program])
    check("scripts:" not in text, "another file than the stated one starts nothing", text)

    text = session(d, "")
    check("kernel-scripts VMLINUX" in text, "a call without a file says how to call it", text)

sys.exit(1 if failed else 0)
