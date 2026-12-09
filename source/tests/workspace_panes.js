"use strict";
const fs=require("node:fs"),vm=require("node:vm"),path=require("node:path"),assert=require("node:assert/strict");
const {fixture}=require("./ui_dom");
const storage=new Map();
function mount(){
  const f=fixture(["app.js"]);
  const shell=f.document.createElement("div");shell.className="shell";shell.clientWidth=1280;
  shell.style.setProperty=(k,v)=>shell.style[k]=v;f.document.body.append(shell);
  f.scope.localStorage={getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)};
  for(const [id,key] of [["workspaceRail","rail"],["statusPanel","status"]]){
    f.document.querySelector("#"+id).getBoundingClientRect=()=>({width:parseInt(shell.style["--"+key+"-width"],10)});
    f.document.querySelector("#"+key+"Divider").setPointerCapture=()=>{};
  }
  f.document.querySelector("#officePanel").hidden=true;f.scope.renderStatus=()=>{};
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../ui/workspace-layout.js"),"utf8"),f.scope);
  return {f,shell,get:id=>f.document.querySelector("#"+id)};
}
storage.set("bremen.workspace.panes",JSON.stringify({office:{width:400,closed:false}}));
const a=mount(),g=a.get("railDivider"),right=a.get("statusDivider");
const evt=(x,id=8)=>({button:0,pointerId:id,clientX:x,preventDefault(){}});
const left=parseInt(a.shell.style["--rail-width"]);g.onpointerdown(evt(200));g.onpointermove(evt(252));g.onpointerup(evt(252));
assert.equal(parseInt(a.shell.style["--rail-width"]),left+52);
assert.equal(a.get("statusPanel").hidden,true);a.get("statusToggle").onclick();
const width=parseInt(a.shell.style["--status-width"]);right.onpointerdown(evt(920));right.onpointermove(evt(870));right.onpointerup(evt(870));
assert.equal(parseInt(a.shell.style["--status-width"]),width+50);
a.get("statusToggle").onclick();assert.equal(a.get("statusPanel").hidden,true);
assert.doesNotMatch(fs.readFileSync(path.join(__dirname,"../ui/index.html"),"utf8"),/railToggle|사이드바 접기/);
const legacy=JSON.parse(storage.get("bremen.workspace.panes"));
legacy.rail.closed=true;
storage.set("bremen.workspace.panes",JSON.stringify(legacy));
const restored=mount();assert.equal(restored.get("workspaceRail").hidden,false);
assert.equal(restored.get("railDivider").hidden,false);
assert.equal(restored.get("statusPanel").hidden,true);
restored.get("statusToggle").onclick();assert.equal(parseInt(restored.shell.style["--status-width"]),width+50);
assert.equal(parseInt(restored.shell.style["--rail-width"]),left+52);
assert.equal(JSON.parse(storage.get("bremen.workspace.panes")).office.width,400);
restored.shell.clientWidth=900;restored.f.scope.window.fitWorkspace();
assert.equal(restored.get("statusDivider").hidden,true);assert.equal(restored.get("statusPanel").hidden,false);
assert.equal(restored.get("workspaceRail").hidden,false);
assert.equal(JSON.parse(storage.get("bremen.workspace.panes")).rail.closed,false);
restored.get("statusClose").onclick();
assert.equal(restored.get("statusPanel").hidden,true);
console.log("Persistent navigation, legacy collapsed state, divider widths and status toggle passed.");
