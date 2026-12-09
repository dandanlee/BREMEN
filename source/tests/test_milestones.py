import base64
import tempfile
import threading
import unittest
from unittest.mock import patch

from office import accounts, development_team, milestones, workflow as wf
from office.mcp_native import NativeSession, invoke
from office.provider import ModelTimeout
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from test_office import ScriptedProvider, reports, wait_for, write


def guide(dependencies):
    return {**reports("정기 메일"), "requirements":"일정 저장 및 송부 확인", "implementation":"일정부터 구현",
            "acceptance":"발송 이력 확인", "boundaries":"로컬 목업", "workType":"new",
            "firstQuestion":"예약한 결과가 이력에 남는가?", "firstEvidence":"샘플 일정을 실행하고 이력의 결과를 읽는다.",
            "serviceArchitecture":"담당자가 일정을 저장하고 발송 이력을 조회한다.",
            "systemArchitecture":"로컬 일정 실행기가 CSV 파일을 만들고 SMTP 어댑터를 호출한다.",
            "milestones":[dict(title=f"기능 {i}", outcome=f"기능 {i} 구현", acceptance=f"기능 {i} 시연",dependsOn=deps)
                          for i,deps in enumerate(dependencies,1)]}


def verdict(impact="none"):
    return {**reports("발송 이력의 저장 결과를 확인합니다."), "impact":impact, "guideCorrection":"",
            "disposition":"pass" if impact=="none" else "changes"}


class MilestoneDevelopment(unittest.TestCase):
    def setUp(self):
        # Recreate persisted milestone jobs from the previous release.
        legacy = patch.object(Office, "install_development_team", Office.install_milestone_team)
        legacy.start()
        self.addCleanup(legacy.stop)

    def test_interrupted_native_writes_survive_reopen_and_enter_review_once(self):
        stale = []
        reviewed = []
        class Provider(ScriptedProvider):
            def specialist(inner, profile, model, effort, instructions, data, schema, stop, progress, work, external=None):
                if schema is wf.MILESTONE_GUIDE:
                    return guide([[]]), {}
                if schema is not wf.IMPLEMENT:
                    self.assertIsNone(work)
                    reviewed.append(data["files"])
                    return verdict(), {}
                if not stale:
                    stale.append(work)
                    session = NativeSession(external)
                    try:
                        for path in ["missing.py", ".env", ".env.local", ".git/config", ".env.example/config"]:
                            name = "read_work_file" if path == "missing.py" else "write_work_file"
                            args = {"path":path} if name=="read_work_file" else write(path,"x")
                            outcome = invoke(session.root,name,args)
                            self.assertTrue(outcome["isError"])
                            self.assertIn(path,outcome["text"])
                        for path, body in [(".env.example","SMTP_HOST="), ("main.py","x=1")]:
                            self.assertFalse(invoke(session.root,"write_work_file",write(path,body))["isError"])
                        self.assertEqual(invoke(session.root,"read_work_file",{"path":"main.py"})["text"],"x=1")
                    finally:
                        session.close()
                    raise ModelTimeout("작성 응답 시간 초과")
                self.assertEqual(work.files, {"main.py":"x=1", ".env.example":"SMTP_HOST="})
                self.assertIn("main.py", data["fileNames"])
                with self.assertRaises(ValueError):
                    stale[0].tool("write_work_file",write("late.py","x=0"))
                work.tool("check_work_edits",{"files":[write("main.py","x=2")]})
                return {**reports(),"files":[]}, {}
        with tempfile.TemporaryDirectory() as directory:
            provider = Provider(None)
            office = Office(directory,provider)
            try:
                ident = Bridge(office).request("chatSend",dict(mode="development",messageId="checkpoint",command="로컬 메일 발송 목업",searchMode="off"))["job"]
                job=office.jobs[ident]
                wait_for(lambda:job["status"]=="blocked")
                self.assertEqual(job["files"],{})
                self.assertEqual(len(development_team.stopped_integration(job)["files"]),2)
                self.assertIn("main.py",job["developmentHandoff"]["content"])
            finally:
                office.close()
            reopened = Office(directory,provider)
            try:
                reopened.control(ident,"resume")
                job=reopened.jobs[ident]
                wait_for(lambda:job["status"]=="done")
                self.assertEqual(reviewed,[{".env.example":"SMTP_HOST=","main.py":"x=2"}])
                self.assertEqual(job["milestoneFlow"]["commits"],["code"])
                self.assertNotIn("pendingEdits",next(s for s in job["stages"] if s["id"]=="code"))
            finally:
                reopened.close()

    def send(self, model, limit=2, **options):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.office = Office(temp.name, ScriptedProvider(model))
        self.addCleanup(self.office.close)
        capacity = patch.object(self.office, "capacity", return_value=(limit,"테스트"))
        capacity.start()
        self.addCleanup(capacity.stop)
        self.bridge = Bridge(self.office)
        response = self.bridge.request("chatSend", dict(mode="development", messageId="milestone-test", command="로컬 메일 발송 목업", searchMode="off", **options))
        self.job = self.office.jobs[response["job"]]

    def finished(self, state="done"):
        wait_for(lambda:self.job["status"] == state)

    def test_codex_only_change_preserves_discretion_without_a_code_repair(self):
        def model(data, schema, stop):
            if schema is wf.MILESTONE_GUIDE:
                return {**guide([[]]), "workType":"change", "serviceArchitecture":"", "systemArchitecture":""}
            if schema is wf.IMPLEMENT:
                self.assertIn("예약한 결과가 이력에 남는가?", data["assigned"])
                return {**reports(), "files":[write("main.py","value = 1")]}
            self.assertIn("샘플 일정을 실행", data["firstCheck"])
            return {**verdict(), "guideCorrection":"원문의 필수 범위는 이력 확인이며 파일 이름은 구현자가 결정한다."}
        self.send(model, codexOnly=True)
        self.finished()
        calls = [data for _,data in self.office.provider.calls]
        self.assertEqual([d["workflow"]["author"] for d in calls], ["codex"] * 3)
        self.assertEqual(len({a["profileId"] for s in self.job["stages"] for a in s["history"] if a.get("profileId")}), 1)
        self.assertEqual(self.job["milestoneFlow"]["commits"], ["code"])
        doc = base64.b64decode(self.job["artifacts"][0]["data"]).decode()
        self.assertIn("원문의 필수 범위는 이력 확인", doc)
        self.assertNotIn("## 시스템 아키텍처", doc)

    def test_saved_pre_policy_stages_still_use_their_original_output_formats(self):
        guide_stage = dict(id="development-guide", phase="author", reportOnly=True, lane="lead")
        self.assertIs(wf.schema_for(guide_stage), wf.LEGACY_MILESTONE_GUIDE)
        self.assertIs(wf.schema_for({**guide_stage,"id":"delivery-review","lane":"review"}), wf.LEGACY_MILESTONE_REVIEW)

    def test_missing_package_is_installed_once_without_rewriting(self):
        self._exercise_environment("package", succeeds=True)

    def test_failed_install_stops_preserving_draft(self):
        self._exercise_environment("package", succeeds=False)

    def test_system_runtime_waits_for_matching_owner_approval(self):
        self._exercise_environment("system", succeeds=True)

    def _exercise_environment(self, mode, succeeds):
        from office import specialists, test_packages
        seen = []
        installed = []
        def model(data, schema, stop):
            if schema is wf.MILESTONE_GUIDE:
                return guide([[]])
            if schema is wf.IMPLEMENT:
                seen.append(data["taskId"])
                return {**reports(), "files":[write("main.py","x=1"),write("requirements.txt","duckdb>=1")]}
            return verdict()
        def checks(work, edits):
            if installed and succeeds:
                return [dict(path="pytest",check="프로젝트 테스트",status="pass",detail="1 passed")]
            if mode == "system":
                return [{**specialists.runner_error("node:test","Node.js 필요"),
                         "systemRequest":dict(formula="node",reason="공유 Node.js와 종속성 설치") }]
            return [{**specialists.runner_error("pytest","테스트 의존성 누락 · duckdb"),"missingPackages":["duckdb"]}]
        def install(*args):
            installed.append(args)
            if not succeeds:
                raise ValueError("offline")
        with patch.object(specialists.WorkingCopy,"checks",checks), patch.object(test_packages,"install",side_effect=install), patch.object(test_packages,"install_system",side_effect=install):
            self.send(model)
            if mode == "system":
                self.finished("awaiting")
                self.assertEqual(installed,[])
                stage = next(s for s in self.job["stages"] if s["state"]=="approval")
                with self.assertRaises(ValueError):
                    self.office.control(self.job["id"],"approve",stage_id=stage["id"],approval_id="stale")
                self.assertEqual(installed,[])
                self.office.control(self.job["id"],"approve",stage_id=stage["id"],approval_id=stage["approval"]["id"])
            self.finished("done" if succeeds else "blocked")
            self.assertEqual(installed[0][-1], "node" if mode=="system" else ["duckdb>=1"])
            self.assertEqual(len(installed),1)
            self.assertEqual(len(seen),1)
            if not succeeds:
                stage=test_packages.pending(self.job)
                self.assertTrue(stage["retryTests"])
                self.assertEqual(len(stage["draft"]["files"]),2)
                self.assertEqual(self.office.auto_package_specs(self.job, stage),[])

    def test_review_overlaps_next_write_and_cannot_see_later_edits(self):
        reviewing, second_started, committed = (threading.Event() for _ in range(3))
        def model(data, schema, stop):
            sid = data["taskId"]
            if schema is wf.MILESTONE_GUIDE:
                return guide([[], [1]])
            if sid == "milestone-1":
                return {**reports(), "files":[write("main.py","version = 1")]}
            if sid == "milestone-1-review":
                reviewing.set()
                self.assertTrue(committed.wait(6))
                self.assertEqual(data["files"]["main.py"],"version = 1")
                self.assertEqual(data["reviewVersion"]["revision"],1)
                return verdict("fix")
            if sid == "code":
                second_started.set()
                self.assertTrue(reviewing.wait(6))
                self.assertEqual(data["files"],{"main.py":"version = 1"})
                return {**reports(), "files":[write("main.py","version = 2")]}
            if schema is wf.IMPLEMENT:
                self.assertEqual(data["files"]["main.py"],"version = 2")
                return {**reports(), "files":[write("main.py","version = 3")]}
            self.assertEqual(data["files"]["main.py"],"version = 3")
            return verdict()
        self.send(model)
        try:
            self.assertTrue(second_started.wait(6))
            wait_for(lambda: self.job["files"].get("main.py")=="version = 2")
            self.assertEqual(self.job["status"],"running")
            self.assertEqual(self.office.provider.peak,2)
            active = self.office.snapshot()["active"]
            self.assertTrue(any(a["workRole"]==milestones.REVIEWER and a["activity"]=="교차 검토" for a in active))
            self.assertTrue(self.office.snapshot()["collaboration"]["occupants"]["peer-room"])
            self.assertEqual({row["role"] for row in self.office.development_roster(self.job)},{milestones.LEAD,milestones.REVIEWER})
        finally:
            committed.set()
        self.finished()
        calls = [data for _,data in self.office.provider.calls]
        self.assertEqual(calls[-1]["taskId"],milestones.FINAL)
        self.assertEqual([d["workflow"]["author"] for d in calls if d.get("reviewVersion")],["codex"]*3)
        self.assertEqual(self.job["files"],{"main.py":"version = 3"})
        document = base64.b64decode(self.job["artifacts"][0]["data"]).decode()
        for value in ("## 서비스 아키텍처","## 시스템 아키텍처","SMTP 어댑터","### M2","선행 마일스톤 · M1"):
            self.assertIn(value,document)
        for d in calls[1:]:
            self.assertEqual(d["developmentGuide"]["content"],document)

    def test_blocking_issue_waits_for_recheck_only_on_dependent_work(self):
        first_review, stop_review = threading.Event(), threading.Event()
        recheck, release = threading.Event(), threading.Event()
        def model(data,schema,stop):
            sid = data["taskId"]
            if schema is wf.MILESTONE_GUIDE:
                return guide([[], [], [1], [], [3]])
            if sid == "milestone-1-review":
                first_review.set()
                return verdict("blocking")
            if sid == "milestone-2":
                self.assertTrue(first_review.wait(5))
                self.assertTrue(stop_review.wait(5))
            if sid == "milestone-1-review-fix-1-review":
                recheck.set()
                self.assertTrue(release.wait(6))
            if schema is wf.IMPLEMENT:
                return {**reports(),"files":[write(sid+".py","VALUE = 1")]}
            return verdict()
        self.send(model)
        try:
            wait_for(lambda:any(s.get("repair") for s in self.job["stages"]))
            stop_review.set()
            self.assertTrue(recheck.wait(6))
            wait_for(lambda:"milestone-4.py" in self.job["files"])
            self.assertNotIn("milestone-3.py", self.job["files"])
        finally:
            stop_review.set()
            release.set()
        self.finished()
        self.assertIn("code.py",self.job["files"])

    def test_final_reviewer_failure_after_quota_handoff_resumes_without_rewriting(self):
        available = False
        def model(data,schema,stop):
            if schema is wf.MILESTONE_GUIDE:
                return guide([[]])
            if schema is wf.IMPLEMENT:
                if data["workflow"]["author"]=="claude":
                    raise accounts.QuotaExhausted("claude","사용 한도","claude")
                self.assertIn("계정 인계",data["developmentHandoff"]["content"])
                return {**reports(),"files":[write("main.py","value = 2")]}
            self.assertEqual(data["workflow"]["author"],"claude")
            if not available:
                raise accounts.QuotaExhausted("claude","리뷰 계정 사용 한도","claude")
            return verdict()
        self.send(model,limit=1)
        self.finished("blocked")
        self.assertTrue(self.office.conversation(self.job["thread"])["turns"][-1]["integrationDraft"])
        self.assertEqual(self.job["files"],{"main.py":"value = 2"})
        previous = len(self.office.provider.calls)
        available = True
        self.office.control(self.job["id"],"resume")
        self.finished()
        self.assertEqual(len(self.office.provider.calls),previous+1)

    def test_repeated_final_findings_wait_for_explicit_resume_and_review_exact_revision(self):
        def model(data,schema,stop):
            if schema is wf.MILESTONE_GUIDE:
                return guide([[]])
            if schema is wf.IMPLEMENT:
                version = int(data["files"].get("version.txt","0"))+1
                return {**reports(), "files":[write("version.txt",str(version))]}
            return verdict("fix" if data["reviewVersion"]["revision"] < 4 else "none")
        self.send(model)
        self.finished("blocked")
        self.assertEqual(self.job["files"],{"version.txt":"3"})
        self.assertEqual([s["reviewedRevision"] for s in self.job["stages"] if s.get("reviewedRevision")],[1,2,3])
        repair = next(s for s in self.job["stages"] if s.get("roleError"))
        self.office.control(self.job["id"],"retryRole",stage_id=repair["id"])
        self.finished()
        self.assertEqual(self.job["files"],{"version.txt":"4"})
        self.assertIn("최종 인수 리뷰",self.job["result"])
        for stage in self.job["stages"]:
            if stage.get("finalReview"):
                self.assertEqual(milestones.subject(self.job,stage)["revision"],stage["reviewedRevision"])

    def test_invalid_architecture_and_plan_never_start_implementation(self):
        def model(data,schema,stop):
            self.assertIs(schema,wf.MILESTONE_GUIDE)
            result = guide([[]])
            result["systemArchitecture"] = " "
            return result
        self.send(model)
        self.finished("blocked")
        self.assertEqual(self.job["files"],{})
        self.assertFalse(self.job.get("artifacts"))
        for deps in ([[1]], [[],[2]], [[],[1,1]]):
            with self.assertRaises(ValueError):
                milestones.validate_plan(guide(deps)["milestones"])
