import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from office import backup, console, execution, local_model, specialists
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office, simulated_turn
from office.engine import execution_metrics
from test_office import ScriptedProvider, reports, wait_for, write


class PrimaryExecutionTests(unittest.TestCase):
    def test_four_presets_share_one_author_and_restore_context(self):
        source = Path(__file__).resolve().parents[1] / "benchmarks/Snowmail-Orca-Direct/REQUEST.txt"
        # Keep the regression portable in release archives without benchmark projects.
        request = source.read_text() if source.exists() else "CSV를 전송하는 메일 앱을 만들어 주세요."
        commands = ["  " + request + "\n", " 그 파일에서 값은?\n", "설명 한 줄", "메모 파일도 저장"]
        messages = []

        def local_request(endpoint, body=None, timeout=3):
            if endpoint == "tags":
                return {"models":[{"name":"gemma4"}]}
            if endpoint == "show":
                return {"model_info":{"test":True}}
            self.assertEqual(endpoint, "chat")
            messages.append(body["messages"])
            index = len(messages)-1
            answer = dict(summary="요약", report="응답 "+str(index), disposition="pass",
                          files=[write("main.py", "value = 2\n"),
                                 write("desktop/app.json", '{"name":"Mail","id":"mail-demo"}'),
                                 write("desktop/index.html", "<main>Mail</main>")] if index==0 else [],
                          artifacts=[{"name":"memo.md","content":"# 메모\n본문"}] if index==3 else [])
            return {"done":True,"message":{"content":json.dumps(answer)}}

        thread = None
        with tempfile.TemporaryDirectory() as home, patch.object(local_model, "request", side_effect=local_request), patch(
                "office.desktop_package.verify_delivery", return_value=[]) as package:
            for index, mode in enumerate(("ideas","question","development","document")):
                office = Office(home)
                try:
                    bridge = Bridge(office)
                    params = dict(mode=mode, command=commands[index], messageId="primary-test-"+str(index),
                                  thread=thread, searchMode="off", account="ollama", mcpServers=[])
                    row = bridge.request("primarySend", params)
                    self.assertEqual(row, bridge.request("primarySend", params))
                    thread = row["thread"]
                    job = office.jobs[row["job"]]
                    wait_for(lambda:job["status"] in ("done","failed","blocked"))
                    self.assertEqual(job["status"], "done", job["error"])
                    self.assertEqual(job["command"], commands[index])
                    self.assertEqual(len(job["stages"]), 1)
                    self.assertEqual([h["phase"] for h in job["stages"][0]["history"]], ["author"])
                    self.assertEqual(job["sentPrompts"][0]["messages"], messages[index])
                    instructions = messages[index][0]["content"]
                    for term in ("disposition", "pass", "changes", "미완료 항목"):
                        self.assertIn(term, instructions)
                    data = json.loads(messages[index][1]["content"])
                    self.assertEqual(data["command"], commands[index])
                    self.assertEqual([r["user"] for r in data["conversation"]], commands[:index])
                    if not index:
                        self.assertIn("desktop/app.json", instructions)
                        package.assert_called_once()
                    if index:
                        self.assertEqual(data["files"]["main.py"], "value = 2\n")
                    if index == 3:
                        self.assertEqual(job["artifacts"][0]["name"], "memo.md")
                    metrics = execution_metrics(job)
                    self.assertEqual((metrics["modelCalls"],metrics["retries"]), (1,0))
                    self.assertIn("firstCallSeconds", metrics)
                    self.assertTrue(metrics["calls"][0]["originalMatch"])
                    self.assertNotIn("messages", metrics["calls"][0])
                    self.assertEqual("firstFileSeconds" in metrics, index in (0,3))
                    self.assertNotIn("sentPrompts", office.detail(job["id"]))
                finally:
                    office.close()

    def test_codex_timeout_extends_only_on_a_saved_change(self):
        from unittest.mock import Mock
        from office.codex_runtime import Session
        from office.specialists import WorkingCopy
        from office import workflow

        session = Session.__new__(Session)
        session.directory = Mock(name="directory")
        session.overrides = {}
        session.sequence = 0
        session.send = Mock()
        session.rpc = Mock(side_effect=[{"account":{"type":"chatgpt"}}, {}, {"thread":{"id":"t"}}, {}])
        work = WorkingCopy({}, [], Mock(), Mock(), checkpoint=Mock(), base={})
        tool = dict(threadId="t", tool="write_work_file", arguments=write("a.py", "x = 1"))
        messages = iter([dict(id=n, method="item/tool/call", params=tool) for n in (1,2)] + [
            dict(method="item/completed", params=dict(threadId="t", item=dict(type="agentMessage", text="{}"))),
            dict(method="turn/completed", params=dict(threadId="t", turn=dict(status="completed")))])
        deadlines = []

        def receive(deadline, stop, turn):
            deadlines.append(deadline)
            return next(messages)

        session.receive = receive
        with patch("office.codex_runtime.accounts.check_codex_allowance"), patch("office.codex_runtime.time.monotonic", side_effect=[0, 100]):
            simulated_turn(session,"model", "medium", "", {"files":{}}, workflow.REPORT, Mock(), Mock(), work)
        self.assertEqual(deadlines, [300, 400, 400, 400])


class ExecutionRecordTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def office(self, directory, provider=None, start=True):
        office = Office(directory, provider, start=start)
        self.addCleanup(office.close)
        return office

    def submit(self, office, **options):
        params = dict(command="예시 파일 생성", mode="development", searchMode="off",
                      account="codex", messageId="execution-test", mcpServers=[], **options)
        key = Bridge(office).request("primarySend", params)["job"]
        return office.jobs[key]

    def test_wait_reasons_and_finished_clock_are_stable(self):
        job = dict(status="queued", submittedAt=10, updated=10, created=10, flow={"primary":True},
                  timeline=[dict(at=10, kind="queue")], stages=[dict(state="waiting")],
                  userActions=0, events=[], workIntervals=[])
        stage = job["stages"][0]
        def save(at, status, state, active=None, retry=0):
            job.update(status=status, updated=at)
            stage.update(state=state, active=active, notBefore=retry)
            with patch("office.execution.time.time", return_value=at):
                execution.record(job)

        save(12, "running", "running", {"startedAt":12})
        save(22, "running", "waiting", retry=27)
        save(30, "running", "running", {"startedAt":30, "localTests":True})
        save(34, "awaiting", "approval")
        save(40, "paused", "waiting")
        save(60, "running", "running", {"startedAt":60})
        save(64, "done", "done")
        save(999, "done", "done")
        metrics = execution_metrics(job)
        self.assertEqual(metrics["elapsedSeconds"], 54)
        self.assertEqual(metrics["executionSeconds"], 18)
        self.assertEqual(metrics["waitingSeconds"], 36)
        self.assertEqual(metrics["secondsByState"], dict(queue=5, running=14, retry=5, checking=4, approval=6, paused=20, done=0))

    def test_interrupted_checkpoint_survives_restart_and_backup_restore(self):
        entered = threading.Event()
        class Provider:
            def specialist(inner, profile, model, effort, instructions, data, schema, stop, progress, work, external=None):
                if not work.files:
                    work.save_edits([write("a.py", "value = 27")])
                    entered.set()
                    stop.wait(8)
                    return dict(reports(), files=[], artifacts=[]), {}
                self.assertEqual(work.files, {"a.py":"value = 27"})
                return dict(reports(), files=[write("b.py","value = 28")], artifacts=[]), {}

        source = self.office(self.root/"source", Provider())
        job = self.submit(source)
        self.assertTrue(entered.wait(8))
        for restore in (False, True):
            directory = self.root/str(restore)
            directory.mkdir()
            target = directory/(backup.PENDING if restore else "office.sqlite3")
            with source.lock:
                backup.write_copy(source.db, target)
            if restore:
                backup.apply_pending(directory)
            reopened = self.office(directory, Provider())
            saved = reopened.jobs[job["id"]]
            self.assertEqual(saved["status"], "paused")
            before = execution_metrics(saved)
            self.assertTrue(before["partial"])
            self.assertGreater(before["unknownSeconds"], 0)
            started = job["timeline"][-1]["at"]
            self.assertGreater(job["measuredAt"], started)
            self.assertEqual(before["executionSeconds"], round(job["measuredAt"]-started, 3))
            self.assertEqual(saved["workIntervals"][-1][1], job["measuredAt"])
            self.assertEqual(before["savedChanges"], 1)
            reopened.control(saved["id"], "resume")
            wait_for(lambda: saved["status"] == "done")
            self.assertEqual(saved["files"], {"a.py":"value = 27", "b.py":"value = 28"})
            metrics = reopened.detail(saved["id"])["metrics"]
            self.assertEqual(metrics["retries"], 1)
            self.assertEqual(metrics["unknownSeconds"], before["unknownSeconds"])
            self.assertEqual(metrics["firstFileSeconds"], before["firstFileSeconds"])
            self.assertIn("paused", [entry["kind"] for entry in saved["timeline"]])
        source.control(job["id"], "pause")

    def test_pause_during_checks_keeps_usage_and_rechecks_without_generation(self):
        entered, release = threading.Event(), threading.Event()
        def result(data, schema, stop):
            return dict(reports(), files=[write("a.py", "x = 3")], artifacts=[dict(name="memo.md", content="# 결과\n완료")])
        def hold(work, edits):
            entered.set()
            release.wait(8)
            return []

        provider = ScriptedProvider(result)
        office = self.office(self.root, provider)
        with patch.object(specialists.WorkingCopy, "checks", hold):
            job = self.submit(office)
            try:
                self.assertTrue(entered.wait(8))
                self.assertEqual(execution_metrics(job)["currentState"], "checking")
                office.control(job["id"], "pause")
            finally:
                release.set()
        office.control(job["id"], "resume")
        wait_for(lambda: job["status"] == "done")
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(job["usage"], {"input":13, "output":5})
        self.assertEqual(job["artifacts"][0]["name"], "memo.md")
        self.assertEqual(job["files"], {"a.py":"x = 3"})
        self.assertEqual(execution_metrics(job)["firstChecks"]["pass"], 1)

    def test_manual_revision_is_distinct_from_optional_first_review(self):
        provider = ScriptedProvider(lambda *_:dict(reports(),files=[],artifacts=[]))
        office = self.office(self.root, provider)
        project = office.save_project(None, "시험", "", [], autonomy="manual")["id"]
        job = self.submit(office, project=project)
        bridge = Bridge(office)
        def review(value, previous=None):
            return bridge.request("recordReview", dict(id=job["id"], verdict=value, previous=previous))
        with self.assertRaises(ValueError):
            review("pass")
        for action in ("requestChanges", "approve"):
            wait_for(lambda: job["status"] == "awaiting")
            self.assertEqual(execution_metrics(job)["currentState"], "approval")
            stage = job["stages"][0]
            office.control(job["id"], action, "한 줄로", stage["id"], stage["approval"]["id"])
        wait_for(lambda: job["status"] == "done")
        before = office.detail(job["id"])["metrics"]
        self.assertEqual((before["userActions"], before["changeRequests"]), (2,1))
        self.assertIsNone(office.summary(job)["firstReview"])
        review("changes")
        review("changes")
        with self.assertRaises(ValueError):
            review("pass")
        self.assertEqual(office.summary(job)["firstReview"], "changes")
        review(None, "changes")
        self.assertEqual(console.execute(bridge, ["status","1"])["metrics"], before)

    def test_phase_one_result_can_be_rated_without_retiming(self):
        office = self.office(self.root, ScriptedProvider(lambda *_:dict(reports(),files=[],artifacts=[])))
        job = self.submit(office)
        wait_for(lambda: job["status"] == "done")
        with office.lock, office.db:
            old = dict(job)
            old.pop("timeline")
            office.db.execute("update jobs set body=? where id=?", (json.dumps(old),job["id"]))
        reopened = self.office(self.root, start=False)
        before = reopened.detail(job["id"])["metrics"]
        reopened.record_review(job["id"], "pass", None)
        self.assertEqual(reopened.detail(job["id"])["metrics"], before)
        self.assertNotIn("secondsByState", before)

    def test_first_file_checks_keep_the_original_failure(self):
        job = {"timeline":[]}
        execution.record_checks(job, [{"status":"fail"}, {"status":"skipped"}])
        execution.record_checks(job, [{"status":"pass"}])
        self.assertEqual(job["firstChecks"], {"fail":1, "skipped":1})
        self.assertEqual(job["checkRuns"], 2)

    def test_repeated_incomplete_output_stops_and_resumes_only_on_request(self):
        provider = ScriptedProvider(lambda *_:dict(reports("보완 필요", "changes"), files=[], artifacts=[]))
        office = self.office(self.root, provider)
        job = self.submit(office)
        wait_for(lambda: job["status"] == "blocked")
        self.assertEqual([data.get("purpose") for _,data in provider.calls], [None,None,None])
        provider.fn = lambda *_:dict(reports(), files=[], artifacts=[])
        office.control(job["id"], "resume")
        wait_for(lambda: job["status"] == "done")
        metrics = office.detail(job["id"])["metrics"]
        self.assertEqual((metrics["retries"], metrics["reworks"], metrics["userActions"]), (3,3,1))
        self.assertIn("blocked", metrics["secondsByState"])

    def test_passing_checks_do_not_approve_or_diagnose_author_changes(self):
        class Provider:
            calls = 0
            complete = False

            def specialist(inner, profile, model, effort, instructions, data, schema, stop, progress, work, external=None):
                inner.calls += 1
                self.assertIsNone(data.get("purpose"))
                self.assertIn("disposition", instructions)
                if not work.files:
                    work.save_edits([write("main.py", "value = 1\n")])
                if inner.complete:
                    self.assertEqual(work.files, {"main.py": "value = 1\n"})
                    return dict(reports(), files=[write("total.py", "total = 1\n")], artifacts=[]), {}
                return dict(reports("필수 합계가 빠졌습니다", "changes"), files=[], artifacts=[]), {}

        provider = Provider()
        office = self.office(self.root, provider)
        checks = [dict(path="main.py", check="구문 검사", status="pass", detail="")]
        with patch.object(specialists.WorkingCopy, "checks", return_value=checks):
            job = self.submit(office)
            wait_for(lambda: job["status"] in ("blocked", "done", "failed"))
        self.assertEqual(job["status"], "blocked", job["error"])
        self.assertEqual(job["firstChecks"], {"pass": 1})
        self.assertEqual(provider.calls, 3)
        self.assertEqual(job["stages"][0]["draft"]["disposition"], "changes")
        self.assertNotIn("recovery", job["stages"][0])
        self.assertEqual(execution_metrics(job)["changeRequests"], 0)
        reasons = [e["text"] for e in job["events"] if e["kind"] == "revise"]
        self.assertEqual(len(reasons), 3)
        self.assertTrue(all("주 에이전트가 추가 수정" in reason for reason in reasons))
        # Older blocked jobs may still carry a previous recovery plan.
        with office.lock:
            job["stages"][0]["recovery"] = {"status":"ready", "issue":"이전 보완"}
            office.save(job)
        provider.complete = True
        office.control(job["id"], "resume")
        wait_for(lambda: job["status"] in ("blocked", "done", "failed"))
        self.assertEqual(job["status"], "done", job["error"])
        self.assertEqual(provider.calls, 4)
        self.assertEqual(set(job["files"]), {"main.py", "total.py"})

    def test_tool_approval_excludes_wait_from_execution(self):
        office = self.office(self.root, start=False)
        job = self.submit(office)
        row = dict(id="sample", name="시험", version="1")
        office.mcp.rows[row["id"]] = row
        stage = job["stages"][0]
        stage.update(state="running", active={"token":"sample"})
        job["status"] = "running"
        office.save(job)
        stop = threading.Event()
        worker = threading.Thread(target=office.mcp.authorize, args=(job,row,"sample",{},stop))
        worker.start()
        try:
            pending = wait_for(office.mcp.approvals)[0]
            self.assertEqual(execution_metrics(job)["currentState"], "approval")
            office.mcp.decide(pending["id"], False)
            self.assertEqual(execution_metrics(job)["currentState"], "running")
            self.assertEqual(job["userActions"], 1)
            self.assertIn("approval", execution_metrics(job)["secondsByState"])
        finally:
            stop.set()
            worker.join(2)
