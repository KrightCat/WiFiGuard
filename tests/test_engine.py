"""故障切换用假网卡验证，不会连接、断开或修改真实网卡。"""
import copy
from dataclasses import replace
import json
from pathlib import Path
import socket
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

from engine import Engine, MetricJournal, load_config
from demo_fixture import TEST_CONFIG as DEFAULTS
from probe import ProbeResult, bound_socket, parse_dns
from winwifi import Adapter, Candidate, validate_layouts


class FastStop(threading.Event):
    def wait(self, timeout=None):
        return self.is_set()


class FakeNative:
    def __init__(self, root):
        self.root = Path(root)
        self.items = [Adapter("a", "WLAN 2", "外置", 7, 1, "Lab-329-AP", "192.168.1.2", signal=50),
                      Adapter("b", "WLAN", "内置", 13)]
        self.metrics = {(index, family): {"family": family, "automatic": True, "metric": 50}
                        for index in (7, 13) for family in (2, 23)}
        self.original = copy.deepcopy(self.metrics)
        self.operations = []
        self.on_connect = lambda: None

    def adapters(self):
        return [replace(a) for a in self.items]

    def metric(self, index, family):
        return self.metrics[index, family].copy()

    def set_metric(self, index, family, value, automatic=False):
        if not (self.root / "runtime" / "metrics.json").exists():
            raise AssertionError("必须先持久化恢复数据再更改系统")
        self.operations.append(("metric", index, family, value))
        self.metrics[index, family] = {"family": family, "automatic": automatic, "metric": value}

    def best_interface(self):
        connected = [a for a in self.items if a.state == 1]
        return min(connected, key=lambda a: self.metrics[a.index, 2]["metric"]).index if connected else None

    def radio_on(self, ident):
        self.operations.append(("radio", ident))

    def scan(self, ident):
        self.operations.append(("scan", ident))

    def candidates(self, ident):
        return [Candidate("Lab-415-AP", 60), Candidate("Other", 99)]

    def visible_networks(self, ident):
        return [dict(ssid=c.ssid, signal=c.signal, open=True, profile='', connectable=True, security='开放')
                for c in self.candidates(ident)]

    def connect_saved(self, ident, ssid, *, secure=False):
        from winwifi import NetworkUnavailable
        row = next((r for r in self.visible_networks(ident) if r['ssid'] == ssid and r.get('profile')
                    and (not secure or not r['open'])), None)
        if not row:
            raise NetworkUnavailable("No saved profile")
        return self.connect_open(ident, ssid)

    def connect_open(self, ident, ssid):
        self.operations.append(("connect", ident, ssid))
        for a in self.items:
            if a.guid == ident:
                a.state, a.ssid, a.ipv4 = 1, ssid, "192.168.1.3"
        self.on_connect()

    def disconnect(self, ident):
        self.operations.append(("disconnect", ident))
        for a in self.items:
            if a.guid == ident:
                a.state, a.ipv4 = 4, ""


class FakeProbe:
    def __init__(self, healthy=False):
        self.healthy = healthy

    def check(self, adapter, stop):
        return ProbeResult(self.healthy or adapter.guid == "b", "模拟检测")


class ProbeTests(unittest.TestCase):
    def test_dns_valid_compressed_answer_and_id_validation(self):
        packet = struct.pack("!6H", 42, 0x8180, 1, 1, 0, 0) + b"\x01a\x00\x00\x01\x00\x01"
        packet += b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) + b"\x01\x02\x03\x04"
        self.assertEqual(parse_dns(packet, 42), "1.2.3.4")
        for bad, ident in ((packet, 43), (packet[:8], 42), (packet[:-1], 42)):
            with self.assertRaises((ValueError, struct.error)):
                parse_dns(bad, ident)

    def test_bound_probe_uses_network_byte_order_and_closes_on_bind_error(self):
        with patch("probe.socket.socket") as factory:
            fake = factory.return_value
            fake.bind.side_effect = OSError("无此源地址")
            with self.assertRaises(OSError):
                bound_socket(13, "192.0.2.1", socket.SOCK_STREAM, 1)
            fake.setsockopt.assert_called_once_with(socket.IPPROTO_IP, 31, b"\x00\x00\x00\x0d")
            fake.close.assert_called_once()
            fake.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
