const printEngine=(()=>{
const bleed=6, side=320.1417, size=m=>m?104:side;
const marks=`0 0 0 1 K
2.835 w

q 1 0 0 1 139.7818 142.1539 cm
0 0 m
0 -56.69 l
56.69 -56.69 l
0 -56.69 l
S
Q
q 1 0 0 1 398.8038 85.4639 cm
0 0 m
56.69 0 l
56.69 56.69 l
56.69 0 l
S
Q
q 1 0 0 1 398.8038 696.3656 cm
0 0 m
56.69 0 l
56.69 -56.69 l
56.69 0 l
S
Q
q 1 0 0 1 139.7818 639.6757 cm
0 0 m
0 56.69 l
56.69 56.69 l
0 56.69 l
S
Q`;
function bounds(s){
 const w=s.im.naturalWidth,h=s.im.naturalHeight,n=Math.min(w,h)/s.zoom;
 s.x=Math.max(0,Math.min(w-n,(w-n)/2+s.dx*n));s.dx=(s.x-(w-n)/2)/n;
 s.y=Math.max(0,Math.min(h-n,(h-n)/2+s.dy*n));s.dy=(s.y-(h-n)/2)/n;s.n=n;
}
const enc=new TextEncoder(), bytes=t=>enc.encode(t),icc=Uint8Array.from(atob('AAACTGxjbXMEQAAAbW50clJHQiBYWVogB+oADAASABUAIgA6YWNzcEFQUEwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAPbWAAEAAAAA0y1sY21zAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAALZGVzYwAAAQgAAAA2Y3BydAAAAUAAAABMd3RwdAAAAYwAAAAUY2hhZAAAAaAAAAAsclhZWgAAAcwAAAAUYlhZWgAAAeAAAAAUZ1hZWgAAAfQAAAAUclRSQwAAAggAAAAgZ1RSQwAAAggAAAAgYlRSQwAAAggAAAAgY2hybQAAAigAAAAkbWx1YwAAAAAAAAABAAAADGVuVVMAAAAaAAAAHABzAFIARwBCACAAYgB1AGkAbAB0AC0AaQBuAABtbHVjAAAAAAAAAAEAAAAMZW5VUwAAADAAAAAcAE4AbwAgAGMAbwBwAHkAcgBpAGcAaAB0ACwAIAB1AHMAZQAgAGYAcgBlAGUAbAB5WFlaIAAAAAAAAPbWAAEAAAAA0y1zZjMyAAAAAAABDEIAAAXe///zJQAAB5MAAP2Q///7of///aIAAAPcAADAblhZWiAAAAAAAABvoAAAOPUAAAOQWFlaIAAAAAAAACSfAAAPhAAAtsNYWVogAAAAAAAAYpcAALeHAAAY2XBhcmEAAAAAAAMAAAACZmYAAPKnAAANWQAAE9AAAApbY2hybQAAAAAAAwAAAACj1wAAVHsAAEzNAACZmgAAJmYAAA9c'),c=>c.charCodeAt(0));
function stream(opts,b){return new Blob(['<< '+opts+' /Length '+(b.size??b.length)+' >>\nstream\n',b,'\nendstream'])}
async function raster(s){
 // Render the same crop in small tiles to avoid a full-size square canvas.
 bounds(s);
 const w=Math.max(1,Math.floor(s.n)),c=document.createElement('canvas');
 c.width=Math.min(w,4096);c.height=Math.min(w,64);
 const g=c.getContext('2d',{alpha:false,willReadFrequently:true,colorSpace:'srgb'});
 g.fillStyle='white';g.imageSmoothingQuality='high';
 const cs=new CompressionStream('deflate'),out=new Response(cs.readable).blob(),writer=cs.writable.getWriter();
 try{
  for(let y=0;y<w;y+=c.height){
   const height=Math.min(c.height,w-y),rgb=new Uint8Array(w*height*3);
   for(let x=0;x<w;x+=c.width){
    const width=Math.min(c.width,w-x);
    g.fillRect(0,0,width,height);
    g.drawImage(s.im,s.x,s.y,s.n,s.n,-x,-y,w,w);
    const rgba=g.getImageData(0,0,width,height).data;
    for(let row=0,i=0;row<height;row++){
     let j=(row*w+x)*3;
     for(let p=0;p<width;p++,i+=4){rgb[j++]=rgba[i];rgb[j++]=rgba[i+1];rgb[j++]=rgba[i+2]}
    }
   }
   await writer.write(rgb)
  }
  await writer.close();
  return stream('/Type /XObject /Subtype /Image /ColorSpace [/ICCBased 5 0 R] /Width '+w+' /Height '+w+' /BitsPerComponent 8 /Filter /FlateDecode',await out)
 }catch(error){await writer.abort().catch(()=>{});await out.catch(()=>{});throw error}
 finally{c.width=c.height=1}
}
function circle(x,y,r){
 let k=r*.55228474983;
 return [x+r,y,'m',x+r,y+k,x+k,y+r,x,y+r,'c',x-k,y+r,x-r,y+k,x-r,y,'c',x-r,y-k,x-k,y-r,x,y-r,'c',x+k,y-r,x+r,y-k,x+r,y,'c h W n'].join(' ')
}
// Millimetres from the upper left of the portrait sheet. The cutting die and
// creaser are fixed. The selector only swaps/rotates the two artwork faces.
const jacket={
 top:12.1481, hinge:324.8949, bottom:637.4199,
 wing:114.755, fold:140.1041, front:141.4758, step:323.3235
};
const mm=n=>Math.round(n*1e5)/1e5;
function jacketArt(i,flip,paired){
 const {top,hinge,bottom,fold,front}=jacket;
 const flaps=flip?i===0:i===1,cy=flaps?(top+hinge)/2:(hinge+bottom)/2;
 // Paint the first picture 0.1 mm under the second one so the join
 // stays opaque when PDF readers antialias adjoining clip boundaries.
 const lap=paired&&i===0 ? .1 : 0;
 const x=(flaps?fold:front)-bleed,y=flaps?top-bleed:hinge-lap,end=flaps?hinge+lap:bottom+bleed;
 const d=flip?-side:side;
 let t=[mm(x),mm(y),mm(594-2*x),mm(end-y),'re W n',0,d,d,0,mm(297-d/2),mm(cy-d/2),'cm '].join(' ');
 // Extend only the missing outer strips. Keep the original 320.1417 mm
 // crop matrix, centre and pixel density, including for existing orders.
 // Reuse the embedded image. Underlap the centre by ~0.03 mm for RIP rounding.
 const outer=flaps!==Boolean(flip) ? .0001 : 1.9999;
 for(const a of [outer,null])for(const b of [.0001,1.9999,null]){
  if(a===null&&b===null)continue;
  t+=['q',a===null?1:-1,0,0,b===null?1:-1,a??0,b??0,'cm /I'+i+' Do Q\n'].join(' ');
 }
 return t
}
function jacketMarks(){
 const {top,hinge,bottom,wing,fold,front,step}=jacket;
 let t='0 G 0 g 0 J 1 j ';
 function path(points,op){
  t+=points.map(([x,y],i)=>mm(x)+' '+mm(y)+(i?' l ':' m ')).join('')+op+' ';
 }
 function stroke(points,width=.16,dash=''){
  t+='1 G '+(width+.42)+' w ';path(points,'S');
  t+='0 G '+width+' w '+dash;path(points,'S');t+='[] 0 d ';
 }
 // The apex alone touches the trim. The white surround also tapers to
 // zero there. All other ink is in the offcut or on a concealed glue tab.
 function pointer(x,y,dx,dy,open=false){
  for(const [color,len,r] of [[1,4.6,2.25],[0,4,1.48],[1,3,.86]]){
   if(len===3&&!open)break;
   const point=(a,b)=>[x+dx*a-dy*b,y+dy*a+dx*b];
   const tip=len===3?.97:0;
   const pts=[point(tip,0),point(len, r)];
   if(open)pts.push(point(len*1.63,0));
   pts.push(point(len,-r));
   t+=color+' g ';path(pts,'h f');
  }
 }
 for(const sign of [-1,1]){
  const X=x=>297+sign*(297-x);
  // Both ends of a cut remain on the sheet even after a full trim
  // at right angles. Never prolong the face cuts through the flaps.
  for(const x of [155,235]){
   pointer(X(x),top,0,-1);pointer(X(x),bottom,0,1);
  }
  for(const y of [338,481,624])pointer(X(front),y,sign,0);
  stroke([[140.0978,top],[140.0978,12.4529],[wing,18.9807],[wing,318.3959],
          [139.6406,step],[front,step]].map(([x,y])=>[X(x),y]));
  // Paired hollow diamonds on the flaps, plus an independent reference
  // 10 mm back from the central score that survives the entire trim.
  for(const y of [30,299])pointer(X(fold),y,sign,0,true);
  stroke([[X(118),hinge],[X(front-.28),hinge]],.23,'[1.65 1.1] 0 d ');
  const ref=hinge-10;
  const cross=[[[X(121),ref],[X(129),ref]],[[X(125),ref-1.85],[X(125),ref+1.85]]];
  for(const style of ['1 G 0.62 w ','0 G 0.2 w ']){
   t+=style;for(const arm of cross)path(arm,'S');
  }
 }
 // Orthogonal 100 mm gauges in the waste. Measure from centre to centre.
 for(const vertical of [false,true]){
  const pt=(a,b)=>vertical?[8+a,546+b]:[42+b,382+a];
  stroke([pt(0,0),pt(100,0)]);
  for(let i=0;i<=100;i+=10){
   const h=i%50?1:2.6;
   stroke([pt(i,-h),pt(i,h)]);
  }
 }
 return t
}
// A compact workshop key in the top waste strip, readable with the two
// covers upright. Geometry and both rulers remain vector PDF paths.
async function jacketKey(proof){
 const c=document.createElement('canvas'),scale=9;
 c.width=420*scale;c.height=60*scale;
 const g=c.getContext('2d',{alpha:false});
 g.fillStyle='#fff';g.fillRect(0,0,c.width,c.height);g.scale(scale,scale);
 const txt=(s,x,y,em,bold=false,max=255)=>{
  g.fillStyle='#161616';g.font=(bold?'bold ':'')+em+'px Onest, Arial, sans-serif';
  g.fillText(s,x,y,max);
 };
 txt('KROOG    /    '+(proof?'PRINT 02':'12"')+'     •     594 × 650 мм     /     100 %',0,8,6,true);
 txt('Сверь обе шкалы по 100 мм. Вылет 6 мм. Соедини вершины чёрных треугольников.',0,20,4.65);
 txt('На стороне без клапанов доведи рез только до ступеньки. Клапаны режь по сплошной.',0,28,4.65);
 txt('Биговка клапанов проходит через обращённые к обложке вершины пустых ромбов.',0,39,4.65);
 txt('Центральный сгиб отмечен пунктиром. После резки соедини центры двух крестиков',0,47,4.65);
 txt('и отступи 10 мм к стороне без клапанов. Проверь сгиб до склейки.',0,55,4.65);
 if(proof)txt('Orbit',265,48,53,false,147);
 const rgba=g.getImageData(0,0,c.width,c.height).data,gray=new Uint8Array(c.width*c.height);
 for(let i=0;i<gray.length;i++)gray[i]=rgba[4*i];
 const data=new Blob([gray]).stream().pipeThrough(new CompressionStream('deflate'));
 return stream('/Type /XObject /Subtype /Image /ColorSpace /DeviceGray /Width '+c.width+' /Height '+c.height+' /BitsPerComponent 8 /Filter /FlateDecode',await new Response(data).blob());
}
async function makePDF(mode,items,orientation,proof=false){
 const m=mode,a=items,flip=orientation,w=m?210:594,h=m?297:650,u=72/25.4;
 const objs=['<< /Type /Catalog /Pages 2 0 R /ViewerPreferences << /PrintScaling /None >> >>','<< /Type /Pages /Kids [3 0 R] /Count 1 >>',null,null,stream('/N 3 /Alternate /DeviceRGB',icc)];
 let res='',ops='q '+u+' 0 0 -'+u+' 0 '+(m?841.89:1842.5197)+' cm\n';
 for(let i=0;i<2;i++){
 if(!a[i]?.im)continue;
 objs.push(await raster(a[i]));res+='/I'+i+' '+objs.length+' 0 R ';
 ops+='q ';
 if(m){let y=i?211.1622:107.0259;ops+=circle(105,y,52)+' 104 0 0 -104 53 '+(y+52)+' cm '}
 else ops+=jacketArt(i,flip,!!a[1-i]?.im);
 ops+='/I'+i+' Do Q\n'
 }
 if(!m&&typeof document!=='undefined'){
  objs.push(await jacketKey(proof));res+='/Key '+objs.length+' 0 R ';
  ops+='q 0 420 60 0 506 36 cm /Key Do Q\n';
 }
 ops+=m?'Q\n'+marks:jacketMarks()+' Q';
 objs[2]='<< /Type /Page /Parent 2 0 R /MediaBox [0 0 '+(m?'595.276 841.89':'1683.7796 1842.5197')+'] /Resources << /XObject << '+res+'>> >> /Contents 4 0 R >>';
 objs[3]=stream('',bytes(ops));let chunks=[new Blob(['%PDF-1.6\n%âãÏÓ\n'])],len=chunks[0].size,refs='0000000000 65535 f \n';
 objs.forEach((v,i)=>{refs+=String(len).padStart(10,'0')+' 00000 n \n';const item=new Blob([i+1+' 0 obj\n',v,'\nendobj\n']);chunks.push(item);len+=item.size});
 chunks.push('xref\n0 '+(objs.length+1)+'\n'+refs+'trailer\n<< /Size '+(objs.length+1)+' /Root 1 0 R >>\nstartxref\n'+len+'\n%%EOF\n');
 return new Blob(chunks,{type:'application/pdf'})
}
return {bounds,makePDF,size}})();
