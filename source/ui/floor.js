"use strict";

function floorRoomOrder(collaboration,desks){
  const meeting=collaboration.occupants?.meeting?.length&&collaboration.rooms.meeting;
  return [...new Set(desks),...(meeting?["meeting"]:[])];
}

// One connected floor, with fixed desks and a central corridor. Coordinates are
// logical pixels so resizing never changes room order or character destinations.
function officeFloorLayout(view,desks,collaboration){
  const width=400,rooms=[],people=[],byRoom={},pad=10,gap=24,roomWidth=(width-pad*2-gap)/2;
  let y=28;
  for(let row=0;row<desks.length;row+=2){
    const ids=desks.slice(row,row+2).filter(id=>view.groups[id]&&view.staff.byGroup[id]);
    const members=id=>view.people?.[id]||view.groups[id].slice(3).map((name,i)=>({id:id+"-"+i,name,phase:i?"reviewer":"author"}));
    const height=Math.max(108,...ids.map(id=>108+Math.max(0,Math.ceil(members(id).length/2)-1)*76));
    ids.forEach((id,col)=>{
      const room={id,name:view.groups[id][0],x:pad+col*(roomWidth+gap),y,w:roomWidth,h:height,kind:"department",col,index:row+col};
      const roster=members(id);room.count=roster.length;room.working=view.staff.byGroup[id].working;rooms.push(room);byRoom[id]=room;
      roster.forEach((p,index)=>people.push({...p,id:p.id||id+"-"+index,home:id,seat:index,x:room.x+room.w*(index%2?.73:.27),y:room.y+57+Math.floor(index/2)*76}));
    });
    y+=height+15;
  }
  const shared=floorRoomOrder(collaboration,[]),commonWidth=(width-pad*2-6*Math.max(0,shared.length-1))/Math.max(1,shared.length);
  for(const [i,id] of shared.entries()){
    const room={id,name:collaboration.rooms[id],x:pad+i*(commonWidth+6),y:y+8,w:commonWidth,h:104,kind:"shared",index:i};
    rooms.push(room);byRoom[id]=room;
  }
  const layout={width,height:y+(shared.length?128:14),rooms,people,byRoom,hall:width/2};
  const locations=officeFloorPeople(layout,view,collaboration),largest=Math.max(0,...shared.map(id=>locations.filter(p=>p.location===id).length));
  const commonHeight=Math.max(104,84+(Math.ceil(largest/3)-1)*22);
  for(const room of rooms)if(room.kind==="shared")room.h=commonHeight;
  if(shared.length)layout.height=y+8+commonHeight+16;
  return layout;
}

function officeFloorPeople(layout,view,collaboration){
  const slots={};
  return layout.people.map(person=>{
    const worker=view.active.find(a=>a.memberId===person.id||(!a.memberId&&a.agent===person.name&&a.group===person.home));
    const inMeeting=layout.byRoom.meeting&&worker&&officeMeetingFor(worker,collaboration);
    const location=inMeeting?"meeting":person.home;
    const room=layout.byRoom[location]||layout.byRoom[person.home];
    const index=slots[location]||0;slots[location]=index+1;
    let x=person.x,y=person.y;
    if(location!==person.home){
      if(room.kind==="shared"){
        x=room.x+room.w*(index%3+1)/4;y=room.y+54+Math.floor(index/3)*22;
      }else{x=room.x+room.w*(index%2?.73:.27);y=room.y+57+Math.floor(index/2)*76;}
    }
    return {...person,x,y,location,working:!!worker,worker};
  });
}

function officeWalkPath(layout,person,event){
  const from=layout.byRoom[event.origin],to=layout.byRoom[event.dest];
  if(!from||!to||from.id===to.id)return [];
  const home=layout.people.find(p=>p.id===person.id);
  const start=from.id===person.home?[home.x,home.y]:[from.x+from.w/2,from.y+57];
  const exit=r=>r.kind==="shared"?[r.x+r.w/2,r.y-5]:[r.col?r.x-3:r.x+r.w+3,r.y+r.h-18];
  const a=exit(from),b=exit(to);
  const fromAisle=from.x+from.w/2,toAisle=to.x+to.w/2;
  return [start,[start[0],start[1]+25],[fromAisle,start[1]+25],[fromAisle,a[1]],a,
    [layout.hall,a[1]],[layout.hall,b[1]],b,[toAisle,b[1]],[toAisle,person.y+25],[person.x,person.y+25],[person.x,person.y]];
}

function officeWalkPoint(path,progress){
  if(!path.length)return null;
  const lengths=path.slice(1).map((p,i)=>Math.hypot(p[0]-path[i][0],p[1]-path[i][1]));
  let remaining=lengths.reduce((a,b)=>a+b,0)*Math.max(0,Math.min(1,progress));
  for(let i=0;i<lengths.length;i++){
    if(remaining<=lengths[i]&&lengths[i]>0){const t=remaining/lengths[i];return [path[i][0]+(path[i+1][0]-path[i][0])*t,path[i][1]+(path[i+1][1]-path[i][1])*t];}
    remaining-=lengths[i];
  }
  return path[path.length-1];
}

const officePixelColors=["#578b91","#8b7eaa","#b78267","#6787ac","#829769","#b58294"];
function officePixelColor(id){return officePixelColors[[...id].reduce((n,c)=>n+c.charCodeAt(0),0)%officePixelColors.length];}
function floorRect(c,x,y,w,h,color){c.fillStyle=color;c.fillRect(Math.round(x),Math.round(y),Math.round(w),Math.round(h));}
function floorText(c,text,x,y,max=160,color="#344553",size=11,weight=500){
  c.fillStyle=color;c.font=weight+" "+size+"px -apple-system, BlinkMacSystemFont, sans-serif";c.textAlign="center";
  let label=String(text);if(c.measureText(label).width>max){while(label.length&&c.measureText(label+"…").width>max)label=label.slice(0,-1);label+="…";}
  c.fillText(label,Math.round(x),Math.round(y));
}
function floorPlant(c,x,y){
  floorRect(c,x-4,y,8,7,"#bba88a");floorRect(c,x-5,y,10,2,"#a28a6b");floorRect(c,x-1,y-9,2,10,"#527c61");
  floorRect(c,x-7,y-8,6,4,"#8faa7a");floorRect(c,x+1,y-12,6,5,"#6c936b");floorRect(c,x-4,y-14,4,6,"#88a477");
}
function floorDesk(c,x,y,working){
  floorRect(c,x-27,y-8,54,22,"#bab4a4");floorRect(c,x-28,y-11,56,19,"#d5c5ac");floorRect(c,x-27,y-10,54,2,"#e9ddca");
  floorRect(c,x-23,y+8,4,9,"#8e877b");floorRect(c,x+19,y+8,4,9,"#8e877b");
  floorRect(c,x-11,y-26,23,15,"#435563");floorRect(c,x-9,y-24,19,11,working?"#96c9d8":"#b6c4c9");
  floorRect(c,x-2,y-11,5,3,"#64737a");floorRect(c,x-7,y-8,15,2,"#7e8889");
  floorRect(c,x-9,y-3,18,5,"#edf0ed");floorRect(c,x+17,y-7,5,6,"#f5f0df");floorRect(c,x+18,y-8,3,2,"#9f8e77");
  floorRect(c,x-9,y+15,18,5,"#647583");floorRect(c,x-7,y+20,14,4,"#526777");
  if(working){floorRect(c,x-7,y-21,12,2,"#d5f3f6");floorRect(c,x-7,y-17,8,1,"#6ea5b9");}
}
function floorSharedFurniture(c,r){
  const x=r.x+r.w/2,y=r.y+48;
  floorRect(c,x-25,y-9,50,27,"#bdac92");floorRect(c,x-25,y-11,50,24,"#d9c9ae");
  for(const dx of [-15,9]){floorRect(c,x+dx,y-20,11,8,"#768b98");floorRect(c,x+dx,y+19,11,8,"#768b98");}
  floorRect(c,x-5,y-5,10,10,"#f5f2e8");
}
function officeFloorBackground(c,layout,view){
  const {width,height}=layout;
  floorRect(c,0,0,width,height,"#d6dfe0");floorRect(c,4,4,width-8,height-8,"#ece8dd");
  for(let y=12;y<height;y+=12)floorRect(c,5,y,width-10,1,"#e1ddd3");
  floorRect(c,188,25,24,height-47,"#c8d7d5");
  for(let y=33;y<height-22;y+=16)floorRect(c,192,y,16,1,"#b9ccca");
  floorText(c,"B R E M E N  O F F I C E",width/2,17,220,"#6c858b",9,650);
  for(const room of layout.rooms){
    const {x,y,w,h}=room;
    floorRect(c,x-2,y+3,w+4,h+1,"#b1bec1");floorRect(c,x,y,w,h,"#f5f2e9");
    for(let yy=y+28;yy<y+h-4;yy+=13)floorRect(c,x+3,yy,w-6,1,"#eae7dc");
    floorRect(c,x,y,w,5,"#bdcbd0");floorRect(c,x,y,4,h,"#d2dce0");floorRect(c,x+w-4,y,4,h,"#aebfc5");
    if(room.kind==="department"){
      const door=room.col?x-1:x+w-4;
      floorRect(c,door,y+h-29,5,22,"#e5e2d7");floorRect(c,door+(room.col?0:3),y+h-29,2,22,"#bfa787");
      const label=view.teamLabels?.[room.id];
      if(label?.division){
        floorText(c,label.division,x+w/2,y+14,w-18,"#687c86",8,550);
      }else{
        floorRect(c,x+9,y+6,28,4,"#a7c9d6");floorRect(c,x+40,y+6,28,4,"#c1dce4");
      }
      floorText(c,label?.name||room.name,x+w/2,y+(label?.division?27:24),w-24,"#354d5a",12,650);
      const members=layout.people.filter(p=>p.home===room.id);
      for(const p of members){
        const active=view.active.some(a=>a.memberId===p.id||(!a.memberId&&a.agent===p.name&&a.group===p.home));
        floorDesk(c,p.x,p.y,active);
        floorText(c,p.deskLabel||p.name,p.x,p.y+43,w/2-8,"#61717b",9.5,500);
      }
      if(!members.length){floorDesk(c,x+w/2,y+56,false);floorText(c,"담당자 배치 대기",x+w/2,y+96,w-20,"#819096",10);}
      if(members.length<2)floorPlant(c,x+w-18,y+h-20);
    }else{
      floorRect(c,x+w/2-11,y,22,5,"#e5e2d7");
      floorText(c,room.name,x+w/2,y+22,w-12,"#496171",10.5,650);floorSharedFurniture(c,room);
    }
  }
  floorText(c,"ENTRANCE",width/2,height-8,100,"#8c9b9e",8,600);
}

function officePixelPerson(c,p,x,y,tick,walking=false){
  x=Math.round(x);y=Math.round(y+11);const step=tick%2,shirt=officePixelColor(p.id),skin="#dfb696";
  c.fillStyle="#52626b24";c.beginPath();c.ellipse(x,y+11,10,3,0,0,Math.PI*2);c.fill();
  floorRect(c,x-6,y-18,12,4,"#47525c");floorRect(c,x-8,y-14,16,7,"#47525c");
  floorRect(c,x-6,y-13,12,10,skin);floorRect(c,x-6,y-13,12,3,"#47525c");floorRect(c,x+2,y-8,2,2,"#5b514a");
  floorRect(c,x-6,y-3,12,10,shirt);floorRect(c,x-8,y,2,7,shirt);floorRect(c,x+6,y,2,7,shirt);
  const hand=p.working&&!walking?step*2:0;
  floorRect(c,x-9,y+5-hand,3,3,skin);floorRect(c,x+6,y+5-(hand?0:2),3,3,skin);
  floorRect(c,x-5,y+7,4,5+(walking?step*2:0),"#495f70");floorRect(c,x+1,y+7,4,5+(walking?(1-step)*2:0),"#495f70");
  floorRect(c,x-6,y+12+(walking?step*2:0),5,2,"#364a59");floorRect(c,x+1,y+12+(walking?(1-step)*2:0),5,2,"#364a59");
  if(p.working&&!walking){
    c.save();c.shadowColor="#17394b55";c.shadowBlur=5;c.shadowOffsetY=2;
    floorRect(c,x-25,y-44,50,23,"#235b78");c.restore();
    floorRect(c,x-3,y-21,6,5,"#235b78");
    floorText(c,p.worker?.phase==="reviewer"?"검토 중":"업무 중",x,y-29,44,"#ffffff",11,700);
  }
}

let officeFloorAnimation=null;
function paintOfficeFloor(canvas,layout,view,collaboration,fresh){
  if(officeFloorAnimation){cancelAnimationFrame(officeFloorAnimation.frame);officeFloorAnimation.cleanup?.();}
  const c=canvas.getContext?.("2d");if(!c)return;
  const ratio=Math.min(2,window.devicePixelRatio||1),reduced=window.matchMedia?.("(prefers-reduced-motion: reduce)");
  canvas.width=layout.width*ratio;canvas.height=layout.height*ratio;c.scale(ratio,ratio);c.imageSmoothingEnabled=false;
  const background=document.createElement("canvas");background.width=canvas.width;background.height=canvas.height;
  const base=background.getContext("2d");base.scale(ratio,ratio);officeFloorBackground(base,layout,view);
  const people=officeFloorPeople(layout,view,collaboration),animation={frame:0,last:0};officeFloorAnimation=animation;
  function draw(stamp){
    if(officeFloorAnimation!==animation||!canvas.isConnected)return;
    const now=Date.now()/1000,stillMoving=people.some(p=>collaboration.recent.some(e=>e.who===p.name&&fresh.has(e.id)&&now-e.at<3));
    const moving=!reduced?.matches&&(people.some(p=>p.working)||stillMoving);
    if(stamp-animation.last>=100||!animation.last||!moving){
      animation.last=stamp;c.clearRect(0,0,layout.width,layout.height);c.drawImage(background,0,0,layout.width,layout.height);
      const figures=people.map(p=>{
        const e=collaboration.recent.find(e=>e.who===p.name&&fresh.has(e.id)&&now-e.at>=0&&now-e.at<3);
        const path=e&&!reduced?.matches?officeWalkPath(layout,p,e):[],progress=e?(now-e.at)/3:1;
        const point=path.length?officeWalkPoint(path,progress):[p.x,p.y];
        if(path.length){c.save();c.strokeStyle="#648d9c50";c.lineWidth=2;c.setLineDash([2,4]);c.beginPath();path.forEach((p,i)=>i?c.lineTo(...p):c.moveTo(...p));c.stroke();c.restore();}
        return {p,x:point[0],y:point[1],walking:!!path.length};
      }).sort((a,b)=>a.y-b.y);
      for(const f of figures)officePixelPerson(c,f.p,f.x,f.y,reduced?.matches?0:Math.floor(now*4),f.walking);
    }
    if(moving)animation.frame=requestAnimationFrame(draw);
  }
  const preferenceChanged=()=>{cancelAnimationFrame(animation.frame);animation.last=0;animation.frame=requestAnimationFrame(draw);};
  reduced?.addEventListener?.("change",preferenceChanged);
  animation.cleanup=()=>reduced?.removeEventListener?.("change",preferenceChanged);
  animation.frame=requestAnimationFrame(draw);
}

