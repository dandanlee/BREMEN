"use strict";
const assert=require("node:assert/strict");
const {fixture}=require("./ui_dom");
const ui=fixture(["app.js","workspace.js","screen-review.js","chat.js","projects.js","office-view.js"]);
ui.scope.rows=[
  {quality:{scope:"sample"},firstReview:"pass"},
  {firstReview:"pass"},
  {quality:{scope:"real",criteria:2,checked:1,missing:1,minutes:0},firstReview:"changes"},
  {quality:{scope:"real",original:"a",minutes:4,use:"edited"},firstReview:"pass"},
  {quality:{scope:"real",minutes:null}}
];
const text=ui.run("qualitySummary(rows).textContent");
for(const s of ["0 / 1건 통과","미평가 1건","수정본 1건","시험용 1건","미분류 1건","4분 (2/3건 기록)","확인 1개 · 누락 1개"])
  assert.ok(text.includes(s),text);
assert.equal(ui.run("deliveryLabel({delivery:{criteria:['a'],requiredFiles:['x'],sample:true}})"),"완료 조건 2개 · 시험용");
assert.match(ui.run("qualitySummary([{firstReview:'pass'}]).textContent"),/미평가/);
assert.deepEqual(ui.errors,[]);
console.log("First reviews, explicitly linked revisions, missing observations, zero minutes and sample exclusions passed.");
