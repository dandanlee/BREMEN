"use strict";

const expandedProjects=new Set();
const currentProject=()=>state?.projects.find(p=>p.id===chatProject);
const groupLabel=id=>id==="auto"?"본사 자동 배정":state.groups[id][0];
let threadMenu=null;

function closeThreadMenu(restoreFocus=true){
  if(!threadMenu)return;
  const {node,trigger,id}=threadMenu;threadMenu=null;node.remove();trigger.setAttribute("aria-expanded","false");
  renderThreadList();
  if(restoreFocus)[...document.querySelectorAll(".thread-more")].find(n=>n.dataset.thread===id)?.focus();
}
document.addEventListener("click",e=>{if(threadMenu&&!threadMenu.node.contains(e.target)&&!threadMenu.trigger.contains(e.target))closeThreadMenu(false);});
window.addEventListener("resize",()=>closeThreadMenu());

async function changeThread(t,action,title){
  await rpc("threadManage",{thread:t.id,action,title});
  await sync(true);
}

function openThreadMenu(t,trigger,project=false){
  if(threadMenu?.id===t.id){closeThreadMenu();return;}
  closeThreadMenu(false);
  const menu=box("thread-menu");menu.setAttribute("role","menu");menu.setAttribute("aria-label",t.title+(project?" 프로젝트 메뉴":" 대화 메뉴"));
  const options=project?[["프로젝트 설정","edit",()=>projectForm(t.id)],["삭제","trash",()=>deleteProjectForm(t)]]:[
    [t.pinned?"고정 해제":"상단에 고정","pin",async()=>{await changeThread(t,t.pinned?"unpin":"pin");toast(t.pinned?"고정을 해제했습니다.":"대화를 고정했습니다.");}],
    ["이름 변경","edit",()=>renameThreadForm(t)],
    ["프로젝트 이동","move",()=>moveThreadForm(t)],
    ["삭제","trash",()=>deleteThreadForm(t)]
  ];
  for(const [label,symbol,run] of options){
    const item=button(label,async()=>{closeThreadMenu();await run();},"thread-menu-item"+(symbol==="trash"?" danger-item":""),symbol);
    item.setAttribute("role","menuitem");item.tabIndex=-1;menu.append(item);
  }
  menu.addEventListener("keydown",e=>{
    const items=[...menu.querySelectorAll("button")],i=items.indexOf(document.activeElement);
    if(["ArrowDown","ArrowUp","Home","End"].includes(e.key)){
      e.preventDefault();const next=e.key==="Home"?0:e.key==="End"?items.length-1:(i+(e.key==="ArrowDown"?1:-1)+items.length)%items.length;items[next].focus();
    }else if(e.key==="Escape"){e.preventDefault();closeThreadMenu();}
    else if(e.key==="Tab")closeThreadMenu();
  });
  document.body.append(menu);threadMenu={node:menu,trigger,id:t.id};trigger.setAttribute("aria-expanded","true");
  const r=trigger.getBoundingClientRect(),m=menu.getBoundingClientRect();
  menu.style.left=Math.max(8,Math.min(r.left,window.innerWidth-m.width-8))+"px";
  menu.style.top=Math.max(8,Math.min(r.bottom+5,window.innerHeight-m.height-8))+"px";
  menu.querySelector("button").focus();
}

function renameThreadForm(t){
  const input=el("input");input.value=t.title;input.maxLength=100;
  const save=button("저장",async()=>{await changeThread(t,"rename",input.value);modal.close();toast("대화 이름을 변경했습니다.");},"primary");
  input.addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.isComposing){e.preventDefault();save.click();}});
  openModal("대화 이름 변경",field("대화 이름",input),box("actions",button("취소",()=>modal.close()),save));input.focus();input.select();
}

function deleteThreadForm(t){
  const remove=button("대화 삭제",async()=>{
    await rpc("threadManage",{thread:t.id,action:"delete"});
    modal.close();chatDrafts.delete(t.id);
    const selected=chatThread===t.id||(page==="detail"&&state.jobs.find(j=>j.id===jobId)?.thread===t.id);
    if(selected)chooseThread(null,null,"",t.project);
    await sync(true);
    toast("대화를 휴지통으로 옮겼습니다.",{label:"되돌리기",run:async()=>{await changeThread(t,"restore");chooseThread(t.id);}});
  },"danger");
  openModal("이 대화를 삭제할까요?",el("p","dialog-subject",t.title),
    el("p","fine","대화와 산출물은 휴지통에서 복원할 수 있습니다. 진행 중인 업무는 종료되며 복원해도 자동으로 재개되지 않습니다."),
    box("actions",button("취소",()=>modal.close()),remove));
}

function deleteProjectForm(p){
  openModal("프로젝트를 삭제할까요?",el("p","dialog-subject",p.name),
    el("p","fine","프로젝트 설정과 참고 자료는 휴지통으로 이동합니다. 대화와 산출물은 일반 대화에 남고 진행 중인 업무는 계속됩니다."),
    box("actions",button("취소",()=>modal.close()),button("프로젝트 삭제",async()=>{
      await rpc("projectManage",{id:p.id,action:"delete"});modal.close();expandedProjects.delete(p.id);
      if(chatProject===p.id)chatProject=null;
      await sync(true);toast("프로젝트를 휴지통으로 옮겼습니다.");
    },"danger")));
}

function threadTrash(){
  const list=box("thread-trash");
  for(const p of state.deletedProjects||[]){
    list.append(box("trash-row",box("grow",el("strong","",p.name),el("small","fine","프로젝트 · 복원해도 대화는 일반 대화에 유지됩니다.")),
      button("복원",async()=>{await rpc("projectManage",{id:p.id,action:"restore"});await sync(true);threadTrash();toast("프로젝트를 복원했습니다.");},"secondary","refresh")));
  }
  for(const t of state.deletedThreads||[]){
    list.append(box("trash-row",box("grow",el("strong","",t.title),el("small","fine",date(t.deletedAt)+" 삭제")),
      button("복원",async()=>{await changeThread(t,"restore");threadTrash();toast("대화를 복원했습니다. 종료한 업무는 자동으로 시작하지 않습니다.");},"secondary","refresh")));
  }
  if(!list.children.length)list.append(el("p","fine","휴지통이 비어 있습니다."));
  openModal("휴지통",list);
}

function labelledIcon(label,fn,symbol,cls){
  const b=button("",fn,cls,symbol);b.title=label;b.setAttribute("aria-label",label);return b;
}

function threadRow(t){
  const selected=page==="chat" && t.id===chatThread;
  const open=button("",()=>chooseThread(t.id),"thread-btn");
  open.title=t.title;open.setAttribute("aria-label",t.title);
  if(selected)open.setAttribute("aria-current","page");
  open.append(icon(t.pinned?"pin":"chat"),el("span","thread-name",t.title));
  if(liveStatus(t.status))open.append(el("i","dot live"));
  const move=labelledIcon("대화 메뉴 · "+t.title,()=>openThreadMenu(t,move),"more","thread-more");
  move.dataset.thread=t.id;move.setAttribute("aria-haspopup","menu");move.setAttribute("aria-expanded","false");
  return box("thread-row"+(selected?" selected":""),open,move);
}

function renderThreadList(){
  if(threadMenu)return;
  const list=$("#threadList"), projects=state.projects, threads=state.threads;
  const signature=JSON.stringify([page==="chat"?[chatProject,chatThread]:"away",
      projects.map(p=>[p.id,p.name]),threads.map(t=>[t.id,t.title,t.status,t.project,t.pinned]),(state.deletedThreads||[]).map(t=>[t.id,t.title]),state.deletedProjects,[...expandedProjects]]);
  if(signature===threadListSignature)return;
  threadListSignature=signature;
  const pos=list.scrollTop;
  const newProject=button("새 프로젝트",()=>projectForm(),"new-project","plus");
  const nodes=[],pinned=threads.filter(t=>t.pinned&&!t.archived);
  if(pinned.length){nodes.push(box("rail-section",el("h2","","고정된 대화")));for(const t of pinned)nodes.push(threadRow(t));}
  nodes.push(box("rail-section",el("h2","","프로젝트"),newProject));
  for(const p of projects){
    const chats=threads.filter(t=>t.project===p.id&&!t.archived),expanded=expandedProjects.has(p.id);
    const active=p.id===chatProject && page==="chat";
    const toggle=labelledIcon(p.name+(expanded?" 대화 접기":" 대화 펼치기"),()=>{
      if(expanded)expandedProjects.delete(p.id);else expandedProjects.add(p.id);renderThreadList();
    },"chevron","folder-toggle"+(expanded?" open":""));
    toggle.setAttribute("aria-expanded",String(expanded));
    const open=button("",()=>chooseThread(null,null,"",p.id),"folder-open");
    open.append(icon("folder"),el("span","thread-name",p.name),el("span","folder-count",chats.length));
    open.title=p.name;open.setAttribute("aria-label",p.name+" 프로젝트 열기");
    const more=labelledIcon("프로젝트 메뉴 · "+p.name,()=>openThreadMenu({...p,title:p.name},more,true),"more","thread-more");
    more.dataset.thread=p.id;more.setAttribute("aria-haspopup","menu");more.setAttribute("aria-expanded","false");
    const row=box("folder-row"+(active?" current":""),toggle,open,more);
    nodes.push(row);
    if(expanded){
      const children=box("folder-chats");
      const add=button("프로젝트 새 대화",()=>chooseThread(null,null,"",p.id),"folder-add","plus");
      add.setAttribute("aria-label",p.name+"에서 새 대화");children.append(add);
      for(const t of chats.filter(t=>!t.pinned))children.append(threadRow(t));
      if(chats.length&&chats.every(t=>t.pinned))children.append(el("small","thread-empty","대화가 상단에 고정되어 있습니다."));
      nodes.push(children);
    }
  }
  const generalHead=box("rail-section general",el("h2","","일반 대화"));
  if(chatProject)generalHead.append(labelledIcon("프로젝트 밖에서 새 대화",()=>chooseThread(null,null,"",null),"plus","rail-add"));
  nodes.push(generalHead);
  const general=threads.filter(t=>!t.project&&!t.pinned&&!t.archived);
  if(general.length)for(const t of general)nodes.push(threadRow(t));
  else nodes.push(el("p","thread-empty","아직 대화가 없습니다."));
  const trashCount=(state.deletedProjects||[]).length+(state.deletedThreads||[]).length;
  nodes.push(button("휴지통"+(trashCount?" · "+trashCount:""),threadTrash,"thread-trash-link","trash"));
  list.replaceChildren(...nodes);list.scrollTop=pos;
}

function moveThreadForm(t){
  const choices=[["","일반 대화"],...state.projects.map(p=>[p.id,p.name])];
  const target=select(choices,t.project||"");
  const save=button("이동",async()=>{
    const project=target.value||null;
    await rpc("moveThread",{thread:t.id,project});
    modal.close();
    if(project)expandedProjects.add(project);
    await sync(true);
    chooseThread(t.id,null,"",project);
  },"primary");
  openModal("대화 이동",el("p","dialog-subject",t.title),field("대상 프로젝트",target),
            box("actions",button("취소",()=>modal.close()),save));
}

function skillChecks(selected,onChange,projectDefaults=[],catalog=state.skills,action=null){
  const rows=box("check-skills");
  for(const s of catalog){
    const checkbox=el("input");checkbox.type="checkbox";checkbox.checked=selected.has(s.id);
    checkbox.setAttribute("aria-label",s.name);
    checkbox.addEventListener("change",()=>{
      if(checkbox.checked)selected.add(s.id);else selected.delete(s.id);
      if(onChange)onChange();
    });
    const title=box("check-skill-title",el("strong","",s.name));
    if(s.group)title.append(el("span","scope-label",groupLabel(s.group)));
    if(projectDefaults.includes(s.id))title.append(el("span","scope-label project","프로젝트 스킬"));
    const info=box("check-skill-info",title,el("small","",s.description));
    const label=el("label","check-skill");label.append(checkbox,info);
    rows.append(action?box("editable-skill-row",label,action(s)):label);
  }
  return rows;
}

function projectAccountsEditor(rows,protectedContext){
  const root=el("details","assignment-defaults");
  root.append(el("summary","","업무별 실행 계정"));
  const localOnly=state.organization?.active&&state.organization.privacy==="local";
  const accounts=availableAccounts().filter(p=>!lockedService(p)&&(!localOnly||p.kind==="ollama"));
  const table=box("assignment-table");
  for(const [task,title] of workSettings){
    const current=rows[task]?.author||"";
    const choices=accounts.map(p=>[p.id,accountLabel(p)]);
    if(current&&!choices.some(([id])=>id===current))choices.push([current,"저장된 계정 · 현재 사용 불가"]);
    const node=select([["","업무 기본값"],...choices],current);
    node.setAttribute("aria-label",title+" 프로젝트 실행 계정");
    node.addEventListener("change",()=>{if(node.value)rows[task]={author:node.value};else delete rows[task];});
    table.append(el("strong","",title),node);
  }
  root.append(table);
  if(protectedContext||localOnly)root.append(el("p","fine",localOnly?"이 기기의 모델만 사용할 수 있습니다.":"기존 열람 범위를 유지하기 위해 다른 계정과 공유하지 않습니다."));
  return root;
}

async function projectForm(id=null){
  const p=id?await rpc("projectGet",{id}):{name:"",instructions:"",files:[],skills:[],autonomy:state.organization?.autonomy};
  const name=el("input");name.maxLength=80;name.value=p.name;name.placeholder="예: 수율 분석 대시보드";
  const instructions=el("textarea");instructions.rows=3;instructions.value=p.instructions;
  instructions.placeholder="이 프로젝트에서 모든 담당자가 따라야 할 기준";
  const autonomy=select([["assisted","반자율 · 범위 변경 및 파일 삭제 시 승인"],["manual","수동 · 단계별 승인"],["auto","자율 · 작업 사본 내 자동 실행"]],p.autonomy||"assisted");
  const selected=new Set(p.skills), removed=new Set();
  const grants={...p.fileAccess},preferences=JSON.parse(JSON.stringify(p.workPreferences||{}));
  const departments=p.departments||(state.officeRooms?.length?Object.fromEntries(state.officeRooms.filter(r=>r.registered).map(r=>[r.id,r.name])):Object.fromEntries(Object.entries(state.groups).map(([k,v])=>[k,v[0]])));
  const priorRole=projectRoleId(p),options=[["","지정 안 함"],...roleOptions()];
  if(priorRole&&!options.some(([id])=>id===priorRole))options.push([priorRole,"이전 직무 · 다시 선택"]);
  const defaultRole=select(options,priorRole);
  function accessChoice(file){
    const details=el("details","file-permissions"), title=el("summary","",grants[file]?"그룹 지정":"전체 그룹");
    const shared=el("input");shared.type="checkbox";shared.checked=!grants[file];
    const all=el("label");all.append(shared,document.createTextNode("전체 그룹에서 열람"));details.append(title,all);
    const choices=box("project-files");
    for(const [id,name] of Object.entries(departments)){
      const cb=el("input");cb.type="checkbox";cb.checked=grants[file]?.includes(id)||false;
      const row=el("label");row.append(cb,document.createTextNode(name));choices.append(row);
      cb.addEventListener("change",()=>{const set=new Set(grants[file]||[]);if(cb.checked)set.add(id);else set.delete(id);
        grants[file]=[...set];shared.checked=false;title.textContent="그룹 지정";});
    }
    shared.addEventListener("change",()=>{grants[file]=shared.checked?null:[];choices.querySelectorAll("input").forEach(c=>c.checked=false);
      title.textContent=shared.checked?"전체 그룹":"그룹 지정";});
    details.append(choices);return details;
  }
  let added=null;
  const fileNames=box("project-files");
  function renderFiles(){
    fileNames.replaceChildren();
    for(const f of p.files.filter(f=>!removed.has(f))){
      const chip=box("project-file",icon("file"),el("span","",f));
      chip.append(accessChoice(f),labelledIcon(f+" 자료 제외",()=>{removed.add(f);renderFiles();},"close","file-remove"));
      fileNames.append(chip);
    }
    if(added){
      for(const f of added.files)fileNames.append(box("project-file pending",icon("file"),el("span","",f),accessChoice(f)));
      fileNames.append(button("추가 선택 취소",async()=>{await rpc("discardImport",{key:added.key});added=null;renderFiles();},"quiet"));
    }
    if(!fileNames.children.length)fileNames.append(el("p","fine","등록한 참고 파일이 없습니다."));
  }
  renderFiles();
  const add=button("참고 파일 선택",async()=>{
    const next=await rpc("chooseSources");if(!next)return;
    if(!next.files.length){await rpc("discardImport",{key:next.key});throw Error("추가할 수 있는 텍스트 파일이 없습니다.");}
    if(added)await rpc("discardImport",{key:added.key});
    added=next;renderFiles();
  },"secondary","attachment");
  const fields=box("formbody",field("프로젝트 이름",name),field("기본 직무",defaultRole,"이번 요청의 업무 설정에서 바꾸거나 해제할 수 있습니다."),projectAccountsEditor(preferences,p.protectedContext),field("실행 방식",autonomy,"새 업무에 적용합니다."),
    field("공통 지침",instructions));
  if(p.protectedContext||state.organization?.active&&state.organization?.privacy==="local"){
    fields.prepend(el("p","fine",p.protectedContext?"기존 열람 범위를 유지합니다. 이 프로젝트의 자료는 여러 계정에 공유하지 않습니다.":"이 기기에서만 처리합니다."));
  }
  let folderChoice=null,folderPath=p.folderPath||"";
  if(state.projectFolders){
    const section=box("project-folder");
    const renderFolder=()=>{
      const choose=button(folderPath?"다른 폴더":"폴더 연결",async()=>{
        const picked=await rpc("chooseProjectFolder");if(!picked)return;
        folderChoice=picked.key;folderPath=picked.path;
        if(!name.value.trim())name.value=folderPath.split("/").pop().slice(0,80);
        renderFolder();
      },"secondary","folder");
      const actions=box("actions",choose);
      if(folderPath)actions.append(button("연결 해제",()=>{folderChoice=false;folderPath="";renderFolder();},"quiet"));
      const location=el("span","folder-location",folderPath||"선택 사항");
      location.title=folderPath;
      section.replaceChildren(box("row between wrap",el("strong","","작업 폴더"),actions),location,
        el("p","fine","연결하면 개발 요청마다 최신 소스와 텍스트를 읽고 필요한 내용을 담당 모델에 보냅니다. 수정이 끝나면 원본을 백업하고 변경 파일을 저장합니다. 대화에서 폴더 사용을 끌 수 있습니다."));
    };
    renderFolder();fields.insertBefore(section,fields.children[1]);
  }
  const fileHead=box("row between",el("h3","","공통 참고 파일"),add);
  fields.append(box("project-form-section",fileHead,fileNames));
  const choices=state.skills.length?skillChecks(selected):el("p","fine","등록된 스킬 없음");
  fields.append(box("project-form-section",el("h3","","프로젝트 스킬"),choices));
  const save=button(id?"저장":"프로젝트 만들기",async()=>{
    const result=await rpc("projectSave",{id,folderChoice,name:name.value,instructions:instructions.value,skills:[...selected],autonomy:autonomy.value,workPreferences:preferences,defaultRole:defaultRole.value===priorRole?undefined:defaultRole.value,
                                         fileAccess:Object.fromEntries(Object.entries(grants).filter(([name])=>(p.files.includes(name)&&!removed.has(name))||added?.files.includes(name))),
                                         removedFiles:[...removed],attachment:added?.key||null});
    added=null;modal.close();await sync(true);
    if(!id)chooseThread(null,null,"",result.id);
    else toast("프로젝트 설정을 저장했습니다.");
  },"primary");
  openModal(id?"프로젝트 설정":"새 프로젝트",fields,box("actions",button("취소",()=>modal.close()),save));
  modalCleanup=()=>added?rpc("discardImport",{key:added.key}):null;
  name.focus();
}

function roleSkillButton(item,title){
  const count=(item.skills?.length||0)+(item.defaults?.length||0);
  const b=button(title+(count?" · "+count:""),()=>roleSkillForm(item),"role-skill-button","skill");
  b.dataset.officeFocus="skills-"+item.target;
  b.setAttribute("aria-label",title+" 설정");return b;
}

function roleSkillForm(item,selected=new Set(item.skills),previous=item.skills.slice(),defaults=new Set(item.defaults),expand=false){
  const room=item.target.startsWith("room:"),mode=item.target.startsWith("mode:");
  const title=room?"그룹 공통 지침":mode?"작업 방식 스킬":"직무 스킬";
  const assigned=box("role-assigned"),available=el("details","role-available");
  available.open=expand;
  const again=s=>{if(s?.id)selected.add(s.id);roleSkillForm(item,selected,previous,defaults,available.open);};
  const sources=[
    {key:"builtin",label:"추천 기본 스킬",catalog:(state.defaultSkills||[]).filter(s=>item.recommended.includes(s.id)),chosen:defaults},
    {key:"library",label:"보관함 스킬",catalog:state.skills,chosen:selected}
  ];
  if(!mode)sources.push({key:"builtin",label:"다른 기본 스킬",catalog:(state.defaultSkills||[]).filter(s=>!item.recommended.includes(s.id)),chosen:defaults});
  function paint(){
    assigned.replaceChildren();available.replaceChildren(el("summary","","기존 스킬 추가"));
    for(const source of sources){
      for(const checked of [true,false]){
        const rows=source.catalog.filter(s=>source.chosen.has(s.id)===checked);
        if(!rows.length)continue;
        const host=checked?assigned:available;
        host.append(el("h4","scope-label",source.label),skillChecks(source.chosen,paint,[],rows,
          s=>editSkillButton(s,source.key,()=>again(null),"내용·수정")));
      }
    }
    if(!assigned.children.length)assigned.append(el("p","fine","현재 배정된 지침이 없습니다."));
    if(available.children.length===1)available.append(el("p","fine","추가할 스킬이 없습니다. 직접 작성하거나 파일에서 불러올 수 있습니다."));
  }
  paint();
  const save=button("배정 저장",async()=>{
    await rpc("roleSkills",{target:item.target,skills:[...selected],previous,defaults:[...defaults],previousDefaults:item.defaults});
    modal.close();await sync(true);toast(item.name+" 스킬 배정을 저장했습니다.");
  },"primary");
  const choice=item.modelPreview;
  const families={chatgpt:"GPT",codex:"GPT",claude:"Claude",gemini:"Gemini",ollama:"Ollama"};
  const model=choice?choice.label+" · "+choice.model:"연결 상태 확인 필요";
  const body=box("formbody",el("p","",item.description),el("h3","","배정된 지침"),assigned,available);
  if(!room&&!mode){
    const parent=(state.departments||[]).find(r=>r.people.some(p=>p.target===item.target));
    if(parent){
      const names=[...(state.defaultSkills||[]).filter(s=>parent.defaults.includes(s.id)),
        ...state.skills.filter(s=>parent.skills.includes(s.id))].map(s=>s.name);
      if(names.length){
        const inherited=el("details","role-available");
        inherited.append(el("summary","","그룹에서 함께 적용하는 지침 · "+names.length),el("p","fine",names.join(" · ")));body.append(inherited);
      }
    }
  }
  if(!state.workRoles||room||mode)body.append(el("p","fine","모델 기본값 "+model+" · "+levels[item.modelTier]+(item.policy==="document"?" · 여러 장의 교육용 PPT는 고난도 모델 우선":"")),
    el("p","fine","연결 후보 "+item.modelOrder.map(k=>families[k]).join(" → ")));
  openModal(item.name+" · "+title,body,
    box("skill-picker-actions",button("직접 작성",()=>writtenSkillForm(again),"secondary","plus"),button("파일 불러오기",()=>importSkill(again),"quiet","folder"),button("이 기기에서 찾기",()=>installedSkills(again),"quiet"),save));
}

function writtenSkillForm(after,existing=null){
  const name=el("input"),description=el("input"),instructions=el("textarea");
  name.maxLength=80;description.maxLength=1200;instructions.rows=existing?12:7;
  name.placeholder="예: 대시보드 지표 검산";description.placeholder="어떤 업무에서 사용하는지 적어 주세요";
  instructions.placeholder="역할이 업무를 수행할 때 따를 절차와 결과 확인 기준";
  const fields=box("formbody",field("스킬 이름",name),field("용도",description),field("수행 지침",instructions));
  const refs=new Map();
  if(existing){
    name.value=existing.name;description.value=existing.description;instructions.value=existing.instructions;
    fields.prepend(el("p","fine","저장한 지침은 이 스킬을 사용하는 모든 그룹와 담당자의 새 업무에 적용됩니다."));
    for(const [path,text] of Object.entries(existing.references)){
      const ref=el("details","skill-reference"),area=el("textarea");
      area.value=text;area.rows=9;area.setAttribute("aria-label",path);refs.set(path,area);
      ref.append(el("summary","",path),area);fields.append(ref);
    }
  }
  openModal(existing?"스킬 수정":"스킬 작성",fields,
    box("actions",button("취소",()=>after(null)),button(existing?"변경 저장":"스킬 등록",async()=>{
      const values={name:name.value,description:description.value,instructions:instructions.value};
      const result=existing?await rpc("skillUpdate",{...values,id:existing.id,source:existing.source,revision:existing.revision,
        references:Object.fromEntries(Array.from(refs,([path,area])=>[path,area.value]))}):await rpc("writeSkill",values);
      modal.close();await sync(true);after(result);
      if(existing)toast("스킬을 수정했습니다. 새 업무부터 적용됩니다.");
    },"primary")));
  name.focus();
}

function editSkillButton(skill,source,after=()=>modal.close(),label="수정"){
  const edit=button(label,async()=>{
    const current=await rpc("skillEditGet",{id:skill.id,source});
    writtenSkillForm(after,{...current,id:skill.id,source});
  },"quiet","edit");
  edit.setAttribute("aria-label",skill.name+" 스킬 수정");
  return edit;
}

function workRoleForm(role=null){
  const name=el("input"),description=el("textarea");name.maxLength=80;description.rows=4;
  name.value=role?.name||"";description.value=role?.description||"";
  const save=button("저장",async()=>{
    const updated=await rpc("workRoleSave",{target:role?.target,name:name.value,description:description.value,
      previous:role?{name:role.name,description:role.description}:null});
    await sync(true);roleSkillForm(updated);
  },"primary");
  openModal(role?"직무 지침 편집":"직무 만들기",box("formbody",field("직무 이름",name),field("직무 지침",description)),save);
  name.focus();
}

function roleDirectory(){
  const rows=box("formbody"),list=box("role-catalog");
  const query=el("input");query.type="search";query.value="";query.placeholder="직무 이름 또는 지침 검색";query.setAttribute("aria-label",query.placeholder);
  function paint(){
    const term=query.value.trim().toLowerCase();list.replaceChildren();
    for(const role of state.workRoles||[]){
      if(term&&!(role.name+" "+role.description+" "+(role.teamName||"")).toLowerCase().includes(term))continue;
      const skills=roleSkillButton(role,role.name);
      list.append(box("role-entry",box("skill-meta",skills,button("지침 편집",()=>workRoleForm(role),"quiet")),el("small","fine",role.description)));
    }
    if(!list.children.length)list.append(el("p","fine","일치하는 직무가 없습니다."));
  }
  query.addEventListener("input",paint);paint();
  rows.append(query,list);
  openModal("직무별 스킬",rows,button("직무 만들기",()=>workRoleForm(),"secondary","plus"));
}

function managedSkillBindings(){
  const rows=box("formbody");
  for(const scope of [...assignedDepartments(),...(state.workModes||[])])rows.append(roleSkillButton(scope,scope.name));
  openModal("공통 스킬",rows);
}

function renderSkills(){
  const actions=box("actions",button("직무별 스킬",roleDirectory,"secondary","people"),button("공통 스킬",managedSkillBindings,"quiet"),button("직접 작성",()=>writtenSkillForm(()=>{modal.close();renderSkills();}),"secondary","plus"),button("이 기기에서 찾기",()=>installedSkills(),"secondary","layer"),
                   button("파일에서 불러오기",()=>importSkill(),"primary","plus"));
  const head=box("skill-heading",actions);
  const list=box("library-skills");
  for(const skill of state.skills){
    const copy=box("grow",el("h3","",skill.name),el("p","skill-description",skill.description));
    const meta=box("skill-meta",el("span","scope-label",groupLabel(skill.group)),el("small","mono","@"+skill.id),el("small","","참고 자료 "+skill.referenceCount+"개"));
    copy.append(meta);
    const roleBtn=labelledIcon(skill.name+" 담당 그룹 설정",()=>skillGroupForm(skill),"tune","iconbtn");
    list.append(box("library-skill",box("skill-mark",icon("skill")),copy,editSkillButton(skill,"library"),roleBtn));
  }
  const design=box("studio-guides",el("h3","","화면 디자인"),
    el("p","fine","주 담당자가 화면 작업을 맡으면 두 스킬을 함께 사용합니다. 대화의 업무 설정에서 이번 요청에 적용할지 바꿀 수 있습니다."));
  const defaults=el("details","library-defaults");
  defaults.open=false;
  defaults.append(el("summary","","그 밖의 기본 스킬 "+(state.defaultSkills||[]).filter(s=>!["bremen.unslop","bremen.ui-ux-pro-max"].includes(s.id)).length+"개"));
  for(const skill of state.defaultSkills||[]){
    const read=button("내용 보기",()=>defaultSkillDetails(skill.id),"quiet");read.setAttribute("aria-label",skill.name+" 내용 보기");
    const host=["bremen.unslop","bremen.ui-ux-pro-max"].includes(skill.id)?design:defaults;
    host.append(box("library-skill",box("skill-mark",icon("skill")),box("grow",el("h3","",skill.name),el("p","skill-description",skill.description)),
      read,editSkillButton(skill,"builtin")));
  }
  screen.replaceChildren(box("card skill-page",head,design,defaults,list));

}
async function defaultSkillDetails(id){
  const skill=await rpc("defaultSkillGet",{id});
  const body=box("skill-guide",messageBody(skill.instructions));
  for(const [name,text] of Object.entries(skill.references||{})){
    const ref=el("details","skill-reference");ref.append(el("summary","",name==="references/sources.md"?"출처와 확인한 범위":name==="references/patterns.md"?"패턴 선택과 적용 예":name),messageBody(text));body.append(ref);
  }
  openModal(skill.name,body);
}
function groupInput(value){return select([["auto","본사 자동 배정"],...state.groupOrder.map(id=>[id,state.groups[id][0]])],value);}
function skillGroupForm(skill){
  const group=groupInput(skill.group);
  openModal("스킬 담당 그룹",el("p","dialog-subject",skill.name),field("담당 그룹",group,"자동 배정은 요청에 맞는 그룹을 헤드오피스가 선택합니다."),
      box("actions",button("취소",()=>modal.close()),button("저장",async()=>{
        await rpc("skillGroup",{id:skill.id,group:group.value});modal.close();await sync(true);
      },"primary")));
}

async function installedSkills(after=null){
  const candidates=await rpc("discoverSkills");
  const list=box("discovered-list");
  const search=el("input");search.placeholder="이름 또는 설명 검색";search.setAttribute("aria-label","설치 스킬 검색");
  function show(){
    const q=search.value.trim().toLocaleLowerCase();
    const matching=candidates.filter(s=>(s.name+" "+s.description).toLocaleLowerCase().includes(q));
    const rows=matching.map(s=>{
      const b=button("",async()=>previewSkill(await rpc("previewInstalledSkill",{token:s.token}),after),"discovered-skill");
      b.append(box("grow",el("strong","",s.name),el("small","",s.description)),el("span","scope-label",s.origin));return b;
    });
    list.replaceChildren(...(rows.length?rows:[el("p","fine",q?"일치하는 스킬이 없습니다.":"설치된 스킬을 찾지 못했습니다. 파일에서 직접 불러올 수 있습니다.")]));
  }
  search.addEventListener("input",show);show();
  openModal("이 기기의 스킬",box("formbody",field("스킬 찾기",search),list),box("actions",button("파일에서 불러오기",()=>importSkill(after),"secondary","folder")));
  search.focus();
}

async function importSkill(after=null){
  const preview=await rpc("chooseSkill");
  if(preview)previewSkill(preview,after);
}
function previewSkill(preview,after){
  const group=groupInput(preview.group);
  const fields=box("formbody",box("import-summary",el("h3","",preview.name),el("p","skill-description",preview.description)),
    field("자동 배정 그룹",group,"프로젝트나 메시지에 추가했을 때 사용할 기본 그룹입니다. 역할에 직접 등록한 스킬은 해당 역할이 받습니다."));
  if(preview.references.length)fields.append(el("p","fine","텍스트 참고 자료 "+preview.references.length+"개 · "+preview.references.join(", ")));
  if(preview.omitted)fields.append(el("p","fine","지원 범위 밖의 자료는 제외했습니다. 스크립트나 외부 도구가 필요한 단계는 별도 실행이 필요합니다."));
  if(preview.existing)fields.append(el("p","fine","등록된 같은 이름의 지침을 새 버전으로 갱신합니다. 새로 접수한 업무부터 적용됩니다."));
  let key=preview.key;
  openModal("스킬 불러오기",fields,box("actions",button("취소",()=>modal.close()),button(preview.existing?"스킬 갱신":"스킬 등록",async()=>{
    const saved=await rpc("registerSkill",{key,group:group.value});key=null;modal.close();
    await sync(true);if(after)after(saved);else toast(saved.name+" 스킬을 등록했습니다.");
  },"primary")));
  modalCleanup=()=>key?rpc("cancelSkillPreview",{key}):null;
}

function messageSkills(carry=null){
  const d=draft(),key=draftKey(),defaults=currentProject()?.skills||[];
  const selected=carry||new Set(d.skills);
  const choices=state.skills.length?skillChecks(selected,null,defaults):el("p","fine","이번 요청에 쓸 스킬을 불러오세요.");
  const after=s=>{if(draftKey()===key){selected.add(s.id);messageSkills(selected);}};
  openModal("메시지 스킬",box("formbody",...(state.skills.length?[el("p","fine","선택한 스킬을 이번 요청에 적용합니다.")]:[]),choices),
    box("skill-picker-actions",button("파일에서 불러오기",()=>importSkill(after),"quiet","folder"),
        button("이 기기에서 찾기",()=>installedSkills(after),"quiet","layer"),
        ...(state.skills.length||d.skills.length?[button("선택 적용",()=>{d.skills=[...selected];d.messageId=null;modal.close();updateComposer();$("#chatInput")?.focus();},"primary")]:[])));
}
// Start only after all page modules are available.
window.addEventListener("DOMContentLoaded",()=>{
  sync(true);setInterval(()=>sync(),1000);
  try{
    const notice=sessionStorage.getItem("bremen.maintenance.notice");
    if(notice){sessionStorage.removeItem("bremen.maintenance.notice");toast(notice);}
  }catch{}
},{once:true});
