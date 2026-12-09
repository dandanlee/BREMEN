"""Exercise real subprocess boundaries and real jobs with synthetic accounts. No model network."""
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from office import accounts as ac, chat_modes, google_status, independent_review as review
from office.desktop import Bridge
from office.engine import Office
from office.provider import AgentError, google_result


class SubscriptionJobs(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.cli=self.root/"agy"
        self.cli.write_text("#!"+sys.executable+"\n"+(Path(__file__).parent/"fixtures/agy.py").read_text())
        self.cli.chmod(0o700)
        self.enterContext(patch.dict(os.environ,HOME=temp.name,BREMEN_FAKE_GOOGLE=temp.name,
            GOOGLE_CLOUD_PROJECT="paid",AGY_ADC_AUTH="true",GEMINI_API_KEY="secret",
            CURSOR_API_KEY="secret",GROK_BUILD_API_KEY="secret",GOOGLE_GEMINI_BASE_URL="unsafe"))
        self.enterContext(patch.object(ac,"login_binary",return_value=str(self.cli)))
        self.config()
        self.o=Office(self.root/"office",start=False)
        self.addCleanup(self.o.close)
        with patch("office.desktop.connection",return_value={}):self.b=Bridge(self.o)
        self.o.health["gemini"]=ac.inspect_profile(self.o.profile("gemini"))
        self.assertTrue(ac.eligible("gemini",self.o.health["gemini"]),self.o.health["gemini"])

    def config(self,**kw):
        (self.root/"config").write_text(json.dumps(kw))

    def sent(self):
        path=self.root/"sent"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def send(self,text="짧은 질문",**kw):
        args=dict(account="gemini",command=text,mode="question",searchMode="off",mcpServers=[],
                  messageId="included-%06d"%len(self.o.jobs))
        return self.o.jobs[self.b.request("primarySend",{**args,**kw})["job"]]

    def finish(self,j,ok=True):
        deadline=time.monotonic()+20
        while (self.o.live or j["status"] in ("queued","running")) and time.monotonic()<deadline:
            self.o.dispatch()
            time.sleep(.02)
        self.assertFalse(self.o.live)
        self.assertIn(j["status"],["done"] if ok else ["blocked","failed","paused"],j.get("error"))
        return j

    def test_live_model_list_defaults_and_free_form_followup(self):
        view=self.o.health["gemini"]
        self.assertEqual([w["remaining"] for w in view["windows"]],[80,40])
        self.assertEqual(set(ac.catalog(self.o.profile("gemini"))),{"gemini-4-neon-high","gemini-3-flash"})
        self.assertEqual(set(chat_modes.defaults(self.o)["automatic"].values()),{"gemini"})
        self.o.health.update(codex=dict(state="ready"),claude=dict(state="ready"))
        choices=chat_modes.defaults(self.o)["automatic"]
        self.assertEqual((choices["ideas"],choices["development"]),("codex","claude"))
        self.o.configure(dict(provider="codex",limit=2,taskAccounts={"web":{"primary":"gemini"}},
                              accountTasks={"gemini":{"web":dict(model="gemini-4-neon-high",effort="auto")}}))
        j=self.finish(self.send("첫 요청\n원문 유지",account=None))
        self.assertEqual(self.sent()[0]["prompt"],j["command"])
        self.assertEqual(j["sentPrompts"][0]["model"],"gemini-4-neon-high")
        self.assertEqual(j["modelCalls"],1)
        self.finish(self.send("방금 내용을 이어 줘",thread=j["thread"]))
        self.assertIn("독립적인 일반 답변",self.sent()[-1]["prompt"])
        self.assertNotIn("person@example.org",json.dumps(j))

    def test_lost_google_eligibility_never_moves_followup_to_gpt(self):
        self.config(plan="Pro")
        first=self.finish(self.send())
        self.o.health.update(gemini=dict(state="signed-out"),codex=dict(state="ready"))
        with self.assertRaises(ac.SubscriptionError):
            self.send("같은 내용으로 이어 줘",thread=first["thread"],account=None)
        self.assertEqual(len(self.sent()),1)

    def test_unknown_or_paid_google_settings_stay_locked(self):
        path=self.root/".gemini/antigravity-cli/settings.json"
        path.parent.mkdir(parents=True)
        for contents in ('{"useG1Credits":"false"}','{"useG1Credits":true}',"{"):
            path.write_text(contents)
            view=ac.inspect_profile(self.o.profile("gemini"))
            self.assertFalse(ac.eligible("gemini",view))
        self.assertFalse(self.sent())

    def test_no_dispatch_on_unverified_changed_account_or_billing(self):
        profile=self.o.profile("gemini")
        for change in (dict(plan="Enterprise"),dict(plan="Free"),dict(email=""),dict(plan=""),
                       dict(email="other@example.org"),dict(left=0),dict(left=None),dict(left=True),
                       dict(left=2),dict(old=True),dict(logout=True),dict(models="claude-other")):
            self.config(**change)
            with self.subTest(change=change),self.assertRaises(ac.SubscriptionError):
                self.o.provider.invoke(profile,"flash","auto","",{"command":"private"},None,threading.Event())
        self.config()
        with self.assertRaises(ac.SubscriptionError):ac.subscription_launch(profile,"gemini-removed")
        self.assertEqual(self.sent(),[])
        path=self.root/".gemini/antigravity-cli/settings.json"
        path.parent.mkdir(parents=True)
        for setting in (dict(gcp={"project":"paid"}),dict(modelProvider="gemini"),dict(auth=dict(type="agent-platform"))):
            path.write_text(json.dumps(setting))
            with self.assertRaises(ac.SubscriptionError):ac.subscription_launch(profile,"flash")
        path.write_text('{"useG1Credits":true}')
        with self.assertRaises(ac.SubscriptionError):ac.subscription_launch(profile,"flash")
        self.assertIs(json.loads(path.read_text())["useG1Credits"],True)
        path.write_text('{"useG1Credits":false}')
        cmd,_=ac.subscription_launch(profile,"flash")
        self.assertIs(json.loads(cmd[cmd.index("--settings")+1])["useG1Credits"],False)
        self.assertIs(json.loads(path.read_text())["useG1Credits"],False)

    def test_work_copy_and_quota_loss_between_tool_turns(self):
        j=self.finish(self.send("core.py 파일에 값을 2로 구현해 줘",mode="development"))
        self.assertEqual(j["files"]["core.py"],"value = 2\n")
        self.assertEqual(len(self.sent()),2)
        self.config(exhaust_after_tool=True)
        blocked=self.finish(self.send("core.py 파일에 값을 2로 구현해 줘",mode="development"),False)
        self.assertEqual(len(self.sent()),3)
        self.assertEqual(blocked["modelCalls"],1)
        self.assertGreaterEqual((self.root/"checks").read_text().splitlines().count("usage"),5)

    def test_queued_peer_stops_before_other_model_and_resume_rechecks(self):
        j=self.send(account="codex",debateAccount="gemini")
        self.config(email="different@example.org")
        with patch.object(self.o.provider,"specialist",side_effect=AssertionError("must not send")) as call:
            self.finish(j,False)
            self.assertEqual(j["status"],"blocked")
            self.config(left=0)
            self.o.control(j["id"],"resume")
            self.finish(j,False)
            call.assert_not_called()
        self.assertEqual(j["modelCalls"],0)
        self.assertEqual(self.sent(),[])

    def test_anonymous_debate_both_directions_and_code_review(self):
        real=self.o.provider.specialist
        def other(p,m,e,r,d,s,*args,**kw):
            if p["kind"]=="gemini":return real(p,m,e,r,d,s,*args,**kw)
            self.assertIn(p["kind"],("codex","claude"))
            if s==review.ANSWER:return dict(coverage="checked",summary="검토 완료",findings=[]),{}
            if "debate" in d:return dict(adopted="독립 선택",reason="검증",notAdopted="비용",openQuestions=""),{}
            if "proposals" in d:return dict(text="평가",keyPoint="근거"),{}
            if "debatePhase" in d:return dict(text="초안"),{}
            files=[dict(path="core.py",operation="write",content="value = 2\n")] if s else []
            return dict(report="응답",summary="",disposition="pass",files=files,artifacts=[]),{}
        with patch.object(self.o.provider,"specialist",side_effect=other):
            for lead,peer in (("gemini","codex"),("claude","gemini")):
                j=self.finish(self.send("두 방향의 장단점을 비교해 줘",mode="ideas",account=lead,debateAccount=peer))
                self.assertEqual(len(j["debate"]["rounds"]),4)
                self.assertTrue(j["debate"]["blind"])
                j=self.finish(self.send("core.py 파일에 값을 2로 구현해 줘",mode="development",account=lead,reviewAccount=peer))
                self.assertEqual(j["milestoneReviews"][-1]["crossReview"],peer)
                self.assertTrue(review.cleared(j,j["files"]))

    def test_three_independent_answers_with_google_as_peer(self):
        self.o.health.update(codex=dict(state="ready"),claude=dict(state="ready"))
        real=self.o.provider.call
        calls=[]
        def respond(p,m,e,r,d,s,*args,**kw):
            calls.append(p["kind"])
            if p["kind"]=="gemini":return real(p,m,e,r,d,s,*args,**kw)
            return "answer-"+p["kind"],{}
        a=self.send("같은 질문",account="codex",compareAccounts=["claude","gemini"])
        rows=self.o.chat_turns(a["thread"])
        self.assertEqual([j["provider"] for j in rows],["codex","claude","gemini"])
        with patch.object(self.o.provider,"call",side_effect=respond):
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                with self.o.lock:
                    self.o.dispatch()
                    if not self.o.live and all(j["status"] not in ("queued","running") for j in rows):break
                time.sleep(.02)
        self.assertEqual([j["status"] for j in rows],["done"]*3,[j["error"] for j in rows])
        self.assertEqual(len(self.sent()),1)
        self.assertEqual(self.sent()[0]["prompt"],"같은 질문")
        self.assertCountEqual(calls,["codex","claude","gemini"])
        self.assertEqual(rows[-1]["modelCalls"],1)

    def test_cursor_login_and_forged_flags_never_launch_a_turn(self):
        status=subprocess.CompletedProcess([],0,'{"isAuthenticated":true,"credits":false}',"")
        with patch("subprocess.run",return_value=status):
            view=ac.inspect_profile(dict(kind="cursor"))
            self.assertEqual(view["state"],"ready")
            self.assertFalse(view["executionReady"])
        self.o.health["cursor"]=dict(view,executionReady=True,billingNote="")
        with patch("subprocess.Popen") as launch:
            with self.assertRaises(ac.SubscriptionError):ac.subscription_launch(dict(kind="cursor"),"auto")
            with self.assertRaises(ac.SubscriptionError):self.send(account="cursor")
            with self.assertRaises(ValueError):self.send(debateAccount="cursor")
            launch.assert_not_called()
        self.assertEqual(self.sent(),[])

    def test_status_minimization_and_incomplete_stream(self):
        dest=self.root/"status"
        data=dict(product="antigravity",agent_state="initializing",email="test@example.org",plan_tier="Google AI Pro",secret="hidden")
        google_status.capture(data,dest)
        self.assertFalse(dest.exists())
        google_status.capture(dict(data,agent_state="idle"),dest)
        self.assertEqual(set(json.loads(dest.read_text())),{"plan_tier","email"})
        for events in ("", "broken", '{"event":"assistant"}', '{"event":"result","result":{"status":"ERROR"}}'):
            with self.assertRaises(AgentError):google_result(events,0)
