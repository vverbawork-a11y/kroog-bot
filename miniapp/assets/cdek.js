"use strict";
function setupParcel(order){
  const editor=$("parcelEditor"),form=$("parcelForm"),note=form.querySelector("small");
  editor.hidden=false;editor.open=false;form.reset();note.textContent="";
  $("parcelTemplate").hidden=order.quantity!==1;
  const boxes=order.boxes||[];
  $("boxPlan").textContent=boxes.length?"Оценка для коробок 33 × 33 × 3 см · "+
    (boxes.length>1?(boxes.length-1)+" × 1100 г + ":"")+boxes.at(-1).weight+" г"+
    (boxes.length>1?". Авторасчёт нескольких мест пока выключен. Для отправки одной коробкой введите её фактические размеры.":". Уточните вес на весах."):"";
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
  const oz=d.ozon;
  const root=oz?$("ozMap"):$("pvzPicker"),city=oz?{}:$("deliveryCity"),address=oz?{}:$("deliveryPickup");
  const label=oz?"Ozon":"СДЭК";
  const title=p=>p.city?p.city+", "+p.address:p.address;
  const path=oz?"ozon/setup":"delivery/"+id+"/cdek",abort=new AbortController();
  const state={code:d.fields?.pvz,close(){
    abort.abort();root.replaceChildren();city.oninput=address.oninput=null;
  }};
  root.replaceChildren();
  if(d.readonly)return state;
  function btn(parent,text,action){
    const b=part(parent,"button",text);b.type="button";b.onclick=action;return b;
  }
  const toggle=btn(root,"",open),panel=part(root,"div","");
  toggle.className="openMap";panel.hidden=true;
  const caption=()=>toggle.textContent=state.code?"Изменить пункт · "+state.code:"Выбрать пункт "+label+" на карте";
  caption();
  city.oninput=address.oninput=()=>{state.code=null;caption();};
  const search=part(panel,"input","");search.placeholder="Город, улица, метро или код";search.type="search";
  search.setAttribute("aria-label",search.placeholder);
  const near=btn(panel,"Найти рядом со мной",locate);
  const message=part(panel,"small","");message.role="status";
  const map=part(panel,"div","");map.className="pvzMap";map.hidden=true;
  const layer=part(map,"div","");layer.className="pvzLayer";
  const credit=part(map,"a","© OpenStreetMap contributors");
  credit.href="https://www.openstreetmap.org/copyright";credit.target="_blank";credit.rel="noopener noreferrer";
  const zoom=part(map,"div","");zoom.className="pvzZoom";
  for(const n of [1,-1])btn(zoom,n>0?"+":"−",()=>{z=Math.max(5,Math.min(17,z+n));draw();});
  const card=part(panel,"div","");card.className="pvzCard";card.hidden=true;
  const list=part(panel,"div","");list.className="pvzList";
  const fallback=part(panel,"a","Открыть справочник СДЭК ↗");
  fallback.href="https://www.cdek.ru/ru/offices/";fallback.target="_blank";fallback.rel="noopener noreferrer";
  if(oz){fallback.remove();search.placeholder="Город, улица или ID пункта";search.setAttribute("aria-label",search.placeholder);}
  const norm=s=>s.toLowerCase().replaceAll("ё","е").replace(/[,.-]/g," ").trim();
  let points=[],results=[],center,z=13,chosen,geo,drag,timer;
  const pack=d.parcel,images=new Map();
  async function open(){
    panel.hidden=!panel.hidden;
    if(panel.hidden){caption();return;}
    toggle.textContent="Свернуть карту";
    if(points.length){draw();return;}
    toggle.disabled=near.disabled=true;
    message.textContent="Загружаем пункты "+label+"…";
    try{
      const data=await api(path,oz?{op:"directory",method:oz.method}:{op:"points"});
      if(abort.signal.aborted)return;
      points=data.filter(p=>!pack||(pack.weight>=p.low*1000&&(!p.kg||pack.weight<=p.kg*1000)));
      for(const p of points)p.key=norm([p.city,p.region,p.address,p.code,p.metro].join(" "));
      if(!points.length)throw Error();
      const saved=points.find(p=>p.code===state.code);
      if(!search.value)search.value=saved?.city||city.value||"";
      center=saved||{lat:55.752,lon:37.62};
      map.hidden=false;filter();
      if(saved)select(saved);
    }catch(e){message.textContent=oz?e.message:"Справочник недоступен. Введите город и адрес пункта вручную ниже.";}
    finally{toggle.disabled=near.disabled=false;}
  }
  function locate(){
    message.textContent="Запрашиваем местоположение…";
    const fail=()=>{message.textContent="Не удалось определить место. Введите город или улицу.";};
    function found(c){
      if(abort.signal.aborted)return;
      if(!c||!Number.isFinite(c.latitude)||!Number.isFinite(c.longitude))return fail();
      geo={lat:c.latitude,lon:c.longitude};search.value="";z=14;filter();
    }
    try{
      const lm=tg?.LocationManager;
      if(lm&&tg.isVersionAtLeast?.("8.0"))lm.init(()=>lm.isLocationAvailable?lm.getLocation(found):fail());
      else if(navigator.geolocation)navigator.geolocation.getCurrentPosition(p=>found(p.coords),fail,{timeout:10000});
      else fail();
    }catch{fail();}
  }
  function distance(p,c){
    const k=Math.PI/180;
    return 12742*Math.asin(Math.min(1,Math.sqrt(Math.sin((p.lat-c.lat)*k/2)**2+
      Math.cos(c.lat*k)*Math.cos(p.lat*k)*Math.sin((p.lon-c.lon)*k/2)**2)));
  }
  search.oninput=()=>{clearTimeout(timer);timer=setTimeout(filter,250);};
  search.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();clearTimeout(timer);filter();search.blur();}};
  function filter(){
    if(!points.length||abort.signal.aborted)return;
    chosen=null;card.hidden=true;
    const words=norm(search.value).split(/\s+/);
    results=points.filter(p=>words.every(w=>p.key.includes(w)));
    if(results.length){
      const ref=geo||center;
      for(const p of results)p.dist=distance(p,ref);
      results.sort((a,b)=>a.dist-b.dist);
      center=results[0];
    }
    map.hidden=!results.length;draw();
  }
  function select(p){
    chosen=p;center=p;z=Math.max(z,14);draw();
    card.replaceChildren();card.hidden=false;
    part(card,"strong",title(p));
    part(card,"small",[p.code,p.metro,p.hours].filter(Boolean).join(" · "));
    if(!oz){
    const rate=part(card,"p","Стоимость уточнит мастерская. Доставка оплачивается при получении.");
    if(d.rates&&pack)api(path,{op:"quote",code:p.code}).then(({rate:r})=>{
      if(r)rate.textContent="Ориентировочно "+money(r.cost)+" · "+r.name+". Оплата при получении.";
    }).catch(()=>{});
    }
    btn(card,"Выбрать этот пункт",()=>{
      state.code=p.code;city.value=p.city;address.value=p.address;
      if(oz)oz.select(p);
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
      if(img.isConnected)message.textContent="Карта загружена не полностью. Выберите адрес из списка.";
    });
    images.set(key,img);return img;
  }
  function draw(){
    if(abort.signal.aborted||panel.hidden)return;
    layer.replaceChildren();list.replaceChildren();
    if(!results.length){message.textContent="Пункты не найдены. Уточните город или введите адрес вручную.";return;}
    const w=map.clientWidth,h=map.clientHeight,[cx,cy]=xy(center),left=cx-w/2,top=cy-h/2;
    const position=(node,x,y)=>{node.style.left=x+"px";node.style.top=y+"px";layer.append(node);};
    for(let x=Math.floor(left/256);x*256<left+w;x++)for(let y=Math.floor(top/256);y*256<top+h;y++){
      if(x<0||y<0||x>=2**z||y>=2**z)continue;
      const key=[z,x,y].join("/");
      position(images.get(key)||image(key,x,y),x*256-left,y*256-top);
    }
    while(images.size>48)images.delete(images.keys().next().value);
    for(const p of results)p.dist=distance(p,center);
    results.sort((a,b)=>a.dist-b.dist);
    message.textContent="Найдено "+results.length+" · ближайшие к центру карты в списке";
    const marks=[];
    for(const p of results){
      if(Math.abs(p.lon-center.lon)>w*180/(256*2**z)||Math.abs(p.lat-center.lat)>h*180/(256*2**z))continue;
      const [x,y]=xy(p),a=x-left,b=y-top;
      if(a<0||a>w||b<0||b>h||marks.some(([u,v])=>Math.hypot(u-a,v-b)<26))continue;
      const marker=btn(layer,"",()=>select(p));marker.className=p===chosen?"selected":"";
      marker.setAttribute("aria-label",title(p));position(marker,a,b);marks.push([a,b]);
    }
    for(const p of results.slice(0,25)){
      const row=btn(list,title(p),()=>select(p));
      part(row,"small",p.code+(geo?" · "+distance(geo,p).toFixed(1)+" км от вас":""));
    }
    list.scrollTop=0;
  }
  map.onpointerdown=e=>{
    if(e.target.closest("button,a")||drag)return;
    map.setPointerCapture(e.pointerId);drag=e;
  };
  map.onpointermove=e=>{
    if(drag?.pointerId===e.pointerId)layer.style.transform="translate("+(e.clientX-drag.clientX)+"px,"+(e.clientY-drag.clientY)+"px)";
  };
  map.onpointerup=map.onpointercancel=e=>{
    if(drag?.pointerId!==e.pointerId)return;
    const [x,y]=xy(center),size=256*2**z;
    center={lon:Math.max(-180,Math.min(180,(x+drag.clientX-e.clientX)/size*360-180)),
      lat:Math.max(-85,Math.min(85,Math.atan(Math.sinh(Math.PI*(1-2*(y+drag.clientY-e.clientY)/size)))*180/Math.PI))};
    drag=null;layer.style.transform="";draw();
  };
  window.addEventListener("resize",()=>{if(results.length)draw();},{signal:abort.signal});
  return state;
}
