"""仅用标准库调用 Windows 托盘接口，不依赖 pystray。"""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
import os
import re
import threading
import time

from winwifi import GUID, bind
from app_icons import load_tray_icon

LRESULT = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
ICON_EVENT, UPDATE_TIP, SHOW_MENU, WARN = range(0x8001, 0x8005)
TIMER_RESTORE = 1


def _plain(text, units):
    # Windows limits WCHAR arrays in UTF-16 units. SSIDs may contain control
    # characters, emoji, menu accelerators or bidirectional formatting.
    value = re.sub(r'[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]', ' ', str(text or '')).strip()
    return value.encode('utf-16-le', 'replace')[:2*units].decode('utf-16-le', 'ignore')


@dataclass(frozen=True)
class _State:
    epoch: int = -1
    status: str = '正在启动'
    network: str = ''
    toggle: str = ''
    label: str = '正在启动…'
    assess: bool = False

    @classmethod
    def read(cls, state):
        status = ' · '.join(filter(None, (_plain(state.get('mode'), 10), _plain(state.get('status'), 20))))
        network = ' · '.join(filter(None, (_plain(state.get('adapter'), 24),
                                           _plain(state.get('ssid'), 38) or '未连接')))
        toggle = state.get('toggle')
        return cls(state.get('epoch', -1), status, network,
                   toggle if toggle in ('start', 'stop', 'cancel') else '',
                   _plain(state.get('label'), 36) or '暂不可用', bool(state.get('canAssess')))

    @property
    def tip(self):
        return f'WiFiGuard  {self.status}\n{self.network}\n双击打开 · 右键快捷操作'

    def rows(self):
        # Empty action = informational or currently disabled. None = separator.
        return (('', self.status), ('', self.network), None,
                ('show', '打开主窗口'), (self.toggle, self.label),
                ('assess' if self.assess else '', '网络评测'),
                ('logs', '运行日志'), ('settings', '设置'), None, ('exit', '退出 WiFiGuard'))


class WindowClass(C.Structure):
    _fields_ = [("style", W.UINT), ("proc", WNDPROC), ("class_extra", C.c_int),
                ("window_extra", C.c_int), ("instance", W.HINSTANCE), ("icon", W.HICON),
                ("cursor", W.HANDLE), ("background", W.HBRUSH),
                ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]


class NotifyData(C.Structure):
    _fields_ = [("size", W.DWORD), ("window", W.HWND), ("id", W.UINT),
                ("flags", W.UINT), ("message", W.UINT), ("icon", W.HICON),
                ("tip", W.WCHAR * 128), ("state", W.DWORD), ("state_mask", W.DWORD),
                ("info", W.WCHAR * 256), ("version", W.UINT),
                ("info_title", W.WCHAR * 64), ("info_flags", W.DWORD),
                ("guid", GUID), ("balloon_icon", W.HICON)]


class Tray:
    def __init__(self, callback):
        self.callback, self.hwnd = callback, None
        self.ready = threading.Event()
        self._lock = threading.Lock()
        self._state = _State()
        self._pending_menu = self._warning = None
        self._closing = threading.Event()
        self._last_toggle = 0.
        self.thread = threading.Thread(target=self._run, daemon=True, name="wifi-tray")
        self.thread.start()

    def close(self):
        self._closing.set()
        if self.hwnd:
            self.post(self.hwnd, 0x10, 0, 0)

    def update(self, state):
        """Publish only plain strings and flags. The worker never calls Tk."""
        new = _State.read(state)
        with self._lock:
            if new == self._state:
                return
            self._state = new
            if self.hwnd and not self._closing.is_set():
                self.post(self.hwnd, UPDATE_TIP, 0, 0)

    def fallback(self, x, y):
        with self._lock:
            if self._pending_menu is not None or not self.hwnd or self._closing.is_set():
                return
            self._pending_menu = (int(x), int(y))
            if not self.post(self.hwnd, SHOW_MENU, 0, 0):
                self._pending_menu = None

    def warn(self, text):
        with self._lock:
            if self.ready.is_set() and self.hwnd and not self._closing.is_set():
                self._warning = _plain(text, 240)
                self.post(self.hwnd, WARN, 0, 0)

    def _selected(self, state, action):
        if not action or self._closing.is_set():
            return
        if action in ('start', 'stop', 'cancel', 'assess'):
            with self._lock:
                current = self._state
            if state.epoch != current.epoch:
                return
            if action == 'assess':
                if not current.assess:
                    return
            elif action != current.toggle or time.monotonic() - self._last_toggle < .45:
                return
            else:
                self._last_toggle = time.monotonic()
        self.callback(('command', action, state.epoch))

    def _run(self):
        user = C.WinDLL("user32.dll")
        kernel = C.WinDLL("kernel32.dll")
        shell = C.WinDLL("shell32.dll")
        default = bind(user, "DefWindowProcW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM], LRESULT)
        self.post = bind(user, "PostMessageW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM], W.BOOL)
        notify = bind(shell, "Shell_NotifyIconW", [W.DWORD, C.POINTER(NotifyData)], W.BOOL)
        taskbar_created = bind(user, 'RegisterWindowMessageW', [W.LPCWSTR], W.UINT)('TaskbarCreated')
        set_timer = bind(user, 'SetTimer', [W.HWND, C.c_size_t, W.UINT, C.c_void_p], C.c_size_t)
        kill_timer = bind(user, 'KillTimer', [W.HWND, C.c_size_t], W.BOOL)
        end_menu = bind(user, 'EndMenu', [], W.BOOL)
        destroy = bind(user, "DestroyWindow", [W.HWND], W.BOOL)
        quit_loop = bind(user, "PostQuitMessage", [C.c_int], None)
        create_menu = bind(user, "CreatePopupMenu", [], W.HMENU)
        append_menu = bind(user, "AppendMenuW", [W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR], W.BOOL)
        destroy_menu = bind(user, "DestroyMenu", [W.HMENU], W.BOOL)
        cursor = bind(user, "GetCursorPos", [C.POINTER(W.POINT)], W.BOOL)
        foreground = bind(user, "SetForegroundWindow", [W.HWND], W.BOOL)
        popup = bind(user, "TrackPopupMenu", [W.HMENU, W.UINT, C.c_int, C.c_int, C.c_int, W.HWND, C.c_void_p], W.UINT)
        active = None

        def restore(hwnd):
            # Explorer broadcasts TaskbarCreated to top-level windows. A
            # restart can finish after that broadcast, so retry asynchronously.
            if self._closing.is_set() or not hasattr(self, 'data'):
                return
            with self._lock:
                self.data.tip = self._state.tip
            if notify(0, C.byref(self.data)) or notify(1, C.byref(self.data)):
                kill_timer(hwnd, TIMER_RESTORE)
                self.ready.set()
            else:
                self.ready.clear()
                set_timer(hwnd, TIMER_RESTORE, 2000, None)

        def show_menu(hwnd):
            nonlocal active
            with self._lock:
                if active is not None or self._pending_menu is None:
                    return
                active = self._state
                x, y = self._pending_menu
            menu = create_menu()
            try:
                if not menu:
                    self.callback('show')
                    return
                commands = {}
                for ident, row in enumerate(active.rows(), 1):
                    if row is None:
                        append_menu(menu, 0x800, 0, None)
                        continue
                    action, title = row
                    append_menu(menu, 0 if action else 3, ident, title.replace('&', '&&'))
                    if action:
                        commands[ident] = action
                foreground(hwnd)
                # Return command directly. Right/bottom align at the tray.
                chosen = popup(menu, 0x100 | 0x80 | 0x2 | 0x8 | 0x20, x, y, 0, hwnd, None)
                self.post(hwnd, 0, 0, 0)
                self._selected(active, commands.get(chosen))
            finally:
                if menu:
                    destroy_menu(menu)
                with self._lock:
                    active = self._pending_menu = None

        @WNDPROC
        def proc(hwnd, message, wparam, lparam):
            if (taskbar_created and message == taskbar_created) or (message == 0x113 and wparam == TIMER_RESTORE):
                restore(hwnd)
                return 0
            if message == UPDATE_TIP and hasattr(self, 'data'):
                with self._lock:
                    current = self._state
                if active and (active.toggle != current.toggle or active.assess and not current.assess):
                    end_menu()
                if self.ready.is_set() and current.tip != self.data.tip:
                    self.data.tip = current.tip
                    if not notify(1, C.byref(self.data)):
                        restore(hwnd)
                return 0
            if message == WARN:
                with self._lock:
                    text, self._warning = self._warning, None
                if text and self.ready.is_set():
                    data = NotifyData(size=C.sizeof(NotifyData), window=hwnd, id=1, flags=0x10,
                                      info_title="WiFiGuard · 等待网卡", info=text, info_flags=2)
                    notify(1, C.byref(data))
                return 0
            if message == SHOW_MENU:
                show_menu(hwnd)
                return 0
            if message == ICON_EVENT and not self._closing.is_set():
                if lparam == 0x203:
                    self.callback("show")
                elif lparam == 0x205 and active is None:
                    point = W.POINT()
                    if cursor(C.byref(point)):
                        foreground(hwnd)
                        self.callback(('popup', point.x, point.y))
                    else:
                        self.callback('show')
                return 0
            if message == 0x10:
                self.ready.clear()
                kill_timer(hwnd, TIMER_RESTORE)
                if active:
                    end_menu()
                if hasattr(self, 'data'):
                    notify(2, C.byref(self.data))
                destroy(hwnd)
                return 0
            if message == 2:
                self.hwnd = None
                quit_loop(0)
                return 0
            return default(hwnd, message, wparam, lparam)

        self.proc = proc
        instance = bind(kernel, "GetModuleHandleW", [W.LPCWSTR], W.HMODULE)(None)
        classname = f"WifiGuardPythonTray{os.getpid()}_{id(self)}"
        wc = WindowClass(proc=proc, instance=instance, name=classname)
        register = bind(user, "RegisterClassW", [C.POINTER(WindowClass)], W.ATOM)
        create = bind(user, "CreateWindowExW", [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
                     C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p], W.HWND)
        owned_icon = None
        try:
            if not register(C.byref(wc)):
                raise C.WinError()
            self.hwnd = create(0, classname, "WiFiGuard tray", 0, 0, 0, 0, 0, None, None, instance, None)
            if not self.hwnd:
                raise C.WinError()
            owned_icon = load_tray_icon(user)
            self.data = NotifyData(size=C.sizeof(NotifyData), window=self.hwnd, id=1,
                                   flags=7, message=ICON_EVENT, icon=owned_icon)
            if self._closing.is_set():
                return
            restore(self.hwnd)
            message = W.MSG()
            get_message = bind(user, "GetMessageW", [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT], C.c_int)
            translate = bind(user, "TranslateMessage", [C.POINTER(W.MSG)], W.BOOL)
            dispatch = bind(user, "DispatchMessageW", [C.POINTER(W.MSG)], LRESULT)
            while get_message(C.byref(message), None, 0, 0) > 0:
                translate(C.byref(message))
                dispatch(C.byref(message))
        except Exception as exc:
            self.callback("tray-error:" + str(exc))
        finally:
            self.ready.clear()
            if self.hwnd:
                if hasattr(self, 'data'):
                    notify(2, C.byref(self.data))
                destroy(self.hwnd)
            if owned_icon:
                bind(user, 'DestroyIcon', [W.HICON], W.BOOL)(owned_icon)
            bind(user, 'UnregisterClassW', [W.LPCWSTR, W.HINSTANCE], W.BOOL)(classname, instance)
            self.hwnd = None
