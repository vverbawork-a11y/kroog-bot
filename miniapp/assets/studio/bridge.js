'use strict';
// Only the same-origin order page calls these methods. No customer data in URLs or messages.
const studioAPI=(()=>{
 const rendered=new WeakMap();
 const fields=[['label_a','label_b'],['sleeve_front','sleeve_back']];
 async function open({files,atlas,speed,black,manager,savePDF}){
  rpm=speed===45?45:100/3;paper=black?1:0;
  if(manager){
   $('#draft').hidden=true;
   const box=document.createElement('div');box.className='pair proofPrint';
   box.style.marginBottom='12px';
   fields.forEach((row,k)=>{
    const b=document.createElement('button');
    b.textContent=k?'Конверт · PDF':'Яблоки · PDF';
    b.onclick=async()=>{
     if(!art[k].some(Boolean)){alert('Добавьте изображение для печати.');return;}
     if(art[k].some(v=>v&&ppi(v,k)<200)&&!confirm('Разрешение ниже 200 ppi. Продолжить?'))return;
     await savePDF(k,()=>printEngine.makePDF(k?0:1,art[k],Number($('#panel').value)));
    };
    if(row.some(f=>files[f]))box.append(b);
   });
   $('main').insertBefore(box,$('header'));
  }
  for(const [k,row] of fields.entries()){
   for(const [j,key] of row.entries()){
    const file=files[key];
    if(!file)continue;
    const im=await imageOf(file);
    art[k][j]=await previewArt({im,file,zoom:1,dx:0,dy:0});
   }
  }
  kit=art[1].some(Boolean)?1:0;
  refreshSpeed();choose(Number.isInteger(atlas)&&names[atlas]?atlas:31);
 }
 async function square(s,key){
  printEngine.bounds(s);
  const c=document.createElement('canvas'),n=Math.min(4000,Math.max(1,Math.floor(s.n)));
  c.width=c.height=n;
  const g=c.getContext('2d',{alpha:false,colorSpace:'srgb'});
  try{
   g.fillStyle='white';g.fillRect(0,0,n,n);g.imageSmoothingQuality='high';
   g.drawImage(s.im,s.x,s.y,s.n,s.n,0,0,n,n);
   const encode=(mime,q)=>new Promise(resolve=>c.toBlob(resolve,mime,q));
   let data=await encode('image/png');
   if(!data||data.size>20*1024*1024)data=await encode('image/jpeg',.98);
   if(!data||data.size>20*1024*1024)throw Error('Макет слишком большой. Нужен файл до 20 МБ.');
   return new File([data],key+(data.type==='image/png'?'.png':'.jpg'),{type:data.type});
  }finally{c.width=c.height=1;}
 }
 async function apply(){
  if($('dialog[open]'))throw Error('Сначала закрой окно в конструкторе.');
  if($('#add').disabled)throw Error('Дождись загрузки треков.');
  const files={},low=[],tracks={},info={};
  const link=$('#musicUrl').value.trim();
  if(link){
   if(!/^https:\/\//i.test(link)||!$('#musicUrl').checkValidity())throw Error('В разделе «Музыка» нужна ссылка https://');
   info.audio_link=link
  }else for(const [k,q] of queues.entries()){
   if(!q.length)continue;
   const suffix=k?'b':'a',limit=rpm===45?11:16;
   const seconds=Math.ceil(q.reduce((sum,t)=>sum+t.duration,0)+(q.length-1)*settings[k].gap);
   if(seconds>limit*60)throw Error('Сторона '+suffix.toUpperCase()+' длиннее '+limit+' минут. Проверь треки и скорость.');
   if(q.length>30)throw Error('Можно добавить до 30 треков на сторону.');
   info['duration_'+suffix]=clock(seconds);
   q.forEach(({file},j)=>{
    if(!/\.(wav|aiff?|flac|mp3|m4a)$/i.test(file.name))throw Error('Для этого формата добавь ссылку в разделе «Музыка».');
    tracks['audio_'+suffix+'_'+String(j+1).padStart(2,'0')]=file
   })
  }
  for(const [k,row] of fields.entries()){
   for(const [j,key] of row.entries()){
    const s=art[k][j];if(!s)continue;
    if(ppi(s,k)<300)low.push((k?['Лицо','Оборот']:['A','B'])[j]+' · '+ppi(s,k)+' ppi');
    if(!rendered.has(s))rendered.set(s,await square(s,key));
    files[key]=rendered.get(s);
   }
  }
  if(low.length&&!confirm('Для печати желательно 300 ppi. '+low.join(', ')+'. Оставить эти макеты?'))return;
  if([...Object.values(files),...Object.values(tracks)].reduce((n,f)=>n+f.size,0)>80*1024*1024)
   throw Error('Файлы больше 80 МБ. В разделе «Музыка» добавь ссылку на папку с треками.');
  return {files,tracks,info,black:paper===1,speed:rpm===45?45:33,atlas:idx};
 }
 function reset(){
  stopPlayback();stopTurn();resetZoom();edit=null;
  for(let k=0;k<2;k++){art[k].fill(null);queues[k]=[];positions[k]=0;settings[k]={pitch:7,gap:2}}
  $('#musicUrl').value='';paper=0;kit=0;rpm=100/3;rotate(0);cue();refreshSpeed();ui();musicBadge()
 }
 return {open,apply,choose,reset,availability,pause:stopPlayback};
})();

if(!embedded)window.printStudio=studioAPI;
