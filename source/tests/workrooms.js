"use strict";
const assert=require("node:assert/strict"),{fixture}=require("./ui_dom");
const f=fixture(["floor.js","workrooms.js","office-view.js","app.js","dock.js","chat.js"]);
const rooms={question:"대화실",ideas:"기획실",development:"개발실",document:"자료 제작실"};
const snap={workRooms:rooms,officeRooms:[],organization:{firstRun:true},departments:[],threads:[],projects:[],active:[],jobs:[],
  settings:{provider:"second"},profiles:[{id:"second",kind:"claude"}],groups:{},groupOrder:[],staff:{byGroup:{}},dockLayout:{}};
const requests=[];
f.scope.snap=snap;f.scope.requests=requests;
f.run('state=snap;chatThread="thread";renderSidebarResources=()=>{};rpc=async(method,params)=>requests.push({method,...params});renderDock()');
const host=f.document.querySelector("#dockBody");
const visibleRooms=()=>host.querySelectorAll(".department-space").map(n=>n.dataset.room);
assert.deepEqual(visibleRooms(),Object.keys(rooms));
assert.match(host.textContent,/Claude대기/);
const idle=f.run('workroomFloor(state,chatThread)');
for(const people of Object.values(idle.people)){
  assert.equal(people.length,1);assert.equal(people[0].family,"claude");
}
assert.doesNotMatch(host.textContent,/공동 기획|단독 개발/);
assert.doesNotMatch(host.textContent,/전문 조직|업무별 사무실/);
function job(id,room,family,batch,status,extra={}){
  return {id,number:Number(id),command:"검토 요청",thread:"thread",status,
    desk:{room,family,batch,action:"draft",files:[],...extra}};
}
snap.jobs=[job("8","development","claude","dev","running",{sourceRoom:"ideas",sourceNumber:3}),
  job("7","document","claude","doc","done",{files:["보고서.docx"]}),job("6","document","codex","doc","done",{files:["보고서.docx"]}),
  job("5","ideas","claude","rev","blocked",{action:"cross",peer:"codex"}),job("4","ideas","codex","rev","running",{action:"cross",peer:"claude"}),
  job("3","ideas","claude","first","done"),job("2","ideas","codex","first","done"),{...job("1","document","codex","hidden","done"),thread:"other"}];
snap.active=[{job:"8",agent:"전문가",workRole:"BI 컨설턴트",stage:"code",phase:"author",model:"실행 모델",profileId:"second"},
  {job:"4",agent:"전문가",stage:"expert-answer",phase:"author",model:"검토 모델",profileId:"codex"}];
f.run('pinnedRoom="all";renderDock()');
assert.match(host.textContent,/GPTClaude 초안 검토 중/);
assert.match(host.textContent,/Claude보완 필요/);
assert.match(host.textContent,/Claude채택된 기획 구현 중/);
assert.match(host.textContent,/BI 컨설턴트/);
assert.match(host.textContent,/기획실 #0*3에서 인계/);
assert.equal(host.querySelectorAll(".spatial-seat").length,5);
assert.equal(host.querySelectorAll(".seat-file").length,2);
(async()=>{
  await host.querySelectorAll(".seat-file")[0].click();
  await host.querySelectorAll(".spatial-seat").find(n=>n.title.includes("Claude")&&n.title.includes("산출물")).click();
  assert.deepEqual(requests.map(r=>[r.method,r.id,r.name]),[["previewArtifact","6","보고서.docx"],["previewArtifact","7","보고서.docx"]]);
  snap.active=[];snap.jobs.forEach(j=>{if(j.status==="running")j.status="paused";});
  f.run('renderDock()');
  assert.doesNotMatch(host.textContent,/검토 중|구현 중/);
  f.run('chatThread=null;renderDock()');
  assert.equal(host.querySelectorAll(".seat-file").length,0);
  assert.equal(host.querySelectorAll(".spatial-seat").length,0);
  f.run('chatThread="thread";pinnedRoom="development"');
  const team=job("9","development","claude","role-batch","running");
  team.developmentTeam=["UX/UI 디자이너","프론트엔드 엔지니어","백엔드 엔지니어"].map((role,i)=>({
    id:["dev-ux","dev-frontend","dev-backend"][i],role,family:"claude",state:i===1?"blocked":"running",
    clock:{seconds:12,since:i===1?null:Date.now()/1000-5},reason:i===1?"저장된 소스 재개":"",retry:i===1}));
  snap.jobs=[team];snap.active=team.developmentTeam.filter(r=>!r.retry).map(r=>({job:team.id,stage:r.id,agent:r.role,phase:"author",profileId:"second"}));
  f.run("renderDock()");
  const view=f.run('workroomFloor(state,chatThread)');
  assert.equal(view.people.development.length,3);
  assert.equal(view.staff.byGroup.development.working,2);
  assert.ok(view.people.development.every(p=>p.deskLabel.startsWith("Claude")));
  assert.match(host.textContent,/저장된 소스 재개/);
  const timers=host.querySelectorAll(".elapsed-time");
  assert.ok(timers.some(node=>node.textContent==="실행 12초"));
  assert.ok(timers.some(node=>node.dataset.since));
  f.scope.sync=async()=>{};
  await host.querySelectorAll("button").find(b=>b.textContent==="이 역할 재개").click();
  assert.equal(requests.at(-1).action,"retryRole");
  assert.equal(requests.at(-1).stage,"dev-frontend");
  assert.equal(f.errors.length,0,JSON.stringify(f.errors));
  console.log("Four work rooms, independent desk states, adopted handoff and per-author artifact opening passed.");
})().catch(e=>{console.error(e);process.exitCode=1;});
