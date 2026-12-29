"""Real, hidden WebView2 / Python round trip. No native connection or startup actions."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import json
import tempfile
import time
from glass_app import Desktop
from speed_panel import SpeedPanel, work_area, work_rect
import speed_native as native
from speed_dock import handle_rect, FOLD_SECONDS, OPEN_SECONDS
import window_chrome as win
from quality import QualityResult
from wifi_details import proximity

PROBE = r"""
;(()=> {
let done=false, stage=0
const checks=[]
const assert=(value,label)=>{if(!value)throw Error(label);checks.push(label)}
const report=error=>{done=true;send('probeResult',{checks,error})}
setTimeout(()=>{if(!done)report('设置与页面自测超时，阶段 '+stage+' '+($('pref-status')?.textContent||''))},25000)
const edit=(key,value)=>{
 const input=$('pref-'+key)
 input.value=value
 input.dispatchEvent(new Event('input',{bubbles:true}))
}
const drawerReady=()=>!$('drawer').inert && $('pref-fields') && !$('pref-fields').hidden
let saved=null
window.chrome.webview.addEventListener('message',e=>{
 if(e.data.type==='settings'&&e.data.saved)saved=e.data
})
const loop=setInterval(()=>{
 if(done){clearInterval(loop);return}
 try{
  if(!state.adapters)return
  if(stage===0){
   assert(location.href==='about:blank','内置本地页面')
   assert(state.window.integrated && document.body.classList.contains('integrated') &&
          !$('winControls').hidden && $('winControls').querySelectorAll('button').length===3,'Windows 标题区已并入页面')
   assert(state.appearance.backdrop==='clear' && document.body.dataset.backdrop===state.window.backdrop,'背景预设回读')
   assert(!$('windowEdges').hidden && $('windowEdges').children.length===8,'四边和四角尺寸调整区')
   assert($('networkname').textContent==='Lab-422-AP','主用网卡与当前连接')
   assert($('sig').textContent.includes('68')&&$('lat').textContent.includes('16'),'实测信号和延迟')
   assert($('trafficSource').textContent==='USB 共享 · 以太网 3','流量来源与 Wi-Fi 主用卡独立')
   assert($('down').textContent==='1.00'&&$('chart').querySelector('.stream'),'流量和实时曲线')
   assert($('rows').children.length>=2&&!$('rows').querySelector('img'),'附近网络与无线名称安全显示')
   assert($('scan').textContent.includes('WLAN'),'检测网卡')
   send('testGame',{name:'Arena'});stage=40
  }else if(stage===40&&state.game){
   assert($('scan').textContent.includes('Arena 游戏保护')&&$('scan').textContent.includes('断网先用备用网，再找 Wi-Fi 和热点'),'Arena 暂停常规换网并显示断网策略')
   assert(!state.allowed.review && !$('link').classList.contains('off')&&$('down').textContent==='1.00','Arena 暂停比较，保留主网和流量显示')
   send('testGame',{name:'Arena',standby:'准备备用 · Lab-319-AP'});stage=44
  }else if(stage===44&&state.gameStandby){
   assert($('scan').textContent.includes('准备备用')&&$('scan').querySelector('.scan-name').textContent==='Lab-319-AP','进入游戏显示正在准备的备用网络')
   send('testGame',{name:'Arena',standby:'备用就绪 · Lab-319-AP'});stage=45
  }else if(stage===45&&state.gameStandby.startsWith('备用就绪')){
   assert($('scan').textContent.includes('备用就绪')&&$('scan').textContent.includes('断网优先接管')&&$('networkname').textContent==='Lab-422-AP','备用网就绪时保留主网显示')
   send('testGame',{name:'Rally',repair:'正在检查备用网络'});stage=42
  }else if(stage===42&&state.gameName==='Rally'&&state.gameRepair){
   assert($('scan').textContent.includes('Rally 游戏保护')&&$('scan').textContent.includes('正在检查备用网络')&&!$('scan').textContent.includes('备用就绪'),'Rally 断网时恢复进度优先于备用状态')
   send('testGame',{name:'Rally',links:'takeover',repair:'',standby:'已接管 · Lab-319-AP'});stage=43
  }else if(stage===43&&!state.gameRepair&&state.gameStandby.startsWith('已接管')){
   assert(!state.allowed.review&&$('primaryLabel').textContent==='WLAN'&&$('networkname').textContent==='Lab-319-AP'&&$('link').textContent.includes('已接管')&&$('scoutLabel').textContent==='WLAN 2'&&!$('scan').textContent.includes('Lab-319-AP'),'Rally 接管网卡成为主用，备用卡不重复显示主网')
   send('testGame',{name:'Rally',standby:'备用重试 · Lab-415-AP'});stage=53
  }else if(stage===53&&state.gameStandby.startsWith('备用重试')){
   assert($('scoutLabel').textContent==='WLAN 2'&&$('scan').textContent.includes('备用重试')&&$('scan').querySelector('.scan-name').textContent==='Lab-415-AP'&&
     /最早 [1-3] 秒后试下一名/.test($('scan').textContent)&&$('networkname').textContent==='Lab-319-AP','WLAN 2 预连失败时提示网名和下一名重试间隔，保留现用网络')
   send('testGame',{name:'Rally',links:'backup',standby:'备用就绪 · Lab-329-AP'});stage=50
  }else if(stage===50&&state.gameStandby.startsWith('备用就绪')){
   assert(!state.gameRetryHint&&$('networkname').textContent==='Lab-319-AP'&&$('scoutLabel').textContent==='WLAN 2'&&$('scan').querySelector('.scan-name').textContent==='Lab-329-AP'&&$('scan').querySelector('.dial b').textContent==='63%','WLAN 2 补位第三个网络，显示对应网名和信号')
   send('testGame',{name:'Rally',links:'retake',standby:'已接管 · Lab-329-AP'});stage=51
  }else if(stage===51&&state.gameStandby.startsWith('已接管')){
   assert($('primaryLabel').textContent==='WLAN 2'&&$('networkname').textContent==='Lab-329-AP'&&$('scoutLabel').textContent==='WLAN'&&!$('scan').textContent.includes('Lab-329-AP')&&!state.activeQuality,'再次接管后两卡身份交换，不沿用原主网质量')
   send('testGame',{name:'Rally',standby:'等待候选 · 25 秒后重试'});stage=54
  }else if(stage===54&&state.gameStandby.startsWith('等待候选')){
   assert($('scoutLabel').textContent==='WLAN'&&$('scan').textContent.includes('等待候选')&&
     /^2[0-5] 秒后重试$/.test($('scan').querySelector('.scan-name').textContent)&&$('scan').textContent.includes('本轮暂无可用网络')&&
     $('scan').querySelector('.dial b').textContent==='—','WLAN 无可用候选时显示下一轮重试倒计时，不显示旧网信号')
   send('testGame',{name:'Rally',links:'refill',standby:'备用就绪 · Lab-430-AP'});stage=52
  }else if(stage===52&&state.gameStandby.startsWith('备用就绪')){
   assert(!state.gameRetryHint&&$('networkname').textContent==='Lab-329-AP'&&$('scoutLabel').textContent==='WLAN'&&$('scan').querySelector('.scan-name').textContent==='Lab-430-AP'&&$('scan').querySelector('.dial b').textContent==='49%','WLAN 再次补位，备用信息与使用中的网络独立')
   send('testGame',{name:'Rally',links:'original',usb:'手机 USB 共享'});stage=46
  }else if(stage===46&&state.usb){
   assert(!state.gameStandby&&!$('scan').textContent.includes('Lab-430-AP'),'USB 共享时清除备用网络提示')
   send('testGame',{name:'Rally',usb:'',standby:'备用就绪 · Lab-319-AP'});stage=47
  }else if(stage===47&&!state.usb&&state.gameStandby){
   send('testGame',{name:''});stage=41
  }else if(stage===41&&!state.game){
   assert(state.allowed.review && !state.gameStandby && !$('scan').textContent.includes('游戏保护'),'退出游戏恢复评测入口并清除备用状态')
   send('testGame',{name:'Arena'});stage=48
  }else if(stage===48&&state.game){
   assert(!state.gameStandby&&!state.gameRepair&&!$('scan').textContent.includes('备用就绪'),'再次进入游戏时不会沿用旧的备用网状态')
   send('testGame',{name:''});stage=49
  }else if(stage===49&&!state.game){
   $('networkname').click();stage=10
  }else if(stage===10&&$('wifiDetail')&&!$('go').disabled){
   assert($('wifiDetailName').textContent==='Lab-422-AP'&&$('wd-state').textContent.includes('WLAN 2'),'主卡名称打开对应 Wi-Fi 详情')
   assert($('wifiDetailBody').textContent.includes('192.0.2.2/24')&&$('wifiDetailBody').textContent.includes('2001:db8::8/64'),'当前网卡 IPv4 与 IPv6')
   assert(document.querySelectorAll('.wd-ap').length===2&&$('wifiDetailBody').textContent.includes('-53 dBm'),'同名接入点和无线信号')
   assert(document.querySelector('.wd-overview .wd-distance').textContent==='约 2–6 米'&&
     [...document.querySelectorAll('.wd-ap .wd-distance')].map(el=>el.textContent).join('|')==='约 2–6 米|约 15–35 米','距离按接入点分别估算')
   $('go').click();stage=11
  }else if(stage===11&&$('wifiDetail')&&!$('go').disabled){
   assert($('wifiDetailStatus').textContent.includes('11:12:02'),'只读刷新详情')
   assert(document.querySelector('.wd-overview .wd-distance').textContent==='无法估算','刷新后缺少读数时清除原距离')
   $('back').click()
   const testName=[...document.querySelectorAll('#rows .wifi-detail-name')].find(n=>n.textContent.includes('<img'))
   testName.click();stage=12
  }else if(stage===12&&$('wifiDetail')&&!$('go').disabled){
   assert(!$('veil').querySelector('img')&&$('wifiDetailName').textContent.includes('<img'),'不可信名称只显示为文字')
   assert(!$('wifiDetailBody').querySelector('.wd-ip')&&!$('wifiDetailBody').textContent.includes('192.0.2.2'),'未连接网络不显示其他连接的地址')
   $('back').click()
   $('modes').querySelectorAll('button')[2].click();stage=1
  }else if(stage===1&&state.mode===2){
   assert($('nav').querySelectorAll('button').length===4,'双向切换模式与标签页')
   $('settings').click();stage=2
  }else if(stage===2&&drawerReady()){
   assert(document.querySelectorAll('.pref-page').length===4,'设置抽屉四个分类')
   assert($('pref-primary_interface').value==='WLAN 2','读取 Python 设置')
   assert($('donePrefs')&&!$('applyPrefs'),'设置无需点击应用')
   assert($('pref-backdrop').value==='clear' && $('pref-backdrop').options.length===3,'窗口背景三种选项')
   assert(state.appearance.frost===50,'毛玻璃默认强度为 50%')
   assert(!$('pref-speedEnabled').checked&&$('pref-speedTopmost').checked,'悬浮窗默认关闭，启用时默认置顶')
   assert($('pref-speedDock').checked&&state.appearance.speedDock,'网速悬浮窗默认允许贴边自动收起')
   $('pref-speedDock').click();stage=25
  }else if(stage===25&&state.appearance.speedDock===false){
   assert(!$('pref-speedDock').checked&&!state.appearance.speedEnabled,'关闭贴边开关不会启用悬浮窗')
   $('pref-speedDock').click();stage=26
  }else if(stage===26&&state.appearance.speedDock===true){
   assert($('pref-speedDock').checked,'贴边开关实时生效')
   const size=$('pref-speedSize'), alpha=$('pref-speedTransparency')
   assert(size.type==='range'&&size.min==='60'&&size.max==='200'&&size.value==='100','悬浮窗大小范围与原始尺寸')
   assert(alpha.type==='range'&&alpha.min==='0'&&alpha.max==='85'&&alpha.value==='0','悬浮窗透明度范围和初始值')
   edit('speedSize',60);edit('speedSize',200);edit('speedTransparency',85);stage=22
  }else if(stage===22&&state.appearance.speedPosition&&state.appearance.speedSize===200&&state.appearance.speedTransparency===85){
   assert(!state.appearance.speedEnabled&&!$('pref-speedEnabled').checked,'关闭时可以临时预览悬浮窗')
   $('pref-speedEnabled').click();stage=20
  }else if(stage===20&&state.appearance.speedPosition){
   if(!state.appearance.speedEnabled)return
   assert($('pref-speedEnabled').checked&&state.appearance.speedEnabled,'实时打开悬浮窗并记住拖动位置')
   edit('speedTransparency',0);stage=23
  }else if(stage===23&&state.appearance.speedTransparency===0){
   edit('speedSize',125);edit('speedTransparency',34);stage=24
  }else if(stage===24&&state.appearance.speedSize===125&&state.appearance.speedTransparency===34){
   assert($('pref-speedSize-value').value==='125%'&&$('pref-speedTransparency-value').value==='34%'&&
          state.appearance.frost===50&&$('pref-frost').value==='50','两条滑块实时更新且不影响主窗口磨砂强度')
   $('pref-resetSpeedPosition').click()
   $('pref-speedTopmost').click();stage=21
  }else if(stage===21&&!state.appearance.speedPosition&&!state.appearance.speedTopmost){
   assert(!$('pref-speedTopmost').checked&&$('pref-speedEnabled').checked,'悬浮窗重置位置和取消置顶')
   edit('backdrop','acrylic');stage=3
  }else if(stage===3&&state.appearance.backdrop==='acrylic'){
   assert(drawerReady()&&document.body.dataset.backdrop===state.window.backdrop,'毛玻璃实时预览并回读可用背景')
   const range=$('pref-frost')
   assert(range.type==='range'&&range.min==='0'&&range.max==='100'&&range.valueAsNumber===50,'可调毛玻璃强度范围')
   edit('frost',0);edit('frost',100);edit('frost',36);stage=4
  }else if(stage===4&&state.appearance.frost===36){
   assert(drawerReady()&&$('pref-frost-value').textContent.includes('36%'),'连续拖动后生效并显示最后一个值')
   $('pref-dark').click()
   $('pref-auto_monitor').click()
   $('pref-tab-3').click()
   edit('healthy_interval_seconds',7);stage=5
  }else if(stage===5&&saved?.config?.healthy_interval_seconds===7&&state.appearance.dark&&!state.appearance.speedEnabled){
   assert(!$('pref-speedEnabled').checked,'点菜单中的隐藏悬浮窗后设置开关同步')
   assert(drawerReady()&&document.body.classList.contains('dark'),'深色模式即时生效，保留设置面板')
   assert(saved.preferences.auto_monitor===true,'自动监控开关自动保存')
   assert(saved.ok&&$('pref-healthy_interval_seconds').valueAsNumber===7,'网络参数输入完成后自动保存')
   $('pref-tab-0').click()
   edit('backdrop','wall');stage=6
  }else if(stage===6&&state.appearance.backdrop==='wall'){
   assert(drawerReady()&&document.body.dataset.backdrop==='wall','实时切到内置背景')
   $('donePrefs').click();stage=7
  }else if(stage===7&&$('drawer').inert){
   $('settings').click();stage=8
  }else if(stage===8&&drawerReady()){
   assert($('pref-speedSize').valueAsNumber===125&&$('pref-speedTransparency').valueAsNumber===34&&
          !$('pref-speedEnabled').checked,'重新打开设置回读独立的悬浮窗参数')
   assert($('pref-auto_monitor').checked&&$('pref-healthy_interval_seconds').valueAsNumber===7,'重新打开后保留开关和网络参数')
   assert($('pref-backdrop').value==='wall'&&$('pref-dark').checked&&$('pref-frost').valueAsNumber===36,'切换背景后保留毛玻璃强度')
   $('closePrefs').click();stage=9
  }else if(stage===9&&$('drawer').inert){
   $('theme').click();$('rate').click()
   assert(document.querySelectorAll('.measureOption').length===3,'后台评测、主卡逐网评测和主连接检测')
   $('back').click()
   $('nav').querySelectorAll('button')[1].click()
   assert($('list').textContent.includes('Lab-422-AP'),'比较结果')
   $('nav').querySelectorAll('button')[2].click()
   assert($('list').textContent.includes('WLAN 2'),'网卡状态')
   $('nav').querySelectorAll('button')[3].click()
   assert($('list').textContent.includes('自检网卡'),'运行日志')
   closingBox()
   assert($('remember')&&$('go'),'关闭与最小化确认')
   $('back').click()
   report('')
  }
 }catch(e){report(String(e)+' at '+stage)}
},90)
})()
"""


def run(report=None):
    def finish(error=''):
        if error:
            errors.append(error)
        app.root.quit()

    class HiddenMeter(SpeedPanel):
        inside=False

        def _pointer_inside(self):
            return self.inside

        def verify_dock(self, get_rect):
            def native_rect():
                r = W.RECT()
                if not get_rect(self.hwnd,C.byref(r)):
                    raise AssertionError('无法读取悬浮窗尺寸')
                return (r.left,r.top,r.right-r.left,r.bottom-r.top)
            left,top,right,bottom=work_area(None)
            scale=self.scale()
            x,y,w,h=self.rect
            self._drag('dragStart',(x+20,y+12))
            self._drag('dragEnd',(left+24,(bottom+top-h)//2+12))
            full=self.rect
            if full[0]!=left or self.app.look['speedEdge']!='left':
                raise AssertionError('悬浮窗未吸附左侧')
            checks.append('松手吸附并记录展开位置')
            for edge in ('left','right','top','bottom'):
                self.app.save_speed_position(list(full[:2]),edge)
                self._place(full[:2])
                expanded=self.rect
                self.inside=False
                self._check_hover()
                self.dock.away_since-=1
                self._check_hover()
                compact=handle_rect(expanded,edge,scale)
                if not self.dock.moving or native_rect()!=expanded:
                    raise AssertionError(f'{edge} 收起时没有从展开尺寸开始')
                start=self.dock._last_tick
                self._animate(start+FOLD_SECONDS*.47)
                middle=native_rect()
                if middle!=self.rect or middle in (expanded,compact):
                    raise AssertionError(f'{edge} 缺少收起过渡帧')
                self._animate(start+FOLD_SECONDS+.001)
                if native_rect()!=compact or self.dock.moving:
                    raise AssertionError(f'{edge} 迷你网速窗尺寸或位置异常 {native_rect()} {self.rect}')
                old_pixels=self.alpha
                sample=(1048576,73123) if edge in ('left','top') else (2048,0)
                app.apply_traffic((4,'以太网'),'有线',sample)
                if (self._frame[6]!=(sample,) or self.alpha==old_pixels or native_rect()!=compact):
                    raise AssertionError(f'{edge} 收起时读数没有刷新或窗口跳位')
                self.inside=True
                self._check_hover()
                if not self.dock.moving or native_rect()!=compact:
                    raise AssertionError(f'{edge} 展开时没有从收起尺寸开始')
                start=self.dock._last_tick
                self._animate(start+OPEN_SECONDS*.48)
                if native_rect() in (expanded,compact) or self.rect!=native_rect():
                    raise AssertionError(f'{edge} 缺少展开过渡帧')
                self._animate(start+OPEN_SECONDS+.001)
                if native_rect()!=expanded or self.dock.moving:
                    raise AssertionError(f'{edge} 悬停未恢复展开尺寸')
            checks.append('隐藏原生窗口四边均有收起与展开过渡帧')
            checks.append('迷你悬浮窗显示最新读数，刷新时保持贴边')
            self.app.save_speed_position(None)
            self._place(None)
            if self.dock.edge or self.dock.collapsed or self.app.look['speedEdge']:
                raise AssertionError('位置重置后仍停靠')
            checks.append('重置位置解除吸附')

        def _paint(self, buffer, w, h, *args):
            super()._paint(buffer, w, h, *args)
            # Read the actual premultiplied DIB before UpdateLayeredWindow.
            self.alpha = C.string_at(buffer, w*h*4)[3::4]

        def _cursor(self):
            return self.test_cursor

        def _choose(self, point):
            if point != self.test_cursor:
                raise AssertionError('菜单位置异常')
            self.menu_seen = True
            return 0  # cancelled, no real system menu or focus changes

        def check(self, value, label):
            if not value:
                raise AssertionError(label)
            checks.append(label)

        def check_alpha(self, pct):
            w, h = self.rect[2:]
            alpha = self.alpha
            self.check(self._frame[3] == pct and
                       abs(alpha[round(.45*h)*w+round(.36*w)]-round((100-pct)*2.55))<=2 and
                       max(alpha[int(h*.56)*w:int(h*.77)*w])>=250,
                       f'悬浮窗 {pct}% 背景透明度与清晰前景')

        def test_samples(self):
            if not self.closed and not errors:
                self.check(self._frame[4:6]==('以太网 3','USB 共享') and
                           self._frame[6][-1]==(1048576,512) and len(self._frame[6])==2,
                           '悬浮窗与首页共用 USB 流量和趋势')
                app.apply_traffic(None,'',None)
                self.check(not self._frame[4] and not any(self._frame[6]),'断网时清除悬浮窗网速和曲线')
                app.apply_traffic((4,'以太网'), '有线', (2048,0))
                self.check(self._frame[4:7]==('以太网','有线',((2048,0),)), '切换有线出口后使用新流量样本')
                self.check_alpha(85)
                self.menu_seen = False
                # Queue input for the real Windows message loop. A synchronous
                # SendMessage issued by a Tk callback misses the 5.11 crash.
                x,y,w,h = self.rect
                self.start_xy = x,y
                self.initial_frame = self._frame
                self.test_cursor = (x+12-44, y+12-44)
                self.test_clicks = 0
                self.test_drag = True
                self.post_mouse(0x201, 1)
                for _ in range(44):
                    self.post_mouse(0x200, 1)
                self.post_mouse(0x202)
                self.top.after_idle(lambda: None)
                self.top.after(25,self.test_appearance)

        def post_mouse(self, msg, buttons=0):
            if not win._post(self.hwnd, msg, buttons, 12 | (12 << 16)):
                raise OSError('无法投递悬浮窗测试消息')

        def _finish(self, point):
            if self.test_drag:
                x,y = self.start_xy
                self.check(self.rect[:2]==(x-44,y-44) and self._frame is self.initial_frame,
                           '异步连续拖动保持抓取点，不重绘网速内容')
            super()._finish(point)
            if self.test_drag:
                self.check(app.look['speedPosition']==[x-44,y-44] and self.drag is None,
                           '松手后保存最后位置')
                self.test_drag = False
            else:
                self.test_clicks += 1

        def _poll_drag(self):
            # Posted messages use a simulated button. Do not read the user's
            # current mouse state while waiting for the posted release.
            pass

        def _menu_action(self, command):
            if command == 1:
                self.did_open = True  # never show a real window in a self-test
                return
            super()._menu_action(command)

        def test_appearance(self):
            if self.closed or errors:
                return
            if not self._frame[2] or self._frame[3]!=34 or self.pinned:
                self.top.after(25,self.test_appearance)
                return
            self.check_alpha(34)
            self.check(self.saw_opaque,'悬浮窗透明度可实时调回不透明')
            self.check(self._frame[2] and self.app.look['frost']==36, '悬浮窗跟随深色主题，透明度独立于首页')
            get_rect = win.bind(win.U,'GetWindowRect',W.BOOL,W.HWND,C.POINTER(W.RECT))
            rect = W.RECT()
            self.check(self.rect==work_rect(None, self.scale(),125) and
                       get_rect(self.hwnd,C.byref(rect)) and
                       (rect.left,rect.top,rect.right-rect.left,rect.bottom-rect.top)==self.rect,
                       'Windows 悬浮窗实际尺寸及位置与设置一致')
            self.check(not native.style(self.hwnd,-16) & 0x10000000 and
                       native.style(self.hwnd,-20) & 0x08080000==0x08080000,
                       'Windows 隐藏悬浮窗使用逐像素透明且不抢焦点')
            self.verify_dock(get_rect)
            self.test_cursor = (self.rect[0]+12,self.rect[1]+12)
            self.did_open = False
            self.post_mouse(0x201, 1)
            self.post_mouse(0x202)
            self.post_mouse(0x203, 1)
            self.post_mouse(0x202)
            self.post_mouse(0x205)
            self.top.after_idle(lambda: None)
            self.top.after(40,self.test_menu)

        def test_menu(self):
            if not self.menu_seen and not self.closed:
                self.top.after(20,self.test_menu)
                return
            self.check(self.test_clicks == 1 and not self.drag, '异步单击后释放鼠标，设置面板保持可用')
            self.check(self.did_open, '异步双击触发打开主窗口指令，程序继续运行')
            self.check(self.menu_seen and not self.closed and not self._menu_open and app.look['speedEnabled'],
                       '右键打开菜单，取消后保持悬浮窗')
            self._menu_action(5)

        saw_opaque = False
        def adjust(self):
            super().adjust()
            if self._frame[3]==0 and max(self.alpha)==255 and self.alpha[len(self.alpha)//2+10]==255:
                self.saw_opaque=True

    class TestDesktop(Desktop):
        def create_speed_panel(self):
            panel = HiddenMeter(self)
            self.root.after(45,panel.test_samples)
            return panel
        def speed_failed(self,error):
            finish('网速悬浮窗异常 '+str(error))
        detail_count=0

        def read_detail(self,guid,ssid,adapter,quality):
            self.detail_count+=1
            dbm=None if self.detail_count==2 else -53
            ap=dict(bssid='02:00:00:00:00:01',mhz=5180,band='5 GHz',channel=36,phy='Wi-Fi 6',
                    dbm=dbm,active=guid=='a',peers=2,proximity=proximity(dbm,5180))
            return dict(ssid=ssid,adapter=adapter,connected=guid=='a',quality=quality,
                        signal=68,security='开放',cipher='无',profile=False,connectable=True,
                        ipv4=['192.0.2.2/24'],ipv6=['2001:db8::8/64'],mtu=1500,
                        accessPoints=[ap,dict(ap,bssid='02:00:00:00:00:02',active=False,
                                             dbm=-77,proximity=proximity(-77,5180))],
                        updated=f'11:12:{self.detail_count:02d}')

        def on_message(self, data):
            if data.get('action')=='testGame':
                name = data['name']
                self.control.game_name = name
                if self.control.protect_game(bool(name)):
                    self.events.put(('game_pause',bool(name)))
                else:
                    self.events.put(('game_name',name))
                if 'links' in data:
                    third = dict(first, ssid='Lab-329-AP', signal=63)
                    fourth = dict(second, ssid='Lab-430-AP', signal=49)
                    offline = dict(state=4, ssid='', signal=0, ipv4='')
                    main, peer = {
                        'takeover': (second, dict(first, **offline)),
                        'backup': (second, third),
                        'retake': (third, dict(second, **offline)),
                        'refill': (third, fourth),
                        'original': (first, second),
                    }[data['links']]
                    self.events.put(('roles', dict(primary=main, scout=peer)))
                if 'usb' in data:
                    self.events.put(('usb_pause',data['usb']))
                if 'standby' in data:
                    self.events.put(('game_standby',data['standby']))
                if 'repair' in data:
                    self.events.put(('game_repair',data['repair']))
            elif data.get('action')=='probeResult':
                checks.extend(data['checks'])
                finish(data.get('error'))
            else:
                super().on_message(data)

        def glass_failed(self, message):
            super().glass_failed(message)
            errors.append(message)
            self.root.after(10,self.root.quit)

    checks,errors = [],[]
    with tempfile.TemporaryDirectory() as folder:
        from demo_fixture import seed_config
        seed_config(folder)
        app=TestDesktop(root_dir=folder,headless=True,test_script=PROBE)
        def callback_error(cls,error,tb):
            finish(str(error))
        app.root.report_callback_exception=callback_error
        try:
            first = dict(guid='a',name='WLAN 2',index=7,state=1,ssid='Lab-422-AP',
                         ipv4='192.0.2.2',description='mock',dns=(),signal=68)
            second = dict(first,guid='b',name='WLAN',index=3,ssid='Lab-319-AP',signal=52)
            rows = [dict(ssid=a['ssid'],adapter_name=a['name'],adapter_guid=a['guid'],signal=a['signal'],
                         connected=True,connectable=True,open=True,security='开放') for a in [first,second]]
            rows.append(dict(rows[1],ssid='<img src=x onerror=alert(1)>', connected=False))
            app.network_rows=rows
            app.apply_adapters([first,second],from_inventory=True)
            app.render_networks()
            result=QualityResult('Lab-422-AP','WLAN 2','a',68,True,0,16,1,10,10,96,time.time()).row()
            app.events.put(('quality',result))
            app.apply_traffic((21,'以太网 3'),'USB 共享',(1024,512))
            app.apply_traffic((21,'以太网 3'),'USB 共享',(1048576,512))
            app.log('自检网卡')
            app.root.after(30000,lambda:finish('页面自检超时 '+app.status_text.get()))
            app.root.mainloop()
            if app.worker or app.root.state()!='withdrawn':
                errors.append('unexpected interactive action')
            if app.cfg['healthy_interval_seconds']!=7:
                errors.append('设置未写入隔离目录')
            if app.speed_panel is not None:
                errors.append('悬浮窗没有释放')
            if len(checks)!=82:
                errors.append(f'自检项数 {len(checks)}')
        finally:
            app.destroy()
        if not errors:
            try:
                appearance=json.loads(app.appearance_file.read_text(encoding='utf-8'))
                stored=json.loads((Path(folder)/'config.json').read_text(encoding='utf-8'))
                preferences=json.loads((Path(folder)/'runtime'/'preferences.json').read_text(encoding='utf-8'))
                if (appearance.get('speedEnabled') is not False or appearance.get('speedTopmost') is not False
                        or appearance['speedPosition'] is not None or appearance['speedSize']!=125
                        or appearance['speedTransparency']!=34 or not appearance['speedDock'] or appearance['speedEdge']):
                    errors.append('悬浮窗设置未保存')
                if appearance.get('frost')!=36 or appearance.get('backdrop')!='wall':
                    errors.append('外观未写入隔离目录')
                if not preferences.get('auto_monitor') or stored.get('healthy_interval_seconds')!=7:
                    errors.append('自动保存未持久化')
            except (OSError, ValueError) as exc:
                errors.append(f'读取自测配置失败 {exc}')
    content=''.join('PASS '+line+'\n' for line in checks)+''.join('FAIL '+line+'\n' for line in errors)
    if report:
        Path(report).write_text(content,encoding='utf-8')
    return 1 if errors else 0
