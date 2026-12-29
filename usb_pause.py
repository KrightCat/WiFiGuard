"""Pause only the active monitoring session while phone tethering is present."""
from threading import Lock
from time import monotonic


def usb_reason(native):
    read = getattr(native, 'phone_usb', None)
    if not read:
        return ''
    try:
        name = read()
    except (OSError, RuntimeError):
        return '暂时无法确认手机 USB 共享状态'
    return f'手机 USB 共享已连接 · {name}' if name else ''


def restore_initial(engine):
    journal = getattr(engine, 'initial_journal', None)
    if journal is not None:
        engine.initial_journal = None
        journal.restore()


def wait_for_usb(engine, native, reason):
    """Cancel stale recommendations, then poll only local USB state until unplug."""
    restore_initial(engine)
    engine.control.cancel_pending()
    engine.emit('proposal_invalid', None)
    engine.emit('candidate', None)
    announced, clear = '', 0
    while not engine.stop.is_set():
        if reason:
            clear = 0
            if reason != announced:
                announced = reason
                engine.emit('usb_pause', reason)
                engine.status('已暂停监控 · ' + reason)
                engine.log(reason + '，暂停 Wi-Fi 监控、比较与自动切换。')
        else:
            clear += 1
            if clear >= 2:
                engine.emit('usb_pause', '')
                engine.log('未检测到手机 USB 共享，按原模式重新检查网卡。')
                engine.status('正在恢复 Wi-Fi 监控…')
                break
        if engine.stop.wait(1):
            break
        reason = usb_reason(native)


class UsbStop:
    """One shared, latched stop condition for both monitor and scout threads."""
    interval = 0.5

    def __init__(self, stop, native, control=None):
        self.outer, self.native = stop, native
        self.control = control
        self.lock = Lock()
        self.next_check = monotonic() + self.interval
        self.reason = ''

    def is_set(self):
        if self.outer.is_set() or self.reason or (self.control and self.control.priority_request):
            return True
        with self.lock:
            if not self.reason and monotonic() >= self.next_check:
                self.reason = usb_reason(self.native)
                self.next_check = monotonic() + self.interval
        return bool(self.reason) or self.outer.is_set()

    def wait(self, seconds):
        end = monotonic() + seconds
        game_epoch = getattr(self.control, 'game_epoch', 0)
        while not self.is_set():
            # Interrupt long idle/retry sleeps without cancelling the monitor session.
            if getattr(self.control, 'game_epoch', 0) != game_epoch:
                return False
            remaining = end - monotonic()
            if remaining <= 0:
                return False
            if self.outer.wait(min(self.interval, remaining)):
                break
        return True
