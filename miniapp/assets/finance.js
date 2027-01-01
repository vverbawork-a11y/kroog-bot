"use strict";
(()=>{
  const controls=$("finControls"), root=$("finReport"), status=$("finStatus");
  const rub=n=>n==null?"—":money(n/100);
  const label=p=>p.split("-").reverse().join(".");
  const columns={sales:"Заказы после скидок",shipping:"Доставка от клиентов",refund:"Возвраты",net:"Выручка",cost:"Себестоимость",freight:"Расходы на доставку",fee:"Комиссии",overhead:"Прочие расходы",tax:"НПД · оценка",profit:"Прибыль"};
  let focusDate, mode=7, version=0, busy=false;
  function node(parent,tag,cls="",text=""){
    const el=part(parent,tag,text);el.className=cls;return el;
  }
  function line(parent,title,value,cls=""){
    const row=node(parent,"div","finLine "+cls);
    part(row,"span",title);part(row,"b",value);
  }
  function folder(parent,title){
    const box=node(parent,"details");
    part(box,"summary",title);return box;
  }
  function field(parent,title,value,type="text"){
    const wrap=node(parent,"label","",title);
    const el=node(wrap,"input");el.type=type;el.value=value;el.required=true;
    if(type==="text"){el.inputMode="decimal";el.pattern="[0-9]+([.,][0-9]{1,2})?";}
    return el;
  }
  function amount(parent,title,v){return field(parent,title+" · ₽",v==null?"":v/100);}
  function cents(input){return Math.round(Number(input.value.replace(",","."))*100);}
  function select(parent,title,opts){
    const input=node(node(parent,"label","",title),"select");
    for(const val of opts)input.add(new Option(val,val));
    return input;
  }
  function submit(form,title,callback){
    const b=node(form,"button","finSave",title);
    const msg=node(form,"small","finError");msg.setAttribute("role","status");
    form.onsubmit=async ev=>{
      ev.preventDefault();if(busy)return;
      const data=callback();
      if(data){b.disabled=true;await fetchReport(data,msg);b.disabled=false;}
    };
  }
  function download(r){
    const decimal=v=>v==null?"":(v/100).toFixed(2).replace(".",",");
    const headers=["Период","Оплачено, шт.","Пластинки","Скидка",...Object.values(columns)];
    const row=(p,g)=>[p,g.count,g.qty,decimal(g.discount),...Object.keys(columns).map(k=>decimal(g[k]))];
    const csv=[headers,...Object.keys(r.groups).sort().map(p=>row(p,r.groups[p])),row("Итого",r.total),[],
      ["Заказ","Оплата","Тираж","Сумма","Скидка","Себестоимость","Комиссия","За доставку","Расход на доставку","Возврат","Дата возврата","НПД %","Прибыль за весь заказ","Способ оплаты","Платёж ЮKassa"],
      ...r.orders.map(o=>[o.number,o.paid,o.qty,...["sale","discount","cost","fee","shipping","freight","refund"].map(k=>decimal(o[k])),o.returned,o.rate,decimal(o.profit),o.provider||"",o.payment_id||""]),
      [],["Дата","Категория","Расход"],...r.expenses.map(e=>[e.day,e.category,decimal(e.amount)])];
    const a=document.createElement("a");
    a.href=URL.createObjectURL(new Blob(["\uFEFF"+csv.map(l=>l.join(";")).join("\r\n")],{type:"text/csv;charset=utf-8"}));
    a.download="KROOG-"+r.period+".csv";document.body.append(a);a.click();a.remove();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  }
  function periodControls(){
    controls.replaceChildren();
    const tabs=node(controls,"div","finTabs");
    for(const [n,name] of [[10,"День"],[7,"Месяц"],[4,"Год"]]){
      const b=button(name,()=>{mode=n;fetchReport();});b.setAttribute("aria-pressed",String(mode===n));tabs.append(b);
    }
    const nav=node(controls,"div","finNav");
    function shift(step){
      const d=new Date(focusDate+"T12:00Z");
      if(mode===10)d.setUTCDate(d.getUTCDate()+step);
      else {d.setUTCDate(1);d.setUTCMonth(d.getUTCMonth()+step*(mode===7?1:12));}
      if(d.getUTCFullYear()<2000||d.getUTCFullYear()>2099)return;
      focusDate=d.toISOString().slice(0,10);fetchReport();
    }
    const prev=button("‹",()=>shift(-1)), next=button("›",()=>shift(1));
    prev.setAttribute("aria-label","Назад на период");next.setAttribute("aria-label","Вперёд на период");
    nav.append(prev);
    const input=node(nav,"input");input.type=mode===10?"date":mode===7?"month":"number";
    input.setAttribute("aria-label","Период");input.value=focusDate.slice(0,mode);
    input.onchange=()=>{
      if(input.value.length!==mode||!input.validity.valid)return;
      focusDate=input.value+"-01-01".slice(mode-4);fetchReport();
    };
    nav.append(next);
  }
  async function fetchReport(data,msg=status){
    if(busy)return;
    const seq=++version;
    if(data)busy=true;
    msg.textContent=data?"Сохраняем…":"Загружаем…";
    if(!data)root.replaceChildren();
    try{
      const r=await api("finance"+(focusDate?"?period="+focusDate.slice(0,mode):""),data);
      if(seq!==version||$("finance").hidden)return;
      focusDate=focusDate||r.today;periodControls();
      render(r);status.textContent=data?"Сохранено":"";
    }catch(e){if(seq===version){msg.textContent=e.message;if(msg===status)root.replaceChildren();}}
    finally{if(data)busy=false;}
  }
  function order(o,r){
    const box=folder(root,o.number+" · "+label(o.paid)+" · "+rub(o.sale)+(o.provider?" · "+o.provider:"")+(o.cancelled?" · отменён":""));
    if(o.payment_id){
      const line=node(box,"small","","Платёж "+o.payment_id+" · за вычетом комиссии "+rub(o.sale+o.shipping-o.fee));
      line.style.overflowWrap="anywhere";
    }
    line(box,"Тираж",o.qty+" шт.");
    line(box,"Скидка",rub(o.discount));
    line(box,"Прибыль за весь заказ",rub(o.profit));
    const form=node(box,"form","finGrid");
    const type=select(form,"Клиент",["Физлицо · 4%","ИП / компания · 6%"]);
    type.selectedIndex=o.rate===6?1:0;
    const actual=amount(form,"Себестоимость",o.actual);actual.required=false;actual.placeholder=rub(o.estimate);
    const shipping=amount(form,"За доставку получено",o.shipping);
    const freight=amount(form,"Потрачено на доставку",o.freight);
    const fee=amount(form,"Комиссия",o.fee);
    const refund=amount(form,"Сумма возврата",o.refund);
    const returned=field(form,"Дата возврата",o.returned,"date");
    returned.min=o.paid;returned.max=r.today;
    (refund.oninput=()=>{returned.disabled=!cents(refund);})();
    node(form,"small","finWide","Пустая себестоимость — оценка по тиражу. Возврат вносится для учёта, деньги клиенту не отправляются.");
    submit(form,"Сохранить заказ",()=>({op:"order",ref:o.ref,revision:o.revision,rate:type.selectedIndex?6:4,
      actual:actual.value?cents(actual):null,shipping:cents(shipping),freight:cents(freight),fee:cents(fee),
      refund:cents(refund),returned:returned.value}));
  }
  function render(r){
    root.replaceChildren();
    const t=r.total,c=r.settings;
    const hero=node(root,"div","finHero");
    part(hero,"small","Расчётная прибыль");
    part(hero,"strong",rub(t.profit));
    const margin=t.net>0&&t.profit!==null?Math.round(t.profit/t.net*1000)/10:null;
    part(hero,"small","Заказов: "+t.count+" · Пластинок: "+t.qty+(margin===null?"":" · Маржа "+margin.toLocaleString("ru-RU")+"%"));
    if(t.missing)part(hero,"p","Укажи себестоимость в настройках или в заказе.");
    for(const [key,name] of Object.entries(columns)){
      if(key!=="profit")line(root,name,rub(t[key]),key==="net"?"finKey":"");
      if(key==="sales"&&t.discount)line(root,"Уже учтено скидок",rub(t.discount),"finNote");
    }
    node(root,"small","finNote","Оплаты и возвраты по дате операции, МСК. Оценка НПД без вычета. Чеки и платежи в ФНС здесь не создаются.");
    const periods=Object.keys(r.groups).sort();
    if(mode!==10&&periods.length){
      part(root,"h2",mode===4?"Выручка по месяцам":"Выручка по дням");
      const max=Math.max(1,...periods.map(k=>Math.abs(r.groups[k].net)));
      for(const p of periods){
        const n=r.groups[p].net;
        const b=button("",()=>{mode=p.length;focusDate=p.length===7?p+"-01":p;fetchReport();});
        b.className="finBar";root.append(b);
        part(b,"span",mode===4?label(p):label(p).slice(0,5));
        const track=node(b,"span","finTrack");
        node(track,"i",n<0?"negative":"").style.width=Math.abs(n)*100/max+"%";
        part(b,"b",rub(n));
      }
    }
    part(root,"h2","Заказы и возвраты");
    if(!r.orders.length)part(root,"small","За этот период операций нет.");
    for(const o of r.orders)order(o,r);
    const costs=folder(root,"Прочие расходы · "+rub(t.overhead));
    for(const e of r.expenses){
      const row=node(costs,"div","finLine");
      part(row,"span",label(e.day)+" · "+e.category+" · "+rub(e.amount));
      row.append(button("Удалить",()=>{if(confirm("Удалить расход "+rub(e.amount)+"?"))fetchReport({op:"remove",token:e.token});}));
    }
    const form=node(costs,"form","finGrid");
    const day=field(form,"Дата",r.today.startsWith(r.period)?r.today:r.period+"-01-01".slice(mode-4),"date");
    day.max=r.today;day.min=r.period+"-01-01".slice(mode-4);
    if(mode===7)day.max=[day.max,new Date(Date.UTC(+r.period.slice(0,4),+r.period.slice(5),0)).toISOString().slice(0,10)].sort()[0];
    if(mode===4)day.max=[day.max,r.period+"-12-31"].sort()[0];
    if(mode===10)day.max=day.min;
    const cat=select(form,"Категория",r.categories),value=amount(form,"Сумма",null);
    const token=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
    node(form,"small","finWide","Только затраты, которые не включены в себестоимость и расходы заказа.");
    submit(form,"Добавить расход",()=>({op:"add",token,category:cat.value,amount:cents(value),day:day.value}));
    part(root,"h2","Лимит НПД · "+r.period.slice(0,4));
    line(root,"Доход «Круга»",rub(r.annual));
    const progress=node(root,"progress");progress.max=r.limit;progress.value=r.annual;
    node(root,"small","finNote","Из "+rub(r.limit)+" за год. Другие доходы на НПД здесь не учтены. Сверяй с «Моим налогом».");
    const cfg=folder(root,"Себестоимость на одну пластинку");
    cfg.open=!!t.missing;
    const edit=node(cfg,"form","finGrid");
    const base=amount(edit,"Пластинка",c.base),sleeve=amount(edit,"Конверт",c.sleeve),sticker=amount(edit,"Яблоко",c.label);
    node(edit,"small","finWide","Новые ставки применяются к следующим оплатам и заказам без оценки. Старые оценки сохраняются.");
    submit(edit,"Сохранить ставки",()=>({op:"costs",revision:c.revision,base:cents(base),sleeve:cents(sleeve),label:cents(sticker)}));
    if(!website){
      const access=folder(root,"Доступ на сайте · "+(c.enabled?"включён":"выключен"));
      const auth=node(access,"form");
      const address=field(auth,"Твоя почта для входа на сайт","","email");
      submit(auth,"Разрешить доступ",()=>confirm("Открыть доступ к финансам для "+address.value+"?")?{op:"access",email:address.value,revision:c.revision}:null);
      if(c.enabled)access.append(button("Отключить",()=>{if(confirm("Закрыть доступ с сайта?"))fetchReport({op:"access",email:"",revision:c.revision});}));
    }
    const actions=node(root,"div","journal-actions");
    actions.append(button("Скачать CSV",()=>download(r)),button("Обновить",()=>fetchReport()));
  }
  window.openFinance=()=>{focusDate=null;mode=7;controls.replaceChildren();fetchReport();};
})();
