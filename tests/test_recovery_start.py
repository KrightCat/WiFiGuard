import tempfile
import threading
import unittest
from pathlib import Path
from contextlib import nullcontext
from unittest.mock import patch, Mock
from engine import Engine, MetricJournal
from demo_fixture import TEST_CONFIG as DEFAULTS
from test_engine import FakeNative


class RecoveryStart(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.native = FakeNative(self.root)
        self.path = self.root / 'runtime' / 'metrics.json'
        MetricJournal(self.path, self.native, lambda *_: None).save(self.native.adapters())
        self.original_record = self.path.read_bytes()
        self.native.set_metric(7, 2, 10)
        self.engine = Engine(self.root, DEFAULTS.copy(), threading.Event(), lambda *_: None)
        self.engine.monitor = Mock()
        self.enterContext(patch('engine.Native', return_value=nullcontext(self.native)))
        self.enterContext(patch('engine.InstanceLock', return_value=nullcontext()))

    @patch('engine.is_admin', return_value=True)
    def test_restores_before_monitor_without_connecting(self, _):
        def monitor(native):
            self.assertFalse(self.path.exists())
            self.assertEqual(native.metrics, native.original)
        self.engine.monitor.side_effect = monitor
        self.assertTrue(self.engine.run('monitor'))
        self.engine.monitor.assert_called_once()
        self.assertFalse(any(op[0] in ('connect','disconnect') for op in self.native.operations))

    @patch('engine.is_admin', return_value=True)
    def test_failed_restore_preserves_record_and_prevents_monitor(self, _):
        self.native.set_metric = Mock(side_effect=OSError('adapter unavailable'))
        with self.assertRaises(RuntimeError): self.engine.run('monitor')
        self.engine.monitor.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.original_record)

    @patch('engine.is_admin', return_value=False)
    def test_requires_admin_and_preserves_record(self, _):
        with self.assertRaises(RuntimeError): self.engine.run('monitor')
        self.engine.monitor.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.original_record)

    @patch('engine.is_admin', return_value=True)
    def test_stop_during_recovery_does_not_start_monitor(self, _):
        self.engine.emit = lambda *_: self.engine.stop.set()
        self.assertFalse(self.engine.run('monitor'))
        self.engine.monitor.assert_not_called()
