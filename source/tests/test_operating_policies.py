import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mac import build
from office import accounts, activity, backup, console, materials, model_fit, organization, workflow as wf
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.provider import ModelProvider
from test_office import ScriptedProvider, approve, reports, route, wait_for
from test_organization import enable


def simple(data,schema,stop):
    return route() if schema is wf.ROUTE else approve()


class OperatingPolicyTests(unittest.TestCase):
    def office(self, callback=simple, start=False):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        provider=ScriptedProvider(callback)
        o=Office(directory.name,provider,start=start)
        self.addCleanup(o.close)
        with patch("office.desktop.connection",return_value={"codex":"chatgpt","api":False}):
            bridge=Bridge(o)
        bridge.refresh=lambda *args,**kwargs: None
        return o,provider,bridge

    def test_cli_restricted_file_dispatch_approval_and_public_context(self):
        secret="고객 전용 원가 테이블"
        def answer(d,s,stop):
            if s is wf.PRIMARY_OUTPUT and secret in json.dumps(d,ensure_ascii=False):
                return {**reports(secret), "files":[], "artifacts":[]}
            if s is wf.ROUTE and secret in json.dumps(d,ensure_ascii=False):
                return {**route(),"answer":secret}
            return simple(d,s,stop)
        o,provider,b=self.office(answer,start=True)
        state=enable(o,tasks="연구 논문과 발표")
        researcher=next(m for m in state["members"] if m["team"]=="연구실")
        team=organization.room_key("연구실")
        project=o.save_project(None,"업무","",[],{"private.md":secret,"public.md":"공통 용어"},
                               file_access={"private.md":[team]})["id"]
        row=console.execute(b,["new","--project",project,"--reference","private.md","수치를 확인해 줘"])
        jid=row["job"]
        wait_for(lambda:o.detail(jid)["status"]=="awaiting")
        self.assertEqual(len(provider.calls),1)
        self.assertEqual(provider.calls[0][1]["member"]["name"],researcher["name"])
        self.assertEqual(o.detail(jid)["evidence"]["status"],"off")
        stage=o.jobs[jid]["stages"][0]
        self.assertEqual(o.snapshot()["collaboration"]["occupants"]["owner-room"][0]["job"],jid)
        o.control(jid,"approve",stage_id=stage["id"],approval_id=stage["approval"]["id"])
        self.assertEqual(o.detail(jid)["status"],"done")
        self.assertEqual(o.detail(jid)["movements"][-1]["dest"],"lounge")
        self.assertIn("소유자 승인 전달",[m["action"] for m in o.detail(jid)["movements"]])
        public=o.submit("다른 주제",project=project,search_mode="off")
        wait_for(lambda:o.detail(public)["status"]=="done")
        self.assertNotIn(secret,json.dumps(provider.calls[1:],ensure_ascii=False))
        child=o.jobs[o.submit("그 수치",parent=jid)]
        self.assertEqual(materials.readers(o,child),{team})

    def test_intersection_and_revoking_access_during_a_call(self):
        entered,release=threading.Event(),threading.Event()
        def slow(d,s,stop):
            if not entered.is_set():
                entered.set()
                release.wait(4)
                return {**route(),"answer":"이전 권한의 늦은 응답"}
            return simple(d,s,stop)
        o,provider,b=self.office(slow,start=True)
        self.addCleanup(release.set)
        files={"a.md":"원가","b.md":"세율"}
        p=o.save_project(None,"권한","",[],files,file_access={"b.md":["plan"]})["id"]
        jid=o.submit("a.md 확인",project=p,search_mode="off")
        self.assertTrue(entered.wait(3))
        o.save_project(p,"권한","",[],file_access={"a.md":["qa"]})
        self.assertEqual(o.detail(jid)["status"],"paused")
        release.set()
        wait_for(lambda:not o.snapshot()["active"])
        self.assertNotIn("늦은 응답",json.dumps(o.jobs[jid],ensure_ascii=False))
        with self.assertRaisesRegex(ValueError,"함께 읽을"):
            o.submit("두 파일 사용",project=p,project_files=["a.md","b.md"])
        o.control(jid,"resume")
        wait_for(lambda:o.detail(jid)["status"]=="done")
        self.assertEqual({h["agent"] for h in o.jobs[jid]["stages"][0]["history"]},set(wf.DEPARTMENTS["qa"][3:5]))

    def test_moving_member_revokes_old_job_access_and_moving_thread_preserves_origin(self):
        o,_,_=self.office()
        state=enable(o,tasks="연구와 보고서")
        researcher=next(m for m in state["members"] if m["team"]=="연구실")
        room=organization.room_key("연구실")
        p=o.save_project(None,"원본","",[],{"report.md":"원본"},file_access={"report.md":[room]})["id"]
        job=o.jobs[o.submit("report.md",project=p)]
        self.assertEqual(materials.eligible_members(o,job,{room})[0]["id"],researcher["id"])
        draft=o.org.action("orgEdit",{})["draft"]
        next(m for m in draft["members"] if m["id"]==researcher["id"])["team"]="문서 제작실"
        o.org.action("orgApprove",dict(token=draft["token"],members=draft["members"]))
        self.assertEqual(job["status"],"paused")
        self.assertEqual(materials.eligible_members(o,job,{room}),[])
        dest=o.save_project(None,"새 프로젝트","",[])["id"]
        job["projectContext"].pop("id")
        job.pop("organizationProject")
        o.move_thread(job["thread"],dest)
        self.assertEqual(job["projectContext"]["id"],p)
        self.assertEqual(materials.readers(o,job),{room})

    def test_deep_source_provenance_and_new_restrictions_on_previous_work(self):
        o,_,_=self.office()
        p=o.save_project(None,"이전 자료","",[],{"cost.txt":"금액"})["id"]
        source=o.jobs[o.submit("자료 요약",project=p)]
        source.update(status="done",result="금액 12")
        derived=o.jobs[o.submit("관련 내용",project=p)]
        self.assertEqual(derived["projectContext"]["relatedConversations"][0]["task"],source["number"])
        o.save_project(p,"이전 자료","",[],file_access={"cost.txt":["qa"]})
        self.assertEqual(materials.readers(o,derived),{"qa"})
        previous=derived
        for n in range(1150):
            child=dict(id="past"+str(n),thread=previous["thread"],number=n+4,parent=previous["id"],status="done")
            o.jobs[child["id"]]=child
            previous=child
        self.assertEqual(materials.readers(o,previous),{"qa"})

    def test_measured_assignment_and_explicit_member_model(self):
        o,provider,_=self.office(start=True)
        fallback=accounts.MODELS["codex"]["light"]
        best=accounts.MODELS["codex"]["standard"]
        with o.lock:
            old=o.jobs[o.submit("비교 기록",search_mode="off")]
            old["status"]="done"
            st=old["stages"][0]
            for model,speed,accepted in ((fallback,8,False),(best,2,True)):
                for _ in range(3):
                    st["history"].append(dict(profileId="codex",model=model,phase="author",tier="light",
                                              accepted=accepted,seconds=speed,usd=0,costSource="included"))
            other=o.submit("작업",account="codex",search_mode="off")
        wait_for(lambda:o.detail(other)["status"]=="done")
        h=o.jobs[other]["stages"][0]["history"][0]
        self.assertEqual((h["profileId"],h["model"],h["modelEvidence"]["samples"]),("codex",best,3))
        enable(o,tasks="보고서")
        edit=o.org.action("orgEdit",{})["draft"]
        head=next(m for m in edit["members"] if m["function"]=="hq")
        head.update(account="codex",model=fallback)
        o.org.action("orgApprove",dict(token=edit["token"],members=edit["members"]))
        pinned=o.submit("다른 작업",account="codex",search_mode="off")
        wait_for(lambda:o.detail(pinned)["status"]=="done")
        record=o.jobs[pinned]["stages"][0]["history"][0]
        self.assertEqual(record["model"],fallback)
        self.assertNotIn("modelEvidence",record)

    def test_historical_billing_is_readable_and_immutable(self):
        o,_,bridge=self.office()
        rates={"input":2.0,"cached":1.0,"output":10.0}
        usage=dict(input=1000,output=100,cached=400)
        self.assertEqual(model_fit.cost(usage,"api",rates),(.0026,"rate"))
        self.assertEqual(model_fit.cost(usage,"codex",rates),(0,"included"))
        job=o.jobs[o.submit("과거 비교",search_mode="off")]
        history=job["stages"][0]["history"]
        history.append(dict(call="example",profileId="api",model="past",phase="author",tier="light",
                            seconds=2,accepted=True,usd=.025,costSource="invoice"))
        with self.assertRaises(ValueError):
            bridge.request("modelBilled",dict(job=job["id"],call="example",usd=1))
        self.assertEqual(model_fit.measurements(o)[0]["usd"],.025)

    def test_restore_discards_foreign_credential_pointer_and_keeps_history(self):
        o,_,_=self.office()
        o.profiles["api"]={"id":"api","kind":"api","label":"이전 계정","keychainSlot":"old-slot"}
        o.save(meta="profiles")
        job=o.jobs[o.submit("보존할 결과",search_mode="off")]
        job.update(status="done",provider="api",profileId="api",result="저장된 결과")
        o.save(job)
        with tempfile.TemporaryDirectory() as temp:
            dest=Path(temp)/"restored"
            dest.mkdir()
            file=Path(temp)/"backup.sqlite3"
            backup.export(o.db,file,o.directory)
            backup.stage(file,dest)
            backup.apply_pending(dest)
            restored=Office(dest,start=False)
            try:
                self.assertNotIn("keychainSlot",restored.profiles["api"])
                self.assertNotIn("allowMeteredApi",restored.settings)
                self.assertEqual(restored.jobs[job["id"]]["result"],"저장된 결과")
                self.assertFalse(restored.available_account("api"))
            finally:restored.close()

    def test_authorized_growth_is_scoped_frozen_and_reversible(self):
        o,_,_=self.office()
        state=enable(o,tasks="연구 문서")
        author=next(m for m in state["members"] if m["team"]=="연구실")
        for i in range(3):
            j=o.jobs[o.submit("비공개 자료 내용 "+str(i))]
            s=wf.stage("summary","feas","연구","내용","standard",[])
            s.update(state="done",authorMember=author["id"],draft=reports("비공개 자료 내용 [D1]"))
            j.update(stages=[s],status="done")
        before=o.jobs[o.submit("기존 업무")]
        def consent(team):
            return o.org.action("orgGrowthPolicy",dict(version=o.org_state["version"],kinds=["lesson"],teams=[team]))
        consent("본사")
        self.assertFalse(o.org_state.get("growthLog"))
        updated=consent("연구실")
        learned=updated["growthLog"][0]
        self.assertEqual(learned["evidence"],[1,2,3])
        self.assertNotIn("비공개",json.dumps(o.org_state["lessons"],ensure_ascii=False))
        after=o.jobs[o.submit("새 업무")]
        for job,trained in ((before,False),(after,True)):
            stage=job["stages"][0]
            stage["authorMember"]=author["id"]
            data,_=o.context(job,stage)
            self.assertEqual(bool(data["member"].get("approvedGuidelines")),trained)
        o.org.action("orgGrowthUndo",dict(version=o.org_state["version"],id=learned["id"]))
        self.assertFalse(o.org_state["growthLog"][0]["active"])
        self.assertFalse(o.org.auto_growth())
        newest=o.org.snapshot_for_job()
        self.assertFalse(next(m for m in newest["members"] if m["id"]==author["id"])["lessons"])

    def test_parallel_handoffs_and_review_room_follow_real_transitions(self):
        o,_,_=self.office()
        j=o.jobs[o.submit("합의안")]
        parents=[wf.stage(str(i),"plan","분석 "+str(i),"","standard",[]) for i in (1,2)]
        for s in parents:
            s.update(state="done",lastActor=s["title"],location="plan",draft=reports(s["title"]))
        joined=wf.stage("joined","qa","종합","","standard",["1","2"])
        joined["state"]="running"
        j.update(status="running",stages=parents+[joined])
        actor=dict(agent="종합 담당자",group="qa",phase="author")
        activity.start(j,joined,actor)
        self.assertEqual([m["dest"] for m in j["movements"]],["meeting"]*3)
        data,_=o.context(j,joined)
        self.assertEqual({r["role"] for r in data["meetingParticipants"]},{"분석 1","분석 2"})
        self.assertEqual(len(data["handoffs"]),2)
        self.assertEqual(activity.snapshot([j])["occupants"]["meeting"][0]["who"],actor["agent"])
        activity.start(j,joined,dict(agent="검토 담당자",group="review",phase="reviewer"))
        self.assertEqual(activity.snapshot([j])["occupants"]["peer-room"][0]["who"],"검토 담당자")

    def test_notarization_waits_for_acceptance_before_stapling(self):
        with patch.object(subprocess,"run") as run, patch.object(subprocess,"check_output") as submit:
            submit.return_value='{"status":"Invalid","id":"test"}'
            with self.assertRaisesRegex(RuntimeError,"Invalid"):
                build.notarize(Path("BREMEN.app"),Path("/tmp"),"profile")
            self.assertEqual(len(run.call_args_list),1)
            run.reset_mock()
            submit.return_value='{"status":"Accepted","id":"test"}'
            build.notarize(Path("BREMEN.app"),Path("/tmp"),"profile")
            self.assertIn("--wait",submit.call_args.args[0])
            self.assertEqual([call.args[0][1:3] for call in run.call_args_list[1:3]],[["stapler","staple"],["stapler","validate"]])
