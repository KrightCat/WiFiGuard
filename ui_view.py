"""WiFiGuard's visual layer; connection policies stay in the engine."""
import tkinter as tk
from tkinter import ttk
from network_table import NetworkTable
from dashboard import Selector, Telemetry, LiveHeader, brand, dark_title, BORDER, GREEN

from ui_widgets import (BG, PANEL, NAVY, INK, MUTED, CYAN, FONT, Surface,
                        ActionButton, TrafficChart, icon, signal_image)


class ModernView:
    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure('.', background=PANEL, foreground=INK, font=(FONT,-13),
                        bordercolor=BORDER, lightcolor=PANEL, darkcolor=PANEL, focuscolor=CYAN,
                        troughcolor=BG, arrowcolor=MUTED, selectbackground='#204765',
                        selectforeground=INK, insertcolor=INK)
        style.configure('TLabel', background=PANEL, foreground=INK)
        style.configure('Small.TLabel', foreground=MUTED, font=(FONT,-12))
        style.configure('Title.TLabel', foreground=INK,font=(FONT,-21,'bold'))
        style.configure('TLabelframe', bordercolor=BORDER, relief='solid')
        style.configure('TLabelframe.Label',foreground=CYAN,font=(FONT,-13,'bold'))
        for key in ('TCheckbutton','TRadiobutton'):
            style.configure(key, background=PANEL, foreground=INK, indicatorbackground=BG,
                            indicatorforeground=CYAN, padding=(1,3))
            style.map(key,background=[('active',PANEL)],foreground=[('disabled',MUTED)],
                      indicatorbackground=[('selected',CYAN),('!selected','#213246')])
        for key in ('TEntry','TCombobox'):
            style.configure(key,fieldbackground='#0c1523',foreground=INK,background='#1d2b40',
                            padding=(9,7),bordercolor='#30425b',lightcolor='#0c1523',darkcolor='#0c1523',
                            insertcolor=INK,arrowsize=13)
            style.map(key,fieldbackground=[('readonly','#0c1523')],foreground=[('readonly',INK)],
                      selectbackground=[('readonly','#0c1523')], selectforeground=[('readonly',INK)],
                      bordercolor=[('focus',CYAN)],background=[('active','#254058')])
        for key in ('TButton','Row.TButton'):
            style.configure(key,background='#19364b',foreground='#6cdef0',borderwidth=0,
                            relief='flat',padding=(10,5),font=(FONT,-12))
            style.map(key,background=[('pressed','#225972'),('active','#214c65')],
                      foreground=[('active','#b5f5ff')])
        style.configure('Treeview',rowheight=41,background=PANEL,fieldbackground=PANEL,
                        foreground='#d5e0ee',font=(FONT,-13),relief='flat',borderwidth=0)
        style.configure('Treeview.Heading',background='#1b293c',foreground='#a8bbd3',
                        padding=(3,10),font=(FONT,-12,'bold'),relief='flat',borderwidth=0)
        style.map('Treeview.Heading',background=[('active','#243b53')],foreground=[('active',CYAN)])
        style.map('Treeview',background=[('selected','#234361')],foreground=[('selected','#ffffff')])
        style.layout('Treeview',[('Treeview.treearea',{'sticky':'nswe'})])
        style.layout('Treeview.Item',[('Treeitem.padding',{'sticky':'nswe','children':[
            ('Treeitem.image',{'side':'left','sticky':''}),('Treeitem.text',{'side':'left','sticky':''})]})])
        style.configure('TNotebook',background=PANEL,borderwidth=0,tabmargins=0)
        style.layout('TNotebook',[('Notebook.client',{'sticky':'nswe','border':0})])
        style.configure('TNotebook',bordercolor=PANEL,lightcolor=PANEL,darkcolor=PANEL)
        style.layout('TNotebook.Tab', [])
        for key in ('Vertical.TScrollbar','Horizontal.TScrollbar'):
            style.configure(key,background='#354961',troughcolor=PANEL,borderwidth=0,
                            lightcolor='#354961',darkcolor='#354961',arrowsize=10,relief='flat')
            style.map(key,background=[('active','#496985')])
        style.configure('Horizontal.TProgressbar',background=CYAN,lightcolor=CYAN,darkcolor=CYAN,
                        troughcolor='#25354b',bordercolor=PANEL,thickness=8)
        for key,value in {'background':'#101c2d','foreground':INK,'selectBackground':'#214964',
                          'selectForeground':CYAN,'font':(FONT,-13)}.items():
            self.root.option_add('*TCombobox*Listbox.'+key,value)
        self.root.option_add('*TEntry.font',(FONT,-13))
        self.root.option_add('*TCombobox.font',(FONT,-13))
        self.root.option_add('*Scrollbar.background','#28394e')
        self.root.option_add('*Scrollbar.troughColor',PANEL)
        self.root.option_add('*Scrollbar.width',11)

    def _label(self, parent, *, text=None, var=None, size=13, color=INK, bold=False, **kw):
        options = dict(bg=parent.cget("bg"), fg=color, font=(FONT, -size, "bold" if bold else "normal"),
                       anchor="w", justify="left", bd=0, **kw)
        if var is not None:
            options["textvariable"] = var
        else:
            options["text"] = text
        return tk.Label(parent, **options)

    def _switch_mode(self, mode):
        self.mode_var.set(mode)
        self.change_mode()

    def _sync_nav(self, *_):
        for mode, button in self.nav_buttons.items():
            button.selected = self.mode_var.get() == mode
            button.draw()
        self.mode_caption.set({"stable": "自动模式 · 循环评估，断网恢复", "fast": "手动模式 · 优选先确认，断网自动恢复", "quick": "快速模式 · 比较后自动切换"}[self.mode_var.get()])
        if hasattr(self, 'buttons') and 'compare' in self.buttons:
            self.buttons['compare'].configure(text='立即比较并自动切换' if self.mode_var.get() == 'quick' else '比较勾选网络')

    def open_page(self, title, back=None):
        """Keep the same Tk root, notebook, filters and scroll position."""
        self.dismiss_connection()
        self.dashboard.grid_remove()
        self.navbar.pack_forget()
        self.section_title.configure(text=title)
        self.section.pack(side='left', fill='x', expand=True)
        if back:
            self.back_button.command = back
            self.back_button.pack(side='right')
        else:
            self.back_button.pack_forget()
        self.root.focus_set()
        page = tk.Frame(self.root, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        page.grid(row=3, column=0, sticky='nsew', padx=22, pady=18)
        return page

    def return_to_dashboard(self, page):
        page.destroy()
        self.section.pack_forget()
        self.back_button.command = None
        self.navbar.pack(side='left', fill='x', expand=True)
        self.dashboard.grid()
        self.root.focus_set()

    def inline_bar(self, row):
        bar = tk.Frame(self.root, bg=PANEL, padx=18, pady=10, highlightthickness=1,
                       highlightbackground=BORDER)
        bar.grid(row=row, column=0, sticky='ew', padx=22, pady=(10,0))
        return bar

    def dismiss_connection(self):
        panel = getattr(self, 'connection_panel', None)
        if panel is not None:
            panel.destroy()
            self.connection_panel = None

    def escape(self, event=None):
        close = getattr(self, 'close_window', None)
        settings = getattr(self, 'settings_window', None)
        if close and close.winfo_exists():
            close.destroy()
        elif getattr(self, 'connection_panel', None):
            self.dismiss_connection()
        elif settings and settings.winfo_exists():
            self.return_to_dashboard(settings)
        elif self.radio_panel:
            self.radio_panel.close()
        elif self.survey:
            self.survey.close()
        elif self.proposal:
            self.answer_proposal(False)
        return 'break'

    def _build(self, scrolled_text):
        self.root.configure(bg=BG)
        self.root.rowconfigure(3,weight=1)
        self.root.columnconfigure(0,weight=1)
        self.root.bind('<Escape>',self.escape)
        top = tk.Frame(self.root,bg=NAVY,padx=24)
        top.grid(row=0,column=0,sticky='ew')
        brand(top).pack(side='left',padx=(0,24))
        self.section = tk.Frame(top,bg=NAVY)
        self.section_title = self._label(self.section, size=16, bold=True, color=CYAN)
        self.section_title.pack(side='left')
        self.back_button = ActionButton(self.section, '返回控制台', None, kind='side')
        top = self.navbar = tk.Frame(top, bg=NAVY)
        top.pack(side='left', fill='x', expand=True)
        self.pages = []
        for i,(label,glyph) in enumerate((('附近网络','wifi'),('比较结果','pulse'),('网卡状态','chip'),('运行日志','log'))):
            item = Selector(top,label,glyph,lambda n=i:self.notebook.select(n),tab=True)
            item.pack(side='left',padx=2)
            self.pages.append(item)
        ActionButton(top,'设置',self.edit_config,kind='side',glyph='settings').pack(side='right')
        if self.admin:
            self._label(top,text='●  管理员',size=12,color=MUTED).pack(side='right',padx=20)
        else:
            ActionButton(top,'以管理员身份重启',self.restart_admin,kind='mint',glyph='shield').pack(side='right',padx=10)
        body = self.dashboard = tk.Frame(self.root,bg=BG)
        body.grid(row=3,column=0,sticky='nsew',padx=22,pady=(18,10))
        body.columnconfigure(0,weight=1)
        body.rowconfigure(4,weight=1)
        hero = tk.Frame(body,bg=BG)
        hero.grid(row=0,column=0,sticky='ew')
        for i,weight in enumerate((31,38,31)):
            hero.columnconfigure(i,weight=weight,uniform='hero')
        self.link_badge = tk.StringVar(value='等待检测')
        self.link_detail = tk.StringVar(value='正在读取网卡状态')
        self.main_panel = Telemetry(hero,self.role_primary_text,self.primary_text,self.link_detail)
        self.main_panel.grid(row=0,column=0,sticky='nsew')
        self.switch_button = ActionButton(self.main_panel, '⇄  切换', self.open_priority, kind='mint', width=80)
        self.switch_button.configure(bg=PANEL)
        self.switch_button.place(relx=1, x=-15, y=145, height=31, anchor='e')
        self.status_surface = Surface(hero,width=10,height=178,padding=16,radius=15)
        self.status_surface.grid(row=0,column=1,sticky='nsew',padx=14)
        center = self.status_surface.inner
        LiveHeader(center,self.traffic_text,self.traffic_sub).pack(fill='x')
        self.traffic_chart = TrafficChart(center)
        self.traffic_chart.pack(fill='both',expand=True)
        self.standby_panel = Telemetry(hero,self.role_scout_text,self.candidate_text,self.candidate_sub,True)
        self.standby_panel.grid(row=0,column=2,sticky='nsew')
        self.switch_scout_button = ActionButton(self.standby_panel, '⇄  切换', self.open_priority, kind='mint', width=80)
        self.switch_scout_button.configure(bg=PANEL)
        self.switch_scout_button.place(relx=1, x=-15, y=145, height=31, anchor='e')
        self.buttons = {}
        self.mode_caption = tk.StringVar()
        actions = tk.Frame(body,bg=BG)
        actions.grid(row=1,column=0,sticky='ew',pady=(14,10))
        modes = tk.Frame(actions,bg='#0b1220',highlightthickness=1,highlightbackground=BORDER,padx=2,pady=2)
        modes.pack(side='left',padx=(0,10))
        self.nav_buttons = {}
        for key,title,glyph in (('stable','自动模式','shield'),('quick','快速模式','rocket'),('fast','手动模式','tune')):
            mode = Selector(modes,title,glyph,lambda k=key:self._switch_mode(k))
            self.nav_buttons[key] = mode
            mode.pack(side='left')
        self.buttons['monitor'] = ActionButton(actions,'开始监控',lambda:self.begin('monitor'),kind='blue',glyph='play')
        self.buttons['stop'] = ActionButton(actions,'停止监控',self.request_stop,kind='red',glyph='stop')
        self.buttons['restore'] = ActionButton(actions,'恢复设置',lambda:self.begin('restore'),glyph='restore')
        self.buttons['check'] = ActionButton(actions,'检测主连接',lambda:self.begin('check'),glyph='pulse')
        self.buttons['review'] = ActionButton(actions,'一键评测并推荐',self.start_full_review,kind='mint',glyph='pulse')
        self.buttons['compare'] = ActionButton(actions,'比较勾选网络',self.start_compare,glyph='rocket')
        self.buttons['check'].pack(side='left',padx=2)
        self.monitor_area = tk.Frame(actions,bg=BG)
        self.monitor_area.pack(side='right')
        self.notice_area = tk.Frame(body,bg=BG)
        self.notice_area.grid(row=2,column=0,sticky='ew',pady=(0,10))
        self.recovery_notice = self._label(self.notice_area,text='上次优先级尚未恢复，请点击“恢复并开始”或“恢复设置”。',size=12,color='#f0b767',wraplength=720)
        self.status_line = self._label(self.notice_area,var=self.status_text,size=12,color='#a3b6cc',wraplength=900)
        self.status_line.pack(side='left',fill='x',expand=True)
        self.monitor_flag = self._label(self.notice_area,text='●  监控未启动',color=MUTED,size=12)
        self.monitor_flag.pack(side='right',padx=(10,1))
        self.notice_area.bind('<Configure>',lambda e:self.status_line.configure(wraplength=max(160,e.width-180)))
        self.table_surface = Surface(body,padding=15,radius=15,width=30,height=40)
        self.table_surface.grid(row=4,column=0,sticky='nsew')
        self.notebook = ttk.Notebook(self.table_surface.inner)
        self.notebook.pack(fill='both',expand=True)
        self.network_tab, self.result_tab, self.adapter_tab, self.log_tab = [ttk.Frame(self.notebook) for _ in range(4)]
        for tab,label in zip((self.network_tab,self.result_tab,self.adapter_tab,self.log_tab),self.pages):
            self.notebook.add(tab,text=label.title)
        self.notebook.bind('<<NotebookTabChanged>>',self._page)
        self._page()
        toolbar = tk.Frame(self.network_tab,bg=PANEL)
        toolbar.pack(fill='x',pady=(0,12))
        self.count_label = self._label(toolbar,text='附近网络',size=17,bold=True)
        self.count_label.pack(side='left',padx=(0,16))
        self.adapter_filter = ttk.Combobox(toolbar,state='readonly',textvariable=self.filter_var,values=('全部网卡',),width=11)
        self.adapter_filter.pack(side='left')
        self.adapter_filter.bind('<<ComboboxSelected>>',lambda e:self.render_networks())
        self.search = ttk.Entry(toolbar,textvariable=self.search_var,width=18)
        self.search.pack(side='left',padx=(9,0))
        self.search_hint = tk.Label(self.search,text='搜索网络  ·  支持 *',bg='#0c1523',fg=MUTED,font=(FONT,-12),cursor='xterm')
        self.search_hint.bind('<Button-1>',lambda _:self.search.focus_set())
        self.search.bind('<FocusIn>',lambda _:self.search_hint.place_forget())
        self.search.bind('<FocusOut>',self._hint)
        self.search_var.trace_add('write',self._hint)
        self._hint()
        self.buttons['survey'] = ActionButton(toolbar,'主网卡逐网评测',self.start_primary_survey,kind='violet',glyph='pulse')
        self.buttons['survey'].pack(side='right')
        self.buttons['scan'] = ActionButton(toolbar,'刷新扫描',lambda:self.refresh_networks(True),glyph='refresh')
        self.buttons['scan'].pack(side='right',padx=(8,10))
        ActionButton(toolbar,'清空勾选',self.clear_selection).pack(side='right')
        footer = tk.Frame(self.network_tab,bg=PANEL)
        footer.pack(fill='x',side='bottom',pady=(8,0))
        self.buttons['radio'] = ActionButton(footer,'无线监听',self.open_radio,kind='mint',glyph='pulse')
        self.buttons['radio'].pack(side='right')
        selection = ttk.Label(footer,textvariable=self.selection_text,style='Small.TLabel',wraplength=700)
        selection.pack(side='left')
        footer.bind('<Configure>',lambda e:selection.configure(wraplength=max(200,e.width-150)))
        self.signal_icons = {level: signal_image(self.root, level) for level in range(0, 101)}
        self.signal_icons["missing"] = signal_image(self.root, 0, missing=True)
        self.network_tree = self._tree(self.network_tab, (("pick", "选择", 62), ("ssid", "Wi-Fi 名称", 145),
                                                         ("adapter", "发现网卡", 95), ("signal", "信号强度", 95),
                                                         ("security", "安全", 115), ("state", "状态 / 未检测原因", 224), ("connect", "操作", 80)), signals=True)
        self.network_tree.bind("<Button-1>", self.network_click)
        self.network_tree.bind("<space>", self.network_space)
        ttk.Label(self.result_tab, textvariable=self.compare_text, wraplength=820).pack(anchor="w", pady=(3, 10))
        ttk.Label(self.result_tab, text="本轮重新评估后才推荐 · 历史结果仅供查看 · 暂未发现的勾选网络会保留并重试", style="Small.TLabel").pack(anchor="w", side="bottom", pady=(10, 0))
        self.result_tree = self._tree(self.result_tab, (("rank", "排序", 45), ("ssid", "网络", 140),
                                                      ("source", "测试网卡", 85), ("loss", "ICMP 丢包", 95),
                                                      ("latency", "延迟 ms", 80), ("jitter", "抖动 ms", 80),
                                                      ("signal", "信号", 65), ("score", "参考分", 65),
                                                      ("download", "下载参考 Mbps", 115), ("observation", "连续观察", 110),
                                                      ("time", "测量时间", 85), ("note", "说明", 270), ("connect", "操作", 80)))
        ttk.Button(self.adapter_tab, text='重启所选网卡', command=self.confirm_classic_restart).pack(anchor='e', pady=(0,6))
        self.adapter_tree = self._tree(self.adapter_tab, (("role", "固定职责", 100), ("name", "网卡", 100),
                                                        ("state", "状态", 90), ("ssid", "网络", 150),
                                                        ("signal", "信号", 75), ("ip", "IPv4", 140), ("connect", "操作", 80)))
        ttk.Button(self.log_tab, text="打开日志文件夹", command=lambda: self.open_logs()).pack(anchor="e", side="bottom", pady=(8, 0))
        self.log_widget = scrolled_text(self.log_tab, wrap="word", font=(FONT, -12), relief="flat",
                                        bg=PANEL, fg="#b6cee6", padx=12, pady=12, state="disabled", insertbackground="#229abf")
        self.log_widget.pack(fill="both", expand=True)
        if not self.headless:
            dark_title(self.root)
        self.mode_var.trace_add("write", self._sync_nav)
        self._sync_nav()

    def _page(self, *_):
        for i, item in enumerate(self.pages):
            item.selected = i == self.notebook.index('current')
            item.draw()

    def _hint(self, *_):
        if not self.search_var.get() and self.root.focus_get() != self.search:
            self.search_hint.place(x=8,rely=.5,anchor='w')
        else:
            self.search_hint.place_forget()

    def _action_layout(self):
        running = self.startup_pending or self.busy()
        pinned = self.task_kind == 'priority' and self.preferred
        show_stop = running and not pinned
        current = self.buttons['stop' if show_stop else 'monitor']
        other = self.buttons['monitor' if show_stop else 'stop']
        other.pack_forget()
        if not current.winfo_manager():
            current.pack(side='right',before=self.monitor_area,padx=(12,0))
        restore = self.buttons['restore']
        if self.state_path.exists() and not self.busy():
            restore.pack(side='left',padx=(6,0))
        else:
            restore.pack_forget()
        active = 'review' if self.mode_var.get() == 'stable' else 'compare'
        for key in ('review', 'compare'):
            if key == active:
                self.buttons[key].pack(side='right',padx=(8,0))
            else:
                self.buttons[key].pack_forget()
        label = '监控中' if self.task_kind == 'monitor' else '任务进行中'
        if pinned:
            label = '主卡已指定'
        self.buttons['stop'].configure(text='取消切换' if self.task_kind == 'priority' else '停止监控')
        if self.startup_pending: label = '准备启动'
        elif self.stop.is_set() and running: label = '正在停止'
        elif self.usb_pause: label = '监控已暂停'
        elif self.device_wait: label = '等待网卡'
        self.monitor_flag.configure(text='●  '+(label if running else '监控未启动'),
                                    fg='#ffcb78' if self.device_wait or self.usb_pause else GREEN if running else MUTED)

    def open_logs(self):
        import os
        os.startfile(self.base / "runtime")

    def _tree(self, parent, columns, signals=False):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        tree = NetworkTable(frame, columns=tuple(c[0] for c in columns), show="tree headings" if signals else "headings", height=6)
        if signals:
            tree.column("#0", width=35, minwidth=35, stretch=False)
            tree.heading("#0", text="")
        for key, title, width in columns:
            tree.sortable_heading(key, title)
            tree.heading(key,anchor="center" if key in ("pick","rank","signal","loss","latency","jitter","score","connect") else "w")
            tree.column(key, width=width, minwidth=width, stretch=key in ("ssid", "note"), anchor="center" if key in ("pick", "rank", "signal", "loss", "latency", "jitter", "score") else "w")
        tree.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(frame, command=tree.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        def yscroll(first, last):
            vertical.set(first, last)
            tree.schedule_layout()
        def xscroll(first, last):
            horizontal.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                horizontal.grid_remove()
            else:
                horizontal.grid()
            tree.schedule_layout()
        tree.configure(yscrollcommand=yscroll, xscrollcommand=xscroll)
        tree.on_connect = self.connect_table_row
        tree.tag_configure("stripe", background="#162234")
        tree.tag_configure("disabled", foreground="#8599b4")
        tree.tag_configure("best", foreground="#54e5b4", background="#123539")
        tree.tag_configure("connected", background="#123341", foreground="#65e7f5")
        return tree
