"use strict";

const dataKinds={tableau:"Tableau Cloud",aws:"AWS Athena",snowflake:"Snowflake",databricks:"Databricks SQL",oracle:"Oracle",postgresql:"PostgreSQL",onedrive:"OneDrive",gdrive:"Google Drive"};
const dataFields={
  tableau:[["host","Tableau Cloud 사이트 URL",""],["site","사이트 ID (URL에 /site/가 있으면 자동 인식)",""],["tokenName","개인 액세스 토큰 이름",""]],
  aws:[["region","리전","ap-northeast-2"],["profile","AWS CLI 프로필","default"],["catalog","카탈로그","AwsDataCatalog"],["database","데이터베이스",""],["workgroup","워크그룹","primary"],["output","S3 쿼리 결과 위치 (선택)",""]],
  snowflake:[["host","계정 호스트",""],["warehouse","웨어하우스",""],["database","데이터베이스",""],["schema","스키마","PUBLIC"],["role","역할 (선택)",""]],
  databricks:[["host","워크스페이스 호스트",""],["warehouse","SQL Warehouse ID",""],["database","카탈로그","main"],["schema","스키마","default"]],
  oracle:[["host","서버",""],["port","포트","1521"],["database","서비스 이름",""],["schema","스키마 (기본은 로그인 사용자)",""],["user","사용자 이름",""]],
  postgresql:[["host","서버 또는 소켓 폴더",""],["port","포트","5432"],["database","데이터베이스",""],["schema","스키마","public"],["user","사용자 이름",""]]
};
const driveKind=kind=>kind==="gdrive"||kind==="onedrive";

async function dataHome(forChat){
  const list=box("data-connections");
  openModal("데이터 연결",list,box("actions",button("연결 추가",()=>connectionForm(null,forChat),"primary","plus")));
  const rows=await rpc("dataList");
  if(!list.isConnected)return;
  if(!rows.length)list.append(el("p","fine","연결된 데이터 없음"));
  for(const r of rows){
    const go=button(r.name,()=>browseData(r,forChat),"data-open","folder");
    list.append(box("data-connection",box("grow",go,el("small","fine",dataKinds[r.kind]+" · "+connectionStatusText(r))),
      button("편집",()=>connectionForm(r,forChat),"secondary")));
  }
}

function connectionForm(existing,forChat,initialKind="aws"){
  const kind=select(Object.entries(dataKinds),existing?.kind||initialKind);
  kind.disabled=Boolean(existing);
  const name=el("input");name.value=existing?.name||"";name.placeholder="예: 매출 분석";name.maxLength=80;
  const details=box("data-form");
  let read;
  function fields(){
    details.replaceChildren();
    const k=kind.value, config=existing?.config||{}, inputs={};
    const add=(key,label,value,choices=null)=>{
      const n=choices?select(choices,config[key]||value):el("input");
      if(!choices)n.value=config[key]??value;
      inputs[key]=n;details.append(field(label,n));return n;
    };
    let credential=null, remember=null,localRoot="";
    function auth(label){
      credential=el("input");credential.type="password";credential.autocomplete="new-password";
      credential.placeholder=existing?"비워 두면 기존 인증 사용":"";
      remember=el("input");remember.type="checkbox";remember.checked=!window.bremenWindows&&Boolean(existing?.remember);
      const persist=el("label","toggle");persist.append(remember,document.createTextNode("이 Mac의 키체인에 저장"));
      details.append(field(label,credential));if(!window.bremenWindows)details.append(persist);
    }
    if(driveKind(k)){
      const mode=add("mode","연결 방식",config.mode||"cloud",[["cloud","클라우드 API"],["folder","기기에 동기화한 폴더"]]);
      const wrap=box("data-form");details.append(wrap);
      function driveMode(){
        wrap.replaceChildren();credential=null;remember=null;delete inputs.folder;delete inputs.drive;
        if(mode.value==="folder"){
          localRoot=config.root||localRoot;
          const path=el("span","fine",localRoot||"폴더 미선택");
          wrap.append(button("동기화 폴더 선택",async()=>{const p=await rpc("chooseDataFolder");if(p){localRoot=p;path.textContent=p;}},"secondary","folder"),path);
        }else{
          const folder=el("input");folder.value=config.folder||"";inputs.folder=folder;
          wrap.append(field("시작 폴더 ID (선택)",folder));
          if(k==="onedrive"){const drive=el("input");drive.value=config.drive||"";inputs.drive=drive;wrap.append(field("드라이브 ID (선택)",drive));}
          credential=el("input");credential.type="password";credential.autocomplete="new-password";
          credential.placeholder=existing?"기존 토큰 유지":"";
          remember=el("input");remember.type="checkbox";remember.checked=!window.bremenWindows&&Boolean(existing?.remember);
          const lab=el("label","toggle");lab.append(remember,document.createTextNode("이 Mac의 키체인에 저장"));
          wrap.append(field(k==="gdrive"?"Google OAuth 액세스 토큰":"Microsoft Graph 위임 액세스 토큰",credential,
                            k==="gdrive"?"Drive 읽기 권한이 있는 토큰을 입력하세요.":"Files.Read 권한이 있는 토큰을 입력하세요."));if(!window.bremenWindows)wrap.append(lab);
        }
      }
      mode.addEventListener("change",driveMode);driveMode();
    }else{
      for(const [id,label,val] of dataFields[k])add(id,label,val);
      if(k==="snowflake")add("tokenType","토큰 종류","PROGRAMMATIC_ACCESS_TOKEN",[["PROGRAMMATIC_ACCESS_TOKEN","Programmatic Access Token"],["OAUTH","OAuth 액세스 토큰"]]);
      if(k==="postgresql")add("ssl","SSL 모드","require",[["require","require"],["verify-full","verify-full"],["prefer","prefer"],["disable","disable"]]);
      if(k!=="aws")auth(k==="tableau"?"개인 액세스 토큰 비밀 값":k==="postgresql"||k==="oracle"?"비밀번호":"액세스 토큰");
      if(k==="oracle")details.append(button("Oracle 드라이버 설치",async()=>{await rpc("dataInstallOracle");toast("Oracle 드라이버를 설치했습니다.");},"secondary"));
      if(k==="aws")details.append(el("small","fine","이 기기의 AWS CLI 로그인 프로필을 사용합니다. 워크그룹에 결과 위치가 설정돼 있으면 S3 위치를 비워 둘 수 있습니다."));
      if(k==="postgresql")details.append(el("small","fine","이 기기에 설치한 psql을 사용합니다. 비밀번호를 비워 두면 로컬 PostgreSQL 인증 설정을 사용합니다."));
    }
    read=()=>({kind:k,config:{...Object.fromEntries(Object.entries(inputs).map(([key,n])=>[key,n.value])),...(inputs.mode?.value==="folder"?{root:localRoot}:{})},
              name:name.value.trim()||dataKinds[k],id:existing?.id||null,secret:credential?.value||"",remember:remember?.checked||false});
  }
  kind.addEventListener("change",fields);fields();
  const save=button("저장 후 연결 확인",async()=>{const id=await rpc("dataSave",read());const rows=await rpc("dataList");await browseData(rows.find(r=>r.id===id),forChat);},"primary");
  const actions=box("actions",button("목록",()=>dataHome(forChat)),save);
  if(existing)actions.prepend(button("연결 삭제",()=>{
    openModal("데이터 연결 삭제",el("p","",existing.name+" 연결 설정을 이 기기에서 삭제할까요?"),box("actions",
      button("취소",()=>connectionForm(existing,forChat)),button("연결 삭제",async()=>{await rpc("dataRemove",{id:existing.id});await dataHome(forChat);},"danger")));
  },"danger"));
  openModal(existing?"데이터 연결 편집":"데이터 연결 추가",box("formbody",field("서비스",kind),field("연결 이름",name),details),actions);
}

async function browseData(row,forChat,crumbs=[],initialSearch=""){
  const search=el("input");search.type="search";search.placeholder=driveKind(row.kind)?"이 폴더의 파일 검색":row.kind==="tableau"?"이름 검색":"테이블 검색";search.value=initialSearch;
  const list=box("data-items");const note=el("small","fine","");
  const trail=el("p","fine",crumbs.map(c=>c.name).join(" / ")||dataKinds[row.kind]);
  const tools=box("data-search",search,button("검색",()=>loadPage(true)));
  const more=button("더 보기",()=>loadPage(false),"secondary");more.hidden=true;
  if(row.kind==="tableau"&&!crumbs.length)tools.hidden=true;
  if(crumbs.length)tools.prepend(button("상위 폴더",()=>browseData(row,forChat,crumbs.slice(0,-1))));
  const actions=box("actions",button("연결 목록",()=>dataHome(forChat)),button("연결 편집",()=>connectionForm(row,forChat)));
  openModal(row.name,box("formbody",trail,tools,list,note,more),actions);
  let next="",ticket=0;
  async function loadPage(reset){
    const version=++ticket;
    if(reset){next="";list.replaceChildren();}
    more.hidden=true;note.textContent="조회 중…";
    try{
      const data=await rpc("dataBrowse",{id:row.id,folder:crumbs[crumbs.length-1]?.key||null,search:search.value,after:next});
      if(version!==ticket||!list.isConnected)return;
      if(!crumbs.length&&!search.value)trail.textContent=dataKinds[row.kind]+" · 연결 확인됨";
      for(const item of data.items){
        const go=button(item.name,()=>item.type==="folder"?browseData(row,forChat,[...crumbs,item]):dataItem(row,item,forChat,crumbs,search.value),
          "data-item",item.type==="folder"?"folder":"file");
        list.append(go);
      }
      next=data.next;more.hidden=!next;note.textContent=list.childElementCount?"":(next?"이 페이지에 일치하는 항목이 없습니다.":"조회 가능한 항목이 없습니다.");
    }catch(e){if(version===ticket&&list.isConnected){note.textContent=e.message;if(!crumbs.length)trail.textContent=dataKinds[row.kind]+" · 조회 실패";}}
  }
  search.addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.isComposing){e.preventDefault();loadPage(true);}});
  await loadPage(true);
}

async function dataItem(row,item,forChat,crumbs,search){
  const fields=box("formbody"),preview=box("data-preview"),status=el("p","fine","");
  const args={id:row.id,key:item.key};
  let token=null,version=0,cols=[];
  const back=button("목록",()=>browseData(row,forChat,crumbs,search));
  const attach=button(forChat?"대화에 첨부":"새 대화에 첨부",async()=>{
    if(!token)return;
    if(!forChat)chooseThread(null,null,"",null);
    await editChatAttachments(async d=>{
      const attachment=await rpc("dataAttach",{token,attachment:d.attachment?.key||null});
      token=null;d.attachment=attachment;d.messageId=null;modal.close();$("#chatInput")?.focus();
    });
    if(token&&modal.open)status.textContent=draft().error;
  },"primary","attachment");
  attach.disabled=true;
  const show=button("조회",()=>load(),"secondary");
  openModal(item.name,fields,preview,status,box("actions",back,show,attach));
  async function invalidate(){
    version++;attach.disabled=true;preview.replaceChildren();status.textContent="";
    const old=token;token=null;if(old)await rpc("dataDiscard",{token:old});
  }
  modalCleanup=()=>{version++;if(token)return rpc("dataDiscard",{token});};
  let op=null,group=null,metric=null,limit=null;
  let tableauChecks=[];
  if(row.kind==="tableau"){
    limit=el("input");limit.type="number";limit.min=1;limit.max=1000;limit.value="100";
    limit.addEventListener("input",()=>invalidate().catch(showError));
    fields.append(field("가져올 최대 행 수",limit));
    if(item.type==="datasource"){
      show.disabled=true;status.textContent="필드 조회 중…";
      try{cols=await rpc("dataColumns",args);}catch(e){if(fields.isConnected)status.textContent=e.message;return;}
      if(!fields.isConnected)return;
      const choices=box("data-items");
      for(const [i,name] of cols.entries()){
        const cb=el("input");cb.type="checkbox";cb.checked=i<4;cb.value=name;
        cb.addEventListener("change",()=>invalidate().catch(showError));
        const label=el("label","toggle");label.append(cb,document.createTextNode(name));choices.append(label);tableauChecks.push(cb);
      }
      fields.append(field("조회 필드 (최대 24개)",choices));show.disabled=!cols.length;status.textContent=cols.length?"":"조회 가능한 필드가 없습니다.";
    }else{await load();}
  }else if(item.type==="table"){
    show.disabled=true;status.textContent="열 조회 중…";
    try{cols=await rpc("dataColumns",args);}catch(e){if(fields.isConnected)status.textContent=e.message;return;}
    if(!fields.isConnected)return;
    op=select([["rows","표본 행"],["COUNT","행 수"],["SUM","합계"],["AVG","평균"],["MIN","최솟값"],["MAX","최댓값"]],"rows");
    group=select([["","전체"],...cols.map(v=>[v,v])],"");metric=select(cols.map(v=>[v,v]),cols[0]);
    limit=el("input");limit.type="number";limit.min=1;limit.max=1000;limit.value="100";
    const groupField=field("그룹 기준",group),metricField=field("집계할 열",metric);
    fields.append(field("조회 방식",op),groupField,metricField,field("가져올 최대 행 수",limit),
                  el("small","fine","표본은 지정한 행만 읽습니다. 집계는 테이블 전체에서 계산합니다."));
    const change=()=>{groupField.hidden=op.value==="rows";metricField.hidden=["rows","COUNT"].includes(op.value);invalidate().catch(showError);};
    [op,group,metric,limit].forEach(n=>n.addEventListener("input",change));change();show.disabled=false;status.textContent="";
  }else{await load();}
  async function load(){
    await invalidate();const own=version;status.textContent="데이터를 조회하고 있습니다…";
    try{
      const data=await rpc("dataPreview",{...args,fields:tableauChecks.filter(c=>c.checked).map(c=>c.value),operation:op?.value||"rows",group:group?.value||"",metric:metric?.value||"",limit:limit?Number(limit.value):100});
      if(!preview.isConnected||own!==version){await rpc("dataDiscard",{token:data.token});return;}
      token=data.token;status.textContent=data.note;
      if(data.columns){
        const table=el("table"),head=el("tr");data.columns.forEach(v=>head.append(el("th","",v)));table.append(head);
        for(const row of data.rows){const tr=el("tr");for(const v of row)tr.append(el("td","",v));table.append(tr);}preview.append(table);
      }else preview.append(el("pre","",data.text));
      attach.disabled=false;
    }catch(e){if(preview.isConnected&&own===version)status.textContent=e.message;}
  }
}

function connectionStatusText(row){
  const time=row.checkedAt?new Date(row.checkedAt*1000).toLocaleTimeString("ko-KR",{hour:"2-digit",minute:"2-digit"}):"";
  return [row.status,time].filter(Boolean).join(" · ");
}

async function sessionServices(){
  const thread=chatThread, attached=draft().attachment?.dataSources||[];
  const body=box("formbody"), loading=el("p","fine","상태 조회 중…");
  body.append(loading);
  openModal("서비스 상태",body,box("actions",button("데이터 연결 관리",()=>dataHome(true),"secondary")));
  const result=await rpc("serviceStatus",{thread});
  if(!body.isConnected||thread!==chatThread)return;
  body.replaceChildren();
  const section=(title,lines)=>{
    const group=box("formbody",el("h3","",title));
    for(const line of lines.length?lines:["없음"])group.append(el("span","fine",line));
    body.append(group);
  };
  const sourceName=s=>s.name===s.service?s.name:s.name+" ("+s.service+")";
  section("이 대화에서 사용",[
    ...attached.map(s=>"전송 대기 · "+sourceName(s)),
    ...result.sessionData.map(s=>"첨부한 데이터 · "+sourceName(s)),
    ...result.sessionAccounts.map(s=>"실행 계정 · "+s),
    ...result.sessionMcp.map(s=>"호출한 MCP · "+s)
  ]);
  section("데이터 연결",result.data.map(s=>sourceName(s)+" · "+connectionStatusText(s)));
  if(result.available.length)section("추가할 수 있는 데이터 서비스",[result.available.join(" · ")]);
  section("모델 계정",result.accounts.map(s=>s.name+" · "+s.status));
  if(result.mcp.length)section("외부 MCP",result.mcp.map(s=>s.name+" · "+s.status));
}

async function chatServiceCommand(text,direct=true){
  if(direct&&/^(?:\/연결|서비스 상태|연결 상태|연결된 서비스)(?:\s*(?:보여줘|확인|알려줘|보여주세요))?[?.! ]*$/i.test(text)){
    await sessionServices();return true;
  }
  const patterns={tableau:/태블로|테이블로|tableau/i,aws:/athena|아테나|aws/i,snowflake:/snowflake|스노우플레이크/i,
    databricks:/databricks|데이터브릭스/i,oracle:/oracle|오라클/i,postgresql:/postgres(?:ql)?|포스트그레스/i,
    onedrive:/onedrive|원드라이브/i,gdrive:/google\s*drive|구글\s*드라이브/i};
  const kind=Object.keys(patterns).find(k=>patterns[k].test(text));
  const credentialForm=kind&&/(?:personalAccessTokenSecret|토큰\s*(?:비밀\s*값|시크릿)|PAT\s*(?:secret|비밀\s*값)|비밀번호)\s*[:=]\s*\S/i.test(text);
  if(credentialForm){
    connectionForm(null,true,kind);
    toast("인증 값은 연결 양식에 입력해 주세요.");return true;
  }
  if(!direct||!kind)return false;
  // Only intercept a whole command naming one service. Leave comparisons,
  // diagnostics, quoted requests and explanations in the conversation.
  const request=text.replace(patterns[kind],"@").trim();
  const exact=request.match(/^(?:내\s*)?@(?:에|와|과|가|는|의|를|을)?\s*(?:계정\s*)?연결(.*)$/i);
  if(!exact)return false;
  const action=exact[1].trim();
  if(/^(?:됐(?:어|나요|니|나)?|되었(?:어|나요|니|나)?|(?:되어|돼)\s*있(?:어|나요|니|나)?|(?:상태|여부)(?:를|가)?\s*(?:확인|알려|보여)?(?:해)?\s*(?:줘|주세요)?)[?.! ]*$/i.test(action)){
    await sessionServices();return true;
  }
  if(/^(?:을\s*)?(?:해\s*(?:줘|주세요)|하기|추가)?[.! ]*$/i.test(action)){
    const rows=(await rpc("dataList")).filter(r=>r.kind===kind);
    if(rows.length===1)await browseData(rows[0],true);
    else if(rows.length)await dataHome(true);
    else connectionForm(null,true,kind);
    return true;
  }
  return false;
}
