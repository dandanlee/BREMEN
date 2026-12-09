"use strict";
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),vm=require("node:vm");
const f=require("./ui_dom").fixture(["app.js","workspace.js","chat.js"]);
const doc=f.document,get=id=>doc.querySelector("#"+id);
for(const cls of ["shell","spaces"]){const el=doc.createElement("div");el.className=cls;doc.body.append(el);}
vm.runInContext(fs.readFileSync(path.join(__dirname,"../ui/studio.js"),"utf8"),f.scope);
f.run(`
  renderDock=()=>{};
  state={rev:1,threads:[],projects:[],jobs:[{id:"a",number:1,status:"done",primary:true,quality:{use:"unknown"}},
    {id:"b",number:2,status:"blocked",approvals:1,command:"승인할 업무"}]};
  chatThread="t";chatData={turns:[{id:"a",number:1,command:"기록",status:"done",testSummary:"통과 3 · 실패 0",filePaths:["main.py"],fileCount:1,appliedRecommendations:["Unslop","UI UX Pro Max"]}]};
  draft().text="작성 중인 원문";
  window.fitWorkspace=()=>{$("#statusPanel").hidden=!$("#officePanel").hidden;};
  window.workspaceView(false);refreshStudio();
`);
const body=get("statusBody");
for(const text of ["통과 3","미평가","미확인","main.py","승인 필요","Unslop","UI UX Pro Max"])assert.ok(body.textContent.includes(text),text);
get("officeTab").onclick();
assert.equal(get("officeTab").getAttribute("aria-pressed"),"true");
assert.ok(get("screen").hidden&&get("statusPanel").hidden&&!get("officePanel").hidden);
get("deskTab").onclick();
assert.equal(f.run("draft().text"),"작성 중인 원문");
assert.equal(f.run("chatThread"),"t");
assert.ok(!get("screen").hidden&&!get("statusPanel").hidden&&get("officePanel").hidden);
f.run('state.jobs[0].quality.use="failed";refreshStudio()');
assert.match(body.textContent,/사용 중 문제/);
f.run('chatThread=null;chatData=null;refreshStudio()');
assert.doesNotMatch(body.textContent,/main.py|사용 중 문제/);
assert.match(body.textContent,/승인할 업무/);
console.log("Office switch, draft, evidence, pending approvals and conversation isolation passed.");
