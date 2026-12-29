"""One physical route and one counter baseline at a time, independent of Wi-Fi monitoring."""
from traffic_source import TrafficSource
from winwifi import TrafficCounters


class TrafficMeter:
    def __init__(self, source=None, counters=None):
        self.source = source or TrafficSource()
        self.counters = counters or TrafficCounters()
        self.previous = None

    def read(self):
        selected = self.source.current()
        if selected != self.previous:
            self.counters.previous.clear()
            self.previous = selected
        rates = None
        if selected:
            try:
                rates = self.counters.sample(selected[0])
            except OSError:
                self.counters.previous.clear()
        return selected, getattr(self.source, 'kind', '') if selected else '', rates
