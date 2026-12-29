"""Non-interactive meter tests. Never create a desktop window or a network client."""
import ctypes as C
from unittest import TestCase, mock

from glass_app import Desktop
import speed_native
from speed_panel import placement, valid_point, avoid_drawer
from speed_paint import paint
from speed_dock import compact_size, EDGES, handle_rect


class SpeedPositionTests(TestCase):
    def test_defaults_are_opt_in(self):
        prefs = Desktop.safe_look(dict(frost=1, backdrop='acrylic', dark=True))
        self.assertEqual((prefs['speedEnabled'], prefs['speedTopmost'], prefs['speedPosition']),
                         (False, True, None))
        self.assertEqual((prefs['frost'], prefs['backdrop'], prefs['dark']), (1, 'acrylic', True))
        self.assertEqual(placement(None, (0, 0, 1920, 1040)), (1654, 946, 248, 76))

    def test_secondary_screen_restores_negative_coordinates(self):
        prefs = Desktop.safe_look(dict(speedEnabled=True, speedTopmost=False, speedPosition=[-1440,-35]))
        self.assertTrue(prefs['speedEnabled'])
        self.assertFalse(prefs['speedTopmost'])
        self.assertEqual(placement(prefs['speedPosition'], (-1920, -180, 0, 900), 1.5),
                         (-1440, -35, 372, 114))

    def test_unplug_and_different_taskbar_edges(self):
        area = (56, 32, 1600, 900)
        self.assertEqual(placement((-1690, -48), area)[:2], (56, 32))
        self.assertEqual(placement((1900, 1090), area)[:2], (1352, 824))
        self.assertEqual(placement((0, 0), (0, 0, 175, 70)), (0, 0, 175, 70))

    def test_malformed_preferences_and_move_messages(self):
        for point in ([True, False], [0], 99, [0,3,4], 'xx', [0,0.5], [10**12,1], [None,0]):
            self.assertFalse(valid_point(point))
            pref = Desktop.safe_look(dict(speedEnabled='false', speedPosition=point))
            self.assertIsNone(pref['speedPosition'])
            self.assertFalse(pref['speedEnabled'])

    def test_large_preview_leaves_both_sliders_accessible(self):
        area = 0,0,1280,720
        drawer = 750,0,1280,720
        anchor = placement(None,area,1,200)
        preview = avoid_drawer(anchor,area,drawer)
        self.assertEqual(preview[0]+preview[2],drawer[0])
        self.assertEqual(avoid_drawer(anchor,area,None),anchor)
        self.assertEqual(avoid_drawer(preview,area,drawer),preview)

    def test_size_scales_pixels_but_not_gap_or_drag(self):
        desktop = (0,0,1920,1040)
        self.assertEqual(placement(None,desktop,1,60),(1753,976,149,46))
        self.assertEqual(placement(None,desktop,1.5,200),(1149,785,744,228))
        self.assertEqual(placement((1850,1000),desktop,1,200),(1424,888,496,152))
        self.assertEqual(placement((-1200,10),(-1600,0,0,900),1,150),(-1200,10,372,114))

    def test_widgets_keep_existing_appearance_by_default(self):
        for prefs in ({},{'speedSize': 0, 'speedTransparency':True},
                      {'speedSize':105.5, 'speedTransparency':-100}):
            clean = Desktop.safe_look(prefs)
            self.assertEqual((clean['speedSize'],clean['speedTransparency']),(100,0))
        clean = Desktop.safe_look(dict(speedSize=175,speedTransparency=99, frost=57, speedEnabled=True))
        self.assertEqual((clean['speedSize'],clean['speedTransparency'],clean['frost']),(175,85,57))
        self.assertTrue(clean['speedEnabled'])

    def test_dragging_with_panel_off_previews_without_changing_mode(self):
        app = Desktop.__new__(Desktop)
        app.disposed = app.closing = app.headless = False
        app.loaded = app.host = True
        app.root, app.create_speed_panel = mock.Mock(), mock.Mock()
        app.speed_panel = app.preview_timer = app._look_timer = None
        app.look = app.safe_look(dict(frost=33,speedTopmost=False,speedPosition=[88,102]))
        first = app.look.copy()
        for size,percent in [(60,85),(200,0),(135,28)]:
            app.adjust_speed(dict(speedSize=size,speedTransparency=percent))
        self.assertEqual(app.look, dict(first,speedSize=135,speedTransparency=28))
        app.create_speed_panel.assert_called_once()
        panel = app.speed_panel
        self.assertEqual(panel.adjust.call_count,2)
        panel.ready=True
        panel.holding_slider.return_value=False
        app.finish_speed_preview()
        panel.close.assert_called_once()
        self.assertIsNone(app.speed_panel)

    def test_invalid_slider_values_never_create_a_window(self):
        for size, transparency in [(0,50),(101,40),(90.0,0),(60,True),(50,255),(100,-1),(200,86)]:
            with self.assertRaises(ValueError):
                Desktop.adjust_speed(None,dict(speedSize=size,speedTransparency=transparency))


class SpeedPaintTests(TestCase):
    """Inspect the same premultiplied BGRA bytes that Windows receives."""

    def draw(self, width, height, percent=85, dark=False, edge='', name='WLAN 2',
             samples=((256, 1024), None, (2048, 512), (1048576, 2048)), progress=None):
        pixels = C.create_string_buffer(width * height * 4)
        look = Desktop.safe_look(dict(dark=dark, backdrop='acrylic', frost=1,
                                      speedTransparency=percent))
        paint(C.addressof(pixels), width, height, look, name, 'Wi-Fi', samples, edge, progress)
        return pixels.raw

    def test_transparency_only_fades_background(self):
        for dark in (False, True):
            for percent, expected in ((0, 255), (50, 128), (85, 38)):
                with self.subTest(dark=dark, percent=percent):
                    data = self.draw(248, 76, percent, dark)
                    alpha = data[3::4]
                    # Empty space between the top row and the two readings.
                    self.assertAlmostEqual(alpha[34*248 + 90], expected, delta=2)
                    for label, x, y, w, h in (
                        ('down', 38, 39, 46, 23), ('up', 157, 39, 46, 23),
                        ('arrow', 17, 45, 12, 12), ('chart', 155, 10, 64, 19),
                    ):
                        peak = max(max(alpha[i*248+x:i*248+x+w]) for i in range(y, y+h))
                        self.assertGreaterEqual(peak, 250, label)

    def test_resized_transparent_bitmap_is_premultiplied(self):
        pixels = self.draw(211, 65)
        self.assertAlmostEqual(pixels[(29*211+76)*4+3], 38, delta=2)
        self.assertTrue(all(max(b, g, r) <= a+1 for b, g, r, a in zip(
            pixels[::4], pixels[1::4], pixels[2::4], pixels[3::4])))

    def test_native_publish_uses_per_pixel_alpha_at_full_window_opacity(self):
        # A real memory DC and DIB, with the final on-screen call intercepted.
        with mock.patch.object(speed_native, '_update', return_value=True) as publish:
            with speed_native.pixels(123, (-100, 30, 248, 76)) as bits:
                paint(bits, 248, 76, {'speedTransparency': 85}, 'WLAN', 'Wi-Fi', [(512, 0)])
                self.assertAlmostEqual(C.c_ubyte.from_address(bits+(34*248+90)*4+3).value,
                                       38, delta=2)
        publish.assert_called_once()
        blend, mode = publish.call_args.args[-2:]
        self.assertEqual(tuple(blend), (0, 0, 255, 1))  # AC_SRC_OVER / AC_SRC_ALPHA
        self.assertEqual(mode, 2)  # ULW_ALPHA

    def test_compact_rates_update_independently(self):
        for edge in EDGES:
            w,h = compact_size(edge)
            def parts(down,up):
                data = self.draw(w,h,edge=edge,samples=((down,up),))
                rows = [data[y*w*4:(y+1)*w*4] for y in range(h)]
                if edge in ('left','right'):
                    return data[:(h//2)*w*4], data[(h//2)*w*4:]
                return (b''.join(r[:w*2] for r in rows), b''.join(r[w*2:] for r in rows))
            idle = parts(0,0)
            down = parts(1048576,0)
            both = parts(1048576,9200)
            self.assertNotEqual(idle[0],down[0])
            self.assertEqual(idle[1],down[1])
            self.assertEqual(down[0],both[0])
            self.assertNotEqual(down[1],both[1])
            for group in both:
                alpha = group[3::4]
                self.assertGreater(sum(a>=245 for a in alpha),40)
                self.assertLess(min(alpha),20)

    def test_compact_offline_and_missing_readings_differ_from_zero(self):
        for edge in EDGES:
            size = compact_size(edge)
            missing = self.draw(*size,edge=edge,samples=(None,))
            self.assertEqual(self.draw(*size,edge=edge,name=''),missing)
            self.assertNotEqual(self.draw(*size,edge=edge,samples=((0,0),)),missing)
            self.assertEqual(self.draw(*size,edge=edge,samples=((500,1200), None)),missing)

    def test_in_between_frames_are_premultiplied_and_keep_foreground(self):
        for edge in EDGES:
            for dark in (True,False):
                for p in (.0,.15,.3,.5,.7,.85,1.):
                    _,_,w,h=handle_rect((0,0,211,65),edge,1,p)
                    data = self.draw(w,h,edge=edge,dark=dark,progress=p)
                    self.assertGreaterEqual(max(data[3::4]),250)
                    self.assertTrue(all(max(b,g,r)<=a+1 for b,g,r,a in zip(
                        data[::4],data[1::4],data[2::4],data[3::4])))
                    if p==0:
                        self.assertEqual(data,self.draw(w,h,dark=dark))
                    if p==1:
                        self.assertEqual(data,self.draw(w,h,dark=dark,edge=edge))

    def test_missing_samples_and_offline_display(self):
        for name, rows in (('', ()), ('以太网 3', (None,)), ('WLAN 2', ((1024, 0), None))):
            alpha = self.draw(248, 76, name=name, samples=rows)[3::4]
            self.assertLess(alpha[34*248+90], 45)
            self.assertGreaterEqual(max(alpha), 250)
