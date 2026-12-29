"""Non-blocking Wi-Fi channel diagnostics and explicit, single-device restart."""
from dataclasses import dataclass
import threading

from adapter_recovery import identity
from channel_health import ChannelHealth, restart_adapter
from hotspot import connected_hotspot
from radio import band_channel
from winwifi import InstanceLock, Native


@dataclass
class Restart:
    guid: str
    device: str
    name: str
    resume: str
    temporary_primary: object
    config: dict


def disconnected(native, guid, config):
    cards = native.adapters()
    return (not connected_hotspot(cards, config) and not native.phone_usb()
            and any(a.guid == guid and a.state == 4 and not a.ssid for a in cards)
            and native.radio_enabled(guid))


def check_channel(native, guid, config, health, cancelled):
    """Only refresh the failed, idle adapter. Never enable a radio or join a network."""
    for _ in range(3):
        if cancelled.is_set() or not disconnected(native, guid, config):
            return None
        native.scan(guid)
        if cancelled.wait(5) or not disconnected(native, guid, config):
            return None
        rows = native.radio_snapshot(guid)
        if cancelled.is_set():
            return None
        channel = health.observe(guid, rows)
        if channel or len({row[2] for row in rows}) > 1:
            return channel
    return None


def restart_and_check(request, stop):
    with InstanceLock():
        if stop.is_set():
            raise RuntimeError('已取消重启。')
        text = restart_adapter(request.guid, request.device)
        if stop.is_set():
            return text
        try:
            with Native() as native:
                card = next((a for a in native.adapters() if a.guid == request.guid), None)
                if card and card.state == 4 and identity(request.guid) == request.device:
                    native.scan(request.guid)
                    if not stop.wait(5):
                        channels = {freq for _, _, freq, _ in native.radio_snapshot(request.guid)
                                    if freq and band_channel(freq)[1]}
                        if len(channels) > 1:
                            return text + f'复查发现 {len(channels)} 个信道。'
                        return text + '暂未发现多个信道，请稍后刷新。'
        except (OSError, RuntimeError):
            return text + '暂时无法复查信道。'
        return text


class AdapterTools:
    def init_adapter_tools(self):
        self.channel_health = ChannelHealth()
        self.channel_checks = {}
        self.channel_warnings = {}
        self.adapter_devices = {}
        self.restarting = None

    def clear_channel(self, guid=None):
        self.channel_health.clear(guid)
        for key in list(self.channel_checks):
            if guid is None or key == guid:
                self.channel_checks.pop(key).set()
        for key in list(self.channel_warnings):
            if guid is None or key == guid:
                del self.channel_warnings[key]

    def sync_channel_state(self, rows):
        present = {r['guid'] for r in rows}
        for guid in self.adapter_devices.keys() - present:
            self.clear_channel(guid)
            del self.adapter_devices[guid]
        for row in rows:
            guid = row['guid']
            if guid not in self.adapter_devices or not self.adapter_devices[guid]:
                self.adapter_devices[guid] = identity(guid) if not self.headless else ''
            if row['state'] == 1:
                self.clear_channel(guid)

    def failed_link(self, guid):
        if (self.headless or self.closing or self.stop.is_set() or self.restarting
                or getattr(self.control, 'game_active', False)
                or self.usb_pause or self.hotspot_active or self.device_wait or self.survey
                or guid not in self.adapter_names or guid in self.channel_checks):
            return
        if not self.channel_health.failed(guid):
            return
        token = self.channel_checks[guid] = threading.Event()
        name, config = self.adapter_names[guid], self.cfg
        self.log(f'{name} 多次连接失败，正在复查无线信道。')

        def collect():
            channel = None
            try:
                with Native() as native:
                    channel = check_channel(native, guid, config, self.channel_health, token)
            except (OSError, RuntimeError, ValueError) as exc:
                self.events.put(('log', f'{name} 暂时无法复查信道 · {exc}'))
            finally:
                self.events.put(('channel_result', (guid, token, channel)))
        threading.Thread(target=collect, name='wifi-channel-check', daemon=True).start()

    def channel_result(self, guid, token, channel):
        if self.channel_checks.get(guid) is not token:
            return
        del self.channel_checks[guid]
        if not channel or self.channel_health.suspect(guid) != channel or self.closing:
            return
        name = self.adapter_names.get(guid)
        if not name or token.is_set():
            return
        self.channel_warnings[guid] = channel
        note = f'{name} 多次连接失败，连续 3 轮只发现信道 {channel}。可在「网卡状态」重启这张网卡。'
        self.log(note)
        self.status_text.set(note)
        if self.tray and self.root.state() in ('withdrawn', 'iconic'):
            self.tray.warn(note)
        elif not getattr(self, 'host', None):
            self.confirm_classic_restart(guid, note)

    def restart_reason(self, row):
        if self.restarting:
            return '正在处理网卡重启，请稍候'
        if row['state'] == 1 or row.get('ssid'):
            return '网卡正在使用，请先断开该网卡的 Wi-Fi'
        if row['state'] != 4:
            return '网卡状态正在变化，稍后再试'
        if self.closing or self.survey or self.scanning or self.radio_panel or self.preference_pending or self.startup_pending or getattr(self, '_connection_wait', False):
            return '请等当前任务结束后再试'
        if self.hotspot_active or self.control.hotspot_active:
            return '手机热点保护中'
        if self.busy() and (self.task_kind not in ('monitor','priority') or self.stop.is_set()):
            return '请等当前任务结束后再试'
        if not self.admin:
            return '重启网卡需要管理员权限，请先以管理员身份启动'
        if not self.adapter_devices.get(row['guid']):
            return '无法确认无线设备身份，请刷新网卡列表'
        return ''

    def confirm_classic_restart(self, guid=None, alert=''):
        from tkinter import messagebox
        if not guid:
            selected = self.adapter_tree.selection()
            if not selected:
                self.status_text.set('请先选择要重启的未连接网卡。')
                return
            name = self.adapter_tree.item(selected[0], 'values')[1]
            guid = next((k for k,v in self.adapter_names.items() if v == name), None)
        row = next((a for a in self.last_adapters if a['guid']==guid), None)
        if not row:
            return
        reason = self.restart_reason(row)
        if reason:
            messagebox.showinfo('网卡状态',alert + ' ' + reason,parent=self.root)
        elif messagebox.askyesno('重启网卡', alert + f'\n仅重启 {row["name"]}，Windows 可能自动重连。原监控任务会在重启后继续。', default='no',parent=self.root):
            self.request_restart(guid)
        elif alert:
            self.ignore_channel(guid)

    def ignore_channel(self, guid):
        if guid in self.channel_warnings:
            self.channel_health.dismiss(guid)
            self.channel_warnings.pop(guid, None)

    def request_restart(self, guid):
        row = next((a for a in self.last_adapters if a['guid'] == guid), None)
        if not row or self.headless:
            raise RuntimeError('未确认目标网卡，已取消操作。')
        reason = self.restart_reason(row)
        if reason:
            raise RuntimeError(reason)
        resume = self.task_kind if self.busy() else ''
        request = Restart(guid,self.adapter_devices[guid],row['name'],resume,self.preferred,self.cfg)
        self.clear_channel()
        self.dismiss_connection()
        if resume:
            self.request_stop()
            self.restarting = request
            self.status_text.set(f'正在暂停任务，准备重启 {request.name}…')
        else:
            self.restarting = request
            self.launch_restart()

    def launch_restart(self):
        target = self.restarting
        if self.closing or not target:
            self.restarting = None
            return
        self.stop.clear()
        self.task_kind = 'restart'
        self.status_text.set(f'正在重启 {target.name} 并复查信道…')
        self.log(self.status_text.get())

        def run():
            try:
                message = restart_and_check(target, self.stop)
            except Exception as exc:
                message = f'{target.name} 重启未完成 · {exc}'
            self.events.put(('restart_done',(target, message)))
        self.worker = threading.Thread(target=run, name='wifi-restart', daemon=False)
        self.worker.start()
        self.update_buttons()

    def finish_restart(self, target, message):
        if self.restarting is not target:
            return
        self.restarting = self.worker = None
        self.log(message)
        self.status_text.set(message)
        self.inventory_revision += 1
        self.update_buttons()
        if self.closing:
            return
        self.refresh_networks(False, quiet=True)
        if not self.stop.is_set() and not self.state_path.exists():
            if target.resume == 'monitor':
                self.begin('monitor', resume_survey=target if target.temporary_primary else None)
            elif target.resume == 'priority' and target.temporary_primary:
                self.begin('priority',choice=target.temporary_primary)
