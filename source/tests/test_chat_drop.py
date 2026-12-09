import base64
import json
import tempfile
import unittest
from pathlib import Path

from office import artifacts
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office


class ChatFileDrop(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.office=Office(self.root/"office",start=False)
        self.addCleanup(self.office.close)
        self.bridge=Bridge(self.office)

    def drop(self,name,data,key=None):
        return self.bridge.request("importDroppedFile",dict(name=name,content=base64.b64encode(data).decode(),attachment=key))

    def test_picker_and_drop_accumulate_and_send_the_editable_original(self):
        path=self.root/"디자인 메모.md"
        path.write_text("대표 색을 살립니다.")
        picked=self.bridge.request("import",{"paths":[str(path)]})
        raw=artifacts.presentation(json.dumps({"slides":[{"title":"원본","layout":"cover"}]}))
        attached=self.drop("소개.pptx",raw,picked["key"])
        attached=self.drop("기준.csv",b"n\n1",attached["key"])
        self.assertEqual(sorted(attached["files"]),sorted([path.name,"소개.pptx.txt","기준.csv"]))
        self.assertEqual(self.bridge.originals[attached["key"]],("소개.pptx",raw))
        sent=self.bridge.request("chatSend",dict(command="이 파일의 PPT 디자인 수정해줘",attachment=attached["key"],messageId="drop-original-request"))
        job=self.office.jobs[sent["job"]]
        self.assertTrue(job["stages"][0]["originalDesign"])
        self.assertEqual(job["files"]["기준.csv"],"n\n1")
        self.assertFalse(self.bridge.imports)

    def test_duplicate_failure_and_unsupported_drop_preserve_existing_draft(self):
        first=self.drop("근거.txt",b"first");key=first["key"]
        self.assertEqual(self.drop("근거.txt",b"first",key)["files"],first["files"])
        for name,data in [("근거.txt",b"changed"),("image.unknown",b"data"),("../other.txt",b"no")]:
            with self.assertRaises(ValueError):self.drop(name,data,key)
        self.assertEqual(self.bridge.imports[key],{"근거.txt":"first"})
        self.bridge.request("discardImport",{"key":key})
        with self.assertRaises(ValueError):self.drop("문서.txt",b"new",key)
