"use strict";
const $ = id => document.getElementById(id);
// Only forward the signed launch string to our own API. The server verifies it.
const website=document.body.dataset.website==="true";
const launchData=!website && new URLSearchParams(location.hash.slice(1)).get("tgWebAppData");
let tg=website ? null : window.Telegram?.WebApp;
if(!tg?.initData && launchData)tg={initData:launchData};
function orderCode(id){
  let n=Number(id),code="";
  do{code=String.fromCharCode(65+n%26)+code;n=Math.floor(n/26);}while(n>0||code.length<4);
  return "K-"+code;
}
const orderTag = o => o.completed_no?"№"+o.completed_no:orderCode(o.id);
const money = n => n.toLocaleString("ru-RU") + " ₽";
const panels = ["shop","finance","inventory","about","receipt","inquiry","works","faq","delivery","deliveryReceipt","review","profile"];
let catalog, color, requestId, busy = false, choosing = true;
let interestColor = null, interestRequestId = null;
let activePromo = null, promoEpoch = 0, autoPromo = true;
let picker,builder,loadingStudio,preparing=false;
const builderPath=document.currentScript.src.replace("/shop.js","/builder.js");
function studioModule(){
  return loadingStudio ||= import(builderPath).catch(error=>{loadingStudio=null;throw error;});
}
// Scroll positions are scoped to this open order, never persisted with personal data.
const shopScroll={catalog:0,builder:0,checkout:0,extra:0};
let catalogAnchor;
function shopView(){
  return picking==="main"?"catalog":picking?"extra":choosing?"catalog":$("checkoutStep").hidden?"builder":"checkout";
}
function rememberView(){
  if(document.body.dataset.panel==="shop")shopScroll[shopView()]=window.scrollY;
}
function restoreView(view=shopView()){
  if(document.body.dataset.panel==="shop"&&view===shopView())window.scrollTo(0,shopScroll[view]);
}
function syncBuilder(){
  const inShop=document.body.dataset.panel==="shop";
  const show=inShop&&!$("form").hidden&&!$("builderStep").hidden;
  document.body.toggleAttribute("data-catalog",inShop&&!$("colors").hidden);
  if(!$("sitePromoText").textContent.trim()||$("colors").hidden)$("sitePromo").hidden=true;
  else $("sitePromo").hidden=false;
  if(show)document.body.dataset.building="1";
  else if(document.body.dataset.building){delete document.body.dataset.building;builder?.pause();}
  window.startBackground?.();
}
function display(panel) {
  if(panel!=="shop")rememberView();
  delete $("receipt").dataset.manager;
  $("otherActions").open=false;$("otherActions").hidden=true;$("parcelEditor").open=false;
  if(panel!=="shop")orderGuide.stop();
  if(panel!=="inventory"){$("checkoutSettings").open=false;clearDeviceCode();$("npdManager").open=false;$("backupManager").open=false;$("cdekManager").open=false;$("fundingSettings").open=false;resetSeller();}
  picker?.close();picker=null;$("parcelEditor").hidden=true;
  $("markMade").hidden=$("deferPayment").hidden=$("changeHold").hidden=true;
  $("manualHint").hidden=$("rkHint").hidden=$("ykSberPay").hidden=$("rkIssue").hidden=true;$("removeOrder").hidden=true; $("sberPaid").hidden=$("markPaid").hidden=true; $("orderActions").hidden=true; $("privacyActions").hidden=true; $("privacyActions").open=false; $("cancelOrder").hidden=true; $("back").hidden=false;
  $("advance").hidden=true;$("togglePickup").hidden=true;$("markComplete").hidden=true;$("privacyHold").hidden=true;$("erasePersonal").hidden=true;
  $("cdekActions").replaceChildren();$("deliveryRate").textContent="";
  $("ordersBack").hidden=true;$("requestDelivery").hidden=true;$("deliveryManager").hidden=true;$("deliverySummary").textContent="";$("deliveryForm").reset();$("deliverySaved").textContent="";$("deliveryConsentError").hidden=true;$("deliveryConsent").removeAttribute("aria-invalid");
  if(panel!=="finance")$("finReport").replaceChildren();
  document.body.dataset.panel=panel;syncBuilder();
  for (const name of panels) $(name).hidden = name !== panel;
  for (const [id,name] of [["shopNav","shop"],["aboutNav","about"],["worksNav","works"],["faqNav","faq"],["stockNav","inventory"]]) {
    $(id).setAttribute("aria-current",String(name === panel));
  }
  $("status").textContent = "";
  if(panel==="shop")restoreView();else window.scrollTo(0,0);
}
async function api(path,data,extraHeaders={}) {
  const isForm = data instanceof FormData;
  const binary = data instanceof Blob;
  const headers = {...extraHeaders,"X-Telegram-Init-Data":tg?.initData || ""};
  if (data && !isForm) headers["Content-Type"] = binary ? "application/octet-stream" : "application/json";
  const controller = new AbortController();
  const timer = setTimeout(()=>controller.abort(), isForm || binary ? 180000 : 20000);
  try {
    const response = await fetch("/api/"+path,{method:data ? "POST":"GET",
      headers, body:data ? (isForm || binary ? data : JSON.stringify(data)):undefined,cache:"no-store",signal:controller.signal});
    if (!response.ok) {
      let message=response.status >= 500 ? "Сервер временно недоступен. Попробуйте ещё раз." : (await response.text()).slice(0,240);
      if(path==="email/send"&&response.status===503)message="Не удалось отправить письмо с кодом. Попробуйте позже или оформите заказ в Mini App через Telegram.";
      if(response.status===413&&!/[МГ]Б/.test(message))message="Сервер не принял загрузку. Повторите отправку, макеты сохранены в форме.";
      if(response.status===507)message="На сервере недостаточно места. Файлы остались в форме, попробуйте позже.";
      const error=new Error(message);
      error.status=response.status;
      if(path==="npd")error.smsUnavailable=response.headers.get("X-Kroog-SMS")==="unavailable";
      if(response.status===429||path==="npd")error.retryAfter=Number(response.headers.get("Retry-After"));
      throw error;
    }
    return await response.json();
  } catch(e) {
    if(e.name==="AbortError" || e instanceof TypeError) throw new Error("Не удалось получить ответ сервера. Проверьте соединение и повторите попытку.");
    throw e;
  } finally {clearTimeout(timer);}
}
// Legal documents stay inside the app; form state is not reset.
const legalDialog=$("legalDialog"), legalFrame=$("legalFrame");
document.addEventListener("click",event=>{
  const link=event.target.closest('a[href="/offer"],a[href="/privacy"],a[href^="/assets/consent.html"]');
  if(!link)return;
  event.preventDefault();
  legalFrame.src=link.getAttribute("href");
  if(typeof legalDialog.showModal==="function") legalDialog.showModal();
  else legalDialog.setAttribute("open","");
});
$("legalClose").onclick=()=>{if(typeof legalDialog.close==="function")legalDialog.close();else legalDialog.removeAttribute("open");legalFrame.src="about:blank";};
legalDialog.addEventListener("close",()=>{legalFrame.src="about:blank";});
for(const id of ["orderConsent","inquiryConsent","deliveryConsent"]){
  const input=$(id), error=$(id+"Error");
  const block=input.closest(".consent-block");
  const clear=()=>{error.hidden=true;input.removeAttribute("aria-invalid");block.classList.remove("needs-consent");};
  input.addEventListener("invalid",event=>{
    event.preventDefault();
    error.hidden=false;input.setAttribute("aria-invalid","true");
    block.classList.remove("needs-consent");void block.offsetWidth;block.classList.add("needs-consent");
    input.focus({preventScroll:true});
    block.scrollIntoView({block:"center",behavior:window.matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"});
  });
  input.addEventListener("change",clear);
  input.form.addEventListener("reset",clear);
}
function button(text,action) {
  const b = document.createElement("button");
  b.type = "button"; b.textContent = text; b.onclick = action;
  return b;
}
let extras=[], picking=false, policyTimer, policyEpoch=0, lastQuote=null;
function lines(){
  return [{color:color.id,quantity:$("qty").valueAsNumber},...extras.map(x=>({...x}))];
}
function colourLabel(c){return c.name+" · "+money(c.price)+" за шт. · в наличии "+c.stock;}
function drawExtras(){
  builder?.availability();
  $("firstLabel").textContent=extras.length?colourLabel(color):"Тираж · до "+color.stock+" шт.";

  $("firstColor").classList.toggle("single",!extras.length);
  $("extraColors").replaceChildren();
  for(const line of extras){
    const c=catalog.colors.find(x=>x.id===line.color);
    const row=document.createElement("div");row.className="mixRow";
    const name=document.createElement("strong");name.textContent=colourLabel(c);
    const counter=document.createElement("div");counter.className="counter";
    const input=document.createElement("input");
    Object.assign(input,{type:"number",inputMode:"numeric",min:1,max:c.stock,step:1,required:true,value:line.quantity});
    input.setAttribute("aria-label","Количество · "+c.name);
    input.oninput=()=>{line.quantity=input.valueAsNumber;};
    const step=delta=>{delta>0?input.stepUp():input.stepDown();input.dispatchEvent(new Event("input",{bubbles:true}));};
    counter.append(button("−",()=>step(-1)),input,button("+",()=>step(1)));
    const remove=button("Убрать",()=>{extras=extras.filter(x=>x!==line);requestId=null;drawExtras();prices();builder?.saveSoon();});
    row.append(name,counter,mixActions(line,remove));$("extraColors").append(row);
  }
  $("addColor").hidden=!catalog.colors.some(c=>c.stock>0&&c.id!==color.id&&!extras.some(x=>x.color===c.id));
  $("removeFirst").parentElement.hidden=!extras.length;
}
// An open picker either appends a copy or replaces exactly one existing colour.
// Keep the editor mounted so audio, artwork and the individual quantities survive.
function mixActions(line,remove){
  const actions=document.createElement("span");
  actions.className="mix-actions";
  const edit=button("Изменить цвет",()=>pickColor(line));
  edit.className="replace-stock";
  actions.append(edit,remove);
  return actions;
}
function pickColor(target){
  if(preparing||resuming||busy||picking)return;
  rememberView();
  orderGuide.stop();
  picking=target;
  const main=target==="main",selected=main?color.id:target==="add"?null:target.color;
  $("returnMix").hidden=false;$("form").hidden=true;$("colors").hidden=false;
  const used=new Set(lines().map(item=>item.color));
  for(const b of $("colors").children){
    const id=Number(b.dataset.id);
    b.hidden=(used.has(id)&&id!==selected)||(!main&&!catalog.colors.some(x=>x.id===id&&x.stock>0));
    b.setAttribute("aria-pressed",String(id===selected));
  }
  syncBuilder();
  if(!main)shopScroll.extra=0;
  restoreView();
  const tile=$("colors").querySelector('[aria-pressed="true"]');
  (tile||$("returnMix")).focus({preventScroll:true});
  if(tile&&main&&catalogAnchor?.id===selected){
    // The compact return link takes less room than the catalogue heading.
    // Anchor the actual photo, even if other items in the batch are hidden.
    window.scrollBy(0,tile.getBoundingClientRect().top-catalogAnchor.top);
  }else if(tile){
    const rect=tile.getBoundingClientRect();
    if(rect.top<0||rect.bottom>innerHeight)tile.scrollIntoView({block:"center"});
  }
}
function stopPick(){
  picking=false;$("returnMix").hidden=true;
  for(const b of $("colors").children){
    b.hidden=false;
    b.setAttribute("aria-pressed",String(Number(b.dataset.id)===color?.id));
  }
}
function focusPicker(target){
  const trigger=target==="main"?$("backToColors"):target==="add"?$("addColor"):
    $("extraColors").children[extras.indexOf(target)]?.querySelector(".replace-stock");
  (trigger&&!trigger.hidden?trigger:$("backToColors")).focus({preventScroll:true});
}
$("backToColors").onclick=()=>pickColor("main");
$("addColor").onclick=()=>pickColor("add");
$("returnMix").onclick=()=>{
  const target=picking;
  if(target==="main")catalogAnchor=null;
  rememberView();stopPick();$("colors").hidden=true;$("form").hidden=false;
  syncBuilder();prices();restoreView();focusPicker(target);
};
const removeFirst=button("Убрать",()=>{
  const next=extras.shift();$("qty").value=next.quantity;
  choose(catalog.colors.find(c=>c.id===next.color),true);
});
removeFirst.id="removeFirst";$("firstColor").append(mixActions("main",removeFirst));
function conditions(q){
  return q.reserved ? "Резерв на "+q.reserve_hours+(q.reserve_hours===6?" часов.":" часа.") :
    "Без резерва. Заготовки остаются в продаже до подтверждения оплаты. Срок заявки — 24 часа.";
}
let ozSelection, buyerMap, buyerRate, buyerEpoch=0;
const usingOzon=()=>$("shippingMode").value==="ozon";
const usingPost=()=>$("shippingMode").value==="postal";
const usingPickup=()=>$("shippingMode").value==="pickup";
const needsRecipient=()=>usingOzon()||usingPost();
const carrierName=o=>o.carrier==="cdek"?"СДЭК":o.carrier==="postal"?"Почта России":"Ozon";
function invalidateRate(){
  buyerEpoch++;buyerRate=null;
  $("buyerRate").textContent="";
  if(lastQuote)$("total").textContent=money(lastQuote.total);
}
let cdekTimer, cdekSequence=0, lastCdek;
function cdekText(r){
  const days=r.days?.length===2?[...new Set(r.days)].join("–")+" раб. дн.":"";
  return [money(r.cost)+(r.goods==null?" при получении":""),days].filter(Boolean).join(" · ");
}
function cdekQuote(code){
  const payload={...orderPayload(),op:"quote",code},key=JSON.stringify(payload);
  if(lastCdek?.key===key&&Date.now()-lastCdek.time<60000)return lastCdek.promise;
  const promise=api("cdek/buyer",payload).then(x=>x.rate).catch(()=>null);
  lastCdek={key,time:Date.now(),promise};
  return promise;
}
function estimateCdek(){
  const output=$("cdekEstimate"),epoch=++cdekSequence;
  clearTimeout(cdekTimer);
  output.textContent="";
  if(needsRecipient()||!ozSelection||!catalog?.cdek_available||!color)return;
  const code=ozSelection.code;
  output.textContent="Рассчитываем доставку…";
  cdekTimer=setTimeout(async()=>{
    const r=await cdekQuote(code);
    if(epoch!==cdekSequence)return;
    if(!r?.token){
      lastCdek=null;
      output.textContent="Не удалось рассчитать СДЭК. Выберите пункт повторно или смените службу.";
      return;
    }
    buyerRate=r;
    output.textContent="Доставка СДЭК · "+cdekText(r);
    $("total").textContent=money((r.goods+r.fee)/100);
  },220);
}
function cdekActions(o,d){
  const root=$("cdekActions");
  root.replaceChildren();
  if(!o.cs&&o.stage!=="production")return;
  const box=part(root,"div",""),note=part(root,"p","");
  note.setAttribute("role","status");
  const path="orders/"+o.id+"/cdek",post=(op,fields={})=>api(path,{...fields,op});
  const alive=()=>root.contains(box);
  function action(parent,title,run,primary=false){
    const b=button(title,async()=>{
      if(box.dataset.busy)return;
      box.dataset.busy="1";
      box.querySelectorAll("button,input,select").forEach(x=>x.disabled=true);
      note.textContent="Загружаем…";
      try{await run();if(note.textContent==="Загружаем…")note.textContent="";}
      catch(e){note.textContent=e.message;}
      finally{
        delete box.dataset.busy;
        box.querySelectorAll("button,input,select").forEach(x=>x.disabled=false);
      }
    });
    if(primary)b.className="action";
    parent.append(b);
    return b;
  }
  async function reload(result){
    if(!alive())return;
    await detail(o.id);
    if(result.note)$("status").textContent=result.note;
  }
  if(o.cs){
    const s=o.cs,n=s.track;
    const states={CREATED:"Накладная создана",PENDING:"Ожидаем номер",RECEIVED_AT_SHIPMENT_WAREHOUSE:"Принято СДЭК",DELIVERED:"Вручено",ACCEPTED_AT_PICK_UP_POINT:"В пункте выдачи",DELIVERY_FAILURE:"Не вручено",RETURNED:"Возврат"};
    part(box,"strong",n?"СДЭК · "+n:"СДЭК · "+s.im);
    part(box,"p",[states[s.status]||s.status,"Сдача · "+s.origin,"Мест · "+s.places].join(" · "));
    part(box,"p",o.deferred?"Доставка за счёт мастерской · при выдаче 0 ₽":o.cdek_fee?"Доставка оплачена · при выдаче 0 ₽":"К получению за доставку "+money(s.fee/100)+" · комиссия ≈ "+money(s.commission/100));
    if(!n)part(box,"p","Если ответ задержался, обновите статус. Повторно создавать накладную не нужно.");
    if(n&&o.stage==="production")part(box,"p","После сдачи отметьте «Отправлен». Трек-номер появится в уведомлении, если покупатель их включил.");
    const controls=part(box,"div","");
    controls.className="journal-actions";
    if(!o.completed_at)action(controls,"Обновить статус",async()=>reload(await post("refresh")));
    if(!n)return;
    const output=part(box,"div","");
    async function download(op,fit){
      output.replaceChildren();
      const {pdf}=await post(op,{number:n});
      const blob=fit?await (await import("/assets/labels.js?v=123")).makeLabels([{kind:"ship",carrier:"cdek",number:n,pdf,places:s.places}]):
        new Blob([Uint8Array.from(atob(pdf),c=>c.charCodeAt(0))],{type:"application/pdf"});
      if(!alive())return;
      const link=part(output,"a","Скачать PDF ещё раз");
      link.href=URL.createObjectURL(blob);
      link.download="KROOG_CDEK_"+n+"_"+(fit?"100x150":op)+".pdf";
      link.click();
      setTimeout(()=>{URL.revokeObjectURL(link.href);link.remove();},120000);
    }
    action(controls,"Ярлык 100 × 150",()=>download("barcode",true));
    action(controls,"Накладная PDF",()=>download("invoice",false));
    action(controls,"Оригинал ярлыка",()=>download("barcode",false));
    return;
  }
  if(!catalog.cdek_available){
    part(box,"p","Для оформления накладных подключите СДЭК в настройках.");
    return;
  }
  if(!d.fields?.pvz){
    if(d.fields)part(box,"p","Адрес введён вручную. Для накладной нужен пункт, выбранный получателем на карте.");
    return;
  }
  const main=action(box,"Подготовить накладную",async()=>{
    const {saved,points}=await post("origins");
    if(!points.length)throw Error("Пункты приёма временно недоступны. Повторите позже.");
    main.remove();
    const label=part(box,"label","Куда сдаёшь · Москва");
    label.className="contact";
    const field=part(label,"input","");
    field.type="search";field.placeholder="Улица или код пункта";field.autocomplete="off";
    const options=part(box,"div",""),result=part(box,"div","");
    options.className="cdek-options";
    let selected;
    function select(p){
      selected=p;
      field.value=p.address+" · "+p.code;
      options.replaceChildren();result.replaceChildren();
      action(result,"Рассчитать доставку",async()=>{
        const r=await post("preview",{origin:p.code});
        if(selected!==p)return;
        result.replaceChildren();
        part(result,"p",r.sender+" → "+d.fields.city+", "+r.destination);
        part(result,"p",r.boxes.map((b,i)=>"№ "+(i+1)+" · "+b.weight+" г · "+[b.length,b.width,b.height].join(" × ")+" см").join("\n")).style.whiteSpace="pre-line";
        part(result,"p",r.rate.name+" · тариф "+money(r.rate.cost)+(r.prepaid?"":" · комиссия 5% ≈ "+money(r.commission/100)));
        part(result,"p",(o.deferred?"Оплата отложена":"Товар оплачен")+" · объявленная стоимость "+money(r.goods));
        part(result,"strong",o.deferred?"Мастерская платит за доставку · при выдаче 0 ₽":r.prepaid?"Доставка оплачена · "+money(r.prepaid/100)+" · при выдаче 0 ₽":"При получении только доставка · "+money(r.fee/100));
        if(!r.agreed)part(result,"p","Сумма ещё не подтверждена покупателем. Согласуйте её до создания накладной.");
        else if((r.prepaid||r.fee)!==r.rate.fee)part(result,"p","Тариф изменился. Для покупателя сохранена подтверждённая сумма.");
        action(result,"Создать накладную СДЭК",async()=>{
          if(!confirm((r.agreed?"":"Сумма согласована с получателем? " )+"Создать накладную и передать данные в СДЭК? При выдаче — "+money(r.fee/100)+" за доставку."))return;
          try{await reload(await post("create",{token:r.token}));}
          catch(e){await reload({note:e.message});}
        },true);
      });
    }
    function search(){
      selected=null;result.replaceChildren();options.replaceChildren();
      const words=field.value.toLowerCase().trim().split(/\s+/);
      for(const p of points.filter(p=>words.every(w=>(p.address+" "+p.code).toLowerCase().includes(w))).slice(0,6)){
        options.append(button(p.address+" · "+p.code,()=>select(p)));
      }
      if(!options.childElementCount)part(options,"p","Нет совпадений. Попробуйте код пункта.");
    }
    field.oninput=search;
    field.onfocus=()=>field.select();
    const previous=points.find(p=>p.code===saved);
    if(previous)select(previous);else search();
  },true);
}

function acknowledge(node){
  node.classList.remove("acknowledged");
  requestAnimationFrame(()=>node.classList.add("acknowledged"));
}
// A shortcut to the next requirement. The server still validates every order.
function checkoutProblem(){
  if(website&&!catalog?.email_verified)return ["Войдите по почте","orderLogin"];
  if(!$("contact").validity.valid)return [website?"Проверьте адрес почты":"Укажите Telegram в формате @username","contact"];
  if(!$("extraContact").validity.valid)return [website?"Проверьте Telegram или телефон":"Проверьте почту или телефон","extraContact"];
  if(usingPickup()&&!$("pickupPayment").hidden&&!$("pickupCash").checked&&!$("pickupOnline").checked)
    return ["Выберите способ оплаты","pickupCash"];
  if(!usingPickup()){
    if(!ozSelection)return ["Выберите пункт выдачи или самовывоз","buyerMap"];
    if(needsRecipient()){
      if(!$("buyerName").value.trim())return ["Укажите имя получателя","buyerName"];
      if(!$("buyerPhone").value.trim())return ["Укажите телефон получателя","buyerPhone"];
      if(!$("buyerPermit").checked)return ["Проверьте согласие на передачу данных","buyerPermit"];
      if(!buyerRate?.token)return [$("buyerCalc").disabled?"Рассчитываем доставку…":"Рассчитайте доставку","buyerCalc"];
    }else if(!buyerRate?.token){
      return [$("cdekEstimate").textContent.startsWith("Рассчитываем")?"Рассчитываем доставку…":"Выберите пункт СДЭК повторно","buyerMap"];
    }
  }
  if(!$("orderConsent").checked)return ["Прочитайте условия и отметьте согласие","orderConsent"];
}
function refreshCheckout(){
  const fix=$("checkoutFix"),issue=!busy&&!$("checkoutStep").hidden&&checkoutProblem();
  fix.hidden=!issue;
  fix.toggleAttribute("data-consent",issue?.[1]==="orderConsent");
  fix.textContent=issue?issue[0]:"";
}
if("IntersectionObserver" in window){
  new IntersectionObserver(([entry])=>{
    $("checkoutStep").toggleAttribute("data-consent-visible",entry.isIntersecting);
  },{rootMargin:"0px 0px -70px 0px"}).observe($("orderConsent").parentElement);
}
function goToProblem(){
  const issue=checkoutProblem();
  if(!issue||busy)return false;
  let target=$(issue[1]);
  if(target===$("orderLogin")){openMail();return true}
  if(target===$("buyerMap")){
    const toggle=target.querySelector(".openMap"),panel=toggle?.nextElementSibling;
    // Keep both methods visible unless the customer needs to retry a delivery quote.
    const showMap=Boolean(ozSelection);
    if(panel&&(!panel.hidden)!==showMap)toggle.click();
    target=toggle||$("clearPoint");
  }
  target.scrollIntoView({block:"center",behavior:"instant"});
  target.focus({preventScroll:true});
  if(target===$("orderConsent"))target.reportValidity();
  return true;
}
$("checkoutFix").onclick=goToProblem;
$("submit").addEventListener("click",e=>{
  if(!busy&&goToProblem())e.preventDefault();
});
$("form").addEventListener("input",()=>{
 if(!busy&&!$("checkoutStep").hidden)queueMicrotask(refreshCheckout);
},true);
const watchCheckout=new MutationObserver(refreshCheckout);
for(const id of ["buyerAddress","buyerRate","cdekEstimate","buyerCalc","orderLogin","checkoutStep"]){
 watchCheckout.observe($(id),{attributes:true,attributeFilter:["disabled","hidden"],childList:true,characterData:true,subtree:id!=="checkoutStep"});
}
const pickupPaymentName=choice=>choice==="online"?"Онлайн по ссылке":choice==="cash"?"Наличными":"";
function showPickupPayment(){
  const group=$("pickupPayment"),online=$("pickupOnline"),cash=$("pickupCash");
  group.disabled=group.hidden=!usingPickup()||lastQuote?.total===0;
  if(group.hidden)return;
  const noReserve=lastQuote?.reserved===false;
  online.disabled=!catalog?.online_payment||noReserve;
  if(!online.checked&&!cash.checked){
    if(online.disabled)cash.checked=true;else online.checked=true;
  }
  if(online.disabled)online.checked=false;
  $("pickupPaymentHint").textContent=noReserve?"Для оплаты онлайн нужен резерв.":
    !catalog?.online_payment?"Онлайн-оплата временно недоступна.":
    online.checked?"После согласования заказа пришлём ссылку на оплату.":
    "Детали оплаты согласуем с вами.";
}
function shippingChoice(point=null){
  invalidateRate();
  requestId=null;
  ozSelection=point;
  estimateCdek();
  showPickupPayment();
  $("clearPoint").setAttribute("aria-pressed",String(usingPickup()));
  $("pickupLabel").textContent=usingPickup()?"Самовывоз · бесплатно":"Самовывоз по договорённости";
  $("buyerAddress").textContent=point?[(needsRecipient()?carrierName({carrier:$("shippingMode").value}):"СДЭК"),point.city,point.address,point.code].filter(Boolean).join(" · "):"";
  if(point)acknowledge($("buyerAddress"));
  if(usingPickup())acknowledge($("clearPoint"));
  $("buyerPermit").checked=false;
  $("buyerName").value=$("buyerPhone").value="";
  $("buyerOzon").hidden=!needsRecipient();
  $("ozHelp").hidden=$("ozPermitText").hidden=usingPost();
  $("postHelp").hidden=$("postPermitText").hidden=!usingPost();
  $("buyerNameLabel").textContent=usingPost()?"Фамилия, имя, отчество (если есть)":"Фамилия и имя получателя";
  $("buyerPhoneLabel").textContent=usingPost()?"Телефон получателя":"Телефон из аккаунта Ozon";
  $("shippingNote").textContent=usingPickup()?"Время и место самовывоза согласуем с вами.":"Изготовление и доставка оплачиваются вместе после согласования заказа."+
    (point&&!needsRecipient()?" Имя и телефон получателя укажете после оплаты.":"");
  if(needsRecipient()&&website&&!catalog.email_verified)openMail();
  if(!buyerMap&&!$("checkoutStep").hidden&&(!website||catalog.email_verified)){
    buyerMap=setupPickup(null,{ozon:{buyer:true,combined:true,services:{cdek:catalog.cdek_available,postal:catalog.postal_available,ozon:catalog.ozon_available},select(p){
      if(p.service)$("shippingMode").value=p.service;
      shippingChoice(p);
    }}});
  }
  refreshCheckout();
}
function resetShipping(){
  buyerMap?.close();buyerMap=null;ozSelection=null;
  $("buyerAddress").textContent="";
  $("shippingMode").value="cdek";
  $("pickupCash").checked=$("pickupOnline").checked=false;
  $("buyerName").value=$("buyerPhone").value="";
  $("buyerPermit").checked=false;
  shippingChoice();
}
$("clearPoint").onclick=()=>{
  const pickup=!usingPickup();
  buyerMap?.close();buyerMap=null;
  $("shippingMode").value=pickup?"pickup":"cdek";
  shippingChoice();
};
$("shippingMode").onchange=()=>shippingChoice();
$("buyerMap").addEventListener("input",e=>e.stopPropagation());
$("buyerOzon").addEventListener("input",e=>{
  e.stopPropagation();
  if(!e.target.closest("#buyerMap")){invalidateRate();requestId=null;}
});
$("buyerCalc").onclick=async()=>{
  if(website&&!catalog.email_verified)return openMail();
  if(!ozSelection){$("buyerRate").textContent="Выберите пункт выдачи.";return;}
  if(!$("buyerPermit").checked){$("buyerRate").textContent="Подтвердите передачу данных перевозчику.";return;}
  if($("promoCode").value.trim()&&!activePromo&&!(await applyPromo()))return;
  invalidateRate();
  const seq=buyerEpoch;
  $("buyerCalc").disabled=true;
  $("buyerRate").textContent="Уточняем стоимость доставки…";
  try{
    const q=await api(usingPost()?"postal/buyer":"ozon/buyer",{...orderPayload(),op:"quote",point:ozSelection.code,
      phone:$("buyerPhone").value,name:$("buyerName").value,permission:usingPost()?"postal-2026-12-18":"ozon-2026-12-18"});
    if(seq!==buyerEpoch)return;
    buyerRate=q;
    $("buyerAddress").textContent=q.address;
    $("buyerRate").textContent=usingPost()?"Почта России · "+q.count+" "+(q.count===1?"коробка":"коробки")+" · "+money(q.fee/100)+
      (q.days?" · ориентировочно до "+q.days+" дн. после отправки":" · срок не указан")+"\nБез объявленной ценности. Доставка включена в итог.":"Изготовление · "+money(q.goods/100)+"\nДоставка · "+money(q.cost/100)+
      "\nСтрахование · "+money(q.insurance/100)+"\nОриентировочно дней после отгрузки · "+q.days;
    $("total").textContent=money((q.goods+q.fee)/100);
  }catch(e){if(seq===buyerEpoch)$("buyerRate").textContent=e.message;}
  finally{$("buyerCalc").disabled=false;}
};
const ozStatuses={returned:"Возврат отправителю",created:"Создано",forming:"Подтверждается",forming_failed:"Ошибка подтверждения. Проверьте баланс Ozon",
  ready_for_shipping:"Готово к отгрузке",in_container:"В грузоместе",acceptance_in_progress:"На приёмке",
  on_way:"В пути",not_accepted_to_delivery:"Не принято",in_delivery_point:"В пункте выдачи",
  in_courier_service:"У курьера",delivered:"Получено",canceled:"Отменено"};
const packageText=items=>items.map(p=>p.number+" · "+(p.event||ozStatuses[p.status]||"Статус уточняется")).join("\n");
function showTracking(card,o){
  if(o.cdek_fee)part(card,"p","Доставка СДЭК включена · "+money(o.cdek_fee/100));
  if(o.cs){
    part(card,"p",o.cs.track?"СДЭК · трек-номер "+o.cs.track:"СДЭК · оформляем накладную");
    if(!o.completed_at&&!o.cdek_fee)part(card,"p","При получении только доставка · "+money(o.cs.fee/100));
  }
  const z=o.oz;
  if(!z)return;
  part(card,"p",carrierName(z)+" · "+z.address+" · "+money(z.fee/100));
  if(z.carrier==="postal")for(const p of z.packages){
    const link=part(card,"a","Отследить "+p.number+" ↗");
    link.href="https://www.pochta.ru/tracking#"+p.number;
    link.target="_blank";link.rel="noopener noreferrer";link.style.display="block";
  }
  if(!z.packages.length||!z.order)return;
  const note=part(card,"p",packageText(z.packages));
  note.style.whiteSpace="pre-line";
  if(o.completed_at||o.cancelled_at)return;
  const refresh=button("Обновить статус доставки",async()=>{
    refresh.disabled=true;
    try{note.textContent=packageText((await api(z.carrier==="postal"?"postal/buyer":"ozon/buyer",{op:"track",ref:o.id})).packages);}
    catch(e){note.textContent=packageText(z.packages)+"\n"+e.message;}
    finally{refresh.disabled=false;}
  });
  card.append(refresh);
}
function shipmentActions(o){
  const z=o.oz,root=$("receiptFiles");
  if(!z)return;
  const postal=z.carrier==="postal";
  $("orderInfo").textContent+="\n\n"+carrierName(z)+" · "+money(z.fee/100)+(postal?" · до востребования":" со страховкой")+"\n"+z.address+" · "+z.point+"\n"+z.name+" · "+z.phone+
    "\n"+o.boxes.map(b=>b.length+" × "+b.width+" × "+b.height+" см · "+b.weight+" г").join("\n")+
    (z.order?"\nЗаказ · "+carrierName(z)+" "+z.order+"\n"+packageText(z.packages):"");
  if((!o.paid&&!o.deferred)||o.cancelled||o.completed_at)return;
  const path="orders/"+o.id+(postal?"/postal":"/ozon");
  const note=part(root,"p","");
  note.role="status";
  function action(title,op,number){
    const b=button(title,async()=>{
      if(op==="create"&&postal&&!confirm(z.pending?"Проверить отправления и продолжить оформление недостающих коробок?":"Проверьте вес, размеры и ФИО. Оформить посылки до востребования без объявленной ценности за счёт мастерской?"))return;
      if(op==="create"&&!postal&&!confirm("Пластинки упакованы? Создать и подтвердить отправление Ozon за счёт баланса мастерской? Отгрузка "+(z.cutoff?new Date(z.cutoff).toLocaleDateString("ru-RU"):"завтра")+" в 12:00 МСК."))return;
      if(op==="approve"&&!confirm("Подтвердить сборку в Ozon за счёт баланса мастерской?"))return;
      b.disabled=true;note.textContent="Запрашиваем данные…";
      try{
        if(op==="label"){
          const r=await fetch("/api/"+path,{method:"POST",headers:{"X-Telegram-Init-Data":tg?.initData||"","Content-Type":"application/json"},body:JSON.stringify({op,number})});
          if(!r.ok)throw Error((await r.text()).slice(0,200));
          const link=document.createElement("a");
          link.href=URL.createObjectURL(await r.blob());link.download=(postal?"Post-":"Ozon-")+number+".pdf";
          document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),60000);
          note.textContent="Этикетка получена.";
        }else{
          const r=await api(path,{op});
          if(r.changed){
            if(!confirm("Новый тариф "+money(r.changed/100)+". В заказе за доставку "+money(z.fee/100)+". Оставить цену покупателя и создать отправление по новому тарифу?")){note.textContent="Отправление не создано.";return;}
            const again=await api(path,{op,accepted:r.changed});
            if(again.changed)throw Error("Тариф снова изменился. Повторите проверку.");
          }
          if(root.contains(b))await detail(o.id);
        }
      }catch(e){note.textContent=e.message;}
      finally{b.disabled=false;}
    });
    root.append(b);
  }
  if(postal){
    if(!z.order&&o.stage==="production")action(z.pending?"Проверить и продолжить оформление":"Создать отправление Почты России","create");
    if(z.order){
      action("Обновить статус Почты","status");
      for(const p of z.packages)action("Ярлык Ф7-п · "+p.number+" · PDF","label",p.number);
    }
    return;
  }
  if(!z.order&&o.stage==="production")action(z.pending?"Повторить запрос с тем же номером":"Создать отправление Ozon","create");
  if(z.order){
    action("Обновить статус Ozon","status");
    if(z.packages.some(p=>["created","forming_failed"].includes(p.status)))action("Подтвердить сборку","approve");
    for(const p of z.packages)if(p.status==="ready_for_shipping")action("Этикетка PDF · "+p.number,"label",p.number);
    if(z.packages.some(p=>p.status==="forming"))note.textContent="Ozon проверяет сборку. Обновите статус через несколько секунд.";
  }
}

function priceBasis(qty,labels,sleeve) {
  const end=qty%10,teens=qty%100>=11&&qty%100<=14;
  const noun=teens||end===0||end>4?"пластинок":end===1?"пластинку":"пластинки";
  const print=[];
  if(labels)print.push("яблок");
  if(sleeve)print.push(qty===1?"конверта":"конвертов");
  return "Цена указана за "+qty+" "+noun+(print.length?" с печатью "+print.join(" и "):"")+".";
}
function prices() {
  const items=color?lines():[];
  const qty=items.reduce((n,x)=>n+x.quantity,0);
  const volumePct = catalog?.discounts.find(([min])=>qty >= min)?.[1] || 0;
  updatePromoChoice(volumePct);
  invalidateRate();
  estimateCdek();
  if (!color) return;
  clearTimeout(policyTimer);const epoch=++policyEpoch;lastQuote=null;
  $("toDelivery").textContent="К доставке";
  $("priceBasis").textContent="";
  if(items.some(x=>x.quantity>catalog.colors.find(c=>c.id===x.color)?.stock)){
    $("reserveInfo").textContent=$("buildStatus").textContent="Тираж больше остатка. Уменьшите количество.";
    $("total").textContent="—";return;
  }
  if($("buildStatus").textContent.startsWith("Тираж больше"))$("buildStatus").textContent="";
  if(items.some(x=>!Number.isInteger(x.quantity)||x.quantity<1)){
    $("total").textContent="—";$("reserveInfo").textContent="Проверьте количество.";return;
  }
  const subtotal=items.reduce((sum,line)=>{
    const c=catalog.colors.find(x=>x.id===line.color);
    let unit=c.price+($("sleeve").checked?catalog.sleeve:0)+($("label").checked?catalog.label:0);
    if($("rush").checked)unit=Math.round(unit*(100+catalog.rush)/100);
    return sum+line.quantity*unit;
  },0);
  if(!choosing&&!$("checkoutStep").hidden){
    $("reserveInfo").textContent=qty>10?conditions({reserved:false}):"Проверяем условия резерва…";
    policyTimer=setTimeout(async()=>{
      try{
        const q=await api("quote",orderPayload());
        if(epoch!==policyEpoch)return;
        lastQuote=q;showPickupPayment();refreshCheckout();$("reserveInfo").textContent=conditions(q);$("total").textContent=money(buyerRate?(buyerRate.goods+buyerRate.fee)/100:q.total);
      }catch(e){if(epoch===policyEpoch)$("reserveInfo").textContent=e.message;}
    },300);
  }
  const promoWins = activePromo && activePromo.percent > volumePct;
  const pct = Math.max(volumePct, activePromo?.percent || 0);

  // Python round() uses ties-to-even for the discount in rubles.
  const raw = subtotal*pct/100;
  const discount = raw % 1 === 0.5 && Math.floor(raw)%2===0 ? Math.floor(raw):Math.round(raw);
  $("total").textContent = money(subtotal-discount);
  actionAmount($("toDelivery"),"К доставке",$("total").textContent);
  $("priceBasis").textContent=priceBasis(qty,$("label").checked,$("sleeve").checked);
  $("discount").textContent = pct ? (promoWins ? "Промокод "+activePromo.code : "Скидка за тираж")+" "+pct+"% · −"+money(discount):"";
  if (activePromo) $("promoMessage").textContent = promoWins
    ? (autoPromo?"Скидка "+activePromo.percent+"% применена автоматически.":"Промокод применён. Скидка "+activePromo.percent+"%.")
    : "Скидка за тираж выгоднее или равна. Промокод не расходуется.";
}
function choose(c, fromClick=false) {
  if((preparing||readingResume)&&fromClick)return;
  const target=fromClick&&picking;
  const entering=fromClick && choosing;
  const tile=(entering||target==="main")&&!resuming?$("colors").querySelector('[data-id="'+c.id+'"]'):null;
  const from=entering?tile?.querySelector(".tile-media").getBoundingClientRect():null;
  if(entering||target==="main")catalogAnchor=tile?{id:c.id,top:tile.getBoundingClientRect().top}:null;
  if(entering||picking)rememberView();
  if(entering){
    shopScroll.builder=shopScroll.checkout=0;
  }
  if(entering)setStep(false);
  if(target==="add"){extras.push({color:c.id,quantity:1});c=color;}
  else if(target&&target!=="main"){target.color=c.id;c=color;}

  if (fromClick) {stopPick();choosing=false;requestId=null;}

  $("colors").hidden=!choosing;
  $("colorHeading").hidden=!choosing;
  $("stockHint").hidden=!choosing;
  color = c;showResume();
  for (const b of $("colors").children) b.setAttribute("aria-pressed",String(Number(b.dataset.id)===c.id));
  $("qty").max = c.stock;
  if(entering&&!extras.length)$("qty").value=1;
  $("form").hidden = choosing;
  drawExtras();
  prices();
  syncBuilder();
  if(!choosing&&!$("builderStep").hidden)mountBuyer();
  if(choosing)studioModule().then(checkResume).catch(()=>{});
  else if(fromClick&&builder&&!resuming&&(!entering||!hasRecovery))builder.saveSoon();
  if(fromClick){
    restoreView("builder");
    if(target)focusPicker(target);
    if(from)requestAnimationFrame(()=>{
      if(shopView()==="builder")growFrom($("studioHost").shadowRoot?.querySelector("#stage"),from);
    });
  }
}
async function load() {
  const previousSpace=catalog?.draft_space;
  catalog = await api("catalog");
  if(builder&&previousSpace!==catalog.draft_space){
    currentDraft=null;
    builder.setAccount(recoveryKey());
    if(previousSpace){builder.reset(false);prepared={files:{},black:false};setStep(false);extras=[];choosing=true;}
    else if(catalog.draft_space&&!choosing)builder.saveSoon();
  }
  $("postalChoice").disabled=$("postalChoice").hidden=!catalog.postal_available;
  $("ozChoice").disabled=$("ozChoice").hidden=!catalog.ozon_available;
  $("shippingChoice").hidden=false;
  if(!buyerMap||(!ozSelection&&!usingPickup()))resetShipping();
  else showPickupPayment();
  if(!catalog.postal_available&&usingPost())resetShipping();
  if(!catalog.ozon_available&&usingOzon())resetShipping();
  if(website)syncLogin();else syncLinkState();
  offers(catalog.codes);
  $("stockNav").hidden = $("reviewManager").hidden = !catalog.admin;
  $("promoManager").hidden = !catalog.admin;
  $("fundingManager").hidden=!catalog.admin;
  if(catalog.admin)refreshFunding();
  else{
    fundingEpoch++;fundingChecked=0;fundingBusy=false;
    $("fundingManager").open=false;$("fundingText").textContent="";
    fundingNotice("");resetSeller();
  }
  $("cdekManager").hidden = $("ozonManager").hidden = !catalog.admin;
  if(!catalog.admin)$("cdekManager").open=false;
  $("printManager").hidden = $("productionManager").hidden = $("ordersManager").hidden = $("postalManager").hidden = !catalog.admin;
  $("profileFinance").hidden=!catalog.finance;
  $("stockFinance").hidden=!catalog.finance;
  $("npdManager").hidden=$("rkSettings").hidden=!catalog.admin;
  if(!catalog.admin){$("npdManager").open=$("checkoutSettings").open=false;clearDeviceCode();resetNpd();}
  $("rkStatus").textContent=catalog.rk_status||"";
  $("checkoutSettings").hidden=!(catalog.admin&&catalog.checkout);
  if(!$("checkoutSettings").hidden)drawCheckout(catalog.checkout);
  else $("ykForm").reset();
  $("rkTest").hidden=!catalog.rk_test;
  $("rkTest").textContent=catalog.rk_test==="test"?"Тест подтверждён · повторить":catalog.rk_test==="open"?"Тест ожидает оплаты · новый счёт":"Тест оплаты";
  $("backupManager").hidden = $("privacyManager").hidden = !catalog.admin;
  $("outgoingMail").hidden=!catalog.admin;
  $("inquiriesManager").hidden = !catalog.admin;
  const managerLink = $("faqManagerLink");
  managerLink.hidden = !catalog.manager_url;
  if (catalog.manager_url) managerLink.href = catalog.manager_url;
  if (catalog.channel) { $("channel").href = catalog.channel; $("channel").hidden = false; }
  if (!$("contact").value) $("contact").value = catalog.contact;
  $("sleevePrice").textContent = "+"+money(catalog.sleeve)+" за экземпляр";
  $("labelPrice").textContent = "За обе стороны +"+money(catalog.label)+" за экземпляр";
  $("rushPrice").textContent = "+"+catalog.rush+"% за приоритет в очереди";
  const available = catalog.colors.filter(c=>c.stock>0);
  $("colors").replaceChildren();
  function makeTile(c, isAvailable) {
    const tile = button("",()=>isAvailable ? choose(c,true) : showInquiry(c));
    tile.className = isAvailable ? "tile" : (c.incoming ? "tile tile-incoming" : "tile tile-unavailable");
    tile.dataset.id=c.id;
    let pic;
    if (Number.isInteger(c.atlas) && c.atlas>=0 && c.atlas<32) {
      pic=document.createElement("img");
      // Original supplier JPG is unchanged. Display the normalized preview.
      const filename=String(c.atlas).padStart(2,"0")+".jpg";
      pic.src="/assets/previews/"+filename+"?v=13";
      pic.addEventListener("error",()=>{
        if (!pic.dataset.fallback) {
          pic.dataset.fallback="true";
          pic.classList.remove("normalized");
          pic.src="/assets/supplier/"+filename;
        }
      });
      pic.className="vinyl-photo normalized";
      if(typeof vinylPhotos!=="undefined"){
        pic.style.setProperty("--photo-size",vinylPhotos.zoom(c.atlas)*100+"%");
        pic.addEventListener("load",()=>{
          const disc=vinylPhotos.render(pic,c.atlas);
          if(!disc)return;
          disc.className="vinyl-photo";
          disc.setAttribute("aria-hidden","true");
          pic.after(disc);
        },{once:true});
      }
      pic.alt="";
      pic.loading="lazy";
      pic.decoding="async";
      pic.width=800;
      pic.height=800;
    } else if (c.photo) {
      pic=document.createElement("img");
      pic.src=c.photo;pic.alt="";pic.loading="lazy";pic.className="vinyl-photo";
    } else {
      pic=document.createElement("span");
      pic.className="stock-empty";
      pic.textContent=c.emoji || "○";
      pic.setAttribute("aria-label","Фото пока недоступно");
    }
    const media=document.createElement("span");
    media.className="tile-media";
    if (pic.tagName === "IMG") media.classList.add("has-vinyl-photo");
    media.append(pic);

    const caption=document.createElement("span");
    const title=document.createElement("strong");
    const info=document.createElement("small");
    caption.className="caption";title.textContent=c.name;
    const priceLine=document.createElement("span");
    priceLine.className="caption-price";
    priceLine.textContent="от "+money(c.price);
    info.append(priceLine);
    if(isAvailable){
      const count=part(info,"span",c.stock+" шт.");
      count.setAttribute("aria-label","В наличии "+c.stock+" шт.");
    }else{
      const status=part(media,"span",c.incoming ? "Скоро в наличии" : "Под заказ");
      status.className="stock-overlay";
    }
    caption.append(title,info);tile.append(media,caption);
    return tile;
  }
  // One continuous gallery: in stock, on the way, unavailable.
  for (const c of catalog.colors) $("colors").append(makeTile(c,c.stock>0));
  if (available.length) {
    const target=picking;
    if(target)stopPick();
    const chosen=available.find(c=>c.id===color?.id);
    if(!choosing&&color&&!chosen){
      choosing=true;extras=[];setStep(false);
      $("status").textContent="Этот цвет закончился. Выберите другой.";
    }
    const existing=chosen||available[0];
    choose(existing);
    if(target&&!choosing)pickColor(target);
  }
  else {
    stopPick();color=null;choosing=true;showResume();setStep(false);
    $("colors").hidden=false;$("colorHeading").hidden=false;$("form").hidden=true;
    $("stockHint").hidden=false;
    $("colors").hidden=false;
    syncBuilder();
    // All unavailable colours remain visible and can be requested.

  }
  if (catalog.admin) renderStock();
  else {stockEdits.clear();$("stocks").replaceChildren();stockButton();}
}
function showInquiry(c) {
  interestColor=c;
  $("inquiryConsent").checked=false;
  interestRequestId=null;
  $("inquiryColor").textContent=c.name+" · "+(c.incoming ? "Скоро в наличии" : "Под заказ") +" · от "+money(c.price)+" за пластинку";
  if (!$("inquiryContact").value) $("inquiryContact").value=$("contact").value||catalog?.contact||"";
  display("inquiry");
}
$("inquiryForm").onsubmit=async e=>{
  e.preventDefault();
  if(!interestColor || busy) return;
  if(website&&(!catalog.email_verified||$("contact").value&&$("contact").value.trim().toLowerCase()!==$("inquiryContact").value.trim().toLowerCase())){
    $("loginEmail").value=$("inquiryContact").value.trim();$("loginEmail").oninput();return openMail();
  }
  busy=true;$("inquirySubmit").disabled=true;
  interestRequestId ||= crypto.randomUUID();
  try {
    const response=await api("inquiries",{
      arrival:true,color:interestColor.id,contact:$("inquiryContact").value,consent_version:$("inquiryConsent").checked ? $("inquiryConsent").value : null,request_id:interestRequestId
    });
    display("receipt");
    $("receiptTitle").textContent="Запрос №"+response.id;
    $("receiptText").textContent="Запрос по цвету «"+interestColor.name+
      "» принят. О поступлении сообщим "+(website?"на почту.":"в Telegram.");
    $("receiptFiles").replaceChildren();
    $("cancelOrder").hidden=true;$("sberPaid").hidden=$("markPaid").hidden=true;
    interestRequestId=null;
  } catch(error) {
    $("status").textContent=error.message;
    if(website&&error.message.includes("Подтвердите указанную почту")){
      $("loginEmail").value=$("inquiryContact").value.trim();$("loginEmail").oninput();openMail();
    }
  }
  finally {busy=false;$("inquirySubmit").disabled=false;}
};
$("inquiryBack").onclick=()=>picking?display("shop"):openShop();


function filterStocks(){
  const normalize=s=>s.toLowerCase().replaceAll("ё","е").trim();
  const query=normalize($("stockSearch").value);
  let matches=0;
  for(const row of $("stocks").children){
    row.hidden=!normalize(row.firstElementChild.textContent).includes(query);
    if(!row.hidden)matches++;
  }
  $("stockEmpty").hidden=matches>0;
}
$("stockSearch").oninput=filterStocks;
const stockEdits=new Map();
let savingStock=false;
function stockButton(){
  const count=stockEdits.size;
  $("stockSave").disabled=savingStock||!count;
  $("stockSave").textContent=savingStock?"Сохраняем…":count?"Сохранить · "+count:"Сохранить";
}
function renderStock(){
  $("stocks").replaceChildren();
  for(const c of catalog.colors){
    const row=document.createElement("div"),label=document.createElement("label");
    const input=document.createElement("input"),checkbox=document.createElement("input");
    const arrival=document.createElement("label"),warning=document.createElement("small");
    const draft=stockEdits.get(c.id);
    row.className="stockrow";label.textContent=c.name;
    input.type="number";input.min=0;input.max=1000000;input.required=true;
    input.value=draft?.value??c.stock;input.id="stock-"+c.id;label.htmlFor=input.id;
    input.disabled=savingStock;
    arrival.className="arrival-toggle";
    checkbox.type="checkbox";checkbox.checked=draft?.incoming??Boolean(c.incoming);
    checkbox.disabled=savingStock||Number(input.value)>0;
    checkbox.setAttribute("aria-label",c.name+" в пути");
    const arrivalText=document.createElement("span");
    arrivalText.textContent="В пути";
    arrival.append(checkbox,arrivalText);
    warning.hidden=true;
    if(draft){
      row.dataset.edited="1";
      if(draft.previous!==c.stock||draft.previous_incoming!==Boolean(c.incoming)){
        warning.hidden=false;
        warning.textContent="Остаток изменился. Сейчас "+c.stock+" шт."+(c.incoming?" в пути":"")+". Укажите количество заново.";
      }
    }
    function edit(){
      checkbox.disabled=savingStock||Number(input.value)>0;
      if(checkbox.disabled)checkbox.checked=false;
      warning.hidden=true;
      $("stockFeedback").textContent="";
      if(input.valueAsNumber===c.stock&&checkbox.checked===Boolean(c.incoming)){
        stockEdits.delete(c.id);delete row.dataset.edited;
      }else{
        row.dataset.edited="1";
        stockEdits.set(c.id,{color:c.id,value:input.value,previous:c.stock,
          incoming:checkbox.checked,previous_incoming:Boolean(c.incoming)});
      }
      stockButton();
    }
    input.oninput=checkbox.onchange=edit;
    row.append(label,input,arrival,warning);$("stocks").append(row);
  }
  filterStocks();stockButton();
}
$("stockSave").onclick=async()=>{
  if(savingStock||!stockEdits.size)return;
  const feedback=$("stockFeedback"),changes=[];
  for(const {value,...edit} of stockEdits.values()){
    const input=$("stock-"+edit.color);
    if(!input||!input.checkValidity()||!input.parentElement.querySelector("small").hidden){
      $("stockSearch").value="";filterStocks();
      feedback.textContent="Проверьте выделенный остаток. Изменения не сохранены.";
      input?.focus();input?.reportValidity();
      return;
    }
    changes.push({...edit,stock:input.valueAsNumber});
  }
  savingStock=true;stockButton();
  for(const el of $("stocks").querySelectorAll("input"))el.disabled=true;
  feedback.textContent="";
  try{
    await api("stock",{changes});
    stockEdits.clear();
    for(const edit of changes){
      const item=catalog.colors.find(c=>c.id===edit.color);
      if(item)Object.assign(item,{stock:edit.stock,incoming:edit.incoming});
    }
    feedback.textContent="Изменения сохранены.";
    try{await load();}catch{feedback.textContent="Сохранено. Обновите страницу для сверки остатков.";}
  }catch(e){
    feedback.textContent=e.message;
    if(e.status===409){
      $("stockSearch").value="";
      try{await load();}catch{feedback.textContent+=" Обновите страницу.";}
    }
  }finally{
    savingStock=false;renderStock();
    $("stocks").querySelector("small:not([hidden])")?.scrollIntoView({block:"center"});
  }
};
function orderPayload() {
  const items=lines();
  return {color:color.id,items,quantity:items.reduce((n,x)=>n+x.quantity,0),
    sleeve:$("sleeve").checked,label:$("label").checked,rush:$("rush").checked,
    promo_code:activePromo?.code || ""};
}
const siteToken=raw=>raw.trim().match(/^(?:https:\/\/kroogvinyl\.ru\/#promo=)?([1-9]\d{0,17}\.[a-f0-9]{24})$/i)?.[1];
let incomingPromo=website&&location.hash.startsWith("#promo=")?siteToken(location.hash.slice(7)):null;
let wantsLink=website&&location.hash==="#link-telegram";
if(incomingPromo||wantsLink)history.replaceState(null,"",location.pathname+location.search);
async function addSitePromo(token){
  const result=await api("promo-codes/add",{token});
  offers(result.codes);
  return result.code;
}
async function acceptIncomingPromo(){
  if(!incomingPromo||$("sitePromoAdd").disabled)return;
  if(!catalog.email_verified){openMail();return;}
  $("sitePromoAdd").disabled=true;
  try{
    const code=await addSitePromo(incomingPromo);
    incomingPromo=null;
    $("sitePromoText").textContent="Личный промокод "+code+" добавлен. При оформлении выберем самую выгодную личную скидку.";
    $("sitePromoAdd").hidden=$("sitePromoLogin").hidden=true;
    syncLinkState();
    requestId=null;prices();
  }catch(e){$("sitePromoText").textContent=e.message;}
  finally{$("sitePromoAdd").disabled=false;}
}
$("sitePromoAdd").onclick=acceptIncomingPromo;
$("sitePromoLogin").onclick=openMail;
async function applyPromo() {
  let code=$("promoCode").value.trim().toUpperCase();
  if(!code){$("promoMessage").textContent="Введите промокод.";return false;}
  const epoch=++promoEpoch;
  autoPromo=false;requestId=null;
  activePromo=null;prices();
  $("applyPromo").disabled=true;$("promoMessage").textContent="Проверяем промокод…";
  try {
    const token=website&&siteToken(code);
    if(token){
      code=await addSitePromo(token);
      if(epoch!==promoEpoch)return false;
      $("promoCode").value=code;
    }
    const result=await api("quote",{...orderPayload(),promo_code:code});
    if (epoch!==promoEpoch) return false;
    activePromo={code:result.promo_code,percent:result.promo_percent};
    $("promoCode").value=catalog.codes.some(c=>c.code===activePromo.code)?"":activePromo.code;
    prices();acknowledge($("promoMessage"));return true;
  } catch(error) {
    if(epoch===promoEpoch) {$("promoMessage").textContent=error.message;prices();}
    return false;
  } finally {$("applyPromo").disabled=false;}
}
function resetPromo() {
  activePromo=null;promoEpoch++;autoPromo=true;
  $("promoCode").value="";$("promoMessage").textContent="";$("promoEntry").open=false;
}
$("removePromo").onclick=()=>{
  resetPromo();autoPromo=false;requestId=null;$("promoEntry").open=true;
  prices();$("promoMessage").textContent="Промокод снят с этого заказа.";
};
$("applyPromo").onclick=applyPromo;
$("promoEntry").addEventListener("toggle",()=>{
  if($("promoEntry").open)refreshOffers();
});
async function refreshOffers(){
  if($("checkoutStep").hidden||busy||!catalog)return;
  const epoch=promoEpoch,previous=catalog.codes;
  const result=await api("promo-codes").catch(()=>null);
  if(!result?.codes||epoch!==promoEpoch||busy||$("checkoutStep").hidden||catalog.codes!==previous)return;
  refreshWallet(result);
}
function refreshWallet(result,force=false){
  const selected=activePromo,wasLinked=catalog.linked;
  syncLinkState(result.linked,result.shared);
  if(!autoPromo&&activePromo&&catalog.codes.some(c=>c.code===activePromo.code)&&!result.codes.some(c=>c.code===activePromo.code)){
    activePromo=null;autoPromo=true;
  }
  offers(result.codes);
  const qty=color?lines().reduce((n,x)=>n+x.quantity,0):0;
  updatePromoChoice(catalog.discounts.find(([min])=>qty>=min)?.[1]||0);
  if(force||wasLinked!==catalog.linked||selected?.code!==activePromo?.code||selected?.percent!==activePromo?.percent){
    requestId=null;prices();
  }
}
$("promoCode").addEventListener("keydown",event=>{
  if(event.key==="Enter") {event.preventDefault();applyPromo();}
});
async function loadPromos() {
  const response=await api("promos");renderPromos(response.promos);
}
function renderPromos(promos) {
  $("promoList").replaceChildren();
  if(!promos.length) {
    const empty=document.createElement("p");empty.className="help";
    empty.textContent="Промокодов пока нет. Размер скидки выбираете вы.";
    $("promoList").append(empty);return;
  }
  for(const promo of promos) {
    const row=document.createElement("div");row.className="promo-row";
    const info=document.createElement("div"), title=document.createElement("strong"), note=document.createElement("small");
    const expired=promo.expires_at && promo.expires_at*1000<=Date.now();
    title.textContent=promo.code+" · "+promo.percent+"%";
    const conditions=[promo.active ? (expired ? "Истёк" : "Включён") : "Отключён",
      "Использований: "+promo.used+(promo.max_uses ? " из "+promo.max_uses : "")];
    if(promo.expires_at) conditions.push("До "+new Date(promo.expires_at*1000).toLocaleString("ru-RU"));
    if(promo.user_id) conditions.push("Получатель · "+(promo.recipient_label||(promo.user_id<0?"Сайт":"Telegram ID "+promo.user_id)));
    if(promo.pending&&promo.active&&!expired)conditions.push(promo.pending==="phone"?"Ожидает подтверждения номера":"Ожидает входа в Telegram");
    if(promo.returning_only) conditions.push("Для повторного заказа");
    note.textContent=conditions.join(" · ");info.append(title,note);
    const actions=document.createElement("div");
    actions.className="promo-row-actions";
    const toggle=button(promo.active ? "Отключить" : "Включить",async()=>{
      toggle.disabled=true;remove.disabled=true;
      try {
        const result=await api("promos/"+promo.id,{active:!promo.active});
        renderPromos(result.promos);
        $("promoAdminStatus").textContent="";
      }
      catch(error){$("promoAdminStatus").textContent=error.message;toggle.disabled=false;remove.disabled=false;}
    });
    const remove=button("×",async()=>{
      if(!confirm('Удалить промокод «'+promo.code+'»? Восстановить его будет нельзя.')) return;
      remove.disabled=true;toggle.disabled=true;
      try {
        const result=await api("promos/"+promo.id,{delete:true});
        renderPromos(result.promos);
        $("promoAdminStatus").textContent="Промокод «"+promo.code+"» удалён.";
      }
      catch(error){$("promoAdminStatus").textContent=error.message;remove.disabled=false;toggle.disabled=false;}
    });
    remove.className="promo-delete";
    remove.setAttribute("aria-label","Удалить промокод "+promo.code);
    remove.title="Удалить промокод";
    actions.append(copyButton(promo.code),toggle,remove);
    row.append(info,actions);$("promoList").append(row);
  }
}
let recipientTimer,recipientEpoch=0,recipientMatch=null;
function describePromo(){
  const personal=!!$("newPromoUser").value;
  $("createPromo").textContent=!personal?"Создать код без привязки":recipientMatch?.pending==="phone"?"Создать код по телефону":
    recipientMatch?.pending==="username"?"Создать код по имени в Telegram":recipientMatch?.telegram?"Создать и отправить в Telegram":"Создать личный код";
  $("recipientHelp").textContent=!personal?"Код без привязки увидят все покупатели. Применить его можно вручную.":
    !$("newPromoExpiry").value?"Личный код будет действовать 90 дней.":"";
}
$("newPromoExpiry").oninput=describePromo;
function previewRecipient(){
  const field=$("newPromoUser"),output=$("recipientResult"),value=field.value.trim();
  const epoch=++recipientEpoch;
  clearTimeout(recipientTimer);recipientMatch=null;
  describePromo();
  $("promoAdminStatus").textContent="";
  output.removeAttribute("data-error");
  $("createPromo").disabled=!!field.value;
  output.textContent=field.value?(value?"Ищем получателя…":"Очистите поле для общего кода."):"";
  if(!value)return;
  recipientTimer=setTimeout(async()=>{
    try{
      const match=await api("promos/recipient",{recipient:value});
      if(epoch!==recipientEpoch||value!==field.value.trim())return;
      recipientMatch={value,key:match.key,telegram:match.telegram,pending:match.pending};
      describePromo();
      output.textContent=match.label+(/^9[0-9]{9}$/.test(value)?" Если это Telegram ID, добавьте «ID » перед цифрами.":"");
      $("createPromo").disabled=false;
    }catch(error){
      if(epoch!==recipientEpoch)return;
      output.dataset.error="";output.textContent=error.message;
    }
  },450);
}
$("newPromoUser").oninput=previewRecipient;
$("promoAdminForm").onsubmit=async event=>{
  event.preventDefault();
  const field=$("newPromoUser"),match=recipientMatch;
  if($("createPromo").disabled)return;
  if((match?.value??"")!==field.value.trim()||(!match&&field.value)){previewRecipient();return;}
  $("createPromo").disabled=true;field.readOnly=true;
  const expiry=$("newPromoExpiry").value;
  try {
    const result=await api("promos",{
      code:$("newPromoCode").value,percent:$("newPromoPercent").valueAsNumber,
      max_uses:$("newPromoLimit").value ? $("newPromoLimit").valueAsNumber : null,
      expires_at:expiry ? Math.floor(new Date(expiry).getTime()/1000) : null,
      ...(match?{recipient:match.value,recipient_key:match.key}:{}),
      returning_only:$("newPromoReturning").checked
    });
    renderPromos(result.promos);$("promoAdminForm").reset();previewRecipient();
    $("promoAdminStatus").textContent=match?.pending==="phone"?"Код создан. Получателю нужно открыть профиль в Mini App и нажать «Получить промокод по телефону».":
      match?.pending==="username"?"Код создан. Получатель увидит его при следующем входе в Mini App или запуске бота.":
      result.telegram_sent===true?"Промокод закреплён за профилем и отправлен в Telegram.":
      result.telegram_sent===false?"Код закреплён за профилем. Отправку в Telegram подтвердить не удалось.":
      match?"Личный код создан. Он появится при входе на сайт с указанной почтой.":"Код без привязки доступен всем покупателям.";
  }catch(error){
    if(match)previewRecipient();
    $("promoAdminStatus").textContent=error.message;
  }finally{field.readOnly=false;$("createPromo").disabled=!!field.value&&!recipientMatch;}
};

const ARTWORK_NAMES={label_a:"Яблоко A",label_b:"Яблоко B",sleeve_front:"Лицо",sleeve_back:"Оборот"};
const studioDialog=$("studioDialog"),studioFrame=$("studioFrame");
let prepared={files:{},black:false},studioEpoch=0;
// Optional walkthrough. Targets stay interactive and the guide never submits the form.
const orderGuide=(()=>{
  const box=$("orderGuide"),tip=$("guideTip"),ring=$("guideRing"),host=$("studioHost");
  let active=false,step=0,raf=0,centre=false,root=null,focusBack;
  const studio=selector=>root.querySelector(selector);
  function steps(){
    if($("checkoutStep").hidden)return [
      [studio("#motor"),"Скорость","Для альбома оставь 33⅓. Для сингла можно выбрать 45. Нажми ▶, чтобы увидеть вращение."],
      [studio("#choose"),"Цвет пластинки","Цвет уже выбран. Открой «Все цвета», если хочешь его поменять."],
      [studio("#label"),"Яблоки","Добавь картинки для A и B в одном окне. Без макетов этикетки останутся белыми."],
      [studio("#sleeve"),"Обложка","Загрузи лицо и оборот или выбери белый либо чёрный конверт с окном."],
      [studio("#musicA"),"Музыка на A","Нажми и выбери один или несколько треков. Под кнопкой видно, сколько времени осталось."],
      [studio("#musicB"),"Музыка на B","Добавь треки на вторую сторону."],
      [$("firstColor"),"Тираж","Укажи количество пластинок. Если нужна одна, оставь как есть."],
      [$("toDelivery"),"Проверь стоимость","Перейди к доставке. До отправки заказа можно вернуться и изменить макеты."]
    ];
    const guest=website&&!catalog.email_verified;
    return [
      [guest?$("orderLogin"):$("contact"),"Контакты",guest?"Подтверди почту кодом из письма.":website?"Проверь почту для связи и счёта.":"Проверь свой @username в Telegram, чтобы мы могли связаться с тобой."],
      [$("promoEntry").open?$("promoCode"):$("promoEntry").querySelector("summary"),"Промокод","Самый выгодный личный код применится автоматически. Общий код можно выбрать вручную. Здесь же можно снять скидку."],
      [guest?$("orderLogin"):$("receiptMethods"),"Получение заказа",guest?"Подтверди почту, чтобы выбрать способ получения.":"Выбери пункт на карте или самовывоз по договорённости. Стоимость доставки войдёт в итог заказа."],
      ...(!$("buyerOzon").hidden?[[$("buyerName"),"Данные получателя","Укажи имя и телефон. Прочти условия передачи данных и рассчитай доставку."]]:[]),
      [$("checkoutStep").querySelector(".total"),"Проверь сумму","Сверь итог и условия доставки. Вернуться к макетам можно по кнопке «К конструктору»."],
      [$("orderConsent").parentElement,"Условия заказа","Прочти условия и подтверди согласие, если всё подходит."],
      [$("submit"),"Отправка заказа","Если всё верно, нажми «Оформить заказ». После этого мы свяжемся с тобой."]
    ].filter(([el])=>el&&el.getClientRects().length);
  }
  function stop(restore=false){
    active=false;box.hidden=true;centre=false;
    if(restore&&focusBack?.getClientRects().length)focusBack.focus({preventScroll:true});
  }
  function schedule(scroll=false){
    if(!active)return;
    centre=centre||scroll;
    if(!raf)raf=requestAnimationFrame(place);
  }
  function place(){
    raf=0;
    if(!active)return;
    if(document.body.dataset.panel!=="shop"||$("form").hidden&&!picking)return stop();
    if($("form").hidden||document.querySelector("dialog[open]")||studio("dialog[open]")||
       $("buyerMap").querySelector(".openMap + div:not([hidden])")&&!$("checkoutStep").hidden){
      box.hidden=true;return;
    }
    const list=steps();
    if(!list.length)return stop();
    step=Math.min(step,list.length-1);
    const [target,title,body]=list[step],building=$("checkoutStep").hidden;
    const set=(id,value)=>{if($(id).textContent.replaceAll("\u00a0"," ")!==value)$(id).textContent=value;};
    set("guideCount",(building?"Пластинка":"Заказ")+", "+(step+1)+" из "+list.length);
    set("guideTitle",title);set("guideText",body);
    $("guidePrev").hidden=!step;
    set("guideNext",step<list.length-1?"Далее":building?"К доставке":"Понятно");
    box.hidden=false;
    const v=window.visualViewport,x=v?.offsetLeft||0,y=v?.offsetTop||0,w=v?.width||innerWidth,h=v?.height||innerHeight;
    const pad=12,margin=22;
    tip.style.width=Math.min(326,w-2*pad)+"px";
    const th=tip.offsetHeight,tw=tip.offsetWidth;
    let r=target.getBoundingClientRect();
    if(centre){
      centre=false;
      const over=r.top-y,under=y+h-r.bottom;
      if(Math.min(over,under)<pad||Math.max(over,under)<th+margin+pad){
        const aim=y+Math.max(pad,(h-r.height-th-margin)/2);
        window.scrollBy({top:r.top-aim,behavior:"instant"});
        r=target.getBoundingClientRect();
      }
    }
    const fit=(n,min,max)=>Math.max(min,Math.min(n,max)),px=n=>Math.round(n)+"px";
    const mid=r.left+r.width/2,left=fit(mid-tw/2,x+pad,x+w-tw-pad);
    // Keep the cards clear of the promo entry and the recipient fields below.
    const preferAbove=target===$("buyerName")||target===$("promoCode");
    const below=preferAbove&&r.top-y>=th+margin+pad?false:
      y+h-r.bottom>=th+margin+pad||r.top-y<y+h-r.bottom;
    const top=fit(below?r.bottom+margin:r.top-th-margin,y+pad,y+h-th-pad);
    const onScreen=r.bottom>y&&r.top<y+h&&r.width>0;
    const field=document.activeElement;
    if(field?.matches("input:not([type=checkbox])")&&$("form").contains(field)){
      const rect=field.getBoundingClientRect();
      if(rect.top<top+th+8&&rect.bottom>top-8){box.hidden=true;return}
    }
    ring.hidden=!onScreen;
    Object.assign(ring.style,{top:px(r.top-4),left:px(r.left-4),width:px(r.width+8),height:px(r.height+8)});
    Object.assign(tip.style,{left:px(left),top:px(top)});
    tip.style.setProperty("--arrow",px(fit(mid-left,22,tw-22)));
    tip.dataset.arrow=!onScreen?"":below?"up":"down";
  }
  function start(button){
    if(active)return stop(true);
    active=true;step=0;focusBack=button;schedule(true);
    requestAnimationFrame(()=>{if(active)$("guideNext").focus({preventScroll:true})});
  }
  function mount(node){
    if(root===node)return;
    root=node;
    const btn=studio("#howTo");btn.hidden=false;btn.onclick=()=>start(btn);
    observer.observe(root,{subtree:true,attributes:true,attributeFilter:["open"]});
    for(const id of ["artChoice","tunes","speed","catalog"]){
      studio("#"+id).addEventListener("close",()=>{
        if(!active||!$("checkoutStep").hidden)return;
        const target=steps()[step]?.[0];
        if((id==="artChoice"&&studio("#artChoice").returnValue===target?.id)||
           (id==="tunes"&&target?.dataset.musicSide&&target.classList.contains("filled"))||
           (id==="speed"&&step===0)||(id==="catalog"&&step===1))step++;
        schedule(true)
      });
    }
  }
  $("form").addEventListener("focusin",()=>schedule());
  $("form").addEventListener("focusout",()=>schedule());
  const observer=new MutationObserver(()=>schedule());
  observer.observe(document.body,{subtree:true,attributes:true,attributeFilter:["open"]});
  for(const id of ["buyerOzon","form","checkoutStep","buyerMap","promoEntry"]){
    observer.observe($(id),{attributes:true,attributeFilter:["hidden","open"],subtree:id==="buyerMap",childList:id==="buyerMap"});
  }
  $("checkoutGuide").onclick=e=>start(e.currentTarget);
  $("guideClose").onclick=()=>stop(true);
  $("guideNext").onclick=()=>{
    if(step+1<steps().length){step++;schedule(true)}
    else if($("checkoutStep").hidden)$("toDelivery").click();
    else stop(true)
  };
  $("guidePrev").onclick=()=>{step=Math.max(0,step-1);schedule(true)};
  document.addEventListener("keydown",e=>{
    if(active&&e.key==="Escape"&&!box.hidden)stop(true)
  });
  for(const view of [window,window.visualViewport])for(const event of ["resize","scroll"]){
    view?.addEventListener(event,()=>schedule(),{passive:true})
  }
  return {mount,stop,page(){if(active){focusBack=$("checkoutStep").hidden?studio("#howTo"):$("checkoutGuide");step=0;schedule(true)}}};
})();

function setStep(checkout){
  $("builderStep").hidden=checkout;
  $("checkoutStep").hidden=$("checkoutStep").disabled=!checkout;
  syncBuilder();orderGuide.page();
}
// Legacy, non-atlas stock keeps its own id, name and price.
function stockIndex(c){return c.atlas??(32+c.id);}
function catalogStock(atlas){return catalog.colors.find(c=>stockIndex(c)===atlas);}
const restock=$("restock"),yes=$("restockYes"),no=$("restockNo");
const restockPrompt=$("restockQuestion").cloneNode(true);
let restockBusy=false,restockTimer;
restock.addEventListener("close",()=>clearTimeout(restockTimer));
// Keep the full supplier photo separate from the artwork, selected colour and quote.
function showStockPhoto(item,swatch){
  const frame=$("restockPhoto"),sample=document.createElement("i");
  sample.style.background=swatch.style.getPropertyValue("--sample");
  frame.replaceChildren(sample);
  const original=Number.isInteger(item.atlas)
    ?"/assets/supplier/"+String(item.atlas).padStart(2,"0")+".jpg":item.photo;
  if(!original)return;
  const image=new Image();
  image.alt=item.name;
  image.onload=()=>{if(frame.firstChild===sample)frame.replaceChildren(image);};
  if(Number.isInteger(item.atlas)){
    image.onerror=()=>{image.onerror=null;image.src=original;};
    image.src="/assets/previews/"+String(item.atlas).padStart(2,"0")+".jpg?v=13";
  }else image.src=original;
}
function askRestock(atlas,swatch){
  const item=catalogStock(atlas);
  if(!item||item.stock!==0||restock.open)return;
  $("restockName").textContent=item.name;
  showStockPhoto(item,swatch);
  $("restockStatus").textContent="";
  $("restockQuestion").replaceWith(restockPrompt.cloneNode(true));
  $("restockTerms").hidden=yes.hidden=false;
  no.textContent="Нет";
  if(swatch.hasAttribute("data-subscribed")){
    showSubscribed();
    restock.showModal();
    return;
  }
  const key=crypto.randomUUID();
  yes.onclick=()=>subscribeStock(item,key,swatch);
  restock.showModal();
}
no.onclick=()=>restock.close();
restock.oncancel=e=>{if(restockBusy)e.preventDefault();};
function showSubscribed(){
  $("restockQuestion").textContent="Сообщим "+(website?"на почту":"в Telegram")+", когда цвет появится.";
  yes.hidden=$("restockTerms").hidden=true;
  no.textContent="Готово";
}
async function subscribeStock(item,key,swatch){
  if(restockBusy||!restock.open)return;
  restockBusy=yes.disabled=no.disabled=true;
  const status=$("restockStatus");
  status.textContent="";
  try{
    if(website&&(!catalog.email_verified||!$("contact").value.trim())){
      const mail=$("mailDialog");
      mail.returnValue="";
      const closed=new Promise(resolve=>mail.addEventListener("close",()=>resolve(mail.returnValue),{once:true}));
      openMail();
      if(await closed!=="verified"||!restock.open)return;
    }
    const contact=website?{contact:$("contact").value.trim()}:{via_telegram:true};
    const request=await api("inquiries",{arrival:true,color:item.id,request_id:key,
      consent_version:$("inquiryConsent").value,...contact});
    if(!request?.id)throw Error("Не удалось подтвердить подписку. Повторите попытку.");
    for(const button of $("studioHost").shadowRoot.querySelectorAll('[data-color="'+swatch.dataset.color+'"]')){
      button.dataset.subscribed="";
      button.title=item.name+" · уведомление включено";
      button.setAttribute("aria-label",button.title);
    }
    showSubscribed();
    restockTimer=setTimeout(()=>restock.close(),1800);
  }catch(error){
    if(website&&/Подтвердите .*почту/.test(error.message)){catalog.email_verified=false;syncLogin();}
    status.textContent=error.message;
  }finally{
    restockBusy=yes.disabled=no.disabled=false;
    if(restock.open&&yes.hidden)no.focus();
  }
}
function availableStock(atlas){
  return catalog.colors.find(c=>stockIndex(c)===atlas&&c.stock>0&&!extras.some(line=>line.color===c.id));
}
function changeStock(atlas,label,sleeve){
  const next=availableStock(atlas);
  if(!next)return;
  if(next.id===color.id&&label===$("label").checked&&sleeve===$("sleeve").checked)return;
  requestId=null;
  $("label").checked=label;$("sleeve").checked=sleeve;
  if(color.id!==next.id){
    color=next;$("qty").max=color.stock;drawExtras();
    for(const tile of $("colors").children)tile.setAttribute("aria-pressed",String(Number(tile.dataset.id)===color.id));
  }
  $("buildStatus").textContent="";prices();
}
// Only the editor snapshot travels between devices. No checkout, contact or payment fields.
let currentDraft=null,pendingProject=null,draftJobs=Promise.resolve(),draftGeneration=0;
const draftFileIds=new WeakMap();
function draftHeaders(space){return {"X-Draft-Space":space};}
const draftId=()=>crypto.randomUUID().replaceAll("-","");
function draftEntries(project){
  return [...project.art.flat().filter(Boolean),...project.queues.flat()];
}
function draftFileKey(file,space){
  const known=draftFileIds.get(file);
  if(known?.space===space)return known;
  const entry={id:draftId(),space,offset:0};
  draftFileIds.set(file,entry);return entry;
}
async function encodeDraft(snapshot,space){
  const data={...snapshot,art:snapshot.art.map(side=>side.map(a=>a&&{...a})),
    queues:snapshot.queues.map(side=>side.map(t=>({...t})))};
  delete data.cloud;
  for(const entry of draftEntries(data)){
    const file=entry.file,ref=draftFileKey(file,space);
    while(ref.offset<file.size){
      if(space!==catalog.draft_space)throw Error("Профиль изменился.");
      const part=file.slice(ref.offset,ref.offset+768*1024,"application/octet-stream");
      const res=await api("drafts/file",part,{...draftHeaders(space),"X-File-Id":ref.id,
        "X-File-Offset":String(ref.offset),"X-File-Size":String(file.size)});
      if(!(res.offset>ref.offset&&res.offset<=file.size))throw Error("Загрузка прервалась.");
      ref.offset=res.offset;
    }
    entry.file={id:ref.id,size:file.size,type:file.type,name:file.name,lastModified:file.lastModified};
  }
  return data;
}
function syncDraft(snapshot,manual=false){
  const space=catalog?.draft_space;
  if(!space)return null;
  const ref=(!manual&&currentDraft?.space===space)?currentDraft:{space,id:draftId(),revision:0,manual};
  if(!manual)currentDraft=ref;
  snapshot.cloud={...ref};
  const serial=++draftGeneration;
  ref.latest=serial;
  const job=draftJobs.then(async()=>{
    if(ref.deleted||space!==catalog.draft_space)return;
    const project=await encodeDraft(snapshot,space);
    if(ref.deleted||space!==catalog.draft_space||serial!==ref.latest)return;
    const result=await api("drafts/save",{id:ref.id,revision:ref.revision,manual:ref.manual,project},draftHeaders(space));
    ref.revision=result.revision;
    try{localStorage.setItem("kroog.rev."+ref.id,JSON.stringify([snapshot.date,ref.revision]));}catch{}
    if(document.body.dataset.panel==="profile")renderDrafts(false);
    return true;
  });
  draftJobs=job.catch(()=>{});
  return job;
}
function useDraft(snapshot){
  const ref=snapshot.cloud;
  currentDraft=ref?.space&&ref.space===catalog.draft_space?{...ref}:null;
  if(currentDraft){
    try{
      const [date,rev]=JSON.parse(localStorage.getItem("kroog.rev."+ref.id)||"[]");
      if(date===snapshot.date&&rev>ref.revision)currentDraft.revision=rev;
    }catch{}
  }
}
async function readSharedDraft(item,space,status){
  const result=await api("drafts/"+item.id,null,draftHeaders(space)),data=result.project;
  const entries=draftEntries(data),loaded=new Map();
  let n=0;
  for(const entry of entries){
    const f=entry.file;
    status.textContent="Загружаем файлы · "+(++n)+" из "+entries.length;
    if(!loaded.has(f.id)){
      const response=await fetch("/api/drafts/"+item.id+"/"+f.id,{cache:"no-store",
        headers:{...draftHeaders(space),"X-Telegram-Init-Data":tg?.initData||""}});
      if(!response.ok)throw Error("Не удалось получить файл. Откройте черновик ещё раз.");
      const blob=await response.blob();
      if(blob.size!==f.size)throw Error("Файл загрузился не полностью.");
      const file=new File([blob],f.name,{type:f.type,lastModified:f.lastModified});
      draftFileIds.set(file,{space,id:f.id,offset:file.size});loaded.set(f.id,file);
    }
    entry.file=loaded.get(f.id);
  }
  data.cloud={id:item.id,revision:result.revision,manual:result.manual,space};
  return data;
}
async function removeDraft(ref){
  const space=ref.space;
  if(!space||space!==catalog.draft_space)return;
  await api("drafts/remove",{id:ref.id,revision:ref.revision},draftHeaders(space));
  try{localStorage.removeItem("kroog.rev."+ref.id);}catch{}
}
function closeCompletedDraft(){
  const ref=currentDraft;currentDraft=null;
  if(ref&&!ref.manual){
    ref.deleted=true;
    draftJobs=draftJobs.then(()=>{if(ref.revision)return removeDraft(ref);}).catch(()=>{});
  }
}
let drawingDrafts=0,openingDraft=false;
async function renderDrafts(flush=true){
  if(openingDraft)return;
  const generation=++drawingDrafts,space=catalog?.draft_space;
  const box=$("draftSection"),list=$("myDrafts"),status=$("draftStatus");
  box.hidden=true;list.replaceChildren();status.textContent="";
  if(!space)return;
  try{
    if(flush)await builder?.flushAuto();
    if(generation!==drawingDrafts)return;
    const module=await studioModule();
    const local=[];
    for(const key of new Set([recoveryKey(),"manual:"+recoveryKey(),website?"auto:web":null,"last"])){
      if(!key)continue;
      const snapshot=await module.readDraft(key).catch(()=>null);
      if(snapshot&&(!snapshot.cloud?.space||snapshot.cloud.space===space&&!localRevision(snapshot)))
        local.push({local:key,date:snapshot.date/1000,idx:snapshot.idx,manual:!key.startsWith("auto:"),ref:snapshot.cloud?.id});
    }
    const result=await api("drafts",null,draftHeaders(space));
    if(generation!==drawingDrafts||space!==catalog.draft_space)return;
    const items=[...result.drafts,...local.filter(d=>!result.drafts.some(x=>x.id===d.ref))];
    box.hidden=!items.length;
    for(const item of items){
      const card=part(list,"article",""),stock=catalogStock(item.idx);
      if(stock&&Number.isInteger(stock.atlas)){
        const photo=part(card,"img","");photo.alt="";photo.loading="lazy";
        photo.src="/assets/previews/"+String(stock.atlas).padStart(2,"0")+".jpg";
      }
      part(card,"strong",stock?.name||"Черновик пластинки");
      const when=new Date(item.date*1000).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
      part(card,"small",[item.local?"На этом устройстве":item.telegram?"Telegram":"Сайт",when,
        item.manual?"Сохранён вручную":"Автосохранение"].join(" · "));
      if(item.tracks)part(card,"small","Треков в проекте · "+item.tracks);
      const note=part(card,"small","");note.setAttribute("role","status");
      const open=button(item.local?"Перенести в профиль":"Продолжить",async()=>{
        if(openingDraft||busy||resuming||preparing)return;
        openingDraft=true;open.disabled=true;note.textContent="Открываем черновик…";
        try{
          await builder?.flushAuto();
          await draftJobs;
          const project=item.local?await module.readDraft(item.local):await readSharedDraft(item,space,note);
          if(!project||space!==catalog.draft_space||document.body.dataset.panel!=="profile")return;
          if(item.local){
            if(!confirm("Сохранить этот черновик с музыкой и макетами в вашем профиле?")){note.textContent="";return;}
            if(!await syncDraft(project,true))throw Error("Профиль изменился.");
            project.cloud.revision=1;
          }
          if(!color||!catalog.colors.some(c=>c.stock>0))throw Error("Сейчас нет доступных цветов.");
          if(item.local)await module.deleteDraft(item.local);
          stopPick();extras=[];choosing=true;prepared={files:{},black:false};
          pendingProject=project;resuming=true;resetPromo();display("shop");
          choose(catalogStock(project.idx)?.stock>0?catalogStock(project.idx):catalog.colors.find(c=>c.stock>0),true);
        }catch(e){note.textContent=e.message;}
        finally{open.disabled=false;openingDraft=false;}
      });
      const forget=button("Удалить",async()=>{
        if(openingDraft||!confirm(item.local?"Удалить черновик с этого устройства?":"Удалить черновик из профиля на всех устройствах?"))return;
        forget.disabled=true;
        try{
          if(item.local)await module.deleteDraft(item.local);
          else{
            await removeDraft({...item,space});
            if(currentDraft?.id===item.id){currentDraft.deleted=true;currentDraft=null;}
            for(const k of [recoveryKey(),"manual:"+recoveryKey()]){
              const local=await module.readDraft(k).catch(()=>null);
              if(local?.cloud?.id===item.id)await module.deleteDraft(k);
            }
          }
          await checkResume(module);renderDrafts(false);
        }catch(e){note.textContent=e.message;forget.disabled=false;}
      });
      card.append(open,forget);
    }
    if(items.length)status.textContent="Черновики в профиле хранятся 30 дней с последнего изменения.";
  }catch(e){if(generation===drawingDrafts){box.hidden=false;status.textContent="Не удалось обновить черновики. Откройте профиль ещё раз.";}}
}

let hasRecovery=false,resuming=false;
function recoveryKey(){
 if(website)return catalog?.draft_space?"auto:web:"+catalog.draft_space:"auto:web";
 try{
  const user=tg?.initDataUnsafe?.user||JSON.parse(new URLSearchParams(tg.initData).get("user"));
  return user?.id?"auto:tg:"+user.id:null
 }catch{return null}
}
function showResume(value=hasRecovery){
 hasRecovery=value;
 $("resumeBuild").hidden=!hasRecovery||!choosing||!color||!!picking;
}
let resumeFromProfile=null,resumeGeneration=0,readingResume=false;
function localRevision(snapshot){
  if(!snapshot?.cloud)return 0;
  try{
    const [stamp,revision]=JSON.parse(localStorage.getItem("kroog.rev."+snapshot.cloud.id)||"[]");
    if(stamp===snapshot.date)return revision;
  }catch{}
  return snapshot.cloud.revision||0;
}
async function checkResume(module){
 const key=recoveryKey(),generation=++resumeGeneration,space=catalog.draft_space;
 if(!key)return;
 const local=await module.readDraft(key).catch(()=>null);
 if(generation!==resumeGeneration||key!==recoveryKey())return;
 resumeFromProfile=null;showResume(!!local);
 if(!space)return;
 const list=await api("drafts",null,draftHeaders(space)).catch(()=>null);
 if(!list||generation!==resumeGeneration||space!==catalog.draft_space||!choosing)return;
 const newest=list.drafts[0];
 const remote=local?.cloud&&list.drafts.find(x=>x.id===local.cloud.id);
 if(!local||remote&&remote.revision>localRevision(local)){
   resumeFromProfile=remote||newest;
   showResume(!!resumeFromProfile);
 }else if(local.cloud&&!remote&&localRevision(local)){
   resumeFromProfile=newest;
   showResume(!!newest);
 }
}
$("resumeBuild").onclick=async()=>{
 if(!color||resuming||preparing)return;
 resuming=true;$("resumeBuild").disabled=true;
 try{
   if(resumeFromProfile){
     readingResume=true;
     pendingProject=await readSharedDraft(resumeFromProfile,catalog.draft_space,$("status"));
     $("status").textContent="";
   }
   readingResume=false;
   if(!choosing||document.body.dataset.panel!=="shop")throw Error("Откройте черновик в профиле.");
   choose(color,true);
 }catch(e){
   readingResume=false;pendingProject=null;resuming=false;$("resumeBuild").disabled=false;$("status").textContent=e.message;
 }
};
function restoreItems(items,atlas){
 const wanted=catalogStock(atlas),first=wanted?.stock>0?wanted:color;
 const used=new Set([first.id]);
 let adjusted=first!==wanted;
 function count(c,n){
  if(Number.isInteger(n)&&n>=1&&n<=c.stock)return n;
  adjusted=true;return 1
 }
 $("qty").value=count(first,items?.[0]?.quantity??1);
 $("qty").max=first.stock;
 extras=[];
 for(const item of items?.slice(1)||[]){
  const c=catalog.colors.find(x=>x.id===item.color);
  if(!c||!c.stock||used.has(c.id)){adjusted=true;continue}
  used.add(c.id);extras.push({color:c.id,quantity:count(c,item.quantity)})
 }
 drawExtras();prices();requestId=null;
 return {atlas:stockIndex(first),adjusted}
}
// Only animate visible product surfaces. No delay on navigation or file decoding.
function growFrom(node,from){
 if(!node?.animate||!from?.width||from.bottom<=0||from.top>=innerHeight||matchMedia("(prefers-reduced-motion: reduce)").matches)return;
 const to=node.getBoundingClientRect();
 if(!to.width||to.bottom<=0||to.top>=innerHeight)return;
 const x=from.left+from.width/2-to.left-to.width/2,y=from.top+from.height/2-to.top-to.height/2;
 const scale=Math.max(.22,Math.min(3,Math.min(from.width,from.height)/Math.min(to.width,to.height)));
 node.animate([{transform:"translate("+x+"px,"+y+"px) scale("+scale+")",opacity:.55},
   {transform:"none",opacity:1}],{duration:260,easing:"cubic-bezier(.2,.75,.2,1)"});
}
function showReview(design){
 const area=$("orderReview"),expanded=[...area.querySelectorAll("details")].map(d=>d.open);
 area.replaceChildren();
 for(const k of [0,1]){
  const face=k?"B":"A",duration=design.info[k?"duration_b":"duration_a"];
  const section=document.createElement("section"),pair=document.createElement("figure");
  const heading=document.createElement("strong"),audio=document.createElement("small");
  heading.textContent="Сторона "+face;
  audio.textContent=duration?(design.info.audio_link?"В макете ":"Музыка ")+duration:design.info.audio_link?"По ссылке":"Без музыки";
  try{
   builder.reviewFace(k).forEach((canvas,i)=>{
    canvas.setAttribute("role","img");
    canvas.setAttribute("aria-label",i?(k?"Оборот конверта":"Лицо конверта"):"Пластинка "+face);
    pair.append(canvas)
   });
   section.append(pair)
  }catch{ /* Keep the summary available without canvas support. */ }
  section.append(heading,audio);
  const details=part(section,"details",""),tracks=builder.reviewTracks(k);
  details.open=!!expanded[k];
  part(details,"summary",tracks.length?"Треки и правки":"Изменить").setAttribute("aria-label","Изменить сторону "+face);
  if(design.info.audio_link){
   part(details,"small","В заказ уйдёт музыка по ссылке."+ (tracks.length?" Ниже — примерка.":""));
  }
  if(tracks.length){
   const list=part(details,"ol","");
   for(const track of tracks){
    const row=part(list,"li",track.name);
    part(row,"time",track.time);
   }
  }
  const actions=part(details,"div","");actions.className="sideActions";
  for(const [kind,title] of [["music","Музыка "+face],["label","Яблоко "+face],["sleeve",k?"Оборот конверта":"Лицо конверта"]]){
   actions.append(button(title,()=>returnToStudio(k,kind)));
  }
  area.append(section)
 }
}
function actionAmount(button,label,amount){
 button.textContent=label;
 if(amount && amount!=="—")part(button,"span",amount);
}
function mirrorTotal(){
 const amount=$("total").textContent;
 $("reviewAmount").textContent=amount;
 if(!busy)actionAmount($("submit"),"Оформить заказ",amount);
 refreshCheckout();
}
new MutationObserver(mirrorTotal).observe($("total"),{childList:true,subtree:true,characterData:true});

async function mountBuyer(){
  const node=$("studioHost"),next=$("toDelivery");
  try{
    if(!builder){
      next.disabled=true;$("buildStatus").textContent="Загружаем конструктор…";
      const {createStudio}=await studioModule();
      if(choosing||!color||builder)return;
      builder=createStudio(node,{syncDraft,useDraft,cloudEnabled:()=>Boolean(catalog?.draft_space),atlas:stockIndex(color),autoKey:recoveryKey(),items:lines,restoreItems,resume:showResume,
        legacy:catalog.colors.filter(c=>c.atlas==null).map(c=>({name:c.name,index:stockIndex(c)})),
        available:availableStock,change:changeStock,stock:catalogStock,restock:askRestock,animateProduct:growFrom,
        photo:atlas=>$("colors").querySelector('[data-id="'+catalogStock(atlas)?.id+'"] canvas'),
        stockOrder:()=>catalog.colors.filter(c=>c.stock>0).concat(catalog.colors.filter(c=>c.stock<=0)).map(stockIndex),
        costs:[money(catalog.label),money(catalog.sleeve)]});
    }else{
      builder.availability();builder.choose(stockIndex(color));
    }
    orderGuide.mount(node.shadowRoot);
    if(resuming){
      next.disabled=true;node.inert=true;
      try{await builder.resume(pendingProject)}
      catch{$("buildStatus").textContent="Не удалось открыть автосохранение. Попробуй ещё раз из «Черновика».";next.disabled=false;return}
      finally{pendingProject=null;node.inert=false;resuming=false;$("resumeBuild").disabled=false}
    }
    if(!$("buildStatus").textContent.startsWith("Тираж больше"))$("buildStatus").textContent="";
    next.disabled=false;
  }catch(error){
    resuming=false;$("resumeBuild").disabled=false;
    $("buildStatus").textContent="Не удалось загрузить конструктор. ";
    $("buildStatus").append(button("Повторить",mountBuyer));
    next.disabled=true;
  }
}
$("toDelivery").onclick=async()=>{
  if(!builder||preparing||resuming||busy||choosing)return;
  if(!$("form").reportValidity())return;
  if($("studioHost").shadowRoot.querySelector("dialog[open]"))return;
  preparing=true;
  $("studioHost").inert=true;$("toDelivery").disabled=$("addColor").disabled=true;
  $("buildStatus").textContent="Готовим заказ…";
  try{
    builder.flushAuto();
    const available=(!website||catalog.email_verified)?api("promo-codes").catch(()=>null):null;
    const design=await builder.apply();
    const fresh=await available;
    if(fresh?.codes){syncLinkState(fresh.linked,fresh.shared);offers(fresh.codes);}
    $("buildStatus").textContent="";
    if(!design||choosing||document.body.dataset.panel!=="shop")return;
    if(design.needsLink){
      $("studioHost").inert=false;
      builder.requestLink();
      return;
    }
    if(design.atlas!==stockIndex(color)||!availableStock(design.atlas))throw Error("Проверьте выбранный цвет.");
    if(!$("form").reportValidity())return;
    rememberView();
    const from=$("studioHost").shadowRoot.querySelector("#stage").getBoundingClientRect();
    prepared=design;requestId=null;$("orderStatus").textContent="";showReview(design);
    const music=Object.keys(design.tracks).length;
    $("orderRecap").textContent=[
      lines().map(x=>catalog.colors.find(c=>c.id===x.color).name+" × "+x.quantity).join(", ")+", "+(design.speed===45?"45":"33⅓")+" RPM",
      Object.keys(design.files).map(k=>ARTWORK_NAMES[k]).join(", "),
      !design.files.sleeve_front&&!design.files.sleeve_back?(design.black?"Чёрный":"Белый")+" конверт с окном":"",
      design.info.audio_link?"Музыка по ссылке":music?"Прикреплено треков: "+music:""
    ].filter(Boolean).join("\n");
    setStep(true);restoreView();
    if(!shopScroll.checkout&&(!website||catalog.email_verified))growFrom($("orderReview").querySelector("canvas"),from);
    if(website&&!catalog.email_verified)openMail();
    else if(!buyerMap)resetShipping();
    prices();
  }catch(e){$("buildStatus").textContent=e.message;}
  finally{preparing=false;$("studioHost").inert=false;$("toDelivery").disabled=$("addColor").disabled=false;}
};
function returnToStudio(k,kind){
  if(busy)return;
  rememberView();
  setStep(false);prices();restoreView();
  if(!kind)return;
  const target=$("studioHost").shadowRoot.querySelector(
    kind==="music"?"#music"+(k?"B":"A"):"#"+kind);
  target.scrollIntoView({block:"center",behavior:"instant"});
  target.focus({preventScroll:true});
  builder.editSide(k,kind);
}
$("toBuilder").onclick=()=>returnToStudio();
async function submitOrder(payload){
  const data={...payload,...prepared.info,window_sleeve:prepared.black?"black":"white"};
  const files=Object.entries({...prepared.files,...prepared.tracks});
  if(!files.length)return api("orders",data);
  const chunkSize=768*1024,total=files.reduce((sum,[,f])=>sum+f.size,0);
  if(total<=chunkSize&&new Blob([JSON.stringify(data)]).size<=16384){
    const form=new FormData();
    form.append("payload",JSON.stringify(data));
    for(const [key,file] of files)form.append(key,file,file.name);
    $("orderStatus").textContent=files.length===1?"Загружаем «"+files[0][1].name+"»…":"Загружаем файлы · "+files.length+"…";
    try{return await api("orders",form);}
    catch(e){if(e.status!==413)throw e;}
  }
  // Keep the last acknowledged offset for this exact set of files. A new
  // design replaces prepared. The server expires abandoned transfers in 30 min.
  const design=prepared;
  if(design.transfer&&Date.now()-design.transfer.updated>29*60000)delete design.transfer;
  const t=design.transfer||={id:crypto.randomUUID().replaceAll("-",""),positions:{},sent:0,updated:Date.now()};
  const upload={id:t.id,files:{}};
  for(const [key,file] of files){
    if(!file.size)throw Error("Пустой файл «"+file.name+"». Замените его в конструкторе.");
    upload.files[key]={name:file.name,size:file.size,type:file.type};
  }
  const progress=(key,file,retrying=false)=>{
    const show=n=>(n/1048576).toLocaleString("ru-RU",{maximumFractionDigits:1});
    const bytes=t.positions[key]||0;
    const status=file.name+" · "+Math.floor(bytes*100/file.size)+"% · Всего "+show(t.sent)+" из "+show(total)+" МБ";
    $("orderStatus").textContent=retrying?"Связь прервалась. Повторяем загрузку… "+status:status;
  };
  for(const [key,file] of files){
    progress(key,file);
    for(let offset=t.positions[key]||0;offset<file.size;offset+=chunkSize){
      const part=file.slice(offset,offset+chunkSize);
      const headers={"X-Upload-Id":upload.id,"X-Upload-Field":key,"X-Upload-Offset":String(offset)};
      if(!t.sent)headers["X-Upload-Start"]="1";
      let result;
      for(let attempt=0;;attempt++){
        try{result=await api("order-upload",part,headers);break;}
        catch(e){
          if(e.status===409)delete design.transfer;
          if((e.status&&e.status<500)||e.status===507||attempt>=3)throw e;
          progress(key,file,true);
          await new Promise(resolve=>setTimeout(resolve,750*2**attempt));
        }
      }
      if(result.offset!==offset+part.size)throw Error("Загрузка прервалась. Отправьте заказ ещё раз.");
      t.positions[key]=result.offset;t.sent+=part.size;t.updated=Date.now();progress(key,file);
    }
  }
  delete design.transfer;
  $("orderStatus").textContent="Проверяем файлы и оформляем заказ…";
  return api("orders",{...data,upload});
}
async function artBlob(id,key){
  const response=await fetch("/api/orders/"+id+"/artwork/"+key,{
    headers:{"X-Telegram-Init-Data":tg?.initData||""},cache:"no-store"});
  if(!response.ok)throw Error("Не удалось получить макет. Обновите заказ.");
  return response.blob();
}
$("form").addEventListener("reset",()=>{
  shopScroll.builder=shopScroll.checkout=shopScroll.catalog=0;
  $("form").hidden=true;extras=[];
  closeCompletedDraft();prepared={files:{},black:false};$("orderReview").replaceChildren();builder?.reset();setStep(false);
});
$("studioBack").onclick=()=>studioDialog.close();
// Use the SDK loaded after startup, even if the app originally booted from initData alone.
// A real same-origin attachment remains available if the host ignores the native request.
function telegramDownload(link,key,name,note){
  if(!/^[A-Za-z0-9_-]{43}$/.test(key)||!/^KROOG_[a-zA-Z0-9_]+\.[a-z0-9]+$/.test(name))
    throw Error("Не удалось подготовить файл. Откройте заказ ещё раз.");
  const url=location.origin+"/download/"+key+"/"+name;
  link.href=url;link.download=name;link.removeAttribute("target");
  link.rel="noreferrer";link.textContent="Скачать";
  let timer,active=true;
  const show=text=>{if(link.isConnected&&link.href===url)note.textContent=text;};
  const direct=()=>{
    active=false;clearTimeout(timer);
    show("Проверьте загрузки устройства. Файл доступен здесь 5 минут.");
    // No window.open or synthetic file picker. Leave the download attribute intact.
  };
  link.onclick=event=>{
    const app=window.Telegram?.WebApp;
    const origin="https://web.telegram.org";
    const response=event=>{
      if(event.origin!==origin||event.source!==window.parent)return;
      let value=event.data;
      try{if(typeof value==="string")value=JSON.parse(value);}catch{return;}
      if(value?.eventType==="file_download_requested")done(value.eventData?.status==="downloading");
    };
    const done=ok=>{
      if(!active)return;
      active=false;clearTimeout(timer);
      window.removeEventListener("message",response);
      if(!link.isConnected||link.href!==url)return;
      link.onclick=direct;
      link.textContent="Скачать напрямую";
      show(ok===true?"Telegram принял запрос. Проверьте загрузки устройства.":
           ok===false?"Загрузка в Telegram отменена. Можно скачать напрямую.":
           "Telegram не ответил. Нажмите «Скачать напрямую».");
    };
    if(!active){window.removeEventListener("message",response);direct();return;}
    const sdk=typeof app?.downloadFile==="function"&&app.isVersionAtLeast?.("8.0")!==false;
    // Some Web sessions launch from the signed URL before telegram.org's SDK loads.
    const web=window.parent!==window&&location.ancestorOrigins?.[0]===origin;
    if(sdk||web){
      show("Подтвердите скачивание в Telegram.");
      timer=setTimeout(()=>done(null),7000);
      try{
        const params={url,file_name:name};
        if(sdk)app.downloadFile(params,done);
        else{
          window.addEventListener("message",response);
          window.parent.postMessage(JSON.stringify({eventType:"web_app_request_file_download",eventData:params}),origin);
        }
        event.preventDefault();
        return;
      }catch{window.removeEventListener("message",response);clearTimeout(timer);}
    }
    direct();
  };
}
async function preparePDF(blob,kind,token,note){
  const size=768*1024;
  let key="";
  for(let offset=0;offset<blob.size;offset+=size){
    if(token!==pdfEpoch)return;
    note.textContent="Готовим скачивание · "+Math.floor(offset*100/blob.size)+"%";
    const part=blob.slice(offset,offset+size);
    const result=await api("print-export",part,{
      "X-Print-Kind":kind,"X-Print-Key":key,
      "X-Print-Offset":String(offset),"X-Print-Final":offset+part.size===blob.size?"1":"0"});
    if(result.offset!==offset+part.size)throw Error("Повторите подготовку файла.");
    key=result.key;
  }
  return key;
}
let pdfEpoch=0,pdfURL="";
function hidePDF(){
  pdfEpoch++;
  $("studioResult").hidden=true;$("pdfShare").onclick=null;
  const link=$("pdfDownload");
  link.onclick=null;link.removeAttribute("href");link.removeAttribute("target");link.removeAttribute("download");
  if(pdfURL)URL.revokeObjectURL(pdfURL);
  pdfURL="";studioFrame.inert=false;
}
$("pdfBack").onclick=hidePDF;
async function savePDF(k,make){
  const token=++pdfEpoch;
  studioFrame.inert=true;
  const note=$("pdfInfo"),link=$("pdfDownload"),share=$("pdfShare");
  link.hidden=share.hidden=true;note.textContent="Собираем PDF…";$("studioResult").hidden=false;
  let blob;
  // The studio creates its Blob in an iframe. Give it this window's prototype
  // so api() recognizes every slice as binary instead of serializing it as {}.
  try{blob=new Blob([await make()],{type:"application/pdf"});}
  catch{if(token===pdfEpoch)note.textContent="Не удалось собрать PDF. Попробуйте на компьютере.";return;}
  if(token!==pdfEpoch)return;
  const kind=k?"sleeve":"graphtec";
  const name=k?"KROOG_SLEEVE_594x650.pdf":"KROOG_LABELS_A4_Graphtec.pdf";
  const info=(k?"Конверт · 594 × 650 мм":"Яблоки · A4 · Graphtec")+" · 100%";
  note.textContent=info;
  if(navigator.canShare&&navigator.share){
    try{
      const file=new File([blob],name,{type:"application/pdf"});
      if(navigator.canShare({files:[file]})){
        share.hidden=false;share.onclick=()=>navigator.share({files:[file]}).catch(()=>{});
      }
    }catch{}
  }
  if(!website){
    const prepare=async()=>{
      link.hidden=true;
      try{
        const key=await preparePDF(blob,kind,token,note);
        if(token!==pdfEpoch)return;
        note.textContent=info;
        telegramDownload(link,key,name,note);
      }catch(e){
        if(token!==pdfEpoch)return;
        note.textContent="Не удалось подготовить скачивание. "+e.message;
        link.textContent="Повторить";link.href="#";
        link.onclick=event=>{event.preventDefault();prepare();};
      }
      link.hidden=false;link.focus();
    };
    return prepare();
  }
  link.textContent="Скачать";
  link.download=name;link.href=pdfURL=URL.createObjectURL(blob);link.hidden=false;link.focus();
}
studioDialog.onclose=()=>{
  if(studioDialog.open)return;
  hidePDF();
  studioEpoch++;studioFrame.onload=null;studioFrame.src="about:blank";
};
async function openStudio(order,quickPrint=null){
  hidePDF();
  const epoch=++studioEpoch,manager=Boolean(order),msg=$("studioMsg");
  const live=()=>studioDialog.open&&epoch===studioEpoch;
  studioFrame.style.visibility="hidden";
  msg.textContent="Открываем макеты…";studioDialog.showModal();
  try{
    const files={};
    if(manager){
      for(const key of Object.keys(ARTWORK_NAMES)){
        if(quickPrint!==null&&!key.startsWith(quickPrint?"sleeve_":"label_"))continue;
        const name=order.files?.[key]?.name;
        if(!name||!/[.](png|jpe?g)$/i.test(name))continue;
        const blob=await artBlob(order.id,key);
        if(!live())return;
        files[key]=new File([blob],name,{type:/png$/i.test(name)?"image/png":"image/jpeg"});
      }
    }
    const atlas=catalog.colors.find(c=>c.name===order.color)?.atlas;
    const speed=order.rpm,black=order.window_sleeve==="black";
    studioFrame.onload=async()=>{
      if(!live())return;
      try{
        const app=studioFrame.contentWindow.printStudio;
        const crops=Object.fromEntries(Object.keys(files).map(key=>[key,order.files[key].crop]));
        const print=await app.open({files,crops,atlas,speed,black,manager,savePDF,proof:!!order.proof});
        if(!live())return;
        msg.textContent=order.proof?"Пробная печать":"Заказ "+orderTag(order);
        studioFrame.style.visibility="visible";
        if(quickPrint!==null)await print(quickPrint);
      }catch{if(live())msg.textContent="Ошибка загрузки. Откройте конструктор заново.";}
    };
    studioFrame.inert=false;
    studioFrame.src="/assets/studio/index.html?v=108";
  }catch(e){if(live())msg.textContent=e.message;}
}

$("proof").onclick=async()=>{
  if(!catalog?.admin)return;
  try{await detail(0);}catch(e){$("ordersStatus").textContent=e.message;}
};
async function saveOrderFile(id,key,name,feedback){
  const link=document.createElement("a");
  if(website){
    link.href="/api/orders/"+id+"/artwork/"+key;
    link.download=name;
    document.body.append(link);link.click();link.remove();
    return;
  }
  feedback.textContent="Готовим скачивание…";
  const result=await api("order-download",{id,field:key});
  if(!feedback.isConnected)return;
  const status=document.createElement("span");
  feedback.replaceChildren(status,document.createTextNode(" "),link);
  telegramDownload(link,result.key,result.name,status);
  link.click();
}
let npdChallenge="",npdExpires=0,npdTimer=0,npdWait=0,npdVerifyWait=0;
function npdCountdown(seconds){
  const n=Math.max(0,Math.ceil(seconds)),pad=i=>String(i).padStart(2,"0");
  return (n>=3600?Math.floor(n/3600)+":":"")+pad(Math.floor(n/60)%60)+":"+pad(n%60);
}
function renderNpdWait(){
  clearTimeout(npdTimer);
  const panel=$("npdManager"),now=Date.now(),busy=!!panel.dataset.busy;
  if(!panel.open)return;
  const start=$("npdStart"),verify=$("npdVerify"),back=$("npdBack");
  if(npdChallenge&&now>=npdExpires&&!busy){
    loginNpd();
    $("npdNote").textContent="Время ввода кода истекло.";
    return;
  }
  const wait=Math.max(0,(npdWait-now)/1000),until=Math.max(0,(npdVerifyWait-now)/1000);
  start.disabled=busy||wait>0;
  start.textContent=wait?"Повторить через "+npdCountdown(wait):"Получить код из СМС";
  back.disabled=busy||wait>0;
  back.textContent=wait?"Новый код через "+npdCountdown(wait):"Запросить новый код";
  verify.disabled=busy||until>0;
  verify.textContent=until?"Ввод через "+npdCountdown(until):"Подключить «Мой налог»";
  $("npdClock").textContent=npdChallenge?"Код действует ещё "+npdCountdown((npdExpires-now)/1000):"";
  if(wait||until||npdChallenge)npdTimer=setTimeout(renderNpdWait,500);
}
const checkoutNames={yk:"ЮKassa",rk:"Робокасса",off:"выключено"};
let checkoutBusy=false,deviceTimer;
function clearDeviceCode(){
  clearTimeout(deviceTimer);
  $("deviceChallenge").hidden=true;
  $("deviceCode").value="";
  $("deviceCopy").textContent="Скопировать код";
}
function deviceStatus(d){
  const messages={login:"Войди в «Мой налог» в окне программы и открой «Выручку».",form:"Не удалось проверить форму продажи. Проверь окно программы.",seller:"ИНН в открытом кабинете не совпадает.",check:"Сверь платёж и чек. Затем перезапусти программу.",offline:"Программа закрыта."};
  $("deviceState").textContent=d.ready?"Готово · программа на связи, форма проверена.":!d.paired?"Устройство не подключено.":!d.online?"Устройство подключено. Запусти программу и проверь связь.":messages[d.problem]||"Проверяем подключение…";
  $("deviceState").classList.toggle("ready",!!d.ready);
  $("devicePair").hidden=!!d.paired;
  $("deviceForget").hidden=!d.paired;
  if(d.paired)clearDeviceCode();
}
function checkoutOptions(){
  const s=catalog.checkout,p=$("checkoutProvider").value,manual=$("checkoutReceipt").value==="external";
  const browser=$("checkoutReceipt").value==="browser";
  $("checkoutReceiptField").hidden=p!=="yk";
  $("checkoutConsent").hidden=p!=="yk";
  $("checkoutAck").required=p==="yk";
  $("checkoutAckText").textContent=manual?"Сразу после каждой оплаты проверю доход в «Моём налоге», оформлю чек, если его ещё нет, и прикреплю ссылку в заказе.":"Подтверждаю выпуск чеков для физлиц через «Мой налог». Другие сервисы не регистрируют этот доход повторно.";
  const hint=p==="yk"?(!s.merchant?"Сначала подключи рабочий магазин ЮKassa.":manual?"Оплату и комиссию запишем автоматически. За выпуск чека отвечаешь ты.":browser?(s.device?.ready?"Для чеков оставь программу включённой.":"Подключи программу в разделе «Авточеки на компьютере» и проверь связь."):!s.npd?"Если ФНС просит капчу, выбери авточек через браузер.":"При включении проверим магазин и доступ в ФНС."):
    p==="rk"&&!s.rk?"Робокасса недоступна. После активации проверь пароли и «Робочеки СМЗ» на сервере.":"";
  $("checkoutHint").textContent=hint;
  $("checkoutForm").querySelector("button").disabled=checkoutBusy||
    (p==="yk"&&(!s.merchant||(!manual&&(browser?!s.device?.ready:!s.npd))))||(p==="rk"&&!s.rk);
}
function drawCheckout(s){
  catalog.checkout=s;
  catalog.online_payment=s.ready;
  $("checkoutCurrent").textContent="Новые счета · "+checkoutNames[s.provider]+(s.provider==="yk"?(s.external?" · чек вручную":" · авточек"):"")+(s.provider!=="off"&&!s.ready?" · требуется настройка":"");
  $("ykTitle").textContent=s.merchant?"ЮKassa · "+s.merchant+" · заменить ключ":"Подключить ЮKassa";
  $("ykConnect").open=!s.merchant;
  $("ykMerchant").value=s.merchant||"";
  $("checkoutProvider").value=s.provider;
  $("checkoutReceipt").value=s.browser?"browser":s.external?"external":s.npd?"auto":"browser";
  deviceStatus(s.device||{});
  $("checkoutAck").checked=false;
  $("checkoutNpd").textContent=s.npd?"«Мой налог» подключён. При выборе авточеков проверим вход в ФНС.":"Для прямого входа по СМС открой «Мой налог». Если нужна капча, используй программу выше.";
  $("checkoutProblems").replaceChildren();
  for(const item of s.issues||[]){
    $("checkoutProblems").append(button(item.number+" · "+item.problem,()=>detail(item.ref).catch(e=>$("checkoutNote").textContent=e.message)));
  }
  checkoutOptions();
}
async function checkoutUpdate(data){
  if(checkoutBusy||!catalog?.admin||!catalog.checkout)return;
  checkoutBusy=true;
  const panel=$("checkoutSettings"),note=$("checkoutNote");
  const deviceOp=data.op.endsWith("_browser")||!!data.deviceRefresh;
  const wasProvider=$("checkoutProvider").value;
  if(deviceOp)$("deviceNote").textContent="Проверяем…";
  const controls=panel.querySelectorAll("button,input,select");
  for(const el of controls)el.disabled=true;
  note.textContent=data.op==="status"?"Обновляем…":"Проверяем настройки…";
  try{
    const s=await api("checkout",{...data,revision:catalog.checkout.revision});
    if(!catalog?.admin)return;
    const code=s.pair;
    delete s.pair;
    drawCheckout(s);
    if(deviceOp){
      $("deviceNote").textContent="";
      if(data.op!=="forget_browser"){
        $("checkoutProvider").value=s.merchant?"yk":wasProvider;
        $("checkoutReceipt").value="browser";
      }
    }
    if(code&&panel.open&&$("receiptBrowser").open){
      clearDeviceCode();
      $("deviceChallenge").hidden=false;
      $("deviceCode").value=code;
      deviceTimer=setTimeout(clearDeviceCode,600000);
    }
    if(data.op==="connect")$("checkoutProvider").value="yk";
    note.textContent=data.op==="connect"?"Рабочий магазин проверен. Выбери способ для новых счетов и нажми «Применить».":data.op==="select"?"Сохранено. Новые счета · "+checkoutNames[s.provider]+".":"";
  }catch(e){note.textContent=e.message;if(deviceOp)$("deviceNote").textContent=e.message;}
  finally{
    checkoutBusy=false;
    for(const el of controls)el.disabled=false;
    if(catalog?.checkout)checkoutOptions();
  }
}
$("checkoutSettings").addEventListener("toggle",()=>{
  if($("checkoutSettings").open)checkoutUpdate({op:"status"});
  else {$("ykKey").value="";clearDeviceCode();}
});
$("receiptBrowser").ontoggle=()=>{if(!$("receiptBrowser").open)clearDeviceCode();};
$("deviceOpen").onclick=()=>{
  $("checkoutSettings").open=$("receiptBrowser").open=true;
  $("receiptBrowser").scrollIntoView();
};
$("devicePair").onclick=()=>{clearDeviceCode();checkoutUpdate({op:"pair_browser"});};
$("deviceCheck").onclick=()=>checkoutUpdate({op:"status",deviceRefresh:true});
$("deviceForget").onclick=()=>{
  if(confirm("Отключить программу? Для незавершённых чеков потребуется сверка. Если программа нужна для ЮKassa, новые счета будут выключены."))checkoutUpdate({op:"forget_browser"});
};
$("deviceCopy").onclick=async()=>{
  try{await navigator.clipboard.writeText($("deviceCode").value);$("deviceCopy").textContent="Код скопирован";}
  catch{$("deviceCode").select();$("deviceNote").textContent="Скопируй выделенный код.";}
};
$("checkoutTax").onclick=()=>{
  $("npdManager").open=true;
  $("npdManager").scrollIntoView();
};
$("checkoutProvider").onchange=$("checkoutReceipt").onchange=()=>{$("checkoutAck").checked=false;checkoutOptions();};
$("ykForm").onsubmit=e=>{
  e.preventDefault();
  const key=$("ykKey").value.trim();
  $("ykKey").value="";
  if(!key.startsWith("live_")){
    $("checkoutNote").textContent="Укажи рабочий секретный ключ с префиксом live_.";
    return;
  }
  checkoutUpdate({op:"connect",merchant:$("ykMerchant").value.trim(),key});
};
$("checkoutForm").onsubmit=e=>{
  e.preventDefault();
  const provider=$("checkoutProvider").value;
  const yk=provider==="yk",manual=yk&&$("checkoutReceipt").value==="external";
  if(yk&&!$("checkoutAck").checked)return;
  const label=yk?(manual?" · чек оформляешь и прикрепляешь вручную":" · автоматический чек"):"";
  if(confirm("Новые счета · "+checkoutNames[provider]+label+". Сохранить выбор?"))
    checkoutUpdate({op:"select",provider,auto_receipt:yk&&!manual,external_receipt:manual,browser_receipt:yk&&$("checkoutReceipt").value==="browser"});
};
$("checkoutProfile").onclick=()=>{$("checkoutReturn").hidden=true;$("profileNav").click();};
$("checkoutClose").onclick=()=>{$("checkoutReturn").hidden=true;};
function resetNpd(){
  clearTimeout(npdTimer);
  npdChallenge="";npdExpires=0;
  $("npdPhoneForm").reset();$("npdCodeForm").reset();
  $("npdPhoneForm").hidden=$("npdCodeForm").hidden=$("npdControls").hidden=true;
  $("npdAccess").hidden=$("npdManual").hidden=$("npdHelp").hidden=true;
  $("npdConditions").textContent="";
  $("npdNote").textContent=$("npdClock").textContent="";
  $("npdIssues").replaceChildren();
}
function loginNpd(){
  clearTimeout(npdTimer);
  npdChallenge="";npdExpires=0;
  $("npdCodeForm").reset();$("npdCodeForm").hidden=true;
  $("npdNote").textContent=$("npdClock").textContent="";
  npdRequest("diagnose");
}
function showNpdLogin(options,explicit=false){
  const ready=options?.available===true;
  $("npdAccess").hidden=false;
  $("npdManual").hidden=ready;
  $("npdHelp").hidden=!ready;
  $("npdPhoneForm").hidden=!ready;
  if(!ready)$("npdPhoneForm").reset();
  const text=$("npdConditions");
  text.textContent=ready&&!explicit?"":options?.note||"Не удалось проверить условия входа. СМС не запрашивали.";
  text.hidden=!text.textContent;
}
function showChallenge(data){
  npdChallenge=data.challenge;
  npdExpires=Date.now()+1000*(data.expires_in||120);
  npdWait=Math.max(npdWait,npdExpires);
  $("npdPhoneForm").reset();$("npdPhoneForm").hidden=true;
  $("npdAccess").hidden=true;
  $("npdHelp").hidden=false;
  $("npdCodeForm").hidden=false;
  $("npdNote").textContent="ФНС приняла запрос. Введи код здесь. В чат его не отправляй.";
}
async function npdRequest(op,params={}){
  const panel=$("npdManager"),note=$("npdNote");
  if(!catalog?.admin||panel.dataset.busy||(op==="start"&&($("npdPhoneForm").hidden||npdWait>Date.now()))||
      (op==="verify"&&(!npdChallenge||npdVerifyWait>Date.now()||npdExpires<=Date.now())))return;
  panel.dataset.busy="1";
  if(op==="diagnose"){
    $("npdAccess").hidden=$("npdConditions").hidden=false;
    $("npdConditions").textContent="Проверяем условия входа…";
  }else if(op==="status"){
    $("npdState").textContent="Проверяем настройки…";
    note.textContent="";
  }else note.textContent="Подожди…";
  panel.querySelectorAll("button").forEach(b=>b.disabled=true);
  try{
    const data=await api("npd",{op,...params});
    if(!panel.open||!catalog?.admin)return;
    if(op==="diagnose"){showNpdLogin(data,true);return;}
    if(op==="start"){
      showChallenge(data);
      $("npdCode").focus();return;
    }
    resetNpd();
    npdWait=Date.now()+(data.sms?.wait||0)*1000;
    npdVerifyWait=Date.now()+(data.verification?.wait||0)*1000;
    $("npdState").textContent=data.connected?"Наличные и другие оплаты · авточеки включены":"Наличные и другие оплаты · авточеки выключены";
    $("npdControls").hidden=!data.connected;
    $("npdHelp").hidden=!data.connected;
    if(!data.connected&&!data.challenge)showNpdLogin(data.login);
    $("rkStatus").textContent=data.rk;
    if(catalog?.checkout&&["check","verify","disconnect"].includes(op))checkoutUpdate({op:"status"});
    if(data.challenge)showChallenge(data);
    else if(op==="check"||op==="verify")note.textContent="ФНС подтвердила вход. Чек не создавался.";
    else if(!data.connected&&data.login?.available&&data.sms?.wait)note.textContent=data.sms.note;
    for(const item of data.problems){
      $("npdIssues").append(button(item.number+" · "+item.note,()=>detail(item.id).catch(e=>note.textContent=e.message)));
    }
  }catch(e){
    if(!panel.open||!catalog?.admin)return;
    if(op==="status")$("npdState").textContent="Не удалось загрузить настройки.";
    if(e.smsUnavailable){
      note.textContent=e.message;
      showNpdLogin({available:false,note:"Запрос кода приостановлен. Можно проверить условия входа без СМС."});
      return;
    }
    if(op==="diagnose"){
      showNpdLogin({available:false,note:e.message+(e.retryAfter>0?" Обновить через "+npdCountdown(e.retryAfter)+".":"")});
      return;
    }
    note.textContent=e.message;
    if(e.retryAfter>0){
      const until=Date.now()+1000*e.retryAfter;
      if(op==="start")npdWait=until;
      else if(op==="verify")npdVerifyWait=until;
      else note.textContent+=" Повтори через "+npdCountdown(e.retryAfter)+".";
    }
  }finally{
    $("npdCode").value="";delete panel.dataset.busy;
    panel.querySelectorAll("button").forEach(b=>b.disabled=false);
    renderNpdWait();
  }
}
$("npdDiagnose").onclick=()=>npdRequest("diagnose");
$("npdManager").ontoggle=()=>{
  if($("npdManager").open)npdRequest("status");else resetNpd();
};
$("npdPhoneForm").onsubmit=e=>{e.preventDefault();npdRequest("start",{phone:$("npdPhone").value});};
$("npdCodeForm").onsubmit=e=>{
  e.preventDefault();
  npdRequest("verify",{code:$("npdCode").value,challenge:npdChallenge,manual_only:$("npdConfirm").checked});
};
$("npdAgain").onclick=$("npdBack").onclick=loginNpd;
$("npdCheck").onclick=()=>npdRequest("check");
$("npdOff").onclick=()=>{
  if(confirm("Удалить доступ к кабинету ФНС с сервера? Новые ручные оплаты останутся без автоматических чеков."))npdRequest("disconnect");
};
function bankReader(){
  return website && catalog?.admin && document.documentElement.dataset.kroogChecks==="1";
}
function bankDate(o){
  return new Date(o.paid_at?o.paid_at*1000:Date.now()).toLocaleDateString("ru-RU",{timeZone:"Europe/Moscow"});
}
async function matchBankReceipt(o,preview=false){
  if(!bankReader())throw Error("Открой сайт в Chrome с расширением «Круг · Чеки».");
  const day=bankDate(o), amount=Math.round(o.total*100), id=crypto.randomUUID();
  const dialog=document.createElement("dialog");dialog.className="bank-match";
  const heading=part(dialog,"h2",preview?"Проверка без отправки":o.provider==="yk"&&o.paid?"ЮKassa · готовый чек":"Перевод на Сбер");
  heading.id="bankMatchTitle";dialog.setAttribute("aria-labelledby",heading.id);
  part(dialog,"p",orderTag(o)+" · "+money(o.total)+" · "+day);
  const note=part(dialog,"p","Ищем чек в «Моём налоге»…");note.setAttribute("role","status");
  const close=button("Закрыть",()=>dialog.close());
  dialog.append(close);document.body.append(dialog);dialog.showModal();
  return new Promise(resolve=>{
    let result=null, timer;
    function cleanup(){clearTimeout(timer);window.removeEventListener("kroog-check-result",receive);}
    dialog.onclose=()=>{cleanup();dialog.remove();resolve(result);};
    async function receive(event){
      const data=event.detail;
      if(data?.id!==id||!dialog.open)return;
      cleanup();
      try{
        if(data.error)throw Error(data.error);
        if(data.amount!==amount||data.day!==day||!/^https:\/\/lknpd\.nalog\.ru\/api\/v1\/receipt\/[0-9]{12}\/[a-zA-Z0-9_-]{6,64}\/print$/.test(data.link)||
           !/^data:image\/png;base64,/.test(data.image)||data.image.length>3500000)throw Error("Не удалось проверить чек.");
        const link=data.link;
        const check=document.createElement("img");check.src=data.image;check.alt="Чек из «Моего налога»";
        await check.decode();
        if(!dialog.open)return;
        if(preview){
          const test=await api("orders/"+o.id+"/receipt",{op:"preview_bank",amount,link});
          if(!dialog.open)return;
          note.textContent="Найден чек за эту дату на сумму заказа. Канал отправки — "+test.channel+". Сверь чек ниже. Заказ не изменён, клиенту ничего не отправлено.";
          close.before(check);return;
        }
        note.textContent="Сверь время, сумму и покупателя. Подтверди, только если деньги поступили и это чек по этому заказу.";
        const approve=button("Оплачено · отправить чек "+(o.user_id>0?"в Telegram":"на почту"),event=>{
          if(!event.isTrusted)return;
          result={link,amount,checked:true};dialog.close();
        });
        approve.className="action";
        close.before(check,approve);close.textContent="Отмена";
      }catch(e){note.textContent=e.message;}
    }
    window.addEventListener("kroog-check-result",receive);
    timer=setTimeout(()=>{cleanup();note.textContent="Нет ответа. Проверь вход в «Мой налог» в этом профиле Chrome.";},30000);
    window.dispatchEvent(new CustomEvent("kroog-check-find",{detail:{id,amount,day,preview}}));
  });
}
function bankReceipt(check,o){
  const form=part(check,"div","");
  form.className="bank-receipt";
  const input=part(form,"input","");
  input.type="url";input.maxLength=255;input.autocomplete="off";
  input.placeholder="Ссылка на готовый чек ФНС";
  input.setAttribute("aria-label",input.placeholder);
  const preview=part(form,"a","Сверить чек в ФНС");
  preview.target="_blank";preview.rel="noopener noreferrer";preview.hidden=true;
  const target=o.user_id>0?"в бот":"на почту";
  const send=button("Отправить готовый чек "+target,async()=>{
    const link=input.value.trim();
    if(send.disabled||preview.hidden||preview.href!==link)return;
    if(!confirm("Проверь, что это действующий чек по заказу "+orderCode(o.id)+" на "+money(o.total)+". Отправить его клиенту "+target+"?"))return;
    send.disabled=true;input.disabled=true;
    try{
      await api("orders/"+o.id+"/receipt",{op:o.fiscal?.source==="yk"?"send_yk":"send_sber",link,checked:true,amount:Math.round(o.total*100)});
      await detail(o.id);
    }catch(e){status.textContent=e.message;input.disabled=send.disabled=false;}
  });
  form.append(send);send.disabled=true;
  const status=part(form,"small","");status.setAttribute("role","status");
  input.oninput=()=>{
    const url=input.value.trim();
    const ok=/^https:\/\/lknpd\.nalog\.ru\/api\/v1\/receipt\/[0-9]{12}\/[a-zA-Z0-9_-]{6,64}\/print$/.test(url);
    send.disabled=preview.hidden=!ok;
    if(ok)preview.href=url;else preview.removeAttribute("href");
    status.textContent=url&&!ok?"Скопируй прямую ссылку из «Моего налога».":"";
  };
}
function fiscalPanel(root,o,count=0){
  const f=o.fiscal;
  const label=f?.state==="sent"?"Чек отправлен "+(o.user_id>0?"в бот":"на почту"):f?.note||"Чек";
  const check=part(root,"details","");check.className="order-details";
  part(check,"summary",label+" · "+money(o.total));
  const note=part(check,"p","");
  note.textContent=f?.sber?
    (f.link?"Перевод на Сбер. К заказу привязан готовый чек.":"Сверь авточек в Сбере или «Моём налоге». Чтобы отправить его клиенту через «Круг», вставь ссылку из «Моего налога». Новый чек здесь не создаётся."):
    f?.source==="yk"&&o.external_receipt?(f.link?"ЮKassa · прикреплён готовый чек.":"Проверь доход в «Моём налоге». Если чека ещё нет, сразу выдай его физлицу на полную сумму заказа без вычета комиссии. Прикрепи ссылку ниже.") :
    f?.source==="yk"?"ЮKassa · чек для физлица через «Мой налог» на полную сумму заказа.":
    f?.source==="rk"||(o.provider!=="yk"&&o.rk_state==="paid")?
    "Чек создаёт Робокасса. Письмо направляется на адрес из платёжной формы. Повторно доход не регистрируем.":
    f?"Ручная оплата. Чек для физлица.":"На момент оплаты авточеки не были подключены. Проверь продажу в «Моём налоге».";
  if(f?.state==="review"){
    check.open=true;
    part(check,"p","Подтверждение ФНС не получено. Проверь продажи перед любым ручным оформлением. Сверка только ищет уже созданный чек.");
  }
  const link=part(check,"a",f?.link?"Открыть чек ↗":"Открыть «Мой налог» ↗");
  link.href=f?.link||"https://lknpd.nalog.ru/";link.target="_blank";link.rel="noopener noreferrer";
  if(f?.source==="yk"&&!f.link&&["external","auth","review"].includes(f.state)){
    check.open=true;
    if(f.state==="auth")part(check,"p","Проверь продажи в ФНС. Если чек уже есть, прикрепи ссылку вместо повторного выпуска.");
    if(bankReader())check.append(button("Найти готовый чек и отправить",async()=>{
      try{
        const receipt=await matchBankReceipt(o);
        if(!receipt||!check.isConnected)return;
        await api("orders/"+o.id+"/receipt",{op:"send_yk",...receipt});
        await detail(o.id);
      }catch(e){note.textContent=e.message;}
    }));
    bankReceipt(check,o);
  }else if(bankReader()&&!f?.link&&(!f||f.state==="sber")&&!["paid","review"].includes(o.rk_state)){
    const retry=!!f?.sber;
    const search=button(retry?"Найти чек и отправить":"Проверить чек без отправки",async()=>{
      if(search.disabled)return;
      search.disabled=true;
      try{
        const receipt=await matchBankReceipt(o,!retry);
        if(!receipt||!check.isConnected)return;
        await api("orders/"+o.id+"/receipt",{op:"send_sber",...receipt});
        await detail(o.id);
      }catch(e){note.textContent=e.message;}
      finally{search.disabled=false;}
    });
    search.dataset.bankFind="1";check.append(search);
    note.textContent=retry?"«Круг» найдёт готовый чек в «Моём налоге». Новый чек не создаётся.":"Можно проверить поиск чека на дату оплаты. Проверка не создаст чек и не отправит его клиенту.";
  }else if(f?.sber&&f.state==="sber"&&!f.link)bankReceipt(check,o);
  function act(text,op,confirmText){
    const b=button(text,async()=>{
      if(confirmText&&!confirm(confirmText))return;
      b.disabled=true;
      try{await api("orders/"+o.id+"/receipt",{op});await detail(o.id);}
      catch(e){note.textContent=e.message;b.disabled=false;}
    });check.append(b);
  }
  if(f?.link&&["sent","failed","provider"].includes(f.state))
    act("Отправить чек ещё раз","resend","Отправить клиенту тот же чек? Новый чек не создастся.");
  if(!f?.link&&o.npd_enabled&&["review","provider"].includes(f?.state))act("Сверить с ФНС","lookup");
  if(f?.state==="auth"&&o.npd_enabled)act("Продолжить выпуск","resume","Проверь, что эта оплата не зарегистрирована вручную. Продолжить?");
  if(count<30&&["queued_browser","filling_browser","issuing_browser","new","issuing","lookup","deliver","sending"].includes(f?.state)){
    setTimeout(async()=>{
      if(!check.isConnected||$("receipt").hidden||!catalog?.admin)return;
      try{
        const fresh=await api("orders/"+o.id);
        if(!check.isConnected||$("receipt").hidden||!fresh.fiscal)return;
        const holder=document.createDocumentFragment();
        fiscalPanel(holder,fresh,count+1);
        if(check.open)holder.firstChild.open=true;
        check.replaceWith(holder);
      }catch{}
    },count<4?2600:15000);
  }
}

function printFiles(o){
  const root=$("receiptFiles");root.replaceChildren();
  const files=o.files||{},keys=Object.keys(files);
  const number=o.proof?"PRINT02":orderCode(o.id),rows=[
    ["label_a","Яблоко A"],["label_b","Яблоко B"],
    ["sleeve_front","Конверт A"],["sleeve_back","Конверт B"],
    ["audio_a","Музыка A"],["audio_b","Музыка B"]
  ];
  if(o.comment){
    const note=part(root,"details","");note.className="buyer-note";
    part(note,"summary","Пожелания заказчика");
    part(note,"p",o.comment);
    note.open=o.comment.length<=150;
  }
  const ready=part(root,"div","");ready.className="order-pdfs";
  for(const [k,faces] of [["label_a","label_b"],["sleeve_front","sleeve_back"]].entries()){
    const present=faces.filter(f=>files[f]);
    if(!present.length||!present.every(f=>/\.(png|jpe?g)$/i.test(files[f].name)))continue;
    const b=button(k?"Конверт · PDF":"Яблоки · PDF",()=>openStudio(o,k));
    b.className="studio-button";ready.append(b);
  }
  if(files.sleeve_front||files.sleeve_back){
    const guide=part(root,"details","");guide.className="order-details";
    part(guide,"summary","Как вырезать и согнуть конверт");
    part(guide,"p","Печатай в масштабе 100% без подгонки. Измерь обе шкалы по 100 мм. Совмести линейку с вершинами чёрных треугольников. Прямые края можно резать в любом порядке.");
    part(guide,"p","На стороне без клапанов остановись у ступеньки. Клапаны вырежи по сплошной линии. Приложи к упорам доски сторону без клапанов.");
    part(guide,"p","Без доски перенеси центральный сгиб по пунктиру до резки. После обрезки он проходит в 10 мм от линии между крестиками в сторону панели без клапанов. Для каждого клапана совмести вершины двух пустых ромбов со стороны обложки.");
  }
  const grid=part(root,"div","");grid.className="order-downloads";
  grid.setAttribute("aria-label","Скачать материалы заказа");
  const feedback=part(root,"small","");feedback.role="status";feedback.className="download-note";
  for(const [field,title] of rows){
    if(o.proof&&field.startsWith("audio"))continue;
    const music=field.startsWith("audio"),side=field.endsWith("_b")?1:0;
    const entries=music?keys.filter(k=>/^audio_[ab]_\d{2}$/.test(k)&&k.startsWith(field+"_")).sort():files[field]?[field]:[];
    const zip=entries.length>1,folder=music&&!entries.length&&/^https:\/\//i.test(o.audio_link||"");
    const key=zip?field:entries[0],file=files[key];
    const available=!!(file||zip||folder);
    const b=button("",async()=>{
      if(folder){window.open(o.audio_link,"_blank","noopener,noreferrer");return;}
      b.disabled=true;feedback.textContent="";b.setAttribute("aria-busy","true");
      try{
        const name=zip?"KROOG_"+number+"_"+title.slice(-1)+".zip":
          music?file.name:"KROOG_"+number+"_"+field+"."+file.name.split(".").pop();
        await saveOrderFile(o.id,key,name,feedback);
      }catch(e){if(e.name!=="AbortError")feedback.textContent=e.message;}
      finally{b.disabled=false;b.removeAttribute("aria-busy");}
    });
    b.disabled=!available;b.dataset.file=field;
    b.setAttribute("aria-label",available?(folder?"Открыть папку · ":"Скачать · ")+title:title+" · нет файла");
    const label=part(b,"span",title);
    const info=folder?"Открыть папку":!available?"Нет файла":music?
      [zip?entries.length+" в ZIP":file.name.split(".").pop().toUpperCase(),o.durations?.[side]].filter(Boolean).join(" · "):
      file.name.split(".").pop().toUpperCase();
    part(label,"small",info);
    if(available)part(b,"span",folder?"↗":"↓").setAttribute("aria-hidden","true");
    grid.append(b);
  }
  if(o.proof){
    const b=button("Открыть в конструкторе",()=>openStudio(o));
    b.className="secondary";root.append(b);
    return;
  }
  const more=part(root,"details","");more.className="order-details";
  part(more,"summary","Детали заказа и печать");
  if(keys.some(k=>ARTWORK_NAMES[k]&&/[.](png|jpe?g)$/i.test(files[k].name))){
    const b=button("Открыть в конструкторе",()=>openStudio(o));b.className="studio-button";more.append(b);
    if(keys.some(k=>files[k].crop))part(more,"small","Кнопки скачивают оригиналы. В PDF для печати применяется кадрирование заказчика.");
  }
  const extra=part(more,"p","");extra.id="orderInfo";
  if(o.paid&&!o.cancelled&&!o.personal_erased_at&&o.total>0)fiscalPanel(root,o);
}

$("rpmFaqLink").onclick=()=>{
  display("faq");
  $("faqSpeed").querySelector("details").open=true;
  requestAnimationFrame(()=>$("faqSpeed").scrollIntoView({block:"start",behavior:"auto"}));
};
for(const opener of document.querySelectorAll(".support-open")){
  opener.onclick=()=>$("supportDialog").showModal();
}
$("supportClose").onclick=()=>$("supportDialog").close();
$("supportTelegram").onclick=event=>{
  if(tg?.openTelegramLink){event.preventDefault();tg.openTelegramLink(event.currentTarget.href);}
};

$("orderComment").oninput=()=>{
  const input=$("orderComment"),chars=Array.from(input.value);
  if(chars.length>5000)input.value=chars.slice(0,5000).join("");
  $("commentCount").textContent=Math.min(chars.length,5000)+" / 5000";
};
if(website){
  $("extraContact").maxLength=64;
  $("extraContact").placeholder="@username или +7…";
  $("extraHelp").textContent="Оставьте свой Telegram или телефон, если так удобнее обсудить заказ.";
}
$("extraContact").oninput=()=>{
  const input=$("extraContact"),value=input.value.trim();
  const phone=value.length<=64&&/^\+?[0-9]{7,15}$/.test(value.replace(/[ ()-]/g,""));
  const alternative=website
    ? /^(?:@|(?:https:\/\/)?t\.me\/)?[A-Za-z][A-Za-z0-9_]{4,31}\/?$/.test(value)
    : value.split("@")[0].length<=64&&/^[a-zA-Z0-9_+%-]+(?:\.[a-zA-Z0-9_+%-]+)*@(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$/.test(value);
  input.setCustomValidity(!value||phone||alternative?"":website?"Укажите @username в Telegram или телефон с кодом страны.":"Укажите почту или телефон с кодом страны.");
};
$("form").addEventListener("reset",()=>{
  $("commentCount").textContent="0 / 5000";
  $("extraContact").setCustomValidity("");
});
$("form").oninput=event=>{
  if(event.target.id==="studioHost")return;
  if($("builderStep").contains(event.target))builder?.saveSoon();
  if(event.target.name==="pickupPayment"){requestId=null;showPickupPayment();return;}
  requestId=null;promoEpoch++;
  if(["contact","mailCode","orderConsent","captchaInput","extraContact","orderComment"].includes(event.target.id))return;

  if(event.target.id==="promoCode"){activePromo=null;autoPromo=false;}
  if(!activePromo) $("promoMessage").textContent="";
  prices();
};
$("minus").onclick=()=>{$("qty").stepDown();requestId=null;prices();builder?.saveSoon();};
$("plus").onclick=()=>{$("qty").stepUp();requestId=null;prices();builder?.saveSoon();};
$("form").onsubmit=async e=>{
  e.preventDefault();if (!color || busy) return;
  if($("checkoutStep").hidden)return $("toDelivery").click();
  if(website && !catalog.email_verified)return openMail();
  if(goToProblem())return;
  if(!prepared.speed||prepared.atlas!==stockIndex(color)){
    setStep(false);mountBuyer();return;
  }
  busy=true;refreshCheckout();$("submit").disabled=true;
  $("submit").textContent="Оформляем…";$("orderStatus").textContent="Отправляем заказ…";
  try {
    requestId ||= crypto.randomUUID();
    if ($("promoCode").value.trim() && activePromo?.code !== $("promoCode").value.trim().toUpperCase()) {
      if(!await applyPromo()){
        $("promoEntry").open=true;$("orderStatus").textContent=$("promoMessage").textContent;
        $("promoCode").focus();return;
      }
      $("orderStatus").textContent="Проверьте сумму и доставку после применения промокода.";return;
    }
    const payload = {...orderPayload(),contact:$("contact").value,consent_version:$("orderConsent").checked ? $("orderConsent").value : null,request_id:requestId,
      rpm:prepared.speed};
    if($("orderComment").value.trim())payload.comment=$("orderComment").value.trim();
    if($("extraContact").value.trim())payload.extra_contact=$("extraContact").value.trim();
    payload.carrier=$("shippingMode").value;
    if(!usingPickup()){
      if(!ozSelection)throw Error("Выберите пункт выдачи на карте или самовывоз.");
      if(needsRecipient()){
        if(!buyerRate||!$("buyerPermit").checked)throw Error("Рассчитайте доставку перед оформлением.");
        payload.oz_quote=buyerRate.token;
      }else{
        if(!buyerRate?.token)throw Error("Дождитесь расчёта доставки СДЭК или выберите другой пункт.");
        payload.cdek_point=ozSelection.code;
        payload.cdek_quote=buyerRate.token;
      }
    }
    if(!lastQuote){
      const q=await api("quote",orderPayload());lastQuote=q;showPickupPayment();
      $("reserveInfo").textContent=conditions(q);
      if(!confirm(conditions(q)+" Итого "+money(buyerRate?(buyerRate.goods+buyerRate.fee)/100:q.total)+". Оформить заказ?"))return;
    }
    if(usingPickup()&&lastQuote.total>0){
      if($("pickupOnline").checked&&!$("pickupOnline").disabled)payload.pickup_payment="online";
      else if($("pickupCash").checked)payload.pickup_payment="cash";
      else throw Error("Выберите способ оплаты самовывоза.");
    }
    payload.reserve_hours=lastQuote.reserve_hours;
    if(payload.carrier!==$("shippingMode").value||(!usingPickup()&&buyerRate?.token!==(payload.oz_quote||payload.cdek_quote)))
      throw Error("Повторите расчёт доставки.");
    payload.expected_total=usingPickup()?lastQuote.total:(buyerRate.goods+buyerRate.fee)/100;
    $("checkoutStep").disabled=true;
    const result=await submitOrder(payload);
    const orderEmail=$("contact").value;
    if(result.cancelled)throw Error("Этот заказ уже отменён.");
    extras=[];
    display("receipt");$("receiptTitle").textContent="Заявка "+orderCode(result.id);
    $("receiptText").textContent=(website?"Заказ оформлен.\n\nМенеджер напишет на почту, чтобы согласовать материалы, оплату и получение заказа.":"Заказ оформлен.\n\nМенеджер свяжется с вами в Telegram для согласования деталей и оплаты.")+"\n\n"+(result.paid?"Оплата подтверждена.":(result.reserved?"Резерв до ":"Без резерва. Заявка действует до ")+new Date(result.expires_at*1000).toLocaleString("ru-RU")+".");
    if(payload.cdek_point)$("receiptText").textContent+="\n"+$("buyerAddress").textContent;
    if(usingPickup()){
      const method=pickupPaymentName(payload.pickup_payment);
      $("receiptText").textContent+="\nСамовывоз · "+money(payload.expected_total)+(method?"\n"+method:"");
    }
    else $("receiptText").textContent+="\n"+carrierName(payload)+" · "+money(payload.expected_total)+" с доставкой.";
    $("cancelOrder").hidden=true;$("sberPaid").hidden=$("markPaid").hidden=true;$("receiptFiles").replaceChildren();requestId=null;$("form").reset();resetShipping();if(website)$("contact").value=orderEmail;resetPromo();
  } catch(error) {
    if(website && /Подтвердите .*почту/i.test(error.message)){catalog.email_verified=false;syncLogin();openMail();}
    if(/промокод/i.test(error.message)) {
      activePromo=null;autoPromo=false;promoEpoch++;$("promoEntry").open=true;
      $("promoMessage").textContent=error.message;
    }
    lastCdek=null;prices();$("orderStatus").textContent=error.message+" Если заказ уже был принят, повторная попытка с той же формой не создаст дубль.";
  }
  finally {busy=false;$("checkoutStep").disabled=$("checkoutStep").hidden;$("submit").disabled=false;mirrorTotal();if(document.body.dataset.panel==="receipt")$("orderStatus").textContent="";}
};
let inquiriesCursor = null, inquiriesLoading = false;
async function loadInquiries(reset=true) {
  if (!catalog?.admin || inquiriesLoading) return;
  inquiriesLoading=true;
  $("inquiriesRefresh").disabled=true;$("inquiriesMore").disabled=true;
  try {
    const result=await api("inquiries"+(!reset && inquiriesCursor ? "?before="+inquiriesCursor : ""));
    if (reset) $("inquiriesList").replaceChildren();
    for (const q of result.inquiries) {
      const row=document.createElement("div");row.className="journal-row";
      const info=document.createElement("div");
      const title=document.createElement("strong");title.textContent="№"+q.id+" · "+q.color;
      const sub=document.createElement("small");sub.textContent=q.contact+" · "+q.created_at+" · "+(q.arrival==null?"Ручная связь":q.arrival?"Уведомление отправлено":"Ждёт поступления");
      info.append(title,sub);
      const remove=button("Удалить",async()=>{
        if(!confirm("Удалить обработанный запрос №"+q.id+"?"))return;
        remove.disabled=true;
        try {await api("inquiries/"+q.id+"/delete",{});await loadInquiries();}
        catch(e){$("inquiriesStatus").textContent=e.message;remove.disabled=false;}
      });
      row.append(info,remove);$("inquiriesList").append(row);
    }
    $("inquiriesCount").textContent=result.count?String(result.count):"";
    inquiriesCursor=result.next_before;
    $("inquiriesMore").hidden=!inquiriesCursor;
    $("inquiriesStatus").textContent=$("inquiriesList").children.length ? "" : "Запросов пока нет.";
  } catch(e) { $("inquiriesStatus").textContent=e.message; }
  finally {inquiriesLoading=false;$("inquiriesRefresh").disabled=false;$("inquiriesMore").disabled=false;}
}
$("inquiriesRefresh").onclick=()=>loadInquiries();
$("inquiriesMore").onclick=()=>loadInquiries(false);
const printQueue=(()=>{
  let items=[],working=false,file=null;
  const panel=$("printManager"), mode=$("batchMode"), list=$("batchList"), status=$("batchStatus");
  const names={cdek:"СДЭК",pickup:"Самовывоз",ozon:"Ozon",postal:"Почта России"};
  const inputs=()=>Array.from(list.querySelectorAll("input"));
  const chosen=()=>inputs().filter(x=>x.checked).map(x=>x.value);
  function controls(){
    const n=chosen().length;
    $("batchPdf").textContent="Скачать PDF · "+n;
    $("batchPdf").disabled=$("batchMark").disabled=working||!n;
    $("batchSelect").textContent=n?"Снять выбор":"Выбрать ненапечатанные";
    $("batchSelect").disabled=working||!inputs().length;
    $("batchShare").hidden=!file;
  }
  function clear(){file=null;status.textContent="";controls();}
  async function run(action){
    if(working)return;
    working=true;
    panel.querySelectorAll("button,input,select").forEach(x=>x.disabled=true);
    try{await action();}
    catch(e){status.textContent=e.message;}
    finally{
      working=false;
      panel.querySelectorAll("button,input,select").forEach(x=>x.disabled=false);
      controls();
    }
  }
  function draw(){
    list.replaceChildren();
    clear();
    const work=mode.value==="work";
    $("batchInfo").textContent=work?
      "По одной этикетке на заказ в очереди производства. QR-код открывает заказ для администратора.":
      "По одному ярлыку на оформленную коробку, готовую к сдаче. Все места одной накладной СДЭК печатаются вместе.";
    for(const o of items){
      if(work?o.kind!=="work":o.kind!=="ship"||(mode.value!=="ship"&&o.carrier!==mode.value))continue;
      const row=part(list,"div","");row.className="batch-row";
      const label=part(row,"label","");
      const box=part(label,"input","");box.type="checkbox";box.value=o.key;
      box.checked=box.defaultChecked=!o.printed;box.onchange=clear;
      part(label,"span",[orderCode(o.ref),o.rush&&"Вне очереди",work?o.color:null,
        work?o.quantity+" шт.":o.number,o.places>1&&o.places+" мест",names[o.carrier],o.printed&&"Напечатано"].filter(Boolean).join(" · "));
      row.append(button(o.printed?"Повторить PDF":"PDF",()=>{
        inputs().forEach(x=>x.checked=x===box);download();
      }));
      if(o.printed)row.append(button("Вернуть в очередь",()=>mark([o.key],false)));
    }
    if(!list.children.length)status.textContent=work?"Нет заказов в производственной очереди.":"Нет готовых ярлыков.";
    controls();
  }
  function refresh(){
    if(!panel.open||!catalog?.admin)return;
    return run(async()=>{
      items=[];list.replaceChildren();clear();status.textContent="Обновляем очередь…";
      items=(await api("labels",{op:"list"})).items;draw();
    });
  }
  function mark(keys,printed){
    return run(async()=>{
      items=(await api("labels",{op:"mark",keys,printed})).items;draw();refreshProduction();
      status.textContent=printed?"Отмечено как напечатанные · "+keys.length:"Этикетка возвращена в очередь.";
    });
  }
  function download(){
    const keys=chosen();
    clear();
    return run(async()=>{
      status.textContent="Готовим PDF…";
      const response=await fetch("/api/labels",{method:"POST",cache:"no-store",
        headers:{"Content-Type":"application/json","X-Telegram-Init-Data":tg?.initData||""},
        body:JSON.stringify({op:"pdf",keys})});
      if(!response.ok)throw Error(response.status>=500?"Ошибка подготовки PDF. Повторите попытку.":(await response.text()).slice(0,240));
      const {makeLabels}=await import("/assets/labels.js?v=123");
      const blob=await makeLabels((await response.json()).items);
      const name="KROOG-"+mode.value+"-100x150.pdf";
      const link=document.createElement("a");
      link.download=name;link.href=URL.createObjectURL(blob);
      document.body.append(link);link.click();link.remove();
      setTimeout(()=>URL.revokeObjectURL(link.href),60000);
      if(navigator.canShare&&window.File){
        const f=new File([blob],name,{type:blob.type});
        if(navigator.canShare({files:[f]}))file=f;
      }
      status.textContent="PDF готов. Печатайте в масштабе 100 %. После проверки отметьте выбранные этикетки напечатанными.";
    });
  }
  $("batchShare").onclick=()=>navigator.share({files:[file]}).catch(e=>{if(e.name!=="AbortError")status.textContent=e.message;});
  $("batchSelect").onclick=()=>{
    const reset=!chosen().length;
    inputs().forEach(x=>x.checked=reset&&x.defaultChecked);clear();
  };
  $("batchPdf").onclick=download;
  $("batchMark").onclick=()=>mark(chosen(),true);
  $("batchRefresh").onclick=panel.ontoggle=refresh;
  mode.onchange=draw;
  return {refresh};
})();

let queueOrderId=null;
function productionStats(queue,labels){
  const stats=$("productionStats");
  stats.replaceChildren();
  const total=queue.reduce((n,o)=>n+o.quantity,0);
  let seconds=0,partial=false;
  for(const order of queue){
    for(const i of [0,1]){
      const raw=order.durations[i];
      if(!raw){partial=true;continue;}
      const [m,s=0]=String(raw).split(":").map(Number);
      if(Number.isFinite(m+s))seconds+=(60*m+s)*order.quantity;
    }
  }
  for(const [caption,value] of [
    ["Заказов",queue.length],["Пластинок",total],["Вне очереди",queue.filter(o=>o.rush).length],
    ["В работе",queue.filter(o=>o.stage==="production").length]]){
    const cell=part(stats,"div","");part(cell,"strong",value);part(cell,"small",caption);
  }
  $("productionAudio").textContent=!queue.length?"":!seconds?"Длительность сторон пока не указана.":
    "Музыка с учётом тиража · "+Math.floor(seconds/60)+" мин "+seconds%60+" с"+(partial?" · учтены только заполненные стороны":"");
  for(const [key,caption] of [["work","Этикетки"],["ship","Ярлыки доставки"]]){
    const b=$(key+"Print");
    b.textContent=caption+" · "+labels.filter(x=>x.kind===key&&!x.printed).length;
    b.onclick=()=>{
      $("batchMode").value=key;
      if($("printManager").open)printQueue.refresh();
      else $("printManager").open=true;
      $("printManager").scrollIntoView({block:"start"});
    };
  }
}
// Delivery costs stay in the owner's panel. No messages or automatic debits.
let fundingBusy=false, fundingChecked=0, fundingEpoch=0;
function resetSeller(){
  $("sellerId").value=$("sellerKey").value="";
  $("sellerSame").checked=false;
}
function fundingNotice(text){
  $("stockNav").textContent=text?"Склад !":"Склад";
  $("fundingSummary").textContent=text||"Балансы доставки";
  $("fundingSummary").style.color=text?"#ac3105":"";
}
function sellerStatus(saved){
  $("sellerState").textContent=saved?"Отчёт подключён.":"Отчёт не подключён.";
  $("sellerDrop").hidden=!saved;
}
async function refreshFunding(force=false){
  if(!catalog?.admin||fundingBusy||document.hidden||(!force&&Date.now()-fundingChecked<240000))return;
  const epoch=++fundingEpoch;
  fundingBusy=true;
  $("fundingRefresh").disabled=true;
  $("fundingText").textContent="Проверяем остатки…";
  try{
    const r=await api("delivery-balances",{op:"status"});
    if(epoch!==fundingEpoch||!catalog?.admin)return;
    fundingChecked=Date.now();
    fundingNotice(r.notice);sellerStatus(r.saved);
    $("fundingText").textContent=r.text;
  }catch(e){
    if(epoch===fundingEpoch&&catalog?.admin){
      fundingNotice("Не удалось проверить доставку");
      $("fundingText").textContent=e.message;
    }
  }finally{if(epoch===fundingEpoch){fundingBusy=false;$("fundingRefresh").disabled=false;}}
}
async function manageSeller(op){
  if(!catalog?.admin)return;
  const data={op};
  if(op==="disconnect"){
    if(!confirm("Удалить ключ отчёта? Подключение доставки останется."))return;
  }else{
    data.seller_id=$("sellerId").value.trim();
    data.seller_key=$("sellerKey").value.trim();
    data.confirmed=$("sellerSame").checked;
    if(!data.confirmed||!data.seller_id||!data.seller_key){
      $("sellerResult").textContent="Заполни оба поля и подтверди права ключа.";return;
    }
  }
  resetSeller();
  $("sellerAdd").disabled=$("sellerDrop").disabled=true;
  $("sellerResult").textContent="Проверяем…";
  try{
    const result=await api("delivery-balances",data);
    sellerStatus(result.saved);
    $("sellerResult").textContent=result.saved?"Отчёт подключён.":"Ключ удалён.";
    fundingEpoch++;fundingBusy=false;fundingChecked=0;refreshFunding(true);
  }catch(e){$("sellerResult").textContent=e.message;}
  finally{$("sellerAdd").disabled=$("sellerDrop").disabled=false;}
}
$("fundingRefresh").onclick=()=>refreshFunding(true);
$("sellerAdd").onclick=()=>manageSeller("connect");
$("sellerDrop").onclick=()=>manageSeller("disconnect");
$("fundingSettings").ontoggle=()=>{if(!$("fundingSettings").open)resetSeller();};
$("fundingManager").ontoggle=()=>{
  if($("fundingManager").open)refreshFunding();
  else{$("fundingSettings").open=false;resetSeller();}
};
window.addEventListener("pagehide",resetSeller);
document.addEventListener("visibilitychange",()=>refreshFunding());
setInterval(()=>refreshFunding(),60000);

let productionEpoch=0;
async function refreshProduction(){
  if(!catalog?.admin||document.hidden||$("inventory").hidden||!$("productionManager").open)return;
  const epoch=++productionEpoch;
  try{
    const result=await api("orders");
    if(epoch===productionEpoch)renderProduction(result.production_queue||[],result.print_queue||[]);
  }catch(e){if(epoch===productionEpoch)$("productionStatus").textContent=e.message;}
}
$("productionManager").ontoggle=refreshProduction;
document.addEventListener("visibilitychange",refreshProduction);
setInterval(refreshProduction,60000);
function renderProduction(queue,labels=[]){
  productionStats(queue,labels);
  const list=$("productionList");
  list.replaceChildren();
  const running=queue.filter(o=>o.stage==="production");
  const waiting=queue.filter(o=>o.stage==="paid");
  const rush=waiting.filter(o=>o.rush).length;
  $("productionCount").textContent=queue.length?String(queue.length):"";
  $("productionStatus").textContent=queue.length?
    "Пластинок всего · "+queue.reduce((sum,o)=>sum+o.quantity,0)+(rush?" · вне очереди ждут "+rush:""):
    "Очередь производства пуста.";
  const delivery={pickup:"Самовывоз",cdek:"СДЭК",postal:"Почта России",ozon:"Ozon"};
  for(const [heading,group] of [["В производстве",running],["Ждут запуска",waiting]]){
    if(!group.length)continue;
    part(list,"h3",heading);
    group.forEach((o,i)=>{
      const row=button("",async()=>{
        queueOrderId=o.id;
        try{await detail(o.id);}catch(e){queueOrderId=null;$("productionStatus").textContent=e.message;}
      });
      row.className="journal-order production-item"+(o.rush?" priority":"");
      const line=part(row,"span","");
      if(o.stage==="paid")part(line,"b",i===0?"Следующий":"В очереди · "+(i+1));
      if(o.rush)part(line,"b","Вне очереди");
      part(row,"strong",orderTag(o)+" · "+o.color+" · "+o.quantity+" шт.");
      const sides=["A","B"].map((side,j)=>side+" "+(o.durations[j]||"—"));
      part(row,"small",[(o.rpm===33?"33⅓":"45")+" об/мин",...sides,o.sleeve&&"Конверт",o.label&&"Яблоко"].filter(Boolean).join(" · "));
      const paid=new Date((o.paid_at||o.deferred_at)*1000).toLocaleString("ru-RU",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit",timeZone:"Europe/Moscow"});
      part(row,"small",[delivery[o.carrier],(o.paid_at?"Оплата ":"Отсрочка ")+paid+" МСК"].filter(Boolean).join(" · "));
      const packages=labels.filter(x=>x.ref===o.id&&x.kind==="ship");
      if(packages.length)part(row,"small","Коробок к сдаче · "+packages.length+" · ярлыков напечатано "+packages.filter(x=>x.printed).length);
      list.append(row);
    });
  }
}
let ordersCursor = null, ordersLoading = false;
async function loadOrders(reset=true) {
  if (!catalog?.admin || ordersLoading) return;
  if(reset)refreshFunding(true);
  ordersLoading=true;
  $("productionRefresh").disabled=true;
  if(reset)$("productionStatus").textContent="Обновляем очередь…";
  $("ordersRefresh").disabled=true;$("ordersMore").disabled=true;
  try {
    const result=await api("orders"+(!reset && ordersCursor ? "?before="+ordersCursor : ""));
    if (reset) {productionEpoch++;renderProduction(result.production_queue||[],result.print_queue||[]);$("ordersList").replaceChildren();}
    for (const o of result.orders) {
      const status=stageNames[o.stage] || (o.cancelled ? "Отменён" : o.completed_at ? "Выполнен" : o.paid ? "Оплачен" : "Ожидает оплаты");
      const row=button("",async()=>{
          queueOrderId=null;
          try {await detail(o.id);}catch(e){$("status").textContent=e.message;}
        });
      row.className="journal-order";
      const title=document.createElement("strong");title.textContent=orderTag(o)+" · "+o.color+" · всего "+o.quantity+" шт.";
      const sub=document.createElement("small");sub.textContent=(typeof o.total==="number"?money(o.total):"—")+" · "+status+(!o.cancelled&&!o.paid&&o.reserved===false?" · без резерва":"")+(!o.notified&&!o.cancelled?" · без уведомления":"");
      if(o.deferred&&!o.cancelled)sub.textContent+=" · Оплата отложена";
      else if(o.indefinite&&!o.paid&&!o.cancelled)sub.textContent+=" · Бессрочная бронь";
      if(o.made&&!o.cancelled&&!o.completed_at&&!["ready","sent"].includes(o.stage))sub.textContent+=" · Изготовлено";
      if(o.receipt_note&&!o.cancelled)sub.textContent+=" · "+o.receipt_note;
      row.append(title,sub);$("ordersList").append(row);
    }
    $("doneTotal").textContent="Изготовлено · "+(result.made??0)+"   /   Выполнено и оплачено · "+(result.fulfilled??0);
    $("ordersCount").title="Выполнено и оплачено";
    $("orderTotals").textContent="В работе и ожидают оплаты · "+result.active+". ";
    $("ordersCount").textContent="Выполнено · "+(result.fulfilled??0);
    $("cancelTests").hidden=!result.can_cancel_tests;
    ordersCursor=result.next_before;
    $("ordersMore").hidden=!ordersCursor;
    $("ordersStatus").textContent=$("ordersList").children.length ? "Нажмите на заказ, чтобы открыть карточку." : "Заказов пока нет.";
  } catch(e) {
    $("ordersStatus").textContent=e.message;
    if(reset)$("productionStatus").textContent="Очередь не обновилась. "+e.message;
  } finally {
    $("productionRefresh").disabled=false;
    ordersLoading=false;$("ordersRefresh").disabled=false;$("ordersMore").disabled=false;
  }
}
$("productionRefresh").onclick=$("ordersRefresh").onclick=()=>loadOrders();
$("cancelTests").onclick=async()=>{
  if(!confirm("Отменить только тестовые заказы №1–7? Остатки вернутся один раз, история и суммы сохранятся."))return;
  $("cancelTests").disabled=true;
  try {
    await api("orders/cancel-tests",{confirm:"cancel-test-orders-1-7"});
    await load();await loadOrders();
  } catch(e) {$("ordersStatus").textContent=e.message;}
  finally {$("cancelTests").disabled=false;}
};
$("ordersMore").onclick=()=>loadOrders(false);
$("ordersBack").onclick=async()=>{
  const section=$(queueOrderId!==null?"productionManager":"ordersManager");
  queueOrderId=null;
  section.open=true;
  await $("stockNav").onclick();
  section.scrollIntoView({block:"start"});
};
async function detail(id) {
  const o=await api("orders/"+id);
  if(queueOrderId!==o.id)queueOrderId=null;
  $("ordersBack").textContent=queueOrderId!==null?"К производственной очереди":"К списку заказов";
  display("receipt");$("receiptTitle").textContent=(o.completed_no?"Заказ ":"Заявка ")+orderTag(o);
  $("ordersBack").hidden=false;$("back").hidden=true;$("orderActions").hidden=false;
  if(o.proof){
    $("receiptTitle").textContent="Тестовый заказ · PRINT 02";
    $("receiptText").textContent="Полюс / Орбита · 1 экземпляр\nДва яблока на A4 с метками Graphtec · конверт 594 × 650 мм\nМасштаб 100% · без подгонки. Вылет конверта 6 мм. Обе шкалы должны быть по 100 мм.\n\nБез оплаты, резерва, нарезки и доставки.";
    printFiles(o);return;
  }
  $("receipt").dataset.manager="1";
  const state=o.cancelled?(o.cancel_reason==="expired"?"Резерв истёк":"Отменён"):stageNames[o.stage]||"";
  const summary=$("receiptText");summary.replaceChildren();
  const top=part(summary,"span","");top.className="order-brief";
  part(top,"span",state+(o.rush?" · срочно":""));part(top,"b",money(o.total));
  const spec=[o.color+" × "+o.quantity,o.rpm===45?"45 RPM":"33⅓ RPM",o.pickup?"Самовывоз":o.oz?carrierName(o.oz):o.cdek_point?"СДЭК":""];
  part(summary,"span",spec.filter(Boolean).join(" · "));
  if(o.pickup&&!o.cancelled&&!o.paid&&pickupPaymentName(o.pickup_payment))
    part(summary,"span","Покупатель выбрал · "+pickupPaymentName(o.pickup_payment).toLowerCase());
  if(!o.personal_erased_at){
    for(const value of [o.contact,o.extra_contact].filter(Boolean)){
      const handle=value.match(/^@?([a-zA-Z][a-zA-Z0-9_]{3,31})$/);
      const href=handle?"https://t.me/"+handle[1]:value.includes("@")?"mailto:"+value:"tel:"+value;
      const link=part(summary,"a",value);link.href=href;link.rel="noopener noreferrer";link.target="_blank";
    }
  }
  if(o.deferred&&!o.cancelled)part(summary,"strong","Оплата отложена · доставка за счёт мастерской");
  else if(o.indefinite&&!o.paid&&!o.cancelled)part(summary,"strong","Бессрочная бронь");
  if(o.rk_state==="review")part(summary,"strong",o.provider==="yk"?"Нужно сверить оплату в ЮKassa":"Нужно сверить оплату в Робокассе");
  if(o.yk_problem)part(summary,"small",o.yk_problem);
  printFiles(o);
  $("orderInfo").textContent=[
    o.sleeve?"Печать конверта":o.window_sleeve?"Конверт с окном · "+(o.window_sleeve==="black"?"чёрный":"белый"):"",
    o.label?"Печать яблок":"",
    o.offer_at_request?"Оферта · "+o.offer_at_request:"",
    !o.cancelled&&!o.paid&&o.expires_at?(o.reserved===false?"Заявка до ":"Резерв до ")+new Date(o.expires_at*1000).toLocaleString("ru-RU"):"",
    o.promo_applied?"Промокод "+o.promo_code+" · "+o.promo_percent+"%":"",
    o.cdek_point&&!o.pickup?["СДЭК",o.cdek_fee&&money(o.cdek_fee/100),o.cdek_point.city,o.cdek_point.address,o.cdek_point.code].filter(Boolean).join(" · "):"",
    o.tracklist_a?.length?"A · "+o.tracklist_a.join(" / "):"",
    o.tracklist_b?.length?"B · "+o.tracklist_b.join(" / "):"",
    o.completed_at?"Выполнен "+new Date(o.completed_at*1000).toLocaleString("ru-RU"):"",
    o.privacy_hold?"Автоудаление приостановлено до разрешения спора":"",
    o.personal_erased_at?"Контактные данные удалены":""
  ].filter(Boolean).join("\n");
  shipmentActions(o);
  const next=({paid:"production",production:o.pickup?"ready":"sent"})[o.stage];
  if(next && !(o.cs&&!o.cs.track) && !o.personal_erased_at && !(o.oz_fee&&next==="sent"&&(!o.oz?.order||o.oz.packages.some(p=>!["ready_for_shipping","in_container","acceptance_in_progress","on_way","in_delivery_point","in_courier_service","delivered"].includes(p.status))))){
    const advance=$("advance");advance.hidden=false;
    advance.textContent=next==="production"?"Взять в производство":"Отметить «"+stageNames[next]+"»";
    advance.onclick=async()=>{
      if(!confirm("Заказ "+orderCode(id)+" · "+stageNames[next]+"?"))return;
      advance.disabled=true;
      try{await api("orders/"+id+"/stage",{stage:next});await detail(id);}
      catch(e){$("status").textContent=e.message;}finally{advance.disabled=false;}
    };
  }
  const pickup=$("togglePickup");
  pickup.hidden=!!o.yk_pending||!!o.cs||!!o.cdek_fee||o.carrier==="pickup"||!!o.oz_fee||!!(["sent","ready"].includes(o.stage)||o.cancelled||o.completed_at||o.personal_erased_at);
  pickup.textContent=o.pickup?"Вернуть доставку СДЭК":"Выбрать самовывоз";
  $("otherActions").hidden=false;
  pickup.onclick=async()=>{
    if(!confirm(o.pickup?"Вернуть доставку СДЭК? После оплаты клиент получит форму.":"Выбрать самовывоз? Сохранённые данные доставки будут удалены."))return;
    pickup.disabled=true;
    try{await api("orders/"+id+"/pickup",{pickup:!o.pickup});await detail(id);}
    catch(e){$("status").textContent=e.message;}finally{pickup.disabled=false;}
  };
  const emailOrder=o.user_id<0;
  if(!o.cs&&!o.oz_fee&&!o.pickup&&!o.cancelled&&!o.completed_at&&!o.personal_erased_at)setupParcel(o);
  if(!o.oz_fee&&!o.pickup && (o.paid||o.deferred) && !o.cancelled && !o.personal_erased_at){
    $("deliveryManager").hidden=false;
    $("deliverySummary").textContent="Загружаем данные доставки…";
    $("requestDelivery").hidden=true;
    try {
      const d=await api("orders/"+id+"/delivery");
      $("deliverySummary").textContent=d.fields ? [d.fields.name,d.fields.phone,d.fields.city,d.fields.pickup,d.fields.pvz].filter(Boolean).join("\n") : d.requested ? (d.sent?"Запрос отправлен. Ожидаем данные.":"Запрос поставлен в очередь. Повторим попытку.") : "Данные ещё не запрошены.";
      cdekActions(o,d);
      $("requestDelivery").hidden=!!d.fields||!!o.completed_at;
      $("requestDelivery").textContent=d.requested?"Отправить запрос повторно":"Запросить данные доставки";
      $("requestDelivery").onclick=async()=>{
        $("requestDelivery").disabled=true;
        try{await api("orders/"+id+"/delivery",{});await detail(id);}catch(e){$("status").textContent=e.message;}
        finally{$("requestDelivery").disabled=false;}
      };
    } catch(e) {$("deliverySummary").textContent=e.message;}
  }
  const issue=$("rkIssue"),manual=$("markPaid"),bank=$("sberPaid"),hint=$("rkHint");
  const isYk=o.provider==="yk";
  const waiting=!o.cancelled&&!o.paid&&!o.completed_at&&!o.personal_erased_at&&o.rk_state!=="review";
  const reason=o.rk_reason||(!o.rk_enabled?"Онлайн-оплата пока выключена.":o.reserved===false?
    "Для оплаты онлайн нужен резерв.":!o.total?"Сумма к оплате равна нулю.":o.rk_number&&!o.rk_url?"Счёт закрыт.":"");
  const channel=emailOrder?"на почту":"в Telegram";
  const progress=o.rk_sent===1?"Ссылка отправлена "+channel+".":
    o.rk_sent===-1?"Ссылка доступна в профиле. Уведомления отключены.":"Ссылка в профиле. Отправляем "+channel+".";
  if(o.rk_number)$("orderInfo").textContent+="\n"+(isYk?"ЮKassa · ":"Робокасса №")+o.rk_number+" · "+(o.rk_state==="review"?"Оплата требует сверки":o.rk_state==="paid"?"Оплачено":o.rk_url?progress:"Счёт закрыт");
  issue.hidden=!waiting||!o.total;
  issue.disabled=!!reason;
  issue.textContent=o.rk_url?"Скопировать ссылку на оплату":isYk?"Отправить ссылку ЮKassa":"Отправить ссылку на оплату";
  if(o.yk_pending){
    summary.append(button("Обновить статус платежа",()=>detail(id).catch(e=>alert(e.message))));
  }
  hint.textContent=reason||(o.rk_url?progress:"");
  if(isYk&&!reason)hint.textContent+=o.external_receipt?" Для физлица. Чек оформляешь и прикрепляешь вручную.":o.yk_pending?" Статус проверяется автоматически.":" Для физлица. Авточек через «Мой налог».";
  if(!isYk&&o.indefinite&&!reason)hint.textContent+=" Счёт действует до 24 часов. Бронь сохранится и после этого.";
  hint.hidden=issue.hidden||!hint.textContent;
  const made=$("markMade");
  made.hidden=!!(o.proof||o.cancelled||o.completed_at||o.personal_erased_at||["ready","sent"].includes(o.stage));
  made.textContent=o.made?"Изготовлено · снять отметку":"Отметить «Изготовлено»";
  made.onclick=async()=>{
    if(!confirm((o.made?"Снять отметку об изготовлении?":"Заказ изготовлен?")+" Это изменит только твой счётчик. Срок брони и оплата останутся прежними. Клиенту ничего не отправим."))return;
    made.disabled=true;
    try{await api("orders/"+id+"/made",{made:!o.made});await detail(id);}
    catch(e){$("status").textContent=e.message;}finally{made.disabled=false;}
  };
  const hold=$("changeHold");
  const defer=$("deferPayment");
  defer.hidden=!!o.yk_pending||!waiting||o.deferred||o.pickup||o.reserved===false||!(o.cdek_fee||o.oz_fee)||!!o.rk_url;
  defer.onclick=async()=>{
    if(!confirm("Начать работу с отсрочкой? Бронь станет бессрочной. Доставку пока оплачивает мастерская. Сумма для клиента останется "+money(o.total)+". Чек и счёт сейчас не создаются."+(o.cdek_fee?" Покупатель получит форму СДЭК.":"")))return;
    defer.disabled=true;
    try{await api("orders/"+id+"/defer",{total:o.total});await detail(id);}
    catch(e){alert(e.message);}finally{defer.disabled=false;}
  };
  hold.hidden=!!o.yk_pending||!waiting||o.deferred||o.reserved===false||!(o.expires_at||o.indefinite);
  hold.textContent=o.indefinite?"Вернуть бронь на "+(o.reserve_hours||24)+" ч":"Продлить бронь бессрочно";
  hold.onclick=async()=>{
    const notice=o.indefinite?"Вернуть обычный срок с текущего момента? Действующий счёт останется доступен до конца его срока.":"Сохранить бронь до оплаты или отмены? Счёт клиенту сейчас не отправится.";
    if(!confirm("Заказ "+orderCode(id)+". "+notice))return;
    hold.disabled=true;
    try{await api("orders/"+id+"/reservation",{indefinite:!o.indefinite});await detail(id);}
    catch(e){alert(e.message);}finally{hold.disabled=false;}
  };
  manual.hidden=!waiting||!!o.yk_pending;
  bank.hidden=!waiting||!!o.yk_pending||!o.total;
  bank.textContent=bankReader()?"Перевод на Сбер · найти чек":"Перевод на Сбер";
  bank.dataset.bankFind="1";
  bank.disabled=manual.disabled=false;
  const fiscal=!!o.npd_enabled&&o.total>0;
  manual.textContent=fiscal?"Наличные и другие оплаты · выдать чек":"Другая оплата вручную";
  $("manualHint").textContent="Для наличных и переводов в другие банки проверь, был ли уже выдан чек.";
  $("manualHint").hidden=!!o.yk_pending||!waiting||!o.pickup||!o.total;
  bank.classList.toggle("action",!!reason&&o.pickup_payment!=="cash");
  manual.classList.toggle("action",!!reason&&(bank.hidden||o.pickup_payment==="cash"));
  issue.classList.toggle("action",!reason);
  if(o.pickup||issue.hidden||issue.disabled)$("markComplete").before(manual,$("manualHint"));
  else $("togglePickup").after(manual);
  if(o.pickup||issue.hidden||issue.disabled)manual.before(bank);
  else $("markComplete").before(bank);
  const sberPay=$("ykSberPay");
  issue.after(sberPay);
  sberPay.hidden=!isYk||!o.sberpay||issue.hidden||issue.disabled||!!o.rk_url||!!o.yk_pending;
  sberPay.disabled=false;
  const requestInvoice=async(sberpay)=>{
    if(issue.disabled||(sberpay&&(sberPay.hidden||sberPay.disabled)))return;
    if(o.rk_url){try{await navigator.clipboard.writeText(o.rk_url);issue.textContent="Ссылка скопирована";}catch{prompt("Ссылка на оплату",o.rk_url);}return;}
    const change=o.pickup&&o.pickup_payment==="cash"?"Покупатель выбрал наличные. Согласовали переход на онлайн-оплату?\n":"";
    const taxNote=o.external_receipt?"Чек оформляешь и прикрепляешь вручную сразу после оплаты.":"После оплаты «Круг» зарегистрирует доход в «Моём налоге» и отправит чек.";
    if(!confirm(change+(isYk?(sberpay?"SberPay через ЮKassa":"ЮKassa")+" · покупатель — физлицо. "+taxNote+"\n":"")+"Файлы, цена и срок согласованы? Отправить ссылку "+channel+" для оплаты заказа "+orderCode(id)+" на "+money(o.total)+"?"))return;
    sberPay.disabled=issue.disabled=manual.disabled=bank.disabled=true;
    try{await api("orders/"+id+"/invoice",{total:o.total,provider:o.provider,retail:isYk,external_receipt:!!o.external_receipt,browser_receipt:!!o.browser_receipt,sberpay});await detail(id);}
    catch(e){alert(e.message);await detail(id).catch(()=>{issue.disabled=false;});}
    finally{manual.disabled=bank.disabled=sberPay.disabled=false;}
  };
  issue.onclick=()=>requestInvoice(false);
  sberPay.onclick=()=>requestInvoice(true);
  const recordPayment=async(sber)=>{
    if(o.rk_url&&!confirm("У покупателя есть счёт Робокассы. Проверь, что он не оплатил и не оплачивает заказ по ссылке. После подтверждения ссылка закроется."))return;
    const question="Получил "+money(o.total)+" за "+orderCode(id)+(sber?" на карту Сбера?":" наличными или другим способом?")+
      (sber?" Проверь чек в Сбере. «Круг» только отметит оплату, новый чек не создаст.":
       fiscal?" Убедись, что банк не выдал чек. «Круг» оформит новый чек и отправит "+channel+".":" «Круг» чек не создаст.")+
      (!o.pickup&&!o.oz_fee&&!o.deferred?" Клиент получит форму доставки.":"");
    const auto=sber&&bankReader();
    if(!auto&&!confirm(question))return;
    sberPay.disabled=manual.disabled=bank.disabled=issue.disabled=true;
    const selected=bank.onclick;
    try{
      const payload={method:sber?"sber":"manual",issue_receipt:!sber&&fiscal,total:o.total,invoice:o.rk_number};
      if(auto){
        const matched=await matchBankReceipt(o);
        if(!matched||selected!==bank.onclick||$("receipt").hidden){issue.disabled=!!reason;return;}
        payload.bank_check=matched;
      }
      await api("orders/"+id+"/paid",payload);
      await detail(id);
    }catch(e){$("status").textContent=e.message;issue.disabled=!!reason;}
    finally{manual.disabled=bank.disabled=sberPay.disabled=false;}
  };
  manual.onclick=()=>recordPayment(false);
  bank.onclick=()=>recordPayment(true);
  $("markComplete").textContent=o.pickup?"Забран самовывозом":"Отметить выполненным";
  $("markComplete").hidden=!!(o.cs&&(o.stage!=="sent"||o.cs.status!=="DELIVERED"))||o.cancelled||!o.paid||!!o.completed_at||!!(o.oz_fee&&(!o.oz?.order||o.oz.packages.some(p=>p.status!=="delivered")));
  $("markComplete").onclick=async()=>{
    if(!confirm("Отметить заказ "+orderTag(o)+" выполненным?"+(emailOrder?"":" Клиент получит приглашение оставить отзыв.")))return;
    try{await api("orders/"+id+"/complete",{});await detail(id);}catch(e){$("status").textContent=e.message;}
  };
  $("privacyActions").hidden=!!o.personal_erased_at;
  $("privacyHold").hidden=!!o.personal_erased_at;
  $("privacyHold").textContent=o.privacy_hold?"Возобновить удаление данных":"Приостановить удаление данных (спор)";
  $("privacyHold").onclick=async()=>{
    if(!confirm(o.privacy_hold?"Спор урегулирован? Возобновить очистку?":"Есть незавершённый спор или другое основание для хранения?"))return;
    try{await api("orders/"+id+"/privacy",{action:o.privacy_hold?"unhold":"hold"});await detail(id);}catch(e){$("status").textContent=e.message;}
  };
  $("erasePersonal").hidden=!!o.personal_erased_at||o.privacy_hold||!(o.cancelled||o.completed_at);
  $("erasePersonal").onclick=async()=>{
    if(!confirm("Подтверждаете, что нет законных оснований сохранять персональные данные? Контакты и материалы будут удалены из рабочей базы и локальной папки без возможности отмены. Финансовая история сохранится."))return;
    try{await api("orders/"+id+"/privacy",{action:"erase",confirm:"no_remaining_legal_basis"});await detail(id);}catch(e){$("status").textContent=e.message;}
  };
  $("removeOrder").hidden=!!o.yk_pending||!!o.privacy_hold||!!(o.cs&&!o.completed_at);
  $("removeOrder").open=false;
  const deducted=o.reserved!==false||o.paid;
  $("restockDeleted").checked=deducted&&!o.cancelled&&!o.paid;
  $("restockDeleted").parentElement.hidden=!!o.cancelled||!deducted;
  $("deleteOrder").onclick=async()=>{
    const number=Number(id)-Number(document.body.dataset.orderBase||0),restock=$("restockDeleted").checked;
    if(!confirm("Убрать заказ "+orderTag(o)+" из профиля, списка заказов и отчётов вместе с отзывом? "+(restock?"Вернём на склад "+o.quantity+" шт.":"Остатки не изменятся.")+" Деньги автоматически не возвращаются. В приложении отменить удаление нельзя."))return;
    $("deleteOrder").disabled=true;
    try{await api("orders/"+id+"/hide",{number,restock,stage:o.stage});$("ordersBack").click();}
    catch(e){$("status").textContent=e.message;}
    finally{$("deleteOrder").disabled=false;}
  };
  $("cancelOrder").hidden=!!o.yk_pending||!!o.cs||o.cancelled||!!o.completed_at;
  $("cancelOrder").textContent=o.paid?"Отменить оплаченный заказ":"Отменить заказ";
  $("cancelOrder").onclick=async()=>{
    if(!confirm(!deducted?"Отменить заказ без резерва?":"Отменить заказ и вернуть "+o.quantity+" шт. на склад? "+(o.paid?"Оплата автоматически не возвращается. Возврат необходимо оформить отдельно.":"") +""))return;
    try {await api("orders/"+id+"/cancel",{});await detail(id);}catch(e){$("status").textContent=e.message;}
  };
}
async function openShop(){
  builder?.flushAuto();stopPick();extras=[];$("qty").value=1;choosing=true;$("form").hidden=true;
  setStep(false);display("shop");
  try{await load();if(choosing&&!picking)restoreView("catalog");}catch(e){$("status").textContent=e.message;}
}
$("shopNav").onclick=()=>{
  if(catalog&&(picking||!$("form").hidden||choosing)){
    if(document.body.dataset.panel!=="shop")display("shop");
    else window.scrollTo(0,0);
    return;
  }
  return openShop();
};$("back").onclick=openShop;
$("aboutNav").onclick=()=>display("about");
$("worksNav").onclick=()=>{display("works");loadReviews();};
$("faqNav").onclick=()=>display("faq");
for(const id of ["faqManagerLink","deliveryManagerLink"]) $(id).onclick=(event)=>{
  const address=$(id).getAttribute("href");
  if (address?.startsWith("https://t.me/") && tg?.openTelegramLink) {
    event.preventDefault();
    tg.openTelegramLink(address);
  }
};
$("stockNav").onclick=async()=>{display("inventory");try{await load();await Promise.all([loadOrders(),loadPromos(),loadInquiries(),printQueue.refresh()]);}catch(e){$("status").textContent=e.message;}};
$("privacyExport").onclick=async()=>{
  try{
    const journal=await api("privacy/journal");
    const url=URL.createObjectURL(new Blob([JSON.stringify(journal,null,2)],{type:"application/json"}));
    const a=document.createElement("a");a.href=url;a.download="kroog-privacy-journal.json";document.body.append(a);a.click();a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),60000);
  }catch(e){$("privacyStatus").textContent=e.message;}
};
async function openDelivery(id){
  display("delivery");$("deliveryOrder").textContent="Заказ "+orderCode(id);
  $("deliveryForm").hidden=true;
  const d=await api("delivery/"+id);
  const preferred=!d.fields&&d.preferred?{city:d.preferred.city,pickup:d.preferred.address,pvz:d.preferred.code}:null;
  const fields={name:"deliveryName",phone:"deliveryPhone",city:"deliveryCity",pickup:"deliveryPickup"};
  for(const [key,element] of Object.entries(fields)){
    $(element).value=d.fields?.[key]||preferred?.[key]||(key==="phone"?"+7":"");$(element).readOnly=d.readonly||!!d.prepaid&&["city","pickup"].includes(key);
  }
  if(d.manager_url)$("deliveryManagerLink").href=d.manager_url;
  $("deliveryConsent").disabled=d.readonly;
  $("deliverySubmit").hidden=d.readonly;
  $("deliverySaved").textContent=d.readonly?"Данные доставки зафиксированы.":d.fields?"Данные сохранены. До оформления накладной их можно изменить.":"";
  if($("delivery").hidden)return;
  const selection=picker=setupPickup(id,preferred?{...d,fields:preferred}:d);
  $("deliveryForm").hidden=false;
  $("deliveryForm").onsubmit=async event=>{
    event.preventDefault();$("deliverySubmit").disabled=true;$("deliverySubmit").textContent="Оформляем…";$("deliverySaved").textContent="";
    try{
      const data=Object.fromEntries(Object.entries(fields).map(([key,element])=>[key,$(element).value]));
      if(selection.code){
        data.pvz=selection.code;
        if(selection.pending)throw Error("Подождите, проверяем тариф СДЭК.");
        if(selection.token)data.rate_token=selection.token;
      }
      data.consent_version=$("deliveryConsent").checked?"2026-12-12-delivery":null;
      try{await api("delivery/"+id,data);}
      catch(e){
        if(selection.token&&e.message.includes("Расчёт устарел"))selection.price();
        throw e;
      }
      $("deliveryReceiptOrder").textContent="Заказ "+orderCode(id);
      display("deliveryReceipt");
    }catch(e){$("deliverySaved").textContent=e.message;}
    finally{$("deliverySubmit").disabled=false;$("deliverySubmit").textContent="Подтвердить данные доставки";}
  };
}
function reviewStar(){
  const img=document.createElement("img");
  img.src="/assets/review-star.svg";img.alt="";return img;
}
async function pendingMedia(id,thumb,signal){
  const res=await fetch("/api/review-photo/"+id+(thumb?"?thumb=1":""),{
    signal,headers:{"X-Telegram-Init-Data":tg?.initData||""}
  });
  if(!res.ok)throw Error();
  return URL.createObjectURL(await res.blob());
}
function viewReviewMedia(files,index,pending){
  const dialog=$("reviewViewer"),stage=$("reviewStage"),zoom=$("reviewZoom");
  let controller,objectURL,start;
  function clear(){
    controller?.abort();
    const video=stage.querySelector("video");
    if(video){video.pause();video.removeAttribute("src");video.load();}
    stage.replaceChildren();stage.classList.remove("zoomed");
    if(objectURL)URL.revokeObjectURL(objectURL);
    objectURL=null;start=null;
  }
  async function show(next){
    clear();
    index=(next+files.length)%files.length;
    const file=files[index],video=file.kind==="video";
    $("reviewPosition").textContent=(index+1)+" / "+files.length;
    zoom.hidden=true;
    const control=controller=new AbortController();
    const fail=()=>{if(!control.signal.aborted){zoom.hidden=true;stage.textContent="Не удалось открыть файл.";}};
    try{
      let url=file.url||"/review-media/"+file.id;
      if(pending){
        stage.textContent="Загружаем…";
        url=await pendingMedia(file.id,false,control.signal);
        if(control.signal.aborted){URL.revokeObjectURL(url);return;}
        objectURL=url;
      }
      const node=document.createElement(video?"video":"img");
      node.onerror=fail;
      if(video){
        node.controls=true;node.playsInline=true;
        node.setAttribute("aria-label","Видео к отзыву");
      }else{
        node.alt="Фото к отзыву";
        zoom.textContent="1:1";
        zoom.setAttribute("aria-label","Показать в полном размере");
        node.onload=()=>{if(!control.signal.aborted)zoom.hidden=false;};
        zoom.onclick=()=>{
          const large=stage.classList.toggle("zoomed");
          zoom.textContent=large?"Вписать":"1:1";
          zoom.setAttribute("aria-label",large?"Вписать в экран":"Показать в полном размере");
          stage.scrollLeft=(stage.scrollWidth-stage.clientWidth)/2;
          stage.scrollTop=(stage.scrollHeight-stage.clientHeight)/2;
        };
      }
      stage.replaceChildren(node);node.src=url;
      if(video)node.play().catch(()=>{});
    }catch{fail();}
  }
  for(const [id,direction] of [["reviewPrevious",-1],["reviewNext",1]]){
    $(id).hidden=files.length===1;
    $(id).onclick=()=>show(index+direction);
  }
  dialog.onkeydown=e=>{
    if(e.target.tagName==="VIDEO"||stage.classList.contains("zoomed")||files.length<2)return;
    if(e.key==="ArrowLeft"||e.key==="ArrowRight"){
      e.preventDefault();show(index+(e.key==="ArrowLeft"?-1:1));
    }
  };
  stage.ontouchstart=e=>{
    start=e.touches.length===1&&e.target.tagName==="IMG"&&!stage.classList.contains("zoomed")?e.touches[0]:null;
  };
  stage.ontouchend=e=>{
    if(!start||files.length<2)return;
    const end=e.changedTouches[0],dx=end.clientX-start.clientX;
    if(Math.abs(dx)>55&&Math.abs(dx)>Math.abs(end.clientY-start.clientY)*1.5)show(index+(dx<0?1:-1));
    start=null;
  };
  $("reviewClose").onclick=()=>{clear();dialog.close();};
  dialog.onclose=()=>{
    clear();dialog.onclose=dialog.onkeydown=stage.ontouchstart=stage.ontouchend=null;
    for(const id of ["reviewPrevious","reviewNext","reviewZoom","reviewClose"])$(id).onclick=null;
  };
  dialog.showModal();show(index);
}
function reviewGallery(parent,files,pending=false,remove=null){
  if(!files.length)return;
  const strip=part(parent,"div","");strip.className="reviewGallery";
  files.forEach((file,i)=>{
    const video=file.kind==="video",slot=part(strip,"div","");
    const tile=button("",()=>viewReviewMedia(files,i,pending));
    tile.className="reviewThumb"+(video?" hasVideo":"");slot.append(tile);
    tile.setAttribute("aria-label","Открыть "+(video?"видео":"фото")+" "+(i+1)+" из "+files.length);
    if(video&&file.url){
      const clip=part(tile,"video","");clip.muted=true;clip.playsInline=true;
      clip.preload="metadata";clip.src=file.url+"#t=0.1";
    }else{
      const image=new Image();image.alt="";tile.append(image);
      if(pending){
        pendingMedia(file.id,true).then(url=>{
          image.onload=image.onerror=()=>URL.revokeObjectURL(url);image.src=url;
        }).catch(()=>image.alt="Ошибка");
      }else{
        image.loading="lazy";image.src=file.url||"/review-media/"+file.id+"?thumb=1";
      }
    }
    if(remove){
      const drop=button("×",()=>remove(i));drop.className="reviewDrop";
      drop.setAttribute("aria-label","Убрать "+(video?"видео":"фото")+" "+(i+1));slot.append(drop);
    }
  });
}
function reviewResponse(card,item,canEdit=catalog?.admin){
  if(!canEdit&&!item.reply)return;
  const box=part(card,"div","");box.className="reviewResponse";
  const path="reviews/"+(item.manager_ref||item.order_id)+"/reply";
  function draw(editing=false){
    box.replaceChildren();
    const reply=item.reply;
    if(reply||editing){
      const response=part(box,"div","");response.className="workshopReply";
      const head=part(response,"div","");head.className="replyByline";
      const logo=part(head,"img","");logo.alt="";logo.src="/assets/mascot-lilac.svg";
      const label=part(head,"div","");
      part(label,"strong","Круг");
      part(label,"small","Ответ мастерской"+(reply?" · "+dateRU(reply.created):""));
      if(!editing)part(response,"p",reply.body);
      if(editing){
        const field=part(response,"textarea","");field.rows=4;field.maxLength=2000;
        field.setAttribute("aria-label","Ответ мастерской");field.placeholder="Ваш ответ";
        field.value=reply?.body||"";
        const counter=part(response,"small","");
        const actions=part(response,"div","");actions.className="replyActions";
        const note=part(response,"small","");note.setAttribute("role","status");
        const cancel=button("Отмена",()=>draw());
        const save=button(reply?"Сохранить":"Опубликовать ответ",async()=>{
          save.disabled=cancel.disabled=field.disabled=true;note.textContent="";
          try{item.reply=(await api(path,{body:field.value,revision:reply?.revision})).reply;draw();}
          catch(e){note.textContent=e.message;field.disabled=save.disabled=cancel.disabled=false;}
        });
        field.oninput=()=>{counter.textContent=field.value.length+" / 2000";save.disabled=!field.value.trim();};
        field.oninput();actions.append(save,cancel);field.focus();return;
      }
    }
    if(!canEdit)return;
    const actions=part(box,"div","");actions.className="replyActions";
    const edit=button(reply?"Изменить ответ":"Ответить",()=>draw(true));
    actions.append(edit);
    if(reply){
      const remove=button("Удалить ответ",async()=>{
        if(!confirm("Удалить ответ мастерской? Сам отзыв останется."))return;
        remove.disabled=edit.disabled=true;
        try{await api(path,{delete:true,revision:reply.revision});item.reply=null;draw();}
        catch(e){remove.disabled=edit.disabled=false;part(box,"small",e.message);}
      });
      actions.append(remove);
    }
  }
  draw();
}
async function sendReviewFiles(id,files,note){
  const media=files.map(x=>x.key),total=files.reduce((s,x)=>s+x.file.size,0);
  let sent=0;
  for(const {file,kind,key} of files){
    for(let offset=0;offset<file.size;){
      const blob=file.slice(offset,offset+768*1024);
      note.textContent=kind==="video"&&offset+blob.size===file.size?"Готовим видео…":
        "Загружаем вложения · "+Math.floor(sent*100/total)+"%";
      const h={"X-Upload-Id":key,"X-Upload-Kind":kind,"X-Review-Files":media.join(","),
        "X-Upload-Size":String(file.size),"X-Upload-Offset":String(offset)};
      const result=await api("review-upload/"+id,blob,h);
      if(result.received!==offset+blob.size)throw Error("Загрузка прервалась. Отправьте отзыв ещё раз.");
      sent+=blob.size;offset=result.received;
    }
  }
  return media;
}
let clearReviewFiles=()=>{};
async function openReview(id){
  display("review");
  const form=$("reviewForm"), note=$("reviewNote"), stars=$("reviewStars");
  const body=$("reviewBody");
  const countReview=()=>{$("reviewCount").textContent=body.value.length+" / "+body.maxLength;};
  form.reset();stars.replaceChildren();countReview();
  clearReviewFiles();form.hidden=true;note.textContent="";
  const order=await api("reviews/"+id);
  $("reviewName").value=order.default_name||"";
  $("reviewOrder").textContent="Заказ "+orderTag(order)+" от "+new Date(order.created_at.replace(" ","T")+"Z").toLocaleDateString("ru-RU",{timeZone:"Europe/Moscow"});
  function show(state){
    form.hidden=state!=="invited";
    note.textContent=({pending:"Спасибо! Проверим отзыв в течение 24 часов. После публикации в профиле появится личный промокод на скидку 5%.",published:"Спасибо! Ваш отзыв опубликован.",rejected:"Отзыв не прошёл проверку."})[state]||"";
  }
  show(order.state);
  if(form.hidden)return;
  for(let i=1;i<=5;i++){
    const label=document.createElement("label"), input=document.createElement("input");
    input.type="radio";input.name="rating";input.value=i;input.required=true;
    input.setAttribute("aria-label",i+" из 5");
    input.onchange=()=>Array.from(stars.children).forEach((el,j)=>el.classList.toggle("lit",j<i));
    label.append(input,reviewStar());stars.append(label);
  }
  const files=[],input=$("reviewFiles"),selection=$("reviewSelection");
  function refresh(){
    selection.replaceChildren();
    reviewGallery(selection,files,false,i=>{
      URL.revokeObjectURL(files.splice(i,1)[0].url);note.textContent="";refresh();
    });
    input.parentElement.hidden=files.length>=6;
    $("reviewFileLabel").textContent=files.length?"＋ Добавить ещё · "+files.length+" из 6":"＋ Добавить фото или видео";
  }
  clearReviewFiles=()=>{for(const x of files)URL.revokeObjectURL(x.url);files.length=0;refresh();};
  refresh();
  input.onchange=()=>{
    const batch=Array.from(input.files);input.value="";note.textContent="";
    if(files.length+batch.length>6){note.textContent="Можно добавить до 6 фото и видео.";return;}
    let total=files.reduce((s,x)=>s+x.file.size,0);
    const additions=[];
    for(const file of batch){
      const video=/^video\/(mp4|quicktime|webm)$/i.test(file.type)||/\.(mov|mp4|webm)$/i.test(file.name);
      if(!video&&!/^image\/(jpeg|png|webp)$/i.test(file.type)){
        note.textContent="Выберите фото JPEG, PNG, WebP или видео MP4, MOV, WebM.";return;
      }
      if(!file.size){note.textContent="Файл пуст. Выберите другой.";return;}
      if(!video&&file.size>25*1024**2){note.textContent="Размер одного фото — до 25 МБ.";return;}
      total+=file.size;
      if(total>100*1024**2){note.textContent="Общий размер фото и видео — до 100 МБ.";return;}
      additions.push({key:draftId(),file,kind:video?"video":"photo"});
    }
    for(const item of additions)files.push({...item,url:URL.createObjectURL(item.file)});
    refresh();
  };
  body.oninput=countReview;
  form.onsubmit=async e=>{
    e.preventDefault();
    if($("reviewSubmit").disabled)return;
    const data={name:$("reviewName").value,body:body.value,rating:Number(form.elements.rating.value),
      publish:$("reviewConsent").checked};
    if(!data.name.trim()||!data.body.trim()){note.textContent="Укажите имя и напишите отзыв.";return;}
    const controls=Array.from(form.elements).filter(el=>!el.disabled&&!el.classList.contains("reviewThumb"));
    controls.forEach(el=>el.disabled=true);
    try{
      data.media=await sendReviewFiles(id,files,note);
      note.textContent="Отправляем отзыв…";
      const result=await api("reviews/"+id,data);
      show(result.state);form.reset();clearReviewFiles();
    }catch(error){note.textContent=error.message;}
    finally{controls.forEach(el=>el.disabled=false);}
  };
}
async function loadReviews(pending=false,before="",focus=""){
  const list=$(pending?"pendingReviews":"publicReviews");
  if(!before)list.textContent="Загружаем отзывы…";
  try{
    const page=await api("reviews?pending="+Number(pending)+"&before="+(before||"9223372036854775807")+(focus?"&focus="+focus:""));
    if(!before)list.replaceChildren();
    list.querySelector(".moreReviews")?.remove();
    for(const item of page.items){
      const card=document.createElement("article"),title=document.createElement("strong");
      card.className="reviewCard";
      title.className="reviewByline";
      part(title,"span",item.name);
      part(title,"small",dateRU(item.submitted)+" · "+(typeof item.number==="number"?"№":"")+item.number);
      const score=document.createElement("div"),body=document.createElement("p");
      score.className="reviewScore";score.setAttribute("role","img");score.setAttribute("aria-label",item.rating+" из 5");
      for(let i=0;i<item.rating;i++)score.append(reviewStar());
      body.textContent=item.body;card.append(title,score,body);list.append(card);
      reviewGallery(card,item.media||item.photos.map(id=>({id,kind:"photo"})),pending);
      if(!pending)reviewResponse(card,item,!!(catalog?.admin && item.manager_ref));
      if(!pending && catalog?.admin && item.manager_ref){
        const remove=button("Удалить отзыв",async()=>{
          if(!confirm("Удалить отзыв к заказу №"+item.number+" вместе с вложениями и ответом? Выданный промокод сохранится."))return;
          remove.disabled=true;
          try{
            await api("reviews/"+(item.manager_ref||item.order_id)+"/moderate",{decision:"delete"});
            card.remove();
            if(!list.children.length)await loadReviews();
          }catch(e){remove.disabled=false;part(card,"small",e.message);}
        });
        remove.className="reviewDelete";card.append(remove);
      }
      if(pending)for(const decision of ["published","rejected"]){
        const b=document.createElement("button");b.type="button";
        b.textContent=decision==="published"?"Опубликовать и выдать 5%":"Отклонить";
        b.onclick=async()=>{
          if(!confirm(b.textContent+"?"))return;
          b.disabled=true;
          try{
            await api("reviews/"+item.order_id+"/moderate",{decision});
            if(decision==="published"){
              card.querySelectorAll(":scope > button").forEach(el=>el.remove());
              part(card,"small","Опубликовано. Промокод создан.");
              reviewResponse(card,item);
            }else card.textContent="Отзыв отклонён.";
            await loadPromos();
          }catch(e){$("status").textContent=e.message;b.disabled=false;}
        };
        card.append(b);
      }
    }
    if(!list.children.length)list.textContent=pending?"Нет отзывов на проверке.":"Здесь появятся первые отзывы о пластинках.";
    if(focus){
      if(!page.items.length)list.textContent="Этот отзыв уже обработан или недоступен.";
      const all=document.createElement("button");all.textContent="Все отзывы на проверке";
      all.onclick=()=>loadReviews(true);list.append(all);
    }
    if(page.next){
      const more=document.createElement("button");more.className="moreReviews";more.textContent="Показать ещё";
      more.onclick=()=>loadReviews(pending,page.next);list.append(more);
    }
  }catch(e){list.textContent=e.message;}
}

$("reviewManager").ontoggle=()=>{const manager=$("reviewManager");
  if(manager.open)loadReviews(true,"",manager.dataset.focus||"");
  delete manager.dataset.focus;};
const stageNames={waiting:"Ожидает оплаты",paid:"Оплачен",production:"В производстве",ready:"Заказ готов",sent:"Отправлен",completed:"Выполнен",cancelled:"Отменён"};
const dateRU=value=>new Date(typeof value==="number"?value*1000:value.replace(" ","T")+"Z").toLocaleDateString("ru-RU",{timeZone:"Europe/Moscow"});
function part(parent,tag,text){
  const node=document.createElement(tag);node.textContent=text;parent.append(node);return node;
}
function profileOrders(page){
  const list=$("myOrders");
  for(const order of page.orders){
    const target=list.children.length<5?list:$("pastOrders");
    const card=part(target,"article",""),item=catalog?.colors.find(c=>c.id===order.color_id);
    if(item && (Number.isInteger(item.atlas)||item.photo)){
      const img=part(card,"img","");img.alt="";img.loading="lazy";
      img.src=item.photo||"/assets/supplier/"+String(item.atlas).padStart(2,"0")+".jpg";
    }
    part(card,"small",orderTag(order)+" · "+dateRU(order.created_at)+(page.shared?" · "+order.channel:""));
    part(card,"strong",stageNames[order.stage]);
    part(card,"p",[order.color+" · всего "+order.quantity+" шт.",order.total!=null?money(order.total):""].join(" · "));
    if(order.pickup&&!order.paid_at&&!order.cancelled_at&&pickupPaymentName(order.pickup_payment)&&!order.payment_url)
      part(card,"small","Самовывоз · "+pickupPaymentName(order.pickup_payment).toLowerCase());
    if(!order.external&&!order.paid_at&&!order.cancelled_at&&!order.completed_at){
      if(order.deferred)part(card,"small","Оплата отложена. При получении платить не нужно.");
      else if(order.indefinite)part(card,"small","Бессрочная бронь");
      else if(order.expires_at)part(card,"small",(order.reserved?"Резерв до ":"Без резерва · заявка до ")+new Date(order.expires_at*1000).toLocaleString("ru-RU"));
      if(order.payment_url)card.append(button("Оплатить · "+money(order.total),()=>openCheckout(order.payment_url)));
      if(order.payment_pending)part(card,"small","ЮKassa · после оплаты обнови профиль, чтобы увидеть статус заказа и чек.");
      if(!order.deferred&&!order.payment_pending){const cancel=button("Отменить заказ",async()=>{
        if(!confirm("Отменить неоплаченный заказ "+orderTag(order)+"?"))return;
        cancel.disabled=true;
        try{await api("orders/"+order.id+"/withdraw",{});$("profileNav").click();}
        catch(e){cancel.disabled=false;part(card,"small",e.message);}
      });card.append(cancel);}
    }
    if(order.receipt_url){
      const receipt=part(card,"a","Открыть чек ↗");
      receipt.href=order.receipt_url;receipt.target="_blank";receipt.rel="noopener noreferrer";
    }
    showTracking(card,order);
    if(order.delivery_form)card.append(button(order.delivery_form==="edit"?"Изменить доставку":"Указать доставку",()=>openDelivery(order.id).catch(e=>$("status").textContent=e.message)));
    const more=part(card,"details","");part(more,"summary","Состав и история");
    part(more,"p",[(order.rpm||33)+" RPM",order.oz_fee?carrierName(order):!order.pickup&&"СДЭК",order.sleeve&&"Конверт",order.label&&"Яблоко",order.rush&&"Вне очереди"].filter(Boolean).join(" · "));
    for(const [i,tracks] of [order.tracklist_a,order.tracklist_b].entries()){
      const line=[order.durations?.[i],tracks?.join(", ")].filter(Boolean).join(" · ");
      if(line)part(more,"p",(i?"B · ":"A · ")+line);
    }
    const events=[["Оформлен",order.created_at],["Оплачен",order.paid_at],
      ...order.history.filter(x=>x.stage!=="paid"&&x.stage!=="cancelled").map(x=>[stageNames[x.stage],x.changed]),
      ["Выполнен",order.completed_at],["Отменён",order.cancelled_at]];
    for(const [label,at] of events)if(at)part(more,"small",dateRU(at)+" · "+label);
    if(order.external&&!order.cancelled_at&&!order.completed_at){
      part(more,"small",website?"Управление заказом доступно в Mini App.":"Управление заказом доступно на сайте.");
    }
    if(order.review==="invited")card.append(button("Оставить отзыв",()=>openReview(order.id).catch(e=>$("status").textContent=e.message)));
    else if(order.review && order.review!=="deleted"){
      part(card,"small","Отзыв · "+({pending:"на проверке",published:"опубликован",rejected:"отклонён"})[order.review]);
      if(order.body)part(more,"p",order.rating+"/5 · "+order.body);
      if(order.reply)reviewResponse(more,order,false);
    }
  }
  if(!list.children.length){
    part(list,"p","Здесь появятся ваши заказы.");
    const resume=!!picking||(!choosing&&!$("form").hidden);
    const create=button(resume?"Продолжить заказ":"Создать пластинку",()=>{
      if(picking||(!choosing&&!$("form").hidden))display("shop");else openShop();
    });
    create.className="action";list.append(create);
  }
  $("archive").hidden=!$("pastOrders").children.length&&!page.before;
  $("older").hidden=!page.before;
  $("older").onclick=async()=>{
    $("older").disabled=true;
    try{profileOrders(await api("profile?before="+page.before));}
    catch(e){$("status").textContent=e.message;}
    finally{$("older").disabled=false;}
  };
}
async function preferences(data){
  const field=$("updates");
  field.disabled=true;
  try{
    await api("profile",data);
    $("savedProfile").textContent="Сохранено";
  }catch(e){
    if(data.updates!==undefined)$("updates").checked=!data.updates;
    $("savedProfile").textContent=e.message;
  }finally{field.disabled=false;}
}
$("updates").onchange=()=>preferences({updates:$("updates").checked});
async function showProfile(promptLogin=true){
  if(!website && !tg?.initData)return;
  display("profile");
  if(promptLogin && website && catalog && !catalog.email_verified)openMail();
  $("draftSection").hidden=true;$("myDrafts").replaceChildren();
  $("archive").open=false;$("archive").hidden=true;$("pastOrders").replaceChildren();
  $("preferences").hidden=true;$("older").hidden=true;
  $("profileSummary").textContent="Загружаем профиль…";
  $("myOrders").replaceChildren();$("myCodes").replaceChildren();$("savedProfile").textContent="";
  try{
    const [page]=await Promise.all([api("profile"),catalog?null:load()]);
    $("profileSummary").textContent=page.shared?"Сайт и Telegram · заказано пластинок "+page.count:website&&!catalog.email_verified&&!page.count?"Войдите по почте, чтобы увидеть свои заказы.":(website?"Заказы по подтверждённой почте · пластинок: ":"Заказано пластинок: ")+page.count;
    $("preferences").hidden=website;$("updates").checked=page.updates;
    $("myOrders").replaceChildren();$("myCodes").replaceChildren();
    profileOrders(page);
    renderDrafts();
    $("claimByPhone").hidden=website;
    syncLinkState(page.linked,page.shared);
    renderProfileCodes(page.codes);
  }catch(e){$("profileSummary").textContent=e.message;}
};
function renderProfileCodes(codes){
    $("myCodes").replaceChildren();
    for(const code of codes){
      const card=part($("myCodes"),"article","");
      part(card,"strong",(code.personal?"Личный":"Общий")+" · скидка "+code.percent+"%");
      part(card,"p",code.code);
      card.append(copyButton(code.code));
      if(!website&&code.site_pass){
        const url="https://kroogvinyl.ru/#promo="+code.site_pass;
        card.append(button("Применить на сайте",()=>{
          if(tg?.openLink)tg.openLink(url);
          else window.open(url,"_blank","noopener,noreferrer");
        }));
        const copy=button("Скопировать код для сайта",()=>copyCode(copy,code.site_pass));
        card.append(copy);
        part(card,"small","На другом устройстве вставьте код для сайта в поле промокода. Не пересылайте его другим людям.");
      }
      if(code.expires_at)part(card,"small","До "+new Date(code.expires_at*1000).toLocaleString("ru-RU",{timeZone:"Europe/Moscow"})+" МСК");
      card.append(button("Применить",async()=>{
        await openShop();
        if(!color||!catalog.colors.some(c=>c.stock>0))return;
        resetPromo();$("promoCode").value=code.code;$("promoEntry").open=true;
        const ok=await applyPromo();
        $("status").textContent=ok?"Промокод выбран. Выберите цвет пластинки.":$("promoMessage").textContent;
      }));
    }
    if(!codes.length)$("myCodes").textContent="Действующих промокодов пока нет.";
}
$("claimByPhone").onclick=()=>{
  if(website)return;
  const btn=$("claimByPhone"),status=$("claimStatus");
  btn.disabled=true;status.hidden=false;
  status.textContent="Подтвердите свой номер в Telegram.";
  try{
    window.Telegram.WebApp.requestContact(async sent=>{
      try{
        if(!sent){status.textContent="Номер не передан.";return;}
        status.textContent="Проверяем промокоды…";
        const old=$("myCodes").textContent;
        for(const ms of [350,950,2200]){
          await new Promise(resolve=>setTimeout(resolve,ms));
          if(document.body.dataset.panel!=="profile"){status.hidden=true;return;}
          const {codes}=await api("promo-codes");
          renderProfileCodes(codes);
          if($("myCodes").textContent!==old){
            status.textContent="Список промокодов обновлён.";return;
          }
        }
        status.textContent="Новых доступных кодов пока нет. Если код выдан недавно, откройте профиль ещё раз.";
      }catch(e){status.textContent=e.message;}
      finally{btn.disabled=false;}
    });
  }catch{
    btn.disabled=false;status.textContent="Для подтверждения номера обновите Telegram и откройте Mini App заново.";
  }
};
$("profileNav").onclick=()=>showProfile();
async function discardRecovery(){
  try{
    if(builder)await builder.clearAuto();
    else await (await studioModule()).deleteDraft(recoveryKey())
  }catch{/* Logout still needs to finish if storage is unavailable. */}
}
$("profileLogout").onclick=async()=>{
  if(!website)return;
  $("profileLogout").disabled=true;
  $("logoutStatus").textContent="";
  try{
    await api("logout",{});
    await discardRecovery();
    $("profile").hidden=true;
    try{localStorage.setItem("kroog.logout",String(Date.now()));}catch{}
    location.replace("/?profile=guest");
  }catch(e){
    $("logoutStatus").textContent=e.message;
    $("profileLogout").disabled=false;
  }
};
if(website){
  window.addEventListener("storage",e=>{
    if(e.key==="kroog.logout")discardRecovery().finally(()=>location.reload());
  });
  window.addEventListener("pageshow",e=>{if(e.persisted)location.reload();});
}
async function loadAvatar(){
  if(!tg?.initData)return;
  const target=$("avatar");
  async function decoded(src){
    const img=new Image();
    img.referrerPolicy="no-referrer";
    img.src=src;
    await img.decode();
    return src;
  }
  async function fromTelegram(){
    const user=JSON.parse(new URLSearchParams(tg.initData).get("user")||"{}");
    const url=user.photo_url;
    if(!/^https:\/\/(?:[a-z0-9-]+\.)*(?:t\.me|telegram\.org|telegram-cdn\.org|telesco\.pe|telegram-cdn\.net)\/(?![^?#]*\.svg(?:[?#]|$))[^?#]+/i.test(url))throw Error();
    return decoded(url);
  }
  async function fromBot(){
    const response=await fetch("/api/avatar",{headers:{"X-Telegram-Init-Data":tg?.initData || ""},cache:"no-store"});
    if(!response.ok)throw Error();
    const src=URL.createObjectURL(await response.blob());
    try{return await decoded(src);}catch(e){URL.revokeObjectURL(src);throw e;}
  }
  const botPhoto=fromBot();
  const src=await Promise.any([botPhoto,fromTelegram()]);
  botPhoto.then(blob=>{if(blob!==src)URL.revokeObjectURL(blob);},()=>{});
  target.referrerPolicy="no-referrer";
  target.src=src;
  const heading=$("profile").querySelector("h1");
  if(heading && !$("profilePhoto")){
    const photo=new Image(42,42);
    photo.id="profilePhoto";photo.alt="";photo.referrerPolicy="no-referrer";
    photo.style.cssText="border-radius:50%;object-fit:cover;vertical-align:middle;margin-right:12px";
    photo.src=src;
    heading.prepend(photo);
  }
}
function offers(codes=[]){
  catalog.codes=[...codes].sort((a,b)=>b.percent-a.percent||(a.expires_at??Infinity)-(b.expires_at??Infinity));
  const area=$("personalOffers");area.replaceChildren();area.hidden=!catalog.codes.length;
  $("promoInputLabel").textContent=catalog.codes.length?"Другой промокод":"Промокод";
  for(const code of catalog.codes){
    const option=button("",async()=>{
      if(option.getAttribute("aria-pressed")==="true"||busy)return;
      $("promoCode").value=code.code;
      await applyPromo();
    });
    option.dataset.code=code.code;
    const description=part(option,"span","−"+code.percent+"% · "+code.code);
    part(description,"small",code.personal?"Личный":"Общий");
    part(option,"span","Применить");
    area.append(option);
  }
}
function updatePromoChoice(volumePct){
  if(autoPromo){
    const best=catalog?.codes?.find(c=>c.personal&&(!c.expires_at||c.expires_at*1000>Date.now()));
    activePromo=best&&best.percent>volumePct?best:null;
    $("promoCode").value="";
    $("promoMessage").textContent=best&&!activePromo?"Скидка за тираж выгоднее или равна. Промокод сохранится.":"";
  }
  const wins=activePromo&&activePromo.percent>volumePct;
  $("promoSummary").textContent=wins?"−"+activePromo.percent+"%":catalog?.codes?.length?"("+catalog.codes.length+")":"";
  $("removePromo").hidden=!activePromo&&!$("promoCode").value;
  for(const option of $("personalOffers").children){
    const selected=activePromo?.code===option.dataset.code;
    option.setAttribute("aria-pressed",String(selected));
    option.lastElementChild.textContent=selected?(wins?"Применён":"Выбран"):"Применить";
  }
}
const botUrl="https://t.me/kroog_vinyl_bot";
const linkDialog=$("linkDialog");
let linkAttempt=null;
function syncLinkState(linked=catalog.linked,shared=catalog.shared){
  catalog.shared=Boolean(shared);
  catalog.linked=Boolean(linked);
  const guest=website&&!catalog.email_verified;
  $("profileLink").hidden=guest;
  const full=catalog.shared;
  $("pairAccount").hidden=guest||full;
  $("checkoutLink").hidden=!website||guest||full;
  $("sitePromoLink").hidden=!website||guest||full||!!incomingPromo;
  if(!catalog.linked||guest)$("checkoutLinked").hidden=true;
  const label=catalog.linked?"Объединить заказы и черновики":"Привязать Telegram к сайту";
  $("linkAtOrder").textContent=$("sitePromoLink").textContent=label;
  $("linkAtProfile").textContent=full?(website?"Открыть Telegram":"Открыть сайт"):label;
  $("linkHint").textContent=full?"Telegram привязан. Заказы, черновики и промокоды доступны в обоих профилях.":
    catalog.linked?"Промокоды уже общие. Подтвердите привязку ещё раз, чтобы видеть заказы и черновики в обоих профилях.":
    website?"Заказы, черновики и промокоды будут доступны в обоих профилях.":"Подтвердите почту прямо здесь. Открывать сайт не нужно.";
  if(full){
    $("pairAccount").open=false;$("pairResult").hidden=true;$("pairValue").value="";
    $("pairCode").value="";$("pairStatus").textContent="";
  }
}
function linkRequest(attempt,action){
  return api("telegram-link",action?{action}:null,{"X-Kroog-Link":attempt.token});
}
function endAttempt(cancel=true){
  const current=linkAttempt;
  linkAttempt=null;
  clearTimeout(current?.timer);
  $("linkTelegram").removeAttribute("href");
  $("linkQR").hidden=true;
  $("linkQR").width=0;
  if(cancel&&current?.token)linkRequest(current,"cancel").catch(()=>{});
}
function linkedWallet(result){
  endAttempt(false);
  if(linkDialog.open)linkDialog.close();
  if(!activePromo&&$("promoCode").value.trim())autoPromo=true;
  refreshWallet(result,true);
  $("checkoutLinked").hidden=$("checkoutStep").hidden;
  if(document.body.dataset.panel==="shop"&&!$("colors").hidden&&!incomingPromo){
    $("sitePromoText").textContent="Telegram привязан. Личные промокоды доступны на сайте и в Mini App.";
    $("sitePromoAdd").hidden=$("sitePromoLogin").hidden=true;
    $("sitePromo").hidden=false;
  }
  if(document.body.dataset.panel==="profile")showProfile(false);
}
function linkError(error){
  endAttempt();
  $("linkWait").hidden=$("finishLink").hidden=$("linkTerms").hidden=true;
  $("linkStatus").textContent=error.message;
  $("retryLink").hidden=false;
}
async function linkQR(attempt,url){
  if(!matchMedia("(min-width:680px)").matches)return;
  const {qr}=await import(builderPath.replace("/builder.js","/label-tools.js"));
  if(linkAttempt!==attempt||attempt.approved)return;
  const symbol=qr(0,"M");
  symbol.addData(url);symbol.make();
  const canvas=$("linkQR"),n=symbol.getModuleCount(),ctx=canvas.getContext("2d");
  canvas.height=canvas.width=(n+8)*5;
  ctx.fillStyle="#fff";ctx.fillRect(0,0,canvas.width,canvas.height);
  ctx.fillStyle="#4a1513";
  for(let i=0;i<n;i++)for(let j=0;j<n;j++)
    if(symbol.isDark(i,j))ctx.fillRect((j+4)*5,(i+4)*5,5,5);
  canvas.hidden=false;
  $("linkStatus").textContent="Отсканируйте QR-код телефоном или откройте бота на компьютере.";
}
async function checkLink(){
  const attempt=linkAttempt;
  if(!attempt?.token||attempt.checking||attempt.approved||document.hidden||!linkDialog.open)return;
  clearTimeout(attempt.timer);attempt.checking=true;
  try{
    const result=await linkRequest(attempt);
    if(attempt!==linkAttempt)return;
    if(result.shared){linkedWallet(result);return;}
    if(result.approved){
      attempt.approved=true;
      $("linkWait").hidden=$("linkOffline").hidden=true;
      $("linkStatus").textContent="Привязать "+result.label+" к вашему профилю на сайте?";
      $("finishLink").hidden=false;
      $("finishLink").focus();
    }
  }catch(e){
    if(attempt!==linkAttempt)return;
    if(e.status&&e.status<500){linkError(e);return;}
    $("linkStatus").textContent="Проверим привязку, когда сайт снова будет доступен.";
  }finally{
    attempt.checking=false;
    if(attempt===linkAttempt&&!attempt.approved)attempt.timer=setTimeout(checkLink,2500);
  }
}
async function beginLink(){
  if(!website||!catalog.email_verified||catalog.shared||linkAttempt)return;
  wantsLink=false;
  const attempt=linkAttempt={};
  $("linkStatus").textContent="Готовим ссылку…";
  $("linkOffline").hidden=$("linkWait").hidden=$("finishLink").hidden=$("retryLink").hidden=true;
  $("linkTerms").hidden=false;
  if(!linkDialog.open)linkDialog.showModal();
  try{
    const result=await api("telegram-link",{action:"begin",sharing:true});
    if(attempt!==linkAttempt){
      if(result.token)linkRequest(result,"cancel").catch(()=>{});
      return;
    }
    if(result.linked){linkedWallet(result);return;}
    attempt.token=result.token;
    const url=botUrl+"?start=link_"+result.token;
    $("linkTelegram").href=url;
    $("linkNumber").textContent="Запрос № "+result.number+" · "+Math.floor(result.lifetime/60)+" минут";
    $("linkStatus").textContent="Откройте бота «Круга» и подтвердите привязку.";
    $("linkOffline").hidden=false;
    $("linkWait").hidden=false;
    linkQR(attempt,url).catch(()=>{});
    attempt.timer=setTimeout(checkLink,2500);
  }catch(e){if(attempt===linkAttempt)linkError(e);}
}
$("finishLink").onclick=async()=>{
  const attempt=linkAttempt;
  if(!attempt?.approved)return;
  $("finishLink").disabled=$("closeLink").disabled=true;
  try{
    const result=await linkRequest(attempt,"confirm");
    if(linkAttempt===attempt)linkedWallet(result);
  }catch(e){if(linkAttempt===attempt)linkError(e);}
  finally{$("finishLink").disabled=$("closeLink").disabled=false;}
};
$("linkAtProfile").onclick=()=>{
  if(website){
    if(catalog.shared)window.open(botUrl,"_blank","noopener,noreferrer");
    else beginLink();
    return;
  }
  if(!catalog.shared){openPairMail();return;}
  const url="https://kroogvinyl.ru/";
  if(tg?.openLink)tg.openLink(url);
  else window.open(url,"_blank","noopener,noreferrer");
};
$("sitePromoLink").onclick=$("linkAtOrder").onclick=$("retryLink").onclick=beginLink;
$("closeLink").onclick=()=>linkDialog.close();
linkDialog.oncancel=e=>{if($("closeLink").disabled)e.preventDefault();};
linkDialog.onclose=()=>{if(!linkDialog.open)endAttempt();};
window.addEventListener("focus",checkLink);
document.addEventListener("visibilitychange",async()=>{
  if(document.hidden||!catalog||busy)return;
  if(linkDialog.open){checkLink();return;}
  if(document.body.dataset.panel==="profile"){
    const page=await api("profile").catch(()=>null);
    if(page?.codes&&document.body.dataset.panel==="profile"){
      if(page.shared!==undefined&&page.shared!==catalog.shared){await showProfile(false);return;}
      syncLinkState(page.linked,page.shared);
      renderProfileCodes(page.codes);
      renderDrafts();
    }
  }else if(document.body.dataset.panel==="shop"&&!$("checkoutStep").hidden)await refreshOffers();
});
function syncLogin(){
  const guest=!catalog.email_verified;
  $("profileLogin").hidden=!guest;
  $("profileLogout").hidden=guest;
  syncLinkState();
  $("contact").parentElement.hidden=guest;
  $("contact").disabled=guest;
  $("orderLogin").hidden=false;
  $("orderLogin").textContent=guest?"Войти по почте":"Подтвердить другую почту";
}
function openPairMail(){
  if(website||$("mailDialog").open||catalog.shared)return;
  $("mailDialog").returnValue="";$("verification").hidden=false;
  $("mailTitle").textContent="Привязать Telegram к сайту";
  $("mailIntro").textContent="Укажите почту для входа на сайт. После подтверждения заказы, черновики с файлами и промокоды будут видны в обоих профилях. Лимит резерва станет общим.";
  $("mailPrivacy").textContent="Код придёт на почту. Введите его здесь, без перехода на сайт.";
  $("verifyCode").textContent="Подтвердить привязку";
  $("mailDialog").showModal();
  ($("checkCode").hidden?$("loginEmail"):$("mailCode")).focus();
}
function openMail(){
  if(!website || $("mailDialog").open)return;
  $("mailDialog").returnValue="";
  $("mailIntro").textContent=wantsLink?"Подтвердите почту профиля, к которому хотите привязать Telegram.":incomingPromo?"Подтвердите почту, чтобы добавить личный промокод из Telegram в профиль на сайте.":"Введите почту, чтобы оформить заказ или открыть профиль.";
  if(!$("loginEmail").value)$("loginEmail").value=$("contact").value;
  $("mailDialog").showModal();
  ($("checkCode").hidden?$("loginEmail"):$("mailCode")).focus();
}
$("orderLogin").onclick=$("profileLogin").onclick=openMail;
$("closeMail").onclick=()=>$("mailDialog").close();
$("mailDialog").addEventListener("close",()=>{if($("mailDialog").returnValue!=="verified")wantsLink=false;});
const mailWaits=new Map();
let mailTimer,lastMailSent="";
function mailAddress(){return $("loginEmail").value.trim().toLowerCase()}
function refreshSend(){
  clearTimeout(mailTimer);
  const seconds=Math.ceil(((mailWaits.get(mailAddress())||0)-Date.now())/1000);
  $("sendCode").disabled=$("loginEmail").readOnly||seconds>0;
  $("sendCode").textContent=seconds>0?"Запросить код через "+seconds+" с":
    $("checkCode").hidden?"Получить код на почту":"Отправить ещё раз";
  if(seconds>0)mailTimer=setTimeout(refreshSend,1000);
}
$("loginEmail").oninput=()=>{
  $("checkCode").hidden=!lastMailSent||lastMailSent!==mailAddress();
  $("mailCode").value="";$("mailStatus").textContent="";
  $("captchaBox").hidden=true;$("captchaInput").value="";
  refreshSend();
};
$("mailDialog").onkeydown=e=>{
  if(e.key==="Enter" && e.target.tagName==="INPUT"){
    e.preventDefault();$(e.target.id==="mailCode"?"verifyCode":"sendCode").click();
  }
};
$("verification").hidden=!website;
$("pairCode").hidden=!website;
$("pairButton").textContent=website?"Связать":"Получить код";
async function copyCode(target,value,field){
  const original="Скопировать код";
  try{
    await navigator.clipboard.writeText(value);
  }catch{
    const source=field||document.createElement("input");
    if(!field){source.readOnly=true;source.value=value;target.after(source);}
    source.focus();source.select();source.setSelectionRange(0,value.length);
    let ok=false;
    try{ok=document.execCommand("copy");}catch{}
    if(!field)source.remove();
    if(!ok){prompt("Скопируйте код",value);return;}
  }
  target.textContent="Скопировано";
  setTimeout(()=>target.textContent=original,1800);
}
function copyButton(code){
  const b=button("Скопировать код",()=>copyCode(b,code));
  return b;
}
let pairExpiry;
$("pairCopy").onclick=()=>copyCode($("pairCopy"),$("pairValue").value,$("pairValue"));
$("pairValue").onclick=()=> $("pairValue").select();
$("pairButton").onclick=async()=>{
  try{
    const r=await api("pair",{code:$("pairCode").value,sharing:true});
    if(website){
      $("pairCode").value="";
      $("pairStatus").textContent="Аккаунты связаны.";
      linkedWallet(await api("promo-codes"));
    }else{
      clearTimeout(pairExpiry);
      $("pairValue").value=r.code;
      $("pairResult").hidden=false;
      $("pairStatus").textContent="Код действует 10 минут. Введите его только на kroogvinyl.ru.";
      pairExpiry=setTimeout(()=>{
        $("pairResult").hidden=true;$("pairValue").value="";
        $("pairStatus").textContent="Срок действия кода истёк.";
      },600000);
    }
  }catch(e){$("pairStatus").textContent=e.message;}
};
$("sendCode").onclick=async()=>{
  if(!$("loginEmail").reportValidity())return;
  $("loginEmail").readOnly=true;$("verifyCode").disabled=$("sendCode").disabled=true;
  const address=mailAddress(),answer=$("captchaInput").value.trim();
  try{
    const result=await api(website?"email/send":"link-email/send",{contact:address,answer});
    $("captchaBox").hidden=!result.challenge;
    $("captchaInput").value="";
    if(result.challenge){
      $("captchaImage").src="data:image/png;base64,"+result.challenge;
      $("mailStatus").textContent=answer?"Картинка обновилась. Введите новые цифры.":"Введите цифры с картинки и снова запросите код.";
      $("captchaInput").focus();return;
    }
    lastMailSent=address;mailWaits.set(address,Date.now()+60000);
    $("checkCode").hidden=false;$("mailCode").value="";$("mailCode").focus();
    $("mailStatus").textContent="Код действует 10 минут. Если в почте опечатка, исправьте адрес и запросите код сразу.";
  }catch(e){
    if(e.retryAfter>0)mailWaits.set(address,Date.now()+1000*e.retryAfter);
    $("mailStatus").textContent=e.retryAfter>0?"Достигнут лимит отправки. Дождитесь окончания отсчёта или введите полученный код.":e.message;
  }
  finally{$("loginEmail").readOnly=false;$("verifyCode").disabled=false;refreshSend();}
};
$("verifyCode").onclick=async()=>{
  $("loginEmail").readOnly=true;$("verifyCode").disabled=$("sendCode").disabled=true;
  try{
    const proof={contact:$("loginEmail").value,code:$("mailCode").value.trim()};
    if(!website){
      await api("link-email/check",proof);
      lastMailSent="";$("loginEmail").value="";$("loginEmail").oninput();
      $("mailDialog").close("verified");
      linkedWallet(await api("promo-codes"));
      return;
    }
    await api("email/check",proof);
    resetPromo();
    await load();
    $("contact").value=$("loginEmail").value.trim();requestId=null;
    lastMailSent="";$("loginEmail").oninput();syncLogin();$("mailDialog").close("verified");
    if(incomingPromo)await acceptIncomingPromo();
    if(wantsLink){wantsLink=false;if(catalog.shared)await showProfile(false);else beginLink();}
    if(restockBusy)return;
    const orderId=new URLSearchParams(location.search).get("order");
    if(catalog.admin && /^[0-9]+$/.test(orderId)){await detail(orderId);return;}
    if(document.body.dataset.panel==="inquiry"){$("inquiryContact").value=$("contact").value;$("status").textContent="Почта подтверждена. Нажмите «Узнать о поступлении».";return;}
    if(document.body.dataset.panel==="profile")$("profileNav").click();
    else prices();
  }catch(e){$("mailStatus").textContent=e.message;}
  finally{$("loginEmail").readOnly=false;$("verifyCode").disabled=false;refreshSend();}
};
async function start(){
  try{tg?.ready?.();tg?.expand?.();}catch{}
  display("shop");
  if(!website && !tg?.initData && !window.Telegram?.WebApp){
    for(let i=0;i<40&&!window.Telegram?.WebApp;i++)await new Promise(r=>setTimeout(r,100));
    tg=window.Telegram?.WebApp;
  }
  if (!website && !tg?.initData) throw Error("Откройте магазин кнопкой «Заказать» в @kroog_vinyl_bot.");
  $("bootText").textContent="Загружаем данные…";
  try {
    const params=new URLSearchParams(location.search),delivery=params.get("delivery");
    if(/^[0-9]+$/.test(params.get("review"))){await openReview(params.get("review"));return;}
    if(delivery && /^\d+$/.test(delivery)){await openDelivery(delivery);return;}
    await load();
    if(wantsLink){
      if(!catalog.email_verified)openMail();
      else if(catalog.shared){wantsLink=false;await showProfile(false);}
      else beginLink();
      return;
    }
    if(incomingPromo){
      $("sitePromo").hidden=false;
      $("sitePromoText").textContent="Личный промокод из Telegram можно добавить только в один профиль сайта.";
      if(!catalog.email_verified){
        $("sitePromoLogin").hidden=true;
        $("sitePromoAdd").textContent="Войти и получить скидку";
        openMail();
      }
      return;
    }
    if(!website&&params.get("linkEmail")==="1"){
      params.delete("linkEmail");history.replaceState(null,"",location.pathname+(params.size?"?"+params:"")+location.hash);
      await showProfile(false);openPairMail();return;
    }
    if(website && params.get("profile")==="orders"){await showProfile(true);return;}
    if(website && params.get("profile")==="guest"){
      history.replaceState(null,"","/");
      await showProfile(false);
      return;
    }
    if(catalog.admin && /^[0-9]+$/.test(params.get("moderate"))){
      display("inventory");$("reviewManager").dataset.focus=params.get("moderate");$("reviewManager").open=true;
      await Promise.all([loadOrders(),loadPromos(),loadInquiries()]);return;
    }
    const id=params.get("order");
    if(id && /^\d+$/.test(id)){
      if(catalog.admin)await detail(id);
      else if(website&&!catalog.email_verified)openMail();
    }
  }
  catch(e){throw e;}
}
Promise.all([start(),Promise.race([window.kroogStyles,new Promise(resolve=>setTimeout(()=>resolve(true),3500))])]).then(([,styled])=>{
  if(styled===false)throw Error("Не удалось загрузить оформление. Попробуйте ещё раз.");
  clearTimeout(window.kroogTimer);
  $("boot").remove();
  window.kroogStarted=true;
  const method=location.hash.match(/^#ozon=([1-9][0-9]{0,18})$/);
  if(website&&catalog?.admin&&["#stock","#backups"].includes(location.hash)){
    const backups=location.hash==="#backups";
    history.replaceState(null,"",location.pathname);
    $("stockNav").click();
    if(backups)$("stockSettings").open=true;
    const panel=$(backups?"backupManager":"colorManager");
    panel.open=true;panel.scrollIntoView();
  }
  if(website&&location.hash==="#payment"){
    history.replaceState(null,"",location.pathname);
    $("checkoutReturn").hidden=false;
    $("checkoutReturn").scrollIntoView();
  }
  if(website&&catalog?.admin&&location.hash==="#checkout"){
    history.replaceState(null,"",location.pathname);
    $("stockNav").click();
    $("stockSettings").open=true;
    $("checkoutSettings").open=true;
    $("checkoutSettings").scrollIntoView();
  }
  if(website&&catalog?.admin&&["#cdek","#mail","#receipts","#robokassa"].includes(location.hash)){
    const panel=$(({"#mail":"outgoingMail","#receipts":"npdManager","#robokassa":"rkSettings"})[location.hash]||"cdekManager");
    history.replaceState(null,"",location.pathname);
    $("stockNav").click();
    $("stockSettings").open=true;
    panel.open=true;
    panel.scrollIntoView();
  }
  if(website&&catalog?.admin&&method){
    history.replaceState(null,"",location.pathname);
    $("ozMethod").value=method[1];
    $("stockNav").click();
    $("stockSettings").open=true;
    $("ozonManager").open=true;
    $("ozonManager").scrollIntoView();
  }
  loadAvatar().catch(()=>{});
  try{window.startBackground?.();}catch{}
}).catch(e=>{
  $("bootText").textContent=e.message||"Не удалось открыть магазин.";
  window.showRetry();
  window.kroogReady();
});

let financeScript;
$("profileFinance").onclick=$("stockFinance").onclick=async()=>{
  if(!catalog?.finance)return;
  display("finance");
  $("finStatus").textContent="Загружаем отчёт…";
  try{
    if(!financeScript)financeScript=new Promise((resolve,reject)=>{
      const s=document.createElement("script");
      s.src=document.querySelector('script[src*="/assets/shop.js"]').src.replace("/shop.js","/finance.js");
      s.onload=resolve;s.onerror=reject;document.head.append(s);
    });
    await financeScript;
    window.openFinance();
  }catch{financeScript=null;$("finStatus").textContent="Не удалось загрузить отчёт. Обновите страницу.";}
};

function openCheckout(url){
  if(tg?.openLink)tg.openLink(url);else location.assign(url);
}
$("rkTest").onclick=async()=>{
  try{const res=await api("robokassa/test",{});openCheckout(res.url);}
  catch(e){alert(e.message);}
};

let postalRevision=0;
$("postalForm").oninput=()=>{postalRevision++;$("postalResult").textContent="";};
$("postalForm").onsubmit=async event=>{
  event.preventDefault();
  const form=event.currentTarget,submit=form.querySelector("button"),result=$("postalResult");
  const data=Object.fromEntries(new FormData(form));
  for(const key of ["weight","length","width","height"])data[key]=Number(data[key]);
  const revision=++postalRevision;
  submit.disabled=true;result.textContent="Запрашиваем тариф…";
  try{
    const r=await api("postal/quote",data);
    if(revision!==postalRevision)return;
    const days=r.days?(r.days[0]===r.days[1]?r.days[0]:r.days.join("–")):null;
    result.textContent=["Ориентировочно "+money(r.kopecks/100)+" с НДС",
      days===null?"Срок не указан":"Срок в днях · "+days,
      "Объёмный вес · "+r.volume+" г","Расчётный вес · "+r.weight+" г"].join("\n");
  }catch(e){if(revision===postalRevision)result.textContent=e.message;}
  finally{submit.disabled=false;}
};

$("postalQty").onchange=()=>{
  const qty=Number($("postalQty").value);
  if(!qty)return;
  const fields=$("postalForm").elements;
  for(const [key,value] of Object.entries({length:33,width:33,height:3,weight:100+200*qty})){
    fields.namedItem(key).value=value;
  }
  $("postalForm").dispatchEvent(new Event("input"));
};
$("postalForm").addEventListener("input",e=>{
  if(["weight","length","width","height"].includes(e.target.name))$("postalQty").value="";
});

function clearCdekKeys(){
  $("cdekClientId").value="";
  $("cdekClientSecret").value="";
}
async function cdekSetup(op){
  if(!catalog?.admin || $("cdekSave").disabled)return;
  const note=$("cdekState"),payload={op};
  const controls=["cdekSave","cdekCheck","cdekDelete","cdekClientId","cdekClientSecret"].map($);
  if(op==="connect"){
    payload.client_id=$("cdekClientId").value.trim();
    payload.client_secret=$("cdekClientSecret").value.trim();
    if(!payload.client_id||!payload.client_secret){note.textContent="Заполните оба поля.";return;}
    clearCdekKeys();
  }
  if(op==="disconnect"&&!confirm("Удалить сохранённые ключи СДЭК с сервера мастерской?"))return;
  for(const control of controls)control.disabled=true;
  note.textContent=op==="status"?"Проверяем настройки…":op==="disconnect"?"Удаляем ключи…":"Проверяем доступ и стоимость доставки…";
  try{
    const r=await api("cdek/setup",payload);
    catalog.cdek_available=r.saved;
    $("cdekCheck").hidden=$("cdekDelete").hidden=!r.saved;
    $("cdekEditor").open=!r.saved;
    clearCdekKeys();
    note.textContent=r.verified?"СДЭК подключён. Доставка между пунктами от "+money(r.price)+".":
      r.saved?"Ключи сохранены.":op==="disconnect"?"Ключи удалены.":"";
  }catch(e){
    note.textContent=e.message;
  }finally{for(const control of controls)control.disabled=false;}
}
$("cdekManager").ontoggle=()=>{if($("cdekManager").open)cdekSetup("status");else clearCdekKeys();};
$("cdekEditor").ontoggle=()=>{if(!$("cdekEditor").open)clearCdekKeys();};
$("cdekSave").onclick=()=>cdekSetup("connect");
$("cdekCheck").onclick=()=>cdekSetup("check");
$("cdekDelete").onclick=()=>cdekSetup("disconnect");
window.addEventListener("pagehide",clearCdekKeys);

function clearOzon(){ $("ozId").value="";$("ozSecret").value=""; }
async function ozonSetup(op){
  if(!catalog?.admin)return;
  const payload={op},note=$("ozResult"),controls=[$("ozConnect"),$("ozCheck"),$("ozRemove")];
  if(op==="connect"){
    payload.client_id=$("ozId").value.trim();
    payload.client_secret=$("ozSecret").value.trim();
    if(!payload.client_id||!payload.client_secret){note.textContent="Заполните оба поля.";return;}
    clearOzon();
  }
  if(op==="disconnect"&&!confirm("Удалить сохранённые ключи Ozon с сервера мастерской?"))return;
  for(const b of controls)b.disabled=true;
  note.textContent="Проверяем…";
  try{
    const r=await api("ozon/setup",payload);
    $("ozCheck").hidden=$("ozRemove").hidden=!r.saved;
    $("ozEditor").open=!r.saved;
    $("ozPreview").hidden=!r.saved;
    if(op==="status"&&!$("ozMethod").value)$("ozMethod").value=r.method||"";
    if(op==="disconnect"||op==="connect"){$("ozMethod").value="";resetSample();}
    if(r.method&&!$("ozMethod").value)$("ozMethod").value=r.method;
    if(r.method&&r.saved&&r.method===$("ozMethod").value)openOzPicker(r.method);
    note.textContent=r.verified?"Ozon подтвердил доступ к API.":r.saved?"Ключи сохранены.":"Ключей на сервере нет.";
    if(r.method)note.textContent+=r.posting?" Доступ к отправлениям подтверждён.":" Продажи через Ozon недоступны. Проверьте право delivery-api.posting и загрузку ПВЗ.";
  }catch(e){note.textContent=e.message;}
  finally{for(const b of controls)b.disabled=false;}
}
function clearMailPassword(){
  $("outgoingPassword").value="";
  $("checkMail").textContent="Проверить подключение";
}
$("outgoingPassword").oninput=()=>{
  $("checkMail").textContent=$("outgoingPassword").value?"Проверить и сохранить":"Проверить подключение";
  $("outgoingStatus").textContent="";
};
$("outgoingMail").ontoggle=()=>{if(!$("outgoingMail").open)clearMailPassword();};
$("mailSetup").onsubmit=async event=>{
  event.preventDefault();
  if(!catalog.admin||$("checkMail").disabled)return;
  const password=$("outgoingPassword").value;
  clearMailPassword();
  $("checkMail").disabled=$("outgoingPassword").disabled=true;
  $("outgoingStatus").textContent="Проверяем подключение…";
  try{
    await api("mail/setup",password?{password}:{});
    $("outgoingStatus").textContent=password?"Подключение проверено. Пароль сохранён.":"Почтовый сервер принял пароль.";
  }catch(e){$("outgoingStatus").textContent=e.message;}
  finally{$("checkMail").disabled=$("outgoingPassword").disabled=false;}
};
$("stockSettings").ontoggle=()=>{
  if(!$("stockSettings").open)$("outgoingMail").open=false;
  if(!$("stockSettings").open){$("checkoutSettings").open=false;clearDeviceCode();$("npdManager").open=false;$("backupManager").open=false;$("cdekManager").open=false;$("ozonManager").open=false;$("postalManager").open=false;}
};
$("ozonManager").ontoggle=()=>{if($("ozonManager").open)ozonSetup("status");else clearOzon();};
$("ozEditor").ontoggle=()=>{if(!$("ozEditor").open)clearOzon();};
$("ozConnect").onclick=()=>ozonSetup("connect");
$("ozRemove").onclick=()=>ozonSetup("disconnect");
$("ozCheck").onclick=()=>ozonSetup("check");
window.addEventListener("pagehide",clearOzon);

let ozPicker;
function openOzPicker(method){
  ozPicker?.close();
  ozPicker=setupPickup(null,{ozon:{method,select(p){
    $("ozPoint").replaceChildren(new Option(p.address,p.code));
    $("ozFields").hidden=false;
    $("ozOut").textContent="";
  }}});
}
function resetSample(){
  ozPicker?.close();ozPicker=null;
  $("ozFields").hidden=true;
  $("ozPoint").replaceChildren();
  $("ozPhone").value="";
  $("ozOut").textContent="";
}
$("ozMethod").oninput=resetSample;
$("ozPreview").oninput=()=>{$("ozOut").textContent="";};
async function previewOzon(op){
  if(!catalog?.admin)return;
  const out=$("ozOut"), method=$("ozMethod").value.trim();
  if(op==="points"){
    $("ozFields").hidden=true;
    $("ozPoint").replaceChildren();
    if(ozPicker)openOzPicker(method);
  }
  if(!/^[1-9][0-9]{0,18}$/.test(method)){out.textContent="Проверьте ID метода.";return;}
  const payload={op,method};
  if(op==="quote")Object.assign(payload,{point:$("ozPoint").value,qty:Number($("ozQty").value),
    phone:$("ozPhone").value,amount:$("ozAmount").value.trim()});
  const controls=[...$("ozPreview").elements,$("ozRemove"),$("ozConnect")];
  controls.forEach(b=>b.disabled=true);
  out.textContent="Запрашиваем данные Ozon…";
  try{
    const r=await api("ozon/setup",payload);
    if(op==="points"){
      $("ozPoint").replaceChildren(...r.points.map(p=>new Option(p.address,p.id)));
      $("ozFields").hidden=false;
      out.textContent="Выберите любой ПВЗ из выборки для пробного расчёта.";
    }else{
      $("ozPhone").value="";
      openOzPicker(method);
      const total=((Math.round(Number(r.delivery)*100)+Math.round(Number(r.insurance)*100))/100).toLocaleString("ru-RU");
      out.textContent="Предварительно "+total+" ₽ · доставка "+r.delivery+" ₽ · страховка "+r.insurance+" ₽ · срок в днях: "+r.days+". Метод сохранён.";
    }
  }catch(e){out.textContent=e.message;}
  finally{controls.forEach(b=>b.disabled=false);}
}
$("ozPoints").onclick=()=>previewOzon("points");
$("ozPreview").onsubmit=e=>{e.preventDefault();previewOzon("quote");};

// Both storefronts can stay open across deployments. Preserve unfinished forms.
{
  const current=document.querySelector('meta[name="kroog-release"]').content;
  $("shopVersion").textContent="Версия "+current;
  let checked=0;
  async function checkVersion(){
    if(document.hidden||Date.now()-checked<15000)return;
    checked=Date.now();
    try{
      const response=await fetch("/version.json",{cache:"no-store"});
      if(!response.ok)return;
      const {release}=await response.json();
      $("refreshShop").hidden=!release||release===current;
    }catch{/* Offline clients can continue editing. */}
  }
  $("refreshShop").onclick=()=>{
    if(!confirm("Обновить магазин? Несохранённые данные формы будут потеряны."))return;
    const url=new URL(location.href);
    url.searchParams.set("kroog_version",Date.now());
    location.replace(url.href);
  };
  window.addEventListener("pageshow",checkVersion);
  document.addEventListener("visibilitychange",checkVersion);
  setInterval(checkVersion,120000);
}

function clearPostalKeys(){
  $("postToken").value=$("postKey").value="";
}
let postRequest=0;
async function postalSetup(op){
  if(!catalog?.admin)return;
  const note=$("postState"),payload={op};
  const origin=$("postalForm").elements.namedItem("origin");
  if(op==="connect"){
    payload.token=$("postToken").value.trim();
    payload.key=$("postKey").value.trim();
    if(!payload.token||!payload.key){note.textContent="Заполните оба поля.";return;}
    clearPostalKeys();
  }
  if(op==="disconnect"&&!confirm("Удалить сохранённые ключи Почты России с сервера мастерской?"))return;
  const seq=++postRequest;
  const controls=[$("postSave"),$("postDelete"),$("postCheck")];
  controls.forEach(b=>b.disabled=true);
  note.textContent=op==="status"?"Проверяем настройки…":"Проверяем подключение…";
  try{
    const r=await api("postal/setup",payload);
    if(seq!==postRequest)return;
    $("postCheck").hidden=$("postDelete").hidden=!r.saved;
    $("postEditor").open=!r.saved;
    $("postOffices").replaceChildren(...r.offices.map(n=>new Option(n,n)));
    if(r.offices.length===1&&(!origin.value||origin.value===origin.dataset.auto)){
      origin.value=origin.dataset.auto=r.offices[0];
      origin.dispatchEvent(new Event("input",{bubbles:true}));
    }
    note.textContent=r.saved?(r.verified?"Подключение подтверждено. ":"Ключи сохранены. ")+"ОПС сдачи · "+r.offices.join(", "):
      "Подключите кабинет «Отправка» для проверки отделений сдачи. Расчёт по индексам доступен отдельно.";
  }catch(e){if(seq===postRequest)note.textContent=e.message;}
  finally{if(seq===postRequest)controls.forEach(b=>b.disabled=false);}
}
$("postalManager").ontoggle=()=>{if($("postalManager").open)postalSetup("status");else clearPostalKeys();};
$("postEditor").ontoggle=()=>{if(!$("postEditor").open)clearPostalKeys();};
$("postSave").onclick=()=>postalSetup("connect");
$("postCheck").onclick=()=>postalSetup("check");
$("postDelete").onclick=()=>postalSetup("disconnect");
window.addEventListener("pagehide",clearPostalKeys);

(()=>{
  const panel=$("backupManager"),list=$("backupList"),note=$("backupState");
  let timer,seq=0;
  async function download(item,b){
    b.disabled=true;
    try{
      const response=await fetch("/api/backups",{method:"POST",cache:"no-store",
        headers:{"X-Telegram-Init-Data":tg?.initData||"","Content-Type":"application/json"},
        body:JSON.stringify({op:"download",name:item.name})});
      if(!response.ok)throw Error("Не удалось скачать копию. Обновите список.");
      const blob=await response.blob();
      if(blob.size!==item.size)throw Error("Архив получен не полностью.");
      const a=document.createElement("a");
      a.href=URL.createObjectURL(blob);a.download=item.name;document.body.append(a);a.click();a.remove();
      setTimeout(()=>URL.revokeObjectURL(a.href),60000);
      note.textContent="Если загрузка в Telegram недоступна, откройте «Склад» на сайте с компьютера.";
    }catch(e){note.textContent=e.message;}
    finally{b.disabled=false;}
  }
  const cloud=$("cloudState"),editor=$("cloudEditor"),form=$("cloudForm");
  function date(stamp){
    return new Date(stamp*1000).toLocaleString("ru-RU",{timeZone:"Europe/Moscow"})+" МСК";
  }
  function lock(value){
    for(const id of ["backupCreate","cloudConnect","cloudNow","cloudOff"])$(id).disabled=value;
    for(const button of list.querySelectorAll("[data-check]"))button.disabled=value;
  }
  function report(c){
    $("cloudActions").hidden=!c.connected;
    $("cloudToggle").textContent=c.connected?"Изменить подключение":"Подключить облако";
    const current=c.connected?
      c.bucket+" · копия от "+date(c.stamp)+" · "+(c.size/1048576).toFixed(1)+" МБ. Проверена "+date(c.verified)+".":
      "Вторая копия пока не подключена.";
    const warning=c.error||(c.connected&&!c.healthy?"Копия устарела. Проверьте подключение.":"");
    cloud.toggleAttribute("data-warning",!!warning&&!c.busy);
    cloud.textContent=c.busy?"Проверяем бакет, выгружаем и сверяем архив…":
      [current,warning,c.connected?"Выгрузка раз в день с сервера.":""].filter(Boolean).join(" ");
  }
  async function refresh(op="list",name,fields={}){
    clearTimeout(timer);
    const id=++seq;
    lock(true);
    const remote=op.startsWith("cloud-");
    const message=remote?cloud:note;
    message.textContent="Проверяем состояние…";
    try{
      const r=await api("backups",{op,name,...fields});
      if(id!==seq||!panel.open)return;
      note.textContent=r.busy?"Идёт создание или проверка копии…":
        [r.message,r.healthy?"На сервере есть свежая автоматическая копия.":"Свежая автоматическая копия пока не подтверждена."].filter(Boolean).join(" ");
      if(op==="cloud-connect"||op==="cloud-off")editor.open=false;
      report(r.cloud||{});
      list.replaceChildren();
      for(const entry of r.items){
        const row=part(list,"div","");row.className="batch-row";
        part(row,"small",date(entry.stamp)+" · "+(entry.name.startsWith("auto-")?"Авто":"Вручную")+" · "+(entry.size/1048576).toFixed(1)+" МБ");
        const save=button("Скачать",()=>download(entry,save));
        const test=button("Проверить восстановление",()=>refresh("verify",entry.name));
        test.dataset.check="";
        row.append(save,test);
      }
      const pending=!!(r.busy||r.cloud?.busy);
      lock(pending);
      if(pending)timer=setTimeout(()=>refresh(),5000);
    }catch(e){
      if(id!==seq)return;
      message.textContent=e.message;
      if(remote)cloud.setAttribute("data-warning","");
      else cloud.textContent="Обновите список, чтобы проверить облако.";
      lock(false);
    }
  }
  function clearCloud(){
    form.reset();
    $("cloudAccess").value=$("cloudSecret").value="";
  }
  panel.ontoggle=()=>{
    if(panel.open)refresh();
    else{clearTimeout(timer);seq++;editor.open=false;clearCloud();}
  };
  editor.ontoggle=()=>{if(!editor.open)clearCloud();};
  window.addEventListener("pagehide",clearCloud);
  form.onsubmit=e=>{
    e.preventDefault();
    if($("cloudConnect").disabled)return;
    const fields={bucket:$("cloudBucket").value.trim(),access:$("cloudAccess").value.trim(),secret:$("cloudSecret").value.trim()};
    clearCloud();
    refresh("cloud-connect",undefined,fields);
  };
  $("cloudNow").onclick=()=>refresh("cloud-now");
  $("cloudOff").onclick=()=>{
    if(confirm("Отключить выгрузку и убрать ключ с сервера? Уже загруженные копии останутся до удаления по правилу бакета."))refresh("cloud-off");
  };
  $("backupCreate").onclick=()=>refresh("create");
  $("backupRefresh").onclick=()=>refresh();
})();
