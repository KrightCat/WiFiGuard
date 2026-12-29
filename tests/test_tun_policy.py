"""No network changes: fake tunnel identity, forwarding and repeated rounds."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from route_policy import pause_reason
import test_periodic
import test_fixed
from test_modes import metric
from test_engine import FakeProbe


def use_tun(native):
    native.best_interface = lambda: 106
    native.interface_details = lambda index: SimpleNamespace(name='DemoTunnel', description='Example Adapter')
    native.ipv4_forwarding = lambda index: False


class RoutePolicyTests(unittest.TestCase):
    def setUp(self):
        self.primary, self.scout = SimpleNamespace(index=29), SimpleNamespace(index=15)
        self.native = Mock()
        use_tun(self.native)

    def reason(self):
        return pause_reason(self.native, self.primary, self.scout,
                            {'tunnel_interface':'DemoTunnel', 'tunnel_description':'Example Adapter'})

    def test_known_tun_with_forwarding_disabled_is_allowed(self):
        self.assertEqual(self.reason(), '')

    def test_normal_physical_route_needs_no_tun_lookup(self):
        for index in (None, 29, 15):
            self.native.best_interface = lambda: index
            self.native.interface_details = Mock(side_effect=AssertionError('unneeded lookup'))
            self.assertEqual(self.reason(), '')

    def test_unknown_vpn_is_not_whitelisted(self):
        self.native.interface_details = lambda _: SimpleNamespace(name='VPN', description='Example Adapter')
        self.assertIn('其他网卡/VPN', self.reason())

    def test_name_alone_does_not_whitelist_another_adapter(self):
        self.native.interface_details = lambda _: SimpleNamespace(name='DemoTunnel', description='Ethernet')
        self.assertIn('其他网卡/VPN', self.reason())

    def test_forwarding_on_either_physical_adapter_pauses(self):
        for enabled in (29, 15):
            self.native.ipv4_forwarding = lambda index: index == enabled
            self.assertIn('IPv4 转发', self.reason())

    def test_missing_interface_and_failed_read_remain_paused(self):
        self.native.interface_details = lambda _: None
        self.assertTrue(self.reason())
        use_tun(self.native)
        self.native.ipv4_forwarding = Mock(side_effect=OSError('adapter disappeared'))
        self.assertIn('无法核实', self.reason())

    def test_pause_recovers_after_forwarding_disabled(self):
        self.native.ipv4_forwarding = lambda index: True
        self.assertTrue(self.reason())
        self.native.ipv4_forwarding = lambda index: False
        self.assertEqual(self.reason(), '')


class TunPeriodicTests(test_periodic.PeriodicTests):
    def setUp(self):
        super().setUp()
        use_tun(self.native)

    def test_current_best_still_compares_again_without_spurious_popup(self):
        self.native.items[0].ssid = 'Lab-401-AP'
        self.run_round()
        self.assertIsNone(self.control.pending)
        self.assertTrue(any(k == 'scoutstatus' and '无需更换' in v for k, v in self.events))
        self.worker.quality.measure = lambda n, a, s: metric(
            a.ssid, 95 if a.ssid == 'Lab-415-AP' else 50)
        self.now += 11
        self.run_round()
        self.assertEqual(self.control.pending.ssid, 'Lab-415-AP')


class TunMonitorTests(unittest.TestCase):
    @patch('controller.is_admin', return_value=True)
    def test_monitor_starts_under_tun_without_reconnecting_healthy_wifi(self, _):
        fixture = test_fixed.FixedRoleTests()
        fixture.setUp()
        try:
            use_tun(fixture.native)
            engine = fixture.make_engine(lambda k, v: k == 'status' and '联网正常' in v)
            engine.probe = FakeProbe(healthy=True)
            engine.monitor(fixture.native)
            self.assertTrue(any(k == 'log' and '后台候选探测已启动' in v for k, v in fixture.events))
            self.assertFalse(any(op[0] in ('connect', 'disconnect') for op in fixture.native.operations))
            self.assertEqual(fixture.native.metrics, fixture.native.original)
        finally:
            fixture.doCleanups()
