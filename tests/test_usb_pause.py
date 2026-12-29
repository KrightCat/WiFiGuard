"""USB sharing tests. No Windows adapters, network access or persistent files."""
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

from engine import Engine, MetricJournal
from demo_fixture import TEST_CONFIG as DEFAULTS
from policy import ModeControl
from test_engine import FakeNative, FakeProbe, FastStop
from test_fixed import StubScout
from usb_pause import UsbStop


class PhonePauseTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.native = FakeNative(self.root)
        self.usb = '以太网 3'
        self.native.phone_usb = lambda: self.usb
        self.stop = FastStop()
        self.path = self.root / 'runtime' / 'metrics.json'
        self.events = []
        self.callback = lambda key, value: None
        self.engine = Engine(self.root, DEFAULTS.copy(), self.stop, self.emit,
                             ModeControl('fast', ['Lab-415-AP']))
        self.engine.scout_factory = StubScout
        self.engine.probe = FakeProbe(True)
        self.engine.quality = None
        self.enterContext(patch('engine.Native', side_effect=lambda: nullcontext(self.native)))
        self.enterContext(patch('controller.is_admin', return_value=True))

    def emit(self, key, value):
        self.events.append((key, value))
        if len(self.events) > 150:
            self.stop.set()
            self.fail('monitor did not exit')
        self.callback(key, value)

    def test_usb_defers_old_metric_recovery_and_driver_scan(self):
        MetricJournal(self.path, self.native, self.emit).save(self.native.adapters())
        old = self.path.read_bytes()
        self.native.adapters = Mock(side_effect=AssertionError('Wi-Fi should not be queried'))
        self.engine.control.pending = object()
        self.callback = lambda k,v: self.stop.set() if k == 'usb_pause' else None
        with patch('device_watch.rescan_usb') as scan:
            self.assertFalse(self.engine.run_monitor())
            scan.assert_not_called()
        self.assertIsNone(self.engine.control.pending)
        self.assertEqual(self.native.operations, [])
        self.assertEqual(self.path.read_bytes(), old)
        self.assertIn(('proposal_invalid', None), self.events)
        self.assertIn(('candidate', None), self.events)

    def test_usb_disappearance_needs_two_absent_reads_before_resume(self):
        self.native.phone_usb = Mock(side_effect=['以太网 3', '', '以太网 3', '', '', '', ''])
        self.engine.monitor = Mock()
        self.assertTrue(self.engine.run_monitor())
        self.engine.monitor.assert_called_once_with(self.native)
        messages = [v for k,v in self.events if k == 'usb_pause']
        self.assertEqual(len(messages), 2)
        self.assertIn('以太网 3', messages[0])
        self.assertEqual(messages[1], '')
        self.assertFalse(self.stop.is_set())
        self.assertIs(self.engine.stop, self.stop)
        self.assertEqual(self.engine.control.snapshot().selected, ('Lab-415-AP',))

    def test_usb_arrival_during_monitor_restores_priority_and_resumes(self):
        self.usb = ''
        starts = []
        def transition(key, value):
            if key == 'status' and '联网正常' in value:
                starts.append(value)
                if len(starts) == 1:
                    self.usb = '以太网 3'
                else:
                    self.stop.set()
            if key == 'usb_pause' and value:
                self.assertFalse(self.path.exists())
                self.assertEqual(self.native.metrics, self.native.original)
                self.assertFalse(self.stop.is_set())
                self.usb = ''
        self.callback = transition
        with patch.object(UsbStop, 'interval', 0):
            self.assertTrue(self.engine.run_monitor())
        self.assertEqual(len(starts), 2)
        self.assertIn(('usb_pause', ''), self.events)
        self.assertEqual(self.engine.control.snapshot().mode, 'fast')
        self.assertEqual(self.native.metrics, self.native.original)
        self.assertFalse(any(op[0] in ('connect', 'disconnect') for op in self.native.operations))
        self.assertIs(self.engine.stop, self.stop)

    def test_usb_arrival_and_sudden_adapter_removal_keep_rollback(self):
        self.usb = ''
        removed = []
        def transition(key, value):
            if key == 'status' and '联网正常' in value:
                if not removed:
                    self.usb = '以太网 3'
                    removed.append(self.native.items.pop())
                else:
                    self.stop.set()
            if key == 'usb_pause' and value:
                self.assertTrue(self.path.exists())
                self.native.items.append(removed[0])
                self.usb = ''
        self.callback = transition
        with patch.object(UsbStop, 'interval', 0):
            self.assertTrue(self.engine.run_monitor())
        self.assertIn(('usb_pause',''), self.events)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.native.metrics, self.native.original)

    def test_user_stop_during_pause_does_not_resume(self):
        self.engine.monitor = Mock()
        self.callback = lambda k,v: self.stop.set() if k == 'usb_pause' else None
        self.assertFalse(self.engine.run_monitor())
        self.engine.monitor.assert_not_called()
        self.assertNotIn(('usb_pause', ''), self.events)

    def test_read_error_fails_closed(self):
        self.native.phone_usb = Mock(side_effect=OSError('temporarily unavailable'))
        self.callback = lambda k,v: self.stop.set() if k == 'usb_pause' else None
        self.assertFalse(self.engine.run_monitor())
        self.assertTrue(any(k == 'usb_pause' and '无法确认' in v for k,v in self.events))
        self.assertEqual(self.native.operations, [])

    def test_usb_preempts_a_new_driver_warning(self):
        self.native.items.pop()
        self.native.phone_usb = Mock(side_effect=['', '以太网 3'])
        self.callback = lambda k,v: self.stop.set() if k == 'usb_pause' else None
        with patch('engine.DeviceWait.pause') as pause:
            self.assertFalse(self.engine.run_monitor())
            pause.assert_not_called()
        self.assertEqual(self.native.operations, [])

    def test_usb_clears_previous_missing_device_banner(self):
        self.native.items.pop()
        self.usb = ''
        def transition(key, value):
            if key == 'device_wait' and value:
                self.usb = '以太网 3'
            if key == 'usb_pause':
                self.stop.set()
        self.callback = transition
        self.assertFalse(self.engine.run_monitor())
        self.assertIn(('device_wait', ''), self.events)
        self.assertEqual(self.native.operations, [])

    def test_usb_arrival_rolls_back_unconsumed_priority_transaction(self):
        journal = self.engine.initial_journal = MetricJournal(self.path, self.native, self.emit)
        journal.save(self.native.adapters())
        self.native.set_metric(7, 2, 5000)
        self.callback = lambda k,v: self.stop.set() if k == 'usb_pause' else None
        self.assertFalse(self.engine.run_monitor())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.native.metrics, self.native.original)
        self.assertIsNone(self.engine.initial_journal)

    def test_latched_cancellation_interrupts_long_wait_and_exits_scout(self):
        user = threading.Event()
        with patch.object(UsbStop, 'interval', .01):
            gate = UsbStop(user, self.native)
            started = time.monotonic()
            self.assertTrue(gate.wait(2))
            self.assertLess(time.monotonic() - started, 1)
            self.usb = ''
            self.assertTrue(gate.is_set())
            self.assertFalse(user.is_set())
