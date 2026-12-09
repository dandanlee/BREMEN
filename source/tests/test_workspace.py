import datetime as dt
import json
import os
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from office import accounts, retrieval, workflow as wf
from office.console import execute
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.files import import_sources
from office.provider import ModelProvider, collect_search
from test_office import ScriptedProvider, approve, reports, route, wait_for, work


class WorkspaceTests(unittest.TestCase):
    def test_dock_orders_survive_reopen_and_preserve_members(self):
        with tempfile.TemporaryDirectory() as directory:
            o=Office(directory,start=False)
            b=Bridge.__new__(Bridge)
            b.office=o
            try:
                original=o.snapshot()["dockLayout"]
                expected={kind:list(reversed(original[kind])) for kind in ("cards","rooms","workRooms")}
                for kind,items in expected.items():
                    self.assertEqual(b.request("dockOrder",dict(kind=kind,order=items)),items)
                    with self.assertRaises(ValueError):
                        b.request("dockOrder",dict(kind=kind,order=[items[0]]*len(items)))
                for card in ("staff","hardware","floor"):
                    self.assertTrue(b.request("dockCollapsed",dict(card=card,collapsed=True)))
                self.assertFalse(b.request("dockCollapsed",dict(card="hardware",collapsed=False)))
                expected["collapsed"]=["staff","floor"]
                with self.assertRaises(ValueError):
                    b.request("dockOrder",dict(kind="collapsed",order=[]))
                self.assertEqual(o.snapshot()["dockLayout"],expected)
            finally:
                o.close()
            reopened=Office(directory,start=False)
            try:
                self.assertEqual(reopened.snapshot()["dockLayout"],expected)
                self.assertEqual(reopened.snapshot()["groupOrder"],list(wf.DEPARTMENTS))
            finally:
                reopened.close()

    def test_saved_layout_moves_resources_and_retires_worker_card(self):
        with tempfile.TemporaryDirectory() as directory:
            o=Office(directory,start=False)
            try:
                o.dock_layout.update(cards=["quota","capacity","workers","hardware","floor","staff"],
                                     collapsed=["workers","quota","staff","hardware"])
                o.save(meta="dock_layout")
            finally:
                o.close()
            o=Office(directory,start=False)
            try:
                layout=o.snapshot()["dockLayout"]
                self.assertEqual(layout["cards"],["capacity","floor","staff"])
                self.assertEqual(set(layout["collapsed"]),{"staff","hardware","quota"})
                for card in ("hardware","quota"):
                    self.assertFalse(o.set_dock_collapsed(card,False))
                with self.assertRaises(ValueError):o.set_dock_collapsed("workers",True)
                o.set_dock_order("cards",["floor","staff","capacity"])
            finally:
                o.close()

    def test_overview_uses_selected_specialist_and_short_follow_up_stays_light(self):
        def model(d,schema,stop):
            if schema is wf.ROUTE:
                return route(tier="light")
            if schema is wf.REVIEW:
                return approve()
            return dict(summary="기능",report="입력으로 생성되는 결과와 예시 [W1]",disposition="pass")
        o,p,_=self.office(model)
        models={**accounts.MODELS["codex"],"standard":"gpt-5.6-sol"}
        o.configure(dict(provider="codex",limit=4,models=models,efforts=dict(light="low",standard="medium",advanced="high")))
        lookups=[]
        def research(profile,model,effort,query,previous,stop,overview=False):
            lookups.append((model,effort,overview))
            return retrieval.web_sources([dict(url="https://example.org/guide",title="가이드",text="원문 근거")]),{}
        p.research=research
        sent=o.send_chat("분석 도구 기능 설명해줘",message_id="overview-standard-1",search_mode="on")
        wait_for(lambda:o.detail(sent["job"])["status"]=="done")
        job=o.detail(sent["job"])
        self.assertEqual(lookups,[("gpt-5.6-sol","medium",True)])
        self.assertEqual([s["id"] for s in job["stages"]],["dispatch","expert-answer"])
        self.assertEqual([(h["phase"],h["model"],h["effort"]) for h in job["stages"][1]["history"]],
                         [("author","gpt-5.6-sol","medium")])
        turn=o.conversation(sent["thread"])["turns"][0]
        self.assertEqual((turn["authorModel"],turn["authorEffort"]),("gpt-5.6-sol","medium"))
        direct=o.send_chat("그 기능 이름만 한 줄로",thread=sent["thread"],message_id="overview-short-2",search_mode="off")
        wait_for(lambda:o.detail(direct["job"])["status"]=="done")
        self.assertEqual([s["id"] for s in o.detail(direct["job"])["stages"]],["dispatch"])
        self.assertEqual(wf.build_stages(dict(route(),answerStyle="explain"),"이걸 써보면 뭐가 달라져?")[1],"standard")

    def test_rejected_explanation_route_still_gets_a_reviewed_answer(self):
        guidance="draft.tier를 light로 낮추고 work는 빈 배열로 유지하세요."
        answer="Tableau Studio에서는 자연어로 시각화를 만들고 수정할 수 있습니다."
        def model(data,schema,stop):
            if schema is wf.ROUTE:
                return dict(route(), answerStyle="explain", answer="")
            if schema is wf.REVIEW:
                if data.get("nextAssignments"):
                    self.assertEqual(data["draft"]["answer"],"")
                    return {"verdict":"revise","feedback":guidance}
                self.assertEqual(data["draft"]["report"],answer)
                return approve()
            return dict(summary="기능 설명",report=answer,disposition="pass")
        o,p,b=self.office(model)
        job=o.send_chat("태블로 스튜디오기능 설명해줘",message_id="route-review-limit",worker="team",search_mode="off")["job"]
        wait_for(lambda:o.detail(job)["status"] in ("done","blocked","failed"))
        d=o.detail(job)
        self.assertEqual((d["status"],d["result"]),("done",answer))
        self.assertEqual([s["id"] for s in d["stages"]],["dispatch","expert-answer"])
        self.assertEqual([r["phase"] for r in d["stages"][-1]["history"]],["author","reviewer"])
        self.assertIn(guidance,[r["text"] for r in d["stages"][0]["history"]])
        turn=o.conversation(d["thread"])["turns"][0]
        self.assertEqual((turn["error"],turn["result"]),("",answer))
        self.assertNotIn(guidance,execute(b,["status",job])["text"])

    def test_answer_review_limit_and_legacy_route_resume(self):
        guidance="draft.tier를 light로 낮추고 answer를 다시 쓰세요."
        def model(data,schema,stop):
            if schema is wf.ROUTE:return route()
            if schema is wf.REVIEW:
                return approve() if data.get("nextAssignments") else dict(verdict="revise",feedback=guidance)
            return dict(summary="초안",report="검토할 본문",disposition="pass")
        o,p,b=self.office(model)
        job=o.send_chat("제품의 주요 기능 설명해줘",message_id="answer-review-limit",worker="team",search_mode="off")["job"]
        wait_for(lambda:o.detail(job)["status"]=="blocked")
        d=o.detail(job)
        self.assertEqual(d["result"],"")
        self.assertNotIn(guidance,d["error"])
        self.assertIn(guidance,[e["text"] for e in d["stages"][-1]["history"]])
        with o.lock:
            legacy=o.jobs[o.submit("태블로 스튜디오 기능 설명해줘",search_mode="off")]
            legacy.update(status="blocked",error="교차 검토에서 합의가 필요합니다. "+guidance)
            legacy["stages"][0].update(draft=dict(route(),tier="standard",answer=""),revisions=3,
                                       feedback=guidance,history=[dict(phase="reviewer",agent="배정 검토 책임자",verdict="revise",text=guidance)])
            self.assertNotIn(guidance,o.conversation(legacy["thread"])["turns"][0]["error"])
            self.assertNotIn(guidance,execute(b,["status",legacy["id"]])["text"])
            o.control(legacy["id"],"resume")
            self.assertEqual([s["id"] for s in legacy["stages"]],["dispatch","expert-answer"])
            self.assertEqual(legacy["stages"][1]["state"],"waiting")

    def test_previous_citations_cannot_collide_or_cross_a_thread(self):
        o,_,bridge=self.office(lambda d,s,stop:route() if s is wf.ROUTE else approve())
        with o.lock:
            first=o.jobs[o.submit("도구 소개")]
            first["status"]="done"
            old=dict(id="W1",kind="web",url="https://example.org/old",title="첫 원문",text="첫 근거",checkedAt=123)
            first["evidence"]["web"]=[old]
            first["result"]="이전 내용 [W1]"
            second=o.jobs[o.submit("그 예시도",parent=first["id"])]
            second["evidence"]["web"]=[dict(old,url="https://example.org/new")]
            result=o.resolve_answer_sources(second,"현재 [W1], 이전 [P1W1], 코드 `[W99]`")
            self.assertEqual(result,"현재 [W1], 이전 [W2], 코드 `[W99]`")
            self.assertEqual(bridge.request("openSource",dict(id=second["id"],source="W2")),old["url"])
            self.assertEqual(second["evidence"]["web"][1]["checkedAt"],123)
            with self.assertRaises(ValueError):o.resolve_answer_sources(second,"모름 [W7]")
            other=o.jobs[o.submit("새 대화")]
            with self.assertRaises(ValueError):o.resolve_answer_sources(other,"다른 대화 [P1W1]")
            legacy=o.jobs[o.submit(first["command"],parent=first["id"])]
            legacy["evidence"].pop("version")
            legacy["result"]="먼저 확인한 내용 [W1]"
            self.assertEqual(bridge.request("openSource",dict(id=legacy["id"],source="W1")),old["url"])
            legacy["command"]="다른 질문"
            with self.assertRaises(ValueError):bridge.request("openSource",dict(id=legacy["id"],source="W1"))
            for j in (second,other,legacy):j["status"]="cancelled"

    def test_effort_catalog_validation_freeze_and_archived_session(self):
        o,p,b=self.office(lambda d,s,stop:reports("회의 전에 자료를 확인해 보세요.") if s is wf.REPORT else approve())
        models=accounts.MODELS["codex"]
        o.configure(dict(provider="codex",limit=4,models=models,efforts=dict(light="medium",standard="high",advanced="max")))
        with self.assertRaisesRegex(ValueError,"읽기 전용"):
            o.send_chat("첫 요청",thread="office-dot",message_id="dot-first")
        self.assertEqual(o.profiles["codex"]["efforts"]["light"],"medium")
        self.assertEqual(len(p.calls),0)
        with self.assertRaises(ValueError):
            o.configure(dict(provider="claude",limit=4,models=accounts.MODELS["claude"],efforts=dict(light="ultra",standard="medium",advanced="max")))
        with self.assertRaises(ValueError):
            o.configure(dict(provider="claude",limit=4,models={**accounts.MODELS["claude"],"light":"not-a-model"}))

    def test_independent_parts_of_one_command_overlap_and_join_after_review(self):
        barrier=threading.Barrier(2)
        parts=[work(g, brief, tier="light") for g,brief in (("plan","검색 화면 항목"),("qa","정산 검증 기준"))]
        def f(data,schema,stop):
            if schema is wf.ROUTE:return route("answer",parts,"standard")
            if schema is wf.REVIEW:return approve()
            if data["department"]=="헤드오피스":
                return dict(summary="종합",report="+".join(h["report"] for h in data["handoffs"]),disposition="pass")
            barrier.wait(3)
            return dict(summary=data["assigned"],report=data["assigned"],disposition="pass")
        o,p,b=self.office(f)
        with patch.object(o,"capacity",return_value=(4,"병렬")):
            job=o.submit("검색 화면 항목과 정산 검증 기준을 각각 제안해 주세요.",worker="team")
            wait_for(lambda:o.detail(job)["status"]=="done")
        d=o.detail(job)
        self.assertGreaterEqual(p.peak,2)
        self.assertEqual({s["group"] for s in d["stages"][1:-1]},{"plan","qa"})
        self.assertEqual(d["result"],"검색 화면 항목+정산 검증 기준")
        self.assertTrue(all([h["phase"] for h in s["history"]]==["author","reviewer"] for s in d["stages"]))

    def office(self, f):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p=ScriptedProvider(f)
        o=Office(tmp.name,p)
        self.addCleanup(o.close)
        with patch("office.desktop.connection",return_value={"codex":"chatgpt","api":False}):
            b=Bridge(o)
        b.refresh=lambda *args,**kw: None
        return o,p,b

    def test_web_once_for_writer_and_reviewer_and_stored_link(self):
        o,p,b=self.office(lambda d,s,stop:route() if s is wf.ROUTE else approve())
        lookups=[]
        def search(profile,model,effort,query,prior,stop):
            lookups.append(query)
            return retrieval.web_sources([dict(title="출처",url="https://example.org/page",text="원문 사실")]),{"input":11}
        p.research=search
        job=o.send_chat("공식 문서 찾아봐",message_id="grounded-1",worker="team")
        wait_for(lambda:o.detail(job["job"])["status"]=="done")
        self.assertEqual(lookups,["공식 문서 찾아봐"])
        self.assertEqual(p.calls[0][1]["evidence"],p.calls[1][1]["evidence"])
        self.assertEqual(o.detail(job["job"])["usage"]["input"],37)
        self.assertEqual(b.request("openSource",dict(id=job["job"],source="W1")),"https://example.org/page")
        with self.assertRaises(ValueError):b.request("openSource",dict(id=job["job"],source="W7"))
        self.assertEqual(o.conversation(job["thread"])["turns"][0]["evidence"]["status"],"ready")

    def test_no_sources_retry_and_off(self):
        o,p,b=self.office(lambda d,s,stop:route() if s is wf.ROUTE else approve())
        p.research=lambda *args:([],{})
        first=o.submit("날씨 찾아봐")
        wait_for(lambda:o.detail(first)["status"]=="failed")
        self.assertFalse(p.calls)
        p.research=lambda *args:(retrieval.web_sources([dict(title="날씨",url="https://example.org/",text="근거")]),{})
        o.control(first,"resume")
        wait_for(lambda:o.detail(first)["status"]=="done")
        second=o.submit("웹 검색 없이 날씨라는 단어를 설명",search_mode="on")
        wait_for(lambda:o.detail(second)["status"]=="done")
        self.assertNotIn("suggestWebSearch",p.calls[-2][1])
        self.assertEqual(o.detail(second)["evidence"]["status"],"off")

    def test_semantic_search_does_not_deliver_unresearched_draft(self):
        o,p,b=self.office(lambda d,s,stop:route() if s is wf.ROUTE else approve())
        original=p.call
        def call(*args):
            answer,tokens=original(*args)
            if args[4].get("suggestWebSearch"):
                answer["answer"]="확인 전"
                tokens["webQuery"]="공개 검색어"
            return answer,tokens
        p.call=call
        p.research=lambda *args:(retrieval.web_sources([dict(url="https://example.org/",title="근거",text="확인")]),{})
        ident=o.submit("구독 조건을 알려주세요")
        wait_for(lambda:o.detail(ident)["status"]=="done")
        self.assertEqual(len(p.calls),2)
        self.assertNotEqual(o.detail(ident)["result"],"확인 전")
        self.assertEqual(o.detail(ident)["usage"]["input"],26)

    def test_two_sessions_and_every_working_role_in_one_snapshot(self):
        gate=threading.Event()
        def work(data,schema,stop):
            if data["role"]=="author":
                gate.wait(4)
                if schema is wf.PRIMARY_OUTPUT:
                    return {**reports("직접 답변"), "files":[], "artifacts":[]}
                return route()
            return approve()
        o,p,b=self.office(work)
        custom=o.save_profile(None,"claude","검토 팀",accounts.MODELS["claude"])
        with patch.object(o,"capacity",return_value=(4,"병렬")):
            chat=o.send_chat("채팅 요청",message_id="chat-test",account="codex")
            cli=execute(b,["new","--account",custom,"CLI 요청"])
            snap=wait_for(lambda:(snap if len((snap:=o.snapshot())["active"])==2 else None))
            self.assertEqual(snap["staff"]["working"],len(snap["active"]))
            self.assertEqual({w["agent"] for w in snap["active"]},{"업무 총괄","주 에이전트"})
            self.assertEqual({w["channel"] for w in snap["active"]},{"cli","chat"})
            self.assertEqual({w["profileLabel"] for w in snap["active"]},{"검토 팀","GPT"})
            self.assertTrue(all(w["task"] and w["activity"] and w["model"] and w["thread"] for w in snap["active"]))
            with self.assertRaises(ValueError):execute(b,["send",cli["thread"],"앞선 업무 중"])
            gate.set()
            wait_for(lambda:all(j["status"]=="done" for j in o.snapshot()["jobs"]))
        later=execute(b,["send",cli["thread"],"후속 질문"])
        wait_for(lambda:o.detail(later["job"])["status"]=="done")
        self.assertEqual(o.detail(later["job"])["profileId"],custom)
        self.assertNotEqual(cli["thread"],chat["thread"])
        self.assertEqual({x["id"]:x["usage"]["input"] for x in o.snapshot()["profiles"]}[custom],26)

    def test_weekly_window_and_profile_isolation(self):
        w=dict(windowDurationMins=10080,usedPercent=37,resetsAt=1800000000)
        base=dict(limitId="codex",primary=dict(windowDurationMins=300,usedPercent=18,resetsAt=1799990000),secondary=w)
        data=accounts.windows({"rateLimits":base,"rateLimitsByLimitId":{"codex":base}})
        self.assertEqual([(v["minutes"],v["remaining"]) for v in data],[(300,82),(10080,63)])
        self.assertFalse(accounts.windows({"rateLimits":{"secondary":{"usedPercent":2}}}))
        for kind,envkey in accounts.HOME_KEYS.items():
            with patch.dict(os.environ,{"ANTHROPIC_API_KEY":"ignore","OPENAI_API_KEY":"ignore"}):
                e=accounts.environment({"kind":kind,"directory":"/profiles/a"})
                self.assertEqual(e[envkey],"/profiles/a")
                self.assertNotIn("OPENAI_API_KEY",e)
                self.assertNotIn("ANTHROPIC_API_KEY",e)

    def test_sources_and_weather_freshness(self):
        trace={"used":False,"urls":set()}
        collect_search({"type":"web_search","action":{"type":"open_page","url":"https://example.org/read"}},trace)
        self.assertEqual(trace,{"used":True,"urls":{"https://example.org/read"}})
        for value in ("file:///tmp/input","https://127.0.0.1/x","https://private.local/x","https://x:y@example.org/"):
            self.assertFalse(retrieval.public_url(value))
        self.assertEqual(retrieval.current_city("지금 서울 날씨 찾아봐"),"서울")
        for text in ("서울 내일 날씨","서울과 도쿄 날씨 비교","지금 날씨","서울 강남구 날씨"):
            self.assertIsNone(retrieval.current_city(text))
        with patch("office.retrieval.read_public",return_value=("","application/json",json.dumps({"current":{"time":"2020-01-01T12:00"},"current_units":{}}))):
            with self.assertRaisesRegex(ValueError,"시각"):retrieval.current_weather("서울")

    def test_office_documents_keep_original_section_and_cell(self):
        rel="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        main="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        with tempfile.TemporaryDirectory() as root:
            def write(name, files):
                with zipfile.ZipFile(Path(root)/name,"w") as z:
                    for k,v in files.items():z.writestr(k,v)
            write("note.docx",{"word/document.xml":"<doc><p><t>알파 기준</t></p></doc>"})
            write("slides.pptx",{"ppt/presentation.xml":f'<p xmlns:r="{rel}"><sldId r:id="b"/><sldId r:id="a"/></p>',
                  "ppt/_rels/presentation.xml.rels":'<r><v Id="a" Target="slides/slide1.xml"/><v Id="b" Target="slides/slide9.xml"/></r>',
                  "ppt/slides/slide1.xml":"<r><p><t>JUNIPER 37</t></p></r>","ppt/slides/slide9.xml":"<r><p><t>Introduction</t></p></r>"})
            write("cells.xlsx",{"xl/workbook.xml":f'<r xmlns="{main}" xmlns:x="{rel}"><sheet name="매출" x:id="t"/></r>',
                  "xl/_rels/workbook.xml.rels":'<r><v Id="t" Target="worksheets/sheet1.xml"/></r>',
                  "xl/worksheets/sheet1.xml":f'<w xmlns="{main}"><row><c r="B4"><v>183</v></c></row></w>'})
            files,skip=import_sources([root])
            self.assertEqual(skip,0)
            self.assertEqual(files["note.docx.txt"],"알파 기준")
            hits=retrieval.document_hits("JUNIPER",files,{})
            self.assertEqual((hits[0]["location"],hits[0]["text"]),("슬라이드 2","JUNIPER 37"))
            self.assertIn("[[시트 매출]]\nB4=183",files["cells.xlsx.txt"])

    def test_vendor_cli_contracts_and_token_units(self):
        with tempfile.TemporaryDirectory() as root:
            for kind,info,expected in (
                ("claude",dict(structured_output=approve(),usage=dict(input_tokens=4,cache_read_input_tokens=7,output_tokens=3)),(11,3)),
                ("gemini",dict(event="result",result=dict(status="SUCCESS",response=json.dumps(approve()),usage=dict(input_tokens=9,output_tokens=5,thinking_tokens=2))),(9,7))):
                exe=Path(root)/kind
                exe.write_text("#!/bin/sh\ncat > /dev/null\ncat <<'OUT'\n"+json.dumps(info)+"\nOUT\n")
                exe.chmod(0o700)
                with patch("office.accounts.subscription_launch",return_value=([str(exe),"--model","gemini-test"],accounts.environment({"kind":kind}))):
                    out,usage=ModelProvider().call({"kind":kind},"model","low","prompt",{},wf.REVIEW,threading.Event())
                self.assertEqual(out,approve())
                self.assertEqual((usage["input"],usage["output"]),expected)
