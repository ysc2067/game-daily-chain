import unittest
from pathlib import Path

from dashboard import log_parser as lp

HEAD = "[04:01:03.618] [runner_logging.py 51] [INFO]: runner log file: D:\\x\\script_chainer_runner.log\n"


def L(t, msg):
    return f"[{t}.000] [script_runner.py 128] [INFO]: {msg}\n"


def S(t, msg):
    return f"[{t}.000] [script_runner.py 174] [INFO]: [脚本] {msg}\n"


class ParseTests(unittest.TestCase):
    def test_full_run_with_python_and_game_steps(self):
        text = (HEAD
                + L("04:01:03", "执行 Python 脚本 开跑前清理残留进程...")
                + L("04:01:04", "Python 脚本执行完成 开跑前清理残留进程")
                + L("04:01:04", "10秒后开始下一个脚本")
                + L("04:01:14", "脚本进程启动成功 D:\\BetterGI\\BetterGI.exe")
                + L("04:01:15", "等待打开 原神")
                + L("04:01:17", "正在运行 原神")
                + L("04:09:13", "运行结束 原神")
                + L("04:09:13", "游戏或脚本被关闭 原神")
                + L("04:09:14", "已完成全部脚本"))
        runs = lp.parse(text, "2026-11-08")
        self.assertEqual(len(runs), 1)
        r = runs[0]
        self.assertTrue(r["finished"])
        self.assertEqual(r["id"], "20261108-040103")
        self.assertEqual([s["status"] for s in r["steps"]], ["success", "success"])
        self.assertEqual(r["steps"][1]["script_path"], "D:\\BetterGI\\BetterGI.exe")
        self.assertEqual(lp.duration_seconds(r["steps"][1]["start"], r["steps"][1]["end"]), 480)

    def test_timeout(self):
        text = (HEAD + L("05:34:02", "脚本进程启动成功 D:\\mab\\mab.exe")
                + L("05:34:03", "等待打开 崩坏3")
                + L("06:04:03", "脚本运行超时 mab.exe")
                + L("06:04:04", "已完成全部脚本"))
        step = lp.parse(text, "2026-11-04")[0]["steps"][0]
        self.assertEqual(step["status"], "timeout")

    def test_wrapper_retry_then_fail(self):
        text = (HEAD + L("06:40:08", "脚本进程启动成功 D:\\ok-nte\\python\\ok-nte-daily.exe")
                + S("06:40:08", "2026-11-08 06:40:08 [异环] 第 1 次运行开始：x")
                + S("06:48:00", "2026-11-08 06:48:00 [异环] 第 1 次运行失败：启动器 4 次找不到开始游戏按钮，用时 8.0 分钟")
                + S("06:48:10", "2026-11-08 06:48:10 [异环] 第 2 次运行开始：x")
                + S("06:56:00", "2026-11-08 06:56:00 [异环] 第 2 次运行失败：启动器 4 次找不到开始游戏按钮，用时 8.0 分钟")
                + S("06:56:05", "2026-11-08 06:56:05 [异环] 结束：失败，总用时 16 分钟")
                + L("06:56:06", "脚本被关闭 异环")
                + L("06:56:07", "已完成全部脚本"))
        step = lp.parse(text, "2026-11-08")[0]["steps"][0]
        self.assertEqual(step["status"], "failed")
        self.assertEqual(step["attempts"], 2)
        self.assertIn("找不到开始游戏按钮", step["reason"])

    def test_wrapper_partial_from_stats(self):
        text = (HEAD + L("04:30:00", "脚本进程启动成功 D:\\ok-nte\\python\\ok-nte-daily.exe")
                + S("04:30:00", "2026-11-08 04:30:00 [异环] 第 1 次运行开始：x")
                + S("04:35:00", "2026-11-08 04:35:00 [异环] 任务统计：成功 2 项 | 失败 1 项 | 跳过 5 项")
                + S("04:35:00", "2026-11-08 04:35:00 [异环] 第 1 次运行成功（进程已退出 rc=0，用时 5.0 分钟）")
                + S("04:35:03", "2026-11-08 04:35:03 [异环] 结束：成功，总用时 5.0 分钟")
                + L("04:35:04", "脚本被关闭 异环")
                + L("04:35:05", "已完成全部脚本"))
        step = lp.parse(text, "2026-11-08")[0]["steps"][0]
        self.assertEqual(step["status"], "partial")
        self.assertIn("失败 1 项", step["reason"])

    def test_mab_failures_are_partial(self):
        text = (HEAD + L("05:00:00", "脚本进程启动成功 D:\\mab\\mab.exe")
                + S("05:03:00", "[2026-11-08 05:03:00,1][DEBUG][notice.py][L1062][send_notice] | 发送通知 WHEN_TASK_FAILED (5): 任务失败 - 任务“乐土每周商店购买”执行失败。")
                + L("05:04:00", "游戏或脚本被关闭 崩坏3")
                + L("05:04:01", "已完成全部脚本"))
        step = lp.parse(text, "2026-11-08")[0]["steps"][0]
        self.assertEqual(step["status"], "partial")
        self.assertEqual(step["failures"], ["乐土每周商店购买"])

    def test_mab_maintenance_killed_early(self):
        text = (HEAD + L("06:32:02", "脚本进程启动成功 D:\mab\mab.exe")
                + S("06:32:27", "[2026-11-26 06:32:27,762][INFO][logoutput_widget.py][L416][_render_runtime_log_entry] | [INFO] 停服维护中")
                + S("06:32:28", "[2026-11-26 06:32:28,093][INFO][logoutput_widget.py][L416][_render_runtime_log_entry] | [INFO] 崩坏三需前往客户端进行更新或是停服维护中")
                + L("06:33:13", "游戏或脚本被关闭 崩坏3")
                + L("06:33:14", "已完成全部脚本"))
        step = lp.parse(text, "2026-11-26")[0]["steps"][0]
        self.assertEqual(step["status"], "failed")
        self.assertIn("停服维护", step["reason"])
        self.assertEqual(sum("停服维护" in e["text"] for e in step["events"]), 1)

    def test_mab_maintenance_timeout_shows_reason(self):
        text = (HEAD + L("06:32:02", "脚本进程启动成功 D:\mab\mab.exe")
                + S("06:32:27", "[2026-11-26 06:32:27,762][INFO][x.py][L1][f] | [INFO] 停服维护中")
                + L("07:02:03", "脚本运行超时 mab.exe")
                + L("07:02:04", "已完成全部脚本"))
        step = lp.parse(text, "2026-11-26")[0]["steps"][0]
        self.assertEqual(step["status"], "failed")
        self.assertIn("停服维护", step["reason"])

    def test_wrapper_maintenance_no_retry(self):
        text = (HEAD + L("05:58:32", "脚本进程启动成功 D:\ok-nte\python\ok-nte-daily.exe")
                + S("05:58:32", "2026-11-26 05:58:32 [异环] 第 1 次运行开始：x")
                + S("06:03:00", "2026-11-26 06:03:00 [异环] 停服维护截图：D:\ok-nte\automation\maintenance_20261126-060300.jpg")
                + S("06:03:00", "2026-11-26 06:03:00 [异环] 第 1 次运行失败：游戏停服维护中（预计11点开启），用时 4.5 分钟")
                + S("06:03:00", "2026-11-26 06:03:00 [异环] 游戏在停服维护，重试也进不去，不再重试；维护结束后请在控制台单独补跑")
                + S("06:03:03", "2026-11-26 06:03:03 [异环] 结束：失败，总用时 4.5 分钟")
                + L("06:03:04", "脚本被关闭 异环")
                + L("06:03:05", "已完成全部脚本"))
        step = lp.parse(text, "2026-11-26")[0]["steps"][0]
        self.assertEqual(step["status"], "failed")
        self.assertEqual(step["attempts"], 1)
        self.assertEqual(step["reason"], "游戏停服维护中（预计11点开启）")

    def test_zzz_onedragon_failure(self):
        text = (HEAD + L("05:01:15", "脚本进程启动成功 D:\\ZZZ-OD\\OneDragon-Launcher.exe")
                + S("05:05:04", "[05:05:04.877] [operation.py 702] [ERROR]: 指令[ 一条龙 ] 执行失败 返回状态 执行超时")
                + L("05:06:00", "游戏或脚本被关闭 绝区零")
                + L("05:06:01", "已完成全部脚本"))
        self.assertEqual(lp.parse(text, "2026-11-08")[0]["steps"][0]["status"], "failed")

    def test_disabled_and_debug_run(self):
        text = (HEAD + L("10:54:40", "调试运行脚本链 01: mab.exe")
                + L("10:54:40", "脚本已禁用 跳过 BetterGI.exe")
                + L("10:54:41", "脚本进程启动成功 D:\\mab\\mab.exe")
                + L("10:58:00", "游戏或脚本被关闭 崩坏3")
                + L("10:58:01", "已完成调试脚本"))
        r = lp.parse(text, "2026-11-07")[0]
        self.assertEqual(r["kind"], "debug")
        self.assertEqual(r["debug_target"], "mab.exe")
        self.assertEqual([s["status"] for s in r["steps"]], ["skipped", "success"])

    def test_interrupted_vs_running(self):
        text = (HEAD + L("12:43:10", "脚本进程启动成功 D:\\BetterGI\\BetterGI.exe")
                + L("12:43:13", "正在运行 原神"))
        dead = lp.parse(text, "2026-11-07", runner_alive=False)[0]
        self.assertFalse(dead["running"])
        self.assertEqual(dead["steps"][0]["status"], "interrupted")
        alive = lp.parse(text, "2026-11-07", runner_alive=True)[0]
        self.assertTrue(alive["running"])
        self.assertEqual(alive["steps"][0]["status"], "running")

    def test_interrupted_run_ends_at_its_last_line(self):
        text = (HEAD + L("19:44:26", "脚本进程启动成功 D:\\m7\\March7th Launcher.exe")
                + L("19:44:27", "正在运行 崩坏：星穹铁道")
                + "[20:12:00.000] [runner_logging.py 51] [INFO]: runner log file: x\n"
                + L("20:12:01", "已完成全部脚本"))
        first = lp.parse(text, "2026-11-07")[0]
        self.assertEqual(first["end"], "19:44:27")
        self.assertEqual(first["steps"][0]["status"], "interrupted")
        self.assertEqual(first["steps"][0]["reason"], "运行被中途停止")

    def test_multiple_runs_split(self):
        text = (HEAD + L("04:01:04", "已完成全部脚本")
                + "[10:06:35.000] [runner_logging.py 51] [INFO]: runner log file: x\n"
                + L("10:06:36", "已完成全部脚本"))
        runs = lp.parse(text, "2026-11-07")
        self.assertEqual([r["start"] for r in runs], ["04:01:03", "10:06:35"])

    def test_real_logs_parse_without_errors(self):
        log_dir = Path(r"D:\download\OneDragon-ScriptChainer-v1.3.0\.log")
        files = sorted(log_dir.glob("script_chainer_runner.log*"))
        if not files:
            self.skipTest("no real logs")
        for f in files:
            runs = lp.parse(f.read_text(encoding="utf-8", errors="replace"), "2026-11-07")
            self.assertTrue(runs, f.name)
            for r in runs:
                for s in r["steps"]:
                    self.assertIn(s["status"], lp.STATUS_TEXT)


if __name__ == "__main__":
    unittest.main()
