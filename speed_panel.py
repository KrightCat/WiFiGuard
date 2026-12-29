"""Non-activating, per-pixel desktop meter. Shares the main UI message loop."""
from collections import deque
import ctypes as C
from ctypes import wintypes as W
import time

import speed_native as native
from speed_paint import paint
from speed_dock import DockState, align, handle_rect, nearest_edge
import window_chrome as win


_monitor_at = win.bind(win.U, 'MonitorFromPoint', win.P, W.POINT, W.DWORD)

_dpi = win.bind(win.U, 'GetDpiForWindow', W.UINT, W.HWND) if hasattr(win.U, 'GetDpiForWindow') else None
WIDTH, HEIGHT = 248, 76


def valid_point(value):
    return (isinstance(value, (tuple, list)) and len(value) == 2
            and all(type(n) is int and abs(n) <= 1000000 for n in value))


def placement(point, area, scale=1, size=100):
    """Keep the entire widget reachable, including after monitor unplug or DPI changes."""
    left, top, right, bottom = area
    width, height = round(WIDTH * scale * size / 100), round(HEIGHT * scale * size / 100)
    gap = round(18 * scale)
    if not valid_point(point):
        point = (right - gap - width, bottom - gap - height)
    x, y = point
    return (max(left, min(x, right-width)), max(top, min(y, bottom-height)),
            min(width, right-left), min(height, bottom-top))


def avoid_drawer(rect, area, drawer):
    """Move only the on-screen preview. Never rewrite the user's drag position."""
    if not drawer:
        return rect
    x, y, width, height = rect
    left, top, right, bottom = drawer
    if x >= right or x+width <= left or y >= bottom or y+height <= top:
        return rect
    if left-width >= area[0]:
        x = left-width
    elif right+width <= area[2]:
        x = right
    elif top-height >= area[1]:
        y = top-height
    elif bottom+height <= area[3]:
        y = bottom
    return x, y, width, height


def work_area(point):
    # Virtual desktops have negative coordinates to the left/above the primary.
    if valid_point(point):
        x, y = point
        # Resizing an anchored window at a shared edge must not switch monitors.
        target = W.POINT(x, y)
        monitor = _monitor_at(target, 2)  # nearest
    else:
        monitor = _monitor_at(W.POINT(0, 0), 1)  # primary
    screen = win.Screen(size=C.sizeof(win.Screen))
    if not win._screen(monitor, C.byref(screen)):
        raise OSError('无法确定悬浮窗所在屏幕')
    r = screen.work
    return r.left, r.top, r.right, r.bottom


def work_rect(point, scale, size=100, drawer=None, edge=''):
    area = work_area(point)
    rect = align(placement(point, area, scale, size), area, edge)
    return avoid_drawer(rect, area, drawer)


class SpeedPanel:
    def __init__(self, app):
        self.app = app
        self.top = app.root
        self.ready = self.closed = False
        self._menu_open = self._user_moved = False
        self._hover_timer = self._input_timer = self._frame = None
        self._inbox = deque()
        self.rect = self.drag = self.pinned = None
        self.dock = DockState()
        self.window = native.Popup(self._message)
        self.hwnd = self.window.hwnd
        try:
            self._place(app.look['speedPosition'])
            self.ready = True
            self._input_timer = self.top.after(12, self._pump_input)
            if not app.headless:
                native.show(self.hwnd, 4)  # SW_SHOWNOACTIVATE
        except Exception:
            self.close()
            raise

    def scale(self):
        return ((_dpi(self.hwnd) if _dpi else None) or 96) / 96

    def holding_slider(self):
        return self.drag is not None or self._menu_open or (
            self.app.settings_visible and not self.app.headless and bool(win._pressed(1) & 0x8000))

    def _drawer(self):
        if not self.app.settings_visible:
            self._user_moved = False
        elif not self._user_moved and self.app.root.winfo_viewable():
            root = self.app.root
            x, y = root.winfo_rootx(), root.winfo_rooty()
            width, height = root.winfo_width(), root.winfo_height()
            return (x + round(width*.58), y, x + width, y + height)

    def _cancel_hover(self):
        if self._hover_timer is not None:
            self.top.after_cancel(self._hover_timer)
            self._hover_timer = None

    def _schedule_hover(self):
        if (not self.dock.edge or self.drag or self.closed or self.app.headless or self._menu_open):
            self._cancel_hover()
        elif self._hover_timer is None:
            self._hover_timer = self.top.after(60, self._check_hover)

    def _pointer_inside(self):
        point = W.POINT()
        if not win._cursor(C.byref(point)):
            return None
        x, y, width, height = self.rect
        return (x <= point.x < x+width and y <= point.y < y+height
                and win._ancestor(win._at(point), 2) == self.hwnd)

    def _check_hover(self):
        self._hover_timer = None
        if self.closed or self.app.closing or self.drag or self._menu_open or not self.dock.edge:
            return
        try:
            inside = self._pointer_inside()
            if inside is not None and self.dock.observe(inside, time.monotonic()):
                self._place(self.app.look['speedPosition'])
            self._schedule_hover()
        except Exception as exc:
            self.app.speed_failed(exc)

    def _expand(self, *, immediate=False):
        changed = self.dock.observe(True, time.monotonic())
        if immediate and self.dock.moving:
            # A press must use the final, stable grab point before dragging.
            self.dock.settle()
            changed = True
        if changed:
            self._place(self.app.look['speedPosition'])

    def _animate(self, now):
        if not self.closed and not self.drag and self.dock.advance(now):
            self._place(self.app.look['speedPosition'])
            if not self.dock.moving:
                # The last two frames can round to the same physical rectangle.
                self._draw()

    _paint = staticmethod(paint)

    def _draw(self):
        app, look = self.app, self.app.look
        progress = self.dock.progress
        edge = self.dock.edge if progress else ''
        # A docked meter is live, but older chart history can be ignored.
        samples = tuple(app.traffic_chart.samples)[-1 if progress == 1 else -30:]
        w, h = self.rect[2:]
        frame = (w, h, look['dark'], look['speedTransparency'], app.traffic_name,
                 app.traffic_kind, samples, edge, progress)
        if self._frame != frame:
            with native.pixels(self.hwnd, self.rect) as buffer:
                self._paint(buffer, w, h, look, app.traffic_name, app.traffic_kind, samples, edge, progress)
            self._frame = frame

    def _place(self, point):
        if self.drag is not None:
            return
        look, scale = self.app.look, self.scale()
        edge = look['speedEdge'] if look['speedDock'] else ''
        drawer = self._drawer()
        preview = (self.app.preview_timer is not None and not self._user_moved) or drawer is not None
        self.dock.select('' if preview else edge, initial=self.rect is None)
        rect = work_rect(point, scale, look['speedSize'], drawer, edge)
        if not look['animate']:
            self.dock.settle()
        rect = handle_rect(rect, self.dock.edge, scale, self.dock.progress)
        pin = look['speedTopmost'] or self.app.preview_timer is not None
        size_changed = self.rect is not None and rect[2:] != self.rect[2:]
        if pin != self.pinned or (rect != self.rect and not size_changed):
            flags = 0x10  # SWP_NOACTIVATE
            if pin == self.pinned:
                flags |= 0x04
            if not win._reframe(self.hwnd, -1 if pin else -2, *rect, flags):
                raise OSError('无法定位网速悬浮窗')
        # UpdateLayeredWindow commits geometry and content together. Resizing
        # with SetWindowPos first would expose an empty border for one frame.
        changed = rect != self.rect or pin != self.pinned
        self.rect, self.pinned = rect, pin
        if changed or self.dock.moving:
            self._draw()
        self._schedule_hover()

    def adjust(self):
        if self.ready and not self.closed and self.drag is None:
            self._place(self.app.look['speedPosition'])
            self._draw()

    update = adjust

    def _drag(self, action, point):
        # Use one Win32 coordinate space from press through release. Do not
        # multiply screen deltas by DPI, nor move the origin with every frame.
        if not valid_point(point):
            return
        if action == 'dragStart':
            self._expand(immediate=True)
            self._cancel_hover()
            self.drag = (point, self.rect, self.scale())
            self._moved = False
            return
        if self.drag is None:
            return
        (sx, sy), (left, top, w, h), scale = self.drag
        dx, dy = point[0]-sx, point[1]-sy
        if not self._moved and max(abs(dx), abs(dy)) < round(3*scale):
            if action == 'dragEnd':
                self.drag = None
                self._schedule_hover()
            return
        self._moved = True
        x, y = left+dx, top+dy
        if action == 'dragMove':
            # Stay within the outer desktop bounds, never clamp at a shared
            # display boundary. Move cached pixels without resizing or redrawing.
            bounds = getattr(self, '_desktop', None)
            if bounds:
                l, t, r, b = bounds
                x, y = max(l, min(r-w, x)), max(t, min(b-h, y))
            if (x, y) != self.rect[:2]:
                if not win._reframe(self.hwnd, None, x, y, 0, 0, 0x15):
                    raise OSError('无法移动网速悬浮窗')
                self.rect = x, y, w, h
            return
        if action == 'dragEnd':
            self.drag = None
            self._user_moved = True
            look = self.app.look
            area, final_scale = work_area(point), self.scale()
            # A DPI change can resize the widget only after release. Keep
            # the grabbed fraction of the widget anchored under the cursor.
            if final_scale != scale:
                x = point[0] - round((sx-left)*final_scale/scale)
                y = point[1] - round((sy-top)*final_scale/scale)
            rect = placement((x,y), area, final_scale, look['speedSize'])
            edge = nearest_edge(rect, area, final_scale, (dx,dy)) if look['speedDock'] else ''
            anchor = list(align(rect, area, edge)[:2])
            self.app.save_speed_position(anchor, edge)
            self._place(anchor)

    def _stop_capture(self):
        if native.captured() == self.hwnd:
            win._release()

    def reset_drag(self):
        self._inbox.clear()
        self.drag = None
        self._user_moved = False
        self._stop_capture()

    def _cancel_drag(self):
        if self.drag is not None:
            self.drag = None
            self._place(self.app.look['speedPosition'])

    def _cursor(self):
        point = W.POINT()
        if win._cursor(C.byref(point)):
            return point.x, point.y

    def _begin(self, point):
        # A single monitor can also exclude the taskbar during motion.
        if native.metrics(80) == 1:
            self._desktop = work_area(point)
        else:
            l, t, w, h = (native.metrics(k) for k in (76, 77, 78, 79))
            self._desktop = (l, t, l+w, t+h)
        self._drag('dragStart', point)

    def _finish(self, point):
        if point is None:
            self._cancel_drag()
        else:
            self._drag('dragEnd', point)
        self._stop_capture()

    def _poll_drag(self):
        # WS_EX_NOACTIVATE can lose the button-up outside our popup.
        if self.closed or self.drag is None:
            return
        point = self._cursor()
        if point is None or not (win._pressed(2 if native.metrics(23) else 1) & 0x8000):
            self._finish(point)
        else:
            self._drag('dragMove', point)

    def _menu_action(self, command):
        if self.closed or self.app.closing:
            return
        app = self.app
        if command == 1:
            app.show_window()
            app.root.focus_force()
        elif command in (2,3):
            key = 'speedTopmost' if command == 2 else 'speedDock'
            app.dispatch_glass('appearance', {key: not app.look[key]})
            app.send_snapshot()
        elif command == 4:
            app.dispatch_glass('resetSpeedPosition', {})
            app.send_snapshot()
        elif command == 5:
            app.hide_speed()

    def _choose(self, point):
        return native.choose(self.hwnd, point, self.app.look)

    def _menu(self, point):
        try:
            if not self.closed and not self.app.closing:
                self._menu_action(self._choose(point))
        except Exception as exc:
            self.app.log('悬浮窗菜单未能打开。'+str(exc)[:160])
        finally:
            self._menu_open = False
            self._schedule_hover()

    def _message(self, hwnd, msg, wp, lp):
        # WNDPROC can run inside Tcl_DoOneEvent with _tkinter's thread state
        # detached. Even after_idle/after_cancel here can abort Python on the
        # next Tcl callback. Only capture native input and enqueue plain data.
        if self.ready and not self.closed and not self.app.closing:
            try:
                if msg == 0x21:  # WM_MOUSEACTIVATE, still deliver the click
                    return 3
                if msg == 0x201 and not self._menu_open:  # left down
                    x, y = C.c_short(lp).value, C.c_short(lp >> 16).value
                    self._inbox.append((msg, (self.rect[0]+x, self.rect[1]+y)))
                    if not self.app.headless:
                        native.capture(hwnd)
                    return 0
                if msg == 0x200:  # keep only the latest move between button events
                    if not self._menu_open and (self.drag or self._inbox or self.dock.collapsed):
                        point = self._cursor()
                        if point is not None:
                            if self._inbox and self._inbox[-1][0] == msg:
                                self._inbox.pop()
                            self._inbox.append((msg, point))
                    return 0
                if msg in (0x202, 0x1F):  # left up / cancel mode
                    self._inbox.append((msg, self._cursor() if msg == 0x202 else None))
                    if native.captured() == hwnd:
                        win._release()
                    return 0
                if msg in (0x203, 0x10, 0x205):  # double-click / close / right up
                    if not self._menu_open or msg == 0x10:
                        self._inbox.append((msg, self._cursor() if msg == 0x205 else None))
                    return 0
            except Exception as exc:
                self._inbox.append(('error', str(exc)))
                return 0
        return native.default_message(hwnd, msg, wp, lp)

    def _drain_input(self):
        # Only called by the Tk loop. A command may synchronously hide and
        # destroy this panel, so do not retain or deliver events after close.
        while self._inbox and not self.closed and not self.app.closing:
            msg, point = self._inbox.popleft()
            if msg == 0x201 and not self.drag:
                self._begin(point)
            elif msg == 0x200:
                if self.drag:
                    self._drag('dragMove', point)
                elif self.dock.collapsed:
                    self._expand()
            elif msg in (0x202, 0x1F) and self.drag:
                self._finish(point)
            elif msg in (0x203, 0x10):
                self._menu_action(1 if msg == 0x203 else 5)
            elif msg == 0x205 and point is not None and not self.drag:
                self._expand(immediate=True)
                self._menu_open = True
                self._cancel_hover()
                self._menu(point)
            elif msg == 'error':
                raise RuntimeError(point)

    def _pump_input(self):
        self._input_timer = None
        if self.closed or self.app.closing:
            return
        started = time.monotonic()
        try:
            self._drain_input()
            if self.closed or self.app.closing:
                return
            if self.drag:
                self._poll_drag()
            elif self.dock.moving:
                self._animate(time.monotonic())
        except Exception as exc:
            if not self.closed:
                self.reset_drag()
                self.app.speed_failed(exc)
            return
        if not self.closed and not self.app.closing:
            # Reuse the input pump. No second animation timer can outlive a
            # reset or close, and a slow frame never leaves queued stale frames.
            delay = 8 if self.drag else 16
            if self.dock.moving:
                delay = max(1, round(16 - (time.monotonic() - started)*1000))
            self._input_timer = self.top.after(delay, self._pump_input)

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self._input_timer is not None:
            self.top.after_cancel(self._input_timer)
            self._input_timer = None
        self._cancel_hover()
        self.reset_drag()
        self.window.close()
