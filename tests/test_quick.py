"""快速模式行为测试：全部使用假网卡，不触碰真实网络。"""
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from engine import Engine, MetricJournal
from network_policy import name_pattern
from demo_fixture import TEST_CONFIG as DEFAULTS
from policy import ModeControl
from probe import ProbeResult
from scout import CandidateCache, ScoutWorker, VerifiedNetwork
from winwifi import Candidate
from test_engine import FakeNative, FakeProbe, FastStop
from test_fixed import StubScout
from test_modes import metric


class QuickTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.native = FakeNative(self.root)
        self.stop = FastStop()
        self.events = []
        self.config = dict(DEFAULTS, scan_wait_seconds=0.001)
        self.control = ModeControl('quick')
        self.cache = CandidateCache(300)
        self.cache.set_primary('Lab-329-AP')
        self.scores = {'Lab-329-AP': 60, 'Lab-415-AP': 75, 'Lab-401-AP': 95, 'Guest-422': 100}
        self.native.candidates = lambda _: [Candidate('Lab-415-AP', 95), Candidate('Lab-401-AP', 50), Candidate('Guest-422', 99)]
        self.worker = ScoutWorker(self.native, *self.native.adapters(), self.config,
                                  name_pattern(self.config), FakeProbe(), self.stop,
                                  self.cache, lambda k, v: self.events.append((k, v)))
        self.worker.control = self.control
        owner = self
        class Quality:
            def measure(self, native, adapter, stop):
                return metric(adapter.ssid, owner.scores.get(adapter.ssid, 50))
        self.worker.quality = Quality()

    def compare(self):
        self.worker.compare(self.control.snapshot())

    def test_compare_all_then_queue_best_without_changing_primary(self):
        self.compare()
        connects = [op for op in self.native.operations if op[0] == 'connect']
        self.assertEqual(connects, [('connect', 'b', 'Lab-415-AP'), ('connect', 'b', 'Lab-401-AP')])
        self.assertEqual(self.control.take_approved().ssid, 'Lab-401-AP')
        self.assertIsNone(self.control.pending)
        self.assertFalse(any(k == 'proposal' for k, _ in self.events))
        self.assertLess([k for k, _ in self.events].index('comparison_complete'), [k for k, _ in self.events].index('automatic_switch'))

    def test_small_improvement_and_dwell_keep_current(self):
        self.scores['Lab-329-AP'] = 93
        self.compare()
        self.assertIsNone(self.control.take_approved())
        self.scores['Lab-329-AP'] = 60
        self.worker.next_auto_switch = time.monotonic()+100
        self.compare()
        self.assertIsNone(self.control.take_approved())

    def test_keep_higher_scoring_primary_outside_filter(self):
        self.native.items[0].ssid = 'Guest-422'
        self.cache.set_primary('Guest-422')
        self.compare()
        self.assertIsNone(self.control.take_approved())
        self.assertNotIn(('connect', 'b', 'Guest-422'), self.native.operations)

    def test_bounded_rounds_rotate_instead_of_starving_weaker_signals(self):
        self.config['max_candidates_per_round'] = 1
        self.compare()
        self.control.take_approved()
        self.compare()
        self.assertEqual([op[2] for op in self.native.operations if op[0] == 'connect'], ['Lab-415-AP', 'Lab-401-AP'])

    def test_mode_change_during_comparison_cancels_auto_switch(self):
        self.native.on_connect = lambda: self.control.configure('stable', [])
        self.compare()
        self.assertIsNone(self.control.take_approved())

    def test_queued_auto_switch_invalid_after_mode_change_stop_or_expiry(self):
        for cancel in (lambda: self.control.configure('stable', []), self.control.cancel_pending):
            self.control.configure('quick', [])
            self.control.queue_automatic('Lab-401-AP', 'Lab-329-AP', self.control.snapshot().generation, metric('Lab-401-AP').row())
            cancel()
            self.assertIsNone(self.control.take_approved())
        self.control.configure('quick', [])
        self.control.queue_automatic('Lab-401-AP', 'Lab-329-AP', self.control.snapshot().generation, metric('Lab-401-AP').row(), -1)
        self.assertIsNone(self.control.take_approved())

    def test_manual_mode_cannot_receive_auto_authorization(self):
        self.control.configure('fast', ['Lab-401-AP'])
        self.assertIsNone(self.control.queue_automatic('Lab-401-AP', 'Lab-329-AP', self.control.snapshot().generation, metric('Lab-401-AP').row()))

    def test_disconnected_primary_bypasses_dwell_but_waits_for_full_comparison(self):
        self.native.items[0].state, self.native.items[0].ipv4 = 4, ''
        self.worker.next_auto_switch = time.monotonic()+100
        self.compare()
        self.assertEqual(self.control.take_approved().ssid, 'Lab-401-AP')

    def test_failed_candidate_cools_down_and_is_not_chosen(self):
        self.worker.quality.measure = lambda n, a, s: type(metric(a.ssid))(**dict(metric(a.ssid).row(), online=a.ssid == 'Lab-329-AP'))
        self.compare()
        self.assertIsNone(self.control.take_approved())
        self.assertFalse(self.cache.allowed('Lab-415-AP'))
        self.assertFalse(self.cache.allowed('Lab-401-AP'))

    def test_manual_selection_cannot_connect_outside_filter(self):
        self.control.configure('fast', ['Guest-422'])
        self.compare()
        self.assertFalse(any(op[0] == 'connect' for op in self.native.operations))
        self.assertIsNone(self.control.pending)

    def test_wildcard_matches_complete_name(self):
        pattern = name_pattern(DEFAULTS)
        for ssid in ['Lab-422-AP', 'Lab-401-ap', 'Lab-000-AP', 'Lab-１２３-AP']:
            self.assertIsNotNone(pattern.fullmatch(ssid))
        for ssid in ['Guest-422', '5G-guest', 'Lab-422-AP-extra', '', 'sample5G', 'home-5g',
                     'Other-ABC', 'Lab-12-AP', 'Lab-1234-AP', 'Else-123-AP']:
            self.assertIsNone(pattern.fullmatch(ssid))

    def test_healthy_other_5g_primary_still_requires_a_real_improvement(self):
        self.native.items[0].ssid = 'Home-5G'
        self.cache.set_primary('Home-5G')
        self.scores['Home-5G'] = 93
        self.compare()
        self.assertIsNone(self.control.take_approved())

    @patch('controller.is_admin', return_value=True)
    def test_best_ticket_executes_on_wifi2_without_dialog(self, _):
        self.compare()
        def emit(k, v):
            if k == 'log' and 'WLAN 2 已连接 Lab-401-AP' in v:
                self.stop.set()
        engine = Engine(self.root, self.config, self.stop, emit, self.control)
        engine.probe, engine.quality, engine.scout_factory = FakeProbe(True), None, StubScout
        self.native.operations.clear()
        engine.monitor(self.native)
        self.assertEqual([op for op in self.native.operations if op[0] == 'connect'], [('connect', 'a', 'Lab-401-AP')])
        self.assertEqual(self.native.metrics, self.native.original)

    @patch('controller.is_admin', return_value=True)
    def test_stable_keeps_healthy_primary_outside_filter(self, _):
        self.native.items[0].ssid = 'Guest-422'
        def emit(k, v):
            if k == 'status' and '联网正常' in v:
                self.stop.set()
        engine = Engine(self.root, self.config, self.stop, emit)
        engine.probe, engine.quality, engine.scout_factory = FakeProbe(True), None, StubScout
        engine.monitor(self.native)
        self.assertFalse(any(op[0] == 'connect' for op in self.native.operations))

    def test_failed_quick_switch_restores_original_primary(self):
        engine = Engine(self.root, self.config, self.stop, lambda k, v: None, self.control)
        class Probe:
            def check(self, adapter, stop):
                return ProbeResult(adapter.ssid == 'Lab-329-AP', 'test')
        engine.probe = Probe()
        ticket = self.control.queue_automatic('Lab-401-AP', 'Lab-329-AP', 0, metric('Lab-401-AP').row())
        journal = MetricJournal(self.root/'runtime'/'metrics.json', self.native, lambda *a: None)
        journal.save(self.native.adapters())
        class Scout:
            def request(self): pass
        result = engine.repair_primary(self.native, self.native.adapters()[0], VerifiedNetwork('Lab-401-AP', 50, time.monotonic()), self.cache, Scout(), ticket)
        self.assertFalse(result)
        self.assertEqual([op for op in self.native.operations if op[0] == 'connect'], [('connect', 'a', 'Lab-401-AP'), ('connect', 'a', 'Lab-329-AP')])
        self.assertFalse(self.cache.allowed('Lab-401-AP'))

    def test_invalid_or_stale_target_never_connects_primary(self):
        engine = Engine(self.root, self.config, self.stop, lambda *a: None, self.control)
        class Scout:
            def request(self): pass
        bad = VerifiedNetwork('Guest-422', 100, time.monotonic())
        self.assertFalse(engine.repair_primary(self.native, self.native.adapters()[0], bad, self.cache, Scout()))
        ticket = self.control.queue_automatic('Lab-401-AP', 'Lab-329-AP', 0, metric('Lab-401-AP').row())
        self.control.configure('stable', [])
        self.assertFalse(engine.repair_primary(self.native, self.native.adapters()[0], VerifiedNetwork('Lab-401-AP', 50, time.monotonic()), self.cache, Scout(), ticket))
        self.assertFalse(any(op[0] == 'connect' for op in self.native.operations))
