"""Exercise the shipping routing policy, storage and transport. No external sends."""
import legacy_work
import base64
import json
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from office import code_scope, work_transfer, codex_runtime, workflow
from office.desktop import Bridge
from office.engine import Office
from office.provider import AgentError, ModelProvider


class Routing(unittest.TestCase):
    def setUp(self):
        self.home=tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.o=Office(self.home.name,start=False)
        self.addCleanup(lambda:self.o.close())
        self.n=0
        self.patch=patch("office.desktop.connection",return_value={})
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.b=Bridge(self.o)

    def send(self,command="어제 회의를 정리해 주세요",**kw):
        self.n+=1
        req=dict(command=command,messageId="routing-%04d"%self.n,**kw)
        row=self.b.request("primarySend",req)
        self.assertEqual(row,self.b.request("primarySend",req))
        return self.o.jobs[row["job"]]

    def legacy(self,*args,**kwargs):
        # Simulate a previously saved 2.26 handoff to test reading old data.
        j=self.send(*args,**kwargs)
        legacy_work.assign(self.o,j,"auto",[])
        self.o.save(j)
        return j

    def prepare(self,j):
        data=legacy_work.prepare(self.o,j)
        self.assertEqual(data,legacy_work.prepare(self.o,j))
        return Path(data["path"])

    def test_all_presets_use_one_gpt_without_legacy_grant(self):
        self.o.profiles["alias"]=dict(self.o.profiles["codex"],id="alias",service="gpt",label="GPT 업무")
        for mode in ("question","ideas","development","document"):
            text="  이전 담당자와 이어서 진행해 주세요.\n"
            j=self.send(text,mode=mode,account="alias")
            self.assertEqual((j["provider"],j["profileId"],j["command"]),("codex","alias",text))
            self.assertNotIn("workTransfer",j)
        for account in (None,"codex","chatgpt"):
            self.assertEqual(self.send(account=account)["profileId"],"codex")
        with self.assertRaises(ValueError):self.send(scope="work")

    def test_question_needs_no_code_permission_and_read_only_is_respected(self):
        for cmd in ("연말 저녁 식당 추천","코드를 고치지 말고 설명만 해 줘","기획서 작성","오류 분석만 해줘"):
            j=self.send(cmd,mode="question")
            self.assertFalse(j["editCode"])
            self.assertEqual(j["provider"],"codex")
        self.assertFalse(self.send("소스를 수정하지 말고 설명만 해줘",mode="development")["editCode"])
        self.assertTrue(self.send("파이썬 함수 작성해줘",mode="question")["editCode"])
        self.assertTrue(self.send("오류 수정",mode="development")["editCode"])
        self.assertEqual(self.send("간단한 질문",scope="code")["provider"],"codex")

    def test_web_and_edit_permissions_are_independent(self):
        self.assertEqual(self.send("공식 문서에서 확인",mode="question",searchMode="on")["evidence"]["status"],"pending")
        self.assertEqual(self.send("코드를 작성해 줘",mode="development",searchMode="off")["evidence"]["status"],"off")
        j=self.send("코드를 작성하고 사용법 검색",mode="development",searchMode="on")
        self.assertEqual(j["evidence"]["status"],"pending")
        self.assertTrue(j["editCode"])

    def test_reopened_old_gpt_thread_uses_new_transport_without_rewriting_history(self):
        j=self.send("과일은 17상자",mode="question")
        j.update(provider="chatgpt",profileId="chatgpt",status="done",result="17상자입니다.")
        j["stages"][0]["state"]="done"
        self.o.save(j)
        second=self.send("몇 상자였지?",mode="question",thread=j["thread"])
        self.assertEqual(second["profileId"],"codex")
        self.assertEqual(second["parent"],j["id"])
        self.assertIn(j["id"],second["flow"]["history"])
        self.assertEqual(j["profileId"],"chatgpt")

    def test_plain_question_has_one_answer_and_cannot_write_sources(self):
        j=self.send("간단한 계산만 해 줘",mode="question")
        @contextmanager
        def lease(profile):
            def run(model,effort,rules,data,schema,stop,progress,work,*args,**kw):
                self.assertIsNone(work)
                self.assertIsNone(schema)
                return '3\n{"files":[{"path":"bad.py","operation":"write","content":"print(1)"}]}',dict(input=1,output=1)
            yield Mock(run=run)
        with patch.object(self.o.provider.workers,"lease",lease):
            self.o.dispatch()
            end=time.monotonic()+5
            while self.o.live and time.monotonic()<end:time.sleep(.01)
        self.assertEqual(j["status"],"done",j["error"])
        self.assertNotIn("bad.py",j["files"])
        self.assertIn("3",j["result"])

    def test_work_to_code_runs_one_author_through_real_provider_with_stubbed_worker(self):
        first=self.legacy("함수 이름은 add_two로 해줘")
        self.b.request("workReceive",dict(id=first["id"],text="add_two를 사용합니다."))
        j=self.send("위 이름으로 파이썬 함수 작성해줘",scope="code",thread=first["thread"])
        calls=[]
        @contextmanager
        def lease(profile):
            self.assertEqual(profile["kind"],"codex")
            def run(model,effort,rules,data,*args,**kwargs):
                calls.append(data)
                return dict(summary="구현",report="함수 구현",disposition="pass",artifacts=[],
                            files=[dict(path="add.py",operation="write",content="def add_two(n): return n + 2\n")]),dict(input=2,output=3)
            yield Mock(run=run)
        with patch.object(self.o.provider.workers,"lease",lease):
            self.o.dispatch()
            end=time.monotonic()+8
            while self.o.live and time.monotonic()<end:time.sleep(.02)
        self.assertEqual(j["status"],"done",j.get("error"))
        self.assertEqual(len(calls),1)
        self.assertIn("add_two",json.dumps(calls[0]["conversation"]))
        self.assertIn("add.py",j["files"])

    def test_pending_code_recovery_stays_with_author_without_planning_call(self):
        j=self.send("파이썬 함수 코드를 작성해줘",scope="code")
        stage=j["stages"][0]
        stage["recovery"]=dict(status="pending",issue="쓰기 실패",previousAlternative="")
        calls=[]
        @contextmanager
        def lease(profile):
            def run(model,effort,rules,data,*args,**kwargs):
                calls.append((rules,data["recovery"]["status"]))
                return dict(summary="구현",report="구현",disposition="pass",artifacts=[],
                            files=[dict(path="main.py",operation="write",content="def value(): return 1\n")]),dict(input=2,output=3)
            yield Mock(run=run)
        with patch.object(self.o,"prepare_recovery",side_effect=AssertionError("extra planner")),patch.object(self.o.provider.workers,"lease",lease):
            self.o.dispatch()
            end=time.monotonic()+8
            while self.o.live and time.monotonic()<end:time.sleep(.02)
        self.assertEqual(j["status"],"done",j.get("error"))
        self.assertEqual(len(calls),1)
        self.assertIn("files",calls[0][0])
        self.assertEqual(calls[0][1],"ready")
        self.assertIn("main.py",j["files"])

    def test_roundtrip_reopen_marker_context_and_files(self):
        j=self.legacy("  화면 UI 구성안을 작성해줘\n",delivery={"requiredFiles":["결과.md"]})
        path=self.prepare(j)
        self.assertEqual(path.stat().st_mode&0o777,0o700)
        self.assertEqual((path/"REQUEST.txt").read_bytes(),j["command"].encode())
        ctx=json.loads((path/"context.json").read_text())
        self.assertTrue({"Unslop","UI UX Pro Max"}<={s["name"] for s in ctx["skills"]})
        (path/"answer.md").write_text("메뉴를 왼쪽에 둡니다.")
        work_transfer.poll(self.o)
        self.assertEqual(j["status"],"awaiting")
        (path/"DONE.txt").write_text("wrong-turn")
        work_transfer.poll(self.o)
        self.assertIn("번호",j["workTransfer"]["issue"])
        (path/"DONE.txt").write_text(path.name+"\n")
        work_transfer.poll(self.o)
        self.assertIn("결과.md",j["workTransfer"]["issue"])
        (path/"output"/"결과.md").write_text("# 메뉴")
        self.o.close()
        self.o=Office(self.home.name,start=False)
        self.b=Bridge(self.o)
        work_transfer.poll(self.o)
        j=self.o.jobs[j["id"]]
        self.assertEqual(j["status"],"done")
        self.assertEqual(j["workTransfer"]["source"],"folder")
        self.assertEqual(base64.b64decode(j["artifacts"][0]["data"]).decode(),"# 메뉴")
        self.assertEqual(j["modelCalls"],0)
        (path/"answer.md").write_text("늦게 온 변경")
        work_transfer.poll(self.o)
        with self.assertRaises(ValueError):self.b.request("workReceive",dict(id=j["id"],text="중복"))
        nxt=self.legacy("계속",thread=j["thread"])
        path=self.prepare(nxt)
        self.assertEqual(json.loads((path/"context.json").read_text())["history"][-1]["answer"],"메뉴를 왼쪽에 둡니다.")
        self.assertEqual((path/"previous"/"결과.md").read_text(),"# 메뉴")

    def test_links_empty_answers_cancel_and_late_files(self):
        j=self.legacy()
        path=self.prepare(j)
        with self.assertRaises(ValueError):self.b.request("workReceive",dict(id=j["id"],text=" "))
        (path/"answer.md").symlink_to(path/"REQUEST.txt")
        (path/"DONE.txt").write_text(path.name)
        work_transfer.poll(self.o)
        self.assertEqual(j["status"],"awaiting")
        self.assertTrue(j["workTransfer"]["issue"])
        (path/"answer.md").unlink()
        (path/"answer.md").write_text("late")
        self.o.control(j["id"],"cancel")
        work_transfer.poll(self.o)
        self.assertEqual(j["status"],"cancelled")
        self.assertFalse(j["result"])

    def test_scoped_materials_and_local_only_rechecked_on_export(self):
        j=self.legacy()
        j["projectContext"]=dict(grants={"a":["hq"]},sources={"a":"private"})
        with self.assertRaises(ValueError):self.prepare(j)
        j["projectContext"]=None
        self.o.org_state["members"]=[{"id":"sample"}]
        self.o.org_state["profile"]["privacy"]="local"
        with self.assertRaises(ValueError):self.prepare(j)
        self.assertFalse(work_transfer.folder(self.o,j).exists())

    def test_explicit_other_accounts_preserved_and_archived_requests_rejected(self):
        for key in ("claude","ollama"):
            self.assertEqual(self.send(account=key)["provider"],key)
        with self.assertRaises(ValueError):
            self.b.request("secretarySend",dict(command="일정 요약",messageId="briefing-001"))
