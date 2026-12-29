"""Environment view: snapshots of the Windows Wi-Fi cache, no packet capture."""
from collections import Counter
import threading
import time
import tkinter as tk
from tkinter import ttk

from radio import matches, priority, read_environment, shortlist
from ui_widgets import ActionButton, PANEL, CYAN, MUTED, INK, FONT, rounded
from winwifi import Native
from hotspot import connected_hotspot


def refresh_scout(native, control, config):
    if not control.scout_lock.acquire(blocking=False):
        return '检测网卡正忙，请稍后刷新'
    try:
        adapters = native.adapters()
        if control.hotspot_active or connected_hotspot(adapters,config):
            return '热点保护中，未主动扫描'
        scout = next((a for a in adapters if matches(a,config['scout_interface'])),None)
        primary = next((a for a in adapters if matches(a,config['primary_interface'])),None)
        if not scout or not primary or scout.guid == primary.guid:
            return '无法确认双网卡职责，未主动扫描'
        if scout.state == 1 and primary.state != 1:
            return '主网卡离线，保留检测网卡连接，未主动扫描'
        native.scan(scout.guid)
        return ''
    finally:
        control.scout_lock.release()


class RadioPanel:
    columns = (
        ('ssid','Wi-Fi 名称',155), ('adapter_name','网卡',85), ('band','频段',83),
        ('channel','信道',57), ('dbm','信号 dBm',84), ('spread','波动 dB',76),
        ('observations','样本',60), ('peers','同信道',68), ('status','预筛选',108))

    def __init__(self,app):
        self.app = app
        self.page = app.open_page('无线监听', self.close)
        self.rows, self.adapters, self.picks = [], [], []
        self.timer, self.reading, self.paused = None, False, False
        self.sort_key, self.reverse = None, False
        self.refreshing = False
        self.filter = tk.StringVar(value='全部网卡')
        self.query = tk.StringVar()
        self.note = tk.StringVar(value='正在读取 Windows 无线缓存…')
        self.summary = tk.StringVar(value='无线环境')
        outer = tk.Frame(self.page,bg=PANEL)
        outer.pack(fill='both',expand=True,padx=20,pady=16)
        top = tk.Frame(outer,bg=PANEL)
        top.pack(fill='x')
        app._label(top,var=self.summary,size=18,bold=True).pack(side='left')
        self.test = ActionButton(top,'实测前 5 个',self.test_best,kind='blue',glyph='pulse')
        self.test.pack(side='right')
        self.pause = ActionButton(top,'暂停监听',self.toggle,glyph='stop')
        self.pause.pack(side='right',padx=8)
        self.rescan = ActionButton(top,'刷新检测网卡',self.rescan_scout,glyph='refresh')
        self.rescan.pack(side='right')
        self.chart = tk.Canvas(outer,bg='#0c1726',height=108,highlightthickness=0)
        self.chart.pack(fill='x',pady=(12,10))
        self.chart.bind('<Configure>',self.plot)
        tools = tk.Frame(outer,bg=PANEL)
        tools.pack(fill='x',pady=(0,10))
        self.combo = ttk.Combobox(tools,state='readonly',textvariable=self.filter,
                                  values=('全部网卡',),width=12)
        self.combo.pack(side='left')
        app._label(tools,text='搜索',color=MUTED).pack(side='left',padx=(14,6))
        ttk.Entry(tools,textvariable=self.query,width=16).pack(side='left')
        app._label(tools,var=self.note,color=MUTED,size=12,wraplength=440).pack(side='right',padx=(8,0))
        foot = tk.Frame(outer,bg=PANEL)
        foot.pack(side='bottom',fill='x',pady=(10,0))
        self.hint = tk.StringVar()
        app._label(foot,var=self.hint,color=CYAN,size=12,wraplength=805).pack(anchor='w')
        app._label(foot,text='波动为近 5 分钟最多 12 次有效信号的极差。同信道统计本卡看到的其他接入点，不能代表实际负载。',
                   size=12,color=MUTED,wraplength=805).pack(anchor='w',pady=(4,0))
        holder = ttk.Frame(outer)
        holder.pack(fill='both',expand=True)
        tree = self.table = ttk.Treeview(holder,columns=[c[0] for c in self.columns],
                                         show='headings',height=5)
        for key,title,width in self.columns:
            tree.heading(key,text=title,command=lambda k=key:self.sort(k))
            tree.column(key,width=width,minwidth=width,anchor='w' if key=='ssid' else 'center',
                        stretch=key in ('ssid','status'))
        tree.tag_configure('candidate',foreground=CYAN,background='#103142')
        tree.tag_configure('current',foreground='#67e4ba',background='#143532')
        tree.tag_configure('stripe',background='#162234')
        v = ttk.Scrollbar(holder,command=tree.yview)
        v.pack(side='right',fill='y')
        tree.configure(yscrollcommand=v.set)
        tree.pack(fill='both',expand=True)
        self.filter.trace_add('write',self.render)
        self.query.trace_add('write',self.render)
        self.refresh_buttons()
        if not app.headless:
            self.timer = self.page.after(100,self.poll)

    def rescan_scout(self):
        if self.paused or self.refreshing or self.reading or self.app.closing:
            return
        self.refreshing = True
        self.refresh_buttons()
        self.note.set('正在刷新检测网卡，不切换连接…')
        def scan():
            try:
                with Native() as native:
                    issue = refresh_scout(native,self.app.control,self.app.cfg)
            except Exception as exc:
                issue = str(exc)
            self.app.events.put(('radio_refresh',(self,issue)))
        threading.Thread(target=scan,daemon=True,name='wifi-radio-refresh').start()

    def after_scan(self,issue):
        if issue:
            self.refreshing = False
            self.note.set(issue[:48])
            self.refresh_buttons()
            return
        if self.timer is not None:
            self.page.after_cancel(self.timer)
        self.timer = self.page.after(int(self.app.cfg['scan_wait_seconds']*1000),self.scan_ready)

    def scan_ready(self):
        self.refreshing = False
        self.refresh_buttons()
        self.poll()

    def poll(self):
        self.timer = self.page.after(5000,self.poll)
        if self.paused or self.refreshing or self.reading or self.app.closing or not self.app.root.winfo_viewable():
            return
        self.reading = True
        self.refresh_buttons()
        def read():
            try:
                with Native() as native:
                    data = read_environment(native,self.app.control.radio)
            except Exception as exc:
                data = [],[],[str(exc)]
            self.app.events.put(('radio_snapshot',(self,data)))
        threading.Thread(target=read,daemon=True,name='wifi-radio-cache').start()

    def update(self, data):
        self.reading = False
        if self.paused:
            self.refresh_buttons()
            return
        self.adapters,self.rows,errors = data
        choices = ('全部网卡',*(a.name for a in self.adapters))
        self.combo.configure(values=choices)
        if self.filter.get() not in choices:
            self.filter.set(choices[0])
        self.note.set((' · '.join(errors)[:56] if errors else
                       time.strftime('%H:%M:%S')+'   ·   每 5 秒读取系统缓存，重复记录不计样本'))
        self.render()

    def refresh_buttons(self):
        app = self.app
        active = app.buttons['review'].enabled and not app.control.hotspot_active
        self.test.configure(state='normal' if active and self.picks and not self.paused and not self.refreshing else 'disabled')
        self.pause.configure(state='disabled' if self.refreshing else 'normal')
        unavailable = (self.paused or self.reading or self.refreshing or app.hotspot_active
                       or app.control.hotspot_active or app.scanning or app.closing
                       or (app.busy() and app.task_kind != 'monitor'))
        self.rescan.configure(state='disabled' if unavailable else 'normal')
        scout = app.cfg['scout_interface']
        if app.hotspot_active or app.control.hotspot_active:
            text = '热点保护中，暂停评测。'
        elif app.mode_var.get() != 'stable':
            text = '切回自动模式后可用检测网卡实测前 5 个候选。'
        elif not self.picks:
            text = f'{scout} 暂无可预筛选的候选，可点击“刷新检测网卡”。'
        else:
            text = f'{scout} 预选 {len(self.picks)} 个。实测会启动监控并重新扫描，不受列表筛选影响，推荐后由你确认。'
        self.hint.set(text)

    def render(self,*_):
        app = self.app
        scout = next((a for a in self.adapters if matches(a,app.cfg['scout_interface'])),None)
        primary = next((a for a in self.adapters if matches(a,app.cfg['primary_interface'])),None)
        pool = [r for r in self.rows if scout and r['adapter_guid']==scout.guid]
        self.picks = shortlist(pool, app.cfg, primary.ssid if primary and primary.state==1 else '')
        for r in self.rows:
            r['order'] = None
            if scout and r['adapter_guid']==scout.guid and r['ssid'] in self.picks:
                r['order'] = self.picks.index(r['ssid'])+1
            r['status'] = ('优测 '+str(r['order']) if r['order'] else
                           '已连接' if r.get('connected') else '—')
        self.refresh_buttons()
        view = [r for r in self.rows if (self.filter.get() in ('全部网卡',r['adapter_name']))
                and self.query.get().casefold() in r['ssid'].casefold()]
        self.summary.set(f'无线环境   ·   {len(view)} 条记录')
        self.plot()
        if self.sort_key:
            key = self.sort_key
            known = [r for r in view if r[key] is not None]
            view = sorted(known,key=lambda r:str(r[key]).casefold() if isinstance(r[key],str) else r[key],
                          reverse=self.reverse)+[r for r in view if r[key] is None]
        else:
            view.sort(key=lambda r:(r['order'] or 99,not r['connected'],-priority(r),r['ssid']))
        tree = self.table
        scroll = tree.yview()[0]
        selected = set(tree.selection())
        tree.delete(*tree.get_children())
        for i,r in enumerate(view):
            values = ['—' if r[k] is None else r[k] for k,_,_ in self.columns]
            if r['spread'] is None and r['dbm'] is not None:
                values[5] = '待采样'
            tag = 'candidate' if r['order'] else 'current' if r['connected'] else 'stripe' if i%2 else ''
            ident = r['adapter_guid']+'-'+r['ssid'].encode('utf-8').hex()
            tree.insert('','end',iid=ident,values=values,tags=(tag,))
            if ident in selected:
                tree.selection_add(ident)
        tree.yview_moveto(scroll)

    def plot(self,*_):
        c = self.chart
        c.delete('all')
        networks = [r for r in self.rows if self.filter.get() in ('全部网卡',r['adapter_name']) and r['channel']]
        counts = Counter((r['band'],r['channel']) for r in networks)
        c.create_text(14,16,anchor='w',fill=MUTED,font=(FONT,-12),
                      text='信道分布   ·   各网卡可见网络数合计，显示最常见的 12 个信道')
        if not counts:
            c.create_text(14,61,anchor='w',fill=INK,font=(FONT,-13),text='暂无信道数据')
            return
        items = sorted(counts.most_common(12))
        span = (c.winfo_width()-24)/max(6,len(items))
        if span < 10: return
        for i,((band,channel),amount) in enumerate(items):
            x = 12 + span*(i+.5)
            color = {'2.4 GHz':'#b39cff','5 GHz':CYAN,'6 GHz':'#52e6ae'}[band]
            y = 79 - max(4,36*amount/max(counts.values()))
            rounded(c,(x-span*.31,y,x+span*.31,79),3,fill=color,outline='')
            c.create_text(x,y-9,text=str(amount),font=('Consolas',-12,'bold'),fill=INK)
            c.create_text(x,93,text=f'{band.split()[0]}G · {channel}',fill=MUTED,font=(FONT,-11))

    def sort(self,key):
        self.reverse = not self.reverse if key == self.sort_key else key == 'dbm'
        self.sort_key = key
        for k,title,_ in self.columns:
            self.table.heading(k,text=title+((' ▼' if self.reverse else ' ▲') if k==key else ''))
        self.render()

    def toggle(self):
        self.paused = not self.paused
        self.pause.configure(text='继续监听' if self.paused else '暂停监听')
        self.pause.glyph = 'play' if self.paused else 'stop'
        self.pause.draw()
        self.note.set('已暂停更新' if self.paused else '等待读取系统缓存…')
        self.refresh_buttons()

    def test_best(self):
        self.refresh_buttons()
        if self.test.enabled:
            self.close()
            self.app.start_full_review(preselect=True)

    def close(self):
        if self.timer is not None:
            self.page.after_cancel(self.timer)
        self.app.radio_panel = None
        self.app.return_to_dashboard(self.page)
