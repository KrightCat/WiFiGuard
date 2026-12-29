from dataclasses import replace
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import io
import itertools
from engine import load_config
from demo_fixture import TEST_CONFIG as DEFAULTS
from bandwidth import DownloadBudget, SmallDownload
from manual_review import ManualReview
from test_engine import FakeNative
from test_modes import metric


class ManualReviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.native = FakeNative(Path(folder.name))
        self.adapter = self.native.items[0]
        self.now = 1000.0
        clock = patch('time.monotonic', side_effect=lambda: self.now)
        clock.start(); self.addCleanup(clock.stop)
        owner = self
        class Stop:
            cancelled = False
            def is_set(self): return self.cancelled
            def wait(self, seconds):
                owner.now += seconds
                return self.cancelled
        self.stop = Stop()
        self.review = ManualReview(dict(DEFAULTS))
        self.downloads = []
        def download(*args):
            self.downloads.append(self.now)
            return 10, 'fake two small samples'
        self.review.downloader.measure = download
        self.quality = SimpleNamespace(measure=lambda n, a, s: metric(a.ssid))

    def assess(self):
        return self.review.assess(self.native, self.adapter, self.quality, self.stop, DownloadBudget(), lambda *args: None)

    def test_survey_duration_does_not_shorten_background_checks(self):
        config = dict(DEFAULTS)
        background = self.review
        self.review = ManualReview(config, survey=True)
        self.review.survey_quality = self.quality
        self.review.downloader = background.downloader
        times = []
        def measure(n, a, s):
            times.append(self.now)
            return metric(a.ssid)
        self.quality.measure = measure
        row = self.assess()
        self.assertEqual(times, [1000, 1004, 1008, 1008])
        self.assertEqual(self.downloads, [1008])
        self.assertTrue(self.review.eligible(row))
        self.assertFalse(background.eligible(row))
        self.assertEqual(config['manual_observe_seconds'], 60)
        self.assertEqual(config['connect_timeout_seconds'], 18)

    def test_survey_stops_on_unrecoverable_loss(self):
        self.review = ManualReview(dict(DEFAULTS), survey=True)
        self.review.survey_quality = self.quality
        self.review.downloader.measure = lambda *args: self.fail('unexpected download')
        self.quality.measure = lambda n,a,s: replace(metric(a.ssid), loss_pct=20)
        row = self.assess()
        self.assertFalse(self.review.eligible(row))
        self.assertEqual((row.observations, row.observation_seconds), (1, 0))

    def test_primary_survey_measures_lossy_network_through_postcheck(self):
        review = ManualReview(dict(DEFAULTS), survey=True, rank_online=True)
        review.survey_quality = self.quality
        review.downloader = self.review.downloader
        self.review = review
        samples = iter([10, 0, 10, 20])
        self.quality.measure = lambda n,a,s: replace(metric(a.ssid), loss_pct=next(samples))
        row = self.assess()
        self.assertEqual(self.downloads, [1008])
        self.assertTrue(row.online)
        self.assertFalse(row.stable)
        self.assertEqual((row.loss_pct,row.observations), (20,4))

    def test_primary_postcheck_offline_does_not_rank(self):
        self.review = ManualReview(dict(DEFAULTS), survey=True, rank_online=True)
        self.review.survey_quality = self.quality
        self.review.downloader.measure = lambda *args: (None,'timeout')
        samples = iter([True, True, True, False])
        self.quality.measure = lambda n,a,s: replace(metric(a.ssid), online=next(samples))
        self.assertFalse(self.assess().online)

    def test_survey_window_setting(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'config.json'
            for value in (5, 60, 4, 61):
                file.write_text('{"survey_observe_seconds": %d}' % value)
                if 5 <= value <= 60:
                    review = ManualReview(load_config(file), survey=True)
                    self.assertEqual(review.config['manual_observe_seconds'], value)
                else:
                    with self.assertRaises(ValueError):
                        load_config(file)

    def test_requires_full_observation_then_download_and_postcheck(self):
        times = []
        def measure(n, a, s):
            times.append(self.now)
            return metric(a.ssid)
        self.quality.measure = measure
        row = self.assess()
        self.assertEqual(times, [1000, 1030, 1060, 1060])
        self.assertEqual(self.downloads, [1060])
        self.assertTrue(self.review.eligible(row))
        self.assertEqual(row.download_mbps, 10)

    def test_one_failed_observation_prevents_download(self):
        calls = []
        def measure(n, a, s):
            calls.append(1)
            return replace(metric(a.ssid), online=len(calls) != 2)
        self.quality.measure = measure
        self.assertFalse(self.assess().stable)
        self.assertFalse(self.downloads)

    def test_brief_disconnect_during_wait_is_detected(self):
        old_wait = self.stop.wait
        def wait(seconds):
            result = old_wait(seconds)
            if self.now >= 1005: self.adapter.state = 4
            return result
        self.stop.wait = wait
        self.assertFalse(self.assess().online)
        self.assertFalse(self.downloads)

    def test_ip_change_invalidates_measurement(self):
        def measure(n, a, s):
            a.ipv4 = '192.168.1.99'
            return metric(a.ssid)
        self.quality.measure = measure
        self.assertFalse(self.assess().online)

    def test_high_loss_unknown_loss_and_jitter_do_not_pass(self):
        for change in ({'loss_pct': 20}, {'loss_pct': None}, {'jitter_ms': 80}, {'latency_ms': 500}):
            self.quality.measure = lambda n, a, s: replace(metric(a.ssid), **change)
            self.assertFalse(self.assess().stable)
        self.assertFalse(self.downloads)

    def test_worst_observation_is_used_not_best(self):
        rows = iter([replace(metric(self.adapter.ssid), loss_pct=2), metric(self.adapter.ssid), metric(self.adapter.ssid), metric(self.adapter.ssid)])
        self.quality.measure = lambda *args: next(rows)
        self.assertEqual(self.assess().loss_pct, 2)

    def test_download_failure_is_unknown_and_cannot_recommend(self):
        self.review.downloader.measure = lambda *args: (None, 'blocked endpoint')
        row = self.assess()
        self.assertTrue(row.stable)
        self.assertIsNone(row.download_mbps)
        self.assertFalse(self.review.eligible(row))

    def test_post_download_failure_rejects_candidate(self):
        rows = iter([metric(self.adapter.ssid)]*3+[replace(metric(self.adapter.ssid), online=False)])
        self.quality.measure = lambda *args: next(rows)
        self.assertFalse(self.assess().stable)

    def test_cancel_interrupts_observation(self):
        self.stop.cancelled = True
        self.assertIsNone(self.assess())
        self.assertFalse(self.downloads)

    def test_small_gain_never_prompts_and_unknown_baseline_is_not_zero(self):
        best = replace(metric('best'), download_mbps=11)
        current = replace(metric('current'), download_mbps=10)
        self.assertIn('优势不明显', self.review.reason(best, current))
        self.assertIn('未知', self.review.reason(best, replace(current, download_mbps=None)))
        self.assertIn('基线', self.review.reason(best, None))

    def test_large_gain_prompts_then_global_and_same_ssid_cooldowns_apply(self):
        best = replace(metric('best'), download_mbps=20)
        current = replace(metric('current'), download_mbps=10)
        self.assertEqual(self.review.reason(best, current), '')
        self.review.prompted('best')
        self.assertIn('冷却', self.review.reason(replace(best, ssid='other'), current))
        self.now += 901
        self.assertEqual(self.review.reason(replace(best, ssid='other'), current), '')
        self.assertIn('冷却', self.review.reason(best, current))
        self.now += 900
        self.assertEqual(self.review.reason(best, current), '')

    def test_rapid_but_unstable_or_too_slow_is_ineligible(self):
        for row in (replace(metric('x'), stable=False), replace(metric('x'), download_mbps=0.5),
                    replace(metric('x'), observation_seconds=59), replace(metric('x'), observations=2)):
            self.assertFalse(self.review.eligible(row))

    def test_download_switch_off_keeps_stability_evaluation(self):
        self.review.config['manual_download_enabled'] = 0
        row = self.assess()
        self.assertTrue(self.review.eligible(row))
        self.assertFalse(self.downloads)
        self.assertIsNone(row.download_mbps)


class DownloadTests(unittest.TestCase):
    def test_http_download_is_bound_and_reads_only_expected_payload(self):
        download = SmallDownload(DEFAULTS)
        wire = io.BytesIO(b'HTTP/1.1 200 OK\r\nContent-Length: 1048576\r\n\r\n' + b'x'*1048576)
        class Socket:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def settimeout(self, value): pass
            def connect(self, address): self.address = address
            def sendall(self, value): self.request = value
            def makefile(self, mode): return wire
        sock = Socket()
        download.context = SimpleNamespace(wrap_socket=lambda *args, **kwargs: sock)
        adapter = SimpleNamespace(index=29, ipv4='192.168.1.14')
        with patch('bandwidth.resolve', return_value='1.2.3.4') as resolve, patch('bandwidth.bound_socket', return_value=sock) as bound, patch('bandwidth.time.monotonic', side_effect=itertools.count(1000, 0.01)):
            speed, _ = download.sample(adapter, SimpleNamespace(is_set=lambda: False), DownloadBudget())
        self.assertGreater(speed, 0)
        self.assertEqual(resolve.call_args.args[:2], (29, '192.168.1.14'))
        self.assertEqual(bound.call_args.args[:2], (29, '192.168.1.14'))
        self.assertIn(b'bytes=1048576', sock.request)
        self.assertEqual(sock.address, ('1.2.3.4', 443))

    def test_dns_failure_has_no_default_route_or_proxy_fallback(self):
        download = SmallDownload(DEFAULTS)
        download.context = object()
        adapter = SimpleNamespace(index=29, ipv4='192.168.1.14')
        with patch('bandwidth.resolve', side_effect=OSError('no dns')), patch('bandwidth.bound_socket') as bound:
            result = download.sample(adapter, SimpleNamespace(is_set=lambda: False), DownloadBudget())
            self.assertIsNone(result[0])
            bound.assert_not_called()

    def test_budget_bounds_requests_including_failed_requests(self):
        budget = DownloadBudget()
        self.assertEqual(sum(budget.reserve(1024*1024) for _ in range(20)), 8)
        self.assertEqual(budget.remaining, 0)

    def test_two_samples_take_lower_value_and_reject_large_variance(self):
        download = SmallDownload(DEFAULTS)
        stop = SimpleNamespace(wait=lambda _: False)
        with patch.object(download, 'sample', side_effect=[(10, ''), (15, '')]):
            self.assertEqual(download.measure(None, stop, DownloadBudget())[0], 10)
        with patch.object(download, 'sample', side_effect=[(10, ''), (50, '')]):
            self.assertIsNone(download.measure(None, stop, DownloadBudget())[0])

    def test_no_request_after_cancel_or_exhausted_budget(self):
        download = SmallDownload(DEFAULTS)
        with patch('bandwidth.resolve') as resolve:
            for cancelled, size in [(True, 1024*1024), (False, 0)]:
                result = download.sample(None, SimpleNamespace(is_set=lambda: cancelled), DownloadBudget(size))
                self.assertIsNone(result[0])
            resolve.assert_not_called()
