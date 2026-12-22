"use strict";
(()=>{
 const heading=document.getElementById("heading"), msg=document.getElementById("message");
 const action=location.pathname.split("/").pop();
 // A browser redirect can never confirm or reverse an order.
 if(action!=="pay"){
   heading.textContent=action==="success"?"Проверяем оплату":"Оплата не завершена";
   msg.textContent="Проверьте статус в «Моём профиле» на сайте или в приложении, где оформляли заказ. Если деньги списаны, не платите повторно. При задержке напишите в мастерскую.";
   history.replaceState(null,"",location.pathname);
   return;
 }
 const token=location.hash.slice(1), form=document.getElementById("checkout"), btn=document.getElementById("submitPayment");
 async function details(){
   const r=await fetch("/robokassa/start",{method:"POST",body:token,cache:"no-store",credentials:"omit"});
   if(!r.ok)throw Error();
   return r.json();
 }
 function unavailable(){
   form.hidden=true;heading.textContent="Счёт недоступен";
   msg.textContent="Проверьте статус заказа в профиле. Если срок резерва истёк, свяжитесь с мастерской до оплаты.";
 }
 details().then(({fields,number,shipping})=>{
   heading.textContent=number?"Заказ №"+number:"Проверка оплаты";
   msg.textContent=number?"Изготовление виниловых пластинок по индивидуальному заказу."+(shipping?" В том числе доставка · "+(shipping/100).toLocaleString("ru-RU")+" ₽.":""):"Тестовый платёж без списания денег. Чек в ФНС не передаётся.";
   btn.textContent=(number?"Оплатить ":"Тест · ")+Number(fields.OutSum).toLocaleString("ru-RU")+" ₽";
   form.hidden=false;
   form.onsubmit=async e=>{
     e.preventDefault();if(btn.disabled)return;btn.disabled=true;
     try{
       const now=await details();
       if(now.fields.SignatureValue!==fields.SignatureValue)throw Error();
       for(const [name,value] of Object.entries(now.fields)){
         const el=document.createElement("input");el.type="hidden";el.name=name;el.value=value;form.append(el);
       }
       form.submit();
     }catch{unavailable();}
   };
 }).catch(unavailable);
 window.addEventListener("pageshow",e=>{if(e.persisted)location.reload();});
})();
