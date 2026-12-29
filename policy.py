"""运行中的模式/勾选范围/切换确认。所有状态在锁内更新。"""
from dataclasses import dataclass
import threading
import time
import uuid
from radio import RadioHistory


@dataclass(frozen=True)
class Scope:
    mode: str
    selected: tuple[str, ...]
    generation: int
    review_all: bool = False
    preselect: bool = False


@dataclass(frozen=True)
class Proposal:
    token: str
    ssid: str
    primary_ssid: str
    generation: int
    expires_at: float
    metrics: dict
    mode: str = "fast"


class ModeControl:
    def __init__(self, mode="stable", selected=()):
        self.lock = threading.RLock()
        self.scout_lock = threading.Lock()
        self.radio = RadioHistory()
        self.preselect = False
        self.wake = threading.Event()
        self.mode, self.selected, self.generation = mode, tuple(sorted(set(selected))), 0
        self.compare_requested = False
        self.priority_request = None
        self.review_generation = -1
        self.pending = None
        self.approved = None
        self.hotspot_active = False
        self.recovering = False
        self.game_active = False
        self.game_name = ''
        self.game_epoch = 0
        self.scout_held = False

    @property
    def scout_blocked(self):
        return self.game_active or self.scout_held

    def hold_scout(self, held):
        # The game watcher can release game_active before the primary has recovered.
        with self.lock:
            if self.scout_held != held:
                self.scout_held = held
                if not held:
                    self.cancel_pending()

    def protect_game(self, active):
        with self.lock:
            if self.game_active == active:
                return False
            self.game_active = active
            self.game_epoch += 1
            self.recovering = False
            self.review_generation = -1
            self.preselect = False
            self.cancel_pending()  # Invalidate in-flight operations and wake the scout.
            return True

    def set_recovering(self, active):
        with self.lock:
            if self.game_active and active:
                return
            if self.recovering != active:
                self.recovering = active
                self.pending = self.approved = None
                self.compare_requested = False
                self.generation += 1
                self.wake.set()

    def protect_hotspot(self, active):
        with self.lock:
            if self.hotspot_active != active:
                self.hotspot_active = active
                self.pending = self.approved = None
                self.compare_requested = False
                self.generation += 1
                self.wake.set()

    def snapshot(self):
        with self.lock:
            return Scope(self.mode, self.selected, self.generation)

    def configure(self, mode, selected):
        if mode not in ("stable", "fast", "quick"):
            raise ValueError("未知模式")
        selected = tuple(sorted(set(selected)))
        with self.lock:
            if (mode, selected) != (self.mode, self.selected):
                self.mode, self.selected = mode, selected
                self.generation += 1
                self.compare_requested = False
                self.pending = self.approved = None
        self.wake.set()

    def request_compare(self, review_all=False, *, preselect=False):
        with self.lock:
            if self.scout_blocked:
                return
            if self.mode not in ("stable", "fast", "quick") or (self.mode == "fast" and not self.selected):
                raise ValueError("手动模式请至少勾选一个可比较网络")
            self.generation += 1
            self.pending = self.approved = None
            self.compare_requested = True
            self.preselect = preselect and review_all and self.mode == 'stable'
            self.review_generation = self.generation if review_all and self.mode == "stable" else -1
        self.wake.set()

    def take_compare(self):
        with self.lock:
            if self.scout_blocked or self.hotspot_active or not self.compare_requested or self.mode not in ("stable", "fast", "quick"):
                return None
            self.compare_requested = False
            return Scope(self.mode, self.selected, self.generation, self.review_generation == self.generation, self.preselect)

    def current(self, generation):
        with self.lock:
            return not self.scout_blocked and self.generation == generation

    def awaiting_decision(self):
        with self.lock:
            now = time.monotonic()
            for name in ('pending', 'approved'):
                item = getattr(self, name)
                if item and (item.generation != self.generation or now > item.expires_at):
                    setattr(self, name, None)
            return self.pending is not None or self.approved is not None

    def propose(self, ssid, primary_ssid, generation, metrics, lifetime=120):
        with self.lock:
            if self.scout_blocked or self.hotspot_active or self.mode != "fast" or self.generation != generation or ssid not in self.selected:
                return None
            self.pending = Proposal(uuid.uuid4().hex, ssid, primary_ssid, generation,
                                    time.monotonic()+lifetime, dict(metrics))
            return self.pending

    def propose_review(self, ssid, primary_ssid, generation, metrics, lifetime=120):
        with self.lock:
            if self.scout_blocked or self.hotspot_active or self.mode != 'stable' or self.generation != generation or self.review_generation != generation:
                return None
            self.review_generation = -1
            self.pending = Proposal(uuid.uuid4().hex, ssid, primary_ssid, generation,
                                    time.monotonic()+lifetime, dict(metrics), 'stable')
            return self.pending

    def answer(self, token, yes):
        with self.lock:
            item = self.pending
            if not item or item.token != token:
                return False
            self.pending = None
            if not yes:
                return True
            if self.mode != item.mode or item.generation != self.generation or (self.mode == "fast" and item.ssid not in self.selected) or time.monotonic() > item.expires_at:
                return False
            self.approved = item
            return True

    def take_approved(self):
        with self.lock:
            item, self.approved = self.approved, None
            if self.scout_blocked or self.hotspot_active or not item or self.mode not in ("stable", "fast", "quick") or item.generation != self.generation or (self.mode == "fast" and item.ssid not in self.selected) or time.monotonic() > item.expires_at:
                return None
            return item

    def queue_automatic(self, ssid, primary_ssid, generation, metrics, lifetime=120):
        """仅快速模式直接授权；换模式、停止或过期会使授权失效。"""
        with self.lock:
            if self.scout_blocked or self.hotspot_active or self.mode != "quick" or self.generation != generation:
                return None
            self.approved = Proposal(uuid.uuid4().hex, ssid, primary_ssid, generation,
                                     time.monotonic()+lifetime, dict(metrics))
            return self.approved

    def cancel_pending(self):
        with self.lock:
            self.pending = self.approved = None
            self.compare_requested = False
            self.generation += 1
        self.wake.set()


class ScopeStop:
    def __init__(self, stop, control, generation):
        self.stop, self.control, self.generation = stop, control, generation

    def is_set(self):
        return self.stop.is_set() or not self.control.current(self.generation)

    def wait(self, seconds):
        end = time.monotonic()+seconds
        while not self.is_set():
            left = end-time.monotonic()
            if left <= 0:
                break
            self.stop.wait(min(0.1, left))
        return self.is_set()
