from dataclasses import replace
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import Mock, patch

from engine import Engine
from network_policy import name_pattern
from demo_fixture import TEST_CONFIG as DEFAULTS
from hotspot import connected_hotspot, HotspotStop
from policy import ModeControl
from scout import ScoutWorker, CandidateCache, VerifiedNetwork
from test_engine import FakeNative, FakeProbe, FastStop
from test_fixed import StubScout
from test_modes import metric

SSID = 'Demo-Phone'


class HotspotTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.native = FakeNative(self.root)
        self.stop = FastStop()
        self.events = []
        self.control = ModeControl()

    def connect_hotspot(self, index=1):
        adapter = self.native.items[index]
        adapter.state, adapter.ssid, adapter.ipv4 = 1, SSID, '192.168.43.10'
        return adapter

    def monitor(self, finish, probe=None):
        def emit(key, value):
            self.events.append((key, value))
            if finish(key, value): self.stop.set()
        engine = Engine(self.root, DEFAULTS.copy(), self.stop, emit, self.control)
        engine.scout_factory, engine.quality = StubScout, None
        engine.probe = probe or FakeProbe(True)
        with patch('controller.is_admin', return_value=True):
            engine.monitor(self.native)
        return engine

    def test_exact_connected_ssid_only_and_waiting_for_ip_is_protected(self):
        self.native.items[1].ssid = SSID
        self.assertIsNone(connected_hotspot(self.native.adapters(), DEFAULTS))
        adapter = self.connect_hotspot()
        adapter.ipv4 = ''
        self.assertEqual(connected_hotspot(self.native.adapters(), DEFAULTS).guid, 'b')
        adapter.ssid = SSID+'-other'
        self.assertIsNone(connected_hotspot(self.native.adapters(), DEFAULTS))

    def test_wifi1_hotspot_promotes_both_families_and_never_compares(self):
        self.connect_hotspot()
        probe = Mock()
        probe.check.side_effect = AssertionError('hotspot must not be probed')
        def finish(k, v):
            if k == 'status' and '热点保护中' in v:
                for family in (2, 23):
                    self.assertEqual(self.native.metrics[13, family]['metric'], 10)
                    self.assertEqual(self.native.metrics[7, family]['metric'], 5000)
                return True
            return False
        self.monitor(finish, probe)
        self.assertFalse(any(op[0] in ('connect', 'scan', 'disconnect') for op in self.native.operations))
        self.assertEqual(self.native.metrics, self.native.original)

    def test_hotspot_disconnect_restores_wifi2_and_original_mode(self):
        adapter = self.connect_hotspot()
        self.control.configure('quick', [])
        def finish(k, v):
            if k == 'status' and '热点保护中' in v:
                adapter.state, adapter.ipv4 = 4, ''
            if k == 'status' and '主用 WLAN 2 联网正常' in v:
                self.assertEqual(self.native.metrics[7, 2]['metric'], 10)
                self.assertEqual(self.native.metrics[13, 2]['metric'], 5000)
                return True
            return False
        self.monitor(finish)
        self.assertEqual(self.control.snapshot().mode, 'quick')
        self.assertTrue(any(k == 'log' and '热点已断开，恢复' in v for k, v in self.events))
        self.assertTrue(any(k == 'log' and '后台候选探测已启动' in v for k, v in self.events))

    def test_hotspot_arrives_after_monitor_started_then_resumes(self):
        probe = FakeProbe(True)
        original = probe.check
        calls = []
        def check(adapter, stop):
            calls.append(adapter.ssid)
            if len(calls) == 1: self.connect_hotspot()
            return original(adapter, stop)
        probe.check = check
        def finish(k, v):
            if k == 'status' and '热点保护中' in v:
                self.native.items[1].state = 4
            return k == 'status' and '主用 WLAN 2 联网正常' in v and len(calls) > 1
        self.monitor(finish, probe)
        self.assertTrue(any(k == 'log' and '热点已断开，恢复' in v for k, v in self.events))
        self.assertNotIn(SSID, calls)

    def test_brief_disconnect_does_not_restore_wifi2(self):
        adapter = self.connect_hotspot()
        count = 0
        def finish(k, v):
            nonlocal count
            if k == 'status' and '热点保护中' in v:
                count += 1
                if count == 2: return True
                adapter.state = 4
            if k == 'status' and '热点暂时断开' in v:
                adapter.state = 1
            return False
        self.monitor(finish)
        self.assertFalse(any(k == 'log' and '热点已断开，恢复' in v for k, v in self.events))

    def test_old_approved_switch_is_revoked_on_hotspot(self):
        self.control.configure('fast', ['Lab-415-AP'])
        proposal = self.control.propose('Lab-415-AP', 'Lab-329-AP', self.control.generation, metric('Lab-415-AP').row())
        self.control.answer(proposal.token, True)
        self.connect_hotspot()
        self.monitor(lambda k, v: k == 'status' and '热点保护中' in v)
        self.assertIsNone(self.control.take_approved())
        self.assertFalse(self.control.answer(proposal.token, True))
        self.assertFalse(any(op[0] == 'connect' for op in self.native.operations))

    def test_detected_hotspot_cancels_inflight_work(self):
        operation = HotspotStop(self.stop, self.native, DEFAULTS, self.control)
        with patch('hotspot.time.monotonic', return_value=10):
            self.assertFalse(operation.is_set())
        self.connect_hotspot()
        with patch('hotspot.time.monotonic', return_value=11):
            self.assertTrue(operation.is_set())
        self.assertTrue(self.control.hotspot_active)
        self.native.items[1].state = 4
        self.assertTrue(operation.is_set())  # Cancellation stays latched for this operation.

    def test_all_modes_leave_hotspot_alone(self):
        self.connect_hotspot()
        for mode in ('stable', 'fast', 'quick'):
            control = ModeControl(mode, ['Lab-415-AP'])
            worker = ScoutWorker(self.native, *self.native.adapters(), dict(DEFAULTS),
                                 name_pattern(DEFAULTS), FakeProbe(), self.stop,
                                 CandidateCache(300), lambda *args: None)
            worker.control, worker.quality = control, Mock()
            worker.cycle() if mode == 'stable' else worker.compare(control.snapshot())
            worker.quality.measure.assert_not_called()
            self.assertFalse(self.native.operations)

    def test_hotspot_appears_during_scan_prevents_candidate_connect(self):
        worker = ScoutWorker(self.native, *self.native.adapters(), dict(DEFAULTS, scan_wait_seconds=0.3),
                             name_pattern(DEFAULTS), FakeProbe(), self.stop,
                             CandidateCache(300), lambda *args: None)
        worker.control = self.control
        self.native.scan = lambda _: self.connect_hotspot()
        worker.cycle()
        self.assertFalse(any(op[0] == 'connect' for op in self.native.operations))

    def test_hotspot_appears_before_primary_connect_cancels_repair(self):
        engine = Engine(self.root, DEFAULTS.copy(), self.stop, lambda *args: None, self.control)
        self.native.radio_on = lambda _: self.connect_hotspot()
        result = engine.repair_primary(self.native, self.native.items[0], VerifiedNetwork('Lab-415-AP', 80, 0),
                                       CandidateCache(300), Mock())
        self.assertFalse(result)
        self.assertFalse(any(op[0] == 'connect' for op in self.native.operations))

    def test_hotspot_on_wifi2_transfers_using_saved_wifi1_profile(self):
        self.connect_hotspot(0)
        self.native.visible_networks = lambda _: [dict(ssid=SSID, profile=SSID, open=False)]
        self.monitor(lambda k, v: k == 'status' and '热点保护中 · 主用 WLAN ·' in v)
        self.assertEqual([op for op in self.native.operations if op[0] == 'connect'], [('connect', 'b', SSID)])
        self.assertEqual(self.native.items[0].ssid, SSID)
        self.assertFalse(any(op[0] == 'disconnect' for op in self.native.operations))

    def test_missing_credentials_keeps_wifi2_hotspot_connected(self):
        self.connect_hotspot(0)
        self.native.visible_networks = lambda _: [dict(ssid=SSID, profile='', open=False)]
        self.monitor(lambda k, v: k == 'status' and '热点保护中' in v)
        self.assertFalse(any(op[0] in ('connect', 'disconnect') for op in self.native.operations))
        self.assertTrue(any(k == 'log' and '保存凭据' in v for k, v in self.events))

    def test_tun_route_does_not_bypass_hotspot_protection(self):
        self.connect_hotspot()
        self.native.best_interface = lambda: 106
        self.monitor(lambda k, v: k == 'status' and '热点保护中' in v)
        self.assertFalse(any(k == 'status' and '其他网卡/VPN' in v for k, v in self.events))

    def test_both_adapters_on_hotspot_prefer_wifi1(self):
        self.connect_hotspot(0)
        self.connect_hotspot(1)
        self.assertEqual(connected_hotspot(self.native.adapters(), DEFAULTS).guid, 'b')

    def test_no_proposals_can_be_queued_while_protected(self):
        self.control.protect_hotspot(True)
        for mode in ('fast', 'quick'):
            self.control.configure(mode, ['Lab-415-AP'])
            generation = self.control.generation
            self.assertIsNone(self.control.propose('Lab-415-AP', 'Lab-329-AP', generation, metric('Lab-415-AP').row()))
            self.assertIsNone(self.control.queue_automatic('Lab-415-AP', 'Lab-329-AP', generation, metric('Lab-415-AP').row()))
