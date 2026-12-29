"""All hardware and PnP actions are faked."""
import json
import tempfile
import unittest
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from device_watch import DeviceWait, MonitorPaused, rescan_usb, saved_usb
from engine import Engine, MetricJournal
from demo_fixture import TEST_CONFIG as DEFAULTS
from policy import ModeControl
from scout import CandidateCache, VerifiedNetwork
from test_engine import FakeNative, FakeProbe, FastStop
from test_fixed import StubScout
from winwifi import Candidate


class DeviceWatchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / 'runtime').mkdir()
        self.stop, self.log = FastStop(), []
        self.clock = self.enterContext(patch('device_watch.time.monotonic', return_value=0))
        self.scan = self.enterContext(patch('device_watch.rescan_usb', return_value="已扫描"))
        self.wait = DeviceWait(self.root, lambda k,v:self.log.append((k,v)), self.stop)
        self.missing = MonitorPaused("等待 WLAN 2", missing='WLAN 2')
        self.pair = FakeNative(self.root).adapters()

    def test_bounded_scans_one_warning_until_confirmed_ready(self):
        for now in [0, 3, 10, 11, 40, 60, 80, 300, 720]:
            self.clock.return_value = now
            self.wait.pause(self.missing)
        self.assertEqual(self.scan.call_count, 2)
        self.assertEqual(sum(k=='device_warning' for k,v in self.log), 1)
        self.assertFalse(self.wait.ready(self.pair))
        self.wait.pause(self.missing)
        self.assertFalse(self.wait.ready(self.pair))
        self.pair[0].index += 1
        self.assertFalse(self.wait.ready(self.pair))
        self.assertTrue(self.wait.ready(self.pair))
        self.assertEqual(self.log[-1], ('device_wait', ''))
        self.wait.pause(self.missing)
        self.clock.return_value = 740
        self.wait.pause(self.missing)
        self.assertEqual(self.scan.call_count, 3)

    def test_disabled_scan_keeps_waiting(self):
        (self.root/'runtime'/'preferences.json').write_text('{"usb_rescan":false}')
        self.wait.pause(self.missing)
        self.clock.return_value = 100
        self.wait.pause(self.missing)
        self.scan.assert_not_called()
        self.assertFalse(self.stop.is_set())
        self.assertTrue(any(k=='device_warning' for k,v in self.log))

    def test_no_scan_or_warning_for_radio_off(self):
        off = MonitorPaused('关闭', radio_off=True)
        self.wait.pause(off)
        self.clock.return_value = 900
        self.wait.pause(off)
        self.scan.assert_not_called()
        self.assertFalse(any(k=='device_warning' for k,v in self.log))

    def test_stop_cancels_late_rescan(self):
        self.wait.pause(self.missing)
        self.clock.return_value = 100
        self.stop.set()
        self.wait.pause(self.missing)
        self.scan.assert_not_called()
        self.assertFalse(self.wait.ready(self.pair))

    def test_only_unique_saved_usb_alias(self):
        record = dict(name='WLAN 3', guid='a', aliases=['wlan 2'],device_id=r'usb\vid_1234&pid_9876\123')
        path = self.root/'runtime'/'adapter-bindings.json'
        for rows, expected in [([record],record['device_id']), ([record,record],''), ([], ''),
                               ([dict(record,device_id='PCI\\other')],'')]:
            path.write_text(json.dumps(rows))
            self.assertEqual(saved_usb(self.root,'WLAN 2'), expected)


class PnpTests(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch('device_watch.subprocess.run'))
        self.run.return_value.returncode = 0
        self.pnp = self.enterContext(patch('device_watch.Pnp')).return_value
        self.pnp.problem.return_value = 0
        self.device = r'usb\vid_1234&pid_9876\123'

    def test_only_absent_child_on_present_usb_branch(self):
        self.pnp.node.side_effect = [None, 121, 56]
        self.pnp.parent.return_value = r'USB\ROOT_HUB30\456'
        rescan_usb(self.device)
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0][1:],
                         ['/scan-devices','/instanceid',self.pnp.parent.return_value,'/async'])

    def test_never_global_or_rescan_present_device(self):
        rescan_usb('')
        rescan_usb('PCI\\Device')
        self.pnp.node.return_value = 123
        rescan_usb(self.device)
        self.pnp.node.side_effect = [None, None, None, 121, None, 121, None]
        rescan_usb(self.device)
        self.pnp.parent.return_value = 'HTREE\\ROOT\\0'
        rescan_usb(self.device)
        self.pnp.parent.return_value = r'USB\ROOT_HUB30\456'
        rescan_usb(self.device)
        self.run.assert_not_called()

    def test_problem_codes_and_disabled_devices(self):
        self.pnp.node.return_value = 11
        self.pnp.parent.return_value = r'USB\ROOT_HUB30\456'
        self.pnp.problem.return_value = 22
        self.assertIn("禁用", rescan_usb(self.device))
        self.run.assert_not_called()
        self.pnp.problem.return_value = 43
        self.assertIn("43", rescan_usb(self.device))
        self.run.assert_called_once()


class MonitorRecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.native = FakeNative(self.root)
        self.stop, self.events = FastStop(), []
        self.effect = lambda k,v: None
        self.engine = Engine(self.root, dict(DEFAULTS, scan_wait_seconds=.001), self.stop, self.emit)
        self.engine.probe, self.engine.scout_factory, self.engine.quality = FakeProbe(True), StubScout, None
        self.enterContext(patch('engine.Native', side_effect=lambda:nullcontext(self.native)))
        self.enterContext(patch('engine.InstanceLock', return_value=nullcontext()))
        self.enterContext(patch('engine.is_admin', return_value=True))
        self.enterContext(patch('controller.is_admin', return_value=True))
        self.scan = self.enterContext(patch('device_watch.rescan_usb'))
        self.path = self.root/'runtime'/'metrics.json'

    def emit(self, key, value):
        self.events.append((key,value))
        if len(self.events)>150:
            self.stop.set()
            self.fail('monitor did not terminate')
        self.effect(key, value)

    def test_starts_after_late_adapter_with_existing_journal(self):
        MetricJournal(self.path,self.native,self.emit).save(self.native.adapters())
        original = self.path.read_bytes()
        usb = self.native.items.pop(0)
        def effect(k,v):
            if k=='device_wait' and v:
                self.assertEqual(self.native.operations, [])
                self.assertEqual(self.path.read_bytes(), original)
                self.native.items.append(usb)
            if k=='status' and '联网正常' in v:
                self.stop.set()
        self.effect = effect
        self.assertTrue(self.engine.run('monitor'))
        self.assertFalse(self.path.exists())
        self.assertIn(('device_wait',''), self.events)
        self.assertEqual(self.native.original,self.native.metrics)

    def test_unplug_cancels_old_scout_and_restarts_on_new_index(self):
        lost = []
        def effect(k,v):
            if k=='status' and '联网正常' in v:
                if lost:
                    self.stop.set()
                else:
                    lost.append(self.native.items.pop(0))
            if k=='device_wait' and v:
                self.assertTrue(self.path.exists())
                self.assertIsNone(self.engine.control.pending)
                for f in (2,23):
                    self.native.metrics[20,f] = self.native.metrics.pop((7,f))
                self.native.items.append(replace(lost[0], index=20))
        self.effect = effect
        self.engine.run('monitor')
        self.assertEqual(sum(k=='log' and '后台候选探测已启动' in v for k,v in self.events), 2)
        self.assertFalse(any(op[0] in ('connect','disconnect') for op in self.native.operations))
        self.assertIn(('metric',20,2,10), self.native.operations)
        self.assertFalse(self.path.exists())
        self.assertTrue(all(m['automatic'] for m in self.native.metrics.values()))

    def test_stop_during_absence_never_restarts(self):
        def effect(k,v):
            if k=='status' and '联网正常' in v:
                self.native.items.pop(0)
            if k=='device_wait' and v:
                self.stop.set()
        self.effect = effect
        self.assertFalse(self.engine.run('monitor'))
        self.assertTrue(self.path.exists())
        self.assertEqual(self.native.metrics[13,2], self.native.original[13,2])
        self.assertFalse(any(op[0]=='connect' for op in self.native.operations))
        self.scan.assert_not_called()

    def test_wifi_off_no_radio_activation_or_priority_changes(self):
        for a in self.native.items:
            a.state, a.ssid, a.ipv4 = 4, '', ''
        self.native.radio_enabled = lambda guid: False
        self.effect = lambda k,v:self.stop.set() if k=='device_wait' else None
        self.assertFalse(self.engine.run('monitor'))
        self.assertEqual(self.native.operations, [])
        self.scan.assert_not_called()

    def test_transient_interface_error_is_retried(self):
        rows = self.native.adapters()
        self.native.adapters = Mock(side_effect=[OSError('not ready')]+[rows]*15)
        self.effect = lambda k,v:self.stop.set() if k=='status' and '联网正常' in v else None
        self.assertTrue(self.engine.run('monitor'))
        self.assertIn(('device_wait',''), self.events)

    def test_old_failure_cannot_displace_new_connection(self):
        primary = self.native.adapters()[0]
        self.native.items[0].ssid = 'Lab-401-AP'
        self.assertFalse(self.engine.repair_primary(self.native,primary,VerifiedNetwork('Lab-415-AP',70,0),
                                                   CandidateCache(300),Mock()))
        self.assertFalse(any(op[0]=='connect' for op in self.native.operations))

    def test_failures_reset_when_ssid_changes(self):
        self.engine.probe = FakeProbe()
        failures = []
        def effect(k,v):
            if k=='log' and '主用 WLAN 2 联网失败' in v:
                failures.append(v)
                if len(failures)==1:
                    self.native.items[0].ssid='Lab-437-AP'
                else:
                    self.stop.set()
        self.effect=effect
        self.engine.run('monitor')
        self.assertEqual(len(failures), 2)
        self.assertTrue(all('1/3' in line for line in failures))

    def test_manual_retry_limit_excludes_cooling_candidates(self):
        primary = self.native.items[0]
        primary.state,primary.ssid,primary.ipv4 = 4,'',''
        self.engine.control = ModeControl('fast',['Lab-401-AP','Lab-415-AP'])
        self.engine.config['max_candidates_per_round'] = 1
        self.native.candidates = lambda guid:[Candidate('Lab-401-AP',80),Candidate('Lab-415-AP',60)]
        cache = CandidateCache(300)
        cache.fail('Lab-401-AP', 30)
        with patch.object(self.engine,'set_priority'):
            self.assertTrue(self.engine.recover_manual(self.native,*self.native.adapters(),cache,Mock()))
        self.assertIn(('connect','a','Lab-415-AP'), self.native.operations)
