import ctypes as C
import unittest
from unittest.mock import Mock
from demo_fixture import TEST_CONFIG as DEFAULTS
from policy import ModeControl
from test_engine import FakeNative
from radio_view import refresh_scout
from radio import RadioHistory, band_channel, priority, shortlist
from winwifi import BssEntry, read_bss_list, PTR


def network(ssid,signal=70,**kwargs):
    return dict(dict(ssid=ssid,signal=signal,open=True,connectable=True),**kwargs)


class RadioTests(unittest.TestCase):
    def test_refresh_only_scans_the_scout(self):
        n = FakeNative('.')
        self.assertEqual(refresh_scout(n, ModeControl(), DEFAULTS),'')
        self.assertEqual(n.operations,[('scan','b')])

    def test_refresh_skips_busy_or_protected_adapter(self):
        n, control = FakeNative('.'), ModeControl()
        with control.scout_lock:
            self.assertTrue(refresh_scout(n,control,DEFAULTS))
        n.items[0].ssid = DEFAULTS['protected_hotspot_ssids'][0]
        self.assertTrue(refresh_scout(n,control,DEFAULTS))
        self.assertFalse(n.operations)

    def test_frequency_mapping(self):
        for freq,band,channel in ((2412,'2.4 GHz',1),(2484,'2.4 GHz',14),(5180,'5 GHz',36),
                                  (5745,'5 GHz',149),(5955,'6 GHz',1),(0,'—',None)):
            self.assertEqual(band_channel(freq),(band,channel))

    def test_invalid_list_length_rejected(self):
        data=(C.c_uint32*2)(8,1)
        with self.assertRaises(ValueError):
            read_bss_list(C.cast(data,PTR))
        self.assertEqual(C.sizeof(BssEntry),360)
        self.assertEqual(BssEntry.frequency.offset,92)

    def test_strongest_same_name_and_neighbors(self):
        rows = RadioHistory().annotate('A',[network('x')],[('x',-60,5180,1),
                        ('x',-52,5745,1),('y',-80,5745,1),('',None,5745,1)])
        self.assertEqual((rows[0]['dbm'],rows[0]['channel'],rows[0]['peers']),(-52,149,2))

    def test_variation_excludes_duplicate_cache_and_other_interfaces(self):
        h = RadioHistory()
        def sample(guid,stamp,value):
            return h.annotate(guid,[network('x')],[('x',value,5180,stamp)])[0]
        self.assertIsNone(sample('a',1,-59)['spread'])
        self.assertIsNone(sample('a',1,-59)['spread'])
        self.assertIsNone(sample('b',2,-75)['spread'])
        r=sample('a',2,-51)
        self.assertEqual((r['spread'],r['observations']),(8,2))

    def test_missing_driver_data_falls_back_to_signal(self):
        native=Mock()
        native.radio_snapshot.side_effect=OSError('no permission')
        row=RadioHistory().read(native,'A',[network('x')])[0]
        self.assertIsNone(row['dbm'])
        self.assertEqual(priority(row),70)

    def test_exclusions_and_congestion_penalty(self):
        rows = [network('Lab-300-AP',100),network('Lab-301-AP',100,open=False),network('Lab-302-AP',99),
                network('Lab-303-AP',98,connectable=False),network('Other',99),network('Lab-304-AP',12),
                network('Lab-305-AP',72,spread=9,peers=10),network('Lab-306-AP',68,spread=0,peers=1)]
        cfg=dict(DEFAULTS,protected_hotspot_ssids=['Lab-302-AP'])
        self.assertEqual(shortlist(rows,cfg,'Lab-300-AP'),['Lab-306-AP','Lab-305-AP'])
