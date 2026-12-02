"""详情日志不串天、跨午夜、维护截图白名单、历史矩阵签名、维护面板识别、详情轮询防重入。

纯离线：只用临时目录和 mock，不创建窗口、不碰真实工具目录。
"""
from __future__ import annotations

import datetime as dt
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dashboard import details, paths

try:  # 控制台模块依赖 PySide6 / qfluentwidgets；只导入、不建窗口
    from console import dialogs, pages
except Exception as e:  # noqa: BLE001
    dialogs = pages = None
    _UI_IMPORT_ERROR = e
else:
    _UI_IMPORT_ERROR = None


def _ts(s: str) -> float:
    return dt.datetime.fromisoformat(s).timestamp()


def _write(p: Path, lines: list[str], mtime: str | None = None) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if mtime:
        os.utime(p, (_ts(mtime), _ts(mtime)))
    return p


class _TempGames(unittest.TestCase):
    """把 paths.GAMES / ALLOWED_FILE_DIRS 指到临时目录。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ok = self.root / "ok-ww"
        self.bgi = self.root / "BetterGI"
        self.zzz = self.root / "ZZZ"
        self.games = {
            "OK.exe": {
                "label": "鸣潮", "tool": "ok-ww",
                "logs": [
                    {"current": str(self.ok / "automation" / "daily_retry.log")},
                    {"current": str(self.ok / "logs" / "ok-script.log"),
                     "rotated": str(self.ok / "logs" / "ok-script.{date}.log")},
                ],
                "shots": [{"dir": str(self.ok / "screenshots"), "glob": "*.png"},
                          {"dir": str(self.ok / "automation"), "glob": "*.jpg"}],
            },
            "BGI.exe": {
                "label": "原神", "tool": "BetterGI",
                "logs": [{"current": str(self.bgi / "log" / "better-genshin-impact{ymd}.log")},
                         {"current": str(self.bgi / "automation" / "bgi_retry.log")}],
                "shots": [{"dir": str(self.bgi / "automation"), "glob": "*.png"}],
            },
            "ZZZ.exe": {
                "label": "绝区零", "tool": "ZZZ-OD",
                "logs": [{"current": str(self.zzz / "log.txt"), "rotated": str(self.zzz / "log.txt.{date}")}],
            },
        }
        allowed = [Path(s["dir"]) for g in self.games.values() for s in g.get("shots", [])]
        self._patches = [mock.patch.object(paths, "GAMES", self.games),
                         mock.patch.object(paths, "ALLOWED_FILE_DIRS", allowed)]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def logs_of(self, game, *args):
        return {Path(x["file"]).name: x["lines"] for x in details.tool_logs(game, *args)}


# ---------------------------------------------------------------- #14 日志不串天 / 跨午夜
class TestLogsNoCrossDay(_TempGames):
    def test_full_date_lines_same_clock_on_two_days(self):
        _write(self.ok / "automation" / "daily_retry.log", [
            "2026-12-01 06:00:00 [鸣潮] 昨天：第 1 次运行开始",
            "2026-12-01 06:05:00 [鸣潮] 昨天：结束：失败",
            "2026-12-02 06:00:00 [鸣潮] 今天：第 1 次运行开始",
            "2026-12-02 06:05:00 [鸣潮] 今天：结束：成功",
        ], "2026-12-02 06:05:00")
        lines = self.logs_of("OK.exe", "2026-12-02", "05:59:00", "06:10:00")["daily_retry.log"]
        self.assertEqual(len(lines), 2)
        self.assertTrue(all("今天" in x for x in lines), lines)

    def test_time_only_rotated_and_current_same_clock(self):
        _write(self.zzz / "log.txt.2026-12-01", ["[06:00:00.000] [INFO]: 昨天的内容"], "2026-12-01 23:59:00")
        _write(self.zzz / "log.txt", ["[06:00:00.000] [INFO]: 今天的内容"], "2026-12-02 06:30:00")
        lines = self.logs_of("ZZZ.exe", "2026-12-02", "05:59:00", "06:10:00")["log.txt"]
        self.assertEqual(lines, ["[06:00:00.000] [INFO]: 今天的内容"])
        old = self.logs_of("ZZZ.exe", "2026-12-01", "05:59:00", "06:10:00")
        self.assertEqual(old["log.txt.2026-12-01"], ["[06:00:00.000] [INFO]: 昨天的内容"])

    def test_continuation_lines_follow_previous_stamp(self):
        _write(self.ok / "automation" / "daily_retry.log", [
            "2026-12-01 06:01:00 [鸣潮] 昨天出错",
            "Traceback 续行（昨天）",
            "2026-12-02 06:01:00 [鸣潮] 今天出错",
            "Traceback 续行（今天）",
        ], "2026-12-02 06:02:00")
        lines = self.logs_of("OK.exe", "2026-12-02", "06:00:00", "06:10:00")["daily_retry.log"]
        self.assertEqual(lines, ["2026-12-02 06:01:00 [鸣潮] 今天出错", "Traceback 续行（今天）"])


class TestCrossMidnight(_TempGames):
    def test_step_window(self):
        t0, t1 = details.step_window("2026-12-01", "23:55:00", "00:10:00")
        self.assertEqual((t0, t1), (dt.datetime(2026, 12, 1, 23, 55), dt.datetime(2026, 12, 2, 0, 10)))
        # 步骤开始早于所在运行开始：已经过了午夜
        t0, t1 = details.step_window("2026-12-01", "00:05:00", "00:20:00", run_start="23:50:00")
        self.assertEqual((t0, t1), (dt.datetime(2026, 12, 2, 0, 5), dt.datetime(2026, 12, 2, 0, 20)))

    def test_dated_files_on_both_days(self):
        _write(self.bgi / "log" / "better-genshin-impact20261201.log",
               ["[23:40:00.000] [INF] 之前", "[23:56:00.000] [INF] 前一天的部分"], "2026-12-01 23:59:59")
        _write(self.bgi / "log" / "better-genshin-impact20261202.log",
               ["[00:05:00.000] [INF] 过了午夜", "[00:30:00.000] [INF] 之后"], "2026-12-02 00:30:00")
        got = details.tool_logs("BGI.exe", "2026-12-01", "23:55:00", "00:10:00", "23:50:00")
        self.assertEqual(got[0]["lines"], ["[23:56:00.000] [INF] 前一天的部分", "[00:05:00.000] [INF] 过了午夜"])
        self.assertEqual(len(got[0]["files"]), 2)

    def test_undated_current_file_rolls_over_midnight(self):
        _write(self.zzz / "log.txt", [
            "[23:50:00.000] 太早",
            "[23:58:00.000] 午夜前",
            "[00:02:00.000] 午夜后",
            "[00:40:00.000] 太晚",
        ], "2026-12-02 00:40:00")
        lines = self.logs_of("ZZZ.exe", "2026-12-01", "23:55:00", "00:10:00", "23:50:00")["log.txt"]
        self.assertEqual(lines, ["[23:58:00.000] 午夜前", "[00:02:00.000] 午夜后"])

    def test_stamp_lines_mixed_formats(self):
        lines = ["[05:00:00] 开头只有时分秒", "[2026-12-02 06:45:37,887][INFO] 带日期",
                 "[06:51:24][信息] 只有时分秒", "没有时间的续行", "[00:01:00] 过了午夜"]
        stamps = details.stamp_lines(lines, None, dt.date(2026, 12, 3))
        self.assertEqual(stamps[0], dt.datetime(2026, 12, 2, 5, 0))  # 排在第一条带日期的行之前
        self.assertEqual(stamps[1], dt.datetime(2026, 12, 2, 6, 45, 37))
        self.assertEqual(stamps[2], dt.datetime(2026, 12, 2, 6, 51, 24))
        self.assertIsNone(stamps[3])
        self.assertEqual(stamps[4], dt.datetime(2026, 12, 3, 0, 1))


# ---------------------------------------------------------------- #14 截图发现与白名单
class TestScreenshots(_TempGames):
    def test_ok_maintenance_jpg_and_genshin_png_found(self):
        _write(self.ok / "screenshots" / "fail.png", ["x"], "2026-12-02 06:03:00")
        _write(self.ok / "automation" / "maintenance_20261202-060400.jpg", ["x"], "2026-12-02 06:04:00")
        _write(self.ok / "automation" / "maintenance_20261201-060400.jpg", ["x"], "2026-12-01 06:04:00")
        _write(self.ok / "automation" / "daily_retry.log", ["x"], "2026-12-02 06:04:30")
        _write(self.ok / "automation" / "note.png", ["x"], "2026-12-02 06:04:30")  # 该目录只认 .jpg
        shots = details.screenshots("OK.exe", "2026-12-02", "06:00:00", "06:10:00")
        self.assertEqual([s["name"] for s in shots], ["fail.png", "maintenance_20261202-060400.jpg"])

        _write(self.bgi / "automation" / "20261202_051000_stuck_before_enter.png", ["x"], "2026-12-02 05:10:00")
        _write(self.bgi / "automation" / "bgi_retry.log", ["x"], "2026-12-02 05:10:00")
        shots = details.screenshots("BGI.exe", "2026-12-02", "05:00:00", "05:30:00")
        self.assertEqual([s["name"] for s in shots], ["20261202_051000_stuck_before_enter.png"])
        self.assertEqual(shots[0]["time"], "05:10:00")

    def test_cross_midnight_screenshots(self):
        _write(self.ok / "screenshots" / "a.png", ["x"], "2026-12-01 23:58:00")
        _write(self.ok / "screenshots" / "b.png", ["x"], "2026-12-02 00:03:00")
        shots = details.screenshots("OK.exe", "2026-12-01", "23:55:00", "00:10:00", "23:50:00")
        self.assertEqual([s["name"] for s in shots], ["a.png", "b.png"])

    def test_allowlist(self):
        good = _write(self.ok / "automation" / "maintenance_1.jpg", ["x"])
        self.assertTrue(details.is_allowed_file(str(good)))
        outside = _write(self.root / "elsewhere" / "evil.jpg", ["x"])
        self.assertFalse(details.is_allowed_file(str(outside)))
        traversal = str(self.ok / "automation" / ".." / ".." / "elsewhere" / "evil.jpg")
        self.assertFalse(details.is_allowed_file(traversal))
        self.assertFalse(details.is_allowed_file(str(self.ok / "automation" / "daily_retry.log")))
        self.assertFalse(details.is_allowed_file(str(self.ok / "automation")))  # 目录本身
        self.assertFalse(details.is_allowed_file("C:\\Windows\\win.ini"))



class TestRealShotSources(unittest.TestCase):
    """仓库里的实际配置：OK 包装器维护截图、原神截图目录都在截图来源和白名单里（只读配置，不碰文件）。"""

    def test_sources_and_allowlist(self):
        for proc in ("Client-Win64-Shipping.exe", "HTGame.exe"):
            srcs = paths.GAMES[proc]["shots"]
            self.assertIn("*.jpg", [s["glob"] for s in srcs if Path(s["dir"]).name == "automation"], proc)
        bgi = paths.GAMES["YuanShen.exe"]["shots"]
        self.assertEqual([(Path(s["dir"]).name, s["glob"]) for s in bgi], [("automation", "*.png")])
        allowed = {str(d) for d in paths.ALLOWED_FILE_DIRS}
        for g in paths.GAMES.values():
            for s in g.get("shots", []):
                self.assertIn(str(Path(s["dir"])), allowed)


# ---------------------------------------------------------------- #16 历史矩阵签名
def _history_state(status="success"):
    return {"today": "2026-12-02",
            "history": {"dates": ["2026-12-01", "2026-12-02"],
                        "rows": [{"game_process": "X.exe", "label": "X",
                                  "cells": [{"date": "2026-12-01", "status": "none"},
                                            {"date": "2026-12-02", "status": status, "status_text": "成功"}]}]},
            "recent_runs": [], "runner_alive": False, "cards": []}


@unittest.skipIf(pages is None, f"控制台模块无法导入：{_UI_IMPORT_ERROR}")
class TestHistorySignature(unittest.TestCase):
    def test_skip_when_unchanged_rebuild_when_changed(self):
        fake = SimpleNamespace(_rebuild=mock.Mock())
        render = pages.HistoryPage.render
        self.assertTrue(render(fake, _history_state()))
        self.assertFalse(render(fake, _history_state()))  # 内容一样（不同对象）：跳过
        self.assertEqual(fake._rebuild.call_count, 1)
        self.assertTrue(render(fake, _history_state("failed")))
        self.assertEqual(fake._rebuild.call_count, 2)
        S = _history_state("failed")
        S["today"] = "2026-12-03"  # 跨天高亮也算变化
        self.assertTrue(render(fake, S))

    def test_signature_ignores_unrelated_fields(self):
        a, b = _history_state(), _history_state()
        b["runner_alive"] = True
        b["cards"] = [{"key": "x"}]
        self.assertEqual(pages.history_signature(a), pages.history_signature(b))

    def test_rebuild_failure_does_not_poison_cache(self):
        fake = SimpleNamespace(_rebuild=mock.Mock(side_effect=RuntimeError("boom")))
        with self.assertRaises(RuntimeError):
            pages.HistoryPage.render(fake, _history_state())
        fake._rebuild = mock.Mock()
        self.assertTrue(pages.HistoryPage.render(fake, _history_state()))


# ---------------------------------------------------------------- #16 维护面板
def _entries(*texts):
    return [{"time": "05:01:00", "text": t} for t in texts]


@unittest.skipIf(pages is None, f"控制台模块无法导入：{_UI_IMPORT_ERROR}")
class TestMaintenanceItems(unittest.TestCase):
    def test_bluetooth_close_and_restore(self):
        items = pages.maintenance_items(_entries("蓝牙：已关闭（断开手柄等蓝牙设备），跑完会重新打开",
                                                 "蓝牙：已重新打开"))
        self.assertEqual(items["蓝牙"][1], "fix")
        self.assertEqual(items["蓝牙恢复"], ("已重新打开", "ok"))
        self.assertEqual(pages.restore_failures(items), [])

    def test_prepare_message_is_not_restore(self):
        items = pages.maintenance_items(_entries("HDR：已关闭，跑完会重新打开",
                                                 "蓝牙：开跑前已是关闭（上次关掉后还没打开，跑完会打开）"))
        self.assertNotIn("HDR 恢复", items)
        self.assertNotIn("蓝牙恢复", items)
        self.assertEqual(items["HDR"][1], "fix")
        self.assertEqual(items["蓝牙"][1], "ok")

    def test_pageup_ok_and_pagedown_kept(self):
        items = pages.maintenance_items(_entries("已按 PageDown 隐藏 Afterburner 性能监测",
                                                 "已按 PageUp 显示 Afterburner 性能监测"))
        self.assertEqual(items["性能监测"], ("已按 PageDown 隐藏", "ok"))
        self.assertEqual(items["性能监测恢复"], ("已按 PageUp 调出性能监测", "ok"))

    def test_restore_failures(self):
        items = pages.maintenance_items(_entries(
            "HDR：重新打开失败，可按 Win+Alt+B 手动打开",
            "蓝牙：重新打开出错：OSError()，请在设置里手动打开",
            "按 PageUp 失败（SendInput=0）"))
        self.assertEqual(items["HDR 恢复"][1], "bad")
        self.assertEqual(items["蓝牙恢复"][1], "bad")
        self.assertEqual(items["性能监测恢复"], ("按 PageUp 失败（SendInput=0）", "bad"))
        self.assertEqual(pages.restore_failures(items), ["HDR 恢复", "蓝牙恢复", "性能监测恢复"])

    def test_finish_script_errors(self):
        items = pages.maintenance_items(_entries("蓝牙：收尾出错：KeyError('x')，请在设置里手动打开",
                                                 "按 PageUp 出错：KeyError('x')",
                                                 "蓝牙：关闭失败，连着手柄的话星铁可能卡在点击进入"))
        self.assertEqual(items["蓝牙恢复"][1], "bad")
        self.assertEqual(items["性能监测恢复"][1], "bad")
        self.assertEqual(items["蓝牙"][1], "bad")

    def test_later_success_overrides_earlier_failure(self):
        items = pages.maintenance_items(_entries("按 PageUp 失败（SendInput=0）",
                                                 "已按 PageUp 显示 Afterburner 性能监测"))
        self.assertEqual(pages.restore_failures(items), [])


# ---------------------------------------------------------------- #15 详情轮询
@unittest.skipIf(dialogs is None, f"控制台模块无法导入：{_UI_IMPORT_ERROR}")
class TestStepDialogPolling(unittest.TestCase):
    def _fake(self):
        D = dialogs.StepDialog
        f = SimpleNamespace(run_id="r", index=0, data=None, _seq=0, _inflight=False, _closed=False,
                            timer=mock.Mock(), title=mock.Mock(), render=mock.Mock())
        for name in ("load", "_loaded", "_failed", "_schedule", "_stop_polling"):
            setattr(f, name, getattr(D, name).__get__(f))
        return f

    def test_single_inflight_and_sequence(self):
        f = self._fake()
        calls = []
        with mock.patch.object(dialogs, "run_bg", lambda fn, ok, fail=None: calls.append((ok, fail))):
            f.load()
            f.load()  # 上一次还没回来：不再发
            self.assertEqual(len(calls), 1)
            calls[0][0]({"status": "running"})
            f.render.assert_called_once()
            f.timer.start.assert_called_once_with(dialogs.POLL_MS)
            f.load()
            self.assertEqual(len(calls), 2)
            calls[0][0]({"status": "success"})  # 旧请求迟到的结果：忽略
            self.assertEqual(f.render.call_count, 1)
            self.assertTrue(f._inflight)
            calls[1][0]({"status": "success"})
            self.assertEqual(f.render.call_count, 2)
            f.timer.stop.assert_called()

    def test_closed_dialog_ignores_results_and_stops(self):
        f = self._fake()
        calls = []
        with mock.patch.object(dialogs, "run_bg", lambda fn, ok, fail=None: calls.append((ok, fail))):
            f.load()
            f._stop_polling()
            f.timer.stop.assert_called()
            calls[0][0]({"status": "running"})
            f.render.assert_not_called()
            f.timer.start.assert_not_called()
            f.load()
            self.assertEqual(len(calls), 1)

    def test_failure_retries_only_while_running(self):
        f = self._fake()
        calls = []
        with mock.patch.object(dialogs, "run_bg", lambda fn, ok, fail=None: calls.append((ok, fail))):
            f.load()
            calls[0][1]("读不到")
            f.title.setText.assert_called_once()
            f.timer.start.assert_not_called()
            f.data = {"status": "running"}
            f.load()
            calls[1][1]("暂时读不到")
            f.timer.start.assert_called_once_with(dialogs.POLL_RETRY_MS)

    def test_plan_shot_update_incremental(self):
        shots = [{"path": f"p{i}"} for i in range(3)]
        add, remove = dialogs.plan_shot_update([], shots, 12)
        self.assertEqual([s["path"] for s in add], ["p0", "p1", "p2"])
        self.assertEqual(remove, [])
        add, remove = dialogs.plan_shot_update(["p0", "p1", "p2"], shots + [{"path": "p3"}], 12)
        self.assertEqual([s["path"] for s in add], ["p3"])  # 只加新的，不重建
        self.assertEqual(remove, [])
        add, remove = dialogs.plan_shot_update(["p0", "p1", "p2"], shots + [{"path": "p3"}], 3)
        self.assertEqual([s["path"] for s in add], ["p3"])
        self.assertEqual(remove, ["p0"])  # 超出数量去掉最旧的
        self.assertEqual(dialogs.plan_shot_update(["p0"], [{"path": "p0"}], 12), ([], []))


if __name__ == "__main__":
    unittest.main()
