import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zipfile

from office.engine import html_previews
from office.files import export_zip, import_sources, run_checks
from office.web_app import needs_service, report_note, shell_for


class WebDelivery(unittest.TestCase):
    def test_static_pages_stay_direct(self):
        for text in ('<p>fetch("/api")</p>', '<script>fetch("./data.json")</script>',
                     '<script>fetch("https://example.org/api")</script>',
                     '<script src="https://example.org/main.js"></script>',
                     '<script src="http://[bad"></script>'):
            files = {"index.html":text, "main.js":'fetch("/api")'}
            self.assertEqual(html_previews(dict(files=files, stages=[])), [dict(path="index.html", stage="")])
            self.assertEqual(report_note(files), "")

    def test_routes(self):
        for code in ('fetch("/api")', 'axios.get(`../api/list`)', 'new WebSocket("ws://localhost:8080")',
                     "new EventSource('http://127.0.0.1:8080/changes')"):
            self.assertTrue(needs_service("x", {"x":"<script>"+code+"</script>"}), code)
        self.assertTrue(needs_service("x", {"x":'<form method="POST">'}))
        self.assertFalse(needs_service("x", {"x":'<form method="post" action="https://example.org">'}))
        self.assertIn("찾지 못했습니다", report_note({"x.htm":'<form method="post">'}))

    def test_relative_modules_and_cycles(self):
        files = {"public/index.htm":'<script type="module" src="/main.js?v=1"></script>',
                 "public/main.js":'import "./a%20b.js"', "public/a b.js":'import "./main.js"; fetch("/items")',
                 "backend.py":"from http.server import ThreadingHTTPServer"}
        self.assertTrue(needs_service("public/index.htm", files))
        del files["backend.py"]
        self.assertFalse(needs_service("public/index.htm", files))

    def test_draft_uses_merged_tree_without_mutating_original(self):
        files = {"index.html":"Hello", "app.js":'fetch("/api/state")', "old.command":"#!/bin/sh\n"}
        edits = [dict(operation="write",path="index.html",content='<script src="./app.js"></script>'),
                 dict(operation="delete",path="old.command"),
                 dict(operation="write",path="Start.command",content="#!/bin/sh\n"),
                 dict(operation="write",path="README.md",content="Start")]
        stages = [dict(id="x",state="pending",draft=dict(files=edits)),dict(id="y",state="done",draft=dict(files=edits))]
        self.assertEqual(html_previews(dict(files=files,stages=stages)),
                         [dict(stage="",path="index.html"),dict(stage="x",path="index.html",
                          service=dict(commands=["Start.command"],guides=["README.md"]))])
        self.assertIn("old.command",files)

    def test_parse_only_and_unknown_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp)/"must-not-exist"
            for shell in ("sh","bash","zsh"):
                if Path("/bin",shell).is_file():
                    result = run_checks({"Start.command":f'#!/bin/{shell}\ntouch "{marker}"\n'})[0]
                    self.assertEqual(result["status"],"pass",result)
                    self.assertFalse(marker.exists())
            self.assertEqual(run_checks({"a.command":"#!/bin/sh\nif then\n"})[0]["status"],"fail")
            self.assertEqual(run_checks({"a.command":"#!/usr/bin/python3\n"})[0]["status"],"skipped")
            self.assertEqual(shell_for("a.command","#!/usr/bin/env bash\n"),"bash")
            self.assertIsNone(shell_for("a.command","#!/bin/sh\r\n"))
            self.assertIsNone(shell_for("a.command","#!/bin/shadow\n"))

    def test_actual_zip_mode_contents_and_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)/"source"
            src.mkdir()
            files = {"index.html":'<script>fetch("/api/start")</script>', "README.md":"Open",
                     "Open.command":"#!/bin/sh\nexit 0\n","Other.command":"plain", "helper.sh":"#!/bin/sh\n"}
            for name, text in files.items():
                (src/name).write_text(text)
            self.assertEqual(import_sources([src]), (files,0))
            target = Path(tmp)/"out.zip"
            export_zip(target,files,"Original report")
            with zipfile.ZipFile(target) as z:
                for name, text in files.items():
                    entry = z.getinfo("project/"+name)
                    self.assertEqual(entry.external_attr >> 16 & 0o111, 0o100 if name=="Open.command" else 0)
                    self.assertEqual(z.read(entry).decode(),text)
                report = z.read("업무보고.md").decode()
                self.assertIn("project/Open.command",report)
                self.assertIn("project/README.md",report)
                self.assertIn("저장 결과와 경고",report)
                self.assertTrue(report.endswith("Original report"))
            if os.name=="posix" and shutil.which("unzip"):
                subprocess.run(["unzip","-q",str(target),"project/*"],cwd=tmp,check=True)
                self.assertTrue(os.access(Path(tmp)/"project/Open.command",os.X_OK))
