"""Manual-mode Internet loss on an associated primary. No real adapters or traffic."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from engine import Engine
from demo_fixture import TEST_CONFIG as DEFAULTS
from policy import ModeControl
from probe import ProbeResult
from test_engine import FakeNative, FastStop
from test_fixed import StubScout
from winwifi import Candidate


class ManualOutageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.native = FakeNative(self.root)
        self.stop = FastStop()
        self.control = ModeControl('fast', ['Lab-415-AP'])
        self.config = dict(DEFAULTS, scan_wait_seconds=0.001)
        self.native.candidates = lambda guid: [
            Candidate('Lab-430-AP', 90),  # Stronger but not selected.
            Candidate('Lab-415-AP', 60),
        ]
        self.primary_online = lambda: False
        self.scout_online = True
        self.on_scout_probe = lambda: None
        self.ticks = 0
        self.proposals = []

    def check(self, adapter, stop):
        if adapter.guid == 'b':
            self.on_scout_probe()
            ok = self.scout_online
        else:
            ok = adapter.ssid != 'Lab-329-AP' or self.primary_online()
        self.native.operations.append(('probe', adapter.guid, adapter.ssid, ok))
        return ProbeResult(ok, 'simulated')

    def emit(self, key, value):
        if key == 'adapters':
            self.ticks += 1
            if self.ticks >= 10:
                self.stop.set()
        if key == 'proposal':
            self.proposals.append(value)

    def monitor(self):
        engine = Engine(self.root, self.config, self.stop, self.emit, self.control)
        engine.probe = Mock(check=self.check)
        engine.scout_factory = StubScout
        engine.quality = None
        with patch('controller.is_admin', return_value=True), patch('adapter_recovery.identity', return_value=''):
            engine.monitor(self.native)
        self.assertEqual(self.native.original, self.native.metrics)
        self.assertEqual(self.proposals, [])
        self.trace = [op for op in self.native.operations if op[0] in ('probe', 'connect', 'disconnect')]
        self.switches = [op for op in self.trace if op[0] in ('connect', 'disconnect')]

    def test_three_consecutive_failures_verify_selected_before_switch(self):
        self.monitor()
        self.assertEqual(self.trace[:3], [('probe', 'a', 'Lab-329-AP', False)] * 3)
        self.assertEqual(self.switches, [('connect', 'b', 'Lab-415-AP'), ('connect', 'a', 'Lab-415-AP')])
        verified = self.trace.index(('probe', 'b', 'Lab-415-AP', True))
        switched = self.trace.index(('connect', 'a', 'Lab-415-AP'))
        self.assertLess(verified, switched)
        self.assertIn(('probe', 'a', 'Lab-415-AP', True), self.trace[switched + 1:])

    def test_success_between_two_failure_bursts_resets_threshold(self):
        responses = iter([False, False, True, False, False, True])
        self.primary_online = lambda: next(responses, True)
        self.monitor()
        self.assertGreaterEqual(len(self.trace), 6)
        self.assertEqual(self.switches, [])

    def test_changed_primary_ip_resets_the_failure_count(self):
        def check_original():
            if self.ticks == 2:
                self.native.items[0].ipv4 = '192.168.1.25'
            return False
        self.primary_online = check_original
        self.monitor()
        self.assertEqual(self.trace[:5], [('probe', 'a', 'Lab-329-AP', False)] * 5)
        self.assertEqual(self.trace[5], ('connect', 'b', 'Lab-415-AP'))

    def test_mode_change_during_last_recheck_invalidates_handoff(self):
        def change_mode():
            self.control.configure('stable', [])
            self.primary_online = lambda: True
            return False
        self.on_scout_probe = lambda: setattr(self, 'primary_online', change_mode)
        self.monitor()
        self.assertEqual(self.switches, [('connect', 'b', 'Lab-415-AP')])

    def test_scout_moves_during_last_recheck_invalidates_handoff(self):
        def change_scout():
            self.native.items[1].ssid = 'Lab-430-AP'
            self.primary_online = lambda: True
            return False
        self.on_scout_probe = lambda: setattr(self, 'primary_online', change_scout)
        self.monitor()
        self.assertEqual(self.switches, [('connect', 'b', 'Lab-415-AP')])

    def test_recovered_original_internet_during_backup_probe_keeps_link(self):
        self.on_scout_probe = lambda: setattr(self, 'primary_online', lambda: True)
        self.monitor()
        self.assertIn(('probe', 'b', 'Lab-415-AP', True), self.trace)
        verified = self.trace.index(('probe', 'b', 'Lab-415-AP', True))
        self.assertIn(('probe', 'a', 'Lab-329-AP', True), self.trace[verified + 1:])
        self.assertEqual(self.switches, [('connect', 'b', 'Lab-415-AP')])

    def test_empty_selection_never_uses_unchecked_network_or_old_cached_result(self):
        self.control.configure('fast', [])
        self.monitor()
        self.assertEqual(self.switches, [])

    def test_missing_selected_network_never_uses_visible_alternatives(self):
        self.control.configure('fast', ['Lab-427-AP'])
        self.monitor()
        self.assertEqual(self.switches, [])

    def test_ineligible_and_protected_selections_are_not_recovery_targets(self):
        self.control.configure('fast', ['Home-5G', 'Lab-422-AP', 'Other-ABC'])
        self.config['protected_hotspot_ssids'] = ['Lab-422-AP']
        self.native.candidates = lambda guid: [Candidate(name, 90) for name in self.control.snapshot().selected]
        self.monitor()
        self.assertEqual(self.switches, [])

    def test_unreachable_candidate_cannot_replace_primary(self):
        self.scout_online = False
        self.monitor()
        self.assertIn(('probe', 'b', 'Lab-415-AP', False), self.trace)
        self.assertEqual(self.switches, [('connect', 'b', 'Lab-415-AP')])

    def test_stop_while_probing_spare_cancels_handoff(self):
        self.on_scout_probe = self.stop.set
        self.monitor()
        self.assertEqual(self.switches, [('connect', 'b', 'Lab-415-AP')])

    def test_unchecking_target_while_probing_cancels_handoff(self):
        self.on_scout_probe = lambda: self.control.configure('fast', [])
        self.monitor()
        self.assertEqual(self.switches, [('connect', 'b', 'Lab-415-AP')])

    def test_new_primary_network_during_spare_probe_is_not_overwritten(self):
        self.on_scout_probe = lambda: setattr(self.native.items[0], 'ssid', 'Lab-426-AP')
        self.monitor()
        self.assertEqual(self.native.items[0].ssid, 'Lab-426-AP')
        self.assertEqual(self.switches, [('connect', 'b', 'Lab-415-AP')])
