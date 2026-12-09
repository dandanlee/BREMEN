"use strict";
const assert=require("node:assert/strict"),{fixture}=require("./ui_dom");
const f=fixture(["app.js","workspace.js","chat.js","projects.js","office-view.js","connections.js"]);
f.scope.crypto=require("node:crypto").webcrypto;
f.scope.sent=[];
f.run(`
  state={workRoles:[],threads:[],jobs:[],groups:{},active:[],departments:[],skills:[],
    projects:[{id:"linked",name:"demo",skills:[],folderId:"native-ticket",folderName:"demo"}],
    profiles:[{id:"codex",kind:"codex",label:"GPT"},{id:"claude",kind:"claude",label:"Claude"}],
    settings:{provider:"claude",routing:{connected:["codex","claude"],
      automatic:{web:"codex",ideas:"codex",debate:"codex",development:"claude",document:"claude"}}}};
  const dockOrder=()=>[];
  rpc=async(method,p)=>{sent.push([method,p]);return {thread:"test-chat",job:"one"};};
  sync=async()=>{};fetchConversation=async()=>{};goto=()=>{};
  chatProject="linked";renderChat();updateComposer();
`);
const el=id=>f.document.querySelector("#"+id);
(async()=>{
  f.run('paintConnection([])');
  assert.equal(el("sideAuth").dataset.connected,"no");
  f.run('paintConnection([{kind:"claude",label:"Claude",health:{state:"signed-out"}},{kind:"codex",label:"GPT",health:{state:"ready"}}])');
  assert.equal(el("sideAuth").dataset.connected,"yes");
  assert.match(el("sideAuth").getAttribute("aria-label"),/GPT/);
  assert.equal(el("flowMode").value,"development");
  assert.equal(el("requestScope").dataset.resolved,"claude");
  assert.equal(el("linkedFolder").dataset.grant,"native-ticket");
  await el("linkedFolder").click();
  assert.equal(el("linkedFolder").dataset.grant,"");
  await el("linkedFolder").click();
  el("collaborationChoice").value="debate";el("collaborationChoice").onchange();
  assert.equal(el("requestScope").dataset.resolved,"codex");
  assert.equal(el("debateChoice").getAttribute("aria-invalid"),"false");
  el("chatInput").value="구현 방향을 토론해 줘";await el("chatInput").fire("input");await el("chatAction").click();
  const [method,p]=f.scope.sent[0];
  assert.equal(method,"primarySend");assert.equal(p.account,"codex");assert.equal(p.debateAccount,"claude");
  assert.equal(p.useFolder,"native-ticket");
  console.log("Connection indicator, linked folder opt-out and GPT-led debate submission passed.");
})().catch(e=>{console.error(e);process.exitCode=1;});
