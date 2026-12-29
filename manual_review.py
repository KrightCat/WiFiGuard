"""Sustained manual-mode evaluation and conservative recommendation policy."""
from dataclasses import replace
import time
from quality import QualityResult, quality_score
from bandwidth import SmallDownload


class ManualReview:
    def __init__(self, config, *, survey=False, rank_online=False):
        # Only the explicit primary survey compares every verified connection.
        self.rank_online = rank_online
        self.survey = survey
        if survey:
            config = dict(config, manual_observe_seconds=config['survey_observe_seconds'],
                          connect_timeout_seconds=min(config['connect_timeout_seconds'], 8),
                          probe_budget_seconds=min(config['probe_budget_seconds'], 5),
                          quality_timeout_ms=min(config['quality_timeout_ms'], 400))
            self.survey_quality = None
        self.config = config
        self.downloader = SmallDownload(config)
        self.next_prompt = 0
        self.last_prompt = {}

    def assess(self, native, adapter, quality, stop, budget, emit):
        if self.survey:
            from probe import InternetProbe
            from quality import QualityProbe
            if self.survey_quality is None:
                self.survey_quality = QualityProbe(self.config, InternetProbe(self.config))
            quality = self.survey_quality
        started = time.monotonic()
        samples = []
        identity = (adapter.ssid, adapter.ipv4, adapter.index)
        window = self.config['manual_observe_seconds']

        def connected():
            current = next((a for a in native.adapters() if a.guid == adapter.guid), None)
            return (current is not None and current.state == 1 and
                    (current.ssid, current.ipv4, current.index) == identity)

        def failed(note):
            return QualityResult(adapter.ssid, adapter.name, adapter.guid, adapter.signal, False,
                                 measured_at=time.time(), note=note,
                                 observation_seconds=time.monotonic()-started, observations=len(samples))

        for number in range(3):
            target = started + number*window/2
            while time.monotonic() < target:
                if stop.wait(min(1, target-time.monotonic())):
                    return None
                if not connected():
                    return failed('观察期间断开或地址变化，不推荐')
            if stop.is_set():
                return None
            if not connected():
                return failed('连接已变化，不推荐')
            emit('scoutstatus', f'正在持续观察 {adapter.ssid}：第 {number+1}/3 次，至少 {window:g} 秒')
            result = quality.measure(native, adapter, stop)
            if result is None or stop.is_set():
                return None
            samples.append(result)
            if not result.online or not connected():
                return failed('连续联网验证未通过，不推荐')
            # Worst-of-three scoring cannot recover from a failed limit.
            if self.survey and not self.rank_online and (result.loss_pct is None or result.latency_ms is None
                    or result.jitter_ms is None or result.signal < self.config['minimum_signal_percent']
                    or result.loss_pct > self.config['manual_max_loss_percent']
                    or result.latency_ms > self.config['manual_max_latency_ms']
                    or result.jitter_ms > self.config['manual_max_jitter_ms']):
                return replace(result, stable=False, observations=len(samples),
                               observation_seconds=time.monotonic()-started,
                               note=f'第 {number+1} 次检测未达标或数据不足，提前结束本网络评测')

        def worst(field):
            values = [getattr(r, field) for r in samples]
            return max(values) if all(v is not None for v in values) else None

        def summary(speed=None, download_note=''):
            loss, latency, jitter = worst('loss_pct'), worst('latency_ms'), worst('jitter_ms')
            signal = min(r.signal for r in samples)
            # Background recommendations apply the signal threshold during observation.
            observed_signal = signal if self.rank_online else min(r.signal for r in samples[:3])
            stable = (loss is not None and loss <= self.config['manual_max_loss_percent']
                      and latency is not None and latency <= self.config['manual_max_latency_ms']
                      and jitter is not None and jitter <= self.config['manual_max_jitter_ms']
                      and observed_signal >= self.config['minimum_signal_percent'])
            status = '稳定性达标' if stable else ('质量偏低或数据不全，仍参与排名' if self.rank_online
                                                else '稳定性未达标或数据不足，不推荐')
            note = '连续三次联网验证；丢包/延迟/抖动取最差值；' + status
            if download_note:
                note += '；' + download_note
            return replace(samples[-1], loss_pct=loss, latency_ms=latency, jitter_ms=jitter,
                           signal=signal, score=quality_score(True, loss, latency, jitter, signal),
                           samples=sum(r.samples for r in samples), received=sum(r.received for r in samples),
                           observation_seconds=time.monotonic()-started, observations=len(samples),
                           stable=stable, download_mbps=speed, note=note)

        row = summary()
        if not self.config['manual_download_enabled'] or (not row.stable and not self.rank_online):
            return row
        emit('scoutstatus', f'{adapter.ssid} 已通过联网验证，进行两次 1 MiB 下载参考测试')
        speed, note = self.downloader.measure(adapter, stop, budget)
        if stop.is_set():
            return None
        if not connected():
            return failed('测速期间连接变化，不推荐')
        final = quality.measure(native, adapter, stop)
        if final is None or stop.is_set():
            return None
        if not self.rank_online and (not final.online or not connected() or final.loss_pct is None
                or final.loss_pct > self.config['manual_max_loss_percent']
                or final.latency_ms is None or final.latency_ms > self.config['manual_max_latency_ms']
                or final.jitter_ms is None or final.jitter_ms > self.config['manual_max_jitter_ms']):
            return replace(row, stable=False, download_mbps=speed, measured_at=time.time(),
                           note=row.note+'；下载后复测未达标，不推荐')
        if not final.online or not connected():
            return failed('下载后联网复查失败或连接变化，不参与推荐')
        samples.append(final)
        return summary(speed, note)

    def eligible(self, row):
        return (row.online and row.stable and row.observations >= 3
                and row.observation_seconds >= self.config['manual_observe_seconds']
                and (not self.config['manual_download_enabled'] or
                     row.download_mbps is not None and row.download_mbps >= self.config['manual_min_download_mbps']))

    def reason(self, best, current):
        if not self.eligible(best):
            return '候选尚未通过持续稳定性与下载评估，暂不推荐'
        now = time.monotonic()
        remaining = max(self.next_prompt-now,
                        self.last_prompt.get(best.ssid, -1e12)+self.config['manual_same_network_cooldown_seconds']-now)
        if remaining > 0:
            return f'推荐冷却中，约 {int(remaining+59)//60} 分钟后再考虑提醒'
        if current is None:
            return '缺少当前主用网络基线，暂不推荐'
        if not current.online:
            return ''
        if self.config['manual_download_enabled']:
            if current.download_mbps is None:
                # Unknown speed is not zero. An online but unstable baseline also needs
                # a valid speed before claiming a better overall experience.
                return '当前网络下载参考值未知，无法比较速度，暂不推荐'
            ratio = best.download_mbps / max(current.download_mbps, 0.01)
            faster = ratio >= self.config['manual_speed_advantage_ratio'] and best.score >= current.score-2
            steadier = best.score-current.score >= self.config['manual_score_margin'] and ratio >= 0.9
            if not (faster or steadier):
                return '候选优势不明显，保留当前网络'
        elif best.score-current.score < self.config['manual_score_margin']:
            return '稳定性与响应速度优势不足，保留当前网络'
        return ''

    def prompted(self, ssid):
        now = time.monotonic()
        self.next_prompt = now+self.config['manual_recommend_cooldown_seconds']
        self.last_prompt[ssid] = now
