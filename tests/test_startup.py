import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from startup import read_preferences, startup_mode, task_command, task_name, startup_task
from gui import App
from test_engine import FakeNative, FastStop
from demo_fixture import TEST_CONFIG as DEFAULTS
from policy import ModeControl


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_preferences_default_off_and_corrupt_file_is_safe(self):
        self.assertEqual(read_preferences(self.root), {})
        (self.root/'runtime').mkdir()
        for text in ['[]', '{broken']:
            (self.root/'runtime'/'preferences.json').write_text(text, encoding='utf-8')
            self.assertEqual(read_preferences(self.root), {})
        self.assertEqual(startup_mode({}), 'stable')
        self.assertEqual(startup_mode({'last_mode': 'bad'}), 'stable')
        self.assertEqual(startup_mode({'last_mode': 'quick'}), 'quick')

    def test_encoded_payload_keeps_paths_as_data(self):
        root = self.root / "space ' 中文 $()`; path"
        command = task_command(root, 'enable')
        script = base64.b64decode(command[-1]).decode('utf-16-le')
        encoded = script.split("FromBase64String('")[1].split("')")[0]
        payload = json.loads(base64.b64decode(encoded))
        self.assertEqual(payload['root'], str(root.resolve()))
        self.assertNotIn(str(root.resolve()), script)
        self.assertIn('-AtLogOn -User $sid', script)
        self.assertIn('-LogonType Interactive -RunLevel Highest', script)
        self.assertIn('-MultipleInstances IgnoreNew', script)
        self.assertIn('-ExecutionTimeLimit ([TimeSpan]::Zero)', script)
        self.assertNotIn('Start-ScheduledTask', script)
        self.assertIn('Unregister-ScheduledTask', script)
        self.assertIn('Description -ne $marker', script)

    def test_distinct_installations_have_distinct_task_names(self):
        self.assertEqual(task_name(self.root), task_name(self.root))
        self.assertNotEqual(task_name(self.root), task_name(self.root/'other'))

    @patch('startup.subprocess.run')
    def test_status_does_not_write_task_and_enable_disable_are_explicit(self, run):
        run.return_value.returncode = 0
        for enabled, action in [(None, 'status'), (True, 'enable'), (False, 'disable')]:
            run.return_value.stdout = json.dumps({'enabled': enabled is True})
            self.assertEqual(startup_task(self.root, enabled), enabled is True)
            script = base64.b64decode(run.call_args.args[0][-1]).decode('utf-16-le')
            data = json.loads(base64.b64decode(script.split("FromBase64String('")[1].split("')")[0]))
            self.assertEqual(data['action'], action)

    @patch('startup.subprocess.run')
    def test_permission_failure_is_not_reported_as_off(self, run):
        run.return_value.returncode = 1
        run.return_value.stderr = 'Access denied'
        with self.assertRaisesRegex(RuntimeError, 'Access denied'):
            startup_task(self.root)

    def app(self):
        app = App.__new__(App)
        app.base, app.cfg, app.stop, app.control = self.root, DEFAULTS.copy(), FastStop(), ModeControl()
        app.headless, app.startup_pending, app.closing, app.admin, app.scanning = False, True, False, True, False
        app.worker, app.startup_timer, app.startup_attempts = None, None, 0
        app.root = Mock()
        app.mode_var = Mock(); app.mode_var.get.return_value = 'quick'
        app.selected = set()
        app.update_buttons, app.begin, app.log, app.status_text = Mock(), Mock(), Mock(), Mock()
        return app

    def test_auto_monitor_starts_once_after_adapters_ready(self):
        app = self.app()
        with patch('gui.Native') as native:
            native.return_value.__enter__.return_value = FakeNative(self.root)
            app.startup_monitor()
            app.startup_monitor()
        app.begin.assert_called_once_with('monitor')
        self.assertFalse(app.startup_pending)

    def test_disabled_headless_missing_admin_and_empty_manual_do_not_start(self):
        for change in ('disabled', 'headless', 'admin', 'manual'):
            app = self.app()
            if change == 'disabled': app.startup_pending = False
            if change == 'headless': app.headless = True
            if change == 'admin': app.admin = False
            if change == 'manual': app.mode_var.get.return_value = 'fast'
            app.startup_monitor()
            app.begin.assert_not_called()

    def test_wait_for_initial_scan_and_cancel_prevents_late_start(self):
        app = self.app()
        app.scanning = True
        app.root.after.return_value = 'timer1'
        app.startup_monitor()
        self.assertTrue(app.startup_pending)
        app.root.after.assert_called_once_with(2000, app.startup_monitor)
        app.cancel_startup_monitor()
        app.root.after_cancel.assert_called_once_with('timer1')
        app.scanning = False
        app.startup_monitor()
        app.begin.assert_not_called()

    def test_adapter_wait_is_delegated_to_worker_not_ui_timer(self):
        app = self.app()
        with patch('gui.Native', side_effect=AssertionError('UI thread must not query WLAN')):
            app.startup_monitor()
        self.assertFalse(app.startup_pending)
        app.root.after.assert_not_called()
        app.begin.assert_called_once_with('monitor')
