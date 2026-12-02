"""离线晨检，只使用合成记录、临时库和无窗口的页面替身。"""
import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dashboard import diagnostics as diag
from tools import daily_digest

DAY = dt.date(2026, 12, 2)


def step(status="success", duration=100, reason=""):
    return dict(name="ok-ww-daily.exe", status=status, duration=duration, reason=reason)


def run(*steps, day=DAY, start="05:01:10", **kwargs):
    return dict(date=day.isoformat(), start=start, finished=True, steps=list(steps)) | kwargs


class DiagnosticsTests(unittest.TestCase):
    def test_empty_and_broken_sources_are_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.db"
            self.assertTrue(diag.read_history(path)[1])
            self.assertFalse(path.exists())
            for content in (b"", b"invalid sqlite"):
                path.write_bytes(content)
                self.assertTrue(diag.read_history(path)[1])
                self.assertEqual(path.read_bytes(), content)
            path = path.with_suffix(".json")
            path.write_text("{")
            self.assertTrue(diag.read_history(path)[1])
            self.assertEqual(diag.stability_text(diag.analyze([])), "")

    def test_json_legacy_and_dirty_rows(self):
        runs = [None, 1, {"date": "2026-11-31"}, run(start="xx"),
                run(None, step(status=[], duration=[]), step(duration=float("inf")))]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.json"
            path.write_text(json.dumps({"runs": dict(enumerate(runs))}))
            rows, notice = diag.read_history(path)
            self.assertFalse(notice)
            r = diag.analyze(rows, today=DAY)
        self.assertEqual((r["runs"], r["green"]), (1, 0))
        self.assertEqual(sum(s["abnormal"] for s in r["steps"]), 2)
        self.assertIsNone(r["latest"]["steps"][-1]["duration"])

    def test_rates_and_outcomes(self):
        rows = [run(step(), step("skipped")), run(step("failed", reason="游戏停服维护中")),
                run(step("failed"), step("partial")), run(step("timeout"), step("interrupted")),
                run(step("running"), finished=False, running=True), run(step(), finished=False)]
        r = diag.analyze(rows, today=DAY)
        s = r["steps"][0]
        self.assertEqual((r["runs"], r["green"], r["unfinished"]), (6, 1, 1))
        self.assertAlmostEqual(r["green_rate"], 1/6)
        self.assertEqual((s["failed"], s["counts"]["maintenance"], s["abnormal"]), (2, 1, 4))
        self.assertAlmostEqual(s["success_rate"], 2/6)
        self.assertFalse(diag.analyze(rows[1:2], today=DAY)["has_issue"])
        self.assertFalse(diag.analyze(rows[4:5], today=DAY)["has_issue"])

    def test_percentiles_and_warning_boundaries(self):
        def report(times, age=1):
            rows = [run(step(duration=t), day=DAY-dt.timedelta(days=age)) for t in times[:-1]]
            return diag.analyze([*rows, run(step(duration=times[-1]))], today=DAY)
        r = report([90, 100, 110, 160])
        self.assertEqual((r["steps"][0]["p50"], r["steps"][0]["p90"]), (105, 145))
        self.assertEqual((r["warnings"][0]["baseline"], r["warnings"][0]["samples"]), (100, 3))
        for times, age in [([100, 100, 200], 1), ([100]*3+[159], 1), ([200]*3+[299], 1),
                           ([100]*3+[300], 7)]:
            self.assertEqual(report(times, age)["warnings"], [])
        self.assertTrue(report([200]*3+[300], 6)["warnings"])
        single = diag.analyze([run(step(), day=DAY-dt.timedelta(days=1))]*3 +
                              [run(step(duration=200))], date=DAY)
        self.assertEqual((single["runs"], single["steps"][0]["p50"], len(single["warnings"])), (1, 200, 1))

    def test_wrapper_time_limit_and_maintenance_check_error(self):
        r = diag.analyze([run(step("failed", reason="单次运行超过 45 分钟"),
                              step("failed", reason="维护检查不可用"))], date=DAY)
        self.assertEqual(r["steps"][0]["counts"], {"timeout": 1, "failed": 1})

    def test_window_and_morning_selection(self):
        rows = [run(step(), day=DAY-dt.timedelta(days=n)) for n in (30, 29, 7, 6, 0, -1)]
        rows.append(run(step(), start="07:00:00", kind="debug"))
        self.assertEqual(diag.analyze(rows, today=DAY)["runs"], 3)
        self.assertEqual(diag.analyze(rows, days=30, today=DAY)["runs"], 5)
        self.assertEqual(diag.analyze(rows, date=DAY)["latest"]["start"], "05:01:10")
        self.assertEqual(diag.analyze(rows[-1:], date=DAY)["latest"]["kind"], "debug")

    def test_fault_group_and_midnight(self):
        steps = [step("failed", reason=f"启动器 {n} 次找不到开始游戏按钮") |
                 dict(start="00:01:00", end="00:02:05") for n in (3, 4)]
        r = diag.analyze([run(*steps, step("timeout"), start="23:59:00")], date=DAY)
        fault = r["faults"][0]
        self.assertEqual((fault["reason"], fault["count"], fault["last_seen"]),
                         ("启动器卡住", 2, "2026-12-03 00:01:00"))
        self.assertTrue(fault["hint"])
        self.assertEqual(r["latest"]["steps"][0]["duration"], 65)

    def test_page_summary_only_visible_content_invalidates(self):
        from console import pages
        r = diag.analyze([run(step("failed"))], today=DAY)
        text = diag.stability_text(r)
        self.assertIn("异常步骤：鸣潮", text)
        fake = SimpleNamespace(_rebuild=mock.Mock())
        render = pages.HistoryPage.render
        self.assertTrue(render(fake, {"history": {"stability": text}}))
        r["source_notice"] = "额外元数据"
        self.assertFalse(render(fake, {"history": {"stability": diag.stability_text(r)}}))
        r["warnings"].append({"name": "鸣潮"})
        self.assertIn("耗时预警：鸣潮", diag.stability_text(r))
        self.assertTrue(render(fake, {"history": {"stability": diag.stability_text(r)}}))

    def test_local_logs_override_persisted_snapshot_without_writing(self):
        from dashboard import history, paths, control
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "history.json"
            day = DAY.isoformat()
            stale = run(step("failed"), id="20261202-050110")
            path.write_text(json.dumps({"runs": {"a": stale}}))
            before = path.read_bytes()
            (root / (paths.RUNNER_LOG_PREFIX + "." + day)).write_text(
                "[05:01:10.000] [x] [INFO]: runner log file: example\n"
                "[05:01:11.000] [x] [INFO]: 已完成全部脚本\n", encoding="utf-8")
            with mock.patch.object(history, "HISTORY_FILE", path), mock.patch.object(paths, "LOG_DIR", root), \
                    mock.patch.object(control, "runner_alive", side_effect=AssertionError):
                rows, notice = daily_digest.local_runs()
            self.assertFalse(notice)
            self.assertEqual([r["steps"] for r in rows], [[]])
            self.assertEqual(path.read_bytes(), before)

    def test_legacy_sqlite_embedded_steps_and_bad_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE runs(date, start, steps)")
                db.executemany("INSERT INTO runs VALUES (?, '05:01:00', ?)",
                               [(DAY.isoformat(), s) for s in (json.dumps([step()]), "{broken")])
                db.commit()
            rows, notice = diag.read_history(path)
            self.assertFalse(notice)
            r = diag.analyze(rows, date=DAY)
            self.assertEqual((r["runs"], r["unfinished"], r["green"]), (2, 2, 0))

    def test_cli_json_markdown_date_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test #1.db"
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE runs(id, date, start, finished)")
                db.execute("CREATE TABLE steps(run_id, step_index, name, status, reason)")
                db.execute("INSERT INTO runs VALUES (1, ?, '05:01:01', 1)", (DAY.isoformat(),))
                db.execute("INSERT INTO steps VALUES (1, 1, '鸣潮', 'failed', '登录卡住')")
                db.commit()
            before = path.read_bytes()
            def cli(*args):
                return subprocess.run([sys.executable, "-W", "error::SyntaxWarning", daily_digest.__file__,
                                       "--db", str(path), *args], capture_output=True, encoding="utf-8",
                                      env=os.environ | {"PYTHONIOENCODING": "utf-8"}, timeout=15)
            opts = ["--date", DAY.isoformat()]
            result = cli(*opts, "--json", "--fail-on-issue")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(json.loads(result.stdout)["faults"][0]["reason"], "登录界面异常")
            default = cli(*opts)
            self.assertEqual(default.returncode, 0, default.stderr)
            self.assertEqual(default.stdout, cli(*opts, "--markdown").stdout)
            self.assertIn("| 鸣潮 |", default.stdout)
            self.assertIn("05:01:01", default.stdout)
            self.assertEqual(cli("--date", "2001-01-01", "--fail-on-issue").returncode, 0)
            self.assertEqual(cli("--days", "0").returncode, 2)
            self.assertEqual(cli("--days", "30").returncode, 0)
            self.assertEqual(path.read_bytes(), before)
