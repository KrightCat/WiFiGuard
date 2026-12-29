"""Report only Wi-Fi association failures. An Internet or DHCP failure is separate."""
from network_policy import connect_candidate
from winwifi import NetworkUnavailable


def join(native, guid, ssid, emit, password=None, *, config=None, scope=None):
    try:
        if config is not None:
            connect_candidate(native, guid, ssid, config, scope)
        elif password is None:
            native.connect_open(guid, ssid)
        else:
            native.connect_open(guid, ssid, password)
    except (OSError, NetworkUnavailable):
        emit('link_failed', guid)
        raise


def link_timeout(native, guid, ssid, emit):
    try:
        card = next((a for a in native.adapters() if a.guid == guid), None)
    except OSError:
        card = None
    if card and card.state == 1 and card.ssid == ssid:
        return RuntimeError('已连上 Wi-Fi，等待可用 IPv4 地址超时')
    if card and card.state == 4:
        emit('link_failed', guid)
    return RuntimeError('未能建立目标 Wi-Fi 连接，请检查信号和网卡状态')
