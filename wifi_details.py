"""On-demand, local snapshot for one (WLAN interface GUID, SSID) pair."""
from collections import Counter
import ctypes as C
from datetime import datetime
from math import ceil, floor, log10

from radio import band_channel
from wifi_addresses import read_addresses
from winwifi import (GUID, SSID, U8, U32, PTR, Native, check, bss_entries,
                     ERROR_NDIS_DOT11_POWER_STATE_INVALID)


class Connection(C.Structure):
    # WLAN_CONNECTION_ATTRIBUTES (Windows wlanapi.h). The profile name is unused.
    _fields_ = [('state',U32),('mode',U32),('_profile',C.c_uint16*256),
                ('ssid',SSID),('kind',U32),('bssid',U8*6),('phy',U32),('phy_index',U32),
                ('signal',U32),('rx',U32),('tx',U32),('secure',U32),('dot1x',U32),
                ('auth',U32),('cipher',U32)]


_PHY = {1:'FHSS',2:'DSSS',3:'IR',4:'802.11a',5:'802.11b',6:'802.11g',
        7:'Wi-Fi 4 · 11n',8:'Wi-Fi 5 · 11ac',9:'802.11ad',10:'Wi-Fi 6 · 11ax',11:'Wi-Fi 7 · 11be'}
_AUTH = {1:'开放式认证',2:'共享密钥',3:'WPA 企业版',4:'WPA 个人版',5:'WPA-None',
         6:'WPA2 企业版',7:'WPA2 个人版',8:'WPA3 企业版 192 位',9:'WPA3 个人版',
         10:'增强开放 · OWE',11:'WPA3 企业版'}
_CIPHER = {0:'无',1:'WEP-40',2:'TKIP',4:'AES-CCMP',5:'WEP-104',6:'BIP',
           8:'GCMP-128',9:'GCMP-256',10:'CCMP-256',0x101:'WEP'}


def _mac(raw):
    return bytes(raw).hex(':').upper() if any(raw) and not raw[0]&1 else ''


def _percentage(value):
    return value if isinstance(value,int) and 0<=value<=100 else None


def connection(native, ident):
    guid, data, size, kind = GUID.parse(ident), PTR(), U32(), U32()
    try:
        result = native.query(native.handle, C.byref(guid), 7, None,
                              C.byref(size), C.byref(data), C.byref(kind))
        if result == 5023:  # ERROR_INVALID_STATE when disconnected
            return None
        check(result)
        if not data or size.value<C.sizeof(Connection):
            raise ValueError('Windows 返回的连接数据不完整')
        c = Connection.from_address(data.value)
        if c.state!=1 or c.ssid.length>32:
            return None
        return dict(ssid=c.ssid.text(),bssid=_mac(c.bssid),phy=c.phy,signal=_percentage(c.signal),
                    auth=c.auth,cipher=c.cipher,open=not c.secure and c.auth==1 and not c.cipher,
                    rxMbps=c.rx/1000 if 0<c.rx<0xffffffff else None,
                    txMbps=c.tx/1000 if 0<c.tx<0xffffffff else None)
    finally:
        if data:
            native.free(data)


def proximity(dbm, mhz):
    """Illustrative indoor range for one AP. Never used in network selection."""
    if (type(dbm) is not int or not -127 <= dbm < 0 or type(mhz) is not int
            or band_channel(mhz)[1] is None):
        return '无法估算'

    # Invert ITU-R P.1238-7 eq. (1), with f in MHz, d in m and N=30.
    # Scenario assumptions, not reported by the AP: 15 dBm EIRP, 0 dBi RX,
    # same floor, with either 0 or 10 dB additional obstruction loss.
    loss = 15 - dbm - (20 * log10(mhz) - 28)
    far = 10 ** (loss / 30)
    if far > 100:  # Don't extrapolate very weak indoor signals indefinitely.
        return '无法估算'
    near = 10 ** ((loss - 10) / 30)
    # No sub-metre precision. Round outwards in coarser steps at long range.
    upper = ceil(far / 5) * 5 if far >= 20 else ceil(far)
    if near < 1:
        return f'约 {upper} 米内'
    lower = floor(near / 5) * 5 if near >= 20 else floor(near)
    return f'约 {lower}–{upper} 米'


def _point(mac, phy, mhz=None, dbm=None):
    band, channel = band_channel(mhz or 0)
    return dict(bssid=mac,phy=_PHY.get(phy),mhz=mhz,band=band,channel=channel,
                dbm=dbm,proximity=proximity(dbm,mhz),active=False,peers=None)


def access_points(native, ident, name):
    """Keep AP identifiers only for the requested network, never frame contents."""
    guid,data = GUID.parse(ident), PTR()
    counts = Counter()
    points = {}
    try:
        check(native.bss_api(native.handle,C.byref(guid),None,3,False,None,C.byref(data)))
        if data:
            for bss in bss_entries(data):
                freq=bss.frequency//1000 or None
                if freq:
                    counts[freq]+=1
                if bss.ssid.text()!=name:
                    continue
                mac=_mac(bss.address)
                key=mac or ('unknown',freq)
                dbm=bss.rssi if -127<=bss.rssi<0 else None
                if key not in points or (dbm or -200)>(points[key]['dbm'] or -200):
                    points[key]=_point(mac,bss.phy_type,freq,dbm)
    finally:
        if data:
            native.free(data)
    for p in points.values():
        if p['mhz']:
            p['peers']=counts[p['mhz']]-1
    return sorted(points.values(),key=lambda p:p['dbm'] or -200,reverse=True)


def _note(exc, fallback):
    code=(getattr(exc,'winerror',0) or 0)&0xffffffff
    if code==ERROR_NDIS_DOT11_POWER_STATE_INVALID:
        return '无线开关已关闭，无法读取当前无线数据。'
    if code==5:
        return 'Windows 拒绝了无线信息访问，请检查系统定位权限。'
    return fallback


def read_detail(ident,name,adapter,quality=None):
    with Native() as native:
        return inspect_network(native,ident,name,adapter,quality)


def inspect_network(native,ident,name,adapter,quality=None):
    notes=[]
    try:
        row=next((n for n in native.visible_networks(ident) if n['ssid']==name),None)
    except (OSError,ValueError,RuntimeError) as exc:
        notes.append(_note(exc,'未能读取这张网卡的网络列表。'))
        row=None
    try:
        points=access_points(native,ident,name)
    except (OSError,ValueError,RuntimeError) as exc:
        notes.append(_note(exc,'驱动未提供接入点详情。'))
        points=[]
    active=None
    known=True
    addresses={}
    try:
        before=connection(native,ident)
        if before and before['ssid']==name:
            try:
                addresses=read_addresses(native,ident)
            except (OSError,ValueError,RuntimeError):
                notes.append('本机地址暂不可用，请稍后刷新。')
            after=connection(native,ident)
            if after and (after['ssid'],after['bssid'])==(name,before['bssid']):
                active=after
            else:
                known=False
                notes.append('网卡连接刚刚发生变化，已隐藏地址，请刷新。')
    except (OSError,ValueError,RuntimeError) as exc:
        known=False
        notes.append(_note(exc,'无法确认当前连接，已隐藏本机地址。'))

    data=dict(adapter=adapter,ssid=name,connected=bool(active),connectionKnown=known,signal=None,
              ipv4=[],ipv6=[],gateway=[],dns=[],mtu=None,rxMbps=None,txMbps=None,
              profile=bool(row.get('profile')) if row else None,
              connectable=row.get('connectable') if row else None,quality=quality)
    if active:
        mac=active['bssid']
        ap=next((p for p in points if mac and p['bssid']==mac),None)
        if ap:
            points.remove(ap)
        else:
            # Never substitute the RSSI or channel of a stronger same-name AP.
            ap=_point(mac,active['phy'])
        ap['active']=True
        ap['phy']=_PHY.get(active['phy']) or ap['phy']
        points.insert(0,ap)
        data.update(addresses)
        data.update(rxMbps=active['rxMbps'],txMbps=active['txMbps'])
        if not addresses.get('ipv4') and not addresses.get('ipv6'):
            notes.append('此网卡暂未取得可用的本机地址。')
    elif not row and not points and not notes:
        notes.append('当前缓存未发现这个网络，请返回附近网络刷新。')
    source=active or row or {}
    data.update(signal=_percentage(source.get('signal')),
                security='开放' if source.get('open') else _AUTH.get(source.get('auth'),source.get('security')),
                cipher=_CIPHER.get(source.get('cipher')),accessPoints=points,
                updated=datetime.now().strftime('%H:%M:%S'),note=' '.join(dict.fromkeys(notes)))
    return data
