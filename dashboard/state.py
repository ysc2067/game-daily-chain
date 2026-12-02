"""把运行历史和配置汇总成页面需要的数据。"""
from __future__ import annotations

import datetime as dt
import os
import statistics
from pathlib import PureWindowsPath

from . import chain_config, control, details, diagnostics, history, log_parser

HISTORY_DAYS = 14


def _match_key(rec: dict, steps: list[dict]) -> str | None:
    """把日志里的一个步骤对应到当前配置里的某一项。"""
    if rec.get("script_path"):
        key = chain_config.step_key(rec["script_path"])
        if any(s["key"] == key for s in steps):
            return key
        # 旧记录的路径可能不同（例如鸣潮原来直接用 pythonw.exe），按所在目录对应
        parent = os.path.normcase(str(PureWindowsPath(rec["script_path"]).parent))
        candidates = [s["key"] for s in steps
                      if os.path.normcase(str(PureWindowsPath(s["script_path"]).parent)) == parent]
        return candidates[0] if len(candidates) == 1 else None
    for s in steps:
        if rec["name"] in (s["display_name"], s["script_name"], s["label"]):
            return s["key"]
    return None


def _step_view(rec: dict, run: dict, idx: int) -> dict:
    end = rec["end"] or (dt.datetime.now().strftime("%H:%M:%S") if rec["status"] == "running" else "")
    return {
        "status": rec["status"],
        "status_text": log_parser.STATUS_TEXT[rec["status"]],
        "reason": rec["reason"],
        "start": rec["start"],
        "end": rec["end"],
        "duration": log_parser.duration_seconds(rec["start"], end),
        "attempts": rec["attempts"],
        "run_id": run["id"],
        "run_kind": run["kind"],
        "step_index": idx,
        "date": run["date"],
    }


def _records_by_day(runs: list[dict], steps: list[dict]) -> dict:
    """{date: {key: 当天最后一次该步骤的记录}}（跳过的不覆盖真正跑过的）"""
    days: dict = {}
    for run in runs:
        for idx, rec in enumerate(run["steps"]):
            key = _match_key(rec, steps)
            if key is None:
                continue
            day = days.setdefault(run["date"], {})
            # 跳过的、被中途停止的记录，不覆盖当天已经有明确结果的同一项
            if rec["status"] in ("skipped", "interrupted") and key in day \
                    and day[key]["status"] not in ("skipped", "interrupted"):
                continue
            day[key] = _step_view(rec, run, idx)
    return days


def _typical_durations(by_day: dict) -> dict:
    samples: dict = {}
    for day in sorted(by_day)[-10:]:
        for key, v in by_day[day].items():
            if v["status"] in ("success", "partial") and v["duration"] > 0:
                samples.setdefault(key, []).append(v["duration"])
    return {k: int(statistics.median(v)) for k, v in samples.items()}


def build_state() -> dict:
    alive = control.runner_alive()
    steps = chain_config.list_steps()
    runs = history.all_runs(alive)
    by_day = _records_by_day(runs, steps)
    typical = _typical_durations(by_day)

    today = dt.date.today().isoformat()
    focus_day = today if today in by_day else (max(by_day) if by_day else today)
    focus = by_day.get(focus_day, {})
    current_run = runs[-1] if runs and runs[-1]["running"] else None

    cards = []
    for s in steps:
        rec = focus.get(s["key"])
        if rec is None:
            rec = {"status": "waiting" if s["enabled"] else "skipped",
                   "status_text": "等待" if s["enabled"] else "已关闭", "reason": "", "duration": 0}
        if (current_run and current_run["kind"] == "full" and rec.get("run_id") != current_run["id"]
                and s["enabled"] and rec["status"] != "running"):
            # 正在跑的这一轮还没轮到它
            matched = any(_match_key(r, steps) == s["key"] for r in current_run["steps"])
            if not matched and focus_day == current_run["date"]:
                rec = dict(rec, status="waiting", status_text="等待", previous=rec.get("status_text"))
        cards.append({**s, **{"result": rec, "typical": typical.get(s["key"], 0)}})

    dates = [(dt.date.today() - dt.timedelta(days=i)).isoformat() for i in range(HISTORY_DAYS - 1, -1, -1)]
    matrix = [
        {"key": s["key"], "label": s["label"], "game_process": s["game_process"],
         "cells": [{"date": d, **({k: by_day[d][s["key"]][k] for k in ("status", "status_text", "reason", "duration")}
                                   if d in by_day and s["key"] in by_day[d] else {"status": "none"})}
                   for d in dates]}
        for s in steps if s["kind"] == "game"
    ]

    focus_runs = [r for r in runs if r["date"] == focus_day]
    recent = []
    for r in reversed(runs):
        done = [rec for rec in r["steps"] if rec["kind"] == "external"]
        if not done:
            continue
        marks = []
        for rec in done:
            key = _match_key(rec, steps)
            cfg = next((s for s in steps if s["key"] == key), None)
            marks.append({"label": cfg["label"] if cfg else rec["name"], "status": rec["status"],
                          "status_text": log_parser.STATUS_TEXT[rec["status"]]})
        recent.append({"id": r["id"], "date": r["date"], "start": r["start"], "end": r["end"], "kind": r["kind"],
                       "running": r["running"], "finished": r["finished"], "steps": marks})
        if len(recent) >= 10:
            break
    return {
        "now": dt.datetime.now().isoformat(timespec="seconds"),
        "today": today,
        "focus_day": focus_day,
        "runner_alive": alive,
        "is_admin": control.is_admin(),
        "next_run": control.next_run(),
        "current_run": {"id": current_run["id"], "start": current_run["start"], "kind": current_run["kind"]}
        if current_run else None,
        "focus_runs": [{"id": r["id"], "start": r["start"], "end": r["end"], "kind": r["kind"],
                        "finished": r["finished"], "running": r["running"],
                        "ran_game": any(s["kind"] == "external" for s in r["steps"])} for r in focus_runs],
        "cards": cards,
        "maintenance": details.maintenance_entries(focus_day),
        "history": {"dates": dates, "rows": matrix,
                    "stability": diagnostics.stability_text(diagnostics.analyze(runs))},
        "recent_runs": recent,
    }


def day_detail(date: str) -> dict:
    alive = control.runner_alive()
    steps = chain_config.list_steps()
    runs = [r for r in history.all_runs(alive) if r["date"] == date]
    out = []
    for r in runs:
        items = []
        for idx, rec in enumerate(r["steps"]):
            key = _match_key(rec, steps)
            cfg = next((s for s in steps if s["key"] == key), None)
            items.append({**_step_view(rec, r, idx), "label": cfg["label"] if cfg else rec["name"],
                          "game_process": cfg["game_process"] if cfg else ""})
        target = next((s["label"] for s in steps if r["debug_target"]
                       and r["debug_target"] in (s["display_name"], s["script_name"])), r["debug_target"])
        out.append({"id": r["id"], "start": r["start"], "end": r["end"], "kind": r["kind"],
                    "debug_target": target, "finished": r["finished"], "running": r["running"],
                    "steps": items})
    return {"date": date, "runs": out, "maintenance": details.maintenance_entries(date)}


def step_detail(run_id: str, idx: int) -> dict:
    alive = control.runner_alive()
    run = history.find_run(run_id, alive)
    if run is None or not 0 <= idx < len(run["steps"]):
        raise KeyError("找不到这条运行记录")
    rec = run["steps"][idx]
    steps = chain_config.list_steps()
    key = _match_key(rec, steps)
    cfg = next((s for s in steps if s["key"] == key), None)
    game_proc = cfg["game_process"] if cfg else ""
    end = rec["end"] or dt.datetime.now().strftime("%H:%M:%S")
    return {
        "label": cfg["label"] if cfg else rec["name"],
        "game_process": game_proc,
        "config_index": cfg["index"] if cfg else None,
        "tool": cfg["tool"] if cfg else "",
        **_step_view(rec, run, idx),
        "events": rec["events"],
        "failures": rec["failures"],
        "stats": rec["stats"],
        "logs": details.tool_logs(game_proc, run["date"], rec["start"], end, run["start"]),
        "screenshots": details.screenshots(game_proc, run["date"], rec["start"], end, run["start"]),
    }
