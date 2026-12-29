"""Repeated comparison regressions; fake adapters and clock only."""
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from network_policy import name_pattern
from demo_fixture import TEST_CONFIG as DEFAULTS
from policy import ModeControl
from scout import CandidateCache, ScoutWorker
from winwifi import Candidate
from test_engine import FakeNative, FakeProbe, FastStop
from test_modes import metric


class PeriodicTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.native = FakeNative(Path(folder.name))
        self.stop = FastStop()
        self.control = ModeControl('fast', ['Lab-401-AP', 'Lab-415-AP'])
        self.events = []
        self.now = 1000.0
        mock_clock = patch('time.monotonic', side_effect=lambda: self.now)
        mock_clock.start()
        self.addCleanup(mock_clock.stop)
        self.config = dict(DEFAULTS, scan_wait_seconds=0, scout_interval_seconds=10,
                           manual_compare_interval_seconds=10, manual_recommend_cooldown_seconds=0,
                           manual_same_network_cooldown_seconds=0)
        self.native.candidates = lambda _: [Candidate('Lab-401-AP', 70), Candidate('Lab-415-AP', 60)]
        self.worker = ScoutWorker(self.native, *self.native.adapters(), self.config,
                                  name_pattern(self.config), FakeProbe(), self.stop,
                                  CandidateCache(300), lambda k, v: self.events.append((k, v)))
        self.worker.control = self.control
        class Quality:
            def measure(inner, native, adapter, stop):
                return metric(adapter.ssid, 40 if adapter.ssid == 'Lab-329-AP' else 90 if adapter.ssid == 'Lab-401-AP' else 70)
        self.worker.quality = Quality()
        self.worker.manual.assess = lambda native, adapter, quality, stop, budget, emit: quality.measure(native, adapter, stop)

    def run_round(self):
        scope = self.worker.next_scope()
        self.assertIsNotNone(scope)
        self.worker.compare(scope)
        self.worker.comparison_generation = scope.generation
        self.worker.next_comparison = self.now + 10

    def test_absent_selection_remains_saved_without_probes_and_returns_next_round(self):
        original = self.native.visible_networks
        self.native.visible_networks = lambda _: []
        self.run_round()
        self.assertIn(('comparison_begin', []), self.events)
        self.assertIn(('comparison_complete', []), self.events)
        self.assertFalse(any(op[0] == 'connect' for op in self.native.operations))
        self.native.visible_networks = original
        self.now += 11
        self.run_round()
        self.assertIn(('comparison_begin', ['Lab-401-AP', 'Lab-415-AP', 'Lab-329-AP']), self.events)

    def test_rejection_does_not_end_future_rounds(self):
        for _ in range(3):
            self.run_round()
            proposal = self.control.pending
            self.assertIsNotNone(proposal)
            self.assertTrue(self.control.answer(proposal.token, False))
            self.assertIsNone(self.control.take_approved())
            self.assertIsNone(self.worker.next_scope())
            self.now += 11
        self.assertEqual(sum(k == 'proposal' for k, _ in self.events), 3)

    def test_accepted_handoff_allows_next_proposal_but_needs_new_consent(self):
        self.run_round()
        first = self.control.pending
        self.control.answer(first.token, True)
        self.now += 11
        self.assertIsNone(self.worker.next_scope())  # Unconsumed consent is protected.
        ticket = self.control.take_approved()
        self.native.items[0].ssid = ticket.ssid
        self.worker.quality.measure = lambda n, a, s: metric(a.ssid, 95 if a.ssid == 'Lab-415-AP' else 50)
        self.run_round()
        second = self.control.pending
        self.assertNotEqual(first.token, second.token)
        self.assertEqual(second.primary_ssid, 'Lab-401-AP')
        self.assertIsNone(self.control.take_approved())
        self.assertFalse(self.control.answer(first.token, True))
        self.assertTrue(self.control.answer(second.token, True))
        self.assertEqual(self.control.take_approved().ssid, 'Lab-415-AP')

    def test_unanswered_proposal_is_preserved_until_expiry(self):
        self.run_round()
        first = self.control.pending
        self.now += 11
        self.assertIsNone(self.worker.next_scope())
        self.assertEqual(self.control.pending.token, first.token)
        self.now = first.expires_at + 1
        self.run_round()
        self.assertNotEqual(self.control.pending.token, first.token)
        self.assertFalse(self.control.answer(first.token, True))

    def test_expired_approval_does_not_block_comparison(self):
        self.run_round()
        first = self.control.pending
        self.control.answer(first.token, True)
        self.now = first.expires_at + 1
        self.assertIsNotNone(self.worker.next_scope())
        self.assertIsNone(self.control.take_approved())

    def test_manual_needs_selection_but_stable_and_quick_do_not(self):
        self.control.configure('fast', [])
        self.assertIsNone(self.worker.next_scope())
        self.control.configure('stable', [])
        self.assertEqual(self.worker.next_scope().mode, 'stable')
        self.control.configure('quick', [])
        self.assertEqual(self.worker.next_scope().mode, 'quick')

    def test_run_retries_exception_then_continues_and_stops(self):
        owner = self
        class Wake:
            def clear(self): pass
            def wait(self, seconds):
                owner.now += seconds
                if owner.now >= 1035:
                    owner.stop.set()
        self.worker.wake = Wake()
        rounds = []
        def compare(scope):
            rounds.append(self.now)
            if len(rounds) == 1:
                raise OSError('simulated temporary adapter failure')
        self.worker.compare = compare
        self.worker.run()
        self.assertEqual(rounds, [1000, 1010, 1020, 1030])
        self.assertTrue(any(k == 'log' and 'simulated' in v for k, v in self.events))

    def test_slow_round_defers_then_rotates_to_unmeasured_candidate(self):
        original = self.worker.quality.measure
        def slow_measure(*args):
            self.now += 200
            return original(*args)
        self.worker.quality.measure = slow_measure
        self.run_round()
        self.control.answer(self.control.pending.token, False)
        self.now += 11
        self.run_round()
        connects = [op[2] for op in self.native.operations if op[0] == 'connect']
        self.assertEqual(connects, ['Lab-401-AP', 'Lab-415-AP'])
        self.assertFalse(any(op[0] == 'connect' and op[1] == 'a' for op in self.native.operations))

    def test_stale_high_score_does_not_hide_fresh_candidate(self):
        original = self.worker.quality.measure
        def measure(native, adapter, stop):
            result = original(native, adapter, stop)
            if adapter.ssid == 'Lab-401-AP':
                result = type(result)(**dict(result.row(), measured_at=result.measured_at - 400))
            return result
        self.worker.quality.measure = measure
        self.run_round()
        self.assertEqual(self.control.pending.ssid, 'Lab-415-AP')
