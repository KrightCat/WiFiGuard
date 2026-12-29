"""Inline Wi-Fi role picker. All native calls run off the Tk thread."""
import threading
import tkinter as tk
from tkinter import ttk

from engine import Engine, load_config
from priority import inspect_pair
from ui_widgets import ActionButton, PANEL, MUTED, CYAN
from winwifi import Native


class PriorityView:
    def init_priority(self):
        self.usb_pause = ''
        self.preferred = None
        self.preference_pending = False
        self.priority_monitor = threading.Event()
        self.saved_config = None
        self.last_adapters = []

    def open_priority(self):
        if self.closing or self.survey or self.preference_pending:
            return
        self.dismiss_connection()
        panel = self.connection_panel = tk.Frame(self.dashboard, bg=PANEL, padx=16, pady=12)
        panel.grid(row=3, column=0, sticky='ew', pady=(0,10))
        ttk.Label(panel, text='正在读取 Windows 上网出口…').pack(side='left')
        ActionButton(panel, '取消', self.dismiss_connection).pack(side='right')

        def lookup():
            try:
                config = load_config(self.base / 'config.json')
                engine = Engine(self.base, config, threading.Event(), lambda *_: None)
                with Native() as native:
                    result = inspect_pair(engine, native)
            except Exception as exc:
                result = ('', (), str(exc))
            self.events.put(('priority_options', (panel, result)))
        threading.Thread(target=lookup, name='wifi-priority-read', daemon=True).start()

    def show_priority(self, panel, result):
        if panel is not getattr(self, 'connection_panel', None) or self.closing:
            return
        route, choices, reason = result
        for widget in panel.winfo_children():
            widget.destroy()
        if not self.admin:
            reason = '更改优先级需要管理员权限，请先以管理员身份重启。'
        elif not self.busy() and self.state_path.exists() and not reason:
            reason = '上次中断的优先级尚未还原，请先点击「恢复设置」。'
        elif self.device_wait or self.usb_pause:
            reason = reason or self.usb_pause or self.device_wait
        tools = tk.Frame(panel, bg=PANEL)
        tools.pack(side='right', padx=(12,0))
        ActionButton(tools, '关闭', self.dismiss_connection).pack(side='right')
        box = tk.Frame(panel, bg=PANEL)
        box.pack(side='left', fill='x', expand=True)
        self._label(box, text='Windows IPv4 出口   ·   ' + (route or '未检测到'), bold=True,
                    color=CYAN).pack(anchor='w')
        opts = tk.Frame(box, bg=PANEL)
        opts.pack(fill='x', pady=4)
        self.priority_buttons = []
        for option in choices:
            row = tk.Frame(opts, bg=PANEL)
            row.pack(fill='x', pady=2)
            action = option.action(self.preferred, reason)
            label = {'nearby':'选网络', 'wait':'等待地址', 'keep':'当前主用'}.get(action,'设为主用')
            button = ActionButton(row, label, lambda o=option: self.choose_priority(o),
                                  kind='blue' if action == 'select' else 'mint', width=90)
            button.configure(state='disabled' if reason else 'normal')
            button.pack(side='right')
            self.priority_buttons.append(button)
            status = option.ssid or '未连接'
            if option.ipv4 and option.ssid:
                status += '   /   ' + option.ipv4
            if option.current:
                status += '   ·   当前出口'
            self._label(row, text=option.name + '   ·   ' + status, wraplength=640).pack(side='left')
        note = '先验证联网，再调整两张 Wi-Fi 的优先级。停止或退出时还原，不改代理出口。'
        if self.task_kind == 'monitor' and self.busy():
            note = '切换后继续监控，另一张卡负责检测。停止或退出时还原，不改代理出口。'
        self._label(box, text=reason or note, size=12, color='#ffcb78' if reason else MUTED,
                    wraplength=540).pack(anchor='w')

    def choose_priority(self, choice):
        if (self.closing or self.survey or self.preference_pending or self.scanning or
                (self.busy() and (self.task_kind not in ('monitor','priority') or self.stop.is_set()))):
            self.dismiss_connection()
            self.status_text.set('当前操作尚未完成，请稍后重新选择主用网卡。')
            return
        self.dismiss_connection()
        action = choice.action(self.preferred, self.usb_pause or self.device_wait or self.hotspot_active)
        if action == 'blocked':
            self.status_text.set('当前网卡状态不支持切换，请刷新后重试。')
            return
        if action == 'nearby':
            if self.adapter_names.get(choice.link[0]) != choice.name:
                self.status_text.set('网卡已变化，请刷新附近网络后重试。')
                return
            self.notebook.select(self.network_tab)
            self.filter_var.set(choice.name)
            self.search_var.set('')
            self.status_text.set(f'请先给 {choice.name} 连接 Wi-Fi，再设为主用。')
            return
        if action in ('keep', 'wait'):
            self.status_text.set(choice.name + (' 已是主用网卡' if action == 'keep' else ' 尚未取得可用 IPv4，请稍后再试'))
            return
        if self.busy():
            self.control.cancel_pending()
            self.dismiss_proposal()
            self.preference_pending = True
            self.control.priority_request = choice
            self.control.wake.set()
            self.status_text.set('暂停检测，正在验证目标网卡…')
            self.update_buttons()
        else:
            self.begin('priority', choice=choice)

    def apply_preference(self, choice):
        self.preference_pending = False
        self.preferred = choice
        self.saved_config = self.saved_config or self.cfg
        self.cfg = self.saved_config
        if choice.swapped:
            cfg = self.cfg
            self.cfg = dict(cfg, primary_interface=cfg['scout_interface'],
                            scout_interface=cfg['primary_interface'])
        self.round_completed.clear()
        self.round_states.clear()
        self.quality_rows.clear()
        self.candidate_text.set('等待验证')
        self.candidate_sub.set('主用网卡已更新')
        self.render_networks()
        self.render_results()
        self.update_buttons()

    def finish_preference(self, success):
        self.control.priority_request = None
        self.preference_pending = False
        if self.usb_pause:
            self.candidate_text.set('等待验证')
            self.candidate_sub.set('监控已停止')
            self.role_primary_text.set('主用  ' + self.primary_name)
            self.role_scout_text.set('检测  ' + self.scout_name)
        self.usb_pause = ''
        if self.preferred:
            self.cfg, self.saved_config = self.saved_config, None
            self.preferred = self.active_primary_guid = None
            self.primary_name, self.scout_name = self.cfg['primary_interface'], self.cfg['scout_interface']
            self.role_primary_text.set('主用  ' + self.primary_name)
            self.role_scout_text.set('检测  ' + self.scout_name)
            self.roles_text.set(self.role_primary_text.get() + '\n' + self.role_scout_text.get())
            self.apply_adapters(self.last_adapters, from_inventory=True)
            self.render_networks()
            self.render_results()
            if success and not self.state_path.exists():
                self.status_text.set('临时主用设置已结束，已还原 Windows 网卡优先级')

    def show_usb_pause(self, reason):
        self.usb_pause = reason
        self.control.priority_request = None
        self.preference_pending = False
        self.dismiss_connection()
        self.dismiss_proposal()
        self.dismiss_device_warning()
        self.device_wait = ''
        self.role_primary_text.set(('待命  ' if reason else '主用  ') + self.primary_name)
        self.role_scout_text.set(('待命  ' if reason else '检测  ') + self.scout_name)
        self.status_text.set('监控已暂停 · ' + reason if reason else 'USB 共享已断开，正在恢复监控…')
        self.candidate_text.set('已暂停' if reason else '等待验证')
        self.candidate_sub.set('USB 共享断开后自动恢复' if reason else '重新验证候选网络')
        self.compare_text.set(self.status_text.get())
        self.round_states.clear()
        self.round_completed.clear()
        self.update_buttons()
