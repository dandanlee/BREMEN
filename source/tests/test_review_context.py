"""Regression coverage for isolated inputs, decisions and peer source checks."""
import copy
import json
import tempfile
import time
import unittest
from unittest.mock import patch

from office import debate, independent_review as review, review_context as context
from office.desktop import Bridge
from office.engine import Office
from office.provider import AgentError

OLD="PRIVATE_OLD_PREFERENCE"
USER="REQUIRED_BY_USER"
CHOICE=dict(adopted="대안 2",reason="완료 조건",notAdopted="비용",openQuestions="수요")
OK=dict(coverage="checked",summary="검토 완료",findings=[])

class Isolated(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.o=Office(tmp.name,start=False)
        self.addCleanup(self.o.close)
        with patch("office.desktop.connection",return_value={}):
            self.b=Bridge(self.o)

    def send(self,text,**kw):
        args=dict(account="codex",command=text,mode="ideas",searchMode="off",mcpServers=[],
                  messageId="independent-%06d"%len(self.o.jobs))
        return self.o.jobs[self.b.request("primarySend",{**args,**kw})["job"]]

    def run_job(self,j,fn,success=True):
        until=time.monotonic()+9
        with patch.object(self.o.provider,"call",side_effect=fn):
            while (self.o.live or j["status"] in ("queued","running")) and time.monotonic()<until:
                self.o.dispatch()
                time.sleep(.01)
        self.assertFalse(self.o.live)
        if success:self.assertEqual(j["status"],"done",j["error"])
        else:self.assertIn(j["status"],("blocked","failed","paused"))

    def seed(self,text=OLD):
        j=self.send(USER+" 사용, 예산은 30")
        self.run_job(j,lambda *a,**kw:(text,{}))
        return j["thread"]

    def answer(self,d):
        if d.get("debatePhase")=="참조 확인":return {"passages":[]},{}
        if "debate" in d:return CHOICE,{}
        if "proposals" in d:return dict(text="평가",keyPoint="조건"),{}
        if "debatePhase" in d:return dict(text="새 제안"),{}
        return "선택을 반영한 답변",{}

    def test_each_lead_rotates_judges_and_both_aliases_independently(self):
        draws={"codex":[],"claude":[]}
        for _ in range(4):
            for lead,peer in (("codex","claude"),("claude","codex")):
                j=self.send("두 방향을 비교해 줘",account=lead,debateAccount=peer)
                calls=[]
                def model(p,m,e,r,d,*a,**kw):
                    calls.append(p["kind"])
                    return self.answer(d)
                self.run_job(j,model)
                draw=j["debate"]["blind"]
                self.assertEqual(calls,[lead,peer,lead,peer,(lead,peer)[draw["judge"]],lead])
                draws[lead].append((calls[-2],debate.alias(draw,draw["judge"])))
        for lead,peer in (("codex","claude"),("claude","codex")):
            self.assertEqual([x for x,_ in draws[lead]],[peer,lead,peer,lead])
            self.assertEqual(set(draws[lead]),{(k,a) for k in (lead,peer) for a in ("A","B")})

    def test_missing_decision_reason_does_not_delegate_selection_to_writer(self):
        j=self.send("비교해 줘",debateAccount="claude")
        calls=[]
        def model(p,m,e,r,d,*a,**kw):
            calls.append(p["kind"])
            if "debate" in d:return dict(CHOICE,reason="  "),{}
            return self.answer(d)
        self.run_job(j,model,False)
        self.assertEqual(calls,["codex","claude","codex","claude","claude"])
        self.assertNotIn("decision",j["debate"])
        self.assertEqual(len(j["debate"]["rounds"]),4)

    def test_short_long_both_leads_no_previous_answer_or_read_back(self):
        for lead,peer in (("codex","claude"),("claude","codex")):
            for padding in ("","x"*62000):
                thread=self.seed(padding+OLD)
                j=self.send("예산은 이제 10. 다시 판단해 줘",thread=thread,account=lead,debateAccount=peer)
                calls=[]
                def model(p,m,e,r,d,s,*a,external=None,**kw):
                    calls.append(p["kind"])
                    if d.get("debatePhase")=="참조 확인":
                        self.assertEqual(p["kind"],lead)
                        if padding:
                            row=d["conversation"][0]
                            self.assertIn(OLD,external.call("read_chat_record",dict(job=row["job"],offset=0,find=OLD))["text"])
                        else:self.assertIn(OLD,str(d))
                    else:
                        self.assertIn(USER,str(d))
                        self.assertIn("이제 10",d["command"])
                        self.assertNotIn(OLD,str(d)+r)
                        self.assertFalse(external)
                        if "debate" in d:
                            self.assertNotIn("workflow",d)
                            self.assertNotIn("adoption",d)
                            self.assertEqual(len(d["debate"]),4)
                        if "debatePhase" not in d:
                            self.assertEqual(d["adoption"],CHOICE)
                            self.assertNotIn("debate",d)
                    return self.answer(d)
                self.run_job(j,model)
                self.assertEqual(len(calls),7)
                self.assertEqual(self.o.conversation(thread)["turns"][-1]["blindDebate"]["decision"],CHOICE)
                follow=self.send("아까 결론은?",thread=thread)
                def normal(p,m,e,r,d,*a,**kw):
                    text=str(d)
                    if padding:
                        text=kw["external"].call("read_chat_record",dict(job=j["id"],offset=0))["text"]
                    self.assertIn("선택을 반영한 답변",text)
                    self.assertIn("완료 조건",text)
                    return "기억",{}
                self.run_job(follow,normal)

    def test_only_referenced_excerpt_in_single_read_only_review(self):
        thread=self.seed(OLD+" 1안 삭제\n2안 로컬 저장\n3안 서버")
        j=self.send("위 2안으로 하자. 독립 검토해 줘",thread=thread,isolatedReview=True)
        def model(p,m,e,r,d,s,*a,**kw):
            if s==context.PICKS:
                return dict(passages=[dict(source="1.0",userWords="위 2안으로 하자",purpose="approved",
                                           first="2안",last="로컬 저장")]),{}
            self.assertNotIn(OLD,str(d));self.assertNotIn("3안",str(d))
            self.assertIn("2안 로컬 저장",str(d));self.assertIn(USER,str(d))
            self.assertFalse(kw["runtime"][1]);self.assertFalse(kw["external"])
            return "검토",{}
        self.run_job(j,model)
        self.assertFalse(j["editCode"])
        self.assertNotIn("debate",j)
        with self.assertRaises(ValueError):self.send("작업",isolatedReview=True,editPermission="write")

    def test_bad_pointers_do_not_expose_whole_text(self):
        packet,sources=context.material(dict(command="2안",project=dict(relatedConversations=[OLD],instructions=USER),
            conversation=[dict(job="id",number=2,user="첫 요청",assistant=OLD)]),{})
        self.assertNotIn(OLD,str(packet))
        for changes in (dict(source="3.0"),dict(userWords="첫 요청"),dict(last="없는 문구")):
            pick=dict(source="2.0",purpose="subject",first="*",last="*",userWords="2안")
            with self.assertRaises(AgentError):context.resolve(copy.deepcopy(packet),sources,dict(passages=[{**pick,**changes}]),str)
        with self.assertRaises(AgentError):context.excerpt("하나 하나 둘","하나","둘")

    def test_writer_restart_reuses_decision_without_replaying_readers(self):
        thread=self.seed()
        j=self.send("다시 판단",thread=thread,debateAccount="claude")
        def first(p,m,e,r,d,*a,**kw):
            if "adoption" in d:raise AgentError("중단")
            return self.answer(d)
        self.run_job(j,first,False)
        self.assertEqual(j["debate"]["decision"],CHOICE)
        self.o.control(j["id"],"resume")
        seen=[]
        def last(p,m,e,r,d,*a,**kw):
            seen.append(p["kind"])
            self.assertEqual(d["adoption"],CHOICE)
            return "완료",{}
        self.run_job(j,last)
        self.assertEqual(seen,["codex"])

    def test_peer_repairs_and_verifies_final_copy_in_both_directions(self):
        for lead,other in (("codex","claude"),("claude","codex")):
            thread=self.seed()
            j=self.send("값을 2로 수정해 줘",mode="development",thread=thread,account=lead,debateAccount=other)
            reviews=[]
            def model(p,m,e,r,d,s,*a,**kw):
                if "debatePhase" in d:return self.answer(d)
                if s==review.ANSWER:
                    self.assertEqual(p["kind"],other)
                    self.assertFalse(kw.get("external"))
                    self.assertFalse(kw.get("runtime") and kw["runtime"][1])
                    self.assertIn(USER,str(d["requirements"]))
                    self.assertNotIn(OLD,str(d));self.assertNotIn("adoption",d)
                    self.assertNotIn("REPAIR_ONLY",str(d))
                    reviews.append(copy.deepcopy(d))
                    if d["files"]["core.py"]=="v=1":
                        return dict(OK,findings=[dict(path="core.py",severity="Major",recordLoss="notEstablished",
                                                       evidence="값이 1",action="REPAIR_ONLY")]),dict(input=23)
                    return OK,dict(input=23)
                self.assertEqual(p["kind"],lead)
                self.assertEqual(d["adoption"],CHOICE)
                if reviews:self.assertIn("REPAIR_ONLY",str(d))
                edit=dict(path="core.py",operation="write",content="v=2" if reviews else "v=1")
                return dict(summary="저장",report="저장",disposition="pass",files=[edit],artifacts=[]),{}
            self.run_job(j,model)
            self.assertEqual([x["files"]["core.py"] for x in reviews],["v=1","v=2"])
            self.assertNotIn("recheck",reviews[0])
            self.assertEqual(reviews[1]["recheck"],dict(submission=2,added=[],removed=[],modified=["core.py"]))
            self.assertEqual(j["accountUsage"][other]["input"],46)
            self.assertEqual([x["decision"] for x in j["milestoneReviews"]],["hold","allow"])
            self.assertTrue(review.cleared(j,j["files"]))
            self.assertFalse(review.cleared(j,dict(j["files"],extra="changed")))
            j["reviewRequirements"]["updates"]=["새 조건"]
            self.assertFalse(review.cleared(j,j["files"]))

    def test_peer_missing_or_inconclusive_never_self_certifies(self):
        for other in ("codex","missing","gemini"):
            with self.assertRaises(ValueError):
                self.send("앱을 구현해 줘",mode="development",reviewAccount=other)
        j=self.send("값을 2로 수정해 줘",mode="development",reviewAccount="claude")
        def model(p,m,e,r,d,s,*a,**kw):
            if s==review.ANSWER:
                self.assertEqual(p["kind"],"claude")
                return dict(OK,coverage="insufficient"),{}
            return dict(summary="저장",report="저장",disposition="pass",
                        files=[dict(path="core.py",operation="write",content="v=2")],artifacts=[]),{}
        self.run_job(j,model,False)
        self.assertEqual(j["status"],"blocked")
        self.assertFalse(j["files"])
        self.assertNotIn("debate",j)

    def test_deleted_history_revokes_cross_review(self):
        thread=self.seed()
        j=self.send("값을 2로 수정해 줘",mode="development",thread=thread,reviewAccount="claude")
        with patch.object(self.o,"thread_deleted",return_value=True):
            with self.assertRaises(ValueError):debate.check(self.o,j)
