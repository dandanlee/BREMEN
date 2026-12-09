import tempfile
import unittest

from office import workflow as wf
from historical_office import HistoricalOffice as Office
from test_game_review import COMMAND, GAME, game_model
from test_office import ScriptedProvider, reports, wait_for, write

FIX = GAME.replace("c.fillRect(x,20,10,10)", "x=Math.max(0,Math.min(g.width-10,x));c.fillRect(x,20,10,10)")
ISSUE = "오른쪽 방향키를 길게 누르면 캐릭터가 화면 밖으로 나갑니다."
PLAN = dict(cause="그리기 전 좌표 제한이 없습니다.", alternative="그리기 전에 캔버스 너비에서 캐릭터 폭을 뺀 값으로 x를 제한합니다.", verification="양 끝에서 방향키를 누른 뒤 캐릭터가 보이는지 검사합니다.")


class RecoveryTests(unittest.TestCase):
    def office(self, model, start=True):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        office = Office(temp.name, ScriptedProvider(model), start=start)
        self.addCleanup(office.close)
        return office

    def terminal(self, office, job):
        wait_for(lambda: office.detail(job)["status"] in ("blocked","failed","done","awaiting"))
        return office.detail(job)

    def model(self, d, schema, stop):
        if d.get("purpose") == "recovery":
            return PLAN
        if schema is wf.IMPLEMENT and d.get("recovery", {}).get("alternative") == PLAN["alternative"]:
            return {**reports(), "files":[write("index.html", FIX)]}
        if d["taskId"] == "code" and schema is wf.REVIEW and d["files"].get("index.html") != FIX:
            return dict(verdict="revise", feedback=ISSUE)
        return game_model(d, schema)

    def test_game_automatically_recovers_without_skipping_peer_or_qa(self):
        o = self.office(self.model)
        job = o.send_chat(COMMAND, message_id="recover-game-1", search_mode="off")["job"]
        result = self.terminal(o,job)
        self.assertEqual(result["status"], "done", result["error"])
        self.assertEqual(o.jobs[job]["files"]["index.html"], FIX)
        self.assertEqual(result["metrics"]["userActions"], 0)
        queries = [d for _,d in o.provider.calls if d.get("purpose")=="recovery"]
        self.assertEqual(len(queries),1)
        self.assertIn(ISSUE, queries[0]["issue"])
        self.assertTrue(any(d["taskId"]=="code" and d["role"]=="reviewer" and d["files"].get("index.html")==FIX for _,d in o.provider.calls))
        self.assertTrue(any(s["id"]=="qa" and s["state"]=="done" for s in result["stages"]))

    def test_exhausted_v1351_job_resumes_with_plan_and_only_pending_work(self):
        o=self.office(self.model, start=False)
        job=o.jobs[o.submit(COMMAND, search_mode="off")]
        head=job["stages"][0]
        draft=game_model({}, wf.ROUTE)
        head.update(draft=draft)
        o.commit_stage(job, head, "배정 완료", dict(agent="독립 검토자",model="모델"))
        code=next(s for s in job["stages"] if s["id"]=="code")
        for s in job["stages"]:
            if s["group"] in ("plan","feas","design"):s.update(state="done", draft=reports())
        code.update(phase="author",feedback=ISSUE,revisions=3,draft={**reports(), "files":[write("index.html",GAME)]})
        job.update(status="blocked",error="구현 단계에서 보완이 필요합니다. "+ISSUE)
        o.save(job)
        o.close()
        reopened=Office(o.directory, ScriptedProvider(self.model))
        self.addCleanup(reopened.close)
        reopened.control(job["id"],"resume")
        result=self.terminal(reopened,job["id"])
        self.assertEqual(result["status"],"done",result["error"])
        calls=[d for _,d in reopened.provider.calls]
        self.assertEqual(calls[0].get("purpose"),"recovery")
        self.assertFalse(any(d["taskId"] in ("dispatch","plan","feas") for d in calls))
        self.assertEqual(reopened.jobs[job["id"]]["files"]["index.html"], FIX)
