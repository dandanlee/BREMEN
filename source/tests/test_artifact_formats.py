import base64
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
import zipfile

from office import artifacts, documents, presets, workflow
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from test_office import ScriptedProvider, wait_for


REPORT = """# 매출 검토

| 월 | 매출 |
|---|---|
| 1월 | 120원 |
| 2월 | 180원 |

[자료 정의](https://example.org/metrics)

```sql
SELECT 120
  AS revenue;
```
"""
BOOK = {"sheets":[{"name":"매출","formats":["text","date","krw","percent"],
                   "rows":[["거래 ID","기준일","매출","목표 달성률"],["001","2026-01-01",120,0.8],
                           ["002","2026-02-01",180,1.2],["합계",None,{"formula":"SUM(C2:C3)"},None]]}]}
SOURCES = {
    "docx":REPORT, "pdf":REPORT, "xlsx":json.dumps(BOOK,ensure_ascii=False),
    "pptx":json.dumps({"slides":[{"title":"2월 매출은 60원 증가","layout":"bars","unit":"원",
                                  "values":[{"label":"1월","value":120},{"label":"2월","value":180}]}]},ensure_ascii=False),
    "html":'<main><h1 id="매출">월별 매출</h1><a href="#매출">실적 보기</a></main>',
    "csv":'거래 ID,설명,매출\r\n001,"서울, 경기",120\r\n002,"두 줄\n설명",180\r\n',
    "md":"# 매출 메모\n\n```sql\nSELECT 120;\n```\n", "txt":"거래 ID\n  001\n",
    "json":'{"rows":[{"id":"001","amount":120,"missing":null}]}',
    "py":"def revenue(rows):\n    return sum(r['amount'] for r in rows)\n",
    "js":"export const revenue = rows => rows.reduce((n, row) => n + row.amount, 0);",
    "css":'@media (min-width: 30em) { .total::before { content: "{"; color: #14566a; } }',
    "sql":"-- 월별 매출\nSELECT month, SUM(amount) AS total FROM sales GROUP BY month;",
    "svg":'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><title>월간 변화</title><path d="M5 40 L90 8" stroke="teal"/></svg>',
}


class CompleteFormatTests(unittest.TestCase):
    def test_chat_routes_every_format_and_saves_the_checked_bytes(self):
        self.assertEqual(set(artifacts.FORMATS),set(SOURCES))
        def author(data,schema,stop):
            self.assertIs(schema,workflow.ARTIFACT)
            kind, = data["requestedFormats"]
            skill = next(k for k,v in presets.FORMAT_SKILLS.items() if kind in v)
            self.assertIn(presets.PROCEDURES[skill][0],[s["name"] for s in data["recommendedSkills"]])
            return dict(summary="완성",artifacts=[dict(name="월별 실적."+kind,content=SOURCES[kind])])
        with tempfile.TemporaryDirectory() as temp:
            provider = ScriptedProvider(author)
            office = Office(Path(temp)/"사무실",provider)
            try:
                with patch("office.desktop.connection",return_value={"codex":"chatgpt"}):
                    bridge=Bridge(office)
                for kind in SOURCES:
                    with self.subTest(kind=kind):
                        response=bridge.request("chatSend",dict(command="월별 매출 자료를 만들어 주세요",artifactFormat=kind,
                                                account="codex",searchMode="off",messageId="format-test-"+kind))
                        job=office.jobs[response["job"]]
                        wait_for(lambda:job["status"] in ("done","blocked","failed"))
                        self.assertEqual(job["status"],"done",job["error"])
                        self.assertEqual([s["id"] for s in job["stages"]],["artifact"])
                        info,=office.conversation(job["thread"])["turns"][0]["artifacts"]
                        part=bridge.request("artifactData",dict(id=job["id"],name=info["name"]))
                        self.assertTrue(part["checks"])
                        path=Path(temp)/info["name"]
                        bridge.request("writeArtifact",dict(id=job["id"],name=info["name"],path=str(path)))
                        self.assertEqual(path.read_bytes(),base64.b64decode(part["data"]))
                        self.assertIn("fileChecks" if kind not in ("html","pptx") else "htmlChecks" if kind=="html" else "slideCount",info)
                self.assertEqual(len(provider.calls),len(SOURCES))
            finally:
                office.close()

    def test_native_document_and_workbook_roundtrip(self):
        def package(kind):
            return zipfile.ZipFile(io.BytesIO(artifacts.render(kind,SOURCES[kind])))
        with package("docx") as z:
            doc=ET.fromstring(z.read("word/document.xml"))
            rel=ET.fromstring(z.read("word/_rels/document.xml.rels"))
            self.assertIsNotNone(doc.find(".//{*}tblHeader"))
            link=doc.find(".//{*}hyperlink")
            rid=link.get("{"+artifacts.OFFICE+"/relationships}id")
            self.assertEqual(rel.find(f"*[@Id='{rid}']").get("Target"),"https://example.org/metrics")
            self.assertIn("  AS revenue;",[x.text for x in doc.findall(".//{*}t")])
        with package("xlsx") as z:
            ws=ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
            styles=ET.fromstring(z.read("xl/styles.xml")).find("{*}cellXfs")
            self.assertEqual(ws.find("{*}autoFilter").get("ref"),"A1:D4")
            for ref,value,format_id in (("B2","46023","164"),("C2","120","165"),("D2","0.8","10"),("C4","300","165")):
                cell=ws.find(f'.//{{*}}c[@r="{ref}"]')
                self.assertEqual(cell.findtext("{*}v"),value)
                self.assertEqual(styles[int(cell.get("s"))].get("numFmtId"),format_id)
            self.assertEqual(ws.findtext('.//{*}c[@r="A2"]/{*}is/{*}t'),"001")

    def test_pdf_repeats_table_headers_with_searchable_first_and_last_rows(self):
        content="| 거래명 | 매출 기준 |\n|---|---|\n"+"\n".join(f"| 거래{i:03d} | 예시 매출 {i}원 |" for i in range(95))
        file=artifacts.prepare([dict(name="표.pdf",content=content)])[0]
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/file["name"]
            artifacts.write_file(file,path)
            text=documents.pdf_text(path)
            self.assertGreater(file["checks"]["pageCount"],1)
            self.assertEqual(text.count("매출 기준"),file["checks"]["pageCount"])
            for i in range(95):
                self.assertEqual(text.count(f"거래{i:03d}"),1)

    def test_merged_delivery_checks_names_and_preview_resolves_companions(self):
        html='<link rel="stylesheet" href="./자료.css"><h1>매출</h1><script src="작업.js"></script>'
        inputs=[dict(name="요약.pptx",content=SOURCES["pptx"]),dict(name="보기.html",content=html),
                dict(name="자료.css",content=SOURCES["css"]),dict(name="작업.js",content="document.title='매출'")]
        parts=artifacts.prepare(inputs)
        self.assertEqual(parts[1]["checks"]["localAssets"],["자료.css","작업.js"])
        view=artifacts.for_preview(parts[1],parts)
        self.assertEqual(base64.b64decode(view["data"]).decode(),html)
        self.assertIn("data:text/css;base64,",view["previewHTML"])
        self.assertIn("data:text/javascript;base64,",view["previewHTML"])
        with self.assertRaisesRegex(ValueError,"파일 이름"):artifacts.prepare([*inputs,inputs[0]])
        with self.assertRaisesRegex(ValueError,"함께 제출"):artifacts.prepare(inputs[:-1])
        remote=artifacts.prepare([dict(name="원문.html",content='<p><a href="https://example.org">원문</a></p>')])[0]
        self.assertEqual(remote["checks"]["networkAssets"],0)

    def test_plain_lesson_steps_gain_a_diagram_without_fabricating_measurements(self):
        content="# 실습 ② 매출 막대 차트를 만듭니다\n- Category를 선택합니다. 필터를 확인합니다.\n- 매출로 정렬합니다.\n- 첫 번째 값을 기록합니다."
        deck=artifacts.prepare([dict(name="교안.pptx",content=content)])[0]
        self.assertEqual(deck["checks"]["visuals"]["diagrams"],1)
        self.assertEqual(deck["checks"]["visuals"]["charts"],0)
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(deck["data"]))) as z:
            slide=ET.fromstring(z.read("ppt/slides/slide1.xml"))
            text="".join(t.text or "" for t in slide.findall(".//{*}t"))
            for phrase in ("Category를 선택합니다.","필터를 확인합니다.","첫 번째 값을 기록합니다."):
                self.assertIn(phrase,text)

    def test_open_format_guidance_keeps_explicit_formats_and_previous_edits(self):
        previous=[{"name":"이전 실적.xlsx","kind":"xlsx"}]
        self.assertEqual(artifacts.suggested_formats("제안서로 작성",["pdf"],previous),["pdf"])
        self.assertEqual(artifacts.suggested_formats("합계를 수정해 주세요",[],previous),["xlsx"])
        self.assertEqual(artifacts.suggested_formats("제안서를 파일로 만들어줘",[]),["docx"])
        self.assertEqual(artifacts.request_formats("파이썬 파일 만들어줘","auto"),["py"])
        self.assertEqual(artifacts.request_formats("자바스크립트 파일 만들어줘","auto"),["js"])

    def test_local_checks_find_real_defects_without_executing_source(self):
        malformed={"csv":"a,b\n1,2,3", "json":'{"n":NaN}', "py":"def unfinished(", "css":"a{color:red",
                   "sql":"SELECT (SUM(amount) FROM a", "svg":'<svg xmlns="http://www.w3.org/2000/svg"><use href="#missing"/></svg>'}
        for kind,source in malformed.items():
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                artifacts.prepare([dict(name="x."+kind,content=source)])
        with self.assertRaisesRegex(ValueError,"중복"):artifacts.render("json",'{"a":1,"a":2}')
        with patch("office.files.shutil.which",return_value=None):
            self.assertEqual(artifacts.prepare([dict(name="read.js",content=SOURCES["js"])])[0]["checks"]["syntax"],"skipped")
        if shutil.which("node"):
            esm="const amount = 120; export default amount;"
            self.assertEqual(artifacts.prepare([dict(name="total.js",content=esm)])[0]["checks"]["syntax"],"pass")
            with self.assertRaisesRegex(ValueError,"JavaScript"):
                artifacts.prepare([dict(name="classic.html",content="<p>실적</p><script>"+esm+"</script>")])
        for source in ("SELECT $$ an unbalanced ) in a literal $$", "SELECT ')' FROM t /* ( */", "SELECT (1) FROM t;"):
            self.assertTrue(artifacts.prepare([dict(name="select.sql",content=source)]))
        items=[dict(name="매출."+k,content=v) for k,v in SOURCES.items()]
        self.assertEqual(len(artifacts.prepare(items,artifacts.FORMATS)),14)
