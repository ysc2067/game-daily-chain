"""单独运行的跨进程互斥：防止"单独运行"准备/运行期间又启动全链或第二次单独运行。

首选 Windows 命名互斥量（持有进程崩溃/被杀后系统自动释放，不会留下死锁）；
建不了互斥量（非 Windows、权限异常等）时退回文件锁：独占创建锁文件并写入 PID，
持有进程已不在或锁文件过旧时视为残留并清掉。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from . import paths

MUTEX_NAME = "Global\\QJL_ScriptChain_RunStep"
LOCK_FILE = paths.DATA_DIR / "run_step.lock"
LOCK_FILE_MAX_AGE = 12 * 3600  # 文件锁超过这么久一律当残留

_ERROR_FILE_NOT_FOUND = 2
_ERROR_ACCESS_DENIED = 5
_ERROR_ALREADY_EXISTS = 183
_SYNCHRONIZE = 0x00100000


def _kernel32():
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k.OpenMutexW.restype = wintypes.HANDLE
    k.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return k


def _last_error() -> int:
    import ctypes
    return ctypes.get_last_error()


class WinMutexBackend:
    """Windows 命名互斥量。acquire 返回 True/False；无法使用时抛 OSError 让上层退回文件锁。"""

    def __init__(self, name: str = MUTEX_NAME):
        self.name = name
        self.handle = None

    def acquire(self) -> bool:
        k = _kernel32()
        if k is None:
            raise OSError("非 Windows，没有命名互斥量")
        h = k.CreateMutexW(None, True, self.name)
        err = _last_error()
        if not h:
            if err == _ERROR_ACCESS_DENIED:  # 别的权限级别的进程建了同名互斥量：被占用
                return False
            raise OSError(f"CreateMutexW 失败（{err}）")
        if err == _ERROR_ALREADY_EXISTS:
            k.CloseHandle(h)
            return False
        self.handle = h
        return True

    def release(self) -> None:
        if self.handle:
            k = _kernel32()
            try:
                k.ReleaseMutex(self.handle)
            finally:
                k.CloseHandle(self.handle)
                self.handle = None

    def busy(self) -> bool:
        k = _kernel32()
        if k is None:
            raise OSError("非 Windows，没有命名互斥量")
        h = k.OpenMutexW(_SYNCHRONIZE, False, self.name)
        if h:
            k.CloseHandle(h)
            return True
        err = _last_error()
        if err == _ERROR_ACCESS_DENIED:  # 存在但无权打开（管理员进程建的）：被占用
            return True
        if err == _ERROR_FILE_NOT_FOUND:
            return False
        raise OSError(f"OpenMutexW 失败（{err}）")


def _pid_alive(pid: int) -> bool:
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:  # noqa: BLE001
        return True  # 判断不了就保守当作还活着


class FileLockBackend:
    """文件锁兜底：O_EXCL 独占创建，内容为持有者 PID。"""

    def __init__(self, path: Path = LOCK_FILE, pid_alive=_pid_alive, max_age: float = LOCK_FILE_MAX_AGE):
        self.path = Path(path)
        self.pid_alive = pid_alive
        self.max_age = max_age
        self.held = False

    def _stale(self) -> bool:
        try:
            age = time.time() - self.path.stat().st_mtime
            pid = int(self.path.read_text(encoding="utf-8").strip() or 0)
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            return True  # 内容坏了：当残留
        return age > self.max_age or pid <= 0 or not self.pid_alive(pid)

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if self._stale():
                    self.path.unlink(missing_ok=True)
                    continue
                return False
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
            self.held = True
            return True
        return False

    def release(self) -> None:
        if self.held:
            self.path.unlink(missing_ok=True)
            self.held = False

    def busy(self) -> bool:
        return self.path.exists() and not self._stale()


class RunLock:
    """优先命名互斥量、不可用时退回文件锁的组合锁。"""

    def __init__(self, mutex=None, file_lock=None):
        self.mutex = mutex if mutex is not None else WinMutexBackend()
        self.file_lock = file_lock if file_lock is not None else FileLockBackend()
        self.active = None

    def acquire(self) -> bool:
        try:
            ok = self.mutex.acquire()
            backend = self.mutex
        except OSError:
            ok = self.file_lock.acquire()
            backend = self.file_lock
        if ok:
            self.active = backend
        return ok

    def release(self) -> None:
        if self.active is not None:
            try:
                self.active.release()
            finally:
                self.active = None

    def busy(self) -> bool:
        try:
            if self.mutex.busy():
                return True
        except OSError:
            pass
        return self.file_lock.busy()


def busy() -> bool:
    """单独运行是否正在准备/运行（任一种锁被持有）。"""
    try:
        return RunLock().busy()
    except Exception:  # noqa: BLE001 —— 探测失败不挡用户操作
        return False
