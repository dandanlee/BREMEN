import queue
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from office import codex_runtime as runtime, execution, workflow
from historical_office import HistoricalOffice as Office, simulated_turn
from office.engine import execution_metrics
from office.provider import ModelTimeout, ModelDisconnected
from test_office import reports, wait_for, write


class StreamTests(unittest.TestCase):
    """Deliver notifications on a monotonic clock, including a silent final wait."""
    def stream(self, events):
        session = runtime.Session.__new__(runtime.Session)
        session.directory, session.overrides, session.sequence = Mock(), {}, 0
        session.send = Mock()
        session.rpc = Mock(side_effect=[{"account":{"type":"chatgpt"}}, {}, {"thread":{"id":"a"}}, {}])
        events = iter(events)
        clock = [0]
        def receive(deadline, stop, turn):
            at, method, params = next(events, (float("inf"), "", {}))
            if at >= deadline:
                clock[0] = deadline
                raise runtime.TurnTimeout("timeout")
            clock[0] = at
            return dict(method=method, params={"threadId":"a", **params})
        session.receive = receive
        with patch.object(runtime.accounts, "check_codex_allowance"), patch.object(
                runtime, "time", monotonic=lambda:clock[0]):
            return simulated_turn(session,"model", "medium", "", {}, workflow.REPORT, threading.Event(), Mock(), None)

    def test_streaming_answer_survives_original_deadline(self):
        answer, _ = self.stream([(240, "item/agentMessage/delta", {"delta":'{"report":"진행'}),
                                 (390, "item/agentMessage/delta", {"delta":' 완료"}'}),
                                 (391, "turn/completed", {"turn":{"status":"completed"}})])
        self.assertEqual(answer, {"report":"진행 완료"})

    def test_silent_turn_ignores_unrelated_and_empty_notifications(self):
        with self.assertRaises(runtime.TurnTimeout) as caught:
            self.stream([(100,"account/rateLimits/updated",{}),
                         (180,"item/agentMessage/delta",{"threadId":"b","delta":"다른 업무"}),
                         (290,"item/agentMessage/delta",{"delta":"   "})])
        self.assertEqual(caught.exception.details["reason"], "silent")
        self.assertEqual(caught.exception.details["elapsedSeconds"], 300)

    def test_stall_and_stream_ceiling_do_not_expose_content(self):
        delta = ("item/agentMessage/delta", {"delta":"비공개 본문"})
        for times, reason, end in [([220], "stalled", 520), ([240,480,720,890], "ceiling", 900)]:
            with self.subTest(reason=reason), self.assertRaises(runtime.TurnTimeout) as caught:
                self.stream([(t,*delta) for t in times])
            self.assertEqual(caught.exception.details["reason"], reason)
            self.assertEqual(caught.exception.details["elapsedSeconds"], end)
            self.assertNotIn("비공개", str(caught.exception.details))

    def test_tool_wait_excluded_and_only_durable_save_resets_ceiling(self):
        with patch.object(runtime, "time", monotonic=lambda:0):
            window = runtime.TurnWindow(300)
        window.output("작성", 290)
        window.exclude_tool(720)
        self.assertEqual(window.deadline, 1310)
        window.output("이어쓰기", 1550)
        self.assertEqual(window.deadline, 1620)
        window.checkpoint(1600)
        self.assertEqual(window.deadline, 1900)
        with patch.object(runtime, "time", monotonic=lambda:1900):
            details = window.timeout().details
        self.assertEqual((details["toolSeconds"],details["idleSeconds"],details["checkpoints"]), (720,300,1))

    def test_only_lost_turn_streams_are_recoverable(self):
        session = runtime.Session.__new__(runtime.Session)
        session.inbox, session.diagnostics = queue.Queue(), Mock()
        for turn, diagnostic, expected in [(False,"",runtime.RuntimeFailure),
                                           (True,"설정 오류",runtime.RuntimeFailure),
                                           (True,"",runtime.TurnDisconnected)]:
            session.inbox.put(None)
            session.exit_reason=diagnostic
            with self.assertRaises(expected) as caught:
                session.receive(time.monotonic()+1,turn=turn)
            self.assertIs(type(caught.exception),expected)


class ClockTests(unittest.TestCase):
    def test_clock_gap_is_unknown_and_does_not_inflate_project_overlap(self):
        def job(name):
            return dict(status="running",flow={"primary":True},projectContext={"id":name},
                        timeline=[dict(kind="running",at=10)],stages=[dict(state="running",active={"startedAt":10})])
        a,b=job("a"),job("b")
        for row in (a,b):
            self.assertTrue(execution.mark_clock_gap(row,20,3620))
            self.assertTrue(execution.mark_clock_gap(row,3630,4230))
        metrics=execution.breakdown(a,4240)
        self.assertEqual((metrics["executionSeconds"],metrics["unknownSeconds"]),(30,4200))
        shared=execution.project_activity([a,b],4240)
        self.assertTrue(shared["partial"])
        self.assertEqual(shared["overlapSeconds"],30)
        self.assertEqual(execution.observed_intervals(a,[(10,4240)]),[(10,20),(3620,3630),(4230,4240)])
        a["workIntervals"]=[]
        execution.finish_interval(a,a["stages"][0],4240)
        self.assertEqual(execution.stage_seconds(a["stages"][0]),30)
        self.assertFalse(execution.mark_clock_gap(dict(timeline=[dict(kind="paused",at=10)]),20,3620))

    def test_clock_detection_uses_both_clocks_and_persists_across_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            office=Office(tmp,start=False)
            try:
                row=office.send_chat("시계 시험",mode="question",primary=True,search_mode="off",message_id="clock-0001")
                job=office.jobs[row["job"]]
                base=time.time()-3610
                job.update(submittedAt=base,created=int(base),status="running",timeline=[dict(kind="running",at=base)])
                job["stages"][0].update(state="running",active=dict(token="test",startedAt=base,startedMonotonic=time.monotonic()-10))
                office.clock_sample=(base,time.monotonic()-3610)
                office.save(job)
                self.assertFalse(job.get("timingInterrupted"))
                office.clock_sample=(base+10,time.monotonic()-.2)
                office.save(job)
                office.stop_job(job,"paused","시험 종료")
                office.save(job)
            finally:office.close()
            again=Office(tmp,start=False)
            try:
                saved=again.jobs[row["job"]]
                metrics=execution_metrics(saved)
                self.assertAlmostEqual(metrics["executionSeconds"],10,delta=2)
                self.assertAlmostEqual(metrics["unknownSeconds"],3600,delta=2)
                self.assertAlmostEqual(execution.stage_seconds(saved["stages"][0]),10,delta=2)
                self.assertTrue(metrics["partial"])
            finally:again.close()


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def submit(self, office, name="작업"):
        row = office.send_chat(name, mode="development", primary=True, search_mode="off",
                               message_id="stability-"+str(len(office.jobs)), mcp_servers=[])
        return office.jobs[row["job"]]

    def test_saved_primary_retries_once_and_keeps_original_and_draft(self):
        seen = []
        class Provider:
            def specialist(inner, profile, model, effort, instructions, data, schema, stop, progress, work, external=None):
                seen.append((data["command"], dict(work.files)))
                if len(seen)==1:
                    work.save_edits([write("a.py","v = 7")])
                    raise ModelTimeout("응답 중단")
                return dict(reports(), files=[write("b.py","v = 8")], artifacts=[]), {}
        office = Office(self.root, Provider())
        self.addCleanup(office.close)
        job = self.submit(office)
        wait_for(lambda:job["status"] in ("blocked","failed","done"), 12)
        self.assertEqual(job["status"], "done", job["error"])
        self.assertEqual(seen, [("작업",{}),("작업",{"a.py":"v = 7"})])
        self.assertEqual(job["files"], {"a.py":"v = 7","b.py":"v = 8"})
        self.assertEqual(execution_metrics(job)["timeouts"][0]["savedChanges"], 1)
        self.assertEqual(job["userActions"], 0)

    def test_second_development_timeout_stops_and_does_not_throttle_other_projects(self):
        class Provider:
            def specialist(inner, *args, **kwargs):
                raise ModelTimeout("응답 중단")
        office = Office(self.root, Provider())
        self.addCleanup(office.close)
        job = self.submit(office)
        wait_for(lambda:job["status"] in ("blocked","failed"), 12)
        self.assertEqual(job["status"], "blocked")
        self.assertEqual(job["stages"][0]["attempts"], 2)
        self.assertEqual(len(office.detail(job["id"])["metrics"]["timeouts"]), 2)
        self.assertLess(office.cooldown, time.monotonic())

    def test_disconnect_then_timeout_share_one_recovery_attempt(self):
        calls=[]
        class Provider:
            def specialist(inner,*args,**kwargs):
                calls.append(1)
                if len(calls)==1:raise ModelDisconnected("연결 종료")
                raise ModelTimeout("응답 중단")
        office=Office(self.root,Provider())
        self.addCleanup(office.close)
        job=self.submit(office)
        wait_for(lambda:job["status"]=="blocked",12)
        self.assertEqual(len(calls),2)
        self.assertEqual(len(execution_metrics(job)["timeouts"]),1)

    def test_requeued_primary_yields_to_an_already_waiting_job(self):
        calls = []
        class Provider:
            def specialist(inner, profile, model, effort, instructions, data, schema, stop, progress, work, external=None):
                calls.append(data["command"])
                return dict(reports(),files=[write("v.py","v = 1")],artifacts=[]), {}
        office = Office(self.root, Provider(), start=False)
        self.addCleanup(office.close)
        a,b = self.submit(office,"먼저"),self.submit(office,"대기")
        # A finished a turn and became eligible to retry while B was waiting.
        a["timeline"].extend([dict(at=time.time(),kind="running"),dict(at=time.time(),kind="retry",until=time.time())])
        with patch.object(office,"capacity",return_value=(1,"시험")):
            for _ in range(2):
                with office.lock:
                    office.dispatch()
                wait_for(lambda:not office.live)
        self.assertEqual(calls, ["대기","먼저"])
        self.assertEqual((a["status"],b["status"]),("done","done"))

    def test_projects_take_turns_and_keep_order_within_each_backlog(self):
        calls = []
        class Provider:
            def specialist(inner, profile, model, effort, instructions, data, schema, stop, progress, work, external=None):
                calls.append(data["command"])
                return dict(reports(),files=[],artifacts=[]), {}
        office = Office(self.root, Provider(), start=False)
        self.addCleanup(office.close)
        for prefix in ("A","B","C"):
            project = office.save_project(None,prefix,"",[])["id"]
            for n in range(3):
                name = prefix+str(n)
                office.send_chat(name,project=project,mode="question",primary=True,search_mode="off",
                                 message_id="fairness-"+name,mcp_servers=[])
        with patch.object(office,"capacity",return_value=(1,"시험")):
            for _ in range(9):
                with office.lock:
                    office.dispatch()
                wait_for(lambda:not office.live)
        self.assertEqual(calls, ["A0","B0","C0","A1","B1","C1","A2","B2","C2"])

    def test_new_seat_goes_to_waiting_project_without_starving_active_backlog(self):
        calls = []
        gates = {name:threading.Event() for name in ("A0","B0")}
        class Provider:
            def specialist(inner, profile, model, effort, instructions, data, schema, stop, progress, work, external=None):
                name=data["command"]
                calls.append(name)
                if name in gates:
                    gates[name].wait(8)
                return dict(reports(name),files=[],artifacts=[]), {}
        office = Office(self.root, Provider())
        self.addCleanup(office.close)
        for gate in gates.values():
            self.addCleanup(gate.set)
        projects={k:office.save_project(None,k,"",[])["id"] for k in "ABC"}
        def submit(name):
            office.send_chat(name,project=projects[name[0]],mode="question",primary=True,search_mode="off",
                             message_id="new-seat-"+name,mcp_servers=[])
        with patch.object(office,"capacity",side_effect=lambda:(office.settings["limit"],"시험")):
            office.configure(dict(limit=1,provider="codex"))
            submit("A0")
            wait_for(lambda:calls)
            submit("A1")
            submit("B0")
            office.configure(dict(limit=2,provider="codex"))
            wait_for(lambda:len(calls)>=2)
            self.assertEqual(calls,["A0","B0"])
            # C arrived after A yielded its place. A must get the next opening.
            submit("C0")
            gates["B0"].set()
            wait_for(lambda:len(calls)==4)
            self.assertEqual(calls,["A0","B0","A1","C0"])
            gates["A0"].set()
            wait_for(lambda:all(j["status"]=="done" for j in office.jobs.values()))

    def test_immediate_resume_waits_for_stopping_worker_and_ignores_late_result(self):
        entered, stopped, release = (threading.Event() for _ in range(3))
        seen = []
        class Provider:
            def specialist(inner, profile, model, effort, instructions, data, schema, stop, progress, work, external=None):
                seen.append(dict(work.files))
                if len(seen)==1:
                    work.save_edits([write("a.py","v = 1")])
                    entered.set()
                    stop.wait(8)
                    stopped.set()
                    release.wait(8)
                    return dict(reports("이전 결과"), files=[write("a.py","v = 0")],artifacts=[]), {}
                return dict(reports("재개 결과"),files=[write("b.py","v = 2")],artifacts=[]), {}
        office = Office(self.root, Provider())
        self.addCleanup(office.close)
        self.addCleanup(release.set)
        with patch.object(office,"capacity",return_value=(2,"시험")):
            job = self.submit(office)
            self.assertTrue(entered.wait(8))
            office.control(job["id"],"pause")
            self.assertTrue(stopped.wait(8))
            office.control(job["id"],"resume")
            with office.lock:
                office.dispatch()
                self.assertEqual(len(office.live),1)
                self.assertEqual(job["stages"][0]["attempts"],1)
            release.set()
            wait_for(lambda:job["status"]=="done")
        self.assertEqual(seen,[{},{"a.py":"v = 1"}])
        self.assertEqual(job["result"].splitlines()[0],"재개 결과")
        self.assertNotIn("이전 결과",job["result"])
        self.assertEqual(job["files"],{"a.py":"v = 1","b.py":"v = 2"})
