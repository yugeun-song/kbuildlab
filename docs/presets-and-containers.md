# Presets and containers

## The debuggability preset

`presets/` holds a kernel configuration designed to expose as much runtime and
debug information as the kernel can produce. The preset is split into separate
layers because a simple shared/per-arch split fails on architecture-specific
and soft options.

| File | Purpose |
| --- | --- |
| `common.config` | Options all three architectures can set identically |
| `arch/<arch>.config` | Options that look shared but differ per architecture, plus arch-specific options |
| `soft/*.config`, `arch/<arch>.soft.config` | Simulated devices, emulated controller drivers, and their tracers (applied softly) |
| `storage/<bus>.config` | Drivers required built-in for a root filesystem on `STORAGE` (applied hard) |
| `verify.sh` | Reads `.config` back and fails if any hard option did not survive |

When a tree tracks `UPSTREAM=mainline`, `arch/<arch>-mainline.config` replaces
`arch/<arch>.config` where mainline has diverged from the pinned release
(riscv64 ships one).

`lib/softconfig.py` applies the soft layer after the hard layer without
overwriting answers already present in `.config`. A line that would force a
modular subsystem to be built in is lowered to a module or left off, and a line
for a missing or promptless symbol is skipped. One soft list therefore works
across every kernel version and arch defconfig, and `config` prints the outcome
of each symbol (enabled, lowered, modular, or off due to a missing dependency).
Kernels older than the release `common.config` was verified against apply the
hard layer softly as well, which lets v4.6 share the same presets.

Every hard line was verified against Linux 6.12. Promptless symbols are omitted
intentionally because `make olddefconfig` recomputes them from their selectors
and discards manual settings. `verify.sh` catches options whose `depends on`
clauses are unmet (which kbuild otherwise drops silently, leaving the feature
absent at runtime), making `kbuildlab config --preset` fail loudly. Options
that require the other compiler (`CC_IS_GCC` vs `CC_IS_CLANG`) are reported as
`COMPILER` and do not fail verification; under clang, those are
`DEBUG_SECTION_MISMATCH` and `READABLE_ASM`.

### What it buys

- **Complete debug information.** DWARF5 with `-g3` macro definitions, without
  reduction, splitting, or compression. `CONFIG_DEBUG_INFO_REDUCED` would add
  `-fno-var-tracking`, which causes `<optimized out>` on recoverable locals.
  Full Clang builds add `-fstandalone-debug` for complete used type definitions.
  Clang versions that support `-fextend-variable-liveness=all` can attempt to
  keep more values available. Test it through `KCFLAGS` on the tree being
  debugged because it can change the generated code and its runtime cost.
- **Complete symbol tables.** `KALLSYMS_ALL`, no `STRIP_ASM_SYMS`, no
  `TRIM_UNUSED_KSYMS`, a linker map, and BTF for `drgn`, `bpftrace`, and CO-RE.
- **Tracing.** `ftrace` and `function_graph` with return values, latency
  tracers, histogram and synthetic events, kprobes and uprobes with BTF-named
  arguments, `blktrace`, and `perf` — supporting `trace-cmd`, `kernelshark`,
  `bpftrace`, `uftrace`, and `perf trace`.
- **eBPF and XDP.** Syscall, JIT, LSM, BTF, and the standard attach points.
- **Early memory map inspection.** `PTDUMP_DEBUGFS` exports every kernel
  mapping and its permissions (`/sys/kernel/debug/kernel_page_tables` on arm64
  and riscv64; a `page_tables/` directory with `kernel`, `current_kernel`,
  `current_user`, and `efi` on x86). `DEBUG_WX` warns on W+X mappings,
  `DEBUG_VIRTUAL` catches `__pa()` outside the linear map, and `MEMTEST` checks
  for bad ranges. `ARCH_KEEP_MEMBLOCK` is omitted (promptless; only
  `INTEL_TDX_HOST` selects it on x86_64), but the memblock arrays remain live
  before `mem_init()`, where gdbtools' `kmemblock` reads them. Memblock logging
  is controlled by boot parameters (`memblock=debug`, `early_ioremap_debug`,
  `mminit_loglevel=4` via `CMDLINE_EXTRA`). Linux 4.6 restricts
  `DEBUG_WX`/`DEBUG_VIRTUAL` to x86; its `ARM64_PTDUMP` equivalent lives in
  `arch/arm64.soft.config`.
- **Virtual and emulated devices.** `soft/simulators.config` enables in-kernel
  simulators (`IRQ_SIM`, IIO, `null_blk`, `scsi_debug`, `netdevsim`,
  wireless/Bluetooth/NFC, V4L2/CEC/DVB test devices, virtual KMS, dummy sound
  and USB, `uinput`/`uhid`, virtual TPM). `scsi_debug` is a module so it does
  not attach a fake SCSI disk at boot automatically. `soft/emulated.config`
  builds drivers for `run --emulate` controllers so real drivers probe real
  emulated hardware.
- **Networking and embedded buses.** `soft/network.config` adds AF_XDP, the BPF
  classifier and action with `clsact`, `veth`, and the RDMA core with Soft-RoCE
  (`rxe`) and Soft-iWARP (`siw`) over Ethernet (QEMU has no InfiniBand
  adapter). `soft/embedded.config` adds userspace interfaces for embedded buses
  (`i2c-dev`, `spidev`, GPIO chardev, CAN raw/BCM/gateway/ISO-TP/J1939),
  bit-banged I2C and SPI over GPIO, and common I2C/SPI peripheral drivers
  (LM75/TMP105, TMP421, EMC1413, AT24, DS1307/DS1338, PCA953x, DPS310, SPI
  NOR).
- **Root disk drivers.** `kbuildlab config --preset` merges
  `storage/<bus>.config` for the tree's `STORAGE` (`virtio`, `nvme`, `emmc`) as
  a hard fragment so the root disk driver is built in.
- **Observability.** `soft/observability.config` enables `DYNAMIC_DEBUG`,
  `GENERIC_IRQ_DEBUGFS`, `SCHEDSTATS` (for `perf sched`), `usbmon`, drop
  monitor, `pktgen`, `mac80211` trace events, and debugfs views for block,
  NVMe, SCSI, V4L2, and ALSA.

### What it does not

The kernel's supported optimization levels are `-O2` and `-Os`. At `-O2`:

- a variable may have no storage location at the current instruction because
  the compiler removed it or reused its register;
- `static inline` functions in headers do not appear in `nm`, kallsyms, ftrace,
  or BTF, surviving only as `DW_TAG_inlined_subroutine` in DWARF;
- `.isra.N` compiler clones remain because the kernel offers no flag to disable
  them;
- hand-written assembly entry paths may have no frame-pointer chain for GDB
  to unwind.

Self-tests and startup profilers (`FTRACE_STARTUP_TEST`,
`RING_BUFFER_STARTUP_TEST`) stay off on purpose so the tracing infrastructure
is available on demand without running checks on every boot.

### Architecture differences that are not preferences

- **riscv64 has no *in-guest* hardware breakpoints** (`HAVE_HW_BREAKPOINT` is
  absent), so in-guest `perf record -e mem:...` and `ptrace` watchpoints are
  refused. QEMU gdbstub debugging is unaffected because QEMU enforces `watch`
  (and gdbtools' `kw`) inside the emulator.
- **riscv64 ftrace and preemption are mutually exclusive.**
  `HAVE_FUNCTION_TRACER` is selected only when `!XIP_KERNEL && !PREEMPTION`,
  and Kconfig silently stops offering ftrace without warning.
- **arm64 and riscv64 lack `DYNAMIC_FTRACE_WITH_REGS`**, making `FPROBE`,
  `KPROBES_ON_FTRACE`, and BPF `kprobe_multi` unavailable on both.
- **arm64 loses BPF trampolines under CFI.**
  `DYNAMIC_FTRACE_WITH_DIRECT_CALLS` depends on `DYNAMIC_FTRACE_WITH_CALL_OPS`,
  which depends on `!CFI_CLANG`.

Each architecture fragment documents these constraints inline.

## Containers

`containers/Containerfile` uses plain OCI instructions with no builder-specific
extensions, so **docker, podman, buildah, and nerdctl** all build it unchanged.
`containers/Dockerfile` is a symlink to `Containerfile` for tools that check
that name first. kbuildlab selects a runtime in the order `podman`, `docker`,
`nerdctl` (skipping `buildah`, which cannot run containers), unless
`$KBL_CONTAINER` overrides the choice. `podman` comes first because rootless
podman requires no daemon.

`kbuildlab image` builds the default Ubuntu 26.04 image. `kbuildlab image
legacy` builds an Ubuntu 24.04 image (`containers/Containerfile.legacy`, gcc-9
through gcc-13, aarch64 cross only) for building 2016-era kernels with older
compilers; no default tree uses it. `containers/Containerfile.legacy-gcc6`
(Debian 9, gcc-6.3) goes further back; `kbuildlab image` does not build it, and
because it lacks `python3`, trees using it need `KBL_CLANGD=0 KBL_TAGS_VIEW=0`
for `tags`.

Each image ships multiple compiler generations: GCC 14, 15, and 16 in the
default image (with aarch64 and riscv64 cross compilers), and GCC 9 through 13
in the legacy image (aarch64 only). Each tree selects its toolchain in
`tree.conf`:

```
IMAGE=kbuildlab-legacy:latest        # container image; unset uses the default image
GCC=16                               # GCC version inside the image; unset uses the image default
LLVM=1                               # clang, ld.lld, and LLVM binutils instead of GCC
HOSTCC_FLAGS=-fcommon                # appended to HOSTCC only; usually unset
KCFLAGS=-fvar-tracking-assignments   # appended after the kernel's own CFLAGS
```

`LLVM=1` (or `init`/`add --llvm`) builds with the default image's clang 21,
matching kbuild's `LLVM=1`. `LLVM=-21` selects versioned tools and
`LLVM=/usr/lib/llvm-21/bin/` selects tools in a directory. `LLVM` is mutually
exclusive with `GCC=`, and switching compilers triggers a full rebuild. An
image built before `lld` was added to `Containerfile` has `clang` without
`ld.lld`; `config` and `build` stop and report this until you rebuild with
`kbuildlab image`.

No single compiler version fits every kernel series. GCC 10 enabled
`-fno-common` by default, causing pre-5.6 host tools to collide at link time.
Mainline tracks compiler trunk, whereas stable series were validated against
older toolchains. The compiler choice therefore belongs to each tree, and
`kbuildlab build` reports which compiler ran. In the default image, unversioned
`gcc` is **15**; **16** is a dated development snapshot (`16-2026MMDD`) that
trees opt into explicitly.

- `HOSTCC_FLAGS` appends flags to `HOSTCC` (unlike `HOSTCFLAGS`, which would
  replace the kernel's flags) and affects host tools only. This allows **v4.6
  to build on gcc-16 with `HOSTCC_FLAGS=-fcommon`** while keeping kernel code
  generation identical to an unaided gcc-9 build.
- `KCFLAGS` appends flags after the kernel's own Makefile flags so it overrides
  hardcoded options without patching the tree; restrict it to debug-info flags.
  kbuildlab also adds a few flags automatically:
  - `-g3` when `CONFIG_DEBUG_INFO=y` is set and `KCFLAGS` sets no other `-g*`
    level (under clang, `-g3` also adds `-fdebug-macro` so clang emits DWARF
    macro definitions);
  - `-fvar-tracking-assignments` on kernels that disable it (v4.6, GCC only,
    since clang rejects the flag);
  - `-fno-PIE` on kernels that never disable PIE (whose arm64 modules otherwise
    fail to build);
  - the `make-cmd` `$(pound)` fix so make-4.2-era kernels build incrementally
    under make 4.3+.

| Tree | Builds with | Note |
| --- | --- | --- |
| `mainline-*`, `v6.18-*` | gcc-16 | no workarounds needed |
| `v4.6-arm64` | gcc-16 + `HOSTCC_FLAGS=-fcommon` | gcc-9 unaided; host tools only |

Only the C compiler is versioned: `CROSS_COMPILE` supplies `ld`, `as`, and
`objcopy` (one version per target), and `HOSTCC` tracks `CC` so host tools stay
in sync with the kernel compiler.

`kbuildlab containers` (`containers status`) inspects the runtime and checks
four ways an Ubuntu container can collide with the host:

- **Environment.** Queries the image directly for leaked build-steering
  variables (`CC`, `CFLAGS`, `MAKEFLAGS`, `CROSS_COMPILE`, etc.). Expected
  result: *clean*.
- **Toolchain.** Compares each tree's `CONFIG_CC_VERSION_TEXT` against the
  compiler that would build it now. Mismatches report `MIXED` (needs `make
  mrproper`), missing compilers `NO CC`, missing images `MISSING`, and pre-4.19
  trees without `CONFIG_CC_VERSION_TEXT` `unchecked`. An edited `Containerfile`
  default `gcc` without a rebuild reports `STALE`.
- **Mounts.** Each build mounts the tree's source and data directory read-write
  and the `tree.conf` directory and kbuildlab repository read-only (at both
  resolved and given paths). Read-write mounts under system directories such as
  `/usr`, `/etc`, or `/var` are refused. `containers status` runs that check
  for every tree and scans for root-owned files left by a rootful run.
- **Host configuration.** Checks `/etc/containers` for unmerged `.pacnew` files
  and rootless podman for `subuid`/`subgid` ranges.

`kbuildlab containers clean` removes stopped containers built from kbuildlab's
images and nothing else. `--images` also removes kbuildlab's images.
`--dangling` additionally removes every untagged image on the host (not only
kbuildlab's). No command prunes the container runtime wholesale.
