"""Tray presentation and action guards. Read the UI state on Tk's thread only."""
from __future__ import annotations


_MODES = {'stable': '自动模式', 'quick': '快速模式', 'fast': '手动模式'}
_TASKS = {'check': '检测主连接', 'connect': '正在连接', 'survey': '评测中',
          'restore': '正在还原', 'priority': '切换网卡'}


def _controls(app):
    """Derive both the displayed command and its validity from the same state."""
    def control(status, tone, toggle='', label='', reason='', assess=False):
        return dict(status=status, tone=tone, toggle=toggle, label=label or status,
                    disabledReason=reason, canAssess=assess)

    # The GUI leaves task_kind and the stop event set after processing "done".
    # Until the worker is cleared on the Tk thread it still owns the current job.
    busy = app.busy()
    task = app.task_kind if busy else ''
    if app.closing:
        return control('正在退出', 'busy', reason='等待后台任务结束')
    if busy and app.stop.is_set():
        return control('正在停止', 'busy', label='正在停止…', reason='请等待当前任务结束')
    if getattr(app, '_connection_wait', False):
        return control('等待连接', 'busy', reason='正在准备单独连接')
    if app.survey and not app.survey.finished:
        return control('评测中', 'busy', reason='请在主窗口查看或取消逐网评测')
    if app.preference_pending:
        return control('切换网卡', 'busy', reason='正在验证目标网卡')
    # An established temporary Wi-Fi priority can be promoted to monitoring
    # without changing the selected primary (App.begin's "promote" path).
    pinned = task == 'priority' and bool(app.preferred)
    if busy and task != 'monitor' and not pinned:
        return control(_TASKS.get(task, '任务进行中'), 'busy', reason='请等待当前任务结束')
    if not busy and app.startup_pending:
        return control('准备启动', 'wait', 'cancel', '取消自动启动')

    mode = app.mode_var.get()
    # This only opens the chooser. Each individual test still has its own guards.
    assess = not (app.survey or app.radio_panel or app.proposal or app.scanning
                  or app.usb_pause or app.hotspot_active or app.device_wait) and any(
        app.buttons[key].enabled
        for key in ('review' if mode == 'stable' else 'compare', 'survey', 'check')
    )

    if task == 'monitor':
        if app.usb_pause:
            return control('监控已暂停', 'wait', 'stop', '停止监控')
        if getattr(app, 'game_pause', False):
            name = getattr(getattr(app, 'control', None), 'game_name', '') or '游戏'
            phase = getattr(app, 'game_standby', '').partition(' · ')[0]
            state = {'准备备用': '预连中', '备用重试': '备用重试', '等待候选': '等待候选',
                     '备用就绪': '备用就绪', '已接管': '已接管'}.get(phase, '保护中')
            if getattr(app, 'game_repair', ''):
                state = '恢复网络中'
            return control(f'{name} {state}', 'wait', 'stop', '停止监控')
        if app.hotspot_active:
            return control('热点保护', 'wait', 'stop', '停止监控')
        if app.device_wait:
            return control('等待网卡', 'wait', 'stop', '停止监控')
        return control('监控中', 'ok', 'stop', '停止监控', assess=assess)

    status = '主卡已指定' if pinned else ('已停止' if app.stop.is_set() else '未监控')
    if not app.admin:
        return control(status, 'idle', label='需管理员权限',
                       reason='请在主窗口点击管理员启动', assess=assess)
    if mode == 'fast' and not app.selected:
        return control(status, 'idle', label='请先勾选网络',
                       reason='手动模式需要在主窗口勾选网络', assess=assess)
    return control(status, 'idle', 'start', app.buttons['monitor'].text, assess=assess)


def snapshot(app):
    """Return just the menu data, without enumerating adapters or polling Windows."""
    active = app.primary_index is not None and bool(app.primary_ssid)
    signal = app.main_panel.level if active else None
    return dict(_controls(app), mode=_MODES[app.mode_var.get()], adapter=app.primary_name,
                ssid=app.primary_ssid if active else '',
                signal=None if signal is None else min(100, max(0, int(signal))),
                trafficName=app.traffic_name, trafficKind=app.traffic_kind if app.traffic_name else '',
                samples=[list(pair) if pair is not None else None
                         for pair in app.traffic_chart.samples] if app.traffic_name else [])


def can_execute(app, action):
    """Validate again at dispatch. Never reinterpret an outdated stop as a start."""
    if app.closing or not isinstance(action, str) or not action:
        return False
    if action in ('show', 'settings', 'logs', 'exit'):
        return True
    state = _controls(app)
    if action == 'assess':
        return state['canAssess']
    return action == state['toggle']
