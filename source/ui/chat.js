"use strict";

let chatThread=null, chatProject=null, branchSource=null, chatData=null, chatViewKey=null, fetchSerial=0;
let pinnedRoom=null, threadListSignature="";
const chatDrafts=new Map();
document.addEventListener("click",e=>{
  for(const entry of document.querySelectorAll(".composer-disclosure[open]"))if(!entry.contains(e.target))entry.open=false;
});
const draftKey=()=>chatThread || (branchSource?"branch-"+branchSource.id:"new-"+(chatProject||"general"));
const liveStatus=s=>s==="running" || s==="queued";
const currentThreadInfo=()=>state?.threads.find(t=>t.id===chatThread);
const chatModes={
  question:{name:"대화",detail:"질문, 조사, 일상 대화",symbol:"chat"},
  ideas:{name:"기획",detail:"아이디어, 대안 비교, 방향 결정",symbol:"people"},
  development:{name:"개발",detail:"주 에이전트가 구현하고 검증",symbol:"code"},
  document:{name:"자료 제작",detail:"보고서 · 발표자료 · 스크립트",symbol:"file"}
};
const familyName=value=>({work:"이전 Work 기록",chatgpt:"GPT",codex:"GPT",claude:"Claude",gemini:"Gemini",cursor:"Cursor",ollama:"Ollama"}[value]||value);
function activeMode(){
  return draft().mode||chatData?.turns?.at(-1)?.flow?.mode||currentThreadInfo()?.mode||(state?.projects?.some(p=>p.id===chatProject&&p.folderId)?"development":"question");
}
function deliveryLabel(d){
  const count=(d.delivery?.criteria?.length||0)+(d.delivery?.requiredFiles?.length||0);
  return "완료 조건"+(count?" "+count+"개":"")+(d.delivery?.sample?" · 시험용":"");
}
function deliveryForm(){
  const d=draft(), key=draftKey();
  const criteria=el("textarea"), files=el("textarea"), sample=el("input");
  criteria.value=(d.delivery?.criteria||[]).join("\n");
  files.value=(d.delivery?.requiredFiles||[]).join("\n");
  criteria.placeholder="예시  취소 인원을 빼고 남은 자리를 표시한다";
  files.placeholder="예시  안내.docx";
  sample.type="checkbox";sample.checked=!!d.delivery?.sample;
  const lines=input=>[...new Set(input.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean))];
  openModal("이번 요청의 완료 조건",
    box("formbody",el("p","fine","선택 사항입니다. 조건과 파일 이름을 원문과 함께 주 담당자에게 전달합니다. 업무 기록에서 직접 확인 결과를 남길 수 있습니다."),
      field("확인할 조건 · 한 줄에 하나",criteria),
      field("꼭 받을 파일 이름 또는 상대 경로 · 한 줄에 하나",files,"누락되거나 비어 있으면 보완을 요청합니다. 추가 모델 사용량이 발생할 수 있습니다."),
      field("시험용 업무로 표시하고 실적에서 제외",sample)),
    button("이번 요청에 적용",()=>{
      if(draftKey()!==key||draft()!==d||d.sending)throw Error("대화가 바뀌었습니다. 다시 열어 주세요.");
      const value={criteria:lines(criteria),requiredFiles:lines(files),sample:sample.checked};
      d.delivery=value.sample||value.criteria.length||value.requiredFiles.length?value:null;
      d.messageId=null;d.error="";
      modal.close();updateComposer();
    },"primary spaced"));
}
function chooseMode(mode,turn=null){
  const d=draft();
  if(d.sending)return;
  if(mode!=="development"){d.finalReview="";d.devHelp=false;}
  d.mode=mode;d.worker="auto";d.messageId=null;d.error="";d.target=turn?.id||null;
  if(mode!=="document"){d.artifactFormat="auto";d.pptDesigner=null;}
  if(turn&&!d.text.trim()){
    if(mode==="development")d.text=turn.flow?.mode==="development"?"이 결과를 반영해 구현해 주세요.":"이 안을 반영해 기획하고 구현해 주세요.";
    else d.text="이 안으로 자료를 만들어 주세요.";
  }
  const input=$("#chatInput");
  if(input){input.value=d.text;input.focus();}
  paintTranscript();
  if(state?.workRooms){pinnedRoom=null;renderDock();}
}
function modePicker(){
  const list=el("div","mode-picker");
  list.setAttribute("role","group");list.setAttribute("aria-label","업무 종류");
  for(const [key,mode] of Object.entries(chatModes)){
    const pick=button(mode.name,()=>chooseMode(key),"mode-card",mode.symbol);
    pick.title=mode.detail;
    pick.setAttribute("aria-pressed",String(activeMode()===key));
    list.append(pick);
  }
  return list;
}

function draft(){
  const key=draftKey();
  if(!chatDrafts.has(key))chatDrafts.set(key,{text:"",attachment:null,skills:[],searchMode:"auto",artifactFormat:"auto",sending:false,messageId:null,error:""});
  return chatDrafts.get(key);
}
function chooseThread(id,source=null,prefill="",project=chatProject){
  const archived=state?.threads.find(t=>t.id===id&&t.archived);if(archived){openJob(archived.latest);return;}
  if(id){const thread=state?.threads.find(t=>t.id===id);if(thread)project=thread.project;}
  else if(source)project=source.project;
  chatProject=project||null;
  if(chatProject)expandedProjects.add(chatProject);
  chatThread=id;branchSource=source;chatData=null;chatViewKey=null;pinnedRoom=null;fetchSerial++;
  officeMode="chat";
  if(prefill&&!draft().text)draft().text=prefill;
  goto("chat");
  $("#chatInput")?.focus();
}
function followUp(job){
  const t=state.threads.find(x=>x.id===job.thread);
  const text="";
  if(t?.latest===job.id||job.flow)chooseThread(job.thread,null,text);
  else chooseThread(null,job,text);
}
$("#newTask").addEventListener("click",()=>chooseThread(null));
$("#homeButton").addEventListener("click",()=>chooseThread(chatThread,branchSource));
document.addEventListener("keydown",e=>{
  if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==="n"&&!modal.open){
    e.preventDefault();chooseThread(null);
  }
});

function officeFloorState(){
  if(!state.organization?.active)return {...state};
  const groups={},people={},teamLabels={},divisionNames=new Map((state.organization?.divisions||[]).map(d=>[d.id,d.name])),groupOrder=state.officeRooms.map(r=>r.id);
  const active=state.active.map(a=>({...a,group:a.room||"previous-"+a.group,memberId:a.memberId||a.agent}));
  for(const r of state.officeRooms){
    teamLabels[r.id]={name:r.teamName||r.name,division:divisionNames.get(r.division)||""};
    people[r.id]=r.people;groups[r.id]=[r.name,"","",...r.people.map(p=>p.name)];
  }
  return {groups,people,teamLabels,groupOrder,active,staff:state.staff};
}

function assignedDepartments(){
  const entries=new Map((state.departments||[]).map(r=>[r.id,r]));
  return dockOrder(state.organization?.active?"orgRooms":"rooms").map(id=>entries.get(id)).filter(Boolean);
}

function canDesignPpt(d){
  if(activeMode()!=="document")return false;
  if(d.worker==="original"&&!/디자인|서식|배색|폰트|레이아웃|가독성|redesign|restyle/i.test(d.text))return false;
  const sourceDeck=(d.attachment?.files||[]).some(name=>/\.pptx(?:\.txt)?$/i.test(name));
  return d.artifactFormat==="pptx" || (["auto","file"].includes(d.artifactFormat)&&sourceDeck&&/디자인|서식|배색|폰트|레이아웃|가독성|redesign|restyle/i.test(d.text)) || (["auto","file"].includes(d.artifactFormat) && /pptx?|powerpoint|피피티|파워포인트|슬라이드|발표\s*자료/i.test(d.text));
}

function pptDesigners(){
  return assignedDepartments().flatMap(room=>(room.people||[]).filter(p=>p.phase==="author").map(p=>[p.id,room.name+" · "+p.name]));
}

function syncPptDesigner(){
  const node=$("#pptDesigner"),wrapper=$("#pptDesignerField");if(!node||!wrapper)return;
  const d=draft();wrapper.hidden=!canDesignPpt(d);node.disabled=d.sending;
  if(wrapper.hidden)return;
  const choices=[["","제작 담당자 겸임"],...pptDesigners()];
  const signature=JSON.stringify([choices,d.pptDesigner||""]);
  if(node.dataset.choices===signature)return;
  node.replaceChildren(...choices.map(([id,name])=>{const option=el("option","",name);option.value=id;return option;}));
  if(d.pptDesigner&&!choices.some(([id])=>id===d.pptDesigner)){
    const missing=el("option","","디자인 담당자 다시 선택");missing.value=d.pptDesigner;missing.disabled=true;node.prepend(missing);
  }
  node.value=d.pptDesigner||"";node.dataset.choices=signature;
}

function roleOptions(){
  const roles=state.workRoles||[], counts=new Map();
  for(const role of roles)counts.set(role.name,(counts.get(role.name)||0)+1);
  return roles.map(r=>[r.target,counts.get(r.name)>1&&r.teamName?r.name+" · "+r.teamName:r.name]);
}
function projectRoleId(project){
  if(project?.defaultRole)return project.defaultRole;
  if(!project?.expertTeam)return "";
  const roles=(state.workRoles||[]).filter(r=>r.room===project.expertTeam);
  return (roles.find(r=>r.phase==="author")||roles[0])?.target||"missing:"+project.expertTeam;
}
function projectAuthor(){
  const task=activeMode()==="question"?"web":activeMode();
  return state.projects?.find(p=>p.id===chatProject)?.workPreferences?.[task]?.author;
}
function privateContext(){
  const project=state.projects?.find(p=>p.id===chatProject);
  const role=draft().workRole||projectRoleId(project);
  return Boolean((state.organization?.active&&state.organization.privacy==="local")||
    project?.protectedContext||currentThreadInfo()?.protectedContext||role?.startsWith("member:")||
    (draft().projectFiles||[]).length&&project?.restrictedFiles);
}
function unavailableRole(id){
  return id&&id!=="@auto"&&!(state.workRoles||[]).some(r=>r.target===id);
}
function syncAssignee(){
  syncPptDesigner();
  const node=$("#assigneeChoice");
  if(!node)return;
  const choices=roleOptions(),d=draft();
  const projectRole=projectRoleId(state.projects?.find(p=>p.id===chatProject));
  const defaults=projectRole?[["","프로젝트 기본 · "+(choices.find(([id])=>id===projectRole)?.[1]||"이전 직무")],["@auto","이번 요청은 직무 없이"]]:[["","지정 안 함"]];
  const signature=JSON.stringify([defaults,choices,d.workRole]);
  if(node.dataset.roles!==signature){
    node.replaceChildren(...[...defaults,...choices].map(([id,name])=>{
      const item=el("option","",name);item.value=id;return item;
    }));
    if(unavailableRole(d.workRole)){
      const missing=el("option","","이전 직무 · 다시 선택");missing.value=d.workRole;missing.disabled=true;node.prepend(missing);
      d.messageId=null;d.error="직무가 변경되었습니다. 새 직무를 선택해 주세요.";
    }
    node.value=d.workRole||"";node.dataset.roles=signature;
  }
  node.disabled=d.sending;
}

function renderDock(){
  try{renderOfficeDock();}
  catch(e){
    console.error("사무실 화면 갱신 실패",e);
    $("#dockBody").replaceChildren(box("card pad",el("p","fine","사무실 배치를 표시하지 못했습니다. 대화는 계속 사용할 수 있습니다."),
      button("배치 다시 표시",()=>renderDock(),"secondary spaced","refresh")));
  }
}

let officeDockSignature="";
function renderOfficeDock(){
  renderSidebarResources();syncAssignee();
  if(dockDrag)return;
  const workflow=Boolean(state.workRooms);
  const view=workflow?workroomFloor(state,chatThread):officeFloorState(),host=$("#dockBody");
  const rooms=state.officeRooms||[];
  const focused=view.active.find(a=>a.job===currentThreadInfo()?.latest)||view.active[0];
  const raw=(!workflow&&state.collaboration)||{rooms:{},occupants:{},recent:[]};
  const meetings=raw.occupants.meeting||[];
  const collaboration={...raw,rooms:meetings.length?{meeting:raw.rooms.meeting}:{},occupants:{meeting:meetings}};
  if(pinnedRoom&&pinnedRoom!=="all"&&!view.groups[pinnedRoom]&&!collaboration.rooms[pinnedRoom])pinnedRoom=null;
  const physical=focused&&officeMeetingFor(focused,collaboration)?"meeting":null;
  const group=pinnedRoom||(workflow&&page==="chat"?activeMode():physical||focused?.group)||"all";
  const signature=JSON.stringify([view,collaboration,state.jobs.map(j=>[j.id,j.status,j.steps,j.approvals]),state.mcpApprovals,state.departments,state.capacity,state.reason,
    state.dockLayout,[...pendingFold],dockSaving,dockEditing,workflow,group,pinnedRoom,currentThreadInfo()?.latest]);
  if(signature===officeDockSignature&&host.querySelector(".office-map"))return;
  const pos=host.scrollTop,active=document.activeElement;
  const focus=host.contains(active)?{grip:active.dataset.grip,fold:active.dataset.fold,officeFocus:active.dataset.officeFocus}:{};
  const expanded=new Map([...host.querySelectorAll("[data-office-details]")].map(n=>[n.dataset.officeDetails,n.open]));
  const fresh=officeNewEvents(collaboration.recent);
  const roomKind=view.roomKind||(view.people?"orgRooms":"rooms");
  const desks=workflow?dockOrder(roomKind):(view.people?[...dockOrder(roomKind),...rooms.filter(r=>!r.registered).map(r=>r.id)]:dockOrder(roomKind));
  const all=button("전체",()=>{pinnedRoom="all";renderDock();},"tracking floor-mode");
  all.dataset.officeFocus="all";all.setAttribute("aria-pressed",String(pinnedRoom==="all"));
  const auto=button("업무 따라가기",()=>{pinnedRoom=null;renderDock();},"tracking floor-mode");
  auto.dataset.officeFocus="auto";auto.setAttribute("aria-pressed",String(pinnedRoom===null));
  const floor=box("office-floor");
  const approvals=officeApprovals();if(approvals)floor.append(approvals);
  floor.append(box("office-section-title",el("h3","","업무 사무실"),box("row",all,auto)));
  if(desks.length)floor.append(officeRoomGrid(view,group,desks,collaboration,fresh));
  else floor.append(el("p","office-empty","표시할 업무 공간이 없습니다."));
  floor.append(workflow?workroomPanel(view,group):officeActivityPanel(view,collaboration,group));
  host.classList.toggle("editing",dockEditing);
  host.replaceChildren(floor);
  for(const n of host.querySelectorAll("[data-office-details]"))if(expanded.has(n.dataset.officeDetails))n.open=expanded.get(n.dataset.officeDetails);
  for(const key of ["grip","fold","officeFocus"])if(focus[key]){
    const attr=key==="officeFocus"?"office-focus":key;
    [...host.querySelectorAll("[data-"+attr+"]")].find(n=>n.dataset[key]===focus[key])?.focus({preventScroll:true});
  }
  host.scrollTop=pos;officeDockSignature=signature;
}

window.addEventListener("resize",()=>{if(state)renderDock();});

// Model output is converted to DOM text nodes. Raw HTML and remote embeds are never interpreted.
function docLocation(source){
  return source.scope+" · "+(source.location?source.location+" · ":"")+source.first+"–"+source.last+"행";
}
function sourceButton(job,source,label,style){
  const action=source.kind==="web"?()=>rpc("openSource",{id:job,source:source.id}):
    ()=>openModal(source.title,el("p","fine",docLocation(source)),el("pre","codebody",source.text));
  const b=button(label,action,style);
  b.title=source.kind==="web"?source.title+" · "+source.url:source.title+" · 해당 구절 보기";
  return b;
}
function sourcePanel(job,evidence){
  const web=evidence?.web||[], passages=evidence?.documents||[], sources=[...web,...passages];
  const count=new Set(Object.values(evidence?.answerLinks||{})).size;
  if(!sources.length&&!evidence?.coverage&&!count)return null;
  const details=[], cited=new Set(evidence.cited||[]);
  if(count)details.push("본문 링크 "+count+"개");
  const checked=web.filter(s=>!s.sourceJob).length;
  if(checked||evidence.coverage)details.push("조회한 웹 원문 "+checked+"개");
  if(web.length>checked)details.push("이전 웹 원문 "+(web.length-checked)+"개");
  if(passages.length)details.push("문서 "+new Set(passages.map(s=>s.scope+"/"+s.title)).size+"개 · "+passages.length+"구절");
  if(evidence.cited)details.push("답변 인용 "+sources.filter(s=>cited.has(s.id)).length+"건");
  if(!sources.length)return el("p","fine",details.join(" · "));
  const panel=el("details","source-panel"),summary=el("summary","",details.join(" · "));
  panel.append(summary);
  for(const s of sources){
    const desc=s.kind==="web"?(new URL(s.url).hostname+" · "+date(s.checkedAt)+" 조회"+(s.sourceJob?" · 업무 #"+num(s.sourceJob):"")):
        docLocation(s);
    const b=sourceButton(job,s,"["+s.id+"] "+s.title,"source-open");
    panel.append(box("source-row",b,el("small","",desc+(cited.has(s.id)?" · 답변에서 인용":"")),el("p","",s.text)));
  }
  return panel;
}
// Resolve against this turn's saved names only. Never open an OS path or guess by basename.
function savedPath(target,paths){
  let path=target.replace(/^<([^<>]+)>$/,"$1").replace(/(?:#L\d+(?:-L?\d+)?|:\d+(?::\d+)?)$/,"");
  try{path=decodeURIComponent(path);}catch{return null;}
  path=path.replace(/^(?:file:\/\/)?\/(?:private\/)?(?:tmp|var\/folders\/[^/]+\/[^/]+\/T)\/bremen-codex-[\w-]+\//,"").replace(/^\.\//,"");
  if(/^(?:\/|[a-z][\w+.-]*:)/i.test(path)||path.split("/").includes(".."))return null;
  return paths.has(path)?path:null;
}
function inlineText(node,text,job,sources,paths,links){
  const parts=text.split(/(\x60[^\x60\n]+\x60|\*\*[^*\n]+\*\*|\[[^\]\n]+\]\((?:[^()\n]|\([^()\n]*\))+\)|\[(?:D|W)\d+\])/g);
  for(const part of parts){
    const link=part.match(/^\[([^\]]+)\]\((.+)\)$/);
    const path=link&&savedPath(link[2],paths);
    if(path){
      const b=button(link[1],()=>openSavedFile(job,path),"citation");
      b.title="저장된 업무 파일 열기 · "+path;
      node.append(b);
    }else if(link&&job&&links.has(link[2])){
      const address=links.get(link[2]),host=new URL(address).hostname;
      const label=link[1].replace(/^\*\*(.+)\*\*$/,"$1");
      const b=button(label,()=>rpc("openSource",{id:job,link:link[2]}),"answer-link");
      b.title=address;
      b.setAttribute("role","link");
      b.setAttribute("aria-label",label+" · "+host+" · 브라우저에서 열기");
      node.append(b);
    }else if(link&&/^<?http:\/\//i.test(link[2])){
      const address=link[2].replace(/^<(.+)>$/,"$1");
      const note=el("span","",link[1]+" (보안 링크 없음)");
      note.title=address;
      node.append(note);
    }else if(part.startsWith("**")&&part.endsWith("**")&&part.length>4){
      const strong=el("strong");inlineText(strong,part.slice(2,-2),job,sources,paths,links);node.append(strong);
    }
    else if(part.charCodeAt(0)===96&&part.charCodeAt(part.length-1)===96&&part.length>2)node.append(el("code","",part.slice(1,-1)));
    else if(sources?.has(part.slice(1,-1))&&part.startsWith("["))node.append(sourceButton(job,sources.get(part.slice(1,-1)),part,"citation"));
    else node.append(document.createTextNode(part));
  }
}
function messageBody(text,job,evidence,filePaths=[]){
  const sources=new Map([...(evidence?.web||[]),...(evidence?.documents||[])].map(s=>[s.id,s]));
  const paths=new Set(filePaths);
  const links=new Map(Object.entries(evidence?.answerLinks||{}));
  const write=(node,v)=>inlineText(node,v,job,sources,paths,links);
  const out=box("message-body"),lines=text.replace(/\r\n?/g,"\n").split("\n");
  let i=0;
  const cells=s=>s.trim().replace(/^\||\|$/g,"").split("|").map(v=>v.trim());
  const divider=s=>s?.includes("|")&&cells(s).every(v=>/^:?-{3,}:?$/.test(v));
  const features=/^(?:#{1,6}\s+|\s*(?:[-*+]|\d+\.)\s+|\s*\x60{3}|>\s?)/;
  while(i<lines.length){
    const line=lines[i++];
    if(!line.trim())continue;
    if(/^\s*\x60{3}/.test(line)){
      const code=[];while(i<lines.length&&!/^\s*\x60{3}/.test(lines[i]))code.push(lines[i++]);
      if(i<lines.length)i++;
      const pre=el("pre");pre.append(el("code","",code.join("\n")));out.append(pre);continue;
    }
    if(line.includes("|")&&divider(lines[i])){
      i++;
      const table=el("table"),head=el("thead"),body=el("tbody");
      const makeRow=(parts,tag)=>{const tr=el("tr");for(const v of parts){const td=el(tag);write(td,v);tr.append(td);}return tr;};
      head.append(makeRow(cells(line),"th"));
      while(i<lines.length&&lines[i].includes("|"))body.append(makeRow(cells(lines[i++]),"td"));
      table.append(head,body);out.append(box("table-scroll",table));continue;
    }
    if(/^#{1,6}\s+/.test(line)){
      const level=line.match(/^#+/)[0].length;
      const h=el("h"+level);write(h,line.slice(level).trimStart());out.append(h);continue;
    }
    const ordered=/^\s*\d+\.\s+/.test(line), list=ordered?/^\s*\d+\.\s+/:/^\s*[-*+]\s+/;
    if(list.test(line)){
      const ul=el(ordered?"ol":"ul");
      if(ordered)ul.start=parseInt(line.trim(),10);
      let item=line;
      for(;;){
        const li=el("li");write(li,item.replace(list,""));ul.append(li);
        if(i===lines.length||!list.test(lines[i]))break;
        item=lines[i++];
      }
      out.append(ul);continue;
    }
    if(/^>/.test(line)){
      const q=el("blockquote");write(q,line.replace(/^>\s?/,""));out.append(q);continue;
    }
    const para=[line];
    while(i<lines.length&&lines[i].trim()&&!features.test(lines[i])&&!(lines[i].includes("|")&&divider(lines[i+1])))para.push(lines[i++]);
    const p=el("p");write(p,para.join("\n"));out.append(p);
  }
  return out;
}

function welcome(){
  const project=currentProject();
  const mark=box("welcome-mark",project?icon("folder"):el("i","brand-mark"));mark.setAttribute("aria-hidden","true");
  return box("welcome",mark,el("h2","",project?.name||"어떤 일을 시작할까요?"),
    modePicker());
}

const artifactTypes = {docx:"Word 문서",xlsx:"Excel 통합 문서",pptx:"PowerPoint 슬라이드",pdf:"PDF 문서",
  html:"HTML 웹페이지",csv:"CSV 데이터",md:"Markdown 문서",txt:"텍스트",json:"JSON",py:"Python",js:"JavaScript",css:"CSS",sql:"SQL",svg:"SVG 이미지"};

function fileCheckSummary(kind, c){
  switch(kind){
    case "pptx": return "서식 수정 "+c.restyledPages+"장 · 원본 그림 "+c.preservedPictures+"개 · 노트 "+c.preservedNotes+"장 보존";
    case "docx": return [c.paragraphs+"개 단락",c.tables+"개 표",c.hyperlinks+"개 링크"].join(" · ");
    case "pdf": return c.pageCount+"페이지 · PDF 다시 열기 확인";
    case "xlsx": return c.sheetCount+"개 시트 · 통합 문서 구조 확인";
    case "csv": return c.rows+"행 × "+c.columns+"열 · CSV 인용 및 열 수 확인";
    case "json": return "JSON 구조 확인 · "+c.rootType+" · 항목 "+c.entries+"개";
    case "svg": return "SVG 구조 확인 · 그래픽 요소 "+c.elements+"개";
    case "py": case "js": return c.lines+"줄 · "+(c.syntax==="pass"?"구문 확인":c.detail);
    case "css": case "sql": return c.lines+"줄 · 괄호와 문자열 구분 확인";
    case "md": return c.lines+"줄 · 제목 "+c.headings+"개";
    case "txt": return c.lines+"줄 · "+c.characters+"자";
  }
}

function artifactCards(job){
  const list=el("div","artifact-list");
  for(const item of job.artifacts||[]){
    const args={id:job.id,name:item.name};
    const preview=window.bremenWindows?el("div","artifact-open"):button("",()=>rpc("previewArtifact",args),"artifact-open");
    if(!window.bremenWindows){
      preview.title=item.name+" 미리보기";preview.setAttribute("aria-label",preview.title);
    }
    const guide=["developmentGuide","productPlan"].includes(item.purpose);
    const details=box("artifact-name",el("strong","",item.name),
      el("small","",(artifactTypes[item.kind]||item.kind)+(item.slideCount?" · "+item.slideCount+"장":"")+" · "+(item.size<1024?item.size+" B":Math.ceil(item.size/1024)+" KB")));
    if(guide)details.append(el("small","","구현 기준 문서 · 기준 업무 #"+num(item.sourceNumber)));
    preview.append(box("artifact-icon",icon("file")),details);
    if(!window.bremenWindows)preview.append(el("small","fine","미리보기"));
    const save=button("저장",async()=>{if(await rpc("saveOneArtifact",args))toast(item.name+" 파일을 저장했습니다.");},"turn-link","download");
    save.setAttribute("aria-label",item.name+" 저장");
    const edit=button("수정",()=>{
      const t=state.threads.find(x=>x.id===job.thread);
      const prefix=item.name+" 파일을 ";
      if(job.flow?.comparison&&(!job.flow.chosen||chatData?.turns.at(-1)?.flow?.batch!==job.flow.batch)){
        chooseThread(null,{...job,project:t?.project||null},prefix);
        draft().artifactFormat=window.bremenWindows&&item.kind==="pdf"?"auto":item.kind;chooseMode("document");
      }else if(job.flow&&chatThread===job.thread){
        const d=draft();if(d.sending)return;
        if(!d.text.trim())d.text=prefix;
        d.account=["work","chatgpt"].includes(job.profileId)?"codex":job.profileId;d.artifactFormat=window.bremenWindows&&item.kind==="pdf"?"auto":item.kind;
        chooseMode("document",job);
      }else if(t?.latest===job.id)chooseThread(job.thread,null,prefix);
      else chooseThread(null,{...job,project:t?.project||null},prefix);
      const input=$("#chatInput");if(input){input.focus();input.setSelectionRange(input.value.length,input.value.length);}
    },"turn-link");
    edit.setAttribute("aria-label",item.name+" 수정 요청");
    const card=box("artifact-card",preview,box("artifact-actions",
      ...(guide?[]:[edit]),save));
    if(item.htmlChecks){
      const check=item.htmlChecks, summary=el("details","artifact-checks");
      const lines=["본문 확인","중복 ID 없음"];
      if(check.staticAnchors)lines.push("내부 이동 대상 "+check.staticAnchors+"개 확인");
      if(check.scriptsChecked)lines.push("인라인 스크립트 "+check.scriptsChecked+"개 구문 확인");
      if(check.scriptsSkipped)lines.push("Node.js 미설치로 스크립트 "+check.scriptsSkipped+"개 구문 검사 생략");
      if(check.localAssets?.length)lines.push("함께 저장할 파일 "+check.localAssets.join(", "));
      if(check.networkAssets)lines.push("외부 자원 "+check.networkAssets+"개 · 네트워크 연결 필요");
      summary.append(el("summary","","HTML 검사 결과"),el("span","",lines.join(" · ")));
      card.append(summary);
    }else if(item.fileChecks && Object.keys(item.fileChecks).length){
      const detail=fileCheckSummary(item.kind,item.fileChecks);
      if(detail)card.append(box("artifact-checks",el("small","",detail)));
    }
    list.append(card);
  }
  return list;
}

async function useNextStep(turn,step){
  if(step.action==="compare"){
    const job=await rpc("detail",{id:turn.id});
    const changes=job.stages.find(stage=>stage.originalEdit)?.draft?.edits||[];
    const table=el("table"),head=el("thead"),row=el("tr");
    for(const label of ["위치","수정 전","수정 후"])row.append(el("th","",label));
    head.append(row);table.append(head);
    const body=el("tbody");
    for(const edit of changes){
      const location=edit.block.replace(/^ppt\/slides\/slide(\d+)\.xml#/,"슬라이드 $1 · 단락 ").replace(/^word\/document\.xml#/,"본문 단락 ");
      const line=el("tr");for(const value of [location,edit.before,edit.after])line.append(el("td","",value));
      body.append(line);
    }
    table.append(body);openModal("수정 전후 비교",box("table-scroll edit-comparison",table));return;
  }
  const thread=currentThreadInfo();
  if(thread?.latest!==turn.id)chooseThread(null,{...turn,project:chatProject});
  const d=draft(),input=$("#chatInput");
  if(d.sending||!input)return;
  if(!d.text.includes(step.command))d.text=[d.text.trimEnd(),step.command].filter(Boolean).join("\n\n");
  d.mode=({development:"development",document:"document",original:"document"})[step.worker]||"question";
  d.worker=step.worker==="original"?"original":"auto";d.artifactFormat=step.format;d.messageId=null;d.error="";
  $("#workerChoice").value=d.worker;input.value=d.text;updateComposer();input.focus();
}

function workHandoff(t){
  const id=t.id,w=t.workTransfer;
  const panel=box("work-handoff");
  if(t.status==="done"){
    panel.append(el("small","fine",(w.source==="folder"?"요청 폴더에서 가져옴":"직접 붙여넣음")+" · 실행 모델과 결과 품질은 별도 확인이 필요합니다."));
    return panel;
  }
  if(t.status!=="awaiting")return panel;
  const paste=()=>{
    const text=el("textarea","work-answer");text.rows=9;text.setAttribute("aria-label","Work 답변");
    text.placeholder="ChatGPT Work의 답변을 여기에 붙여넣으세요.";
    const save=button("대화에 저장",async()=>{
      if(!text.value.trim()){text.focus();return;}
      await rpc("workReceive",{id,text:text.value});modal.close();await sync(true);
    },"primary");
    openModal("답변 가져오기",el("p","fine","파일도 있다면 먼저 요청 폴더의 output에 넣어 주세요."),text,box("actions",save));
    text.focus();
  };
  const cancel=()=>openModal("답변 기다리기 종료",el("p","","브레멘에서 이 요청의 답변을 더 이상 가져오지 않습니다. ChatGPT에서 진행 중인 작업과 저장된 폴더는 그대로 남습니다."),
    box("actions",button("돌아가기",()=>modal.close()),button("대기 종료",async()=>{await control(t,"cancel");modal.close();},"primary")));
  panel.append(el("strong","","이전 버전에서 대기하던 요청입니다"),
    el("p","","이미 받은 답변을 보관하거나 대기를 종료할 수 있습니다. 새 요청은 브레멘 안에서 처리합니다."),
    box("turn-links",button("답변 직접 붙여넣기",paste,"turn-link"),button("대기 종료",cancel,"turn-link")));
  if(w.issue)panel.append(el("p","error",w.issue));
  return panel;
}

function turnElement(t,isLast,grouped=false){
  const entry=el("article","chat-turn");entry.setAttribute("aria-label","업무 #"+num(t.number));
  const user=box("user-message",el("p","",t.command));
  if(t.attached.length)user.append(el("small","user-files","첨부 "+t.attached.map(attachmentLabel).join(" · ")));
  if(t.assignee)user.append(el("small","user-files","그룹 · "+t.assignee));
  if(t.pptDesigner)user.append(el("small","user-files","PPT 디자인 · "+t.pptDesigner));
  const explicit=(t.skills||[]).filter(s=>s.explicit);
  if(explicit.length)user.append(el("small","user-files","요청 스킬 · "+explicit.map(s=>s.name).join(", ")));
  const userLine=box("user-line",user);
  const reply=box("assistant-reply");
  const avatar=box("assistant-mark",el("i","brand-mark"));avatar.setAttribute("aria-hidden","true");
  const primary=state.jobs.some(j=>j.id===t.id&&j.primary);
  const joint=t.flow?.mode==="ideas"&&t.flow.action==="cross"&&!t.flow.pair;
  const who=box("speaker",avatar,el("strong","",t.flow?.comparison?(t.profileLabel==="Claude Code"?"Claude":t.profileLabel||familyName(t.family)):t.workTransfer?"ChatGPT Work":primary?"주 담당자":t.developmentTeam?"개발팀":joint?"Codex · Claude 상호 검토":t.flow?familyName(t.family):t.status==="done"||liveStatus(t.status)?t.assignee||"헤드오피스":"업무 상태"));
  if(t.searchNotice&&t.status==="done")who.append(el("span","state awaiting","근거 확인 필요"));
  if(t.workRole&&!t.developmentTeam)who.append(el("small","reply-model",t.workRole));
  if(t.authorModel&&!t.developmentTeam)who.append(el("small","reply-model",t.authorModel+(t.authorEffort?" · "+t.authorEffort:"")));
  if(t.clock)who.append(elapsedNode(t.clock,"명령 접수 후 "));
  reply.append(who);
  if(t.naturalAnswer&&t.searchNotice)reply.append(el("p","fine",t.searchNotice));
  if(t.workTransfer)reply.append(workHandoff(t));
  if(t.developmentTeam){
    const roster=el("ul","dev-team-roster");
    for(const task of t.developmentTeam){
      const label=teamStateName(task.state);
      const row=el("li","",task.role+" · "+familyName(task.family)+" · "+label);
      if(task.clock)row.append(elapsedNode(task.clock,"실행 "));
      if(task.reason)row.append(el("small","team-reason",task.reason));
      if(task.retry)row.append(retryRoleButton(t.id,task.id));
      roster.append(row);
    }
    reply.append(roster);
  }
  const applied=(t.skills||[]).filter(s=>s.groups.length);
  if(applied.length){
    const badges=box("skill-trace");
    for(const s of applied)badges.append(el("span","",s.name+" · "+s.groups.map(g=>state.groups[g][0]).join(", ")));
    reply.append(badges);
  }
  if(t.isolatedReview)reply.append(el("p","fine","독립 검토 · 같은 모델의 새 대화"));
  if(t.debate){
    const panel=el("details","debate-record");
    panel.dataset.debateId=t.id;
    const blind=t.blindDebate;
    panel.append(el("summary","",t.debate.length!==4?"두 모델 토론 · "+t.debate.length+" / 4 의견 저장":
      blind?(blind.legacy?"토론 기록 · 이전 의견 포함":"익명 토론 · 제안과 판단 근거 보기"):"두 모델 토론 · 독립안과 반론 보기"));
    if(blind){
      panel.append(el("p","fine",blind.legacy?"이전 방식으로 받은 의견을 보존했습니다. 재개 이후에는 작성자 표시를 가립니다.":
        "두 평가자는 작성자 표시 없이 같은 제안을 반대 순서로 읽습니다. 아래 이름은 사용자 확인용입니다."));
      if(!blind.isolated)panel.append(el("p","fine","최종 작성은 "+blind.lead+"가 맡습니다. 문체나 자료에서 작성자를 짐작할 수 있습니다."));
    }
    if(blind?.isolated){
      panel.append(el("p","fine","이전 답변에서 가져온 원문 "+(blind.sources||[]).length+"곳 · 독립 판정 "+blind.judge+" · 최종 작성 "+blind.lead));
      if(blind.sources?.length){
        const refs=el("details","debate-opinion");refs.dataset.opinion="sources";
        refs.append(el("summary","","참조한 이전 원문"));
        for(const part of blind.sources)refs.append(el("p","fine",part.source+" · "+(part.purpose==="approved"?"확정 조건":"검토 대상")+" · "+part.userWords),messageBody(part.text));
        panel.append(refs);
      }
      if(blind.decision){
        const decision=el("details","debate-opinion debate-decision");
        decision.dataset.opinion="decision";
        const heading=el("summary","","채택한 내용과 판단 근거");
        const preview=el("span","debate-point");
        inlineText(preview,blind.decision.reason.split("\n").find(s=>s.trim())||blind.decision.reason,null,new Map(),new Set(),new Map());
        heading.append(preview);decision.append(heading);
        for(const [key,title] of [["adopted","채택한 내용"],["reason","결정 근거"],["notAdopted","제외한 내용과 이유"],["openQuestions","남은 조건"]]){
          const value=blind.decision[key];
          if(value)decision.append(el("strong","",title),messageBody(value));
        }
        panel.append(decision);
      }
    }
    const order=["A","B","평가 1","평가 2"];
    const entries=blind?[...t.debate].sort((a,b)=>order.indexOf(a.alias)-order.indexOf(b.alias)):t.debate;
    for(const [index,entry] of entries.entries()){
      const opinion=el("details","debate-opinion");
      opinion.dataset.opinion=entry.alias||String(index);
      const name=entry.alias?(entry.order?entry.alias:entry.phase+" "+entry.alias)+" · "+entry.label:entry.label+" · "+entry.phase;
      const title=el("summary","",name);
      title.append(el("small","reply-model","  "+entry.model));
      if(entry.order)title.append(el("small","reply-model","  검토 순서 "+entry.order));
      if(entry.keyPoint){
        const point=el("span","debate-point");
        inlineText(point,entry.keyPoint,null,new Map(),new Set(),new Map());
        title.append(point);
      }
      // Opinions are suggestions. Only the final answer can resolve its saved files and citations.
      opinion.append(title,messageBody(entry.text));
      panel.append(opinion);
    }
    reply.append(panel);
  }
  if(t.publicQuery)reply.append(el("p","fine","별도 공개 검색어 · "+t.publicQuery));
  if(t.folderReport){
    const report=t.folderReport;
    const line=box("folder-result",el("p",["partial","conflict"].includes(report.state)?"folder-warning":"fine",report.message));
    const paths=[...(report.written||[]).map(n=>"저장 · "+n),...(report.preserved||[]).map(n=>"삭제 보류 · "+n),...(report.skipped||[]).map(n=>"미반영 · "+n)];
    if(paths.length){
      const list=el("details");list.append(el("summary","","파일 목록"),...paths.map(n=>el("div","",n)));line.append(list);
    }
    reply.append(line);
  }
  if(!t.folderReport&&t.workCopyEditable!=null&&(t.fileCount||t.workCopyEditable||t.flow?.mode==="development"))reply.append(el("p","fine",t.workCopyEditable?"작업 사본 수정 허용":"작업 사본 읽기 전용"));
  if(t.screenReview)reply.append(screenReviewLink(t.id,t.screenReview));
  if(t.milestoneReview)reply.append(milestonePanel(t.milestoneReview));
  if(t.supportCount!=null)reply.append(el("p","fine",t.supportUnavailable||
    (t.supportCount?"지원 작업 "+t.supportCount+"건 · 업무 상세에서 결과 확인":"지원 허용 · 주 에이전트 단독 진행")));
  if(t.status==="done"){
    const marker="\n\n## 실행기가 확인한 결과\n";
    const split=primary&&t.testSummary&&t.testSummary!=="기록 없음"?t.result.lastIndexOf(marker):-1;
    reply.append(messageBody(split<0?t.result:t.result.slice(0,split),t.id,t.evidence,t.filePaths));
    if(split>=0){
      const checks=el("details","check-evidence");
      checks.append(el("summary","","자동 검사   "+t.testSummary),messageBody(t.result.slice(split+marker.length),t.id,t.evidence,t.filePaths));
      reply.append(checks);
    }
  }
  else if(liveStatus(t.status)){
    const workers=state.active.filter(a=>a.job===t.id);
    const text=t.evidence?.status==="searching"?"헤드오피스 · 공개 웹 자료 검색 중":
        workers.length?workers.map(a=>(a.team||state.groups[a.group][0])+" · "+a.agent+" "+(a.phase==="reviewer"?"검토 중":"작성 중")).join(" / "):"업무 배정을 기다리고 있습니다.";
    const job=state.jobs.find(j=>j.id===t.id);
    if(job)reply.append(workProgress(job,workers));
    else reply.append(box("in-progress",el("i","activity-dot"),el("span","",text)));
    const preview=workers.find(a=>a.preview)?.preview;
    if(preview)reply.append(el("p","stream-draft",preview));
  }else if(!t.workTransfer||t.status!=="awaiting"){
    reply.append(el("p","turn-notice",t.error||statuses[t.status]));
  }
  if(t.savedChanges&&["paused","blocked","failed"].includes(t.status)){
    reply.append(el("p","fine","초안 변경 "+t.savedChanges+"개가 저장되어 있습니다."));
  }
  if(t.artifacts?.length)reply.append(artifactCards({...t,thread:chatThread}));
  if(t.handoffName){
    const args={id:t.id,name:t.handoffName};
    reply.append(box("turn-links",...(window.bremenWindows?[]:[button(t.handoffName+" · 개발 인계 기록",()=>rpc("previewArtifact",args),"turn-link","file")]),
      button("인계 문서 저장",()=>rpc("saveOneArtifact",args),"turn-link","download")));
  }
  const roleNames=[...new Set([...(t.appliedSkills||[]),...(t.appliedRecommendations||[])])].filter(name=>!applied.some(s=>s.name===name));
  if(roleNames.length&&!primary)reply.append(el("small","fine","역할 스킬 · "+roleNames.join(", ")));
  const design=roleNames.filter(name=>["Unslop","UI UX Pro Max"].includes(name));
  if(design.length)reply.append(el("small","design-trace","화면 설계에 적용 · "+design.join(", ")));
  for(const request of (state.mcpApprovals||[]).filter(p=>p.job===t.id))reply.append(mcpApprovalButton(request));
  if(t.evidence?.coverage)reply.append(el("p","notice spaced",t.evidence.coverage));
  const panel=sourcePanel(t.id,t.evidence);if(panel)reply.append(panel);
  const links=box("turn-links");
  for(const f of t.htmlPreviews||[])links.append(htmlPreviewButton(t,f));
  if(state.jobs.find(j=>j.id===t.id)?.approvals)links.append(button("승인 요청 확인",()=>openJob(t.id),"turn-link decision-link","review"));
  links.append(button("업무 #"+num(t.number),()=>openJob(t.id),"turn-link","list"));
  if(t.status==="done"&&primary)
    links.append(button("결과 확인 기록",async()=>inspectionForm(await rpc("detail",{id:t.id})),"turn-link"));
  if(t.integrationDraft)links.append(savedDraftCheckButton(t,"turn-link"),button("검증 중인 소스 ZIP 저장",()=>rpc("saveArtifact",{id:t.id,number:num(t.number)}),"turn-link","download"));
  if(t.status==="done"&&t.desktopApp)links.append(desktopSaveButton(t,"turn-link"));
  if(t.status==="done"&&(t.fileCount||t.artifacts?.length>1))links.append(button(t.desktopApp?"소스와 기록 저장":t.artifacts?.length?"전체 ZIP 저장":"산출물 저장",async()=>{
    if(await rpc("saveArtifact",{id:t.id,number:num(t.number)}))toast("산출물을 저장했습니다.");
  },"turn-link","download"));
  if(t.flow?.pair&&liveStatus(t.status)){
    links.append(button(familyName(t.family)+" 일시정지",()=>control(t,"pause"),"turn-link","stop"));
  }
  if((isLast||t.flow)&&["paused","blocked","failed"].includes(t.status)){
    let label=primary?"업무 재개":joint?"상호 검토 이어가기":t.flow?"이 모델만 재시도":"업무 재개";
    if(t.savedChanges)label="저장한 초안에서 재개";
    if(t.developmentTeam)label="미완료 역할부터 재개";
    if(t.resumeWithTeam)label="개발팀으로 이어서 구현";
    if(t.flow?.pair&&t.status==="paused")label=familyName(t.family)+" 재개";
    if(t.retryTests)label="저장된 초안으로 테스트 재실행";
    if(t.needsTestPackages)links.append(testPackagesButton(t));
    if(t.unconfirmedTools?.length)label="외부 작업 확인 후 재개";
    links.append(button(label,()=>t.flow&&!t.unconfirmedTools?.length?control(t,"resume"):resumeForm(t),"turn-link","refresh"));
    if(t.status!=="failed")links.append(button("업무 종료",()=>confirmCancel(t),"turn-link"));
  }
  if(t.status==="cancelled")links.append(button("명령 다시 쓰기",()=>{
    const input=$("#chatInput");
    input.value=[input.value.trimEnd(),t.command].filter(Boolean).join("\n\n");
    input.dispatchEvent(new Event("input"));input.focus();
  },"turn-link","refresh"));
  reply.append(links);
  if(isLast&&t.nextSteps?.length){
    const steps=box("next-steps",el("span","","이어서 할 일"));
    for(const step of t.nextSteps)steps.append(button(step.label,()=>useNextStep(t,step),"example"));
    reply.append(steps);
  }
  if(!grouped)entry.append(userLine);
  entry.append(reply);return entry;
}

function adoptAnswer(turn){
  const thread=chatThread,prior=chatData?.selection;
  const note=el("textarea");note.rows=3;note.placeholder="예: 자유 이동 채택, 웹캠 인식 보류";
  if(prior?.job===turn.id)note.value=prior.note;
  const save=button("이 안 채택",async()=>{
    await rpc("selectAnswer",{thread,job:turn.id,note:note.value});
    modal.close();if(chatThread===thread){await fetchConversation();toast("다음 작업에 사용할 안을 저장했습니다.");}
  },"primary");
  openModal(familyName(turn.family)+" 안 채택",field("추가 결정 · 선택 사항",note),save);
}
async function chooseComparison(row){
  const thread=chatThread;
  await rpc("selectAnswer",{thread,job:row.id,note:""});
  if(thread!==chatThread)return;
  const d=draft();d.target=null;d.messageId=null;d.error="";
  await fetchConversation();
  if(thread===chatThread){toast("이 답변을 기준으로 이어갑니다.");$("#chatInput")?.focus();}
}
function publishComparison(row){
  const thread=chatThread;
  openModal("채택한 변경을 연결 폴더에 반영",
    el("p","","이 사본에서 만든 파일과 수정한 파일을 저장합니다. 기존 파일은 백업하며 비교를 시작한 뒤 변경된 파일은 덮어쓰지 않습니다."),
    button("폴더에 반영",async()=>{
      const report=await rpc("publishComparison",{thread,job:row.id});
      modal.close();toast(report.message);if(chatThread===thread)await fetchConversation();
    },"primary"));
}
function roundElement(rows,selection){
  const t=rows[0], f=t.flow, note=selection?.note;
  const round=el("article","chat-turn flow-round");
  const title=({cross:f.mode==="ideas"&&!f.pair?"상호 검토 · 최종 기획안":"상호 검토 · 개선안",merge:"통합안",codeReview:"두 모델 코드 리뷰"})[f.action]||chatModes[f.mode].name;
  const prompt=box("user-message",el("small","flow-kind",f.comparison?title+" · 답변 비교":title),el("p","",t.command));
  if(f.extraExchange!==undefined && t.status==="done"){
    prompt.append(el("small","user-files",f.extraExchange?"기본 공방 1회 · 추가 공방 1회 · 최종 정리":"기본 공방 1회 · 최종 정리"));
  }else if(f.extraExchange){
    prompt.append(el("small","user-files","핵심 이견 · 추가 공방 배정"));
  }
  if(t.attached.length)prompt.append(el("small","user-files","첨부 "+t.attached.map(attachmentLabel).join(" · ")));
  if(f.selection?.job){
    const basis=chatData.turns.find(v=>v.id===f.selection.job);
    if(basis)prompt.append(el("small","user-files","기준 #"+num(basis.number)+(f.selection.note?" · "+f.selection.note:"")));
  }
  round.append(box("user-line",prompt));
  const grid=el("div",rows.length>1?"flow-grid paired":"flow-grid");
  if(f.comparison){
    grid.classList.add("answer-comparison");
    grid.setAttribute("aria-label","모델별 독립 답변");
    if(rows.length===3)grid.classList.add("three");
  }
  for(const row of rows){
    const card=turnElement(row,true,true);card.className="flow-answer";
    if(row.status==="done"){
      if(f.comparison){
        const chosen=!!row.flow.chosen,latest=chatData.turns.at(-1)?.flow?.batch===f.batch;
        const actions=el("div","flow-actions compare-actions");
        card.classList.toggle("chosen",chosen);
        if(chosen)actions.append(el("strong","chosen-label","채택한 답변"));
        else if(latest)actions.append(button("이 답변 채택",()=>chooseComparison(row),"secondary"));
        if(!latest)actions.append(button("새 대화로 이어가기",()=>chooseThread(null,{...row,project:chatProject}),"turn-link"));
        if(chosen&&row.folderReport?.state==="candidate")actions.append(button("폴더에 반영",()=>publishComparison(row),"secondary"));
        card.append(actions);grid.append(card);continue;
      }
      const chosen=selection?.job===row.id;
      const actions=box("flow-actions",button(chosen?"채택됨 · 결정 편집":"이 안 채택",()=>adoptAnswer(row),chosen?"flow-chosen":"turn-link"));
      if(f.mode!=="development"||f.action==="codeReview")actions.append(button("개발로 이어가기",()=>chooseMode("development",row),"turn-link"));
      if(f.mode!=="document")actions.append(button("자료 제작으로 이어가기",()=>chooseMode("document",row),"turn-link"));
      if(f.pair||chosen)card.append(actions);
      else{
        const more=el("details","follow-options");
        more.append(el("summary","","추가 작업"),actions);card.append(more);
      }
      if(chosen&&note)card.append(el("p","decision-note",note));
    }
    grid.append(card);
  }
  round.append(grid);
  if(f.comparison&&chatData.turns.at(-1)?.flow?.batch===f.batch&&rows.some(r=>r.status==="done")){
    const hint=box("comparison-hint");
    if(f.useAll)hint.append(el("small","fine","다음 요청에서 모든 답변을 참고합니다. 작업 사본은 합치지 않습니다."));
    else{
      if(!rows.some(r=>r.flow.chosen))hint.append(el("small","fine","이어갈 답변을 선택하세요. 모든 답변은 여기에 남습니다."));
      if(rows.filter(r=>r.status==="done").length>1&&rows.every(r=>["done","cancelled","failed"].includes(r.status)))hint.append(button("모두 참고",async()=>{
        const thread=chatThread;
        await rpc("useAllAnswers",{thread,batch:f.batch});
        if(thread===chatThread){
          const d=draft();d.target=null;d.error="";d.messageId=null;
          await fetchConversation();$("#chatInput")?.focus();
        }
      },"turn-link"));
    }
    round.append(hint);
  }
  if(f.pair&&!f.comparison)round.append(el("p","fine","이전 비교 결과입니다. 원하는 답변을 채택하고 새 요청으로 이어갈 수 있습니다."));
  return round;
}

function paintTranscript(){
  const log=$("#chatLog");if(!log)return;
  const nearBottom=log.scrollHeight-log.clientHeight-log.scrollTop<85||log.dataset.fresh==="1";
  const turns=chatData?.turns||[];
  if(!chatThread){
    const stamp=JSON.stringify([chatProject,currentProject()?.name,activeMode()]);
    if(log.welcomeStamp!==stamp||!log.querySelector(".welcome")){
      log.replaceChildren(welcome());log.welcomeStamp=stamp;
    }
  }
  else if(turns.length){
    if(!log.querySelector(".chat-turn"))log.replaceChildren();
    const rounds=new Map();
    for(const t of turns){
      const key=t.flow?.batch||t.id;
      if(!rounds.has(key))rounds.set(key,[]);
      rounds.get(key).push(t);
    }
    Array.from(rounds.values()).forEach((rows,i)=>{
      const last=i===rounds.size-1,t=rows[0],ids=new Set(rows.map(row=>row.id));
      const active=state.active.filter(a=>ids.has(a.job)).map(a=>[a.stage,a.agent,a.phase,a.progress,a.preview]);
      const pending=(state.mcpApprovals||[]).filter(p=>ids.has(p.job)).map(p=>p.id);
      const steps=state.jobs.filter(j=>ids.has(j.id)).map(j=>[j.approvals,j.steps,j.retryAt]);
      const signature=JSON.stringify([pending,steps,rows,chatData.selection,officeMode,last,active,chatData.turns.at(-1)?.flow?.batch]);
      const old=log.children[i];
      if(old?.turnSignature===signature)return;
      const node=t.flow?roundElement(rows,chatData.selection):turnElement(t,last);node.turnSignature=signature;
      const prior=old?.querySelector(".debate-record"),next=node.querySelector(".debate-record");
      if(prior&&next&&prior.dataset.debateId===next.dataset.debateId){
        next.open=prior.open;
        const expanded=new Set([...prior.querySelectorAll(".debate-opinion")].filter(el=>el.open).map(el=>el.dataset.opinion));
        next.querySelectorAll(".debate-opinion").forEach(el=>{el.open=expanded.has(el.dataset.opinion);});
      }
      if(old)old.replaceWith(node);else log.append(node);
    });
    while(log.children.length>rounds.size)log.lastChild.remove();
  }else{
    log.replaceChildren(el("p","chat-loading","대화를 불러오고 있습니다."));
  }
  if(nearBottom){
    log.scrollTop=log.scrollHeight;
    if(turns.length)log.dataset.fresh="0";
  }
  updateComposer();window.refreshStudio?.();
}

async function fetchConversation(){
  if(!chatThread)return;
  const id=chatThread, serial=++fetchSerial;
  try{
    const data=await rpc("conversation",{id});
    if(serial!==fetchSerial||page!=="chat"||chatThread!==id)return;
    chatData=data; paintTranscript();
  }catch(e){
    if(serial===fetchSerial&&page==="chat")showError(e);
  }
}

function attachmentLabel(name){
  return name.replace(/(\.(?:pptx|docx|xlsx|pdf))\.txt$/i,"$1");
}

function editChatAttachments(operation){
  const key=draftKey(),d=draft();
  if(d.sending)return Promise.resolve();
  d.importing=(d.importing||0)+1;
  const prior=d.attachmentWork||Promise.resolve();
  const task=prior.then(async()=>{
    if(chatDrafts.get(key)!==d)return;
    d.error="";
    try{await operation(d);}
    catch(e){d.error=e.message||String(e);}
    finally{
      if(chatDrafts.get(key)!==d&&d.attachment)await rpc("discardImport",{key:d.attachment.key});
    }
  }).finally(()=>{
    d.importing--;
    if(!d.importing)delete d.attachmentWork;
    if(page==="chat"&&draftKey()===key)updateComposer();
  });
  d.attachmentWork=task;
  if(page==="chat"&&draftKey()===key)updateComposer();
  return task;
}

async function acceptChatImport(d,result){
  if(!result)return;
  if(result.files.length){d.attachment=result;d.messageId=null;}
  else{await rpc("discardImport",{key:result.key});}
  if(result.skipped||!result.files.length)d.error="지원하지 않는 파일은 첨부에서 제외했습니다.";
}

function pickAttachment(){
  return editChatAttachments(async d=>acceptChatImport(d,await rpc("chooseSources",{attachment:d.attachment?.key||null})));
}

function readDroppedFile(file){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.slice(reader.result.indexOf(",")+1));
    reader.onerror=()=>reject(new Error(file.name+" 파일을 읽지 못했습니다."));
    reader.onabort=reader.onerror;
    reader.readAsDataURL(file);
  });
}

function enableChatDrop(pane){
  const fileDrag=e=>Array.from(e.dataTransfer?.types||[]).includes("Files");
  let depth=0;
  const clear=()=>{depth=0;pane.classList.remove("file-drag-over");};
  pane.addEventListener("dragenter",e=>{
    if(!fileDrag(e))return;
    e.preventDefault();depth++;
    if(!draft().sending)pane.classList.add("file-drag-over");
  });
  pane.addEventListener("dragover",e=>{
    if(fileDrag(e)){e.preventDefault();e.dataTransfer.dropEffect=draft().sending?"none":"copy";}
  });
  pane.addEventListener("dragleave",()=>{if(--depth<=0)clear();});
  pane.addEventListener("drop",e=>{
    clear();
    if(!fileDrag(e))return;
    e.preventDefault();e.stopPropagation();
    const files=Array.from(e.dataTransfer.files);
    const folders=new Set(Array.from(e.dataTransfer.items||[]).map(i=>i.webkitGetAsEntry?.()).filter(i=>i?.isDirectory).map(i=>i.name));
    return editChatAttachments(async d=>{
      const errors=[];
      if(folders.size||!files.length)errors.push("폴더는 첨부 버튼에서 선택해 주세요.");
      for(const file of files){
        if(folders.has(file.name))continue;
        try{
          if(file.size>25000000)throw new Error(file.name+" 파일이 첨부 용량 한도를 넘습니다.");
          const content=await readDroppedFile(file);
          const imported=await rpc("importDroppedFile",{name:file.name,content,attachment:d.attachment?.key||null});
          await acceptChatImport(d,imported);
          if(imported.skipped)errors.push(file.name+" · 지원하지 않는 파일입니다.");
        }catch(err){errors.push(err.message||String(err));}
      }
      d.error=errors.join(" / ");
    });
  });
}

function newMessageId(){
  return Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
}
async function sendChat(){
  const key=draftKey(), d=draft(), text=d.text.trim();
  const project=chatProject, original=d.text;
  const mode=activeMode();
  if(d.sending||d.importing||!text||$("#chatAction")?.disabled)return;
  const designer=canDesignPpt(d)?d.pptDesigner:null;
  if(designer&&!pptDesigners().some(([id])=>id===designer)){
    d.error="PPT 디자인 담당자가 변경되었습니다. 다시 선택해 주세요.";updateComposer();return;
  }
  if(unavailableRole(d.workRole)){
    d.error="직무가 변경되었습니다. 새 직무를 선택해 주세요.";updateComposer();return;
  }
  if($("#debateChoice")?.getAttribute?.("aria-invalid")==="true"){
    d.error=$("#collaborationChoice").dataset.peerHint||"협업 방식과 계정을 확인해 주세요.";updateComposer();return;
  }
  const direct=mode==="question"&&!d.compareAccounts&&!d.isolatedReview&&!d.debateAccount&&!d.publicQuery?.trim()&&(!d.editPermission||d.editPermission==="auto")&&!d.delivery&&!designer&&!d.workRole&&!d.mcpServers&&(!d.worker||d.worker==="auto")&&!d.attachment&&!d.skills.length&&!(d.projectFiles||[]).length&&d.artifactFormat==="auto";
  if(typeof chatServiceCommand==="function"&&await chatServiceCommand(text,direct)){
    if(draftKey()===key&&d.text===original){d.text="";d.messageId=null;if($("#chatInput")){$("#chatInput").value="";updateComposer();}}
    return;
  }
  // Service checks can yield to navigation. Leave the original draft in its
  // own composer if the destination or input changed before submission.
  if(draftKey()!==key||chatProject!==project||chatDrafts.get(key)!==d||d.text!==original||d.sending){
    if(!d.sending&&chatDrafts.get(key)===d){
      d.error="전송 전에 대화나 내용이 바뀌어 초안을 남겼습니다. 확인 후 다시 보내 주세요.";
      if(page==="chat"&&draftKey()===key)updateComposer();
    }
    return;
  }
  if($("#debateChoice")?.getAttribute?.("aria-invalid")==="true"){d.error="협업 방식과 계정을 확인해 주세요.";updateComposer();return;}
  if($("#finalReview")?.getAttribute?.("aria-invalid")==="true"){d.error="최종 검토 계정을 다시 선택해 주세요.";updateComposer();return;}
  if($("#requestScope")?.getAttribute?.("aria-invalid")==="true"){d.error="실행할 계정을 다시 선택해 주세요.";updateComposer();return;}
  d.sending=true;d.error="";d.messageId=d.messageId||newMessageId();updateComposer();
  try{
    const useFolder=$("#linkedFolder")?.dataset?.grant||false;
    const result=await rpc("primarySend",{useFolder,command:d.text,thread:chatThread,sourceJob:branchSource?.id||null,project:chatProject,skills:d.skills,
                           mode,compare:false,compareAccounts:d.compareAccounts||[],designGuides:d.designGuides||"auto",delivery:d.delivery||null,
                           support:d.devHelp?"auto":"off",milestoneReview:d.finalReview?"final":"off",reviewAccount:d.finalReview&&d.finalReview!=="self"?d.finalReview:null,
                           isolatedReview:!!d.isolatedReview,target:d.target||null,debateAccount:d.debateAccount||null,publicQuery:d.publicQuery?.trim()||"",editPermission:d.editPermission||"auto",
                           messageId:d.messageId,attachment:d.attachment?.key||null,projectFiles:d.projectFiles||[],searchMode:d.searchMode,artifactFormat:d.artifactFormat, pptStyle:d.artifactFormat==="pptx"?(d.pptStyle||"auto"):"auto",pptDesigner:designer||null,worker:d.worker||"auto",workRole:d.workRole||null,mcpServers:d.mcpServers??null,account:d.account||$("#requestScope")?.dataset?.resolved||null,channel:"chat"});
    chatDrafts.delete(key);
    if(page==="chat"&&draftKey()===key){
      chatThread=result.thread;branchSource=null;chatViewKey=null;chatData=null;goto("chat");
      const next=draft();next.mode=mode;next.account=d.compareAccounts?null:d.account;next.useFolder=d.useFolder;
      updateComposer();
      $("#chatInput")?.focus();
    }
    await sync(true);
  }catch(e){
    d.error=e.message;
  }finally{
    d.sending=false;if(page==="chat")updateComposer();
  }
}
function pausableModels(thread){
  if(!thread?.activeJob)return [];
  const active=state.jobs.find(j=>j.id===thread.activeJob);
  if(!active?.desk?.batch)return [];
  return state.jobs.filter(j=>j.thread===thread.id&&j.desk?.batch===active.desk.batch&&liveStatus(j.status))
    .sort((a,b)=>a.number-b.number);
}
async function pauseChatWork(thread){
  const models=pausableModels(thread);
  if(models.length<2){
    await control({id:models[0]?.id||thread.activeJob||thread.latest},"pause");
    return;
  }
  openModal("일시정지할 모델 선택",...models.map(job=>button(familyName(job.desk.family)+" 일시정지",async()=>{
    await control(job,"pause");
    modal.close();
  })));
}
function connectedForWork(p,routing){
  return workFamily(p)&&!lockedService(p)&&!p.health?.billingNote&&(!routing?.connected||routing.connected.includes(p.id));
}
function collaborationPeers(lead,profiles,routing){
  if(privateContext()||!connectedForWork(lead,routing))return [];
  return profiles.filter(p=>p.kind!==lead.kind&&connectedForWork(p,routing));
}
function collaborationKind(d){
  return d.collaboration||(d.compareAccounts?"compare":d.debateAccount?"debate":d.isolatedReview?"review":"");
}
function syncCollaboration(d,profile,profiles,routing,send,pause){
  const control=$("#collaborationChoice"),peer=$("#debateChoice"),confirm=$("#confirmPeer");
  const others=collaborationPeers(profile,profiles,routing);
  const debateLead=(!d.account&&!projectAuthor()&&profiles.find(p=>p.id===routing?.automatic?.debate&&p.kind==="codex"&&connectedForWork(p,routing)))||profile;
  const debatePeers=debateLead===profile?others:collaborationPeers(debateLead,profiles,routing);
  const review=!privateContext()&&workFamily(profile)&&(!d.worker||d.worker==="auto")&&d.artifactFormat==="auto"&&d.editPermission!=="write";
  const kind=collaborationKind(d),shared=kind==="compare"||kind==="debate";
  const modes=[["","단독",true],["compare","답변 비교",!!others.length],["debate","토론",!!debatePeers.length],["review","독립 검토",review]];
  function options(node,rows){
    const mark=JSON.stringify(rows);
    if(node.dataset.stamp===mark)return;
    node.replaceChildren(...rows.map(([key,name,enabled=true])=>{
      const opt=el("option","",name);opt.value=key;opt.disabled=!enabled;return opt;
    }));
    node.dataset.stamp=mark;
  }
  options(control,modes);
  control.value=kind;
  control.dataset.debateLead=debateLead?.id||"";
  control.title=others.length?"이번 요청의 협업 방식":"답변 비교와 토론에는 서로 다른 서비스의 연결된 구독 두 개가 필요합니다.";
  control.hidden=!kind&&!review&&!others.length&&!debatePeers.length;control.disabled=!!d.sending;
  // Never silently redirect a drafted request if its selected account disconnects.
  if(shared&&!d.compareAccounts?.length&&!d.debateAccount&&others.length===1&&!d.sending){
    if(kind==="compare")d.compareAccounts=[others[0].id];
    else d.debateAccount=others[0].id;
    d.messageId=null;
  }
  // Explicit combinations avoid including a newly connected account without consent.
  const sets=others.map(p=>[p]);
  if(kind==="compare"){
    for(const a of others)for(const b of others)if(a.kind<b.kind)sets.push([a,b]);
  }
  const rows=sets.map(group=>[kind==="compare"?JSON.stringify(group.map(p=>p.id)):group[0].id,
    group.map(p=>p.label).join(" + ")]);
  const value=kind==="compare"?(d.compareAccounts?.length?JSON.stringify(d.compareAccounts):""):d.debateAccount||"";
  const valid=kind==="review"?review:!shared||rows.some(([id])=>id===value);
  if(shared&&!valid)rows.unshift(["",value?"상대 다시 선택":"상대 선택",false]);
  options(peer,rows);peer.value=valid?value:"";
  peer.hidden=!shared||others.length<2;peer.disabled=!!d.sending;
  confirm.hidden=!shared||valid||others.length!==1;confirm.disabled=!!d.sending;
  confirm.dataset.peer=confirm.hidden?"":others[0].id;
  confirm.textContent=confirm.hidden?"":others[0].label+" 선택";
  const hint=!others.length?"함께 사용할 수 있는 다른 서비스의 계정이 없습니다. 단독으로 바꾸거나 계정 연결을 확인해 주세요.":
    others.length===1?"사용 가능한 상대가 바뀌었습니다. 새 상대를 확인해 주세요.":"함께 사용할 상대를 선택해 주세요.";
  control.dataset.peerHint=shared&&!valid?hint:"";
  peer.title=kind==="compare"?"함께 비교할 계정":"토론 상대";
  peer.setAttribute("aria-label",peer.title);
  peer.setAttribute("aria-invalid",String(!valid));control.setAttribute("aria-invalid",String(!valid));
  if(!valid&&!pause)send.disabled=true;
}

function updateComposer(){
  const input=$("#chatInput");if(!input)return;
  const d=draft(), current=currentThreadInfo(), running=liveStatus(current?.status);
  const waitingForWork=current?.status==="awaiting"&&state.jobs?.some(j=>j.thread===chatThread&&j.workTransfer&&j.status==="awaiting");
  input.readOnly=d.sending;
  input.rows=Math.min(6,Math.max(2,input.value.split("\n").length));
  const send=$("#chatAction");
  const pause=running&&!d.text.trim();
  const models=pause?pausableModels(current):[];
  let action=pause?"업무 일시정지":"메시지 보내기";
  if(models.length===1)action=(models[0].desk.jointReview?"상호 검토":familyName(models[0].desk.family))+" 일시정지";
  if(models.length>1)action="일시정지할 모델 선택";
  send.replaceChildren(icon(pause?"stop":"send"));send.title=action;send.setAttribute("aria-label",action);
  send.disabled=Boolean(waitingForWork)||Boolean(d.importing)||d.sending||(!pause&&(!d.text.trim()||unavailableRole(d.workRole)));
  $("#workerChoice").disabled=d.sending;
  syncAssignee();
  const selection=$(".composer-selection");
  if(selection)selection.textContent=d.workRole?$("#assigneeChoice").selectedOptions?.[0]?.textContent||"":"";
  const mode=activeMode();
  const linked=$("#linkedFolder"),folder=currentProject();
  if(linked){
    linked.hidden=!folder?.folderId;linked.disabled=d.sending;
    const use=d.useFolder??(mode==="development");
    linked.dataset.grant=(use&&folder?.folderId)||"";
    linked.setAttribute("aria-pressed",String(!!use));
    linked.textContent=(use?"폴더 사용 · ":"폴더 사용 안 함 · ")+(folder?.folderName||"");
    linked.title="이번 요청에 연결한 폴더를 사용합니다. 읽기 전용이면 저장하지 않습니다.";
  }
  for(const id of ["workerChoice","artifactFormat"]){
    const wrapper=$("#"+id)?.parentElement;if(wrapper)wrapper.hidden=mode!=="document";
  }
  const style=$("#pptStyleField");if(style)style.hidden=mode!=="document"||d.artifactFormat!=="pptx";
  const modeChoice=$("#flowMode");
  if(modeChoice){modeChoice.value=mode;modeChoice.disabled=d.sending;}
  const basis=$("#flowBasis");
  if(basis){
    const id=d.target||chatData?.selection?.job,turn=id&&chatData?.turns.find(row=>row.id===id);
    basis.hidden=!turn;basis.textContent=turn?"기준 #"+num(turn.number)+" · "+(familyName(turn.family)||turn.profileLabel):"";
  }
  const route=$("#requestScope"),localRoute=state.organization?.active&&state.organization.privacy==="local";
  const taskKey=mode==="question"?"web":mode,routing=state.settings?.routing;
  const saved=projectAuthor()||state.settings?.taskAccounts?.[taskKey]?.primary||routing?.automatic?.[taskKey]||state.settings?.provider||"codex";
  const prior=chatData?.turns?.at(-1)?.flow?.useAll?null:chatData?.turns?.slice().reverse().find(t=>t.status==="done"&&(!t.flow?.comparison||t.flow.chosen));
  const oldId=prior?.profileId==="chatgpt"?"codex":prior?.profileId;
  const inherited=prior?.flow?.mode===mode&&state.profiles?.some(p=>p.id===oldId&&(!routing?.connected?.length||routing.connected.includes(oldId)||["ollama","gemini"].includes(p.kind)))?oldId:null;
  const automatic=localRoute?"ollama":d.debateLead||projectAuthor()||inherited||saved;
  const profiles=(state.profiles||[]).filter(p=>p.kind!=="chatgpt"&&!lockedService(p)&&(!localRoute||p.kind==="ollama"));
  const defaultId=automatic==="chatgpt"?"codex":automatic;
  const automaticProfile=profiles.find(p=>p.id===defaultId);
  if(d.account==="chatgpt")d.account="codex";
  const profile=profiles.find(p=>p.id===(d.account||defaultId));
  if(route){
    const options=profiles.map(p=>[p.id===defaultId?"":p.id,p.label]);
    route.dataset.resolved=profile?.id||"";route.dataset.optionsDefault=defaultId;
    if(!automaticProfile)options.unshift(["","기본 계정 확인 필요"]);
    const value=d.account===defaultId?"":d.account||"";
    const valid=Boolean(profile);
    if(!valid&&value)options.push([value,"계정을 다시 선택하세요"]);
    if(!localRoute){
      for(const p of [...(state.profiles||[]),...(state.loginProfiles||[])]){
        if(!["gemini","cursor"].includes(p.kind)||!lockedService(p)||p.isolated)continue;
        const why=p.kind==="cursor"?"구독 전용 확인 불가":p.health?.state==="ready"?"구독 확인 필요":profileState(p);
        options.push(["locked:"+p.id,familyName(p.kind)+" · "+why,true,p.health?.billingNote||why]);
      }
    }
    const stamp=JSON.stringify(options);
    if(route.dataset.options!==stamp){
      route.replaceChildren(...options.map(([id,name,disabled,title])=>{
        const o=el("option","",name);o.value=id;o.disabled=!!disabled;if(title)o.title=title;return o;
      }));
      route.dataset.options=stamp;
    }
    route.value=value;route.disabled=d.sending||options.length===1;
    route.title="이번 업무를 맡길 계정";
    // Size the closed control to its label, independently of unavailable services' explanations.
    const label=profile?.label||"계정 다시 선택";
    if(route.style)route.style.width=Math.min(205,Math.max(82,38+Array.from(label).reduce((n,c)=>n+(c.charCodeAt(0)>255?14:8),0)))+"px";
    if(!valid&&!pause)send.disabled=true;
    route.setAttribute("aria-invalid",String(!valid));
  }
  const debate=$("#debateChoice"),query=$("#publicQuery"),edit=$("#editPermission");
  if(debate)syncCollaboration(d,profile,profiles,routing,send,pause);
  const debating=collaborationKind(d)==="debate";
  const advanced=$("#devOptions");
  if(advanced){
    const eligible=!d.compareAccounts&&!d.isolatedReview&&mode==="development"&&workFamily(profile)&&!privateContext()&&(!d.worker||["auto","development"].includes(d.worker))&&d.artifactFormat==="auto"&&d.editPermission!=="read";
    const help=$("#devHelp"),review=$("#finalReview"),canHelp=eligible&&profile.kind==="codex";
    if(!canHelp&&d.devHelp){d.devHelp=false;d.messageId=null;}
    help.parentNode.hidden=!canHelp;help.checked=!!d.devHelp;help.disabled=!!d.sending;
    if((!eligible||debating)&&d.finalReview){d.finalReview="";d.messageId=null;}
    advanced.hidden=!eligible||Boolean(debating&&!canHelp);
    review.parentNode.hidden=debating;
    const peers=collaborationPeers(profile,profiles,routing);
    const choices=[["","사용 안 함"],...peers.map(p=>[p.id,p.label+" 교차 검토"]),["self","같은 모델 · 새 대화"]];
    const valid=!d.finalReview||choices.some(([id])=>id===d.finalReview);
    if(!valid)choices.push([d.finalReview,"검토 계정 재선택"]);
    const stamp=JSON.stringify(choices);
    if(review.dataset.stamp!==stamp){
      review.replaceChildren(...choices.map(([id,name])=>{const o=el("option","",name);o.value=id;return o;}));
      review.dataset.stamp=stamp;
    }
    review.value=d.finalReview||"";review.disabled=!!d.sending;
    review.setAttribute("aria-invalid",String(!valid));
    if(!valid&&!pause)send.disabled=true;
  }
  if(query){query.disabled=!!d.sending;if(query.value!==(d.publicQuery||""))query.value=d.publicQuery||"";}
  if(edit){edit.disabled=!!d.sending;edit.value=d.editPermission||"auto";}
  const peers=d.compareAccounts||(d.debateAccount?[d.debateAccount]:[]);
  const names=[profile?.label,...peers.map(id=>profiles.find(p=>p.id===id)?.label)].filter(Boolean);
  const invalidCollaboration=debate?.getAttribute("aria-invalid")==="true";
  if(profile&&!pause){
    const reviewer=profiles.find(p=>p.id===d.finalReview)?.label;
    if(invalidCollaboration)send.title="협업 방식과 계정을 확인해 주세요";
    else if(d.compareAccounts)send.title=names.join(" · ")+"에 보내고 답변 비교";
    else if(d.debateAccount)send.title=names.join(" · ")+"에 보내고 토론";
    else if(d.isolatedReview)send.title=profile.label+"에 독립 검토 요청";
    else if(reviewer)send.title=profile.label+"에 보내고 "+reviewer+"에 최종 검토 요청";
    else send.title="브레멘에서 "+profile.label+"로 보내기";
    send.setAttribute("aria-label",send.title);
  }
  $("#flowMode").title="업무 종류";
  input.placeholder={ideas:"논의할 아이디어나 고민을 적어 주세요",question:"궁금한 내용을 입력하세요",development:"구현할 기능이나 바꿀 점을 입력하세요",document:"독자, 용도, 원하는 파일 형식을 알려 주세요"}[mode];
  const delivery=$("#deliveryChoice");
  if(delivery){delivery.disabled=!!d.sending;delivery.textContent=deliveryLabel(d);}
  $("#chooseSources").disabled=d.sending||Boolean(d.importing);
  const localOnly=state.organization?.active&&state.organization.privacy==="local";
  const mcp=$("#chooseMcp");
  mcp.hidden=!!localOnly||!!d.isolatedReview;mcp.disabled=d.sending||mcp.hidden;
  mcp.title="이번 업무의 외부 도구 선택";
  mcp.lastChild.textContent=d.mcpServers==null?"MCP":d.mcpServers.length?"MCP "+d.mcpServers.length:"MCP 끔";
  if(localOnly)d.searchMode="off";
  $("#webMode").value=d.searchMode;$("#webMode").disabled=d.sending||localOnly;
  $("#artifactFormat").value=d.artifactFormat;$("#artifactFormat").disabled=d.sending;
  const skillButton=$("#chooseMessageSkills");
  const available=new Set([...(currentProject()?.skills||[]),...d.skills]);
  skillButton.textContent="";
  skillButton.append(icon("skill"),document.createTextNode(available.size?"스킬 "+available.size:"스킬"));
  skillButton.classList.toggle("has-skills",Boolean(available.size));
  skillButton.disabled=d.sending;
  skillButton.title=available.size?Array.from(available,k=>state.skills.find(s=>s.id===k)?.name||k).join(", "):"이번 메시지에 사용할 스킬 선택";
  const attached=$("#draftAttachment");attached.replaceChildren();
  if(d.attachment){
    const files=d.attachment.files.map(attachmentLabel);
    const remove=button("",()=>editChatAttachments(async current=>{
      if(current.attachment){await rpc("discardImport",{key:current.attachment.key});current.attachment=null;current.messageId=null;}
    }),"remove-attachment","close");
    remove.disabled=d.sending||Boolean(d.importing);
    remove.setAttribute("aria-label","첨부 해제");
    const tag=box("attachment-tag",icon("file"),el("span","",files.length<=2?files.join(", "):files.slice(0,2).join(", ")+" 외 "+(files.length-2)+"개"),remove);
    tag.title=files.join("\n");attached.append(tag);
  }
  const info=$("#composerInfo");
  const guides=$("#designGuides");
  if(guides){guides.disabled=d.sending;guides.title="이번 요청에 두 디자인 지침을 함께 담습니다.";}
  const extras=[guides?.value==="on"?"디자인 스킬 적용":guides?.value==="off"?"디자인 스킬 제외":""].filter(Boolean);
  if(d.compareAccounts){
    extras.push(invalidCollaboration?$("#collaborationChoice").dataset.peerHint:
      names.join(" · ")+"에 같은 요청과 자료를 보냅니다. 구독별로 기본 1회씩 요청하며 도구와 재시도에 따라 늘 수 있습니다. 외부 도구는 조회만 하고 파일은 사본에 저장합니다.");
  }
  if(d.isolatedReview)extras.push(invalidCollaboration?"독립 검토는 자동 담당과 기본 결과 형식에서 읽기만 허용합니다":"같은 모델이 새 대화에서 검토합니다. 이전 자료 확인 시 1회 추가 · 파일 수정과 외부 연결 도구는 꺼집니다.");
  if(debating)extras.push(invalidCollaboration?$("#collaborationChoice").dataset.peerHint:names.join(" · ")+"에 요청·조건·자료 공유 · 익명 평가와 독립 채택 포함 기본 6회 · 이전 자료 확인 시 1회 추가 · 코드 작성 시 상대가 최종 소스도 검토 · 최종 작성과 수정은 "+(profile?.label||"주 담당자")+" 담당");
  const roleId=d.workRole||projectRoleId(state.projects?.find(p=>p.id===chatProject));
  const assigned=(state.workRoles||[]).find(r=>r.target===roleId);
  if(assigned)extras.push("직무 · "+assigned.name);
  if(privateContext())extras.push("기존 열람 범위에 따라 한 계정에서 처리합니다");
  if(d.devHelp)extras.push("필요할 때 GPT 지원 허용");
  if(d.finalReview)extras.push(d.finalReview==="self"?"같은 모델이 새 대화에서 최종 검토":"요청·조건·완성 소스를 "+(profiles.find(p=>p.id===d.finalReview)?.label||"선택한 계정")+"에 공유해 교차 검토합니다. 검토와 재검토에 구독을 사용합니다.");
  if(d.publicQuery?.trim())extras.push("공개 검색어 별도 지정");
  if(d.editPermission&&d.editPermission!=="auto")extras.push(d.editPermission==="read"?"사본 읽기 전용":"사본 수정 허용");
  info.textContent=d.importing?"파일을 첨부하는 중…":d.error||(extras.length?"이번 요청 · "+extras.join(" · "):"Enter로 전송 · Shift + Enter로 줄바꿈");
  if(!d.error&&!d.importing&&!extras.length){
    if(waitingForWork)info.textContent="위 요청의 답변을 가져오거나 대기를 종료하면 이어서 보낼 수 있습니다.";
    else if(profile?.health?.billingNote)info.textContent=profile.health.billingNote;
    else if(["missing","signed-out","api-login"].includes(profile?.health?.state))info.textContent=profile.label+" 연결을 확인해 주세요.";
  }
  if(!pause&&!d.sending&&(profile?.health?.billingNote||["missing","signed-out","api-login"].includes(profile?.health?.state))){
    info.append("  ",button("계정 연결",()=>openSettings("accounts"),"turn-link"));
  }
  info.classList.toggle("error",Boolean(d.error));
}
function renderChat(){
  const key=draftKey(),viewKey=JSON.stringify([key,chatProject&&currentProject()?.restrictedFiles]);
  if(!$("#chatInput")||chatViewKey!==viewKey){
    chatViewKey=viewKey;
    const pane=box("chat-workbench");
    enableChatDrop(pane);
    const log=el("div","chat-log");log.id="chatLog";log.dataset.fresh="1";
    log.setAttribute("role","log");log.setAttribute("aria-label","대화 내용");log.setAttribute("aria-live","polite");
    const input=el("textarea");input.id="chatInput";input.rows=2;input.value=draft().text;
    input.setAttribute("aria-label","메시지 입력");
    input.addEventListener("input",()=>{const d=draft();d.text=input.value;d.error="";d.messageId=null;updateComposer();});
    input.addEventListener("keydown",e=>{
      if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){
        e.preventDefault();sendChat().catch(showError);
      }
    });
    const attach=button("첨부",pickAttachment,"attach-button","attachment");attach.id="chooseSources";attach.title=window.bremenWindows?"파일 첨부":"파일 또는 폴더 첨부";
    const skills=button("스킬",messageSkills,"attach-button","skill");skills.id="chooseMessageSkills";skills.setAttribute("aria-label","메시지 스킬 선택");
    const search=el("select","web-mode");search.id="webMode";search.title="이번 메시지의 웹 검색 방식";search.setAttribute("aria-label","웹 검색 방식");
    for(const [value,label] of [["auto","자동"],["on","항상"],["off","끔"]]){
      const opt=el("option","",label);opt.value=value;search.append(opt);
    }
    search.addEventListener("change",()=>{draft().searchMode=search.value;draft().messageId=null;draft().error="";updateComposer();});
    const data=button("데이터",()=>dataHome(true),"attach-button","layer");data.setAttribute("aria-label","데이터 연결에서 가져오기");
    const output=select([["auto","자동"],["file","파일 만들기"],...Object.entries(artifactTypes).filter(([kind])=>!window.bremenWindows||kind!=="pdf")],draft().artifactFormat);
    output.id="artifactFormat";output.className="web-mode";output.title="메시지로 요청하거나 생성할 파일 형식을 선택하세요";
    output.setAttribute("aria-label","파일 형식");
    const pptStyle=select([["auto","요청에서 자동 선택"],["casual","캐주얼 발표"],["intro","소개 발표"],["report","보고 자료"]],draft().pptStyle||"auto");
    pptStyle.className="web-mode";pptStyle.setAttribute("aria-label","PPT 유형");
    const pptField=field("PPT 유형",pptStyle);pptField.id="pptStyleField";pptField.hidden=output.value!=="pptx";
    const designer=el("select","web-mode");designer.id="pptDesigner";designer.setAttribute("aria-label","PPT 디자인 담당");
    const designerField=field("PPT 디자인 담당",designer);designerField.id="pptDesignerField";designerField.hidden=!canDesignPpt(draft());
    designer.onchange=()=>{draft().pptDesigner=designer.value;draft().messageId=null;draft().error="";updateComposer();};
    pptStyle.onchange=()=>{draft().pptStyle=pptStyle.value;draft().messageId=null;};
    output.addEventListener("change",()=>{draft().artifactFormat=output.value;draft().messageId=null;pptField.hidden=output.value!=="pptx";syncPptDesigner();});
    const action=el("button","send-button");action.type="button";action.id="chatAction";
    action.addEventListener("click",async()=>{
      const current=currentThreadInfo();
      try{if(liveStatus(current?.status)&&!draft().text.trim())await pauseChatWork(current);else await sendChat();}catch(e){showError(e);}
    });
    const files=box("draft-attachment");files.id="draftAttachment";
    const worker=select([["auto","새 파일 또는 자동 편집"],["original","기존 원본 문구 편집"]],draft().worker||"auto");
    worker.id="workerChoice";worker.className="web-mode";worker.setAttribute("aria-label","업무 형태");
    worker.onchange=()=>{draft().worker=worker.value;draft().messageId=null;updateComposer();};
    const assignee=el("select");assignee.id="assigneeChoice";assignee.setAttribute("aria-label","직무");assignee.title="이번 요청의 모델에 적용할 직무와 스킬을 선택합니다.";worker.title="원본 편집 또는 새 파일 제작을 선택합니다.";
    assignee.onchange=()=>{draft().workRole=assignee.value;draft().messageId=null;draft().error="";updateComposer();};
    const guides=select([["auto","화면 작업에 자동 적용"],["on","이번 요청에 적용"],["off","이번 요청에서 제외"]],draft().designGuides||"auto");
    guides.id="designGuides";guides.setAttribute("aria-label","UI 디자인 스킬");
    guides.onchange=()=>{draft().designGuides=guides.value;draft().messageId=null;updateComposer();};
    const filters=box("composer-filters",field("직무",assignee),field("업무 형태",worker),field("파일 형식",output),pptField,designerField,field("웹 검색",search),field("UI 디자인 스킬",guides));
    filters.setAttribute("role","group");filters.setAttribute("aria-label","업무 설정");
    const delivery=button(deliveryLabel(draft()),deliveryForm,"secondary");delivery.id="deliveryChoice";
    const mcp=button("MCP",()=>messageMcp(),"attach-button","layer");mcp.id="chooseMcp";
    const options=box("composer-attachments",data,skills,mcp,button("서비스 상태",()=>sessionServices(),"attach-button","list"));
    options.setAttribute("role","group");options.setAttribute("aria-label","첨부 및 연결 도구");
    if(chatProject&&(currentProject()?.restrictedFiles||draft().projectFiles?.length)){
      const materials=button("제한 자료",async()=>{
        const project=await rpc("projectGet",{id:chatProject}), selected=new Set(draft().projectFiles||[]);
        const list=box("formbody");
        for(const [name,teams] of Object.entries(project.fileAccess||{})){
          const check=el("input");check.type="checkbox";check.checked=selected.has(name);
          check.onchange=()=>{if(check.checked)selected.add(name);else selected.delete(name);};
          const row=el("label");row.append(check,document.createTextNode(name+" · "+teams.map(t=>project.departments[t]||"이전 그룹").join(", ")));list.append(row);
        }
        if(!list.children.length)list.append(el("p","fine","공통 자료는 자동으로 사용합니다. 프로젝트 설정에서 파일별 열람 그룹을 지정할 수 있습니다."));
        openModal("이번 업무에 사용할 제한 자료",list,button("적용",()=>{draft().projectFiles=[...selected];draft().messageId=null;materials.textContent=selected.size?"제한 자료 "+selected.size+"개":"제한 자료";modal.close();updateComposer();},"primary"));
      },"attach-button","folder");
      options.insertBefore(materials,skills);
    }
    const composer=box("composer",files,input);
    const tools=el("details","composer-disclosure"),settings=el("details","composer-disclosure settings-disclosure");
    const toolsLabel=el("summary","","도구"),settingsLabel=el("summary","","업무 설정");
    tools.append(toolsLabel,box("composer-popover",options));
    const edit=select([["auto","요청에 따라"],["read","읽기만"],["write","수정 허용"]],draft().editPermission||"auto");
    edit.id="editPermission";edit.setAttribute("aria-label","이번 요청의 작업 사본 권한");
    edit.onchange=()=>{const d=draft();d.editPermission=edit.value;d.messageId=null;d.error="";updateComposer();};
    const query=el("input");query.id="publicQuery";query.placeholder="선택 사항";query.autocomplete="off";
    query.setAttribute("aria-label","별도 공개 검색어");
    query.oninput=()=>{const d=draft();d.publicQuery=query.value;d.messageId=null;d.error="";updateComposer();};
    filters.append(field("작업 사본",edit));
    const advanced=el("fieldset","dev-options");advanced.id="devOptions";advanced.hidden=true;
    advanced.append(el("legend","","개발 · 추가 구독 사용"));
    const help=el("input");help.type="checkbox";help.id="devHelp";
    help.onchange=()=>{const d=draft();d.devHelp=help.checked;d.messageId=null;d.error="";updateComposer();};
    const row=el("label");row.append(help,el("span","","주 담당자가 필요할 때 지원 요청"));
    const review=el("select");review.id="finalReview";review.setAttribute("aria-label","최종 소스 검토");
    review.onchange=()=>{const d=draft();d.finalReview=review.value;d.messageId=null;d.error="";updateComposer();};
    advanced.append(row,field("최종 소스 검토",review));
    settings.append(settingsLabel,box("composer-popover",filters,advanced,field("별도 공개 검색어",query,"입력하면 이 문구만 별도 조사에 보냅니다. 앞선 대화와 파일은 검색에 포함하지 않습니다. 검색 끄기가 우선합니다."),delivery));
    const summary=el("span","composer-selection","");
    const toolbar=box("composer-toolbar",attach,tools,settings,summary);
    for(const entry of [tools,settings])entry.addEventListener("toggle",()=>{if(entry.open)(entry===tools?settings:tools).open=false;});
    options.addEventListener("click",e=>{if(e.target.closest("button"))tools.open=false;});
    toolbar.addEventListener("keydown",e=>{if(e.key==="Escape"){for(const entry of [tools,settings])if(entry.open){entry.open=false;entry.querySelector("summary").focus();}e.stopPropagation();}});
    const info=el("p","composer-info");info.id="composerInfo";info.setAttribute("role","status");
    const footer=box("chat-footer");
    if(branchSource)footer.append(el("p","branch-note","업무 #"+num(branchSource.number)+"의 승인된 결과에서 시작합니다."));
    const modeControl=select(Object.entries(chatModes).map(([k,v])=>[k,v.name]),activeMode());
    modeControl.id="flowMode";modeControl.setAttribute("aria-label","업무 종류");
    modeControl.onchange=()=>chooseMode(modeControl.value);
    const basis=el("small","flow-basis");basis.id="flowBasis";
    const route=el("select");
    route.id="requestScope";route.setAttribute("aria-label","실행 계정");
    route.onchange=()=>{
      const d=draft(),previous=route.dataset.resolved;
      d.account=route.value||route.dataset.optionsDefault;
      const current=d.account;
      if(current!==previous){
        d.debateAccount=null;
        if(d.compareAccounts)d.compareAccounts=[];
      }
      d.debateLead=null;d.finalReview="";d.messageId=null;d.error="";
      updateComposer();
    };
    const collaboration=el("select");collaboration.id="collaborationChoice";
    collaboration.setAttribute("aria-label","모델 협업 방식");
    collaboration.setAttribute("aria-describedby","composerInfo");
    collaboration.onchange=()=>{
      const d=draft(),kind=collaboration.value;
      const old=route.dataset.resolved;
      const lead=kind==="debate"?collaboration.dataset.debateLead:old;
      d.collaboration=kind;
      d.isolatedReview=kind==="review";
      d.compareAccounts=kind==="compare"?[]:null;
      d.debateAccount=null;
      d.debateLead=kind==="debate"?lead:null;
      if(kind==="compare")d.account=old;
      d.messageId=null;d.error="";updateComposer();
    };
    const debate=el("select");debate.id="debateChoice";
    debate.setAttribute("aria-describedby","composerInfo");
    const choosePeer=ids=>{
      const d=draft();
      if(collaborationKind(d)==="compare")d.compareAccounts=ids;
      else d.debateAccount=ids[0];
      d.messageId=null;d.error="";updateComposer();
    };
    debate.onchange=()=>{
      if(debate.value)choosePeer(collaborationKind(draft())==="compare"?JSON.parse(debate.value):[debate.value]);
    };
    const confirmPeer=button("",()=>{if(confirmPeer.dataset.peer)choosePeer([confirmPeer.dataset.peer]);},"secondary");
    confirmPeer.id="confirmPeer";confirmPeer.hidden=true;
    toolbar.append(modeControl,route,collaboration,debate,confirmPeer,box("composer-send",action));
    composer.append(toolbar);
    const linked=button("",()=>{
      const d=draft();d.useFolder=linked.getAttribute("aria-pressed")!=="true";d.messageId=null;updateComposer();
    },"linked-folder");
    linked.id="linkedFolder";linked.hidden=true;
    footer.append(basis,linked,composer,info);pane.append(log,footer);screen.replaceChildren(pane);
  }
  paintTranscript();if(chatThread)fetchConversation();
}
