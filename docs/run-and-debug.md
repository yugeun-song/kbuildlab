# Running and debugging

## run and attach

Every command accepts `-h`/`--help`.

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
  --emulate | --no-emulate   attach the devices that the soft presets' subsystems work on
                             ("The devices of a plain run", below; default: the tree's
                             EMULATE, else attached; not on a --board)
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
  --mem|-m SIZE, --smp N     default: the tree's MEM and SMP, else 1G and 2
  --bios PATH                firmware of --boot uboot or uefi, instead of the tree's

kbuildlab attach [tree] [options] [-- GDB ARGS]
  --no-bootbreak|--raw       attach to an already-booted guest, no run-to-_text
  --stop text|firmware|relocated|start_kernel   where to stop (default text = head.S _text)
  --full-symbols             read a riscv64 vmlinux with its assembler labels
  --port|-p N                attach by port; the tree comes from the guest's run state
  --list|-l                  list live guests and exit; never prompts
  --first                    with several matches take the lowest port (for scripts)
  --json                     the session as JSON instead of starting gdb (with --list:
                             the live guests); the nvim adapter starts gdb from it
```

### KASLR and kernel command line

**KASLR** is compiled in by the preset but disabled at boot by default so
addresses stay predictable for debugging. A run selects KASLR with `--kaslr` or
`--no-kaslr`, or with `kaslr`/`nokaslr` in `--append` or in a QEMU `-append`
after `--`. The tree selects a default with `KASLR=1` or `0`, or with
`kaslr`/`nokaslr` in `CMDLINE_EXTRA` or in a `-append` inside `QEMU_ARGS`.
Run-level flags override tree defaults. Conflicting settings at the same level
are refused with both sources named.

kbuildlab then passes the exact word the kernel's architecture code expects
(`nokaslr` to disable randomization on a kernel that randomizes by default;
`kaslr` to enable randomization on an x86 kernel around v4.6 that does not).
Requesting KASLR on a kernel built without `CONFIG_RANDOMIZE_BASE` is refused.
An arm64 or riscv64 kernel needs a seed for KASLR, and stays at its link address
without one. It reads the seed from the device tree. A riscv64 kernel first asks
the CPU for one (Zkr). QEMU writes a new seed for every run into the tree of
arm64's `virt`, and U-Boot adds one at every boot to a tree without any. `run
--kaslr` sees to the other cases: it hands on a tree's own device tree and a
board's with a new seed for every run, and gives the CPU of a riscv64 direct boot
Zkr.
Both the run state and the `kaslr` line printed by `run` report the active
setting and its source. On x86, a panic message saying `Kernel Offset:
disabled` is inconclusive because x86 prints that offset only when
`CONFIG_RANDOMIZE_MEMORY` is enabled (the preset leaves it off); `kearly kaslr
auto` measures the slide either way.

An x86_64 guest under TCG also gets `no_timer_check`. Its kernel tests the
timer early in the boot by counting ticks for a few milliseconds, and panics
when a busy host takes the CPU away from the guest in that time. Under KVM the
kernel skips this test by itself.

Any QEMU `-append` (after `--` or in `QEMU_ARGS`) is stripped from QEMU's
arguments and appended to the kernel command line after `CMDLINE_EXTRA` and
`--append`. Under U-Boot and GRUB, QEMU does not carry the kernel command line
at all, and under direct boot a second `-append` would overwrite the console
and root parameters.

### Console and terminal sizing

The console is the guest's serial line:

- **Ctrl-C** reaches the guest (for example, stopping `ping`).
- **Ctrl-A X** quits QEMU.
- **Ctrl-A C** toggles the QEMU monitor.

When `run` starts on a terminal, the guest console adopts that terminal's row
and column count and tracks window resizes. `lib/winsize.py` serves resize
events over a virtio-serial port named `org.kbuildlab.winsize`, and the
rootfs's `S12winsize` script applies each size to the console tty with `stty`,
sending `SIGWINCH` to the shell and full-screen programs. A guest without
`S12winsize`, or a run whose stdin is not a terminal, keeps the kernel default
size.

### Debugger setup (gdb and LLDB)

`attach` explicitly configures gdbtools rather than relying on its all-off
defaults: the memory guard, pwndbg guards, `kgdb`/`flow`/`msysreg` panels,
quiet page scan, arm64 disassembly guard, shadow symbols, KASLR slide applied
at the first virtual stop, crossing catcher, breakpoint siblings, and
`GDBTOOLS_BOOT` (from which gdbtools derives the hardware entry breakpoint for
firmware boots and x86's direct-boot decompressor address; both are also passed
explicitly for older gdbtools). Environment variables and `tree.conf` override
each setting, including empty values (`GDBTOOLS_PANELS=` turns the panels off).
`attach` also loads the kernel's `lx-*` commands, without an entry in gdb's init
files ("Breakpoints and watchpoints").

A tree built with clang (`CONFIG_CC_IS_CLANG=y` in `.config`) attaches with
LLDB instead: `pwndbg-lldb` when installed, otherwise `lldb`, or `$KBL_LLDB`
when set. LLDB loads `vmlinux` and connects via `gdb-remote`; `--stop
start_kernel` sets a breakpoint at `start_kernel` and continues. Features that
belong to gdbtools (run-to-`_text`, early-boot symbols, firmware stages, and
`--json` for the editor) are omitted or refused until lldbtools exists.
Arguments after `--` go to `lldb`; when present, `lldb` runs directly even if
`pwndbg-lldb` is installed, because `pwndbg-lldb` does not forward LLDB
arguments.

The gdb-port flag differs by command: `run` uses `-g` (matching QEMU), while
`attach` uses `-p`.

`attach` starts gdb with its working directory in the kernel source so the
kernel's `scripts/gdb` commands resolve `vmlinux` and module paths cleanly. Any
relative path passed after `--` in a gdb path position (`-x`, `-s`, `-c`, `-d`,
`-e`, or the first positional argument) is converted to an absolute path
against your original working directory before `chdir`.

### Modules, boot disks, and persistence

The rootfs carries no kernel modules. `kbuildlab build` stages stripped modules
in the tree's data directory as `modules.cpio.gz`. `run` appends that archive
to the initramfs in every boot mode; under `ROOT=disk`, `run` writes
`/modules.cpio.gz` onto the system disk's boot partition beside the kernel, and
the rootfs extracts it at boot. An init script inside the archive removes the
modules that an earlier build left on the disk, and loads those that attached
devices request, as udev would, so emulated controllers bind automatically. It
also removes the rootfs's record of the extracted archive
(`/lib/modules/.kbl-boot.sha256`) until the files are on the disk, so a guest
that is killed right after its first boot extracts them again. If the staged
archive is older than the build's modules, `run` skips the archive and prints a
notice.

QEMU reads an eMMC at 5 MB/s, because it handles each byte on its own. With
`STORAGE=emmc`, `run` therefore writes the kernel gzipped (`/Image.gz`) for
U-Boot, which unpacks it. That saves 5 to 7 seconds of each boot. A firmware
built without `CONFIG_CMD_UNZIP` gets `/Image`.

`--boot uboot` and `--boot uefi` require a pre-built disk image (`BOOTDISK`,
defaulting to `boot/uboot.img` or `boot/esp.img` in the data directory) unless
`ROOT=disk` is used. `--persist` requires an `S45persist` init script in the
guest rootfs. The scripts that build these images (`firmware/build-bootdisk.sh`,
`firmware/build-esp.sh`, `rootfs/post-build.sh`) belong to the workspace rather
than kbuildlab; they take a tree ID and query `kbuildlab inspect` for paths.
`lab/workspace/` keeps copies of those scripts, and `init --restore` puts them
back. Without the required disk image, a firmware boot stops and names the
missing disk.

### The devices of a plain run

`kbuildlab run TREE` needs no option for the devices that the soft presets'
subsystems work on. It prints them under `emulate`, and under `without` what this
QEMU, kernel or machine cannot have, with the reason. `--no-emulate`, or
`EMULATE=0` in `tree.conf`, leaves them all out.

| Device | What it is for |
| --- | --- |
| NVMe, virtio-scsi, USB, virtio input, GPU, sound, crypto, balloon and console, CAN x2 | each has its real driver bound; the disks read zeros and forget writes |
| `edu` (`1234:11e8`) | MMIO, interrupts and DMA without a driver: for your own, or for VFIO ("A device to write a driver for", below) |
| `igb` (`8086:10c9`) | a network card with SR-IOV, on the segment of `LAN_NICS`; `DRIVERS=guest` builds no driver for it (`CONFIG_IGB=m` in a fragment does) |
| NVMe with serial `kblsriov` | two virtual functions (`echo 2 > /sys/class/nvme/nvmeN/device/sriov_numvfs`) and a zoned namespace |
| a free hotplug port | `device_add edu,bus=kblhotplug,id=mine` and `device_del mine` in QEMU's monitor (Ctrl-A C) |
| virtio-mem | `qom-set kblvmem requested-size 1G` in the monitor plugs memory in; `echo online > /sys/devices/system/memory/auto_online_blocks` in the guest first puts it to use |
| virtio-pmem | the one `/dev/pmemN`, 256 MiB; it lasts as long as the guest |
| CXL | a type 3 device with 512 MiB of volatile memory behind a host bridge, in `/sys/bus/cxl/devices` |

The machine's IOMMU is on beside them with `IOMMU=1`, which every template has.
Three things are not in a plain run of every architecture:

- virtio-mem on arm64 needs room above the RAM, which moves the PCI windows that
  a device tree of the tree's own states: `run TREE --no-dtb --mem
  4G,slots=4,maxmem=12G`.
- CXL is there on x86_64 only, because Linux finds its host bridge by ACPI and
  arm64 boots with a device tree. QEMU has no virtio-pmem for arm64, and neither
  virtio-mem, virtio-pmem nor CXL for riscv64.
- virtio-iommu would stand in place of the machine's IOMMU: `run TREE --no-iommu
  --no-dtb -- -device virtio-iommu-pci`.

Linux gives the CXL window a NUMA node of its own, and the driver of virtio-crypto
refuses a device without a node once there are two. `run` therefore puts
virtio-crypto below the CXL host bridge, which is at node 0.

With several NVMe controllers, the number of a disk differs from boot to boot,
because Linux probes them in parallel. The root file system and `/persist` do not
depend on it; `lsblk -o NAME,SERIAL` tells which disk is which.

### Breakpoints and watchpoints

`attach` leaves GDB's index cache off. With an index from the cache, a name that
GDB cannot find makes it read nearly all debug information of the kernel: on an
x86_64 v7.3, `ptype task_struct` ran for 82 seconds and took over 9 GB of memory.
Without the cache it takes 1.2 seconds and under 1 GB, and GDB starts no slower.

A riscv64 `vmlinux` takes GDB over 3 GB of memory: the assembler keeps its local
labels there, about 24 million symbols. `attach` therefore gives GDB a copy without
the labels (`lib/gdb-symbols.py`), written to
`~/.local/share/kbuildlab/trees/<ID>/gdb/` on the first attach after a build.
Addresses, types, variables, lines and macros are the same. `--full-symbols` reads
`vmlinux` itself. In a kernel that was built without `lib/as-shim/as`, most macros
are damaged. The copy leaves them out then, and `attach` says so.

The kernel's `vmlinux-gdb.py` adds the `lx-*` commands. While it loads, it
computes constants such as `(slab_flags_t)1`. GDB 18.1 looks for the typedef in
the current source file. When the typedef is not there, GDB reads the debug
information of every source file that uses it: on an x86_64 v7.3, this one
constant took 25 seconds and 3 GB of memory. `attach` therefore loads the scripts
with `mm/slub.c` as the current source file (`lib/gdb-kernel-scripts.py`), which
takes 1 second. The `lx-dmesg` of a kernel before 4.7 needs Python 2, so `attach`
brings its own for such a kernel.

On riscv64 any CPU can boot the kernel and is the kernel's CPU 0 then. `attach`
gives the scripts the kernel's number, so `$lx_per_cpu(runqueues)` belongs to the
selected CPU.

`info macro CONFIG_X` tells how the current source file was compiled. After a
change of the configuration, `make` compiles again only the files that use a changed
symbol. The code of the others does not depend on it, but their debug information
keeps the symbols of the day they were compiled. Ask `.config`, `/proc/config.gz` in
the guest, or a file that uses the symbol; `kbuildlab build --fresh` renews them all.

A typedef that you type at a stop in assembler code, such as the kernel's first
instruction, starts the same search: `print (u64)1` took 86 seconds and 7.5 GB
there. gdbtools defines the kernel's integer typedefs as macros at such a stop
(`GDBTOOLS_ASM_TYPEDEFS`), and the expression costs nothing. In GDB without
gdbtools, write `unsigned long` instead.

When the run record shows that KASLR is off, a RISC-V attach skips automatic
slide detection and the internal MMU-crossing breakpoint. Session overrides in
the environment or `tree.conf` still apply.

QEMU TCG supports hardware watchpoints in system emulation. Use a small,
addressable object such as `watch system_state` and check that GDB
reports `Hardware watchpoint`. A `watch -location` keeps the address that the
object had when you set it, so with KASLR gdbtools turns one off that was set
before the kernel moved. A software watchpoint can single-step the guest,
which is expensive over the remote connection. `show breakpoint condition-evaluation`
reports whether GDB can evaluate breakpoint conditions on the target. When it
evaluates a condition on the host, every hit crosses the remote connection.
Place such a breakpoint at a less frequently executed location if possible.

### Symbols of modules, U-Boot and a KASLR kernel

`attach` keeps GDB's symbols true to what the guest has in memory.

- **Modules**: the kernel's `lx-symbols` command starts by itself at the first
  prompt (`lib/gdb-module-symbols.py`). GDB reads a module's symbols before its
  init code runs, so a pending breakpoint in it hits. `rmmod`, a reboot and the
  end of the guest take the symbols away. The kernel frees a module's init code
  after it has run: a breakpoint there is then disabled until the module is
  loaded again. GDB looks for a module's file in the kernel tree and in
  `EXT_MODULES`, and refuses one of another build than the guest loaded. Each
  module takes about 14 MB of GDB's memory. A `gdb -batch` session has no
  prompt, so run `lx-symbols` there yourself.
- **U-Boot**: `fw-symbols` (`lib/gdb-firmware.py`) reads U-Boot's symbols at the
  address where U-Boot runs. It starts at its link address and moves itself
  early in its run. The symbols go when the kernel starts, and come back after
  a reset.
- **KASLR**: gdbtools moves the kernel's symbols to the base that the kernel
  chose. In LLDB, and in GDB without gdbtools, they stay at their link
  addresses, where this kernel does not run. `attach` says so, and refuses
  `--stop start_kernel`. An x86_64 kernel chooses its base while it decompresses
  itself. For a breakpoint that waits for that, `continue` goes to the kernel's
  entry first. An x86_64 guest under UEFI shows the base only in its
  RAM. `run` therefore gives QEMU the RAM as a file, and gdbtools finds the
  kernel there: `attach` to a guest with 4 GiB takes 4 seconds instead of 47.
  Without the file, when QEMU arguments of your own (`-m`, `-numa`, `-mem-path`
  or a memory backend) arrange the RAM, it takes the longer way.

Under `run --kvm`, QEMU writes a software breakpoint into the guest's memory, so
one in the kernel's code can only be there once the kernel has mapped itself.
gdbtools keeps `break`, `tbreak` and `dprintf` off until then, and puts them in
without a stop. That takes one of the CPU's four debug registers, which `hbreak`
and `watch` use as well. In GDB without gdbtools, use `hbreak` until the kernel
has mapped itself, for example `hbreak start_kernel`; modules are followed from
the first prompt after that. A breakpoint in a function that runs all the time,
such as `ksys_read`, takes about half a millisecond per hit, with KVM and
without it.

## Several guests of one tree

`run` advances to a free port when the default port is busy, so running several
guests of the same tree is normal, and extra ports never appear in `tree.conf`.
`attach` discovers live guests instead of assuming a single port:

- one live guest of the tree -> attaches without prompting;
- several live guests -> opens a chooser (`fzf` when installed, else a numbered
  prompt), or refuses and lists the ports when stdin is not a terminal;
- `--port N` alone -> recovers the tree from that guest's run state;
- a tree and `--port` that disagree -> refuses and reports which tree owns that
  port.

`GDB_PORT` is therefore `run`'s default, not `attach`'s. An explicit `--port`
on `run` is refused if busy, while a busy tree default auto-advances.

`attach --list` lists live guests and whether each already has a debugger
attached. It checks `/proc` rather than opening a TCP connection, because a
bare TCP connect to QEMU's gdbstub pauses a running guest and leaves it paused.
A second `attach` on an occupied port is refused immediately rather than
hanging in the single-client gdbstub queue.

```
$ kbuildlab attach v4.6-arm64 --list
live guests of v4.6-arm64:
  #   port   ssh    tree             boot    kaslr  started  now        dbg                  pid      uptime
  1   1435   2222   v4.6-arm64       uboot   off    frozen   prelaunch  -                    86359    00:41
  2   14991  2223   v4.6-arm64       uboot   off    running  running    attached             89478    00:12
```

## drgn

`run` opens a QMP monitor beside the gdbstub (a Unix socket in the state
directory plus a TCP port on `127.0.0.1` set by `QMP_PORT`) and attaches
`-device vmcoreinfo`. The Unix socket lives in a private per-run directory.
The TCP monitor has no authentication. Use `--no-qmp` on hosts where local
users must be unable to control the guest through QMP.
`kbuildlab drgn` discovers the guest the same way `attach` does and hands `drgn`
the QMP channel and the tree's `vmlinux`. Unlike the gdbstub, QMP neither
pauses the guest nor displaces an attached gdb, so `drgn` can inspect a
running or gdb-attached guest.

`drgn` knows a kernel by its VMCOREINFO note. A kernel from Linux 4.17 on hands
the note to QEMU once its drivers start (`-device vmcoreinfo`,
`CONFIG_FW_CFG_SYSFS`). Where there is none, `kbuildlab drgn` finds the kernel in
the guest's memory by the build ID of `vmlinux` and writes the note itself
(`lib/findkernel.py`): on a board, on an older kernel, over `--tcp`, and from
`start_kernel` on, with KASLR or without. That takes 0.3 to 1.3 seconds.

`drgn` looks for the kernel once, when it connects. A session that starts before
the kernel does therefore never finds it, and `kbuildlab drgn` says so. `--wait`
attaches as soon as the kernel is up. It exits with an error if the kernel does
not come up in time or the monitor stops answering.

Each monitor serves one client at a time. If the selected monitor is busy during
the probe, the command exits with a timeout. `--tcp` is slow: a script that takes
0.04 seconds over the socket takes 1 to 7 seconds there.

`scripts/drgn/ops.py` resolves which implementation fills each slot of a
handler table, combining guest memory with the tree's DWARF:

```
kbuildlab drgn 2349 -- scripts/drgn/ops.py shmem_ops
  alloc_inode          shmem_alloc_inode     mm/shmem.c:5182:1
  drop_inode           inode_just_drop       fs/inode.c:1977:1
  statfs               shmem_statfs          mm/shmem.c:3856:1
  sync_fs              NULL
```

`--grep RE` searches for tables and `--limit N` caps the output. A `NULL` slot
is printed explicitly because in the kernel `NULL` is a deliberate choice.

**riscv64 has no stack traces in drgn.** drgn 0.3.0 has neither a stack unwinder
nor an address translation for riscv64 kernels. `kbuildlab drgn` adds the
translation with a drgn plugin (`lib/drgn-riscv64.py`), which walks the kernel's
page tables under Sv39, Sv48 and Sv57, so symbols, tasks and the kernel log read
as on x86_64 and arm64. The plugin needs Linux 6.5 or newer. For a stack trace
use `kbuildlab attach`.

## gdb and drgn together

gdb and drgn need no coordination channel: gdb controls the guest through the
gdbstub, drgn reads through QMP, and both view the same machine.

| Scenario | QMP runstate | What drgn reads |
| --- | --- | --- |
| drgn alone | `running` | jiffies advance; QMP reads do not stop the guest |
| gdb attached | `paused` | identical across reads: the stopped state; stays `paused` afterwards |
| gdb SIGKILLed | `paused` after QEMU detects the disconnect | unchanged; a fresh gdb attaches after `resume` |
| drgn SIGKILLed | unchanged | monitor is released; the next session connects |
| guest killed | unreachable | run state and socket reclaimed by the launcher |

The only case that does not self-heal is killing gdb while it holds the guest:
QEMU releases the gdbstub immediately but leaves the guest **paused**, and the
gdbstub provides no way to restart it. `kbuildlab resume [tree]` restarts the
guest over QMP. `resume` refuses while a debugger is attached (`--force`
overrides) and accepts the same `--port`, `--list`, and `--first` discovery
flags as `attach`. It checks that QMP belongs to the chosen QEMU process,
reads the runstate, and confirms that a resumed guest reaches `running`
over the same connection. In `attach --list`, a row with `now=paused` and
`dbg=-` shows a paused guest with a free gdbstub. The `started` column reflects
QEMU's `-S` flag, and `now` shows the live QMP runstate.

## The run state

`run` writes its session metadata to `$KBL_STATE_DIR/kbl-run-<port>.env`
(default `/dev/shm`) atomically via rename. The launcher reserves GDB, QMP,
and SSH ports together in that state directory while setting up each guest.
`attach`, `drgn`, and `resume` read this file, and editor adapters read it
through `attach --json`. Its `KBL_*` keys are only added, never renamed. Recorded fields include:

- boot mode, root filesystem (`KBL_ROOT`, `KBL_SYSDISK`), and board
  (`KBL_BOARD`);
- firmware load address, firmware image (`KBL_FIRMWARE`), attached device tree,
  and device tree load address (`KBL_DTB`, `KBL_DTB_ADDR`);
- kernel ELF build ID (`KBL_VMLINUX_BUILD_ID`) when available. `attach`
  checks it before loading kernel symbols;
- KASLR state, SSH port, and effective kernel command line (which firmware
  boots pass internally rather than on QEMU's command line);
- the file with the guest's RAM (`KBL_RAM_FILE`) of an x86_64 guest with KASLR
  under UEFI;
- QMP port and Unix socket;
- QEMU's PID and `/proc` start time, which distinguish a stale state file from
  a new process reusing the same port.

## When a guest dies

A guest ended normally (Ctrl-A X, a closed terminal, or kbuildlab cleanup)
exits quietly. If QEMU terminates with a crash signal or receives SIGKILL,
kbuildlab reports the signal:

```
kbuildlab: guest on :1435 died of SIGSEGV -- it did not shut down.
```

Crash deaths happen most often when a debugger reads an address that QEMU
dispatches into a device model and triggers a `SIGSEGV`; gdbtools' `kearly
safemem` guard exists to prevent this. The launcher reports the signal directly
(rather than letting bash print internal job-control messages) and restores the
terminal on every exit path, because `-nographic` leaves raw mode active after
a signal death.

## Boards

`run --board NAME` boots the tree on a real SoC machine model instead of the
tree's default machine so you can study I2C, SPI, GPIO, and UART on real
controller models. Each board is a `boards/NAME.conf` file in `tree.conf` syntax
whose values override the tree's settings for that run. Its `DTB` may name
several device trees of the kernel source, and the first one the tree has built
is used. `run` hands it on without the properties that `DTB_WITHOUT` names
(`PATH:NAME`). `--board` with no name lists the boards available for the tree's
architecture.

`run` refuses a board for another architecture and refuses a tree whose
`.config` lacks any symbol listed in the board's `KCONFIG`, naming each missing
symbol. Board boots are always direct (`--boot uboot` and `--boot uefi` are
refused) using the tree's `INITRD` with staged modules appended; a `ROOT=disk`
tree falls back to its initramfs and prints a notice. Ports, QMP, KASLR, and
the run state (with `KBL_BOARD` added) work the same as on the default machine.

| Board | Machine | Console | Buses and devices |
| --- | --- | --- | --- |
| `imx8mp-evk` | NXP i.MX 8M Plus EVK on the tree's own `imx8mp-evk-pcie.dtb` (`imx8mp-evk.dtb` before 7.2); QEMU runs no U-Boot or TF-A | `ttymxc1` | UART x3, I2C x3, GPIO x5, USDHC (`/persist` in the SD slot), FEC Ethernet, DesignWare PCIe |
| `sifive_u` | SiFive HiFive Unleashed (FU540) under OpenSBI, on QEMU's own device tree | `ttySIF0` | UART x2, SPI x2 (an `is25wp256` NOR on `spi0`, `/persist` as an SD card on `spi1`), GPIO, GEM Ethernet |

Neither board provides a general PCI bus for `run` (i.MX 8M Plus has a single
DesignWare root port that accepts one device), so `virtio-rng`, the winsize port,
`--emulate`, and `LAN_NICS` are omitted with a one-line notice each. Networking
uses the board's own NIC with SSH forwarding, `/persist` attaches as an SD card
(whose size QEMU requires to be a power of two), and the board's `QEMU_ARGS`
replace the tree's.

On `sifive_u`, QEMU exposes each CPU cluster to gdb as a separate inferior: the
E51 is inferior 1 and the U54 cores running the kernel are inferior 2. The
board's `GDB_INFERIOR` tells `attach` to connect with `target extended-remote`,
attach inferior 2, load `vmlinux` into it, and resume both clusters together
(`lib/gdb-inferior.py`). It pauses pwndbg's events meanwhile: gdb 18.1 aborts when
pwndbg acts on an inferior that has no thread yet.

On `imx8mp-evk`, the device tree's `pca6416` GPIO expander (I2C3, `0x20`) is
backed by a QEMU `pca9535` and appears in `gpiodetect`. It has no interrupt,
because QEMU leaves that line open: the kernel would read an endless interrupt
from it, and serve it for 37 seconds of the boot. Three additional devices on
I2C3 (Linux `i2c-2`) wait for userspace binding:

```sh
echo tmp105 0x48 > /sys/bus/i2c/devices/i2c-2/new_device   # temperature sensor
echo 24c02 0x50 > /sys/bus/i2c/devices/i2c-2/new_device    # 256-byte EEPROM
echo ds1338 0x68 > /sys/bus/i2c/devices/i2c-2/new_device   # RTC
```

## Device drivers

Most code under `drivers/` and `sound/` targets hardware that no QEMU guest
emulates. `DRIVERS=guest` in `tree.conf` (the default) builds only the drivers
that the tree's guests actually bind and turns off other hardware drivers along
with libraries used solely by them. `DRIVERS=all` builds every driver enabled
by the configuration.

```
kbuildlab drivers [show|scan|check|guest|all] [TREE...|--all] [--dropped|--json]
kbuildlab drivers why SYMBOL [TREE]          why one driver is built or not
```

`drivers scan` builds every driver and boots every machine the tree runs on:

- the tree's own machine with every `--emulate` device but `igb` (whose driver
  would then be built) and, where supported by the machine and `.config`, its
  IOMMU (plus one extra boot without the tree's custom device tree when that tree
  describes no IOMMU);
- every board whose `KCONFIG` symbols are enabled in `.config`.

`drgn` inspects each guest's driver core through QEMU's monitor. Each bound
driver's address identifies the object file that defines it, and the Makefiles
map that object to its Kconfig symbol. `lab/trees/ID/drivers` records the bound
drivers and sysfs bindings for each machine. `config` then disables every
hardware driver that no machine bound, that no preset, configured fragment, or
board names, and that belongs to a vendor rather than to a subsystem.

A hardware driver is defined as a Kconfig symbol under `drivers/` or `sound/`
whose every object declares a device ID table (`MODULE_DEVICE_TABLE`, or an OF
or ACPI match table), registers no bus, and binds by more than
`driver_override`. Bus cores, VFIO, and virtual or test drivers are excluded
from trimming. A library, bus, or driver core that can be built as a module is
also turned off once everything that depends on, selects, or implies it is off;
built-in options and standalone features (`loop`, `tun`, VFIO) stay enabled.

What a kernel subsystem consists of stays, bound or not (`drivers show` lists it
under `subsystem`, each with its reason):

- a driver that binds by a standard's own IDs: a virtio, input, or serio table, an
  `ACPIxxxx` or `PNPxxxx` ID (written out, or by its name in `include/acpi`), a PCI
  or USB class, or device tree names without a vendor prefix;
- a driver in `drivers/{acpi,cxl,dax,firmware/efi,nvdimm,nvme,pci,pnp}`, unless
  its device tree names are a vendor's;
- a library that Kconfig files in eight or more directories use, such as
  `DMA_ENGINE`, `PHYLIB`, or `REGMAP`. One without a prompt of its own is on only
  while a driver selects it, so the smallest such driver stays with it (`8139TOO`
  for `MII`), if it has at most four objects.

Directories that hold one vendor's parts by nature (`mfd`, `misc`, `platform`,
`soc`, `staging`, PCI host controllers, media chips) are left out of these rules.

After `olddefconfig`, no symbol outside `drivers/` and `sound/`, no bound or
named symbol, and no previously disabled symbol may change. The exception is a
helper outside that only dropped drivers select: it has no prompt, and it builds
nothing or a routine in `lib/`. A named library
selected only by unused drivers keeps the smallest of those drivers (`drivers
show` and `drivers why` report which one). Symbols that depend on a dropped
driver are dropped with it. The full answers remain in `lab/trees/ID/defconfig`
and the data directory. `config` starts from the selected preset and the
explicit fragments. `update` starts from the verified full configuration.
All rules read the kernel's own Kconfig and Makefiles for each tree and
version.

`kbuildlab update` boots every build not yet verified (including builds made by
`kbuildlab build`) on every scanned machine and compares bound drivers against
the scan record. Several trees boot at once after the last build; one that fails
beside others is booted again alone:

- If a device lost its driver, the new kernel needs a driver the earlier scan
  did not record. `update` rescans with every driver built and trims anew.
- If a device remains unbound after rescanning, something other than trimming
  broke it (a QEMU option, a manual config edit, or a kernel bug); the `BOOT`
  stage fails and names the device.
- Kernel log output is compared against the scan boot of the same machine:
  stack dumps (`WARN`, `BUG`, oops, `dump_stack`) keyed by offending line,
  panics, refused virtio features, IOMMU faults, deprecations, and guest taint
  flags (named from the kernel's own table). New warnings fail no stage but
  mark `BOOT` with `!`; warnings present in both boots are summarized in one
  line. A `WARN` is quoted with the text the kernel printed for it. Whether it
  comes from the trim or from the kernel itself shows in that text and in a
  second boot (`drivers check TREE`): a race in the kernel comes and goes.

These boots listen for gdb and QMP on free ports, not on the tree's: whatever
connects to a gdbstub stops the guest, be it gdb or a program that looks for its
own service there. LM Studio's port, which some editors and agents poll, is 1234,
the x86_64 template's `GDB_PORT`. If a guest started with `run` stands still while
such a program is open, `kbuildlab resume --force` lets it go on, and `kbuildlab
set TREE GDB_PORT=N` keeps it out of the way.

Because each machine boots the same way `run` boots it, devices attached via
`PCIE_DEVICES`, `LAN_NICS`, `QEMU_ARGS`, and the tree's custom device tree are
included in the scan. A device attached for a single run (`run --pcie-device
igb`), or added to the device tree after scanning, needs its driver named in
`config --fragment PATH` or a fresh scan. U-Boot and device trees need no driver
scanning: firmware builds separately, and architecture platform symbols (which
build board DTBs) are never disabled. To retain a driver that no guest binds,
apply a fragment containing a line such as `CONFIG_IGB=m` with
`kbuildlab config --fragment PATH`. `drivers all` restores the full driver
configuration.

Code indexes keep everything they held before trimming. Because indexes read
what a build compiles, kbuildlab collects compile commands for trimmed drivers
using a dry run (`make -n`) of the full config inside a separate objtree in the
data directory over an overlay whose whiteouts hide the tree's real build.
Nothing is compiled and the source tree stays untouched. `clangd`'s database
includes those dry-run compiles, and `ctags`, `cscope`, and `gtags` index those
files verbatim (`KBL_DRIVERS_INDEX=0` disables this). The dry run repeats only
when a Kconfig, Makefile, Kbuild file, `scripts/`, or either `.config` changes.

## A device to write a driver for

`PCIE_DEVICES` in `tree.conf` (or `run --pcie-device SPEC`) places each QEMU
`-device` specification behind its own PCIe root port. QEMU's `edu` device,
which has no Linux driver, is a good starting target, and every plain `run` has
one: it exposes a 1 MiB MMIO BAR, INTx or MSI interrupts, and a DMA engine between
guest RAM and a 4 KiB buffer that honors `dma_mask` (28 bits by default). An `edu`
of your own, such as `PCIE_DEVICES=edu,dma_mask=0xffffffff`, takes its place.

Machines enable an IOMMU by default (`IOMMU=1` in every arch template; set
`IOMMU=0` or pass `run --no-iommu` to disable):

- x86_64 `q35`: `intel-iommu`
- arm64 `virt`: `SMMUv3`
- riscv64 `virt` with `aia=aplic-imsic` on an RVA23 CPU (`rva23s64`):
  `riscv-iommu-pci`

The arch presets build each IOMMU driver in, and `run` refuses a tree whose
`.config` lacks the required symbol, naming it. Every PCI device performs DMA
through the IOMMU, including virtio devices: each virtio device runs in modern
mode (`disable-legacy=on`) with `iommu_platform=on` whenever the kernel
negotiates `VIRTIO_F_ACCESS_PLATFORM` (Linux 4.8 and newer; v4.6 bypasses the
IOMMU). Drivers that clear `VIRTIO_F_ACCESS_PLATFORM` (detected from
`drivers/virtio/`, such as the balloon driver, which hands guest-physical pages
to the host) omit `iommu_platform=on` so QEMU does not reject them.

Virtio devices also run with `ioeventfd=off`. With QEMU's default, KVM registers
every queue anew at each stop and start of the guest, and a breakpoint that is hit
often takes ten times as long (6.6 instead of 0.6 ms per hit). The price under KVM
is about 12% of the network throughput; disks are as fast as before. A
`-device` of your own that names `ioeventfd` stays as it is.

A custom device tree must also describe the IOMMU; `kbuildlab dt rebase`
rewrites the tree onto an IOMMU-enabled machine. Kernels that do not parse
`iommu-map` (v4.6) find a PCI device's SMMU via an `iommus` property on the
host bridge using the requester ID as the stream ID. `dt edit` generates that
mapping automatically, and running without it is refused (measured: the guest
stalls before login with `C_BAD_STREAMID`). Two kernels translate only for VFIO
and iommufd rather than their own DMA API: v4.6 (whose SMMUv3 driver keeps DMA
domains in bypass) and riscv64 (where `IOMMU_DMA` depends on `ARM64 || X86 ||
S390`). `run` inspects `CONFIG_IOMMU_DMA`, the default domain, and `of_xlate`
in the IOMMU driver (which v4.6's SMMUv3 lacks) and reports the active mode.
Because the RISC-V IOMMU signals only through MSIs, a machine without AIA's
IMSIC is refused (QEMU's platform IOMMU on a PLIC machine names a CPU as its
MSI parent, which Linux never probes). Boards have no IOMMU.

`EXT_MODULES` lists directories of out-of-tree kernel modules. `kbuildlab
build` builds each module against the tree after the kernel, `build --ext-only`
rebuilds only the out-of-tree modules against the last kernel build, and both
stage the modules into the tree's module archive so `modprobe` finds them on
the next boot.

```sh
kbuildlab set afce EXT_MODULES=~/drivers/edu
kbuildlab build afce --ext-only && kbuildlab run afce --run
```

## Firmware

A tree with `BOOT=uboot` boots kbuildlab's global U-Boot firmware for its
architecture. One U-Boot checkout lives in
`$XDG_DATA_HOME/kbuildlab/firmware/u-boot/src`, with per-architecture builds
beside it, compiled in the build container. `presets/firmware/ARCH.conf`
configures each build: `URL`, `VERSION` (a tag, a branch, or a tag glob whose
newest match `update` advances to), `DEFCONFIG`, `FRAGMENTS` (verified after
merging, like kernel presets), `MAKE_ARGS`, and the output `IMAGE` and
`SYMBOLS` files.

```
kbuildlab firmware [TREE]                   which firmware each tree boots, its version and image
kbuildlab firmware update [TREE...|--all]   clone or fetch, move to what VERSION names, build
kbuildlab firmware build [TREE...|--all]    build the source as checked out or edited (--fresh wipes)
kbuildlab firmware check [TREE...|--all]    check that image, source, settings, and fragments agree
kbuildlab firmware own [TREE]               register the tree's own firmware.conf and boot that
kbuildlab firmware global [TREE]            boot the global firmware again
kbuildlab firmware grub-efi OUTPUT          build a standalone x86_64 EFI loader for EFI_LOADER
```

`grub-efi` uses the host's `grub-mkstandalone` and its `x86_64-efi` modules. The
result loads `/grub.cfg` from its EFI partition, or from partition 1 of its disk
when the firmware identifies only the disk. Set `EFI_LOADER`
to the result for a UEFI disk boot. The command writes a new, unsigned loader.

`kbuildlab update` updates the firmware of the trees being updated; `firmware
update` runs that step alone. `run` refuses any firmware image that does not
match its current source and settings. Either update or build command rebuilds
the image, and a global firmware whose settings changed starts from `DEFCONFIG`
rather than its old `.config`. An edited firmware source is built as-is and
never moved. A tree can use a private firmware by placing `firmware.conf`
beside `tree.conf` (using the same keys, with `SRC` and `BUILD` instead of
`NAME`); `firmware own` validates and builds it, and the tree boots it as long
as `firmware.conf` matches the registered state.

`attach --stop firmware` stops at the firmware's first instruction. `attach
--stop relocated` runs U-Boot until relocation finishes and stops in
`board_init_r`. GDB reads the symbols from `SYMBOLS`, at the address where the
firmware runs ("Symbols of modules, U-Boot and a KASLR kernel").

## Boot information

`kbuildlab bootinfo [TREE] [--port N]` captures a booted guest over QMP. It uses
the guest's matching `vmlinux` and prints the new snapshot directory under the
tree's `bootinfo/` data directory. An arm64
or riscv64 snapshot contains the device tree held by Linux as `booted.dtb` and
`booted.dts`, including boots on an unedited tree. An x86_64 snapshot contains
the setup header, EFI handoff metadata, and firmware e820 entries. It captures
the EFI map and ACPI tables that the kernel still maps, and lists the size and
capture status of each ACPI table. Use `iasl -d` on captured AML tables to read
their source. ACPI or EFI data that the kernel has unmapped may be unavailable.

## The device tree

QEMU generates the device tree for arm64 and riscv64 guests, and in a `uboot`
boot U-Boot passes it to the kernel. `kbuildlab dt` stores each stage as both
source (`.dts`) and blob (`.dtb`) under `dt/<boot>/` in the tree's data
directory:

- `machine`: the tree QEMU generates for this run;
- `firmware`: the tree U-Boot hands to the kernel, captured from guest memory;
- `custom`: the tree's own edited device tree;
- `booted`: for U-Boot, the tree captured from guest memory on the last boot
  with `custom`. For direct boot, the tree QEMU produces when the launcher
  checks the attached tree before boot. Use `bootinfo` to capture the running
  kernel's copy.

```
kbuildlab dt [TREE] [--stage S] [--source|--json]   what is in force, stage paths, and summary
kbuildlab dt edit [TREE]                 edit the tree's own source (initialized from base), build, attach
kbuildlab dt apply [TREE] [FILE]         build and attach a source, blob, or overlay
kbuildlab dt rebase [TREE] [FILE]        rebase onto the target machine, preserving custom changes
kbuildlab dt diff [TREE] [A [B]]         compare two stages or blobs, property by property
kbuildlab dt detach|reset|probe|check [TREE]
```

In a `uboot` boot, kbuildlab writes the attached blob to the boot partition and
U-Boot loads it at `UBOOT_FDTADDR`. In a direct boot, kbuildlab passes the blob
to QEMU, refusing setups where QEMU would overwrite the blob (arm64 QEMU writes
`/memory` itself). `run --dtb FILE` and `--no-dtb` override the attached blob
for a single run.

The tree's own source is a complete `.dts` file: `custom.dts` in the data
directory, or `DT_DIR/BOOT.dts` when `tree.conf` sets `DT_DIR`. Keep your
edited source in the workspace; compiled blobs stay in the data directory.

The custom tree, the QEMU machine, and the loaded images must agree, or the
guest will not boot. `dt apply` reads RAM size and CPU count from the custom
tree, asks QEMU and the firmware for the baseline tree of that machine, and
validates the custom tree against it. While the custom tree is attached, `run`
starts QEMU with those matching machine parameters. Any hardware difference
that QEMU does not emulate is refused. A custom tree may modify `/chosen`,
`/aliases`, `/reserved-memory`, and memory reservations, and for kernels that
ignore `iommu-map` it may restate a one-to-one single-cell PCI host map as
`iommus`. `dt apply` refuses reservations outside machine RAM, overlapping
reservations (including overlaps with the kernel, initramfs, or FDT load
addresses), and `/reserved-memory` forms that the kernel skips.

Changing the CPU count creates a different machine: QEMU renumbers phandles and
rewrites the interrupt controller and CPU map, invalidating an older custom
tree. `dt rebase` rewrites the custom tree onto the requested machine (or onto
a machine changed by `tree.conf`, QEMU, or firmware), taking hardware nodes
from the new machine, carrying over custom changes, and saving the original
text beside the source with a `~` suffix. `dt rebase` refuses trees that
modified device or CPU definitions or declared memory outside the machine's
RAM.

`run` also refuses anything that would cause the kernel to see a different
device tree than the attached one: a source edited after compilation, a
`--mem`/`--smp`/`--bios` override that diverges from the custom tree and
`tree.conf`, a blob that fails read-back from the boot partition, or a loader
that rewrites the tree. Loader tampering is caught in guest memory as the
kernel starts and halts the guest (loader additions to `/chosen`, memory
reservations, and random seeds are allowed). `dt check` performs the same
checks without booting.

While a guest is running, `dt check` also compares what the live kernel
recognizes against the custom tree and QEMU: the kernel's FDT, CPUs, System
RAM, and memblock reservations. `dt check` reads the kernel externally via QMP
and `vmlinux` without running code in the guest or pausing it; this requires
Python's `drgn`. A guest booted on a different device tree than the one currently
attached is named and skipped.

To create a hole in guest memory, add a `no-map` region under
`/reserved-memory`: the machine keeps its RAM while the kernel excludes the
range. Memblock then shows the range as `NOMAP` between two memory ranges
(7.4-rc2, 6.18) or drops it (4.6), and `/proc/iomem` shows System RAM on both
sides. Separate `/memory` nodes are different: QEMU's `virt` creates them only
for NUMA nodes.
