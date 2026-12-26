#!/usr/bin/env python3
"""kbuildlab's command line, described once: `kbuildlab CMD --help` prints a
command from here, and the shell completions ask it what may come next.

    cli.py help CMD
    cli.py complete WORD...    the words after `kbuildlab`; the last is the word
                               being completed, empty when a new one starts

run, attach, drgn and resume print their own help (lib/run-*.sh, lib/resume.sh)
and are described here for completion only.  tests/cli.py holds every option
here against the parser that reads it, so neither can drift from the other.

Completion lines are TAG<TAB>VALUE<TAB>DESCRIPTION, or a directive: @dirs and
@files (complete paths), @nospace (the value continues, as KEY=), @message<TAB>TEXT
(what is expected where nothing can be listed)."""

import difflib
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
    "firmware": "stop gdb at U-Boot entry before relocation",
    "relocated": "stop gdb in U-Boot after relocation",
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
    "VERSION": "git tag or branch followed by sync",
    "UPSTREAM": "upstream repository (stable or mainline)",
    "BOOT": "boot method (direct, uboot, uefi)",
    "ROOT": "root filesystem mode (initramfs or disk)",
    "STORAGE": "root disk bus preset (virtio, nvme, scsi, ahci)",
    "DRIVERS": "driver build mode (guest or all)",
    "GCC": "GCC major version inside the container image",
    "LLVM": "build with clang and the LLVM tools instead of gcc: 1, -<suffix> or /<directory>/, as in kbuild",
    "IMAGE": "container image name override",
    "KCFLAGS": "extra C compiler flags passed to kbuild",
    "HOSTCC_FLAGS": "extra flags appended to HOSTCC",
    "EXT_MODULES": "space-separated out-of-tree module directories",
    "MACHINE": "QEMU machine type",
    "BOARD": "SoC board model from boards/",
    "CONSOLE": "kernel console device (e.g. ttyS0, ttyAMA0)",
    "MEM": "guest memory size (e.g. 1G, 2G)",
    "SMP": "guest vCPU count",
    "KASLR": "enable or disable KASLR (0 or 1)",
    "KVM": "use KVM on x86_64 (0 or 1)",
    "IOMMU": "enable emulated IOMMU (0 or 1)",
    "GDB_PORT": "default TCP port for QEMU gdbstub",
    "QMP_PORT": "default TCP port for QEMU QMP monitor",
    "DT_DIR": "directory storing the tree's custom device tree source",
    "ROOTFS_IMAGE": "path to guest rootfs image",
    "PERSIST_IMAGE": "path to writable persistent guest disk",
}


class Opt:
    def __init__(self, names, desc, value=None, kind=None, repeat=False, optional=False, when=None):
        self.names = names.split("|")
        self.desc = desc
        self.value = value
        self.kind = kind
        self.repeat = repeat
        self.optional = optional
        self.when = when

    def spec(self):
        s = "|".join(self.names)
        if self.value:
            s += " [%s]" % self.value if self.optional else " " + self.value
        return s


class Cmd:
    def __init__(self, name, summary, usage, args=(), opts=(), notes=(), own_help=False, aliases=(), rest=None):
        self.name = name
        self.summary = summary
        self.usage = usage
        self.args = list(args)
        self.opts = list(opts)
        self.notes = list(notes)
        self.own_help = own_help
        self.aliases = list(aliases)
        self.rest = rest

    def opt(self, word):
        return next((o for o in self.opts if word in o.names), None)


COMMANDS = [
    Cmd(
        "trees",
        "every registered tree: name, compiler, kernel, commit, .config hash, build state, guests, source",
        "[ls] [-q|--json|--narrow|--no-trunc]",
        aliases=["ls"],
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
        notes=[TREE_NOTE, "SRC is stored as an absolute path; ~ is expanded."],
    ),
    Cmd(
        "unset",
        "remove keys from a tree's tree.conf",
        "TREE KEY...",
        args=["tree", "key*"],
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
            "clangd or kmx redoes only its index. clangd indexes are warmed last, several at "
            "once.",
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
            Opt("--preset-version", "choose a specific release preset", "RELEASE"),
            Opt("--fragment", "apply a kernel configuration fragment (repeatable)", "PATH", "file"),
            Opt("--reset-fragments", "clear saved custom options before applying any new fragments"),
        ],
    ),
    Cmd(
        "build",
        "build in the container, then the tree's EXT_MODULES",
        "[TREE] [--ext-only|--fresh] [-- MAKE ARGS]",
        args=["tree"],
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
            Opt("--all", "the firmware of every registered tree whose BOOT is uboot"),
            Opt("--fresh", "wipe the build directory first; its .config is kept", when="build"),
        ],
    ),
    Cmd(
        "dt",
        "the device tree a tree boots on: show it, edit it, build one and attach it",
        "[show|edit|apply|rebase|detach|reset|diff|probe|check] [TREE] [FILE|STAGE...] [options]",
        args=["dtarg*"],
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
                "show: machine, firmware, base, custom or booted (default: the one in force)",
                "NAME",
                "choice:" + ",".join(DT_STAGES),
            ),
            Opt("--source", "show: print the stage's source"),
            Opt("--json", "show: the stage's files and structure as JSON"),
            Opt("--yes|-y", "do not ask", when="reset"),
        ],
    ),
    Cmd(
        "drivers",
        "the device drivers a tree builds: those its guests bind, or every one",
        "[show|scan|check|guest|all] [TREE...|--all] [--dropped|--json] | why SYMBOL [TREE]",
        args=["drvarg*"],
        notes=[
            TREE_NOTE,
            "DRIVERS=guest in tree.conf, the default, builds the drivers the tree's guests bind and turns "
            "off every other hardware driver: a symbol defined under drivers/ or sound/ whose objects "
            "declare a device ID table, register no bus and bind by more than driver_override. A driver "
            "a preset, a configured fragment or a board's KCONFIG names stays, and so does every library "
            "and framework: one that only unused drivers select keeps the smallest of them. DRIVERS=all "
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
            Opt("--all", "every registered tree"),
            Opt("--dropped", "show: list every driver turned off"),
            Opt("--json", "show: the last trim's decisions as JSON"),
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
            Opt("--kvm", "x86 only: KVM, faster and less deterministic"),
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
            Opt("--emulate", "attach the emulated controllers the soft presets build drivers for"),
            Opt("--no-emulate", "without them"),
            Opt(
                "--pcie-device",
                "a qemu -device spec behind a PCIe root port of its own, repeatable",
                "SPEC",
                "text:a qemu -device spec, e.g. edu",
                repeat=True,
            ),
            Opt("--iommu", "DMA through the machine's IOMMU"),
            Opt("--no-iommu", "without one (the default unless the tree's IOMMU says otherwise)"),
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
        args=["tree"],
        own_help=True,
        rest="GDB ARGS",
        opts=[
            Opt("--no-bootbreak|--raw", "attach without running to _text (an already-booted guest)"),
            Opt("--bootbreak", "run to _text first (the default)"),
            Opt("--kernel-scripts", "autoload GDB's kernel Python scripts during RISC-V early attach"),
            Opt("--full-symbols", "read a riscv64 vmlinux with its macros and assembler labels (over 6 GB of memory)"),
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
        args=["tree"],
        own_help=True,
        rest="DRGN ARGS",
        opts=[
            Opt("--port|-p", "pick the guest by its gdb port", "N", "port"),
            Opt("--qmp-port", "pick it by its QMP port", "N", "qmpport"),
            Opt("--tcp", "connect over the QMP TCP port rather than the unix socket"),
            Opt(
                "--wait",
                "wait for the guest to publish its vmcoreinfo note (default 300s)",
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
        args=["tree"],
        opts=[Opt("--port|-p", "pick the guest by its gdb port", "N", "port")],
        notes=["Use a booted kbuildlab guest with QMP and without KASLR. Prints the new snapshot directory."],
    ),
    Cmd(
        "resume",
        "resume a guest a dead debugger left paused",
        "[TREE] [options]",
        args=["tree"],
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
    rows = [(o.spec(), (("%s only: " % o.when) if o.when else "") + o.desc) for o in cmd.opts]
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


# ----------------------------------------------------------------------------- completion


def _emit(tag, value, desc=""):
    print("%s\t%s\t%s" % (tag, value, " ".join(str(desc).split())))


def _tree_dir(word):
    """The registered tree a TREE word names, or None (paths are not resolved:
    completing a path argument never needs the tree it lies in)."""
    tid = treeinfo.resolve(word)
    return os.path.join(treeinfo.TREES, tid) if tid else None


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


def _values(kind, pos, cur):
    """Candidates for one argument of the given kind."""
    if kind.startswith("choice:"):
        for v in kind.split(":", 1)[1].split(","):
            _emit("value", v, CHOICE_DESC.get(v, ""))
    elif kind in ("tree", "treeid"):
        live = {os.path.realpath(t): len(g) for t, g in treeinfo.guests().items()}
        every = treeinfo.ids()
        infos = [treeinfo.info(t, live, every=every, describe=False) for t in every]
        names = Counter(b["name"] for b in infos)
        for b in infos:
            g = live.get(os.path.realpath(b["config"]))
            desc = "  ".join(
                x
                for x in (
                    b["arch"] or "?",
                    b["release"] or b["version"] or b["ref"],
                    treeinfo.display_cc(b),
                    "commit " + b["commit"][:12] if b["commit"] else None,
                    "built " + b["build_commit"][:12]
                    if b["build_commit"] and b["build_commit"] != b["commit"]
                    else None,
                    "config " + b["config_hash"][:12] if b["config_hash"] else None,
                    "%d guest%s" % (g, "s" if g > 1 else "") if g else None,
                )
                if x
            )
            named = b["name"] if treeinfo.valid_name(b["name"]) else None
            label = b["label"]
            id_match = bool(cur) and b["id"].startswith(cur.lower())
            if kind == "tree" and named and names[named] == 1 and not id_match:
                _emit("tree", named, "%s  %s" % (label, desc))
            else:
                if id_match:
                    label = b["id"] if len(cur) > len(label) else label
                    label = cur + label[len(cur) :]
                _emit("tree", label, ("%s  " % named if named else "") + desc)
        if kind == "tree" and (cur.startswith(("/", ".", "~")) or not every):
            print("@dirs")
    elif kind == "dir":
        print("@dirs")
    elif kind == "file":
        print("@files")
    elif kind == "arch":
        for a in ARCHES:
            _emit("value", a, ARCH_DESC.get(a, ""))
    elif kind == "board":
        d = os.path.join(REPO, "boards")
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else ():
            if f.endswith(".conf"):
                p = os.path.join(d, f)
                _emit(
                    "value",
                    f[:-5],
                    "%s %s" % (treeinfo.conf_file_get(p, "ARCH") or "?", treeinfo.conf_file_get(p, "MACHINE") or ""),
                )
    elif kind == "labid":
        lab = os.path.join(REPO, "lab", "trees")
        have = set(treeinfo.ids())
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
    elif kind in ("key", "kv"):
        tdir = _tree_dir(pos[0]) if pos else None
        have = _conf_keys(tdir)
        keys = sorted(set(have) | (_code_keys() if kind == "kv" else set()))
        for k in keys:
            desc = KEY_DESC.get(k, "")
            if k in have:
                desc = ("set: " + desc) if desc else "set"
            _emit("key", k + ("=" if kind == "kv" else ""), desc)
        if kind == "kv":
            print("@nospace")
    elif kind == "fkey":
        tdir = _tree_dir(pos[0]) if pos else None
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
            print("@message\tno live guest (kbuildlab run starts one)")
    elif kind == "drvarg":
        if pos[:1] == ["why"] and len(pos) == 1:
            print("@message\ta Kconfig symbol, such as ICE or CONFIG_ICE")
            return
        if not pos:
            for a in DRV_ACTIONS:
                _emit("value", a, DRV_ACTION_DESC.get(a, ""))
        _values("tree", pos, cur)
    elif kind in ("fwarg", "dtarg"):
        actions = FW_ACTIONS if kind == "fwarg" else DT_ACTIONS
        descs = FW_ACTION_DESC if kind == "fwarg" else DT_ACTION_DESC
        act = pos[0] if pos and pos[0] in actions else None
        if act == "grub-efi":
            print("@files")
            return
        if not pos:
            for a in actions:
                _emit("value", a, descs.get(a, ""))
        if kind == "dtarg" and act == "diff":
            for st in DT_STAGES:
                _emit("value", st, DT_STAGE_DESC.get(st, ""))
        if kind == "dtarg" and act == "apply" and len(pos) >= 2:
            print("@files")
            return
        _values("tree", pos, cur)
        if kind == "dtarg" and act == "apply":
            print("@files")
    elif kind == "cmd":
        for c in COMMANDS:
            _emit("command", c.name, c.summary)
    elif ":" in kind:
        print("@message\t%s" % kind.split(":", 1)[1])


def _slot(cmd, n):
    """The kind of the n-th positional argument, or None past the last."""
    if n < len(cmd.args):
        return cmd.args[n].rstrip("*")
    if cmd.args and cmd.args[-1].endswith("*"):
        return cmd.args[-1].rstrip("*")
    return None


def cmd_complete(words):
    if not words:
        words = [""]
    cur, prior = words[-1], words[:-1]
    if not prior:
        for c in COMMANDS:
            _emit("command", c.name, c.summary)
            for a in c.aliases:
                _emit("command", a, "same as %s" % c.name)
        return 0
    cmd = BY_NAME.get(prior[0])
    if cmd is None:
        return 0
    rest = prior[1:]
    if "--" in rest:
        print("@files")
        return 0
    pos, used, i, pending = [], set(), 0, None
    while i < len(rest):
        w = rest[i]
        o = cmd.opt(w)
        if o is not None:
            used.update(o.names)
            if o.value:
                if i + 1 == len(rest):
                    pending = o
                    break
                if not o.optional or rest[i + 1].isdigit() or (o.kind == "board" and not rest[i + 1].startswith("-")):
                    i += 1
        elif not w.startswith("-"):
            pos.append(w)
        i += 1
    if pending is not None:
        _values(pending.kind or "", pos, cur)
        if pending.optional:
            _list_opts(cmd, used, pos)
        return 0
    if not cur.startswith("-"):
        kind = _slot(cmd, len(pos))
        if kind == "initarg":
            kind = "labid" if "--restore" in used else ("dir" if not pos else None)
        if kind:
            _values(kind, pos, cur)
    _list_opts(cmd, used, pos)
    if cmd.rest:
        _emit("option", "--", "the rest is passed straight to " + cmd.rest.split()[0].lower())
    return 0


def _list_opts(cmd, used, pos):
    for o in cmd.opts:
        if o.when and o.when not in pos:
            continue
        if used.intersection(o.names) and not o.repeat:
            continue
        for n in o.names:
            _emit("option", n, o.desc)


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    if argv[0] == "help":
        return cmd_help(argv[1:])
    if argv[0] == "suggest":
        return cmd_suggest(argv[1:])
    if argv[0] == "complete":
        try:
            return cmd_complete(argv[1:])
        except Exception:  # a completion never shows a traceback mid-line
            return 0
    print("cli.py: unknown action '%s'" % argv[0], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
