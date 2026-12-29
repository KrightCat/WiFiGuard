"""Tkinter 桌面界面。所有网络操作在工作线程；不包含截屏/录屏代码。"""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from network_policy import choose_roles, name_pattern, trusted_open
import json
import logging
from logging.handlers import RotatingFileHandler
from math import ceil
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
import traceback

from app_runtime import ROOT, elevate
from ui_view import ModernView
from radio_view import RadioPanel
from settings_ui import SettingsView
from ui_widgets import BG, PANEL, ActionButton, CYAN
from engine import Engine, load_config
from game_standby import COOLDOWN_SECONDS, RETRY_SECONDS
from priority_view import PriorityView
from adapter_tools import AdapterTools
from priority import run_preferred
from inventory import read_inventory, selected_status, display_rows
from policy import ModeControl
from winwifi import Native, is_admin
from traffic_meter import TrafficMeter
from startup import startup_mode
from single_instance import activation_token
from survey_dialog import SurveyPage
from app_icons import set_window_icon
from tray_control import TrayControl



def number(value, suffix="", places=1):
    return "未知" if value is None else f"{value:.{places}f}{suffix}"


def rate(value):
    return f"{value/1048576:.2f} MB/s" if value >= 1048576 else f"{value/1024:.1f} KB/s"


class App(AdapterTools, PriorityView, SettingsView, ModernView):
    def __init__(self, root_dir=None, headless=False, *, silent=False, activation_request=None):
        import tkinter as tk
        from tkinter import ttk
        from tkinter.scrolledtext import ScrolledText
        self.tk, self.ttk, self.headless = tk, ttk, headless
        self.base = Path(root_dir or ROOT)
        (self.base / "runtime").mkdir(parents=True, exist_ok=True)
        self.cfg = load_config(self.base / "config.json")
        self.silent_start = silent and not headless
        self.root = tk.Tk()
        if headless or self.silent_start or getattr(self, '_defer_window', False):
            self.root.withdraw()
        set_window_icon(self.root, headless=headless)
        self.root.title("WiFiGuard 5.18   ·   双网卡控制台")
        width = min(1280, max(900, self.root.winfo_screenwidth()-90))
        height = min(840, max(650, self.root.winfo_screenheight()-100))
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(min(1120, width), min(720, height))
        self.root.configure(bg=BG)
        self.events, self.stop = queue.Queue(), threading.Event()
        self.worker, self.task_kind, self.closing, self.scanning = None, "", False, False
        self.survey = None
        self.radio_panel = None
        self.inventory_stop = threading.Event()
        self.scan_thread = None
        self.adapter_names = {}
        self.inventory_revision = 0
        self.cache_pending = False
        self.cache_error = None
        self.admin = is_admin()
        self.primary_index, self.primary_ssid = None, ""
        self.primary_name, self.scout_name = self.cfg["primary_interface"], self.cfg["scout_interface"]
        self.hotspot_active = False
        self.game_pause = False
        self.clear_game_progress()
        self.init_priority()
        self.init_adapter_tools()
        self.active_primary_guid = None
        self.role_primary_text = tk.StringVar(value=f'主用  {self.primary_name}')
        self.role_scout_text = tk.StringVar(value=f'检测  {self.scout_name}')
        self.roles_text = tk.StringVar(value=f'主用  {self.primary_name}\n检测  {self.scout_name}')
        self.state_path = self.base / "runtime" / "metrics.json"
        self.selected = self.load_selection()
        self.preferences = self.read_preferences()
        initial_mode = startup_mode(self.preferences)
        self.control = ModeControl(initial_mode, self.selected)
        self.startup_pending = not headless and self.preferences.get('auto_monitor') is True
        self.startup_timer = None
        self.device_wait = ""
        self.device_banner = None
        self.network_rows, self.quality_rows, self.network_items = [], {}, {}
        self.round_states = {}
        self.round_completed = set()
        self.proposal, self.proposal_window = None, None
        self.comparison_outcome = ""
        self.traffic_key = None
        self.traffic_name = self.traffic_kind = ''
        self.traffic_stop = threading.Event()
        self.history = []
        self.logger = logging.getLogger(f"wifiguard-{id(self)}")
        self.logger.setLevel(logging.INFO)
        handler = RotatingFileHandler(self.base / "runtime" / "WiFiGuard.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        self.logger.addHandler(handler)
        self.mode_var = tk.StringVar(value=initial_mode)
        self.filter_var = tk.StringVar(value="全部网卡")
        self.search_var = tk.StringVar(value="")
        self.search_var.trace_add("write", lambda *_: self.render_networks())
        self.status_text = tk.StringVar(value="准备就绪 · 尚未开始监控")
        self.primary_text = tk.StringVar(value="等待检测")
        self.primary_sub = tk.StringVar(value=f"主用 {self.primary_name} · 职责固定")
        self.traffic_text = tk.StringVar(value="↓ —\n↑ —")
        self.traffic_sub = tk.StringVar(value="等候上网网卡")
        self.candidate_text = tk.StringVar(value="等待验证")
        self.candidate_sub = tk.StringVar(value="检测网卡会先确认候选能上网")
        self.selection_text = tk.StringVar()
        self.compare_text = tk.StringVar(value="默认使用已保存或信任的网络。手动模式只用勾选的网络，正常优选先确认，断网自动恢复。")
        self._style()
        self._build(ScrolledText)
        self.tray = None
        self.tray_control = None
        self._destroyed = False
        if not headless:
            try:
                from tray import Tray
                self.tray = Tray(lambda action: self.events.put(("tray", action)))
                self.tray_control = TrayControl(self)
            except Exception as exc:
                self.log(f"托盘暂不可用：{exc}")
        if self.silent_start:
            self.root.after(5000, self.check_startup_tray)
        self.log("5.18 " + ("已静默启动" if self.silent_start else "已打开") + "，已恢复上次模式；" + ("稍后自动开始监控。" if self.startup_pending else "尚未启动监控。"))
        if self.state_path.exists():
            self.log("上次有优先级尚未恢复，请先点击“恢复设置”。")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self.drain)
        self.root.after(1000, self.tick)
        self.activation_request = activation_request
        if not headless:
            threading.Thread(target=self.poll_traffic, name='traffic-meter', daemon=True).start()
            self.root.after(350, lambda: self.refresh_networks(False))
            self.root.after(6000, self.poll_inventory)
            self.root.after(500, self.poll_activation)
        self.update_selection_label()
        self.update_buttons()
        if self.tray_control:
            self.tray_control.sync()
        if self.startup_pending:
            self.startup_timer = self.root.after(1500, self.startup_monitor)

    def startup_monitor(self):
        """Only wait for the UI's first scan here. The worker waits for hardware."""
        self.startup_timer = None
        if self.headless or not self.startup_pending or self.closing:
            return
        if self.busy():
            self.startup_pending = False
            self.update_buttons()
            return
        if not self.admin:
            self.startup_pending = False
            self.status_text.set('自动监控需要管理员权限，请点击右上角的管理员启动按钮。')
            self.update_buttons()
            return
        if self.mode_var.get() == 'fast' and not self.selected:
            self.startup_pending = False
            self.status_text.set('手动模式尚未勾选网络，请勾选后开始比较')
            self.update_buttons()
            return
        if self.scanning:
            self.status_text.set('等待首次扫描完成，可点击停止取消…')
            self.startup_timer = self.root.after(2000, self.startup_monitor)
            self.update_buttons()
            return
        self.startup_pending = False
        self.log('启动后自动开始监控；沿用当前模式与网卡职责。')
        self.begin('monitor')

    def cancel_startup_monitor(self):
        self.startup_pending = False
        if self.startup_timer:
            self.root.after_cancel(self.startup_timer)
            self.startup_timer = None

    def dismiss_device_warning(self):
        if self.device_banner:
            self.device_banner.destroy()
            self.device_banner = None

    def warn_device(self, reason):
        if self.closing or self.stop.is_set() or reason != self.device_wait or self.device_banner:
            return
        self.log(f"已等待 1 分钟，{reason}。请检查网卡或 USB 接口，后台将继续等待。")
        bar = self.device_banner = self.inline_bar(2)
        ActionButton(bar, '知道了', self.dismiss_device_warning).pack(side='right', padx=(12,0))
        self._label(bar, text=f'{reason}  ·  已等待 1 分钟', size=14, bold=True,
                    color='#ffcb78', wraplength=700).pack(anchor='w')
        self._label(bar, text='请检查 USB 接口或设备管理器。恢复后会自动继续，点击「停止监控」可取消等待。',
                    size=12, wraplength=700).pack(anchor='w', pady=(3,0))
        if self.tray and self.root.state() in ('withdrawn', 'iconic'):
            self.tray.warn(f'{reason}。请检查 USB 接口或设备管理器，恢复后会自动继续。')

    def load_selection(self):
        try:
            values = json.loads((self.base / "runtime" / "selection.json").read_text(encoding="utf-8"))
            return {v for v in values if isinstance(v, str) } if isinstance(values, list) else set()
        except (OSError, ValueError):
            return set()

    def save_selection(self):
        path = self.base / "runtime" / "selection.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(sorted(self.selected), ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)

    def log(self, text):
        self.logger.info(text)
        self.log_widget.configure(state="normal")
        self.log_widget.insert("end", f"[{datetime.now():%H:%M:%S}] {text}\n")
        if int(self.log_widget.index("end-1c").split(".")[0]) > 1600:
            self.log_widget.delete("1.0", "400.0")
        self.log_widget.see("end")
        self.log_widget.configure(state="disabled")

    def busy(self):
        return self.worker is not None

    def update_buttons(self):
        self._action_layout()
        switchable = (
            not self.closing and not self.survey and not self.scanning and not self.preference_pending and
            (not self.busy() or (self.task_kind in ('priority','monitor') and not self.stop.is_set())))
        for button in (self.switch_button, self.switch_scout_button):
            button.configure(state='normal' if switchable else 'disabled')
        available = (not self.closing and not self.scanning and not self.survey and not self.device_wait and
                     not self.hotspot_active and (not self.busy() or
                     (self.task_kind == 'monitor' and not self.stop.is_set())))
        self.buttons['survey'].configure(state='normal' if available and not self.usb_pause and not self.preference_pending else 'disabled')
        pending_recovery = self.state_path.exists() and not self.busy()
        if pending_recovery:
            if not self.recovery_notice.winfo_manager():
                self.recovery_notice.pack(fill="x", before=self.status_line, side="top", pady=(0, 5))
        else:
            self.recovery_notice.pack_forget()
        self.buttons["monitor"].configure(text="恢复并开始" if pending_recovery else "开始监控")
        for key in ("monitor", "check", "restore", "stop", "compare", "review", "scan"):
            enabled = not self.busy()
            if key == "monitor":
                enabled = not self.closing and not self.preference_pending and (not self.busy() or
                    (self.task_kind == 'priority' and bool(self.preferred) and not self.stop.is_set()))
            elif key == "restore":
                enabled = not self.busy() and self.state_path.exists()
            elif key == "stop":
                enabled = self.startup_pending or (self.busy() and not self.stop.is_set())
            elif key == "compare":
                enabled = (self.mode_var.get() == "quick" or (self.mode_var.get() == "fast" and bool(self.selected))) and (not self.busy() or (self.task_kind == "monitor" and not self.stop.is_set())) and not self.closing
                enabled = enabled and not self.hotspot_active
            elif key == "review":
                enabled = self.mode_var.get() == "stable" and not self.hotspot_active and not self.closing and (not self.busy() or (self.task_kind == "monitor" and not self.stop.is_set()))
            elif key == "scan":
                enabled = not self.scanning and not self.closing
            if (self.device_wait or self.usb_pause or self.game_pause or self.preference_pending) and key in ("compare", "review"):
                enabled = False
            if self.restarting and key in ('scan', 'stop'):
                enabled = False
            self.buttons[key].configure(state="normal" if enabled else "disabled")

        if self.radio_panel:
            self.radio_panel.refresh_buttons()

    def update_selection_label(self):
        states = selected_status(self.selected, self.network_rows, self.cfg)
        counts = {state: list(states.values()).count(state) for state in dict.fromkeys(states.values())}
        details = ' · '.join(f'{state} {count}' for state, count in counts.items())
        self.selection_text.set(f'已勾选 {len(self.selected)} 个网络' + (' · ' + details if details else ''))

    def eligible(self, row):
        return bool(row.get("ssid"))

    def render_networks(self):
        query = self.search_var.get().strip().casefold()
        wildcard = re.compile('.*'.join(re.escape(part) for part in re.sub(r'\*+', '*', query).split('*')), re.DOTALL) if '*' in query else None
        def row_key(row):
            return (row.get("adapter_guid") or row.get("adapter_name"), row["ssid"])

        selected_rows = {row_key(self.network_items[ident]) for ident in self.network_tree.selection()
                         if ident in self.network_items}
        focused_row = self.network_items.get(self.network_tree.focus())
        focused_key = row_key(focused_row) if focused_row else None
        scroll_position = self.network_tree.yview()[0]
        self.network_tree.delete(*self.network_tree.get_children())
        self.network_items.clear()
        states = selected_status(self.selected, self.network_rows, self.cfg)
        for index, row in enumerate(display_rows(self.selected, self.network_rows)):
            if self.filter_var.get() != "全部网卡" and row["adapter_name"] != self.filter_var.get() and not row.get("missing"):
                continue
            name = row['ssid'].casefold()
            if not (wildcard.fullmatch(name) if wildcard is not None else query in name):
                continue
            eligible = self.eligible(row)
            pick = "☑" if row["ssid"] in self.selected else "☐" if eligible else "—"
            scout = self.cfg['scout_interface'].casefold().strip('{}')
            if row.get('missing'):
                state = '暂未发现（保留勾选）'
            elif row.get('connected'):
                state = '当前已连接'
            elif scout not in (row['adapter_name'].casefold(), row['adapter_guid'].casefold().strip('{}')):
                state = ('仅此网卡可见 · 检测网卡未发现' if states.get(row['ssid']) == '仅其他网卡可见' else '此网卡仅展示 · 使用检测网卡评估')
            elif not name_pattern(self.cfg).fullmatch(row['ssid']) or row['ssid'] in self.cfg['protected_hotspot_ssids']:
                state = '设置已排除'
            elif not row['connectable'] or not (row['open'] or row.get('profile')):
                state = '当前不可比较'
            elif row['open'] and not row.get('profile') and not trusted_open(self.cfg, row['ssid']):
                state = '手动勾选后可比较' if self.mode_var.get() == 'fast' else '未信任 · 仅手动连接'
            elif row['signal'] < self.cfg['minimum_signal_percent']:
                state = f'信号偏弱 · 低于 {self.cfg["minimum_signal_percent"]}%'
            else:
                state = '可比较'
            self.record_network_status(row, state)
            ident = f"network-{index}"
            tags = (["stripe"] if index % 2 else []) + (["disabled"] if not eligible else ["connected"] if row.get("connected") else [])
            signal_key = "missing" if row.get("missing") else max(0, min(100, int(row["signal"])))
            self.network_tree.insert("", "end", iid=ident, image=self.signal_icons[signal_key], values=(pick, row["ssid"], row["adapter_name"], "—" if row.get("missing") else f'{row["signal"]}%', row["security"], state, "连接…"), tags=tags)
            self.network_items[ident] = row
            key = row_key(row)
            if key in selected_rows:
                self.network_tree.selection_add(ident)
            if key == focused_key:
                self.network_tree.focus(ident)
        self.network_tree.yview_moveto(scroll_position)
        self.count_label.configure(text=f'附近网络  {len(self.network_items)}')
        self.update_selection_label()

    def record_network_status(self, row, status):
        pass

    def observe_event(self, key, value):
        pass

    def toggle_row(self, ident):
        row = self.network_items.get(ident)
        if not row or (row["ssid"] not in self.selected and not self.eligible(row)):
            self.status_text.set("此网络仅展示：网络名称无效")
            return
        if row["ssid"] in self.selected:
            self.selected.remove(row["ssid"])
        else:
            self.selected.add(row["ssid"])
        self.selection_changed()

    def network_click(self, event):
        if self.network_tree.identify_column(event.x) == "#1":
            self.toggle_row(self.network_tree.identify_row(event.y))

    def network_space(self, event):
        if self.network_tree.selection():
            self.toggle_row(self.network_tree.selection()[0])
        return "break"

    def clear_selection(self):
        self.selected.clear()
        self.selection_changed()

    def selection_changed(self):
        self.schedule_manual_compare()
        self.save_selection()
        self.control.configure(self.mode_var.get(), self.selected)
        self.dismiss_proposal()
        self.update_selection_label()
        self.render_networks()
        self.render_results()
        self.update_buttons()
        if self.mode_var.get() == "fast":
            self.compare_text.set("勾选范围已更新，请点击“比较勾选网络”。旧切换建议已失效。")

    def change_mode(self):
        self.preferences['last_mode'] = self.mode_var.get()
        self.save_preferences()
        self.schedule_manual_compare()
        self.control.configure(self.mode_var.get(), self.selected)
        self.dismiss_proposal()
        self.render_results()
        description = {
            "stable": "自动模式：循环评估附近的候选网络，主网正常时保持连接，断网用已验证的备用网络恢复。",
            "fast": "手动模式：仅比较勾选的候选网络，正常优选先确认，断网自动恢复。",
            "quick": "快速模式：比较附近的候选网络，满足切换条件后自动连接本轮最佳网络。",
        }[self.mode_var.get()]
        self.log("已切换到" + description)
        self.update_buttons()
        if self.game_pause:
            self.show_game_protection()
            return
        self.compare_text.set(description)
        if self.mode_var.get() == "quick":
            if self.busy() and self.task_kind == "monitor":
                self.control.request_compare()
                self.notebook.select(self.result_tab)
            else:
                self.status_text.set("已选择快速模式，点击“开始监控”或“立即比较并自动切换”启动")
        if self.mode_var.get() == "fast" and self.selected and self.busy() and self.task_kind == "monitor":
            self.control.request_compare()
            self.notebook.select(self.result_tab)

    def poll_inventory(self):
        if self.closing:
            return
        # Monitoring already sends complete adapter snapshots. Retry empty
        # caches and check hot-plug even when monitoring is stopped.
        missing = self.adapter_names.keys() - {r["adapter_guid"] for r in self.network_rows}
        tray_open = bool(self.tray_control and self.tray_control.panel and self.tray_control.panel.visible)
        if (self.root.winfo_viewable() or tray_open) and (missing or self.cache_error or not self.adapter_names or
                                         not self.busy() or self.task_kind != "monitor"):
            self.refresh_networks(False, quiet=True)
        self.root.after(6000, self.poll_inventory)

    def refresh_networks(self, active=True, *, quiet=False):
        if self.scanning or self.closing or (self.survey and not self.survey.finished):
            return
        if quiet:
            if self.cache_pending:
                return
            self.cache_pending = True
        else:
            self.inventory_revision += 1
            self.scanning = True
            self.inventory_stop.clear()
            self.update_buttons()
            self.status_text.set("正在按网卡读取网络列表…" if not active else "正在扫描附近网络，不更换连接…")
        revision = self.inventory_revision
        def run():
            try:
                with Native() as native:
                    data = read_inventory(native, self.cfg, self.inventory_stop, active, self.control.scout_lock)
                data.update(revision=revision, quiet=quiet)
                self.events.put(("inventory", data))
            except Exception as exc:
                self.events.put(("cache_error" if quiet else "scan_error", str(exc)))
            finally:
                self.events.put(("cache_done" if quiet else "scan_done", None))
        thread = threading.Thread(target=run, name="wifi-inventory", daemon=quiet)
        if not quiet:
            self.scan_thread = thread
        thread.start()

    def resolve_initial_roles(self, rows):
        if not rows or (self.cfg['primary_interface'] and self.cfg['scout_interface']):
            return
        resolved = choose_roles(self.cfg, [SimpleNamespace(**row) for row in rows])
        if not resolved['primary_interface']:
            return
        self.primary_name = resolved['primary_interface']
        self.scout_name = resolved['scout_interface'] or '等待第二张网卡'
        self.role_primary_text.set('主用  ' + self.primary_name)
        self.role_scout_text.set('检测  ' + self.scout_name)
        self.roles_text.set(self.role_primary_text.get() + '\n' + self.role_scout_text.get())
        # Persist on first discovery of a complete pair only. A late USB device
        # must never cause an explicit choice to be rewritten.
        if resolved['scout_interface']:
            path = self.base / 'config.json'
            if not self.headless and not path.exists():
                try:
                    with path.open('x', encoding='utf-8') as target:
                        json.dump(resolved, target, ensure_ascii=False, indent=2)
                except OSError as exc:
                    self.log(f'无法保存初始网卡分工，当前会话继续使用自动识别结果。{exc}')
            self.cfg = resolved

    def apply_adapters(self, rows, *, from_inventory=False):
        self.resolve_initial_roles(rows)
        self.sync_channel_state(rows)
        self.last_adapters = rows
        names = {row['guid']: row['name'] for row in rows}
        if names != self.adapter_names:
            self.inventory_revision += 1
            self.adapter_names = names
            options = ("全部网卡", *sorted(names.values(), key=str.casefold))
            self.adapter_filter.configure(values=options)
            if self.filter_var.get() not in options:
                self.filter_var.set("全部网卡")
            if not from_inventory:
                self.network_rows = [r for r in self.network_rows
                                     if names.get(r['adapter_guid']) == r['adapter_name']]
                self.render_networks()
                self.render_results()
                if not self.headless and self.root.winfo_viewable():
                    self.refresh_networks(False, quiet=True)
        self.adapter_tree.delete(*self.adapter_tree.get_children())
        primary_present = False
        for row in rows:
            primary = row["name"].casefold() == (self.cfg["primary_interface"] or self.primary_name).casefold() or row["guid"].casefold() == self.cfg["primary_interface"].strip("{}").casefold()
            scout = row["name"].casefold() == self.cfg["scout_interface"].casefold() or row["guid"].casefold() == self.cfg["scout_interface"].strip("{}").casefold()
            if self.active_primary_guid and (self.game_pause or (self.busy() and self.task_kind == 'monitor')):
                primary = row['guid'] == self.active_primary_guid
                scout = row['name'] == self.scout_name and not primary
            elif self.hotspot_active and self.active_primary_guid:
                primary, scout = row['guid'] == self.active_primary_guid, row['guid'] != self.active_primary_guid
            self.adapter_tree.insert("", "end", values=("主用上网" if primary else "候选检测" if scout else "其他", row["name"], "已连接" if row["state"] == 1 else "未连接", row["ssid"] or "—", f'{row["signal"]}%', row["ipv4"] or "—", "连接…" if row["ssid"] else ""))
            if primary:
                primary_present = True
                self.apply_connection(row)
        if not primary_present:
            self.primary_index, self.primary_ssid = None, ""
            self.main_panel.set_level(None)
            self.main_panel.set_quality()
            self.primary_text.set("未检测到网卡")
            self.link_detail.set("等待 Windows 识别")
            self.link_badge.set("○  主网卡未接入")
            self.primary_sub.set(f"{self.primary_name} · 未接入")

    def apply_connection(self, row):
        self.main_panel.set_level(row["signal"] if row["state"] == 1 else None)
        addr = row.get('ipv4') or '等待分配地址'
        self.link_detail.set(f'IPv4   {addr}' if row['state'] == 1 else '网卡未连接')
        if (self.primary_index, self.primary_ssid) != (row["index"], row["ssid"]):
            self.main_panel.set_quality()
        self.primary_index, self.primary_ssid, self.primary_name = row["index"], row["ssid"], row["name"]
        self.primary_text.set(row["ssid"] or "未连接")
        self.primary_sub.set(f'{row["name"]} · 信号 {row["signal"]}%' if row["state"] == 1 else f'{row["name"]} · 等待修复')
        self.link_badge.set("●  Wi-Fi 已连接" if row["state"] == 1 else "○  主网卡未连接")

    def start_primary_survey(self):
        if self.survey or not self.buttons['survey'].enabled or self.control.hotspot_active:
            return
        self.control.cancel_pending()
        self.dismiss_proposal()
        self.survey = SurveyPage(self)
        self.cancel_startup_monitor()
        if getattr(self, 'manual_timer', None):
            self.root.after_cancel(self.manual_timer)
            self.manual_timer = None
        if self.busy():
            self.survey.write('正在暂停后台监控，等待检测线程退出…')
            self.request_stop()
        else:
            self.survey.launch()

    def open_radio(self):
        if not self.radio_panel and not self.survey and not self.closing:
            self.radio_panel = RadioPanel(self)

    def start_full_review(self, *, preselect=False):
        if self.usb_pause or self.preference_pending or self.control.game_active:
            return
        if self.device_wait or self.mode_var.get() != 'stable' or self.hotspot_active or self.control.hotspot_active:
            return
        if self.busy() and (self.task_kind != 'monitor' or self.stop.is_set()): return
        self.control.configure('stable', self.selected)
        self.control.request_compare(review_all=True, preselect=preselect)
        self.dismiss_proposal()
        self.notebook.select(self.result_tab)
        label = '智能预筛选' if preselect else '一键评测'
        self.compare_text.set(f'{label}已排队，每网观察 {self.cfg["survey_observe_seconds"]:g} 秒，连接和测速另计，确认后才切换。')
        if not self.busy(): self.begin('monitor')

    def start_compare(self):
        if self.usb_pause or self.preference_pending or self.control.game_active:
            return
        if self.device_wait:
            self.compare_text.set(self.device_wait)
            return
        if self.hotspot_active or self.control.hotspot_active:
            self.compare_text.set('热点保护中，已暂停比较和下载测速；热点断开后自动恢复原模式。')
            return
        mode = self.mode_var.get()
        if mode == "fast" and not self.selected:
            self.status_text.set("请先在附近网络列表勾选至少一个可比较网络")
            return
        self.control.configure(self.mode_var.get(), self.selected)
        self.dismiss_proposal()
        self.notebook.select(self.result_tab)
        if self.busy() and self.task_kind == "monitor":
            self.control.request_compare()
            self.compare_text.set("比较已排队，主网卡保持当前连接…")
        elif not self.busy():
            self.begin("monitor")

    def begin(self, kind, *, choice=None, resume_survey=None):
        promote = (self.busy() and self.task_kind == 'priority' and self.preferred and not self.preference_pending
                   and kind == 'monitor' and not self.stop.is_set())
        if self.closing or (self.busy() and not promote):
            return
        self.cancel_startup_monitor()
        if kind in ("monitor", "restore", "priority") and not self.admin:
            self.status_text.set("请先点击顶部“以管理员身份重启”，再开始监控或比较")
            self.log("自动切换/比较需要管理员权限以固定网卡优先级。")
            return
        try:
            if not promote:
                self.cfg = load_config(self.base / "config.json")
                self.resolve_initial_roles(self.last_adapters)
        except Exception as exc:
            self.status_text.set("配置错误："+str(exc))
            return
        self.control.configure(self.mode_var.get(), self.selected)
        if kind == "monitor" and self.mode_var.get() in ("fast", "quick"):
            if self.mode_var.get() == "fast" and not self.selected:
                self.status_text.set("手动模式需要先勾选网络")
                return
            self.control.request_compare()
        if kind == 'monitor':
            self.preferences['last_mode'] = self.mode_var.get()
            self.save_preferences()
        if resume_survey:
            self.saved_config = self.cfg
            self.preferred = resume_survey.temporary_primary
            self.cfg = resume_survey.config
        self.task_kind = kind
        if promote:
            self.priority_monitor.set()
            self.status_text.set('正在沿用指定主网卡开始监控…')
            self.update_buttons()
            return
        self.preference_pending = choice is not None
        self.priority_monitor = threading.Event()
        if kind == 'monitor':
            self.priority_monitor.set()
        self.stop.clear()
        self.status_text.set("正在核对目标网卡…" if choice else
                             {"monitor": "正在启动监控…", "check": "正在检测主连接…", "restore": "正在恢复优先级…"}[kind])
        def run():
            try:
                emit = lambda key, value: self.events.put((key, value))
                engine = Engine(self.base, self.cfg, self.stop, emit, self.control)
                if resume_survey:
                    engine.default_config = self.saved_config
                    if self.preferred.swapped:
                        engine.config = dict(self.cfg, hotspot_interface=self.cfg['primary_interface'])
                result = run_preferred(engine, choice, self.priority_monitor) if choice else engine.run(kind)
                if kind == "check" and result and not self.stop.is_set():
                    with Native() as native:
                        primary, _ = engine.select_roles(native.adapters())
                        metrics = engine.quality.measure(native, primary, self.stop)
                        if metrics:
                            emit("quality", metrics.row())
                self.events.put(("done", (True, result)))
            except Exception as exc:
                self.logger.error("任务异常\n%s", traceback.format_exc())
                self.events.put(("priority_error" if choice else "error", str(exc)))
                self.events.put(("done", (False, False)))
        self.worker = threading.Thread(target=run, name="wifi-engine", daemon=False)
        self.worker.start()
        self.update_buttons()

    def request_stop(self):
        self.clear_channel()
        if self.restarting and self.task_kind != 'restart':
            self.restarting = None
        self.cancel_startup_monitor()
        self.dismiss_device_warning()
        if getattr(self, "manual_timer", None):
            self.root.after_cancel(self.manual_timer)
            self.manual_timer = None
        self.stop.set()
        self.clear_game_progress()
        if self.game_pause:
            self.candidate_text.set('正在停止')
            self.candidate_sub.set('正在结束游戏保护')
            self.compare_text.set('正在结束游戏保护')
        self.control.cancel_pending()
        self.dismiss_proposal()
        self.status_text.set("正在停止并恢复原优先级，请稍候…" if self.busy() else "监控已停止 · 当前连接保留")
        self.update_buttons()

    def render_results(self):
        self.result_tree.delete(*self.result_tree.get_children())
        states = selected_status(self.selected, self.network_rows, self.cfg)
        rows = list(self.quality_rows.values())
        if self.mode_var.get() == "fast":
            rows = [r for r in rows if r["ssid"] in self.selected or r['ssid'] == self.primary_ssid]
        if self.mode_var.get() == 'fast':
            rows.sort(key=lambda r: (r['ssid'] in self.round_completed, r['online'], r.get('stable', False),
                                    r['score']+min(20, r.get('download_mbps') or 0)), reverse=True)
        else:
            rows.sort(key=lambda r: (r["ssid"] in self.round_completed, r["online"], r["score"]), reverse=True)
        for index, row in enumerate(rows, 1):
            stamp = datetime.fromtimestamp(row["measured_at"]).strftime("%H:%M:%S")
            current = row['ssid'] in self.round_completed
            phase = self.round_states.get(row['ssid'], states.get(row['ssid'], '等待下一轮'))
            history = ('本轮结果 · ' if current else '历史记录（不用于本轮推荐） · ' + phase + ' · ')
            values = (index if current else "—", row["ssid"], row["adapter_name"], number(row["loss_pct"], "%"), number(row["latency_ms"]),
                      number(row["jitter_ms"]), f'{row["signal"]}%', number(row["score"]),
                      number(row.get('download_mbps')), f"{row.get('observation_seconds', 0):.0f} 秒 / {row.get('observations', 0)} 次", stamp,
                      history + ("主用 · " if row["ssid"] == self.primary_ssid else "") + f'{row["received"]}/{row["samples"]} 回应 · ' + row["note"])
            self.result_tree.insert("", "end", values=(*values, "连接…"), tags=("best",) if index == 1 and row["online"] and current else ("stripe",) if index % 2 == 0 else ())

        if self.mode_var.get() == 'fast':
            for ssid in sorted(self.selected - self.quality_rows.keys()):
                phase = self.round_states.get(ssid, states.get(ssid, '等待检测'))
                values = ('—', ssid, self.cfg['scout_interface'], *(['—'] * 8), phase, '连接…')
                self.result_tree.insert('', 'end', values=values)

    def dismiss_proposal(self):
        if self.proposal_window:
            self.proposal_window.destroy()
            self.proposal_window = None
        self.proposal = None

    def show_proposal(self, proposal):
        scope = self.control.snapshot()
        if scope.mode != proposal.get("mode", "fast") or scope.generation != proposal["generation"] or (scope.mode == "fast" and proposal["ssid"] not in scope.selected):
            return
        self.dismiss_proposal()
        self.proposal = proposal
        if not self.headless and not self.silent_start and self.root.state() in ('withdrawn', 'iconic'):
            self.root.deiconify()
        tk = self.tk
        bar = self.proposal_window = self.inline_bar(2)
        metric = proposal["metrics"]
        buttons = tk.Frame(bar, bg=PANEL)
        buttons.pack(side='right', padx=(10,0))
        ActionButton(buttons, "暂不更换", lambda: self.answer_proposal(False)).pack(side="right")
        ActionButton(buttons, "立即更换", lambda: self.answer_proposal(True),
                     kind="blue", glyph="check").pack(side="right", padx=(0,10))
        info = tk.Frame(bar, bg=PANEL)
        info.pack(side='left', fill='x', expand=True)
        self._label(info, text=f'推荐 {proposal["ssid"]}    ·    是否让 {self.primary_name} 切换？',
                    bold=True, color=CYAN, size=15, wraplength=590).pack(anchor='w')
        stats = (f'{metric["adapter_name"]} 测得    丢包 {number(metric["loss_pct"], "%")}    '
                 f'延迟 {number(metric["latency_ms"])} ms    抖动 {number(metric["jitter_ms"])} ms    '
                 f'信号 {metric["signal"]}%    下载 {number(metric.get("download_mbps"))} Mbps    '
                 f'评分 {metric["score"]}    观察 {metric.get("observation_seconds",0):.0f} 秒')
        note = '切换可能短暂断网，未确认则保留当前连接。'
        if scope.mode == "fast" and proposal["primary_ssid"] not in scope.selected:
            note += "当前网络未勾选，仅作对照。"
        self._label(info, text=stats, size=12, wraplength=590).pack(anchor='w', pady=(4,2))
        self._label(info, text=note, size=12, color='#a3b6cc', wraplength=590).pack(anchor='w')

    def answer_proposal(self, yes):
        if not self.proposal:
            return
        token = self.proposal["token"]
        accepted = self.control.answer(token, yes)
        self.dismiss_proposal()
        if not yes:
            self.compare_text.set("已保留当前网络。监控期间会定时继续比较，下次推荐仍需确认。")
        elif accepted:
            self.status_text.set("已确认更换，正在等待主网卡执行…")
        else:
            self.compare_text.set("该建议已失效，请重新比较后确认。")

    def clear_game_progress(self):
        self.game_repair = ''
        self.game_standby = ''
        self.game_retry_at = 0

    def game_retry_hint(self):
        # Display the earliest retry time. The controller alone schedules it.
        if not self.game_retry_at or self.game_repair:
            return ''
        left = ceil(self.game_retry_at - time.monotonic())
        if left <= 0:
            return '等待重试'
        if self.game_standby.startswith('备用重试 · '):
            return f'最早 {left} 秒后试下一名'
        return f'{left} 秒后重试'

    def show_game_protection(self):
        if not self.game_pause or self.usb_pause or self.device_wait or self.stop.is_set():
            return
        title = f'{self.control.game_name} 游戏保护'.strip()
        note = self.game_repair or self.game_standby or '备用卡按排名尝试，连通后停止轮换，掉线后重新准备。'
        phase, _, ssid = self.game_standby.partition(' · ')
        heading, detail = title, note
        if not self.game_repair and ssid:
            if phase == '已接管':
                heading, detail = '等待备用', f'{self.primary_name} 已接管 · 另一张卡按排名预连'
            elif phase == '备用重试':
                hint = self.game_retry_hint()
                heading, detail = ssid, f'备用重试 · {hint}'
                note = f'{ssid} 未就绪 · {hint}'
            elif phase == '等待候选':
                heading, detail = self.game_retry_hint(), '等待候选 · 本轮暂无可用网络'
                note = f'{detail} · {heading}'
            elif phase in ('准备备用', '备用就绪') and ssid != self.primary_ssid:
                heading, detail = ssid, f'{title} · {phase}'
        self.candidate_text.set(heading)
        self.candidate_sub.set(detail)
        self.compare_text.set(f'{title} · {note}')

    def drain(self):
        for _ in range(180):
            try:
                key, value = self.events.get_nowait()
            except queue.Empty:
                break
            if (self.game_pause or self.control.game_active) and (
                    key.startswith('comparison_') or key in ('automatic_switch', 'proposal', 'candidate', 'scoutstatus', 'link_failed')):
                continue
            self.observe_event(key, value)
            if key == 'link_failed':
                self.failed_link(value)
            elif key == 'channel_result':
                self.channel_result(*value)
            elif key == 'restart_done':
                self.finish_restart(*value)
            elif key == 'traffic_sample':
                self.apply_traffic(*value)
            elif key == 'priority_options':
                self.show_priority(*value)
            elif key == 'preferred':
                self.apply_preference(value)
            elif key in ('game_repair', 'game_standby'):
                if self.control.game_active and not (self.stop.is_set() or self.usb_pause or self.device_wait):
                    if key == 'game_repair':
                        self.game_repair = value or ''
                    else:
                        self.game_standby = value or ''
                        phase = self.game_standby.partition(' · ')[0]
                        delay = {'备用重试': RETRY_SECONDS, '等待候选': COOLDOWN_SECONDS}.get(phase)
                        self.game_retry_at = time.monotonic() + delay if delay else 0
                    self.show_game_protection()
            elif key == 'game_name':
                self.show_game_protection()
            elif key == 'game_pause':
                self.game_pause = bool(value and not self.stop.is_set())
                if not self.game_pause:
                    self.clear_game_progress()
                self.comparison_outcome = ""
                self.round_completed.clear()
                self.round_states.clear()
                self.dismiss_proposal()
                if self.game_pause:
                    self.clear_channel()
                    if getattr(self, 'manual_timer', None):
                        self.root.after_cancel(self.manual_timer)
                        self.manual_timer = None
                    self.show_game_protection()
                elif not self.usb_pause and not self.device_wait:
                    note = ('手机热点保护中' if self.hotspot_active
                            else '监控已停止' if self.stop.is_set() else '正在重新检查网络…')
                    self.status_text.set(note)
                    self.candidate_text.set('手机热点保护' if self.hotspot_active else '等待验证')
                    self.candidate_sub.set(note)
                    self.compare_text.set(note)
                self.render_results()
                self.update_buttons()
            elif key == 'usb_pause' and not self.stop.is_set():
                if value:
                    self.clear_channel()
                    self.clear_game_progress()
                self.show_usb_pause(value)
                self.show_game_protection()
            elif key == 'priority_error':
                self.preference_pending = False
                self.update_buttons()
                self.status_text.set(value)
                self.log('主用网卡任务未完成 · ' + value)
                if not self.stop.is_set() and not self.closing:
                    self.dismiss_connection()
                    panel = self.connection_panel = self.tk.Frame(self.dashboard, bg=PANEL, padx=16, pady=10)
                    panel.grid(row=3, column=0, sticky='ew', pady=(0,10))
                    self._label(panel, text=value, color='#ffcb78', wraplength=680).pack(side='left')
                    ActionButton(panel, '知道了', self.dismiss_connection).pack(side='right')
            elif key == 'radio_refresh':
                panel, issue = value
                if self.radio_panel is panel:
                    panel.after_scan(issue)
            elif key == 'radio_snapshot':
                panel, data = value
                if self.radio_panel is panel:
                    panel.update(data)
            elif key == 'survey':
                self.survey.handle(*value)
            elif key == "log":
                self.log(value)
            elif key == "device_wait" and not self.stop.is_set():
                self.control.priority_request = None
                self.preference_pending = False
                self.dismiss_device_warning()
                self.dismiss_proposal()
                self.device_wait = value
                if value:
                    self.clear_game_progress()
                if value.startswith("Wi-Fi 已关闭"):
                    self.primary_text.set("Wi-Fi 已关闭")
                    self.link_detail.set("请在 Windows 打开 Wi-Fi")
                self.status_text.set(value or "网卡已就绪，正在恢复监控…")
                self.candidate_text.set("已暂停" if value else "等待验证")
                self.candidate_sub.set("等待网卡就绪" if value else "重新验证候选网络")
                self.compare_text.set(value or "网卡已恢复，将重新评估候选网络。")
                if value:
                    self.round_completed.clear()
                    self.round_states.clear()
                    self.render_results()
                self.show_game_protection()
                self.update_buttons()
            elif key == "device_warning":
                self.warn_device(value)
            elif key == "status" and not self.stop.is_set():
                self.status_text.set(value)
            elif key == "connection":
                self.apply_connection(value)
            elif key == "roles":
                changed = self.active_primary_guid != value['primary']['guid']
                self.primary_name, self.scout_name = value["primary"]["name"], value["scout"]["name"]
                self.active_primary_guid = value['primary']['guid']
                other_role = '待命' if self.hotspot_active else '备用' if self.game_pause else '检测'
                self.role_primary_text.set(f'主用  {self.primary_name}')
                self.role_scout_text.set(f'{other_role}  {self.scout_name}')
                self.roles_text.set(f'{self.role_primary_text.get()}\n{self.role_scout_text.get()}')
                if self.game_pause and getattr(self, 'last_adapters', None):
                    # A handover may precede the next inventory update. Keep both
                    # displayed links in sync without triggering a Wi-Fi scan.
                    pair = {(a['guid'], a['index']): a for a in (value['primary'], value['scout'])}
                    rows = [pair.get((a['guid'], a['index']), a) for a in self.last_adapters]
                    if changed or rows != self.last_adapters:
                        self.apply_adapters(rows, from_inventory=True)
                self.apply_connection(value["primary"])
                if changed:
                    self.show_game_protection()
            elif key == 'hotspot':
                self.hotspot_active = value
                if value: self.clear_channel()
                if value:
                    self.dismiss_proposal()
                    self.candidate_text.set('手机热点保护')
                    self.compare_text.set('热点保护中，比较、下载测速和自动切换已暂停。')
                else:
                    self.candidate_text.set('等待验证')
                    self.primary_name, self.scout_name = self.cfg['primary_interface'], self.cfg['scout_interface']
                    self.active_primary_guid = None
                    self.role_primary_text.set(f'主用  {self.primary_name}')
                    self.role_scout_text.set(f'检测  {self.scout_name}')
                    self.roles_text.set(f'{self.role_primary_text.get()}\n{self.role_scout_text.get()}')
                self.show_game_protection()
                self.update_buttons()
            elif key == "adapters":
                self.apply_adapters(value)
            elif key == "quality":
                self.quality_rows[value["ssid"]] = value
                self.round_completed.add(value["ssid"])
                self.round_states[value["ssid"]] = "本轮已测"
                self.render_results()
                if value["ssid"] == self.primary_ssid and value['adapter_name'] == self.primary_name:
                    loss = number(value["loss_pct"], "%") if value["loss_pct"] is not None else '—'
                    latency = number(value["latency_ms"], " ms") if value["latency_ms"] is not None else '—'
                    self.main_panel.set_quality(f'丢包   {loss}      延迟   {latency}')
                    self.primary_sub.set(f'{self.primary_name} · 丢包 {number(value["loss_pct"], "%")} · {number(value["latency_ms"])} ms')
            elif key == "candidate":
                if value:
                    self.candidate_text.set(value["ssid"])
                    self.candidate_sub.set(f'信号 {value["signal"]}% · 检测 {number(value["latency_ms"])} ms')
                elif not self.hotspot_active:
                    self.candidate_text.set("等待验证")
                    self.candidate_sub.set("等待下一轮检测")
            elif key == "scoutstatus":
                self.candidate_sub.set(value)
                if self.mode_var.get() in ('stable', 'fast', 'quick'):
                    self.comparison_outcome = value
                    self.compare_text.set(value)
            elif key == 'scout_inventory':
                guid, rows = value
                if self.adapter_names and guid not in self.adapter_names:
                    continue
                self.network_rows = [r for r in self.network_rows if r['adapter_guid'] != guid] + rows
                self.render_networks()
                self.render_results()
            elif key == "comparison_begin":
                self.comparison_outcome = ""
                self.round_completed.clear()
                self.round_states = {ssid: "本轮排队中" for ssid in value}
                self.render_results()
                self.compare_text.set(f"开始比较 {len(value)} 个网络；" + ("完成后自动切换到本轮最佳网络。" if self.mode_var.get() == "quick" else "正常保持连接，断网使用已验证候选恢复。" if self.mode_var.get() == "stable" else "正常优选先确认，断网自动恢复。"))
            elif key == "comparison_progress":
                self.round_states[value["ssid"]] = "正在检测"
                self.render_results()
                self.compare_text.set(f'正在比较 {value["current"]}/{value["total"]}：{value["ssid"]}，可停止监控取消本轮。')
            elif key == 'comparison_deferred':
                self.round_states[value['ssid']] = value['reason']
                self.render_results()
            elif key == "comparison_complete":
                interval = self.cfg['scout_interval_seconds'] if self.mode_var.get() == 'quick' else self.cfg['manual_compare_interval_seconds']
                self.compare_text.set(f"本轮评估完成，{interval} 秒后继续。" + ("快速模式按分差自动选择。" if self.mode_var.get() == "quick" else "正常保持主用连接，持续更新备用评估。" if self.mode_var.get() == "stable" else "正常优选先确认，断网时只用勾选的候选网络 自动恢复。"))
                self.render_results()
            elif key == "comparison_wait":
                if (not self.hotspot_active and not self.stop.is_set() and self.control.current(value['generation'])
                        and self.mode_var.get() in ('stable', 'fast', 'quick')):
                    if not value['selected']:
                        self.compare_text.set("请勾选要比较的网络，监控期间会自动按所选范围继续比较。")
                    elif value['awaiting']:
                        self.compare_text.set("等待本次推荐确认或执行；建议过期后自动继续比较。")
                    else:
                        outcome = self.comparison_outcome or "本轮已结束，主用连接保持。"
                        self.compare_text.set(f"{outcome} · {value['seconds']} 秒后再次比较")
            elif key == "automatic_switch":
                self.candidate_text.set(value['ssid'])
                self.compare_text.set(f"本轮最佳 {value['ssid']}，参考分 {value['score']}；主用网卡即将自动切换。")
                self.log(f"快速模式选出 {value['ssid']}，交给 {self.primary_name} 自动连接。")
            elif key == "proposal":
                self.show_proposal(value)
            elif key == "proposal_invalid":
                self.dismiss_proposal()
            elif key == "inventory":
                quiet = value.get("quiet", False)
                if value.get("revision", self.inventory_revision) != self.inventory_revision:
                    if not quiet and not self.closing:
                        self.status_text.set("网卡已变化，正在更新列表…")
                        self.root.after(150, lambda: self.refresh_networks(False))
                    continue
                if quiet and (self.closing or self.survey):
                    continue
                self.cache_error = None
                changed = self.network_rows != value["rows"]
                topology_changed = self.adapter_names != {a["guid"]: a["name"] for a in value["adapters"]}
                self.network_rows = value["rows"]
                self.apply_adapters(value["adapters"], from_inventory=True)
                off = value.get("radio_off", ())
                if self.primary_name in [self.adapter_names.get(guid) for guid in off] and not self.primary_ssid:
                    self.primary_text.set("Wi-Fi 已关闭")
                    self.link_detail.set("请在 Windows 打开 Wi-Fi")
                if changed or topology_changed or not quiet:
                    self.render_networks()
                    self.render_results()
                if quiet:
                    continue
                if self.usb_pause:
                    self.status_text.set('监控已暂停 · ' + self.usb_pause)
                elif self.device_wait:
                    self.status_text.set(self.device_wait)
                elif off and len(off) == len(self.adapter_names):
                    self.status_text.set("Wi-Fi 已关闭，请在 Windows 开启后重试")
                elif not self.hotspot_active:
                    prefix = '检测网卡忙，已读取系统缓存 · ' if value.get("cached_busy") else "已读取 "
                    self.status_text.set(f'{prefix}{len(value["adapters"])} 张网卡，共 {len(value["rows"])} 条网络记录')
                for guid, error in value["errors"].items():
                    name = next((a["name"] for a in value["adapters"] if a["guid"] == guid), guid)
                    self.log(f"{name} 未能扫描/读取（可能关闭）：{error}")
            elif key == "direct_done":
                self.worker = None
                self.update_buttons()
                self.refresh_networks(False)
            elif key == "cache_done":
                self.cache_pending = False
            elif key == "cache_error":
                if self.cache_error != value:
                    self.log("读取网卡缓存失败，将自动重试：" + value)
                    self.cache_error = value
            elif key == "scan_error":
                self.log("扫描失败："+value)
            elif key == "scan_done":
                self.scanning, self.scan_thread = False, None
                self.update_buttons()
            elif key == "error":
                self.status_text.set("操作未完成，请查看运行日志")
                self.log("错误："+value)
            elif key == "done":
                success, _ = value
                self.game_pause = False
                self.clear_game_progress()
                self.worker = None
                self.device_wait = ""
                self.dismiss_device_warning()
                if success and self.task_kind == "monitor":
                    self.status_text.set("监控已停止 · 当前连接保留")
                if self.state_path.exists() and self.task_kind != "check":
                    self.status_text.set("仍有优先级未恢复，请点击恢复设置")
                self.finish_preference(success)
                if self.restarting:
                    if success and not self.state_path.exists():
                        self.launch_restart()
                    else:
                        self.restarting = None
                        self.status_text.set('旧任务未安全结束，请先恢复优先级，已取消重启。')
                self.update_buttons()
                if self.survey and not self.survey.finished and not self.closing:
                    self.survey.launch()
            elif key == "tray" and self.tray_control:
                self.tray_control.event(value)
                if self._destroyed:
                    return
        if self.closing and not self.busy() and not self.scanning:
            self.destroy()
            return
        if self.tray_control:
            self.tray_control.poll()
        self.root.after(100, self.drain)

    def poll_traffic(self):
        meter = None
        while not self.traffic_stop.is_set():
            try:
                meter = meter or TrafficMeter()
                sample = meter.read()
            except (OSError, RuntimeError, ValueError, AttributeError):
                meter = None
                sample = (None, '', None)
            self.events.put(('traffic_sample', sample))
            self.traffic_stop.wait(1)

    def apply_traffic(self, source, kind, values):
        if source != self.traffic_key:
            self.traffic_chart.reset()
            self.traffic_key = source
        self.traffic_name = source[1] if source else ''
        self.traffic_kind = kind
        self.traffic_sub.set(self.traffic_name or '等候上网网卡')
        if values is not None:
            self.traffic_text.set(f"↓ {rate(values[0])}\n↑ {rate(values[1])}")
            self.traffic_chart.push(*values)
        else:
            self.traffic_text.set("↓ —\n↑ —")
            self.traffic_chart.push(None, None)

    def tick(self):
        for guid in list(self.channel_warnings):
            if not self.channel_health.suspect(guid):
                del self.channel_warnings[guid]
        if self.game_retry_at and not self.game_repair:
            self.show_game_protection()
        if self.proposal:
            if not self.control.current(self.proposal["generation"]) or time.monotonic() > self.proposal["expires_at"]:
                self.control.answer(self.proposal["token"], False)
                self.dismiss_proposal()
                self.compare_text.set("推荐已过期，本次不切换；监控期间会自动继续比较。")
        self.root.after(1000, self.tick)

    def edit_config(self):
        self.open_settings()

    def tray_navigate(self, action):
        if self.survey or self.radio_panel or getattr(self,'settings_window',None):
            return
        if action=='settings':
            self.edit_config()
        elif action=='logs':
            self.notebook.select(self.log_tab)
        elif action=='assess':
            self.notebook.select(self.network_tab)
            self.status_text.set('请选择上方的比较、评测或检测按钮。')

    def show_window(self):
        if self.closing:
            return
        self.silent_start = False
        self.root.deiconify()
        self.root.lift()
        if not self.headless:
            self.refresh_networks(False, quiet=True)

    def check_startup_tray(self):
        if self.silent_start and not self.closing and not (self.tray and self.tray.ready.is_set()):
            self.log('托盘图标未就绪，已显示主窗口。')
            self.show_window()

    def poll_activation(self):
        if self.closing:
            return
        value = activation_token(self.base)
        if value is not None and value != self.activation_request:
            self.activation_request = value
            self.show_window()
            self.root.focus_force()
        self.root.after(500, self.poll_activation)

    def restart_admin(self):
        if self.busy() or self.scanning:
            self.log("请先停止当前操作，再以管理员身份重启。")
            return
        try:
            self.save_selection()
            elevate(['--wait-for-instance'])
            self.destroy()
        except Exception as exc:
            self.log(str(exc))

    def hide_to_tray(self):
        self.root.withdraw() if self.tray and self.tray.ready.is_set() else self.root.iconify()

    def close(self):
        action = self.preferences.get("close_action", "ask")
        if action == "tray":
            self.hide_to_tray()
            return
        if action == "ask" and not self.headless:
            self.ask_close()
            return
        self.exit_app()

    def exit_app(self):
        self.cancel_startup_monitor()
        self.dismiss_proposal()
        if self.busy() or self.scanning:
            self.closing = True
            self.inventory_stop.set()
            self.request_stop()
        else:
            self.destroy()

    def destroy(self):
        if self._destroyed:
            return
        self._destroyed = True
        self.traffic_stop.set()
        self.clear_channel()
        if self.tray_control:
            self.tray_control.close()
        self.cancel_startup_monitor()
        self.dismiss_proposal()
        if self.tray:
            self.tray.close()
            thread = getattr(self.tray, 'thread', None)
            if thread and thread.is_alive():
                thread.join(timeout=.4)
        for handler in self.logger.handlers[:]:
            handler.close()
            self.logger.removeHandler(handler)
        self.root.destroy()

    def run(self):
        self.root.mainloop()
