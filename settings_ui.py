import json
import os
import threading
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from dataclasses import asdict
from ui_widgets import CYAN, PANEL, ActionButton
from engine import load_config
from winwifi import Native, InstanceLock
from scout import wait_connected
from link_watch import join, link_timeout
from startup import read_preferences, startup_task, silent_at_logon

LABELS = dict(survey_observe_seconds="一键 / 逐网观察（5–60 秒）",
 manual_observe_seconds="后台循环观察（8–300 秒）",
 primary_interface="主用网卡", scout_interface="检测网卡", healthy_interval_seconds="正常检测间隔（秒）",
 failure_interval_seconds="故障检测间隔（秒）", failure_threshold="连续失败次数", request_timeout_seconds="请求超时（秒）",
 probe_budget_seconds="联网检测总时限（秒）", connect_timeout_seconds="连接等待时限（秒）", scan_wait_seconds="扫描等待（秒）",
 retry_interval_seconds="候选重试间隔（秒）", cooldown_seconds="失败网络冷却（秒）", minimum_signal_percent="最低信号（%）",
 max_candidates_per_round="每轮候选上限", probe_hosts="检测域名（逗号分隔）", dns_servers="DNS 地址（逗号分隔）",
 scout_interval_seconds="后台比较间隔（秒）", candidate_max_age_seconds="候选有效时间（秒）",
 disconnected_retry_seconds="断开重试间隔（秒）", scout_max_candidates_per_round="检测网卡每轮候选数",
 quality_interval_seconds="质量检测间隔（秒）", proposal_lifetime_seconds="切换建议有效期（秒）",
 quality_packets_per_target="每目标检测包数", quality_timeout_ms="单包超时（毫秒）", quality_targets="丢包检测地址（逗号分隔）",
 quick_switch_margin="快速模式最小领先分数", quick_switch_interval_seconds="快速模式最短切换间隔（秒）")
LABELS.update(ssid_filter='名称筛选（* 任意，? 单字符，空为全部）',
 trusted_open_ssids='信任的开放网络（完整名称，逗号分隔）',
 game_processes='游戏保护（.exe 文件名，逗号分隔）',
 tunnel_interface='允许并行检测的隧道名称（可选）',
 tunnel_description='隧道设备描述（需和名称同时匹配）',
 protected_hotspot_ssids='保护热点完整名称（逗号分隔）',
 manual_compare_interval_seconds='自动/手动每轮结束后等待（秒）',
 manual_recommend_cooldown_seconds='手动两次推荐最短间隔（秒）',
 manual_same_network_cooldown_seconds='手动同一网络提醒间隔（秒）',
 manual_max_loss_percent='自动/手动最大丢包（%）', manual_max_latency_ms='自动/手动最大延迟（毫秒）',
 manual_max_jitter_ms='自动/手动最大抖动（毫秒）', manual_score_margin='手动稳定性最小领先分数',
 manual_speed_advantage_ratio='手动速度领先倍数', manual_min_download_mbps='自动/手动最低下载参考（Mbps）',
 manual_download_enabled='自动/手动少量下载测速')

class SettingsView:
    def connect_table_row(self, tree, ident):
        if not tree.exists(ident): return
        if tree is self.network_tree:
            row = self.network_items.get(ident)
        else:
            values = tree.item(ident, 'values')
            index = 1 if tree is self.result_tree else 3
            row = next((r for r in self.network_rows if r['ssid'] == values[index]), None)
        if row: self.connect_dialog(dict(row))
        else: self.status_text.set('请刷新附近网络后再连接。')

    def connect_from_table(self,event,tree,column,ssid_index):
        if tree.identify_column(event.x) != column: return
        values=tree.item(tree.identify_row(event.y),'values')
        if not values: return
        row=next((r for r in self.network_rows if r['ssid']==values[ssid_index]),None)
        if row: self.connect_dialog(row)
        else: self.status_text.set('请先刷新附近网络，再选择要连接的网络。')
        return 'break'

    def schedule_manual_compare(self):
        if self.headless: return
        previous=getattr(self,'manual_timer',None)
        if previous: self.root.after_cancel(previous)
        self.manual_timer=None
        if self.control.game_active: return
        def compare():
            self.manual_timer=None
            if self.mode_var.get()=='fast' and self.selected and not self.closing and (not self.busy() or self.task_kind=='monitor'):
                self.start_compare()
        self.manual_timer=self.root.after(2000,compare)

    def read_preferences(self):
        return read_preferences(self.base)

    def save_preferences(self):
        path=self.base/'runtime'/'preferences.json'
        temp=path.with_suffix('.tmp')
        temp.write_text(json.dumps(self.preferences,ensure_ascii=False),encoding='utf-8')
        os.replace(temp,path)

    def ask_close(self):
        if getattr(self,'close_window',None) and self.close_window.winfo_exists():
            return
        window = self.close_window = self.inline_bar(1)
        ttk.Label(window,text='关闭 WiFiGuard？').pack(side='left', padx=(0,20))
        remember=tk.BooleanVar(value=False)
        ttk.Checkbutton(window,text='记住选择',variable=remember).pack(side='left')
        buttons=tk.Frame(window,bg=PANEL)
        buttons.pack(side='right')
        ActionButton(buttons,'取消',window.destroy).pack(side='left',padx=6)
        def choose(action):
            if remember.get():
                self.preferences['close_action']=action; self.save_preferences()
            window.destroy()
            self.hide_to_tray() if action=='tray' else self.exit_app()
        ActionButton(buttons,'最小化到托盘',lambda:choose('tray'),kind='blue').pack(side='left',padx=6)
        ActionButton(buttons,'直接关闭',lambda:choose('exit'),kind='red').pack(side='left',padx=6)

    def open_settings(self):
        if getattr(self,'settings_window',None) and self.settings_window.winfo_exists():
            return
        if self.survey:
            return
        config = load_config(self.base/'config.json')
        def cancel():
            self.return_to_dashboard(window)
        window = self.settings_window = self.open_page('设置', cancel)
        footer = tk.Frame(window,bg=PANEL)
        footer.pack(side='bottom',fill='x',padx=22,pady=14)
        ttk.Separator(window).pack(side='bottom',fill='x',padx=22)
        columns = tk.Frame(window, bg=PANEL)
        columns.pack(fill='both',expand=True,pady=20)
        columns.columnconfigure(0,weight=4,uniform='settings')
        columns.columnconfigure(2,weight=6,uniform='settings')
        columns.rowconfigure(0, weight=1)
        general = ttk.Frame(columns)
        general.grid(row=0,column=0,sticky='nsew')
        ttk.Separator(columns,orient='vertical').grid(row=0,column=1,sticky='ns')
        advanced = ttk.Frame(columns)
        advanced.grid(row=0,column=2,sticky='nsew')
        ttk.Label(general,text='常规设置',style='Title.TLabel').pack(anchor='w',padx=22,pady=(0,16))
        ttk.Label(advanced,text='检测与切换',style='Title.TLabel').pack(anchor='w',padx=22,pady=(0,10))
        hotspotbox=ttk.LabelFrame(general,text='手机热点保护',padding=12)
        hotspotbox.pack(fill='x',padx=22,pady=(0,12))
        ttk.Label(hotspotbox,text='手机热点名称（与手机上显示的名称完全一致）').pack(anchor='w')
        hotspot_var=tk.StringVar(value=', '.join(config['protected_hotspot_ssids']))
        ttk.Entry(hotspotbox,textvariable=hotspot_var).pack(fill='x',pady=(6,4))
        ttk.Label(hotspotbox,text='多个名称用逗号分隔；连上后保护，断开后恢复当前主网卡。清空可关闭保护。',
                  wraplength=275,style='Small.TLabel').pack(anchor='w')
        startupbar=ttk.Frame(general); startupbar.pack(fill='x',padx=22,pady=(0,12))
        startup_error=None
        try:
            initial_startup = False if self.headless else startup_task(self.base)
        except Exception as exc:
            initial_startup=None; startup_error=str(exc)
        launch_var=tk.BooleanVar(value=bool(initial_startup))
        monitor_var=tk.BooleanVar(value=self.preferences.get('auto_monitor') is True)
        silent_var=tk.BooleanVar(value=silent_at_logon(self.preferences))
        rescan_var=tk.BooleanVar(value=self.preferences.get('usb_rescan',True) is True)
        self.startup_vars={'launch':launch_var, 'monitor':monitor_var, 'silent':silent_var, 'rescan':rescan_var}
        launch_check=ttk.Checkbutton(startupbar,text='开机自启（登录 Windows 后）',variable=launch_var)
        launch_check.pack(anchor='w',pady=3)
        ttk.Checkbutton(startupbar,text='开机静默启动（仅显示托盘图标）',variable=silent_var).pack(anchor='w',pady=3)
        ttk.Checkbutton(startupbar,text='启动后自动开始监控',variable=monitor_var).pack(anchor='w',pady=3)
        ttk.Checkbutton(startupbar,text='网卡丢失时自动重扫 USB 接口',variable=rescan_var).pack(anchor='w',pady=3)
        ttk.Label(startupbar,text='每次丢失最多重扫两次。关闭后仍会等待网卡接入，恢复后自动继续监控。',style='Small.TLabel',wraplength=290).pack(anchor='w',pady=3)
        if startup_error:
            launch_check.configure(state='disabled')
            ttk.Label(startupbar,text='无法读取系统自启状态，可重开设置重试；其他设置仍可保存。',wraplength=290).pack(anchor='w')
            self.log(startup_error)
        closebar=ttk.Frame(general); closebar.pack(fill='x',padx=22,pady=(0,12))
        ttk.Label(closebar,text='点击窗口 X 时').pack(side='left')
        choices={'每次询问':'ask','直接关闭':'exit','最小化到托盘':'tray'}
        close_var=tk.StringVar(value=next((k for k,v in choices.items() if v==self.preferences.get('close_action','ask')),'每次询问'))
        ttk.Combobox(closebar,textvariable=close_var,values=tuple(choices),state='readonly',width=20).pack(side='right')
        settings_status=tk.StringVar(value='设置已加载。修改后点击“应用”保存。')
        self.settings_status=settings_status
        status_label=ttk.Label(footer,textvariable=settings_status,wraplength=620,style='Small.TLabel')
        status_label.pack(side='left',fill='x',expand=True)
        holder=ttk.Frame(advanced); holder.pack(fill='both',expand=True,padx=20)
        canvas=tk.Canvas(holder,bg=PANEL,highlightthickness=0,yscrollincrement=18); scroll=ttk.Scrollbar(holder,command=canvas.yview)
        scroll.pack(side='right',fill='y'); canvas.pack(side='left',fill='both',expand=True); canvas.configure(yscrollcommand=scroll.set)
        form=ttk.Frame(canvas); item=canvas.create_window(0,0,window=form,anchor='nw')
        form.bind('<Configure>',lambda e:canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>',lambda e:canvas.itemconfigure(item,width=e.width))
        form.columnconfigure(1,weight=1); entries={'protected_hotspot_ssids':hotspot_var}
        self.settings_vars=entries
        for row,(key,label) in enumerate((pair for pair in LABELS.items() if pair[0] != 'protected_hotspot_ssids')):
            ttk.Label(form,text=label).grid(row=row,column=0,sticky='w',pady=7,padx=(0,10))
            if key == 'manual_download_enabled':
                var=tk.IntVar(value=config[key]); entries[key]=var
                ttk.Checkbutton(form,text='开启（每网络 ≤2 MiB，每轮 ≤8 MiB）',variable=var).grid(row=row,column=1,sticky='w')
                continue
            value=config[key]; var=tk.StringVar(value=', '.join(value) if isinstance(value,list) else str(value)); entries[key]=var
            ttk.Entry(form,textvariable=var,width=24).grid(row=row,column=1,sticky='ew',pady=7)
        def wheel(event):
            canvas.yview_scroll(-int(event.delta/120)*3,'units')
            return 'break'
        for widget in (canvas, form, *form.winfo_children()):
            widget.bind('<MouseWheel>',wheel)
        def save():
            nonlocal config, initial_startup
            temp=self.base/'runtime'/'config-edit.json'
            try:
                values=dict(config)
                for key,var in entries.items():
                    raw=str(var.get()).strip(); old=config[key]
                    values[key]=[s.strip() for s in raw.replace('，',',').split(',') if s.strip()] if isinstance(old,list) else int(raw) if type(old)==int else float(raw) if isinstance(old,float) else raw
                temp.write_text(json.dumps(values,ensure_ascii=False,indent=2),encoding='utf-8')
                validated=load_config(temp)
                if (self.busy() or self.scanning) and validated != config:
                    settings_status.set('尚未应用：请先停止监控并等待扫描结束。')
                    status_label.configure(foreground='#ffb67e')
                    return
                if initial_startup is not None and launch_var.get() != initial_startup:
                    if not self.admin:
                        raise RuntimeError('开机自启需要管理员权限：请返回控制台，点击顶部“以管理员身份重启”后再保存。')
                    startup_task(self.base, launch_var.get())
                if validated != config:
                    os.replace(temp,self.base/'config.json'); self.cfg=validated
                else:
                    temp.unlink(missing_ok=True)
                self.preferences['close_action']=choices[close_var.get()]
                self.preferences['auto_monitor']=monitor_var.get()
                self.preferences['silent_at_logon']=silent_var.get()
                self.preferences['usb_rescan']=rescan_var.get()
                self.save_preferences()
                config=dict(validated)
                if initial_startup is not None:
                    initial_startup=launch_var.get()
                if not self.hotspot_active:
                    self.primary_name,self.scout_name=self.cfg['primary_interface'],self.cfg['scout_interface']
                    self.role_primary_text.set(f'主用  {self.primary_name}')
                    self.role_scout_text.set(f'检测  {self.scout_name}')
                    self.roles_text.set(f'{self.role_primary_text.get()}\n{self.role_scout_text.get()}')
                self.render_networks()
                from datetime import datetime, timezone, timedelta
                status_label.configure(foreground=CYAN)
                settings_status.set('已应用 '+datetime.now(timezone(timedelta(hours=8))).strftime('%H:%M:%S')+' · 检测参数下次开始监控时生效。')
                self.status_text.set('设置已应用；热点名称与检测参数将在下次开始监控时使用。')
            except Exception as exc:
                status_label.configure(foreground='#ff9da9')
                settings_status.set('应用失败 · '+str(exc)[:150])
            finally:
                temp.unlink(missing_ok=True)
        def changed(*_):
            status_label.configure(foreground='#ffce83')
            settings_status.set('有未应用的修改。点击“应用”保存，返回或取消将放弃本次修改。')
        for var in (*entries.values(), launch_var, silent_var, monitor_var, rescan_var, close_var):
            var.trace_add('write',changed)
        ActionButton(footer,'应用',save,kind='blue').pack(side='right')
        ActionButton(footer,'取消',cancel).pack(side='right',padx=(8,8))

    def connect_dialog(self,row):
        if not row or self.survey or self.closing: return
        self.dismiss_connection()
        body = self.connection_panel = tk.Frame(self.dashboard,bg=PANEL,padx=16,pady=12)
        body.grid(row=3,column=0,sticky='ew',pady=(0,10))
        info=tk.Frame(body,bg=PANEL)
        info.pack(side='left',fill='x',expand=True)
        self._label(info,text='连接到  '+row['ssid'],size=15,bold=True,color=CYAN,wraplength=290).pack(anchor='w')
        ttk.Label(info,text='连接将停止监控并更换所选网卡的网络。',style='Small.TLabel',wraplength=270).pack(anchor='w')
        fields=tk.Frame(body,bg=PANEL)
        fields.pack(side='left',padx=12)
        ttk.Label(fields,text='网卡').grid(row=0,column=0,sticky='w',padx=(0,8))
        adapters = {name: guid for guid, name in self.adapter_names.items()}
        if not adapters:
            adapters = {r['adapter_name']: r['adapter_guid'] for r in self.network_rows if r.get('adapter_guid')}
        target=tk.StringVar(value=self.primary_name if self.primary_name in adapters else row['adapter_name'])
        ttk.Combobox(fields,textvariable=target,values=tuple(adapters),state='readonly',width=23).grid(row=0,column=1,sticky='ew')
        password=tk.StringVar()
        if not row.get('open'):
            ttk.Label(fields,text='密码').grid(row=1,column=0,sticky='w',padx=(0,8))
            entry=ttk.Entry(fields,textvariable=password,show='●')
            entry.grid(row=1,column=1,sticky='ew',pady=(6,0))
            entry.focus_set()
            ttk.Label(info,text='已有保存的凭据可留空。',style='Small.TLabel').pack(anchor='w')
        def connect():
            guid=adapters.get(target.get())
            if not guid: return
            secret=password.get() or None; password.set(''); self.dismiss_connection()
            def launch_when_idle():
                if self.closing: return
                if self.busy() or self.scanning:
                    self.root.after(150,launch_when_idle); return
                self._direct_connect(guid,row['ssid'],secret)
            if self.busy(): self.request_stop()
            self.control.cancel_pending(); self.dismiss_proposal()
            launch_when_idle()
        buttons=tk.Frame(body,bg=PANEL); buttons.pack(side='right')
        ActionButton(buttons,'取消',self.dismiss_connection).pack(side='right',padx=8)
        ActionButton(buttons,'连接',connect,kind='blue').pack(side='right')
        if not row.get('open'):
            ActionButton(buttons,'Windows 认证设置',lambda:os.startfile('ms-settings:network-wifi')).pack(side='left')

    def _direct_connect(self,guid,ssid,password=None):
        if self.state_path.exists():
            self.status_text.set('请先恢复网卡优先级设置，再单独连接。'); return
        self.stop.clear(); self.task_kind='connect'; self.status_text.set('正在连接 '+ssid+'…')
        def run():
            try:
                with InstanceLock(), self.control.scout_lock, Native() as native:
                    native.radio_on(guid)
                    def emit(key, value): self.events.put((key,value))
                    join(native,guid,ssid,emit,password)
                    connected=wait_connected(native,guid,ssid,self.cfg['connect_timeout_seconds'],self.stop)
                    if self.stop.is_set(): return
                    if not connected: raise link_timeout(native,guid,ssid,emit)
                    self.events.put(('status','已连接 '+ssid+'；可点击检测主连接验证上网。'))
            except Exception as exc: self.events.put(('error',str(exc)))
            finally: self.events.put(('direct_done',None))
        self.worker=threading.Thread(target=run,name='wifi-direct',daemon=False); self.worker.start(); self.update_buttons()
