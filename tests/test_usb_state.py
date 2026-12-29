"""Synthetic IP Helper snapshots. These tests never open or modify a network."""
import ctypes as C
import socket
import unittest
from unittest.mock import patch

from winwifi import AdapterAddresses, AddressNode, Native, SocketAddress, UnicastNode


class PhoneUsbTests(unittest.TestCase):
    def setUp(self):
        self.buffers = []
        self.rows = []
        self.native = Native.__new__(Native)
        self.native.addresses_api = self.snapshot
        self.identity = self.enterContext(patch("adapter_recovery.identity", return_value=r"usb\vid_1234"))

    def snapshot(self, family, flags, reserved, buffer, size):
        self.assertEqual(family, 2)
        self.assertIn(flags, (0x80, 0x100))
        if not flags & 0x80:
            for row in self.rows:
                row.gateway = None
        for row, following in zip(self.rows, self.rows[1:]):
            row.next = C.addressof(following)
        C.memmove(buffer, C.byref(self.rows[0]), C.sizeof(AdapterAddresses))
        return 0

    def address(self, ip):
        data = C.create_string_buffer(b"\x02\x00\x00\x00" + socket.inet_aton(ip), 16)
        self.buffers.append(data)
        return SocketAddress(C.addressof(data), 16)

    def device(self, description="Remote NDIS Compatible Device #2", *, kind=6, up=1,
               ip="10.1.2.3", dad=4, gateway="10.1.2.1", name="以太网 3"):
        local = UnicastNode(dad_state=dad, address=self.address(ip))
        remote = AddressNode(address=self.address(gateway)) if gateway else None
        self.buffers.extend((local, remote))
        row = AdapterAddresses(if_type=kind, oper_status=up, description=description, name=name,
                               adapter_name=("{NIC%d}" % len(self.rows)).encode(),
                               unicast=C.addressof(local), gateway=C.addressof(remote) if remote else None)
        self.rows.append(row)

    def test_phone_in_mixed_snapshot_and_regular_inventory(self):
        self.device("MediaTek Wi-Fi 6 Wireless USB LAN Card", kind=71, name="WLAN 2")
        self.device("Realtek USB GbE Family Controller", name="以太网")
        self.device()
        self.assertEqual(self.native.phone_usb(), "以太网 3")
        self.identity.assert_called_once_with("nic2")
        self.assertEqual(len(self.native._addresses()), 3)

    def test_renamed_phone_interfaces(self):
        for driver in ("Android USB Ethernet", "RNDIS", "Apple Mobile Device Ethernet", "USB NCM Host Device"):
            with self.subTest(driver=driver):
                self.rows.clear()
                self.device(driver, name="我的手机")
                self.assertEqual(self.native.phone_usb(), "我的手机")

    def test_ordinary_and_virtual_adapters_do_not_pause(self):
        self.device("Microsoft Wi-Fi Direct Virtual Adapter", kind=71)
        self.device("Remote NDIS Filter")
        self.device("USB 2.0 Ethernet Adapter")
        self.device("VMware Virtual Ethernet Adapter for VMnet8")
        self.device("Remote NDIS Compatible Device", kind=71)
        self.assertEqual(self.native.phone_usb(), "")
        self.device()
        self.identity.return_value = r"root\virtual"
        self.assertEqual(self.native.phone_usb(), "")
        self.identity.return_value = ""
        self.assertEqual(self.native.phone_usb(), "")

    def test_disconnected_or_unusable_lease(self):
        self.device(up=2)
        self.device(dad=1)
        self.device(ip="169.254.1.3")
        self.device(ip="0.0.0.0")
        self.device(ip="127.0.0.1")
        self.device(gateway=None)
        self.device(gateway="0.0.0.0")
        self.device(gateway="169.254.1.1")
        self.assertEqual(self.native.phone_usb(), "")
