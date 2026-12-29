"""The tray never calls Tk or a network API in these tests."""
from types import SimpleNamespace as NS
from threading import Event
from unittest import TestCase

from tray_model import can_execute, snapshot


def ui(**changes):
    app = NS(task_kind='', worker=None, stop=Event(), closing=False,
             startup_pending=False, survey=None, preferred=None, preference_pending=False,
             radio_panel=None, proposal=None, scanning=False, usb_pause='', hotspot_active=False,
             device_wait='', admin=True, selected=set(), mode_var=NS(get=lambda: 'stable'),
             primary_name='WLAN 2', primary_index=2, primary_ssid='Lab-329-AP',
             traffic_name='WLAN 2', traffic_kind='Wi-Fi',
             main_panel=NS(level=72), traffic_chart=NS(samples=[(120, 30), None, (0, 0)]),
             buttons={key: NS(enabled=True, text='开始监控')
                      for key in ('monitor', 'review', 'compare', 'survey', 'check')})
    app.busy = lambda: app.worker is not None
    vars(app).update(changes)
    return app


class TrayModelTests(TestCase):
    def assert_toggle(self, app, expected):
        self.assertEqual(snapshot(app)['toggle'], expected)
        for command in ('start', 'cancel', 'stop'):
            self.assertEqual(can_execute(app, command), command == expected)

    def test_stop_has_only_one_valid_transition(self):
        app = ui()
        self.assert_toggle(app, 'start')
        app.worker, app.task_kind = object(), 'monitor'
        self.assert_toggle(app, 'stop')
        app.stop.set()
        self.assert_toggle(app, '')
        self.assertEqual(snapshot(app)['status'], '正在停止')
        self.assertFalse(can_execute(app, 'assess'))
        # "done" clears the worker, but not task_kind or the stop event.
        app.worker = None
        self.assert_toggle(app, 'start')
        self.assertEqual(snapshot(app)['label'], '开始监控')
        self.assertFalse(can_execute(app, 'stop'))

    def test_cancelling_pending_start_cannot_stop_a_new_worker(self):
        app = ui(startup_pending=True, scanning=True)
        self.assert_toggle(app, 'cancel')
        app.worker, app.task_kind = object(), 'monitor'
        self.assert_toggle(app, 'stop')
        self.assertFalse(can_execute(app, 'cancel'))

    def test_paused_monitor_can_be_stopped_but_cannot_assess(self):
        for field in ('usb_pause', 'hotspot_active', 'device_wait', 'game_pause'):
            with self.subTest(field=field):
                app = ui(worker=object(), task_kind='monitor', **{field: True})
                self.assert_toggle(app, 'stop')
                self.assertEqual(snapshot(app)['tone'], 'wait')
                self.assertFalse(can_execute(app, 'assess'))

    def test_non_monitor_jobs_are_never_stopped(self):
        for task in ('survey', 'restore', 'priority', 'check', 'connect', 'unknown'):
            app = ui(worker=object(), task_kind=task)
            self.assert_toggle(app, '')
            self.assertFalse(can_execute(app, 'assess'))
            for action in ('show', 'logs', 'settings', 'exit'):
                self.assertTrue(can_execute(app, action))

    def test_transitions_and_restored_monitor(self):
        for fields in (dict(survey=NS(finished=False)), dict(_connection_wait=True),
                       dict(preference_pending=True)):
            self.assert_toggle(ui(**fields), '')
        app = ui(survey=NS(finished=True), worker=object(), task_kind='monitor')
        self.assert_toggle(app, 'stop')
        self.assertFalse(can_execute(app, 'assess'))

    def test_pinned_primary_can_start_monitoring(self):
        app = ui(worker=object(), task_kind='priority', preferred=object())
        self.assert_toggle(app, 'start')
        self.assertEqual(snapshot(app)['status'], '主卡已指定')
        app.preference_pending = True
        self.assert_toggle(app, '')

    def test_start_requirements_and_mode_names(self):
        app = ui(admin=False)
        self.assert_toggle(app, '')
        self.assertIn('管理员', snapshot(app)['disabledReason'])
        app.admin = True
        app.mode_var.get = lambda: 'fast'
        self.assertEqual(snapshot(app)['mode'], '手动模式')
        self.assert_toggle(app, '')
        app.selected.add('Lab-329-AP')
        self.assert_toggle(app, 'start')
        app.mode_var.get = lambda: 'quick'
        app.selected.clear()
        app.buttons['monitor'].text = '恢复并开始'
        self.assertEqual(snapshot(app)['mode'], '快速模式')
        self.assertEqual(snapshot(app)['label'], '恢复并开始')
        self.assert_toggle(app, 'start')

    def test_no_automatic_assessment_when_all_options_disabled(self):
        app = ui()
        self.assertTrue(can_execute(app, 'assess'))
        for key in ('review', 'survey', 'check'):
            app.buttons[key].enabled = False
        self.assertFalse(can_execute(app, 'assess'))
        self.assertFalse(snapshot(app)['canAssess'])

    def test_unknown_commands_and_exit_lifecycle(self):
        app = ui()
        for invalid in (None, '', 'monitor', {}, 'switch'):
            self.assertFalse(can_execute(app, invalid))
        app.closing = True
        self.assert_toggle(app, '')
        for action in ('show', 'logs', 'settings', 'exit', 'assess'):
            self.assertFalse(can_execute(app, action))

    def test_primary_and_counter_samples_follow_gui(self):
        app = ui()
        data = snapshot(app)
        self.assertEqual((data['adapter'], data['ssid'], data['signal']),
                         ('WLAN 2', 'Lab-329-AP', 72))
        self.assertEqual(data['samples'], [[120, 30], None, [0, 0]])
        app.primary_index = None
        app.traffic_name = ''
        data = snapshot(app)
        self.assertEqual((data['ssid'], data['signal'], data['samples']), ('', None, []))
        self.assertEqual((data['trafficName'], data['trafficKind']), ('', ''))

    def test_usb_samples_available_while_wifi_disconnected_and_paused(self):
        app = ui(primary_index=None, primary_ssid='', worker=object(), task_kind='monitor',
                 usb_pause='手机 USB 共享', traffic_name='以太网 3', traffic_kind='USB 共享')
        data = snapshot(app)
        self.assertEqual((data['ssid'], data['signal'], data['status']), ('', None, '监控已暂停'))
        self.assertEqual((data['trafficName'], data['trafficKind']), ('以太网 3', 'USB 共享'))
        self.assertEqual(data['samples'], [[120, 30], None, [0, 0]])
        self.assertTrue(can_execute(app, 'stop'))
        self.assertFalse(can_execute(app, 'assess'))

    def test_wired_rates_are_separate_from_connected_wifi(self):
        app = ui(traffic_name='网线', traffic_kind='有线')
        data = snapshot(app)
        self.assertEqual((data['ssid'], data['signal']), ('Lab-329-AP', 72))
        self.assertEqual((data['trafficName'], data['trafficKind']), ('网线', '有线'))
        self.assertEqual(data['samples'][-1], [0, 0])
        app.traffic_name = ''
        self.assertEqual(snapshot(app)['samples'], [])
