"""Synthetic WLAN snapshots and mocked Windows device operations only."""
import subprocess
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from channel_health import ChannelHealth, restart_adapter
from winwifi import Adapter


CARD = '00000000-0000-0000-0000-00000000000a'
USB = r'usb\vid_1234&pid_9876\000000000'
PCI = r'pci\ven_1234&dev_5678&subsys_00001234&rev_00\4&abcdef0&0&0001'


def snapshot(stamp, mhz=5220, count=50):
    return [(f'ap-{i}', -74, mhz, stamp) for i in range(count)]


class HealthTests(TestCase):
    def setUp(self):
        self.health = ChannelHealth()
        self.clock = self.enterContext(patch('channel_health.monotonic', return_value=0))
        # Never let a health check invoke any device action, even by accident.
        self.run = self.enterContext(patch('channel_health.subprocess.run'))

    def tearDown(self):
        self.run.assert_not_called()

    def failures(self):
        self.assertFalse(self.health.failed(CARD))
        self.assertTrue(self.health.failed('{'+CARD.upper()+'}'))

    def observe(self, stamp, **kwargs):
        self.clock.return_value += 5
        return self.health.observe(CARD, snapshot(stamp, **kwargs))

    def alert(self):
        self.failures()
        self.assertEqual([self.observe(t) for t in (1,2,3)], [None,None,44])
        self.assertEqual(self.health.suspect(CARD), 44)

    def test_alert_once_then_recover_with_mixed_frequencies(self):
        self.alert()
        self.assertIsNone(self.observe(4))
        self.assertFalse(self.health.failed(CARD))
        self.health.observe(CARD,snapshot(5)+snapshot(5,5765))
        self.assertIsNone(self.health.suspect(CARD))

    def test_failures_must_be_recent_and_on_same_card(self):
        self.assertFalse(self.health.failed('other'))
        self.assertFalse(self.health.failed(CARD))
        for t in (1,2,3):
            self.assertIsNone(self.observe(t))
        self.clock.return_value = 602
        self.assertFalse(self.health.failed(CARD))
        self.assertTrue(self.health.failed(CARD))
        self.assertIsNone(self.observe(4))

    def test_repeated_cache_old_rows_or_fast_polls_do_not_count(self):
        self.failures()
        self.assertIsNone(self.observe(1))
        self.assertIsNone(self.health.observe(CARD,snapshot(2)))
        self.assertIsNone(self.observe(1))
        self.assertIsNone(self.health.observe(CARD,snapshot(2,count=2)+snapshot(1)[2:]))
        self.assertIsNone(self.observe(3))
        self.assertEqual(self.observe(4),44)

    def test_need_consistent_frequency_and_consecutive_dense_scans(self):
        self.failures()
        for t in [1,2]:
            self.assertIsNone(self.observe(t))
        self.assertIsNone(self.observe(3,mhz=5765))
        self.assertIsNone(self.observe(4,mhz=5765))
        self.assertIsNone(self.observe(5,mhz=5765,count=3))
        self.assertIsNone(self.observe(6,mhz=5765))
        self.clock.return_value += 100
        self.assertIsNone(self.observe(7,mhz=5765))
        self.assertIsNone(self.observe(8,mhz=5765))
        self.assertEqual(self.observe(9,mhz=5765),153)

    def test_empty_and_incomplete_data_never_alert(self):
        self.failures()
        for make in (lambda t: [], lambda t:snapshot(t,5900), lambda t:snapshot(t,count=2)*5,
                     lambda t:snapshot(0), lambda t:[(str(i),None,5220,t) for i in range(20)]):
            for t in (1,2,3):
                self.clock.return_value += 5
                self.assertIsNone(self.health.observe(CARD,make(t)))
                self.assertIsNone(self.health.suspect(CARD))

    def test_success_device_change_and_expiry_clear_evidence(self):
        self.alert()
        self.health.clear(CARD)
        self.assertIsNone(self.health.suspect(CARD))
        self.alert()
        self.clock.return_value += 601
        self.assertIsNone(self.health.suspect(CARD))
        self.alert()
        self.health.clear()
        self.assertIsNone(self.health.suspect(CARD))

    def test_dismissal_has_per_device_cooldown(self):
        self.alert()
        self.health.dismiss(CARD)
        self.health.clear()
        self.assertIsNone(self.health.suspect(CARD))
        self.assertFalse(self.health.failed('other'))
        self.assertTrue(self.health.failed('other'))
        self.clock.return_value += 700
        self.assertFalse(self.health.failed(CARD))
        self.assertFalse(self.health.failed(CARD))
        self.clock.return_value += 201
        self.failures()


class RestartTests(TestCase):
    def setUp(self):
        self.run = self.enterContext(patch('channel_health.subprocess.run'))
        self.run.return_value.returncode = 0
        self.admin = self.enterContext(patch('channel_health.is_admin',return_value=True))
        self.service = self.enterContext(patch('channel_health._hotspot_busy', return_value=False))
        self.exe = self.enterContext(patch('channel_health._pnputil',return_value=r'C:\Windows\System32\pnputil.exe'))
        self.identity = self.enterContext(patch('channel_health.identity',return_value=USB))
        self.enterContext(patch('channel_health.sleep'))
        self.pnp = self.enterContext(patch('channel_health.Pnp')).return_value
        self.pnp.node.return_value = 3
        self.pnp.problem.return_value = 0
        self.native = self.enterContext(patch('channel_health.Native')).return_value.__enter__.return_value
        self.card = Adapter(CARD,'WLAN 2','MediaTek',30)
        self.native.adapters.return_value = [self.card]
        self.native._address_rows.return_value = [('other',SimpleNamespace(oper_status=1,description='Remote NDIS'))]
        self.native.radio_enabled.return_value = True

    def tearDown(self):
        for method in ('connect_api','connect_open','disconnect','scan','set_metric','enable_radio'):
            getattr(self.native,method).assert_not_called()

    def test_one_exact_restart_no_wildcard_switch_or_shell(self):
        for device in (USB,PCI):
            self.identity.return_value = device
            self.assertIn('WLAN 2 已重启',restart_adapter('{'+CARD.upper()+'}',device.upper()))
            self.run.assert_called_once()
            self.assertEqual(self.run.call_args.args[0],[self.exe.return_value,'/restart-device',device])
            self.assertFalse(self.run.call_args.kwargs['shell'])
            self.run.reset_mock()

    def test_reject_unknown_or_malicious_target_and_missing_privilege(self):
        for device in ('',None,r'ROOT\NET\0000',USB+'*',USB+' /force',USB+'"',PCI):
            with self.assertRaises(RuntimeError):
                restart_adapter(CARD,device)
        with self.assertRaises(RuntimeError):
            restart_adapter('WLAN 2',USB)
        self.admin.return_value = False
        with self.assertRaisesRegex(RuntimeError,'管理员'):
            restart_adapter(CARD,USB)
        self.run.assert_not_called()

    def test_recheck_device_before_invocation(self):
        self.identity.side_effect = [USB,PCI]
        with self.assertRaisesRegex(RuntimeError,'身份'):
            restart_adapter(CARD,USB)
        self.run.assert_not_called()

    def test_reject_connection_and_transition_states(self):
        for state in (0,1,2,3,5,6,7):
            self.card.state = state
            with self.assertRaises(RuntimeError):
                restart_adapter(CARD,USB)
        self.card.state = 4
        self.native._address_rows.return_value = [(CARD,SimpleNamespace(oper_status=1))]
        with self.assertRaises(RuntimeError):
            restart_adapter(CARD,USB)
        self.run.assert_not_called()

    def test_protect_hotspot_and_dont_guess_on_service_query_error(self):
        self.service.side_effect = [True,OSError('unknown'),False]
        self.native._address_rows.return_value = [
            ('virtual', SimpleNamespace(oper_status=1,description='Microsoft Wi-Fi Direct Virtual Adapter #2'))]
        for _ in range(3):
            with self.assertRaises(RuntimeError):
                restart_adapter(CARD,USB)
        self.run.assert_not_called()

    def test_radio_off_device_disabled_missing_or_ambiguous(self):
        self.pnp.node.side_effect = [None,3,3,3,3]
        self.pnp.problem.side_effect = [22,0,0,0]
        self.native.radio_enabled.side_effect = [False,True,True]
        self.native.adapters.side_effect = [[],[self.card,self.card]]
        for _ in range(5):
            with self.assertRaises(RuntimeError):
                restart_adapter(CARD,USB)
        self.run.assert_not_called()

    def test_failure_timeout_and_delayed_return_never_retry_restart(self):
        self.run.side_effect = [subprocess.TimeoutExpired('pnputil',30),SimpleNamespace(returncode=5),
                                SimpleNamespace(returncode=0)]
        with self.assertRaisesRegex(RuntimeError,'超时'):
            restart_adapter(CARD,USB)
        with self.assertRaisesRegex(RuntimeError,'代码 5'):
            restart_adapter(CARD,USB)
        self.native.adapters.side_effect = [[self.card],OSError('pending'),[],[self.card]]
        self.assertIn('重新识别',restart_adapter(CARD,USB))
        self.assertEqual(self.run.call_count,3)

    def test_success_code_alone_does_not_prove_recovery(self):
        self.native.adapters.side_effect = [[self.card]]+[[]]*20
        with self.assertRaisesRegex(RuntimeError,'尚未重新出现'):
            restart_adapter(CARD,USB)
        self.run.assert_called_once()
