'use strict';
// Only the same-origin order page calls these methods. No customer data in URLs or messages.
const studioAPI=(()=>{
 const rendered=new WeakMap();
 const fields=[['label_a','label_b'],['sleeve_front','sleeve_back']];
 async function open({files,crops={},atlas,speed,black,manager,savePDF,proof=false}){
  rpm=speed===45?45:100/3;paper=black?1:0;
  const printPage=async k=>{
   if(!art[k].some(Boolean)){alert('Добавьте изображение для печати.');return;}
   if(art[k].some(v=>v&&ppi(v,k)<200)&&!confirm('Разрешение ниже 200 ppi. Продолжить?'))return;
   await savePDF(k,()=>printEngine.makePDF(k?0:1,art[k],Number($('#panel').value),proof));
  };
  if(manager){
   $('#draft').hidden=true;
   const box=document.createElement('div');box.className='pair proofPrint';
   box.style.marginBottom='12px';
   fields.forEach((row,k)=>{
    const b=document.createElement('button');
    b.textContent=k?'Конверт · PDF':'Яблоки · PDF';
    b.onclick=()=>printPage(k);
    if(row.some(f=>files[f]))box.append(b);
   });
   $('main').insertBefore(box,$('header'));
  }
  for(const [k,row] of fields.entries()){
   for(const [j,key] of row.entries()){
    const file=files[key];
    if(!file)continue;
    const im=await imageOf(file);
    art[k][j]=await previewArt({im,file,zoom:1,dx:0,dy:0,...crops[key]});
   }
  }
  kit=art[1].some(Boolean)?1:0;
  refreshSpeed();choose(Number.isInteger(atlas)&&names[atlas]?atlas:31);
  if(manager)return printPage;
 }
 async function printFile(s,key,k){
  checkArtwork(s.file,k);
  const head=new Uint8Array(await s.file.slice(0,8).arrayBuffer());
  const jpg=head[0]===255&&head[1]===216&&head[2]===255;
  const png=head[0]===137&&headerText(head,1,3)==='PNG';
  if(jpg||png){
   // Keep the full source. Zoom and pan travel separately to the print studio.
   const type=png?'image/png':'image/jpeg';
   const file=new File([s.file],key+(png?'.png':'.jpg'),{type});
   return {file,crop:{zoom:s.zoom,dx:s.dx,dy:s.dy}}
  }
  // Other images decoded by the device (e.g. HEIC) need a printable format.
  printEngine.bounds(s);
  const c=document.createElement('canvas'),n=Math.max(1,Math.floor(s.n));
  c.width=c.height=n;
  try{
   const g=c.getContext('2d',{alpha:false,colorSpace:'srgb'});
   if(!g)throw Error('Для этого изображения нужен исходный JPG или PNG.');
   g.fillStyle='white';g.fillRect(0,0,n,n);g.imageSmoothingQuality='high';
   g.drawImage(s.im,s.x,s.y,s.n,s.n,0,0,n,n);
   const data=await new Promise(resolve=>c.toBlob(resolve,'image/png'));
   if(!data?.size)throw Error('Устройство не смогло подготовить макет. Выбери JPG или PNG.');
   checkArtwork(data,k);
   return {file:new File([data],key+'.png',{type:data.type})};
  }finally{c.width=c.height=1;}
 }
 async function apply(){
  if($('dialog[open]'))throw Error('Сначала закрой окно в конструкторе.');
  if($('#add').disabled)throw Error('Дождись загрузки треков.');
  const files={},low=[],tracks={},info={},crops={};
  const link=$('#musicUrl').value.trim();
  if(link){
   if(!/^https:\/\//i.test(link)||!$('#musicUrl').checkValidity())throw Error('Проверь ссылку на папку с музыкой. Она должна начинаться с https://');
   info.audio_link=link
  }
  if(!link&&needsLink())return {needsLink:true};
  for(const [k,q] of queues.entries()){
   if(!q.length)continue;
   const suffix=k?'b':'a',seconds=sideSeconds(k);
   if(seconds>sideLimit())throw Error('Сторона '+faceName(k)+' длиннее лимита на '+clock(seconds-sideLimit())+'. Убери трек или измени скорость.');
   if(q.length>30)throw Error('Можно добавить до 30 треков на сторону.');
   info['duration_'+suffix]=clock(seconds);
   if(!link)info['gap_'+suffix]=settings[k].gap;
   for(const [j,{file}] of q.entries()){
    if(!await musicFormat(file))throw Error('Сторона '+faceName(k)+'. Замени файл «'+file.name+'». Нужен '+audioTypes+'.');
    if(!link)tracks['audio_'+suffix+'_'+String(j+1).padStart(2,'0')]=file
   }
  }
  for(const [k,row] of fields.entries()){
   for(const [j,key] of row.entries()){
    const s=art[k][j];if(!s)continue;
    if(ppi(s,k)<300)low.push((k?['Лицо','Оборот']:['A','B'])[j]+' · '+ppi(s,k)+' ppi');
    if(!rendered.has(s))rendered.set(s,await printFile(s,key,k));
    const {file,crop}=rendered.get(s);
    files[key]=file;
    if(crop)crops[key]=crop;
   }
  }
  if(low.length&&!confirm('Для печати желательно 300 ppi. '+low.join(', ')+'. Оставить эти макеты?'))return;
  if(Object.keys(crops).length)info.artwork_crops=crops;
  await stockReady;
  return {files,tracks,info,black:paper===1,speed:rpm===45?45:33,atlas:idx};
 }
 function reviewFace(k){
  // Separate views keep the whole label and the sleeve visible.
  const disc=renderProduct(360,k,0,{transparent:true}),sleeve=renderProduct(360,k,2,{transparent:true});
  disc.paint(0);sleeve.paint(0);
  return [disc.work,sleeve.work]
 }
 function reset(remove=true){
  clearEditingState();if(remove)clearAuto();else{clearTimeout(autoTimer);autoTimer=0;}
  stopPlayback();stopTurn();resetZoom();edit=null;
  for(let k=0;k<2;k++){art[k].fill(null);queues[k]=[];positions[k]=0;settings[k]=defaultSideSettings()}
  askLink=false;$('#musicUrl').value='';paper=0;kit=0;rpm=100/3;rotate(0);cue();refreshSpeed();ui();musicBadge()
 }
 function reviewTracks(k){
  return queues[k].map(({file,duration})=>({name:file.name,time:clock(duration)}))
 }
 function editSide(k,kind){
  if(kind==='music')return openMusic(k);
  const artKind=kind==='label'?0:1;
  $('#'+kind).click();
  const tile=all('.facePick')[k];
  if(art[artKind][k])tile.querySelector('button').click();
  else tile.querySelector('input').focus()
 }
 return {open,apply,choose,reset,availability,requestLink,pause:stopPlayback,reviewFace,reviewTracks,editSide,
  saveSoon,flushAuto,clearAuto,setAccount:key=>{autoKey=key;$('#profileStorage').hidden=!embedded?.cloudEnabled?.()},
  resume:async project=>{
    await loadProject(project||autoKey);
    if(project&&autoKey){
      try{await storage('put',project,autoKey);embedded.resume(true)}catch{}
    }
  }};
})();

if(!embedded)window.printStudio=studioAPI;
