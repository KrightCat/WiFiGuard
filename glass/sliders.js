// Keep the live lens separate from the committed selection. Only release can switch a tab.
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)')
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x))
const motion=new WeakMap()
let hand=null, suppressClick=false

function glassPose(g, x, y, speed, lift){
 const node=g.node
 const slip=clamp(speed/1550,-1,1)
 const strength=reduceMotion.matches?0:1
 const bulge=strength*(.088*lift+.133*Math.abs(slip))
 const tall=strength*(.21*lift-.139*Math.abs(slip))
 const tilt=strength*1.9*slip
 const up=strength*(y-2*lift)
 node.style.transform='translate3d('+x+'px,'+up+'px,0) rotate('+tilt+'deg) scale('+(1+bulge)+','+(1+tall)+')'
 node.style.setProperty('--glint',(42+35*slip)+'%')
 node.style.setProperty('--slope',(115+42*slip)+'deg')
 if(hand===g){
  for(const entry of g.buttons)entry.el.classList.toggle('near',entry===g.nearest)
 }
}
function rest(g){
 cancelAnimationFrame(g.frame)
 const active=g.track.querySelector('.active')
 g.node.style.transform='translateX('+active.offsetLeft+'px)'
 g.node.style.width=active.offsetWidth+'px'
 g.node.style.removeProperty('--glint')
 g.node.style.removeProperty('--slope')
 g.node.classList.remove('liquid')
 motion.delete(g.node)
}
function settle(g){
 if(reduceMotion.matches||!g.node.isConnected){rest(g);return}
 const start=performance.now()
 const from=g.x, dy=g.y, v=clamp(g.v,-540,540)
 // Underdamped spring. The amplitude follows the drag, with a bounded release velocity.
 function rebound(now){
  const t=Math.max(0,(now-start)/1000)
  if(t>.53||!g.node.isConnected){rest(g);return}
  const to=g.track.querySelector('.active').offsetLeft
  const fall=Math.exp(-12*t), c=Math.cos(19*t), s=Math.sin(19*t)
  const offset=clamp(from-to,-90,90)
  const extra=(from-to-offset)*Math.exp(-27*t)
  const b=(v+12*offset)/19
  const x=to+extra+fall*(offset*c+b*s)
  const speed=fall*(v*c-(19*offset+12*b)*s)
  glassPose(g,x,dy*fall*c,speed,fall*(c+.55*s))
  g.frame=requestAnimationFrame(rebound)
 }
 g.frame=requestAnimationFrame(rebound)
}
function follow(g,now){
 if(hand!==g)return
 const dt=clamp((now-g.last)/1000,.001,.05)
 g.last=now
 const before=g.x
 // Framerate-independent response, fast enough to track the finger.
 const ease=reduceMotion.matches?1:1-Math.exp(-85*dt)
 g.x+=(g.goal-g.x)*ease
 g.y+=(g.goalY-g.y)*ease
 g.v+=((g.x-before)/dt-g.v)*(1-Math.exp(-31*dt))
 glassPose(g,g.x,g.y,g.v,1)
 if(Math.abs(g.x-g.goal)+Math.abs(g.y-g.goal)>.015||Math.abs(g.v)>1){
  g.frame=requestAnimationFrame(t=>follow(g,t))
 }else g.frame=0
}
function target(g,e){
 const dx=(e.clientX-g.startX)/g.scale, dy=(e.clientY-g.startY)/g.scale
 if(Math.hypot(dx,dy)>5)g.dragged=true
 // Ordinary buttons only need the drag threshold to prevent accidental clicks.
 if(!g.track)return
 g.goalY=5*Math.tanh(dy/35)
 const cx=g.initial.center+dx
 const limit=clamp(cx,g.buttons[0].center,g.buttons.at(-1).center)
 const elastic=limit+24*Math.tanh((cx-limit)/32)
 g.goal=elastic-g.width/2
 g.nearest=g.buttons.reduce((best,k)=>Math.abs(k.center-cx)<Math.abs(best.center-cx)?k:best)
 g.outside=Math.abs(dy)>56
 if(!g.frame)g.frame=requestAnimationFrame(t=>follow(g,t))
}
function beginGlass(e){
 if(!e.isPrimary||e.button!==0||hand)return
 suppressClick=false
 const button=e.target.closest('button:enabled')
 if(!button)return
 const track=button.closest('.capsule')
 const g=hand={id:e.pointerId,button,track,startX:e.clientX,startY:e.clientY,dragged:false,
  scale:$('stage').getBoundingClientRect().width/$('stage').offsetWidth}
 if(!track)return
 const node=track.querySelector('.seg-glider')
 const prior=motion.get(node)
 if(prior)rest(prior)
 const buttons=[...track.querySelectorAll('button')].map(el=>({el,center:el.offsetLeft+el.offsetWidth/2}))
 const initial=buttons.find(k=>k.el===button)
 const x=button.offsetLeft
 Object.assign(g,{node,buttons,initial,nearest:initial,width:button.offsetWidth,
  x,y:0,goal:x,goalY:0,v:0,frame:0,last:performance.now()})
 button.setPointerCapture(e.pointerId)
 motion.set(node,g)
 document.body.classList.add('holding')
 track.classList.add('grabbed')
 node.style.width=g.width+'px'
 node.classList.add('liquid')
 glassPose(g,x,0,0,1)
}
function endGlass(e,cancel=false){
 const g=hand
 if(!g||(e&&e.pointerId!==g.id))return
 if(e&&!cancel)target(g,e)
 hand=null
 suppressClick=cancel||g.dragged
 if(!g.track)return
 cancelAnimationFrame(g.frame)
 document.body.classList.remove('holding')
 g.track.classList.remove('grabbed')
 for(const k of g.buttons)k.el.classList.remove('near')
 if(g.button.hasPointerCapture(g.id))g.button.releasePointerCapture(g.id)
 if(g.dragged&&!cancel&&!g.outside&&!g.nearest.el.classList.contains('active')){
  g.nearest.el.click()
  g.nearest.el.focus({preventScroll:true})
 }
 // A normal tap can use the existing CSS slide and native click.
 if(!g.dragged&&!cancel){rest(g);return}
 if(performance.now()-g.last>70)g.v=0
 settle(g)
}
document.addEventListener('pointerdown',beginGlass,true)
document.addEventListener('pointermove',e=>{
 if(hand?.id===e.pointerId)target(hand,e)
},{passive:true})
document.addEventListener('pointerup',e=>endGlass(e),true)
for(const name of ['lostpointercapture','pointercancel']){
 document.addEventListener(name,e=>endGlass(e,true),true)
}
window.addEventListener('blur',()=>endGlass(null,true))
window.addEventListener('resize',()=>endGlass(null,true))
document.addEventListener('visibilitychange',()=>{if(document.hidden)endGlass(null,true)})
document.addEventListener('keydown',e=>{
 if(hand && e.key==='Escape'){
  e.preventDefault();e.stopImmediatePropagation()
  endGlass(null,true)
 }
},true)
// Suppress only the pointer click following a drag. Keyboard and scripted activation stay usable.
document.addEventListener('click',e=>{
 if(suppressClick && e.detail>0){
  suppressClick=false;e.preventDefault();e.stopImmediatePropagation()
 }
},true)
