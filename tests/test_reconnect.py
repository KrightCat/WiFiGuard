import json
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest.mock import patch

from engine import Engine
from network_policy import name_pattern
from demo_fixture import TEST_CONFIG as DEFAULTS
from policy import ModeControl
from scout import ScoutWorker, CandidateCache
from test_engine import FakeNative, FakeProbe, FastStop
from test_modes import metric
from winwifi import Candidate


class ReconnectTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.native = FakeNative(self.root)
        self.stop = FastStop()
        self.native.items[0].state, self.native.items[0].ssid, self.native.items[0].ipv4 = 4, '', ''
        self.native.items[1].state, self.native.items[1].ssid, self.native.items[1].ipv4 = 1, 'Lab-329-AP', '192.168.1.3'
        self.native.items[1].signal = 60
        self.native.candidates = lambda _: [Candidate('Lab-329-AP', 60)]
        (self.root/'runtime').mkdir()
        (self.root/'runtime'/'last-primary.json').write_text(json.dumps({'guid':'a', 'ssid':'Lab-329-AP'}))

    @patch('controller.is_admin', return_value=True)
    def test_disconnected_primary_can_rejoin_last_network_verified_by_scout(self, _):
        owner = self
        class SynchronousScout(ScoutWorker):
            def start(self):
                self.cycle()
                if self.cache.best() is None: owner.stop.set()
            def request(self): pass
            def join(self): pass
        def emit(key, value):
            if key == 'log' and 'WLAN 2 已连接 Lab-329-AP' in value:
                self.stop.set()
        engine = Engine(self.root, DEFAULTS.copy(), self.stop, emit)
        engine.probe, engine.quality, engine.scout_factory = FakeProbe(True), None, SynchronousScout
        engine.monitor(self.native)
        self.assertIn(('connect', 'a', 'Lab-329-AP'), self.native.operations)
        self.assertNotIn(('disconnect', 'a'), self.native.operations)

    def worker(self, mode='stable'):
        cache = CandidateCache(300)
        cache.set_primary('Lab-329-AP')
        worker = ScoutWorker(self.native, *self.native.adapters(), DEFAULTS.copy(), name_pattern(DEFAULTS), FakeProbe(True), self.stop, cache, lambda *a: None)
        worker.control = ModeControl(mode)
        class Quality:
            def measure(self, native, adapter, stop): return metric(adapter.ssid)
        worker.quality = Quality() if mode == 'quick' else None
        return worker

    def test_scout_unexcludes_last_ssid_when_primary_drops(self):
        worker = self.worker()
        worker.cycle()
        self.assertEqual(worker.cache.best().ssid, 'Lab-329-AP')

    def test_quick_mode_can_recover_same_ssid_with_no_dhcp(self):
        self.native.items[0].state, self.native.items[0].ssid = 1, 'Lab-329-AP'
        worker = self.worker('quick')
        worker.compare(worker.control.snapshot())
        proposal = worker.control.take_approved()
        self.assertIsNotNone(proposal)
        self.assertEqual(proposal.ssid, 'Lab-329-AP')
        self.assertIn(('connect', 'b', 'Lab-329-AP'), self.native.operations)

    def test_healthy_primary_still_excluded_from_backup_candidates(self):
        self.native.items[0].state, self.native.items[0].ssid, self.native.items[0].ipv4 = 1, 'Lab-329-AP', '192.168.1.2'
        worker = self.worker()
        worker.cycle()
        self.assertIsNone(worker.cache.best())
        self.assertFalse(any(op[0] == 'connect' for op in self.native.operations))
