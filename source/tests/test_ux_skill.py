import tempfile
import unittest

from office import presets, roles, workflow
from historical_office import HistoricalOffice as Office
from test_office import ScriptedProvider, wait_for
from test_organization import enable


class UXSkillTests(unittest.TestCase):
    def office(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        o=Office(tmp.name,start=False)
        self.addCleanup(o.close)
        return o

    def test_skill_reaches_html_author_in_one_call_and_can_be_disabled(self):
        o=self.office()
        def author(data,schema,stop):
            self.assertIs(schema,workflow.ARTIFACT)
            skill=next(s for s in data["recommendedSkills"] if s["name"]==presets.CATALOG["bremen.ux"]["name"])
            self.assertIn("실제 동작",skill["instructions"])
            self.assertIn("references/patterns.md",skill["references"])
            self.assertIn("12개",skill["references"]["references/sources.md"])
            return dict(summary="페이지 제작",artifacts=[dict(name="index.html",content='<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>테스트</title></head><body><h1>업무</h1><p>완료</p></body></html>')])
        o.provider=ScriptedProvider(author)
        ident=o.submit("업무 대시보드를 HTML로 만들어줘",search_mode="off")
        with o.lock:o.dispatch()
        wait_for(lambda:o.jobs[ident]["status"] in ("done","failed","blocked"))
        self.assertEqual(o.jobs[ident]["status"],"done",o.jobs[ident]["error"])
        self.assertEqual(len(o.provider.calls),1)
        mode=next(m for m in presets.modes(o) if m["id"]=="document")
        roles.set_skills(o,mode["target"],[],[],[k for k in mode["defaults"] if k!="bremen.ux"],mode["defaults"])
        # Default design department also recommends UX. Respect disabling at both scopes.
        design=next(r for r in roles.directory(o) if r["id"]=="design")
        for item in [design,*design["people"]]:
            roles.set_skills(o,item["target"],[],[],[k for k in item["defaults"] if k!="bremen.ux"],item["defaults"])
        second=o.jobs[o.submit("업무 HTML 제작",search_mode="off")]
        self.assertNotIn("bremen.ux",{s["id"] for s in presets.applied(second,second["stages"][0],"design",None)})
        self.assertIn("bremen.ux",o.jobs[ident]["practicePack"]["skills"])

    def test_ux_member_recommendation_and_unrelated_work_is_not_inflated(self):
        o=self.office()
        enable(o,tasks="앱 개발과 문서 제작")
        draft=o.org.action("orgEdit",{})["draft"]
        designer=next(m for m in draft["members"] if m["function"]=="design")
        designer.update(name="UX/UI 디자이너",team="개발실")
        o.org.action("orgApprove",dict(token=draft["token"],members=draft["members"]))
        person=next(p for r in roles.directory(o) for p in r["people"] if p["id"]==designer["id"])
        self.assertEqual(person["policy"],"ux")
        self.assertIn("bremen.ux",person["defaults"])
        job=o.jobs[o.submit("주간 일정 요약을 텍스트로 만들어줘",worker="document",search_mode="off")]
        self.assertNotIn("bremen.ux",{s["id"] for s in presets.applied(job,job["stages"][0],"design",None)})


if __name__=="__main__":unittest.main()
