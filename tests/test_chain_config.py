"""chain_config 读写测试：用仓库内合成的最小 01.yml 样例，完全离线，不依赖本机装好的千机链。"""
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from dashboard import chain_config as cc


def _item(name, stype, path, proc="", game="", timeout=600, enabled=True, args=""):
    return {
        "display_name": name, "script_type": stype, "script_path": path,
        "script_process_name": proc, "game_process_name": game, "run_timeout_seconds": timeout,
        "check_done": "script_closed" if stype == "external" else "", "kill_script_after_done": stype == "external",
        "kill_game_after_done": stype == "external", "script_arguments": args, "notify_start": False,
        "notify_done": False, "notify_log_interval": 0, "enabled": enabled, "attach_direction": "",
    }


# 合成样例：结构同千机链 01.yml，路径都是假的（含空格和中文，覆盖路径规范化）
SAMPLE = {"script_list": [
    _item("开跑前准备", "python", r"X:\千机链\config\script_chain\scripts\01_cleanup.py", timeout=120),
    _item("检查并更新脚本", "python", r"X:\千机链\config\script_chain\scripts\02_update.py", timeout=3600),
    _item("原神", "external", r"X:\ok ww\python\bgi-daily.exe", "bgi-daily.exe", "YuanShen.exe", 7200,
          args="-I X:/千机链/config/script_chain/scripts/bgi_retry.py"),
    _item("鸣潮", "external", r"X:\ok ww\python\ok-ww-daily.exe", "ok-ww-daily.exe",
          "Client-Win64-Shipping.exe", 9600, args="-I X:/ok ww/automation/daily_retry.py"),
    _item("", "external", r"X:\mab\mab.exe", "mab.exe", "BH3.exe", 1800, enabled=False),
    _item("收尾", "python", r"X:\千机链\config\script_chain\scripts\99_finish.py", timeout=120),
]}


def write_sample(path: Path) -> None:
    path.write_text(yaml.safe_dump(SAMPLE, allow_unicode=True, sort_keys=False), encoding="utf-8")


class ChainConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = self.tmp / "01.yml"
        write_sample(self.cfg)
        self.backups = self.tmp / "bk"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_list_steps_labels(self):
        steps = cc.list_steps(self.cfg)
        labels = [s["label"] for s in steps]
        self.assertIn("原神", labels)
        self.assertIn("鸣潮", labels)
        self.assertEqual(len(steps), len(SAMPLE["script_list"]))
        self.assertEqual(steps[0]["kind"], "python")
        self.assertEqual(steps[2]["kind"], "game")
        self.assertFalse(steps[4]["enabled"])
        self.assertEqual(steps[3]["timeout_minutes"], 160)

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

    def test_sample_does_not_touch_installed_chainer(self):
        """离线：样例只在临时目录里，不读本机千机链配置。"""
        from dashboard import paths
        self.assertNotEqual(self.cfg.resolve(), Path(paths.CHAIN_CONFIG).resolve())
        self.assertTrue(str(self.cfg.resolve()).startswith(str(self.tmp.resolve())))


if __name__ == "__main__":
    unittest.main()
