import base64
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

from office import accounts, chat_modes, development_team, recovery, specialists, workflow as wf
from office.accounts import SubscriptionError
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.provider import ModelTimeout
from test_office import ScriptedProvider, reports, wait_for, write
from test_artifact_formats import SOURCES


class ChatModes(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.fail_family = None
        self.barrier = None
        self.office = Office(self.directory.name, ScriptedProvider(self.model))
        self.addCleanup(lambda:self.office.close())
        self.bridge = Bridge(self.office)
        self.n = 0

    def model(self, data, schema, stop):
        if "workflow" not in data and data.get("taskId") in ("draft-codex", "draft-claude", "review-codex", "review-claude", "product-plan", "code"):
            if schema is wf.IMPLEMENT:
                return {**reports("버튼 구현"), "files":[write("main.py","print('ok')\n")]}
            return reports(data["taskId"]+" 본문")
        info = data["workflow"]
        family = info["author"]
        if self.barrier:
            self.barrier.wait(timeout=4)
        if family == self.fail_family:
            raise SubscriptionError("구독 연결 확인")
        if schema is wf.ARTIFACT:
            def manuscript(kind):
                if kind=="docx":
                    return "# 보고서\n\n"+family+" 원고"
                return SOURCES[kind].replace("매출",family+" 매출")
            return dict(summary=family + " 파일", artifacts=[
                dict(name="보고서."+kind, content=manuscript(kind))
                for kind in data["requestedFormats"]])
        if schema is wf.MILESTONE_GUIDE:
            return {**self.model(data,wf.DEVELOPMENT_GUIDE,stop),
                    "serviceArchitecture":"담당자가 수업 화면을 열고 수업에 참여한다.",
                    "systemArchitecture":"로컬 UI가 저장된 수업을 읽는다.",
                    "milestones":[dict(title="수업",outcome="수업 화면 구현",acceptance="수업 시작",dependsOn=[])]}
        if schema is wf.MILESTONE_REVIEW:
            return {**reports("저장된 버전의 실행 흐름을 대조했습니다."), "impact":"none", "guideCorrection":""}
        if schema is wf.DEVELOPMENT_DESIGN:
            return {**reports("단일 로컬 모듈의 실행 흐름"),"contract":"main.py를 실행한다.","uxPaths":[],"frontendPaths":[],"backendPaths":["main.py"]}
        if data["taskId"]=="dev-ux":
            return {**reports("화면 디자인"),"files":[write("style.css","main {color: black;}")]}
        if schema is wf.IMPLEMENT:
            return {**reports("버튼 구현"), "files":[write("main.py","print('ok')\n")]}
        if schema is wf.DEVELOPMENT_GUIDE:
            return {**reports("웹캠 없이 홈트레이닝"), "workType":"new", "firstQuestion":"사용자가 수업을 시작할 수 있는가?", "firstEvidence":"시작 동작 후 수업 진행 화면을 확인한다.",
                    "requirements":"강사를 따라한다.", "implementation":"수업 화면을 먼저 구현한다.",
                    "acceptance":"카메라 권한 없이 수업이 시작된다.", "boundaries":"웹캠 인식은 보류한다."}
        if schema is recovery.FIRST_IMPLEMENTATION:
            return {**reports("수선 접수 구현"),"firstFile":dict(path="main.py",content="print('수선 접수')\n"),
                    "additionalFiles":[write("README.md","# 수선 접수")]}
        label = " "+data["taskId"] if info["action"] == "cross" else ""
        if schema is wf.IDEA_CRITIQUE:
            return {**reports(family+" "+data["taskId"]+" 결과"), "materialIssues":[]}
        if schema is wf.IDEA_REPLY:
            return {**reports(family+" "+data["taskId"]+" 결과"), "materialIssues":[], "positions":[]}
        return reports(family+" "+info["action"]+label+" 결과")

    def send(self, mode, command, thread=None, **fields):
        self.n += 1
        return self.bridge.request("chatSend",dict(mode=mode, command=command, thread=thread, searchMode="off",
                                  messageId="flow-test-"+str(self.n), **fields))

    def finished(self, result, statuses=("done",)):
        def read():
            rows = [j for j in self.office.conversation(result["thread"])["turns"] if j.get("flow",{}).get("batch")==result["job"]]
            return rows if rows and all(row["status"] in statuses for row in rows) else None
        return wait_for(read)

    def test_independent_drafts_manual_cross_adoption_development_and_dual_code_review(self):
        self.barrier = threading.Barrier(2)
        with patch.object(self.office, "capacity", return_value=(4,"test")):
            first = self.send("ideas","강사를 보며 따라가는 게임")
            rows = self.finished(first)
        self.barrier = None
        self.assertEqual([r["family"] for r in rows], ["codex","claude"])
        self.assertTrue(all(not data["conversation"] for _,data in self.office.provider.calls))
        self.assertEqual(len(self.office.provider.calls),2)
        thread = first["thread"]
        improved = self.send("ideas","강사 시야를 검토",thread,flowAction="cross",target=rows[0]["id"])
        revised = self.finished(improved)
        desks = {j["id"]:j["desk"] for j in self.office.snapshot()["jobs"]}
        self.assertEqual(len(revised),1)
        self.assertTrue(desks[revised[0]["id"]]["jointReview"])
        self.assertFalse(revised[0]["flow"]["pair"])
        self.assertFalse(revised[0]["flow"]["extraExchange"])
        stages = self.office.jobs[improved["job"]]["stages"]
        authors = {s["id"]:s["history"][-1]["profileId"] for s in stages}
        self.assertEqual(authors,{"review-1-codex":"codex","review-1-claude":"claude","review-2-codex":"codex","review-2-claude":"claude","expert-answer":"codex"})
        self.assertEqual(revised[0]["result"],stages[-1]["draft"]["report"])
        for _, data in self.office.provider.calls[-5:]:
            sid = data["taskId"]
            self.assertEqual(data["workflow"]["author"],authors[sid])
            previous = {r["taskId"]:r["report"] for r in data["handoffs"]}
            upstream = [s for s in stages if s["id"].startswith("review-") and
                        (sid == "expert-answer" or sid.startswith("review-2-") and s["id"].startswith("review-1-"))]
            self.assertEqual(previous,{s["id"]:s["draft"]["report"] for s in upstream})
            self.assertEqual(data["workflow"]["compareInputs"],[r["id"] for r in rows])
            self.assertEqual([r["assistant"] for r in data["conversation"]],[r["result"] for r in rows])
            self.assertEqual(data["originalRequest"],"강사를 보며 따라가는 게임")
        duplicate = self.send("ideas","강사 시야를 검토",thread,flowAction="cross",target=rows[1]["id"])
        self.assertEqual(duplicate,improved)
        chosen = revised[0]["id"]
        self.bridge.request("selectAnswer", dict(thread=thread, job=chosen, note="웹캠 보류"))
        built = self.send("development","이 안으로 구현",thread,target=chosen)
        self.finished(built)
        desk = self.office.summary(self.office.jobs[built["job"]])["desk"]
        self.assertEqual((desk["room"],desk["sourceRoom"],desk["sourceNumber"]),("development","ideas",revised[0]["number"]))
        payload = self.office.provider.calls[-1][1]
        planning = self.office.provider.calls[-6][1]
        self.assertEqual(planning["priorResult"], revised[0]["result"])
        self.assertEqual(planning["priorRequest"], "강사를 보며 따라가는 게임")
        self.assertEqual(planning["userDecision"], "웹캠 보류")
        self.assertEqual(self.office.jobs[built["job"]]["mode"], "build")
        self.assertNotIn("conversation", payload)
        self.assertIn("product-plan 본문", payload["command"])
        review = self.send("development","같은 코드 리뷰",thread,flowAction="codeReview",target=built["job"])
        self.finished(review)
        pair = [data for _, data in self.office.provider.calls[-2:]]
        self.assertEqual(pair[0]["reviewVersion"],pair[1]["reviewVersion"])
        self.assertEqual(pair[0]["files"],pair[1]["files"])
        self.assertIn("main.py",pair[0]["files"])
        self.assertEqual(self.office.conversation(thread)["selection"]["job"], chosen)
        self.assertEqual(len(self.office.provider.calls),15)
        self.assertEqual(pair[0]["productPlan"],"product-plan 본문")
        self.assertEqual(pair[1]["productPlan"],"product-plan 본문")

    @patch.object(Office, "install_development_team", Office.install_milestone_team)
    def test_legacy_published_guide_is_the_implementation_input_and_survives_retries(self):
        first = self.send("ideas","홈트레이닝 첫 버전")
        self.finished(first)
        review = self.send("ideas","웹캠 범위 검토",first["thread"],flowAction="cross",target=first["job"])
        chosen, = self.finished(review)
        final_text = ("검토 결과. " * 1500) + "최종 판단 전제는 오프라인 수업이다."
        with self.office.lock:
            plan = self.office.jobs[chosen["id"]]
            plan["result"] = final_text
            self.office.save(plan)
        self.bridge.request("selectAnswer",dict(thread=first["thread"],job=chosen["id"],note="웹캠 보류"))
        coding = threading.Event()
        unblock = threading.Event()
        def model(data,schema,stop):
            if schema is wf.IMPLEMENT:
                coding.set()
                unblock.wait(5)
                raise SubscriptionError("코드 작성 중 연결 끊김")
            return self.model(data,schema,stop)
        self.office.provider.fn = model
        build = self.send("development","키보드 조작도 포함",first["thread"],target=chosen["id"])
        try:
            self.assertTrue(coding.wait(5))
            turn = self.office.conversation(build["thread"])["turns"][-1]
            self.assertEqual(turn["status"],"running")
            card, = turn["artifacts"]
            self.assertEqual((card["purpose"],card["sourceNumber"]),("developmentGuide",chosen["number"]))
            params = dict(id=build["job"],name=card["name"])
            raw = base64.b64decode(self.bridge.request("artifactData",{**params,"preview":True})["data"])
            exported = Path(self.directory.name)/"guide.md"
            self.bridge.request("writeArtifact",{**params,"path":str(exported)})
            self.assertEqual(exported.read_bytes(),raw)
            guide = dict(name=card["name"],content=raw.decode())
            for value in (final_text,"웹캠 보류","키보드 조작도 포함","카메라 권한 없이 수업이 시작된다."):
                self.assertIn(value,guide["content"])
            self.assertEqual(self.office.provider.calls[-1][1]["developmentGuide"],guide)
        finally:
            unblock.set()
        self.finished(build,("blocked",))
        self.office.close()
        self.office = Office(self.directory.name,ScriptedProvider(self.model))
        self.bridge = Bridge(self.office)
        self.bridge.request("control",dict(id=build["job"],action="resume"))
        self.finished(build)
        self.assertEqual([d["taskId"] for _,d in self.office.provider.calls],["code","delivery-review"])
        self.assertEqual(self.office.provider.calls[0][1]["developmentGuide"],guide)
        self.assertIn("실행기가 확인한 결과",self.office.jobs[build["job"]]["result"])
        archive = Path(self.directory.name)/"development.zip"
        self.bridge.request("export",dict(id=build["job"],path=str(archive)))
        with zipfile.ZipFile(archive) as exported:
            self.assertEqual(exported.read("artifacts/"+card["name"]),raw)
            self.assertIn("project/main.py",exported.namelist())
        self.finished(self.send("development","버튼도 추가",first["thread"]))
        self.assertEqual([d["taskId"] for _,d in self.office.provider.calls],["code","delivery-review","development-guide","code","delivery-review"])
        self.assertEqual(self.office.provider.calls[2][1]["developmentGuide"],guide)
        self.assertIn("버튼도 추가",self.office.provider.calls[-1][1]["developmentGuide"]["content"])

    @patch.object(Office, "install_development_team", Office.install_milestone_team)
    def test_legacy_incomplete_handoff_blocks_code_until_guide_is_ready(self):
        pair = self.send("ideas","수업 시스템")
        self.finished(pair)
        def incomplete(data,schema,stop):
            answer = self.model(data,schema,stop)
            if schema is wf.MILESTONE_GUIDE:
                answer["acceptance"] = " "
            return answer
        self.office.provider.fn = incomplete
        build = self.send("development","이 안으로 구현",pair["thread"],target=pair["job"])
        turn, = self.finished(build,("blocked",))
        self.assertEqual(turn["artifacts"],[])
        self.assertNotIn("code",[d["taskId"] for _,d in self.office.provider.calls])
        self.office.provider.fn = self.model
        self.bridge.request("control",dict(id=build["job"],action="resume"))
        turn, = self.finished(build)
        self.assertEqual(len(turn["artifacts"]),1)

    @patch.object(Office, "install_development_team", Office.install_milestone_team)
    def test_legacy_direct_mail_mockup_plans_from_request_and_uses_the_downloadable_guide(self):
        prompt = ("담당자 로컬에서 쓸 메일 전송 서비스 목업을 만들어 주세요. 로그인 후 Snowflake 스키마와 테이블을 보고, "
                  "일정·연락처 그룹·쿼리 저장·송부 확인 메뉴에서 CSV를 추출하고 SMTP로 정기 발송합니다. "
                  "소스와 로컬 실행 방법도 주세요.")
        def mail_model(data,schema,stop):
            if schema is wf.MILESTONE_GUIDE:
                return {**self.model(data,schema,stop),**reports("담당자 한 명이 로컬에서 정기 메일 발송을 관리한다."),
                        "requirements":"로그인, Snowflake 스키마·테이블 탐색, 일정·연락처·쿼리 저장·송부 확인",
                        "implementation":"로컬 샘플 데이터와 SMTP 어댑터를 분리하고 CSV 추출과 발송 이력을 연결한다.",
                        "acceptance":"목업 일정이 실행되면 수신자 그룹에 대응하는 CSV와 발송 결과가 기록된다.",
                        "boundaries":"실제 Snowflake 및 SMTP 접속 검증에는 사용자 설정이 필요하다."}
            return self.model(data,schema,stop)
        self.office.provider.fn = mail_model
        build = self.send("development",prompt)
        turn, = self.finished(build)
        self.assertEqual(len(self.office.jobs),1)
        planning, implementation, review = [data for _,data in self.office.provider.calls]
        self.assertEqual([planning["taskId"],implementation["taskId"],review["taskId"]],["development-guide","code","delivery-review"])
        self.assertEqual(planning["command"],prompt)
        self.assertNotIn("implementationBasis",planning)
        guide, = turn["artifacts"]
        raw = self.bridge.request("artifactData",dict(id=turn["id"],name=guide["name"],preview=True))
        content = base64.b64decode(raw["data"]).decode()
        self.assertEqual(content.count(prompt),1)
        self.assertIn("## 완료 기준과 검증 방법",content)
        self.assertIn("목업 일정이 실행되면",content)
        self.assertNotIn("## 기준 기획 원문",content)
        self.assertEqual(implementation["developmentGuide"],dict(name=guide["name"],content=content))
        self.finished(self.send("development","수신자 그룹 이름도 바꿀 수 있게 해주세요.",build["thread"]))
        self.assertEqual([d["taskId"] for _,d in self.office.provider.calls],["development-guide","code","delivery-review"]*2)

    def test_runner_crash_preserves_draft_and_resumes_only_checks_after_restart(self):
        def author(data,schema,stop):
            if schema is wf.IMPLEMENT:
                return {**reports("구현"),"files":[write("main.test.js","require('node:test')('ok', () => {});")]}
            return self.model(data,schema,stop)
        self.office.provider.fn = author
        crashed = specialists.runner_error("node:test","격리 실행기 시작 실패 · SIGABRT")
        with patch.object(self.office,"install_development_team"), patch.object(specialists,"_contained_tests",return_value=crashed):
            build = self.send("development","로컬 목업 생성")
            turn, = self.finished(build,("blocked",))
        job = self.office.jobs[build["job"]]
        code = job["stages"][-1]
        self.assertTrue(turn["retryTests"])
        self.assertIn("SIGABRT",turn["error"])
        self.assertEqual(code["revisions"],0)
        self.assertEqual(job["files"],{})
        self.assertEqual(len(self.office.provider.calls),2)
        draft = code["draft"]["files"][0]
        # Simulate the rows persisted by v2.5.0 before runner errors were distinguished.
        with self.office.lock:
            code.pop("retryTests")
            code.update(revisions=3, check=[dict(path="node:test",check="프로젝트 테스트",status="fail",detail="실행 제한 또는 오류")])
            self.office.save(job)
        self.office.close()
        self.office = Office(self.directory.name,ScriptedProvider(author))
        self.bridge = Bridge(self.office)
        with patch.object(specialists,"_contained_tests",return_value=crashed):
            self.bridge.request("control",dict(id=build["job"],action="resume"))
            self.finished(build,("blocked",))
        self.assertEqual(self.office.jobs[build["job"]]["stages"][-1]["revisions"],0)
        def suite(root,kind,argv,stop):
            self.assertEqual((root/draft["path"]).read_text(),draft["content"])
            return dict(path=kind,check="프로젝트 테스트",status="pass",detail="tests 1")
        with patch.object(specialists,"_contained_tests",side_effect=suite):
            self.bridge.request("control",dict(id=build["job"],action="resume"))
            recovered, = self.finished(build)
        self.assertFalse(recovered["retryTests"])
        self.assertEqual(len(self.office.provider.calls),0)
        self.assertEqual(self.office.jobs[build["job"]]["files"],{draft["path"]:draft["content"]})
        self.assertIn("tests 1",recovered["result"])

    def test_both_providers_can_read_the_whole_long_guide(self):
        content = "시나리오별 완료 기준\n" * 6000 + "마지막 항목"
        for family in ("codex","claude"):
            payload = {"developmentGuide":{"name":"개발지침서-003.md","content":content}}
            reader, rules = chat_modes.prepare_references(payload,None,None,family)
            ref = payload["developmentGuide"]
            self.assertIn("read_chat_record",rules)
            parts = [reader.call("read_chat_record",dict(job=ref["record"],offset=n))["text"]
                     for n in range(0,ref["characters"],12000)]
            self.assertEqual("".join(parts),content)

    def test_handoff_parallel_front_and_back_use_one_contract_and_integrate_both(self):
        self.office.install_development_team = development_team.install  # Persist a pre-milestone team job.
        ideas = self.send("ideas","메일 서비스 기획"); self.finished(ideas)
        first = threading.Barrier(3)
        held = threading.Event()
        def implement(data,schema,stop):
            if schema is wf.DEVELOPMENT_DESIGN:
                return {**reports("메일 전송 화면"),"contract":"GET /schedules returns []",
                        "uxPaths":["style.css"],"frontendPaths":["index.html"],"backendPaths":["server.py"]}
            if schema is wf.IMPLEMENT:
                self.assertEqual(data["teamDesign"]["contract"],"GET /schedules returns []")
                first.wait(timeout=4)
                held.wait(4)
                path, = data["ownedPaths"]
                body = "<main>일정</main>" if path=="index.html" else "main {color:black;}" if path=="style.css" else "SCHEDULES = []"
                return {**reports(path),"files":[write(path,body)]}
            return self.model(data,schema,stop)
        self.office.provider.fn = implement
        with patch.object(self.office,"capacity",return_value=(4,"test")):
            built = self.send("development","이 기획으로 구현",ideas["thread"],target=ideas["job"])
            try:
                active = wait_for(lambda: [a for a in self.office.snapshot()["active"] if a["job"]==built["job"]]
                                  if self.office.provider.inflight==3 else None)
                self.assertEqual({(a["agent"],a["profileId"]) for a in active},
                                 {("UX/UI 디자이너","claude"),("프론트엔드 엔지니어","claude"),("백엔드 엔지니어","claude")})
                detail = self.office.detail(built["job"])
                for actor in active:
                    stage = next(s for s in detail["stages"] if s["id"]==actor["stage"])
                    self.assertIn(actor["profileLabel"],stage["executionLabel"])
                    self.assertIn(actor["model"],stage["executionLabel"])
                self.assertEqual(self.office.jobs[built["job"]]["files"],{})
            finally:
                held.set()
            turn, = self.finished(built)
        self.assertEqual({s["role"] for s in turn["developmentTeam"]},{"UX/UI 디자이너","프론트엔드 엔지니어","백엔드 엔지니어"})
        self.assertEqual(set(self.office.jobs[built["job"]]["files"]),{"index.html","server.py","style.css"})
        self.finished(self.send("development","두 모델 코드 리뷰",ideas["thread"],target=built["job"],flowAction="codeReview"))
        for _,d in self.office.provider.calls[-2:]:
            self.assertEqual({e["path"] for e in d["reviewVersion"]["changes"]},{"index.html","server.py","style.css"})

    def test_failed_role_preserves_sibling_work_and_retries_only_its_scope(self):
        self.office.install_development_team = development_team.install  # Persist a pre-milestone team job.
        fail = True
        def author(data,schema,stop):
            if schema is wf.DEVELOPMENT_DESIGN:
                return {**reports("입력 화면"),"contract":"POST /send","uxPaths":["style.css"],"frontendPaths":["index.html"],"backendPaths":["server.py"]}
            if data["taskId"]=="dev-frontend":
                if fail: raise SubscriptionError("로그인이 필요합니다")
                return {**reports("화면"),"files":[write("index.html","<main>메일</main>")]}
            if data["taskId"]=="dev-backend":
                return {**reports("서버"),"files":[write("server.py","SENT = []")]}
            return self.model(data,schema,stop)
        self.office.provider.fn = author
        built = self.send("development","메일 서비스 목업")
        turn, = self.finished(built,("blocked",))
        self.assertIn("프론트엔드 엔지니어",turn["error"])
        self.assertEqual([(s["role"],s["state"]) for s in turn["developmentTeam"]][-2:],
                         [("프론트엔드 엔지니어","blocked"),("백엔드 엔지니어","done")])
        fail = False
        self.office.provider.calls.clear()
        self.bridge.request("control",dict(id=built["job"],action="resume"))
        self.finished(built)
        self.assertEqual([d["taskId"] for _,d in self.office.provider.calls],["dev-frontend"])

    def test_file_ownership_is_enforced_before_running_the_combined_suite(self):
        self.office.install_development_team = development_team.install  # Persist a pre-milestone team job.
        designs, backend_calls, test_trees = [], [], []
        def author(data,schema,stop):
            if schema is wf.DEVELOPMENT_DESIGN:
                designs.append(data)
                return {**reports("메일 폼"),"contract":"submit()", "uxPaths":["style.css"],"frontendPaths":["form.js"],
                        "backendPaths":["form.js"] if len(designs)==1 else ["mail.test.js"]}
            if data["taskId"]=="dev-frontend":
                return {**reports("화면"),"files":[write("form.js","exports.submit=()=>true;")]}
            if data["taskId"]=="dev-backend":
                backend_calls.append(data)
                name = "form.js" if len(backend_calls)==1 else "mail.test.js"
                return {**reports("검사"),"files":[write(name,"require('node:test')('submit',()=>require('./form.js').submit());")]}
            return self.model(data,schema,stop)
        def suite(folder,kind,args,stop):
            test_trees.append(sorted(p.name for p in folder.iterdir()))
            return dict(path=kind,check="프로젝트 테스트",status="pass",detail="test fixture")
        self.office.provider.fn = author
        with patch.object(specialists,"_contained_tests",side_effect=suite):
            built = self.send("development","폼과 메일 테스트 구현")
            self.finished(built)
        self.assertIn("서로 다른 파일",designs[-1]["feedback"])
        self.assertIn("담당 범위",backend_calls[-1]["feedback"])
        self.assertEqual(test_trees,[["form.js","mail.test.js","style.css"]])

    def test_scope_review_hands_integration_checks_forward_and_checkpoints_large_role(self):
        self.office.install_development_team = development_team.install  # Persist a pre-milestone team job.
        paths=[f"part{i}.py" for i in range(7)]
        batches=[]
        def model(data,schema,stop):
            if schema is wf.DEVELOPMENT_DESIGN:
                return {**reports("화면 구성"),"contract":"GET /data","uxPaths":["style.css"],"frontendPaths":["index.html"],"backendPaths":paths}
            if schema is wf.REVIEW:
                self.assertEqual(data["agent"],"개발 관제")
                self.assertEqual(data["workflow"]["author"],"codex")
                self.assertIn("index.html",data["files"])
                return dict(verdict="approve",feedback="SMTP는 통합 검증에서 확인")
            if data["taskId"]=="dev-backend":
                batch=data["ownedPaths"]
                batches.append(list(batch))
                self.assertTrue(set(paths[:data["fileBatch"]["completed"]])<=data["files"].keys())
                return {**reports("서버"),"files":[write(p,"VALUE = 1") for p in batch]}
            if data["taskId"]=="dev-frontend":
                return {**reports("서버와의 검증 대기"),"disposition":"changes","files":[write("index.html","<main>서비스</main>")]}
            return self.model(data,schema,stop)
        self.office.provider.fn=model
        run=self.send("development","로컬 메일 서비스")
        self.finished(run)
        job=self.office.jobs[run["job"]]
        self.assertEqual(batches,[paths[:4],paths[4:]])
        self.assertEqual(set(job["files"]),{"style.css","index.html",*paths})
        front=next(s for s in job["stages"] if s["id"]=="dev-frontend")
        self.assertEqual(front["revisions"],0)
        self.assertEqual([(h["phase"],h["profileId"]) for h in front["history"]],[("author","claude"),("reviewer","codex")])
        self.assertIn("통합 검증",front["scopeDecision"])
        self.assertGreater(front["runSeconds"],0)

    def test_stopped_integration_exports_and_retests_before_reviewing_only_remaining_defects(self):
        self.office.install_development_team = development_team.install  # Persist a pre-milestone team job.
        suites=[]
        reviews=[]
        def suite(root,kind,argv,stop):
            suites.append(kind)
            status,detail=[("fail","AssertionError"),("runner_error","테스트 의존성 누락 · httpx"),("pass","Ran 1 test")][len(suites)-1]
            return dict(path=kind,check="프로젝트 테스트",status=status,detail=detail)
        def model(data,schema,stop):
            if schema is wf.DEVELOPMENT_DESIGN:
                return {**reports("API 설계"),"contract":"main.py","uxPaths":[],"frontendPaths":[],"backendPaths":["main.py","test_main.py"]}
            if data["taskId"]=="dev-backend":
                return {**reports("구현"),"files":[write("main.py","VALUE = 1"),write("test_main.py","import unittest")]}
            if data["taskId"]=="code" and schema is wf.REVIEW:
                reviews.append(data["localChecks"][-1]["status"])
                return dict(verdict="approve",feedback="기획 요구가 충족됐으며 운영 확장은 보류합니다.")
            if data["taskId"]=="code" and schema is wf.IMPLEMENT:
                return {**reports("수정 완료, 운영 확장 제안"),"disposition":"changes","files":[write("main.py","VALUE = 2")]}
            return self.model(data,schema,stop)
        self.office.provider.fn=model
        with patch.object(specialists,"_contained_tests",side_effect=suite):
            run=self.send("development","로컬 목업")
            turn,=self.finished(run,("blocked",))
            self.assertTrue(turn["retryTests"] and turn["integrationDraft"])
            self.assertIn("httpx",turn["error"])
            path=Path(self.directory.name)/"draft.zip"
            self.bridge.request("export",dict(id=turn["id"],path=str(path)))
            with zipfile.ZipFile(path) as archive:self.assertEqual(archive.read("project/main.py"),b"VALUE = 2")
            self.bridge.request("control",dict(id=turn["id"],action="resume"))
            self.finished(run)
        self.assertEqual(reviews,["pass"])
        self.assertEqual(suites,["unittest"]*3)

    def test_timeout_reduces_scope_and_stops_on_one_file(self):
        self.office.install_development_team = development_team.install  # Persist a pre-milestone team job.
        paths=[f"part{i}.py" for i in range(7)]
        attempts=[]
        self.office.provider.observers=threading.local()
        def model(data,schema,stop):
            if schema is wf.DEVELOPMENT_DESIGN:
                return {**reports("서버 구성"),"contract":"GET /status","uxPaths":[],"frontendPaths":[],"backendPaths":paths}
            if data["taskId"]=="dev-backend":
                batch=data["ownedPaths"]
                attempts.append(batch)
                self.office.provider.observers.limits({"kind":"claude","label":"개발 계정"},
                    accounts.claude_windows({"five_hour":{"utilization":10*len(attempts),"resets_at":1795950000}}))
                if len(attempts) in (1,3,4):
                    raise ModelTimeout("응답 제한을 초과했습니다.")
                return {**reports("저장"),"files":[write(p,"VALUE = 1") for p in batch]}
            return self.model(data,schema,stop)
        self.office.provider.fn=model
        run=self.send("development","모듈 구현")
        turn,=self.finished(run,("blocked",))
        self.assertEqual(attempts,[paths[:4],paths[:2],paths[2:4],paths[2:3]])
        stage=next(s for s in self.office.jobs[turn["id"]]["stages"] if s["id"]=="dev-backend")
        self.assertEqual(stage["unreportedTimeouts"],3)
        self.assertEqual([q["remaining"] for q in stage["quotaChecks"]],[90,80,70,60])
        self.assertTrue(all(q["period"]=="5시간" and q["resets"]==1795950000 for q in stage["quotaChecks"]))
        self.assertEqual([e["path"] for e in stage["fileCheckpoint"]["edits"]],paths[:2])
        self.bridge.request("control",dict(id=turn["id"],action="resume"))
        self.finished(run)
        self.assertEqual(attempts[4:],[[p] for p in paths[2:]])

    def test_file_reader_finds_symbol_inside_a_long_line(self):
        body="x"*11000+"SYMBOL"+"z"*9000
        work=specialists.WorkingCopy({"source.js":body},[],threading.Event(),lambda *a:None)
        self.assertNotIn("SYMBOL",work.tool("read_work_file",{"path":"source.js"}))
        excerpt=work.tool("read_work_file",{"path":"source.js","find":"SYMBOL"})
        self.assertIn("SYMBOL",excerpt)
        self.assertLess(len(excerpt),6600)

    def test_claude_quota_hands_saved_batch_to_selected_gpt_and_survives_reopen(self):
        self.office.install_development_team = development_team.install  # Persist a pre-milestone team job.
        paths=[f"file{i}.py" for i in range(7)]
        gpt=self.office.save_profile(None,"codex","인계용 GPT",service="gpt")
        self.office.configure(dict(provider="codex",limit=3,taskAccounts={"development":{"codex":gpt}}))
        attempts=[]
        controllers=[]
        def model(data,schema,stop):
            if schema is wf.DEVELOPMENT_DESIGN:
                return {**reports("API 명세"),"contract":"GET /status","uxPaths":[],"frontendPaths":[],"backendPaths":paths}
            if data["taskId"]=="dev-backend":
                family=data["workflow"]["author"]
                if schema is wf.REVIEW:
                    controllers.append(family)
                    return dict(verdict="approve",feedback="통합 단계에서 확인")
                attempts.append((family,list(data["ownedPaths"])))
                if len(attempts)==2:
                    raise accounts.QuotaExhausted("claude","Claude 5시간 구독 한도 도달","claude")
                if family=="codex":
                    doc=data["developmentHandoff"]["content"]
                    self.assertIn("인계용 GPT",doc)
                    self.assertIn("GET /status",doc)
                    self.assertIn("file3.py",doc)
                    self.assertEqual(data["files"]["file3.py"],"VALUE = 1")
                    if len(attempts)==3:
                        raise accounts.QuotaExhausted("codex","GPT 구독 한도 도달",gpt)
                return {**reports("파일 작성 및 문법 검사"),"disposition":"changes" if family=="codex" else "pass",
                        "files":[write(p,"VALUE = 1") for p in data["ownedPaths"]]}
            return self.model(data,schema,stop)
        self.office.provider.fn=model
        run=self.send("development","서버 모듈 구현")
        turn,=self.finished(run,("blocked",))
        self.assertEqual(turn["handoffName"],"HANDOFF.md")
        saved=self.bridge.request("artifactData",dict(id=turn["id"],name="HANDOFF.md",preview=True))
        self.assertIn("남은 담당 파일 · file4.py",base64.b64decode(saved["data"]).decode())
        self.office.close()
        self.office=Office(self.directory.name,ScriptedProvider(model))
        self.addCleanup(self.office.close)
        self.bridge=Bridge(self.office)
        self.bridge.request("control",dict(id=turn["id"],action="resume"))
        self.finished(run)
        job=self.office.jobs[turn["id"]]
        self.assertEqual(attempts,[("claude",paths[:4]),("claude",paths[4:]),("codex",paths[4:]),("codex",paths[4:])])
        self.assertEqual(set(job["files"]),set(paths))
        self.assertEqual(job["quotaHandoffs"]["claude"]["to"],gpt)
        self.assertEqual(controllers,["codex"])
        self.assertEqual(next(s for s in job["stages"] if s["id"]=="dev-backend")["history"][-1]["profileId"],gpt)
        out=Path(self.directory.name)/"result.zip"
        self.bridge.request("export",dict(id=turn["id"],path=str(out)))
        with zipfile.ZipFile(out) as z:
            self.assertIn("개발 단계 완료",z.read("artifacts/HANDOFF.md").decode())

    def test_retry_one_stalled_role_while_its_sibling_is_working(self):
        self.office.install_development_team = development_team.install  # Persist a pre-milestone team job.
        started,release=threading.Event(),threading.Event()
        failures=[]
        def model(data,schema,stop):
            if schema is wf.DEVELOPMENT_DESIGN:
                return {**reports("공통 구조"),"contract":"GET /data","uxPaths":["style.css"],"frontendPaths":["index.html"],"backendPaths":["server.py"]}
            if data["taskId"]=="dev-backend":
                started.set();release.wait(6)
                return {**reports("서버"),"files":[write("server.py","VALUE = 1")]}
            if data["taskId"]=="dev-frontend":
                if not failures:
                    failures.append(True)
                    raise SubscriptionError("로그인 확인")
                return {**reports("화면"),"files":[write("index.html","<main>서비스</main>")]}
            return self.model(data,schema,stop)
        self.office.provider.fn=model
        with patch.object(self.office,"capacity",return_value=(3,"test")):
            run=self.send("development","로컬 서비스")
            try:
                self.assertTrue(started.wait(5))
                rows=wait_for(lambda: next((j["developmentTeam"] for j in self.office.snapshot()["jobs"] if j["id"]==run["job"] and any(r["retry"] for r in j["developmentTeam"])),None))
                self.assertEqual(len(rows),3)
                self.assertTrue(next(r for r in rows if r["id"]=="dev-backend")["clock"]["since"])
                self.bridge.request("control",dict(id=run["job"],stage="dev-frontend",action="retryRole"))
                wait_for(lambda:next(s for s in self.office.jobs[run["job"]]["stages"] if s["id"]=="dev-frontend")["state"]=="done")
            finally:
                release.set()
        self.finished(run)
        self.assertEqual(sum(d["taskId"]=="dev-backend" for _,d in self.office.provider.calls),1)

    def test_project_expert_follows_both_desks_and_respects_file_permissions(self):
        project = self.office.save_project(None,"운영 자료","",[],{"운영.md":"점검 내역"},
                                           file_access={"운영.md":["qa"]},expert_team="plan")["id"]
        pair = self.finished(self.send("ideas","작업 제안",project=project))
        for row in pair:
            self.assertEqual(self.office.jobs[row["id"]]["assignee"]["id"],"plan")
        with self.assertRaisesRegex(ValueError,"열람 권한"):
            self.send("question","운영.md 읽기",project=project)
        direct = self.finished(self.send("question","운영.md 읽기",project=project,assignee="qa"))[0]
        self.assertEqual(self.office.jobs[direct["id"]]["assignee"]["id"],"qa")
        auto = self.finished(self.send("question","다른 자료",project=project,assignee="@auto"))[0]
        self.assertIsNone(self.office.jobs[auto["id"]]["assignee"])

    def test_work_efforts_reach_provider_and_research_and_persist(self):
        current = dict(accounts.TASK_EFFORTS)
        self.assertEqual(self.office.settings["taskEfforts"],current)
        with patch.object(self.office.provider,"call",wraps=self.office.provider.call) as calls:
            first = self.send("ideas","새 기획")
            self.finished(first)
            self.assertEqual({c.args[2] for c in calls.call_args_list},{"xhigh"})
            built = self.send("development","버튼 구현")
            self.finished(built)
            self.assertEqual([c.args[2] for c in calls.call_args_list[-6:]],["high"]*5+["medium"])
            self.finished(self.send("development","코드 리뷰",built["thread"],flowAction="codeReview",target=built["job"]))
            self.assertEqual([c.args[2] for c in calls.call_args_list[-2:]],["high","high"])
            current.update(ideas="medium",web="high")
            self.bridge.request("configure",dict(provider="codex",limit=4,taskEfforts=current))
            self.assertEqual(self.office.jobs[first["job"]]["taskEfforts"]["ideas"],"xhigh")
            rows=[dict(id="W1",kind="web",url="https://example.org/idea",title="자료",text="자료 본문")]
            with patch.object(self.office.provider,"research",create=True,return_value=(rows,{})) as research:
                sourced = self.bridge.request("chatSend",dict(mode="ideas",command="자료 검색 후 아이디어 제안",searchMode="on",messageId="effort-search"))
                self.finished(sourced)
                self.assertEqual([c.args[2] for c in research.call_args_list],["high","high"])
                self.assertEqual([c.args[2] for c in calls.call_args_list[-2:]],["medium","medium"])
        reopened = Office(self.directory.name,start=False)
        try:
            self.assertEqual(reopened.settings["taskEfforts"],current)
        finally:
            reopened.close()
        claude = self.office.profile("claude")
        self.assertEqual(accounts.task_model(claude,claude["models"],"light","low"),("sonnet","low"))
        self.assertEqual(accounts.task_model(claude,claude["models"],"light","low",True),("haiku","auto"))

    def test_account_models_reach_drafts_web_development_and_code_review(self):
        claude = dict(ideas=dict(model="haiku",effort="auto"),web=dict(model="sonnet",effort="low"),
                      development=dict(model="sonnet",effort="high"),codeReview=dict(model="opus",effort="max"))
        catalog = accounts.catalog(self.office.profile("codex"))
        model, efforts = next(iter(catalog.items()))
        codex = dict(ideas=dict(model=model,effort=efforts[0]),web=dict(model=model,effort=efforts[-1]))
        self.bridge.request("configure",dict(provider="codex",limit=2,accountTasks=dict(codex=codex,claude=claude)))
        rows=[dict(id="W1",kind="web",url="https://example.org/test",title="자료",text="본문")]
        with patch.object(self.office.provider,"call",wraps=self.office.provider.call) as calls, \
             patch.object(self.office.provider,"research",create=True,return_value=(rows,{})) as research:
            first = self.bridge.request("chatSend",dict(mode="ideas",command="자료 검색 후 기획",searchMode="on",messageId="model-by-work"))
            self.finished(first)
            for action, work in ((calls,"ideas"),(research,"web")):
                got = {c.args[0]["kind"]:dict(model=c.args[1],effort=c.args[2]) for c in action.call_args_list}
                self.assertEqual(got,dict(codex=codex[work],claude=claude[work]))
            built = self.send("development","버튼 구현")
            self.finished(built)
            lead = [c for c in calls.call_args_list if c.args[4]["taskId"]=="code"]
            self.assertEqual(lead[-1].args[1:3],("claude-opus-5-5","medium"))
            self.finished(self.send("development","코드 리뷰",built["thread"],target=built["job"],flowAction="codeReview"))
            self.assertEqual(next(c.args[1:3] for c in calls.call_args_list[-2:] if c.args[0]["kind"]=="claude"),("opus","max"))
        self.office.configure(dict(provider="claude",limit=1,accountTasks={"claude":{"ideas":claude["development"]}}))
        self.assertEqual(self.office.jobs[first["job"]]["taskPreferences"]["claude"]["ideas"],claude["ideas"])
        with self.assertRaises(ValueError):
            self.office.configure(dict(provider="codex",limit=2,accountTasks={"claude":{"ideas":dict(model="haiku",effort="max")}}))
        reopened = Office(self.directory.name,start=False)
        try:
            self.assertEqual(reopened.settings["limit"],1)
            self.assertEqual(reopened.profile("claude")["taskPreferences"]["ideas"],claude["development"])
        finally:
            reopened.close()

    def test_task_account_routes_use_new_profiles_and_keep_dual_authors(self):
        second = self.office.save_profile(None,"claude","개발 구독")
        gpt = self.office.save_profile(None,"codex","기획 구독",service="gpt")
        routes = dict(ideas={"codex":gpt,"claude":second},web={"primary":second},
                      development={"primary":second},codeReview={"codex":gpt,"claude":second},
                      document={"primary":gpt,"codex":gpt,"claude":second})
        pref = dict(development=dict(model="opus",effort="high"),web=dict(model="haiku",effort="auto"))
        self.office.configure(dict(provider="codex",limit=4,taskAccounts=routes,accountTasks={second:pref}))
        result = [dict(id="W1",kind="web",url="https://example.org/test",title="자료",text="근거")]
        with patch.object(self.office.provider,"research",create=True,return_value=(result,{})) as research:
            first = self.bridge.request("chatSend",dict(mode="ideas",command="웹 검색 후 기획",searchMode="on",messageId="routed-search"))
            self.finished(first)
            self.assertEqual({c.args[0]["id"] for c in research.call_args_list},{second})
            self.assertEqual({c.args[1] for c in research.call_args_list},{"haiku"})
            self.assertEqual({j["profileId"] for j in self.office.chat_turns(first["thread"])},{gpt,second})
        dev=self.send("development","로컬 버튼 구현")
        self.finished(dev)
        self.assertEqual([s["history"][-1]["profileId"] for s in self.office.jobs[dev["job"]]["stages"]],[second,gpt,second,gpt,gpt,second])
        review=self.send("development","코드 리뷰",dev["thread"],flowAction="codeReview",target=dev["job"])
        self.finished(review)
        self.assertEqual({j["profileId"] for j in self.office.chat_turns(review["thread"]) if j["flow"]["action"]=="codeReview"},{gpt,second})
        for mode,override,want in (("document",None,gpt),("question",None,second),("development","claude","claude")):
            _,keys,_=chat_modes.plan(self.office,[],mode,False,"draft",None,override,"요청")
            self.assertEqual(keys,[want])
        with self.assertRaises(ValueError):
            self.office.configure(dict(provider="codex",limit=1,taskAccounts={"ideas":{"claude":gpt}}))
        self.assertEqual(self.office.settings["limit"],4)
        self.office.configure(dict(provider="codex",limit=3,taskAccounts={"development":{"primary":""}}))
        with self.office.lock:
            self.assertFalse(self.office.settings["taskAccounts"]["development"])
            self.assertEqual(self.office.jobs[dev["job"]]["taskAccounts"]["development"]["primary"],second)
        saved=Office(self.directory.name,start=False)
        try:
            self.assertEqual(saved.settings["taskAccounts"]["codeReview"],routes["codeReview"])
        finally:
            saved.close()

    def test_logout_targets_only_the_selected_cli_profile(self):
        gpt=self.office.save_profile(None,"codex","두 번째 GPT",service="gpt")
        self.office.health["codex"]={"state":"ready"}
        with patch.object(accounts,"binary",return_value="/mock/codex"), patch("office.desktop.subprocess.run") as cli:
            cli.return_value.returncode=0
            self.assertTrue(self.bridge.request("profileLogout",{"account":gpt}))
            self.assertEqual(cli.call_args.args[0],["/mock/codex","logout"])
            self.assertEqual(cli.call_args.kwargs["env"]["CODEX_HOME"],self.office.profile(gpt)["directory"])
            self.assertEqual(self.office.health[gpt]["state"],"signed-out")
            self.assertEqual(self.office.health["codex"]["state"],"ready")
        with patch.object(accounts,"login_binary",return_value="/mock/agy"):
            script=Path(self.bridge.request("profileLogin",{"account":"gemini"})).read_text()
            self.assertIn("/mock/agy acp --login",script)
            self.assertIn("-u GOOGLE_API_KEY",script)
            self.assertNotIn(" -p ",script)

    def test_provider_registration_login_and_legacy_alias(self):
        with patch.object(self.bridge,"refresh"):
            def add(service,kind):
                return self.bridge.request("profileSave",dict(service=service,kind=kind,label="업무용 "+service))
            gpt,local = add("gpt","codex"),add("ollama","ollama")
            manual = {service:add(service,service) for service in ("cursor","antigravity")}
        self.assertEqual(self.office.profile(gpt)["kind"],"codex")
        self.assertTrue(Path(self.office.profile(gpt)["directory"]).is_dir())
        self.assertNotIn("directory",self.office.profile(local))
        snap=self.office.snapshot()
        self.assertEqual([s["id"] for s in snap["accountServices"]],["codex","claude","gemini","cursor","ollama"])
        self.assertEqual({p["id"] for p in snap["loginProfiles"]},{manual["cursor"]})
        self.assertFalse(any(self.office.available_account(key) for key in manual.values()))
        with patch.object(accounts,"login_binary",side_effect=lambda kind:"/usr/bin/"+kind):
            with self.assertRaises(accounts.SubscriptionError):
                self.bridge.request("profileLogin",{"account":manual["antigravity"]})
            launcher=Path(self.bridge.request("profileLogin",{"account":manual["cursor"]}))
            self.assertIn("/usr/bin/cursor login",launcher.read_text())
            self.assertIn("CODEX_HOME=",Path(self.bridge.request("profileLogin",{"account":gpt})).read_text())
        with self.assertRaises(ValueError):
            self.office.save_profile(gpt,"codex","wrong group",service="codex")

    def test_joint_review_resumes_after_first_round_without_repeating_it(self):
        first = self.send("ideas","검토를 이어가는 기획")
        self.finished(first)
        interrupted = []
        def model(data,schema,stop):
            if data["taskId"] == "review-2-claude" and not interrupted:
                interrupted.append(True)
                raise SubscriptionError("연결 확인")
            return self.model(data,schema,stop)
        self.office.provider.fn = model
        review = self.send("ideas","제약 검토",first["thread"],flowAction="cross",target=first["job"])
        self.finished(review,("blocked",))
        self.bridge.request("control",dict(id=review["job"],action="resume"))
        self.assertEqual(len(self.finished(review)),1)
        tasks = [d["taskId"] for _,d in self.office.provider.calls[2:]]
        for sid in ("review-1-codex","review-1-claude","expert-answer"):
            self.assertEqual(tasks.count(sid),1)
        self.assertEqual(tasks.count("review-2-claude"),2)

    def test_material_disagreement_adds_one_exchange_and_preserves_final_positions(self):
        issue = dict(decision="첫 버전의 자세 인식", optionA="웹캠 사용",optionB="웹캠 보류",impact="카메라 동의와 인식 개발이 필요")
        for agreed in (True,False):
            with self.subTest(agreed=agreed):
                def model(data,schema,stop):
                    if "workflow" not in data:
                        return self.model(data, schema, stop)
                    sid, family = data["taskId"], data["workflow"]["author"]
                    if schema is wf.IDEA_REPLY:
                        # A single dissenter is enough to continue.
                        return {**reports(sid),"materialIssues":[issue] if family=="claude" else [],"positions":[]}
                    if schema is wf.IDEA_LAST_REPLY:
                        choice = "optionB" if agreed or family=="claude" else "optionA"
                        return {**reports(sid),"positions":[dict(issueId="D1",choice=choice,position=issue[choice])]}
                    if schema is wf.IDEA_RECOMMENDATION:
                        return {**reports("수업을 따라가는 첫 버전을 개발합니다."),
                                "recommendations":[dict(issueId="D1",recommendation="출시 때 웹캠 보류",assumption="초기 목표는 수업 참여율")]}
                    return self.model(data,schema,stop)
                self.office.provider.fn = model
                first = self.send("ideas","홈트레이닝 기획")
                self.finished(first)
                start = len(self.office.provider.calls)
                review = self.send("ideas","웹캠 범위 검토",first["thread"],flowAction="cross",target=first["job"])
                final, = self.finished(review)
                self.assertTrue(final["flow"]["extraExchange"])
                calls = [data for _,data in self.office.provider.calls[start:]]
                self.assertEqual(len(calls),9)
                for data in calls:
                    sid = data["taskId"]
                    if sid.startswith(("review-3","review-4")):
                        previous = 2 if sid.startswith("review-3") else 3
                        upstream = {r["taskId"] for r in data["handoffs"]}
                        self.assertTrue({f"review-{previous}-{f}" for f in ("claude","codex")} <= upstream)
                        self.assertEqual(data["reviewIssues"],[dict(issue,id="D1")])
                self.assertEqual(calls[-1]["taskId"],"expert-answer")
                self.assertEqual(calls[-1]["openIssueIds"],[] if agreed else ["D1"])
                self.assertEqual(calls[-1]["reviewDecisions"][0]["agreed"],agreed)
                if agreed:
                    self.assertNotIn("남은 이견",final["result"])
                else:
                    for term in ("남은 이견","Codex 의견 · 웹캠 사용","Claude 의견 · 웹캠 보류","출시 때 웹캠 보류","초기 목표는 수업 참여율"):
                        self.assertIn(term,final["result"])
                    self.finished(self.send("development","이대로 개발",first["thread"],target=final["id"]))
                    self.assertEqual(self.office.provider.calls[-6][1]["priorResult"],final["result"])

    def test_extra_exchange_resumes_from_stored_stage_after_reopen(self):
        issue = dict(decision="접속 방식",optionA="온라인",optionB="오프라인",impact="현장 연결 조건이 다름")
        def model(data,schema,stop):
            if schema is wf.IDEA_CRITIQUE:
                return {**reports("쟁점 제기"),"materialIssues":[issue]}
            if schema is wf.IDEA_REPLY:
                choice = "optionA" if data["workflow"]["author"]=="codex" else "optionB"
                return {**reports("초안 검토 답변"),"materialIssues":[],"positions":[dict(issueId="D1",choice=choice,position=issue[choice])]}
            if data["taskId"] == "review-4-claude":
                raise SubscriptionError("연결 중단")
            if schema is wf.IDEA_LAST_REPLY:
                return {**reports("연결 조건 확인"),"positions":[dict(issueId="D1",choice="optionB",position="오프라인")]}
            return self.model(data,schema,stop)
        self.office.provider.fn = model
        first = self.send("ideas","현장 도구 기획")
        self.finished(first)
        review = self.send("ideas","연결 조건 검토",first["thread"],flowAction="cross",target=first["job"])
        self.finished(review,("blocked",))
        self.office.close()
        def restored(data,schema,stop):
            if schema is wf.IDEA_LAST_REPLY:
                return {**reports("연결 검토"),"positions":[dict(issueId="D1",choice="optionB",position="오프라인")]}
            return self.model(data,schema,stop)
        self.office = Office(self.directory.name,ScriptedProvider(restored))
        self.bridge = Bridge(self.office)
        self.bridge.request("control",dict(id=review["job"],action="resume"))
        self.finished(review)
        calls = [d["taskId"] for _,d in self.office.provider.calls]
        self.assertTrue(set(calls) <= {"review-4-codex","review-4-claude","expert-answer"})
        self.assertEqual(calls.count("expert-answer"),1)
        self.assertEqual(len(self.office.jobs[review["job"]]["stages"]),9)

    def test_critique_withdrawn_in_both_replies_skips_extra_exchange(self):
        issue = dict(decision="MVP 자세 인식",optionA="웹캠 사용",optionB="웹캠 보류",impact="개발 기간이 늘어난다")
        def model(data,schema,stop):
            if schema is wf.IDEA_CRITIQUE:
                return {**reports("자세 인식에 이의"),"materialIssues":[issue]}
            if schema is wf.IDEA_REPLY:
                self.assertEqual(data["reviewIssues"],[dict(issue,id="D1")])
                return {**reports("보류에 동의"),"materialIssues":[],"positions":[dict(issueId="D1",choice="optionB",position="웹캠 보류")]}
            return self.model(data,schema,stop)
        self.office.provider.fn = model
        first = self.send("ideas","홈트레이닝 MVP")
        self.finished(first)
        review = self.send("ideas","출시 범위",first["thread"],flowAction="cross",target=first["job"])
        final, = self.finished(review)
        self.assertFalse(final["flow"]["extraExchange"])
        self.assertEqual(len(self.office.provider.calls),7)
        self.assertEqual(self.office.provider.calls[-1][1]["reviewDecisions"][0]["agreed"],True)

    def test_reusable_role_edits_follow_both_models_across_rooms(self):
        target = self.bridge.request("workRoleSave",dict(name="지표 검토자",description="분모를 명시한다."))["target"]
        def spec():
            return next(r for r in self.office.snapshot()["workRoles"] if r["target"]==target)
        skill = self.bridge.request("writeSkill",dict(name="집계 기준",description="지표 확인",instructions="지표마다 기준일을 기록한다.",group="auto"))
        role = spec()
        self.bridge.request("roleSkills",dict(target=target,skills=[skill["id"]],previous=[],defaults=[],previousDefaults=role["defaults"]))
        project = self.bridge.request("projectSave",dict(name="BI",defaultRole=target))["id"]
        first = self.send("ideas","계획 작성",project=project)
        original = self.finished(first)
        self.assertEqual(len(self.office.provider.calls),2)
        payloads = [data for _,data in self.office.provider.calls]
        self.assertEqual(payloads[0]["workRole"],payloads[1]["workRole"])
        self.assertEqual(payloads[0]["recommendedSkills"],payloads[1]["recommendedSkills"])
        self.assertTrue(any("기준일" in s["instructions"] for s in payloads[0]["recommendedSkills"]))
        prior = dict(name=role["name"],description=role["description"])
        self.bridge.request("workRoleSave",dict(target=target,name=role["name"],description="단위와 집계 수준을 기록한다.",previous=prior))
        with self.assertRaisesRegex(ValueError,"변경"):
            self.bridge.request("workRoleSave",dict(target=target,name="이전 내용",description="이전 내용",previous=prior))
        review = self.send("ideas","같은 기준으로 검토",first["thread"],flowAction="cross",target=original[0]["id"],workRole="practice:bi")
        self.finished(review)
        self.assertEqual([d["workRole"]["name"] for _,d in self.office.provider.calls[-2:]],["BI 컨설턴트"]*2)
        more = self.send("document","보고서 작성",first["thread"],compare=True)
        self.finished(more)
        for _,d in self.office.provider.calls[-2:]:
            self.assertIn("집계 수준",d["workRole"]["description"])
            self.assertTrue(any("기준일" in s["instructions"] for s in d["recommendedSkills"]))
        self.assertEqual(len(self.office.provider.calls),9)
        self.assertEqual(self.office.jobs[first["job"]]["workRole"]["description"],prior["description"])
        self.assertEqual(self.office.project_settings(project)["defaultRole"],target)
        reopened=Office(self.directory.name,start=False)
        try:
            restored=next(r for r in reopened.snapshot()["workRoles"] if r["target"]==target)
            self.assertEqual(restored["skills"],[skill["id"]])
            self.assertIn("집계 수준",restored["description"])
            self.assertEqual(reopened.project_settings(project)["defaultRole"],target)
        finally:
            reopened.close()

    def test_staff_role_and_existing_project_keep_material_scope(self):
        project=self.office.save_project(None,"자료","",[],{"참고.md":"한정 자료"},
                                         file_access={"참고.md":["qa"]},expert_team="plan")["id"]
        with self.assertRaisesRegex(ValueError,"열람 권한"):
            self.send("ideas","참고.md 검토",project=project,workRole="role:plan:reviewer")
        pair=self.finished(self.send("ideas","참고.md 검토",project=project,workRole="role:qa:reviewer"))
        self.assertEqual({self.office.jobs[r["id"]]["workRole"]["target"] for r in pair},{"role:qa:reviewer"})
        result=self.finished(self.send("ideas","다른 기획 작성",project=project))
        self.assertEqual(self.office.jobs[result[0]["id"]]["workRole"]["target"],"role:plan:author")

    def test_document_pair_returns_independent_files_and_revises_from_both_manuscripts(self):
        first = self.send("document","발표 스크립트 작성",compare=True)
        rows = self.finished(first)
        self.assertTrue(all(r["artifacts"][0]["kind"]=="docx" for r in rows))
        files = [self.office.jobs[r["id"]]["artifacts"][0] for r in rows]
        desks = {j["id"]:j["desk"] for j in self.office.snapshot()["jobs"]}
        for row,file in zip(rows,files):
            self.assertEqual(desks[row["id"]]["files"],[file["name"]])
            self.assertEqual(desks[row["id"]]["family"],row["family"])
        self.assertNotEqual(files[0]["data"],files[1]["data"])
        improved = self.send("document","구성 개선", first["thread"],flowAction="cross",target=first["job"])
        revised = self.finished(improved)
        self.assertEqual(len(revised),2)
        raw = self.office.provider.calls[-1][1]["conversation"]
        self.assertTrue(all(r["provider"]+" 원고" in r["artifacts"][0]["content"] for r in raw))
        merged=self.send("document","두 안 통합",first["thread"],flowAction="merge",target=revised[0]["id"])
        self.assertEqual(len(self.finished(merged)),1)
        self.assertEqual(len(self.office.jobs),5)
        self.assertEqual(chat_modes.document_formats("5장 발표자료","auto"),["pptx"])
        self.assertEqual(chat_modes.document_formats("자료 정리","pdf"),["pdf"])
        self.assertEqual(chat_modes.document_formats("PDF 보고서","auto"),["pdf"])
        self.assertEqual(chat_modes.document_formats("PPT를 참고해 발표 스크립트 작성","auto"),["docx"])
        self.assertEqual(chat_modes.document_formats("발표자료와 발표 스크립트를 작성해 주세요","auto"),["pptx","docx"])

    def test_real_file_formats_single_choice_and_review_sources(self):
        for kind, paired in (("pptx",True),("html",True),("pdf",False)):
            with self.subTest(kind=kind):
                request = "실적 발표 1장" if kind=="pptx" else "실적 정리"
                sent = self.send("document",request,compare=paired,artifactFormat=kind)
                rows = self.finished(sent)
                self.assertEqual(len(rows),2 if paired else 1)
                for row in rows:
                    part=self.office.jobs[row["id"]]["artifacts"][0]
                    data=base64.b64decode(part["data"])
                    if kind=="pptx":
                        with zipfile.ZipFile(io.BytesIO(data)) as deck:
                            self.assertIn("ppt/slides/slide1.xml",deck.namelist())
                    elif kind=="pdf":
                        self.assertTrue(data.startswith(b"%PDF"))
                    else:
                        self.assertIn(row["family"],data.decode())
                if paired:
                    reviewed=self.send("document","수치와 근거",sent["thread"],flowAction="cross",target=sent["job"])
                    self.finished(reviewed)
                    payload=self.office.provider.calls[-1][1]
                    self.assertEqual(payload["command"],request)
                    self.assertEqual(payload["reviewFocus"],"수치와 근거")
                    self.assertEqual([r["artifacts"][0]["name"] for r in payload["conversation"]],["보고서."+kind]*2)

    def test_peer_citations_are_bound_to_the_correct_web_page(self):
        source=self.send("ideas","분석 아이디어")
        rows=self.finished(source)
        with self.office.lock:
            for j in rows:
                origin=self.office.jobs[j["id"]]
                origin["evidence"]["web"]=[dict(id="W1",kind="web",url="https://example.org/"+j["family"],text=j["family"],title="실적")]
        reviewed=self.send("ideas","출처 검토",source["thread"],flowAction="cross",target=source["job"])
        self.finished(reviewed)
        payload=self.office.provider.calls[-1][1]
        self.assertEqual([r["citationIdsForThisTask"]["W1"] for r in payload["conversation"]],["W1","W2"])
        self.assertEqual([r["url"] for r in payload["evidence"]],["https://example.org/codex","https://example.org/claude"])

    def test_empty_build_requires_source_and_legacy_retry_uses_the_selected_proposal(self):
        first = self.send("ideas","수선 사진 접수 기획")
        self.finished(first)
        merged = self.send("ideas","두 안을 합쳐 주세요",first["thread"],flowAction="merge",target=first["job"])
        selection = self.finished(merged)[0]
        def empty_reply(data, schema, stop):
            if schema is wf.DEVELOPMENT_GUIDE:
                return self.model(data,schema,stop)
            if schema is recovery.FIRST_IMPLEMENTATION:
                return {**reports(),"firstFile":dict(path="main.py",content=" "),"additionalFiles":[]}
            self.assertIs(schema,wf.IMPLEMENT)
            return {**reports("기존 파일이 필요합니다."), "files":[]}
        self.office.provider.fn = empty_reply
        with patch.object(self.office,"install_development_team"):
            built = self.send("development","이 안으로 구현해 주세요.",first["thread"],target=selection["id"])
        self.finished(built,("blocked",))
        job = self.office.jobs[built["job"]]
        stage = next(s for s in job["stages"] if s["id"]=="code")
        self.assertIsNone(stage["check"])
        self.assertEqual(stage["recovery"]["issue"],recovery.EMPTY_IMPLEMENTATION)
        with self.office.lock:
            # Reopen the record exactly as it was routed before 2.2.2.
            job["mode"] = "change"
            stage.update(brief=specialists.EDIT_BRIEF,feedback=recovery.LEGACY_MISSING_SOURCE,
                         recovery=dict(status="ready",issue=recovery.LEGACY_MISSING_SOURCE,alternative="명세 확인만 수행"))
            self.office.save(job)
        self.office.close()
        self.office = Office(self.directory.name,ScriptedProvider(self.model))
        self.bridge = Bridge(self.office)
        self.bridge.request("control",dict(id=built["job"],action="resume"))
        self.finished(built)
        calls = self.office.provider.calls
        self.assertEqual([d["taskId"] for _,d in calls],["dev-design","dev-backend"])
        payload = calls[-1][1]
        self.assertEqual(payload["implementationBasis"]["proposalExcerpt"],selection["result"])
        self.assertEqual(payload["implementationBasis"]["request"],"수선 사진 접수 기획")
        self.assertNotIn("명세 확인만",str(payload))
        self.assertEqual(payload["ownedPaths"],["main.py"])
        self.assertEqual(self.office.jobs[built["job"]]["files"],{"main.py":"print('ok')\n"})

    def test_pause_one_running_model_and_resume_without_repeating_peer(self):
        entered = threading.Event()
        def respond(data, schema, stop):
            if data["workflow"]["author"] == "claude" and not entered.is_set():
                entered.set()
                stop.wait(5)
                return reports("일시정지 이전 응답")
            return self.model(data, schema, stop)

        self.office.provider.fn = respond
        with patch.object(self.office, "capacity", return_value=(4,"test")):
            first = self.send("ideas","두 기획 비교")
            self.assertTrue(entered.wait(4))
            claude = next(j for j in self.office.conversation(first["thread"])["turns"] if j["family"]=="claude")
            self.bridge.request("control",dict(id=claude["id"],action="pause"))
            pair = self.finished(first,("done","paused"))
            self.assertEqual([r["status"] for r in pair],["done","paused"])
            self.bridge.request("control",dict(id=claude["id"],action="resume"))
            completed = self.finished(first)
        self.assertEqual(completed[0]["result"],pair[0]["result"])
        self.assertEqual(completed[1]["result"],"claude draft 결과")
        calls = [data["workflow"]["author"] for _,data in self.office.provider.calls]
        self.assertEqual((calls.count("codex"),calls.count("claude")),(1,2))

    def test_partial_completion_retry_and_reopen_with_exact_long_context(self):
        self.fail_family="codex"
        request="글"*12500
        first=self.send("ideas",request)
        rows=self.finished(first,("done","blocked"))
        self.assertEqual([r["status"] for r in rows],["blocked","done"])
        with self.assertRaises(ValueError):
            self.send("ideas","검토",first["thread"],flowAction="cross",target=rows[1]["id"])
        self.fail_family=None
        self.office.control(rows[0]["id"],"resume")
        self.finished(first)
        self.assertEqual([d["workflow"]["author"] for _,d in self.office.provider.calls].count("claude"),1)
        self.office.select_answer(first["thread"],rows[0]["id"],"채택")
        self.office.close()
        self.office=Office(self.directory.name,ScriptedProvider(self.model))
        self.bridge=Bridge(self.office)
        subsequent=self.send("question","앞선 결정을 정리",first["thread"])
        self.finished(subsequent)
        data=self.office.provider.calls[-1][1]
        self.assertEqual(data["conversation"][0]["user"],request)
        self.assertEqual(data["workflow"]["adopted"]["note"],"채택")
        with self.assertRaises(ValueError):
            self.send("ideas","다른 방",target=rows[0]["id"])

    def test_large_original_available_in_pages_to_both_providers(self):
        for family in ("codex","claude"):
            row=dict(job="a",number=1,provider=family,user="요구",assistant="자료"*35000+"마지막")
            data=dict(conversation=[row])
            tools,_=chat_modes.prepare_references(data,None,None,family)
            pages=tools.fork(threading.Event())
            size=data["conversation"][0]["characters"]
            result="".join(pages.call("read_chat_record",dict(job="a",offset=i))["text"] for i in range(0,size,12000))
            self.assertEqual(json.loads(result),row)
            with self.assertRaises(ValueError):
                pages.call("read_chat_record",dict(job="other",offset=0))

    def test_single_person_office_keeps_both_model_assignments(self):
        from test_organization import enable
        enable(self.office,autonomy="manual")
        roster=self.office.org.action("orgEdit",{})["draft"]
        head=next(m for m in roster["members"] if m["function"]=="hq")
        head["account"]="codex"
        self.office.org.action("orgApprove",dict(token=roster["token"],members=[head]))
        self.barrier=threading.Barrier(2)
        with patch.object(self.office,"capacity",return_value=(2,"test")):
            sent=self.send("ideas","두 설계안을 준비해 주세요")
            rows=self.finished(sent)
        self.assertEqual([r["family"] for r in rows],["codex","claude"])
        self.assertTrue(all(self.office.jobs[r["id"]]["stages"][0]["authorMember"]==head["id"] for r in rows))
        self.assertEqual([d["workRole"]["name"] for _,d in self.office.provider.calls[-2:]],[head["name"]]*2)
