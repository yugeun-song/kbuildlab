#!/usr/bin/env python3
"""Check preset selection, strict Kconfig read-back and explicit local choices."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lib"))
import preset


class Presets(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="kbl-preset-test-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.state = self.root / "policy.json"
        self.config = self.root / ".config"
        (self.root / "arch/x86").mkdir(parents=True)
        (self.root / "Makefile").write_text("VERSION = 6\nPATCHLEVEL = 7\nSUBLEVEL = 1\n")
        (self.root / "arch/x86/Kconfig").write_text('config PRINTK_TIME\n\tbool "Timestamps"\n\tdepends on PRINTK\n')
        self.args = SimpleNamespace(
            arch="x86_64",
            source=self.root,
            release=None,
            storage=None,
            fragment=[],
            reset=False,
            previous=self.state,
            state=self.state,
            output=self.config,
        )

    def apply(self):
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            preset.plan(self.args)
        return log.getvalue(), json.loads(self.state.read_text())

    def test_nearest_and_explicit_release(self):
        log, state = self.apply()
        self.assertEqual(state["kernel"], "6.7.1")
        self.assertIn("preset 6.6", log)
        self.assertEqual(state["requested"]["BPF_SYSCALL"]["value"], "y")
        self.args.release = "v6.1"
        log, _ = self.apply()
        self.assertIn("preset 6.1", log)
        self.args.release = "6.2"
        with self.assertRaisesRegex(ValueError, "no x86_64 preset for 6.2"):
            self.apply()

    def test_ordered_fragments_are_saved_and_reset(self):
        first = self.root / "first.config"
        second = self.root / "second.config"
        first.write_text("CONFIG_PRINTK_TIME=y\n")
        second.write_text("# CONFIG_PRINTK_TIME is not set")
        self.args.fragment = [first, second]
        _, state = self.apply()
        self.assertEqual(state["requested"]["PRINTK_TIME"]["value"], "n")
        self.assertIn("second.config:1", state["custom"]["PRINTK_TIME"]["source"])
        self.args.fragment = []
        self.assertEqual(self.apply()[1]["requested"]["PRINTK_TIME"]["value"], "n")
        self.args.reset = True
        self.assertEqual(self.apply()[1]["requested"]["PRINTK_TIME"]["value"], "y")

    def test_readback_reports_value_and_dependency(self):
        _, state = self.apply()
        text = self.config.read_text().replace("CONFIG_PRINTK_TIME=y", "# CONFIG_PRINTK_TIME is not set")
        self.config.write_text(text)
        with self.assertRaisesRegex(
            ValueError, r"(?s)olddefconfig.*PRINTK_TIME: requested y, got n.*depends on PRINTK"
        ):
            preset.verification(state, self.root, self.config, "olddefconfig")

    def test_unknown_explicit_negative_is_an_error(self):
        custom = self.root / "unknown.config"
        custom.write_text("# CONFIG_KBUILD_TEST_ABSENT is not set\n")
        self.args.fragment = [custom]
        _, state = self.apply()
        text = self.config.read_text().replace("# CONFIG_KBUILD_TEST_ABSENT is not set\n", "")
        self.config.write_text(text)
        with self.assertRaisesRegex(ValueError, "does not define CONFIG_KBUILD_TEST_ABSENT"):
            preset.verification(state, self.root, self.config, "olddefconfig")

    def test_changed_configuration_is_rejected(self):
        self.apply()
        args = SimpleNamespace(state=self.state, source=self.root, config=self.config, stage="test", seal=True)
        with contextlib.redirect_stdout(io.StringIO()):
            preset.verify(args)
        self.config.write_text(self.config.read_text() + "CONFIG_KBUILD_TEST_EXTRA=y\n")
        guard = SimpleNamespace(state=self.state, source=self.root, config=self.config, refresh=False)
        with self.assertRaisesRegex(ValueError, "CONFIG_KBUILD_TEST_EXTRA: approved absent, got y"):
            preset.guard(guard)

    def test_update_goes_on_whatever_olddefconfig_changed(self):
        before = self.root / "before.config"
        before.write_text("CONFIG_A=y\n")
        script = (
            'source "$1/lib/common.sh"; source "$1/lib/update.sh"; '
            'root="$2"; kbl_tree_src() { echo "$root"; }; _update_report tree "$3"'
        )
        for config, report in {
            "CONFIG_A=y\n": "unchanged by this update",
            "CONFIG_A=y\nCONFIG_B=y\n": "1 new: CONFIG_B",
            "\n": "1 gone: CONFIG_A",
            "CONFIG_A=m\n": "1 changed: CONFIG_A",
        }.items():
            with self.subTest(report):
                self.config.write_text(config)
                r = subprocess.run(
                    ["bash", "-c", script, "bash", REPO, self.root, before], capture_output=True, text=True
                )
                self.assertIn(report, r.stdout)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_riscv64_objects_drop_relaxation_only_where_the_link_does(self):
        makefile = self.root / "arch/riscv/Makefile"
        makefile.parent.mkdir()
        (self.root / "Makefile").write_text("KBUILD_CFLAGS += -fno-PIE\n")
        script = (
            'source "$1/lib/common.sh"; source "$1/lib/build.sh"; root="$2"; own="$3"; '
            'kbl_tree_src() { echo "$root"; }; kbl_tree_get() { [[ "$2" != KCFLAGS ]] || echo "$own"; }; '
            '_cc_args tree "$4" "$5"'
        )
        ftrace, unrelaxed, relaxed = (
            "CONFIG_DYNAMIC_FTRACE=y\n",
            "\tLDFLAGS_vmlinux += --no-relax\n",
            "LDFLAGS_vmlinux :=\n",
        )
        for arch, config, link, own, llvm, flags in (
            ("riscv64", ftrace, unrelaxed, "", "", "-mno-relax"),
            ("riscv64", ftrace, unrelaxed, "", "1", "-mno-relax"),
            ("riscv64", ftrace, unrelaxed, "-gdwarf-4", "", "-gdwarf-4 -mno-relax"),
            ("riscv64", ftrace, unrelaxed, "-mrelax", "", "-mrelax"),
            ("riscv64", ftrace, relaxed, "", "", None),
            ("riscv64", "", unrelaxed, "", "", None),
            ("arm64", ftrace, unrelaxed, "", "", None),
        ):
            with self.subTest(arch=arch, config=config, link=link, own=own, llvm=llvm):
                self.config.write_text(config)
                makefile.write_text(link)
                r = subprocess.run(
                    ["bash", "-c", script, "bash", REPO, self.root, own, arch, llvm], capture_output=True, text=True
                )
                found = [line for line in r.stdout.splitlines() if line.startswith("KCFLAGS=")]
                self.assertEqual(found, ["KCFLAGS=" + flags] if flags else [], r.stderr)

    def test_riscv64_links_without_the_labels_no_relocation_names(self):
        (self.root / "scripts").mkdir()
        (self.root / "scripts/Makefile.vmlinux").write_text("vmlinux.unstripped: ; @echo $(LDFLAGS_vmlinux)\n")
        (self.root / "Makefile").write_text(
            "LDFLAGS_vmlinux = --emit-relocs --discard-none\n"
            "vmlinux: export LDFLAGS_vmlinux := $(LDFLAGS_vmlinux)\n"
            "vmlinux: ; @$(MAKE) -s -f scripts/Makefile.vmlinux # -fno-PIE\n"
        )
        script = (
            'source "$1/lib/common.sh"; source "$1/lib/build.sh"; root="$2"; '
            'kbl_tree_src() { echo "$root"; }; kbl_tree_get() { :; }; mapfile -t args < <(_cc_args tree "$3" ""); '
            'exec make -s -C "$root" "${args[@]}"'
        )
        relocs, bfd = "CONFIG_ARCH_VMLINUX_NEEDS_RELOCS=y", "CONFIG_LD_IS_BFD=y"
        for arch, config, flags in (
            ("riscv64", (relocs, bfd), "--emit-relocs --discard-none --discard-locals"),
            ("riscv64", (relocs, "CONFIG_LD_IS_LLD=y"), "--emit-relocs --discard-none"),
            ("riscv64", (bfd,), "--emit-relocs --discard-none"),
            ("x86_64", (relocs, bfd), "--emit-relocs --discard-none"),
        ):
            with self.subTest(arch=arch, config=config):
                self.config.write_text("".join(line + "\n" for line in config))
                r = subprocess.run(
                    ["bash", "-c", script, "bash", REPO, self.root, arch], capture_output=True, text=True
                )
                self.assertEqual(r.stdout.strip(), flags, r.stderr)


if __name__ == "__main__":
    unittest.main()
