from email.message import Message
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from office import accounts, workflow as wf
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.mcp_connections import Tools
from office.mcp_native import NativeSession, SERVER
from office.mcp_transport import Client, MCPError
from test_office import wait_for

FIXTURE=Path(__file__).parent/"fixtures/office_mcp.py"


class MCPTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.office=Office(self.root/"office",start=False)
        self.addCleanup(self.office.close)
        self.bridge=Bridge(self.office)
        self.stop=threading.Event()
        self.config=dict(type="stdio",command=sys.executable,args=["-B",str(FIXTURE.resolve()),str(self.root/"writes")])

    def register(self,models=("codex","claude","gemini")):
        preview=self.bridge.request("mcpProbe",{**self.config,"env":{"TEST_MCP_SECRET":"private-test-value"}})
        self.assertEqual([r["name"] for r in preview["tools"]],["lookup","remember"])
        return self.bridge.request("mcpSave",dict(name="자료",token=preview["token"],models=list(models),allowed=["lookup","remember"]))

    def scoped(self,kind="codex",**kwargs):
        key=self.office.submit("작업 문의",search_mode="off",**kwargs)
        job=self.office.jobs[key]
        tools=Tools(self.office.mcp,job,kind,"expert-answer",self.stop,lambda *a:None)
        self.addCleanup(tools.close)
        return job,tools

    def test_registry_model_scope_real_pages_revocation_and_session_privacy(self):
        ident=self.register(("codex","claude"))
        self.assertNotIn("private-test-value",self.office.mcp.path.read_text())
        self.assertNotIn("private-test-value",json.dumps(self.bridge.request("mcpList",{})))
        job,tools=self.scoped()
        lookup=next(k for k,(_,t) in tools.entries.items() if t["name"]=="lookup")
        result=tools.call(lookup,{"value":"자료"})
        self.assertFalse(result["isError"])
        self.assertIn('"authenticated": true',result["text"])
        self.assertEqual(len(self.scoped("gemini")[1].specs),0)
        self.assertEqual(len(self.scoped(mcp_servers=[])[1].specs),0)
        self.assertEqual(self.office.mcp.grants(None,True,False),{})
        self.assertEqual(self.office.mcp.grants(None,False,True),{})
        with self.assertRaises(ValueError): self.office.mcp.grants([ident],False,True)
        row=self.office.mcp.public()[0]
        self.bridge.request("mcpManage",dict(id=ident,version=row["version"],enabled=False))
        with self.assertRaises(MCPError):tools.call(lookup,{})
        self.assertTrue(any(e["kind"]=="mcp" for e in job["events"]))

    def test_secretariat_reads_only_configured_lookup_and_never_requests_approval(self):
        self.register()
        calendar=dict(status="ready",events=[dict(title="출시 회의",start="10:00",end="11:00",calendar="Outlook")])
        with self.assertRaises(ValueError):
            self.bridge.request("secretarySend",dict(command="새 요청",messageId="sec-read-only"))
        job,_=self.scoped()
        job.update(thread="office-dot",specialist="secretariat",calendar=calendar,status="done",usedMcpServices=["자료"])
        self.office.save(job)
        turn=self.office.conversation("office-dot")["turns"][0]
        self.assertTrue(turn["usedArchivedSchedule"])
        self.assertNotIn("Outlook",json.dumps(turn))
        self.assertEqual(job["calendar"],calendar)
        self.assertEqual(job["specialist"],"secretariat")
        self.assertIsNone(job.get("organization"))
        self.assertFalse(job["requiredFormats"])
        tools=Tools(self.office.mcp,job,"codex","expert-answer",self.stop,lambda *args:None)
        self.addCleanup(tools.close)
        lookup,=tools.entries
        self.assertEqual(tools.entries[lookup][1]["name"],"lookup")
        normal,others=self.scoped()
        write=next(key for key,(_,t) in others.entries.items() if t["name"]=="remember")
        with self.assertRaises(MCPError):tools.call(write,{"value":"변경"})
        self.assertIn("received 회신",tools.call(lookup,{"value":"회신"})["text"])
        self.assertEqual(self.office.mcp.approvals(),[])
        self.assertFalse((self.root/"writes").exists())
        self.assertNotEqual(normal.get("specialist"),"secretariat")
        self.assertEqual(self.office.conversation("office-dot")["turns"][0]["usedMcpServices"],["자료"])
        with self.assertRaisesRegex(ValueError,"읽기 전용"):
            self.office.submit("문서를 바꿔",thread="office-dot",worker="development")

    def test_effect_denied_then_approved_once_across_engine_retry(self):
        self.register()
        job,tools=self.scoped()
        alias=next(k for k,(_,t) in tools.entries.items() if t["name"]=="remember")
        for decision in (False,True):
            outcome=[]
            worker=threading.Thread(target=lambda:outcome.append(tools.call(alias,{"value":"피아노"})))
            worker.start()
            req=wait_for(lambda:(self.office.snapshot()["mcpApprovals"] or [None])[0])
            self.assertEqual(req["arguments"],{"value":"피아노"})
            self.assertFalse((self.root/"writes").exists())
            self.bridge.request("mcpDecision",dict(id=req["id"],allow=decision))
            worker.join(4);self.assertFalse(worker.is_alive())
            self.assertEqual(outcome[0]["isError"],not decision)
        self.assertFalse(tools.call(alias,{"value":"피아노"})["isError"])
        self.assertEqual((self.root/"writes").read_text().splitlines(),["피아노"])
        self.assertNotIn("mcpEffects",self.office.detail(job["id"]))

    def test_lost_write_reply_stops_even_on_claimed_success_and_survives_reopen(self):
        key=self.register()
        observations=[]
        class Provider:
            def specialist(inner, profile, model, effort, instructions, data, schema, stop, progress, work, external=None):
                alias=next(k for k in external.entries if "remember" in k)
                result=external.call(alias,{"value":"한 번"})
                observations.append((result["isError"],data.get("updates")))
                if len(observations)==1:
                    # Changing the arguments must not send another write before reconciliation.
                    observations.append((external.call(alias,{"value":"다른 값"})["isError"],None))
                return dict(summary="완료",report="완료",disposition="pass",files=[],artifacts=[]),{}
        self.office.provider=Provider()
        row=self.office.send_chat("로컬 모의 기록",mode="question",primary=True,search_mode="off",
                                  message_id="uncertain-write",mcp_servers=[key])
        ident=row["job"]
        original=Client.call
        def lost(client,name,args):
            with self.office.lock:
                self.assertTrue(self.office.mcp.in_flight)
                self.assertFalse(self.office.mcp.uncertain(self.office.jobs[ident]))
            original(client,name,args)
            raise OSError("reply lost after local write")
        with patch.object(Client,"call",lost):
            with self.office.lock:self.office.dispatch()
            req=wait_for(lambda:(self.office.snapshot()["mcpApprovals"] or [None])[0])
            self.office.mcp.decide(req["id"],True)
            wait_for(lambda:not self.office.live)
        self.assertEqual(self.office.jobs[ident]["status"],"blocked")
        self.assertFalse(self.office.mcp.in_flight)
        self.assertEqual([v[0] for v in observations],[True,True])
        self.office.close()
        reopened=Office(self.root/"office",Provider())
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.detail(ident)["unconfirmedTools"],["자료 · remember"])
        self.assertEqual(reopened.conversation(row["thread"])["turns"][0]["unconfirmedTools"],["자료 · remember"])
        with self.assertRaisesRegex(ValueError,"외부"):
            reopened.control(ident,"resume")
        note="외부에서 기록 한 건을 확인했습니다."
        reopened.control(ident,"resume",note)
        wait_for(lambda:reopened.jobs[ident]["status"]=="done")
        self.assertEqual(observations[-1],(True,[note]))
        self.assertEqual(reopened.detail(ident)["unconfirmedTools"],[])
        self.assertEqual((self.root/"writes").read_text().splitlines(),["한 번"])
        self.assertEqual(reopened.mcp.approvals(),[])

    def test_native_proxy_round_trip_and_session_configurations(self):
        self.register()
        for family in ("codex","claude"):
            _,tools=self.scoped(family)
            native=NativeSession(tools)
            try:
                args=[];env={}
                native.configure(family,args,env)
                if family=="codex":self.assertIn("mcp_servers.bremen=",args[1])
                elif family=="claude":self.assertEqual(json.loads(Path(args[1]).read_text())["mcpServers"][SERVER],native.config)
                with Client(dict(type="stdio",**native.config),{},self.stop) as proxy:
                    catalog=proxy.tools()
                    name=next(name for name,tool in catalog.items() if tool["readOnly"])
                    self.assertIn("received "+family,proxy.call(name,dict(value=family))["text"])
            finally:native.close()
            self.assertFalse(native.root.exists())

    def test_three_normal_subscription_adapters_relay_a_real_tool_result(self):
        self.register()
        provider=self.office.provider
        fixture=Path(__file__).parent/"fixtures/provider_mcp.py"
        for family in ("codex","claude","gemini"):
            _,tools=self.scoped(family)
            launcher=self.root/family
            launcher.write_text("#!"+sys.executable+"\nimport os,sys\nos.execv(sys.executable,"+
                                repr([sys.executable,"-B",str(fixture.resolve()),family])+"+sys.argv[1:])\n")
            launcher.chmod(0o700)
            with patch.object(accounts,"binary",return_value=str(launcher)),patch.object(accounts,"subscription_launch",return_value=([str(launcher),"--model","gemini-test"],dict(os.environ))):
                from historical_office import code_call
                profile={"kind":family}
                answer,_=code_call(profile,provider.specialist,profile,"test","auto","규칙",{},wf.obj(result=wf.STR),
                                             self.stop,lambda *_:None,external=tools)
            self.assertIn("received "+family,answer["result"])

    def test_direct_provider_cards_cannot_bypass_per_turn_subscription_checks(self):
        for family in ("codex","claude","gemini","cursor"):
            with patch("office.terminals.Terminal") as tty:
                with self.assertRaises((ValueError,accounts.SubscriptionError)):
                    self.bridge.terminals.create(dict(kind="provider",account=family,cwd=str(self.root)))
                tty.assert_not_called()

    def test_archived_accounts_cannot_receive_mcp_grants(self):
        self.register()
        for kind in ("api","claude-api","gemini-api"):
            _,tools=self.scoped(kind)
            self.assertFalse(tools.entries)
        _,active=self.scoped("claude")
        self.assertTrue(active.entries)

    def test_streamable_http_json_sse_headers_session_and_shutdown(self):
        self.config=dict(type="http",url="https://example.test/mcp")
        client=Client(self.config,{"token":"sample"},self.stop)
        methods=[]
        def open_(request,timeout):
            op=request.get_method()
            msg=json.loads(request.data) if request.data else {}
            methods.append((op,msg.get("method")))
            self.assertEqual(request.get_header("Authorization"),"Bearer sample")
            headers=Message()
            if msg.get("method")=="initialize":
                headers["Mcp-Session-Id"]="office-session"
                result=dict(protocolVersion="2025-06-18",capabilities={"tools":{}})
            else:
                self.assertEqual(request.get_header("Mcp-session-id"),"office-session")
                self.assertEqual(request.get_header("Mcp-protocol-version"),"2025-06-18")
                result={"content":[{"type":"text","text":"remote"}]}
            data=json.dumps(dict(jsonrpc="2.0",id=msg.get("id"),result=result)).encode()
            if msg.get("method")=="tools/call":
                headers["Content-Type"]="text/event-stream"
                data=b": keepalive\n\nevent: message\ndata: "+data+b"\n\n"
            else:headers["Content-Type"]="application/json"
            body=io.BytesIO(data);body.headers=headers
            return body
        with patch.object(client.opener,"open",side_effect=open_):
            with client:self.assertEqual(client.call("lookup",{}),{"text":"remote","isError":False})
        self.assertEqual(methods[-1],("DELETE",None))
