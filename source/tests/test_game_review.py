import tempfile
import unittest

from office import workflow as wf
from historical_office import HistoricalOffice as Office
from office.engine import REVIEW_LIMIT_NOTICE
from test_office import ScriptedProvider, approve, reports, route, wait_for, work, write


COMMAND = "방향키로 움직이는 간단한 게임 만들어줘"
GAME = "<canvas id='game'></canvas><script>const g=document.querySelector('canvas'),c=g.getContext('2d');let x=20;function draw(){c.clearRect(0,0,g.width,g.height);c.fillRect(x,20,10,10)}onkeydown=e=>{x+=e.key==='ArrowRight'?5:e.key==='ArrowLeft'?-5:0;draw()};draw()</script>"


def game_model(data, schema):
    if schema is wf.ROUTE:
        return route("build", [work("code", "방향키로 이동하는 게임 구현", ["index.html"])])
    if schema is wf.REVIEW:
        return approve()
    if schema is wf.IMPLEMENT:
        return {**reports(), "files": [write("index.html", GAME)]}
    if schema is wf.GATE_REPORT:
        return {**reports(), "affectedPaths": []}
    return reports()


class GameReviewTests(unittest.TestCase):
    def office(self, callback, start=True):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        office = Office(temp.name, ScriptedProvider(callback), start=start)
        self.addCleanup(office.close)
        return office

    def ended(self, office, job):
        wait_for(lambda: office.detail(job)["status"] in ("done", "blocked", "failed"))
        return office.detail(job)

    def test_route_and_code_review_their_own_deliverables(self):
        def model(d, schema, stop):
            if schema is wf.REVIEW and d["taskId"] == "dispatch":
                if not any(row["id"] == "qa" for row in d.get("nextAssignments", [])):
                    return dict(verdict="revise", feedback="게임 파일과 테스트가 없습니다.")
            if schema is wf.REVIEW and d["taskId"] == "code" and d["files"].get("index.html") != GAME:
                return dict(verdict="revise", feedback="구현 파일을 확인할 수 없습니다.")
            return game_model(d, schema)
        o = self.office(model)
        job = o.submit(COMMAND, search_mode="off")
        result = self.ended(o, job)
        self.assertEqual(result["status"], "done", result["error"])
        self.assertEqual(o.jobs[job]["files"]["index.html"], GAME)
        self.assertEqual(next(s for s in result["stages"] if s["id"] == "qa")["check"][0]["status"], "pass")
        self.assertEqual(result["metrics"]["userActions"], 0)

    def test_invalid_verdict_does_not_rewrite_implementation_even_after_restart(self):
        valid = False
        def model(d, schema, stop):
            if not valid and schema is wf.REVIEW and d["taskId"] == "code":
                return {"verdict":"unknown"}
            return game_model(d, schema)
        o = self.office(model)
        job = o.submit(COMMAND, search_mode="off")
        result = self.ended(o, job)
        self.assertEqual(result["status"], "blocked", result["error"])
        stage = next(s for s in o.jobs[job]["stages"] if s["id"] == "code")
        self.assertEqual((stage["phase"], stage["revisions"]), ("reviewer", 0))
        self.assertIn("응답 형식", result["error"])
        calls = [d for _,d in o.provider.calls if d["taskId"] == "code"]
        self.assertEqual([d["role"] for d in calls], ["author", "reviewer", "reviewer", "reviewer"])
        self.assertIn("reviewFormatFeedback", calls[-1])
        valid = True
        o.close()
        reopened = Office(o.directory, ScriptedProvider(model))
        self.addCleanup(reopened.close)
        reopened.control(job, "resume")
        self.assertEqual(self.ended(reopened, job)["status"], "done")
        self.assertEqual([d["role"] for _,d in reopened.provider.calls if d["taskId"]=="code"], ["reviewer"])

    def test_legitimate_rejection_preserves_reason_and_uncommitted_game(self):
        def model(d, schema, stop):
            if schema is wf.REVIEW and d["taskId"] == "code":
                return dict(verdict="revise", feedback="캐릭터가 화면 끝을 벗어납니다.")
            return game_model(d, schema)
        o = self.office(model)
        job = o.submit(COMMAND, search_mode="off")
        result = self.ended(o, job)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("캐릭터가 화면 끝", result["error"])
        self.assertNotIn("index.html", o.jobs[job]["files"])

    def test_build_uses_engine_phase_order_and_rejects_cyclic_code_dependencies(self):
        items = [work("plan","규칙"), work("design","화면",deps=[1]), work("code","구현",deps=[2]),
                 work("qa","테스트",deps=[1,3])]
        _,_,stages = wf.build_stages(route("build",items), COMMAND)
        self.assertEqual(next(s["deps"] for s in stages if s["id"]=="qa"), ["code"])
        for edges in [[work("plan","A",deps=[2]),work("code","B")],
                      [work("review","A",deps=[2]),work("qa","B")]]:
            _,_,tasks=wf.build_stages(route("build",edges), COMMAND)
            self.assertEqual(next(s["deps"] for s in tasks if s["id"]=="qa"),["code"])
        with self.assertRaises(ValueError):
            wf.build_stages(route("build",[work("code","A",deps=[2]),work("code","B",deps=[1])]),COMMAND)

    def test_chat_recovers_after_one_invalid_verdict(self):
        calls = []
        def model(d, schema, stop):
            if d["taskId"] == "dispatch":
                calls.append(d["role"])
                if schema is wf.REVIEW and calls.count("reviewer") == 1:
                    return {"verdict": "approve"}
            return game_model(d, schema)
        o = self.office(model)
        chat = o.send_chat(COMMAND, message_id="game-review-recovery", search_mode="off",worker="team")
        self.assertEqual(self.ended(o, chat["job"])["status"], "done")
        self.assertEqual(calls, ["author", "reviewer", "reviewer"])
        self.assertEqual(o.conversation(chat["thread"])["turns"][0]["status"], "done")

    def test_resume_saved_v135_blocked_game_keeps_author_draft(self):
        def model(d, schema, stop):
            return game_model(d, schema)
        o = self.office(model, start=False)
        job = o.jobs[o.submit(COMMAND, search_mode="off")]
        stage = job["stages"][0]
        job.update(status="blocked", error=REVIEW_LIMIT_NOTICE)
        stage.update(draft=game_model({}, wf.ROUTE), phase="author", revisions=3,
                     feedback="응답 형식을 고쳐 다시 제출해 주세요. 응답 필드가 업무 양식과 일치하지 않습니다.",
                     history=[dict(phase="reviewer", agent="배정 검토자", text="형식 검사 보완", accepted=False)])
        o.save(job)
        o.close()
        reopened = Office(o.directory, ScriptedProvider(model))
        self.addCleanup(reopened.close)
        reopened.control(job["id"], "resume")
        self.assertEqual(self.ended(reopened, job["id"])["status"], "done")
        self.assertEqual([d["role"] for _,d in reopened.provider.calls if d["taskId"]=="dispatch"], ["reviewer"])

    def test_resume_repair_allows_two_more_rounds_and_keeps_stage_ids_unique(self):
        counts = {"qa": 0}
        def model(d, schema, stop):
            if schema is wf.GATE_REPORT and d["taskId"] == "qa":
                counts["qa"] += 1
                if counts["qa"] <= 4:
                    return dict(**reports("이동 범위를 보완하세요.", "changes"), affectedPaths=["index.html"])
            return game_model(d, schema)
        o = self.office(model)
        job = o.submit(COMMAND, search_mode="off")
        self.assertEqual(self.ended(o, job)["status"], "blocked")
        self.assertEqual(o.jobs[job]["rounds"], 3)
        o.control(job, "resume")
        result = self.ended(o, job)
        self.assertEqual(result["status"], "done", result["error"])
        ids = [s["id"] for s in result["stages"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("repair-4", ids)

    def test_resume_feasibility_uses_a_fresh_budget(self):
        attempts = []
        def model(d, schema, stop):
            if schema is wf.REPORT and d["taskId"] == "feas":
                attempts.append(1)
                if len(attempts) <= 4:
                    return reports("기획에 입력 조건을 적어 주세요.", "changes")
            return game_model(d, schema)
        o = self.office(model)
        job = o.submit(COMMAND, search_mode="off")
        self.assertEqual(self.ended(o, job)["status"], "blocked")
        o.control(job, "resume")
        result = self.ended(o, job)
        self.assertEqual(result["status"], "done", result["error"])
        self.assertEqual(result["planRounds"], 4)

    def test_old_content_rejection_gets_an_independent_review_with_the_saved_files(self):
        def model(d, schema, stop):
            return game_model(d, schema)
        o = self.office(model, start=False)
        job = o.jobs[o.submit(COMMAND, search_mode="off")]
        saved = game_model({}, wf.ROUTE)
        head = job["stages"][0]
        head.update(draft=saved, revisions=3, state="waiting", phase="author", feedback="테스트 파일이 없습니다.",
                    history=[dict(phase="reviewer", agent="배정 검토자", verdict="revise", text="테스트 파일이 없습니다.")])
        job.update(status="blocked", error=REVIEW_LIMIT_NOTICE)
        o.control(job["id"], "resume")
        self.assertEqual((head["state"], head["phase"], head["draft"]), ("waiting", "reviewer", saved))
        data, rules = o.context(job, head)
        self.assertEqual(data["feedback"], "테스트 파일이 없습니다.")
        self.assertTrue(any(task["id"] == "qa" for task in data["nextAssignments"]))
        self.assertEqual(wf.schema_for(head), wf.REVIEW)
