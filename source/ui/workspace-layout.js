"use strict";
(()=>{
  const shell=document.querySelector(".shell");
  const panes={
    rail:{node:$("#workspaceRail"),grip:$("#railDivider"),min:150,max:420},
    status:{node:$("#statusPanel"),grip:$("#statusDivider"),toggle:$("#statusToggle"),label:"업무 현황",min:260,max:540}
  };
  let saved={};
  try{saved=JSON.parse(localStorage.getItem("bremen.workspace.panes")||"{}")||{};}catch{}
  for(const [key,p] of Object.entries(panes)){
    p.width=Number.isFinite(saved[key]?.width)?Math.max(p.min,Math.min(p.max,saved[key].width)):null;
    // Ignore a collapsed sidebar saved by earlier versions, but keep its width.
    p.closed=key==="status"&&saved.status?.closed!==false;
  }
  function store(){
    try{localStorage.setItem("bremen.workspace.panes",JSON.stringify({...saved,...Object.fromEntries(Object.entries(panes).map(([key,p])=>[key,{width:p.width,closed:p.closed}]))}));}catch{}
  }
  function fit(){
    const width=shell.clientWidth||window.innerWidth;
    const floating=width<1000,show=!panes.status.closed&&$("#officePanel").hidden;
    const space=Math.max(0,width-496);
    let left=panes.rail.width??Math.max(216,Math.min(270,width*.19));
    let right=!show||floating?0:panes.status.width??Math.max(285,Math.min(360,width*.25));
    if(left+right>space){
      const extra=left+right-space;
      const cut=Math.min(extra,Math.max(0,right-panes.status.min));right-=cut;
      left=Math.max(Math.min(155,space),left-extra+cut);right=Math.min(right,space-left);
    }
    for(const [key,p] of Object.entries(panes)){
      const actual=Math.round(key==="rail"?left:right);
      shell.style.setProperty("--"+key+"-width",actual+"px");
      const hidden=key==="status"&&!show;
      p.node.hidden=hidden;p.grip.hidden=hidden||(key==="status"&&floating);
      if(p.toggle){
        p.toggle.setAttribute("aria-expanded",String(!hidden));
        p.toggle.title=p.label+(hidden?" 펼치기":" 접기");p.toggle.setAttribute("aria-label",p.toggle.title);
      }
      p.grip.setAttribute("aria-valuemin",String(Math.min(actual,p.min)));
      const reserved=key==="rail"?(show&&!floating?panes.status.min:0):panes.rail.min;
      p.grip.setAttribute("aria-valuemax",String(Math.max(actual,Math.min(p.max,space-reserved))));
      p.grip.setAttribute("aria-valuenow",String(actual));
    }
  }
  for(const [key,p] of Object.entries(panes)){
    const sign=key==="rail"?1:-1;
    const resize=value=>{p.width=Math.max(p.min,Math.min(Number(p.grip.getAttribute("aria-valuemax")),p.max,value));fit();};

    let drag=null;
    p.grip.onpointerdown=e=>{
      if(e.button!==0||drag)return;e.preventDefault();p.grip.focus();
      drag={id:e.pointerId,x:e.clientX,width:p.node.getBoundingClientRect().width};
      p.grip.setPointerCapture(e.pointerId);shell.classList.add("resizing");
    };
    p.grip.onpointermove=e=>{if(drag?.id===e.pointerId)resize(drag.width+sign*(e.clientX-drag.x));};
    const end=e=>{if(drag?.id!==e.pointerId)return;drag=null;shell.classList.remove("resizing");store();};
    p.grip.onpointerup=end;p.grip.onpointercancel=end;p.grip.onlostpointercapture=end;
    p.grip.onkeydown=e=>{
      if(e.key!=="ArrowLeft"&&e.key!=="ArrowRight")return;e.preventDefault();
      resize(p.node.getBoundingClientRect().width+(e.key==="ArrowRight"?1:-1)*sign*(e.shiftKey?32:12));store();
    };
  }
  window.fitWorkspace=fit;
  panes.status.toggle.onclick=()=>{
    panes.status.closed=!panes.status.closed;fit();store();
    if(!panes.status.closed){renderStatus();$("#statusClose").focus();}
  };
  $("#statusClose").onclick=()=>{panes.status.closed=true;fit();store();panes.status.toggle.focus();};
  document.addEventListener("keydown",e=>{
    if(e.key==="Escape"&&!e.defaultPrevented&&!panes.status.node.hidden&&!document.querySelector("dialog[open],.composer-disclosure[open],#workspaceMenu:not([hidden]),[role=menu]:not([hidden])")){
      $("#statusClose").onclick();
    }
  });
  fit();window.addEventListener("resize",fit);
})();
