"use strict";
// Exercise the real startup/RPC lifecycle, including errors after a valid snapshot.
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),vm=require("node:vm");
const root=path.join(__dirname,"../ui");
class Element{
  constructor(tag="div"){this.tag=tag;this.children=[];this.handlers={};this.dataset={};this.attributes={};this.hidden=false;
    this.classList={add(){},remove(){},toggle(){}};this._text="";}
  set textContent(value){this._text=String(value);this.children=[];}
  get textContent(){return this._text+this.children.map(n=>typeof n==="string"?n:n.textContent).join("");}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this._text="";this.children=nodes;}
  addEventListener(name,fn){this.handlers[name]=fn;}
  setAttribute(name,value){this.attributes[name]=value;}
  querySelector(){return null;}
  querySelectorAll(){return [];}
  contains(){return false;}
  focus(){}
}
const snapshot={rev:1,profiles:[{id:"codex",label:"Codex · ChatGPT"}],settings:{provider:"codex"},
  organization:{firstRun:false},threads:[],jobs:[],projects:[]};
function fixture(responses){
  const ids=new Map([...fs.readFileSync(path.join(root,"index.html"),"utf8").matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  ids.get("screen").textContent="업무 엔진을 연결하고 있습니다.";
  ids.get("workspaceMenu").hidden=true;
  const document={querySelector:s=>ids.get(s.slice(1)),querySelectorAll:()=>[],addEventListener(){},
    createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),createTextNode:text=>String(text)};
  const listeners={},requests=[],intervals=[],errors=[];
  const window={addEventListener:(name,fn)=>{listeners[name]=fn;},webkit:{messageHandlers:{office:{postMessage:request=>{
    requests.push(request);
    const response=responses.shift();assert.ok(response,"Unexpected RPC request");
    queueMicrotask(()=>window.officeReply({id:request.id,...response}));
  }}}}};
  const scope=vm.createContext({window,document,console:{error:(...args)=>errors.push(args)},
    setInterval:(fn,ms)=>intervals.push({fn,ms}),setTimeout:()=>0,clearTimeout(){},
    profileState:()=>"연결됨",renderThreadList(){},failMain:false,mainRenders:0,
    renderSidebarResources(){throw new Error("simulated floor failure");}});
  for(const file of ["app.js","chat.js","projects.js"])vm.runInContext(fs.readFileSync(path.join(root,file),"utf8"),scope,{filename:file});
  vm.runInContext('render=()=>{mainRenders++;if(failMain)throw new Error("simulated main failure");screen.replaceChildren(el("textarea","","대화 입력"));}',scope);
  assert.equal(requests.length,0,"Startup must wait for the remaining modules to load");
  return {scope,ids,listeners,requests,responses,intervals,errors};
}
const settle=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  const first=fixture([{value:snapshot}]);
  first.listeners.DOMContentLoaded();await settle();
  assert.equal(first.intervals[0].ms,1000);
  assert.equal(first.ids.get("engineText").textContent,"실시간");
  assert.equal(first.ids.get("screen").textContent,"대화 입력","A dock error must not prevent chat from opening");
  assert.match(first.ids.get("dockBody").textContent,/대화는 계속 사용할 수 있습니다/);
  // The dock's retry operates locally, without another engine or model request.
  vm.runInContext('renderOfficeDock=()=>$("#dockBody").replaceChildren(el("div","","사무실 배치"));',first.scope);
  await first.ids.get("dockBody").children[0].children[1].handlers.click();
  assert.equal(first.ids.get("dockBody").textContent,"사무실 배치");
  assert.equal(first.requests.length,1);

  const paint=fixture([{value:snapshot},{value:{unchanged:true}}]);
  paint.scope.failMain=true;paint.listeners.DOMContentLoaded();await settle();
  assert.equal(paint.ids.get("engineText").textContent,"실시간","A rendering error is not a disconnection");
  assert.match(paint.ids.get("screen").textContent,/업무 화면을 불러오지 못했습니다/);
  assert.doesNotMatch(paint.ids.get("screen").textContent,/엔진을 연결하고 있습니다/);
  paint.scope.failMain=false;await paint.scope.sync();
  assert.equal(paint.requests[1].params.since,1);
  assert.equal(paint.ids.get("screen").textContent,"대화 입력","An unchanged snapshot must retry a failed paint");
  assert.equal(paint.scope.mainRenders,2);

  const network=fixture([{error:"simulated transport failure"},{value:snapshot},{error:"lost connection"},{value:{unchanged:true}}]);
  network.listeners.DOMContentLoaded();await settle();
  assert.equal(network.ids.get("engineText").textContent,"연결 끊김");
  assert.match(network.ids.get("screen").textContent,/업무 엔진을 연결할 수 없습니다/);
  await network.ids.get("screen").children[0].children[2].handlers.click();
  assert.equal(network.ids.get("screen").textContent,"대화 입력");
  await network.scope.sync();
  assert.equal(network.ids.get("engineText").textContent,"연결 끊김");
  assert.equal(network.ids.get("screen").textContent,"대화 입력","Connection loss must preserve the existing screen");
  await network.scope.sync();
  assert.equal(network.ids.get("engineText").textContent,"실시간");
  assert.equal(network.scope.mainRenders,1,"Normal unchanged snapshots must not rebuild the composer");
  for(const f of [first,paint,network])assert.ok(f.requests.every(r=>r.method==="snapshot"));
  console.log("Startup ordering, dock isolation, failed-paint retry and connection recovery passed.");
})().catch(e=>{console.error(e);process.exitCode=1;});
