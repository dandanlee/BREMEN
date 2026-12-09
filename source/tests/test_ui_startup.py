import re
import shutil
import subprocess
import unittest
from pathlib import Path


class NativeBridgeContractTests(unittest.TestCase):
    def test_ui_commands_are_routed_by_native_host(self):
        root = Path(__file__).resolve().parents[1]
        commands = {match.group(1) for source in (root / "ui").glob("*.js")
                    for match in re.finditer(r'''\brpc\(["'](\w+)["']''', source.read_text())}
        native = (root / "mac/Office.swift").read_text().split("switch method {", 1)[1]
        native = native.split("func webView(", 1)[0]
        routed = {name for case in re.findall(r'case\s+("\w+"(?:\s*,\s*"\w+")*)\s*:', native)
                  for name in re.findall(r'"(\w+)"', case)}
        self.assertFalse(commands - routed, "UI commands missing from native bridge: " +
                         ", ".join(sorted(commands - routed)))


@unittest.skipUnless(shutil.which("node"), "Node required for UI startup tests")
class UIStartupTests(unittest.TestCase):
    def test_chat_work_modes_and_manual_actions(self):
        subprocess.run(["node", str(Path(__file__).with_name("chat_rounds.js"))], check=True, timeout=10)

    def test_settings_and_skill_editor(self):
        subprocess.run(["node", str(Path(__file__).with_name("workspace_settings.js"))], check=True, timeout=10)

    def test_workroom_desks(self):
        subprocess.run(["node", str(Path(__file__).with_name("workrooms.js"))], check=True, timeout=10)

    def test_visible_office_floor(self):
        subprocess.run(["node", str(Path(__file__).with_name("floor_layout.js"))],
                       check=True, timeout=10)

    def test_workspace_resize_and_restore(self):
        subprocess.run(["node", str(Path(__file__).with_name("workspace_panes.js"))], check=True, timeout=10)

    def test_startup_and_error_recovery(self):
        subprocess.run(["node", str(Path(__file__).with_name("startup.js"))],
                       check=True, timeout=10)

    def test_thread_menu_interaction(self):
        subprocess.run(["node", str(Path(__file__).with_name("thread_menu.js"))],
                       check=True, timeout=10)
