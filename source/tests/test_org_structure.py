import tempfile
import unittest
from unittest.mock import patch

from office import materials, workflow as wf
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from test_office import ScriptedProvider, approve, reports, route, wait_for
from test_organization import enable


def answer_model(data, schema, stop):
    if schema is wf.ROUTE:
        return route("answer")
    return approve() if schema is wf.REVIEW else reports("점검 완료")


class OrganizationStructureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.office = Office(temp.name, ScriptedProvider(answer_model), start=False)
        self.addCleanup(self.office.close)
        self.bridge = Bridge(self.office)
        enable(self.office, tasks="서비스 운영과 앱 개발", autonomy="auto")
        self.draft = self.office.org.action("orgEdit", {})["draft"]
        self.chart = self.draft["structure"]
        self.ops = next(t for t in self.chart["teams"] if t["name"] == "운영실")
        self.service = dict(id="div-"+"a"*16, name="서비스본부")
        self.dev = dict(id="div-"+"b"*16, name="개발본부")
        self.other = dict(id="room-"+"c"*16, name="운영팀", division=self.dev["id"])
        self.chart["divisions"].extend([self.service,self.dev])
        self.ops.update(name="운영팀", division=self.service["id"])
        self.chart["teams"].append(self.other)

    def test_rename_organization_without_replacing_roster_or_draft(self):
        current = self.office.org.action("orgGet",{})
        self.assertEqual(current["name"],"브레멘")
        for value in ("  ","팀\n이름","x"*61):
            with self.assertRaises(ValueError):
                self.office.org.action("orgRename",{"previousName":"브레멘","name":value})
        renamed=self.office.org.action("orgRename",{"previousName":"브레멘","name":" 서비스 운영본부 "})
        self.assertEqual(renamed["name"],"서비스 운영본부")
        self.assertEqual(renamed["members"],current["members"])
        self.assertEqual(renamed["draft"]["members"],current["draft"]["members"])
        self.assertNotEqual(renamed["draft"]["token"],current["draft"]["token"])
        self.assertEqual(renamed["draft"]["base"],renamed["version"])
        with self.assertRaises(ValueError):
            self.office.org.action("orgRename",{"previousName":"브레멘","name":"늦은 변경"})
        with self.assertRaises(ValueError):
            self.office.org.action("orgApprove",{"token":current["draft"]["token"],"members":current["members"],"orgName":"브레멘"})
        reopened=Office(self.office.directory,start=False)
        try:
            self.assertEqual(reopened.org.describe()["name"],"서비스 운영본부")
        finally:
            reopened.close()

    def test_assign_other_builtin_skills_to_a_department_and_a_member(self):
        o=self.office
        room=next(r for r in o.snapshot()["departments"] if r["id"]==self.ops["id"])
        person=room["people"][0]
        before=o.jobs[o.submit("서비스 상태 확인",assignee=room["id"])]["practicePack"]
        assignments=[(room,"bremen.handoff"),(person,"bremen.scope")]
        for item,key in assignments:
            self.assertNotIn(key,item["recommended"])
            request=dict(target=item["target"],skills=item["skills"],previous=item["skills"],
                         defaults=item["defaults"]+[key],previousDefaults=item["defaults"])
            self.bridge.request("roleSkills",request)
        frozen=o.jobs[o.submit("서비스 상태 재확인",assignee=room["id"])]["practicePack"]
        reopened=Office(o.directory,start=False)
        try:
            live=next(r for r in reopened.snapshot()["departments"] if r["id"]==room["id"])
            for (item,key),updated in zip(assignments,[live,live["people"][0]]):
                self.assertIn(key,updated["defaults"])
                self.assertNotIn(key,before["bindings"][item["target"]])
                self.assertIn(key,frozen["bindings"][item["target"]])
                self.assertIn(key,frozen["skills"])
        finally:
            reopened.close()

    def save(self):
        return self.office.org.action("orgApprove", dict(token=self.draft["token"], members=self.draft["members"], structure=self.chart))

    def test_hierarchy_roundtrip_and_legacy_grants_survive_move(self):
        o = self.office
        key = self.ops["id"]
        project = o.save_project(None,"운영 문서","",[],{"incident.txt":"로그"},file_access={"incident.txt":[key]})
        shared = self.bridge.request("writeSkill",dict(name="점검 기준",description="팀 공통",instructions="로그 시각을 확인한다."))["id"]
        self.bridge.request("roleSkills",dict(target="room:"+key,previous=[],skills=[shared]))
        self.save()
        state = o.snapshot()
        rooms = {r["id"]:r for r in state["departments"]}
        self.assertEqual(rooms[key]["name"],"서비스본부 / 운영팀")
        self.assertEqual(rooms[key]["skills"],[shared])
        self.assertEqual(rooms[self.other["id"]]["people"],[])
        self.assertEqual(materials.departments(o)[self.other["id"]],"개발본부 / 운영팀")
        with self.assertRaisesRegex(ValueError,"직무"):
            o.submit("업무 요청",assignee=self.other["id"])
        target = o.submit("서비스 상태",project=project["id"],project_files=["incident.txt"],assignee=key)
        self.assertEqual(materials.readers(o,o.jobs[target]),{key})
        old_member = next(m for m in self.draft["members"] if m["teamId"]==key)
        self.draft = self.office.org.action("orgEdit",{})["draft"]
        next(m for m in self.draft["members"] if m["id"]==old_member["id"])["teamId"]=self.other["id"]
        self.save()
        self.assertEqual(o.jobs[target]["status"],"paused")
        with self.assertRaisesRegex(ValueError,"열람 권한"):
            o.submit("서비스 상태",project=project["id"],project_files=["incident.txt"],assignee=self.other["id"])
        reopened = Office(o.directory,start=False)
        try:
            self.assertEqual(reopened.org.describe()["structure"],self.chart)
            self.assertEqual(next(m["teamId"] for m in reopened.org_state["members"] if m["id"]==old_member["id"]),self.other["id"])
            self.assertTrue(any(r["id"]==key and r["skills"]==[shared] for r in reopened.snapshot()["departments"]))
        finally:
            reopened.close()

    def test_invalid_parent_or_sibling_duplicate_cannot_commit(self):
        version=self.office.org_state["version"]
        self.other["division"]="missing"
        with self.assertRaisesRegex(ValueError,"본부"):self.save()
        self.other["division"]=self.service["id"]
        with self.assertRaisesRegex(ValueError,"같은 소속"):self.save()
        self.assertEqual(self.office.org_state["version"],version)

    def test_removed_entry_points_cannot_change_existing_access(self):
        self.save()
        before=self.office.org_state["version"]
        for name in ("watch","monitor","secretarySend","orgApprove","orgGet","orgGrowthPolicy"):
            with self.assertRaisesRegex(ValueError,"지원하지 않는 동작"):
                self.bridge.request(name,{})
        self.assertEqual(self.office.org_state["version"],before)
