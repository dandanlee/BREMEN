"use strict";

const dockLabels={staff:"업무 현황",floor:"사무실 배치",capacity:"동시 실행",hardware:"PC 리소스",quota:"구독 잔여량"};
let dockEditing=false,dockDrag=null,dockSaving=null,dockScrollSpeed=0,dockScrollFrame=0;
const dockBody=$("#dockBody"),dockEdit=$("#dockEdit");

dockEdit.addEventListener("click",()=>{
  if(!state)return;
  dockEditing=!dockEditing;
  dockEdit.textContent=dockEditing?"편집 완료":"배치 편집";
  dockEdit.setAttribute("aria-pressed",String(dockEditing));
  renderDock();
});

function dockOrder(kind){
  if(dockSaving?.kind===kind)return dockSaving.order;
  if(kind==="workRooms")return state.dockLayout?.workRooms||Object.keys(state.workRooms);
  if(kind==="orgRooms"){
    const rooms=state.officeRooms.filter(r=>r.registered).map(r=>r.id), saved=state.dockLayout?.orgRooms||[];
    return [...saved.filter(id=>rooms.includes(id)),...rooms.filter(id=>!saved.includes(id))];
  }
  return state.dockLayout?.[kind]||(kind==="cards"?["staff","floor","capacity"]:state.groupOrder);
}

async function moveDockItem(kind,id,target,keyboard=false){
  const order=dockOrder(kind).slice(),from=order.indexOf(id),to=order.indexOf(target);
  if(dockSaving||from<0||to<0||from===to)return;
  order.splice(to,0,order.splice(from,1)[0]);
  dockSaving={kind,order};
  renderDock();
  try{
    const saved=await rpc("dockOrder",{kind,order});
    state.dockLayout={...state.dockLayout,[kind]:saved};
    if(keyboard)toast((kind==="cards"?dockLabels[id]:kind==="workRooms"?state.workRooms[id]:kind==="orgRooms"?state.officeRooms.find(r=>r.id===id)?.name:state.groups[id][0])+" · "+(to+1)+"번째");
  }catch(e){showError(e);}
  finally{
    dockSaving=null;renderDock();
    if(keyboard)dockBody.querySelector('[data-grip="'+kind+'-'+id+'"]')?.focus();
  }
}

function stopDockDrag(){
  dockDrag=null;dockScrollSpeed=0;
  cancelAnimationFrame(dockScrollFrame);dockScrollFrame=0;
  dockBody.querySelectorAll(".dock-target,.dock-dragging").forEach(n=>n.classList.remove("dock-target","dock-dragging"));
}

function scrollDock(){
  dockScrollFrame=0;
  if(!dockDrag||!dockScrollSpeed)return;
  dockBody.scrollTop+=dockScrollSpeed;
  dockScrollFrame=requestAnimationFrame(scrollDock);
}
dockBody.addEventListener("dragover",e=>{
  if(!dockDrag)return;
  const rect=dockBody.getBoundingClientRect();
  const edge=Math.min(48,rect.height/5);
  dockScrollSpeed=e.clientY<rect.top+edge?-9:e.clientY>rect.bottom-edge?9:0;
  if(dockScrollSpeed&&!dockScrollFrame)dockScrollFrame=requestAnimationFrame(scrollDock);
});
dockBody.addEventListener("dragleave",e=>{if(!dockBody.contains(e.relatedTarget))dockScrollSpeed=0;});

function movableDockItem(node,handle,kind,id){
  handle.draggable=true;handle.dataset.grip=kind+"-"+id;
  handle.addEventListener("dragstart",e=>{
    if(dockSaving){e.preventDefault();return;}
    e.stopPropagation();
    e.dataTransfer.setData("text/plain",id);e.dataTransfer.effectAllowed="move";
    dockDrag={kind,id};node.classList.add("dock-dragging");
  });
  handle.addEventListener("dragend",()=>{
    if(dockDrag){stopDockDrag();renderDock();}
  });
  node.addEventListener("dragover",e=>{
    if(dockDrag?.kind!==kind)return;
    e.preventDefault();e.dataTransfer.dropEffect="move";
    dockBody.querySelector(".dock-target")?.classList.remove("dock-target");
    if(dockDrag.id!==id)node.classList.add("dock-target");
  });
  node.addEventListener("drop",e=>{
    if(dockDrag?.kind!==kind)return;
    e.preventDefault();e.stopPropagation();
    const source=dockDrag.id;
    stopDockDrag();
    if(source===id)renderDock();else moveDockItem(kind,source,id);
  });
  handle.addEventListener("keydown",e=>{
    if(e.altKey||e.ctrlKey||e.metaKey)return;
    const step=kind!=="cards"?{ArrowLeft:-1,ArrowRight:1,ArrowUp:-2,ArrowDown:2}:{ArrowUp:-1,ArrowDown:1};
    if(!(e.key in step))return;
    e.preventDefault();
    const order=dockOrder(kind);
    moveDockItem(kind,id,order[order.indexOf(id)+step[e.key]],true);
  });
}

const pendingFold=new Map();
function isDockCollapsed(id){
  return pendingFold.get(id)??state.dockLayout?.collapsed?.includes(id)??false;
}
async function foldDockCard(id,collapsed){
  if(pendingFold.has(id)||isDockCollapsed(id)===collapsed)return;
  pendingFold.set(id,collapsed);
  renderDock();
  try{
    await rpc("dockCollapsed",{card:id,collapsed});
    const saved=new Set(state.dockLayout.collapsed);
    if(collapsed)saved.add(id);else saved.delete(id);
    state.dockLayout.collapsed=[...saved];
  }catch(e){showError(e);}
  finally{pendingFold.delete(id);renderDock();}
}

function updateFold(section,id){
  const collapsed=isDockCollapsed(id),toggle=section.querySelector(".dock-toggle");
  toggle.setAttribute("aria-expanded",String(!collapsed));
  toggle.lastChild.textContent=collapsed?"▸":"▾";
  section.querySelector(".dock-card-content").hidden=collapsed;
}

function dockSection(id,content,movable=true,label=dockLabels[id]){
  const section=box("dock-section");section.dataset.card=id;
  const header=box("dock-card-header");
  const toggle=button("",()=>foldDockCard(id,!isDockCollapsed(id)),"dock-toggle");
  toggle.type="button";toggle.dataset.fold=id;
  toggle.setAttribute("aria-controls","dock-content-"+id);
  toggle.append(document.createTextNode(label),el("span","dock-chevron"));
  toggle.lastChild.setAttribute("aria-hidden","true");header.append(toggle);
  if(movable&&dockEditing){
    const grip=el("button","dock-grip");
    grip.type="button";grip.setAttribute("aria-label",label+" 카드 이동");
    grip.title="드래그 또는 위·아래 방향키로 순서 변경";
    grip.append(el("span","grip-dots","⠿"));
    header.append(grip);movableDockItem(section,grip,"cards",id);
  }
  const body=box("dock-card-content",content);
  body.id="dock-content-"+id;
  section.append(header,body);
  updateFold(section,id);
  return section;
}
