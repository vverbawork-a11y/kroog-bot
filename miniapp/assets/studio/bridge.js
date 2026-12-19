'use strict';
// Only the same-origin order page calls these methods. No customer data in URLs or messages.
window.printStudio=(()=>{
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
  refreshSpeed();await choose(Number.isInteger(atlas)&&names[atlas]?atlas:31);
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
  const files={},low=[];
  for(const [k,row] of fields.entries()){
   for(const [j,key] of row.entries()){
    const s=art[k][j];if(!s)continue;
    if(ppi(s,k)<300)low.push((k?['Лицо','Оборот']:['A','B'])[j]+' · '+ppi(s,k)+' ppi');
    files[key]=await square(s,key);
   }
  }
  if(low.length&&!confirm('Для печати желательно 300 ppi. '+low.join(', ')+'. Оставить эти макеты?'))return;
  return {files,black:paper===1,speed:rpm===45?45:33,atlas:idx};
 }
 return {open,apply};
})();
