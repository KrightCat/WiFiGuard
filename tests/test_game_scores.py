"""Isolated game-score cache tests. No device or engine calls."""
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from game_scores import GameScores


class GameScoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pattern = re.compile(r'(?i)Lab-[0-9]{3}-AP')
        self.clock = self.enterContext(patch('game_scores.time.time', return_value=100000))
        self.book = GameScores(self.root, self.pattern)
        self.path = self.root / 'runtime' / 'game-scores.json'
        self.row = dict(ssid='Lab-319-AP', score=79.5, download_mbps=24, measured_at=99998,
                        online=True, adapter_guid='unused', note='unused')

    def test_upgrade_uses_recent_valid_scores_and_respects_newer_failures(self):
        self.path.parent.mkdir()
        self.clock.return_value = 1800000000
        with patch('game_scores.time.mktime',return_value=1799999999):
            self.path.with_name('WiFiGuard.log').write_text(
                '2026-12-23 12:10:01,663 比较 Lab-430-AP：可上网，参考分 89.9；验证\n'
                '2026-12-23 12:10:02,562 比较 Lab-329-AP：可上网，参考分 98；验证\n'
                '2026-12-23 12:10:03,561 比较 Lab-329-AP 未完成：超时\n'
                '2026-12-23 12:10:04,562 比较 Guest-329：可上网，参考分 97；验证\n', encoding='utf8')
            self.assertEqual(self.book.scores(), {'Lab-430-AP':89.9})
            self.clock.return_value += 43200
            self.assertEqual(self.book.scores(), {})

    def test_primary_survey_updates_existing_monitor_and_only_keeps_three_fields(self):
        self.assertEqual(self.book.scores(), {})
        survey = GameScores(self.root, self.pattern)
        self.book.record(dict(self.row, ssid='Lab-320-AP', score=90, download_mbps=None))
        survey.record(self.row)
        self.assertEqual(self.book.scores(), {'Lab-320-AP': 90.0, 'Lab-319-AP': 99.5})
        saved = json.loads(self.path.read_text(encoding='utf8'))
        self.assertEqual(len(saved), 2)
        self.assertTrue(all(set(row) == {'ssid', 'score', 'measured_at'} for row in saved))

    def test_latest_result_wins_and_offline_removes(self):
        self.book.record(self.row)
        self.book.record(dict(self.row, score=5, measured_at=99999, download_mbps=2))
        self.book.record(dict(self.row, online=False))
        self.assertEqual(self.book.scores(), {'Lab-319-AP': 7.0})
        self.book.record(dict(self.row, measured_at=100000, online=False))
        self.assertEqual(GameScores(self.root, self.pattern).scores(), {})

    def test_maximum_age_and_maximum_count(self):
        for number in range(65):
            self.book.record(dict(self.row, ssid=f'Lab-{number:03}-AP', measured_at=99000+number))
        self.assertEqual(len(self.book.scores()), 64)
        self.assertNotIn('Lab-000-AP', self.book.scores())
        self.assertEqual(len(json.loads(self.path.read_text(encoding='utf8'))), 64)
        self.clock.return_value += 43200
        self.assertEqual(self.book.scores(), {})

    def test_damaged_cache_and_invalid_rows_are_ignored(self):
        self.path.parent.mkdir()
        for text in ('{', 'null', '[{"ssid":"Lab-319-AP","measured_at":99998,"score":NaN},null]'):
            self.path.write_text(text, encoding='utf8')
            self.assertEqual(self.book.scores(), {})
        for updates in [dict(ssid='Guest-319'), dict(ssid='Hotel'), dict(measured_at=1),
                        dict(measured_at=100001), dict(score=float('nan')), dict(score=True),
                        dict(download_mbps='20'), dict(online='false')]:
            self.book.record(dict(self.row, **updates))
        self.assertEqual(self.book.scores(), {})
        self.book.record(self.row)
        self.assertEqual(self.book.scores(), {'Lab-319-AP': 99.5})

    def test_failed_replace_preserves_disk_and_pending_updates(self):
        self.book.record(self.row)
        before = self.path.read_bytes()
        with patch('game_scores.os.replace', side_effect=PermissionError):
            self.book.record(dict(self.row, online=False, measured_at=99999))
            self.assertEqual(self.book.scores(), {})
            self.assertEqual(self.path.read_bytes(), before)
            self.assertEqual(list(self.path.parent.glob('*.tmp')), [])
        self.book.record(dict(self.row, ssid='Lab-320-AP'))
        self.assertEqual(GameScores(self.root, self.pattern).scores(), {'Lab-320-AP': 99.5})

    def test_unreadable_cache_does_not_block_fresh_scores(self):
        with patch.object(Path, 'open', side_effect=PermissionError):
            self.book.record(self.row)
            self.assertEqual(self.book.scores(), {'Lab-319-AP': 99.5})
