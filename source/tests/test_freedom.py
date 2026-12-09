"""Exercise the actual office queue and bridge. No network or paid calls."""
import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch,Mock
from office import accounts, code_scope, console, files, gpt, specialists, workflow
from office.desktop import Bridge
from office.engine import Office
from office.provider import AgentError


def reply(text="결론"):
    return dict(summary=text,report=text,disposition="pass",files=[],artifacts=[]),dict(input=1,output=1)


class Freedom(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.start()

    def start(self):
        self.o=Office(self.tmp.name,start=False)
        if not hasattr(self,"b"):self.addCleanup(lambda:self.o.close())
        with patch("office.desktop.connection",return_value={}):
            self.b=Bridge(self.o)

    def send(self,command="  두 방식의 장단점을 보고 판단해 줘.\n",**kwargs):
        opts=dict(command=command,mode="question",account="codex",searchMode="off",
                  messageId="freedom-%04d"%len(self.o.jobs))
        opts.update(kwargs)
        ref=self.b.request("primarySend",opts)
        self.assertEqual(self.b.request("primarySend",opts),ref)
        return self.o.jobs[ref["job"]]

    def run_job(self,j,fn,success=True):
        with patch.object(self.o.provider,"specialist",side_effect=fn):
            self.o.dispatch()
            until=time.monotonic()+8
            while self.o.live and time.monotonic()<until:time.sleep(.01)
            self.assertFalse(self.o.live)
        if success:self.assertEqual(j["status"],"done",j["error"])
        else:self.assertIn(j["status"],("blocked","failed","paused"),j["error"])

    def test_independent_proposals_rebuttal_then_one_owner_and_next_turn_alone(self):
        j=self.send(debateAccount="claude")
        seen=[]
        def fn(p,m,e,rules,d,schema,stop,progress,work,**tools):
            self.assertEqual(d["command"],j["command"])
            if len(seen)<4:
                self.assertFalse(p.get("publicSearch"))
                self.assertIsNone(work)
                self.assertFalse(tools)
                self.assertNotIn("debate",d)
                if len(seen)<2:self.assertNotIn("proposals",d)
                else:self.assertCountEqual([x["text"] for x in d["proposals"]],["입장0","입장1"])
                seen.append((p["id"],d["debatePhase"]))
                item={"text":"입장"+str(len(seen)-1)}
                if "proposals" in d:item["keyPoint"]="판단할 조건"
                return item,{"input":1,"output":1}
            if "debate" in d:
                self.assertEqual(p["id"],"claude")
                self.assertCountEqual([x["text"] for x in d["debate"]],["입장"+str(i) for i in range(4)])
                return dict(adopted="선택",reason="근거",notAdopted="",openQuestions=""),{"input":1}
            self.assertEqual(p["id"],"codex")
            self.assertEqual(d["adoption"]["reason"],"근거")
            return reply("검증 후 채택")
        self.run_job(j,fn)
        self.assertEqual(seen,[("codex","독립안"),("claude","독립안"),("codex","독립 평가"),("claude","독립 평가")])
        self.assertEqual(j["accountUsage"]["claude"]["input"],3)
        self.assertEqual(j["accountUsage"]["codex"]["input"],3)
        self.assertEqual(len(self.o.conversation(j["thread"])["turns"][0]["debate"]),4)
        self.assertIn("검증 후 채택",j["result"])
        k=self.send("왜 그렇게 골랐지?",thread=j["thread"])
        calls=[]
        def single(p,m,e,rules,d,*args,**kw):
            self.assertNotIn("debate",d)
            self.assertIn("검증 후 채택",str(d["conversation"]))
            calls.append(p["id"])
            return reply()
        self.run_job(k,single)
        self.assertEqual(calls,["codex"])

    def test_interrupted_exchange_reopens_without_rebilling_saved_round(self):
        j=self.send(account="claude",debateAccount="codex")
        calls=[]
        def fn(p,m,e,rules,d,*args,**kw):
            calls.append(p["id"])
            if len(calls)==2:raise AgentError("시험 중단")
            if "debate" in d:return dict(adopted="선택",reason="근거",notAdopted="",openQuestions=""),{}
            if "debatePhase" in d:
                item={"text":"저장 "+str(len(calls))}
                if "proposals" in d:item["keyPoint"]="쟁점"
                return item,{}
            return reply()
        self.run_job(j,fn,False)
        self.assertEqual(len(j["debate"]["rounds"]),1)
        ident=j["id"]
        self.o.close()
        self.start()
        j=self.o.jobs[ident]
        self.o.control(ident,"resume")
        self.run_job(j,fn)
        self.assertEqual(calls,["claude","codex","codex","claude","codex","codex","claude"])
        self.assertEqual(j["debate"]["rounds"][0]["text"],"저장 1")

    def test_debate_is_explicit_bound_to_two_allowed_accounts(self):
        for other in ("codex","gemini","chatgpt","missing"):
            with self.assertRaises(ValueError):self.send(debateAccount=other)
        j=self.send(debateAccount="claude",messageId="fixed-debate")
        with self.assertRaises(ValueError):self.send(messageId="fixed-debate")
        with self.assertRaises(ValueError):self.send(messageId="fixed-debate",account="claude",debateAccount="codex")
        j["organization"]={"profile":{"privacy":"local"}}
        from office import debate
        with self.assertRaises(ValueError):debate.check(self.o,j)

    def test_private_followup_isolated_lookup_uses_only_given_query(self):
        secret="비공개-이전-자료"
        old=self.send("처음")
        self.run_job(old,lambda *a,**k:reply(secret))
        old["files"]={"memo.txt":secret}
        old["evidence"].update(status="ready",topic=secret)
        j=self.send("위 내용과 비교해 줘",thread=old["thread"],searchMode="auto",publicQuery="공개 연간 통계")
        self.assertFalse(gpt.public_turn(j,self.o.jobs))
        def research(p,m,e,q,previous,stop,**opts):
            self.assertEqual((q,previous),("공개 연간 통계",""))
            return [],{}
        def answer(p,m,e,rules,d,*a,**k):
            self.assertIn(secret,str(d))
            self.assertFalse(p.get("publicSearch"))
            self.assertNotIn("suggestWebSearch",d)
            return reply("원문 미확인")
        with patch.object(self.o.provider,"research",side_effect=research) as lookup:
            self.run_job(j,answer)
            self.assertEqual(lookup.call_count,1)
        self.assertIn("공개 연간 통계",self.o.conversation(j["thread"])["turns"][-1]["publicQuery"])
        for cmd,mode in (("조회","off"),("검색하지 마","on"),("첨부만 참고해","auto")):
            with self.assertRaises(ValueError):self.send(cmd,searchMode=mode,publicQuery="다른 공개 자료")

    def test_edit_permission_and_compound_followups(self):
        parent=dict(editCode=False,files={"notes.md":"보고서"})
        self.assertFalse(code_scope.intent("계속해",parent))
        self.assertTrue(code_scope.intent("검토만 하지 말고 그대로 구현해 줘",parent))
        self.assertTrue(code_scope.intent("왜 그런지 설명하고 버그를 고쳐 줘",parent))
        self.assertFalse(code_scope.intent("분석을 이어서 해",dict(editCode=True)))
        self.assertTrue(self.send("이대로 진행",editPermission="write")["editCode"])
        self.assertFalse(self.send("코드 수정해 줘",editPermission="read")["editCode"])
        self.assertFalse(self.send("절대 수정하지 말고 검토만",editPermission="write")["editCode"])
        with self.assertRaises(ValueError):self.send(editPermission="unrestricted")

    def test_debate_cannot_edit_but_final_author_can_patch_and_test(self):
        j=self.send("수정해 줘",mode="development",editPermission="write",debateAccount="claude")
        j["files"]={"total.py":"value = 1\n"};j["initial"]=["total.py"]
        def fn(p,m,e,rules,d,schema,stop,progress,work,**tools):
            if "request" in d:
                self.assertEqual(p["kind"],"claude")
                self.assertIsNone(work)
                self.assertIn("value = 2",d["files"]["total.py"])
                return dict(coverage="checked",summary="확인",findings=[]),{}
            if "debate" in d:return dict(adopted="선택",reason="근거",notAdopted="",openQuestions=""),{}
            if "debatePhase" in d:
                self.assertIsNone(work);self.assertFalse(tools)
                self.assertEqual(d["files"]["total.py"],"value = 1\n")
                return ({"text":"경계 확인","keyPoint":"경계"} if "proposals" in d else {"text":"경계 확인"}),{}
            self.assertEqual(d["adoption"]["reason"],"근거")
            self.assertEqual(workflow.model_timeout(d),900)
            work.tool("replace_work_text",dict(path="total.py",changes=[dict(before="1",after="2")]))
            return reply("변경")
        self.run_job(j,fn)
        self.assertEqual(j["files"]["total.py"],"value = 2\n")
        self.assertEqual(j["provider"],"codex")

    def test_large_workspace_atomic_edits_and_boundary(self):
        source={f"unit{i}.txt":"a"*5300 for i in range(116)}
        source["big.txt"]="x"*150000+"\nunique000"
        files.check_tree(source)
        stop=threading.Event()
        saved=[]
        w=specialists.WorkingCopy(source,["big.txt"],stop,Mock(),checkpoint=lambda f,k:saved.append(k))
        many=[dict(before="unique%03d"%i,after="unique%03d"%(i+1)) for i in range(25)]
        w.tool("replace_work_text",dict(path="big.txt",changes=many))
        self.assertTrue(w.files["big.txt"].endswith("unique025"))
        self.assertEqual(saved,["big.txt"])
        with self.assertRaises(ValueError):w.tool("replace_work_text",dict(path="big.txt",changes=[dict(before="unique025",after="v"),dict(before="missing",after="v")]))
        self.assertTrue(w.files["big.txt"].endswith("unique025"))
        with self.assertRaises(ValueError):files.check_tree({"big.txt":"x"*(files.MAX_FILE+1)})
        with self.assertRaises(ValueError):files.check_tree({"../bad.py":"x"})

    def test_large_read_only_sources_are_exact_and_not_writable(self):
        text="x"*151000+"끝"
        for kind in ("codex","claude"):
            data={"command":"분석","workflow":{"primary":True},"taskId":"code","files":{"big.py":text}}
            def call(p,m,e,rules,d,schema,stop,**kw):
                key=d["files"]["big.py"]["record"]
                tools=kw["external"]
                self.assertEqual(set(tools.entries),{"read_chat_record"})
                self.assertTrue(tools.entries["read_chat_record"][1]["readOnly"])
                self.assertEqual(tools.call("read_chat_record",{"job":key,"offset":151000})["text"],"끝")
                return reply()
            with patch.object(self.o.provider,"call",side_effect=call):
                self.o.provider.specialist(self.o.profile(kind),"m","low","",data,workflow.PRIMARY_OUTPUT,threading.Event(),Mock())
            self.assertEqual(data["files"]["big.py"],text)

    def test_generic_guidance_without_topic_classifier_or_count(self):
        for text in ("강동구 식당 추천","커피 머신 비교","강동구 식당을 영어로 번역","데이터 구조의 원리"):
            j=self.send(text,searchMode="auto")
            seen=[]
            def call(p,m,e,rules,d,schema,stop,**kw):
                self.assertEqual(d,{"command":text})
                self.assertIsNone(schema)
                self.assertNotIn("상세 링크",rules)
                for word in ("식당","매장","메뉴판","가격","여행","수신자","포트","코드 작성","상호와"):
                    self.assertNotIn(word,rules)
                seen.append(rules)
                return "자유 답변",{}
            with patch.object(self.o.provider,"call",side_effect=call):
                self.o.dispatch()
                until=time.monotonic()+4
                while self.o.live and time.monotonic()<until:time.sleep(.01)
            self.assertEqual(j["status"],"done",j["error"])
            self.assertEqual(len(seen),1)

    def test_unique_link_destinations_not_estimated_entities(self):
        job={"command":"추천","evidence":{}}
        gpt.record_search(job,dict(searchCount=1,matchingPlaces=19),"[A](https://example.org/x) [B](https://example.org/x) [위험](file:///tmp/x)")
        self.assertEqual(job["nativeSearch"]["answerLinks"],["https://example.org/x"])
        self.assertNotIn("reportedMatchingPlaces",job["nativeSearch"])

    def test_subscription_catalog_order_and_custom_selection(self):
        p=self.o.profile("codex")
        options={"future-default":["low"],"gpt-6.2-sol":["low"]}
        self.assertEqual(accounts.task_model(p,accounts.MODELS["codex"],"light","low",options=options),("future-default","low"))
        custom={**accounts.MODELS["codex"],"light":"gpt-6.2-sol"}
        self.assertEqual(accounts.task_model(p,custom,"light","low",options=options),("gpt-6.2-sol","low"))

    def test_command_transport_keeps_long_korean_tail(self):
        server=console.OfficeServer(Path(self.tmp.name),self.b)
        with patch.object(console,"execute",side_effect=lambda b,args:{"tail":args[-1][-1]}):
            server.start()
            try:self.assertEqual(console.call(server.path,["길"*60000+"끝"])["tail"],"끝")
            finally:server.close()

    def test_model_can_read_authorized_project_beyond_initial_ranking(self):
        from office import chat_modes
        project={"sources":{f"doc{k}.txt":"x"*4000+f"marker{k}" for k in range(20)}}
        data={"project":project}
        tools,rules=chat_modes.prepare_references(data,None,None,"claude")
        self.assertEqual(len(data["project"]["sourceIndex"]),20)
        self.assertEqual(len(project["sources"]),20)
        self.assertIn("read_chat_record",rules)
        key=data["project"]["sourceIndex"]["doc19.txt"]["record"]
        self.assertIn("match=4000",tools.call("read_chat_record",dict(job=key,offset=0,find="marker19"))["text"])
        with self.assertRaises(ValueError):tools.call("read_chat_record",dict(job="project/private",offset=0))

    def test_explicit_read_excludes_even_new_work_files(self):
        j=self.send("메모 파일 저장",editPermission="read")
        def fn(p,m,e,rules,d,schema,stop,progress,work,**kw):
            self.assertIsNone(work)
            out,usage=reply()
            out["files"]=[dict(path="memo.md",operation="write",content="test")]
            return out,usage
        self.run_job(j,fn)
        self.assertNotIn("memo.md",j["files"])

    def test_regular_development_can_keep_saving_over_two_hours(self):
        from office.codex_runtime import TurnWindow
        seconds=workflow.model_timeout({"editingWorkCopy":True})
        self.assertEqual(seconds,900)
        self.assertEqual(workflow.model_timeout({}),300)
        with patch("office.codex_runtime.time.monotonic",return_value=0):
            clock=TurnWindow(seconds)
        for at in range(600,10801,600):
            self.assertGreater(clock.deadline,at)
            clock.checkpoint(at)
        self.assertEqual(clock.deadline,11700)
        self.assertEqual(clock.saves,18)
        self.assertLess(clock.deadline,12000)
