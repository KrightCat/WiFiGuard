"""Draw a complete meter into a top-down, premultiplied BGRA layered-window DIB.

GDI+ owns only the drawing objects. The caller owns the DIB and can move its
window without painting again. The expanded meter uses 248 x 76 logical units.
"""
import atexit
from contextlib import ExitStack
import ctypes as C
from functools import lru_cache
import math

from speed_dock import compact_size


def _mix(a, b, p):
    return a + (b-a)*p


def _phase(p, start, end):
    t = max(0, min(1, (p-start)/(end-start)))
    return t*t*(3-2*t)


def _fade(color, opacity):
    return (round((color >> 24)*opacity) << 24) | (color & 0xffffff)


P, F = C.c_void_p, C.c_float
_gd = C.WinDLL('gdiplus.dll')


class _Startup(C.Structure):
    _fields_ = [('version', C.c_uint), ('callback', P), ('thread', C.c_int), ('codecs', C.c_int)]


class _Point(C.Structure):
    _fields_ = [('x', F), ('y', F)]


class _Rect(C.Structure):
    _fields_ = [('x', F), ('y', F), ('w', F), ('h', F)]


def _call(fn, *args):
    status = fn(*args)
    if status:
        raise OSError(f'{fn.__name__} failed ({status})')


@lru_cache(maxsize=1)
def _start():
    token = C.c_size_t()
    _call(_gd.GdiplusStartup, C.byref(token), C.byref(_Startup(1)), None)
    atexit.register(_gd.GdiplusShutdown, token)


def _rate(value):
    if value is None:
        return '—', ''
    unit = 0
    while value >= 1024 and unit < 4:
        value /= 1024
        unit += 1
    decimals = 0 if not unit or value >= 100 else 1 if value >= 10 else 2
    return f'{value:.{decimals}f}', ('B/s', 'KB/s', 'MB/s', 'GB/s', 'TB/s')[unit]


class _Canvas:
    def __init__(self, stack, buffer, width, height, logical, look):
        self.stack = stack
        self.fade = 1
        # PixelFormat32bppPARGB. Dispose the Graphics before its backing Image.
        bmp = self.new(_gd.GdipDisposeImage, _gd.GdipCreateBitmapFromScan0,
                       width, height, width*4, 0xE200B, P(buffer))
        self.g = self.new(_gd.GdipDeleteGraphics, _gd.GdipGetImageGraphicsContext, bmp)
        # Alpha 1 keeps the invisible corner pixels in the mouse hit area.
        _call(_gd.GdipGraphicsClear, self.g, 0x01000000)
        _call(_gd.GdipSetPageUnit, self.g, 2)
        _call(_gd.GdipScaleWorldTransform, self.g, F(width/logical[0]), F(height/logical[1]), 0)
        _call(_gd.GdipSetSmoothingMode, self.g, 4)
        _call(_gd.GdipSetPixelOffsetMode, self.g, 4)
        self.dark = look.get('dark', False)
        self.ink, self.dim, self.down, self.up = (
            (0xfff5f9ff, 0xffc5d9f3, 0xff5ebcff, 0xffb49aff) if self.dark else
            (0xff102341, 0xff304967, 0xff0578f6, 0xff8051ed))
        opacity = 100 - max(0, min(85, look.get('speedTransparency', 0)))
        self.alpha = round(opacity*255/100)
        self.halo = (0xe508132b if self.dark else 0xeeffffff) if opacity <= 65 else None
        self.brushes, self.pens, self.fonts = {}, {}, {}

    def new(self, free, fn, *args):
        obj = P()
        _call(fn, *args, C.byref(obj))
        self.stack.callback(free, obj)
        return obj

    def brush(self, color):
        color = _fade(color, self.fade)
        if color not in self.brushes:
            self.brushes[color] = self.new(_gd.GdipDeleteBrush, _gd.GdipCreateSolidFill, color)
        return self.brushes[color]

    def gradient(self, start, end, a, b):
        return self.new(_gd.GdipDeleteBrush, _gd.GdipCreateLineBrush,
                        C.byref(_Point(*start)), C.byref(_Point(*end)), a, b, 0)

    def pen(self, color, width):
        key = (_fade(color, self.fade), width)
        if key not in self.pens:
            # UnitWorld also scales the stroke on high-DPI monitors.
            obj = self.new(_gd.GdipDeletePen, _gd.GdipCreatePen1, key[0], F(width), 0)
            _call(_gd.GdipSetPenLineJoin, obj, 2)
            _call(_gd.GdipSetPenLineCap197819, obj, 2, 2, 2)
            self.pens[key] = obj
        return self.pens[key]

    def path(self):
        return self.new(_gd.GdipDeletePath, _gd.GdipCreatePath, 0)

    def capsule(self, x, y, w, h, radius, brush, border=None):
        path = self.path()
        d = radius * 2
        for px, py, angle in ((x,y,180),(x+w-d,y,270),(x+w-d,y+h-d,0),(x,y+h-d,90)):
            _call(_gd.GdipAddPathArc, path, F(px), F(py), F(d), F(d), F(angle), F(90))
        _call(_gd.GdipClosePathFigure, path)
        _call(_gd.GdipFillPath, self.g, brush, path)
        if border:
            _call(_gd.GdipDrawPath, self.g, self.pen(border, 1), path)

    def dot(self, x, y, radius, color):
        _call(_gd.GdipFillEllipse, self.g, self.brush(color), F(x-radius), F(y-radius),
              F(2*radius), F(2*radius))

    def line(self, points, color, width=1.5, *, halo=True):
        pts = (_Point*len(points))(*(_Point(*p) for p in points))
        if self.halo and halo:
            _call(_gd.GdipDrawLines, self.g, self.pen(self.halo, width+1.8), pts, len(pts))
        _call(_gd.GdipDrawLines, self.g, self.pen(color, width), pts, len(pts))

    def text(self, text, x, mid, size, color, limit, *, bold=False, label=False, zoom=1):
        # Outlined glyph paths keep the foreground legible over both light and
        # dark windows, without adding a backing rectangle under the numbers.
        face = 'Microsoft YaHei UI' if label and not text.isascii() else 'Segoe UI'
        if face not in self.fonts:
            try:
                self.fonts[face] = self.new(_gd.GdipDeleteFontFamily,
                                           _gd.GdipCreateFontFamilyFromName, face, None)
            except OSError:
                self.fonts[face] = self.new(_gd.GdipDeleteFontFamily, _gd.GdipGetGenericFontFamilySansSerif)
        fmt = self.new(_gd.GdipDeleteStringFormat, _gd.GdipStringFormatGetGenericTypographic)
        _call(_gd.GdipSetStringFormatFlags, fmt, 0x1000 | 0x4000)  # no wrap, no clip
        _call(_gd.GdipSetStringFormatTrimming, fmt, 3)  # ellipsis character
        box = _Rect(0, 0, limit if label else 400, size*2)
        path = self.path()
        _call(_gd.GdipAddPathString, path, text, -1, self.fonts[face], int(bold), F(size), C.byref(box), fmt)
        bounds = _Rect()
        _call(_gd.GdipGetPathWorldBounds, path, C.byref(bounds), None, None)
        sx = min(zoom, limit/max(1, bounds.w))
        matrix = self.new(_gd.GdipDeleteMatrix, _gd.GdipCreateMatrix2,
                          F(sx), F(0), F(0), F(zoom), F(x-bounds.x*sx), F(mid-(bounds.y+bounds.h/2)*zoom))
        _call(_gd.GdipTransformPath, path, matrix)
        if self.halo:
            _call(_gd.GdipDrawPath, self.g, self.pen(self.halo, 2), path)
        _call(_gd.GdipFillPath, self.g, self.brush(color), path)
        return bounds.w*sx

    def background(self, width, height, radius):
        a, b = (0x152d4c, 0x1d203d) if self.dark else (0xd7efff, 0xebe8ff)
        tint = self.gradient((0,0), (width,height), self.alpha << 24 | a, self.alpha << 24 | b)
        rim = 0x64dbeeff if self.dark else 0xb8ffffff
        border = ((rim >> 24)*self.alpha//255 << 24) | (rim & 0xffffff)
        self.capsule(.5,.5,width-1,height-1,radius,tint,border)

    def source(self, name, kind):
        color = self.dim
        if kind == 'Wi-Fi':
            self.line([(13,17),(16,15),(20,14),(24,15),(27,17)],color)
            self.line([(15.5,19.5),(18,18),(20,17.7),(22,18),(24.5,19.5)],color)
            self.line([(18,22),(20,21.2),(22,22)],color)
            self.dot(20,24.6,1,color)
        elif kind == 'USB 共享':
            self.line([(20,24),(20,13),(18,15),(20,13),(22,15)],color)
            self.line([(15,18),(15,20),(20,23),(25,19),(25,16)],color)
            self.dot(15,17,1.6,color)
            self.dot(25,16,1.6,color)
            self.dot(20,25,1.8,color)
        elif kind == '有线':
            self.line([(13,14),(27,14),(27,23),(23,23),(23,25),(17,25),(17,23),(13,23),(13,14)],color)
            for x in (17,20,23):
                self.line([(x,17),(x,19)],color)
        else:
            self.line([(13,20),(16,20),(18,14),(21,24),(23,18),(25,20),(27,20)],color)
        title = ' · '.join(filter(None, (kind, name))) if name else '等待网络'
        title = ' '.join(title[:256].replace('\0',' ').split()) or '等待网络'
        self.text(title, 33, 19, 12, color, 113, label=True, bold=True)

    def chart(self, rows):
        peak = max(1024, *(max(row) for row in rows if row))
        for index, color in enumerate((self.down,self.up)):
            points = []
            for n, row in enumerate(rows):
                if row is not None:
                    points.append((216-(len(rows)-n-1)*60/29, 26-14*row[index]/peak))
                if row is None or n == len(rows)-1:
                    if len(points) >= 2:
                        area = points+[(points[-1][0],28),(points[0][0],28)]
                        pts = (_Point*len(area))(*(_Point(*p) for p in area))
                        _call(_gd.GdipFillPolygon, self.g, self.brush(color & 0x2fffffff), pts,len(pts),0)
                        self.line(points,color,1.35)
                    if points:
                        self.dot(*points[-1],1.8,color)
                    points.clear()

    def header(self, name, kind, rows, scale, fade):
        """The header clears the path before the two rates slide into place."""
        if fade <= 0:
            return
        self.fade = fade
        _call(_gd.GdipScaleWorldTransform, self.g, F(scale), F(scale), 0)
        self.source(name, kind if name else '')
        if rows and rows[-1]:
            self.chart(rows)
        elif name:
            self.text('采集中', 172, 19, 11.5, self.dim, 45, label=True)
        for x in (229, 233):
            for y in (15, 19, 23):
                self.dot(x, y, 1.1, self.dim)

    def reading(self, left, y, value, up, amount, cell):
        color = self.up if up else self.down
        radius = _mix(11, 7.5, amount)
        x = left + radius
        self.dot(x, y, radius, color & 0x24ffffff)
        dy = _mix(5, 3.8, amount) * (-1 if up else 1)
        dx = _mix(4, 3, amount)
        stroke = _mix(2, 1.75, amount)
        self.line([(x, y-dy), (x, y+dy)], color, stroke)
        self.line([(x-dx, y+dy*.2), (x, y+dy), (x+dx, y+dy*.2)], color, stroke)
        number, unit = _rate(value)
        # Scale the same glyph outlines across frames. Decimal points and units
        # stay attached to their reading even when the two rows cross columns.
        number_x = x + radius + _mix(4, 3, amount)
        width = self.text(number, number_x, y, 20, self.ink, _mix(46, 32, amount),
                          bold=True, zoom=_mix(1, .78, amount))
        if unit:
            unit_x = number_x + width + _mix(4, 2.5, amount)
            self.text(unit, unit_x, y+_mix(3, 1.3, amount), 11.5, self.dim,
                      left+cell-unit_x, bold=True, zoom=_mix(1, .91, amount))

    def rates(self, now, width, height, vertical, p):
        # Narrow the groups first, then separate them vertically. By the time
        # the two bounding boxes overlap horizontally, their rows are apart.
        amount = _phase(p, 0, .36) if vertical else p
        cell = _mix(105, 80 if vertical else 77, amount)
        inset = _mix(12, 7, amount)
        if vertical:
            mid = height/2 + 13*(1-_phase(p, 0, .49))
            offset = 10*_phase(p, .13, .45)
            divider = 1-_phase(p, 0, .29)
        else:
            mid = _mix(51, 15, p)
            offset = 0
            divider = 1
        if divider:
            half = _mix(9.5, 7.5, amount)
            self.line([(width/2, mid-half), (width/2, mid+half)],
                      _fade(self.dim & 0x3fffffff, divider), 1, halo=False)
        self.reading(inset, mid-offset, now[0] if now else None, False, amount, cell)
        self.reading(width-inset-cell, mid+offset, now[1] if now else None, True, amount, cell)


def paint(buffer, width, height, look, name, kind, samples, edge='', progress=None):
    """Draw one frame. Progress runs from expanded (0) to docked (1)."""
    if not buffer or width <= 0 or height <= 0:
        raise ValueError('invalid speed meter bitmap')
    _start()
    p = 0 if not edge else 1 if progress is None else max(0, min(1, progress))
    vertical = edge in ('left', 'right')
    full = (248, 76)
    logical = tuple(_mix(a, b, p) for a, b in zip(full, compact_size(edge))) if p else full
    with ExitStack() as stack:
        c = _Canvas(stack, buffer, width, height, logical, look)
        c.background(*logical, _mix(11, 10 if vertical else 14, p))
        rows = [row if row and len(row) == 2 and all(math.isfinite(n) and n >= 0 for n in row)
                else None for row in list(samples)[-30:]] if name else []
        c.rates(rows[-1] if rows else None, *logical, vertical, p)
        c.header(name, kind, rows, logical[0]/248, 1-_phase(p, 0, .31 if vertical else .48))
