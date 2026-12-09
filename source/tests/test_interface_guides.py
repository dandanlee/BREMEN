import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from office import interface_guides as guides, local_model
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from test_office import wait_for


class InterfaceGuideTests(unittest.TestCase):
    def test_bundled_public_sources_and_search(self):
        for row in json.loads((guides.LIBRARY/"sources.json").read_text()):
            path = guides.LIBRARY/(row["name"]+".zip")
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),row["zipSHA256"])
            with ZipFile(path) as archive:
                self.assertIn("LICENSE", archive.namelist())
                self.assertIn("skills/"+row["name"]+"/SKILL.md", archive.namelist())
        self.assertIn("cjk.md",guides.excerpts(True))
        self.assertNotIn("cjk.md",guides.excerpts(False))
        self.assertNotEqual(guides.suggestions("모바일 결제 입력"),guides.suggestions("대시보드 차트"))
        self.assertNotRegex("build a CSV import for UUIDs",guides.INTERFACE)

    def test_primary_delivery_across_modes_opt_out_and_follow_up(self):
        calls = []

        def request(endpoint,body=None,timeout=3):
            if endpoint=="tags":
                return {"models":[{"name":"gemma4"}]}
            if endpoint=="show":
                return {"model_info":{"test":True}}
            self.assertEqual(endpoint,"chat")
            calls.append(body["messages"])
            return {"done":True,"message":{"content":json.dumps(dict(
                summary="시험",report="다음 단계 안내",disposition="pass",files=[],artifacts=[]))}}

        cases = [
            ("ideas","  대시보드 UI를 기획해 줘.\n","auto",True),
            ("ideas","같은 방향으로 간격도 다듬어 줘","auto",True),
            ("question","내비게이션 접근성을 설명해 줘","auto",True),
            ("question","다음 주 휴가 일수를 계산해 줘","auto",False),
            ("development","개발 화면의 버튼 간격을 검토해 줘","auto",True),
            ("document","앱 화면의 한국어 문구를 제안해 줘","auto",True),
            ("ideas","UI를 검토해 줘","off",False),
            ("question","구성을 제안해 줘","on",True),
            ("development","화면은 그대로 두고 백엔드만 설명해 줘","auto",False),
        ]
        thread = None
        with tempfile.TemporaryDirectory() as home, patch.object(local_model,"request",side_effect=request):
            for index,(mode,command,choice,expected) in enumerate(cases):
                office = Office(home)
                try:
                    bridge = Bridge(office)
                    params = dict(mode=mode,command=command,messageId="interface-test-"+str(index),
                                  thread=thread,searchMode="off",account="ollama",mcpServers=[],designGuides=choice)
                    response = bridge.request("primarySend",params)
                    thread = response["thread"]
                    job = office.jobs[response["job"]]
                    wait_for(lambda:job["status"] in ("done","failed","blocked"))
                    self.assertEqual(job["status"],"done",job["error"])
                    self.assertEqual(bridge.request("primarySend",params),response)
                    with self.assertRaises(ValueError):
                        bridge.request("primarySend",dict(params,designGuides="off" if choice!="off" else "on"))
                    self.assertEqual(len(calls),index+1)
                    self.assertEqual(len(job["stages"]),1)
                    self.assertEqual(job["sentPrompts"][0]["messages"],calls[-1])
                    data = json.loads(calls[-1][1]["content"])
                    self.assertEqual(data["command"],command)
                    current = {row["name"]:row for row in data.get("recommendedSkills",[])}
                    turn = bridge.request("conversation",dict(id=thread))["turns"][-1]
                    for name in ("Unslop","UI UX Pro Max"):
                        self.assertEqual(name in current,expected,command)
                        self.assertEqual(name in turn["appliedRecommendations"],expected,command)
                    if expected:
                        self.assertIn("signs.md",str(current["Unslop"]["references"]))
                        self.assertIn("ux-guidelines.csv",str(current["UI UX Pro Max"]["references"]))
                    if index==1:
                        self.assertEqual(data["conversation"][-1]["user"],cases[0][1])
                finally:
                    office.close()
