"""Project integration tests use the real scheduler with a scripted author, never a subscription."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from office import accounts, chat_modes, project_folders as folders
from office.engine import Office
from office.desktop import Bridge
from test_office import reports, write, wait_for


class Author:
    def __init__(self):self.seen=[]
    def specialist(self,profile,model,effort,instructions,data,schema,stop,progress,work,external=None):
        self.seen.append(dict(work.files))
        n=int(work.files["value.py"].split("=")[1])+1
        return dict(reports(),files=[write("value.py",f"n={n}\n"),write("src/note.txt","saved")],artifacts=[]),{}


class ProjectTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name).resolve()
        self.dest=self.base/"한글 프로젝트"
        self.dest.mkdir()
        (self.dest/"value.py").write_text("n=1\n")
        (self.dest/".env").write_text("secret")
        (self.dest/"credentials.json").write_text("private")
        self.store=self.base/"store"
        self.author=Author()
        self.start()

    def start(self):
        self.o=Office(self.store,self.author,start=False)
        self.addCleanup(self.close)
        with patch("office.desktop.connection",return_value={}):
            self.bridge=Bridge(self.o)

    def close(self):
        if self.o:self.o.close();self.o=None

    def link(self):
        p=self.bridge.request("nativeProjectFolder",dict(path=str(self.dest)))
        self.project=self.bridge.request("projectSave",dict(name="local",folderChoice=p["key"]))["id"]
        with self.assertRaises(ValueError):
            self.bridge.request("projectSave",dict(name="other",folderChoice=p["key"]))
        with self.assertRaises(ValueError):
            self.bridge.request("projectSave",dict(name="other",folderChoice=str(self.dest)))

    def send(self,**changes):
        args=dict(command="파이썬 소스 코드를 수정해 주세요",project=self.project,mode="development",
                  messageId="linked-test-"+str(len(self.o.jobs)),searchMode="off",mcpServers=[],account="codex")
        args.update(changes)
        return self.o.jobs[self.bridge.request("primarySend",args)["job"]]

    def finish(self,j):
        def drive():
            self.o.dispatch()
            return j["status"] not in ("queued","running")
        wait_for(drive)
        self.assertEqual(j["status"],"done",j.get("error"))

    def test_real_engine_persist_refresh_and_backup(self):
        self.link()
        self.close();self.start()
        self.assertEqual(self.o.project_settings(self.project)["folderPath"],str(self.dest))
        j=self.send()
        self.assertEqual(j["files"],{"value.py":"n=1\n"})
        self.finish(j)
        self.assertEqual((self.dest/"value.py").read_text(),"n=2\n")
        self.assertEqual((self.dest/"src/note.txt").read_text(),"saved")
        report=self.o.conversation(j["thread"])["turns"][0]["folderReport"]
        self.assertEqual(report["state"],"saved")
        self.assertEqual((self.store/"folder-backups"/report["backup"]/"original/value.py").read_text(),"n=1\n")
        (self.dest/"value.py").write_text("n=12\n")
        second=self.send(thread=j["thread"])
        self.finish(second)
        self.assertEqual((self.dest/"value.py").read_text(),"n=13\n")
        self.assertEqual((self.dest/".env").read_text(),"secret")
        self.assertNotIn("folderWork",self.send(useFolder=False))
        self.assertEqual(self.author.seen[-1]["value.py"],"n=12\n")

    def test_external_change_is_never_overwritten(self):
        self.link();j=self.send()
        j["files"]={"src/a.py":"pass","value.py":"changed"}
        (self.dest/"value.py").write_text("external")
        folders.publish(self.o,j)
        self.assertEqual(j["folderWork"]["report"]["state"],"conflict")
        self.assertEqual((self.dest/"value.py").read_text(),"external")
        self.assertFalse((self.dest/"src/a.py").exists())

    def test_read_only_revoke_and_deletion(self):
        self.link();j=self.send(editPermission="read")
        j["files"]["value.py"]="no"
        folders.publish(self.o,j)
        self.assertEqual(j["folderWork"]["report"]["state"],"read")
        pending=self.send()
        self.bridge.request("projectSave",dict(id=self.project,name="local",folderChoice=False))
        pending["files"]["value.py"]="no"
        folders.publish(self.o,pending)
        self.assertEqual(pending["folderWork"]["report"]["state"],"conflict")
        self.assertEqual((self.dest/"value.py").read_text(),"n=1\n")
        self.assertNotIn("folderWork",self.send())
        self.link();j=self.send()
        j["files"].clear();folders.publish(self.o,j)
        self.assertEqual(j["folderWork"]["report"]["preserved"],["value.py"])
        self.assertTrue((self.dest/"value.py").exists())

    def test_symlinks_folder_replacement_and_restored_db(self):
        elsewhere=self.base/"outside";elsewhere.mkdir()
        (self.dest/"link").symlink_to(elsewhere,target_is_directory=True)
        self.link();j=self.send()
        j["files"]["link/x.py"]="escape"
        folders.publish(self.o,j)
        self.assertEqual(j["folderWork"]["report"]["state"],"conflict")
        self.assertFalse((elsewhere/"x.py").exists())
        grant=self.o.projects[self.project]["folder"]
        with self.assertRaises(ValueError):folders.snapshot(self.base/"another",self.project,grant)
        self.dest.rename(self.base/"original");self.dest.mkdir()
        with self.assertRaises(ValueError):self.send()

    def test_task_preferences_follow_connections_and_explicit_choices(self):
        self.o.settings["provider"]="claude"
        self.o.health={k:dict(state="ready") for k in ("codex","claude","gemini","cursor")}
        choices=self.o.snapshot()["settings"]["routing"]
        self.assertEqual(choices["automatic"],dict(web="codex",ideas="codex",debate="codex",development="claude",document="claude"))
        for n,(mode,want) in enumerate([("ideas","codex"),("question","codex"),("development","claude"),("document","claude")]):
            item=self.o.send_chat("테스트",message_id="defaults-"+str(n),mode=mode,primary=True,search_mode="off")
            self.assertEqual(self.o.jobs[item["job"]]["profileId"],want)
        self.o.health["claude"]["state"]="signed-out"
        self.assertEqual(set(chat_modes.defaults(self.o)["automatic"].values()),{"codex"})
        self.o.health["claude"]["state"]="ready";self.o.health["codex"]["state"]="signed-out"
        self.assertEqual(set(chat_modes.defaults(self.o)["automatic"].values()),{"claude"})
        self.o.health["codex"]["state"]="ready"
        self.o.settings["taskAccounts"]={"ideas":{"primary":"claude"}}
        for n,(explicit,want) in enumerate([(None,"claude"),("codex","codex")]):
            row=self.o.send_chat("질문",message_id="explicit-"+str(n),mode="ideas",account=explicit,primary=True,search_mode="off")
            self.assertEqual(self.o.jobs[row["job"]]["profileId"],want)

    def test_login_is_distinct_from_execution(self):
        snap=self.o.snapshot()
        self.assertEqual([p["kind"] for p in snap["loginProfiles"]],["cursor"])
        self.assertNotIn("antigravity",[s["id"] for s in snap["accountServices"]])
        with patch.dict(os.environ,CURSOR_API_KEY="ignore",GOOGLE_API_KEY="ignore",AGY_ADC_AUTH="true"), \
             patch.object(accounts,"login_binary",return_value="/test/tool"),patch.object(subprocess,"run") as run:
            for kind,flags,payload in [("gemini",["usage","--json"],dict(quotas=[])),
                                       ("cursor",["status","--format","json"],dict(isAuthenticated=True,email="user@example.org"))]:
                run.return_value=subprocess.CompletedProcess([],0,json.dumps(payload),"")
                self.assertEqual(accounts.inspect_profile(dict(kind=kind))["state"],"ready")
                self.assertEqual(run.call_args.args[0][1:],flags)
                self.assertFalse({"CURSOR_API_KEY","GOOGLE_API_KEY","AGY_ADC_AUTH"} & run.call_args.kwargs["env"].keys())
                with self.assertRaises(accounts.SubscriptionError):accounts.require_enabled(kind)
                run.return_value=subprocess.CompletedProcess([],1,"","Please sign in")
                self.assertEqual(accounts.inspect_profile(dict(kind=kind))["state"],"signed-out")
