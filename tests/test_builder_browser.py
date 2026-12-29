"""Exercise the actual shop in a clean browser profile with a loopback-only fake API."""
import json
import queue
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import shop

CHROME = shutil.which("google-chrome") or shutil.which("chromium")
BOOT = """
window.Telegram={WebApp:{initData:'test',initDataUnsafe:{user:{id:12345}}}};
window.confirm=()=>true;
window.setupPickup=()=>({close(){}});
"""
TEST = r"""
window.addEventListener('load',async()=>{
 const el=id=>document.getElementById(id);
 const wait=ms=>new Promise(r=>setTimeout(r,ms));
 const check=(v,t)=>{if(!v)throw Error(t)};
 async function until(fn){for(let i=0;i<150;i++){if(fn())return;await wait(60)}throw Error('timeout '+fn)}
 const result=t=>fetch('/result',{method:'POST',body:t});
 try{
  await until(()=>!el('boot'));
  const resume=location.search==='?resume';
  if(resume){
   await until(()=>!el('resumeBuild').hidden);
   el('resumeBuild').click()
  }else document.querySelector('.tile[data-id="1"]').click();
  await until(()=>!el('toDelivery').disabled);
  const root=el('studioHost').shadowRoot,sel=s=>root.querySelector(s),click=s=>sel(s).click();
  check(getComputedStyle(sel('#lightbox')).display==='none','second backdrop in editor');
  check(getComputedStyle(sel('main')).backgroundColor==='rgba(0, 0, 0, 0)','opaque studio');
  check(getComputedStyle(el('ambientBg')).visibility==='visible','missing page backdrop');
  const send=(input,files)=>{
   const dt=new DataTransfer();
   for(const f of files)dt.items.add(f);
   input.files=dt.files;
   for(const event of ['input','change'])input.dispatchEvent(new Event(event,{bubbles:true}))
  };
  const upload=async(opt,k,path)=>{
   click(opt);
   const img=await (await fetch(path)).blob();
   send(root.querySelectorAll('.facePick input')[k],[new File([img],'image.jpg',{type:img.type})]);
   await until(()=>sel('#crop').open);
   click('#apply');await until(()=>!sel('#crop').open);click('#artDone')
  };
  const wav=n=>{
   const bytes=new Uint8Array(44+16000*n),v=new DataView(bytes.buffer);
   const ascii=(i,t)=>bytes.set(new TextEncoder().encode(t),i);
   ascii(0,'RIFF');ascii(8,'WAVEfmt ');ascii(36,'data');
   for(const [i,x] of [[4,bytes.length-8],[16,16],[24,8000],[28,16000],[40,bytes.length-44]])v.setUint32(i,x,true);
   for(const [i,x] of [[20,1],[22,1],[32,2],[34,16]])v.setUint16(i,x,true);
   return new File([bytes],n+'.wav',{type:'audio/wav'})
  };
  const order=()=>[...root.querySelectorAll('#list .track button:first-child')].map(b=>b.textContent.trim().split(' ').pop()).join();
  if(!resume){
   await upload('#label',1,'/assets/studio/lines.jpg');
   await upload('#sleeve',0,'/assets/supplier/31.jpg');
   click('#label');click('.facePick:nth-child(2) button');
   await until(()=>sel('#crop').open);
   click('#clear');check(!sel('#artUndo').hidden,'missing image undo');
   click('#artUndo button');click('#artDone');
   check(sel('#label small').textContent==='Только B','undo artwork');
   el('plus').click();click('#rate');click('[data-speed="45"]');
   check(sel('#tools').hidden,'secondary actions');
   click('#moreTools');check(!sel('#tools').hidden,'more tools');click('#moreTools');
   check(!el('changeColor')&&!el('orderSteps'),'duplicate navigation');
   check(!el('addColor').hidden,'missing extra color');
   el('addColor').click();
   check(!el('colors').hidden&&document.querySelector('.tile[data-id="1"]').hidden,'extra colors only');
   el('returnMix').click();check(el('qty').value==='2','lost quantity');
   sel('#tracks').click=()=>{};click('#musicA');send(sel('#tracks'),[1,2,3].map(wav));
   await until(()=>!sel('#add').disabled);
   check(order()==='1.wav,2.wav,3.wav','added '+order());
   click('#list .track:nth-child(2) button:last-child');
   check(order()==='1.wav,3.wav','delete second track');
   click('#trackUndo button');check(order()==='1.wav,2.wav,3.wav','restore in place');
   send(sel('#tracks'),[new File(['abc'],'bad.jpg'),new File(['xyz'],'bad.wav')]);
   await until(()=>!sel('#add').disabled);
   check(sel('#trackIssues').children.length===2,'each error must name its file');
   check(sel('#trackIssues').textContent.includes('bad.jpg')&&sel('#trackIssues').textContent.includes('bad.wav'),'missing filenames');
   sel('.moveTrack').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true}));
   check(order()==='2.wav,1.wav,3.wav','reordered '+order());
   click('#tunes [data-close]');
   const original=sel('.stock canvas').toDataURL();
   el('backToColors').click();
   check(!el('colors').hidden&&el('form').hidden,'return to photo gallery');
   document.querySelector('.tile[data-id="2"]').click();
   check(el('colors').hidden&&sel('#name').textContent==='Белый','replace first colour');
   check(el('qty').value==='2'&&el('qty').max==='5'&&!el('extraColors').children.length,'replace without adding');
   check(sel('#rate').textContent==='45'&&sel('#label small').textContent==='Только B','keep speed and label');
   check(sel('#sleeve small').textContent==='Только лицо'&&order()==='2.wav,1.wav,3.wav','keep artwork and audio');
   el('backToColors').click();el('returnMix').click();
   check(sel('#name').textContent==='Белый'&&el('qty').value==='2','cancel replacement');
   el('backToColors').click();document.querySelector('.tile[data-id="1"]').click();
   check(sel('.stock canvas').toDataURL()===original,'return to original photograph');
   await builder.flushAuto();
   check(!sel('#autosaveNote').textContent,'save failed');
   location.replace('/?resume');return
  }
  check(sel('#label small').textContent==='Только B','label');
  check(sel('#sleeve small').textContent==='Только лицо','cover');
  click('#moreTools');click('#share');click('#png');await until(()=>sel('#media img')?.naturalWidth);
  await sel('#media img').decode();
  const png=document.createElement('canvas'),ctx=png.getContext('2d');
  ctx.drawImage(sel('#media img'),0,0,120,120);
  check(ctx.getImageData(0,0,1,1).data[3]===0&&ctx.getImageData(60,60,1,1).data[3]>0,'PNG transparency');
  sel('#deliver').close();
  check(el('qty').value==='2'&&sel('#rate').textContent==='45','quantity and speed');
  click('#musicA');check(order()==='2.wav,1.wav,3.wav','restored '+order());
  click('#tunes [data-close]');
  const more=el('addColor'),delivery=el('toDelivery');
  const single=more.hidden;
  more.hidden=false;
  window.scrollTo(0,0);
  check(delivery.getBoundingClientRect().bottom<=innerHeight+1,'builder action outside viewport');
  window.scrollTo(0,document.documentElement.scrollHeight);
  check(more.offsetWidth===delivery.offsetWidth&&more.offsetHeight===delivery.offsetHeight,'button size');
  check(more.getBoundingClientRect().bottom<delivery.getBoundingClientRect().top,'button order');
  check(getComputedStyle(more).backgroundColor!==getComputedStyle(delivery).backgroundColor,'button colors');
  more.hidden=single;
  const original=window.fetch;
  window.fetch=(url,opts)=>url==='/api/quote'?Promise.resolve(Response.json({total:13000,reserve_hours:24,reserved:true})):original(url,opts);
  el('toDelivery').click();await until(()=>!el('checkoutStep').hidden);
  check(el('orderReview').querySelectorAll('canvas').length===4,'four thumbnails');
  for(const canvas of el('orderReview').querySelectorAll('canvas')){
   const g=canvas.getContext('2d'),n=canvas.width;
   const pixels=g.getImageData(0,0,n,n).data;
   for(let j=0;j<n;j++){
    for(const i of [j,n*j,n*j+n-1,n*(n-1)+j])check(pixels[4*i+3]===0,'baked checkout background')
   }
   check(g.getImageData(n/2,n/2,1,1).data[3]===255,'missing artwork')
  }
  check(el('orderReview').textContent.includes('0:10'),'duration');
  check(el('orderReview').querySelectorAll('li').length===3,'review track list');
  check(el('orderReview').querySelector('li').textContent.startsWith('2.wav'),'review track order');
  check(!el('editKit')&&!el('editSpeed'),'keep settings in the builder');
  check(el('checkoutStep').lastElementChild.matches('.support-open'),'support should be last');
  check(getComputedStyle(el('reviewTotal')).borderTopWidth==='0px'&&
    getComputedStyle(el('rush').parentElement).borderTopWidth==='0px','extra separators');
  const extra=el('extraContact');
  check(!el('extraHelp').textContent.includes('Telegram')&&extra.placeholder.includes('Почта'),'duplicate Telegram');
  for(const [value,ok] of [['@tester',false],['buyer+label@example.org',true],['+7 (999) 123-45-67',true],['',true]]){
   extra.value=value;extra.dispatchEvent(new Event('input',{bubbles:true}));
   check(extra.validity.valid===ok,'wrong Telegram extra contact validation')
  }
  check(el('submit').getBoundingClientRect().bottom<=innerHeight+1,'checkout action outside viewport');
  const first=el('orderReview').querySelector('details');first.open=true;
  first.querySelector('button').click();
  check(sel('#tunes').open&&order()==='2.wav,1.wav,3.wav','direct edit from review');
  click('#tunes [data-close]');
  el('toDelivery').click();await until(()=>!el('checkoutStep').hidden);
  check(el('orderReview').querySelector('details').open,'lost expanded review');
  check(el('reviewAmount').textContent===el('total').textContent,'total');
  await until(()=>lastQuote);
  catalog.cdek_available=true;
  window.fetch=(url,opts)=>url==='/api/cdek/buyer'?Promise.resolve(Response.json({
    rate:{goods:1300000,fee:25037,cost:250.37,token:'confirmed'}
  })):original(url,opts);
  shippingChoice({service:'cdek',code:'T2',city:'Москва',address:'Пункт'});
  await until(()=>buyerRate?.token==='confirmed');
  check(el('total').textContent===money(13250.37),'CDEK not added');
  el('clearPoint').click();
  check(usingPickup()&&!buyerRate&&el('total').textContent===money(13000),'stale shipping');
  check(!el('pickupPayment').hidden&&el('pickupOnline').disabled&&el('pickupCash').checked,'offline pickup');
  catalog.online_payment=true;showPickupPayment();
  el('pickupOnline').click();
  check(el('pickupOnline').checked&&!el('pickupCash').checked,'online pickup');
  const pickup=el('clearPoint'),bounds=pickup.getBoundingClientRect();
  check(bounds.height>=48&&Math.abs(bounds.width-el('shippingChoice').getBoundingClientRect().width)<1,'pickup size');
  check(pickup.getAttribute('aria-pressed')==='true'&&pickup.innerText.includes('Отменить'),'pickup selected');
  pickup.click();
  check(!usingPickup()&&pickup.getAttribute('aria-pressed')==='false'&&!pickup.innerText.includes('Отменить'),'cancel pickup');
  check(el('pickupPayment').hidden&&el('pickupPayment').disabled,'payment choices on delivery');
  check(el('checkoutFix').textContent.includes('самовывоз'),'pickup prompt');
  pickup.click();
  window.fetch=original;
  const raw=new Uint8Array(1024*1024+15);
  raw[raw.length-1]=37;
  const previous=window.fetch,parts=[];
  let submitted=null,retry=true;
  window.fetch=async(url,args)=>{
   if(url==='/api/order-upload'){
    check(args.body.size<=768*1024,'large part');
    const offset=Number(args.headers['X-Upload-Offset']);
    if(retry){retry=false;throw new TypeError('response lost')}
    const progress=el('orderStatus').textContent;
    check(progress.includes('a.png')&&progress.includes(Math.floor(offset*100/raw.length)+'%'),'file progress');
    if(!offset)check(progress.includes('Повторяем'),'retry progress');
    parts.push({offset,bytes:new Uint8Array(await args.body.arrayBuffer())});
    return Response.json({offset:offset+args.body.size})
   }
   if(url==='/api/orders'){submitted=JSON.parse(args.body);return Response.json({id:1})}
   return previous(url,args)
  };
  prepared={files:{label_a:new File([raw],'a.png',{type:'image/png'})}};
  await submitOrder({request_id:'stable'});
  check(parts.length===2&&parts[0].offset===0&&parts[1].offset===parts[0].bytes.length,'offsets');
  check(parts[1].bytes.at(-1)===37&&submitted.upload.files.label_a.size===raw.length,'truncated file');
  check(submitted.request_id==='stable','order id changed');
  window.fetch=previous;
  result('ok')
 }catch(e){result(String(e)+' '+el('buildStatus').textContent+' '+el('status').textContent)}
});
"""


@unittest.skipUnless(CHROME, "headless Chrome required")
class BuilderBrowserTest(unittest.TestCase):
    def test_artwork_audio_and_recovery(self):
        self.run_shop(TEST, second_color=True)

    def test_catalog_and_faq_on_narrow_screen(self):
        self.run_shop(r"""
window.addEventListener('load',async()=>{
 const el=id=>document.getElementById(id);
 const result=t=>fetch('/result',{method:'POST',body:t});
 const check=(value,what)=>{if(!value)throw Error(what)};
 const fits=()=>document.documentElement.scrollWidth<=innerWidth+1;
 async function until(fn){for(let i=0;i<120;i++){if(fn())return;await new Promise(r=>setTimeout(r,60))}throw Error('timeout '+fn)}
 try{
  await until(()=>!el('boot'));
  const tiles=[...document.querySelectorAll('#colors .tile-media')].map(t=>t.getBoundingClientRect());
  check(tiles.length>=2&&tiles[0].width>0&&Math.abs(tiles[0].width-tiles[0].height)<2,'disc proportions');
  check(fits()&&Math.abs(tiles[0].top-tiles[1].top)<2,'catalogue width');
  check(el('ambientBg').getBoundingClientRect().width>0,'catalogue background');
  check(!document.querySelector('.tile[data-id="1"] .stock-overlay'),'available disc');
  await until(()=>document.querySelector('.tile[data-id="1"] img.normalized')?.naturalWidth&&
                  document.querySelector('.tile[data-id="3"] img[data-fallback]')?.naturalWidth);
  for(const img of document.querySelectorAll('#colors img'))img.loading='eager';
  await until(()=>[...document.querySelectorAll('#colors img')].every(img=>img.naturalWidth&&img.currentSrc));
  await until(()=>[...document.querySelectorAll('#colors .tile-media')].every(media=>media.querySelector('canvas')));
  // Maximum clean radius as a percentage of the JPG, including fallback photos.
  const cleanRadius={'03.jpg':32,'10.jpg':21.5,'12.jpg':29,'23.jpg':29};
  for(const media of document.querySelectorAll('#colors .tile-media')){
   const img=media.querySelector('img'),disc=media.getBoundingClientRect(),photo=img.getBoundingClientRect();
   const mask=getComputedStyle(media).clipPath.match(/^circle\(([\d.]+)%/);
   check(mask&&Number(mask[1])>=48&&Number(mask[1])<=50,'shared circular edge');
   check(Math.abs(photo.width-photo.height)<1&&Math.abs(photo.left+photo.width/2-disc.left-disc.width/2)<1&&
         Math.abs(photo.top+photo.height/2-disc.top-disc.height/2)<1,'centered photo');
   const filename=new URL(img.currentSrc).pathname.split('/').pop();
   const radius=disc.width*Number(mask[1])/photo.width;
   check(radius<=(cleanRadius[filename]??37.6),'margin, stand or ruler visible on '+filename);
   check((getComputedStyle(img).filter!=='none')===!!media.querySelector('.stock-overlay'),'mute only out of stock');
  }
  for(const [kind,label] of [['unavailable','Под заказ'],['incoming','Скоро в наличии']]){
   const badge=document.querySelector('.tile-'+kind+' .tile-media .stock-overlay');
   check(badge?.offsetHeight>0&&badge.textContent.replace(/\s+/g,' ')===label,kind);
   const range=document.createRange();
   range.selectNodeContents(badge);
   const text=range.getBoundingClientRect(),disc=badge.parentElement.getBoundingClientRect();
   check(Math.abs(text.left+text.width/2-disc.left-disc.width/2)<2&&
         Math.abs(text.top+text.height/2-disc.top-disc.height/2)<2,kind+' centered text');
   badge.closest('button').click();
   check(!el('inquiry').hidden&&el('inquiryColor').textContent.replace(/\s+/g,' ').includes(label),kind+' inquiry');
   el('shopNav').click();
  }
  el('faqNav').click();
  const [telegram,email]=[...document.querySelectorAll('.faq-actions a')].map(a=>a.getBoundingClientRect());
  check(telegram.height>=44&&telegram.top===email.top&&telegram.height===email.height&&Math.abs(telegram.width-email.width)<1,'FAQ contact actions');
  const questions=el('faq').querySelectorAll('details');
  check(questions.length===10&&!questions[0].open,'questions');
  questions[1].querySelector('summary').click();
  check(questions[1].open&&questions[1].innerText.replace(/\s+/g,' ').includes('с поиском музыки')&&fits(),'music answer');
  questions[0].querySelector('summary').click();
  check(questions[0].open&&fits(),'answer width');
  el('shopNav').click();
  check(el('ambientBg').getBoundingClientRect().width>0,'catalogue background after FAQ');
  document.querySelector('.tile[data-id="1"]').click();
  await until(()=>!el('toDelivery').disabled);
  const tile=id=>document.querySelector('.tile[data-id="'+id+'"]');
  el('plus').click();
  el('addColor').click();tile(2).click();
  el('extraColors').querySelector('.counter button:last-child').click();
  el('extraColors').querySelector('.replace-stock').click();
  check(tile(1).hidden&&!tile(2).hidden&&!tile(5).hidden,'only unassigned replacements');
  tile(5).click();
  check(JSON.stringify(lines())===JSON.stringify([{color:1,quantity:2},{color:5,quantity:2}]),'replace one line only');
  check(el('total').textContent.replace(/\D/g,'')==='22000'&&fits(),'mixed batch price');
  el('backToColors').click();
  check(tile(5).hidden,'no duplicate colours');
  tile(3).click();el('inquiryBack').click();
  check(!el('colors').hidden&&!el('returnMix').hidden,'inquiry returns to picker');
  tile(2).click();
  check(el('total').textContent.replace(/\D/g,'')==='23000'&&fits(),'replace main in mixed batch');
  el('rpmFaqLink').click();
  check(!el('faq').hidden&&el('faqSpeed').querySelector('details').open,'speed answer');
  result('ok')
 }catch(e){result(String(e))}
});
""", width=350, second_color=True, stock_states=True)

    def test_admin_pickup_payment_actions(self):
        self.run_shop(r"""
window.addEventListener('load',async()=>{
 const el=id=>document.getElementById(id);
 const result=t=>fetch('/result',{method:'POST',body:t});
 const check=(v,m)=>{if(!v)throw Error(m)};
 try{
  for(let i=0;i<120&&el('boot');i++)await new Promise(r=>setTimeout(r,60));
  const row={id:8,user_id:-1234,stage:'waiting',files:{},total:3000,quantity:1,color:'Жёлтый прозрачный',
   pickup:true,carrier:'pickup',reserved:true,rk_enabled:false,rk_reason:'Робокасса работает в тестовом режиме.'};
  const original=window.fetch;
  window.fetch=(url,options)=>url==='/api/orders/8'?Promise.resolve(Response.json(row)):original(url,options);
  const link=el('rkIssue'),manual=el('markPaid');
  await detail(8);
  check(link.offsetHeight&&link.disabled&&el('rkHint').offsetHeight&&el('rkHint').innerText.includes('тестовом режиме'),'missing offline reason');
  check(manual.offsetHeight&&!manual.disabled&&manual.textContent.includes('вручную'),'hidden manual action');
  check(el('manualHint').offsetHeight&&el('manualHint').innerText.includes('перевод'),'payment instructions');
  Object.assign(row,{rk_enabled:true,rk_reason:null,pickup_payment:'online'});
  await detail(8);
  check(link.offsetHeight&&!link.disabled&&manual.offsetHeight,'missing payment actions');
  check(document.documentElement.scrollWidth<=innerWidth+1,'order width');
  Object.assign(row,{paid:true,stage:'paid'});
  await detail(8);
  check(link.hidden&&manual.hidden&&el('manualHint').hidden,'payment buttons on paid order');
  check(el('back').textContent.trim()==='Продолжить покупки','receipt navigation');
  result('ok');
 }catch(e){result(String(e))}
});
""", owner=True, width=375)

    def test_desktop_checkout_navigation(self):
        self.run_shop(r"""
window.addEventListener('load',async()=>{
 const el=id=>document.getElementById(id);
 const result=t=>fetch('/result',{method:'POST',body:t});
 async function until(fn){for(let i=0;i<120;i++){if(fn())return;await new Promise(r=>setTimeout(r,60))}throw Error('timeout '+fn)}
 try{
  await until(()=>!el('boot'));
  document.querySelector('.tile[data-id="1"]').click();
  await until(()=>!el('toDelivery').disabled);
  el('plus').click();
  if(!el('toDelivery').textContent.replace(/\s/g,'').includes('10000₽'))throw Error('builder total');
  window.scrollTo(0,160);
  const before=scrollY;
  el('toDelivery').click();await until(()=>!el('checkoutStep').hidden);
  const extra=el('extraContact');
  if(!el('extraHelp').textContent.includes('Telegram')||extra.placeholder.includes('Почта'))throw Error('duplicate email');
  for(const [value,ok] of [['buyer@example.org',false],['@tester',true],['+7 (999) 123-45-67',true],['',true]]){
   extra.value=value;extra.dispatchEvent(new Event('input',{bubbles:true}));
   if(extra.validity.valid!==ok)throw Error('wrong web extra contact validation')
  }
  el('clearPoint').click();
  await until(()=>!el('checkoutFix').hidden&&el('checkoutFix').textContent.includes('согласие'));
  el('checkoutFix').click();
  if(document.activeElement!==el('orderConsent'))throw Error('missing consent focus');
  el('orderConsent').click();await until(()=>el('checkoutFix').hidden);
  el('toBuilder').click();
  if(Math.abs(scrollY-before)>1||el('qty').value!=='2')throw Error('lost builder state');
  result('ok')
 }catch(e){result(String(e))}
});
""", width=1280, website=True)

    def test_order_files_and_support(self):
        self.run_shop(r"""
const originalFetch=window.fetch;
const order={id:4,user_id:11,total:13000,quantity:2,color:"Чёрный",stage:"pending",durations:["3:12",null],
 comment:"<em>Оставить паузу</em>",extra_contact:"@example",files:{audio_a_01:{name:"one.wav"}}};
window.fetch=(url,options)=>url==="/api/orders/4"?Promise.resolve(Response.json(order)):originalFetch(url,options);
window.addEventListener("load",async()=>{
 const el=id=>document.getElementById(id);
 const check=(v,t)=>{if(!v)throw Error(t)};
 const result=t=>fetch("/result",{method:"POST",body:t});
 try{
   for(let i=0;i<120&&el("boot");i++)await new Promise(r=>setTimeout(r,60));
   document.querySelector("header .support-open").click();
   check(el("supportDialog").open&&el("supportDialog").querySelector("a[href^='mailto:']"),"support");
   el("supportClose").click();
   el("orderComment").value="🎵".repeat(5001);
   el("orderComment").oninput();
   check(el("commentCount").textContent==="5000 / 5000"&&Array.from(el("orderComment").value).length===5000,"note");
   await detail(4);
   const get=k=>document.querySelector('[data-file="'+k+'"]');
   check(document.querySelectorAll(".order-downloads button").length===6,"files");
   check(!get("audio_a").disabled&&get("audio_a").textContent.includes("3:12")&&get("audio_b").disabled,"audio");
   check(!el("receipt").textContent.includes("треклист позже")&&!el("receiptFiles").querySelector("em"),"text");
   check(!el("receiptFiles").querySelector("a[href*='lknpd']"),"unpaid");
   order.files.audio_a_02={name:"two.wav"};order.paid=true;order.pickup=true;
   await detail(4);
   check(get("audio_a").textContent.includes("ZIP")&&el("receiptFiles").querySelector("a[href*='lknpd']"),"zip and receipt");
   result("ok");
 }catch(e){result(String(e))}
});
""", owner=True)

    def test_delivery_warning_and_print_proof(self):
        self.run_shop(r"""
const beforeFundingFetch=window.fetch;
let reportNotice="Почта России · пополнить на 4 000 ₽";
window.fetch=async(url,options)=>{
  if(url==="/api/delivery-balances")return Response.json({notice:reportNotice,text:"20 зак. на 5 000 ₽",saved:false});
  if(url==="/api/orders/0")return Response.json({id:0,proof:true,label:true,sleeve:true,files:
    Object.fromEntries(["label_a","label_b","sleeve_front","sleeve_back"].map(k=>[k,{name:k+".jpg",size:12345}]))});
  return beforeFundingFetch(url,options);
};
window.addEventListener("load",async()=>{
 const el=id=>document.getElementById(id);
 const result=t=>fetch("/result",{method:"POST",body:t});
 const check=(v,t)=>{if(!v)throw Error(t)};
 async function until(fn){for(let i=0;i<150;i++){if(fn())return;await new Promise(r=>setTimeout(r,60))}throw Error("timeout "+fn)}
 try{
   await until(()=>!el("boot")&&!el("inventory").hidden&&el("fundingSummary").textContent.replace(/\u00a0/g," ")===reportNotice);
   check(!el("fundingManager").hidden&&el("stockNav").textContent.includes("!"),"notice");
   el("fundingManager").open=true;
   el("fundingSettings").open=true;
   el("sellerKey").value="unsaved";
   reportNotice="";
   el("fundingRefresh").click();
   await until(()=>el("fundingSummary").textContent==="Балансы доставки");
   check(el("stockNav").textContent==="Склад","stale warning");
   await el("proof").onclick();
   check(!el("sellerKey").value,"key retained");
   check(el("receiptText").textContent.replace(/\u00a0/g," ").includes("Два яблока на A4"),"layout");
   check(el("receiptFiles").querySelectorAll(".order-downloads button").length===4,"art files");
   check(el("receiptFiles").querySelector(".studio-button").getBoundingClientRect().width>0,"print access");
   result("ok");
 }catch(e){result(String(e))}
});
""", owner=True)

    def test_background_on_every_panel_and_owner_mail(self):
        self.run_shop(r"""
window.addEventListener("load",async()=>{
 const report=t=>fetch("/result",{method:"POST",body:t});
 try{
  for(let i=0;i<120&&document.getElementById("boot");i++)await new Promise(r=>setTimeout(r,50));
  const bg=document.getElementById("ambientBg");
  for(const name of panels){
    display(name);
    const rect=bg.getBoundingClientRect();
    if(rect.width<document.documentElement.clientWidth-1||rect.height<innerHeight-1||
       getComputedStyle(bg).visibility!=="visible"||Number(getComputedStyle(bg).opacity)<=0)
      throw Error("missing backdrop on "+name);
  }
  display("inventory");
  if(document.getElementById("outgoingMail").hidden)throw Error("missing owner mail");
  report("ok");
 }catch(e){report(String(e))}
});
""",owner=True,width=1280)

    def test_telegram_link_is_opt_in_at_checkout(self):
        self.run_shop(r"""
const rawFetch=window.fetch;
let starts=0,approved=false,linked=false;
window.fetch=async(url,args)=>{
 const codes=[{code:"PUBLIC",percent:50,personal:false}];
 if(url==="/api/telegram-link"){
   const action=args.body&&JSON.parse(args.body).action;
   if(action==="begin"){starts++;return Response.json({token:"a".repeat(32),number:"0382",lifetime:600})}
   if(action==="confirm")linked=approved;
   else return Response.json({approved,label:"@buyer"});
 }
 if(linked)codes.push({code:"PERSONAL",percent:30,personal:true});
 if(url==="/api/promo-codes"||url==="/api/telegram-link")return Response.json({codes,linked,shared:linked});
 if(url==="/api/quote")return Response.json({total:JSON.parse(args.body).promo_code==="PERSONAL"?3500:5000,reserve_hours:24});
 return rawFetch(url,args);
};
window.addEventListener("load",async()=>{
 const el=id=>document.getElementById(id),report=t=>fetch("/result",{method:"POST",body:t});
 const check=(v,t)=>{if(!v)throw Error(t)};
 async function until(fn){for(let i=0;i<150;i++){if(fn())return;await new Promise(r=>setTimeout(r,50))}throw Error("timeout "+fn)}
 try{
  await until(()=>!el("boot"));
  document.querySelector('.tile[data-id="1"]').click();
  await until(()=>!el("toDelivery").disabled);
  el("toDelivery").click();await until(()=>!el("checkoutStep").hidden&&lastQuote);
  check(!starts&&!el("linkDialog").open&&!el("promoEntry").open&&!orderPayload().promo_code,"opt-in only");
  el("promoEntry").open=true;
  check(!el("checkoutLink").hidden&&el("linkAtOrder").textContent.replace(/\s/g," ")==="Привязать Telegram к сайту","label");
  el("linkAtOrder").click();
  await until(()=>!el("linkWait").hidden);
  check(el("linkTelegram").href.endsWith("start=link_"+"a".repeat(32)),"direct bot link");
  approved=true;window.dispatchEvent(new Event("focus"));
  await until(()=>!el("finishLink").hidden);
  check(el("linkStatus").textContent.includes("@buyer")&&!orderPayload().promo_code,"identity review");
  el("finishLink").click();
  await until(()=>lastQuote?.total===3500);
  check(!el("linkDialog").open&&el("checkoutLink").hidden&&orderPayload().promo_code==="PERSONAL","best personal after linking");
  report("ok");
 }catch(e){report(String(e))}
});
""",website=True)

    def test_personal_code_autopick_and_manual_choice(self):
        self.run_shop(r"""
const rawFetch=window.fetch;
let wallet=[{code:"FIVE",percent:5,personal:true},{code:"LATE",percent:20,personal:true,expires_at:4102444800},{code:"EARLY",percent:20,personal:true,expires_at:4000000000},{code:"PUBLIC",percent:50,personal:false}];
window.fetch=async(url,args)=>{
 if(url==="/api/catalog")return Response.json({...await (await rawFetch(url,args)).json(),discounts:[[10,5]]});
 if(url==="/api/promo-codes")return Response.json({codes:wallet});
 if(url==="/api/quote"){
   const order=JSON.parse(args.body),code=order.promo_code;
   const percent=code==="MANUAL"?25:wallet.find(c=>c.code===code)?.percent||0;
   return Response.json({total:5000*order.quantity*(100-Math.max(percent,order.quantity>=10?5:0))/100,
                         promo_code:code,promo_percent:percent,reserve_hours:24});
 }
 return rawFetch(url,args);
};
window.addEventListener("load",async()=>{
 const el=id=>document.getElementById(id),report=t=>fetch("/result",{method:"POST",body:t});
 const check=(v,t)=>{if(!v)throw Error(t)};
 async function until(fn){for(let i=0;i<150;i++){if(fn())return;await new Promise(r=>setTimeout(r,50))}throw Error("timeout "+fn)}
 try{
  await until(()=>!el("boot"));
  document.querySelector('.tile[data-id="1"]').click();
  await until(()=>!el("toDelivery").disabled);
  el("toDelivery").click();await until(()=>!el("checkoutStep").hidden&&lastQuote);
  check(el("ambientBg").getBoundingClientRect().width>0,"checkout backdrop");
  check(orderPayload().promo_code==="EARLY"&&lastQuote.total===4000,"best on entry");
  wallet.push({code:"NEWPUBLIC",percent:60,personal:false});
  el("promoEntry").open=true;
  const option=name=>el("promoEntry").querySelector('[data-code="'+name+'"]');
  await until(()=>option("NEWPUBLIC"));
  check(orderPayload().promo_code==="EARLY"&&lastQuote.total===4000,"new public did not override personal");
  check(option("EARLY").getAttribute("aria-pressed")==="true","marked applied");
  check(option("PUBLIC").textContent.includes("Общий"),"public visible");
  option("PUBLIC").click();await until(()=>lastQuote?.total===2500);
  check(orderPayload().promo_code==="PUBLIC","manual public code");
  option("FIVE").click();await until(()=>lastQuote?.total===4750);
  check(orderPayload().promo_code==="FIVE","one tap");
  el("removePromo").click();check(!orderPayload().promo_code,"opt out");
  el("toBuilder").click();el("toDelivery").click();await until(()=>!el("checkoutStep").hidden);
  check(!orderPayload().promo_code,"opt out survived");
  el("promoCode").value="manual";el("promoCode").dispatchEvent(new Event("input",{bubbles:true}));
  el("applyPromo").click();await until(()=>lastQuote?.total===3750);
  check(orderPayload().promo_code==="MANUAL","manual code");
  resetPromo();wallet=wallet.slice(0,1);offers(wallet);el("qty").value=10;prices();
  check(!orderPayload().promo_code&&el("discount").textContent.includes("тираж"),"volume tie");
  el("qty").value=1;prices();check(orderPayload().promo_code==="FIVE","lower quantity");
  offers([{code:"PUBLIC",percent:50,personal:false}]);prices();
  check(!orderPayload().promo_code&&option("PUBLIC"),"public only is manual");
  report("ok");
 }catch(e){report(String(e))}
});
""",width=350)

    def test_promo_manager_recipient_or_public(self):
        self.run_shop(r"""
const rawFetch=window.fetch,saved=[];
window.fetch=async(url,args)=>{
 if(url==="/api/promos/recipient"){
   const q=JSON.parse(args.body).recipient;
   if(q==="@unknown")return new Response("Не найден",{status:400});
   return Response.json({key:"1234567",telegram:true,label:"Telegram · @example"});
 }
 if(url==="/api/promos"&&args.method==="POST"){
   saved.push(JSON.parse(args.body));return Response.json({promos:[],telegram_sent:true});
 }
 return rawFetch(url,args);
};
window.addEventListener("load",async()=>{
 const el=id=>document.getElementById(id),report=t=>fetch("/result",{method:"POST",body:t});
 const input=v=>{el("newPromoUser").value=v;el("newPromoUser").dispatchEvent(new Event("input"))};
 async function until(fn){for(let i=0;i<150;i++){if(fn())return;await new Promise(r=>setTimeout(r,50))}throw Error("timeout "+fn)}
 try{
   await until(()=>!el("boot")&&!el("inventory").hidden&&!el("promoManager").hidden);
   el("promoManager").open=true;
   const send=el("createPromo");
   el("newPromoCode").value="PRIVATE";el("newPromoPercent").value=20;
   input("@unknown");await until(()=>el("recipientResult").hasAttribute("data-error"));
   send.click();if(!send.disabled||saved.length)throw Error("unresolved created a code");
   input("@example");await until(()=>!send.disabled);
   if(!send.innerText.includes("Telegram"))throw Error("missing notice");
   send.click();await until(()=>saved.length===1&&el("newPromoUser").value==="");
   if(saved[0].recipient_key!=="1234567"||saved[0].recipient!=="@example")throw Error("wrong recipient");
   el("newPromoCode").value="PUBLIC";el("newPromoPercent").value=10;
   send.click();await until(()=>saved.length===2);
   if("recipient" in saved[1]||"recipient_key" in saved[1])throw Error("leaked previous recipient");
   report("ok");
 }catch(e){report(String(e))}
});
""",owner=True,width=430)

    def test_inventory_saves_all_filtered_edits_once(self):
        self.run_shop(r"""
const originalFetch=window.fetch;
let saved=[];
const colors=[{id:1, name:"Чёрный",atlas:31,stock:10,price:5000},
              {id:2, name:"Белый",atlas:1,stock:0,price:5700}];
window.fetch=async(url,options)=>{
  if(url==="/api/catalog"){
    const catalog=await (await originalFetch(url,options)).json();
    return Response.json({...catalog,colors});
  }
  if(url==="/api/stock"){
    const {changes}=JSON.parse(options.body);saved.push(changes);
    for(const c of changes)Object.assign(colors[c.color-1],{stock:c.stock,incoming:c.incoming});
    return Response.json({ok:true});
  }
  return originalFetch(url,options);
};
window.addEventListener("load",async()=>{
 const el=id=>document.getElementById(id);
 const report=t=>fetch("/result",{method:"POST",body:t});
 const input=(id,v)=>{el(id).value=v;el(id).dispatchEvent(new Event("input"))};
 async function until(fn){for(let i=0;i<180;i++){if(fn())return;await new Promise(r=>setTimeout(r,50))}throw Error("timeout "+fn)}
 try{
   await until(()=>!el("boot")&&el("stock-2")&&!el("inventory").hidden);
   el("colorManager").open=true;
   if(el("stocks").querySelector("button")||!el("stockSave").disabled)throw Error("per-row save");
   input("stock-1","6");input("stockSearch","белый");
   if(!el("stock-1").parentElement.hidden)throw Error("filter");
   el("stock-2").parentElement.querySelector("input[type=checkbox]").click();
   el("stockSave").click();
   await until(()=>el("stockFeedback").textContent.includes("сохранены")&&el("stockSave").disabled);
   if(saved.length!==1||saved[0].length!==2||saved[0][0].stock!==6||!saved[0][1].incoming)throw Error("wrong batch");
   report("ok");
 }catch(e){report(String(e))}
});
""",owner=True)

    def test_backup_editor(self):
        self.run_shop(r"""
const originalFetch=window.fetch;
let connected=false;
window.fetch=async(url,opts)=>{
 if(url!=="/api/backups")return originalFetch(url,opts);
 const data=JSON.parse(opts.body);
 if(data.op==="cloud-connect")connected=data.bucket==="test-vault"&&data.access==="test-access-id"&&data.secret==="test-value-not-real";
 return Response.json({busy:false,healthy:true,items:[],cloud:{connected,bucket:"test-vault",stamp:1798012800,verified:1798012900,healthy:true,size:1024}});
};
window.addEventListener("load",async()=>{
 const el=id=>document.getElementById(id);
 const report=t=>fetch("/result",{method:"POST",body:t});
 async function until(fn){for(let i=0;i<160;i++){if(fn())return;await new Promise(r=>setTimeout(r,50))}throw Error("timeout "+fn)}
 try{
   await until(()=>!el("boot")&&!el("inventory").hidden);
   el("stockSettings").open=true;el("backupManager").open=true;
   await until(()=>el("cloudState").textContent.replace(/\s+/g," ").includes("пока не подключена"));
   el("cloudEditor").open=true;
   el("cloudBucket").value="test-vault";el("cloudAccess").value="test-access-id";el("cloudSecret").value="test-value-not-real";
   el("cloudConnect").click();
   await until(()=>connected&&!el("cloudActions").hidden&&el("cloudState").textContent.includes("Проверена"));
   if(el("cloudAccess").value||el("cloudSecret").value||el("cloudEditor").open)throw Error("credentials retained");
   report("ok");
 }catch(e){report(String(e))}
});
""",owner=True)

    def test_cdek_settings(self):
        self.run_shop(r"""
const originalFetch=window.fetch;
let stored=false;
window.fetch=async (url,options)=>{
  if(url!=="/api/cdek/setup")return originalFetch(url,options);
  const data=JSON.parse(options.body);
  if(data.op==="disconnect")stored=false;
  if(data.op==="connect"){
    if(data.client_id!=="example"||data.client_secret!=="proof")return new Response("Invalid",{status:409});
    stored=true;
  }
  return Response.json({saved:stored,verified:stored,price:420});
};
window.addEventListener("load",async()=>{
 const el=id=>document.getElementById(id);
 const wait=ms=>new Promise(r=>setTimeout(r,ms));
 const check=(v,t)=>{if(!v)throw Error(t)};
 async function until(fn){for(let i=0;i<120;i++){if(fn())return;await wait(60)}throw Error("timeout "+fn)}
 const result=t=>fetch("/result",{method:"POST",body:t});
 try{
   await until(()=>!el("boot")&&el("cdekEditor").open&&!el("cdekSave").disabled);
   check(el("cdekClientId").getBoundingClientRect().width>0,"form hidden");
   check(el("cdekManager").scrollWidth<=el("cdekManager").clientWidth+1,"overflow");
   el("cdekClientId").value="example";
   el("cdekClientSecret").value="proof";
   el("cdekSave").click();
   await until(()=>el("cdekState").textContent.includes("420"));
   check(!el("cdekClientSecret").value&&!el("cdekClientId").value,"retained input");
   check(!el("cdekCheck").hidden&&!el("cdekEditor").open,"verify state");
   el("cdekDelete").click();
   await until(()=>!stored&&el("cdekEditor").open);
   el("cdekClientSecret").value="unsaved";
   el("aboutNav").click();
   await until(()=>!el("cdekClientSecret").value);
   result("ok");
 }catch(e){result(String(e))}
});
""", owner=True)

    def test_cdek_shipment_and_two_labels(self):
        self.run_shop(r"""
const originalFetch=window.fetch;
let sent=0,proceed=false;
window.confirm=()=>proceed;
window.fetch=async (url,options)=>{
  if(url==="/api/cdek/setup")return Response.json({saved:true});
  if(url==="/api/orders/7")return Response.json({id:7,user_id:11,total:3000,quantity:1,paid:true,
      color:"Чёрный",stage:"production",cs:sent?{track:"1234567890",status:"CREATED",origin:"M1",
      fee:25000,commission:1250,places:1}:null});
  if(url==="/api/orders/7/delivery")return Response.json({requested:true,fields:{name:"Test Buyer",
      city:"Город",phone:"Test",pvz:"P1",pickup:"Выдача"}});
  if(url==="/api/orders/7/cdek"){
    const d=JSON.parse(options.body);
    if(d.op==="origins")return Response.json({points:[{code:"M1",address:"Пункт сдачи"}]});
    if(d.op==="preview"&&d.origin==="M1")return Response.json({rate:{name:"Посылка",cost:250,fee:25000},
        sender:"Пункт сдачи",destination:"Выдача",boxes:[{weight:300,length:33,width:33,height:3}],
        goods:3000,fee:25000,agreed:true,commission:1250,token:"test-token"});
    if(d.op==="create"&&d.token==="test-token"){sent++;return Response.json({note:""})}
    throw Error("unhandled "+d.op);
  }
  return originalFetch(url,options);
};
window.addEventListener("load",async()=>{
 const el=id=>document.getElementById(id);
 const wait=ms=>new Promise(r=>setTimeout(r,ms));
 const check=(v,t)=>{if(!v)throw Error(t)};
 async function until(fn){for(let i=0;i<120;i++){if(fn())return;await wait(60)}throw Error("timeout "+fn)}
 const result=t=>fetch("/result",{method:"POST",body:t});
 try{
   await until(()=>!el("boot")&&!el("cdekCheck").hidden);
   await detail(7);
   const area=el("cdekActions");
   const find=t=>[...area.querySelectorAll("button")].find(b=>b.textContent.includes(t)&&!b.disabled);
   const click=async t=>{await until(()=>find(t));find(t).click()};
   await click("Подготовить");await click("Пункт сдачи");await click("Рассчитать");
   await click("Создать накладную");
   check(!sent&&area.textContent.includes("250")&&area.textContent.includes("12,5"),"preview");
   proceed=true;
   await click("Создать накладную");
   await until(()=>find("Ярлык 100"));
   check(sent===1&&el("togglePickup").hidden&&area.textContent.includes("1234567890"),"track");
   check(area.scrollWidth<=area.clientWidth+1,"overflow");
   const {PDFDocument}=await import("/assets/label-tools.js?v=71");
   const {makeLabels}=await import("/assets/labels.js?v=89");
   const doc=await PDFDocument.create();
   for(const size of [[298,420],[420,298]])doc.addPage(size).drawText("TEST");
   const pdf=await doc.saveAsBase64();
   const blob=await makeLabels([{kind:"ship",carrier:"cdek",places:2,pdf,number:"1234567890"}]);
   const out=await PDFDocument.load(await blob.arrayBuffer());
   check(out.getPageCount()===2&&out.getPages().every(p=>Math.abs(p.getWidth()*25.4/72-100)<.01&&Math.abs(p.getHeight()*25.4/72-150)<.01),"paper");
   result("ok");
 }catch(e){result(String(e))}
});
""", owner=True)

    def test_embedded_print_and_original_download_in_chrome(self):
        self.run_shop(r"""
window.addEventListener("load",async()=>{
 const el=id=>document.getElementById(id);
 const check=(v,t)=>{if(!v)throw Error(t)};
 const result=t=>fetch("/result",{method:"POST",body:t});
 const before=window.fetch,downloads=[],uploads=[];
 const token="x".repeat(43);
 const until=async fn=>{for(let i=0;i<450;i++){if(fn())return;await new Promise(r=>setTimeout(r,40))}
   throw Error("timeout "+fn+" "+el("studioMsg").textContent+" "+el("pdfInfo").textContent)};
 try{
   await until(()=>!el("boot"));
   check(window.top!==window.self,"must be embedded");
   window.showSaveFilePicker=()=>{throw Error("picker called")};
   window.Telegram.WebApp.openLink=()=>{throw Error("new tab attempted")};
   window.Telegram.WebApp.downloadFile=(params,cb)=>{downloads.push(params);cb(true)};
   window.fetch=async(url,o)=>{
     if(url==="/api/print-export"||url==="/api/order-download"){
       check(o.headers["X-Telegram-Init-Data"]==="test","admin auth");
       if(url==="/api/order-download"){
         const order=JSON.parse(o.body);
         check(order.field==="label_a"&&order.id===0,"order scope");
         return Response.json({key:token,name:"KROOG_label_a.jpg"});
       }
       check(o.headers["Content-Type"]==="application/octet-stream"&&o.body.size>0&&
             typeof o.body.arrayBuffer==="function","expected binary PDF chunk");
       uploads.push([o.headers["X-Print-Kind"],o.body]);
       return Response.json({key:token,offset:Number(o.headers["X-Print-Offset"])+o.body.size});
     }
     return before(url,o);
   };
   await detail(0);
   el("receiptFiles").querySelector('[data-file="label_a"]').click();
   await until(()=>downloads.length===1);
   check(downloads[0].file_name==="KROOG_label_a.jpg","JPG");
   const buttons=el("receiptFiles").querySelectorAll(".order-pdfs button");
   check(buttons.length===2,"two direct PDFs");
   buttons[0].click();
   await until(()=>!el("studioResult").hidden&&!el("pdfDownload").hidden);
   const link=el("pdfDownload");
   check(link.hasAttribute("download"),el("pdfInfo").textContent);
   check(link.download==="KROOG_LABELS_A4_Graphtec.pdf"&&!link.target,"in-app link");
   const buf=await new Blob(uploads.map(x=>x[1])).slice(0,4096).text();
   check(buf.startsWith("%PDF")&&buf.includes("139.7818")&&uploads.every(x=>x[0]==="graphtec"),"Graphtec PDF");
   link.click();
   check(downloads.length===2&&downloads[1].file_name===link.download,"PDF callback");
   check(downloads.every(d=>d.url===location.origin+"/download/"+token+"/"+d.file_name),"scoped HTTPS path");
   hidePDF();
   check(!link.hasAttribute("href")&&!link.onclick,"stale download");
   uploads.length=0;
   check(el("receiptTitle").textContent.includes("PRINT 02"),"wrong proof");
   buttons[1].click();
   await until(()=>!el("studioResult").hidden&&!el("pdfDownload").hidden);
   const sleeve=await new Blob(uploads.map(x=>x[1])).slice(0,12288).text();
   check(sleeve.includes("1683.7796 1842.5197")&&sleeve.includes("141.4758 338 m")&&
         sleeve.includes("314.8949 m")&&sleeve.includes("/Key Do")&&
         uploads.every(x=>x[0]==="sleeve"),"sleeve key, pointers and crease backup");
   hidePDF();uploads.length=0;
   await savePDF(1,async()=>new Blob(["%PDF-",new Uint8Array(800000),"%%EOF"],{type:"application/pdf"}));
   window.Telegram.WebApp.downloadFile=(p,cb)=>cb(false);
   link.click();
   check(uploads.length===2&&uploads.every(x=>x[0]==="sleeve"),"sleeve upload");
   check(link.download==="KROOG_SLEEVE_594x650.pdf"&&link.textContent==="Скачать напрямую","cancel fallback");
   result("ok");
 }catch(e){result(String(e))}
});
""", embedded=True)

    def run_shop(self, script, owner=False, embedded=False, width=390, website=False, second_color=False, stock_states=False):
        results = queue.Queue()
        html = (shop.APP / 'index.html').read_text(encoding="utf-8")
        start = html.index('<script>window.addEventListener("load",()=>{const s=')
        html = html[:start] + '<script>' + BOOT + script + '</script>' + html[html.index('<link rel="stylesheet" media="print"'):]
        if owner or website:
            html = html.replace("<body ", '<body data-website="true" ')
        if website:
            html = html.replace('pattern="@?[A-Za-z][A-Za-z0-9_]{4,31}"', 'type="email"')
        assets = {"/": (html.encode(), "text/html"), "/assets/builder.js": (shop.builder_module(), "text/javascript")}
        if embedded:
            frame = b'<iframe src="/" sandbox="allow-scripts allow-same-origin allow-popups"></iframe>'
            assets["/embed"] = (frame, "text/html")
            files = {k: {"name": k+".jpg"} for k in shop.artwork.FIELDS}
            assets["/api/orders/0"] = (json.dumps(dict(id=0, proof=True, files=files, rpm=33,
                color="Чёрный")).encode(), "application/json")
            for k in files:
                assets["/api/orders/0/artwork/"+k] = ((shop.PROOF_DIR/(k+".jpg")).read_bytes(), "image/jpeg")
            for name in ("index.html","bridge.js","print.js","export.js","studio.js","preview.js"):
                mime = "text/html" if name.endswith(".html") else "text/javascript"
                assets["/assets/studio/"+name] = ((shop.APP/"assets"/"studio"/name).read_bytes(),mime)
        for name in ('shop.js', 'vinyl.js', 'typography.js', 'shop.css', 'brand.css', 'supplier/31.jpg', 'studio/lines.jpg'):
            mime = {'js':'text/javascript', 'css':'text/css', 'jpg':'image/jpeg'}[name.split('.')[-1]]
            assets['/assets/'+name] = ((shop.APP/'assets'/name).read_bytes(), mime)
        if owner:
            for name in ("cdek.js","labels.js","label-tools.js"):
                assets["/assets/"+name] = ((shop.APP/"assets"/name).read_bytes(),"text/javascript")
        data = {"catalog": dict(admin=owner, cdek_available=owner, discounts=[], colors=[dict(id=1, atlas=31, name="Чёрный",
                stock=10, price=5000)], codes=[], contact="buyer@example.org" if website else "@tester", sleeve=1000, label=500, rush=25, email_verified=True),
                "quote": dict(total=13000, reserve_hours=24)}
        if second_color:
            data["catalog"]["colors"].append(dict(id=2, atlas=1, name="Белый", stock=5, price=5500))
            assets['/assets/supplier/01.jpg'] = ((shop.APP/'assets/supplier/01.jpg').read_bytes(), 'image/jpeg')
        if stock_states:
            # Exercise the preview and the supplier fallback in the same grid.
            assets['/assets/previews/31.jpg'] = assets['/assets/supplier/31.jpg']
            for index in (1, 3, 4, 10, 12, 23):
                name = f'{index:02}.jpg'
                folder = 'supplier' if index in (3, 23) else 'previews'
                assets[f'/assets/{folder}/{name}'] = ((shop.APP/'assets/supplier'/name).read_bytes(), 'image/jpeg')
            data["catalog"]["manager_url"] = "https://t.me/example"
            data["catalog"]["colors"].extend([
                dict(id=5, atlas=4, name="Голубой марбл", stock=9, price=6000),
                dict(id=4, atlas=10, name="Жёлтый прозрачный", stock=0, price=6000, incoming=True),
                dict(id=3, atlas=3, name="Бирюзовый прозрачный", stock=0, price=5700),
                dict(id=6, atlas=12, name="Зелёный прозрачный", stock=0, price=6000),
                dict(id=7, atlas=23, name="Оранжевый пастельный", stock=0, price=6400),
            ])
        if owner:
            data.update(orders={"orders":[],"active":0,"count":0},promos={"promos":[]},inquiries={"inquiries":[]})
        for path, obj in data.items():
            assets["/api/"+path] = (json.dumps(obj).encode(), "application/json")

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body, mime = assets.get(urlsplit(self.path).path, (b'', 'text/plain'))
                self.send_response(200 if body else 404)
                self.send_header('Content-Type', mime+'; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline' blob: data:")
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                if self.path == '/result':
                    results.put(self.rfile.read(int(self.headers['Content-Length'])).decode())
                self.send_response(204)
                self.end_headers()

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, tempfile.TemporaryDirectory() as profile:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            proc = subprocess.Popen([CHROME, '--headless', '--no-first-run', '--disable-background-networking',
                                     f'--window-size={width},810', '--user-data-dir='+profile,
                                     'http://127.0.0.1:'+str(server.server_port)+'/'+('embed' if embedded else '#cdek' if owner else '')],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                try:
                    result = results.get(timeout=38)
                except queue.Empty:
                    self.fail("Chrome exited early" if proc.poll() is not None else "No result from test page")
                self.assertEqual(result, 'ok')
            finally:
                proc.terminate()
                proc.communicate(timeout=10)
                server.shutdown()
