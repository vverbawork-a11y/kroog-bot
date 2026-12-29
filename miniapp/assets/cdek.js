"use strict";
function setupParcel(order){
  const editor=$("parcelEditor"),form=$("parcelForm"),note=form.querySelector("small");
  editor.hidden=false;editor.open=false;form.reset();note.textContent="";
  $("parcelTemplate").hidden=order.quantity!==1;
  const boxes=order.boxes||[];
  $("boxPlan").textContent=boxes.length?"Оценка для коробок 33 × 33 × 3 см · "+
    (boxes.length>1?(boxes.length-1)+" × 1100 г + ":"")+boxes.at(-1).weight+" г"+
    (boxes.length>1?". СДЭК рассчитает все места вместе. Для отправки одной коробкой введите её фактические размеры.":". Уточните вес на весах."):"";
  const keys=["weight","length","width","height"];
  for(const key of keys)form.elements.namedItem(key).value=order.parcel?.[key]??"";
  form.onsubmit=async e=>{
    e.preventDefault();
    const data=Object.fromEntries(keys.map(k=>[k,form.elements.namedItem(k).valueAsNumber]));
    data.template=form.elements.template.checked;
    note.textContent="Сохраняем…";
    try{
      await api("orders/"+order.id+"/package",data);
      if(form.onsubmit===submit)note.textContent=data.template?"Упаковка и шаблон сохранены":"Упаковка сохранена";
    }catch(error){if(form.onsubmit===submit)note.textContent=error.message;}
  };
  const submit=form.onsubmit;
}

function setupPickup(id,d){
  const oz=d.ozon,combined=oz?.combined;
  const root=oz?$(oz.buyer?"buyerMap":"ozMap"):$("pvzPicker"),city=oz?{}:$("deliveryCity"),address=oz?{}:$("deliveryPickup");
  const postal=oz?.postal;
  const label=postal?"Почты России":oz?"Ozon":"СДЭК";
  const title=p=>(combined?names[p.service]+" · ":"")+(p.city?p.city+", "+p.address:p.address);
  const path=combined?"cdek/buyer":postal?"postal/buyer":oz?(oz.buyer?"ozon/buyer":"ozon/setup"):"delivery/"+id+"/cdek",abort=new AbortController();
  let refresh,geoTimer,postTimer,timer;
  const state={code:d.fields?.pvz,close(){
    abort.abort();clearTimeout(postTimer);clearTimeout(timer);clearTimeout(refresh);clearTimeout(geoTimer);root.replaceChildren();city.oninput=address.oninput=null;
  }};
  root.replaceChildren();
  if(!oz)$("deliveryRate").textContent=d.deferred?"СДЭК · при получении 0 ₽. Оплата заказа отложена.":d.prepaid?"Доставка СДЭК оплачена · "+money(d.prepaid/100):"";
  if(d.readonly||d.prepaid)return state;
  function btn(parent,text,action){
    const b=part(parent,"button",text);b.type="button";b.onclick=action;return b;
  }
  const toggle=btn(root,"",open),panel=part(root,"div","");
  toggle.className="openMap";panel.hidden=true;
  const caption=()=>toggle.textContent=state.code?"Изменить пункт · "+state.code:combined?"Выбрать пункт на общей карте":"Выбрать пункт "+label+" на карте";
  caption();
  const output=$("deliveryRate");
  state.price=async()=>{
    if(oz||abort.signal.aborted)return;
    const seq=state.seq=(state.seq||0)+1;
    state.token=null;state.pending=false;output.textContent="";
    if(!state.code||!d.rates)return;
    state.pending=true;output.textContent="Рассчитываем доставку…";
    let r;
    try{r=(await api(path,{op:"quote",code:state.code})).rate;}catch{}
    if(abort.signal.aborted||seq!==state.seq)return;
    state.pending=false;
    state.token=r?.token;
    output.textContent=r?(r.token?"Доставка · ":"Около ")+cdekText(r):"Стоимость доставки согласуем до отправки.";
    if(!r&&d.fields?.fee&&d.fields.pvz===state.code)output.textContent="Ранее подтверждено · "+money(d.fields.fee/100)+". Стоимость уточним до отправки.";
  };
  state.price();
  city.oninput=address.oninput=()=>{state.code=null;caption();state.price();};
  const search=part(panel,"input","");search.placeholder="Город, улица, метро или код";search.type="search";
  search.setAttribute("aria-label",search.placeholder);
  const near=btn(panel,"Найти рядом со мной",locate);
  const geoStatus=part(panel,"small",""),loading=part(panel,"small","");
  geoStatus.role=loading.role="status";
  const message=part(panel,"small","");message.role="status";
  const wider=btn(panel,"Расширить поиск по всем службам",()=>{
    clearTimeout(timer);search.value="";searchCenter=false;
    z=Math.max(5,z-1);tabs.all.click();
  });
  wider.className="pvzHelp";wider.hidden=true;
  const map=part(panel,"div","");map.className="pvzMap";map.hidden=true;
  const layer=part(map,"div","");layer.className="pvzLayer";
  const credit=part(map,"a","© OpenStreetMap contributors");
  credit.href="https://www.openstreetmap.org/copyright";credit.target="_blank";credit.rel="noopener noreferrer";
  const zoom=part(map,"div","");zoom.className="pvzZoom";
  for(const n of [1,-1])btn(zoom,n>0?"+":"−",()=>{if(!fingers.size){z=Math.max(5,Math.min(17,z+n));draw();}});
  const card=part(panel,"div","");card.className="pvzCard";card.hidden=true;
  const list=combined?null:part(panel,"div","");
  if(list)list.className="pvzList";
  const suggestions=combined?part(panel,"div",""):null;
  if(suggestions){
    suggestions.className="addressMatches";
    panel.insertBefore(suggestions,search.nextSibling);
    search.onfocus=()=>{if(center)filter(true);};
    search.onblur=()=>{setTimeout(()=>{if(!suggestions.contains(document.activeElement))suggestions.replaceChildren();},180);};
  }
  const fallback=part(panel,"a","Открыть справочник СДЭК ↗");
  fallback.href="https://www.cdek.ru/ru/offices/";fallback.target="_blank";fallback.rel="noopener noreferrer";
  if(oz){fallback.remove();search.placeholder=postal?"Индекс отделения · 6 цифр":"Город, улица или ID пункта";search.setAttribute("aria-label",search.placeholder);}
  if(postal){
    search.maxLength=6;search.inputMode="numeric";
    btn(panel,"Искать в этой области",()=>{search.value="";clearTimeout(timer);loadPoints();});
  }
  const norm=s=>s.toLowerCase().replaceAll("ё","е").replace(/[,.-]/g," ").trim();
  let points=[],results=[],center,z=13,chosen,geo;
  const pack=d.parcel,images=new Map();
  let busy=false,pending=true,geoSeq=0;
  // Combine two nationwide directories with the postal lookup for this area.
  const pools={}, hints={}, tabs={}, names={cdek:"СДЭК",ozon:"Ozon",postal:"Почта России"};
  let active="all",lastArea="",areaEpoch=0,searchCenter=false;
  const enabled=k=>!!oz?.services?.[k];
  if(combined){
    const choices=part(panel,"div","");choices.className="serviceTabs";panel.insertBefore(choices,search);
    for(const k of ["all","cdek","ozon","postal"]){
      if(k!=="all"&&!enabled(k))continue;
      const t=tabs[k]=btn(choices,names[k]||"Все",()=>{
        active=k;
        for(const [key,tab] of Object.entries(tabs))tab.setAttribute("aria-pressed",String(key===k));
        filter();scheduleArea();
      });
      t.dataset.service=k;t.setAttribute("aria-pressed",String(k===active));
    }
    search.placeholder="Город, улица, дом";
    search.setAttribute("aria-label",search.placeholder);
    const hint=part(panel,"small",enabled("postal")?"Для поиска отделений Почта получает округлённые координаты центра карты.":"Выберите пункт на карте или введите адрес.");
    panel.insertBefore(hint,near);
  }
  const heading=part(panel,"label",combined?"Адрес для поиска":postal?"Индекс отделения":"Поиск пункта выдачи");
  heading.className="mapLabel";heading.htmlFor=search.id=root.id+"Search";panel.insertBefore(heading,search);
  function report(k,text){
    hints[k]=text;loading.textContent=Object.values(hints).filter(Boolean).join(" · ");
  }
  function fill(k,rows){
    pools[k]=rows.filter(p=>Number.isFinite(p.lat)&&Number.isFinite(p.lon));
    for(const p of pools[k]){
      p.service=k;
      p.key=norm([p.city,p.region,p.address,p.code,p.metro].join(" "));
    }
    points=[...(pools.cdek||[]),...(pools.ozon||[]),...(pools.postal||[])];
  }
  async function nationwide(k){
    report(k,names[k]+" · загрузка…");
    try{
      const data=await api(k+"/buyer",{op:k==="cdek"?"points":"directory"});
      if(abort.signal.aborted)return;
      fill(k,Array.isArray(data)?data:data.points);
      report(k,data.loading?"Ozon · список обновляется":"");
      if(data.loading)refresh=setTimeout(()=>{if(!panel.hidden)nationwide(k);else pending=true;},20000);
      filter(true);
    }catch{
      if(!abort.signal.aborted){report(k,names[k]+" · временно недоступно");pending=true;}
    }
  }
  function scheduleArea(){
    if(!combined||!enabled("postal")||!center||panel.hidden||abort.signal.aborted)return;
    const code=search.value.trim();
    const area=/^[1-9][0-9]{5}$/.test(code)?{code}:{lat:+center.lat.toFixed(2),lon:+center.lon.toFixed(2)};
    const key=JSON.stringify(area);
    if(key===lastArea)return;
    clearTimeout(postTimer);lastArea=key;
    const seq=++areaEpoch;
    postTimer=setTimeout(async()=>{
      if(abort.signal.aborted)return;
      report("postal","Почта · поиск отделений…");
      try{
        const data=await api("postal/buyer",{op:"directory",...area});
        if(seq!==areaEpoch||abort.signal.aborted)return;
        fill("postal",data.points);
        if(area.code&&data.points.length){center=data.points[0];z=15;searchCenter=true;}
        report("postal","");filter(true);
      }catch(e){
        if(seq!==areaEpoch||abort.signal.aborted)return;
        lastArea="";fill("postal",[]);filter(true);report("postal","Почта · "+e.message);
      }
    },500);
  }
  function combinedFilter(words){
    const pool=active==="all"?points:(pools[active]||[]);
    const wanted=words.filter(w=>!["г","ул","улица","д","дом"].includes(w));
    const allMatches=wanted.length?points.filter(p=>wanted.every(w=>p.key.includes(w))):points;
    const matches=active==="all"?allMatches:allMatches.filter(p=>p.service===active);
    const centers=matches.length?matches:allMatches;
    if(words[0]&&centers.length&&!searchCenter){
      const ref=geo||center;
      center=centers.reduce((best,p)=>distance(p,ref)<distance(best,ref)?p:best);
      z=Math.max(z,14);searchCenter=true;
    }
    results=words[0]?matches:pool;
    suggestions.replaceChildren();
    if(wanted.join("").length>=3&&document.activeElement===search&&!chosen){
      for(const p of matches.slice(0,5)){
        const row=btn(suggestions,title(p),()=>{
          search.value=[p.city,p.address].filter(Boolean).join(", ");
          suggestions.replaceChildren();select(p);
        });
        row.onmousedown=e=>e.preventDefault();
      }
    }

    if(!words[0]||searchCenter||/^\d{6}$/.test(search.value.trim()))scheduleArea();
    draw();
  }
  function open(){
    if(combined&&website&&!catalog.email_verified){openMail();return;}
    panel.hidden=!panel.hidden;
    if(!combined)clearTimeout(refresh);
    if(panel.hidden){caption();return;}
    toggle.textContent="Свернуть карту";
    center??={lat:55.752,lon:37.62};
    map.hidden=false;draw();
    if(combined){
      if(pending){pending=false;for(const k of ["cdek","ozon"])if(enabled(k))nationwide(k);}
      scheduleArea();return;
    }
    if(pending&&!busy)loadPoints();
  }
  let postalSeq=0;
  async function loadPoints(){
    const seq=++postalSeq;
    const code=search.value.trim();
    if(postal&&code&&!/^[1-9][0-9]{5}$/.test(code)){
      loading.textContent="Введите шестизначный индекс.";return;
    }
    busy=true;
    loading.textContent="Загружаем пункты "+label+"…";
    try{
      const data=await api(path,postal?{op:"directory",...(code?{code}:{lat:+center.lat.toFixed(2),lon:+center.lon.toFixed(2)})}:oz?{op:"directory",method:oz.method}:{op:"points"});
      if(abort.signal.aborted||postal&&seq!==postalSeq)return;
      pending=!!data.loading;
      const rows=Array.isArray(data)?data:data.points;
      loading.textContent=pending?"Справочник Ozon обновляется. Пункты появятся автоматически.":"";
      if(!rows.length&&pending)return;
      if(pending)loading.textContent="Загружено ПВЗ: "+rows.length.toLocaleString("ru-RU")+". Список пополняется.";
      const prev=points.length;
      points=rows.filter(p=>p.cod!==false&&(!pack||(pack.weight>=p.low*1000&&(!p.kg||pack.weight<=p.kg*1000))));
      for(const p of points)p.key=norm([p.city,p.region,p.address,oz?"":p.code,p.metro].join(" "));
      const saved=points.find(p=>p.code===state.code);
      if(!prev&&!geo&&!search.value)search.value=saved?.city||city.value||"";
      if(!prev&&saved&&!geo)center=saved;
      filter(!postal&&!!prev);
      if(saved&&!prev&&!geo)select(saved);
    }catch(e){
      if(postal){
        if(seq===postalSeq&&!abort.signal.aborted){points=[];pending=false;filter();loading.textContent=e.message;}
        return;
      }
      pending=!!oz;
      loading.textContent=oz?e.message+" Повторим автоматически.":"Справочник недоступен. Введите город и адрес пункта вручную ниже.";
    }finally{
      busy=false;
      if(oz&&!postal&&pending&&!abort.signal.aborted&&!panel.hidden)refresh=setTimeout(loadPoints,20000);
    }
  }
  function locate(){
    const seq=++geoSeq;
    geoStatus.textContent="Запрашиваем местоположение…";
    clearTimeout(geoTimer);
    const fail=error=>{
      if(seq!==geoSeq)return;
      geoSeq++;clearTimeout(geoTimer);
      geoStatus.textContent=(error?.code===1?"Доступ к геолокации закрыт.":error?.code===3?"Устройство не ответило вовремя.":"Не удалось определить место.")+(postal?" Введите индекс или переместите карту.":" Введите город и улицу или повторите поиск.");
    };
    geoTimer=setTimeout(()=>fail({code:3}),11000);
    function found(c){
      if(abort.signal.aborted||seq!==geoSeq)return;
      if(!c||!Number.isFinite(c.latitude)||!Number.isFinite(c.longitude))return fail();
      geoSeq++;clearTimeout(geoTimer);
      geoStatus.textContent="Местоположение определено.";
      geo={lat:c.latitude,lon:c.longitude};center=geo;search.value="";z=14;clearTimeout(timer);filter();if(postal)loadPoints();
    }
    function browserLocation(){
      if(seq!==geoSeq||abort.signal.aborted)return;
      try{
        if(!navigator.geolocation)return fail();
        navigator.geolocation.getCurrentPosition(p=>found(p.coords),fail,{timeout:10000,maximumAge:60000});
      }catch{fail();}
    }
    try{
      // The Telegram SDK can finish loading after the signed launch data.
      const app=tg&&(window.Telegram?.WebApp||tg);
      const lm=app?.LocationManager;
      if(!lm||!app.isVersionAtLeast?.("8.0"))return browserLocation();
      lm.init(()=>{
        if(seq!==geoSeq||abort.signal.aborted)return;
        if(!lm.isLocationAvailable)return browserLocation();
        try{lm.getLocation(found);}catch{fail();}
      });
    }catch{browserLocation();}
  }
  function distance(p,c){
    const k=Math.PI/180;
    return 12742*Math.asin(Math.min(1,Math.sqrt(Math.sin((p.lat-c.lat)*k/2)**2+
      Math.cos(c.lat*k)*Math.cos(p.lat*k)*Math.sin((p.lon-c.lon)*k/2)**2)));
  }
  search.oninput=()=>{
    geoSeq++;clearTimeout(geoTimer);
    if(combined){searchCenter=false;areaEpoch++;clearTimeout(postTimer);lastArea="";}
    if(!geo)geoStatus.textContent="";
    clearTimeout(timer);
    if(postal){postalSeq++;chosen=null;card.hidden=true;filter();timer=setTimeout(loadPoints,450);return;}
    timer=setTimeout(()=>filter(),250);};
  search.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();clearTimeout(timer);if(postal)loadPoints();else filter();search.blur();}};
  function filter(refreshing=false){
    if(abort.signal.aborted||!center)return;
    if(!refreshing){chosen=null;card.hidden=true;}
    const words=norm(search.value).split(/\s+/);
    if(combined)return combinedFilter(words);
    const hadResults=results.length;
    results=words[0]?points.filter(p=>(oz&&words.length===1&&String(p.code).toLowerCase().includes(words[0]))||words.every(w=>p.key.includes(w))):points;
    if(results.length&&words[0]&&(!refreshing||!hadResults)){
      const ref=geo||center;
      let best=Infinity;
      for(const p of results){
        const km=distance(p,ref);
        if(km<best){best=km;center=p;}
      }
    }
    map.hidden=false;draw();
  }
  function select(p){
    suggestions?.replaceChildren();chosen=p;center=p;z=Math.max(z,14);draw();
    card.replaceChildren();card.hidden=false;
    part(card,"strong",title(p));
    part(card,"small",[p.code,p.metro,p.hours].filter(Boolean).join(" · "));
    if(combined)part(card,"small",p.service==="cdek"?"Оплата вместе с заказом. Имя и телефон укажете после оплаты.":p.service==="postal"?"До востребования · оплата вместе с заказом":"Оплата вместе с заказом · нужен аккаунт Ozon");
    if((!oz&&d.rates)||(combined&&p.service==="cdek"&&catalog.cdek_available)){
      const rate=part(card,"p","Рассчитываем доставку…");
      const quote=combined?cdekQuote(p.code):api(path,{op:"quote",code:p.code}).then(x=>x.rate);
      quote.catch(()=>null).then(r=>{rate.textContent=r?cdekText(r):"Не удалось рассчитать доставку. Выберите другой пункт или повторите попытку.";});
    }
    btn(card,"Выбрать этот пункт",()=>{
      state.code=p.code;city.value=p.city;address.value=p.address;
      if(oz)oz.select(p);else state.price();
      panel.hidden=true;caption();root.scrollIntoView({block:"start"});
    });
    card.scrollIntoView({block:"nearest"});
  }
  function xy(p){
    const size=256*2**z;
    return [(p.lon+180)/360*size,(1-Math.asinh(Math.tan(p.lat*Math.PI/180))/Math.PI)*size/2];
  }
  function image(key,x,y){
    const img=document.createElement("img");img.alt="";
    fetch("/api/"+path,{method:"POST",signal:abort.signal,headers:{"X-Telegram-Init-Data":tg?.initData||"","Content-Type":"application/json"},
      body:JSON.stringify({op:"tile",z,x,y})}).then(r=>r.ok?r.blob():Promise.reject()).then(blob=>{
      const reader=new FileReader();reader.onload=()=>img.src=reader.result;reader.readAsDataURL(blob);
    }).catch(()=>{
      images.delete(key);
      if(img.isConnected)message.textContent=combined?"Карта загружена не полностью. Введите город и улицу.":"Карта загружена не полностью. Выберите адрес из списка.";
    });
    images.set(key,img);return img;
  }
  function draw(){
    if(abort.signal.aborted||panel.hidden)return;
    if(gesture){remaining=true;return;}
    layer.replaceChildren();list?.replaceChildren();

    const w=map.clientWidth,h=map.clientHeight,[cx,cy]=xy(center),left=cx-w/2,top=cy-h/2;
    const position=(node,x,y)=>{node.style.left=x+"px";node.style.top=y+"px";layer.append(node);};
    for(let x=Math.floor(left/256);x*256<left+w;x++)for(let y=Math.floor(top/256);y*256<top+h;y++){
      if(x<0||y<0||x>=2**z||y>=2**z)continue;
      const key=[z,x,y].join("/");
      position(images.get(key)||image(key,x,y),x*256-left,y*256-top);
    }
    while(images.size>48)images.delete(images.keys().next().value);
    // Keep only the nearest 25, without sorting the nationwide directory on every pan.
    const nearest=[];
    if(list)for(const p of results){
      const km=distance(p,center);
      if(nearest.length===25&&nearest[24].km<=km)continue;
      let i=nearest.length;
      while(i&&nearest[i-1].km>km)i--;
      nearest.splice(i,0,{p,km});
      if(nearest.length>25)nearest.pop();
    }
    message.textContent=results.length?"Найдено "+results.length+" · ближайшие к центру карты в списке":pending||postal?"":"Пункты не найдены. Уточните город или улицу.";
    if(combined&&results.length)message.textContent="";
    if(combined&&!results.length&&!loading.textContent)message.textContent="В этой области пункты не найдены. Проверьте адрес или смените фильтр.";
    if(geo){
      const [x,y]=xy(geo);
      const here=part(layer,"span","");here.className="pvzHere";here.title="Вы здесь";
      position(here,x-left,y-top);
    }
    const marks=[];
    for(let i=chosen?-1:0;i<results.length;i++){
      const p=i<0?chosen:results[i];
      if(Math.abs(p.lon-center.lon)>w*180/(256*2**z)||Math.abs(p.lat-center.lat)>h*180/(256*2**z))continue;
      const [x,y]=xy(p),a=x-left,b=y-top;
      if(a<0||a>w||b<0||b>h||marks.some(([u,v])=>Math.hypot(u-a,v-b)<26))continue;
      const marker=btn(layer,"",()=>select(p));marker.className=p===chosen?"selected":"";
      if(combined){marker.dataset.service=p.service;marker.textContent={cdek:"С",ozon:"O",postal:"П"}[p.service];}
      marker.setAttribute("aria-label",title(p));position(marker,a,b);marks.push([a,b]);
    }
    if(combined){
      const empty=!marks.length&&!loading.textContent&&!chosen;
      wider.hidden=!empty;
      if(empty)message.textContent=search.value.trim()?"Здесь нет пунктов по этому адресу. Уточните улицу или расширьте поиск.":"Пунктов поблизости нет. Сдвиньте карту или расширьте поиск.";
    }
    for(const {p} of nearest){
      const row=btn(list,title(p),()=>select(p));
      if(combined)row.dataset.service=p.service;
      part(row,"small",p.code+(geo?" · "+distance(geo,p).toFixed(1)+" км от вас":""));
    }
    if(list)list.scrollTop=0;
  }
  // During a gesture transform the existing tiles only. Request a new
  // integer zoom level once on release, keeping the focus under the fingers.
  const fingers=new Map();
  let gesture=null,remaining=false;
  layer.style.transformOrigin="0 0";
  function mapPose(){
    const [a,b=a]=fingers.values(),rect=map.getBoundingClientRect();
    return {x:(a.x+b.x)/2-rect.left,y:(a.y+b.y)/2-rect.top,
            span:Math.max(1,Math.hypot(a.x-b.x,a.y-b.y))};
  }
  function applyMap(){
    const {x,y,span}=mapPose(),g=gesture;
    g.focus={x,y};
    g.level=Math.max(5,Math.min(17,g.level0+Math.log2(span/g.span)));
    const factor=2**(g.level-g.z);
    g.dx=x-g.u*factor;g.dy=y-g.v*factor;
    layer.style.transform="translate("+g.dx+"px,"+g.dy+"px) scale("+factor+")";
  }
  function anchorMap(){
    const p=mapPose(),g=gesture,scale=2**(g.level-g.z);
    g.level0=g.level;g.span=p.span;
    g.u=(p.x-g.dx)/scale;g.v=(p.y-g.dy)/scale;g.focus=p;
  }
  map.onpointerdown=e=>{
    if(!center||e.button!==0||fingers.size>=2||e.target.closest(".pvzZoom,a"))return;
    if(!fingers.size){
      const [x,y]=xy(center);
      gesture={x,y,z,level:z,dx:0,dy:0,w:map.clientWidth,h:map.clientHeight,
        marker:e.target.closest(".pvzLayer button"),firstX:e.clientX,firstY:e.clientY};
    }
    fingers.set(e.pointerId,{x:e.clientX,y:e.clientY});
    if(fingers.size===2)gesture.pinched=true;
    map.setPointerCapture(e.pointerId);anchorMap();
  };
  map.onpointermove=e=>{
    if(!fingers.has(e.pointerId))return;
    if(gesture.anchorPending){gesture.anchorPending=false;anchorMap();}
    fingers.set(e.pointerId,{x:e.clientX,y:e.clientY});
    if(!gesture.pinched&&!gesture.moved&&Math.hypot(e.clientX-gesture.firstX,e.clientY-gesture.firstY)<4)return;
    gesture.moved=true;applyMap();
  };
  map.onpointerup=map.onpointercancel=map.onlostpointercapture=e=>{
    if(!fingers.delete(e.pointerId))return;
    const g=gesture;
    if(e.type!=="pointerup")g.cancelled=true;
    if(fingers.size){g.anchorPending=true;return;}
    gesture=null;layer.style.transform="";
    if(g.cancelled||!g.moved){
      if(!g.cancelled&&!g.pinched&&g.marker?.isConnected)g.marker.click();
      if(remaining){remaining=false;draw();}
      return;
    }
    remaining=false;
    const level=Math.round(g.level),factor=2**(level-g.z),size=256*2**g.z;
    const x=g.x+g.u-g.w/2-(g.focus.x-g.w/2)/factor;
    const y=g.y+g.v-g.h/2-(g.focus.y-g.h/2)/factor;
    center={lon:Math.max(-180,Math.min(180,x/size*360-180)),
      lat:Math.max(-85,Math.min(85,Math.atan(Math.sinh(Math.PI*(1-2*y/size)))*180/Math.PI))};
    z=level;
    if(combined){
      if(search.value){search.value="";searchCenter=false;}
      clearTimeout(timer);filter();scheduleArea();
    }else draw();
  };
  window.addEventListener("resize",()=>{if(center)draw();},{signal:abort.signal});
  return state;
}
