'use strict';
const embedded=typeof mount!=='undefined'?mount:null;
const scope=embedded?.root||document;
const $=s=>scope.querySelector(s),all=s=>[...scope.querySelectorAll(s)];
const stage=$('#stage'),scene=$('#scene'),d=$('dialog'),catalog=$('#catalog');
const names=["Розовый «Барби»","Белый","Бирюзовый","Бирюзовый прозрачный","Голубой марбл","Голубой пастельный","Грэнни Смит","Древесный","Жёлтый","Жёлтый марбл","Жёлтый прозрачный","Зелёный марбл","Зелёный прозрачный","Красный","Красный марбл","Красный прозрачный","Лаймовый марбл","Лиловый","Розовый марбл","Лунный","Мятный пастельный","Ночной переливающийся","Оранжевый","Оранжевый пастельный","Оранжевый прозрачный","Персиковый","Прозрачный","Розовый","Розовый пастельный","Синий прозрачный","Фиолетовый марбл","Чёрный"];
const base=['#ef91c7','#f9f8f8','#00c8bb','#108694','#68dafa','#9fc6ca','#a0d500','#47412b','#f2ee00','#ffdf04','#ffe015','#006449','#128262','#bd052d','#762827','#f50404','#75b600','#782482','#ae066a','#eee6bd','#a4eaaa','#202043','#e64b00','#ffc45c','#ff9d00','#e3dac6','#e4e6ea','#d43382','#efb7d1','#0347c1','#392969','#111019'];
const order=[4,14,11,31,26,...names.map((_,i)=>i).filter(i=>![4,14,11,31,26].includes(i))];
for(const stock of embedded?.legacy||[]){
 names[stock.index]=stock.name;order.push(stock.index);
 base[stock.index]='#8c8590'
}
const textured=new Set([0,4,5,9,11,14,16,18,20,21,23,28,30]);
const art=[[null,null],[null,null]];
let side=0,kit=0,idx=embedded?.atlas??31,paper=0,editing=0,yaw=0,frame=0,drag=null;
const file=i=>"/assets/supplier/"+String(i).padStart(2,'0')+'.jpg';
const visibleStock=all('.stock canvas:first-child'),previousStock=all('.stock .previous'),stickers=all('.sticker'),sleeves=all('.paper');
const N=visibleStock[0].width;
// A permanent pair per face keeps the decoded material on the compositor.
const boards=visibleStock;
for(const c of boards){
 const g=c.getContext('2d');
 g.beginPath();g.arc(N/2,N/2,N/2-1,0,Math.PI*2);g.clip()
}
// Calibrated against the stock photos on a light background. Keep the
// transmitted luminance separate from the dye, grooves and printed label.
// Sample colours run from the centre through the playing area to the rim.
const films=new Map([
 [3, {pass:.67,ink:['#19d7df','#00a6b5','#007383']}],
 [10,{pass:.53,ink:['#ffe200'],yellow:true}],
 [12,{pass:.66,ink:['#04a87e','#029770','#008363']}],
 [15,{pass:.68,ink:['#ff0500','#ff0700','#ff0a00']}],
 [24,{pass:.56,ink:['#ff9200','#ffab00','#ffb900']}],
 [29,{pass:.64,ink:['#0075ff','#0052e5','#0032bb']}]
]);
const isGlass=i=>i===26||films.has(i);
const ambientOpacity=parseFloat(getComputedStyle(embedded?.root.host||document.documentElement).getPropertyValue('--ambient-opacity'));
// A single screen-space background passes through the dye. Keep the dye
// separate from rotating grooves, paper and specular light.
const filterScene=$('#filterScene'),dyeModel=$('#dye'),dyeCanvas=$('#dye canvas'),oldDye=$('#dye .previous');
const barrel=$('.barrel');
const gloss=i=>films.has(i)?.60:i===26?.82:1;
// Only opaque video export samples a backdrop. The editor uses the real page.
const lightStill=embedded?document.querySelector('#ambientBg .ambient-still'):$('#lightbox img');
let pose=0;
function lightSource(){
 const video=embedded&&document.querySelector('#ambientBg.is-playing video');
 return video&&video.readyState>=2?video:lightStill
}
function lightOffset(){
 if(embedded||!lightStill.offsetWidth)return 0;
 const x=getComputedStyle(lightStill).transform;
 return x==='none'?0:new DOMMatrixReadOnly(x).m41/lightStill.offsetWidth
}
let glossNow=gloss(idx);
const shineLayers=all('.shine'),bevels=all('.bevel');
function reflect(depth){
 for(const el of shineLayers)el.style.opacity=String(glossNow*(1-depth*.72))
}
function updateLight(){
 stage.classList.toggle('glass',isGlass(idx));
 reflect(Math.abs(Math.sin(yaw*Math.PI/180)))
}
const images=new Map();
const spin=$('#spin');
const clamp=(v,l,h)=>Math.max(l,Math.min(h,v));
// Preview only. Order duration limits are independent of this geometry.
const cutStart=146.5,cutEnd=60,cutWidth=cutStart-cutEnd;
const defaultCut=()=>({pitch:8.5,gap:2});
const queues=[[],[]],positions=[0,0],settings=[defaultCut(),defaultCut()];
let rpm=100/3,running=false,angle=0,raf=0,viewZoom=1;
const moving=[...all('.stock'),...stickers];
const motor={time:0,start:0,end:0,velocity:0,goal:0,origin:0};
// Integrate smoothstep analytically, including elapsed time between rendered frames.
function sample(t){
 const dt=Math.max(0,t-motor.start),length=motor.end-motor.start;
 const x=length?Math.min(1,dt/length):1;
 const {velocity:v,goal:w}=motor;
 return [motor.origin+length*(v*x+(w-v)*(x*x*x-.5*x*x*x*x))+w*Math.max(0,dt-length),
         v+(w-v)*x*x*(3-2*x)]
}
function renderSpin(now){
 const [a]=sample(Math.max(now,motor.start));angle=a%360;
 const transform='rotate('+angle+'deg)';
 for(const el of moving)el.style.transform=transform;
 raf=running||now<motor.end?requestAnimationFrame(renderSpin):0
}
function drive(on){
 const now=performance.now(),[a,v]=sample(now),ramp=on?(running?580:870):1250;
 Object.assign(motor,{origin:a%360,velocity:v,goal:on?rpm*.006:0,start:now,end:now+ramp});
 running=on;spin.setAttribute('aria-pressed',String(on));
 spin.setAttribute('aria-label',on?'Приостановить вращение':'Запустить вращение');
 cancelAnimationFrame(raf);renderSpin(now);
 $('#listen').textContent=on?'Пауза':'Слушать'
}
function rateName(){return rpm===45?'45':'33⅓'}
function layout(k){
 const {pitch,gap}=settings[k],tracks=queues[k];
 if(!tracks.length&&queues[1-k].length)return {blank:true,used:0,bands:[]};
 if(!tracks.length)return {demo:true,used:cutStart-71.1,bands:[[.915,cutStart/150],[.78,.909],[.638,.774],[.474,.632]],end:.474};
 const step=rpm/60/pitch,bands=[];let used=0;
 for(let j=0;j<tracks.length;j++){
  if(j)used+=gap>0?Math.max(.7,step*gap):0;
  let outer=(cutStart-used)/150;used+=step*tracks[j].duration;
  let inner=Math.max(cutEnd/150,(cutStart-used)/150);
  if(outer>inner)bands.push([inner,outer])
 }
 return {used,bands,pitch,end:Math.max(cutEnd/150,(cutStart-used)/150),demo:false}
}
function material(i){
 if(!images.has(i)){
  const im=new Image();im.decoding='async';images.set(i,im);im.src=file(i);
  if(images.size>4)images.delete(images.keys().next().value);
 }
 return images.get(i)
}
const grooveCache=new Map(),surface=document.createElement("canvas");
surface.width=surface.height=N;
function draw(){
 const i=idx,glass=isGlass(i),film=films.get(i),im=textured.has(i)&&!glass?material(i):null;

 const ctx=surface.getContext('2d');ctx.clearRect(0,0,N,N);
 // Use a thin surface coat. Most colour comes from filtering incident light,
 // so the yellow stays saturated and the stripes retain their actual width.
 ctx.globalAlpha=i===26?.07:film?1-film.pass*1.35:1;
 const ink=film?.ink;
 scene.style.setProperty('--rim',ink?.at(-1)??base[i]);
 if(ink?.length===3){
  const dye=ctx.createRadialGradient(N/2,N/2,0,N/2,N/2,N/2);
  dye.addColorStop(0,ink[0]);dye.addColorStop(.36,ink[0]);
  dye.addColorStop(.69,ink[1]);dye.addColorStop(1,ink[2]);
  ctx.fillStyle=dye
 }else ctx.fillStyle=ink?.[0]??base[i];
 {
  // The lens is radial and identical on both sides. It follows the position
  // of the record but never paints or copies the background image.
  const lens=dyeCanvas.getContext('2d'),n=dyeCanvas.width;
  lens.save();lens.scale(n/N,n/N);
  lens.fillStyle=film?ctx.fillStyle:'#ffffff';
  lens.fillRect(0,0,N,N);lens.restore()
 }
 ctx.fillRect(0,0,N,N);
 if(im?.naturalWidth){
  // Sample the central material, inside the photographed rim and display stand.
  const crop=i===30?.49:i===21?.54:.576;
  const w=im.naturalWidth*crop;
  ctx.drawImage(im,(im.naturalWidth-w)/2,(im.naturalHeight-w)/2,w,w,0,0,N,N)
 }

 for(let k=0;k<2;k++){
  const g=boards[k].getContext('2d');
  g.clearRect(0,0,N,N);
  g.save();
  if(k){g.translate(N,0);g.scale(-1,1)}
  g.drawImage(surface,0,0);g.restore()
  const plan=layout(k),dark=[7,11,14,21,30,31].includes(i);
  const key=JSON.stringify([plan,dark,glass,!!film,i===10]);
  if(!grooveCache.has(key)){
   const layer=document.createElement('canvas');layer.width=layer.height=N;
   paintGrooves(layer.getContext('2d'),plan,dark,glass,film,i);
   if(grooveCache.size>=4)grooveCache.delete(grooveCache.keys().next().value);
   grooveCache.set(key,layer)
  }
  g.drawImage(grooveCache.get(key),0,0)
 }
}
function paintGrooves(g,plan,dark,glass,film,i){
  const shade=g.createRadialGradient(N/2,N/2,0,N/2,N/2,N/2);
  const put=(r,a)=>shade.addColorStop(clamp(r,0,1),'rgba('+(a>0?'255,255,255,':'12,6,26,')+Math.abs(a)+')');
  put(0,0);put(.338,0);put(.39,dark?.012:-.014);
  // Group subpixel turns into a fine texture. Vary the envelope slowly so
  // resizing or rotating the 768 px surface does not create hard moiré rings.
  const density=clamp((plan.pitch??8.5)*30,110,280);
  for(const [a,b] of plan.bands){
   const count=Math.max(1,Math.round((b-a)*density)),step=(b-a)/count;
   put(a,0);
   for(let n=0;n<count;n++){
    const r=a+n*step,k=.055+.011*Math.sin(n*.49)+.006*Math.sin(n*1.78);
    put(r+step*.18,dark?k:-k);put(r+step*.70,dark?.013:-.013)
   }
   put(b,0)
  }
  if(glass){
   put(.978,-.014);put(.980,-.092);put(.984,.31);put(.987,-.08);put(.991,-.25);put(.995,-.45);put(1,-.48)
  }else{
   put(.979,0);put(.993,dark?.028:-.045);put(.996,-.11);put(1,-.12)
  }
  g.fillStyle=shade;g.fillRect(0,0,N,N);
  const tone=g.createLinearGradient(0,0,N*.85,N);
  tone.addColorStop(0,i===10?'#fff39c0b':'#ffffff14');tone.addColorStop(.52,'#ffffff00');tone.addColorStop(1,i===10?'#b748000e':'#16092312');
  g.save();if(film&&!film.yellow)g.globalAlpha=.38;
  g.fillStyle=tone;g.fillRect(0,0,N,N);g.restore();
  if(!plan.blank){
  const outer=plan.end,lock=Math.max(.367,outer-.055);
  g.beginPath();
  for(let j=0;j<=780;j++){
   const t=j/780,phase=t*10*Math.PI,r=N*.5*(outer-(outer-lock)*Math.min(1,1.25*t));
   g.lineTo(N/2+r*Math.cos(phase),N/2+r*Math.sin(phase))
  }
  g.strokeStyle=dark?'#ffffff30':'#19062423';g.lineWidth=1.15;g.stroke()
  }
}
function updateSide(){
 all('#sides button').forEach((b,j)=>b.setAttribute('aria-pressed',j===side));
}
// The two artwork summaries describe the whole order, independent of the preview angle.
function artworkSummary(i,row){
 if(row[0]&&row[1])return i?'Лицо и оборот':'Стороны A и B';
 if(row[0])return i?'Только лицо':'Только A';
 if(row[1])return i?'Только оборот':'Только B';
 return i?'Лицо и оборот':'Стороны A и B'
}
function updateArtButtons(){
 all('#artButtons button').forEach((b,i)=>{
  b.classList.toggle('filled',art[i].some(Boolean));
  b.querySelector('small').textContent=artworkSummary(i,art[i])
 })
}
function rotate(degrees){
 yaw=degrees;
 const rad=yaw*Math.PI/180,cos=Math.cos(rad),sin=Math.sin(rad),s=Number(cos<0);
 if(s!==side){
  side=s;updateSide();syncSide();
  dyeModel.style.translate=side?'0 0 calc(-1 * var(--lip))':'0 0 var(--lip)'
 }
 // The centre stays on the vertical hinge. One continuous near edge
 // moves right-to-left on a left swipe, including when B becomes visible.
 const near=sin*(s?-1:1),depth=Math.abs(sin);
 scene.style.transform=filterScene.style.transform='rotateY('+yaw+'deg)';
 // The edge is visible only in profile, never through the centre of clear stock.
 barrel.style.opacity=String(Math.max(0,1-Math.abs(cos)*18));
 const edge=bevels[s];
 edge.style.transform=near<0?'scaleX(-1)':'none';
 edge.style.opacity=String(depth*.91);
 reflect(depth)
}
const sleeveModel=$('#cover'),discModel=$('#vinyl');
function sizeModel(){
 const width=scene.clientWidth;if(!width)return;
 stage.style.setProperty('--camera',width*2.7+'px');
 stage.style.setProperty('--lip',Math.max(1,width/300)+'px')
}
sizeModel();
new ResizeObserver(sizeModel).observe(scene);

// Reproducible fine paper fibres. Only applied to mockups, never to print assets.
const paperGrain=document.createElement('canvas');
paperGrain.width=paperGrain.height=192;
{
 let seed=812;
 const rand=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)/4294967296);
 const g=paperGrain.getContext('2d'),image=g.createImageData(192,192);
 for(let i=0;i<image.data.length;i+=4){
  const tone=rand()<.52?16:255;
  image.data[i]=image.data[i+1]=image.data[i+2]=tone;
  image.data[i+3]=Math.floor(rand()*20)
 }
 g.putImageData(image,0,0);
 for(let i=0;i<460;i++){
  const x=192*rand(),y=192*rand();
  g.strokeStyle=rand()<.5?'#23181009':'#ffffff14';
  g.beginPath();g.moveTo(x,y);g.lineTo(x+rand()*6-3,y+rand()*4-2);g.stroke()
 }
 scene.style.setProperty('--grain','url('+paperGrain.toDataURL()+')')
}
const easePart=t=>{t=clamp(t,0,1);return t*t*(3-2*t)};
let modeFrame=0,modeTarget=0;
function placeMode(p){
 pose=p;
 const pair=easePart(p),insert=easePart((p-1)/.8),grow=easePart((p-1.28)/.72);
 const tx=-.53+.32*pair+.21*insert,vx=.22*(pair-insert);
 sleeveModel.style.visibility=p===0?'hidden':'visible';
 sleeveModel.style.setProperty('--reveal',easePart((p-.12)/.65));
 sleeveModel.style.transform='translateX('+100*tx+'%) scale('+(.575+.365*grow)+')';
 discModel.style.transform=dyeModel.style.transform='translateX('+100*vx+'%) scale('+(1-.45*pair+.351*grow)+')';
 stage.classList.toggle('inside',p===2);

}
function showMode(next){
 if(modeTarget===next&&(!reduced.matches||pose===next))return;
 cancelAnimationFrame(modeFrame);modeTarget=next;
 const from=pose,start=performance.now(),duration=280+Math.abs(next-from)*305;
 function step(now){
  const t=clamp((now-start)/duration,0,1);
  placeMode(t===1?next:from+(next-from)*t);
  if(t<1)modeFrame=requestAnimationFrame(step)
 }
 if(reduced.matches||next===from)placeMode(next);
 else modeFrame=requestAnimationFrame(step)
}
// Both textures are complete before the first frame. The compositor blends
// premultiplied colours and alpha. There is no final-frame canvas redraw.
const fadeTiming={duration:640,easing:'cubic-bezier(.33,0,.4,1)'};
const additive=CSS.supports('mix-blend-mode','plus-lighter');
let requestId=0;
function snapshotStock(){
 const t=parseFloat(getComputedStyle(previousStock[0]).opacity);
 const dyeAlpha=parseFloat(getComputedStyle(oldDye).opacity);
 for(const [front,back] of [[boards[0],previousStock[0]],[boards[1],previousStock[1]],[dyeCanvas,oldDye]]){
  const g=back.getContext('2d');
  if(back===oldDye){
   // Opaque pigments composite with source-over, using the same clock.
   if(!dyeAlpha)g.drawImage(front,0,0);
   else{g.save();g.globalAlpha=1-dyeAlpha;g.drawImage(front,0,0);g.restore()}
  }else
  // Freeze a partially completed blend only when a new tap interrupts it.
  if(t>0){
   g.save();g.globalCompositeOperation='destination-in';
   g.fillStyle='rgba(0,0,0,'+t+')';g.fillRect(0,0,N,N);
   g.globalCompositeOperation=additive?'lighter':'destination-over';
   g.globalAlpha=additive?1-t:1;g.drawImage(front,0,0);g.restore()
  }else{
   g.clearRect(0,0,N,N);g.drawImage(front,0,0)
  }
  for(const el of [front,back])el.getAnimations().forEach(a=>a.cancel())
 }
}
function blendStock(tintChange){
 glossNow=gloss(idx);
 if(!reduced.matches){
  for(let k=0;k<2;k++){
   if(additive)boards[k].animate([{opacity:0},{opacity:1}],fadeTiming);
   previousStock[k].animate([{opacity:1},{opacity:0}],fadeTiming)
  }
  if(tintChange)oldDye.animate([{opacity:1},{opacity:0}],fadeTiming)
 }
}
async function readyStock(i){
 const img=material(i);
 try{await img.decode()}catch{} // A missing stock image falls back to its base colour.
}


function ui(){
 updateLight();
 all('#views button').forEach((b,i)=>b.setAttribute('aria-pressed',i===kit));
 showMode(kit);
 const plain=!art[1].some(Boolean);
 $('#cover').classList.toggle('window',plain);
 const board=plain&&paper?'#1b191e':'#fffeff';
 $('#cover').style.setProperty('--board',board);
 all('[data-color]').forEach(b=>b.setAttribute('aria-checked',Number(b.dataset.color)===idx));
 $('#name').textContent=names[idx];
 for(let i=0;i<2;i++){
  stickers[i].style.backgroundImage=art[0][i]?'url('+art[0][i].src+')':'none';
  sleeves[i].style.backgroundColor=board;
  sleeves[i].style.backgroundImage=art[1][i]?'url('+art[1][i].src+')':'none'
 }
 updateSide();updateArtButtons();
 embedded?.change(idx,art[0].some(Boolean),art[1].some(Boolean))
}
let lastStockOrder='';
function availability(){
 if(!embedded)return;
 // Keep DOM, swipe and keyboard order identical. Reuse the buttons so their
 // click handlers, subscriptions and selected state survive stock updates.
 const sequence=embedded.stockOrder(),key=sequence.join(',');
 if(lastStockOrder!==key){
  const rank=new Map(sequence.map((i,n)=>[i,n]));
  for(const list of [$('.dots'),$('.palette')]){
   const position=b=>rank.get(Number(b.dataset.color))??Infinity;
   list.append(...[...list.children].sort((a,b)=>position(a)-position(b)))
  }
  lastStockOrder=key
 }
 for(const b of all('[data-color]')){
  const i=Number(b.dataset.color),item=embedded.stock(i),ok=!!embedded.available(i);
  const empty=item?.stock===0;
  b.hidden=!item;
  b.disabled=!ok&&!empty;
  b.toggleAttribute('data-empty',empty);
  if(!empty)b.removeAttribute('data-subscribed');
  if(empty)b.setAttribute('aria-haspopup','dialog');else b.removeAttribute('aria-haspopup');
  b.title=names[i]+(empty?' · нет в наличии':ok?'':' · уже в тираже');
  b.setAttribute('aria-label',b.hasAttribute('data-subscribed')?names[i]+' · уведомление включено':b.title)
 }
}
let painted=false;
function choose(i){
 if(!names[i]||embedded&&!embedded.available(i))return;
 const pending=++requestId;
 const changed=i!==idx;
 if(catalog.open&&changed)catalog.close();
 const animate=painted&&changed;
 const tintChange=isGlass(idx)||isGlass(i)||oldDye.getAnimations().length>0;
 if(animate)snapshotStock();
 idx=i;
 if(!painted||changed){
  draw();painted=true;
  if(animate)blendStock(tintChange)
 }
 ui();
 if(textured.has(i)&&!images.get(i)?.naturalWidth){
  readyStock(i).then(()=>{
   if(pending!==requestId||!images.get(i)?.naturalWidth)return;
   snapshotStock();draw();blendStock(false)
  })
 }
 const row=$('.dots'),b=row.querySelector('[aria-checked=true]');
 if(b){
  // Keep the start of the in-stock group visible whenever the selection fits.
  const right=b.getBoundingClientRect().right-row.getBoundingClientRect().left+row.scrollLeft;
  row.scrollTo({left:Math.max(0,right+1-row.clientWidth),behavior:changed&&!reduced.matches?'smooth':'instant'})
 }
}
for(const i of order){
 for(const el of [$('.dots'),$('.palette')]){
  const b=document.createElement('button');b.dataset.color=i;b.setAttribute('role','radio');b.setAttribute('aria-label',names[i]);b.title=names[i];
  b.style.setProperty('--sample',textured.has(i)?'radial-gradient(ellipse at 32% 28%,#fff5,transparent 55%),linear-gradient(130deg,'+base[i]+',#0003),'+base[i]:base[i]);
  if(el.className==='palette')b.textContent=names[i];
  b.onclick=()=>{
   if(embedded&&embedded.stock(i)?.stock===0){
    embedded.restock(i,b);
    return
   }
   if(catalog.open&&(!embedded||embedded.available(i)))catalog.close();
   choose(i);saveSoon()
  };
  el.append(b)
 }
}
$('#choose').onclick=()=>{catalog.showModal();catalog.scrollTop=0};
$('#dismiss').onclick=()=>catalog.close();
all('#views button').forEach((b,i)=>b.onclick=()=>{kit=i;resetZoom();ui()});
// Keep an unwrapped target. Distance chooses the face, independent of swipe speed.
const reduced=matchMedia('(prefers-reduced-motion: reduce)');
reduced.addEventListener('change',updateLight);

let targetYaw=0,turnVelocity=0,turnTime=0;
function advanceTurn(x,v,goal,held,dt){
 // A damped follower with a smoothly limited acceleration at large distances.
 // Integrate in small time steps so 30/60/120 Hz devices feel alike.
 const w=held?21:10,limit=held?266:228;
 const range=2*limit/w;
 while(dt>0){
  const h=Math.min(dt,1/180),error=goal-x;
  const drive=limit*Math.tanh(error/range);
  const old=v;
  v=drive+(v-drive)*Math.exp(-2*w*h);
  const step=(v+old)*.5*h;
  if(step*error>0 && Math.abs(step)>=Math.abs(error))return [goal,0];
  x+=step;dt-=h
 }
 return [x,v]
}
function stopTurn(){
 cancelAnimationFrame(frame);frame=0;turnVelocity=0;targetYaw=yaw;turnTime=performance.now()
}
function moveTurn(now){
 frame=0;
 const dt=clamp((now-turnTime)/1000,0,.065);
 turnTime=Math.max(turnTime,now);
 const held=!!drag;
 const [x,v]=advanceTurn(yaw,turnVelocity,targetYaw,held,dt);
 turnVelocity=v;
 if(reduced.matches||(Math.abs(targetYaw-x)<.04&&Math.abs(v)<.5)){
  turnVelocity=0;
  if(!held)targetYaw%=360;
  rotate(targetYaw);return
 }
 rotate(x);
 frame=requestAnimationFrame(moveTurn)
}
function requestTurn(){
 if(!frame){turnTime=performance.now();frame=requestAnimationFrame(moveTurn)}
}
function settle(target){
 targetYaw=target;
 requestTurn()
}
function turnBy(sign){
 const baseAngle=frame&&!drag?targetYaw:yaw;
 settle(Math.round(baseAngle/180)*180+sign*180)
}
all('#sides button').forEach((b,i)=>b.onclick=()=>settle(Math.round((yaw-i*180)/360)*360+i*180));
stage.onkeydown=e=>{
 if(['ArrowRight','ArrowLeft'].includes(e.key)){e.preventDefault();turnBy(e.key==='ArrowRight'?1:-1)}
};
const touches=new Map();
let panX=0,panY=0,pinch=null,pan=null,lastTap=0;
function zoomAt(z,x=0,y=0){
 viewZoom=clamp(z,1,4);stage.classList.toggle('zoomed',viewZoom>1.01);const max=(viewZoom-1)*scene.offsetWidth*.5;
 panX=clamp(x,-max,max);panY=clamp(y,-max,max);
 for(const [name,v] of [['zoom',viewZoom],['pan-x',panX+'px'],['pan-y',panY+'px']])for(const model of [scene,filterScene])model.style.setProperty('--'+name,v);
 $('#zoom').hidden=viewZoom<=1.01
}
function resetZoom(){zoomAt(1)}
$('#zoom').onclick=resetZoom;
function pair(){
 const [a,b]=touches.values(),r=stage.getBoundingClientRect();
 return {d:Math.max(1,Math.hypot(a.x-b.x,a.y-b.y)),x:(a.x+b.x-r.left-r.right)/2,y:(a.y+b.y-r.top-r.bottom)/2}
}
stage.onpointerdown=e=>{
 if(e.target.closest('button')||e.button!==0||touches.size>=2)return;
 stage.setPointerCapture(e.pointerId);
 touches.set(e.pointerId,{x:e.clientX,y:e.clientY});
 if(touches.size===2){
  if(drag)settle(Math.round(yaw/180)*180);
  pinch={...pair(),z:viewZoom,px:panX,py:panY};drag=pan=null;lastTap=0;return
 }
 if(viewZoom>1){pan={x:e.clientX-panX,y:e.clientY-panY};return}
 const pending=frame?targetYaw:yaw;
 targetYaw=yaw;
 drag={id:e.pointerId,x:e.clientX,start:yaw,pending,step:180/(stage.clientWidth*.74)}
};
stage.onpointermove=e=>{
 if(!touches.has(e.pointerId))return;
 touches.set(e.pointerId,{x:e.clientX,y:e.clientY});
 if(pinch&&touches.size===2){
  const q=pair(),z=clamp(pinch.z*q.d/pinch.d,1,4);
  zoomAt(z,q.x-(pinch.x-pinch.px)*z/pinch.z,q.y-(pinch.y-pinch.py)*z/pinch.z);return
 }
 if(pan)zoomAt(viewZoom,e.clientX-pan.x,e.clientY-pan.y);
 if(drag?.id===e.pointerId){
  const dx=e.clientX-drag.x;
  targetYaw=drag.start+Math.sign(dx)*Math.max(0,Math.abs(dx)-2)*drag.step;
  requestTurn()
 }
};
function release(e){
 if(!touches.delete(e.pointerId))return;
 if(pinch){
  pinch=null;lastTap=0;
  if(viewZoom<1.035)resetZoom();
  const finger=touches.values().next().value;
  if(finger&&viewZoom>1)pan={x:finger.x-panX,y:finger.y-panY};
  return
 }
 pan=null;
 if(drag?.id!==e.pointerId)return;
 const dx=targetYaw-drag.start;
 let n=Math.round(targetYaw/180);
 const startFace=Math.round(drag.start/180);
 if(e.type!=='pointerup')n=Math.round(yaw/180);
 else if(Math.abs(dx)<3)n=Math.round(drag.pending/180);
 else if(n===startFace&&Math.abs(drag.start-startFace*180)<18&&Math.abs(dx)>40)n+=Math.sign(dx);
 if(Math.abs(dx)>6)lastTap=0;
 if(!learned&&e.type==='pointerup'&&Math.abs(dx)>6&&n!==startFace){
  learned=true;
  try{localStorage.setItem('kroog.turnLearned','1')}catch{}
  musicBadge()
 }
 if(Math.abs(dx)<3&&e.type==='pointerup'){
  if(lastTap&&performance.now()-lastTap<320){zoomAt(2.2);lastTap=0}else lastTap=performance.now()
 }
 drag=null;settle(n*180)
}
stage.onpointerup=stage.onpointercancel=stage.onlostpointercapture=release;
// Each picker owns a face. A swipe or a delayed decode cannot retarget an edit.
let artFace=0,artRequest=0;
const artNames=[['Сторона A','Сторона B'],['Лицо','Оборот']];
function showArtwork(){
 const row=art[editing],has=row.some(Boolean),copy=$('#copy');
 $('#title').textContent=editing?'Обложка':'Яблоки';
 $('#artFaces').classList.toggle('labels',!editing);
 all('.facePick').forEach((btn,k)=>{
  const thumb=btn.querySelector('i'),pic=row[k];
  thumb.style.backgroundImage=pic?'url('+pic.src+')':'none';
  thumb.classList.toggle('filled',!!pic);
  btn.querySelector('b').textContent=artNames[editing][k];
  const action=pic?'Изменить':'Добавить',input=btn.querySelector('input'),change=btn.querySelector('button');
  btn.querySelector('small').textContent=action;
  input.hidden=!!pic;change.hidden=!pic;
  (pic?change:input).setAttribute('aria-label',action+' · '+artNames[editing][k])
 });
 copy.hidden=!has||row.every(Boolean);
 copy.textContent=editing?(row[0]?'Скопировать на оборот':'Скопировать на лицо'):
  (row[0]?'Скопировать на B':'Скопировать на A');
 $('#artDone').hidden=!!editing&&!has;
 $('#artDone').textContent=has?'Готово':'Оставить белыми';
 $('#swatches').hidden=!editing;
 all('.sw').forEach((b,n)=>b.setAttribute('aria-pressed',n===paper&&!has));
 $('#spec').textContent='JPG, PNG · sRGB · до 1 ГБ на сторону. Рекомендуем от '+(editing?'3800 × 3800':'1300 × 1300')+' px'
}
all('#artButtons button').forEach((b,i)=>b.onclick=()=>{
 dismissUndo($('#artUndo'));editing=i;artRequest++;$('#photoNote').textContent='';d.returnValue='';showArtwork();d.showModal();d.scrollTop=0
});
function setArtwork(k,im){
 art[editing][k]=im;
 if(editing)kit=art[1].some(Boolean)?1:2;
 else if(kit!==2||art[1].some(Boolean))kit=0;
 if(side!==k)stopPlayback();
 stopTurn();targetYaw=k*180;rotate(targetYaw);
 resetZoom();ui();showArtwork();saveSoon()
}
$('#copy').onclick=()=>{
 const row=art[editing],k=row[0]?1:0;
 if(!row[k]&&row[1-k])setArtwork(k,row[1-k])
};
all('.sw').forEach((b,i)=>b.onclick=()=>{
 if(art[1].some(Boolean)&&!confirm('Заменить обложку и оборот на стандартный конверт с окнами?'))return;
 paper=i;art[1].fill(null);kit=2;resetZoom();ui();saveSoon();d.close('sleeve')
});
$('#close').onclick=()=>d.close();
$('#artDone').onclick=()=>{
 const from=all('.facePick i')[side]?.getBoundingClientRect();
 d.close(editing?'sleeve':'label');
 if(!editing&&art[0][side])embedded?.animateProduct?.(stickers[side],from)
};
