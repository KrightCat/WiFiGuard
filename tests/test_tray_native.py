"""Exercise the tray protocol without registering a window or touching Explorer."""
import unittest
from unittest.mock import Mock, patch

import tray


class NativeTrayTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        with patch.object(tray.threading, 'Thread'):
            self.icon = tray.Tray(self.events.append)
        self.state = dict(epoch=7, status='监控中', mode='自动模式', adapter='WLAN 2',
                          ssid='Lab-422-AP', toggle='stop', label='停止监控', canAssess=True)
        self.icon.update(self.state)

    def test_safe_tooltip_and_immutable_snapshot(self):
        dirty = '&A\nB\u202eC\x00D' + '📶' * 75
        self.state.update(ssid=dirty, mode=dirty, adapter=dirty, status=dirty)
        self.icon.update(self.state)
        self.state.update(epoch=33, ssid='other')
        data = tray.NotifyData(tip=self.icon._state.tip)
        self.assertEqual(self.icon._state.epoch, 7)
        self.assertLessEqual(len(data.tip.encode('utf-16-le')), 254)
        self.assertEqual(len(data.tip.splitlines()), 3)
        self.assertIn('&A B C D', data.tip)
        self.assertNotIn('other', data.tip)

    def test_commands_are_state_dependent_and_debounced(self):
        old = self.icon._state
        self.icon._selected(old, 'stop')
        self.icon._selected(old, 'stop')
        self.icon.update(dict(self.state, epoch=8, label='正在停止…', toggle='', canAssess=False))
        self.icon._selected(old, 'stop')
        self.icon._selected(old, 'assess')
        self.assertIn(('', '正在停止…'), self.icon._state.rows())
        self.assertIn(('', '网络评测'), self.icon._state.rows())
        self.icon.update(dict(self.state, epoch=9, label='开始监控', toggle='start'))
        self.assertIn(('start', '开始监控'), self.icon._state.rows())
        self.icon._selected(self.icon._state, 'stop')
        self.assertEqual(self.events, [('command', 'stop', 7)])

    def _run(self, exercise):
        api = Mock()
        api.RegisterWindowMessageW.return_value = 0xc001
        api.CreateWindowExW.return_value = 51
        api.GetModuleHandleW.return_value = 52
        api.CreatePopupMenu.return_value = 53
        api.DefWindowProcW.return_value = 0
        api.Shell_NotifyIconW.return_value = True
        # Simulate one turn of the worker's message pump, after initialization.
        def pump(*args):
            exercise(api, self.icon.proc)
            return 0
        api.GetMessageW.side_effect = pump
        with patch.object(tray.C, 'WinDLL', return_value=api), patch.object(tray, 'load_tray_icon', return_value=54):
            self.icon._run()
        api.GetMessageW.assert_called_once()
        self.assertFalse(any(str(e).startswith('tray-error:') for e in self.events), self.events)
        self.assertFalse(self.icon.ready.is_set())

    def test_popup_coordinates_fallback_and_double_click(self):
        def exercise(api, proc):
            def cursor(position):
                position._obj.x, position._obj.y = -100, 900
                return 1
            api.GetCursorPos.side_effect = cursor
            proc(51, tray.ICON_EVENT, 1, 0x203)
            proc(51, tray.ICON_EVENT, 1, 0x205)
            api.SetForegroundWindow.assert_called_once_with(51)
            api.TrackPopupMenu.assert_not_called()
            self.icon.fallback(-100, 900)
            self.icon.fallback(-100, 900)
            api.PostMessageW.assert_called_once_with(51, tray.SHOW_MENU, 0, 0)
            api.TrackPopupMenu.return_value = 5
            proc(51, tray.SHOW_MENU, 0, 0)
            self.assertEqual(api.TrackPopupMenu.call_args.args[2:4], (-100, 900))
            api.DestroyMenu.assert_called_once_with(53)
        self._run(exercise)
        self.assertEqual(self.events, ['show', ('popup', -100, 900), ('command', 'stop', 7)])

    def test_taskbar_recreation_retries_and_restores_current_tip(self):
        def exercise(api, proc):
            self.assertTrue(self.icon.ready.is_set())
            self.icon.update(dict(self.state, ssid='A&B'))
            proc(51, tray.UPDATE_TIP, 0, 0)
            self.assertIn('A&B', self.icon.data.tip)
            api.Shell_NotifyIconW.return_value = False
            proc(51, 0xc001, 0, 0)
            self.assertFalse(self.icon.ready.is_set())
            api.SetTimer.assert_called_once()
            api.Shell_NotifyIconW.return_value = True
            proc(51, 0x113, tray.TIMER_RESTORE, 0)
            self.assertTrue(self.icon.ready.is_set())
            self.assertEqual(api.Shell_NotifyIconW.call_args.args[0], 0)
            api.KillTimer.assert_called_with(51, tray.TIMER_RESTORE)
            self.assertIn('A&B', self.icon.data.tip)
        self._run(exercise)
