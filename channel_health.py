"""Warn about a likely stuck WLAN channel. Only an explicit UI action may restart hardware."""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import threading
from time import monotonic, sleep
from uuid import UUID

from adapter_recovery import identity
from device_watch import Pnp
from radio import band_channel
from winwifi import Native, bind, is_admin


@dataclass
class _Evidence:
    failures: tuple = ()
    frequency: int = 0
    rounds: int = 0
    stamp: int = 0
    last: float = 0
    channel: int | None = None
    expires: float = 0


class ChannelHealth:
    """One small record per failing adapter. Never retain SSIDs, BSSIDs or scan rows."""
    window = 600
    cooldown = 900
    min_gap = 4
    max_gap = 60

    def __init__(self):
        self._cards = {}
        self._muted = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(guid):
        return (guid or '').strip('{}').casefold()

    def _prune(self, now):
        for key, state in list(self._cards.items()):
            if state.expires <= now:
                del self._cards[key]
            elif not state.channel:
                state.failures = tuple(t for t in state.failures if now - t < self.window)
                if len(state.failures) < 2:
                    state.rounds = 0
        for key in list(self._muted):
            if self._muted[key] <= now:
                del self._muted[key]

    def failed(self, guid):
        """Record a failed attempt and return whether to collect diagnostic snapshots."""
        key = self._key(guid)
        with self._lock:
            now = monotonic()
            self._prune(now)
            if not key or key in self._muted:
                return False
            state = self._cards.setdefault(key, _Evidence())
            if state.channel:
                return False
            state.failures = (*state.failures[-1:], now)
            state.expires = now + self.window
            return len(state.failures) == 2

    def observe(self, guid, rows):
        """Consume Native.radio_snapshot rows. Return the channel only on a new alert."""
        key = self._key(guid)
        with self._lock:
            now = monotonic()
            self._prune(now)
            state = self._cards.get(key)
            if not state or len(state.failures) < 2:
                return None
            rows = list(rows or ())
            frequencies = {freq for _, _, freq, _ in rows}
            freq = next(iter(frequencies)) if len(frequencies) == 1 else None
            channel = band_channel(freq)[1] if freq else None
            valid = [(name, stamp) for name, dbm, _, stamp in rows
                     if name and dbm is not None and -127 <= dbm < 0 and stamp and stamp > 0]
            if not channel or len(valid) < 8 or len({name for name, _ in valid}) < 3:
                # A normal scan invalidates the warning. Sparse/empty lists prove nothing.
                state.channel = None
                state.frequency = state.rounds = 0
                return None
            if state.frequency != freq or (not state.channel and now - state.last > self.max_gap):
                state.channel = None
                state.rounds = 0
            if state.channel or (state.rounds and now - state.last < self.min_gap):
                return None
            # Host receive timestamps must advance for several distinct networks.
            # Reading the same Windows scan cache three times is only one sample.
            if len({name for name, stamp in valid if stamp > state.stamp}) < 3:
                return None
            state.frequency = freq
            state.stamp = max(stamp for _, stamp in valid)
            state.last = now
            state.rounds += 1
            if state.rounds == 3:
                state.channel = channel
                state.expires = now + self.window
                return channel
            return None

    def suspect(self, guid):
        with self._lock:
            self._prune(monotonic())
            state = self._cards.get(self._key(guid))
            return state.channel if state else None

    def clear(self, guid=None):
        """Forget failures after recovery or device changes, preserving user dismissals."""
        with self._lock:
            if guid is None:
                self._cards.clear()
            else:
                self._cards.pop(self._key(guid), None)

    def dismiss(self, guid):
        key = self._key(guid)
        with self._lock:
            self._cards.pop(key, None)
            self._muted[key] = monotonic() + self.cooldown


# Exact USB and PCI PnP instance paths only. Never accept class IDs, parent IDs,
# wildcards, command switches or a path supplied by the web frontend alone.
_INSTANCE = re.compile(
    r'(?:USB\\VID_[0-9A-F]{4}&PID_[0-9A-F]{4}|PCI\\VEN_[0-9A-F]{4}&DEV_[0-9A-F]{4})'
    r'(?:&[A-Z0-9_]+)*\\[A-Z0-9_&.-]+', re.IGNORECASE | re.ASCII)
_restart_lock = threading.Lock()


def _hotspot_busy():
    """icssvc covers the Windows mobile hotspot, including startup/shutdown."""
    api = C.WinDLL('advapi32.dll', use_last_error=True)
    manager = bind(api, 'OpenSCManagerW', [W.LPCWSTR, W.LPCWSTR, W.DWORD], W.HANDLE)
    service = bind(api, 'OpenServiceW', [W.HANDLE, W.LPCWSTR, W.DWORD], W.HANDLE)
    status = bind(api, 'QueryServiceStatus', [W.HANDLE, C.POINTER(W.DWORD)], W.BOOL)
    close = bind(api, 'CloseServiceHandle', [W.HANDLE], W.BOOL)
    scm = manager(None, None, 1)  # SC_MANAGER_CONNECT
    if not scm:
        raise C.WinError(C.get_last_error())
    try:
        handle = service(scm, 'icssvc', 4)  # SERVICE_QUERY_STATUS
        if not handle:
            code = C.get_last_error()
            if code == 1060:  # ERROR_SERVICE_DOES_NOT_EXIST
                return False
            raise C.WinError(code)
        try:
            fields = (W.DWORD * 7)()  # SERVICE_STATUS
            if not status(handle, fields):
                raise C.WinError(C.get_last_error())
            return fields[1] != 1  # SERVICE_STOPPED
        finally:
            close(handle)
    finally:
        close(scm)


def _pnputil():
    system = C.create_unicode_buffer(32768)
    size = bind(C.WinDLL('kernel32.dll'), 'GetSystemDirectoryW',
                [W.LPWSTR, W.UINT], W.UINT)(system, len(system))
    if not 0 < size < len(system):
        raise RuntimeError('无法确认 Windows 系统目录，未重启网卡。')
    return str(Path(system.value) / 'pnputil.exe')


def _check_device(native, guid, device):
    if identity(guid) != device:
        raise RuntimeError('网卡身份已变化，请刷新网卡列表后重试。')
    if _hotspot_busy():
        raise RuntimeError('电脑的移动热点正在使用，请先关闭热点再重启网卡。')
    for ident, row in native._address_rows():
        if row.oper_status != 1:  # IfOperStatusUp
            continue
        if ident == guid:
            raise RuntimeError('目标网卡正在使用，已取消重启。')
        desc = (row.description or '').casefold()
        if 'wi-fi direct' in desc or 'hosted network' in desc or '承载网络' in desc:
            raise RuntimeError('检测到正在使用的无线共享连接，已取消重启。')
    pnp = Pnp()
    node = pnp.node(device)
    if node is None or pnp.problem(node):
        raise RuntimeError('设备已移除或报告驱动故障，请在网卡状态中重新检查。')
    if not native.radio_enabled(guid):
        raise RuntimeError('无线开关已关闭，请先开启 Wi-Fi。')
    matches = [a for a in native.adapters() if a.guid == guid]
    if len(matches) != 1 or identity(guid) != device:
        raise RuntimeError('网卡身份已变化，请刷新网卡列表后重试。')
    card = matches[0]
    if card.state != 4 or card.ssid:
        raise RuntimeError(f'{card.name} 正在使用或连接中，已取消重启。')
    return card.name


def _wait_ready(guid, device):
    # Windows can acknowledge PnP before WLAN AutoConfig has re-enumerated the card.
    for _ in range(20):
        sleep(0.5)
        try:
            with Native() as native:
                if any(a.guid == guid for a in native.adapters()) and identity(guid) == device:
                    return True
        except (OSError, RuntimeError):
            pass
    return False


def restart_adapter(guid, device_id):
    """User-initiated only. No connect, profile, routing, driver or global PnP operations."""
    try:
        guid = str(UUID(guid))
    except (ValueError, TypeError, AttributeError) as exc:
        raise RuntimeError('网卡标识无效，未重启。') from exc
    if not isinstance(device_id, str) or not _INSTANCE.fullmatch(device_id):
        raise RuntimeError('无法确认目标是 USB 或 PCI 无线网卡，未重启。')
    device = device_id.casefold()
    if not _restart_lock.acquire(blocking=False):
        raise RuntimeError('正在重启网卡，请稍候。')
    try:
        if not is_admin():
            raise RuntimeError('重启网卡需要管理员权限，请以管理员身份运行 WiFiGuard。')
        exe = _pnputil()
        with Native() as native:
            name = _check_device(native, guid, device)
        result = subprocess.run([exe, '/restart-device', device], shell=False,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=30,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode:
            raise RuntimeError(f'{name} 未能完成重启，Windows 返回代码 {result.returncode}。')
        if not _wait_ready(guid, device):
            raise RuntimeError(f'Windows 已处理重启请求，{name} 尚未重新出现，请稍后刷新。')
        return f'{name} 已重启并重新识别。'
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('重启请求超时，请先确认设备状态。') from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f'无法完成网卡重启，请检查设备状态和系统权限。{exc}') from exc
    finally:
        _restart_lock.release()
