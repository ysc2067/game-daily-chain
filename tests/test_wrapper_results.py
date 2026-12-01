"""鸣潮/异环、原神包装器的结果判定，以及崩坏3 维护识别。

全部离线：进程、时钟、截图、清理都是假的，日志写在临时目录，不会碰真实游戏和设备。
"""
import json
import subprocess
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

CHAIN = Path(__file__).resolve().parent.parent / "chain"


def load_script(rel: str, fake_file: Path | None = None) -> types.ModuleType:
    """执行仓库里的脚本源码（不触发 __main__，不写 __pycache__）。fake_file 决定脚本以为自己在哪个目录。"""
    src = CHAIN / rel
    mod = types.ModuleType("script_under_test")
    mod.__file__ = str(fake_file or src)
    exec(compile(src.read_text(encoding="utf-8"), str(src), "exec"), mod.__dict__)
    return mod


class FakeClock:
    """假时钟：sleep 只推进时间，并在到点时执行安排好的动作。"""

    def __init__(self):
        self.now = self.start = 1_000_000.0
        self.events = []

    def at(self, seconds, fn):
        self.events.append((self.start + seconds, fn))
        self.events.sort(key=lambda e: e[0])

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        while self.events and self.events[0][0] <= self.now:
            self.events.pop(0)[1]()


class FakeChild:
    pid = 4242

    def __init__(self):
        self.returncode = None

    def poll(self):
        return self.returncode

    def exit(self, rc):
        self.returncode = rc


class WrapperCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.clock = FakeClock()
        self.child = FakeChild()
        self.logs = []

    def isolate(self, mod):
        """换掉模块里能碰到真实系统的入口。只换这个模块自己的名字，不动全局模块。"""
        mod.time = self.clock
        mod.subprocess = SimpleNamespace(Popen=mock.Mock(return_value=self.child),
                                         run=mock.Mock(side_effect=AssertionError("测试不许启动真实程序")))
        mod.psutil = SimpleNamespace(Process=mock.Mock(), Error=Exception,
                                     process_iter=mock.Mock(side_effect=AssertionError("测试不许扫描真实进程")))
        mod.log = self.logs.append
        mod.cleanup = mock.Mock()
        return mod

    def append(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))

    def logged(self, part):
        return any(part in line for line in self.logs)


class DailyRetryTests(WrapperCase):
    DONE = "INFO Successfully Executed Task\n"

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "ok-nte"
        self.auto = self.root / "automation"
        self.auto.mkdir(parents=True)
        self.mod = m = self.isolate(load_script("ok_automation/daily_retry.py", self.auto / "daily_retry.py"))
        self.assertEqual(m.INSTALL_ROOT, self.root.resolve())
        m.kill_tree = mock.Mock(side_effect=lambda p: self.child.exit(1))
        m.launcher_downloading = lambda since=0: False
        m.game_running = m.game_in_foreground = lambda: True
        m.check_maintenance = mock.Mock(return_value=None)
        m.wait_for_daily_reset = lambda: None
        self.ok_log = m.OK_LOG

    def emit(self, seconds, text):
        self.clock.at(seconds, lambda: self.append(self.ok_log, text))

    def exit_at(self, seconds, rc):
        self.clock.at(seconds, lambda: self.child.exit(rc))

    def attempt(self):
        return self.mod.run_attempt(1, self.clock.now + 80 * 60)

    def test_success_needs_mark_and_rc0(self):
        self.emit(5, self.DONE)
        self.exit_at(10, 0)
        self.assertEqual(self.attempt(), "ok")

    def test_mark_does_not_override_rc7(self):
        self.emit(5, self.DONE)
        self.exit_at(10, 7)
        self.assertEqual(self.attempt(), "fail")
        self.assertTrue(self.logged("运行失败：进程已退出 rc=7"))

    def test_rc0_without_mark_fails(self):
        self.exit_at(10, 0)
        self.assertEqual(self.attempt(), "fail")

    def test_mark_does_not_override_timeout(self):
        self.emit(5, self.DONE)
        self.assertEqual(self.attempt(), "fail")
        self.mod.kill_tree.assert_called_once()
        self.assertTrue(self.logged("单次运行超过 30 分钟"))

    def test_mark_does_not_override_login_stuck(self):
        self.emit(5, self.DONE + "found login_setting\n" * 60)
        self.assertEqual(self.attempt(), "fail")
        self.assertTrue(self.logged("卡在登录界面"))

    def test_mark_does_not_override_launcher_stuck(self):
        self.emit(5, self.DONE + "click start game timeout\n" * 4)
        self.assertEqual(self.attempt(), "fail")
        self.assertTrue(self.logged("找不到开始游戏按钮"))

    def test_mark_does_not_override_maintenance(self):
        self.emit(5, self.DONE)
        self.mod.check_maintenance.return_value = "游戏停服维护中（预计11点开启）"
        self.assertEqual(self.attempt(), "maintenance")

    def test_tail_after_exit_keeps_mark_and_failed_stats(self):
        self.emit(5, "成功 3 项 | 失败 0 项 | 跳过 1 项\n")
        self.exit_at(10, 0)
        # 退出后 2 秒内才写进文件的最后一批日志（最后一行没有换行）
        self.emit(11, "成功 2 项 | 失败 1 项 | 跳过 5 项\n" + self.DONE.rstrip())
        self.assertEqual(self.attempt(), "ok")
        self.assertTrue(self.logged("任务统计：成功 2 项 | 失败 1 项 | 跳过 5 项"))

    def test_marks_split_between_two_reads_are_found(self):
        stats = "成功 2 项 | 失败 1 项\n".encode("utf-8")
        self.emit(5, stats[:4])  # 断在一个汉字中间
        self.emit(10, stats[4:] + b"INFO Successfully Exe")
        self.emit(15, "cuted Task\n")
        self.exit_at(20, 0)
        self.assertEqual(self.attempt(), "ok")
        self.assertTrue(self.logged("任务统计：成功 2 项 | 失败 1 项"))

    def test_old_mark_before_start_is_ignored(self):
        self.append(self.ok_log, self.DONE)
        self.exit_at(10, 0)
        self.assertEqual(self.attempt(), "fail")

    def test_unreadable_log_keeps_offset(self):
        self.assertEqual(self.mod.read_new_log(123), ("", 123))

    # ---------- main 与 last_result.json ----------
    def set_version(self, version="v2"):
        self.append(self.mod.APP_ROOT / "app.json", json.dumps({"current_version": version}))

    def set_state(self, state):
        (self.auto / "auto_update_state.json").write_text(json.dumps(state), encoding="utf-8")

    def get(self, name):
        return json.loads((self.auto / name).read_text(encoding="utf-8"))

    PENDING = {"pending_first_run": True, "current_version": "v2", "previous_version": "v1",
               "updated_at": "2000-01-01T00:00:00"}

    def test_maintenance_stops_retry_and_records_none(self):
        self.set_version()
        self.set_state(self.PENDING)
        self.emit(5, self.DONE)
        self.mod.check_maintenance.return_value = "游戏停服维护中"
        self.assertEqual(self.mod.main(), 1)
        self.assertEqual(self.mod.subprocess.Popen.call_count, 1)
        self.assertTrue(self.logged("结束：失败"))
        self.assertIsNone(self.get("last_result.json")["ok"])
        self.assertTrue(self.get("auto_update_state.json")["pending_first_run"])

    def test_rc7_retries_then_records_false(self):
        self.set_version()
        self.child.exit(7)
        self.mod.subprocess.Popen.side_effect = lambda *a, **k: (self.append(self.ok_log, self.DONE), self.child)[1]
        self.assertEqual(self.mod.main(), 1)
        self.assertEqual(self.mod.subprocess.Popen.call_count, 2)
        self.assertIs(self.get("last_result.json")["ok"], False)

    def test_first_success_clears_pending(self):
        self.set_version()
        self.set_state({**self.PENDING, "bad_versions": ["v0"]})
        self.mod.record_result(True)
        state = self.get("auto_update_state.json")
        self.assertIs(state["pending_first_run"], False)
        self.assertEqual(state["bad_versions"], ["v0"])  # 其它字段保留
        self.assertEqual(list(self.auto.glob("*.tmp")), [])

    def test_pending_kept_when_failed_or_not_this_version(self):
        self.set_version()
        for ok, state in ((False, self.PENDING),
                          (True, {**self.PENDING, "current_version": "v3"}),
                          (True, {**self.PENDING, "updated_at": "9999-01-01T00:00:00"})):
            with self.subTest(ok=ok, state=state):
                self.set_state(state)
                self.mod.record_result(ok)
                self.assertTrue(self.get("auto_update_state.json")["pending_first_run"])

    def test_bad_state_file_does_not_break_result(self):
        self.set_version()
        for state in ([], {**self.PENDING, "updated_at": None}):
            with self.subTest(state=state):
                self.set_state(state)
                self.mod.record_result(True)
                self.assertIs(self.get("last_result.json")["ok"], True)


class BgiRetryTests(WrapperCase):
    ENTER = "一条龙任务执行: 1/6\n"
    DONE = "一条龙和配置组任务结束\n"

    def setUp(self):
        super().setUp()
        self.mod = m = self.isolate(load_script("script_chain/scripts/bgi_retry.py"))
        self.log_path = self.tmp / "log" / "better-genshin-impact20261201.log"
        m.bgi_log_path = lambda: self.log_path
        m.screenshot = mock.Mock()
        m._ensure_front = mock.Mock()
        self.game = True
        m.procs = lambda names: [SimpleNamespace(pid=1)] if self.game else []

    def emit(self, seconds, text):
        self.clock.at(seconds, lambda: self.append(self.log_path, text))

    def exit_at(self, seconds, rc):
        self.clock.at(seconds, lambda: self.child.exit(rc))

    def game_at(self, seconds, alive):
        self.clock.at(seconds, lambda: setattr(self, "game", alive))

    def test_normal_run_succeeds(self):
        self.emit(5, self.ENTER + self.DONE)
        self.exit_at(10, 0)
        self.assertEqual(self.mod.run_attempt(1), (True, True))

    def test_nonzero_exit_fails_even_if_finished(self):
        self.emit(5, self.ENTER + self.DONE)
        self.exit_at(10, 7)
        self.assertEqual(self.mod.run_attempt(1), (False, True))
        self.assertTrue(self.logged("运行失败：BetterGI 已退出 rc=7"))

    def test_exit_without_finish_mark_fails(self):
        self.emit(5, self.ENTER)
        self.exit_at(10, 0)
        self.assertEqual(self.mod.run_attempt(1), (False, True))
        self.assertTrue(self.logged("缺少本轮一条龙结束记录"))

    def test_finish_mark_without_any_task_fails(self):
        self.emit(5, self.DONE)
        self.exit_at(10, 0)
        self.assertFalse(self.mod.run_attempt(1)[0])
        self.assertTrue(self.logged("没有开始执行一条龙任务"))

    def test_finish_mark_in_tail_after_exit(self):
        self.emit(5, self.ENTER)
        self.exit_at(10, 0)
        self.emit(11, self.DONE.rstrip())
        self.assertEqual(self.mod.run_attempt(1), (True, True))

    def test_failure_in_tail_after_exit(self):
        self.emit(5, self.ENTER + self.DONE)
        self.exit_at(10, 0)
        self.emit(11, "自动地脉花执行失败:领取奖励失败")
        self.assertEqual(self.mod.run_attempt(1), (False, False))

    def test_exit_code_during_tail_wait_counts(self):
        self.emit(5, self.ENTER + self.DONE)
        self.game_at(10, False)
        self.exit_at(11, 7)  # 游戏先关，等尾部日志时 BetterGI 异常退出
        self.assertFalse(self.mod.run_attempt(1)[0])

    def test_game_closed_needs_finish_mark(self):
        for text, ok in ((self.ENTER + self.DONE, True), (self.ENTER, False)):
            with self.subTest(ok=ok):
                base = self.clock.now - self.clock.start
                self.game = True
                self.emit(base + 5, text)
                self.game_at(base + 10, False)
                self.assertEqual(self.mod.run_attempt(1), (ok, True))

    def test_game_restart_before_entering_is_not_the_end(self):
        self.game_at(8, False)
        self.game_at(18, True)
        self.emit(25, self.ENTER + self.DONE)
        self.exit_at(30, 0)
        self.assertEqual(self.mod.run_attempt(1), (True, True))

    def test_earlier_run_mark_is_ignored(self):
        self.append(self.log_path, self.ENTER + self.DONE)
        self.emit(5, self.ENTER)
        self.exit_at(10, 0)
        self.assertFalse(self.mod.run_attempt(1)[0])

    def test_unreadable_log_keeps_offset(self):
        self.assertEqual(self.mod.read_new(self.tmp / "none.log", 500), ("", 500))

    def test_finish_mark_split_between_two_reads(self):
        data = self.DONE.encode("utf-8")
        self.emit(5, self.ENTER.encode("utf-8") + data[:10])
        self.emit(10, data[10:])
        self.exit_at(15, 0)
        self.assertEqual(self.mod.run_attempt(1), (True, True))

    def test_log_file_rolls_over_at_midnight(self):
        self.emit(5, self.ENTER)

        def roll():
            self.append(self.log_path, "自动秘境任务：执行\n")
            self.log_path = self.log_path.with_name("better-genshin-impact20261202.log")
            self.append(self.log_path, "结束自动秘境\n" + self.DONE)
        self.clock.at(10, roll)
        self.exit_at(15, 0)
        self.assertEqual(self.mod.run_attempt(1), (True, True))

    def test_unfinished_domain_beats_finish_mark(self):
        self.emit(5, self.ENTER + "自动秘境任务：执行\n前往目标位置处超时\n" + self.DONE)
        self.exit_at(10, 0)
        self.assertEqual(self.mod.run_attempt(1), (False, True))
        self.assertTrue(self.logged("运行失败：自动秘境没打成（树脂没花），进秘境超时 1 次"))

    def test_finished_domain_is_ok(self):
        self.emit(5, self.ENTER + "自动秘境任务：执行\n结束自动秘境\n" + self.DONE)
        self.exit_at(10, 0)
        self.assertEqual(self.mod.run_attempt(1), (True, True))

    def test_leyline_failure_beats_finish_mark_and_retries(self):
        self.emit(5, self.ENTER + "自动地脉花执行失败:路线走丢\n" + self.DONE)
        self.exit_at(10, 0)
        self.assertEqual(self.mod.run_attempt(1), (False, True))
        self.assertTrue(self.logged("自动地脉花没打完（路线走丢）"))

    def test_claim_failure_is_not_overwritten_by_later_error(self):
        self.emit(5, self.ENTER + "自动地脉花执行失败:领取奖励失败\n")
        self.emit(10, "自动地脉花执行失败:路线走丢\n" + self.DONE)
        self.exit_at(15, 0)
        self.assertEqual(self.mod.main(), 1)
        self.assertEqual(self.mod.subprocess.Popen.call_count, 1)  # 不重试
        self.assertTrue(self.logged("领取奖励失败"))
        self.assertTrue(self.logged("结束：失败"))

    def test_crash_and_timeout_stay_the_main_reason(self):
        self.emit(5, self.ENTER + "自动秘境任务：执行\n")
        self.exit_at(10, 7)
        self.assertFalse(self.mod.run_attempt(1)[0])
        self.assertTrue(self.logged("运行失败：BetterGI 已退出 rc=7；自动秘境没打成"))

        self.child.returncode = None
        base = self.clock.now - self.clock.start
        self.emit(base + 5, self.ENTER + "自动秘境任务：执行\n" + self.DONE)
        self.assertFalse(self.mod.run_attempt(2)[0])
        self.assertTrue(self.logged("第 2 次运行失败：单次运行超过 50 分钟；自动秘境没打成"))

    def test_never_entering_game_times_out(self):
        self.assertEqual(self.mod.run_attempt(1), (False, True))
        self.mod.screenshot.assert_called_once_with("stuck_before_enter")
        self.assertTrue(self.logged("运行失败：没能进入游戏"))


class MaintWatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mod = load_script("script_chain/scripts/mab_patch.py")
        self.mod.subprocess = SimpleNamespace()  # 测试不许启动真实程序
        self.path = Path(tmp.name) / "gui.log"
        self.path.write_bytes(self.mod.MAINT_MARK + b"\n")  # 启动前的旧内容不算
        self.watch = self.mod.MaintWatch(str(self.path))

    def poll(self, now, hit=False):
        if hit:
            with self.path.open("ab") as f:
                f.write(self.mod.MAINT_MARK + b"\n")
        return self.watch.poll(now)

    def test_two_hits_50_seconds_apart_do_not_fire(self):
        self.assertFalse(self.poll(0, True))
        for now in range(2, 50, 2):
            self.assertFalse(self.poll(now))
        self.assertFalse(self.poll(50, True))
        for now in range(52, 120, 2):
            self.assertFalse(self.poll(now), now)

    def test_continuous_hits_fire_once_at_45_seconds(self):
        fired = [now for now in range(0, 120, 5) if self.poll(now, True)]
        self.assertEqual(fired, [45])

    def test_gap_restarts_the_window(self):
        fired = [now for now in (*range(0, 41, 5), *range(60, 121, 5)) if self.poll(now, True)]
        self.assertEqual(fired, [105])

    def test_gap_boundary(self):
        self.poll(0, True)
        self.poll(14, True)
        self.assertEqual(self.watch.first, 0)
        self.poll(29, True)  # 正好隔 15 秒：重新计时
        self.assertEqual(self.watch.first, 29)

    def test_old_content_and_quiet_log_do_not_fire(self):
        self.assertFalse(any(self.poll(now) for now in range(0, 120, 2)))


class IsolationTests(unittest.TestCase):
    def test_fakes_do_not_replace_global_modules(self):
        load_script("script_chain/scripts/bgi_retry.py").subprocess = None
        self.assertTrue(callable(subprocess.Popen))


if __name__ == "__main__":
    unittest.main()
