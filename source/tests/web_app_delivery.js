"use strict";
const assert=require("node:assert/strict");
const {fixture}=require("./ui_dom");
const ui=fixture(["app.js","workspace.js","screen-review.js","chat.js","projects.js","office-view.js"]);
const calls=ui.scope.calls=[];
ui.run(`
  rpc=async(method,p)=>{calls.push([method,p.id,p.path]);return true};
  let panel;
  openModal=(title,...nodes)=>{panel=box("dialog",...nodes)};
  toast=()=>{};
  modal.close=()=>{};
`);
const show=(service,stage="")=>{
  ui.scope.file={path:"index.html",stage,service};
  return ui.run('htmlPreviewButton({id:"j",number:1,status:"done"},file)');
};
const buttons=()=>ui.run('panel').querySelectorAll("button");
const click=label=>buttons().find(b=>b.textContent===label).click();
(async()=>{
  await show(null).click();
  assert.equal(calls.pop()[0],"previewJobHTML");
  const service={commands:["Open.command"],guides:["README.md"]};
  await show(service).click();
  assert.equal(calls.length,0);
  assert.match(ui.run("panel").textContent,/Open.command/);
  assert.match(ui.run("panel").textContent,/저장 결과와 경고/);
  await click("전체 ZIP 저장");
  assert.equal(calls.pop()[0],"saveArtifact");
  await click("화면만 미리보기");
  assert.equal(calls.pop()[0],"previewJobHTML");
  await show(service).click();
  await click("사용 안내 · README.md");
  assert.equal(calls.pop().join(","),"file,j,README.md");
  await show({commands:[],guides:[]},"draft").click();
  assert.match(ui.run("panel").textContent,/찾지 못했습니다/);
  assert.deepEqual(buttons().map(b=>b.textContent),["화면만 미리보기"]);
  assert.equal(calls.length,0);
})().catch(e=>{console.error(e);process.exitCode=1});
