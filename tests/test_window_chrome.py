"""Check composition switches without touching the real HWND or the network."""
import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace
import window_chrome as wc


class ChromeTests(unittest.TestCase):
    def setUp(self):
        c = self.frame = object.__new__(wc.WindowChrome)
        c.integrated, c.hwnd, c.refresh = True, 123, True
        c.request, c.mode = None, 'wall'
        c._set, c._clear = Mock(return_value=True), Mock(return_value=True)
        self.extend = self.enterContext(patch.object(wc, '_extend', return_value=0))
        self.permission = self.enterContext(patch.object(wc, 'system_allows_glass', return_value=True))
        self.enterContext(patch.object(wc.sys,'getwindowsversion', return_value=SimpleNamespace(build=22631)))

    def test_acrylic_never_extends_caption_into_the_app(self):
        for mode in ('clear','acrylic','wall','acrylic'):
            self.frame.apply(mode,False,True,50)
            self.assertEqual(self.frame.mode,mode)
        for call in self.extend.call_args_list:
            margin=wc.C.cast(call.args[1],wc.C.POINTER(wc.Margins)).contents
            self.assertEqual((margin.left,margin.top,margin.right,margin.bottom),(0,0,0,0))

    def test_slider_changes_tint_without_rebuilding_the_native_surface(self):
        c=self.frame
        c.apply('acrylic',False,True,0)
        self.assertEqual(c.mode,'clear')
        clear_calls = c._set.call_count
        for amount in (1, 5, 10):
            c.apply('acrylic',False,True,amount)
            self.assertEqual(c.mode,'clear')
        self.assertEqual(c._set.call_count,clear_calls)
        c.apply('acrylic',False,True,11)
        self.assertEqual(c.mode,'acrylic')
        calls = c._set.call_count
        for amount in (20,50,70,100,11):
            c.apply('acrylic',False,True,amount)
        self.assertEqual(c._set.call_count,calls)
        c.apply('acrylic',False,True,0)
        self.assertEqual(c.mode,'clear')

    def test_policy_and_webview_fallback(self):
        self.frame.apply('acrylic',True,False)
        self.assertEqual(self.frame.mode,'wall')
        self.permission.return_value=False
        self.frame.apply('acrylic',True,True)
        self.assertEqual(self.frame.mode,'wall')
        self.permission.return_value=True
        self.frame.refresh=True
        self.frame.apply('acrylic',True,True)
        self.assertEqual(self.frame.mode,'acrylic')
