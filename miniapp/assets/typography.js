"use strict";
// Typography only: never change input values, URLs, request data, or stored text.
(() => {
  const pattern=/(^|[ \t\u00a0(«„—])((?:а|в|во|без|до|за|из|изо|и|к|ко|на|над|не|ни|но|о|об|обо|от|ото|по|под|при|про|с|со|у|через|для|или|да|же|ли|бы|то))([ \t]+)(?=\S)/giu;
  function typeset(value) {
    let next;
    do {next=value.replace(pattern,"$1$2\u00a0");if(next===value)return value;value=next;} while(true);
  }
  // Also bind a short word to the first word of the following inline link.
  const tail=/(^|[ \t\u00a0(«„—])((?:а|в|во|без|до|за|из|изо|и|к|ко|на|над|не|ни|но|о|об|обо|от|ото|по|под|при|про|с|со|у|через|для|или|да|же|ли|бы|то))[ \t]+$/iu;
  function fix(node){
    const parent=node.parentElement;
    if(!parent||parent.closest("script,style,textarea,input,select,option,pre,code,[contenteditable=true]"))return;
    let value=typeset(node.data);
    const sibling=node.nextSibling;
    if(sibling?.nodeType===1&&sibling.matches("a,b,strong,em,i,span,small")&&sibling.textContent.trim())value=value.replace(tail,"$1$2\u00a0");
    if(value!==node.data)node.data=value;
  }
  function visit(root){
    if(root.nodeType===3){fix(root);return;}
    if(root.nodeType!==1)return;
    const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
    let node;while((node=walker.nextNode()))fix(node);
  }
  visit(document.body);
  new MutationObserver(changes=>{
    for(const change of changes){
      if(change.type==="characterData")fix(change.target);
      else for(const node of change.addedNodes)visit(node);
    }
  }).observe(document.body,{subtree:true,childList:true,characterData:true});
})();
