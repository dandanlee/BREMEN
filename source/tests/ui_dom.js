"use strict";
// Small semantic DOM for interaction tests. Visual QA uses WebKit.
const fs=require("node:fs"),path=require("node:path"),vm=require("node:vm");
function fixture(files){
  let document;
  class Element{
    constructor(tag="div",text=""){this.tagName=tag;this.children=[];this.parentNode=null;this.dataset={};this.attributes={};this.style={setProperty(k,v){this[k]=v;}};this.handlers={};this._text=text;this.className="";this.hidden=false;this.scrollTop=0;
      this.classList={add:(...v)=>{this.className=[...new Set([...this.className.split(" "),...v])].join(" ").trim();},remove:(...v)=>{this.className=this.className.split(" ").filter(k=>!v.includes(k)).join(" ");},contains:v=>this.className.split(" ").includes(v),toggle:(v,on)=>{if(on??!this.classList.contains(v))this.classList.add(v);else this.classList.remove(v);}};}
    set textContent(v){this._text=String(v);this.children.forEach(n=>n.parentNode=null);this.children=[];}
    get textContent(){return this._text+this.children.map(n=>n.textContent).join("");}
    append(...nodes){for(let n of nodes){if(typeof n==="string")n=new Element("#text",n);n.parentNode=this;this.children.push(n);}}
    prepend(n){n.parentNode=this;this.children.unshift(n);}
    insertBefore(n,ref){if(!ref){this.append(n);return n;}const index=this.children.indexOf(ref);if(index<0)throw Error("Missing reference node");n.parentNode=this;this.children.splice(index,0,n);return n;}
    replaceChildren(...nodes){this.textContent="";this.append(...nodes);}
    remove(){if(this.parentNode)this.parentNode.children=this.parentNode.children.filter(n=>n!==this);this.parentNode=null;}
    replaceWith(n){const p=this.parentNode;if(!p)return;p.children.splice(p.children.indexOf(this),1,n);n.parentNode=p;this.parentNode=null;}
    get parentElement(){return this.parentNode;}
    get options(){return this.children.filter(n=>n.tagName==="option");}
    get lastElementChild(){return this.children.filter(n=>n.tagName!=="#text").at(-1);}
    get lastChild(){return this.children.at(-1);}
    get firstChild(){return this.children[0];}
    addEventListener(event,handler){(this.handlers[event]??=[]).push(handler);}
    async fire(event,props={}){const e={target:this,key:"",preventDefault(){},...props};for(const fn of this.handlers[event]||[])await fn(e);}
    click(){return this.fire("click");}
    setAttribute(key,value){this.attributes[key]=String(value);if(key==="class")this.className=String(value);if(key.startsWith("data-"))this.dataset[key.slice(5).replace(/-([a-z])/g,(_,c)=>c.toUpperCase())]=String(value);}
    getAttribute(key){return this.attributes[key];}
    focus(){document.activeElement=this;}
    select(){}
    contains(n){return n===this||this.children.some(c=>c.contains(n));}
    getBoundingClientRect(){return {left:150,top:120,bottom:150,width:192,height:160};}
    matches(s){
      if(s.startsWith("#"))return this.id===s.slice(1);
      if(s.startsWith("."))return this.classList.contains(s.slice(1));
      if(s.startsWith("[")){const m=s.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/);if(!m)return false;const k=m[1],v=k.startsWith("data-")?this.dataset[k.slice(5).replace(/-([a-z])/g,(_,c)=>c.toUpperCase())]:this.attributes[k];return m[2]===undefined?v!==undefined:v===m[2];}
      return this.tagName===s;
    }
    querySelectorAll(selector){return this.children.flatMap(c=>[...(selector.split(",").some(s=>c.matches(s))?[c]:[]),...c.querySelectorAll(selector)]);}
    querySelector(s){return this.querySelectorAll(s)[0]||null;}
    showModal(){this.open=true;}
    close(){this.open=false;this.fire("close");}
  }
  const body=new Element("body");
  document={body,activeElement:body,querySelector:s=>body.querySelector(s),querySelectorAll:s=>body.querySelectorAll(s),createElement:t=>new Element(t),createElementNS:(_,t)=>new Element(t),createTextNode:s=>new Element("#text",String(s)),handlers:{},addEventListener(event,fn){(this.handlers[event]??=[]).push(fn);}};
  const root=path.join(__dirname,"../ui");
  for(const id of [...fs.readFileSync(path.join(root,"index.html"),"utf8").matchAll(/id="([^"]+)"/g)].map(m=>m[1])){const n=new Element();n.id=id;body.append(n);}
  const errors=[],window={innerWidth:1200,innerHeight:800,addEventListener(){}};
  const scope=vm.createContext({window,document,console:{...console,error:(...a)=>errors.push(a)},setTimeout:()=>0,clearTimeout(){},setInterval(){},cancelAnimationFrame(){},requestAnimationFrame:()=>0});
  for(const file of files)vm.runInContext(fs.readFileSync(path.join(root,file),"utf8"),scope,{filename:file});
  return {scope,document,Element,errors,run:code=>vm.runInContext(code,scope)};
}
module.exports={fixture};
