"""Explicit, temporary Windows Wi-Fi preference. No WLAN connect/disconnect calls."""
from dataclasses import dataclass, asdict
import ipaddress

from controller import link_key
from hotspot import connected_hotspot
from winwifi import Native, InstanceLock, is_admin, validate_layouts


@dataclass(frozen=True)
class Choice:
    link: tuple
    peer: tuple
    name: str
    ssid: str
    ipv4: str
    swapped: bool
    current: bool
    blocked: str

    def action(self, preferred, reason):
        """Both interfaces stay selectable. No auto-connect on an idle card."""
        if reason:
            return 'blocked'
        if self.blocked:
            return 'nearby' if self.link[2] != 1 else 'wait'
        if self.current and preferred and preferred.link == self.link:
            return 'keep'
        return 'select'


def usable(adapter):
    try:
        address = ipaddress.IPv4Address(adapter.ipv4)
    except (TypeError, ValueError):
        return False
    return (adapter.state == 1 and bool(adapter.ssid)
            and not (address.is_unspecified or address.is_loopback or address.is_link_local))


def configured_pair(engine, rows):
    pair = engine.select_roles(rows)
    return pair[::-1] if engine.config.get('hotspot_interface') else pair


def inspect_pair(engine, native):
    """Read both roles from the original configuration, never infer roles from list order."""
    usb = native.phone_usb()
    rows = native.adapters()
    best = native.best_interface()
    route = next((a.name for a in rows if a.index == best), '')
    if not route and best is not None:
        other = native.interface_details(best)
        route = other.name if other else f'接口 {best}'
    reason = ''
    if usb:
        reason = f'USB 共享已接通（{usb}），暂停 Wi-Fi 监控与切换。'
    elif connected_hotspot(rows, engine.config):
        reason = '手机热点保护中，暂不切换。'
    try:
        first, second = configured_pair(engine, rows)
    except RuntimeError as exc:
        return route, (), reason or str(exc)
    if not reason and best is not None and best not in (first.index, second.index):
        reason = f'Windows 当前通过 {route} 上网，暂不接管其他网卡或隧道。'
    choices = []
    for target, peer in ((first, second), (second, first)):
        blocked = reason
        if not blocked and not usable(target):
            blocked = '未连接 Wi-Fi' if target.state != 1 else '尚未取得可用 IPv4'
        choices.append(Choice(link_key(target), (peer.guid, peer.index), target.name, target.ssid,
                              target.ipv4, target is second, best == target.index, blocked))
    return route, tuple(choices), reason


def validate_choice(engine, native, choice):
    if engine.stop.is_set():
        raise RuntimeError('已取消切换')
    _, choices, reason = inspect_pair(engine, native)
    if reason:
        raise RuntimeError(reason)
    for option in choices:
        if (option.link, option.peer, option.swapped) == (choice.link, choice.peer, choice.swapped):
            if option.blocked:
                raise RuntimeError(option.blocked)
            return
    raise RuntimeError('网卡、网络或地址已变化，请确认当前连接后重试')


def prefer(engine, native, choice, journal, *, changed=None):
    """Called with InstanceLock held. The caller owns the journal even on failure."""
    validate_choice(engine, native, choice)
    pair = configured_pair(engine, native.adapters())
    target, peer = pair[::-1] if choice.swapped else pair
    if link_key(target) != choice.link or (peer.guid, peer.index) != choice.peer:
        raise RuntimeError('网卡已变化，请重新选择')
    engine.status(f'正在通过 {target.name} 验证 {target.ssid} 的联网情况…')
    if not engine.probe.check(target, engine.stop).ok:
        raise RuntimeError(f'{target.name} 联网验证失败，未更改优先级')
    validate_choice(engine, native, choice)
    journal.save([target, peer])
    for card, metric in ((target, 10), (peer, 5000)):
        validate_choice(engine, native, choice)
        if changed is not None:
            changed.add(card.guid)
        engine.set_priority(native, card, metric)
    for _ in range(10):
        validate_choice(engine, native, choice)
        if native.best_interface() == target.index:
            break
        if engine.stop.wait(0.2):
            raise RuntimeError('已取消切换')
    else:
        raise RuntimeError('Windows 未选用目标网卡，正在还原优先级')
    if not engine.probe.check(target, engine.stop).ok:
        raise RuntimeError('切换后联网验证失败，正在还原优先级')
    validate_choice(engine, native, choice)
    if native.best_interface() != target.index:
        raise RuntimeError('Windows 出口再次变化，正在还原优先级')
    rows = [asdict(a) for a in native.adapters()]
    cfg = engine.default_config
    engine.config = cfg
    if choice.swapped:
        engine.config = dict(cfg, primary_interface=cfg['scout_interface'],
                             scout_interface=cfg['primary_interface'],
                             hotspot_interface=cfg['scout_interface'])
    engine.chosen_link = choice.link
    engine.emit('preferred', choice)
    engine.roles(target, peer)
    engine.emit('adapters', rows)
    engine.log(f'已核对 Windows IPv4 出口为 {target.name}（{target.ssid}），另一张 Wi-Fi 为 {peer.name}。')
    return target


def change_running(engine, native, choice, journal):
    """Switch inside the same engine lock, after the old scout has joined."""
    held = journal.saved
    changed = set()
    try:
        before = engine.select_roles(native.adapters())
        return prefer(engine, native, choice, journal, changed=changed)
    except (RuntimeError, OSError) as exc:
        if changed and held:
            # A live session always owns 10/5000. Never use a recycled index.
            for old, metric in zip(before, (10, 5000)):
                current = engine.snapshot(native, old.guid)
                if not current or old.index != current.index:
                    raise RuntimeError('网卡已移除，保留优先级恢复记录') from exc
                engine.set_priority(native, current, metric)
        elif not held and journal.saved:
            journal.restore()
        engine.emit('priority_error', str(exc))
        return None


def run_preferred(engine, choice, start_monitor):
    """Hold the original metrics once, including transfer to the monitoring worker."""
    from engine import MetricJournal
    validate_layouts()
    if not is_admin():
        raise RuntimeError('需要管理员权限才能更改 Windows 网卡优先级')
    with InstanceLock(), Native() as native:
        journal = MetricJournal(engine.root / 'runtime' / 'metrics.json', native, engine.emit)
        if journal.path.exists():
            raise RuntimeError('还有上次未还原的优先级，请先恢复设置')
        try:
            target = prefer(engine, native, choice, journal)
            if not start_monitor.is_set():
                engine.status(f'Windows 已优先使用 {target.name} · 尚未开始监控')
            while not engine.stop.is_set():
                request = engine.control.priority_request
                if request:
                    engine.control.priority_request = None
                    updated = change_running(engine, native, request, journal)
                    if updated:
                        target, choice = updated, request
                        engine.status(f'Windows 已优先使用 {target.name} · 尚未开始监控')
                if start_monitor.is_set():
                    engine.initial_journal = journal
                    return engine.run_monitor()
                if engine.stop.wait(1):
                    break
                if engine.control.priority_request:
                    continue
                if native.phone_usb():
                    engine.log('USB 共享接通，结束临时主用设置。')
                    break
                rows = native.adapters()
                if (connected_hotspot(rows, engine.config) or
                        not any(link_key(a) == choice.link for a in rows) or
                        not any((a.guid, a.index) == choice.peer for a in rows) or
                        native.best_interface() != target.index):
                    engine.log('网络或出口已改变，结束临时主用设置。')
                    break
            return True
        finally:
            if journal.saved and journal.path.exists():
                journal.restore()
