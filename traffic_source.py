"""Local route selection for the speed chart. Never opens a WLAN handle or socket."""
import ctypes as C
import socket

from adapter_recovery import identity
from wifi_addresses import _Snapshot
from winwifi import AdapterAddresses, UnicastNode, PTR, U8, U16, U32, U64, bind, check


class _Route(C.Structure):
    # MIB_IPFORWARD_ROW2. SOCKADDR_INET is 28 bytes, aligned on 4 bytes.
    _fields_ = [
        ('luid', U64), ('index', U32), ('family', U16), ('address', U8 * 26),
        ('prefix', U8), ('next_hop', U32 * 7), ('site_prefix', U8),
        ('valid', U32), ('preferred', U32), ('metric', U32), ('protocol', U32),
        ('loopback', U8), ('autoconfigure', U8), ('publish', U8), ('immortal', U8),
        ('age', U32), ('origin', U32),
    ]


class _Table(C.Structure):
    _fields_ = [('count', U32), ('first', _Route)]


def _kind(adapter, device):
    if adapter.if_type == 71:
        return 'Wi-Fi'
    # Mirror Native.phone_usb's description + USB bus test. A USB Ethernet
    # dongle is still a wired connection, regardless of its friendly name.
    drivers = ('remote ndis', 'rndis', 'usb rndis', 'android usb', 'android ethernet',
               'apple mobile device ethernet', 'usb ncm', 'xiaomi usb', 'xiaomi remote ndis')
    name = (adapter.description or '').casefold()
    if device.startswith('usb\\') and name.startswith(drivers) and 'filter' not in name:
        return 'USB 共享'
    return '有线'


def _families(snapshot, adapter):
    """Avoid disconnected leases, APIPA, link-local IPv6 and tentative addresses."""
    families = set()
    for node in snapshot.nodes(adapter.unicast, UnicastNode):
        if node.dad_state != 4 or not node.valid_lifetime:
            continue
        item = snapshot.address(node.address, adapter.ipv6_index)
        if not item:
            continue
        ip = item[0]
        if ip.is_link_local or ip.is_loopback or node.prefix_length > ip.max_prefixlen:
            continue
        families.add(socket.AF_INET if ip.version == 4 else socket.AF_INET6)
    return families


class TrafficSource:
    """Find a physical default egress even when a virtual TUN has a lower metric."""

    def __init__(self):
        self.kind = ''
        ip = C.WinDLL('iphlpapi.dll')
        self._table = bind(ip, 'GetIpForwardTable2', [U16, C.POINTER(PTR)])
        self._free = bind(ip, 'FreeMibTable', [PTR], None)
        self._addresses = bind(ip, 'GetAdaptersAddresses', [U32, U32, PTR, PTR, C.POINTER(U32)])
        self._best = bind(ip, 'GetBestInterface', [U32, C.POINTER(U32)])

    def _defaults(self):
        if (C.sizeof(_Route), _Route.metric.offset, _Table.first.offset) != (104, 84, 8):
            raise ValueError('Windows 路由表结构不兼容')
        data = PTR()
        check(self._table(socket.AF_UNSPEC, C.byref(data)))
        routes = {}
        if not data:
            return routes
        try:
            count = U32.from_address(data.value).value
            rows = (_Route * count).from_address(data.value + _Table.first.offset)
            for row in rows:
                if row.prefix or row.loopback or not (row.valid or row.immortal):
                    continue
                key = row.luid, row.index, row.family
                routes[key] = min(row.metric, routes.get(key, row.metric))
        finally:
            self._free(data)
        return routes

    def _snapshot(self):
        # Skip anycast, multicast and DNS records. No Wi-Fi service required.
        size = U32(32768)
        for _ in range(3):
            if not 0 < size.value <= 16 * 1024 * 1024:
                break
            buffer = C.create_string_buffer(size.value)
            status = self._addresses(socket.AF_UNSPEC, 0x02 | 0x04 | 0x08, None, buffer, C.byref(size))
            if status != 111:  # ERROR_BUFFER_OVERFLOW on a large or changing adapter list
                check(status)
                return _Snapshot(buffer)
        raise OSError('网卡列表正在变化')

    def _choices(self, routes):
        snapshot = self._snapshot()
        for a in snapshot.nodes(snapshot.base, AdapterAddresses):
            if a.oper_status != 1 or a.if_type not in (6, 71) or not a.name:
                continue
            # A disappearing adapter's index could have been reused between
            # snapshots. Match the LUID too, never an alias alone.
            options = ((socket.AF_INET, a.index, a.ipv4_metric),
                       (socket.AF_INET6, a.ipv6_index, a.ipv6_metric))
            for family, index, metric in options:
                route = routes.get((a.luid, index, family))
                if route is None or not index or family not in _families(snapshot, a):
                    continue
                guid = (a.adapter_name or b'').decode('ascii', 'replace').strip('{}').lower()
                device = identity(guid) if guid else ''
                if not device.startswith(('usb\\', 'pci\\', 'sd\\', 'pcmcia\\')):
                    break
                # WiFiGuard manages IPv4. Prefer that family, falling back to
                # an active IPv6 default when there is no physical IPv4 exit.
                yield family != socket.AF_INET, metric + route, index, a.name, _kind(a, device)
                break

    def current(self) -> tuple[int, str] | None:
        """Return (interface index, Windows alias), or None while offline/changing."""
        self.kind = ''
        try:
            routes = self._defaults()
            choices = sorted(self._choices(routes)) if routes else []
            if not choices:
                return None
            top = choices[0]
            if len(choices) > 1 and not top[0] and top[:2] == choices[1][:2]:
                # Break an IPv4 tie with Windows' local route lookup. No packet is sent.
                selected = U32()
                if not self._best(0x01010101, C.byref(selected)):
                    for choice in choices:
                        if choice[:2] == top[:2] and choice[2] == selected.value:
                            top = choice
                            break
            self.kind = top[4]
            return top[2:4]
        except (OSError, ValueError):
            return None
