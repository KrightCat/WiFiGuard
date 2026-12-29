"""内置网卡独立探测；从不连接、断开或提升主网卡以外的出口。"""
from network_policy import allowed
from dataclasses import dataclass
import threading
import time
from dataclasses import asdict
from policy import ScopeStop
from radio import priority
from quality import QualityResult
from route_policy import pause_reason
from manual_review import ManualReview
from bandwidth import DownloadBudget
from winwifi import Candidate, NetworkUnavailable
from link_watch import join, link_timeout
from hotspot import connected_hotspot, HotspotStop


@dataclass(frozen=True)
class VerifiedNetwork:
    ssid: str
    signal: int
    verified_at: float
    latency_ms: int = 0
    loss_pct: float | None = None
    jitter_ms: float | None = None
    score: float | None = None
    stable_ready: bool = False
    download_mbps: float | None = None


class CandidateCache:
    def __init__(self, max_age):
        self.max_age = max_age
        self.lock = threading.Lock()
        self.primary_ssid = ""
        self.entries = {}
        self.cooldown = {}

    def set_primary(self, ssid):
        with self.lock:
            self.primary_ssid = ssid
            self.entries.pop(ssid, None)

    def sync_primary(self, adapter):
        # 历史连接不能当作仍在使用的网络，断开/无地址后允许重新验证同一 SSID。
        ssid = adapter.ssid if adapter and adapter.state == 1 and adapter.ipv4 else ''
        with self.lock:
            if ssid != self.primary_ssid:
                self.primary_ssid = ssid
                self.entries.pop(ssid, None)

    def allowed(self, ssid, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            return ssid != self.primary_ssid and self.cooldown.get(ssid, 0) <= now

    def publish(self, network):
        with self.lock:
            if network.ssid != self.primary_ssid:
                self.entries[network.ssid] = network

    def fail(self, ssid, seconds):
        with self.lock:
            self.entries.pop(ssid, None)
            self.cooldown[ssid] = time.monotonic() + seconds

    def best(self, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            values = [v for v in self.entries.values() if v.ssid != self.primary_ssid
                      and 0 <= now-v.verified_at <= self.max_age and self.cooldown.get(v.ssid, 0) <= now]
        return max(values, key=lambda v: (v.stable_ready, (v.score if v.score is not None else v.signal) + min(20, v.download_mbps or 0), v.signal, -(v.latency_ms or 0))) if values else None


def wait_connected(native, guid, ssid, timeout, stop):
    deadline = time.monotonic() + timeout
    while not stop.is_set() and time.monotonic() < deadline:
        adapter = next((a for a in native.adapters() if a.guid == guid), None)
        if adapter and adapter.state == 1 and adapter.ssid == ssid and adapter.ipv4:
            return adapter
        if stop.wait(0.5):
            break
    return None


class ScoutStop(HotspotStop):
    """Latch cancellation for the round before touching the remaining adapter."""

    def __init__(self, worker, stop):
        super().__init__(stop, worker.native, worker.config, worker.control)
        self.expected = (worker.primary, worker.scout)
        self.emit = worker.emit

    def live_pair(self):
        # A disconnected Wi-Fi link is recoverable. A missing USB device is not
        # a reason to take the remaining interface away from the user.
        if self.blocked or self.stop.is_set() or (self.control and (self.control.hotspot_active or self.control.scout_blocked)):
            return None
        try:
            adapters = self.native.adapters()
            if connected_hotspot(adapters, self.config):
                self.blocked = True
                if self.control:
                    self.control.protect_hotspot(True)
                return None
            by_guid = {a.guid: a for a in adapters}
            if any(a.guid not in by_guid or by_guid[a.guid].index != a.index for a in self.expected):
                reason = '网卡已移除或接口已变化，暂停评测，保留现有连接'
            else:
                primary, scout = (by_guid[a.guid] for a in self.expected)
                enabled = getattr(self.native, 'radio_enabled', None)
                if enabled is None or any((enabled(primary.guid), enabled(scout.guid))):
                    if self.stop.is_set() or (self.control and (self.control.hotspot_active or self.control.scout_blocked)):
                        return None
                    return primary, scout
                reason = '两张网卡的 Wi-Fi 均已关闭，暂停评测'
        except (OSError, RuntimeError, ValueError) as exc:
            reason = f'无法确认网卡状态，暂停评测：{exc}'
        self.blocked = True
        self.emit('scoutstatus', reason)
        return None


class ScoutWorker:
    def __init__(self, native, primary, scout, config, pattern, probe, stop, cache, emit):
        self.native, self.primary, self.scout = native, primary, scout
        self.config, self.pattern, self.probe = config, pattern, probe
        self.stop, self.cache, self.emit = stop, cache, emit
        self.wake = threading.Event()
        self.thread = threading.Thread(target=self.run, name="wifi-scout", daemon=False)
        self.control = None
        self.quality = None
        self.quick_tested = {}
        self.next_auto_switch = 0
        self.next_comparison = 0
        self.comparison_generation = -1
        self.manual = ManualReview(config)
        self.survey_review = ManualReview(config, survey=True)

    def next_scope(self):
        if not self.control:
            return None
        if self.control.scout_blocked or self.control.hotspot_active or self.control.recovering:
            return None
        requested = self.control.take_compare()
        if requested:
            return requested
        scope = self.control.snapshot()
        if scope.mode not in ('stable', 'fast', 'quick') or (scope.mode == 'fast' and not scope.selected):
            return None
        if self.control.awaiting_decision():
            return None
        if scope.generation != self.comparison_generation or time.monotonic() >= self.next_comparison:
            return scope
        return None

    def start(self):
        self.thread.start()

    def request(self):
        self.wake.set()

    def join(self):
        self.request()
        self.thread.join()

    def valid(self, ssid):
        scope = self.control.snapshot() if self.control else None
        return ssid not in self.config.get('protected_hotspot_ssids', []) and bool(self.pattern.fullmatch(ssid)) and self.cache.allowed(ssid) and (not scope or scope.mode == "stable" or ssid in scope.selected)

    def publish(self, adapter, signal, result):
        metrics = self.quality.measure(self.native, adapter, self.stop, result) if self.quality else None
        if self.stop.is_set():
            return
        network = VerifiedNetwork(adapter.ssid, signal, time.monotonic(),
                                  metrics.latency_ms if metrics else result.latency_ms,
                                  metrics.loss_pct if metrics else None,
                                  metrics.jitter_ms if metrics else None,
                                  metrics.score if metrics else None)
        if metrics:
            self.emit("quality", metrics.row())
        self.cache.publish(network)
        self.emit("candidate", {"ssid": network.ssid, "signal": signal, "latency_ms": result.latency_ms})
        self.emit("scoutstatus", f"{self.scout.name}：备用 {network.ssid} 已验证，可供主网卡切换")
        self.emit("log", f"检测网卡 {self.scout.name} 已验证备用 {network.ssid}，信号 {signal}%。")

    def cycle(self):
        original_stop = self.stop
        self.stop = ScoutStop(self, original_stop)
        try:
            self._cycle()
        finally:
            self.stop = original_stop

    def _cycle(self):
        pair = self.stop.live_pair()
        if not pair:
            return
        primary, scout = pair
        self.cache.sync_primary(primary)
        reason = pause_reason(self.native, primary, scout, config=self.config)
        if reason:
            self.emit("scoutstatus", reason)
            return
        if (scout.state == 1 and self.valid(scout.ssid) and scout.signal >= self.config["minimum_signal_percent"]
                and any(row['ssid'] == scout.ssid and allowed(row, self.config)
                        for row in self.native.visible_networks(scout.guid))):
            result = self.probe.check(scout, self.stop)
            if self.stop.is_set():
                return
            if result.ok:
                self.publish(scout, scout.signal, result)
                return
        if self.stop.is_set():
            return
        self.emit("scoutstatus", f"{scout.name}：正在扫描其他 Wi-Fi")
        if not self.stop.live_pair():
            return
        self.native.radio_on(scout.guid)
        if self.stop.is_set():
            return
        self.native.scan(scout.guid)
        if self.stop.wait(self.config["scan_wait_seconds"]):
            return
        from winwifi import Candidate
        candidates = [Candidate(r['ssid'], r['signal']) for r in self.native.visible_networks(scout.guid)
                      if allowed(r, self.config) and self.valid(r['ssid'])
                      and r['signal'] >= self.config["minimum_signal_percent"]]
        limit = min(self.config["scout_max_candidates_per_round"], self.config["max_candidates_per_round"])
        for candidate in candidates[:limit]:
            if self.stop.is_set():
                return
            if not self.valid(candidate.ssid):
                continue
            self.emit("scoutstatus", f"{scout.name}：正在验证 {candidate.ssid}")
            try:
                if not self.stop.live_pair():
                    return
                join(self.native, scout.guid, candidate.ssid, self.emit, config=self.config)
                ready = wait_connected(self.native, scout.guid, candidate.ssid,
                                       self.config["connect_timeout_seconds"], self.stop)
                if self.stop.is_set():
                    return
                if not ready:
                    raise link_timeout(self.native, scout.guid, candidate.ssid, self.emit)
                result = self.probe.check(ready, self.stop)
                if self.stop.is_set():
                    return
                if not result.ok:
                    raise RuntimeError(result.detail)
                # 主网卡可能刚刚换到该 SSID，不能把同名网络继续当备用。
                if self.valid(candidate.ssid):
                    self.publish(ready, candidate.signal, result)
                    return
            except Exception as exc:
                self.cache.fail(candidate.ssid, self.config["cooldown_seconds"])
                self.emit("log", f"检测网卡验证 {candidate.ssid} 失败：{exc}")
        self.emit("scoutstatus", "暂未验证出可用的其他 Wi-Fi，稍后继续")

    def run(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                if self.control and (self.control.scout_blocked or self.control.recovering):
                    self.wake.wait(1)
                    continue
                hotspot = connected_hotspot(self.native.adapters(), self.config)
                if hotspot or (self.control and self.control.hotspot_active):
                    if self.control:
                        self.control.protect_hotspot(True)
                    self.wake.wait(1)
                    continue
                scope = self.next_scope()
                lock = self.control.scout_lock if self.control else threading.Lock()
                with lock:
                    if scope:
                        try:
                            self.compare(scope)
                        finally:
                            self.comparison_generation = scope.generation
                            interval = self.config['manual_compare_interval_seconds'] if scope.mode in ('stable', 'fast') else self.config['scout_interval_seconds']
                            self.next_comparison = time.monotonic()+interval
                    elif not self.control:
                        original_stop = self.stop
                        if self.control:
                            self.stop = ScopeStop(original_stop, self.control, self.control.snapshot().generation)
                        try:
                            self.cycle()
                        finally:
                            self.stop = original_stop
            except Exception as exc:
                self.emit("log", f"后台探测提示：{exc}")
                self.emit("scoutstatus", "后台探测失败，等待重试")
            if not self.stop.is_set():
                interval = self.config["scout_interval_seconds"] if (self.cache.best() or (self.control and self.control.snapshot().mode == "quick")) else self.config["retry_interval_seconds"]
                if self.control and not self.control.scout_blocked and self.control.snapshot().mode in ('stable', 'fast', 'quick'):
                    remaining = self.next_comparison-time.monotonic()
                    interval = min(2, remaining) if remaining > 0 else 2
                    scope = self.control.snapshot()
                    self.emit('comparison_wait', {
                        'generation': scope.generation,
                        'seconds': max(0, int(self.next_comparison-time.monotonic()+0.999)),
                        'awaiting': self.control.awaiting_decision(),
                        'selected': bool(scope.selected) or scope.mode in ('stable', 'quick'),
                    })
                self.wake.wait(interval)

    def compare(self, scope):
        """自动模式循环评估备用；手动模式确认；快速模式交由主控自动切换。"""
        if scope.review_all and scope.mode == "stable":
            from full_review import evaluate_all
            return evaluate_all(self, scope)
        automatic = scope.mode == "quick"
        stable = scope.mode == "stable"
        budget = DownloadBudget()
        stop = ScoutStop(self, ScopeStop(self.stop, self.control, scope.generation))
        pair = stop.live_pair()
        if not pair:
            return
        primary, scout = pair
        self.cache.sync_primary(primary)
        reason = pause_reason(self.native, primary, scout, config=self.config)
        if reason:
            self.emit("log", reason)
            self.emit("scoutstatus", reason)
            return
        self.emit("scoutstatus", "快速模式：正在扫描候选网络" if automatic else ("自动模式：循环评估候选网络，主网正常时保持连接" if stable else "手动模式：正在比较勾选网络，主网卡保持原连接"))
        if not stop.live_pair():
            return
        self.native.radio_on(scout.guid)
        if stop.is_set():
            return
        self.native.scan(scout.guid)
        if stop.wait(self.config["scan_wait_seconds"]):
            return
        rows = self.native.visible_networks(scout.guid)
        self.emit('scout_inventory', (scout.guid, [
            dict(row, adapter_guid=scout.guid, adapter_name=scout.name,
                 connected=scout.state == 1 and scout.ssid == row['ssid']) for row in rows]))
        visible = {r['ssid']: Candidate(r['ssid'], r['signal']) for r in rows
                   if allowed(r, self.config, scope)
                   and self.pattern.fullmatch(r['ssid'])
                   and r['ssid'] not in self.config.get('protected_hotspot_ssids', [])
                   and r['signal'] >= self.config['minimum_signal_percent']}
        if automatic or stable:
            pool = [c for c in visible.values() if self.cache.allowed(c.ssid)]
            # Keep rotation fair. For equally recent candidates, use radio quality first.
            weights = {}
            if stable and self.control:
                measured = self.control.radio.read(self.native,scout.guid,rows)
                weights = {r['ssid']:priority(r) for r in measured}
            pool.sort(key=lambda c: (self.quick_tested.get(c.ssid, 0),
                                     -weights.get(c.ssid,c.signal), c.ssid))
            selected = [c.ssid for c in pool[:self.config["max_candidates_per_round"]]]
            # 最后测主用，获得最新基线；筛选范围外的主网只用于比较。
            if automatic and primary.state == 1 and primary.ipv4:
                selected.append(primary.ssid)
        else:
            selected = sorted((ssid for ssid in scope.selected if ssid in visible),
                              key=lambda ssid: (self.quick_tested.get(ssid, 0), ssid))
            if primary.ssid in selected:
                selected.remove(primary.ssid)
            if primary.state == 1 and primary.ipv4 and (selected or primary.ssid in scope.selected):
                selected.append(primary.ssid)
        if scope.mode == "fast":
            from inventory import selected_status
            inventory_rows = [dict(r, adapter_name=scout.name, adapter_guid=scout.guid) for r in rows]
            statuses = selected_status(scope.selected, inventory_rows, self.config)
            omitted = [f'{ssid}：{reason}' for ssid, reason in statuses.items() if ssid not in selected]
            if omitted:
                self.emit('log', '本轮未评估（保留勾选，后续重新扫描）：' + '；'.join(omitted))
        self.emit("comparison_begin", selected)
        self.emit('log', f"开始{'快速' if automatic else '自动持续' if stable else '手动'}比较：{len(selected)} 个网络；主用 {primary.name} 保持当前连接。")
        round_deadline = time.monotonic()+self.config['candidate_max_age_seconds']*0.65
        results = []
        for number, ssid in enumerate(selected, 1):
            if stop.is_set():
                return
            if not automatic and self.config['manual_download_enabled'] and ssid != primary.ssid:
                reserve = 2*1024*1024 if not stable and primary.state == 1 and primary.ipv4 else 0
                if budget.remaining < 2*1024*1024+reserve:
                    self.emit('comparison_deferred', dict(ssid=ssid, reason='等待后续轮次 · 本轮测速流量已预留或用完'))
                    self.emit('log', f'{ssid} 留待下一轮，本轮可用测速流量不足；总量限制为 8 MiB。')
                    continue
            if results and ssid != primary.ssid and time.monotonic() >= round_deadline:
                self.emit('comparison_deferred', dict(ssid=ssid, reason='等待后续轮次 · 本轮比较时限已到'))
                self.emit('log', f'本轮达到比较时限，{ssid} 留到后续轮次，避免结果过期。')
                continue
            self.emit("comparison_progress", {"current": number, "total": len(selected), "ssid": ssid})
            try:
                if primary.state == 1 and primary.ipv4 and ssid == primary.ssid:
                    adapter = primary
                else:
                    if not self.pattern.fullmatch(ssid):
                        raise RuntimeError("已跳过：不符合候选网络名称规则")
                    if stop.is_set():
                        return
                    self.quick_tested[ssid] = time.monotonic()
                    if not stop.live_pair():
                        return
                    join(self.native, scout.guid, ssid, self.emit, config=self.config, scope=scope)
                    adapter = wait_connected(self.native, scout.guid, ssid, self.config["connect_timeout_seconds"], stop)
                    if not adapter:
                        if stop.is_set():
                            return
                        raise link_timeout(self.native, scout.guid, ssid, self.emit)
                if stable:
                    # A lightweight verified fallback can restore a broken primary
                    # while sustained evaluation continues on the scout only.
                    reachable = self.probe.check(adapter, stop)
                    if stop.is_set():
                        return
                    if not reachable.ok:
                        raise RuntimeError('联网验证失败：' + reachable.detail)
                    with self.cache.lock:
                        existing = self.cache.entries.get(ssid)
                    if not (existing and existing.stable_ready and
                            0 <= time.monotonic()-existing.verified_at <= self.cache.max_age):
                        self.cache.publish(VerifiedNetwork(ssid, adapter.signal, time.monotonic(), reachable.latency_ms or 0))
                metrics = (self.quality.measure(self.native, adapter, stop) if automatic else
                           self.manual.assess(self.native, adapter, self.quality, stop, budget, self.emit))
                if metrics is None or stop.is_set():
                    return
                results.append(metrics)
                self.emit("quality", metrics.row())
                self.emit('log', f"比较 {ssid}：{'可上网' if metrics.online else '不可上网'}，参考分 {metrics.score}；{metrics.note}")
                if (automatic or stable) and not metrics.online and adapter.guid == scout.guid:
                    self.cache.fail(ssid, self.config["cooldown_seconds"])
                if (metrics.online and adapter.guid == scout.guid and
                        0 <= time.time()-metrics.measured_at <= self.config['candidate_max_age_seconds']):
                    self.cache.publish(VerifiedNetwork(ssid, metrics.signal, time.monotonic(), metrics.latency_ms or 0,
                                                       metrics.loss_pct, metrics.jitter_ms, metrics.score,
                                                       stable and self.manual.eligible(metrics), metrics.download_mbps if stable else None))
            except NetworkUnavailable:
                self.emit('comparison_deferred', dict(ssid=ssid, reason='网络暂不可连接 · 后续重试'))
                continue
            except Exception as exc:
                self.quick_tested[ssid] = time.monotonic()
                self.emit('log', f'比较 {ssid} 未完成：{exc}')
                if automatic or stable:
                    self.cache.fail(ssid, self.config["cooldown_seconds"])
                metrics = QualityResult(ssid, scout.name, scout.guid,
                                        visible[ssid].signal if ssid in visible else 0,
                                        False, measured_at=time.time(), note=str(exc))
                results.append(metrics)
                self.emit("quality", metrics.row())
        if stop.is_set():
            return
        usable = [r for r in results if r.online and self.pattern.fullmatch(r.ssid)
                  and 0 <= time.time()-r.measured_at <= self.config['candidate_max_age_seconds']]
        self.emit("comparison_complete", [r.row() for r in results])
        interval = self.config['scout_interval_seconds'] if automatic else self.config['manual_compare_interval_seconds']
        self.emit('log', f"本轮比较完成：{len(results)} 个结果，{len(usable)} 个可用；{interval} 秒后继续比较。")
        if stable:
            best = self.cache.best()
            if best:
                label = '已通过持续稳定性与下载评估' if best.stable_ready else '仅通过联网验证，优选评估尚未达标'
                self.emit('candidate', dict(ssid=best.ssid, signal=best.signal, latency_ms=best.latency_ms))
                self.emit('scoutstatus', f'自动评估：备用 {best.ssid} {label}；主网正常时不切换')
            else:
                self.emit('scoutstatus', '自动评估：暂无验证可用的备用网络，继续扫描')
            return
        if not usable:
            self.emit("scoutstatus", "本轮没有通过验证的网络，主网卡未更改")
            return
        if not automatic:
            # Baseline is always measured in place, even when not checked as a candidate.
            eligible = [r for r in usable if r.ssid in scope.selected and self.manual.eligible(r)]
            if not eligible:
                self.emit('scoutstatus', '暂无通过持续稳定性与下载评估的候选；保持当前网络')
                return
            best = max(eligible, key=lambda r: (r.score + min(20, (r.download_mbps or 0)), r.ssid == primary.ssid))
        else:
            best = max(usable, key=lambda r: (r.score, r.ssid == primary.ssid, r.signal))
        pair = stop.live_pair()
        if not pair:
            return
        fresh_primary = pair[0]
        if (fresh_primary.ssid, fresh_primary.state, fresh_primary.ipv4) != (primary.ssid, primary.state, primary.ipv4):
            self.emit("scoutstatus", "比较期间主网卡连接已变化，请重新比较")
            return
        if best.ssid == primary.ssid and primary.state == 1 and primary.ipv4:
            self.emit("scoutstatus", "当前主用网络已是本轮最佳结果，无需更换")
            return
        if time.time()-best.measured_at > self.config["candidate_max_age_seconds"]:
            self.emit("scoutstatus", "最佳结果已过期，请缩小勾选范围后重新比较")
            return
        if automatic:
            current = next((r for r in results if r.ssid == primary.ssid and r.online), None) if primary.state == 1 and primary.ipv4 else None
            if current:
                if best.score-current.score < self.config["quick_switch_margin"]:
                    self.emit("scoutstatus", "候选优势较小，保持当前连接，避免反复切换")
                    return
                if time.monotonic() < self.next_auto_switch:
                    self.emit("scoutstatus", "切换间隔内，暂时保持当前连接")
                    return
            ticket = self.control.queue_automatic(best.ssid, primary.ssid, scope.generation,
                                                   best.row(), self.config["proposal_lifetime_seconds"])
            if ticket:
                self.next_auto_switch = time.monotonic()+self.config["quick_switch_interval_seconds"]
                self.emit("automatic_switch", best.row())
                self.emit("scoutstatus", f"本轮最佳 {best.ssid}，等待主用 {primary.name} 自动切换")
            return
        current = next((r for r in results if r.ssid == primary.ssid), None)
        if primary.state != 1 or not primary.ipv4:
            current = QualityResult(primary.ssid, primary.name, primary.guid, 0, False, measured_at=time.time())
        reason = self.manual.reason(best, current)
        if reason:
            self.emit('scoutstatus', reason)
            self.emit('log', '手动评估：'+reason)
            return
        proposal = self.control.propose(best.ssid, primary.ssid, scope.generation, best.row(), self.config["proposal_lifetime_seconds"])
        if proposal:
            self.manual.prompted(best.ssid)
            self.emit("proposal", asdict(proposal))
            self.emit("scoutstatus", f"推荐 {best.ssid}，等待你确认是否立即更换")
