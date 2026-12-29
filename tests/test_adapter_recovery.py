import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import adapter_recovery as recovery
from engine import MetricJournal
from test_engine import FakeNative


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.native = FakeNative(self.root)
        self.devices = {'a': 'usb-device', 'b': 'pci-device', 'new': 'usb-device'}
        self.identity = patch('adapter_recovery.identity', side_effect=lambda g: self.devices.get(g, ''))
        self.identity.start()
        self.addCleanup(self.identity.stop)
        self.removed = patch('adapter_recovery.removed', return_value=True)
        self.removed.start()
        self.addCleanup(self.removed.stop)
        self.path = self.root / 'runtime' / 'metrics.json'
        self.journal = MetricJournal(self.path, self.native, lambda *a: None)
        self.journal.save(self.native.adapters())
        self.original = self.path.read_bytes()
        self.native.operations.clear()

    def reinstall(self):
        self.native.items[0].guid = 'new'
        self.native.items[0].name = 'WLAN 3'

    def test_reinstall_archives_and_leaves_new_driver_metrics_untouched(self):
        self.reinstall()
        self.journal.restore()
        self.assertFalse(self.path.exists())
        self.assertEqual(next((self.root / 'backups').glob('*.json')).read_bytes(), self.original)
        self.assertFalse(any(op[1] == 7 for op in self.native.operations))
        self.assertEqual(recovery.find_role(self.root, 'WLAN 2', self.native.adapters()).guid, 'new')

    def test_unplug_preserves_journal_and_does_not_rebind(self):
        self.native.items.pop(0)
        with self.assertRaisesRegex(RuntimeError, '未接入'):
            self.journal.restore()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertIsNone(recovery.find_role(self.root, 'WLAN 2', self.native.adapters()))

    def test_same_name_different_device_is_not_reinstallation(self):
        self.reinstall()
        self.native.items[0].name = 'WLAN 2'
        self.devices['new'] = 'different-usb'
        with self.assertRaises(RuntimeError):
            self.journal.restore()
        self.assertTrue(self.path.exists())

    def test_old_registration_still_present_is_not_retired(self):
        self.reinstall()
        with patch('adapter_recovery.removed', return_value=False):
            with self.assertRaises(RuntimeError):
                self.journal.restore()
        self.assertTrue(self.path.exists())

    def test_ambiguous_device_identity_preserves_record(self):
        self.reinstall()
        self.devices['b'] = 'usb-device'
        with self.assertRaises(RuntimeError):
            self.journal.restore()
        self.assertTrue(self.path.exists())

    def test_legacy_record_without_identity_is_preserved(self):
        state = json.loads(self.original)
        for row in state['metrics']:
            row.pop('device_id')
        recovery.write_json(self.path, state)
        self.reinstall()
        with self.assertRaises(RuntimeError):
            self.journal.restore()
        self.assertTrue(self.path.exists())

    def test_backup_failure_prevents_any_metric_change(self):
        self.reinstall()
        with patch('adapter_recovery.archive', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.journal.restore()
        self.assertEqual(self.native.operations, [])
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_remaining_restore_failure_retains_original_and_backup(self):
        self.reinstall()
        with patch.object(self.native, 'set_metric', side_effect=OSError('denied')):
            with self.assertRaises(RuntimeError):
                self.journal.restore()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(len(list((self.root / 'backups').glob('*.json'))), 1)
        self.journal.restore()
        self.assertFalse(self.path.exists())

    def test_role_alias_survives_new_monitor_and_restart(self):
        self.reinstall()
        self.journal.restore()
        self.journal.save(self.native.adapters())
        self.assertEqual(recovery.find_role(self.root, 'WLAN 2', self.native.adapters()).guid, 'new')
        self.assertEqual(recovery.find_role(self.root, 'a', self.native.adapters()).guid, 'new')

    def test_replug_original_guid_restores_normally(self):
        self.journal.restore()
        self.assertFalse(self.path.exists())
        self.assertEqual(len(self.native.operations), 4)
