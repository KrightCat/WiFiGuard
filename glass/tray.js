'use strict'
const bridge = window.chrome.webview
const byId = id => document.getElementById(id)
const toggle = byId('toggle')
const controls = [...document.querySelectorAll('button')]
const operations = ['start','stop','cancel']
let state = null
let pressedEpoch = null, sentEpoch = null, sentAction = '', lockedUntil = 0, timer = 0

function fit() {
  // Tk's client pixels and the WebView's CSS pixels may differ on scaled displays.
  document.querySelector('main').style.transform = 'scale(' + innerWidth/338 + ',' + innerHeight/420 + ')'
}
window.addEventListener('resize',fit)
fit()

function speed(id, value) {
  let unit = 0
  while (value >= 1024 && unit < 3) { value /= 1024; unit++ }
  const number = byId(id)
  number.textContent = value.toFixed(unit === 0 || value >= 100 ? 0 : value >= 10 ? 1 : 2)
  number.nextElementSibling.textContent = ['B/s','KB/s','MB/s','GB/s'][unit]
}
function traffic(s) {
  const samples = (Array.isArray(s.samples) ? s.samples.slice(-60) : []).map(row =>
    Array.isArray(row) && row.length === 2 && row.every(n => Number.isFinite(n) && n >= 0) ? row : null)
  const latest = samples[samples.length - 1]
  const source = s.trafficName ? [s.trafficKind,s.trafficName].filter(Boolean).join(' · ') : ''
  byId('sourceName').textContent = byId('sourceName').title = source
  byId('source').hidden = !source
  const available = Boolean(source && latest)
  byId('empty').hidden = available
  document.querySelector('.rates').hidden = !available
  byId('chart').toggleAttribute('hidden',!available)
  if (!available) {
    byId('empty').textContent = source ? '正在等候流量数据' : '连接网络后显示实时流量'
    return
  }
  const max = Math.max(1,...samples.flat().filter(Number.isFinite))
  for (const [i, id] of ['down','up'].entries()) {
    speed(id,latest[i])
    let line = '', area = '', path = '', start = 0, end = 0
    const finish = () => {
      if (!path) return
      line += path + (start === end ? 'h.1' : '')
      area += path + 'V38H' + start + 'Z'
      path = ''
    }
    for (const [j, pair] of samples.entries()) {
      if (!pair) { finish(); continue }
      end = (129 - (samples.length - j - 1) * 128 / 59).toFixed(1)
      if (!path) start = end
      path += (path ? 'L' : 'M') + end + ' ' + (37 - 34 * pair[i] / max).toFixed(1)
    }
    finish()
    byId(id+'Line').setAttribute('d',line)
    byId(id+'Fill').setAttribute('d',area)
  }
}
function updateToggle() {
  if (!state) return
  const pending = state.epoch === sentEpoch
  const op = operations.includes(state.toggle) ? state.toggle : null
  const waiting = pending && Boolean(op)
  if (op && !waiting) toggle.dataset.op = op
  else delete toggle.dataset.op
  toggle.classList.toggle('pending',waiting || (!op && state.tone === 'busy'))
  toggle.disabled = !op || pending || performance.now() < lockedUntil
  byId('label').textContent = waiting ? (sentAction === 'start' ? '正在启动…' : '正在停止…') : state.label
  toggle.title = state.disabledReason || ''
}
function render(s) {
  state = s
  const body = document.body
  body.classList.toggle('dark',!!s.dark)
  body.dataset.backdrop = ['clear','acrylic'].includes(s.backdrop) ? s.backdrop : 'wall'
  body.style.setProperty('--frost',Number.isFinite(s.frost) ? Math.min(100,Math.max(0,s.frost)) / 100 : .5)
  body.dataset.tone = s.tone
  byId('status').textContent = s.status
  byId('adapter').textContent = byId('adapter').title = s.adapter || ''
  byId('mode').textContent = s.mode
  byId('card').classList.toggle('off',!s.ssid)
  byId('ssid').textContent = byId('ssid').title = s.ssid || 'Wi-Fi 未连接'
  const strength = byId('strength')
  strength.hidden = !s.ssid || !Number.isFinite(s.signal)
  if (!strength.hidden) {
    const value = Math.min(100,Math.max(0,Math.round(s.signal)))
    strength.classList.toggle('weak',value < 35)
    byId('signal').textContent = value + '%'
    strength.querySelectorAll('rect').forEach((bar,i) => bar.classList.toggle('on',value > i * 25))
  }
  traffic(s)
  updateToggle()
  byId('assess').disabled = !s.canAssess
  byId('hint').textContent = byId('hint').title = s.disabledReason || ('WiFiGuard ' + s.version)
}

function action(name) {
  if (state) bridge.postMessage({action:name,epoch:state.epoch})
}
toggle.addEventListener('pointerdown',() => { pressedEpoch = state?.epoch })
toggle.addEventListener('pointercancel',() => { pressedEpoch = null })
toggle.addEventListener('click',event => {
  const stalePress = event.detail && pressedEpoch !== null && pressedEpoch !== state?.epoch
  pressedEpoch = null
  if (!state || stalePress || toggle.disabled || !operations.includes(state.toggle)) return
  // Hold the old operation until the host reports a new epoch. Also guard
  // against a fast double click triggering the opposite operation.
  sentEpoch = state.epoch
  sentAction = state.toggle
  lockedUntil = performance.now() + 650
  updateToggle()
  clearTimeout(timer)
  timer = setTimeout(updateToggle,675)
  action(sentAction)
})
for (const button of document.querySelectorAll('[data-action]')) {
  button.addEventListener('click',() => {
    if (!button.disabled) action(button.dataset.action)
  })
}
document.addEventListener('keydown',event => {
  if (event.key === 'Escape') {event.preventDefault();action('dismiss');return}
  if (event.repeat && (event.key === 'Enter' || event.key === ' ')) {event.preventDefault();return}
  const keys = ['Tab','ArrowRight','ArrowLeft','ArrowUp','ArrowDown','Home','End']
  if (!keys.includes(event.key)) return
  event.preventDefault()
  const enabled = controls.filter(b => !b.disabled)
  const current = enabled.indexOf(document.activeElement)
  const back = event.key === 'ArrowLeft' || event.key === 'ArrowUp' || (event.key === 'Tab' && event.shiftKey)
  let next = current + (back ? -1 : 1)
  if (current === -1) next = back ? enabled.length - 1 : 0
  if (event.key === 'Home') next = 0
  if (event.key === 'End') next = enabled.length - 1
  enabled[(next+enabled.length) % enabled.length]?.focus()
})
bridge.addEventListener('message', event => {
  const msg = event.data
  if (msg?.type === 'state' && msg.state) render(msg.state)
})
bridge.postMessage({action:'ready'})
