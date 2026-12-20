'use strict';
all('[data-close]').forEach(b=>{b.setAttribute('aria-label','Закрыть');b.onclick=()=>b.closest('dialog').close()});
const speeds=all('[data-speed]');
function refreshSpeed(){
 $('#rate').textContent=rateName();
 speeds.forEach(b=>b.setAttribute('aria-pressed',String(b.textContent===rateName())));
 draw()
}
$('#rate').onclick=()=>$('#speed').showModal();
speeds.forEach((b,j)=>b.onclick=()=>{rpm=j?45:100/3;refreshSpeed();if(running)drive(true);$('#speed').close()});
// Keep the source file and the exact crop. Only the preview is downsampled.
async function imageOf(file){
 const im=new Image(),url=URL.createObjectURL(file);
 try{im.src=url;await im.decode();return im}finally{URL.revokeObjectURL(url)}
}
const crop=$('#crop'),cv=$('#cropView');
let edit=null;
function ppi(s,k){return Math.floor(Math.min(4000,s.n)*25.4/(k?320.1417:104))}
function renderCrop(){
 const s=edit;printEngine.bounds(s);
 const g=cv.getContext('2d'),n=cv.width;
 g.fillStyle='white';g.fillRect(0,0,n,n);g.drawImage(s.im,s.x,s.y,s.n,s.n,0,0,n,n);
 g.beginPath();g.rect(0,0,n,n);
 if(!editing){g.moveTo(n*.5+n*50.5/104,n/2);g.arc(n/2,n/2,n*50.5/104,0,Math.PI*2);g.moveTo(n*.5+n*3.7/104,n/2);g.arc(n/2,n/2,n*3.7/104,0,Math.PI*2)}
 else{const flaps=side!==Number($('#panel').value),w=n*(flaps?312.7468:312.525)/320.1417,h=n*(flaps?313.7917:311.0484)/320.1417;g.rect((n-w)/2,(n-h)/2,w,h)}
 g.fillStyle='#211827ad';g.fill('evenodd');
 const q=ppi(s,editing);
 $('#ppi').textContent=q+' ppi · '+(q<200?'могут быть видны пиксели':q<300?'ниже 300 ppi':'для печати');
 $('#ppi').className=q<200?'warn':''
}
async function previewArt(s){
 printEngine.bounds(s);
 const a=document.createElement('canvas'),n=a.width=a.height=768,g=a.getContext('2d');
 g.fillStyle='white';g.fillRect(0,0,n,n);g.drawImage(s.im,s.x,s.y,s.n,s.n,0,0,n,n);
 const im=new Image();im.src=a.toDataURL();await im.decode();return {...s,src:im.src,thumb:im}
}
function openCrop(s){
 edit={...s};$('#scale').value=s.zoom;renderCrop();crop.showModal()
}
$('#upload').onclick=()=>$('#photo').click();
$('#photo').onchange=async e=>{
 const file=e.target.files[0];e.target.value='';if(!file)return;
 try{const im=await imageOf(file);if(d.open)openCrop({file,im,zoom:1,dx:0,dy:0})}
 catch{alert('Файл не открылся. Выбери JPG или PNG.')}
};
$('#recrop').onclick=()=>openCrop(art[editing][side]);
// Pin the image point between the fingers. dx/dy are measured in crop widths.
const cropFingers=new Map(),scaleControl=$('#scale');
let cropStart=null,cropFrame=0;
function cropPose(){
 const [a,b=a]=cropFingers.values(),r=cv.getBoundingClientRect();
 return {u:((a.x+b.x)/2-r.left)/r.width-.5,v:((a.y+b.y)/2-r.top)/r.height-.5,
  span:Math.max(1,Math.hypot(a.x-b.x,a.y-b.y))}
}
function anchorCrop(){
 if(!cropFingers.size){cropStart=null;return}
 const {u,v,span}=cropPose();
 cropStart={x:(edit.dx+u)/edit.zoom,y:(edit.dy+v)/edit.zoom,span,z:edit.zoom}
}
function moveCrop(z,dx,dy){
 Object.assign(edit,{zoom:z,dx,dy});printEngine.bounds(edit);
 scaleControl.value=z;
 if(!cropFrame)cropFrame=requestAnimationFrame(()=>{cropFrame=0;if(crop.open)renderCrop()})
}
scaleControl.oninput=()=>{
 const z=Number(scaleControl.value);
 moveCrop(z,edit.dx*z/edit.zoom,edit.dy*z/edit.zoom);anchorCrop()
};
cv.onpointerdown=e=>{
 if(e.button!==0||cropFingers.size>=2)return;
 cv.setPointerCapture(e.pointerId);
 cropFingers.set(e.pointerId,{x:e.clientX,y:e.clientY});anchorCrop()
};
cv.onpointermove=e=>{
 if(!cropFingers.has(e.pointerId))return;
 cropFingers.set(e.pointerId,{x:e.clientX,y:e.clientY});
 const {u,v,span}=cropPose(),a=cropStart;
 const z=clamp(a.z*span/a.span,Number(scaleControl.min),Number(scaleControl.max));
 moveCrop(z,a.x*z-u,a.y*z-v)
};
cv.onpointerup=cv.onpointercancel=cv.onlostpointercapture=e=>{
 if(cropFingers.delete(e.pointerId))anchorCrop()
};
crop.addEventListener('close',()=>{
 cropFingers.clear();cropStart=null;cancelAnimationFrame(cropFrame);cropFrame=0
});
$('#resetCrop').onclick=()=>{moveCrop(1,0,0);anchorCrop()};
$('#apply').onclick=async()=>{
 try{const pic=await previewArt(edit);if(crop.open){crop.close();setArtwork(pic);resetZoom()}}
 catch{alert('Не хватило памяти для изображения. Попробуй файл поменьше.')}
};
crop.onclose=()=>{edit=null};
// Audio stays local until checkout. The selected side owns the playhead.
const audio=new Audio(),tunes=$('#tunes');
let current=null,playURL='',gapTimer=0,ticket=0;
function clock(t){t=Math.max(0,Math.floor(t||0));return Math.floor(t/60)+':'+String(t%60).padStart(2,'0')}
function selected(){return queues[side][positions[side]]}
function stopPlayback(){
 ticket++;clearTimeout(gapTimer);gapTimer=0;audio.pause();
 if(running)drive(false)
}
function cue(){
 const next=selected();
 if(next===current)return;
 ticket++;clearTimeout(gapTimer);gapTimer=0;
 audio.pause();audio.removeAttribute('src');if(playURL)URL.revokeObjectURL(playURL);
 current=next;playURL=next?URL.createObjectURL(next.file):'';
 if(playURL)audio.src=playURL;
 audio.load()
}
function syncSide(){
 cue();if(running&&current)playTrack();musicBadge()
}
let learned=false;
try{learned=localStorage.getItem('kroog.turnLearned')==='1'}catch{}
function musicBadge(){
 const n=queues[side].length;
 const linked=embedded&&$('#musicUrl').value.trim();
 $('#music span').textContent=linked?'Музыка ✓':n?'Музыка · '+n:'Музыка';
 $('#music').classList.toggle('active',n>0);
 const overflow=layout(side).used>cutWidth;
 $('#hint').className=overflow?'warn':'';
 $('#hint').textContent=overflow?'Сторона выходит за рабочий радиус':n?clock(queues[side].reduce((s,t)=>s+t.duration,0)+(n-1)*settings[side].gap)+' · '+rateName()+' об/мин · '+settings[side].pitch+' витк./мм':learned?'':'Свайп — переворот · Два пальца — зум'
}
async function playTrack(){
 cue();const key=++ticket;
 if(!running)drive(true);
 if(!current)return;
 try{if(audio.ended)audio.currentTime=0;await audio.play()}
 catch{if(key===ticket){stopPlayback();$('#hint').textContent='Нажми ▶ для воспроизведения';$('#musicInfo').textContent='Проверь формат аудио или нажми «Слушать».'}}
}
spin.onclick=()=>running?stopPlayback():playTrack();
$('#listen').onclick=()=>{spin.onclick();if(running)tunes.close()};
function go(j){
 clearTimeout(gapTimer);gapTimer=0;positions[side]=j;cue();showMusic();if(running)playTrack()
}
audio.onended=()=>{
 if(!running)return;
 if(positions[side]+1>=queues[side].length){stopPlayback();positions[side]=0;cue();if(tunes.open)showMusic();return}
 gapTimer=setTimeout(()=>go(positions[side]+1),settings[side].gap*1000)
};
function progress(){
 if(!selected())return;
 $('#seek').value=1000*(audio.currentTime||0)/selected().duration;
 $('#time').textContent=clock(audio.currentTime)+' / '+clock(selected().duration)
}
audio.ontimeupdate=()=>{if(tunes.open)progress()};
$('#seek').oninput=e=>{if(selected()&&audio.readyState){clearTimeout(gapTimer);audio.currentTime=selected().duration*e.target.value/1000;progress();if(audio.paused&&running)playTrack()}};
$('#next').onclick=()=>go((positions[side]+1)%queues[side].length);
function trackButton(parent,caption,action,label){
 const b=document.createElement('button');b.textContent=caption;b.onclick=action;b.setAttribute('aria-label',label||caption);parent.append(b);return b
}
function showMusic(){
 const q=queues[side],list=$('#list'),cfg=settings[side],plan=layout(side);
 $('#musicTitle').textContent='Сторона '+(side?'B':'A');
 $('#pitch').value=cfg.pitch;$('#gap').value=cfg.gap;
 list.replaceChildren();$('#player').hidden=!q.length;$('#next').hidden=q.length<2;
 q.forEach((track,j)=>{
  const row=document.createElement('div');row.className='track';
  const b=trackButton(row,(j+1)+'. '+clock(track.duration)+'  '+track.file.name,()=>go(j));
  b.setAttribute('aria-pressed',String(j===positions[side]));
  if(j)trackButton(row,'↑',()=>{const was=selected();[q[j-1],q[j]]=[q[j],q[j-1]];positions[side]=q.indexOf(was);draw();showMusic()},'Выше');
  trackButton(row,'×',()=>{const was=selected();if(was===track)stopPlayback();q.splice(j,1);positions[side]=Math.max(0,q.indexOf(was));cue();draw();showMusic()},'Убрать трек '+(j+1));
  list.append(row)
 });
 $('#summary').className=plan.used>cutWidth?'warn':'';
 $('#summary').textContent=q.length?(plan.used>cutWidth?'За пределами стороны на '+(plan.used-cutWidth).toFixed(1)+' мм':'Радиус записи '+String(cutStart).replace('.',',')+' → '+(cutStart-plan.used).toFixed(1).replace('.',',')+' мм')+' · '+rateName()+' об/мин':'Загрузи музыку для расчёта ширины записи.';
 progress();musicBadge()
}
$('#music').onclick=()=>{showMusic();tunes.showModal()};
for(const key of ['pitch','gap'])$('#'+key).onchange=e=>{
 const b=e.target;
 if(b.value&&isFinite(+b.value))settings[side][key]=clamp(+b.value,+b.min,+b.max);
 draw();showMusic()
};
$('#add').onclick=()=>$('#tracks').click();
async function metadata(file){
 const el=new Audio(),url=URL.createObjectURL(file);
 try{return await new Promise((ok,fail)=>{
  const timer=setTimeout(()=>fail(Error()),15000);
  el.onloadedmetadata=()=>{clearTimeout(timer);Number.isFinite(el.duration)&&el.duration>0?ok({file,duration:el.duration}):fail(Error())};
  el.onerror=()=>{clearTimeout(timer);fail(Error())};el.preload='metadata';el.src=url
 })}finally{el.removeAttribute('src');el.load();URL.revokeObjectURL(url)}
}
$('#tracks').onchange=async e=>{
 const files=[...e.target.files],k=side;e.target.value='';let skipped=0;$('#add').disabled=true;
 for(const file of files){
  $('#musicInfo').textContent='Читаю длительность…';
  try{queues[k].push(await metadata(file))}catch{skipped++}
 }
 $('#add').disabled=false;
 $('#musicInfo').textContent=skipped?'Не удалось открыть файлов: '+skipped+'. Попробуй WAV или MP3.':embedded?'Треки отправятся при оформлении заказа.':'Аудио остаётся на устройстве.';
 if(side===k){cue();if(running&&current&&audio.paused)playTrack()}
 draw();showMusic()
};
// A single, explicitly saved IndexedDB project, including the original files.
const local=$('#local');
function storage(op,val){
 return new Promise((ok,fail)=>{
  const req=indexedDB.open('KroogPreview',1);
  req.onupgradeneeded=()=>req.result.createObjectStore('projects');
  req.onerror=()=>fail(req.error);
  req.onsuccess=()=>{
   const db=req.result,tx=db.transaction('projects',op==='get'?'readonly':'readwrite'),os=tx.objectStore('projects');
   const r=op==='put'?os.put(val,'last'):os[op]('last');
   tx.oncomplete=()=>{db.close();ok(r.result)};tx.onabort=()=>{db.close();fail(tx.error)}
  }
 })
}
async function draftStatus(){
 const saved=await storage('get');
 $('#saved').textContent=saved?names[saved.idx]+' · '+new Date(saved.date).toLocaleString('ru-RU'):'Сохранённых проектов пока нет';
 $('#restore').hidden=$('#forget').hidden=!saved;
 $('#save').textContent=saved?'Обновить черновик':'Сохранить черновик'
}
function draftTask(action){
 return async()=>{
  local.querySelectorAll('button:not([data-close])').forEach(b=>b.disabled=true);
  try{await action()}catch(e){$('#saved').textContent='Проверь свободное место и доступ к хранилищу браузера.'}
  finally{local.querySelectorAll('button').forEach(b=>b.disabled=false)}
 }
}
$('#draft').onclick=()=>{local.showModal();draftTask(draftStatus)()};
$('#save').onclick=draftTask(async()=>{
 $('#saved').textContent='Сохраняю…';
 await storage('put',{date:Date.now(),idx,paper,side,kit,rpm,settings,queues,positions,musicUrl:$('#musicUrl').value,panel:$('#panel').value,
  art:art.map(line=>line.map(v=>v?{file:v.file,dx:v.dx,dy:v.dy,zoom:v.zoom}:null))});
 await draftStatus();$('#saved').textContent='Сохранено на этом устройстве'
});
$('#restore').onclick=draftTask(async()=>{
 const s=await storage('get');if(!s)return;
 $('#saved').textContent='Открываю…';
 const images=[];
 for(const line of s.art){const row=[];for(const v of line)row.push(v?await previewArt({...v,im:await imageOf(v.file)}):null);images.push(row)}
 stopPlayback();stopTurn();
 for(let k=0;k<2;k++){art[k]=images[k];queues[k]=s.queues[k];settings[k]=s.settings[k];positions[k]=s.positions[k]}
 kit=s.kit;rpm=s.rpm;paper=s.paper;side=s.side;$('#panel').value=s.panel;
 if(embedded)$('#musicUrl').value=s.musicUrl||'';
 rotate(side*180);resetZoom();cue();refreshSpeed();choose(embedded&&!embedded.available(s.idx)?idx:s.idx);musicBadge();local.close()
});
$('#forget').onclick=draftTask(async()=>{if(confirm('Удалить сохранённый черновик с этого устройства?')){await storage('delete');await draftStatus()}});
all('[data-speed]').forEach(b=>b.addEventListener('click',musicBadge));
rotate(0);musicBadge();
if(embedded){
 $('#musicUpload').hidden=false;$('#musicUrl').oninput=musicBadge;
 $('#musicInfo').textContent='Треки отправятся при оформлении заказа.';
 $('#priceInfo').hidden=false;
 all('#priceInfo b').forEach((b,i)=>b.textContent='+'+embedded.costs[i]);
 $('#rate').setAttribute('aria-label','Скорость записи и вращения');
 availability();choose(idx)
}
