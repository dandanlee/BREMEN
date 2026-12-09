import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from test_office import ScriptedProvider, route, wait_for


class ThreadManagementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.office = Office(self.tmp.name, start=False)
        self.addCleanup(self.office.close)

    def completed(self, command, **kwargs):
        o = self.office
        ident = o.submit(command, search_mode="off", **kwargs)
        job = o.jobs[ident]
        job.update(status="done", result=command+" 결과")
        job["stages"][0]["state"] = "done"
        o.save(job)
        return ident

    def test_metadata_survives_restart_without_rewriting_original(self):
        o = self.office
        project = o.save_project(None, "테스트 프로젝트", "", [])["id"]
        first = self.completed("원래 질문", project=project)
        self.completed("새 질문")
        o.manage_thread(first, "pin")
        o.manage_thread(first, "rename", "중요한 대화")
        o.manage_thread(first, "delete")
        with tempfile.TemporaryDirectory() as tmp:
            import sqlite3
            db = sqlite3.connect(str(Path(tmp)/"office.sqlite3"))
            o.db.backup(db)
            db.close()
            restored = Office(tmp, start=False)
            try:
                self.assertEqual(restored.snapshot()["deletedThreads"][0]["title"], "중요한 대화")
                restored.manage_thread(first, "restore")
                top = restored.snapshot()["threads"][0]
                self.assertEqual((top["id"], top["title"], top["project"], top["pinned"]),
                                 (first, "중요한 대화", project, True))
                self.assertEqual(restored.conversation(first)["turns"][0]["command"], "원래 질문")
                self.assertEqual(restored.conversation(first)["title"], "중요한 대화")
                restored.manage_thread(first, "unpin")
                self.assertNotEqual(restored.snapshot()["threads"][0]["id"], first)
            finally:
                restored.close()

    def test_deleted_context_and_activity_are_hidden_but_usage_is_preserved(self):
        o = self.office
        project = o.save_project(None, "공통", "", [])["id"]
        first = self.completed("비공개로 되돌릴 내용", project=project, message_id="original-request")
        job = o.jobs[first]
        job["accountUsage"] = {"codex": dict(input=13, output=7)}
        job["usage"] = dict(input=13, output=7)
        job["movements"] = [dict(id=first+"-0", at=1, job=first, number=1, stage="dispatch",title="접수",origin="lounge",dest="hq",who="총괄",action="인수")]
        o.watches[first] = dict(enabled=True, hours=24, next=100)
        o.manage_thread(first, "delete")
        snap = o.snapshot()
        self.assertEqual(snap["threads"], [])
        self.assertEqual(snap["jobs"], [])
        self.assertEqual(snap["collaboration"]["recent"], [])
        self.assertEqual(snap["tokens"], 20)
        self.assertEqual(next(p for p in snap["profiles"] if p["id"]=="codex")["usage"], dict(input=13,output=7))
        self.assertFalse(snap["organization"]["firstRun"])
        self.assertFalse(o.watches[first]["enabled"])
        second = o.submit("새 대화", project=project, search_mode="off")
        self.assertEqual(o.jobs[second]["projectContext"]["relatedConversations"], [])
        o.manage_thread(first, "restore")
        self.assertFalse(o.watches[first]["enabled"])
        self.assertEqual(o.jobs[first]["result"], "비공개로 되돌릴 내용 결과")

    def test_stale_actions_cannot_resurrect_deleted_threads(self):
        o = self.office
        ident = self.completed("원문", message_id="same-request-001")
        o.manage_thread(ident, "delete")
        actions = [lambda:o.conversation(ident),lambda:o.detail(ident),lambda:o.move_thread(ident,None),
                   lambda:o.send_chat("원문",message_id="same-request-001"),
                   lambda:o.send_chat("계속",thread=ident,message_id="followup-001"),
                   lambda:o.send_chat("분기",source_job=ident,message_id="branch-001"),
                   lambda:o.submit("직접 분기",parent=ident),lambda:o.control(ident,"resume")]
        for action in actions:
            with self.subTest(action=action),self.assertRaisesRegex(ValueError,"휴지통"):
                action()
        self.assertEqual(len(o.jobs),1)

    def test_deleted_work_is_excluded_from_employee_experience(self):
        from test_organization import enable
        from office import workflow
        o=self.office
        roster=enable(o,tasks="앱 개발")
        person=next(m for m in roster["members"] if m["function"]=="code")
        project=o.save_project(None,"업무 기억 확인","",[])["id"]
        first=self.completed("이전 구현",project=project)
        stage=workflow.stage("implementation","code","구현","")
        stage.update(state="done",authorMember=person["id"],draft={"summary":"이전 구현 내용"})
        o.jobs[first]["stages"]=[stage]
        second=o.jobs[o.submit("후속 구현",project=project,search_mode="off")]
        self.assertTrue(o.org.experience(second,person["id"]))
        o.manage_thread(first,"delete")
        self.assertEqual(o.org.experience(second,person["id"]),[])
        self.assertEqual(o.org.performance()[0][person["id"]]["jobs"],[])
        o.manage_thread(first,"restore")
        self.assertTrue(o.org.experience(second,person["id"]))

    def test_delete_stops_active_provider_and_restore_does_not_restart(self):
        o = self.office
        started = threading.Event()
        stopped = threading.Event()
        def author(data,schema,stop):
            started.set()
            stop.wait(3)
            if stop.is_set():stopped.set()
            return route()
        o.provider = ScriptedProvider(author)
        ident = o.submit("짧은 질문", search_mode="off")
        with o.lock:o.dispatch()
        self.assertTrue(started.wait(1))
        o.manage_thread(ident,"delete")
        self.assertTrue(stopped.wait(1))
        wait_for(lambda:not o.live)
        o.manage_thread(ident,"restore")
        self.assertEqual(o.jobs[ident]["status"],"cancelled")
        self.assertEqual(o.jobs[ident]["result"],"")
        self.assertEqual(len(o.provider.calls),1)

    def test_bridge_validation_and_failed_rename_do_not_mutate(self):
        o = self.office
        ident = self.completed("원문")
        with patch("office.desktop.connection",return_value={}):bridge=Bridge(o)
        for title in ("", "  ", "줄\n바꿈", "a"*101, None):
            with self.assertRaises(ValueError):bridge.request("threadManage",dict(thread=ident,action="rename",title=title))
        self.assertEqual(o.thread_state,{})
        bridge.request("threadManage",dict(thread=ident,action="pin"))
        self.assertTrue(o.snapshot()["threads"][0]["pinned"])
        for action in ("purge","invalid"):
            with self.assertRaises(ValueError):bridge.request("threadManage",dict(thread=ident,action=action))


if __name__ == "__main__":unittest.main()
