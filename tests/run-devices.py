#!/usr/bin/env python3
"""Hold `kbuildlab run` to the devices it gives a guest that asks for none.

    run-devices.py TREE

TREE is a registered x86_64 tree on q35; its kernel image is borrowed, read-only, by a copy of
the tree in a registry of this test's own.  No guest starts: a program in QEMU's place answers
what devices there are, as the real one does but for those it is told to hide, and writes down
the command line that it is given.
"""

import itertools
import os
import re
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.dirname(here)
KBL = os.path.join(repo, "bin", "kbuildlab")
ID = "d" * 16
STAND_IN = r"""#!/usr/bin/env python3
import os, re, subprocess, sys
words = sys.argv[1:]
if "help" in " ".join(words[-2:]) or "--version" in words:
    said = subprocess.run(["qemu-system-x86_64", *words], capture_output=True, text=True).stdout
    for hidden in os.environ["HIDE"].split():
        said = re.sub(r"(?m)^.*\b%s\b.*\n" % hidden, "", said)
    print(said, end="")
else:
    with open(os.environ["GIVEN"], "w") as f:
        f.write("\n".join(words))
"""
EXPRESS = ("edu", "igb", "nvme-ns", "virtio-mem-pci", "virtio-pmem-pci", "cxl-type3")
BUSES = (
    "nvme",
    "virtio-scsi-pci",
    "usb-storage",
    "virtio-gpu-pci",
    "virtio-sound-pci",
    "virtio-crypto-pci",
    "ctucan_pci",
)


def real(*args):
    r = subprocess.run([KBL, *args], capture_output=True, text=True)
    return r.stdout.strip()


def main(argv):
    if len(argv) != 1 or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    tree = argv[0]
    if real("get", tree, "ARCH") != "x86_64" or not real("get", tree, "MACHINE").startswith("q35"):
        print("run-devices.py: %s is no x86_64 tree on q35" % tree, file=sys.stderr)
        return 2
    drop = "QEMU_BIN EMULATE PCIE_DEVICES QEMU_ARGS LAN_NICS MEM ROOT PERSIST INITRD MACHINE BOOTDISK IOMMU"
    conf = [x for x in real("get", tree).splitlines() if x.split("=")[0].strip() not in drop.split()]
    checked = failed = 0
    with tempfile.TemporaryDirectory() as root:
        d = os.path.join(root, "config", "kbuildlab", "trees", ID)
        os.makedirs(d)
        qemu, given = os.path.join(root, "qemu-system-x86_64"), os.path.join(root, "given")
        with open(qemu, "w") as f:
            f.write(STAND_IN)
        os.chmod(qemu, 0o755)

        def run(what, *args, conf_of=(), hide="", has=(), not_has=(), says=(), env=None):
            nonlocal checked, failed
            checked += 1
            with open(os.path.join(d, "tree.conf"), "w") as f:
                keys = {"QEMU_BIN": qemu, "MACHINE": "q35", "MEM": "1G", **dict(conf_of)}
                f.write("\n".join([*conf, *("%s=%s" % k for k in keys.items())]) + "\n")
            if os.path.exists(given):
                os.unlink(given)
            r = subprocess.run(
                [KBL, "run", ID, "--boot", "direct", "--no-initrd", *args],
                env=dict(
                    os.environ,
                    XDG_CONFIG_HOME=os.path.join(root, "config"),
                    XDG_DATA_HOME=os.path.join(root, "data"),
                    KBL_STATE_DIR=root,
                    KBL_LAB=os.path.join(root, "lab"),
                    NO_COLOR="1",
                    HIDE=hide,
                    GIVEN=given,
                    **(env or {}),
                ),
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=120,
            )
            said = r.stdout + r.stderr
            words = open(given).read().split("\n") if os.path.exists(given) else []
            models = [w.split(",")[0] for option, w in itertools.pairwise(words) if option == "-device"]
            why = [] if words else ["qemu was not started"]
            for m in has:
                if models.count(m) != (2 if m == "nvme" and "nvme-ns" in has else 1):
                    why.append("%d x %s" % (models.count(m), m))
            why += ["%s is there" % m for m in not_has if m in models]
            why += ["does not say %r" % s for s in says if not re.search(s, said)]
            if why:
                failed += 1
                print("FAIL %s: %s\n     %s" % (what, ", ".join(why), said.strip().replace("\n", "\n     ")[-1500:]))
            else:
                print("ok   " + what)
            return words

        run("a tree that says nothing has every device", has=BUSES + EXPRESS, says=[r"emulate +nvme", "CXL memory"])
        run("EMULATE=0 has none", conf_of={"EMULATE": "0"}, not_has=BUSES + EXPRESS)
        run("--no-emulate has none", "--no-emulate", not_has=BUSES + EXPRESS)
        run("--emulate answers EMULATE=0", "--emulate", conf_of={"EMULATE": "0"}, has=BUSES + EXPRESS)
        run("a machine without PCI Express has none", conf_of={"MACHINE": "pc"}, not_has=BUSES + EXPRESS)
        run(
            "--emulate there gives what its PCI bus takes",
            "--emulate",
            conf_of={"MACHINE": "pc"},
            has=BUSES,
            not_has=(*EXPRESS, "pcie-root-port"),
            says=[r"without .*CXL \(MACHINE=pc\)"],
        )
        run(
            "what this QEMU lacks stays out, and is named",
            hide="virtio-sound-pci igb volatile-memdev sriov_vq_flexible",
            has=("virtio-gpu-pci", "edu", "virtio-mem-pci"),
            not_has=("virtio-sound-pci", "igb", "cxl-type3", "nvme-ns"),
            says=[r"without .*CXL \(not in this QEMU\), virtio-sound \(.*igb \(.*SR-IOV \("],
        )
        run("a QEMU that lists nothing still starts", hide="name", not_has=BUSES + EXPRESS)
        words = run(
            "a device of the tree's own takes the place of ours",
            conf_of={"PCIE_DEVICES": "edu,dma_mask=0xffffffff igb"},
            has=("edu", "igb"),
        )
        if "edu,dma_mask=0xffffffff,bus=kblpcie0" not in words:
            failed += 1
            print("FAIL the tree's edu is not the one there")
        words = run("virtio-crypto is where its driver finds a NUMA node", has=("pxb-cxl", "virtio-crypto-pci"))
        bridge = next(w for w in words if w.startswith("pxb-cxl"))
        if "numa_node=0" not in bridge or "virtio-crypto-pci,bus=kblcryptorp" not in " ".join(words):
            failed += 1
            print("FAIL CXL adds a NUMA node, and virtio-crypto has none")
        words = run("MEM with room keeps its own", conf_of={"MEM": "1G,slots=2,maxmem=6G"}, has=("virtio-mem-pci",))
        if sum("maxmem" in w for w in words) != 1:
            failed += 1
            print("FAIL maxmem is stated %d times" % sum("maxmem" in w for w in words))
        run(
            "memory laid out by the run has no memory devices",
            "--",
            "-m",
            "2G",
            has=("edu",),
            not_has=("virtio-mem-pci",),
        )
        words = run(
            "a host bridge of the run's own keeps its bus to itself",
            "--",
            *("-device", "pxb-cxl,bus_nr=12,bus=pcie.0,id=mine"),
            has=("edu", "pxb-cxl", "virtio-mem-pci"),
        )
        later = words[words.index("pxb-cxl,bus_nr=12,bus=pcie.0,id=mine") :] if words else []
        loose = [
            w
            for option, w in itertools.pairwise(later)
            if option == "-device" and "bus=" not in w and "nvme-subsys" not in w
        ]
        if loose:
            failed += 1
            print("FAIL QEMU is left to choose the bus of %s" % " ".join(loose))
        run("a scan boots without igb", has=("edu",), not_has=("igb",), env={"KBL_DRIVERS_BOOT": "1"})
        run("--no-net leaves igb on no network", "--no-net", has=("igb",))
    print("%d checks, %d failed" % (checked, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
