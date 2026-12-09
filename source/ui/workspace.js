"use strict";

let officeMode="chat";
const stateLabels={"locked":"실행 잠금","ready":"연결됨","other-login":"로그인됨 · 구독 계정 전환 필요","signed-out":"로그인 필요","missing":"CLI 미설치","unavailable":"조회 실패","login-found":"로그인 파일 감지","check-login":"로그인 확인 필요","offline":"Ollama 실행 필요","no-model":"설치된 로컬 모델 없음"};
const profileState=p=>p.health?.state==="connecting"?"로그인 대기":stateLabels[p.health?.state]||"확인 중";
const accountLabel=p=>p.label;
const workFamily=p=>["codex","claude","gemini"].includes(p?.kind);
const lockedService=p=>["cursor","antigravity"].includes(p.kind)||
  (p.kind==="gemini"&&(p.health?.state!=="ready"||p.health?.executionReady!==true||!!p.health.billingNote))||
  state.accountServices?.some(s=>s.id===(p.service||p.kind)&&s.locked);
const availableAccounts=()=>state.profiles.filter(p=>["codex","claude","gemini","ollama"].includes(p.kind));

function modeSwitch(){
  return button("터미널",()=>{officeMode="cli";render();focusTerminal();},"studio-terminal","code");
}

// Percentages come from provider windows. Local token totals cannot estimate a plan limit.
function subscriptionProfiles(){
  return (state.profiles||[]).filter(p=>workFamily(p)&&(!lockedService(p)||p.health?.windows?.length)&&
    (p.health?.state==="ready"||p.health?.windows?.length));
}
function percentage(n){
  if(n>0&&n<.1)return "0.1% 미만";
  if(n<100&&n>99.9)return "99.9% 초과";
  return n.toLocaleString("ko-KR",{maximumFractionDigits:1})+"%";
}
function quotaTime(t){
  return new Date(t*1000).toLocaleString("ko-KR",{month:"numeric",day:"numeric",hour:"numeric",minute:"2-digit"});
}
function quotaWindows(p,now=Date.now()/1000){
  const h=p.health||{},rows=h.windows||[];
  return rows.map(w=>{
    const expired=Boolean(w.resets&&w.resets<=now),stale=Boolean(h.checked&&now-h.checked>6*60);
    const valid=!expired&&!stale&&Number.isFinite(w.remaining)&&w.remaining>=0&&w.remaining<=100;
    const duration=w.period||(w.minutes===10080?"주간":w.minutes%60===0?w.minutes/60+"시간":w.minutes+"분");
    const extra=w.label&&!["codex","claude","gemini","gpt","chatgpt",(p.label||p.id).toLowerCase()].includes(w.label.toLowerCase());
    return {label:(extra?w.label+" · ":"")+duration,remaining:valid?w.remaining:null,
      note:expired?"갱신 확인 중":stale?"다시 조회 필요":valid?"":"수치 미제공",
      reset:w.resets&&!expired?quotaTime(w.resets)+" 갱신":"",bucket:w.bucket,minutes:w.minutes};
  });
}
function quotaKey(p){
  return [p.id,p.label,p.health?.state,p.health?.plan,p.health?.email,p.health?.checked,p.health?.billingNote,quotaWindows(p)];
}
function gauge(p,w,compact=false){
  const known=w.remaining!==null,n=w.remaining;
  const value=known?percentage(n):"—";
  const item=box((compact?"mini-limit":"limit-item")+(known&&n<=10?" low":known?"":" unknown"));
  const meter=box(compact?"limit-track":"limit-ring");
  meter.setAttribute("aria-label",p.label+" "+w.label+" 구독 잔여량");
  if(known){
    meter.setAttribute("role","meter");
    meter.setAttribute("aria-valuemin","0");meter.setAttribute("aria-valuemax","100");
    meter.setAttribute("aria-valuenow",String(n));meter.setAttribute("aria-valuetext",value+" 남음");
    meter.style.setProperty("--left",n+"%");
  }
  if(compact){
    item.append(box("mini-label",el("strong","",p.label),el("span","",w.label),el("b","",known?value:"—")),meter);
    item.title=p.label+" · "+w.label+" · "+(known?value+" 남음":w.note)+(w.reset?" · "+w.reset:"")+" · 전체 한도 보기";
  }else{
    meter.append(el("b","",value));
    const copy=box("limit-copy",el("strong","",w.label+(known?" · "+percentage(100-n)+" 사용":"")));
    copy.append(el("span","",known?"남은 양 "+value:w.note));
    if(w.reset)copy.append(el("small","",w.reset));
    item.append(meter,copy);
  }
  return item;
}
function planName(p){
  const plan=String(p.health?.plan||"").trim();
  return ({pro:"Pro",plus:"Plus",prolite:"Pro Lite",promax:"Pro Max",max:"Max",team:"Team",business:"Business"})[plan.toLowerCase()]||plan;
}
function quotaGroup(p){
  const group=box("limit-list"),windows=quotaWindows(p);
  if(windows.length>1){
    group.setAttribute("role","group");
    group.setAttribute("aria-label",p.label+" 한 계정의 기간별 구독 한도");
    group.append(el("small","limit-periods","같은 계정에 적용되는 기간별 한도"));
  }
  if(windows.length)for(const w of windows)group.append(gauge(p,w));
  else group.append(el("span","quota-note",p.health?.quotaState==="unavailable"?"구독 한도 조회 실패":"제공된 구독 한도 수치가 없습니다."));
  return group;
}
function renderRailQuota(profiles){
  const host=$("#railQuota");if(!host)return;
  host.hidden=!profiles.length;
  const rows=profiles.map(p=>{
    const all=quotaWindows(p),main=all.filter(w=>["codex","five_hour","seven_day"].includes(w.bucket));
    const windows=main.length?main:all;
    const w=windows.slice().sort((a,b)=>(a.remaining??101)-(b.remaining??101))[0]||
      {label:"조회 불가",remaining:null,note:"수치 미제공"};
    const b=button("",()=>openSettings("accounts"),"rail-limit");
    const g=gauge(p,w,true);b.title=g.title;
    b.setAttribute("aria-label",g.title);b.append(g);return b;
  });
  host.replaceChildren(el("small","rail-limit-title","구독 잔여량"),...rows);
}
let quotaSignature="",quotaClock="";
function refreshQuotaClock(){
  if(!state?.profiles)return;
  const stamp=JSON.stringify(subscriptionProfiles().map(quotaKey));
  if(stamp===quotaClock)return;
  quotaClock=stamp;
  renderRailQuota(subscriptionProfiles());
  if($("#dock-content-quota"))renderSidebarResources();
  const panel=$("#profilesPanel");
  if(panel&&profilePanelStamp!==profilePanelKey())panel.replaceWith(profilesPanel());
}
function renderSidebarResources(){
  const host=$("#sidebarResources");
  if(!host.querySelector("[data-card]")){
    host.replaceChildren(...(window.bremenWindows?[]:[dockSection("hardware",hardwarePanel,false)]),dockSection("quota",box("quota-panel"),false));
  }
  for(const section of host.children)updateFold(section,section.dataset.card);
  const profiles=subscriptionProfiles(),signature=JSON.stringify(profiles.map(p=>[quotaKey(p),p.usage]));
  const body=$("#dock-content-quota");
  if(signature===quotaSignature&&body.querySelector(".quota-refresh"))return;
  const restore=body.contains(document.activeElement)&&document.activeElement.className==="quota-refresh";
  const panel=box("quota-panel"),refresh=button("새로고침",()=>rpc("profileRefresh",{}),"quota-refresh","refresh");
  refresh.setAttribute("aria-label","구독 잔여량 새로고침");
  panel.append(box("quota-head",button("계정 연결",()=>openSettings("accounts"),"quota-refresh"),refresh));
  if(!profiles.length)panel.append(el("p","quota-note","연결된 구독 계정이 없습니다."));
  for(const p of profiles){
    const u=p.usage||{},total=(u.input||0)+(u.output||0);
    const group=box("quota-provider",el("strong","",[p.label,planName(p)].filter(Boolean).join(" · ")),quotaGroup(p));
    if(p.health?.billingNote)group.append(el("small","quota-note",p.health.billingNote));
    const totals=el("details","quota-totals");
    totals.append(el("summary","","브레멘 누적 "+total.toLocaleString()+" 토큰"),
      el("small","quota-note","입력 "+(u.input||0).toLocaleString()+" · 출력 "+(u.output||0).toLocaleString()));
    group.append(totals);panel.append(group);
  }
  body.replaceChildren(panel);quotaSignature=signature;
  if(restore)body.querySelector(".quota-refresh")?.focus({preventScroll:true});
}

const workSettings=[["web","대화"],["ideas","기획"],["development","개발"],["document","자료 제작"]];
const effortNames={auto:"공급자 기본값",low:"Low",medium:"Medium",high:"High",xhigh:"Extra high",max:"Max"};

function setupButton(service){
  return button("설치 안내",()=>rpc("openProviderSetup",{service:service.id}),"quiet");
}

let profilePanelStamp="";
function profilePanelKey(){
  return JSON.stringify([state.retiredConnections,state.accountServices,[...state.profiles,...state.loginProfiles].map(
    p=>quotaKey(p))]);
}

function profilesPanel(){
  profilePanelStamp=profilePanelKey();
  const card=box("profile-card");
  const refresh=button("상태 새로고침",async()=>{await rpc("profileRefresh",{});toast("계정 연결 상태를 확인합니다.");},"quiet","refresh");
  card.id="profilesPanel";
  const profiles=[...availableAccounts(),...state.loginProfiles];
  const services=state.accountServices.filter(s=>!s.locked&&!s.singleLogin&&!["gpt","chatgpt"].includes(s.id)&&(!s.loginOnly||!profiles.some(p=>(p.service||p.kind)===s.id)));
  const actions=box("actions",refresh);
  if(services.length)actions.append(button("계정 추가",()=>profileForm(services[0],null,services),"secondary","plus"));
  card.append(box("row between wrap",el("p","fine","구독에 포함된 사용량만 씁니다. 추가 결제 차단을 확인할 수 없으면 실행을 멈춥니다."),actions));
  for(const service of state.accountServices){
    const entries=profiles.filter(p=>(p.service||p.kind)===service.id);
    if(service.locked&&!service.singleLogin)continue;
    if(["gpt","chatgpt"].includes(service.id))continue;
    const group=box("service-group");
    const note=service.kind==="gemini"?"개인 Google AI 구독과 잔여량 확인 후 사용":
      service.kind==="cursor"?"추가 크레딧 차단을 확인할 수 없어 업무 잠금":"";
    const label=service.kind==="codex"?"GPT":service.label;
    const title=el("strong","service-name",label);
    const head=box("service-heading",title);
    if(note)head.append(el("small","fine",note));
    const rows=box("service-entries");group.append(head,rows);
    for(const p of entries){
      const text=box("service-account-name"),controls=box("service-actions");
      const custom=accountLabel(p);
      if(!service.singleLogin&&custom&&custom!==label&&(entries.length>1||!["GPT 일반 업무","Codex · ChatGPT","Claude Code","Ollama"].includes(custom)))
        text.append(el("span","account-label",custom));
      const ready=p.health?.state==="ready";
      if(ready&&p.health.email)text.append(el("strong","account-email",p.health.email));
      const plan=ready?planName(p):"";
      text.append(el("span","account-state",[plan,profileState(p)].filter(Boolean).join(" · ")));
      if(p.health?.billingNote&&p.kind!=="cursor")text.append(el("small","quota-note",p.health.billingNote));
      if(p.health?.state==="missing"||p.kind==="ollama"&&p.health?.state==="offline")controls.append(setupButton(service));
      else if(p.kind!=="ollama"&&!(service.singleLogin&&p.isolated)){
        const signedIn=["ready","login-found","other-login"].includes(p.health?.state);
        const auth=button(signedIn?"로그아웃":"로그인",async()=>{
          if(signedIn&&!p.isolated){
            openModal("이 기기에서 로그아웃할까요?",el("p","","이 로그인을 함께 쓰는 운영판, 개발판과 공식 도구에도 영향을 줍니다."),
              box("actions",button("취소",()=>modal.close()),button("로그아웃",async()=>{
                await rpc("profileLogout",{account:p.id});modal.close();await sync(true);
              },"secondary")));
            return;
          }
          await rpc(signedIn?"profileLogout":"profileLogin",{account:p.id});await sync(true);
        },signedIn?"quiet":"secondary");
        if(!p.health?.state||p.health.state==="connecting"){auth.textContent=profileState(p);auth.disabled=true;}
        controls.append(auth);
      }
      const rename=button("이름 변경",()=>profileForm(service,p),"quiet");
      rename.setAttribute("aria-label",custom+" 이름 변경");if(!service.singleLogin)controls.append(rename);
      const row=box("service-row",text,controls);
      if(workFamily(p)&&p.health?.state==="ready"&&(p.kind!=="gemini"||p.health.windows?.length))row.append(quotaGroup(p));
      rows.append(row);
    }
    if(!entries.length&&service.loginOnly&&!service.installed)head.append(setupButton(service));
    card.append(group);
  }
  if(state.retiredConnections?.length){
    const archive=el("details","fine");
    archive.append(el("summary","","이전 연결 관리"),el("p","","이전 개인 앱 로그인은 새 요청에 사용하지 않습니다. 연결을 해제하면 이전 개발판에서는 다시 로그인해야 합니다."));
    for(const old of state.retiredConnections){
      archive.append(button(old.label+" 이전 연결 해제",()=>{
        openModal("이전 연결을 해제할까요?",el("p","","현재 GPT 구독 연결과 대화는 유지됩니다."),
          box("actions",button("취소",()=>modal.close()),button("이전 연결 해제",async()=>{
            await rpc("profileLogout",{account:old.id});modal.close();await sync(true);
          },"secondary")));
      },"quiet"));
    }
    card.append(archive);
  }
  const logo=el("img");
  logo.src="brand/bremen-128.png";logo.alt="";logo.width=36;logo.height=36;
  const saveLogo=async format=>{
    if(await rpc("saveBrandLogo",{format}))toast("브레멘 공식 로고를 저장했습니다.");
  };
  card.append(box("brand-export",logo,el("strong","brand-description","BREMEN 공식 로고"),
    box("brand-files",button("PNG 저장",()=>saveLogo("png"),"quiet"),
      button("전체 크기 저장 (ZIP)",()=>saveLogo("zip"),"quiet"))));
  return card;
}

// A single available value is information, not a choice. Keep the same model
// and effort values when the user moves between sections before saving.
function workModelInputs(profile,key,label,edits){
  const saved=edits[key]||profile.workDefaults[key];
  const models=Object.keys(profile.catalog);
  const model=select(models.map(id=>[id,id==="plan-auto"?"구독 기본 GPT":id]),saved.model);
  if(!models.includes(saved.model)){
    const opt=el("option","",saved.model+" (현재 목록에 없음)");opt.value=saved.model;model.append(opt);model.value=saved.model;
  }
  model.setAttribute("aria-label",label+" 모델 버전");
  const effort=el("select"),effortBox=box("value-control");
  effort.setAttribute("aria-label",label+" 추론 강도");
  const fixed=(text,name)=>{const n=el("span","fixed-value",text);n.setAttribute("aria-label",name+" · "+text);n.title=text;return n;};
  const fill=preferred=>{
    const choices=profile.catalog[model.value]||[saved.effort];
    effort.replaceChildren();
    for(const value of choices){const opt=el("option","",effortNames[value]||value);opt.value=value;effort.append(opt);}
    effort.value=choices.includes(preferred)?preferred:choices[0];
    effortBox.replaceChildren(choices.length===1?fixed(effortNames[effort.value]||effort.value,label+" 추론 강도"):effort);
  };
  const changed=()=>{edits[key]={model:model.value,effort:effort.value};};
  fill(saved.effort);
  model.addEventListener("change",()=>{fill(effort.value);changed();});
  effort.addEventListener("change",changed);
  return [model.children.length===1?fixed(model.children[0].textContent,label+" 모델"):model,effortBox];
}

function profileForm(service,existing=null,services=[]){
  const name=el("input");
  name.value=existing?.label||"";name.maxLength=60;
  const fields=box("formbody"),note=el("p","fine");
  const show=()=>{
    name.placeholder="예: 업무용 "+service.label;
    note.textContent=service.kind==="ollama"?"이 기기의 로컬 모델을 사용합니다.":"저장한 뒤 계정 연결에서 로그인해 주세요.";
  };
  if(!existing){
    const provider=select(services.map(s=>[s.id,s.label]),service.id);
    provider.setAttribute("aria-label","추가할 서비스");
    provider.addEventListener("change",()=>{service=services.find(s=>s.id===provider.value);show();});
    fields.append(field("서비스",provider));
  }
  show();fields.append(field("계정 이름",name));
  if(!existing)fields.append(note);
  openModal(existing?service.label+" 이름 변경":"계정 추가",fields,
    box("actions",button("취소",()=>modal.close()),button("저장",async()=>{
      const base=existing||state.profiles.find(p=>p.id===service.kind);
      await rpc("profileSave",{id:existing?.id||null,service:existing?.storedService||service.id,kind:service.kind,label:name.value,taskPreferences:existing?{}:{...base?.taskPreferences}});
      modal.close();await sync(true);
    },"primary")));
}
