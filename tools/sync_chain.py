"""把散在各处、实际运行的自写脚本同步到本仓库的 chain/ 目录（存为模板），以及反向恢复。

这些脚本必须留在原位置运行（路径写死在千机链配置和计划任务里），仓库里放的是**模板**：
本机路径换成 {{OK_WW}} 这样的占位符，取值见仓库根目录 machine.json。换电脑时只改 machine.json。

    .venv\\Scripts\\python.exe tools\\sync_chain.py            # 原位置 -> 仓库（收集 + 导出计划任务）
    .venv\\Scripts\\python.exe tools\\sync_chain.py --check    # 只列出不一致的文件，有不一致时退出码为 1
    .venv\\Scripts\\python.exe tools\\sync_chain.py --restore  # 仓库 -> 原位置（按 machine.json 填路径）
        --force  覆盖已存在且内容不同的文件（默认跳过并提示，避免误覆盖）

占位符写法：{{KEY}} 反斜杠路径；{{KEY|/}} 正斜杠路径；{{KEY|\\\\}} 双反斜杠（写在普通字符串里的路径）。
只收自己写的文件；第三方工具本体、它们的配置/日志/截图、游戏图标一律不收（工具设置见 tool_configs.py）。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

REPO = Path(__file__).resolve().parent.parent
CHAIN = REPO / "chain"
RENDERED_TASKS = REPO / "build" / "scheduled_tasks"


def _load_machine() -> dict[str, str]:
    for name in ("machine.json", "machine.example.json"):
        p = REPO / name
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    raise FileNotFoundError("缺少 machine.json（请从 machine.example.json 复制一份并按本机路径填写）")


MACHINE = _load_machine()
PATH_KEYS = [k for k, v in MACHINE.items() if not k.startswith("_") and k != "USERNAME"]


def M(key: str) -> Path:
    return Path(MACHINE[key])


# (原位置, 仓库内位置)；原位置用 machine.json 拼出
def file_map() -> list[tuple[Path, str]]:
    sc = M("CHAINER") / "config" / "script_chain"
    files = [(sc / "01.yml", "script_chain/01.yml")]
    files += [(sc / "scripts" / n, f"script_chain/scripts/{n}") for n in (
        "01_cleanup.py", "02_update.py", "ok_auto_update.py", "pc_prepare.py", "bgi_retry.py", "mab_patch.py", "99_finish.py")]
    # ok-ww 与 ok-nte 用同一份，仓库只存一份，恢复时两边都写
    files += [(M("OK_WW") / "automation" / n, f"ok_automation/{n}") for n in ("daily_retry.py", "daily_bootstrap.py")]
    return files


OK_MIRRORS = {f"ok_automation/{n}": ("OK_NTE", n) for n in ("daily_retry.py", "daily_bootstrap.py")}
TASKS = ["启动", "千机链单独运行", "千机链停止"]


# ---------------- 模板 ----------------
def _variants(key: str, xml: bool = False) -> list[tuple[str, str]]:
    v = MACHINE[key]
    pairs = [(v.replace("\\", "\\\\"), "{{%s|\\\\}}" % key),
            (v, "{{%s}}" % key),
             (v.replace("\\", "/"), "{{%s|/}}" % key)]
    if xml:  # 计划任务 XML 里的路径是转义过的（& -> &amp;），按转义后的样子认
        pairs = [(xml_escape(real), ph) for real, ph in pairs]
    return pairs


def templatize(text: str, xml: bool = False) -> str:
    pairs = [p for k in PATH_KEYS for p in _variants(k, xml)]
    pairs.sort(key=lambda p: len(p[0]), reverse=True)  # 长的先换，避免前缀被短路径截走
    for real, ph in pairs:
        text = text.replace(real, ph)
    return re.sub(r"<UserId>[^<]*</UserId>", "<UserId>{{USERNAME}}</UserId>", text)


def render(text: str, xml: bool = False) -> str:
    """填占位符。xml=True 时对填进去的值做 XML 转义（&、<、>），用于计划任务 XML。"""
    def sub(m: re.Match) -> str:
        key, style = m.group(1), m.group(2)
        if key not in MACHINE:
            raise KeyError(f"machine.json 缺少 {key}")
        v = MACHINE[key]
        v = v.replace("\\", "/") if style == "/" else v.replace("\\", "\\\\") if style == "\\\\" else v
        return xml_escape(v) if xml else v
    return re.sub(r"\{\{([A-Z0-9_]+)(?:\|(/|\\\\))?\}\}", sub, text)


LEFTOVER = re.compile(r"(?<![A-Za-z])[D-Z]:[\\/](?!\\)")  # 模板里残留的本机盘符路径（C: 系统路径不算）


# ---------------- 计划任务 ----------------
def export_tasks() -> None:
    out = CHAIN / "scheduled_tasks"
    out.mkdir(parents=True, exist_ok=True)
    for name in TASKS:
        r = subprocess.run(["schtasks", "/query", "/tn", name, "/xml"], capture_output=True)
        if r.returncode != 0:
            print(f"导出计划任务失败：{name}")
            continue
        raw = r.stdout
        if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
            text = raw.decode("utf-16")
        else:  # 控制台代码页是 65001 时 schtasks 输出 UTF-8，按 GBK 解会乱码/报错（2026-11-16）
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("mbcs")
        text = text.replace('encoding="UTF-16"', 'encoding="UTF-8"')
        text = re.sub(r"\s*<Author>[^<]*</Author>", "", text)
        (out / f"{name}.xml").write_text(templatize(text, xml=True), encoding="utf-8")
        print(f"已导出计划任务：{name}")


def render_task_xml(template: str) -> str:
    """把计划任务模板渲染成 schtasks 能导入的 XML 文本（声明改为 UTF-16）。结构不合法时抛 ValueError。"""
    text = render(template, xml=True)
    try:  # 写之前先确认是合法 XML：宁可报错，也不生成 schtasks 导入失败的坏文件
        ET.fromstring(text.encode("utf-8"))
    except ET.ParseError as e:
        raise ValueError(f"渲染后的计划任务 XML 不合法：{e}") from e
    return text.replace('encoding="UTF-8"', 'encoding="UTF-16"')


def render_tasks() -> None:
    RENDERED_TASKS.mkdir(parents=True, exist_ok=True)
    rendered = {}
    for name in TASKS:  # 先全部渲染并校验，有一个不合法就一个都不写
        src = CHAIN / "scheduled_tasks" / f"{name}.xml"
        try:
            rendered[name] = render_task_xml(src.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ValueError(f"{src.name}：{e}") from e
    for name, text in rendered.items():
        (RENDERED_TASKS / f"{name}.xml").write_bytes(b"\xff\xfe" + text.encode("utf-16-le"))  # schtasks 要 UTF-16
        print(f'已生成 {RENDERED_TASKS / (name + ".xml")}  导入：schtasks /create /tn "{name}" /xml "{RENDERED_TASKS / (name + ".xml")}"')


# ---------------- 主流程 ----------------
def main() -> int:
    args = set(sys.argv[1:])
    unknown = args - {"--restore", "--check", "--force"}
    if unknown:  # 不认识的参数不能当成"收集"：收集会用原位置的旧文件覆盖仓库里的改动
        print(f"不认识的参数：{' '.join(sorted(unknown))}（只支持 --check、--restore、--force）", file=sys.stderr)
        return 2
    mode = "--restore" if "--restore" in args else "--check" if "--check" in args else "--collect"
    force = "--force" in args
    diff = 0
    for live, rel in file_map():
        repo_file = CHAIN / rel
        if mode == "--restore":
            content = render(repo_file.read_text(encoding="utf-8"))
            targets = [live] + ([M(OK_MIRRORS[rel][0]) / "automation" / OK_MIRRORS[rel][1]] if rel in OK_MIRRORS else [])
            for t in targets:
                if t.exists() and t.read_text(encoding="utf-8") != content and not force:
                    print(f"跳过（已存在且内容不同，加 --force 覆盖）：{t}")
                    continue
                t.parent.mkdir(parents=True, exist_ok=True)
                t.write_text(content, encoding="utf-8")
                print(f"已恢复 {t}")
            continue
        if not live.exists():
            print(f"缺少原文件：{live}")
            diff += 1
            continue
        tpl = templatize(live.read_text(encoding="utf-8"))
        for m in LEFTOVER.finditer(tpl):
            line = tpl[:m.start()].count("\n") + 1
            print(f"提示：{rel} 第 {line} 行还有本机路径没换成占位符（machine.json 里加一项）")
            break
        if rel in OK_MIRRORS:
            mirror = M(OK_MIRRORS[rel][0]) / "automation" / OK_MIRRORS[rel][1]
            if not mirror.exists() or mirror.read_text(encoding="utf-8") != live.read_text(encoding="utf-8"):
                print(f"镜像缺失或不一致：{mirror}")
                diff += 1
        if repo_file.exists() and repo_file.read_text(encoding="utf-8") == tpl:
            continue
        diff += 1
        if mode == "--check":
            print(f"不一致：{rel}")
        else:
            repo_file.parent.mkdir(parents=True, exist_ok=True)
            repo_file.write_text(tpl, encoding="utf-8")
            print(f"已同步：{rel}")
    if mode == "--collect":
        export_tasks()
    if mode == "--restore":
        render_tasks()
    if mode == "--check":
        print("全部一致" if diff == 0 else f"{diff} 个文件不一致")
        return int(diff != 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
