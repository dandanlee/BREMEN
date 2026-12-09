import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from office import backup, support
from office.codex_runtime import RuntimeFailure, Session
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office, simulated_turn
from office.engine import execution_metrics
from test_office import reports, wait_for, write


def contract(**changes):
    return dict(dict(scope="독립 모듈", benefit="본문과 병행", inputs="정수", interface="value",
                     readFiles=[], proposeFiles=["module.py"], acceptance="정수 반환"), **changes)


def answer(path="module.py"):
    return dict(summary="제안", checks="실행 미검증", files=[dict(path=path, content="value = 7")])


def tool(tools, name, **args):
    response = tools.call(name, args)
    if response["isError"]:
        raise AssertionError(response["text"])
    return json.loads(response["text"])


class Provider:
    def __init__(self, main, helper):
        self.observers = threading.local()
        self.main, self.helper = main, helper
        self.calls = []

    def specialist(self, profile, model, effort, instructions, data, schema, stop, progress, work, external=None):
        self.calls.append((profile["id"],model,effort,data,work,external))
        self.observers.started(dict(prompt=json.dumps(data), model=model, effort=effort, instructions=instructions))
        if schema is support.ANSWER:
            return self.helper(data, stop), dict(input=5,output=2)
        self.main(external, work, stop, data)
        return dict(reports(), files=[write("main.py","value = 1")], artifacts=[]), dict(input=10,output=3)


class SupportTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.entered = threading.Event()
        self.release = threading.Event()

    def submit(self, main, helper=None, mode="auto", limit=4):
        self.provider = Provider(main, helper or (lambda data,stop:answer()))
        self.office = Office(self.root/"office", self.provider)
        self.addCleanup(self.office.close)
        self.addCleanup(self.release.set)
        self.office.capacity = lambda:(limit,"test")
        self.params = dict(mode="development", command="원문 유지", messageId="test-support-01",
                           searchMode="off", account="codex", mcpServers=[])
        if mode is not None:
            self.params["support"] = mode
        row = Bridge(self.office).request("primarySend", self.params)
        self.job = self.office.jobs[row["job"]]
        return self.job

    def done(self):
        wait_for(lambda:self.job["status"] in ("done","failed","blocked","awaiting"))
        self.assertEqual(self.job["status"],"done",self.job.get("error"))

    def test_default_no_extra_tools_no_extra_call(self):
        job = self.submit(lambda *a:None, mode=None)
        self.done()
        self.assertEqual(job["modelCalls"],1)
        external = self.provider.calls[0][-1]
        self.assertFalse(external and "start_support" in external.entries)
        with self.assertRaises(ValueError):
            Bridge(self.office).request("primarySend",dict(self.params,support="auto"))
        with self.assertRaises(ValueError):
            Bridge(self.office).request("primarySend",dict(self.params,support="always"))

    def test_allowed_but_unused_is_one_call(self):
        self.submit(lambda ext,*a:self.assertIn("start_support",ext.entries))
        self.done()
        self.assertEqual(self.job["modelCalls"],1)
        self.assertEqual(execution_metrics(self.job)["supportTasks"],[])

    def test_codex_registration_format_and_pre_call_fallback(self):
        def main(ext, work, stop, data):
            session = Session.__new__(Session)
            session.directory, session.overrides, session.sequence = Mock(), {}, 0
            session.send = Mock()
            session.rpc = Mock(side_effect=[{"account":{"type":"chatgpt"}}, {},
                RuntimeFailure("Invalid request: dynamic tools must use either canonical or legacy format consistently"),
                {"thread":{"id":"test"}}, {}])
            session.receive = Mock(side_effect=[
                dict(method="item/completed",params=dict(threadId="test",item=dict(type="agentMessage",text="{}"))),
                dict(method="turn/completed",params=dict(threadId="test",turn=dict(status="completed")))])
            started = Mock()
            with patch("office.codex_runtime.accounts.check_codex_allowance"):
                simulated_turn(session,"model","medium","",dict(files={}),support.ANSWER,stop,Mock(),work,started,ext)
            registrations = [c.args[1]["dynamicTools"] for c in session.rpc.call_args_list if c.args[0]=="thread/start"]
            self.assertEqual(len(registrations),2)
            self.assertTrue(all(t.get("type")=="function" for t in registrations[0]))
            self.assertIn("start_support",[t["name"] for t in registrations[0]])
            self.assertEqual(registrations[1],work.tools)
            started.assert_called_once()
            self.assertEqual(started.call_args.args[0]["tools"],work.tools)
        self.submit(main)
        self.done()
        self.assertIn("등록",self.job["supportUnavailable"])

    def test_overlapping_work_snapshot_primary_integration_and_accounting(self):
        def helper(data, stop):
            self.entered.set()
            self.release.wait(4)
            return answer()
        def main(ext, work, stop, data):
            work.save_edits([write("private.py","a = 1"),write("shared.py","n = 2")])
            sid = tool(ext,"start_support",**contract(readFiles=["shared.py"]))["id"]
            self.assertTrue(self.entered.wait(3))
            self.assertEqual(tool(ext,"get_support",id=sid,action="poll")["status"],"running")
            self.assertEqual(len(self.office.live),2)
            self.assertEqual(len(self.office.snapshot()["active"]),2)
            work.save_edits([write("shared.py","n = 3")])
            self.release.set()
            result = tool(ext,"get_support",id=sid,action="wait")
            self.assertEqual(result["changedPaths"],["shared.py"])
            self.assertEqual(result["proposal"],answer())
            self.assertNotIn("module.py",work.files)
            work.save_edits([write("module.py","value = 8")])
        j = self.submit(main,helper)
        self.done()
        one,two = self.provider.calls
        self.assertEqual(one[:3],two[:3])
        self.assertEqual(two[3],dict(contract=contract(readFiles=["shared.py"]),files={"shared.py":"n = 2"}))
        self.assertEqual(two[4:],(None,None))
        self.assertEqual(j["files"]["module.py"],"value = 8")
        self.assertEqual(j["modelCalls"],2)
        self.assertEqual(j["usage"],dict(input=15,output=5))
        self.assertEqual(j["accountUsage"][one[0]],j["usage"])
        m = execution_metrics(j)
        self.assertEqual(m["peak"],2)
        self.assertEqual([c["originalMatch"] for c in m["calls"]],[True,None])
        self.assertEqual(m["calls"][1]["purpose"],"support")
        self.assertTrue(m["supportTasks"][0]["collectedAt"])
        self.assertNotIn("supportTasks",self.office.detail(j["id"]))
        self.assertEqual(self.office.conversation(j["thread"])["turns"][0]["filePaths"],sorted(j["files"]))

    def test_busy_falls_back_immediately(self):
        def main(ext,*a):
            self.assertTrue(ext.call("start_support",contract())["isError"])
        job=self.submit(main,limit=1)
        self.done()
        self.assertEqual(execution_metrics(job)["supportDeclined"],1)
        self.assertEqual(len(self.provider.calls),1)

    def test_only_primary_can_adopt_collected_new_file_once(self):
        def main(ext,work,*a):
            sid=tool(ext,"start_support",**contract())["id"]
            args=dict(id=sid,path="module.py",reason="반환값 확인")
            self.assertTrue(ext.call("adopt_support_file",args)["isError"])
            tool(ext,"get_support",id=sid,action="wait")
            self.assertTrue(ext.call("adopt_support_file",dict(args,path="other.py"))["isError"])
            tool(ext,"adopt_support_file",**args)
            self.assertTrue(ext.call("adopt_support_file",args)["isError"])
        j=self.submit(main)
        self.done()
        self.assertEqual(j["files"]["module.py"],"value = 7")
        self.assertEqual(j["supportTasks"][0]["adopted"][0]["reason"],"반환값 확인")

        self.assertEqual(execution_metrics(j)["supportTasks"][0]["comparison"],{"module.py":"same"})

    def test_adoption_and_delivery_are_distinct(self):
        def main(ext,work,*a):
            sid=tool(ext,"start_support",**contract())["id"]
            tool(ext,"get_support",id=sid,action="wait")
            tool(ext,"adopt_support_file",id=sid,path="module.py",reason="확인")
            work.save_edits([write("module.py","value = 10")])
        j=self.submit(main)
        self.done()
        row=execution_metrics(j)["supportTasks"][0]
        self.assertTrue(row["adopted"])
        self.assertEqual(row["comparison"],{"module.py":"different"})
        self.assertNotIn("content",str(row))

    def test_changed_inputs_require_manual_integration(self):
        def main(ext,work,*a):
            work.save_edits([write("input.py","n=1")])
            sid=tool(ext,"start_support",**contract(readFiles=["input.py"]))["id"]
            tool(ext,"get_support",id=sid,action="wait")
            work.save_edits([write("input.py","n=2")])
            self.assertTrue(ext.call("adopt_support_file",dict(id=sid,path="module.py",reason="확인"))["isError"])
        j=self.submit(main)
        self.done()
        self.assertNotIn("module.py",j["files"])

    def test_waiting_primary_has_priority_even_with_free_capacity(self):
        queued = []
        def main(ext,work,stop,data):
            if data["command"] == "다음 요청":
                return
            with self.office.lock:
                row = self.office.send_chat("다음 요청", mode="development", primary=True, account="codex",
                                            message_id="next-primary-001", search_mode="off", mcp_servers=[])
                queued.append(self.office.jobs[row["job"]])
                self.assertEqual(queued[0]["status"],"queued")
                self.assertLess(len(self.office.live),self.office.capacity()[0])
                result = ext.call("start_support",contract())
                self.assertTrue(result["isError"])
                self.assertIn("대기 중인 주 업무",result["text"])
        self.submit(main)
        self.done()
        wait_for(lambda:queued[0]["status"]=="done")
        self.assertEqual(len(self.provider.calls),2)
        self.assertEqual(self.job["modelCalls"],1)

    def test_ineligible_requests_keep_their_existing_tools(self):
        office = Mock(lock=threading.RLock())
        original = object()
        for kind,org,pair in [("claude",None,False),("ollama",None,False),("codex",{"profile":{}},False),
                              ("codex",None,True)]:
            with self.subTest(kind=kind,organization=bool(org),pair=pair):
                job = dict(flow=dict(support="auto",pair=pair),organization=org)
                tools, rules = support.prepare(office,"token",{},dict(kind=kind),job,None,original,{},None)
                self.assertIs(tools,original)
                self.assertEqual(rules,"")
                self.assertIn("supportUnavailable",job)

    def test_bad_contract_duplicate_overlap_limit_and_foreign_id(self):
        def main(ext,*a):
            for invalid in (contract(scope=" "),contract(readFiles=["absent"]),contract(proposeFiles=["../escape"]),
                            contract(inputs="x"*25000),{},contract(proposeFiles=["a","a"])):
                self.assertTrue(ext.call("start_support",invalid)["isError"])
            self.assertTrue(ext.call("get_support",dict(id="foreign",action="wait"))["isError"])
            first = tool(ext,"start_support",**contract())["id"]
            self.assertTrue(ext.call("start_support",contract())["isError"])
            self.assertTrue(ext.call("start_support",contract(scope="다른 모듈"))["isError"])
            tool(ext,"get_support",id=first,action="wait")
            second = tool(ext,"start_support",**contract(proposeFiles=["other.py"]))["id"]
            self.assertTrue(ext.call("start_support",contract(proposeFiles=[]))["isError"])
            self.assertEqual(tool(ext,"get_support",id=second,action="wait")["status"],"failed")
        self.submit(main)
        self.done()
        self.assertEqual(set(self.job["files"]),{"main.py"})
        self.assertNotIn("answer",self.job["supportTasks"][1])

    def test_failure_isolated_and_direct_completion(self):
        def fail(*a):
            raise RuntimeError("지원 실패")
        def main(ext,*a):
            sid = tool(ext,"start_support",**contract())["id"]
            self.assertEqual(tool(ext,"get_support",id=sid,action="wait")["status"],"failed")
        self.submit(main,fail)
        self.done()
        self.assertEqual(self.job["modelCalls"],2)

    def test_timeout_and_late_proposal_cannot_overwrite(self):
        def main(ext,*a):
            sid = tool(ext,"start_support",**contract())["id"]
            self.assertEqual(tool(ext,"get_support",id=sid,action="wait")["status"],"timeout")
        with patch.object(support,"TIMEOUT",.12):
            self.submit(main,lambda data,stop:(stop.wait(3),answer())[1])
            self.done()
        self.assertNotIn("answer",self.job["supportTasks"][0])

    def test_discard_and_parent_finish_stop_uncollected_workers(self):
        def helper(data,stop):
            self.entered.set()
            stop.wait(4)
            return answer()
        def main(ext,*a):
            sid = tool(ext,"start_support",**contract())["id"]
            self.assertTrue(self.entered.wait(2))
            tool(ext,"get_support",id=sid,action="discard")
            tool(ext,"start_support",**contract(proposeFiles=[]))
        self.submit(main,helper)
        self.done()
        wait_for(lambda:not self.office.live)
        self.assertEqual([t["status"] for t in self.job["supportTasks"]],["discarded","cancelled"])
        self.assertTrue(all("answer" not in t for t in self.job["supportTasks"]))

    def test_pause_crash_copy_resume_without_duplicate(self):
        def helper(data,stop):
            self.entered.set()
            stop.wait(4)
            return answer()
        def main(ext,work,stop,data):
            if data.get("priorSupport"):
                self.assertEqual(data["priorSupport"][0]["status"],"cancelled")
                return
            sid = tool(ext,"start_support",**contract())["id"]
            ext.call("get_support",dict(id=sid,action="wait"))
        j = self.submit(main,helper)
        self.assertTrue(self.entered.wait(3))
        restored = self.root/"restored"
        restored.mkdir()
        with self.office.lock:
            backup.write_copy(self.office.db,restored/"office.sqlite3")
        self.office.control(j["id"],"pause")
        wait_for(lambda:not self.office.live)
        self.assertEqual(j["supportTasks"][0]["status"],"cancelled")
        copy = Office(restored,self.provider,start=False)
        self.addCleanup(copy.close)
        old = copy.jobs[j["id"]]
        self.assertEqual(old["supportTasks"][0]["status"],"interrupted")
        self.assertTrue(execution_metrics(old)["partial"])
        self.office.control(j["id"],"resume")
        self.done()
        self.assertEqual(len(j["supportTasks"]),1)
        self.assertEqual(j["modelCalls"],3)

    def test_saved_turn_file_reopens_and_respects_visibility(self):
        j = self.submit(lambda *a:None,mode="off")
        self.done()
        params = dict(id=j["id"],path="main.py")
        bridge = Bridge(self.office)
        self.assertEqual(bridge.request("file",params),j["files"]["main.py"])
        with patch.object(self.office,"require_visible_thread",side_effect=ValueError("hidden")):
            with self.assertRaises(ValueError):
                bridge.request("file",params)
        with self.assertRaises(KeyError):
            bridge.request("file",dict(params,path="/tmp/main.py"))
