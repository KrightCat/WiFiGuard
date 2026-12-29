"""Explicit SSID protection, independent of signal, Internet probes and network filters."""
import time


def connected_hotspot(adapters, config):
    names = config.get('protected_hotspot_ssids', [])
    matches = [a for a in adapters if a.state == 1 and a.ssid in names]
    preferred = (config.get('hotspot_interface') or config['scout_interface']).casefold().strip('{}')
    return next((a for a in matches if a.name.casefold() == preferred or a.guid.casefold() == preferred),
                matches[0] if matches else None)


class HotspotStop:
    """Latch cancellation for this operation if a protected SSID appears."""
    def __init__(self, stop, native, config, control=None):
        self.stop, self.native, self.config, self.control = stop, native, config, control
        self.blocked = False
        self.checked = -1e12

    def is_set(self):
        if self.stop.is_set() or self.blocked or (self.control and (self.control.hotspot_active or self.control.game_active)):
            return True
        if time.monotonic()-self.checked >= 0.25:
            self.checked = time.monotonic()
            self.blocked = connected_hotspot(self.native.adapters(), self.config) is not None
            if self.blocked and self.control:
                self.control.protect_hotspot(True)
        return self.blocked

    def wait(self, seconds):
        end = time.monotonic()+seconds
        while not self.is_set():
            left = end-time.monotonic()
            if left <= 0:
                break
            self.stop.wait(min(0.1, left))
        return self.is_set()
