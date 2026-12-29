"""Synthetic local IP Helper data. No Windows calls, packets or configuration changes."""
import ctypes as C
import socket
from unittest import TestCase
from unittest.mock import Mock, patch

from test_wifi_addresses import _Records
from traffic_source import TrafficSource, _Table, _Route
from winwifi import PTR, U32

V4, V6 = socket.AF_INET, socket.AF_INET6


class TrafficSourceTests(TestCase):
    def setUp(self):
        self.links = {}
        self.descriptions = {}
        self.rows = []
        self.ids = {}
        self.enterContext(patch('traffic_source.identity', side_effect=lambda key: self.ids.get(key, '')))
        self.source = object.__new__(TrafficSource)
        self.source._table = self.table
        self.source._free = Mock()
        self.source._addresses = self.addresses
        self.source._best = Mock(return_value=1168)

    def add(self, index, name, bus, metric, *, ip='192.0.2.34', kind=6, up=True, state=4):
        guid = f'00000000-0000-0000-0000-{index:012x}'
        self.ids[guid] = bus + '\\test'
        self.links[index] = (guid, name, metric, ip, kind, up, state)
        return index

    def route(self, index, metric=0, family=V4, **overrides):
        values = dict(index=index, luid=1000+index, metric=metric, family=family, valid=3600)
        self.rows.append(_Route(**(values | overrides)))

    def table(self, family, pointer):
        self.assertEqual(family, socket.AF_UNSPEC)
        self.buf = C.create_string_buffer(_Table.first.offset + C.sizeof(_Route)*len(self.rows))
        U32.from_buffer(self.buf).value = len(self.rows)
        routes = (_Route*len(self.rows)).from_buffer(self.buf, _Table.first.offset)
        routes[:] = self.rows
        C.cast(pointer, C.POINTER(PTR))[0] = C.addressof(self.buf)
        return 0

    def addresses(self, family, flags, reserved, buffer, size):
        self.assertEqual(family, socket.AF_UNSPEC)
        records = _Records(buffer)
        self.keep = []
        for index, (guid, name, metric, ip, kind, up, state) in self.links.items():
            row = records.adapter(guid, up=up)
            row.index = row.ipv6_index = index
            row.luid, row.if_type, row.name = 1000+index, kind, name
            row.description = self.descriptions.get(index, '')
            row.ipv4_metric = row.ipv6_metric = metric
            records.address(row, 'unicast', ip, state=state)
            self.keep.append(row)  # Own the wide string until the snapshot has been read.
        return 0

    def test_mobile_usb_then_wired_then_wifi_without_restarting(self):
        self.route(self.add(17, 'WLAN', 'pci', 70, kind=71))
        self.route(self.add(21, '以太网 3', 'usb', 25))
        self.descriptions[21] = 'Remote NDIS Compatible Device'
        self.assertEqual(self.source.current(), (21, '以太网 3'))
        self.assertEqual(self.source.kind, 'USB 共享')
        self.route(self.add(7, 'LAN', 'pci', 5))
        self.assertEqual(self.source.current(), (7, 'LAN'))
        self.assertEqual(self.source.kind, '有线')
        self.links.pop(21)
        self.links.pop(7)
        self.assertEqual(self.source.current(), (17, 'WLAN'))
        self.assertEqual(self.source.kind, 'Wi-Fi')
        self.assertEqual(self.source._free.call_count, 3)

    def test_usb_wired_and_wireless_devices_are_not_phone_tethers(self):
        self.route(self.add(30, 'USB cable', 'usb', 20))
        self.descriptions[30] = 'Realtek USB GbE Family Controller'
        self.assertEqual(self.source.current(), (30, 'USB cable'))
        self.assertEqual(self.source.kind, '有线')
        self.descriptions[30] = 'Apple Mobile Device Ethernet'
        self.assertEqual(self.source.current(), (30, 'USB cable'))
        self.assertEqual(self.source.kind, 'USB 共享')
        self.route(self.add(31, 'WLAN 2', 'usb', 10, kind=71))
        self.assertEqual(self.source.current(), (31, 'WLAN 2'))
        self.assertEqual(self.source.kind, 'Wi-Fi')

    def test_metric_is_sum_and_lowest_route_per_link_wins(self):
        self.route(self.add(30, 'WLAN 2', 'usb', 20, kind=71), 9)
        self.route(30, 150)
        self.route(self.add(7, 'LAN', 'pci', 10), 25)
        self.assertEqual(self.source.current(), (30, 'WLAN 2'))
        self.source._best.assert_not_called()

    def test_tie_uses_windows_but_cannot_select_tunnel(self):
        self.route(self.add(7, 'LAN', 'pci', 25))
        self.route(self.add(21, 'USB', 'usb', 25))
        self.route(self.add(40, 'DemoTunnel', 'root', 1))
        def best(_, ptr):
            C.cast(ptr, C.POINTER(U32))[0] = self.best
            return 0
        self.source._best.side_effect = best
        self.best = 21
        self.assertEqual(self.source.current(), (21, 'USB'))
        self.best = 40
        self.assertEqual(self.source.current(), (7, 'LAN'))

    def test_excludes_virtual_adapters_and_lan_without_default(self):
        self.route(self.add(1, 'VPN', 'root', 1, kind=53))
        self.route(self.add(2, 'VMnet1', 'root', 2))
        self.route(self.add(3, 'Wi-Fi Direct', 'swd', 3, kind=71))
        self.route(self.add(4, 'LAN', 'pci', 4), prefix=24)
        self.assertIsNone(self.source.current())
        self.route(self.add(5, 'WLAN', 'pci', 70, kind=71))
        self.assertEqual(self.source.current(), (5, 'WLAN'))

    def test_stale_routes_incomplete_leases_and_reused_indices(self):
        self.route(self.add(1, 'down', 'pci', 1, up=False))
        self.route(self.add(2, 'link local', 'usb', 1, ip='169.254.1.5'))
        self.route(self.add(3, 'tentative', 'pci', 1, state=1))
        self.route(self.add(4, 'reused', 'pci', 1), luid=9000)
        self.route(self.add(5, 'expired', 'pci', 1), valid=0)
        self.route(self.add(6, 'loop', 'pci', 1), loopback=1)
        self.assertIsNone(self.source.current())

    def test_ipv6_fallback_and_address_family_match(self):
        self.route(self.add(5, 'IPv6', 'usb', 1, ip='2001:db8::3'), family=V6)
        self.route(self.add(6, 'wrong family', 'pci', 1, ip='2001:db8::2'), family=V4)
        self.assertEqual(self.source.current(), (5, 'IPv6'))
        self.route(self.add(8, 'IPv4', 'pci', 50))
        self.assertEqual(self.source.current(), (8, 'IPv4'))

    def test_no_cached_result_on_adapter_change(self):
        self.route(self.add(7, 'LAN', 'pci', 25))
        self.assertEqual(self.source.current(), (7, 'LAN'))
        self.source._addresses = Mock(return_value=111)
        self.assertIsNone(self.source.current())
        self.assertEqual(self.source.kind, '')
        self.assertEqual(self.source._free.call_count, 2)
        self.source._table = Mock(side_effect=OSError('unavailable'))
        self.assertIsNone(self.source.current())
