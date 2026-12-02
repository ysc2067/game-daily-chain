"""千机链晨间巡检，默认合并本机历史与调度器日志，指定 --db 时仅分析快照。"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dashboard import diagnostics


def local_runs():
    from dashboard import control, history, log_parser, paths

    saved, notice = diagnostics.read_history(history.HISTORY_FILE)
    # 首次运行可以只有日志。单独坏行交给诊断引擎过滤。
    by_id = {r["id"]: r for r in saved if isinstance(r, dict) and isinstance(r.get("id"), str)}
    unkeyed = [r for r in saved if not isinstance(r, dict) or not isinstance(r.get("id"), str)]
    if not history.HISTORY_FILE.exists():
        notice = ""
    try:
        for path in paths.LOG_DIR.glob(paths.RUNNER_LOG_PREFIX + "*"):
            rotated = history.ROTATED_RE.fullmatch(path.name)
            current = path.name == paths.RUNNER_LOG_PREFIX
            if not rotated and not current:
                continue
            day = rotated[1] if rotated else dt.date.fromtimestamp(path.stat().st_mtime).isoformat()
            parsed = log_parser.parse(path.read_text(encoding="utf-8", errors="replace"), day,
                                      runner_alive=current and control.runner_alive())
            by_id.update((r["id"], r) for r in parsed)
    except (OSError, ValueError, OverflowError):
        notice = "部分调度器日志无法读取"
    return [*by_id.values(), *unkeyed], notice


def _rate(value):
    return "—" if value is None else f"{value:.1%}"


def _seconds(value):
    return "—" if value is None else f"{value:g} 秒"


def _cell(value):
    return " ".join(value.splitlines()).replace("|", r"\|")


def markdown(report):
    lines = [f"# 晨间巡检　{report['start']} 至 {report['end']}"]
    if report.get("source_notice"):
        lines.append(report["source_notice"])
    if not report["runs"]:
        return "\n\n".join([*lines, "所选日期没有运行记录。"])
    lines.extend(["", f"共 {report['runs']} 轮，全绿 {report['green']} 轮"
                  f"（{_rate(report['green_rate'])}），未完成 {report['unfinished']} 轮。",
                  "", "全绿要求轮次完成且已执行步骤全部成功。维护跳过单列，禁用步骤不影响全绿。",
                  "", "## 步骤统计", "",
                  "| 步骤 | 成功率 | 真实失败 | 维护跳过 | 超时 | 中断 | P50 | P90 |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|"])
    for step in report["steps"]:
        c = step["counts"]
        lines.append(f"| {_cell(step['name'])} | {_rate(step['success_rate'])} | {step['failed']} | "
                     f"{c.get('maintenance', 0)} | {c.get('timeout', 0)} | {c.get('interrupted', 0)} | "
                     f"{_seconds(step['p50'])} | {_seconds(step['p90'])} |")
    lines += ["", "真实失败含部分失败。成功率分母为成功、真实失败、超时、中断及状态损坏的记录。"
              "耗时只统计成功且有有效计时的样本。"]
    latest = report["latest"]
    state = "运行中" if latest["running"] else "已结束" if latest["finished"] else "未完成"
    lines += ["", f"## 轮次明细　{latest['date']} {latest['start']}（{state}）", ""]
    for step in latest["steps"]:
        fault = f" · {step['fault']}" if step["fault"] else ""
        lines.append(f"- {_cell(step['name'])} · {diagnostics.LABELS[step['status']]} · "
                     f"{_seconds(step['duration'])}{fault}")
    if report["warnings"]:
        lines += ["", "## 耗时预警", ""]
        for w in report["warnings"]:
            lines.append(f"- {_cell(w['name'])} 本次 {_seconds(w['duration'])}，"
                         f"此前 {w['samples']} 次中位数 {_seconds(w['baseline'])}")
    if report["faults"]:
        lines += ["", "## 故障归因", ""]
        for f in report["faults"]:
            lines.append(f"- {_cell(f['name'])} · {f['reason']} × {f['count']}，"
                         f"最近 {f['last_seen']}。{f['hint']}。")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--days", type=int, default=7, help="含今天的自然日数，默认 7")
    window.add_argument("--date", type=dt.date.fromisoformat, help="指定单日 YYYY-MM-DD，优先展示 05:01 完整链")
    parser.add_argument("--db", type=Path,
                        help="历史 JSON 或 SQLite 文件")
    fmt = parser.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true")
    fmt.add_argument("--markdown", action="store_true", help="输出 Markdown（默认）")
    parser.add_argument("--fail-on-issue", action="store_true", help="历史读取失败或窗口内有异常时返回 1")
    args = parser.parse_args(argv)
    if args.days <= 0:
        parser.error("--days 必须大于零")
    runs, notice = diagnostics.read_history(args.db) if args.db else local_runs()
    report = diagnostics.analyze(runs, args.days, args.date)
    report["source_notice"] = notice
    report["has_issue"] |= bool(notice)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else markdown(report))
    return int(args.fail_on_issue and report["has_issue"])


if __name__ == "__main__":
    sys.exit(main())
