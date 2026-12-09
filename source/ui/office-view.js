"use strict";

// Render scheduler facts, without simulated progress or moving staff.
const officeSeenEvents=new Set(),officeEventAnimations=new Set();
let officeEventsInitialized=false;
function officeNewEvents(events,now=Date.now()/1000){
  const fresh=new Set();
  for(const event of events){
    if(officeEventsInitialized&&!officeSeenEvents.has(event.id)&&now-event.at>=0&&now-event.at<3)officeEventAnimations.add(event.id);
    officeSeenEvents.add(event.id);
    if(officeEventAnimations.has(event.id)&&now-event.at>=0&&now-event.at<3)fresh.add(event.id);
    else officeEventAnimations.delete(event.id);
  }
  officeEventsInitialized=true;
  if(officeSeenEvents.size>500){const keep=new Set(events.map(e=>e.id));for(const id of officeSeenEvents)if(!keep.has(id))officeSeenEvents.delete(id);}
  return fresh;
}

function workProgress(job,workers=[],compact=false){
  const root=box("work-progress"+(compact?" compact":""));
  root.setAttribute("aria-label","업무 #"+num(job.number)+" 진행 상황");
  const heading=box("work-progress-heading",el("span","work-number","#"+num(job.number)),status(job.status));
  if(compact&&job.clock)heading.append(elapsedNode(job.clock,"명령 접수 후 "));
  if(!compact)heading.append(button("상세 보기",()=>openJob(job.id),"quiet"));
  root.append(heading);
  if(compact)root.append(button(job.command,()=>openJob(job.id),"work-title"));
  const people=box("work-people");
  for(const a of workers){
    const text=box("work-person-copy",el("strong","",a.agent),el("small","",a.progress||(a.activity||"작성")+" 중"));
    if((job.primary||job.developmentTeam?.length) && a.since){
      const watch=el("small","worker-watch");watch.dataset.lastActivity=String(a.lastActivityAt||a.since);
      updateWorkerWatch(watch);text.append(watch);
    }
    const avatar=el("span","person-avatar",a.agent.slice(0,1));avatar.setAttribute("aria-hidden","true");
    people.append(box("work-person",avatar,text));
  }
  if(!workers.length){
    let message=job.workTransfer&&job.status==="awaiting"?"ChatGPT Work 답변을 기다리고 있습니다.":job.status==="awaiting"?"승인 내용을 확인하면 다음 단계로 이어집니다.":statuses[job.status];
    if(job.status==="done"&&job.searchNotice)message="근거 확인 필요";
    if(["queued","running"].includes(job.status))message="실행 순서를 기다리고 있습니다.";
    if(job.retryAt)message=clock(job.retryAt)+" 이후 다시 시도합니다.";
    people.append(el("p","fine",message));
  }
  root.append(people);
  const steps=job.steps||[];
  if(steps.length){
    const progress=el("ol","work-steps");progress.setAttribute("aria-label","실제 업무 단계");
    for(const [i,s] of steps.entries()){
      const waiting=s.state==="waiting"&&s.deps?.some(id=>steps.find(v=>v.id===id)?.state!=="done");
      const label=s.state==="running"?(s.phase==="reviewer"?"검토 중":"진행 중"):s.state==="done"?"완료":s.state==="blocked"?"중단":s.state==="approval"?"승인 대기":waiting?"선행 작업 대기":"대기";
      const step=el("li","work-step "+s.state);step.title=s.title+" · "+label;
      step.append(el("span","step-marker",s.state==="done"?"✓":i+1),box("step-copy",el("span","",s.title),el("small","",label)));
      if(s.clock)step.querySelector(".step-copy").append(elapsedNode(s.clock,"실행 "));
      if(s.state==="running"||s.state==="approval")step.setAttribute("aria-current","step");
      progress.append(step);
    }
    if(compact){
      const details=el("details","work-step-details");details.dataset.officeDetails="steps-"+job.id;
      const current=steps.filter(s=>s.state==="running"||s.state==="approval").map(s=>s.title).join(" · ");
      details.append(el("summary","",job.done+" / "+job.count+"단계 완료"+(current?" · "+current:"")),progress);root.append(details);
    }else root.append(progress,el("small","step-total",job.done+" / "+job.count+"단계 완료"));
  }
  return root;
}

function officeMeetingFor(worker,collaboration){
  return (collaboration.occupants.meeting||[]).find(m=>m.job===worker.job&&
    (m.memberId&&worker.memberId?m.memberId===worker.memberId:m.who===worker.agent)&&(!worker.stage||!m.stage||m.stage===worker.stage));
}

function officeApprovals(){
  const jobs=state.jobs.filter(j=>j.approvals>0),connections=state.mcpApprovals||[];
  const count=jobs.reduce((total,j)=>total+j.approvals,0)+connections.length;
  if(!count)return null;
  const details=el("details","office-approvals");details.dataset.officeDetails="approvals";details.open=true;
  details.append(el("summary","","내 승인 대기 "+count+"건"));
  for(const j of jobs){
    const stages=(j.steps||[]).filter(s=>s.state==="approval").map(s=>s.title).join(" · ");
    const item=button("",()=>openJob(j.id),"office-approval-item");
    item.append(el("strong","","#"+num(j.number)+" "+j.command),el("small","",stages||"승인 요청 보기"));
    details.append(item);
  }
  for(const request of connections)details.append(mcpApprovalButton(request));
  return details;
}

function officeActivityPanel(view,collaboration,selected="all"){
  const panel=box("office-work",box("office-section-title",el("h3","","진행 업무")));
  const rows=box("office-task-list");
  const workers=view.active.map(a=>{
    const room=officeMeetingFor(a,collaboration)?"meeting":a.group;
    return {...a,room};
  }).filter(a=>!pinnedRoom||selected==="all"||a.room===selected);
  for(const a of workers){
    const job=state.jobs.find(j=>j.id===a.job);
    const row=button("",()=>openJob(a.job),"office-task-row");
    row.dataset.officeFocus="task-"+a.job+"-"+(a.memberId||a.agent);
    row.append(el("span","office-task-place",officeRoomName(view,collaboration,a.room)),
      box("office-task-copy",el("strong","",a.agent+(a.phase==="reviewer"?" · 검토 중":"")),el("span","",a.progress||job?.command||a.activity||"업무 진행 중")));
    if(a.room==="meeting"){
      const meeting=officeMeetingFor(a,collaboration);
      if(meeting.inputs?.length)row.lastChild.append(el("small","",meeting.inputs.map(p=>p.who+" · "+p.title).join(" / ")));
    }
    rows.append(row);
  }
  if(!workers.length)rows.append(el("p","office-empty",pinnedRoom&&selected!=="all"?"이 공간에서 진행 중인 업무가 없습니다.":"현재 진행 중인 업무가 없습니다."));
  panel.append(rows);return panel;
}

function officeRoomName(view,collaboration,id){return view.groups[id]?.[0]||collaboration.rooms[id]||"담당 그룹";}

function officeRoomGrid(view,selected,desks,collaboration,fresh=new Set()){
  const board=box("office-map"),scene=box("pixel-office"),canvas=el("canvas","office-canvas"),layout=officeFloorLayout(view,desks,collaboration);
  const located=officeFloorPeople(layout,view,collaboration);
  const kind=view.roomKind||(view.people?"orgRooms":"rooms");
  scene.style.aspectRatio=layout.width+" / "+layout.height;
  scene.setAttribute("aria-label","사무실 · 공간을 선택해 진행 중인 업무 확인");canvas.setAttribute("aria-hidden","true");scene.append(canvas);
  for(const room of layout.rooms){
    const wrapper=box("spatial-room-wrap"+(room.kind==="shared"?" common-space":" department-space"));wrapper.dataset.room=room.id;
    Object.assign(wrapper.style,{left:room.x/layout.width*100+"%",top:room.y/layout.height*100+"%",width:room.w/layout.width*100+"%",height:room.h/layout.height*100+"%"});
    const people=layout.people.filter(p=>p.home===room.id),present=located.filter(p=>p.location===room.id);
    const label=room.name+(room.kind==="shared"?" · "+(present.length?present.map(p=>p.name+" · "+(p.working?"업무 중":"대기")).join(", "):"공용 공간"):
      " · "+people.length+"명 · 업무 중 "+room.working+"명 · "+people.map(p=>p.name+(located.find(q=>q.id===p.id)?.worker?.phase==="reviewer"?" · 검토 중":"")).join(", "));
    const open=button("",()=>{pinnedRoom=room.id;renderDock();},"spatial-room");open.dataset.officeFocus="room-"+room.id;
    open.setAttribute("aria-label",label);open.setAttribute("aria-pressed",String(selected===room.id));open.title=label;
    const arrived=collaboration.recent.find(e=>e.dest===room.id&&fresh.has(e.id));
    if(arrived){open.classList.add("spatial-arrival");open.style.animationDelay="-"+Math.max(0,Date.now()/1000-arrived.at)+"s";}
    wrapper.append(open);
    if(kind==="workRooms"){
      for(const person of people.filter(p=>p.job)){
        const job=person.job,files=person.role?[]:job.desk.files;
        const seat=button("",()=>{
          if(files.length===1)return rpc("previewArtifact",{id:job.id,name:files[0]});
          if(!files.length)return openJob(job.id);
          const list=box("formbody");
          for(const name of files)list.append(button((window.bremenWindows?"저장 · ":"")+name,()=>rpc("previewArtifact",{id:job.id,name}),"secondary","file"));
          openModal(person.name+" · 산출물",list,button("업무 보기",()=>{modal.close();openJob(job.id);},"quiet"));
        },"spatial-seat");
        seat.title=(person.role?familyName(person.family)+" · ":"")+person.name+" · "+person.status+" · #"+num(job.number)+(files.length?(window.bremenWindows?" · 산출물 저장":" · 산출물 열기"):" · 업무 보기");
        seat.setAttribute("aria-label",seat.title);seat.dataset.officeFocus="seat-"+person.id;
        Object.assign(seat.style,{left:(person.x-room.x-27)/room.w*100+"%",top:(person.y-room.y-14)/room.h*100+"%",width:54/room.w*100+"%",height:59/room.h*100+"%"});
        wrapper.append(seat);
      }
    }
    if(dockEditing&&room.kind==="department"&&dockOrder(kind).includes(room.id)){
      const grip=button("",()=>{},"spatial-grip","move");grip.setAttribute("aria-label",room.name+" 위치 이동");grip.title="드래그 또는 방향키로 이동";
      movableDockItem(wrapper,grip,kind,room.id);wrapper.append(grip);
    }
    scene.append(wrapper);
  }
  const legend=box("office-map-legend",el("span","","책상 · 담당자"),el("span","working-key","말풍선 · 업무 중"),el("span","",""));
  board.append(scene,legend);
  paintOfficeFloor(canvas,layout,view,collaboration,fresh);return board;
}
