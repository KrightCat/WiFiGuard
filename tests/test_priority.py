"""No native interfaces or real packets are used in these tests."""
from contextlib import nullcontext, ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch, Mock

from engine import Engine
from demo_fixture import TEST_CONFIG as DEFAULTS
from priority import inspect_pair, run_preferred, usable
from probe import ProbeResult
from test_engine import FakeNative, FakeProbe, FastStop
from test_fixed import StubScout


class PriorityTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.journal = self.root / "runtime" / "metrics.json"
        self.native = FakeNative(self.root)
        self.card = self.native.items[1]
        self.card.state, self.card.ssid, self.card.ipv4 = 1, "Lab-415-AP", "192.168.1.3"
        self.native.phone_usb = lambda: ""
        self.stop, self.events = FastStop(), []
        self.engine = Engine(self.root, DEFAULTS.copy(), self.stop, self.emit)
        self.engine.probe = FakeProbe(True)
        self.engine.quality = None
        self.engine.scout_factory = StubScout
        self.monitor = Event()
        self.choice = inspect_pair(self.engine, self.native)[1][1]
        stack = ExitStack()
        self.addCleanup(stack.close)
        for name, value in (('priority.is_admin', True), ('priority.InstanceLock', nullcontext()),
                            ('priority.Native', nullcontext(self.native)),
                            ('engine.Native', nullcontext(self.native)), ('controller.is_admin', True)):
            stack.enter_context(patch(name, return_value=value))

    def emit(self, key, value):
        self.events.append((key,value))
        if key == 'preferred':
            self.assertEqual(self.native.best_interface(), 13)
            self.assertEqual(self.native.metrics[13, 23]['metric'], 10)
            self.assertTrue(self.journal.exists())
            if not self.monitor.is_set():
                self.stop.set()
        if key == 'status' and '联网正常' in value:
            self.stop.set()

    def execute(self):
        return run_preferred(self.engine, self.choice, self.monitor)

    def assert_clean(self):
        self.assertEqual(self.native.metrics, self.native.original)
        self.assertFalse(self.journal.exists())
        self.assertFalse(any(op[0] in ('connect','disconnect','radio','scan') for op in self.native.operations))

    def test_idle_switch_verifies_and_restores_both_families(self):
        self.assertTrue(self.execute())
        self.assertIn(('preferred', self.choice), self.events)
        self.assertEqual(self.engine.config['primary_interface'], 'WLAN')
        self.assertEqual(self.engine.config['scout_interface'], 'WLAN 2')
        self.assertEqual(self.engine.config['hotspot_interface'], 'WLAN')
        self.assert_clean()

    def test_picker_actions_match_individual_card_state(self):
        current, other = inspect_pair(self.engine, self.native)[1]
        self.assertEqual([c.action(None, '') for c in (current,other)], ['select','select'])
        self.assertEqual(current.action(current,''), 'keep')
        self.assertEqual(other.action(current,''), 'select')
        self.assertEqual(other.action(current,'USB'), 'blocked')
        self.card.ipv4 = '169.254.0.2'
        self.assertEqual(inspect_pair(self.engine,self.native)[1][1].action(None,''), 'wait')
        self.card.state = 4
        self.assertEqual(inspect_pair(self.engine,self.native)[1][1].action(None,''), 'nearby')
        self.assertFalse(self.native.operations)

    def test_idle_switch_both_directions_preserves_original_journal(self):
        routes = []
        def emit(key, value):
            if key != 'preferred':
                return
            routes.append(self.native.best_interface())
            if len(routes) == 3:
                self.stop.set()
                return
            choices = inspect_pair(self.engine,self.native)[1]
            self.assertEqual([c.name for c in choices], ['WLAN 2','WLAN'])
            self.engine.control.priority_request = choices[0 if value.swapped else 1]
        self.engine.emit = emit
        self.assertTrue(self.execute())
        self.assertEqual(routes,[13,7,13])
        self.assertEqual(len(self.native.operations),16)
        self.assert_clean()

    def test_running_switch_in_both_directions_without_explicit_restore(self):
        routes = []
        def emit(key, value):
            if key != 'status' or '联网正常' not in value:
                return
            routes.append((self.native.best_interface(),self.engine.config['primary_interface']))
            if len(routes) == 3:
                self.stop.set()
                return
            options = inspect_pair(self.engine,self.native)[1]
            self.engine.control.priority_request = options[1 if len(routes) == 1 else 0]
        self.engine.emit = emit
        self.engine.config['healthy_interval_seconds'] = 0
        self.engine.run_monitor()
        self.assertEqual(routes, [(7,'WLAN 2'),(13,'WLAN'),(7,'WLAN 2')])
        self.assertEqual(len(self.native.operations),16)
        self.assert_clean()

    def test_handoff_keeps_original_journal_and_swapped_roles(self):
        self.monitor.set()
        self.assertTrue(self.execute())
        self.assertIn(('status','监控中 · 主用 WLAN 联网正常'), self.events)
        self.assertEqual(len(self.native.operations), 8)
        self.assert_clean()

    def test_missing_card_disables_picker(self):
        self.native.items.pop()
        self.assertFalse(inspect_pair(self.engine, self.native)[1])
        with self.assertRaises(RuntimeError):
            self.execute()
        self.assertFalse(self.native.operations)

    def test_unusable_ip(self):
        for ip in ('', '0.0.0.0', '127.0.0.1', 'invalid', '169.254.1.22'):
            self.card.ipv4 = ip
            self.assertFalse(usable(self.card))
            self.assertTrue(inspect_pair(self.engine, self.native)[1][1].blocked)

    def test_changed_ssid_rejected(self):
        self.card.ssid = 'Someone else'
        with self.assertRaisesRegex(RuntimeError, '已变化'):
            self.execute()
        self.assertFalse(self.native.operations)

    def test_different_adapter_after_dhcp_rejected(self):
        self.native.items[0].index = 42
        self.native.best_interface = lambda: 13
        with self.assertRaisesRegex(RuntimeError, '已变化'):
            self.execute()
        self.assertFalse(self.native.operations)

    def test_usb_during_probe_never_writes(self):
        def connect_usb(*args):
            self.native.phone_usb = lambda: '以太网 3'
            return ProbeResult(True, 'ok')
        self.engine.probe.check = connect_usb
        with self.assertRaisesRegex(RuntimeError, 'USB'):
            self.execute()
        self.assertFalse(self.native.operations)

    def test_protected_hotspot_blocks(self):
        self.native.items[0].ssid = DEFAULTS['protected_hotspot_ssids'][0]
        with self.assertRaisesRegex(RuntimeError, '热点'):
            self.execute()
        self.assertFalse(self.native.operations)

    def test_external_default_blocks_before_write(self):
        self.native.best_interface = lambda: 55
        self.native.interface_details = lambda _: None
        with self.assertRaisesRegex(RuntimeError, '隧道'):
            self.execute()
        self.assertFalse(self.native.operations)

    def test_precheck_failure_no_writes(self):
        self.engine.probe.check = lambda *_: ProbeResult(False, 'offline')
        with self.assertRaisesRegex(RuntimeError, '联网验证失败'):
            self.execute()
        self.assertFalse(self.native.operations)

    def test_priority_pinned_elsewhere_rolls_back(self):
        self.native.best_interface = lambda: 7
        with self.assertRaisesRegex(RuntimeError, '未选用'):
            self.execute()
        self.assert_clean()

    def test_failure_after_partial_change_rolls_back(self):
        orig = self.native.set_metric
        def write(index, family, value, automatic=False):
            if index == 13 and family == 23 and value == 10:
                raise OSError('simulated write failure')
            orig(index, family, value, automatic)
        self.native.set_metric = write
        with self.assertRaises(OSError):
            self.execute()
        self.assert_clean()

    def test_postcheck_failure_rolls_back(self):
        self.engine.probe.check = Mock(side_effect=[ProbeResult(True,'ok'), ProbeResult(False,'failure')])
        with self.assertRaisesRegex(RuntimeError, '切换后'):
            self.execute()
        self.assertNotIn(('preferred', self.choice), self.events)
        self.assert_clean()

    def test_retains_existing_journal(self):
        self.journal.parent.mkdir()
        self.journal.write_text('do not overwrite')
        with self.assertRaisesRegex(RuntimeError, '未还原'):
            self.execute()
        self.assertEqual(self.journal.read_text(), 'do not overwrite')
        self.assertFalse(self.native.operations)

    def test_cancel_during_writes_rolls_back(self):
        write = self.native.set_metric
        def after_write(*args):
            write(*args)
            self.stop.set()
        self.native.set_metric = after_write
        with self.assertRaisesRegex(RuntimeError, '取消'):
            self.execute()
        self.assert_clean()

    def test_admin_required(self):
        with patch('priority.is_admin',return_value=False), self.assertRaisesRegex(RuntimeError,'管理员'):
            self.execute()
        self.assertFalse(self.native.operations)

    def run_monitored_switch(self, fail=False):
        records = []
        def emit(key, value):
            self.events.append((key, value))
            if key == 'status' and '联网正常' in value:
                records.append((self.native.best_interface(), len(self.native.operations)))
                if len(records) == 1:
                    self.engine.control.priority_request = self.choice
                elif len(records) == 2 and fail:
                    self.engine.control.priority_request = inspect_pair(self.engine, self.native)[1][0]
                    self.engine.probe.check = lambda a, stop: ProbeResult(a.index == 13, 'normal')
                else:
                    self.stop.set()
        self.engine.emit = emit
        self.engine.config['healthy_interval_seconds'] = 0
        self.engine.run_monitor()
        self.assert_clean()
        return records

    def test_switch_while_running_no_intermediate_restore(self):
        self.assertEqual(self.run_monitored_switch(), [(7,4), (13,8)])
        self.assertEqual(len(self.native.operations), 12)

    def test_failed_second_switch_preserves_verified_card(self):
        self.assertEqual(self.run_monitored_switch(True), [(7,4), (13,8), (13,8)])
        self.assertEqual(len(self.native.operations), 12)
        self.assertTrue(any(key=='priority_error' for key,_ in self.events))

    def test_usb_wait_interrupts_active_verified_choice(self):
        def emit(key, value):
            if key == 'preferred':
                self.native.phone_usb = lambda: '以太网 3'
            if key == 'usb_pause' and value:
                self.assert_clean()
                self.stop.set()
        self.engine.emit = emit
        self.monitor.set()
        self.execute()
        self.assert_clean()
