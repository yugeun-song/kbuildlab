#!/usr/bin/env python3
"""kbuildlab's command line, described once: `kbuildlab CMD --help` prints a
command from here, and the shell completions ask it what may come next.

    cli.py help CMD
    cli.py complete WORD...    the words after `kbuildlab`; the last is the word
                               being completed, empty when a new one starts
    cli.py option CMD WORD     what CMD takes instead of WORD, an option it has not
    cli.py needs CMD OPTION    the value OPTION needs
    cli.py args CMD WORD...    whether CMD takes these words (status 1: no)
    cli.py pair KEY VALUE      whether tree.conf may hold KEY=VALUE (status 1: no)

run, attach, drgn and resume print their own help (lib/run-*.sh, lib/resume.sh)
and are described here for completion only.  tests/cli.py holds every option
here against the parser that reads it, so neither can drift from the other.

Completion offers only what the command accepts at that point: a tree once, a
guest that runs, a board and a preset of the tree's architecture, no option that
contradicts one already given.  Where nothing fits it says what is expected.
Completion lines are TAG<TAB>VALUE<TAB>DESCRIPTION, or a directive: @dirs and
@files (complete paths), @prefix<TAB>TEXT (the paths come after TEXT, as in SRC=),
@nospace (the value continues, as KEY=), @message<TAB>TEXT (what is expected, or
why nothing can be offered)."""

import difflib
import json
import os
import re
import shutil
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import treeinfo  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHES = ("arm64", "riscv64", "x86_64")
ARCH_DESC = {
    "arm64": "64-bit ARM (aarch64)",
    "riscv64": "64-bit RISC-V",
    "x86_64": "64-bit x86 (amd64)",
}
TREE_NOTE = (
    "TREE is a tree's ID or a unique prefix of 4 or more of its hex digits, its NAME, "
    "or a path inside its source; omitted, the current tree."
)
ID_NOTE = "TREE is a tree's ID or a unique prefix of it; a path is not accepted here."
FW_ACTIONS = ("show", "update", "build", "check", "own", "global", "grub-efi")
FW_ACTION_DESC = {
    "show": "show which firmware each tree boots through",
    "update": "fetch firmware source and build it",
    "build": "build firmware as checked out",
    "check": "verify the firmware image matches source and settings",
    "own": "give a tree its own firmware.conf",
    "global": "switch a tree back to the global firmware",
    "grub-efi": "assemble an x86_64 EFI loader from the installed GRUB modules",
}
DT_ACTIONS = ("show", "edit", "apply", "rebase", "detach", "reset", "diff", "probe", "check")
DT_ACTION_DESC = {
    "show": "show device tree stages and where each is kept",
    "edit": "edit the tree's own device tree source in $EDITOR",
    "apply": "build and attach a .dts, .dtb or overlay",
    "rebase": "rewrite the custom device tree onto the current machine DTB",
    "detach": "boot without the custom device tree (keep its source)",
    "reset": "delete the tree's custom device tree",
    "diff": "compare two device tree stages or blobs",
    "probe": "ask QEMU and firmware for the current machine device tree",
    "check": "verify the booted kernel against its device tree",
}
DT_STAGES = ("machine", "firmware", "base", "custom", "booted")
DT_STAGE_DESC = {
    "machine": "device tree emitted by QEMU alone",
    "firmware": "device tree after firmware fixups",
    "base": "machine or firmware baseline the custom tree derives from",
    "custom": "tree's own compiled device tree",
    "booted": "device tree observed inside a running guest",
}
DRV_ACTIONS = ("show", "why", "scan", "check", "guest", "all")
DRV_ACTION_DESC = {
    "show": "show driver mode and scanned guest bindings",
    "why": "explain why one Kconfig driver symbol is built or omitted",
    "scan": "boot each machine with all drivers to record bindings",
    "check": "boot each machine and verify scanned devices still bind",
    "guest": "trim .config to drivers bound by scanned guests",
    "all": "build every driver allowed by .config without trimming",
}
CHOICE_DESC = {
    "stable": "Linux stable tree (git.kernel.org stable/linux.git)",
    "mainline": "Linux mainline tree (Linus Torvalds torvalds/linux.git)",
    "direct": "boot kernel directly with QEMU -kernel",
    "uboot": "boot kernel through U-Boot firmware",
    "uefi": "boot kernel through UEFI (EDK2/OVMF) firmware",
    "initramfs": "boot root filesystem from initramfs cpio",
    "disk": "boot root filesystem from GPT virtual disk",
    "text": "stop at the kernel's first instruction, head.S _text (the default)",
    "start_kernel": "stop at start_kernel, the first C code",
    "firmware": "stop gdb at U-Boot entry before relocation",
    "relocated": "stop gdb in U-Boot after relocation",
    "virtio": "every disk a virtio block device (the default)",
    "nvme": "one NVMe controller with a namespace per disk",
    "emmc": "an eMMC system disk and an SD card, each behind a PCI SD host",
    "guest": "build only the drivers the tree's guests bind, and the subsystems' own",
    "all": "build every driver the configuration has",
    "0": "off",
    "1": "on",
    "status": "report containers and images owned by kbuildlab",
    "clean": "remove stopped kbuildlab containers",
    "legacy": "build the legacy toolchain container image",
    "bash": "print bash completion script",
    "zsh": "print zsh completion script",
    "fish": "print fish completion script",
}
KEY_DESC = {
    "ARCH": "target architecture (arm64, riscv64, x86_64)",
    "SRC": "absolute path to kernel source checkout",
    "NAME": "a name to call the tree by instead of its ID",
    "VERSION": "git tag or branch followed by sync",
    "UPSTREAM": "upstream repository (stable or mainline)",
    "BOOT": "boot method (direct, uboot, uefi)",
    "ROOT": "root filesystem mode (initramfs or disk)",
    "STORAGE": "bus of every attached disk (virtio, nvme or emmc)",
    "DRIVERS": "driver build mode (guest or all)",
    "GCC": "GCC major version inside the container image",
    "LLVM": "build with clang and the LLVM tools instead of gcc: 1, -<suffix> or /<directory>/, as in kbuild",
    "IMAGE": "container image name override",
    "KCFLAGS": "extra C compiler flags passed to kbuild",
    "HOSTCC_FLAGS": "extra flags appended to HOSTCC",
    "EXT_MODULES": "space-separated out-of-tree module directories",
    "KERNEL_IMAGE_REL": "the kernel image QEMU boots, relative to the source",
    "MACHINE": "QEMU machine type",
    "QEMU_BIN": "the QEMU binary to run",
    "QEMU_ARGS": "extra QEMU arguments, after kbuildlab's own",
    "CPU": "QEMU CPU model",
    "CPU_PAGING": "CPU features that set the paging depth (e.g. la57=off, sv48=off)",
    "CONSOLE": "kernel console device (e.g. ttyS0, ttyAMA0)",
    "CMDLINE_EXTRA": "kernel command-line words added on every boot",
    "MEM": "guest memory size (e.g. 1G, 2G)",
    "SMP": "guest vCPU count",
    "KASLR": "enable or disable KASLR (0 or 1)",
    "IOMMU": "enable emulated IOMMU (0 or 1)",
    "EMULATE": "attach the emulated devices by default (0 or 1; unset means 1)",
    "PCIE_DEVICES": "qemu -device specs, each behind a PCIe root port of its own",
    "NIC_DEVICE": "QEMU model of the first network interface",
    "LAN_NICS": "network interfaces on a private segment, for XDP and RDMA",
    "SSH_PORT": "host port forwarded to the guest's port 22",
    "GDB": "the gdb binary attach runs",
    "GDB_BIND": "address the gdbstub listens on (default 127.0.0.1)",
    "GDB_PORT": "default TCP port for QEMU gdbstub",
    "QMP_PORT": "default TCP port for QEMU QMP monitor",
    "INITRD": "the initramfs a run boots",
    "ROOTFS_IMAGE": "ext4 image the system disk's root partition is made from",
    "SYSDISK": "the GPT system disk of ROOT=disk (default disk/system.img)",
    "BOOTPART_SIZE": "size of the system disk's boot partition",
    "BOOTDISK": "the disk the firmware boots from",
    "PERSIST": "attach the tree's writable disk by default (0 or 1)",
    "PERSIST_DISK": "path of the tree's writable disk",
    "PERSIST_SIZE": "size the writable disk is made with",
    "EFI_LOADER": "GRUB image written to the system disk on a UEFI boot",
    "OVMF_CODE": "UEFI firmware code image (default: from QEMU's descriptors)",
    "OVMF_VARS": "UEFI variable store the run copies",
    "UEFI_ENTRY": "physical address the kernel starts at after UEFI",
    "UBOOT": "read no longer; see kbuildlab firmware",
    "UBOOT_LOADADDR": "address U-Boot loads the kernel at",
    "UBOOT_RDADDR": "address U-Boot loads the initramfs at",
    "UBOOT_FDTADDR": "address U-Boot loads the attached device tree at",
    "RAM_BASE": "first address of guest RAM, in hex",
    "DT_DIR": "directory storing the tree's custom device tree source",
    "GDBTOOLS_ENTRY_PA": "physical address of _text in the tree's default boot, for gdb",
    "GDBTOOLS_BREAK_KIND": "breakpoint kind gdb uses for the first stop",
}

SWITCH = ("0", "1")
KEY_VALUES = {
    "ARCH": ARCHES,
    "UPSTREAM": ("stable", "mainline"),
    "BOOT": ("direct", "uboot", "uefi"),
    "ROOT": ("initramfs", "disk"),
    "STORAGE": ("virtio", "nvme", "emmc"),
    "DRIVERS": ("guest", "all"),
    "KASLR": SWITCH,
    "IOMMU": SWITCH,
    "EMULATE": SWITCH,
    "PERSIST": SWITCH,
}
KEY_NUMBERS = {"GDB_PORT": 65535, "QMP_PORT": 65535, "SSH_PORT": 65535}
KEY_DIRS = ("SRC", "DT_DIR", "EXT_MODULES")
KEY_FILES = (
    "BOOTDISK",
    "EFI_LOADER",
    "GDB",
    "INITRD",
    "OVMF_CODE",
    "OVMF_VARS",
    "PERSIST_DISK",
    "QEMU_BIN",
    "ROOTFS_IMAGE",
    "SYSDISK",
)


class Opt:
    """An option.  when: the actions it belongs to, "a,b" ("" is no action given);
    arch: the only architecture it works on."""

    def __init__(self, names, desc, value=None, kind=None, repeat=False, optional=False, when=None, arch=None):
        self.names = names.split("|")
        self.desc = desc
        self.value = value
        self.kind = kind
        self.repeat = repeat
        self.optional = optional
        self.when = None if when is None else when.split(",")
        self.arch = arch

    def spec(self):
        s = "|".join(self.names)
        if self.value:
            s += " [%s]" % self.value if self.optional else " " + self.value
        return s


class Cmd:
    """A command.  either: options of which it takes one, "--a|--b" for each group."""

    def __init__(
        self, name, summary, usage, args=(), opts=(), notes=(), own_help=False, aliases=(), rest=None, either=()
    ):
        self.name = name
        self.summary = summary
        self.usage = usage
        self.args = list(args)
        self.opts = list(opts)
        self.notes = list(notes)
        self.own_help = own_help
        self.aliases = list(aliases)
        self.rest = rest
        self.either = [set(g.split("|")) for g in either]

    def opt(self, word):
        return next((o for o in self.opts if word in o.names), None)

    def excluded(self, used):
        """The options those in used rule out."""
        out = set()
        for group in self.either:
            if group & used:
                out |= group - used
        for name in used:
            out.add("--" + name[5:] if name.startswith("--no-") else "--no-" + name[2:])
        return out - used


COMMANDS = [
    Cmd(
        "trees",
        "every registered tree: name, compiler, kernel, commit, .config hash, build state, guests, source",
        "[ls] [-q|--json|--narrow|--no-trunc]",
        aliases=["ls"],
        either=["-q|--json|--narrow"],
        opts=[
            Opt("-q", "IDs only, one per line"),
            Opt("--json", "everything known about each tree, as JSON"),
            Opt("--narrow", "one block per tree instead of a table row, for a terminal narrower than the table"),
            Opt("--no-trunc", "show full tree IDs, commits and configuration hashes"),
        ],
    ),
    Cmd(
        "inspect",
        "everything known about one tree",
        "[TREE] [--json|--format KEY]",
        args=["tree"],
        either=["--json|--format"],
        notes=[TREE_NOTE],
        opts=[
            Opt("--json", "everything known, as JSON"),
            Opt("--format|-f", "print one field (a JSON key or a tree.conf key) and nothing else", "KEY", "fkey"),
        ],
    ),
    Cmd(
        "add",
        "register a kernel source you already have, under a new ID",
        "DIR [--arch A] [--version V] [--upstream U] [--llvm]",
        args=["dir"],
        opts=[
            Opt("--arch", "arm64, riscv64 or x86_64 (default: read from DIR/.config)", "ARCH", "arch"),
            Opt(
                "--version",
                "the tag or branch sync follows (default: what is checked out)",
                "VERSION",
                "text:a tag or branch",
            ),
            Opt(
                "--upstream",
                "where sync fetches from: stable (default) or mainline",
                "UPSTREAM",
                "choice:stable,mainline",
            ),
            Opt("--llvm", "build with clang and the LLVM tools instead of gcc (writes LLVM=1)"),
        ],
    ),
    Cmd(
        "init",
        "register a new tree under a new ID, to clone into DIR with sync; recreate "
        "recorded trees; or record the workspace",
        "DIR --arch ARCH [--version V] [--upstream U] [--llvm] | --restore [ID...] | --workspace DIR",
        args=["initarg*"],
        either=["--restore|--arch", "--restore|--version", "--restore|--upstream", "--restore|--llvm"],
        opts=[
            Opt("--arch", "arm64, riscv64 or x86_64", "ARCH", "arch"),
            Opt("--version", "the tag or branch to clone and follow", "VERSION", "text:a tag or branch"),
            Opt(
                "--upstream",
                "where sync fetches from: stable (default) or mainline",
                "UPSTREAM",
                "choice:stable,mainline",
            ),
            Opt("--llvm", "build with clang and the LLVM tools instead of gcc (writes LLVM=1)"),
            Opt(
                "--restore",
                "recreate the recorded workspace and the recorded trees (all, or "
                "the IDs given), each under the ID it was recorded with",
            ),
            Opt(
                "--workspace",
                "record the workspace: where the rootfs and firmware are built "
                "and what the lab/ record spells as @KBL_WORKSPACE@",
                "DIR",
                "dir",
            ),
        ],
        notes=["DIR is required: the kernel source goes exactly there, and the tree is known by its ID from then on."],
    ),
    Cmd(
        "get",
        "read a tree's tree.conf, all of it or some keys",
        "TREE [KEY...]",
        args=["tree", "key*"],
        notes=[TREE_NOTE],
    ),
    Cmd(
        "set",
        "write keys into a tree's tree.conf",
        "TREE KEY=VALUE...",
        args=["tree", "kv*"],
        notes=[
            TREE_NOTE,
            "SRC is stored as an absolute path; ~ is expanded.",
            "A value a key cannot hold is refused. A key kbuildlab does not read is written with a warning; "
            "GDBTOOLS_* keys are handed to gdb.",
        ],
    ),
    Cmd(
        "unset",
        "remove keys from a tree's tree.conf",
        "TREE KEY...",
        args=["tree", "ownkey*"],
        notes=[TREE_NOTE, "SRC and ARCH cannot be removed."],
    ),
    Cmd("edit", "open a tree's tree.conf in $VISUAL or $EDITOR", "[TREE]", args=["tree"], notes=[TREE_NOTE]),
    Cmd(
        "mv",
        "move a tree's source, or only repoint SRC",
        "ID DIR [--no-move]",
        args=["treeid", "dir"],
        notes=[ID_NOTE],
        opts=[
            Opt("--no-move|--src-only", "do not move anything: point SRC at DIR, where you moved the source yourself")
        ],
    ),
    Cmd(
        "rm",
        "unregister a tree",
        "ID [--purge] [--yes]",
        args=["treeid"],
        notes=[ID_NOTE],
        opts=[
            Opt("--purge", "also delete its source, its data and its indexes, kmx's too (asks first)"),
            Opt("--yes|-y", "do not ask"),
        ],
    ),
    Cmd(
        "prune",
        "drop trees whose source is gone and data no tree owns",
        "[--yes]",
        opts=[Opt("--yes|-y", "do not ask")],
    ),
    Cmd(
        "update",
        "one pass: check, sync, keep .config, incremental build, modules, a boot on each scanned machine, indexes, then a summary",
        "[TREE...|--all] [--no-tags] [--no-clangd] [--no-warm] [--fresh]",
        args=["tree*"],
        either=["--no-tags|--no-clangd", "--no-tags|--no-warm", "--no-tags|--fresh", "--no-clangd|--no-warm"],
        notes=[
            TREE_NOTE,
            "With no option it does all of it: the kernel and its modules, ctags, cscope, gtags, "
            "clangd's database and index, and kmx, on all cores while memory lasts, several "
            "trees at once where one tree would leave cores idle.",
            "A tree with DRIVERS=guest is booted, once rebuilt, on each machine its drivers were scanned on, "
            "and scanned again when a device lost its driver (BOOT in the table).",
            "Everything is incremental first. A failed incremental build discards what the failure "
            "names and tries again; only when that does not help is the whole build wiped.",
            "Trees are fetched in the background at the start; a failed fetch is retried after "
            "the others, then the tree is built as checked out. A tree built and indexed at its "
            "newest commit, with nothing changed since, is skipped (= in the table); a new "
            "clangd or kmx redoes only its index. clangd indexes are warmed last, one after "
            "another.",
        ],
        opts=[
            Opt("--all", "every registered tree"),
            Opt("--no-tags", "skip ctags, cscope, gtags and clangd"),
            Opt("--no-clangd", "skip the clangd database and index"),
            Opt("--no-warm", "write the clangd database and config, leave the index cold"),
            Opt("--fresh", "rebuild every index from scratch, reusing no cached state"),
        ],
    ),
    Cmd(
        "sync",
        "fetch, and fast-forward to the newest patch level of the tracked version",
        "[TREE]",
        args=["tree"],
        notes=[TREE_NOTE],
    ),
    Cmd(
        "config",
        "apply the nearest verified kernel preset and any explicitly supplied fragments",
        "[TREE] [--preset-version RELEASE] [--fragment PATH] [--reset-fragments]",
        args=["tree"],
        notes=[TREE_NOTE, "Fragments are applied in order and kept for future configuration runs."],
        opts=[
            Opt("--preset", "apply the automatic preset selection"),
            Opt("--preset-version", "choose a specific release preset", "RELEASE", "release"),
            Opt("--fragment", "apply a kernel configuration fragment (repeatable)", "PATH", "file", repeat=True),
            Opt("--reset-fragments", "clear saved custom options before applying any new fragments"),
        ],
    ),
    Cmd(
        "build",
        "build in the container, then the tree's EXT_MODULES",
        "[TREE] [--ext-only|--fresh] [-- MAKE ARGS]",
        args=["tree"],
        either=["--ext-only|--fresh"],
        rest="MAKE ARGS",
        notes=[
            TREE_NOTE,
            "make uses KBL_JOBS jobs, all cores by default. If the source moved since the last good "
            "build, a failed incremental build discards what the failure names and tries again, and "
            "only then is wiped and rebuilt. Outputs the build no longer makes are removed.",
        ],
        opts=[
            Opt("--ext-only", "build only the tree's EXT_MODULES, against its last build"),
            Opt("--fresh", "wipe the build first (make mrproper; .config and indexes kept)"),
        ],
    ),
    Cmd(
        "tags",
        "refresh ctags, cscope, gtags and the clangd index",
        "[TREE] [--no-clangd|--clangd-only] [--no-warm] [--fresh]",
        args=["tree"],
        either=["--no-clangd|--clangd-only", "--no-clangd|--no-warm"],
        notes=[TREE_NOTE],
        opts=[
            Opt("--no-clangd", "only ctags, cscope and gtags"),
            Opt("--clangd-only", "only the clangd database, config and index"),
            Opt("--no-warm", "leave the clangd index cold"),
            Opt("--fresh", "rebuild every index from scratch, reusing no cached state"),
        ],
    ),
    Cmd(
        "firmware",
        "the firmware a tree boots through: kbuildlab's global one, or the tree's own",
        "[show|update|build|check|own|global] [TREE...|--all] [--fresh] | grub-efi OUTPUT",
        args=["fwarg*"],
        notes=[
            TREE_NOTE,
            "A tree whose BOOT is uboot boots the global firmware for its architecture, which "
            "presets/firmware/ARCH.conf describes: where it comes from (URL), what update follows "
            "(VERSION: a tag, a branch, or a glob of tags whose newest match wins), and how it is "
            "built (DEFCONFIG, FRAGMENTS, MAKE_ARGS, IMAGE, SYMBOLS). kbuildlab clones and builds it.",
            "update fetches and builds; build builds the source as it is checked out or edited; "
            "check says whether image, source and settings still agree. kbuildlab update runs "
            "update for the firmware of the trees it updates.",
            "own registers a firmware of the tree's own, described in firmware.conf beside its "
            "tree.conf with SRC and BUILD stated: it is checked and built first, and the tree boots it "
            "only while that file stays as it was registered. global goes back.",
            "grub-efi writes a new x86_64 EFI loader for EFI_LOADER using the host's GRUB modules.",
        ],
        opts=[
            Opt("--all", "the firmware of every registered tree whose BOOT is uboot", when=",show,update,build,check"),
            Opt("--fresh", "wipe the build directory first; its .config is kept", when="build"),
        ],
    ),
    Cmd(
        "dt",
        "the device tree a tree boots on: show it, edit it, build one and attach it",
        "[show|edit|apply|rebase|detach|reset|diff|probe|check] [TREE] [FILE|STAGE...] [options]",
        args=["dtarg*"],
        either=["--source|--json"],
        notes=[
            TREE_NOTE,
            "Stages, each kept as source and blob in the tree's data directory under dt/BOOT: "
            "machine (as QEMU holds it), firmware (as U-Boot holds it when it starts the kernel), "
            "custom (the tree's own) and booted (what the kernel was handed on the last boot with "
            "custom). base is the stage custom starts from: firmware in a uboot boot, else machine.",
            "edit opens the tree's own source, made from base the first time, then builds and "
            "attaches it. apply does that for a FILE: a source replaces the tree's own, a blob is "
            "taken as it is, an overlay is applied to the tree's own or to base. detach boots without "
            "it and keeps it; reset deletes it. diff compares two stages or blobs (default: base "
            "custom).",
            "The machine takes the size of its memory and the number of its CPUs from the tree's own "
            "device tree; whatever else it states otherwise than QEMU does for that machine is "
            "refused. rebase writes the tree again onto the machine it asks for, or onto one that "
            "changed, keeping what is the tree's own: /chosen, /aliases, what it set aside, an "
            "iommu-map said again as the iommus a kernel that reads no iommu-map takes.",
            "A run refuses a tree that is not the one attached: a source edited after its build, a "
            "machine other than the one it states, a loader that rewrites it. check tells, and "
            "while a guest of the tree runs it reads that guest's kernel through QEMU's monitor and "
            "holds its tree, CPUs, System RAM and memblock against the tree and against QEMU.",
        ],
        opts=[
            Opt(
                "--boot",
                "the boot the device tree is for: direct or uboot (default: the tree's BOOT)",
                "MODE",
                "choice:direct,uboot,uefi",
            ),
            Opt("--board", "the device tree of a board run, boards/NAME.conf", "NAME", "board"),
            Opt(
                "--stage",
                "machine, firmware, base, custom or booted (default: the one in force)",
                "NAME",
                "choice:" + ",".join(DT_STAGES),
                when=",show",
            ),
            Opt("--source", "print the stage's source", when=",show"),
            Opt("--json", "the stage's files and structure as JSON", when=",show"),
            Opt("--yes|-y", "do not ask", when="reset"),
        ],
    ),
    Cmd(
        "drivers",
        "the device drivers a tree builds: those its guests bind, or every one",
        "[show|scan|check|guest|all] [TREE...|--all] [--dropped|--json] | why SYMBOL [TREE]",
        args=["drvarg*"],
        either=["--dropped|--json"],
        notes=[
            TREE_NOTE,
            "DRIVERS=guest in tree.conf, the default, builds the drivers the tree's guests bind and turns "
            "off every other hardware driver: a symbol defined under drivers/ or sound/ whose objects "
            "declare a device ID table, register no bus and bind by more than driver_override. A driver "
            "a preset, a configured fragment or a board's KCONFIG names stays, and so does every library "
            "and framework a core subsystem or many directories use, and every driver that binds by a "
            "standard's own IDs. DRIVERS=all "
            "builds every driver. ctags, cscope, gtags and clangd keep what they held before the trim: the "
            "drivers it turns off are read off a dry run (make -n) of the full answers in an objtree of "
            "their own.",
            "show tells what the tree builds and why; why SYMBOL tells it for one driver. scan builds every "
            "driver, boots each machine the tree runs on (its own with every emulated controller and, where "
            "it has one, its IOMMU, and each board its .config carries), records what bound in "
            "lab/trees/ID/drivers, then trims, builds and checks. check boots each scanned machine again and "
            "compares. guest and all set DRIVERS and apply it to .config. update checks every tree it "
            "rebuilt and scans again when a device lost its driver.",
            "To keep one more driver, apply a fragment with kbuildlab config --fragment PATH (CONFIG_IGB=m).",
        ],
        opts=[
            Opt("--all", "every registered tree", when=",show,scan,check,guest,all"),
            Opt("--dropped", "list every driver turned off", when=",show"),
            Opt("--json", "the last trim's decisions as JSON", when=",show"),
        ],
    ),
    Cmd(
        "image",
        "build the container image",
        "[legacy]",
        args=["choice:legacy"],
        notes=[
            "legacy: Ubuntu 24.04 with gcc-9 through gcc-13 (aarch64 cross "
            "only), for a tree that names it with IMAGE= in its tree.conf."
        ],
    ),
    Cmd(
        "run",
        "boot a built tree under QEMU, frozen at reset for a debugger",
        "[TREE] [options] [-- QEMU ARGS]",
        args=["tree"],
        own_help=True,
        rest="QEMU ARGS",
        either=[
            "--no-kaslr|--nokaslr|--kaslr",
            "--reset-sysdisk|--initrd",
            "--reset-sysdisk|--no-initrd",
            "--no-net|--ssh-port",
            "--no-qmp|--qmp-port",
        ],
        opts=[
            Opt("--run", "boot now instead of freezing at reset"),
            Opt(
                "--boot",
                "direct, uboot or uefi (default: the tree's BOOT, else its arch's)",
                "MODE",
                "choice:direct,uboot,uefi",
            ),
            Opt(
                "--board",
                "boot on a real SoC's machine model from boards/ instead of the tree's "
                "machine; alone, list the boards for the tree's arch",
                "NAME",
                "board",
                optional=True,
            ),
            Opt("--kaslr", "boot with KASLR active"),
            Opt("--no-kaslr|--nokaslr", "deterministic base (the default unless the tree's KASLR says otherwise)"),
            Opt("--kvm", "x86 only: KVM, faster and less deterministic", arch="x86_64"),
            Opt("--no-kvm", "TCG, deterministic early-boot hardware breakpoints (the default)"),
            Opt("--initrd", "root fs image", "PATH", "file"),
            Opt("--no-initrd", "boot without a root fs (early-boot only)"),
            Opt(
                "--root",
                "initramfs, or disk: the tree's GPT system disk (default: the tree's ROOT)",
                "KIND",
                "choice:initramfs,disk",
            ),
            Opt("--reset-sysdisk", "delete the system disk and make it again from ROOTFS_IMAGE"),
            Opt(
                "--append",
                "extra kernel command-line words, repeatable",
                "WORDS",
                "text:kernel command-line words",
                repeat=True,
            ),
            Opt("--net", "user-mode virtio NIC with an ssh forward"),
            Opt("--no-net", "no NIC"),
            Opt("--ssh-port", "host port forwarded to the guest's :22", "N", "number:a host port"),
            Opt("--persist", "attach the tree's writable disk"),
            Opt("--no-persist", "boot without it"),
            Opt("--emulate", "attach the devices that the soft presets' subsystems work on (the default)"),
            Opt("--no-emulate", "without them"),
            Opt(
                "--pcie-device",
                "a qemu -device spec behind a PCIe root port of its own, repeatable",
                "SPEC",
                "text:a qemu -device spec, e.g. edu",
                repeat=True,
            ),
            Opt("--iommu", "DMA through the machine's IOMMU (the default with the tree's IOMMU=1)"),
            Opt("--no-iommu", "without one (the default only for a tree whose IOMMU is not 1)"),
            Opt("--modules", "append the staged modules to the initramfs (the boot partition with ROOT=disk)"),
            Opt("--no-modules", "without them"),
            Opt("--port|-g", "gdb port (default: the tree's GDB_PORT)", "N", "number:a gdb port"),
            Opt("--qmp-port", "QMP port (default: the tree's QMP_PORT)", "N", "number:a QMP port"),
            Opt("--qmp", "a QMP monitor and the vmcoreinfo device (the default)"),
            Opt("--no-qmp", "no QMP monitor and no vmcoreinfo device"),
            Opt(
                "--mem|-m",
                "guest memory, as qemu's -m takes it; with the tree's own device tree attached, the "
                "machine takes its memory from that tree, and another size here is refused",
                "SIZE",
                "text:a size, e.g. 2G",
            ),
            Opt(
                "--smp",
                "guest CPUs, as qemu's -smp takes them; with the tree's own device tree attached, the "
                "machine takes their number from that tree, and another here is refused",
                "N",
                "number:a CPU count",
            ),
            Opt("--bios", "firmware image", "PATH", "file"),
            Opt("--dtb", "boot on this device tree blob instead of the one kbuildlab dt attached", "PATH", "file"),
            Opt("--no-dtb", "boot without the tree's own device tree"),
        ],
    ),
    Cmd(
        "attach",
        "attach gdb (LLDB for a clang-built tree) to a running guest, stopped at head.S _text by default",
        "[TREE] [options] [-- GDB ARGS]",
        args=["live"],
        own_help=True,
        rest="GDB ARGS",
        either=["--no-bootbreak|--raw|--bootbreak", "--no-bootbreak|--raw|--stop"],
        opts=[
            Opt("--no-bootbreak|--raw", "attach without running to _text (an already-booted guest)"),
            Opt("--bootbreak", "run to _text first (the default)"),
            Opt("--full-symbols", "read a riscv64 vmlinux with its assembler labels (over 3 GB of memory)"),
            Opt(
                "--stop",
                "where the attach stops: text, firmware, relocated or start_kernel",
                "WHERE",
                "choice:text,firmware,relocated,start_kernel",
            ),
            Opt("--port|-p", "pick the guest by its gdb port", "N", "port"),
            Opt("--list|-l", "list live guests and exit"),
            Opt("--first", "with several matches, take the lowest port instead of asking"),
            Opt("--json", "print the session as JSON instead of starting gdb"),
        ],
    ),
    Cmd(
        "drgn",
        "attach drgn to a running guest over QMP",
        "[TREE] [options] [-- DRGN ARGS]",
        args=["live"],
        own_help=True,
        rest="DRGN ARGS",
        opts=[
            Opt("--port|-p", "pick the guest by its gdb port", "N", "port"),
            Opt("--qmp-port", "pick it by its QMP port", "N", "qmpport"),
            Opt("--tcp", "connect over the QMP TCP port rather than the unix socket"),
            Opt(
                "--wait",
                "wait until the guest's kernel is up (default 300s)",
                "SECONDS",
                "number:seconds",
                optional=True,
            ),
            Opt("--no-symbols", "do not pass the tree's vmlinux to drgn"),
            Opt("--list|-l", "list live guests and exit"),
            Opt("--first", "with several matches, take the lowest port instead of asking"),
        ],
    ),
    Cmd(
        "bootinfo",
        "save the running kernel's hardware description",
        "[TREE] [--port N]",
        args=["live"],
        opts=[Opt("--port|-p", "pick the guest by its gdb port", "N", "port")],
        notes=["Use a booted kbuildlab guest with QMP. Prints the new snapshot directory."],
    ),
    Cmd(
        "resume",
        "resume a guest a dead debugger left paused",
        "[TREE] [options]",
        args=["live"],
        own_help=True,
        opts=[
            Opt("--port|-p", "pick the guest by its gdb port", "N", "port"),
            Opt("--list|-l", "list live guests and exit"),
            Opt("--first", "with several matches, take the lowest port instead of asking"),
            Opt("--force", "resume even while a debugger is attached"),
        ],
    ),
    Cmd("doctor", "what is installed, and what is missing", ""),
    Cmd(
        "containers",
        "what the container runtime holds for kbuildlab, or remove it",
        "[status | clean [--images] [--dangling]]",
        args=["choice:status,clean"],
        opts=[
            Opt(
                "--images",
                "also remove the images kbuildlab built (kbuildlab:*, kbuildlab-*:*); "
                "an image a tree names but kbuildlab did not build is kept",
                when="clean",
            ),
            Opt("--dangling", "also remove every untagged image on this host, not only kbuildlab's", when="clean"),
        ],
        notes=[
            "status only reports.  clean removes the stopped containers made from "
            "kbuildlab's images and leaves running ones alone."
        ],
    ),
    Cmd(
        "completion",
        "print shell completion script for bash, zsh or fish",
        "SHELL",
        args=["choice:bash,zsh,fish"],
        notes=[
            "Source or redirect the output into your shell's completion directory, "
            "or run install.sh to install bash, zsh and fish completions automatically."
        ],
    ),
    Cmd("help", "this list, or one command's options", "[COMMAND]", args=["cmd"]),
]
BY_NAME = {n: c for c in COMMANDS for n in [c.name] + c.aliases}


def _use_color(stream=None):
    stream = sys.stdout if stream is None else stream
    return stream.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM", "dumb") != "dumb"


def _term_width():
    cols = shutil.get_terminal_size((80, 24)).columns
    return max(60, min(cols, 100))


def _suggest(word):
    return difflib.get_close_matches(word, sorted(BY_NAME.keys()), n=3, cutoff=0.5)


def _wrap(text, width, indent):
    words, lines, line = text.split(), [], ""
    for w in words:
        if line and len(line) + 1 + len(w) > width - indent:
            lines.append(line)
            line = w
        else:
            line = (line + " " + w) if line else w
    if line:
        lines.append(line)
    return lines or [""]


def _only(o):
    actions = [w for w in o.when or () if w]
    return "%s only: " % " and ".join(actions) if 0 < len(actions) < 3 else ""


def _key_rows():
    for k in sorted(KEY_DESC):
        if k != "UBOOT":
            yield k, KEY_DESC[k]


def render_help(cmd, color=None):
    use_color = _use_color() if color is None else color
    b = "\x1b[1m" if use_color else ""
    y = "\x1b[1;33m" if use_color else ""
    c = "\x1b[36m" if use_color else ""
    d = "\x1b[2m" if use_color else ""
    r = "\x1b[0m" if use_color else ""
    w = _term_width() if use_color else 80

    usage_tail = (" " + d + cmd.usage + r) if cmd.usage else ""
    out = ["%sUsage:%s %skbuildlab %s%s%s" % (y, r, b, cmd.name, r, usage_tail)]
    out.extend("  " + line for line in _wrap(cmd.summary, w, 2))
    if cmd.aliases:
        out.append("  %s(also: %s)%s" % (d, ", ".join("kbuildlab " + a for a in cmd.aliases), r))
    rows = [(o.spec(), _only(o) + o.desc) for o in cmd.opts]
    if cmd.rest:
        rows.append(("-- " + cmd.rest, "passed straight to " + cmd.rest.split()[0].lower()))
    if rows:
        out.append("")
        out.append("%sOptions:%s" % (y, r))
        col = min(max(len(spec) for spec, _ in rows) + 2, 26)
        for spec, desc in rows:
            body = _wrap(desc, w, 2 + col)
            if len(spec) + 2 > col:
                out.append("  %s%s%s" % (c, spec, r))
                out.extend("  " + " " * col + line for line in body)
            else:
                out.append("  %s%s%s%s%s" % (c, spec, r, " " * (col - len(spec)), body[0]))
                out.extend("  " + " " * col + line for line in body[1:])
    if cmd.name == "set":
        out.append("")
        out.append("%sKeys:%s" % (y, r))
        for k, desc in _key_rows():
            body = _wrap(desc, w, 24)
            out.append("  %s%s%s%s%s" % (c, k, r, " " * (22 - len(k)), body[0]))
            out.extend(" " * 24 + line for line in body[1:])
    if cmd.notes:
        out.append("")
        out.append("%sNotes:%s" % (y, r))
        for n in cmd.notes:
            out.extend("  " + line for line in _wrap(n, w, 2))
    return "\n".join(out)


def cmd_help(args):
    if not args:
        print("usage: cli.py help COMMAND", file=sys.stderr)
        return 2
    c = BY_NAME.get(args[0])
    if c is None:
        print("kbuildlab: no command '%s'" % args[0], file=sys.stderr)
        hints = _suggest(args[0])
        if hints:
            print("  Did you mean: %s?" % ", ".join(hints), file=sys.stderr)
        print("  Run 'kbuildlab help' to see all commands.", file=sys.stderr)
        return 1
    print(render_help(c))
    return 0


def cmd_suggest(args):
    if not args:
        return 1
    hints = _suggest(args[0])
    if not hints:
        return 1
    print(", ".join(hints))
    return 0


# ----------------------------------------------------------------------------- refusals


def _close(word, among, n=3):
    """Those of among that word is most likely a slip of: the nearest, and any
    other about as near."""
    near = difflib.get_close_matches(word, sorted(among), n=n, cutoff=0.6)
    ratio = [difflib.SequenceMatcher(None, x, word).ratio() for x in near]
    return [x for x, r in zip(near, ratio) if r >= ratio[0] - 0.05]


def cmd_option(args):
    """What a command takes, for the message that refuses an option it has not."""
    c = BY_NAME.get(args[0]) if len(args) == 2 else None
    if c is None:
        return 1
    names = [n for o in c.opts for n in o.names]
    close = _close(args[1].split("=", 1)[0], names)
    if "=" in args[1] and args[1].split("=", 1)[0] in names:
        print("       write its value as the next word: %s" % args[1].replace("=", " ", 1))
    elif close:
        print("       did you mean %s?" % " or ".join(close))
    if names:
        body = "it takes " + " ".join(o.names[0] for o in c.opts)
        print("\n".join("       " + line for line in _wrap(body, _term_width(), 7)))
        print("       kbuildlab %s --help says what each does" % c.name)
    return 0


def _choices(kind):
    if (kind or "").startswith("choice:"):
        return kind.split(":", 1)[1].split(",")
    if kind == "arch":
        return ARCHES
    return ()


def cmd_needs(args):
    c = BY_NAME.get(args[0]) if len(args) == 2 else None
    o = c.opt(args[1]) if c else None
    if o is None or not o.value:
        return 1
    said = _choices(o.kind)
    print("a value, %s: %s" % (o.value, "one of " + ", ".join(said) if said else o.desc))
    return 0


def _args_error(cmd, words):
    """Why cmd cannot be called with words, or None.  What only the command can
    tell (whether a tree exists, which options go together) it says itself."""
    pos, i = [], 0
    while i < len(words):
        w = words[i]
        o = cmd.opt(w)
        if w == "--" and cmd.rest:
            break
        if o is not None and o.value:
            value = words[i + 1] if i + 1 < len(words) else ""
            if not value or re.match(r"--[a-z]", value):
                return "NEED", w, value
            said = _choices(o.kind)
            if said and value not in said and not (o.kind == "arch" and value == "aarch64"):
                close = _close(value, said, 1)
                hint = "; did you mean %s?" % close[0] if close else ""
                return "SAY", "%s is one of %s, not '%s'%s" % (w, ", ".join(said), value, hint), ""
            i += 1
        elif o is None and w.startswith("-") and w != "-":
            return "UNKNOWN", w, ""
        elif o is None:
            pos.append(w)
        i += 1
    if cmd.name == "trees" and pos[:1] in (["ls"], ["list"]):
        pos = pos[1:]
    if len(pos) > len(cmd.args) and not (cmd.args and cmd.args[-1].endswith("*")):
        takes = "takes no arguments" if not cmd.args else "takes " + (cmd.usage.split(" [-")[0].split(" [option")[0])
        return "SAY", "%s, so '%s' is one too many" % (takes, pos[len(cmd.args)]), ""
    return None


def cmd_args(args):
    """For the dispatcher: refuse a wrong call before it waits for the lock."""
    c = BY_NAME.get(args[0]) if args else None
    why = _args_error(c, args[1:]) if c and not c.own_help else None
    if why is None:
        return 0
    print("\n".join(why))
    return 1


def _pair_error(key, value):
    """Why tree.conf cannot hold key=value, or None."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        return "'%s' is not a key name" % key
    if "\n" in value or '"' in value:
        return "%s: a value holds neither a line break nor a double quote" % key
    if not value and (key in KEY_VALUES or key in KEY_NUMBERS):
        return "%s needs a value; kbuildlab unset takes the key out" % key
    if key in KEY_VALUES and value not in KEY_VALUES[key]:
        close = _close(value, KEY_VALUES[key], 1)
        return "%s is one of %s, not '%s'%s" % (
            key,
            ", ".join(KEY_VALUES[key]),
            value,
            "; did you mean %s?" % close[0] if close else "",
        )
    if key in KEY_NUMBERS and not (re.fullmatch(r"[1-9][0-9]*", value) and int(value) <= KEY_NUMBERS[key]):
        return "%s is a number from 1 to %d, not '%s'" % (key, KEY_NUMBERS[key], value)
    return None


def cmd_pair(args):
    if len(args) != 2:
        return 2
    key, value = args
    why = _pair_error(key, value)
    if why:
        print(why)
        return 1
    if key not in KEY_DESC and not key.startswith("GDBTOOLS_") and key not in _code_keys():
        close = _close(key.upper(), KEY_DESC, 1)
        print("nothing in kbuildlab reads %s%s" % (key, "; did you mean %s?" % close[0] if close else ""))
    return 0


# ----------------------------------------------------------------------------- completion

ACTIONS = {
    "drivers": DRV_ACTIONS,
    "dt": DT_ACTIONS,
    "firmware": FW_ACTIONS,
    "containers": ("status", "clean"),
}
LINES = []


def _emit(tag, value, desc=""):
    LINES.append("%s\t%s\t%s" % (tag, value, " ".join(str(desc).split())))


def _direct(name, text=""):
    line = name + ("\t" + " ".join(text.split(" ")) if text else "")
    if line not in LINES:
        LINES.append(line)


def _message(text):
    _direct("@message", text)


def _tree_dir(word):
    """The registered tree a TREE word names, or None (paths are not resolved:
    completing a path argument never needs the tree it lies in)."""
    tid = treeinfo.resolve(word)
    return os.path.join(treeinfo.TREES, tid) if tid else None


def _here():
    """The tree a command without TREE takes: the one whose source holds the
    working directory or lies in it, else the only one registered."""
    every = treeinfo.ids()
    try:
        cwd = os.path.realpath(os.getcwd())
    except OSError:
        cwd = ""
    above, below = [], []
    for t in every:
        src = treeinfo.norm_src(treeinfo.conf_get(os.path.join(treeinfo.TREES, t), "SRC") or "")
        src = os.path.realpath(src) if src else ""
        if not src or not cwd:
            continue
        if (cwd + "/").startswith(src + "/"):
            above.append((len(src), t))
        elif (src + "/").startswith(cwd + "/"):
            below.append(t)
    tid = max(above)[1] if above else below[0] if len(below) == 1 else every[0] if len(every) == 1 else None
    return os.path.join(treeinfo.TREES, tid) if tid else None


def _tree_given(pos):
    return next((d for d in map(_tree_dir, pos) if d), None) or _here()


def _arch(pos):
    tdir = _tree_given(pos)
    return treeinfo.conf_get(tdir, "ARCH") if tdir else None


def _conf_keys(tdir):
    return treeinfo.conf_keys(tdir) if tdir and os.path.isdir(tdir) else []


def _code_keys():
    """Every tree.conf key kbuildlab reads, from the code that reads it."""
    keys, pat = set(), re.compile(r'(?:kbl_tree_get\s+"[^"]*"\s+|conf_get\([^,()]+,\s*")([A-Z][A-Z0-9_]+)')
    for d in ("lib", "lib/index", "bin"):
        base = os.path.join(REPO, d)
        for f in sorted(os.listdir(base)) if os.path.isdir(base) else ():
            p = os.path.join(base, f)
            if os.path.isfile(p):
                try:
                    with open(p, encoding="utf-8", errors="replace") as fh:
                        keys.update(pat.findall(fh.read()))
                except OSError:
                    pass
    for t in treeinfo.ids():
        keys.update(k for k in _conf_keys(os.path.join(treeinfo.TREES, t)) if k.startswith("GDBTOOLS_"))
    return keys


def _live():
    rows = []
    for tdir, gs in treeinfo.guests().items():
        for g in gs:
            rows.append((os.path.basename(tdir) or "?", g))
    return rows


def _boards(arch):
    d = os.path.join(REPO, "boards")
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else ():
        p = os.path.join(d, f)
        if f.endswith(".conf") and arch in (None, treeinfo.conf_file_get(p, "ARCH")):
            yield f[:-5], treeinfo.conf_file_get(p, "ARCH") or "?", treeinfo.conf_file_get(p, "MACHINE") or ""


def _releases(pos):
    """The release presets of the tree's architecture, the automatic pick marked."""
    import preset

    tdir = _tree_given(pos)
    arch = treeinfo.conf_get(tdir, "ARCH") if tdir else None
    with open(os.path.join(REPO, "presets", "releases.json"), encoding="utf-8") as f:
        catalog = json.load(f)
    auto = kernel = None
    if tdir:
        src = treeinfo.norm_src(treeinfo.conf_get(tdir, "SRC") or "")
        kernel = treeinfo.makefile_version(src) if src else None
        number = re.match(r"\d+\.\d+(?:\.\d+)?", kernel or "")
        if number:
            whole = number.group(0) if number.group(0).count(".") == 2 else number.group(0) + ".0"
            auto = preset.choose(catalog, whole, arch, None)[0]
    for version, profile in catalog.items():
        archs = [a for a in ARCHES if a in profile]
        if arch and arch not in archs:
            continue
        note = "what kbuildlab picks for Linux %s" % kernel if version == auto else "for " + ", ".join(archs)
        _emit("value", version, note)


def _symbols(cur):
    """Kconfig symbols the last trim of a tree here judged."""
    prefix = "CONFIG_" if cur.startswith("CONFIG_") else ""
    want = cur[len(prefix) :]
    here = _here()
    dirs = [here] if here else [os.path.join(treeinfo.TREES, t) for t in treeinfo.ids()]
    said = {}
    for tdir in dirs:
        path = os.path.join(treeinfo.DATA, "trees", os.path.basename(tdir), "drivers", "trim.json")
        try:
            with open(path, encoding="utf-8") as f:
                trim = json.load(f)
        except (OSError, ValueError):
            continue
        name = treeinfo.conf_get(tdir, "NAME") or treeinfo.label(os.path.basename(tdir))
        for key, note in (
            ("needed", "bound"),
            ("named", "named"),
            ("subsystem", "kept, a subsystem's own"),
            ("held", "held on"),
            ("restored", "given back"),
            ("kept_libraries", "kept"),
            ("dropped", "off"),
            ("libraries", "off, a library"),
        ):
            for sym in trim.get(key, ()):
                if sym.startswith(want) and name not in said.setdefault(sym, {}):
                    said[sym][name] = note
    for sym, notes in sorted(said.items()):
        by_note = {}
        for name, note in notes.items():
            by_note.setdefault(note, []).append(name)
        _emit("value", prefix + sym, "; ".join("%s: %s" % (n, ", ".join(t)) for n, t in by_note.items()))


def _pair_values(cur, tdir):
    """What may follow KEY= in a tree.conf."""
    key, _, typed = cur.partition("=")
    now = treeinfo.conf_get(tdir, key) if tdir else None
    if key in KEY_VALUES:
        for v in KEY_VALUES[key]:
            _emit("value", "%s=%s" % (key, v), "; ".join(x for x in ("now" if v == now else "", _desc(key, v)) if x))
    elif key == "MACHINE" or key not in KEY_DESC or key in KEY_NUMBERS or key not in KEY_DIRS + KEY_FILES:
        if now is not None and now != "":
            _emit("value", "%s=%s" % (key, now), "now")
        _message(KEY_DESC.get(key, "a value for %s" % key))
    else:
        _direct("@prefix", key + "=")
        _direct("@dirs" if key in KEY_DIRS else "@files")


def _desc(key, value):
    if key in ("KASLR", "IOMMU", "EMULATE", "PERSIST"):
        return "on" if value == "1" else "off"
    return ARCH_DESC.get(value) or CHOICE_DESC.get(value, "")


def _trees(kind, pos, cur):
    guests = treeinfo.guests()
    live = {os.path.realpath(t): len(g) for t, g in guests.items()}
    every = treeinfo.ids()
    given = {os.path.basename(d) for d in map(_tree_dir, pos) if d}
    infos = [treeinfo.info(t, live, every=every, describe=False) for t in every]
    names = Counter(b["name"] for b in infos)
    offered = 0
    for b in infos:
        g = live.get(os.path.realpath(b["config"]))
        if b["id"] in given or (kind == "live" and not g):
            continue
        offered += 1
        desc = "  ".join(
            x
            for x in (
                b["arch"] or "?",
                b["release"] or b["version"] or b["ref"],
                treeinfo.display_cc(b),
                "commit " + b["commit"][:12] if b["commit"] else None,
                "built " + b["build_commit"][:12] if b["build_commit"] and b["build_commit"] != b["commit"] else None,
                "config " + b["config_hash"][:12] if b["config_hash"] else None,
                "%d guest%s" % (g, "s" if g > 1 else "") if g else None,
            )
            if x
        )
        named = b["name"] if treeinfo.valid_name(b["name"]) else None
        label = b["label"]
        id_match = bool(cur) and b["id"].startswith(cur.lower())
        if kind != "treeid" and named and names[named] == 1 and not id_match:
            _emit("tree", named, "%s  %s" % (label, desc))
        else:
            if id_match:
                label = b["id"] if len(cur) > len(label) else label
                label = cur + label[len(cur) :]
            _emit("tree", label, ("%s  " % named if named else "") + desc)
    if kind == "live" and not offered:
        _message("no live guest (kbuildlab run starts one)")
    elif not every:
        _message("no tree is registered (kbuildlab init and kbuildlab add register one)")
    if kind == "tree" and (cur.startswith(("/", ".", "~")) or not every):
        _direct("@dirs")


def _values(kind, pos, cur):
    """Candidates for one argument of the given kind."""
    if kind.startswith("choice:"):
        for v in kind.split(":", 1)[1].split(","):
            _emit("value", v, CHOICE_DESC.get(v, ""))
    elif kind in ("tree", "treeid", "live"):
        _trees(kind, pos, cur)
    elif kind == "dir":
        _direct("@dirs")
    elif kind == "file":
        _direct("@files")
    elif kind == "arch":
        for a in ARCHES:
            _emit("value", a, ARCH_DESC.get(a, ""))
    elif kind == "release":
        _releases(pos)
    elif kind == "board":
        arch = _arch(pos)
        for name, its, machine in _boards(arch):
            _emit("value", name, "%s %s" % (its, machine))
        if not any(True for _ in _boards(arch)):
            _message("no board in boards/ is %s" % arch)
    elif kind == "labid":
        lab = os.path.join(REPO, "lab", "trees")
        have = set(treeinfo.ids()) | set(pos)
        rec = (
            sorted(
                d
                for d in os.listdir(lab)
                if d not in have
                and re.fullmatch(r"[0-9a-f]{16}", d)
                and os.path.isfile(os.path.join(lab, d, "tree.conf"))
            )
            if os.path.isdir(lab)
            else []
        )
        for d in rec:
            b = treeinfo.conf_get(os.path.join(lab, d), "ARCH") or "?"
            _emit(
                "value",
                d,
                "recorded in lab/trees: %s %s" % (b, treeinfo.conf_get(os.path.join(lab, d), "VERSION") or ""),
            )
        if not rec:
            _message("every tree recorded in lab/trees is registered")
    elif kind in ("key", "ownkey", "kv"):
        tdir = _tree_dir(pos[0]) if pos else None
        if kind == "kv" and "=" in cur:
            _pair_values(cur, tdir)
            return
        have = _conf_keys(tdir)
        given = {w.partition("=")[0] for w in pos[1:]} | ({"SRC", "ARCH"} if kind == "ownkey" else set())
        keys = sorted(set(have) | (_code_keys() if kind == "kv" else set()))
        for k in keys:
            if k in given or (k == "UBOOT" and k not in have):
                continue
            desc = KEY_DESC.get(k, "")
            if k in have:
                desc = "now %s%s" % (treeinfo.conf_get(tdir, k) or "empty", "; " + desc if desc else "")
            _emit("key", k + ("=" if kind == "kv" else ""), desc)
        if kind == "kv":
            _direct("@nospace")
    elif kind == "fkey":
        tdir = _tree_given(pos)
        tid = os.path.basename(tdir) if tdir else (treeinfo.ids() or [None])[0]
        keys = set(treeinfo.info(tid, {}).keys()) - {"problems", "guests"} if tid else set()
        for k in sorted(keys | set(_conf_keys(tdir))):
            _emit("key", k, KEY_DESC.get(k, ""))
    elif kind in ("port", "qmpport"):
        rows = _live()
        for tree, g in rows:
            port = g.get("port") if kind == "port" else g.get("qmp")
            if port:
                _emit("value", port, "%s, %s%s" % (tree, g.get("boot") or "?", ", frozen" if g.get("frozen") else ""))
        if not rows:
            _message("no live guest (kbuildlab run starts one)")
    elif kind == "drvarg":
        if pos[:1] == ["why"] and len(pos) == 1:
            if len(cur) > 1:
                _symbols(cur)
            if not LINES:
                _message("a Kconfig symbol, such as IGB or CONFIG_IGB; two letters list those the last trim judged")
            return
        if not pos:
            for a in DRV_ACTIONS:
                _emit("value", a, DRV_ACTION_DESC.get(a, ""))
        if pos[:1] != ["why"] or len(pos) == 2:
            _values("tree", pos, cur)
    elif kind in ("fwarg", "dtarg"):
        actions = FW_ACTIONS if kind == "fwarg" else DT_ACTIONS
        descs = FW_ACTION_DESC if kind == "fwarg" else DT_ACTION_DESC
        act = pos[0] if pos and pos[0] in actions else None
        if act == "grub-efi":
            _direct("@files")
            return
        if not pos:
            for a in actions:
                _emit("value", a, descs.get(a, ""))
        if kind == "dtarg" and act == "diff":
            for st in DT_STAGES:
                if st not in pos:
                    _emit("value", st, DT_STAGE_DESC.get(st, ""))
        if kind == "dtarg" and act in ("apply", "rebase") and len(pos) >= 2:
            _direct("@files")
            return
        if kind == "fwarg" or not any(map(_tree_dir, pos)):
            _values("tree", pos, cur)
        if kind == "dtarg" and act in ("apply", "rebase", "diff"):
            _direct("@files")
    elif kind == "cmd":
        for c in COMMANDS:
            _emit("command", c.name, c.summary)
    elif ":" in kind:
        _message(kind.split(":", 1)[1])


def _slot(cmd, n):
    """The kind of the n-th positional argument, or None past the last."""
    if n < len(cmd.args):
        return cmd.args[n].rstrip("*")
    if cmd.args and cmd.args[-1].endswith("*"):
        return cmd.args[-1].rstrip("*")
    return None


def _read(cmd, rest):
    """The positional words of rest, the options in it, and the option whose
    value comes next."""
    pos, used, i = [], set(), 0
    while i < len(rest):
        w = rest[i]
        o = cmd.opt(w)
        if o is not None:
            used.update(o.names)
            if o.value:
                if i + 1 == len(rest):
                    return pos, used, o
                if not o.optional or rest[i + 1].isdigit() or (o.kind == "board" and not rest[i + 1].startswith("-")):
                    i += 1
        elif not w.startswith("-"):
            pos.append(w)
        i += 1
    return pos, used, None


def _complete(words):
    cur, prior = words[-1], words[:-1]
    if not prior:
        for c in COMMANDS:
            _emit("command", c.name, c.summary)
            for a in c.aliases:
                _emit("command", a, "same as %s" % c.name)
        return
    cmd = BY_NAME.get(prior[0])
    if cmd is None:
        hints = _suggest(prior[0])
        _message("no command '%s'%s" % (prior[0], "; did you mean %s?" % " or ".join(hints) if hints else ""))
        return
    rest = prior[1:]
    if "--" in rest:
        _direct("@files")
        return
    pos, used, pending = _read(cmd, rest)
    if pending is not None:
        _values(pending.kind or "text:" + pending.desc, pos, cur)
        if pending.optional:
            _list_opts(cmd, used, pos)
        return
    slot = _slot(cmd, len(pos))
    if slot == "initarg":
        slot = "labid" if "--restore" in used else (None if pos or "--workspace" in used else "dir")
    if not cur.startswith("-") and slot:
        if pos and cmd.args[0] == "tree" and len(cmd.args) > 1 and not _tree_dir(pos[0]) and not os.path.exists(pos[0]):
            _message("'%s' is neither the ID or NAME of a registered tree nor a path" % pos[0])
        elif "--all" not in used:
            _values(slot, pos, cur)
        elif not pos and cmd.name in ACTIONS:
            for a in ACTIONS[cmd.name]:
                _emit("value", a, {**DRV_ACTION_DESC, **FW_ACTION_DESC}.get(a, ""))
    _list_opts(cmd, used, pos)
    if cmd.rest:
        _emit("option", "--", "the rest is passed straight to " + cmd.rest.split()[0].lower())


def _list_opts(cmd, used, pos):
    actions = ACTIONS.get(cmd.name, ())
    act = next((w for w in pos if w in actions), "")
    out = cmd.excluded(used)
    arch = _arch(pos) if any(o.arch for o in cmd.opts) else None
    tree = any(map(_tree_dir, pos))
    for o in cmd.opts:
        if o.when is not None and act not in o.when:
            continue
        if used.intersection(o.names) and not o.repeat:
            continue
        if out.intersection(o.names) or (o.arch and arch and o.arch != arch) or ("--all" in o.names and tree):
            continue
        for n in o.names:
            _emit("option", n, o.desc)


def cmd_complete(words):
    words = words or [""]
    try:
        _complete(words)
        values = [x.split("\t")[1] for x in LINES if not x.startswith("@")]
        paths = any(x.startswith(("@dirs", "@files")) for x in LINES)
        said = any(x.startswith("@message") for x in LINES)
        cur = words[-1]
        if not values and not paths and not said:
            _message("kbuildlab %s takes nothing more" % " ".join(w for w in words[:1] if w))
        elif cur and not paths and not said and not any(v.startswith(cur) for v in values):
            close = _close(cur, values)
            _message(
                "nothing here starts with '%s'%s" % (cur, "; did you mean %s?" % " or ".join(close) if close else "")
            )
    except Exception as e:  # noqa: BLE001 - a completion never shows a traceback mid-line
        LINES.clear()
        _message("completion failed: %s: %s" % (type(e).__name__, e))
    print("\n".join(LINES))
    return 0


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    if argv[0] == "help":
        return cmd_help(argv[1:])
    if argv[0] == "suggest":
        return cmd_suggest(argv[1:])
    actions = {"complete": cmd_complete, "option": cmd_option, "needs": cmd_needs, "pair": cmd_pair, "args": cmd_args}
    if argv[0] in actions:
        return actions[argv[0]](argv[1:])
    print("cli.py: unknown action '%s'" % argv[0], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
