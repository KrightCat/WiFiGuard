"""Native client frame for the one existing Tk toplevel. No global hooks."""
import ctypes as C
from ctypes import wintypes as W
import sys
import winreg

U = C.WinDLL('user32', use_last_error=True)
D = C.WinDLL('dwmapi')
CC = C.WinDLL('comctl32')
G = C.WinDLL('gdi32')
P = C.c_void_p
LONG_PTR = C.c_ssize_t
UINT_PTR = C.c_size_t
PROC = C.WINFUNCTYPE(LONG_PTR, W.HWND, W.UINT, UINT_PTR, LONG_PTR, UINT_PTR, UINT_PTR)


def bind(dll, name, ret, *args):
    fn = getattr(dll, name)
    fn.argtypes = args
    fn.restype = ret
    return fn


class Margins(C.Structure):
    _fields_ = [(key, C.c_int) for key in ('left','right','top','bottom')]


class Blur(C.Structure):
    _fields_ = [('flags', W.DWORD), ('enable', W.BOOL), ('region', P), ('transition', W.BOOL)]


class Screen(C.Structure):
    _fields_ = [('size', W.DWORD), ('bounds', W.RECT), ('work', W.RECT), ('flags', W.DWORD)]


class Limits(C.Structure):
    _fields_ = [(name,W.POINT) for name in ('reserved','size','pos','minimum','maximum')]


_ancestor = bind(U,'GetAncestor',W.HWND,W.HWND,W.UINT)
_window = bind(U,'IsWindow',W.BOOL,W.HWND)
_zoomed = bind(U,'IsZoomed',W.BOOL,W.HWND)
_iconic = bind(U,'IsIconic',W.BOOL,W.HWND)
_post = bind(U,'PostMessageW',W.BOOL,W.HWND,W.UINT,UINT_PTR,LONG_PTR)
_release = bind(U,'ReleaseCapture',W.BOOL)
_pressed = bind(U,'GetAsyncKeyState',C.c_short,C.c_int)
_cursor = bind(U,'GetCursorPos',W.BOOL,C.POINTER(W.POINT))
_at = bind(U,'WindowFromPoint',W.HWND,W.POINT)
_reframe = bind(U,'SetWindowPos',W.BOOL,W.HWND,W.HWND,C.c_int,C.c_int,C.c_int,C.c_int,W.UINT)
_monitor = bind(U,'MonitorFromWindow',P,W.HWND,W.DWORD)
_screen = bind(U,'GetMonitorInfoW',W.BOOL,P,C.POINTER(Screen))
_extend = bind(D,'DwmExtendFrameIntoClientArea',C.c_long,W.HWND,C.POINTER(Margins))
_attr = bind(D,'DwmSetWindowAttribute',C.c_long,W.HWND,W.DWORD,P,W.DWORD)
_blur = bind(D,'DwmEnableBlurBehindWindow',C.c_long,W.HWND,C.POINTER(Blur))
_region = bind(G,'CreateRectRgn',P,C.c_int,C.c_int,C.c_int,C.c_int)
_free = bind(G,'DeleteObject',W.BOOL,P)
_subclass = bind(CC,'SetWindowSubclass',W.BOOL,W.HWND,PROC,UINT_PTR,UINT_PTR)
_remove = bind(CC,'RemoveWindowSubclass',W.BOOL,W.HWND,PROC,UINT_PTR)
_default = bind(CC,'DefSubclassProc',LONG_PTR,W.HWND,W.UINT,UINT_PTR,LONG_PTR)
_param = bind(U,'SystemParametersInfoW',W.BOOL,W.UINT,W.UINT,P,W.UINT)


def system_allows_glass():
    high = (C.c_size_t * 3)()
    size = 8 + C.sizeof(P)
    C.cast(high, C.POINTER(W.DWORD))[0] = size
    if _param(0x42, size, high, 0) and C.cast(high,C.POINTER(W.DWORD))[1] & 1:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
            return bool(winreg.QueryValueEx(key,'EnableTransparency')[0])
    except OSError:
        return True


def work_area(hwnd):
    screen = Screen(size=C.sizeof(Screen))
    if not _screen(_monitor(hwnd,2),C.byref(screen)):
        return None
    return screen


class WindowChrome:
    def __init__(self, root):
        self.root = root
        self.hwnd = _ancestor(root.winfo_id(),2)
        self._proc = PROC(self._frame_message)
        self.integrated = False
        self.mode = 'wall'
        self.request = None
        self.refresh = True
        self._key = id(self)
        if self.hwnd and self.hwnd != root.winfo_id() and _subclass(self.hwnd,self._proc,self._key,0):
            self.integrated = True
            # Re-evaluate non-client metrics. Preserve WS_CAPTION, WS_SYSMENU,
            # thick frame, taskbar identity and Windows keyboard commands.
            if not self.reframe():
                self.close()

    def reframe(self):
        return _reframe(self.hwnd,None,0,0,0,0,0x0037) # FRAMECHANGED | NO* move,size,z-order,activate

    def _frame_message(self, hwnd, msg, wp, lp, key, data):
        # Only native calculations here: WM_SIZE is still forwarded to Tk.
        if msg == 0x83: # WM_NCCALCSIZE: use the entire proposed rectangle
            return 0
        if msg == 0x84: # Do not expose invisible non-client caption buttons.
            return 1
        if msg == 0x24 and lp: # WM_GETMINMAXINFO: cover the monitor's work area.
            result = _default(hwnd,msg,wp,lp)
            screen = work_area(hwnd)
            if screen:
                work,bounds = screen.work,screen.bounds
                info = Limits.from_address(lp)
                info.pos = W.POINT(work.left-bounds.left,work.top-bounds.top)
                info.size = W.POINT(work.right-work.left,work.bottom-work.top)
            return result
        if msg in (0x31E,0x31A,0x1A): # DWM composition / theme / system preference
            self.refresh = True
        if msg == 0x82:
            _remove(hwnd,self._proc,self._key)
            self.integrated = False
        return _default(hwnd,msg,wp,lp)

    def _set(self, attr, value):
        opt = C.c_uint32(value)
        return _attr(self.hwnd,attr,C.byref(opt),4) >= 0

    def _clear(self, on):
        if not on:
            return _blur(self.hwnd,C.byref(Blur(1,0,None,0))) >= 0
        # Empty blur region preserves per-pixel alpha supplied by WebView2.
        region = _region(0,0,-1,-1)
        if not region:
            return False
        try:
            return _blur(self.hwnd,C.byref(Blur(3,1,region,0))) >= 0
        finally:
            _free(region)

    def apply(self, requested, dark, transparent, frost=50):
        if not self.integrated:
            self.mode = 'wall'
            return
        # Windows acrylic has a fixed minimum blur even at 1%. Use a clear
        # surface with variable tint in the bottom tenth of the slider.
        if requested=='acrylic' and frost<=10:
            requested='clear'
        key = (requested, bool(dark), bool(transparent))
        if not self.refresh and key==self.request:
            return
        self.request = key
        self.refresh = False
        self._set(20, int(dark))
        self._set(33,2)  # Windows 11 round corners, no fake outer matte.
        self._set(34,0xfffffffe)
        self._set(38,1)
        if self.mode == 'clear':
            self._clear(False)
        self.mode = 'wall'
        # Extending the non-client frame over a transparent client also
        # composites the native caption glyphs under our own controls.
        _extend(self.hwnd,C.byref(Margins()))
        if transparent and requested in ('clear','acrylic') and system_allows_glass():
            if requested=='acrylic' and sys.getwindowsversion().build>=22621 and self._set(38,3):
                self.mode = 'acrylic'
            elif self._clear(True):
                self.mode = 'clear'
        self.refresh = False

    def state(self):
        return dict(integrated=self.integrated, maximized=bool(self.integrated and _zoomed(self.hwnd)),
                    backdrop=self.mode)

    def operate(self, op, edge=None):
        if not self.integrated or not _window(self.hwnd):
            return
        if op=='minimize':
            self.root.iconify()
        elif op=='maximize':
            self.root.state('normal' if _zoomed(self.hwnd) else 'zoomed')
        elif op in ('drag','resize'):
            if op=='resize' and (_zoomed(self.hwnd) or type(edge) is not int or not 1<=edge<=8):
                return
            point = W.POINT()
            if (not (_pressed(1)&0x8000) or not _cursor(C.byref(point))
                    or _ancestor(_at(point),2)!=self.hwnd):
                return
            _release()
            coords = (point.x&65535) | ((point.y&65535)<<16)
            _post(self.hwnd,0x112,0xf012 if op=='drag' else 0xf000+edge,coords)

    def close(self):
        if self.integrated and _window(self.hwnd):
            if self.mode=='clear':
                self._clear(False)
            self._set(38,1)
            self._set(34,0xffffffff)
            _extend(self.hwnd,C.byref(Margins()))
            _remove(self.hwnd,self._proc,self._key)
            self.integrated = False
            self.reframe()
