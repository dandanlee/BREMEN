import base64
import io
import json
import tempfile
import unittest
import zipfile
from xml.etree import ElementTree as ET

from office import artifacts, presets, workflow as wf
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from test_office import ScriptedProvider, reports, route, wait_for
from test_organization import enable


class PresentationDesign(unittest.TestCase):
    def office(self, callback=None, start=False):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        office = Office(root.name, ScriptedProvider(callback or (lambda *_: reports())), start=start)
        self.addCleanup(office.close)
        return office

    def test_planner_hands_off_to_selected_designer_who_delivers_the_file(self):
        outline = "1장 · 강변을 걷는 저녁. 2장 · 3일 동안 한 숙소를 거점으로 삼는다."
        palette = dict(paper="FFF5E9", ink="35283A", accent="AA3D20")
        source = json.dumps(dict(theme="coast", palette=palette, slides=[
            dict(title="강변을 걷는 저녁", layout="cover"),
            dict(title="한 숙소에서 시작하는 사흘", layout="stat", value="3일", label="여행 기간", lead="매일 저녁 같은 동네로 돌아옵니다.")]))
        def model(data, schema, stop):
            if schema is wf.ROUTE:
                return route("artifact")
            if schema is wf.REPORT:
                return dict(summary="장별 원고 전달", report=outline, disposition="pass")
            self.assertIs(schema, wf.ARTIFACT)
            return dict(summary="최종 파일 제작", artifacts=[dict(name="여행.pptx", content=source)])
        for custom, routed in ((False, False), (True, True)):
            with self.subTest(custom=custom, routed=routed):
                office = self.office(model, start=True)
                if custom:
                    enable(office, tasks="발표 자료 제작과 앱 개발")
                rooms = office.snapshot()["departments"]
                authors = [p for room in rooms for p in room["people"] if p["phase"]=="author"]
                designer = next(p for p in authors if p["function"]=="design")
                bridge = Bridge(office)
                payload = dict(command="일본 2박 3일 여행 PPT를 만들어줘", searchMode="off",
                               artifactFormat="auto" if routed else "pptx", pptDesigner=designer["id"], messageId="trip-design-delegate")
                result = bridge.request("chatSend", payload)
                job = office.jobs[result["job"]]
                wait_for(lambda:job["status"] in ("done","blocked","failed"))
                self.assertEqual(job["status"], "done", job["error"])
                self.assertEqual([s["id"] for s in job["stages"]], (["dispatch"] if routed else [])+["ppt-outline","artifact"])
                planner, writer = [d for _, d in office.provider.calls if d["taskId"]!="dispatch"]
                self.assertNotEqual(planner["agent"], writer["agent"])
                self.assertEqual(writer["agent"], designer["name"])
                self.assertEqual(writer["handoffs"][-1]["report"], outline)
                self.assertIn("PPT 조사·구성·시각 설계", [s["name"] for s in planner["recommendedSkills"]])
                self.assertNotIn("PPT 디자인", [s["name"] for s in planner["recommendedSkills"]])
                self.assertIn("PPT 디자인", [s["name"] for s in writer["recommendedSkills"]])
                self.assertEqual(office.conversation(job["thread"])["turns"][0]["pptDesigner"],designer["name"])
                if custom:
                    self.assertEqual(job["stages"][-1]["authorMember"], designer["id"])
                out = bridge.request("artifactData", dict(id=job["id"], name="여행.pptx"))
                with zipfile.ZipFile(io.BytesIO(base64.b64decode(out["data"]))) as deck:
                    theme = ET.fromstring(deck.read("ppt/theme/theme1.xml"))
                    self.assertEqual(theme.find(".//{*}accent1/{*}srgbClr").get("val"), palette["accent"])
                    page = ET.fromstring(deck.read("ppt/slides/slide2.xml"))
                    shape = next(s for s in page.findall(".//{*}sp") if s.find(".//{*}cNvPr").get("name")=="핵심 수치")
                    self.assertIn("3일", list(shape.itertext()))
                    self.assertEqual(shape.find(".//{*}rPr/{*}solidFill/{*}srgbClr").get("val"), palette["accent"])

    def test_combined_default_and_access_restrictions(self):
        office = self.office()
        job = office.jobs[office.submit("서비스 소개 PPT", artifact_format="pptx")]
        stage, = job["stages"]
        self.assertEqual(stage["id"],"artifact")
        self.assertNotIn("pptStaff",job)
        def skills_for(task, step):
            return {s["id"] for s in presets.applied(task,step,"design",None)}
        self.assertIn("bremen.deck-design",skills_for(job,stage))
        self.assertNotIn("bremen.deck-design",skills_for(job,{**stage,"originalEdit":True}))
        word = office.jobs[office.submit("서비스 소개", artifact_format="docx")]
        self.assertNotIn("bremen.deck-design",skills_for(word,word["stages"][0]))
        designer = "role:design:author"
        with self.assertRaisesRegex(ValueError,"PowerPoint"):
            office.submit("소개",artifact_format="docx",ppt_designer=designer)
        with self.assertRaisesRegex(ValueError,"작성 가능한 구성원"):
            office.submit("소개 PPT",ppt_designer="role:design:reviewer")
        project = office.save_project(None,"기획","",[],{"기획.txt":"제한 자료"},file_access={"기획.txt":["plan"]})
        with self.assertRaisesRegex(ValueError,"열람 권한"):
            office.submit("소개 PPT",ppt_designer=designer,project=project["id"],project_files=["기획.txt"])
        with self.assertRaisesRegex(ValueError,"다른 작성자"):
            office.submit("소개 PPT",ppt_designer="role:plan:author",project=project["id"],project_files=["기획.txt"])

    def test_photo_and_caption_change_sides_together(self):
        page = dict(title="장면", layout="focus", photoPage="https://commons.wikimedia.org/wiki/File:Scene.jpg",lead="설명")
        photo = dict(width=800,height=600,credit="출처",data=b"test")
        for side in ("left","right"):
            source=json.dumps(dict(slides=[{**page,"photoSide":side}]))
            raw=artifacts.presentation(source,photo_resolver=lambda url:photo)
            with zipfile.ZipFile(io.BytesIO(raw)) as deck:
                root=ET.fromstring(deck.read("ppt/slides/slide1.xml"))
                image=root.find(".//{*}pic/{*}spPr/{*}xfrm")
                title=next(sp for sp in root.findall(".//{*}sp") if sp.find(".//{*}cNvPr").get("name")=="제목").find(".//{*}xfrm")
                left,right=(image,title) if side=="left" else (title,image)
                self.assertLessEqual(int(left.find("{*}off").get("x"))+int(left.find("{*}ext").get("cx")),int(right.find("{*}off").get("x")))

    def test_panoramic_cover_keeps_original_photo_and_uses_editable_crop(self):
        photo = dict(width=1200,height=800,credit="작가 · CC BY",data=b"original photo")
        source = json.dumps(dict(slides=[dict(title="호숫가의 아침",layout="cover",photoPage="photo",photoFrame="panorama")]))
        for image in (photo,None):
            raw = artifacts.presentation(source,photo_resolver=lambda url:image)
            with zipfile.ZipFile(io.BytesIO(raw)) as deck:
                root = ET.fromstring(deck.read("ppt/slides/slide1.xml"))
                crop = root.find(".//{*}pic/{*}blipFill/{*}srcRect")
                self.assertIn("호숫가의 아침", list(root.itertext()))
                if image:
                    self.assertEqual(deck.read("ppt/media/photo1.jpg"), photo["data"])
                    self.assertGreater(int(crop.get("t")),0)
                    self.assertEqual(crop.get("t"),crop.get("b"))
                    self.assertEqual(crop.get("l"),"0")
                    self.assertTrue(any(photo["credit"] in line for line in root.itertext()))
                else:
                    self.assertIsNone(crop)
