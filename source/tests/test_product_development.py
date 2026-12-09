import base64
import json
import tempfile
import threading
import unittest
from unittest.mock import patch

from office import accounts, artifacts, workflow as wf
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.provider import ModelTimeout
from test_office import ScriptedProvider, reports, wait_for, write


class ProductDevelopment(unittest.TestCase):
    def test_parallel_planning_is_sealed_before_single_opus_writer_and_resume(self):
        request = "원문표식 · 시계 앱을 만들어 주세요."
        plan = "# 확정 기획안\n\n사용자가 시간을 확인하고 표시 형식을 바꿀 수 있다."
        barrier = threading.Barrier(2)
        calls = []
        class Provider(ScriptedProvider):
            def specialist(inner, profile, model, effort, instructions, data, schema, stop, progress, work, external=None):
                sid = data["taskId"]
                calls.append((sid, profile["kind"], model, effort))
                if sid.startswith(("draft-", "review-")):
                    self.assertEqual(request, data["command"])
                    barrier.wait(timeout=5)
                if sid.startswith("draft-"):
                    self.assertNotIn("peerDraft", data)
                    return reports("초안표식 " + sid), {}
                if sid.startswith("review-"):
                    own = sid.split("-")[1]
                    self.assertEqual(data["ownDraft"], "초안표식 draft-"+own)
                    self.assertNotEqual(data["ownDraft"], data["peerDraft"])
                    return reports("검토표식 " + sid), {}
                if sid == "product-plan":
                    self.assertEqual(len(data["drafts"]), 2)
                    self.assertEqual(len(data["reviews"]), 2)
                    return reports(plan), {}
                self.assertIs(schema, wf.IMPLEMENT)
                self.assertTrue(instructions)
                payload = json.dumps(data, ensure_ascii=False)
                for marker in ("원문표식", "초안표식", "검토표식", "HANDOFF.md", "conversation", "developmentGuide"):
                    self.assertNotIn(marker, payload)
                self.assertEqual(data["command"].split("\n\n", 1)[1], plan)
                self.assertNotIn("read_chat_record", external.entries)
                self.assertIn("request_system_environment", external.entries)
                if sum(c[0] == "code" for c in calls) == 1:
                    self.assertEqual(work.saved_revision, 0)
                    work.tool("write_work_file", write("clock.py", "value = 1"))
                    self.assertEqual(work.saved_revision, 1)
                    work.tool("write_work_file", write("clock.py", "value = 1"))
                    self.assertEqual(work.saved_revision, 1)
                    raise ModelTimeout("개발 중 중단")
                self.assertEqual(work.files, {"clock.py": "value = 1"})
                self.assertIn("desktop/app.json", instructions)
                return {**reports("구현 결과"), "files":[write("clock.py", "value = 2"),
                    write("desktop/app.json", '{"name":"Clock","id":"clock-demo"}'),
                    write("desktop/index.html", "<main>Clock</main>")]}, {}
        provider = Provider(None)
        with tempfile.TemporaryDirectory() as directory, patch.object(Office, "capacity", return_value=(2, "테스트")):
            office = Office(directory, provider)
            try:
                office.settings["taskAccounts"] = {"development":{"primary":"codex"}}
                row = Bridge(office).request("chatSend", dict(mode="development", command=request, messageId="split-dev-test", searchMode="off"))
                job = office.jobs[row["job"]]
                wait_for(lambda: job["status"] == "blocked")
                self.assertEqual(job["provider"], "claude")
                item, = artifacts.available(job)
                self.assertEqual(base64.b64decode(item["data"]).decode().strip(), plan)
                self.assertEqual(calls[-1], ("code", "claude", "claude-opus-5-5", "medium"))
                self.assertEqual(set(calls[:-1]), {
                    (sid, family, model, "high") for family, model in (("claude","claude-opus-5-5"), ("codex","gpt-6.2-astra"))
                    for sid in (["draft-"+family, "review-"+family] + (["product-plan"] if family=="codex" else []))})
                self.assertEqual(len(calls), 6)
            finally:
                office.close()
            office = Office(directory, provider)
            try:
                job = office.jobs[row["job"]]
                before = job["modelCalls"]
                with patch("office.specialists.WorkingCopy.check_with_packages", autospec=True, return_value=[]) as check:
                    snapshot = Bridge(office).request("checkSavedDraft", {"id":job["id"]})
                    self.assertEqual(snapshot["fileCount"], 1)
                    self.assertIn("clock.py", check.call_args.args[0].files)
                self.assertEqual(job["modelCalls"], before)
                self.assertNotEqual(job["status"], "done")
                with patch("office.desktop_package.verify_delivery",return_value=[]) as package:
                    office.control(job["id"], "resume")
                    wait_for(lambda: job["status"] == "done")
                    package.assert_called_once()
                self.assertEqual(len(calls), 7)
                self.assertEqual(calls[-1], calls[-2])
                self.assertEqual(job["files"]["clock.py"], "value = 2")
                self.assertIn("desktop/index.html",job["files"])
                self.assertIn("구현 결과", job["result"])
                self.assertNotIn("초안표식", job["result"])
            finally:
                office.close()


    def test_developer_quota_keeps_plan_and_resumes_with_opus(self):
        models = []
        def respond(data, schema, stop):
            if schema is not wf.IMPLEMENT:
                return reports("제품 기획 본문")
            models.append(data["taskId"])
            if len(models) == 1:
                raise accounts.QuotaExhausted("claude", "구독 한도", "claude")
            return {**reports(), "files": [write("service.py", "active = True")]}
        with tempfile.TemporaryDirectory() as directory:
            provider = ScriptedProvider(respond)
            office = Office(directory, provider)
            try:
                job_id = office.submit("로컬 서비스를 구현해 주세요.", worker="development", search_mode="off")
                job = office.jobs[job_id]
                wait_for(lambda: job["status"] == "blocked")
                self.assertEqual(len(provider.calls), 6)
                self.assertTrue(artifacts.available(job))
                office.control(job_id, "resume")
                wait_for(lambda: job["status"] == "done")
                self.assertEqual([model for model, data in provider.calls if data["taskId"] == "code"], ["claude-opus-5-5"]*2)
                self.assertEqual(len(provider.calls), 7)
            finally:
                office.close()
