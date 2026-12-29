// This drawer always starts from the saved configuration, not a temporary role swap.
const drawer = $('drawer'), shade = $('shade')
const controls = new Map()
let request = 0, activePage = 0, settings = null, saving = null
let saveTimer = 0, finishing = false, lastBusy = false, composing = false
const pending = new Set()
const liveLook = new Set(['backdrop','frost','dark','animate','sortPref','dirPref'])
const speedRanges = ['speedSize','speedTransparency']
let speedTimer = 0, speedSentAt = -Infinity, lastSpeed = null
const pages = ['常规', '网卡', '评测', '高级']

function pref(key, label, glyph, widget) {
  controls.set(key, label)
  return '<label class="pref" for="pref-' + key + '">' + (glyph ? icon(glyph) : '') +
    '<span>' + label + '</span>' + widget + '</label>'
}
function toggle(key, label, glyph) {
  return pref(key, label, glyph, '<input class="switch" id="pref-' + key + '" type="checkbox" role="switch">')
}
function percent(key, label, glyph, min, max, step, value) {
  const id = 'pref-' + key
  return pref(key, label, glyph,
    '<input type="range" id="' + id + '" min="' + min + '" max="' + max + '" step="' + step +
    '" value="' + value + '" aria-label="' + label + '">' +
    '<output id="' + id + '-value" for="' + id + '"></output>')
}
function menu(key, label, glyph, choices) {
  return pref(key, label, glyph, '<select id="pref-' + key + '">' +
    Object.entries(choices).map(([k,v]) => '<option value="' + esc(k) + '">' + esc(v) + '</option>').join('') +
    '</select>')
}
function textField(key, label, kind='') {
  const field = kind === 'multiline'
    ? '<textarea id="pref-' + key + '" rows="3" placeholder="每行一项" spellcheck="false"></textarea>'
    : '<input id="pref-' + key + '" type="text" spellcheck="false" autocomplete="off"' +
        (kind === 'adapter' ? ' list="pref-adapters" placeholder="自动识别"' : kind === 'filter' ? ' placeholder="不限名称，支持 * 和 ?"' :
          kind === 'optional' ? ' placeholder="留空关闭"' : ' placeholder="多个地址用逗号分隔"') + '>'
  return pref(key, label, '', field)
}
function numberField(key, label, unit, low=.2, high=3600, integer=false) {
  const range = low + '–' + high
  return pref(key, label, '', '<span class="pref-number"><input id="pref-' + key +
    '" required type="number" min="' + low + '" max="' + high +
    '" step="' + (integer ? 1 : 'any') + '" title="' + range + ' ' + unit + '">' +
    '<small>' + unit + '</small></span>')
}
function group(title, fields, note='') {
  return '<h3>' + title + '</h3><article>' + fields + '</article>' +
    (note ? '<p class="prefnote">' + note + '</p>' : '')
}
function generalFields() {
  return group('外观',
    menu('backdrop','窗口背景','box',{acrylic:'桌面毛玻璃',clear:'透明',wall:'内置背景'}) +
    percent('frost','毛玻璃强度','sliders',0,100,1,50) +
    toggle('dark','深色外观','moon') + toggle('animate','曲线与贴边动效','pulse') +
    '<p id="frost-note" class="prefnote">0–10% 透出桌面，继续向右拖动加深磨砂。</p>') +
    '<div class="pref-speed-heading row"><h3>网速悬浮窗</h3>' +
    '<button class="mini push" id="pref-resetSpeedPosition" type="button" title="移回主屏右下角">' +
    icon('refresh') + '重置位置</button></div>' +
    '<article class="pref-speed">' + toggle('speedEnabled','显示网速悬浮窗','floating') +
    toggle('speedTopmost','始终置顶','pin') +
    toggle('speedDock','贴边自动收起','exchange') +
    percent('speedSize','大小','box',60,200,5,100) +
    percent('speedTransparency','背景透明度','sun',0,85,1,0) + '</article>' +
    '<p class="prefnote" id="pref-dock-note">拖至屏幕边缘松手即可吸附。收起后显示下载和上传速度，悬停展开，拖回中间解除吸附。</p>' +
    '<p class="prefnote">滑块实时预览并自动保存，透明度只调背景。双击小窗打开主窗口，右键打开快捷菜单。</p>' +
    group('启动与关闭',
    toggle('startup','登录 Windows 后自动启动','play') +
    toggle('silent_at_logon','自启时隐藏主窗口','moon') +
    toggle('auto_monitor','启动后自动开始监控','pulse') +
    menu('close_action','点击窗口 × 时','x', {ask:'每次询问',tray:'最小化到托盘',exit:'直接关闭'})) +
    '<p id="pref-startup-note" class="prefnote" hidden></p>' +
    group('附近网络',menu('sortPref','排序依据','compare',window.listColumns) +
      menu('dirPref','排列顺序','sliders',{'-1':'降序','1':'升序'}),
      '没有测量记录的网络始终排在末尾。')
}
function adapterFields() {
  return group('默认分工',
    textField('primary_interface','主用网卡','adapter') +
    textField('scout_interface','检测网卡','adapter'),
    '修改默认分工后，下次开始监控时生效。临时指定主用网卡，点击任一 Wi-Fi 卡上的“切换”。') +
    '<datalist id="pref-adapters"></datalist>' +
    group('可使用的网络',
      textField('ssid_filter','名称筛选','filter') +
      textField('trusted_open_ssids','信任的开放网络','multiline'),
      '默认只自动使用这张网卡在 Windows 中保存过的网络。名称筛选支持 * 和 ?，留空不限。开放网络请逐行填写完整名称，区分大小写。手动模式也会试连勾选的开放网络。') +
    group('游戏保护',
      textField('game_processes','游戏进程','multiline'),
      '每行一个 .exe 文件名。监控中发现游戏时暂停常规评测，尝试预连备用网络。留空关闭。') +
    group('隧道兼容',
      textField('tunnel_interface','隧道名称','optional') +
      textField('tunnel_description','设备描述','optional'),
      '默认遇到其他网卡或 VPN 上网时暂停比较。仅在两项都匹配且无线网卡未启用转发时，允许独立探测直连网络。') +
    group('手机热点保护',
      textField('protected_hotspot_ssids','热点完整名称','multiline'),
      '每行一个名称，留空可关闭保护。连上时暂停评测与自动换网，断开后恢复。') +
    group('设备恢复',toggle('usb_rescan','外置网卡丢失时重扫 USB 接口','refresh'),
      '每次丢失最多重扫两次。关闭后仍会等待网卡重新接入。') +
    '<div class="pref-usb">' + icon('shield') +
      '<p>手机 USB 共享接通时自动暂停监控，断开后继续。此保护与网卡重扫开关相互独立。</p></div>'
}
function reviewFields() {
  return group('观察与测速',
    numberField('survey_observe_seconds','一键或逐网评测观察时间','秒',5,60) +
    numberField('manual_observe_seconds','后台每个网络观察时间','秒',8,300) +
    numberField('manual_compare_interval_seconds','自动与手动模式每轮等待','秒',1,3600) +
    toggle('manual_download_enabled','少量下载测速','down'),
    '每个网络最多 2 MiB，每批最多 8 MiB。样本只在内存中使用。') +
    group('自动与手动模式的质量标准',
      numberField('manual_max_loss_percent','最大丢包率','%',0,20) +
      numberField('manual_max_latency_ms','最大延迟','ms',10,2000) +
      numberField('manual_max_jitter_ms','最大抖动','ms',1,500) +
      numberField('manual_min_download_mbps','最低下载参考','Mbps',.1,100)) +
    group('手动模式推荐',
      numberField('manual_score_margin','稳定性最小领先分数','分',1,50) +
      numberField('manual_speed_advantage_ratio','速度领先倍数','倍',1.1,5) +
      numberField('manual_recommend_cooldown_seconds','两次推荐最短间隔','秒',60,3600) +
      numberField('manual_same_network_cooldown_seconds','同一网络提醒间隔','秒',60,7200) +
      numberField('proposal_lifetime_seconds','切换建议有效期','秒')) +
    group('快速模式',
      numberField('quick_switch_margin','最小领先分数','分',0,100) +
      numberField('quick_switch_interval_seconds','最短切换间隔','秒'))
}
function advancedFields() {
  return group('联网检测',
    numberField('healthy_interval_seconds','正常检测间隔','秒') +
    numberField('failure_interval_seconds','故障检测间隔','秒') +
    numberField('failure_threshold','连续失败次数','次',2,20,true) +
    numberField('request_timeout_seconds','请求超时','秒') +
    numberField('probe_budget_seconds','联网检测总时限','秒') +
    numberField('connect_timeout_seconds','连接等待时限','秒') +
    numberField('scan_wait_seconds','扫描等待时间','秒')) +
    group('候选与重试',
      numberField('disconnected_retry_seconds','断开重试间隔','秒') +
      numberField('retry_interval_seconds','候选重试间隔','秒') +
      numberField('cooldown_seconds','失败网络冷却时间','秒') +
      numberField('minimum_signal_percent','最低信号','%',0,100,true) +
      numberField('max_candidates_per_round','每轮候选上限','个',1,50,true) +
      numberField('scout_max_candidates_per_round','检测网卡每轮候选数','个',1,10,true) +
      numberField('scout_interval_seconds','后台比较间隔','秒') +
      numberField('candidate_max_age_seconds','候选有效时间','秒')) +
    group('丢包检测',
      numberField('quality_interval_seconds','质量检测间隔','秒') +
      numberField('quality_packets_per_target','每目标检测包数','个',2,10,true) +
      numberField('quality_timeout_ms','单包超时','ms',100,2000,true)) +
    group('检测地址',
      textField('probe_hosts','检测域名') +
      textField('dns_servers','DNS 地址') +
      textField('quality_targets','丢包检测地址'),
      '每项填写 1 至 5 个地址，用逗号分隔。DNS 和丢包检测使用 IPv4 地址。')
}

const field = key => $('pref-' + key)
function showPage(index) {
  activePage = index
  drawer.querySelectorAll('.pref-tabs button').forEach((button, i) => {
    button.setAttribute('aria-selected', String(i === index))
    button.tabIndex = i === index ? 0 : -1
  })
  drawer.querySelectorAll('.pref-page').forEach((section,i) => { section.hidden = index !== i })
  $('pref-body').scrollTop = 0
  $('pref-busy').hidden = !settings?.busy || index === 0
}
function status(text, error=false) {
  $('pref-status').textContent = text
  $('pref-status').classList.toggle('error',error)
}
function initialize() {
  controls.clear()
  drawer.innerHTML =
    '<div class="row"><h2 id="prefsTitle">设置</h2><button id="closePrefs" class="round push" aria-label="关闭设置">' +
    icon('x') + '</button></div>' +
    '<div class="pref-tabs" role="tablist" aria-label="设置分类">' +
    pages.map((label,i) => '<button id="pref-tab-' + i + '" role="tab" aria-controls="pref-page-' + i + '">' + label + '</button>').join('') +
    '</div><div id="pref-body"><p id="pref-loading" role="status">正在读取设置与 Windows 自启状态…</p>' +
    '<p id="pref-busy" class="prefnote" hidden>正在运行任务。修改网络参数前请先停止监控，或等待当前任务结束。</p>' +
    '<div id="pref-fields" hidden>' +
    [generalFields(),adapterFields(),reviewFields(),advancedFields()].map((html,i) =>
      '<section class="pref-page" role="tabpanel" id="pref-page-' + i + '" aria-labelledby="pref-tab-' + i + '">' + html + '</section>').join('') +
    '</div></div>' +
    '<div class="sheetfooter"><div id="pref-status" role="status"></div>' +
    '<button class="pill neutral" id="discardPrefs" hidden>放弃未保存</button>' +
    '<button class="pill primary" id="donePrefs">完成</button></div>'
  drawer.querySelectorAll('.pref-tabs button').forEach((b,i) => {
    b.onclick = () => showPage(i)
    b.onkeydown = event => {
      if (!['ArrowLeft','ArrowRight'].includes(event.key)) return
      event.preventDefault()
      showPage((i + pages.length + (event.key === 'ArrowRight' ? 1 : -1)) % pages.length)
      $('pref-tab-' + activePage).focus()
    }
  })
  $('donePrefs').onclick = $('closePrefs').onclick = () => prefs(false)
  field('resetSpeedPosition').onclick = () => send('resetSpeedPosition')
  field('speedDock').setAttribute('aria-describedby','pref-dock-note')
  $('discardPrefs').onclick = () => {
    if (saving) return
    pending.clear()
    prefs(false)
  }
  // A delayed startup response or a pause in Chinese typing must not submit
  // uncommitted IME text as an adapter name or a protected hotspot.
  $('pref-fields').oncompositionstart = () => {
    composing = true
    clearTimeout(saveTimer)
    saveTimer = 0
  }
  $('pref-fields').oncompositionend = event => {
    composing = false
    edit(event)
  }
  $('pref-fields').oninput = edit
  $('pref-fields').onchange = event => {
    if (event.target === field('frost')) flushLook()
    if (speedRanges.includes(event.target.id.slice(5))) flushSpeed()
    if (saveTimer && pending.has(event.target.id.slice(5))) saveNow()
  }
  showPage(0)
}
function prefs(open) {
  if (open !== drawer.inert) return
  if (!open) {
    flushLook()
    if (speedTimer) flushSpeed()
    if (saving || pending.size) {
      finishing = true
      saveNow()
      return
    }
  }
  clearTimeout(saveTimer)
  saveTimer = 0
  finishing = false
  composing = false
  settings = null
  request++
  if (open) {
    initialize()
    blockPage(true)
  } else if ($('veil').hidden) {
    blockPage(false)
    $('settings').focus({preventScroll:true})
  }
  drawer.inert = !open
  shade.classList.toggle('open',open)
  drawer.setAttribute('aria-hidden',String(!open))
  if (open) {
    $('closePrefs').focus({preventScroll:true})
    send('settings',{request})
  } else send('settingsClosed')
}
function fill(msg) {
  settings = msg
  $('pref-loading').hidden = true
  $('pref-fields').hidden = false
  const sort = getListSort()
  const items = {...msg.preferences, ...msg.config, ...getAppearance(), startup:!!msg.startup,
                 sortPref:sort.key, dirPref:sort.dir}
  for (const [key,value] of Object.entries(items)) {
    const input = field(key)
    if (!input) continue
    if (input.type === 'checkbox') input.checked = !!value
    else input.value = Array.isArray(value) ? value.join(['protected_hotspot_ssids','trusted_open_ssids','game_processes'].includes(key) ? '\n' : ', ') : value
  }
  const error = msg.startup == null
  field('startup').disabled = error || !msg.admin
  if (error || !msg.admin) {
    $('pref-startup-note').hidden = false
    $('pref-startup-note').textContent = error ? '无法读取 Windows 自启状态，其余设置仍可保存。' :
      '更改开机自启时需要以管理员身份运行。'
  }
  for (const adapter of msg.adapters || []) $('pref-adapters').append(new Option(adapter,adapter))
  lastBusy = !!(state.busy || state.scanning)
  setBusy(settings.busy)
  updateFrost()
  syncSpeed()
  // Initialize once per drawer open. Older dashboard snapshots can arrive mid-drag.
  for (const key of speedRanges) {
    const input = field(key)
    input.value = state.appearance?.[key] ?? input.defaultValue
    updatePercent(input)
  }
  lastSpeed = speedValues()
  speedSentAt = -Infinity
  status('更改会自动保存')
  showPage(activePage)
}

function setBusy(busy) {
  settings.busy = !!busy
  for (const key of Object.keys(settings.config)) {
    const input = field(key)
    if (input) input.disabled = settings.busy
  }
  $('pref-busy').hidden = !settings.busy || activePage === 0
}
// The floating window can hide itself while the settings drawer remains open.
// Keep these flags out of the main window's cached appearance and sort writes.
function syncSpeed() {
  field('speedEnabled').checked = state.appearance?.speedEnabled === true
  field('speedTopmost').checked = state.appearance?.speedTopmost !== false
  field('speedDock').checked = state.appearance?.speedDock !== false
}
window.syncSettingsBusy = busy => {
  if (settings) {
    describeFrost()
    syncSpeed()
  }
  if (settings && busy !== lastBusy) {
    lastBusy = busy
    setBusy(busy)
  }
}
function describeFrost() {
  const note = $('frost-note')
  note.hidden = field('backdrop').value !== 'acrylic'
  const text = state.window?.backdrop === 'wall' && state.appearance?.backdrop === 'acrylic'
    ? '当前系统未启用透明效果，暂时显示内置背景。'
    : '0–10% 透出桌面，继续向右拖动加深磨砂。'
  if (note.textContent !== text) note.textContent = text
}
function updatePercent(range) {
  const value = range.value + '%'
  const fraction = (range.valueAsNumber - range.min) / (range.max - range.min)
  range.style.setProperty('--fill',fraction * 100 + '%')
  range.setAttribute('aria-valuetext',value)
  $(range.id + '-value').value = value
}
function updateFrost() {
  const range = field('frost')
  range.closest('.pref').hidden = field('backdrop').value !== 'acrylic'
  describeFrost()
  updatePercent(range)
}
function speedValues() {
  return {speedSize:field('speedSize').valueAsNumber,
          speedTransparency:field('speedTransparency').valueAsNumber}
}
function flushSpeed() {
  clearTimeout(speedTimer)
  speedTimer = 0
  if (!settings) return
  const values = speedValues()
  if (speedRanges.every(key => values[key] === lastSpeed[key])) return
  lastSpeed = values
  speedSentAt = performance.now()
  send('speedAdjust',values)
}
function previewSpeed(input) {
  updatePercent(input)
  if (speedTimer) return
  const wait = 32 - (performance.now() - speedSentAt)
  if (wait > 0) speedTimer = setTimeout(flushSpeed,Math.ceil(wait))
  else flushSpeed()
}

function edit(event) {
  if (!settings || event.target.disabled || event.isComposing || composing) return
  const input = event.target
  const key = input.id.slice(5)
  if (!controls.has(key)) return
  finishing = false
  if (speedRanges.includes(key)) {
    previewSpeed(input)
    if (!saving && !pending.size) status('已实时更新')
    return
  }
  if (key === 'speedEnabled' || key === 'speedTopmost' || key === 'speedDock') {
    send('appearance',{[key]:input.checked})
    if (!saving && !pending.size) status('已实时更新')
    return
  }
  if (liveLook.has(key)) {
    if (key === 'sortPref' || key === 'dirPref') {
      setListSort(field('sortPref').value,Number(field('dirPref').value))
    } else {
      updateFrost()
      setLook(field('dark').checked,field('animate').checked,
              field('backdrop').value,field('frost').valueAsNumber)
    }
    saveLook(key === 'frost')
    if (!saving && !pending.size) status('已实时更新')
    return
  }
  pending.add(key)
  input.removeAttribute('aria-invalid')
  clearTimeout(saveTimer)
  saveTimer = 0
  if (input.type === 'checkbox' || input.tagName === 'SELECT') return saveNow()
  status('输入完成后自动保存')
  saveTimer = setTimeout(saveNow,600)
}

function valueFor(key) {
  const input = field(key)
  if (input.type === 'checkbox') {
    return key in settings.config ? Number(input.checked) : input.checked
  }
  if (input.type === 'number') {
    if (!input.validity.valid) {
      throw Error(controls.get(key) + '需为 ' + input.title + (input.step === '1' ? '（整数）' : ''))
    }
    return input.valueAsNumber
  }
  if (['protected_hotspot_ssids','trusted_open_ssids','game_processes'].includes(key)) {
    const names = input.value.split(/\r?\n/).filter(name => name.trim().length > 0)
    if (key === 'game_processes') return names.map(s=>s.trim())
    const limit = key === 'trusted_open_ssids' ? 64 : 20
    if (names.length > limit) throw Error('最多可添加 ' + limit + ' 个名称')
    if (names.some(s=>new TextEncoder().encode(s).length > 32)) throw Error('每个网络名称最多 32 个字节')
    return names
  }
  if (Array.isArray(settings.config[key])) {
    const addresses = input.value.split(/[,，]/).map(v=>v.trim()).filter(Boolean)
    if (!addresses.length || addresses.length > 5) throw Error(controls.get(key) + '需填写 1 至 5 个地址')
    return addresses
  }
  if (['ssid_filter','tunnel_interface','tunnel_description'].includes(key)) return input.value.trim()
  if (key === 'primary_interface' || key === 'scout_interface') {
    if (input.value.trim() && field('primary_interface').value.trim().toLowerCase() === field('scout_interface').value.trim().toLowerCase())
      throw Error('主用和检测需要选择两张不同的网卡')
  }
  return input.value.trim()
}
function failed(key,message) {
  const input = field(key)
  if (input) {
    input.setAttribute('aria-invalid','true')
    // Autosave must not move the caret out of the current field.
    if (finishing && !input.disabled) {
      showPage(Number(input.closest('.pref-page').id.split('-').pop()))
      input.focus()
      input.scrollIntoView({block:'center'})
    }
  }
  finishing = false
  $('discardPrefs').hidden = false
  status(message,true)
}
function saveNow() {
  clearTimeout(saveTimer)
  saveTimer = 0
  if (!settings || saving || composing) return
  const payload = {config:{}, preferences:{}}
  const keys = []
  let invalid
  for (const key of pending) {
    try {
      if (field(key).disabled) throw Error('任务进行中，暂时无法保存网络参数。')
      const value = valueFor(key)
      const section = key === 'startup' ? payload :
                      key in settings.preferences ? payload.preferences : payload.config
      section[key] = value
      keys.push(key)
    } catch (error) {
      if (!invalid) invalid = [key,error.message]
    }
  }
  if (!keys.length) {
    if (invalid) return failed(...invalid)
    if (finishing) prefs(false)
    return
  }
  // Keep edits received during an asynchronous startup operation for the next request.
  for (const key of keys) {
    field(key).removeAttribute('aria-invalid')
    pending.delete(key)
  }
  saving = {keys,payload}
  $('discardPrefs').hidden = true
  status('正在保存…')
  send('saveSettings',{request:++request,...payload})
}

function settingsResult(msg) {
  if (drawer.inert || (msg.request != null && request !== msg.request)) return
  if (!saving) {
    if (msg.ok) fill(msg)
    else $('pref-loading').textContent = msg.error || '无法读取设置，请稍后重试。'
    return
  }
  const {keys,payload} = saving
  saving = null
  if (!msg.ok) {
    for (const key of keys) pending.add(key)
    const error = msg.error || '保存失败，请重试。'
    const key = keys.find(k=>error.includes(k))
    failed(key || keys[0], key ? error.replace(key,controls.get(key)) : error)
    return
  }
  settings.config = {...settings.config,...payload.config,...msg.config}
  settings.preferences = {...settings.preferences,...payload.preferences,...msg.preferences}
  if (msg.busy != null) setBusy(msg.busy)
  // Never refill form fields here. The user may already have moved the switch back.
  if (saveTimer || composing) return
  if (pending.size) return saveNow()
  status(Object.keys(payload.config).length ? '已保存，下次监控使用新参数' : '已自动保存')
  if (finishing) prefs(false)
}

$('settings').onclick = () => prefs(true)
shade.onclick = e => { if (e.target === shade) prefs(false) }
drawer.addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    event.stopPropagation()
    prefs(false)
  }
  if (event.key !== 'Tab') return
  const options = [...drawer.querySelectorAll('button:enabled,input:enabled,select:enabled,textarea:enabled')]
    .filter(el => el.tabIndex >= 0 && el.getClientRects().length && !el.closest('[inert]'))
  const first = options[0], last = options.at(-1)
  if (!options.length) return
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
})
window.prefs = prefs
window.settingsResult = settingsResult
