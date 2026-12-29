"""Two small, interface-bound HTTPS downloads; no proxy or default-route fallback."""
from dataclasses import dataclass
import http.client
import socket
import ssl
import time
from probe import bound_socket, resolve


@dataclass
class DownloadBudget:
    remaining: int = 8 * 1024 * 1024

    def reserve(self, size):
        if self.remaining < size:
            return False
        self.remaining -= size  # Failed requests still consume the request budget.
        return True


class SmallDownload:
    size = 1024 * 1024
    host = 'speed.cloudflare.com'

    def __init__(self, config):
        self.config = config
        self.context = None

    def sample(self, adapter, stop, budget):
        if stop.is_set() or not budget.reserve(self.size):
            return None, '下载已取消或本轮 8 MiB 预算用完'
        deadline = time.monotonic() + 8
        def left():
            remaining = deadline - time.monotonic()
            if stop.is_set() or remaining <= 0:
                raise TimeoutError('下载停止或达到 8 秒时限')
            return min(2, remaining)
        try:
            if self.context is None:
                self.context = ssl.create_default_context()
            address = None
            for server in self.config['dns_servers']:
                try:
                    address = resolve(adapter.index, adapter.ipv4, server, self.host, left())
                    break
                except OSError:
                    continue
            if not address:
                raise OSError('测速域名解析失败')
            with bound_socket(adapter.index, adapter.ipv4, socket.SOCK_STREAM, left()) as raw:
                raw.connect((address, 443))
                raw.settimeout(left())
                with self.context.wrap_socket(raw, server_hostname=self.host) as tls:
                    tls.settimeout(left())
                    start = time.monotonic()
                    tls.sendall((f'GET /__down?bytes={self.size} HTTP/1.1\r\nHost: {self.host}\r\n'
                                 'Accept-Encoding: identity\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n').encode('ascii'))
                    response = http.client.HTTPResponse(tls)
                    try:
                        response.begin()
                        if (response.status != 200 or response.getheader('Content-Length') != str(self.size)
                                or response.getheader('Content-Encoding', 'identity') != 'identity'
                                or response.getheader('Transfer-Encoding')):
                            raise ValueError('测速响应长度/格式不符合限制，未采信')
                        received = 0
                        while received < self.size:
                            tls.settimeout(left())
                            chunk = response.read1(min(16384, self.size-received))
                            if not chunk:
                                raise OSError('下载提前结束')
                            received += len(chunk)
                        elapsed = time.monotonic()-start
                        if stop.is_set() or elapsed <= 0 or time.monotonic() > deadline:
                            return None, '下载取消或超时，未采信'
                        return round(received*8/elapsed/1_000_000, 2), '1 MiB HTTPS 小样本（含响应等待）'
                    finally:
                        response.close()
        except (OSError, ValueError, http.client.HTTPException) as exc:
            return None, f'下载参考值未知：{type(exc).__name__}；不据此推荐'

    def measure(self, adapter, stop, budget):
        values = []
        for index in range(2):
            speed, note = self.sample(adapter, stop, budget)
            if speed is None:
                return None, note
            values.append(speed)
            if index == 0 and stop.wait(1):
                return None, '下载已取消'
        if max(values) > 2 * max(min(values), 0.01):
            return None, '两次下载结果波动过大，速度待复测'
        return min(values), '两次 1 MiB 下载取较低值；非峰值带宽'
