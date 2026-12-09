"""Real storage and request routing, isolated from user accounts and workspaces."""
from pathlib import Path
import copy
import tempfile
import unittest
from unittest.mock import patch

from office import backup, materials, roles
from office.desktop import Bridge
from office.engine import Office
from historical_office import HistoricalOffice
from test_organization import enable


class WorkPreferences(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.o=None
        self.reopen()
        self.addCleanup(lambda:self.o.close())

    def reopen(self,cls=Office):
        if self.o:self.o.close()
        self.o=cls(self.home,start=False)
        with patch("office.desktop.connection",return_value={}):
            self.b=Bridge(self.o)
        self.o.health.update(codex=dict(state="ready"),claude=dict(state="ready"))

    def send(self,**kw):
        data=dict(command="두 방법을 설명해 줘",mode="question",messageId="request-%05d"%len(self.o.jobs),searchMode="off",mcpServers=[])
        return self.b.request("primarySend",{**data,**kw})

    def settings(self,rows):
        self.b.request("configure",dict(provider="codex",limit=2,workPreferences=rows))

    def project(self,**kw):
        return self.b.request("projectSave",dict(name="새 과제",instructions="",skills=[],**kw))["id"]

    def test_old_defaults_retired_project_and_request_roles_survive_restart(self):
        role=roles.save_profile(self.o,None,"편집자","근거와 표현을 확인한다.",None)["target"]
        prefs={"web":{"role":role,"partner":"claude"}}
        ident=self.project()
        self.o.settings["workPreferences"]=prefs
        self.o.projects[ident]["workPreferences"]={"web":{"author":"claude","partner":"codex"}}
        self.o.save(meta=("settings","projects"))
        self.reopen()
        active={"web":{"author":"claude"}}
        self.assertNotIn("workPreferences",self.o.snapshot()["settings"])
        self.assertEqual(self.o.project_settings(ident)["workPreferences"],active)
        self.assertEqual(self.o.snapshot()["projects"][0]["workPreferences"],active)
        first=self.send(project=ident,messageId="repeat-00001")
        job=self.o.jobs[first["job"]]
        self.assertEqual(job["provider"],"claude")
        self.assertFalse(job.get("workRole"))
        self.assertFalse(job["flow"].get("comparison") or job["flow"].get("debateAccount") or job["flow"].get("reviewAccount"))
        self.assertEqual(self.send(project=ident,messageId="repeat-00001")["job"],first["job"])
        self.assertEqual(len(self.o.jobs),1)
        self.project(id=ident,defaultRole="practice:writer")
        self.assertEqual(self.o.jobs[self.send(project=ident)["job"]]["workRole"]["target"],"practice:writer")
        explicit=self.send(project=ident,workRole=role)
        self.assertEqual(self.o.jobs[explicit["job"]]["workRole"]["description"],"근거와 표현을 확인한다.")
        skipped=self.o.jobs[self.send(project=ident,account="codex",workRole="@auto")["job"]]
        self.assertEqual(skipped["provider"],"codex")
        self.assertFalse(skipped.get("workRole"))
        self.assertEqual(self.o.jobs[self.send(project=ident)["job"]]["workRole"]["target"],"practice:writer")
        self.settings({})
        self.project(id=ident,defaultRole="",workPreferences={})
        self.reopen()
        self.assertFalse(self.o.project_settings(ident)["workPreferences"])
        self.assertEqual(self.o.projects[ident]["workPreferences"],{"web":{"partner":"codex"}})
        self.assertEqual(self.o.settings["workPreferences"],prefs)
        self.assertEqual(self.o.jobs[explicit["job"]]["workRole"]["target"],role)
        for mode in ("question","ideas","development","document"):
            with self.subTest(mode=mode):
                self.assertFalse(self.o.jobs[self.send(project=ident,mode=mode)["job"]].get("workRole"))

    def test_invalid_settings_do_not_mutate_other_choices(self):
        before=copy.deepcopy(self.o.settings)
        for rows in [{"bad":{}},{"web":{"role":"practice:writer"}},{"web":{"partner":"claude"}}]:
            with self.assertRaises(ValueError):self.settings(rows)
            self.assertEqual(self.o.settings,before)
        for row in [{"author":"missing"},{"role":"practice:writer"},{"partner":"claude"}]:
            with self.assertRaises(ValueError):self.project(workPreferences={"web":row})
        self.assertFalse(self.o.projects)

    def old_access(self,privacy="connected"):
        self.reopen(HistoricalOffice)
        enable(self.o,tasks="앱 개발",privacy=privacy)
        role=next(r for r in roles.catalog(self.o) if r.get("phase")=="author")
        owner=role["room"]
        project=self.o.save_project(None,"이전 자료","",[],{"old.txt":"private"},file_access={"old.txt":[owner]},autonomy="manual",default_role=role["target"])["id"]
        # Earlier projects had no marker. Preserve the exact group IDs across upgrade.
        self.o.projects[project].pop("protectedContext")
        self.o.projects[project].pop("workPreferences")
        self.o.save(meta="projects")
        state=copy.deepcopy(self.o.org_state)
        self.reopen()
        self.assertEqual(self.o.org_state,state)
        return project,role

    def test_public_collaboration_with_saved_roles_preserves_existing_project_boundary(self):
        ident,role=self.old_access()
        p=self.o.project_settings(ident)
        self.assertTrue(p["protectedContext"])
        self.assertEqual(p["autonomy"],"manual")
        self.assertEqual(p["defaultRole"],role["target"])
        self.assertEqual(p["fileAccess"],{"old.txt":[role["room"]]})
        job=self.o.jobs[self.send(project=ident,projectFiles=["old.txt"],account="codex")["job"]]
        self.assertEqual(materials.readers(self.o,job),{role["room"]})
        self.assertTrue(job["organization"])
        for extra in [dict(project=ident),dict(project=ident,projectFiles=["old.txt"]),dict(workRole=role["target"])]:
            with self.assertRaisesRegex(ValueError,"열람"):
                self.send(account="codex",compareAccounts=["claude"],**extra)
        public=self.project()
        self.reopen()
        self.assertFalse(self.o.project_settings(public)["protectedContext"])
        for extra in ({},{"project":public}):
            r=self.send(account="codex",compareAccounts=["claude"],**extra)
            pair=self.o.chat_turns(r["thread"])
            self.assertEqual(len(pair),2)
            self.assertTrue(all(not j["practicePack"]["policies"] for j in pair))
            self.assertTrue(all(not j.get("organization") and not j.get("workRole") for j in pair))
        self.assertEqual(self.o.project_settings(ident)["fileAccess"],p["fileAccess"])

    def test_trashed_project_and_saved_limits_survive_restoration(self):
        ident,role=self.old_access()
        self.o.projects[ident].pop("protectedContext")
        self.o.manage_project(ident,"delete")
        self.reopen()
        self.o.manage_project(ident,"restore")
        self.assertTrue(self.o.project_settings(ident)["protectedContext"])
        self.assertEqual(self.o.project_settings(ident)["fileAccess"],{"old.txt":[role["room"]]})
        with self.assertRaisesRegex(ValueError,"열람"):
            self.send(project=ident,account="codex",compareAccounts=["claude"])

    def test_local_only_cannot_be_overridden_by_comparison_or_project_defaults(self):
        self.old_access("local")
        for extra in ({},{"compareAccounts":["claude"]},{"debateAccount":"claude"}):
            with self.assertRaises(ValueError):self.send(account="codex",**extra)
        self.assertFalse(self.o.jobs)
        self.assertEqual(self.o.org_state["profile"]["privacy"],"local")

    def test_history_labels_are_read_only_projections_and_user_text_is_verbatim(self):
        j=self.o.jobs[self.send(account="codex")["job"]]
        original="비서실이라는 단어를 포함한 원문"
        j.update(thread="office-dot",specialist="secretariat",command=original,result=original,status="done")
        j["stages"][0].update(title="비서실 브리핑",lastActor="비서실")
        j["events"][-1].update(agent="비서실",text="비서실 전담 비서에게 배정했습니다.")
        before=copy.deepcopy(j)
        view=self.o.detail(j["id"])
        self.assertEqual(view["command"],original)
        self.assertEqual(view["result"],original)
        self.assertEqual(view["stages"][0]["title"],"브리핑")
        self.assertNotIn("비서실",str(view["events"][-1]))
        self.assertFalse(self.o.snapshot()["events"])
        self.assertEqual(j,before)

    def test_missing_old_account_does_not_break_startup_or_change_saved_binding(self):
        self.old_access()
        member=self.o.org_state["members"][0]
        member.update(account="old-disconnected",model="saved-model")
        self.o.save(meta="org_state")
        self.reopen()
        self.o.snapshot()
        self.assertEqual(self.o.org_state["members"][0]["account"],"old-disconnected")
        self.assertEqual(self.o.org_state["members"][0]["model"],"saved-model")

    def test_stored_briefing_and_schedule_restore_read_only_without_background_dispatch(self):
        a=self.o.jobs[self.send(account="codex")["job"]]
        b=self.o.jobs[self.send(account="claude")["job"]]
        c=self.o.jobs[self.send(account="claude")["job"]]
        a.update(thread="office-dot",specialist="secretariat",result="보관한 답변",status="done",usedMcpServices=["기존 출처"])
        b.update(watch=dict(source=a["id"],notes="기록",urls=["https://example.org"]),status="done",result="이전 결과")
        c.update(watch=dict(source=a["id"]),status="queued")
        self.o.watches[a["id"]]=dict(enabled=True,next=0,hours=24,urls=[],notes="이전 메모",last=b["id"],digests={"a":"b"})
        self.o.save(a,meta="watches",siblings=[b,c])
        saved=self.home/"old.sqlite3"
        backup.export(self.o.db,saved,self.home)
        self.o.close()
        self.o=None
        backup.stage(saved,self.home)
        backup.apply_pending(self.home)
        self.reopen()
        self.reopen()
        o=self.o
        w=o.watches[a["id"]]
        self.assertFalse(w["enabled"])
        self.assertTrue(w["previouslyEnabled"])
        self.assertEqual(w["digests"],{"a":"b"})
        self.assertEqual(o.conversation("office-dot")["turns"][0]["result"],"보관한 답변")
        self.assertEqual(o.detail(a["id"])["savedSources"],["기존 출처"])
        self.assertEqual(o.detail(b["id"])["result"],"이전 결과")
        self.assertEqual(o.detail(a["id"])["savedReferences"]["notes"],"이전 메모")
        with self.assertRaisesRegex(ValueError,"읽기 전용"):o.record_review(a["id"],"pass",None)
        with self.assertRaisesRegex(ValueError,"읽기 전용"):o.record_inspection(a["id"],{},0)
        self.assertTrue(all(x["archived"] for x in o.snapshot()["jobs"]))
        self.assertEqual(o.jobs[c["id"]]["status"],"cancelled")
        with o.lock:o.dispatch()
        self.assertFalse(o.live)
        for method in ("secretarySend","orgPropose","orgApprove","orgGrowth","watch","monitor"):
            with self.assertRaises(ValueError):self.b.request(method,{})
        for job in (a,b,c):
            with self.assertRaises(ValueError):self.send(thread=job["thread"])
            with self.assertRaises(ValueError):self.send(sourceJob=job["id"])
            with self.assertRaises(ValueError):o.control(job["id"],"resume")
        project=self.project()
        o.thread_projects[b["thread"]]=project
        self.assertFalse(o.project_context(project,"new").get("relatedConversations"))
        self.assertEqual(len(o.jobs),3)
