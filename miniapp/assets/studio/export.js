'use strict';
const output=$('#export'),deliver=$('#deliver'),meter=$('#deliver progress');
let resultURL='',cancelMovie=null,taskId=0;
function circlePath(g,x,y,r){g.moveTo(x+r,y);g.arc(x,y,r,0,Math.PI*2)}
function rectangleImage(g,item,x,y,w,factor){
 if(!item)return;
 const n=w*factor;g.drawImage(item.thumb,x-n/2,y-n/2,n,n)
}
function renderProduct(pixelSize){
 const work=document.createElement('canvas'),g=work.getContext('2d',{alpha:false});
 work.width=work.height=pixelSize;
 const inside=kit===2,both=kit===1,front=side===0,show=!!kit,plain=!art[1].some(Boolean);
 const direction=front?1:-1;
 const r=(both?.246:inside?.402:.423)*pixelSize,x=(.5+(both?direction*.197:0))*pixelSize,y=pixelSize*.5;
 const w=(both?.513:.84)*pixelSize,cx=(.5-(both?direction*.188:0))*pixelSize;
 const glass=isGlass(idx),pass=lightPass(idx),reflection=gloss(idx);
 // Cache the outside shadow separately. The centre must transmit the background.
 const shade=document.createElement('canvas');shade.width=shade.height=pixelSize;
 const sh=shade.getContext('2d');
 if(!inside){
  sh.beginPath();circlePath(sh,x,y,r);sh.save();
  sh.shadowColor=glass?'#22132830':'#22132848';sh.shadowBlur=pixelSize*.034;
  sh.shadowOffsetY=pixelSize*.024;sh.fill();sh.restore();
  sh.globalCompositeOperation='destination-out';sh.beginPath();circlePath(sh,x,y,r+.5);sh.fill()
 }
 const ambient=document.createElement('canvas');
 ambient.width=ambient.height=Math.min(1080,pixelSize);
 const light=ambient.getContext('2d',{alpha:false});
 let offset=0;
 function paintLight(){
  const image=lightSource();
  const iw=image.videoWidth||image.naturalWidth,ih=image.videoHeight||image.naturalHeight;
  const len=ambient.width;
  light.fillStyle='#f4f3f6';light.fillRect(0,0,len,len);
  if(iw&&ih){
   const crop=Math.min(iw/1.2,ih);
   offset=lightOffset()*crop*1.2;
   light.globalAlpha=ambientOpacity;
   light.drawImage(image,(iw-crop)/2-offset,(ih-crop)/2,crop,crop,0,0,len,len);
   light.globalAlpha=1
  }
  g.drawImage(ambient,0,0,pixelSize,pixelSize)
 }
 const shine=g.createConicGradient(-Math.PI*.75,x,y);
 for(const [a,t] of [[0,0],[25,.067],[34,.169],[42,.067],[62,0],[116,0],[144,.078],[170,0],[193,0],[203,.067],[214,.169],[222,.067],[246,0],[296,0],[324,.094],[346,0],[360,0]])shine.addColorStop(a/360,'rgba(255,255,255,'+t+')');
 const texture=boards[side],apple=art[0][side],cover=art[1][side];
 const boardColor=plain&&paper?'#1b191e':'#fffeff';
 const sleeve=document.createElement('canvas');sleeve.width=sleeve.height=pixelSize;
 if(show){
  const h=sleeve.getContext('2d'),left=cx-w/2,top=y-w/2;
  h.beginPath();h.rect(left,top,w,w);if(plain)circlePath(h,cx,y,w*.1695);
  h.save();h.fillStyle=boardColor;h.shadowColor='#20152b45';h.shadowOffsetY=w*.024;h.shadowBlur=w*.046;h.fill('evenodd');h.restore();
  h.clip('evenodd');rectangleImage(h,cover,cx,y,w,320.1417/313);
  const grad=h.createLinearGradient(left,top,left+w,top+w*.65);
  grad.addColorStop(0,'#ffffff14');grad.addColorStop(1,'#0c001213');h.fillStyle=grad;h.fillRect(left,top,w,w);
  h.fillStyle=h.createPattern(paperGrain,'repeat');h.fillRect(left,top,w,w);
  const seam=h.createLinearGradient(cx-direction*w*.5,0,cx+direction*w*.5,0);
  for(const [t,col] of [[0,'#0001'],[.005,'#fff2'],[.009,'#15111b12'],[.018,'transparent'],[.98,'transparent'],[.994,'#0001'],[.996,'#fff3'],[1,'#0003']])seam.addColorStop(t,col);
  h.fillStyle=seam;h.fillRect(left,top,w,w);
  h.strokeStyle='#27192640';h.lineWidth=w*.004;h.stroke()
 }
 function paint(turn){
  paintLight();
  g.drawImage(shade,0,0);
  g.save();g.beginPath();circlePath(g,x,y,r);g.clip();
  const turnRad=turn*Math.PI/180;
  g.save();g.translate(x,y);g.rotate(turnRad);const size=r*1.009;g.drawImage(texture,-size,-size,size*2,size*2);g.restore();
  if(pass&&!inside){
   const image=lightSource(),iw=image.videoWidth||image.naturalWidth,ih=image.videoHeight||image.naturalHeight;
   if(iw&&ih){
    const crop=Math.min(iw/1.2,ih);
    g.save();g.globalCompositeOperation='multiply';g.globalAlpha=pass;
    if('filter' in g)g.filter=beamFilter;
    else g.globalAlpha=pass*.6;
    g.drawImage(image,(iw-crop)/2-offset,(ih-crop)/2,crop,crop,0,0,pixelSize,pixelSize);
    g.restore()
   }
  }
  g.globalAlpha=reflection;g.fillStyle=shine;g.fillRect(x-r,y-r,r*2,r*2);g.globalAlpha=1;
  const radius=r*101/300;g.beginPath();circlePath(g,x,y,radius);g.fillStyle='white';g.fill();g.clip();
  g.save();g.translate(x,y);g.rotate(turnRad);rectangleImage(g,apple,0,0,radius*2,104/101);
  g.fillStyle=g.createPattern(paperGrain,'repeat');g.fillRect(-radius,-radius,2*radius,2*radius);g.restore();
  const paperTone=g.createLinearGradient(x-radius,y-radius,x+radius,y+radius);paperTone.addColorStop(0,'#ffffff0d');paperTone.addColorStop(1,'#29132e11');g.fillStyle=paperTone;g.fill();
  g.beginPath();circlePath(g,x,y,r*7.4/300);g.fillStyle='#dedbe1';g.fill();g.strokeStyle='#22132860';g.lineWidth=r*.003;g.stroke();g.restore();
  if(show)g.drawImage(sleeve,0,0)
 }
 return {work,paint}
}
$('#share').onclick=()=>{
 $('#jacket').disabled=!art[1].some(Boolean);$('#labels').disabled=!art[0].some(Boolean);
 $('#exportInfo').textContent=['Пластинка','Комплект','В конверте'][kit]+' · '+(side?'B':'A')+' · '+rateName()+' об/мин';
 $('#withAudio').hidden=!selected();
 $('#quality').textContent=art.flat().some(Boolean)?art.map((row,k)=>row.map((v,j)=>v?[(k?['Лицо','Оборот']:['A','B'])[j],ppi(v,k)+' ppi'].join(' '):'').filter(Boolean).join(' · ')).filter(Boolean).join(' · '):'Добавь изображение для печати.';
 output.showModal()
};
function begin(){
 output.close();deliver.showModal();$('#result').textContent='Подготовка';
 $('#report').textContent='';$('#media').replaceChildren();meter.hidden=false;meter.removeAttribute('value');
 $('#download').hidden=$('#send').hidden=true;return ++taskId
}
function finish(key,blob,name){
 if(!deliver.open||key!==taskId)return;
 if(!blob?.size)throw Error('Пустой файл.');
 meter.hidden=true;$('#result').textContent='Готово';
 const link=$('#download');link.href=resultURL=URL.createObjectURL(blob);link.download=name;link.hidden=false;
 const file=new File([blob],name,{type:blob.type});
 $('#report').textContent=name+' · '+(blob.size/1048576).toFixed(2)+' МБ';
 if(blob.type.startsWith('image/')||blob.type.startsWith('video/')){
  const media=document.createElement(blob.type.startsWith('image/')?'img':'video');
  media.controls=true;media.playsInline=true;media.src=resultURL;$('#media').append(media)
 }
 if(navigator.canShare?.({files:[file]})){
  $('#send').hidden=false;$('#send').onclick=()=>navigator.share({files:[file]}).catch(()=>{})
 }
}
function fail(key,msg){if(key===taskId){meter.hidden=true;$('#result').textContent='Не удалось сохранить';$('#report').textContent=msg}}
deliver.onclose=()=>{
 taskId++;cancelMovie?.();const video=$('#media video');if(video)video.pause();
 $('#media').replaceChildren();if(resultURL)URL.revokeObjectURL(resultURL);resultURL=''
};
$('#png').onclick=async()=>{
 const key=begin();
 try{
  await lightStill.decode().catch(()=>{});
  if(textured.has(idx))await material(idx).decode();
  const {paint,work}=renderProduct(2160);paint(angle);
  const blob=await new Promise(ok=>work.toBlob(ok,'image/png'));finish(key,blob,'KROOG_'+(side?'B':'A')+'.png')
 }catch{fail(key,'Проверь, что изображение загрузилось.')}
};
async function print(k){
 const a=art[k];
 if(a.some(item=>item&&ppi(item,k)<200)&&!confirm('Разрешение ниже 200 ppi. Продолжить печать в PDF?'))return;
 const key=begin();
 try{const b=await printEngine.makePDF(k?0:1,a,Number($('#panel').value));finish(key,b,k?'KROOG_SLEEVE_594x650.pdf':'KROOG_LABELS_A4.pdf')}
 catch{fail(key,'Не удалось собрать PDF. Попробуй на компьютере в Chrome.')}
}
$('#jacket').onclick=()=>print(1);$('#labels').onclick=()=>print(0);
$('#movie').onclick=async()=>{
 const key=begin(),useAudio=$('#sound').checked&&!!selected(),track=selected(),from=audio.currentTime||0;
 const startAngle=angle;
 stopPlayback();$('#report').textContent='Оставь окно открытым на 9 секунд.';
 let ac,el,mediaURL,rec,stream,timer,timeout,aborted=false;
 function cleanup(){
  clearInterval(timer);clearTimeout(timeout);document.removeEventListener('visibilitychange',hidden);
  el?.pause();if(mediaURL)URL.revokeObjectURL(mediaURL);stream?.getTracks().forEach(t=>t.stop());
  if(ac&&ac.state!=='closed')ac.close().catch(()=>{});
  if(cancelMovie===abort)cancelMovie=null
 }
 function abort(){aborted=true;if(rec?.state==='recording')rec.stop();cleanup()}
 function hidden(){if(document.hidden){abort();fail(key,'Запусти запись ещё раз и не сворачивай окно.')}}
 cancelMovie=abort;
 try{
  if(!window.MediaRecorder||!HTMLCanvasElement.prototype.captureStream)throw Error('unsupported');
  document.addEventListener('visibilitychange',hidden);
  let audioDest;
  if(useAudio){
   ac=new AudioContext();await ac.resume();
   el=new Audio();mediaURL=URL.createObjectURL(track.file);el.src=mediaURL;
   const node=ac.createMediaElementSource(el);audioDest=ac.createMediaStreamDestination();node.connect(audioDest);
   await new Promise((ok,no)=>{el.onloadedmetadata=ok;el.onerror=no;timeout=setTimeout(no,10000);el.load()});
   clearTimeout(timeout);el.currentTime=from>=track.duration-.15?0:from
  }
  if(aborted)return;
  await lightStill.decode().catch(()=>{});
  if(textured.has(idx))await material(idx).decode();
  const {paint,work}=renderProduct(1080);
  paint(startAngle);stream=work.captureStream(30);
  if(useAudio)stream.addTrack(audioDest.stream.getAudioTracks()[0]);
  const mimeType=['video/mp4','video/webm;codecs=vp8'+(useAudio?',opus':''),'video/webm'].find(t=>MediaRecorder.isTypeSupported(t));
  if(!mimeType)throw Error('unsupported');
  const chunks=[];rec=new MediaRecorder(stream,{mimeType,videoBitsPerSecond:6500000});
  rec.ondataavailable=e=>{if(e.data.size)chunks.push(e.data)};
  rec.onerror=()=>{aborted=true;cleanup();fail(key,'Браузер прервал запись. Попробуй без звука.')};
  rec.onstop=()=>{
   cleanup();if(aborted)return;
   const ext=rec.mimeType.includes('mp4')?'mp4':'webm';
   try{finish(key,new Blob(chunks,{type:'video/'+ext}),'KROOG_'+(side?'B':'A')+'.'+ext)}
   catch{fail(key,'Запись пуста. Попробуй другой браузер.')}
  };
  if(aborted){cleanup();return}
  rec.start();if(useAudio)await el.play();
  if(aborted)return;
  const start=performance.now();meter.value=0;
  timer=setInterval(()=>{
   const time=performance.now()-start;
   paint(startAngle+rpm*.006*time);meter.value=Math.min(1,time/9000)
  },1000/30);
  timeout=setTimeout(()=>{clearInterval(timer);if(rec.state==='recording')rec.stop()},9000)
 }catch(e){abort();fail(key,e?.message==='unsupported'?'Браузер не поддерживает запись видео. Открой в Safari или Chrome.':'Проверь доступ к звуку или попробуй видео без звука.')}
};
