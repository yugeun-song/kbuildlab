# kbuildlab

Build a Linux kernel in a container, boot it in QEMU, debug it with gdb or drgn.

The container pins the build environment to a stable base, so *what my machine has
today* stays separate from *what this kernel was built with* and a tree rebuilds
on another machine a year later. Targets **arm64**, **riscv64** and **x86_64**.

## Install

```sh
git clone https://github.com/yugeun-song/kbuildlab
kbuildlab/install.sh          # ~/.local/bin/kbuildlab; --system: /usr/local/bin
kbuildlab doctor              # what is missing, and the package that provides it
```

`install.sh` links the command into a directory on `PATH` (`--alias kbl` adds a
second name), puts its bash and zsh completions where bash-completion and zsh
look, and records the checkout in `~/.config/kbuildlab/root`, so an editor started
without that `PATH` still finds it. Run as yourself, `--system` asks sudo (else
doas or run0; `--sudo CMD` names another) for the links under `/usr/local` alone
and records the checkout as you; another user can follow those links only if they
can enter the checkout. zsh reads a user's completions from
`~/.local/share/zsh/site-functions` only once that is on `$fpath`, and
`install.sh` says how when it is not. It never edits shell files and installs no
package: `doctor` names what is missing with the install command for Arch,
Debian/Ubuntu, Fedora/RHEL, Void and openSUSE.

**Assumed:** Linux with `/proc`, bash 4.4, GNU coreutils, Python 3.12, git, one of
podman/docker/nerdctl, QEMU for each target (8.0 for riscv64's paging properties,
8.2 for `--emulate`'s virtio sound), and a gdb with a working Python. Outside
that, a command stops and names what is missing.

## Use

```sh
kbuildlab init --workspace ~/kernels               # rootfs, firmware and restores, recorded once
kbuildlab init ~/kernels/v6.18-arm64 --arch arm64  # register a tree in that directory;
                                                   # --version defaults to v6.18; prints its ID
kbuildlab image                                    # build the container once

kbuildlab sync   2349                              # fetch the source (2349: an ID prefix)
kbuildlab config 2349 --preset                     # defconfig + the debuggability preset
kbuildlab build  2349
kbuildlab run    2349                              # boot, frozen at the reset vector
kbuildlab attach 2349                              # gdb, in another terminal
kbuildlab drgn   2349                              # drgn, once the guest has booted
```

`kbuildlab update [TREE...|--all]` is the one pass over trees you already have,
and with no option it does all of it:
it checks what the tree needs, syncs (fast-forwarding a tracked branch, never a
pinned tag), keeps **the .config you already had** (`olddefconfig`, then a report
of what changed and of any preset line the newer source dropped, repairing
neither), rebuilds incrementally with the modules, boots each build not yet
booted that way (one `kbuildlab build` made too) on the machines its drivers
were scanned on (BOOT, see Device drivers), and
refreshes ctags, cscope, gtags, clangd's database and index, and kmx. `--no-tags`, `--no-clangd` and
`--no-warm` leave parts out; `--fresh` rebuilds the indexes from nothing. Each tree runs on its
own, and a table at the end says which stages passed (`!`: passed, with warnings above).

Every tree is fetched in the background as the update starts; a pinned tag the
clone has is not fetched. A failed fetch is retried after the other trees, then
the tree is built as checked out (SYNC ✗, exit 1). A tree already built and
indexed at its newest commit, with nothing changed since (sources, `.config`,
`tree.conf`, image, `EXT_MODULES`, kbuildlab, clangd, kmx), is skipped and shown
as `=`; the data directory keeps one fingerprint for the build and one for each
index (tags, clangd, kmx), so a new clangd or kmx redoes only its own index.
clangd indexes are warmed last, as many trees at once as free memory allows.

The firmware of the trees being updated is updated first, each once, and skipped
the same way when its source and settings are what its image was built from. Last,
a tree that has used `kbuildlab dt` has its device trees asked again where the
machine, the firmware or qemu changed, and is checked as `dt check` checks it (DT).

Every step takes all the cores it can use. `make` and ctags run `KBL_JOBS` jobs,
all cores when unset. The build readings, clangd and kmx take all cores as well,
but clangd's steps run fewer jobs when free memory would otherwise run short
(`KBL_CLANGD_JOBS` and `KBL_KMX_JOBS` cap them). cscope and gtags have no parallel
mode, so each is one process beside ctags. Kernels build one after another, each
on all cores; indexes run up to half the cores' worth of trees at once, starting
another while memory is free, so a stretch of one tree that uses few cores leaves
the rest to the others. Each tree's log is shown whole when it ends. A writing
command leaves nothing running when it ends, however it ends: an interrupted one
stops its processes and the containers it started.

Everything is incremental first, and what no longer fits is thrown away, as little
of it as works:

| When | What is discarded |
|---|---|
| A build succeeded | Objects and modules it no longer makes (a symbol turned off, a file dropped upstream): kbuild leaves them, and their `.cmd` would read as compiled. Needs a thin `vmlinux.a`; an older tree keeps them. |
| An incremental build failed and the source moved since the last good one | The generated files the failure names, repeatedly while that makes progress; then every recorded output in the directories that failed; only then the whole build (`make mrproper`, `.config` and indexes kept). Tracked files are never touched. At the commit of the last good build a failure just fails: the cause is your edit. |
| The compiler or the architecture changed | The whole build, since kbuild does not track them. |
| The build image changed | All indexes of the tree. |
| One of cscope and gtags failed | That index, which is built once more; then the whole view. |
| Generating the clangd database failed | The tree's clangd cache but for clangd's own shards, which are keyed on content. |
| kmx | Its index updates itself by file, or rebuilds when the change is large or the architecture changed (`kmx refresh`). |

`build --fresh` wipes on request. A failed build from scratch leaves no kernel
binary. Commands that write (`sync`,
`config`, `build`, `tags`, `update`, `image`, `rm`, `mv`, `prune`) run one at a
time, and so do `drivers scan`, `check`, `guest` and `all`; a second one waits
for the first.

`kbuildlab help COMMAND`, or `COMMAND --help`, prints one command's options. Tab
lists what may come next: commands, options and their values, registered trees,
`tree.conf` keys and the ports of live guests.

## Trees

kbuildlab keeps a registry, the way a container runtime keeps images. Its own
records stay out of the kernel source; only what the kernel's `make` writes there
(the build, and the ctags, cscope and gtags indexes) lands in the tree:

```
~/.config/kbuildlab/trees/ID/tree.conf            what the tree is; edit it by hand
~/.local/share/kbuildlab/trees/ID/                boot disks, /persist, modules archive, dt/
~/.local/share/kbuildlab/firmware/                the global firmware: its source and builds
```

Both follow `XDG_CONFIG_HOME` and `XDG_DATA_HOME`. Every command reads `tree.conf`
afresh, so an edit applies to the next command.

A tree is known by its ID: 16 hex digits read from `/dev/urandom`
when it is registered, drawn again if a registered tree, a data directory or a
lab record already uses them, and never changed after, so moving the source keeps
it. The ID is shown as its first 12 digits, or as many more as it takes to differ
from every other tree's. `TREE` is an ID or any unique prefix of it with 4 or more
digits, the tree's `NAME`, or any path inside its source (or the directory holding
it); omitted, it is the tree the current directory belongs to, else the only one.
A word that is an existing path is read as the path, and an ambiguous prefix is an
error. `rm` and `mv` take an ID only, never a path or a name.

Trees of one kernel version, even of one commit, differ in what they are
configured as. `kbuildlab set TREE NAME=defconfig` gives a tree a name that says
how: up to 32 letters, digits, `.`, `_`, `+` or `-`, not starting with `-` and not
4 to 16 hex digits (that would read as an ID), and one tree's at a time. `trees`
shows it in `NAME`, the compiler the `.config` was made with in `CC` (`gcc 16.0.1`,
`clang 21.1.8`), and the SHA-256 of the tree's `.config` in `CONFIG`, so two
trees whose configurations differ never look alike; `trees` and `inspect` flag a
name that several trees state (by an edit by hand) or that is no name. When kmx
has indexed the tree, `set` and `unset` hand the name to kmx too, and `tags`
does once it indexes the tree, so `kmx ls` shows the same `NAME`. `init` takes the directory the source is
cloned into, and the directory name is only a path: two trees may use the same
one in different places.

```
kbuildlab trees [-q|--json|--narrow]        ID NAME ARCH CC KERNEL REF COMMIT CONFIG BUILT GUESTS SOURCE
kbuildlab inspect TREE [--json|--format KEY]
kbuildlab add DIR [--arch A] [--llvm]       register a source you have (arch from .config)
kbuildlab get|set|unset TREE KEY...         read or write tree.conf keys; edit opens it
kbuildlab mv ID DIR [--no-move]             move the source and repoint SRC
kbuildlab rm ID [--purge] [--yes]           unregister; --purge also deletes the source
kbuildlab prune                             trees whose source is gone, orphaned data
```

The kernel version, commit, build time and running guests are read from the tree
and the host each time, never stored. `trees --narrow` prints each tree as a short
block instead of a table row, for a terminal narrower than the table; `-q` prints
the IDs only. `rm` and `mv` refuse while a guest of the tree runs; `rm --purge`
asks first (`--yes` for scripts). `SRC` is stored as an absolute path (`set
SRC=~/linux` expands it). `rm` also deletes the tree's lab record. `rm --purge`
deletes the source, the data directory and the indexes (clangd, the tag view and
kmx), and then the directory that held the source when it is empty and inside the
workspace. `prune` keeps a tree whose source's parent is missing
too (a drive not mounted) or that was never built or run, and never deletes a data
directory holding a persistent disk. A tree it unregisters loses its indexes but
keeps its lab record, so `init --restore ID` can bring it back. A command that
reads or builds a source that is gone stops and names `sync` and `rm`.

### The lab/ record

Every `config` and `update` records the tree in this repository under
`lab/trees/ID/`: its `tree.conf`, any `config-fragment` and `firmware.conf`, and its `.config` as
`savedefconfig` writes it (only what differs from the arch defconfig).
`lab/workspace/` keeps the workspace's own files (those at its top and at the top
of each directory a `tree.conf` points into, where the rootfs and firmware are
built) and `sources` (path, URL and commit of each non-kernel checkout, such as
buildroot). A file over GitHub's 100 MiB limit is left out by name. A
record spells the workspace path as `@KBL_WORKSPACE@`, so it names no machine.

So the workspace can be deleted, or kbuildlab cloned onto another machine:

```sh
kbuildlab init --workspace ~/kernels --restore   # files, checkouts, every tree
kbuildlab sync ID && kbuildlab config ID         # config starts from the record
```

`init --restore` never overwrites a file that is there, and brings each tree back
under the ID it was recorded with. Commit `lab/` to keep it.

### Device drivers

Most of `drivers/` and `sound/` drives hardware no guest has. `DRIVERS=guest` in
`tree.conf`, the default, builds the drivers the tree's guests bind and turns the
other hardware drivers off, with the libraries only they used; `DRIVERS=all`
builds every driver the configuration has.

```
kbuildlab drivers [show|scan|check|guest|all] [TREE...|--all] [--dropped|--json]
kbuildlab drivers why SYMBOL [TREE]          why one driver is built or not
```

`scan` builds every driver and boots each machine the tree runs on: its own with
every controller `--emulate` attaches and, where the machine and the `.config`
have one, its IOMMU (once more without the tree's own device tree when that tree
describes none), and each board whose `KCONFIG` the `.config` carries. drgn reads
each kernel's driver core through QEMU's monitor; a bound driver's address names
the object that defines it, and the Makefiles name its Kconfig symbol.
`lab/trees/ID/drivers` records the drivers and the sysfs bindings of each machine.
`config` then turns off every hardware driver none of them bound and no preset,
`config-fragment` or board names.

A hardware driver is a symbol defined under `drivers/` or `sound/` whose every
object declares a device ID table (`MODULE_DEVICE_TABLE`, an OF or ACPI match
table), registers no bus and binds by more than `driver_override`. A bus core,
VFIO, and the virtual and test drivers are not one. A library, bus or driver core
that can be a module goes too once everything that depends on, selects or implies
it is off; a built-in option, and one nothing depends on (loop, tun, VFIO), stays
as a feature. After
`olddefconfig` nothing else may move: no symbol outside `drivers/` and `sound/`,
no bound or named symbol, and nothing turned on. A named library that only unused
drivers select keeps the smallest of them. `drivers show` and `drivers why` tell
which. What depends on a dropped driver goes with it. The full
answers stay in `lab/trees/ID/defconfig` and in the data directory, and `config`
puts them back first, with what was set by hand in the trimmed `.config`, so each
trim starts from them. Every rule reads the kernel's own Kconfig and Makefiles,
afresh for each tree and version.

`update` boots each build not yet compared, its own or one `kbuildlab build`
made, on every scanned machine and compares what is bound with the scan. A device that lost its driver means the new kernel needs one
the scan did not see: the tree is scanned again with every driver built and
trimmed anew. A device still unbound then was broken by something other than the
trim (a qemu option, a driver turned off by hand, the kernel): the stage fails
and names it. What the kernel printed is held against the scan's boot of the same
machine: a stack dump (WARN, BUG, oops, `dump_stack`) by the line that caused it, a
panic, a virtio feature a driver refused, an IOMMU fault, a deprecation, and the
taint the guest reports, named from the kernel's own table. What the scan's boot
did not print is warned of, and BOOT shows `!`; what both printed is counted in one
line. Each machine boots as `run` boots it, so what `PCIE_DEVICES`,
`LAN_NICS` and `QEMU_ARGS` attach is scanned too, and so is the tree's own device
tree; a device attached for one run only (`run --pcie-device igb`), or added to
the device tree after the scan, needs its driver named or a new scan. U-Boot and
the device trees need nothing for this: the firmware is built on its own, and the
architecture's platform symbols, which build the boards' device trees, are never
turned off. To keep a driver no guest
binds, name it in `config-fragment` (`CONFIG_IGB=m`): one set by hand in the
trimmed `.config` alone is turned off again, and `config` says so. `drivers all`
builds every driver again.

The indexes keep what they held before the trim. They read what a build compiles,
so the compiles of the drivers the trim turns off are named by a dry run (`make -n`)
of the full answers, in an objtree of its own in the data directory, over an overlay
whose whiteouts hide the tree's own build: nothing is built from them, and the
source is left as it is. clangd's database takes those compiles, so its background
index holds those drivers as before; ctags, cscope and gtags show their files as
they are (`KBL_DRIVERS_INDEX=0` leaves them out). The dry run is done again only
when a Kconfig, Makefile or Kbuild file, `scripts/` or either `.config` changed,
since nothing else decides those compiles.

### ctags, cscope and gtags

None of the three evaluates `#if`, so run over the source as it is they index
every branch and every file the configuration never builds. `kbuildlab tags`
instead hands them the tree **as its build compiled it**: each compile a `.cmd`
file records is replayed with `-fdirectives-only -dD`, a line no unit compiled is
blanked and a file no unit read is emptied (line numbers kept). The copies live in
`$XDG_CACHE_HOME/kbuildlab/view/<tree>/`. A driver the trim turned off (Device
drivers) is not preprocessed: its files, and what its `#include` lines reach that no
unit compiles, are shown as they are. podman overlays them on the tree so the
kernel's own `make tags cscope gtags` run unchanged, and the finished indexes move
into the tree. cscope and gtags stay incremental; ctags is merged into the old
`tags`, or built afresh when that file was made in another directory (a moved
tree) or by another ctags, on `KBL_JOBS` workers either way, with the same bytes
as a single ctags. Other runtimes
have no overlay volumes and index the tree as it is on disk, as `KBL_TAGS_VIEW=0`
does.

ctags takes its options through `lib/index/ctags-shim`, which rewrites an old
`tags.sh` the way later kernels do: `--extra` becomes `--extras`, and a tree's own
`kconfig` language yields to ctags' built-in Kconfig parser. Over the view it adds
a macros-only pass with `--if0=yes`: Universal Ctags reads `#ifdef __ASSEMBLY__` as
`#if 0`, and parsing that assembler as C would lose the declaration after it. The
same pass tags what a C header defines for the assembler (`.macro`, `.set`, `.equ`,
`.equiv`, `.eqv`), which the C parser cannot see. New options make the next run full.

ctags reads text, so it misses a variable followed by an attribute, whatever a macro
call makes (`DEFINE_PER_CPU`, `SYM_FUNC_ALIAS`, `DO_ERROR_INFO`) and `.req`. Once it
has finished, `lib/index/build_symbols.py` adds what the build knows and `tags` lacks:
each C object's debug info gives a definition's declaration line, and each assembler
unit, preprocessed by its recorded command, gives labels, assignments, `.req`, `.macro`
and the arguments of macros whose bodies make a label of them. These lines end in
`origin:build`; a merge leaves them out, so what ctags itself wrote stays byte for byte,
and each object's answer is read again only when the object changes. Line tables are
not used: `nm -l` put riscv functions in a relocatable object far from their lines.
What fails here warns and leaves `tags` as ctags wrote it.

The view is kept from run to run, and every run first drops the copies of files
the tree no longer has, so a sync that deletes or moves a file leaves no path in
the view that the tree lacks. An incremental run that fails all the same is
retried once from nothing: the view, its readings and the three indexes are
rebuilt with no state carried over, and the tree keeps its previous indexes
until new ones are published. `tags --fresh` (`KBL_TAGS_FRESH=1`) starts there
and also discards the tree's clangd cache.

### The clangd index

`kbuildlab tags` builds a fourth index, for clangd, so an editor is not left
describing the previous build. It runs on the host (its input is the
`.cmd` files kbuild wrote, with the dry run's compiles of the drivers the trim
turned off, and the clangd that reads it is the host's) and writes
nothing into the tree: the database lives in
`$XDG_CACHE_HOME/kbuildlab/clangd/<tree>/`, and clangd is pointed there from
`~/.config/clangd/config.yaml`.

A GCC-built kernel is not a project clangd reads as-is. The generated config
closes each gap, measured against the tree rather than taken from a list:

- GCC-only flags (`-fconserve-stack`, `-mabi=lp64`, ...) are probed against clang
  for each unit's target and only the rejected ones dropped, so `-mabi=lp64` stays
  for riscv64 and goes for arm64.
- Each entry keeps the build compiler's own target (x86's i386 boot stub, riscv's
  32-bit vDSO, host tools) and, for a file built more than once, the reading most
  units share.
- Headers opened on their own get the includes that precede them in a real source
  (so `asm/atomic_lse.h` sees `atomic_t`), and their inactive `#if` regions come
  from the build, not from clang's own `__clang__`/`__GNUC__`/`__has_*` answers.
- Source the tree never compiles (`arch/powerpc` on an arm64 tree) keeps
  navigation and loses diagnostics; everything "unused" is off; `-ferror-limit=0`
  stops the fatal `too many errors` line surviving a silenced tree.
- Assembler sources have a database of their own, each `.S` with its build command,
  because beside C units they would give nearby headers `-D__ASSEMBLY__`. clangd has
  no assembler language, so they are read as C with `__ASSEMBLER__` defined and no
  diagnostics. That makes their macros resolve; what the C parser says about the
  instructions is not true, and an editor should use only the preprocessor's answers.

Nothing in the generator names a directory, header or macro of a particular tree:
the include paths, the arch directory, each unit's target and the compiler's own
headers are re-read on every run, so the next `kbuildlab tags` follows a config or
option change.

A kernel unit is told to read only its tree, so go-to-definition and references stay
in it. What clang would answer differently and what it cannot parse travel as `-D` and
`-U`, which have no file to land on. Two things read outside by nature: the build
compiler's own headers where a build names them (v4.6's `stdarg.h`, NEON intrinsics),
and host programs, which read the system's headers as they were built to.
`gd` on a `CONFIG_` symbol lands on its `#define` in `include/generated/autoconf.h`;
`tags` also holds its Kconfig entry.

The index is built here rather than left to the editor, so it is finished before
the editor opens; clangd keys its shards on file contents, so a rebuild re-indexes
only the files that changed. A database generation that fails is run once more
with the tree's clangd cache discarded.

#### Editors

Everything above lives in `~/.config/clangd/config.yaml`, clangd's editor-neutral
user config, so the same blocks apply in Neovim, VS Code and on the command line;
an editor only supplies clangd's launch arguments. The per-tree blocks are
generated; the workspace-wide policy is `presets/clangd/workspace.yaml`, which you
edit and `kbuildlab tags` materialises under its own markers. Nothing in the
config is hand-written, so regenerating loses no decision.

VS Code's default C/C++ extension (`ms-vscode.cpptools`) runs its own parser,
ignores this file, and reports hundreds of phantom errors on a GCC-built kernel.
Install `llvm-vs-code-extensions.vscode-clangd` and merge
`presets/editor/vscode-settings.json` into your user settings; that switches
cpptools' parser off (its debugger is untouched). Copy
`presets/editor/clangd-tmpdir` to `~/.config/Code/User/kbl/`: it runs clangd
with `TMPDIR=/var/tmp`, because `--pch-storage=disk` writes preambles to
`$TMPDIR`, and where `/tmp` is a tmpfs they would stay in RAM.

```
kbuildlab tags [tree] [--no-clangd]     ctags, cscope, gtags, clangd + index
                      [--clangd-only]   just the clangd parts
                      [--no-warm]       database and config, leave the index cold
                      [--fresh]         every index from scratch, no cached state
KBL_CLANGD=0 / KBL_CLANGD_WARM=0        --no-clangd and --no-warm, from the environment
KBL_TAGS_FRESH=1                        --fresh, from the environment
KBL_CLANGD_JOBS=N                       cap the parallel work of both steps
KBL_KMX=0 / KBL_KMX_JOBS=N              skip the kmx index, or cap its threads

python3 lib/index/clangd.py --tree DIR [--tree DIR]... warm [-j N] [--timeout S]   index on its own
```

`lib/index/clangd.py` can also report what an editor would see: `check` runs a real
clangd session (one `didOpen` per file, counting diagnostics) and `regions`
verifies clangd's inactive `#if` shading against the build.

```sh
python3 lib/index/clangd.py --tree ~/.config/kbuildlab/trees/2349b212ea4a9896 check --all -j 3 --journal /tmp/scan --resume
python3 lib/index/clangd.py --tree ~/.config/kbuildlab/trees/2349b212ea4a9896 regions --all -S 60
```

Both steps are incremental, keyed on the command, the code, clangd, the config and
every file kbuild recorded as read, so a rebuild repeats only what the change
touches; `regions --fresh` asks clangd again regardless.

### The kmx index

With [kmx](https://github.com/yugeun-song/linux-kernel-macro-extractor) on the
PATH, `tags` also runs `kmx <src> index`: its macro index and the C types from the
DWARF of `vmlinux` and the modules, kept in kmx's data directory, and then
`kmx name` gives the index the tree's `NAME`. `KBL_KMX=0` skips it;
`KBL_KMX_JOBS=N` caps its threads.

## run and attach

Every command takes `-h`/`--help`.

```
kbuildlab run [tree] [options] [-- QEMU ARGS]
  --run                      boot now instead of freezing at the reset vector
  --boot direct|uboot|uefi   boot path (default: the tree's BOOT, else its arch's: uboot on arm64,
                             OpenSBI then uboot on riscv64, uefi -- OVMF, then GRUB -- on x86_64)
  --kaslr | --no-kaslr       randomized vs deterministic base (default: the tree's KASLR, else off);
                             --nokaslr is --no-kaslr; the words kaslr and nokaslr ask the same
                             (KASLR, below)
  --kvm | --no-kvm           x86 only; TCG by default, for deterministic early-boot HW breakpoints
  --initrd PATH | --no-initrd
  --root initramfs|disk      root fs (default: the tree's ROOT, else initramfs); disk is
                             partition 2 of the tree's GPT system disk
  --reset-sysdisk            delete the system disk and make it again from ROOTFS_IMAGE
  --net | --no-net           user NIC with an ssh forward (default on); --ssh-port N
                             (default: the tree's SSH_PORT, else 2222)
  --persist | --no-persist   attach the tree's writable /persist disk
  --emulate | --no-emulate   attach emulated controllers for the soft presets' drivers
                             (NVMe, virtio-scsi, USB, input, GPU, sound, CAN, ...;
                             default: the tree's EMULATE)
  --pcie-device SPEC         a qemu -device SPEC behind a PCIe root port of its own,
                             repeatable (after the tree's PCIE_DEVICES)
  --iommu | --no-iommu       DMA through the machine's IOMMU (default: the tree's IOMMU)
  --modules | --no-modules   append the modules `kbuildlab build` staged to the initramfs
                             (the boot partition under ROOT=disk; default on whenever the build
                             has modules)
  --board [NAME]             a real SoC's machine model from boards/ in place of the
                             tree's machine (NAME omitted: the boards for its arch)
  --append WORDS             extra kernel command-line words, repeatable; a qemu -append
                             after -- joins them, in every boot mode
  --qmp-port N | --no-qmp    drgn's channel (default: the tree's QMP_PORT);
                             --no-qmp drops it and the vmcoreinfo device
  --port|-g N                gdb port (default: the tree's GDB_PORT)
  --mem|-m SIZE, --smp N     default: the tree's MEM and SMP, else 1G and 2; --bios PATH

kbuildlab attach [tree] [options] [-- GDB ARGS]
  --no-bootbreak|--raw       attach to an already-booted guest, no run-to-_text
  --stop text|firmware|start_kernel   where to stop (default text = head.S _text)
  --port|-p N                attach by port; the tree comes from the guest's run state
  --list|-l                  list live guests and exit; never prompts
  --first                    with several matches take the lowest port (for scripts)
  --json                     the session as JSON instead of starting gdb (with --list:
                             the live guests); the nvim adapter starts gdb from it
```

**KASLR** is built in by the preset and off at boot unless asked for, so addresses
stay where the debugger expects them. A run asks with `--kaslr` or `--no-kaslr`, or
with the word `kaslr` or `nokaslr` in `--append` or in a qemu `-append` after `--`;
the tree asks with `KASLR=1` or `0`, or with the same words in `CMDLINE_EXTRA` or in
a `-append` in `QEMU_ARGS`. The run's answer beats the tree's, and two answers of
one level that differ are refused, naming both. The kernel is then given the one
word its own arch code reads for that answer (`nokaslr` to stop a kernel that
randomizes by default; `kaslr` to start an x86 kernel of about v4.6 that does not),
and asking for KASLR on a kernel built without `CONFIG_RANDOMIZE_BASE` is refused.
The run state and the `kaslr` line `run` prints say what the guest does and what
asked for it. On x86 the panic message's `Kernel Offset: disabled` is no answer:
x86 reports its offset only with `CONFIG_RANDOMIZE_MEMORY`, which the preset leaves
off; `kearly kaslr auto` measures the slide either way.

A qemu `-append` (after `--` or in `QEMU_ARGS`) is taken out of qemu's arguments and
joins the command line `run` makes, after `CMDLINE_EXTRA` and `--append`; under
U-Boot and grub the kernel's command line is not on qemu's at all, and on a direct
boot a second `-append` would replace the console and root words.

The console is the guest's serial line: **Ctrl-C reaches the guest** (it stops a
`ping` there), **Ctrl-A X quits qemu**, Ctrl-A C switches to qemu's monitor and back.
When `run` starts on a terminal, the guest console takes that terminal's rows and
columns, and follows it when the window is resized: `lib/winsize.py` answers on a
virtio-serial port named `org.kbuildlab.winsize`, and the rootfs's `S12winsize`
applies each size to the console tty with `stty`, which sends the shell and any
full-screen program `SIGWINCH`. A guest without that service, or a run whose
input is not a terminal, keeps the kernel's default size.

`attach` states the session to gdbtools rather than relying on its defaults, which
are all off: the memory guard, pwndbg's guards, the `kgdb`/`flow`/`msysreg` panels,
the quiet page scan, the arm64 disassembly guard, the shadow symbols, the KASLR
slide applied at the first virtual stop, the crossing catcher and breakpoint
siblings, plus `GDBTOOLS_BOOT`, from which gdbtools derives the hw entry break of a
firmware boot and x86's direct-boot decompressor address (both also stated, for an
older gdbtools). The environment and `tree.conf` win over each, an empty value
too (`GDBTOOLS_PANELS=` turns the panels off). It also passes
`add-auto-load-safe-path <source>`, so the kernel's `lx-*` commands load for that
session without any line in an init file.

A tree built with clang (`CONFIG_CC_IS_CLANG=y` in its `.config`) attaches with
LLDB instead: `pwndbg-lldb` when it is installed, else `lldb`, and `$KBL_LLDB`
names another. It loads the vmlinux and connects with `gdb-remote`, and
`--stop start_kernel` sets a breakpoint there and continues. Everything gdbtools
does (the run to `_text`, the early-boot symbols, the firmware stages, and the
`--json` session for the editor) is gdb's and is left out or refused until
lldbtools exists. Arguments after `--` go to `lldb`; with them `lldb` runs even
where `pwndbg-lldb` is installed, which takes no LLDB arguments.

The gdb-port flag differs by command: `run` names it `-g` (QEMU's spelling),
`attach` names it `-p`.

The rootfs carries none of the build's modules, so `kbuildlab build` stages them
in the tree's data directory as `modules.cpio.gz` (stripped), and `run` appends it to the
initramfs in every boot mode; with `ROOT=disk` it writes the archive to the system
disk's boot partition as `/modules.cpio.gz`, beside the kernel, and the rootfs
installs it. An init script in the archive loads what the devices present at boot
ask for, as udev would, so an emulated controller whose driver is a module binds. An
archive older than the build's modules is left out, and `run` says so.

`--boot uboot` and `--boot uefi` need a pre-built disk image (`BOOTDISK`, default
`boot/uboot.img` or `boot/esp.img` in the data directory) unless `ROOT=disk`; `--persist` needs an
`S45persist` init script
in the guest rootfs. The scripts that build these (`firmware/build-bootdisk.sh`,
`firmware/build-esp.sh`, `rootfs/post-build.sh`) belong to the workspace, not
kbuildlab; they take a tree ID and ask `kbuildlab inspect` where things are. The
records under `lab/workspace/` keep a copy, and `init --restore` puts them back. Without them a firmware boot stops with a message naming the disk.

`attach` runs gdb with its working directory in the kernel source, because the
kernel's own `scripts/gdb` commands resolve `vmlinux` and module paths relative to
it. A relative path you pass after `--` in a gdb path position (`-x`, `-s`, `-c`,
`-d`, `-e`, the first positional) is made absolute against your original directory
first, so the chdir does not re-root it.

### Several guests of one tree

`run` advances to a free port rather than refusing, so a second guest of the same
tree is normal — and its port appears nowhere in `tree.conf`. `attach` therefore
discovers rather than assumes:

- one live guest of that tree → attaches with no prompt;
- several → a chooser (fzf when present, else a numbered prompt), or a refusal
  naming the ports when stdin is not a terminal;
- `--port N` alone → the tree is recovered from that guest's own run state;
- a tree and `--port` that disagree → refused, saying what is on that port.

So `GDB_PORT` is `run`'s default, not `attach`'s. An explicit `--port` is refused
if the port is taken; a busy tree default auto-advances.

`attach --list` prints a table of live guests, including whether each already has
a debugger — read from `/proc`, never by connecting, since a bare TCP connect
pauses a running guest and leaves it paused. A second `attach` on an in-use port
does not usefully queue (the stub serves one client); `attach` says so rather than
appearing to hang.

```
$ kbuildlab attach v4.6-arm64 --list
live guests of v4.6-arm64:
  #   port   ssh    tree             boot    kaslr  started  now        dbg                  pid      uptime
  1   1435   2222   v4.6-arm64       uboot   off    frozen   prelaunch  -                    86359    00:41
  2   14991  2223   v4.6-arm64       uboot   off    running  running    attached             89478    00:12
```

### drgn

`run` opens a QMP monitor beside the gdbstub (a unix socket in the state directory
and a TCP port the tree states as `QMP_PORT`) and adds `-device vmcoreinfo`.
`kbuildlab drgn` finds the guest as `attach` does and hands drgn the channel and
the tree's `vmlinux`. Unlike the gdbstub, QMP neither pauses the guest
nor displaces an attached gdb, so drgn can read a running, gdb-attached guest.

Two halves have to line up, and `drgn` names whichever is missing:

- QEMU's `-device vmcoreinfo` advertises where the guest's VMCOREINFO note is.
- The guest writes that note, which needs `CONFIG_FW_CFG_SYSFS` and
  `CONFIG_VMCORE_INFO` (`CONFIG_CRASH_CORE` before 6.10) — both in the preset,
  and both needing a 4.17 kernel or newer.

The note is written from `qemu_fw_cfg`'s device initcall, after `start_kernel`
returns, so a guest frozen at reset or stopped at `start_kernel` has none — and
drgn builds its `Program` at connect, so a session opened too early never
recovers. `drgn` probes for the note before handing over, and `--wait` polls and
attaches the moment it appears.

drgn identifies the guest by itself only over the unix socket. `--tcp` reaches the
TCP port from elsewhere, but the note must then be supplied with
`-- --vmcoreinfo PATH`. A second `kbuildlab drgn` waits in the listen backlog until
the first quits (the monitor serves one client).

`scripts/drgn/ops.py` answers which implementation fills each slot of a handler
table, read from the guest's memory plus the tree's DWARF:

```
kbuildlab drgn 3bef -- scripts/drgn/ops.py shmem_ops
  alloc_inode          shmem_alloc_inode     mm/shmem.c:5113:1
  drop_inode           inode_just_drop       fs/inode.c:1956:1
  statfs               shmem_statfs          mm/shmem.c:3794:1
  sync_fs              NULL
```

`--grep RE` finds the tables, `--limit N` resolves the first few. A NULL slot is
printed as NULL: in a kernel that is a decision, not an absence.

**riscv64 is drgn's exception, not this tool's.** As of drgn 0.2.0 the guest is
identified and physical reads work, but every kernel virtual address raises
`FaultError: could not find memory segment` (under Sv39 and Sv48/Sv57 alike, so not
a paging-mode question). `drgn` says so before handing over; x86_64 and arm64 read
symbols normally.

### gdb and drgn together

They need no channel between them: gdb drives the guest through the gdbstub, drgn
reads it through QMP, and both see one machine.

| | QMP runstate | what drgn reads |
| --- | --- | --- |
| drgn alone | `running` | jiffies advance — QMP reads do not stop the guest |
| gdb attached | `paused` | identical across reads: the state gdb stopped, still `paused` afterwards |
| gdb SIGKILLed | `paused`, stub free within ~2s | unchanged; a fresh gdb attaches after `resume` |
| drgn SIGKILLed | unchanged | the monitor is released; the next session connects |
| guest killed | unreachable | run state and socket reclaimed by the launcher |

The one case that does not self-heal is the middle: a debugger killed while it
holds the guest releases the gdbstub at once but leaves the guest **paused**, and
nothing on the gdbstub side restarts it. `kbuildlab resume [tree]` is the way back,
over QMP; it refuses while a debugger is attached (`--force` overrides) and takes
the same `--port`/`--list`/`--first` discovery as `attach`. In `attach --list` a
row that is `paused` with no `dbg` is this stranded case (`started` is qemu's `-S`
flag, `now` is the live runstate).

### The run state

`run` records what it started in `$KBL_STATE_DIR/kbl-run-<port>.env` (default
`/dev/shm`), written whole and renamed into place. `attach`, `drgn` and `resume`
read it (the editor adapter reads it through `attach --json`); its `KBL_*` keys are
added, never renamed. It carries the boot mode, the root file system (`KBL_ROOT`,
and `KBL_SYSDISK`, the system disk booted), a `--board` run's board (`KBL_BOARD`),
the firmware load address, the firmware image (`KBL_FIRMWARE`), an attached device
tree and where the firmware loads it (`KBL_DTB`, `KBL_DTB_ADDR`), the
KASLR state, the ssh port, the effective kernel command line (which a firmware
chain passes itself, so it is nowhere on qemu's command line), the QMP port and
socket, and qemu's pid with its `/proc` start time — which tells a file that
outlived its guest from the process now on that port.

### When a guest dies

A guest that is *ended* (Ctrl-A X, a closed terminal, kbuildlab tidying up) exits
quietly. A guest that *dies* is reported in this tool's own voice:

```
kbuildlab: guest on :1435 died of SIGSEGV -- it did not shut down.
```

A guest dies rather than exits most often when a debugger read of an address QEMU
dispatches into a device model SIGSEGVs it, which gdbtools' `kearly safemem` guard
exists to prevent. The launcher reports the signal in its own voice (bash's
job-control line names only this script's internals) and restores the terminal on
every exit path, since `-nographic`'s raw mode is not put back on a signal death.

### Boards

`run --board NAME` boots the tree on a real SoC's machine model in place of its
own machine, to study I2C, SPI, GPIO and UART on real controllers. A board is
`boards/NAME.conf` in the tree.conf grammar, and its values win over the tree's
for that run. `--board` alone lists the boards for the tree's arch. A board for
another arch is refused, and so is a tree whose `.config` lacks any symbol the
board's `KCONFIG` lists, naming each. The boot is direct (`--boot uboot` and
`uefi` are refused) on the tree's `INITRD` with the staged modules appended; a
`ROOT=disk` tree boots its initramfs and says so. Ports, QMP, KASLR and the run
state, which gains `KBL_BOARD`, are as on the tree's own machine.

| board | machine | console | buses and devices |
| --- | --- | --- | --- |
| `imx8mp-evk` | NXP i.MX 8M Plus EVK on the tree's own `imx8mp-evk.dtb`; QEMU runs no U-Boot or TF-A there | `ttymxc1` | UART x3, I2C x3, GPIO x5, USDHC (`/persist` in the SD slot), FEC Ethernet, DesignWare PCIe |
| `sifive_u` | SiFive HiFive Unleashed (FU540) under OpenSBI, on QEMU's own device tree | `ttySIF0` | UART x2, SPI x2 (an is25wp256 NOR on spi0, `/persist` as an SD card on spi1), GPIO, GEM Ethernet |

Neither board has fw_cfg, so there is no `vmcoreinfo` and drgn has no way in.
Neither has a PCI bus `run` can fill (the i.MX 8M Plus's one DesignWare root port
takes a single device), so virtio-rng, the winsize port, `--emulate` and
`LAN_NICS` are left out, each said in one line. The NIC is the board's own, with
the ssh forward; `/persist` is an SD card, whose size QEMU wants a power of two;
the board's `QEMU_ARGS` replace the tree's.

QEMU shows each CPU cluster of `sifive_u` to gdb as an inferior of its own: the
E51 is inferior 1 and the U54s, which run the kernel, are inferior 2. The board's
`GDB_INFERIOR` makes `attach` connect with `target extended-remote`, attach that
inferior, load `vmlinux` into it and resume both clusters together. That session
skips gdb's init files, and so pwndbg: gdb 18.1 aborts when pwndbg is loaded and
gdb switches to an inferior that has no thread yet. gdbtools stays.

On `imx8mp-evk` the device tree's `pca6416` GPIO expander (I2C3, 0x20) is a QEMU
`pca9535`, and `gpiodetect` lists it. Three more devices on I2C3, Linux's `i2c-2`,
wait for userspace to bind them:

```sh
echo tmp105 0x48 > /sys/bus/i2c/devices/i2c-2/new_device   # temperature sensor
echo 24c02 0x50 > /sys/bus/i2c/devices/i2c-2/new_device    # 256-byte EEPROM
echo ds1338 0x68 > /sys/bus/i2c/devices/i2c-2/new_device   # RTC
```

### A device to write a driver for

`PCIE_DEVICES` in `tree.conf` (or `run --pcie-device SPEC`) puts each qemu
`-device` spec behind a PCIe root port of its own. QEMU's `edu`, which Linux has
no driver for, is the device to start with: a 1 MiB MMIO BAR, INTx or MSI, and a
DMA engine between guest RAM and a 4 KiB buffer that honours the device's
`dma_mask` (28 bits unless the spec sets one, e.g. `edu,dma_mask=0xffffffff`).
The machine has an IOMMU by default (`IOMMU=1`, which every arch template
states; `IOMMU=0` or `run --no-iommu` is the machine without it): intel-iommu on
q35, SMMUv3 on arm64 virt, or riscv-iommu-pci on a riscv64 virt with
`aia=aplic-imsic`. The arch presets build each driver in, and a tree whose
`.config` lacks it is refused with the symbol named. Every PCI device's DMA goes
through it, virtio's too: each virtio device is a modern one
(`disable-legacy=on`), with `iommu_platform=on` wherever the kernel negotiates
`VIRTIO_F_ACCESS_PLATFORM` (Linux 4.8 on; v4.6's reach memory around it). A
device whose driver clears that flag goes without, or qemu would fail it: the
balloon's, which hands the host guest-physical pages (read from
`drivers/virtio/`). A
tree's own device tree must describe the IOMMU too: `kbuildlab dt rebase` writes
it again onto the machine once that has one. A kernel that reads
no `iommu-map` (v4.6) finds a PCI device's SMMU through an `iommus` on its host
bridge and takes the requester ID as the stream ID, so its tree says QEMU's map
again so: `dt edit` writes that when it makes the source, and a run without it is
refused (measured: the guest never reaches a login, its devices stopped at
`C_BAD_STREAMID`). Two kernels translate for VFIO and iommufd only, not for their
own DMA API: v4.6, whose SMMUv3 driver keeps a DMA domain in bypass, and riscv,
where `IOMMU_DMA` is `ARM64 || X86 || S390`. `run` says which, from the kernel:
`CONFIG_IOMMU_DMA`, the default domain, and an `of_xlate` in the IOMMU's driver,
which a device tree needs to reach it (v4.6's SMMUv3 has none). The RISC-V IOMMU signals only through MSIs,
so a machine without AIA's IMSIC is refused; QEMU's platform IOMMU on a PLIC
machine names a CPU as its MSI parent, and Linux never probes it. The boards have
no IOMMU. The riscv64 template is `virt,aia=aplic-imsic` on an RVA23 CPU
(`rva23s64`).

`EXT_MODULES` lists directories of out-of-tree modules. `kbuildlab build` builds
each against the tree after the kernel, `build --ext-only` builds only them
against the last build, and both stage them with the tree's modules, so the
guest's `modprobe` finds them after the next boot.

```sh
kbuildlab set afce PCIE_DEVICES=edu EXT_MODULES=~/drivers/edu
kbuildlab build afce --ext-only && kbuildlab run afce --run
```

### Firmware

A tree whose `BOOT` is `uboot` boots kbuildlab's global firmware for its
architecture: one U-Boot source in `$XDG_DATA_HOME/kbuildlab/firmware/u-boot/src`,
built for each architecture beside it, in the build container.
`presets/firmware/ARCH.conf` describes it: `URL`, `VERSION` (a tag, a branch, or a
glob of tags whose newest match `update` moves to), `DEFCONFIG`, `FRAGMENTS` (read
back after the merge, as the kernel presets are), `MAKE_ARGS`, and `IMAGE` and
`SYMBOLS`, the files `make` builds.

```
kbuildlab firmware [TREE]                   which firmware each tree boots, its version and image
kbuildlab firmware update [TREE...|--all]   clone or fetch, move to what VERSION names, build
kbuildlab firmware build [TREE...|--all]    build the source as checked out or edited (--fresh wipes)
kbuildlab firmware check [TREE...|--all]    do image, source, settings and fragments still agree
kbuildlab firmware own [TREE]               register the tree's own firmware.conf and boot that
kbuildlab firmware global [TREE]            boot the global firmware again
```

`kbuildlab update` updates the firmware of the trees it updates, and `firmware
update` does that alone. `run` refuses an image that is not built from its source
and settings as they are now; either command builds it again, and a global
firmware whose settings changed starts from its `DEFCONFIG` again rather than from
the `.config` it had. An edited source is built as it is and never moved. A tree
takes a firmware of its own from `firmware.conf` beside its `tree.conf` (the same
keys, with `SRC` and `BUILD` stated in place of `NAME`): `firmware own` checks and
builds it, and the tree boots it only while that file stays as it was registered.

`attach --stop firmware` stops at the firmware's first instruction; `--stop
relocated` runs it until it has moved itself and stops in `board_init_r`. Both load
`SYMBOLS` through `fw-symbols`, at the link address and again where the firmware
runs once it has moved (`gd->reloc_off`).

### The device tree

QEMU generates the device tree of an arm64 or riscv64 guest, and in a `uboot` boot
the firmware hands it on. `kbuildlab dt` keeps each stage as source and blob in the
tree's data directory, under `dt/<boot>/`: `machine` (as QEMU holds it for this
tree's run), `firmware` (as U-Boot holds it when it starts the kernel, read from
the guest's memory), `custom` (the tree's own) and `booted` (what the kernel was
handed on the last boot with `custom`).

```
kbuildlab dt [TREE] [--stage S] [--source|--json]   what is in force, where each stage is, what it describes
kbuildlab dt edit [TREE]                 edit the tree's own source (made from the base the first time), build, attach
kbuildlab dt apply [TREE] [FILE]         the same for a source, a blob or an overlay
kbuildlab dt rebase [TREE] [FILE]        write it again onto the machine it asks for, keeping what is its own
kbuildlab dt diff [TREE] [A [B]]         two stages or blobs, property by property
kbuildlab dt detach|reset|probe|check [TREE]
```

A `uboot` boot puts the attached blob on the boot partition; the firmware loads it
to `UBOOT_FDTADDR` and uses it there. A direct boot passes it to QEMU, and is
refused where QEMU would not hand it on as it is (arm64 QEMU writes `/memory`
itself). `run --dtb FILE` and `--no-dtb` decide for one run.

The tree's own source is the whole tree: `custom.dts` in the data directory, or
`DT_DIR/BOOT.dts` where `tree.conf` states `DT_DIR`. What you write belongs in
your workspace; what is built from it stays in the data directory.

The tree, the machine and what is loaded into it agree, or nothing boots. The
machine takes the size of its memory and the number of its CPUs from the tree:
`dt apply` reads them, asks QEMU and the firmware for the tree they hand on for
that machine, and holds the tree's own against it; while that tree is attached,
`run` starts QEMU so. Whatever else the two state differently is hardware QEMU has
no machine for, and is refused. A tree of its own adds to `/chosen`, `/aliases`
and `/reserved-memory`, and makes memory reservations; for a kernel that reads no
`iommu-map` it may also say a PCI host's map again as the `iommus` that kernel
reads (only a map one to one onto IOMMUs of one cell says the same). It is
refused where it sets aside memory the machine lacks or that is taken already (by
another region, or by the kernel, the initramfs and the tree itself where the
firmware loads them), or writes `/reserved-memory` in a form the kernel passes
over.

Another number of CPUs is another machine throughout: QEMU numbers its phandles
anew and describes its interrupt controller and CPU map otherwise, so a tree
written on the old one no longer agrees. `dt rebase` writes it again onto the
machine it asks for (or onto one that `tree.conf`, QEMU or the firmware changed):
the hardware is taken from that machine, what is the tree's own is carried over,
and the text as you wrote it is kept beside the source with a `~`. It refuses a
tree that changed a device or a CPU's own description, or that states memory
where that machine has none.

A run also refuses whatever would make the kernel see a tree other than the one
attached: a source edited since its build, a `--mem`, `--smp` or `--bios` that
makes this run's machine or firmware another than the tree and `tree.conf` state,
a blob that does not read back from the boot partition, a loader that rewrites it.
The last is found in the guest's memory as the kernel starts, and stops the guest;
additions to `/chosen`, memory reservations and the random seeds are the loader's
to make. `dt check` says the same without booting.

While a guest of the tree runs, `dt check` also holds what its kernel recognises
against the tree: the tree the kernel holds, its CPUs, its System RAM and what its
memblock sets aside, each beside what the tree states and what QEMU runs. The
kernel is read from outside, through QEMU's monitor and the tree's `vmlinux`, so
nothing runs in the guest and nothing stops it; that takes python's drgn and a
run without `--kaslr`. A guest started on another tree than the one now in force
is named and passed over.

A `no-map` region in `/reserved-memory` is how memory gets a hole: the machine
keeps its RAM and the kernel leaves the range out. memblock then shows the range
as `NOMAP` between two ranges of memory (7.4-rc2, 6.18), or drops it (4.6), and
`/proc/iomem` has System RAM on either side. Two memory nodes are another matter:
QEMU's `virt` makes them only as NUMA nodes.

## The tree.conf

`init` and `add` write it from `templates/`. It states what the tree is (`ARCH`,
`VERSION`, `UPSTREAM`, `SRC`, the absolute path of the kernel source, and `NAME`,
which tells it from trees of the same version; Trees)
and the facts the commands consume: `QEMU_BIN`, `MACHINE`, `CPU`, `CONSOLE`,
`KERNEL_IMAGE_REL`, `GDB_PORT`, `QMP_PORT`, and where they apply `BOOT`, `INITRD`,
`PERSIST`, `EMULATE`, `CPU_PAGING`, the firmware paths (`BOOTDISK`,
`OVMF_CODE`/`OVMF_VARS`, `UEFI_ENTRY`; unstated, the OVMF is the one QEMU's firmware
descriptors name for the machine) and the run defaults `MEM`, `SMP`, `KASLR`,
`SSH_PORT`. `GDB` names the gdb to use instead of the first that works;
`CMDLINE_EXTRA` adds kernel command-line words in every boot mode; `GDB_BIND` is
the gdbstub's address, default `127.0.0.1`, because a gdbstub is an
unauthenticated read/write channel into guest memory.

A path is absolute, `~/`-relative, or relative to the tree's data directory.
`CPU_PAGING` sets paging as CPU features without a rebuild (`"la57=off"` pins x86
to 4-level, `"sv48=off,sv57=off"` pins riscv to Sv39). `MEM` and `SMP` go to
qemu's `-m` and `-smp` as written. A u-boot boot loads the image where
`UBOOT_LOADADDR`/`UBOOT_RDADDR` say; only QEMU's `virt` machine has defaults
(arm64 at 1 GiB, riscv64 above u-boot at 2 GiB), and there an address outside the
guest's RAM is refused. Another machine states both, and `RAM_BASE` (hex) for the
same check. `UBOOT_FDTADDR`, where the firmware puts an attached device tree, is
always stated and is held against the kernel, the initramfs and the RAM. `DT_DIR`
is where the tree's own device tree sources are kept. A UEFI boot needs
`UEFI_ENTRY`, the image base the EFI stub chooses;
it is measured, not assumed.

`run` passes `-nodefaults` and states every device itself. `STORAGE` is the bus of
every disk it attaches: `virtio` (the default), `nvme` (one controller, a namespace
per disk) or `emmc` (an eMMC for the system or boot disk, an SD card for `/persist`
whose size QEMU wants a power of two, each behind a PCI SD host on a PCIe root
port). `ROOT=disk` boots a GPT system disk instead of an initramfs, as a device
does. `SYSDISK` (default `disk/system.img`) is made when absent: partition 1 FAT32
of `BOOTPART_SIZE`, partition 2 a copy of the ext4 image `ROOTFS_IMAGE`, mounted by
`root=PARTUUID=`. Every run writes the kernel and its `boot.scr` or `grub.cfg` into
partition 1, and on a UEFI boot `EFI_LOADER` (a GRUB whose embedded config loads
`/grub.cfg`) as `/EFI/BOOT/BOOTX64.EFI`. A disk another run holds boots as a
throwaway copy; `run --reset-sysdisk` makes it again. A desktop or server x86_64 is
`BOOT=uefi STORAGE=nvme ROOT=disk`, an embedded arm64 or riscv64 board
`BOOT=uboot STORAGE=emmc ROOT=disk` (U-Boot built for MMC over PCI). `NIC_DEVICE`
replaces the primary NIC's device type, `LAN_NICS` adds NICs on one private segment
inside the guest (XDP and RDMA between its own ports), `PCIE_DEVICES`, `IOMMU` and
`EXT_MODULES` are the driver lab above, and `QEMU_ARGS` goes to qemu after
kbuildlab's own arguments and before `-- ARGS` (a `-append` in it joins the kernel's
command line instead). QEMU's eMMC refuses some sizes a firmware boot disk has, so
under `STORAGE=emmc` the copy of the boot disk a run makes for itself grows to the
next power of two; a disk the tree keeps is not resized. `DRIVERS` is `guest` (the
default) or `all`, the device drivers the tree builds (Device drivers).

**Grammar.** `KEY`, optional blanks, `=`, optional blanks, the value; the first
line for a key wins; a value that opens with `"` runs to the next `"`, any other
ends at the first `#` with trailing blanks dropped. `kbl_tree_get` in
`lib/common.sh` is the reference, `lib/treeinfo.py` and `lib/index/clangd.py` read it
the same way, and `tests/tree-conf.py` checks them against `tests/tree-conf-vectors.json`.

Every `GDBTOOLS_*` line is handed to gdb verbatim and wins over what `attach`
states, except `GDBTOOLS_ENTRY_PA`, which describes the tree's DEFAULT boot mode:
it applies only when that is what the port runs, and x86 KASLR takes it back.

Per-machine settings stay out of the repo: `~/.config/kbuildlab/workspace` (from
`init --workspace`, overridden by `$KBL_WORKSPACE`) and `KBL_*` variables
(`KBL_CONTAINER`, `KBL_IMAGE`, `KBL_JOBS`, `KBL_GDB`, ...) in a file your shell
sources, such as `~/.config/kbuildlab/env`. That file is for settings, not
secrets: the shell exports them to every program it starts. `sync` clones with `--depth 1` unless `KBL_FULL_HISTORY=1`, borrowing from
`KBL_MIRROR` when one is named.

## The debuggability preset

`presets/` holds a kernel configuration for one purpose: seeing as much as the
kernel can be made to show. It is split three ways because a naive
shared/per-arch split fails on a specific class of option.

| file | what it holds |
| --- | --- |
| `common.config` | what all three architectures can set identically |
| `arch/<arch>.config` | what looks shared but is not, plus each architecture's own |
| `soft/*.config`, `arch/<arch>.soft.config` | simulated devices, emulated controllers' drivers, and what traces them -- applied softly |
| `storage/<bus>.config` | the drivers a root file system on the tree's `STORAGE` bus needs built in -- hard |
| `verify.sh` | reads the built `.config` back and fails on anything that did not survive |

When a tree tracks `UPSTREAM=mainline`, `arch/<arch>-mainline.config` stands in
for `arch/<arch>.config` where mainline has moved past the pinned release
(riscv64 ships one).

The soft half is applied after the rest by `lib/softconfig.py` and never moves an
answer the `.config` already has: a line that would build in a module subsystem is
taken as a module or left off, and a line for a symbol a kernel lacks or has
promptless is skipped. So one list serves every kernel version and arch defconfig,
and what each tree got is printed (on, lowered, as a module, or off for a missing
dependency). A kernel older than the one `common.config` was verified against takes
the hard half softly too, which is how v4.6 shares the presets.

Every line was checked against the 6.12 source. Promptless symbols are
deliberately absent: `make olddefconfig` recomputes them from their selecters, so
a hand-written line for one is discarded. `verify.sh` exists because a fragment
whose `depends on` is unmet is dropped silently, the build succeeds, and the
feature is missing at runtime; `kbuildlab config --preset` runs the check and
fails loudly instead. A line the kernel offers only with the other compiler (its
`depends on` requires `CC_IS_GCC` or `CC_IS_CLANG`) is reported as `COMPILER` and
fails nothing: under clang that is `DEBUG_SECTION_MISMATCH` and `READABLE_ASM`.

### What it buys

- **Debug information kept whole.** DWARF5 with `-g3` macro definitions, not reduced, split or compressed.
  `CONFIG_DEBUG_INFO_REDUCED` adds `-fno-var-tracking`, the direct cause of
  `<optimized out>` on locals that were otherwise recoverable.
- **Symbols kept whole.** `KALLSYMS_ALL`, no `STRIP_ASM_SYMS`, no
  `TRIM_UNUSED_KSYMS`, a linker map, and BTF for drgn, bpftrace and CO-RE.
- **Tracing.** ftrace and function_graph with return values, the latency tracers,
  histogram and synthetic events, kprobes and uprobes with BTF-named arguments,
  blktrace, perf — enough for trace-cmd, kernelshark, bpftrace, uftrace and
  `perf trace`.
- **eBPF and XDP.** Syscall, JIT, LSM, BTF, and the attach points the tooling
  expects.
- **The early memory map.** `PTDUMP_DEBUGFS` exports every kernel mapping with its
  permissions — `/sys/kernel/debug/kernel_page_tables` on arm64 and riscv, a
  `page_tables/` directory (`kernel`, `current_kernel`, `current_user`, `efi`) on
  x86. `DEBUG_WX` warns on a W+X mapping, `DEBUG_VIRTUAL` catches `__pa()` on an
  address outside the linear map, `MEMTEST` reports bad ranges. `ARCH_KEEP_MEMBLOCK`
  is deliberately *not* set (promptless; on x86_64 only `INTEL_TDX_HOST` selects
  it), but the arrays are live before `mem_init()` and gdbtools' `kmemblock` reads
  them there. memblock's own commentary is boot-parameter, not config
  (`memblock=debug`, `early_ioremap_debug`, `mminit_loglevel=4` via `CMDLINE_EXTRA`).
  v4.6 restricts `DEBUG_WX`/`DEBUG_VIRTUAL` to x86; its `ARM64_PTDUMP` equivalent is
  in `arch/arm64.soft.config`.
- **Devices without the hardware.** `soft/simulators.config` turns on what the
  kernel can stand in for (`IRQ_SIM`, IIO, null_blk, scsi_debug, netdevsim,
  wireless/Bluetooth/NFC, V4L2/CEC/DVB test devices, virtual KMS, dummy sound and
  USB, uinput/uhid, a virtual TPM, ...); scsi_debug is a module, since built in it
  attaches a fake SCSI disk at boot. `soft/emulated.config` builds the drivers for
  what `run --emulate` emulates, so real drivers probe real controller models.
- **Networks and buses to experiment on.** `soft/network.config` adds AF_XDP, the BPF
  classifier and action with clsact, veth, and the RDMA core with Soft-RoCE (rxe)
  and Soft-iWARP (siw), which run verbs over any Ethernet port (QEMU has no
  InfiniBand adapter). `soft/embedded.config` adds the user-space ends of the
  embedded buses (i2c-dev, spidev, the GPIO character device, CAN raw, BCM, gateway,
  ISO-TP and J1939), bit-banged I2C and SPI over GPIO, and drivers of common I2C and
  SPI peripherals (LM75/TMP105, TMP421, EMC1413, AT24, DS1307/DS1338, PCA953x,
  DPS310, SPI NOR).
- **The root disk.** `kbuildlab config --preset` merges `storage/<bus>.config` for
  the tree's `STORAGE` (`virtio`, `nvme`, `emmc`) as a hard fragment, because the
  driver of the disk holding the root file system cannot be a module.
- **Seeing them work.** `soft/observability.config` adds `DYNAMIC_DEBUG`,
  `GENERIC_IRQ_DEBUGFS`, `SCHEDSTATS` (for `perf sched`), usbmon, the drop monitor,
  pktgen, mac80211 trace events, and the debugfs views of block, NVMe, SCSI, V4L2
  and ALSA.

### What it does not

6.12 offers only `-O2` or `-Os`, no `-O0`/`-Og`. At `-O2`, even with everything
above:

- a local whose lifetime has ended has had its register reused, so gdb saying
  `<optimized out>` there is accurate rather than a defect;
- `static inline` in headers is gone from `nm`, kallsyms, ftrace and BTF,
  surviving only as `DW_TAG_inlined_subroutine` in DWARF;
- `.isra.N` clones survive — no flag the kernel offers removes them;
- hand-written assembly entry paths keep no frame-pointer discipline, so a
  backtrace ends at the kernel entry boundary.

Self-tests and profilers are off on purpose (`FTRACE_STARTUP_TEST` and
`RING_BUFFER_STARTUP_TEST` would run on every boot): the capability is present and
idle, not every diagnostic armed.

### Architecture differences that are not preferences

- **riscv64 has no *in-guest* hardware breakpoints** (`HAVE_HW_BREAKPOINT` is
  absent), so in-guest `perf record -e mem:...` and ptrace watchpoints are
  refused. Debugging over the QEMU gdbstub is unaffected: QEMU enforces `watch`
  (and gdbtools' `kw`) in the emulator.
- **riscv64 ftrace and preemption are mutually exclusive** — `HAVE_FUNCTION_TRACER`
  is selected `if !XIP_KERNEL && !PREEMPTION`, and Kconfig does not warn, it simply
  stops offering it.
- **arm64 and riscv64 have no `DYNAMIC_FTRACE_WITH_REGS`**, so `FPROBE`,
  `KPROBES_ON_FTRACE` and BPF `kprobe_multi` are unreachable on both.
- **arm64 loses BPF trampolines under CFI** — `DYNAMIC_FTRACE_WITH_DIRECT_CALLS`
  sits behind `DYNAMIC_FTRACE_WITH_CALL_OPS` behind `!CFI_CLANG`.

Each arch fragment states these where you will read them.

## Containers

`containers/Containerfile` is plain OCI with no builder extensions, so **docker,
podman, buildah and nerdctl all read it unchanged**; `Dockerfile` beside it is a
symlink for tools that look for that name first. `kbuildlab` picks a runtime in
the order podman, docker, nerdctl (buildah reads the `Containerfile` but cannot
run a guest, so it is not auto-selected), or takes `$KBL_CONTAINER`, which wins.
podman comes first because rootless podman needs no daemon.

`kbuildlab image` builds the default Ubuntu 26.04 image. `kbuildlab image legacy`
builds an Ubuntu 24.04 image (`containers/Containerfile.legacy`, gcc-9 through
gcc-13, aarch64 cross only) — **no tree here uses it**, but it is the answer for
building a 2016 kernel with an era-appropriate compiler. `containers/Containerfile.legacy-gcc6`
(Debian 9, gcc-6.3) goes back further; `kbuildlab image` does not build it, and it
has no python3, so a tree on it needs `KBL_CLANGD=0 KBL_TAGS_VIEW=0` for `tags`.

Each image carries several compiler generations: 14, 15 and 16 in the default
image (with aarch64 and riscv64 cross compilers), 9 through 13 in the legacy one
(aarch64 only). A tree names the one it builds with, in its own `tree.conf`:

```
IMAGE=kbuildlab-legacy:latest   # which image; unset means the default one
GCC=16                          # which compiler in it; unset means the image's own gcc
LLVM=1                          # clang, ld.lld and the llvm binutils instead of gcc
HOSTCC_FLAGS=-fcommon           # appended to HOSTCC only; usually unset
KCFLAGS=-fvar-tracking-assignments   # appended after the kernel's own CFLAGS
```

`LLVM=1` (or `init`/`add --llvm`) builds the tree with the default image's clang
21, as kbuild's own `LLVM=1` does; `LLVM=-21` names the versioned tools and
`LLVM=/usr/lib/llvm-21/bin/` the ones in a directory. It
excludes `GCC=`, and switching it changes the compiler, so the next build starts
from scratch. An image built before the `Containerfile` installed `lld` has clang
but no `ld.lld`; `config` and `build` stop and say so until `kbuildlab image`
builds it anew.

"The newest toolchain" is not one answer across these trees: gcc-10 turned
`-fno-common` on by default and a pre-5.6 kernel's host tools then collide at link;
mainline tracks compiler trunk, a stable series was validated against what shipped
with it. So the compiler belongs to the tree, is found by building, and `kbuildlab
build` reports which it used. The unversioned `gcc` in the default image is **15**;
**16** is installed but is a dated development snapshot (`16-2026MMDD`), so opting
into it is deliberate.

- `HOSTCC_FLAGS` is appended to `HOSTCC` (not set as `HOSTCFLAGS`, which would
  replace the kernel's own flags) and reaches host tools only. That is how **v4.6
  builds on gcc-16 with `HOSTCC_FLAGS=-fcommon`**, with the kernel's own code
  generation identical to its gcc-9 unaided build.
- `KCFLAGS` is appended after everything the kernel's Makefile set, so it wins —
  the way to undo a flag the kernel hard-codes without editing it; keep it to
  debug-information flags. kbuildlab also adds a few automatically: `-g3` when
  `CONFIG_DEBUG_INFO=y` is set (unless `KCFLAGS` already sets another `-g*`
  level, so gdb gets DWARF macro definitions; under clang every `-g3` brings
  `-fdebug-macro`, without which clang writes none), `-fvar-tracking-assignments` to a kernel that
  turns it off (v4.6, so optimised locals stay printable; gcc only, since clang
  refuses the option), `-fno-PIE`
  to one that never turns PIE off (whose arm64 modules otherwise fail to build),
  and the `make-cmd` `$(pound)` fix so a make-4.2-era kernel builds incrementally
  under make 4.3+.

| tree | builds with | note |
| --- | --- | --- |
| `mainline-*`, `v6.18-*` | gcc-16 | nothing found |
| `v4.6-arm64` | gcc-16 + `HOSTCC_FLAGS=-fcommon` | gcc-9 unaided; host tools only |

Only the compiler is versioned: `CROSS_COMPILE` still supplies `ld`, `as` and
`objcopy` (one version per target), and `HOSTCC` moves with `CC` so the host tools
that parse the kernel's output are not a generation apart from it.

`kbuildlab containers` (`containers status`) reports what the runtime holds and
the four ways an Ubuntu container can collide with the host, each checked rather
than assumed:

- **The environment.** The image is asked what it actually receives, and any
  build-steering variable seen inside (`CC`, `CFLAGS`, `MAKEFLAGS`,
  `CROSS_COMPILE`, ...) means the runtime is leaking the host environment.
  Expected answer: *clean*.
- **The toolchain.** Each tree's recorded `CONFIG_CC_VERSION_TEXT` is compared
  against the compiler that would build it now — per tree, since a tree names its
  own image and version. A mismatch is `MIXED` (wants `make mrproper`); a missing
  compiler is `NO CC`, a missing image `MISSING`, and a tree older than 4.19 (no
  `CONFIG_CC_VERSION_TEXT`) `unchecked`. The `Containerfile`'s own `gcc` default is
  checked too and reported `STALE` if it was edited without a rebuild.
- **The mount.** A build sees the tree's source and data directory read-write and
  its `tree.conf` directory and this repository read-only, each at the path it
  resolves to and at the spelling it was given; a read-write one inside `/usr`,
  `/etc`, `/var` or another system directory is refused. Each tree's source and
  data directory are put through that check here, and searched for root-owned
  files (the mark of a rootful run).
- **The host's own config.** `/etc/containers` is checked for unmerged `.pacnew`
  files, rootless podman for its `subuid`/`subgid` ranges.

`kbuildlab containers clean` removes the stopped containers made from kbuildlab's
images and nothing else; `--images` also drops the images kbuildlab built;
`--dangling` additionally removes every untagged image on the host (not only
kbuildlab's). Nothing here prunes the runtime wholesale.

## Layout

```
bin/kbuildlab          globals, usage and dispatch
lib/common.sh          shared helpers: paths, tree resolution, run state, output
lib/registry.sh        trees, inspect, add, get/set/unset, edit, mv, rm, prune
                       (lib/treeinfo.py reads what they report)
lib/build.sh           the build container and its toolchain; sync, config, build,
                       module staging (lib/softconfig.py applies the soft preset)
lib/lab.sh             init and the lab/ records
lib/tags.sh            tags: ctags, cscope, gtags and the clangd index
lib/update.sh          update
lib/drivers.sh         drivers: what lib/drivers.py decides from Kconfig and the
                       Makefiles, and lib/drvlive.py measures in a booted guest
                       (lib/guestpty.py drives its console)
lib/firmware.sh        firmware: the global one and a tree's own
lib/dt.sh              dt (lib/fdt.py reads and writes blobs, lib/dtcap.py copies one
                       out of a guest's memory, lib/live.py reads a running kernel
                       through the monitor, lib/gdb-firmware.py follows a firmware in gdb)
lib/host.sh            doctor, image, containers
lib/run-qemu.sh        run; run-gdb.sh, run-drgn.sh and resume.sh are attach, drgn
                       and resume, each a program of its own (lib/qmp.py talks QMP)
lib/cli.py             every command's options, for --help and Tab completion
lib/index/             the indexers: clangd.py, the tag view, the build readers
boards/                the real SoC machine models run --board boots, one file each
presets/firmware/      the global firmware of each architecture, and its fragments
completions/           the bash and zsh completions install.sh puts in place
tests/                 tree.conf grammar, cli.py against the parsers, the tag view, build outputs,
                       drivers.py against a made-up tree and the kernel's own kconfig,
                       fdt.py against fdtget and damaged blobs, the refusals of dt and
                       firmware, what rm and prune delete and how a gone source is
                       reported, guest.py, which boots a tree and runs commands in it,
                       dt-guest.py, which holds a booted kernel's memory and CPUs to
                       its tree from inside the guest and from outside,
                       and style.py, which holds a checkout to its formatters and to
                       English
```

## Dependencies

Required (see Install for versions): a container runtime, `qemu-system-<arch>`,
and a gdb that can debug the target -- a cross gdb, `gdb-multiarch`, or a host gdb
built `--enable-targets=all`. A candidate whose own Python layer does not start is
skipped with gdb's reason; `GDB` in `tree.conf` or `$KBL_GDB` names one outright.

Optional: [gdbtools](https://github.com/yugeun-song/gdbtools), which makes symbols
resolve before the MMU is on; `kbuildlab attach` finds it if it is installed and
says so if it is not. `clangd` and `python3` on the host, for the clangd index;
absent, `kbuildlab tags` says so and builds the other three. `sgdisk`, `sfdisk` and
mtools, for a `ROOT=disk` guest. `dtc`, for `kbuildlab dt`; python's `drgn`, for
`kbuildlab drgn` and for what `dt check` reads from a running guest.

To work on kbuildlab: `shfmt` lays out the shell and `ruff` the Python, by
`.editorconfig` and `ruff.toml`. `shfmt -w .` and `ruff format .` format a
checkout. `ty.toml` tells the `ty` type checker, and so an editor, where the
modules are (`lib/`, `lib/index/`) and which exist only inside a debugger.
`tests/style.py` fails while a formatter would change a file, `ty` reports
anything, or a tracked file or commit message is not in English.

Nothing is installed for you, and no system setting is changed.
