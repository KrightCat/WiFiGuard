"""No system Wi-Fi API, HTTP traffic or game interaction."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from engine import Engine, MetricJournal
from demo_fixture import TEST_CONFIG as DEFAULTS
from game_recovery import GameRecovery
from probe import ProbeResult
from test_engine import FakeNative, FastStop

PHONE = 'Demo-Phone'
HOME, SECOND, THIRD = 'Lab-329-AP', 'Lab-415-AP', 'Lab-426-AP'


def row(ssid, signal=60, protected=False):
    return dict(ssid=ssid, signal=signal, connectable=True, open=not protected,
                profile=ssid if protected else '')


class RescueTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.events = []
        self.stop = FastStop()
        self.native = FakeNative(self.root)
        self.cfg = dict(DEFAULTS, protected_hotspot_ssids=[PHONE],
                        scan_wait_seconds=0, connect_timeout_seconds=.01)
        self.engine = Engine(self.root, self.cfg, self.stop, lambda k,v: self.events.append((k,v)))
        self.ctrl = self.engine.control
        self.ctrl.game_name = 'Rally'
        self.ctrl.protect_game(True)
        self.journal = MetricJournal(self.root/'runtime'/'metrics.json', self.native, self.engine.emit)
        self.primary, self.scout = self.native.items
        self.items = {'a':[row(HOME,99), row(THIRD,95), row(SECOND,34)],
                      'b':[row(PHONE,99,True),row('Guest-543',99),row('other',100)]}
        self.native.visible_networks = self.items.get
        self.unreachable = set()
        self.engine.probe = Mock()
        self.engine.probe.check.side_effect = lambda a,s:ProbeResult(a.ssid not in self.unreachable,'test')
        self.game = GameRecovery(self.engine,self.native,self.journal,*self.native.adapters())
        for i,ssid in enumerate([HOME,SECOND,THIRD]):
            self.engine.emit('quality',dict(ssid=ssid,score=99-10*i,online=True,measured_at=time.time()))

    def tick(self):
        self.game.tick(*self.native.adapters())

    def lost(self):
        self.primary.state,self.primary.ssid,self.primary.ipv4 = 4,'',''

    def joins(self):
        return [item[1:] for item in self.native.operations if item[0]=='connect']

    def with_standby(self):
        self.items['b'].extend([row(HOME, 99), row(THIRD, 97), row(SECOND, 31)])
        self.tick()
        self.assertEqual(self.joins(), [('b', SECOND)])
        self.assertEqual(self.native.best_interface(), 7)
        self.assertTrue(self.game.standby.ready)
        self.assertIn(('game_standby', '备用就绪 · '+SECOND), self.events)

    def test_second_rated_on_entry_then_no_roaming_or_retesting(self):
        self.with_standby()
        ops = list(self.native.operations)
        self.assertEqual(ops[0][0:2], ('metric', 13))
        self.assertFalse(any(o[0]=='scan' for o in ops))
        self.items['b'].clear()
        for _ in range(4):
            self.game.next_check = 0
            self.tick()
        self.assertEqual(self.native.operations, ops)
        self.assertEqual([c.args[0].guid for c in self.engine.probe.check.call_args_list],
                         ['a','b','a','a','a','a'])

    def test_physical_outage_takeover_no_scan_join_or_dhcp_and_sticks(self):
        self.with_standby()
        self.native.operations.clear()
        self.lost()
        self.tick()
        self.assertEqual(self.game.active, 'b')
        self.assertEqual(self.native.best_interface(), 13)
        self.assertIn(('game_standby', '已接管 · '+SECOND), self.events)
        self.assertTrue(self.native.operations)
        self.assertTrue(all(o[0]=='metric' for o in self.native.operations))
        self.primary.ssid, self.primary.state, self.primary.ipv4 = HOME, 1, '192.168.1.2'
        self.tick()
        self.assertEqual(self.native.best_interface(), 13)
        self.ctrl.protect_game(False)
        self.assertTrue(self.ctrl.scout_blocked)
        self.assertTrue(self.game.finish(*self.native.adapters()))
        self.assertFalse(self.ctrl.scout_blocked)
        self.assertEqual(self.native.best_interface(), 7)
        self.journal.restore()
        self.assertEqual(self.native.metrics, self.native.original)

    def test_internet_loss_needs_two_fails_then_direct_takeover(self):
        self.with_standby()
        self.native.operations.clear()
        self.unreachable.add(HOME)
        self.game.next_check = 0
        self.tick()
        self.assertEqual(self.native.operations, [])
        self.tick()
        self.assertEqual(self.native.best_interface(), 13)
        self.assertTrue(all(o[0]=='metric' for o in self.native.operations))

    def test_failed_standby_after_takeover_uses_ordinary_search(self):
        self.with_standby()
        self.lost()
        self.unreachable.add(SECOND)
        self.tick()
        self.assertIn(('scan','a'),self.native.operations)
        self.assertIn(('scan','b'),self.native.operations)
        self.assertEqual(self.joins()[-1], ('a',THIRD))
        self.assertEqual(self.native.best_interface(),7)

    def test_blocked_scout_usb_or_phone_never_prepares(self):
        self.items['b'].append(row(SECOND))
        with self.ctrl.scout_lock:
            self.tick()
        self.assertEqual(self.native.operations, [])
        self.game.next_check = 0
        self.scout.state, self.scout.ssid, self.scout.ipv4 = 1, PHONE, '192.168.43.3'
        self.tick()
        self.assertEqual(self.native.operations, [])
        self.game.next_check = 0
        self.scout.state, self.scout.ssid, self.scout.ipv4 = 4, '', ''
        self.native.phone_usb = lambda:'USB'
        self.tick()
        self.assertEqual(self.native.operations, [])

    def test_visible_second_not_current_or_outside_selection(self):
        self.items['b'].extend([row(HOME), row(SECOND), row(THIRD)])
        self.ctrl.configure('fast',[HOME,THIRD])
        self.tick()
        self.assertEqual(self.joins(),[('b',THIRD)])
        self.ctrl.configure('fast',[HOME])
        self.tick()
        self.assertIsNone(self.game.standby.ready)
        self.assertEqual(self.joins(),[('b',THIRD)])

    def test_rank_two_even_if_primary_not_on_board(self):
        self.primary.ssid = 'Lab-418-AP'
        self.with_standby()

    def test_passive_loss_of_standby_does_not_immediately_rejoin(self):
        self.with_standby()
        self.scout.state, self.scout.ssid, self.scout.ipv4 = 4, '', ''
        self.native.operations.clear()
        self.game.next_check = 0
        self.tick()
        self.assertFalse(self.game.standby.ready)
        self.assertEqual(self.native.operations, [])

    def test_already_associated_backup_reuses_it_without_a_join(self):
        self.items['b'].append(row(SECOND))
        self.scout.state, self.scout.ssid, self.scout.ipv4 = 1, SECOND, '192.168.1.6'
        self.tick()
        self.assertTrue(self.game.standby.ready)
        self.assertEqual(self.native.operations, [])

    def test_generation_or_stop_during_preparation_cancels_handoff(self):
        self.items['b'].append(row(SECOND))
        self.native.on_connect = self.stop.set
        self.tick()
        self.assertFalse(self.game.standby.ready)
        self.assertFalse(self.ctrl.scout_held)
        self.journal.restore()
        self.assertEqual(self.native.metrics,self.native.original)

    def test_wait_for_address_without_blocking_primary(self):
        self.cfg['connect_timeout_seconds'] = 8
        self.items['b'].append(row(SECOND))
        self.native.on_connect = lambda:setattr(self.scout,'ipv4','')
        self.tick()
        self.assertEqual(self.game.standby.pending, SECOND)
        self.assertFalse(self.game.standby.ready)
        self.scout.ipv4 = '192.168.1.7'
        self.tick()
        self.assertTrue(self.game.standby.ready)
        self.assertEqual(self.joins(),[('b',SECOND)])

    def test_handoff_scans_primary_only_and_verifies_before_release(self):
        self.with_standby()
        self.lost()
        self.tick()
        self.native.operations.clear()
        self.ctrl.protect_game(False)
        self.assertFalse(self.game.finish(*self.native.adapters()))
        self.assertTrue(self.ctrl.scout_blocked)
        self.assertEqual(self.native.best_interface(), 13)
        self.assertTrue(all(o[1]=='a' for o in self.native.operations))
        self.assertIn(('scan','a'),self.native.operations)
        self.game.handoff_at=0
        self.assertTrue(self.game.finish(*self.native.adapters()))
        self.assertFalse(self.ctrl.scout_blocked)
        self.assertEqual(self.native.best_interface(), 7)

    def take_second(self):
        self.with_standby()
        self.lost()
        self.tick()
        self.assertEqual(self.native.best_interface(), 13)
        self.assertEqual(self.joins(), [('b', SECOND)])

    def drop_second(self):
        self.scout.state, self.scout.ssid, self.scout.ipv4 = 4, '', ''

    def test_three_successive_takeovers_never_reassociate_the_live_card(self):
        fourth = 'Lab-404-AP'
        self.items['b'].append(row(fourth))
        self.engine.emit('quality', dict(ssid=fourth, score=65, online=True, measured_at=time.time()))
        self.take_second()
        self.tick()
        self.assertEqual(self.joins(), [('b', SECOND), ('a', THIRD)])
        self.assertEqual(self.game.standby.ready[0], 'a')
        self.assertEqual(self.native.best_interface(), 13)
        self.assertIn(('game_standby','备用就绪 · '+THIRD), self.events)
        self.native.operations.clear()
        for _ in range(5):
            self.game.next_check = 0
            self.tick()
        self.assertEqual(self.native.operations, [])
        self.drop_second()
        self.tick()
        self.assertTrue(self.native.operations and all(o[0]=='metric' for o in self.native.operations))
        self.assertEqual(self.native.best_interface(), 7)
        self.assertIn(('game_standby','已接管 · '+THIRD), self.events)
        self.tick()
        self.assertEqual(self.joins(), [('b', fourth)])
        self.assertTrue(self.ctrl.scout_held)
        self.native.operations.clear()
        self.lost()
        self.tick()
        self.assertEqual(self.native.best_interface(), 13)
        self.assertTrue(self.native.operations and all(o[0]=='metric' for o in self.native.operations))
        self.assertEqual(self.game.cards, [('a', 7), ('b', 13)])
        self.journal.restore()
        self.assertEqual(self.native.metrics, self.native.original)

    def test_literal_third_even_if_number_one_visible_and_not_failed(self):
        self.primary.ssid = 'Lab-456-AP'
        self.take_second()
        self.tick()
        self.assertEqual(self.joins()[-1], ('a', THIRD))

    def test_soft_outage_both_directions_and_return_to_monitor(self):
        self.with_standby()
        self.unreachable.add(HOME)
        self.game.next_check = 0
        self.tick()
        self.tick()
        self.tick()
        self.assertEqual(self.joins()[-1], ('a', THIRD))
        self.unreachable.add(SECOND)
        self.game.next_check = 0
        self.tick()
        self.assertEqual(self.native.best_interface(), 13)
        self.tick()
        self.assertEqual(self.native.best_interface(), 7)
        self.assertEqual(self.game.active, 'a')
        self.assertTrue(self.ctrl.scout_held)
        self.assertFalse(any(o[0]=='scan' for o in self.native.operations))
        self.ctrl.protect_game(False)
        self.assertTrue(self.game.finish(*self.native.adapters()))
        self.assertFalse(self.ctrl.scout_held)
        self.assertEqual(self.game.standby.rank, 2)
        self.assertEqual(self.native.best_interface(), 7)

    def test_missing_third_avoids_active_failed_and_outside_filter(self):
        self.take_second()
        self.items['a'] = [row(SECOND,100), row(HOME,100), row('Guest-300',100),
                           row(PHONE,100,True), row('Lab-477-AP',64), row('Lab-499-AP',80)]
        self.tick()
        self.assertEqual(self.joins()[-1], ('a','Lab-499-AP'))
        self.assertEqual(self.native.best_interface(), 13)

    def test_only_three_networks_wait_for_earlier_failure_to_cool_down(self):
        with patch('game_recovery.time.monotonic',return_value=100) as now:
            self.take_second()
            self.tick()
            self.drop_second()
            self.tick()
            self.tick()
            self.assertEqual(self.joins(), [('b', SECOND), ('a', THIRD)])
            now.return_value = 126
            self.tick()
            self.assertEqual(self.joins()[-1], ('b', HOME))
            self.assertEqual(self.game.standby.ready[2], HOME)
            self.assertEqual(self.native.best_interface(), 7)

    def test_rotation_respects_selection_and_skips_failed_link(self):
        self.ctrl.configure('fast',[HOME, SECOND])
        self.take_second()
        self.tick()
        self.assertEqual(self.joins(), [('b', SECOND)])
        self.assertIsNone(self.game.standby.ready)

    def test_unhealthy_third_does_not_switch_again_before_retry_time(self):
        self.take_second()
        self.unreachable.add(THIRD)
        for _ in range(5):
            self.game.next_check = 0
            self.tick()
        self.assertEqual(self.joins(), [('b', SECOND), ('a', THIRD)])
        self.assertFalse(self.game.standby.ready)
        self.assertFalse(any(o[0]=='scan' for o in self.native.operations))
        self.assertEqual(self.native.best_interface(), 13)

    def test_secondary_stays_in_use_while_third_waits_for_address_on_game_exit(self):
        self.take_second()
        self.cfg['connect_timeout_seconds'] = 8
        self.native.on_connect = lambda:setattr(self.primary, 'ipv4', '')
        self.tick()
        self.assertEqual(self.game.standby.pending, THIRD)
        self.ctrl.protect_game(False)
        self.native.operations.clear()
        self.assertFalse(self.game.finish(*self.native.adapters()))
        self.assertTrue(self.ctrl.scout_held)
        self.assertEqual(self.native.operations, [])
        self.primary.ipv4 = '192.168.1.7'
        self.assertTrue(self.game.finish(*self.native.adapters()))
        self.assertEqual(self.native.best_interface(), 7)
        self.assertFalse(self.ctrl.scout_held)

    def test_stop_usb_new_user_connection_or_other_route_prevent_refill(self):
        self.take_second()
        self.native.operations.clear()
        self.native.phone_usb = lambda:'USB'
        self.tick()
        self.native.phone_usb = lambda:''
        with patch.object(self.native,'best_interface',return_value=7):
            self.tick()
        self.primary.state,self.primary.ipv4 = 1,'192.168.1.42'
        self.primary.ssid = PHONE
        self.tick()
        self.primary.ssid = 'User-selected'
        self.tick()
        self.stop.set()
        self.tick()
        self.assertEqual(self.native.operations, [])

    def test_replaced_adapter_cannot_take_over_using_stale_verification(self):
        self.take_second()
        self.tick()
        self.assertTrue(self.game.standby.ready)
        self.primary.index = 30
        self.drop_second()
        self.native.operations.clear()
        with patch.object(self.native,'best_interface',return_value=None):
            self.tick()
        self.assertIsNone(self.game.standby.ready)
        self.assertEqual(self.native.operations, [])

    def test_emergency_after_failed_refill_skips_recent_losses_on_either_card(self):
        self.take_second()
        self.unreachable.add(THIRD)
        self.tick()
        self.assertIsNone(self.game.standby.ready)
        self.drop_second()
        self.items['b'].append(row('Lab-444-AP'))
        self.tick()
        self.assertEqual(self.joins()[-1], ('b', 'Lab-444-AP'))
        self.assertEqual(self.native.best_interface(), 13)

    def test_delayed_windows_route_does_not_repurpose_old_outlet_early(self):
        self.with_standby()
        self.unreachable.add(HOME)
        self.game.next_check = 0
        self.tick()
        with patch.object(self.native, 'best_interface', return_value=7):
            self.tick()
            self.tick()
            self.assertEqual(self.joins(), [('b', SECOND)])
        self.tick()
        self.assertEqual(self.joins()[-1], ('a', THIRD))
        self.assertEqual(self.native.best_interface(), 13)

    def more_candidates(self):
        fourth, fifth, sixth = 'Lab-444-AP', 'Lab-455-AP', 'Lab-466-AP'
        for i, name in enumerate((fourth, fifth, sixth)):
            self.engine.emit('quality', dict(ssid=name, score=70-i*10, online=True, measured_at=time.time()))
            for rows in self.items.values():
                rows.append(row(name, 42+10*i))
        return fourth, fifth, sixth

    @patch('game_standby.time.monotonic', return_value=100)
    def test_entry_tries_next_after_three_seconds_then_holds_without_more_probes(self, now):
        self.items['b'].extend([row(SECOND, 35), row(THIRD, 50)])
        self.unreachable.add(SECOND)
        self.tick()
        self.assertIn(('game_standby', '备用重试 · '+SECOND), self.events)
        now.return_value = 102.99
        self.tick()
        self.assertEqual(self.joins(), [('b', SECOND)])
        now.return_value = 103
        self.tick()
        self.assertEqual(self.joins(), [('b', SECOND), ('b', THIRD)])
        self.assertEqual(self.game.standby.ready[2], THIRD)
        self.assertEqual(self.native.best_interface(), 7)
        self.native.operations.clear()
        self.engine.probe.check.reset_mock()
        for t in (108, 170, 900):
            now.return_value = t
            self.tick()
        self.assertEqual(self.native.operations, [])
        self.assertEqual([c.args[0].guid for c in self.engine.probe.check.call_args_list], ['a']*3)

    @patch('game_standby.time.monotonic', return_value=100)
    def test_both_cards_skip_failed_associations_and_continue_from_actual_rank(self, now):
        fourth, fifth, sixth = self.more_candidates()
        self.take_second()
        self.unreachable.update([THIRD, fourth])
        self.tick()
        now.return_value = 102.99
        self.tick()
        self.assertEqual(self.joins()[-1], ('a', THIRD))
        now.return_value = 103
        self.tick()
        now.return_value = 106
        self.tick()
        self.assertEqual(self.joins(), [('b', SECOND), ('a', THIRD), ('a', fourth), ('a', fifth)])
        self.assertEqual(self.game.standby.ready[2], fifth)
        self.assertEqual(self.native.best_interface(), 13)
        now.return_value = 160
        self.drop_second()
        self.tick()
        self.assertEqual(self.native.best_interface(), 7)
        self.assertEqual(self.game.standby.rank, 6)
        self.tick()
        self.assertEqual(self.joins()[-1], ('b', sixth))
        self.assertEqual(self.game.standby.ready[2], sixth)
        self.assertFalse(any(op[0]=='scan' for op in self.native.operations))

    @patch('game_standby.time.monotonic', return_value=100)
    def test_connect_error_and_delayed_probe_error_advance_to_next(self, now):
        fourth, _, _ = self.more_candidates()
        self.items['b'].extend([row(SECOND), row(THIRD)])
        connect = self.native.connect_open
        def fail_once(guid, name):
            if name == SECOND:
                raise OSError('disappeared')
            connect(guid, name)
            if name == THIRD:
                self.scout.ipv4 = ''
        self.native.connect_open = Mock(side_effect=fail_once)
        self.tick()
        now.return_value = 103
        self.tick()
        self.assertEqual(self.game.standby.pending, THIRD)
        self.scout.ipv4 = '192.168.1.4'
        with patch.object(self.engine.probe, 'check', side_effect=OSError('probe')):
            self.tick()
        now.return_value = 106
        self.tick()
        self.assertEqual([c.args for c in self.native.connect_open.call_args_list],
                         [('b', SECOND), ('b', THIRD), ('b', fourth)])
        self.assertEqual(self.game.standby.ready[2], fourth)
        self.assertEqual(self.native.best_interface(), 7)

    @patch('game_standby.time.monotonic', return_value=100)
    def test_address_timeout_while_wifi_one_is_live_then_wifi_two_retries(self, now):
        fourth, _, _ = self.more_candidates()
        self.take_second()
        self.cfg['connect_timeout_seconds'] = 8
        self.native.on_connect = lambda:setattr(self.primary, 'ipv4', '169.254.1.4')
        self.tick()
        self.native.on_connect = lambda:None
        now.return_value = 107
        self.tick()
        self.assertEqual(self.game.standby.pending, THIRD)
        now.return_value = 108
        self.tick()
        self.assertFalse(self.game.standby.pending)
        now.return_value = 110.99
        self.tick()
        self.assertEqual(self.joins()[-1], ('a', THIRD))
        now.return_value = 111
        self.tick()
        self.assertEqual(self.joins()[-1], ('a', fourth))
        self.assertEqual(self.game.standby.ready[2], fourth)
        self.assertEqual(self.native.best_interface(), 13)

    @patch('game_standby.time.monotonic', return_value=100)
    def test_all_candidates_fail_then_rescan_cached_list_and_validate_recovered_link(self, now):
        self.items['b'].extend([row(SECOND), row(THIRD)])
        self.unreachable.update([SECOND, THIRD])
        self.tick()
        now.return_value = 103
        self.tick()
        now.return_value = 106
        self.tick()
        self.assertIn(('game_standby','等待候选 · 25 秒后重试'), self.events)
        self.unreachable.clear()
        now.return_value = 130.99
        self.tick()
        self.assertEqual(len(self.joins()), 2)
        now.return_value = 131
        self.tick()
        self.assertEqual(self.joins()[-1], ('b', SECOND))
        self.assertEqual(self.game.standby.ready[2], SECOND)
        self.assertFalse(any(op[0]=='scan' for op in self.native.operations))

    @patch('game_standby.time.monotonic', return_value=100)
    def test_long_round_never_starves_lower_scores(self, now):
        fourth, _, _ = self.more_candidates()
        self.items['b'].extend([row(SECOND), row(THIRD)])
        self.unreachable.update([SECOND, THIRD])
        self.tick()
        for stamp in (150, 200):
            now.return_value = stamp
            self.tick()
        self.assertEqual(self.joins(), [('b', SECOND), ('b', THIRD), ('b', fourth)])

    @patch('game_standby.time.monotonic', return_value=100)
    def test_multiple_empty_rounds_then_new_candidate_without_active_scan(self, now):
        self.native.visible_networks = Mock(side_effect=self.items.get)
        self.tick()
        now.return_value = 124.99
        self.tick()
        self.assertEqual(self.native.visible_networks.call_count, 1)
        now.return_value = 125
        self.tick()
        self.assertEqual(self.events.count(('game_standby','等待候选 · 25 秒后重试')), 2)
        self.items['b'].append(row(THIRD))
        now.return_value = 150
        self.tick()
        self.assertEqual(self.joins(), [('b', THIRD)])
        self.assertEqual(self.game.standby.ready[2], THIRD)
        self.assertFalse(any(op[0]=='scan' for op in self.native.operations))

    @patch('game_standby.time.monotonic', return_value=100)
    def test_lost_ready_backup_finds_another_without_interrupting_main(self, now):
        self.with_standby()
        self.drop_second()
        self.tick()
        self.assertFalse(self.game.standby.ready)
        self.native.operations.clear()
        now.return_value = 103
        self.tick()
        self.assertEqual(self.native.operations, [('connect', 'b', THIRD)])
        self.assertEqual(self.game.standby.ready[2], THIRD)
        self.assertEqual(self.native.best_interface(), 7)

    @patch('game_standby.time.monotonic', return_value=100)
    def test_manual_selection_is_rechecked_during_retry(self, now):
        fourth, _, _ = self.more_candidates()
        self.items['b'].extend([row(SECOND),row(THIRD)])
        self.unreachable.add(SECOND)
        self.tick()
        self.ctrl.configure('fast', [fourth])
        now.return_value = 103
        self.tick()
        self.assertEqual(self.joins(), [('b', SECOND), ('b', fourth)])

    @patch('game_standby.time.monotonic', return_value=100)
    def test_usb_hotspot_user_network_and_stop_override_scheduled_retry(self, now):
        self.items['b'].extend([row(SECOND),row(THIRD)])
        self.unreachable.add(SECOND)
        self.tick()
        self.native.operations.clear()
        now.return_value = 103
        self.native.phone_usb = lambda:'USB'
        self.tick()
        self.native.phone_usb = lambda:''
        self.scout.ssid = PHONE
        self.tick()
        self.scout.ssid = 'User-selected'
        self.tick()
        now.return_value = 145
        self.scout.ssid = SECOND
        self.stop.set()
        self.tick()
        self.assertEqual(self.native.operations, [])

    @patch('game_standby.time.monotonic', return_value=100)
    def test_primary_loss_interrupts_wait_even_without_a_ready_standby(self, now):
        self.items['b'].append(row(SECOND))
        self.unreachable.add(SECOND)
        self.tick()
        now.return_value = 101
        self.lost()
        self.tick()
        self.assertIn(('scan','a'),self.native.operations)
        self.assertIn(('scan','b'),self.native.operations)
        self.assertEqual(self.joins()[-1], ('a', THIRD))

    @patch('game_standby.time.monotonic', return_value=100)
    def test_failed_emergency_association_can_be_reused_as_the_idle_card(self, now):
        self.lost()
        self.items['a'] = [row(SECOND)]
        self.items['b'].append(row(THIRD))
        self.unreachable.add(SECOND)
        self.tick()
        self.assertEqual(self.joins(), [('a', SECOND), ('b', THIRD)])
        self.items['a'].append(row('Lab-444-AP'))
        now.return_value = 103
        self.tick()
        self.assertEqual(self.joins()[-1], ('a', 'Lab-444-AP'))
        self.assertEqual(self.game.standby.ready[2], 'Lab-444-AP')
        self.assertEqual(self.native.best_interface(), 13)

    @patch('game_standby.time.monotonic', return_value=100)
    def test_only_network_with_no_ip_can_retry_in_a_later_round(self, now):
        self.items['b'].append(row(SECOND))
        self.native.on_connect = lambda:setattr(self.scout, 'ipv4', '')
        self.tick()
        self.native.on_connect = lambda:None
        for t in (101, 104, 129):
            now.return_value = t
            self.tick()
        self.assertEqual(self.joins(), [('b', SECOND), ('b', SECOND)])
        self.assertEqual(self.game.standby.ready[2], SECOND)

    def test_healthy_game_without_alternative_does_not_change_priority(self):
        for _ in range(5):
            self.tick()
        self.assertEqual(self.native.operations,[])
        self.assertEqual(self.engine.probe.check.call_count,1)
        self.assertFalse(self.journal.saved)

    def test_both_scans_then_second_despite_lower_signal_no_more_changes(self):
        self.lost()
        self.tick()
        self.assertEqual(self.native.operations[:2],[('scan','a'),('scan','b')])
        self.assertEqual(self.joins(),[('a',SECOND)])
        self.assertTrue(self.journal.saved)
        self.assertEqual(self.native.best_interface(),7)
        before = list(self.native.operations)
        self.tick()
        self.assertEqual(self.native.operations,before)
        self.journal.restore()
        self.assertEqual(self.native.metrics,self.native.original)

    def test_no_internet_on_second_tries_third_on_other_card(self):
        self.lost()
        self.items['a'] = [row(SECOND)]
        self.items['b'].append(row(THIRD))
        self.unreachable.add(SECOND)
        self.tick()
        self.assertEqual(self.joins(),[('a',SECOND),('b',THIRD)])
        self.assertEqual(self.native.best_interface(),13)
        self.ctrl.protect_game(False)
        self.assertFalse(self.game.finish(*self.native.adapters()))
        self.assertTrue(self.ctrl.scout_blocked)
        self.assertEqual(self.native.best_interface(),13)
        self.unreachable.clear()
        self.game.handoff_at = 0
        self.assertTrue(self.game.finish(*self.native.adapters()))
        self.assertEqual(self.native.best_interface(),7)
        self.journal.restore()
        self.assertEqual(self.native.metrics,self.native.original)

    def test_hotspot_after_two_failed_candidates_stays_connected(self):
        self.lost()
        self.unreachable.update([SECOND,THIRD])
        self.tick()
        self.assertEqual(self.joins(),[('a',SECOND),('a',THIRD),('b',PHONE)])
        self.assertEqual(self.native.best_interface(),13)
        self.ctrl.protect_game(False)
        self.game.finish(*self.native.adapters())
        self.assertEqual(self.native.best_interface(),13)

    def test_saved_phone_only_and_no_new_profile(self):
        self.lost()
        self.items['a'] = []
        self.items['b'] = [row('Guest-426'), row('Cafe'), row(PHONE),dict(row(PHONE,80,True),profile='')]
        self.tick()
        self.assertEqual(self.joins(),[])
        self.items['b'].append(row(PHONE,80,True))
        self.game.retry_at=0
        self.tick()
        self.assertEqual(self.joins(),[('b',PHONE)])

    def test_manual_selection_then_phone_only(self):
        self.ctrl.configure('fast',[THIRD])
        self.lost()
        self.unreachable.add(THIRD)
        self.tick()
        self.assertEqual(self.joins(),[('a',THIRD),('b',PHONE)])

    def test_continuous_internet_loss_requires_more_than_one_failure(self):
        self.unreachable.add(HOME)
        self.tick()
        self.assertEqual(self.native.operations,[])
        self.tick()
        self.assertEqual(self.joins(),[('a',SECOND)])

    def test_healed_during_scan_keeps_original(self):
        self.unreachable.add(HOME)
        self.native.scan = lambda card:self.unreachable.clear()
        self.tick()
        self.tick()
        self.assertEqual(self.joins(),[])
        self.assertFalse(self.journal.saved)

    def test_external_route_or_usb_preserved(self):
        self.lost()
        self.native.best_interface = lambda: 121
        self.tick()
        self.assertEqual(self.native.operations,[])
        self.native.best_interface = lambda: None
        self.native.phone_usb = lambda: 'USB'
        self.tick()
        self.assertEqual(self.native.operations,[])

    def test_game_exit_monitor_stop_or_new_selection_mid_scan(self):
        for cancel in (lambda:self.ctrl.protect_game(False), self.stop.set,
                       lambda:self.ctrl.configure('fast',[THIRD])):
            self.stop.clear()
            self.ctrl.protect_game(True)
            self.game.retry_at = 0
            self.lost()
            self.native.scan = lambda card:cancel()
            self.tick()
            self.assertEqual(self.joins(),[])

    def test_new_user_connection_during_search_is_not_overwritten(self):
        self.lost()
        def connected(card):
            self.primary.state, self.primary.ssid, self.primary.ipv4 = 1, 'New Wi-Fi','192.0.2.1'
        self.native.scan = connected
        self.tick()
        self.assertEqual(self.joins(),[])

    def test_usb_connected_mid_validation_no_metric_write_or_next_candidate(self):
        self.lost()
        self.native.on_connect = lambda:setattr(self.native,'phone_usb',lambda:'USB')
        self.tick()
        self.assertEqual(self.joins(),[('a',SECOND)])
        self.assertFalse(self.journal.saved)

    def test_monitor_uses_recovery_and_rolls_back_when_stopped(self):
        self.engine.remember_primary(self.primary)
        self.lost()
        def emit(k,v):
            if k=='status' and '恢复联网' in v:
                self.stop.set()
            if len(self.events)>60:
                self.stop.set()
            self.events.append((k,v))
        self.engine.emit = emit
        with patch('controller.is_admin',return_value=True):
            self.engine.monitor(self.native)
        self.assertEqual(self.joins(),[('a',SECOND)])
        self.assertTrue(any(k=='status' and '恢复联网' in v for k,v in self.events))
        self.assertEqual(self.native.metrics,self.native.original)
