"""Synthetic Native Wi-Fi cache snapshots only. No real radio or connections."""
import ctypes as C
from unittest import TestCase
from unittest.mock import Mock, patch

from wifi_details import Connection, access_points, connection, inspect_network, proximity
from winwifi import U32, PTR, BssEntry

GUID='00000000-0000-0000-0000-000000000001'
NAME='Lab-329-AP'
CARD='WLAN 2'
MAC='02:00:00:00:00:01'


def set_name(s,name):
    raw=name.encode()
    s.length=len(raw)
    s.data[:len(raw)]=raw


def cache(items):
    buffer=C.create_string_buffer(8+len(items)*C.sizeof(BssEntry))
    U32.from_buffer(buffer,0).value=len(buffer)
    U32.from_buffer(buffer,4).value=len(items)
    for i,(ssid,n,rssi,mhz) in enumerate(items):
        row=BssEntry.from_buffer(buffer,8+i*C.sizeof(BssEntry))
        row.address[:]=[2,0,0,0,0,n]
        row.bss_type=1
        row.phy_type=10
        row.rssi=rssi
        row.frequency=mhz*1000
        set_name(row.ssid,ssid)
    def provide(*args):
        C.cast(args[-1],C.POINTER(PTR))[0]=C.addressof(buffer)
        return 0
    return provide


class NetworkDetailTests(TestCase):
    def setUp(self):
        self.n=Mock()
        self.n.visible_networks.return_value=[dict(ssid=NAME,signal=86,open=True,
            auth=1,cipher=0,connectable=True,profile='do not expose')]
        self.n.bss_api.side_effect=cache([(NAME,2,-49,5745),(NAME,1,-73,5180),('other',3,-54,5180)])
        self.ip=self.enterContext(patch('wifi_details.read_addresses',return_value={
            'ipv4':['192.0.2.23/24'],'ipv6':['2001:db8::5/64'],'gateway':['192.0.2.1'],'dns':['192.0.2.8'],'mtu':1500}))
        self.c=Connection()
        set_name(self.c.ssid,NAME)
        self.c.bssid[:]=[2,0,0,0,0,1]
        self.c.phy=10
        self.c.state=1
        self.c.signal=54
        self.c.auth,self.c.cipher,self.c.secure=9,4,1
        self.c.tx,self.c.rx=866700,1201000
        def query(*args):
            C.cast(args[4],C.POINTER(U32))[0]=C.sizeof(self.c)
            C.cast(args[5],C.POINTER(PTR))[0]=C.addressof(self.c)
            return 0
        self.n.query.side_effect=query

    def tearDown(self):
        for method in ('connect_api','disconnect_api','scan_api','set_profile','set_row'):
            getattr(self.n,method).assert_not_called()

    def test_connection_layout_and_rates(self):
        self.assertEqual((C.sizeof(Connection),Connection.bssid.offset,Connection.signal.offset),(604,560,576))
        info=connection(self.n,GUID)
        self.assertEqual((info['rxMbps'],info['txMbps'],info['bssid']),(1201,866.7,MAC))
        self.n.free.assert_called_once()

    def test_associated_point_over_stronger_namesake(self):
        data=inspect_network(self.n,GUID,NAME,CARD)
        self.ip.assert_called_once_with(self.n,GUID)
        self.assertEqual(data['ipv6'],['2001:db8::5/64'])
        self.assertEqual((data['signal'],data['security'],data['cipher']),(54,'WPA3 个人版','AES-CCMP'))
        current, other=data['accessPoints']
        self.assertEqual((current['bssid'],current['dbm'],current['channel'],current['peers']),(MAC,-73,36,1))
        self.assertTrue(current['active'])
        self.assertFalse(other['active'])
        self.assertEqual(current['proximity'],'约 11–25 米')
        self.assertEqual(other['proximity'],'约 1–4 米')
        self.assertNotIn('do not expose',str(data))
        self.assertEqual(self.n.free.call_count,3)

    def test_network_on_other_card_never_inherits_addresses(self):
        set_name(self.c.ssid,'another')
        data=inspect_network(self.n,GUID,NAME,CARD)
        self.ip.assert_not_called()
        self.assertFalse(data['connected'])
        self.assertEqual(data['ipv4'],[])
        self.assertEqual(data['accessPoints'][0]['channel'],149)
        self.assertEqual(data['signal'],86)

    def test_disconnected_adapter_has_no_local_ip(self):
        self.n.query.side_effect=lambda *args:5023
        data=inspect_network(self.n,GUID,NAME,CARD)
        self.ip.assert_not_called()
        self.assertTrue(data['connectionKnown'])
        self.assertFalse(data['connected'])
        self.assertEqual(data['ipv6'],[])

    def test_roam_during_address_read(self):
        def roam(*args):
            self.c.bssid[5]=2
            return {'ipv4':['192.0.2.42/24']}
        self.ip.side_effect=roam
        d=inspect_network(self.n,GUID,NAME,CARD)
        self.assertEqual(d['ipv4'],[])
        self.assertFalse(d['connectionKnown'])
        self.assertIn('变化',d['note'])

    def test_active_ap_not_in_cache(self):
        self.c.bssid[5]=6
        d=inspect_network(self.n,GUID,NAME,CARD)
        self.assertTrue(d['connected'])
        self.assertIsNone(d['accessPoints'][0]['dbm'])
        self.assertIsNone(d['accessPoints'][0]['channel'])
        self.assertEqual(d['accessPoints'][0]['proximity'],'无法估算')
        self.assertEqual(d['accessPoints'][1]['proximity'],'约 1–4 米')

    def test_cache_error_still_reports_link(self):
        self.n.bss_api.side_effect=OSError()
        self.n.visible_networks.side_effect=OSError()
        self.ip.side_effect=OSError()
        d=inspect_network(self.n,GUID,NAME,CARD)
        self.assertTrue(d['connected'])
        self.assertEqual(d['ipv4'],[])
        self.assertTrue(d['note'])

    def test_corrupt_connection_size_is_rejected(self):
        query=self.n.query.side_effect
        def truncated(*args):
            query(*args)
            C.cast(args[4],C.POINTER(U32))[0]=120
            return 0
        self.n.query.side_effect=truncated
        with self.assertRaises(ValueError):
            connection(self.n,GUID)
        self.n.free.assert_called_once()

    def test_signal_estimates_are_coarse_and_missing_data_is_not_zero(self):
        self.n.bss_api.side_effect=cache([(NAME,1,0,2412),('hidden',3,-45,2412)])
        ap,=access_points(self.n,GUID,NAME)
        self.assertIsNone(ap['dbm'])
        self.assertEqual(ap['proximity'],'无法估算')
        self.assertEqual(ap['band'],'2.4 GHz')

    def test_each_ap_uses_its_own_frequency_not_the_name_or_percentage(self):
        self.n.bss_api.side_effect=cache([(NAME,1,-52,2412),(NAME,2,-52,5180),(NAME,3,-61,5975)])
        points=inspect_network(self.n,GUID,NAME,CARD)['accessPoints']
        self.assertEqual({p['mhz']:p['proximity'] for p in points},
                         {2412:'约 3–9 米',5180:'约 2–5 米',5975:'约 4–9 米'})

    def test_no_estimate_for_missing_unsupported_or_extreme_samples(self):
        for sample in [(None,5180),(-55,None),(-55,0),(-55,58000),(-55,5180000),
                       (-55,5181),(73,5180),(0,5180),(-127,5180),(-95,2412)]:
            with self.subTest(sample=sample):
                self.assertEqual(proximity(*sample),'无法估算')

    def test_very_near_and_long_ranges_have_no_decimal_precision(self):
        self.assertEqual(proximity(-30,5180),'约 1 米内')
        self.assertEqual(proximity(-38,5180),'约 2 米内')
        self.assertEqual(proximity(-77,5180),'约 15–35 米')

    def test_weaker_signal_never_gives_a_closer_range_within_a_channel(self):
        import re
        for mhz in (2412,5180,5745,5955):
            previous=(0,0)
            for dbm in range(-20,-101,-1):
                label=proximity(dbm,mhz)
                if label=='无法估算':
                    self.assertLess(dbm,-75)
                    break
                values=[int(v) for v in re.findall(r'\d+',label)]
                low,high=values if len(values)==2 else (0,values[0])
                self.assertLess(low,high)
                self.assertGreaterEqual(low,previous[0])
                self.assertGreaterEqual(high,previous[1])
                previous=low,high
