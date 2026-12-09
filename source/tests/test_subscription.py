import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from office import accounts, workflow as wf
from office.engine import Office
from office.provider import ModelProvider, AgentError
from historical_office import code_call
from test_office import approve, wait_for


def codex_report(percent=12, credits=False, **changes):
    bucket=dict(planType="prolite",primary=dict(windowDurationMins=300,usedPercent=percent),
                credits=dict(hasCredits=credits,unlimited=False))
    return {"rateLimits":{**bucket,**changes}}


class SubscriptionTests(unittest.TestCase):
    def test_opus_selects_compatible_signed_desktop_cli_when_path_cli_is_old(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(Path,"home",return_value=Path(directory)):
            root = Path(directory)/"Library/Application Support/Claude/claude-code"
            cli = root/"2.1.330/build/claude.app/Contents/MacOS/claude"
            cli.parent.mkdir(parents=True)
            cli.touch(mode=0o700)
            with patch.object(accounts,"claude_version",side_effect=lambda exe,*_: (2,1,330) if exe==str(cli) else (2,1,246)), \
                 patch.object(subprocess,"run",return_value=subprocess.CompletedProcess([],0)) as signature:
                self.assertEqual(accounts.opus_cli("old",{},directory),str(cli))
                self.assertIn("Q6L2SF6YDW"," ".join(signature.call_args.args[0]))
                signature.return_value.returncode=1
                with self.assertRaises(accounts.SubscriptionError):
                    accounts.opus_cli("old",{},directory)
            with patch.object(accounts,"claude_version",return_value=(2,1,280)), patch.object(subprocess,"run") as signature:
                self.assertEqual(accounts.opus_cli("current",{},directory),"current")
                signature.assert_not_called()

    def test_claude_cli_refusal_retains_reported_cache_and_generated_tokens(self):
        payload={"is_error":True,"result":"You've hit your session limit",
                 "usage":{"input_tokens":12,"cache_read_input_tokens":30,"cache_creation_input_tokens":7,"output_tokens":20}}
        with tempfile.TemporaryDirectory() as directory:
            cli=Path(directory)/"claude"
            cli.write_text("#!/bin/sh\ncat >/dev/null\ncat <<'JSON'\n"+json.dumps(payload)+"\nJSON\nexit 1\n")
            cli.chmod(0o700)
            with patch.object(accounts,"subscription_launch",return_value=([str(cli)],dict(os.environ))):
                with self.assertRaises(accounts.QuotaExhausted) as error:
                    ModelProvider().call({"kind":"claude","id":"work"},"sonnet","medium","",{},wf.REVIEW,threading.Event())
        self.assertEqual(error.exception.profile_id,"work")
        self.assertEqual(error.exception.tokens,{"input":49,"output":20,"cached":30,"cacheWrite":7})

    def test_plan_windows_keep_resets_and_primary_period_after_exhaustion(self):
        five={"utilization":100,"resets_at":"2026-11-29T20:00:00+09:00"}
        weekly={"utilization":27,"resets_at":1796200000}
        usage=dict(subscription_type="pro",rate_limits_available=True,rate_limits=dict(
            five_hour=five,seven_day=weekly,seven_day_opus=None,extra_usage={"is_enabled":False}))
        with patch.object(accounts,"binary",return_value="mock"),patch.object(accounts,"login_state",return_value="ready"):
            with patch.object(accounts,"claude_allowance",return_value=usage):
                claude=accounts.inspect_profile({"kind":"claude"})
                self.assertEqual(claude["plan"],"pro")
                self.assertEqual(claude["quotaState"],"reported")
                self.assertEqual([(w["period"],w["remaining"]) for w in claude["windows"]],[("5시간",0),("주간",73)])
                self.assertEqual(claude["windows"][0]["resets"],1795950000)
            report=codex_report(35,secondary=dict(windowDurationMins=10080,usedPercent=12,resetsAt=1796200000))
            with patch.object(accounts,"codex_limits",return_value=report):
                gpt=accounts.inspect_profile({"kind":"codex"})
                self.assertEqual(gpt["plan"],"prolite")
                self.assertEqual([(w["period"],w["remaining"]) for w in gpt["windows"]],[("주간",88),("5시간",65)])
        with self.assertRaises(accounts.QuotaExhausted):accounts.check_claude_allowance(usage)
        with self.assertRaises(accounts.SubscriptionError) as err:
            accounts.check_claude_allowance({**usage,"rate_limits":{**usage["rate_limits"],"extra_usage":{"is_enabled":True}}})
        self.assertNotIsInstance(err.exception,accounts.QuotaExhausted)

    def test_codex_uses_included_quota_and_fails_closed_before_model_calls(self):
        provider=ModelProvider()
        profile={"kind":"codex"}
        stop=threading.Event()
        login=subprocess.CompletedProcess([],0,"","Logged in using ChatGPT")
        with tempfile.TemporaryDirectory() as directory:
            executable=Path(directory)/"test-codex"
            received=Path(directory)/"called"
            response=json.dumps({"type":"item.completed","item":{"type":"agent_message","text":json.dumps(approve())}})
            executable.write_text("#!/bin/sh\ncat >/dev/null\n[ -z \"$OPENAI_API_KEY\" ] || exit 9\n"
                                  "printf '%s\\n' \"$@\" > \"$OFFICE_TEST_CALL\"\ncat <<'JSON'\n"
                                  +response+'\n{"type":"turn.completed","usage":{"input_tokens":7}}\nJSON\n')
            executable.chmod(0o700)
            with patch.dict(os.environ,OPENAI_API_KEY="synthetic-only",OFFICE_TEST_CALL=str(received)), \
                 patch.object(accounts,"binary",return_value=str(executable)), \
                 patch.object(subprocess,"run",return_value=login) as auth, \
                 patch.object(accounts,"codex_limits",return_value=codex_report()) as limits, \
                 patch("urllib.request.urlopen",side_effect=AssertionError("unexpected HTTP model route")):
                result,used=code_call(profile,provider.call,profile,"model","low","test",{},wf.REVIEW,stop)
                self.assertEqual((result,used["input"]),(approve(),7))
                self.assertIn('forced_login_method="chatgpt"',received.read_text())
                self.assertIn('model_provider="openai"',received.read_text())
                received.unlink()
                limited_model=codex_report()
                limited_model["rateLimitsByLimitId"]={"special":{**codex_report(100)["rateLimits"],"normalModelSlug":"model"}}
                for report in (codex_report(100),codex_report(credits=True),codex_report(credits=None),
                               codex_report(planType="self_serve_business_usage_based"),{},limited_model):
                    with self.subTest(report=report):
                        limits.return_value=report
                        with self.assertRaises(accounts.SubscriptionError):
                            code_call(profile,provider.call,profile,"model","low","test",{},wf.REVIEW,stop)
                        self.assertFalse(received.exists())
                auth.return_value=subprocess.CompletedProcess([],0,"Logged in using an API key","")
                limits.return_value=codex_report()
                with self.assertRaises(accounts.SubscriptionError):
                    provider.research(profile,"model","low","verify product pricing","",stop)
                self.assertFalse(received.exists())

    def test_claude_verifies_the_subscription_and_live_overage_control(self):
        login={"loggedIn":True,"authMethod":"claude.ai","apiProvider":"firstParty"}
        included={"subscription_type":"max","rate_limits_available":True,
                  "rate_limits":{"five_hour":{"utilization":31},"extra_usage":{"is_enabled":False}}}
        with patch.object(accounts,"binary",return_value="test-claude"), \
             patch.object(subprocess,"run",return_value=subprocess.CompletedProcess([],0,json.dumps(login),"")) as status, \
             patch.object(accounts,"claude_allowance",return_value=included) as probe:
            command,env=accounts.subscription_launch({"kind":"claude"})
            self.assertIn("--settings",command)
            self.assertEqual(env["CLAUDE_CODE_DISABLE_FAST_MODE"],"1")
            for changes in ({"extra_usage":{"is_enabled":True}},{"extra_usage":None},{"seven_day":{"utilization":100}}):
                probe.return_value={**included,"rate_limits":{**included["rate_limits"],**changes}}
                with self.assertRaises(accounts.SubscriptionError):accounts.subscription_launch({"kind":"claude"})
            probe.reset_mock()
            status.return_value=subprocess.CompletedProcess([],0,json.dumps({**login,"authMethod":"api_key"}),"")
            with self.assertRaises(accounts.SubscriptionError):accounts.subscription_launch({"kind":"claude"})
            probe.assert_not_called()
            self.assertEqual(accounts.inspect_profile({"kind":"claude"})["state"],"other-login")
            probe.assert_not_called()

    def test_contradictory_or_unknown_billing_cannot_authorize_a_turn(self):
        report=codex_report(credits=True)
        report["rateLimitsByLimitId"]={"codex":codex_report()["rateLimits"]}
        with self.assertRaises(accounts.SubscriptionError):accounts.check_codex_allowance(report)
        conflicting=codex_report()
        conflicting["rateLimits"]["credits"]["balance"]="2.00"
        with self.assertRaises(accounts.SubscriptionError):accounts.check_codex_allowance(conflicting)
        with self.assertRaises(accounts.SubscriptionError):
            accounts.check_claude_allowance(dict(subscription_type="api",rate_limits_available=True,
                rate_limits=dict(five_hour=dict(utilization=3),extra_usage=dict(is_enabled=False))))

    def test_old_api_jobs_do_not_charge_after_upgrade(self):
        with tempfile.TemporaryDirectory() as directory:
            office=Office(directory,start=False)
            job=office.submit("이전 업무",search_mode="off",account="claude")
            pending=office.jobs[job]
            pending.update(provider="claude-api",profileId="paid-work")
            office.save(pending)
            legacy={"id":"paid-work","kind":"claude-api","models":dict.fromkeys(wf.TIERS,"legacy-model"),
                    "label":"이전 업무 계정","isolated":False,"keychainSlot":"archived-slot"}
            office.profiles[legacy["id"]]=legacy
            archive=office.jobs[office.submit("완료된 기록",search_mode="off",account="claude")]
            archive.update(provider="claude-api",profileId=legacy["id"],status="done",result="이전 결과")
            office.save(archive)
            office.save(meta="profiles")
            office.close()
            old=dict(provider=legacy["id"],limit=2,models=legacy["models"],allowMeteredApi=True)
            from contextlib import closing
            with closing(sqlite3.connect(Path(directory)/"office.sqlite3")) as db, db:
                db.execute("insert or replace into meta values (?,?)",("settings",json.dumps(old)))
            office=Office(directory,start=False)
            try:
                self.assertNotIn("allowMeteredApi",office.settings)
                self.assertEqual(office.settings["provider"],"claude")
                self.assertEqual(office.settings["models"],accounts.MODELS["claude"])
                self.assertEqual(office.meta("profiles",{})[legacy["id"]],legacy)
                self.assertNotIn(legacy["id"],[p["id"] for p in office.snapshot()["profiles"]])
                with patch.object(office.provider,"call",side_effect=AssertionError("unexpected charge")) as call:
                    office.dispatch()
                    call.assert_not_called()
                self.assertEqual(office.detail(job)["status"],"blocked")
                self.assertEqual(office.jobs[archive["id"]]["result"],"이전 결과")
                followup=office.jobs[office.submit("이어서 정리",parent=archive["id"],search_mode="off")]
                self.assertEqual(followup["profileId"],"claude")
                with self.assertRaises(ValueError):office.configure(old)
                with self.assertRaises(ValueError):office.submit("요청",account="paid-work")
            finally:office.close()

    def test_rejected_subscription_stage_resumes_only_after_fresh_check(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch("office.codex_runtime.Workers.lease",side_effect=accounts.SubscriptionError("구독 한도 도달")) as gate:
            office=Office(directory)
            try:
                job=office.send_chat("파이썬 코드 작성해줘",message_id="quota-check",primary=True,scope="code",search_mode="off")["job"]
                wait_for(lambda:office.detail(job)["status"]=="blocked")
                self.assertEqual(office.detail(job)["stages"][0]["state"],"waiting")
                office.control(job,"resume")
                wait_for(lambda:office.detail(job)["status"]=="blocked" and gate.call_count==2)
            finally:office.close()
