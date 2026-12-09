import base64
import io
import json
import tempfile
import unittest
import zipfile

from office import artifacts, presets, ppt_styles
from historical_office import HistoricalOffice as Office


class PresentationStyles(unittest.TestCase):
    def test_production_skill_and_export_agree(self):
        source = json.dumps({"slides":[{"layout":"cover","title":"현장에서 본 변화","lead":"확인한 사례를 공유합니다."},
                                      {"layout":"table","title":"사례 비교","rows":[["기존","변경"],["A","B"]]}]})
        covers = set()
        with tempfile.TemporaryDirectory() as tmp:
            office = Office(tmp,start=False)
            try:
                for command,choice,expected in [("워크숍 PPT","auto","casual"),("서비스 소개 PPT","auto","intro"),
                                                ("캐주얼 발표 PPT","report","report")]:
                    job = office.jobs[office.submit(command,artifact_format="pptx",ppt_style=choice)]
                    stage = {"id":"artifact","phase":"author"}
                    ids = {s["id"] for s in presets.applied(job,stage,"docs",None)}
                    modes = {"bremen.deck-"+s for s in ppt_styles.STYLES}
                    self.assertEqual(ids & modes, {"bremen.deck-"+expected})
                    self.assertIn("bremen.deck-editorial", ids)
                    self.assertFalse(modes & {s["id"] for s in presets.applied(job,{**stage,"originalEdit":True},"docs",None)})
                    artifact, = artifacts.prepare([{"name":"발표.pptx","content":source}],["pptx"],command,job["pptStyle"])
                    self.assertEqual(artifact["checks"]["presentationStyle"],expected)
                    with zipfile.ZipFile(io.BytesIO(base64.b64decode(artifact["data"]))) as deck:
                        covers.add(deck.read("ppt/slides/slide1.xml"))
                        self.assertIn(b"<a:tbl>",deck.read("ppt/slides/slide2.xml"))
            finally:
                office.close()
        self.assertEqual(len(covers),3)

    def test_short_travel_request_reaches_research_and_storyboard(self):
        command = "간단한 일본 2박3일 여행에 대한 일정 추천과 소개에 대한 피피티를 만들어줘"
        with tempfile.TemporaryDirectory() as tmp:
            office = Office(tmp,start=False)
            try:
                for search, expected in (("auto","pending"),("off","off")):
                    job = office.jobs[office.submit(command, search_mode=search)]
                    self.assertEqual(job["evidence"]["status"], expected)
                    self.assertEqual(job["requiredFormats"], ["pptx"])
                    skills = presets.applied(job, {"id":"artifact","phase":"author"}, "docs", None)
                    self.assertIn("bremen.deck-storyboard", {item["id"] for item in skills})
            finally:
                office.close()

    def test_route_and_optional_attributed_photo(self):
        from xml.etree import ElementTree as ET
        from threading import Event
        from unittest.mock import patch
        from office import slide_photos
        photo_url = "https://commons.wikimedia.org/wiki/File%3AFukuoka.jpg"
        stops = [{"label":day,"branches":[scene]} for day,scene in
                 (("첫날","강변 포장마차"),("둘째 날","공원 산책"),("마지막 날","숙소에서 공항으로"))]
        stops[1] = {"period":"둘째 날", "label":"오호리", "branches":[{"when":"아침","activity":"공원 산책"}]}
        source = json.dumps({"theme":"lantern","slides":[
            {"layout":"cover","title":"강변에서 시작하는 주말","kicker":"후쿠오카 2박 3일","photoPage":photo_url},
            {"layout":"route","title":"도심에서 보내는 사흘","stops":stops},
            {"layout":"focus","title":"강변을 걷는 저녁","photoPage":photo_url,"kicker":"첫날 · 나카스"}]})
        ev = {"web":[{"url":photo_url}]}
        credit = "현장 작가 · CC BY 4.0"
        photo = dict(width=800,height=600,data=b"test-photo",credit=credit)
        with patch.object(slide_photos,"fetch_photo",return_value=photo) as fetch:
            for evidence, expected in (({}, False),(ev, True)):
                resolver = slide_photos.resolver(evidence,Event())
                raw = artifacts.presentation(source,photo_resolver=resolver)
                with zipfile.ZipFile(io.BytesIO(raw)) as deck:
                    cover = ET.fromstring(deck.read("ppt/slides/slide1.xml"))
                    focus = ET.fromstring(deck.read("ppt/slides/slide3.xml"))
                    self.assertIn("후쿠오카 2박 3일",list(cover.itertext()))
                    self.assertIn("첫날 · 나카스",list(focus.itertext()))
                    self.assertEqual(bool(cover.findall(".//{*}pic")),expected)
                    if expected:
                        self.assertLess(int(focus.find(".//{*}pic//{*}off").get("x")), int(cover.find(".//{*}pic//{*}off").get("x")))
                        self.assertIn(credit, list(cover.itertext()))
                        self.assertEqual(deck.read("ppt/media/photo1.jpg"),photo["data"])
                    else:
                        self.assertIn("여정 미리보기",[n.get("name") for n in cover.findall(".//{*}cNvPr")])
                    slide = ET.fromstring(deck.read("ppt/slides/slide2.xml"))
                    names = [sp.get("name") for sp in slide.findall(".//{*}cNvPr")]
                    self.assertEqual(names.count("정차점"),3)
                    self.assertEqual(names.count("세부 일정 연결"),3)
                    self.assertEqual(names.count("시간대"),1)
                    self.assertIn("아침",list(slide.itertext()))
                    theme = ET.fromstring(deck.read("ppt/theme/theme1.xml"))
                    self.assertEqual(theme.find(".//{*}accent1/{*}srgbClr").get("val"),"A84020")
                    self.assertIn("A84020",{c.get("val") for c in slide.findall(".//{*}srgbClr")})
                    self.assertIn("공원 산책",list(slide.itertext()))
            fetch.assert_called_once()
