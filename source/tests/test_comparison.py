"""Use the real queue, conversation store and dispatch. No network or paid model."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from office import console
from office.desktop import Bridge
from office.engine import Office
from test_office import reports, write


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.start()
        self.addCleanup(lambda: self.o.close())

    def start(self):
        self.o = Office(self.home / "store", start=False)
        with patch("office.desktop.connection", return_value={}):
            self.bridge = Bridge(self.o)
        self.o.health.update(codex=dict(state="ready"), claude=dict(state="ready"))

    def send(self, **kw):
        args = dict(command="  n8n으로 자동화할 일을 제안해 줘.\n", mode="ideas", account="codex",
                    compareAccounts=["claude"], searchMode="off", mcpServers=[], messageId="compare-%06d"%len(self.o.jobs))
        return self.bridge.request("primarySend", {**args, **kw})

    def run_answers(self, fn=None):
        calls = []
        def answer(p, model, effort, rules, data, schema, *args, **kwargs):
            calls.append((p["kind"], data))
            if fn:
                return fn(p["kind"], data, schema), {}
            return "independent-"+p["kind"], {}
        deadline = time.monotonic()+10
        with patch.object(self.o.provider,"call",side_effect=answer):
            while time.monotonic()<deadline:
                with self.o.lock:
                    self.o.dispatch()
                    if not self.o.live and not any(j["status"] in ("queued","running") for j in self.o.jobs.values()):
                        break
                time.sleep(.01)
        for j in self.o.jobs.values():
            self.assertEqual(j["status"],"done",(j.get("error"),j["events"][-2:]))
        return calls

    def choose(self, thread, j):
        self.bridge.request("selectAnswer",dict(thread=thread,job=j["id"]))

    def test_independent_originals_retry_and_choice_across_reopen(self):
        first=self.send(messageId="compare-once")
        self.assertEqual(first,self.send(messageId="compare-once"))
        with self.assertRaises(ValueError):self.send(messageId="compare-once",compareAccounts=[])
        t=first["thread"]
        a,b=self.o.chat_turns(t)
        self.assertEqual(a["flow"]["batch"],b["flow"]["batch"])
        self.assertIsNot(a["files"],b["files"])
        calls=self.run_answers()
        self.assertCountEqual([k for k,d in calls],["codex","claude"])
        for kind,data in calls:
            self.assertEqual(data["command"],a["command"])
            self.assertNotIn("independent-",json.dumps(data))
        self.assertEqual(calls[0][1],calls[1][1])
        rows=self.o.conversation(t)["turns"]
        self.assertTrue(all(j["flow"]["comparison"] and not j["flow"]["chosen"] for j in rows))
        with self.assertRaisesRegex(ValueError,"선택"):self.send(thread=t,compareAccounts=[])
        self.assertEqual([j["decision"] for j in self.o.snapshot()["jobs"]],["채택 대기"]*2)
        self.choose(t,a)
        self.o.close();self.start()
        self.assertEqual(self.o.detail(a["id"])["decision"],"채택")
        self.assertEqual(self.o.detail(b["id"])["decision"],"다른 답변 채택")
        self.assertTrue(self.o.conversation(t)["turns"][0]["flow"]["chosen"])
        self.send(thread=t,account=None,compareAccounts=[],command="선택한 답으로 이어 줘")
        later=self.o.chat_turns(t)[-1]
        self.assertEqual((later["parent"],later["profileId"]),(a["id"],"codex"))
        text=json.dumps(self.run_answers())
        self.assertIn("independent-codex",text)
        self.assertNotIn("independent-claude",text)
        self.send(thread=t,mode="question",command="다시 두 가지 관점으로")
        self.run_answers()
        self.choose(t,self.o.chat_turns(t)[-1])
        self.send(thread=t,mode="question",compareAccounts=[],command="이어서")
        ids=self.o.chat_turns(t)[-1]["flow"]["history"]
        self.assertNotIn(b["id"],ids)
        self.assertIn(a["id"],ids)
        self.assertIn(later["id"],ids)

    def test_explicit_role_reaches_both_independent_requests(self):
        self.send(mode="question",workRole="practice:writer")
        calls=self.run_answers()
        self.assertCountEqual([kind for kind,_ in calls],["codex","claude"])
        for _,data in calls:
            self.assertTrue(data["workRole"]["description"])
            self.assertNotIn("independent-",json.dumps(data))
        self.assertEqual(calls[0][1]["workRole"],calls[1][1]["workRole"])

    def test_followup_drops_request_role_and_inactive_global_instructions(self):
        self.o.settings["workPreferences"]={"ideas":{"role":"practice:writer","partner":"claude"}}
        skill=self.bridge.request("writeSkill",dict(name="이전 직무",description="이전 지침",instructions="OLD_ROLE_ONLY"))["id"]
        self.bridge.request("roleSkills",dict(target="role:plan:author",skills=[skill],previous=[]))
        first=self.send(compareAccounts=[],workRole="practice:writer")
        self.assertTrue(self.run_answers()[0][1]["workRole"])
        second=self.send(thread=first["thread"],command="그 아이디어를 더 설명해 줘")
        calls=self.run_answers()
        self.assertCountEqual([kind for kind,_ in calls],["codex","claude"])
        for _,data in calls:
            self.assertFalse(data.get("workRole"))
            self.assertFalse(data.get("roleSkills"))
            self.assertNotIn("OLD_ROLE_ONLY",json.dumps(data))
        self.assertNotIn("roleSkillPack",self.o.jobs[second["job"]])

    def test_use_all_is_explicit_and_has_no_implicit_file_owner(self):
        t=self.send(mode="question")["thread"]
        calls=self.run_answers()
        self.assertEqual(len(calls),2)
        a,b=self.o.chat_turns(t)
        self.bridge.request("useAllAnswers",dict(thread=t,batch=a["id"]))
        self.assertEqual([j["decision"] for j in self.o.snapshot()["jobs"]],["모두 참고"]*2)
        self.send(thread=t,compareAccounts=[],command="두 안의 공통점을 알려 줘")
        j=self.o.chat_turns(t)[-1]
        self.assertIsNone(j["parent"])
        self.assertEqual(j["flow"]["history"],[a["id"],b["id"]])
        data=json.dumps(self.run_answers())
        for name in ("independent-codex","independent-claude"):
            self.assertIn(name,data)

    def test_cli_lists_answers_and_adopts_second(self):
        row=console.execute(self.bridge,["new","--account","codex","--compare","claude","--web","off","두 가지"])
        self.assertIn("/choose 2",row["text"])
        self.run_answers()
        console.execute(self.bridge,["choose","2"])
        self.assertTrue(self.o.conversation(row["thread"])["turns"][1]["flow"]["chosen"])

    def test_failed_sibling_keeps_success_and_can_continue(self):
        t=self.send(mode="question")["thread"]
        a,b=self.o.chat_turns(t)
        with self.o.lock:
            self.o.stop_job(b,"blocked","한도 확인 불가")
            self.o.save(b)
        with patch.object(self.o.provider,"call",return_value=("첫 번째 답변",{})):
            with self.o.lock:self.o.dispatch()
            until=time.monotonic()+5
            while self.o.live and time.monotonic()<until:time.sleep(.01)
        self.assertEqual(a["status"],"done",a["error"])
        self.choose(t,a)
        self.send(thread=t,compareAccounts=[],command="계속")
        self.assertEqual(self.o.chat_turns(t)[-1]["flow"]["history"],[a["id"]])

    def test_materials_are_distinct_and_reopen_without_merging(self):
        t=self.send(mode="document",artifactFormat="txt",command="안내문을 텍스트 파일로 만들어 줘")["thread"]
        def document(kind,data,schema):
            return dict(summary="완료",artifacts=[dict(name="notice.txt",content="문서 "+kind)])
        self.run_answers(document)
        a,b=self.o.chat_turns(t)
        self.assertTrue(a["artifacts"] and b["artifacts"])
        self.assertNotEqual(a["artifacts"][0]["data"],b["artifacts"][0]["data"])
        self.choose(t,b)
        self.o.close();self.start()
        self.assertTrue(self.o.conversation(t)["turns"][1]["flow"]["chosen"])

    def test_invalid_or_unavailable_peer_never_queues_a_partial_comparison(self):
        for options in [dict(compareAccounts=v) for v in ("claude",["codex"],["claude","claude"],["cursor"],["gemini"],["ollama"],["unknown"],[None])]+[
            dict(debateAccount="claude"),dict(isolatedReview=True),dict(support="auto"),dict(milestoneReview="final")]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.send(**options)
        self.o.health["claude"]["billingNote"]="extra usage"
        with self.assertRaises(ValueError):self.send()
        self.assertFalse(self.o.jobs)

    def test_restricted_project_not_shared(self):
        group=next(iter(self.o.save_project(None,"empty","",[])["departments"]))
        project=self.o.save_project(None,"limited","",[],{"memo.txt":"private"},file_access={"memo.txt":[group]})["id"]
        with self.assertRaisesRegex(ValueError,"열람"):
            self.send(project=project,projectFiles=["memo.txt"])
        self.assertFalse(self.o.jobs)

    def linked(self):
        folder=self.home/"source";folder.mkdir()
        (folder/"value.py").write_text("n=0\n")
        token=self.bridge.request("nativeProjectFolder",dict(path=str(folder)))["key"]
        project=self.bridge.request("projectSave",dict(name="example",folderChoice=token))["id"]
        t=self.send(project=project,mode="development",command="파이썬 소스 코드를 수정해 주세요")["thread"]
        def code(kind,data,schema):
            return dict(reports(),files=[write("value.py","n="+("1" if kind=="codex" else "2")+"\n")],artifacts=[])
        self.run_answers(code)
        return folder/"value.py",t,self.o.chat_turns(t)

    def test_two_work_copies_publish_only_selected_with_explicit_action(self):
        path,t,(a,b)=self.linked()
        self.assertEqual(path.read_text(),"n=0\n")
        self.assertEqual([j["files"]["value.py"] for j in (a,b)],["n=1\n","n=2\n"])
        self.choose(t,b)
        self.assertEqual(path.read_text(),"n=0\n")
        with self.assertRaises(ValueError):self.bridge.request("publishComparison",dict(thread=t,job=a["id"]))
        report=self.bridge.request("publishComparison",dict(thread=t,job=b["id"]))
        self.assertEqual(report["state"],"saved",report)
        self.assertEqual(path.read_text(),"n=2\n")
        self.assertEqual(self.bridge.request("publishComparison",dict(thread=t,job=b["id"])),report)

    def test_external_change_preserved(self):
        path,t,(a,b)=self.linked()
        self.choose(t,a)
        path.write_text("n=99\n")
        report=self.bridge.request("publishComparison",dict(thread=t,job=a["id"]))
        self.assertEqual(report["state"],"conflict")
        self.assertEqual(path.read_text(),"n=99\n")
