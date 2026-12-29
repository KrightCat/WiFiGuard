"""Game-protection lifecycle with an isolated engine and fake adapter endpoints."""
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from engine import Engine, MetricJournal
from demo_fixture import TEST_CONFIG as DEFAULTS
from game_watch import GameWatch, game_running
from policy import ModeControl
from test_adapter_tools import sample_app
from test_engine import FakeNative, FakeProbe, FastStop
from test_fixed import StubScout


class GameWatchTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.card = FakeNative(Path(root.name))
        self.control = ModeControl('fast', ['Lab-415-AP'])
        self.events = []
        self.stop = FastStop()
        self.watch = GameWatch(self.control, self.emit, self.stop)
        self.addCleanup(self.watch.close)
        self.engine = Engine(self.card.root, DEFAULTS.copy(), self.stop, self.emit, self.control)
        self.engine.scout_factory = StubScout
        self.engine.quality = None
        self.engine.probe = FakeProbe(True)
        self.enterContext(patch('engine.Native', side_effect=lambda: nullcontext(self.card)))
        self.enterContext(patch('controller.is_admin', return_value=True))

    def emit(self, key, value):
        self.events.append((key, value))
        if len(self.events) > 100:
            self.stop.set()
            self.fail('monitor did not exit')

    def test_only_exact_process_name_and_always_release_snapshot(self):
        for name, expected in [('Arena.EXE', 'Arena'), ('Rally.EXE', 'Rally'),
                               ('arena_helper.exe', ''), ('myarena.exe', ''),
                               ('rally_launcher.exe', ''), ('TCLS.exe', '')]:
            def first(handle, entry):
                entry._obj.name = name
                return True
            close = Mock()
            with patch('game_watch._process_api', return_value=(lambda *args: 42, first, lambda *args: False, close)), \
                    patch('game_watch.C.get_last_error', return_value=18):
                self.assertEqual(game_running(['Arena.exe','Rally.exe']), expected)
            close.assert_called_once_with(42)

    def test_rally_to_arena_handoff_stays_protected_and_preserves_generation(self):
        self.watch.poll(lambda: 'Rally')
        self.assertIs(self.control.game_active, True)
        self.assertEqual(self.control.game_name, 'Rally')
        generation = self.control.snapshot().generation
        self.watch.poll(lambda: 'Arena')
        self.assertIs(self.control.game_active, True)
        self.assertEqual(self.control.game_name, 'Arena')
        self.assertEqual(generation, self.control.snapshot().generation)
        self.assertIn(('game_name', 'Arena'), self.events)
        self.watch.poll(lambda: '')
        self.assertEqual(self.control.game_name, 'Arena')
        self.watch.poll(lambda: '')
        self.assertEqual(self.control.game_name, '')
        self.assertEqual([v for k, v in self.events if k == 'game_pause'], [True, False])

    def test_stopping_watcher_during_rally_clears_name_without_resuming(self):
        self.watch.poll(lambda: 'Rally')
        self.stop.set()
        self.watch.close()
        self.assertIs(self.control.game_active, False)
        self.assertEqual(self.control.game_name, '')
        self.assertFalse(any('已退出' in str(v) for _, v in self.events))

    def test_error_or_one_absent_read_does_not_trigger_exit(self):
        for state in [False, True, True, False, OSError('transient'), False, True, False]:
            self.watch.poll(Mock(side_effect=state) if isinstance(state, Exception) else lambda: state)
        self.assertTrue(self.control.game_active)
        self.watch.poll(lambda: False)
        self.assertFalse(self.control.game_active)
        self.assertEqual([v for k,v in self.events if k == 'game_pause'], [True, False])
        self.assertEqual(self.control.snapshot().selected, ('Lab-415-AP',))

    def test_start_monitor_in_game_with_hotspot_then_stop_without_changes(self):
        self.card.game_running = lambda: 'Arena'
        self.card.items[0].ssid = 'Demo-Phone'
        def emit(k, v):
            self.emit(k, v)
            if k == 'status' and 'Arena' in v:
                self.stop.set()
        self.engine.emit = emit
        self.engine.run_monitor()
        self.assertTrue(self.stop.is_set())
        self.assertEqual(self.card.operations, [])
        self.assertFalse(self.control.game_active)
        self.assertFalse(any('已退出' in str(msg) for _,msg in self.events))

    def test_game_defers_pending_priority_recovery(self):
        self.card.game_running = lambda: 'Arena'
        path = self.card.root / 'runtime' / 'metrics.json'
        MetricJournal(path, self.card, self.emit).save(self.card.adapters())
        before = path.read_bytes()
        self.engine.emit = lambda k,v: self.stop.set() if k == 'status' and 'Arena' in v else self.emit(k, v)
        self.engine.run_monitor()
        self.assertEqual(self.card.operations, [])
        self.assertEqual(path.read_bytes(), before)

    def test_usb_removal_does_not_end_game_protection(self):
        self.card.game_running = lambda: 'Arena'
        self.card.phone_usb = Mock(side_effect=['USB', '', '', '', ''])
        def emit(k, v):
            self.emit(k,v)
            if k == 'status' and 'Arena' in v:
                self.stop.set()
        self.engine.emit = emit
        self.engine.run_monitor()
        self.assertIn(('usb_pause',''), self.events)
        self.assertEqual(self.card.operations, [])

    def test_game_blocks_background_channel_recheck(self):
        app = sample_app()
        app.control = self.control
        self.control.protect_game(True)
        with patch('adapter_tools.threading.Thread') as thread:
            for _ in range(4):
                app.failed_link('a')
            thread.assert_not_called()

    def test_release_through_real_watcher_does_not_clear_hotspot_or_stop(self):
        running, resumed = Event(), Event()
        running.set()
        self.control.protect_hotspot(True)
        self.watch.emit = lambda k, v: resumed.set() if k == 'game_pause' and not v else self.emit(k,v)
        self.watch.interval = .01
        self.watch.start(running.is_set)
        self.assertTrue(self.control.game_active)
        running.clear()
        self.assertTrue(resumed.wait(2))
        self.assertFalse(self.control.game_active)
        self.assertTrue(self.control.hotspot_active)
        self.assertFalse(self.stop.is_set())
        self.watch.close()
        self.assertFalse(self.watch.thread.is_alive())
