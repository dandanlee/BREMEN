import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from xml.etree import ElementTree as ET
from office import artifacts, deck_restyle, workflow as wf
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from test_office import ScriptedProvider, wait_for

PROMPT="이 파일을 우리의 피피티 디자인 스킬을 이용해서 디자인 수정해줘"


class OriginalPresentationDesign(unittest.TestCase):
    def source(self):
        raw=artifacts.presentation(json.dumps({"slides":[{"layout":"cover","title":"원본 제목","photoPage":"fixture"},
                                                        {"layout":"table","title":"비교","rows":[["상태","값"],["GA","10"]]}]}),
                                   photo_resolver=lambda _:dict(width=800,height=600,credit="사진 출처",data=b"picture"))
        output=io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(output,"w") as dest:
            for item in src.infolist(): dest.writestr(item,src.read(item))
            dest.writestr("ppt/notesSlides/notesSlide1.xml","<note>발표자 메모</note>")
        return output.getvalue()

    def test_attachment_and_design_followup_use_original_package(self):
        def model(d,schema,stop):
            self.assertIs(schema,wf.PPT_RESTYLE)
            self.assertIn("PPT 디자인",[s["name"] for s in d["recommendedSkills"]])
            inventory=d["designInventory"]
            self.assertEqual(inventory["slides"][0]["pictures"],1)
            style=next(s for s in inventory["styles"] if s["type"]=="text" and "원본 제목" in s["examples"])
            color="FFF0D0" if style["oldColor"]!="FFF0D0" else "FFFFE0"
            return dict(summary="표지 제목의 색상을 조정했습니다.",designEdits=[dict(style=style["id"],pages=[1],color=color,font="",sizePt=0)])
        with tempfile.TemporaryDirectory() as root:
            raw=self.source()
            path=Path(root)/"원본.pptx";path.write_bytes(raw)
            o=Office(Path(root)/"office",ScriptedProvider(model));self.addCleanup(o.close)
            b=Bridge(o)
            attached=b.request("import",dict(paths=[str(path)]))
            one=b.request("chatSend",dict(command=PROMPT,attachment=attached["key"],messageId="origin-redesign-test",pptDesigner="role:qa:author"))
            for i in range(2):
                job=o.jobs[one["job"]]
                wait_for(lambda:job["status"] in ("done","blocked","failed"))
                self.assertEqual(job["status"],"done",job["error"])
                self.assertEqual(job["requiredFormats"],["pptx"])
                stage,=job["stages"]
                self.assertTrue(stage["originalDesign"])
                if not i:self.assertEqual(stage["pptOwner"]["id"],"role:qa:author")
                a,=job["artifacts"]
                self.assertEqual((a["checks"]["restyledPages"],a["checks"]["preservedPictures"],a["checks"]["preservedNotes"]),(1,1,1))
                with zipfile.ZipFile(io.BytesIO(raw)) as src,zipfile.ZipFile(io.BytesIO(base64.b64decode(a["data"]))) as dest:
                    self.assertEqual(src.namelist(),dest.namelist())
                    for name in src.namelist():
                        if name!="ppt/slides/slide1.xml": self.assertEqual(src.read(name),dest.read(name))
                    rx=lambda node:[x.text for x in ET.fromstring(node).findall(".//{*}t")]
                    self.assertEqual(rx(src.read("ppt/slides/slide1.xml")),rx(dest.read("ppt/slides/slide1.xml")))
                if not i: one=b.request("chatSend",dict(thread=one["thread"],command="지금 디자인을 다시 수정해 줘",messageId="redesign-followup"))
            self.assertEqual(path.read_bytes(),raw)

    def test_explicit_new_presentation_or_critique_is_not_a_restyle(self):
        self.assertFalse(deck_restyle.requested("이 디자인의 개선 방향을 알려줘"))
        self.assertFalse(deck_restyle.requested("첨부 파일을 참고해서 새로운 PPT를 만들어줘"))
        self.assertFalse(deck_restyle.requested("원본의 오타만 수정해줘"))
        self.assertTrue(deck_restyle.requested("이 파일을 보기 좋게 다듬어줘"))
        with tempfile.TemporaryDirectory() as root:
            o=Office(root,start=False)
            try:
                with self.assertRaisesRegex(ValueError,"원본|PPTX|pptx"):
                    o.submit(PROMPT,{"고객자료.pptx.txt":"원본이 없는 색인"})
            finally:o.close()

    def test_unchanged_style_is_not_reported_as_completed(self):
        raw=self.source()
        item=next(s for s in deck_restyle.scan(raw,"예시.pptx")[2]["styles"] if s["type"]=="text")
        with self.assertRaisesRegex(ValueError,"기존과 다른"):
            deck_restyle.apply(raw,"예시.pptx",[dict(style=item["id"],pages=[],color="",font="",sizePt=0)])
