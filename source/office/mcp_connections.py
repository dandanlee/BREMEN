"""BREMEN-owned MCP registrations, task-scoped grants and tool execution."""
import contextlib
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import urlsplit
import uuid

from .connectors import keychain
from .mcp_transport import Client, MCPError, json_bytes

FAMILIES={"codex","chatgpt","claude","gemini"}


def configuration(raw):
    kind=raw.get("type")
    if kind=="http":
        url=str(raw.get("url","")).strip()
        parts=urlsplit(url)
        host=parts.hostname or ""
        try:loopback=ipaddress.ip_address(host).is_loopback
        except ValueError:loopback=host=="localhost"
        if (not host or parts.username is not None or parts.password is not None or parts.fragment or len(url)>3000
                or any(ord(c)<=32 for c in url) or (parts.scheme!="https" and not (loopback and parts.scheme=="http"))):
            raise MCPError("HTTPS 서버 주소 또는 이 기기의 HTTP 주소를 입력해 주세요.")
        if any(key.lower() in ("token","access_token","key","api_key","apikey") for key in
               (pair.split("=",1)[0] for pair in parts.query.split("&"))):
            raise MCPError("인증 값은 토큰 또는 헤더 입력란에 넣어 주세요.")
        return dict(type=kind,url=url)
    if kind!="stdio":raise MCPError("MCP 연결 방식을 선택해 주세요.")
    command=str(raw.get("command","")).strip()
    args=raw.get("args",[])
    if not command or len(command)>1024 or "\x00" in command or not isinstance(args,list) or len(args)>80 or any(
            not isinstance(a,str) or "\x00" in a or len(a)>4096 for a in args):
        raise MCPError("실행 파일과 인수 목록을 확인해 주세요.")
    return dict(type=kind,command=os.path.expanduser(command),args=args)


def credentials(raw,spec):
    token=raw.get("token","")
    if not isinstance(token,str) or len(token)>24000 or any(ord(c)<32 for c in token):
        raise MCPError("MCP 액세스 토큰을 확인해 주세요.")
    result={"token":token} if token and spec["type"]=="http" else {}
    key="headers" if spec["type"]=="http" else "env"
    values=raw.get(key,{})
    if not isinstance(values,dict) or len(values)>32:raise MCPError("헤더·환경 변수의 이름과 값을 확인해 주세요.")
    for k,v in values.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,99}",k) or not isinstance(v,str) or len(v)>24000 or any(ord(c)<32 for c in v):
            raise MCPError("헤더·환경 변수의 이름과 값을 확인해 주세요.")
        if key=="headers" and (k.lower() in ("host","connection","content-length","content-type","accept","transfer-encoding","origin",
                    "mcp-protocol-version","mcp-session-id","proxy-authorization") or k.lower()=="authorization" and token):
            raise MCPError("이 헤더는 MCP 전송기가 관리합니다.")
    if values:result[key]=dict(values)
    if len(json_bytes(result))>100000:raise MCPError("인증 설정이 너무 큽니다.")
    return result


class Registry:
    def __init__(self,office):
        self.office=office
        self.path=office.directory/"mcp-servers.json"
        self.rows=json.loads(self.path.read_text()) if self.path.exists() else {}
        self.previews={}
        self.secrets={}
        self.pending={}
        self.in_flight=set()

    def uncertain(self,job):
        # Other stages can finish while an approved tool is still replying.
        # On restart the in-memory set is empty and unfinished sends need review.
        return unconfirmed(job, self.in_flight)

    def _write(self,rows):
        with tempfile.NamedTemporaryFile(dir=self.path.parent,mode="wb",delete=False) as f:
            temp=Path(f.name)
            try:
                f.write(json_bytes(rows));f.flush();os.fsync(f.fileno())
                os.replace(temp,self.path)
            finally:
                temp.unlink(missing_ok=True)
        self.rows=rows
        for pending in self.pending.values():
            current=rows.get(pending["server"])
            if not current or not current["enabled"] or current["version"]!=pending["version"]:
                pending["allow"]=False
                pending["ready"].set()
        self.office.rev+=1

    def public(self,full=False):
        with self.office.lock:
            result=[]
            for r in self.rows.values():
                item={k:r[k] for k in ("id","name","version","models","enabled","allowed")}
                item["readable"]=any(r["tools"][name]["readOnly"] for name in r["allowed"])
                if full:
                    item.update(config=r["config"],hasSecret=r["hasSecret"],remember=bool(r.get("slot")),
                                tools=[{"name":t["name"],"description":t["description"],"readOnly":t["readOnly"]} for t in r["tools"].values()])
                result.append(item)
            return result

    def _secret(self,row):
        if not row.get("hasSecret"):return {}
        if row.get("slot"):return json.loads(keychain("get",row["slot"]))
        if row["id"] not in self.secrets:raise MCPError("이 연결의 세션 인증 값을 다시 입력해 주세요.")
        return self.secrets[row["id"]]

    def probe(self,p):
        config=configuration(p)
        with self.office.lock:
            old=self.rows.get(p.get("id"))
            if p.get("id") and (not old or old["version"]!=p.get("version")):raise MCPError("연결 설정을 다시 열어 주세요.")
            same=old and old["config"]==config
            secret=self._secret(old) if same and p.get("reuseSecret") else credentials(p,config)
        with Client(config,secret,threading.Event()) as client:
            tools=client.tools()
        token=uuid.uuid4().hex
        with self.office.lock:
            self.previews={k:v for k,v in self.previews.items() if v["expires"]>time.monotonic()}
            self.previews[token]=dict(id=p.get("id"),version=p.get("version"),config=config,secret=secret,tools=tools,
                                      expires=time.monotonic()+900)
        return dict(token=token,tools=[{k:t[k] for k in ("name","description","readOnly")} for t in tools.values()])

    def save(self,p):
        name=str(p.get("name","")).strip()
        models=p.get("models");allowed=p.get("allowed")
        if not 1<=len(name)<=80 or not isinstance(models,list) or not models or not set(models)<=FAMILIES:
            raise MCPError("연결 이름과 사용할 모델을 선택해 주세요.")
        with self.office.lock:
            preview=self.previews.get(p.get("token"))
            if not preview or preview["expires"]<time.monotonic():raise MCPError("도구 목록을 다시 불러와 주세요.")
            if not isinstance(allowed,list) or not set(allowed)<=preview["tools"].keys():
                raise MCPError("조회한 도구 중 사용할 항목을 선택해 주세요.")
            key=preview["id"] or uuid.uuid4().hex
            old=self.rows.get(key)
            if preview["id"] and (not old or old["version"]!=preview["version"]):raise MCPError("연결 설정이 변경되었습니다. 다시 열어 주세요.")
            secret=preview["secret"]
            slot=uuid.uuid4().hex if secret and p.get("remember") else None
            if slot:keychain("set",slot,json.dumps(secret,ensure_ascii=False))
            row=dict(id=key,name=name,version=uuid.uuid4().hex,models=sorted(set(models)),allowed=sorted(set(allowed)),
                     config=preview["config"],tools=preview["tools"],enabled=p.get("enabled",True) is True,slot=slot,hasSecret=bool(secret))
            try:self._write({**self.rows,key:row})
            except BaseException:
                if slot:keychain("delete",slot)
                raise
            self.previews.pop(p["token"],None)
            self.secrets.pop(key,None)
            if secret and not slot:self.secrets[key]=secret
            if old and old.get("slot"):keychain("delete",old["slot"])
            return key

    def manage(self,p):
        with self.office.lock:
            row=self.rows.get(p.get("id"))
            if not row or row["version"]!=p.get("version"):raise MCPError("최신 연결 설정을 다시 확인해 주세요.")
            rows=dict(self.rows)
            if p.get("remove") is True:
                rows.pop(row["id"])
            else:
                rows[row["id"]]={**row,"enabled":p.get("enabled") is True,"version":uuid.uuid4().hex}
            self._write(rows)
            if row["id"] not in rows:
                self.secrets.pop(row["id"],None)
                if row.get("slot"):keychain("delete",row["slot"])
        return True

    def grants(self,selected,private,local):
        if selected is not None and (not isinstance(selected,(list,tuple)) or any(k not in self.rows or not self.rows[k]["enabled"] for k in selected)):
            raise MCPError("이번 업무에서 사용할 MCP 연결을 다시 선택해 주세요.")
        if local and selected:raise MCPError("이 기기에서만 처리하는 작업에는 외부 도구를 사용할 수 없습니다.")
        if local or private and selected is None:return {}
        return {k:r["version"] for k,r in self.rows.items() if r["enabled"] and r["allowed"] and (selected is None or k in selected)}

    def decide(self,ident,allow):
        with self.office.lock:
            item=self.pending.get(ident)
            if not item or item["ready"].is_set():raise MCPError("이미 처리됐거나 끝난 요청입니다.")
            job = self.office.jobs.get(item["view"]["job"])
            if job and ident in job.get("toolApprovalPending", []):
                job["userActions"] += 1
                job["toolApprovalPending"].remove(ident)
                self.office.save(job)
            item["allow"]=allow is True
            item["ready"].set()
            self.office.rev+=1
        return True

    def approvals(self):
        return [p["view"] for p in self.pending.values() if not p["ready"].is_set()]

    def authorize(self,job,row,name,args,stop):
        ident=uuid.uuid4().hex
        req=dict(ready=threading.Event(),allow=False,server=row["id"],version=row["version"],
                 view=dict(id=ident,job=job["id"],number=job["number"],server=row["name"],tool=name,arguments=args))
        if job.get("terminal"):req["view"]["terminal"]=True
        with self.office.lock:
            if stop.is_set() or self.rows.get(row["id"],{}).get("version")!=row["version"]:return False
            if "timeline" in job:
                job.setdefault("toolApprovalPending", []).append(ident)
                self.office.save(job)
            self.pending[ident]=req
            self.office.rev+=1
        try:
            while not stop.is_set() and not self.office.halt.is_set():
                if req["ready"].wait(.15):return req["allow"]
            return False
        finally:
            with self.office.lock:
                self.pending.pop(ident,None)
                if ident in job.get("toolApprovalPending", []):
                    job["toolApprovalPending"].remove(ident)
                    self.office.save(job)
                self.office.rev+=1


def unconfirmed(job, in_flight=()):
    return [r for key,r in job.get("mcpEffects",{}).items()
            if r.get("status")=="sent" and not r.get("acknowledged") and (job["id"],key) not in in_flight]


UNCERTAIN = "외부 작업의 실행 결과를 받지 못했습니다. 중복 실행을 막기 위해 멈췄습니다. 외부 서비스에서 확인한 결과를 적고 재개해 주세요."


class CombinedStop:
    def __init__(self,*events):
        self.events=events

    def is_set(self):
        return any(e.is_set() for e in self.events)


class Tools:
    def __init__(self,registry,job,provider,stage,stop,progress):
        self.registry,self.job,self.stage,self.stop,self.progress=registry,job,stage,stop,progress
        self.provider=provider
        self.entries={};self.specs=[];self.stack=contextlib.ExitStack();self.clients={}
        with registry.office.lock:
            for key,version in job.get("mcpGrants",{}).items():
                row=registry.rows.get(key)
                if not row or row["version"]!=version or not row["enabled"] or provider not in row["models"]:continue
                for name in row["allowed"]:
                    tool=row["tools"][name]
                    if (job.get("specialist")=="secretariat" or job.get("flow",{}).get("pair")) and not tool["readOnly"]:continue
                    tag=hashlib.sha256((key+"/"+name).encode()).hexdigest()[:12]
                    alias="bm_"+re.sub(r"[^A-Za-z0-9_-]","_",name)[:32]+"_"+tag
                    self.entries[alias]=(row,tool)
                    self.specs.append(dict(type="function",name=alias,description=row["name"]+" · "+tool["description"],inputSchema=tool["inputSchema"]))

    def close(self):
        self.stack.close()

    def fork(self,cancel):
        return Tools(self.registry,self.job,self.provider,self.stage,CombinedStop(self.stop,cancel),self.progress)

    def current(self,row):
        record=self.registry.rows.get(row["id"])
        office=self.registry.office
        if self.stop.is_set() or not record or not record["enabled"] or record["version"]!=row["version"]:
            return False
        if office.org_state["members"] and office.org_state["profile"]["privacy"]=="local":
            return False
        if self.job.get("terminal"):
            return self.job.get("mcpExplicit") or not office.project_file_access(self.job.get("project"))
        from . import materials
        return self.job.get("mcpExplicit") or materials.readers(office,self.job) is None

    def call(self,alias,args):
        if alias not in self.entries or not isinstance(args,dict) or len(json_bytes(args))>95000:
            raise MCPError("이 업무에서 사용할 수 없는 MCP 도구 또는 인수입니다.")
        row,tool=self.entries[alias]
        if self.job.get("flow",{}).get("pair") and not tool["readOnly"]:
            raise MCPError("답변 비교에서는 외부 도구를 읽기 전용으로 사용합니다.")
        if self.job.get("specialist")=="secretariat" and not tool["readOnly"]:
            raise MCPError("보관 기록에서는 변경 도구를 사용할 수 없습니다.")
        self.progress("MCP · "+row["name"]+" · "+tool["name"])
        with self.registry.office.lock:
            if not self.current(row):raise MCPError("MCP 연결이 변경되었거나 업무가 중지되었습니다.")
        effect=hashlib.sha256(json.dumps([row["id"],tool["name"],args],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        def prior():
            run=self.job.get("mcpEffects",{}).get(effect)
            if run:return run.get("outcome") or dict(text="이 작업의 실행 결과가 확인되지 않았습니다. 외부 서비스에서 결과를 확인해 주세요.",isError=True)
        if not tool["readOnly"]:
            with self.registry.office.lock:
                known=prior()
                if known:return known
                if self.registry.uncertain(self.job):return dict(text=UNCERTAIN,isError=True)
        tracking=None
        try:
            if row["id"] not in self.clients:
                with self.registry.office.lock:
                    if not self.current(row):raise MCPError("사용할 수 없는 MCP 연결입니다.")
                secret=self.registry._secret(row)
                client=self.stack.enter_context(Client(row["config"],secret,self.stop))
                self.clients[row["id"]]=(client,client.tools())
            client,catalog=self.clients[row["id"]]
            if catalog.get(tool["name"])!=tool:raise MCPError("도구 명세가 변경되었습니다. 운영 설정에서 목록을 다시 확인해 주세요.")
            if not tool["readOnly"]:
                if not self.registry.authorize(self.job,row,tool["name"],args,self.stop):
                    return dict(text="실행 승인 요청이 거절되었거나 만료되었습니다.",isError=True)
            with self.registry.office.lock:
                if not self.current(row):raise MCPError("MCP 연결이 변경되었거나 업무가 중지되었습니다.")
                if not tool["readOnly"] and not self.job.get("terminal"):
                    known=prior()
                    if known:return known
                    if self.registry.uncertain(self.job):return dict(text=UNCERTAIN,isError=True)
                    self.job.setdefault("mcpEffects",{})[effect]=dict(status="sent",service=row["name"],tool=tool["name"])
                    self.registry.office.save(self.job)
                    tracking=(self.job["id"],effect)
                    self.registry.in_flight.add(tracking)
            result=client.call(tool["name"],args)
            with self.registry.office.lock:
                if (not self.registry.office.halt.is_set() and not self.job.get("terminal")
                        and self.registry.office.jobs.get(self.job["id"]) is self.job):
                    if not tool["readOnly"]:self.job["mcpEffects"][effect]=dict(status="returned",outcome=result)
                    from .engine import event
                    if not result["isError"] and row["name"] not in self.job.setdefault("usedMcpServices",[]):
                        self.job["usedMcpServices"].append(row["name"])
                    event(self.job,row["name"]+" · "+tool["name"]+(" · 오류" if result["isError"] else " · 완료"),kind="mcp")
                    self.registry.office.save(self.job)
            return result
        except (OSError,KeyError,TypeError,ValueError,RecursionError) as exc:
            message=str(exc) if isinstance(exc,MCPError) else "MCP 도구를 실행할 수 없습니다. 연결 상태를 확인해 주세요."
            return dict(text=message,isError=True)
        finally:
            if tracking:
                with self.registry.office.lock:
                    self.registry.in_flight.discard(tracking)
