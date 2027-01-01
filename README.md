# kbuildlab

Build a Linux kernel in a container, boot it in QEMU, and debug it with gdb or
drgn.

The container pins the build toolchain to a stable base. That keeps your host
environment separate from each kernel's build environment, so a tree rebuilds
cleanly on another machine a year later. Supported targets are **arm64**,
**riscv64**, and **x86_64**.

## Install

```sh
git clone https://github.com/yugeun-song/kbuildlab
kbuildlab/install.sh          # ~/.local/bin/kbuildlab; --system: /usr/local/bin
kbuildlab doctor              # list missing tools and the package that provides each
```

`install.sh` symlinks `kbuildlab` onto `PATH` (`--alias kbl` adds a second
name), installs bash, zsh, and fish completions (`completions/kbuildlab.bash`,
`completions/_kbuildlab`, `completions/kbuildlab.fish`), and records the
checkout path in `~/.config/kbuildlab/root` so editors started without that
`PATH` still find kbuildlab.

When run as a regular user, `--system` invokes `sudo` (or `doas`/`run0`;
`--sudo CMD` selects another) only to place links under `/usr/local`, while
recording the checkout as your user. Other users can follow those links only if
they can traverse the checkout directory. zsh loads user completions from
`~/.local/share/zsh/site-functions` once that directory is on `$fpath`, and
`install.sh` prints the required line when `$fpath` lacks it. `install.sh`
never edits shell startup files and never installs packages; `kbuildlab doctor`
prints the install command for Arch, Debian/Ubuntu, Fedora/RHEL, Void, and
openSUSE.

**Assumed host tools:** Linux with `/proc`, bash 4.4, GNU coreutils, Python
3.12, git, one of podman/docker/nerdctl, QEMU for each target (8.0 for
riscv64's paging properties, 8.2 for every emulated device), and a gdb
with working Python support. If any requirement is missing, kbuildlab stops and
names the missing tool.

## Use

```sh
kbuildlab init --workspace ~/kernels               # rootfs, firmware, and restores, recorded once
kbuildlab init ~/kernels/v7.3-arm64 --arch arm64   # register a tree (--version defaults to linux-7.3.y; prints ID)
kbuildlab image                                    # build the container image once

kbuildlab sync   2349                              # fetch kernel source (2349 is an ID prefix)
kbuildlab config 2349                              # nearest verified debuggability preset
kbuildlab build  2349
kbuildlab run    2349                              # boot, frozen at the reset vector
kbuildlab attach 2349                              # attach gdb in another terminal
kbuildlab drgn   2349                              # attach drgn once the guest has booted
```

`kbuildlab update [TREE...|--all]` runs a full pass over existing trees. With
no options, `update` performs each stage in order:

1. Checks what each tree needs and syncs its source (fast-forwarding a tracked
   branch, never moving a pinned tag).
2. Keeps your managed `.config` via `olddefconfig`, or makes it again, with your
   fragments, when the presets ask for other settings than it was made of. Verifies
   its requested options before building.
3. Rebuilds the kernel and modules incrementally.
4. Boots each unverified build (including builds made by `kbuildlab build`) on
   the machines its drivers were scanned on, several trees at once (`BOOT`; see
   [Device drivers](docs/run-and-debug.md#device-drivers)).
5. Refreshes `ctags`, `cscope`, `gtags`, `clangd`'s database and index, and
   `kmx`.

Pass `--no-tags`, `--no-clangd`, or `--no-warm` to skip indexing stages, or
`--fresh` to rebuild indexes from scratch. Each tree runs independently, and a
summary table at the end reports every stage (`!` means passed with warnings
shown above).

`update` fetches every tree in the background at startup, skipping pinned tags
already present locally. A failed fetch is retried after the other trees; if
the retry also fails, `update` builds the tree as currently checked out (`SYNC`
fails and `update` exits 1).

When a tree is already built and indexed at its newest commit and nothing has
changed (sources, `.config`, `tree.conf`, container image, `EXT_MODULES`,
kbuildlab, `clangd`, or `kmx`), `update` skips that tree and marks it `=`. The
data directory stores separate fingerprints for the build, the boot check and
each index (`tags`, `clangd`, `kmx`), so upgrading `clangd` or `kmx` rebuilds
only its own index. An edit to kbuildlab itself repeats only the stages that
read the edited file: one to the guest launcher or to a board repeats the boot
check, and one to a debugger script nothing. `clangd` indexes warm last, one
tree after another on all cores.

Firmware for the selected trees updates first (once per firmware) and is
skipped when its source and settings still match the built image. Finally, any
tree that uses `kbuildlab dt` re-queries its device trees when the machine,
firmware, or QEMU changed and runs `dt check` (`DT`).

Every step uses all available CPU cores by default. `make` and `ctags` use
`KBL_JOBS` (all cores when unset). Build readers, `clangd`, and `kmx` also use
all cores, except that `clangd` scales down when free memory is tight
(`KBL_CLANGD_JOBS` and `KBL_KMX_JOBS` cap them). Because `cscope` and `gtags`
are single-threaded, each runs as one process alongside `ctags`. Kernels build
one at a time on all cores, while the boots and then the indexing run up to half
the core count of trees concurrently whenever memory is free. Each tree's log
prints as a whole when that tree finishes. Writing commands clean up every
process and container they started, even when interrupted.

All stages work incrementally first and discard only what no longer fits:

| Condition | What kbuildlab discards |
| --- | --- |
| Machine lost power, or the build was killed, while objects were being written | Objects, archives, and modules that are empty, filled with zeros, or cut short, before `make` takes them for finished. |
| Build succeeded | Stale objects and modules no longer built (disabled symbols or dropped files). Requires a thin `vmlinux.a`; older trees keep them. |
| Incremental build failed after source moved since last good build | Generated files named by the error while progress continues, then recorded outputs in failing directories, then `make mrproper` (`.config` and indexes kept). Tracked files are never touched. Failures at the last good commit, and steps killed because memory ran out, fail immediately and discard nothing. |
| Compiler or architecture changed | The whole build, because kbuild does not track them. |
| Build image changed | All indexes for that tree. |
| `cscope` or `gtags` failed | That index (retried once), then the whole preprocessed view. |
| `clangd` database generation failed | The tree's `clangd` cache, keeping content-keyed `clangd` shards. |
| `kmx` | Updates per file, or rebuilds on large changes or architecture changes (`kmx refresh`). |

`build --fresh` forces a clean build, and a failed clean build leaves no kernel
binary. Writing commands (`sync`, `config`, `build`, `tags`, `update`, `image`,
`rm`, `mv`, `prune`, plus `drivers scan`, `check`, `guest`, and `all`)
serialize on a lock so concurrent runs wait in order.

Run `kbuildlab help COMMAND` or `COMMAND --help` for full options. Tab
completion covers commands, options, option values, registered trees,
`tree.conf` keys and their values, release presets, Kconfig symbols (`drivers
why`), and live guests. It offers what fits at that point (boards of the tree's
architecture, no option that contradicts one already typed) with a description,
and says what is expected where nothing can be offered (fish shows no such line).
A wrong call is refused at once, with the nearest valid option, before the
command waits for the lock.

## Commands

| Command | Purpose | Details |
| --- | --- | --- |
| `init`, `add`, `ls`/`trees`, `inspect`, `get`/`set`/`unset`, `edit`, `mv`, `rm`, `prune` | Register, inspect, configure, and remove kernel trees | [Trees and configuration](docs/trees-and-config.md) |
| `sync`, `config`, `build`, `update` | Fetch sources, apply presets, build kernels and out-of-tree modules | [Presets and containers](docs/presets-and-containers.md) |
| `tags` | Build `ctags`, `cscope`, `gtags`, `clangd`, and `kmx` indexes | [Indexing](docs/indexing.md) |
| `run`, `attach`, `drgn`, `resume` | Boot QEMU guests and debug with gdb, LLDB, or drgn | [Running and debugging](docs/run-and-debug.md) |
| `bootinfo` | Save the running kernel's device tree or x86 firmware tables | [Boot information](docs/run-and-debug.md#boot-information) |
| `drivers`, `firmware`, `dt` | Trim unused hardware drivers, manage U-Boot firmware, inspect/edit device trees | [Running and debugging](docs/run-and-debug.md) |
| `doctor`, `image`, `containers` | Check host tools, build container images, audit or clean containers | [Presets and containers](docs/presets-and-containers.md) |

## Documentation

- [Trees and configuration](docs/trees-and-config.md): tree registry, moving to
  another release series, `lab/` records, and `tree.conf` reference and grammar.
- [Indexing](docs/indexing.md): preprocessed `ctags`/`cscope`/`gtags` view,
  `clangd` database and editor setup, and `kmx` integration.
- [Running and debugging](docs/run-and-debug.md): `run`, `attach`, `drgn`,
  `resume`, run state, SoC boards, driver trimming, PCIe/IOMMU driver lab,
  firmware, and device trees.
- [Presets and containers](docs/presets-and-containers.md): debuggability
  presets, architecture constraints, container images, and runtime checks.

## Layout

```
bin/kbuildlab             globals, usage, and command dispatch
lib/common.sh             shared helpers: paths, tree resolution, run state, output
lib/cmdline.sh            kernel command line assembly and KASLR option resolution
lib/registry.sh           ls/trees, inspect, add, get/set/unset, edit, mv, rm, prune
                          (lib/treeinfo.py reads reported tree metadata)
lib/build.sh              build container and toolchain; sync, config, build, module staging
                          (lib/preset.py selects and verifies release profiles;
                          lib/as-shim/as keeps the macros of riscv64 kernels readable)
lib/lab.sh                init and lab/ snapshot records
lib/tags.sh               tags: ctags, cscope, gtags, clangd, and kmx
lib/update.sh             update orchestration
lib/drivers.sh            driver trimming (lib/drivers.py reads Kconfig/Makefiles;
                          lib/drvlive.py scans booted guests; lib/guestpty.py drives console)
lib/firmware.sh           global and per-tree firmware builds; GRUB EFI loader creation
lib/dt.sh                 device trees and bootinfo (lib/fdt.py parses blobs; lib/dtcap.py captures from guest;
                          lib/live.py reads live kernels via QMP; lib/gdb-firmware.py follows firmware)
lib/host.sh               doctor, image, containers
lib/run-qemu.sh           run launcher (lib/qemufw.py finds OVMF descriptors;
                          lib/winsize.py forwards terminal resizes over virtio-serial)
lib/run-gdb.sh            attach for gdb and LLDB (lib/pwndbg-lldb-attach.py drives pwndbg-lldb;
                          lib/gdb-symbols.py writes the riscv64 symbols gdb reads;
                          lib/gdb-kernel-scripts.py loads the kernel's lx-* commands;
                          lib/gdb-module-symbols.py follows the modules the guest loads;
                          lib/gdb-inferior.py attaches a board's second CPU cluster)
lib/run-drgn.sh           drgn launcher (lib/qmp.py talks QMP;
                          lib/findkernel.py finds a kernel in the guest's memory, and
                          lib/drgn-kernel.py tells drgn about it;
                          lib/drgn-riscv64.py translates riscv64 addresses)
lib/resume.sh             resume paused guests over QMP
lib/cli.py                command option definitions for --help and Tab completion
lib/index/                shell drivers and Python analyzers for source indexes and build outputs
boards/                   real SoC machine models for run --board
containers/               OCI Containerfiles for default and legacy build images
presets/                  debuggability presets, editor/clangd configs, and firmware presets
templates/                tree.conf templates for arm64, riscv64, and x86_64
scripts/drgn/ops.py       drgn helper to resolve handler table slots in guest memory
completions/              bash, zsh, and fish completions (kbuildlab.bash, _kbuildlab, kbuildlab.fish)
lab/                      recorded tree configs, fragments, and workspace scripts
tests/                    standalone test scripts covering tree.conf, cli.py, tag view, clangd,
                          build outputs, stamps, drivers.py, fdt.py, dt/firmware refusals,
                          a run's devices (run-devices.py), rm/prune, completions, live guest
                          runs (guest.py, gdb-guest.py, dt-guest.py, subsystems-guest.py), and
                          formatting/English (style.py)
```

Shell scripts compose commands and manage their processes. Python code parses
metadata, formats CLI output, and reads guest data. Keep related code together
by feature, as in `lib/index/`. Shell completion scripts and code loaded by a
debugger have their own entry points. The two `tree.conf` readers share
fixtures in `tests/tree-conf-vectors.json`.

## Dependencies

**Required** (see [Install](#install) for minimum versions): a container
runtime (`podman`, `docker`, or `nerdctl`), `qemu-system-<arch>`, and a gdb
capable of debugging the target (cross gdb, `gdb-multiarch`, or host gdb built
with `--enable-targets=all`). Candidates whose Python layer fails to initialize
are skipped with gdb's error message; set `GDB` in `tree.conf` or `$KBL_GDB` to
pick one explicitly.

**Optional:**

- [gdbtools](https://github.com/yugeun-song/gdbtools): resolves kernel symbols
  before the MMU is enabled (`attach` detects it automatically).
- [linux-kernel-macro-extractor](https://github.com/yugeun-song/linux-kernel-macro-extractor)
  (`kmx`): builds the macro index in `kbuildlab tags` and `kbuildlab kmx`.
- `lldb` and `pwndbg-lldb`: alternative debugger backend for `attach`.
- `clangd` and `python3` on the host: required for the `clangd` index (if
  absent, `tags` warns and builds the other indexes).
- `sgdisk`, `sfdisk`, and `mtools`: required for `ROOT=disk` guests.
- `dtc`: required for `kbuildlab dt`.
- Python `drgn`: required for `kbuildlab drgn` and live kernel checks in `dt
  check`.

**Development:** `shfmt` formats shell scripts and `ruff` formats Python
according to `.editorconfig` and `ruff.toml` (`shfmt -w .` and `ruff format
.`). `ty.toml` configures the `ty` type checker for `lib/` and `lib/index/`.
`python3 -B tests/style.py` fails if formatting differs, `shellcheck` finds an
error, `ty` reports an issue, or a tracked file or commit message contains
non-English letters.

kbuildlab installs no packages and modifies no system settings.

## License

kbuildlab is released under the BSD Zero Clause License (0BSD); see `LICENSE`.
