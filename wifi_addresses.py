"""Read local, per-interface IP details from a single IP Helper snapshot."""
from __future__ import annotations

import ctypes as C
import ipaddress
import socket
from uuid import UUID

from winwifi import (AdapterAddresses, AddressNode, UnicastNode, U32, PTR, check,
                     GAA_FLAG_INCLUDE_ALL_INTERFACES, GAA_FLAG_INCLUDE_GATEWAYS)

_SKIP_ANYCAST_MULTICAST = 0x02 | 0x04
_FLAGS = GAA_FLAG_INCLUDE_ALL_INTERFACES | GAA_FLAG_INCLUDE_GATEWAYS | _SKIP_ANYCAST_MULTICAST
_PREFERRED = 4  # IpDadStatePreferred


class _Snapshot:
    """Windows puts the linked records and their pointed-to data in one buffer."""
    def __init__(self, buffer):
        self.data = buffer
        self.base = C.addressof(buffer)
        self.length = C.sizeof(buffer)

    def offset(self, pointer, length):
        offset = (pointer or 0) - self.base
        if offset < 0 or length < 0 or offset + length > self.length:
            raise ValueError('网卡地址数据超出缓冲区')
        return offset

    def nodes(self, pointer, kind):
        seen = set()
        while pointer:
            if pointer in seen:
                raise ValueError('网卡地址列表异常')
            seen.add(pointer)
            # All three records start with a DWORD Length (low DWORD of Alignment).
            offset = self.offset(pointer, C.sizeof(kind))
            length = U32.from_buffer(self.data, offset).value
            if length < C.sizeof(kind) or offset + length > self.length:
                raise ValueError('网卡地址结构长度异常')
            node = kind.from_buffer(self.data, offset)
            yield node
            pointer = node.next

    def matches(self, row, target):
        # Read AdapterName as a bounded byte string. A friendly name or interface
        # index can be reused after hotplug and must not be used as a fallback.
        field = C.addressof(row) - self.base + AdapterAddresses.adapter_name.offset
        raw = PTR.from_buffer(self.data, field).value
        if not raw:
            return False
        start = self.offset(raw, 1)
        name, end, _ = self.data[start:start + 39].partition(b'\0')
        if not end:
            return False
        try:
            return UUID(name.decode('ascii')) == target
        except ValueError:
            return False

    def address(self, sa, ipv6_index):
        if not sa.address or sa.length < 2:
            return None
        offset = self.offset(sa.address, sa.length)
        family = int.from_bytes(self.data[offset:offset + 2], 'little')
        scope = 0
        if family == socket.AF_INET and sa.length >= 16:
            addr = ipaddress.IPv4Address(self.data[offset + 4:offset + 8])
            if int(addr) == 0xffffffff:
                return None
        elif family == socket.AF_INET6 and sa.length >= 28:
            addr = ipaddress.IPv6Address(self.data[offset + 8:offset + 24])
            # SCOPE_ID uses 28 bits for the zone and 4 for the scope level.
            scope = int.from_bytes(self.data[offset + 24:offset + 28], 'little') & 0x0fffffff
            if addr.is_link_local and not scope:
                scope = ipv6_index
        else:
            return None
        if addr.is_unspecified or addr.is_multicast:
            return None
        return addr, str(addr) + (f'%{scope}' if scope else '')

    def collect(self, row, out):
        out['mtu'] = row.mtu or None
        for record in self.nodes(row.unicast, UnicastNode):
            if record.dad_state != _PREFERRED or not record.valid_lifetime:
                continue
            item = self.address(record.address, row.ipv6_index)
            if not item:
                continue
            addr, text = item
            if addr.is_loopback or record.prefix_length > addr.max_prefixlen:
                continue
            value = f'{text}/{record.prefix_length}'
            addresses = out['ipv4' if addr.version == 4 else 'ipv6']
            if value not in addresses:
                addresses.append(value)
        for key in ('gateway', 'dns'):
            for record in self.nodes(getattr(row, key), AddressNode):
                item = self.address(record.address, row.ipv6_index)
                if item and item[1] not in out[key]:
                    out[key].append(item[1])


def read_addresses(native, guid):
    """Get local IPv4/IPv6, gateways and DNS for one exact adapter GUID."""
    target = UUID(str(guid))
    out = dict(ipv4=[], ipv6=[], gateway=[], dns=[], mtu=None)
    size = U32(16384)
    for _ in range(4):
        if not 0 < size.value <= 16 * 1024 * 1024:
            raise ValueError('网卡地址列表大小异常')
        buffer = C.create_string_buffer(size.value)
        result = native.addresses_api(socket.AF_UNSPEC, _FLAGS, None, buffer, C.byref(size))
        if result == 111:  # ERROR_BUFFER_OVERFLOW, size now contains the new length.
            continue
        if result == 232:  # ERROR_NO_DATA
            return out
        check(result)
        snapshot = _Snapshot(buffer)
        for row in snapshot.nodes(snapshot.base, AdapterAddresses):
            if snapshot.matches(row, target):
                if row.oper_status == 1:  # IfOperStatusUp
                    snapshot.collect(row, out)
                break
        return out
    raise OSError('网卡地址正在变化，请刷新重试')
