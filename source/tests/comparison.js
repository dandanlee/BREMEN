"use strict";
const assert=require("node:assert/strict"),{fixture}=require("./ui_dom");
const f=fixture(["app.js","workspace.js","chat.js","projects.js","office-view.js","connections.js"]);
f.scope.crypto=require("node:crypto").webcrypto;
const sent=f.scope.sent=[];
f.run(`
  state={workRoles:[],threads:[],jobs:[],projects:[],groups:{},active:[],departments:[],profiles:[
    {id:"codex",kind:"codex",label:"GPT"},{id:"claude",kind:"claude",label:"Claude"}],
    skills:[],settings:{provider:"codex",routing:{connected:["codex","claude"],
      automatic:{ideas:"codex",web:"codex",debate:"codex",development:"claude",document:"claude"}}}};
  const dockOrder=()=>[];
  rpc=async(method,p)=>{sent.push([method,p]);return {thread:"t",job:"a"};};
  sync=async()=>{};fetchConversation=async()=>{};goto=()=>{};toast=()=>{};renderChat();
`);
const el=id=>f.document.querySelector("#"+id);
const set=(id,value)=>{el(id).value=value;el(id).onchange();};
const labels=id=>Array.from(el(id).options,n=>n.textContent);
const click=async(root,text)=>root.querySelectorAll("button").find(n=>n.textContent===text).click();
(async()=>{
  assert.deepEqual(labels("flowMode"),["대화","기획","개발","자료 제작"]);
  assert.deepEqual(labels("collaborationChoice"),["단독","답변 비교","토론","독립 검토"]);
  assert.equal(el("debateChoice").hidden,true);
  set("requestScope","claude");set("collaborationChoice","debate");set("flowMode","ideas");
  assert.equal(el("requestScope").dataset.resolved,"claude");
  assert.equal(el("debateChoice").value,"codex");
  assert.equal(el("debateChoice").hidden,true);
  assert.equal(el("chatAction").title,"Claude · GPT에 보내고 토론");
  set("collaborationChoice","compare");set("flowMode","development");
  assert.equal(el("devOptions").hidden,true);
  assert.equal(el("debateChoice").hidden,true);
  assert.match(el("composerInfo").textContent,/Claude · GPT/);
  assert.match(el("composerInfo").textContent,/기본 1회씩/);
  assert.equal(el("chatAction").title,"Claude · GPT에 보내고 답변 비교");
  assert.equal(el("chatAction").getAttribute("aria-label"),el("chatAction").title);
  f.run('state.settings.routing.connected=["claude"];updateComposer()');
  assert.equal(el("debateChoice").getAttribute("aria-invalid"),"true");
  assert.doesNotMatch(el("chatAction").title,/GPT/);
  f.run('state.settings.routing.connected.push("codex");updateComposer()');
  set("flowMode","question");
  const command="  일정 자동화 아이디어\n";
  el("chatInput").value=command;await el("chatInput").fire("input");await el("chatAction").click();
  const [method,p]=sent[0];
  assert.equal(method,"primarySend");assert.equal(p.command,command);
  assert.equal(p.account,"claude");assert.deepEqual(Array.from(p.compareAccounts),["codex"]);
  assert.equal(p.debateAccount,null);assert.equal(p.isolatedReview,false);
  assert.equal(el("collaborationChoice").value,"");
  assert.doesNotMatch(el("chatAction").title,/답변 비교/);
  f.scope.rows=["claude","codex"].map((kind,i)=>({id:kind,number:i+1,status:"done",command,attached:[],result:"원안 "+i,
    profileLabel:kind==="claude"?"Claude":"GPT",profileId:kind,family:kind,artifacts:[],
    flow:{mode:"question",comparison:true,batch:"a",pair:true,action:"draft",selection:{}}}));
  f.run('chatData={turns:rows};state.jobs=rows.map(r=>({...r,primary:true}));paintTranscript()');
  const log=el("chatLog");
  assert.equal(log.querySelectorAll(".flow-answer").length,2);
  assert.equal(log.querySelectorAll(".user-message").length,1);
  assert.match(log.textContent,/Claude/);assert.match(log.textContent,/GPT/);
  assert.doesNotMatch(log.textContent,/이전 비교 결과/);
  await click(log,"모두 참고");assert.equal(sent.at(-1)[0],"useAllAnswers");
  await click(log,"이 답변 채택");assert.equal(sent.at(-1)[0],"selectAnswer");
  assert.equal(sent.at(-1)[1].job,"claude");
  f.run('rows[0].flow.chosen=true;rows[0].folderReport={state:"candidate",message:"사본"};paintTranscript()');
  assert.equal(el("requestScope").dataset.resolved,"claude");
  assert.match(log.textContent,/채택한 답변/);assert.match(log.textContent,/폴더에 반영/);
  assert.equal(f.errors.length,0);
  console.log("Ordered presets, preserved collaboration, unavailable peer, one-turn comparison, choice and folder controls passed.");
})().catch(e=>{console.error(e);process.exitCode=1;});
