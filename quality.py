"""小包 ICMP 短测：丢包、延迟、抖动。没有下载测速。"""
import ctypes as C
from dataclasses import asdict, dataclass
import socket
import statistics
import time

from winwifi import PTR, U16, U32, bind


@dataclass(frozen=True)
class QualityResult:
    ssid: str
    adapter_name: str
    adapter_guid: str
    signal: int
    online: bool
    loss_pct: float | None = None
    latency_ms: float | None = None
    jitter_ms: float | None = None
    samples: int = 0
    received: int = 0
    score: float = 0
    measured_at: float = 0
    note: str = ""
    observation_seconds: float = 0
    observations: int = 0
    stable: bool = False
    download_mbps: float | None = None

    def row(self):
        return asdict(self)


def quality_score(online, loss, latency, jitter, signal):
    if not online:
        return 0.0
    loss_penalty = min(60, loss*0.6) if loss is not None else 20
    latency_penalty = min(20, latency/10) if latency is not None else 10
    jitter_penalty = min(15, jitter/2) if jitter is not None else 5
    signal_penalty = (100-max(0, min(100, signal)))*0.1
    return round(max(0, 100-loss_penalty-latency_penalty-jitter_penalty-signal_penalty), 1)


def summarize(samples):
    # 无回应目标可能禁 ping。完全无回应不伪称 100% 丢包；保留说明。
    responding = [values for values in samples.values() if any(v is not None for v in values)]
    total = sum(len(v) for v in samples.values())
    received = sum(v is not None for values in samples.values() for v in values)
    if not responding:
        return None, None, None, total, received, "ICMP 目标均无回应，可能限制 ping；丢包未知"
    count = sum(len(v) for v in responding)
    rtts = [v for values in responding for v in values if v is not None]
    jitter = []
    for values in responding:
        good = [v for v in values if v is not None]
        jitter.extend(abs(b-a) for a, b in zip(good, good[1:]))
    note = "ICMP 小包短测"
    if len(responding) < len(samples):
        note += "；无回应目标未纳入丢包统计"
    return (round((count-len(rtts))*100/count, 1), round(statistics.mean(rtts), 1),
            round(statistics.mean(jitter), 1) if jitter else None, total, received, note)


class IcmpClient:
    def __init__(self):
        dll = C.WinDLL("iphlpapi.dll", use_last_error=True)
        create = bind(dll, "IcmpCreateFile", [], PTR)
        self.close = bind(dll, "IcmpCloseHandle", [PTR], C.c_int)
        self.send = bind(dll, "IcmpSendEcho2Ex", [PTR, PTR, PTR, PTR, U32, U32, PTR, U16, PTR, PTR, U32, U32])
        self.handle = create()
        if not self.handle or self.handle == C.c_void_p(-1).value:
            raise C.WinError(C.get_last_error())

    def echo(self, source, destination, timeout_ms):
        payload = C.create_string_buffer(b"WiFiGuard-Quality-3.0")
        reply = C.create_string_buffer(512)
        source = int.from_bytes(socket.inet_aton(source), "little")
        destination = int.from_bytes(socket.inet_aton(destination), "little")
        C.set_last_error(0)
        count = self.send(self.handle, None, None, None, source, destination, payload,
                          len(payload.raw), None, reply, len(reply), timeout_ms)
        if count:
            # 32/64 位的 ICMP_ECHO_REPLY 前三个 DWORD 布局相同，无需解引用返回指针。
            status = U32.from_buffer(reply, 4).value
            return float(U32.from_buffer(reply, 8).value) if status == 0 else None
        code = C.get_last_error()
        if code in (5, 50, 87, 6):
            raise C.WinError(code)
        return None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close(self.handle)


class QualityProbe:
    def __init__(self, config, internet):
        self.config, self.internet = config, internet

    def measure(self, native, adapter, stop, online_result=None):
        online = online_result or self.internet.check(adapter, stop)
        if stop.is_set():
            return None
        base = dict(ssid=adapter.ssid, adapter_name=adapter.name, adapter_guid=adapter.guid,
                    signal=adapter.signal, online=online.ok, measured_at=time.time())
        if not online.ok:
            return QualityResult(**base, note="联网验证失败："+online.detail)
        samples = {host: [] for host in self.config["quality_targets"]}
        note = ""
        try:
            duplicates = [a for a in native.adapters() if a.state == 1 and a.ipv4 == adapter.ipv4]
            if len(duplicates) != 1:
                raise ValueError("源 IP 重复，无法准确绑定 ICMP；丢包未知")
            with IcmpClient() as client:
                for _ in range(self.config["quality_packets_per_target"]):
                    for target in samples:
                        if stop.is_set():
                            return None
                        samples[target].append(client.echo(adapter.ipv4, target, self.config["quality_timeout_ms"]))
                        if stop.wait(0.06):
                            return None
            loss, latency, jitter, sent, received, note = summarize(samples)
        except (OSError, ValueError) as exc:
            loss = latency = jitter = None
            sent = received = 0
            note = str(exc)
        # ICMP 受限时仅使用 HTTPS 的检测耗时作为粗略参考，明确说明。
        if latency is None:
            latency = float(online.latency_ms)
            note += "；延迟参考为 DNS/HTTPS 检测耗时"
        score = quality_score(True, loss, latency, jitter, adapter.signal)
        return QualityResult(**base, loss_pct=loss, latency_ms=latency, jitter_ms=jitter,
                             samples=sent, received=received, score=score, note=note)
