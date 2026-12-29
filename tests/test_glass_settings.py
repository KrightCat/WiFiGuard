"""Exercise the glass settings bridge with an isolated configuration and no live tasks."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from engine import DEFAULTS, load_config
from glass_settings import EDITABLE, dispatch, handle
from settings_ui import LABELS, SettingsView
from startup import read_preferences


class Text:
    def set(self, value):
        self.value = value

    def get(self):
        return self.value


class GlassSettingsTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        (self.base / 'runtime').mkdir()
        self.path = self.base / 'config.json'
        self.path.write_text('{"healthy_interval_seconds": 4,"primary_interface":"WLAN 2","scout_interface":"WLAN"}', encoding='utf-8')
        self.original = json.loads(self.path.read_text())
        self.app = SimpleNamespace(
            base=self.base, cfg=load_config(self.path), preferences={'last_mode':'quick', 'appearance':{'dark':True}},
            admin=True, headless=True, scanning=False, busy=Mock(return_value=False),
            role_primary_text=Text(), role_scout_text=Text(), roles_text=Text(), status_text=Text(),
            adapter_names={'a':'WLAN 2','b':'WLAN'}, last_adapters=[], apply_adapters=Mock(),
            render_results=Mock(), render_networks=Mock(), log=Mock())
        self.app.save_preferences = lambda: SettingsView.save_preferences(self.app)
        self.schedule = self.enterContext(patch('glass_settings.startup_task', return_value=False))
        self.initial = handle(self.app, 'settings', {'request':5})
        self.assertTrue(self.initial['ok'])

    def test_read_only_complete_editor(self):
        self.assertEqual(self.initial['request'], 5)
        self.assertEqual(self.initial['config'].keys(), LABELS.keys())
        self.assertEqual(EDITABLE, DEFAULTS.keys())
        source = (Path(__file__).parents[1] / 'glass' / 'settings.js').read_text(encoding='utf-8')
        for key in EDITABLE:
            self.assertIn("'" + key + "'", source)
        self.assertEqual(self.initial['adapters'], ['WLAN 2','WLAN'])
        self.assertEqual(self.initial['config']['healthy_interval_seconds'], 4)
        self.assertEqual(list((self.base / 'runtime').iterdir()), [])
        self.schedule.assert_not_called()

    def test_headless_never_touches_windows_startup(self):
        result = handle(self.app, 'saveSettings', dict(startup=True,request=6,preferences={
            'auto_monitor':True,'silent_at_logon':False,'usb_rescan':False,'close_action':'exit'}))
        self.assertTrue(result['saved'])
        self.assertTrue(handle(self.app, 'settings', {})['startup'])
        self.schedule.assert_not_called()
        saved = read_preferences(self.base)
        self.assertEqual(saved['last_mode'], 'quick')
        self.assertTrue(saved['auto_monitor'])
        self.assertEqual(saved['appearance'], {'dark':True})
        self.assertFalse(saved['silent_at_logon'])
        self.assertFalse(saved['usb_rescan'])
        self.assertEqual(saved['close_action'],'exit')
        self.assertEqual(json.loads(self.path.read_text()), self.original)

    def test_apply_config_refreshes_roles_and_settings(self):
        config = dict(self.initial['config'], primary_interface='WLAN',scout_interface='WLAN 2',
                      healthy_interval_seconds=.5,manual_download_enabled=0,
                      protected_hotspot_ssids=['热点 A','Phone, Hotspot','<script>'])
        result = handle(self.app, 'saveSettings', {'config':config})
        self.assertTrue(result['ok'], result)
        self.assertEqual(self.app.cfg, load_config(self.path))
        self.assertEqual(handle(self.app, 'settings', {})['config'], config)
        self.assertEqual(self.app.primary_name, 'WLAN')
        self.assertEqual(self.app.scout_name, 'WLAN 2')
        self.app.apply_adapters.assert_called_once()
        self.app.render_results.assert_called_once()

    def test_reject_partial_changes_before_writes(self):
        self.app.headless=False
        for data in [
                {'config':{'healthy_interval_seconds':-1}},
                {'config':{'minimum_signal_percent':False}},
                {'config':{'primary_interface':'WLAN'}},
                {'config':{'manual_download_enabled':True}},
                {'config':{'ssid_pattern':'.*'}},
                {'config':{'other':None}},
                {'config':{'protected_hotspot_ssids':['热'*11]}},
                {'preferences':{'auto_monitor':'false'}},
                {'preferences':{'last_mode':'bad'}},
                {'preferences':{'close_action':'unknown'}}]:
            with self.subTest(data=data):
                result = handle(self.app,'saveSettings',dict(data,startup=True))
                self.assertFalse(result['ok'])
                self.assertEqual(json.loads(self.path.read_text()),self.original)
                self.assertEqual(list((self.base / 'runtime').iterdir()),[])
        self.schedule.assert_not_called()

    def test_busy_allows_preferences_preserves_temporary_role(self):
        self.app.busy.return_value=True
        self.app.cfg = dict(self.app.cfg, primary_interface='WLAN',scout_interface='WLAN 2')
        self.assertFalse(handle(self.app,'saveSettings',dict(config={'failure_threshold':5}))['ok'])
        reply = handle(self.app,'saveSettings',dict(config=self.initial['config'],
                                                    preferences={'close_action':'tray'}))
        self.assertTrue(reply['ok'])
        self.assertEqual(self.app.cfg['primary_interface'],'WLAN')
        self.assertEqual(self.app.preferences['close_action'],'tray')
        self.assertEqual(load_config(self.path)['primary_interface'],'WLAN 2')

    def test_unreadable_task_does_not_change_startup(self):
        self.app.headless=False
        self.schedule.side_effect=RuntimeError('unavailable')
        self.assertIsNone(handle(self.app,'settings',{})['startup'])
        self.assertTrue(handle(self.app,'saveSettings',dict(startup=None,preferences={'auto_monitor':True}))['ok'])
        self.assertFalse(handle(self.app,'saveSettings',dict(startup=True))['ok'])
        self.schedule.assert_called_once_with(self.base,None)

    def test_login_change_requires_admin(self):
        self.app.admin=False
        self.assertFalse(handle(self.app, 'saveSettings',dict(startup=True))['ok'])
        self.schedule.assert_not_called()

    def test_failed_write_undoes_login_change(self):
        self.app.headless=False
        self.schedule.side_effect=[True, False]
        self.app.save_preferences = Mock(side_effect=OSError('read only'))
        result = handle(self.app, 'saveSettings',
                        dict(startup=True,config={'failure_threshold':5},preferences={'usb_rescan':False}))
        self.assertFalse(result['ok'])
        self.assertEqual(self.schedule.call_args_list, [((self.base, True),),((self.base,False),)])
        self.assertNotIn('usb_rescan',self.app.preferences)
        self.assertEqual(load_config(self.path)['failure_threshold'],3)
        self.assertEqual(list((self.base / 'runtime').iterdir()),[])

    def test_task_lookup_and_delivery_run_on_separate_threads(self):
        self.app.headless=False
        thread = threading.get_ident()
        workers, delivered, pending = [], [], []
        def task(*args):
            workers.append(threading.get_ident())
            return True
        self.schedule.side_effect = task
        self.app.root = SimpleNamespace(after=lambda delay, fn:pending.append(fn))
        dispatch(self.app,'settings',{},lambda msg:delivered.append((threading.get_ident(),msg)))
        deadline = time.monotonic()+3
        while pending and time.monotonic() < deadline:
            time.sleep(.01)
            pending.pop(0)()
        self.assertTrue(workers and workers[0] != thread)
        self.assertEqual(delivered[0][0],thread)
        self.assertTrue(delivered[0][1]['startup'])
