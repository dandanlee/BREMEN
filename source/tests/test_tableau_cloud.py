import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from office import connector_api
from office.connectors import check_config
from office.desktop import Bridge
from office.engine import Office


class TableauCloudTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.office = Office(Path(temp.name), start=False)
        self.addCleanup(self.office.close)
        self.bridge = Bridge(self.office)
        self.config = {"host": "https://pod.online.tableau.com/#/site/Sales/views",
                       "tokenName": "Bremen"}
        self.ident = self.bridge.request("dataSave", {"kind": "tableau", "config": self.config,
                                         "name": "사이트", "secret": "fixture-pat"})

    def test_config_and_secret_scope(self):
        self.assertEqual(check_config("tableau", self.config)["site"], "Sales")
        for value in ["http://pod.online.tableau.com", "https://example.com",
                      "https://pod.online.tableau.com.example.com"]:
            with self.assertRaises(ValueError):
                check_config("tableau", {**self.config, "host": value, "site": "Sales"})
        self.assertNotIn("fixture-pat", json.dumps(self.office.meta("connections", {})))
        with self.assertRaises(ValueError):
            self.bridge.request("dataSave", {"id": self.ident, "kind": "tableau", "name": "수정",
                                "config": {**self.config, "tokenName": "다른 토큰"}})

    def test_status_on_failed_auth_then_retry_and_session_restart(self):
        status=lambda: self.bridge.request("serviceStatus", {})["data"][0]["status"]
        self.assertEqual(status(), "확인 대기")
        with patch.object(connector_api, "http", side_effect=ValueError("인증 거부")):
            with self.assertRaises(ValueError):
                self.bridge.request("dataBrowse", {"id":self.ident})
        self.assertEqual(status(), "확인 실패")
        with patch.object(connector_api, "http", side_effect=[
                {"credentials":{"site":{"id":"site"},"token":"fixture-session"}}, {}]):
            self.bridge.request("dataBrowse", {"id":self.ident})
        self.assertEqual(status(), "연결 확인됨")
        with self.office.lock:
            self.office.data_health.clear()
        self.assertEqual(status(), "인증 재입력 필요")

    def test_browse_preview_and_chat_attachment(self):
        def request(url, **kwargs):
            if url.endswith("/signin"):
                credentials = kwargs["payload"]["credentials"]
                self.assertEqual(credentials["personalAccessTokenSecret"], "fixture-pat")
                self.assertEqual(credentials["site"]["contentUrl"], "Sales")
                return {"credentials": {"site": {"id": "site-id"}, "token": "session"}}
            self.assertEqual(kwargs["headers"]["X-Tableau-Auth"], "session")
            if url.endswith("/signout"):
                return {}
            if "pageSize=" in url:
                kind = "views" if "/views?" in url else "datasources"
                self.assertIn("/sites/site-id/", url)
                return {kind: {kind[:-1]: [{"id": "resource", "name": "매출"}]},
                        "pagination": {"pageSize": "200", "totalAvailable": "1"}}
            if url.endswith("/views/resource/data"):
                return '지역,매출\r\n"서울,북부",23\r\n부산,12\r\n'.encode("utf-8-sig")
            if url.endswith("/read-metadata"):
                return {"data": [{"fieldCaption": "매출"}]}
            self.assertTrue(url.endswith("/query-datasource"))
            self.assertEqual(kwargs["payload"]["datasource"], {"datasourceLuid": "resource"})
            self.assertEqual(kwargs["payload"]["query"]["fields"], [{"fieldCaption": "매출"}])
            self.assertEqual(kwargs["payload"]["options"]["rowLimit"], 2)
            return {"data": [{"매출": 123}, {"매출": 456}]}

        with patch.object(connector_api, "http", side_effect=request):
            roots = self.bridge.request("dataBrowse", {"id": self.ident})["items"]
            for root in roots:
                items = self.bridge.request("dataBrowse", {"id": self.ident, "folder": root["key"], "search": "매출"})["items"]
                args = {"id": self.ident, "key": items[0]["key"], "limit": 1}
                if items[0]["type"] == "datasource":
                    args["fields"] = self.bridge.request("dataColumns", args)
                preview = self.bridge.request("dataPreview", args)
                self.assertEqual(preview["rows"], [["123"]] if "fields" in args else [["서울,북부", "23"]])
                self.assertIn("일부만", preview["note"])
                attached = self.bridge.request("dataAttach", {"token": preview["token"]})
                self.assertTrue(any(name.endswith(".csv") for name in attached["files"]))
                self.assertNotIn("fixture-pat", str(self.bridge.imports[attached["key"]]))

                self.assertFalse(self.bridge.request("serviceStatus", {})["sessionData"])
                turn = self.bridge.request("chatSend", {"command":"조회 결과를 알려줘", "account":"claude", "attachment":attached["key"],
                                                       "messageId":"service-status-"+items[0]["type"]})
                summary = self.bridge.request("serviceStatus", {"thread":turn["thread"]})
                source = {"service":"Tableau Cloud", "name":"사이트"}
                self.assertEqual(summary["sessionData"], [source])
                job = self.office.jobs[turn["job"]]
                payload, _ = self.office.context(job, job["stages"][0])
                self.assertEqual(payload["attachedDataServices"], [source])
                self.assertEqual(payload["bremenServices"]["data"][0]["status"], "연결 확인됨")
                for private in ("fixture-pat", "pod.online.tableau.com", "tokenName"):
                    self.assertNotIn(private, str(payload["bremenServices"]))
