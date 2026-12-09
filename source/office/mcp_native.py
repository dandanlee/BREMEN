"""Expose the current BREMEN tool grant as a session-local stdio MCP server."""
import contextlib
import json
import os
from pathlib import Path
import re
import select
import sys
import tempfile
import threading
import time
import uuid

if __package__:
    from .brand import mcp_info
else:
    # NativeSession launches this file by absolute path, outside the package.
    from brand import mcp_info


SERVER="bremen"
VERSIONS=("2025-11-25","2025-06-18","2025-03-26","2024-11-05")


def write_packet(path, payload):
    with tempfile.NamedTemporaryFile(dir=path.parent,mode="w",encoding="utf-8",delete=False) as stream:
        candidate=Path(stream.name)
        try:
            json.dump(payload,stream,ensure_ascii=False,allow_nan=False)
            stream.close()
            os.replace(candidate,path)
        finally:
            candidate.unlink(missing_ok=True)


class NativeSession:
    def __init__(self,tools):
        self.temp=tempfile.TemporaryDirectory(prefix="bremen-tools-")
        self.root=Path(self.temp.name)
        self.closed=threading.Event()
        self.tools=tools.fork(self.closed)
        self.calls=0
        self.last_tool=""
        self.elapsed=0
        self.started=None
        self.config=dict(command=sys.executable,args=["-B",str(Path(__file__).resolve()),str(self.root)])
        self.servers={SERVER:self.config}
        try:
            listed=[dict(name=s["name"],description=s["description"],inputSchema=s["inputSchema"],
                         annotations={"readOnlyHint":tools.entries[s["name"]][1]["readOnly"]}) for s in tools.specs]
            write_packet(self.root/"tools.json",listed)
            write_packet(self.root/"servers.json",{"mcpServers":self.servers})
            self.fd=None
            if os.name!="nt":
                os.mkfifo(self.root/"requests",0o600)
                self.fd=os.open(self.root/"requests",os.O_RDWR|os.O_NONBLOCK)
            self.thread=threading.Thread(target=self._dispatch,daemon=True)
            self.thread.start()
        except BaseException:
            self.temp.cleanup()
            raise

    def _dispatch(self):
        # FIFO writes contain only a 32-byte request id and are atomic across CLI processes.
        pending=b""
        while not self.closed.is_set():
            if self.fd is None:
                # Each Windows client atomically renames its complete packet into this private folder.
                pending=b"".join((p.stem+"\n").encode() for p in self.root.glob("*.in"))
                if not pending:
                    self.closed.wait(.04)
                    continue
            else:
                if not select.select([self.fd],[],[],1)[0]:continue
                pending+=os.read(self.fd,4096)
            while b"\n" in pending and not self.closed.is_set():
                line,pending=pending.split(b"\n",1)
                if not re.fullmatch(rb"[0-9a-f]{32}",line):continue
                stem=line.decode("ascii")
                source=self.root/(stem+".in")
                self.started=time.monotonic()
                try:
                    if source.is_symlink():
                        raise ValueError("잘못된 MCP 요청입니다.")
                    if source.stat().st_size > 130000:
                        outcome=dict(text="도구 입력이 130,000바이트를 넘습니다. 파일을 한 개씩 저장하고 저장한 사본으로 검사하세요.",isError=True)
                    else:
                        request=json.loads(source.read_text(encoding="utf8"))
                        self.last_tool = str(request["name"])[:100]
                        self.calls += 1
                        outcome=self.tools.call(request["name"],request["arguments"])
                except (OSError,ValueError,TypeError,KeyError):
                    outcome=dict(text="이 세션의 MCP 도구를 실행할 수 없습니다.",isError=True)
                finally:
                    source.unlink(missing_ok=True)
                    self.elapsed+=time.monotonic()-self.started
                    self.started=None
                if not self.closed.is_set():
                    write_packet(self.root/(stem+".out"),outcome)

    def tool_seconds(self):
        started=self.started
        return self.elapsed+(time.monotonic()-started if started is not None else 0)

    def configure(self,kind,args,env):
        if kind=="codex":
            value="{command="+json.dumps(self.config["command"],ensure_ascii=False)+",args="+json.dumps(self.config["args"],ensure_ascii=False)+",tool_timeout_sec=600}"
            args.extend(["-c","mcp_servers."+SERVER+"="+value])
        elif kind=="claude":
            args.extend(["--mcp-config",str(self.root/"servers.json")])
        else:
            raise ValueError("지원하지 않는 MCP 실행기입니다.")

    def close(self):
        self.closed.set()
        if self.fd is not None:
            with contextlib.suppress(OSError):os.write(self.fd,b"\n")
        self.thread.join(timeout=1)
        # A remote server can still be finishing a call after its terminal closes.
        if self.thread.is_alive():
            threading.Thread(target=self._cleanup,daemon=True).start()
        else:self._cleanup()

    def _cleanup(self):
        self.thread.join()
        self.tools.close()
        if self.fd is not None:os.close(self.fd)
        self.temp.cleanup()


def invoke(root,name,arguments):
    stem=uuid.uuid4().hex
    incoming,outgoing=root/(stem+".in"),root/(stem+".out")
    write_packet(incoming,dict(name=name,arguments=arguments))
    try:
        if os.name!="nt":
            fd=os.open(root/"requests",os.O_WRONLY|os.O_NONBLOCK)
            try:os.write(fd,(stem+"\n").encode())
            finally:os.close(fd)
        end=time.monotonic()+600
        while time.monotonic()<end and root.exists():
            if outgoing.is_file():return json.loads(outgoing.read_text(encoding="utf8"))
            time.sleep(.045)
        raise ValueError("브레멘에서 도구 응답을 받지 못했습니다.")
    finally:
        incoming.unlink(missing_ok=True)
        outgoing.unlink(missing_ok=True)


def serve(root):
    for line in sys.stdin.buffer:
        ident=None
        try:
            if len(line)>1000000:
                raise ValueError("요청이 너무 큽니다.")
            req=json.loads(line)
            if "id" not in req:continue
            ident=req["id"]
            if len(line)>150000:
                print(json.dumps(dict(jsonrpc="2.0",id=ident,error=dict(code=-32602,message="도구 입력이 너무 큽니다. 파일을 나누어 저장하고 저장된 사본을 검사하세요.")),ensure_ascii=False),flush=True)
                continue
            method=req.get("method")
            params=req.get("params") or {}
            if method=="initialize":
                requested=params.get("protocolVersion")
                version=requested if requested in VERSIONS else VERSIONS[0]
                result=dict(protocolVersion=version,capabilities={"tools":{}},serverInfo=mcp_info(version,SERVER))
            elif method=="ping":result={}
            elif method=="tools/list":result={"tools":json.loads((root/"tools.json").read_text())}
            elif method=="tools/call":
                out=invoke(root,params["name"],params.get("arguments",{}))
                result={"isError":out["isError"],"content":[{"type":"text","text":out["text"]}]}
            else:raise ValueError("이 서버가 지원하지 않는 요청입니다.")
            reply=dict(jsonrpc="2.0",id=ident,result=result)
        except (ValueError,KeyError,TypeError,OSError):
            reply=dict(jsonrpc="2.0",id=ident,error=dict(code=-32602,message="BREMEN MCP 요청을 처리할 수 없습니다."))
        print(json.dumps(reply,ensure_ascii=False),flush=True)


if __name__=="__main__":
    serve(Path(sys.argv[1]))
