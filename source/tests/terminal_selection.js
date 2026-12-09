"use strict";
// Exercise the bundled xterm parser and the app's keyboard/PTY path together.
// The Python test owns the real interactive shell and answers the two RPCs.
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const readline=require("node:readline");
const ui=path.join(__dirname,"../ui");
const {Terminal}=require(path.join(ui,"vendor/xterm/xterm.js"));
const answers=[],errors=[];
readline.createInterface({input:process.stdin}).on("line",line=>answers.shift()(JSON.parse(line)));
function rpc(method,params){
  return new Promise((resolve,reject)=>{
    answers.push(reply=>reply.error?reject(Error(reply.error)):resolve(reply.value));
    process.stdout.write(JSON.stringify({method,params})+"\n");
  });
}
const context=vm.createContext({window:{},Intl,performance,setTimeout,setInterval:()=>{},rpc,
  showError:e=>errors.push(e.message),toast:s=>errors.push(s)});
for(const name of ["terminal-edit.js","terminal.js"])vm.runInContext(fs.readFileSync(path.join(ui,name),"utf8"),context);
const {attach,queue,paint,cards}=vm.runInContext("({attach:attachTerminalEditing,queue:queueTerminalInput,paint:writeTerminalOutput,cards:terminalCards})",context);
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function until(condition){
  const end=Date.now()+4500;
  while(!condition()&&Date.now()<end)await sleep(5);
  assert.ok(condition(),"terminal timeout: "+String(condition)+" "+JSON.stringify(errors));
}
async function main(){
  const term=new Terminal({cols:36,rows:12}),id="edit";
  const events=new Map();
  const pane={addEventListener:(type,fn)=>events.set(type,fn),setPointerCapture(){},hasPointerCapture(){return false;}};
  const rect={left:0,top:0,right:360,bottom:120,width:360,height:120};
  Object.defineProperty(term,"element",{value:{querySelector:()=>({getBoundingClientRect:()=>rect})}});
  term.focus=()=>{};
  const view={info:{id,kind:"shell"},term,pane,inputQueue:[],painting:0,cursor:0};
  let selection=null,handler,polling=true;
  term.attachCustomKeyEventHandler=f=>{handler=f;};
  term.hasSelection=()=>Boolean(selection);
  term.getSelectionPosition=()=>selection;
  term.clearSelection=()=>{selection=null;};
  term.select=(x,y,length)=>{
    const total=x+length;
    selection={start:{x,y},end:{x:total%term.cols,y:y+Math.floor(total/term.cols)}};
  };
  cards.set(id,view);attach(view);
  const poll=(async()=>{
    while(polling){
      const item=await rpc("read",{cursor:view.cursor});
      if(item.data)paint(view,Uint8Array.from(Buffer.from(item.data,"base64")));
      view.cursor=item.cursor;
      await sleep(4);
    }
  })();
  const row=y=>term.buffer.active.getLine(y)?.translateToString(true);
  const y=()=>term.buffer.active.baseY+term.buffer.active.cursorY;
  const lines=()=>Array.from({length:term.buffer.active.length},(_,i)=>row(i));
  const point=(x,dy=0)=>({x,y:y()+dy});
  const at=(sx,ex,sy=0,ey=0)=>({start:point(sx,sy),end:point(ex,ey)});
  const press=(key,range,more={})=>{
    selection=range;
    return handler({key,type:"keydown",preventDefault(){},stopPropagation(){},...more});
  };
  const paste=text=>queue(view,"\x1b[200~"+text+"\x1b[201~");
  async function submit(expect){
    await queue(view,"\r");
    await until(()=>lines().includes(expect)&&row(y())==="P> ");
  }
  try{
    await until(()=>row(y())==="P> "&&term.modes.bracketedPasteMode);
    await queue(view,"print -r -- '앞한글뒤'");
    await until(()=>row(y())==="P> print -r -- '앞한글뒤'");
    assert.equal(press("Backspace",at(18,22)),false);
    await until(()=>!view.writing);
    assert.deepEqual(errors,[]);
    await submit("앞뒤");

    // Drive the pane capture handlers: drag from right to left and delete.
    await queue(view,"print -r -- abDROPcd");
    await until(()=>row(y()).includes("abDROPcd"));
    function pointer(type,index){
      events.get(type)({pointerId:1,button:0,clientX:(row(y()).indexOf("DROP")+index)*10,
        clientY:(term.buffer.active.cursorY+.5)*10,preventDefault(){},stopPropagation(){}});
    }
    pointer("pointerdown",4);pointer("pointermove",0);pointer("pointerup",0);
    const key=(name,shiftKey=false)=>events.get("keydown")({key:name,shiftKey,type:"keydown",preventDefault(){},stopPropagation(){}});
    assert.equal(key("Backspace"),false);
    await until(()=>!view.writing);
    assert.deepEqual(errors,[]);
    await submit("abcd");

    await queue(view,"print -r -- left한글XY");
    await until(()=>row(y()).includes("left한글XY"));
    for(let i=0;i<4;i++)assert.equal(key("ArrowLeft",true),false);
    assert.equal(key("ArrowRight",true),false);
    assert.equal(key("Delete"),false);
    await until(()=>!view.writing);
    assert.deepEqual(errors,[]);
    await submit("left한");

    await paste("print -r -- 'first\rsecond'");
    await until(()=>row(y()).includes("second'"));
    assert.equal(key("ArrowUp",true),false);
    assert.ok(selection.start.y<selection.end.y);
    assert.equal(key("ArrowDown",true),false);
    assert.equal(selection,null);
    await submit("second");

    // Move the cursor to the start. Forward Delete must still erase the drag.
    await paste("print -r -- 'aaDELETEbb'");
    await until(()=>row(y()).includes("aaDELETEbb"));
    await queue(view,"\x01");await until(()=>term.buffer.active.cursorX===3);
    assert.equal(press("Delete",at(18,24)),false);
    await until(()=>!view.writing);
    assert.deepEqual(errors,[]);
    assert.equal(press("Delete",null,{repeat:true}),false);
    handler({key:"Delete",type:"keyup"});
    assert.equal(press("Delete",null),true);
    await submit("aabb");

    // The last aabb is already output, even when the new input also contains it.
    await queue(view,"print -r -- aabb");
    await until(()=>row(y())==="P> print -r -- aabb");
    assert.equal(press("Backspace",at(0,4,-1,-1)),false);
    assert.equal(errors.pop(),"현재 입력 중인 코드 안에서 지울 부분을 선택해 주세요.");
    assert.equal(row(y()),"P> print -r -- aabb");
    await submit("aabb");

    // Select from the end of one pasted line into the next real line.
    await paste("print -r -- 'abCUT\rCUTcd'");
    await until(()=>row(y()).includes("CUTcd"));
    assert.equal(press("Delete",at(18,3,-1,0)),false);
    await until(()=>!view.writing);
    assert.deepEqual(errors,[]);
    await submit("abcd");

    // A selection crossing a soft wrap counts display cells and not the row break.
    await paste("print -r -- 'abcdefghijklmnopQRS한글XYZtail'");
    await until(()=>row(y()).includes("XYZtail"));
    assert.equal(press("Backspace",at(32,7,-1,0)),false);
    await until(()=>!view.writing);
    assert.deepEqual(errors,[]);
    await submit("abcdefghijklmnoptail");

    await queue(view,"print -r -- oldEDITnew");
    await until(()=>row(y()).includes("oldEDITnew"));
    await submit("oldEDITnew");
    await queue(view,"\x1b[A");
    await until(()=>row(y()).includes("oldEDITnew"));
    const last=row(y()).indexOf("EDIT");
    assert.equal(press("Delete",at(last,last+4)),false);
    await until(()=>!view.writing);
    assert.deepEqual(errors,[]);
    await submit("oldnew");

    await queue(view,"setopt combiningchars");
    await until(()=>row(y()).includes("setopt combiningchars"));
    await queue(view,"\r");
    await until(()=>row(y())==="P> ");
    await paste("print -r -- 'Ae\u0301Z'");
    await until(()=>row(y()).includes("e\u0301Z"));
    assert.equal(press("Backspace",at(17,18)),false);
    await until(()=>!view.writing);
    assert.deepEqual(errors,[]);
    await submit("AZ");

    const tui=new Terminal({cols:36,rows:8});
    await new Promise(done=>tui.write("› abCUT\r\n  CUTcd",done));
    const Draft=vm.runInContext("TerminalDraft",context);
    const draft=new Draft(tui,false);
    draft.input("\x1b[200~abCUT\rCUTcd\x1b[201~");
    const plan=draft.selection({start:{x:4,y:0},end:{x:5,y:1}});
    assert.equal(plan.text.slice(plan.start,plan.end),"CUT\nCUT");
    tui.dispose();
  }catch(error){
    console.error("Test PTY screen:",JSON.stringify(lines().slice(-12)));
    throw error;
  }finally{
    polling=false;await poll;term.dispose();
  }
}
main().then(()=>process.exit(0)).catch(e=>{console.error(e);process.exit(1);});
