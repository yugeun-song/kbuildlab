# Kernel source provenance

Every kernel source here came from kernel.org over HTTPS, and each tree's HEAD is
checked against the live `git ls-remote` answer of its origin after every update.

## Sources

- stable (v4.6.7, linux-7.3.y): `https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git`
- mainline (`mainline-x86_64`): `https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git`

These are kbuildlab's own defaults (`STABLE_URL`, `MAINLINE_URL` in `bin/kbuildlab`).

## Trees, verified 2026-12-27

| Tree | Ref | Source | Commit |
|---|---|---|---|
| `v4.6-arm64` | tag `v4.6.7` | stable | `096998b11906dd79df5af4d688c9974342dd09f2` |
| `v7.3-x86_64` | `linux-7.3.y` (v7.3.11) | stable | `5e357b17c0c27529e0b1b9f1cf9abac3050b4d6f` |
| `v7.3-arm64` | `linux-7.3.y` (v7.3.11) | stable | `5e357b17c0c27529e0b1b9f1cf9abac3050b4d6f` |
| `v7.3-riscv64` | `linux-7.3.y` (v7.3.11) | stable | `5e357b17c0c27529e0b1b9f1cf9abac3050b4d6f` |
| `mainline-x86_64` | `master` (v7.4-20045) | mainline | `a79543c10b2022bbe6bc557a4c2f945f3b959e9e` |

On 2026-12-27 kernel.org answered `5e357b17c0c2` for both `refs/heads/linux-7.3.y` and
`refs/tags/v7.3.11^{}`, `096998b11906` for `refs/tags/v4.6.7^{}`, and `a79543c10b20` for
`refs/heads/master`, equal to the local trees. The branches move on, and `kbuildlab
update` follows them. v4.6.7 is the last 4.6.y release.

## Why the hashes are enough

- git addresses every object by its content, so equal commit hashes mean equal trees.
- The comparison is against the server's live answer, which anyone can repeat.
- Every fetch is HTTPS.

## Layout

The stable history was fetched once into `.mirrors/linux.git`, with mainline fetched
on top. Each tree's `kernel/` was cloned from that mirror, with full history, and its
`origin` is the kernel.org URL above. No tree shares a file with the mirror or with
another tree, neither through alternates nor through hardlinks, so a tree can be
patched, repacked or deleted on its own.

## buildroot and u-boot

buildroot is pinned to a release tag and not moved by kernel updates. The rootfs
builds inside the `kbuildlab:latest` container; early-boot debugging needs no rootfs.

| What | Where | Tag | Source | Commit |
|---|---|---|---|---|
| buildroot | `.buildroot/buildroot` | `2026.02.3` | `https://git.buildroot.net/buildroot` | `679b9ead7620bbf193620d1ebf56f53c1764d37a` |

u-boot is no longer kept in this workspace. Since 2026-11-16 kbuildlab clones it from
`https://source.denx.de/u-boot/u-boot.git` into its own data directory and moves it to
the newest release tag (`presets/firmware/ARCH.conf` in kbuildlab); `kbuildlab firmware`
prints the version and the image each tree boots. The last one pinned here was
`v2026.07` (`ece349ade2973e220f524ce59e59711cc919263f`).

## Update log

- **2026-12-27** v7.3 LTS replaces v6.18 and two mainline trees. `v6.18-arm64`,
  `mainline-arm64` and `mainline-riscv64` were deleted; `v7.3-x86_64`, `v7.3-arm64` and
  `v7.3-riscv64` follow linux-7.3.y (v7.3.11 today). `mainline-x86_64` moved v7.4-769 ->
  v7.4-20045. Each new `.config` is kbuildlab's 7.3 preset over the architecture's
  defconfig, compared option by option with the deleted trees: what they had on and 7.3
  still offers is on again, 87 options of it through the arm64 tree's own
  `config-fragment`. New are FPROBE and FPROBE_EVENTS on arm64 and riscv64, and
  HIST_TRIGGERS on riscv64. Names of the old configs that 7.3 no longer has:
  - now unconditional or part of another option: ARM64_LSE_ATOMICS, ARM64_PAN, NFS_V4_1
    (NFS_V4), PROC_SYSCTL, CRYPTO_DRBG_HMAC, MDIO_BUS, RPCSEC_GSS_KRB5_ENCTYPES_AES_SHA1,
    SLUB_CPU_PARTIAL, XEN_AUTO_XLATE, PCIE_BUS_DEFAULT;
  - renamed, and on under the new name: BALLOON_COMPACTION (BALLOON_MIGRATION),
    MEMORY_BALLOON (BALLOON), CRYPTO_SM3_GENERIC (CRYPTO_SM3);
  - moved into lib/crypto: CRYPTO_AES_ARM64_CE, CRYPTO_SHA3_ARM64, CRYPTO_SM3_ARM64_CE,
    CRYPTO_GHASH, CRYPTO_MICHAEL_MIC;
  - removed upstream: CRYPTO_ANSI_CPRNG, CRYPTO_DEV_FSL_CAAM_PRNG_API,
    EDAC_LEGACY_SYSFS, SERIAL_8250_DEPRECATED_OPTIONS, NF_CT_PROTO_UDPLITE,
    NET_VENDOR_ALTEON, DEV_SYNC_PROBE, PARTITION_PERCPU.

  The build image moved from Ubuntu 26.04 to 26.10: GCC 16.2.0 (a 16.0.1 snapshot
  before), binutils 2.47, clang and LLD 22.1.8, pahole 1.31. The guest perf is built from
  v7.3.11's `tools/perf`.
- **2026-10-15** v6.12 -> v6.18. The three `v6.12-*` trees were replaced by `v6.18-*`
  (linux-6.18.y, v6.18.56) and deleted. Each new `.config` started from its v6.12
  `.config` (`olddefconfig`), and the debuggability preset was applied over it; every
  preset line survived. Renamed symbols kept their v6.12 answers: CRYPTO_TEST is now
  CRYPTO_BENCHMARK, DRM_I2C_CH7006/SIL164 are DRM_NOUVEAU_CH7006/SIL164, PWM_RCAR and
  PWM_RZ_MTU3 are PWM_RENESAS_RCAR and PWM_RENESAS_RZ_MTU3, PHY_QCOM_SNPS_EUSB2 is
  PHY_SNPS_EUSB2. New gates were opened where v6.12 had the feature on:
  NETFILTER_XTABLES_LEGACY, CPUSETS_V1, LEDS_CLASS_MULTICOLOR, MFD_SEC_I2C (arm64),
  MD_BITMAP. Two arm64 PHY drivers (PHY_EXYNOS5_USBDRD, PHY_FSL_IMX8MQ_USB) are now
  modules, because they depend on TYPEC, which stays a module as in v6.12. The
  `upstream-*` trees were renamed `mainline-*` with their `.config` unchanged, and
  rebuilt from `make clean` so their debug information names the new paths. Trees
  are known by kbuildlab ID, not by name. The guest perf is built from v6.18's
  `tools/perf` (`build-perf.sh`), now with libelf, libdw and libtraceevent.

- **2026-10-11** mainline v7.3-rc5-570 -> v7.3-rc6-386-ga5ebb76233b7; linux-6.12.y
  still v6.12.112. The mainline trees rebuilt incrementally and all seven were
  reindexed (ctags, cscope, gtags, clangd). No Kconfig symbol was added, removed or
  changed in any tree (`.config` before and after), and every preset line survived.
- **2026-10-04** v6.12.111 -> v6.12.112; mainline -> v7.3-rc5-570-ga74306e2e676. The
  mainline trees' `master` tracks `origin/master`; mirror-only refs were pruned. New
  symbols took their defaults: CC_OPT_INLINE_MEMSET (mainline), ARM64_ERRATUM_3821522
  and ARM64_WORKAROUND_BROKEN_AMU_CONSTCNT (upstream-arm64).
- **2026-09-16** v6.12.108 -> v6.12.110; mainline -> v7.3-rc3-60-g587858367581.
  Promptless symbols upstream renamed left the .config: GENERIC_PTDUMP and PTDUMP_CORE
  (now ARCH_HAS_PTDUMP, PTDUMP), MEMORY_HOTPLUG_DEFAULT_ONLINE (now
  MHP_DEFAULT_ONLINE_TYPE_*), CRYPTO_DEV_SUN8I_CE_PRNG (removed). Added on purpose, so
  drgn can read a guest over QMP: FW_CFG_SYSFS in the six 6.12/mainline trees, KEXEC
  (selects VMCORE_INFO) in the two riscv64 trees. Not v4.6-arm64: arm64 gained kexec
  in 4.8 and the fw_cfg vmcoreinfo writer in 4.17.
- **2026-09-06** mainline -> v7.3-rc1-428-g4d7d9486c04d; stable unchanged.
- **2026-09-03** v6.12.106 -> v6.12.108; mainline v7.2-15794 -> v7.3-rc1-101.
- **2026-08-28** first download and verification.
