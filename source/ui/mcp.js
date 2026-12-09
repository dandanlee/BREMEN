"use strict";

const mcpFamilies=[["codex","GPT"],["gemini","Gemini"],["claude","Claude"]];

function mcpCheck(label,checked,change){
  const input=el("input");input.type="checkbox";input.checked=checked;input.onchange=()=>change(input.checked);
  const row=el("label","mcp-check");row.append(input,el("span","",label));return row;
}

async function mcpHome(){
  const servers=await rpc("mcpList");
  const list=box("formbody");
  for(const s of servers){
    const meta=s.models.map(k=>mcpFamilies.find(([id])=>id===k)?.[1]).join(" · ");
    const toggle=button(s.enabled?"끄기":"켜기",async()=>{
      await rpc("mcpManage",{id:s.id,version:s.version,enabled:!s.enabled});await sync(true);await mcpHome();
    });
    const remove=()=>openModal("MCP 연결 삭제",el("p","dialog-subject",s.name),
      box("actions",button("취소",mcpHome),button("연결 삭제",async()=>{
        await rpc("mcpManage",{id:s.id,version:s.version,remove:true});await sync(true);await mcpHome();
      },"danger")));
    list.append(box("project-file",box("grow",el("strong","",s.name),el("p","fine",(s.enabled?"사용 중":"꺼짐")+" · 도구 "+s.allowed.length+"개 · "+meta)),
      button("편집",()=>mcpForm(s)),toggle,button("삭제",remove,"quiet")));
  }
  if(!servers.length)list.append(el("p","fine","등록된 서버 없음"));
  openModal("외부 MCP 연결",list,box("actions",button("서버 추가",()=>mcpForm(),"primary","plus")));
}

function mcpForm(saved=null){
  const name=el("input"),url=el("input"),command=el("input"),args=el("textarea"),token=el("input"),values=el("textarea");
  const config=saved?.config||{};
  name.maxLength=80;name.value=saved?.name||"";name.placeholder="예: 업무 자료 검색";
  url.value=config.url||"";url.placeholder="https://example.com/mcp";
  command.value=config.command||"";command.placeholder="/opt/homebrew/bin/서버프로그램";
  args.rows=3;args.value=(config.args||[]).join("\n");
  token.type="password";token.autocomplete="off";values.rows=2;values.spellcheck=false;values.autocomplete="off";
  values.placeholder='{"NAME":"value"}';
  const transport=select([["http","원격 서버 · Streamable HTTP"],["stdio","로컬 프로그램 · stdio"]],config.type||"http");
  const modelIds=new Set(saved?.models||mcpFamilies.map(([k])=>k));
  const creds=box("formbody"),endpoints=box("formbody"),tools=box("formbody");
  const remember=el("input");remember.type="checkbox";remember.checked=!window.bremenWindows&&(saved?.remember??true);
  const reuse=el("input");reuse.type="checkbox";reuse.checked=Boolean(saved?.hasSecret);
  const flag=(input,label)=>{const l=el("label","mcp-check");l.append(input,el("span","",label));return l;};
  let preview=null,allowed=new Set();
  const save=button("연결 저장",async()=>{
    if(!preview)return;
    await rpc("mcpSave",{name:name.value,token:preview,models:[...modelIds],allowed:[...allowed],remember:remember.checked,enabled:saved?.enabled??true});
    await sync(true);await mcpHome();
  },"primary");
  const reset=()=>{preview=null;allowed.clear();tools.replaceChildren();save.disabled=true;};
  function fields(){
    const http=transport.value==="http";
    endpoints.replaceChildren(...(http?[field("서버 주소",url)]:[field("실행 파일",command),field("인수",args,"인수 한 개를 한 줄에 입력하세요.")]));
    creds.replaceChildren();
    if(saved?.hasSecret)creds.append(flag(reuse,"이 연결에 저장된 인증 값 사용"));
    if(http)creds.append(field("Bearer 토큰",token));
    creds.append(field(http?"추가 HTTP 헤더 (JSON)":"환경 변수 (JSON)",values));
    if(!window.bremenWindows)creds.append(flag(remember,"인증 값을 이 Mac의 키체인에 저장"));
    reset();
  }
  for(const control of [url,command,args,token,values,reuse])control.addEventListener("input",()=>{
    if([token,values,url,command,args].includes(control))reuse.checked=false;
    reset();
  });
  transport.onchange=()=>{reuse.checked=false;fields();};
  const fetchTools=button("도구 불러오기",async()=>{
    reset();
    const http=transport.value==="http";
    let extra;
    try{extra=JSON.parse(values.value.trim()||"{}");}catch{throw Error("헤더 또는 환경 변수를 JSON 객체로 입력해 주세요.");}
    const resp=await rpc("mcpProbe",{id:saved?.id,version:saved?.version,type:transport.value,url:url.value,command:command.value,
      args:args.value?args.value.split("\n"):[],token:token.value,[http?"headers":"env"]:extra,reuseSecret:reuse.checked});
    // If the owner edited the endpoint while it was being probed the old catalog must not be saved.
    if(!fetchTools.isConnected||generation!==submitted)return;
    preview=resp.token;
    const defaults=saved?saved.allowed:resp.tools.filter(t=>t.readOnly).map(t=>t.name);
    allowed=new Set(resp.tools.filter(t=>defaults.includes(t.name)).map(t=>t.name));
    tools.append(el("strong","","사용할 도구"));
    for(const t of resp.tools){
      const row=mcpCheck(t.name+(t.readOnly?" · 조회":" · 실행 전 승인"),allowed.has(t.name),on=>on?allowed.add(t.name):allowed.delete(t.name));
      row.title=t.description;tools.append(row);
    }
    if(!resp.tools.length)tools.append(el("p","fine","이 서버에서 제공하는 도구가 없습니다."));
    save.disabled=false;
  });
  let generation=0,submitted=0;
  fetchTools.addEventListener("click",()=>{submitted=generation;},true);
  for(const control of [transport,url,command,args,token,values,reuse])control.addEventListener("input",()=>{generation++;});
  const models=box("skill-meta");
  for(const [id,label] of mcpFamilies)models.append(mcpCheck(label,modelIds.has(id),on=>on?modelIds.add(id):modelIds.delete(id)));
  fields();
  openModal(saved?"MCP 연결 편집":"MCP 서버 추가",box("formbody",field("연결 이름",name),field("연결 방식",transport),endpoints,creds,el("strong","","사용할 모델"),models,fetchTools,tools),
    box("actions",button("취소",mcpHome),save));
  name.focus();
}

function messageMcp(){
  const d=draft(),servers=(state.mcpServers||[]).filter(s=>s.enabled),isDefault=d.mcpServers==null;
  if(!servers.length&&!d.mcpServers)return mcpHome();
  const available=new Set(servers.map(s=>s.id));
  let selected=new Set(isDefault?available:d.mcpServers.filter(k=>available.has(k))),automatic=isDefault;
  const list=box("formbody"),choices=box("formbody");
  const defaultRow=mcpCheck("연결 설정에 따라 자동 사용",automatic,on=>{
    automatic=on;if(on)selected=new Set(available);paint();
  });
  function paint(){
    choices.replaceChildren();
    for(const s of servers){
      const row=mcpCheck(s.name,selected.has(s.id),on=>on?selected.add(s.id):selected.delete(s.id));
      row.querySelector("input").disabled=automatic;choices.append(row);
    }
  }
  paint();list.append(defaultRow,choices,el("p","fine",servers.length?"제한 자료가 있는 업무는 서버를 직접 선택할 때만 외부 도구를 사용합니다.":"운영 설정에서 서버를 추가할 수 있습니다."));
  openModal("이번 업무의 MCP",list,box("actions",button("연결 관리",mcpHome),button("적용",()=>{
    d.mcpServers=automatic?null:[...selected];d.messageId=null;modal.close();updateComposer();
  },"primary")));
}

function mcpApprovalButton(p){
  const review=()=>{
    const details=el("pre","report",JSON.stringify(p.arguments,null,2));
    const decide=async allow=>{await rpc("mcpDecision",{id:p.id,allow});modal.close();await sync(true);};
    openModal("외부 도구 실행 승인",box("formbody",el("strong","",p.server+" · "+p.tool),el("p","fine",(p.terminal?"터미널 #":"업무 #")+num(p.number)+"에서 외부 서버에 전달할 인수입니다."),details),
      box("actions",button("거절",()=>decide(false)),button("이번 호출 승인",()=>decide(true),"primary")));
  };
  return button(p.server+" · "+p.tool+" 실행 확인",review,"secondary","review");
}
