"use strict";
const assert=require("node:assert/strict"),{fixture}=require("./ui_dom");
const f=fixture(["app.js","workspace.js","chat.js","projects.js","office-view.js","connections.js"]);
f.scope.crypto=require("node:crypto").webcrypto;
f.scope.sent=[];
f.run(`
 state={workRoles:[],threads:[],jobs:[],projects:[],groups:{},active:[],departments:[],profiles:[{id:"codex",kind:"codex",label:"GPT"},{id:"claude",kind:"claude",label:"Claude"}],skills:[],settings:{provider:"codex"}};
 const dockOrder=()=>[];
 rpc=async(method,p)=>{sent.push([method,p]);return {thread:"test-chat",job:"one"};};
 sync=async()=>{};fetchConversation=async()=>{};goto=()=>{};renderChat();
`);
const el=id=>f.document.querySelector("#"+id);
(async()=>{
  assert.equal(el("collaborationChoice").value,"");
  el("collaborationChoice").value="debate";el("collaborationChoice").onchange();
  el("debateChoice").value="claude";el("debateChoice").onchange();
  assert.match(el("composerInfo").textContent,/기본 6회/);
  el("chatInput").value="  해결책을 두고 토론해 줘.\n";await el("chatInput").fire("input");
  await el("chatAction").click();
  let [m,d]=f.scope.sent[0];
  assert.equal(m,"primarySend");assert.equal(d.account,"codex");assert.equal(d.debateAccount,"claude");
  assert.equal(d.command,"  해결책을 두고 토론해 줘.\n");
  assert.equal(f.run("Boolean(draft().debateAccount)"),false);
  f.run('renderChat()');
  el("publicQuery").value="공개된 통계";el("publicQuery").oninput();
  el("editPermission").value="read";el("editPermission").onchange();
  el("chatInput").value="앞선 내용과 비교";await el("chatInput").fire("input");await el("chatAction").click();
  d=f.scope.sent[1][1];assert.equal(d.publicQuery,"공개된 통계");assert.equal(d.editPermission,"read");assert.equal(d.debateAccount,null);
  f.run('draft().mode="development";renderChat();updateComposer()');
  assert.equal(el("devOptions").hidden,false);
  el("devHelp").checked=true;el("devHelp").onchange();el("finalReview").value="claude";el("finalReview").onchange();
  el("chatInput").value="앱을 개발해 줘";await el("chatInput").fire("input");await el("chatAction").click();
  d=f.scope.sent[2][1];assert.equal(d.milestoneReview,"final");assert.equal(d.reviewAccount,"claude");assert.equal(d.support,"auto");
  f.run('sessionServices=async()=>sent.push(["status"]);connectionForm=()=>sent.push(["form"]);toast=()=>{}');
  for(const q of ["Tableau 연결 상태를 확인하는 방법은?","AWS가 연결됐을 때 오류를 설명해 줘","구글 드라이브 연결을 설명해 줘","AWS와 Oracle 연결","AWS 연결 상태를 영어로 번역해 줘"]){
    assert.equal(await f.run("chatServiceCommand("+JSON.stringify(q)+")"),false,q);
  }
  assert.equal(await f.run('chatServiceCommand("AWS 연결 상태 알려줘")'),true);
  assert.equal(f.scope.sent.at(-1)[0],"status");
  assert.equal(await f.run('chatServiceCommand("AWS 비밀번호=EXAMPLE",false)'),true);
  assert.equal(f.scope.sent.at(-1)[0],"form");
  f.run('draft().mode="ideas";renderChat();updateComposer()');
  el("collaborationChoice").value="review";el("collaborationChoice").onchange();
  el("chatInput").value="위 2안만 다시 검토";await el("chatInput").fire("input");await el("chatAction").click();
  assert.equal(f.scope.sent.at(-1)[1].isolatedReview,true);
  assert.equal(f.scope.sent.at(-1)[1].debateAccount,null);
  const decided=f.run(`turnElement({id:"judged",number:2,command:"검토",attached:[],status:"done",result:"최종",artifacts:[],files:[],approvals:[],
    blindDebate:{lead:"GPT",judge:"Claude",isolated:true,sources:[],decision:{adopted:"두 번째",reason:"요건 충족",notAdopted:"비용",openQuestions:"수요"}},debate:[]})`);
  assert.match(decided.querySelector(".debate-record").textContent,/독립 판정 Claude/);
  assert.match(decided.querySelector(".debate-decision").textContent,/요건 충족/);
  const pane=f.run(`turnElement({id:"audit",number:1,command:"질문",attached:[],status:"done",result:"결론",
    artifacts:[],files:[],approvals:[],blindDebate:{lead:"GPT"},debate:[
      {alias:"B",phase:"독립안",label:"GPT",text:"둘째"},
      {alias:"A",phase:"독립안",label:"Claude",text:"첫째"},
      {alias:"평가 2",label:"GPT",order:"B → A",keyPoint:"**효과** 확인",text:"근거"},
      {alias:"평가 1",label:"Claude",order:"A → B",keyPoint:"**수요** 확인",text:"근거"}
    ]},false)`);
  assert.deepEqual(Array.from(pane.querySelectorAll(".debate-opinion"),n=>n.dataset.opinion),["A","B","평가 1","평가 2"]);
  assert.equal(pane.querySelector(".debate-point").querySelector("strong").textContent,"수요");
  assert.match(pane.querySelector(".debate-record").textContent,/B → A/);
  assert.equal(f.errors.length,0);
  console.log("Explicit one-turn debate, source permissions, isolated query, development options and service intent passed.");
})().catch(e=>{console.error(e);process.exitCode=1});
