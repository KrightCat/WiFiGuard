"""主用网卡与检测网卡分工，保护热点连接期间临时提升热点网卡。"""
from network_policy import choose_roles, restore_connection
from dataclasses import asdict
import json
import os
import time

from scout import CandidateCache, ScoutWorker, VerifiedNetwork, wait_connected
from winwifi import is_admin
from link_watch import join, link_timeout
from route_policy import pause_reason
from hotspot import connected_hotspot, HotspotStop
from policy import ScopeStop
from game_recovery import GameRecovery
from device_watch import MonitorPaused, require_radio


class SessionStop:
    """A session can end without clearing or setting the user's stop event."""
    def __init__(self, outer):
        self.outer = outer
        self.closed = False

    def is_set(self):
        return self.closed or self.outer.is_set()

    def wait(self, seconds):
        return self.closed or self.outer.wait(seconds) or self.closed


def link_key(adapter):
    return adapter.guid, adapter.index, adapter.state, adapter.ssid, adapter.ipv4


class FixedMonitor:
    scout_factory = ScoutWorker

    def select_roles(self, adapters, *, primary_only=False):
        resolved = choose_roles(self.config, adapters)
        if resolved is not self.config:
            if not resolved['primary_interface']:
                raise MonitorPaused('等待接入无线网卡')
            if resolved['scout_interface'] or primary_only:
                if self.config is self.default_config:
                    self.default_config = resolved
                self.config = resolved
            else:
                raise MonitorPaused('双网卡监控需要两张无线网卡，正在等待第二张网卡接入')

        def find(key):
            if not self.config[key]:
                raise MonitorPaused('请接入第二张无线网卡')
            name = self.config[key].casefold()
            matches = [a for a in adapters if a.name.casefold() == name or a.guid.casefold() == name.strip("{}")]
            if not matches:
                from adapter_recovery import find_role
                rebound = find_role(self.root, self.config[key], adapters)
                if rebound:
                    matches = [rebound]
            if not matches:
                raise MonitorPaused(f"等待 {self.config[key]} 重新接入", missing=self.config[key])
            if len(matches) != 1:
                raise RuntimeError(f"找不到配置的网卡 {self.config[key]}，请检查 config.json 的 {key}")
            return matches[0]
        primary = find("primary_interface")
        try:
            scout = find("scout_interface")
        except RuntimeError:
            if primary_only:
                return primary, None
            raise
        if primary.guid == scout.guid:
            raise RuntimeError("主用网卡和检测网卡必须是两张不同的网卡")
        return primary, scout

    def roles(self, primary, scout):
        self.emit("roles", {"primary": asdict(primary), "scout": asdict(scout)})

    def last_ssid(self, primary):
        if primary.ssid:
            return primary.ssid
        path = self.root / "runtime" / "last-primary.json"
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            if row.get("guid") == primary.guid and self.pattern.fullmatch(row.get("ssid", "")):
                return row["ssid"]
        except (OSError, ValueError):
            pass
        return ""

    def remember_primary(self, primary):
        if primary.ssid and self.pattern.fullmatch(primary.ssid):
            path = self.root / "runtime" / "last-primary.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"guid": primary.guid, "ssid": primary.ssid}), encoding="utf-8")
            os.replace(temporary, path)

    def repair_primary(self, native, primary, candidate, cache, scout, approval=None,
                       recovery_generation=None, verified_scout=None):
        operation = HotspotStop(self.stop, native, self.config, self.control)
        if operation.is_set():
            return False
        if not self.pattern.fullmatch(candidate.ssid) or candidate.ssid in self.config["protected_hotspot_ssids"]:
            self.log(f"跳过 {candidate.ssid}：不符合候选网络规则或属于保护热点。")
            cache.fail(candidate.ssid, self.config["cooldown_seconds"])
            return False
        previous_ssid = primary.ssid if primary.state == 1 else ""
        automatic = approval is not None and self.control.snapshot().mode == "quick"
        self.status(f"正在修复 {primary.name} · 连接 {candidate.ssid}")
        self.log(f"让主用网卡 {primary.name} 连接已验证备用 {candidate.ssid}，不交换网卡角色。")
        try:
            pair = self.select_roles(native.adapters())
            if pair[0].guid != primary.guid or pair[0].index != primary.index:
                return False
            require_radio(native, *pair)
            if operation.is_set():
                return False
            native.radio_on(primary.guid)
            if self.stop.is_set():
                return False
            with self.control.lock:
                latest = native.adapters()
                if operation.is_set() or connected_hotspot(latest, self.config):
                    return False
                fresh, detector = self.select_roles(latest)
                if (fresh.guid, fresh.index) != (primary.guid, primary.index) or detector.guid != pair[1].guid:
                    return False
                if approval:
                    if (not self.control.current(approval.generation) or self.control.snapshot().mode not in ("stable", "fast", "quick")
                            or time.monotonic() > approval.expires_at or not fresh or fresh.ssid != approval.primary_ssid
                            or time.time()-approval.metrics["measured_at"] > self.config["candidate_max_age_seconds"]):
                        self.log("模式、连接或比较结果已变化，取消本次切换。")
                        return False
                elif recovery_generation is not None:
                    scope = self.control.snapshot()
                    if (scope.mode != 'fast' or scope.generation != recovery_generation
                            or candidate.ssid not in scope.selected or link_key(fresh) != link_key(primary)
                            or verified_scout is None or link_key(detector) != link_key(verified_scout)
                            or detector.ssid != candidate.ssid or pause_reason(native, fresh, detector, config=self.config)
                            or time.monotonic()-candidate.verified_at > self.config['candidate_max_age_seconds']):
                        return False
                elif self.control.snapshot().mode != "stable" or link_key(fresh) != link_key(primary):
                    self.log("模式或主网连接已变化，取消本次自动修复。")
                    return False
                if operation.is_set():
                    return False
                join(native, primary.guid, candidate.ssid, self.emit, config=self.config, scope=self.control.snapshot())
            ready = wait_connected(native, primary.guid, candidate.ssid,
                                   self.config["connect_timeout_seconds"], operation)
            if operation.is_set():
                self.log("已停止修复，保留主网卡当前连接状态。")
                return False
            if not ready:
                raise link_timeout(native, primary.guid, candidate.ssid, self.emit)
            result = self.probe.check(ready, operation)
            if operation.is_set() or connected_hotspot(native.adapters(), self.config):
                return False
            if not result.ok:
                raise RuntimeError("主网卡验证未通过：" + result.detail)
            self.set_priority(native, ready, 10)
            cache.set_primary(ready.ssid)
            self.remember_primary(ready)
            self.connection(ready)
            self.log(f"{primary.name} 已连接 {ready.ssid} 并通过联网验证；主用角色保持不变。")
            if native.best_interface() == ready.index:
                self.status(f"监控中 · {primary.name} 已恢复上网")
            else:
                self.status(f"{primary.name} 已联网 · 系统当前出口为其他网卡/VPN")
            self.emit("candidate", None)
            scout.request()
            return True
        except MonitorPaused:
            raise
        except Exception as exc:
            cache.fail(candidate.ssid, self.config["cooldown_seconds"])
            self.emit("candidate", None)
            self.log(f"主网卡连接 {candidate.ssid} 失败：{exc}")
            if automatic and previous_ssid and not operation.is_set():
                try:
                    with self.control.lock:
                        if not self.control.current(approval.generation) or operation.is_set() or connected_hotspot(native.adapters(), self.config):
                            return False
                        restore_connection(native, primary.guid, previous_ssid, self.config)
                    restored = wait_connected(native, primary.guid, previous_ssid, self.config["connect_timeout_seconds"], operation)
                    if restored and not operation.is_set() and self.probe.check(restored, operation).ok:
                        cache.set_primary(restored.ssid)
                        self.connection(restored)
                        self.status(f"切换未成功，已恢复 {previous_ssid}")
                    else:
                        self.log("原网络恢复尚未通过验证，等待下一轮检测。")
                except Exception as rollback_error:
                    self.log(f"恢复原网络失败：{rollback_error}")
            scout.request()
            return False

    def recover_manual(self, native, primary, scout_adapter, cache, scout, *, confirmed_outage=False):
        scope = self.control.snapshot()
        if self.control.game_active or scope.mode != 'fast' or (primary.state == 1 and primary.ipv4 and not confirmed_outage):
            return False
        operation = HotspotStop(ScopeStop(self.stop, self.control, scope.generation), native, self.config, self.control)
        selected = {s for s in scope.selected if self.pattern.fullmatch(s)
                    and s not in self.config.get('protected_hotspot_ssids', [])}
        if not selected:
            self.status('手动断线恢复：请先勾选可用的网络')
            return False
        self.status(f'手动断线恢复：正在验证勾选网络，联网通过后自动连接 {primary.name}')
        while not operation.is_set():
            if self.control.scout_lock.acquire(timeout=0.1):
                break
        else:
            return False
        try:
            if operation.is_set(): return False
            native.scan(scout_adapter.guid)
            if operation.wait(self.config['scan_wait_seconds']): return False
            visible = sorted(native.candidates(scout_adapter.guid), key=lambda c: -c.signal)
            eligible = [c for c in visible if c.ssid in selected and cache.allowed(c.ssid)
                        and (not confirmed_outage or c.ssid != primary.ssid)]
            for item in eligible[:self.config['max_candidates_per_round']]:
                if operation.is_set(): return False
                fresh_primary = next((a for a in native.adapters() if a.guid == primary.guid), None)
                if not fresh_primary or link_key(fresh_primary) != link_key(primary): return False
                try:
                    current = next((a for a in native.adapters() if a.guid == scout_adapter.guid), None)
                    if not current or current.index != scout_adapter.index: return False
                    if current.state != 1 or not current.ipv4 or current.ssid != item.ssid:
                        latest = native.adapters()
                        if operation.is_set() or connected_hotspot(latest, self.config): return False
                        pair = self.select_roles(latest)
                        if any((a.guid, a.index) != (b.guid, b.index) for a,b in zip(pair, (primary, scout_adapter))): return False
                        if link_key(pair[0]) != link_key(primary) or pause_reason(native, *pair, config=self.config): return False
                        require_radio(native, *pair)
                        if operation.is_set(): return False
                        join(native, current.guid, item.ssid, self.emit, config=self.config, scope=scope)
                        current = wait_connected(native, current.guid, item.ssid, self.config['connect_timeout_seconds'], operation)
                        if not current and not operation.is_set():
                            raise link_timeout(native, scout_adapter.guid, item.ssid, self.emit)
                    if operation.is_set(): return False
                    if not current or not self.probe.check(current, operation).ok:
                        raise RuntimeError('联网验证失败')
                    if operation.is_set(): return False
                    candidate = VerifiedNetwork(item.ssid, item.signal, time.monotonic())
                    if confirmed_outage:
                        # Testing the other adapter may take long enough for the primary to recover.
                        latest = native.adapters()
                        fresh, detector = self.select_roles(latest)
                        if (link_key(fresh) != link_key(primary) or link_key(detector) != link_key(current)
                                or operation.is_set() or connected_hotspot(latest, self.config)
                                or pause_reason(native, fresh, detector, config=self.config)):
                            return False
                        if self.probe.check(fresh, operation).ok:
                            self.status(f"手动模式 · {fresh.name} 联网已恢复，保留当前连接")
                            self.log(f"{fresh.name} 切换前复测已联网，取消本次断网恢复。")
                            return True
                        if operation.is_set():
                            return False
                    self.log(f'断线恢复：{item.ssid} 已通过联网验证，自动恢复主用；不等待优选测速或推荐冷却。')
                    if self.repair_primary(native, primary, candidate, cache, scout,
                                           recovery_generation=scope.generation, verified_scout=current):
                        return True
                except MonitorPaused:
                    raise
                except Exception as exc:
                    self.log(f'断线恢复候选 {item.ssid} 未通过：{exc}')
                cache.fail(item.ssid, self.config['cooldown_seconds'])
            self.status('手动断线恢复：勾选范围暂无验证可用的网络，稍后重试')
            return False
        except MonitorPaused:
            raise
        except (OSError, RuntimeError) as exc:
            self.log(f'断线恢复暂未完成，稍后重试：{exc}')
            return False
        finally:
            self.control.scout_lock.release()

    def monitor(self, native):
        from engine import MetricJournal
        if not is_admin():
            raise RuntimeError("请先以管理员身份启动，才能固定主网卡并自动切换")
        inherited = getattr(self, 'initial_journal', None)
        if not inherited and (self.root / "runtime" / "metrics.json").exists():
            raise RuntimeError("上次设置尚未恢复，请先点击“恢复设置”")
        try:
            primary, scout_adapter = self.select_roles(native.adapters())
        except OSError as exc:
            raise MonitorPaused(f"网卡暂时无法读取，正在重试（{exc}）") from exc
        require_radio(native, primary, scout_adapter)
        primary_guid, scout_guid = primary.guid, scout_adapter.guid
        cache = CandidateCache(self.config["candidate_max_age_seconds"])
        cache.sync_primary(primary)
        journal = inherited or MetricJournal(self.root / "runtime" / "metrics.json", native, self.emit)
        self.initial_journal = None
        scout = None
        scout_stop = SessionStop(self.stop)
        suspended = False
        previous_link = None
        game_epoch = self.control.game_epoch
        game = GameRecovery(self, native, journal, primary, scout_adapter)
        failures, initialized, previous_pause = 0, False, False
        last_quality = 0
        remembered_primary = primary.ssid
        hotspot_mode = False
        hotspot_missing = 0
        hotspot_priority = None
        next_hotspot_attach = 0
        hotspot_attach_note = ''
        self.roles(primary, scout_adapter)
        self.connection(primary)
        self.remember_primary(primary)
        self.log(f"固定主用：{primary.name}；固定检测：{scout_adapter.name}。不会跟随 Windows 自动交换角色。")
        try:
            while not self.stop.is_set():
                try:
                    items = {a.guid: a for a in native.adapters()}
                except OSError as exc:
                    raise MonitorPaused(f"网卡暂时无法读取，正在重试（{exc}）") from exc
                self.emit("adapters", [asdict(a) for a in items.values()])
                current_primary = items.get(primary_guid)
                current_scout = items.get(scout_guid)
                for current, original in ((current_primary, primary), (current_scout, scout_adapter)):
                    if not current:
                        raise MonitorPaused(f"等待 {original.name} 重新接入", missing=original.name)
                    if current.index != original.index:
                        raise MonitorPaused(f"{current.name} 的接口编号已变化，正在重新识别")
                require_radio(native, current_primary, current_scout)
                if self.stop.is_set():
                    break
                if game_epoch != self.control.game_epoch:
                    game_epoch = self.control.game_epoch
                    failures = 0
                    with cache.lock:
                        cache.entries.clear()
                        cache.cooldown.clear()
                if self.control.game_active:
                    game.tick(current_primary, current_scout)
                    self.stop.wait(1)
                    continue
                if game.engaged:
                    if not game.finish(current_primary, current_scout):
                        self.stop.wait(1)
                        continue
                    hotspot_priority = None
                mode = self.control.snapshot().mode
                observed = (link_key(current_primary), mode)
                if previous_link != observed:
                    failures = 0
                    previous_link = observed
                hotspot = connected_hotspot(list(items.values()), self.config)
                if hotspot:
                    self.control.protect_hotspot(True)
                    hotspot_missing = 0
                    if not hotspot_mode:
                        self.log(f'已连接保护热点 {hotspot.ssid}：暂停比较、下载测速和自动切换。')
                        self.emit('proposal_invalid', None)
                        self.emit('hotspot', True)
                        self.emit('candidate', None)
                        hotspot_mode = True
                    if not journal.saved:
                        journal.save(list(items.values()))
                    # Keep the original hotspot adapter preference across a temporary role swap.
                    hotspot_card = current_primary if self.config.get('hotspot_interface') else current_scout
                    if (hotspot.guid != hotspot_card.guid
                            and time.monotonic() >= next_hotspot_attach):
                        next_hotspot_attach = time.monotonic()+60
                        try:
                            with self.control.scout_lock:
                                if self.control.game_active or self.stop.is_set():
                                    continue
                                native.radio_on(hotspot_card.guid)
                                row = next((r for r in native.visible_networks(hotspot_card.guid) if r['ssid'] == hotspot.ssid), None)
                                if not row or not row.get('profile') or row.get('open'):
                                    raise RuntimeError(f'请先用 {hotspot_card.name} 手动连接一次此热点以保存凭据')
                                if self.control.game_active or self.stop.is_set():
                                    continue
                                native.connect_saved(hotspot_card.guid, hotspot.ssid, secure=True)
                                hotspot_attach_note = f'正在让 {hotspot_card.name} 接入热点；保留现有热点连接'
                        except Exception as exc:
                            hotspot_attach_note = str(exc)
                            self.log('热点接入提示：'+hotspot_attach_note)
                    other = current_primary if hotspot.guid == scout_guid else current_scout
                    key = (hotspot.guid, hotspot.index, other.index if other else None)
                    if key != hotspot_priority:
                        if other:
                            self.set_priority(native, other, 5000)
                        self.set_priority(native, hotspot, 10)
                        hotspot_priority = key
                        self.log(f'热点优先：{hotspot.name}，热点断开后恢复 {primary.name}。')
                    self.roles(hotspot, other or (primary if hotspot.guid == scout_guid else scout_adapter))
                    self.connection(hotspot)
                    self.status(f'热点保护中 · 主用 {hotspot.name} · 不自动切换')
                    note = '热点保护中：比较与下载测速已暂停' if hotspot.guid == scout_guid else hotspot_attach_note or '保留当前热点连接'
                    if native.best_interface() not in (None, primary.index, scout_adapter.index):
                        note += '；当前使用虚拟出口，代理若固定网卡需在代理中调整'
                    self.emit('scoutstatus', note)
                    failures = 0
                    self.stop.wait(1)
                    continue
                if hotspot_mode or self.control.hotspot_active:
                    # Do not bounce roles during a brief reassociation/DHCP transition.
                    hotspot_missing += 1
                    if hotspot_missing < 3:
                        self.status(f'热点暂时断开，等待确认后恢复 {primary.name}')
                        self.stop.wait(1)
                        continue
                    if journal.saved:
                        self.set_priority(native, current_scout, 5000)
                        self.set_priority(native, current_primary, 10)
                    self.control.protect_hotspot(False)
                    self.emit('hotspot', False)
                    self.emit('proposal_invalid', None)
                    with cache.lock:
                        cache.entries.clear()
                        cache.cooldown.clear()
                    self.log(f'热点已断开，恢复主用 {current_primary.name} 和原来的监控模式；重新验证候选。')
                    hotspot_mode, hotspot_priority = False, None
                    next_hotspot_attach, hotspot_attach_note = 0, ''
                    if scout:
                        scout.request()
                primary = current_primary
                cache.sync_primary(primary)
                scout_adapter = current_scout
                self.roles(primary, scout_adapter)
                self.connection(primary)
                reason = pause_reason(native, primary, scout_adapter, config=self.config)
                if reason:
                    failures = 0
                    if previous_pause != reason:
                        self.log(reason)
                        self.emit("scoutstatus", reason)
                    previous_pause = reason
                    self.status("已暂停 · " + reason)
                    self.stop.wait(self.config["healthy_interval_seconds"])
                    continue
                if previous_pause:
                    self.log("出口检查通过，恢复主网卡检测与定时比较。")
                    if scout:
                        scout.request()
                previous_pause = False
                if self.control.game_active:
                    continue
                if not initialized:
                    journal.save([primary, scout_adapter])
                    # 检测网卡先降优先级，主用网卡再置前；不先断开现有连接。
                    if not inherited:
                        self.set_priority(native, scout_adapter, 5000)
                        self.set_priority(native, primary, 10)
                    initialized = True
                    scout = self.scout_factory(native, primary, scout_adapter, self.config,
                                               self.pattern, self.probe, scout_stop, cache, self.emit)
                    scout.control = self.control
                    scout.quality = self.quality
                    scout.wake = self.control.wake
                    scout.start()
                    self.log("后台候选探测已启动，检测网卡不会抢占主网卡的默认出口。")
                disconnected = primary.state != 1 or not primary.ipv4
                recovering = mode == 'fast' and (disconnected or failures >= self.config['failure_threshold'])
                if recovering != self.control.recovering:
                    self.control.set_recovering(recovering)
                    self.emit('proposal_invalid', None)
                if recovering and disconnected:
                    recovered = self.recover_manual(native, primary, scout_adapter, cache, scout)
                    if self.control.game_active:
                        continue
                    if recovered:
                        self.control.set_recovering(False)
                    self.stop.wait(self.config['disconnected_retry_seconds'] if recovered else self.config['retry_interval_seconds'])
                    continue
                approval = self.control.take_approved()
                if approval:
                    if approval.primary_ssid != primary.ssid or time.time()-approval.metrics["measured_at"] > self.config["candidate_max_age_seconds"]:
                        self.log("主网卡或候选状态已变化，本次确认作废，请重新比较。")
                        self.emit("proposal_invalid", None)
                    else:
                        metric = approval.metrics
                        candidate = VerifiedNetwork(approval.ssid, metric["signal"], time.monotonic(),
                                                    metric.get("latency_ms") or 0, metric.get("loss_pct"),
                                                    metric.get("jitter_ms"), metric.get("score"))
                        self.repair_primary(native, primary, candidate, cache, scout, approval)
                        failures = 0
                        continue
                operation = HotspotStop(self.stop, native, self.config, self.control)
                result = None if disconnected else self.probe.check(primary, operation)
                if operation.is_set():
                    continue
                if self.stop.is_set():
                    break
                if self.control.snapshot().mode != mode:
                    failures = 0
                    continue
                # A name filter limits future candidates, never the health of a live connection.
                if result and result.ok:
                    if recovering:
                        self.control.set_recovering(False)
                    if failures:
                        self.log(f"{primary.name} 已恢复，保留主网卡原连接。")
                    failures = 0
                    if cache.primary_ssid != primary.ssid or remembered_primary != primary.ssid:
                        cache.set_primary(primary.ssid)
                        remembered_primary = primary.ssid
                        self.remember_primary(primary)
                        self.emit("candidate", None)
                        scout.request()
                    self.status(f"监控中 · 主用 {primary.name} 联网正常")
                    if self.quality and self.control.snapshot().mode == "stable" and time.monotonic()-last_quality >= self.config["quality_interval_seconds"]:
                        metrics = self.quality.measure(native, primary, operation, result)
                        last_quality = time.monotonic()
                        if metrics:
                            self.emit("quality", metrics.row())
                    self.stop.wait(self.config["healthy_interval_seconds"])
                    continue
                failures += 1
                if disconnected:
                    if failures == 1 or failures % 15 == 0:
                        self.log(f"主用 {primary.name} 已断开/无地址，等待检测网卡验证可用网络（包括原网络）后重连。")
                else:
                    failures = min(failures, self.config["failure_threshold"])
                    self.log(f"主用 {primary.name} 联网失败 {failures}/{self.config['failure_threshold']}：{result.detail}")
                    self.status(f"确认主网卡断网 · {failures}/{self.config['failure_threshold']}")
                    if failures < self.config["failure_threshold"]:
                        self.stop.wait(self.config["failure_interval_seconds"])
                        continue
                if mode == "fast":
                    self.control.set_recovering(True)
                    self.emit('proposal_invalid', None)
                    self.log(f"手动模式 · {primary.name} 持续无法联网，只验证勾选的备用网络。")
                    restored = self.recover_manual(native, primary, scout_adapter, cache, scout, confirmed_outage=True)
                    if self.control.game_active:
                        continue
                    if restored:
                        failures = 0
                        self.control.set_recovering(False)
                    self.stop.wait(self.config['disconnected_retry_seconds'] if restored else self.config['retry_interval_seconds'])
                    continue
                if self.control.snapshot().mode == "quick":
                    self.status(f"快速模式 · {primary.name} 等待完整一轮比较后的最佳网络")
                    self.stop.wait(self.config["disconnected_retry_seconds"])
                    continue
                candidate = cache.best()
                if not candidate:
                    self.status(f"{primary.name} 待修复 · 检测网卡正在验证备用")
                    scout.request()
                    self.stop.wait(self.config["disconnected_retry_seconds"])
                    continue
                if self.repair_primary(native, primary, candidate, cache, scout):
                    failures = 0
                self.stop.wait(self.config["disconnected_retry_seconds"])
        except MonitorPaused:
            suspended = True
            raise
        except OSError as exc:
            if getattr(exc, 'winerror', None) not in (6, 21, 31, 55, 995, 1062, 1167, 1168, 1722, -2144067582):
                raise
            suspended = True
            raise MonitorPaused(f"无线接口暂不可用，正在重新识别（{exc}）") from exc
        finally:
            # Stop this scout before closing its WLAN handle. Never clear a concurrent user stop.
            scout_stop.closed = True
            self.control.hold_scout(False)
            self.control.cancel_pending()
            self.control.set_recovering(False)
            self.control.protect_hotspot(False)
            self.emit('hotspot', False)
            try:
                if scout:
                    scout.join()
            finally:
                if journal.saved and not suspended:
                    if getattr(self.control, 'priority_request', None):
                        self.initial_journal = journal
                    else:
                        try:
                            journal.restore()
                        except (RuntimeError, OSError) as exc:
                            if not getattr(self.stop, 'reason', ''):
                                raise
                            self.log(f'USB 共享接通时网卡暂不可用，保留恢复记录。{exc}')
                            raise MonitorPaused('等待 Wi-Fi 网卡就绪后恢复优先级') from exc
            if self.initial_journal:
                self.status("已暂停检测，正在核对目标网卡…")
            elif suspended:
                self.emit('proposal_invalid', None)
                self.emit('candidate', None)
            else:
                self.status("监控已停止")
                self.log("监控已停止，恢复原网卡优先级，保留当前连接。")
