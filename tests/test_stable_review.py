"""Continuous automatic assessment: simulated adapters, clock, and downloads only."""
import unittest
from dataclasses import replace
from unittest.mock import patch
import test_periodic
from test_modes import metric
from scout import VerifiedNetwork, ScoutWorker
from engine import Engine


class StableReviewTests(unittest.TestCase):
    def setUp(self):
        test_periodic.PeriodicTests.setUp(self)
        self.control.configure('stable', [])

    def compare(self):
        self.worker.compare(self.worker.next_scope())

    def test_all_eligible_networks_are_assessed_without_selection_or_primary_changes(self):
        self.control.configure('stable', ['not-a-candidate'])
        original = self.native.visible_networks
        self.native.visible_networks = lambda g: original(g) + [
            dict(ssid='Other', signal=99, open=True, connectable=True),
            dict(ssid='Home-5G', signal=99, open=True, connectable=True),
            dict(ssid='Guest-lounge', signal=99, open=True, connectable=True),
            dict(ssid='Lab-551-AP', signal=2, open=True, connectable=True),
            dict(ssid='Lab-552-AP', signal=99, open=False, connectable=True),
            dict(ssid='Lab-553-AP', signal=99, open=True, connectable=True)]
        self.config['protected_hotspot_ssids'] = ['Lab-553-AP']
        self.compare()
        self.assertEqual([op for op in self.native.operations if op[0] == 'connect'],
                         [('connect', 'b', 'Lab-401-AP'), ('connect', 'b', 'Lab-415-AP')])
        self.assertFalse(any(k in ('proposal', 'automatic_switch') for k, _ in self.events))
        self.assertIsNone(self.control.pending)
        self.assertIsNone(self.control.take_approved())
        self.assertTrue(self.worker.cache.best().stable_ready)

    def test_verified_fallback_exists_before_long_assessment_finishes(self):
        assessed = []
        def assess(n, adapter, quality, stop, budget, emit):
            entry = self.worker.cache.entries[adapter.ssid]
            self.assertFalse(entry.stable_ready)
            assessed.append(adapter.ssid)
            return replace(metric(adapter.ssid), stable=False, download_mbps=None)
        self.worker.manual.assess = assess
        self.compare()
        self.assertEqual(len(assessed), 2)
        self.assertIsNotNone(self.worker.cache.best())
        self.assertFalse(self.worker.cache.best().stable_ready)

    def test_qualified_candidate_outranks_unqualified_fast_result(self):
        self.worker.manual.assess = lambda n,a,q,s,b,e: (
            replace(metric(a.ssid, 99), stable=False) if a.ssid == 'Lab-401-AP' else metric(a.ssid, 70))
        self.compare()
        self.assertEqual(self.worker.cache.best().ssid, 'Lab-415-AP')

    def test_observation_failure_removes_quick_fallback(self):
        self.worker.manual.assess = lambda n,a,q,s,b,e: replace(metric(a.ssid), online=False, stable=False)
        self.compare()
        self.assertIsNone(self.worker.cache.best())
        self.assertFalse(self.worker.cache.allowed('Lab-401-AP'))

    def test_old_assessment_is_not_promoted_to_qualified_backup(self):
        self.worker.manual.assess = lambda n,a,q,s,b,e: replace(metric(a.ssid), measured_at=1)
        self.compare()
        self.assertFalse(self.worker.cache.best().stable_ready)

    def test_rotation_continues_after_slow_round_without_approval(self):
        def assess(n,a,q,s,b,e):
            self.now += 200
            return metric(a.ssid)
        self.worker.manual.assess = assess
        self.compare()
        self.worker.comparison_generation = self.control.snapshot().generation
        self.worker.next_comparison = self.now + 10
        self.assertIsNone(self.worker.next_scope())
        self.now += 11
        self.compare()
        self.assertEqual([op[2] for op in self.native.operations if op[0] == 'connect'],
                         ['Lab-401-AP', 'Lab-415-AP'])
        self.assertTrue(any(k == 'comparison_deferred' for k, _ in self.events))

    def test_download_budget_limits_each_round(self):
        def assess(n,a,q,s,b,e):
            self.assertTrue(b.reserve(8*1024*1024))
            return metric(a.ssid)
        self.worker.manual.assess = assess
        self.compare()
        self.assertEqual(sum(op[0] == 'connect' for op in self.native.operations), 1)
        self.assertTrue(any(k == 'comparison_deferred' for k, _ in self.events))

    def test_switching_mode_during_connection_cancels_assessment(self):
        assessed = []
        self.native.on_connect = lambda: self.control.configure('fast', ['Lab-415-AP'])
        self.worker.manual.assess = lambda *args: assessed.append(True)
        self.compare()
        self.assertFalse(assessed)
        self.assertIsNone(self.worker.cache.best())

    def test_hotspot_prevents_connection_and_download(self):
        self.native.items[0].ssid = 'Demo-Phone'
        self.compare()
        self.assertFalse(any(op[0] == 'connect' for op in self.native.operations))
        self.assertIsNone(self.worker.cache.best())

    def test_expired_qualified_result_cannot_hide_fresh_fallback(self):
        self.worker.cache.publish(VerifiedNetwork('old-5G', 90, self.now-301, stable_ready=True))
        self.worker.cache.publish(VerifiedNetwork('fresh-5G', 20, self.now))
        self.assertEqual(self.worker.cache.best().ssid, 'fresh-5G')

    @patch('controller.is_admin', return_value=True)
    def test_disconnected_primary_recovers_from_continuous_worker_result(self, _):
        owner = self
        class OneRoundScout(ScoutWorker):
            def start(self):
                self.manual.assess = lambda n,a,q,s,b,e: metric(a.ssid)
                self.compare(self.next_scope())
            def join(self): pass
        self.native.items[0].state = 4
        self.native.items[0].ipv4 = ''
        def emit(key, value):
            if key == 'log' and 'WLAN 2 已连接' in value:
                owner.stop.set()
        engine = Engine(self.native.root, self.config, self.stop, emit, self.control)
        engine.probe = self.worker.probe
        engine.quality = self.worker.quality
        engine.scout_factory = OneRoundScout
        self.native.on_connect = lambda: setattr(engine.probe, 'healthy', True)
        engine.monitor(self.native)
        self.assertTrue(any(op[0] == 'connect' and op[1] == 'a' for op in self.native.operations))
        self.assertEqual(self.native.metrics, self.native.original)
