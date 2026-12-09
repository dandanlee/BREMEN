"""Check common entry points and retired UI copy without opening user data."""
import re
from pathlib import Path
import tempfile
import unittest
from office.engine import Office

ROOT=Path(__file__).resolve().parents[1]
UI=ROOT/"ui"


class SurfaceAudit(unittest.TestCase):
    def test_shared_room_names_and_legacy_local_account_display(self):
        with tempfile.TemporaryDirectory() as root:
            office=Office(root,start=False)
            try:
                def visible():
                    view=office.snapshot()
                    self.assertEqual(list(view["workRooms"].values()),["대화실","기획실","개발실","자료 제작실"])
                    return next(p["label"] for p in view["profiles"] if p["id"]=="ollama")
                account=office.profiles["ollama"]
                self.assertEqual(visible(),"Ollama")
                account["label"]="Ollama · 이 Mac"
                self.assertEqual(visible(),"Ollama")
                self.assertEqual(account["label"],"Ollama · 이 Mac")
                account["label"]="기획팀 로컬"
                self.assertEqual(visible(),"기획팀 로컬")
            finally:
                office.close()

    def test_all_first_party_ui_modules_are_loaded(self):
        html=(UI/"index.html").read_text()
        scripts=re.findall(r'<script src="([^"]+)"',html)
        self.assertEqual(len(scripts),len(set(scripts)))
        self.assertEqual({p.name for p in UI.glob("*.js")},{s for s in scripts if "/" not in s})
        for script in scripts:self.assertTrue((UI/script).is_file(),script)

    def test_removed_settings_do_not_reappear_in_active_ui(self):
        ui="\n".join(p.read_text() for p in UI.glob("*.js"))+(UI/"index.html").read_text()
        for label in ("직무와 협업 상대","업무별 담당과 협업 상대","assignmentEditor","간단한 묻기","아이디어 개진","산출물 만들기","나의 일정",
                      "화면 기획과 비교","답변·완성 파일 검토","독립 검토해 줘"):
            self.assertNotIn(label,ui)
        self.assertNotIn('rpc("workOpen"',ui)
        self.assertIn('rpc("workReceive"',ui)  # Old, waiting requests can still be finished.

    def test_retired_tools_have_no_menu_hint_or_new_request_path(self):
        ui="\n".join(p.read_text() for p in UI.iterdir() if p.suffix in (".js",".html",".css"))
        bridge=(ROOT/"mac/Office.swift").read_text()+(ROOT/"office/desktop.py").read_text()
        for label in ("비서실","조직 관리","배포 모니터","비서 대화","조직도 편집","자동 브리핑","정기 점검","전체 본부",
                      "secretariat.js","organization.js","organization.css","watchForm","dotThread"):
            self.assertNotIn(label,ui)
        for method in ("secretarySend","orgGet","orgPropose","orgApprove","orgGrowth","watch","monitor"):
            self.assertNotIn('"'+method+'"',bridge)
            self.assertNotIn('rpc("'+method+'"',ui)

    def test_windows_host_identifies_itself_before_shared_controls_render(self):
        host=(ROOT/"release/Windows.cs").read_text()
        self.assertIn("window.bremenWindows=true",host)
        for file in ("app","chat","hardware","workspace","mcp","connections","screen-review"):
            self.assertIn("window.bremenWindows",(UI/(file+".js")).read_text())
