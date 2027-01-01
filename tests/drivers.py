#!/usr/bin/env python3
"""Hold lib/drivers.py to what a trim must and must not do, on a made-up tree.

    drivers.py

The tree has a bus core, hardware drivers of every kind the rules tell apart,
libraries only some of them select, a symbol outside drivers/, satellites and
options.  olddefconfig is the kernel's own: scripts/kconfig/conf from
$KBL_KCONFIG_CONF, else from any registered tree that has built one and is new
enough to read the made-up tree's Kconfig; without one those checks are skipped
and the last line says so.
"""

import contextlib
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import types

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(here), "lib"))
sys.path.insert(0, os.path.join(os.path.dirname(here), "lib", "index"))
import drivers  # noqa: E402

failed = 0
checked = 0
skipped = []


def check(ok, what):
    global failed, checked
    checked += 1
    if not ok:
        failed += 1
        print("FAIL " + what)


FILES = {
    "Kconfig": """mainmenu "made up"
source "lib/Kconfig"
source "kernel/Kconfig"
source "drivers/Kconfig"
""",
    "lib/Kconfig": """config MODULES
\tbool "loadable modules"
\tdefault y
\tmodules
config ROUTINE
\tbool
config HELPER
\tbool
config KEEP_FEATURE
\tbool "a feature outside drivers/"
\tdefault y
""",
    "lib/Makefile": "obj-$(CONFIG_ROUTINE) += routine.o\n",
    "lib/routine.c": "",
    "kernel/Kconfig": """config OUTSIDE_FEAT
\tbool
config OUTLIB
\tbool
""",
    "kernel/Makefile": "obj-$(CONFIG_OUTSIDE_FEAT) += feat.o\n",
    "kernel/feat.c": "",
    "drivers/Kconfig": """menu "Drivers"
source "drivers/acpi/Kconfig"
source "drivers/nvme/Kconfig"
source "drivers/soc/Kconfig"
source "drivers/media/tuners/Kconfig"
source "drivers/wide/Kconfig"
source "drivers/wide/u0/Kconfig"
source "drivers/wide/u1/Kconfig"
source "drivers/wide/u2/Kconfig"
source "drivers/wide/u3/Kconfig"
source "drivers/wide/u4/Kconfig"
source "drivers/wide/u5/Kconfig"
source "drivers/wide/u6/Kconfig"
source "drivers/wide/u7/Kconfig"
config HWH
\ttristate "hardware H, the only one to ask for HELPER"
\tdepends on SOCLIB && TUNERLIB
\tselect HELPER
\tselect ROUTINE
\tdefault m
config STDVIRT
\ttristate "a virtio driver no guest binds"
\tdefault m
config STDNAMED
\ttristate "matched by an ACPI ID that a header names"
\tdefault m
config STDOF
\ttristate "matched by device tree names without a vendor"
\tdefault m
config MIXEDOF
\ttristate "matched by a vendor's device tree name too"
\tdefault m
config BUSCORE
\ttristate "a bus core"
\tdefault m
config HWA
\ttristate "hardware A"
\tdepends on BUSCORE
\tdefault m
\thelp
\t  if this text were read as Kconfig, IF would be a symbol
config HWA_OPT
\tbool "an option of A"
\tdepends on HWA
\tdefault y
config SAT
\ttristate "a satellite of A"
\tdepends on HWA
\tdefault m
if HWA
config INSIDE_IF
\tbool "under if HWA"
\tdefault y
endif
config HWB
\ttristate "hardware B, three objects"
\tselect LIBY
\tdefault m
config HWC
\ttristate "hardware C, one object"
\tselect LIBY
\tdefault m
config LIBY
\ttristate
config DCORE
\ttristate "a driver core, its table lives in its glue"
\tdefault m
if DCORE
config GLUE
\ttristate "glue of the core"
\tdefault m
endif
config ECORE
\ttristate "a core the bound driver uses"
\tdefault m
config DLIB
\ttristate "a library that selects one outside drivers/"
\tselect OUTLIB
\tdefault m
config HWX
\ttristate "hardware X, uses DLIB"
\tdepends on DLIB
\tdefault m
config BFEAT
\tbool "a built-in feature of a core"
\tdefault y
config HWY
\ttristate "hardware Y, needs BFEAT"
\tdepends on BFEAT
\tdefault m
config HWD
\ttristate "hardware D"
\tselect OUTSIDE_FEAT
\tdefault m
config HWE
\ttristate "hardware E, bound"
\tdepends on ECORE
\tdefault m
config HWF
\ttristate "hardware F, named"
\tdefault m
config HWG
\tbool "hardware G, built in"
\tdefault y
config DEFON
\tbool
\tdefault y if !HWG
config VFIOISH
\ttristate "binds by driver_override"
\tdefault m
config VIRT
\ttristate "virtual, no device table"
\tdefault m
config OFONLY
\tbool "matched by a device tree alone"
\tdefault y
config KEEPME
\tbool "a feature that lives in A's directory"
\tdefault y
endmenu
""",
    "drivers/acpi/Kconfig": """config THERMAL_ZONE
\ttristate "the platform's thermal zones, its ID behind a macro"
\tdefault m
""",
    "drivers/acpi/Makefile": "obj-$(CONFIG_THERMAL_ZONE) += zone.o\n",
    "drivers/acpi/zone.c": "MODULE_DEVICE_TABLE(acpi, ids);\nstatic struct acpi_device_id ids[] = {{ZONE_HID, 0}};\n",
    "drivers/nvme/Kconfig": """config NVME_VENDOR
\ttristate "a vendor's controller in a subsystem's directory"
\tdefault m
""",
    "drivers/nvme/Makefile": "obj-$(CONFIG_NVME_VENDOR) += vendor.o\n",
    "drivers/nvme/vendor.c": 'static struct of_device_id ids[] = {{ .compatible = "acme,nvme" }};\nMODULE_DEVICE_TABLE(of, ids);\n',
    "drivers/soc/Kconfig": """config SOCLIB
\ttristate "a vendor's library, however many use it"
\tdefault m
""",
    "drivers/media/tuners/Kconfig": """config TUNERLIB
\ttristate "a chip's driver, however many boards carry it"
\tdefault m
""",
    "drivers/media/tuners/Makefile": "obj-$(CONFIG_TUNERLIB) += tunerlib.o\n",
    "drivers/media/tuners/tunerlib.c": "",
    "drivers/soc/Makefile": "obj-$(CONFIG_SOCLIB) += soclib.o\n",
    "drivers/soc/soclib.c": "",
    "drivers/wide/Kconfig": """config WIDELIB
\ttristate "a library with a prompt"
\tdefault m
config HOSTED
\ttristate
config COSTLY
\ttristate
config BIGHW
\ttristate "five objects, the only driver to select COSTLY"
\tselect COSTLY
\tselect HOSTED
\tdefault m
config MIDHW
\ttristate "two objects, selects HOSTED"
\tselect HOSTED
\tdefault m
config SMALLCORE
\ttristate
\tselect HOSTED
config SMALLHW
\ttristate "one object, selects HOSTED through SMALLCORE"
\tselect SMALLCORE
\tdefault m
""",
    "drivers/wide/Makefile": """obj-$(CONFIG_WIDELIB) += widelib.o
obj-$(CONFIG_HOSTED) += hosted.o
obj-$(CONFIG_COSTLY) += costly.o
obj-$(CONFIG_SMALLCORE) += smallcore.o
obj-$(CONFIG_SMALLHW) += smallhw.o
obj-$(CONFIG_MIDHW) += midhw.o
midhw-y := m1.o m2.o
obj-$(CONFIG_BIGHW) += bighw.o
bighw-y := g1.o g2.o g3.o g4.o g5.o
""",
    "drivers/wide/smallhw.c": "MODULE_DEVICE_TABLE(pci, ids);\n",
    "drivers/wide/m1.c": "MODULE_DEVICE_TABLE(pci, ids);\n",
    "drivers/wide/g1.c": "MODULE_DEVICE_TABLE(pci, ids);\n",
    **{"drivers/wide/%s.c" % n: "" for n in ("widelib", "hosted", "costly", "smallcore", "m2", "g2", "g3", "g4", "g5")},
    **{
        "drivers/wide/u%d/Kconfig"
        % n: 'config WIDEUSER%d\n\ttristate "off"\n\tdepends on WIDELIB && SOCLIB && TUNERLIB\n'
        "\tselect HOSTED\n\tselect COSTLY\n" % n
        for n in range(8)
    },
    "drivers/Makefile": """obj-$(CONFIG_BUSCORE) += buscore.o
obj-y += acpi/ nvme/ soc/ media/tuners/ wide/
obj-$(CONFIG_HWH) += hwh.o
obj-$(CONFIG_STDVIRT) += stdvirt.o
obj-$(CONFIG_STDNAMED) += stdnamed.o
obj-$(CONFIG_STDOF) += stdof.o
obj-$(CONFIG_MIXEDOF) += mixedof.o
obj-$(CONFIG_HWA) += hwa/
obj-$(CONFIG_SAT) += sat.o
obj-$(CONFIG_HWB) += hwb.o
hwb-y := b1.o b2.o b3.o
obj-$(CONFIG_HWC) += hwc.o
obj-$(CONFIG_LIBY) += liby.o
obj-$(CONFIG_DCORE) += dcore.o
obj-$(CONFIG_GLUE) += glue.o
obj-$(CONFIG_ECORE) += ecore.o
obj-$(CONFIG_DLIB) += dlib.o
obj-$(CONFIG_HWX) += hwx.o
obj-$(CONFIG_BFEAT) += bfeat.o
obj-$(CONFIG_HWY) += hwy.o
obj-$(CONFIG_OUTLIB) += outdir/
obj-$(CONFIG_HWD) += hwd.o
obj-$(CONFIG_HWE) += hwe.o
obj-$(CONFIG_HWF) += hwf.o
obj-$(CONFIG_HWG) += hwg.o
obj-$(CONFIG_VFIOISH) += vfioish.o
obj-$(CONFIG_VIRT) += virt.o
ifdef CONFIG_OFONLY
obj-y += ofonly.o
endif
""",
    "drivers/hwa/Makefile": """obj-$(CONFIG_HWA) += hwa.o
hwa-y := hwa_main.o hwa_lib.o
hwa-$(CONFIG_HWA_OPT) += hwa_opt.o
include $(src)/extra.mk
obj-$(CONFIG_KEEPME) += keepme.o
""",
    "drivers/hwa/extra.mk": """more := x.o y.o
hwa-y += $(addprefix sub/,$(more))
""",
    "drivers/hwh.c": "MODULE_DEVICE_TABLE(pci, ids);\n",
    "drivers/stdvirt.c": "MODULE_DEVICE_TABLE(virtio, ids);\n",
    "include/acpi/processor.h": '#define ACPI_PROCESSOR_DEVICE_HID\t"ACPI0007"\n',
    "drivers/stdnamed.c": "static struct acpi_device_id ids[] = {{ACPI_PROCESSOR_DEVICE_HID, }, {}};\n"
    "MODULE_DEVICE_TABLE(acpi, ids);\n",
    "drivers/stdof.c": 'static struct of_device_id ids[] = {{ .compatible = "gpio-keys" }};\nMODULE_DEVICE_TABLE(of, ids);\n',
    "drivers/mixedof.c": 'static struct of_device_id ids[] = {{ .compatible = "gpio-keys" },\n'
    '{ .compatible = "acme,keys" }};\nMODULE_DEVICE_TABLE(of, ids);\n',
    "drivers/buscore.c": "int f(void) { return bus_register(&b); }\n",
    "drivers/hwa/hwa_main.c": "MODULE_DEVICE_TABLE(pci, ids);\n",
    "drivers/hwa/hwa_lib.c": "",
    "drivers/hwa/hwa_opt.c": "",
    "drivers/hwa/sub/x.c": "",
    "drivers/hwa/sub/y.c": "",
    "drivers/hwa/keepme.c": "",
    "drivers/sat.c": "",
    "drivers/b1.c": "MODULE_DEVICE_TABLE(of, ids);\n",
    "drivers/b2.c": "",
    "drivers/b3.c": "",
    "drivers/hwc.c": "MODULE_DEVICE_TABLE(acpi, ids);\n",
    "drivers/liby.c": "",
    "drivers/dcore.c": "int core_probe(void) { return 0; }\n",
    "drivers/glue.c": "MODULE_DEVICE_TABLE(of, ids);\n",
    "drivers/ecore.c": "",
    "drivers/dlib.c": "",
    "drivers/bfeat.c": "",
    "drivers/hwy.c": "MODULE_DEVICE_TABLE(pci, ids);\n",
    "drivers/hwx.c": "MODULE_DEVICE_TABLE(pci, ids);\n",
    "drivers/outdir/Makefile": "obj-$(CONFIG_MODULES) += od.o\n",
    "drivers/outdir/od.c": "",
    "drivers/hwd.c": "MODULE_DEVICE_TABLE(usb, ids);\n",
    "drivers/hwe.c": "MODULE_DEVICE_TABLE(pci, ids);\n",
    "drivers/hwf.c": "MODULE_DEVICE_TABLE(pci, ids);\n",
    "drivers/hwg.c": "MODULE_DEVICE_TABLE(pci, ids);\n",
    "drivers/vfioish.c": "MODULE_DEVICE_TABLE(pci, ids);\nstatic const struct pci_device_id ids[] = {{ .override_only = 1 }};\n",
    "drivers/virt.c": "static int x;\n",
    "drivers/ofonly.c": "static struct platform_driver d = { .driver = { .of_match_table = ids } };\n",
}


def quiet(fn, *args):
    with open(os.devnull, "w") as sink:
        saved = sys.stdout
        sys.stdout = sink
        try:
            return fn(*args)
        finally:
            sys.stdout = saved


def make_tree(root):
    for rel, text in FILES.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)


def reads_modules(conf):
    """An old kernel's conf, v4.6's for one, stops at the `modules` attribute."""
    with tempfile.TemporaryDirectory(prefix="kbl-conf-") as probe:
        with open(os.path.join(probe, "Kconfig"), "w") as f:
            f.write('config MODULES\n\tbool "modules"\n\tmodules\n')
        r = subprocess.run([conf, "--olddefconfig", "Kconfig"], cwd=probe, capture_output=True)
        return r.returncode == 0


def find_conf():
    given = os.environ.get("KBL_KCONFIG_CONF")
    if given:
        return given if os.access(given, os.X_OK) else None
    kbl = os.path.join(os.path.dirname(here), "bin", "kbuildlab")
    r = subprocess.run([kbl, "trees", "-q"], capture_output=True, text=True)
    for tree in r.stdout.split():
        src = subprocess.run([kbl, "get", tree, "SRC"], capture_output=True, text=True).stdout.strip()
        cand = os.path.join(src, "scripts", "kconfig", "conf")
        if src and os.access(cand, os.X_OK) and reads_modules(cand):
            return cand
    return None


def olddefconfig_command(root, conf):
    script = (
        'for a; do case "$a" in KCONFIG_*=*) export "$a";; esac; done; '
        'cd "$KBL_T" && srctree=. exec "$KBL_CONF" --olddefconfig Kconfig >/dev/null'
    )
    return shlex.join(["env", "KBL_T=" + root, "KBL_CONF=" + conf, "sh", "-c", script, "sh"])


def parsers(root):
    kc = drivers.Kconfig(root, "x86")
    check(set(kc.syms) >= {"HWA", "LIBY", "OUTSIDE_FEAT", "DEFON"}, "every config entry, through source, is read")
    check("IF" not in kc.syms and "IF" not in kc.syms["HWA"].deps, "help text is not read as Kconfig")
    check("HWA" in kc.syms["INSIDE_IF"].deps, "an if block's condition is a dependency of what it holds")
    check(kc.syms["LIBY"].selected_by == {"HWB", "HWC"}, "select is recorded on its target")
    check(not kc.syms["LIBY"].prompted and kc.syms["HWB"].prompted, "a prompt is told from its absence")
    check(kc.area("HWA") and not kc.area("OUTSIDE_FEAT"), "drivers/ is the driver area, kernel/ is not")
    check("HWG" in kc.syms["DEFON"].defaults, "a default's condition is recorded")
    kb = drivers.Kbuild(root, "x86")
    ms = sorted(m for _, m in kb.members["drivers/hwa"]["hwa"])
    check(
        ms == ["hwa_lib.o", "hwa_main.o", "hwa_opt.o", "sub/x.o", "sub/y.o"],
        "composite members, include and addprefix: %s" % ms,
    )
    gate = [g for g, m in kb.members["drivers/hwa"]["hwa"] if m == "hwa_opt.o"]
    check(gate == [frozenset({"HWA_OPT"})], "a member's own gate is kept")
    check(kb.comps["drivers"]["ofonly.o"] == [frozenset({"OFONLY"})], "an ifdef gates what it holds")
    check(kb.owners(("drivers/hwa", "hwa.o")) == {"HWA"}, "the composite's owner")
    check("drivers/hwa" in kb.dirs_by_sym["HWA"], "a directory is gated by its parent's line")
    for word in ("$(CONFIG_X)", "a.o", "$(addprefix p/,$(more))"):
        check(drivers.Kbuild.words("x %s y" % word)[1] == word, "a make word is split whole: %s" % word)


def trim(root, conf):
    work = os.path.join(root, "work")
    os.makedirs(work)
    cmd = olddefconfig_command(root, conf)
    seed = os.path.join(root, "seed.config")
    with open(seed, "w"):
        pass
    full = drivers.olddefconfig_runner(cmd, work, drivers.Config(seed))(set())
    check(full.on("HWA") and full.on("LIBY") and full.on("OUTSIDE_FEAT"), "the full config has every default on")
    check(not full.on("DEFON"), "the full config leaves DEFON off while HWG is on")
    with open(os.path.join(root, "full.config"), "w") as f:
        f.write("\n".join(full.lines) + "\n")
    needs = os.path.join(root, "needs")
    with open(needs, "w") as f:
        f.write("profile machine --emulate\n")
        f.write("driver machine pci hwe 1 HWE drivers/hwe.o\n")
        f.write("bound machine pci 0000:00:01.0 hwe - -\n")
    named = os.path.join(root, "named.config")
    with open(named, "w") as f:
        f.write("CONFIG_HWF=m\n# CONFIG_HWG is not set\n")
    args = [
        "trim",
        "--source",
        root,
        "--srcarch",
        "x86",
        "--config",
        os.path.join(root, "full.config"),
        "--work",
        work,
        "--olddefconfig",
        cmd,
        "--needs",
        needs,
        "--named",
        named,
    ]
    rc = quiet(drivers.main, args)
    check(rc == 0, "trim settles")
    with open(os.path.join(work, "trim.json")) as f:
        s = json.load(f)
    T = drivers.Config(os.path.join(work, "guest.config"))
    hw = {"HWA", "HWB", "HWC", "HWD", "HWE", "HWF", "HWG", "HWH", "OFONLY", "GLUE", "HWX", "HWY"}
    hw |= {"STDVIRT", "STDNAMED", "STDOF", "MIXEDOF", "THERMAL_ZONE", "NVME_VENDOR", "SMALLHW", "MIDHW", "BIGHW"}
    check(s["hardware"] == len(hw), "hardware drivers: %d, not %d" % (s["hardware"], len(hw)))
    check("BUSCORE" not in s["dropped"] and not T.on("BUSCORE"), "a bus core no kept driver uses goes, as a library")
    check(T.on("VFIOISH"), "a driver bound by driver_override alone stays")
    check(T.on("VIRT"), "a driver with no device table stays")
    check(T.on("HWE") and T.on("HWF"), "the bound and the named drivers stay")
    check(not T.on("HWA") and not T.on("HWB") and not T.on("OFONLY"), "unused hardware drivers go")
    check(not T.on("HWA_OPT") and not T.on("SAT") and not T.on("INSIDE_IF"), "what depends on a dropped driver goes")
    check(not T.on("LIBY") and not T.on("HWC"), "a library only unused drivers select goes with them")
    check(not T.on("GLUE") and not T.on("DCORE"), "a driver core goes once its every user is off")
    check(T.on("ECORE"), "a core a bound driver uses stays")
    check(not T.on("HWX") and T.on("DLIB") and T.on("OUTLIB"), "a library whose loss moves a symbol outside stays")
    check(s["kept_libraries"] == {"DLIB": "outside OUTLIB"}, "and says why: %s" % s["kept_libraries"])
    check(not T.on("HWY") and T.on("BFEAT"), "a built-in feature stays when the drivers using it go")
    check(
        s["libraries"] == ["BUSCORE", "COSTLY", "DCORE", "LIBY", "SOCLIB", "TUNERLIB"],
        "the libraries that went: %s" % s["libraries"],
    )
    check(
        set(s["restored"]) == {"HWD", "HWG", "SMALLHW"},
        "only what moves outside or turns on is given back: %s" % sorted(s["restored"]),
    )
    check(T.on("OUTSIDE_FEAT") and T.on("HWD"), "nothing with an object outside drivers/ changes")
    check(not T.on("HWH") and not T.on("HELPER"), "a helper outside only unused drivers ask for goes with them")
    check(not T.on("ROUTINE"), "so does a routine of lib/ that only they call")
    check(T.on("STDVIRT") and T.on("STDOF"), "a driver of what a standard defines stays")
    check(T.on("STDNAMED"), "so does one whose table names the standard's ID as a header does")
    check(not T.on("MIXEDOF"), "a driver a vendor's device tree name matches goes")
    check(T.on("THERMAL_ZONE"), "a core subsystem's own driver stays")
    check(not T.on("NVME_VENDOR"), "a vendor's driver in a core subsystem's directory goes")
    check(T.on("WIDELIB"), "a library many directories use stays without a user")
    check(not T.on("SOCLIB") and not T.on("TUNERLIB"), "a library in a vendor's directory goes")
    check(T.on("HOSTED") and T.on("SMALLHW") and not T.on("MIDHW"), "one without a prompt keeps its smallest selector")
    check(s["restored"].get("SMALLHW") == "shared HOSTED", "and says which: %s" % s["restored"].get("SMALLHW"))
    check(not T.on("COSTLY") and not T.on("BIGHW"), "but not a large driver")
    check(
        set(s["subsystem"]) == {"STDVIRT", "STDNAMED", "STDOF", "THERMAL_ZONE", "WIDELIB", "HOSTED"}
        and s["standard"] == 4,
        "what stayed as a subsystem's own is recorded: %s" % s["subsystem"],
    )
    check(T.on("HWG") and not T.on("DEFON"), "nothing is turned on by a trim")
    check(T.on("KEEP_FEATURE") and T.on("KEEPME"), "features keep their answers")
    check(s["orphans"] == 1, "an object a dropped driver's directory holds is counted: %d" % s["orphans"])
    changed = {x for x in set(full.value) | set(T.value) if full.state(x) != T.state(x)}
    kc = drivers.Kconfig(root, "x86")
    check(
        {x for x in changed if not kc.area(x)} == {"HELPER", "ROUTINE"},
        "only driver-area symbols and their helpers changed",
    )
    return work


def named_library(root, conf):
    work = os.path.join(root, "work-named")
    os.makedirs(work)
    named = os.path.join(root, "named-lib.config")
    with open(named, "w") as f:
        f.write("CONFIG_HWF=m\nCONFIG_LIBY=m\n")
    args = ["trim", "--source", root, "--srcarch", "x86", "--config", os.path.join(root, "full.config"), "--work", work]
    args += [
        "--olddefconfig",
        olddefconfig_command(root, conf),
        "--needs",
        os.path.join(root, "needs"),
        "--named",
        named,
    ]
    rc = quiet(drivers.main, args)
    with open(os.path.join(work, "trim.json")) as f:
        s = json.load(f)
    T = drivers.Config(os.path.join(work, "guest.config"))
    check(rc == 0 and T.on("LIBY") and T.on("HWC"), "a named library keeps its cheapest selector")
    check(s["restored"].get("HWC") == "keeps LIBY", "and the reason names it: %s" % s["restored"].get("HWC"))


def untrim(root, work):
    cfg = os.path.join(root, "edited.config")
    T = drivers.Config(os.path.join(work, "guest.config"))
    lines = [("# CONFIG_VIRT is not set" if line.startswith("CONFIG_VIRT=") else line) for line in T.lines]
    check(T.state("VIRT") == "m", "a tristate the full config holds as a module stays one")
    with open(cfg, "w") as f:
        f.write("\n".join(lines) + "\n")
    rc = quiet(drivers.main, ["untrim", "--config", cfg, "--work", work])
    F = drivers.Config(cfg)
    check(rc == 0 and F.on("HWA") and F.on("HWB"), "untrim puts the full answers back")
    check(F.state("VIRT") == "n", "an answer set by hand in the trimmed .config is carried")
    with open(os.path.join(work, "hand.json")) as f:
        check(json.load(f) == {"VIRT": "n"}, "what was set by hand is remembered for the next trim")


def retrim(root, work, conf):
    cfg = os.path.join(root, "handset.config")
    T = drivers.Config(os.path.join(work, "guest.config"))
    lines = [("CONFIG_HWB=m" if line == "# CONFIG_HWB is not set" else line) for line in T.lines]
    with open(cfg, "w") as f:
        f.write("\n".join(lines) + "\n")
    quiet(drivers.main, ["untrim", "--config", cfg, "--work", work])
    needs, named = os.path.join(root, "needs"), os.path.join(root, "named.config")
    args = ["trim", "--source", root, "--srcarch", "x86", "--config", cfg, "--work", work]
    args += ["--olddefconfig", olddefconfig_command(root, conf), "--needs", needs, "--named", named]
    sink = os.path.join(root, "retrim.out")
    saved = sys.stdout
    with open(sink, "w") as f:
        sys.stdout = f
        try:
            rc = drivers.main(args)
        finally:
            sys.stdout = saved
    with open(sink) as f:
        said = f.read()
    T2 = drivers.Config(os.path.join(work, "guest.config"))
    check(rc == 0 and not T2.on("HWB"), "a driver turned on by hand and named nowhere is trimmed again")
    check("CONFIG_HWB=m is off again: nothing bound or named needs it" in said, "and the trim says so")


def checks(root):
    needs = os.path.join(root, "check.needs")
    rows = [
        ("pci", "0000:00:01.0", "nvme"),
        ("pci", "0000:00:02.0", "virtio-pci"),
        ("pci", "0000:00:03.0", "virtio-pci"),
        ("amba", "9000000.pl011", "uart-pl011"),
        ("mdio_bus", "Fixed MDIO bus.0:00", "SMSC LAN911x Internal PHY"),
    ]
    with open(needs, "w") as f:
        f.writelines("\t".join(("bound", "m") + r + ("-", "-")) + "\n" for r in rows)
    renumbered = [rows[0], ("pci", "0000:00:04.0", "virtio-pci"), ("pci", "0000:00:05.0", "virtio-pci")] + rows[3:]
    cases = [
        (rows, 0, "every device bound as the scan saw it"),
        (renumbered, 0, "devices renumbered, each driver bound as often"),
        (rows[:2] + rows[3:], 1, "one virtio-pci device lost its driver"),
        (rows[:3] + rows[4:], 1, "pl011 lost its driver"),
        (rows[:4], 1, "a driver whose name has blanks lost its device"),
        ([], 1, "nothing bound"),
    ]
    for n, (bound, want, what) in enumerate(cases):
        path = os.path.join(root, "bound.%d" % n)
        with open(path, "w") as f:
            f.writelines("\t".join(r) + "\n" for r in bound)
        rc = quiet(drivers.main, ["check", "--needs", needs, "--profile", "m", "--bound", path])
        check(rc == want, "check: %s (status %d, not %d)" % (what, rc, want))
    old, new = os.path.join(root, "gone.old"), os.path.join(root, "gone.new")
    with open(old, "w") as f:
        f.writelines("\t".join(("bound", "m") + r + ("-", "-")) + "\n" for r in rows)
        f.write("\t".join(("bound", "gone-machine", "pci", "0000:00:09.0", "e1000", "-", "-")) + "\n")
    for kept, want, what in (
        (renumbered, 0, "a new scan binding each driver as often loses nothing"),
        (rows[:2] + rows[3:], 1, "a device the new scan leaves unbound is named"),
    ):
        with open(new, "w") as f:
            f.writelines("\t".join(("bound", "m") + r + ("-", "-")) + "\n" for r in kept)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = drivers.main(["gone", "--old", old, "--new", new])
        check(rc == want, "gone: %s (status %d, not %d)" % (what, rc, want))
        check(
            ("gone         m: pci 0000:00:03.0 (virtio-pci)" in out.getvalue()) == bool(want)
            and "gone-machine" not in out.getvalue(),
            "gone names only the lost device of a machine both scans booted: %r" % out.getvalue(),
        )


def kernel_messages(root):
    src = os.path.join(root, "kmsg-src")
    os.makedirs(os.path.join(src, "include", "linux"))
    os.makedirs(os.path.join(src, "kernel"))
    with open(os.path.join(src, "include", "linux", "panic.h"), "w") as f:
        f.write("#define TAINT_WARN\t\t\t9\n#define TAINT_OOT_MODULE\t\t12\n")
    with open(os.path.join(src, "kernel", "panic.c"), "w") as f:
        f.write("\tTAINT_FLAG(WARN,\t\t\t'W', ' '),\n\tTAINT_FLAG(OOT_MODULE,\t\t'O', ' '),\n")
    old = os.path.join(root, "kmsg-v46")
    os.makedirs(os.path.join(old, "kernel"))
    with open(os.path.join(old, "kernel", "panic.c"), "w") as f:
        f.write("#define TAINT_OOT_MODULE\t\t12\n\t{ TAINT_OOT_MODULE,\t\t'O', ' ' },\n")
    check(drivers.taint_names(old) == {12: "O (OOT_MODULE)"}, "dmesg: v4.6's taint table is read")
    syscall = [
        "[    2.246588] swapon[1519]: syscall 291",
        "[    2.246826] Code: 93407c42 2a0303e3 d2802468 d4000001 (b140041f) ",
        "[    2.247179] CPU: 1 PID: 1519 Comm: swapon Not tainted 4.6.7+ #32",
        "[    2.247293] Hardware name: linux,dummy-virt (DT)",
    ]
    scan = os.path.join(root, "kmsg.scan")
    with open(scan, "w") as f:
        f.write(
            "\n".join(syscall + ["[    6.5] gpio gpiochip0: Static allocation of GPIO base is deprecated", "KBLT|0"])
        )
    console = os.path.join(root, "kmsg.console")
    with open(console, "w") as f:
        lines = [x.replace("1519", "1630").replace("2.24", "3.11") for x in syscall] + [
            "[    6.7] gpio gpiochip3: Static allocation of GPIO base is deprecated",
            "qemu-system-aarch64: warning: the option is deprecated",
            "[    0.9] ------------[ cut here ]------------",
            "[    0.9] WARNING: CPU: 0 PID: 1 at drivers/foo.c:12 foo_probe+0x10/0x20",
            "[    0.9] Modules linked in:",
            "[    0.9] CPU: 0 UID: 0 PID: 1 Comm: swapper/0 Not tainted 7.4.0 #1",
            "[    1.0] virtio_net virtio0: virtio: device refuses features: 3",
            "[    1.1] DMAR: [DMA Read NO_PASID] Request device [00:03.0] fault addr 0x1000",
            "[    1.2] iommu: Default domain type: Translated",
            "[    1.3] x11: 0000007ff218b7d0 [    1.4] udevd[1735]: syscall 439",
            "[    1.4] Code: 93407c42",
            "[    1.4] CPU: 1 PID: 1735 Comm: udevd Not tainted 4.6.7+ #32",
            "[    1.500] unrelated: printed half a second earlier",
            "[    2.000100] workqueue: WQ_MEM_RECLAIM a:b is flushing !WQ_MEM_RECLAIM c:d",
            "[    2.000120] ------------[ cut here ]------------",
            "[    2.000140] WARNING: CPU: 1 PID: 61 at kernel/workqueue.c:2444 check_flush_dependency+0x130/0x140",
            "[    2.000160] Modules linked in:",
            "[    2.000180] CPU: 1 PID: 61 Comm: kworker/u5:1 Not tainted 4.6.7+ #32",
            "[    3.000000] unrelated: printed half a second earlier",
            "[    3.500000] ------------[ cut here ]------------",
            "[    3.500010] WARNING: CPU: 0 PID: 9 at kernel/bar.c:7 bar+0x1/0x2",
            "[    3.500020] CPU: 0 PID: 9 Comm: baz Not tainted 4.6.7+ #32",
            "[    4.000000] ------------[ cut here ]------------",
            "[    4.000010] refcount_t: underflow; use-after-free.",
            "[    4.000020] WARNING: CPU: 0 PID: 9 at lib/refcount.c:28 refcount_warn+0x1/0x2",
            "[    4.000030] CPU: 0 UID: 0 PID: 9 Comm: baz Not tainted 7.4.0 #1",
            "printf 'KBLT|%s\\n' \"$(cat /proc/sys/kernel/tainted)\"",
            "KBLT|4608\r",
        ]
        f.write("\n".join(lines) + "\n")
    fresh = os.path.join(root, "kmsg.new")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = drivers.main(
            ["dmesg", "--source", src, "--profile", "m", "--console", console, "--scan", scan, "--new", fresh]
        )
    with open(fresh) as f:
        got = f.read().splitlines()
    want = [
        "deprecated: qemu-system-aarch64: warning: the option is deprecated",
        "stack dump: WARNING: CPU: 0 PID: 1 at drivers/foo.c:12 foo_probe+0x10/0x20",
        "virtio: virtio_net virtio0: virtio: device refuses features: 3",
        "iommu fault: DMAR: [DMA Read NO_PASID] Request device [00:03.0] fault addr 0x1000",
        "stack dump: WARNING: CPU: 1 PID: 61 at kernel/workqueue.c:2444 check_flush_dependency+0x130/0x140, just after: "
        "workqueue: WQ_MEM_RECLAIM a:b is flushing !WQ_MEM_RECLAIM c:d",
        "stack dump: WARNING: CPU: 0 PID: 9 at kernel/bar.c:7 bar+0x1/0x2",
        "stack dump: WARNING: CPU: 0 PID: 9 at lib/refcount.c:28 refcount_warn+0x1/0x2, just after: "
        "refcount_t: underflow; use-after-free.",
        "taint: W (WARN) O (OOT_MODULE)",
    ]
    check(rc == 0 and got == want, "dmesg: what the scan's boot did not print is new: %r" % got)
    # udevd's unknown syscall counts as the scan's swapon one: whichever task
    # hits the rate limit first reports it, under its own syscall number.
    check(
        "kernel       m: 3 line(s) the scan's boot printed too, so not the trim's (deprecated 1, stack dump 2)"
        in out.getvalue(),
        "dmesg: what the scan's boot printed too is counted, numbers aside: %r" % out.getvalue(),
    )
    faulted, refault = os.path.join(root, "kmsg.fault"), os.path.join(root, "kmsg.refault")
    fault = "unhandled level 2 translation fault (11) at 0x00000000, esr 0x92000006"
    with open(faulted, "w") as f:
        f.write("[    2.0] bar[12]: %s\n[    2.0] CPU: 0 PID: 12 Comm: bar Not tainted 4.6.7+ #32\n" % fault)
    with open(refault, "w") as f:
        f.write("[    2.1] foo[77]: %s\n[    2.1] CPU: 1 PID: 77 Comm: foo Not tainted 4.6.7+ #32\n" % fault)
    with contextlib.redirect_stdout(io.StringIO()):
        rc = drivers.main(
            ["dmesg", "--source", src, "--profile", "m", "--console", refault, "--scan", faulted, "--new", fresh]
        )
    with open(fresh) as f:
        got = f.read().splitlines()
    check(rc == 0 and got == ["stack dump: foo[77]: %s" % fault], "dmesg: another task's fault is new: %r" % got)
    mixed, plain = os.path.join(root, "kmsg.mixed"), os.path.join(root, "kmsg.plain")
    with open(plain, "w") as f:
        f.write("udevd[1]: syscall 439\nCPU: 0 PID: 1 Comm: udevd Not tainted\nx1 : 0000007f8c9bbe80 x0 : 000b0000\n")
    with open(mixed, "w") as f:
        f.write(
            "[    3.51] udevd[1720]: syscall 439\n[    3.51] udevd[1723]: syscall 439\n"
            "[    3.51] CPU: 0 PID: 1720 Comm: udevd Not tainted 4.6.7+ #32\n"
            "[    3.51] pc : [<0000007fa9ca5f54>] lr : [<0000007fa9dd5af4>] pstate: 60000000\n"
            "[    3.51] x1 : 0000007f8c9bbe80 x0 : 000000000000000b\n"
            "[    3.52] CPU: 1 PID: 1723 Comm: udevd Not tainted 4.6.7+ #32\n"
        )
    with contextlib.redirect_stdout(io.StringIO()):
        rc = drivers.main(
            ["dmesg", "--source", src, "--profile", "m", "--console", mixed, "--scan", plain, "--new", fresh]
        )
    check(rc == 0 and os.path.getsize(fresh) == 0, "dmesg: two CPUs' dumps interleaved keep their causes")
    # What v4.6-arm64 printed on two CPUs at once, a register's line and the other
    # CPU's text on one line, and x86 lines that no cause may be read from either.
    joined = os.path.join(root, "kmsg.joined")
    for body in (
        "[    9.37] x21: 0000007f7aad8000 [    9.37] scsi_id[1686]: syscall 293\n[    9.37] x20: 0000007f7a903020 \n"
        "[    9.37] x19: 0000007f7a903740 Code: d2800002 d28024a8 b9000405 d4000001 (3140041f) \n",
        "[    9.37] scsi_id[1686]: syscall 293\n[    9.37] RIP: 0010:native_halt+0xf/0x20\n[    9.37]  <TASK>\n"
        "[    9.37] RSP: 0018:ffffc90000003e70 EFLAGS: 00000246\n[    9.37]  ? do_idle+0x1/0x2\n[    9.37]  </TASK>\n"
        "[    9.37] FS:  0000000000000000(0000) GS:ffff88807c600000(0000) knlGS:0000000000000000\n"
        "[    9.37] ---[ end trace 0000000000000000 ]---\n",
    ):
        with open(joined, "w") as f:
            f.write(body + "[    9.38] CPU: 0 PID: 1686 Comm: scsi_id Not tainted 4.6.7+ #5\n")
        with contextlib.redirect_stdout(io.StringIO()):
            drivers.main(
                ["dmesg", "--source", src, "--profile", "m", "--console", joined, "--scan", plain, "--new", fresh]
            )
        with open(fresh) as f:
            got = f.read()
        check(got == "", "dmesg: a register's line with another CPU's text is no cause: %r" % got)
    with open(joined, "w") as f:
        f.write("[    9.37] x20: 0000007f7a903020 Bad things in foo\n[    9.38] CPU: 0 PID: 1 Comm: a Not tainted\n")
    with contextlib.redirect_stdout(io.StringIO()):
        drivers.main(["dmesg", "--source", src, "--profile", "m", "--console", joined, "--scan", plain, "--new", fresh])
    with open(fresh) as f:
        got = f.read()
    check(got.endswith("Bad things in foo\n"), "dmesg: a cause joined to a register's line is still told: %r" % got)
    clean = os.path.join(root, "kmsg.clean")
    with open(clean, "w") as f:
        f.write("[    1.0] virtio_blk virtio1: [vda] 2097152 512-byte logical blocks\nKBLT|0\n")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = drivers.main(
            ["dmesg", "--source", src, "--profile", "m", "--console", clean, "--scan", scan + ".none", "--new", fresh]
        )
    check(
        rc == 0 and os.path.getsize(fresh) == 0 and "kernel       m: no stack dump" in out.getvalue(),
        "dmesg: a clean boot is said to be clean, with no scan to compare: %r" % out.getvalue(),
    )
    with contextlib.redirect_stdout(io.StringIO()):
        rc = drivers.main(
            ["dmesg", "--source", src, "--profile", "m", "--console", console, "--scan", scan + ".none", "--new", fresh]
        )
    with open(fresh) as f:
        check(rc == 0 and len(f.read().splitlines()) == 11, "dmesg: with no scan's console, everything is new")


def reference(root):
    ref = os.path.join(root, "ref")
    os.makedirs(os.path.join(root, "drivers", "x"), exist_ok=True)
    for name in ("a.c", "b.c"):
        open(os.path.join(root, "drivers", "x", name), "w").close()
    open(os.path.join(root, "drivers", "x", ".b.o.cmd"), "w").close()
    line = (
        "set -e;  echo '  CC [M]  drivers/x/a.o';  trap 'rm -f drivers/x/a.o; trap - HUP; kill -s HUP $$' HUP; "
        "gcc -Wp,-MMD,drivers/x/.a.o.d -nostdinc -I%s/include -I./include -I ./arch/x86/include/generated "
        '-include ./include/linux/kconfig.h -D"KBUILD_MODNAME=KBUILD_STR(a;b)" -c -o drivers/x/a.o %s/drivers/x/a.c; '
        "./tools/objtool/objtool --hacks drivers/x/a.o\n"
        "set -e; gcc -nostdinc -c -o drivers/x/b.o %s/drivers/x/b.c\n"
        "set -e; gcc -nostdinc -c -o lib/c.o %s/lib/c.c\n"
    ) % (root, root, root, root)
    dry = os.path.join(root, "dry.txt")
    with open(dry, "w") as f:
        f.write(line)
    units = drivers.reference_units(dry, root, ref)
    check(
        [u["file"] for u in units] == [os.path.join(root, "drivers/x/a.c"), os.path.join(root, "drivers/x/b.c")],
        "every compile under drivers/ and sound/, a stale .cmd of the build's or not",
    )
    words = shlex.split(units[0]["command"]) if units else []
    check(words[:2] == ["gcc", "-I" + os.path.join(ref, "include")], "the objtree's generated headers come first")
    check(
        "-I" + os.path.join(ref, "include") in words[2:] and os.path.join(ref, "arch/x86/include/generated") in words,
        "relative paths are the objtree's",
    )
    check(os.path.join(ref, "include/linux/kconfig.h") in words, "a relative -include is the objtree's")
    check("-DKBUILD_MODNAME=KBUILD_STR(a;b)" in words, "a quoted ; does not split a command")


def clean_view(root):
    src = os.path.join(root, "view-src")
    state = (
        ".config",
        "include/config/x",
        "include/generated/autoconf.h",
        "arch/x86/include/generated/asm/a.h",
        "arch/arm64/include/generated/b.h",
    )
    for rel in state + ("include/linux/a.h", "arch/x86/include/asm/b.h"):
        path = os.path.join(src, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
    other = [g for g in os.getgroups() if g != os.getgid()]
    if other:
        for top, _, files in os.walk(os.path.join(src, "arch/x86/include/generated")):
            for path in [top] + [os.path.join(top, n) for n in files]:
                os.chown(path, -1, other[0])
    view = os.path.join(root, "view")
    script = 'KBL_REPO="%s"; source "$KBL_REPO/lib/common.sh"; source "$KBL_REPO/lib/build.sh"; ' % os.path.dirname(
        here
    )
    r = subprocess.run(
        ["bash", "-c", script + '_clean_view "$1" "$2" && echo "$KBL_IMAGE"', "bash", src, view],
        capture_output=True,
        text=True,
    )
    spec, _, image = r.stdout.strip().partition("\n")
    check(spec == "%s:%s:O,upperdir=%s/upper,workdir=%s/work" % (src, src, view, view), "the clean view is an overlay")
    upper = os.path.join(view, "upper")
    outs = {}
    for top, _, files in os.walk(upper):
        for name in files:
            st = os.lstat(os.path.join(top, name))
            outs[os.path.relpath(os.path.join(top, name), upper)] = stat.S_ISCHR(st.st_mode) and st.st_rdev == 0
    hidden = [".config", "include/config", "include/generated", "arch/x86/include/generated"]
    check(
        sorted(outs) == sorted(hidden + ["arch/arm64/include/generated"]) and all(outs.values()),
        "whiteouts hide the in-tree build and nothing else",
    )
    podman = shutil.which("podman")
    if not podman or subprocess.run([podman, "image", "exists", image]).returncode != 0:
        skipped.append("the clean view in a container: no podman or no %s image" % image)
        return
    inside = (
        'cd "$1" && for p in .config include/config include/generated arch/x86/include/generated '
        "arch/arm64/include/generated; do test ! -e $p || echo shown $p; done; "
        "test -e include/linux/a.h && test -e arch/x86/include/asm/b.h && echo x > include/linux/a.h && echo clean"
    )
    r = subprocess.run(
        [podman, "run", "--rm", "--log-driver=none", "-v", spec, image, "sh", "-c", inside, "sh", src],
        capture_output=True,
        text=True,
    )
    check(
        r.stdout.strip() == "clean",
        "a container sees the source without its in-tree build%s: %s"
        % (" (one directory in a group the namespace cannot map)" if other else "", (r.stdout + r.stderr).strip()),
    )
    check(
        os.path.getsize(os.path.join(src, "include/linux/a.h")) == 0
        and os.path.isfile(os.path.join(upper, "include/linux/a.h")),
        "a write in the view lands in its upper layer, not in the source",
    )
    subprocess.run(["rm", "-rf", view])
    check(not os.path.exists(view), "the view is removed after use")


def unbuilt(root):
    import tagview

    src = os.path.join(root, "unbuilt")
    files = {
        "drivers/x/a.c": '#include "a.h"\n#include <linux/only.h>\n#ifdef NEVER\n#include <linux/off.h>\n#endif\n',
        "drivers/x/a.h": "",
        "drivers/y/b.c": "#include <linux/shared.h>\n",
        "include/linux/only.h": '#include "deep.h"\n',
        "include/linux/deep.h": "",
        "include/linux/off.h": "",
        "include/linux/shared.h": "",
    }
    for rel, text in files.items():
        os.makedirs(os.path.dirname(os.path.join(src, rel)), exist_ok=True)
        with open(os.path.join(src, rel), "w") as f:
            f.write(text)
    unit = {"directory": src, "file": os.path.join(src, "drivers/x/a.c"), "command": "gcc -I%s/include -c a.c" % src}
    compiled = {"drivers/y/b.c", "include/linux/shared.h"}
    whole = tagview.named_by(src, [unit], compiled)
    check(
        whole
        == {"drivers/x/a.c", "drivers/x/a.h", "include/linux/only.h", "include/linux/deep.h", "include/linux/off.h"},
        "an unbuilt driver brings in what its #includes name, under any #if, and nothing the build compiles",
    )


def mode_and_usage():
    repo = os.path.dirname(here)
    script = "; ".join(
        ['KBL_REPO="%s"' % repo, "KBL_LAB=$KBL_REPO/lab"]
        + ["source $KBL_REPO/lib/%s" % n for n in ("common.sh", "registry.sh", "build.sh", "drivers.sh")]
        + [
            'kbl_tree_get() { [[ "$2" == DRIVERS ]] && printf "%s\\n" "$1" || command kbl_tree_get "$@"; }',
            '(_drv_mode bogus; echo "went on")',
            'echo "rc=$?"',
            '_drv_mode ""; echo "mode=$_KBL_DRV_MODE"',
            "(cmd_drivers why)",
            'echo "rc=$?"',
        ]
    )
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    out = r.stdout.split()
    check(
        out[:1] == ["rc=1"] and "went on" not in r.stdout, "a DRIVERS that is neither guest nor all stops the command"
    )
    check("mode=guest" in out, "no DRIVERS is guest")
    check(
        out[-1:] == ["rc=1"] and "kbuildlab: drivers why: which Kconfig symbol" in r.stderr,
        "drivers why without a symbol says what it needs: %s" % r.stderr.strip()[-120:],
    )


def shell_functions():
    repo = os.path.dirname(here)
    called = set()
    for name in ("build.sh", "tags.sh", "update.sh", "drivers.sh"):
        with open(os.path.join(repo, "lib", name)) as f:
            called |= set(re.findall(r"\b(_drv_[a-z_]+|cmd_drivers)\b", f.read()))
    script = "; ".join(
        ['KBL_REPO="%s"' % repo, "KBL_LAB=$KBL_REPO/lab"]
        + [
            "source $KBL_REPO/lib/%s" % n
            for n in ("common.sh", "registry.sh", "build.sh", "lab.sh", "tags.sh", "update.sh", "drivers.sh")
        ]
        + ["declare -F %s >/dev/null || echo missing %s" % (fn, fn) for fn in sorted(called)]
    )
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    check(
        not r.stdout.strip() and r.returncode == 0,
        "every driver function the shell calls is defined: %s" % r.stdout.strip(),
    )


def verified(root):
    repo = os.path.dirname(here)
    data = os.path.join(root, "verified")
    os.makedirs(data)
    with open(os.path.join(data, "rec"), "w") as f:
        f.write("# scan\nprofile\tmachine\t--emulate\n")
    script = "; ".join(
        ['KBL_REPO="%s"' % repo, "KBL_LAB=$KBL_REPO/lab", 'D="%s"' % data]
        + ["source $KBL_REPO/lib/%s" % n for n in ("common.sh", "registry.sh", "build.sh", "drivers.sh")]
        + [
            'kbl_tree_data() { printf "%s\\n" "$D"; }',
            'kbl_tree_get() { printf "%s\\n" "${MODE:-}"; }',
            "kbl_tree_label() { echo t; }",
            'kbl_tree_src() { printf "%s\\n" "$D"; }',
            '_drv_record() { printf "%s\\n" "$D/rec"; }',
            '_drv_work() { printf "%s\\n" "$D/work"; }',
            "_drv_idle() { :; }",
            "_drv_boot() { :; }",
            'v() { if _drv_verified t; then echo "$1=yes"; else echo "$1=no"; fi; }',
            "v none",
            'echo 1 >"$D/build.stamp"',
            "v built",
            "python3() { return 1; }",
            "_drv_check t",
            "v failed",
            "python3() { return 0; }",
            "_drv_check t",
            "v checked",
            'echo 2 >"$D/build.stamp"',
            "v rebuilt",
            "MODE=all v all",
        ]
    )
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    got = dict(w.split("=") for w in r.stdout.split() if "=" in w)
    check(got.get("none") == "no" and got.get("built") == "no", "a build no boot compared is not verified: %s" % got)
    check(got.get("failed") == "no", "a comparison that failed verifies nothing")
    check(got.get("checked") == "yes", "a comparison that held verifies that build")
    check(got.get("rebuilt") == "no", "a new build is booted again")
    check(got.get("all") == "yes", "DRIVERS=all has nothing to boot against")


def warned_stage(root):
    repo = os.path.dirname(here)
    rec = os.path.join(root, "warned", "record")
    os.makedirs(os.path.dirname(rec))
    script = "; ".join(
        ['KBL_REPO="%s"' % repo, "source $KBL_REPO/lib/common.sh", "source $KBL_REPO/lib/update.sh", ': >"%s"' % rec]
        + [
            '_update_stage "%s" t1 boot bash -c \'echo x >>"$_KBL_NOTES"\'' % rec,
            '_update_stage "%s" t2 boot true' % rec,
            '_update_stage "%s" t3 boot false' % rec,
            '_update_summary "%s"' % rec,
        ]
    )
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=dict(os.environ, NO_COLOR="1"))
    with open(rec) as f:
        got = [line.split("\t")[2] for line in f.read().splitlines()]
    check(got == ["warn", "ok", "fail"], "update: a stage that wrote notes is recorded as warned: %s" % got)
    check(
        os.listdir(os.path.dirname(rec)) == ["record"] and "! done, with warnings" in r.stdout,
        "update: the summary marks it and its notes are gone: %r" % r.stdout,
    )


def boots_together(root):
    repo = os.path.dirname(here)
    top = os.path.join(root, "boots")
    os.makedirs(top)
    trees = ("one", "two", "slow", "flaky", "lost", "unscanned", "broken")
    for t in trees:
        os.makedirs(os.path.join(top, t))
    script = """
KBL_REPO="%s" T="%s"
source $KBL_REPO/lib/common.sh; source $KBL_REPO/lib/update.sh
nproc() { echo 64; }
kbl_tree_id() { echo "$1"; }
kbl_tree_label() { echo "$1"; }
note() { echo "$*" >>"$T/order"; }
_drv_scanned() { [[ "$1" != broken ]] || die "DRIVERS is wrong"; [[ "$1" != unscanned ]]; }
_drv_check() {
    note "check $1"
    case "$1" in
        one) until [[ -e "$T/two.up" ]]; do sleep 0.05; done; echo "a new warning" >>"$_KBL_NOTES" ;;
        two) touch "$T/two.up" ;;
        slow) sleep 1; note "slow done" ;;
        *) die "$1 did not boot" ;;
    esac
}
_update_drivers() { note "alone $1"; [[ "$1" != lost ]] || die "$1 lost a driver"; }
_update_stale() { note "stale $*"; }
_KBL_BOOT_QUEUE=(one two $'slow\\tcurrent' flaky lost unscanned broken)
: >"$T/record"
_update_boots "$T/record" 0 --fresh; echo "rc $?"
_KBL_BOOT_QUEUE=(two)
_update_boots "$T/record" 0; echo "rc $?"
_KBL_BOOT_QUEUE=()
_update_boots "$T/record" 0; echo "rc $?"
""" % (repo, top)
    r = subprocess.run(["bash", "-uc", script], capture_output=True, text=True, timeout=60)
    with open(os.path.join(top, "order")) as f:
        order = f.read().splitlines()
    with open(os.path.join(top, "record")) as f:
        rows = [line.split("\t")[:3] for line in f.read().splitlines()]
    last = {name: result for name, stage, result in rows if stage == "boot"}
    check(
        [line for line in r.stdout.splitlines() if line.startswith("rc ")] == ["rc 1", "rc 0", "rc 0"],
        "update: only a tree that fails alone fails the boots: %s %s" % (r.stdout, r.stderr),
    )
    check(
        last == {**dict.fromkeys(trees, "ok"), "one": "warn", "lost": "fail"},
        "update: each tree has the result of its last boot: %s" % last,
    )
    alone = [line for line in order if line.startswith("alone ")]
    check(
        sorted(alone) == ["alone broken", "alone flaky", "alone lost", "alone two", "alone unscanned"]
        and order.index("slow done") < order.index(alone[0]),
        "update: a tree that needs a scan, or failed beside others, boots after them: %s" % order,
    )
    check(
        [line for line in order if line.startswith("stale ")] == ["stale slow %s/record 0 --fresh" % top],
        "update: the indexes of a tree with a current build are looked at after its boot: %s" % order,
    )


def boot_ports():
    """Two boots at once, or a program that polls a well-known port, must not meet
    at the tree's gdb port: a connection there stops the guest."""
    import drvlive

    asked = []

    class Guest:
        def __init__(self, tree, options, timeout):
            asked.append(dict(zip(options[::2], options[1::2])))
            raise RuntimeError("no boot")

    saved = sys.modules.get("guestpty")
    sys.modules["guestpty"] = types.SimpleNamespace(Guest=Guest)
    try:
        for _ in range(2):
            try:
                drvlive.main(
                    ["boot", "--tree", "t", "--qmp-port", "0", "--vmlinux", "v", "--bound", "b", "--", "--emulate"]
                )
            except RuntimeError:
                pass
    finally:
        sys.modules.pop("guestpty")
        if saved:
            sys.modules["guestpty"] = saved
    ports = [x.get(o) for x in asked for o in ("--port", "--qmp-port")]
    check(
        len(asked) == 2 and None not in ports and len(set(ports)) == 4,
        "a scan's boots each listen on ports of their own: %s" % asked,
    )


def console():
    """A console is read in pieces, and a check must not see where they end."""
    import guestpty

    sent = "a\x1b[1;36mkbl\x1b[m\r\n\x1b(B\u2500 \x1b[?25h end".encode()
    wrong = []
    for cut in range(len(sent) + 1):
        plain = guestpty.Plain()
        said = plain.feed(sent[:cut]) + plain.feed(sent[cut:])
        if said != "akbl\n\u2500  end":
            wrong.append("%d: %r" % (cut, said))
    check(not wrong, "a console without its escape sequences, cut at byte " + ", ".join(wrong))


def main(argv):
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    with tempfile.TemporaryDirectory(prefix="kbl-drivers-") as root:
        make_tree(root)
        shell_functions()
        mode_and_usage()
        boot_ports()
        verified(root)
        warned_stage(root)
        boots_together(root)
        unbuilt(root)
        parsers(root)
        checks(root)
        kernel_messages(root)
        reference(root)
        clean_view(root)
        console()
        conf = find_conf()
        if conf:
            work = trim(root, conf)
            named_library(root, conf)
            untrim(root, work)
            retrim(root, work, conf)
        else:
            skipped.append("trim and untrim: no scripts/kconfig/conf to run olddefconfig with")
    print(
        "%d checks, %s%s"
        % (
            checked,
            "all hold" if not failed else "%d failed" % failed,
            "; skipped " + "; ".join(skipped) if skipped else "",
        )
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
