import copy
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from office import accounts, artifacts, backup, local_model, workflow as wf
import legacy_configuration as organization
from historical_office import HistoricalOffice as Office
from test_office import ScriptedProvider, approve, reports, route, wait_for, work

OUTLINE="# 기준\n매출은 10입니다.\n# 결과\n매출은 12입니다.\n# 출처\n[공식 자료](https://example.org/data?one=1&two=2)"

def enable(o, **values):
    draft=o.org.propose({**organization.PROFILE,"tasks":"월별 발표자료 제작",**values})["draft"]
    return o.org.action("orgApprove",dict(token=draft["token"],members=draft["members"]))

def author_or_review(data,schema,_):
    if schema is wf.ROUTE:
        return route("artifact",[work("code","기존 자료를 발표자료로 제작",title="3장 PPT 제작",specialty="발표 제작자")])
    if schema is wf.ARTIFACT:
        return {"summary":"발표자료를 완성했습니다.","artifacts":[{"name":"발표.pptx","content":OUTLINE}]}
    return approve()

class OrganizationTests(unittest.TestCase):
    def office(self, fn=author_or_review, start=False):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        provider=ScriptedProvider(fn)
        o=Office(root.name,provider,start=start)
        self.addCleanup(o.close)
        return o,provider

    def test_first_run_approval_ids_models_skills_and_separate_offices(self):
        o,_=self.office()
        self.assertTrue(o.snapshot()["organization"]["firstRun"])
        o.register_skill(dict(id="slide-review",name="slide-review",description="발표 검사",instructions="숫자를 검산한다.",references={},omitted=[]),"design")
        draft=o.org.propose(dict(tasks="연구 논문과 발표자료"))["draft"]
        self.assertFalse(o.snapshot()["organization"]["active"])
        self.assertIn("연구실",[m["team"] for m in draft["members"]])
        editor=next(m for m in draft["members"] if m["function"]=="design")
        self.assertIn("slide-review",editor["skills"])
        with self.assertRaises(ValueError):o.org.action("orgApprove",dict(token="old",members=draft["members"]))
        state=o.org.action("orgApprove",dict(token=draft["token"],members=draft["members"]))
        room_order=[room["id"] for room in reversed(o.snapshot()["officeRooms"])]
        self.assertEqual(o.set_dock_order("orgRooms",room_order),room_order)
        job=o.submit("테스트",search_mode="off")
        edit=o.org.action("orgEdit",{})["draft"]
        member=next(m for m in edit["members"] if m["id"]==editor["id"])
        member.update(name="발표 편집자",account="claude",model="sonnet",knowledge="원문과 표를 확인한다.")
        updated=o.org.action("orgApprove",dict(token=edit["token"],members=edit["members"]))
        self.assertEqual(updated["version"],state["version"]+1)
        self.assertEqual(o.jobs[job]["organization"]["version"],state["version"])
        self.assertEqual(o.snapshot()["staff"]["total"],len(updated["members"]))
        self.assertEqual(o.meta("org_state",{})["members"],updated["members"])
        self.assertFalse(self.office()[0].snapshot()["organization"]["active"])

    def test_real_dispatch_uses_roster_review_account_exact_model_and_compiled_file(self):
        o,p=self.office(start=True)
        draft=o.org.propose({"tasks":"PPT 문서","style":"결론 먼저","budget":"quality"})["draft"]
        for m in draft["members"]:
            if m["phase"]=="reviewer":m.update(account="claude",model="opus",knowledge="장수와 출처를 확인")
        o.org.action("orgApprove",dict(token=draft["token"],members=draft["members"]))
        job=o.submit("피피티를 3장으로 만들어줘. 완성 파일은 독립 검토해줘.",search_mode="off")
        wait_for(lambda:o.jobs[job]["status"] in ("done","blocked","failed"))
        saved=o.jobs[job]
        self.assertEqual(saved["status"],"done",saved["error"])
        self.assertEqual([s["id"] for s in saved["stages"]],["dispatch","artifact"])
        st=saved["stages"][-1]
        self.assertNotEqual(st["authorMember"],st["reviewerMember"])
        self.assertEqual([h["profileId"] for h in st["history"]],["codex","claude"])
        self.assertEqual([s["phase"] for s in st["history"]],["author","reviewer"])
        self.assertEqual(len(p.calls),3)
        model,review=p.calls[-1]
        self.assertEqual(model,"opus")
        self.assertEqual(review["member"]["knowledge"],"장수와 출처를 확인")
        self.assertEqual(review["workingPreferences"]["style"],"결론 먼저")
        checks=review["renderedFiles"][0]["checks"]
        self.assertEqual(checks["slideCount"],3)
        self.assertEqual(checks["hyperlinks"],[{"slide":3,"url":"https://example.org/data?one=1&two=2"}])
        self.assertEqual(saved["accountUsage"]["claude"]["input"],13)
        state=o.org.describe()
        self.assertEqual(state["performance"][st["reviewerMember"]]["jobs"],[saved["number"]])
        self.assertFalse(state["suggestions"])

    def test_frequency_local_privacy_and_autonomy_follow_into_submission(self):
        o,_=self.office()
        state=enable(o,frequency="하루 여러 건을 동시에",privacy="local",autonomy="manual")
        self.assertEqual(len(state["members"]),3)
        self.assertTrue(all(m["account"]=="ollama" for m in state["members"]))
        j=o.jobs[o.submit("오늘 뉴스를 가져와",search_mode="auto")]
        self.assertEqual((j["autonomy"],j["profileId"],j["evidence"]["status"]),("manual","ollama","off"))
        self.assertEqual(o.save_project(None,"새 프로젝트","",[])["autonomy"],"manual")
        for kwargs in ({"search_mode":"on"},{"account":"codex"}):
            with self.assertRaises(ValueError):o.submit("분석",**kwargs)
        q=o.org.action("orgFollowup",{"profile":{"tasks":"발표자료"}})
        self.assertIn("발표",q["question"])

    def test_optional_reviewer_uses_another_member_or_owner_for_solo_offices(self):
        o,p=self.office(start=True)
        roster=enable(o)
        self.assertFalse(any(m["phase"]=="reviewer" for m in roster["members"]))
        solo=o.org.action("orgEdit",{})["draft"]
        head=next(m for m in solo["members"] if m["function"]=="hq")
        normal=o.jobs[o.submit("피피티 3장으로 만들어줘",search_mode="off")]
        peer=o.jobs[o.submit("피피티 3장으로 만들어줘. 다른 담당자가 검토해줘.",search_mode="off")]
        o.org.action("orgApprove",dict(token=solo["token"],members=[head]))
        alone=o.jobs[o.submit("피피티 3장으로 만들고 교차 검토해줘",search_mode="off")]
        wait_for(lambda:normal["status"]=="done" and peer["status"]=="done" and alone["status"]=="awaiting")
        self.assertEqual(normal["stages"][-1]["validation"],"local")
        reviewed=peer["stages"][-1]
        self.assertNotEqual(reviewed["authorMember"],reviewed["reviewerMember"])
        self.assertEqual(reviewed["validation"],"peer")
        check=alone["stages"][-1]
        self.assertIn("직접 확인",check["approval"]["feedback"])
        self.assertFalse(artifacts.metadata(alone))
        o.control(alone["id"],"approve",stage_id=check["id"],approval_id=check["approval"]["id"])
        self.assertEqual((alone["status"],check["validation"]),("done","owner"))
        for text in ("독립 검토 없이 파일로","교차 검토는 생략해줘","without peer review"):
            self.assertFalse(wf.requests_file_review(text))

    def test_real_parallel_roles_wait_and_experience_boundaries(self):
        o,_=self.office()
        state=enable(o,tasks="발표 자료와 SQL 분석 및 검산")
        person=next(m for m in state["members"] if m["function"]=="design")
        peer=next(m for m in state["members"] if m["phase"]=="reviewer")
        pid=o.save_project(None,"A","",[])["id"]
        first=o.jobs[o.submit("발표",project=pid)]
        stage=wf.stage("artifact","design","파일 제작","PPT 제작","standard",[])
        self.assertEqual(organization.pick_member(first,stage,set())["id"],person["id"])
        self.assertIsNone(organization.pick_member(first,stage,{person["id"]}))
        spare={**peer,"id":"second-reviewer","function":"feas","focus":"타당성 검토"}
        pool=copy.deepcopy(first)
        pool["organization"]["members"].append(spare)
        self.assertEqual(organization.pick_member(pool,{**stage,"phase":"reviewer","group":"qa"},{peer["id"]})["id"],spare["id"])
        stage.update(state="done",authorMember=person["id"],reviewerMember=peer["id"],draft=reports("승인 원고"))
        first.update(status="done",stages=[stage])
        same=o.jobs[o.submit("다음 주 발표",project=pid)]
        other=o.jobs[o.submit("다른 사람의 새 대화")]
        self.assertTrue(o.org.experience(same,person["id"]))
        self.assertFalse(o.org.experience(other,person["id"]))
        self.assertFalse(o.org.experience(same,person["id"],"thread"))
        self.assertFalse(o.org.experience(same,person["id"],"off"))
        for n in range(2):
            j=o.jobs[o.submit("완료 사례",project=pid)]
            j.update(status="done",stages=[copy.deepcopy(stage)])
            j["stages"][0].update(revisions=2,authorWait=2)
        proposals=o.org.describe()["suggestions"]
        suggestion=next(x for x in proposals if x["kind"]=="check")
        self.assertEqual(len(suggestion["evidence"]),3)
        self.assertEqual(person["knowledge"],"")
        changed=o.org.action("orgGrowth",dict(id=suggestion["id"],accept=True,version=state["version"]))
        self.assertTrue(next(m["knowledge"] for m in changed["members"] if m["id"]==person["id"]))

    def test_ai_design_does_not_install_itself_and_preserves_updated_draft(self):
        entered,release=threading.Event(),threading.Event()
        def model(d,schema,stop):
            if schema is organization.FOLLOWUP_SCHEMA:return dict(field="frequency",question="전시 기획은 얼마나 자주 겹치나요?")
            entered.set();release.wait(3)
            team=organization.local_design(dict(organization.PROFILE,tasks="전시 기획"))
            team[1].update(team="전시 기획실",name="전시 큐레이터")
            return dict(members=team,rationale="월간 전시 기획")
        o,p=self.office(model)
        o.health["codex"]=dict(state="ready",windows=[])
        profile={"tasks":"전시 기획"}
        self.assertEqual(o.org.action("orgFollowup",dict(profile=profile,account="codex"))["field"],"frequency")
        o.org.propose(profile,True,"codex");self.assertTrue(entered.wait(2))
        release.set()
        wait_for(lambda:not o.org.pending)
        info=o.org.describe()
        self.assertFalse(info["members"])
        self.assertEqual(info["draft"]["members"][1]["team"],"전시 기획실")
        self.assertIn("availableEngines",p.calls[-1][1])
        self.assertFalse("files" in p.calls[-1][1])
        self.assertEqual(info["draft"]["source"],"AI 설계")

    def test_approved_procedure_is_a_reusable_skill_without_project_content(self):
        o,p=self.office(start=True)
        state=enable(o)
        for n in range(3):
            j=o.jobs[o.submit(f"개인 고객 자료 {n}를 피피티 3장으로 만들어줘",search_mode="off")]
            wait_for(lambda:j["status"]=="done")
        proposal=next(s for s in o.org.describe()["suggestions"] if s["kind"]=="procedure")
        spec=proposal["procedure"]
        self.assertEqual(proposal["evidence"],[1,2,3])
        self.assertNotIn(spec["id"],o.skills)
        self.assertIn("PPTX",spec["instructions"])
        self.assertNotIn("개인 고객",str(spec))
        o.org.action("orgGrowth",dict(id=proposal["id"],accept=True,version=state["version"]))
        self.assertEqual(o.meta("skills",{})[spec["id"]]["instructions"],spec["instructions"])
        person=next(m for m in o.meta("org_state",{})["members"] if m["id"]==proposal["member"])
        self.assertIn(spec["id"],person["skills"])
        job=o.jobs[o.submit("피피티 3장으로 만들어줘",search_mode="off")]
        wait_for(lambda:job["status"]=="done")
        self.assertIn(spec["instructions"],[s["instructions"] for s in p.calls[-1][1]["member"]["skills"]])
        self.assertFalse(any(s["kind"]=="procedure" for s in o.org.describe()["suggestions"]))

    def test_backup_restore_and_ollama_generate(self):
        o,_=self.office()
        roster=enable(o)
        job=o.submit("이전 업무")
        with tempfile.TemporaryDirectory() as target:
            directory=Path(target)
            dest=directory/"portable.sqlite3"
            backup.export(o.db,dest,o.directory)
            self.assertFalse((directory/backup.PENDING).exists())
            old=Office(target,start=False);prior=old.submit("기존 사무실");old.close()
            backup.stage(dest,directory);backup.apply_pending(directory)
            restored=Office(target,start=False)
            try:
                self.assertEqual(restored.org_state["members"],roster["members"])
                self.assertEqual(restored.jobs[job]["status"],"paused")
                self.assertNotIn(prior,restored.jobs)
                self.assertEqual(len(list(directory.glob("before-restore-*.sqlite3"))),1)
            finally:restored.close()
        with patch.object(local_model,"request",side_effect=[{"models":[{"name":"desktop:4b"},{"name":"remote:cloud"},{"name":"other","remote_model":"elsewhere"}]},
                         {"model_info":{"general.architecture":"test"}},{"done":True,"message":{"content":'{"answer":"OK"}'},"eval_count":3}]) as request:
            result,usage=local_model.generate("desktop:4b","지침",{},{"type":"object"})
        self.assertEqual(result["answer"],"OK")
        self.assertEqual(usage["output_tokens"],3)
        self.assertEqual(request.call_args.args[1]["stream"],False)
        self.assertTrue(Office.valid_models(dict.fromkeys(wf.TIERS,"desktop:4b")))
        with patch.object(local_model,"request",side_effect=[{"models":[{"name":"alias"}]},{"remote_host":"https://example.org"}]) as requests, self.assertRaises(ValueError):
            local_model.generate("alias","개인 지침",{},{})
        self.assertEqual([call.args[0] for call in requests.call_args_list],["tags","show"])

    def test_page_count_and_actual_review_rework(self):
        for command in ["발표자료 세 장으로 만들어줘","3장짜리 피피티 만들어줘","피피티를 만들어줘","위 내용을 발표자료로 만들어줘"]:
            self.assertEqual(artifacts.request_formats(command,"auto"),["pptx"])
        for command in ["2~3장으로","3장에 표를 넣어줘","2장 추가","최대 3장","3장 이내","up to 3 slides"]:
            self.assertIsNone(artifacts.requested_slides(command))
        self.assertEqual(artifacts.requested_slides("총3장으로 만들어줘"),3)
        def counting(d,schema,stop):
            if schema is wf.ARTIFACT and not d["feedback"]:
                return {"summary":"초안","artifacts":[{"name":"발표.pptx","content":"# 한 장\n내용"}]}
            if schema is wf.REVIEW and d["taskId"]=="artifact":
                return {"verdict":"revise","feedback":"두 번째 장의 원본 수치와 결론을 수정하세요."}
            return author_or_review(d,schema,stop)
        o,p=self.office(counting,start=True)
        job=o.submit("3장짜리 피피티 만들어줘. 완성본을 교차 검토해줘.",search_mode="off")
        wait_for(lambda:o.jobs[job]["status"]=="blocked")
        self.assertNotIn("artifacts",o.jobs[job])
        self.assertIn("두 번째 장",o.jobs[job]["error"])
        self.assertTrue(any("생성된 파일은 1장" in d["feedback"] for _,d in p.calls))
        self.assertTrue(all(d["renderedFiles"][0]["checks"]["slideCount"]==3 for _,d in p.calls if d["role"]=="reviewer"))

    def test_legacy_ppt_handoff_and_aliases_at_review_then_publication(self):
        def model(d,schema,stop):
            if schema is wf.ARTIFACT:
                self.assertEqual(d["workingOutline"],"초안 [P1W1]")
                return {"summary":"공식 근거 [P1W1]","artifacts":[{"name":"발표.pptx","content":OUTLINE}]}
            self.assertEqual(d["draft"]["summary"],"공식 근거 [P1W1]")
            return approve()
        o,p=self.office(model)
        parent=o.jobs[o.submit("지난 질문")]
        parent.update(status="done",result="공식 근거 [W1]")
        parent["evidence"].update(status="ready",web=[dict(id="W1",url="https://example.org/data",title="원문",text="근거",checked="today")])
        job=o.jobs[o.submit("그 내용을 PPT 파일로 3장으로 만들어줘. 마지막에 독립 검토해줘.",parent=parent["id"])]
        r=route("artifact",[work("code","슬라이드와 PPTX 파일 제작",title="3장 PPT 제작")])
        head=job["stages"][0];head.update(state="done",draft=r)
        prep=wf.stage("prep-1","code","PPT 제작","원고 요청","standard",["dispatch"])
        prep.update(reportOnly=True,feedback="실제 파일이 없음",revisions=3,draft=reports("초안 [P1W1]"))
        final=wf.stage("artifact","design","파일 제작","최종 PPT","standard",["prep-1"])
        job.update(stages=[head,prep,final],mode="artifact",route=r,status="blocked")
        o.control(job["id"],"resume")
        with o.lock:o.dispatch()
        wait_for(lambda:job["stages"][-1]["phase"]=="reviewer" or job["status"]=="failed")
        with o.lock:o.dispatch()
        wait_for(lambda:job["status"]=="done")
        self.assertEqual(job["result"],"공식 근거 [W1]")
        self.assertEqual(job["transferredStages"][0]["revisions"],3)
        self.assertEqual(len(p.calls),2)

if __name__=="__main__":
    unittest.main()
