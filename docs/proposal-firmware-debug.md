# Proposal: kbuildlab-managed firmware, debuggable from the first instruction

Status: open TODO list. Nothing below is implemented unless its item says so.
Keep this file until every item is done or explicitly dropped by the owner;
do not delete it to tidy up. Any agent (Claude Code, Codex, Antigravity, or a
person) may pick up an item. Read `docs/agent-rules.md`, `docs/agent-guide.md`
and `README.md` first.

## Background

kbuildlab registers Linux kernel trees, builds them in a container, boots them
under QEMU and attaches a debugger (`kbuildlab attach`, which drives gdb with the
owner's gdb extension "gdbtools"; an LLDB counterpart, "lldbtools", is only
designed so far, see `~/workspace/lldbtools/docs/design.md` on the owner's
machine). The owner debugs early boot and wants the fullest possible debug
information at every stage, with gcc and clang alike.

State as of 2026-12-11 (kbuildlab commit `e356cf2`):

- Boot defaults per arch come from `templates/tree.conf.<arch>` and are read by
  `kbl_tree_boot` (lib/common.sh) and `tree_boot` (lib/treeinfo.py):
  - arm64: `BOOT=uboot`, U-Boot is QEMU's `-bios`.
  - riscv64: `BOOT=uboot`, OpenSBI is QEMU's own bundled `-bios` (not built by
    kbuildlab; v1.8.1 on the owner's host), U-Boot is its S-mode payload via
    `-kernel`.
  - x86_64: `BOOT=uefi`, OVMF (found through QEMU's firmware descriptors by
    `lib/qemufw.py` when `OVMF_CODE`/`OVMF_VARS` are unset) boots GRUB from an
    ESP image or from `EFI_LOADER`; GRUB is not built by kbuildlab either.
- U-Boot is already built by kbuildlab (`kbuildlab firmware ...`,
  `lib/firmware.sh`, `~/.local/share/kbuildlab/firmware/u-boot/<arch>/`), with
  config fragments, and a tree may own its firmware (`firmware own`).
- Device trees: `kbuildlab dt` already asks the machine and firmware for their
  device tree and keeps per-tree stages (`machine.dtb`, `firmware.dtb`,
  `custom.dtb`, the source `DT_DIR/<BOOT>.dts`).
- KASLR is built into every preset kernel (`CONFIG_RANDOMIZE_BASE=y`) and is off
  at boot by default; `run` toggles it from `--kaslr`/`--no-kaslr`, the words
  `kaslr`/`nokaslr` in `--append`, a qemu `-append` after `--`, `CMDLINE_EXTRA`,
  `QEMU_ARGS` or the tree's `KASLR=` (lib/cmdline.sh).

## Goals (the owner's requirements, in order)

1. **kbuildlab manages OpenSBI, U-Boot and GRUB itself**, from the newest
   upstream release, the way it already manages U-Boot. QEMU's bundled OpenSBI
   and a hand-made GRUB stop being defaults; they stay possible as overrides.
2. **Maximum information by default.** Every firmware build carries the most
   debugging, tracing and hardware description it can: full DWARF (`-g3` or the
   project's equivalent, no stripping, frame pointers where offered), verbose
   and debug log levels, built-in tracing/consoles, and the device tree support
   each project offers. The unstripped ELF of every stage (OpenSBI `fw_*.elf`,
   `u-boot` ELF, GRUB `*.module`/`kernel.exec` with symbols) is kept beside the
   image QEMU loads, so a debugger can load its symbols.
3. **Firmware is a debug target.** `kbuildlab attach` (gdb now, LLDB later) can
   start at the first firmware instruction: OpenSBI's entry on riscv64,
   U-Boot's on arm64 and riscv64, OVMF/GRUB on x86_64. gdbtools (and lldbtools
   when it exists) are changed as needed. `attach --stop firmware` exists today
   for U-Boot only; extend it to every stage.
4. **One session from firmware to `head.S`, if it can be made stable.** Step
   or continue from OpenSBI -> U-Boot -> kernel entry (arm64/riscv64) and
   OVMF -> GRUB -> kernel entry (x86_64) without restarting the debugger:
   switch symbol files at each hand-over, handle U-Boot's self-relocation
   (`gd->reloc_off`), physical vs virtual addresses, privilege-mode changes and
   the PC jumps between images. If after a real attempt this cannot be made
   reliable, drop it and document why; separate sessions per stage are then
   acceptable.
5. **Free customization per tree, kbuildlab's build by default.** A tree may
   inject its own OpenSBI, U-Boot, GRUB (source, config fragment, or a ready
   binary plus its ELF) and its own device tree; kbuildlab and gdbtools must
   follow whatever the tree uses (symbols, entry addresses, load addresses).
   Unset means "use kbuildlab's managed build".
6. **Readable device trees.** Every device tree a boot actually uses (the
   machine's, each firmware stage's output, the one the kernel receives) is
   kept as both `.dtb` and decompiled `.dts`, even when nobody edits it, so it
   can be read and compared with what gdb shows (memblock, fixmap, reserved
   regions).
7. **Fix the UEFI_ENTRY circle.** A uefi boot refuses to start without
   `UEFI_ENTRY` (the physical address where the EFI stub places the kernel),
   while the refusal tells the user to measure it by booting uefi. Make a
   uefi boot work without it: measure it automatically (for example from the
   EFI stub's choice read through QEMU/gdb, the kernel's own `_text` physical
   address after boot, or a first run that records it), or let gdbtools find
   the entry itself; keep a stated value as an override.
8. **x86_64 equivalent of the device tree.** x86 has no device tree; its
   hardware description is ACPI (DSDT, SSDT, MADT, MCFG, ...), the e820/UEFI
   memory map and the boot parameters (`struct boot_params`). Give x86_64 trees
   the analogue of item 6: per boot, dump the ACPI tables QEMU/OVMF provide
   (for example `acpidump` in the guest, or QEMU's `-acpitable`/fw_cfg sources
   on the host) and decompile them with `iasl -d`, and keep the memory map and
   boot parameters as readable files. Where a "custom" injection makes sense
   (an SSDT overlay via `-acpitable`, a GRUB `acpi` command), support it like
   item 5.
9. **GRUB under kbuildlab.** Build GRUB (x86_64-efi first; arm64-efi and
   riscv64-efi optional) from upstream with debug symbols, generate the ESP
   image (or the system disk's EFI loader) from it, and make
   `attach --stop firmware`/`--stop grub` stop inside GRUB and continue to the
   kernel's entry if item 4 succeeds.

## Housekeeping item

10. **Disk cleanup.** Find and remove leftovers that take disk space and are
    stale, superseded or deprecated: old kbuildlab images and their layers,
    firmware builds no tree uses, interrupted `podman build` directories in
    `/var/tmp`, old build outputs. Inspect each before deleting; never delete
    what a registered tree or the owner still uses. (Already done once on
    2026-12-11 for `/var/tmp/buildah*` and an old image.)

## Constraints

- No machine-specific values in tracked files (paths, hostnames, accounts):
  discover them (as `lib/qemufw.py` does for OVMF) or keep them in untracked
  per-tree config.
- No magic numbers or values that only fit the owner's current PC or trees;
  ask the source, the build or the machine. Fail fast with a message that names
  the offending value and the fix.
- The owner's laptop has 16 GB RAM: run one heavy build or guest at a time.
- Commits follow the repository style (see `git log`); tests live in `tests/`
  and must pass (`tests/style.py` included); document user-visible behavior in
  `README.md`.
- gdbtools lives in its own repository (`~/workspace/gdbtools` on the owner's
  machine); changes there are separate commits.

## Open design questions for the implementer

- Version policy: newest release tag vs. master for OpenSBI/U-Boot/GRUB, and
  how `kbuildlab update` advances them (U-Boot currently follows a tag).
- Where per-stage ELFs, logs and decompiled DT/ACPI files live (likely
  `~/.local/share/kbuildlab/firmware/<project>/<arch>/` and the tree's `dt/`).
- How gdbtools learns each stage's symbol file and relocation (run state keys
  such as `KBL_FIRMWARE` already exist; extend them).
- Whether item 4 is feasible; record the outcome here either way.

## Progress log

Add a dated line per finished or dropped item, with the commit hash.
