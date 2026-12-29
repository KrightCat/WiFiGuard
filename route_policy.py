"""Allow interface-bound Wi-Fi checks alongside an explicitly chosen VPN tunnel."""


def pause_reason(native, primary, scout, config=None):
    best = native.best_interface()
    if best in (None, primary.index, scout.index):
        return ""
    try:
        interface = native.interface_details(best)
        config = config or {}
        name = config.get('tunnel_interface', '').casefold()
        description = config.get('tunnel_description', '').casefold()
        if (name and description and interface is not None and interface.name.casefold() == name
                and interface.description.casefold() == description):
            if any(native.ipv4_forwarding(a.index) for a in (primary, scout)):
                return "TUN 已开启，但实体 Wi-Fi 网卡启用了 IPv4 转发；暂停比较，请检查网络共享设置"
            # DNS and TLS sockets bind both source IP and IP_UNICAST_IF.
            # This only permits those existing probes; no tunnel/routes are changed.
            return ""
    except (OSError, RuntimeError, AttributeError):
        return "无法核实当前出口或网卡转发状态，暂缓比较并自动重试"
    return "其他网卡/VPN 正在上网，暂缓 Wi-Fi 比较并自动重试"
