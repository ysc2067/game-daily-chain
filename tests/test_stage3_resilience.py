"""阶段三稳健升级的离线测试：
#18 计划任务 XML 转义与校验、schtasks 失败保留 stderr；
#20 ok 自动更新的单调时钟总预算；
#11 同秒两次运行的 Run ID 去重。
全部用 mock/假对象 + 临时目录，不碰真实计划任务、游戏进程、蓝牙、HDR、Afterburner。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import sync_chain  # noqa: E402
from dashboard import control, history, log_parser  # noqa: E402
from tests.test_wrapper_results import load_script  # noqa: E402

NS = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"


class TempCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def patch(self, target, name, *args, **kw):
        p = mock.patch.object(target, name, *args, **kw)
        self.addCleanup(p.stop)
        return p.start()


# ---------------- #18 计划任务 XML ----------------
class TaskXmlTests(TempCase):
    CHAINER = r"D:\Tools & 工具\千机链 <新> v1.3"
    REPO = r"D:\代码 & 脚本\script-chain-dashboard"

    def setUp(self):
        super().setUp()
        self.patch(sync_chain, "MACHINE", {"CHAINER": self.CHAINER, "REPO": self.REPO, "USERNAME": "PC\\张三&李四"})
        self.patch(sync_chain, "PATH_KEYS", ["CHAINER", "REPO"])
        self.out = self.patch(sync_chain, "RENDERED_TASKS", self.tmp / "rendered")
        self.chain = self.patch(sync_chain, "CHAIN", self.tmp / "chain")
        # 用仓库里真实的计划任务模板（只读复制到临时目录）
        shutil.copytree(ROOT / "chain" / "scheduled_tasks", self.chain / "scheduled_tasks")

    def silent_render(self):
        with mock.patch("builtins.print"):
            sync_chain.render_tasks()

    def test_rendered_tasks_are_valid_xml_with_escaped_paths(self):
        self.silent_render()
        for name in sync_chain.TASKS:
            with self.subTest(task=name):
                raw = (self.out / f"{name}.xml").read_bytes()
                self.assertTrue(raw.startswith(b"\xff\xfe"))  # schtasks 要 UTF-16 LE + BOM
                text = raw[2:].decode("utf-16-le")
                self.assertIn('encoding="UTF-16"', text)
                self.assertIn("&amp;", text)
                root = ET.fromstring(text)  # 结构合法
                self.assertEqual(root.find(f"{NS}Principals/{NS}Principal/{NS}UserId").text, "PC\\张三&李四")
                # 模板里用到的路径，解析回来是原始值（转义被 XML 解析器还原）
                template = (self.chain / "scheduled_tasks" / f"{name}.xml").read_text(encoding="utf-8")
                all_text = "".join(root.itertext())
                for key, raw_path in (("CHAINER", self.CHAINER), ("REPO", self.REPO)):
                    if "{{%s" % key in template:
                        self.assertIn(raw_path.replace("\\", "/") if "{{%s|/}}" % key in template
                                      and "{{%s}}" % key not in template else raw_path, all_text)

    def test_start_task_command_roundtrips_raw_path(self):
        self.silent_render()
        text = (self.out / "启动.xml").read_bytes()[2:].decode("utf-16-le")
        self.assertIn("&lt;新&gt;", text)
        cmd = ET.fromstring(text).find(f"{NS}Actions/{NS}Exec/{NS}Command").text
        self.assertEqual(cmd, f'"{self.CHAINER}\\OneDragon ScriptChainer Runner.exe"')

    def test_export_templatize_recognizes_escaped_paths(self):
        rendered = sync_chain.render_task_xml((self.chain / "scheduled_tasks" / "启动.xml").read_text(encoding="utf-8"))
        back = sync_chain.templatize(rendered.replace('encoding="UTF-16"', 'encoding="UTF-8"'), xml=True)
        self.assertIn("{{CHAINER}}", back)
        self.assertNotIn("&amp;", back.split("<Command>")[1].split("</Command>")[0])

    def test_invalid_template_raises_and_writes_nothing(self):
        bad = self.chain / "scheduled_tasks" / sync_chain.TASKS[-1]
        bad.with_suffix(".xml").write_text('<?xml version="1.0" encoding="UTF-8"?><Task><Exec></Task>',
                                           encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "不合法"):
            self.silent_render()
        self.assertEqual(list(self.out.glob("*.xml")), [])

    def test_plain_render_does_not_escape(self):
        # 普通脚本模板（非 XML）里的路径保持原样
        self.assertEqual(sync_chain.render("{{CHAINER}}"), self.CHAINER)
        self.assertEqual(sync_chain.render("{{CHAINER}}", xml=True),
                         r"D:\Tools &amp; 工具\千机链 &lt;新&gt; v1.3")


# ---------------- #18 schtasks 失败保留 stderr ----------------
class SchtasksErrorTests(TempCase):
    def fake_run(self, rc, stdout=b"", stderr=b""):
        calls = []

        def run(cmd, **kw):
            calls.append((cmd, kw))
            return SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)
        self.patch(control.subprocess, "run", side_effect=run)
        return calls

    def test_stderr_reason_and_return_code_kept(self):
        self.patch(control, "_LEGACY_ENCODINGS", ("gbk",))
        calls = self.fake_run(1, stderr="错误: 拒绝访问。".encode("gbk"))
        with self.assertRaises(RuntimeError) as cm:
            control._schtasks_run("千机链停止")
        msg = str(cm.exception)
        self.assertIn("拒绝访问", msg)
        self.assertIn("返回码 1", msg)
        self.assertIn("千机链停止", msg)
        self.assertEqual(calls[0][0], ["schtasks", "/run", "/tn", "千机链停止"])
        self.assertTrue(calls[0][1]["capture_output"])

    def test_utf8_and_utf16_outputs_decoded(self):
        cases = [("错误: 系统找不到指定的文件。".encode("utf-8-sig"), "找不到指定的文件"),
                 ("错误: 任务不存在".encode("utf-8"), "任务不存在"),
                 (b"\xff\xfe" + "ERROR: Access is denied.".encode("utf-16-le"), "Access is denied")]
        for raw, want in cases:
            with self.subTest(want=want), mock.patch.object(
                    control.subprocess, "run",
                    return_value=SimpleNamespace(returncode=2147942402, stdout=b"", stderr=raw)):
                with self.assertRaisesRegex(RuntimeError, want):
                    control._schtasks_run("启动")

    def test_stdout_and_stderr_both_kept(self):
        self.fake_run(5, stdout="信息: 正在尝试".encode("utf-8"), stderr="错误: 拒绝访问".encode("utf-8"))
        with self.assertRaises(RuntimeError) as cm:
            control._schtasks_run("启动")
        self.assertIn("拒绝访问", str(cm.exception))
        self.assertIn("正在尝试", str(cm.exception))
        self.assertLess(str(cm.exception).index("拒绝访问"), str(cm.exception).index("正在尝试"))

    def test_empty_output_still_reports_code(self):
        self.fake_run(3)
        with self.assertRaisesRegex(RuntimeError, "返回码 3.*没有输出"):
            control._schtasks_run("启动")

    def test_success_does_not_raise(self):
        self.fake_run(0, stdout=b"SUCCESS")
        control._schtasks_run("启动")

    def test_decode_helper_never_raises(self):
        for raw in (None, b"", "已是文本", b"\xff\xfe\x00", b"\x80\x81\xfe\xff\xc3"):
            self.assertIsInstance(control._decode_output(raw), str)


# ---------------- #20 ok 自动更新总预算 ----------------
class OkUpdateBudgetTests(TempCase):
    def setUp(self):
        super().setUp()
        self.mod = load_script("script_chain/scripts/ok_auto_update.py")
        self.mod.subprocess = SimpleNamespace()  # 测试不许启动真实程序
        self.mod._git_exe = lambda: "git"
        self.mod.OK_ROOTS = {"ok-ww": str(self.tmp / "ok-ww")}
        self.now = 0.0
        self.calls = []
        self.mod._run = self.fake_run
        self.messages = []
        self.up = u = self.mod.OkUpdater("ok-ww", self.messages.append, budget_seconds=1000, clock=self.clock)
        for d in (u.repo, u.working, u.python, u.state_path.parent):
            d.mkdir(parents=True)
        (u.python / "id.txt").write_text("旧", encoding="utf-8")
        (u.working / "main.py").write_text("v1", encoding="utf-8")
        (u.working / "requirements.txt").write_text("a==1", encoding="utf-8")
        u.app_json.write_text(json.dumps({"current_version": "v1.0.0"}), encoding="utf-8")
        u._tracked = lambda tag: set()
        u._smoke_test = mock.Mock(return_value=True)
        u._export = self.export

    def clock(self):
        return self.now

    def fake_run(self, cmd, timeout, cwd=None, stdout=None):
        self.calls.append((list(cmd), timeout))
        return SimpleNamespace(returncode=0, stdout=b"v1.0.0\nv2.0.0\n" if cmd[-1] == "tag" else b"")

    def export(self, tag):
        dest = self.up.staging_root / tag
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        (dest / "main.py").write_text(tag[:2], encoding="utf-8")
        (dest / "requirements.txt").write_text("a==1" if tag == "v1.0.0" else "a==2", encoding="utf-8")
        return dest

    def make_python(self, path, name):
        shutil.rmtree(path, ignore_errors=True)
        path.mkdir()
        (path / "id.txt").write_text(name, encoding="utf-8")

    def state(self):
        return (((self.up.python / "id.txt").read_text(encoding="utf-8")),
                (self.up.working / "main.py").read_text(encoding="utf-8"),
                json.loads(self.up.app_json.read_text(encoding="utf-8"))["current_version"])

    def test_within_budget_updates_normally(self):
        self.up._build_python = lambda req: self.make_python(self.up.python_new, "新") or True
        self.up.run()
        self.assertEqual(self.state(), ("新", "v2", "v2.0.0"))
        fetch = next(t for c, t in self.calls if "fetch" in c)
        self.assertEqual(fetch, 300)  # 预算充足：用子步骤自己的上限

    def test_budget_exhausted_before_switch_keeps_old_version(self):
        self.up._build_python = lambda req: self.make_python(self.up.python_new, "新") or True

        def slow_smoke(*_):
            self.now = 950.0  # 冒烟测试后只剩 50 秒，不够切换预留
            return True
        self.up._smoke_test = slow_smoke
        self.up.run()
        self.assertEqual(self.state(), ("旧", "v1", "v1.0.0"))
        self.assertFalse(self.up.python_new.exists())
        self.assertFalse(self.up.python_prev.exists())
        self.assertFalse(self.up.state_path.exists())  # 没记"已更新"，也没拉黑这个版本
        self.assertTrue(any("预算" in m and "继续使用当前版本" in m for m in self.messages), self.messages)
        self.assertFalse(any("checkout" in c for c, _ in self.calls))

    def test_substep_timeout_is_clamped_to_remaining_budget(self):
        self.up._deadline = 400.0
        self.up._git("fetch", "origin", timeout=300)
        self.assertEqual(self.calls[-1][1], 400 - self.mod.SWITCH_RESERVE_SECONDS)
        self.now = 390.0
        with self.assertRaises(self.mod.UpdateBudgetExceeded):
            self.up._git("tag")
        self.assertEqual(len(self.calls), 1)  # 预算用完就不再启动子进程

    def test_pip_timeout_from_budget_abandons_update(self):
        def pip_timeout(cmd, timeout, cwd=None, stdout=None):
            if "pip" in cmd:
                self.now = 1000.0
                raise self.mod.TimeoutExpired(cmd, timeout)
            return self.fake_run(cmd, timeout, cwd, stdout)
        self.mod._run = pip_timeout
        self.up.run()
        self.assertEqual(self.state(), ("旧", "v1", "v1.0.0"))
        self.assertFalse(self.up.python_new.exists())
        self.assertTrue(any("预算" in m for m in self.messages), self.messages)

    def test_own_cap_timeout_still_reported_as_error(self):
        def fetch_timeout(cmd, timeout, cwd=None, stdout=None):
            raise self.mod.TimeoutExpired(cmd, timeout)  # 预算还很充足，是子步骤自己卡死
        self.mod._run = fetch_timeout
        with self.assertRaises(self.mod.TimeoutExpired):
            self.up.run()

    def test_switch_phase_not_interrupted_by_budget(self):
        self.up._build_python = lambda req: self.make_python(self.up.python_new, "新") or True
        real_overlay = self.up._overlay

        def slow_overlay(*a):
            self.now = 5000.0  # 切换途中超出预算：不能半途而废
            return real_overlay(*a)
        self.up._overlay = slow_overlay
        self.up.run()
        self.assertEqual(self.state(), ("新", "v2", "v2.0.0"))
        checkout = next(t for c, t in self.calls if "checkout" in c)
        self.assertEqual(checkout, 120)
        self.assertIs(json.loads(self.up.state_path.read_text(encoding="utf-8"))["pending_first_run"], True)

    def test_timeout_after_switch_started_is_not_reported_as_abandoned(self):
        self.up._build_python = lambda req: self.make_python(self.up.python_new, "新") or True

        def checkout_timeout(cmd, timeout, cwd=None, stdout=None):
            if "checkout" in cmd:
                self.now = 5000.0  # 切换已开始、预算也过了：不能谎称"放弃更新"
                raise self.mod.TimeoutExpired(cmd, timeout)
            return self.fake_run(cmd, timeout, cwd, stdout)
        self.mod._run = checkout_timeout
        with self.assertRaises(self.mod.TimeoutExpired):
            self.up.run()
        self.assertFalse(any("放弃本次更新" in m for m in self.messages), self.messages)

    def test_update_all_shares_one_deadline(self):
        seen = []

        class FakeUpdater:
            def __init__(self, app, say, budget_seconds, clock, deadline):
                seen.append((app, budget_seconds, deadline))

            def run(self):
                pass
        self.mod.OkUpdater = FakeUpdater
        self.mod.update_all(lambda _m: None, budget_seconds=100, clock=lambda: 5.0)
        self.assertEqual(seen, [("ok-ww", 100, 105.0), ("ok-nte", 100, 105.0)])

    def test_default_budget_is_thirty_minutes(self):
        self.assertEqual(self.mod.DEFAULT_BUDGET_SECONDS, 1800)
        self.assertLess(self.mod.SWITCH_RESERVE_SECONDS, self.mod.DEFAULT_BUDGET_SECONDS)


# ---------------- #11 同秒两次运行 ----------------
HEAD = "[{t}.618] [runner_logging.py 51] [INFO]: runner log file: D:\\x\\script_chainer_runner.log\n"


def L(t, msg):
    return f"[{t}.000] [script_runner.py 128] [INFO]: {msg}\n"


def one_run(t, step):
    return (HEAD.format(t=t) + L(t, f"执行 Python 脚本 {step}...")
            + L(t, f"Python 脚本执行完成 {step}") + L(t, "已完成全部脚本"))


class SameSecondRunIdTests(TempCase):
    LOG = one_run("05:01:00", "甲") + one_run("05:01:00", "乙") + one_run("05:01:00", "丙") + one_run("05:01:01", "丁")

    def test_parse_suffixes_duplicate_ids(self):
        runs = log_parser.parse(self.LOG, "2026-12-01")
        self.assertEqual([r["id"] for r in runs],
                         ["20261201-050100", "20261201-050100_2", "20261201-050100_3", "20261201-050101"])
        self.assertEqual([r["steps"][0]["name"] for r in runs], ["甲", "乙", "丙", "丁"])

    def test_single_run_keeps_legacy_id(self):
        runs = log_parser.parse(one_run("04:01:03", "x"), "2026-11-08")
        self.assertEqual(runs[0]["id"], "20261108-040103")

    def test_sort_key_orders_legacy_and_suffixed_ids(self):
        ids = ["20261201-050101", "20261201-050100_10", "20261201-050100_2", "20261130-235959", "20261201-050100"]
        self.assertEqual(sorted(ids, key=history.run_sort_key),
                         ["20261130-235959", "20261201-050100", "20261201-050100_2",
                          "20261201-050100_10", "20261201-050101"])

    def test_history_keeps_both_runs(self):
        self.patch(history, "HISTORY_FILE", self.tmp / "data" / "history.json")
        self.patch(history, "_cache", {"current_sig": None, "current_runs": [], "alive": None})
        logs = self.patch(history.paths, "LOG_DIR", self.tmp / "log")
        logs.mkdir()
        (logs / f"{history.paths.RUNNER_LOG_PREFIX}.2026-12-01").write_text(self.LOG, encoding="utf-8")
        runs = history.all_runs(False)
        self.assertEqual([r["steps"][0]["name"] for r in runs], ["甲", "乙", "丙", "丁"])
        store = json.loads(history.HISTORY_FILE.read_text(encoding="utf-8"))
        self.assertEqual(len(store["runs"]), 4)
        self.assertEqual(history.find_run("20261201-050100_2", False)["steps"][0]["name"], "乙")

    def test_history_reads_old_store_with_legacy_ids(self):
        f = self.patch(history, "HISTORY_FILE", self.tmp / "history.json")
        self.patch(history, "_cache", {"current_sig": None, "current_runs": [], "alive": None})
        logs = self.patch(history.paths, "LOG_DIR", self.tmp / "log")
        logs.mkdir()
        old = {rid: {"id": rid, "steps": []} for rid in ("20261129-050100", "20261128-050100")}
        f.write_text(json.dumps({"parsed_files": [], "runs": old}), encoding="utf-8")
        self.assertEqual([r["id"] for r in history.all_runs(False)], ["20261128-050100", "20261129-050100"])


if __name__ == "__main__":
    unittest.main()
