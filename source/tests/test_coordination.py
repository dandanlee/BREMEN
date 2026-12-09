import base64
import tempfile
import threading
import unittest
from unittest.mock import patch

from office import workflow as wf
from office.console import execute
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.engine import execution_metrics
from test_office import ScriptedProvider, approve, reports, route, wait_for, work, write


class CoordinationTests(unittest.TestCase):
    def open_office(self, model, limit=4):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        office = Office(temp.name, ScriptedProvider(model))
        self.addCleanup(office.close)
        capacity = patch.object(office, "capacity", return_value=(limit, "시험"))
        capacity.start()
        self.addCleanup(capacity.stop)
        return office

    def test_dependent_analysis_runs_while_independent_brief_is_open_then_creates_artifact(self):
        overlap = threading.Barrier(2)
        analysis_finished = threading.Event()
        items = [work("plan", "자료 취합", title="기준월 확인", specialty="BI 분석가"),
                 work("qa", "수치 계산", deps=[1]), work("design", "용어 정리")]
        def model(data, schema, stop):
            if schema is wf.ROUTE:
                return route("artifact", items)
            if schema is wf.REVIEW:
                return approve()
            task = data["taskId"]
            prior = [h["taskId"] for h in data["handoffs"]]
            if task == "prep-1":
                self.assertEqual(data["agent"], "BI 분석가")
                overlap.wait(4)
            elif task == "prep-3":
                overlap.wait(4)
                self.assertTrue(analysis_finished.wait(4))
            elif task == "prep-2":
                self.assertEqual(prior, ["prep-1"])
                analysis_finished.set()
            elif schema is wf.ARTIFACT:
                self.assertEqual(prior, ["prep-1","prep-2","prep-3"])
                return dict(summary="분석 완료", artifacts=[dict(name="보고서.txt", content="+".join(h["report"] for h in data["handoffs"]))])
            return reports(task)

        office = self.open_office(model)
        job = office.submit("지표를 분석하고 결과를 파일로 만들어 주세요.", artifact_format="txt", search_mode="off")
        wait_for(lambda: office.jobs[job]["status"] == "done")
        self.assertEqual(base64.b64decode(office.jobs[job]["artifacts"][0]["data"]).decode(), "prep-1+prep-2+prep-3")
        m = office.detail(job)["metrics"]
        self.assertGreaterEqual(m["peak"], 2)
        self.assertEqual(m["userActions"], 0)
        self.assertFalse(any(d["role"] == "reviewer" for _,d in office.provider.calls))

    def test_cycles_missing_references_and_colliding_paths(self):
        for refs in [([2],[1]), ([1],[]), ([3],[]), ([True],[])]:
            with self.assertRaises(ValueError):
                wf.build_stages(route("answer",[work("plan","A",deps=refs[0]),work("qa","B",deps=refs[1])]), "분석")
        parts = [work("plan","두 번째",deps=[2]),work("design","첫 번째")]
        self.assertEqual(wf.build_stages(route("artifact", parts), "자료")[2][0]["deps"],["prep-2"])
        for one, two in [("src","src/A.py"), ("Résumé.md","Re\u0301sume\u0301.md")]:
            parts = [work("code","A",[one]),work("code","B",[two])]
            self.assertEqual([s["id"] for s in wf.build_stages(route("change", parts), "수정")[2] if s["group"] == "code"], ["code"])
        old = dict(group="plan",brief="이전 배정",tier="standard",paths=[])
        self.assertEqual(wf.build_stages(route("answer", [old, old]), "요청")[2][1]["deps"], ["dispatch"])

    def test_isolated_file_views_and_ordered_code_handoff(self):
        def model(d, schema, _):
            if schema is wf.ROUTE:
                return route("change", [work("code","A",["a.txt"]),work("code","B",["b.txt"]),work("code","C",["c.txt"],deps=[1])])
            if schema is wf.REVIEW:
                return approve()
            if schema is wf.GATE_REPORT:
                self.assertEqual(set(d["files"]), {"a.txt","b.txt","c.txt"})
                return {**reports(), "affectedPaths":[]}
            if d["taskId"] == "code-2":
                self.assertEqual(d["files"], {"a.txt":"기존"})
                self.assertFalse(d["handoffs"])
            if d["taskId"] == "code-3":
                self.assertEqual(d["files"], {"a.txt":"code-1"})
                self.assertEqual([h["taskId"] for h in d["handoffs"]], ["code-1"])
            return {**reports(), "files":[write(d["ownedPaths"][0], d["taskId"])]}

        office = self.open_office(model, limit=1)
        job = office.submit("A와 B를 만들고 A를 사용해 C를 완성", {"a.txt":"기존"}, search_mode="off")
        wait_for(lambda:office.jobs[job]["status"] == "done")
        self.assertNotIn("workBatch", office.jobs[job])

    def test_assisted_deletion_releases_only_its_dependants_and_preserves_originals(self):
        def model(d, schema, _):
            if schema is wf.ROUTE:
                return route("change", [work("code","삭제",["old.txt"]),work("code","요약",["ready.txt"])])
            if schema is wf.REVIEW:
                return approve()
            if schema is wf.GATE_REPORT:
                return {**reports(),"affectedPaths":[]}
            edit = dict(path="old.txt",operation="delete",content="") if d["taskId"]=="code-1" else write("ready.txt","완료")
            return {**reports(), "files":[edit]}

        office = self.open_office(model)
        source = {"old.txt":"원본"}
        job = office.submit("파일 정리",source,search_mode="off")
        wait_for(lambda:office.jobs[job]["status"] == "awaiting")
        bridge = Bridge(office)
        pending = next(s for s in office.detail(job)["stages"] if s["state"] == "approval")
        request = dict(id=job,stage=pending["id"],approval=pending["approval"]["id"])
        self.assertEqual(bridge.request("approvalFile",{**request,"path":"old.txt"}),"원본")
        self.assertEqual(office.jobs[job]["files"], {**source,"ready.txt":"완료"})
        self.assertEqual(office.snapshot()["jobs"][0]["approvals"],1)
        bridge.request("control",{**request,"action":"approve"})
        with self.assertRaises(ValueError):
            bridge.request("control",{**request,"action":"approve"})
        wait_for(lambda: office.jobs[job]["status"] == "done")
        self.assertEqual(office.jobs[job]["files"], {"ready.txt":"완료"})
        self.assertEqual(source, {"old.txt":"원본"})
        self.assertEqual(office.detail(job)["metrics"]["userActions"],1)
        project = office.save_project(None,"자동 사본","",[],autonomy="auto")
        auto = office.submit("파일 정리",source,project=project["id"],search_mode="off")
        wait_for(lambda: office.jobs[auto]["status"] == "done")
        self.assertEqual(office.detail(auto)["metrics"]["userActions"],0)

    def test_manual_decision_persists_and_old_approval_cannot_accept_new_draft(self):
        def model(d, schema, _):
            if schema is wf.REVIEW:
                return approve()
            result = route()
            result["answer"] = "수정한 답변" if d["feedback"] else "첫 답변"
            return result
        with tempfile.TemporaryDirectory() as tmp:
            office = Office(tmp,ScriptedProvider(model))
            try:
                project=office.save_project(None, "수동 프로젝트", "", [], autonomy="manual")["id"]
                job=office.submit("한 줄로 정리",project=project,search_mode="off")
                wait_for(lambda:office.jobs[job]["status"] == "awaiting")
                decision=office.jobs[job]["stages"][0]["approval"]["id"]
                office.save_project(project, "수동 프로젝트", "", [], autonomy="auto")
            finally:
                office.close()
            again=Office(tmp,ScriptedProvider(model))
            try:
                bridge=Bridge(again)
                self.assertIn(decision,execute(bridge,["status",job])["text"])
                execute(bridge,["revise",job,"dispatch",decision,"제목 보완"])
                wait_for(lambda:again.jobs[job]["status"] == "awaiting")
                with self.assertRaises(ValueError):
                    execute(bridge,["approve",job,"dispatch",decision])
                updated=again.jobs[job]["stages"][0]["approval"]["id"]
                execute(bridge,["approve",job,"dispatch",updated])
                self.assertEqual(again.jobs[job]["result"], "수정한 답변")
                self.assertEqual(again.detail(job)["metrics"]["userActions"],2)
            finally:
                again.close()

    def test_scope_change_needs_explicit_decision_even_in_auto_project(self):
        def model(d, schema, _):
            if schema is wf.ROUTE:
                result = route("answer", [work("plan", "대체 기간을 분석")], "standard")
                return {**result, "scopeDecision":"자료가 있는 분기로 분석 대상을 바꿉니다."}
            if schema is wf.REVIEW:
                return approve()
            self.assertIn("분기", d["approvedScopeChange"])
            return reports("기간 변경 반영")
        office = self.open_office(model)
        project = office.save_project(None, "분석", "", [], autonomy="auto")
        job = office.submit("대상 기간 분석", project=project["id"], search_mode="off")
        wait_for(lambda: office.jobs[job]["status"] == "awaiting")
        gate = office.jobs[job]["stages"][0]["approval"]
        self.assertIn("업무 범위 변경", gate["reason"])
        office.control(job, "approve", stage_id="dispatch", approval_id=gate["id"])
        wait_for(lambda: office.jobs[job]["status"] == "done")
        self.assertEqual(office.jobs[job]["result"], "기간 변경 반영")

    def test_efficiency_metrics_use_union_of_worker_intervals(self):
        job=dict(created=0,updated=12,status="done",stages=[],events=[],userActions=3,workIntervals=[(1,4),(3,5),(4,7)])
        self.assertEqual(execution_metrics(job),dict(elapsedSeconds=12,userActions=3,peak=2,parallelPercent=33,reworks=0))
        self.assertIsNone(execution_metrics({}))
