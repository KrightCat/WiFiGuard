"""Synthetic WLAN API replies only. No real interface is opened."""
import ctypes as C
import threading
import unittest
from unittest.mock import Mock

from inventory import scan_inventory
from winwifi import (Adapter, ERROR_NDIS_DOT11_POWER_STATE_INVALID, GUID, InterfaceInfo,
                     Native, PTR, U32, check)


WLAN = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
USB = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


def set_pointer(out, buffer):
    C.cast(out, C.POINTER(PTR))[0] = C.addressof(buffer)


def interface_list(*interfaces):
    buf = C.create_string_buffer(8 + C.sizeof(InterfaceInfo) * len(interfaces))
    U32.from_buffer(buf).value = len(interfaces)
    for i, (guid, state) in enumerate(interfaces):
        row = InterfaceInfo.from_buffer(buf, 8 + C.sizeof(InterfaceInfo) * i)
        row.id = GUID.parse(guid)
        row.state = state
    return buf


class WlanErrorTests(unittest.TestCase):
    def setUp(self):
        self.native = Native.__new__(Native)
        self.native.handle = None
        self.native.free = Mock()
        self.native.set_interface = Mock(return_value=0)
        self.internal = Adapter(WLAN, "WLAN", "internal", 1)
        self.usb = Adapter(USB, "WLAN 2", "external", 2)

    def test_signed_and_unsigned_wireless_errors_are_os_errors(self):
        self.assertIsNone(check(0))
        power = ERROR_NDIS_DOT11_POWER_STATE_INVALID
        for code in (power, C.c_int32(power).value, 0x80004005, 1168):
            with self.subTest(code=code), self.assertRaises(OSError) as caught:
                check(code)
            self.assertEqual(caught.exception.winerror, C.c_int32(code).value)
            if (code & 0xFFFFFFFF) == power:
                self.assertIn('无线开关已关闭', str(caught.exception))

    def test_radio_off_only_affects_its_own_inventory(self):
        self.native.adapters = Mock(return_value=[self.usb, self.internal])
        self.native.available = Mock(return_value=ERROR_NDIS_DOT11_POWER_STATE_INVALID)
        visible = self.native.visible_networks
        self.native.visible_networks = lambda guid: visible(guid) if guid == USB else [dict(ssid="Lab-430-AP")]
        inventory = scan_inventory(self.native, {}, threading.Event(), False)
        self.assertEqual(set(inventory['errors']), {USB})
        self.assertEqual(inventory['radio_off'], [USB])
        self.assertIn("无线开关已关闭", inventory['errors'][USB])
        self.assertEqual([row['adapter_guid'] for row in inventory['rows']], [WLAN])

    def mock_radio(self, *states, size=None):
        words = [len(states)]
        for index, (software, hardware) in enumerate(states):
            words.extend((index, software, hardware))
        buf = (U32 * len(words))(*words)

        def query(handle, guid, opcode, reserved, length, data, kind):
            self.assertEqual(opcode, 4)
            C.cast(length, C.POINTER(U32))[0] = C.sizeof(buf) if size is None else size
            set_pointer(data, buf)
            return 0
        self.native.query = query
        return buf

    def test_radio_enabled_checks_each_phy_without_setting_interface(self):
        for states, expected in [([(1, 1)], True), ([(1, 2)], False), ([(2, 1)], False),
                                 ([(2, 2), (1, 1)], True), ([(0, 2), (2, 0)], False)]:
            with self.subTest(states=states):
                self.mock_radio(*states)
                self.assertIs(self.native.radio_enabled(USB), expected)
        self.assertEqual(self.native.free.call_count, 5)
        self.native.set_interface.assert_not_called()

    def test_radio_unavailable_never_reported_as_enabled_or_disabled(self):
        for states, size in [([], None), ([(1, 1)], 8), ([(1, 0)], None), ([(0, 1)], None)]:
            with self.subTest(states=states, size=size), self.assertRaises(OSError):
                self.mock_radio(*states, size=size)
                self.native.radio_enabled(USB)
        self.native.query = Mock(return_value=1168)
        with self.assertRaises(OSError) as caught:
            self.native.radio_enabled(USB)
        self.assertEqual(caught.exception.winerror, 1168)
        self.assertEqual(self.native.free.call_count, 4)
        self.native.set_interface.assert_not_called()

    def test_radio_on_does_not_edit_os_buffer_or_partially_set_hardware_blocked_radio(self):
        buf = self.mock_radio((2, 1), (1, 2))
        with self.assertRaises(RuntimeError):
            self.native.radio_on(USB)
        self.native.set_interface.assert_not_called()
        self.assertEqual(buf[2], 2)
        buf = self.mock_radio((2, 1), (1, 1))
        self.native.radio_on(USB)
        self.native.set_interface.assert_called_once()
        self.assertEqual(buf[2], 2)

    def mock_interfaces(self, *buffers):
        def enum(handle, reserved, out):
            set_pointer(out, buffers[self.native.enum.call_count - 1])
            return 0
        self.native.enum = Mock(side_effect=enum)

    def test_usb_arrival_between_ip_and_wifi_reads_retries_both(self):
        both = interface_list((WLAN, 4), (USB, 4))
        self.mock_interfaces(both, both)
        self.native._addresses = Mock(side_effect=[{WLAN: self.internal}, {WLAN: self.internal, USB: self.usb}])
        self.assertEqual(self.native.adapters(), [self.internal, self.usb])
        self.assertEqual(self.native.free.call_count, 2)

    def test_unplug_during_connection_query_keeps_remaining_adapter(self):
        self.mock_interfaces(interface_list((WLAN, 4), (USB, 1)), interface_list((WLAN, 4)))
        self.native._addresses = Mock(side_effect=[{WLAN: self.internal, USB: self.usb}, {WLAN: self.internal}])
        self.native.query = Mock(return_value=1168)
        self.assertEqual(self.native.adapters(), [self.internal])
        self.assertEqual(self.native.free.call_count, 2)

    def test_unreadable_connected_adapter_never_becomes_false_disconnect(self):
        both = interface_list((WLAN, 4), (USB, 1))
        self.mock_interfaces(both, both)
        self.native._addresses = Mock(return_value={WLAN: self.internal, USB: self.usb})
        self.native.query = Mock(return_value=5)
        with self.assertRaises(OSError) as caught:
            self.native.adapters()
        self.assertEqual(caught.exception.winerror, 5)
        self.assertEqual(self.native.free.call_count, 2)
        self.native.set_interface.assert_not_called()
