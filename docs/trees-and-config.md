# Trees and configuration

## Trees

kbuildlab keeps a registry, similar to how a container runtime tracks images.
Registry records stay outside the kernel source. Only outputs from the kernel's
`make` (the build artifacts and the ctags, cscope, and gtags indexes) land in
the tree:

```
~/.config/kbuildlab/trees/ID/tree.conf            tree settings; edit by hand
~/.local/share/kbuildlab/trees/ID/                boot disks, /persist, modules archive, dt/
~/.local/share/kbuildlab/firmware/                global firmware source and builds
```

Both directories follow `XDG_CONFIG_HOME` and `XDG_DATA_HOME`. Every command
reads `tree.conf` afresh, so an edit takes effect on the next command.

Each tree has an ID: 16 hex digits read from `/dev/urandom` at registration.
kbuildlab redraws the ID if another registered tree, a data directory, or a
`lab/` record already uses those digits. The ID never changes afterward, so
moving the source preserves the tree's identity. Commands display the first 12
digits, or more digits when needed to distinguish two trees.

A `TREE` argument can be:

- a full ID or any unique prefix of 4 or more hex digits;
- the tree's `NAME`;
- any path inside the tree's source directory (or the parent directory holding
  the source).

When `TREE` is omitted, kbuildlab selects the tree that owns the current
working directory, or the only registered tree if there is just one. An
argument matching an existing path is treated as a path. An ambiguous prefix is
an error. `rm` and `mv` accept an ID only, never a path or a name.

Trees of the same kernel version, or even the same commit, often differ in
configuration. `kbuildlab set TREE NAME=defconfig` assigns a descriptive name.
A valid name uses up to 32 letters, digits, `.`, `_`, `+`, or `-`, does not
start with `-`, does not match 4 to 16 hex digits (which would be parsed as an
ID), and belongs to one tree at a time.

`trees` displays the compiler recorded for `vmlinux` under `CC`, such as
`GNU gcc 16.2.0` or `LLVM clang 22.1.8`. When an existing image has no current
compiler record, `(config)` identifies a compiler read from `.config`. `CONFIG`
shows the SHA-256 of the current `.config`. `COMMIT` shows the source checkout's
commit. When the last recorded build is at a different commit, `COMMIT` shows
`source/build`. `trees` and `inspect` flag duplicate names (from manual edits) and invalid
names. When `kmx` has indexed the tree, `set` and `unset` forward the name to
`kmx`, and `tags` forwards the name once it indexes the tree, so `kmx ls` shows
the same `NAME`. `init` takes the target clone directory; the directory name is
just a path, so two trees may use the same basename in different locations.

```
kbuildlab ls [--no-trunc|--narrow|--json|-q]
kbuildlab inspect TREE [--json|--format KEY]
kbuildlab add DIR [--arch A] [--llvm]       register an existing source (arch from .config)
kbuildlab get|set|unset TREE KEY...         read or write tree.conf keys; edit opens tree.conf
kbuildlab mv ID DIR [--no-move]             move the source and repoint SRC
kbuildlab rm ID [--purge] [--yes]           unregister; --purge also deletes the source
kbuildlab prune                             remove trees whose source is gone and orphaned data
```

`set` checks every pair before it writes the first, so a refused pair leaves
`tree.conf` as it was. A value that a key cannot hold (`BOOT=uefy`) is refused with
the values it can; a key that kbuildlab does not read is written with a warning.

`ls --no-trunc` prints full tree IDs, commit IDs, and configuration hashes.
`ls --narrow` prints one block per tree, with distinct source and build commits.
`ls -q` prints IDs only. `ls --json` includes Git descriptions and separate
`commit` and `build_commit` fields. For the exact source revision, use
`inspect TREE --format commit`. It reads the revision without describing the
commit, checking the worktree status, or measuring the tree's data directory.
For the recorded build revision, use `inspect TREE --format build_commit`.
`sync` follows the kernel's `VERSION` branch or tag. `init --restore` checks out the
recorded commits of missing workspace dependencies such as Buildroot. Tab
completion lists each registered tree once. It uses a valid, unique name
with the ID in the description, or uses the ID when the name is unavailable,
the command requires an ID, or you type an ID prefix. Each entry shows the
kernel, compiler, commit, and configuration.

`rm` and `mv` refuse to run while a guest of that tree is running. `rm --purge`
prompts for confirmation unless `--yes` is passed. `SRC` is stored as an
absolute path (`set SRC=~/linux` expands `~`). `rm` also removes the tree's
`lab/` record. `rm --purge` deletes the source, the data directory, and all
indexes (clangd, the tag view, and kmx), then removes the parent directory of
the source if that parent is empty and inside the workspace.

`prune` keeps a tree if its source's parent directory is also missing (for
example, an unmounted drive) or if the tree was never built or run. `prune`
never deletes a data directory containing a persistent disk. A tree that `prune`
unregisters loses its indexes but keeps its `lab/` record, so `init --restore
ID` can restore the tree. Any command that reads or builds a missing source
stops and suggests `sync` and `rm`.

### Moving to another release series

A tree whose `VERSION` is a branch, such as `linux-7.3.y`, moves to the newest
patch level with every `update`. A tag stays where it is. Another release series
gets a tree of its own, and the old tree stays usable until the new one works:

```sh
kbuildlab init ~/kernels/v7.3-arm64 --arch arm64 --version linux-7.3.y   # prints the new ID
kbuildlab sync NEW
kbuildlab config NEW --fragment ~/.config/kbuildlab/trees/OLD/config-fragment
kbuildlab drivers scan NEW          # build, boot, and keep the drivers the guests bind
kbuildlab update NEW                # indexes
kbuildlab rm OLD --purge            # deletes the old source, data and indexes
```

- `config` stops and names every option of the old fragment that the new release
  does not define or does not offer. Remove or rename those lines in a copy of
  the file.
- The kernel's own `scripts/diffconfig OLD/.config NEW/.config` lists the options
  that differ between the two trees.
- `kbuildlab get OLD KEY` and `kbuildlab set NEW KEY=VALUE` carry over settings
  such as `PCIE_DEVICES`. `kbuildlab dt apply NEW FILE` attaches the old tree's
  own device tree, and `dt rebase NEW FILE` writes it for a machine that differs.

## The lab/ record

Every `config` and `update` saves a local tree snapshot under `lab/trees/ID/`:
`tree.conf`, any `config-fragment` and `firmware.conf`, and `defconfig` as
written by `savedefconfig` (only the differences from the arch defconfig).
Git ignores `lab/trees/`. The shared kernel options for `config` live in
[`presets/`](presets-and-containers.md#the-debuggability-preset). Pass any
local fragment with `config --fragment PATH` to apply it.

`lab/workspace/` stores workspace-level files (files at the top of
the workspace and at the top of each directory referenced by a `tree.conf`,
such as rootfs and firmware build scripts) and `sources` (path, URL, and commit
of each non-kernel checkout such as buildroot). Files over GitHub's 100 MiB
limit are omitted by name. Records replace the workspace path with
`@KBL_WORKSPACE@` so they can be restored under a different workspace path.

To restore on another machine, copy your `lab/trees/` backup into the
checkout before running:

```sh
kbuildlab init --workspace ~/kernels --restore   # files, checkouts, every tree
kbuildlab sync ID && kbuildlab config ID         # config selects a preset for the source
```

`init --restore` restores each tree under its recorded ID and keeps existing
files.

## The tree.conf

`init` and `add` create `tree.conf` from `templates/`. The file defines what
the tree is (`ARCH`, `VERSION`, `UPSTREAM`, `SRC` as the absolute path of the
kernel source, and `NAME` to distinguish trees of the same version) and the
settings consumed by commands:

- Machine and kernel: `QEMU_BIN`, `MACHINE`, `CPU`, `CONSOLE`,
  `KERNEL_IMAGE_REL`, `CPU_PAGING`.
- Ports and run defaults: `GDB_PORT`, `QMP_PORT`, `SSH_PORT`, `MEM`, `SMP`,
  `KASLR`.
- Boot and firmware: `BOOT`, `INITRD`, `PERSIST`, `EMULATE`, `BOOTDISK`,
  `OVMF_CODE`, `OVMF_VARS`, `UEFI_ENTRY`. When `OVMF_CODE`/`OVMF_VARS` are
  unset, kbuildlab selects the OVMF image listed in QEMU's firmware descriptors
  for the machine. `EMULATE=0` leaves the emulated devices out of `run`, which has
  them by default.
- Debugging and command line: `GDB` selects a specific gdb binary instead of
  the first working candidate. `CMDLINE_EXTRA` appends kernel command-line
  words in every boot mode. `GDB_BIND` sets the gdbstub bind address (default
  `127.0.0.1`, because a gdbstub gives unauthenticated read/write access to
  guest memory).

Paths may be absolute, `~/`-relative, or relative to the tree's data directory.
`CPU_PAGING` configures paging as CPU features without rebuilding the kernel
(`"la57=off"` pins x86 to 4-level paging; `"sv48=off,sv57=off"` pins riscv64 to
Sv39). `MEM` and `SMP` are passed directly to QEMU's `-m` and `-smp`.

For a U-Boot boot, `UBOOT_LOADADDR` and `UBOOT_RDADDR` set the kernel and
initramfs load addresses. Only QEMU's `virt` machine has built-in defaults
(arm64 at 1 GiB, riscv64 above U-Boot at 2 GiB), and addresses outside guest
RAM are refused. Other machines must set both addresses plus `RAM_BASE` (hex)
for the same bounds check. `UBOOT_FDTADDR` sets where U-Boot loads an attached
device tree; `UBOOT_FDTADDR` is always required and is checked against the
kernel, initramfs, and RAM bounds. `DT_DIR` sets where the tree's own device
tree sources live. Set `UEFI_ENTRY` to the measured physical kernel image base
when you want GDB to stop at the first kernel instruction after UEFI. You can
boot, resume, or `attach --raw` without that setting.

`run` passes `-nodefaults` and attaches every device explicitly:

- `STORAGE` selects the bus for every attached disk: `virtio` (default), `nvme`
  (one controller with one namespace per disk), or `emmc` (an eMMC for the
  system or boot disk and an SD card for `/persist`, each behind a PCI SD host
  on a PCIe root port; QEMU requires power-of-two sizes for SD cards). Because
  QEMU's eMMC rejects some firmware boot disk sizes, `STORAGE=emmc` pads the
  per-run copy of the boot disk up to the next power of two without modifying
  the tree's stored disk.
- `ROOT=disk` boots a GPT system disk instead of an initramfs. When `SYSDISK`
  (default `disk/system.img`) does not exist, `run` creates partition 1 as
  FAT32 of size `BOOTPART_SIZE` and partition 2 as a copy of the ext4 image
  `ROOTFS_IMAGE`, mounted via `root=PARTUUID=`. Each run writes the kernel and
  `boot.scr` or `grub.cfg` to partition 1. On a UEFI boot, `run` also writes
  `EFI_LOADER` (a GRUB image whose embedded config loads `/grub.cfg`) to
  `/EFI/BOOT/BOOTX64.EFI`. If another run already holds the disk, `run` boots a
  throwaway copy. `run --reset-sysdisk` rebuilds the system disk from scratch.
  A typical desktop or server x86_64 setup uses `BOOT=uefi STORAGE=nvme
  ROOT=disk`; an embedded arm64 or riscv64 setup uses `BOOT=uboot STORAGE=emmc
  ROOT=disk` (with U-Boot built for MMC over PCI).
- `NIC_DEVICE` overrides the primary NIC model. `LAN_NICS` adds NICs on a
  private internal segment for XDP and RDMA experiments between the guest's own
  ports.
- `PCIE_DEVICES`, `IOMMU`, and `EXT_MODULES` configure the driver development
  environment (see [A device to write a driver for](run-and-debug.md#a-device-to-write-a-driver-for)).
- `QEMU_ARGS` appends extra arguments after kbuildlab's own QEMU flags and
  before `-- ARGS`. Any `-append` inside `QEMU_ARGS` is extracted and joined
  into the kernel command line instead.
- `DRIVERS` is `guest` (default) or `all`, controlling which hardware drivers
  the tree builds (see [Device drivers](run-and-debug.md#device-drivers)).

### Grammar

Each line has the form `KEY`, optional blanks, `=`, optional blanks, and the
value. The first line for a key wins. A value starting with `"` runs to the
next `"`; any other value ends at the first `#`, with trailing blanks stripped.
`kbl_tree_get` in `lib/common.sh` is the reference implementation.
`lib/treeinfo.py` and `lib/index/clangd.py` implement the same grammar, and
`tests/tree-conf.py` checks all three against `tests/tree-conf-vectors.json`.

Every `GDBTOOLS_*` key is passed to gdb verbatim and overrides what `attach`
sets. The one exception is `GDBTOOLS_ENTRY_PA`, which describes the tree's
default boot mode: `attach` applies `GDBTOOLS_ENTRY_PA` only when the guest
uses that default boot mode, and x86 KASLR clears it.

### Per-machine settings

Per-machine settings stay outside the repository: `~/.config/kbuildlab/workspace`
(written by `init --workspace`, overridden by `$KBL_WORKSPACE`) and `KBL_*`
environment variables (`KBL_CONTAINER`, `KBL_IMAGE`, `KBL_JOBS`, `KBL_GDB`,
and others) in a file sourced by your shell, such as `~/.config/kbuildlab/env`.
Keep secrets out of that file because the shell exports those variables to
every child process. `sync` clones with `--depth 1` unless `KBL_FULL_HISTORY=1`
is set, borrowing objects from `KBL_MIRROR` when configured.
