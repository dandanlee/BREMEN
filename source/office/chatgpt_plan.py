"""Sign in with ChatGPT for a local personal app. No API keys or Codex tokens.

Only the provider can enforce the personal app-credit switch. A fresh, explicit
check of that switch is required for each app session and each registration.
Tokens and sign-in URLs stay outside the web view and office backups.
"""
import base64
import contextlib
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import stat
import subprocess
import tempfile
import threading
import time
import urllib.parse as url
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

from .accounts import SubscriptionError, QuotaExhausted
from . import brand

AUTH = "https://auth.openai.com"
API = "https://api.openai.com/v1"
USAGE = "https://chatgpt.com/settings/usage"
TOKEN = AUTH + "/api/accounts/oauth/token"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
AUTO = "plan-auto"
SIGN_IN = "계정 연결에서 GPT 일반 업무에 ChatGPT 개인 구독을 연결해 주세요."
CHECK = "ChatGPT 사용량에서 앱의 추가 크레딧 사용을 끄고 브레멘의 계정 연결에서 확인해 주세요. 확인 전에는 보내지 않습니다."
FAILED = "ChatGPT 구독 연결을 확인하지 못했습니다. 계정 연결을 확인해 주세요."
DENIED = "ChatGPT 개인 구독 사용 권한을 확인하지 못했습니다. 계정과 동의 항목을 확인해 주세요."
LIMIT = "ChatGPT 구독 또는 앱 한도에 도달했습니다. 사용량을 확인하고 갱신 후 재개해 주세요."
_lock = threading.RLock()
_pending, _errors, _checked = {}, {}, {}


def location(directory, ident):
    # Different stores (including QA and restored copies) never inherit consent.
    name = hashlib.sha256((str(Path(directory).resolve()) + "\0" + ident).encode()).hexdigest()
    return str(Path.home() / "Library/Application Support/BREMEN Plan" / name)


def b64(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def decode(value):
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


def require(ok, msg=DENIED):
    if not ok:
        raise SubscriptionError(msg)


def folder(profile):
    require(profile.get("kind") == "chatgpt" and profile.get("planPath"), SIGN_IN)
    return Path(profile["planPath"])


@contextlib.contextmanager
def locked(base):
    require(os.name=="posix",SIGN_IN)
    import fcntl
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = base.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077)
    fd = os.open(base / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def read(base):
    require(os.name=="posix",SIGN_IN)
    path = base / "session.json"
    if not path.exists():
        return {}
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077)
    return json.loads(path.read_text())


def save(base, record):
    with tempfile.NamedTemporaryFile(mode="w", dir=base, delete=False) as f:
        try:
            json.dump(record, f)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, base / "session.json")
        finally:
            Path(f.name).unlink(missing_ok=True)


@contextlib.contextmanager
def request(address, *, form=None, bearer=None, body=None):
    target = url.urlsplit(address)
    require(target.scheme == "https" and target.netloc in ("api.openai.com", "auth.openai.com"))
    require(not bearer or target.netloc == "api.openai.com")
    headers = {"Accept": "application/json", "User-Agent": brand.USER_AGENT}
    if form is not None:
        body = url.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        headers.update({"Content-Type":"application/json", "Accept":"text/event-stream"})
    if bearer:
        headers["Authorization"] = "Bearer " + bearer
    # Direct TLS. No redirects or inherited proxy/API key/provider settings.
    tls = ssl.create_default_context()
    if Path("/etc/ssl/cert.pem").is_file():
        tls.load_verify_locations(cafile="/etc/ssl/cert.pem")
    conn = http.client.HTTPSConnection(target.netloc, timeout=120 if address.endswith("/responses") else 20,context=tls)
    try:
        conn.request("POST" if body is not None else "GET", target.path, body=body, headers=headers)
        response = conn.getresponse()
        if response.status == 429:
            raise QuotaExhausted("chatgpt", LIMIT)
        require(response.status not in (401,403), DENIED)
        require(response.status == 200, "ChatGPT가 구독 요청을 처리하지 못했습니다 (HTTP %d). 다른 결제 방식으로 전환하지 않았습니다." % response.status)
        yield response
    except ssl.SSLCertVerificationError:
        raise SubscriptionError("OpenAI 서버의 보안 인증서를 확인할 수 없어 연결을 멈췄습니다.") from None
    except (OSError, http.client.HTTPException, UnicodeError, ValueError, TypeError, KeyError) as exc:
        raise SubscriptionError(FAILED+" ("+target.path+" · "+type(exc).__name__+")") from None
    finally:
        conn.close()


def fetch(address, **kwargs):
    with request(address, **kwargs) as response:
        return json.loads(response.read(4_000_001) or b"{}")


def der(tag, value):
    size = len(value)
    length = size.to_bytes(max(1, (size.bit_length()+7)//8), "big")
    return bytes([tag]) + (length if size < 128 else bytes([128+len(length)]) + length) + value


def verify(token, client, nonce):
    # Verify with system OpenSSL and the issuer's RSA signing key only.
    try:
        head, payload, sig = token.split(".")
        header = json.loads(decode(head))
        require(header.get("alg") == "RS256" and header.get("kid") and not header.get("crit"))
        keys = fetch(AUTH + "/.well-known/jwks.json")["keys"]
        matches = [k for k in keys if k.get("kid") == header["kid"] and k.get("kty") == "RSA"
                   and k.get("use","sig") == "sig" and k.get("alg","RS256") == "RS256"]
        require(len(matches) == 1)
        key = matches[0]
        def integer(name):
            raw = decode(key[name]).lstrip(b"\0")
            require(raw and (name != "n" or len(raw) >= 256))
            return der(2,(b"\0" if raw[0] >= 128 else b"")+raw)
        rsa = der(48, integer("n")+integer("e"))
        pub = der(48, bytes.fromhex("300d06092a864886f70d0101010500")+der(3,b"\0"+rsa))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p/"key.pem").write_bytes(b"-----BEGIN PUBLIC KEY-----\n"+base64.encodebytes(pub)+b"-----END PUBLIC KEY-----\n")
            (p/"sig").write_bytes(decode(sig))
            result = subprocess.run(["/usr/bin/openssl","dgst","-sha256","-verify",str(p/"key.pem"),"-signature",str(p/"sig")],
                                    input=(head+"."+payload).encode("ascii"), capture_output=True, timeout=5)
            require(result.returncode == 0)
        claims = json.loads(decode(payload))
        aud = claims.get("aud")
        require(aud == client or isinstance(aud,list) and client in aud and (len(aud)==1 or claims.get("azp")==client))
        require(claims.get("azp",client)==client and claims.get("iss")==AUTH and claims["exp"]>time.time()
                and claims.get("nbf",0)<=time.time()+30 and claims.get("iat",0)<=time.time()+60
                and isinstance(claims["sub"],str) and claims["sub"] and nonce and secrets.compare_digest(claims["nonce"],nonce))
        return claims
    except (ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.SubprocessError):
        raise SubscriptionError(DENIED) from None


def update_tokens(record, result, first=False):
    scopes = result.get("scope", "" if first else record.get("scope",""))
    require({"chatgpt.tokens.use.direct","resource.invoke"}.issubset(scopes.split()),DENIED+" 구독 사용 범위가 누락됐습니다.")
    access = result.get("access_token")
    refresh = result.get("refresh_token") or (None if first else record.get("refresh"))
    require(isinstance(access,str) and access and isinstance(refresh,str) and refresh and
            result.get("token_type","Bearer").lower()=="bearer" and float(result.get("expires_in",0))>0,
            DENIED+" 인증 갱신 정보 또는 유효 시간이 누락됐습니다.")
    record.update(access=access,refresh=refresh,scope=scopes,expires=time.time()+float(result["expires_in"]))


def catalog(token):
    data = fetch(API+"/models",bearer=token)
    available = {}
    for row in data.get("models",[]):
        slug = row.get("slug","")
        if row.get("visibility")!="list" or not re.fullmatch(r"gpt-[a-zA-Z0-9._-]{1,90}",slug) or "codex" in slug.lower():
            continue
        levels = [x.get("effort") if isinstance(x,dict) else x for x in row.get("supported_reasoning_levels",[])]
        available[slug] = ["auto"] + [x for x in ("low","medium","high","xhigh","max") if x in levels]
    require(available, "이 계정에서 일반 업무용 GPT 모델을 확인하지 못했습니다.")
    return available


def exchange(base, pending, params):
    require(hmac.compare_digest(params.get("state",""),pending["state"]) and not params.get("error") and params.get("code"))
    client = params.get("client_id",pending.get("client",""))
    require(client and client!="dynamic_agent_client" and (not pending["client"] or client==pending["client"]))
    with locked(base):
        old = read(base)
        require(old.get("client","")==pending["client"] and old.get("attempt")==pending["state"])
        result = fetch(TOKEN,form=dict(grant_type="authorization_code",client_id=client,code=params["code"],
                                       code_verifier=pending["verifier"],redirect_uri=pending["redirect"],resource=API))
        claims = verify(result.get("id_token",""),client,pending["nonce"])
        require(not old.get("sub") or claims["sub"]==old["sub"])
        auth = claims.get("https://api.openai.com/auth") or {}
        plan = str(auth.get("chatgpt_plan_type","")).lower()
        record = dict(host=old["host"],client=client,sub=claims["sub"],email=claims.get("email",""),
                      plan=plan,id_token=result["id_token"],generation=secrets.token_hex(16))
        update_tokens(record,result,True)
        save(base,record)
        _checked.pop(base,None)
        record["models"] = catalog(record["access"])
        save(base,record)


def launch(address):
    result = subprocess.run(["/usr/bin/open",address],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
    require(result.returncode == 0, "기본 브라우저를 열지 못했습니다.")


def login_page(status):
    # Only fixed text and local artwork. Never reflect a query, provider error or account.
    heading, detail = {
        "connected": ("ChatGPT 계정을 연결했습니다", "이 창을 닫고 브레멘으로 돌아가세요. ‘계정 연결’에서 추가 크레딧 차단 여부를 확인한 뒤 업무를 시작할 수 있습니다."),
        "failed": ("계정을 연결하지 못했습니다", "이 창을 닫고 브레멘의 ‘계정 연결’에서 연결 상태를 확인한 뒤 다시 시도해 주세요."),
        "invalid": ("로그인 요청을 확인할 수 없습니다", "이 창을 닫고 브레멘에서 열었던 로그인 창으로 돌아가세요. 시간이 지났다면 ‘계정 연결’에서 다시 시작해 주세요."),
    }[status]
    favicon = image = ""
    try:
        icon = brand.icon_uri(128)
        favicon = f'<link rel="icon" type="image/png" href="{icon}">'
        image = f'<img alt="" width="64" height="64" src="{icon}">'
    except OSError:
        pass
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{heading} · {brand.NAME}</title>{favicon}
<style>
body{{margin:0;background:#f6f8fb;color:#1e2b3c;font:17px/1.65 -apple-system,BlinkMacSystemFont,sans-serif}}
main{{max-width:29rem;margin:clamp(2rem,16vh,10rem) auto;padding:0 1.5rem;word-break:keep-all;overflow-wrap:anywhere}}
header{{display:flex;align-items:center;gap:10px;font-weight:700;letter-spacing:.1em}}
h1{{font-size:clamp(1.45rem,5vw,2rem);line-height:1.4;margin:1.5rem 0 .7rem}}
p{{margin:0;color:#4d647b}}
@media(prefers-color-scheme:dark){{body{{background:#182333;color:#fbfcfe}}p{{color:#d7e0ea}}}}
</style></head><body><main><header>{image}{brand.NAME}</header>
<h1>{heading}</h1><p>{detail}</p></main></body></html>""".encode()


def login(profile):
    base = folder(profile)
    with _lock, locked(base):
        require(base not in _pending,"로그인 창에서 계정 연결을 마치거나 잠시 후 다시 시도해 주세요.")
        record = read(base)
        record.setdefault("host","urn:uuid:"+str(uuid.uuid4()))
        pending = dict(state=secrets.token_urlsafe(32),nonce=secrets.token_urlsafe(32),
                       verifier=secrets.token_urlsafe(64),client=record.get("client",""))
        record["attempt"] = pending["state"]
        save(base,record)
        _checked.pop(base,None)
        _errors.pop(base,None)
        done = threading.Event()

        class Callback(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def show(self,status):
                page=login_page(status)
                self.send_response(400 if status=="invalid" else 200)
                self.send_header("Content-Type","text/html; charset=utf-8")
                self.send_header("Content-Length",str(len(page)))
                self.send_header("Cache-Control","no-store")
                self.send_header("Referrer-Policy","no-referrer")
                self.send_header("X-Content-Type-Options","nosniff")
                self.send_header("Content-Security-Policy",
                    "default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(page)
            def do_GET(self):
                try:
                    uri = url.urlsplit(self.path)
                    values = url.parse_qs(uri.query,keep_blank_values=True,max_num_fields=20)
                    ok = self.headers.get("Host")==host and uri.path=="/auth/callback" and not uri.netloc
                    ok = ok and all(len(v)==1 for v in values.values()) and values.get("state")==[pending["state"]]
                except ValueError:
                    ok=False
                if not ok:
                    return self.show("invalid")
                done.set()
                try:
                    exchange(base,pending,{k:v[0] for k,v in values.items()})
                    status="connected"
                except Exception as exc:
                    _errors[base]=str(exc) if isinstance(exc,SubscriptionError) else DENIED
                    status="failed"
                self.show(status)

        class Local(HTTPServer):
            def get_request(self):
                conn,peer=super().get_request()
                conn.settimeout(4)
                return conn,peer
            def handle_error(self,*args):
                pass

        server=Local(("127.0.0.1",0),Callback)
        server.timeout=0.5
        host="127.0.0.1:%d"%server.server_port
        pending["redirect"]="http://"+host+"/auth/callback"
        fields=dict(response_type="code",client_id=pending["client"] or "dynamic_agent_client",
                    ext_agent_host_id=record["host"],redirect_uri=pending["redirect"],scope=SCOPES,resource=API,
                    state=pending["state"],nonce=pending["nonce"],code_challenge_method="S256",
                    code_challenge=b64(hashlib.sha256(pending["verifier"].encode()).digest()))
        if not pending["client"]:
            fields["agent_name_hint"]=brand.NAME
        _pending[base]=done
        def listen():
            try:
                end=time.monotonic()+300
                while not done.is_set() and time.monotonic()<end:
                    server.handle_request()
                if not done.is_set():
                    _errors[base]="로그인 시간이 만료됐습니다. 다시 연결해 주세요."
            finally:
                server.server_close()
                _pending.pop(base,None)
        threading.Thread(target=listen,daemon=True).start()
        try:
            launch(AUTH+"/api/accounts/authorize?"+url.urlencode(fields))
        except Exception:
            done.set()
            raise


def logout(profile):
    base=folder(profile)
    with locked(base):
        _checked.pop(base,None)
        _errors.pop(base,None)
        if base in _pending:
            _pending[base].set()
        record=read(base)
        save(base,{k:record[k] for k in ("host","client","sub") if k in record})
        if record.get("refresh"):
            for attempt in range(2):
                try:
                    fetch(AUTH+"/api/accounts/oauth/revoke",form=dict(token=record["refresh"],token_type_hint="refresh_token",client_id=record["client"]))
                    return
                except SubscriptionError:
                    if not attempt:
                        time.sleep(.4)
            raise SubscriptionError("이 기기에서 연결을 끊었습니다. 원격 해제는 확인하지 못했습니다. ChatGPT 설정에서도 연결을 해제해 주세요.")


def personal(record):
    return record.get("plan","") in ("","go","plus","pro","prolite","promax")


def confirmed(base, record):
    generation,deadline=_checked.get(base,(None,0))
    return bool(generation and generation==record.get("generation") and time.monotonic()<deadline and personal(record))


def confirm(profile, generation, disabled):
    base=folder(profile)
    with locked(base):
        _checked.pop(base,None)
        if disabled is False:
            return
        record=read(base)
        require(disabled is True and record.get("access") and record.get("generation")==generation and personal(record),CHECK)
        _checked[base]=(generation,time.monotonic()+8*3600)


def credentials(base, *, inference):
    with locked(base):
        record=read(base)
        require(record.get("access"),SIGN_IN)
        if inference:
            require(confirmed(base,record),CHECK)
        if record["expires"]<time.time()+90:
            try:
                reply=fetch(TOKEN,form=dict(grant_type="refresh_token",client_id=record["client"],refresh_token=record["refresh"],resource=API))
                update_tokens(record,reply)
                save(base,record)
            except Exception:
                _checked.pop(base,None)
                raise SubscriptionError(SIGN_IN) from None
        return record


def inspect(profile,refresh=False):
    base=folder(profile)
    view=dict(state="signed-out",windows=[],checked=int(time.time()),quotaState="unsupported",models={},billingNote=SIGN_IN)
    try:
        if base in _pending:
            return dict(view,state="connecting",billingNote="기본 브라우저에서 ChatGPT 로그인을 마쳐 주세요.")
        record=read(base)
        if record.get("access"):
            view.update(state="ready",email=record.get("email",""),generation=record["generation"],plan=record.get("plan",""),
                        confirmed=confirmed(base,record),models=record.get("models",{}))
            view["billingNote"]=("개인 구독 · 앱 크레딧 끔을 사용자가 확인했습니다. 설정이 바뀌면 즉시 잠가 주세요."
                                 if view["confirmed"] else CHECK if personal(record) else "개인 구독만 지원합니다. 조직 크레딧 사용 가능성이 있어 실행을 잠갔습니다.")
            if refresh:
                current=credentials(base,inference=False)
                models=catalog(current["access"])
                with locked(base):
                    latest=read(base)
                    if latest.get("generation")==current["generation"]:
                        latest["models"]=models
                        save(base,latest)
                        view["models"]=models
        if base in _errors:
            view["billingNote"]=_errors[base]
    except Exception as exc:
        view["billingNote"]=str(exc) if isinstance(exc,SubscriptionError) else FAILED
    return view


def events(response, stop):
    lines=[]
    size=0
    while True:
        require(not stop.is_set(),"요청을 중단했습니다.")
        line=response.readline(16_000_001)
        if not line:
            break
        size+=len(line)
        require(size<=32_000_000, "GPT 응답이 너무 큽니다.")
        line=line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            lines.append(line[5:].lstrip(b" "))
        elif not line and lines:
            raw=b"\n".join(lines)
            lines=[]
            if raw==b"[DONE]":
                break
            yield json.loads(raw)


def complete(profile, model, effort, instructions, data, schema, stop, started, progress=None):
    base=folder(profile)
    try:
        record=credentials(base,inference=True)
        models=record.get("models") or catalog(record["access"])
        actual=next(iter(models)) if model==AUTO else model
        require(actual in models and effort in models[actual],"계정 연결에서 GPT 모델 목록을 새로 확인하고 모델과 추론 강도를 선택해 주세요.")
        prompt=json.dumps(data,ensure_ascii=False,separators=(",",":"))
        payload=dict(model=actual,store=False,stream=True,instructions=instructions,
                     input=[dict(role="user",content=prompt)],
                     text=dict(format=dict(type="json_schema",name="bremen_result",strict=True,schema=schema)))
        if effort!="auto":
            payload["reasoning"]={"effort":effort}
        body=json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode()
        require(not stop.is_set() and confirmed(base,record),CHECK)
        started(dict(provider="chatgpt",model=actual,effort=effort,prompt=prompt,instructions=instructions,
                     schema=schema,store=False,stream=True,creditControl="personal-app-setting-user-checked",
                     bodySHA256=hashlib.sha256(body).hexdigest()))
        require(not stop.is_set() and confirmed(base,record),CHECK)
        with request(API+"/responses",bearer=record["access"],body=body) as stream:
            partial=""
            for event in events(stream,stop):
                typ=event.get("type")
                if typ=="response.output_text.delta":
                    partial=(partial+event.get("delta",""))[-650:]
                    if progress:
                        progress("GPT가 답변을 작성하고 있습니다.",partial)
                if typ in ("error","response.failed","response.incomplete"):
                    code=str((event.get("response",{}).get("error") or {}).get("code") or event.get("code",""))
                    if "limit" in code or "quota" in code or "credit" in code:
                        raise QuotaExhausted("chatgpt",LIMIT)
                    raise SubscriptionError("GPT가 요청을 마치지 못했습니다. 부분 답변은 완료로 저장하지 않았습니다.")
                if typ!="response.completed":
                    continue
                result=event["response"]
                require(result.get("status")=="completed" and not result.get("error") and not stop.is_set(),FAILED)
                parts=[p for item in result.get("output",[]) if item.get("type")=="message" and item.get("role")=="assistant"
                       for p in item.get("content",[])]
                require(parts and all(p.get("type")=="output_text" for p in parts),"GPT가 사용할 수 있는 최종 답변을 반환하지 않았습니다.")
                return json.loads("".join(p["text"] for p in parts)),result.get("usage") or {}
        raise SubscriptionError("GPT의 완료 신호를 받지 못했습니다. 중복 사용을 막기 위해 자동으로 재전송하지 않습니다.")
    except SubscriptionError:
        raise
    except (OSError,ValueError,TypeError,KeyError,AttributeError,StopIteration):
        raise SubscriptionError(FAILED) from None
