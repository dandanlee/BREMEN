"""MCP tools client for user-registered stdio and Streamable HTTP endpoints."""
import contextlib
import json
import os
from pathlib import Path
import queue
import select
import signal
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request

from .brand import USER_AGENT, mcp_info

VERSIONS=("2025-11-25","2025-06-18","2025-03-26","2024-11-05")
MAX_MESSAGE=2_000_000


class MCPError(ValueError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def json_bytes(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()


def tool_list(rows):
    result={}
    for item in rows:
        name=item.get("name") if isinstance(item,dict) else None
        schema=item.get("inputSchema") if name else None
        if not isinstance(name,str) or not 1<=len(name)<=128 or not isinstance(schema,dict) or schema.get("type")!="object":
            raise MCPError("서버가 올바른 MCP 도구 명세를 반환하지 않았습니다.")
        if name in result:
            raise MCPError("서버에 같은 이름의 도구가 두 번 등록되어 있습니다.")
        annotations=item.get("annotations") or {}
        result[name]=dict(name=name,description=str(item.get("description") or name)[:2500],inputSchema=schema,
                          readOnly=annotations.get("readOnlyHint") is True and annotations.get("destructiveHint") is not True)
    if len(result)>500 or len(json_bytes(result))>MAX_MESSAGE:
        raise MCPError("서버의 도구 목록이 브레멘이 처리할 수 있는 크기를 넘었습니다.")
    return result


class Client:
    def __init__(self,spec,secret,stop):
        self.spec,self.secret,self.stop=spec,secret,stop
        self.proc=self.directory=None
        self.reader=None
        self.closing=threading.Event()
        self.sequence=0
        self.version=VERSIONS[0]
        self.session=None
        self.opener=urllib.request.build_opener(NoRedirect())

    def __enter__(self):
        try:
            if self.spec["type"]=="stdio":
                self.directory=tempfile.TemporaryDirectory(prefix="bremen-mcp-work-")
                # The server receives only explicitly configured credentials.
                env={k:os.environ[k] for k in ("HOME","PATH","LANG","LC_ALL","TMPDIR","USER","LOGNAME","SystemRoot") if k in os.environ}
                env["PATH"]=os.pathsep.join(dict.fromkeys([*filter(None,env.get("PATH","").split(os.pathsep)),"/opt/homebrew/bin","/usr/local/bin","/usr/bin","/bin"]))
                env.update(self.secret.get("env",{}))
                self.proc=subprocess.Popen([self.spec["command"],*self.spec["args"]],cwd=self.directory.name,env=env,
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True)
                self.inbox=queue.Queue(maxsize=64)
                os.set_blocking(self.proc.stdin.fileno(),False)
                self.reader=threading.Thread(target=self._read,daemon=True)
                self.reader.start()
            reply=self.request("initialize",dict(protocolVersion=self.version,capabilities={},clientInfo=mcp_info(self.version)))
            self.version=reply.get("protocolVersion")
            if self.version not in VERSIONS or "tools" not in (reply.get("capabilities") or {}):
                raise MCPError("호환되는 MCP 버전과 tools 기능을 제공하는 서버를 선택해 주세요.")
            self.send({"jsonrpc":"2.0","method":"notifications/initialized"})
            return self
        except BaseException:
            self.__exit__(None,None,None)
            raise

    def __exit__(self,*ignored):
        if self.proc:
            self.closing.set()
            with contextlib.suppress(OSError):
                self.proc.stdin.close()
            try:
                self.proc.wait(timeout=.4)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    self.proc.terminate() if os.name=="nt" else os.killpg(self.proc.pid,signal.SIGTERM)
                try:
                    self.proc.wait(timeout=.5)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(ProcessLookupError):
                        self.proc.kill() if os.name=="nt" else os.killpg(self.proc.pid,signal.SIGKILL)
                    self.proc.wait()
            if self.reader and self.reader.is_alive():self.reader.join(timeout=.5)
            self.proc.stdout.close()
        if self.directory:
            self.directory.cleanup()
        if self.session:
            with contextlib.suppress(OSError,ValueError):
                with self.opener.open(self._http_request(None,"DELETE"),timeout=1):pass
            self.session=None

    def _enqueue(self,value):
        while not self.closing.is_set():
            try:
                self.inbox.put(value,timeout=.15)
                return
            except queue.Full:
                continue

    def _read(self):
        try:
            while not self.closing.is_set():
                line=self.proc.stdout.readline(MAX_MESSAGE+1)
                if not line or len(line)>MAX_MESSAGE:
                    break
                self._enqueue(json.loads(line))
        except (OSError,ValueError,RecursionError):
            pass
        finally:
            self._enqueue(None)

    def _http_request(self,body,method):
        req=urllib.request.Request(self.spec["url"],data=body,method=method,headers={"Accept":"application/json, text/event-stream",
                                  "Content-Type":"application/json","MCP-Protocol-Version":self.version,"User-Agent":USER_AGENT})
        if self.session:req.add_unredirected_header("Mcp-Session-Id",self.session)
        if self.secret.get("token"):req.add_unredirected_header("Authorization","Bearer "+self.secret["token"])
        for name,value in self.secret.get("headers",{}).items():req.add_unredirected_header(name,value)
        return req

    def _http(self,msg):
        try:
            with self.opener.open(self._http_request(json_bytes(msg),"POST"),timeout=20) as r:
                sid=r.headers.get("Mcp-Session-Id")
                if sid and msg.get("method")=="initialize":
                    if len(sid)>512 or not sid.isascii() or not sid.isprintable():raise MCPError("MCP 세션 식별자를 읽을 수 없습니다.")
                    self.session=sid
                if "id" not in msg:return None
                if r.headers.get_content_type()=="text/event-stream":
                    record=[];size=0;deadline=time.monotonic()+35
                    while not self.stop.is_set() and time.monotonic()<deadline:
                        line=r.readline(MAX_MESSAGE+1)
                        size+=len(line)
                        if not line or size>MAX_MESSAGE:break
                        line=line.rstrip(b"\r\n")
                        if line.startswith(b"data:"):record.append(line[5:].lstrip(b" "))
                        if not line and record:
                            part=json.loads(b"\n".join(record));record=[]
                            if part.get("id")==msg["id"] and "method" not in part:return part
                    raise MCPError("MCP 이벤트 스트림에서 응답을 받지 못했습니다.")
                body=r.read(MAX_MESSAGE+1)
                if len(body)>MAX_MESSAGE:raise MCPError("MCP 응답이 너무 큽니다.")
                return json.loads(body)
        except urllib.error.HTTPError as exc:
            raise MCPError(f"MCP 서버가 HTTP {exc.code}을 반환했습니다. 주소와 인증 설정을 확인해 주세요.") from exc
        except (OSError,TimeoutError) as exc:
            raise MCPError("MCP 서버에 연결할 수 없습니다. 주소와 연결 상태를 확인해 주세요.") from exc

    def send(self,msg):
        if self.stop.is_set():raise MCPError("MCP 작업이 중단되었습니다.")
        if self.spec["type"]=="http":return self._http(msg)
        buffer=memoryview(json_bytes(msg)+b"\n")
        fd=self.proc.stdin.fileno()
        deadline=time.monotonic()+35
        while buffer:
            if self.stop.is_set() or time.monotonic()>=deadline:
                raise MCPError("MCP 서버에 요청을 보내는 시간이 초과되었습니다.")
            if os.name=="nt" or select.select([],[fd],[],.15)[1]:
                try:buffer=buffer[os.write(fd,buffer):]
                except BlockingIOError:time.sleep(.02)

    def request(self,method,params):
        self.sequence+=1
        ident=self.sequence
        reply=self.send(dict(jsonrpc="2.0",id=ident,method=method,params=params))
        if self.proc:
            deadline=time.monotonic()+35
            while time.monotonic()<deadline and not self.stop.is_set():
                try:reply=self.inbox.get(timeout=.15)
                except queue.Empty:continue
                if not isinstance(reply,dict):break
                if "method" in reply:
                    if "id" in reply:
                        self.send(dict(jsonrpc="2.0",id=reply["id"],result={}) if reply["method"]=="ping" else
                                  dict(jsonrpc="2.0",id=reply["id"],error=dict(code=-32601,message="Unsupported client capability")))
                    continue
                if reply.get("id")==ident:break
            else:raise MCPError("MCP 응답 대기가 종료되었습니다.")
        if not isinstance(reply,dict) or reply.get("id")!=ident or reply.get("jsonrpc")!="2.0":
            raise MCPError("MCP 연결이 종료되었거나 응답 형식이 올바르지 않습니다.")
        if "error" in reply:raise MCPError("MCP 서버 요청 실패 · "+method+" · "+str(reply["error"].get("code","")))
        if not isinstance(reply.get("result"),dict):raise MCPError("MCP 서버 결과를 읽을 수 없습니다.")
        return reply["result"]

    def tools(self):
        rows=[];seen=set();params={}
        while True:
            reply=self.request("tools/list",params)
            rows.extend(reply["tools"])
            cursor=reply.get("nextCursor")
            if not cursor:return tool_list(rows)
            if not isinstance(cursor,str) or cursor in seen or len(seen)>=64 or len(rows)>500:
                raise MCPError("서버의 MCP 도구 목록 페이지를 확인해 주세요.")
            seen.add(cursor);params={"cursor":cursor}

    def call(self,name,arguments):
        out=self.request("tools/call",dict(name=name,arguments=arguments))
        blocks=[]
        for part in out.get("content",[]):
            if part.get("type")=="text":blocks.append(str(part.get("text","")))
            elif part.get("type")=="resource" and isinstance(part.get("resource",{}).get("text"),str):blocks.append(part["resource"]["text"])
            elif part.get("type")=="resource_link":blocks.append(str(part.get("uri","")))
            else:blocks.append("["+str(part.get("type","unknown"))+" 형식의 결과]")
        if out.get("structuredContent") is not None:
            blocks.append(json.dumps(out["structuredContent"],ensure_ascii=False))
        text="\n".join(blocks)
        if len(text)>60000:text=text[:60000]+"\n[MCP 결과 일부 표시]"
        return {"text":text,"isError":bool(out.get("isError"))}
