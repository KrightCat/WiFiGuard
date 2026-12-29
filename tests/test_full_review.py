import unittest
import test_periodic
from test_modes import metric
from dataclasses import replace
from unittest.mock import patch
from engine import Engine
from test_fixed import StubScout
from test_engine import FakeProbe


class FullReviewTests(unittest.TestCase):
    def setUp(self):
        test_periodic.PeriodicTests.setUp(self)
        self.worker.survey_review.assess = lambda n,a,q,s,b,e: replace(
            q.measure(n,a,s), observation_seconds=8)
        self.control.configure('stable', [])
        self.control.request_compare(review_all=True)

    def run_review(self):
        self.worker.compare(self.worker.next_scope())

    def test_full_scope_ignores_round_candidate_limit_and_requires_consent(self):
        self.config['max_candidates_per_round'] = 1
        self.run_review()
        self.assertEqual([o[2] for o in self.native.operations if o[0] == 'connect'], ['Lab-401-AP','Lab-415-AP'])
        self.assertFalse(any(o[0] == 'connect' and o[1] == 'a' for o in self.native.operations))
        proposal = self.control.pending
        self.assertEqual(proposal.ssid, 'Lab-401-AP')
        self.assertIsNone(self.control.take_approved())
        self.assertTrue(self.control.answer(proposal.token, True))
        self.assertEqual(self.control.take_approved().ssid, 'Lab-401-AP')
        self.assertFalse(self.control.snapshot().review_all)

    def test_shortlist_uses_only_five_and_does_not_change_full_review(self):
        rows = [dict(ssid=f'Lab-5{i:02d}-AP',signal=80-i,open=True,connectable=True) for i in range(8)]
        self.native.visible_networks = lambda _:rows
        self.native.radio_snapshot = lambda _:[(r['ssid'],-50-i,5180 if i==0 else 5200+i*20, 1)
                                                for i,r in enumerate(rows)]+[('',-70,5180,1)]*9
        self.control.request_compare(review_all=True,preselect=True)
        self.run_review()
        self.assertEqual([o[2] for o in self.native.operations if o[0]=='connect'],[r['ssid'] for r in rows[1:6]])
        self.assertFalse(any(o[0]=='connect' and o[1]=='a' for o in self.native.operations))
        self.assertIsNone(self.control.take_approved())
        self.native.operations.clear()
        self.control.request_compare(review_all=True)
        self.run_review()
        self.assertEqual(len([o for o in self.native.operations if o[0]=='connect']),8)

    def test_reject_and_mode_change_cannot_switch(self):
        self.run_review()
        token = self.control.pending.token
        self.control.answer(token, False)
        self.assertIsNone(self.control.take_approved())
        self.control.request_compare(review_all=True)
        self.run_review()
        token = self.control.pending.token
        self.control.configure('quick', [])
        self.assertFalse(self.control.answer(token, True))

    def test_current_best_no_proposal(self):
        self.worker.survey_review.assess = lambda n,a,q,s,b,e: metric(a.ssid, 99 if a.guid == 'a' else 60)
        self.run_review()
        self.assertIsNone(self.control.pending)

    def test_unqualified_no_proposal(self):
        self.worker.survey_review.assess = lambda n,a,q,s,b,e: replace(metric(a.ssid), stable=False)
        self.run_review()
        self.assertIsNone(self.control.pending)

    def test_changed_primary_cancels_recommendation(self):
        self.native.on_connect = lambda: setattr(self.native.items[0], 'ssid', 'changed-5G')
        self.run_review()
        self.assertIsNone(self.control.pending)

    def test_hotspot_blocks_all_connections(self):
        self.native.items[0].ssid = 'Demo-Phone'
        self.run_review()
        self.assertFalse(any(o[0] == 'connect' for o in self.native.operations))

    def test_background_round_cannot_create_review_proposal(self):
        self.control.cancel_pending()
        self.assertIsNone(self.control.propose_review('Lab-401-AP', 'Lab-329-AP', self.control.snapshot().generation, metric('Lab-401-AP').row()))

    @patch('controller.is_admin', return_value=True)
    def test_confirmed_review_executes_while_staying_in_automatic_mode(self, _):
        self.run_review()
        proposal = self.control.pending
        self.control.answer(proposal.token, True)
        def emit(key, value):
            if key == 'log' and 'WLAN 2 已连接' in value: self.stop.set()
        engine = Engine(self.native.root, self.config, self.stop, emit, self.control)
        engine.probe, engine.quality, engine.scout_factory = FakeProbe(True), None, StubScout
        engine.monitor(self.native)
        self.assertIn(('connect', 'a', proposal.ssid), self.native.operations)
        self.assertEqual(self.control.snapshot().mode, 'stable')
