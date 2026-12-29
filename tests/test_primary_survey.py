import threading
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from engine import Engine
from demo_fixture import TEST_CONFIG as DEFAULTS
from primary_survey import PrimarySurvey
from test_engine import FakeNative, FakeProbe
from test_modes import metric


class PrimarySurveyTests(unittest.TestCase):
    def setUp(self):
        from tempfile import TemporaryDirectory
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.native = FakeNative(tmp.name)
        self.stop = threading.Event()
        self.events = []
        cfg = dict(DEFAULTS, scan_wait_seconds=0, manual_compare_interval_seconds=0,
                   max_candidates_per_round=1, protected_hotspot_ssids=['Lab-888-AP'])
        self.engine = Engine(tmp.name, cfg, self.stop, lambda k, v: self.events.append((k,v)))
        self.engine.probe = FakeProbe(True)
        self.ask = Mock(return_value=False)
        self.job = PrimarySurvey(self.engine, self.ask)
        self.names = ['Lab-329-AP','Lab-415-AP','Lab-416-ap','Lab-888-AP','Other-5G','Guest-329','Guest-extra',
                      'Other-ABC','Lab-12-AP','Lab-1234-AP']
        self.native.visible_networks = lambda g: [
            dict(ssid=s, signal=60, connectable=True, open=True) for s in self.names
        ] + [dict(ssid='Lab-123-AP', signal=95, connectable=True, open=False)]
        self.measured = []
        def measure(native, a, *args):
            self.assertEqual(a.guid, 'a')
            self.measured.append(a.ssid)
            return replace(metric(a.ssid, 99 if a.ssid == 'Lab-415-AP' else 70),
                           adapter_guid='a', adapter_name='WLAN 2')
        self.job.review.assess = measure

    def test_primary_only_complete_match_filter_and_restore_before_question(self):
        def decline(best, original, stop):
            self.assertEqual(self.native.items[0].ssid, original)
            self.assertEqual(best.ssid, 'Lab-415-AP')
            self.assertEqual(self.measured, ['Lab-329-AP','Lab-415-AP','Lab-416-ap'])
            return False
        self.ask.side_effect = decline
        self.job.evaluate(self.native)
        self.ask.assert_called_once()
        self.assertTrue(all(op[1] == 'a' for op in self.native.operations))
        self.assertIn(('scan','a'), self.native.operations)
        self.assertEqual(self.native.items[0].ssid, 'Lab-329-AP')
        self.assertEqual([v[:2] for k,v in self.events if k=='progress'][-1], (3,3))

    def test_short_timeout_only_for_trial_connections(self):
        self.ask.return_value = True
        with patch('primary_survey.wait_connected', return_value=self.native.items[0]) as wait:
            self.job.evaluate(self.native)
        self.assertEqual([call.args[3] for call in wait.call_args_list], [8,8,18,18])

    def test_yes_commits_best_after_bound_probe(self):
        self.ask.return_value = True
        self.assertIn('已切换', self.job.evaluate(self.native))
        self.assertEqual(self.native.items[0].ssid, 'Lab-415-AP')

    def test_primary_survey_without_scout(self):
        self.native.items.pop()
        self.job.evaluate(self.native)
        self.ask.assert_called_once()
        self.assertEqual(self.native.items[0].ssid, 'Lab-329-AP')

    def test_failed_recheck_rolls_back(self):
        self.ask.return_value = True
        self.engine.probe.healthy = False
        self.assertIn('复查失败', self.job.evaluate(self.native))
        self.assertEqual(self.native.items[0].ssid, 'Lab-329-AP')

    def test_cancel_mid_connection_restores_original_without_prompt(self):
        self.native.on_connect = self.stop.set
        self.job.evaluate(self.native)
        self.ask.assert_not_called()
        self.assertEqual(self.native.items[0].ssid, 'Lab-329-AP')

    def test_no_matches_or_no_verified_never_prompts(self):
        self.names = ['Outside']
        self.assertIn('未发现', self.job.evaluate(self.native))
        self.names = ['Lab-456-AP']
        self.job.review.assess = lambda *args: replace(metric('Lab-456-AP'), online=False, stable=False)
        self.assertIn('无法排名', self.job.evaluate(self.native))
        self.ask.assert_not_called()

    def test_relative_ranking_with_two_lossy_networks_and_eight_timeouts(self):
        self.names = ['Lab-329-AP', 'Lab-319-AP'] + [f'Lab-4{i:02d}-AP' for i in range(8)]
        def assess(native, a, *args):
            return replace(metric(a.ssid, 87.7 if a.ssid=='Lab-329-AP' else 81.9),
                           loss_pct=10, stable=False, download_mbps=None)
        self.job.review.assess = assess
        original_connect = self.job.connect
        def connect(name, *args, **kwargs):
            if name.startswith('Lab-4'):
                raise RuntimeError('等待连接到目标 Wi-Fi 超时')
            return original_connect(name, *args, **kwargs)
        self.job.connect = connect
        result = self.job.evaluate(self.native)
        self.assertIn('Lab-329-AP 本轮综合分最高', result)
        self.assertIn('下载速度未知', result)
        logs = [v for k,v in self.events if k=='log']
        self.assertTrue(any('2 个通过联网验证，8 个未完成' in v for v in logs))
        self.assertTrue(any('第 2 名  Lab-319-AP' in v for v in logs))
        self.ask.assert_not_called()

    def test_winner_below_limits_still_needs_consent_and_offline_is_excluded(self):
        def assess(native, a, *args):
            return replace(metric(a.ssid, {'Lab-329-AP':41,'Lab-415-AP':57,'Lab-416-ap':99}[a.ssid]),
                           online=a.ssid!='Lab-416-ap', stable=False, loss_pct=20, download_mbps=0.8)
        self.job.review.assess = assess
        self.job.evaluate(self.native)
        self.assertEqual(self.ask.call_args.args[0].ssid, 'Lab-415-AP')
        self.assertEqual(self.native.items[0].ssid, 'Lab-329-AP')

    def test_only_online_with_missing_download_can_be_selected(self):
        self.names = ['Lab-415-AP']
        self.job.review.assess = lambda *args: replace(metric('Lab-415-AP'), download_mbps=None)
        self.ask.return_value = True
        self.assertIn('已切换', self.job.evaluate(self.native))
        self.assertEqual(self.native.items[0].ssid, 'Lab-415-AP')

    def test_ranking_event_precedes_confirmation_and_matches_winner(self):
        def decline(best, original, stop):
            self.assertEqual([v for k,v in self.events if k == 'ranking'], [(best,3,3)])
            return False
        self.ask.side_effect = decline
        self.assertIn('未切换，评测结束时连接的是 Lab-329-AP', self.job.evaluate(self.native))

    def test_original_wins_without_asking_but_still_reports_rank(self):
        self.names = ['Lab-329-AP','Lab-416-ap']
        self.job.evaluate(self.native)
        winner, verified, total = next(v for k,v in self.events if k == 'ranking')
        self.assertEqual((winner.ssid,verified,total), ('Lab-329-AP',2,2))
        self.ask.assert_not_called()

    def test_already_best_preserves_network(self):
        self.names = ['Lab-329-AP','Lab-416-ap']
        self.assertIn('本轮综合分最高', self.job.evaluate(self.native))
        self.ask.assert_not_called()

    def test_hotspot_interrupt_does_not_override_phone(self):
        self.native.on_connect = lambda: setattr(self.native.items[0], 'ssid', 'Lab-888-AP')
        self.job.evaluate(self.native)
        self.assertEqual(self.native.items[0].ssid, 'Lab-888-AP')
        self.ask.assert_not_called()

    def test_failing_candidate_does_not_skip_remaining_networks(self):
        original = self.job.review.assess
        def assess(native, adapter, *args):
            if adapter.ssid == 'Lab-415-AP': raise OSError('test')
            return original(native, adapter, *args)
        self.job.review.assess = assess
        self.job.evaluate(self.native)
        self.assertIn('Lab-416-ap', self.measured)
        self.assertEqual(self.native.items[0].ssid, 'Lab-329-AP')

    def test_changed_network_during_question_invalidates_yes(self):
        def accept(*args):
            self.native.items[0].ssid = 'manual'
            return True
        self.ask.side_effect = accept
        self.job.evaluate(self.native)
        self.assertEqual(self.native.items[0].ssid, 'manual')

    def test_originally_disconnected_restores_disconnected_state(self):
        self.native.items[0].state = 4
        self.native.items[0].ipv4 = ''
        self.job.evaluate(self.native)
        self.assertEqual(self.native.items[0].state, 4)
        self.ask.assert_called_once()

    def test_no_disruptive_switch_if_original_cannot_be_restored(self):
        self.native.items[0].ssid = 'Unprovisioned'
        self.assertIn('无法确认能恢复', self.job.evaluate(self.native))
        self.assertFalse(any(o[0] == 'connect' for o in self.native.operations))
        self.ask.assert_not_called()

    def test_all_batches_are_covered(self):
        self.names = [f'Lab-{i:03d}-AP' for i in range(12)]
        budgets = []
        def assess(native, a, quality, stop, budget, emit):
            self.assertTrue(budget.reserve(2*1024*1024))
            budgets.append(budget)
            return metric(a.ssid)
        self.job.review.assess = assess
        self.job.evaluate(self.native)
        self.assertEqual(len(budgets), 12)
        self.assertEqual(len({id(b) for b in budgets}), 3)
