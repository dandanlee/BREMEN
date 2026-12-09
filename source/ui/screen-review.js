// Only the selected scene travels over the bridge. Images never enter the conversation.
const demoOrigins=new Map(), screenNotes=new Map();
const sceneStatus={pass:"확인",changes:"수정 필요",unverified:"미검증"};
function screenCounts(s){
  return s.passed+"/"+s.total+" 확인 · 수정 필요 "+s.failed+" · 미검증 "+(s.total-s.passed-s.failed);
}
function screenReviewLink(id,s){
  if(!s.total)return el("p","fine","화면 미검증 · 저장된 시안이 없습니다.");
  return button("시안과 실행 화면 비교   "+screenCounts(s),()=>openScreenReview(id),"screen-review-link");
}
let screenRequest=0;
async function openScreenReview(id,index=0){
  const ticket=++screenRequest,info=await rpc("screenInfo",{id,index});
  if(ticket!==screenRequest)return;
  const step=info.scenes[index],row=info.row,key=id+"."+index;
  const base={id,index,revision:info.revision};
  const root=box("screen-board");
  const lead=box("screen-lead",el("strong","",info.goal),el("span","",screenCounts(info)));
  const plan=el("details","screen-plan");
  plan.append(el("summary","","기획 근거와 가정  ·  #"+num(info.origin)+" "+(info.early?"구현 전 시안":"구현 중 저장한 시안")),
    el("p","","설계  ·  "+info.decisions),el("p","","가정  ·  "+info.assumptions),el("small","","기준 기록  "+info.digest));
  const tabs=box("screen-tabs");
  info.scenes.forEach((s,i)=>{
    const b=button((i+1)+"  "+s.title+" · "+sceneStatus[s.verdict],()=>openScreenReview(id,i),"scene-tab "+s.verdict);
    b.setAttribute("aria-pressed",String(i===index));tabs.append(b);
  });
  const action=box("screen-action",el("span","","조작"),el("div","",step.action),el("span","","기대 결과"),el("div","",step.expected));
  const address=el("input");address.type="text";address.placeholder="http://127.0.0.1:8000";
  address.autocomplete="off";address.spellcheck=false;address.value=demoOrigins.get(id)||row.actual?.origin||info.lastOrigin||"";
  address.oninput=()=>demoOrigins.set(id,address.value);
  const pair=box("screen-pair"),alert=el("p","screen-alert");alert.setAttribute("role","status");
  const refresh=async()=>{
    if(modal.open&&root.isConnected)await openScreenReview(id,index);
    if(page==="chat")await fetchConversation();
    if(page==="detail")await loadDetail();
  };
  const attempt=async fn=>{alert.textContent="";try{await fn();}catch(e){alert.textContent=e.message||String(e);alert.scrollIntoView({block:"nearest"});}};
  for(const kind of ["prototype","actual"]){
    const ref=kind==="prototype",frame=row[kind],title=ref?"기준 시안":"실행 화면";
    const launch=el("button","secondary",ref?"시안 열기":"실행 화면 열기");
    launch.type="button";
    // Keep the command available when the comparison window is behind the main window.
    launch.onclick=()=>attempt(async()=>{
      if(!ref)demoOrigins.set(id,address.value.trim());
      const saved=await rpc("captureScreen",{...base,kind,scene:step.title,origin:ref?"":address.value.trim()});
      if(saved)await refresh();
    });
    launch.disabled=!ref&&!info.ready;
    const panel=box("screen-shot",box("screen-caption",el("strong","",title),...(window.bremenWindows?[]:[launch])));
    if(frame){
      const img=el("img");img.src="data:image/png;base64,"+frame.image;img.alt=step.title+" "+title;
      const zoom=button("",()=>{panel.classList.toggle("expanded");pair.classList.toggle("zoom");updateZoom();},"screen-zoom");
      function updateZoom(){zoom.title=panel.classList.contains("expanded")?"나란히 보기":"크게 보기";zoom.setAttribute("aria-label",title+" "+zoom.title);}
      updateZoom();zoom.append(img);
      panel.append(zoom,el("small","",frame.width+" × "+frame.height+"  ·  "+new Date(frame.at*1000).toLocaleString("ko-KR")+"  ·  눌러서 확대"));
    }else panel.append(el("p","screen-empty",window.bremenWindows?"저장된 화면이 없습니다.":!ref&&!info.ready?"소스 작업 완료 후 비교할 수 있습니다.":(ref?"시안을":"실행 화면을")+" 열어 같은 장면을 만든 뒤 ‘이 장면 저장’을 누르세요."));
    pair.append(panel);
  }
  const note=el("textarea");note.rows=2;note.maxLength=900;
  note.placeholder="실제로 확인한 변화, 차이와 수정할 점을 적어 주세요.";
  note.value=screenNotes.get(key)??row.note??"";
  const both=Boolean(info.ready&&row.prototype&&row.actual);
  const same=both&&row.prototype.width===row.actual.width&&row.prototype.height===row.actual.height;
  const verdict=v=>attempt(async()=>{
    await rpc("screenVerdict",{...base,verdict:v,note:note.value});
    screenNotes.delete(key);await refresh();
  });
  const fix=button("수정 필요",()=>verdict("changes"),"secondary");
  const pass=button("확인 기록",()=>verdict("pass"),"primary");
  const update=()=>{fix.disabled=!both||!note.value.trim();pass.disabled=!same||!note.value.trim();};
  note.oninput=()=>{screenNotes.set(key,note.value);update();};update();
  root.append(lead,plan,tabs,action,
    ...(window.bremenWindows?[]:[box("screen-origin",field("이 Mac에서 실행한 데모 주소",address),
      el("small","","저장한 소스로 실행한 데모인지 확인하세요. 예시 데이터만 사용하세요. 캡처는 업무와 백업에 포함됩니다."))]),
    pair,field("관찰 기록  ·  "+sceneStatus[step.verdict],note),alert,
    box("screen-footer",el("small","",both&&!same?"창 크기가 다릅니다. 같은 크기로 다시 저장해야 확인할 수 있습니다.":"다시 저장하면 판정을 초기화합니다. 소스 검토와 최초 사용자 검수는 별도로 남습니다."),fix,pass));
  if(window.bremenWindows){
    const footer=root.querySelector(".screen-footer");
    footer.querySelector("small")?.remove();
    if(!both){footer.remove();note.readOnly=true;}
  }
  if(info.failed){
    const next=el("details","screen-plan");
    next.append(el("summary","","수정이 필요한 장면 "+info.failed+"개 보기"),
      el("p","","아래 관찰 내용을 같은 대화에 붙여 넣고 수정을 요청하세요."));
    for(const s of info.scenes.filter(s=>s.verdict==="changes"))next.append(el("p","",s.title+" · "+s.observation));
    root.append(next);
  }
  if(row.history?.length){
    const past=el("details","screen-plan");past.append(el("summary","","이전 관찰 "+row.history.length+"건"));
    for(const h of row.history)past.append(el("p","",sceneStatus[h.verdict]+" · "+h.note));
    root.append(past);
  }
  openModal("시안과 실행 화면 비교",root);
  modal.scrollTop=0;
}
