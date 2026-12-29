"""Desktop presentation for the existing WiFiGuard controller, tray and worker queues."""
from collections import deque, OrderedDict
from datetime import datetime
import json
import os
from pathlib import Path
import time
import threading
import tkinter as tk

from gui import App
from glass_page import page
from inventory import display_rows
from webview_host import WebHost
from window_chrome import WindowChrome
from speed_panel import SpeedPanel, valid_point
from speed_dock import EDGES
import glass_settings

MODES = ('stable','quick','fast')


def fields(row, names):
    return {key: row.get(key) for key in names}


def network_data(row):
    return fields(row, ('ssid','adapter_guid','adapter_name','open','connectable','security',
                        'signal','connected','missing','selected','status'))


class Desktop(App):
    def __init__(self, *args, test_script='', **kwargs):
        # Create the native frame off screen so the old caption never flashes.
        self._defer_window = True
        self.host = self.glass_frame = self.glass_timer = None
        self.chrome = None
        self._look_timer = None
        self.speed_panel = None
        self.preview_timer = None
        self.settings_visible = False
        self.loaded = self.disposed = False
        self._last = {}
        self._log = deque(maxlen=400)
        self._history = OrderedDict()
        self._statuses = {}
        self._priority_request = None
        self._priority_choices = ()
        self._comparison = None
        self._survey_progress = (0,0,'')
        self._active_card = None
        self._detail_busy = False
        self._detail_pending = None
        self._quality = None
        self._connection_wait = False
        self._started = time.monotonic()
        self.glass_error = ''
        super().__init__(*args,**kwargs)
        self.root.title('WiFiGuard 5.18   ·   双网卡控制台')
        self.appearance_file = self.base/'runtime'/'appearance.json'
        try:
            self.look = self.safe_look(json.loads(self.appearance_file.read_text(encoding='utf-8')))
        except (ValueError, OSError, AttributeError):
            self.look = self.safe_look({})
        self.glass_frame = tk.Frame(self.root, bg='#000000', borderwidth=0)
        self.glass_frame.place(x=0,y=0,relwidth=1,relheight=1)
        self.glass_frame.lift()
        self.root.update_idletasks()
        try:
            self.chrome = WindowChrome(self.root)
            profile = self.glass_profile = (Path(os.environ.get('LOCALAPPDATA', self.base))/'WiFiGuard'/
                       ('GlassSelfTest' if self.headless else 'GlassProfile'))
            self.host = WebHost(self.glass_frame, page(test_script), self.on_message, self.glass_failed, profile,
                                transparent=True)
            self.glass_timer = self.root.after(250, self.paint_glass)
        except Exception as exc:
            self.glass_failed(str(exc))

    @staticmethod
    def safe_look(data):
        level = data.get('frost')
        point = data.get('speedPosition')
        size = data.get('speedSize')
        transparency = data.get('speedTransparency')
        return dict(dark=data.get('dark') is True, animate=data.get('animate') is not False,
                    speedSize=size if type(size) is int and size in range(60,201,5) else 100,
                    speedTransparency=max(0,min(85,transparency)) if type(transparency) is int else 0,
                    speedEnabled=data.get('speedEnabled') is True,
                    speedTopmost=data.get('speedTopmost') is not False,
                    speedDock=data.get('speedDock') is not False,
                    speedEdge=data.get('speedEdge') if valid_point(point) and data.get('speedEdge') in EDGES else '',
                    speedPosition=list(point) if valid_point(point) else None,
                    frost=max(0,min(100,level)) if type(level) is int else 50,
                    backdrop=data.get('backdrop') if data.get('backdrop') in ('clear','wall','acrylic') else 'clear',
                    key=str(data.get('key','sig'))[:32],dir=1 if data.get('dir')==1 else -1)

    def log(self, text):
        self._log.append(f'[{datetime.now():%H:%M:%S}] {text}')
        super().log(text)

    def open_page(self,*args,**kwargs):
        subpage = super().open_page(*args,**kwargs)
        if self.host:
            self.glass_frame.lift()
        return subpage

    def record_network_status(self, row, status):
        self._statuses[row['adapter_guid'], row['ssid']] = status

    def render_networks(self):
        self._statuses.clear()
        super().render_networks()

    def apply_connection(self, row):
        if self._active_card is None or any(row[k] != self._active_card.get(k)
                                             for k in ('guid','index','ssid','ipv4','state')):
            self._quality = None
        self._active_card = dict(row)
        super().apply_connection(row)

    def observe_event(self, key, value):
        if key == 'restart_done':
            self.post(dict(type='restartResult',text=value[1]))
        if key=='wifi_detail_ready':
            self._detail_busy = False
            if self._detail_pending is not None:
                pending, self._detail_pending = self._detail_pending, None
                self.request_detail(pending)
            else:
                self.post(value)
            return
        if self.host and key in ('proposal','device_warning','priority_error') and not self.control.game_active:
            self.root.after_idle(lambda: None if self.control.game_active else self.raise_glass())
        if key == 'survey':
            key, value = value
            if key == 'progress':
                self._survey_progress = value
        if key in ('quality','measurement'):
            name = value['ssid']
            samples = self._history.setdefault(name, deque(maxlen=12))
            samples.appendleft(dict(value))
            self._history.move_to_end(name)
            if len(self._history) > 200:
                self._history.popitem(last=False)
            if (self._active_card and value.get('adapter_guid')==self._active_card['guid']
                    and self._active_card['ssid']==name):
                self._quality = dict(value)
        elif key == 'comparison_progress':
            self._comparison = value
        elif key in ('comparison_begin','comparison_complete','game_pause','usb_pause','device_wait','done','preferred','hotspot'):
            self._comparison = None
        if key in ('error','priority_error','scan_error','device_warning'):
            self.post(dict(type='error',text=str(value)))
        elif key=='scoutstatus' and '一键评测完成' in value:
            self.post(dict(type='notice',text=value))

    def raise_glass(self):
        if self.host and not self.disposed:
            self.glass_frame.lift()

    def survey_data(self):
        item = self.survey
        if not item:
            return None
        done, total, _ = self._survey_progress
        return dict(card=item.config['primary_interface'],finished=item.finished,
                    title=item.title.get(),log=item.output.get('end-161l','end-1c'),
                    done=done,total=total,verified=item.verified,
                    fraction=done/max(total,1),cancelling=item.cancel.is_set(),
                    ask=not item.finished and item.cover is not None and not item.decision.is_set()
                    and not item.cancel.is_set(),
                    best=item.best.row() if item.best else None)

    def radio_data(self):
        panel = self.radio_panel
        if not panel:
            return None
        names = [key for key,_,_ in panel.columns]+['signal','order','adapter_guid']
        return dict(columns=panel.columns, cards=[a.name for a in panel.adapters],
                    rows=[fields(row,names) for row in panel.rows],
                    note=panel.note.get(), hint=panel.hint.get(), paused=panel.paused,
                    toggle=panel.pause.enabled, test=panel.test.enabled and not self.usb_pause,
                    rescan=panel.rescan.enabled and not self.usb_pause)

    def snapshot(self):
        self.chrome.apply(self.look['backdrop'],self.look['dark'],self.host.transparent,self.look['frost'])
        p, q, cards = None, None, []
        for adapter in self.last_adapters:
            role = ('primary' if adapter['index'] == self.primary_index else
                    'scout' if adapter['name']==self.scout_name else '')
            a = dict(adapter,role=role)
            if role=='primary':
                if self._active_card and a['guid']==self._active_card['guid']:
                    a.update(self._active_card)
                p = a
            if role=='scout':
                q = a
            a.update(channelWarning=self.channel_warnings.get(a['guid']),
                     checkingChannel=a['guid'] in self.channel_checks,
                     restartReason=self.restart_reason(a),
                     restarting=bool(self.restarting and self.restarting.guid == a['guid']))
            cards.append(a)
        networks=[]
        for row in display_rows(self.selected,self.network_rows):
            data = network_data(row)
            data['selected'] = row['ssid'] in self.selected
            data['status'] = self._statuses.get((row['adapter_guid'],row['ssid']), '暂未发现' if row.get('missing') else '')
            networks.append(data)
        rows = [dict(r, current=name in self.round_completed,phase=self.round_states.get(name,''))
                for name,r in self.quality_rows.items()]
        active = self.busy()
        cfg = self.cfg
        return dict(mode=MODES.index(self.mode_var.get()),admin=self.admin,appearance=self.look,
                    window=self.chrome.state(),
                    primary=p,scout=q,primaryName=self.primary_name,scoutName=self.scout_name,adapters=cards,
                    networks=networks,selected=sorted(self.selected),results=rows,phases=dict(self.round_states),
                    history={k:list(v) for k,v in self._history.items()},logs=list(self._log),
                    samples=list(self.traffic_chart.samples),activeQuality=self._quality if p else None,
                    trafficName=self.traffic_name,trafficKind=self.traffic_kind,
                    usb=self.usb_pause,game=self.game_pause,hotspot=self.hotspot_active,wait=self.device_wait,
                    gameName=self.control.game_name if self.game_pause else '',
                    gameRepair=self.game_repair if self.game_pause else '',
                    gameStandby=self.game_standby if self.game_pause else '',
                    gameRetryHint=self.game_retry_hint() if self.game_pause else '',
                    busy=active,task=self.task_kind if active else '',starting=self.startup_pending,
                    monitor=active and self.task_kind=='monitor',scanning=self.scanning,
                    stopping=active and self.stop.is_set(),preferred=bool(self.preferred),
                    switchable=self.switch_button.enabled,switching=self.preference_pending,
                    allowed={name:b.enabled for name,b in self.buttons.items()},
                    restore=not active and self.state_path.exists(),status=self.status_text.get(),
                    compareText=self.compare_text.get(),progress=self._comparison,
                    candidate=self.candidate_text.get(),scoutText=self.candidate_sub.get(),
                    observe=cfg['manual_observe_seconds'],download=cfg['manual_download_enabled'],
                    proposal=self.proposal,radio=self.radio_data(),survey=self.survey_data())

    def paint_glass(self):
        if self.disposed or not self.host:
            return
        self.glass_timer = None
        if not self.loaded and time.monotonic()-self._started>28:
            self.glass_failed('等待页面就绪超时')
            return
        try:
            if self.loaded and (self.headless or self.root.state() not in ('withdrawn','iconic')):
                self.send_snapshot()
        except Exception as exc:
            self.logger.exception('刷新玻璃界面失败')
            self.glass_failed(str(exc))
            return
        self.glass_timer = self.root.after(350 if self.headless or self.root.winfo_viewable() else 1300,self.paint_glass)

    def send_snapshot(self, force=False):
        data = self.snapshot()
        if force or data != self._last:
            self.post(dict(type='state',state=data))
            self._last = data

    def post(self, data):
        if self.host and self.loaded and not self.disposed:
            self.host.send(data)

    def glass_failed(self, message):
        self.glass_error = str(message)
        self.detach_glass()
        self.log('玻璃界面暂不可用，已切回经典界面。'+str(message)[:240])
        self.status_text.set('玻璃界面未加载，已切回经典界面，请查看运行日志。')
        self.root.title('WiFiGuard 5.18   ·   经典界面')
        self._finish_startup()

    def _finish_startup(self):
        if self._defer_window and not self.headless and not self.silent_start and not self.closing:
            self.root.deiconify()
        self._defer_window = False
        if self.host and self.loaded:
            self.sync_speed()
        if self.tray_control and self.host:
            self.root.after(900,self.tray_control.prepare)

    def hide_to_tray(self):
        self._defer_window = False
        super().hide_to_tray()

    def apply_traffic(self, source, kind, values):
        super().apply_traffic(source, kind, values)
        # The main WebView stops rendering while hidden. Samples still arrive on Tk.
        if self.speed_panel:
            self.sync_speed()

    def create_speed_panel(self):
        return SpeedPanel(self)

    def cancel_speed_preview(self):
        if self.preview_timer is not None:
            self.root.after_cancel(self.preview_timer)
            self.preview_timer = None

    def extend_speed_preview(self):
        self.cancel_speed_preview()
        self.preview_timer = self.root.after(1800, self.finish_speed_preview)

    def finish_speed_preview(self):
        self.preview_timer = None
        if self.speed_panel and (not self.speed_panel.ready or self.speed_panel.holding_slider()):
            self.extend_speed_preview()
        else:
            self.sync_speed()

    def adjust_speed(self, data):
        size, transparency = data.get('speedSize'), data.get('speedTransparency')
        if (type(size) is not int or size not in range(60,201,5) or
                type(transparency) is not int or not 0 <= transparency <= 85):
            raise ValueError('悬浮窗大小或透明度超出范围')
        self.look = dict(self.look, speedSize=size, speedTransparency=transparency)
        self.queue_appearance()
        # Preview even if normally disabled or behind the dashboard. Never persist
        # a temporary change to the enabled/always-on-top switches.
        self.extend_speed_preview()
        self.sync_speed(adjust_only=True)

    def sync_speed(self, *, adjust_only=False):
        if self.disposed or self.closing or not self.loaded or not self.host:
            return
        try:
            if not self.look['speedEnabled'] and self.preview_timer is None:
                self.release_speed()
            elif not self.speed_panel:
                self.speed_panel = self.create_speed_panel()
            elif adjust_only:
                self.speed_panel.adjust()
            else:
                self.speed_panel.update()
        except Exception as exc:
            self.speed_failed(exc)

    def release_speed(self):
        self.cancel_speed_preview()
        panel, self.speed_panel = self.speed_panel, None
        if panel:
            panel.close()

    def hide_speed(self):
        self.look = dict(self.look, speedEnabled=False)
        self.release_speed()
        self.queue_appearance()
        # The settings drawer can still be open when the user hides the widget.
        if self.host and self.loaded and not self.disposed:
            self.send_snapshot(True)

    def speed_failed(self, error):
        self.hide_speed()
        self.log('网速悬浮窗未能显示。'+str(error)[:180])
        self.post(dict(type='error', text='网速悬浮窗无法显示，请在设置中重新打开。'))

    def save_speed_position(self, position, edge=''):
        self.look = dict(self.look, speedPosition=position, speedEdge=edge)
        self.queue_appearance()

    def queue_appearance(self):
        if self._look_timer is not None:
            self.root.after_cancel(self._look_timer)
        self._look_timer = self.root.after(240,self._save_appearance)

    def detach_glass(self):
        self.release_speed()
        if self.tray_control:
            self.tray_control.release_panel()
        if self._look_timer is not None:
            self.root.after_cancel(self._look_timer)
            self._save_appearance()
        if self.glass_timer:
            self.root.after_cancel(self.glass_timer)
            self.glass_timer = None
        if self.host:
            self.host.close()
            self.host = None
        if self.chrome:
            self.chrome.close()
            self.chrome = None
        if self.glass_frame:
            self.glass_frame.destroy()
            self.glass_frame = None

    def destroy(self):
        if self.disposed:
            return
        self.disposed = True
        self.detach_glass()
        super().destroy()

    def _save_appearance(self):
        self._look_timer = None
        temp = self.appearance_file.with_suffix('.tmp')
        try:
            temp.write_text(json.dumps(self.look),encoding='utf-8')
            os.replace(temp,self.appearance_file)
        except OSError as error:
            self.log('未能保存外观。'+str(error)[:180])
            self.post(dict(type='error',text='外观已预览，但无法写入设置。'))

    def ask_close(self):
        if self.host and self.loaded:
            self.post(dict(type='close'))
        else:
            super().ask_close()

    def tray_navigate(self, action):
        if not self.loaded or not self.host:
            return super().tray_navigate(action)
        self.send_snapshot(True)
        self.post(dict(type='trayNavigate',target=action))
        self.host.focus()

    def show_priority(self,panel,result):
        if not self.host:
            return super().show_priority(panel,result)
        if panel is not getattr(self,'connection_panel',None) or self.closing:
            return
        self.dismiss_connection()
        route, choices, reason = result
        if not self.admin:
            reason = '请先点击右上角的管理员启动。'
        elif not self.busy() and self.state_path.exists():
            reason = reason or '请先恢复上次保存的网卡优先级。'
        reason = reason or self.usb_pause or self.device_wait
        self._priority_choices = choices if not reason else ()
        options = [dict(name=c.name,guid=c.link[0],ssid=c.ssid,ipv4=c.ipv4,current=c.current,
                        blocked=c.blocked if not reason else '',action=c.action(self.preferred,reason))
                   for c in choices]
        self.post(dict(type='priority',route=route,choices=options,reason=reason,request=self._priority_request))

    def known_network(self,ssid,guid):
        row = next((r for r in self.network_rows if r['ssid']==ssid and r['adapter_guid']==guid),None)
        if not row or not ssid:
            raise ValueError('网络列表已变化，请刷新后重试。')
        return row

    def _detail_target(self, guid, ssid):
        if not isinstance(guid,str) or not isinstance(ssid,str) or not guid or not ssid:
            return None
        rows = list(self.network_rows)
        if self.radio_panel:
            rows.extend(self.radio_panel.rows)
        rows.extend(self._history.get(ssid,()))
        rows.extend(self.quality_rows.values())
        for row in rows:
            if row.get('adapter_guid')==guid and row.get('ssid')==ssid:
                return self.adapter_names.get(guid) or row.get('adapter_name')
        for card in [self._active_card,*self.last_adapters]:
            if card and card.get('guid')==guid and card.get('ssid')==ssid:
                return card.get('name')
        return None

    def request_detail(self, data):
        guid,ssid=data.get('guid'),data.get('ssid')
        reply=dict(type='wifiDetail',request=data.get('request'))
        adapter=self._detail_target(guid,ssid)
        if not adapter:
            self.post(dict(reply,ok=False,error='网卡或网络列表已变化，请刷新附近网络。'))
            return
        if self._detail_busy:
            self._detail_pending=data
            return
        rows=self._history.get(ssid,())
        metric=next((r for r in rows if r.get('adapter_guid')==guid),None)
        if not metric:
            metric=next((r for r in self.quality_rows.values()
                         if r.get('ssid')==ssid and r.get('adapter_guid')==guid),None)
        quality=fields(metric,('latency_ms','loss_pct','jitter_ms','download_mbps','score')) if metric else None
        def read():
            try:
                detail=self.read_detail(guid,ssid,adapter,quality)
                result=dict(reply,ok=True,detail=detail)
            except Exception:
                result=dict(reply,ok=False,error='Windows 暂时无法读取无线详情，请检查网卡状态或定位权限后刷新。')
            self.events.put(('wifi_detail_ready',result))
        self._detail_busy=True
        try:
            threading.Thread(target=read,name='wifi-detail',daemon=True).start()
        except RuntimeError:
            self._detail_busy=False
            self.post(dict(reply,ok=False,error='读取任务暂不可用，请稍后重试。'))

    def read_detail(self,guid,ssid,adapter,quality):
        if self.headless:
            raise RuntimeError('隐藏自检不访问真实网卡')
        from wifi_details import read_detail
        return read_detail(guid,ssid,adapter,quality)

    def connect_wifi(self, data):
        guid, name = data['guid'], data['ssid']
        row = self.known_network(name,data['source'])
        if guid not in self.adapter_names or self._connection_wait or self.survey or self.closing or self.restarting:
            raise ValueError('网卡或当前任务已变化，请重新选择。')
        secret = data.pop('password','') if not row.get('open') else ''
        if not isinstance(secret,str) or len(secret)>128:
            raise ValueError('请检查 Wi-Fi 密码长度。')
        self.cancel_startup_monitor()
        if self.busy():
            self.request_stop()
        self._connection_wait = True
        def launch():
            if self.closing or self.disposed:
                return
            if self.busy() or self.scanning:
                self.root.after(150,launch)
                return
            self._connection_wait = False
            self._direct_connect(guid,name,secret or None)
        launch()

    def on_message(self, data):
        if self.disposed or self.closing or not isinstance(data,dict):
            return
        try:
            action = data.get('action')
            if action=='ready':
                self.loaded = True
                self.send_snapshot(True)
                self._finish_startup()
                if self.silent_start and not self.headless and self.root.state()=='withdrawn':
                    self.host.set_visible(False)
                return
            if action=='uiError':
                self.glass_failed('界面脚本异常。'+str(data.get('message',''))[:180])
                return
            if not self.loaded:
                return
            if action=='wifiDetail':
                self.request_detail(data)
                return
            if action=='speedAdjust':
                # No network list or traffic history retransmission per slider tick.
                self.adjust_speed(data)
                return
            if action in ('settings','settingsClosed'):
                self.settings_visible = action=='settings'
                if not self.settings_visible:
                    self.cancel_speed_preview()
                if self.speed_panel:
                    self.sync_speed(adjust_only=True)
                if not self.settings_visible:
                    return
            if self.headless and action not in ('settings','saveSettings','appearance','resetSpeedPosition','select','clear','mode','probeResult'):
                raise RuntimeError('隐藏自检已拦截网络操作')
            self.dispatch_glass(action,data)
            if action=='appearance' and self._last and not self.disposed:
                # No need to rebuild or transmit the full network list for every
                # mouse sample. The normal refresh also publishes the final state.
                prev = self._last.get('appearance', {})
                if all(self.look[k]==prev.get(k) for k in self.look if k!='frost'):
                    self.chrome.apply(self.look['backdrop'],self.look['dark'],self.host.transparent,self.look['frost'])
                    if self.chrome.state()==self._last.get('window'):
                        return
            if not self.disposed:
                self.send_snapshot()
        except Exception as exc:
            self.log('界面操作未完成。'+str(exc)[:240])
            self.post(dict(type='error',text=str(exc)[:200]))

    def dispatch_glass(self, action, data):
        if action=='window':
            if data.get('op')=='close':
                self.close()
            else:
                self.chrome.operate(data.get('op'),data.get('edge'))
        elif action=='appearance':
            if 'speedEnabled' in data or 'speedTopmost' in data:
                self.cancel_speed_preview()
            self.look = self.safe_look({**self.look, **data, 'speedPosition': self.look['speedPosition'],
                                        'speedEdge': self.look['speedEdge']})
            self.queue_appearance()
            self.sync_speed()
        elif action=='resetSpeedPosition':
            self.cancel_speed_preview()
            self.save_speed_position(None)
            if self.speed_panel:
                self.speed_panel.reset_drag()
                self.sync_speed()
            self.post(dict(type='notice',text='悬浮窗位置已重置为主屏右下角'))
        elif action in ('settings','saveSettings'):
            glass_settings.dispatch(self,action,data,self.post)
        elif action=='mode':
            if type(data.get('mode')) is int and 0<=data['mode']<len(MODES):
                self._switch_mode(MODES[data['mode']])
        elif action=='select':
            ssid = data['ssid']
            if ssid not in self.selected and not any(r['ssid']==ssid for r in self.network_rows):
                raise ValueError('该网络已不在列表中，请刷新。')
            if data.get('checked') is True:
                self.selected.add(ssid)
            else:
                self.selected.discard(ssid)
            self.selection_changed()
        elif action=='clear':
            self.clear_selection()
        elif action=='logs':
            self.open_logs()
        elif action=='auth':
            os.startfile('ms-settings:network-wifi')
        elif action=='elevate':
            self.restart_admin()
        elif action=='restartAdapter' and data.get('confirmed') is True:
            self.request_restart(data.get('guid'))
        elif action=='dismissChannel' and isinstance(data.get('guid'), str):
            self.ignore_channel(data['guid'])
        elif action=='priority' and self.switch_button.enabled:
            self._priority_request = data['request']
            self._priority_choices = ()
            self.open_priority()
        elif action=='choose' and data['request']==self._priority_request:
            index = data['index']
            options,self._priority_choices = self._priority_choices,()
            if type(index) is not int or not 0<=index<len(options):
                raise ValueError('请重新选择网卡。')
            self.choose_priority(options[index])
        elif action=='connectDialog':
            row = self.known_network(data['ssid'],data['guid'])
            self.post(dict(type='connect',network=network_data(row)))
        elif action=='connect':
            self.connect_wifi(data)
        elif action=='close' and data.get('choice') in ('tray','exit'):
            if data.get('remember') is True:
                self.preferences['close_action']=data['choice']
                self.save_preferences()
            self.hide_to_tray() if data['choice']=='tray' else self.exit_app()
        elif action=='answer' and self.proposal and self.proposal['token']==data.get('token'):
            self.answer_proposal(data.get('yes') is True)
        elif action=='radio' and not self.radio_panel and not self.survey:
            self.open_radio()
        elif action in ('radioClose','radioTest','radioRescan','radioToggle') and self.radio_panel:
            panel = self.radio_panel
            if action=='radioClose':
                panel.close()
            elif action=='radioToggle' and panel.pause.enabled:
                panel.toggle()
            elif action=='radioRescan' and panel.rescan.enabled and not self.usb_pause:
                panel.rescan_scout()
            elif action=='radioTest' and panel.test.enabled and not self.usb_pause:
                panel.test_best()
        elif action in ('surveyClose','surveyCancel','surveyAnswer') and self.survey:
            item = self.survey
            if action=='surveyAnswer' and item.cover is not None:
                item.answer(data.get('yes') is True)
            elif action=='surveyClose' and item.finished or action=='surveyCancel' and not item.finished:
                item.close()
        elif action in ('scan','start','stop','restore','review','compare','survey','check'):
            if self._connection_wait:
                raise ValueError('请等待当前连接操作完成。')
            if action=='compare' and self.mode_var.get()=='stable':
                action='review'
            key = 'monitor' if action=='start' else action
            if not self.buttons[key].enabled:
                raise ValueError(self.status_text.get() or '当前操作不可用。')
            if key=='survey':
                self._survey_progress = (0,0,'')
            self.buttons[key].invoke()
