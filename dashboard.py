"""Drawing primitives for the live overview. Only Tk is required."""
import math
import tkinter as tk
from tkinter import font as tkfont
from ui_widgets import BG, PANEL, INK, FONT, CYAN, MUTED, NAVY, rounded, blend, icon

VIOLET = '#ac99ff'
BORDER = '#273547'
GREEN = '#4ce3ae'


def dark_title(window):
    # Windows 11 supports a dark caption independently of the system app theme.
    try:
        import ctypes as ct
        window.update_idletasks()
        hwnd = ct.windll.user32.GetParent(ct.c_void_p(window.winfo_id()))
        flag = ct.c_int(1)
        ct.windll.dwmapi.DwmSetWindowAttribute(ct.c_void_p(hwnd), 20, ct.byref(flag), 4)
    except (OSError, AttributeError, tk.TclError):
        pass


def brand(parent):
    c = tk.Canvas(parent, width=212, height=56, highlightthickness=0, bg=NAVY)
    for i, color in enumerate(('#1d3949', '#185a6c', '#139298')):
        rounded(c, (1+i*2, 8+i*2, 41-i*2, 48-i*2), 13-i, fill=color, outline='')
    rounded(c, (5, 12, 37, 44), 10, fill='#10313d', outline='')
    icon(c, 'wifi', 9, 17, CYAN, 24)
    c.create_text(52, 28, text='WiFiGuard', font=('Segoe UI', -23, 'bold'), fill=INK, anchor='w')
    c.create_text(177, 30, text='5.18', font=('Consolas', -12), fill=MUTED, anchor='w')
    return c


class Selector(tk.Canvas):
    def __init__(self, parent, title, glyph, command, tab=False):
        self.selected = self.hover = False
        self.title, self.glyph, self.command, self.tab = title, glyph, command, tab
        super().__init__(parent, height=60 if tab else 34, width=112 if tab else 94,
                         bg=NAVY if tab else '#0b1220', bd=0, highlightthickness=0,
                         cursor='hand2', takefocus=True)
        self.bind('<Configure>', self.draw)
        self.bind('<Button-1>', lambda _: self.invoke())
        self.bind('<Return>', lambda _: self.invoke())
        self.bind('<space>', lambda _: self.invoke())
        for event in ('<Enter>', '<FocusIn>'):
            self.bind(event, lambda _: self.mark(True))
        for event in ('<Leave>', '<FocusOut>'):
            self.bind(event, lambda _: self.mark(False))

    def invoke(self):
        self.command()

    def mark(self, value):
        self.hover = value
        self.draw()

    def draw(self, event=None):
        self.delete('all')
        w, h = self.winfo_width(), self.winfo_height()
        if w < 5: return
        accent = CYAN if self.selected else INK if self.hover else MUTED
        if self.tab:
            if self.selected:
                for i in range(20):
                    self.create_line(8,h-20+i,w-8,h-20+i,fill=blend(NAVY, '#164254', i/31))
                rounded(self, (12,h-3,w-12,h), 1, fill=CYAN, outline='')
        elif self.selected or self.hover:
            rounded(self, (1,1,w-1,h-1), 7, fill='#16394a' if self.selected else '#182334',
                    outline='#255264' if self.selected else '')
        size = 14 if self.tab else 13
        icon(self,self.glyph,w/2-40,h/2-9,accent,18)
        self.create_text(w/2+11,h/2,text=self.title,font=(FONT,-size,'bold' if self.selected else 'normal'),fill=accent)


class Telemetry(tk.Canvas):
    """Two tones of the same visual language, for current and standby connections."""
    def __init__(self, parent, role, name, detail, standby=False):
        super().__init__(parent, bg=BG, bd=0, highlightthickness=0, width=10, height=178)
        self.standby, self.role, self.name, self.detail = standby, role, name, detail
        self.level = None
        self.quality = '丢包   —      延迟   —'
        self.render_pending = None
        self.titlefont = tkfont.Font(family=FONT, size=-24, weight='bold')
        self.captionfont = tkfont.Font(family=FONT, size=-12)
        for variable in (role, name, detail):
            variable.trace_add('write', self.request)
        self.bind('<Configure>', self.request)

    def request(self, *_):
        if not self.render_pending:
            self.render_pending = self.after_idle(self.draw)

    def set_level(self, level):
        if self.level != level:
            self.level = level
            self.request()

    def set_quality(self, text=None):
        self.quality = text or '丢包   —      延迟   —'
        self.request()

    @staticmethod
    def clipped(value, font, width):
        if font.measure(value) <= width: return value
        while value and font.measure(value+'…') > width:
            value = value[:-1]
        return value+'…'

    def draw(self):
        self.render_pending = None
        self.delete('all')
        w, h = self.winfo_width(), self.winfo_height()
        if w < 80: return
        accent = VIOLET if self.standby else CYAN
        tint = '#252342' if self.standby else '#0e303e'
        rounded(self, (1,1,w-2,h-2), 15, fill=PANEL, outline=BORDER)
        # Subtle radial light, rendered under the instrument.
        x, y = w-65, 67
        for radius in range(61, 0, -3):
            self.create_oval(x-radius,y-radius,x+radius,y+radius,outline='',fill=blend(PANEL,tint,1-radius/61))
        for i in range(4):
            for j in range(7):
                px,py = w-121+6*i,14+6*j
                self.create_line(px,py,px+1,py,fill=blend(PANEL,accent,.13))
        if self.standby:
            for r in (14, 27, 41):
                self.create_oval(x-r,y-r,x+r,y+r,outline='#413d69')
            for dx,dy in ((0,41),(41,0)):
                self.create_line(x-dx,y-dy,x+dx,y+dy,fill='#343454')
            for i in range(66):
                a = math.radians(-98+i)
                self.create_line(x,y,x+40*math.cos(a),y+40*math.sin(a),width=1.4,fill=blend('#292747',VIOLET,i/110))
            self.create_line(x,y,x+33,y-23,fill=VIOLET,width=2)
            for dx,dy,r in ((0,0,3),(-21,-8,2),(17,-21,3),(11,25,2)):
                self.create_oval(x+dx-r-3,y+dy-r-3,x+dx+r+3,y+dy+r+3,fill='#433964',outline='')
                self.create_oval(x+dx-r,y+dy-r,x+dx+r,y+dy+r,fill=VIOLET,outline='')
        else:
            pct = self.level
            for i in range(51):
                a = math.radians(135+i*5.4)
                color = accent if pct is not None and i < round(51*pct/100) else '#2b4052'
                self.create_line(x+37*math.cos(a),y+37*math.sin(a),x+44*math.cos(a),y+44*math.sin(a),
                                 fill=color,width=2,capstyle='round')
            self.create_text(x,y-2,text='—' if pct is None else f'{pct}%',fill=INK,font=('Segoe UI',-19,'bold'))
            self.create_text(x,y+21,text='信号',fill=MUTED,font=(FONT,-11))
        self.create_text(20,26,text=self.clipped(self.role.get(),self.captionfont,w-145),font=self.captionfont,fill=accent,anchor='w')
        self.create_text(19,65,text=self.clipped(self.name.get(),self.titlefont,w-142),
                         font=self.titlefont,fill=INK,anchor='w')
        self.create_line(20,116,w-20,116,fill=BORDER)
        detail = self.detail.get()
        if self.standby:
            self.create_text(20,94,text='候选网络',anchor='w',fill=MUTED,font=self.captionfont)
            lines = []
            rest = detail.replace('\n',' ')
            while rest and len(lines)<2:
                part = self.clipped(rest,self.captionfont,w-126)
                if len(lines)==0 and part.endswith('…'):
                    part=part[:-1]
                lines.append(part)
                rest=rest[len(part):].lstrip()
            self.create_text(20,127,text='\n'.join(lines),anchor='nw',fill='#b0bed2',font=self.captionfont)
        else:
            linked = self.level is not None
            color = GREEN if linked else MUTED
            self.create_oval(21,92,27,98,fill=color,outline='')
            self.create_text(35,95,text='Wi-Fi 已连接' if linked else '等待连接',font=self.captionfont,fill=color,anchor='w')
            self.create_text(20,134,text=self.clipped(detail,self.captionfont,w-126),
                             anchor='w',fill=MUTED,font=self.captionfont)
            self.create_text(20,155,text=self.clipped(self.quality,self.captionfont,w-126),anchor='w',fill='#c8d9ec',font=self.captionfont)


class LiveHeader(tk.Frame):
    def __init__(self, parent, rates, source):
        super().__init__(parent,bg=PANEL)
        self.rates = rates
        self.down, self.up = tk.StringVar(),tk.StringVar()
        tk.Label(self,text='实时流量',bg=PANEL,fg=INK,font=(FONT,-14,'bold')).grid(row=0,column=0,sticky='w')
        tk.Label(self,textvariable=source,width=16,anchor='e',bg=PANEL,fg=MUTED,font=(FONT,-11)).grid(row=0,column=1,sticky='e')
        for i,(var,accent) in enumerate(((self.down,CYAN),(self.up,VIOLET))):
            self.columnconfigure(i,weight=1,uniform='rate')
            tk.Label(self,textvariable=var,fg=accent,bg=PANEL,font=('Consolas',-16,'bold'),anchor='w').grid(row=1,column=i,sticky='ew',pady=(5,2))
        rates.trace_add('write', self.sync)
        self.sync()

    def sync(self,*_):
        values = self.rates.get().splitlines()
        self.down.set(values[0] if values else '↓ —')
        self.up.set(values[1] if len(values)>1 else '↑ —')
