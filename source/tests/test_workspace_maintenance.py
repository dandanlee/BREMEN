import json
import selectors
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from office import maintenance, presets
from office.desktop import Bridge
from office.engine import Office


class WorkspaceMaintenanceTests(unittest.TestCase):
    def test_skill_edits_keep_assignments_and_freeze_existing_jobs(self):
        with tempfile.TemporaryDirectory() as temp:
            o = Office(temp, start=False)
            try:
                b = Bridge(o)
                item = b.request("writeSkill", dict(name="검토", description="초안", instructions="원래 지침"))
                key = item["id"]
                spec = {**o.skills[key], "references":{"references/note.md":"원본"}}
                o.register_skill(spec, "design")
                project = o.save_project(None, "문서", "", [key])["id"]
                original = o.send_chat("발표 자료 만들어줘", message_id="skill-before", project=project,
                                       skills=[key], artifact_format="pptx")["job"]
                for source, ident in (("library", key), ("builtin", "bremen.deck-design")):
                    location = dict(id=ident, source=source)
                    form = b.request("skillEditGet", location)
                    edit = {**location, **form, "name":"디자인 / 검토", "instructions":"수정된 지침",
                            "references":{path:"수정된 참고 자료" for path in form["references"]}}
                    self.assertTrue(b.request("skillUpdate", edit))
                    with self.assertRaisesRegex(ValueError, "다시 열어"):
                        b.request("skillUpdate", edit)
                current = o.send_chat("발표 자료 만들어줘", message_id="skill-after", project=project,
                                      skills=[key], artifact_format="pptx")["job"]
                self.assertEqual(o.project_settings(project)["skills"], [key])
                self.assertEqual(o.skills[key]["group"], "design")
                self.assertEqual(o.jobs[original]["skillPack"][key]["instructions"], "원래 지침")
                self.assertEqual(o.jobs[current]["skillPack"][key]["instructions"], "수정된 지침")
                self.assertEqual(o.jobs[current]["practicePack"]["skills"]["bremen.deck-design"]["instructions"], "수정된 지침")
                self.assertNotEqual(o.jobs[original]["practicePack"]["skills"]["bremen.deck-design"]["instructions"], "수정된 지침")
                self.assertNotEqual(presets.CATALOG["bremen.deck-design"]["instructions"], "수정된 지침")
            finally:
                o.close()
            o = Office(temp, start=False)
            try:
                self.assertEqual(o.skills[key]["references"]["references/note.md"], "수정된 참고 자료")
                self.assertEqual(o.skill_spec("bremen.deck-design", "builtin")["name"], "디자인 / 검토")
            finally:
                o.close()

    def test_scopes_and_restart(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            o = Office(root, start=False)
            try:
                b = Bridge(o)
                skill = b.request("writeSkill", dict(name="스킬", description="설명", instructions="지침"))
                project = o.save_project(None, "보존 프로젝트", "", [skill["id"]], {"자료.txt":"프로젝트 자료"})["id"]
                for thread in ("일반 대화", "휴지통"):
                    meta = o.send_chat(thread, message_id="thread-" + str(len(o.jobs)).zfill(3), project=project)
                    o.manage_thread(meta["thread"], "delete" if thread == "휴지통" else "pin")
                old=o.jobs[o.send_chat("이전 기록",message_id="previous-brief")["job"]]
                old.update(thread="office-dot",specialist="secretariat",status="done")
                o.save(old)
                o.connections = {"one":{"key":"1"*32}}
                o.save(meta="connections")
                o.db.execute("insert into meta values ('document:abc','\"첨부\"')")
                o.db.commit()
                (root/"mcp-servers.json").write_text(json.dumps({"server":{"slot":"2"*32}}))
            finally:
                o.close()
            (root/"Workspace").mkdir()
            external = root/"Workspace"/"user-file.txt"
            external.write_text("보존")
            with self.assertRaises(ValueError):
                maintenance.stage(root, {"action":"workspace","confirmation":""})
            maintenance.stage(root, {"action":"conversations","confirmation":"대화 전체 삭제"})
            maintenance.apply_pending(root)
            o = Office(root, start=False)
            try:
                self.assertFalse(o.jobs or o.thread_state or o.thread_projects or o.watches)
                self.assertIsNone(o.meta("document:abc", None))
                self.assertIn(skill["id"], o.skills)
                self.assertEqual(o.projects[project]["files"]["자료.txt"], "프로젝트 자료")
                self.assertIn("one", o.connections)
                self.assertTrue(o.mcp.rows)
            finally:
                o.close()
            maintenance.stage(root, {"action":"workspace","confirmation":"초기화"})
            with patch("office.maintenance.keychain") as keys:
                maintenance.apply_pending(root)
                self.assertCountEqual([c.args for c in keys.call_args_list], [("delete","1"*32),("delete","2"*32)])
            maintenance.apply_pending(root)
            o = Office(root, start=False)
            try:
                self.assertTrue(o.snapshot()["organization"]["firstRun"])
                self.assertFalse(o.jobs or o.projects or o.skills or o.connections or o.mcp.rows)
                self.assertEqual(external.read_text(),"보존")
            finally:
                o.close()

    def test_desktop_accepts_new_work_after_both_operations(self):
        with tempfile.TemporaryDirectory() as temp:
            with subprocess.Popen([sys.executable,"-Bu","-m","office.desktop","--data",temp],
                                  stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True) as p:
                with selectors.DefaultSelector() as events:
                    events.register(p.stdout,selectors.EVENT_READ)
                    def request(method, **params):
                        p.stdin.write(json.dumps(dict(id=method,method=method,params=params))+"\n")
                        p.stdin.flush()
                        self.assertTrue(events.select(25),method)
                        response=json.loads(p.stdout.readline())
                        self.assertEqual(response["id"],method)
                        return response
                    try:
                        key=request("writeSkill",name="검토",description="설명",instructions="지침")["value"]["id"]
                        self.assertIn("error",request("officeMaintenance",action="workspace",confirmation=""))
                        self.assertTrue(request("officeMaintenance",action="conversations",confirmation="대화 전체 삭제")["value"])
                        self.assertEqual(request("skillEditGet",id=key,source="library")["value"]["name"], "검토")
                        self.assertTrue(request("officeMaintenance",action="workspace",confirmation="초기화")["value"])
                        self.assertIn("error",request("skillEditGet",id=key,source="library"))
                        self.assertEqual(request("projectSave",name="새 프로젝트")["value"]["name"], "새 프로젝트")
                    finally:
                        p.stdin.close()
                        try:
                            p.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            p.kill()
