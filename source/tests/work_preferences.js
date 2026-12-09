"use strict";
const assert=require("node:assert/strict"),{fixture}=require("./ui_dom");
const f=fixture(["app.js","workspace.js","chat.js","projects.js","office-view.js","connections.js"]);
f.scope.sent=[];
f.run(`
  state={workRoles:[{target:"practice:writer",name:"편집자"}],threads:[],jobs:[],
    projects:[{id:"new",skills:[],workPreferences:{web:{author:"claude",partner:"codex"}}},
      {id:"old",skills:[],protectedContext:true}],
    groups:{},active:[],departments:[],officeRooms:[],organization:{active:true,privacy:"connected"},
    profiles:[{id:"codex",kind:"codex",label:"GPT"},{id:"claude",kind:"claude",label:"Claude"},
      {id:"extra",kind:"claude",label:"다른 Claude"},{id:"ollama",kind:"ollama",label:"로컬"}],
    skills:[],settings:{provider:"codex",routing:{connected:["codex","claude","extra"],automatic:{web:"codex"}}}};
  const dockOrder=()=>[];
  rpc=async(method,p)=>{sent.push([method,p]);};
  sync=async()=>{};fetchConversation=async()=>{};goto=()=>{};toast=()=>{};
  renderChat();
  const prefs={},form=projectAccountsEditor(prefs,false);
`);
const el=id=>f.document.querySelector("#"+id);
const set=(id,val)=>{el(id).value=val;el(id).onchange();};
(async()=>{
  const form=f.run("form");
  const picks=form.querySelectorAll("select");
  assert.equal(picks.length,4);
  picks[0].value="claude";await picks[0].fire("change");
  assert.equal(f.run("prefs.web.author"),"claude");
  f.run('state.settings.workPreferences={web:{role:"practice:writer",partner:"extra"}};updateComposer()');
  assert.doesNotMatch(el("composerInfo").textContent,/편집자/);
  assert.equal(el("collaborationChoice").value,"");
  assert.equal(el("assigneeChoice").options[0].textContent,"지정 안 함");
  f.run('draft().text="비교할 질문";updateComposer()');
  for(const kind of ["compare","debate"]){
    set("collaborationChoice",kind);
    assert.equal(el("debateChoice").hidden,false);
    assert.equal(el("debateChoice").value,"");
    assert.equal(el("debateChoice").getAttribute("aria-invalid"),"true");
    assert.equal(el("chatAction").disabled,true);
    set("debateChoice",kind==="compare"?'["extra"]':"extra");
    assert.ok(!el("chatAction").disabled);
    assert.match(el("composerInfo").textContent,/다른 Claude/);
    f.run('state.settings.routing.connected=["codex","claude"];updateComposer()');
    assert.equal(el("debateChoice").hidden,true);
    assert.equal(el("confirmPeer").hidden,false);
    assert.equal(el("chatAction").disabled,true);
    await el("confirmPeer").click();
    assert.equal(el("confirmPeer").hidden,true);
    assert.ok(!el("chatAction").disabled);
    assert.doesNotMatch(el("composerInfo").textContent,/다른 Claude/);
    f.run('state.settings.routing.connected=["codex"];updateComposer()');
    assert.equal(el("chatAction").disabled,true);
    assert.equal(el("confirmPeer").hidden,true);
    assert.equal(el("collaborationChoice").value,kind);
    set("collaborationChoice","");
    f.run('state.settings.routing.connected=["codex","claude","extra"];updateComposer()');
  }
  f.run('state.projects[0].defaultRole="practice:writer";chatProject="new";updateComposer()');
  assert.match(el("composerInfo").textContent,/편집자/);
  set("assigneeChoice","@auto");
  assert.doesNotMatch(el("composerInfo").textContent,/편집자/);
  assert.equal(el("requestScope").dataset.resolved,"claude");
  assert.equal(el("collaborationChoice").value,"");
  set("collaborationChoice","debate");
  assert.equal(el("debateChoice").value,"codex");
  assert.equal(el("debateChoice").hidden,true);
  set("collaborationChoice","");
  f.run('chatProject="old";updateComposer()');
  assert.equal(el("collaborationChoice").hidden,true);
  f.run('chatProject=null;draft().account=null;state.organization.privacy="local";updateComposer()');
  assert.equal(el("requestScope").dataset.resolved,"ollama");
  assert.equal(el("collaborationChoice").hidden,true);
  assert.equal(f.run("projectAccountsEditor({},true)").querySelector("select").options.length,2);
  assert.ok(f.run('attentionJob({status:"done",decision:"채택 대기"})'));
  assert.ok(!f.run('attentionJob({status:"done",decision:"채택"})'));
  assert.ok(f.run('attentionJob({status:"done",reviewIssue:"검증 실패"})'));
  assert.ok(!f.run('attentionJob({status:"failed",archived:true})'));
  f.run(`state.organization.privacy="connected";
    state.settings.routing.automatic={web:"claude",debate:"codex"};
    state.profiles.find(p=>p.id==="extra").health={billingNote:"unavailable"};updateComposer();`);
  set("collaborationChoice","debate");
  assert.equal(el("requestScope").dataset.resolved,"codex");
  assert.equal(el("debateChoice").value,"claude");
  assert.equal(el("debateChoice").hidden,true);
  set("requestScope","claude");
  assert.equal(el("requestScope").dataset.resolved,"claude");
  assert.equal(el("debateChoice").value,"codex");
  set("collaborationChoice","");
  assert.equal(f.scope.sent.length,0);
  assert.equal(f.errors.length,0);
  console.log("Scoped roles, automatic and explicit peers, archived records and access boundaries passed.");
})().catch(e=>{console.error(e);process.exitCode=1;});
