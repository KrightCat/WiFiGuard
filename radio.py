"""Read-only Windows scan cache. No traffic, station identifiers or packet capture."""
from network_policy import allowed
from collections import Counter, deque
import re
import threading
import time


def band_channel(mhz):
    if mhz == 2484:
        return '2.4 GHz', 14
    if mhz == 5935:
        return '6 GHz', 2
    for start, end, base, band in ((2412,2472,2407,'2.4 GHz'),
                                   (5005,5895,5000,'5 GHz'),
                                   (5955,7115,5950,'6 GHz')):
        if start <= mhz <= end and (mhz-base) % 5 == 0:
            return band, (mhz-base)//5
    return '—', None


def matches(adapter, key):
    return key.casefold().strip('{}') in (adapter.name.casefold(),adapter.guid.casefold().strip('{}'))


def eligible(row, config, original):
    return (row['ssid'] != original and allowed(row, config)
            and row['signal'] >= config['minimum_signal_percent'])


def priority(row):
    # Heuristic for test order only. Co-channel AP count does not measure airtime.
    signal = row['signal']
    if row.get('dbm') is not None:
        signal = (signal + min(100,max(0,2*(row['dbm']+100))))/2
    return round(signal - min(15,(row.get('peers') or 0)*2)
                 - min(20,(row.get('spread') or 0)*1.5),1)


def shortlist(rows, config, original):
    pool = {r['ssid']:r for r in rows if eligible(r,config,original)}
    return sorted(pool,key=lambda name:(-priority(pool[name]),-pool[name]['signal'],name))[:5]


class RadioHistory:
    """Share samples between the dashboard and scout, in memory for up to 5 min."""
    def __init__(self):
        self.lock = threading.Lock()
        self.samples = {}

    def read(self,native,guid,rows):
        try:
            records = native.radio_snapshot(guid)
        except (OSError,ValueError,AttributeError):
            records = []
        return self.annotate(guid,rows,records)

    def annotate(self,guid,rows,records):
        counts = Counter(freq for _,_,freq,_ in records if freq)
        strongest = {}
        for name,dbm,freq,stamp in records:
            if name and (name not in strongest or (dbm or -200) > (strongest[name][0] or -200)):
                strongest[name] = dbm,freq,stamp
        now = time.monotonic()
        output = []
        with self.lock:
            for key, queue in list(self.samples.items()):
                while queue and now-queue[0][0] > 300:
                    queue.popleft()
                if not queue:
                    del self.samples[key]
            for r in rows:
                dbm,freq,stamp = strongest.get(r['ssid'],(None,0,0))
                band,channel = band_channel(freq)
                peers = counts[freq]-1 if freq else None
                spread, n = None, 0
                if dbm is not None and stamp:
                    key = guid,r['ssid'],freq
                    queue = self.samples.setdefault(key,deque(maxlen=12))
                    # Re-reading cached entries is not a new measurement.
                    if not queue or stamp > queue[-1][1]:
                        queue.append((now,stamp,dbm))
                    n = len(queue)
                    if n >= 2:
                        values = [v for _,_,v in queue]
                        spread = max(values)-min(values)
                output.append(dict(r,dbm=dbm,band=band,channel=channel,peers=peers,
                                   spread=spread,observations=n,frequency=freq))
        return output


def read_environment(native,history):
    adapters = native.adapters()
    result, errors = [], []
    for a in adapters:
        try:
            rows = history.read(native,a.guid,native.visible_networks(a.guid))
            if rows and not any(r['frequency'] for r in rows):
                errors.append(f'{a.name} 缺少信道数据')
            result.extend(dict(r,adapter_name=a.name,adapter_guid=a.guid,
                               connected=a.state == 1 and a.ssid == r['ssid']) for r in rows)
        except (OSError,RuntimeError) as exc:
            errors.append(f'{a.name} 读取失败 {exc}')
    return adapters,result,errors
