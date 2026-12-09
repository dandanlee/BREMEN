"use strict";
// Keep both workspaces mounted. Switching to the floor must not recreate a draft,
// clear selected attachments, detach a terminal or change the active conversation.
(()=>{
  const floor=$("#officePanel"),desk=$("#screen"),shell=$(".shell");
  const tabs=[$("#deskTab"),$("#officeTab")];
  window.workspaceView=office=>{
    floor.hidden=!office;desk.hidden=office;shell.classList.toggle("in-office",office);
    tabs.forEach((tab,i)=>tab.setAttribute("aria-pressed",String(i===Number(office))));
    window.fitWorkspace?.();
    if(office&&state)renderDock();
    if(!office)renderStatus();
  };
  tabs[0].onclick=()=>{
    if(page!=="chat"||officeMode!=="chat"){officeMode="chat";goto("chat");}
    else window.workspaceView(false);
  };
  tabs[1].onclick=()=>window.workspaceView(true);
  $(".spaces").addEventListener("keydown",e=>{
    if(!["ArrowLeft","ArrowRight","Home","End"].includes(e.key))return;
    const tab=tabs[Number(e.key==="ArrowRight"||e.key==="End")];
    e.preventDefault();tab.focus();tab.click();
  });
})();

function waitingOn(j){
  if(attentionReason(j))return attentionReason(j);
  if(j.approvals||state.mcpApprovals?.some(a=>a.job===j.id))return "승인 필요";
  if(j.retryAt)return date(j.retryAt)+" 재시도 예정";
  if(j.workTransfer&&j.status==="awaiting")return "Work 답변 대기";
  if(j.status==="done"&&j.searchNotice)return "근거 확인 필요";
  return ({queue:"배정 대기",retry:"재시도 대기",approval:"승인 대기",checking:"검사 중"})[j.dispatchState]||statuses[j.status]||j.status;
}
function outstanding(){
  const batches=new Set();
  return state.jobs.filter(j=>{
    if(j.archived)return false;
    if(j.decision==="채택 대기"){
      const key=j.desk?.batch||j.thread;
      if(batches.has(key))return false;
      batches.add(key);
    }
    return attentionJob(j)||["running","queued","waiting"].includes(j.status)||state.mcpApprovals?.some(a=>a.job===j.id);
  });
}
function refreshStudio(){
  if(!state)return;
  $("#deskTab").setAttribute("aria-pressed",String($("#officePanel").hidden&&page==="chat"&&officeMode==="chat"));
  const count=outstanding().length;
  const toggle=$("#statusToggle");
  if(toggle.dataset.count!==String(count)){
    toggle.dataset.count=String(count);
    toggle.replaceChildren(icon("layer"),document.createTextNode("업무 현황"+(count?" "+count:"")));
  }
  renderStatus();
}
function statusSection(title,...items){
  const section=el("section","status-section");
  section.append(el("h3","",title),...items);return section;
}
function statusFiles(t){
  const files=statusSection("결과물");
  for(const f of t.htmlPreviews||[])files.append(htmlPreviewButton(t,f));
  for(const f of t.artifacts||[]){
    files.append(button((window.bremenWindows?"저장 · ":"")+f.name,()=>rpc("previewArtifact",{id:t.id,name:f.name}),"status-file","file"));
  }
  if(t.filePaths?.length){
    const list=el("details");list.append(el("summary","","작업 파일 "+t.filePaths.length+"개"));
    for(const path of t.filePaths)list.append(button(path,()=>openSavedFile(t.id,path),"status-file","file"));
    files.append(list);
  }
  if(t.status==="done"&&(t.fileCount||t.artifacts?.length)){
    if(!t.fileCount&&t.artifacts?.length===1){
      if(!window.bremenWindows)files.append(button("파일 저장",()=>rpc("saveOneArtifact",{id:t.id,name:t.artifacts[0].name}),"secondary","download"));
    }else files.append(button("전체 저장",()=>rpc("saveArtifact",{id:t.id,number:num(t.number)}),"secondary","download"));
  }
  if(files.children.length===1)files.append(el("p","fine",t.status==="done"?"답변은 대화에서 볼 수 있습니다.":"아직 등록된 파일이 없습니다."));
  return files;
}
function renderStatus(){
  if(!state||$("#statusPanel").hidden)return;
  const body=$("#statusBody"),turns=page==="chat"&&officeMode==="chat"&&chatThread?chatData?.turns||[]:[];
  const pending=outstanding(),id=page==="detail"?jobId:chatThread;
  const byId=new Map(state.jobs.map(j=>[j.id,j]));
  const signature=JSON.stringify([page,officeMode,id,state.reason,turns.map(t=>{
    const j=byId.get(t.id);
    return [t.id,t.status,t.error,t.flow?.chosen,t.flow?.useAll,t.appliedRecommendations,t.appliedSkills,t.testSummary,t.screenReview,t.milestoneReview?.state,
      t.supportCount,t.supportUnavailable,t.filePaths,t.artifacts,t.htmlPreviews,j?.firstReview,j?.quality,j?.dispatchState];
  }),pending.map(j=>[j.id,j.command,waitingOn(j)])]);
  if(body.signature===signature)return;
  const previous=body.scope===id?body.scrollTop:0;
  const keep=body.scope===id&&body.querySelector("select")?.value;
  const opened=body.querySelector("details")?.open;
  const nodes=[];
  if(turns.length){
    const latest=turns[turns.length-1];
    const chosen=turns.find(row=>row.flow?.comparison&&row.flow.chosen&&row.flow.batch===latest.flow?.batch);
    const selected=body.latest===latest.id&&body.chosen===chosen?.id&&turns.find(row=>row.id===keep)||chosen||latest;
    body.latest=latest.id;body.chosen=chosen?.id;
    const picker=select([...turns].reverse().map(t=>[t.id,"#"+num(t.number)+"  "+(t.flow?.comparison?(t.profileLabel||familyName(t.family))+" · ":"")+t.command.slice(0,48)]),selected.id);
    picker.setAttribute("aria-label","결과를 볼 요청");
    picker.onchange=()=>{body.signature=null;renderStatus();body.querySelector("select")?.focus();};
    const t=selected,j=state.jobs.find(row=>row.id===t.id)||t;
    const current=statusSection("이 대화",picker,kv("진행 상태",waitingOn(j)));
    if(j.dispatchState==="queue"&&state.reason)current.append(el("p","fine",state.reason));
    if(t.error)current.append(el("p","status-error",t.error));
    if(t.supportCount!=null)current.append(el("p","fine",t.supportUnavailable||"지원 요청 "+t.supportCount+"건"));
    current.append(button("업무 상세 열기",()=>openJob(t.id),"quiet","arrow"));
    const check=statusSection("검증과 사용 기록");
    if(t.testSummary)check.append(kv("자동 검사",t.testSummary));
    if(t.screenReview)check.append(screenReviewLink(t.id,t.screenReview));
    else check.append(kv("화면 비교","기록 없음"));
    if(t.milestoneReview)check.append(button("독립 검토 기록 보기",()=>openJob(t.id),"quiet","review"));
    if(j.primary){
      check.append(kv("첫 검수",({pass:"통과",changes:"수정 필요"})[j.firstReview]||"미평가"),
        kv("직접 사용",useLabels[j.quality?.use]||"미확인"));
      if(j.quality?.criteria)check.append(kv("완료 조건",j.quality.checked+" / "+j.quality.criteria+" 확인 · "+j.quality.missing+" 누락"));
      if(t.status==="done")check.append(button("사용 결과 기록",async()=>inspectionForm(await rpc("detail",{id:t.id})),"secondary"));
    }
    const names=[...new Set([...(t.appliedRecommendations||[]),...(t.appliedSkills||[])])];
    const files=statusFiles(t);
    if(keep===t.id&&opened&&files.querySelector("details"))files.querySelector("details").open=true;
    nodes.push(current,files,check);
    if(names.length)nodes.push(statusSection("적용한 스킬",el("p","fine",names.join(" · "))));
  }else if(page==="chat"&&officeMode==="chat"){
    nodes.push(statusSection("이 대화",el("p","fine",chatThread?"대화 내용을 불러오는 중입니다.":"요청을 보내면 이곳에서 결과물과 검증 기록을 확인할 수 있습니다.")));
  }
  const queue=statusSection("전체 진행 및 대기"+(pending.length?" "+pending.length:""));
  if(!pending.length)queue.append(el("p","fine","진행 중이거나 확인을 기다리는 업무가 없습니다."));
  for(const j of pending){
    const item=button("",()=>j.decision==="채택 대기"?chooseThread(j.thread):openJob(j.id),"queue-link");
    item.append(el("small","","#"+num(j.number)+" · "+waitingOn(j)),el("span","",j.command));
    queue.append(item);
  }
  if(page!=="jobs")queue.append(button("전체 업무 기록",()=>goto("jobs"),"quiet","list"));
  nodes.push(queue);
  body.replaceChildren(...nodes);body.signature=signature;body.scope=id;body.scrollTop=previous;
}
