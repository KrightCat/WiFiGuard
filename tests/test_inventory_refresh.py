import threading
import unittest
from unittest.mock import Mock

from inventory import read_inventory
from winwifi import Adapter


class InventoryRefreshTests(unittest.TestCase):
    def setUp(self):
        self.native = Mock()
        self.first = Adapter('a', 'WLAN', 'internal', 1)
        self.second = Adapter('b', 'WLAN 2', 'usb', 2)
        self.native.adapters.return_value = [self.first, self.second]
        self.native.visible_networks.return_value = [dict(ssid='Lab-430-AP')]
        self.lock = threading.Lock()

    def read(self, active):
        return read_inventory(self.native, {'scan_wait_seconds': 0}, threading.Event(),
                              active, self.lock)

    def test_busy_scout_reads_cache_without_active_scan(self):
        with self.lock:
            for active in (True, False):
                data = self.read(active)
                self.assertEqual(data['cached_busy'], active)
                self.assertEqual([r['adapter_name'] for r in data['rows']], ['WLAN', 'WLAN 2'])
                self.assertTrue(self.lock.locked())
        self.native.scan.assert_not_called()

    def test_usb_appears_during_scan(self):
        self.native.adapters.side_effect = [[self.first], [self.first, self.second]]
        data = self.read(True)
        self.native.scan.assert_called_once_with('a')
        self.assertEqual(len(data['rows']), 2)
        self.assertFalse(self.lock.locked())

    def test_empty_cache_does_not_hide_adapter(self):
        self.native.visible_networks.side_effect = [[], OSError('unavailable')]
        data = self.read(False)
        self.assertEqual([a['name'] for a in data['adapters']], ['WLAN', 'WLAN 2'])
        self.assertEqual(data['rows'], [])
        self.assertIn('b', data['errors'])
        self.native.scan.assert_not_called()

    def test_scan_exception_releases_lock(self):
        self.native.adapters.side_effect = RuntimeError('driver starting')
        with self.assertRaises(RuntimeError):
            self.read(True)
        self.assertFalse(self.lock.locked())
