'use strict'
let tab=0, mode=0, state={}, stamp, overlay='', cancelPanel=null, returnFocus=null
let appearance={dark:false,animate:true,backdrop:'clear',frost:50}, initialized=false, pendingTheme=false, pendingPriority=0
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const send=(action,payload={})=>window.chrome.webview.postMessage({...payload,action})
const txt=(id,t)=>{$(id).textContent=t??'—'}
function fit(){
 const scale=Math.max(.35,Math.min(innerWidth/1250,innerHeight/770,1.24))
 const box=$('stage')
 box.style.width=Math.ceil(innerWidth/scale)+'px'
 box.style.height=Math.ceil(innerHeight/scale)+'px'
 box.style.transform='translate(-50%,-50%) scale('+scale+')'
 document.body.classList.toggle('compact',innerHeight/scale<840)
}
fit()
window.addEventListener('resize',fit)
const background=[...document.querySelectorAll('#nav,.header-end,.overview,.tools,#list')]
function blockPage(on){for(const el of background)el.inert=on}
function closePanel(cancel=false){
 if($('veil').hidden)return
 const last=cancelPanel
 cancelPanel=null
 overlay=''
 $('veil').hidden=true
 $('veil').classList.remove('wide')
 $('detail').replaceChildren()
 $('actions').replaceChildren()
 blockPage(!$('drawer').inert)
 if(returnFocus?.isConnected)returnFocus.focus({preventScroll:true})
 if(cancel&&last)last()
}
function dialog(title,detail,label,fn,back='取消',kind='info',cancel=null){
 if($('veil').hidden)returnFocus=document.activeElement
 overlay=kind;cancelPanel=cancel
 $('veil').classList.toggle('wide',['radio','survey'].includes(kind))
 txt('question',title);$('detail').innerHTML=detail
 $('actions').innerHTML='<button class="pill neutral push" id="back">'+esc(back)+'</button>'+
 (label?'<button class="pill primary" id="go">'+esc(label)+'</button>':'')
 if(label)$('go').onclick=()=>{
   const old=$('go')
   if(fn?.()!==false&&old===$('go'))closePanel()
 }
 $('back').onclick=()=>closePanel(true)
 $('veil').hidden=false;blockPage(true);$('back').focus({preventScroll:true})
}
function extra(label,fn,id='more'){
 const b=document.createElement('button')
 b.className='pill neutral';b.textContent=label;b.id=id
 b.onclick=fn;$('actions').prepend(b);return b
}
function dismiss(){
 if(overlay==='survey'){$('back').click();return}
 if(overlay)closePanel(true)
}
$('veil').onclick=e=>{if(e.target===$('veil')&&overlay!=='survey')dismiss()}
document.addEventListener('keydown',e=>{
 if(!overlay||e.defaultPrevented)return
 if(e.key==='Escape'){dismiss();e.stopImmediatePropagation();e.preventDefault()}
 if(e.key==='Tab'){
  const focus=[...$('veil').querySelectorAll('button:enabled,input:enabled,select:enabled')].filter(el=>el.offsetWidth)
  const first=focus[0],last=focus.at(-1)
  if(document.activeElement===(e.shiftKey?first:last)){e.preventDefault();(e.shiftKey?last:first)?.focus()}
 }
})
function notice(s){clearTimeout(stamp);txt('toast',s);$('toast').classList.add('visible');stamp=setTimeout(()=>$('toast').classList.remove('visible'),3400)}
function getAppearance(){return {...appearance}}
function setLook(dark,animate,backdrop=appearance.backdrop,frost=appearance.frost){
 frost=Number.isFinite(frost)?Math.round(Math.max(0,Math.min(frost,100))):50
 const themeChanged=!initialized||appearance.dark!==!!dark
 appearance={dark:!!dark,animate:!!animate,backdrop:['acrylic','clear','wall'].includes(backdrop)?backdrop:'clear',frost}
 document.body.classList.toggle('dark',appearance.dark)
 document.body.classList.toggle('still',!appearance.animate)
 document.body.dataset.material=appearance.backdrop
 document.body.style.setProperty('--frost',String(frost/100))
 if(themeChanged)$('theme').innerHTML=icon(appearance.dark?'sun':'moon')
}
let lookTimer=0,lastLook=-Infinity
function saveLook(throttle=false){
 if(!initialized||pendingTheme)return
 clearTimeout(lookTimer)
 const wait=33-(performance.now()-lastLook)
 if(throttle===true&&wait>0){lookTimer=setTimeout(saveLook,wait);return}
 lookTimer=0
 pendingTheme=true
 queueMicrotask(()=>{
  pendingTheme=false
  lastLook=performance.now()
  send('appearance',{...appearance,...getListSort()})
 })
}
function flushLook(){if(lookTimer)saveLook()}
function applyAppearance(dark,animate,backdrop,frost){setLook(dark,animate,backdrop,frost);saveLook()}
window.addEventListener('list-sort',saveLook)
$('theme').onclick=()=>applyAppearance(!appearance.dark,appearance.animate)
$('admin').onclick=()=>send('elevate')
const nav=chooser('nav',tabs,i=>{tab=i;renderList(state,true)})
const modeNav=chooser('modes',modes,i=>{
 if(i!==mode){mode=i;send('mode',{mode:i});renderList(state,true)}
})
function wire(id,enabled,label,ic,fn){
 const b=$(id);b.disabled=!enabled
 if(b.dataset.label!==label){b.innerHTML=(ic?icon(ic):'')+esc(label);b.dataset.label=label}
 b.onclick=fn
}
let lastChart=''
function graph(samples){
 const key=JSON.stringify(samples)
 if(key===lastChart)return
 lastChart=key
 let html=[5,31,57,84].map(y=>'<path class="gridline" d="M0 '+y+'H612"/>').join('')
 const current=samples.at(-1)
 const max=Math.max(1024,...samples.flatMap(s=>s||[]))
 for(let i=0;i<2;i++){
  const v=current?.[i], id=i?'up':'down'
  txt(id,v==null?'—':v>=1048576?(v/1048576).toFixed(2):(v/1024).toFixed(1))
  $(id).nextElementSibling.textContent=v==null?'':v>=1048576?'MB/s':'KB/s'
  const col='var(--spark'+(i?'2':'')+')'
  let path='',start=0,last=0,end=0
  function finish(){
   if(!path)return
   html+='<path d="'+path+'L'+end+' 92H'+start+'Z" fill="url(#a'+(i+1)+')"/><path class="stream" d="'+path+'" stroke-width="2.6" stroke-linecap="round" stroke="'+col+'" fill="none"/>'
   if(end===609)html+='<circle cx="609" cy="'+last+'" r="4" fill="'+col+'"/>'
   path=''
  }
  samples.forEach((s,n)=>{
   if(!s){finish();return}
   end=Math.round(609*(60-samples.length+n)/59);last=Math.round(84-(s[i]/max)*76)
   if(!path)start=end
   path+=(path?' L':'M')+end+' '+last
  })
  finish()
 }
 if(!samples.some(Boolean))html+='<text x="305" y="47" fill="var(--dim)" font-size="14" text-anchor="middle">等待流量数据</text>'
 const chart=$('chart')
 const prior=[...chart.querySelectorAll('.stream')].map(p=>p.getAttribute('d'))
 chart.innerHTML=html
 if(appearance.animate&&!reduceMotion.matches) {
  chart.querySelectorAll('.stream').forEach((p,i)=>{
   const before=prior[i],now=p.getAttribute('d')
   if(before&&before!==now&&before.split('L').length===now.split('L').length){
    p.animate([{d:'path("'+before+'")'},{d:'path("'+now+'")'}],{duration:420,easing:'ease-out'})
   }
  })
 }
}
function metric(id,value,unit){
 $(id).innerHTML=value==null?'—':esc(value)+'<small>'+unit+'</small>'
}
function renderCards(s){
 const p=s.primary,q=s.scout,a=p?.state===1
 txt('primaryLabel',s.primaryName)
 txt('networkname',a?p.ssid:p?'未连接':'网卡未就绪')
 const primaryTitle=$('networkname')
 primaryTitle.disabled=!(a&&p.guid&&p.ssid)
 primaryTitle.title=primaryTitle.textContent+(primaryTitle.disabled?'':' · 查看 Wi-Fi 详情')
 primaryTitle.onclick=primaryTitle.disabled?null:()=>window.showWifiDetail(p.guid,p.ssid)
 txt('mainIP',p?.ipv4||'无 IPv4 地址')
 $('link').classList.toggle('off',!a||!!s.usb)
 $('link').innerHTML='<i></i>'+(s.usb?'待命':a?'已连接':'未连接')
 metric('sig',a?p.signal:null,'%')
 metric('lat',a?s.activeQuality?.latency_ms:null,'ms')
 metric('loss',a?s.activeQuality?.loss_pct:null,'%')
 const running=s.monitor&&!s.usb&&!s.game&&!s.hotspot&&!s.wait&&!s.stopping
 const gameTitle=((s.gameName||'')+' 游戏保护').trim()
 const repairing=!!(s.game&&s.gameRepair&&!s.usb&&!s.wait)
 const standby=s.game&&!repairing&&!s.usb&&!s.wait&&!s.stopping?(s.gameStandby||''):''
 const standbyParts=/^(准备备用|备用重试|等待候选|备用就绪|已接管) · (.+)$/.exec(standby)
 const phase=standbyParts?.[1]
 const takeover=phase==='已接管'
 const retrying=phase==='备用重试'||phase==='等待候选'
 const standbyHints={'准备备用':'按排名预连','备用就绪':'断网优先接管','已接管':'另一张卡按排名预连',
  '备用重试':s.gameRetryHint||'等待尝试下一名','等待候选':'本轮暂无可用网络'}
 const standbyName=takeover?'等待备用':phase==='等待候选'?(s.gameRetryHint||standbyParts[2]):standbyParts?.[2]
 const title=s.usb?'USB 共享':s.wait?'等待网卡':standbyName|| (s.game?gameTitle:s.hotspot?'手机热点保护':s.progress?.ssid||q?.ssid||s.candidate||'等待检测')
 const info=s.usb?'Wi-Fi 监控已暂停':s.wait?'设备尚未就绪':repairing?'正在恢复网络':takeover?'主网已接管':phase||(s.game?'常规换网已暂停':s.hotspot?'暂停评测和切换':s.progress?.ssid?'正在检测':q?.ssid?'网卡已连接':running?'等待验证':'检测网卡待命')
 if(takeover&&a&&p.ssid===standbyParts[2])$('link').innerHTML='<i></i>已接管'
 const actual=s.progress?.total?s.progress.current+' / '+s.progress.total+' 个候选':q?.state===1?'连接信号':'未连接'
 const pct=!retrying&&q?.state===1&&(!standbyParts||q.ssid===title)?q.signal:null
 const last=(Array.isArray(s.history[title])?s.history[title]:[]).find(r=>r.adapter_name===s.scoutName)?.score
 const gameCaption=standbyParts?gameTitle+' · '+standbyHints[phase]:s.gameRepair||standby||'断网先用备用网，再找 Wi-Fi 和热点'
 const caption=s.usb||s.wait||(s.game?gameCaption:s.scoutText)||'等待下一轮评测'
 txt('scoutLabel',s.scoutName)
 $('scanLive').innerHTML=
 '<div class="meterrow row"><div class="dial" title="检测网卡当前信号强度"><svg viewBox="0 0 82 82"><defs><linearGradient id="circleFade" x2="1" y2=".8"><stop stop-color="#4dcbff"/><stop offset=".5" stop-color="#3582ff"/><stop offset="1" stop-color="#9b6aff"/></linearGradient></defs>'+
 '<circle cx="41" cy="41" r="36" stroke="var(--mutefill)"/><circle class="arc" cx="41" cy="41" r="36" stroke="url(#circleFade)" pathLength="100" stroke-dasharray="100" style="stroke-dashoffset:'+(100-(pct||0))+'"/></svg><b>'+(pct==null?'—':pct+'%')+'</b></div>'+
 '<div><div class="scan-label '+(retrying||(!running&&!repairing&&!standbyParts)?'muted':'')+'"><i></i> '+esc(info)+'</div><div class="scan-name" title="'+esc(title)+'">'+esc(title)+'</div></div></div>'+
 '<div class="scan-foot row" title="'+esc(caption)+'">'+(last!=null&&!s.usb&&!s.game&&!s.hotspot?'上次评分 <strong>'+esc(last)+' 分</strong><span class="push">'+esc(actual)+'</span>':'<span>'+esc(caption)+'</span>')+'</div>'
 const scoutTitle=$('scan').querySelector('.scan-name')
 if(q?.guid && !s.usb && !s.game && !s.hotspot && !s.wait && (title===q.ssid ||
   s.networks?.some(n=>n.adapter_guid===q.guid && n.ssid===title) ||
   s.history[title]?.some?.(r=>r.adapter_guid===q.guid))){
  const b=document.createElement('button')
  b.type='button';b.className='scan-name';b.textContent=title
  b.title=title+' · 查看 Wi-Fi 详情';b.setAttribute('aria-haspopup','dialog')
  b.onclick=()=>window.showWifiDetail(q.guid,title)
  scoutTitle.replaceWith(b)
 }
 $('hint').classList.toggle('paused',!running)
 $('hint').classList.toggle('warning',!!(s.usb||s.wait||s.restore||repairing))
 $('hint').innerHTML='<i></i><span>'+esc(s.status)+'</span>'
 $('hint').title=s.status
 $('admin').hidden=s.admin
 $('admin').disabled=s.busy||s.scanning
 $('revert').hidden=!s.restore
 $('revert').disabled=s.stopping||s.switching
 $('revert').onclick=()=>send('restore')
 $('switchPrimary').disabled=$('switchScout').disabled=!s.switchable
 $('switchPrimary').onclick=$('switchScout').onclick=()=>{
  send('priority',{request:++pendingPriority})
  notice('正在读取 Windows 上网出口…')
 }
 const restarting=s.adapters?.some(a=>a.restarting)
 const only=s.task==='priority'&&s.preferred
 const cancel=s.busy&&!only||s.starting
 wire('stop',cancel?s.allowed.stop:s.allowed.monitor,cancel?(s.monitor||s.starting?'停止监控':'取消任务'):'开始监控',cancel?'stop':'play',()=>send(cancel?'stop':'start'))
 $('stop').className='pill '+(cancel?'stop':'primary')
 if(restarting)wire('stop',false,'重启中…','refresh',()=>{})
 wire('rate',true,'网络评测','pulse',assessment)
 if(!$('rate').querySelector('.arrow'))$('rate').insertAdjacentHTML('beforeend','<span class="arrow">'+icon('chev')+'</span>')
}
function render(s){
 state=s
 window.windowChrome?.(s)
 if(!initialized){
  const pref=s.appearance||{}
  setLook(pref.dark,pref.animate!==false,pref.backdrop,pref.frost)
  if(pref.key)setListSort(pref.key,pref.dir)
  initialized=true
 }
 if(mode!==s.mode){mode=s.mode;modeNav(mode)}
 const trafficLabel=[s.trafficKind,s.trafficName].filter(Boolean).join(' · ')
 $('trafficSource').textContent=trafficLabel||'等待网络'
 $('trafficSource').title=trafficLabel?'当前物理出口 · '+trafficLabel:'未检测到可用的物理上网网卡'
 renderCards(s);graph(s.samples)
 renderList(s)
 window.syncSettingsBusy?.(!!(s.busy||s.scanning))
 syncPanels(s)
}
window.addEventListener('pointermove',e=>{
 if(!appearance.animate)return
 document.body.style.setProperty('--mx',e.clientX+'px')
 document.body.style.setProperty('--my',e.clientY+'px')
},{passive:true})
