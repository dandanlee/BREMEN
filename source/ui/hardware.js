"use strict";

const hardwarePanel=(()=>{
  if(window.bremenWindows)return null;
  const panel=$("#hardwarePanel"), heading=el("h3","","PC 리소스");
  const clockLabel=el("time","hardware-time","");
  const gpuList=box("hardware-gpus"), gpuRows=new Map();
  const number=new Intl.NumberFormat("ko-KR",{maximumFractionDigits:1});
  const coreNumber=new Intl.NumberFormat("ko-KR",{maximumFractionDigits:2});
  const time=new Intl.DateTimeFormat("ko-KR",{hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
  const interval=3000;
  const system={method:"hostResources"},graphics={method:"gpuResources"};

  function row(type,title,tip){
    const group=el("div","hardware-row "+type);
    const label=el("span","hardware-label",title),percent=el("strong","hardware-percent");
    const track=el("div","hardware-track"),fill=el("span","hardware-fill");
    const amount=el("span","hardware-amount");
    group.title=tip;
    track.setAttribute("role","meter");track.setAttribute("aria-label",title+" 사용률");
    track.setAttribute("aria-valuemin","0");track.setAttribute("aria-valuemax","100");
    track.append(fill);
    group.append(box("hardware-line",label,percent),track,amount);
    return {group,label,percent,track,fill,amount};
  }
  function show(view,percent,amount,status){
    const valid=Number.isFinite(percent)&&percent>=0&&percent<=100;
    view.percent.textContent=valid?number.format(percent)+"%":status;
    view.amount.textContent=amount;view.amount.title=amount;
    view.track.classList.toggle("no-reading",!valid);
    view.track.setAttribute("aria-hidden",String(!valid));
    if(valid){
      view.fill.style.width=percent+"%";
      view.track.setAttribute("aria-valuenow",String(Math.round(percent*10)/10));
    }else{
      view.fill.style.removeProperty("width");view.track.removeAttribute("aria-valuenow");
    }
  }
  function bytes(value){
    const units=["B","KiB","MiB","GiB","TiB"];
    let i=0;
    while(value>=1024&&i<units.length-1){value/=1024;i++;}
    return number.format(value)+" "+units[i];
  }
  function status(source,now){
    if(source.failed)return "조회 불가";
    if(source.sample)return now-source.sample.at*1000>interval*3?"응답 지연":"";
    return source.started&&now-source.started>interval*3?"응답 지연":"측정 중";
  }
  const cpu=row("cpu","CPU","전체 논리 코어의 처리 시간을 기준으로 평균을 냅니다. 코어 수는 같은 사용률에 해당하는 환산값입니다.");
  const memory=row("memory","메모리","앱 메모리, 유선 메모리, 압축 메모리를 합산한 값과 전체 물리 메모리를 표시합니다.");
  panel.append(box("hardware-head",heading,clockLabel),cpu.group,memory.group,gpuList);

  function paint(){
    const now=Date.now(),systemStatus=status(system,now),gpuStatus=status(graphics,now);
    const c=systemStatus?null:system.sample?.cpu;
    const m=systemStatus?null:system.sample?.memory;
    const cp=c?.status==="ready"?c.percent:null;
    const cpuAmount=Number.isFinite(cp)?coreNumber.format(cp*c.cores/100)+" / "+c.cores+"코어 상당":
      c?.cores?"전체 논리 코어 "+c.cores+"개":"";
    show(cpu,cp,cpuAmount,systemStatus||(c?.status==="warming"?"측정 중":"조회 불가"));

    const measured=m?.status==="ready"&&m.totalBytes>0&&Number.isFinite(m.usedBytes);
    show(memory,measured?m.usedBytes/m.totalBytes*100:null,measured?bytes(m.usedBytes)+" / "+bytes(m.totalBytes):"",
      systemStatus||"조회 불가");

    const devices=graphics.sample?.devices||[];
    const current=new Set();
    for(const d of devices.length?devices:[{id:"unreported",name:""}]){
      current.add(d.id);
      let view=gpuRows.get(d.id);
      const title=d.name&&d.name!=="GPU"?"GPU · "+d.name:"GPU";
      if(!view){
        view=row("gpu",title,"막대는 GPU 활동률입니다. 아래 용량은 그래픽 드라이버가 보고한 메모리입니다.");
        gpuRows.set(d.id,view);gpuList.append(view.group);
      }
      view.label.textContent=title;view.track.setAttribute("aria-label",title+" 활동률");
      const kind={shared:"공유",system:"시스템",video:"VRAM",allocated:"할당"};
      let amount="";
      if(!gpuStatus){
        amount=Number.isFinite(d.memoryBytes)?(kind[d.memoryKind]||"메모리 사용")+" "+bytes(d.memoryBytes):
          devices.length?"GPU 메모리 수치 미제공":"GPU 드라이버 측정값 없음";
      }
      show(view,gpuStatus?null:d.percent,amount,gpuStatus||"활동률 미제공");
    }
    for(const [id,v] of gpuRows)if(!current.has(id)){v.group.remove();gpuRows.delete(id);}

    const stamp=Math.max(system.sample?.at||0,graphics.sample?.at||0);
    if(stamp){
      const date=new Date(stamp*1000);
      clockLabel.textContent=time.format(date);clockLabel.dateTime=date.toISOString();
      clockLabel.title="최근 측정 "+clockLabel.textContent+" · 약 3초 간격";
    }
  }
  async function read(source){
    if(source.pending)return;
    source.started=Date.now();source.pending=true;
    try{source.sample=await rpc(source.method);source.failed=false;}
    catch{source.failed=true;}
    finally{source.pending=false;paint();}
  }
  function refresh(){
    if(document.hidden)return;
    paint();read(system);read(graphics);
  }
  refresh();setInterval(refresh,interval);
  document.addEventListener("visibilitychange",refresh);
  return panel;
})();
