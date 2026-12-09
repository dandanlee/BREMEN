"use strict";
// Requests that used to open the Mac schedule editor must reach the selected model intact.
const assert=require("node:assert/strict"),{fixture}=require("./ui_dom");
const fs=require("node:fs"),path=require("node:path");
const shell=fs.readFileSync(path.join(__dirname,"../ui/index.html"),"utf8");
assert.doesNotMatch(shell,/calendarButton|calendar\.js|나의 일정/);
const f=fixture(["app.js","workspace.js","chat.js","projects.js","office-view.js","connections.js"]);
f.scope.crypto=require("node:crypto").webcrypto;
f.scope.sent=[];
f.run(`
 state={workRoles:[],threads:[],jobs:[],projects:[],groups:{},active:[],departments:[],skills:[],
   profiles:[{id:"codex",kind:"codex",label:"GPT"},{id:"claude",kind:"claude",label:"Claude"}],
   settings:{provider:"codex"}};
 const dockOrder=()=>[];
 rpc=async(method,p)=>{sent.push([method,p]);return {thread:"same",job:"one"};};
 sync=async()=>{};fetchConversation=async()=>{};goto=()=>{};
 renderChat();updateComposer();
`);
const el=id=>f.document.querySelector("#"+id);
(async()=>{
  const input=el("chatInput");
  const examples=[
    ["codex","오늘 일정 보여주세요"],
    ["claude","내일 오후 3시에 디자인 회의 추가해줘"],
    ["codex","로그를 분석하고 내일 오후 3시에 회의도 잡아줘"],
    ["claude","  두 안의 차이를 비교하고\n내일 11시에 점검 등록해줘  "],
  ];
  for(const [account,text] of examples){
    const route=el("requestScope");
    route.value=account==="codex"?"":account;route.onchange();
    input.value=text;await input.fire("input");
    const before=f.scope.sent.length;
    await el("chatAction").click();
    assert.equal(f.scope.sent.length,before+1,text);
    const [method,p]=f.scope.sent[before];
    assert.equal(method,"primarySend");
    assert.equal(p.command,text);
    assert.equal(p.account,account);
    assert.equal(p.thread,before?"same":null);
  }
  // Selecting a suggestion must keep the unfinished draft, focus it and wait for Send.
  f.run('state.threads=[{id:"same",latest:"one"}];draft().text="추가 조건";');
  for(let i=0;i<2;i++)await f.run('useNextStep({id:"one"},{command:"이전 결과를 검증해 주세요.",worker:"development",format:"auto"})');
  assert.equal(input.value,"추가 조건\n\n이전 결과를 검증해 주세요.");
  assert.equal(f.run("draft().mode"),"development");
  assert.equal(el("workerChoice").value,"auto");
  assert.ok(f.document.activeElement===input);
  assert.equal(f.run("draft().messageId"),null);
  assert.equal(f.scope.sent.length,examples.length);
  assert.equal(f.errors.length,0);
  console.log("Original requests, chosen accounts, continuity and suggestion drafts passed.");
})().catch(error=>{console.error(error);process.exitCode=1;});
