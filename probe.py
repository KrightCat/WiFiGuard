"""所有 DNS/TLS 请求都绑定指定网卡；无全局默认网卡回退。"""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import re
import secrets
import socket
import ssl
import struct
import threading
import time


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    detail: str
    latency_ms: int = 0


def bound_socket(index, source, kind, timeout):
    sock = socket.socket(socket.AF_INET, kind)
    try:
        # Windows IP_UNICAST_IF=31，DWORD 为网络字节序；同时绑定源 IP。
        sock.setsockopt(socket.IPPROTO_IP, 31, struct.pack("!I", index))
        sock.bind((source, 0))
        sock.settimeout(timeout)
        return sock
    except BaseException:
        sock.close()
        raise


def skip_name(data, offset):
    for _ in range(128):
        if offset >= len(data):
            raise ValueError("DNS 名称越界")
        size = data[offset]
        offset += 1
        if not size:
            return offset
        if size & 0xC0 == 0xC0:
            if offset >= len(data):
                raise ValueError("DNS 指针越界")
            return offset + 1
        if size > 63 or offset + size > len(data):
            raise ValueError("DNS 名称无效")
        offset += size
    raise ValueError("DNS 名称过长")


def parse_dns(data, ident):
    if len(data) < 12:
        raise ValueError("DNS 响应过短")
    got, flags, questions, answers, _, _ = struct.unpack_from("!6H", data)
    if got != ident or not flags & 0x8000 or flags & 0x020F:
        raise ValueError("DNS 响应无效或被截断")
    offset = 12
    for _ in range(questions):
        offset = skip_name(data, offset) + 4
    for _ in range(answers):
        offset = skip_name(data, offset)
        kind, cls, _, size = struct.unpack_from("!HHIH", data, offset)
        offset += 10
        if offset + size > len(data):
            raise ValueError("DNS 地址越界")
        if kind == 1 and cls == 1 and size == 4:
            return socket.inet_ntoa(data[offset:offset + 4])
        offset += size
    raise ValueError("没有 IPv4 DNS 结果")


def resolve(index, source, server, host, timeout):
    ident = secrets.randbelow(65536)
    question = b"".join(bytes([len(part)]) + part.encode("ascii") for part in host.split(".")) + b"\0\0\1\0\1"
    packet = struct.pack("!6H", ident, 0x100, 1, 0, 0, 0) + question
    with bound_socket(index, source, socket.SOCK_DGRAM, timeout) as sock:
        sock.connect((server, 53))
        sock.send(packet)
        return parse_dns(sock.recv(4096), ident)


class InternetProbe:
    def __init__(self, config):
        self.config = config
        self.context = ssl.create_default_context()

    def check(self, adapter, stop: threading.Event):
        if not adapter.ipv4:
            return ProbeResult(False, "没有可用的 IPv4 地址")
        servers = []
        # 一个网卡 DNS 加两个备用 DNS；整个检测另有总时限。
        for value in (*adapter.dns[:1], *self.config["dns_servers"]):
            if isinstance(ipaddress.ip_address(value), ipaddress.IPv4Address) and value not in servers:
                servers.append(value)
        overall_deadline = time.monotonic() + self.config["probe_budget_seconds"]
        timeout = self.config["request_timeout_seconds"]
        errors = []
        hosts = self.config["probe_hosts"]
        for position, host in enumerate(hosts):
            now = time.monotonic()
            deadline = now + max(0, overall_deadline-now) / (len(hosts)-position)
            for server in servers:
                if stop.is_set():
                    return ProbeResult(False, "检测已停止")
                # 各站预留独立预算，单站异常不能吃完全部检测时间。
                start = time.monotonic()
                if deadline - start <= 0:
                    errors.append(host + " 检测超时")
                    break
                resolved = False
                try:
                    address = resolve(adapter.index, adapter.ipv4, server, host, min(timeout, deadline-start))
                    resolved = True
                    left = deadline-time.monotonic()
                    if left <= 0:
                        raise TimeoutError("检测总时限已到")
                    with bound_socket(adapter.index, adapter.ipv4, socket.SOCK_STREAM, min(timeout, left)) as raw:
                        raw.connect((address, 443))
                        raw.settimeout(min(timeout, max(0.1, deadline-time.monotonic())))
                        with self.context.wrap_socket(raw, server_hostname=host) as tls:
                            tls.settimeout(min(timeout, max(0.1, deadline-time.monotonic())))
                            tls.sendall(f"HEAD / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\nUser-Agent: WiFiGuard/5.18\r\n\r\n".encode("ascii"))
                            line = b""
                            while len(line) < 256 and b"\n" not in line:
                                left = deadline-time.monotonic()
                                if left <= 0:
                                    raise TimeoutError("读取 HTTPS 超时")
                                tls.settimeout(min(timeout, left))
                                chunk = tls.recv(256-len(line))
                                if not chunk:
                                    break
                                line += chunk
                    if re.match(rb"^HTTP/1\.[01] [23][0-9][0-9] ", line):
                        return ProbeResult(True, host, round((time.monotonic()-start)*1000))
                    errors.append(host + " 响应异常")
                    break
                except (OSError, ValueError, struct.error) as exc:
                    errors.append(f"{host}: {type(exc).__name__}")
                    if resolved:
                        break
        return ProbeResult(False, "; ".join(errors[-2:]) or "没有检测地址")
