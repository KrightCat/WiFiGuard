"""Docking geometry, persistence and native window scheduling with a simulated cursor."""
from collections import deque
from types import SimpleNamespace
from unittest import TestCase, mock

from glass_app import Desktop
from speed_dock import (DockState, EDGES, FOLD_SECONDS, LEAVE_DELAY, OPEN_SECONDS,
                        align, compact_size, handle_rect, nearest_edge)
from speed_panel import SpeedPanel, placement

AREA = (0, 0, 1920, 1040)


class GeometryTests(TestCase):
    def test_four_sides_and_threshold(self):
        for edge, point in zip(EDGES, [(12,306),(1660,306),(510,12),(510,953)]):
            self.assertEqual(nearest_edge((*point,248,76),AREA,1),edge)
        self.assertEqual(nearest_edge((15,35,248,76),AREA,1),'')
        self.assertEqual(nearest_edge((15,35,248,76),AREA,1.5),'left')
        self.assertEqual(nearest_edge(placement(None, AREA),AREA,1),'')

    def test_corner_uses_direction_of_travel(self):
        rect = (0,0,248,76)
        self.assertEqual(nearest_edge(rect,AREA,1,(-50,-10)),'left')
        self.assertEqual(nearest_edge(rect,AREA,1,(-10,-50)),'top')

    def test_mini_layout_and_default_sizes(self):
        for edge in EDGES:
            mini = (94, 46) if edge in ('left', 'right') else (180, 30)
            self.assertEqual(compact_size(edge), mini)
            for scale in (1, 1.5, 2):
                full = align(placement(None, AREA, scale), AREA, edge)
                self.assertEqual(handle_rect(full, edge, scale)[2:],
                                 tuple(round(v*scale) for v in mini))

    def test_intermediate_frames_stay_pinned_and_shrink_monotonically(self):
        for area in (AREA, (-1600,-100,-40,810), (60,50,1560,860)):
            for scale in (1, 1.25, 1.5, 2):
                for size in (60, 85, 100, 200):
                    for edge in EDGES:
                        full = align(placement(None,area,scale,size), area, edge)
                        x, y, w, h = full
                        prev_w, prev_h = w, h
                        self.assertEqual(handle_rect(full, edge, scale, 0), full)
                        for progress in (.1, .3, .5, .8, 1):
                            a, b, c, d = handle_rect(full, edge, scale, progress)
                            self.assertTrue(area[0]<=x<=a<a+c<=x+w<=area[2])
                            self.assertTrue(area[1]<=y<=b<b+d<=y+h<=area[3])
                            self.assertEqual({'left':a,'top':b,'right':a+c,'bottom':b+d}[edge],
                                             dict(zip(('left','top','right','bottom'),area))[edge])
                            offset = (2*(b-y)+d-h if edge in ('left','right')
                                      else 2*(a-x)+c-w)
                            self.assertLessEqual(abs(offset), 1)
                            self.assertLessEqual(c, prev_w)
                            self.assertLessEqual(d, prev_h)
                            prev_w, prev_h = c, d

    def test_animation_preserves_time_and_ends_without_overrun(self):
        dock = DockState()
        dock.select('left', initial=True)
        self.assertFalse(dock.moving)
        self.assertEqual(dock.progress, 1.)
        dock.observe(True, 10)
        self.assertTrue(dock.moving)
        self.assertTrue(dock.advance(10+OPEN_SECONDS*.25))
        self.assertGreater(dock.progress, .75)  # ease out from rest
        self.assertLess(dock.progress, 1.)
        dock.advance(10+OPEN_SECONDS+.01)
        self.assertEqual(dock.progress, 0.)
        self.assertFalse(dock.advance(11))
        dock.observe(False, 12)
        dock.observe(False, 13)
        dock.advance(13+FOLD_SECONDS*.25)
        self.assertGreater(dock.progress, 0.)
        self.assertLess(dock.progress, .25)
        dock.advance(14)
        self.assertEqual(dock.progress, 1.)
        self.assertFalse(dock.moving)

    def test_hover_hysteresis(self):
        dock = DockState()
        dock.select('right',initial=True)
        self.assertTrue(dock.collapsed)
        self.assertTrue(dock.observe(True,1))
        self.assertFalse(dock.observe(False,2))
        self.assertFalse(dock.observe(False,2+LEAVE_DELAY-.01))
        self.assertFalse(dock.observe(True,2.6))
        self.assertFalse(dock.observe(False,3))
        self.assertTrue(dock.observe(False,3+LEAVE_DELAY+.01))
        self.assertFalse(dock.observe(False,5))
        dock.select('')
        self.assertFalse(dock.collapsed)
        self.assertFalse(dock.observe(False,100))

    def test_legacy_preferences_and_untrusted_edge(self):
        old=Desktop.safe_look({'speedPosition':[0,80]})
        self.assertTrue(old['speedDock'])
        self.assertEqual(old['speedEdge'],'')
        for entry in (None,{},[],'north',False):
            self.assertEqual(Desktop.safe_look(dict(old,speedEdge=entry))['speedEdge'],'')
        self.assertEqual(Desktop.safe_look(dict(speedEdge='top'))['speedEdge'],'')
        self.assertEqual(Desktop.safe_look(dict(old,speedEdge='bottom'))['speedEdge'],'bottom')


class PanelTests(TestCase):
    def setUp(self):
        self.clock = self.enterContext(mock.patch('speed_panel.time')).monotonic
        self.clock.return_value = 10.
        self.area = self.enterContext(mock.patch('speed_panel.work_area',return_value=AREA))
        self.reframe = self.enterContext(mock.patch('speed_panel.win._reframe',return_value=True))
        panel = self.panel = SpeedPanel.__new__(SpeedPanel)
        app = self.app = Desktop.__new__(Desktop)
        app.look = Desktop.safe_look(dict(speedEnabled=True,speedPosition=[300,200]))
        app.headless = True
        app.settings_visible = app.closing = False
        app.preview_timer = None
        app.queue_appearance = mock.Mock()
        panel.app = app
        app.speed_panel = panel
        app.post = mock.Mock()
        panel._inbox = deque()
        panel._input_timer = None
        panel.window = mock.Mock()
        self.capture = self.enterContext(mock.patch('speed_panel.native.capture'))
        self.enterContext(mock.patch('speed_panel.native.default_message', return_value=0))
        self.enterContext(mock.patch('speed_panel.native.metrics', return_value=1))
        self.enterContext(mock.patch('speed_panel.native.captured', return_value=None))
        panel.top = app.root = mock.Mock()
        panel._draw = mock.Mock()
        panel._menu_open = panel._user_moved = False
        panel.hwnd = 123
        panel.ready = True
        panel.closed = False
        panel.scale = lambda: 1
        panel.dock = DockState()
        panel.rect = panel.pinned = panel.drag = panel._hover_timer = None

    def drag(self, dx, dy):
        x, y, width, height = self.panel.rect
        start = (x + width//2, y + height//2)
        end = (start[0]+dx, start[1]+dy)
        self.panel._drag('dragStart',start)
        self.panel._drag('dragMove',end)
        self.panel._drag('dragEnd',end)

    def test_drag_uses_native_pixels_and_saves_once(self):
        p = self.panel
        p.scale = lambda: 1.5
        p._place([300, 200])
        self.assertEqual(p.rect, (300, 200, 372, 114))
        p._draw.reset_mock()
        p._drag('dragMove', (6, 2))
        self.assertEqual(p.rect[:2], (300, 200))
        p._drag('dragStart', (420, 212))
        p._drag('dragMove', (440, 216))
        self.assertEqual(p.rect[:2], (320, 204))
        self.reframe.assert_called_with(p.hwnd, None, 320, 204, 0, 0, 0x15)
        p._draw.assert_not_called()
        self.app.queue_appearance.assert_not_called()
        p._drag('dragEnd', (380, 208))
        p._drag('dragEnd', (381, 209))
        p._drag('dragMove', (391, 219))
        self.assertEqual(self.app.look['speedPosition'], [260, 196])
        self.assertEqual(p.rect[:2], (260, 196))
        self.app.queue_appearance.assert_called_once()

    def test_no_raise_on_sample_or_move(self):
        p = self.panel
        p._place((10,20))
        self.assertEqual(self.reframe.call_args.args[1], -1)
        self.assertTrue(self.reframe.call_args.args[-1] & 0x10)
        p._place((10,20))
        self.assertEqual(self.reframe.call_count, 1)
        self.app.look['speedTopmost'] = False
        p._place((10,20))
        self.assertEqual(self.reframe.call_args.args[1], -2)
        p._place((30,40))
        self.assertTrue(self.reframe.call_args.args[-1] & 0x04)

    def test_small_click_motion_does_not_move_or_save(self):
        p = self.panel
        p.scale = lambda: 1.5
        p._place([300, 200])
        self.reframe.reset_mock()
        self.drag(0, 0)
        self.drag(3, 1)
        self.assertIsNone(p.drag)
        self.assertEqual(p.rect[:2], (300, 200))
        self.reframe.assert_not_called()
        self.app.queue_appearance.assert_not_called()

    def test_cross_monitor_keeps_grab_offset_until_release(self):
        self.area.side_effect = lambda pt: AREA if pt[0] < 1920 else (1920, 0, 3840, 1040)
        p = self.panel
        p._place([300, 200])
        p._drag('dragStart', (424, 238))
        for x in (1919, 1920, 1921):
            p._drag('dragMove', (x, 238))
            self.assertEqual(p.rect, (x-124, 200, 248, 76))
        p._drag('dragEnd', (1921, 238))
        self.assertEqual(p.rect, (1920, 200, 248, 76))
        self.assertEqual(self.app.look['speedEdge'], 'left')
        self.assertEqual(self.app.look['speedPosition'], [1920, 200])

    def test_negative_coordinates_at_custom_size(self):
        self.area.side_effect = lambda pt: AREA if pt[0] >= 0 else (-1920, -120, 0, 920)
        self.app.look.update(speedSize=85, speedTransparency=85)
        p = self.panel
        p._place([300, 200])
        p._drag('dragStart', (400, 220))
        p._drag('dragMove', (-1, 120))
        self.assertEqual(p.rect, (-101, 100, 211, 65))
        p._drag('dragEnd', (-1, 120))
        self.assertEqual(self.app.look['speedPosition'], [-211, 100])
        self.assertEqual(self.app.look['speedEdge'], 'right')

    def test_cancel_drag_restores_saved_location(self):
        p = self.panel
        p._place([300, 200])
        p._drag('dragStart', (335, 226))
        p._drag('dragMove', (981, 290))
        p._cancel_drag()
        p._drag('dragEnd', (988, 290))
        self.assertIsNone(p.drag)
        self.assertEqual(p.rect, (300, 200, 248, 76))
        self.app.queue_appearance.assert_not_called()

    def test_user_drag_overrides_drawer_avoidance(self):
        app, p = self.app, self.panel
        app.settings_visible = True
        app.root.winfo_viewable.return_value = True
        app.root.winfo_rootx.return_value = app.root.winfo_rooty.return_value = 0
        app.root.winfo_width.return_value = 1920
        app.root.winfo_height.return_value = 1040
        p._place([300, 200])
        self.drag(1050, 0)
        self.assertEqual(p.rect[:2], (1350, 200))
        p._place(app.look['speedPosition'])
        self.assertEqual(p.rect[:2], (1350, 200))
        app.settings_visible = False
        p._place(app.look['speedPosition'])
        self.assertEqual(p.rect[:2], (1350, 200))

    def test_dpi_change_rescales_grab_point_only_on_release(self):
        p = self.panel
        p._place([300, 200])
        p._drag('dragStart', (400, 220))
        p.scale = lambda: 1.5
        p._drag('dragMove', (600, 320))
        self.assertEqual(p.rect, (500, 300, 248, 76))
        p._drag('dragEnd', (600, 320))
        self.assertEqual(p.rect, (450, 290, 372, 114))
        self.assertEqual(self.app.look['speedPosition'], [450, 290])

    def test_poll_finishes_missing_button_up_once(self):
        p = self.panel
        p._place([300, 200])
        p._cursor = mock.Mock(return_value=(560, 264))
        with mock.patch('speed_panel.native.capture'), \
             mock.patch('speed_panel.native.metrics', return_value=1), \
             mock.patch('speed_panel.win._pressed', return_value=0):
            p._begin((400, 220))
            p._poll_drag()
            p._poll_drag()
        self.assertEqual(self.app.look['speedPosition'], [460, 244])
        self.app.queue_appearance.assert_called_once()
        self.assertIsNone(p.drag)
        self.assertIsNone(p._input_timer)

    def emit(self, msg, point=(422, 230)):
        """Run only the raw Win32 entrypoint and guard against reentrant Tk."""
        p = self.panel
        x, y = point
        lp = ((x-p.rect[0]) & 0xffff) | (((y-p.rect[1]) & 0xffff) << 16)
        p._cursor = mock.Mock(return_value=point)
        calls = list(p.top.mock_calls)
        p._message(p.hwnd, msg, int(msg in (0x201, 0x200)), lp)
        self.assertEqual(p.top.mock_calls, calls, f'Tk call in WNDPROC {msg:#x}')

    def test_raw_click_queues_both_edges_without_tk_or_persistence(self):
        p = self.panel
        p._place([300, 200])
        self.app.headless = False
        self.app.settings_visible = True
        p._hover_timer = 'hover'
        self.assertEqual(p._message(p.hwnd, 0x21, 0, 0), 3)
        self.emit(0x201)
        self.emit(0x202)
        self.assertIsNone(p.drag)
        self.capture.assert_called_once_with(p.hwnd)
        self.assertEqual([e[0] for e in p._inbox], [0x201, 0x202])
        self.app.queue_appearance.assert_not_called()
        p._drain_input()
        self.assertIsNone(p.drag)
        self.assertFalse(p._inbox)
        self.assertEqual(p.rect, (300, 200, 248, 76))
        self.app.queue_appearance.assert_not_called()

    def test_move_burst_coalesces_but_keeps_release_and_next_press(self):
        p = self.panel
        p._place([300, 200])
        self.reframe.reset_mock()
        p._draw.reset_mock()
        self.emit(0x201, (400, 220))
        for i in range(1, 301):
            self.emit(0x200, (400+i, 220+i))
        self.emit(0x202, (702, 522))
        self.assertEqual([e[0] for e in p._inbox], [0x201, 0x200, 0x202])
        self.assertEqual(p._inbox[1][1], (700, 520))
        self.reframe.assert_not_called()
        self.app.queue_appearance.assert_not_called()
        p._drain_input()
        self.assertEqual(self.app.look['speedPosition'], [602, 502])
        self.app.queue_appearance.assert_called_once()
        self.assertIsNone(p.drag)
        self.emit(0x201, (640, 540))
        self.emit(0x200, (600, 500))
        p._drain_input()
        self.assertEqual(p.rect[:2], (562, 462))
        self.emit(0x202, (600, 500))
        p._drain_input()
        self.assertEqual(self.app.queue_appearance.call_count, 2)

    def test_capture_loss_and_poll_do_not_duplicate_release(self):
        p = self.panel
        p._place([300, 200])
        self.emit(0x201, (400, 220))
        p._drain_input()
        self.emit(0x215, (552, 274))  # WM_CAPTURECHANGED
        p._drain_input()
        with mock.patch('speed_panel.win._pressed', return_value=0):
            p._poll_drag()
        self.emit(0x202, (555, 276))
        p._drain_input()
        self.assertIsNone(p.drag)
        self.app.queue_appearance.assert_called_once()
        self.assertEqual(self.app.look['speedPosition'], [452, 254])

    def test_cancelmode_discards_drag_before_late_release(self):
        p = self.panel
        p._place([300, 200])
        self.emit(0x201, (400, 220))
        self.emit(0x200, (560, 264))
        p._drain_input()
        self.assertEqual(p.rect[:2], (460, 244))
        self.emit(0x1f)  # WM_CANCELMODE
        self.emit(0x202, (566, 277))
        p._drain_input()
        self.assertIsNone(p.drag)
        self.assertEqual(p.rect[:2], (300, 200))
        self.app.queue_appearance.assert_not_called()

    def test_double_click_and_close_are_deferred(self):
        app, p = self.app, self.panel
        app.hide_speed, app.show_window = mock.Mock(), mock.Mock()
        p._place([300, 200])
        self.emit(0x203)
        app.show_window.assert_not_called()
        p._drain_input()
        app.show_window.assert_called_once()
        app.root.focus_force.assert_called_once()
        self.emit(0x10)
        app.hide_speed.assert_not_called()
        p._drain_input()
        app.hide_speed.assert_called_once()

    def test_cancel_right_click_menu_leaves_widget_open(self):
        app, p = self.app, self.panel
        app.hide_speed = mock.Mock()
        p._place([300, 200])
        with mock.patch('speed_panel.native.choose', return_value=0) as menu:
            self.emit(0x205)
            menu.assert_not_called()
            p._drain_input()
            menu.assert_called_once_with(p.hwnd, (422, 230), app.look)
        self.assertFalse(p._menu_open)
        app.hide_speed.assert_not_called()
        app.queue_appearance.assert_not_called()

    def test_close_drops_pending_input_and_cancels_timer_once(self):
        app, p = self.app, self.panel
        app.show_window = mock.Mock()
        p._place([300, 200])
        p._input_timer = 'pump'
        self.emit(0x203)
        p.close()
        p.close()
        self.assertFalse(p._inbox)
        self.assertIsNone(p._input_timer)
        p.top.after_cancel.assert_called_once_with('pump')
        p.window.close.assert_called_once()
        p._pump_input()
        app.show_window.assert_not_called()
        p.top.after.assert_not_called()

    def test_native_error_never_reenters_tk(self):
        app, p = self.app, self.panel
        p._place([300, 200])
        app.speed_failed = mock.Mock()
        p._cursor = mock.Mock(side_effect=OSError('cursor unavailable'))
        p._message(p.hwnd, 0x205, 0, 0)
        self.assertEqual(p.top.mock_calls, [])
        app.speed_failed.assert_not_called()
        self.assertEqual(list(p._inbox), [('error', 'cursor unavailable')])
        p._pump_input()
        app.speed_failed.assert_called_once()
        self.assertIn('cursor unavailable', str(app.speed_failed.call_args.args[0]))
        p.top.after.assert_not_called()

    def test_close_while_draining_drops_pending_commands(self):
        app, p = self.app, self.panel
        app.hide_speed = mock.Mock(side_effect=p.close)
        app.show_window = mock.Mock()
        p._place([300, 200])
        self.emit(0x10)
        self.emit(0x203)
        p._pump_input()
        app.hide_speed.assert_called_once()
        self.assertTrue(p.closed)
        self.assertFalse(p._inbox)
        app.show_window.assert_not_called()
        p.top.after.assert_not_called()

    def test_queued_hover_expands_only_on_drain(self):
        p = self.panel
        self.app.look.update(speedEdge='right', speedPosition=[1672, 200])
        p._place([1672, 200])
        p._draw.reset_mock()
        self.emit(0x200, (1913, 230))
        self.assertTrue(p.dock.collapsed)
        p._draw.assert_not_called()
        p._drain_input()
        self.assertFalse(p.dock.collapsed)
        self.assertTrue(p.dock.moving)
        self.assertEqual(p.rect, (1826, 215, 94, 46))
        self.advance(OPEN_SECONDS+.01)
        self.assertFalse(p.dock.moving)
        self.assertEqual(p.rect, (1672, 200, 248, 76))

    def test_pump_polls_only_during_press_and_reschedules_once(self):
        p = self.panel
        p._place([300, 200])
        self.emit(0x201, (400, 220))
        with mock.patch('speed_panel.win._pressed', return_value=0x8000):
            p._pump_input()
        self.assertIsNotNone(p.drag)
        p.top.after.assert_called_once_with(8, p._pump_input)
        self.emit(0x202, (400, 220))
        p.top.after.reset_mock()
        with mock.patch.object(p, '_poll_drag') as poll:
            p._pump_input()
        poll.assert_not_called()
        p.top.after.assert_called_once_with(16, p._pump_input)
        self.app.queue_appearance.assert_not_called()

    def test_only_explicit_hide_menu_item_closes_meter(self):
        app, p = self.app, self.panel
        app.show_window, app.hide_speed = mock.Mock(), mock.Mock()
        app.sync_speed, app.send_snapshot = mock.Mock(), mock.Mock()
        p._place([300, 200])
        p._menu_action(0)
        app.show_window.assert_not_called()
        app.queue_appearance.assert_not_called()
        p._menu_action(1)
        app.show_window.assert_called_once()
        p._menu_action(2)
        self.assertFalse(app.look['speedTopmost'])
        p._menu_action(3)
        self.assertFalse(app.look['speedDock'])
        p._menu_action(4)
        self.assertIsNone(app.look['speedPosition'])
        self.assertTrue(app.look['speedEnabled'])
        app.hide_speed.assert_not_called()
        p._menu_action(5)
        app.hide_speed.assert_called_once()

    def start_fold(self):
        """Right-docked and about to start folding, with deterministic timing."""
        p = self.panel
        p._place([300,200])
        self.drag(1364, 0)
        self.app.queue_appearance.reset_mock()
        p._pointer_inside = lambda: False
        self.clock.return_value = 10
        p._check_hover()
        self.clock.return_value += LEAVE_DELAY + .01
        p._check_hover()
        self.assertTrue(p.dock.collapsed)
        self.assertTrue(p.dock.moving)
        self.assertEqual(p.rect, (1672, 200, 248, 76))

    def advance(self, delta):
        self.clock.return_value += delta
        self.panel._animate(self.clock.return_value)

    def test_hover_reverses_from_visible_frame_without_jumping(self):
        self.start_fold()
        p = self.panel
        self.advance(FOLD_SECONDS/2)
        self.assertAlmostEqual(p.dock.progress, .5)
        middle = p.rect
        self.assertEqual(middle, (1749, 207, 171, 61))
        self.emit(0x200, (1913, 230))
        self.assertTrue(p.dock.collapsed)
        p._drain_input()
        self.assertFalse(p.dock.collapsed)
        self.assertTrue(p.dock.moving)
        self.assertEqual(p.rect, middle)
        self.advance(OPEN_SECONDS/4)
        self.assertGreater(p.rect[2], middle[2])
        self.assertEqual(p.rect[0]+p.rect[2], AREA[2])
        self.advance(OPEN_SECONDS/2)
        self.assertFalse(p.dock.moving)
        self.assertEqual(p.rect, (1672, 200, 248, 76))
        self.app.queue_appearance.assert_not_called()

    def test_mid_animation_drag_grabs_full_size_and_stops_motion(self):
        self.start_fold()
        p = self.panel
        self.advance(.09)
        self.emit(0x201, (1900, 230))
        p._drain_input()
        self.assertFalse(p.dock.moving)
        self.assertEqual(p.rect, (1672, 200, 248, 76))
        self.emit(0x200, (1500, 210))
        p._drain_input()
        self.advance(1.)
        self.assertEqual(p.rect, (1272, 180, 248, 76))
        self.emit(0x202, (1500, 210))
        p._drain_input()
        self.assertEqual(self.app.look['speedEdge'], '')
        self.app.queue_appearance.assert_called_once()

    def test_menu_settles_partial_open_before_show(self):
        p = self.panel
        self.app.look.update(speedEdge='right', speedPosition=[1672, 200])
        p._place([1672, 200])
        self.emit(0x200, (1900, 230))
        p._drain_input()
        self.advance(.05)
        self.assertTrue(p.dock.moving)
        observed = []
        def choose(point):
            observed.append((point, p.rect, p.dock.moving))
            return 0
        p._choose = choose
        self.emit(0x205, (1900, 230))
        self.assertFalse(observed)
        p._drain_input()
        self.assertEqual(observed, [((1900, 230), (1672, 200, 248, 76), False)])
        self.assertFalse(p._menu_open)
        self.app.queue_appearance.assert_not_called()

    def test_disabled_motion_is_immediate_in_both_directions(self):
        p = self.panel
        self.app.look.update(animate=False, speedPosition=[1672, 200], speedEdge='right')
        p._place([1672, 200])
        self.emit(0x200, (1900, 230))
        p._drain_input()
        self.assertFalse(p.dock.moving)
        self.assertEqual(p.rect, (1672, 200, 248, 76))
        p._pointer_inside = lambda: False
        p._check_hover()
        self.clock.return_value += LEAVE_DELAY + .01
        p._check_hover()
        self.assertFalse(p.dock.moving)
        self.assertEqual(p.rect, (1826, 215, 94, 46))

    def test_samples_and_dpi_change_preserve_animation_clock_and_anchor(self):
        self.start_fold()
        p = self.panel
        self.advance(FOLD_SECONDS/2)
        mid = p.rect
        for _ in range(3):
            p.update()
            self.assertEqual(p.rect, mid)
        p.scale = lambda: 1.5
        p.update()
        self.assertAlmostEqual(p.dock.progress, .5)
        self.assertEqual(p.rect, handle_rect((1548, 200, 372, 114), 'right', 1.5, p.dock.progress))
        self.advance(FOLD_SECONDS/2 + .01)
        self.assertFalse(p.dock.moving)
        self.assertEqual(p.rect, (1779, 222, 141, 69))
        self.assertEqual(self.app.look['speedPosition'], [1672, 200])
        self.app.queue_appearance.assert_not_called()

    def test_settings_preview_and_reset_cancel_motion(self):
        self.start_fold()
        p = self.panel
        self.advance(.06)
        self.app.preview_timer = 1
        p.adjust()
        self.assertFalse(p.dock.moving)
        self.assertEqual(p.rect, (1672, 200, 248, 76))
        self.assertEqual(self.app.look['speedEdge'], 'right')
        self.app.preview_timer = None
        p.adjust()
        self.assertFalse(p.dock.moving)
        p._check_hover()
        self.clock.return_value += LEAVE_DELAY + .01
        p._check_hover()
        self.advance(.06)
        self.assertTrue(p.dock.moving)
        self.app.save_speed_position(None)
        p.reset_drag()
        p.adjust()
        self.advance(1.)
        self.assertFalse(p.dock.moving)
        self.assertEqual(p.dock.edge, '')
        self.assertEqual(p.rect, placement(None, AREA))

    def test_close_mid_animation_stops_all_future_frames(self):
        self.start_fold()
        p = self.panel
        self.advance(.08)
        p._input_timer = 'next-frame'
        p.close()
        p._draw.reset_mock()
        self.reframe.reset_mock()
        p.top.reset_mock()
        p._pump_input()
        p.top.after.assert_not_called()
        p._draw.assert_not_called()
        self.reframe.assert_not_called()

    def test_compact_meter_paints_live_readings_and_restores_chart(self):
        p, app = self.panel, self.app
        app.traffic_kind, app.traffic_name = 'USB 共享', '以太网 3'
        app.traffic_chart = SimpleNamespace(samples=[(100, 0), (1024, 512)])
        app.look.update(speedEdge='right', speedPosition=[1672, 200])
        p._frame, p._paint = None, mock.Mock()
        del p._draw  # exercise SpeedPanel._draw with only the native surface mocked
        with mock.patch('speed_panel.native.pixels') as pixels:
            pixels.return_value.__enter__.return_value = 1
            p._place([1672, 200])
            self.assertEqual(p._paint.call_args.args[-3:], (((1024, 512),), 'right', 1.))
            app.traffic_chart.samples.append((1234, 567))
            p.update()
            self.assertEqual(p._paint.call_args.args[-3:], (((1234, 567),), 'right', 1.))
            app.traffic_chart.samples.append(None)
            p.update()
            self.assertEqual(p._paint.call_args.args[-3:], ((None,), 'right', 1.))
            self.emit(0x200, (1900, 230))
            p._drain_input()
            self.advance(OPEN_SECONDS*.999)
            last = p.rect
            self.advance(.01)
            self.assertEqual(p.rect, last)
            self.assertEqual(p._paint.call_args.args[-3:], (tuple(app.traffic_chart.samples), '', 0.))
        app.queue_appearance.assert_not_called()

    def test_drag_from_collapsed_handle_keeps_expanded_offset(self):
        p = self.panel
        self.app.look.update(speedPosition=[1672,200], speedEdge='right')
        p._place(self.app.look['speedPosition'])
        self.assertEqual(p.rect, (1826,215,94,46))
        p._drag('dragStart', (1913,238))
        p._drag('dragMove', (1750,259))
        self.assertEqual(p.rect, (1509,221,248,76))
        p._drag('dragEnd', (1750,259))
        self.assertEqual(self.app.look['speedPosition'], [1509,221])
        self.assertEqual(self.app.look['speedEdge'], '')
        self.app.queue_appearance.assert_called_once()

    def test_release_hide_hover_detach(self):
        p=self.panel
        p._place([300,200])
        self.drag(1364,0)
        self.assertEqual(p.rect,(1672,200,248,76))
        self.assertEqual(self.app.look['speedEdge'],'right')
        p._pointer_inside=lambda:False
        p._check_hover()
        self.clock.return_value += LEAVE_DELAY + .01
        p._check_hover()
        self.advance(FOLD_SECONDS+.01)
        self.assertEqual(p.rect,(1826,215,94,46))
        self.assertEqual(self.app.look['speedPosition'],[1672,200])
        p._place(self.app.look['speedPosition'])
        self.assertEqual(p.rect,(1826,215,94,46))
        p._pointer_inside=lambda:True
        p._check_hover()
        self.advance(OPEN_SECONDS+.01)
        self.assertEqual(p.rect,(1672,200,248,76))
        self.drag(-450,30)
        self.assertEqual(p.rect,(1222,230,248,76))
        self.assertEqual(self.app.look['speedEdge'],'')
        self.assertEqual(self.app.queue_appearance.call_count,2)
        self.assertTrue(all(c.args[-1] & 0x10 for c in self.reframe.call_args_list))

    def test_startup_preserves_edge_and_size_preview(self):
        p=self.panel
        self.app.look.update(speedEdge='bottom',speedPosition=[500,964])
        p._place(self.app.look['speedPosition'])
        self.assertEqual(p.rect,(534,1010,180,30))
        self.app.look.update(speedSize=200)
        self.app.preview_timer=1
        p._place(self.app.look['speedPosition'])
        self.assertEqual(p.rect,(500,888,496,152))
        self.app.preview_timer=None
        p._place(self.app.look['speedPosition'])
        self.assertEqual(p.dock.edge,'bottom')
        self.app.save_speed_position(None)
        p._place(None)
        self.assertEqual((self.app.look['speedEdge'],p.dock.edge),('',''))
        self.assertEqual(p.rect,placement(None, AREA, 1, 200))

    def test_disabled_mode_keeps_full_meter(self):
        self.app.look.update(speedDock=False)
        self.panel._place([300,200])
        self.drag(-400,0)
        self.assertEqual(self.panel.rect,(0,200,248,76))
        self.assertEqual(self.app.look['speedEdge'],'')
        self.assertIsNone(self.panel._hover_timer)

    def test_single_timer_only_while_docked(self):
        p=self.panel
        self.app.headless=False
        self.app.look.update(speedEdge='top')
        p._place([400,0])
        p._place([400,0])
        p.top.after.assert_called_once()
        self.app.look.update(speedDock=False)
        p._place([400,0])
        p.top.after_cancel.assert_called_once()
        self.assertIsNone(p._hover_timer)

    def test_covered_handle_does_not_trigger(self):
        p=self.panel
        p.rect=(0,100,94,46)
        p.hwnd=98
        def cursor(pointer):
            pointer._obj.x, pointer._obj.y = 7,118
            return True
        with mock.patch('speed_panel.win._cursor',side_effect=cursor), \
             mock.patch('speed_panel.win._at',return_value=12), \
             mock.patch('speed_panel.win._ancestor',side_effect=[41,98]):
            self.assertFalse(p._pointer_inside())
            self.assertTrue(p._pointer_inside())
