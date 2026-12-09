"""Exercise the shipping Office and transport without network, credentials or credit use."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest.mock import patch, Mock

from office import accounts as ac, chatgpt_plan as g, workflow
from office.engine import Office
from office.desktop import Bridge


def event(obj):
    return b"data: "+json.dumps(obj).encode()+b"\n\n"


def completed(answer):
    output=[dict(type="message",role="assistant",content=[dict(type="output_text",text=json.dumps(answer,ensure_ascii=False))])]
    return event(dict(type="response.completed",response=dict(status="completed",output=output,usage=dict(input_tokens=17,output_tokens=8))))


class Plan(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        loc=patch.object(g,"location",lambda d,k:str(self.root/"credentials"/k))
        loc.start()
        self.addCleanup(loc.stop)
        self.office=Office(self.root/"office",start=False)
        self.addCleanup(lambda:self.office.close())
        self.profile=self.office.profile("chatgpt")
        self.base=g.folder(self.profile)
        self.session=dict(host="urn:uuid:a",client="client",sub="subject",plan="plus",access="SECRET-ACCESS",
                          refresh="SECRET-REFRESH",generation="nonce",expires=time.time()+900,scope=g.SCOPES,
                          models={"gpt-test":["auto","low"]})
        self.store()
        self.sent=[]
        self.output=completed(dict(summary="청포도 17상자입니다.",report="청포도 17상자입니다.",disposition="pass",
                                   files=[dict(path="집계.md",operation="write",content="# 청포도 17상자")],artifacts=[]))
        self.stop=threading.Event()
        self.addCleanup(g._checked.pop,self.base,None)

    def store(self):
        with g.locked(self.base):
            g.save(self.base,self.session)

    def allow(self):
        g.confirm(self.profile,"nonce",True)

    @contextlib.contextmanager
    def wire(self,address,**kw):
        self.assertEqual(address,"https://api.openai.com/v1/responses")
        self.assertEqual(kw["bearer"],"SECRET-ACCESS")
        self.sent.append(kw["body"])
        yield io.BytesIO(self.output)

    def run_one(self):
        return g.complete(self.profile,g.AUTO,"auto","instructions",{"command":"원문"},workflow.PRIMARY_OUTPUT,self.stop,lambda _:None)

    def test_retired_grant_stays_private_and_out_of_active_gpt_accounts(self):
        self.allow()
        with patch.object(g,"request",self.wire):
            result,_=self.run_one()
        self.assertIn("청포도",result["report"])
        self.assertEqual(len(self.sent),1)
        self.assertNotIn("chatgpt",[p["id"] for p in self.office.snapshot()["profiles"]])
        self.assertNotIn("SECRET-",json.dumps(self.office.snapshot()))
        self.assertTrue(g.inspect(self.profile)["confirmed"])

    def test_locked_without_confirmation_and_on_logout_expiry_or_switch(self):
        with patch.object(g,"request",self.wire):
            with self.assertRaisesRegex(ac.SubscriptionError,"크레딧"):self.run_one()
            for generation,flag in [("old",True),("nonce",1),("nonce","true")]:
                with self.assertRaises(ac.SubscriptionError):g.confirm(self.profile,generation,flag)
            self.allow()
            with patch.object(time,"monotonic",return_value=time.monotonic()+28801):
                with self.assertRaises(ac.SubscriptionError):self.run_one()
            self.session["generation"]="other"
            self.store()
            with self.assertRaises(ac.SubscriptionError):self.run_one()
            self.session.update(generation="nonce",plan="business")
            self.store()
            with self.assertRaises(ac.SubscriptionError):self.allow()
            self.assertFalse(self.sent)
        with patch.object(g,"fetch",return_value={}):g.logout(self.profile)
        self.assertNotIn("access",g.read(self.base))

    def test_limit_or_missing_completion_never_falls_back(self):
        self.allow()
        with patch.object(g,"request",self.wire),patch.object(ac,"subscription_launch") as cli:
            self.output=event(dict(type="response.failed",response={"error":{"code":"rate_limit_exceeded"}}))
            with self.assertRaises(ac.QuotaExhausted):self.run_one()
            self.assertEqual(len(self.sent),1)
            cli.assert_not_called()
            for stream in (b"",event(dict(type="response.output_text.delta",delta="{}")),event(dict(type="response.incomplete"))):
                self.output=stream
                with self.assertRaises(ac.SubscriptionError):self.run_one()
            self.stop.set()
            with self.assertRaises(ac.SubscriptionError):self.run_one()
            self.assertEqual(len(self.sent),4)

    def test_refresh_rotation_is_serialized_and_storage_private(self):
        self.allow()
        self.session["expires"]=0
        self.store()
        with patch.object(g,"fetch",return_value=dict(access_token="new",refresh_token="rotated",expires_in=1200)) as fetch:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(2) as pool:
                self.assertEqual(list(pool.map(lambda _:g.credentials(self.base,inference=True)["access"],range(2))),["new","new"])
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(fetch.call_args.kwargs["form"]["resource"],g.API)
        self.assertEqual(g.read(self.base)["refresh"],"rotated")
        self.assertEqual((self.base/"session.json").stat().st_mode&0o777,0o600)
        self.assertNotIn("rotated",str(self.office.snapshot()))
        (self.base/"session.json").chmod(0o644)
        with self.assertRaises(ac.SubscriptionError):g.credentials(self.base,inference=True)

    def test_login_pkce_loopback_and_wrong_state_and_scope(self):
        from urllib.request import urlopen
        from urllib.error import HTTPError
        with g.locked(self.base):g.save(self.base,{})
        received={}
        def mock_http(address,**kw):
            if address==g.TOKEN:
                received.update(kw["form"])
                return dict(access_token="token",refresh_token="refresh",expires_in=3600,id_token="signed",scope=g.SCOPES)
            self.assertEqual(address,g.API+"/models")
            return {"models":[{"slug":"gpt-test","visibility":"list"},{"slug":"gpt-codex","visibility":"list"},{"slug":"gpt-hidden","visibility":"hide"}]}
        with patch.object(g,"launch") as launch,patch.object(g,"fetch",mock_http),patch.object(g,"verify",return_value={"sub":"verified"}) as verify:
            g.login(self.profile)
            link=launch.call_args.args[0]
            q=dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(link).query))
            self.assertEqual(q["client_id"],"dynamic_agent_client")
            self.assertEqual(q["agent_name_hint"],"BREMEN")
            self.assertFalse(any("logo" in k or "icon" in k for k in q))
            self.assertEqual(q["resource"],g.API)
            self.assertTrue(q["redirect_uri"].startswith("http://127.0.0.1:"))
            self.assertEqual(q["code_challenge_method"],"S256")
            cb=q["redirect_uri"]+"?client_id=issued&code=abc&state="
            with self.assertRaises(HTTPError) as invalid:urlopen(cb+"bad",timeout=3)
            self.assertEqual(invalid.exception.code,400)
            self.assertIn("로그인 요청을 확인할 수 없습니다",invalid.exception.read().decode())
            self.assertEqual(received,{})
            with urlopen(cb+q["state"],timeout=3) as reply:
                self.assertEqual(reply.status,200)
                self.assertEqual(reply.headers.get_content_type(),"text/html")
                self.assertEqual(reply.headers["Cache-Control"],"no-store")
                self.assertEqual(reply.headers["Referrer-Policy"],"no-referrer")
                self.assertIn("default-src 'none'",reply.headers["Content-Security-Policy"])
                page=reply.read().decode()
                self.assertIn("ChatGPT 계정을 연결했습니다",page)
                self.assertIn(g.brand.icon_uri(128),page)
                self.assertNotIn(q["state"],page)
                self.assertNotIn(q["nonce"],page)
                self.assertNotIn("code=abc",page)
            verify.assert_called_once_with("signed","issued",q["nonce"])
            self.assertEqual(g.b64(hashlib.sha256(received["code_verifier"].encode()).digest()),q["code_challenge"])
            self.assertEqual(received["client_id"],"issued")
            self.assertEqual(received["redirect_uri"],q["redirect_uri"])
            self.assertEqual(list(g.read(self.base)["models"]),["gpt-test"])
            self.assertFalse(g.inspect(self.profile).get("confirmed"))
            with self.assertRaises(ac.SubscriptionError):g.update_tokens({},dict(scope="openid email"),True)

    def test_signed_identity_and_nonce_with_real_rsa(self):
        exe="/usr/bin/openssl"
        key=self.root/"test.key"
        subprocess.run([exe,"genrsa","-out",str(key),"2048"],check=True,capture_output=True)
        modulus=subprocess.check_output([exe,"rsa","-in",str(key),"-modulus","-noout"],text=True).strip().split("=")[1]
        jwks={"keys":[dict(kid="test",kty="RSA",n=g.b64(bytes.fromhex(modulus)),e="AQAB")]}
        claims=dict(iss=g.AUTH,sub="user",aud="client",nonce="nonce",exp=int(time.time())+300)
        head=g.b64(b'{"alg":"RS256","kid":"test"}')
        payload=head+"."+g.b64(json.dumps(claims).encode())
        sig=subprocess.check_output([exe,"dgst","-sha256","-sign",str(key)],input=payload.encode())
        token=payload+"."+g.b64(sig)
        with patch.object(g,"fetch",return_value=jwks):
            self.assertEqual(g.verify(token,"client","nonce"),claims)
            for t,c,n in [(token,"wrong","nonce"),(token,"client","wrong"),(payload+".AAAA","client","nonce")]:
                with self.assertRaises(ac.SubscriptionError):g.verify(t,c,n)

    def test_unconfirmed_cursor_and_extra_usage_blocked(self):
        with self.assertRaises(ac.SubscriptionError):ac.require_supported("cursor")
        with self.assertRaises(ac.SubscriptionError):ac.check_claude_allowance(dict(subscription_type="max",rate_limits_available=True,rate_limits=dict(extra_usage=dict(is_enabled=False))))
        for key in ("OPENAI_API_KEY","ANTHROPIC_API_KEY","GEMINI_API_KEY","CURSOR_API_KEY"):
            with patch.dict(os.environ,{key:"unusable"}):self.assertNotIn(key,ac.environment({"kind":"codex"}))


    def test_locked_services_cannot_send_resume_or_start_a_terminal(self):
        with patch("office.desktop.connection",return_value={}):
            bridge=Bridge(self.office)
        for kind in ("gemini","cursor","antigravity"):
            key=kind if kind=="gemini" else self.office.save_profile(None,kind,"preserve "+kind,service=kind)
            if kind=="antigravity":
                self.assertEqual(ac.inspect_profile(self.office.connection_profile(key))["state"],"locked")
                with self.assertRaises(ac.SubscriptionError):bridge.request("profileLogin",dict(account=key))
            else:
                with patch.object(ac,"login_binary",return_value=None):
                    self.assertEqual(ac.inspect_profile(self.office.connection_profile(key))["state"],"missing")
                    with self.assertRaisesRegex(ValueError,"설치"):bridge.request("profileLogin",dict(account=key))
            with self.assertRaises(ac.SubscriptionError):bridge.terminals.create(dict(kind="provider",account=key))
            with self.assertRaises(ac.SubscriptionError):self.office.send_chat("요약",account=key,primary=True,message_id="locked-"+kind)
            with patch.object(ac,"binary") as exe:
                with self.assertRaises(ac.SubscriptionError):ac.subscription_launch(dict(kind=kind))
                exe.assert_not_called()
        saved=self.office.send_chat("이전 업무",primary=True,message_id="old-gemini")
        j=self.office.jobs[saved["job"]]
        j.update(provider="gemini",profileId="gemini",accountExplicit=True)
        for attempt in range(2):
            if attempt:self.office.control(j["id"],"resume")
            self.office.dispatch()
            self.assertEqual((j["status"],j["modelCalls"]),("blocked",0))
            self.assertIn("잠겨",j["error"])
