"""Lightweight, code-drawn desktop widgets. No screenshots or image dependencies."""
from collections import deque
import math
import tkinter as tk
from tkinter import font as tkfont

BG = "#0a101c"
PANEL = "#131d2c"
NAVY = "#0e1624"
INK = "#edf4ff"
MUTED = "#96a9c2"
CYAN = "#46d9ed"
FONT = "Microsoft YaHei UI"


def blend(a, b, amount):
    aa, bb = (tuple(int(c[i:i+2], 16) for i in (1, 3, 5)) for c in (a, b))
    return "#" + "".join(f"{round(x+(y-x)*amount):02x}" for x, y in zip(aa, bb))


def rounded(canvas, box, radius, **options):
    x, y, right, bottom = box
    r = min(radius, (right-x)/2, (bottom-y)/2)
    return canvas.create_polygon(x+r, y, right-r, y, right, y, right, y+r,
                                 right, bottom-r, right, bottom, right-r, bottom,
                                 x+r, bottom, x, bottom, x, bottom-r, x, y+r, x, y,
                                 smooth=True, splinesteps=24, **options)


def gradient(canvas, box, radius, top, bottom):
    x, y, right, end = box
    height = max(1, int(end-y))
    for row in range(height):
        edge = min(row, height-1-row)
        inset = radius-math.sqrt(max(0, radius*radius-(radius-edge)**2)) if edge < radius else 0
        canvas.create_line(x+inset, y+row, right-inset, y+row,
                           fill=blend(top, bottom, row/height), width=1)


def icon(canvas, kind, x, y, color, size=18):
    """Vector glyphs avoid missing-font boxes on Windows."""
    s = size/20
    def line(*coords, **kw):
        return canvas.create_line(*[x+c*s if i%2 == 0 else y+c*s for i, c in enumerate(coords)],
                                  fill=color, width=1.6*s, capstyle="round", joinstyle="round", **kw)
    if kind == "list":
        for py in (5,10,15):
            line(3,py,4,py)
            line(8,py,17,py)
    elif kind == "log":
        line(2,3,18,3,18,17,2,17,2,3)
        line(5,7,8,10,5,13)
        line(11,13,15,13)
    elif kind == "chip":
        line(4,4,16,4,16,16,4,16,4,4)
        for py in (7,13):
            line(1,py,4,py)
            line(16,py,19,py)
            line(py,1,py,4)
            line(py,16,py,19)
    elif kind == "tune":
        line(3,6,17,6)
        line(3,14,17,14)
        line(7,3,7,9)
        line(13,11,13,17)
    elif kind == "wifi":
        for r in (9, 6, 3):
            canvas.create_arc(x+(10-r)*s, y+(12-r)*s, x+(10+r)*s, y+(12+r)*s,
                              start=40, extent=100, style="arc", outline=color, width=1.7*s)
        canvas.create_oval(x+9*s, y+13*s, x+11*s, y+15*s, fill=color, outline="")
    elif kind == "shield":
        line(10, 2, 17, 5, 16, 12, 10, 18, 4, 12, 3, 5, 10, 2)
        line(10, 6, 10, 13)
    elif kind == "rocket":
        line(5, 12, 11, 4, 18, 2, 16, 9, 8, 15, 5, 12)
        line(5, 12, 2, 11, 4, 7, 8, 7)
        line(8, 15, 9, 18, 13, 16, 13, 12)
        line(4, 15, 2, 18)
    elif kind == "pulse":
        line(1, 10, 5, 10, 8, 4, 11, 16, 14, 8, 16, 10, 19, 10)
    elif kind == "settings":
        canvas.create_oval(x+5*s, y+5*s, x+15*s, y+15*s, outline=color, width=1.6*s)
        canvas.create_oval(x+8*s, y+8*s, x+12*s, y+12*s, outline=color, width=1.4*s)
        for i in range(8):
            angle = math.pi*i/4
            line(10+6*math.cos(angle), 10+6*math.sin(angle), 10+9*math.cos(angle), 10+9*math.sin(angle))
    elif kind in ("refresh", "restore"):
        canvas.create_arc(x+3*s, y+3*s, x+17*s, y+17*s, start=45, extent=285, style="arc", outline=color, width=1.6*s)
        line(12, 2, 17, 3, 17, 8)
    elif kind == "play":
        canvas.create_polygon(x+6*s, y+3*s, x+16*s, y+10*s, x+6*s, y+17*s, fill=color, outline="")
    elif kind == "stop":
        rounded(canvas, (x+4*s, y+4*s, x+16*s, y+16*s), 2*s, fill=color, outline="")
    elif kind == "tray":
        line(3, 11, 3, 17, 17, 17, 17, 11)
        line(10, 2, 10, 12, 6, 8)
        line(10, 12, 14, 8)
    elif kind == "check":
        line(4, 10, 8, 14, 16, 5)
    else:
        line(3, 10, 17, 10, 12, 5)
        line(17, 10, 12, 15)


class Surface(tk.Canvas):
    def __init__(self, parent, *, background=BG, fill=PANEL, radius=20, padding=18, shadow=True, **kw):
        super().__init__(parent, bg=background, highlightthickness=0, bd=0, **kw)
        self.fill, self.radius, self.padding, self.shadow = fill, radius, padding, shadow
        self.inner = tk.Frame(self, bg=fill, bd=0)
        self.window = self.create_window(padding, padding, anchor="nw", window=self.inner)
        self.bind("<Configure>", self._layout)

    def _layout(self, event=None):
        w, h = self.winfo_width(), self.winfo_height()
        self.delete("surface")
        rounded(self, (1,1,w-2,h-2), self.radius, fill=self.fill, outline="#273547" if self.shadow else "", tags="surface")
        self.tag_lower("surface")
        self.itemconfigure(self.window, width=max(1, w-2*self.padding), height=max(1, h-2*self.padding-3))


class ActionButton(tk.Canvas):
    COLORS = {
        "blue": ("#53e1f3", "#30bfdc", "#052230"),
        "red": ("#462734", "#39212e", "#ff92a5"),
        "mint": ("#163747", "#123341", "#62dced"),
        "light": ("#223147", "#1b293d", "#c8d7e9"),
        "side": ("#202a43", "#1a243b", "#d5e4fb"),
        "violet": ("#383057", "#30294c", "#c6b5ff"),
    }

    def __init__(self, parent, text, command, *, kind="light", glyph=None, width=None, **kw):
        self.text, self.command, self.kind, self.glyph = text, command, kind, glyph
        self.enabled, self.hover, self.focused, self.armed = True, False, False, False
        self.font = tkfont.Font(family=FONT, size=-13, weight="bold" if kind=="blue" else "normal")
        width = width or self.font.measure(text)+(48 if glyph else 28)
        super().__init__(parent, width=width, height=38, bg=parent.cget("bg"),
                         bd=0, highlightthickness=0, takefocus=True, cursor="hand2", **kw)
        self.bind("<Configure>", self.draw)
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._click)
        self.bind("<Return>", lambda e: self.invoke())
        self.bind("<space>", lambda e: self.invoke())
        self.bind("<FocusIn>", lambda e: self._focus(True))
        self.bind("<FocusOut>", lambda e: self._focus(False))

    def _hover(self, value):
        self.hover = value
        self.draw()

    def _focus(self, value):
        self.focused = value
        self.draw()

    def _press(self, event):
        self.armed = self.enabled

    def _click(self, event):
        armed, self.armed = self.armed, False
        if armed and 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height():
            self.focus_set()
            self.invoke()

    def invoke(self):
        if self.enabled:
            return self.command()

    def configure(self, cnf=None, **kw):
        if "state" in kw:
            self.enabled = kw.pop("state") != "disabled"
            super().configure(cursor="hand2" if self.enabled else "", takefocus=self.enabled)
        if "text" in kw:
            self.text = kw.pop("text")
            kw["width"] = self.font.measure(self.text)+(48 if self.glyph else 28)
        result = super().configure(cnf, **kw) if cnf is not None or kw else None
        if hasattr(self, "font"):
            self.draw()
        return result

    config = configure

    def draw(self, event=None):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 3:
            return
        top, bottom, foreground = self.COLORS[self.kind]
        if not self.enabled:
            top, bottom, foreground = "#192334", "#182232", "#72839b"
        elif self.hover:
            top, bottom = blend(top, "#ffffff", .14), blend(bottom, "#ffffff", .14)
        gradient(self, (1, 1, w-1, h-1), 8, top, bottom)
        if self.focused:
            rounded(self,(1,1,w-2,h-2),8,outline=foreground,fill="")
        text_width = self.font.measure(self.text)
        start = (w-text_width-(25 if self.glyph else 0))/2
        if self.glyph:
            icon(self, self.glyph, start, (h-20)/2-1, foreground, 18)
        self.create_text(start+(25 if self.glyph else 0), h/2-1, text=self.text, font=self.font, fill=foreground, anchor="w")


class TrafficChart(tk.Canvas):
    """60 seconds of passive byte-counter samples. Missing samples leave gaps."""
    def __init__(self, parent):
        super().__init__(parent, bg=PANEL, width=150, height=84, bd=0, highlightthickness=0)
        self.samples = deque(maxlen=60)
        self.bind("<Configure>", self.draw)

    def push(self, download, upload):
        self.samples.append(None if download is None or upload is None else (max(0, download), max(0, upload)))
        self.draw()

    def reset(self):
        self.samples.clear()
        self.draw()

    def draw(self, event=None):
        self.delete("all")
        w, h = max(20, self.winfo_width()), max(20, self.winfo_height())
        for i in range(11):
            x=2+i*(w-4)/10
            self.create_line(x,4,x,h-5,fill='#1d2e41')
        for fraction in (0, .33, .66, 1):
            y = 4+(h-9)*fraction
            self.create_line(0, y, w, y, fill="#23364a")
        valid = [v for v in self.samples if v is not None]
        if not valid:
            self.create_text(w/2, h/2, text="等待实时流量数据", fill="#8ea2b5", font=(FONT, -11))
            return
        ceiling = max(1024, max(max(pair) for pair in valid)*1.15)
        for channel, color in ((0, CYAN), (1, "#ac99ff")):
            points = []
            for i, pair in enumerate(self.samples):
                if pair is None:
                    if len(points) >= 4:
                        self._trace(points, color, h, channel)
                    points = []
                    continue
                x = 2+(59-len(self.samples)+1+i)*(w-4)/59
                y = h-5-pair[channel]/ceiling*(h-12)
                points.extend((x, y))
            if len(points) >= 4:
                self._trace(points, color, h, channel)
            if points:
                x, y = points[-2:]
                self.create_oval(x-2, y-2, x+2, y+2, fill=color, outline="", tags="trace")


    def _trace(self, points, color, height, channel):
        if channel == 0:
            self.create_polygon(*points, points[-2], height-5, points[0], height-5,
                                fill='#154052', outline='')
        self.create_line(*points, fill=blend(PANEL, color, .22), width=4, joinstyle='round')
        self.create_line(*points, fill=color, width=2, joinstyle='round', tags='trace')


def signal_image(master, strength, missing=False):
    image = tk.PhotoImage(master=master, width=24, height=20)
    color = "#4de1b2" if strength >= 65 else "#edb85c" if strength >= 35 else "#ef7c91"
    count = 0 if missing else max(0, min(4, math.ceil(strength/25)))
    for i, height in enumerate((4, 7, 11, 15)):
        image.put(color if i < count else "#32475d", to=(2+i*5, 18-height, 5+i*5, 18))
    return image
