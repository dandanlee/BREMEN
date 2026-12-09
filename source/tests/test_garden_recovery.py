import tempfile
import unittest

from office import accounts, recovery, workflow as wf
from historical_office import HistoricalOffice as Office
from test_game_review import game_model
from test_office import ScriptedProvider, reports, route, wait_for, work, write

ISSUE = ("별빛 정원 홈트레이닝 웹게임 구현 단계에서 보완이 필요합니다. `index.html`의 `garden()`이 입구 등불을 즉시 켭니다. "
         "350ms 페이드는 별도 `.glow`에만 적용되어 캐릭터의 발과 의자 위로 겹칩니다. 배경에서 광원과 등불을 그린 뒤 "
         "캐릭터를 그리세요. 동작 줄이기에서는 즉시 점등하세요. 건너뛰기·복구는 일치합니다. 실제 모바일 첫 탭은 미검증입니다.")
STYLE = "<style>.glow{position:absolute;inset:0;background:#ff9900;opacity:0;transition:opacity 350ms}</style>"
DRAW = """function garden(on){c.fillStyle=on?'#ff9900':'#202020';c.fillRect(0,0,50,50)}
function frame(ms){garden(ms>=90000);character();glow.style.opacity=ms>=90000?'0.5':'0'}"""
FIX_DRAW = """function garden(level){c.fillStyle='#202020';c.fillRect(0,0,50,50);
 c.globalAlpha=level;c.fillStyle='#ff9900';c.fillRect(0,0,50,50);c.globalAlpha=1}
function frame(ms){const level=ms<90000?0:matchMedia('(prefers-reduced-motion: reduce)').matches?1:Math.min(1,(ms-90000)/350);garden(level);character()}"""
HTML = ("<!doctype html>"+STYLE+"<canvas width='50' height='50'></canvas><div class='glow'></div><script>"
        "const c=document.querySelector('canvas').getContext('2d'),glow=document.querySelector('.glow');"
        "function character(){c.fillStyle='#204080';c.fillRect(20,20,15,15)}\n"+DRAW+
        "\nlet elapsed=90,paused=false;function skip(){elapsed=0;paused=true}function resume(){paused=false}frame(0)</script>")
FIXED = HTML.replace(STYLE, "").replace(DRAW, FIX_DRAW)
PLAN = dict(cause="DOM 광원이 캔버스 위에 있습니다.",alternative="캔버스 배경에서 점등 진행률을 보간한 뒤 캐릭터를 그립니다.",
            verification="휴식 첫 프레임, 175ms, 350ms 및 동작 줄이기 설정을 비교합니다.")
REPLACEMENTS = [dict(path="index.html",before=STYLE,after=""),dict(path="index.html",before=DRAW,after=FIX_DRAW)]


class GardenRecoveryTests(unittest.TestCase):
    def run_saved_job(self, responder, manual=False, legacy_unchanged=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        o = Office(temp.name, ScriptedProvider(responder), start=False)
        self.addCleanup(o.close)
        j = o.jobs[o.submit("별빛 정원 홈트레이닝 웹게임 구현",search_mode="off")]
        head=j["stages"][0]
        head["draft"]=route("build",[work("code","별빛 정원 구현",["index.html","notes.txt"])])
        o.commit_stage(j,head,"배정 완료",{"agent":"검토자","model":"model"})
        for s in j["stages"]:
            if s["group"] in ("plan","feas"):
                s.update(state="done",draft=reports())
        code=next(s for s in j["stages"] if s["id"]=="code")
        code.update(state="waiting",phase="author",revisions=3,feedback=ISSUE,
                    draft={**reports("건너뛰기 복구 동작을 유지합니다."),"files":[write("index.html",HTML),write("notes.txt","보존")]})
        if legacy_unchanged:
            code["feedback"] = "응답 형식을 고쳐 다시 제출해 주세요. 지적한 파일의 내용이 직전 초안과 같습니다."
            code["recovery"] = dict(status="ready", issue=ISSUE, alternative=PLAN["alternative"])
        j.update(status="blocked",error=ISSUE,autonomy="manual" if manual else "auto")
        o.save(j)
        o.close()
        client=Office(o.directory,ScriptedProvider(responder))
        self.addCleanup(client.close)
        client.control(j["id"],"resume")
        wait_for(lambda: client.detail(j["id"])["status"] in ("done","blocked","failed","awaiting"))
        return client,client.jobs[j["id"]]

    def model(self,d,schema,stop):
        if schema is recovery.PLAN:
            self.assertIn("garden()",d["issue"])
            self.assertIn("index.html",d["sourceExcerpts"])
            return PLAN
        if schema is recovery.PATCH:
            self.assertEqual(d["files"],{"index.html":HTML})
            return {**reports("점등 경로 수정"),"replacements":REPLACEMENTS}
        if schema is wf.REVIEW and d["taskId"]=="code":
            self.assertEqual(d["files"],{"index.html":FIXED,"notes.txt":"보존"})
            self.assertIn("미검증", d["feedback"])
        return game_model(d,schema)

    def test_resume_after_three_rejections_patches_last_html_and_runs_gates(self):
        client,j=self.run_saved_job(self.model)
        self.assertEqual(j["status"],"done",j["error"])
        self.assertEqual(j["files"],{"index.html":FIXED,"notes.txt":"보존"})
        self.assertEqual(j["userActions"],1)
        self.assertEqual([d["taskId"] for _,d in client.provider.calls[:3]],["code"]*3)
        self.assertTrue(all(s["state"]=="done" for s in j["stages"]))

    def test_ambiguous_patch_switches_to_full_edit_using_same_candidate(self):
        def model(d,schema,stop):
            if schema is recovery.PATCH:
                return {**reports(),"replacements":[dict(path="index.html",before="function",after="oops")]}
            if schema is wf.IMPLEMENT:
                self.assertIn("patchFeedback",d)
                self.assertEqual(d["files"]["index.html"],HTML)
                return {**reports(),"files":[write("index.html",FIXED)]}
            return self.model(d,schema,stop)
        _,j=self.run_saved_job(model)
        self.assertEqual(j["status"],"done",j["error"])
        self.assertEqual(j["files"],{"index.html":FIXED,"notes.txt":"보존"})

    def unchanged_model(self, data, schema, stop):
        if schema is recovery.PATCH:
            return {**reports(), "replacements":[]}
        if schema is wf.IMPLEMENT:
            return {**reports(), "files":[write("index.html", HTML)]}
        return self.model(data, schema, stop)

    def test_unchanged_submission_recovers_with_full_rewrite(self):
        def model(data, schema, stop):
            if schema is wf.IMPLEMENT and data["recovery"].get("fullRewrite"):
                self.assertEqual(data["patchTargets"], ["index.html"])
                return {**reports(), "files":[write("index.html", FIXED)]}
            return self.unchanged_model(data, schema, stop)
        _, job = self.run_saved_job(model)
        self.assertEqual(job["status"], "done", job["error"])
        self.assertEqual(job["files"]["index.html"], FIXED)

    def test_old_blocked_no_change_resumes_directly_with_rewrite(self):
        def model(data, schema, stop):
            if schema is recovery.PATCH:
                self.fail("이미 실패한 부분 수정 재시도")
            if schema is wf.IMPLEMENT:
                self.assertTrue(data["recovery"]["fullRewrite"])
                self.assertEqual(data["patchTargets"], ["index.html"])
                return {**reports(), "files":[write("index.html", FIXED)]}
            return self.model(data, schema, stop)
        _, job = self.run_saved_job(model, legacy_unchanged=True)
        self.assertEqual(job["status"], "done", job["error"])

    def test_repeated_unchanged_submission_requests_permission_to_retry(self):
        client, job = self.run_saved_job(self.unchanged_model)
        stage = next(s for s in job["stages"] if s["id"] == "code")
        self.assertEqual(job["status"], "awaiting", job["error"])
        self.assertEqual(stage["approval"]["kind"], "retryRepair")
        self.assertEqual(job["files"], {})
        client.provider.fn = self.model
        client.control(job["id"], "approve", stage_id="code", approval_id=stage["approval"]["id"])
        wait_for(lambda: client.detail(job["id"])["status"] == "done")
        self.assertEqual(job["files"]["index.html"], FIXED)

    def test_conflicting_verdict_offers_html_before_owner_decides(self):
        from office.desktop import Bridge
        import base64
        def model(data, schema, stop):
            if schema is recovery.PATCH:
                current = data["files"]["index.html"]
                return {**reports(), "report":"index.html 확인이 남았습니다.", "disposition":"changes", "replacements":[
                    dict(path="index.html", before=current, after=current+" ")]}
            return game_model(data, schema)
        client, job = self.run_saved_job(model)
        stage = next(s for s in job["stages"] if s["id"] == "code")
        self.assertEqual(stage["approval"]["kind"], "reviewConflict")
        file = client.conversation(job["thread"])["turns"][-1]["htmlPreviews"][0]
        preview = Bridge(client).request("htmlPreview", {"id":job["id"], **file})
        self.assertEqual(base64.b64decode(preview["data"]).decode(),stage["draft"]["files"][0]["content"])
        self.assertEqual(job["files"], {})
        client.control(job["id"], "approve", stage_id="code", approval_id=stage["approval"]["id"])
        self.assertIn("index.html", job["files"])

    def test_manual_gate_still_holds_repaired_draft(self):
        _,j=self.run_saved_job(self.model,manual=True)
        code=next(s for s in j["stages"] if s["id"]=="code")
        self.assertEqual((j["status"],code["state"]),("awaiting","approval"))
        self.assertEqual(j["files"],{})

    def test_out_of_scope_patch_is_rejected_and_reference_is_exact(self):
        self.assertEqual(recovery.targets({"index.html":"a","sub/index.html":"b"},[],"`sub/index.html`을 고쳐주세요."),["sub/index.html"])
        with self.assertRaises(wf.ResponseFormatError):
            recovery.patch_edits({"replacements":[dict(path="notes.txt",before="a",after="b")]},{"notes.txt":"a"},["index.html"])

    def test_subscription_block_during_planning_never_starts_repair(self):
        def model(d,schema,stop):
            if schema is recovery.PLAN:
                raise accounts.SubscriptionError("연결된 계정 확인이 필요합니다.")
            self.fail("미승인 모델 호출")
        client,j=self.run_saved_job(model)
        self.assertEqual(j["status"],"blocked")
        self.assertEqual(len(client.provider.calls),1)
        self.assertEqual(j["files"],{})

    def test_invalid_inline_script_never_reaches_approval(self):
        import shutil
        if not shutil.which("node"):
            self.skipTest("Node.js가 필요한 구문 검사")
        def broken(d, schema, stop):
            if schema is recovery.PLAN:
                return PLAN
            if schema is recovery.PATCH:
                if DRAW in d["files"]["index.html"]:
                    return {**reports(),"replacements":[dict(path="index.html",before=DRAW,after="function frame(!")]}
                return {**reports(),"replacements":[dict(path="index.html",before="function frame(!",after="function frame(!!")]}
            if schema is wf.IMPLEMENT:
                return {**reports(),"files":[write("index.html",d["files"]["index.html"]+" ")]}
            if schema is wf.REVIEW and d["taskId"]=="code":
                self.fail("구문 오류가 있는 파일이 승인 요청에 도달했습니다.")
            return game_model(d,schema)
        _,j=self.run_saved_job(broken)
        self.assertEqual(j["status"],"blocked",j["error"])
        self.assertEqual(j["files"],{})
        self.assertTrue(any(row["status"]=="fail" for s in j["stages"] if s["id"]=="code" for row in s["check"]))
