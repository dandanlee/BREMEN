import base64
import json
import tempfile
import unittest
from pathlib import Path

from office import artifacts, quality
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.engine import execution_metrics
from test_office import ScriptedProvider, reports, wait_for, write


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.provider = ScriptedProvider(lambda *_: dict(reports(),files=[],artifacts=[]))
        self.open()

    def open(self):
        self.o = Office(self.path, self.provider)
        self.addCleanup(self.o.close)
        self.bridge = Bridge(self.o)

    def submit(self, **options):
        params = dict(command="  안내를 만들어 줘.\n", mode="document", account="codex", searchMode="off",
                      mcpServers=[], messageId="delivery-%03d" % len(self.o.jobs))
        params.update(options)
        result = self.bridge.request("primarySend", params)
        self.assertEqual(result, self.bridge.request("primarySend", params))
        j = self.o.jobs[result["job"]]
        wait_for(lambda:j["status"] in ("done","blocked","failed","awaiting"))
        return j

    def record(self, j, version=0, **options):
        value = dict(scope="real", original=None, checks=[], minutes=None, use="unknown", note="")
        value.update(options)
        return self.bridge.request("recordReview",dict(id=j["id"],inspection=value,previousVersion=version))

    def test_missing_then_repaired_without_rewriting_command_or_rating(self):
        config = dict(criteria=["취소 반영"], requiredFiles=["안내.md"], sample=True)
        def reply(data,*_):
            self.assertEqual(data["command"],"  안내를 만들어 줘.\n")
            self.assertEqual(data["deliveryRequirements"],dict(criteria=["취소 반영"],requiredFiles=["안내.md"]))
            files = [] if len(self.provider.calls)==1 else [write("안내.md","확정 16명\n")]
            return dict(reports("[안내](안내.md)"), files=files, artifacts=[])
        self.provider.fn=reply
        j=self.submit(delivery=config)
        self.assertEqual(j["status"],"done",j["error"])
        self.assertEqual(len(self.provider.calls),2)
        self.assertEqual(j["missingDeliveries"][0]["files"],["안내.md"])
        self.assertIn("안내.md",self.provider.calls[-1][1]["feedback"])
        self.assertIsNone(self.o.summary(j)["firstReview"])
        self.assertEqual(self.o.summary(j)["quality"]["scope"],"sample")
        with self.assertRaises(ValueError):
            self.record(j,checks=["met"])
        with self.assertRaises(ValueError):
            self.submit(messageId=j["messageId"],delivery={"criteria":["다른 조건"]})

    def test_repeated_missing_file_never_becomes_completed(self):
        j=self.submit(delivery=dict(requiredFiles=["absent.txt"]))
        self.assertNotEqual(j["status"],"done")
        self.assertLessEqual(len(self.provider.calls),4)
        self.assertTrue(j["missingDeliveries"])

    def test_document_artifact_satisfies_file_requirement(self):
        self.provider.fn=lambda *_:dict(summary="문서",artifacts=[dict(name="brief.md",content="# 현장\n\n안내입니다.")])
        j=self.submit(artifactFormat="md",delivery=dict(requiredFiles=["brief.md"]))
        self.assertEqual(j["status"],"done",j["error"])
        self.assertEqual(len(self.provider.calls),1)
        self.assertEqual([a["name"] for a in artifacts.metadata(j)],["brief.md"])

    def test_standalone_text_preview_and_save_read_exact_current_turn(self):
        self.provider.fn=lambda data,*_:dict(reports(),files=[write("brief.md",data["command"])],artifacts=[])
        first=self.submit()
        second=self.submit(thread=first["thread"],command="  수정판\n")
        for j in (first,second):
            self.assertEqual(j["status"],"done",j["error"])
            self.assertFalse(j.get("artifacts"))
            meta=self.o.detail(j["id"])["artifacts"]
            self.assertEqual([a["name"] for a in meta],["brief.md"])
            args=dict(id=j["id"],name="brief.md")
            item=self.bridge.request("artifactData",dict(args,preview=True))
            self.assertEqual(base64.b64decode(item["data"]),j["command"].encode())
            path=self.path/(j["id"]+".md")
            self.bridge.request("writeArtifact",dict(args,path=str(path)))
            self.assertEqual(path.read_bytes(),j["command"].encode())
        for turn in self.o.conversation(first["thread"])["turns"]:
            self.assertEqual([a["name"] for a in turn["artifacts"]],["brief.md"])
        self.assertEqual(artifacts.metadata(dict(second,status="paused")),[])
        duplicate=dict(second,artifacts=[item])
        self.assertEqual(len(artifacts.metadata(duplicate)),1)
        with self.assertRaises(ValueError):
            artifacts.approved(second,"other.md")

    def test_observations_are_local_persist_and_do_not_change_work_or_timing(self):
        a=self.submit(delivery=dict(criteria=["시간","인원"]))
        before=execution_metrics(a)
        self.record(a,checks=["met","missing"],minutes=0,note="LOCAL-ONLY-REVIEW",use="opened")
        with self.assertRaises(ValueError):
            self.record(a,checks=["met","met"])
        b=self.submit(thread=a["thread"],command="시간을 바꿔 줘")
        self.assertNotIn("LOCAL-ONLY-REVIEW",json.dumps(self.provider.calls[-1][1]))
        self.assertNotIn("deliveryRequirements",self.provider.calls[-1][1])
        self.record(b,original=a["id"],minutes=4,use="edited")
        self.o.close()
        self.open()
        a,b=self.o.jobs[a["id"]],self.o.jobs[b["id"]]
        self.assertEqual(execution_metrics(a),before)
        self.assertFalse(a.get("firstReview"))
        self.assertEqual(self.o.summary(a)["quality"]["minutes"],0)
        self.assertEqual(self.o.summary(a)["quality"]["missing"],1)
        self.assertEqual(self.o.summary(b)["quality"]["original"],a["id"])
        self.assertEqual(self.o.detail(a["id"])["inspection"]["note"],"LOCAL-ONLY-REVIEW")

    def test_no_cross_thread_forward_nested_or_mixed_sample_links(self):
        a=self.submit()
        b=self.submit(thread=a["thread"])
        c=self.submit(thread=a["thread"])
        other=self.submit()
        self.record(a)
        self.record(b,original=a["id"])
        for j,parent in [(c,b),(other,a),(a,c),(c,c)]:
            with self.assertRaises(ValueError):
                self.record(j,version=j.get("inspectionVersion",0),original=parent["id"])
        with self.assertRaises(ValueError):
            self.record(a,version=1,scope="sample")
        with self.assertRaises(ValueError):
            self.record(c,original=a["id"],scope="sample")
        self.record(b,version=1,original=None)
        self.record(a,version=1,scope="sample")

    def test_bad_input_and_unknown_values(self):
        for config in ({"requiredFiles":["../x"]},{"criteria":"x"},{"sample":1},{"criteria":["x\ny"]},{"criteria":["  "]}):
            with self.assertRaises(ValueError):
                quality.requirements(config)
        a=self.submit()
        for bad in (dict(minutes=-1),dict(minutes=True),dict(use="pass"),dict(checks=["met"]),dict(note=123)):
            with self.assertRaises(ValueError):
                self.record(a,**bad)
        self.assertIsNone(self.o.summary(a)["quality"]["minutes"])
        self.assertEqual(self.o.summary(a)["quality"]["scope"],"unknown")
