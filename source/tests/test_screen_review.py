import base64
import json
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from office import screen_review as screens
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office, simulated_turn
from test_independent_review import Provider, verdict
from test_office import wait_for, write

PLAN=dict(goal="담당자가 월말 집계를 찾는다",decisions="목록에서 검색",assumptions="데모만",
          scenes=[dict(title="찾기",action="월말 검색",expected="한 행")],
          html="<html><body>private-design-unique</body></html>")

def image(w,h):
    def chunk(t,d):
        return struct.pack(">I",len(d))+t+d+struct.pack(">I",zlib.crc32(t+d))
    raw=(b"\x89PNG\r\n\x1a\n"+chunk(b'IHDR',struct.pack(">IIBBBBB",w,h,8,0,0,0,0))
         +chunk(b'IDAT',zlib.compress(bytes((w+1)*h)))+chunk(b'IEND',b''))
    return base64.b64encode(raw).decode()

class ScreenReviewTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.provider=Provider(self.author,lambda *a:verdict())
        self.office=Office(Path(tmp.name),self.provider)
        self.addCleanup(self.office.close)
        self.api=Bridge(self.office).request
        self.params=dict(mode="development",command="  월말 화면 구현  ",messageId="test-screen-first",
                         searchMode="off",account="codex",mcpServers=[],screenPlan="on")

    def author(self,work,ext,stop,data):
        self.assertFalse(ext.call("save_screen_plan",PLAN)["isError"])
        self.assertFalse(ext.call("save_screen_plan",PLAN)["isError"])
        self.assertTrue(ext.call("save_screen_plan",dict(PLAN,goal="변경"))["isError"])
        return [write("core.py","n=1")]

    def run_job(self,**kw):
        r=self.api("primarySend",dict(self.params,**kw))
        self.j=self.office.jobs[r["job"]]
        wait_for(lambda:self.j["status"] not in ("queued","running"))
        self.assertEqual(self.j["status"],"done",self.j.get("error"))
        wait_for(lambda:not self.office.live)
        return self.j

    def call(self,op,**p):
        return self.api(op,dict(dict(id=self.j["id"],revision=self.j["screenBoard"]["revision"]),**p))

    def store(self,kind,w=320,**p):
        return self.call("screenStore",**dict(dict(kind=kind,width=w,height=240,image=image(w,240),origin="http://127.0.0.1:8000"),**p))

    def test_default_does_not_register_tool_or_change_original(self):
        self.provider.primary=lambda *a:[write("core.py","n=2")]
        j=self.run_job(screenPlan="off")
        self.assertEqual(j["command"],self.params["command"])
        self.assertEqual(j["modelCalls"],1)
        self.assertFalse(self.provider.calls[0][-1])
        self.assertNotIn("screenBoard",j)
        with self.assertRaises(ValueError):self.api("primarySend",self.params)

    def test_missing_is_explicit_and_never_blocks(self):
        self.provider.primary=lambda *a:[write("core.py","n=2")]
        j=self.run_job()
        self.assertEqual(screens.public(j)["state"],"missing")
        self.assertIn("미검증",j["developmentHandoff"]["content"])

    def test_invalid_inputs(self):
        for p in [dict(PLAN,html="<div>only</div>"),dict(PLAN,scenes=[]),dict(PLAN,scenes=PLAN["scenes"]*2),dict(PLAN,goal=" ")]:
            with self.assertRaises(ValueError):screens.validate(p)
        for kw in [dict(account="ollama"),dict(screenPlan="yes"),dict(compare=True)]:
            with self.assertRaises(ValueError):self.api("primarySend",dict(self.params,**kw))
        self.assertFalse(self.office.jobs)

    def test_frozen_lightweight_private_and_explicit_observation(self):
        j=self.run_job()
        self.assertTrue(j["screenBoard"]["early"])
        self.assertEqual(self.call("screenPrototype")["html"],PLAN["html"])
        self.assertTrue(self.provider.calls[0][-1].call("save_screen_plan",PLAN)["isError"])
        with self.assertRaises(ValueError):self.call("screenVerdict",verdict="pass",note="확인")
        self.store("prototype")
        self.store("actual")
        self.assertEqual(screens.public(j)["state"],"pending")
        for obj in [self.office.snapshot(),self.office.conversation(j["thread"]),self.office.detail(j["id"])]:
            self.assertNotIn("private-design-unique",json.dumps(obj))
            self.assertNotIn(image(320,240),json.dumps(obj))
        with self.assertRaises(ValueError):self.call("screenVerdict",verdict="pass",note=" ")
        self.call("screenVerdict",verdict="pass",note="한 행 확인")
        self.assertEqual(screens.public(j)["state"],"checked")
        self.assertIn("한 행 확인",j["developmentHandoff"]["content"])
        self.assertFalse(j.get("firstReview"))
        self.assertEqual(j["modelCalls"],1)
        self.store("actual")
        self.assertEqual(screens.public(j)["state"],"pending")
        self.assertEqual(self.call("screenInfo")["row"]["history"][0]["note"],"한 행 확인")

    def test_mismatch_stale_source_and_concurrent_edits(self):
        j=self.run_job()
        for p in [dict(origin="https://example.org"),dict(origin="http://localhost:1234/?a"),dict(image=image(321,240)),dict(image=image(320,240)[:-4]),dict(index=-1)]:
            with self.assertRaises(ValueError):self.store("actual",**p)
        self.store("prototype")
        with self.assertRaises(ValueError):self.store("actual",revision=0)
        self.store("actual",450)
        with self.assertRaises(ValueError):self.call("screenVerdict",verdict="pass",note="크기 다름")
        self.call("screenVerdict",verdict="changes",note="잘림")
        self.assertEqual(screens.public(j)["failed"],1)
        handoff="\n".join(screens.handoff(j))
        self.assertIn("새 실행 화면",handoff)
        self.assertNotIn("다시 켜",handoff)
        self.store("actual")
        self.call("screenVerdict",verdict="pass",note="같은 크기")
        j["files"]["core.py"]="n=3"
        self.assertEqual(screens.public(j)["passed"],0)
        self.assertEqual(screens.summary(j)["scenes"][0]["verdict"],"unverified")
        with self.assertRaises(ValueError):self.call("screenVerdict",verdict="pass",note="재확인 필요")

    def test_same_branch_keeps_original_without_inheriting_verdict(self):
        old=self.run_job()
        self.store("prototype");self.store("actual")
        self.call("screenVerdict",verdict="changes",note="검색 누락")
        self.provider.primary=lambda *a:[write("core.py","n=2")]
        new=self.run_job(thread=old["thread"],messageId="test-screen-second",command="검색을 추가해 줘")
        self.assertEqual(new["screenBoard"]["digest"],old["screenBoard"]["digest"])
        self.assertEqual(screens.public(new)["state"],"pending")
        self.assertEqual(set(self.call("screenInfo")["row"]),{"prototype"})
        data=self.provider.calls[-1][3]
        self.assertIn("검색 누락",str(data["previousScreenObservations"]))
        self.assertNotIn(image(320,240),str(data))
        self.assertEqual(screens.public(old)["failed"],1)

    def test_late_design_and_deleted_thread(self):
        def late(work,ext,stop,data):
            work.save_edits([write("core.py","n=1")])
            self.author(work,ext,stop,data)
        self.provider.primary=late
        j=self.run_job()
        self.assertFalse(screens.public(j)["early"])
        self.office.manage_thread(j["thread"],"delete")
        with self.assertRaises(ValueError):self.call("screenInfo")

    def test_independent_review_receives_only_source_and_has_its_own_result(self):
        j=self.run_job(support="auto",milestoneReview="on")
        self.assertEqual(j["modelCalls"],2)
        self.assertEqual(j["milestoneReviews"][0]["decision"],"allow")
        self.assertEqual(screens.public(j)["state"],"pending")
        review_input=self.provider.calls[-1][3]
        self.assertEqual(set(review_input),{"request","milestone","files"})
        self.assertNotIn("private-design-unique",str(review_input))

    def test_intermediate_turn_and_separate_conversation(self):
        old=self.run_job()
        self.provider.primary=lambda *a:[write("core.py","n=2")]
        middle=self.run_job(thread=old["thread"],messageId="screen-middle",screenPlan="off",command="한 줄 수정")
        self.assertNotIn("screenBoard",middle)
        last=self.run_job(thread=old["thread"],messageId="screen-next",command="다시 화면 확인")
        self.assertEqual(last["screenBoard"]["origin"],old["number"])
        other=self.run_job(messageId="screen-other",command="별개 작업")
        self.assertNotIn("screenBoard",other)
        self.assertNotIn("screenBaseline",self.provider.calls[-1][3])

    def test_small_replacements_are_atomic_scoped_and_durable(self):
        from office.specialists import WorkingCopy
        from threading import Event
        from unittest.mock import Mock
        stop=Event()
        checkpoint=Mock()
        work=WorkingCopy({"ui.js":"aaa\nlet n=1;","other.js":"abc"},["ui.js"],stop,Mock(),checkpoint=checkpoint)
        name="replace_work_text"
        def edit(*pairs,path="ui.js"):
            return work.tool(name,dict(path=path,changes=[dict(before=a,after=b) for a,b in pairs]))
        from office.files import MAX_FILE
        reader=WorkingCopy(dict(work.files),[],stop,Mock())
        self.assertNotIn(name,[t["name"] for t in reader.tools])
        with self.assertRaises(ValueError):reader.tool(name,{})
        self.assertIn(name,[t["name"] for t in work.tools])
        for pairs in [[],[("aa","x")],[("","x")],[("n=1","n=2"),("missing","x")],[("n=1","x"*(MAX_FILE+1))]]:
            with self.assertRaises(ValueError):edit(*pairs)
        with self.assertRaises(ValueError):edit(("abc","def"),path="other.js")
        self.assertEqual(work.files["ui.js"],"aaa\nlet n=1;")
        checkpoint.assert_not_called()
        edit(("n=1","n=2"),("let n=2","const n=3"))
        self.assertEqual(work.files["ui.js"],"aaa\nconst n=3;")
        edit(("n=3","n=3"))
        checkpoint.assert_called_once()
        self.assertEqual(work.saved_revision,1)
        stop.set()
        with self.assertRaises(ValueError):edit(("n=3","n=4"))

    def test_followup_saves_partial_edit_without_replacing_baseline(self):
        old=self.run_job()
        def revise(work,ext,stop,data):
            work.tool("replace_work_text",dict(path="core.py",changes=[dict(before="n=1",after="n=7")]))
        self.provider.primary=revise
        j=self.run_job(thread=old["thread"],messageId="screen-partial",command="값을 바꿔 줘")
        self.assertEqual(j["files"]["core.py"],"n=7")
        self.assertEqual(old["files"]["core.py"],"n=1")
        self.assertEqual(j["screenBoard"]["digest"],old["screenBoard"]["digest"])
        self.assertTrue(j["firstFileAt"])

    def test_first_saved_plan_renews_time_once_without_faking_first_file(self):
        from unittest.mock import Mock,patch
        from office.codex_runtime import Session
        from office.specialists import WorkingCopy
        from office import workflow
        session=Session.__new__(Session)
        session.directory=Mock(name="directory")
        session.overrides={}
        session.sequence=0
        session.send=Mock()
        session.rpc=Mock(side_effect=[{"account":{"type":"chatgpt"}},{},{"thread":{"id":"t"}},{}])
        work=WorkingCopy({},[],Mock(),Mock(),checkpoint=Mock(),base={})
        ext=Mock(spec=["specs","entries","call","has_references"])
        ext.specs=[screens.SPEC]
        ext.entries={"save_screen_plan":(None,{})}
        ext.has_references=False
        def save(*args):
            work.screen_plan_saved=True
            return dict(text="saved",isError=False)
        ext.call.side_effect=save
        tool=dict(threadId="t",tool="save_screen_plan",arguments=PLAN)
        messages=iter([dict(id=n,method="item/tool/call",params=tool) for n in (1,2)]+[
            dict(method="item/completed",params=dict(threadId="t",item=dict(type="agentMessage",text="{}"))),
            dict(method="turn/completed",params=dict(threadId="t",turn=dict(status="completed")))])
        deadlines=[]
        def receive(deadline,stop,turn):
            deadlines.append(deadline)
            return next(messages)
        session.receive=receive
        with patch("office.codex_runtime.accounts.check_codex_allowance"),patch("office.codex_runtime.time.monotonic",side_effect=[0,99,100,190,191]):
            simulated_turn(session,"model","medium","",{"files":{}},workflow.REPORT,Mock(),Mock(),work,external=ext)
        self.assertEqual(deadlines,[300,400,401,401])
        self.assertEqual(work.saved_revision,0)
        self.assertFalse(work.files)
