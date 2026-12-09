"use strict";
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");

function el(tag,style,text){
  return {tag,style,text,children:[],append(...nodes){this.children.push(...nodes);}};
}
const events={addEventListener(){}};
const context=vm.createContext({
  window:events, document:events, $:()=>events, URL, el, date:String, num:String,
  button:(label,fn,style)=>el("button",style,label),
  box:(style,...nodes)=>{const node=el("div",style);node.append(...nodes);return node;}
});
vm.runInContext(fs.readFileSync(path.join(__dirname,"../ui/chat.js"),"utf8"),context);
const web=Array.from({length:12},(_,n)=>({
  id:"W"+(n+1),kind:"web",url:"https://example.org/"+n,title:"문서 "+n,text:"근거",checkedAt:100
}));
const docs=["D1","D2"].map(id=>({id,kind:"document",scope:"프로젝트",title:"보고서.md",first:1,last:3,text:"구절"}));
web[11].sourceJob=30;
const panel=context.sourcePanel("job",{web,documents:docs,cited:["W1","W12","D1"]});
assert.equal(panel.children[0].text,"조회한 웹 원문 11개 · 이전 웹 원문 1개 · 문서 1개 · 2구절 · 답변 인용 3건");
assert.equal(panel.children.length,15);
assert.equal(panel.children.slice(1).filter(row=>row.children[1].text.includes("답변에서 인용")).length,3);
assert.equal(context.sourcePanel("job",{coverage:"확인한 원문 0개"}).text,"조회한 웹 원문 0개");
assert.equal(context.sourcePanel("job",{web:[],documents:[]}),null);
