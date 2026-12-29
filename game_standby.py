"""Prepare the idle Wi-Fi link without blocking the main monitor between attempts."""
from network_policy import allowed, connect_candidate
import time

from hotspot import connected_hotspot


RETRY_SECONDS = 3
COOLDOWN_SECONDS = 25


def eligible(engine, name, scope):
    return (bool(engine.pattern.fullmatch(name))
            and name not in engine.config.get('protected_hotspot_ssids', [])
            and (scope.mode != 'fast' or name in scope.selected))


def ranked_backup(engine, primary, rows, scope, *, rank=2, exclude=()):
    """Walk down the original ranking, then consider other eligible networks."""
    scores = engine.game_scores.scores()
    pool = {r['ssid']: r['signal'] for r in rows
            if r['ssid'] != primary.ssid and r['ssid'] not in exclude and eligible(engine, r['ssid'], scope)
            and allowed(r, engine.config, scope)
            and r['signal'] >= engine.config['minimum_signal_percent']}
    if not pool:
        return ''
    if rank:
        ranking = sorted(scores, key=lambda s: -scores[s])
        for name in ranking[rank-1:]:
            if name in pool:
                return name
    return max(pool, key=lambda s: (s in scores, scores.get(s, 0), pool[s]))


def identity(card):
    return card.guid, card.index, card.ssid, card.ipv4


class Standby:
    def __init__(self, recovery, serving=0, rank=2, failed=None):
        self.owner = recovery
        # Indices in the original (configured primary, configured scout) pair.
        self.serving = serving
        self.rank = rank
        self.defer_until = 0
        self.attempted = set()
        # Accept our own unsuccessful association, but never replace a new user connection.
        self.expected = {'', failed} if failed is not None else None
        self.rejoin = ''
        self.pending = ''
        self.ready = None
        self.deadline = 0
        self.generation = None

    def links(self, pair):
        return pair[self.serving], pair[1-self.serving]

    def safe(self, pair, primary, scout, stop):
        if not pair or stop.is_set() or connected_hotspot(pair, self.owner.cfg):
            return False
        live, idle = self.links(pair)
        if (live.state != 1 or idle.state != scout.state
                or identity(live) != identity(primary) or identity(idle) != identity(scout)):
            return False
        best = self.owner.native.best_interface()
        # The old outlet may still be serving a VPN or waiting for a route update.
        return best == live.index if self.owner.active else best != idle.index

    def choose(self, primary, rows, scope):
        r = self.owner
        now = time.monotonic()
        r.cooldown = {key:until for key, until in r.cooldown.items() if until > now}
        # A slow round can outlast an individual cooldown. Still try each SSID only once.
        excluded = self.attempted.union(ssid for _, ssid in r.cooldown)
        return ranked_backup(r.engine, primary, rows, scope, rank=self.rank, exclude=excluded)

    def publish(self, text):
        self.owner.engine.emit('game_standby', text)
        if text:
            self.owner.engine.log('游戏保护 · ' + text)

    def clear(self, message=''):
        self.ready = None
        self.pending = ''
        self.publish(message)

    def retry(self, name, reason, stop):
        if stop.is_set():
            self.clear()
            return
        now = time.monotonic()
        self.attempted.add(name)
        guid = self.owner.cards[1-self.serving][0]
        self.owner.cooldown[guid, name] = now + COOLDOWN_SECONDS
        self.defer_until = now + RETRY_SECONDS
        self.owner.engine.log(f'游戏保护 · {name} {reason}，{RETRY_SECONDS} 秒后再选备用。')
        self.clear('备用重试 · ' + name)

    def next_round(self):
        self.attempted.clear()
        self.defer_until = time.monotonic() + COOLDOWN_SECONDS
        self.clear(f'等待候选 · {COOLDOWN_SECONDS} 秒后重试')

    def prepare(self, primary, scout, stop):
        """One attempt per eligible tick. No active scan, sleep or download test."""
        r = self.owner
        if (self.ready or self.pending or stop.is_set() or time.monotonic() < self.defer_until
                or connected_hotspot([primary, scout], r.cfg)):
            return
        if scout.state not in (1, 4) and not self.attempted:
            return
        control = r.engine.control
        if not control.scout_lock.acquire(blocking=False):
            return  # The cancelled assessment is still unwinding.
        try:
            pair = r.pair(stop)
            if not self.safe(pair, primary, scout, stop):
                return
            if not getattr(r.native, 'radio_enabled', lambda _:True)(scout.guid):
                return
            if self.expected is None:
                self.expected = {'', scout.ssid}
            # Read the current Windows list for this card only.
            rows = r.native.visible_networks(scout.guid)
            name = self.choose(primary, rows, stop.scope)
            if stop.is_set():
                return
            if not name:
                self.next_round()
                return
            if scout.ssid != name and scout.ssid not in self.expected:
                self.defer_until = time.monotonic() + COOLDOWN_SECONDS
                self.clear('保留新连接，暂停准备备用')
                return
            with control.lock:
                pair = r.pair(stop)
                if not self.safe(pair, primary, scout, stop):
                    return
                self.generation = stop.scope.generation
                self.pending = name
                self.expected = {'', scout.ssid, name}
                self.publish('准备备用 · ' + name)
                if scout.ssid != name or scout.state != 1 or self.rejoin == name:
                    self.rejoin = ''
                    # A monitor started mid-game hasn't necessarily pinned either card yet.
                    if not r.journal.saved or r.native.metric(scout.index, 2)['metric'] < 5000:
                        r.journal.save(list(pair))
                        if stop.is_set():
                            return
                        r.engine.set_priority(r.native, scout, 5000)
                    pair = r.pair(stop)
                    if not self.safe(pair, primary, scout, stop):
                        self.clear()
                        return
                    connect_candidate(r.native, scout.guid, name, r.cfg, stop.scope)
                self.deadline = time.monotonic() + min(10, r.cfg['connect_timeout_seconds'])
            pair = r.pair(stop)
            if pair:
                self.observe(*pair, stop)
        except (RuntimeError, OSError, ValueError) as exc:
            if self.pending:
                self.retry(self.pending, f'连接失败（{exc}）', stop)
            elif not stop.is_set():
                r.engine.log(f'游戏备用准备暂未完成 · {exc}')
                self.next_round()
        finally:
            control.scout_lock.release()

    def observe(self, primary, scout, stop):
        """Once validated, watch only local link state until the standby is needed."""
        if not (self.ready or self.pending) or stop.is_set():
            return
        r = self.owner
        primary, scout = self.links((primary, scout))
        name = self.pending or self.ready[2]
        if (not eligible(r.engine, name, stop.scope) or primary.ssid == name
                or connected_hotspot([primary, scout], r.cfg)):
            self.clear()
            return
        if self.ready:
            if scout.state != 1 or self.ready != identity(scout):
                self.retry(name, '备用连接已变化', stop)
            return
        if self.generation != stop.scope.generation:
            self.clear()
            return
        if (scout.state != 1 or scout.ssid != name or not scout.ipv4
                or scout.ipv4.startswith(('169.254.', '0.', '127.'))):
            if time.monotonic() >= self.deadline:
                self.rejoin = name
                self.retry(name, '连接或等待 IPv4 超时', stop)
            return
        try:
            ok = r.probe.check(scout, stop).ok
        except (RuntimeError, OSError, ValueError) as exc:
            self.retry(name, f'联网验证失败（{exc}）', stop)
            return
        if not ok:
            self.retry(name, '未通过联网验证', stop)
            return
        fresh = r.pair(stop)
        if (not fresh or identity(fresh[1-self.serving]) != identity(scout)
                or fresh[1-self.serving].state != 1 or fresh[self.serving].ssid == name
                or connected_hotspot(fresh, r.cfg) or stop.is_set()):
            self.clear()
            return
        self.pending = ''
        self.attempted.clear()
        self.expected = {'', name}
        self.ready = identity(scout)
        r.engine.control.hold_scout(True)
        self.publish('备用就绪 · ' + name)
