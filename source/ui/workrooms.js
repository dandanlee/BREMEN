"use strict";

function teamStateName(state){
  return ({waiting:"대기",running:"진행 중",done:"완료",blocked:"중단",approval:"승인 대기",retrying:"재시도 대기",reviewer:"개발 관제 검토"})[state]||state;
}

function workroomTask(job, worker){
  const desk=job.desk, stage=worker?.title||"";
  if(desk.action==="legacy")return stage||"업무 수행";
  if(desk.jointReview)return stage||"최종 기획안 상호 검토";
  if(desk.action==="cross")return familyName(desk.peer)+" 초안 검토";
  if(desk.action==="merge")return "두 안 통합";
  if(desk.action==="codeReview")return "동일 버전 코드 리뷰";
  if(worker?.activity==="웹 자료 검색")return "웹 자료 검색";
  if(worker?.phase==="reviewer")return stage+" 검토";
  if(desk.room==="development"){
    if(worker?.localTests)return "통합 테스트";
    if(desk.sourceRoom==="ideas"&&(!worker||worker.stage==="code"))return "채택된 기획 구현";
    return stage||"코드 구현";
  }
  if(desk.room==="document")return stage||"자료 제작";
  return desk.room==="ideas"?"기획":"대화";
}

function workroomFloor(state,thread){
  const rooms=state.workRooms, groups={},people={},teamLabels={},byGroup={},active=[];
  const jobs=state.jobs.filter(j=>j.desk&&rooms[j.desk.room]);
  const batches=new Set(),latest=new Set();
  for(const j of jobs){
    if(["running","queued","awaiting"].includes(j.status))batches.add(j.desk.batch);
    if(thread===j.thread&&!latest.has(j.desk.room)){
      latest.add(j.desk.room);batches.add(j.desk.batch);
    }
  }
  const accounts=new Map(state.profiles.map(p=>[p.id,p.kind]));
  const workers=new Map();
  for(const worker of state.active){
    if(!workers.has(worker.job))workers.set(worker.job,[]);
    workers.get(worker.job).push(worker);
  }
  const local=state.organization?.active&&state.organization.privacy==="local";
  for(const [id,name] of Object.entries(rooms)){
    groups[id]=[name];teamLabels[id]={name,division:chatModes[id].name};people[id]=[];
    const counts=new Map();
    function seat(family,job=null,worker=null,role=null){
      const count=counts.get(family)||0;
      counts.set(family,count+1);
      const key=role?id+"-"+job.id+"-"+role.role:id+"-"+family+(count?"-"+job.id+"-"+(worker?.stage||count):"");
      const task=role?role.reason:job?workroomTask(job,worker):"";
      const status=job?.workTransfer&&job.status==="awaiting"?"Work 답변 대기":role?teamStateName(role.state):worker?task+" 중":job?(job.status==="running"?"다음 단계 대기":statuses[job.status]||job.status):"대기";
      const person={id:key,role,name:role?role.role:worker?.agent==="개발 관제"?"개발 관제":worker?.localTests?"로컬 검사":familyName(family),family,task,status,job,worker};
      if(role){
        const short={"UX/UI 디자이너":"UX/UI","프론트엔드 엔지니어":"프론트","백엔드 엔지니어":"백엔드"};
        person.deskLabel=familyName(family)+" · "+(short[role.role]||role.role);
      }
      people[id].push(person);
      if(worker)active.push({...worker,group:id,memberId:key,agent:person.name,
        phase:role?.role==="독립 리뷰어"||["cross","codeReview"].includes(job.desk.action)?"reviewer":worker.phase});
    }
    for(const j of jobs.filter(j=>j.desk.room===id&&batches.has(j.desk.batch))){
      const live=workers.get(j.id)||[];
      if(j.developmentTeam?.length){
        const used=new Set();
        for(const role of j.developmentTeam){
          const w=live.find(w=>w.stage===role.id&&w.agent!=="개발 관제");
          if(w)used.add(w);
          seat(role.family,j,w,role);
        }
        for(const w of live.filter(w=>!used.has(w)))seat(accounts.get(w.profileId)||j.desk.family,j,w);
      }else if(live.length)for(const w of live)seat(accounts.get(w.profileId)||j.desk.family,j,w);
      else seat(j.desk.family,j);
    }
    // An idle room represents its single default account. Additional desks
    // are shown only when the conversation actually includes those participants.
    if(!people[id].length){
      const key=id==="question"?"web":id;
      const account=local?"ollama":state.settings.taskAccounts?.[key]?.primary||state.settings.routing?.automatic?.[key]||state.settings.provider;
      const kind=accounts.get(account)||account, family=kind==="chatgpt"?"codex":kind;
      seat(family);
      people[id][0].deskLabel=familyName(family);
    }
    const priority={codex:0,claude:1};
    people[id].sort((a,b)=>(priority[a.family]??2)-(priority[b.family]??2)||a.name.localeCompare(b.name));
    byGroup[id]={working:people[id].filter(p=>p.worker).length,total:people[id].length};
  }
  return {groups,people,teamLabels,active,staff:{byGroup},roomKind:"workRooms"};
}

function workroomPanel(view,selected){
  const roomIds=selected==="all"?dockOrder("workRooms"):[selected];
  const panel=box("office-work");
  for(const room of roomIds){
    panel.append(el("h3","",view.groups[room][0]));
    for(const seat of view.people[room]){
      const {job,worker}=seat;
      const row=box("work-seat"),head=box("work-seat-head",el("strong","",seat.name),el("span",worker?"working":"",seat.status));
      row.append(head);
      if(!job)row.append(el("small","","새 업무의 기본 담당"));
      if(job){
        const details=seat.role?[familyName(seat.family),worker?.model].filter(Boolean):
          [worker?.model||job.desk.model,worker?.workRole||worker?.agent||job.desk.role||job.desk.expert].filter(Boolean);
        if(seat.role){
          if(seat.role.clock)row.append(elapsedNode(seat.role.clock,"실행 "));
          if(seat.role.reason)row.append(el("small","team-reason",seat.role.reason));
          if(seat.role.retry)row.append(retryRoleButton(job.id,seat.role.id));
        }
        const title=button("#"+num(job.number)+" "+job.command,()=>openJob(job.id),"work-seat-job");
        title.dataset.officeFocus="job-"+seat.id;
        row.append(title);
        if(!seat.role&&!worker&&seat.task)details.push(seat.task);
        if(job.desk.sourceNumber&&job.desk.sourceRoom&&job.desk.sourceRoom!==room)details.push(view.groups[job.desk.sourceRoom][0]+" #"+num(job.desk.sourceNumber)+"에서 인계");
        if(details.length)row.append(el("small","",details.join(" · ")));
        if(!seat.role||seat===view.people[room].find(p=>p.job===job))for(const name of job.desk.files){
          const link=button(name,()=>rpc("previewArtifact",{id:job.id,name}),"turn-link seat-file","file");
          link.dataset.officeFocus="file-"+job.id+"-"+name;row.append(link);
        }
      }
      panel.append(row);
    }
  }
  return panel;
}
