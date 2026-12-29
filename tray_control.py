"""One Tk-thread coordinator for both tray presenters. No worker access to Tk."""
import time

from tray_model import snapshot, can_execute

_TOGGLES = ('start','stop','cancel')


class TrayControl:
    def __init__(self, app):
        self.app = app
        self.panel = None
        self.failed = False
        self.closed = False
        self.epoch = 0
        self._previous = None
        self._signature = None
        self._blocked_until = 0
        self._opening = None
        self._timeout = None
        self._last_poll = 0

    def prepare(self):
        app = self.app
        if (self.closed or self.failed or self.panel or not getattr(app,'loaded',False)
                or not getattr(app,'host',None)):
            return
        try:
            from tray_panel import TrayPanel
            self.panel = TrayPanel(app.root,app.glass_profile,self._ready,self._click,self._error)
        except Exception as exc:
            self._error(exc)

    def sync(self, *, new=False):
        if self.closed:
            return
        app = self.app
        data = snapshot(app)
        look = getattr(app,'look',{})
        key = (id(app.worker),app.task_kind,data['toggle'],data['mode'],data['canAssess'],
               app.startup_pending,app.closing)
        if new or key != self._signature:
            self.epoch += 1
            self._signature = key
        data.update(epoch=self.epoch, version='5.18',dark=look.get('dark',False),
                    frost=look.get('frost',50),backdrop=look.get('backdrop','wall'))
        if data != self._previous:
            self._previous = data
            app.tray.update(data)
            if self.panel and self.panel.visible:
                self.panel.update(data)
        return data

    def poll(self):
        if self.closed:
            return
        # Hidden windows only need a lightweight tooltip update once a second.
        now = time.monotonic()
        if (self.panel and self.panel.visible) or now-self._last_poll >= 1:
            self._last_poll = now
            self.sync()

    def _cancel_open(self):
        if self._timeout is not None:
            self.app.root.after_cancel(self._timeout)
            self._timeout = None
        self._opening = None

    def _fallback(self):
        pos = self._opening
        self._cancel_open()
        if pos is not None and not self.closed:
            self.sync(new=True)
            self.app.tray.fallback(*pos)

    def _error(self, error):
        if self.closed:
            return
        self.failed = True
        self.app.log('托盘面板不可用，改用系统菜单。'+str(error)[:180])
        self._fallback()
        self.release_panel()

    def _ready(self):
        if self._opening is None or self.closed:
            return
        pos = self._opening
        self._cancel_open()
        try:
            self.panel.show(*pos,self.sync(new=True))
        except Exception as exc:
            self._opening = pos
            self._error(exc)

    def popup(self,x,y):
        if self.app.closing or self.closed:
            return
        self._cancel_open()
        if self.panel:
            self.panel.hide()
        if not self.app.headless and not self.app.busy():
            self.app.refresh_networks(False,quiet=True)
        self._opening = (x,y)
        self.prepare()
        if self.panel is None:
            self._fallback()
        elif self.panel.ready:
            self._ready()
        else:
            self._timeout = self.app.root.after(1600,self._fallback)

    def event(self,event):
        if self.closed:
            return
        if event == 'show':
            self._click('show',self.epoch)
        elif isinstance(event,tuple) and len(event)==3:
            if event[0]=='popup':
                self.popup(*event[1:])
            elif event[0]=='command':
                self._click(*event[1:])
        elif isinstance(event,str) and event.startswith('tray-error:'):
            self.app.log(event[11:])
            self.app.show_window()

    def _click(self,action,epoch):
        try:
            self._dispatch(action,epoch)
        except Exception:
            # A failed preference write must not leave the control waiting
            # for a worker that never started or terminate the UI event pump.
            self.app.logger.exception('托盘操作失败')
            if not self.closed:
                self.sync(new=True)
                if self.panel:
                    self.panel.hide()
                self.app.status_text.set('托盘操作未完成，请查看运行日志。')
                self.app.show_window()

    def _dispatch(self,action,epoch):
        if self.closed:
            return
        app = self.app
        if action=='dismiss':
            if self.panel and epoch==self.epoch:
                self.panel.hide()
            return
        self.sync()
        if not can_execute(app,action):
            if action in _TOGGLES:
                self.sync(new=True)
            return
        if action in _TOGGLES:
            now = time.monotonic()
            if (type(epoch) is not int or epoch != self.epoch or now < self._blocked_until):
                self.sync(new=True)
                return
            # A queued stop must never become a start if the worker already exited.
            self._blocked_until = now + .65
            if action=='cancel':
                app.cancel_startup_monitor()
                app.status_text.set('已取消本次自动启动监控')
                app.update_buttons()
            elif action=='stop':
                app.request_stop()
            else:
                app.begin('monitor')
                if not app.busy():
                    self._click('show',self.epoch)
            self.sync(new=True)
            return
        if action=='assess' and epoch!=self.epoch:
            return
        self._cancel_open()
        if self.panel:
            self.panel.hide()
        if action=='exit':
            app.exit_app()
        else:
            app.show_window()
            if action!='show':
                app.tray_navigate(action)

    def release_panel(self):
        self._cancel_open()
        if self.panel:
            self.panel.close()
            self.panel = None

    def close(self):
        self.closed = True
        self.release_panel()
