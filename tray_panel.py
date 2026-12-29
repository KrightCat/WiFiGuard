"""Small reusable Windows tool window for the notification-area menu."""
import ctypes as C
from ctypes import wintypes as W
import time
import tkinter as tk

from glass_page import tray_page
from webview_host import WebHost
import window_chrome as win

WIDTH, HEIGHT = 338, 420
_monitor_at = win.bind(win.U,'MonitorFromPoint',win.P,W.POINT,W.DWORD)
_activate = win.bind(win.U,'SetForegroundWindow',W.BOOL,W.HWND)
_front = win.bind(win.U,'GetForegroundWindow',W.HWND)


def placement(x,y,area):
    # Virtual screen coordinates can be negative. Leave space for the cursor,
    # keep the window inside the work area regardless of the taskbar edge.
    gap = 8
    left,top,right,bottom = area
    width = min(WIDTH,right-left-2*gap)
    height = min(HEIGHT,bottom-top-2*gap)
    if width<250 or height<310:
        raise ValueError('工作区过小')
    px = x-width+20 if x-width>=left else x-20
    py = y-height-gap if y-height-gap>=top else y+gap
    return (max(left+gap,min(px,right-gap-width)),
            max(top+gap,min(py,bottom-gap-height)),width,height)


def popup_rect(x,y):
    screen = win.Screen(size=C.sizeof(win.Screen))
    if not win._screen(_monitor_at(W.POINT(x,y),2),C.byref(screen)):
        raise OSError('无法读取托盘所在屏幕')
    r=screen.work
    return placement(x,y,(r.left,r.top,r.right,r.bottom))


class TrayPanel:
    def __init__(self, root, profile, on_ready, on_click, on_error, *, test_script=''):
        self.ready = self.visible = self.closed = False
        self._watch = self.host = self.chrome = None
        self._ready, self._click, self._error = on_ready,on_click,on_error
        self.top = top = tk.Toplevel(root)
        top.withdraw()
        try:
            top.title('WiFiGuard 快捷面板')
            top.overrideredirect(True)
            top.attributes('-toolwindow',True)
            top.configure(bg='#000000')
            top.geometry(f'{WIDTH}x{HEIGHT}')
            top.protocol('WM_DELETE_WINDOW',self.hide)
            frame=tk.Frame(top,bg='#000000',borderwidth=0)
            frame.pack(fill='both',expand=True)
            top.update_idletasks()
            self.chrome=win.WindowChrome(top)
            self.hwnd=self.chrome.hwnd
            if not self.chrome.integrated:
                raise OSError('托盘窗口不可用')
            self.host=WebHost(frame,tray_page(test_script),self.receive,self._error,profile,
                              transparent=True)
            self._watch=top.after(15000,lambda: self._error('等待托盘页面超时'))
        except Exception:
            self.close()
            raise

    def receive(self,data):
        if self.closed:
            return
        action=data.get('action')
        if action=='ready' and not self.ready:
            self.ready=True
            self._cancel_timer()
            self.host.set_visible(False)
            self._ready()
        elif self.visible and isinstance(action,str):
            self._click(action,data.get('epoch'))

    def update(self,data):
        if self.closed or not self.ready:
            return
        self.chrome.apply(data['backdrop'],data['dark'],self.host.transparent,data['frost'])
        state=dict(data,backdrop=self.chrome.mode)
        self.host.send(dict(type='state',state=state))

    def show(self,x,y,data):
        left,top,width,height=popup_rect(x,y)
        self._cancel_timer()
        self.top.geometry(f'{width}x{height}+{left}+{top}')
        self.host.set_visible(True)
        self.update(data)
        self.top.deiconify()
        self.top.update_idletasks()
        if not win._reframe(self.hwnd,-1,left,top,width,height,0x0040):
            raise OSError('无法显示托盘面板')
        self.visible=True
        _activate(self.hwnd)
        self.host.focus()
        self._opened=time.monotonic()
        self._watch=self.top.after(100,self._watch_focus)

    def _watch_focus(self):
        self._watch=None
        if self.closed or not self.visible:
            return
        front=_front()
        if front and win._ancestor(front,2)==self.hwnd:
            self._opened=0
        elif time.monotonic()-self._opened>.35:
            self.hide()
            return
        self._watch=self.top.after(80,self._watch_focus)

    def _cancel_timer(self):
        if self._watch is not None:
            self.top.after_cancel(self._watch)
            self._watch=None

    def hide(self):
        if self.closed or not self.visible:
            return
        self.visible=False
        self._cancel_timer()
        self.top.withdraw()
        self.host.set_visible(False)

    def close(self):
        if self.closed:
            return
        self.closed=True
        self.visible=False
        self._cancel_timer()
        if self.host:
            self.host.close()
        if self.chrome:
            self.chrome.close()
        self.top.destroy()
