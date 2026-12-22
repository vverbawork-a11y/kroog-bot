const printEngine=(()=>{
const bleed=3.175, side=320.1417, size=m=>m?104:side;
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
function jacketMarks(){
 let t='0 G 0.13 w ';
 const line=(x,y,X,Y)=>{t+=[x,y,'m',X,Y,'l S '].join(' ')};
 for(const sign of [-1,1]){
 const X=x=>297+sign*(297-x);
 const L=(x,y,u,v)=>line(X(x),y,X(u),v);
 L(140.0978,12.4529,114.755,18.9807);L(114.755,18.9807,114.755,318.3959);L(114.755,318.3959,139.6406,323.3235);
 L(139.6406,323.3235,141.4758,323.3235);
 for(const y of [12.1481,637.4199])L(128,y,135,y);
 L(141.4758,641.3,141.4758,646);L(141.4758,323.32,141.4758,323.8);
 t+='[1 0.75] 0 d ';L(140.1041,5,140.1041,8.7);L(140.1041,325,140.1041,330);
 L(125,324.8949,136,324.8949);t+='[] 0 d ';
 }
 return t
}
async function makePDF(mode,items,orientation,registration=false){
 const m=mode,a=items,flip=orientation,w=m?210:594,h=m?297:650,u=72/25.4;
 const objs=['<< /Type /Catalog /Pages 2 0 R /ViewerPreferences << /PrintScaling /None >> >>','<< /Type /Pages /Kids [3 0 R] /Count 1 >>',null,null,stream('/N 3 /Alternate /DeviceRGB',icc)];
 let res='',ops='q '+u+' 0 0 -'+u+' 0 '+(m?841.89:1842.5197)+' cm\n';
 for(let i=0;i<2;i++){
 if(!a[i]?.im)continue;
 objs.push(await raster(a[i]));res+='/I'+i+' '+objs.length+' 0 R ';
 ops+='q ';
 if(m){let y=i?211.1622:107.0259;ops+=circle(105,y,52)+' 104 0 0 -104 53 '+(y+52)+' cm '}
 else{
 const top=flip?i===0:i===1,cy=top?(12.1481+324.8949)/2:(324.8949+637.4199)/2;
 const l=(top?140.1041:141.4758)-bleed,b=top?12.1481-bleed:324.8949,e=top?324.8949:637.4199+bleed;
 ops+=[l,b,594-2*l,e-b,'re W n',0,flip?-side:side,flip?-side:side,0,297+(flip?1:-1)*side/2,cy+(flip?1:-1)*side/2,'cm '].join(' ')
 }
 ops+='/I'+i+' Do Q\n'
 }
 ops+=m?'Q\n'+(registration?marks:''):jacketMarks()+' Q';
 objs[2]='<< /Type /Page /Parent 2 0 R /MediaBox [0 0 '+(m?'595.276 841.89':'1683.7796 1842.5197')+'] /Resources << /XObject << '+res+'>> >> /Contents 4 0 R >>';
 objs[3]=stream('',bytes(ops));let chunks=[new Blob(['%PDF-1.6\n%âãÏÓ\n'])],len=chunks[0].size,refs='0000000000 65535 f \n';
 objs.forEach((v,i)=>{refs+=String(len).padStart(10,'0')+' 00000 n \n';const item=new Blob([i+1+' 0 obj\n',v,'\nendobj\n']);chunks.push(item);len+=item.size});
 chunks.push('xref\n0 '+(objs.length+1)+'\n'+refs+'trailer\n<< /Size '+(objs.length+1)+' /Root 1 0 R >>\nstartxref\n'+len+'\n%%EOF\n');
 return new Blob(chunks,{type:'application/pdf'})
}
return {bounds,makePDF,size}})();
