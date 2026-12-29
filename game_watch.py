"""Opt-in game protection. Only enumerate Windows process names while monitoring."""
import ctypes as C
from ctypes import wintypes as W
from functools import cache
import threading


class ProcessEntry(C.Structure):
    _fields_ = [('size', W.DWORD), ('usage', W.DWORD), ('pid', W.DWORD),
                ('heap', C.c_size_t), ('module', W.DWORD), ('threads', W.DWORD),
                ('parent', W.DWORD), ('priority', W.LONG), ('flags', W.DWORD),
                ('name', W.WCHAR * 260)]


@cache
def _process_api():
    kernel = C.WinDLL('kernel32', use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes, snapshot.restype = [W.DWORD, W.DWORD], W.HANDLE
    first, advance = kernel.Process32FirstW, kernel.Process32NextW
    for fn in (first, advance):
        fn.argtypes, fn.restype = [W.HANDLE, C.POINTER(ProcessEntry)], W.BOOL
    close = kernel.CloseHandle
    close.argtypes, close.restype = [W.HANDLE], W.BOOL
    return snapshot, first, advance, close


def game_running(processes=()):
    """TH32CS_SNAPPROCESS needs no access to the game or its memory."""
    names = {name.casefold(): name[:-4] for name in processes}
    if not names:
        return ''
    snapshot, first, advance, close = _process_api()
    handle = snapshot(2, 0)
    if handle == C.c_void_p(-1).value:
        raise C.WinError(C.get_last_error())
    try:
        entry = ProcessEntry()
        entry.size = C.sizeof(entry)
        if not first(handle, C.byref(entry)):
            raise C.WinError(C.get_last_error())
        while True:
            name = names.get(entry.name.casefold())
            if name:
                return name
            if not advance(handle, C.byref(entry)):
                error = C.get_last_error()
                if error != 18:  # ERROR_NO_MORE_FILES
                    raise C.WinError(error)
                return ''
    finally:
        close(handle)


class GameWatch:
    """One watcher per monitor session, independent of Wi-Fi or USB changes."""
    interval = 1.0

    def __init__(self, control, emit, stop):
        self.control, self.emit, self.stop = control, emit, stop
        self.closed = threading.Event()
        self.thread = None
        self.missing = 0
        self.failed = False

    def start(self, read):
        if not read or self.thread is not None:
            return
        self.poll(read)  # A monitor started mid-game must not scan even once.
        self.thread = threading.Thread(target=self.run, args=(read,), name='game-watch', daemon=True)
        self.thread.start()

    def run(self, read):
        while not self.closed.wait(self.interval) and not self.stop.is_set():
            self.poll(read)

    def poll(self, read):
        try:
            detected = read()
            name = '游戏' if detected is True else detected or ''
            active = bool(name)
        except OSError as exc:
            self.missing = 0
            if not self.failed:
                self.emit('log', f'暂时无法检查游戏进程，保留当前保护状态并重试。{exc}')
            self.failed = True
            return
        self.failed = False
        if self.closed.is_set() or self.stop.is_set():
            return
        self.missing = 0 if active else min(self.missing + 1, 2)
        if not active and self.missing < 2:
            return
        with self.control.lock:
            previous = self.control.game_name
            self.control.game_name = name
            changed = self.control.protect_game(active)
        if changed:
            self.emit('game_pause', active)
            self.emit('proposal_invalid', None)
            self.emit('log', f'检测到 {name}，暂停常规评测。备用卡按排名预连，失败后至少等 3 秒试下一名，整轮无可用网络则等 25 秒重试。就绪后停止轮换，掉线或接管后重新准备。主网断开优先使用就绪的备用网，再找其他 Wi-Fi 和已设置的手机热点。'
                      if active else f'{previous} 已退出，按当前模式重新检查网络，继续遵守 USB 共享和热点保护。')
        elif active and name != previous:
            # Another protected game remains open. Do not interrupt a repair.
            self.emit('game_name', name)

    def close(self):
        self.closed.set()
        if self.thread and self.thread.is_alive():
            self.thread.join()
        # No restart, reconnect, or "game exited" notification on user stop.
        with self.control.lock:
            self.control.game_name = ''
            changed = self.control.protect_game(False)
        if changed:
            self.emit('game_pause', False)
