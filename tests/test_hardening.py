"""控制台、单独运行、自动更新、历史、备份与检查脚本的加固测试。

全部离线：只用假对象和临时目录，不碰真实蓝牙、HDR、Afterburner、游戏进程和计划任务。
"""
import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import psutil
import yaml

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import run_step_task  # noqa: E402
import sync_chain  # noqa: E402
import tool_configs  # noqa: E402
from dashboard import control, history, state  # noqa: E402
from tests.test_wrapper_results import load_script  # noqa: E402


class TempCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def patch(self, target, name, *args, **kw):
        p = mock.patch.object(target, name, *args, **kw)
        self.addCleanup(p.stop)
        return p.start()

    def silent(self, fn, *args):
        """运行 fn，返回（返回值, 标准输出, 标准错误）。"""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return fn(*args), out.getvalue(), err.getvalue()


# ---------------- 控制台：步骤对应与"等待" ----------------
class StateTests(TempCase):
    @staticmethod
    def cfg(key, label, path):
        from dashboard import chain_config
        return {"key": chain_config.step_key(path), "label": label, "display_name": label, "script_name": key,
                "script_path": path, "enabled": True, "kind": "game", "game_process": key}

    def setUp(self):
        super().setUp()
        self.bgi = self.cfg("bgi", "原神", r"D:\ok-ww\python\bgi-daily.exe")
        self.ww = self.cfg("ww", "鸣潮", r"D:\ok-ww\python\ok-ww-daily.exe")
        self.nte = self.cfg("nte", "异环", r"D:\ok-nte\python\ok-nte-daily.exe")
        self.steps = [self.bgi, self.ww, self.nte]

    def match(self, path):
        return state._match_key({"script_path": path, "name": "x"}, self.steps)

    def test_exact_path_wins_in_shared_folder(self):
        self.assertEqual(self.match(r"D:\ok-ww\python\ok-ww-daily.exe"), self.ww["key"])
        self.assertEqual(self.match(r"d:\OK-WW\python\BGI-daily.exe"), self.bgi["key"])

    def test_shared_folder_is_not_guessed(self):
        self.assertIsNone(self.match(r"D:\ok-ww\python\pythonw.exe"))

    def test_single_candidate_folder_still_matches(self):
        self.assertEqual(self.match(r"D:\ok-nte\python\pythonw.exe"), self.nte["key"])

    def build(self, kind):
        def rec(step, status):
            return {"script_path": step["script_path"], "name": step["script_name"], "status": status, "reason": "",
                    "start": "05:00:00", "end": "" if status == "running" else "05:10:00", "attempts": 1,
                    "kind": "external"}

        def run(rid, kind, steps, running):
            return {"id": rid, "date": "2026-12-01", "start": "05:00:00", "end": "", "kind": kind,
                    "running": running, "finished": not running, "steps": steps}
        runs = [run("1", "full", [rec(self.bgi, "success"), rec(self.ww, "failed")], False),
                run("2", kind, [rec(self.nte, "running")], True)]
        self.patch(state.control, "runner_alive", return_value=True)
        self.patch(state.control, "is_admin", return_value=False)
        self.patch(state.control, "next_run", return_value="")
        self.patch(state.chain_config, "list_steps", return_value=self.steps)
        self.patch(state.history, "all_runs", return_value=runs)
        self.patch(state.details, "maintenance_entries", return_value=[])
        return {c["label"]: c["result"]["status"] for c in state.build_state()["cards"]}

    def test_single_run_keeps_other_results(self):
        self.assertEqual(self.build("debug"), {"原神": "success", "鸣潮": "failed", "异环": "running"})

    def test_full_run_shows_pending_steps_as_waiting(self):
        self.assertEqual(self.build("full"), {"原神": "waiting", "鸣潮": "waiting", "异环": "running"})


# ---------------- 停止 ----------------
class StopTests(TempCase):
    def setUp(self):
        super().setUp()
        self.restore = self.patch(control, "restore_hdr")
        self.admin = self.patch(control, "is_admin", return_value=True)
        self.schtasks = self.patch(control, "_schtasks_run")
        self.patch(control.time, "sleep")
        self.child, self.runner = mock.Mock(), mock.Mock()
        self.runner.children.return_value = [self.child]
        self.runners = self.patch(control, "runner_processes", return_value=[self.runner])
        self.wait = self.patch(control.psutil, "wait_procs", return_value=([], []))

    def test_admin_stop_reports_done_and_restores(self):
        self.assertEqual(control.stop(), "已停止运行")
        self.child.kill.assert_called_once()
        self.runner.kill.assert_called_once()
        self.wait.assert_called_once_with([self.child, self.runner], timeout=10)
        self.restore.assert_called_once()

    def test_admin_stop_reports_survivors(self):
        self.child.kill.side_effect = psutil.AccessDenied()
        self.wait.return_value = ([self.runner], [self.child])
        with self.assertRaisesRegex(RuntimeError, "停止未完成，仍有 1 个进程"):
            control.stop()
        self.restore.assert_not_called()

    def test_no_runner_does_not_touch_devices(self):
        self.runners.return_value = []
        with self.assertRaisesRegex(RuntimeError, "当前没有在运行"):
            control.stop()
        self.restore.assert_not_called()

    def test_normal_user_failures_do_not_touch_devices(self):
        self.admin.return_value = False
        with self.assertRaisesRegex(RuntimeError, "还没退出"):  # 计划任务触发了，但调度器没退出
            control.stop()
        self.schtasks.side_effect = RuntimeError("启动计划任务失败")
        with self.assertRaisesRegex(RuntimeError, "启动计划任务失败"):
            control.stop()
        self.restore.assert_not_called()
        self.runner.kill.assert_not_called()

    def test_normal_user_success_restores(self):
        self.admin.return_value = False
        self.runners.side_effect = [[self.runner], [self.runner], []]
        self.assertEqual(control.stop(), "已停止运行")
        self.schtasks.assert_called_once_with(control.paths.STOP_TASK)
        self.restore.assert_called_once()


# ---------------- 单独运行 ----------------
class RunStepTests(TempCase):
    PREPARE = ["prepare", "hdr_off_for_run", "bt_off_for_run", "ensure_resolutions"]
    RESTORE = ["hdr_restore_after_run", "bt_restore_after_run", "show_osd"]

    def setUp(self):
        super().setUp()
        self.calls = []
        self.broken = set()
        self.pc = {name: self.action(name) for name in self.PREPARE + self.RESTORE}
        self.request = self.patch(run_step_task, "REQUEST", self.tmp / "request.json")
        self.patch(run_step_task, "_pc_prepare", side_effect=lambda: self.pc)
        self.guard = self.patch(run_step_task, "_mab_patch_guard")
        self.run_cmd = mock.Mock(side_effect=lambda *a, **k: (self.calls.append("run"), SimpleNamespace(returncode=5))[1])
        self.patch(run_step_task, "subprocess", SimpleNamespace(run=self.run_cmd))
        self.list_steps = self.patch(run_step_task.chain_config, "list_steps", return_value=[
            {"index": 2, "game_process": "YuanShen.exe"}, {"index": 7, "game_process": "BH3.exe"}])
        # 不碰真实互斥量和进程列表
        self.patch(run_step_task, "_make_lock",
                   return_value=SimpleNamespace(acquire=lambda: True, release=lambda: None))
        self.patch(run_step_task, "_runner_alive", return_value=False)

    def action(self, name):
        def fn(_say):
            self.calls.append(name)
            if name in self.broken:
                raise RuntimeError(f"{name} 出错")
        return fn

    def start(self, index=2, requested_at=None):
        at = run_step_task.time.time() if requested_at is None else requested_at
        self.request.write_text(json.dumps({"index": index, "requested_at": at}), encoding="utf-8")
        return self.silent(run_step_task.main)[0]

    def test_normal_order_and_return_code(self):
        self.assertEqual(self.start(), 5)
        self.assertEqual(self.calls, [*self.PREPARE, "run", *self.RESTORE])
        self.assertEqual(self.run_cmd.call_args[0][0][-2:], ["--debug-index", "2"])

    def test_any_preparation_error_still_restores_everything(self):
        for name in self.PREPARE:
            with self.subTest(name=name):
                self.calls.clear()
                self.broken = {name}
                with self.assertRaisesRegex(RuntimeError, name):
                    self.start()
                self.assertEqual(self.calls[-3:], self.RESTORE)
                self.assertNotIn("run", self.calls)

    def test_runner_error_still_restores(self):
        self.run_cmd.side_effect = OSError("找不到程序")
        with self.assertRaises(OSError):
            self.start()
        self.assertEqual(self.calls, [*self.PREPARE, *self.RESTORE])

    def test_one_restore_error_does_not_block_others(self):
        self.broken = set(self.RESTORE)
        self.assertEqual(self.start(), 5)
        self.assertEqual(self.calls[-3:], self.RESTORE)

    def test_guard_only_for_bh3(self):
        self.start(2)
        self.guard.assert_not_called()
        self.start(7)
        self.guard.assert_called_once()

    def test_unreadable_chain_config_skips_guard_but_runs(self):
        self.list_steps.side_effect = yaml.YAMLError("配置坏了")
        self.assertEqual(self.start(7), 5)
        self.guard.assert_not_called()

    def test_missing_prepare_script_still_runs(self):
        self.pc = None
        self.assertEqual(self.start(), 5)
        self.assertEqual(self.calls, ["run"])

    def test_missing_or_old_request_does_nothing(self):
        self.assertEqual(self.silent(run_step_task.main)[0], 1)
        self.assertEqual(self.start(requested_at=0), 2)
        self.assertEqual(self.calls, [])


# ---------------- ok 自动更新 ----------------
class OkUpdateTests(TempCase):
    def setUp(self):
        super().setUp()
        self.mod = load_script("script_chain/scripts/ok_auto_update.py")
        self.mod.subprocess = SimpleNamespace()  # 测试不许启动真实程序
        self.mod._git_exe = lambda: "git"
        self.mod.OK_ROOTS = {"ok-ww": str(self.tmp / "ok-ww")}
        self.messages = []
        self.up = u = self.mod.OkUpdater("ok-ww", self.messages.append)
        for d in (u.repo, u.working, u.python, u.state_path.parent):
            d.mkdir(parents=True)
        (u.python / "id.txt").write_text("旧", encoding="utf-8")
        (u.working / "main.py").write_text("v1", encoding="utf-8")
        (u.working / "requirements.txt").write_text("a==1", encoding="utf-8")
        u.app_json.write_text(json.dumps({"current_version": "v1.0.0"}), encoding="utf-8")
        u._git = mock.Mock(side_effect=lambda *a, **k: SimpleNamespace(
            returncode=0, stdout=b"v1.0.0\nv2.0.0\n" if a == ("tag",) else b""))
        u._tracked = lambda tag: set()
        u._smoke_test = mock.Mock(return_value=True)
        u._export = self.export
        u._build_python = lambda req: self.make_python(u.python_new, "新") or True

    def make_python(self, path, name):
        shutil.rmtree(path, ignore_errors=True)
        path.mkdir()
        (path / "id.txt").write_text(name, encoding="utf-8")

    def export(self, tag):
        dest = self.up.staging_root / tag
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        (dest / "main.py").write_text(tag[:2], encoding="utf-8")
        (dest / "requirements.txt").write_text("a==1" if tag == "v1.0.0" else "a==2", encoding="utf-8")
        return dest

    def python_id(self, path=None):
        return ((path or self.up.python) / "id.txt").read_text(encoding="utf-8")

    def code(self):
        return (self.up.working / "main.py").read_text(encoding="utf-8")

    def version(self):
        return json.loads(self.up.app_json.read_text(encoding="utf-8"))["current_version"]

    def saved(self):
        return json.loads(self.up.state_path.read_text(encoding="utf-8"))

    def fail_rename(self, n):
        """第 n 次改名失败（像目录被占用那样），其它照常。只换这个模块里的 os.rename。"""
        real, count = self.mod.os.rename, 0

        def rename(a, b):
            nonlocal count
            count += 1
            if count == n:
                raise PermissionError("目录被占用")
            real(a, b)
        self.mod.os = SimpleNamespace(rename=rename, path=self.mod.os.path)

    def assert_still_old(self):
        self.assertEqual((self.python_id(), self.code(), self.version()), ("旧", "v1", "v1.0.0"))
        self.assertFalse(self.up.state_path.exists())

    def test_update_success_marks_pending_first_run(self):
        self.up.run()
        self.assertEqual((self.python_id(), self.code(), self.version()), ("新", "v2", "v2.0.0"))
        self.assertEqual(self.python_id(self.up.python_prev), "旧")
        self.assertIs(self.saved()["pending_first_run"], True)

    def test_second_rename_failure_puts_old_python_back(self):
        self.make_python(self.up.python_new, "新")
        self.fail_rename(2)
        with self.assertRaises(PermissionError):
            self.up._swap_python()
        self.assertEqual(self.python_id(), "旧")
        self.assertFalse(self.up.python_prev.exists())

    def test_python_swap_failure_leaves_old_version_untouched(self):
        for n in (1, 2):
            with self.subTest(rename=n):
                real_os = self.mod.os
                self.fail_rename(n)
                with self.assertRaises(PermissionError):
                    self.up.run()
                self.mod.os = real_os
                self.assert_still_old()

    def test_overlay_failure_puts_old_python_back(self):
        self.up._overlay = mock.Mock(side_effect=RuntimeError("ls-tree 失败"))
        with self.assertRaisesRegex(RuntimeError, "ls-tree"):
            self.up.run()
        self.assert_still_old()
        self.assertFalse(self.up.python_prev.exists())

    def updated_state(self, ok, **changes):
        """装好 v2.0.0 之后、下次开跑前的样子；ok 是上一次运行结果。"""
        self.up.run()
        st = {**self.saved(), **changes}
        self.up._save_state({k: v for k, v in st.items() if v is not None})
        self.up.result_path.write_text(json.dumps(
            {"version": "v2.0.0", "ok": ok, "time": "9999-01-01T00:00:00"}), encoding="utf-8")

    def rollback(self):
        return self.up._maybe_rollback(self.saved(), "v2.0.0")

    def test_first_run_failure_rolls_back(self):
        self.updated_state(False)
        self.assertEqual(self.rollback(), "v1.0.0")
        self.assertEqual((self.python_id(), self.code(), self.version()), ("旧", "v1", "v1.0.0"))
        self.assertIs(self.saved()["pending_first_run"], False)
        self.assertEqual(self.saved()["bad_versions"], ["v2.0.0"])

    def test_success_clears_pending_and_later_failure_does_not_roll_back(self):
        self.updated_state(True)
        self.assertEqual(self.rollback(), "v2.0.0")
        self.assertIs(self.saved()["pending_first_run"], False)
        self.up.result_path.write_text(json.dumps(
            {"version": "v2.0.0", "ok": False, "time": "9999-01-02T00:00:00"}), encoding="utf-8")
        self.assertEqual(self.rollback(), "v2.0.0")
        self.assertEqual((self.python_id(), self.code()), ("新", "v2"))

    def test_maintenance_keeps_watching(self):
        self.updated_state(None)
        self.assertEqual(self.rollback(), "v2.0.0")
        self.assertIs(self.saved()["pending_first_run"], True)

    def test_old_state_without_flag_does_not_roll_back(self):
        self.updated_state(False, pending_first_run=None)
        self.assertNotIn("pending_first_run", self.saved())
        self.assertEqual(self.rollback(), "v2.0.0")

    def test_rollback_rename_failure_keeps_a_python(self):
        self.updated_state(False)
        self.fail_rename(2)
        with self.assertRaises(PermissionError):
            self.rollback()
        self.assertEqual(self.python_id(), "新")
        self.assertIs(self.saved()["pending_first_run"], True)  # 没回滚成，下次再试


# ---------------- 历史 ----------------
class HistoryTests(TempCase):
    LOG = ("[05:01:00.000] [runner_logging.py 51] [INFO]: runner log file: x\n"
           "[05:01:01.000] [script_runner.py 128] [INFO]: 已完成全部脚本\n")

    def setUp(self):
        super().setUp()
        self.file = self.patch(history, "HISTORY_FILE", self.tmp / "data" / "history.json")
        self.patch(history, "_cache", {"current_sig": None, "current_runs": [], "alive": None})
        logs = self.patch(history.paths, "LOG_DIR", self.tmp / "log")
        logs.mkdir()
        # 两种写入时机都备好：轮转日志和当前日志
        (logs / f"{history.paths.RUNNER_LOG_PREFIX}.2026-11-30").write_text(self.LOG, encoding="utf-8")
        (logs / history.paths.RUNNER_LOG_PREFIX).write_text(self.LOG, encoding="utf-8")

    def files(self):
        return [p.name for p in self.file.parent.iterdir()]

    def test_first_run_creates_history(self):
        self.assertEqual(len(history.all_runs(False)), 2)
        self.assertEqual(len(json.loads(self.file.read_text(encoding="utf-8"))["runs"]), 2)
        self.assertEqual(self.files(), ["history.json"])
        history._cache["current_sig"] = None
        self.assertEqual(len(history.all_runs(False)), 2)  # 自己写的文件能再读回来

    def test_damaged_history_is_never_overwritten(self):
        self.file.parent.mkdir()
        good = {"parsed_files": [], "runs": {}}
        for raw in (b"{}", b"[]", b"null", b"", b'{"parsed_files": [', b"\xff\xfe\x00",
                    json.dumps({**good, "parsed_files": {}}).encode(),
                    json.dumps({**good, "parsed_files": [1]}).encode(),
                    json.dumps({**good, "runs": []}).encode(),
                    json.dumps({**good, "runs": {"a": {"id": "b", "steps": []}}}).encode(),
                    json.dumps({**good, "runs": {"a": {"id": "a"}}}).encode()):
            with self.subTest(raw=raw):
                self.file.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "历史文件.*已停止写入"):
                    history.all_runs(False)
                self.assertEqual(self.file.read_bytes(), raw)
                self.assertEqual(self.files(), ["history.json"])

    def test_unreadable_history_is_never_overwritten(self):
        self.file.parent.mkdir()
        self.file.write_text("原内容", encoding="utf-8")
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("被占用")):
            with self.assertRaises(PermissionError):
                history.all_runs(False)
        self.assertEqual(self.file.read_text(encoding="utf-8"), "原内容")

    def test_save_uses_unique_temp_and_cleans_up_on_failure(self):
        history._save_store({"parsed_files": [], "runs": {}})
        before = self.file.read_bytes()
        used = []

        def replace(src, _dst):
            used.append(Path(src))
            raise PermissionError("被占用")
        with mock.patch.object(history.os, "replace", side_effect=replace):
            for _ in range(2):
                with self.assertRaises(PermissionError):
                    history._save_store({"parsed_files": ["x"], "runs": {}})
        self.assertNotEqual(used[0], used[1])
        self.assertEqual({p.parent for p in used}, {self.file.parent})  # 同目录才能原子替换
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(self.files(), ["history.json"])


# ---------------- 工具设置备份：脱敏 ----------------
class RedactTests(TempCase):
    def yaml(self, text, notify=False):
        hits = []
        return tool_configs._redact_yaml(text, hits, notify), hits

    def json(self, obj, notify=False):
        hits = []
        return tool_configs._redact_json(obj, "", hits, notify), hits

    def test_json_numbers_lists_and_notify_objects(self):
        out, hits = self.json({
            "uid": 123456789, "cookies": ["SECRET"], "token": "SECRET", "phone": 13800000000,
            "webhook": {"url": "SECRET", "addr": "SECRET", "enabled": True},
            "notifyConfig": {"level": 3, "enabled": True, "targets": [{"url": "SECRET", "name": "群"}]},
            "game": {"url": "https://example.com", "molding": "x", "key": "F"}})
        self.assertEqual(out, {
            "uid": 0, "cookies": [], "token": "", "phone": 0,
            "webhook": {"url": "", "addr": "", "enabled": True},
            "notifyConfig": {"level": 3, "enabled": True, "targets": [{"url": "", "name": "群"}]},
            "game": {"url": "https://example.com", "molding": "x", "key": "F"}})
        self.assertEqual(len(hits), 7)

    def test_json_empty_values_are_not_reported(self):
        src = {"token": "", "uid": 0, "cookie": None, "cookies": [], "secret": False}
        out, hits = self.json(dict(src))
        self.assertEqual((out, hits), (src, []))

    def test_notify_file_redacts_plain_names(self):
        self.assertEqual(self.json({"url": "SECRET", "level": 1}, notify=True)[0], {"url": "", "level": 1})
        self.assertEqual(self.yaml("url: SECRET\nlevel: 1\n", notify=True)[0], "url: ''\nlevel: 1\n")

    def test_game_options_are_not_redacted(self):
        src = {"SecretTreasureObjects": ["每天重复"], "fight_allow_memory_token": 3,
               "applications": {"email": {"lifecycle": "start", "detail": "all"}}}
        for notify in (False, True):
            with self.subTest(notify=notify):
                self.assertEqual(self.json(json.loads(json.dumps(src)), notify), (src, []))
                text = yaml.safe_dump(src, allow_unicode=True)
                self.assertEqual(self.yaml(text, notify), (text, []))
        self.assertEqual(self.json({"email": "SECRET"})[0], {"email": ""})

    def test_yaml_only_touches_sensitive_values(self):
        text = ("# 顶部注释\n"
                "scheduled_time: 4:00   # 24 小时制\n"
                "flag: on\n"
                "mode: 0123\n"
                "uid: 123456789  # 我的 UID 123456789\n"
                "name: \"保持 '引号'\"\n")
        out, hits = self.yaml(text)
        self.assertEqual(out, text.replace("uid: 123456789  # 我的 UID 123456789", "uid: 0"))
        self.assertEqual(hits, ["uid"])
        self.assertEqual(self.yaml(out), (out, []))  # 再脱敏一次不变

    def test_yaml_every_value_style_is_cleared(self):
        for value in (" SECRET", " 'SECRET'", ' "SECRET"', " 123456789", " 1234.5", " !!str 123456789",
                      "\n  SECRET", "\n  SECRET\n  SECRET2", " 'SECRET\n  SECRET2'",
                      " |\n  SECRET\n  SECRET2", " |-  # SECRET\n  SECRET", " >+\n  SECRET\n\n",
                      " [SECRET, 123456789]", "\n- SECRET\n- 123456789", "\n  - SECRET\n  - a: SECRET",
                      " {a: SECRET, b: 123456789}", "\n  a: SECRET\n  b:\n  - SECRET", " &x SECRET"):
            for nested in (False, True):
                with self.subTest(value=value, nested=nested):
                    text = f"before: 1:30\ntoken:{value}\nafter: 保留\n"
                    if nested:
                        text = "top:\n" + "".join(f"  {line}\n" for line in text.splitlines())
                    out, hits = self.yaml(text)
                    self.assertTrue(hits)
                    self.assertNotRegex(out, r"SECRET|1234")
                    data = yaml.safe_load(out)
                    data = data["top"] if nested else data
                    self.assertIn("token", data)
                    self.assertEqual(data["after"], "保留")
                    self.assertIn("before: 1:30\n", out)

    def test_yaml_notify_object_url(self):
        out, _ = self.yaml("notify:\n  enabled: true\n  level: 2\n  bark:\n    url: SECRET\n"
                           "  list:\n  - url: SECRET\nurl: https://example.com\n")
        self.assertEqual(yaml.safe_load(out), {
            "notify": {"enabled": True, "level": 2, "bark": {"url": ""}, "list": [{"url": ""}]},
            "url": "https://example.com"})

    def test_yaml_flow_mapping_and_multiple_documents(self):
        out, hits = self.yaml('{"uid": 123456789, "a": 1}\n---\ntoken: SECRET\n')
        self.assertEqual(list(yaml.safe_load_all(out)), [{"uid": 0, "a": 1}, {"token": ""}])
        self.assertEqual(len(hits), 2)

    def test_yaml_alias_to_secret_is_refused(self):
        for text in ("base: &x SECRET\ntoken: *x\n", "token: &x SECRET\nother: *x\n"):
            with self.subTest(text=text), self.assertRaises((ValueError, yaml.YAMLError)):
                self.yaml(text)


class CollectTests(TempCase):
    def setUp(self):
        super().setUp()
        self.src = self.tmp / "src"
        self.src.mkdir()
        self.out = self.patch(tool_configs, "OUT", self.tmp / "out")
        self.patch(tool_configs, "MACHINE", {"TOOL": str(self.src)})
        self.patch(tool_configs, "TOOLS", {"T": ("TOOL", "", ["*"])})

    def put(self, name, data):
        (self.src / name).write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))

    def test_unparsable_files_are_skipped_and_reported(self):
        bad = {"a.json": '{"token": "SECRET",', "b.yml": "token: [SECRET", "c.yaml": "token: 'SECRET\n",
               "D.JSON": '// 注释\n{"token": "SECRET"}', "e.json": b'{"token": "SECRET\xff"}',
               "f.yaml": "base: &x SECRET\ntoken: *x\n", "g.json": "[" * 200000}
        for name, data in bad.items():
            self.put(name, data)
        self.put("ok.json", '{"uid": 123456789, "a": 1}')
        rc, _, err = self.silent(tool_configs.collect)
        self.assertEqual(rc, 1)
        self.assertEqual(sorted(p.name for p in (self.out / "T").iterdir()), ["ok.json"])
        for name in bad:
            self.assertIn(name, err)
        written = "".join(p.read_text(encoding="utf-8") for p in self.out.rglob("*") if p.is_file())
        self.assertNotRegex(written + err, r"SECRET|123456789")
        self.assertIn("`T/ok.json`：uid", written)

    def test_bad_file_does_not_replace_existing_backup(self):
        (self.out / "T").mkdir(parents=True)
        (self.out / "T" / "a.json").write_text("上次的备份", encoding="utf-8")
        self.put("a.json", "{SECRET")
        self.assertEqual(self.silent(tool_configs.collect)[0], 1)
        self.assertEqual((self.out / "T" / "a.json").read_text(encoding="utf-8"), "上次的备份")

    def test_success_returns_zero_and_keeps_line_endings(self):
        self.put("a.yaml", b"\xef\xbb\xbfx: 4:00\r\n# c\r\nuid: 123456789\r\n")
        self.put("note.txt", "纯文本\r\n第二行\r\n")
        self.put("pic.bin", b"\xff\xfe\x00")  # 非文本：照旧跳过，不算错误
        self.put("notify.json", '{"url": "SECRET"}')
        self.assertEqual(self.silent(tool_configs.collect)[0], 0)
        self.assertEqual(sorted(p.name for p in (self.out / "T").iterdir()), ["a.yaml", "note.txt", "notify.json"])
        self.assertEqual((self.out / "T" / "a.yaml").read_text(encoding="utf-8"), "x: 4:00\n# c\nuid: 0\n")
        self.assertNotIn(b"\r\r\n", (self.out / "T" / "note.txt").read_bytes())
        self.assertNotIn("SECRET", (self.out / "T" / "notify.json").read_text(encoding="utf-8"))


# ---------------- sync_chain ----------------
class SyncChainTests(TempCase):
    REL = "ok_automation/daily_retry.py"

    def setUp(self):
        super().setUp()
        self.live = self.tmp / "ww" / "automation" / "daily_retry.py"
        self.mirror = self.tmp / "nte" / "automation" / "daily_retry.py"
        self.chain = self.patch(sync_chain, "CHAIN", self.tmp / "chain")
        self.repo = self.chain / self.REL
        for p in (self.live, self.mirror, self.repo):
            p.parent.mkdir(parents=True)
            p.write_text("一样", encoding="utf-8")
        self.patch(sync_chain, "MACHINE", {"OK_NTE": str(self.tmp / "nte")})
        self.patch(sync_chain, "PATH_KEYS", [])
        self.patch(sync_chain, "file_map", return_value=[(self.live, self.REL)])
        # 测试不许读写真实计划任务
        self.export = self.patch(sync_chain, "export_tasks")
        self.render = self.patch(sync_chain, "render_tasks")
        self.patch(sync_chain, "subprocess", SimpleNamespace())

    def main(self, *args):
        with mock.patch.object(sys, "argv", ["sync_chain.py", *args]):
            return self.silent(sync_chain.main)

    def test_check_all_same_returns_zero(self):
        rc, out, _ = self.main("--check")
        self.assertEqual(rc, 0)
        self.assertIn("全部一致", out)

    def test_check_reports_every_kind_of_difference(self):
        for name in ("live", "repo", "mirror"):
            for change in ("缺失", "不同"):
                with self.subTest(file=name, change=change):
                    path = getattr(self, name)
                    path.unlink() if change == "缺失" else path.write_text("改过", encoding="utf-8")
                    before = {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}
                    self.assertEqual(self.main("--check")[0], 1)
                    self.assertEqual({p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}, before)
                    path.write_text("一样", encoding="utf-8")
        self.export.assert_not_called()
        self.render.assert_not_called()

    def test_unknown_argument_never_falls_back_to_collect(self):
        self.repo.write_text("仓库里的新改动", encoding="utf-8")
        for args in (("--deploy",), ("--check", "--deploy"), ("--chekc",)):
            with self.subTest(args=args):
                rc, _, err = self.main(*args)
                self.assertEqual(rc, 2)
                self.assertIn("不认识的参数", err)
        self.assertEqual(self.repo.read_text(encoding="utf-8"), "仓库里的新改动")
        self.export.assert_not_called()

    def test_collect_still_returns_zero(self):
        self.live.write_text("原位置新内容", encoding="utf-8")
        self.assertEqual(self.main()[0], 0)
        self.assertEqual(self.repo.read_text(encoding="utf-8"), "原位置新内容")


# ---------------- 打包自检 ----------------
class SelftestTests(TempCase):
    def setUp(self):
        super().setUp()
        import console_app
        self.schedule = console_app.schedule_selftest
        self.timers = []
        self.exits = []
        self.win = mock.Mock(S=None)
        self.save = self.win.screen.return_value.grabWindow.return_value.save
        self.save.return_value = True

    def run_until_exit(self):
        """按时间顺序执行定时动作，直到第一次退出（之后真实的事件循环已经停了）。"""
        now = 0

        def later(ms, fn):
            self.timers.append((now + ms, len(self.timers), fn))
        app = SimpleNamespace(exit=self.exits.append)
        self.schedule(self.win, app, "out.png", later)
        while not self.exits:
            self.timers.sort(key=lambda x: x[:2])
            now, _, fn = self.timers.pop(0)
            fn()
        return self.exits[0], now

    def test_loaded_and_saved_returns_zero(self):
        self.win.S = {"cards": []}
        self.assertEqual(self.run_until_exit()[0], 0)
        self.save.assert_called_once_with("out.png")

    def test_save_failure_returns_one(self):
        self.win.S = {}
        self.save.return_value = False
        self.assertEqual(self.run_until_exit()[0], 1)

    def test_screenshot_error_returns_one(self):
        self.win.S = {}
        self.win.screen.side_effect = RuntimeError("没有屏幕")
        self.assertEqual(self.run_until_exit()[0], 1)

    def test_state_never_loaded_times_out_with_one(self):
        self.assertEqual(self.run_until_exit(), (1, 30000))
        self.save.assert_not_called()


class BuildScriptTests(unittest.TestCase):
    def test_every_python_command_is_followed_by_exit_code_check(self):
        text = re.sub(r"`\r?\n", " ", (ROOT / "build_exe.ps1").read_text(encoding="utf-8"))
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        commands = [i for i, line in enumerate(lines) if line.startswith(r".venv\Scripts\python.exe")]
        self.assertEqual(len(commands), 2)
        for i in commands:
            self.assertEqual(lines[i + 1], "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }")


if __name__ == "__main__":
    unittest.main()
