"""Explicit survey on the configured primary. No background authorization or route writes."""
from network_policy import allowed, connect_candidate, restore_connection, trusted_open
import threading

from bandwidth import DownloadBudget
from hotspot import HotspotStop, connected_hotspot
from manual_review import ManualReview
from route_policy import pause_reason
from scout import wait_connected
from winwifi import InstanceLock, Native, NetworkUnavailable


def rank(row):
    return row.score + min(20, row.download_mbps or 0)


def quality_hint(row, config):
    reasons = []
    if not row.stable:
        reasons.append('稳定性偏低或数据不全')
    if config['manual_download_enabled']:
        if row.download_mbps is None:
            reasons.append('下载速度未知')
        elif row.download_mbps < config['manual_min_download_mbps']:
            reasons.append('下载速度偏低')
    return '，'.join(reasons)


def describe(row):
    def fmt(value, unit):
        return '未知' if value is None else f'{value:.1f}{unit}'
    return (f'{row.ssid}  ·  信号 {row.signal}%  ·  丢包 {fmt(row.loss_pct, "%")}  ·  '
            f'延迟 {fmt(row.latency_ms, " ms")}  ·  抖动 {fmt(row.jitter_ms, " ms")}  ·  '
            f'下载 {fmt(row.download_mbps, " Mbps")}  ·  综合 {rank(row):.1f} 分')


class PrimarySurvey:
    def __init__(self, engine, ask):
        self.engine = engine
        self.cfg, self.emit, self.cancel = engine.config, engine.emit, engine.stop
        self.review = ManualReview(self.cfg, survey=True, rank_online=True)
        self.ask = ask
        self.changed = False
        self.committed = False
        self.restore_failed = False

    def run(self):
        with InstanceLock(), Native() as native:
            return self.evaluate(native)

    def log(self, line):
        self.emit('log', line)

    def current(self):
        return self.engine.snapshot(self.native, self.primary.guid)

    def protected(self):
        return connected_hotspot(self.native.adapters(), self.cfg) is not None

    def connect(self, name, stop, force=False, *, trial=False):
        if stop.is_set() or self.protected():
            return None
        current = self.current()
        if not current:
            raise RuntimeError('主网卡已拔出或不可用')
        if not force and current.state == 1 and current.ssid == name and current.ipv4:
            return current
        connect = restore_connection if force else connect_candidate
        try:
            connect(self.native, self.primary.guid, name, self.cfg)
        except NetworkUnavailable:
            self.native.scan(self.primary.guid)
            if stop.wait(self.cfg['scan_wait_seconds']) or self.protected():
                return None
            connect(self.native, self.primary.guid, name, self.cfg)
        self.changed = True
        cfg = self.review.config if trial else self.cfg
        ready = wait_connected(self.native, self.primary.guid, name, cfg['connect_timeout_seconds'], stop)
        if ready or not trial or stop.is_set():
            return ready
        # Check the deadline boundary once more after the final polling sleep.
        latest = self.current()
        if latest and latest.state == 1 and latest.ssid == name:
            if latest.ipv4:
                return latest
            raise RuntimeError('已连接 Wi-Fi，但等待 IPv4 地址超时')
        raise RuntimeError('等待连接到目标 Wi-Fi 超时')

    def restore(self):
        # Cancelling a test must not cancel the restoration itself.
        if not self.changed or self.committed:
            return
        self.changed = False
        try:
            current = self.current()
            if not current:
                raise RuntimeError('主网卡不可用')
            if self.protected():
                self.log('检测到保护热点，停止操作并保留热点连接。')
                return
            if self.original:
                self.log(f'正在恢复 {self.original}…')
                cleanup = HotspotStop(threading.Event(), self.native, self.cfg)
                # Supersede any outstanding asynchronous WLAN connection request.
                restored = self.connect(self.original, cleanup, force=True)
                if not restored:
                    raise RuntimeError('等待原网络或地址超时')
                self.log(f'已重新接入 {self.original} 并取得 IP 地址。')
            else:
                self.native.disconnect(self.primary.guid)
                self.log('评测前未连接，已结束临时连接。')
        except Exception as exc:
            self.restore_failed = True
            self.log(f'原连接未能恢复，请检查系统 Wi-Fi。{exc}')
        finally:
            self.changed = False

    def evaluate(self, native):
        self.native = native
        self.primary, scout = self.engine.select_roles(native.adapters(), primary_only=True)
        self.original = self.primary.ssid if self.primary.state == 1 else ''
        self.stop = HotspotStop(self.cancel, native, self.cfg)
        if self.stop.is_set():
            return '已取消或正在使用保护热点'
        reason = pause_reason(native, self.primary, scout or self.primary, config=self.cfg)
        if reason:
            return reason
        self.log(f'评测网卡 {self.primary.name}  ·  原连接 {self.original or "未连接"}')
        self.log('正在扫描已保存或信任的网络，接下来会逐个连接，期间上网可能中断。')
        native.scan(self.primary.guid)
        if self.stop.wait(self.cfg['scan_wait_seconds']):
            return '已取消或检测到保护热点'
        rows = native.visible_networks(self.primary.guid)
        names = set()
        for row in rows:
            name = row['ssid']
            if not self.engine.pattern.fullmatch(name):
                continue
            if name in self.cfg['protected_hotspot_ssids']:
                self.log(f'{name} 已跳过，属于保护热点。')
            elif not allowed(row, self.cfg):
                self.log(f'{name} 已跳过，无法连接、未保存配置或未信任此开放网络。')
            else:
                names.add(name)
        targets = sorted(names, key=lambda s: (s != self.original, s))
        total = len(targets)
        if not total:
            return '本次未发现可连接的网络'
        if (self.original and any(name != self.original for name in targets)
                and not trusted_open(self.cfg, self.original)
                and not any(r['ssid'] == self.original and r.get('profile') for r in rows)):
            return '无法确认能恢复当前连接。请先在 Windows 保存当前网络，或使用检测网卡进行评测。'
        self.log(f'共 {total} 个网络，每网观察 {self.cfg["survey_observe_seconds"]:g} 秒，连接和测速另计。')
        if self.cfg['manual_download_enabled']:
            self.log(f'联网验证通过后，每个网络测速最多 2 MiB，本次下载样本上限 {total*2} MiB。')
        self.log('按综合分比较通过联网验证的网络。丢包、延迟和速度影响排名，同分优先保留原连接。')
        results, budget = [], DownloadBudget()
        try:
            for i, name in enumerate(targets):
                if self.stop.is_set():
                    break
                self.emit('progress', (i, total, f'正在评测 {name}'))
                self.log(f'[{i+1}/{total}] 连接并测试 {name}')
                if self.cfg['manual_download_enabled'] and budget.remaining < 2*1024*1024:
                    self.log('本批已达到 8 MiB 测速上限，稍后继续下一批。')
                    if self.stop.wait(self.cfg['manual_compare_interval_seconds']):
                        break
                    budget = DownloadBudget()
                try:
                    adapter = self.connect(name, self.stop, trial=True)
                    if self.stop.is_set():
                        break
                    if not adapter:
                        raise RuntimeError('等待连接或获取地址超时')
                    row = self.review.assess(native, adapter, self.engine.quality, self.stop, budget,
                                             lambda k, v: self.log(v))
                    if self.stop.is_set():
                        break
                    if row is None:
                        raise RuntimeError('本次未得到完整结果')
                    self.emit('measurement', row.row())
                    if row.online:
                        results.append(row)
                        self.log(describe(row))
                        self.log(row.note)
                    else:
                        self.log(f'{name} 未通过联网验证，不计入排名。{row.note}')
                except Exception as exc:
                    self.log(f'{name} 评测失败，继续下一项。{exc}')
                self.emit('progress', (i+1, total, f'已完成 {i+1}/{total}'))
        finally:
            self.restore()
        if self.restore_failed:
            return '恢复原连接失败，请查看日志'
        if self.stop.is_set() or self.protected():
            return '评测已取消或检测到保护热点'
        self.log(f'共测试 {total} 个网络，{len(results)} 个通过联网验证，{total-len(results)} 个未完成或未通过验证。')
        results.sort(key=lambda r: (rank(r), r.ssid == self.original), reverse=True)
        self.emit('ranking', (results[0] if results else None, len(results), total))
        if not results:
            return f'本轮 {total} 个网络均未通过联网验证或未完成测试，无法排名'
        for index, row in enumerate(results, 1):
            self.log(f'第 {index} 名  {describe(row)}')
        best = results[0]
        hint = quality_hint(best, self.cfg)
        if hint:
            self.log(f'本轮第一名 {best.ssid} 仍有局限：{hint}。')
        before = self.current()
        if not before:
            return '主网卡已不可用，已取消切换'
        if best.ssid == self.original:
            if before.state != 1 or before.ssid != best.ssid or not before.ipv4:
                return '原连接已变化，未自动切换，请检查当前连接'
            result = '是本轮唯一通过联网验证的网络' if len(results) == 1 else '本轮综合分最高'
            return f'当前网络 {best.ssid} {result}，继续使用' + (f' · {hint}' if hint else '')
        if len(results) == 1:
            self.log(f'只有 {best.ssid} 通过联网验证，无法与其他网络比较。')
        if not self.ask(best, self.original, self.stop):
            current = self.current()
            if current and current.state == 1 and current.ssid:
                return f'未切换，评测结束时连接的是 {current.ssid}'
            return '未切换，评测结束时未检测到主网卡连接'
        fresh = self.current()
        if (self.stop.is_set() or self.protected() or not fresh or
                (fresh.state, fresh.ssid, fresh.ipv4) != (before.state, before.ssid, before.ipv4)):
            return '连接已变化或评测已取消，未切换'
        try:
            self.log(f'已确认，正在连接并复查 {best.ssid}…')
            ready = self.connect(best.ssid, self.stop)
            if not ready or self.stop.is_set() or not self.engine.probe.check(ready, self.stop).ok:
                return '最佳网络联网复查失败，已尝试恢复原连接'
            if self.stop.is_set() or self.protected():
                return '已取消切换或检测到保护热点'
            final = self.current()
            if not final or (final.state, final.ssid, final.ipv4) != (1, best.ssid, ready.ipv4):
                return '联网复查期间连接变化，已尝试恢复原连接'
            self.committed = True
            return f'已切换到 {best.ssid} 并通过联网验证'
        finally:
            self.restore()
