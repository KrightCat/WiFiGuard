"""Exercise both real WebView2 documents on a hidden Tk STA. No tray icon or WLAN."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from glass_app import Desktop
from tray_control import TrayControl
from tray_panel import TrayPanel

MENU = r"""
;(()=>{
let phase=0
const probe=(name,extra={})=>bridge.postMessage({action:'probe',name,...extra})
const tick=setInterval(()=>{
 if (!state) return
 const title=byId('label').textContent
 if (phase===0) {
  phase=1
  probe('initial',{ssid:byId('ssid').textContent,signal:byId('signal').textContent,
        down:byId('down').textContent,op:state.toggle,active:!toggle.disabled})
  toggle.click();toggle.click()
  probe('pressed',{locked:toggle.disabled})
 } else if (phase===1 && state.status==='正在停止'){
  phase=2
  probe('stopping',{title,locked:toggle.disabled})
 } else if (phase===2 && state.toggle==='start' && !toggle.disabled){
  phase=3
  probe('stopped',{title})
  toggle.click()
 } else if (phase===3 && state.toggle==='stop' && !toggle.disabled){
  phase=4
  probe('restarted',{title})
  document.querySelector('[data-action=logs]').click()
 } else if (phase===4 && state.testNext==='settings'){
  phase=5;document.querySelector('[data-action=settings]').click()
 } else if (phase===5 && state.testNext==='assess'){
  phase=6;document.getElementById('assess').click();clearInterval(tick)
 }
},75)
})()
"""

DASHBOARD = r"""
;(()=>{
let last=''
const tick=setInterval(()=>{
 const target=overlay==='assessment'?'assess':!$('drawer').inert && $('pref-fields') &&
       !$('pref-fields').hidden?'settings':tab===3?'logs':''
 if (target && target !== last) {
  last=target
  send('probeResult',{target})
  if (target==='assess') clearInterval(tick)
 }
},90)
})()
"""


def run(report=None):
    checks,errors,actions=[],[],[]
    def check(value,label):
        if not value:
            raise AssertionError(label)
        checks.append(label)
    def finish(error=''):
        if error:
            errors.append(str(error))
        app.root.quit()

    class Fixture(Desktop):
        def begin(self,kind,**kw):
            actions.append(kind)
            self.stop.clear()
            self.worker=object()
            self.task_kind=kind
            self.update_buttons()
        def request_stop(self):
            actions.append('stop')
            super().request_stop()
        def show_window(self):
            pass
        def on_message(self,msg):
            if msg.get('action')!='probeResult':
                return super().on_message(msg)
            target=msg.get('target')
            label={'logs':'运行日志','settings':'设置','assess':'网络评测'}[target]
            check(not menu.visible,'打开'+label+'后收起快捷面板')
            if target=='assess':
                finish()
            else:
                reveal('settings' if target=='logs' else 'assess')

    class HiddenPanel(TrayPanel):
        def receive(self,msg):
            if msg.get('action')!='probe':
                return super().receive(msg)
            name=msg['name']
            if name=='initial':
                check(msg['ssid']=='Lab-422-AP' and msg['signal']=='68%','显示模拟主用网络与信号')
                check(msg['down']=='1.00','实时流量读数')
                check(msg['op']=='stop' and msg['active'],'监控中允许停止')
            elif name=='pressed':
                check(msg['locked'] and actions==['stop'],'连按两次只停止一次')
            elif name=='stopping':
                check(msg['locked'] and '正在停止' in msg['title'],'停止中禁用操作')
                app.events.put(('done',(True,None)))
            elif name=='stopped':
                check(msg['title']=='开始监控' and not app.busy(),'工作线程结束后允许再次启动')
            elif name=='restarted':
                check(actions==['stop','monitor'] and msg['title']=='停止监控','原地重新开始监控')
                control._click('stop',first_epoch)
                check(not app.stop.is_set(),'拒绝上一轮的停止命令')

    def reveal(target):
        data=control.sync(new=True)
        menu.visible=True
        menu.host.set_visible(True)
        menu.update(dict(data,testNext=target))

    def ready():
        nonlocal first_epoch
        if not app.loaded:
            app.root.after(60,ready)
            return
        reveal('start')
        first_epoch=control.epoch

    first_epoch=0
    with TemporaryDirectory() as folder:
        from demo_fixture import seed_config
        seed_config(folder)
        app=Fixture(root_dir=folder,headless=True,test_script=DASHBOARD)
        app.root.report_callback_exception=lambda cls,exc,tb:finish(str(exc) or str(cls))
        try:
            app.tray=SimpleNamespace(update=lambda s:None,close=lambda:None)
            app.tray_control=control=TrayControl(app)
            app.admin=True
            app.worker=object()
            app.task_kind='monitor'
            app.update_buttons()
            app.apply_adapters([dict(guid='a',name='WLAN 2',index=7,state=1,ssid='Lab-422-AP',
                ipv4='192.0.2.2',description='mock',dns=(),signal=68)],from_inventory=True)
            app.apply_traffic((7,'WLAN 2'),'Wi-Fi',(1048576,1024))
            control.panel=menu=HiddenPanel(app.root,app.glass_profile,ready,control._click,finish,
                                          test_script=MENU)
            app.root.after(22500,lambda:finish('托盘测试超时 '+str(checks[-2:])))
            app.root.mainloop()
            check(app.root.state()=='withdrawn' and menu.top.state()=='withdrawn','自检全程无可见主窗口或弹窗')
            if len(checks)!=12:
                errors.append('自检项数 '+str(len(checks)))
        finally:
            app.worker=None
            app.destroy()
    if report:
        Path(report).write_text(''.join('PASS '+v+'\n' for v in checks)+
                                ''.join('FAIL '+v+'\n' for v in errors),encoding='utf-8')
    return int(bool(errors))
