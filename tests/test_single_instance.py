from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from single_instance import GuiInstance, activation_token
from gui import App
import main


class SingleInstanceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def test_two_processes_cannot_open_the_same_application(self):
        owner = GuiInstance(self.root)
        self.addCleanup(owner.close)
        self.assertTrue(owner.acquire())
        code = 'from single_instance import GuiInstance; import sys; x=GuiInstance(sys.argv[1]); print(int(x.acquire())); x.close()'
        command = [sys.executable, '-c', code, str(self.root)]
        result = subprocess.run(command, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '0')
        owner.close()
        result = subprocess.run(command, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
        self.assertEqual(result.stdout.strip(), '1')

    def test_request_show_activates_existing_window_without_starting_monitor(self):
        instance = GuiInstance(self.root)
        instance.request_show()
        app = App.__new__(App)
        app.base, app.root, app.closing, app.activation_request = self.root, Mock(), False, None
        app.headless, app.refresh_networks = False, Mock()
        app.begin = Mock()
        app.poll_activation()
        app.root.deiconify.assert_called_once()
        app.root.lift.assert_called_once()
        app.begin.assert_not_called()
        app.poll_activation()
        app.root.deiconify.assert_called_once()
        app.refresh_networks.assert_called_once_with(False, quiet=True)

    def test_duplicate_launch_returns_success_without_another_ui_or_uac(self):
        instance = Mock()
        instance.acquire.return_value = False
        with patch('main.GuiInstance', return_value=instance), patch('main.elevate') as elevate, patch('glass_app.Desktop') as app, patch.object(sys, 'argv', ['main.py']):
            self.assertEqual(main.main(), 0)
        instance.request_show.assert_called_once()
        app.assert_not_called()
        elevate.assert_not_called()
        instance.close.assert_called_once()

    def test_duplicate_silent_start_does_not_show_running_instance(self):
        with patch('main.ROOT', self.root), patch('main.GuiInstance') as instance, patch.object(sys,'argv',['main.py','--autostart']):
            instance.return_value.acquire.return_value = False
            self.assertEqual(main.main(), 0)
            instance.return_value.request_show.assert_not_called()

    def test_only_login_launch_uses_silent_preference(self):
        GuiInstance(self.root).request_show()
        for args, settings, hidden in [(['--autostart'],{},True),
                                      (['--autostart'],{'silent_at_logon':False},False),
                                      (['--autostart'],{'auto_monitor':True},True),
                                      ([],{'silent_at_logon':True},False)]:
            with patch('main.ROOT', self.root), patch('main.read_preferences',return_value=settings), patch('main.is_admin',return_value=True), patch('glass_app.Desktop') as app, patch.object(sys,'argv',['main.py',*args]):
                self.assertEqual(main.main(), 0)
                app.assert_called_once_with(silent=hidden,activation_request=activation_token(self.root))

    def test_silent_launch_ignores_old_request_then_honors_manual_launch(self):
        instance = GuiInstance(self.root)
        instance.request_show()
        app = App.__new__(App)
        app.base, app.root, app.closing, app.silent_start = self.root, Mock(), False, True
        app.headless, app.refresh_networks = False, Mock()
        app.activation_request = activation_token(self.root)
        app.poll_activation()
        app.root.deiconify.assert_not_called()
        app.refresh_networks.assert_not_called()
        (self.root/'runtime'/'show-window.request').write_text('123')
        app.poll_activation()
        app.refresh_networks.assert_called_once_with(False, quiet=True)
        app.root.deiconify.assert_called_once()
        self.assertFalse(app.silent_start)

    def test_silent_start_fallback_requires_missing_tray(self):
        app = App.__new__(App)
        app.root, app.tray, app.closing, app.silent_start, app.log = Mock(), Mock(), False, True, Mock()
        app.headless, app.refresh_networks = False, Mock()
        app.tray.ready.is_set.return_value = True
        app.check_startup_tray()
        app.root.deiconify.assert_not_called()
        app.tray.ready.is_set.return_value = False
        app.check_startup_tray()
        app.refresh_networks.assert_called_once_with(False, quiet=True)
        app.root.deiconify.assert_called_once()
        self.assertFalse(app.silent_start)

    def test_admin_restart_waits_for_old_ui_to_exit(self):
        instance = Mock()
        instance.acquire.return_value = True
        with patch('main.GuiInstance', return_value=instance), patch('main.is_admin', return_value=True), patch('glass_app.Desktop') as app, patch.object(sys, 'argv', ['main.py', '--wait-for-instance']):
            self.assertEqual(main.main(), 0)
        instance.acquire.assert_called_once_with(10)
        app.return_value.run.assert_called_once()
        instance.close.assert_called_once()
