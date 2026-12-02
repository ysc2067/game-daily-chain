"""阶段四防翻车加固：单跑请求核对与跨任务互斥（#6）、多屏按显示目标保存/恢复 HDR（#10）。

全部离线：显示器、HDR、快捷键、虚拟显示器、计划任务、进程列表都是假的，状态文件写在临时目录。
唯一碰到的系统对象是测试自建的、名字随机的本会话命名互斥量（不涉及任何设备）。
"""
import json
import sys
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_step_task  # noqa: E402
from dashboard import control, paths, run_lock  # noqa: E402
from tests.test_hardening import TempCase  # noqa: E402
from tests.test_wrapper_results import load_script  # noqa: E402

GENSHIN = {"index": 2, "key": r"d:\ok-ww\python\bgi-daily.exe", "label": "原神",
           "script_path": r"D:\ok-ww\python\bgi-daily.exe", "game_process": "YuanShen.exe"}
STARRAIL = {"index": 3, "key": r"d:\m7\march7th launcher.exe", "label": "星铁",
            "script_path": r"D:\M7\March7th Launcher.exe", "game_process": "StarRail.exe"}


class FakeLock:
    def __init__(self, ok=True):
        self.ok = ok
        self.acquired = self.released = 0

    def acquire(self):
        self.acquired += 1
        return self.ok

    def release(self):
        self.released += 1


# ---------------- #6 单跑请求：投递、核对、互斥 ----------------
class RunStepRequestTests(TempCase):
    def setUp(self):
        super().setUp()
        self.patch(paths, "DATA_DIR", self.tmp)
        self.request = self.tmp / "run_step_request.json"
        self.patch(run_step_task, "REQUEST", self.request)
        self.steps = [GENSHIN, STARRAIL]
        self.patch(control.chain_config, "list_steps", side_effect=lambda: [dict(s) for s in self.steps])
        self.patch(control, "runner_alive", return_value=False)
        self.lock_busy = self.patch(control.run_lock, "busy", return_value=False)
        self.schtasks = self.patch(control, "_schtasks_run")
        # run_step_task 一侧：假准备脚本、假运行器、假锁
        self.calls = []
        self.pc = {n: (lambda n: lambda _say: self.calls.append(n))(n) for n in (
            "prepare", "hdr_off_for_run", "bt_off_for_run", "ensure_resolutions",
            "hdr_restore_after_run", "bt_restore_after_run", "show_osd")}
        self.patch(run_step_task, "_pc_prepare", side_effect=lambda: self.pc)
        self.patch(run_step_task, "_mab_patch_guard")
        self.run_cmd = mock.Mock(side_effect=lambda *a, **k: (self.calls.append("run"), SimpleNamespace(returncode=0))[1])
        self.patch(run_step_task, "subprocess", SimpleNamespace(run=self.run_cmd))
        self.lock = FakeLock()
        self.patch(run_step_task, "_make_lock", side_effect=lambda: self.lock)
        self.runner_alive = self.patch(run_step_task, "_runner_alive", return_value=False)

    def consume(self):
        return self.silent(run_step_task.main)

    def test_request_is_atomic_and_carries_step_identity(self):
        self.assertEqual(control.run_step(2), "已开始单独运行")
        req = json.loads(self.request.read_text(encoding="utf-8"))
        self.assertEqual(req["index"], 2)
        self.assertEqual(req["step_key"], GENSHIN["key"])
        self.assertEqual(req["step_name"], "原神")
        self.assertEqual(req["script_path"], GENSHIN["script_path"])
        self.assertEqual(len(req["request_id"]), 32)
        self.assertAlmostEqual(req["created_at"], time.time(), delta=5)
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["run_step_request.json"])  # 不留临时文件
        self.schtasks.assert_called_once_with(paths.STEP_TASK)

    def test_atomic_write_failure_keeps_old_request_and_no_temp(self):
        self.request.write_text('{"index": 9}', encoding="utf-8")
        with mock.patch.object(control.os, "replace", side_effect=OSError("磁盘满")):
            with self.assertRaises(OSError):
                control.write_step_request({"request_id": "x", "index": 2}, self.request)
        self.assertEqual(self.request.read_text(encoding="utf-8"), '{"index": 9}')
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["run_step_request.json"])

    def test_unknown_step_is_refused_before_scheduling(self):
        with self.assertRaisesRegex(RuntimeError, "找不到这个步骤"):
            control.run_step(42)
        self.schtasks.assert_not_called()
        self.assertFalse(self.request.exists())

    def test_reordered_after_request_is_refused_not_run(self):
        control.run_step(2)  # 请求的是原神
        self.steps = [dict(STARRAIL, index=2), dict(GENSHIN, index=3)]  # 投递后用户把星铁挪到了第 2 项
        rc, out, _ = self.consume()
        self.assertEqual(rc, run_step_task.RC_MISMATCH)
        self.assertIn("星铁", out)
        self.assertIn("原神", out)
        self.assertEqual(self.calls, [])  # 没关 HDR/蓝牙，也没启动运行器
        self.run_cmd.assert_not_called()
        self.assertFalse(self.request.exists())  # 请求已作废，不会被再次消费
        self.assertEqual(self.lock.acquired, 0)

    def test_deleted_step_and_unreadable_config_are_refused(self):
        control.run_step(3)
        self.steps = [GENSHIN]
        self.assertEqual(self.consume()[0], run_step_task.RC_MISMATCH)
        control.run_step(2)
        with mock.patch.object(run_step_task.chain_config, "list_steps", side_effect=OSError("读不了")):
            self.assertEqual(self.consume()[0], run_step_task.RC_MISMATCH)
        self.run_cmd.assert_not_called()

    def test_matching_request_runs_target_index(self):
        control.run_step(3)
        rc, _, _ = self.consume()
        self.assertEqual(rc, 0)
        self.assertEqual(self.run_cmd.call_args[0][0][-2:], ["--debug-index", "3"])
        self.assertEqual((self.lock.acquired, self.lock.released), (1, 1))

    def test_script_path_only_request_is_checked(self):
        self.request.write_text(json.dumps({"index": 2, "requested_at": time.time(),
                                            "script_path": STARRAIL["script_path"]}), encoding="utf-8")
        self.assertEqual(self.consume()[0], run_step_task.RC_MISMATCH)

    def test_lock_held_blocks_second_start(self):
        self.lock.ok = False
        control.run_step(2)
        rc, out, _ = self.consume()
        self.assertEqual(rc, run_step_task.RC_BUSY)
        self.assertIn("已有一个单独运行", out)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.lock.released, 0)  # 没拿到的锁不能去释放

    def test_runner_alive_after_lock_is_refused_and_lock_released(self):
        self.runner_alive.return_value = True
        control.run_step(2)
        self.assertEqual(self.consume()[0], run_step_task.RC_RUNNER_ALIVE)
        self.assertEqual(self.calls, [])
        self.assertEqual((self.lock.acquired, self.lock.released), (1, 1))

    def test_lock_released_even_if_runner_crashes(self):
        self.run_cmd.side_effect = OSError("找不到程序")
        control.run_step(2)
        with self.assertRaises(OSError):
            self.consume()
        self.assertEqual(self.lock.released, 1)

    def test_dashboard_refuses_while_single_run_holds_lock(self):
        self.lock_busy.return_value = True
        with self.assertRaisesRegex(RuntimeError, "单独运行"):
            control.run_step(2)
        with self.assertRaisesRegex(RuntimeError, "单独运行"):
            control.run_all()
        self.schtasks.assert_not_called()
        self.assertFalse(self.request.exists())

    def test_legacy_request_without_identity_still_runs(self):
        self.request.write_text(json.dumps({"index": 2, "requested_at": time.time()}), encoding="utf-8")
        self.assertEqual(self.consume()[0], 0)

    def test_broken_request_file(self):
        self.request.write_text("{半截", encoding="utf-8")
        self.assertEqual(self.consume()[0], run_step_task.RC_NO_REQUEST)
        self.request.write_text(json.dumps({"requested_at": time.time()}), encoding="utf-8")
        self.assertEqual(self.consume()[0], run_step_task.RC_NO_REQUEST)


class RunLockTests(TempCase):
    def test_file_lock_exclusive_and_release(self):
        a = run_lock.FileLockBackend(self.tmp / "l.lock")
        b = run_lock.FileLockBackend(self.tmp / "l.lock")
        self.assertTrue(a.acquire())
        self.assertFalse(b.acquire())
        self.assertTrue(b.busy())
        a.release()
        self.assertFalse(b.busy())
        self.assertTrue(b.acquire())
        b.release()

    def test_file_lock_stale_pid_or_garbage_is_taken_over(self):
        path = self.tmp / "l.lock"
        path.write_text("999999", encoding="utf-8")
        lock = run_lock.FileLockBackend(path, pid_alive=lambda pid: False)
        self.assertFalse(lock.busy())
        self.assertTrue(lock.acquire())
        lock.release()
        path.write_text("乱码", encoding="utf-8")
        self.assertTrue(run_lock.FileLockBackend(path, pid_alive=lambda pid: True).acquire())

    def test_falls_back_to_file_lock_when_mutex_unavailable(self):
        broken = SimpleNamespace(acquire=mock.Mock(side_effect=OSError("没有互斥量")),
                                 busy=mock.Mock(side_effect=OSError("没有互斥量")), release=mock.Mock())
        file_lock = run_lock.FileLockBackend(self.tmp / "l.lock")
        first = run_lock.RunLock(broken, file_lock)
        self.assertTrue(first.acquire())
        second = run_lock.RunLock(broken, run_lock.FileLockBackend(self.tmp / "l.lock"))
        self.assertFalse(second.acquire())
        self.assertTrue(second.busy())
        first.release()
        self.assertFalse(second.busy())

    def test_mutex_busy_wins(self):
        mutex = SimpleNamespace(busy=lambda: True)
        self.assertTrue(run_lock.RunLock(mutex, run_lock.FileLockBackend(self.tmp / "x")).busy())

    @unittest.skipUnless(sys.platform == "win32", "命名互斥量只在 Windows 上有")
    def test_real_named_mutex_with_random_name(self):
        name = f"Local\\QJL_test_{uuid.uuid4().hex}"
        a, b = run_lock.WinMutexBackend(name), run_lock.WinMutexBackend(name)
        self.assertFalse(b.busy())
        self.assertTrue(a.acquire())
        self.assertTrue(b.busy())
        self.assertFalse(b.acquire())
        a.release()
        self.assertFalse(b.busy())
        self.assertTrue(b.acquire())
        b.release()


# ---------------- #10 多屏按显示目标保存/恢复 HDR ----------------
class FakeDisplays:
    """假显示器：screens = {key: {"sup": bool, "on": bool, "stuck": {不肯变成的值}}}。"""

    def __init__(self, screens, state_file):
        self.screens = screens
        self.state_file = state_file
        self.calls = []
        self.recorded_before_change = []

    def targets(self):
        return [{"key": k, "luid": f"luid:{k}", "name": k, "sup": v["sup"], "on": v["on"]}
                for k, v in self.screens.items() if not v.get("gone")]

    def set(self, t, on):
        self.calls.append((t["key"], on))
        if not on:  # 记录"改设备前意图记录里已有这台屏"
            st = json.loads(self.state_file.read_text(encoding="utf-8")) if self.state_file.exists() else {}
            self.recorded_before_change.append(t["key"] in st.get("targets", {}))
        sc = self.screens[t["key"]]
        if on in sc.get("stuck", ()):
            return False
        sc["on"] = on
        return True


class HdrPerTargetTests(TempCase):
    def setUp(self):
        super().setUp()
        self.mod = load_script("script_chain/scripts/pc_prepare.py")
        m = self.mod
        m.REPO_DATA = self.tmp
        m.SETTINGS_FILE = self.tmp / "settings.json"
        m.HDR_STATE_FILE = self.state = self.tmp / "hdr_state.json"
        m.SETTINGS_FILE.write_text(json.dumps({"hdr_off_during_run": True}), encoding="utf-8")
        m._sleep = lambda s: None
        m.displays_headless = lambda: False
        m.vdisplay_start = mock.Mock(return_value=(False, "测试里不建虚拟屏"))
        m.vdisplay_stop = lambda say=print: None
        m._press_hdr_hotkey = self.hotkey = mock.Mock(return_value=False)
        self.msgs = []

    def use(self, screens):
        self.d = FakeDisplays(screens, self.state)
        self.mod._hdr_targets = self.d.targets
        self.mod._hdr_set_target = self.d.set
        return self.d

    def saved(self):
        return json.loads(self.state.read_text(encoding="utf-8"))

    def test_two_screens_one_on_one_off_only_on_one_is_restored(self):
        d = self.use({"主屏": {"sup": True, "on": True}, "副屏": {"sup": True, "on": False}})
        self.mod.hdr_off_for_run(self.msgs.append)
        self.assertFalse(d.screens["主屏"]["on"])
        self.assertEqual(set(self.saved()["targets"]), {"主屏"})
        self.assertEqual(self.saved()["version"], 2)
        self.assertEqual(d.recorded_before_change, [True])  # 先写意图记录再改设备
        self.mod.hdr_restore_after_run(self.msgs.append)
        self.assertTrue(d.screens["主屏"]["on"])
        self.assertFalse(d.screens["副屏"]["on"])  # 原本关着的副屏保持关闭
        self.assertNotIn(("副屏", True), d.calls)
        self.assertFalse(self.state.exists())
        self.hotkey.assert_not_called()

    def test_one_screen_restore_failure_keeps_its_record_only(self):
        d = self.use({"A": {"sup": True, "on": True}, "B": {"sup": True, "on": True, "stuck": {True}}})
        self.mod.hdr_off_for_run(self.msgs.append)
        self.assertEqual(set(self.saved()["targets"]), {"A", "B"})
        self.mod.hdr_restore_after_run(self.msgs.append)
        self.assertTrue(d.screens["A"]["on"])
        self.assertFalse(d.screens["B"]["on"])
        self.assertEqual(set(self.saved()["targets"]), {"B"})  # 失败的保留，成功的清掉
        self.assertTrue(any("B 重新打开失败" in m for m in self.msgs))
        self.assertTrue(any("A 已重新打开" in m for m in self.msgs))
        self.hotkey.assert_not_called()  # 多屏时不按全局切换快捷键
        d.screens["B"]["stuck"] = set()  # 下次收尾再试即可恢复
        self.mod.hdr_restore_after_run(self.msgs.append)
        self.assertTrue(d.screens["B"]["on"])
        self.assertFalse(self.state.exists())

    def test_crash_after_intent_before_change_clears_without_touching(self):
        d = self.use({"A": {"sup": True, "on": True}})
        self.state.write_text(json.dumps({"version": 2, "at": time.time(), "targets": {"A": {"luid": "luid:A"}},
                                          "legacy_all": False}), encoding="utf-8")
        self.mod.hdr_restore_after_run(self.msgs.append)
        self.assertEqual(d.calls, [])
        self.assertFalse(self.state.exists())

    def test_turn_off_failure_drops_record_and_uses_vdisplay(self):
        d = self.use({"A": {"sup": True, "on": True, "stuck": {False}}, "B": {"sup": True, "on": False}})
        self.mod.hdr_off_for_run(self.msgs.append)
        self.assertFalse(self.state.exists())  # A 没关掉，不留会把它"恢复"的记录
        self.mod.vdisplay_start.assert_called_once()
        self.hotkey.assert_not_called()  # B 本来关着，按全局快捷键会把它打开
        self.assertFalse(d.screens["B"]["on"])

    def test_missing_screen_keeps_record(self):
        d = self.use({"A": {"sup": True, "on": True}, "B": {"sup": True, "on": True}})
        self.mod.hdr_off_for_run(self.msgs.append)
        d.screens["B"]["gone"] = True
        self.mod.hdr_restore_after_run(self.msgs.append)
        self.assertTrue(d.screens["A"]["on"])
        self.assertEqual(set(self.saved()["targets"]), {"B"})

    def test_match_falls_back_to_luid(self):
        d = self.use({"A": {"sup": True, "on": False}})
        self.state.write_text(json.dumps({"at": time.time(), "targets": {"旧设备路径": {"luid": "luid:A"}}}),
                              encoding="utf-8")
        self.mod.hdr_restore_after_run(self.msgs.append)
        self.assertTrue(d.screens["A"]["on"])
        self.assertFalse(self.state.exists())

    def test_legacy_bool_state_restores_like_before(self):
        d = self.use({"A": {"sup": True, "on": False}})
        self.state.write_text(json.dumps({"turned_off": True, "at": time.time()}), encoding="utf-8")
        self.assertTrue(self.mod._hdr_turned_off_by_us())
        self.mod.hdr_restore_after_run(self.msgs.append)
        self.assertTrue(d.screens["A"]["on"])
        self.assertFalse(self.state.exists())

    def test_legacy_pending_is_kept_and_refreshed_when_hdr_already_off(self):
        self.use({"A": {"sup": True, "on": False}})
        self.state.write_text(json.dumps({"turned_off": True, "at": time.time() - 3600}), encoding="utf-8")
        self.mod.hdr_off_for_run(self.msgs.append)
        st = self.saved()
        self.assertTrue(st["legacy_all"])
        self.assertAlmostEqual(st["at"], time.time(), delta=5)
        self.assertIn("跑完会打开", self.msgs[-1])

    def test_legacy_false_or_expired_does_nothing(self):
        d = self.use({"A": {"sup": True, "on": False}})
        for st in ({"turned_off": False, "at": time.time()}, {"turned_off": True, "at": 0},
                   {"targets": {"A": {}}, "at": 0}, ["不是字典"]):
            with self.subTest(st=st):
                self.state.write_text(json.dumps(st), encoding="utf-8")
                self.mod.hdr_restore_after_run(self.msgs.append)
                self.assertEqual(d.calls, [])
                self.assertFalse(d.screens["A"]["on"])

    def test_already_off_without_record_is_left_alone(self):
        d = self.use({"A": {"sup": True, "on": False}, "B": {"sup": True, "on": False}})
        self.mod.hdr_off_for_run(self.msgs.append)
        self.mod.hdr_restore_after_run(self.msgs.append)
        self.assertEqual(d.calls, [])
        self.assertFalse(self.state.exists())

    def test_option_off_does_nothing(self):
        self.mod.SETTINGS_FILE.write_text(json.dumps({"hdr_off_during_run": False}), encoding="utf-8")
        d = self.use({"A": {"sup": True, "on": True}})
        self.mod.hdr_off_for_run(self.msgs.append)
        self.assertEqual(d.calls, [])
        self.assertTrue(d.screens["A"]["on"])

    def test_single_screen_hotkey_fallback_on_restore(self):
        d = self.use({"A": {"sup": True, "on": True}})
        self.mod.hdr_off_for_run(self.msgs.append)
        d.screens["A"]["stuck"] = {True}

        def press():
            d.screens["A"]["on"] = True
            return True
        self.hotkey.side_effect = press
        self.mod.hdr_restore_after_run(self.msgs.append)
        self.assertTrue(d.screens["A"]["on"])
        self.assertFalse(self.state.exists())
        self.assertTrue(any("Win+Alt+B" in m for m in self.msgs))

    def test_state_write_is_atomic(self):
        d = self.use({"A": {"sup": True, "on": True}})
        with mock.patch.object(self.mod.os, "replace", side_effect=OSError("磁盘满")):
            self.mod.hdr_off_for_run(self.msgs.append)  # 出错被吞掉，不影响跑日常
        self.assertEqual(list(self.tmp.glob(".hdr_state*")), [])
        self.assertTrue(any("关闭出错" in m for m in self.msgs))
        self.assertEqual(d.calls, [])  # 意图记录没写成就不改设备
        self.assertTrue(d.screens["A"]["on"])


if __name__ == "__main__":
    unittest.main()
