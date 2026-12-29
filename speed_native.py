"""Win32 surface for the speed meter. Only our own popup receives mouse messages."""
import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager

from tray import WNDPROC, WindowClass
from window_chrome import U, G, P, bind, _post

_module = bind(C.WinDLL('kernel32'), 'GetModuleHandleW', W.HINSTANCE, W.LPCWSTR)
_register = bind(U, 'RegisterClassW', W.ATOM, C.POINTER(WindowClass))
_unregister = bind(U, 'UnregisterClassW', W.BOOL, W.LPCWSTR, W.HINSTANCE)
_create = bind(U, 'CreateWindowExW', W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
               C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, P)
_load_cursor = bind(U, 'LoadCursorW', W.HANDLE, W.HINSTANCE, P)
_destroy = bind(U, 'DestroyWindow', W.BOOL, W.HWND)
default_message = bind(U, 'DefWindowProcW', C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
show = bind(U, 'ShowWindow', W.BOOL, W.HWND, C.c_int)
capture = bind(U, 'SetCapture', W.HWND, W.HWND)
captured = bind(U, 'GetCapture', W.HWND)
style = bind(U, 'GetWindowLongPtrW', C.c_ssize_t, W.HWND, C.c_int)
metrics = bind(U, 'GetSystemMetrics', C.c_int, C.c_int)

_menu = bind(U, 'CreatePopupMenu', W.HMENU)
_append = bind(U, 'AppendMenuW', W.BOOL, W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR)
_popup = bind(U, 'TrackPopupMenu', W.UINT, W.HMENU, W.UINT, C.c_int, C.c_int, C.c_int, W.HWND, P)
_destroy_menu = bind(U, 'DestroyMenu', W.BOOL, W.HMENU)
_foreground = bind(U, 'SetForegroundWindow', W.BOOL, W.HWND)

_dc = bind(G, 'CreateCompatibleDC', W.HDC, W.HDC)
_delete_dc = bind(G, 'DeleteDC', W.BOOL, W.HDC)
_select = bind(G, 'SelectObject', P, W.HDC, P)
_delete = bind(G, 'DeleteObject', W.BOOL, P)
_dib = bind(G, 'CreateDIBSection', P, W.HDC, P, W.UINT, C.POINTER(P), P, W.DWORD)
_update = bind(U, 'UpdateLayeredWindow', W.BOOL, W.HWND, W.HDC, C.POINTER(W.POINT),
               C.POINTER(W.SIZE), W.HDC, C.POINTER(W.POINT), W.DWORD, P, W.DWORD)


def _required(value):
    if not value:
        raise C.WinError(C.get_last_error())
    return value


class Popup:
    """No Tk wrapper, browser child or opaque system backdrop behind the pixels."""
    def __init__(self, proc):
        self.name = 'WiFiGuard.Speed.' + str(id(self))
        self.instance = _module(None)
        self.proc = WNDPROC(proc)
        cls = WindowClass(style=8, proc=self.proc, instance=self.instance,
                          cursor=_load_cursor(None, 32649), name=self.name)  # CS_DBLCLKS
        _required(_register(C.byref(cls)))
        try:
            # LAYERED | TOOLWINDOW | NOACTIVATE, WS_POPUP. Initially hidden.
            self.hwnd = _required(_create(0x08080080, self.name, 'WiFiGuard · 实时网速',
                                          0x80000000, 0, 0, 1, 1, None, None, self.instance, None))
        except Exception:
            _unregister(self.name, self.instance)
            raise

    def close(self):
        if self.hwnd:
            _destroy(self.hwnd)
            self.hwnd = None
            _unregister(self.name, self.instance)


@contextmanager
def pixels(hwnd, rect):
    """Publish a premultiplied top-down DIB. Never fade the whole window."""
    x, y, width, height = rect
    # BITMAPINFOHEADER: size, width, signed height, packed planes + bpp, BI_RGB.
    header = (C.c_int32 * 10)(40, width, -height, 1 | (32 << 16))
    bits = P()
    dc = _required(_dc(None))
    bitmap = previous = None
    try:
        bitmap = _required(_dib(dc, C.byref(header), 0, C.byref(bits), None, 0))
        previous = _required(_select(dc, bitmap))
        yield _required(bits.value)
        blend = (C.c_ubyte * 4)(0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
        _required(_update(hwnd, None, W.POINT(x, y), W.SIZE(width, height), dc,
                          W.POINT(), 0, blend, 2))  # ULW_ALPHA
    finally:
        if previous:
            _select(dc, previous)
        if bitmap:
            _delete(bitmap)
        _delete_dc(dc)


def choose(hwnd, point, look):
    menu = _required(_menu())
    try:
        for item, label, key in [(1, '打开主窗口', None), (0, None, None),
                                 (2, '始终置顶', 'speedTopmost'), (3, '贴边自动收起', 'speedDock'),
                                 (4, '重置位置', None), (0, None, None), (5, '隐藏悬浮窗', None)]:
            flags = 0x800 if not item else (8 if key and look[key] else 0)
            _required(_append(menu, flags, item, label))
        # Only an explicit right-click requests a foreground menu. Cancellation
        # (including an outside click) returns zero and never changes preferences.
        _foreground(hwnd)
        return _popup(menu, 0x182, *point, 0, hwnd, None)  # RETURNCMD | NONOTIFY | RIGHTBUTTON
    finally:
        _destroy_menu(menu)
        _post(hwnd, 0, 0, 0)
