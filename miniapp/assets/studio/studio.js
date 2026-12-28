'use strict';
all('[data-close]').forEach(b=>{if(b.textContent==='✕')b.setAttribute('aria-label','Закрыть');b.onclick=()=>b.closest('dialog').close()});
$('#moreTools').onclick=()=>{
 const tools=$('#tools');tools.hidden=!tools.hidden;
 $('#moreTools').setAttribute('aria-expanded',String(!tools.hidden))
};
function markSuccess(node){
 if(!reduced.matches)node.animate?.([{opacity:.55,transform:'scale(.98)'},{opacity:1,transform:'scale(1)'}],{duration:170})
}
// Keep the deleted object only for the short undo window and in its original project.
function dismissUndo(box){
 clearTimeout(box.undoTimer);box.replaceChildren();box.hidden=true
}
function offerUndo(box,caption,restore){
 dismissUndo(box);
 const text=document.createElement('span');text.textContent=caption;
 const back=document.createElement('button');back.textContent='Вернуть';back.type='button';
 back.onclick=()=>{
  const error=restore();
  if(error){text.textContent=error;return}
  dismissUndo(box)
 };
 box.append(text,back);box.hidden=false;
 box.undoTimer=setTimeout(()=>dismissUndo(box),8000);
 box.scrollIntoView({block:'nearest'})
}
const speeds=all('[data-speed]');
function refreshSpeed(){
 $('#rate').textContent=rateName();
 speeds.forEach(b=>b.setAttribute('aria-pressed',String(b.textContent===rateName())));
}
speeds.forEach((b,j)=>b.onclick=()=>{
 const next=j?45:100/3;
 const full=queues.findIndex((q,k)=>sideSeconds(k)>sideLimit(next));
 if(full>=0){
  $('#speedNote').textContent='На стороне '+faceName(full)+' уже '+clock(sideSeconds(full))+'. Для '+b.textContent+' нужно убрать '+clock(sideSeconds(full)-sideLimit(next))+'.';
  return
 }
 rpm=next;refreshSpeed();musicBadge();saveSoon();if(running)drive(true);$('#speed').close()
});
$('#rate').onclick=()=>{$('#speedNote').textContent='';$('#speed').showModal()};
// Keep the source file and the exact crop. Only the preview is downsampled.
const GiB=1024**3,artLimits=[GiB,GiB],musicLimit=2*GiB;
function checkArtwork(file,k){
 if(file.size>artLimits[k])throw Error(k?'На каждую сторону конверта можно загрузить до 1 ГБ.':'На каждое яблоко можно загрузить до 1 ГБ.');
}
function readImage(url){
 return new Promise((ok,fail)=>{
  const im=new Image(),timer=setTimeout(()=>fail(Error('timeout')),90000);
  im.onload=()=>{clearTimeout(timer);ok(im)};
  im.onerror=()=>{clearTimeout(timer);fail(Error('format'))};
  im.src=url
 })
}
async function imageOf(file){
 let url;
 try{url=URL.createObjectURL(file);return await readImage(url)}
 catch(error){
  // Avoid a second, base64-encoded copy of a large image on a phone.
  if(file.size>16*1024**2)throw error;
  const source=await new Promise((ok,fail)=>{
   const reader=new FileReader();reader.onload=()=>ok(reader.result);reader.onerror=()=>fail(reader.error);
   reader.onabort=()=>fail(Error('aborted'));reader.readAsDataURL(file)
  });
  return readImage(source)
 }finally{if(url)URL.revokeObjectURL(url)}
}
const crop=$('#crop'),cv=$('#cropView');
let edit=null;
function ppi(s,k){return Math.floor(s.n*25.4/(k?320.1417:104))}
function renderCrop(){
 const s=edit;printEngine.bounds(s);
 const g=cv.getContext('2d'),n=cv.width;
 g.fillStyle='white';g.fillRect(0,0,n,n);g.drawImage(s.im,s.x,s.y,s.n,s.n,0,0,n,n);
 g.beginPath();g.rect(0,0,n,n);
 if(!editing){g.moveTo(n*.5+n*50.5/104,n/2);g.arc(n/2,n/2,n*50.5/104,0,Math.PI*2);g.moveTo(n*.5+n*3.7/104,n/2);g.arc(n/2,n/2,n*3.7/104,0,Math.PI*2)}
 else{const flaps=artFace!==Number($('#panel').value),w=n*(flaps?312.7468:312.525)/320.1417,h=n*(flaps?313.7917:311.0484)/320.1417;g.rect((n-w)/2,(n-h)/2,w,h)}
 g.fillStyle='#211827ad';g.fill('evenodd');
 const q=ppi(s,editing);
 $('#ppi').textContent=q+' ppi — '+(q<200?'могут быть видны пиксели':q<300?'ниже 300 ppi':'для печати');
 $('#ppi').className=q<200?'warn':''
}
async function previewArt(s){
 printEngine.bounds(s);
 const a=document.createElement('canvas'),n=a.width=a.height=768,g=a.getContext('2d');
 g.fillStyle='white';g.fillRect(0,0,n,n);g.drawImage(s.im,s.x,s.y,s.n,s.n,0,0,n,n);
 const src=a.toDataURL();a.width=a.height=1;return {...s,src,thumb:await readImage(src)}
}
function openCrop(s){
 $('#changeNote').textContent='';edit={...s};$('#scale').value=s.zoom;
 $('#cropTitle').textContent=editing?('Обложка — '+artNames[editing][artFace].toLowerCase()):'Яблоко '+(artFace?'B':'A');
 $('#cropActions').hidden=!art[editing][artFace];
 renderCrop();
 if(!crop.open){
  const from=all('.facePick i')[artFace]?.getBoundingClientRect();
  crop.showModal();
  if(!editing)embedded?.animateProduct?.(cv,from)
 }
}
// Put a real file input over each tile. Keep the picker in the current dialog.
function attachPhoto(input,k){
 const owner=input.closest('dialog'),note=owner===crop?$('#changeNote'):$('#photoNote');
 let pending=null;
 input.oninput=input.onchange=async()=>{
  const file=input.files[0];if(!file||pending===file)return;
  pending=file;
  const request=++artRequest;
  note.textContent='Открываю «'+file.name+'»…';
  try{
   checkArtwork(file,editing);
   const im=await imageOf(file);
   if(!owner.open||request!==artRequest)return;
   if(k!==undefined)artFace=k;
   openCrop({file,im,zoom:1,dx:0,dy:0});
   note.textContent=''
  }catch(error){
   if(owner.open&&request===artRequest)note.textContent=file.size>artLimits[editing]?error.message:
    'Не удалось открыть «'+file.name+'». Попробуй JPG или PNG из «Файлов».'
  }finally{if(pending===file){input.value='';pending=null}}
 }
}
all('.facePick').forEach((b,k)=>{
 attachPhoto(b.querySelector('input'),k);
 b.querySelector('button').onclick=()=>{
  artFace=k;artRequest++;$('#photoNote').textContent='';$('#changeNote').textContent='';
  openCrop(art[editing][k])
 }
});
attachPhoto($('#replacement'));
$('#clear').onclick=()=>{
 const k=artFace,kind=editing,previous=art[kind][k];
 if(!previous)return;
 artRequest++;crop.close();setArtwork(k,null);
 $('#photoNote').textContent='';
 offerUndo($('#artUndo'),artNames[kind][k]+' — изображение удалено',()=>{
  if(kind!==editing||art[kind][k])return 'На этой стороне уже есть изображение';
  setArtwork(k,previous)
 })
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
  if(crop.open&&request===artRequest){
   crop.close();setArtwork(k,pic);
   $('#photoNote').textContent=artNames[editing][k]+' — изображение добавлено';
   markSuccess(all('.facePick i')[k])
  }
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
let askLink=false,reading=false,readingSide=null;
const musicBytes=()=>queues.flat().reduce((n,t)=>n+t.file.size,0);
const needsLink=()=>musicBytes()>musicLimit;
function message(text,error=false){
 $('#musicInfo').textContent=text;
 $('#musicInfo').classList.toggle('warn',error)
}
function musicBadge(){
 const linked=embedded&&$('#musicUrl').value.trim();
 all('[data-music-side]').forEach(b=>{
  const k=Number(b.dataset.musicSide),has=queues[k].length>0;
  const status=readingSide===k?'Проверяем треки…':linked?'По ссылке':
   trackIssues[k].length?'Не добавлено — '+trackIssues[k].length:timeLeft(k);
  b.classList.toggle('filled',has);
  b.querySelector('small').textContent=status;
  b.setAttribute('aria-label',(has||linked?'Музыка на стороне ':'Добавить музыку на сторону ')+faceName(k)+'. '+status)
 });
 $('#hint').textContent=learned?'':'Смахните, чтобы перевернуть. Разведите пальцы для увеличения.'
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
 const b=document.createElement('button');b.type='button';b.textContent=caption;b.onclick=action;b.setAttribute('aria-label',label||caption);parent.append(b);return b
}
function moveTrack(q,from,to,current){
 if(from===to)return q.indexOf(current);
 const [track]=q.splice(from,1);q.splice(to,0,track);
 return q.indexOf(current)
}
function dragHandle(row,list,q,j){
 const handle=trackButton(row,'≡',()=>{},'Переместить трек '+(j+1)+' стрелками вверх или вниз');
 handle.className='moveTrack';
 function commit(to){
  if(to===j||queues[side]!==q||!row.isConnected)return;
  const top=list.scrollTop;
  positions[side]=Math.max(0,moveTrack(q,j,to,selected()));
  showMusic();list.scrollTop=top;saveSoon();
  message('Трек перемещён на позицию '+(to+1))
 }
 handle.onkeydown=e=>{
  if(!['ArrowUp','ArrowDown'].includes(e.key))return;
  e.preventDefault();
  const to=clamp(j+(e.key==='ArrowUp'?-1:1),0,q.length-1);
  commit(to);list.children[to].querySelector('.moveTrack').focus()
 };
 handle.onpointerdown=e=>{
  if(e.button!==0||!e.isPrimary||reading)return;
  e.preventDefault();handle.setPointerCapture(e.pointerId);
  let y=e.clientY,to=j,frameId=0;
  const rows=[...list.children],height=row.offsetHeight,initial=list.scrollTop;
  const box=list.getBoundingClientRect();
  row.classList.add('dragging');
  function paint(){
   const edge=y<box.top+25?-1:y>box.bottom-25?1:0;
   if(edge)list.scrollTop+=edge*5;
   const shift=clamp(y-e.clientY+list.scrollTop-initial,-j*height,(rows.length-j-1)*height);
   to=j+Math.round(shift/height);
   rows.forEach((item,i)=>{
    const dy=i===j?shift:i>j&&i<=to?-height:i<j&&i>=to?height:0;
    item.style.transform='translateY('+dy+'px)'
   });
   frameId=edge&&row.isConnected&&tunes.open?requestAnimationFrame(paint):0
  }
  function finish(ev){
   if(ev.pointerId!==e.pointerId)return;
   cancelAnimationFrame(frameId);
   handle.onpointermove=handle.onpointerup=handle.onpointercancel=handle.onlostpointercapture=null;
   row.classList.remove('dragging');rows.forEach(x=>x.style.transform='');
   if(ev.type==='pointerup')commit(to)
  }
  handle.onpointermove=ev=>{if(ev.pointerId===e.pointerId){y=ev.clientY;cancelAnimationFrame(frameId);paint()}};
  handle.onpointerup=handle.onpointercancel=handle.onlostpointercapture=finish
 }
}

// A rejected file stays in memory until the customer resolves or dismisses it.
const trackIssues=[[],[]];
function clearEditingState(){
 trackIssues.forEach(items=>items.length=0);
 $('#trackIssues').replaceChildren();
 dismissUndo($('#trackUndo'));dismissUndo($('#artUndo'));
 $('#saveFeedback').textContent=''
}
function trackProblem(k,track){
 if(queues[k].length>=30)return 'На стороне '+faceName(k)+' уже 30 треков.';
 const over=sideSeconds(k,track.duration)-sideLimit();
 return over>0?'На стороне '+faceName(k)+' не хватает '+clock(over)+'.':''
}
function showIssues(){
 const panel=$('#trackIssues'),k=side,items=trackIssues[k];
 panel.replaceChildren();
 for(const issue of items){
  const row=document.createElement('div'),text=document.createElement('span');
  const drop=()=>{const j=items.indexOf(issue);if(j>=0)items.splice(j,1)};
  const problem=issue.error||trackProblem(k,issue.track);
  text.textContent=issue.name+' — '+(problem||'Теперь помещается на '+faceName(k)+'.');
  row.append(text);
  if(issue.track){
   const dest=problem?1-k:k;
   if(!trackProblem(dest,issue.track)){
    if(dest!==k)text.textContent+=' На '+faceName(dest)+' свободно '+clock(sideLimit()-sideSeconds(dest))+'.';
    trackButton(row,'Добавить на '+faceName(dest),()=>{
     if(reading||side!==k||!items.includes(issue)||trackProblem(dest,issue.track))return showIssues();
     queues[dest].push(issue.track);drop();askLink=false;saveSoon();
     if(dest===side)cue();
     showMusic();message(issue.name+' — добавлен на '+faceName(dest));markSuccess($('#musicInfo'))
    }).disabled=reading
   }
  }
  trackButton(row,'×',()=>{drop();showIssues();musicBadge();if(!reading)message('')},'Закрыть сообщение о файле '+issue.name);
  panel.append(row)
 }
}
function removeTrack(k,track){
 const q=queues[k],j=q.indexOf(track);
 if(j<0||side!==k)return;
 const was=selected(),next=q[j+1];
 if(was===track)stopPlayback();
 q.splice(j,1);saveSoon();askLink=false;message('');
 positions[k]=Math.max(0,q.indexOf(was));cue();showMusic();
 offerUndo($('#trackUndo'),'Трек удалён со стороны '+faceName(k),()=>{
  if(q!==queues[k])return 'Проект изменился';
  const problem=trackProblem(k,track);
  if(problem)return problem;
  const playing=q[positions[k]],before=q.indexOf(next);
  q.splice(before<0?Math.min(j,q.length):before,0,track);
  positions[k]=Math.max(0,q.indexOf(playing));
  if(side===k)cue();
  showMusic();saveSoon();message('Трек возвращён на '+faceName(k))
 })
}
function showMusic(){
 const q=queues[side],list=$('#list');
 $('#musicTitle').textContent='Сторона '+(side?'B':'A');
 $('#summary').textContent=timeLeft(side);
 $('#summary').classList.toggle('warn',sideSeconds(side)>sideLimit());
 $('#formats').hidden=!!q.length;
 $('#musicSize').hidden=!embedded;
 $('#musicSize').textContent='Музыка на A и B — '+(musicBytes()/GiB).toLocaleString('ru-RU',{maximumFractionDigits:3})+' из 2 ГБ';
 $('#musicUpload').hidden=!embedded||!(needsLink()||askLink||$('#musicUrl').value.trim());
 $('#musicUpload small').textContent=needsLink()||askLink?
  'Музыка на A и B вместе больше 2 ГБ. Убери лишние треки или укажи ссылку на папку со всеми треками по сторонам. Макеты загружаются отдельно.':
  'В заказ попадут ссылка и макеты. Удали ссылку, чтобы отправить выбранные треки напрямую.';
 $('#sortHelp').hidden=q.length<2;list.replaceChildren();$('#player').hidden=!q.length;$('#next').hidden=q.length<2;
 q.forEach((track,j)=>{
  const row=document.createElement('div');row.className='track';
  const b=trackButton(row,(j+1)+'. '+clock(track.duration)+'  '+track.file.name,()=>go(j));
  b.setAttribute('aria-pressed',String(j===positions[side]));
  if(q.length>1)dragHandle(row,list,q,j);
  const k=side;
  trackButton(row,'×',()=>removeTrack(k,track),'Убрать трек '+(j+1));
  list.append(row)
 });
 progress();musicBadge();showIssues()
}
function openMusic(k=side,pick=false){
 // Resolve an in-flight turn before the picker can deliver files.
 if(side!==k)stopPlayback();
 stopTurn();targetYaw=k*180;rotate(targetYaw);
 if(!reading)message('');
 showMusic();tunes.showModal();tunes.scrollTop=0;
 if(pick&&!reading&&!queues[k].length&&!trackIssues[k].length&&!$('#musicUrl').value.trim())$('#tracks').click()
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
 reading=true;readingSide=k;musicBadge();$('#add').disabled=true;
 const issues=trackIssues[k],warnings=[];
 let count=0;
 const first=issues.length;
 const info=$('#musicInfo');
 try{
  showIssues();
  for(const [i,file] of files.entries()){
   if(q!==queues[k])return;
   message('Проверяю '+(i+1)+' из '+files.length+' — '+file.name);
   let track;
   try{track=await metadata(file)}
   catch(error){
    if(q!==queues[k])return;
    issues.push({name:file.name,error:error.message==='format'?'Выбери аудиофайл. Подойдут '+audioTypes+'.':'Не удалось прочитать файл. Выбери другой.'});
    continue
   }
   if(q!==queues[k])return;
   if(trackProblem(k,track)){issues.push({name:file.name,track});continue}
   q.push(track);count++;
   if(track.noPreview)warnings.push('«'+file.name+'» добавлен, но устройство не воспроизводит этот формат.')
  }
  if(q!==queues[k])return;
  if(side===k){cue();if(running&&current&&audio.paused)playTrack()}
  if(count)saveSoon();
  if(side!==k){message('');return}
  const rejected=issues.length-first;
  message((count?'Добавлено на '+faceName(k)+' — '+count+'. ':'')+
   (rejected?'Не добавлено — '+rejected+'. ':'')+warnings.join(' '),!!rejected);
  if(count)markSuccess(info)
 }finally{
  reading=false;readingSide=null;$('#add').disabled=false;
  if(q===queues[k]){
   showMusic();
   if(tunes.open&&side===k)info.scrollIntoView({block:'nearest'})
  }
 }
};
// Keep the manual draft separate from automatic recovery.
const local=$('#local');
function manualKey(){return autoKey?'manual:'+autoKey:'last'}
function storage(op,val,key=manualKey()){
 return new Promise((ok,fail)=>{
  const req=indexedDB.open('KroogPreview',1);
  req.onupgradeneeded=()=>req.result.createObjectStore('projects');
  req.onerror=()=>fail(req.error);
  req.onsuccess=()=>{
   const db=req.result,tx=db.transaction('projects',op==='get'?'readonly':'readwrite'),os=tx.objectStore('projects');
   let r;try{r=op==='put'?os.put(val,key):os[op](key)}catch(e){db.close();fail(e);return}
   tx.oncomplete=()=>{db.close();ok(r.result)};tx.onabort=()=>{db.close();fail(tx.error)}
  }
 })
}
async function draftStatus(){
 const saved=await storage('get');
 const auto=autoKey&&await storage('get',null,autoKey);
 $('#automatic').hidden=!auto;
 if(auto)$('#autoDate').textContent='Автосохранение — '+new Date(auto.date).toLocaleString('ru-RU');
 $('#saved').textContent=saved?(names[saved.idx]||'Цвет недоступен')+' — '+new Date(saved.date).toLocaleString('ru-RU'):'Нет ручного черновика';
 $('#restore').hidden=$('#forget').hidden=!saved;
 $('#save').textContent=embedded?.cloudEnabled?.()?'Сохранить отдельную копию':saved?'Обновить черновик':'Сохранить черновик';
 $('#storageHint').textContent=embedded?.cloudEnabled?.()?'Черновики с музыкой и макетами хранятся в профиле 30 дней с последнего изменения. Удалить их можно в профиле.':'Черновики с музыкой и фото сохраняются в этом браузере.'
}
function draftTask(action){
 return async()=>{
  local.querySelectorAll('button:not([data-close])').forEach(b=>b.disabled=true);
  try{await action()}catch(e){$('#saved').textContent='Проверь свободное место и доступ к хранилищу браузера.'}
  finally{local.querySelectorAll('button').forEach(b=>b.disabled=false)}
 }
}
$('#draft').onclick=()=>{local.showModal();draftTask(async()=>{await flushAuto();await draftStatus()})()};
$('#save').onclick=draftTask(async()=>{
 $('#saved').textContent='Сохраняю…';
 const snapshot=project(),job=embedded?.syncDraft?.(snapshot,true);
 const localSave=storage('put',snapshot).then(()=>true,()=>false);
 await draftStatus();
 try{
  if(job&&await job)$('#saved').textContent='Копия сохранена в профиле';
  else $('#saved').textContent=await localSave?'Сохранено на этом устройстве':'Не удалось сохранить черновик'
 }catch(e){$('#saved').textContent=(await localSave?'Сохранено только на устройстве. ':'')+e.message}
});
let autoKey=embedded?.autoKey;
$('#profileStorage').hidden=!embedded?.cloudEnabled?.();
let autoTimer=0,autoChain=Promise.resolve(),restoring=false,guestSnapshot=0;
function project(){
 // Snapshot mutable arrays before the next edit, including both audio sides.
 return {date:Date.now(),idx,paper,side,kit,rpm,settings:settings.map(o=>({...o})),
  queues:queues.map(q=>q.map(t=>({...t}))),positions:positions.slice(),
  musicUrl:$('#musicUrl').value,panel:$('#panel').value,items:embedded?.items(),
  art:art.map(line=>line.map(v=>v?{file:v.file,dx:v.dx,dy:v.dy,zoom:v.zoom}:null))}
}
function saveSoon(){
 if(!autoKey||restoring)return;
 $('#saveFeedback').textContent='Сохраняю…';
 clearTimeout(autoTimer);autoTimer=setTimeout(flushAuto,450)
}
function flushAuto(){
 if(!autoTimer)return autoChain;
 clearTimeout(autoTimer);autoTimer=0;
 const data=project(),key=autoKey;
 if(key==="auto:web")guestSnapshot=data.date;
 const job=embedded?.syncDraft?.(data);
 if(job)job.catch(()=>{});
 const writing=autoChain=autoChain.then(()=>storage('put',data,key)).then(()=>{
  if(!autoTimer&&autoChain===writing){
   $('#saveFeedback').textContent=job?'Сохраняю в профиле…':'Сохранено на этом устройстве';
   markSuccess($('#saveFeedback'))
  }
  $('#autosaveNote').textContent='';embedded.resume(true)
 }).catch(()=>{$('#saveFeedback').textContent='';$('#autosaveNote').textContent='Не удалось сохранить черновик. Проверь свободное место.'});
 if(job)job.then(async saved=>{
  await writing;
  if(saved&&guestSnapshot&&key!=="auto:web"){
    try{
      const previous=await storage('get',null,'auto:web');
      if(previous?.date===guestSnapshot)await storage('delete',null,'auto:web');
    }catch{}
    guestSnapshot=0
  }
  if(saved&&autoChain===writing&&!autoTimer){$('#saveFeedback').textContent='Сохранено в профиле';$('#autosaveNote').textContent=''}
 },async e=>{
  await writing;
  if(autoChain===writing&&!autoTimer){$('#saveFeedback').textContent='';$('#autosaveNote').textContent='Не удалось обновить профиль. '+e.message}
 });
 return autoChain
}
function clearAuto(){
 if(!autoKey)return;
 clearTimeout(autoTimer);autoTimer=0;
 $('#saveFeedback').textContent='';embedded.resume(false);
 const key=autoKey;
 autoChain=autoChain.then(()=>storage('delete',null,key)).then(()=>{
  $('#autosaveNote').textContent='';embedded.resume(false)
 }).catch(()=>{$('#autosaveNote').textContent='Не удалось удалить автосохранение.'});
 return autoChain
}
async function loadProject(key){
 if(restoring||reading||!key)throw Error('busy');
 restoring=true;
 try{
  await flushAuto();
  const s=typeof key==='object'?key:await storage('get',null,key);
  if(!s)throw Error('missing');
  $('#saved').textContent='Открываю…';
  const images=[];
  for(const line of s.art){
   const row=[];
   for(const v of line)row.push(v?await previewArt({...v,im:await imageOf(v.file)}):null);
   images.push(row)
  }
  const stock=embedded?.restoreItems(s.items,s.idx);
  embedded?.useDraft?.(s);
  clearEditingState();stopPlayback();stopTurn();
  for(let k=0;k<2;k++){
   art[k]=images[k];queues[k]=s.queues[k].slice();settings[k]=s.settings[k];positions[k]=s.positions[k]
  }
  kit=s.kit;rpm=s.rpm;paper=s.paper;$('#panel').value=s.panel;
  askLink=false;if(embedded)$('#musicUrl').value=s.musicUrl||'';
  targetYaw=s.side*180;rotate(targetYaw);resetZoom();cue();refreshSpeed();
  choose(stock?.atlas??s.idx);musicBadge();
  $('#autosaveNote').textContent=stock?.adjusted?'Остатки изменились. Проверь цвет и тираж.':'';
  if(local.open)local.close()
 }finally{restoring=false}
}
$('#restore').onclick=draftTask(async()=>{await loadProject(manualKey());saveSoon()});
$('#loadAuto').onclick=draftTask(()=>loadProject(autoKey));
$('#forgetAuto').onclick=draftTask(async()=>{if(confirm('Удалить автосохранение с этого устройства?')){await clearAuto();await draftStatus()}});
if(autoKey){
 window.addEventListener('pagehide',flushAuto);
 document.addEventListener('visibilitychange',()=>{if(document.hidden)flushAuto()});
 $('#panel').addEventListener('change',saveSoon)
}

$('#forget').onclick=draftTask(async()=>{if(confirm('Удалить сохранённый черновик с этого устройства?')){await storage('delete');await draftStatus()}});
all('[data-speed]').forEach(b=>b.addEventListener('click',musicBadge));
rotate(0);musicBadge();
if(embedded){
 $('#musicUrl').oninput=()=>{musicBadge();saveSoon()};
 $('#priceInfo').hidden=false;
 all('#priceInfo b').forEach((b,i)=>b.textContent='+'+embedded.costs[i]);
 $('#rate').setAttribute('aria-label','Скорость записи и вращения');
 availability();choose(idx)
}
