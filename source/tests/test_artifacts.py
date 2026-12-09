import base64
import io
import json
import posixpath
import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from office import artifacts, documents, workflow as wf
from office.console import execute
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.engine import REVIEW_LIMIT_NOTICE, user_job_error
from test_office import ScriptedProvider, approve, route, wait_for, work


def item(name, content):
    return {"name":name,"content":content}


def workbook(number=120):
    return json.dumps({"sheets":[{"name":"월별 매출","rows":[["월","매출"],["1월",number],["2월",180],["합계",{"formula":"SUM(B2:B3)"}]]},
                                {"name":"원본","rows":[["확정","비고"],[True,"=기록"],[False,None]]}]},ensure_ascii=False)


class ArtifactRendering(unittest.TestCase):
    def test_office_packages_have_resolvable_parts_and_editable_korean_content(self):
        fixtures = {"요약.docx":"# 매출 회의\n\n**실적**을 확인했습니다.\n\n| 월 | 금액 |\n|---|---|\n| 1월 | 120 |",
                    "발표.pptx":"# 이번 달 매출\n- 본문을 바꿀 수 있습니다.\n# 다음 달\n- 지역별 실적","매출.xlsx":workbook()}
        with tempfile.TemporaryDirectory() as temp:
            for name, source in fixtures.items():
                output = artifacts.prepare([item(name,source)])[0]
                dest = Path(temp)/name
                artifacts.write_file(output,dest)
                self.assertEqual(output["size"],dest.stat().st_size)
                with zipfile.ZipFile(dest) as z:
                    self.assertIsNone(z.testzip())
                    for member in z.namelist():
                        xml = ET.fromstring(z.read(member))
                        if member.endswith(".rels"):
                            owner = posixpath.dirname(posixpath.dirname(member))
                            for link in xml:
                                self.assertIn(posixpath.normpath(posixpath.join(owner,link.get("Target"))),z.namelist())
                    if name.endswith("xlsx"):
                        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
                        self.assertEqual(sheet.findtext('.//{*}c[@r="B2"]/{*}v'),"120")
                        self.assertEqual(sheet.findtext('.//{*}c[@r="B4"]/{*}f'),"SUM(B2:B3)")
                        self.assertEqual(len(ET.fromstring(z.read("xl/workbook.xml")).findall(".//{*}sheet")),2)
                    elif name.endswith("docx"):
                        self.assertEqual(len(ET.fromstring(z.read("word/document.xml")).findall(".//{*}tr")),2)
                    else:
                        self.assertEqual(len(ET.fromstring(z.read("ppt/presentation.xml")).findall(".//{*}sldId")),2)
                self.assertIn("매출",documents.office_text(dest))

    def test_requested_formats_distinguish_input_and_output(self):
        self.assertEqual(artifacts.request_formats("첨부한 CSV를 엑셀로 만들어 주세요","auto"),["xlsx"])
        self.assertEqual(artifacts.request_formats("Word와 PDF로 만들어 주세요","auto"),["docx","pdf"])
        self.assertEqual(artifacts.request_formats("PDF 만드는 방법을 설명해 주세요","auto"),[])
        self.assertEqual(artifacts.request_formats("이 표를 정리해 주세요","pptx"),["pptx"])

    def test_reject_empty_wrong_duplicate_unsafe_or_malformed_output(self):
        for items,required in [([],[]),([item("보고.md","  ")],[]),([item("보고.txt","요약")],["xlsx"]),
                              ([item("../자료.csv","a,b")],[]),([item("A.csv","a,b"),item("a.CSV","b,c")],[]),
                              ([item("슬라이드.pptx","텍스트뿐")],[]),([item("자료.xlsx","표 대신 요약")],[]),
                              ([item("자료.xlsx",'{"sheets":[{"name":"공백","rows":[[]]}]}')],[]),
                              ([item("페이지.html","이제 대시보드를 만들었습니다.")],[])]:
            with self.subTest(items=items), self.assertRaises(ValueError):
                artifacts.prepare(items,required)
        result=artifacts.prepare([item("자료.csv",'월,메모\r\n1월,"서울, 경기"\r\n')])[0]
        self.assertTrue(base64.b64decode(result["data"]).startswith(b"\xef\xbb\xbf"))

    def test_pdf_across_pages_roundtrips_korean_text(self):
        try:
            documents.native_helper()
        except ValueError:
            self.skipTest("macOS 앱 빌드 필요")
        data="# 보고서 시작\n\n"+"\n\n".join(f"{i+1}행에서 지역별 매출과 실적을 확인합니다." for i in range(100))+"\n\n마지막 결론"
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"보고.pdf"
            artifacts.write_file(artifacts.prepare([item(path.name,data)])[0],path)
            raw=path.read_bytes()
            self.assertGreater(len(re.findall(rb"/Type\s*/Page\b", raw)),1)
            self.assertIn(b"/ToUnicode",raw)
            try:
                from pypdf import PdfReader
            except ImportError:
                return
            pages=PdfReader(path).pages
            self.assertIn("마지막 결론",pages[-1].extract_text())

    def test_html_checks_body_navigation_inline_script_and_citations(self):
        page = '<title>일정</title><h1 id="첫날">일정 [W1]</h1><a href="#%EC%B2%AB%EB%82%A0">첫날</a>'
        checks = artifacts.prepare([item("일정.html", page)])[0]["checks"]
        self.assertEqual((checks["ids"], checks["staticAnchors"], checks["citationIds"]), (1, 1, ["W1"]))
        for source in ('<head><title>일정</title><main>첫날</main>',
                       '<style>.dot{width:1em;height:1em;background:green}</style><div class="dot"></div>'):
            self.assertIn("checks",artifacts.prepare([item("페이지.html",source)])[0])
        for bad in ["<html><head><title>일정</title></head><body><div></div></body></html>",
                    '<p id="a">일정</p><b id="a">중복</b>', '<a href="#day4">없는 날짜</a>']:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                artifacts.prepare([item("일정.html",bad)])
        script = '<script>document.body.textContent = "[W999]";</script>'
        dynamic = artifacts.prepare([item("일정.html",page+script)])[0]["checks"]
        self.assertEqual(dynamic["citationIds"], ["W1"])
        self.assertEqual(dynamic["scriptsChecked"] + dynamic["scriptsSkipped"], 1)
        if shutil.which("node"):
            with self.assertRaisesRegex(ValueError,"JavaScript"):
                artifacts.prepare([item("앱.html",page+"<script>const = 5;</script>")])


class ArtifactWorkflow(unittest.TestCase):
    def test_itinerary_html_completes_without_a_reviewer_and_repairs_file_defects(self):
        command = "후쿠오카 3박4일 일정 짜주고, html로 만들어줘"
        itinerary = '<h1>후쿠오카 3박 4일</h1>' + "".join(f'<section id="day{i}">{i}일차</section>' for i in range(1,5))
        def model(d,schema,_):
            if schema is wf.ROUTE:
                return route("answer",[work("plan","4일 동선과 근거를 확인하고 HTML 파일 제작은 후속 담당자에게 전달",title="일정 근거 검토")])
            self.assertIs(schema,wf.ARTIFACT)
            if not d["feedback"]:
                content = '<p id="x">중복</p><p id="x">일정</p>'
            elif "중복 ID" in d["feedback"]:
                content = itinerary+"<p>[W999]</p>"
            else:
                self.assertIn("W999",d["feedback"])
                content = itinerary
            return {"summary":"4일 일정을 작성했습니다.","artifacts":[item("후쿠오카.html",content)]}
        with tempfile.TemporaryDirectory() as root:
            provider = ScriptedProvider(model)
            office = Office(root,provider)
            try:
                bridge = Bridge(office)
                task = bridge.request("chatSend", dict(command=command,messageId="fukuoka-html",searchMode="off"))
                job = office.jobs[task["job"]]
                wait_for(lambda:job["status"] in ("done","blocked","failed"))
                self.assertEqual(job["status"],"done",job["error"])
                self.assertEqual([s["id"] for s in job["stages"]],["dispatch","artifact"])
                self.assertEqual([s["validation"] for s in job["stages"]],["local","local"])
                self.assertEqual([d["role"] for _,d in provider.calls],["author"]*4)
                file = bridge.request("artifactData",dict(id=job["id"],name="후쿠오카.html"))
                self.assertEqual(base64.b64decode(file["data"]).decode(),itinerary)
            finally:
                office.close()

    def test_optional_file_review_project_snapshot_and_manual_scope_approval(self):
        def model(d,schema,_):
            if schema is wf.ROUTE:
                return {**route("artifact"),"scopeDecision":"공개 자료를 추가로 포함"}
            if schema is wf.REVIEW:
                self.assertEqual(d["taskId"],"artifact")
                self.assertGreater(d["renderedFiles"][0]["checks"]["visibleTextLength"],0)
                return approve()
            return dict(summary="일정",artifacts=[item("일정.html","<main>여행 일정</main>")])
        with tempfile.TemporaryDirectory() as root:
            provider = ScriptedProvider(model)
            office = Office(root,provider)
            try:
                bridge = Bridge(office)
                project = bridge.request("projectSave",dict(name="납품",autonomy="manual",fileReview="independent"))
                job = office.jobs[office.submit("일정 HTML로 만들어줘",search_mode="off",project=project["id"])]
                bridge.request("projectSave",dict(id=project["id"],name="납품",autonomy="auto",fileReview="standard"))
                for stage, expected in (("dispatch","범위 변경"),("artifact","단계 결과")):
                    wait_for(lambda:job["status"]=="awaiting")
                    pending=next(s for s in job["stages"] if s["state"]=="approval")
                    self.assertEqual(pending["id"],stage)
                    self.assertIn(expected,pending["approval"]["reason"])
                    self.assertFalse(office.detail(job["id"])["artifacts"])
                    office.control(job["id"],"approve",stage_id=stage,approval_id=pending["approval"]["id"])
                self.assertEqual(job["status"],"done")
                self.assertEqual([d["taskId"] for _,d in provider.calls],["dispatch","artifact","artifact"])
                self.assertEqual([s["validation"] for s in job["stages"]],["local","peer"])
            finally:
                office.close()

    def test_resume_retired_dispatch_and_keep_cancelled_jobs_closed(self):
        command = "여행 일정을 HTML로 만들어줘"
        def model(d,schema,_):
            self.assertIs(schema,wf.ARTIFACT)
            return dict(summary="완성",artifacts=[item("일정.html","<main>일정</main>")])
        with tempfile.TemporaryDirectory() as root:
            office=Office(root,ScriptedProvider(model),start=False)
            try:
                job=office.jobs[office.submit(command,search_mode="off")]
                job.update(status="blocked",error=REVIEW_LIMIT_NOTICE)
                job["stages"][0].update(draft=route("artifact"),feedback="배정 범위를 수정하세요.",revisions=3,
                                        history=[dict(phase="reviewer",verdict="revise")])
                self.assertIn("배정 범위를 수정하세요",user_job_error(job))
                office.control(job["id"],"resume")
                self.assertEqual(job["stages"][0]["state"],"done")
                with office.lock:office.dispatch()
                wait_for(lambda:job["status"]=="done")
                cancelled=office.jobs[office.submit(command,search_mode="off")]
                office.control(cancelled["id"],"cancel")
                with self.assertRaises(ValueError):office.control(cancelled["id"],"resume")
            finally:
                office.close()
    def test_chat_save_preview_zip_edit_branch_and_restart(self):
        def model(data,schema,_):
            if schema is wf.ROUTE:
                return route()  # Even a direct-answer routing mistake cannot discard an explicit file request.
            if schema is wf.REVIEW:
                self.assertNotIn("preparedArtifacts",data["draft"])
                return approve()
            self.assertIs(schema,wf.ARTIFACT)
            if data.get("previousArtifacts"):
                original=data["previousArtifacts"][0]
                rows=json.loads(original["content"])["sheets"][0]["rows"]
                self.assertEqual(rows[1][1],120)
                outputs=[item(original["name"],workbook(240))]
            else:
                outputs=[item("매출.xlsx",workbook()),item("요약.html","<h1>월별 매출</h1><button>비교</button>")]
            return {"summary":"월별 매출 자료를 만들었습니다.","artifacts":outputs}

        with tempfile.TemporaryDirectory() as temp:
            office=Office(temp,ScriptedProvider(model))
            try:
                bridge=Bridge(office)
                a=bridge.request("chatSend",{"command":"첨부한 CSV를 엑셀과 HTML로 만들어 주세요","messageId":"artifact-start","searchMode":"off"})
                wait_for(lambda:office.detail(a["job"])["status"]=="done")
                first=office.conversation(a["thread"])["turns"][0]
                self.assertEqual(set(v["name"] for v in first["artifacts"]),{"매출.xlsx","요약.html"})
                self.assertNotIn("data",first["artifacts"][0])
                self.assertNotIn("base64",str(office.detail(a["job"])))
                p={"id":a["job"],"name":"매출.xlsx"}
                original=bridge.request("artifactData",p)
                path=Path(temp)/"실적.xlsx"
                bridge.request("writeArtifact",{**p,"path":str(path)})
                self.assertEqual(path.read_bytes(),base64.b64decode(original["data"]))
                archive=Path(temp)/"전부.zip"
                bridge.request("export",{"id":a["job"],"path":str(archive)})
                with zipfile.ZipFile(archive) as z:
                    self.assertEqual(z.read("artifacts/매출.xlsx"),path.read_bytes())
                for key,scope in [("artifact-edit",{"thread":a["thread"]}),("artifact-branch",{"sourceJob":a["job"]})]:
                    edit=bridge.request("chatSend",{**scope,"command":"매출.xlsx에서 1월 값을 240으로 바꿔주세요.","messageId":key,"searchMode":"off"})
                    wait_for(lambda:office.detail(edit["job"])["status"]=="done")
                    self.assertNotEqual(bridge.request("artifactData",{**p,"id":edit["job"]})["data"],original["data"])
                self.assertEqual(bridge.request("artifactData",p),original)
                self.assertEqual(execute(bridge,["save","1","매출.xlsx"])["artifact"],original)
                with self.assertRaises(ValueError):
                    bridge.request("artifactData",{"id":a["job"],"name":"기타.xlsx"})
            finally:
                office.close()
            reopened=Office(temp,start=False)
            try:
                self.assertEqual(Bridge(reopened).request("artifactData",p),original)
            finally:
                reopened.close()

    def test_invalid_model_output_never_publishes_or_finishes(self):
        def model(_,schema,stop):
            if schema is wf.ROUTE: return route()
            if schema is wf.REVIEW: return approve()
            return {"summary":"완성했습니다.","artifacts":[]}
        with tempfile.TemporaryDirectory() as temp:
            office=Office(temp,ScriptedProvider(model))
            try:
                j=office.submit("지역별 집계",artifact_format="xlsx",search_mode="off")
                wait_for(lambda:office.detail(j)["status"]=="blocked")
                self.assertEqual(office.detail(j)["artifacts"],[])
                self.assertEqual(office.detail(j)["result"],"")
            finally:
                office.close()
