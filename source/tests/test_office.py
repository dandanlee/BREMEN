import copy
import io
import json
import sqlite3
import tempfile
import threading
import time
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from office import workflow as wf
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.files import check_tree, export_zip, import_sources, merge_edits, run_checks
from office.provider import AgentError, parse_cli


def work(group, brief, paths=(), tier="standard", deps=(), title="", specialty=""):
    return dict(group=group, brief=brief, tier=tier, paths=list(paths), dependsOn=list(deps), title=title, specialty=specialty)


def route(mode="answer", items=(), tier=None):
    tier = tier or ("light" if mode == "answer" else "standard")
    return dict(mode=mode, tier=tier, answerStyle="direct", rationale="업무 범위에 따른 배정", scopeDecision="", answer="검토된 답변", work=list(items))


def reports(summary="완료", disposition="pass"):
    return dict(summary=summary, report=summary, disposition=disposition)


def write(path, text):
    return dict(path=path, operation="write", content=text)


class ScriptedProvider:
    def __init__(self, fn):
        self.fn, self.calls = fn, []
        self.mutex = threading.Lock()
        self.inflight, self.peak = 0, 0

    def call(self, provider, model, effort, instructions, data, schema, stop):
        with self.mutex:
            self.calls.append((model, copy.deepcopy(data)))
            self.inflight += 1
            self.peak = max(self.peak, self.inflight)
        try:
            out = self.fn(data, schema, stop)
            return out, {"input": 13, "output": 5}
        finally:
            with self.mutex:
                self.inflight -= 1


def approve():
    return {"verdict": "approve", "feedback": "요구사항과 초안을 대조했습니다."}


def wait_for(fn, timeout=8):
    stop = time.monotonic() + timeout
    while time.monotonic() < stop:
        out = fn()
        if out:
            return out
        time.sleep(.015)
    raise AssertionError("timed out waiting for workflow")


class WorkflowTests(unittest.TestCase):
    def make(self, callback, active=True):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        provider = ScriptedProvider(callback)
        office = Office(temp.name, provider, start=active)
        self.addCleanup(office.close)
        return office, provider

    def test_quick_question_completes_in_one_hq_call(self):
        def model(d, schema, stop):
            return route(tier="advanced") if schema is wf.ROUTE else approve()
        o, p = self.make(model)
        job = o.submit("SMTP를 한 줄로 설명해 주세요")
        wait_for(lambda: o.detail(job)["status"] == "done")
        d = o.detail(job)
        self.assertEqual(d["tier"], "light")
        self.assertEqual(d["result"], "검토된 답변")
        self.assertEqual([v[1]["agent"] for v in p.calls], ["업무 총괄"])
        self.assertEqual(set(v[0] for v in p.calls), {"gpt-6-luna"})
        self.assertEqual(d["usage"], {"input": 13, "output": 5})
        self.assertEqual(o.snapshot()["groupOrder"], ["hq","plan","feas","design","code","review","qa","guard"])

    def test_complex_question_uses_assigned_expert_model_and_returns_the_approved_answer(self):
        def model(d, schema, stop):
            if schema is wf.ROUTE:
                return route("answer", [work("review", "동시성 제어 조건을 비교합니다.")], "advanced")
            if schema is wf.REVIEW:
                return approve()
            return reports("전문 검토 결과를 반영한 비교")

        o,p = self.make(model)
        job = o.submit("분산 시스템에서 두 가지 동시성 제어 방식을 비교해 주세요.")
        wait_for(lambda: o.detail(job)["status"] == "done")
        self.assertEqual([m for m,_ in p.calls], ["gpt-6-luna", "gpt-6.2-astra"])
        self.assertEqual([v["agent"] for _,v in p.calls], ["업무 총괄", "코드 리뷰어"])
        self.assertEqual(o.detail(job)["result"], "전문 검토 결과를 반영한 비교")

    def test_idea_route_sends_planner_then_feasibility_and_delivers_report(self):
        prompt = "3D 맵에서 자리로 이동하고 줌바 강사를 1·3인칭으로 따라 하는 게임을 기획해볼래?"
        concept = "수업 전에 자리를 고르고 박자에 맞춰 강사를 따라갑니다."
        def model(data, schema, stop):
            if schema is wf.ROUTE:
                return route("plan", [work("plan", "게임의 첫 수업 설계", specialty="게임 기획자")])
            if schema is wf.REVIEW:
                if data["taskId"] == "dispatch":
                    self.assertEqual([a["id"] for a in data["nextAssignments"]], ["plan","feasibility"])
                return approve()
            if data["taskId"] == "feasibility":
                self.assertEqual(data["handoffs"][0]["report"],concept)
                return reports("수업 배치 시범 검증")
            self.assertEqual((data["specialty"],schema), ("게임 기획자",wf.REPORT))
            return reports(concept)
        office, _ = self.make(model)
        job = office.submit(prompt,search_mode="off")
        wait_for(lambda: office.detail(job)["status"] in ("done","failed","blocked"))
        self.assertIn(concept,office.detail(job)["result"])

    def test_unresolved_plan_route_asks_owner_before_starting_planner(self):
        def model(data,schema,stop):
            if schema is wf.ROUTE:
                return route("plan",[work("design","수업 화면 구상")])
            if schema is wf.REVIEW:
                return {"verdict":"revise","feedback":"담당 역할 재검토"} if data["taskId"]=="dispatch" else approve()
            return reports("수업 화면 아이디어")
        office,_ = self.make(model)
        job = office.submit("수업 화면 기획 및 독립 검토",search_mode="off")
        wait_for(lambda:office.detail(job)["status"]=="awaiting")
        stage = office.detail(job)["stages"][0]
        self.assertEqual(stage["approval"]["kind"],"assignmentReview")
        office.control(job,"approve",stage_id=stage["id"],approval_id=stage["approval"]["id"])
        wait_for(lambda:office.detail(job)["status"]=="done")
        self.assertIn("수업 화면 아이디어",office.detail(job)["result"])

    def test_invalid_graph_cannot_be_approved_and_retry_continues(self):
        invalid = route("plan",[work("plan","기획",deps=[7])])
        valid = route("plan",[work("plan","기획")])
        def model(data,schema,stop):
            if schema is wf.ROUTE:
                return valid if data["updates"] else invalid
            return approve() if schema is wf.REVIEW else reports("완료된 기획안")
        office,_ = self.make(model)
        job = office.submit("새 서비스 기획",search_mode="off")
        wait_for(lambda:office.detail(job)["status"]=="awaiting")
        head = office.detail(job)["stages"][0]
        self.assertEqual(head["approval"]["kind"],"retryAssignment")
        self.assertEqual(len(office.detail(job)["stages"]),1)
        office.control(job,"requestChanges","단독 기획 후 타당성을 검토",head["id"],head["approval"]["id"])
        wait_for(lambda:office.detail(job)["status"]=="done")
        self.assertIn("완료된 기획안",office.detail(job)["result"])

    def test_reviewed_assignment_is_the_one_committed_after_reopening(self):
        office,_ = self.make(lambda *args: None,active=False)
        job = office.jobs[office.submit("교차 검토 후 기획",search_mode="off")]
        head = job["stages"][0]
        proposal = route("plan",[work("plan","기획안")])
        office.accept(job,head,proposal,{"phase":"author","agent":"본사","model":"test"})
        data,_ = office.context(job,head)
        self.assertNotIn("work",data["draft"])
        expected = [a["id"] for a in data["nextAssignments"]]
        self.assertEqual(expected,["plan","feasibility"])
        office.save(job)
        reopened = Office(office.directory,ScriptedProvider(lambda *args: None),start=False)
        self.addCleanup(reopened.close)
        saved = reopened.jobs[job["id"]]
        with patch.object(reopened,"compile_assignment",side_effect=AssertionError("배정 중복 생성")):
            reopened.commit_stage(saved,saved["stages"][0],"승인",{"agent":"검토자","model":"test"})
        self.assertEqual([s["id"] for s in saved["stages"][1:]],expected)

    def test_plan_respects_separate_specialties_and_dependencies(self):
        items = [work("plan","수업 아이디어"), work("design","관찰 시점"), work("feas","입력 방식 평가",deps=[1,2])]
        _,_,tasks = wf.build_stages(route("plan",items),"아이디어와 입력 방식 타당성 평가")
        self.assertEqual([s["group"] for s in tasks],["plan","design","feas"])
        self.assertEqual(tasks[2]["deps"],[tasks[0]["id"],tasks[1]["id"]])
        self.assertTrue(all(wf.schema_for(s) is wf.REPORT for s in tasks))

    def test_build_parallel_handoffs_rejected_plan_and_actual_qa_rework(self):
        overlapping = threading.Barrier(2)
        counts = {"feas": 0, "peer": 0}
        def model(d, schema, stop):
            if schema is wf.ROUTE:
                return route("build", [work("design", "화면 설계"), work("code", "설정 작성", ["config.json"]),
                                       work("code", "정적 화면", ["index.html"])])
            if schema is wf.REVIEW:
                if d["department"] == "디자인" and counts["peer"] == 0:
                    counts["peer"] += 1
                    return {"verdict": "revise", "feedback": "빈 상태도 설계해 주세요."}
                return approve()
            if d["department"] == "타당성 검토":
                counts["feas"] += 1
                return reports("비용을 명시해 주세요.", "changes") if counts["feas"] == 1 else reports()
            if schema is wf.IMPLEMENT:
                if d["taskId"].startswith("repair-"):
                    self.assertEqual(d["ownedPaths"], ["config.json"])
                    self.assertIn("config.json", d["assigned"])
                    return {**reports("설정 구문 수정"), "files": [write("config.json", '{"ok":true}')]}
                overlapping.wait(4)
                name = d["ownedPaths"][0]
                return {**reports("구현"), "files": [write(name, "{" if name == "config.json" else "<main>OK</main>")]}
            if schema is wf.GATE_REPORT:
                return {**reports(), "affectedPaths": []}
            return reports()
        o, p = self.make(model)
        job = o.submit("모니터링 페이지와 설정 파일을 구현해 주세요.")
        wait_for(lambda: o.detail(job)["status"] in ("done", "failed", "blocked"))
        d = o.detail(job)
        self.assertEqual(d["status"], "done", d["error"])
        self.assertEqual((d["rounds"],d["planRounds"]), (1,1))
        self.assertGreaterEqual(p.peak, 2)
        self.assertEqual({s["group"] for s in d["stages"]}, set(wf.DEPARTMENTS))
        self.assertTrue(all(len({v["agent"] for v in s["history"]}) >= 2 for s in d["stages"] if s["id"] != "dispatch"))
        self.assertEqual(d["stages"][0]["validation"],"local")
        design_returns = [a for _, a in p.calls if a["department"] == "디자인" and a.get("previousDraft")]
        self.assertIn("빈 상태", design_returns[0]["feedback"])
        with o.lock:
            self.assertEqual(json.loads(o.jobs[job]["files"]["config.json"]), {"ok":True})
        self.assertEqual(next(s for s in d["stages"] if s["id"]=="qa")["check"][0]["status"], "pass")
        qa_runs = [a for _,a in p.calls if "localChecks" in a and a["role"]=="author"]
        self.assertEqual(len(qa_runs), 2)

    def test_limit_pause_and_late_completion_is_fenced(self):
        holding = threading.Event()
        def model(d, schema, stop):
            if schema is wf.ROUTE:
                holding.set()
                if d["command"] == "첫 명령" and not d["updates"]:
                    stop.wait(2)
                return route()
            return approve()
        o, p = self.make(model)
        o.configure({**o.settings, "limit":1})
        first = o.submit("첫 명령")
        self.assertTrue(holding.wait(2))
        second = o.submit("둘째 명령")
        o.control(first, "pause")
        wait_for(lambda:o.detail(second)["status"]=="done")
        self.assertEqual(o.detail(first)["status"],"paused")
        self.assertIsNone(o.detail(first)["route"])
        o.control(first,"resume","계속 진행")
        wait_for(lambda:o.detail(first)["status"]=="done")
        self.assertEqual(p.peak,1)

    def test_model_error_resume_and_persisted_approved_stage(self):
        count = []
        def model(d,schema,stop):
            if schema is wf.ROUTE:
                return route()
            if not count:
                count.append(1)
                raise AgentError("연결 실패")
            return approve()
        o,p = self.make(model)
        job=o.submit("지속성 검사",worker="team")
        wait_for(lambda:o.detail(job)["status"]=="failed")
        o.control(job,"resume")
        wait_for(lambda:o.detail(job)["status"]=="done")
        self.assertEqual([d["role"] for _,d in p.calls],["author","reviewer","reviewer"])
        with o.lock:
            path=o.db.execute("pragma database_list").fetchone()[2]
        with closing(sqlite3.connect(path)) as db:
            stored=json.loads(db.execute("select body from jobs where id=?",(job,)).fetchone()[0])
        self.assertEqual(stored["result"],"검토된 답변")

    def test_startup_marks_interrupted_calls_as_paused(self):
        with tempfile.TemporaryDirectory() as tmp:
            o=Office(tmp,start=False)
            job=o.submit("중단된 검토")
            j=o.jobs[job];j["status"]="running"
            s=j["stages"][0];s.update(state="running",phase="reviewer",draft=route(),active={"token":"abandoned"})
            o.save(j);o.db.close()
            again=Office(tmp,start=False)
            try:
                self.assertEqual(again.detail(job)["status"],"paused")
                self.assertEqual(again.detail(job)["stages"][0]["phase"],"reviewer")
                self.assertIsNone(again.jobs[job]["stages"][0]["active"])
            finally: again.close()

    def test_old_schedule_is_disabled_without_erasing_its_evidence(self):
        o,_=self.make(lambda *args:self.fail("Unexpected request"))
        o.watches["old"]=dict(enabled=True,next=0,hours=24,urls=[],notes="saved",digests={"link":"hash"})
        o.save(meta="watches")
        from office.work_preferences import retire
        retire(o)
        retire(o)
        self.assertFalse(o.watches["old"]["enabled"])
        self.assertEqual(o.watches["old"]["digests"],{"link":"hash"})
        self.assertEqual(o.jobs,{})

    def test_conflicting_code_partitions_merge_into_one_assignment(self):
        r=route("build",[work("code","하나",["main.py"]),work("code","둘",["MAIN.py"])])
        _,_,stages=wf.build_stages(r,"만들어 주세요")
        impl=[s for s in stages if s["group"]=="code"]
        self.assertEqual(len(impl),1);self.assertIn("둘",impl[0]["brief"])

    def test_chat_remembers_user_and_assistant_turns_and_isolates_new_conversations(self):
        def model(d,schema,stop):
            if schema is wf.REVIEW:
                return approve()
            answer=route()
            answer["answer"]="확인했습니다." if not d["conversation"] else "이전 요청: "+d["conversation"][0]["user"]
            return answer
        o,p=self.make(model)
        first=o.send_chat("프로젝트 이름은 은하입니다.",{"brief.md":"입력 자료"},message_id="message-0001")
        wait_for(lambda:o.detail(first["job"])["status"]=="done")
        second=o.send_chat("프로젝트 이름을 알려주세요.",thread=first["thread"],message_id="message-0002")
        wait_for(lambda:o.detail(second["job"])["status"]=="done")
        third=o.send_chat("첫 요청을 다시 알려주세요.",thread=first["thread"],message_id="message-0003")
        wait_for(lambda:o.detail(third["job"])["status"]=="done")
        history=[d["conversation"] for _,d in p.calls if d["command"]=="첫 요청을 다시 알려주세요."][0]
        self.assertEqual([t["user"] for t in history],["프로젝트 이름은 은하입니다.","프로젝트 이름을 알려주세요."])
        self.assertEqual(history[0]["assistant"],"확인했습니다.")
        turns=o.conversation(first["thread"])["turns"]
        self.assertEqual(len(turns),3)
        self.assertEqual([t["attached"] for t in turns],[["brief.md"],[],[]])
        self.assertEqual(o.jobs[second["job"]]["files"],{"brief.md":"입력 자료"})
        fresh=o.send_chat("독립 대화",message_id="message-0004")
        wait_for(lambda:o.detail(fresh["job"])["status"]=="done")
        self.assertEqual(o.jobs[fresh["job"]]["files"],{})
        self.assertEqual([d["conversation"] for _,d in p.calls if d["command"]=="독립 대화"][0],[])
        self.assertEqual(len(o.snapshot()["threads"]),2)
        branch=o.send_chat("이전 버전에서 시작",source_job=first["job"],message_id="message-0005")
        self.assertNotEqual(branch["thread"],first["thread"])
        self.assertEqual(o.jobs[branch["job"]]["parent"],first["job"])
        self.assertEqual(len(o.conversation(first["thread"])["turns"]),3)

    def test_chat_imports_are_scoped_and_duplicate_delivery_is_idempotent(self):
        o,_=self.make(lambda d,s,stop:route(),active=False)
        with patch("office.desktop.connection",return_value={"codex":"chatgpt","api":False}):
            bridge=Bridge(o)
        with tempfile.TemporaryDirectory() as tmp:
            files=[]
            for n in ("alpha","beta"):
                path=Path(tmp)/(n+".md");path.write_text(n)
                files.append(bridge.request("import",{"paths":[str(path)]}))
            payload={"command":"첫 대화","messageId":"delivery-0001","attachment":files[0]["key"]}
            first=bridge.request("chatSend",payload)
            self.assertEqual(bridge.request("chatSend",payload),first)
            self.assertEqual(o.jobs[first["job"]]["files"],{"alpha.md":"alpha"})
            with self.assertRaises(ValueError):
                bridge.request("chatSend",{"command":"아직 처리 중","messageId":"delivery-0002","thread":first["thread"]})
            second=bridge.request("chatSend",{"command":"다른 대화","messageId":"delivery-0003","attachment":files[1]["key"]})
            self.assertEqual(o.jobs[second["job"]]["files"],{"beta.md":"beta"})
            self.assertEqual(len(o.jobs),2)

    def test_staff_count_includes_temporary_seats_and_returns_to_baseline(self):
        release=threading.Event()
        def model(d,schema,stop):
            if schema is wf.ROUTE:
                release.wait(4);return route()
            return approve()
        with patch("office.engine.os.getloadavg",return_value=(0,0,0)):
            o,_=self.make(model)
            self.assertEqual(o.snapshot()["staff"]["total"],16)
            first=o.send_chat("첫 번째",message_id="seats-0001")
            second=o.send_chat("두 번째",message_id="seats-0002")
            try:
                s=wait_for(lambda:(lambda a:a if a["staff"]["working"]==2 else None)(o.snapshot()))
                self.assertEqual((s["staff"]["total"],s["staff"]["idle"]),(17,15))
                self.assertEqual(s["staff"]["byGroup"]["hq"],{"total":3,"working":2,"idle":1})
                self.assertEqual({a["agent"] for a in s["active"]},{"업무 총괄","업무 총괄·2"})
            finally: release.set()
            wait_for(lambda:all(o.detail(t["job"])["status"]=="done" for t in (first,second)))
            self.assertEqual(o.snapshot()["staff"]["idle"],16)

    def test_old_jobs_open_as_chat_and_person_names_only_change_in_staff_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            o=Office(tmp,start=False)
            root=o.submit("하린이라는 단어가 있는 사용자 요청")
            j=o.jobs[root];j.update(status="done",result="원래 답변",mode="answer")
            j["stages"][0]["history"]=[{"agent":"준호","phase":"reviewer","text":"원문"}]
            j["events"][0].update(agent="하린·2")
            child=o.submit("후속 요청",parent=root)
            for job in (j,o.jobs[child]):
                job.pop("thread");o.save(job)
            o.close()
            again=Office(tmp,start=False)
            try:
                self.assertEqual(len(again.snapshot()["threads"]),1)
                self.assertEqual([t["id"] for t in again.conversation(root)["turns"]],[root,child])
                self.assertIn("하린",again.detail(root)["command"])
                self.assertEqual(again.detail(root)["events"][0]["agent"],"업무 총괄·2")
                self.assertEqual(again.detail(root)["stages"][0]["history"][0]["agent"],"배정 검토 책임자")
            finally: again.close()


class BoundaryTests(unittest.TestCase):
    def test_import_snapshot_export_and_file_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"demo.py").write_text("a=1")
            (root/".env").write_text("placeholder");(root/"auth.json").write_text("{}")
            (root/"ref.py").symlink_to(root/"demo.py")
            files,skipped=import_sources([tmp])
            self.assertEqual(files,{"demo.py":"a=1"});self.assertGreaterEqual(skipped,3)
            with self.assertRaises(ValueError):merge_edits(files,[write("other.py","a=2")],["demo.py"])
            result=merge_edits(files,[write("demo.py","a=2")],["demo.py"])
            self.assertEqual((root/"demo.py").read_text(),"a=1")
            dest=root/"out.zip";export_zip(dest,result,"보고서")
            with zipfile.ZipFile(dest) as z:
                self.assertEqual(z.read("project/demo.py"),b"a=2");self.assertIn("업무보고.md",z.namelist())
            for bad in ({"../oops":"x"},{"a":"x","a/b":"y"},{"A.py":"x","a.py":"y"}):
                with self.assertRaises(ValueError):check_tree(bad)

    def test_actual_static_checks(self):
        r=run_checks({"src/a.json":"{","a.py":"x = (","p.html":"<i id='one'></i><b id='one'></b>","ok.json":"[]","info.md":"text"})
        self.assertEqual([a["status"] for a in r],["fail","fail","fail","pass"])

    def test_cli_requires_real_completed_event_and_valid_reply(self):
        ev=[{"type":"item.completed","item":{"type":"agent_message","text":'{"answer":"ok"}'}},
            {"type":"turn.completed","usage":{"input_tokens":5,"output_tokens":2}}]
        payload="\n".join(json.dumps(x) for x in ev)
        self.assertEqual(parse_cli(payload,"",0),({"answer":"ok"},ev[-1]["usage"]))
        for txt in ("",json.dumps(ev[0]),payload+'\n{"type":"turn.failed","error":{"message":"failed"}}'):
            with self.assertRaises(AgentError):parse_cli(txt,"",0)


if __name__=="__main__":
    unittest.main()
