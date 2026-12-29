"""界面单实例，与修改网络时的引擎互斥锁独立。"""
import ctypes as C
from ctypes import wintypes as W
import hashlib
from pathlib import Path
import time

from winwifi import bind


def activation_token(root):
    try:
        value = (Path(root)/'runtime'/'show-window.request').read_text(encoding='ascii')
        return value if value.isdecimal() else None
    except (OSError, UnicodeError):
        return None


class GuiInstance:
    def __init__(self, root):
        self.root = Path(root).resolve()
        digest = hashlib.sha256(str(self.root).casefold().encode('utf-8')).hexdigest()[:24]
        self.name = 'Local\\WiFiGuard-UI-' + digest
        self.handle = None
        kernel = C.WinDLL('kernel32.dll', use_last_error=True)
        self.create = bind(kernel, 'CreateMutexW', [C.c_void_p, W.BOOL, W.LPCWSTR], C.c_void_p)
        self.close_handle = bind(kernel, 'CloseHandle', [C.c_void_p], W.BOOL)

    def acquire(self, wait_seconds=0):
        if self.handle:
            return True
        deadline = time.monotonic()+wait_seconds
        while True:
            C.set_last_error(0)
            handle = self.create(None, False, self.name)
            error = C.get_last_error()
            if handle and error != 183:
                self.handle = handle
                return True
            if handle:
                self.close_handle(handle)
            elif error != 5:
                raise C.WinError(error)
            # 普通权限打开已由管理员持有的对象可能被拒绝，同样不启动第二个界面。
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)

    def request_show(self):
        try:
            folder = self.root/'runtime'
            folder.mkdir(parents=True, exist_ok=True)
            (folder/'show-window.request').write_text(str(time.time_ns()), encoding='ascii')
        except OSError:
            pass

    def close(self):
        if self.handle:
            self.close_handle(self.handle)
            self.handle = None
