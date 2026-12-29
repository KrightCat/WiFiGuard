// On-demand snapshot only. The dashboard may continue to update behind this dialog.
let sequence = 0, pending = null, timer = 0

const known = value => value !== null && value !== undefined && value !== '' && value !== '—'
const text = (value,unit='') => known(value) ? esc(value)+unit : '—'
const heading = (glyph,label) => '<h3>'+icon(glyph)+label+'</h3>'
function row(label,value,kind='') {
  return '<div class="wd-line '+kind+'"><dt>'+label+'</dt><dd>'+value+'</dd></div>'
}
function address(label,values) {
  return row(label, Array.isArray(values) && values.length
    ? values.map(ip=>'<bdi dir="ltr">'+text(ip)+'</bdi>').join('') : '—','wd-ip')
}
function unit(value,suffix='') {
  return Number.isFinite(value) ? text(+value.toFixed(1),suffix) : '—'
}
const noDistance = '无法估算'
const hasDistance = ap => Boolean(ap.proximity && ap.proximity!==noDistance)
const distance = ap => text(ap.proximity || noDistance)
function distanceHint(ap,points) {
  const missing=[]
  if (!Number.isFinite(ap.dbm)) missing.push('信号读数（dBm）')
  if (!Number.isFinite(ap.mhz)) missing.push('中心频率')
  let hint=''
  if (missing.length) hint='网卡未提供'+missing.join('和')+'，暂时无法估算距离。'
  else if (!hasDistance(ap)) hint='信号太弱或频率不受支持时，无法估算距离。'
  if (points.some(hasDistance))
    hint+='按信号强度和频率估算到接入点的距离，未经实测。受墙体、楼层和发射功率影响，实际距离可能超出范围。'
  return hint
}
function overview(d,ap,points) {
  const level=Number.isFinite(d.signal)?Math.max(0,Math.min(100,d.signal)):null
  const bars=[0,20,40,60,80].map(n=>'<i class="'+(level>n?'on':'')+'"></i>').join('')
  const signal='<div class="wd-meter" aria-hidden="true">'+bars+'</div><strong>'+unit(level,'%')+'</strong>'
  const dbm=Number.isFinite(ap.dbm) ? '<span>'+unit(ap.dbm,' dBm')+'</span>' : ''
  const card=(label,content)=>'<div><span>'+label+'</span><div>'+content+'</div></div>'
  return '<section class="wd-overview">'+
    card('信号强度',signal+dbm)+
    card('估算距离','<strong class="wd-distance">'+distance(ap)+'</strong>')+
    card('频段','<strong>'+text(ap.band)+'</strong>')+
    card('信道','<strong>'+unit(ap.channel)+'</strong>')+
    '</section><div class="wd-caption">'+distanceHint(ap,points)+
    (known(ap.bssid) && !ap.active && points.length>1 ? '上方显示信号最强的同名接入点。' : '')+'</div>'
}
function connectionKnown(d) {
  return typeof d.connected==='boolean' && d.connectionKnown!==false
}
function addresses(d) {
  const known=connectionKnown(d)
  const missing=known?'此网卡未连接这个网络':'暂时无法确认当前连接'
  const instructions=known?'连接后可查看本机的 IPv4、IPv6、网关和 DNS。':'本机地址已隐藏，请稍后刷新。'
  return '<section class="wd-block">'+heading('chip','本机地址')+
    (known && d.connected ? '<dl>'+address('IPv4',d.ipv4)+address('IPv6',d.ipv6)+
        address('网关',d.gateway)+address('DNS',d.dns)+row('MTU',unit(d.mtu,' 字节'))+'</dl>' :
      '<div class="wd-unlinked">'+icon('wifi')+'<strong>'+missing+'</strong>'+
      '<span>'+instructions+'</span></div>')+
    '</section>'
}
function wireless(d,ap) {
  const link=connectionKnown(d) && d.connected ? row('链路接收速率',unit(d.rxMbps,' Mbps'))+row('链路发送速率',unit(d.txMbps,' Mbps'))
    : row('可连接',typeof d.connectable==='boolean'?(d.connectable?'是':'否'):'—')+
      row('已存配置',typeof d.profile==='boolean'?(d.profile?'是':'否'):'—')
  return '<section class="wd-block">'+heading('wifi','无线参数')+'<dl>'+
    row('协议',text(ap.phy))+row('中心频率',unit(ap.mhz,' MHz'))+
    row('安全类型',text(d.security))+row('加密方式',text(d.cipher))+link+
    '</dl></section>'
}
function accessPoints(points) {
  if (!points.length) return '<div class="wd-caption">网卡暂未返回接入点数据。</div>'
  return '<section class="wd-block wd-aps">'+heading('radar','接入点 <small>'+points.length+'</small>')+
    '<table><thead><tr><th>BSSID</th><th>协议</th><th>频段</th><th>信道</th><th>信号</th><th>估算距离</th><th>同频其他接入点</th></tr></thead><tbody>'+
    points.map(a=>'<tr class="wd-ap"><td><bdi dir="ltr">'+text(a.bssid)+'</bdi>'+
      (a.active?'<span>当前</span>':'')+'</td><td>'+text(a.phy)+'</td><td>'+text(a.band)+
      '</td><td>'+unit(a.channel)+'</td><td>'+unit(a.dbm,' dBm')+'</td><td class="wd-distance">'+
      distance(a)+'</td><td>'+unit(a.peers)+'</td></tr>').join('')+
    '</tbody></table></section>'
}
function quality(q) {
  if (!q) return ''
  return '<section class="wd-block wd-quality">'+heading('pulse','最近评测')+'<dl>'+
    row('延迟',unit(q.latency_ms,' ms'))+row('丢包',unit(q.loss_pct,'%'))+
    row('抖动',unit(q.jitter_ms,' ms'))+row('下载',unit(q.download_mbps,' Mbps'))+
    row('综合分',unit(q.score))+'</dl></section>'
}
function reset() {
  clearTimeout(timer)
  pending=null
}
function query(guid,ssid) {
  reset()
  const request=++sequence
  pending={request,ssid}
  $('go').disabled=true
  $('wifiDetailStatus').textContent='正在读取网卡信息…'
  timer=setTimeout(()=>window.receiveWifiDetail({request,ok:false,error:'读取超时，请刷新重试。'}),12000)
  send('wifiDetail',{request,guid,ssid})
  return false
}
window.showWifiDetail=function(guid,ssid,onBack) {
  const back=typeof onBack==='function'
  dialog('Wi-Fi 详情','<div id="wifiDetail"><div id="wifiDetailBody"></div></div>',
    '刷新',()=>query(guid,ssid),back?'返回无线监听':'关闭','wifiDetail',()=>{
      reset()
      if (back) onBack()
    })
  $('question').innerHTML='<span class="wd-mark">'+icon('wifi')+'</span>'+
    '<span class="wd-name"><small>Wi-Fi 详情</small><bdi id="wifiDetailName">'+esc(ssid)+'</bdi></span>'+
    '<span id="wd-state"></span>'
  $('go').insertAdjacentHTML('afterbegin',icon('refresh'))
  $('actions').insertAdjacentHTML('afterbegin','<span id="wifiDetailStatus" role="status"></span>')
  $('detail').scrollTop=0
  query(guid,ssid)
}
window.receiveWifiDetail=function(m) {
  if (!pending || m.request!==pending.request || overlay!=='wifiDetail' || !$('wifiDetail')) return
  const ssid=pending.ssid
  reset()
  $('go').disabled=false
  const body=$('wifiDetailBody'), status=$('wifiDetailStatus')
  const d=m.detail
  if (!m.ok || !d || d.ssid!==ssid) {
    $('wd-state').textContent=''
    body.textContent=''
    status.textContent=m.error || '未能读取这个网络，请刷新重试。'
    return
  }
  const scroll=$('detail').scrollTop
  const points=Array.isArray(d.accessPoints)?d.accessPoints:[]
  const first=points[0]||{}
  const connected=connectionKnown(d) && d.connected
  $('wd-state').innerHTML='<bdi>'+text(d.adapter)+'</bdi><span class="'+
    (connected?'online':'')+'">'+(connected?'已连接':connectionKnown(d)?'未连接':'未确认')+'</span>'
  body.innerHTML=overview(d,first,points)+
    (d.note?'<div class="wd-caption">'+text(d.note)+'</div>':'')+
    '<div class="wd-grid">'+addresses(d)+wireless(d,first)+'</div>'+
    accessPoints(points)+quality(d.quality)
  status.textContent=(d.updated?'更新于 '+d.updated:'')+(connected?'  ·  地址可选中复制':'')
  $('detail').scrollTop=scroll
}
