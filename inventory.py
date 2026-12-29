"""按网卡展示所有可见 SSID。仅读列表，不会连接网络。"""
from network_policy import name_pattern
from dataclasses import asdict


def scan_inventory(native, config, stop, active_scan=True):
    from winwifi import ERROR_NDIS_DOT11_POWER_STATE_INVALID
    adapters = native.adapters()
    errors = {}
    radio_off = []
    if active_scan:
        for adapter in adapters:
            if stop.is_set():
                break
            try:
                native.scan(adapter.guid)
            except OSError as exc:
                errors[adapter.guid] = str(exc)
        stop.wait(config["scan_wait_seconds"])
        # A USB interface can appear or disappear while Windows scans.
        adapters = native.adapters()
    rows = []
    for adapter in adapters:
        try:
            visible = native.visible_networks(adapter.guid)
            rows.extend({**row, "adapter_guid": adapter.guid, "adapter_name": adapter.name,
                         "connected": adapter.state == 1 and adapter.ssid == row["ssid"]} for row in visible)
        except OSError as exc:
            errors[adapter.guid] = str(exc)
            if ((getattr(exc, "winerror", 0) or 0) & 0xffffffff) == ERROR_NDIS_DOT11_POWER_STATE_INVALID:
                radio_off.append(adapter.guid)
    return {"adapters": [asdict(a) for a in adapters], "rows": rows, "errors": errors,
            "radio_off": radio_off}


def read_inventory(native, config, stop, active, lock):
    # Only active scanning competes with candidate tests. Cached reads use
    # their own WLAN handle and need not wait for a whole comparison round.
    acquired = active and lock.acquire(blocking=False)
    try:
        data = scan_inventory(native, config, stop, acquired)
        data["cached_busy"] = active and not acquired
        return data
    finally:
        if acquired:
            lock.release()


def selected_status(selected, rows, config):
    """Explain the scout's eligibility without connecting or inventing measurements."""
    scout = config['scout_interface'].casefold().strip('{}')
    statuses = {}
    for ssid in sorted(selected):
        found = [r for r in rows if r['ssid'] == ssid and not r.get('missing')]
        local = [r for r in found if scout in
                 (r['adapter_name'].casefold(), r['adapter_guid'].casefold().strip('{}'))]
        allowed = [r for r in local if r['connectable'] and (r['open'] or r.get('profile'))]
        if not name_pattern(config).fullmatch(ssid) or ssid in config['protected_hotspot_ssids']:
            state = '设置已排除'
        elif not found:
            state = '暂未发现'
        elif not local:
            state = '仅其他网卡可见'
        elif not allowed:
            state = '需凭据或不可连接'
        elif max(r['signal'] for r in allowed) < config['minimum_signal_percent']:
            state = '信号偏弱'
        else:
            state = '可检测'
        statuses[ssid] = state
    return statuses


def display_rows(selected, rows):
    result = list(rows)
    seen = {r['ssid'] for r in rows}
    for ssid in sorted(set(selected) - seen):
        result.append(dict(ssid=ssid, signal=0, open=False, connectable=False,
                           security='未知', adapter_name='暂未发现', adapter_guid='', missing=True))
    return result
