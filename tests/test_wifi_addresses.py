"""Synthetic Windows IP Helper records. No Wi-Fi or system settings required."""
import ctypes as C
from ipaddress import ip_address
import socket
from types import SimpleNamespace
from unittest import TestCase

from wifi_addresses import read_addresses
from winwifi import (AdapterAddresses, UnicastNode, AddressNode, U32, PTR,
                     GAA_FLAG_INCLUDE_GATEWAYS)

GUID_A = '00000000-0000-0000-0000-aabbccddeeff'
GUID_B = '00000000-0000-0000-0000-aabbccddeefe'
EMPTY = dict(ipv4=[], ipv6=[], gateway=[], dns=[], mtu=None)


class _Records:
    def __init__(self, buffer):
        self.buffer = buffer
        self.position = 0
        self.last = None

    def reserve(self, size):
        pos = self.position
        self.position += (size + 7) & ~7
        assert self.position <= len(self.buffer)
        return C.addressof(self.buffer) + pos

    def raw(self, data):
        p = self.reserve(len(data))
        C.memmove(p, data, len(data))
        return p

    def adapter(self, guid=GUID_A, up=True):
        row = AdapterAddresses.from_address(self.reserve(C.sizeof(AdapterAddresses)))
        row.length = C.sizeof(row)
        field = PTR.from_address(C.addressof(row) + AdapterAddresses.adapter_name.offset)
        field.value = self.raw(('{'+guid.upper()+'}').encode('ascii') + b'\0')
        row.oper_status = 1 if up else 2
        row.ipv6_index = 23
        row.mtu = 1500
        if self.last is not None:
            self.last.next = C.addressof(row)
        self.last = row
        return row

    def address(self, row, key, ip, prefix=24, *, scope=0, state=4):
        kind = UnicastNode if key == 'unicast' else AddressNode
        node = kind.from_address(self.reserve(C.sizeof(kind)))
        node.alignment = C.sizeof(kind)
        node.next = getattr(row, key)
        setattr(row, key, C.addressof(node))
        if key == 'unicast':
            node.dad_state = state
            node.valid_lifetime = 3600
            node.prefix_length = prefix
        addr = ip_address(ip)
        if addr.version == 4:
            value = int(socket.AF_INET).to_bytes(2,'little') + bytes(2) + addr.packed + bytes(8)
        else:
            value = (int(socket.AF_INET6).to_bytes(2,'little') + bytes(6) +
                     addr.packed + scope.to_bytes(4,'little'))
        node.address.address = self.raw(value)
        node.address.length = len(value)
        return node


class AddressTests(TestCase):
    def read(self, populate, guid=GUID_A):
        def api(family, flags, _, buffer, size):
            self.assertEqual(family, socket.AF_UNSPEC)
            self.assertTrue(flags & GAA_FLAG_INCLUDE_GATEWAYS)
            populate(_Records(buffer))
            return 0
        return read_addresses(SimpleNamespace(addresses_api=api), guid)

    def test_addresses_scopes_and_guid_isolation(self):
        def populate(r):
            other = r.adapter(GUID_B)
            r.address(other,'unicast','192.0.2.11')
            r.address(other,'dns','192.0.2.13')
            row = r.adapter()
            r.address(row,'unicast','192.0.2.12',29)
            r.address(row,'unicast','192.0.2.12',29)
            r.address(row,'unicast','fe80::2',64)
            r.address(row,'unicast','2001:db8::a',56)
            r.address(row,'gateway','192.0.2.1')
            r.address(row,'gateway','fe80::1',scope=0x2000000c)
            r.address(row,'dns','2001:db8::11')
            r.address(row,'dns','127.0.0.1')
            r.address(row,'dns','127.0.0.1')
        self.assertEqual(self.read(populate,'{'+GUID_A.upper()+'}'),
                         dict(ipv4=['192.0.2.12/29'], ipv6=['2001:db8::a/56','fe80::2%23/64'],
                              gateway=['fe80::1%12','192.0.2.1'],dns=['127.0.0.1','2001:db8::11'],mtu=1500))

    def test_missing_and_offline_return_no_local_data(self):
        self.assertEqual(self.read(lambda r:r.adapter(GUID_B)),EMPTY)
        def offline(r):
            row=r.adapter(up=False)
            r.address(row,'unicast','192.0.2.10')
            r.address(row,'dns','192.0.2.1')
        self.assertEqual(self.read(offline),EMPTY)

    def test_invalid_dad_or_prefix_and_unassigned(self):
        def populate(r):
            row=r.adapter()
            for state in (0,1,2,3):
                r.address(row,'unicast','192.0.2.10',state=state)
            r.address(row,'unicast','192.0.2.31',33)
            r.address(row,'unicast','2001:db8::1',255)
            r.address(row,'unicast','2001:db8::2',64).valid_lifetime=0
            r.address(row,'unicast','::')
            r.address(row,'unicast','0.0.0.0')
            r.address(row,'unicast','192.0.2.15').address.length=6
            r.address(row,'gateway','ff02::1')
        self.assertEqual(self.read(populate),dict(EMPTY,mtu=1500))

    def test_damaged_pointer_or_length_and_cycle(self):
        def cycle(r):
            node=r.address(r.adapter(),'dns','192.0.2.53')
            node.next=C.addressof(node)
        def bad_name(r):
            row=r.adapter()
            PTR.from_address(C.addressof(row)+AdapterAddresses.adapter_name.offset).value=1
        def bad_address(r):
            r.address(r.adapter(),'unicast','fe80::a').address.address=1
        for case in (cycle,bad_name,bad_address,lambda r:setattr(r.adapter(),'length',128)):
            with self.subTest(case=case),self.assertRaises(ValueError):
                self.read(case)

    def test_growth_and_no_data(self):
        sizes=[]
        def api(family, flags, reserved, buffer, size):
            sizes.append(len(buffer))
            C.cast(size,C.POINTER(U32))[0]=32000
            return 111 if len(sizes)==1 else 232
        self.assertEqual(read_addresses(SimpleNamespace(addresses_api=api),GUID_A),EMPTY)
        self.assertEqual(sizes,[16384,32000])
        with self.assertRaises(OSError):
            read_addresses(SimpleNamespace(addresses_api=lambda *args:111), GUID_A)
