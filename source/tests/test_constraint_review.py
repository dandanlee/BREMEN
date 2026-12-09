"""Behavior at the request, execution and saved-answer boundaries. No live accounts."""
from contextlib import contextmanager
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock,patch

from office import gpt,quality,retrieval as rt,roles
from office.desktop import Bridge
from office.engine import Office


class ConstraintReview(unittest.TestCase):
    def setUp(self):
        self.root=tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.o=Office(self.root.name,start=False)
        self.addCleanup(self.o.close)
        with patch("office.desktop.connection",return_value={}):
            self.b=Bridge(self.o)

    def send(self,text,**kwargs):
        options=dict(command=text,mode="question",account="codex",messageId="constraint-%04d"%len(self.o.jobs))
        options.update(kwargs)
        ref=self.b.request("primarySend",options)
        return self.o.jobs[ref["job"]]

    def run_answer(self,j,answer="답변",count=0,places=-1):
        calls=[]
        @contextmanager
        def lease(profile):
            def reply(model,effort,rules,data,schema,stop,progress,work,*args,**kwargs):
                calls.append((rules,data,work,bool(profile.get("publicSearch"))))
                profile["searchCount"]=count
                if work:
                    self.assertIsNotNone(schema)
                    return dict(summary="개발",report=answer,files=[],artifacts=[],disposition="pass"),{}
                self.assertIsNone(schema)
                return answer,{}
            yield Mock(run=reply)
        with patch.object(self.o.provider.workers,"lease",lease):
            self.o.dispatch()
            end=time.monotonic()+5
            while self.o.live and time.monotonic()<end:time.sleep(.01)
        self.assertEqual(j["status"],"done",j["error"])
        self.assertEqual(len(calls),1)
        return calls[0]

    def test_question_has_no_mail_server_split_or_fake_development_record(self):
        j=self.send("상단 메뉴의 뜻을 설명해 줘.")
        rules,data,work,_=self.run_answer(j)
        self.assertNotIn("department",data)
        self.assertNotIn("분업과 인계",[r["name"] for r in data.get("recommendedSkills",[])])
        self.assertNotIn("developmentHandoff",j)
        self.assertNotIn("handoffName",self.o.conversation(j["thread"])["turns"][-1])
        self.assertIsNone(work)
        for phrase in ("수신자","포트","매장","runner_error","직접 수정할 수 있다","요청 범위 밖의 미검증"):
            self.assertNotIn(phrase,rules)

    def test_requested_nine_and_all_menu_links_survive_save_and_reopen(self):
        command="강동구 식당 9곳을 각각 메뉴 세 가지와 함께 추천해 줘"
        j=self.send(command)
        answer="\n".join(f"- [가게{i}](https://example.org/shop/{i}) · 메뉴 가, 나, 다" for i in range(9))
        rules,data,_,web=self.run_answer(j,answer,1,9)
        self.assertTrue(web)
        self.assertEqual(data["command"],command)
        self.assertNotIn("상세 링크",rules)
        self.assertNotIn("식당",rules)
        for old in ("2~4곳","1~2개","금액과 할인 정보를 생략","서로 다른 상세 주소","한 번 더 좁혀"):
            self.assertNotIn(old,rules)
        self.assertEqual(j["result"],answer)
        self.assertEqual(len(j["nativeSearch"]["answerLinks"]),9)
        self.assertNotIn("reportedMatchingPlaces",j["nativeSearch"])
        turn=self.o.conversation(j["thread"])["turns"][-1]
        self.assertEqual(len(turn["evidence"]["answerLinks"]),9)
        for key,url in turn["evidence"]["answerLinks"].items():
            self.assertEqual(self.b.request("openSource",dict(id=j["id"],link=key)),url)
        import sqlite3,json
        with sqlite3.connect((Path(self.root.name)/"office.sqlite3").resolve().as_uri()+"?mode=ro",uri=True) as db:
            self.assertEqual(json.loads(db.execute("select body from jobs where id=?",(j["id"],)).fetchone()[0])["result"],answer)

    def test_non_place_task_needs_no_search_or_zero_match_warning(self):
        j=self.send("식당 홍보 문구를 영어로 써 줘")
        rules,_,_,_=self.run_answer(j,"Welcome to dinner.")
        self.assertNotIn("반드시 검색",rules)
        self.assertFalse(j.get("searchNotice"))
        self.assertFalse(j["nativeSearch"]["required"])
        self.assertNotIn("reportedMatchingPlaces",j["nativeSearch"])

    def test_explicit_search_and_source_shortfall_remain_visible(self):
        j=self.send("비교해 줘",searchMode="on")
        self.run_answer(j)
        self.assertTrue(j["searchNotice"])
        self.assertTrue(gpt.search_rules(dict(command="웹에서 찾아 줘",evidence=dict(status="auto")))[0])
        self.assertEqual(rt.source_range("서로 다른 출처 9개"),(9,9))

    def test_long_request_selection_and_optional_conditions_are_not_cut(self):
        text="  "+("긴 요청입니다. "*2000)+"마지막 조건 유지  "
        rows=[f"조건 {i} "+("자"*340) for i in range(18)]
        names=[f"f{i}.md" for i in range(19)]
        self.assertEqual(quality.requirements(dict(requiredFiles=names))["requiredFiles"],names)
        j=self.send(text,delivery=dict(criteria=rows))
        rules,data,_,_=self.run_answer(j)
        self.assertEqual(data["command"],text)
        self.assertEqual(data["deliveryRequirements"]["criteria"],rows)
        self.o.select_answer(j["thread"],j["id"],text)
        self.assertEqual(self.o.thread_state[j["thread"]]["selection"]["note"],text.strip())

    def test_project_and_custom_role_instructions_keep_the_end(self):
        text="프로젝트 지침 "*1800+"끝"
        pid=self.o.save_project(None,"새 프로젝트",text,[])["id"]
        self.assertEqual(self.o.projects[pid]["instructions"],text)
        roles.save_profile(self.o,None,"긴 지침",text,None)
        self.assertIn(text,[x["description"] for x in self.o.work_profiles.values()])

    def test_parked_question_can_be_followed_without_resuming_it(self):
        for status in ("paused","blocked"):
            j=self.send("먼저 확인할 질문")
            j["status"]=status
            k=self.send("지금은 다른 질문",thread=j["thread"])
            self.assertEqual(j["status"],status)
            self.assertEqual(k["flow"]["pending"][0]["status"],status)
            with self.assertRaises(ValueError):self.o.control(j["id"],"resume")
            k["status"]="cancelled"

    def test_active_approval_work_files_and_external_actions_still_hold_the_thread(self):
        for state,attrs in (("queued",{}),("running",{}),("awaiting",{}),("blocked",{"mcpEffects":[{}]}),
                            ("paused",{"files":{"a.py":"x"}}),("blocked",{"editCode":True})):
            j=self.send("기다리는 업무")
            j.update(status=state,**attrs)
            with self.assertRaises(ValueError):self.send("후속",thread=j["thread"])

    def test_earlier_private_input_and_search_off_exclude_direct_search(self):
        j=self.send("자료",account="claude")
        self.assertTrue(gpt.public_turn(j,self.o.jobs))
        j.update(status="failed",attached=["비공개.txt"])
        k=self.send("이어서",thread=j["thread"],account="claude")
        self.assertFalse(gpt.public_turn(k,self.o.jobs))
        off=self.send("식당 추천",searchMode="off",account="claude")
        self.assertFalse(gpt.public_turn(off,self.o.jobs))

    def test_real_app_still_gets_recovery_checks_and_handoff(self):
        j=self.send("메일 발송 웹 앱을 개발해 줘",mode="development",searchMode="off")
        self.assertTrue(j["editCode"])
        self.assertIn("developmentHandoff",j)
        rules,_,work,_=self.run_answer(j)
        self.assertIn("실제 사용 경로",rules)
        self.assertIn("반복하지 않는다",rules)
        self.assertIsNotNone(work)

    def test_claude_public_nonrestaurant_can_search_without_an_extra_author(self):
        j=self.send("전시 일정 찾아 줘",account="claude")
        seen=[]
        def answer(profile,model,effort,instructions,data,schema,stop,progress,work,*args,**kwargs):
            seen.append((profile.get("publicSearch"),work))
            profile["searchCount"]=0
            profile["fetchCount"]=1
            return dict(summary="일정",report="[안내](https://example.org/calendar)",files=[],artifacts=[],disposition="pass"),{}
        with patch.object(self.o.provider,"specialist",side_effect=answer),patch.object(self.o.provider,"research",side_effect=AssertionError("separate search")):
            self.o.dispatch()
            end=time.monotonic()+4
            while self.o.live and time.monotonic()<end:time.sleep(.01)
        self.assertEqual(seen,[(True,None)])
        self.assertEqual(j["status"],"done",j["error"])
        self.assertEqual(j["nativeSearch"]["answerLinks"],["https://example.org/calendar"])
