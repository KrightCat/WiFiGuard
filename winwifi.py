"""Windows 原生接口。仅本模块依赖 ctypes；没有 PowerShell/C# 后端。"""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
import socket
import time
import uuid
from xml.sax.saxutils import escape

U32, U64, U16, U8, PTR = C.c_uint32, C.c_uint64, C.c_uint16, C.c_ubyte, C.c_void_p


class GUID(C.Structure):
    _fields_ = [("data", U8 * 16)]

    @classmethod
    def parse(cls, value: str):
        return cls.from_buffer_copy(uuid.UUID(value.strip("{}")).bytes_le)

    def __str__(self):
        return str(uuid.UUID(bytes_le=bytes(self.data)))


class SSID(C.Structure):
    _fields_ = [("length", U32), ("data", U8 * 32)]

    def text(self):
        return bytes(self.data[:min(self.length, 32)]).decode("utf-8", "replace")


class InterfaceInfo(C.Structure):
    _fields_ = [("id", GUID), ("description", W.WCHAR * 256), ("state", U32)]


class AvailableNetwork(C.Structure):
    _fields_ = [
        ("profile", W.WCHAR * 256), ("ssid", SSID), ("bss_type", U32),
        ("bssid_count", U32), ("connectable", U32), ("reason", U32),
        ("phy_count", U32), ("phys", U32 * 8), ("more_phys", U32),
        ("signal", U32), ("secure", U32), ("auth", U32), ("cipher", U32),
        ("flags", U32), ("reserved", U32),
    ]


class BssEntry(C.Structure):
    # Fixed WLAN_BSS_ENTRY fields. No variable-length frame data is read.
    _fields_ = [
        ("ssid", SSID), ("phy_id", U32), ("address", U8 * 6),
        ("bss_type", U32), ("phy_type", U32), ("rssi", C.c_int32), ("quality", U32),
        ("in_domain", U8), ("beacon_period", U16), ("timestamp", U64),
        ("host_time", U64), ("capability", U16), ("frequency", U32),
        ("rate_count", U32), ("rates", U16 * 126), ("offset", U32), ("size", U32)
    ]


def bss_entries(data):
    """Borrow fixed BSS records only while the caller owns the WLAN buffer."""
    size, count = (U32 * 2).from_address(data.value)
    stride = C.sizeof(BssEntry)
    if stride != 360 or count > 8192 or size < 8 + count * stride:
        raise ValueError("无线环境数据格式异常")
    for i in range(count):
        bss = BssEntry.from_address(data.value + 8 + i * stride)
        if bss.bss_type != 1 or bss.ssid.length > 32:
            continue
        yield bss


def read_bss_list(data):
    rows = []
    for bss in bss_entries(data):
        rows.append((bss.ssid.text(), bss.rssi if -127 <= bss.rssi < 0 else None,
                     bss.frequency // 1000, bss.host_time))
    return rows


class ConnectParams(C.Structure):
    _fields_ = [("mode", U32), ("profile", W.LPCWSTR), ("ssid", PTR),
                ("bssid", PTR), ("bss_type", U32), ("flags", U32)]


class RadioState(C.Structure):
    _fields_ = [("phy", U32), ("software", U32), ("hardware", U32)]


class SocketAddress(C.Structure):
    _fields_ = [("address", PTR), ("length", C.c_int)]


class AddressNode(C.Structure):
    _fields_ = [("alignment", U64), ("next", PTR), ("address", SocketAddress)]


class UnicastNode(C.Structure):
    _fields_ = AddressNode._fields_ + [
        ("prefix_origin", U32), ("suffix_origin", U32), ("dad_state", U32),
        ("valid_lifetime", U32), ("preferred_lifetime", U32),
        ("lease_lifetime", U32), ("prefix_length", U8),
    ]


class AdapterAddresses(C.Structure):
    # 只定义当前需要的前缀；API 分配完整原生缓冲区，绝不向此结构写入。
    _fields_ = [
        ("length", U32), ("index", U32), ("next", PTR), ("adapter_name", C.c_char_p),
        ("unicast", PTR), ("anycast", PTR), ("multicast", PTR), ("dns", PTR),
        ("dns_suffix", W.LPWSTR), ("description", W.LPWSTR), ("name", W.LPWSTR),
        ("physical", U8 * 8), ("physical_length", U32), ("flags", U32),
        ("mtu", U32), ("if_type", U32), ("oper_status", U32), ("ipv6_index", U32),
        ("zones", U32 * 16), ("prefix", PTR), ("tx_speed", U64), ("rx_speed", U64),
        ("wins", PTR), ("gateway", PTR), ("ipv4_metric", U32), ("ipv6_metric", U32),
        ("luid", U64),
    ]


class IpInterfaceRow(C.Structure):
    _fields_ = [
        ("family", U16), ("luid", U64), ("index", U32), ("max_reassembly", U32),
        ("identifier", U64), ("min_ra", U32), ("max_ra", U32),
        *[(n, U8) for n in ("advertising", "forwarding", "weak_send", "weak_receive",
                            "automatic_metric", "nud", "managed", "other", "advertise_default")],
        ("router_discovery", U32), ("dad_transmits", U32), ("base_reachable", U32),
        ("retransmit", U32), ("path_mtu_timeout", U32), ("link_local_behavior", U32),
        ("link_local_timeout", U32), ("zones", U32 * 16), ("site_prefix", U32),
        ("metric", U32), ("mtu", U32), ("connected", U8), ("wake", U8),
        ("neighbor_discovery", U8), ("supports_router", U8), ("reachable", U32),
        ("tx_offload", U8), ("rx_offload", U8), ("disable_default", U8),
    ]


ERROR_NDIS_DOT11_POWER_STATE_INVALID = 0x80342002
GAA_FLAG_INCLUDE_GATEWAYS = 0x80
GAA_FLAG_INCLUDE_ALL_INTERFACES = 0x100


def check(code):
    if not code:
        return
    # WLAN APIs return an unsigned DWORD. ctypes.WinError expects a signed
    # Windows LONG, including for high-bit NDIS errors.
    signed = C.c_int32(code).value
    if U32(signed).value == ERROR_NDIS_DOT11_POWER_STATE_INVALID:
        raise C.WinError(signed, "Wi-Fi 无线开关已关闭，请在 Windows 设置中开启 Wi-Fi")
    raise C.WinError(signed)


def bind(dll, name, args, result=U32):
    function = getattr(dll, name)
    function.argtypes, function.restype = args, result
    return function


@dataclass
class Adapter:
    guid: str
    name: str
    description: str
    index: int
    state: int = 4
    ssid: str = ""
    ipv4: str = ""
    dns: tuple[str, ...] = ()
    signal: int = 0


@dataclass(frozen=True)
class Candidate:
    ssid: str
    signal: int


def _network_rank(row):
    return (row['connectable'], bool(row['profile']), not row['open'], row['signal'])


class NetworkUnavailable(RuntimeError):
    """The SSID is no longer available on the requested adapter."""


class Native:
    game_processes = ()

    def game_running(self):
        from game_watch import game_running
        return game_running(self.game_processes)

    def __init__(self):
        wlan = C.WinDLL("wlanapi.dll")
        ip = C.WinDLL("iphlpapi.dll")
        pg = C.POINTER(GUID)
        out_ptr = C.POINTER(PTR)
        self.open = bind(wlan, "WlanOpenHandle", [U32, PTR, C.POINTER(U32), out_ptr])
        self.close = bind(wlan, "WlanCloseHandle", [PTR, PTR])
        self.free = bind(wlan, "WlanFreeMemory", [PTR], None)
        self.enum = bind(wlan, "WlanEnumInterfaces", [PTR, PTR, out_ptr])
        self.query = bind(wlan, "WlanQueryInterface", [PTR, pg, U32, PTR, C.POINTER(U32), out_ptr, C.POINTER(U32)])
        self.set_interface = bind(wlan, "WlanSetInterface", [PTR, pg, U32, U32, PTR, PTR])
        self.scan_api = bind(wlan, "WlanScan", [PTR, pg, PTR, PTR, PTR])
        self.bss_api = bind(wlan, "WlanGetNetworkBssList", [PTR, pg, PTR, U32, W.BOOL, PTR, out_ptr])
        self.available = bind(wlan, "WlanGetAvailableNetworkList", [PTR, pg, U32, PTR, out_ptr])
        self.set_profile = bind(wlan, "WlanSetProfile", [PTR, pg, U32, W.LPCWSTR, W.LPCWSTR, W.BOOL, PTR, C.POINTER(U32)])
        self.connect_api = bind(wlan, "WlanConnect", [PTR, pg, C.POINTER(ConnectParams), PTR])
        self.disconnect_api = bind(wlan, "WlanDisconnect", [PTR, pg, PTR])
        self.addresses_api = bind(ip, "GetAdaptersAddresses", [U32, U32, PTR, PTR, C.POINTER(U32)])
        self.get_row = bind(ip, "GetIpInterfaceEntry", [C.POINTER(IpInterfaceRow)])
        self.set_row = bind(ip, "SetIpInterfaceEntry", [C.POINTER(IpInterfaceRow)])
        self.best_api = bind(ip, "GetBestInterface", [U32, C.POINTER(U32)])
        self.handle, version = PTR(), U32()
        check(self.open(2, None, C.byref(version), C.byref(self.handle)))

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close(self.handle, None)

    @staticmethod
    def _ipv4(address):
        if not address.address or address.length < 8:
            return ""
        data = C.string_at(address.address, address.length)
        return socket.inet_ntoa(data[4:8]) if int.from_bytes(data[:2], "little") == 2 else ""

    def _address_rows(self, flags=GAA_FLAG_INCLUDE_ALL_INTERFACES):
        """Borrow each IP Helper row only until this generator advances."""
        size = U32(16384)
        for _ in range(4):
            buffer = C.create_string_buffer(size.value)
            code = self.addresses_api(2, flags, None, buffer, C.byref(size))
            if code != 111:
                check(code)
                break
        else:
            raise RuntimeError("网卡列表变化过快，请重试")
        pointer = C.addressof(buffer)
        while pointer:
            a = AdapterAddresses.from_address(pointer)
            ident = (a.adapter_name or b"").decode("ascii", "replace").strip("{}").lower()
            yield ident, a
            pointer = a.next

    def _preferred_ipv4(self, node):
        while node:
            entry = UnicastNode.from_address(node)
            ip = self._ipv4(entry.address)
            if ip and entry.dad_state == 4 and not ip.startswith("169.254.") and ip != "0.0.0.0":
                return ip
            node = entry.next
        return ""

    def phone_usb(self) -> str:
        """Read-only tether detection. A lease and gateway do not prove internet access."""
        from adapter_recovery import identity
        phone_drivers = ("remote ndis", "rndis", "usb rndis", "android usb", "android ethernet",
                         "apple mobile device ethernet", "usb ncm", "xiaomi usb", "xiaomi remote ndis")
        for ident, a in self._address_rows(GAA_FLAG_INCLUDE_GATEWAYS):
            if a.if_type != 6 or a.oper_status != 1 or not a.name or not a.gateway:
                continue
            desc = (a.description or "").casefold()
            if not desc.startswith(phone_drivers) or "filter" in desc:
                continue
            local = self._preferred_ipv4(a.unicast)
            if not local or local.startswith(("0.", "127.")) or not identity(ident).startswith("usb\\"):
                continue
            node = a.gateway
            while node:
                entry = AddressNode.from_address(node)
                ip = self._ipv4(entry.address)
                if ip and not ip.startswith(("0.", "127.", "169.254.")):
                    return a.name
                node = entry.next
        return ""

    def _addresses(self):
        result = {}
        for ident, a in self._address_rows():
            ipv4, dns = self._preferred_ipv4(a.unicast), []
            node = a.dns
            while node:
                entry = AddressNode.from_address(node)
                ip = self._ipv4(entry.address)
                if ip:
                    dns.append(ip)
                node = entry.next
            result[ident] = Adapter(ident, a.name or "", a.description or "", a.index, ipv4=ipv4, dns=tuple(dns))
        return result

    def adapters(self):
        # IP Helper and WLAN snapshots can straddle a USB plug/unplug. Rebuild
        # both once. Never invent a disconnect if a connected SSID is unreadable.
        try:
            return self._read_adapters()
        except OSError:
            return self._read_adapters()

    def _read_adapters(self):
        addresses, pointer = self._addresses(), PTR()
        check(self.enum(self.handle, None, C.byref(pointer)))
        if not pointer:
            raise OSError("Windows 未返回无线网卡列表")
        result = []
        try:
            count = U32.from_address(pointer.value).value
            for i in range(count):
                row = InterfaceInfo.from_address(pointer.value + 8 + i * C.sizeof(InterfaceInfo))
                ident = str(row.id)
                if ident not in addresses:
                    raise OSError(f"无法读取网卡地址信息：{row.description}")
                adapter = addresses[ident]
                adapter.state = row.state
                if row.state == 1:
                    data, size, kind = PTR(), U32(), U32()
                    check(self.query(self.handle, C.byref(row.id), 7, None, C.byref(size), C.byref(data), C.byref(kind)))
                    try:
                        if not data or size.value < 580:
                            raise OSError(f"{adapter.name} 无线连接信息不完整")
                        adapter.ssid = SSID.from_address(data.value + 520).text()
                        adapter.signal = U32.from_address(data.value + 576).value
                    finally:
                        if data:
                            self.free(data)
                result.append(adapter)
        finally:
            self.free(pointer)
        return result

    def _radio_states(self, guid):
        data, size, kind = PTR(), U32(), U32()
        check(self.query(self.handle, C.byref(guid), 4, None, C.byref(size), C.byref(data), C.byref(kind)))
        try:
            if not data or size.value < 4:
                raise OSError("无线开关状态信息不完整")
            count = U32.from_address(data.value).value
            if not 1 <= count <= 64 or 4 + count * C.sizeof(RadioState) > size.value:
                raise OSError("无线开关状态信息不完整")
            # Keep an owned copy, never change the buffer returned by Windows.
            return (RadioState * count).from_buffer_copy(C.string_at(data.value + 4, count * C.sizeof(RadioState)))
        finally:
            if data:
                self.free(data)

    def radio_enabled(self, ident):
        """Read only. Unknown state is not evidence of either an on or off radio."""
        states = self._radio_states(GUID.parse(ident))
        if any(r.software == r.hardware == 1 for r in states):
            return True
        if all(r.software == 2 or r.hardware == 2 for r in states):
            return False
        raise OSError("暂时无法确认 Wi-Fi 开关状态")

    def radio_on(self, ident):
        guid = GUID.parse(ident)
        states = self._radio_states(guid)
        if any(r.hardware == 2 for r in states):
            raise RuntimeError("网卡的硬件开关已关闭")
        for radio in states:
            if radio.software != 1:
                radio.software = 1
                check(self.set_interface(self.handle, C.byref(guid), 4, C.sizeof(radio), C.byref(radio), None))

    def scan(self, ident):
        guid = GUID.parse(ident)
        check(self.scan_api(self.handle, C.byref(guid), None, None, None))

    def radio_snapshot(self, ident):
        guid, data = GUID.parse(ident), PTR()
        check(self.bss_api(self.handle, C.byref(guid), None, 3, False, None, C.byref(data)))
        if not data:
            return []
        try:
            return read_bss_list(data)
        finally:
            self.free(data)

    def visible_networks(self, ident):
        guid, data = GUID.parse(ident), PTR()
        check(self.available(self.handle, C.byref(guid), 0, None, C.byref(data)))
        if not data:
            raise OSError("Windows 未返回附近网络列表")
        result = {}
        try:
            for i in range(U32.from_address(data.value).value):
                row = AvailableNetwork.from_address(data.value + 8 + i * C.sizeof(AvailableNetwork))
                ssid = row.ssid.text()
                if not ssid or not row.bssid_count:
                    continue
                open_network = not row.secure and row.auth == 1 and row.cipher == 0 and row.bss_type == 1
                item = {"ssid": ssid, "signal": row.signal, "open": open_network,
                        "connectable": bool(row.connectable), "profile": row.profile,
                        "auth": row.auth, "cipher": row.cipher, "security": "开放" if open_network else "需密码/认证"}
                # Keep a usable secured profile ahead of an open namesake.
                previous = result.get(ssid)
                if previous is None or _network_rank(item) > _network_rank(previous):
                    result[ssid] = item
        finally:
            self.free(data)
        return sorted(result.values(), key=lambda item: item["signal"], reverse=True)

    def candidates(self, ident):
        return [Candidate(row["ssid"], row["signal"]) for row in self.visible_networks(ident)
                if (row["open"] or row["profile"]) and row["connectable"]]

    def connect_saved(self, ident, ssid, *, secure=False):
        return self.connect_open(ident, ssid, saved_only=True, secure=secure)

    def connect_open(self, ident, ssid, password=None, *, saved_only=False, secure=False):
        row = next((r for r in self.visible_networks(ident) if r["ssid"] == ssid), None)
        if not row or (password is None and not row['connectable']):
            raise NetworkUnavailable("该网卡当前未发现可连接的此网络")
        if saved_only and (not row["profile"] or (secure and row["open"])):
            raise NetworkUnavailable("目标网卡没有可用的 Windows 已保存配置")
        if row["profile"] and password is None:
            guid = GUID.parse(ident)
            params = ConnectParams(mode=0, profile=row["profile"], bss_type=1)
            check(self.connect_api(self.handle, C.byref(guid), C.byref(params), None))
            return
        if row and not row["open"]:
            guid = GUID.parse(ident)
            if row["auth"] not in (4, 7) or row["cipher"] not in (2, 4):
                raise RuntimeError("此认证方式请先在 Windows Wi-Fi 设置中连接一次，再刷新列表")
            if password is None:
                raise RuntimeError("此加密网络需先点击连接并保存凭据，再参与比较")
            if not 8 <= len(password) <= 63:
                raise ValueError("Wi-Fi 密码需要 8–63 个字符")
            name = row["profile"] or ssid
            auth = "WPA2PSK" if row["auth"] == 7 else "WPAPSK"
            cipher = "AES" if row["cipher"] == 4 else "TKIP"
            xml = ('<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">'
                   f'<name>{escape(name)}</name><SSIDConfig><SSID><name>{escape(ssid)}</name></SSID></SSIDConfig>'
                   '<connectionType>ESS</connectionType><connectionMode>manual</connectionMode><MSM><security>'
                   f'<authEncryption><authentication>{auth}</authentication><encryption>{cipher}</encryption><useOneX>false</useOneX></authEncryption>'
                   f'<sharedKey><keyType>passPhrase</keyType><protected>false</protected><keyMaterial>{escape(password)}</keyMaterial></sharedKey>'
                   '</security></MSM></WLANProfile>')
            reason = U32()
            check(self.set_profile(self.handle, C.byref(guid), 2, xml, None, True, None, C.byref(reason)))
            params = ConnectParams(mode=0, profile=name, bss_type=1)
            check(self.connect_api(self.handle, C.byref(guid), C.byref(params), None))
            return
        guid = GUID.parse(ident)
        name = ssid
        xml = ('<?xml version="1.0"?><WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">'
               f'<name>{escape(name)}</name><SSIDConfig><SSID><name>{escape(ssid)}</name></SSID></SSIDConfig>'
               '<connectionType>ESS</connectionType><connectionMode>manual</connectionMode><MSM><security>'
               '<authEncryption><authentication>open</authentication><encryption>none</encryption><useOneX>false</useOneX>'
               '</authEncryption></security></MSM></WLANProfile>')
        # WlanConnect temporary_profile uses XML in memory and does not save it.
        params = ConnectParams(mode=1, profile=xml, bss_type=1)
        check(self.connect_api(self.handle, C.byref(guid), C.byref(params), None))

    def disconnect(self, ident):
        guid = GUID.parse(ident)
        check(self.disconnect_api(self.handle, C.byref(guid), None))

    def interface_details(self, index):
        return next((a for a in self._addresses().values() if a.index == index), None)

    def ipv4_forwarding(self, index):
        row = IpInterfaceRow(family=2, index=index)
        check(self.get_row(C.byref(row)))
        if row.index != index:
            raise RuntimeError("系统接口数据校验失败")
        return bool(row.forwarding)

    def metric(self, index, family):
        row = IpInterfaceRow(family=family, index=index)
        check(self.get_row(C.byref(row)))
        if row.index != index or not 0 <= row.metric <= 4294967295:
            raise RuntimeError("系统接口数据校验失败")
        return {"family": family, "automatic": bool(row.automatic_metric), "metric": row.metric}

    def set_metric(self, index, family, value, automatic=False):
        # 先读取完整记录，只改两项；IPv4 的 SitePrefixLength 按微软文档置零。
        row = IpInterfaceRow(family=family, index=index)
        check(self.get_row(C.byref(row)))
        row.automatic_metric, row.metric = automatic, value
        if family == 2:
            row.site_prefix = 0
        check(self.set_row(C.byref(row)))

    def best_interface(self):
        index = U32()
        destination = int.from_bytes(socket.inet_aton("1.1.1.1"), "little")
        code = self.best_api(destination, C.byref(index))
        if code in (1231, 1168):  # 无路由/未找到，不代表工具故障。
            return None
        check(code)
        return index.value


class InstanceLock:
    """同旧版共用引擎锁，避免两个版本同时改动网络。必须在同一线程释放。"""
    def __enter__(self):
        kernel = C.WinDLL("kernel32.dll", use_last_error=True)
        self.create = bind(kernel, "CreateMutexW", [PTR, W.BOOL, W.LPCWSTR], PTR)
        self.wait = bind(kernel, "WaitForSingleObject", [PTR, U32])
        self.release = bind(kernel, "ReleaseMutex", [PTR], W.BOOL)
        self.close = bind(kernel, "CloseHandle", [PTR], W.BOOL)
        self.handle = self.create(None, False, "Local\\WiFiGuard-Monitor")
        if not self.handle:
            raise C.WinError(C.get_last_error())
        if self.wait(self.handle, 0) not in (0, 0x80):
            self.close(self.handle)
            raise RuntimeError("已有 WiFiGuard 在运行，请先停止旧版或其他实例")
        return self

    def __exit__(self, *args):
        self.release(self.handle)
        self.close(self.handle)


def is_admin():
    api = bind(C.WinDLL("shell32.dll"), "IsUserAnAdmin", [], W.BOOL)
    return bool(api())


class IfRow(C.Structure):
    _fields_ = [("name", W.WCHAR * 256), ("index", U32), ("kind", U32),
                ("mtu", U32), ("speed", U32), ("physical_length", U32), ("physical", U8 * 8),
                *[(name, U32) for name in ("admin", "oper", "changed", "rx_bytes", "rx_unicast",
                                           "rx_nonunicast", "rx_discard", "rx_errors", "rx_unknown",
                                           "tx_bytes", "tx_unicast", "tx_nonunicast", "tx_discard",
                                           "tx_errors", "tx_queue", "description_length")],
                ("description", U8 * 256)]


class TrafficCounters:
    """只读实际字节计数；零流量不参与断网判断。"""
    def __init__(self):
        self.get = bind(C.WinDLL("iphlpapi.dll"), "GetIfEntry", [C.POINTER(IfRow)])
        self.previous = {}

    def sample(self, index):
        row = IfRow(index=index)
        check(self.get(C.byref(row)))
        now = time.monotonic()
        old = self.previous.get(index)
        self.previous[index] = (now, row.rx_bytes, row.tx_bytes)
        if not old:
            return None
        elapsed = max(0.001, now-old[0])
        received, sent = (row.rx_bytes-old[1]) % (2**32), (row.tx_bytes-old[2]) % (2**32)
        maximum = max(100_000_000, row.speed * elapsed / 8 * 2)
        return (received/elapsed if received <= maximum else 0,
                sent/elapsed if sent <= maximum else 0)


def validate_layouts():
    expected = {GUID: 16, SSID: 36, InterfaceInfo: 532, AvailableNetwork: 628, IpInterfaceRow: 168, IfRow: 860}
    for kind, size in expected.items():
        if C.sizeof(kind) != size:
            raise RuntimeError(f"Windows 结构布局不兼容：{kind.__name__}")
    if IpInterfaceRow.metric.offset != 148 or AdapterAddresses.name.offset != 72:
        raise RuntimeError("Windows 结构偏移校验失败，请使用 64 位 Python")
