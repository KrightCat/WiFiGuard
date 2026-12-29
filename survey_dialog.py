"""Tk owns widgets; the survey thread only posts events and waits for an explicit answer."""
import threading
import time
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from engine import Engine
from primary_survey import PrimarySurvey, rank, quality_hint
from ui_widgets import BG, PANEL, CYAN, MUTED, INK, FONT, ActionButton, icon


class SurveyPage:
    def __init__(self, app):
        self.app = app
        self.config = dict(app.cfg)
        self.temporary_primary = app.preferred
        self.resume = app.busy() or app.startup_pending
        self.cancel = threading.Event()
        self.decision = threading.Event()
        self.yes = self.finished = False
        self.cover = self.best = None
        self.verified = self.total = 0
        self.notified = False
        window = self.window = app.open_page('主网卡   /   逐网评测')
        body = tk.Frame(window, bg=PANEL)
        body.pack(fill='both', expand=True, padx=22, pady=18)
        header = tk.Frame(body,bg=PANEL)
        header.pack(fill='x',pady=(0,8))
        tk.Label(header,text=f'{app.cfg["primary_interface"]}    ·    候选网络    /    测试进度',font=('Microsoft YaHei UI',-13,'bold'),
                 bg=PANEL,fg=CYAN).pack(side='left')
        self.percent = tk.StringVar(value='—')
        tk.Label(header,textvariable=self.percent,bg=PANEL,fg=CYAN,
                 font=('Consolas',-18,'bold')).pack(side='right')
        self.title = tk.StringVar(value='正在准备评测…')
        ttk.Label(body, textvariable=self.title, style='Title.TLabel', wraplength=820).pack(anchor='w')
        ttk.Label(body, text=f'{app.cfg["primary_interface"]} 将逐个切换网络，上网可能中断。取消或评测结束会尝试恢复原连接。',
                  wraplength=820).pack(anchor='w', pady=(6, 12))
        self.progress = ttk.Progressbar(body, mode='determinate', maximum=1)
        self.progress.pack(fill='x', pady=(0, 12))
        self.footer = tk.Frame(body, bg=PANEL)
        self.footer.pack(side='bottom', fill='x', pady=(14, 0))
        ttk.Label(body, text='评测日志', style='Small.TLabel').pack(anchor='w', pady=(3,8))
        self.output = ScrolledText(body, state='disabled', bg='#0b1422', fg='#deefff',
                                   font=('Microsoft YaHei UI', -13), relief='flat', wrap='word',
                                   padx=12, pady=10, width=50, height=10)
        self.output.pack(fill='both', expand=True)
        self.output.tag_configure('time',foreground=MUTED)
        self.output.tag_configure('rank',foreground=CYAN)
        self.output.tag_configure('warn',foreground='#f4b36b')
        self.actions(('取消评测', self.close, 'red'))
        self.write(f'只评测可连接的候选网络，每网观察 {app.cfg["survey_observe_seconds"]:g} 秒，连接和测速另计。询问前先恢复原连接。')

    def actions(self, *items, target=None):
        target = target or self.footer
        for child in target.winfo_children():
            child.destroy()
        for text, command, kind in items:
            ActionButton(target, text, command, kind=kind).pack(side='right', padx=(8, 0))

    def dismiss_card(self):
        if self.cover is not None:
            self.cover.destroy()
            self.cover = None
            if self.finished:
                self.actions(('返回控制台', self.close, 'blue'))

    def show_card(self, message, *, pending=False):
        """Display results inside the original window, without a nested event loop."""
        self.dismiss_card()
        self.actions()
        self.cover = tk.Frame(self.window, bg=BG)
        self.cover.place(x=0, y=0, relwidth=1, relheight=1)
        self.cover.lift()
        card = tk.Frame(self.cover, bg=PANEL, highlightthickness=1, highlightbackground='#30556b')
        card.place(relx=.5, rely=.5, anchor='center', width=606)
        best = self.best
        accent = CYAN if best else '#f3bc77'
        tk.Frame(card, bg=accent, height=3).pack(fill='x')
        body = tk.Frame(card, bg=PANEL, padx=26, pady=23)
        body.pack(fill='x')

        def label(parent, text, size, color=INK, bold=False, **options):
            return tk.Label(parent, text=text, fg=color, bg=parent['bg'], bd=0,
                            font=(FONT,-size,'bold' if bold else 'normal'), **options)

        top = tk.Frame(body, bg=PANEL)
        top.pack(fill='x')
        badge = tk.Canvas(top, width=29, height=29, bg=PANEL, highlightthickness=0)
        badge.pack(side='left', padx=(0,10))
        badge.create_oval(1,1,28,28,fill='#133843' if best else '#423326',outline='')
        icon(badge, 'check' if best else 'pulse', 5,5,accent,19)
        label(top, '评测完成' if best or self.total else '评测已结束', 18, accent, True).pack(side='left')
        if self.total:
            label(top, f'测试 {self.total} 个网络    ·    {self.verified} 个通过联网验证', 13, MUTED).pack(side='right')
        if best:
            headline = tk.Frame(body, bg=PANEL)
            headline.pack(fill='x', pady=(20,14))
            label(headline, f'{rank(best):.1f} 分', 26, accent, True).pack(side='right')
            label(headline, best.ssid, 26, INK, True, wraplength=400, justify='left').pack(anchor='w')
            label(headline, '本轮综合分最高' if self.verified != 1 else '唯一通过联网验证', 12, MUTED).pack(anchor='w')
            stats = tk.Frame(body, bg='#0c1726', pady=11)
            stats.pack(fill='x')
            for index, (name, value, unit) in enumerate((
                    ('信号',best.signal,'%'), ('丢包',best.loss_pct,'%'),
                    ('延迟',best.latency_ms,' ms'), ('抖动',best.jitter_ms,' ms'),
                    ('下载',best.download_mbps,' Mbps'))):
                stats.columnconfigure(index,weight=1,uniform='metrics')
                label(stats,name,12,MUTED).grid(row=0,column=index)
                metric = '未知' if value is None else f'{value:g}{unit}' if index == 0 else f'{value:.1f}{unit}'
                label(stats,metric,13,INK,True).grid(row=1,column=index,pady=(4,0))
        label(body, message, 15, INK, True, wraplength=545, justify='left').pack(anchor='w',pady=(18,4))
        hint = quality_hint(best,self.app.cfg) if best else ''
        if hint and hint not in message:
            label(body, hint, 13, '#f3bc77').pack(anchor='w')
        if pending:
            label(body, f'请在 {self.app.cfg["proposal_lifetime_seconds"]} 秒内选择，超时不切换。', 12, MUTED).pack(anchor='w',pady=(4,0))
        self.result_buttons = tk.Frame(body,bg=PANEL)
        self.result_buttons.pack(fill='x',pady=(20,0))
        if pending:
            self.actions(('是，切换网络',lambda:self.answer(True),'blue'),
                         ('否，保持原状',lambda:self.answer(False),'light'),target=self.result_buttons)
        else:
            self.actions(('返回控制台',self.close,'blue'),
                         ('查看日志',self.dismiss_card,'light'),target=self.result_buttons)
        root = self.app.root
        if not self.notified and not self.app.headless and root.state() in ('withdrawn','iconic'):
            root.deiconify()
        self.notified = True

    def write(self, message):
        self.output.configure(state='normal')
        tag = 'warn' if '失败' in message else 'rank' if message.startswith('第') else 'normal'
        self.output.insert('end', time.strftime('%H:%M:%S   '), 'time')
        self.output.insert('end', message + '\n', tag)
        self.output.see('end')
        self.output.configure(state='disabled')
        self.app.log('主网卡评测 · '+message)

    def close(self):
        if self.finished:
            self.app.return_to_dashboard(self.window)
            self.app.survey = None
            self.app.update_buttons()
        else:
            self.dismiss_card()
            self.cancel.set()
            self.title.set('正在取消，请等待原连接恢复…')
            self.actions()

    def answer(self, yes):
        if self.decision.is_set() or self.finished or self.cancel.is_set():
            return
        self.dismiss_card()
        self.yes = yes
        self.decision.set()
        self.title.set('正在切换并验证联网…' if yes else '正在结束评测…')
        self.actions()

    def launch(self):
        app = self.app
        if app.closing:
            return
        if self.cancel.is_set():
            self.handle('finish', '评测已取消')
            return
        if app.state_path.exists():
            self.resume = False
            self.handle('finish', '网卡优先级尚未恢复，请先点击“恢复设置”')
            return
        app.task_kind = 'survey'
        app.stop = self.cancel
        app.status_text.set('主网卡 逐网评测中 · 后台监控已暂停')
        self.title.set('正在扫描候选网络…')
        def post(key, value):
            app.events.put(('survey', (key, value)))

        def ask(best, original, stop):
            post('ask', (best, original))
            end = time.monotonic()+app.cfg['proposal_lifetime_seconds']
            while not stop.is_set() and time.monotonic() < end:
                if self.decision.wait(0.1):
                    return self.yes and not stop.is_set() and time.monotonic() < end
            post('log', '确认已取消或超时，未执行切换。')
            return False

        def run():
            job = None
            try:
                engine = Engine(app.base, self.config, self.cancel, post)
                job = PrimarySurvey(engine, ask)
                result = job.run()
            except Exception as exc:
                result = f'评测中止，{exc}'
            if job and job.restore_failed:
                result = '未能恢复原连接，请检查 Wi-Fi 和下方日志'
            post('finish', result)

        app.worker = threading.Thread(target=run, name='wifi-primary-survey', daemon=False)
        app.worker.start()
        app.update_buttons()

    def handle(self, key, value):
        if key == 'measurement':
            self.app.quality_rows[value['ssid']] = value
            self.app.round_states[value['ssid']] = '主卡实测'
            self.app.round_completed.add(value['ssid'])
            self.app.render_results()
        elif key == 'log':
            self.write(value)
        elif key == 'progress':
            done, total, caption = value
            self.progress.configure(maximum=total, value=done)
            self.percent.set(f'{done/total:.0%}' if total else '—')
            if not self.cancel.is_set():
                self.title.set(f'{done}/{total} 已完成  ·  {caption}' if done < total else '全部测完，正在整理结果…')
        elif key == 'ranking':
            self.best, self.verified, self.total = value
        elif key == 'ask' and not self.cancel.is_set():
            self.best, original = value
            self.title.set(f'本轮排名第一  ·  {self.best.ssid}')
            current = f'评测前使用 {original}。' if original else '评测前未连接。'
            self.show_card(current + f'是否切换到 {self.best.ssid}？', pending=True)
        elif key == 'finish':
            self.finished = True
            self.write(value)
            self.title.set(value)
            app = self.app
            if self.cancel.is_set() or app.closing:
                self.dismiss_card()
                self.actions(('返回控制台', self.close, 'blue'))
            else:
                self.show_card(value)
            app.worker, app.task_kind = None, ''
            app.stop = threading.Event()
            app.status_text.set(value)
            app.update_buttons()
            if not app.closing:
                if self.resume:
                    if self.temporary_primary:
                        app.log('逐网评测已结束，继续使用评测时指定的主网卡。')
                        app.begin('monitor', resume_survey=self)
                    else:
                        app.begin('monitor')
                if not app.headless:
                    app.refresh_networks(False)
