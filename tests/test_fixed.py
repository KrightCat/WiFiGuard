"""回归：WLAN 2 掉线后，即使 WLAN 有网也必须修复 WLAN 2。"""
import json
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest.mock import patch

from engine import Engine, MetricJournal, load_config
from network_policy import name_pattern
from demo_fixture import TEST_CONFIG as DEFAULTS
from scout import CandidateCache, ScoutWorker, VerifiedNetwork
from test_engine import FakeNative, FakeProbe, FastStop
from winwifi import validate_layouts
from winwifi import Candidate


class StubScout:
    def __init__(self, native, primary, scout, config, pattern, probe, stop, cache, emit):
        self.cache = cache

    def start(self):
        self.cache.publish(VerifiedNetwork("Lab-415-AP", 60, time.monotonic(), 20))

    def request(self):
        pass

    def join(self):
        pass


class FixedRoleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.native = FakeNative(self.root)
        self.stop, self.events = FastStop(), []

    def make_engine(self, finish):
        def emit(key, value):
            self.events.append((key, value))
            if finish(key, value):
                self.stop.set()
        engine = Engine(self.root, DEFAULTS.copy(), self.stop, emit)
        engine.quality = None
        engine.scout_factory = StubScout
        return engine

    def repair_engine(self):
        engine = self.make_engine(lambda key, value: key == "log" and "WLAN 2 已连接 Lab-415-AP" in value)
        engine.probe = FakeProbe()
        self.native.on_connect = lambda: setattr(engine.probe, "healthy", True)
        return engine

    @patch("controller.is_admin", return_value=True)
    def test_healthy_primary_is_not_reconnected_and_original_priorities_restore(self, _):
        engine = self.make_engine(lambda key, value: key == "status" and "主用 WLAN 2 联网正常" in value)
        engine.probe = FakeProbe(healthy=True)
        engine.monitor(self.native)
        self.assertFalse(any(op[0] in ("connect", "disconnect") for op in self.native.operations))
        self.assertEqual(self.native.metrics, self.native.original)
        self.assertFalse((self.root / "runtime" / "metrics.json").exists())

    @patch("controller.is_admin", return_value=True)
    def test_other_5g_name_does_not_trigger_repair_on_a_healthy_primary(self, _):
        self.native.items[0].ssid = "Home-5G"
        engine = self.make_engine(lambda k,v: k == "status" and ("联网正常" in v or "正在修复" in v))
        engine.probe = FakeProbe(healthy=True)
        engine.monitor(self.native)
        self.assertTrue(any(k == "status" and "联网正常" in v for k,v in self.events))
        self.assertFalse(any(op[0] == "connect" for op in self.native.operations))

    @patch("controller.is_admin", return_value=True)
    def test_disconnected_wifi2_is_repaired_even_if_internal_has_internet(self, _):
        self.native.items[0].state, self.native.items[0].ipv4 = 4, ""
        self.native.items[1].state, self.native.items[1].ssid, self.native.items[1].ipv4 = 1, "Lab-329-AP", "192.168.1.3"
        self.assertEqual(self.native.best_interface(), 13)
        self.repair_engine().monitor(self.native)
        self.assertIn(("connect", "a", "Lab-415-AP"), self.native.operations)
        self.assertFalse(any(op[0] == "connect" and op[1] == "b" for op in self.native.operations))
        self.assertEqual(set(v["guid"] for k, v in self.events if k == "connection"), {"a"})
        self.assertEqual(self.native.metrics, self.native.original)

    @patch("controller.is_admin", return_value=True)
    def test_associated_without_internet_requires_repeated_failures(self, _):
        self.repair_engine().monitor(self.native)
        failures = [v for k, v in self.events if k == "log" and v.startswith("主用 WLAN 2 联网失败")]
        self.assertEqual(len(failures), DEFAULTS["failure_threshold"])
        self.assertIn(("connect", "a", "Lab-415-AP"), self.native.operations)

    @patch("controller.is_admin", return_value=True)
    def test_route_switch_does_not_change_fixed_primary(self, _):
        self.native.items[1].state, self.native.items[1].ssid, self.native.items[1].ipv4 = 1, "Lab-401-AP", "192.168.1.3"
        self.native.best_interface = lambda: 13
        engine = self.make_engine(lambda key, value: key == "status" and "主用 WLAN 2 联网正常" in value)
        engine.probe = FakeProbe(healthy=True)
        engine.monitor(self.native)
        self.assertTrue(all(v["primary"]["guid"] == "a" for k, v in self.events if k == "roles"))
        self.assertFalse(any(op[0] == "connect" for op in self.native.operations))

    @patch("controller.is_admin", return_value=True)
    def test_stop_during_main_reconnection_retains_current_connection(self, _):
        self.native.items[0].state, self.native.items[0].ipv4 = 4, ""
        engine = self.make_engine(lambda *args: False)
        engine.probe = FakeProbe()
        self.native.on_connect = self.stop.set
        engine.monitor(self.native)
        self.assertNotIn(("disconnect", "a"), self.native.operations)
        self.assertEqual(self.native.metrics, self.native.original)

    def test_readonly_check_does_not_hide_main_failure_with_internal_success(self):
        self.native.items[0].state, self.native.items[0].ipv4 = 4, ""
        self.native.items[1].state, self.native.items[1].ssid, self.native.items[1].ipv4 = 1, "Lab-401-AP", "192.168.1.3"
        engine = self.make_engine(lambda *args: False)
        engine.probe = FakeProbe(healthy=True)
        self.assertFalse(engine.check(self.native))
        self.assertEqual([v["guid"] for k, v in self.events if k == "connection"], ["a"])

    def test_scout_operates_only_internal_and_avoids_same_ssid(self):
        cache = CandidateCache(300)
        cache.set_primary("Lab-329-AP")
        self.native.candidates = lambda ident: [Candidate("Lab-329-AP", 99), Candidate("Lab-415-AP", 60)]
        worker = ScoutWorker(self.native, *self.native.adapters(), DEFAULTS.copy(),
                             name_pattern(DEFAULTS), FakeProbe(), self.stop, cache,
                             lambda *args: None)
        worker.cycle()
        self.assertIn(("connect", "b", "Lab-415-AP"), self.native.operations)
        self.assertFalse(any(op[0] in ("connect", "disconnect", "radio", "scan") and op[1] == "a" for op in self.native.operations))
        self.assertEqual(cache.best().ssid, "Lab-415-AP")

    def test_expired_candidate_and_primary_ssid_are_not_reused(self):
        cache = CandidateCache(30)
        cache.set_primary("Lab-329-AP")
        cache.publish(VerifiedNetwork("Lab-415-AP", 60, 100))
        self.assertIsNotNone(cache.best(now=110))
        self.assertIsNone(cache.best(now=131))
        cache.set_primary("Lab-415-AP")
        self.assertIsNone(cache.best(now=110))
        self.assertFalse(cache.allowed("Lab-415-AP", now=110))

    def test_failed_restore_retains_recovery_file(self):
        journal = MetricJournal(self.root / "runtime" / "metrics.json", self.native, lambda *args: None)
        journal.save(self.native.adapters())
        self.native.set_metric = lambda *args: (_ for _ in ()).throw(OSError("模拟权限错误"))
        with self.assertRaises(RuntimeError):
            journal.restore()
        self.assertTrue(journal.path.exists())

    def test_existing_recovery_record_cannot_be_overwritten(self):
        journal = MetricJournal(self.root / "runtime" / "metrics.json", self.native, lambda *args: None)
        journal.path.parent.mkdir()
        journal.path.write_text("existing", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            journal.save(self.native.adapters())
        self.assertEqual(journal.path.read_text(encoding="utf-8"), "existing")

    def test_configuration_rejects_same_roles_and_invalid_addresses(self):
        config_path = self.root / "config.json"
        for value in ({"primary_interface": "WLAN", "scout_interface": "WLAN"},
                      {"failure_threshold": 1}, {"healthy_interval_seconds": 0},
                      {"dns_servers": ["not-an-ip"]}, {"probe_hosts": ["https://example.com/"]}):
            config_path.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(config_path)

    def test_native_structures(self):
        validate_layouts()
