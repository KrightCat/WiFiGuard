"""仅测试程序自己的隐藏 Tk 组件，不获取屏幕图像、不发送系统输入。"""
from pathlib import Path
import tempfile
import time

from gui import App
from quality import QualityResult
from ui_widgets import ActionButton


def run(report=None):
    checks = []
    with tempfile.TemporaryDirectory() as folder:
        from demo_fixture import seed_config
        seed_config(folder)
        app = App(root_dir=folder, headless=True)
        try:
            app.root.update_idletasks()
            assert app.mode_var.get() == "stable"
            assert app.control.snapshot().mode == "stable"
            assert app.worker is None
            assert app.root.state() == "withdrawn"
            assert app.nav_buttons["stable"].selected
            assert not app.nav_buttons["fast"].selected
            checks.append("默认稳定模式，未启动监控")
            app.state_path.write_text('{}', encoding='utf-8')
            app.update_buttons()
            assert app.buttons['monitor'].enabled
            assert app.buttons['monitor'].text == '恢复并开始'
            assert app.recovery_notice.winfo_manager() == 'pack'
            app.events.put(('inventory', dict(rows=[], adapters=[], errors={})))
            app.drain()
            assert app.recovery_notice.winfo_manager() == 'pack'
            app.state_path.unlink()
            app.update_buttons()
            assert app.buttons['monitor'].text == '开始监控'
            assert not app.recovery_notice.winfo_manager()
            checks.append('恢复记录不会禁用开始入口，恢复提示不会被扫描结果覆盖')
            import tkinter as tk
            from unittest.mock import patch
            def descendants(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from descendants(child)
            with patch('settings_ui.tk.Toplevel', side_effect=AssertionError('独立窗口')):
                app.open_settings()
                assert app.settings_window.winfo_toplevel() is app.root
                assert not app.dashboard.winfo_manager() and not app.navbar.winfo_manager()
                assert app.section.winfo_manager() == 'pack'
                assert not app.startup_vars['launch'].get()
                assert app.startup_vars['silent'].get()
                assert app.startup_vars['rescan'].get()
                app.startup_vars['rescan'].set(False)
                app.startup_vars['silent'].set(False)
                assert not app.startup_vars['monitor'].get()
                app.startup_vars['monitor'].set(True)
                # 仅保存启动偏好时，不要求停止已在运行的监控。
                running_worker = object()
                app.worker = running_worker
                assert not any(isinstance(w, ActionButton) and w.text == '最小化到托盘' for w in descendants(app.settings_window))
                assert len([w for w in descendants(app.settings_window) if w.winfo_class() == 'TEntry']) >= 24
                save = next(w for w in descendants(app.settings_window) if isinstance(w, ActionButton) and w.text == '应用')
                save.invoke()
                assert app.settings_window.winfo_exists()
                assert app.settings_status.get().startswith('已应用 ')
                next(w for w in descendants(app.settings_window) if isinstance(w, ActionButton) and w.text == '取消').invoke()
                assert not app.settings_window.winfo_exists()
                assert app.cfg['ssid_filter'] == 'Lab-???-AP'
                assert app.read_preferences()['auto_monitor'] is True
                assert app.read_preferences()['silent_at_logon'] is False
                assert app.worker is running_worker
                app.worker = None
                assert app.worker is None, '保存自动监控开关不能立即操作网络'
                app.open_settings()
                assert app.startup_vars['monitor'].get()
                assert not app.startup_vars['silent'].get()
                assert not app.startup_vars['rescan'].get()
                app.startup_vars['rescan'].set(True)
                app.startup_vars['silent'].set(True)
                app.startup_vars['monitor'].set(False)
                save = next(w for w in descendants(app.settings_window) if isinstance(w, ActionButton) and w.text == '应用')
                save.invoke()
                assert app.read_preferences()['auto_monitor'] is False
                assert app.read_preferences()['silent_at_logon'] is True
                assert app.read_preferences()['usb_rescan'] is True
                checks.append('网卡丢失时自动重扫 USB 开关可保存并重新读取')
                checks.append('登录静默启动和自动监控可独立应用和重读，不改变当前监控状态')
                next(w for w in descendants(app.settings_window) if isinstance(w, ActionButton) and w.text == '取消').invoke()
                app.ask_close()
                choices = [w.text for w in descendants(app.close_window) if isinstance(w, ActionButton)]
                assert '最小化到托盘' in choices and '直接关闭' in choices
                assert app.close_window.winfo_toplevel() is app.root
                app.escape()
                assert not app.close_window.winfo_exists()
                assert app.dashboard.winfo_manager() == 'grid'
                app.open_settings()
                download = next(w for w in descendants(app.settings_window)
                                if w.winfo_class() == 'TCheckbutton' and '每网络' in w.cget('text'))
                assert download.instate(['selected'])
                download.invoke()
                next(w for w in descendants(app.settings_window)
                     if isinstance(w, ActionButton) and w.text == '应用').invoke()
                assert app.cfg['manual_download_enabled'] == 0
                next(w for w in descendants(app.settings_window) if isinstance(w, ActionButton) and w.text == '取消').invoke()
                app.open_settings()
                download = next(w for w in descendants(app.settings_window)
                                if w.winfo_class() == 'TCheckbutton' and '每网络' in w.cget('text'))
                assert not download.instate(['selected'])
                download.invoke()
                next(w for w in descendants(app.settings_window)
                     if isinstance(w, ActionButton) and w.text == '应用').invoke()
                assert app.cfg['manual_download_enabled'] == 1
                next(w for w in descendants(app.settings_window) if isinstance(w, ActionButton) and w.text == '取消').invoke()
                checks.append('少量下载测速可在内置设置关闭、保存、重读及重新开启')
                def settings_button(text):
                    return next(w for w in descendants(app.settings_window) if isinstance(w, ActionButton) and w.text == text)
                app.open_settings()
                assert app.cfg['survey_observe_seconds'] == 8 and app.cfg['manual_observe_seconds'] == 60
                app.settings_vars['survey_observe_seconds'].set('5')
                settings_button('应用').invoke()
                settings_button('取消').invoke()
                app.open_settings()
                assert float(app.settings_vars['survey_observe_seconds'].get()) == 5
                assert float(app.settings_vars['manual_observe_seconds'].get()) == 60
                app.settings_vars['survey_observe_seconds'].set('8')
                settings_button('应用').invoke()
                settings_button('取消').invoke()
                checks.append('主动评测观察时间可独立应用并重读，后台观察时间不变')
                before=(app.base/'config.json').read_bytes()
                prefs_before=(app.base/'runtime'/'preferences.json').read_bytes()
                app.open_settings()
                assert app.settings_vars['protected_hotspot_ssids'].get() == 'Demo-Phone'
                app.settings_vars['protected_hotspot_ssids'].set('尚未应用的热点')
                app.startup_vars['silent'].set(False)
                app.startup_vars['monitor'].set(True)
                assert '未应用' in app.settings_status.get()
                settings_button('取消').invoke()
                assert (app.base/'config.json').read_bytes() == before
                assert (app.base/'runtime'/'preferences.json').read_bytes() == prefs_before
                app.open_settings()
                app.settings_vars['protected_hotspot_ssids'].set('Demo-Phone, 备用手机')
                settings_button('应用').invoke()
                assert app.cfg['protected_hotspot_ssids'] == ['Demo-Phone', '备用手机']
                assert app.settings_status.get().startswith('已应用 ')
                app.settings_vars['protected_hotspot_ssids'].set('再次修改但不应用')
                settings_button('取消').invoke()
                app.open_settings()
                assert app.settings_vars['protected_hotspot_ssids'].get() == 'Demo-Phone, 备用手机'
                app.settings_vars['protected_hotspot_ssids'].set('Demo-Phone')
                settings_button('应用').invoke()
                committed=(app.base/'config.json').read_bytes()
                app.settings_vars['healthy_interval_seconds'].set('不是数字')
                settings_button('应用').invoke()
                assert app.settings_status.get().startswith('应用失败')
                assert app.settings_window.winfo_exists()
                assert (app.base/'config.json').read_bytes() == committed
                assert not (app.base/'runtime'/'config-edit.json').exists()
                app.back_button.invoke()
                assert not app.settings_window.winfo_exists()
                checks.append('热点名称支持多个，应用后保留设置页，取消和返回放弃未应用修改')
                checks.append('应用后的设置再次修改再取消仍保留已应用值；非法参数不写入设置')
            checks.append('内置参数表可保存并验证配置，主窗口内提供退出与托盘选项')
            checks.append('两个启动开关默认关闭，自动监控开关可独立保存、重读、关闭，不立即开始监控')
            rows = [dict(ssid="Lab-422-AP", signal=60, open=True, connectable=True, security="开放", adapter_name="WLAN 2", adapter_guid="a"),
                    dict(ssid="Lab-422-AP", signal=40, open=True, connectable=True, security="开放", adapter_name="WLAN", adapter_guid="b"),
                    dict(ssid="Private", signal=99, open=False, connectable=True, security="需密码", adapter_name="WLAN", adapter_guid="b")]
            app.network_rows = rows
            app.render_networks()
            with patch.object(app, '_direct_connect') as connect:
                app.connect_dialog(rows[2])
                panel = app.connection_panel
                assert panel.winfo_toplevel() is app.root
                assert any(w.winfo_class() == 'TEntry' and w.cget('show') for w in descendants(panel))
                app.escape()
                assert app.connection_panel is None
                connect.assert_not_called()
                app.connect_dialog(rows[0])
                next(w for w in descendants(app.connection_panel)
                     if isinstance(w, ActionButton) and w.text=='连接').invoke()
                connect.assert_called_once_with('a','Lab-422-AP',None)
                assert app.connection_panel is None
                connect.reset_mock()
                app.connect_dialog(dict(rows[0], ssid='Home-5G'))
                next(w for w in descendants(app.connection_panel)
                     if isinstance(w, ActionButton) and w.text=='连接').invoke()
                connect.assert_called_once_with('a','Home-5G',None)
            checks.append('不符合 Lab-* 的网络仍可通过单独连接操作指定')
            checks.append('单独连接在列表上方展开，密码遮蔽，Esc 取消，确认后才连接')
            assert len(app.network_tree.get_children()) == 3
            tree = app.network_tree
            tree.toggle_sort('signal')
            assert tree.get_children() == ('network-2', 'network-0', 'network-1')
            tree.toggle_sort('signal')
            assert tree.get_children() == ('network-1', 'network-0', 'network-2')
            tree.toggle_sort('ssid')
            assert tree.get_children()[-1] == 'network-2'
            tree.toggle_sort('ssid')
            assert tree.get_children()[0] == 'network-2'
            tree.toggle_sort('security')
            assert tree.get_children()[-1] == 'network-2'
            tree.toggle_sort('security')
            app.render_networks()
            app.root.update_idletasks()
            assert tree.get_children()[0] == 'network-2'
            assert '▼' in tree.heading('security','text')
            assert app.nav_buttons['stable'].selected and len(app.nav_buttons) == 3
            tree.sort_state = None
            app.render_networks()
            checks.append('名称、信号、安全类型双向排序，刷新保留排序；模式选项背景一致')
            app.toggle_row("network-0")
            assert app.selected == {"Lab-422-AP"}
            assert all(app.network_tree.item(key, "values")[0] == "☑" for key in ("network-0", "network-1"))
            app.toggle_row("network-2")
            assert app.selected == {"Lab-422-AP", "Private"}
            app.toggle_row("network-2")
            assert app.selected == {"Lab-422-AP"}
            app.search_var.set("private")
            assert len(app.network_tree.get_children()) == 1
            original_selection = set(app.selected)
            for query in ('Lab-***-AP', 'Lab-*-ap', '*AP', 'Lab-4'):
                app.search_var.set(query)
                assert len(app.network_tree.get_children()) == 2, query
                assert app.selected == original_selection
            app.search_var.set('Lab-*-EXT')
            assert not app.network_tree.get_children()
            app.search_var.set('*')
            assert len(app.network_tree.get_children()) == 3
            app.search_var.set('[8]*')
            assert not app.network_tree.get_children(), '星号以外的字符按字面匹配'
            app.search_var.set('private')
            checks.append('星号通配搜索支持连续星号及忽略大小写，普通文字包含匹配，不改变勾选')
            assert len(app.network_tree.get_children()) == 1
            app.search_var.set("")
            assert len(app.network_tree.get_children()) == 3
            assert "network-2" in app.network_tree.action_rows
            assert app.network_tree.item("network-2", "values")[-1] == ""
            checks.append("全部网络可勾选、同名同步、即时搜索与逐行连接入口")
            app.network_tree.selection_set("network-0")
            app.network_tree.focus("network-0")
            assert app.network_space(None) == "break"
            assert app.selected == set()
            assert app.network_tree.selection() == ("network-0",)
            assert app.network_tree.focus() == "network-0"
            assert app.network_space(None) == "break"
            assert app.selected == {"Lab-422-AP"}
            assert app.network_tree.selection() == ("network-0",)
            assert app.network_tree.focus() == "network-0"
            checks.append("连续按空格可取消和勾选网络，刷新后保留行选择与焦点")
            app.mode_var.set("fast")
            assert app.nav_buttons["fast"].selected
            assert not app.nav_buttons["stable"].selected
            app.change_mode()
            metric = QualityResult("Lab-422-AP", "WLAN", "b", 50, True, latency_ms=25, score=70, measured_at=time.time(), note="丢包未知").row()
            app.events.put(("quality", metric))
            app.drain()
            values = app.result_tree.item(app.result_tree.get_children()[0], "values")
            assert values[3] == "未知"
            checks.append("丢包未知明确展示，不伪装成零丢包")
            rich_metric = dict(metric, download_mbps=5.6, observation_seconds=62, observations=4, stable=True)
            app.events.put(('quality', rich_metric))
            app.drain()
            values = app.result_tree.item(app.result_tree.get_children()[0], 'values')
            assert values[8] == '5.6' and values[9] == '62 秒 / 4 次'
            assert app.result_tree.cget('columns')[-1] == 'connect'
            checks.append('结果表显示下载参考值、观察时长与次数，单独连接入口仍在最后一列')
            proposal = app.control.propose("Lab-422-AP", "Lab-401-AP", app.control.snapshot().generation, metric)
            from dataclasses import asdict
            app.show_proposal(asdict(proposal))
            assert app.control.take_approved() is None
            assert app.proposal_window.winfo_toplevel() is app.root
            next(w for w in descendants(app.proposal_window)
                 if isinstance(w, ActionButton) and w.text=='暂不更换').invoke()
            assert app.proposal_window is None
            assert app.control.take_approved() is None
            proposal = app.control.propose("Lab-422-AP", "Lab-401-AP", app.control.snapshot().generation, metric)
            app.show_proposal(asdict(proposal))
            next(w for w in descendants(app.proposal_window)
                 if isinstance(w, ActionButton) and w.text=='立即更换').invoke()
            assert app.control.take_approved().ssid == "Lab-422-AP"
            checks.append("必须明确点立即更换才生成批准；拒绝不切换")
            generation = app.control.snapshot().generation
            waiting = dict(generation=generation, seconds=118, awaiting=False, selected=True)
            app.events.put(('scoutstatus', '当前主用网络已是本轮最佳结果，无需更换'))
            app.events.put(('comparison_wait', waiting))
            app.drain()
            assert '无需更换' in app.compare_text.get() and '118 秒' in app.compare_text.get()
            app.events.put(('comparison_wait', dict(waiting, awaiting=True)))
            app.drain()
            assert '等待本次推荐确认或执行' in app.compare_text.get()
            app.events.put(('scoutstatus', '其他网卡/VPN 正在上网，暂缓 Wi-Fi 比较并自动重试'))
            app.events.put(('comparison_wait', dict(waiting, seconds=116)))
            app.drain()
            assert '暂缓' in app.compare_text.get() and '116 秒' in app.compare_text.get()
            checks.append('比较页显示当前最佳、下一轮倒计时、等待确认和暂停原因')
            app.mode_var.set("stable")
            assert app.nav_buttons["stable"].selected
            assert not app.nav_buttons["fast"].selected
            app.change_mode()
            assert app.control.pending is None
            previous_text = app.compare_text.get()
            app.events.put(('comparison_wait', waiting))
            app.drain()
            assert app.compare_text.get() == previous_text
            checks.append("切换模式撤销过期切换建议")
            app.selected.clear()
            app.mode_var.set('quick')
            app.change_mode()
            assert app.control.snapshot().mode == 'quick'
            assert app.buttons['compare'].enabled
            assert app.buttons['compare'].text == '立即比较并自动切换'
            assert '自动切换' in app.mode_caption.get()
            with patch.object(app, 'begin') as begin:
                app.start_compare()
                begin.assert_called_once_with('monitor')
            assert app.mode_var.get() == 'quick'
            assert app.proposal is None
            app.mode_var.set('stable')
            app.change_mode()
            checks.append('快速模式无需勾选，入口保持快速模式；保存设置保留名称筛选')
            checks.append("模式变量改变后，侧栏选中状态立即同步")
            app.root.update_idletasks()
            assert len(app.notebook.tabs()) == 4
            for tree in (app.network_tree, app.result_tree, app.adapter_tree):
                assert tree.cget("xscrollcommand") and tree.cget("yscrollcommand")
                assert all(int(tree.column(column, "minwidth")) > 0 for column in tree.cget("columns"))
            app.pages[2].invoke()
            app.root.update()
            assert app.notebook.index('current') == 2 and app.pages[2].selected
            app.pages[0].invoke()
            app.root.update()
            assert app.pages[0].selected and not app.pages[2].selected
            assert app.main_panel.level is None
            assert app.network_tree.bind("<space>")
            checks.append("顶部导航切换、当前页面高亮、未连接信号占位与滚动表格有效")

            chart = app.traffic_chart
            chart.reset()
            assert len(chart.samples) == 0
            assert not chart.find_withtag("trace")
            chart.push(0, 0)
            assert chart.samples[-1] == (0, 0)
            assert chart.find_withtag("trace")
            chart.push(None, None)
            assert chart.samples[-1] is None
            chart.reset()
            chart.push(1024, 512)
            chart.push(None, None)
            chart.push(2048, 256)
            assert not any(chart.type(item) == "line" for item in chart.find_withtag("trace")), "缺测间隙不应连线"
            for index in range(70):
                chart.push(index, index*2)
            assert len(chart.samples) == 60
            assert chart.samples[0] == (10, 20)
            assert chart.samples[-1] == (69, 138)
            chart.reset()
            chart.push(None, None)
            assert not chart.find_withtag("trace")
            checks.append("实时曲线区分零流量和缺测、缺测留空、只保留最近 60 个样本")

            invoked = []
            button = ActionButton(app.root, "组件检查", lambda: invoked.append(True))
            try:
                button.configure(state="disabled")
                assert not button.enabled
                assert not app.root.tk.getboolean(button.cget("takefocus"))
                button.invoke()
                assert not invoked
                button.configure(state="normal")
                assert button.enabled
                assert app.root.tk.getboolean(button.cget("takefocus"))
                assert button.bind("<Return>") and button.bind("<space>")
                button.invoke()
                assert invoked == [True]
            finally:
                button.destroy()
            checks.append("圆角按钮禁用后不可执行，启用后支持键盘焦点与确认")
            assert app.root.state() == "withdrawn"
            # Simulated adapter rows only: no hotspot connection or metric writes.
            normal = dict(guid='normal-a', name='WLAN 2', description='fake', index=7,
                          state=1, ssid='Lab-426-AP', ipv4='192.168.1.2', dns=(), signal=70)
            hotspot = dict(guid='hotspot-b', name='WLAN', description='fake', index=13,
                           state=1, ssid='Demo-Phone', ipv4='192.168.43.10', dns=(), signal=90)
            app.events.put(('inventory', dict(rows=[], adapters=[hotspot], errors={})))
            app.drain()
            assert tuple(app.adapter_filter['values']) == ('全部网卡', 'WLAN')
            old_revision = app.inventory_revision
            app.events.put(('adapters', [hotspot, normal]))
            app.events.put(('inventory', dict(rows=[], adapters=[hotspot], errors={},
                                              revision=old_revision, quiet=True)))
            app.drain()
            assert app.primary_ssid == normal['ssid']
            assert tuple(app.adapter_filter['values']) == ('全部网卡', 'WLAN', 'WLAN 2')
            checks.append('启动后补识别 WLAN 2，迟到的单网卡缓存不能覆盖双网卡列表')
            row = dict(adapter_name='WLAN 2', adapter_guid=normal['guid'], ssid=normal['ssid'],
                       open=True, signal=70, connectable=True, security='开放', connected=True)
            app.filter_var.set('WLAN 2')
            app.search_var.set('Lab-*-AP')
            app.status_text.set('监控中')
            app.events.put(('inventory', dict(rows=[row], adapters=[normal, hotspot], errors={}, quiet=True)))
            app.events.put(('scout_inventory', (hotspot['guid'], [])))
            app.drain()
            assert list(app.network_items.values()) == [row]
            assert app.filter_var.get() == 'WLAN 2' and app.status_text.get() == '监控中'
            app.events.put(('adapters', [dict(normal, guid='replacement'), hotspot]))
            app.drain()
            assert not app.network_rows and app.filter_var.get() == 'WLAN 2'
            app.events.put(('adapters', [hotspot]))
            app.drain()
            assert app.filter_var.get() == '全部网卡' and app.search_var.get() == 'Lab-*-AP'
            assert tuple(app.adapter_filter['values']) == ('全部网卡', 'WLAN')
            app.search_var.set('')
            checks.append('检测网卡局部刷新保留主网卡记录，同名更换清旧记录，移除回退全部并保留搜索')
            assert app.primary_index is None and app.primary_text.get() == '未检测到网卡'
            app.worker, app.task_kind = object(), 'monitor'
            app.stop.clear()
            reason = '等待 WLAN 2 重新接入'
            app.events.put(('device_wait', reason))
            app.events.put(('device_warning', reason))
            app.drain()
            assert app.device_banner.winfo_manager() == 'grid'
            assert '等待网卡' in app.monitor_flag.cget('text')
            assert app.buttons['stop'].enabled and not app.buttons['survey'].enabled
            assert not app.buttons['review'].enabled
            app.events.put(('device_wait', ''))
            app.drain()
            assert app.device_banner is None and app.buttons['review'].enabled
            app.events.put(('usb_pause','手机 USB 共享已连接 · 以太网 3'))
            app.drain()
            assert '暂停' in app.monitor_flag.cget('text') and '以太网 3' in app.status_text.get()
            assert app.buttons['stop'].enabled and not app.buttons['review'].enabled
            assert not app.buttons['survey'].enabled
            app.events.put(('usb_pause',''))
            app.drain()
            assert app.buttons['review'].enabled and app.buttons['survey'].enabled
            checks.append('USB 共享时暂停监控与评测，保留停止操作，拔出后恢复')
            from dataclasses import replace
            from priority import Choice
            other = dict(hotspot, ssid='Lab-415-AP')
            choice = Choice(('hotspot-b',13,1,other['ssid'],other['ipv4']),
                            ('normal-a',7),'WLAN',other['ssid'],other['ipv4'],True,False,'')
            admin, app.admin = app.admin, True
            panel = app.connection_panel = app.tk.Frame(app.dashboard)
            first = Choice(('normal-a',7,1,normal['ssid'],normal['ipv4']),('hotspot-b',13),
                           'WLAN 2',normal['ssid'],normal['ipv4'],False,True,'')
            app.show_priority(panel, ('WLAN 2', (first,choice), ''))
            assert app.switch_button.enabled and app.switch_scout_button.enabled
            assert len(app.priority_buttons) == 2 and all(b.enabled for b in app.priority_buttons)
            assert not app.control.priority_request
            app.priority_buttons[1].invoke()
            assert app.control.priority_request == choice and not app.stop.is_set()
            assert app.preference_pending and not app.switch_button.enabled
            app.control.priority_request = None
            checks.append('主用和检测卡均可打开切换面板，点击对应网卡直接选择，监控不中止')
            app.events.put(('preferred',choice))
            app.events.put(('roles',dict(primary=other,scout=normal)))
            app.events.put(('adapters',[normal,other]))
            app.drain()
            assert app.cfg['primary_interface'] == 'WLAN' and app.primary_index == 13
            assert app.role_scout_text.get() == '检测  WLAN 2' and app.switch_button.enabled
            app.events.put(('done',(True,True)))
            app.drain()
            assert app.cfg['primary_interface'] == 'WLAN 2' and app.primary_index == 7
            assert app.preferred is None and '还原' in app.status_text.get()
            checks.append('临时交换主用与检测角色，停止后恢复原配置和流量接口')
            app.worker, app.task_kind = object(), 'priority'
            app.priority_monitor.clear()
            app.stop.clear()
            app.apply_preference(choice)
            app.update_buttons()
            assert app.buttons['monitor'].enabled and not app.buttons['stop'].winfo_manager()
            assert app.switch_button.enabled and app.switch_scout_button.enabled
            app.choose_priority(replace(choice,current=True))
            assert not app.control.priority_request and '已是主用' in app.status_text.get()
            app.begin('monitor')
            assert app.task_kind == 'monitor' and app.priority_monitor.is_set()
            assert app.cfg['primary_interface'] == 'WLAN'
            app.events.put(('done',(True,True)))
            app.drain()
            assert app.preferred is None and app.cfg['primary_interface'] == 'WLAN 2'
            app.admin = admin
            checks.append('未监控时可单独指定上网卡，再启动监控保持临时选择')
            app.worker, app.task_kind = None, ''
            app.events.put(('inventory', dict(adapters=[dict(normal,state=4,ssid='',ipv4='')],
                                              rows=[], errors={}, radio_off=[normal['guid']])))
            app.drain()
            assert app.primary_text.get() == 'Wi-Fi 已关闭'
            checks.append('掉卡清理主网显示，等待时可停止，恢复后收起提醒，Wi-Fi 关闭时单独提示')
            app.mode_var.set('quick'); app.change_mode()
            app.control.protect_hotspot(True)
            app.events.put(('hotspot', True))
            app.events.put(('roles', dict(primary=hotspot, scout=normal)))
            app.events.put(('inventory', dict(rows=[], adapters=[normal, hotspot], errors={})))
            app.drain()
            assert app.primary_index == 13 and app.primary_ssid == 'Demo-Phone'
            assert app.role_primary_text.get() == '主用  WLAN'
            assert app.role_scout_text.get() == '待命  WLAN 2'
            assert not app.buttons['compare'].enabled
            app.start_compare()
            assert '热点保护中' in app.compare_text.get()
            assert app.control.take_compare() is None
            app.control.protect_hotspot(False)
            app.events.put(('hotspot', False))
            app.events.put(('roles', dict(primary=normal, scout=hotspot)))
            app.drain()
            assert app.primary_index == 7 and app.role_primary_text.get() == '主用  WLAN 2'
            assert app.buttons['compare'].enabled
            assert 'Demo-Phone' in app.cfg['protected_hotspot_ssids']
            checks.append('热点保护同步主用网卡、侧栏角色和流量接口；禁止比较，离开热点后恢复')
            app.mode_var.set('stable')
            app.change_mode()
            assert app.buttons['review'].enabled
            from types import SimpleNamespace
            app.buttons['radio'].invoke()
            panel = app.radio_panel
            sample = [dict(ssid='Lab-415-AP',adapter_guid='hotspot-b',adapter_name='WLAN',signal=71,
                           connected=False,connectable=True,open=True,dbm=-57,spread=3,observations=4,
                           band='5 GHz',channel=36,peers=2,frequency=5180)]
            panel.update(([SimpleNamespace(**a) for a in (normal,hotspot)],sample,[]))
            assert panel.picks == ['Lab-415-AP']
            assert panel.table.item(panel.table.get_children()[0],'values')[4:6] == ('-57','3')
            panel.query.set('none')
            assert not panel.table.get_children()
            panel.query.set('')
            panel.pause.invoke()
            assert not panel.test.enabled
            panel.pause.invoke()
            assert panel.test.enabled
            with patch.object(app,'begin') as begin:
                panel.test.invoke()
                begin.assert_called_once_with('monitor')
            request=app.control.take_compare()
            assert request.preselect and request.review_all and app.radio_panel is None
            checks.append('无线监听页展示信号和波动，搜索及暂停可用，实测前五名需主动点击')
            app.buttons['radio'].invoke()
            app.escape()
            assert app.radio_panel is None and app.dashboard.winfo_manager() == 'grid'
            checks.append('退出监听恢复控制台，完整评测仍保留')
            with patch.object(app, 'begin') as begin:
                app.buttons['review'].invoke()
                begin.assert_called_once_with('monitor')
            request = app.control.take_compare()
            assert request.review_all and not request.preselect and request.mode == 'stable'
            review_proposal = app.control.propose_review('Lab-415-AP', app.primary_ssid, request.generation, rich_metric)
            assert review_proposal is not None
            app.show_proposal(asdict(review_proposal))
            assert app.proposal is not None and app.control.take_approved() is None
            app.answer_proposal(False)
            assert app.control.take_approved() is None
            checks.append('自动模式一键评测入口保持模式；全网评测建议展示并可拒绝，不默认授权切换')
            app.selected.clear()
            app.mode_var.set('stable')
            app.change_mode()
            for mode in ('stable', 'quick', 'fast', 'stable'):
                app._switch_mode(mode)
                visible = [key for key in ('review','compare') if app.buttons[key].winfo_manager()]
                assert visible == (['review'] if mode == 'stable' else ['compare'])
                label = {'stable':'一键评测并推荐','quick':'立即比较并自动切换','fast':'比较勾选网络'}
                assert app.buttons[visible[0]].text == label[mode]
            assert not app.buttons['compare'].enabled
            checks.append('自动模式仅显示一键评测并推荐，切换模式后保留快速和手动比较入口')
            with patch.object(app, 'begin') as begin:
                app.buttons['monitor'].invoke()
                begin.assert_called_once_with('monitor')
            assert app.mode_var.get() == 'stable'
            app.control.request_compare()
            assert app.control.take_compare().mode == 'stable'
            app.events.put(('comparison_begin', ['Lab-415-AP']))
            app.drain()
            assert '正常保持连接' in app.compare_text.get()
            assert '等待确认' not in app.compare_text.get()
            app.events.put(('comparison_wait', dict(generation=app.control.snapshot().generation,
                                                   seconds=5, awaiting=False, selected=True)))
            app.drain()
            assert '5 秒' in app.compare_text.get()
            checks.append('自动模式无需勾选可启动附近网络评估，保留模式并显示循环倒计时，无手动确认提示')
            app.mode_var.set('fast')
            app.search_var.set('')
            app.filter_var.set('全部网卡')
            app.selected = {'Lab-422-AP', 'Lab-401-AP', 'Lab-402-AP', 'Lab-403-AP'}
            app.network_rows = [
                dict(ssid='Lab-422-AP', signal=60, open=True, connectable=True, security='开放', adapter_name='WLAN', adapter_guid='b'),
                dict(ssid='Lab-401-AP', signal=6, open=True, connectable=True, security='开放', adapter_name='WLAN', adapter_guid='b'),
                dict(ssid='Lab-402-AP', signal=80, open=True, connectable=True, security='开放', adapter_name='WLAN 2', adapter_guid='a')]
            app.render_networks()
            shown = {r['ssid']: r for r in app.network_items.values()}
            assert set(shown) == app.selected
            assert shown['Lab-403-AP']['missing']
            for text in ('已勾选 4', '可检测 1', '信号偏弱 1', '仅其他网卡可见 1', '暂未发现 1'):
                assert text in app.selection_text.get(), app.selection_text.get()
            app.search_var.set('Lab-403*')
            assert len(app.network_items) == 1
            app.toggle_row(next(iter(app.network_items)))
            assert 'Lab-403-AP' not in app.selected
            app.selected.add('Lab-403-AP')
            app.search_var.set('')
            app.render_networks()
            checks.append('勾选网络按检测网卡统计可用、弱信号、仅其他网卡可见和缺失；缺失行可搜索及取消勾选')
            app.quality_rows = {'Lab-422-AP': rich_metric}
            app.events.put(('comparison_begin', ['Lab-422-AP']))
            app.drain()
            results = {app.result_tree.item(i, 'values')[1]: app.result_tree.item(i, 'values') for i in app.result_tree.get_children()}
            assert set(results) == app.selected
            assert '历史记录（不用于本轮推荐）' in results['Lab-422-AP'][11]
            assert results['Lab-403-AP'][3] == '—' and results['Lab-403-AP'][11] == '暂未发现'
            app.events.put(('comparison_progress', dict(current=1, total=1, ssid='Lab-422-AP')))
            app.drain()
            assert app.round_states['Lab-422-AP'] == '正在检测'
            app.events.put(('comparison_deferred', dict(ssid='Lab-422-AP', reason='等待后续轮次 · 本轮比较时限已到')))
            app.drain()
            assert '本轮比较时限已到' in app.round_states['Lab-422-AP']
            app.events.put(('quality', rich_metric))
            app.drain()
            results = {app.result_tree.item(i, 'values')[1]: app.result_tree.item(i, 'values') for i in app.result_tree.get_children()}
            assert '本轮结果' in results['Lab-422-AP'][11]
            assert '历史记录' not in results['Lab-422-AP'][11]
            app.events.put(('comparison_begin', []))
            app.drain()
            assert app.quality_rows['Lab-422-AP'] == rich_metric and not app.round_completed
            checks.append('比较开始保留历史数据并明确标记；未测不伪造指标，排队、检测与延期状态随事件更新')
            from survey_dialog import SurveyPage
            app.update_buttons()
            with patch.object(SurveyPage, 'launch') as launch:
                app.buttons['survey'].invoke()
                launch.assert_called_once()
            dialog = app.survey
            assert dialog.window.winfo_toplevel() is app.root and app.root.grab_current() is None
            assert not app.dashboard.winfo_manager()
            app.ask_close()
            app.escape()
            assert not dialog.cancel.is_set()
            dialog.handle('progress', (2, 4, '正在评测 Lab-415-AP'))
            dialog.handle('log', '正在测试主网卡')
            assert float(dialog.progress['value']) == 2 and float(dialog.progress['maximum']) == 4
            assert dialog.percent.get() == '50%'
            assert '正在测试主网卡' in dialog.output.get('1.0','end')
            def card_text(page):
                assert page.cover.winfo_toplevel() is app.root
                return ' '.join(w.cget('text') for w in descendants(page.cover) if isinstance(w, tk.Label))
            winner = QualityResult('Lab-415-AP','WLAN 2','a',75,True)
            dialog.handle('ranking', (winner, 2, 4))
            dialog.handle('ask', (winner, 'Lab-422-AP'))
            assert '本轮排名第一' in dialog.title.get() and 'Lab-415-AP' in dialog.title.get()
            assert '下载速度未知' in card_text(dialog) and '是否切换到 Lab-415-AP' in card_text(dialog)
            checks.append('逐网评测展示本轮第一名，提示质量或测速数据不足，等待明确确认')
            assert not dialog.decision.is_set()
            next(w for w in dialog.result_buttons.winfo_children() if w.text.startswith('否')).invoke()
            assert dialog.decision.is_set() and not dialog.yes
            dialog.handle('finish', '未切换，评测结束时连接的是 Lab-422-AP')
            assert '未切换' in card_text(dialog) and 'Lab-422-AP' in card_text(dialog)
            next(w for w in dialog.result_buttons.winfo_children() if w.text=='查看日志').invoke()
            assert dialog.cover is None and '正在测试主网卡' in dialog.output.get('1.0','end')
            next(w for w in dialog.footer.winfo_children() if w.text=='返回控制台').invoke()
            assert app.survey is None and app.dashboard.winfo_manager() == 'grid'
            assert app.navbar.winfo_manager() == 'pack'
            checks.append('主网卡评测在主窗口显示进度、日志和确认，拒绝后返回控制台')
            with patch.object(SurveyPage, 'launch'):
                app.buttons['survey'].invoke()
            dialog = app.survey
            winner = QualityResult('Lab-329-AP','WLAN 2','a',69,True,0,24.2,1.2,
                                   score=93.9,stable=True,download_mbps=1.2)
            dialog.handle('ranking', (winner,5,10))
            dialog.handle('finish', '当前网络 Lab-329-AP 本轮综合分最高，继续使用')
            text = card_text(dialog)
            assert all(s in text for s in ('评测完成','Lab-329-AP','95.1 分','继续使用','5 个通过','下载速度偏低'))
            assert not dialog.decision.is_set()
            next(w for w in dialog.result_buttons.winfo_children() if w.text=='返回控制台').invoke()
            checks.append('原网络排第一时显示完成卡，汇总第一名、得分、联网数量和继续使用状态')
            with patch.object(SurveyPage, 'launch'):
                app.buttons['survey'].invoke()
            dialog = app.survey
            dialog.handle('ranking', (None,0,10))
            dialog.handle('finish', '未通过验证，无法排名')
            assert '无法排名' in card_text(dialog) and '综合分最高' not in card_text(dialog)
            assert all('切换' not in w.text for w in dialog.result_buttons.winfo_children())
            dialog.close()
            checks.append('没有可用网络时展示失败原因，不显示虚假第一名或切换按钮')
            app.worker, app.task_kind = object(), 'monitor'
            app.stop.clear()
            app.update_buttons()
            with patch.object(SurveyPage, 'launch') as launch:
                app.buttons['survey'].invoke()
                assert app.stop.is_set() and not launch.called
                app.events.put(('done', (True, True)))
                app.drain()
                launch.assert_called_once()
            with patch.object(app, 'begin') as resume:
                app.escape()
                assert app.survey.cancel.is_set()
                app.survey.handle('finish', '已取消')
                resume.assert_called_once_with('monitor')
                app.survey.close()
            checks.append('先等旧监控退出再评测，取消后恢复原监控')
            before = (app.notebook.select(), app.search_var.get(), set(app.selected))
            app.open_settings()
            app.escape()
            assert before == (app.notebook.select(), app.search_var.get(), app.selected)
            assert not any(isinstance(w, tk.Toplevel) for w in descendants(app.root))
            checks.append('返回后保留当前标签、搜索和勾选，主窗口没有额外子窗口')
        finally:
            app.destroy()
    text = "\n".join("PASS "+line for line in checks)
    if report:
        Path(report).write_text(text, encoding="utf-8")
    return text
