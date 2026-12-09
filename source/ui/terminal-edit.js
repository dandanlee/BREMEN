"use strict";

// A terminal selection is a range of screen cells. The PTY edits characters in
// its current input. Match both against the live cursor before sending any keys.
const terminalGraphemes=new Intl.Segmenter(undefined,{granularity:"grapheme"});
const terminalUnits=text=>Array.from(terminalGraphemes.segment(text),part=>part.segment);

function terminalDraftLayout(term,left,right){
  const direct=terminalDraftRows(term,left,right,0);
  if(direct)return direct;
  // Inline TUI prompts often redraw each continuation with the same left
  // margin as their prompt glyph. Require the real glyph and the full draft.
  const buffer=term.buffer.active,cy=buffer.baseY+buffer.cursorY;
  const height=left.split("\n").length+Math.ceil(2*left.length/Math.max(term.cols-4,1))+2;
  for(let y=cy;y>=Math.max(0,cy-height);y--){
    const marker=buffer.getLine(y)?.translateToString(true).match(/^ *[›❯>] /u);
    if(marker)return terminalDraftRows(term,left,right,marker[0].length);
  }
  return null;
}

function terminalDraftRows(term,left,right,margin){
  const buffer=term.buffer.active,cy=buffer.baseY+buffer.cursorY;
  const current=buffer.getLine(cy);
  if(!current||buffer.cursorX<margin)return null;
  const prefix=current.translateToString(false,margin,buffer.cursorX);
  const text=left+right,rows=new Map();
  function row(y){
    const line=buffer.getLine(y);
    if(!line||margin&&!/^ *[›❯>]? *$/u.test(line.translateToString(false,0,margin)))return null;
    return {line,text:line.translateToString(true,margin),offset:0};
  }
  let first=cy,last=cy;
  const middle=row(cy);
  if(!middle)return null;
  if(middle.text.length<prefix.length)middle.text=prefix;
  middle.offset=left.length-prefix.length;
  rows.set(cy,middle);
  // Some line editors explicitly redraw a full row and move to the next
  // instead of triggering the emulator's automatic wrap.
  function seam(previous,next,expected){
    if(next.line.isWrapped)return "";
    if(expected==="\n")return "\n";
    if(margin)return expected===" "&&!previous.text.endsWith(" ")&&!next.text.startsWith(" ")?" ":"";
    if(previous.line.translateToString(false,margin)===previous.text)return "";
    return "\n";
  }
  function wideWrap(previous,next){
    return next.line.isWrapped&&next.line.getCell(0)?.getWidth()===2&&previous.text.endsWith(" ")
      &&previous.line.translateToString(false,margin)===previous.text;
  }
  while(rows.get(first).offset>0){
    const next=rows.get(first),previous=row(first-1);
    if(!previous)return null;
    if(wideWrap(previous,next)){
      const length=Math.min(next.offset,previous.text.length);
      if(previous.text.slice(-length)!==text.slice(next.offset-length,next.offset))previous.text=previous.text.slice(0,-1);
    }
    previous.break=seam(previous,next,text[next.offset-1]);
    previous.offset=next.offset-previous.text.length-previous.break.length;
    rows.set(--first,previous);
  }
  while(rows.get(last).offset+rows.get(last).text.length<text.length){
    const previous=rows.get(last),next=row(last+1);
    if(!next)return null;
    if(wideWrap(previous,next)&&text[previous.offset+previous.text.length-1]!==" ")previous.text=previous.text.slice(0,-1);
    const end=previous.offset+previous.text.length;
    previous.break=seam(previous,next,text[end]);
    next.offset=end+previous.break.length;
    rows.set(++last,next);
  }
  const parts=[];
  for(let y=first;y<=last;y++){
    const part=rows.get(y);
    parts.push(part.text,part.break||"");
  }
  if(parts.join("").slice(-rows.get(first).offset,-rows.get(first).offset+text.length)!==text)return null;
  const offset=point=>{
    const part=rows.get(point.y);
    if(!part||point.x<margin||point.x>term.cols)return -1;
    const length=part.line.translateToString(false,margin,point.x).length;
    if(length>part.text.length)return -1;
    return part.offset+length;
  };
  // Inverse lookup for a grapheme boundary. A wide character occupies two
  // cells, and the trailing cell must never become a selection endpoint.
  function pointAt(index,y,part){
    let lo=margin,hi=term.cols;
    while(lo<hi){
      const x=Math.floor((lo+hi)/2);
      if(part.offset+part.line.translateToString(false,margin,x).length<index)lo=x+1;
      else hi=x;
    }
    if(part.line.getCell(lo)?.getWidth()===0)lo++;
    return {x:lo,y};
  }
  offset.point=index=>{
    for(let y=last;y>=first;y--){
      const part=rows.get(y);
      if(index>=part.offset&&index<=part.offset+part.text.length)return pointAt(index,y,part);
    }
    return null;
  };
  offset.nearest=({x,y})=>{
    if(y<first)return 0;
    if(y>last)return text.length;
    const part=rows.get(y);
    x=Math.max(margin,Math.min(term.cols,x));
    const index=part.offset+part.line.translateToString(false,margin,x).length;
    return Math.max(0,Math.min(index,part.offset+part.text.length,text.length));
  };
  return offset;
}

class TerminalDraft {
  constructor(term,recall){
    this.term=term;
    this.recall=recall;
    this.reset();
  }
  reset(){
    this.left="";this.right="";
    this.origin?.marker.dispose();
    this.origin=null;this.recalled=false;
  }
  rememberPrompt(){
    if(this.origin||!this.recall||this.term.buffer.active.type!=="normal")return;
    const b=this.term.buffer.active,x=b.cursorX,marker=this.term.registerMarker();
    if(marker)this.origin={marker,x,cols:this.term.cols,prefix:b.getLine(marker.line).translateToString(false,0,x)};
  }
  readRecall(){
    if(!this.recalled)return;
    this.recalled=false;
    const p=this.origin,b=this.term.buffer.active,y=b.baseY+b.cursorY;
    if(!p||p.marker.isDisposed||p.cols!==this.term.cols||y<p.marker.line)return;
    const first=b.getLine(p.marker.line);
    if(!first||first.translateToString(false,0,p.x)!==p.prefix)return;
    let input="";
    for(let n=p.marker.line;n<=y;n++){
      const line=b.getLine(n);
      if(!line||(n>p.marker.line&&!line.isWrapped))return;
      input+=line.translateToString(n!==y,n===p.marker.line?p.x:0,n===y?b.cursorX:undefined);
    }
    this.left=input;
  }
  recoverPrompt(){
    // A reattached PTY or a provider's history can contain input typed before this view existed.
    const b=this.term.buffer.active,y=b.baseY+b.cursorY;
    let first=y,last=y;
    while(first>0&&b.getLine(first)?.isWrapped)first--;
    while(last+1<b.length&&b.getLine(last+1)?.isWrapped)last++;
    const row=b.getLine(first);
    const rendered=row?.translateToString(true)||"";
    const match=rendered.match(/^(?:\s*[›❯>] |[^\n]{0,250}?(?: [%#$] |[$#] ))/u);
    if(!match)return;
    let start=0;
    while(start<this.term.cols&&row.translateToString(false,0,start).length<match[0].length)start++;
    if(first===y&&b.cursorX<start)return;
    let left="",right="";
    for(let i=first;i<=last;i++){
      const line=b.getLine(i),begin=i===first?start:0;
      if(!line)return;
      if(i<y)left+=line.translateToString(false,begin);
      else if(i===y){left+=line.translateToString(false,begin,b.cursorX);right+=line.translateToString(i===last,b.cursorX);}
      else right+=line.translateToString(i===last);
    }
    if((left||right)&&terminalDraftLayout(this.term,left,right)){this.left=left;this.right=right;}
  }
  input(data){
    // Focus reports originate in the terminal emulator and do not edit input.
    if(/^\x1b\[(?:[IO]|\??\d+;\d+R|[?>]?[\d;]*c)$/.test(data))return;
    this.readRecall();
    if(data.startsWith("\x1b[200~")&&data.endsWith("\x1b[201~")){
      this.rememberPrompt();
      this.left+=data.slice(6,-6).replace(/\r\n?/g,"\n");
    }else if(!/[\x00-\x1f\x7f]/.test(data)){
      this.rememberPrompt();this.left+=data;
    }else if(["\x1b[A","\x1b[B","\x1bOA","\x1bOB","\t"].includes(data)){
      this.rememberPrompt();this.left=this.right="";this.recalled=true;
    }else if(["\x1b[D","\x1bOD","\x02","\x7f","\b"].includes(data)){
      const last=terminalGraphemes.segment(this.left).containing(this.left.length-1)?.segment||"";
      this.left=this.left.slice(0,this.left.length-last.length);
      if(data!=="\x7f"&&data!=="\b")this.right=last+this.right;
    }else if(["\x1b[C","\x1bOC","\x06","\x1b[3~"].includes(data)){
      const first=terminalGraphemes.segment(this.right).containing(0)?.segment||"";
      this.right=this.right.slice(first.length);
      if(data!=="\x1b[3~")this.left+=first;
    }else if(["\x01","\x1b[H","\x1bOH"].includes(data)){
      this.right=this.left+this.right;this.left="";
    }else if(["\x05","\x1b[F","\x1bOF"].includes(data)){
      this.left+=this.right;this.right="";
    }else{
      this.reset();
    }
  }
  selection(range){
    this.readRecall();
    const text=this.left+this.right;
    if(!text||!range)return null;
    const offset=terminalDraftLayout(this.term,this.left,this.right);
    if(!offset)return null;
    const start=offset(range.start),end=offset(range.end);
    if(start<0||end<=start||end>text.length)return null;
    const clusters=terminalGraphemes.segment(text);
    if(clusters.containing(start)?.index!==start||(end<text.length&&clusters.containing(end)?.index!==end))return null;
    return {text,start,end,cursor:this.left.length,anchor:range.start};
  }
}

async function eraseTerminalSelection(view,plan){
  const {term,draft,info}=view;
  const {text,start,end,cursor}=plan;
  const right=text.slice(end);
  // Wait for the line editor's real redraw. A custom key binding, a resized
  // prompt or an intervening program must never turn a move into a blind erase.
  async function keysAndEcho(keys,states){
    const previous=view.cursor;
    if(view.painting||!terminalCards.has(info.id)||view.ended)throw new Error("입력 위치가 바뀌었습니다. 다시 선택해 주세요.");
    const accepted=await rpc("terminalInput",{id:info.id,data:keys,editAt:previous});
    if(!accepted)throw new Error("터미널 입력을 처리 중입니다. 다시 선택해 주세요.");
    const deadline=performance.now()+1800;
    do{
      if(!terminalCards.has(info.id)||view.ended)break;
      if(!view.painting&&view.cursor!==previous){
        const matched=states.find(s=>{
          const offset=terminalDraftLayout(term,s.left,s.right);
          return offset&&offset(plan.anchor)===start;
        });
        if(matched)return matched;
      }
      await new Promise(resolve=>setTimeout(resolve,12));
    }while(performance.now()<deadline);
    throw new Error("편집기가 표시한 커서 위치를 확인할 수 없습니다. 다시 선택해 주세요.");
  }
  while(view.painting&&!view.ended)await new Promise(resolve=>setTimeout(resolve,8));
  const layout=terminalDraftLayout(term,text.slice(0,cursor),text.slice(cursor));
  if(view.privateInput||draft.left!==text.slice(0,cursor)||draft.right!==text.slice(cursor)
     ||!layout||layout(plan.anchor)!==start)throw new Error("입력이 변경되었습니다. 다시 선택해 주세요.");
  if(cursor!==end){
    const direction=cursor>end?"D":"C";
    const span=text.slice(Math.min(cursor,end),Math.max(cursor,end));
    const arrow=(term.modes.applicationCursorKeysMode?"\x1bO":"\x1b[")+direction;
    await keysAndEcho(arrow.repeat(terminalUnits(span).length),[{left:text.slice(0,end),right}]);
  }
  // Group ordinary characters. Combining sequences can take one or several
  // backspaces depending on the PTY's editor. Observe each such deletion.
  const units=terminalUnits(text.slice(start,end));
  let left=text.slice(0,end);
  while(units.length){
    let count=0;
    while(units.length&&count<4096&&Array.from(units[units.length-1]).length===1){
      left=left.slice(0,left.length-units.pop().length);count++;
    }
    if(count){
      await keysAndEcho("\x7f".repeat(count),[{left,right}]);
    }else{
      let cluster=units.pop();
      const head=left.slice(0,left.length-cluster.length);
      while(cluster){
        const possibilities=[{left:head,right}];
        let partial="";
        for(const scalar of Array.from(cluster).slice(0,-1)){
          partial+=scalar;possibilities.push({left:head+partial,right});
        }
        left=(await keysAndEcho("\x7f",possibilities)).left;
        cluster=left.slice(head.length);
      }
    }
  }
  draft.left=left;draft.right=right;
}

function attachTerminalEditing(view){
  const {term,pane}=view,draft=new TerminalDraft(term,view.info.kind!=="provider");
  view.draft=draft;
  // Office CLI owns its editable buffer, including its mouse selections.
  if(view.info.kind==="office"){
    const shifted={ArrowUp:"A",ArrowDown:"B",ArrowRight:"C",ArrowLeft:"D"};
    pane.addEventListener("keydown",e=>{
      if(!e.shiftKey||e.ctrlKey||e.altKey||e.metaKey||e.isComposing||view.privateInput)return;
      const key=shifted[e.key];
      if(!key&&e.key!=="Enter")return;
      e.preventDefault();e.stopPropagation();
      queueTerminalInput(view,key?"\x1b[1;2"+key:"\x1b\r");
    },true);
    return;
  }
  let range=null,screenRange=null,drag=null,held="",columnSelection=false;
  term.buffer.onBufferChange(()=>{draft.reset();range=null;screenRange=null;drag=null;});
  function editable(){
    if(view.ended||view.privateInput)return null;
    draft.readRecall();
    if(!draft.left&&!draft.right&&!view.writing&&!view.painting)draft.recoverPrompt();
    const text=draft.left+draft.right;
    if(!text)return null;
    const layout=terminalDraftLayout(term,draft.left,draft.right);
    return layout&&{text,layout};
  }
  function highlight(edit,anchor,focus,column=null){
    const start=edit.layout.point(Math.min(anchor,focus)),end=edit.layout.point(Math.max(anchor,focus));
    if(!start||!end)return;
    screenRange=null;range={text:edit.text,anchor,focus,column};
    if(anchor===focus)term.clearSelection();
    else term.select(start.x,start.y,(end.y-start.y)*term.cols+end.x-start.x);
  }
  function pointerCell(e,rect){
    return {x:Math.round((e.clientX-rect.left)*term.cols/rect.width),
      y:term.buffer.active.viewportY+Math.floor((e.clientY-rect.top)*term.rows/rect.height)};
  }
  function consume(e){e.preventDefault();e.stopPropagation();}
  pane.addEventListener("pointerdown",e=>{
    range=null;screenRange=null;columnSelection=e.altKey;
    if(e.button!==0||e.altKey||e.ctrlKey||e.metaKey)return;
    const rect=term.element.querySelector(".xterm-screen").getBoundingClientRect();
    if(!rect.width||!rect.height||e.clientX<rect.left||e.clientX>rect.right||e.clientY<rect.top||e.clientY>=rect.bottom)return;
    const edit=editable();
    if(!edit)return;
    const anchor=edit.layout(pointerCell(e,rect));
    if(anchor<0||anchor>edit.text.length)return;
    // Keep keyboard focus in xterm's textarea even with the accessibility
    // overlay or a CLI with its own mouse protocol.
    term.focus();
    drag={id:e.pointerId,edit,anchor,rect};
    highlight(edit,anchor,anchor);
    pane.setPointerCapture(e.pointerId);
    consume(e);
  },true);
  function movePointer(e){
    if(drag?.id!==e.pointerId)return;
    const {edit,anchor,rect}=drag;
    highlight(edit,anchor,edit.layout.nearest(pointerCell(e,rect)));
    consume(e);
  }
  pane.addEventListener("pointermove",movePointer,true);
  pane.addEventListener("pointerup",e=>{
    if(drag?.id!==e.pointerId)return;
    movePointer(e);drag=null;
    if(pane.hasPointerCapture(e.pointerId))pane.releasePointerCapture(e.pointerId);
    term.focus();
  },true);
  pane.addEventListener("lostpointercapture",()=>{drag=null;});
  function extendVisible(key){
    if(view.privateInput||view.ended)return false;
    const b=term.buffer.active,cols=term.cols;
    const anchor=screenRange?.anchor??(b.baseY+b.cursorY)*cols+Math.min(cols,b.cursorX);
    let focus=screenRange?.focus??anchor;
    const max=b.length*cols-1;
    const width=pos=>b.getLine(Math.floor(pos/cols))?.getCell(pos%cols)?.getWidth();
    if(key==="ArrowLeft"){
      focus=Math.max(0,focus-1);
      if(focus>0&&width(focus)===0)focus--;
    }else if(key==="ArrowRight"){
      focus=Math.min(max,focus+Math.max(1,width(focus)||1));
    }else{
      focus=Math.max(0,Math.min(max,focus+(key==="ArrowUp"?-cols:cols)));
      if(focus>0&&width(focus)===0)focus--;
    }
    const first=Math.min(anchor,focus);
    screenRange={anchor,focus};
    if(anchor===focus)term.clearSelection();else term.select(first%cols,Math.floor(first/cols),Math.abs(anchor-focus));
    return true;
  }
  function extend(key){
    if(screenRange)return extendVisible(key);
    const edit=editable();
    if(!edit)return extendVisible(key);
    const previous=range?.text===edit.text?range:null;
    const anchor=previous?.anchor??draft.left.length;
    let focus=previous?.focus??anchor,column=null;
    if(key==="ArrowLeft"||key==="ArrowRight"){
      const backward=key==="ArrowLeft";
      const cluster=terminalGraphemes.segment(edit.text).containing(backward?focus-1:focus);
      if(cluster)focus=cluster.index+(backward?0:cluster.segment.length);
    }else{
      const point=edit.layout.point(focus);
      if(!point)return false;
      column=previous?.column??point.x;
      focus=edit.layout.nearest({x:column,y:point.y+(key==="ArrowUp"?-1:1)});
    }
    highlight(edit,anchor,focus,column);
    return true;
  }
  function keyEvent(e){
    const deleting=e.key==="Backspace"||e.key==="Delete";
    if(e.type==="keyup"){if(deleting)held="";return true;}
    if(e.type!=="keydown"||e.isComposing||e.metaKey||e.ctrlKey||e.altKey)return true;
    if(e.shiftKey&&["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key)&&extend(e.key)){
      consume(e);return false;
    }
    if(!deleting){
      if(!["Shift","Control","Alt","Meta"].includes(e.key)&&(range||screenRange)){range=null;screenRange=null;term.clearSelection();}
      return true;
    }
    const selected=range&&range.anchor!==range.focus;
    if(!selected&&!term.hasSelection()&&!(e.repeat&&held===e.key))return true;
    consume(e);
    if(e.repeat&&held===e.key)return false;
    held=e.key;
    let selection=term.getSelectionPosition();
    if(selected){
      const edit=editable();
      selection=edit?.text===range.text?{start:edit.layout.point(Math.min(range.anchor,range.focus)),
        end:edit.layout.point(Math.max(range.anchor,range.focus))}:null;
    }
    const plan=!columnSelection&&!view.privateInput&&!view.ended&&selection?.start&&selection.end&&draft.selection(selection);
    if(plan){range=null;screenRange=null;term.clearSelection();queueTerminalInput(view,plan);}
    else toast("현재 입력 중인 코드 안에서 지울 부분을 선택해 주세요.");
    return false;
  }
  pane.addEventListener("keydown",keyEvent,true);
  pane.addEventListener("keyup",keyEvent,true);
  term.attachCustomKeyEventHandler(keyEvent);
}
