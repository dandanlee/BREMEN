"""Check the artwork shipped to browsers, account callbacks and MCP peers."""
import base64
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from office import brand, chatgpt_plan, mcp_native, mcp_transport

UI = brand.ASSETS.parent


class BrandTests(unittest.TestCase):
    def test_public_kit_only_contains_the_official_assets(self):
        sizes = (16, 32, 64, 128, 180, 192, 256, 512, 1024)
        files = {f"bremen-{n}.png": n for n in sizes}
        files["bremen-square-1024.png"] = 1024
        with zipfile.ZipFile(brand.ASSETS / "BREMEN-logos.zip") as kit:
            self.assertCountEqual(kit.namelist(), [*files, "bremen-mark.svg", "favicon.ico"])
            for name, size in files.items():
                data = kit.read(name)
                self.assertEqual(data, (brand.ASSETS / name).read_bytes())
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(struct.unpack(">II", data[16:24]), (size, size))
            for name in ("bremen-mark.svg", "favicon.ico"):
                self.assertEqual(kit.read(name), (UI / name).read_bytes())
            ico = kit.read("favicon.ico")
            self.assertEqual(struct.unpack_from("<3H", ico), (0, 1, 3))
            for i, size in enumerate((16, 32, 64)):
                w, h, length, offset = struct.unpack_from("<BB6xII", ico, 6 + 16*i)
                self.assertEqual((w, h), (size, size))
                self.assertEqual(ico[offset:offset+length], kit.read(f"bremen-{size}.png"))

    def test_browser_links_resolve(self):
        html = (UI / "index.html").read_text()
        links = re.findall(r'<link rel="(?:icon|apple-touch-icon|manifest)" href="([^"]+)"', html)
        self.assertIn("favicon.ico", links)
        self.assertIn("brand/site.webmanifest", links)
        self.assertIn("brand/bremen-180.png", links)
        for path in links:
            self.assertTrue((UI / path).is_file(), path)
        manifest = json.loads((brand.ASSETS / "site.webmanifest").read_text())
        self.assertEqual(manifest["name"], brand.NAME)
        self.assertEqual((brand.ASSETS / manifest["start_url"]).resolve(), UI / "index.html")
        for icon in manifest["icons"]:
            self.assertTrue((brand.ASSETS / icon["src"]).is_file())
        self.assertIn("maskable", [i.get("purpose") for i in manifest["icons"]])

    def test_login_is_self_contained_and_falls_back_to_text(self):
        for status in ("connected", "failed", "invalid"):
            html = chatgpt_plan.login_page(status).decode()
            self.assertIn(brand.NAME, html)
            self.assertIn('<link rel="icon"', html)
            self.assertIn('src="' + brand.icon_uri(128) + '"', html)
            self.assertNotRegex(html, r'https?://|<script|<form')
        with patch.object(brand, "icon_uri", side_effect=FileNotFoundError()):
            self.assertIn("연결하지 못했습니다", chatgpt_plan.login_page("failed").decode())
            self.assertNotIn("icons", brand.mcp_info("2025-11-25"))

    def check_info(self, info):
        self.assertEqual((info["name"], info["title"], info["version"]), ("bremen", "BREMEN", brand.VERSION))
        icon, = info["icons"]
        self.assertEqual((icon["mimeType"], icon["sizes"]), ("image/png", ["64x64"]))
        prefix, data = icon["src"].split(",", 1)
        self.assertEqual(prefix, "data:image/png;base64")
        self.assertEqual(base64.b64decode(data, validate=True), (brand.ASSETS / "bremen-64.png").read_bytes())

    def test_native_stdio_server_negotiates_icons(self):
        requests = [json.dumps(dict(jsonrpc="2.0", id=i, method="initialize", params={"protocolVersion": v}))
                    for i, v in enumerate(mcp_native.VERSIONS)]
        with tempfile.TemporaryDirectory() as folder:
            lines = subprocess.check_output([sys.executable, "-B", mcp_native.__file__, folder], cwd=folder,
                                            input="\n".join(requests)+"\n", text=True, timeout=8).splitlines()
        self.assertEqual(len(lines), len(requests))
        for rev, line in zip(mcp_native.VERSIONS, lines):
            response = json.loads(line)["result"]
            self.assertEqual(response["protocolVersion"], rev)
            if rev == "2025-11-25":
                self.check_info(response["serverInfo"])
            else:
                self.assertEqual(response["serverInfo"], {"name":"bremen", "version":brand.VERSION})

    def test_client_sends_the_image_to_an_actual_local_peer(self):
        peer = """import sys,json,pathlib
msg=json.loads(sys.stdin.readline())
p=msg['params']
pathlib.Path(sys.argv[1]).write_text(json.dumps(p['clientInfo']))
print(json.dumps(dict(jsonrpc='2.0',id=msg['id'],result=dict(protocolVersion='2025-06-18',capabilities=dict(tools={})))),flush=True)
sys.stdin.readline()
"""
        with tempfile.TemporaryDirectory() as folder:
            capture = Path(folder) / "client.json"
            spec = dict(type="stdio", command=sys.executable, args=["-B", "-c", peer, str(capture)])
            with mcp_transport.Client(spec, {}, threading.Event()) as client:
                self.assertEqual(client.version, "2025-06-18")
                self.check_info(json.loads(capture.read_text()))

    def test_codex_only_receives_its_supported_identity_fields(self):
        self.assertEqual(brand.client_info("orchestrator_office"),
                         dict(name="orchestrator_office", title="BREMEN", version=brand.VERSION))
        self.assertEqual(brand.USER_AGENT, "BREMEN/" + brand.VERSION)

