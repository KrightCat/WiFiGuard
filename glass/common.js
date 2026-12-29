window.addEventListener('error',e=>window.chrome.webview.postMessage({action:'uiError',message:String(e.message).slice(0,150)}))
const $=id=>document.getElementById(id)
const paths={
exchange:'M3 7h17l-4-4M21 17H4l4 4',
x:'M5 5l14 14M19 5 5 19',clock:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M12 6v6l4 2',
wifi:'M2 8.5q10-9 20 0M5.3 12q6.7-6 13.4 0M8.5 15.5q3.5-3 7 0M11.9 19h.2',
pulse:'M1 12h5l4-9 4 18 4-9h5',
floating:'M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM11 11h7v5h-7z',
pin:'M8 3h8M9 3v6l-4 4v2h14v-2l-4-4V3M12 15v6',
box:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5',
bars:'M4 19v-3M9 19v-7M14 19V8M19 19V4',
down:'M12 3v17m-7-7 7 7 7-7',up:'M12 21V4m-7 7 7-7 7 7',
chip:'M5 5h14v14H5zM9 9h6v6H9zM9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3',
logs:'M5 3h11l4 4v14H5zM15 3v5h5M9 12h7M9 16h6',
moon:'M20.8 14A9 9 0 0 1 10 3.2 9.1 9.1 0 1 0 20.8 14Z',
sun:'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 1v2M12 21v2M1 12h2M21 12h2M4 4l1.5 1.5M18.5 18.5 20 20M4 20l1.5-1.5M18.5 5.5 20 4',
settings:'M9.5 4 10 2h4l.6 2.2 2 .9 2.1-1.1 2.4 3.5-1.6 1.9.3 2.1 2.2.9-.5 3.7-2.3.3-1.4 1.9.6 2.1-3.5 1.6-1.4-1.8h-2.6L9.5 22 6 20.4l.5-2.2-1.4-1.8-2.4-.4-.5-3.7 2.1-.9.4-2.1-1.6-1.8 2.4-3.3 2.1 1zM15.6 12a3.6 3.6 0 1 1-7.2 0 3.6 3.6 0 1 1 7.2 0',
shield:'M12 2l8 3v6q0 6-8 11-8-5-8-11V5zM8.5 11.8l2.3 2.3 4.9-5',
bolt:'M14 2 4 14h7l-1 8 10-12h-7z',
sliders:'M3 7h3m5 0h10M3 17h10m5 0h3M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0',
radar:'M12 12 21 3M21.5 9A10 10 0 1 1 15 2.5M17.9 11A6 6 0 1 1 13 6.1M13 12a1 1 0 1 1-2 0 1 1 0 1 1 2 0',
search:'M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0M16 16l5.5 5.5',
refresh:'M20 9a8.5 8.5 0 1 0-1 8M20 3v6h-6',chev:'M6 9l6 6 6-6',rise:'M6 15l6-6 6 6',tick:'M4 13l5 5L20 6',
lock:'M7 11V8a5 5 0 0 1 10 0v3M5 11h14v10H5zM12 15v2',
unlock:'M7 11V8a5 5 0 0 1 9.8-1.3M5 11h14v10H5z',
compare:'M5 19V9M12 19V3M19 19v-6',play:'M6 3l14 9-14 9z',stop:'M5 4h14q1 0 1 1v14q0 1-1 1H5q-1 0-1-1V5q0-1 1-1'
}
const icon=k=>'<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="'+paths[k]+'" '+(['stop','play'].includes(k)?'fill="currentColor"':'')+'/></svg>'
document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon))
const tabs=[['wifi','附近网络'],['compare','比较结果'],['chip','网卡状态'],['logs','运行日志']]
const modes=[['shield','自动模式'],['bolt','快速模式'],['sliders','手动模式']]
function chooser(id,items,fn){
 let el=$(id)
 el.innerHTML='<i class="seg-glider"></i>'+items.map(([s,n])=>'<button>'+icon(s)+n+'</button>').join('')
 let btns=[...el.querySelectorAll('button')]
 function highlight(i){
  btns.forEach((b,j)=>{b.classList.toggle('active',j==i);b.setAttribute('aria-pressed',i==j)})
  el.firstChild.style.width=btns[i].offsetWidth+'px'
  el.firstChild.style.transform='translateX('+btns[i].offsetLeft+'px)'
 }
 btns.forEach((b,i)=>b.onclick=()=>{highlight(i);fn(i)})
 highlight(0);return highlight
}
function curve(a){
 let dx=609/(a.length-1),s='M0 '+a[0]
 for(let i=1;i<a.length;i++){
 let x=(i-1)*dx,y=a[i-1],z=a[i]
 s+=' C'+(x+dx*.45)+' '+y+' '+(x+dx*.55)+' '+z+' '+(x+dx)+' '+z
 }return s
}
