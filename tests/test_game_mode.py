"""Arena protection with simulated network adapters, timing and game state only."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock

import test_periodic
from engine import Engine
from test_modes import metric


class GameModeTests(TestCase):
    def setUp(self):
        test_periodic.PeriodicTests.setUp(self)
        self.worker.survey_review.assess = self.worker.manual.assess

    def test_game_blocks_every_mode_even_after_reconfiguration(self):
        self.control.protect_game(True)
        for mode, review in [('stable', False), ('quick', False), ('fast', False), ('stable', True)]:
            with self.subTest(mode=mode, review=review):
                self.control.configure(mode, ['Lab-401-AP'])
                self.control.request_compare(review_all=review)
                self.assertFalse(self.control.compare_requested)
                self.assertIsNone(self.worker.next_scope())
                # Also exercise the dispatch path with a current-generation scope.
                self.worker.compare(replace(self.control.snapshot(), review_all=review))
                self.assertEqual(self.native.operations, [])
        self.worker.cycle()
        self.assertEqual(self.native.operations, [])

    def test_game_start_during_join_stops_round_exit_starts_fresh(self):
        self.control.configure('quick', [])
        self.native.on_connect = lambda: self.control.protect_game(True)
        test_periodic.PeriodicTests.run_round(self)
        self.assertEqual([op for op in self.native.operations if op[0] == 'connect'],
                         [('connect', 'b', 'Lab-401-AP')])
        self.assertFalse(any(k in ('quality', 'automatic_switch') for k, _ in self.events))
        self.assertIsNone(self.control.take_approved())
        self.assertIsNone(self.worker.next_scope())
        self.native.on_connect = lambda: None
        self.native.operations.clear()
        self.control.protect_game(False)
        # The old round's deadline is still in the future.
        test_periodic.PeriodicTests.run_round(self)
        self.assertIn(('scan', 'b'), self.native.operations)
        self.assertIn(('connect', 'b', 'Lab-415-AP'), self.native.operations)
        self.assertIsNotNone(self.control.take_approved())

    def test_game_invalidates_pending_and_automatic_switches(self):
        args = ('Lab-401-AP', 'Lab-329-AP')
        row = metric(args[0]).row()
        proposal = self.control.propose(*args, self.control.snapshot().generation, row)
        self.control.protect_game(True)
        self.control.protect_game(False)
        self.assertFalse(self.control.answer(proposal.token, True))
        self.control.configure('quick', [])
        before = self.control.snapshot().generation
        self.assertIsNotNone(self.control.queue_automatic(*args, before, row))
        self.control.protect_game(True)
        self.control.protect_game(False)
        self.assertIsNone(self.control.take_approved())
        self.assertIsNone(self.control.queue_automatic(*args, before, row))

    def test_manual_outage_cannot_bypass_pause(self):
        self.native.items[0] = replace(self.native.items[0], state=4, ssid='', ipv4='')
        self.control.protect_game(True)
        engine = Engine(self.native.root, self.config, self.stop, self.worker.emit, self.control)
        engine.probe = self.worker.probe
        self.assertFalse(engine.recover_manual(self.native, *self.native.adapters(),
                                               self.worker.cache, Mock()))
        self.assertEqual(self.native.operations, [])

    def test_user_stop_during_game_prevents_resume(self):
        self.control.protect_game(True)
        self.worker.wake = self.control.wake

        def user_stop(*args, **kwargs):
            self.stop.set()
            self.control.protect_game(False)

        self.stop.wait = self.worker.wake.wait = Mock(side_effect=user_stop)
        self.worker.run()
        self.assertTrue(self.stop.is_set())
        self.assertEqual(self.native.operations, [])
