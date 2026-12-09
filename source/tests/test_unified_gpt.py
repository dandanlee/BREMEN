"""Exercise shipping chat dispatch without using any real subscription."""
import tempfile
import time
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from office import accounts, code_scope, gpt
from office.engine import Office
from office.desktop import Bridge


class UnifiedGPT(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.o=Office(tmp.name,start=False)
        self.addCleanup(self.o.close)
        with patch("office.desktop.connection",return_value={}):
            self.bridge=Bridge(self.o)

    def send(self,command,**kw):
        ref=self.bridge.request("primarySend",dict(command=command,mode="question",messageId="unified-%04d"%len(self.o.jobs),**kw))
        return self.o.jobs[ref["job"]]

    def run_turn(self,j,*,answer="확인한 내용",files=(),searches=0,places=0,changes=False):
        seen=[]
        @contextmanager
        def lease(profile):
            def run(model,effort,rules,data,schema,stop,progress,work,*args,**kw):
                seen.append((bool(profile.get("publicSearch")),work is not None))
                profile["searchCount"]=searches
                if schema is None:return answer,dict(input=1,output=1)
                row=dict(summary="답변",report=answer,files=list(files),artifacts=[],disposition="changes" if changes else "pass")
                if "matchingPlaces" in schema["properties"]:row["matchingPlaces"]=places
                if "webQuery" in schema["properties"]:row["webQuery"]=""
                return row,dict(input=1,output=1)
            yield Mock(run=run)
        with patch.object(self.o.provider.workers,"lease",lease):
            self.o.dispatch()
            end=time.monotonic()+4
            while self.o.live and time.monotonic()<end:time.sleep(.01)
        self.assertEqual(j["status"],"done",j["error"])
        return seen

    def test_model_can_explain_missing_local_results_in_its_own_words(self):
        j=self.send("강동구 식당 추천")
        answer="해당 지역은 확인하지 못했습니다. 다른 지역 참고 [자료](https://example.com/other)"
        self.assertEqual(self.run_turn(j,answer=answer,searches=1),[(True,False)])
        self.assertEqual(j["result"],answer)
        self.assertIn("다른 지역",j["result"])
        self.assertNotIn("reportedMatchingPlaces",j["nativeSearch"])
        self.assertEqual(self.o.conversation(j["thread"])["turns"][0]["result"],answer)

    def test_search_event_and_answer_link_are_both_required(self):
        j=self.send("강동구 식당 추천")
        self.run_turn(j,answer="[자료](https://example.com/1)",places=2)
        self.assertTrue(j["searchNotice"])
        self.assertFalse(j["nativeSearch"]["answerLinks"])
        gpt.record_search(j,dict(searchCount=1,searchRequired=True,matchingPlaces=1),"링크 없음")
        self.assertTrue(j["searchNotice"])
        gpt.record_search(j,dict(searchCount=1,searchRequired=True,matchingPlaces=1),"[출처](https://example.com/1)")
        self.assertFalse(j.get("searchNotice"))

    def test_explicit_off_and_private_inputs_disable_inline_search(self):
        j=self.send("강동구 식당 추천",searchMode="off")
        self.assertEqual(self.run_turn(j),[(False,False)])
        self.assertNotIn("nativeSearch",j)
        fresh=self.send("37과 15를 더해 줘")
        self.assertTrue(gpt.public_turn(fresh,self.o.jobs))
        for key in ("files","attached","projectContext","mcpGrants","roleSkillPack","dataSources"):
            private=dict(j,**{key:["private"]})
            for field in ("inputs","history"):
                turn=dict(fresh,flow=dict(fresh["flow"],**{field:[j["id"]]}))
                self.assertFalse(gpt.public_turn(turn,{j["id"]:private}),key)
        self.assertNotIn("식당",gpt.search_rules(fresh)[1])

    def test_document_can_be_returned_without_source_writes(self):
        j=self.send("메모를 notes.md 파일로 저장해 줘")
        writes=[dict(operation="write",path=name,content="내용") for name in ("notes.md","bad.py",".git/hooks/x.md")]
        self.assertEqual(self.run_turn(j,files=writes),[(True,False)])
        self.assertEqual(j["files"],{"notes.md":"내용"})
        self.assertEqual(code_scope.document_edits(j["command"],writes,{"NOTES.md":"기존"}),[])
        self.assertEqual(code_scope.document_edits("파일은 변경하지 말고 설명만",writes,{}),[])

    def test_empty_separate_search_returns_limited_answer(self):
        j=self.send("출처 2개로 이번 주 소식을 알려 줘",searchMode="on")
        with patch("office.gpt.public_turn",return_value=False),patch.object(self.o.provider,"research",return_value=([],{})):
            self.assertEqual(self.run_turn(j),[(False,False)])
        self.assertIn("웹 원문",self.o.conversation(j["thread"])["turns"][0]["searchNotice"])
        self.assertIn("확인한 내용",j["result"])
        self.assertEqual(j["evidence"]["status"],"unavailable")

    def test_identity_is_display_only_and_bound_to_a_verified_claude_login(self):
        import json,subprocess
        auth=dict(loggedIn=True,authMethod="claude.ai",apiProvider="firstParty",email="member@example.org",accessToken="PRIVATE")
        for provider in ("firstParty","other"):
            with patch("office.accounts.subprocess.run",return_value=subprocess.CompletedProcess([],0,json.dumps(dict(auth,apiProvider=provider)),"")):
                visible={}
                state=accounts.login_state("claude","mock",{},identity=visible)
                self.assertEqual(visible,{"email":"member@example.org"} if provider=="firstParty" else {})
                self.assertEqual(state,"ready" if provider=="firstParty" else "other-login")
        view={}
        for value in ("bad",None,"a@example.org\nsecret","<a@example.org>"):accounts.display_email(view,value)
        self.assertFalse(view)

    def test_no_silent_billing_or_identity_switch(self):
        self.o.profiles["prior"]=dict(self.o.profiles["chatgpt"],id="prior")
        with self.assertRaisesRegex(ValueError,"이전 개별"):self.send("질문",account="prior")
        with self.assertRaisesRegex(ValueError,"자동 확인"):self.bridge.request("planConfirm",{})
        with self.assertRaisesRegex(ValueError,"GPT"):self.o.save_profile(None,"chatgpt","새 연결")
        j=self.send("간단한 질문",account="claude")
        self.assertFalse(self.o.handoff_quota(j,j["stages"][0],accounts.QuotaExhausted("claude","한도","claude"),"claude","담당자"))
        self.assertEqual(j["profileId"],"claude")

    def test_edit_requests_do_not_need_role_toggle_or_exact_phrasing(self):
        parent=dict(editCode=True,files={"a.py":"pass"},status="done")
        for text in ("파이썬 함수 작성해줘. 입력은 바꾸지 말고 외부 패키지는 쓰지 마.", "기존 동작을 바꾸지 말고 버그만 고쳐줘", "파이썬 함수 작성해 줄래?", "오류를 고쳐줘", "위 결과에 예외 처리도 추가해줘", "테스트도 돌려줘"):
            self.assertTrue(code_scope.intent(text,parent),text)
        for text in ("수정하지 말고 이유 설명", "코드 작성 방법이 뭐야?", "파일을 바꾸지 말고 분석만", "do not edit the function", "강동구 식당 추천"):
            self.assertFalse(code_scope.intent(text,parent,True),text)
