"""开跑前的电脑准备：系统静音、隐藏 MSI Afterburner 性能监测（OSD）、分辨率检查、可选关闭 HDR。

跑完不恢复声音（用户要求：用电脑时自己开）。

只用标准库 ctypes（千机链运行器内置的 Python 没有 pycaw/comtypes）。

- 静音：IAudioEndpointVolume::SetMute 默认播放设备。只动"静音"开关，不改音量大小。
- 隐藏监测：模拟按 PageDown。用户在 Afterburner 里把 PageDown 设为"隐藏 OSD"
  （OSDOffHotkey=00080022h，PageUp 为显示），不是开关键，多按不会反而显示。

用法（也可被其它脚本 import）：
    python pc_prepare.py prepare   # 静音 + 隐藏监测
    python pc_prepare.py status
    python pc_prepare.py hdr-off | hdr-restore   # 按选项关 HDR / 恢复本程序关掉的 HDR
"""
from __future__ import annotations

import ctypes
import json
import re
import sys
import time
from ctypes import POINTER, byref, c_int, c_uint, c_void_p, wintypes
from pathlib import Path


# ---------------- 声音（Core Audio，ctypes 直接调 COM 虚表） ----------------
_ole32 = ctypes.OleDLL("ole32")


class GUID(ctypes.Structure):
    _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]

    def __init__(self, s: str):
        super().__init__()
        _ole32.CLSIDFromString(ctypes.c_wchar_p(s), byref(self))


CLSID_MMDeviceEnumerator = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_IMMDeviceEnumerator = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
IID_IAudioEndpointVolume = "{5CDF2C82-841E-4546-9722-0CF74078229A}"
CLSCTX_ALL = 23
eRender, eMultimedia = 0, 1


def _vcall(obj, index: int, restype, *args_types):
    """取 COM 对象虚表第 index 个方法。"""
    vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *args_types)
    return proto(vtbl[index])


def _release(obj) -> None:
    if obj:
        _vcall(obj, 2, ctypes.c_ulong)(obj)


class _EndpointVolume:
    def __enter__(self):
        try:
            _ole32.CoInitialize(None)
        except OSError:
            pass  # 已初始化（例如在别的 COM 线程模型里）
        self.enum = c_void_p()
        _ole32.CoCreateInstance(byref(GUID(CLSID_MMDeviceEnumerator)), None, CLSCTX_ALL,
                                byref(GUID(IID_IMMDeviceEnumerator)), byref(self.enum))
        self.dev = c_void_p()
        # IMMDeviceEnumerator::GetDefaultAudioEndpoint = 4
        hr = _vcall(self.enum, 4, ctypes.HRESULT, c_int, c_int, POINTER(c_void_p))(
            self.enum, eRender, eMultimedia, byref(self.dev))
        self.vol = c_void_p()
        # IMMDevice::Activate = 3
        _vcall(self.dev, 3, ctypes.HRESULT, POINTER(GUID), wintypes.DWORD, c_void_p, POINTER(c_void_p))(
            self.dev, byref(GUID(IID_IAudioEndpointVolume)), CLSCTX_ALL, None, byref(self.vol))
        return self

    def get_mute(self) -> bool:
        b = wintypes.BOOL()
        _vcall(self.vol, 15, ctypes.HRESULT, POINTER(wintypes.BOOL))(self.vol, byref(b))  # GetMute
        return bool(b.value)

    def set_mute(self, mute: bool) -> None:
        _vcall(self.vol, 14, ctypes.HRESULT, wintypes.BOOL, c_void_p)(self.vol, bool(mute), None)  # SetMute

    def __exit__(self, *exc):
        for o in (self.vol, self.dev, self.enum):
            _release(o)
        return False


def get_mute() -> bool:
    with _EndpointVolume() as ev:
        return ev.get_mute()


def set_mute(mute: bool) -> bool:
    """设置静音，返回设置前的状态。"""
    with _EndpointVolume() as ev:
        before = ev.get_mute()
        ev.set_mute(mute)
        return before


# ---------------- 按键 ----------------
VK_NEXT = 0x22  # PageDown
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def press_key(vk: int, extended: bool = True) -> int:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    scan = user32.MapVirtualKeyW(vk, 0)
    flags = KEYEVENTF_EXTENDEDKEY if extended else 0
    seq = (INPUT * 2)()
    for i, up in enumerate((0, KEYEVENTF_KEYUP)):
        seq[i].type = INPUT_KEYBOARD
        seq[i].u.ki = KEYBDINPUT(vk, scan, flags | up, 0, 0)
    sent = user32.SendInput(2, seq, ctypes.sizeof(INPUT))
    time.sleep(0.2)
    return sent


# ---------------- 分辨率 ----------------
# 2026-11-12：鸣潮、绝区零保存的分辨率变成了 2560x1600（说明当时桌面被切到过 2560x1600），
# 鸣潮窗口超出屏幕、画面认不出，卡满超时。开跑前确认桌面和各游戏都是 3840x2160。
TARGET_W, TARGET_H = 3840, 2160


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD), ("dmPositionX", wintypes.LONG), ("dmPositionY", wintypes.LONG),
        ("dmDisplayOrientation", wintypes.DWORD), ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short), ("dmFormName", ctypes.c_wchar * 32),
        ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD), ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD), ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD), ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD),
    ]


def _primary_display_name() -> str | None:
    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("DeviceName", ctypes.c_wchar * 32),
                    ("DeviceString", ctypes.c_wchar * 128), ("StateFlags", wintypes.DWORD),
                    ("DeviceID", ctypes.c_wchar * 128), ("DeviceKey", ctypes.c_wchar * 128)]
    i = 0
    while True:
        d = DISPLAY_DEVICEW()
        d.cb = ctypes.sizeof(d)
        if not ctypes.windll.user32.EnumDisplayDevicesW(None, i, ctypes.byref(d), 0):
            return None
        if d.StateFlags & 0x4:  # DISPLAY_DEVICE_PRIMARY_DEVICE
            return d.DeviceName
        i += 1


def _current_mode(dev: str) -> DEVMODEW | None:
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    if not ctypes.windll.user32.EnumDisplaySettingsW(dev, -1, ctypes.byref(dm)):  # ENUM_CURRENT_SETTINGS
        return None
    return dm


def ensure_screen_resolution(say=print, width: int = TARGET_W, height: int = TARGET_H) -> bool:
    """主显示器不是 width x height 就切过去（只改分辨率，保留刷新率），返回最终是否为目标分辨率。"""
    dev = _primary_display_name()
    dm = _current_mode(dev) if dev else None
    if dm is None:
        say("屏幕分辨率：读取失败，跳过检查")
        return False
    if (dm.dmPelsWidth, dm.dmPelsHeight) == (width, height):
        say(f"屏幕分辨率：{width}x{height}，正常")
        return True
    before = f"{dm.dmPelsWidth}x{dm.dmPelsHeight}"
    dm.dmPelsWidth, dm.dmPelsHeight = width, height
    dm.dmFields = 0x80000 | 0x100000  # DM_PELSWIDTH | DM_PELSHEIGHT
    CDS_UPDATEREGISTRY = 0x1
    r = ctypes.windll.user32.ChangeDisplaySettingsExW(dev, ctypes.byref(dm), None, CDS_UPDATEREGISTRY, None)
    time.sleep(3)
    after = _current_mode(dev)
    ok = after is not None and (after.dmPelsWidth, after.dmPelsHeight) == (width, height)
    say(f"屏幕分辨率：{before} -> {width}x{height}" + ("，已改回" if ok else f"，修改失败（返回码 {r}）"))
    return ok


# 各游戏保存的分辨率（下次启动按这个开窗口）。星铁不在内：三月七要求 1920x1080。
MIHOYO_GAMES = {"原神": r"Software\miHoYo\原神", "绝区零": r"Software\miHoYo\绝区零",
                "崩坏3": r"Software\miHoYo\崩坏3"}
WW_SETTINGS = r"{{GAME_WW}}\Wuthering Waves Game\Client\Saved\Config\WindowsNoEditor\GameUserSettings.ini"


def ensure_game_resolutions(say=print, width: int = TARGET_W, height: int = TARGET_H) -> None:
    import winreg
    for name, key in MIHOYO_GAMES.items():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
                changed = []
                i = 0
                while True:
                    try:
                        vname, val, vtype = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    want = width if vname.startswith("Screenmanager Resolution Width_") else \
                        height if vname.startswith("Screenmanager Resolution Height_") else None
                    if want is not None and vtype == winreg.REG_DWORD and val != want:
                        winreg.SetValueEx(k, vname, 0, winreg.REG_DWORD, want)
                        changed.append(f"{val}->{want}")
                if changed:
                    say(f"{name} 保存的分辨率不对，已改为 {width}x{height}（{'、'.join(changed)}）")
        except OSError:
            pass  # 没装这个游戏
    try:
        with open(WW_SETTINGS, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return
    new = text
    for key, val in (("ResolutionSizeX", width), ("ResolutionSizeY", height),
                     ("LastUserConfirmedResolutionSizeX", width), ("LastUserConfirmedResolutionSizeY", height)):
        new = re.sub(rf"(?m)^{key}=\d+", f"{key}={val}", new)
    if new != text:
        old = re.search(r"(?m)^ResolutionSizeX=(\d+)", text), re.search(r"(?m)^ResolutionSizeY=(\d+)", text)
        with open(WW_SETTINGS, "w", encoding="utf-8") as f:
            f.write(new)
        say(f"鸣潮 保存的分辨率不对，已改为 {width}x{height}（原 "
            f"{old[0].group(1) if old[0] else '?'}x{old[1].group(1) if old[1] else '?'}）")


def ensure_resolutions(say=print) -> None:
    """开跑前：桌面 + 各游戏都确认为 3840x2160。出错不影响跑日常。"""
    for fn in (ensure_screen_resolution, ensure_game_resolutions):
        try:
            fn(say)
        except Exception as e:  # noqa: BLE001
            say(f"分辨率检查出错（忽略，继续）：{e!r}")


# ---------------- 窗口前台 ----------------
# 2026-11-12：凌晨跑时调度器的控制台窗口压在最前面，原神/崩坏3 这类独占全屏的游戏
# 拿不到前台就不渲染（截图全黑），脚本认不出画面，一直卡到超时。白天单独跑则正常。
def minimize_console(say=print) -> bool:
    """最小化当前进程的控制台窗口（千机链在调度器进程内执行 Python 步骤，即调度器的控制台）。"""
    hwnd = ctypes.windll.kernel32.GetConsoleWindow()
    if not hwnd:
        return False
    ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
    say("已最小化调度器控制台窗口，避免挡住游戏")
    return True


def _windows_of(pids: set[int]) -> list[int]:
    user32 = ctypes.windll.user32
    found: list[int] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _l):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):  # 无 owner 的顶层窗口
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            # 最小化的窗口尺寸会变成一小条，也要算上
            if user32.IsIconic(hwnd) or (r.right - r.left) * (r.bottom - r.top) > 200 * 200:
                found.append(hwnd)
        return True

    user32.EnumWindows(proto(cb), 0)
    return found


def bring_to_front(pids: set[int]) -> bool:
    """把这些进程的主窗口切到前台。已在前台返回 True；切换后返回是否成功。"""
    user32 = ctypes.windll.user32
    wins = _windows_of(pids)
    if not wins:
        return False
    fg = user32.GetForegroundWindow()
    if fg in wins:
        return True
    hwnd = wins[0]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    # 前台锁：先模拟一次 Alt 键，再借用当前前台线程的输入队列，SetForegroundWindow 才会生效
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    cur = ctypes.windll.kernel32.GetCurrentThreadId()
    fg_thread = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = bool(fg_thread and fg_thread != cur and user32.AttachThreadInput(cur, fg_thread, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(cur, fg_thread, False)
    return user32.GetForegroundWindow() == hwnd


# ---------------- HDR ----------------
# 2026-11-15：Windows HDR 打开后截图颜色变了，原神/绝区零/鸣潮/异环/崩坏3 识图全挂（三月七不受影响）。
# 用户要求做成选项（控制台"脚本链"页的开关，存 data/settings.json 的 hdr_off_during_run）：
# 开跑时 HDR 开着就关掉并记下，整条链跑完（最后的收尾步骤）或单独运行结束、手动停止后再打开。
# 只恢复本程序关掉的那一次：开跑前 HDR 本来就是关的，跑完也不会去打开。
REPO_DATA = Path(r"{{REPO}}") / "data"
SETTINGS_FILE = REPO_DATA / "settings.json"
HDR_STATE_FILE = REPO_DATA / "hdr_state.json"
HDR_STATE_TTL = 12 * 3600  # 记录超过这么久就作废（防止很久以前没恢复成的记录把用户自己关的 HDR 打开）


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _PATH_INFO(ctypes.Structure):  # DISPLAYCONFIG_PATH_INFO（72 字节），只用到 target 的 adapterId / id
    _fields_ = [("srcAdapter", _LUID), ("srcId", c_uint), ("srcModeIdx", c_uint), ("srcFlags", c_uint),
                ("tgtAdapter", _LUID), ("tgtId", c_uint), ("tgtModeIdx", c_uint), ("outputTech", c_uint),
                ("rotation", c_uint), ("scaling", c_uint), ("refreshNum", c_uint), ("refreshDen", c_uint),
                ("scanLine", c_uint), ("targetAvailable", wintypes.BOOL), ("tgtFlags", c_uint), ("flags", c_uint)]


class _DI_HEADER(ctypes.Structure):  # DISPLAYCONFIG_DEVICE_INFO_HEADER
    _fields_ = [("type", c_uint), ("size", c_uint), ("adapterId", _LUID), ("id", c_uint)]


class _COLOR_INFO(ctypes.Structure):  # GET_ADVANCED_COLOR_INFO (9)
    _fields_ = [("header", _DI_HEADER), ("value", c_uint), ("colorEncoding", c_uint), ("bits", c_uint)]


class _COLOR_INFO2(ctypes.Structure):  # GET_ADVANCED_COLOR_INFO_2 (15，Win11 24H2+)
    _fields_ = [("header", _DI_HEADER), ("value", c_uint), ("colorEncoding", c_uint), ("bits", c_uint),
                ("activeColorMode", c_uint)]


class _SET_STATE(ctypes.Structure):  # SET_HDR_STATE (16，Win11 24H2+) / SET_ADVANCED_COLOR_STATE (10)
    _fields_ = [("header", _DI_HEADER), ("value", c_uint)]


def _display_targets() -> list[tuple[_LUID, int]]:
    user32 = ctypes.windll.user32
    QDC_ONLY_ACTIVE_PATHS = 2
    for _ in range(3):
        n_path, n_mode = c_uint(), c_uint()
        r = user32.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, byref(n_path), byref(n_mode))
        if r:
            raise OSError(f"GetDisplayConfigBufferSizes={r}")
        paths = (_PATH_INFO * n_path.value)()
        modes = ((ctypes.c_byte * 64) * n_mode.value)()  # DISPLAYCONFIG_MODE_INFO 64 字节，内容用不到
        r = user32.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, byref(n_path), paths, byref(n_mode), modes, None)
        if r == 0:
            return [(p.tgtAdapter, p.tgtId) for p in paths[:n_path.value]]
        if r != 122:  # ERROR_INSUFFICIENT_BUFFER：显示配置刚变过，重取一次
            raise OSError(f"QueryDisplayConfig={r}")
    raise OSError("QueryDisplayConfig 多次返回缓冲区不足")


def _target_hdr(adapter: _LUID, tid: int) -> tuple[bool, bool]:
    """返回 (是否支持 HDR, HDR 是否打开)。

    2026-11-16：显示器关机/断开后 Windows 仍保持 HDR 打开（value=0b10、10bit、activeColorMode=2），
    但"支持"位变成 0。以前据此判成"没有支持 HDR 的显示器"而跳过，结果整条链在 HDR 下识图全挂。
    所以：正在开着就一定算支持。"""
    get = ctypes.windll.user32.DisplayConfigGetDeviceInfo
    i2 = _COLOR_INFO2()
    i2.header = _DI_HEADER(15, ctypes.sizeof(i2), adapter, tid)
    if get(byref(i2)) == 0:
        on = i2.activeColorMode == 2 or bool(i2.value & 0x20)
        return bool(i2.value & 0x10) or on, on
    i1 = _COLOR_INFO()
    i1.header = _DI_HEADER(9, ctypes.sizeof(i1), adapter, tid)
    if get(byref(i1)) == 0:
        on = bool(i1.value & 0x2)
        return bool(i1.value & 0x1) or on, on
    return False, False


def hdr_get() -> bool | None:
    """有显示器开着 HDR 返回 True；都没开返回 False；没有支持 HDR 的显示器返回 None。"""
    states = [_target_hdr(a, t) for a, t in _display_targets()]
    if not any(sup for sup, _ in states):
        return None
    return any(on for sup, on in states if sup)


def hdr_set(on: bool, force: bool = False) -> bool:
    """所有支持 HDR 的显示器设为 on，返回设置后是否达到目标。
    force：不看"支持"位也照样设置（显示器关机时关掉的 HDR，恢复时"支持"位是 0）。"""
    put = ctypes.windll.user32.DisplayConfigSetDeviceInfo
    for adapter, tid in _display_targets():
        sup, cur = _target_hdr(adapter, tid)
        if cur == on or not (sup or force):
            continue
        for typ in (16, 10):  # 先用新接口 SET_HDR_STATE，不认再退回 SET_ADVANCED_COLOR_STATE
            s = _SET_STATE()
            s.header = _DI_HEADER(typ, ctypes.sizeof(s), adapter, tid)
            s.value = 1 if on else 0
            if put(byref(s)) == 0:
                break
    for _ in range(10):  # 切换要一两秒才生效，屏幕会黑一下
        time.sleep(1)
        if hdr_get() in (on, None):
            break
    time.sleep(2)
    return hdr_get() is True if on else hdr_get() in (False, None)


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def hdr_option_on() -> bool:
    return bool(_read_json(SETTINGS_FILE, {}).get("hdr_off_during_run", False))


def _hdr_turned_off_by_us() -> bool:
    st = _read_json(HDR_STATE_FILE, {})
    if not st.get("turned_off"):
        return False
    if time.time() - float(st.get("at", 0)) > HDR_STATE_TTL:
        HDR_STATE_FILE.unlink(missing_ok=True)
        return False
    return True


def hdr_off_for_run(say=print) -> None:
    """开跑前：选项打开且 HDR 开着 → 关掉并记下，跑完由 hdr_restore_after_run 打开。出错不影响跑日常。"""
    if not hdr_option_on():
        return
    try:
        state = hdr_get()
        if state is None:
            say("HDR：没有支持 HDR 的显示器，跳过")
        elif not state:
            pending = _hdr_turned_off_by_us()
            if pending:  # 上次关掉后没恢复成（例如中途停了），刷新时间，这次跑完照样打开
                HDR_STATE_FILE.write_text(json.dumps({"turned_off": True, "at": time.time()}), encoding="utf-8")
            say("HDR：开跑前已是关闭" + ("（上次关掉后还没打开，跑完会打开）" if pending else "，跑完不动"))
        elif hdr_set(False):
            REPO_DATA.mkdir(parents=True, exist_ok=True)
            HDR_STATE_FILE.write_text(json.dumps({"turned_off": True, "at": time.time()}), encoding="utf-8")
            say("HDR：已关闭，跑完会重新打开")
        else:
            # 2026-11-16 实测：显示器关机/断开时 DisplayConfigSetDeviceInfo 返回 50（不支持），关不掉
            say("HDR：开着但关不掉（显示器关机/断开时 Windows 不让切换），游戏识图大概率失败；"
                "请在关显示器前先关 HDR（Win+Alt+B）")
    except Exception as e:  # noqa: BLE001
        say(f"HDR：关闭出错（忽略，继续）：{e!r}")


def hdr_restore_after_run(say=print) -> None:
    """跑完：只在开跑时由本程序关掉过 HDR 时重新打开。"""
    if not _hdr_turned_off_by_us():
        return
    try:
        if hdr_set(True, force=True):
            HDR_STATE_FILE.unlink(missing_ok=True)
            say("HDR：已重新打开")
        else:
            say("HDR：重新打开失败，可按 Win+Alt+B 手动打开")
    except Exception as e:  # noqa: BLE001
        say(f"HDR：重新打开出错：{e!r}，可按 Win+Alt+B 手动打开")


# ---------------- 对外动作 ----------------
def prepare(say=print) -> None:
    try:
        set_mute(True)
        say("系统已静音")
    except Exception as e:  # 静音失败不影响跑日常
        say(f"静音失败（忽略，继续）：{e!r}")
    try:
        n = press_key(VK_NEXT)
        say("已按 PageDown 隐藏 Afterburner 性能监测" if n == 2 else f"按 PageDown 失败（SendInput={n}）")
    except Exception as e:
        say(f"按 PageDown 失败（忽略，继续）：{e!r}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "prepare":
        prepare()
    elif cmd == "mute":
        print("before:", set_mute(True))
    elif cmd == "unmute":
        print("before:", set_mute(False))
    elif cmd == "hdr-off":
        hdr_off_for_run()
    elif cmd == "hdr-restore":
        hdr_restore_after_run()
    else:
        print("muted:", get_mute(), "hdr:", hdr_get(), "hdr option:", hdr_option_on(),
              "turned off by us:", _hdr_turned_off_by_us())
