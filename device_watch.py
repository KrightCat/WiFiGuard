"""仅在原 USB 网卡缺失或报告驱动故障时，请求 Windows 重扫原 USB 分支。"""
import ctypes as C
import json
import os
from pathlib import Path
import subprocess
import time

from winwifi import GUID, U32
from startup import read_preferences


class MonitorPaused(RuntimeError):
    def __init__(self, message, missing=None, radio_off=False):
        super().__init__(message)
        self.missing = missing
        self.radio_off = radio_off


def require_radio(native, primary, scout):
    if primary.state == 1 or scout.state == 1 or not hasattr(native, "radio_enabled"):
        return
    try:
        if native.radio_enabled(primary.guid) or native.radio_enabled(scout.guid):
            return
    except OSError as exc:
        raise MonitorPaused(f"暂时无法读取 Wi-Fi 开关，正在重试（{exc}）") from exc
    raise MonitorPaused("Wi-Fi 已关闭，请在 Windows 打开后继续监控", radio_off=True)


def saved_usb(root, name):
    try:
        rows = json.loads((Path(root) / "runtime" / "adapter-bindings.json").read_text(encoding="utf-8"))
        key = name.casefold().strip("{}")
        matches = [r["device_id"] for r in rows if key in
                   (r["name"].casefold(), r["guid"].casefold(), *r.get("aliases", []))]
        if len(matches) == 1 and matches[0].casefold().startswith("usb\\vid_"):
            return matches[0]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return ""


class PropertyKey(C.Structure):
    _fields_ = [("fmtid", GUID), ("pid", U32)]


# DEVPKEY_Device_Parent, devpkey.h
PARENT = PropertyKey(GUID.parse("4340a6c5-93fa-4706-972c-7b648008a5a7"), 8)


class Pnp:
    def __init__(self):
        dll = C.WinDLL("cfgmgr32.dll")
        self.locate = dll.CM_Locate_DevNodeW
        self.locate.argtypes = [C.POINTER(U32), C.c_wchar_p, U32]
        self.locate.restype = U32
        self.prop = dll.CM_Get_DevNode_PropertyW
        self.prop.argtypes = [U32, C.POINTER(PropertyKey), C.POINTER(U32), C.c_void_p, C.POINTER(U32), U32]
        self.prop.restype = U32
        self.status = dll.CM_Get_DevNode_Status
        self.status.argtypes = [C.POINTER(U32), C.POINTER(U32), U32, U32]
        self.status.restype = U32

    def problem(self, node):
        flags, problem = U32(), U32()
        code = self.status(C.byref(flags), C.byref(problem), node, 0)
        if code:
            raise OSError(f"设备状态查询失败，CM 错误 {code}")
        return problem.value if flags.value & 0x400 else 0  # DN_HAS_PROBLEM

    def node(self, device, phantom=False):
        handle = U32()
        code = self.locate(C.byref(handle), device, int(phantom))
        if code == 13:  # CR_NO_SUCH_DEVNODE
            return None
        if code:
            raise OSError(f"无法确认设备状态，CM 错误 {code}")
        return handle.value

    def parent(self, node):
        buffer = C.create_unicode_buffer(512)
        size, kind = U32(C.sizeof(buffer)), U32()
        code = self.prop(node, C.byref(PARENT), C.byref(kind), buffer, C.byref(size), 0)
        return buffer.value if code == 0 and kind.value == 18 else ""  # DEVPROP_TYPE_STRING


def rescan_usb(device):
    if not device or not device.casefold().startswith("usb\\vid_"):
        return "没有唯一的 USB 网卡记录，仅等待系统识别"
    pnp = Pnp()
    old = pnp.node(device)
    if old is None:
        old = pnp.node(device, phantom=True)
        detail = "系统未检测到外置网卡"
    else:
        code = pnp.problem(old)
        if code == 22:
            return "设备已被禁用，未重扫，请在设备管理器确认是否需要启用"
        if not code:
            return "设备仍在系统中，等待无线接口就绪，未重扫"
        detail = f"设备管理器错误代码 {code}"
        if code not in (10, 28, 31, 39, 43):
            return f"{detail}，未重扫，请检查设备管理器"
    parent = pnp.parent(old) if old is not None else ""
    # A missing parent may resolve to the machine root. Never scan that.
    if not parent.casefold().startswith("usb\\") or pnp.node(parent) is None:
        return f"{detail}，未找到原 USB 接口，仅等待系统识别"
    exe = Path(os.environ["SystemRoot"]) / "System32" / "pnputil.exe"
    result = subprocess.run([str(exe), "/scan-devices", "/instanceid", parent, "/async"],
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=5,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        return f"{detail}，USB 重扫请求失败，系统返回 {result.returncode}"
    return f"{detail}，已请求 Windows 重扫原 USB 分支，等待系统识别"


class DeviceWait:
    """One warning and at most two scans per outage. Waiting itself is cancellable."""
    def __init__(self, root, emit, stop):
        self.root, self.emit, self.stop = root, emit, stop
        self.since = None
        self.scans = 0
        self.warned = False
        self.reason = None
        self.ready_pair = None
        self.radio_off = False

    def pause(self, reason):
        if self.stop.is_set():
            return
        now = time.monotonic()
        self.ready_pair = None
        if self.since is None or self.radio_off != reason.radio_off:
            self.since = now
            self.scans, self.warned = 0, False
        self.radio_off = reason.radio_off
        elapsed = now - self.since
        if str(reason) != self.reason:
            self.reason = str(reason)
            self.emit("device_wait", self.reason)
            self.emit("log", self.reason)
        if (reason.missing and self.scans < 2 and elapsed >= (10, 40)[self.scans]
                and read_preferences(self.root).get('usb_rescan', True) is True and not self.stop.is_set()):
            self.scans += 1
            try:
                detail = rescan_usb(saved_usb(self.root, reason.missing))
            except (OSError, subprocess.SubprocessError) as exc:
                detail = f"重扫未完成（{type(exc).__name__}），继续等待"
            self.emit("log", f"{reason.missing} · 第 {self.scans} 次检查 · {detail}")
        if elapsed >= 60 and not reason.radio_off and not self.warned and not self.stop.is_set():
            self.warned = True
            self.emit("device_warning", self.reason)
        self.stop.wait(10 if elapsed >= 60 else 3)

    def ready(self, pair):
        if self.since is not None:
            signature = tuple((a.guid, a.index) for a in pair)
            if self.ready_pair != signature:
                self.ready_pair = signature
                self.stop.wait(2)
                return False
            self.emit("log", "两张网卡已连续两次就绪，按原模式重新验证网络。")
            self.emit("device_wait", "")
            self.since = self.reason = None
            self.scans, self.warned = 0, False
        return not self.stop.is_set()
