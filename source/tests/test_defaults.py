import base64
import io
import json
import os
import posixpath
import tempfile
from contextlib import closing
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from office import accounts, artifacts, presets, roles, workflow
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.provider import AgentError, ModelProvider
from test_office import ScriptedProvider, reports, wait_for
from test_organization import enable

FIXTURE=Path(__file__).parent/"fixtures/studio_lesson.json"
REQUEST="태블로 스튜디오 교육자료 10장 이내로 만들어줘\nppt임."

class DefaultsTests(unittest.TestCase):
    def office(self,fn=None):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        o=Office(root.name,ScriptedProvider(fn or (lambda *args:reports("완료"))),start=False)
        self.addCleanup(o.close)
        return o,Bridge(o)

    def test_chat_presentation_full_path_and_official_sources(self):
        class Provider(ScriptedProvider):
            def research(self,*args,**kwargs):
                return [dict(url="https://help.tableau.com/current/pro/desktop/en-us/tableau-studio.htm",title="Studio",
                             text="연결한 데이터에서 시각화를 만듭니다.",id="W1",kind="web")],{}
        o,b=self.office()
        def author(data,schema,_):
            self.assertIs(schema,workflow.ARTIFACT)
            self.assertEqual(data["evidence"][0]["id"],"W1")
            self.assertIn("교육·실습 설계",[s["name"] for s in data["recommendedSkills"]])
            return dict(summary="8장 교육자료",artifacts=[dict(name="교육.pptx",content=FIXTURE.read_text())])
        o.provider=Provider(author)
        j=o.jobs[b.request("chatSend",dict(command=REQUEST,messageId="training-deck-regression"))["job"]]
        self.assertEqual((j["specialist"],j["requiredFormats"],j["evidence"]["status"]),("document",["pptx"],"pending"))
        with o.lock:o.dispatch()
        wait_for(lambda:j["status"] in ("done","blocked","failed"))
        self.assertEqual(j["status"],"done",j["error"])
        self.assertEqual([(s["id"],s["validation"]) for s in j["stages"]],[("artifact","local")])
        self.assertEqual(len(o.provider.calls),1)
        self.assertEqual(j["stages"][0]["history"][-1]["tier"],"advanced")
        checks=j["artifacts"][0]["checks"]
        self.assertEqual((checks["slideCount"],checks["visuals"]),(8,dict(tables=1,charts=1,diagrams=1,exercises=2)))
        self.assertEqual([x["slide"] for x in checks["hyperlinks"]],[2,4,5])
        self.assertIn("발표 시각 설계",o.conversation(j["thread"])["turns"][0]["appliedRecommendations"])
        raw=base64.b64decode(b.request("artifactData",dict(id=j["id"],name="교육.pptx"))["data"])
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for path in archive.namelist():
                if path.endswith(".rels"):
                    for link in ET.fromstring(archive.read(path)):
                        if link.get("TargetMode")!="External":
                            parent=posixpath.dirname(posixpath.dirname(path))
                            self.assertIn(posixpath.normpath(posixpath.join(parent,link.get("Target"))),archive.namelist())
            chart=ET.fromstring(archive.read("ppt/charts/chart6.xml"))
            self.assertEqual(chart.find(".//{*}valAx/{*}scaling/{*}min").get("val"),"0")
            self.assertEqual([v.text for v in chart.findall(".//{*}cat/{*}strRef/{*}strCache/{*}pt/{*}v")],["1월","2월","3월"])
            with zipfile.ZipFile(io.BytesIO(archive.read("ppt/embeddings/data6.xlsx"))) as book:
                cells=ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
                self.assertEqual(cells.findtext('.//{*}c[@r="B3"]/{*}v'),"240")

    def test_automatic_product_research_gap_does_not_block_preparation(self):
        o,b=self.office(lambda *args:dict(summary="실습 자료",artifacts=[dict(name="교육.pptx",content=FIXTURE.read_text())]))
        o.provider.research=lambda *a,**k:([],{})
        j=o.jobs[b.request("chatSend",dict(command=REQUEST,messageId="optional-offline-research"))["job"]]
        with o.lock:o.dispatch()
        wait_for(lambda:j["status"] in ("done","blocked","failed"))
        self.assertEqual(j["status"],"done",j["error"])
        self.assertEqual(j["evidence"]["status"],"unavailable")
        self.assertIn("확인",o.provider.calls[0][1]["sourceCoverage"])

    def test_count_bound_markdown_and_malformed_layouts(self):
        item=lambda src:dict(name="자료.pptx",content=src)
        with self.assertRaisesRegex(ValueError,"최대 10장"):
            artifacts.prepare([item("\n".join("# 장 "+str(i) for i in range(11)))],["pptx"],REQUEST)
        checks=artifacts.prepare([item("# 설명\n단락\n| 구분 | 값 |\n|---|---|\n| A | 42 |")],["pptx"],REQUEST)[0]["checks"]
        self.assertEqual((checks["slideCount"],checks["titles"],checks["visuals"]["tables"]),(1,["설명"],1))
        with self.assertRaisesRegex(ValueError,"두 항목"):
            artifacts.prepare([item('{"slides":[{"title":"실습","layout":"exercise"}]}')])
        self.assertIsNone(artifacts.maximum_slides("3장을 삭제하고 메모 추가"))
        self.assertEqual(artifacts.maximum_slides("create up to 10 slides"),10)

    def test_default_toggle_custom_work_mode_skill_and_frozen_tasks(self):
        o,b=self.office()
        own=b.request("writeSkill",dict(name="고객 교안 기준",description="고객 교육용",instructions="마지막 장에서 합계를 다시 확인한다."))["id"]
        def current():
            return next(m for m in o.snapshot()["workModes"] if m["id"]=="document")
        mode=current()
        before=o.jobs[o.submit(REQUEST,search_mode="off")]
        remaining=[k for k in mode["defaults"] if k!="bremen.teach"]
        b.request("roleSkills",dict(target=mode["target"],previous=[],skills=[own],defaults=remaining,previousDefaults=mode["defaults"]))
        self.assertEqual(current()["skills"],[own])
        self.assertEqual(o.meta("disabled_presets",{})[mode["target"]],["bremen.teach"])
        with self.assertRaisesRegex(ValueError,"변경"):
            b.request("roleSkills",dict(target=mode["target"],previous=[own],skills=[],defaults=[],previousDefaults=mode["defaults"]))
        after=o.jobs[o.submit(REQUEST,search_mode="off")]
        def names(j):return [s["name"] for s in o.context(j,j["stages"][0])[0]["recommendedSkills"]]
        self.assertIn("교육·실습 설계",names(before))
        self.assertNotIn("교육·실습 설계",names(after))
        self.assertIn("고객 교안 기준",names(after))
        self.assertEqual(len(after["stages"]),1)
        self.assertNotIn("practicePack",o.detail(after["id"]))
        with tempfile.TemporaryDirectory() as copy:
            import sqlite3
            with closing(sqlite3.connect(str(Path(copy)/"office.sqlite3"))) as db:o.db.backup(db)
            restored=Office(copy,start=False)
            try:self.assertEqual(restored.disabled_presets,o.disabled_presets)
            finally:restored.close()

    def test_auto_model_routes_ready_subscriptions_and_respects_explicit_account(self):
        o,_=self.office(lambda *args:dict(summary="가이드",artifacts=[dict(name="가이드.md",content="# 가이드")]))
        o.health={k:dict(state="ready") for k in ("codex","claude","gemini","api")}
        mode=next(m for m in o.snapshot()["workModes"] if m["id"]=="document")
        self.assertEqual(mode["modelPreview"]["account"],"claude")
        extra=o.save_profile(None,"claude","별도 구독")
        for explicit,expected in ((None,"claude"),(extra,extra)):
            j=o.jobs[o.submit("교육 가이드 md로 만들어줘",worker="document",account=explicit,search_mode="off")]
            with o.lock:o.dispatch()
            wait_for(lambda:j["status"]=="done")
            history=j["stages"][0]["history"][-1]
            self.assertEqual((history["profileId"],history["model"]),(expected,o.profiles[expected]["models"]["standard"]))
        o.health["claude"]["windows"]=[{"remaining":0}]
        self.assertEqual(next(m for m in o.snapshot()["workModes"] if m["id"]=="document")["modelPreview"]["account"],"codex")

    def test_personalized_proposal_and_local_work_without_scheduling(self):
        o,_=self.office()
        enable(o,tasks="애플리케이션 개발, 서비스 운영, 개인 일정 관리, 발표자료 제작",privacy="local")
        groups={room["name"]:room for room in roles.directory(o)}
        self.assertEqual(set(groups),{"본사","개발실","운영실","문서 제작실"})
        for name,wanted in (("개발실","bremen.implement"),("운영실","bremen.operations"),("문서 제작실","bremen.slides")):
            self.assertIn(wanted,groups[name]["defaults"])
        j=o.jobs[o.submit("서비스 장애 원인을 검토해 주세요",assignee=groups["운영실"]["id"])]
        with o.lock:o.dispatch()
        wait_for(lambda:j["status"]=="done")
        entry=j["stages"][0]["history"][-1]
        self.assertEqual(entry["profileId"],"ollama")
        self.assertNotIn("일정 조율",[s["name"] for s in o.provider.calls[0][1]["recommendedSkills"]])

    def test_previous_personal_skill_is_preserved_only_if_customized_or_assigned(self):
        o,_=self.office()
        key="bremen.calendar"
        def visible():
            return {s["id"]:s["name"] for s in o.snapshot()["defaultSkills"]}
        self.assertNotIn(key,visible())
        o.preset_edits[key]={"name":"내가 저장한 지침"}
        self.assertEqual(visible()[key],"내가 저장한 지침")
        o.preset_edits.clear()
        o.added_presets["room:hq"]=[key]
        self.assertIn(key,visible())

    def test_multiple_subscription_accounts_without_model_key_controls(self):
        o,b=self.office()
        with patch.object(b,"refresh"):
            for kind in ("codex","claude","gemini"):
                key=b.request("profileSave",dict(kind=kind,label=kind+" 업무용"))
                self.assertNotEqual(key,kind)
                self.assertTrue(o.profile(key)["isolated"])
            for operation in ("modelKeyAdd","modelKeySave","modelKeyDelete","modelRates","modelBilled"):
                with self.subTest(operation=operation), self.assertRaisesRegex(ValueError,"지원하지 않는"):
                    b.request(operation,{})
            for kind in accounts.LEGACY_SUBSCRIPTIONS:
                with self.assertRaises(ValueError):
                    b.request("profileSave",dict(kind=kind,label="이전 방식"))
        snapshot=o.snapshot()
        self.assertEqual({p["kind"] for p in snapshot["profiles"]},{"codex","claude","gemini","ollama"})
        self.assertNotIn("modelRates",snapshot)
        self.assertNotIn("keychainSlot",json.dumps(snapshot["profiles"]))

if __name__=="__main__":unittest.main()
