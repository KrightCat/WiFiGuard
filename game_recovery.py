"""Game-only emergency failover. Normal comparisons stay suspended throughout."""
from network_policy import allowed, connect_candidate
from copy import copy
import time

from hotspot import connected_hotspot
from game_standby import COOLDOWN_SECONDS, Standby, identity, ranked_backup
from probe import InternetProbe
from route_policy import pause_reason
from scout import wait_connected
from usb_pause import usb_reason


def online_link(card):
    return bool(card.state == 1 and card.ssid and card.ipv4
                and not card.ipv4.startswith(('169.254.', '0.', '127.')))


def key(card):
    return card.guid, card.index, card.state, card.ssid, card.ipv4


class RescueStop:
    """Cancel on game, mode, selection, monitoring or priority transitions."""
    def __init__(self, engine, *, playing=True):
        self.playing = playing
        self.outer, self.control = engine.stop, engine.control
        self.scope = self.control.snapshot()
        self.epoch = self.control.game_epoch

    def is_set(self):
        return (self.outer.is_set() or self.control.game_active != self.playing or self.control.priority_request is not None
                or self.epoch != self.control.game_epoch or self.scope.generation != self.control.generation)

    def wait(self, seconds):
        end = time.monotonic() + seconds
        while not self.is_set():
            left = end - time.monotonic()
            if left <= 0:
                return False
            if self.outer.wait(min(.15, left)):
                return True
        return True


class GameRecovery:
    def __init__(self, engine, native, journal, primary, scout):
        self.engine, self.native, self.journal = engine, native, journal
        self.cfg = engine.config
        self.cards = [(a.guid, a.index) for a in (primary, scout)]
        self.standby = Standby(self)
        self.handoff_at = 0
        self.engaged = self.changed_priority = False
        self.active = None
        self.observed = None
        self.misses = 0
        self.next_check = self.retry_at = 0
        self.cooldown = {}
        self.last_wifi = primary.ssid or engine.last_ssid(primary)
        self.note = ''
        # Keep DNS and HTTPS bound to the tested adapter. No download, ping sweep or subprocess.
        self.probe = engine.probe
        if isinstance(engine.probe, InternetProbe):
            self.probe = copy(engine.probe)
            self.probe.config = dict(self.cfg, request_timeout_seconds=.8, probe_budget_seconds=2.4)

    def show(self, message='', normal='连接正常'):
        if message != self.note:
            self.note = message
            self.engine.emit('game_repair', message)
        self.engine.status(f'{self.engine.control.game_name} 游戏保护 · {message or normal}')

    def pair(self, stop):
        if stop.is_set() or usb_reason(self.native):
            return None
        rows = {(a.guid, a.index):a for a in self.native.adapters()}
        if not all(c in rows for c in self.cards):
            return None
        pair = tuple(rows[c] for c in self.cards)
        if stop.is_set() or pause_reason(self.native, *pair, config=self.cfg):
            return None
        return pair

    def finish(self, primary, scout):
        """Do not let the ordinary comparison worker retune the only live outlet."""
        pair = (primary, scout)
        stop = RescueStop(self.engine, playing=False)
        if stop.is_set():
            return False
        if not connected_hotspot(pair, self.cfg):
            if self.engine.control.scout_held and online_link(scout):
                try:
                    if not self.return_primary(primary, scout, stop):
                        return False
                except (OSError, ValueError, RuntimeError) as exc:
                    self.handoff_at = time.monotonic() + 5
                    self.engine.log(f'保留备用连接，稍后再检查主网卡 · {exc}')
                    return False
            if self.changed_priority and not pause_reason(self.native, *pair, config=self.cfg) and not stop.is_set():
                self.engine.set_priority(self.native, primary, 10)
                self.engine.set_priority(self.native, scout, 5000)
                if online_link(scout) and self.native.best_interface() == scout.index and online_link(primary):
                    self.engine.status('等待 Windows 恢复主用出口，保留备用连接')
                    return False
        self.engine.emit('game_repair', '')
        self.standby.clear()
        self.standby = Standby(self)
        self.engine.control.hold_scout(False)
        self.engaged = self.changed_priority = False
        self.active = self.observed = None
        self.next_check = self.retry_at = self.misses = self.handoff_at = 0
        self.cooldown.clear()
        self.note = ''
        return True

    def return_primary(self, primary, scout, stop):
        """Game over. If needed, reconnect only the primary while keeping the scout online."""
        if time.monotonic() < self.handoff_at:
            return False
        pair = self.pair(stop)
        if not pair or any(key(a) != key(b) for a,b in zip(pair, (primary, scout))):
            return False
        if (self.standby.serving == 1 and self.standby.pending
                and time.monotonic() < self.standby.deadline
                and not (online_link(primary) and primary.ssid == self.standby.pending)):
            self.engine.status('游戏结束，保留当前出口，等待主网卡完成连接')
            return False
        if online_link(primary) and self.probe.check(primary, stop).ok:
            fresh = self.pair(stop)
            return bool(fresh and key(fresh[0]) == key(primary) and not stop.is_set())
        if stop.is_set():
            return False
        if not self.probe.check(scout, stop).ok:
            self.handoff_at = 0
            return not stop.is_set()  # Both links unusable; let ordinary recovery take over.
        self.engine.roles(scout, primary)
        self.engine.connection(scout)
        self.engine.status(f'{scout.name} 暂时接管 · 等待 {primary.name} 恢复联网')
        self.handoff_at = time.monotonic() + 5
        if (stop.is_set() or not getattr(self.native, 'radio_enabled', lambda _:True)(primary.guid)
                or primary.state not in (1, 4)):
            return False
        self.native.scan(primary.guid)
        if stop.wait(min(1.5, self.cfg['scan_wait_seconds'])):
            return False
        rows = self.native.visible_networks(primary.guid)
        name = ranked_backup(self.engine, primary, rows, stop.scope, rank=None)
        if not name:
            return False
        with self.engine.control.lock:
            fresh = self.pair(stop)
            if (not fresh or stop.is_set() or any(key(a) != key(b) for a,b in zip(fresh, pair))):
                return False
            connect_candidate(self.native, primary.guid, name, self.cfg, stop.scope)
        self.engine.log(f'游戏结束，保留 {scout.name} 联网，尝试让 {primary.name} 接入 {name}。')
        return False

    def arm_next(self, pair, index, previous):
        """Only rotate logical roles. Keep configured order and the original metric journal."""
        if connected_hotspot(pair, self.cfg):
            return
        failed = previous.ssid or self.last_wifi
        if failed and failed != pair[index].ssid:
            self.cooldown[previous.guid, failed] = time.monotonic() + COOLDOWN_SECONDS
        self.last_wifi = pair[index].ssid
        # A backup may have skipped several unreachable networks before it took over.
        scores = self.engine.game_scores.scores()
        ranking = sorted(scores, key=lambda name: -scores[name])
        rank = ranking.index(self.last_wifi) + 1 if self.last_wifi in scores else self.standby.rank
        self.standby = Standby(self, index, rank + 1, failed)
        # Emergency search can leave the idle card associated to an earlier failed SSID.
        idle = pair[1-index]
        if self.cooldown.get((idle.guid, idle.ssid), 0) > time.monotonic():
            self.standby.expected.add(idle.ssid)

    def prepare_idle(self, pair, current, stop):
        live, idle = self.standby.links(pair)
        if current is live and not self.misses and online_link(live):
            self.standby.prepare(live, idle, stop)

    def use_standby(self, before, stop):
        """Take over an existing association directly, with no new search or join."""
        primary, scout = self.standby.links(before)
        index = 1 - self.standby.serving
        if (not self.standby.ready or self.standby.ready != identity(scout)
                or not online_link(scout) or stop.is_set()):
            return False
        fresh = self.pair(stop)
        if not fresh or any(key(a) != key(b) for a,b in zip(fresh, before)):
            return False
        # If the link is still associated, a single failed probe did not bring us here.
        self.show(f'备用接管 · {scout.ssid}')
        if not self.activate(fresh, index, stop, takeover=True):
            return False
        self.standby.clear()
        if stop.is_set():
            return True
        if self.probe.check(scout, stop).ok:
            pair = self.pair(stop)
            if pair and key(pair[index]) == key(scout):
                self.arm_next(pair, index, primary)
                if self.native.best_interface() == scout.index:
                    self.standby.publish('已接管 · ' + scout.ssid)
                    self.show(normal=f'{scout.name} 已接管 · {scout.ssid}')
                else:
                    self.standby.publish('已优先备用，系统出口仍为其他网卡或代理')
                    self.show(normal=f'{scout.name} 已联网，请核对当前出口')
            return True
        if stop.is_set():
            return True
        self.cooldown[scout.guid, scout.ssid] = time.monotonic() + COOLDOWN_SECONDS
        self.next_check = self.retry_at = 0
        self.active = None
        self.engine.log('备用已无法上网，转入双卡应急搜索。')
        return False

    def tick(self, primary, scout):
        self.engaged = True
        stop = RescueStop(self.engine)
        try:
            self._tick(primary, scout, stop)
        except (OSError, RuntimeError, ValueError) as exc:
            # A disappearing adapter is handled by the normal monitor on the next tick.
            if not stop.is_set():
                self.retry_at = time.monotonic() + 3
                self.show('网卡状态变化，稍后复查')
                self.engine.log(f'游戏保护暂缓恢复 · {exc}')

    def _tick(self, primary, scout, stop):
        pair = (primary, scout)
        if stop.is_set():
            return
        self.standby.observe(primary, scout, stop)
        hot = connected_hotspot(pair, self.cfg)
        # Preserve an already working outlet, including a secondary used by Windows.
        current = next((a for a in pair if a.guid == self.active), None)
        if self.standby.ready and not hot:
            # Windows may already have moved to the standby after a physical loss.
            # Pin the takeover explicitly to prevent an immediate switch back.
            current = pair[self.standby.serving]
        elif not current or not online_link(current):
            best = self.native.best_interface()
            # An unsuccessful standby can still have an IP and a Windows route.
            # Keep the identity of the lost outlet for the emergency ranking.
            now = time.monotonic()
            current = next((a for a in pair if a.index == best and online_link(a)
                            and self.cooldown.get((a.guid, a.ssid), 0) <= now),
                           hot or current or primary)
        self.engine.roles(current, scout if current.guid == primary.guid else primary)
        self.engine.connection(current)
        if (not hot and self.engine.pattern.fullmatch(current.ssid) and online_link(current)):
            self.last_wifi = current.ssid
        if stop.is_set():
            return
        # The session's UsbStop already polls tethering. Check again before each rescue action.
        if pause_reason(self.native, *pair, config=self.cfg):
            self.show(normal='其他网络正在使用，保留当前出口')
            return
        if key(current) != self.observed:
            self.observed = key(current)
            self.next_check = self.retry_at = self.misses = 0
        now = time.monotonic()
        if now < self.next_check:
            # Takeover itself never waits for a second association or DHCP.
            if not hot:
                self.prepare_idle(pair, current, stop)
            return
        if online_link(current):
            ok = self.probe.check(current, stop).ok
            if stop.is_set():
                return
            if ok:
                self.misses = self.retry_at = 0
                self.next_check = time.monotonic() + 3
                self.show(normal='手机热点已联网' if current is hot else '连接正常')
                if not hot:
                    self.prepare_idle(pair, current, stop)
                return
            self.misses += 1
            if self.misses < 2:
                self.show('联网复核中，暂不换网')
                return
        elif current.state not in (1, 4) and not self.standby.ready:
            self.show('等待系统完成连接')
            return
        if now < self.retry_at or stop.is_set():
            return
        # Give the cancelled comparison time to relinquish the adapter.
        if not self.engine.control.scout_lock.acquire(timeout=.15):
            return
        try:
            if current is pair[self.standby.serving] and self.use_standby(pair, stop):
                return
            self.standby.clear()
            if not self.recover(pair, current, stop) and not stop.is_set():
                self.retry_at = time.monotonic() + 4
                self.show('暂无可用网络，稍后重试')
        finally:
            self.engine.control.scout_lock.release()

    def choices(self, pair, failed, stop):
        scores = self.engine.game_scores.scores()
        phones = self.cfg.get('protected_hotspot_ssids', [])
        original = failed.ssid or self.last_wifi
        wifi, hotspots = {}, {}
        now = time.monotonic()
        self.cooldown = {k:v for k,v in self.cooldown.items() if v > now}
        cooling = {ssid for _, ssid in self.cooldown}
        for index, card in enumerate(pair):
            if stop.is_set():
                return []
            try:
                if not getattr(self.native, 'radio_enabled', lambda _:True)(card.guid):
                    continue
                rows = self.native.visible_networks(card.guid)
            except OSError:
                continue
            for row in rows:
                ssid = row['ssid']
                if not row.get('connectable') or ssid in cooling:
                    continue
                if ssid == failed.ssid and card.guid == failed.guid and online_link(failed):
                    continue
                linked = ssid == card.ssid and online_link(card)
                if ssid in phones:
                    # Never join an open lookalike of a saved personal hotspot.
                    if not row.get('profile') or row.get('open'):
                        continue
                    order = (phones.index(ssid), not linked, card.name != (self.cfg.get('hotspot_interface')
                             or self.cfg['scout_interface']), -row['signal'])
                    target = hotspots
                else:
                    if (not allowed(row, self.cfg, stop.scope)
                            or (stop.scope.mode == 'fast' and ssid not in stop.scope.selected)
                            or row['signal'] < self.cfg['minimum_signal_percent']):
                        continue
                    order = (ssid == original, ssid not in scores, -scores.get(ssid, 0),
                             not linked, index, -row['signal'])
                    target = wifi
                if ssid not in target or order < target[ssid][0]:
                    target[ssid] = (order, index, ssid)
        # Do not burn the whole round on weak untested access points while a phone is ready.
        preferred = sorted(wifi.values(), key=lambda r: (r[0][:3], r[0][-1], r[0][3:5]))[:2 if hotspots else 3]
        return [(i, name) for _, i, name in preferred + sorted(hotspots.values())[:1]]

    def recover(self, before, failed, stop):
        def unchanged(pair):
            return pair and all(key(a) == key(b) for a, b in zip(before, pair))

        pair = self.pair(stop)
        if not unchanged(pair):
            return False
        self.show('断网，双网卡搜索 Wi-Fi 和热点')
        self.engine.log('游戏保护确认断网，双卡同时搜索备用 Wi-Fi 和已配置的手机热点。')
        # WlanScan is asynchronous. Submit both requests before waiting once.
        for card in pair:
            if stop.is_set() or usb_reason(self.native):
                return False
            try:
                if getattr(self.native, 'radio_enabled', lambda _:True)(card.guid):
                    self.native.scan(card.guid)
            except OSError:
                pass  # The other card or the cached list may still be usable.
        # Recheck during the scan. Do not replace a link that recovered on its own.
        until = time.monotonic() + min(1.5, self.cfg['scan_wait_seconds'])
        if online_link(failed) and self.probe.check(failed, stop).ok:
            self.misses = 0
            if self.changed_priority and self.native.best_interface() != failed.index:
                return self.activate(pair, int(failed.guid == pair[1].guid), stop)
            self.show()
            return True
        if stop.wait(max(0, until - time.monotonic())):
            return False
        pair = self.pair(stop)
        if not unchanged(pair):
            return False
        targets = self.choices(pair, failed, stop)
        for index, ssid in targets:
            pair = self.pair(stop)
            if not unchanged(pair):
                return False
            card = pair[index]
            self.show(f'{card.name} 正在尝试 {ssid}')
            try:
                ready = card
                if not online_link(card) or card.ssid != ssid:
                    with self.engine.control.lock:
                        if stop.is_set() or not unchanged(self.pair(stop)):
                            return False
                        if ssid in self.cfg['protected_hotspot_ssids']:
                            self.native.connect_saved(card.guid, ssid, secure=True)
                        else:
                            connect_candidate(self.native, card.guid, ssid, self.cfg, stop.scope)
                    ready = wait_connected(self.native, card.guid, ssid,
                                           min(7, self.cfg['connect_timeout_seconds']), stop)
                if stop.is_set():
                    return False
                if not ready or not online_link(ready):
                    raise RuntimeError('连接或等待 IPv4 超时')
                if not self.probe.check(ready, stop).ok:
                    raise RuntimeError('联网验证未通过')
            except (OSError, ValueError, RuntimeError) as exc:
                if stop.is_set():
                    return False
                self.cooldown[card.guid, ssid] = time.monotonic() + COOLDOWN_SECONDS
                self.engine.log(f'游戏保护 · {card.name} 尝试 {ssid} 未成功，{exc}')
                latest = self.pair(stop)
                if (not latest or key(latest[1-index]) != key(before[1-index])
                        or latest[index].ssid not in ('', ssid, card.ssid)):
                    return False
                before = latest
                continue
            fresh = self.pair(stop)
            if (not fresh or key(fresh[index]) != key(ready)
                    or key(fresh[1-index]) != key(before[1-index])):
                return False
            if not self.activate(fresh, index, stop):
                return False
            if not stop.is_set():
                self.arm_next(fresh, index, failed)
            return True
        return False

    def activate(self, pair, index, stop, *, takeover=False):
        ready, peer = pair[index], pair[1-index]
        # A successful bound probe is not evidence of Windows route preference.
        with self.engine.control.lock:
            if stop.is_set():
                return False
            self.journal.save(list(pair))
            fresh = self.pair(stop)
            if not fresh or any(key(a) != key(b) for a,b in zip(fresh, pair)):
                return False
            if index == 1:
                self.engine.control.hold_scout(True)
            self.changed_priority = True
            self.engine.set_priority(self.native, ready, 10)
            self.engine.set_priority(self.native, peer, 5000)
        self.active = ready.guid
        self.observed = key(ready)
        self.misses = self.retry_at = 0
        self.next_check = time.monotonic() + 3
        self.engine.roles(ready, peer)
        self.engine.connection(ready)
        if index == 0:
            self.engine.remember_primary(ready)
        outlet = self.native.best_interface()
        if takeover:
            self.engine.log(f'游戏保护 · 已将 {ready.name} 的 {ready.ssid} 设为优先出口，正在验证。')
            return True
        if outlet == ready.index:
            detail = f'{ready.name} 已通过 {ready.ssid} 恢复联网'
        else:
            detail = f'{ready.name} 已验证 {ready.ssid}，当前出口为其他网卡或代理'
        self.engine.log('游戏保护 · ' + detail)
        if not connected_hotspot(pair, self.cfg):
            self.standby.publish('已接管 · ' + ready.ssid if outlet == ready.index
                                 else '已优先备用，系统出口仍为其他网卡或代理')
        self.show(normal=detail)
        return True
