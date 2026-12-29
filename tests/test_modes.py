from dataclasses import asdict
import tempfile
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

from engine import Engine
from network_policy import name_pattern
from demo_fixture import TEST_CONFIG as DEFAULTS
from policy import ModeControl
from probe import ProbeResult
from quality import QualityResult, quality_score, summarize
from scout import CandidateCache, ScoutWorker
from test_engine import FakeNative, FakeProbe, FastStop


def metric(ssid, score=80):
    return QualityResult(ssid, "WLAN", "b", 60, True, 0, 20, 2, 10, 10, score, time.time(), "test",
                         observation_seconds=60, observations=3, stable=True, download_mbps=score)


class PolicyTests(unittest.TestCase):
    def test_no_switch_without_explicit_yes(self):
        control = ModeControl("fast", ["Lab-415-AP"])
        item = control.propose("Lab-415-AP", "Lab-329-AP", 0, metric("Lab-415-AP").row())
        self.assertIsNone(control.take_approved())
        self.assertTrue(control.answer(item.token, False))
        self.assertIsNone(control.take_approved())
        item = control.propose("Lab-415-AP", "Lab-329-AP", 0, metric("Lab-415-AP").row())
        self.assertTrue(control.answer(item.token, True))
        self.assertEqual(control.take_approved().ssid, "Lab-415-AP")
        self.assertIsNone(control.take_approved())

    def test_old_selection_mode_or_expired_proposal_cannot_switch(self):
        for invalidate in (lambda c: c.configure("stable", ["Lab-415-AP"]),
                           lambda c: c.configure("fast", ["Lab-401-AP"]),
                           lambda c: c.cancel_pending()):
            control = ModeControl("fast", ["Lab-415-AP"])
            item = control.propose("Lab-415-AP", "Lab-329-AP", 0, metric("Lab-415-AP").row())
            invalidate(control)
            self.assertFalse(control.answer(item.token, True))
            self.assertIsNone(control.take_approved())
        control = ModeControl("fast", ["Lab-415-AP"])
        item = control.propose("Lab-415-AP", "Lab-329-AP", 0, metric("Lab-415-AP").row(), lifetime=-1)
        self.assertFalse(control.answer(item.token, True))

    def test_unselected_network_cannot_be_proposed(self):
        control = ModeControl("fast", ["Lab-401-AP"])
        self.assertIsNone(control.propose("Lab-415-AP", "Lab-329-AP", 0, metric("Lab-415-AP").row()))

    def test_comparison_request_is_single_use(self):
        control = ModeControl("fast", ["Lab-415-AP"])
        control.request_compare()
        self.assertEqual(control.take_compare().selected, ("Lab-415-AP",))
        self.assertIsNone(control.take_compare())


class QualityTests(unittest.TestCase):
    def test_loss_latency_and_jitter(self):
        loss, latency, jitter, sent, received, note = summarize({"a": [10, 20, None, 30, 40]})
        self.assertEqual((loss, latency, jitter, sent, received), (20.0, 25.0, 10.0, 5, 4))

    def test_fully_filtered_icmp_is_unknown_not_fake_hundred_percent(self):
        values = summarize({"a": [None]*5, "b": [None]*5})
        self.assertIsNone(values[0])
        self.assertIsNone(values[1])
        self.assertEqual(values[3:5], (10, 0))

    def test_one_reply_per_target_does_not_fabricate_zero_jitter(self):
        result = summarize({"a": [10, None], "b": [None, 20]})
        self.assertEqual(result[0], 50.0)
        self.assertIsNone(result[2])

    def test_loss_outweighs_signal_and_offline_is_zero(self):
        self.assertGreater(quality_score(True, 0, 30, 2, 40), quality_score(True, 40, 30, 2, 90))
        self.assertEqual(quality_score(False, 0, 1, 0, 100), 0)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.native = FakeNative(self.root)
        self.stop = FastStop()
        self.events = []

    def worker(self, selected):
        control = ModeControl("fast", selected)
        control.request_compare()
        scope = control.take_compare()
        cache = CandidateCache(300)
        cache.set_primary("Lab-329-AP")
        import re
        worker = ScoutWorker(self.native, *self.native.adapters(), DEFAULTS.copy(), name_pattern(DEFAULTS), FakeProbe(), self.stop, cache,
                             lambda key, value: self.events.append((key, value)))
        worker.control = control
        worker.config["scan_wait_seconds"] = 0.001
        class FakeQuality:
            def measure(inner, native, adapter, stop):
                return metric(adapter.ssid, 40 if adapter.guid == 'a' else 80)
        worker.quality = FakeQuality()
        # These tests exercise selection/consent; sustained assessment has its own fake-clock tests.
        worker.manual.assess = lambda native, adapter, quality, stop, budget, emit: quality.measure(native, adapter, stop)
        return worker, scope, control

    def test_only_selected_are_connected_and_primary_never_changes_during_compare(self):
        worker, scope, control = self.worker(["Lab-415-AP"])
        worker.compare(scope)
        self.assertEqual([op for op in self.native.operations if op[0] == "connect"], [("connect", "b", "Lab-415-AP")])
        self.assertFalse(any(op[0] in ("connect", "disconnect") and op[1] == "a" for op in self.native.operations))
        self.assertIsNotNone(control.pending)
        self.assertIsNone(control.take_approved())

    def test_unseen_selected_network_is_skipped_without_touching_primary(self):
        worker, scope, control = self.worker(["Lab-401-AP"])
        worker.compare(scope)
        self.assertFalse(any(op[0] == "connect" for op in self.native.operations))
        self.assertIsNone(control.pending)
        failed = [v for k, v in self.events if k == "quality"]
        self.assertEqual(failed, [])

    @patch("controller.is_admin", return_value=True)
    def test_explicit_confirmation_executes_on_primary_only(self, _):
        from test_fixed import StubScout
        control = ModeControl("fast", ["Lab-415-AP"])
        proposal = control.propose("Lab-415-AP", "Lab-329-AP", 0, metric("Lab-415-AP").row())
        self.assertTrue(control.answer(proposal.token, True))
        def emit(key, value):
            if key == "log" and "WLAN 2 已连接 Lab-415-AP" in value:
                self.stop.set()
        engine = Engine(self.root, DEFAULTS.copy(), self.stop, emit, control)
        engine.probe, engine.quality, engine.scout_factory = FakeProbe(), None, StubScout
        self.native.on_connect = lambda: setattr(engine.probe, "healthy", True)
        engine.monitor(self.native)
        self.assertIn(("connect", "a", "Lab-415-AP"), self.native.operations)
        self.assertFalse(any(op[0] == "connect" and op[1] == "b" for op in self.native.operations))

    @patch("controller.is_admin", return_value=True)
    def test_changed_primary_invalidates_previous_confirmation(self, _):
        from test_fixed import StubScout
        control = ModeControl("fast", ["Lab-415-AP"])
        proposal = control.propose("Lab-415-AP", "Lab-401-AP", 0, metric("Lab-415-AP").row())
        control.answer(proposal.token, True)
        def emit(key, value):
            if key == "status" and "主用 WLAN 2 联网正常" in value:
                self.stop.set()
        engine = Engine(self.root, DEFAULTS.copy(), self.stop, emit, control)
        engine.probe, engine.quality, engine.scout_factory = FakeProbe(healthy=True), None, StubScout
        engine.monitor(self.native)
        self.assertFalse(any(op[0] == "connect" for op in self.native.operations))
        self.assertIsNone(control.pending)

    def test_changing_selection_cancels_old_comparison(self):
        worker, scope, control = self.worker(["Lab-415-AP"])
        self.native.on_connect = lambda: control.configure("fast", ["Lab-401-AP"])
        worker.compare(scope)
        self.assertIsNone(control.pending)

    @patch("controller.is_admin", return_value=True)
    def test_disconnected_manual_mode_without_selection_does_not_connect_arbitrary_networks(self, _):
        from test_fixed import StubScout
        control = ModeControl("fast", [])
        self.native.items[0].state, self.native.items[0].ipv4 = 4, ""
        def emit(key, value):
            if key == "status" and "请先勾选" in value:
                self.stop.set()
        engine = Engine(self.root, DEFAULTS.copy(), self.stop, emit, control)
        engine.probe, engine.quality, engine.scout_factory = FakeProbe(), None, StubScout
        engine.monitor(self.native)
        self.assertFalse(any(op[0] == "connect" for op in self.native.operations))
