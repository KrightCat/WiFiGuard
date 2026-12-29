"""Only simulated adapters. No changes to the computer's Wi-Fi radios."""
import unittest
from unittest.mock import Mock

import test_periodic


class ScoutGuardTests(unittest.TestCase):
    def setUp(self):
        test_periodic.PeriodicTests.setUp(self)
        self.worker.survey_review.assess = self.worker.manual.assess

    def run_mode(self, mode):
        if mode == 'cycle':
            return self.worker.cycle()
        self.control.configure('stable' if mode == 'review' else mode, ['Lab-401-AP', 'Lab-415-AP'])
        if mode == 'review':
            self.control.request_compare(review_all=True)
        self.worker.compare(self.worker.next_scope())

    def test_missing_primary_never_uses_old_snapshot(self):
        self.native.items.pop(0)
        for mode in ('cycle', 'stable', 'fast', 'quick', 'review'):
            with self.subTest(mode=mode):
                self.run_mode(mode)
                self.assertEqual(self.native.operations, [])

    def test_index_change_on_either_adapter_breaks_identity(self):
        for adapter in self.native.items:
            adapter.index += 1
            self.run_mode('quick')
            self.assertEqual(self.native.operations, [])
            adapter.index -= 1

    def test_unplug_during_scan_preserves_remaining_connection(self):
        for mode in ('cycle', 'stable', 'fast', 'quick', 'review'):
            with self.subTest(mode=mode):
                self.native.items = [self.worker.primary, self.worker.scout]
                self.native.scan = lambda guid: self.native.items.pop(0)
                self.run_mode(mode)
                self.assertFalse(any(op[0] == 'connect' for op in self.native.operations))
                self.assertIsNone(self.control.pending)
                self.assertIsNone(self.control.approved)

    def test_both_radios_off_or_unreadable(self):
        for enabled in (Mock(return_value=False), Mock(side_effect=OSError('radio unavailable'))):
            self.native.radio_enabled = enabled
            for mode in ('cycle', 'stable', 'fast', 'quick', 'review'):
                with self.subTest(mode=mode):
                    self.run_mode(mode)
                    self.assertEqual(self.native.operations, [])

    def test_both_radios_turned_off_after_scan(self):
        self.native.radio_enabled = lambda guid: True
        self.native.scan = lambda guid: setattr(self.native, 'radio_enabled', lambda ident: False)
        self.run_mode('review')
        self.assertEqual(self.native.operations, [('radio', 'b')])

    def test_scout_radio_query_error_despite_primary_on(self):
        self.native.radio_enabled = Mock(side_effect=[True, OSError('cannot query scout')])
        self.run_mode('quick')
        self.assertEqual(self.native.operations, [])

    def test_wifi_disconnected_but_primary_device_present(self):
        primary = self.native.items[0]
        primary.state, primary.ssid, primary.ipv4 = 4, '', ''
        self.native.radio_enabled = lambda guid: True
        self.run_mode('quick')
        self.assertIn(('connect', 'b', 'Lab-401-AP'), self.native.operations)
        self.assertIsNotNone(self.control.approved)

    def test_unplug_after_first_assessment_cancels_approval(self):
        self.native.on_connect = lambda: self.native.items.pop(0)
        self.run_mode('quick')
        self.assertEqual([op for op in self.native.operations if op[0] == 'connect'],
                         [('connect', 'b', 'Lab-401-AP')])
        self.assertIsNone(self.control.approved)

    def test_unplug_at_completion_cannot_queue_switch(self):
        def emit(key, value):
            if key == 'comparison_complete':
                self.native.items.pop(0)
        self.worker.emit = emit
        self.run_mode('quick')
        self.assertIsNone(self.control.approved)
