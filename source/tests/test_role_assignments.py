import tempfile
import threading
import unittest
from pathlib import Path

from office import organization, roles, workflow as wf
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from test_office import ScriptedProvider, reports, wait_for
from test_organization import enable


class RoleAssignmentTests(unittest.TestCase):
    def office(self,start=False,callback=None):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        o=Office(tmp.name,ScriptedProvider(callback or (lambda *args: reports("팀 답변"))),start=start)
        self.addCleanup(o.close)
        return o,Bridge(o)

    def assign_skill(self,bridge,target,key,previous=None):
        return bridge.request("roleSkills",dict(target=target,skills=[key],previous=previous or []))

    def write(self,bridge,name="집계",instructions="승인된 단위로 합산한다"):
        return bridge.request("writeSkill",dict(name=name,description="전문 업무 기준",instructions=instructions))["id"]

    def test_default_assignee_reaches_actor_and_only_its_frozen_group_and_role_rules(self):
        o,b=self.office()
        common=self.write(b)
        member=self.write(b,"검산","참고 표를 확인한다")
        spec={**o.skills[member],"references":{"표.md":"승인 원본"}}
        o.register_skill(spec,"auto")
        room=next(r for r in o.snapshot()["departments"] if r["id"]=="plan")
        self.assign_skill(b,room["target"],common)
        self.assign_skill(b,room["people"][0]["target"],member)
        self.assign_skill(b,"role:code:author",self.write(b,"비공개 개발 절차","다른 역할 원문"))
        reverse=list(reversed(o.snapshot()["groupOrder"]))
        o.set_dock_order("rooms",reverse)
        self.assertEqual([r["id"] for r in o.snapshot()["departments"]],reverse)
        submitted=b.request("chatSend",dict(command="이번 주 업무 순서를 정리해 주세요",assignee="plan",searchMode="off",messageId="department-pinned"))
        j=o.jobs[submitted["job"]]
        self.assertEqual(j["specialist"],"department")
        b.request("roleSkills",dict(target=room["people"][0]["target"],previous=[member],skills=[]))
        with o.lock:o.dispatch()
        wait_for(lambda:j["status"]=="done")
        actual=o.provider.calls[0][1]
        self.assertEqual((actual["department"],actual["agent"]),("기획",wf.DEPARTMENTS["plan"][3]))
        self.assertEqual([s["name"] for s in actual["roleSkills"]],["집계","검산"])
        self.assertEqual(actual["roleSkills"][1]["references"],{"표.md":"승인 원본"})
        turn=o.conversation(j["thread"])["turns"][0]
        self.assertEqual((turn["assignee"],turn["appliedSkills"]),("기획",["집계","검산"]))
        self.assertNotIn("roleSkillPack",o.detail(j["id"]))
        self.assertEqual(o.meta("role_skills",{})["room:plan"],[common])

    def test_custom_rename_members_and_common_skills_in_same_order_as_floor(self):
        o,b=self.office()
        enable(o,tasks="앱 개발과 자료 분석")
        d=next(r for r in o.snapshot()["departments"] if r["people"][0]["function"]=="code")
        common=self.write(b)
        individual=self.write(b,"배포 검산")
        self.assign_skill(b,d["target"],common)
        self.assign_skill(b,d["people"][0]["target"],individual)
        old_order=[r["id"] for r in reversed(o.snapshot()["departments"])]
        o.set_dock_order("orgRooms",old_order)
        edit=o.org.action("orgEdit",{})["draft"]
        for m in edit["members"]:
            if m["team"]==d["name"]:m["team"]="앱 운영실"
        o.org.action("orgApprove",dict(token=edit["token"],members=edit["members"]))
        state=o.snapshot()
        self.assertEqual([r["id"] for r in state["departments"]],[r["id"] for r in state["officeRooms"] if r["registered"]])
        current=next(r for r in state["departments"] if r["name"]=="앱 운영실")
        self.assertEqual(current["skills"],[common])
        self.assertEqual([r["id"] for r in state["departments"]].index(current["id"]),old_order.index(d["id"]))
        with self.assertRaisesRegex(ValueError,"변경"):o.submit("문의합니다",assignee=d["id"])
        key=o.submit("질문에 답해 주세요",assignee=current["id"],search_mode="off")
        with o.lock:o.dispatch()
        wait_for(lambda:o.jobs[key]["status"]=="done")
        context=o.provider.calls[-1][1]
        self.assertEqual(context["member"]["team"],"앱 운영실")
        self.assertEqual([s["name"] for s in context["member"]["skills"]],["집계","배포 검산"])

    def test_simultaneous_requests_stay_in_selected_room_and_material_permissions_hold(self):
        gate=threading.Event()
        self.addCleanup(gate.set)
        def writer(*args):
            gate.wait(2)
            return reports("작성 완료")
        o,b=self.office(True,writer)
        enable(o,tasks="개발 문서 발표")
        depts=o.snapshot()["departments"]
        d=next(r for r in depts if r["people"][0]["function"]=="code")
        p=o.save_project(None,"팀 자료","",[],{"plan.txt":"열람 제한"},file_access={"plan.txt":[d["id"]]})
        other=next(r for r in depts if r["id"]!=d["id"])
        with self.assertRaisesRegex(ValueError,"열람 권한"):
            o.submit("자료 정리",project=p["id"],project_files=["plan.txt"],assignee=other["id"],search_mode="off")
        ids=[o.submit("비슷한 질문 "+str(i),assignee=d["id"],search_mode="off") for i in range(2)]
        wait_for(lambda:o.provider.inflight==1)
        self.assertTrue(all(a["room"]==d["id"] for a in o.snapshot()["active"]))
        gate.set()
        wait_for(lambda:all(o.jobs[k]["status"]=="done" for k in ids))
        self.assertEqual([call[1]["member"]["team"] for call in o.provider.calls],[d["name"],d["name"]])

    def test_skill_conflicts_persistence_and_queries_from_older_jobs(self):
        o,b=self.office()
        key=self.write(b)
        self.assign_skill(b,"role:qa:reviewer",key)
        with self.assertRaisesRegex(ValueError,"변경"):self.assign_skill(b,"role:qa:reviewer",key)
        with self.assertRaisesRegex(ValueError,"같은 이름"):self.write(b)
        restored=Office(o.directory,start=False)
        try:
            self.assertEqual(roles.default_skills({},'qa','reviewer'),[])
            qa=next(r for r in restored.snapshot()["departments"] if r["id"]=="qa")
            self.assertEqual(qa["people"][1]["skills"],[key])
        finally:restored.close()
