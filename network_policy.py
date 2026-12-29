"""One trust policy for background probes, failover, game standby and surveys."""
from __future__ import annotations

from fnmatch import translate
from functools import lru_cache
import re


@lru_cache(maxsize=64)
def _compile(value):
    # Only * and ? are wildcards. Brackets in a real SSID are literal.
    expression = translate(value.replace('[', '[[]')) if value else r'(?s:.+)'
    return re.compile(expression, re.IGNORECASE)


def name_pattern(config):
    return _compile(config.get('ssid_filter', ''))


def trusted_open(config, ssid, scope=None):
    # Trust is always an exact, case-sensitive choice. A wildcard is only a filter.
    if ssid in config.get('protected_hotspot_ssids', ()):
        return False
    return (ssid in config.get('trusted_open_ssids', ())
            or (scope is not None and scope.mode == 'fast' and ssid in scope.selected))


def allowed(row, config, scope=None):
    ssid = row.get('ssid')
    return bool(ssid and row.get('connectable') and name_pattern(config).fullmatch(ssid)
                and (scope is None or scope.mode != 'fast' or ssid in scope.selected)
                and ssid not in config.get('protected_hotspot_ssids', ())
                and (row.get('profile') or (row.get('open') and trusted_open(config, ssid, scope))))


def connect_candidate(native, guid, ssid, config, scope=None):
    """Require the correct profile on the actual target adapter at connection time."""
    if not ssid or not name_pattern(config).fullmatch(ssid) or ssid in config.get('protected_hotspot_ssids', ()):
        raise ValueError('网络不在当前候选范围内')
    if scope is not None and scope.mode == 'fast' and ssid not in scope.selected:
        raise ValueError('手动模式仅连接勾选的网络')
    if trusted_open(config, ssid, scope):
        return native.connect_open(guid, ssid)
    return native.connect_saved(guid, ssid)


def choose_roles(config, adapters):
    """Resolve missing roles once. Never substitute a missing, explicitly configured card."""
    keys = ('primary_interface', 'scout_interface')
    if all(config.get(k) for k in keys):
        return config
    taken = {config.get(k, '').casefold().strip('{}') for k in keys} - {''}
    cards = sorted((a for a in adapters
                    if a.name and not taken.intersection((a.name.casefold(), a.guid.casefold().strip('{}')))),
                   key=lambda a: (not (a.state == 1 and a.ipv4), a.state != 1, a.index, a.name.casefold()))
    values = dict(config)
    for key in keys:
        if not values.get(key) and cards:
            values[key] = cards.pop(0).name
    return values


def restore_connection(native, guid, ssid, config):
    # A previous connection can lie outside the current filter. Do not fall back
    # to an unconfirmed open network when a Windows profile has disappeared.
    if trusted_open(config, ssid):
        return native.connect_open(guid, ssid)
    return native.connect_saved(guid, ssid)
