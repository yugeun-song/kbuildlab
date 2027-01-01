# Presets and containers

## The debuggability preset

The shared, architecture, and device fragments under `presets/` describe
the debuggability features that kbuildlab targets. `releases.json` records
the compatibility adjustments found by running Kconfig for each supported
release and architecture.

| Reference series | Targets |
| --- | --- |
| 4.4, 4.6 (4.6.7), 4.9, 4.14 | x86_64, arm64 |
| 4.19, 5.4, 5.10, 5.15 | x86_64, arm64, riscv64 |
| 6.1, 6.6, 6.12, 6.18, 7.3, 7.4 | x86_64, arm64, riscv64 |

`kbuildlab config TREE` starts from the checked-out kernel's architecture
`defconfig`. It selects the closest available profile using the major and
minor release in the source Makefile. It prefers the same major release and
the older profile when distances tie. `--preset-version RELEASE` selects a
specific profile. The legacy `--preset` flag uses automatic selection.

Use one or more `--fragment PATH` options to set personal options on any
supported profile. Later fragments replace earlier values of the same
symbol. kbuildlab saves the explicit choices for later config runs.
`--reset-fragments` clears them before applying any fragments on the current
command line. Existing per-tree fragments can be passed by path. The
registry and local snapshots serve as storage for those files.

```sh
kbuildlab config TREE --preset-version 6.18 --fragment ./kernel-local.config
kbuildlab config TREE --fragment ./additional-tracing.config
kbuildlab config TREE --reset-fragments
```

kbuildlab runs `olddefconfig` on a staged configuration and compares every
requested value with its result. A missing symbol, a different value, or
an unmet dependency makes the command fail with a nonzero status. The
diagnostic reports the stage, requested and resolved values, and the
definition and dependencies found in the target Kconfig. A failed
configuration keeps the previous `.config` and saved choices.

`build` checks that the active configuration matches the last verified
configuration. `update` keeps that configuration and checks the same requests
after `olddefconfig`, as long as the presets still ask for what it was made of.
When they do not (kbuildlab was updated, or `STORAGE` or `LLVM` of the tree
changed), `update` names the settings that differ and makes the configuration
again as `config` does, with the saved fragments and a release given by
`--preset-version`; `build` warns and goes on. Use `config` to choose a new
profile or change options. Trees created before this policy need an initial
`config` run to record their verified settings.

Profiles record unavailable settings once per tested release and
architecture. For example, 4.6 still enables printk timestamps, ftrace,
and the BPF syscall and JIT. BTF is unavailable in 4.6. The base 4.19
riscv64 profile also lacks the BPF JIT. From 5.4 through 5.15 the profiles
select the legacy debug-info options that let those kernels generate BTF.
For a release between profiles, Kconfig checks the selected profile on the
actual source. A failed value on that source is reported as a failure.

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
  builds drivers for the controllers that `run` attaches, so real drivers probe
  real emulated hardware.
- **Subsystems a `defconfig` leaves off.** `soft/subsystems.config` turns on what
  the table names, none of it a vendor's driver. A soft fragment only fills in what
  the shared and architecture fragments leave open, and `releases.json` leaves out
  what a release cannot take.

  | Subject | What is on |
  | --- | --- |
  | PCI Express | AER and its injector, DPC, EDR, PTM, hotplug (native, ACPI, SHPC), SR-IOV, PRI, PASID, TPH, NPEM, TSM and IDE, peer-to-peer DMA, `pci-stub`, the endpoint framework and its tests |
  | Firmware | APEI, memory failure recovery, ACPI tables at run time, FPDT, the time and alarm device, EFI capsules |
  | CXL and memory | CXL core, regions, features and EDAC; device and file system DAX; memory hotplug, `virtio-mem`, `virtio-pmem` |
  | DMA and IOMMU | the DMA engine's test client, the mapping benchmark, dma-buf heaps, CMA, VFIO (group and cdev), IOMMUFD, `virtio-iommu`; SVA and nested tables of SMMUv3, VT-d and AMD; SMMUv2 |
  | NVMe | multipath, hwmon, zones and protection information, TCP and RDMA at both ends, passthrough and PCI endpoint targets |
  | RDMA | management datagrams, the cgroup, IPoIB, RTRS and RNBD, iSER, SRP, 9P, RDS, SMC over them |
  | vDPA and vhost | `vhost-net`, `vhost-vdpa`, `virtio-vdpa` and the simulators |
  | BPF and scheduling | cgroup BPF, `LWTUNNEL_BPF`, `netkit`, HID-BPF, `/proc/config.gz`; `sched_ext`, core scheduling |

  `tests/subsystems-guest.py TREE` makes each of them do real work in a guest while
  gdb stands on the kernel function that does it. SR-IOV and VFIO on a network card
  need a vendor's driver only to use the card itself; `CONFIG_IGB=m` in the tree's
  fragment (`kbuildlab config --fragment`) adds the one for the `igb` that `run`
  attaches.
- **Networking and embedded buses.** `soft/network.config` adds AF_XDP, the BPF
  classifier and action with `clsact`, `veth`, and the RDMA core with Soft-RoCE
  (`rxe`) and Soft-iWARP (`siw`) over Ethernet (QEMU has no InfiniBand
  adapter). `soft/embedded.config` adds userspace interfaces for embedded buses
  (`i2c-dev`, `spidev`, GPIO chardev, CAN raw/BCM/gateway/ISO-TP/J1939),
  bit-banged I2C and SPI over GPIO, and common I2C/SPI peripheral drivers
  (LM75/TMP105, TMP421, EMC1413, AT24, DS1307/DS1338, PCA953x, DPS310, SPI
  NOR).
- **Root disk drivers.** `kbuildlab config` merges
  `storage/<bus>.config` for the tree's `STORAGE` (`virtio`, `nvme`, `emmc`) as
  a hard fragment so the root disk driver is built in.
- **Observability.** The shared profile includes printk timestamps and
  `DYNAMIC_DEBUG`. The observability fragment adds `GENERIC_IRQ_DEBUGFS`, `SCHEDSTATS` (for `perf sched`), `usbmon`, drop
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
- **Older riscv64 kernels constrain ftrace and preemption.**
  `HAVE_FUNCTION_TRACER` is selected only when `!XIP_KERNEL && !PREEMPTION`,
  on kernels such as 6.12. Profiles for 6.18 and newer allow the kernel's
  preemptible model.
- **arm64 and riscv64 lack `DYNAMIC_FTRACE_WITH_REGS`**, making
  `KPROBES_ON_FTRACE` unavailable on both. `FPROBE` and BPF `kprobe_multi`
  needed it too until Linux 6.14; the profiles for 6.18 and newer turn `FPROBE`
  on for both.
- **riscv64 has histogram triggers (`HIST_TRIGGERS`) only since 6.18.** The
  profiles turn them on from there.
- **arm64 loses BPF trampolines under CFI.**
  `DYNAMIC_FTRACE_WITH_DIRECT_CALLS` depends on `DYNAMIC_FTRACE_WITH_CALL_OPS`,
  which depends on `!CFI_CLANG` (`!CFI` since 6.18).

Each architecture fragment documents these constraints inline.

## Containers

`containers/Containerfile` uses plain OCI instructions with no builder-specific
extensions, so **docker, podman, buildah, and nerdctl** all build it unchanged.
`containers/Dockerfile` is a symlink to `Containerfile` for tools that check
that name first. kbuildlab selects a runtime in the order `podman`, `docker`,
`nerdctl` (skipping `buildah`, which cannot run containers), unless
`$KBL_CONTAINER` overrides the choice. `podman` comes first because rootless
podman requires no daemon.

`kbuildlab image` builds the default Ubuntu 26.10 image. `kbuildlab image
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

`LLVM=1` (or `init`/`add --llvm`) builds with the default image's clang 22,
matching kbuild's `LLVM=1`. `LLVM=-22` selects versioned tools and
`LLVM=/usr/lib/llvm-22/bin/` selects tools in a directory. `LLVM` is mutually
exclusive with `GCC=`, and switching compilers triggers a full rebuild. An
image built before `lld` was added to `Containerfile` has `clang` without
`ld.lld`; `config` and `build` stop and report this until you rebuild with
`kbuildlab image`.

No single compiler version fits every kernel series. GCC 10 enabled
`-fno-common` by default, causing pre-5.6 host tools to collide at link time.
Mainline tracks compiler trunk, whereas stable series were validated against
older toolchains. The compiler choice therefore belongs to each tree, and
`kbuildlab build` reports which compiler ran. In the default image, unversioned
`gcc` is **16**, the newest release; **14** and **15** are there for trees that
name them.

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
  - `-mno-relax` on riscv64 kernels that link with `--no-relax` (dynamic
    ftrace), and `--discard-locals` for the final link of relocatable riscv64
    kernels with GNU ld. The instructions stay the same, but the last link steps
    no longer hold tens of millions of assembler labels in memory;
  - `-B.../lib/as-shim/` on riscv64 kernels that GCC builds with `-g3`.
    `lib/as-shim/as` runs the assembler and gives the labels of shared macro
    definitions one name. Without it `ld` loses most references to them, and
    gdb finds wrong macros, after 10 s of reading for each source file;
  - the `make-cmd` `$(pound)` fix so make-4.2-era kernels build incrementally
    under make 4.3+.

| Tree | Builds with | Note |
| --- | --- | --- |
| `mainline-*`, `v7.3-*` | gcc-16 | no workarounds needed |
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
