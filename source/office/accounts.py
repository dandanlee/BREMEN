"""Local CLI profiles and provider-reported subscription windows."""
import json
import datetime as dt
import math
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path

from .workflow import TIERS
from . import local_model
from .brand import client_info


LABELS = {"codex":"GPT", "chatgpt":"이전 GPT 연결", "claude":"Claude Code", "gemini":"Gemini", "ollama":"Ollama"}
# Existing profiles labelled GPT still own their Codex sign-in. Never repurpose credentials.
SERVICES = {"chatgpt":("GPT 일반 업무","chatgpt"),"codex":("GPT","codex"), "gpt":("GPT","codex"), "claude":("Claude","claude"),
            "gemini":("Gemini","gemini"), "cursor":("Cursor","cursor"),
            "antigravity":("Antigravity","antigravity"), "ollama":("로컬 모델","ollama")}
LOGIN_ONLY = {"cursor":("cursor-agent","agent"), "antigravity":("agy",)}
# Permission to sign in does not authorize metered model calls.
SINGLE_LOGIN = {"gemini","cursor"}
LOCKED = {"cursor","antigravity"}
WORK_FAMILIES = ("codex","claude","gemini")
CURSOR_NOTE = "Cursor는 추가 크레딧을 차단할 수 없어 업무가 잠겨 있습니다."
LOCK_NOTE = "구독에 포함된 사용량만 쓸 수 있는지 확인될 때까지 잠겨 있습니다. 다른 계정으로 자동 전환하지 않습니다."
TASK_EFFORTS = {"ideas":"xhigh", "development":"medium", "web":"low", "codeReview":"high", "document":"medium"}
TASK_ACCOUNT_SLOTS = {"ideas":("primary","codex","claude"), "web":("primary",), "development":("primary","codex"),
                      "codeReview":("codex","claude"), "document":("primary","codex","claude")}
EFFORT_TIERS = {"low":"light", "medium":"standard", "high":"advanced", "xhigh":"advanced"}


def task_efforts(values):
    if (not isinstance(values, dict) or values.keys() - TASK_EFFORTS.keys() or
            any(not isinstance(v, str) or v not in EFFORT_TIERS for v in values.values())):
        raise ValueError("업무별 추론 강도를 다시 선택해 주세요.")
    return {**TASK_EFFORTS, **values}


def task_model(profile, models, tier, requested, pinned=False, options=None):
    levels = ["low","medium","high","xhigh","max"]
    if options is None:
        options = catalog(profile)
    if profile.get("kind")=="gemini" and profile.get("availableModels"):
        from .google_plan import resolve
        try:return resolve(models[tier],profile["availableModels"]),"auto"
        except SubscriptionError:return models[tier],"auto"  # An obsolete pin must fail before transmission.
    candidates = [models[tier]] if pinned else list(dict.fromkeys([models[tier], *models.values()]))
    # Uncustomized GPT chat follows the connected account's listed models.
    # Explicit task and tier selections still take precedence.
    if not pinned and profile.get("kind")=="codex" and models==MODELS["codex"] and tier=="light":
        candidates=list(dict.fromkeys([*options,*candidates]))
    # Prefer the assigned model on ties. A fixed staff model can only vary its effort.
    preferences = sorted(levels, key=lambda v:(abs(levels.index(v)-levels.index(requested)), -levels.index(v)))
    for effort in preferences:
        for candidate in candidates:
            if effort in options.get(candidate, ()):
                return candidate, effort
    return models[tier], "auto"


# Old identifiers remain meaningful when opening saved assignments and usage records.
LEGACY_SUBSCRIPTIONS = {"api":"codex", "claude-api":"claude", "gemini-api":"gemini"}
MODELS = {"chatgpt":dict.fromkeys(TIERS,"plan-auto"),"codex": {t:v[0] for t,v in TIERS.items()}, "claude":dict(light="haiku",standard="sonnet",advanced="opus"),
          "gemini":dict(light="flash-lite",standard="flash",advanced="pro"), "ollama":dict.fromkeys(TIERS,"gemma4")}
HOME_KEYS = {"codex":"CODEX_HOME", "claude":"CLAUDE_CONFIG_DIR"}
SUBSCRIPTION_ENV_KEYS = (
    "GROK_BUILD_API_KEY", "GROK_API_KEY", "CURSOR_API_ENDPOINT", "AGY_ADC_AUTH", "GEMINI_HOME",
    "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_PROJECT_ID", "GOOGLE_CLOUD_QUOTA_PROJECT", "CLOUDSDK_CORE_PROJECT",
    "CURSOR_API_KEY", "CURSOR_AUTH_TOKEN", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "OPENAI_ADMIN_KEY",
    "ANTHROPIC_API_KEY_HELPER", "ANTHROPIC_BEDROCK_BASE_URL", "ANTHROPIC_VERTEX_BASE_URL",
    "CLAUDE_CODE_USE_ANTHROPIC_AWS", "CLAUDE_CODE_USE_ANTHROPIC_VERTEX", "CLAUDE_CODE_USE_MANTLE",
    "GOOGLE_GENAI_USE_ENTERPRISE", "GEMINI_API_KEY_AUTH_MECHANISM",
    "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_BASE_URL", "OPENAI_API_BASE",
    "CODEX_THREAD_ID", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
    "ANTHROPIC_CUSTOM_HEADERS", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_USE_AGENT_PLATFORM",
    "CLAUDE_CODE_SIMPLE", "CLAUDECODE", "GEMINI_API_KEY", "GOOGLE_API_KEY",
    "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_GCA", "GOOGLE_APPLICATION_CREDENTIALS",
    "CODE_ASSIST_ENDPOINT", "GOOGLE_GEMINI_BASE_URL",
)
CODEX_SUBSCRIPTION_ARGS = ["-c", 'forced_login_method="chatgpt"', "-c", 'model_provider="openai"',
                           "-c", 'chatgpt_base_url="https://chatgpt.com/backend-api/"']
CLAUDE_SUBSCRIPTION_ARGS = ["--setting-sources", "", "--settings", '{"forceLoginMethod":"claudeai","fastMode":false}']
UNVERIFIED = "구독 포함 사용량과 추가 크레딧 설정을 확인할 수 없어 실행을 멈췄습니다."


class SubscriptionError(RuntimeError):
    pass


def eligible(kind, health):
    if kind in LOCKED:return False
    if kind!="gemini":return True
    return (health.get("executionReady") is True and health.get("state")=="ready"
            and bool(health.get("models")) and bool(health.get("email")) and bool(health.get("windows"))
            and all(w.get("remaining",0)>0 for w in health["windows"]) and not health.get("billingNote"))


def require_enabled(kind, health=None):
    if kind=="cursor":raise SubscriptionError(CURSOR_NOTE)
    if not eligible(kind,health or {}):
        raise SubscriptionError(SERVICES[kind][0]+" · "+LOCK_NOTE)


class QuotaExhausted(SubscriptionError):
    """An included subscription window, distinct from billing or network errors."""
    def __init__(self, kind, message, profile_id=None):
        super().__init__(message)
        self.kind, self.profile_id = kind, profile_id


def require_supported(profile):
    kind = profile.get("kind") if isinstance(profile,dict) else profile
    if kind not in LABELS:
        raise SubscriptionError("공식 CLI에 연결한 계정이나 이 기기의 모델을 선택해 주세요.")
    return kind


def builtins():
    return {k:dict(id=k,label=v,kind=k,isolated=False,models=dict(MODELS[k])) for k,v in LABELS.items()}


@lru_cache(maxsize=24)
def cached_models(path, modified):
    found = {}
    try:
        for m in json.loads(Path(path).read_bytes()).get("models",[]):
            levels = [x["effort"] for x in m.get("supported_reasoning_levels",[]) if isinstance(x.get("effort"),str)]
            if m.get("visibility","list")=="list" and levels and m.get("slug"):
                found[m["slug"]]=levels
    except (OSError,ValueError,TypeError,KeyError):
        pass
    return found


def catalog(profile):
    kind=require_supported(profile)
    normal=["low","medium","high","xhigh","max"]
    if kind=="codex":
        root=profile.get("directory") or os.getenv("CODEX_HOME") or Path.home()/".codex"
        path=Path(root)/"models_cache.json"
        if not path.is_file() and profile.get("directory"):
            path=Path(os.getenv("CODEX_HOME") or Path.home()/".codex")/"models_cache.json"
        found=dict(cached_models(str(path),path.stat().st_mtime_ns)) if path.is_file() else {}
        options=found or {m:list(normal) for m in MODELS[kind].values()}
    elif kind=="chatgpt":
        models=profile.get("planModels",{})
        options={"plan-auto":next(iter(models.values()),["auto"]), **models}
    elif kind=="ollama":
        options={m:["auto"] for m in profile.get("availableModels", [])}
    elif kind=="claude":
        options={"haiku":["auto"],"sonnet":["auto","low","medium","high","max"],"opus":["auto"]+normal}
        for name in ("claude-sonnet-5-5","claude-opus-5-5"):
            options[name]=["auto"]+normal
        options["claude-haiku-5-5"]=["auto"]
    elif kind=="gemini":
        options={m:["auto"] for m in profile.get("availableModels",[])}
        if options:return options
    # Existing manually configured IDs remain usable after upgrading.
    for m in profile.get("models",{}).values():
        options.setdefault(m,["auto"])
    return options


def validate_task_preferences(profile, values):
    if not isinstance(values, dict) or values.keys() - TASK_EFFORTS.keys():
        raise ValueError("업무별 모델 설정을 확인해 주세요.")
    options = catalog(profile)
    selected = {}
    for work, row in values.items():
        if not isinstance(row, dict):
            raise ValueError("업무별 모델과 추론 강도를 함께 선택해 주세요.")
        model, effort = row.get("model"), row.get("effort")
        if not isinstance(model, str) or effort not in options.get(model, ()):
            raise ValueError("해당 계정의 모델과 지원되는 추론 강도를 선택해 주세요.")
        selected[work] = dict(model=model, effort=effort)
    return selected


def display_preferences(profile, settings, options):
    result = {}
    for work, requested in settings.items():
        model, effort = task_model(profile, profile["models"], EFFORT_TIERS[requested], requested, options=options)
        result[work] = dict(model=model, effort=effort)
    return {**result, **profile.get("taskPreferences", {})}


def effort_map(profile, models, values=None):
    choices=catalog(profile)
    output={}
    for tier, model in models.items():
        if model not in choices:
            raise ValueError("선택한 공급자의 모델 목록을 다시 확인해 주세요.")
        supported=choices[model]
        preferred=TIERS[tier][1]
        effort=values.get(tier) if values is not None else preferred if preferred in supported else supported[0]
        if effort not in supported:
            raise ValueError(f"{model}에서 지원하는 추론 노력을 선택해 주세요.")
        output[tier]=effort
    return output


def binary(kind):
    if os.name=="nt":
        from .windows import native_binary
        return native_binary(kind)
    if kind in LOGIN_ONLY:
        for name in LOGIN_ONLY[kind]:
            paths = [Path.home()/".local/bin"/name, Path("/opt/homebrew/bin")/name, Path("/usr/local/bin")/name]
            found = shutil.which(name) or next((str(p) for p in paths if p.is_file() and os.access(p, os.X_OK)), None)
            if found:
                return found
        return None
    if kind not in HOME_KEYS:
        return None
    candidates = [Path.home()/".local/bin"/kind, Path("/opt/homebrew/bin")/kind, Path("/usr/local/bin")/kind]
    if kind == "codex":
        candidates.extend(Path("/Applications")/app/"Contents/Resources/codex" for app in ("Codex.app","ChatGPT.app"))
    return shutil.which(kind) or next((str(p) for p in candidates if p.is_file() and os.access(p, os.X_OK)), None)


def environment(profile):
    env = dict(os.environ)
    # Keep billing paths explicit. Subscription profiles use the vendor CLI's own login.
    for key in list(env):
        upper=key.upper()
        if upper in SUBSCRIPTION_ENV_KEYS or upper.startswith(("AGY_", "ANTIGRAVITY_", "GOOGLE_", "GEMINI_", "CLOUDSDK_", "CURSOR_", "GROK_", "XAI_")):
            env.pop(key,None)
    if profile.get("directory") and profile["kind"] in HOME_KEYS:
        env[HOME_KEYS[profile["kind"]]] = str(profile["directory"])
    if profile["kind"]=="claude":
        env.update(CLAUDE_CODE_DISABLE_FAST_MODE="1", DISABLE_EXTRA_USAGE_COMMAND="1")
    return env


def windows(reply):
    buckets = reply.get("rateLimitsByLimitId") or {}
    base = reply.get("rateLimits") or {}
    items = [(base.get("limitId") or "codex",base)] if base else []
    items.extend(buckets.items())
    result, seen = [], set()
    for key, bucket in items:
        for name in ("primary", "secondary"):
            window = (bucket or {}).get(name) or {}
            mins, used = window.get("windowDurationMins"), window.get("usedPercent")
            if type(mins) is not int or mins<=0 or type(used) not in (int,float) or not 0 <= used <= 100 or (key,mins) in seen:
                continue
            seen.add((key,mins))
            result.append(dict(bucket=key,label=bucket.get("limitName") or key,minutes=mins,remaining=100-used,
                               resets=reset_time(window.get("resetsAt"))))
    return result


def reset_time(value):
    if isinstance(value,(int,float)) and math.isfinite(value) and value>0:
        return int(value)
    if isinstance(value,str):
        try:
            stamp=dt.datetime.fromisoformat(value.replace("Z","+00:00"))
            if stamp.tzinfo:
                return int(stamp.timestamp())
        except (ValueError,OverflowError,OSError):
            pass
    return None


def claude_windows(limits):
    result=[]
    for key,window in limits.items():
        if key=="five_hour":
            minutes,label=300,"Claude"
        elif key=="seven_day" or key.startswith("seven_day_"):
            minutes,label=10080,key.removeprefix("seven_day").strip("_").replace("_"," ").title() or "Claude"
        else:
            continue
        used=window.get("utilization") if isinstance(window,dict) else None
        if type(used) in (int,float) and 0<=used<=100:
            result.append(dict(bucket=key,label=label,minutes=minutes,remaining=100-used,
                               resets=reset_time(window.get("resets_at"))))
    return result


def quota_period(minutes):
    if minutes==10080:return "주간"
    if minutes%1440==0:return f"{minutes//1440}일"
    if minutes%60==0:return f"{minutes//60}시간"
    return f"{minutes}분"


def display_email(view, value):
    # Only a display address from the authenticated CLI belongs in the transient UI.
    if (view is not None and isinstance(value,str) and len(value)<=254
            and re.fullmatch(r"[^@\s<>]+@[^@\s<>]+",value) and value.isprintable()):
        view["email"]=value


def codex_limits(exe, env, cwd=None, *, identity=None):
    proc = subprocess.Popen([exe,*CODEX_SUBSCRIPTION_ARGS,"app-server","--listen","stdio://"], env=env,cwd=cwd,stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
    incoming = queue.Queue()
    def read():
        for line in proc.stdout:
            try:
                incoming.put(json.loads(line))
            except ValueError:
                continue
        incoming.put(None)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()

    def rpc(method, params, ident):
        proc.stdin.write(json.dumps(dict(id=ident,method=method,params=params))+"\n")
        proc.stdin.flush()
        end = time.monotonic()+10
        while time.monotonic()<end:
            obj = incoming.get(timeout=max(.01,end-time.monotonic()))
            if obj is None:
                break
            if obj.get("id") == ident:
                if "error" in obj:
                    raise ValueError("구독 한도를 조회하지 못했습니다.")
                return obj.get("result", {})
        raise ValueError("구독 한도 조회 시간이 초과되었습니다.")
    try:
        rpc("initialize", {"clientInfo":client_info("orchestrator_office"),
                           "capabilities":{}}, 1)
        proc.stdin.write('{"method":"initialized"}\n')
        proc.stdin.flush()
        limits=rpc("account/rateLimits/read", {}, 2)
        if identity is not None:
            # This optional label must not block the independent subscription checks.
            try:
                user=rpc("account/read",{"refreshToken":False},3).get("account") or {}
                if user.get("type")=="chatgpt":
                    display_email(identity,user.get("email"))
            except (OSError,ValueError,TypeError,AttributeError,queue.Empty):
                pass
        return limits
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        reader.join(timeout=1)
        proc.stdin.close()
        proc.stdout.close()


def check_codex_allowance(report, model=None):
    top=report.get("rateLimits") or {}
    by_id=report.get("rateLimitsByLimitId") or {}
    base=by_id.get("codex") or top
    buckets=[base]
    # A wallet can be shared across model buckets. A conflicting positive or
    # malformed credit report must never be masked by a different bucket.
    for item in [top,*by_id.values()]:
        wallet=item.get("credits")
        if wallet is None:continue
        if not isinstance(wallet,dict) or wallet.get("hasCredits") is not False or wallet.get("unlimited") is not False:
            raise SubscriptionError("이 계정의 추가 크레딧 사용을 배제할 수 없어 구독 전용 실행을 멈췄습니다.")
        balance=wallet.get("balance")
        if balance is not None and not re.fullmatch(r"0+(?:[.]0+)?",str(balance)):
            raise SubscriptionError(UNVERIFIED)
    if top and top!=base and top.get("limitId","codex") in (None,"codex",model):
        buckets.append(top)
    if model:
        buckets.extend(b for key,b in by_id.items() if b!=base and (key==model or b.get("normalModelSlug")==model))
    plan = base.get("planType") or ""
    if plan not in ("plus","pro","prolite","promax","go","team","business","self_serve_business_prolite","edu","edu_plus","edu_pro"):
        raise SubscriptionError("포함 사용량이 있는 ChatGPT 구독 플랜을 확인할 수 없습니다.")
    for bucket in buckets:
        quota = windows({"rateLimits":bucket})
        if not quota:
            raise SubscriptionError(UNVERIFIED)
        if bucket.get("rateLimitReachedType") or bucket.get("spendControlReached") or any(w["remaining"]<=0 for w in quota):
            raise QuotaExhausted("codex","ChatGPT 구독 한도에 도달했습니다. 한도가 갱신되면 업무를 재개해 주세요.")
        # Another tab, another worker or this turn itself can cross the limit
        # after this read. A positive wallet cannot be fenced per CLI request.
        credits = bucket.get("credits") if bucket.get("credits") is not None else base.get("credits")
        if credits is None:raise SubscriptionError(UNVERIFIED)


def claude_allowance(exe, env, cwd):
    # get_usage is a local CLI control request. Supply no user prompt or model turn.
    checks = ({"type":"control_request","request_id":name,"request":{"subtype":name}}
              for name in ("initialize","get_usage"))
    result = subprocess.run([exe,*CLAUDE_SUBSCRIPTION_ARGS,"-p","--input-format","stream-json",
                             "--output-format","stream-json","--verbose","--tools","","--strict-mcp-config",
                             "--no-session-persistence"],input="".join(json.dumps(v)+"\n" for v in checks),
                            capture_output=True,text=True,timeout=18,env=env,cwd=cwd)
    for line in result.stdout.splitlines():
        event = json.loads(line)
        reply = event.get("response") or {}
        if event.get("type")=="control_response" and reply.get("request_id")=="get_usage" and reply.get("subtype")=="success" and not result.returncode:
            return reply.get("response") or {}
    raise SubscriptionError(UNVERIFIED)


def check_claude_allowance(usage, model=None):
    limits = usage.get("rate_limits") or {}
    extra = limits.get("extra_usage") or {}
    if str(usage.get("subscription_type")).lower() not in ("pro","max","team","enterprise") or usage.get("rate_limits_available") is not True or type(extra.get("is_enabled")) is not bool:
        raise SubscriptionError(UNVERIFIED)
    if extra["is_enabled"]:
        raise SubscriptionError("Claude의 사용량 크레딧이 켜져 있습니다. Claude 사용량 설정에서 끈 뒤 업무를 재개해 주세요.")
    reported=claude_windows(limits)
    if not reported:
        raise SubscriptionError(UNVERIFIED)
    for window in reported:
        key=window["bucket"]
        if window["remaining"]<=0 and (key in ("five_hour","seven_day") or model and key.removeprefix("seven_day_") in model.lower()):
            raise QuotaExhausted("claude","Claude "+quota_period(window["minutes"])+" 구독 한도에 도달했습니다.")


def login_state(kind, exe, env, cwd=None, *, identity=None):
    args = [exe,"login","status"] if kind=="codex" else [exe,*CLAUDE_SUBSCRIPTION_ARGS,"auth","status","--json"]
    result = subprocess.run(args,env=env,cwd=cwd,capture_output=True,text=True,timeout=12)
    if kind=="codex":
        lines = [line.strip().lower() for line in (result.stdout+"\n"+result.stderr).splitlines()]
        if not result.returncode and any(line.startswith("logged in using chatgpt") for line in lines):
            return "ready"
        if not result.returncode and any(line.startswith("logged in") for line in lines):
            return "other-login"
        return "signed-out" if any("not logged in" in line for line in lines) else "unavailable"
    auth = json.loads(result.stdout or "{}")
    if auth.get("loggedIn") is False:
        return "signed-out"
    if result.returncode or auth.get("loggedIn") is not True:
        return "unavailable"
    if auth.get("authMethod") not in ("claude.ai","oauth") or auth.get("apiProvider")!="firstParty":
        return "other-login"
    display_email(identity,auth.get("email"))
    return "ready"


def claude_version(exe, env, cwd):
    try:
        result = subprocess.run([exe, "--version"], env=env, cwd=cwd, capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return ()
    match = re.match(r"(\d+)\.(\d+)\.(\d+)\b", result.stdout.strip())
    return tuple(map(int, match.groups())) if result.returncode == 0 and match else ()


def opus_cli(exe, env, cwd):
    """Opus 5.5 needs Claude Code 2.1.280, including for a signed-in CLI."""
    minimum = (2, 1, 280)
    if exe and claude_version(exe, env, cwd) >= minimum:
        return exe
    root = Path.home() / "Library/Application Support/Claude/claude-code"
    candidates = []
    for bundle in root.glob("*/*/claude.app"):
        version = bundle.parent.parent.name
        if re.fullmatch(r"\d+\.\d+\.\d+", version):
            numbers = tuple(map(int, version.split(".")))
            if numbers >= minimum:
                candidates.append((numbers, bundle))
    requirement = 'anchor apple generic and identifier "com.anthropic.claude-code" and certificate leaf[subject.OU] = "Q6L2SF6YDW"'
    for _, bundle in sorted(candidates, reverse=True):
        candidate = bundle / "Contents/MacOS/claude"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            signed = subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "-R="+requirement, str(bundle)],
                                    capture_output=True, timeout=12)
            if signed.returncode == 0 and claude_version(str(candidate), env, cwd) >= minimum:
                return str(candidate)
    raise SubscriptionError("Opus 5.5는 Claude Code 2.1.280 이상이 필요합니다. CLI 또는 Claude 데스크톱을 업데이트한 뒤 이 업무를 재개해 주세요.")


def subscription_launch(profile, model=None, on_limits=None, *, web=False):
    """Resolve only a verified vendor subscription. Called for every model invocation."""
    kind = profile["kind"]
    if kind!="gemini":require_enabled(kind)
    exe = login_binary(kind) if kind=="gemini" else binary(kind)
    env = environment(profile)
    try:
        with tempfile.TemporaryDirectory(prefix="office-account-") as work:
            if kind == "claude" and model == "claude-opus-5-5":
                exe = opus_cli(exe, env, work)
            if not exe:
                raise SubscriptionError("선택한 구독 계정의 공식 CLI를 설치해 주세요.")
            if kind in ("codex","claude") and login_state(kind,exe,env,work)!="ready":
                raise SubscriptionError(f"{LABELS[kind]}에서 구독 계정으로 로그인해 주세요.")
            if kind=="codex":
                report=codex_limits(exe,env,work)
                if on_limits:on_limits(profile,windows(report))
                check_codex_allowance(report,model)
                return [exe,*CODEX_SUBSCRIPTION_ARGS],env
            if kind=="claude":
                usage=claude_allowance(exe,env,work)
                if on_limits:on_limits(profile,claude_windows(usage.get("rate_limits") or {}))
                check_claude_allowance(usage,model)
                return [exe,*CLAUDE_SUBSCRIPTION_ARGS],env
            if kind=="gemini":
                from . import google_plan
                return google_plan.launch(exe,env,work,profile,model,on_limits,web),env
    except QuotaExhausted as exc:
        exc.profile_id=profile.get("id")
        raise
    except (OSError,ValueError,TypeError,AttributeError,queue.Empty,subprocess.SubprocessError) as exc:
        raise SubscriptionError(UNVERIFIED) from exc
    raise SubscriptionError("등록된 구독 계정을 선택해 주세요.")


def login_binary(kind):
    if kind not in SINGLE_LOGIN:
        return binary(kind)
    names=("agy",) if kind=="gemini" else ("cursor-agent","agent")
    for name in names:
        if os.name=="nt":
            from .windows import native_binary
            path=native_binary(name)
        else:
            base=Path.home()/"Library/Application Support/BREMEN Tools"
            paths=[Path.home()/".local/bin"/name,Path("/opt/homebrew/bin")/name,Path("/usr/local/bin")/name,
                   base/name,base/"cursor"/name]
            direct=shutil.which(name)
            if direct and name!="agent" and Path(direct).is_absolute():paths.insert(0,Path(direct))
            path=next((str(f) for f in paths if f.is_file() and os.access(f,os.X_OK)
                       and (name!="agent" or "cursor" in str(f.resolve()).lower())),None)
        if path:return path
    return None


def query_status(exe,args,env,cwd):
    return subprocess.run([exe,*args],cwd=cwd,env=env,stdin=subprocess.DEVNULL,
                          capture_output=True,text=True,encoding="utf8",errors="replace",timeout=15)


def inspect_login(profile):
    kind=profile["kind"]
    exe=login_binary(kind)
    view=dict(state="missing",checked=int(time.time()),windows=[])
    view["executionReady"]=False
    if kind=="cursor":view["billingNote"]=CURSOR_NOTE
    if kind=="gemini" and profile.get("isolated"):
        return dict(view,state="unavailable",billingNote="기본 Gemini에서 Google 계정을 연결해 주세요.")
    if not exe:return view
    flags=["usage","--json"] if kind=="gemini" else ["status","--format","json"]
    try:
        with tempfile.TemporaryDirectory(prefix="bremen-login-") as work:
            env=environment(profile)
            if kind=="gemini":
                from . import google_plan
                google_plan.check_source(env)
            result=query_status(exe,flags,env,work)
            if re.search(r"please sign in|not (?:logged in|authenticated)|unauthenticated",result.stderr+" "+result.stdout,re.I):
                return dict(view,state="signed-out")
            report=json.loads(result.stdout)
            if result.returncode or not isinstance(report,dict) or not report or report.get("error"):
                return dict(view,state="unavailable")
            if kind=="cursor":
                if report.get("isAuthenticated") is not True:
                    return dict(view,state="signed-out" if report.get("isAuthenticated") is False else "check-login")
                for field in ("email","userEmail","accountEmail"):
                    display_email(view,report.get(field))
                    if view.get("email"):break
            else:
                try:
                    google_plan.verify(exe,env,work,report,view)
                except SubscriptionError as exc:
                    view["billingNote"]=str(exc)
                except (OSError,ValueError,TypeError,AttributeError,subprocess.SubprocessError):
                    view["billingNote"]=google_plan.UNKNOWN
            view["state"]="ready"
    except SubscriptionError as exc:
        view.update(state="unavailable",billingNote=str(exc))
    except (OSError,ValueError,TypeError,AttributeError,subprocess.SubprocessError):
        view["state"]="unavailable"
    return view


def inspect_profile(profile):
    if profile["kind"] in SINGLE_LOGIN:
        return inspect_login(profile)
    if profile["kind"] in LOCKED:
        return dict(state="locked",checked=int(time.time()),windows=[],billingNote=LOCK_NOTE)
    if profile["kind"]=="chatgpt":
        from . import chatgpt_plan
        return chatgpt_plan.inspect(profile)
    kind = require_supported(profile)
    snapshot = dict(state="missing",windows=[],checked=int(time.time()),quotaState="unsupported")
    if kind == "ollama":
        try:
            found = local_model.models()
            snapshot.update(state="ready" if found else "no-model", models=found)
        except (OSError, ValueError, TypeError, KeyError):
            snapshot["state"] = "offline"
        return snapshot
    exe, env = binary(kind), environment(profile)
    if not exe:
        return snapshot
    try:
        if kind in ("codex","claude"):
            with tempfile.TemporaryDirectory(prefix="office-account-") as work:
                snapshot["state"] = login_state(kind,exe,env,work,identity=snapshot)
                if snapshot["state"]!="ready":
                    return snapshot
                snapshot.update(state="ready",quotaState="unavailable")
                if kind=="codex":
                    report=codex_limits(exe,env,work,identity=snapshot)
                    snapshot["windows"]=windows(report)
                    base=(report.get("rateLimitsByLimitId") or {}).get("codex") or report.get("rateLimits") or {}
                    snapshot["plan"]=base.get("planType")
                    check_codex_allowance(report)
                else:
                    usage=claude_allowance(exe,env,work)
                    limits=usage.get("rate_limits") or {}
                    snapshot["windows"]=claude_windows(limits)
                    snapshot["plan"]=usage.get("subscription_type")
                    check_claude_allowance(usage)
    except SubscriptionError as exc:
        snapshot["billingNote"]=str(exc)
    except (OSError, ValueError, TypeError, AttributeError, queue.Empty, subprocess.SubprocessError):
        if snapshot["state"]=="missing":
            snapshot["state"] = "unavailable"
        else:
            snapshot["billingNote"]=UNVERIFIED
    if snapshot["windows"]:
        snapshot["quotaState"]="reported"
    primary=300 if kind=="claude" else 10080
    snapshot["windows"].sort(key=lambda w:(w["minutes"]!=primary,w["bucket"] not in ("codex","five_hour","seven_day"),w["minutes"],w["label"]))
    for window in snapshot["windows"]:
        window["period"]=quota_period(window["minutes"])
    return snapshot
