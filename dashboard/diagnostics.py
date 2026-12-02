"""只读晨检。日期按轮次启动日，耗时只统计成功且有有效计时的步骤。"""
from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path, PureWindowsPath
from statistics import median

from .log_parser import STATUS_TEXT, duration_seconds


LABELS = {**STATUS_TEXT, "maintenance": "维护跳过", "unknown": "记录不完整"}
ISSUES = {"partial", "failed", "timeout", "interrupted", "unknown"}
GAME_NAMES = {
    "bgi-daily.exe": "原神", "bettergi.exe": "原神", "ok-ww-daily.exe": "鸣潮",
    "ok-nte-daily.exe": "异环", "mab.exe": "崩坏3", "onedragon-launcher.exe": "绝区零",
    "march7th launcher.exe": "星穹铁道",
}
FAULTS = [
    (("找不到开始游戏按钮", "启动器卡"), "启动器卡住", "检查启动器是否有更新或弹窗"),
    (("登录",), "登录界面异常", "检查登录界面和网络状态"),
    (("缺少包装器结束记录", "完成标记", "缺少本轮一条龙结束记录"), "缺少完成记录", "查看包装器最后一次尝试的日志"),
    (("更新下载超时",), "更新下载超时", "检查启动器下载进度和网络状态"),
    (("单次运行超过", "超过运行时间上限"), "超过运行时限", "检查最后一次进度记录及超时设置"),
    (("自动秘境没打成",), "自动秘境未完成", "查看进入秘境时的工具日志"),
    (("自动地脉花没打完",), "地脉花未完成", "查看地脉花任务停止前的日志"),
    (("配置不合法",), "配置不合法", "核对该步骤的脚本路径与参数"),
    (("启动失败", "创建失败"), "进程启动失败", "检查可执行文件路径和启动权限"),
    (("退出码", "异常退出", "已退出 rc="), "进程已退出", "检查工具退出码和退出前的日志"),
]


def _sqlite_runs(path):
    """接受 runs 的 steps JSON 列，或通过 runs.id / steps.run_id 关联的表。"""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        db.text_factory = lambda raw: raw.decode("utf-8", errors="replace")
        db.execute("BEGIN")
        cols = {r[1] for r in db.execute("PRAGMA table_info(runs)")}
        if not {"date", "start"} <= cols:
            return [], "缺少可识别的运行表或日期字段"
        runs = [dict(r) for r in db.execute("SELECT * FROM runs")]
        if "steps" in cols:
            for run in runs:
                try:
                    run["steps"] = json.loads(run["steps"])
                except (ValueError, TypeError, RecursionError):
                    run["steps"] = None
        else:
            cols = {r[1] for r in db.execute("PRAGMA table_info(steps)")}
            if "run_id" not in cols:
                return [], "缺少步骤记录"
            groups = defaultdict(list)
            order = " ORDER BY step_index" if "step_index" in cols else ""
            for row in db.execute("SELECT * FROM steps" + order):
                groups[row["run_id"]].append(dict(row))
            for run in runs:
                run["steps"] = groups.get(run.get("id"), [])
        return runs, ""


def read_history(path: Path):
    """读取快照，不调用会持久化日志的 history.all_runs。"""
    try:
        if not path.is_file():
            return [], "未找到历史文件"
        if path.suffix.lower() != ".json":
            return _sqlite_runs(path)
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        runs = data.get("runs") if isinstance(data, dict) else data
        if isinstance(runs, dict):
            return list(runs.values()), ""
        if isinstance(runs, list):
            return runs, ""
        return [], "无法识别历史结构"
    except (OSError, ValueError, sqlite3.Error, RecursionError):
        return [], "历史文件损坏或暂时无法读取"


def _text(value):
    return value if isinstance(value, str) else ""


def _clock(value):
    try:
        return dt.datetime.strptime(_text(value), "%H:%M:%S").strftime("%H:%M:%S")
    except ValueError:
        return ""


def _step(raw):
    rec = raw if isinstance(raw, dict) else {}
    name = PureWindowsPath(_text(rec.get("name"))).name or "未知步骤"
    reason = _text(rec.get("reason"))
    status = _text(rec.get("status"))
    if status in ("failed", "skipped", "timeout") and any(
            tag in reason for tag in ("停服维护", "维护中", "维护跳过")):
        status = "maintenance"
    elif status == "failed" and reason.startswith(("等待游戏更新下载超时", "单次运行超过")):
        status = "timeout"
    if status not in LABELS:
        status = "unknown"
    start, end = _clock(rec.get("start")), _clock(rec.get("end"))
    seconds = rec.get("duration")
    if start and end:
        seconds = duration_seconds(start, end)
    elif type(seconds) not in (int, float) or not 0 <= seconds <= 86400:
        seconds = None
    fault = hint = ""
    if status in ISSUES:
        fault, hint = next(((label, tip) for words, label, tip in FAULTS
                            if any(w in reason for w in words)),
                           (LABELS[status], "查看该步骤结束前的工具日志"))
    return dict(name=GAME_NAMES.get(name.lower(), name), status=status, start=start, end=end,
                duration=seconds, fault=fault, hint=hint)


def _p90(values):
    # 与连续分位数定义一致，在相邻两个有序样本间线性插值。
    ordered = sorted(values)
    pos = (len(ordered) - 1) * 0.9
    lo, hi = math.floor(pos), math.ceil(pos)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo), 2)


def analyze(runs, days=7, date=None, *, today=None):
    """date 指定单日；预警始终回看该步骤最新观测日前 6 天及当天的较早样本。"""
    end = date or today or dt.date.today()
    if days < 1:
        raise ValueError("天数必须为正整数")
    begin = end if date else dt.date.fromordinal(max(1, end.toordinal() - days + 1))
    earliest = dt.date.fromordinal(max(1, begin.toordinal() - 6)).isoformat()
    first, last = begin.isoformat(), end.isoformat()
    rows = []
    for run in runs:
        if not isinstance(run, dict):
            continue
        day = _text(run.get("date"))
        if not earliest <= day <= last:
            continue
        try:
            if dt.date.fromisoformat(day).isoformat() != day:
                continue
        except ValueError:
            continue
        start = _clock(run.get("start"))
        if start:
            rid = str(run.get("id", "")) if isinstance(run.get("id"), (str, int)) else ""
            suffix = rid.partition("_")[2]
            seq = int(suffix) if suffix.isascii() and suffix.isdigit() and len(suffix) < 10 else 1
            rows.append((day, start, seq, run))

    counts, samples = defaultdict(Counter), defaultdict(list)
    latest_steps, faults = {}, {}
    total = green = unfinished = 0
    latest = morning = None
    for day, start, _, run in sorted(rows, key=lambda item: item[:3]):
        in_window = day >= first
        raw_steps = run.get("steps")
        steps = [_step(s) for s in raw_steps] if isinstance(raw_steps, list) else [_step(None)]
        day_num = dt.date.fromisoformat(day).toordinal()
        for step in steps:
            name, status, seconds = step["name"], step["status"], step["duration"]
            good_time = status == "success" and seconds is not None and seconds > 0
            if in_window:
                counts[name][status] += 1
                latest_steps[name] = (day_num, seconds if good_time else None)
                if step["fault"]:
                    key = (name, step["fault"])
                    stamp = dt.datetime.fromisoformat(day + "T" + (step["start"] or start))
                    if step["start"] and step["start"] < start and stamp.date() < dt.date.max:
                        stamp += dt.timedelta(days=1)
                    item = faults.setdefault(key, dict(name=name, reason=step["fault"], count=0,
                                                        last_seen="", hint=step["hint"]))
                    item["count"] += 1
                    item["last_seen"] = max(item["last_seen"], stamp.isoformat(sep=" "))
            if good_time:
                samples[name].append((day_num, seconds))
        if not in_window:
            continue
        total += 1
        states = {s["status"] for s in steps}
        finished = run.get("finished") in (True, 1)
        running = run.get("running") in (True, 1)
        ok = finished and not running and "success" in states and states <= {"success", "skipped"}
        green += ok
        incomplete = not running and (not finished or not steps or bool(states & {"running", "waiting"}))
        unfinished += incomplete
        latest = dict(date=day, start=start, kind=_text(run.get("kind")) or "full",
                      finished=finished, running=running, green=ok, steps=steps)
        if latest["kind"] == "full" and start.startswith("05:01:"):
            morning = latest

    stats, warnings = [], []
    for name, c in sorted(counts.items()):
        failed = c["failed"] + c["partial"]
        abnormal = sum(c[s] for s in ISSUES)
        denom = c["success"] + abnormal
        durations = [v for d, v in samples[name] if d >= begin.toordinal()]
        stats.append(dict(name=name, counts=dict(c), failed=failed, abnormal=abnormal,
                          success_rate=c["success"] / denom if denom else None,
                          p50=median(durations) if durations else None,
                          p90=_p90(durations) if durations else None))
        day_num, seconds = latest_steps[name]
        if seconds is not None:
            prior = [v for d, v in samples[name][:-1] if d >= day_num - 6]
            if len(prior) >= 3:
                baseline = median(prior)
                if seconds >= max(baseline * 1.5, baseline + 60):
                    warnings.append(dict(name=name, duration=seconds, baseline=baseline, samples=len(prior)))
    clusters = sorted(faults.values(), key=lambda f: (-f["count"], f["name"], f["reason"]))
    return dict(start=first, end=last, runs=total, green=green, green_rate=green / total if total else None,
                unfinished=unfinished, latest=(morning or latest) if date else latest, steps=stats,
                warnings=warnings, faults=clusters, has_issue=bool(unfinished or clusters or warnings))


def stability_text(report):
    if not report["runs"]:
        return ""
    abnormal = [s["name"] for s in report["steps"] if s["abnormal"]]
    parts = [f"近 7 天 · {report['runs']} 轮 · 全绿率 {report['green_rate']:.0%}"]
    if abnormal:
        parts.append("异常步骤：" + "、".join(abnormal))
    if report["unfinished"]:
        parts.append(f"未完成 {report['unfinished']} 轮")
    if report["warnings"]:
        parts.append("耗时预警：" + "、".join(w["name"] for w in report["warnings"]))
    return "　".join(parts)
