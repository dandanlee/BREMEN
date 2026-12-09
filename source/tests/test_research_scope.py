import copy
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from office import retrieval as rt, workflow as wf
from office.provider import ModelProvider, RESEARCH_TOPICS, collect_search
from test_office import ScriptedProvider, approve, route, wait_for
from historical_office import HistoricalOffice as Office


def url(n):
    return f"https://example.org/manual/{n}"


class SearchRounds(ModelProvider):
    """Exercise the real research loop with recorded tool events and page outcomes."""
    def __init__(self, batches):
        self.batches = iter(batches)
        self.requests = []

    def invoke(self, provider, model, effort, instructions, data, schema, stop, trace=None):
        self.requests.append(copy.deepcopy(data))
        entries, gaps = next(self.batches)
        rows = []
        for address, opened in entries:
            collect_search({"type":"web_search","action":{"type":"open_page" if opened else "search","url":address}},trace)
            rows.append(dict(title=address,url=address,finding="원문에서 조회한 자료의 구체적인 설명"))
        result = dict(sources=rows)
        if schema is RESEARCH_TOPICS:
            result["remainingTopics"] = gaps
        return result, {"input_tokens":4,"output_tokens":3}

    def lookup(self, query):
        return self.research("claude","test","low",query,"",threading.Event())


class ResearchScopeTests(unittest.TestCase):
    def test_requested_counts_and_auto_policy(self):
        for text, expected in [
                ("공식 출처 최소 12개", (12,None)), ("논문 6~10편 비교",(6,10)),
                ("use 8–12 sources",(8,12)), ("참고자료 5개만 쓰세요",(5,5)),
                ("출처 최대 3개",(0,3)), ("at least 9 papers",(9,None)),
                ("최소 열두 편의 공식 논문",(12,None)), ("list 14 different official sources",(14,14)),
                ("출처 5개만 보지 말고 조사",(0,None)), ("발표자료 5장",(0,None))]:
            with self.subTest(text=text):
                self.assertEqual(rt.source_range(text),expected)
        self.assertEqual(rt.search_policy("논문 12편 요약","auto",False),"pending")
        self.assertEqual(rt.search_policy("첨부한 논문 12편 요약","auto",True),"off")
        self.assertEqual(rt.search_policy("웹 검색 없이 논문 12편","on",True),"off")
        self.assertEqual(rt.search_policy("제공한 링크만 참고해 줘 "+url(3),"auto",True),"pending")
        self.assertEqual(rt.search_policy("제공한 링크만 참고해 줘 "+url(3),"off",True),"off")

    def test_one_fact_stops_after_one_source(self):
        provider = SearchRounds([([(url(1),True)],[])])
        rows,usage = provider.lookup("공식 출처에서 기본값 확인")
        self.assertEqual([r["id"] for r in rows],["W1"])
        self.assertEqual((len(provider.requests),usage["input"]),(1,4))

    def test_twelve_sources_across_rounds_skip_duplicate_and_unopened_result(self):
        first = [(url(i),True) for i in range(1,8)]
        first += [(url(1)+"?utm_source=other",True),(url(90),False)]
        more = [(url(i),True) for i in range(8,16)]
        provider = SearchRounds([(first,["운영 조건"]),(more,[])])
        with patch.object(rt,"page_evidence",side_effect=ValueError("본문 없음")):
            rows,used = provider.lookup("서로 다른 공식 출처 12개로 비교")
        self.assertEqual([r["url"] for r in rows],[url(i) for i in range(1,13)])
        self.assertEqual(provider.requests[1]["alreadyRead"],[url(i) for i in range(1,8)])
        self.assertEqual(provider.requests[1]["outstandingTopics"],["운영 조건"])
        self.assertEqual(used["output"],6)

    def test_no_numeric_target_follows_gaps_until_resolved(self):
        batches=[([(url(i),True) for i in range(n,n+3)],["지역 차이"] if n<10 else []) for n in (1,4,7,10)]
        provider = SearchRounds(batches)
        rows,used = provider.lookup("지역 차이를 종합 조사")
        self.assertEqual(len(rows),12)
        self.assertEqual(len(provider.requests),4)
        self.assertNotIn("researchGaps",used)

    def test_direct_link_scope_filters_redirect_aliases_and_failed_pages(self):
        urls=[url(i) for i in range(10)]
        def page(address,*args):
            if address==urls[8]:
                raise ValueError("읽지 못함")
            return dict(url=urls[0] if address==urls[9] else address,title=address,text="확인한 원문 정보")
        provider = SearchRounds([])
        with patch.object(rt,"page_evidence",side_effect=page):
            rows,used = provider.lookup("이 링크만 참고하여 비교 "+" ".join(urls))
        self.assertEqual(len(rows),8)
        self.assertEqual((used["unreadLinks"],provider.requests),(1,[]))

    def test_real_page_parser_accepts_body_without_hosted_open_event(self):
        def fetch(address):
            label=address.rsplit("/",1)[1]
            return address,"text/html",f"<title>문서 {label}</title><nav>제외할 메뉴</nav><article>문서 {label} 본문에서 읽은 비교 기준과 기능, 적용 방법을 자세하게 설명합니다.</article>"
        provider=SearchRounds([([(url(i),False) for i in range(9)],[])])
        with patch.object(rt,"read_public",side_effect=fetch):
            rows,_=provider.lookup("공식 출처 9개를 찾아 주세요.")
        self.assertEqual(len(rows),9)
        for i,r in enumerate(rows):
            self.assertEqual(r["title"],f"문서 {i}")
            self.assertIn("본문에서 읽은",r["text"])
            self.assertNotIn("제외할 메뉴",r["text"])

    def test_document_diversity_and_source_aliases_above_ten(self):
        files={f"문서{i}.md":"이 자료의 핵심\n"*200 for i in range(14)}
        rows=rt.document_hits("모든 문서를 종합해 주세요",files,{})
        self.assertEqual(set(r["title"] for r in rows),set(files))
        with tempfile.TemporaryDirectory() as tmp:
            o=Office(tmp,start=False)
            try:
                first=o.jobs[o.submit("처음")]
                first["evidence"]["web"]=rt.web_sources([dict(url=url(i),text="사실",title=str(i)) for i in range(14)])
                first.update(status="done",result=" ".join(f"[W{i}]" for i in range(1,15)))
                next_job=o.jobs[o.submit("그 근거도 설명",parent=first["id"])]
                data,_=o.context(next_job,next_job["stages"][0])
                self.assertEqual(len(data["priorWebSources"]),14)
                self.assertEqual(o.resolve_answer_sources(next_job,"다시 확인 [P1W14]"),"다시 확인 [W1]")
                self.assertEqual(next_job["evidence"]["web"][0]["url"],url(13))
            finally:
                o.close()

    def test_partial_search_reaches_author_reviewer_and_visible_coverage(self):
        provider=ScriptedProvider(lambda d,s,stop: {**route(),"answer":"공식 답변 [W1]"} if s is wf.ROUTE else approve())
        batches=[([(url(i),True) for i in range(7)],[]),([],[]),([],[])]
        provider.research=SearchRounds(batches).research
        with tempfile.TemporaryDirectory() as tmp:
            o=Office(tmp,provider)
            try:
                row=o.send_chat("공식 출처 12개 찾아줘",message_id="partial-sources",account="claude")
                wait_for(lambda: o.detail(row["job"])["status"]=="done")
                evidence=o.conversation(row["thread"])["turns"][0]["evidence"]
                self.assertEqual(len(evidence["web"]),7)
                self.assertEqual(evidence["cited"],["W1"])
                self.assertIn("원문 7개",evidence["coverage"])
                for _, data in provider.calls:
                    self.assertEqual(len(data["evidence"]),7)
                    self.assertEqual(data["sourceCoverage"],evidence["coverage"])
            finally:
                o.close()

    def test_explicit_reference_list_and_claim_citations(self):
        def write(data,schema,stop):
            if schema is wf.ROUTE:
                answer="주장 [W1]"
                if data.get("previousDraft"):
                    answer="\n".join(f"주장 {n} [W{n}]" for n in range(1,9))
                return {**route(),"answer":answer}
            return approve()
        provider=ScriptedProvider(write)
        provider.research=lambda *a,**k:(rt.web_sources([dict(url=url(i),title=f"공식 자료 {i}",text="원문") for i in range(8)]),{})
        with tempfile.TemporaryDirectory() as tmp:
            o=Office(tmp,provider)
            try:
                for query in ("출처 8개를 목록으로 제시","원문을 찾아 공식 출처 8개를 인용해 줘"):
                    j=o.jobs[o.submit(query)]
                    wait_for(lambda:o.detail(j["id"])["status"]=="done")
                    self.assertEqual(len(rt.citation_ids(j["result"])),8)
                    self.assertEqual(j["stages"][0]["revisions"],int("인용" in query))
            finally:
                o.close()

    @unittest.skipUnless(shutil.which("node"),"Node required for the source panel test")
    def test_chat_panel_shows_all_sources_and_only_actual_citations(self):
        subprocess.run(["node",str(Path(__file__).with_name("research_panel.js"))],check=True,timeout=8)
