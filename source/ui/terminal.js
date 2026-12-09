"use strict";

const terminalCards=new Map();
const terminalRatios=new Map();
let terminalDesk,terminalGrid,terminalScroll,terminalKind,terminalAccount,terminalFolderButton,terminalAdd;
let terminalFolder="",terminalShape="",terminalZoom=null,terminalActive=null;
let terminalInitialized=false,terminalBooting=false,terminalPolling=false,terminalPollError="",terminalWidthFrame=0;
let terminalPollAgain=false;
const visibleTerminals=()=>page==="chat"&&officeMode==="cli"&&terminalDesk?.isConnected;
const terminalCountLabel=()=>"열린 터미널 "+terminalCards.size+"개";

function terminalButton(label,action,symbol){
  const b=button("",action,"term-icon",symbol);
  b.setAttribute("aria-label",label);b.title=label;
  return b;
}
function focusTerminal(){
  if(visibleTerminals())terminalCards.get(terminalZoom||terminalActive)?.term?.focus();
}
function terminalChoices(){
  const choices=[["shell","로컬 셸"],["office","BREMEN CLI · 새 세션"]];
  if(chatThread)choices.push(["continue","BREMEN CLI · 현재 대화"]);
  function update(selector,items,initial){
    const signature=JSON.stringify(items);
    if(selector.dataset.items!==signature){
      const previous=selector.value;
      selector.replaceChildren(...items.map(([id,label])=>{
        const option=el("option","",label);option.value=id;return option;
      }));
      selector.value=items.some(([id])=>id===previous)?previous:initial;
      selector.dataset.items=signature;
    }
  }
  update(terminalKind,choices,"shell");
  const profiles=availableAccounts().filter(p=>!lockedService(p)).map(p=>[p.id,accountLabel(p)]);
  update(terminalAccount,profiles,profiles.some(([id])=>id===state.settings.provider)?state.settings.provider:profiles[0]?.[0]);
  terminalAccount.hidden=terminalKind.value==="shell";
}
function renderTerminals(){
  if(!terminalDesk){
    terminalKind=el("select","term-select");terminalKind.setAttribute("aria-label","새 터미널 종류");
    terminalAccount=el("select","term-select term-account");terminalAccount.setAttribute("aria-label","새 터미널 AI 계정");
    terminalKind.addEventListener("change",terminalChoices);
    terminalAdd=button("새 터미널",()=>createTerminal(),"term-add","plus");
    terminalFolderButton=button("작업 폴더",async()=>{
      const folder=await rpc("chooseTerminalFolder");
      if(!folder)return;
      terminalFolder=folder;
      terminalFolderButton.lastChild.textContent=folder.split("/").filter(Boolean).pop()||"/";
      terminalFolderButton.title="새 터미널의 작업 폴더 · "+folder;
    },"term-folder","folder");
    terminalFolderButton.title="새 터미널의 작업 폴더 선택";
    const pending=box("term-mcp-approvals");pending.id="terminalMcpApprovals";
    const tools=box("term-toolbar",box("term-launch",terminalKind,terminalAccount,terminalAdd),pending,terminalFolderButton);
    terminalGrid=box("term-grid");terminalGrid.setAttribute("aria-label","터미널 카드");
    terminalScroll=box("term-scroll",terminalGrid);
    terminalDesk=box("terminal-desk",tools,terminalScroll);
    new ResizeObserver(()=>{
      cancelAnimationFrame(terminalWidthFrame);
      terminalWidthFrame=requestAnimationFrame(()=>{if(visibleTerminals())layoutTerminals();});
    }).observe(terminalScroll);
  }
  terminalChoices();
  if(terminalDesk.parentNode!==screen)screen.replaceChildren(terminalDesk);
  $("#terminalMcpApprovals").replaceChildren(...(state.mcpApprovals||[]).filter(p=>p.terminal).map(mcpApprovalButton));
  mountTerminals();
  layoutTerminals();
  if(!terminalInitialized&&!terminalBooting){
    terminalBooting=true;
    terminalAdd.disabled=true;
    (async()=>{
      try{
        const open=await rpc("terminalPoll",{cursors:{}});
        for(const item of open)receiveTerminal(item);
        terminalInitialized=true;
        if(!open.length)await createTerminal();
        else await pollTerminals();
      }catch(e){showError(e);}
      finally{terminalBooting=false;terminalAdd.disabled=false;layoutTerminals();}
    })();
  }else if(terminalInitialized)pollTerminals();
}
async function createTerminal(){
  const choice=terminalKind.value;
  const info=await rpc("terminalCreate",{kind:choice==="continue"?"office":choice,account:terminalAccount.value||null,
    project:chatProject,thread:choice==="continue"?chatThread:null,cwd:terminalFolder||null});
  terminalZoom=null;
  addTerminalCard(info);
  layoutTerminals(true);
  focusTerminal();
  await pollTerminals();
}
function addTerminalCard(info){
  if(terminalCards.has(info.id))return terminalCards.get(info.id);
  const name=info.number+" · "+info.title;
  const mark=el("span","term-mark","›_");mark.setAttribute("aria-hidden","true");
  const title=el("strong","term-card-title",name);
  const stateText=el("span","term-dimensions","");
  const editor=button("코드 편집",()=>editTerminalInput(terminalCards.get(info.id)),"term-editor-button");
  const size=terminalButton("터미널 "+info.number+" 최대화",()=>{
    terminalZoom=terminalZoom===info.id?null:info.id;
    terminalActive=info.id;
    layoutTerminals(true);focusTerminal();
  },"maximize");
  const close=terminalButton("터미널 "+info.number+" 닫기",async()=>{
    await rpc("terminalClose",{id:info.id});removeTerminalCard(info.id);focusTerminal();
  },"close");
  const heading=box("term-card-head",mark,title,stateText,editor,size,close);
  heading.title=[info.title,info.account,info.cwd].filter(Boolean).join(" · ");
  const pane=box("term-viewport");
  const card=el("section","term-card");
  card.setAttribute("aria-label","터미널 "+name);
  card.append(heading,pane);terminalGrid.append(card);
  const view={info,card,pane,size,stateText,term:null,cursor:0,ended:false,pendingOutput:[],inputQueue:[],writing:false,painting:0,resizeFrame:0};
  terminalCards.set(info.id,view);
  const activate=()=>{terminalActive=info.id;for(const v of terminalCards.values())v.card.classList.toggle("selected",v===view);};
  card.addEventListener("focusin",activate);
  card.addEventListener("pointerdown",activate);
  activate();
  mountTerminals();
  layoutTerminals(true);
  return view;
}
function editTerminalInput(view){
  if(!view?.term||view.ended||view.privateInput)throw Error("현재 입력할 수 있는 터미널을 선택해 주세요.");
  const {term,draft}=view;
  const original=draft.left+draft.right;
  const layout=original&&terminalDraftLayout(term,draft.left,draft.right);
  const text=el("textarea","terminal-editor");
  text.value=layout?original:"";text.spellcheck=false;text.setAttribute("aria-label","터미널 코드 편집");
  const apply=button("터미널에 입력",async()=>{
    if(view.privateInput||view.ended||view.writing)throw Error("터미널이 입력을 받을 때 다시 시도해 주세요.");
    const next=text.value;
    if(/[\x00-\x08\x0b-\x1f\x7f]/.test(next))throw Error("터미널 제어 문자는 입력할 수 없습니다.");
    if(next.includes("\n")&&!term.modes.bracketedPasteMode)throw Error("현재 프로그램의 여러 줄 붙여넣기가 꺼져 있습니다.");
    if(layout&&next!==original){
      const anchor=layout.point(0);
      await eraseTerminalSelection(view,{text:original,start:0,end:original.length,cursor:draft.left.length,anchor});
    }
    if(next&&(!layout||next!==original)){
      await queueTerminalInput(view,term.modes.bracketedPasteMode?"\x1b[200~"+next+"\x1b[201~":next);
    }
    modal.close();focusTerminal();
  },"primary");
  openModal("터미널 코드 편집",text,box("actions",button("취소",()=>modal.close()),apply));
  text.focus();text.setSelectionRange(text.value.length,text.value.length);
}
function mountTerminals(){
  if(!visibleTerminals())return;
  for(const view of terminalCards.values()){
    if(view.term)continue;
    const term=new window.Terminal({cols:80,rows:24,cursorBlink:true,scrollback:3000,screenReaderMode:true,
      fontFamily:"Menlo, Monaco, monospace",fontSize:12,lineHeight:1.2,allowProposedApi:false,
      theme:{background:"#161b20",foreground:"#dfe6e8",cursor:"#b6cfe5",selectionBackground:"#3e5269",
        black:"#262d32",green:"#8ad0a3",blue:"#8dbbe1",yellow:"#e8ce91",red:"#efaaa5",brightBlack:"#829098"}});
    view.term=term;
    term.open(view.pane);
    term.textarea?.setAttribute("aria-label","터미널 "+view.info.number+" 입력");
    attachTerminalEditing(view);
    term.onData(data=>queueTerminalInput(view,data));
    view.observer=new ResizeObserver(()=>{
      cancelAnimationFrame(view.resizeFrame);
      view.resizeFrame=requestAnimationFrame(()=>fitTerminal(view));
    });
    view.observer.observe(view.pane);
    for(const data of view.pendingOutput)writeTerminalOutput(view,data);
    view.pendingOutput.length=0;
  }
}
function fitTerminal(view){
  if(!visibleTerminals()||view.card.hidden||!view.term)return;
  const {term,pane}=view,display=term.element.querySelector(".xterm-screen");
  if(!display||!pane.clientWidth||!pane.clientHeight)return;
  const rect=display.getBoundingClientRect(),cw=rect.width/term.cols,ch=rect.height/term.rows;
  if(!cw||!ch)return;
  const scroll=term.element.querySelector(".xterm-viewport");
  const gutter=scroll?scroll.offsetWidth-scroll.clientWidth:0;
  const cols=Math.max(2,Math.min(640,Math.floor((pane.clientWidth-gutter)/cw)));
  const rows=Math.max(1,Math.min(300,Math.floor(pane.clientHeight/ch)));
  if(cols!==term.cols||rows!==term.rows){
    term.resize(cols,rows);
    if(!view.ended)rpc("terminalResize",{id:view.info.id,cols,rows}).catch(e=>{if(terminalCards.has(view.info.id))showError(e);});
  }
  if(!view.ended)view.stateText.textContent=cols+"×"+rows;
}
async function queueTerminalInput(view,data){
  if(view.ended)return;
  view.inputQueue.push(data);
  if(view.writing)return;
  view.writing=true;
  try{
    while(view.inputQueue.length&&terminalCards.has(view.info.id)){
      if(typeof view.inputQueue[0]!=="string"){
        const plan=view.inputQueue.shift();
        try{await eraseTerminalSelection(view,plan);}
        catch(e){view.draft.reset();if(terminalCards.has(view.info.id))showError(e);}
        continue;
      }
      const nextEdit=view.inputQueue.findIndex(item=>typeof item!=="string");
      const batch=view.inputQueue.splice(0,nextEdit<0?view.inputQueue.length:nextEdit);
      if(!view.privateInput)for(const chunk of batch)view.draft.input(chunk);
      const input=batch.join("");
      for(let at=0;at<input.length;){
        let end=Math.min(at+8192,input.length);
        if(end<input.length&&/[\uD800-\uDBFF]/.test(input[end-1]))end--;
        const accepted=await rpc("terminalInput",{id:view.info.id,data:input.slice(at,end)});
        if(accepted)at=end;
        else{
          if(view.ended||!terminalCards.has(view.info.id))return;
          await new Promise(resolve=>setTimeout(resolve,16));
        }
      }
    }
  }catch(e){if(terminalCards.has(view.info.id))showError(e);}
  finally{view.writing=false;}
}
function writeTerminalOutput(view,bytes){
  view.painting++;
  view.term.write(bytes,()=>{view.painting--;});
}
function removeTerminalCard(id){
  const view=terminalCards.get(id);if(!view)return;
  terminalCards.delete(id);view.observer?.disconnect();cancelAnimationFrame(view.resizeFrame);
  view.draft?.reset();view.term?.dispose();view.card.remove();
  if(terminalZoom===id)terminalZoom=null;
  if(terminalActive===id)terminalActive=terminalCards.keys().next().value||null;
  layoutTerminals(true);
}
function receiveTerminal(item){
  const view=terminalCards.get(item.id)||addTerminalCard(item);
  view.privateInput=item.privateInput;
  if(view.privateInput)view.draft?.reset();
  if(item.inputNotice&&view.noticeNumber!==item.inputNotice.number){
    view.noticeNumber=item.inputNotice.number;view.draft?.reset();toast(item.inputNotice.message);
  }
  if(item.reset){view.draft?.reset();view.term?.reset();}
  if(item.data){
    const bytes=Uint8Array.from(atob(item.data),c=>c.charCodeAt(0));
    if(view.term)writeTerminalOutput(view,bytes);else view.pendingOutput.push(bytes);
  }
  view.cursor=item.cursor;
  if(item.exit!==null&&!view.ended){
    view.draft?.reset();
    view.ended=true;view.stateText.textContent="종료 "+item.exit;
    view.card.classList.add("exited");
    if(view.term)view.term.options.disableStdin=true;
  }
}
async function pollTerminals(){
  if(!terminalInitialized||!visibleTerminals())return;
  if(terminalPolling){terminalPollAgain=true;return;}
  terminalPollAgain=false;
  terminalPolling=true;
  // Include known cards only in reconciliation. A create or close can complete while this read is in flight.
  const known=new Set(terminalCards.keys());
  try{
    const cursors=Object.fromEntries(Array.from(terminalCards,([id,v])=>[id,v.cursor]));
    const items=await rpc("terminalPoll",{cursors}),ids=new Set(items.map(i=>i.id));
    for(const item of items)if(!known.has(item.id)||terminalCards.has(item.id))receiveTerminal(item);
    if(items.some(item=>item.more))terminalPollAgain=true;
    for(const id of known)if(!ids.has(id))removeTerminalCard(id);
    terminalPollError="";
  }catch(e){if(terminalPollError!==e.message){terminalPollError=e.message;showError(e);}}
  finally{
    terminalPolling=false;
    if(terminalPollAgain&&visibleTerminals())queueMicrotask(pollTerminals);
  }
}
window.terminalOutputReady=pollTerminals;
// Also reconcile after a hidden view, a backend reconnect, or the last process exit.
setInterval(pollTerminals,1500);

function layoutTerminals(force=false){
  if(!terminalGrid||!visibleTerminals())return;
  const n=terminalCards.size;
  $("#pageSub").textContent=terminalCountLabel();
  const cols=terminalZoom?1:Math.max(1,Math.min(Math.ceil(Math.sqrt(n)),Math.floor((terminalScroll.clientWidth+8)/215)));
  const rows=terminalZoom?1:Math.max(1,Math.ceil(n/cols));
  const shape=cols+"x"+rows,signature=shape+"|"+(terminalZoom||"")+"|"+n;
  if(!force&&terminalShape===signature)return;
  terminalShape=signature;
  if(!terminalRatios.has(shape)){
    let saved;
    try{saved=JSON.parse(localStorage.getItem("office.term.grid."+shape));}catch(e){}
    const valid=(values,len)=>Array.isArray(values)&&values.length===len&&values.every(v=>Number.isFinite(v)&&v>0);
    terminalRatios.set(shape,{x:valid(saved?.x,cols)?saved.x:Array(cols).fill(1),y:valid(saved?.y,rows)?saved.y:Array(rows).fill(1)});
  }
  terminalGrid.querySelectorAll(".term-divider,.term-empty").forEach(n=>n.remove());
  const ratio=terminalRatios.get(shape);
  const tracks=values=>values.map(v=>"minmax(0, "+v+"fr)").join(" 7px ");
  const apply=()=>{terminalGrid.style.gridTemplateColumns=tracks(ratio.x);terminalGrid.style.gridTemplateRows=tracks(ratio.y);};
  apply();
  terminalGrid.style.minHeight=(rows*115+(rows-1)*7)+"px";
  let index=0;
  for(const v of terminalCards.values()){
    v.card.hidden=Boolean(terminalZoom&&v.info.id!==terminalZoom);
    v.card.classList.toggle("selected",terminalActive===v.info.id);
    const restore=terminalZoom===v.info.id;
    const label="터미널 "+v.info.number+(restore?" 바둑판 복원":" 최대화");
    if(v.size.dataset.zoom!==String(restore)){v.size.replaceChildren(icon(restore?"restore":"maximize"));v.size.dataset.zoom=String(restore);}
    v.size.title=label;v.size.setAttribute("aria-label",label);v.size.setAttribute("aria-pressed",String(restore));
    if(v.card.hidden)continue;
    v.card.style.gridColumn=String((index%cols)*2+1);v.card.style.gridRow=String(Math.floor(index/cols)*2+1);index++;
    requestAnimationFrame(()=>fitTerminal(v));
  }
  if(!n&&!terminalBooting){
    terminalGrid.append(box("term-empty",el("p","","열린 터미널이 없습니다."),button("새 터미널",()=>createTerminal(),"term-add","plus")));
  }
  for(const axis of ["x","y"]){
    for(let i=0;i<ratio[axis].length-1;i++)terminalGrid.append(terminalDivider(axis,i,shape,ratio,apply));
  }
}
function terminalDivider(axis,i,shape,ratio,apply){
  const vertical=axis==="x",values=ratio[axis],bar=el("div","term-divider "+(vertical?"vertical":"horizontal"));
  bar.tabIndex=0;bar.setAttribute("role","separator");bar.setAttribute("aria-orientation",vertical?"vertical":"horizontal");
  bar.setAttribute("aria-label",(vertical?"열":"행")+" "+(i+1)+" 크기 조절");
  bar.title="드래그 또는 방향키로 크기 조절 · 두 번 클릭해 균등 배치";
  bar.style.gridColumn=vertical?String(i*2+2):"1 / -1";bar.style.gridRow=vertical?"1 / -1":String(i*2+2);
  const sum=()=>values[i]+values[i+1];
  const save=()=>{try{localStorage.setItem("office.term.grid."+shape,JSON.stringify(ratio));}catch(e){}};
  const aria=()=>bar.setAttribute("aria-valuenow",String(Math.round(100*values[i]/sum())));
  const size=()=>vertical?terminalGrid.clientWidth:terminalGrid.clientHeight;
  const perUnit=()=>(size()-7*(values.length-1))/values.reduce((a,b)=>a+b,0);
  let start=null,original;
  const set=value=>{
    const amount=sum(),minimum=Math.min(amount*.44,(vertical?90:64)/Math.max(perUnit(),1));
    values[i]=Math.max(minimum,Math.min(amount-minimum,value));values[i+1]=amount-values[i];
    apply();aria();
  };
  const coord=e=>vertical?e.clientX:e.clientY;
  bar.addEventListener("pointerdown",e=>{
    if(e.button!==0)return;
    start=coord(e);original=values[i];bar.setPointerCapture(e.pointerId);bar.classList.add("dragging");e.preventDefault();
  });
  bar.addEventListener("pointermove",e=>{if(start!==null)set(original+(coord(e)-start)/perUnit());});
  bar.addEventListener("lostpointercapture",()=>{start=null;bar.classList.remove("dragging");save();});
  bar.addEventListener("dblclick",()=>{set(sum()/2);save();});
  bar.addEventListener("keydown",e=>{
    const low=vertical?"ArrowLeft":"ArrowUp",high=vertical?"ArrowRight":"ArrowDown";
    if(e.key!==low&&e.key!==high&&e.key!=="Home")return;
    e.preventDefault();set(e.key==="Home"?sum()/2:values[i]+(e.key===low?-1:1)*24/perUnit());save();
  });
  aria();return bar;
}
