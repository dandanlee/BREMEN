"use strict";
// Exercise the composer's actual render and submission functions with a small DOM fixture.
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const ids=new Map();
class Element{
  constructor(tag,cls="",text=""){this.tag=tag;this.cls=cls;this.textContent=text;this.children=[];this.dataset={};this.attributes={};this.value="";this.handlers={};}
  set id(id){this._id=id;ids.set(id,this);}
  get id(){return this._id;}
  append(...kids){this.children.push(...kids);}
  prepend(kid){this.children.unshift(kid);}
  replaceChildren(...kids){this.children=kids;}
  insertBefore(kid,before){this.children.splice(this.children.indexOf(before),0,kid);}
  addEventListener(name,fn){this.handlers[name]=fn;}
  setAttribute(name,v){this.attributes[name]=v;}
  focus(){}
}
const el=(...args)=>new Element(...args);
const box=(cls,...nodes)=>{const b=el("div",cls);b.append(...nodes);return b;};
const field=(label,control)=>box("field",el("span","",label),control);
const select=(options,v)=>{const s=el("select");s.value=v;for(const [id,label] of options){const o=el("option","",label);o.value=id;s.append(o);}return s;};
const button=(label,fn,cls)=>{const b=el("button",cls,label);b.handlers.click=fn;return b;};
const screen=el("main"),events=el("body");
for(const k of ["newTask","dotThread","homeButton"])ids.set(k,events);
let order=["reports","data"],request;
const state={threads:[],organization:{active:true},departments:[
  {id:"data",name:"데이터 분석실",people:[{id:"analyst",name:"분석가",phase:"author"}]},
  {id:"reports",name:"문서 제작실",people:[{id:"designer",name:"디자이너",phase:"author"},{id:"reviewer",name:"검토자",phase:"reviewer"}]}]};
Object.defineProperty(state,"workRoles",{get(){return order.flatMap(id=>state.departments.find(r=>r.id===id).people.map(p=>({...p,room:id,target:"member:"+p.id})));}});
const c=vm.createContext({crypto:require("node:crypto").webcrypto,el,box,field,select,button,document:events,window:events,screen,state,artifactTypes:{pptx:"PowerPoint"},
  currentProject:()=>({restrictedFiles:1}),$:s=>ids.get(s.slice(1)),dockOrder:()=>order,pickAttachment(){},messageSkills(){},accountSelect(){const n=el("select");n.id="accountChoice";return n;},
  newMessageId:()=>"msg00001",page:"chat",sync:async()=>{},goto(){},
  rpc:async(method,p)=>{assert.equal(method,"primarySend");request=p;return {job:"one",thread:"first"};}});
vm.runInContext(fs.readFileSync(path.join(__dirname,"../ui/chat.js"),"utf8"),c);
vm.runInContext('paintTranscript=()=>syncAssignee();updateComposer=()=>syncAssignee();chatProject="project";renderChat()',c);
const find=(n,cls)=>n.cls===cls?n:n.children.map(c=>find(c,cls)).find(Boolean);
const filters=find(screen,"composer-filters"),attachments=find(screen,"composer-attachments");
assert.deepEqual(filters.children.filter(l=>l.cls==="field").map(l=>l.children[0].textContent),["직무","업무 형태","파일 형식","PPT 유형","PPT 디자인 담당","웹 검색","UI 디자인 스킬","작업 사본"]);
assert.ok(!find(screen,"optional-work"));
assert.equal(find(screen,"composer-toolbar").children[0].id,"chooseSources");
assert.deepEqual(attachments.children.map(n=>n.textContent),["데이터","제한 자료","스킬","MCP","서비스 상태"]);
const guides=ids.get("designGuides");assert.equal(guides.value,"auto");guides.value="off";guides.onchange();
const designer=ids.get("pptDesigner"),designerField=ids.get("pptDesignerField");
assert.equal(designerField.hidden,true);
const assignee=ids.get("assigneeChoice");
assert.deepEqual(assignee.children.map(n=>n.value),["","member:designer","member:reviewer","member:analyst"]);
assignee.value="member:analyst";assignee.onchange();
vm.runInContext('draft().text="순서를 정리해 주세요"',c);
order=["data","reports"];c.syncAssignee();
assert.equal(assignee.value,"member:analyst");
assert.equal(vm.runInContext('draft().text',c),"순서를 정리해 주세요");
order=["reports"];c.syncAssignee();
assert.equal(assignee.children[0].disabled,true);
(async()=>{
  await c.sendChat();assert.equal(request,undefined);
  assignee.value="member:designer";assignee.onchange();await c.sendChat();
  assert.equal(request.designGuides,"off");assert.equal(request.workRole,"member:designer");assert.equal(request.worker,"auto");assert.equal(request.command,"순서를 정리해 주세요");
  order=["reports","data"];
  vm.runInContext('draft().mode="document";draft().text="일본 여행 피피티를 만들어줘";syncAssignee()',c);
  assert.equal(designerField.hidden,false);
  assert.deepEqual(designer.children.map(n=>n.value),["","designer","analyst"]);
  designer.value="designer";designer.onchange();
  const format=ids.get("artifactFormat");
  format.value="xlsx";format.handlers.change();assert.equal(designerField.hidden,true);
  format.value="pptx";format.handlers.change();assert.equal(designerField.hidden,false);
  const prior=request;
  order=["data"];c.syncAssignee();await c.sendChat();
  assert.equal(designer.children[0].disabled,true);assert.equal(request,prior);
  order=["reports","data"];c.syncAssignee();await c.sendChat();
  assert.equal(request.pptDesigner,"designer");assert.equal(request.artifactFormat,"pptx");
  const pane=find(screen,"chat-workbench"), imported=[];
  pane.classList={add(){},remove(){}};
  const event=(files,types=["Files"])=>({dataTransfer:{types,files,items:[]},preventDefault(){this.prevented=true;},stopPropagation(){}});
  const textDrag=event([],["text/plain"]);
  pane.handlers.dragover(textDrag);assert.equal(textDrag.prevented,undefined);
  const fileDrag=event([]);pane.handlers.dragover(fileDrag);
  assert.equal(fileDrag.prevented,true);assert.equal(fileDrag.dataTransfer.dropEffect,"copy");
  c.FileReader=class{
    async readAsDataURL(file){this.result="data:application/octet-stream;base64,"+Buffer.from(await file.arrayBuffer()).toString("base64");this.onload();}
  };
  c.rpc=async(method,p)=>{
    if(method==="primarySend"){request=p;return {job:"drop-job",thread:"drop-chat"};}
    assert.equal(method,"importDroppedFile");
    if(p.name==="실패.mp4")throw Error("지원하지 않는 형식");
    assert.equal(Buffer.from(p.content,"base64").toString(),p.name);
    assert.equal(p.attachment,imported.length?"drop-key":null);
    imported.push(p.name);return {key:"drop-key",files:[...imported],skipped:0};
  };
  const sample=name=>new File([name],name);
  vm.runInContext('draft().text="첨부를 확인해 주세요"',c);
  const one=pane.handlers.drop(event([sample("설명.md"),sample("근거.csv")]));
  const two=pane.handlers.drop(event([sample("실패.mp4"),sample("추가.txt")]));
  const before=request;await c.sendChat();assert.equal(request,before);
  await Promise.all([one,two]);
  assert.deepEqual(imported,["설명.md","근거.csv","추가.txt"]);
  assert.match(vm.runInContext('draft().error',c),/지원하지 않는/);
  await c.sendChat();assert.equal(request.attachment,"drop-key");
  console.log("Composer submission, PPT designer and consecutive file drops passed.");
})().catch(e=>{console.error(e);process.exitCode=1;});
