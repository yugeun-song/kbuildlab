#!/usr/bin/env python3
"""Check preset selection, strict Kconfig read-back and explicit local choices."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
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


if __name__ == "__main__":
    unittest.main()
