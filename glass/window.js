// Only the borderless Windows host opts in. A regular browser keeps its own frame.
const titlebar = document.querySelector('main > header')
const caption = $('winControls'), edges = $('windowEdges')
const maximize = caption.querySelector('[data-op="maximize"]')
let integrated = false, maximized = false
let lastPress = null, lastDouble = -Infinity

window.windowChrome = function windowChrome(s) {
  const frame = s.window || {}
  integrated = frame.integrated === true
  maximized = integrated && frame.maximized === true
  const body = document.body
  body.classList.toggle('integrated',integrated)
  body.classList.toggle('maximized',maximized)
  // The host may fall back without changing the user's saved preference.
  const backdrop = ['acrylic','clear'].includes(frame.backdrop) ? frame.backdrop : 'wall'
  if (body.dataset.backdrop !== backdrop) body.dataset.backdrop = backdrop
  caption.hidden = !integrated
  edges.hidden = !integrated || maximized
  const label = maximized ? '还原' : '最大化'
  if (maximize.title !== label) {
    maximize.title = label
    maximize.setAttribute('aria-label',label)
  }
}

for (const button of caption.querySelectorAll('button')) {
  button.onclick = () => {
    if (integrated) send('window',{op:button.dataset.op})
  }
}
function dragArea(event) {
  return integrated && event.button === 0 &&
    !event.target.closest('button,#nav,.header-end,#winControls')
}
function doublePress() {
  lastPress = null
  lastDouble = performance.now()
  send('window',{op:'maximize'})
}
titlebar.addEventListener('pointerdown',event => {
  if (!dragArea(event) || !event.isPrimary) {
    lastPress = null
    return
  }
  event.preventDefault()
  const {screenX:x,screenY:y} = event, time = performance.now()
  // A native move loop can consume pointerup and prevent Chromium's dblclick.
  if (lastPress && time-lastPress.time < 480 &&
      Math.abs(x-lastPress.x) <= 4 && Math.abs(y-lastPress.y) <= 4) {
    doublePress()
    return
  }
  lastPress = {time,x,y}
  send('window',{op:'drag'})
})
titlebar.addEventListener('dblclick',event => {
  if (!dragArea(event)) return
  event.preventDefault()
  if (performance.now()-lastDouble > 480) doublePress()
})

// Match Win32 WMSZ_* edge codes. The native host owns capture and resizing.
for (let edge=1; edge<=8; edge++) {
  const grip = document.createElement('i')
  grip.dataset.edge = String(edge)
  grip.onpointerdown = event => {
    if (!integrated || maximized || event.button !== 0 || !event.isPrimary) return
    event.preventDefault()
    send('window',{op:'resize',edge})
  }
  edges.append(grip)
}
