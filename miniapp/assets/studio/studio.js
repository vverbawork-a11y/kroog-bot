'use strict';
all('[data-close]').forEach(b=>{if(b.textContent==='✕')b.setAttribute('aria-label','Закрыть');b.onclick=()=>b.closest('dialog').close()});
const speeds=all('[data-speed]');
function refreshSpeed(){
 $('#rate').textContent=rateName();
 speeds.forEach(b=>b.setAttribute('aria-pressed',String(b.textContent===rateName())));
 draw()
}
speeds.forEach((b,j)=>b.onclick=()=>{
 const next=j?45:100/3;
 const full=queues.findIndex((q,k)=>sideSeconds(k)>sideLimit(next));
 if(full>=0){
  $('#speedNote').textContent='На стороне '+faceName(full)+' уже '+clock(sideSeconds(full))+'. Для '+b.textContent+' нужно убрать '+clock(sideSeconds(full)-sideLimit(next))+'.';
  return
 }
 rpm=next;refreshSpeed();if(running)drive(true);$('#speed').close()
});
$('#rate').onclick=()=>{$('#speedNote').textContent='';$('#speed').showModal()};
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
 else{const flaps=artFace!==Number($('#panel').value),w=n*(flaps?312.7468:312.525)/320.1417,h=n*(flaps?313.7917:311.0484)/320.1417;g.rect((n-w)/2,(n-h)/2,w,h)}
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
 edit={...s};$('#scale').value=s.zoom;
 $('#cropTitle').textContent=editing?('Обложка · '+artNames[editing][artFace].toLowerCase()):'Яблоко '+(artFace?'B':'A');
 $('#cropActions').hidden=!art[editing][artFace];
 renderCrop();if(!crop.open)crop.showModal()
}
all('.facePick').forEach((b,k)=>b.onclick=()=>{
 artFace=k;artRequest++;
 const pic=art[editing][k];
 if(pic)openCrop(pic);else $('#photo').click()
});
$('#replacePhoto').onclick=()=>$('#replacement').click();
$('#photo').onchange=$('#replacement').onchange=async e=>{
 const input=e.target,file=input.files[0];input.value='';if(!file)return;
 const request=++artRequest,owner=input.closest('dialog');
 try{
  const im=await imageOf(file);
  if(owner.open&&request===artRequest)openCrop({file,im,zoom:1,dx:0,dy:0})
 }catch{if(owner.open&&request===artRequest)alert('Файл не открылся. Выбери JPG или PNG.')}
};
$('#clear').onclick=()=>{
 artRequest++;crop.close();setArtwork(artFace,null)
};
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
 const request=++artRequest,k=artFace;
 try{
  const pic=await previewArt(edit);
  if(crop.open&&request===artRequest){crop.close();setArtwork(k,pic)}
 }catch{if(crop.open&&request===artRequest)alert('Не хватило памяти для изображения. Попробуй файл поменьше.')}
};
crop.onclose=()=>{if(!crop.open)edit=null};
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
const faceName=k=>k?'B':'A';
const sideLimit=(speed=rpm)=>(speed===45?11:16)*60;
function sideSeconds(k,extra=0){
 const q=queues[k],gaps=Math.max(0,q.length+(extra>0?1:0)-1);
 return Math.max(0,Math.ceil(q.reduce((sum,t)=>sum+t.duration,extra)+gaps*settings[k].gap-1e-7))
}
function timeLeft(k){
 const left=sideLimit()-sideSeconds(k);
 return left<0?'Убери ещё '+clock(-left):left===0?'Сторона заполнена':'Осталось '+clock(left)
}
let askLink=false,reading=false;
const needsLink=()=>queues.flat().reduce((n,t)=>n+t.file.size,0)>80*1024*1024;
function message(text,error=false){
 $('#musicInfo').textContent=text;
 $('#musicInfo').classList.toggle('warn',error)
}
function musicBadge(){
 const linked=embedded&&$('#musicUrl').value.trim();
 all('[data-music-side]').forEach(b=>{
  const k=Number(b.dataset.musicSide),has=queues[k].length>0;
  const status=linked?'По ссылке':timeLeft(k);
  b.classList.toggle('filled',has);
  b.querySelector('small').textContent=status;
  b.setAttribute('aria-label',(has||linked?'Музыка на стороне ':'Добавить музыку на сторону ')+faceName(k)+'. '+status)
 });
 $('#hint').textContent=learned?'':'Свайп — переворот · Два пальца — зум'
}
async function playTrack(){
 cue();const key=++ticket;
 if(!running)drive(true);
 if(!current)return;
 try{if(audio.ended)audio.currentTime=0;await audio.play()}
 catch{if(key===ticket){stopPlayback();$('#hint').textContent='Нажми ▶ для воспроизведения';message('Не удалось воспроизвести трек на этом устройстве.',true)}}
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
 const q=queues[side],list=$('#list');
 $('#musicTitle').textContent='Сторона '+(side?'B':'A');
 $('#summary').textContent=timeLeft(side);
 $('#summary').classList.toggle('warn',sideSeconds(side)>sideLimit());
 $('#formats').hidden=!!q.length;
 $('#musicUpload').hidden=!embedded||!(needsLink()||askLink||$('#musicUrl').value.trim());
 $('#musicUpload small').textContent=needsLink()||askLink?
  'Файлы больше 80 МБ. Загрузи все треки в облако, раздели их по сторонам A и B и открой доступ по ссылке. В заказ попадут ссылка и макеты.':
  'В заказ попадут ссылка и макеты. Удали ссылку, чтобы отправить выбранные треки напрямую.';
 list.replaceChildren();$('#player').hidden=!q.length;$('#next').hidden=q.length<2;
 q.forEach((track,j)=>{
  const row=document.createElement('div');row.className='track';
  const b=trackButton(row,(j+1)+'. '+clock(track.duration)+'  '+track.file.name,()=>go(j));
  b.setAttribute('aria-pressed',String(j===positions[side]));
  if(j)trackButton(row,'↑',()=>{const was=selected();[q[j-1],q[j]]=[q[j],q[j-1]];positions[side]=q.indexOf(was);draw();showMusic()},'Выше');
  trackButton(row,'×',()=>{const was=selected();if(was===track)stopPlayback();q.splice(j,1);askLink=false;message('');positions[side]=Math.max(0,q.indexOf(was));cue();draw();showMusic()},'Убрать трек '+(j+1));
  list.append(row)
 });
 progress();musicBadge()
}
function openMusic(k=side,pick=false){
 // Resolve an in-flight turn before the picker can deliver files.
 if(side!==k)stopPlayback();
 stopTurn();targetYaw=k*180;rotate(targetYaw);
 if(!reading)message('');
 showMusic();tunes.showModal();tunes.scrollTop=0;
 if(pick&&!reading&&!queues[k].length&&!$('#musicUrl').value.trim())$('#tracks').click()
}
all('[data-music-side]').forEach(b=>b.onclick=()=>openMusic(Number(b.dataset.musicSide),true));
function requestLink(){
 askLink=true;openMusic();$('#musicUrl').focus()
}
const audioTypes='MP3, WAV, FLAC, AIFF или OGG';
const headerText=(bytes,offset,length)=>String.fromCharCode(...bytes.subarray(offset,offset+length));
async function musicFormat(file){
 const ext=file.name.split('.').pop().toLowerCase();
 if(!/\.(mp3|wav|flac|aiff?|ogg)$/i.test(file.name)||/^video\//i.test(file.type))return false;
 const bytes=new Uint8Array(await file.slice(0,320).arrayBuffer());
 const magic=headerText(bytes,0,4),kind=headerText(bytes,8,4);
 if(ext==='wav')return ['RIFF','RF64'].includes(magic)&&kind==='WAVE';
 if(ext==='aif'||ext==='aiff')return magic==='FORM'&&['AIFF','AIFC'].includes(kind);
 if(ext==='flac')return magic==='fLaC';
 if(ext==='ogg')return magic==='OggS'&&bytes[4]===0&&bytes[26]>0&&
  /^(\x01vorbis|OpusHead)/.test(headerText(bytes,27+bytes[26],8));
 return magic.startsWith('ID3')||(bytes[0]===255&&(bytes[1]&0xe6)===0xe2)
}
// Read AIFF and Ogg timing locally even when this phone lacks a playback codec.
async function containerDuration(file){
 const bytes=new Uint8Array(await file.slice(0,65536).arrayBuffer()),v=new DataView(bytes.buffer);
 const text=(p,n)=>headerText(bytes,p,n);
 if(text(0,4)==='FORM'){
  for(let p=12;p+26<=bytes.length;){
   const size=v.getUint32(p+4);
   if(text(p,4)==='COMM'&&size>=18){
    const rate=v.getUint32(p+18)*2**(v.getUint16(p+16)-16383-31);
    return v.getUint32(p+10)/rate
   }
   p+=8+size+size%2
  }
 }
 if(text(0,4)==='OggS'){
  const off=27+bytes[26],opus=text(off,8)==='OpusHead';
  const rate=opus?48000:v.getUint32(off+12,true),skip=opus?v.getUint16(off+10,true):0;
  const tail=new Uint8Array(await file.slice(-65536).arrayBuffer()),end=new DataView(tail.buffer);
  for(let j=tail.length-27;j>=0;j--){
   if(tail[j]!==79||headerText(tail,j,4)!=='OggS'||end.getUint32(j+14,true)!==v.getUint32(14,true))continue;
   if(tail[j+5]&4)return (Number(end.getBigUint64(j+6,true))-skip)/rate
  }
 }
}
async function metadata(file){
 if(!await musicFormat(file))throw Error('format');
 const el=new Audio(),url=URL.createObjectURL(file);
 try{
  const duration=await new Promise(resolve=>{
   const timer=setTimeout(()=>resolve(0),10000);
   el.onloadedmetadata=()=>{clearTimeout(timer);resolve(el.duration)};
   el.onerror=()=>{clearTimeout(timer);resolve(0)};el.preload='metadata';el.src=url
  });
  if(Number.isFinite(duration)&&duration>0)return {file,duration};
  const fallback=await containerDuration(file);
  if(Number.isFinite(fallback)&&fallback>0)return {file,duration:fallback,noPreview:true};
  throw Error('duration')
 }finally{el.removeAttribute('src');el.load();URL.revokeObjectURL(url)}
}
$('#add').onclick=()=>$('#tracks').click();
$('#tracks').onchange=async e=>{
 const files=[...e.target.files],k=side,q=queues[k];e.target.value='';
 if(!files.length||reading)return;
 reading=true;$('#add').disabled=true;
 const issues=[];let unplayable='';
 try{
  for(const file of files){
   if(q.length>=30){issues.push('На одной стороне помещается до 30 треков.');break}
   message('Проверяю трек…');
   let track;
   try{track=await metadata(file)}
   catch(error){
    issues.push(error.message==='format'?'Выбери аудиофайл. Подойдут '+audioTypes+'.':'Не удалось прочитать «'+file.name+'». Выбери другой файл.');
    continue
   }
   if(q!==queues[k])return;
   const over=sideSeconds(k,track.duration)-sideLimit();
   if(over>0){
    if(sideSeconds(k)>=sideLimit()){issues.push('Сторона '+faceName(k)+' заполнена. Выбери другую сторону или убери трек.');break}
    issues.push('«'+file.name+'» не помещается на сторону '+faceName(k)+'. Не хватает '+clock(over)+'.');
    continue
   }
   q.push(track);if(track.noPreview)unplayable=file.name
  }
  if(q!==queues[k])return;
  if(side===k){cue();if(running&&current&&audio.paused)playTrack()}
  draw();showMusic();
  if(side!==k)return;
  message(issues.length?(issues.length>1?'Не добавлено несколько треков. ':'')+issues[0]:
   unplayable?'«'+unplayable+'» добавлен. Это устройство не воспроизводит такой формат.':'',!!issues.length)
 }finally{reading=false;$('#add').disabled=false}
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
 askLink=false;if(embedded)$('#musicUrl').value=s.musicUrl||'';
 rotate(side*180);resetZoom();cue();refreshSpeed();choose(embedded&&!embedded.available(s.idx)?idx:s.idx);musicBadge();local.close()
});
$('#forget').onclick=draftTask(async()=>{if(confirm('Удалить сохранённый черновик с этого устройства?')){await storage('delete');await draftStatus()}});
all('[data-speed]').forEach(b=>b.addEventListener('click',musicBadge));
rotate(0);musicBadge();
if(embedded){
 $('#musicUrl').oninput=musicBadge;
 $('#priceInfo').hidden=false;
 all('#priceInfo b').forEach((b,i)=>b.textContent='+'+embedded.costs[i]);
 $('#rate').setAttribute('aria-label','Скорость записи и вращения');
 availability();choose(idx)
}
