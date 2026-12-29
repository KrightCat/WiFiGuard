"""Settings bridge. Only the task scheduler calls leave the Tk thread."""
from __future__ import annotations

from concurrent.futures import Future
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Thread

from engine import DEFAULTS, load_config
from startup import silent_at_logon, startup_task


EDITABLE = set(DEFAULTS)


def _busy(app):
    return bool(app.busy() or app.scanning)


def _preferences(app):
    values = app.preferences
    return dict(close_action=values.get('close_action', 'ask'),
                auto_monitor=values.get('auto_monitor') is True,
                silent_at_logon=silent_at_logon(values),
                usb_rescan=values.get('usb_rescan', True) is True)


def _read(app, current, startup, saved):
    return dict(config={k: v for k, v in current.items() if k in EDITABLE},
                preferences=_preferences(app), startup=startup, saved=saved,
                busy=_busy(app), admin=app.admin,
                adapters=list(app.adapter_names.values()))


def _checked_preferences(app, data):
    prefs = _preferences(app)
    if not isinstance(data, dict) or data.keys() - prefs.keys():
        raise ValueError('未知的常规设置')
    prefs.update(data)
    if prefs['close_action'] not in ('ask', 'exit', 'tray'):
        raise ValueError('请选择有效的关闭方式')
    if any(type(v) is not bool for k, v in prefs.items() if k != 'close_action'):
        raise ValueError('请检查常规设置中的开关')
    return prefs


def _save(app, values, preferences, initial, temporary, config_path):
    changed = values != initial
    if changed:
        if _busy(app):
            raise RuntimeError('请先停止监控或等待当前任务结束，再修改网络参数。')
        if load_config(config_path) != initial:
            raise RuntimeError('配置已被修改，请重新打开设置。')
    old = app.preferences
    update_preferences = preferences != _preferences(app)
    if update_preferences:
        app.preferences = dict(old, **preferences)
        try:
            app.save_preferences()
        except Exception:
            app.preferences = old
            raise
    if changed:
        try:
            os.replace(temporary, config_path)
        except Exception:
            if update_preferences:
                app.preferences = old
                app.save_preferences()
            raise
        app.cfg = values
        app.primary_name = values['primary_interface']
        app.scout_name = values['scout_interface']
        app.active_primary_guid = None
        app.role_primary_text.set('主用  ' + app.primary_name)
        app.role_scout_text.set('检测  ' + app.scout_name)
        app.roles_text.set(app.role_primary_text.get() + '\n' + app.role_scout_text.get())
        app.apply_adapters(app.last_adapters, from_inventory=True)
        app.render_networks()
        app.render_results()
    app.status_text.set('设置已应用' + (' · 新参数将在下次开始监控时使用' if changed else ''))


def _request(app, action, data):
    """Yield only the requested login task operation. Validate before any writes."""
    path = Path(app.base) / 'config.json'
    config = load_config(path)
    if action == 'settings':
        try:
            current = getattr(app, '_glass_startup', False) if app.headless else (yield None)
        except Exception as exc:
            app.log(f'无法读取开机自启状态，其他选项仍可修改。{exc}')
            current = None
        app._glass_startup = current
        return _read(app, config, current, False)
    if action != 'saveSettings':
        raise ValueError('无效的设置操作')
    patch = data.get('config', {})
    if not isinstance(patch, dict) or patch.keys() - EDITABLE:
        raise ValueError('存在不支持的网络参数')
    new_prefs = _checked_preferences(app, data.get('preferences', {}))
    current = getattr(app, '_glass_startup', None)
    requested = data.get('startup', current)
    if requested is not None and type(requested) is not bool:
        raise ValueError('开机自启开关状态无效')
    toggle = requested is not None and current != requested
    if toggle and current is None:
        raise RuntimeError('尚未读取开机自启状态，请重新打开设置。')
    if toggle and not app.admin:
        raise RuntimeError('修改开机自启需要以管理员身份运行。')
    # Reuse the engine's typed, bounded validation including the exact SSID byte limits.
    with NamedTemporaryFile(dir=path.parent / 'runtime', suffix='.json',
                            prefix='glass-config-', delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_text(json.dumps(dict(config, **patch), ensure_ascii=False,
                                        allow_nan=False, indent=2), encoding='utf-8')
        values = load_config(temporary)
        if _busy(app) and values != config:
            raise RuntimeError('请先停止监控或等待当前任务结束，再修改网络参数。')
        if toggle and not app.headless:
            if (yield requested) != requested:
                raise RuntimeError('未能确认开机自启状态，请重新打开设置。')
        try:
            _save(app, values, new_prefs, config, temporary, path)
        except Exception:
            if toggle and not app.headless:
                try:
                    yield current
                except Exception as rollback:
                    app._glass_startup = None
                    raise RuntimeError('保存失败，开机自启未能还原，请重新检查。') from rollback
            raise
        if toggle:
            app._glass_startup = requested
        return _read(app, values, app._glass_startup if toggle else current, True)
    finally:
        temporary.unlink(missing_ok=True)


def dispatch(app, action, data, callback, *, _sync=False):
    """Return a single message via callback on Tk. Never call Tk from the worker."""
    request = _request(app, action, data)
    def step(result=None, error=None):
        reply = dict(type='settings', request=data.get('request'))
        try:
            operation = request.throw(error) if error else request.send(result)
        except StopIteration as done:
            callback(dict(reply, ok=True, **done.value))
            return
        except Exception as exc:
            callback(dict(reply, ok=False, error=str(exc)[:320]))
            return

        future = Future()
        def run():
            try:
                future.set_result(startup_task(app.base, operation))
            except Exception as exc:
                future.set_exception(exc)
        def poll():
            if not future.done():
                app.root.after(50, poll)
            elif future.exception():
                step(error=future.exception())
            else:
                step(result=future.result())
        if _sync:
            run()
        else:
            Thread(target=run, name='wifi-startup-task', daemon=True).start()
        poll()
    step()


def handle(app, action, data):
    """Synchronous variant for tests and non-interactive callers."""
    reply = []
    dispatch(app, action, data, reply.append, _sync=True)
    return reply[0]
