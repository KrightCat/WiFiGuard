// Only the host can modify Wi-Fi state. Never pass an SSID to an HTML attribute or selector.
const columns = Object.freeze({
  name:'Wi-Fi 名称', card:'发现网卡', sig:'信号强度', lat:'延迟', loss:'丢包率',
  speed:'下载速度', score:'综合分', security:'安全性'
})
const boardColumns = {name:'Wi-Fi 名称', sig:'信号强度', lat:'延迟', loss:'丢包率', jitter:'抖动',
  speed:'下载速度', score:'综合分', when:'评测时间'}
const sortInfo = [{key:'sig',dir:-1},{key:'score',dir:-1}]
const tablePositions = [0,0,0,0]
const collator = new Intl.Collator('zh-CN',{numeric:true,sensitivity:'base'})
const names = ['附近网络','比较结果','网卡状态','运行日志']
let view = -1, data = null, adapterFilter = '', query = '', manual = false
let latest = new Map(), historyIndex = new Map(), selected = new Set()
const idFor = (name,guid) => JSON.stringify([name,guid || ''])
const number = value => Number.isFinite(value) ? value : null
const safe = value => esc(String(value ?? ''))
const isManual = () => mode === 2 || mode === 'fast'
const isQuick = () => mode === 1 || mode === 'quick'
const getSort = () => ({...sortInfo[0], sort:sortInfo[0].key})
const defaultDir = key => ['sig','score','speed','when'].includes(key) ? -1 : 1
const at = (dict,key) => dict && Object.prototype.hasOwnProperty.call(dict,key) ? dict[key] : null
const isProtected = () => !!(data.usb || data.game || data.hotspot || data.wait || data.stopping || data.switching)
const busyElsewhere = () => data.busy && !data.monitor

function stamp(t, includeDay=false) {
  if (!Number.isFinite(t) || t <= 0) return '—'
  const date = new Date(t * 1000)
  if (!Number.isFinite(date.getTime())) return '—'
  const pad = n => String(n).padStart(2,'0')
  const day = pad(date.getMonth()+1)+'/'+pad(date.getDate())+' '
  return (includeDay ? day : '') + [date.getHours(),date.getMinutes(),date.getSeconds()].map(pad).join(':')
}

// SSIDs can contain arbitrary printed characters. Token matching avoids RegExp backtracking.
function matches(text) {
  const needle = query.toLowerCase().trim()
  const value = text.toLowerCase()
  if (!needle.includes('*')) return value.includes(needle)
  const parts = needle.split(/\*+/)
  const first = parts.shift(), last = parts.pop()
  if (!value.startsWith(first) || !value.endsWith(last)) return false
  let pos = first.length
  for (const part of parts) {
    const i = value.indexOf(part,pos)
    if (i < 0) return false
    pos = i + part.length
  }
  return pos <= value.length - last.length
}

function indexReadings() {
  historyIndex = new Map()
  latest = new Map()
  const add = (row,ssid) => {
    if (!row || typeof row !== 'object' || !ssid) return
    let history = historyIndex.get(ssid)
    if (!history) { history = []; historyIndex.set(ssid, history) }
    const key = idFor(ssid,row.adapter_guid || row.adapter_name)
    if (!history.some(x => x.measured_at === row.measured_at && x.adapter_guid === row.adapter_guid))
      history.push(row)
    const previous = latest.get(key)
    if (!previous || (row.measured_at || 0) > (previous.measured_at || 0)) latest.set(key,row)
  }
  for (const row of data.results || []) add(row,row.ssid)
  for (const [ssid,entries] of Object.entries(data.history || {}))
    if (Array.isArray(entries)) for (const row of entries) add(row,ssid)
}

function historyFor(ssid) {
  const list = [...(historyIndex.get(ssid) || [])].sort((a,b) => (b.measured_at || 0)-(a.measured_at || 0))
  const value = (v,unit) => number(v) === null ? '—' : v.toFixed(1) + unit
  const lines = list.map(r => {
    const samples = r.samples > 0 ? '回应 '+(number(r.received) || 0)+'/'+r.samples : ''
    const observation = r.observations > 0 ? (number(r.observation_seconds) || 0).toFixed(0)+' 秒内检测 '+r.observations+' 次' : ''
    const details = [r.adapter_name, r.online === false ? '未通过联网验证' : '', '抖动 '+value(r.jitter_ms,' ms'),
                     samples,observation,r.note].filter(Boolean).join(' · ')
    return '<div class="hrow"><span>'+stamp(r.measured_at,true)+'</span><span>'+value(r.latency_ms,' ms')+
      '</span><span>'+value(r.loss_pct,'%')+'</span><span>'+value(r.download_mbps,' Mbps')+'</span><b>'+
      value(r.score,'')+'</b><small>'+safe(details)+'</small></div>'
  }).join('')
  dialog(ssid+' · 历史成绩','<p class="note">最近 '+list.length+' 次评测，按时间从新到旧排列。</p>'+
    '<div class="reading-history"><div class="hrow head"><span>评测时间</span><span>延迟</span>'+
    '<span>丢包率</span><span>下载速度</span><b>综合分</b></div>'+lines+'</div>','',null,'关闭')
}

function bars(v) {
  if (v === null) return '<span class="emptyvalue">—</span>'
  const level = [0,1,2,3].map(n => '<i'+(v > 25*n ? ' class="lit"' : '')+'></i>').join('')
  return '<span class="signal row"><span class="bars '+(v<50?'weak':'')+'">'+level+'</span>'+v+'%</span>'
}
function cell(key,v,unit='') {
  const attr = ' data-key="'+key+'" data-value="'+(v ?? '')+'"'
  if (v === null) return '<span class="val emptyvalue"'+attr+' title="暂无测量值">—</span>'
  if (key === 'score') return '<button class="val score '+(v>=90?'great':v<80?'low':'')+'"'+attr+
    ' title="查看历史成绩">'+v.toFixed(1)+'</button>'
  return '<span class="val"'+attr+'>'+v.toFixed(1)+'<small>'+unit+'</small></span>'
}
function compare(a,b) {
  const {key,dir} = sortInfo[view]
  const x = a[key], y = b[key]
  const diff = x == null || y == null ? Number(x == null) - Number(y == null)
             : dir * (typeof x === 'number' ? x-y : collator.compare(x,y))
  return diff || collator.compare(a.name,b.name) || collator.compare(a.card || '',b.card || '')
}
function wifiName(ssid,guid) {
  const text = '<bdi class="name">'+safe(ssid || '—')+'</bdi>'
  return guid && ssid
    ? '<button type="button" class="wifi-detail-name" aria-haspopup="dialog">'+text+'</button>'
    : text
}
function describeName(el,ssid,adapter) {
  const button = el.querySelector('.wifi-detail-name')
  if (button) {
    button.title = ssid+' · 查看 Wi-Fi 详情'
    button.setAttribute('aria-label','查看 '+ssid+' 的 Wi-Fi 详情 · '+adapter)
  } else {
    el.querySelector('.name').title = ssid || '未连接'
  }
  return button
}
function cells(r) {
  const board = view === 1
  const pick = !board && manual ? '<input type="checkbox" class="manualcheck"'+(selected.has(r.name)?' checked':'')+'>' : ''
  const badge = board ? '<span class="rank">'+(r.rank || '—')+'</span>' : icon('wifi')
  const card = board ? '<small class="card-caption">'+safe(r.card)+' · '+safe(r.phase)+'</small>' : ''
  const name = '<div class="ssid row">'+pick+badge+'<div class="ssid-value">'+wifiName(r.name,r.guid)+card+'</div></div>'
  const values = bars(r.sig)+cell('lat',r.lat,'ms')+cell('loss',r.loss,'%')+(board?cell('jitter',r.jitter,'ms'):'')+
    cell('speed',r.speed,'Mbps')+cell('score',r.score)
  let info
  if (board) info='<span class="time">'+stamp(r.when)+'</span>'
  else {
    const lock = r.security == null ? '—' : icon(r.security === 0 ? 'unlock':'lock')+(r.security === 0 ? '开放':'需密码')
    const status = r.checking ? icon('pulse')+'检测中' : r.connected ? '<i></i>已连接' : safe(r.status)
    info = '<span class="security row">'+lock+'</span><span class="status row '+(r.checking?'checking':r.connected?'on':'')+
      '"><span class="row-state">'+status+'</span></span>'
  }
  const unavailable = !r.guid || r.missing
  const primary = r.connected && r.guid === data.primary?.guid
  const pinned = data.task === 'priority' && data.preferred && !isProtected()
  const action = '<button class="mini'+(primary||unavailable?' keep':'')+'"'+
    (primary || unavailable || (busyElsewhere() && !pinned) ? ' disabled' : '')+'>'+
    (primary?'当前网络':unavailable?'不可用':'连接')+'</button>'
  return name+(board?'':'<span class="source">'+safe(r.card)+'</span>')+values+info+action
}

function projectRow(network, measurement) {
  const r = measurement || {}
  const board = view === 1
  const name = network?.ssid || r.ssid
  const guid = network?.adapter_guid || r.adapter_guid || ''
  const missing = !network || !!network.missing
  const live = (data.adapters || []).find(a => a.guid === guid)
  const card = network?.adapter_name || r.adapter_name || live?.name || '—'
  const connected = live ? live.state === 1 && live.ssid === name : !!network?.connected
  const checking = !board && !missing && data.monitor && !isProtected() &&
    data.progress?.ssid === name && (live?.role === 'scout' || guid === data.scout?.guid)
  const status = network?.status || (missing?'暂未发现':'—')
  const phase = r.current === false ? '历史成绩' :
    r.phase || at(data.phases,name) || (measurement ? (r.online === false ? '联网失败':'已评测') : status)
  return {name, guid, card, connected, checking, missing, status, phase, reading:r,
    security:missing ? null : network.open ? 0 : 1,
    sig:number(board ? r.signal : missing ? null : network.signal),
    lat:number(r.latency_ms), loss:number(r.loss_pct), jitter:number(r.jitter_ms),
    speed:number(r.download_mbps), score:number(r.score), when:number(r.measured_at)}
}

function visibleRows() {
  const networks = data.networks || []
  if (view === 0) {
    return networks.filter(n => (!adapterFilter || n.adapter_guid === adapterFilter || n.missing) && matches(n.ssid))
      .map(n => projectRow(n,latest.get(idFor(n.ssid,n.adapter_guid || n.adapter_name)))).sort(compare)
  }
  const shown = [], found = new Set()
  for (const result of data.results || []) {
    if (manual && !selected.has(result.ssid) && data.primary?.ssid !== result.ssid) continue
    const network = networks.find(n => n.ssid === result.ssid && n.adapter_guid === result.adapter_guid)
    shown.push(projectRow(network,result))
    found.add(result.ssid)
  }
  if (manual) for (const ssid of selected) if (!found.has(ssid)) {
    const candidates = networks.filter(n => n.ssid === ssid)
    const network = candidates.find(n => n.adapter_guid === data.scout?.guid) || candidates[0]
    if (network) shown.push(projectRow(network,null))
  }
  // Old readings and pending manual choices do not participate in this round's rank.
  const ranking = shown.filter(r => r.reading.current !== false && r.score != null && r.reading.online !== false)
  ranking.sort((a,b) => b.score-a.score).forEach((r,i) => { r.rank=i+1 })
  return shown.sort((a,b) => {
    const group = r => r.reading.current === false ? 2 : r.score == null ? 1 : 0
    return group(a)-group(b) || compare(a,b)
  })
}

// The toolbar lives through asynchronous updates, including IME input and incoming scans.
function tableShell() {
  const manualTools = '<button id="clearPicks" class="pill neutral" hidden>清空勾选</button>'+
    '<button id="comparePicks" class="pill neutral" hidden>比较勾选</button>'
  const near = '<span class="desc row" id="measureHint">'+icon('clock')+'点名称看详情 · 点分数看历史</span>'+
    manualTools+'<button id="wireless" class="pill neutral push">'+icon('radar')+'无线监听</button>'+
    '<label class="pill filter"><select id="filters" aria-label="发现网卡"></select>'+icon('chev')+'</label>'+
    '<label class="field row">'+icon('search')+'<input id="search" type="search" maxlength="64" placeholder="搜索 Wi-Fi，支持 *" aria-label="搜索 Wi-Fi" autocomplete="off"></label>'+
    '<button id="rescan" class="round" title="刷新扫描" aria-label="刷新扫描">'+icon('refresh')+'</button>'
  const board = '<span class="desc row" id="resultStatus"></span><button id="compareAgain" class="pill neutral push">'+icon('pulse')+'重新比较</button>'
  const kind = view ? ' board' : ''
  $('list').innerHTML = '<div class="listhead row"><h1>'+names[view]+'</h1><span class="counter" id="count"></span>'+
    (view ? board : near)+'</div><div class="grid thead'+kind+'" id="thead"></div><div class="tablearea" id="rows"></div>'
  if (view === 0) {
    $('wireless').onclick = () => send('radio')
    $('filters').onchange = e => { adapterFilter = e.target.value; drawRows(true) }
    $('search').value = query
    $('search').oninput = e => { query = e.target.value; drawRows(true) }
    $('rescan').onclick = () => send('scan')
    $('clearPicks').onclick = () => send('clear')
    $('comparePicks').onclick = () => send('compare')
  } else {
    $('compareAgain').onclick = () => send('compare')
  }
  const keys = view === 0 ? columns : boardColumns
  for (const [key,title] of Object.entries(keys)) {
    const button = document.createElement('button')
    button.dataset.key = key
    button.textContent = title
    button.onclick = () => {
      const sort = sortInfo[view]
      sort.dir = key === sort.key ? -sort.dir : defaultDir(key)
      sort.key = key
      drawRows(true)
      if (!view) window.dispatchEvent(new CustomEvent('list-sort',{detail:getSort()}))
    }
    $('thead').append(button)
  }
  $('thead').insertAdjacentHTML('beforeend', (view ? '' : '<span>状态</span>')+'<span class="end">操作</span>')
  $('rows').onclick = event => {
    const action = event.target.closest('button')
    const r = action?.closest('.data')?.item
    if (!r || action.disabled) return
    if (action.matches('.wifi-detail-name')) window.showWifiDetail(r.guid,r.name)
    else if (action.matches('.score')) historyFor(r.name)
    else if (action.matches('.mini')) send('connectDialog',{ssid:r.name,guid:r.guid})
  }
  $('rows').onchange = event => {
    const box = event.target
    if (!box.matches('.manualcheck')) return
    const ssid = box.closest('.data').item.name
    for (const peer of $('rows').querySelectorAll('.manualcheck'))
      if (peer.closest('.data').item.name === ssid) peer.checked = box.checked
    send('select',{ssid,checked:box.checked})
  }
}

function toolbar() {
  const locked = isProtected() || busyElsewhere() || data.allowed?.compare === false
  if (view === 1) {
    $('resultStatus').textContent = data.compareText || '点击综合分查看每次评测的详细结果'
    $('resultStatus').title = $('resultStatus').textContent
    $('compareAgain').hidden = !(manual || isQuick())
    $('compareAgain').disabled = locked || (manual && !selected.size)
    $('compareAgain').lastChild.textContent = isQuick() ? '重新比较并自动切换' : '比较勾选网络'
    return
  }
  const adapters = data.adapters || []
  const select = $('filters')
  const signature = JSON.stringify(adapters.map(a => [a.guid,a.name]))
  if (signature !== select.dataset.adapters) {
    select.dataset.adapters = signature
    if (!adapters.some(a => a.guid === adapterFilter)) adapterFilter = ''
    select.replaceChildren(new Option('全部网卡',''),...adapters.map(a => new Option(a.name,a.guid)))
    select.value = adapterFilter
  }
  select.title = select.selectedOptions[0]?.text || '全部网卡'
  $('measureHint').hidden = manual
  $('clearPicks').hidden = $('comparePicks').hidden = !manual
  $('clearPicks').disabled = !selected.size
  $('comparePicks').disabled = !selected.size || locked
  $('comparePicks').textContent = '比较勾选（'+selected.size+'）'
  $('rescan').disabled = !!data.scanning || data.allowed?.scan === false
  $('rescan').classList.toggle('is-scanning', !!data.scanning)
  $('wireless').disabled = busyElsewhere()
}

function drawRows(reset=false) {
  const area = $('rows')
  const sort = sortInfo[view]
  for (const button of $('thead').querySelectorAll('button')) {
    const key = button.dataset.key
    const title = (view ? boardColumns : columns)[key]
    const active = key === sort.key
    const dir = active ? -sort.dir : defaultDir(key)
    button.classList.toggle('sorted',active)
    button.title = '按'+title+(dir===1?'升序':'降序')+'排列'
    button.setAttribute('aria-label',button.title)
    const direction = active ? String(sort.dir) : ''
    if (button.dataset.dir !== direction) {
      button.dataset.dir = direction
      button.innerHTML = title+(active ? icon(sort.dir<0?'chev':'rise') : '')
    }
  }
  const rows = visibleRows()
  $('count').textContent = rows.length
  if (!rows.length) {
    const msg = view ? (manual && !selected.size ? '先在附近网络中选择要比较的 Wi-Fi' : '暂无评测结果')
                     : data.scanning ? '正在扫描附近网络…' : query.trim() ? '未找到匹配的网络' : '未发现附近网络，请检查网卡或刷新扫描'
    if (area.textContent !== msg || !area.firstElementChild?.matches('.empty'))
      area.innerHTML = '<div class="empty">'+msg+'</div>'
    return
  }

  // Keep each physical adapter's entry separate, even for identical SSIDs.
  const old = new Map([...area.children].map(el => [el.rowKey,el]))
  const focused = document.activeElement?.closest('#rows .data')
  const target = focused && (document.activeElement.matches('.mini') ? '.mini' :
    document.activeElement.matches('.wifi-detail-name') ? '.wifi-detail-name' :
    document.activeElement.matches('.score') ? '.score' : '.manualcheck')
  const top = area.scrollTop
  rows.forEach((r,index) => {
    const key = idFor(r.name,r.guid)
    const el = old.get(key) || document.createElement('div')
    old.delete(key)
    el.item = r
    el.rowKey = key
    const html = cells(r)
    if (el.lastHtml !== html || el.dataset.name !== r.name) {
      el.dataset.name = r.name
      el.lastHtml = html
      el.innerHTML = html
      describeName(el,r.name,r.card)
      const source = el.querySelector('.source')
      if (source) source.title = r.card
      const status = el.querySelector('.status')
      if (status) status.title = r.checking ? '正在使用 '+r.card+' 检测' : r.status
      const security = el.querySelector('.security')
      if (security) security.title = r.security == null ? '未知' : r.security ? '需密码或认证' : '开放'
      const pick = el.querySelector('.manualcheck')
      if (pick) pick.setAttribute('aria-label','勾选 '+r.name+' · '+r.card)
      const small = el.querySelector('.card-caption')
      if (small) small.title = [r.card,r.phase,r.reading.note].filter(Boolean).join(' · ')
      const score = el.querySelector('.score')
      if (score) score.setAttribute('aria-label', r.name+' 综合分 '+r.score+'，查看历史成绩')
      el.querySelector('.mini').title = r.missing ? '请刷新附近网络后再连接' : r.name+' · '+r.card
    }
    el.className = 'data grid'+(view?' board':'')+(r.connected&&r.guid===data.primary?.guid?' connected':'')
    const check = el.querySelector('.manualcheck')
    if (check) check.checked = selected.has(r.name)
    if (area.children[index] !== el) area.insertBefore(el, area.children[index] || null)
  })
  for (const el of old.values()) el.remove()
  area.scrollTop = reset ? 0 : top
  if (focused?.isConnected && target && !focused.contains(document.activeElement))
    focused.querySelector(target)?.focus({preventScroll:true})
}

function adaptersView() {
  const cards = data.adapters || []
  const fingerprint = JSON.stringify(cards)
  const list = $('list')
  if (list.firstChild && list.adapterStamp === fingerprint) return
  list.adapterStamp = fingerprint
  const top = $('adapterRows')?.scrollTop || 0
  const focused = document.activeElement?.closest('#adapterRows article')?.adapterGuid
  const nameFocused = document.activeElement?.matches('.wifi-detail-name')
  list.innerHTML = '<div class="listhead row"><h1>网卡状态</h1><span class="counter">'+cards.length+'</span>'+
    '<button id="listenFromAdapters" class="pill neutral push">'+icon('radar')+'无线监听</button></div>'+
    '<div class="adaptgrid" id="adapterRows"></div>'
  $('listenFromAdapters').onclick = () => send('radio')
  const grid = $('adapterRows')
  for (const a of cards) {
    const primary = a.role === 'primary'
    const title = primary ? '主用网卡' : a.role === 'scout' ? '检测网卡' : '其他网卡'
    const live = a.state === 1
    const el = document.createElement('article')
    el.adapterGuid = a.guid
    el.className = 'panel'
    el.innerHTML = '<div class="row">'+icon(primary ? 'wifi':'radar')+'<h2>'+title+' · '+safe(a.name)+'</h2>'+
      '<span class="status row push'+(live?' on':'')+'">'+(live?'<i></i>已连接':'未连接')+'</span></div>'+
      '<p>'+safe(a.description)+'</p><div class="adapter-values"><span>Wi-Fi</span>'+
      wifiName(live?a.ssid:'',a.guid)+'<span>IPv4</span><span>'+safe(a.ipv4 || '—')+'</span>'+
      '<span>信号强度</span>'+bars(live?number(a.signal):null)+'</div>'+
      '<div class="row adapter-actions"><button class="pill neutral nearby-for-adapter">查看附近网络</button>'+
      '<button type="button" class="pill neutral restart-card">'+icon('refresh')+(a.restarting?'重启中…':'重启网卡')+'</button>'+
      '<span class="channel-status push">'+(a.channelWarning?'仅信道 '+safe(a.channelWarning):a.checkingChannel?'复查信道中…':'')+'</span></div>'
    const restart = el.querySelector('.restart-card')
    restart.disabled = Boolean(a.restartReason || a.restarting || live)
    restart.title = a.restartReason || (live?'网卡正在使用':'仅重启这张未连接的 Wi-Fi 网卡')
    restart.onclick = () => window.restartBox(a)
    const name = describeName(el,live?a.ssid:'',a.name)
    if (name) name.onclick = () => window.showWifiDetail(a.guid,a.ssid)
    const button = el.querySelector('.nearby-for-adapter')
    button.onclick = () => {
      adapterFilter = a.guid
      query = ''
      $('nav').querySelector('button').click()
    }
    grid.append(el)
    if (focused === a.guid) (nameFocused && name || button).focus({preventScroll:true})
  }
  if (!cards.length) grid.innerHTML = '<div class="empty">尚未识别到无线网卡</div>'
  grid.scrollTop = top
}

function logsView() {
  if (!$('loglist')) {
    $('list').innerHTML = '<div class="listhead row"><h1>运行日志</h1><span class="time">新记录在下方</span>'+
      '<button id="openLogs" class="pill neutral push">'+icon('logs')+'打开日志文件夹</button></div>'+
      '<div id="loglist" tabindex="0"></div>'
    $('openLogs').onclick = () => send('logs')
  }
  const area = $('loglist')
  const logs = data.logs || []
  const signature = JSON.stringify(logs)
  if (signature === area.signature) return
  const follow = area.scrollHeight-area.clientHeight-area.scrollTop<20
  area.signature = signature
  area.innerHTML = logs.map(entry => {
    const text = String(entry)
    const match = /^\[?(\d{2}:\d{2}:\d{2})\]?\s*/.exec(text)
    return '<div class="line">'+icon('logs')+(match ? '<time>'+match[1]+'</time>':'')+
      '<span>'+safe(match?text.slice(match[0].length):text)+'</span></div>'
  }).join('') || '<div class="empty">暂无运行记录</div>'
  if (follow) area.scrollTop = area.scrollHeight
}

function update(snapshot,force=false) {
  if (!snapshot) return
  data = snapshot
  const list = $('list')
  const change = view !== tab || !list.firstChild
  if (change) {
    if (view >= 0) tablePositions[view] = list.querySelector('#rows,#adapterRows,#loglist')?.scrollTop || 0
    list.replaceChildren()
    list.adapterStamp = null
    view = tab
    if (view < 2) tableShell()
  }
  if (view === 2) {
    adaptersView()
    $('listenFromAdapters').disabled = busyElsewhere()
    if (change) $('adapterRows').scrollTop = tablePositions[view]
    return
  }
  if (view === 3) { logsView(); return }
  const signature = JSON.stringify([mode, data.networks, data.adapters, data.selected, data.results, data.history,
    data.scanning, data.busy, data.task, data.preferred, data.monitor, data.usb, data.game, data.hotspot, data.wait, data.stopping, data.switching,
    data.allowed?.compare, data.allowed?.scan, data.compareText, data.phases, data.primary?.guid,
    data.scout?.guid, data.progress?.ssid])
  if (!change && !force && signature === list.signature) return
  list.signature = signature
  manual = isManual()
  selected = new Set(data.selected || (data.networks || []).filter(n=>n.selected).map(n=>n.ssid))
  indexReadings()
  toolbar()
  drawRows()
  if (change) $('rows').scrollTop = tablePositions[view]
}

window.renderList = update
window.viewNearbyForAdapter = guid => {
  if (!state.adapters?.some(a => a.guid === guid)) return false
  adapterFilter = guid
  query = ''
  tab = 0
  nav(tab)
  update(state,true)
  $('filters').value = guid
  $('filters').title = $('filters').selectedOptions[0].text
  $('search').value = ''
  $('rows').scrollTop = 0
  return true
}
window.listColumns = columns
window.getListSort = getSort
window.setListSort = (key,dir) => {
  if (!at(columns,key)) return
  sortInfo[0] = {key,dir:Number(dir)===-1?-1:1}
  if (view === 0 && data) drawRows(true)
}
