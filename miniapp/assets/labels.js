import {PDFDocument, degrees, qr} from "./label-tools.js?v=71";

const mm=72/25.4, width=100*mm, height=150*mm;
const carriers={postal:"Почта России",ozon:"Ozon",cdek:"СДЭК",pickup:"Самовывоз"};

async function production(out,item,logo){
  const canvas=document.createElement("canvas");
  canvas.width=800; canvas.height=1200;
  const g=canvas.getContext("2d");
  g.fillStyle="white";g.fillRect(0,0,800,1200);g.fillStyle="black";
  function text(x,y,value,size=10,bold=false,max=88){
    g.font=(bold?"bold ":"")+Math.round(size*203/72)+"px Onest, sans-serif";
    g.fillText(String(value).replace(/\s+/g," "),8*x,8*(150-y),8*max);
  }
  function rule(y){g.fillRect(48,(150-y)*8,704,2);}
  g.drawImage(logo,48,48,232,84);
  text(46,137,"ПРОИЗВОДСТВО",12,true,47);
  rule(130);
  text(6,116,"№ "+item.display,32,true,51);
  if(item.rush){
    g.fillRect(464,200,288,80);g.fillStyle="white";
    text(60,118.3,"ВНЕ ОЧЕРЕДИ",11,true,32);
    g.fillStyle="black";
  }
  text(6,106,item.buyer,15,true);
  rule(101);
  text(6,94,"ВИНИЛ / 12″",9,true);
  text(63,94,item.quantity+" шт.",14,true,31);
  const lines=[];
  for(const color of item.color.split(", ")){
    if(lines.length&&lines[lines.length-1].length+color.length<33)lines[lines.length-1]+=", "+color;
    else lines.push(color);
  }
  if(lines.length>8)lines.splice(7,Infinity,"Все цвета — в карточке по QR-коду");
  lines.forEach((s,i)=>text(6,91-(i+.82)*Math.min(7,25/lines.length),s,Math.min(14,58/lines.length),true));
  rule(65);
  text(6,57,item.rpm===45?"45 RPM":"33⅓ RPM",13,true,33);
  ["A","B"].forEach((side,i)=>text(42+27*i,57,side+" "+(item.durations[i]||"—"),12,true,25));
  rule(52);
  text(6,44,"ПЕЧАТЬ",9,true);
  text(6,37,"Конверт   "+(item.sleeve?"да":"нет"),12,true,51);
  text(6,30,"Яблоки     "+(item.label?"да":"нет"),12,true,51);
  text(6,18,"ПОЛУЧЕНИЕ",9,true);
  text(6,10,carriers[item.carrier],14,true,52);
  const code=qr(0,"M");
  code.addData("https://kroogvinyl.ru/?order="+item.ref);code.make();
  const n=code.getModuleCount(),unit=Math.floor(232/n);
  for(let i=0;i<n;i++)for(let j=0;j<n;j++)
    if(code.isDark(i,j))g.fillRect(512+j*unit,1088+(i-n)*unit,unit,unit);
  text(64,7,"Карточка заказа",8,false,30);
  const pixels=g.getImageData(0,0,800,1200);
  for(let i=0;i<pixels.data.length;i+=4){
    const v=pixels.data[i+1]<150?0:255;
    pixels.data[i]=pixels.data[i+1]=pixels.data[i+2]=v;
  }
  g.putImageData(pixels,0,0);
  const image=await out.embedPng(canvas.toDataURL("image/png"));
  out.addPage([width,height]).drawImage(image,{width,height});
}

async function shipping(out,item){
  // Embed the actual carrier page as a vector form without altering codes.
  const source=await PDFDocument.load(item.pdf);
  const places=item.carrier==="cdek"?item.places:1;
  if(!places||source.getPageCount()!==places)throw Error("Проверьте количество мест");
  for(const page of source.getPages())await addLabel(out,page);
}

async function addLabel(out,original){
  const {x,y,width:w,height:h}=original.getCropBox();
  const angle=(original.getRotation().angle%360+360)%360;
  const rotation=(angle%180===0?w>h:h>w)?90-angle:-angle;
  const form=await out.embedPage(original,{left:x,bottom:y,right:x+w,top:y+h});
  const landscape=rotation%180!==0;
  const scale=Math.min(1,width/(landscape?h:w),height/(landscape?w:h));
  const sin=Math.round(Math.sin(rotation*Math.PI/180)),cos=Math.round(Math.cos(rotation*Math.PI/180));
  out.addPage([width,height]).drawPage(form,{
    x:(width-scale*(w*cos-h*sin))/2,y:(height-scale*(w*sin+h*cos))/2,
    xScale:scale,yScale:scale,rotate:degrees(rotation)
  });
}

export async function makeLabels(rows){
  const out=await PDFDocument.create();
  const logo=new Image();
  if(rows[0].kind==="work"){
    logo.src="/assets/kroog-logo.svg";
    await Promise.all([
      logo.decode(),
      document.fonts.load('400 28px Onest', 'Карточка заказа'),
      document.fonts.load('700 36px Onest', 'ПРОИЗВОДСТВО 33⅓ RPM')
    ]);
  }
  for(const item of rows){
    if(item.kind==="work")await production(out,item,logo);
    else try{await shipping(out,item);}
    catch{throw Error("Ярлык "+item.number+" не удалось собрать. Откройте оригинал из карточки заказа.");}
  }
  return new Blob([await out.save()],{type:"application/pdf"});
}
