import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from tray_panel import placement
from tray_control import TrayControl
from test_tray_model import ui


class TrayCoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.app=a=ui(headless=True, tray=Mock(), root=Mock(),
                      show_window=Mock(), tray_navigate=Mock(), begin=Mock(),
                      request_stop=Mock(), cancel_startup_monitor=Mock(),
                      status_text=Mock(), update_buttons=Mock(), exit_app=Mock())
        self.control=TrayControl(a)

    def test_fallback_opens_at_requested_coordinates(self):
        self.control.event(('popup',-364,-12))
        self.app.tray.fallback.assert_called_once_with(-364,-12)
        s=self.app.tray.update.call_args.args[0]
        self.assertEqual(s['toggle'],'start')
        self.control.event(('command','logs',s['epoch']))
        self.app.show_window.assert_called_once()
        self.app.tray_navigate.assert_called_once_with('logs')

    def test_epoch_survives_traffic_but_not_worker_replacement(self):
        a=self.app
        a.worker,a.task_kind=object(),'monitor'
        old=a.worker
        previous=self.control.sync()['epoch']
        a.traffic_chart.samples.append((10,14))
        self.assertEqual(self.control.sync()['epoch'],previous)
        a.worker=object()
        self.control.event(('command','stop',previous))
        self.assertIsNot(a.worker,old)
        self.app.request_stop.assert_not_called()

    def test_click_during_fast_stop_cannot_restart(self):
        a=self.app
        a.worker,a.task_kind=object(),'monitor'
        a.request_stop.side_effect=a.stop.set
        with patch('tray_control.time.monotonic',return_value=100):
            epoch=self.control.sync()['epoch']
            self.control.event(('command','stop',epoch))
            self.control.event(('command','stop',epoch))
            a.request_stop.assert_called_once()
            a.worker=None
            self.control.event(('command','start',self.control.sync()['epoch']))
            a.begin.assert_not_called()
        with patch('tray_control.time.monotonic',return_value=101):
            self.control.event(('command','start',self.control.sync()['epoch']))
            a.begin.assert_called_once_with('monitor')

    def test_cancel_only_applies_to_delayed_start(self):
        self.app.startup_pending=True
        self.control.event(('command','cancel',self.control.sync()['epoch']))
        self.app.cancel_startup_monitor.assert_called_once()
        self.app.request_stop.assert_not_called()

    def test_menu_does_not_leave_secondary_display(self):
        for work,pt in [((-1280,0,0,1000),(-12,1024)),((0,-960,1600,0),(30,-961)),
                        ((0,0,1024,640),(1000,633)),((0,0,320,400),(0,240))]:
            x,y,w,h=placement(*pt,work)
            self.assertTrue(work[0]<=x<x+w<=work[2] and work[1]<=y<y+h<=work[3])
