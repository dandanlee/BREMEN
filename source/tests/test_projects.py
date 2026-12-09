import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from office import workflow as wf
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.skills import read_skill
from test_office import ScriptedProvider, approve, reports, route, wait_for, work


def definition(name, instructions):
    return dict(id=name, name=name, description="전담 검토 요청에 적용", instructions=instructions,
                references={"references/guide.md": "기준표 Q-42"}, omitted=0)


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def start(self, callback=None):
        provider = ScriptedProvider(callback) if callback else None
        office = Office(self.tmp.name, provider, start=callback is not None)
        self.addCleanup(office.close)
        return office, provider

    def completed(self, office, command, sequence, **kwargs):
        job = office.send_chat(command, message_id=f"delivery-{sequence}", **kwargs)
        wait_for(lambda: office.detail(job["job"])["status"] == "done")
        return job

    def test_project_context_tracks_current_membership_across_conversations(self):
        office, provider = self.start(lambda d, schema, stop: route() if schema is wf.ROUTE else approve())
        one = office.save_project(None, "프로젝트 하나", "하나의 기준", [], {"기준.md": "AAA"})["id"]
        two = office.save_project(None, "프로젝트 둘", "둘의 기준", [], {"기준.md": "BBB"})["id"]
        general = self.completed(office, "일반 업무", 1)
        a = self.completed(office, "첫 번째 전용 기록", 2, project=one)
        self.completed(office, "다른 프로젝트 업무", 3, project=two)
        b = self.completed(office, "프로젝트의 다음 대화", 4, project=one)
        snapshot = office.jobs[b["job"]]["projectContext"]
        self.assertEqual(snapshot["instructions"], "하나의 기준")
        self.assertEqual(snapshot["sources"], {"기준.md": "AAA"})
        self.assertEqual([v["user"] for v in snapshot["relatedConversations"]], ["첫 번째 전용 기록"])
        self.assertNotIn("project", provider.calls[0][1])
        office.move_thread(a["thread"], two)
        c = self.completed(office, "옮긴 뒤 후속 질문", 5, thread=a["thread"])
        after = office.jobs[c["job"]]["projectContext"]
        self.assertEqual(after["sources"]["기준.md"], "BBB")
        self.assertEqual([r["user"] for r in after["relatedConversations"]], ["다른 프로젝트 업무"])
        self.assertEqual(office.jobs[a["job"]]["projectContext"]["sources"]["기준.md"], "AAA")
        # The original execution snapshot does not follow the chat into new prompts.
        self.assertNotIn("AAA", json.dumps(provider.calls[-1][1]))
        office.move_thread(a["thread"], None)
        self.assertIsNone(office.thread_projects.get(a["thread"]))
        self.assertIsNone(office.thread_projects.get(general["thread"]))
        with self.assertRaises(ValueError):
            office.send_chat("다른 프로젝트로 분기", source_job=b["job"], project=two, message_id="bad-branch")

    def test_project_trash_preserves_chats_and_restrictions_after_restart(self):
        office = Office(self.tmp.name, start=False)
        try:
            project = office.save_project(None, "프로젝트", "작성 기준", [], {"ref.txt": "자료"})["id"]
            job = office.send_chat("업무", message_id="trash-request", project=project)
            office.save_project(project, "프로젝트", "작성 기준", [], file_access={"ref.txt": ["code"]})
            office.manage_project(project, "delete")
        finally:
            office.close()

        office, _ = self.start()
        snapshot = office.snapshot()
        self.assertEqual(snapshot["projects"], [])
        self.assertEqual(snapshot["deletedProjects"], [{"id": project, "name": "프로젝트"}])
        self.assertIsNone(snapshot["threads"][0]["project"])
        self.assertEqual(office.conversation(job["thread"])["turns"][0]["command"], "업무")
        from office import materials
        self.assertEqual(materials.readers(office, office.jobs[job["job"]]), {"code"})
        office.manage_project(project, "restore")
        self.assertEqual(office.project_settings(project)["files"], ["ref.txt"])
        self.assertIsNone(office.snapshot()["threads"][0]["project"])

    def test_empty_projects_data_and_existing_chats_survive_restart(self):
        office = Office(self.tmp.name, start=False)
        try:
            old = office.submit("업데이트 전 대화")
            first = office.save_project(None, "자료실", "표로 답변", [], {"ref.txt": "v1"})["id"]
            second = office.save_project(None, "빈 프로젝트", "", [])["id"]
            office.move_thread(old, first)
            job = office.send_chat("새 대화", message_id="new-message", project=first)
            office.save_project(first, "수정한 이름", "수정된 지침", [], {"new.txt": "v2"}, ["ref.txt"])
        finally:
            office.close()
        again = Office(self.tmp.name, start=False)
        try:
            self.assertEqual(again.project_settings(first)["files"], ["new.txt"])
            self.assertEqual(again.jobs[job["job"]]["projectContext"]["sources"], {"ref.txt": "v1"})
            snap = again.snapshot()
            self.assertEqual({p["id"] for p in snap["projects"]}, {first, second})
            self.assertTrue(all(t["project"] == first for t in snap["threads"]))
            self.assertNotIn("표로 답변", json.dumps(snap, ensure_ascii=False))
            self.assertEqual(again.conversation(old)["turns"][0]["command"], "업데이트 전 대화")
        finally:
            again.close()

    def test_skill_body_and_reference_reach_only_assigned_author_and_peer(self):
        def model(d, schema, stop):
            if schema is wf.SKILL_ROUTE:
                return dict(route(), skillAssignments=[{"skill": "quality-note", "group": "qa"}])
            if schema is wf.REVIEW:
                return approve()
            return reports(d["skills"][0]["instructions"] + " · " + d["skills"][0]["references"]["references/guide.md"])

        office, provider = self.start(model)
        office.register_skill(definition("quality-note", "짧은 품질 보고"), "qa")
        office.register_skill(definition("unused", "전달 제외 전용 문서"), "code")
        project = office.save_project(None, "검수 프로젝트", "", ["quality-note", "unused"])["id"]
        task = self.completed(office, "@quality-note 검토", 1, project=project)
        calls = [d for _, d in provider.calls]
        self.assertEqual([d["department"] for d in calls], ["헤드오피스"]*2 + ["QA"]*2)
        for d in calls[:2]:
            self.assertNotIn("skills", d)
            self.assertNotIn("짧은 품질 보고", json.dumps(d, ensure_ascii=False))
        for d in calls[2:]:
            self.assertEqual([s["name"] for s in d["skills"]], ["quality-note"])
            self.assertNotIn("전달 제외 전용 문서", json.dumps(d, ensure_ascii=False))
        self.assertEqual(calls[2]["role"], "author")
        self.assertEqual(calls[3]["role"], "reviewer")
        turn = office.conversation(task["thread"])["turns"][0]
        self.assertEqual(turn["result"], "짧은 품질 보고 · 기준표 Q-42")
        self.assertEqual(turn["skills"], [{"name": "quality-note", "groups": ["qa"], "explicit": True}])
        self.assertNotIn("skillPack", office.detail(task["job"]))

    def test_unused_project_skill_keeps_simple_question_at_one_call(self):
        def model(d, schema, stop):
            return dict(route(), skillAssignments=[]) if schema is wf.SKILL_ROUTE else approve()

        office, provider = self.start(model)
        office.register_skill(definition("quality-note", "품질 업무에서만 사용"), "auto")
        project = office.save_project(None, "공통", "", ["quality-note"])["id"]
        job = self.completed(office, "SMTP를 한 줄로 설명해 주세요.", 1, project=project)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(office.detail(job["job"])["skills"], [])
        self.assertEqual({m for m, _ in provider.calls}, {"gpt-6-luna"})

    def test_two_specialties_return_one_approved_answer_without_writing_files(self):
        assignments = [{"skill":"interface-note","group":"design"}, {"skill":"impl-note","group":"code"}]
        def model(d, schema, stop):
            if schema is wf.SKILL_ROUTE:
                return dict(route(), skillAssignments=assignments)
            if schema is wf.REVIEW:
                return approve()
            if d["department"] == "헤드오피스":
                return reports(" / ".join(sorted(item["report"] for item in d["handoffs"])))
            return reports(d["skills"][0]["instructions"])

        office, provider = self.start(model)
        office.register_skill(definition("interface-note", "화면 기준"), "auto")
        office.register_skill(definition("impl-note", "구현 기준"), "code")
        job = self.completed(office, "두 보고서를 종합해 주세요.", 1, skills=["interface-note", "impl-note"])
        self.assertEqual(office.detail(job["job"])["result"], "구현 기준 / 화면 기준")
        self.assertEqual(office.jobs[job["job"]]["files"], {})
        self.assertEqual(len(provider.calls), 8)
        self.assertNotIn("skills", provider.calls[-1][1])

    def test_required_skills_cannot_be_ignored_or_sent_to_unassigned_groups(self):
        pack={"qc":dict(definition("qc","체크"),group="qa",explicit=True)}
        for assignments in ([], [{"skill":"qc","group":"code"}], [{"skill":"foreign","group":"qa"}]):
            with self.assertRaises(ValueError):
                wf.assigned_stages(dict(route(),skillAssignments=assignments), "검토", pack)
        r=dict(route("change",[work("code","변경")]),skillAssignments=[{"skill":"qc","group":"qa"}])
        _,_,stages=wf.assigned_stages(r, "수정 요청", pack)
        self.assertEqual([(s["group"],s["skills"]) for s in stages if s.get("skills")],[("qa",["qc"])])

    def test_upload_preview_register_update_and_frozen_per_job(self):
        root = Path(self.tmp.name)/"sample"
        root.mkdir()
        main = root/"SKILL.md"
        fmt = "---\nname: Sample\ndescription: >-\n  업무 담당자의\n  작성 지침\n---\n"
        main.write_text(fmt+"기존 본문")
        office, _ = self.start()
        with patch("office.desktop.connection", return_value={"codex":"chatgpt","api":False}):
            bridge = Bridge(office)
        preview = bridge.request("previewSkillFile", {"path":str(root)})
        self.assertEqual(preview["description"], "업무 담당자의 작성 지침")
        registered = bridge.request("registerSkill", {"key":preview["key"],"group":"qa"})
        project = bridge.request("projectSave",{"name":"검수","skills":[registered["id"]]})
        req = {"command":"$sample 첫 요청","project":project["id"],"messageId":"request-once"}
        first = bridge.request("chatSend", req)
        main.write_text(fmt+"새 본문")
        second = bridge.request("previewSkillFile", {"path":str(main)})
        self.assertTrue(second["existing"])
        bridge.request("registerSkill", {"key":second["key"],"group":"code"})
        self.assertEqual(bridge.request("chatSend", req), first)
        frozen = office.jobs[first["job"]]["skillPack"]["sample"]
        self.assertEqual((frozen["instructions"],frozen["group"]), ("기존 본문","qa"))
        self.assertTrue(frozen["explicit"])
        self.assertEqual(office.skills["sample"]["instructions"], "새 본문")


class SkillFileTests(unittest.TestCase):
    def test_selected_files_and_archives_only_import_supported_material(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = "---\nname: indicator\ndescription: 지표 검토\n---\n[정의](references/metrics.md) 적용"
            main = root/"SKILL.md"
            main.write_text(raw)
            (root/"references").mkdir()
            (root/"references/metrics.md").write_text("지표 정의")
            (root/"references/extra.txt").write_text("폴더로 선택한 참고 자료")
            (root/"references/linked.md").symlink_to(root/"private.txt")
            (root/"private.txt").write_text("개인 파일")
            (root/"scripts").mkdir()
            (root/"scripts/work.py").write_text("raise RuntimeError()")
            self.assertEqual(set(read_skill(main)["references"]), {"references/metrics.md"})
            expected = {"references/metrics.md", "references/extra.txt"}
            self.assertEqual(set(read_skill(root)["references"]), expected)
            archive = root/"indicator.skill"
            with zipfile.ZipFile(archive,"w") as z:
                z.writestr("indicator/SKILL.md", raw)
                z.writestr("indicator/references/metrics.md", "지표 정의")
                z.writestr("indicator/references/extra.txt", "폴더로 선택한 참고 자료")
                z.writestr("indicator/../private.txt", "밖")
                z.writestr("indicator/scripts/work.py", "raise RuntimeError()")
            spec=read_skill(archive)
            self.assertEqual(set(spec["references"]), expected)
            self.assertGreaterEqual(spec["omitted"], 2)
            main.write_text("잘못된 형식")
            with self.assertRaises(ValueError):
                read_skill(main)
