"""ok-ww / ok-nte 无人值守自动更新（由 01_cleanup.py 在千机链开跑前调用）。

为什么自己做：链里用 daily_bootstrap.py 直接启动 ok 的 main.py，绕过了 pyappify
启动器，所以 ok 永远不会自更新；游戏大版本更新后识别坐标会过时（2026-11-07 异环
1.5 版本即因此失败）。

流程（任何一步失败都保持旧版本不动）：
1. git fetch 本机 repo（官方更新镜像），取最新的正式版 tag（vX.Y.Z，不含 beta）。
2. git archive 导出新版本代码到临时目录。
3. requirements.txt 变了：复制一份 python 目录为 python.new，按 pyappify 的方式
   pip install --no-deps -r requirements.txt。
4. 冒烟测试：用新解释器 + 新代码导入 config、ok.OK 和 config 里登记的全部任务模块。
5. 应用：新代码覆盖到 working（保留用户的 configs/logs 等），删除新版已移除的文件；
   需要时把 python 换成 python.new（旧的留作 python.prev）；更新 app.json。

自动回滚：daily_retry.py 每次运行后写 automation/last_result.json。更新后在状态里记
pending_first_run，新版本跑通一次就解除；还没跑通过就失败的，下次开跑前回滚到上一版本，
并把该版本记入黑名单，直到出现更新的版本。解除之后的普通失败不再回滚。

总预算：两个应用共用一个单调时钟截止时间（默认 30 分钟，见 DEFAULT_BUDGET_SECONDS），
git / pip / 导出等子步骤只能领取剩余时间，并给"正式切换"预留 SWITCH_RESERVE_SECONDS。
切换前预算不够就放弃本次更新、旧版本原样继续跑，免得拖慢整条 05:01 脚本链；
一旦开始切换（换 python、覆盖代码、改版本号）就不再按预算中断，避免留下半新半旧的状态。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

PIP_INDEXES = [
    "https://mirrors.aliyun.com/pypi/simple/",
    "https://pypi.tuna.tsinghua.edu.cn/simple/",
    "https://pypi.org/simple/",
]
CREATE_NO_WINDOW = 0x08000000
TAG_RE = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
DEFAULT_BUDGET_SECONDS = 1800      # 整个 ok 自动更新（两个应用合计）最多用多久
SWITCH_RESERVE_SECONDS = 120       # 给正式切换（换 python、覆盖代码）和失败恢复预留的时间
TimeoutExpired = subprocess.TimeoutExpired  # 先取出来：测试会把模块里的 subprocess 换成假的


class UpdateBudgetExceeded(RuntimeError):
    """总预算用完：放弃本次更新，保留当前版本。"""


def _git_exe() -> str:
    found = shutil.which("git")
    if found:
        return found
    for cand in (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files (x86)\Git\cmd\git.exe"):
        if os.path.exists(cand):
            return cand
    raise FileNotFoundError("git not found")


def _run(cmd, timeout, cwd=None, stdout=None):
    return subprocess.run(
        cmd, cwd=cwd, timeout=timeout, stdout=stdout if stdout is not None else subprocess.PIPE,
        stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW,
    )


def _ver(tag: str):
    m = TAG_RE.fullmatch(tag.strip())
    return tuple(int(x) for x in m.groups()) if m else None


def _norm_req(path: Path) -> list[str]:
    if not path.exists():
        return []
    lines = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            lines.append(line.lower())
    return sorted(lines)


# ok 应用安装位置（换电脑时由仓库 machine.json 渲染）
OK_ROOTS = {"ok-ww": r"{{OK_WW}}", "ok-nte": r"{{OK_NTE}}"}


class OkUpdater:
    def __init__(self, app: str, say, budget_seconds: float = DEFAULT_BUDGET_SECONDS,
                 clock=time.monotonic, deadline: float | None = None):
        self.app = app
        self.budget_seconds = budget_seconds
        self._clock = clock
        self._deadline = deadline      # None：run() 开始时按 budget_seconds 起算
        self._committing = False       # 已进入正式切换：不再按预算中断
        self._switch_started = False   # 本次已开始切换：之后的超时不能当成"放弃更新"
        self.say = lambda msg: say(f"[{app} 自动更新] {msg}")
        self.app_root = Path(OK_ROOTS[app]) / "data" / "apps" / app
        self.repo = self.app_root / "repo"
        self.working = self.app_root / "working"
        self.python = self.app_root / "python"
        self.python_new = self.app_root / "python.new"
        self.python_prev = self.app_root / "python.prev"
        self.app_json = self.app_root / "app.json"
        self.state_path = Path(OK_ROOTS[app]) / "automation" / "auto_update_state.json"
        self.result_path = Path(OK_ROOTS[app]) / "automation" / "last_result.json"
        self.staging_root = self.app_root / "update_staging"
        self.git = _git_exe()

    # ---------- 总预算 ----------
    def _budget(self, cap: float) -> float:
        """子步骤可用的超时：不超过 cap，也不超过"剩余时间 - 切换预留"；不够就抛 UpdateBudgetExceeded。"""
        if self._committing or self._deadline is None:
            return cap
        left = self._deadline - self._clock() - SWITCH_RESERVE_SECONDS
        if left <= 0:
            raise UpdateBudgetExceeded(f"总预算 {self.budget_seconds:.0f} 秒已用完")
        return min(cap, left)

    def _budget_expired(self) -> bool:
        return self._deadline is not None and self._deadline - self._clock() <= SWITCH_RESERVE_SECONDS

    # ---------- 状态 ----------
    def _load(self, path: Path) -> dict:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_state(self, state: dict) -> None:
        self.state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    def _app_meta(self) -> dict:
        return json.loads(self.app_json.read_text(encoding="utf-8"))

    def _set_version(self, version: str) -> None:
        meta = self._app_meta()
        meta["current_version"] = version
        meta["app_starting_version"] = version
        self.app_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    def _git(self, *args, timeout=120):
        return _run([self.git, "-C", str(self.repo), *args], timeout=self._budget(timeout))

    def _tracked(self, tag: str) -> set[str]:
        r = self._git("-c", "core.quotepath=false", "ls-tree", "-r", "--name-only", tag)
        if r.returncode != 0:
            raise RuntimeError(f"ls-tree {tag} 失败")
        return {line for line in r.stdout.decode("utf-8", "replace").splitlines() if line}

    # ---------- 代码导出与覆盖 ----------
    def _export(self, tag: str) -> Path:
        dest = self.staging_root / tag
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        tar_path = self.staging_root / f"{tag}.tar"
        with tar_path.open("wb") as f:
            r = _run([self.git, "-C", str(self.repo), "archive", "--format=tar", tag],
                     timeout=self._budget(300), stdout=f)
        if r.returncode != 0:
            raise RuntimeError(f"git archive {tag} 失败")
        with tarfile.open(tar_path) as tf:
            try:
                tf.extractall(dest, filter="data")
            except TypeError:
                tf.extractall(dest)
        tar_path.unlink()
        return dest

    def _overlay(self, src: Path, old_tag: str, new_tag: str) -> None:
        removed = self._tracked(old_tag) - self._tracked(new_tag)
        shutil.copytree(src, self.working, dirs_exist_ok=True)
        for rel in removed:
            p = self.working / rel
            if p.is_file():
                p.unlink()

    # ---------- python 依赖 ----------
    def _build_python(self, requirements: Path) -> bool:
        shutil.rmtree(self.python_new, ignore_errors=True)
        self.say("依赖有变化，复制 python 目录准备安装")
        shutil.copytree(self.python, self.python_new)
        exe = self.python_new / "python.exe"
        for index in PIP_INDEXES:
            r = _run([str(exe), "-I", "-m", "pip", "install", "--no-deps", "--disable-pip-version-check",
                      "--no-warn-script-location", "-r", str(requirements), "-i", index],
                     timeout=self._budget(1800))
            if r.returncode == 0:
                self.say(f"依赖安装完成（源 {index}）")
                return True
            tail = r.stdout.decode("utf-8", "replace").strip().splitlines()[-3:]
            self.say(f"依赖安装失败（源 {index}）：{' | '.join(tail)}")
        shutil.rmtree(self.python_new, ignore_errors=True)
        return False

    def _smoke_test(self, python_dir: Path, code_dir: Path) -> bool:
        cfg_module = "config" if (code_dir / "config.py").exists() else "src.config"
        script = (
            "import importlib, os, sys\n"
            f"os.chdir({str(code_dir)!r}); sys.path.insert(0, {str(code_dir)!r})\n"
            f"cfg = importlib.import_module({cfg_module!r}).config\n"
            "from ok import OK\n"
            "mods = set()\n"
            "def walk(v):\n"
            "    if isinstance(v, dict):\n"
            "        [walk(x) for x in v.values()]\n"
            "    elif isinstance(v, (list, tuple)):\n"
            "        if len(v) == 2 and all(isinstance(x, str) for x in v) and v[0].startswith('src.'):\n"
            "            mods.add(v[0])\n"
            "        else:\n"
            "            [walk(x) for x in v]\n"
            "walk(cfg)\n"
            "for m in sorted(mods):\n"
            "    importlib.import_module(m)\n"
            "print('SMOKE_OK', len(mods))\n"
        )
        r = _run([str(python_dir / "python.exe"), "-I", "-c", script], timeout=self._budget(300), cwd=str(code_dir))
        out = r.stdout.decode("utf-8", "replace")
        if r.returncode == 0 and "SMOKE_OK" in out:
            self.say("冒烟测试通过：" + out.strip().splitlines()[-1])
            return True
        self.say("冒烟测试失败：" + " | ".join(out.strip().splitlines()[-4:]))
        return False

    def _swap_python(self) -> None:
        shutil.rmtree(self.python_prev, ignore_errors=True)
        os.rename(self.python, self.python_prev)
        try:
            os.rename(self.python_new, self.python)
        except OSError:
            os.rename(self.python_prev, self.python)
            raise

    def _restore_python(self) -> None:
        """把 python.prev 换回来（_swap_python 的反操作）。"""
        shutil.rmtree(self.python_new, ignore_errors=True)
        os.rename(self.python, self.python_new)
        try:
            os.rename(self.python_prev, self.python)
        except OSError:
            os.rename(self.python_new, self.python)
            raise
        shutil.rmtree(self.python_new, ignore_errors=True)

    # ---------- 回滚 ----------
    def _maybe_rollback(self, state: dict, current: str) -> str:
        last = self._load(self.result_path)
        prev = state.get("previous_version")
        if not (state.get("pending_first_run") is True and state.get("current_version") == current
                and prev and last.get("version") == current and last.get("time", "") > state.get("updated_at", "")):
            return current
        if last.get("ok") is True:
            state["pending_first_run"] = False
            self._save_state(state)
        if last.get("ok") is not False:
            return current
        self.say(f"{current} 更新后首次运行失败，回滚到 {prev}")
        src = self._export(prev)
        self._overlay(src, current, prev)
        shutil.rmtree(src, ignore_errors=True)
        if state.get("python_swapped") and self.python_prev.exists():
            self._restore_python()
        self._set_version(prev)
        self._git("-c", "advice.detachedHead=false", "checkout", "-q", "-f", prev)
        state.setdefault("bad_versions", []).append(current)
        state.update(current_version=prev, previous_version=None, pending_first_run=False,
                     rolled_back_at=datetime.datetime.now().isoformat())
        self._save_state(state)
        return prev

    # ---------- 主流程 ----------
    def run(self) -> None:
        if not self.repo.exists() or not self.app_json.exists():
            self.say("找不到 repo 或 app.json，跳过")
            return
        if self._deadline is None:
            self._deadline = self._clock() + self.budget_seconds
        state = self._load(self.state_path)
        current = self._app_meta().get("current_version", "")
        # 回滚是恢复到安全版本，不受总预算限制（各子步骤仍有自己的超时上限）
        self._committing = True
        try:
            current = self._maybe_rollback(state, current)
        finally:
            self._committing = False
        try:
            self._check_and_update(state, current)
        except (UpdateBudgetExceeded, TimeoutExpired) as e:
            if isinstance(e, TimeoutExpired) and (self._switch_started or not self._budget_expired()):
                raise  # 子步骤自己的上限超时，或切换已开始：不是"放弃更新"，照旧当作出错
            shutil.rmtree(self.python_new, ignore_errors=True)
            self.say(f"更新总预算已用完（{e}），放弃本次更新，继续使用当前版本 {current}")

    def _check_and_update(self, state: dict, current: str) -> None:
        r = self._git("fetch", "origin", "--tags", "--force", timeout=300)
        if r.returncode != 0:
            self.say("拉取更新失败，继续使用当前版本：" + r.stdout.decode("utf-8", "replace").strip()[-200:])
            return
        tags = [t for t in self._git("tag").stdout.decode().split() if _ver(t)]
        bad = set(state.get("bad_versions", []))
        candidates = [t for t in tags if t not in bad and _ver(t) > (_ver(current) or (0, 0, 0))]
        if not candidates:
            self.say(f"已是最新 {current}")
            return
        latest = max(candidates, key=_ver)
        self.say(f"发现新版本 {current} -> {latest}")

        started = time.time()
        staged = self._export(latest)
        try:
            need_python = _norm_req(staged / "requirements.txt") != _norm_req(self.working / "requirements.txt")
            if need_python and not self._build_python(staged / "requirements.txt"):
                self.say("新版本依赖安装失败，继续使用当前版本")
                return
            if not self._smoke_test(self.python_new if need_python else self.python, staged):
                shutil.rmtree(self.python_new, ignore_errors=True)
                self.say(f"{latest} 冒烟测试失败，继续使用当前版本，并跳过此版本")
                state.setdefault("bad_versions", []).append(latest)
                self._save_state(state)
                return
            # 切换前最后一次检查预算：剩余时间不够安全切换和恢复，就放弃，旧版本原样不动
            self._budget(SWITCH_RESERVE_SECONDS)  # 只为检查，不够会抛 UpdateBudgetExceeded
            self._committing = self._switch_started = True
            # 先换 python 再覆盖代码：python 目录可能被占用换不了，这时代码还没动，旧版本照常能跑
            if need_python:
                self._swap_python()
            try:
                self._overlay(staged, current, latest)
            except Exception:
                if need_python:
                    self._restore_python()
                raise
            self._set_version(latest)
            self._git("-c", "advice.detachedHead=false", "checkout", "-q", "-f", latest)
            state.update(previous_version=current, current_version=latest, python_swapped=need_python,
                         pending_first_run=True, updated_at=datetime.datetime.now().isoformat())
            self._save_state(state)
            self.say(f"已更新到 {latest}，用时 {time.time() - started:.0f} 秒")
        finally:
            self._committing = False
            shutil.rmtree(staged, ignore_errors=True)


def update_all(say, budget_seconds: float = DEFAULT_BUDGET_SECONDS, clock=time.monotonic) -> None:
    deadline = clock() + budget_seconds  # 两个应用共用一个截止时间
    for app in ("ok-ww", "ok-nte"):
        try:
            OkUpdater(app, say, budget_seconds=budget_seconds, clock=clock, deadline=deadline).run()
        except Exception as e:  # 更新失败绝不能影响当天日常
            say(f"[{app} 自动更新] 出错，继续使用当前版本：{type(e).__name__}: {e}")
