"""Google's signed-in agy CLI. Never infer a personal plan from a login or a model name."""
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import accounts as ac

UNKNOWN = "개인 Google AI 구독과 Gemini 잔여량을 확인할 수 없어 업무가 잠겨 있습니다."
NO_MODEL = "이 계정에서 사용할 Gemini 모델을 확인할 수 없습니다."
PLAN = re.compile(r"(?:Google AI )?(Plus|Pro|Ultra)(?: \(\d+x\))?", re.I)
MODEL = re.compile(r"gemini-[a-z0-9][a-z0-9.-]*")
# Old offices store tier aliases. Never redirect a specifically pinned model.
ALIASES = {"gemini-auto": "", "flash-lite": "flash", "flash": "flash", "pro": "pro"}


def identity(email):
    return hashlib.sha256(email.strip().casefold().encode()).hexdigest()


def settings(web=False):
    # Also pin the no-credit default for this process. Never edit the standalone settings.
    deny=["command","unsandboxed","read_file","write_file","mcp","execute_url"]
    if not web:deny.append("read_url")
    return dict(useG1Credits=False,modelProvider="",allowNonWorkspaceAccess=False,
                toolPermission="request-review" if web else "strict",
                permissions=dict(deny=[name+"(*)" for name in deny],allow=["read_url(*)"] if web else []))


def check_source(env):
    # A Cloud project may bill per token independently of the personal overage switch.
    root=Path(env.get("HOME") or Path.home())/".gemini"
    path=root/"antigravity-cli/settings.json"
    local=json.loads(path.read_text(encoding="utf8")) if path.is_file() else {}
    if not isinstance(local,dict) or local.get("useG1Credits",False) is not False:
        raise ac.SubscriptionError("Google의 추가 AI 크레딧 사용이 꺼져 있는지 확인할 수 없어 업무가 잠겨 있습니다.")
    hooks=root/"config/hooks.json"
    if (any(local.get(k) for k in ("modelProvider","gcp","apiKey","customModelsConfig"))
            or (local.get("auth") or {}).get("type","oauth-personal")!="oauth-personal"
            or (hooks.is_file() and json.loads(hooks.read_text(encoding="utf8")))):
        raise ac.SubscriptionError("Google Cloud, API 키 또는 별도 실행 설정이 있어 구독 전용 사용을 확인할 수 없습니다.")


def status(exe,env):
    # The official usage JSON reports buckets, not a subscription tier. Ask the CLI to
    # emit its documented statusLine fields in an empty session. Never type into it.
    with tempfile.TemporaryDirectory(prefix="bremen-google-") as folder:
        root=Path(folder).resolve()
        cwd=root/"empty"
        cwd.mkdir()
        target=root/"account.json"
        helper=[sys.executable,"-I","-B",str(Path(__file__).with_name("google_status.py")),str(target)]
        command=subprocess.list2cmdline(helper) if os.name=="nt" else shlex.join(helper)
        config=dict(settings(),trustedWorkspaces=[str(cwd)],statusLine=dict(type="command",enabled=True,command=command))
        args=[exe,"--settings",json.dumps(config)]
        if os.name=="nt":
            flags=subprocess.STARTUPINFO()
            flags.dwFlags|=subprocess.STARTF_USESHOWWINDOW
            flags.wShowWindow=subprocess.SW_HIDE
            process=subprocess.Popen(args,cwd=cwd,env=env,creationflags=subprocess.CREATE_NEW_CONSOLE,startupinfo=flags)
            close=process.kill
        else:
            from .terminals import Terminal
            terminal=Terminal(args,dict(env,TERM="xterm-256color"),cwd,{})
            process=terminal.process
            close=terminal.close
        try:
            deadline=time.monotonic()+12
            while time.monotonic()<deadline:
                if target.is_file():
                    return json.loads(target.read_text(encoding="utf8"))
                if process.poll() is not None:break
                time.sleep(.05)
        finally:
            close()
            process.wait(timeout=3)
    raise ac.SubscriptionError(UNKNOWN)


def resolve(model,ids):
    if model in ALIASES and ids:
        family=ALIASES[model]
        return next((m for m in ids if family and family in m.split("-")),ids[0])
    if model not in ids:raise ac.SubscriptionError(NO_MODEL)
    return model


def quota(data):
    rows=[]
    for group in data.get("groups",[]):
        buckets=group.get("buckets",[])
        if not (str(group.get("name","")).casefold().startswith("gemini") or
                any(str(b.get("id","")).startswith("gemini-") for b in buckets)):
            continue
        if not buckets:raise ac.SubscriptionError(UNKNOWN)
        for b in buckets:
            fraction=b.get("remaining_fraction")
            if b.get("disabled") or type(fraction) not in (int,float) or not 0<=fraction<=1:
                raise ac.SubscriptionError(UNKNOWN)
            key=str(b.get("id",""))
            if not key.startswith("gemini-"):raise ac.SubscriptionError(UNKNOWN)
            window=str(b.get("window","")).lower()
            minutes=10080 if window=="weekly" or key.endswith("-weekly") else (
                300 if window in ("five_hour","five_hourly","5h","rolling","five_hours") or key.endswith(("-5h","-five-hour")) else 0)
            rows.append(dict(bucket=key,label="Gemini",minutes=minutes,period=ac.quota_period(minutes) if minutes else "사용 한도",
                             remaining=fraction*100,resets=ac.reset_time(b.get("reset_time"))))
    if not rows:raise ac.SubscriptionError(UNKNOWN)
    return rows


def verify(exe,env,cwd,report,view):
    command=report.get("command") or {}
    if (report.get("status","SUCCESS")!="SUCCESS" or command.get("name","usage")!="usage"
            or report.get("error") or report.get("isAuthenticated") is False):
        raise ac.SubscriptionError(UNKNOWN)
    data=command.get("data",report)
    view["windows"]=quota(data)
    view["quotaState"]="reported"
    if any(w["remaining"]<=0 for w in view["windows"]):
        raise ac.QuotaExhausted("gemini","Gemini 구독 한도에 도달했습니다. 갱신 후 다시 시도해 주세요.")
    # Only use a CLI that supports the session-only settings override and usage subcommand.
    help_result=ac.query_status(exe,["--help"],env,cwd)
    help_text=help_result.stdout+help_result.stderr
    if help_result.returncode or any(x not in help_text for x in ("--settings","--input-format","--disable-slash-commands")):
        raise ac.SubscriptionError(UNKNOWN)
    verified=status(exe,env)
    plan=verified.get("plan_tier")
    ac.display_email(view,verified.get("email"))
    if not isinstance(plan,str) or not PLAN.fullmatch(plan) or not view.get("email"):
        raise ac.SubscriptionError(UNKNOWN)
    view["plan"]=plan
    listed=ac.query_status(exe,["models"],env,cwd)
    ids=[]
    for line in listed.stdout.splitlines():
        parts=[word.strip("*•()[],:|") for word in line.split()]
        matches=[word for word in parts if MODEL.fullmatch(word)]
        if len(matches)==1 and not any(k in matches[0] for k in ("orchestrator","byok","auto")):
            ids.append(matches[0])
    if listed.returncode or not ids:raise ac.SubscriptionError(NO_MODEL)
    view.update(models=list(dict.fromkeys(ids)),executionReady=True)


def launch(exe,env,cwd,profile,model,on_limits,web=False):
    if not model or not profile.get("googleIdentity") or profile.get("isolated") or profile.get("directory"):
        raise ac.SubscriptionError(UNKNOWN)
    # Re-read on every request, including peer turns, retries and tool continuations.
    check_source(env)
    result=ac.query_status(exe,["usage","--json"],env,cwd)
    if result.returncode:raise ac.SubscriptionError(UNKNOWN)
    view={}
    try:
        verify(exe,env,cwd,json.loads(result.stdout),view)
    finally:
        if on_limits and view.get("windows"):on_limits(profile,view["windows"])
    check_source(env)
    if identity(view["email"])!=profile["googleIdentity"]:
        raise ac.SubscriptionError("Google 계정이 바뀌었거나 확인되지 않았습니다. 계정 상태를 새로고침하고 새 업무로 보내 주세요.")
    model=resolve(model,view["models"])
    return [exe,"--settings",json.dumps(settings(web),separators=(",",":")),"--model",model,
            "--disable-slash-commands","--input-format","stream-json","--output-format","stream-json"]
