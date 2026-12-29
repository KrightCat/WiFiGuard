"""Tk child window for WiFiGuard's local WebView2 document (Windows x64).

Slots/IIDs are from Microsoft.Web.WebView2 1.0.3485.44 WebView2.h.
All COM work stays on the Tk STA. The page gets JSON messages, never a
Python object, a local server, or a general-purpose script execution API.
"""
from collections import deque
from base64 import b64encode
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
from pathlib import Path
import re
import time
from uuid import UUID


_P = C.c_void_p
_I = C.c_int32
_S = C.c_wchar_p
_HR = C.c_long
_ole = C.WinDLL('ole32')
_ole.CoInitializeEx.argtypes = [_P, _I]
_ole.CoInitializeEx.restype = _HR
_ole.CoUninitialize.argtypes = []
_ole.CoUninitialize.restype = None
_ole.CoTaskMemFree.argtypes = [_P]
_ole.CoTaskMemFree.restype = None
_rect = C.WinDLL('user32').GetClientRect
_rect.argtypes = [W.HWND, C.POINTER(W.RECT)]
_rect.restype = W.BOOL
# NuGet Microsoft.Web.WebView2 1.0.3485.44, build/native/x64/WebView2Loader.dll.
# Redistribute vendor/LICENSE.txt and vendor/NOTICE.txt alongside this loader.
_DLL_SHA256 = '4cd3ffd5f52122432b6537b360c2317f96650928c927bb3caa59d5807da573a9'


def _check(hr, name):
    if hr < 0:
        raise OSError(f'{name} (0x{hr & 0xffffffff:08X})')


def _call(obj, slot, types=(), *args):
    vtable = C.cast(obj, C.POINTER(C.POINTER(_P))).contents
    function = C.WINFUNCTYPE(_HR, _P, *types)(vtable[slot])
    hr = function(obj, *args)
    _check(hr, f'WebView2 #{slot}')
    return hr


def _get(obj, slot):
    result = _P()
    _call(obj, slot, [_P], C.byref(result))
    if not result.value:
        raise RuntimeError(f'WebView2 #{slot} 未返回对象')
    return result.value


def _text(obj, slot):
    ptr = _get(obj, slot)
    try:
        return C.wstring_at(ptr)
    finally:
        _ole.CoTaskMemFree(ptr)


def _extended_options(obj, iid, slots):
    more = _P()
    raw = UUID(iid).bytes_le
    try:
        _call(obj, 0, [_P, _P], raw, C.byref(more))
    except OSError:
        return  # Older Evergreen releases lack some optional settings.
    try:
        for slot in slots:
            _call(more, slot, [_I], 0)
    finally:
        _call(more, 2)


class _Color(C.Structure):
    # COREWEBVIEW2_COLOR is passed by value to the setter and by pointer to the getter.
    _fields_ = [(name, C.c_ubyte) for name in ('A', 'R', 'G', 'B')]


def _transparent_background(controller):
    """Return true only after Controller2 confirms the transparent default."""
    controller2 = _P()
    iid = UUID('c979903e-d4ca-4228-92eb-47ee3fa96eab').bytes_le
    try:
        _call(controller, 0, [_P, _P], iid, C.byref(controller2))
        if not controller2.value:
            return False
        _call(controller2, 27, [_Color], _Color())
        result = _Color(255, 255, 255, 255)
        _call(controller2, 26, [C.POINTER(_Color)], C.byref(result))
        return result.A == 0
    except OSError:
        # A runtime without Controller2 can still present the built-in wall.
        return False
    finally:
        if controller2.value:
            _call(controller2, 2)


# A native callback may outlive the host while creation or shutdown is pending.
# Keep the COM object and its bound Python method alive until final Release.
_live = {}
_unknown = UUID('00000000-0000-0000-c000-000000000046').bytes_le


@C.WINFUNCTYPE(_HR, _P, _P, C.POINTER(_P))
def _query(this, iid, out):
    callback = _live[this]
    if C.string_at(iid, 16) in (_unknown, callback.iid):
        out[0] = this
        callback.references += 1
        return 0
    out[0] = None
    return -2147467262  # E_NOINTERFACE


@C.WINFUNCTYPE(C.c_ulong, _P)
def _retain(this):
    callback = _live[this]
    callback.references += 1
    return callback.references


@C.WINFUNCTYPE(C.c_ulong, _P)
def _drop(this):
    callback = _live[this]
    callback.references -= 1
    if callback.references == 0:
        del _live[this]
    return callback.references


def _dispatch(this, sender, arg):
    callback = _live[this]
    if not callback.host.closed:
        try:
            callback.method(sender, arg)
        except Exception as exc:
            callback.host._failure(exc)
    return 0


_event = C.WINFUNCTYPE(_HR, _P, _P, _P)(_dispatch)
_complete = C.WINFUNCTYPE(_HR, _P, _HR, _P)(_dispatch)


class _Handler:
    def __init__(self, host, iid, method, completion=False):
        self.host, self.iid, self.method = host, UUID(iid).bytes_le, method
        self.references = 1
        functions = (_query, _retain, _drop, _complete if completion else _event)
        self.table = (_P * 4)(*(C.cast(fn, _P) for fn in functions))
        self.pointer = _P(C.addressof(self.table))
        self.address = C.addressof(self.pointer)
        _live[self.address] = self

    def __enter__(self):
        return self.address

    def __exit__(self, *_):
        _drop(self.address)


class WebHost:
    """Embed in a tk.Frame. Construct, send and close on the Tk thread."""

    def __init__(self, parent, html, on_message, on_error, data_dir, *, transparent=False):
        self.parent = parent
        self._want_transparency = bool(transparent)
        self.transparent = False
        self._top = parent.winfo_toplevel()
        self._move_binding = None
        self.html = html
        self.document = 'data:text/html;charset=utf-8;base64,' + b64encode(html.encode('utf-8')).decode('ascii')
        self.on_message, self.on_error = on_message, on_error
        self.controller = self.web = self.timer = None
        self.closed = self.ready = self.initial_navigation = False
        self.error = None
        self.inbox = deque()
        self.outbox = deque(maxlen=64)
        self.bindings = []
        self.sta = False
        self.deadline = time.monotonic() + 25
        self.hwnd = parent.winfo_id()
        # A withdrawn root already hides its children. Let the first document
        # use the requested viewport, then follow subsequent tray/map events.
        self.visible = True
        # A withdrawn startup frame has a real client size of 1×1 until first
        # mapped. Lay out the page using the requested window size in the meantime.
        dimensions = re.match(r'(\d+)x(\d+)', parent.winfo_toplevel().geometry())
        self.initial_size = tuple(map(int, dimensions.groups())) if dimensions else (0, 0)
        if min(self.initial_size) <= 1:
            self.initial_size = (1120, 720)
        try:
            self._start(Path(data_dir).resolve())
        except Exception as exc:
            self._failure(exc)
        self.timer = parent.after(10, self._pump)

    def _start(self, folder):
        if C.sizeof(_P) != 8:
            raise RuntimeError('请用 64 位 Python 启动玻璃界面')
        path = Path(__file__).resolve().parent / 'vendor' / 'WebView2Loader.dll'
        if hashlib.sha256(path.read_bytes()).hexdigest() != _DLL_SHA256:
            raise RuntimeError('WebView2 加载器与当前版本不匹配')
        folder.mkdir(parents=True, exist_ok=True)
        self.loader = C.WinDLL(str(path))
        create = self.loader.CreateCoreWebView2EnvironmentWithOptions
        create.argtypes, create.restype = [_S, _S, _P, _P], _HR
        _check(_ole.CoInitializeEx(None, 2), '初始化 COM')
        self.sta = True
        for event, fn in [('<Configure>', self._resize), ('<Destroy>', self._destroy),
                          ('<Map>', lambda _: self.set_visible(True)),
                          ('<Unmap>', lambda _: self.set_visible(False))]:
            self.bindings.append((event, self.parent.bind(event, fn, add='+')))
        self.set_location_sensitive(self._want_transparency)
        with _Handler(self, '4e8a3389-c9d8-4bd2-b6b5-124fee6cc14d', self._environment, True) as h:
            _check(create(None, str(folder), None, h), '初始化 WebView2')

    def _environment(self, hr, env):
        _check(hr, '载入 WebView2 Runtime')
        if not env:
            raise RuntimeError('WebView2 环境不可用')
        with _Handler(self, '6c4819f3-c9b7-4260-8127-c9f5bde7f68c', self._created, True) as h:
            _call(env, 3, [W.HWND, _P], self.hwnd, h)

    def _created(self, hr, controller):
        _check(hr, '创建 WebView2 界面')
        if not controller:
            raise RuntimeError('WebView2 控制器不可用')
        _call(controller, 1)  # Borrowed controller, retain until close().
        self.controller = controller
        self.transparent = self._want_transparency and _transparent_background(controller)
        self.web = _get(controller, 25)
        _extended_options(controller, '97d418d5-a426-4e49-a151-e1a10f327d9e', [37])  # external drop
        settings = _get(self.web, 3)
        try:
            # Script dialogs, status, devtools, context menu, host objects, zoom, error page.
            for slot in (8, 10, 12, 14, 16, 18, 20):
                _call(settings, slot, [_I], 0)
            # Keyboard shortcuts, password saving, autofill, pinch zoom, swipe.
            _extended_options(settings, '11cb3acd-9bc8-43b8-83bf-f40753714f87', [24, 26, 28, 30, 32])
        finally:
            _call(settings, 2)

        self._listen(7, '9adbe429-f36d-432b-9ddc-f8881fbd76e3', self._navigation)
        self._listen(15, 'd33a35bf-1c49-4f98-93ab-006e0533fe1c', self._loaded)
        self._listen(17, '9adbe429-f36d-432b-9ddc-f8881fbd76e3', lambda _, a: _call(a, 8, [_I], 1))
        self._listen(23, '15e1c6a3-c72a-4df3-91d7-d097fbec6bfd', lambda _, a: _call(a, 7, [_I], 2))
        self._listen(25, '79e0aea4-990b-42d9-aa1d-0fcc2e5bc7f1', self._process_failed)
        self._listen(34, '57213f19-00e6-49fa-8e07-898ea01ecbd2', self._message)
        self._listen(44, 'd4c185fe-c81c-4989-97af-2d3fa7ab5651', lambda _, a: _call(a, 6, [_I], 1))
        self._resize()
        _call(controller, 4, [_I], self.visible)
        _call(self.web, 6, [_S], self.html)
        self.html = ''

    def _listen(self, slot, iid, func):
        token = C.c_int64()
        with _Handler(self, iid, func) as h:
            _call(self.web, slot, [_P, _P], h, C.byref(token))

    def _navigation(self, _, args):
        # NavigateToString reports the encoded HTML while starting, then about:blank.
        if self.initial_navigation or _text(args, 3) not in ('about:blank', self.document):
            _call(args, 8, [_I], 1)
        else:
            self.initial_navigation = True
            self.document = ''

    def _loaded(self, _, args):
        if not self.ready:
            success = _I()
            _call(args, 3, [_P], C.byref(success))
            if not success.value:
                raise RuntimeError('无法加载内置界面')
            self.ready = True

    def _process_failed(self, _, args):
        kind = _I()
        _call(args, 3, [_P], C.byref(kind))
        if kind.value in (0, 1):
            raise RuntimeError('WebView2 界面进程已退出')

    def _message(self, _, args):
        if not self.initial_navigation or _text(args, 3) != 'about:blank':
            return
        raw = _text(args, 4)
        if len(raw) > 262144:
            return
        message = json.loads(raw)
        if isinstance(message, dict):
            self.inbox.append(message)

    def _resize(self, event=None):
        if self.closed or not self.controller:
            return
        rect = W.RECT()
        if _rect(self.hwnd, C.byref(rect)):
            if rect.right <= 1 or rect.bottom <= 1:
                rect.right, rect.bottom = self.initial_size
            else:
                self.initial_size = (rect.right, rect.bottom)
            try:
                _call(self.controller, 6, [W.RECT], rect)
                _call(self.controller, 23)
            except OSError as exc:
                self._failure(exc)

    def set_location_sensitive(self, enabled=True):
        """Notify WebView2 of top-level moves, including moves with no resize."""
        if self._move_binding and not enabled:
            self._top.unbind('<Configure>', self._move_binding)
            self._move_binding = None
        elif enabled and not self.closed and not self._move_binding and self._top is not self.parent:
            self._move_binding = self._top.bind('<Configure>', self._window_moved, add='+')

    def _window_moved(self, event):
        if event.widget is self._top and self.controller and not self.closed and self.visible:
            try:
                _call(self.controller, 23)  # NotifyParentWindowPositionChanged
            except OSError as exc:
                self._failure(exc)

    def focus(self):
        if not self.closed and self.visible and self.controller:
            try:
                _call(self.controller, 12, [_I], 0)  # MoveFocus(PROGRAMMATIC)
            except OSError:
                pass

    def set_visible(self, visible):
        # WebView2 cannot infer when its parent has been hidden in the tray.
        self.visible = bool(visible)
        if self.closed or not self.controller:
            return
        try:
            if visible:
                self._resize()
            _call(self.controller, 4, [_I], self.visible)
        except OSError as exc:
            self._failure(exc)

    def send(self, message):
        if self.closed or self.error:
            return False
        raw = json.dumps(message, ensure_ascii=True, allow_nan=False, separators=(',', ':'))
        if not self.ready or self.outbox:
            self.outbox.append(raw)
            return True
        return self._post(raw)

    def _post(self, raw):
        try:
            _call(self.web, 32, [_S], raw)
            return True
        except OSError as exc:
            self._failure(exc)
            return False

    def _failure(self, exc):
        self.error = str(exc) or type(exc).__name__

    def _pump(self):
        """Never run a Tk command, close the browser or enter a modal loop inside COM."""
        self.timer = None
        if self.closed:
            return
        if not self.ready and not self.error and time.monotonic() >= self.deadline:
            self._failure('WebView2 启动超时')
        if self.error:
            self.close()
            self.on_error(self.error)
            return
        try:
            while self.ready and self.outbox:
                if not self._post(self.outbox.popleft()):
                    break
            for _ in range(min(len(self.inbox), 64)):
                if self.closed:
                    break
                self.on_message(self.inbox.popleft())
        finally:
            if not self.closed:
                self.timer = self.parent.after(25, self._pump)

    def _destroy(self, event):
        if event.widget is self.parent:
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.set_location_sensitive(False)
        self.transparent = False
        if self.timer:
            self.parent.after_cancel(self.timer)
            self.timer = None
        for event, handle in self.bindings:
            self.parent.unbind(event, handle)
        self.bindings.clear()
        self.inbox.clear()
        self.outbox.clear()
        if self.controller:
            try:
                _call(self.controller, 24)
            except OSError:
                pass  # The browser may already have exited.
        for obj in (self.web, self.controller):
            if obj:
                _call(obj, 2)
        self.web = self.controller = None
        if self.sta:
            _ole.CoUninitialize()
            self.sta = False
