"""Exercise restart coordination without operating a device or starting Windows networking."""
import queue
import threading
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch, call

from adapter_tools import AdapterTools, Restart, check_channel, restart_and_check
from link_watch import join, link_timeout
from traffic_meter import TrafficMeter
from winwifi import NetworkUnavailable


def sample_app():
    app = AdapterTools()
    app.init_adapter_tools()
    app.last_adapters = [dict(name='WLAN 2',guid='a',state=4,ssid='')]
    app.adapter_names = {'a':'WLAN 2'}
    app.adapter_devices = {'a':'usb-fixture'}
    app.stop = threading.Event()
    app.admin = True
    app.cfg = {'protected_hotspot_ssids':[],'scout_interface':'WLAN'}
    app.preferred = None
    app.task_kind = 'monitor'
    app.control = NS(hotspot_active=False)
    app.headless = app.scanning = app.startup_pending = app.preference_pending = False
    app.usb_pause = app.hotspot_active = app.closing = False
    app.device_wait = app.radio_panel = app.survey = None
    app.inventory_revision = 2
    app.state_path = Mock()
    app.state_path.exists.return_value = False
    app.busy = Mock(return_value=True)
    app.request_stop = Mock(side_effect=app.stop.set)
    app.update_buttons = Mock()
    app.begin = Mock()
    app.dismiss_connection = Mock()
    app.log = Mock()
    app.status_text = Mock()
    app.refresh_networks = Mock()
    app.events = queue.Queue()
    app.tray = None
    app.host = object()
    return app


class LinkTests(TestCase):
    def test_no_dhcp_error_as_failed_association(self):
        native, emit = Mock(), Mock()
        native.adapters.return_value = [NS(guid='a',state=1,ssid='sample')]
        self.assertIn('IPv4',str(link_timeout(native,'a','sample',emit)))
        emit.assert_not_called()
        native.adapters.return_value = [NS(guid='a',state=4)]
        self.assertIn('未能建立',str(link_timeout(native,'a','sample',emit)))
        emit.assert_called_once_with('link_failed','a')

    def test_unavailable_and_transient_error_but_not_password_validation(self):
        native, emit = Mock(), Mock()
        native.connect_open.side_effect = [NetworkUnavailable(),OSError(),ValueError()]
        for exc in (NetworkUnavailable,OSError,ValueError):
            with self.assertRaises(exc):
                join(native,'a','sample',emit)
        self.assertEqual(emit.call_args_list,[call('link_failed','a')]*2)

    def test_stuck_channel_reproduction_and_cancel_after_real_connection(self):
        app=sample_app()
        health=app.channel_health
        native, cancel = Mock(), Mock()
        native.phone_usb.return_value=''
        native.adapters.return_value=[NS(guid='a',state=4,ssid='')]
        cancel.is_set.return_value=cancel.wait.return_value=False
        native.radio_snapshot.side_effect=[[(str(i),-65,5220,t) for i in range(12)] for t in (1,2,3)]
        with patch('channel_health.monotonic',side_effect=[10,11,16,21,26]):
            self.assertFalse(health.failed('a'))
            self.assertTrue(health.failed('a'))
            self.assertEqual(check_channel(native,'a',app.cfg,health,cancel),44)
        self.assertEqual(native.scan.call_args_list,[call('a')]*3)
        native.adapters.return_value=[NS(guid='a',state=1,ssid='sample')]
        self.assertIsNone(check_channel(native,'a',app.cfg,health,cancel))
        self.assertEqual(native.scan.call_count,3)
        native.connect_open.assert_not_called()

    def test_monitor_usb_pause_or_invalidation_never_starts_a_scan(self):
        app=sample_app()
        app.usb_pause='USB'
        with patch('adapter_tools.threading.Thread') as thread:
            for _ in range(3):
                app.failed_link('a')
            thread.assert_not_called()
        token=threading.Event()
        app.channel_checks['a']=token
        app.channel_warnings['a']=44
        app.sync_channel_state([dict(guid='a',state=1)])
        self.assertTrue(token.is_set())
        app.channel_result('a',token,44)
        self.assertFalse(app.channel_warnings)
        app.sync_channel_state([])
        self.assertFalse(app.adapter_devices)

    def test_alert_is_not_restart_and_dismiss_is_scoped(self):
        app=sample_app()
        token=app.channel_checks['a']=threading.Event()
        app.channel_health.suspect=Mock(return_value=44)
        app.channel_result('a',token,44)
        self.assertEqual(app.channel_warnings,{'a':44})
        app.request_stop.assert_not_called()
        app.ignore_channel('a')
        self.assertFalse(app.channel_warnings)
        self.assertFalse(app.channel_health.failed('a'))
        self.assertFalse(app.channel_health.failed('a'))


class RestartTests(TestCase):
    def test_validate_before_disrupting_live_task(self):
        app=sample_app()
        for state in (1,3,5,7):
            app.last_adapters[0]['state']=state
            with self.assertRaises(RuntimeError):
                app.request_restart('a')
        app.last_adapters[0]['state']=4
        for field in ('hotspot_active','preference_pending','scanning','headless','survey','closing'):
            setattr(app,field,True)
            with self.assertRaises(RuntimeError):
                app.request_restart('a')
            setattr(app,field,False)
        with self.assertRaises(RuntimeError):
            app.request_restart('missing')
        app.request_stop.assert_not_called()

    def test_restart_after_release_and_exactly_one_resume(self):
        app=sample_app()
        app.preferred=NS(swapped=True)
        with patch('adapter_tools.restart_and_check',return_value='已复查') as operation:
            app.request_restart('a')
            target=app.restarting
            app.request_stop.assert_called_once()
            operation.assert_not_called()
            with self.assertRaises(RuntimeError):
                app.request_restart('a')
            app.launch_restart()
            app.worker.join(2)
            operation.assert_called_once_with(target,app.stop)
            event, args=app.events.get_nowait()
            self.assertEqual(event,'restart_done')
            app.finish_restart(*args)
            app.finish_restart(*args)
            app.begin.assert_called_once_with('monitor',resume_survey=target)
            self.assertIs(target.temporary_primary,app.preferred)
            self.assertIsNone(app.restarting)

    def test_no_monitor_on_idle_restart_or_after_cancel(self):
        for resume in ('','monitor'):
            app=sample_app()
            target=app.restarting=Restart('a','device','WLAN 2',resume,None,{})
            if resume: app.stop.set()
            app.finish_restart(target,'done')
            app.begin.assert_not_called()
            app.refresh_networks.assert_called_once_with(False,quiet=True)

    @patch('adapter_tools.Native')
    @patch('adapter_tools.InstanceLock')
    @patch('adapter_tools.restart_adapter')
    def test_restart_only_named_card_and_check_channels(self,restart,lock,native_cls):
        app=sample_app()
        app.request_restart('a')
        restart.return_value='已重启。'
        native=native_cls.return_value.__enter__.return_value
        native.adapters.return_value=[NS(guid='a',state=4)]
        native.radio_snapshot.return_value=[('x',-65,5180,1),('y',-65,5220,2)]
        stop=Mock()
        stop.is_set.return_value=stop.wait.return_value=False
        with patch('adapter_tools.identity',return_value='usb-fixture'):
            self.assertIn('2 个信道',restart_and_check(app.restarting,stop))
        restart.assert_called_once_with('a','usb-fixture')
        native.scan.assert_called_once_with('a')
        native.connect_open.assert_not_called()


class TrafficTests(TestCase):
    def test_previous_baseline_never_spans_a_source_change(self):
        source=Mock(kind='有线')
        counters=Mock(previous={})
        def read(index):
            old=counters.previous.get(index)
            counters.previous[index]=True
            return (123,45) if old else None
        counters.sample.side_effect=read
        source.current.side_effect=[(7,'WLAN'),(7,'WLAN'),(21,'有线'),(7,'WLAN'),None,(7,'WLAN')]
        meter=TrafficMeter(source,counters)
        self.assertEqual([meter.read()[2] for _ in range(6)], [None,(123,45),None,None,None,None])
        self.assertEqual(counters.sample.call_count,5)
