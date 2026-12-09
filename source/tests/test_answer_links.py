"""Recommendation instructions, legacy answer rendering and explicit Mac link actions."""
import tempfile
import time
import unittest
from unittest.mock import patch

from office import retrieval as rt
from office.engine import Office
from office.desktop import Bridge


class AnswerLinks(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.o=Office(temp.name,start=False)
        self.addCleanup(self.o.close)
        with patch("office.desktop.connection",return_value={}):
            self.b=Bridge(self.o)
        ref=self.b.request("primarySend",dict(command="강동구 식당 추천",mode="question",messageId="place-example-01"))
        self.j=self.o.jobs[ref["job"]]
        self.url="https://example.org/store(2)?branch=1&lang=ko#menus"
        self.j.update(status="done",result="**[강동점]("+self.url+")** · 두부전골",error="")
        self.j["stages"][0]["state"]="done"
        self.o.save(self.j)

    def open(self,target):
        return self.b.request("openSource",dict(id=self.j["id"],link=target))

    def test_old_answer_works_in_chat_and_detail_without_rewriting_data(self):
        turn=self.o.conversation(self.j["thread"])["turns"][0]
        for view in (turn,self.o.detail(self.j["id"])):
            self.assertEqual(view["evidence"]["answerLinks"],{self.url:self.url})
        self.assertNotIn("answerLinks",self.j["evidence"])
        self.assertEqual(self.open(self.url),self.url)
        self.j["result"]="교체된 답변"
        with self.assertRaises(ValueError):self.open(self.url)

    def test_hidden_threads_and_unlisted_links_do_not_open(self):
        for target in ("https://other.org/",self.url+"x",None,{}):
            with self.assertRaises(ValueError):self.open(target)
        self.o.thread_state[self.j["thread"]]={"deletedAt":1}
        with self.assertRaises(ValueError):self.open(self.url)

    def test_reject_local_credentials_custom_schemes_and_ambiguous_hosts(self):
        for url in ("javascript:alert(1)","data:text/html,ignored","file:///etc/hosts","https://127.0.0.1/",
                    "https://127.1/","https://0x7f.0.0.1/","https://localhost/","https://a.local/",
                    "https://name:pass@example.org/","https://example.org:1234/","https://example.org/ bad",
                    "https://example.org\\@localhost/a","https://example.org/\u202e","https://example.org/\n"):
            self.j["result"]="[링크]("+url+")"
            with self.assertRaises(ValueError,msg=url):self.open(url)

    def test_branch_menu_links_keep_query_fragment_and_international_paths(self):
        target="<https://EXAMPLE.org/메뉴?지점=강동#저녁>"
        self.assertEqual(rt.answer_links("[메뉴 보기]("+target+")"),{target:"https://example.org/메뉴?지점=강동#저녁"})
        self.assertEqual(rt.answer_links("메뉴 주소만 https://example.org/"),{})

    def test_both_authors_have_no_default_recommendation_template(self):
        for key in ("codex","claude"):
            ref=self.b.request("primarySend",dict(command="그중 두 번째 곳은 뭘 먹으면 좋아?",account=key,
                               mode="question",searchMode="off",messageId="menu-follow-"+key))
            job=self.o.jobs[ref["job"]]
            captured=[]
            def reply(profile,model,effort,instructions,data,schema,stop,progress,work,*args,**kwargs):
                captured.append((profile["kind"],instructions,data["command"],profile.get("publicSearch",False)))
                return dict(summary="메뉴 확인 필요",report="메뉴 확인 필요",files=[],artifacts=[],disposition="pass"),{}
            with patch.object(self.o.provider,"specialist",side_effect=reply),patch.object(self.o.provider,"research",side_effect=AssertionError("search disabled")):
                self.o.dispatch()
                end=time.monotonic()+4
                while self.o.live and time.monotonic()<end:time.sleep(.01)
            self.assertEqual(job["status"],"done",job["error"])
            self.assertEqual(len(captured),1)
            kind,instructions,command,search=captured[0]
            self.assertEqual(kind,key)
            self.assertNotIn("상세 링크",instructions)
            self.assertNotIn("식당",instructions)
            self.assertNotIn("매장",instructions)
            self.assertNotIn("1~2개",instructions)
            self.assertNotIn("경우에만 현재 지점",instructions)
            self.assertEqual(command,job["command"])
            self.assertFalse(search)

    def test_claude_public_restaurant_search_uses_one_author_and_only_completed_tools(self):
        import json
        from unittest.mock import MagicMock
        def event(role,*parts):
            return dict(type=role,message=dict(content=list(parts)))
        def tool(name,key):
            return dict(type="tool_use",name=name,id=key)
        def result(key,error=False):
            return dict(type="tool_result",tool_use_id=key,content="response",is_error=error)
        response=dict(summary="추천 [W1]",report="[강동점]("+self.url+") · 두부전골 [W1]",files=[],artifacts=[],disposition="pass")
        events=[event("assistant",tool("WebSearch","s"),tool("WebFetch","f"),tool("WebSearch","bad"),tool("WebFetch","pending")),
                event("user",result("s"),result("s"),result("f"),result("bad",True),result("unrelated")),
                dict(type="result",result=response["report"],usage=dict(input_tokens=5,output_tokens=3))]
        proc=MagicMock(returncode=0)
        proc.__enter__.return_value=proc
        proc.communicate.return_value=("\n".join(map(json.dumps,events)),"")
        ref=self.b.request("primarySend",dict(command="강동구 식당 추천",account="claude",mode="question",messageId="menu-public-claude"))
        job=self.o.jobs[ref["job"]]
        with patch("office.accounts.subscription_launch",return_value=(["claude"],{})) as guard, \
             patch("office.provider.subprocess.Popen",return_value=proc) as launch, \
             patch.object(self.o.provider,"research",side_effect=AssertionError("unexpected second author")):
            self.o.dispatch()
            end=time.monotonic()+4
            while self.o.live and time.monotonic()<end:time.sleep(.01)
        self.assertEqual(job["status"],"done",job["error"])
        self.assertFalse(job.get("searchNotice"))
        self.assertEqual(job["nativeSearch"]["count"],1)
        self.assertEqual(job["nativeSearch"]["fetchCount"],1)
        self.assertNotIn("reportedMatchingPlaces",job["nativeSearch"])
        self.assertEqual(job["nativeSearch"]["answerLinks"],[self.url])
        self.assertEqual(job["result"],response["report"])
        guard.assert_called_once()
        args=next(c.args[0] for c in launch.call_args_list if "--tools" in c.args[0])
        self.assertNotIn("--append-system-prompt",args)
        self.assertEqual(args[args.index("--tools")+1],"WebSearch,WebFetch")
        self.assertNotIn("--json-schema",args)
        self.assertIn("--append-system-prompt-file",args)
        self.assertNotIn("강동구"," ".join(args))

    def test_direct_links_preserve_real_citations_prior_references_and_code(self):
        body="[W1] [D1] [P2W1] `[W9]` [W2]("+self.url+") [W8]\n```\n[D9]\n```"
        fixed=rt.direct_citations(body,{"W1","D1"})
        self.assertEqual(fixed,body.replace("[W2]","[출처]").replace("[W8]",""))
        self.assertEqual(rt.citation_ids(fixed),{"W1","D1","P2W1"})
        self.assertEqual(rt.answer_links(fixed),{self.url:self.url})

    def test_search_revision_keeps_privacy_controls_and_requires_a_usable_link(self):
        from office import gpt
        j=self.j
        profile=dict(searchCount=1,searchRequired=True)
        gpt.record_search(j,profile,"[매장](http://localhost/menu)")
        self.assertTrue(j["searchNotice"])
        self.assertTrue(gpt.public_turn(j,self.o.jobs))
        gpt.record_search(j,profile,"[매장]("+self.url+")")
        self.assertTrue(gpt.public_turn(j,self.o.jobs))
        self.assertFalse(gpt.public_turn(dict(j,attached=["private"]),self.o.jobs))
        j["evidence"]["status"]="off"
        self.assertFalse(gpt.public_turn(j,self.o.jobs))
