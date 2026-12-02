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
    python pc_prepare.py bt-status | bt-off | bt-restore   # 跑时关蓝牙（断开手柄）/ 恢复本程序关掉的蓝牙
    python pc_prepare.py vdisplay-test [秒] | vdisplay-off | vdisplay-status   # HDR 关不掉时的虚拟显示器兜底
"""
from __future__ import annotations

import ctypes
import json
import os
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
VK_PRIOR = 0x21  # PageUp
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
        if n_path.value == 0:
            return []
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


class _TARGET_NAME(ctypes.Structure):  # DISPLAYCONFIG_TARGET_DEVICE_NAME (2)：取显示器稳定的设备路径
    _fields_ = [("header", _DI_HEADER), ("flags", c_uint), ("outputTech", c_uint),
                ("edidManufactureId", wintypes.WORD), ("edidProductCodeId", wintypes.WORD),
                ("connectorInstance", c_uint), ("friendlyName", ctypes.c_wchar * 64),
                ("devicePath", ctypes.c_wchar * 128)]


def _luid_key(adapter: _LUID, tid: int) -> str:
    return f"luid:{adapter.HighPart & 0xFFFFFFFF:08x}{adapter.LowPart & 0xFFFFFFFF:08x}:{tid}"


def _target_name(adapter: _LUID, tid: int) -> tuple[str, str]:
    """(显示器设备路径, 友好名称)；取不到返回空串。设备路径跨重启稳定，适配器 LUID 重启后会变。"""
    n = _TARGET_NAME()
    n.header = _DI_HEADER(2, ctypes.sizeof(n), adapter, tid)
    if ctypes.windll.user32.DisplayConfigGetDeviceInfo(byref(n)) == 0:
        return n.devicePath, n.friendlyName
    return "", ""


def _hdr_targets() -> list[dict]:
    """每个活动显示目标一项：key（稳定标识）、luid（适配器+目标 ID，兜底匹配）、name、sup、on。"""
    out = []
    for adapter, tid in _display_targets():
        sup, on = _target_hdr(adapter, tid)
        try:
            path, name = _target_name(adapter, tid)
        except Exception:  # noqa: BLE001
            path, name = "", ""
        luid = _luid_key(adapter, tid)
        out.append({"key": path.lower() if path else luid, "luid": luid, "name": name or luid,
                    "sup": sup, "on": on, "_adapter": adapter, "_id": tid})
    return out


def _hdr_set_target(t: dict, on: bool) -> bool:
    """只改这一个显示目标的 HDR，返回接口是否接受（不代表已生效，生效要另行核对）。"""
    put = ctypes.windll.user32.DisplayConfigSetDeviceInfo
    for typ in (16, 10):  # 先用新接口 SET_HDR_STATE，不认再退回 SET_ADVANCED_COLOR_STATE
        st = _SET_STATE()
        st.header = _DI_HEADER(typ, ctypes.sizeof(st), t["_adapter"], t["_id"])
        st.value = 1 if on else 0
        if put(byref(st)) == 0:
            return True
    return False


def hdr_get() -> bool | None:
    """有显示器开着 HDR 返回 True；都没开返回 False；没有支持 HDR 的显示器返回 None。"""
    states = _hdr_targets()
    if not any(t["sup"] for t in states):
        return None
    return any(t["on"] for t in states if t["sup"])


def displays_headless() -> bool:
    """桌面上挂着的显示输出下面一个显示器都没有（显示器关久了/断开，Windows 留着一个"无头"的输出）。

    2026-11-19：显示器断开时 \\\\.\\DISPLAY1 仍是 3840x2160、HDR 关，但 EnumDisplayDevices 列不出显示器子设备，
    PnP 里也没有显示器。此时原神/绝区零/鸣潮/异环全挂（原神卡登录、ZZZ 登录后超时、ok-ww 窗口 visible:False、
    ok-nte 启动器按钮 color 0.0），11-16 那次同样是显示器不在。UU 远程虚拟屏、我们的虚拟屏都算显示器。"""
    class DD(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("DeviceName", ctypes.c_wchar * 32),
                    ("DeviceString", ctypes.c_wchar * 128), ("StateFlags", wintypes.DWORD),
                    ("DeviceID", ctypes.c_wchar * 128), ("DeviceKey", ctypes.c_wchar * 128)]
    enum = ctypes.windll.user32.EnumDisplayDevicesW
    attached = 0
    i = 0
    while True:
        d = DD()
        d.cb = ctypes.sizeof(d)
        if not enum(None, i, byref(d), 0):
            break
        i += 1
        if not d.StateFlags & 0x1:  # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
            continue
        attached += 1
        j = 0
        while True:
            m = DD()
            m.cb = ctypes.sizeof(m)
            if not enum(d.DeviceName, j, byref(m), 0):
                break
            j += 1
            if m.StateFlags & 0x1 and m.DeviceID:  # DISPLAY_DEVICE_ACTIVE
                return False
    return True  # 挂着的输出都没有显示器，或者一个挂着的输出都没有（删虚拟屏后可能出现）


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("pad", ctypes.c_byte * 32)]
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _press_hdr_hotkey() -> bool:
    """模拟 Win+Alt+B（Windows 自带的 HDR 开关快捷键，切换一次）。"""
    seq = [(0x5B, 0), (0x12, 0), (0x42, 0), (0x42, 2), (0x12, 2), (0x5B, 2)]  # LWin、Alt、B 按下再松开
    arr = (_INPUT * len(seq))()
    for i, (vk, flags) in enumerate(seq):
        arr[i].type = 1
        arr[i].u.ki.wVk = vk
        arr[i].u.ki.dwFlags = flags
    return ctypes.windll.user32.SendInput(len(seq), arr, ctypes.sizeof(_INPUT)) == len(seq)


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _hdr_reached(on: bool) -> bool:
    state = hdr_get()
    return state is True if on else state in (False, None)


def _wait_hdr(on: bool, limit: int = 10) -> bool:
    for _ in range(limit):  # 切换要一两秒才生效，屏幕会黑一下
        _sleep(1)
        if _hdr_reached(on):
            _sleep(2)
            return _hdr_reached(on)
    return False


HDR_LAST_METHOD = ""


def hdr_set(on: bool, force: bool = False) -> bool:
    """所有支持 HDR 的显示器设为 on，返回设置后是否达到目标；用了哪种办法记在 HDR_LAST_METHOD。
    force：不看"支持"位也照样设置（显示器关机时关掉的 HDR，恢复时"支持"位是 0）。
    现在只用于恢复旧版（单一布尔值）状态记录；日常开关按显示目标分别处理，见 hdr_off_for_run。

    2026-11-16：显示器按电源键关掉后 DisplayConfigSetDeviceInfo 返回 50（不支持），接口切不动，
    这时再模拟一次 Win+Alt+B 兜底（显示器开着时实测 0.5 秒生效）。快捷键是"切换"，只在确认
    还没到目标状态时按一次，按完再核对。"""
    global HDR_LAST_METHOD
    HDR_LAST_METHOD = ""
    targets = _hdr_targets()
    for t in targets:
        if t["on"] == on or not (t["sup"] or force):
            continue
        _hdr_set_target(t, on)
    if _wait_hdr(on):
        HDR_LAST_METHOD = "接口"
        return True
    if targets and not _hdr_reached(on) and _press_hdr_hotkey():
        if _wait_hdr(on):
            HDR_LAST_METHOD = "Win+Alt+B"
            return True
    return False


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json_atomic(path: Path, data) -> None:
    """先写同目录临时文件再 os.replace：中途崩溃也不会留下半截 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def hdr_option_on() -> bool:
    return bool(_read_json(SETTINGS_FILE, {}).get("hdr_off_during_run", False))


# HDR 状态文件（2026-12-02 起按显示目标分别记录）：
#   {"version": 2, "at": 时间, "targets": {稳定标识: {"luid": ..., "name": ...}}, "legacy_all": false}
# targets 里只放"本程序把它从开改成关"的显示目标，恢复时只打开这些，原本就关着的副屏不动。
# 旧版格式 {"turned_off": true, "at": 时间} 读作 legacy_all=True：按旧逻辑整体恢复一次。
def _hdr_state_load() -> dict:
    empty = {"at": 0.0, "targets": {}, "legacy_all": False}
    st = _read_json(HDR_STATE_FILE, {})
    if not isinstance(st, dict):
        return empty
    raw = st.get("targets") if isinstance(st.get("targets"), dict) else {}
    targets = {str(k): (v if isinstance(v, dict) else {}) for k, v in raw.items()}
    legacy = bool(st.get("turned_off")) or bool(st.get("legacy_all"))
    if not targets and not legacy:
        return empty
    try:
        at = float(st.get("at", 0) or 0)
    except (TypeError, ValueError):
        at = 0.0
    if time.time() - at > HDR_STATE_TTL:
        HDR_STATE_FILE.unlink(missing_ok=True)
        return empty
    return {"at": at, "targets": targets, "legacy_all": legacy}


def _hdr_state_save(st: dict) -> None:
    if not st["targets"] and not st["legacy_all"]:
        HDR_STATE_FILE.unlink(missing_ok=True)
        return
    _write_json_atomic(HDR_STATE_FILE, {"version": 2, "at": st["at"], "targets": st["targets"],
                                        "legacy_all": st["legacy_all"]})


def _hdr_turned_off_by_us() -> bool:
    st = _hdr_state_load()
    return bool(st["targets"] or st["legacy_all"])


def _hdr_match(key: str, rec: dict, current: list[dict]) -> dict | None:
    """按稳定标识找当前的显示目标，找不到再按适配器+目标 ID 兜底。"""
    for t in current:
        if t["key"] == key:
            return t
    luid = rec.get("luid")
    for t in current:
        if luid and t["luid"] == luid:
            return t
    return None


def _hdr_reached_targets(recs: dict, on: bool) -> set[str]:
    current = _hdr_targets()
    out = set()
    for key, rec in recs.items():
        t = _hdr_match(key, rec, current)
        if t is not None and t["on"] == on:
            out.add(key)
    return out


def _wait_targets(recs: dict, on: bool, limit: int = 10) -> set[str]:
    """等 recs（稳定标识 -> 记录）里的显示目标都到 on；返回到达的标识集合（全部到达后隔 2 秒再核对一次）。"""
    reached: set[str] = set()
    for _ in range(limit):
        _sleep(1)
        reached = _hdr_reached_targets(recs, on)
        if len(reached) == len(recs):
            _sleep(2)
            return _hdr_reached_targets(recs, on)
    return reached


def _names(recs: dict, keys) -> str:
    return "、".join(str(recs[k].get("name") or k) for k in keys)


def hdr_off_for_run(say=print) -> None:
    """开跑前：选项打开时把开着 HDR 的显示目标逐个关掉并分别记下，跑完由 hdr_restore_after_run 只打开它们。

    先原子写下"要关哪些屏"的意图记录再改设备：改完设备进程崩了也有恢复依据
    （恢复时发现该屏其实还开着，就直接清掉记录）。出错不影响跑日常。"""
    global HDR_LAST_METHOD
    try:  # 2026-11-19：显示器不在（无头）时不管 HDR 选项，直接改用虚拟显示器
        if displays_headless():
            ok, why = vdisplay_start(say)
            if ok:
                say("显示器：没有检测到显示器（关久了/断开），改用虚拟显示器（3840x2160，无 HDR）跑，跑完自动删掉")
                return
            say(f"显示器：没有检测到显示器，虚拟显示器也没建成（{why}），游戏大概率进不去；请别让显示器断电/断开")
    except Exception as e:  # noqa: BLE001
        say(f"显示器检测出错（忽略，继续）：{e!r}")
    if not hdr_option_on():
        return
    try:
        HDR_LAST_METHOD = ""
        targets = _hdr_targets()
        if not any(t["sup"] for t in targets):
            say("HDR：没有支持 HDR 的显示器，跳过")
            return
        st = _hdr_state_load()
        on_now = [t for t in targets if t["on"]]
        if not on_now:
            pending = bool(st["targets"] or st["legacy_all"])
            if pending:  # 上次关掉后没恢复成（例如中途停了），刷新时间，这次跑完照样打开
                st["at"] = time.time()
                _hdr_state_save(st)
            say("HDR：开跑前已是关闭" + ("（上次关掉后还没打开，跑完会打开）" if pending else "，跑完不动"))
            return
        recs = {t["key"]: {"luid": t["luid"], "name": t["name"]} for t in on_now}
        st["targets"].update(recs)
        st["at"] = time.time()
        _hdr_state_save(st)  # 先原子写意图记录，再改设备
        for t in on_now:
            try:
                if not _hdr_set_target(t, False):
                    say(f"HDR：{t['name']} 接口关闭失败")
            except Exception as e:  # noqa: BLE001
                say(f"HDR：{t['name']} 关闭出错：{e!r}")
        done = _wait_targets(recs, False)
        if len(done) == len(recs):
            HDR_LAST_METHOD = "接口"
        else:
            # Win+Alt+B 是全局"切换"：只在所有支持 HDR 的屏都还开着时才按，免得把原本关着的副屏打开
            current = _hdr_targets()
            if current and all(t["on"] for t in current if t["sup"]) and _press_hdr_hotkey():
                done = _wait_targets(recs, False)
                if len(done) == len(recs):
                    HDR_LAST_METHOD = "Win+Alt+B"
        failed = [k for k in recs if k not in done]
        for k in failed:  # 没关掉的屏不算本程序改过的，不留恢复记录
            st["targets"].pop(k, None)
        _hdr_state_save(st)
        if not failed:
            say(f"HDR：已关闭（{_names(recs, recs)}）" + ("（用 Win+Alt+B）" if HDR_LAST_METHOD == "Win+Alt+B" else "")
                + "，跑完会重新打开")
            return
        if done:
            say(f"HDR：已关闭（{_names(recs, done)}），跑完会重新打开")
        say(f"HDR：{_names(recs, failed)} 开着但关不掉")
        # 2026-11-16 实测：显示器关机/断开时 DisplayConfigSetDeviceInfo 返回 50（不支持），关不掉。
        # 2026-11-17：改用虚拟显示器兜底（见下方"虚拟显示器"一节）
        ok, why = vdisplay_start(say)
        if ok:
            say("HDR：开着但关不掉（显示器多半关着），改用虚拟显示器（3840x2160，无 HDR）跑，跑完自动删掉")
        else:
            say(f"HDR：开着但关不掉，虚拟显示器也没建成（{why}），游戏识图大概率失败；"
                "请在关显示器前先关 HDR（Win+Alt+B）")
    except Exception as e:  # noqa: BLE001
        say(f"HDR：关闭出错（忽略，继续）：{e!r}")


def _hdr_restore_targets(st: dict, say) -> None:
    """只打开记录里的显示目标；每台核实已打开后才删它的记录，失败的保留下次再试。"""
    global HDR_LAST_METHOD
    HDR_LAST_METHOD = ""
    current = _hdr_targets()
    todo = {}
    for key, rec in list(st["targets"].items()):
        name = rec.get("name") or key
        t = _hdr_match(key, rec, current)
        if t is None:
            say(f"HDR：找不到显示器 {name}（可能断开了），保留记录，下次再恢复")
            continue
        if t["on"]:
            st["targets"].pop(key, None)
            say(f"HDR：{name} 已是打开，不用恢复")
            continue
        try:  # 显示器关机时"支持"位是 0，照样设置
            if not _hdr_set_target(t, True):
                say(f"HDR：{name} 接口打开失败")
        except Exception as e:  # noqa: BLE001
            say(f"HDR：{name} 打开出错：{e!r}")
        todo[key] = rec
    if todo:
        done = _wait_targets(todo, True)
        missing = {k: todo[k] for k in todo if k not in done}
        # 只有一台活动显示目标时按 Win+Alt+B 才不会误开别的屏
        if missing and len(current) == 1 and _press_hdr_hotkey():
            got = _wait_targets(missing, True)
            if got:
                HDR_LAST_METHOD = "Win+Alt+B"
            done |= got
        for key, rec in todo.items():
            name = rec.get("name") or key
            if key in done:
                st["targets"].pop(key, None)
                _hdr_state_save(st)  # 每台核实后立即落盘
                say(f"HDR：{name} 已重新打开" + ("（用 Win+Alt+B）" if HDR_LAST_METHOD == "Win+Alt+B" else ""))
            else:
                say(f"HDR：{name} 重新打开失败，保留记录（下次收尾再试），也可按 Win+Alt+B 手动打开")
    _hdr_state_save(st)


def hdr_restore_after_run(say=print) -> None:
    """跑完：先删掉开跑时建的虚拟显示器（有的话）；再只把开跑时由本程序关掉的显示目标重新打开。"""
    try:
        vdisplay_stop(say)
    except Exception as e:  # noqa: BLE001
        say(f"虚拟显示器：删除出错：{e!r}")
    st = _hdr_state_load()
    if not st["targets"] and not st["legacy_all"]:
        return
    try:
        if st["legacy_all"]:  # 旧版记录不知道关的是哪台：按旧逻辑整体打开一次
            if hdr_set(True, force=True):
                st["legacy_all"] = False
                st["targets"] = {}
                _hdr_state_save(st)
                say("HDR：已重新打开" + ("（用 Win+Alt+B）" if HDR_LAST_METHOD == "Win+Alt+B" else ""))
            else:
                say("HDR：重新打开失败，可按 Win+Alt+B 手动打开")
            return
        _hdr_restore_targets(st, say)
    except Exception as e:  # noqa: BLE001
        say(f"HDR：重新打开出错：{e!r}，可按 Win+Alt+B 手动打开")


# ---------------- 虚拟显示器（HDR 关不掉时的兜底） ----------------
# 2026-11-17：显示器关机/断开一段时间后 HDR 卡在打开、接口和 Win+Alt+B 都切不动。当天早上 UU 远程的虚拟屏
# 顶替了显示器，HDR 自然没了，游戏全部正常——所以兜底办法是：用 Apollo 自带的 SudoVDA 驱动建一个
# 3840x2160、无 HDR 的虚拟显示器，临时设成唯一（也就是主）显示器跑日常，跑完删掉，Windows 自动回到原来的设置
# （只临时应用、不写入显示设置数据库）。普通权限即可。
#
# SudoVDA 有看门狗：默认 3 秒内没收到任何请求就删掉所有虚拟显示器。所以由一个后台线程每秒 ping 一次；
# 进程崩了/被杀了，3 秒后虚拟屏自动消失，不会把电脑留在只有虚拟屏的状态。
# 线程在建屏的进程里：整条链是千机链运行器进程（Python 步骤在其中 runpy 执行），单独运行是 run_step_task 进程。
# 控制台"停止"在另一个进程里，靠写 VD_STOP_FILE 通知后台线程删屏。
VD_STATE_FILE = REPO_DATA / "vdisplay_state.json"
VD_STOP_FILE = REPO_DATA / "vdisplay_stop"
VD_MAX = 6 * 3600              # 最长保留时间，超时自己删
VD_SIZE = (3840, 2160, 60)
VD_MONITOR_GUID = "{5A1C0DE0-4A4C-4B1D-9A9E-71E0C0DE0001}"  # 固定 GUID：每次是"同一台"显示器，Windows 记得它的缩放
VD_NAME, VD_SERIAL = b"QJL-VDisplay", b"QJL0001"
_VD_IFACE = "{E5BCC234-1E0C-418A-A0D4-EF8B7501414D}"         # SudoVDA 设备接口
_VD_KEY = "_qjl_vdisplay"                                     # sys.modules 里存后台线程（runpy 多次执行也找得到）


def _vd_ctl(func: int) -> int:
    return (0x22 << 16) | (func << 2)  # CTL_CODE(FILE_DEVICE_UNKNOWN, func, METHOD_BUFFERED, FILE_ANY_ACCESS)


_VD_ADD, _VD_REMOVE, _VD_RENDER, _VD_PING = map(_vd_ctl, (0x800, 0x801, 0x802, 0x888))


class _VD_ADD_IN(ctypes.Structure):
    _fields_ = [("w", c_uint), ("h", c_uint), ("hz", c_uint), ("guid", GUID),
                ("name", ctypes.c_char * 14), ("serial", ctypes.c_char * 14)]


class _VD_ADD_OUT(ctypes.Structure):
    _fields_ = [("adapter", _LUID), ("target", c_uint)]


class _VD_GUID_IN(ctypes.Structure):
    _fields_ = [("guid", GUID)]


class _VD_LUID_IN(ctypes.Structure):
    _fields_ = [("luid", _LUID)]


class _SP_IFDATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("guid", GUID), ("flags", wintypes.DWORD), ("reserved", ctypes.c_size_t)]


class _MODE_INFO(ctypes.Structure):  # DISPLAYCONFIG_MODE_INFO（64 字节）；源模式 u = width,height,format,x,y
    _fields_ = [("infoType", c_uint), ("id", c_uint), ("adapterId", _LUID), ("u", c_uint * 12)]


class _ADAPTER_NAME(ctypes.Structure):  # DISPLAYCONFIG_ADAPTER_NAME (4)
    _fields_ = [("header", _DI_HEADER), ("path", ctypes.c_wchar * 128)]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_sapi = ctypes.WinDLL("setupapi", use_last_error=True)
_k32.CreateFileW.restype = c_void_p
_k32.CreateFileW.argtypes = [ctypes.c_wchar_p, wintypes.DWORD, wintypes.DWORD, c_void_p, wintypes.DWORD,
                             wintypes.DWORD, c_void_p]
_k32.DeviceIoControl.argtypes = [c_void_p, wintypes.DWORD, c_void_p, wintypes.DWORD, c_void_p, wintypes.DWORD,
                                 POINTER(wintypes.DWORD), c_void_p]
_k32.CloseHandle.argtypes = [c_void_p]
_sapi.SetupDiGetClassDevsW.restype = c_void_p
_sapi.SetupDiGetClassDevsW.argtypes = [POINTER(GUID), ctypes.c_wchar_p, c_void_p, wintypes.DWORD]
_sapi.SetupDiEnumDeviceInterfaces.argtypes = [c_void_p, c_void_p, POINTER(GUID), wintypes.DWORD, POINTER(_SP_IFDATA)]
_sapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [c_void_p, POINTER(_SP_IFDATA), c_void_p, wintypes.DWORD,
                                                   POINTER(wintypes.DWORD), c_void_p]
_sapi.SetupDiDestroyDeviceInfoList.argtypes = [c_void_p]
_INVALID = c_void_p(-1).value


def _vd_open() -> int:
    iface = GUID(_VD_IFACE)
    hdi = _sapi.SetupDiGetClassDevsW(byref(iface), None, None, 0x12)  # DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    if hdi in (None, _INVALID):
        raise OSError(f"SetupDiGetClassDevs 出错 {ctypes.get_last_error()}")
    try:
        d = _SP_IFDATA()
        d.cbSize = ctypes.sizeof(d)
        if not _sapi.SetupDiEnumDeviceInterfaces(hdi, None, byref(iface), 0, byref(d)):
            raise OSError("没找到 SudoVDA 虚拟显示驱动（随 Apollo 安装）")
        buf = ctypes.create_string_buffer(2048)
        ctypes.cast(buf, POINTER(wintypes.DWORD))[0] = 8  # SP_DEVICE_INTERFACE_DETAIL_DATA_W.cbSize（x64）
        if not _sapi.SetupDiGetDeviceInterfaceDetailW(hdi, byref(d), buf, 2048, None, None):
            raise OSError(f"SetupDiGetDeviceInterfaceDetail 出错 {ctypes.get_last_error()}")
        path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
    finally:
        _sapi.SetupDiDestroyDeviceInfoList(hdi)
    h = _k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0x80, None)
    if h in (None, _INVALID):
        raise OSError(f"打开 SudoVDA 设备失败 {ctypes.get_last_error()}")
    return h


def _vd_io(h: int, code: int, inp=None, out=None):
    n = wintypes.DWORD()
    ok = _k32.DeviceIoControl(h, code, byref(inp) if inp is not None else None,
                              ctypes.sizeof(inp) if inp is not None else 0,
                              byref(out) if out is not None else None,
                              ctypes.sizeof(out) if out is not None else 0, byref(n), None)
    if not ok:
        raise OSError(f"SudoVDA 请求 {code:#x} 出错 {ctypes.get_last_error()}")
    return out


def _query_config(flags: int = 2):
    """QueryDisplayConfig，返回 (paths, modes) 列表；flags 2=只取活动的，1=全部。"""
    user32 = ctypes.windll.user32
    for _ in range(5):
        n_path, n_mode = c_uint(), c_uint()
        r = user32.GetDisplayConfigBufferSizes(flags, byref(n_path), byref(n_mode))
        if r:
            raise OSError(f"GetDisplayConfigBufferSizes={r}")
        if n_path.value == 0:  # 一个活动显示器都没有（QueryDisplayConfig 会返回 87）
            return [], []
        paths, modes = (_PATH_INFO * n_path.value)(), (_MODE_INFO * n_mode.value)()
        r = user32.QueryDisplayConfig(flags, byref(n_path), paths, byref(n_mode), modes, None)
        if r == 0:
            return list(paths[:n_path.value]), list(modes[:n_mode.value])
        if r != 122:
            raise OSError(f"QueryDisplayConfig={r}")
    raise OSError("QueryDisplayConfig 多次返回缓冲区不足")


def _nvidia_adapter() -> _LUID | None:
    """虚拟屏用 N 卡渲染（游戏也跑在 N 卡上）。"""
    for p in _query_config(1)[0]:
        a = _ADAPTER_NAME()
        a.header = _DI_HEADER(4, ctypes.sizeof(a), p.tgtAdapter, 0)
        if ctypes.windll.user32.DisplayConfigGetDeviceInfo(byref(a)) == 0 and "VEN_10DE" in a.path.upper():
            return _LUID(p.tgtAdapter.LowPart, p.tgtAdapter.HighPart)
    return None


def _vd_is(p, ad: int, tid: int) -> bool:
    return p.tgtAdapter.LowPart == ad and p.tgtId == tid


def _vd_active(ad: int, tid: int) -> bool:
    return any(_vd_is(p, ad, tid) for p in _query_config(2)[0])


def _vd_only() -> int:
    """只留虚拟屏：其它活动显示器先停用（不写入数据库），虚拟屏放到 (0,0) 成为主显示器。返回 SetDisplayConfig 结果。"""
    k = sys.modules[_VD_KEY]
    paths, modes = _query_config(2)
    for p in paths:
        if _vd_is(p, k.adapter, k.target):
            if p.srcModeIdx != 0xFFFFFFFF:
                modes[p.srcModeIdx].u[3] = modes[p.srcModeIdx].u[4] = 0
        else:
            p.flags &= ~1  # DISPLAYCONFIG_PATH_ACTIVE
            p.srcModeIdx = p.tgtModeIdx = 0xFFFFFFFF
    pa, ma = (_PATH_INFO * len(paths))(*paths), (_MODE_INFO * len(modes))(*modes)
    # SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_APPLY | SDC_ALLOW_CHANGES
    return ctypes.windll.user32.SetDisplayConfig(len(paths), pa, len(modes), ma, 0x20 | 0x80 | 0x400)


def _vd_keeper(k) -> None:
    """后台线程：每秒 ping 一次；收到停止（事件/停止文件/超时）就删掉虚拟屏并清理。"""
    try:
        while not k.ev.wait(1):
            if VD_STOP_FILE.exists() or time.time() > k.deadline:
                break
            try:
                _vd_io(k.h, _VD_PING)
            except OSError:
                pass
    finally:
        try:
            _vd_io(k.h, _VD_REMOVE, _VD_GUID_IN(GUID(VD_MONITOR_GUID)))
        except OSError:
            pass  # 已被看门狗删掉
        _k32.CloseHandle(k.h)
        VD_STATE_FILE.unlink(missing_ok=True)
        VD_STOP_FILE.unlink(missing_ok=True)


def _vd_running_here() -> bool:
    k = sys.modules.get(_VD_KEY)
    return bool(k and k.thread.is_alive())


def vdisplay_start(say=print) -> tuple[bool, str]:
    """建虚拟屏并设为唯一显示器。返回 (是否成功, 失败原因)。"""
    import threading
    import types
    if _vd_running_here():
        return True, ""
    VD_STOP_FILE.unlink(missing_ok=True)  # 上次没被读到的停止文件，别让新线程一启动就退出
    try:
        h = _vd_open()
    except OSError as e:
        return False, str(e)
    k = types.ModuleType(_VD_KEY)
    k.h, k.ev, k.deadline, k.adapter, k.target = h, threading.Event(), time.time() + VD_MAX, 0, 0
    k.thread = threading.Thread(target=_vd_keeper, args=(k,), name="qjl-vdisplay", daemon=True)
    sys.modules[_VD_KEY] = k
    k.thread.start()  # 先起 ping 线程，后面的等待不会被看门狗打断
    try:
        nv = _nvidia_adapter()
        if nv is not None:
            _vd_io(h, _VD_RENDER, _VD_LUID_IN(nv))
        w, hgt, hz = VD_SIZE
        out = _vd_io(h, _VD_ADD, _VD_ADD_IN(w, hgt, hz, GUID(VD_MONITOR_GUID), VD_NAME, VD_SERIAL), _VD_ADD_OUT())
        k.adapter, k.target = out.adapter.LowPart, out.target
        for _ in range(20):
            if _vd_active(k.adapter, k.target):
                break
            time.sleep(0.5)
        else:
            raise OSError("虚拟屏建好了但 Windows 没启用它")
        r = _vd_only()
        if r:
            raise OSError(f"切成只用虚拟屏失败（SetDisplayConfig={r}）")
        for _ in range(20):
            time.sleep(0.5)
            paths = _query_config(2)[0]
            if len(paths) == 1 and _vd_is(paths[0], k.adapter, k.target):
                break
        else:
            raise OSError("切成只用虚拟屏后，原来的显示器还在")
        time.sleep(2)
        REPO_DATA.mkdir(parents=True, exist_ok=True)
        VD_STATE_FILE.write_text(json.dumps({"pid": __import__("os").getpid(), "at": time.time(),
                                             "adapter": k.adapter, "target": k.target}), encoding="utf-8")
        if hdr_get():  # 正常不会：虚拟屏默认 SDR
            say("虚拟显示器：建好后 HDR 是开的，再关一次：" + ("成功" if hdr_set(False) else "失败"))
        return True, ""
    except Exception as e:  # noqa: BLE001
        k.ev.set()
        k.thread.join(10)
        return False, str(e)


def vdisplay_stop(say=print) -> None:
    """删掉虚拟屏（不管是不是本进程建的），等原来的显示器回来。没有虚拟屏就什么也不做。"""
    st = _read_json(VD_STATE_FILE, {})
    k = sys.modules.get(_VD_KEY)
    if _vd_running_here():
        ad, tid = k.adapter, k.target
        k.ev.set()
        k.thread.join(10)
    elif st:
        ad, tid = int(st.get("adapter", 0)), int(st.get("target", 0))
        VD_STOP_FILE.write_text("stop", encoding="utf-8")  # 建屏的进程里的后台线程看到后会删屏
        for _ in range(20):
            if not VD_STATE_FILE.exists() or not _vd_active(ad, tid):
                break
            time.sleep(0.5)
        if not _vd_active(ad, tid):  # 建屏的进程已经没了（看门狗早删了）或刚删完
            VD_STATE_FILE.unlink(missing_ok=True)
            VD_STOP_FILE.unlink(missing_ok=True)
    else:
        return
    for _ in range(20):  # 等 Windows 自动恢复原来的显示设置
        time.sleep(0.5)
        paths = _query_config(2)[0]
        if paths and not any(_vd_is(p, ad, tid) for p in paths):
            break
    else:
        # 一个活动显示器都没有，或只剩虚拟屏适配器上的空输出（2026-11-19 显示器断开时删屏后实测会这样）：
        # 按数据库里保存的设置重新应用（SDC_USE_DATABASE_CURRENT | SDC_APPLY）
        ctypes.windll.user32.SetDisplayConfig(0, None, 0, None, 0x0F | 0x80)
    still = _vd_active(ad, tid)
    say("虚拟显示器：" + ("删除失败，还在用（重启电脑可消失）" if still else "已删除，恢复原来的显示器设置"))


def vdisplay_status() -> dict:
    paths = _query_config(2)[0]
    st = _read_json(VD_STATE_FILE, {})
    return {"state": st, "running_here": _vd_running_here(), "stop_file": VD_STOP_FILE.exists(),
            "active": [(p.tgtAdapter.LowPart, p.tgtId) for p in paths],
            "vdisplay_active": bool(st) and _vd_active(int(st.get("adapter", 0)), int(st.get("target", 0)))}


# ---------------- 蓝牙 ----------------
# 2026-11-20：白天单独补跑星铁，DualSense 蓝牙手柄连着 → 游戏进手柄模式（开始界面提示变成"✕ 点击进入"），
# 三月七的鼠标点击进不去，连卡 4 次"无法切换到 主界面"；关掉手柄后立即正常。
# 用户要求：开跑前关掉电脑蓝牙，跑完再打开。和 HDR 一样只恢复本程序关掉的那一次。
# 用 WinRT Windows.Devices.Radios（等于设置里的蓝牙开关，普通权限即可），由 Windows PowerShell 5.1 调用。
BT_STATE_FILE = REPO_DATA / "bt_state.json"
BT_STATE_TTL = 12 * 3600

_BT_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
[Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType = WindowsRuntime] | Out-Null
[Windows.Devices.Radios.RadioAccessStatus, Windows.System.Devices, ContentType = WindowsRuntime] | Out-Null
Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$bt = $radios | Where-Object { $_.Kind -eq 'Bluetooth' } | Select-Object -First 1
if (-not $bt) { 'state=None'; exit 0 }
if ($Want -in 'On', 'Off') { Await ($bt.SetStateAsync($Want)) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null; Start-Sleep -Milliseconds 500 }
"state=$($bt.State)"
"""


def _bt_call(want: str = "get") -> str | None:
    """want: get / On / Off。返回调用后的状态 On / Off / None（没有蓝牙），失败抛异常。"""
    import base64
    import subprocess
    script = f"$Want = '{want}'\n" + _BT_PS
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                       capture_output=True, timeout=60, creationflags=0x08000000)  # CREATE_NO_WINDOW
    out = r.stdout.decode("utf-8", "replace") + r.stderr.decode("gbk", "replace")
    m = re.search(r"state=(\w+)", out)
    if not m:
        raise RuntimeError(f"PowerShell 返回 {r.returncode}：{out.strip()[:200]}")
    return None if m.group(1) == "None" else m.group(1)


def bt_off_for_run(say=print) -> None:
    """开跑前：蓝牙开着就关掉并记下（断开手柄，免得游戏进手柄模式点不动），跑完由 bt_restore_after_run 打开。"""
    try:
        state = _bt_call()
        if state is None:
            return
        if state != "On":
            st = _read_json(BT_STATE_FILE, {})
            pending = st.get("turned_off") and time.time() - float(st.get("at", 0)) <= BT_STATE_TTL
            if pending:  # 上次关掉后没恢复成，刷新时间，这次跑完照样打开
                BT_STATE_FILE.write_text(json.dumps({"turned_off": True, "at": time.time()}), encoding="utf-8")
            say("蓝牙：开跑前已是关闭" + ("（上次关掉后还没打开，跑完会打开）" if pending else "，跑完不动"))
            return
        if _bt_call("Off") == "Off":
            REPO_DATA.mkdir(parents=True, exist_ok=True)
            BT_STATE_FILE.write_text(json.dumps({"turned_off": True, "at": time.time()}), encoding="utf-8")
            say("蓝牙：已关闭（断开手柄等蓝牙设备），跑完会重新打开")
        else:
            say("蓝牙：关闭失败，连着手柄的话星铁可能卡在点击进入")
    except Exception as e:  # noqa: BLE001
        say(f"蓝牙：关闭出错（忽略，继续）：{e!r}")


def bt_restore_after_run(say=print) -> None:
    """跑完：只在开跑时由本程序关掉过蓝牙时重新打开。"""
    st = _read_json(BT_STATE_FILE, {})
    if not st.get("turned_off"):
        return
    if time.time() - float(st.get("at", 0)) > BT_STATE_TTL:
        BT_STATE_FILE.unlink(missing_ok=True)
        return
    try:
        if _bt_call("On") == "On":
            BT_STATE_FILE.unlink(missing_ok=True)
            say("蓝牙：已重新打开")
        else:
            say("蓝牙：重新打开失败，请在设置里手动打开")
    except Exception as e:  # noqa: BLE001
        say(f"蓝牙：重新打开出错：{e!r}，请在设置里手动打开")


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


def show_osd(say=print) -> None:
    """跑完按 PageUp 把 Afterburner 性能监测调出来（用户要求，2026-11-26）。

    Afterburner 里 PageUp 是"显示 OSD"（OSDOnHotkey=00080021h），不是开关键，多按也不会反而隐藏。
    """
    try:
        n = press_key(VK_PRIOR)
        say("已按 PageUp 显示 Afterburner 性能监测" if n == 2 else f"按 PageUp 失败（SendInput={n}）")
    except Exception as e:  # noqa: BLE001
        say(f"按 PageUp 失败（忽略）：{e!r}")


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
    elif cmd == "show-osd":
        show_osd()
    elif cmd == "bt-status":
        print("bluetooth:", _bt_call(), _read_json(BT_STATE_FILE, {}))
    elif cmd == "bt-off":
        bt_off_for_run()
    elif cmd == "bt-restore":
        bt_restore_after_run()
    elif cmd == "vdisplay-test":  # 建虚拟屏、保持 N 秒（默认 20）、删掉——用来试驱动是否正常
        secs = float(sys.argv[2]) if len(sys.argv) > 2 else 20
        ok, why = vdisplay_start()
        print("vdisplay start:", ok, why, vdisplay_status(), "hdr:", hdr_get())
        if ok:
            time.sleep(secs)
            vdisplay_stop()
        print("after:", vdisplay_status(), "hdr:", hdr_get())
    elif cmd == "vdisplay-off":
        vdisplay_stop()
    elif cmd == "vdisplay-status":
        print(vdisplay_status())
    else:
        print("muted:", get_mute(), "hdr:", hdr_get(), "hdr option:", hdr_option_on(),
              "turned off by us:", _hdr_turned_off_by_us())
