"""断网切换状态机。修改策略通常只需改本文件或 config.json。"""
from __future__ import annotations

from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import re
import time

from network_policy import name_pattern
from controller import FixedMonitor
from game_watch import GameWatch
from game_scores import GameScores
from device_watch import DeviceWait, MonitorPaused, require_radio
from probe import InternetProbe
from policy import ModeControl
from quality import QualityProbe
from usb_pause import UsbStop, restore_initial, usb_reason, wait_for_usb
from winwifi import InstanceLock, Native, is_admin, validate_layouts

DEFAULTS = {
    "ssid_filter": "",
    "trusted_open_ssids": [],
    "primary_interface": "",
    "scout_interface": "",
    "protected_hotspot_ssids": [],
    "game_processes": [],
    "tunnel_interface": "",
    "tunnel_description": "",
    "scout_interval_seconds": 120,
    "candidate_max_age_seconds": 300,
    "scout_max_candidates_per_round": 3,
    "disconnected_retry_seconds": 2,
    "healthy_interval_seconds": 3,
    "failure_interval_seconds": 5,
    "failure_threshold": 3,
    "request_timeout_seconds": 2,
    "probe_budget_seconds": 14,
    "connect_timeout_seconds": 18,
    "scan_wait_seconds": 4,
    "retry_interval_seconds": 30,
    "cooldown_seconds": 300,
    "minimum_signal_percent": 15,
    "max_candidates_per_round": 8,
    "probe_hosts": ["www.baidu.com", "www.qq.com"],
    "dns_servers": ["223.5.5.5", "119.29.29.29"],
    "quality_targets": ["223.5.5.5", "119.29.29.29"],
    "quality_packets_per_target": 5,
    "quality_timeout_ms": 800,
    "quality_interval_seconds": 120,
    "proposal_lifetime_seconds": 120,
    "quick_switch_margin": 5,
    "quick_switch_interval_seconds": 120,
    "manual_observe_seconds": 60,
    "survey_observe_seconds": 8,
    "manual_compare_interval_seconds": 5,
    "manual_recommend_cooldown_seconds": 900,
    "manual_same_network_cooldown_seconds": 1800,
    "manual_max_loss_percent": 5,
    "manual_max_latency_ms": 150,
    "manual_max_jitter_ms": 30,
    "manual_score_margin": 10,
    "manual_speed_advantage_ratio": 1.25,
    "manual_min_download_mbps": 2,
    "manual_download_enabled": 0,
}


def load_config(path):
    from copy import deepcopy
    config = deepcopy(DEFAULTS)
    if Path(path).exists():
        values = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(values, dict):
            raise ValueError("config.json 必须是一个对象")
        unknown = values.keys() - config.keys()
        if unknown:
            raise ValueError("未知配置项：" + ", ".join(sorted(unknown)))
        config.update(values)
    for key in ("primary_interface", "scout_interface"):
        if not isinstance(config[key], str) or (config[key] and not config[key].strip()):
            raise ValueError(f"配置 {key} 必须是网卡名称、GUID 或空字符串")
    if config["primary_interface"] and config["primary_interface"].casefold().strip("{}") == config["scout_interface"].casefold().strip("{}"):
        raise ValueError("主用网卡和检测网卡不能相同")
    value = config['ssid_filter']
    if not isinstance(value, str) or len(value) > 128 or any(ord(c) < 32 for c in value):
        raise ValueError('网络名称筛选最多 128 个字符，支持 * 和 ?')
    for key, limit, label in [('protected_hotspot_ssids', 20, '保护热点'), ('trusted_open_ssids', 64, '信任的开放网络')]:
        names = config[key]
        if not isinstance(names, list) or len(names) > limit or any(
                not isinstance(s, str) or not s.strip() or len(s.encode('utf-8')) > 32
                or any(ord(c) < 32 for c in s) for s in names):
            raise ValueError(f'{label}最多 {limit} 个完整 SSID，每个不超过 32 字节')
    if set(config['trusted_open_ssids']) & set(config['protected_hotspot_ssids']):
        raise ValueError('保护热点不能同时列入信任的开放网络')
    for key in ('tunnel_interface', 'tunnel_description'):
        if not isinstance(config[key], str) or len(config[key]) > 256:
            raise ValueError('隧道名称与描述必须为文本，最多 256 个字符')
    games = config['game_processes']
    if not isinstance(games, list) or len(games) > 32 or any(
            not isinstance(s, str) or not re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]{1,240}\.exe', s, re.I) for s in games):
        raise ValueError('游戏保护最多支持 32 个 .exe 进程名，请勿填写路径')
    for key in ("healthy_interval_seconds", "failure_interval_seconds", "request_timeout_seconds",
                "probe_budget_seconds", "connect_timeout_seconds", "scan_wait_seconds",
                "retry_interval_seconds", "cooldown_seconds", "scout_interval_seconds",
                "candidate_max_age_seconds", "disconnected_retry_seconds", "quality_interval_seconds", "proposal_lifetime_seconds", "quick_switch_interval_seconds"):
        number = config[key]
        if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number) or not 0.2 <= number <= 3600:
            raise ValueError(f"配置 {key} 必须是 0.2–3600 之间的秒数")
    for key, low, high in (("failure_threshold", 2, 20), ("minimum_signal_percent", 0, 100), ("max_candidates_per_round", 1, 50), ("scout_max_candidates_per_round", 1, 10), ("quality_packets_per_target", 2, 10), ("quality_timeout_ms", 100, 2000)):
        if type(config[key]) is not int or not low <= config[key] <= high:
            raise ValueError(f"配置 {key} 必须是 {low}–{high} 之间的整数")
    import ipaddress
    for key, low, high in (
        ('survey_observe_seconds', 5, 60), ('manual_observe_seconds', 8, 300),
        ('manual_compare_interval_seconds', 1, 3600),
        ('manual_recommend_cooldown_seconds', 60, 3600), ('manual_same_network_cooldown_seconds', 60, 7200),
        ('manual_max_loss_percent', 0, 20), ('manual_max_latency_ms', 10, 2000),
        ('manual_max_jitter_ms', 1, 500), ('manual_score_margin', 1, 50),
        ('manual_speed_advantage_ratio', 1.1, 5), ('manual_min_download_mbps', 0.1, 100)):
        value = config[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f'配置 {key} 必须是 {low}–{high} 之间的数值')
    if type(config['manual_download_enabled']) is not int or config['manual_download_enabled'] not in (0, 1):
        raise ValueError('手动少量下载测速开关必须是 0 或 1')
    margin = config["quick_switch_margin"]
    if isinstance(margin, bool) or not isinstance(margin, (int, float)) or not math.isfinite(margin) or not 0 <= margin <= 100:
        raise ValueError("快速模式切换分差必须是 0–100 的数值")
    for key in ("probe_hosts", "dns_servers", "quality_targets"):
        if not isinstance(config[key], list) or not 1 <= len(config[key]) <= 5:
            raise ValueError(f"配置 {key} 需要 1–5 个地址")
    for server in config["dns_servers"] + config["quality_targets"]:
        if not isinstance(ipaddress.ip_address(server), ipaddress.IPv4Address):
            raise ValueError("DNS 服务器必须使用 IPv4 地址")
    for host in config["probe_hosts"]:
        if not isinstance(host, str) or len(host) > 253 or not re.fullmatch(r"[A-Za-z0-9]+(?:[A-Za-z0-9.-]*[A-Za-z0-9])?", host):
            raise ValueError("检测站点应为域名，不能含 URL 路径")
    return config


class MetricJournal:
    """先持久化原值再写系统；恢复失败保留文件，防止丢失回滚依据。"""
    def __init__(self, path, native, emit):
        self.path, self.native, self.emit = Path(path), native, emit
        self.saved = False

    def save(self, adapters):
        if self.saved:
            return
        if self.path.exists():
            raise RuntimeError("发现上次未恢复的设置，请先点击“恢复设置”")
        import adapter_recovery
        identities = adapter_recovery.bindings(adapters)
        by_guid = {row['guid']: row for row in identities}
        metrics = []
        for adapter in adapters:
            for family in (2, 23):
                try:
                    row = self.native.metric(adapter.index, family)
                except OSError as exc:
                    if family == 23 and getattr(exc, "winerror", None) in (2, 1168):
                        continue
                    raise
                metrics.append({**by_guid[adapter.guid], **row})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump({"version": 1, "metrics": metrics}, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.path)
        adapter_recovery.save_bindings(self.path.parent / 'adapter-bindings.json', identities)
        self.saved = True

    def restore(self):
        if not self.path.exists():
            return
        state = json.loads(self.path.read_text(encoding="utf-8"))
        if state.get("version") != 1 or not isinstance(state.get("metrics"), list):
            raise RuntimeError("恢复文件格式不正确，请勿删除，保留后排查")
        adapters = {a.guid: a for a in self.native.adapters()}
        import adapter_recovery
        replaced = {}
        reserved = {row['guid'] for row in state['metrics']}
        for row in state['metrics']:
            if row['guid'] not in adapters:
                target = adapter_recovery.replacement(row, list(adapters.values()), reserved)
                if target:
                    replaced[row['guid']] = target
        # Do not transfer old driver settings to a newly installed interface.
        # Save the whole original journal before retiring any obsolete entries.
        if replaced:
            backup = adapter_recovery.archive(self.path)
            self.emit('log', f'识别到原网卡重装后的新标识；旧恢复记录已完整备份：{backup}')
        errors = []
        for row in state["metrics"]:
            try:
                if row['guid'] in replaced:
                    self.emit('log', f"旧标识 {row['guid']} 已由 {replaced[row['guid']].name} 的新标识替代；保留新驱动当前优先级。")
                    continue
                if row['guid'] not in adapters:
                    raise RuntimeError('网卡未接入或无法确认重装身份；已保留恢复记录，请接回网卡后重试')
                adapter = adapters[row["guid"]]
                self.native.set_metric(adapter.index, row["family"], row["metric"], row["automatic"])
            except Exception as exc:
                errors.append(f"{row.get('guid', '?')}: {exc}")
        if errors:
            raise RuntimeError("部分优先级未恢复：" + "; ".join(errors))
        self.path.unlink()
        self.saved = False
        self.emit("log", "已恢复原网卡优先级，保留当前 Wi-Fi 连接。")


class Engine(FixedMonitor):
    def __init__(self, root, config, stop, emit, control=None):
        self.root, self.config, self.stop = Path(root), config, stop
        self.default_config = config
        self.initial_journal = None
        self.pattern = name_pattern(config)
        self.game_scores = GameScores(self.root, self.pattern)

        def publish(key, value):
            if key in ('quality', 'measurement'):
                self.game_scores.record(value)
            emit(key, value)
        self.emit = publish
        self.probe = InternetProbe(config)
        self.control = control or ModeControl()
        self.quality = QualityProbe(config, self.probe)
        self.cooldown = {}

    def log(self, message):
        self.emit("log", message)

    def status(self, value):
        self.emit("status", value)

    def connection(self, adapter):
        self.emit("connection", asdict(adapter))

    def snapshot(self, native, ident):
        return next((a for a in native.adapters() if a.guid == ident), None)

    def online(self, native, ident):
        adapter = self.snapshot(native, ident)
        if not adapter or adapter.state != 1:
            return False
        return self.probe.check(adapter, self.stop).ok

    def check(self, native):
        adapters = native.adapters()
        self.emit("adapters", [asdict(a) for a in adapters])
        for adapter in adapters:
            self.log(f"{adapter.name}：" + (f"已连接 {adapter.ssid}，信号 {adapter.signal}%" if adapter.state == 1 else "未连接") + f"（{adapter.description}）")
        connected = [a for a in adapters if a.state == 1]
        if not connected:
            self.status("当前没有 Wi-Fi 连接")
            return False
        primary, scout = self.select_roles(adapters)
        from hotspot import connected_hotspot
        hotspot = connected_hotspot(adapters, self.config)
        if hotspot:
            primary, scout = hotspot, next((a for a in adapters if a.guid != hotspot.guid), scout)
        self.roles(primary, scout)
        self.connection(primary)
        successes = {}
        for adapter in connected:
            if self.stop.is_set():
                return False
            result = self.probe.check(adapter, self.stop)
            self.log(("联网正常：" if result.ok else "联网检测未通过：") + result.detail + (f"，检测耗时 {result.latency_ms} ms" if result.ok else ""))
            successes[adapter.guid] = result.ok
        primary_ok = successes.get(primary.guid, False)
        self.status(f"主用 {primary.name} 联网正常" if primary_ok else f"主用 {primary.name} 需要修复；检测网卡能上网也不会隐藏此故障")
        return primary_ok

    def set_priority(self, native, adapter, value):
        for family in (2, 23):
            try:
                native.set_metric(adapter.index, family, value)
            except OSError as exc:
                if family == 23 and getattr(exc, "winerror", None) in (2, 1168):
                    continue
                raise

    def eligible(self, candidates, active_ssid, now):
        return [c for c in candidates if self.pattern.fullmatch(c.ssid)
                and c.ssid != active_ssid and c.signal >= self.config["minimum_signal_percent"]
                and self.cooldown.get(c.ssid, 0) <= now][:self.config["max_candidates_per_round"]]

    def run(self, mode):
        validate_layouts()
        if mode == "monitor":
            if not is_admin():
                raise RuntimeError("请以管理员身份启动后再开始监控")
            with InstanceLock():
                return self.run_monitor()
        with InstanceLock(), Native() as native:
            if mode == "check":
                return self.check(native)
            if mode == "restore":
                if not is_admin():
                    raise RuntimeError("恢复设置需要管理员权限，请先以管理员身份重启")
                MetricJournal(self.root / "runtime" / "metrics.json", native, self.emit).restore()
                self.status("设置已恢复")
                return True
        raise ValueError("不支持的操作")

    def run_monitor(self):
        watch = GameWatch(self.control, self.emit, self.stop)
        try:
            return self._run_monitor(watch)
        finally:
            watch.close()

    def _run_monitor(self, watch):
        """Never touch the old priority journal until both interfaces are ready."""
        waiting = DeviceWait(self.root, self.emit, self.stop)
        recovery_path = self.root / "runtime" / "metrics.json"
        interrupted = False

        def pause_for_phone(native, reason=None):
            nonlocal waiting
            if reason is None:
                reason = usb_reason(native)
            if not reason or self.stop.is_set():
                return False
            self.control.priority_request = None
            if waiting.since is not None:
                # Time on tethering does not count as a Wi-Fi device outage.
                waiting = DeviceWait(self.root, self.emit, self.stop)
                self.emit('device_wait', '')
            wait_for_usb(self, native, reason)
            return True

        while not self.stop.is_set():
            try:
                handle = Native()
            except OSError as exc:
                restore_initial(self)
                waiting.pause(MonitorPaused(f"等待 Windows 无线服务就绪（{exc}）"))
                continue
            with handle as native:
                if self.config.get('game_processes'):
                    native.game_processes = tuple(self.config['game_processes'])
                    watch.start(getattr(native, 'game_running', None))
                try:
                    if pause_for_phone(native):
                        continue
                    try:
                        adapters = native.adapters()
                    except OSError as exc:
                        raise MonitorPaused(f"等待系统读取无线网卡（{exc}）") from exc
                    self.emit("adapters", [asdict(a) for a in adapters])
                    pair = self.select_roles(adapters)
                    require_radio(native, *pair)
                    if not waiting.ready(pair):
                        continue
                    if pause_for_phone(native):
                        continue
                    if self.control.game_active and recovery_path.exists() and not self.initial_journal:
                        # A pending rollback must wait without touching either interface.
                        self.roles(*pair)
                        self.connection(pair[0])
                        self.status(f'{self.control.game_name} 游戏保护 · 退出游戏后恢复上次网卡设置')
                        self.stop.wait(1)
                        continue
                    if recovery_path.exists() and not getattr(self, 'initial_journal', None):
                        self.status("正在恢复上次网卡优先级，成功后开始监控…")
                        self.log("开始前发现上次恢复记录；先恢复原设置，成功后再建立本次记录。")
                        MetricJournal(recovery_path, native, self.emit).restore()
                    if self.stop.is_set():
                        return False
                    interrupted = True
                    # Session cancellation must not set the user's stop event. The
                    # monitor joins its scout and restores metrics before we wait.
                    gate = UsbStop(self.stop, native, self.control)
                    if getattr(native, 'phone_usb', None):
                        self.stop = gate
                    try:
                        while True:
                            self.monitor(native)
                            choice = self.control.priority_request
                            if not choice or gate.outer.is_set() or gate.reason:
                                restore_initial(self)
                                break
                            self.control.priority_request = None
                            from priority import change_running
                            journal = self.initial_journal or MetricJournal(recovery_path, native, self.emit)
                            change_running(self, native, choice, journal)
                            self.initial_journal = journal if journal.saved else None
                            if gate.is_set():
                                restore_initial(self)
                                break
                    finally:
                        self.stop = gate.outer
                    if pause_for_phone(native, gate.reason):
                        continue
                    return True
                except MonitorPaused as exc:
                    self.control.priority_request = None
                    restore_initial(self)
                    if not pause_for_phone(native):
                        waiting.pause(exc)
                except Exception:
                    restore_initial(self)
                    raise
        # Only roll back a session that actually ran. An absent device
        # leaves its original journal intact for the next successful start.
        if interrupted and recovery_path.exists():
            try:
                with Native() as native:
                    MetricJournal(recovery_path, native, self.emit).restore()
            except (OSError, RuntimeError) as exc:
                self.log(f"已停止等待，暂时无法完整恢复优先级，已保留记录。{exc}")
        self.control.cancel_pending()
        return False
