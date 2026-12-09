"use strict";
const $ = (s, parent=document) => parent.querySelector(s);
function el(tag, cls="", content="") {
  const n=document.createElement(tag);
  if (cls) n.className=cls;
  if (content!=="" && content!=null) n.textContent=content;
  return n;
}
function box(cls,...nodes) { const n=el("div",cls); n.append(...nodes); return n; }
const glyphs={
  gear:"M9.7 3.3 10.2 2h3.6l.5 1.3.4 1.1 1.5.9 2.5-.4 1.8 3.1-1.6 2-.1 1.9 1.7 2-1.8 3.1-2.5-.4-1.6.9-.8 2.5h-3.6l-.8-2.5-1.6-.9-2.5.4-1.8-3.1 1.7-2-.1-1.9-1.6-2 1.8-3.1 2.5.4 1.5-.9z M15.3 11a3.3 3.3 0 1 1-6.6 0 3.3 3.3 0 1 1 6.6 0Z",
  maximize:"M4 10V4h6m4 0h6v6m0 4v6h-6m-4 0H4v-6",restore:"M9 3h12v12m-18-6h12v12H3z",
  floor:"M3 3h18v18H3z M12 3v7m0 4v7M3 12h6m6 0h6",list:"M7 6h14M7 12h14M7 18h14M3 6h.1M3 12h.1M3 18h.1",
  pulse:"M2 12h5l3-7 4 14 3-7h5",tune:"M3 6h7m4 0h7M3 12h12m4 0h2M3 18h3m4 0h11M10 3v6m5 0v6m-9 0v6",
  office:"M3 21V7l9-4v18M12 9h8v12M1 21h22M6 10h2m-2 4h2m7-1h2m-2 4h2",plus:"M12 5v14M5 12h14",
  task:"M5 5h5l2 2h7v12H5z",people:"M15 20v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2M9.5 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6M16 7a3 3 0 0 1 0 5m1 3a4 4 0 0 1 4 4",
  review:"M4 4h16v13H9l-4 4v-4H4z M8 10l2 2 5-5",tokens:"M3 8l9-5 9 5-9 5zM3 12l9 5 9-5M3 16l9 5 9-5",
  file:"M6 3h8l4 4v14H6zM14 3v5h4M9 13h6m-6 4h6",close:"M5 5l14 14M19 5 5 19",
  back:"m14 5-7 7 7 7",arrow:"M5 12h14m-6-6 6 6-6 6",attachment:"m7 13 7-7a3 3 0 0 1 4 4l-9 9a5 5 0 0 1-7-7l9-9",
  download:"M12 3v12m-5-5 5 5 5-5M5 17v4h14v-4",refresh:"M20 7v5h-5M4 17v-5h5M6 8a7 7 0 0 1 12-2l2 3M4 15l2 3a7 7 0 0 0 12-2",
  chat:"M4 4h16v12H9l-5 4z",send:"M12 19V5m-6 6 6-6 6 6",stop:"M6 6h12v12H6z",chevron:"m9 5 7 7-7 7",
  layer:"m3 8 9-5 9 5-9 5zM3 14l9 5 9-5",folder:"M3 7V5h6l2 2h10v12H3z",code:"m8 7-5 5 5 5m8-10 5 5-5 5m-3-14-3 18",
  skill:"m12 3 8 4.5v9L12 21l-8-4.5v-9z M4 7.5l8 4.5 8-4.5M12 12v9",
  more:"M4 12h1m6 0h1m6 0h1",move:"M9 5H4v14h5m4-12 5 5-5 5m-5-5h10"
};
Object.assign(glyphs,{pin:"m8 3 8 0-1 6 4 4v2H5v-2l4-4zM12 15v7",trash:"M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7",edit:"m4 16-1 5 5-1L20 8l-4-4zM14 6l4 4",check:"m5 12 4 4L19 6"});
function icon(key) {
  const ns="http://www.w3.org/2000/svg", s=document.createElementNS(ns,"svg"), p=document.createElementNS(ns,"path");
  s.setAttribute("viewBox","0 0 24 24");s.setAttribute("class","icon");s.setAttribute("aria-hidden","true");
  p.setAttribute("d",glyphs[key]||glyphs.task);p.setAttribute("fill","none");p.setAttribute("stroke","currentColor");
  p.setAttribute("stroke-width","1.7");p.setAttribute("stroke-linejoin","round");p.setAttribute("stroke-linecap","round");
  s.append(p);return s;
}
document.querySelectorAll("[data-icon]").forEach(n=>n.replaceWith(icon(n.dataset.icon)));
const pending=new Map();
let seq=0;
const rpcPage=Date.now().toString(36)+"-"+Math.random().toString(36).slice(2);
function rpc(method,params={}) {
  return new Promise((resolve,reject)=>{
    const id=rpcPage+"-"+(++seq), handler=window.webkit?.messageHandlers?.office;
    if (!handler) { reject(new Error("BREMEN 앱에서 열어 주세요.")); return; }
    pending.set(id,{resolve,reject});
    try {handler.postMessage({id,method,params});}
    catch(e){pending.delete(id);reject(e);}
  });
}
window.officeReply=m=>{
  if(m.event==="terminalReady"){window.terminalOutputReady?.();return;}
  const wait=pending.get(m.id);if (!wait) return;pending.delete(m.id);
  if(m.error)wait.reject(new Error(m.error));else wait.resolve(m.value);
};
window.officeDisconnected=()=>{
  for(const wait of pending.values())wait.reject(new Error("업무 엔진 연결이 끊겼습니다."));
  pending.clear();engine(false);
};
const pages={chat:"업무 대화",skills:"스킬 보관함",jobs:"업무 기록",settings:"운영 설정",detail:"업무 상세"};
const statuses={queued:"배정 대기",running:"진행 중",done:"완료",failed:"호출 실패",blocked:"보완 필요",paused:"일시정지",cancelled:"종료",waiting:"대기",
                approval:"사용자 승인 대기",awaiting:"사용자 승인 대기",dependency:"선행 작업 대기",ready:"배정 가능",reviewer:"교차 검토 중"};
const needsEvidence=j=>j?.status==="done"&&Boolean(j.searchNotice);
const attentionReason=j=>j?.archived?"":j?.decision==="채택 대기"?"채택 대기":j?.reviewIssue||(j?.firstReview==="changes"||j?.quality?.missing||j?.quality?.use==="failed"?"수정 필요":"");
const attentionJob=j=>!j.archived&&(attentionReason(j)||needsEvidence(j)||j.approvals>0||j.developmentTeam?.some(r=>r.retry)||["awaiting","failed","paused","blocked"].includes(j.status));
const levels={light:"경량",standard:"일반",advanced:"고난도"};
const role=p=>p==="reviewer"?"교차 검토":"작성";
const screen=$("#screen"), modal=$("#modal"), contents=$("#modalBody");
let state=null,page="chat",jobId=null,filter="all",busy=false,toastTimer,detailStamp=0,renderPending=false;
let maintenanceRunning=false;
const num=n=>String(n).padStart(3,"0");
const clock=t=>new Date(t*1000).toLocaleTimeString("ko-KR",{hour:"2-digit",minute:"2-digit",hour12:false});
const date=t=>new Date(t*1000).toLocaleString("ko-KR",{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false});
function updateElapsed(node){
  const since=Number(node.dataset.since)||0;
  const seconds=Math.max(0,Math.floor(Number(node.dataset.seconds)+(since?Date.now()/1000-since:0)));
  const hours=Math.floor(seconds/3600),minutes=Math.floor(seconds/60)%60;
  node.textContent=(node.dataset.label||"")+(hours?hours+"시간 ":"")+(hours||minutes?minutes+"분 ":"")+(seconds%60)+"초";
}
function updateWorkerWatch(node){
  const minutes=Math.floor((Date.now()/1000-Number(node.dataset.lastActivity))/60);
  node.hidden=minutes<5;
  if(!node.hidden)node.textContent="마지막 진행 신호 후 "+minutes+"분 경과";
}
function elapsedNode(timing,label=""){
  const node=el("small","elapsed-time");
  node.dataset.seconds=String(timing?.seconds||0);node.dataset.label=label;
  if(timing?.since)node.dataset.since=String(timing.since);
  updateElapsed(node);return node;
}
function retryRoleButton(job,stage){
  return button("이 역할 재개",async()=>{
    await rpc("control",{id:job,stage,action:"retryRole"});await sync(true);
    toast("중단된 역할을 다시 배정했습니다.");
  },"turn-link");
}
const status=s=>el("span","state "+s,statuses[s]||s);
const jobStatus=j=>attentionReason(j)?el("span","state awaiting",attentionReason(j)):needsEvidence(j)?el("span","state awaiting","확인 필요"):status(j.status);
function toast(msg,action=null){const n=$("#toast");n.textContent=msg;if(action)n.append(button(action.label,async()=>{await action.run();n.classList.remove("show");},"toast-action"));n.classList.add("show");clearTimeout(toastTimer);toastTimer=setTimeout(()=>n.classList.remove("show"),action?9000:3800);}
function button(text,fn,cls="secondary",symbol=null) {
  const b=el("button",cls);b.type="button";
  if(symbol)b.append(icon(symbol));b.append(document.createTextNode(text));
  b.addEventListener("click",async()=>{if(b.disabled)return;b.disabled=true;try{await fn();}catch(e){showError(e);}finally{b.disabled=false;}});
  return b;
}
function showError(e){
  const msg=e?.message||String(e);
  if(modal.open){let n=$(".formerror",contents);if(!n){n=el("p","notice formerror spaced");contents.append(n);}n.textContent=msg;}
  else toast(msg);
}
function engine(ok){
  $("#engineDot").className="dot "+(ok?"live":"bad");
  $("#engineText").textContent=ok?"실시간":"연결 끊김";
  if(!ok&&$("#sideAuth"))paintConnection([]);
}
function paintConnection(profiles){
  const indicator=$("#sideAuth"),linked=profiles.filter(p=>p.kind!=="ollama"&&p.health?.state==="ready");
  const description=linked.length?"연결됨 · "+linked.map(p=>p.kind==="gemini"?"Gemini":p.label).join(", "):"연결된 계정 없음";
  indicator.dataset.connected=linked.length?"yes":"no";
  indicator.title=description+" · 계정 연결 열기";
  indicator.setAttribute("aria-label","연결 상태 · "+indicator.title);
  indicator.onclick=()=>openSettings("accounts");
}
async function sync(force=false) {
  for(const node of document.querySelectorAll(".elapsed-time[data-since]"))updateElapsed(node);
  for(const node of document.querySelectorAll(".worker-watch"))updateWorkerWatch(node);
  if(maintenanceRunning||(busy&&!force))return;busy=true;
  let connected=false;
  try{
    const retryDue=state?.jobs?.some(j=>j.retryAt&&j.retryAt<=Date.now()/1000);
    const next=await rpc("snapshot",{since:force||retryDue?-1:state?.rev,withCapacity:page==="settings"||page==="jobs"});
    connected=true;engine(true);
    if(!next.unchanged && (!state || next.rev>=state.rev)){
      state=next;renderPending=true;
    }
    if(next.unchanged && state && next.capacity!=null){
      state.capacity=next.capacity;state.reason=next.reason;
      if(page==="settings")updateWorkerCapacity();
      if(page==="jobs")updateDispatchCapacity();
    }
    if(state&&typeof refreshQuotaClock==="function")refreshQuotaClock();
    // Retry a failed paint even when the engine's revision has not changed.
    if(renderPending&&state){
      paintConnection([...state.profiles,...(state.loginProfiles||[])]);
      const selected=state.threads.find(t=>t.id===chatThread);
      if(selected)chatProject=selected.project;
      else if(chatProject&&!state.projects.some(p=>p.id===chatProject))chatProject=null;
      renderThreadList(); renderDock();
      if(page==="detail")await loadDetail();else if(page!=="settings"||force||!$(".settings",screen)||settingsCatalogKey()!==settingsCatalogStamp)render();
      else if($("#profilesPanel")){
        if(profilePanelKey()!==profilePanelStamp)$("#profilesPanel").replaceWith(profilesPanel());
        updateWorkerCapacity();
      }
      window.refreshStudio?.();
      renderPending=false;
    }
  }catch(e){
    if(!connected){
      if(state&&typeof refreshQuotaClock==="function")refreshQuotaClock();
      engine(false);
      if(!state)screen.replaceChildren(box("card pad",el("h2","","업무 엔진을 연결할 수 없습니다"),el("p","muted spaced",e.message),
        button("다시 연결",()=>sync(true),"secondary spaced","refresh")));
    }else{
      console.error("업무 화면 갱신 실패",e);
      screen.replaceChildren(box("card pad",el("h2","","업무 화면을 불러오지 못했습니다"),el("p","muted spaced",e.message),
        button("화면 다시 표시",()=>sync(true),"secondary spaced","refresh")));
    }
  }finally{busy=false;}
}
const workspaceMenu=$("#workspaceMenu"),workspaceMenuButton=$("#workspaceMenuButton");
function setWorkspaceMenu(open){
  workspaceMenu.hidden=!open;
  workspaceMenuButton.setAttribute("aria-expanded",String(open));
}
workspaceMenuButton.addEventListener("click",()=>{
  const open=workspaceMenu.hidden;
  setWorkspaceMenu(open);
  if(open)($(".nav.on",workspaceMenu)||$(".nav",workspaceMenu)).focus();
  else workspaceMenuButton.focus();
});
function dismissOutsideMenu(e){
  if(!workspaceMenu.hidden&&!workspaceMenu.contains(e.target)&&!workspaceMenuButton.contains(e.target))setWorkspaceMenu(false);
}
document.addEventListener("pointerdown",dismissOutsideMenu);
document.addEventListener("focusin",dismissOutsideMenu);
document.addEventListener("keydown",e=>{
  if(e.key==="Escape"&&!workspaceMenu.hidden){
    e.preventDefault();setWorkspaceMenu(false);workspaceMenuButton.focus();
  }
});
function goto(p,id=null) {
  if(window.innerWidth<1000&&!$("#statusPanel")?.hidden)$("#statusClose")?.onclick?.();
  window.workspaceView?.(false);
  if(!workspaceMenu.hidden){
    const returnFocus=workspaceMenu.contains(document.activeElement);
    setWorkspaceMenu(false);
    if(returnFocus)workspaceMenuButton.focus();
  }
  page=p;jobId=id;detailStamp++;window.refreshStudio?.();
  $("#pageTitle").textContent=pages[p];
  $("#screen").classList.toggle("chat-screen",p==="chat");
  if(state){renderThreadList();renderDock();}
  document.querySelectorAll(".nav").forEach(n=>{
    const current=n.dataset.page===(p==="detail"?"jobs":p);
    n.classList.toggle("on",current);
    if(current)n.setAttribute("aria-current","page");else n.removeAttribute("aria-current");
  });
  if(p==="detail"){screen.replaceChildren(el("div","card empty","업무를 불러오고 있습니다."));loadDetail().catch(showError);}
  else render();
  screen.scrollTop=0;
}
document.querySelectorAll(".nav").forEach(n=>n.addEventListener("click",()=>goto(n.dataset.page)));
function headerSub(){
  const project=currentProject(),cli=page==="chat"&&officeMode==="cli";
  $("#pageTitle").textContent=page==="chat"&&project?project.name:pages[page];
  if(cli)$("#pageTitle").textContent="터미널";
  const title=$(".head-title");
  if(title)title.hidden=page==="chat"&&!cli&&!project&&!chatThread&&!branchSource;
  const actions=$("#projectActions");actions.replaceChildren();
  if(page==="chat"&&state&&!window.bremenWindows&&officeMode!=="cli")actions.append(modeSwitch());
  if(page==="chat"&&!cli&&project)actions.append(button("프로젝트 설정",()=>projectForm(project.id),"header-settings","tune"));
  $("#pageSub").textContent=cli?terminalCountLabel():page==="chat"?(state?.threads.find(t=>t.id===chatThread)?.title||"새 대화"):
    page==="jobs"?"프로젝트별 실행 현황과 승인 요청":
    page==="settings"?"":page==="skills"?"등록한 작업 지침과 담당 그룹":"";
}
function render(){
  headerSub();window.refreshStudio?.();if(!state)return;
  screen.classList.toggle("chat-screen",page==="chat");
  if(page==="chat"&&officeMode==="cli")renderTerminals();
  else if(page==="chat")renderChat();
  else if(page==="jobs")renderJobs();
  else if(page==="settings")renderSettings();
  else if(page==="skills")renderSkills();
}
function panelHead(title,right){const n=box("cardhead",el("h2","",title));if(right)n.append(right);return n;}
function openJob(id){goto("detail",id);}
function logList(items){
  if(!items.length)return el("p","insetempty","업무 이력 없음");
  const n=box("loglist");
  for(const e of items){
    const b=el("div","log");b.append(el("time","",clock(e.at)),el("span","jobnum","#"+num(e.number)),
      el("span","tag",e.agent||state.groups[e.group]?.[0]||"운영"),el("span","message",e.text));b.title=e.text;n.append(b);
  }
  return n;
}
function jobRow(j){
  const who=j.profileLabel==="Claude Code"?"Claude":j.profileLabel;
  const facts=[who,j.decision!=="채택 대기"&&j.decision,Number.isInteger(j.modelCalls)?j.modelCalls+"회 호출":"",j.clock?.seconds!=null&&!j.clock.since?measuredDuration(Math.floor(j.clock.seconds)):""].filter(Boolean);
  const b=button("",()=>openJob(j.id),"jobrow");
  b.append(el("span","jobnum","#"+num(j.number)),box("record-copy",el("span","subject",j.command),el("small","fine",facts.join(" · "))),
            jobStatus(j),el("small","mono",date(j.updated)),icon("arrow"));return b;
}
const expandedJobThreads=new Set();
function updateDispatchCapacity(){
  const line=$("#dispatchCapacity");
  if(!line)return;
  const queued=state.jobs.filter(j=>j.dispatchState?j.dispatchState==="queue":j.status==="queued").length;
  const reduced=state.capacity<state.settings.limit?" · "+state.reason:"";
  line.textContent="작업 중 "+state.active.length+"명 · 현재 한도 "+state.capacity+"명 · 배정 대기 "+queued+"건"+reduced;
}
function projectActivityPanel(m){
  const panel=box("project-activity"),line=el("p","fine");
  line.id="dispatchCapacity";
  if(m?.projects){
    const metric=(label,value)=>box("project-metric",el("span","",label),value);
    panel.append(box("project-metrics",
      metric("실행 중인 프로젝트",el("strong","",m.active+"개")),
      metric("최대 동시 프로젝트",el("strong","",m.peak+"개")),
      metric("동시 실행 시간",elapsedNode({seconds:m.overlapSeconds,since:m.since}))));
    panel.append(el("p","fine","주 담당자 업무의 접수 당시 프로젝트 "+m.projects+"개 기준입니다. 휴지통은 제외하며, 두 곳 이상에서 실행이나 검사가 겹친 시간만 한 번씩 셉니다."+
      (m.partial?" 기록이 없는 일부 구간은 제외했습니다.":"")));
  }
  panel.append(line);
  return panel;
}
function renderJobs(){
  const filters=box("filterbar"), rules={all:"전체",active:"진행·대기",done:"완료",attention:"확인 필요"};
  for(const [k,label] of Object.entries(rules))filters.append(button(label,()=>{filter=k;renderJobs();},"chip "+(k===filter?"active":"")));
  const list=box("joblist");
  const matches=j=>filter==="all"||(filter==="done"?j.status==="done"&&!needsEvidence(j):filter==="active"?["running","queued"].includes(j.status):attentionJob(j));
  const grouped=new Map();
  for(const j of state.jobs){const id=j.thread||j.id;if(!grouped.has(id))grouped.set(id,[]);grouped.get(id).push(j);}
  let shown=0;
  for(const t of state.threads){
    const items=grouped.get(t.id)||[],visible=items.filter(matches);
    if(!visible.length)continue;
    shown++;
    const group=el("details","session-record");group.open=expandedJobThreads.has(t.id);
    group.addEventListener("toggle",()=>{if(group.isConnected){if(group.open)expandedJobThreads.add(t.id);else expandedJobThreads.delete(t.id);}});
    const summary=el("summary"),project=state.projects.find(p=>p.id===t.project);
    summary.append(box("session-record-title",el("strong","",t.title),el("small","",(project?.name||"일반")+" · 요청 "+new Set(items.map(j=>j.desk?.batch||j.id)).size+"건")),visible.some(attentionJob)?jobStatus(visible.find(attentionJob)):status(t.status));
    group.append(summary);
    for(const j of visible.slice().reverse())group.append(jobRow(j));
    if(!t.archived)group.append(button("대화 열기",()=>chooseThread(t.id),"quiet record-link","chat"));
    list.append(group);
  }
  if(!shown)list.append(el("p","insetempty",filter==="all"?"대화 없음":"해당 상태의 대화가 없습니다."));
  const board=box("card",panelHead("프로젝트 실행 현황"),projectActivityPanel(state.projectActivity));
  for(const request of state.mcpApprovals||[])board.append(mcpApprovalButton(request));
  const projectNames=new Map(state.projects.map(p=>[p.id,p.name]));
  const openJobs=state.jobs.filter(j=>liveStatus(j.status)||attentionJob(j));
  openJobs.sort((a,b)=>Number(attentionJob(b))-Number(attentionJob(a)));
  const projects=new Map(), workersByJob=new Map(),decisions=new Set();
  for(const worker of state.active)workersByJob.set(worker.job,(workersByJob.get(worker.job)||0)+1);
  for(const j of openJobs){
    if(j.decision==="채택 대기"){
      const batch=j.desk?.batch||j.thread;
      if(decisions.has(batch))continue;
      decisions.add(batch);
    }
    if(!projects.has(j.project))projects.set(j.project,[]);
    projects.get(j.project).push(j);
  }
  for(const [project,jobs] of projects){
    const count=jobs.reduce((n,j)=>n+(workersByJob.get(j.id)||0),0);
    const approvals=jobs.reduce((n,j)=>n+j.approvals,0);
    const group=box("operation-project",box("operation-project-head",el("strong","",projectNames.get(project)||"일반 대화"),
      el("small","","작업 중 "+count+"명 · 승인 대기 "+approvals+"건")));
    for(const j of jobs){
      const row=button("",()=>j.decision==="채택 대기"?chooseThread(j.thread):openJob(j.id),"operation-row");
      const waiting={queue:"배정 대기",retry:"재시도 대기",approval:"승인 대기",checking:"검사 중"};
      const label=attentionReason(j)||(needsEvidence(j)?"근거 확인 필요":j.workTransfer&&j.status==="awaiting"?"Work 답변 대기":j.approvals?j.approvals+"단계 승인 대기":waiting[j.dispatchState]||statuses[j.status]);
      row.append(el("span","jobnum","#"+num(j.number)),el("strong","operation-title",j.command),
        box("operation-progress",el("span","",label),el("small","",j.done+" / "+j.count+"단계 완료")),icon("arrow"));
      group.append(row);
    }
    board.append(group);
  }
  if(!openJobs.length)board.append(el("p","insetempty","현재 진행 중이거나 확인이 필요한 업무가 없습니다."));
  const records=box("card block",panelHead("세션별 업무 기록",el("span","smallcap",shown+"개 세션")));
  const completed=state.jobs.filter(j=>j.primary&&j.status==="done");
  if(completed.length)records.append(qualitySummary(completed));
  records.append(filters,list);
  screen.replaceChildren(board,records);
  updateDispatchCapacity();
}
let modalCleanup=null;
function releaseModal(){
  const cleanup=modalCleanup;modalCleanup=null;
  if(cleanup)Promise.resolve(cleanup()).catch(showError);
}
modal.addEventListener("close",()=>{if(!modal.open)releaseModal();});
function openModal(title,...nodes){
  releaseModal();
  const close=button("",()=>modal.close(),"iconbtn","close");close.setAttribute("aria-label","닫기");
  contents.replaceChildren(box("dialoghead",el("h2","",title),close),...nodes);
  if(!modal.open)modal.showModal();
}
modal.addEventListener("click",e=>{if(!maintenanceRunning&&e.target===modal){const r=modal.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)modal.close();}});
function field(text,input,hint){
  const f=el("label","field");f.append(el("span","",text),input);if(hint)f.append(el("small","",hint));return f;
}
function select(options,value){
  const n=el("select");for(const [v,title] of options){const o=el("option","",title);o.value=v;n.append(o);}n.value=value;return n;
}
function kv(k,v){return box("kv",el("span","",k),el("strong","",v));}

function measuredDuration(seconds){
  if(seconds==null)return "기록 없음";
  const minutes=Math.floor(seconds/60),rest=Number((seconds-minutes*60).toFixed(3));
  return (minutes?minutes+"분 ":"")+rest+"초";
}

const useLabels={unknown:"미확인",opened:"직접 열어 봄",edited:"수정 후 다시 열어 봄",failed:"사용 중 문제",na:"해당 없음"};
const checkLabels={unknown:"미확인",met:"충족",missing:"누락"};
const scopeLabels={unknown:"미분류",real:"실제 업무",sample:"시험용"};

function qualitySummary(completed){
  const real=completed.filter(j=>j.quality?.scope==="real");
  const originals=real.filter(j=>!j.quality.original);
  const reviewed=originals.filter(j=>j.firstReview);
  const passed=reviewed.filter(j=>j.firstReview==="pass").length;
  const samples=completed.filter(j=>j.quality?.scope==="sample").length;
  const timed=real.filter(j=>j.quality.minutes!=null);
  const sum=(rows,key)=>rows.reduce((n,j)=>n+(j.quality[key]||0),0);
  const rate=reviewed.length?passed+" / "+reviewed.length+"건 통과 ("+Math.round(100*passed/reviewed.length)+"%)":"미평가";
  return box("stack spaced",el("strong","","실제 업무 · 사용자 최초 검수 "+rate),
    el("p","fine","첫 결과 "+originals.length+"건 중 미평가 "+(originals.length-reviewed.length)+"건 · 연결한 수정본 "+(real.length-originals.length)+"건"),
    el("p","fine","첫 결과의 완료 조건 "+sum(originals,"criteria")+"개 중 확인 "+sum(originals,"checked")+"개 · 누락 "+sum(originals,"missing")+"개"),
    el("p","fine","직접 들인 시간 "+(timed.length?sum(timed,"minutes")+"분 ("+timed.length+"/"+real.length+"건 기록)":"기록 없음")+" · 수정 후 다시 연 결과 "+real.filter(j=>j.quality.use==="edited").length+"건"),
    el("p","fine","집계 제외 · 시험용 "+samples+"건 · 미분류 "+(completed.length-real.length-samples)+"건. 이전 검수 기록은 각 업무에 남아 있습니다."));
}

function inspectionForm(d){
  const config=d.flow?.delivery||{}, saved=d.inspection||{};
  const scope=select(Object.entries(scopeLabels),config.sample?"sample":saved.scope||"unknown");
  scope.disabled=!!config.sample;
  const roots=state.jobs.filter(j=>j.thread===d.thread&&j.number<d.number&&j.primary&&j.status==="done"&&!j.quality?.original);
  const original=select([["","독립된 첫 결과"],...roots.map(j=>[j.id,"#"+num(j.number)+" "+j.command.slice(0,46)])],saved.original||"");
  original.onchange=()=>{
    const parent=roots.find(j=>j.id===original.value);
    if(parent&&!scope.disabled)scope.value=parent.quality?.scope||"unknown";
  };
  const use=select(Object.entries(useLabels),saved.use||"unknown");
  const minutes=el("input");minutes.type="number";minutes.min="0";minutes.step="1";minutes.value=saved.minutes??"";
  minutes.placeholder="모르면 비워 두세요";
  const note=el("textarea");note.value=saved.note||"";
  const checks=(config.criteria||[]).map((label,i)=>select(Object.entries(checkLabels),saved.checks?.[i]||"unknown"));
  openModal("결과 확인 기록 · #"+num(d.number),
    box("formbody",field("이번 결과가 수정본이면 첫 업무를 선택하세요",original,"직접 연결한 후속 업무만 수정본으로 셉니다."),
      field("업무 구분",scope,"실제 업무로 분류한 첫 결과만 최초 검수율에 포함합니다."),
      ...checks.map((control,i)=>field(config.criteria[i],control)),
      field("실제로 사용해 본 결과",use),field("이번 업무에 직접 들인 시간(분)",minutes),
      field("누락 사항과 확인 근거",note,"이 기록은 모델에 보내지 않습니다. 최초 검수 판정은 따로 기록합니다.")),
    button("확인 기록 저장",async()=>{
      if(minutes.validity&&!minutes.validity.valid)throw Error("시간은 분 단위 정수로 입력해 주세요.");
      const inspection={scope:scope.value,original:original.value||null,checks:checks.map(c=>c.value),
                        use:use.value,minutes:minutes.value===""?null:Number(minutes.value),note:note.value};
      await rpc("recordReview",{id:d.id,inspection,previousVersion:d.inspectionVersion||0});
      modal.close();await sync(true);toast("결과 확인 기록을 저장했습니다.");
    },"primary spaced"));
}

function reviewPanel(d){
  const labels={pass:"통과",changes:"수정 필요"};
  const cfg=d.flow?.delivery||{}, saved=d.inspection||{}, original=saved.original||d.id;
  const jobs=state?.jobs||[], root=jobs.find(j=>j.id===original);
  const revisions=jobs.filter(j=>j.thread===d.thread&&j.quality?.original===original);
  const panel=box("card pad",el("h2","","결과 확인"),
    kv("업무 구분",scopeLabels[cfg.sample?"sample":saved.scope||"unknown"]),
    kv("실제 사용",useLabels[saved.use||"unknown"]),
    kv("직접 들인 시간",saved.minutes==null?"미기록":saved.minutes+"분"),
    kv("연결한 수정본",revisions.length+"건"));
  if(saved.original&&root)panel.append(button("첫 결과 #"+num(root.number)+" 보기",()=>openJob(root.id),"quiet"));
  for(const j of revisions)if(j.id!==d.id)panel.append(button("수정본 #"+num(j.number),()=>openJob(j.id),"quiet"));
  for(const [i,text] of (cfg.criteria||[]).entries())panel.append(kv(text,checkLabels[saved.checks?.[i]||"unknown"]));
  if(cfg.requiredFiles?.length)panel.append(el("p","fine spaced","필수 파일 · "+cfg.requiredFiles.join(", ")));
  for(const miss of d.missingDeliveries||[])panel.append(el("p","fine spaced","제출 중 누락으로 보완 요청 · "+miss.files.join(", ")));
  if(saved.note)panel.append(el("p","report",saved.note));
  panel.append(button("조건·누락·수정 기록",()=>inspectionForm(d),"secondary spaced"),
    el("h3","sectiontitle",saved.original?"수정본 검수 · 최초 집계 제외":"사용자 최초 검수"),
    kv("이 결과를 봤을 때",labels[d.firstReview]||"미평가"));
  const actions=box("actions spaced");
  async function record(verdict){
    await rpc("recordReview",{id:d.id,verdict,previous:d.firstReview||null});
    await sync(true);
  }
  for(const [value,label] of Object.entries(labels)){
    if(value!==d.firstReview)actions.append(button(label+"로 기록",()=>record(value),"secondary"));
  }
  if(d.firstReview)actions.append(button("기록 취소",()=>record(null),"quiet"));
  panel.append(actions,el("p","fine spaced","평가만 저장합니다. 수정할 내용은 대화에서 요청하세요."));
  return panel;
}

async function openSavedFile(id,path){
  const content=await rpc("file",{id,path});
  openModal(path,el("pre","codebody",content));
}
function milestonePanel(review){
  const states={pending:"검토 대기",running:"고정 사본 검토 중",received:"결과 수신",repair:"주 담당자 수정 중",
    blocked:"완료 보류",hold:"완료 전 수정 필요",changed:"사본 변경",unverified:"검토 미확인",noFiles:"검토할 소스 없음",cleared:"검토 범위 내 차단 없음"};
  const severity={Critical:"치명 · 즉시 중단",Major:"주요 · 완료 전 해결",Minor:"경미 · 추후 수정",Suggestion:"제안 · 선택 반영"};
  const status={running:"진행 중",checked:"검토 결과",insufficient:"근거 부족",failed:"검토 실패",
    interrupted:"앱 중단",cancelled:"중단",timeout:"시간 초과"};
  const panel=box("milestone-panel",el("strong","",(review.cross?"최종 소스 교차 검토 · ":"독립 소스 검토 · ")+(states[review.state]||review.state)));
  panel.append(el("p","fine",review.mode==="final"?"최종 저장 소스 전체 · 실행 결과는 별도 확인":"주요 단계의 지정 범위 · 실행 결과는 별도 확인"));
  if(review.note)panel.append(el("p","fine",review.note));
  if(review.outside?.length)panel.append(el("p","fine","검토 범위 밖 · "+review.outside.join(", ")));
  for(const r of [...review.rows].reverse()){
    const item=el("details");item.dataset.sid="milestone-"+r.id;
    const tag=r.superseded?"이전 기록":r.stale?"변경 전 사본":status[r.status]||r.status;
    const name=r.recheckOf?"현재 사본 재검토":r.milestone;
    const count=r.status==="checked"||r.findings.length?" · 지적 "+r.findings.length+"건":"";
    item.append(el("summary","",(r.reviewerLabel?r.reviewerLabel+" · ":"")+tag+" · "+name+count));
    if(r.recheckOf)item.append(el("p","fine","직전 사본 "+r.recheckOf.slice(0,12)+" · 최초 검토 주제 · "+r.milestone));
    item.append(el("p","fine","검토 파일 · "+r.paths.join(", ")));
    if(r.decision)item.append(el("p","fine",({stop:"치명 문제로 작성 중단",hold:"수정 전까지 완료 보류",allow:"이 사본의 검토 통과"})[r.decision]||r.decision));
    const digest=el("p","fine","사본 "+r.digest.slice(0,12)+" · "+(r.parallel?"병행":"제출 시 검토"));
    digest.title=r.digest;item.append(digest);
    if(r.summary)item.append(el("p","",r.summary));
    for(const f of r.findings){
      const issue=box("milestone-finding",el("strong","",severity[f.severity]+" · "+f.path),
        el("p","",f.evidence),el("p","","권고 · "+f.action));
      if(f.recordLoss==="demonstrated"){
        const original=f.reportedSeverity?" · 검토자 원판정 "+({Critical:"치명",Major:"주요",Minor:"경미",Suggestion:"제안"})[f.reportedSeverity]:"";
        issue.append(el("p","fine","검토자가 기존 기록의 손실 근거를 제시해 치명으로 처리했습니다"+original));
      }
      issue.dataset.severity=f.severity;item.append(issue);
    }
    item.append(el("p","fine",[r.model,r.effort,"호출 "+r.calls+"회","검토 "+measuredDuration(r.seconds),
      "제출 대기 "+measuredDuration(r.waitSeconds),r.usage?"토큰 입력 "+r.usage.input+" · 출력 "+r.usage.output:"사용량 미확인"].join(" · ")));
    panel.append(item);
  }
  return panel;
}
function executionPanel(d){
  const m=d.metrics;
  const labels={running:"작업 실행",checking:"저장 후 검사",queue:"배정 대기",retry:"재시도 대기",
    approval:"승인 대기",paused:"일시정지",blocked:"진행 차단",failed:"오류 후 중단",unknown:"확인 불가"};
  const card=box("card pad",el("h2","","실행 기록"));
  if(d.workTransfer){
    const w=d.workTransfer;
    card.append(kv("브레멘 모델 호출","0회"),kv("요청 준비",date(w.preparedAt)),
      kv("폴더 준비",w.openedAt?date(w.openedAt):"아직 열지 않음"),
      kv("답변 가져옴",w.receivedAt?date(w.receivedAt):"기록 없음"),
      el("p","fine","ChatGPT의 전송 시각, 실행 모델, 사용량과 품질은 브레멘에서 확인할 수 없습니다."));
    return card;
  }
  const live=["queued","running","awaiting"].includes(d.status);
  function duration(label,seconds,ticking=false){
    const row=kv(label,measuredDuration(seconds));
    if(live&&ticking)row.lastElementChild.replaceChildren(elapsedNode({seconds,since:m.sampledAt}));
    return row;
  }
  const working=["running","checking"].includes(m.currentState);
  if(live&&labels[m.currentState])card.append(el("p","fine spaced","현재 "+labels[m.currentState]));
  card.append(duration("실행 합계",m.executionSeconds,working),
    duration("대기 합계",m.waitingSeconds,m.currentState&&!working));
  if(m.secondsByState){
    const parts=el("details","spaced");parts.dataset.sid="execution-times";
    parts.append(el("summary","fine","시간 내역"));
    for(const [key,label] of Object.entries(labels)){
      if(key in m.secondsByState)parts.append(duration(label,m.secondsByState[key],key===m.currentState));
    }
    card.append(parts);
  }
  if(m.partial)card.append(el("p","notice spaced","앱 중단이나 시계 차이로 확인할 수 없는 구간은 실행·대기 합계에서 제외했습니다."+
    (m.unknownSeconds!=null?" 확인 불가 "+measuredDuration(m.unknownSeconds):"")));
  card.append(duration("접수 → 첫 호출",m.firstCallSeconds),duration("접수 → 첫 파일 저장",m.firstFileSeconds),
    duration("접수 → 첫 본문",m.firstContentSeconds),kv("모델 호출 시도",m.modelCalls+"회"),
    kv("단계 재실행",m.retries+"회"),kv("재작업 배정",m.reworks+"회"),kv("사용자 조작",m.userActions+"회"));
  if(m.changeRequests!=null)card.append(kv("승인 단계 수정 요청",m.changeRequests+"회"));
  if(m.savedChanges)card.append(kv("저장한 초안 변경",m.savedChanges+"개"));
  if(m.timeouts?.length){
    const history=el("details","spaced");history.dataset.sid="execution-timeouts";
    history.append(el("summary","fine","응답 시간 초과 "+m.timeouts.length+"회 · 중단 내역"));
    for(const t of m.timeouts){
      history.append(el("p","fine spaced",date(t.at)+" · "+t.attempt+"번째 실행 · "+t.message));
      if(t.elapsedSeconds!=null)history.append(duration("호출 경과",t.elapsedSeconds),
        duration("본문·저장 진행 없음",t.idleSeconds),duration("외부 도구·승인 대기 등",t.toolSeconds),
        kv("받은 본문",t.outputChars+"자"));
      history.append(kv("중단 때 남은 변경",t.savedChanges+"개"));
    }
    card.append(history);
  }
  if(m.milestoneReview)card.append(milestonePanel(m.milestoneReview));
  if(m.supportMode==="auto"){
    const states={running:"진행 중",ready:"제안 도착",discarded:"제외",cancelled:"중단",timeout:"시간 초과",interrupted:"앱 중단",failed:"실패"};
    card.append(kv("지원 작업",d.supportUnavailable||((m.supportTasks||[]).length+"건")));
    if(m.supportDeclined)card.append(kv("지원 시작 거절",m.supportDeclined+"회 · "+m.supportLastDecline));
    for(const t of m.supportTasks||[]){
      const row=el("details","spaced");row.dataset.sid="support-"+t.id;
      row.append(el("summary","fine",t.scope+" · "+(states[t.status]||t.status)+(t.collectedAt?" · 주 담당자 수신":t.status==="ready"?" · 미수신":"")));
      for(const [label,value] of [["분리 이유",t.benefit],["연결 방식",t.interface],["수락 기준",t.acceptance],
          ["전달 파일",t.readFiles.join(", ")||"없음"],["제안 허용 파일",t.proposeFiles.join(", ")||"없음"],
          ["호출",t.calls+"회"],["토큰",t.usage?"입력 "+t.usage.input+" · 출력 "+t.usage.output:"미확인"]])row.append(kv(label,value));
      row.append(duration("지원 소요",t.seconds),duration("결과 대기",t.waitSeconds));
      for(const choice of t.adopted||[])row.append(el("p","fine","주 담당자가 초안에 채택 · "+choice.path+" · "+choice.reason));
      for(const [path,state] of Object.entries(t.comparison||{})){
        row.append(kv("제출본 · "+path,({same:"제안과 내용 일치",different:"제안과 내용 다름",missing:"제출본에 없음"})[state]));
      }
      if(t.collectedAt&&!t.adopted?.length)row.append(el("p","fine","새 파일 채택 기록 없음 · 직접 반영 여부는 별도 확인"));
      if(t.reason)row.append(el("p","fine",t.reason));
      card.append(row);
    }
  }
  if(m.calls?.length){
    const calls=el("details","spaced");calls.dataset.sid="execution-calls";
    calls.append(el("summary","fine","호출별 모델과 원문 대조"));
    for(const call of m.calls){
      const purpose={task:"업무",reviewContext:"이전 자료 확인",debateDecision:"독립 채택",debateProposal:"독립 제안",debateChallenge:"독립 평가",support:"지원",milestoneReview:"독립 검토",recovery:"반복 오류 분석",search:"자료 조사",other:"기타"}[call.purpose];
      const match=call.purpose==="milestoneReview"?"고정 사본":call.purpose==="support"?"분리한 요청":call.originalMatch==null?"대조 기록 없음":call.originalMatch?"요청 원문 일치":"요청 문구 다름";
      calls.append(el("p","fine spaced",[measuredDuration(call.seconds),purpose,call.model,call.effort,match].filter(Boolean).join(" · ")));
    }
    card.append(calls);
  }
  if(m.firstChecks){
    const counts={pass:"통과",fail:"실패",runner_error:"실행 오류",skipped:"생략"};
    const first=Object.entries(m.firstChecks).map(([k,n])=>(counts[k]||k)+" "+n).join(" · ");
    card.append(kv("첫 파일 검사",first),kv("파일 검사 횟수",m.checkRuns+"회"));
  }
  return card;
}
function htmlPreviewButton(job,file){
  const preview=()=>rpc("previewJobHTML",{id:job.id,stage:file.stage,path:file.path});
  if(window.bremenWindows&&!file.service)return button("HTML 저장 · "+file.path,preview,"turn-link","download");
  if(!file.service)return button((file.stage?"HTML 초안 열기 · ":"HTML 열기 · ")+file.path,preview,"turn-link","file");
  return button((file.stage?"초안 실행 안내 · ":"서버 연결 필요 · ")+file.path,()=>{
    const body=box("formbody",
      el("p","","이 화면에는 서버 요청이 있습니다. HTML 파일만 열면 로그인이나 저장이 동작하지 않을 수 있습니다."),
      el("p","","전체 ZIP을 풀고 project 폴더의 안내와 코드를 확인하세요. 앱을 시작한 뒤 실행 창에 표시되는 주소를 여세요."));
    if(!window.bremenWindows&&file.service.commands.length)body.append(el("p","","Mac 실행 파일 후보 · "+file.service.commands.join(", ")));
    else if(!file.service.guides.length)body.append(el("p","notice","실행 안내를 찾지 못했습니다. 이 대화에서 시작 방법을 요청하세요."));
    body.append(el("p","","연결이 끊기면 실행 창을 확인하고 다시 접속하세요. 저장이나 발송을 반복하기 전에 기존 이력을 확인하세요."),
      el("p","","다시 연결한 뒤 입력이 남았는지, 저장 결과와 경고가 맞는지, 이력이 중복되지 않았는지 확인하세요."),
      el("small","fine","저장된 소스에서 찾은 안내입니다. 실제 시작과 재연결 여부는 별도로 확인하세요."));
    const actions=box("actions");
    if(job.status==="done"&&!file.stage){
      actions.append(button("전체 ZIP 저장",async()=>{
        if(await rpc("saveArtifact",{id:job.id,number:num(job.number)}))toast("ZIP 파일을 저장했습니다.");
      },"primary","download"));
      for(const path of file.service.guides)actions.append(button("사용 안내 · "+path,()=>openSavedFile(job.id,path)));
    }else body.append(el("small","fine","작업이 완료되면 전체 ZIP을 저장할 수 있습니다."));
    actions.append(button(window.bremenWindows?"HTML 파일만 저장":"화면만 미리보기",()=>{modal.close();return preview();}));
    openModal("로컬 앱 실행 방법",body,actions);
  },"turn-link","file");
}
function desktopSaveButton(job,style){
  return button("실행 앱 저장",async()=>{
    if(await rpc("saveArtifact",{id:job.id,number:num(job.number),desktopApp:true}))
      toast("압축을 모두 푼 뒤 앱을 여세요. 신뢰하는 코드만 실행하세요.");
  },style,"download");
}
async function loadDetail(){
  const id=jobId, ticket=++detailStamp, d=await rpc("detail",{id});
  if(page!=="detail"||id!==jobId||ticket!==detailStamp)return;
  const expanded=new Set(Array.from(screen.querySelectorAll("details[open]")).map(x=>x.dataset.sid));
  headerSub();$("#pageSub").textContent="업무 #"+num(d.number)+" · "+date(d.created);
  const act=box("actions");
  if(!d.archived&&d.needsTestPackages)act.append(testPackagesButton(d));
  if(!d.archived&&d.integrationDraft)act.append(savedDraftCheckButton(d),button("검증 중인 소스 ZIP 저장",()=>rpc("saveArtifact",{id:d.id,number:num(d.number)}),"secondary","download"));
  if(["queued","running"].includes(d.status))act.append(button("일시정지",()=>control(d,"pause")));
  if(!d.archived&&["paused","failed","blocked"].includes(d.status))act.append(button(d.stages.some(s=>s.retryTests)?"저장된 초안으로 테스트 재실행":"업무 재개",()=>resumeForm(d)));
  if(!d.archived&&!d.workTransfer&&!["done","cancelled"].includes(d.status))act.append(button("업무 종료",()=>confirmCancel(d),"danger"));
  if(d.status==="done"){
    if(d.desktopApp)act.append(desktopSaveButton(d,"primary"));
    if(!d.archived||d.files?.length||d.artifacts?.length)act.append(button(d.desktopApp?"소스와 기록 저장":"산출물 저장",async()=>{if(await rpc("saveArtifact",{id:d.id,number:num(d.number)}))toast("ZIP 파일을 저장했습니다.");},"secondary","download"));
    if(!d.archived)act.append(button("대화에서 계속",()=>followUp(d)));
  }
  const main=box("card pad",box("row between wrap",d.workTransfer&&d.status==="awaiting"?el("span","state awaiting","Work 답변 대기"):jobStatus(d),act),el("h2","sectiontitle",d.command));
  if(!d.archived&&d.workTransfer)main.append(workHandoff(d));
  for(const request of (state.mcpApprovals||[]).filter(p=>!d.archived&&p.job===id))main.append(mcpApprovalButton(request));
  for(const f of d.htmlPreviews||[])main.append(htmlPreviewButton(d,f));
  if(d.clock)main.append(elapsedNode(d.clock,"명령 접수 후 "));
  if(d.screenReview)main.append(screenReviewLink(d.id,d.screenReview));
  if(d.handoffName)main.append(button((window.bremenWindows?"인계 기록 저장 · ":"개발 인계 기록 · ")+d.handoffName,()=>rpc("previewArtifact",{id:d.id,name:d.handoffName}),"turn-link","file"));
  if(d.error)main.append(el("div","notice spaced",d.error));
  if(d.archived){
    main.append(el("p","fine","보관 기록 · 읽기 전용"));
    if(d.savedSources?.length)main.append(el("p","fine","당시 확인한 자료 · "+d.savedSources.join(" · ")));
    if(d.watch?.notes)main.append(el("p","report",d.watch.notes));
    for(const url of d.savedLinks||[])main.append(el("p","fine",url));
  }
  if(d.savedReferences){
    const {notes,urls}=d.savedReferences;
    if(notes||urls.length)main.append(el("h3","sectiontitle","보관한 참고 자료"));
    if(notes)main.append(el("p","report",notes));
    for(const url of urls)main.append(el("p","fine",url));
  }
  if(d.decision)main.append(el("p","fine","답변 비교 · "+d.decision));
  if(d.route&&!d.archived)main.append(el("h4","sectiontitle","담당 지정 근거"),el("p","report",d.route.rationale));
  if(d.result)main.append(el("h3","sectiontitle","최종 결과"),messageBody(d.result,d.id,d.evidence,(d.files||[]).map(f=>f.path)));
  const sources=sourcePanel(d.id,d.evidence);if(sources)main.append(sources);
  if(d.sourceDocs?.length){
    main.append(el("h3","sectiontitle","공식 자료 수집 결과"));
    for(const doc of d.sourceDocs)main.append(el("p","fine",doc.url+" · "+({unavailable:"수집 실패",unchanged:"이전과 동일",changed:"변경됨",first:"최초 확인"}[doc.change]||"확인")+" · "+doc.checked+(doc.error?" · "+doc.error:"")));
  }
  const pathCard=box("card pad",el("h2","","승인된 파일"));
  if(d.artifacts?.length)pathCard.append(artifactCards(d));
  if(!d.files.length&&!d.artifacts?.length)pathCard.append(el("p","fine spaced","현재 저장된 파일이 없습니다."));
  for(const f of d.files){
    const b=button("",()=>openSavedFile(d.id,f.path),"filebtn");
    b.append(icon("file"),el("span","",f.path),el("small","",Math.ceil(f.bytes/1024)+" KB"));pathCard.append(b);
  }
  const routeCard=box("card pad",el("h2","",d.archived?"처리 이력":d.flow?.primary?"단계별 진행":"그룹별 진행"));
  const done=d.stages.filter(s=>s.state==="done").length;
  const prog=el("progress");prog.max=d.stages.length;prog.value=done;
  routeCard.append(el("p","fine spaced",done+" / "+d.stages.length+"단계 완료"),box("progress",prog));
  const stageById=new Map(d.stages.map(s=>[s.id,s]));
  for(const s of d.stages){
    const unmet=s.deps.filter(id=>stageById.get(id)?.state!=="done");
    let label=s.state;
    if(!d.workTransfer&&s.state==="waiting"&&["running","queued","awaiting"].includes(d.status)){
      label=unmet.length?"dependency":s.notBefore>Date.now()/1000?"waiting":"ready";
    }else if(s.state==="running"&&s.phase==="reviewer")label="reviewer";
    if(s.roleError)label="blocked";
    const dt=el("details","stage");dt.dataset.sid=s.id;dt.open=expanded.has(s.id);
    const su=el("summary");su.append(el("b","",s.title),el("small","fine",levels[s.tier]),status(label));if(s.clock)su.append(elapsedNode(s.clock,"실행 "));dt.append(su);
    if(s.roleError){dt.append(el("p","notice spaced",s.roleError));if(["running","queued","blocked","failed","awaiting"].includes(d.status))dt.append(retryRoleButton(d.id,s.id));}
    if(s.state==="approval"&&["running","queued","awaiting"].includes(d.status)){
      dt.open=true;dt.append(approvalPanel(d,s));
    }
    if(s.deps.length)dt.append(el("p","fine spaced","선행 작업 · "+s.deps.map(id=>stageById.get(id)?.title||id).join(", ")));
    if(s.specialty)dt.append(el("p","fine","담당 역할 · "+s.specialty));
    dt.append(el("div","fine spaced",s.brief),el("div","fine",d.workTransfer?"ChatGPT Work · 사용자 전송":s.executionLabel||"배정 모델 "+d.models[s.tier]));
    if(s.paths.length)dt.append(el("div","fine","담당 파일 "+s.paths.join(", ")));
    if(s.validation)dt.append(el("div","fine",({local:d.flow?.primary?"응답 형식 확인":"자동 검사 통과",peer:"독립 검토 완료",owner:"사용자 직접 확인"})[s.validation]));
    if(s.feedback)dt.append(el("p","notice spaced",s.feedback));
    if(s.draft.report)dt.append(el("p","report spaced",s.draft.report));
    if(s.draft.contract)dt.append(el("strong","","공유 인터페이스 계약"),el("p","report",s.draft.contract));
    if(s.roleError)dt.append(el("p","notice spaced",s.roleError));
    for(const h of s.history){
      dt.append(el("p","fine spaced",clock(h.at)+" · "+h.agent+" · "+role(h.phase)+(h.verdict==="revise"?" · 수정 요청":"")+" · "+h.text));
      if(h.usage && (h.usage.input || h.usage.output)){
        const u=h.usage, counts=["입력 "+u.input.toLocaleString(),"출력 "+u.output.toLocaleString()];
        if(u.cached!=null)counts.push("입력 중 캐시 읽기 "+u.cached.toLocaleString());
        if(u.cacheWrite!=null)counts.push("입력 중 캐시 쓰기 "+u.cacheWrite.toLocaleString());
        dt.append(el("p","fine",counts.join(" · ")+" 토큰"));
      }
      if(h.modelEvidence){
        const m=h.modelEvidence;
        dt.append(el("small","fine",h.model+" 배정 근거 · 같은 업무 "+m.samples+"회 · 승인율 "+Math.round(m.success*100)+
          "% · 응답 중앙값 "+m.seconds.toFixed(1)+"초"+(m.usd==null?" · 비용 미확인":" · 호출당 $"+Number(m.usd.toPrecision(3)))));
      }
    }
    if(s.unreportedTimeouts)dt.append(el("p","fine","시간 초과로 토큰 수치 미수신 · "+s.unreportedTimeouts+"회"));
    if(s.quotaChecks?.length){
      const readings=el("details","spaced");
      readings.append(el("summary","fine","호출 직전 계정 잔여율 · "+s.quotaChecks.length+"회"),
        el("p","fine","같은 계정에서 동시에 실행한 다른 업무의 사용량도 반영됩니다."));
      for(const q of s.quotaChecks)readings.append(el("p","fine",clock(q.at)+" · "+q.profile+" · "+q.period+" 잔여 "+q.remaining.toLocaleString()+"%"+(q.resets?" · "+date(q.resets)+" 갱신":"")));
      dt.append(readings);
    }
    for(const c of s.check||[])dt.append(box("checkrow",el("b","",c.status==="pass"?"통과":c.status==="runner_error"?"실행기 오류":c.status==="fail"?"실패":"생략"),el("span","",c.path+" · "+c.check+" "+c.detail)));
    routeCard.append(dt);
  }
  const accounts=d.devAccounts?[...new Set([...Object.values(d.devAccounts),...Object.values(d.quotaHandoffs||{}).map(r=>r.to)])].map(id=>state.profiles.find(p=>p.id===id)?.label||id).join(" · "):d.profileLabel||d.provider;
  const info=box("card pad",el("h2","","리소스"),kv("실행 계정",accounts),
                kv("전체 난도",levels[d.tier]),kv("입력 / 출력 토큰",d.usage.input.toLocaleString()+" / "+d.usage.output.toLocaleString()));
  info.append(el("p","fine","집계는 모델이 반환한 토큰 기준입니다. 응답 없이 종료된 호출의 사용량은 확인할 수 없습니다."));
  if(d.metrics){
    const m=d.metrics;
    if(m.executionSeconds==null){
      if(m.modelCalls!=null)info.append(kv("모델 생성 요청",m.modelCalls+"회"));
      if(m.firstContentSeconds!=null)info.append(kv("첫 본문 수신",m.firstContentSeconds+"초"));
      info.append(kv("사용자 개입",m.userActions+"회"),kv("재작업 배정",m.reworks+"회"));
      if(m.partial)info.append(el("p","fine spaced","예기치 않게 종료되어 실행 시간 일부를 확인할 수 없습니다."));
    }
    info.append(kv("최대 동시 실행",m.peak+"명"),kv("실행 시간 중 병렬 구간",m.parallelPercent==null?"측정 대기":m.parallelPercent+"%"));
  }
  for(const s of d.skills||[])if(s.groups.length)info.append(kv(s.name,s.groups.map(g=>state.groups[g][0]).join(", ")));
  if(d.parent)info.append(button("이전 업무 보기",()=>openJob(d.parent),"quiet spaced","back"));
  const logs=d.events.slice().reverse().map(e=>({...e,job:d.id,number:d.number}));
  const side=box("stack");
  if(d.metrics?.executionSeconds!=null){
    const panel=executionPanel(d);
    for(const section of panel.querySelectorAll("details"))section.open=expanded.has(section.dataset.sid);
    side.append(panel);
    if(!d.archived&&d.status==="done")side.append(reviewPanel(d));
  }
  side.append(routeCard,info);
  screen.replaceChildren(box("toolbar actions",button("업무 기록",()=>goto("jobs"),"quiet","back"),...(d.archived?[]:[button("대화 보기",()=>chooseThread(d.thread),"quiet","chat")])),
      box("detailgrid",box("stack",main,pathCard),side),
      box("card block",panelHead("활동 이력"),logList(logs.slice(0,40))));
}
function approvalPanel(job,stage){
  const approval=stage.approval;
  const request={id:job.id,stage:stage.id,approval:approval.id};
  const panel=box("approval-panel",el("strong","",approval.reason));
  if(stage.draft.answer||stage.draft.rationale||stage.draft.summary)
    panel.append(el("p","report",stage.draft.answer||stage.draft.rationale||stage.draft.summary));
  const stages=stage.assignment?.stages||[];
  const titles=new Map(stages.map(task=>[task.id,task.title]));
  for(const task of stages){
    const deps=task.deps.filter(id=>id!=="dispatch").map(id=>titles.get(id)||id);
    panel.append(el("p","fine",task.title+" · "+(task.specialty||state.groups[task.group][0])+
      (deps.length?" · 선행 "+deps.join(", "):"")+" · "+task.brief));
  }
  for(const f of stage.proposedFiles||[]){
    panel.append(button((f.operation==="delete"?"삭제 · ":"작성 · ")+f.path,async()=>{
      const body=await rpc("approvalFile",{...request,path:f.path});
      openModal(f.path,el("pre","codebody",body));
    },"quiet","file"));
  }
  for(const name of stage.proposedArtifacts||[]){
    panel.append(button((window.bremenWindows?"저장 · ":"")+name,()=>rpc("previewApprovalArtifact",{...request,name}),"quiet","file"));
  }
  async function decide(action,note=""){
    await rpc("control",{...request,action,note});await sync(true);
  }
  const revise=button("수정 요청",()=>{
    const note=el("textarea");note.rows=3;
    openModal("수정 요청",field("수정할 내용",note),box("actions",button("취소",()=>modal.close()),
      button("작성자에게 전달",async()=>{await decide("requestChanges",note.value);modal.close();},"primary")));
  });
  panel.append(box("actions",button(approval.kind==="systemEnvironment"?(approval.environment.formula?"시스템 설치 승인":"직접 적용 완료 · 재검사"):approval.kind==="retryAssignment"?"배정 재시도":approval.kind==="retryRepair"?"추가 복구 승인":"이 단계 승인",()=>decide("approve"),"primary"),revise));
  return panel;
}
async function control(d,action,note=""){await rpc("control",{id:d.id,action,note});await sync(true);}
function savedDraftCheckButton(job, style="secondary"){
  return button("저장본만 검사",async()=>{
    const body=box("formbody",el("p","","저장된 소스의 구문과 프로젝트 테스트를 확인하고 있습니다."));
    openModal("저장본 검사 · #"+num(job.number),body,box("actions",button("닫기",()=>modal.close())));
    try{
      const result=await rpc("checkSavedDraft",{id:job.id});
      const rows=result.checks, failed=rows.filter(row=>["fail","runner_error"].includes(row.status));
      const skipped=rows.filter(row=>row.status==="skipped");
      body.replaceChildren(el("p","",`저장 파일 ${result.fileCount}개 · 검사 통과 ${rows.filter(row=>row.status==="pass").length}건 · 실패 ${failed.length}건 · 미실행 ${skipped.length}건`));
      for(const row of rows.filter(row=>row.check==="프로젝트 테스트"||row.status!=="pass")){
        body.append(el("strong","",row.path+" · "+row.check));
        const lines=(row.detail||"").trim().split("\n");
        body.append(el("p","",lines[lines.length-1]));
        if(lines.length>1){
          const log=el("details"), output=el("pre","console-output",row.detail);
          log.append(el("summary","","검사 로그"),output);
          body.append(log);
        }
      }
    }catch(error){body.replaceChildren(el("p","notice",error.message||String(error)));}
  },style,"review");
}
function testPackagesButton(job){
  return button("테스트 환경 준비",async()=>{
    const packages=await rpc("testPackageList",{id:job.id});
    const message=el("p","","공식 PyPI에서 아래 패키지를 이 업무의 가상환경에 설치합니다. 설치가 끝나면 저장된 초안으로 테스트를 재개합니다.");
    const install=button("설치 후 재개",async()=>{
      message.textContent="패키지를 설치하고 있습니다.";
      try{
        const resumed=await rpc("installTestPackages",{id:job.id,packages});
        modal.close();toast(resumed?"설치를 마치고 저장된 테스트를 재개했습니다.":"설치를 마쳤습니다. 현재 업무 상태를 확인해 주세요.");await sync(true);
      }catch(err){message.textContent="설치 결과를 확인하고 다시 시도할 수 있습니다.";throw err;}
    },"primary");
    openModal("테스트 환경 준비 · #"+num(job.number),box("formbody",message,el("pre","",packages.join("\n"))),box("actions",button("닫기",()=>modal.close()),install));
  },"secondary");
}
function confirmCancel(d){
  openModal("업무 종료",el("p","","진행 중인 호출을 중단합니다. 지금까지의 이력은 업무 기록에서 확인할 수 있습니다."),
    box("actions",button("돌아가기",()=>modal.close()),button("종료",async()=>{await control(d,"cancel");modal.close();},"primary")));
}
function resumeForm(d){
  const note=el("textarea");note.rows=3;
  const uncertain=d.unconfirmedTools?.length;
  const label=uncertain?"외부에서 확인한 실행 결과 (필수)":"추가 지시 (선택)";
  const hint=uncertain?d.unconfirmedTools.join(", ")+"의 처리 여부를 확인해 주세요. 같은 도구에 같은 내용은 다시 보내지 않습니다.":"보완할 내용이 있으면 작성자에게 함께 전달합니다.";
  openModal("업무 재개",field(label,note,hint),
    box("actions",button("취소",()=>modal.close()),button("재개",async()=>{
      if(uncertain&&!note.value.trim()){toast("확인한 결과를 적어 주세요.");note.focus();return;}
      await control(d,"resume",note.value);modal.close();
    },"primary")));
}
function confirmMaintenance(action){
  const reset=action==="workspace";
  const title=reset?"브레멘 초기화":"대화 전체 삭제";
  const fields=box("formbody",el("p","",reset?
    "모든 대화와 산출물, 프로젝트, 직무, 등록한 스킬, 기본 스킬 수정본, 계정 프로필과 연결 설정을 삭제하고 처음 설정 화면으로 돌아갑니다.":
    "휴지통과 보관 기록을 포함한 모든 대화, 업무 기록, 첨부 파일과 산출물을 영구 삭제합니다. 프로젝트 자료, 직무, 스킬과 설정은 유지됩니다."),
    el("p","fine","진행 중인 업무와 내장 터미널이 종료되고, 예약된 백업 복원은 취소됩니다. 세션에만 저장한 인증 값은 다시 입력해야 합니다. 내보낸 파일과 백업은 유지됩니다."));
  const phrase=el("input");
  if(reset){
    phrase.autocomplete="off";
    fields.append(field("확인하려면 ‘초기화’를 입력해 주세요",phrase));
  }
  const cancel=button("취소",()=>modal.close());
  const confirm=button(title,async()=>{
    const prevent=event=>event.preventDefault();
    const close=contents.querySelector(".dialoghead").querySelector("button");
    maintenanceRunning=true;
    close.disabled=cancel.disabled=true;phrase.disabled=true;
    modal.addEventListener("cancel",prevent);
    const status=el("p","fine","데이터를 정리하는 중입니다…");status.setAttribute("role","status");fields.append(status);
    try{
      await rpc("officeMaintenance",{action,confirmation:reset?phrase.value:"대화 전체 삭제"});
      try{
        if(reset)localStorage.clear();
        sessionStorage.setItem("bremen.maintenance.notice",reset?"브레멘을 초기화했습니다.":"모든 대화를 삭제했습니다.");
      }catch{}
      window.location.reload();
    }finally{
      maintenanceRunning=false;status.remove();close.disabled=cancel.disabled=phrase.disabled=false;modal.removeEventListener("cancel",prevent);
    }
  },"danger");
  if(reset){
    confirm.disabled=true;
    phrase.addEventListener("input",()=>{confirm.disabled=phrase.value!=="초기화";});
  }
  openModal(title,fields,box("actions",cancel,confirm));
  (reset?phrase:cancel).focus();
}

function dataManagementPanel(){
  const row=(label,description,action)=>box("maintenance-row",el("p","fine",description),button(label,()=>confirmMaintenance(action),"danger"));
  return box("maintenance-list",row("대화 전체 삭제","모든 대화와 해당 업무 기록을 영구 삭제합니다.","conversations"),
    row("브레멘 초기화","프로젝트, 직무, 스킬, 계정 연결을 포함한 모든 설정과 자료를 지웁니다.","workspace"));
}

function updateWorkerCapacity(){
  const line=$("#workerCapacity");
  if(!line)return;
  const peak=state.lastDevelopmentPeak;
  line.textContent="실행 중 "+state.active.length+"개 · 현재 한도 "+state.capacity+"개"+
    (state.capacity<state.settings.limit?" ("+state.reason+")":"")+
    (peak?" · 최근 개발 #"+peak.number+" 최대 동시 "+peak.peak+"명":"");
}

let settingsDraft={accountTasks:{},taskAccounts:{}},settingsCatalogStamp="";
let settingsSection="defaults";
const settingsSections=[["defaults","업무 기본값"],["personal","맞춤 지침"],["accounts","계정 연결"],["connections","외부 연결"],["storage","자료 관리"]];
function settingsCatalogKey(){
  return JSON.stringify([state.settings,state.profiles.map(p=>[p.id,p.label,p.catalog,p.workDefaults,p.health?.executionReady]),state.loginProfiles.map(p=>[p.id,p.label])]);
}

function selectSettings(key){
  if(!settingsSections.some(([id])=>id===key))return;
  settingsSection=key;
  for(const [id] of settingsSections){
    const tab=$("#settings-"+id),panel=$("#panel-"+id);
    tab?.setAttribute("aria-pressed",String(id===key));
    if(panel)panel.hidden=id!==key;
  }
  screen.scrollTop=0;
}

function openSettings(key){
  settingsSection=key;
  goto("settings");
}

function settingsRow(title,description,actions){
  return box("preference-row",box("preference-copy",el("strong","",title),el("p","fine",description)),actions);
}

function storageSettings(){
  const backup=button("백업 저장",async()=>{if(await rpc("backupOrganization"))toast("설정과 업무 기록을 백업했습니다.");},"secondary","download");
  const restore=button("복원",async()=>{if(await rpc("restoreOrganization"))toast("브레멘을 종료한 뒤 다시 열면 선택한 백업으로 복원합니다.");},"secondary");
  const danger=el("details","remove-data");
  danger.append(el("summary","","삭제 및 초기화"),dataManagementPanel());
  return box("preference-list",settingsRow("백업과 복원","설정, 프로젝트, 대화와 업무 기록을 보관합니다. 복원은 다음 실행 때 적용됩니다.",box("actions",backup,restore)),...(window.bremenWindows?[]:[danger]));
}

function connectionSettings(){
  return box("preference-list",
    settingsRow("데이터 연결","드라이브, 데이터베이스, 분석 서비스에서 자료를 가져옵니다.",button("연결 관리",()=>dataHome(false),"secondary","folder")),
    settingsRow("외부 도구 (MCP)","사용할 도구와 실행 권한을 관리합니다.",button("도구 관리",()=>mcpHome(),"secondary","layer")));
}

function generalProfile(accounts,id){
  return accounts.find(x=>x.id===(id==="chatgpt"?"codex":id));
}

function taskRoutingEditor(accounts,defaultAccount,draft){
  const root=box("task-routing"),general=accounts;
  const saved=(task,slot)=>draft.taskAccounts[task]?.[slot]??state.settings.taskAccounts?.[task]?.[slot]??"";
  const edit=(task,slot,value)=>{(draft.taskAccounts[task]??={})[slot]=value;};
  const header=()=>box("task-columns routing-head",...["업무","계정","모델","추론 강도"].map(v=>el("span","",v)));
  function rowFor(work,title,control,profile){
    const model=box("routing-cell"),effort=box("routing-cell");
    const row=box("task-columns task-route",el("strong","routing-label",title),control,model,effort);
    const draw=()=>{
      const p=profile();
      if(!p){model.replaceChildren(el("span","fine","계정을 연결해 주세요."));effort.replaceChildren();return;}
      const controls=workModelInputs(p,work,title,(draft.accountTasks[p.id]??={}));
      model.replaceChildren(field("모델",controls[0]));
      effort.replaceChildren(field("추론 강도",controls[1]));
    };
    control.querySelector("select")?.addEventListener("change",draw);
    draw();return row;
  }
  root.append(header());
  for(const [work,title] of workSettings){
    const raw=saved(work,"primary"),stored=generalProfile(accounts,raw);
    const automatic=state.settings.routing?.automatic?.[work]||defaultAccount;
    const autoLabel=generalProfile(accounts,automatic)?.label;
    const choice=select([["",autoLabel?"자동 · "+autoLabel:"자동"],...general.map(p=>[p.id,accountLabel(p)])],stored?.id||"");
    if(raw&&!stored){
      const opt=el("option","","기존 계정 · 사용 불가");opt.value=raw;opt.disabled=true;choice.append(opt);choice.value=raw;
    }
    choice.setAttribute("aria-label",title+" 실행 계정");
    choice.addEventListener("change",()=>edit(work,"primary",choice.value));
    root.append(rowFor(work,title,field("계정",choice),()=>generalProfile(accounts,choice.value||automatic)));
  }
  return root;
}

// Partner is a preference, never permission to start another model.
function defaultsSettings(){
  const localOnly=state.organization?.active&&state.organization.privacy==="local";
  const cur=state.settings,draft=settingsDraft,accounts=availableAccounts().filter(p=>!lockedService(p)&&(!localOnly||p.kind==="ollama"));
  const raw=draft.provider||cur.provider,base=generalProfile(accounts,raw);
  const options=accounts.map(p=>[p.id,accountLabel(p)]);
  if(!base)options.unshift([raw,"기존 계정 · 사용 불가"]);
  const prov=select(options,base?.id||raw);prov.setAttribute("aria-label","기본 계정");
  const cap=select(Array.from({length:8},(_,i)=>[String(i+1),(i+1)+"개"]),String(draft.limit||cur.limit));
  cap.setAttribute("aria-label","동시 작업 한도");
  const editor=box("work-editor-host");
  const draw=()=>editor.replaceChildren(taskRoutingEditor(accounts,draft.provider||cur.provider,draft));
  prov.addEventListener("change",()=>{draft.provider=prov.value;draw();});
  cap.addEventListener("change",()=>{draft.limit=Number(cap.value);});
  draw();
  const capacity=el("span","fine worker-capacity");capacity.id="workerCapacity";
  const save=button("변경 저장",async()=>{
    const accountTasks=Object.fromEntries(Object.entries(draft.accountTasks).filter(([,rows])=>Object.keys(rows).length));
    await rpc("configure",{provider:draft.provider||cur.provider,limit:Number(cap.value),accountTasks,taskAccounts:draft.taskAccounts});
    settingsDraft={accountTasks:{},taskAccounts:{}};
    await sync(true);toast("업무 기본값을 저장했습니다.");
  },"primary");
  return box("hq-settings",
    box("defaults-line",field("같은 서비스에서 우선할 계정",prov),field("동시 작업 한도",cap),capacity),
    el("p","fine",localOnly?"이 기기의 모델만 사용할 수 있습니다.":"자동 선택은 연결된 계정 중 대화·기획·토론은 GPT, 개발·자료 제작은 Claude를 우선합니다. 같은 업무를 이어갈 때는 기존 담당을 유지합니다."),editor,box("settings-save",save));
}

let personalDraft=null;
function personalSettings(){
  const saved=state.settings.personalInstructions||{enabled:false,text:""};
  const draft=personalDraft||{...saved};
  const input=el("textarea");input.id="personalText";input.rows=5;input.value=draft.text;
  input.placeholder="답변에 반영할 선호 사항을 입력하세요.";
  const toggle=el("input");toggle.type="checkbox";toggle.id="personalEnabled";toggle.checked=draft.enabled;
  const label=el("label","personal-toggle");label.append(toggle,document.createTextNode("새 요청에 적용"));
  const hint=el("span","fine");hint.setAttribute("role","status");
  const save=button("변경 저장",async()=>{
    const value={enabled:toggle.checked&&!!input.value.trim(),text:input.value.trim()?input.value:""};
    input.disabled=toggle.disabled=true;
    try{
      await rpc("personalInstructions",value);
      personalDraft=null;state.settings.personalInstructions=value;
      await sync(true);
      toast(value.enabled?"다음 요청부터 맞춤 지침을 적용합니다.":value.text?"지침을 보관하고 적용을 껐습니다.":"맞춤 지침을 비웠습니다.");
    }finally{input.disabled=false;refresh();}
  },"primary");
  save.id="savePersonal";
  function refresh(){
    const has=!!input.value.trim();
    toggle.disabled=!has;
    if(!has)toggle.checked=false;
    const changed=toggle.checked!==saved.enabled||(has?input.value:"")!==saved.text;
    save.disabled=!changed;
    hint.textContent=changed?"저장하지 않은 변경이 있습니다.":!has?"저장된 지침이 없습니다.":toggle.checked?"적용 중":"적용을 껐습니다.";
  }
  input.oninput=()=>{
    if(!draft.text.trim()&&input.value.trim())toggle.checked=true;
    refresh();draft.text=input.value;draft.enabled=toggle.checked;personalDraft=draft;
  };
  toggle.onchange=()=>{draft.enabled=toggle.checked;personalDraft=draft;refresh();};
  refresh();
  return box("personal-settings",
    field("개인 맞춤 지침",input,"비워 두면 모델이 답변 방식을 정합니다. 이번 요청에서 따로 지정한 내용이 우선합니다."),
    label,el("p","fine","개인 대화의 담당 모델과 답변 비교에 참여하는 각 모델에 전달되며 실행 기록에 남습니다. 토론 상대와 별도 검색에는 직접 보내지 않습니다."),
    box("settings-save",hint,save));
}

function renderSettings(){
  settingsCatalogStamp=settingsCatalogKey();
  const previous=screen.querySelector(".settings-page")?screen.scrollTop:0;
  const nav=el("nav","settings-nav");nav.setAttribute("aria-label","운영 설정 항목");
  const root=box("settings settings-page",nav);
  const factories={defaults:defaultsSettings,personal:personalSettings,accounts:profilesPanel,connections:connectionSettings,storage:storageSettings};
  for(const [id,title] of settingsSections){
    const tab=button(title,()=>selectSettings(id),"settings-tab");
    tab.id="settings-"+id;tab.setAttribute("aria-controls","panel-"+id);
    const panel=el("section","settings-panel");
    panel.id="panel-"+id;panel.setAttribute("aria-labelledby",tab.id);panel.append(factories[id]());
    nav.append(tab);root.append(panel);
  }
  screen.replaceChildren(root);
  selectSettings(settingsSection);
  updateWorkerCapacity();
  screen.scrollTop=previous;
}
