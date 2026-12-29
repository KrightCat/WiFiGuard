"""Recent online measurements for ordering emergency candidates, never for authorization."""
import json
import os
import re
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace

from primary_survey import rank


_MAX_AGE = 12 * 60 * 60
_LIMIT = 64
_LOCK = threading.Lock()  # Monitor and primary survey use separate Engine instances.


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def _recent(rows):
    return dict(sorted(rows.items(), key=lambda item: item[1][0], reverse=True)[:_LIMIT])


class GameScores:
    def __init__(self, root, pattern):
        self.path = Path(root) / 'runtime' / 'game-scores.json'
        self.pattern = pattern
        self.pending = {}

    def _valid(self, name, stamp, now):
        return (isinstance(name, str) and 0 < len(name) <= 32 and self.pattern.fullmatch(name)
                and _number(stamp, now - _MAX_AGE, now))

    def _previous_scores(self, now):
        """5.14 only kept reference scores in the application log. Never infer a password or eligibility."""
        try:
            with self.path.with_name('WiFiGuard.log').open('rb') as stream:
                stream.seek(max(0, stream.seek(0, 2) - 262144))
                lines = stream.read().decode('utf-8', 'replace').splitlines()
        except OSError:
            return {}
        rows = {}
        for line in lines:
            match = re.match(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d{3} 比较 (.{1,32}?)'
                             r'(?:：可上网，参考分 (\d{1,3}(?:\.\d{1,3})?)；|：不可上网，| 未完成：)', line)
            if not match:
                continue
            date, name, score = match.groups()
            try:
                stamp = time.mktime(time.strptime(date, '%Y-%m-%d %H:%M:%S'))
            except (OSError, ValueError, OverflowError):
                continue
            if self._valid(name, stamp, now):
                if score and float(score) <= 100:
                    rows[name] = (stamp, float(score))
                else:
                    rows.pop(name, None)
        return _recent(rows)

    def _load(self, now):
        # Re-read at the point of use, including results from a later survey.
        try:
            with self.path.open('rb') as stream:
                raw = stream.read(65537)
            data = json.loads(raw) if len(raw) <= 65536 else []
        except FileNotFoundError:
            return self._previous_scores(now)
        except (ValueError, RecursionError):
            data = []
        rows = {}
        for row in data if isinstance(data, list) else ():
            if not isinstance(row, dict):
                continue
            name, stamp, score = row.get('ssid'), row.get('measured_at'), row.get('score')
            if self._valid(name, stamp, now) and _number(score, 0, 120):
                if name not in rows or stamp >= rows[name][0]:
                    rows[name] = (stamp, float(score))
        return rows

    def _save(self, rows):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = [dict(ssid=name, measured_at=stamp, score=score)
                for name, (stamp, score) in _recent(rows).items()]
        with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix='game-scores-', suffix='.tmp',
                                         delete=False) as stream:
            temporary = Path(stream.name)
        try:
            temporary.write_text(json.dumps(data, separators=(',', ':')), encoding='utf-8')
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def _snapshot(self, now, update=None):
        with _LOCK:
            writable = True
            try:
                rows = self._load(now)
            except OSError:
                rows, writable = {}, False
            if update:
                name, stamp, score = update
                if name not in self.pending or stamp >= self.pending[name][0]:
                    self.pending[name] = (stamp, score)
            self.pending = _recent({s: item for s, item in self.pending.items()
                                    if self._valid(s, item[0], now)})
            for name, (stamp, score) in self.pending.items():
                if name in rows and rows[name][0] > stamp:
                    continue
                if score is None:
                    rows.pop(name, None)
                else:
                    rows[name] = (stamp, score)
            if update and writable:
                try:
                    self._save(rows)
                except OSError:
                    pass  # A read-only installation can still use this session's results.
                else:
                    self.pending.clear()
            return _recent(rows)

    def record(self, row):
        if not isinstance(row, dict):
            return
        now = time.time()
        name, stamp = row.get('ssid'), row.get('measured_at')
        if not self._valid(name, stamp, now) or type(row.get('online')) is not bool:
            return
        score = None
        if row['online']:
            value, speed = row.get('score'), row.get('download_mbps')
            if not _number(value, 0, 100) or (speed is not None and not _number(speed, 0, 1e9)):
                return
            score = float(rank(SimpleNamespace(score=value, download_mbps=speed)))
        self._snapshot(now, (name, stamp, score))

    def scores(self):
        return {name: score for name, (_, score) in self._snapshot(time.time()).items()}
