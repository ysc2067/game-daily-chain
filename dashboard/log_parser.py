"""把千机链调度器日志解析成 运行 → 步骤 → 事件 的结构。纯函数，不读写文件。

调度器日志行格式：[HH:MM:SS.mmm] [文件.py 行号] [级别]: 内容
调度器自己的消息来自 script_runner.py 128；被调度程序的输出是 "[脚本] ..."。
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import asdict, dataclass, field

LINE_RE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\.(\d{1,3})\] \[[^\]]+\] \[(\w+)\]: ?(.*)$")
WRAPPER_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[[^\]]+\] (.*)$")
STATS_RE = re.compile(r"任务统计：成功 (\d+) 项 \| 失败 (\d+) 项")
MAB_FAIL_RE = re.compile(r"WHEN_TASK_FAILED.*?任务“(.+?)”执行失败")

# 调度器消息里的步骤开始、状态与结束
START_PY = re.compile(r"^执行 Python 脚本 (.+?)\.\.\.$")
START_EXT = re.compile(r"^脚本进程启动(成功|失败) (.+)$")
# 自有包装器：只认它们自己打的"结束：成功/失败"，进程消失不算成功
WRAPPER_EXES = {"ok-ww-daily.exe", "ok-nte-daily.exe", "bgi-daily.exe"}
SKIP_DISABLED = re.compile(r"^脚本已禁用 跳过 (.+)$")
INVALID = re.compile(r"^(?:Python )?脚本配置不合法 跳过运行 (.*)$")
DEBUG_RUN = re.compile(r"^调试运行脚本链 (\S+): (.+)$")

STATUS_ORDER = ["running", "waiting", "skipped", "success", "partial", "failed", "timeout", "interrupted"]
STATUS_TEXT = {
    "success": "成功", "partial": "部分失败", "failed": "失败", "timeout": "超时",
    "skipped": "已跳过", "running": "运行中", "waiting": "等待", "interrupted": "中断",
}


@dataclass
class Event:
    time: str
    text: str
    level: str = "info"  # info / good / bad


@dataclass
class Step:
    name: str                      # 调度器里显示的名字（显示名或 exe 文件名）
    kind: str                      # python / external / skipped
    start: str
    script_path: str = ""
    end: str = ""
    status: str = "running"
    reason: str = ""
    stats: str = ""
    attempts: int = 0
    failures: list = field(default_factory=list)
    events: list = field(default_factory=list)
    python_done: bool = False
    closed: bool = False           # 收到"被关闭"
    timeout: bool = False
    hard_fail: str = ""
    wrapper_result: str = ""       # 成功 / 失败
    zzz_failed: bool = False
    maint: bool = False            # mab 输出里出现"停服维护中"

    def add(self, time, text, level="info"):
        self.events.append(Event(time, text, level))


@dataclass
class Run:
    id: str
    date: str
    start: str
    end: str = ""
    kind: str = "full"             # full / debug
    debug_target: str = ""
    finished: bool = False
    steps: list = field(default_factory=list)


def _finalize_step(step: Step, end_time: str) -> None:
    if not step.end:
        step.end = end_time
    if step.kind == "skipped":
        step.status = "skipped"
        return
    if step.maint:  # 优先于超时/被关闭：维护时 mab 要么空等到超时，要么被守护进程提前结束
        step.status, step.reason = "failed", "游戏停服维护中（或需在启动器里更新）"
    elif step.timeout:
        step.status, step.reason = "timeout", step.reason or "超过运行时间上限"
    elif step.hard_fail:
        step.status, step.reason = "failed", step.hard_fail
    elif step.wrapper_result == "失败":
        step.status = "failed"
        step.reason = step.reason or "重试后仍未完成"
    elif step.name.lower() in WRAPPER_EXES and not step.wrapper_result:
        step.status, step.reason = "interrupted", step.reason or "缺少包装器结束记录"
    elif step.zzz_failed:
        step.status, step.reason = "failed", "一条龙执行失败"
    elif step.failures:
        step.status = "partial"
        step.reason = "失败：" + "、".join(step.failures[:3])
    elif step.stats and (m := STATS_RE.search(step.stats)) and int(m.group(2)) > 0:
        step.status = "partial"
        step.reason = step.stats.replace("任务统计：", "")
    elif step.python_done or (step.kind == "external" and step.closed) or step.wrapper_result == "成功":
        step.status = "success"
    else:
        step.status = "interrupted"
        step.reason = step.reason or "没有正常结束的记录"


def _handle_script_output(step: Step, time: str, text: str) -> None:
    m = WRAPPER_RE.match(text)
    if m:  # 鸣潮/异环 包装脚本
        msg = m.group(1)
        if msg.startswith("任务统计："):
            step.stats = msg
            return
        if re.match(r"第 \d+ 次运行开始", msg):
            step.attempts += 1
            # 只看最后一次尝试：清掉上一次的统计和失败原因
            step.stats = step.reason = step.wrapper_result = ""
            step.failures.clear()
        if msg.startswith("结束："):
            step.wrapper_result = "成功" if msg.startswith("结束：成功") else "失败"
        if msg.startswith("清理残留进程"):
            head, _, procs = msg.partition("：")
            msg = f"{head}：{len(procs.split(', ')) if procs else 0} 个进程"
        level = "bad" if "失败" in msg else ("good" if "成功" in msg else "info")
        if "失败：" in msg and not step.reason:
            step.reason = msg.split("失败：", 1)[1].split("，用时")[0]
        step.add(time, msg, level)
        return
    if "停服维护中" in text:  # mab：崩坏3停服维护/需前往客户端更新，会每秒刷几行
        if not step.maint:
            step.maint = True
            step.add(time, "游戏停服维护中（或需在启动器里更新）", "bad")
    elif "指令[ 一条龙 ] 执行失败" in text:
        step.zzz_failed = True
        step.add(time, "一条龙执行失败", "bad")
    elif "指令[ 一条龙 ] 执行成功" in text:
        step.add(time, "一条龙执行成功", "good")
    elif (m := MAB_FAIL_RE.search(text)):
        step.failures.append(m.group(1))
        step.add(time, f"任务失败：{m.group(1)}", "bad")
    elif "TASK_FLOW_START" in text:
        step.add(time, "开始执行任务列表")
    elif "发现新版本" in text and "GitHub" in text:
        step.add(time, text.split("| ")[-1].strip())


def _unique_run_id(base: str, runs: list) -> str:
    """同一秒里开了两轮（如连点两次"单独运行"）时，后面的依次加 _2、_3，免得在历史里互相覆盖。
    第一轮保持旧格式 YYYYMMDD-HHMMSS 不变；"_" 排在数字之后，按字符串排序仍是先后顺序。"""
    taken = {r.id for r in runs}
    if base not in taken:
        return base
    n = 2
    while f"{base}_{n}" in taken:
        n += 1
    return f"{base}_{n}"


def parse(text: str, date: str, runner_alive: bool = False) -> list[dict]:
    """解析一个调度器日志文件的全部内容。date 为该文件对应的日期 YYYY-MM-DD。"""
    runs: list[Run] = []
    run: Run | None = None
    step: Step | None = None
    last_time = "00:00:00"

    def close_step(t):
        nonlocal step
        if step is not None:
            _finalize_step(step, t)
            step = None

    for raw in text.splitlines():
        m = LINE_RE.match(raw)
        if not m:
            continue
        hh, mm, ss, _ms, _level, msg = m.groups()
        t = f"{hh}:{mm}:{ss}"
        prev_time, last_time = last_time, t

        if "runner log file:" in msg:
            if run is not None:
                # 上一轮没有正常结束（被关闭/断电），结束时间取它最后一条日志的时间
                if step is not None and not step.closed and not step.timeout:
                    step.reason = "运行被中途停止"
                close_step(prev_time)
                if not run.end:
                    run.end = prev_time
            run = Run(id=_unique_run_id(f"{date.replace('-', '')}-{hh}{mm}{ss}", runs), date=date, start=t)
            runs.append(run)
            continue
        if run is None:
            continue

        if msg.startswith("[脚本]"):
            if step is not None:
                _handle_script_output(step, t, msg[len("[脚本]"):].strip())
            continue

        if (dm := DEBUG_RUN.match(msg)):
            run.kind, run.debug_target = "debug", dm.group(2)
            continue
        if (sm := START_PY.match(msg)):
            close_step(t)
            step = Step(name=sm.group(1), kind="python", start=t)
            run.steps.append(step)
            step.add(t, "开始执行")
            continue
        if (sm := START_EXT.match(msg)):
            close_step(t)
            step = Step(name=sm.group(2).split("\\")[-1], kind="external", start=t, script_path=sm.group(2))
            run.steps.append(step)
            if sm.group(1) == "失败":
                step.hard_fail = "脚本进程启动失败"
                step.add(t, "脚本进程启动失败", "bad")
            else:
                step.add(t, "启动脚本")
            continue
        if (sm := SKIP_DISABLED.match(msg)):
            close_step(t)
            s = Step(name=sm.group(1), kind="skipped", start=t, end=t, reason="已在配置中关闭")
            _finalize_step(s, t)
            run.steps.append(s)
            continue
        if (sm := INVALID.match(msg)):
            close_step(t)
            s = Step(name=sm.group(1) or "(配置不合法)", kind="external", start=t, end=t,
                     hard_fail="配置不合法：" + sm.group(1))
            _finalize_step(s, t)
            run.steps.append(s)
            continue
        if msg.startswith("已完成全部脚本") or msg.startswith("已完成调试脚本"):
            close_step(t)
            run.end, run.finished = t, True
            continue
        if msg.startswith("10秒后开始下一个脚本"):
            close_step(t)
            continue
        if step is None:
            continue

        # 步骤内的调度器事件
        if msg.startswith("Python 脚本执行完成"):
            step.python_done = True
            step.add(t, "执行完成", "good")
        elif msg.startswith("Python 脚本执行失败"):
            step.hard_fail = msg.replace("Python 脚本执行失败 ", "")
            step.add(t, msg, "bad")
        elif msg.startswith("等待打开"):
            step.add(t, "等待游戏启动")
        elif msg.startswith("正在运行"):
            step.add(t, "游戏已启动", "good")
        elif msg.startswith("运行结束"):
            step.add(t, "游戏已关闭")
        elif msg.startswith(("游戏或脚本被关闭", "游戏被关闭", "脚本被关闭")):
            step.closed = True
            step.add(t, "运行结束", "good")
        elif msg.startswith("脚本运行超时"):
            step.timeout = True
            step.add(t, "超过运行时间上限，被强制结束", "bad")
        elif msg.startswith(("子进程创建失败", "启动器异常退出")):
            step.hard_fail = msg.split(" ")[0]
            step.add(t, msg, "bad")

    # 文件结束：没有结束行的运行
    if run is not None and not run.finished:
        if runner_alive and run is runs[-1]:
            if step is not None:
                step.status = "running"
        else:
            if step is not None and not step.closed and not step.timeout:
                step.reason = "运行被中途停止"
            close_step(last_time)
            run.end = run.end or last_time
            for s in run.steps:
                if s.status == "running":
                    s.status, s.reason = "interrupted", "调度器在运行中被关闭"

    out = []
    for r in runs:
        d = asdict(r)
        d["running"] = bool(runner_alive and r is runs[-1] and not r.finished)
        for s in d["steps"]:
            for k in ("python_done", "closed", "timeout", "hard_fail", "wrapper_result", "zzz_failed", "maint"):
                s.pop(k, None)
        out.append(d)
    return out


def duration_seconds(start: str, end: str) -> int:
    if not start or not end:
        return 0
    a = dt.datetime.strptime(start, "%H:%M:%S")
    b = dt.datetime.strptime(end, "%H:%M:%S")
    secs = int((b - a).total_seconds())
    return secs + 86400 if secs < 0 else secs
