function metrics(m){
 if(!m)return ''
 const fields=[['信号','signal','%'],['延迟','latency_ms',' ms'],['丢包','loss_pct','%'],['抖动','jitter_ms',' ms'],['下载','download_mbps',' Mbps']]
 return '<div class="winner"><span>'+esc(m.ssid)+'</span><strong>'+esc(m.score??'—')+' 分</strong></div><div class="metrics">'+fields.map(([title,key,unit])=>'<span>'+title+'<b>'+(m[key]==null?'—':esc(m[key])+unit)+'</b></span>').join('')+'</div>'
}
function assessment(){
 const s=state
 const stable=mode===0, quick=mode===1
 const options=[
  [stable?'后台评测并推荐':quick?'快速比较并自动切换':'比较勾选网络',
   quick?'自动切换':'保留主连接',s.scoutName+' 检测'+(mode===2?'勾选的':'附近的')+'候选网络。'+
   (quick?'满足优选条件时会自动切换。':'优选前会询问你。'),stable?s.allowed.review:s.allowed.compare,stable?'review':'compare'],
  ['主网卡逐网评测','可能断网',s.primaryName+' 逐个接入候选网络，结束或取消后尝试恢复原连接，切换到第一名前会询问你。',s.allowed.survey,'survey'],
  ['检测主连接','只检测', '通过当前 Wi-Fi 检查能否联网，并检测延迟和丢包。',s.allowed.check,'check']]
 let chosen=options.findIndex(x=>x[3])
 const gameProgress=s.gameRepair||(s.gameRetryHint?'等待备用网络重试':s.gameStandby)
 const gameNote=((s.gameName||'')+' 游戏保护中。'+(gameProgress?gameProgress+'。':'')+'备用卡按排名预连，连接失败、获取 IP 超时或无法上网时，至少等 3 秒再试下一名。整轮没有可用网络就等 25 秒再找。连通后停止轮换，掉线或接管后重新准备备用网。主网断开优先用就绪的备用网，再找其他 Wi-Fi 和手机热点。退出游戏后恢复常规评测。').trim()
 const note=s.usb||s.wait||(s.game?gameNote:s.hotspot?'热点保护中，自动评测已暂停。':mode===2&&!s.selected.length?'手动比较需要先勾选网络。':'后台评测会开启监控。'+(s.download?'启用下载测试时，每个网络最多使用 2 MiB 样本流量。':'下载测试已关闭。'))
 dialog('网络评测','<p class="note">'+esc(note)+'</p>'+options.map(([title,badge,copy,enabled],i)=>
 '<label class="measureOption">'+icon(['radar','wifi','pulse'][i])+'<span><strong>'+title+'</strong><span class="impact '+(i===1||quick&&i===0?'risk':'')+'">'+badge+'</span><small>'+esc(copy)+'</small></span><input type="radio" name="method" value="'+i+'" '+(i===chosen?'checked ':'')+(enabled?'':'disabled')+'></label>').join('')+
 '<p id="impactNote" class="note"></p>',chosen<0?'':'开始评测',()=>{const a=options[chosen][4];send(a);if(['review','compare'].includes(a)){tab=1;nav(tab);renderList(state,true)}},'取消','assessment')
 function choose(){
  if(chosen<0){txt('impactNote',s.status);return}
  chosen=Number($('detail').querySelector('input:checked').value)
  $('detail').querySelectorAll('.measureOption').forEach((el,i)=>el.classList.toggle('chosen',i===chosen))
  txt('go',['开始后台评测','开始逐网评测','检测主连接'][chosen])
  $('impactNote').classList.toggle('warn',chosen===1)
  txt('impactNote',chosen===1?'正在游戏或下载时，请稍后再测。':chosen===0?'预计每个候选观察 '+s.observe+' 秒，连接和测速用时另计。':'监控期间，主连接由后台自动检测。')
 }
 $('detail').querySelectorAll('input').forEach(el=>el.onchange=choose)
 choose()
}
function priorityBox(m){
 if(m.request!==pendingPriority||overlay||!$('drawer').inert)return
 $('toast').classList.remove('visible')
 const details='<p class="note">Windows 当前 IPv4 出口　<b>'+esc(m.route||'未检测到')+'</b></p>'+
 m.choices.map(o=>{
  const label={keep:'当前主用',nearby:'选网络',wait:'等待地址'}[o.action]||'设为主用'
  const summary=o.blocked||[o.ssid||'未连接',o.ipv4].filter(Boolean).join(' · ')
  return '<div class="measureOption priority-row">'+icon('wifi')+'<span><strong>'+esc(o.name)+'</strong>'+
   (o.current?'<span class="impact">当前出口</span>':'')+'<small>'+esc(summary)+'</small></span>'+
   '<button type="button" class="pill priority-select push '+(o.action==='select'?'primary':'neutral')+
   '"'+(m.reason||o.action==='blocked'?' disabled':'')+' aria-label="'+esc(o.name+' · '+label)+'">'+label+'</button></div>'
 }).join('')+
 '<p class="note">'+esc(m.reason||'先验证联网，再切换主用。停止监控或退出时恢复原优先级。')+'</p>'
 dialog('选择主用网卡',details,'',null,'关闭','priority')
 $('detail').querySelectorAll('.priority-select').forEach((button,index)=>button.onclick=()=>{
  const option=m.choices[index]
  if(m.request!==pendingPriority||!state.switchable){closePanel();notice('网卡状态已变化，请重新选择');return}
  closePanel()
  if(option.action==='nearby'){
   if(window.viewNearbyForAdapter(option.guid))notice('请先给 '+option.name+' 连接 Wi-Fi，再设为主用')
   else notice('网卡已变化，请刷新附近网络后重试')
  }else if(option.action==='wait')notice(option.name+' 尚未取得可用 IPv4，请稍后再试')
  else if(option.action==='keep')notice(option.name+' 已是主用网卡')
  else send('choose',{request:m.request,index})
 })
}
function connectBox(m){
 const n=m.network
 const info='<p>使用指定网卡连接 <b>'+esc(n.ssid)+'</b>。连接会停止监控，并替换该网卡原来的 Wi-Fi 连接。</p>'+
 '<label class="fieldbox">连接网卡<select id="connectCard">'+state.adapters.map(a=>'<option value="'+esc(a.guid)+'" '+(a.guid===n.adapter_guid?'selected':'')+'>'+esc(a.name)+'</option>').join('')+'</select></label>'+
 (n.open?'<p class="note">开放网络，无需输入密码。</p>':'<label class="fieldbox">Wi-Fi 密码<input id="password" autocomplete="off" type="password" placeholder="已保存的凭据可留空"></label>')
 dialog('单独连接网络',info,'连接',()=>{
  send('connect',{ssid:n.ssid,source:n.adapter_guid,guid:$('connectCard').value,password:$('password')?.value||''})
  if($('password'))$('password').value=''
 },'取消','connect')
 if(!n.open)extra('Windows 认证设置',()=>send('auth'))
}
function drawSurvey(s){
 if(overlay!=='survey'){
  dialog('逐网评测','<div class="row"><b id="evalStatus"></b><b class="push" id="evalPct"></b></div><div id="evalTrack" role="progressbar"><i></i></div><div id="evalSummary"></div><div id="evalLog"></div>','',null,'取消评测','survey')
 }
 const pct=s.finished?100:Math.round(s.fraction*100)
 txt('question',s.finished?'评测结束':s.ask?'评测完成，请确认是否切换':s.card+' · 逐网评测')
 txt('evalStatus',s.title);txt('evalPct',s.total?s.done+' / '+s.total+' · '+pct+'%':'')
 $('evalTrack').firstChild.style.width=pct+'%'
 $('evalTrack').setAttribute('aria-valuenow',pct)
 const detail=s.best?(s.verified+' 个网络通过验证，本轮第一名'+metrics(s.best)):''
 $('evalSummary').innerHTML=detail+(s.ask?'<p>是否将 '+esc(s.card)+' 切换到本轮第一名？超时保留原连接。</p>':'')
 const log=$('evalLog')
 if(log.textContent!==s.log){const bottom=log.scrollHeight-log.scrollTop-log.clientHeight<36;log.textContent=s.log;if(bottom)log.scrollTop=log.scrollHeight}
 const back=$('back')
 back.disabled=s.cancelling&&!s.finished
 back.textContent=s.finished?'返回控制台':s.ask?'保留原连接':s.cancelling?'正在取消…':'取消评测'
 back.onclick=()=>{if(s.finished)send('surveyClose');else if(s.ask)send('surveyAnswer',{yes:false});else send('surveyCancel');back.disabled=true}
 if(s.ask&&!$('yesSurvey')){const yes=extra('切换到第一名',()=>{yes.disabled=back.disabled=true;send('surveyAnswer',{yes:true})},'yesSurvey');yes.className='pill primary'}
 if(!s.ask)$('yesSurvey')?.remove()
}
let radioKey='order',radioDir=1
function drawRadio(s){
 if(overlay!=='radio'){
  dialog('无线监听','<div id="radioTools" class="row"><select id="radioCard"></select><input id="radioQuery" type="search" placeholder="筛选 Wi-Fi"><button id="radioRescan" class="pill neutral push">刷新检测网卡</button><button class="pill neutral" id="radioToggle"></button></div><p id="radioNote" class="note"></p><div id="channels" class="channelPlot"></div><div id="radioTable" class="scrollTable"></div><p class="note" id="radioHint"></p>','实测优选候选',()=>send('radioTest'),'返回控制台','radio',()=>send('radioClose'))
  $('radioToggle').onclick=()=>send('radioToggle')
  $('radioRescan').onclick=()=>send('radioRescan')
  $('radioCard').onchange=$('radioQuery').oninput=()=>drawRadio(state.radio)
 }
 txt('radioToggle',s.paused?'继续监听':'暂停监听');txt('radioNote',s.note);txt('radioHint',s.hint)
 $('go').disabled=!s.test;$('radioRescan').disabled=!s.rescan;$('radioToggle').disabled=!s.toggle
 const sel=$('radioCard'),old=sel.value
 if(sel.dataset.options!==JSON.stringify(s.cards)){
  sel.replaceChildren(new Option('全部网卡',''),...s.cards.map(x=>new Option(x,x)))
  if(s.cards.includes(old))sel.value=old
  sel.dataset.options=JSON.stringify(s.cards)
 }
 const q=$('radioQuery').value.toLowerCase()
 const rows=s.rows.filter(r=>(!sel.value||r.adapter_name===sel.value)&&r.ssid.toLowerCase().includes(q))
 const counts=new Map()
 for(const r of rows)if(r.channel)counts.set(r.channel,(counts.get(r.channel)||0)+1)
 const max=Math.max(...counts.values(),1)
 $('channels').innerHTML=[...counts].sort(([a],[b])=>a-b).map(([c,n])=>'<span title="信道 '+esc(c)+' · '+n+' 个网络"><i style="height:'+Math.ceil(n/max*41)+'px"></i>'+esc(c)+'</span>').join('')
 rows.sort((a,b)=>{
  const x=a[radioKey],y=b[radioKey]
  if(x==null||y==null)return (x==null)-(y==null)||b.signal-a.signal
  return radioDir*String(x).localeCompare(String(y),'zh-CN',{numeric:true})
 })
 const table=$('radioTable')
 table.innerHTML='<table><thead><tr>'+s.columns.map(([k,v])=>'<th><button data-key="'+esc(k)+'">'+esc(v)+(radioKey===k?(radioDir===1?' ↑':' ↓'):'')+'</button></th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr class="'+(r.order?'picked':'')+'">'+s.columns.map(([k])=>'<td title="'+esc(r[k])+'">'+esc(r[k]??'—')+'</td>').join('')+'</tr>').join('')+'</tbody></table>'
 table.querySelectorAll('thead button').forEach(b=>b.onclick=()=>{radioDir=radioKey===b.dataset.key?-radioDir:1;radioKey=b.dataset.key;drawRadio(state.radio)})
 const nameIndex=s.columns.findIndex(([k])=>k==='ssid')
 if(nameIndex>=0) table.querySelectorAll('tbody tr').forEach((tr,i)=>{
  const r=rows[i]
  if(!r.adapter_guid||!r.ssid)return
  const button=document.createElement('button')
  button.type='button';button.className='radio-detail-name'
  button.textContent=r.ssid;button.title=r.ssid+' · 查看详情'
  button.onclick=()=>{
   const card=sel.value,search=$('radioQuery').value,scroll=table.scrollTop
   window.showWifiDetail(r.adapter_guid,r.ssid,()=>{
    if(!state.radio)return
    drawRadio(state.radio)
    if(state.radio.cards.includes(card))$('radioCard').value=card
    $('radioQuery').value=search
    drawRadio(state.radio)
    $('radioTable').scrollTop=scroll
   })
  }
  tr.children[nameIndex].replaceChildren(button)
 })
}
let restartTarget=null
function restartBox(a,automatic=false){
 if(!a||a.restarting||a.restartReason){notice(a?.restartReason||'网卡状态已变化，请刷新');return}
 const alert=automatic?'<p class="channel-alert">10 分钟内多次连接失败，连续 3 轮扫描只发现信道 '+esc(a.channelWarning)+'。</p>':''
 const work=state.monitor?'将暂停监控，完成后按原模式继续。':state.task==='priority'?'将暂停临时优先级，完成后尝试恢复。':''
 const text='仅重启 '+esc(a.name)+'，随后复查信道。Windows 可能自动重连。'
 restartTarget={guid:a.guid,automatic}
 dialog(automatic?a.name+' 扫描异常':'重启 '+a.name+'？',alert+
   '<p>'+text+'</p><p class="note">'+work+'网卡已连接或共享热点时会取消操作。</p>',
   '重启网卡',()=>{send('restartAdapter',{guid:a.guid,confirmed:true});restartTarget=null},
   automatic?'15 分钟内不再提醒':'取消','restart',()=>{
     restartTarget=null
     if(automatic)send('dismissChannel',{guid:a.guid})
   })
}
window.restartBox=restartBox
function syncPanels(s){
 if(overlay==='close'||overlay==='wifiDetail'||!$('drawer').inert)return
 if(s.survey){drawSurvey(s.survey);return}
 if(overlay==='survey')closePanel()
 if(s.radio){drawRadio(s.radio);return}
 if(overlay==='radio')closePanel()
 if(overlay==='proposal'&&(!s.proposal||$('veil').dataset.token!==s.proposal.token))closePanel()
 if(overlay==='restart'&&restartTarget){
  const target=(s.adapters||[]).find(a=>a.guid===restartTarget.guid)
  if(!target||target.restartReason||target.state!==4||(restartTarget.automatic&&!target.channelWarning)){
   closePanel();restartTarget=null
   if(!target?.restarting)notice('网卡状态已改变，未执行重启')
  }
 }
 const warning=(s.adapters||[]).find(a=>a.channelWarning&&!a.restartReason&&a.state===4)
 if(warning&&!overlay&&!s.proposal)restartBox(warning,true)
 if(s.proposal&&!overlay){
  const p=s.proposal
  $('veil').dataset.token=p.token
  const reply=yes=>send('answer',{yes,token:p.token})
  dialog('发现更好的网络',metrics(p.metrics)+'<p>将 '+esc(s.primaryName)+' 从 '+esc(p.primary_ssid||'当前连接')+' 切换到 '+esc(p.ssid)+'？切换可能短暂中断上网。</p>','立即切换',()=>reply(true),'暂不更换','proposal',()=>reply(false))
 }
}
function closingBox(){
 if(overlay==='close')return
 dialog('关闭 WiFiGuard？','<p>最小化到托盘后仍会继续当前任务。直接退出将停止任务并尝试还原网卡优先级。</p><label><input id="remember" type="checkbox"> 记住这次选择</label>','退出软件',()=>send('close',{choice:'exit',remember:$('remember').checked}),'取消','close')
 extra('最小化到托盘',()=>{send('close',{choice:'tray',remember:$('remember').checked});closePanel()})
}
function trayNavigate(target){
 if (overlay) {
  if (target==='assess' && overlay==='assessment') return
  notice('请先完成当前操作，再打开其他功能')
  return
 }
 if (target==='settings') { if($('drawer').inert)prefs(true); return }
 if (!$('drawer').inert) {
  prefs(false)
  if (!$('drawer').inert) {notice('请先确认设置已保存');return}
 }
 if (target==='logs') {tab=3;nav(tab);renderList(state,true)}
 if (target==='assess') assessment()
}
function receive(m){
 switch(m.type){
  case 'state':render(m.state);break
  case 'settings':settingsResult(m);break
  case 'notice':notice(m.text);break
  case 'restartResult':notice(m.text);break
  case 'error':notice(m.text);break
  case 'priority':priorityBox(m);break
  case 'connect':connectBox(m);break
  case 'wifiDetail':window.receiveWifiDetail(m);break
  case 'close':closingBox();break
  case 'trayNavigate':trayNavigate(m.target);break
 }
}
window.chrome.webview.addEventListener('message',e=>receive(e.data))
send('ready')
