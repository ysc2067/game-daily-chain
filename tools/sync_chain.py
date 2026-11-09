"""把散在各处、实际运行的自写脚本同步到本仓库的 chain/ 目录，便于版本管理。

这些脚本必须留在原位置运行（路径写死在千机链配置和计划任务里），仓库里放的是副本：
改完原位置的脚本后运行一次本工具，再提交。

    .venv\\Scripts\\python.exe tools\\sync_chain.py           # 原位置 -> 仓库
    .venv\\Scripts\\python.exe tools\\sync_chain.py --check   # 只列出不一致的文件
    .venv\\Scripts\\python.exe tools\\sync_chain.py --restore # 仓库 -> 原位置（重装系统后恢复用）

只收自己写的文件；第三方工具本体、它们的配置/日志/截图、游戏图标一律不收。
"""
from __future__ import annotations

import filecmp
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CHAIN = REPO / "chain"
CHAINER = Path(r"D:\download\OneDragon-ScriptChainer-v1.3.0\config\script_chain")

# (原位置, 仓库内位置)
FILES = [
    (CHAINER / "01.yml", "script_chain/01.yml"),
    *[(CHAINER / "scripts" / n, f"script_chain/scripts/{n}") for n in (
        "01_cleanup.py", "02_update.py", "ok_auto_update.py", "pc_prepare.py", "bgi_retry.py")],
    # ok-ww 与 ok-nte 用的是同一份，仓库只存一份，恢复时两边都写
    (Path(r"D:\ok-ww\automation\daily_retry.py"), "ok_automation/daily_retry.py"),
    (Path(r"D:\ok-ww\automation\daily_bootstrap.py"), "ok_automation/daily_bootstrap.py"),
]
OK_MIRRORS = {"ok_automation/daily_retry.py": Path(r"D:\ok-nte\automation\daily_retry.py"),
              "ok_automation/daily_bootstrap.py": Path(r"D:\ok-nte\automation\daily_bootstrap.py")}
TASKS = ["启动", "千机链单独运行", "千机链停止"]


def export_tasks() -> None:
    out = CHAIN / "scheduled_tasks"
    out.mkdir(parents=True, exist_ok=True)
    for name in TASKS:
        r = subprocess.run(["schtasks", "/query", "/tn", name, "/xml"], capture_output=True)
        if r.returncode != 0:
            print(f"导出计划任务失败：{name}")
            continue
        # schtasks 输出 UTF-16；统一存成 UTF-8 便于 diff
        raw = r.stdout
        text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("mbcs")
        text = text.replace('encoding="UTF-16"', 'encoding="UTF-8"')
        # 账户 SID 和"计算机名\用户"只对这台机器有效，换成用户名，重装系统后也能导入
        text = re.sub(r"<UserId>S-1-5-[\d-]+</UserId>", f"<UserId>{os.environ.get('USERNAME', '')}</UserId>", text)
        text = re.sub(r"\s*<Author>[^<]*</Author>", "", text)
        (out / f"{name}.xml").write_text(text, encoding="utf-8")
        print(f"已导出计划任务：{name}")


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "--collect"
    diff = 0
    for src, rel in FILES:
        dst = CHAIN / rel
        if mode == "--restore":
            targets = [src] + ([OK_MIRRORS[rel]] if rel in OK_MIRRORS else [])
            for t in targets:
                t.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, t)
                print(f"已恢复 {t}")
            continue
        if not src.exists():
            print(f"缺少原文件：{src}")
            diff += 1
            continue
        same = dst.exists() and filecmp.cmp(src, dst, shallow=False)
        if rel in OK_MIRRORS and OK_MIRRORS[rel].exists() and not filecmp.cmp(src, OK_MIRRORS[rel], shallow=False):
            print(f"注意：ok-ww 与 ok-nte 的 {Path(rel).name} 不一致")
        if same:
            continue
        diff += 1
        if mode == "--check":
            print(f"不一致：{rel}")
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            print(f"已同步：{rel}")
    if mode == "--collect":
        export_tasks()
    if mode == "--check":
        print("全部一致" if diff == 0 else f"{diff} 个文件不一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
