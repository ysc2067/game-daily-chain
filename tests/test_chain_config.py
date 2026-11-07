import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from dashboard import chain_config as cc
from dashboard import paths


class ChainConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = self.tmp / "01.yml"
        shutil.copy2(paths.CHAIN_CONFIG, self.cfg)
        self.backups = self.tmp / "bk"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_list_steps_labels(self):
        steps = cc.list_steps(self.cfg)
        labels = [s["label"] for s in steps]
        self.assertIn("原神", labels)
        self.assertIn("鸣潮", labels)
        self.assertEqual(steps[0]["kind"], "python")

    def test_reorder_toggle_timeout_roundtrip_keeps_fields(self):
        before = cc.load(self.cfg)
        steps = cc.list_steps(self.cfg)
        changes = [{"key": s["key"], "enabled": s["enabled"], "timeout_minutes": s["timeout_minutes"]} for s in steps]
        changes[2], changes[3] = changes[3], changes[2]
        changes[2]["enabled"] = False
        changes[2]["timeout_minutes"] = 45
        cc.save_changes(changes, self.cfg, self.backups)
        after = cc.load(self.cfg)
        self.assertEqual(after[2]["script_path"], before[3]["script_path"])
        self.assertFalse(after[2]["enabled"])
        self.assertEqual(after[2]["run_timeout_seconds"], 2700)
        # 其它字段原样保留
        for a in after:
            b = next(x for x in before if x["script_path"] == a["script_path"])
            for k in b:
                if k not in ("enabled", "run_timeout_seconds"):
                    self.assertEqual(a[k], b[k], k)
        self.assertEqual(len(list(self.backups.glob("*.yml"))), 1)
        # 文件仍是千机链能读的结构
        self.assertIn("script_list", yaml.safe_load(self.cfg.read_text(encoding="utf-8")))

    def test_rejects_mismatched_keys(self):
        steps = cc.list_steps(self.cfg)
        with self.assertRaises(ValueError):
            cc.save_changes([{"key": s["key"]} for s in steps[:-1]], self.cfg, self.backups)

    def test_rejects_bad_timeout(self):
        steps = cc.list_steps(self.cfg)
        changes = [{"key": s["key"]} for s in steps]
        changes[0]["timeout_minutes"] = 0
        with self.assertRaises(ValueError):
            cc.save_changes(changes, self.cfg, self.backups)


if __name__ == "__main__":
    unittest.main()
