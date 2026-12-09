"""Deterministic CLI stand-ins; their advertised external tool actually runs."""
import json
from pathlib import Path
import subprocess
import sys

kind=sys.argv[1]
if kind=="codex":
    final=""
    for line in sys.stdin:
        msg=json.loads(line)
        method=msg.get("method")
        seq=msg.get("id")
        p=msg.get("params") or {}
        def send(**values):
            print(json.dumps(values),flush=True)
        if method=="initialize":send(id=seq,result={"userAgent":"test"})
        elif method=="config/read":send(id=seq,result={"config":{}})
        elif method=="account/read":send(id=seq,result={"account":{"type":"chatgpt"}})
        elif method=="account/rateLimits/read":
            send(id=seq,result={"rateLimits":{"planType":"pro","primary":{"windowDurationMins":300,"usedPercent":4},"credits":{"hasCredits":False,"unlimited":False}}})
        elif method=="thread/start":
            tool=next(t for t in p["dynamicTools"] if t["name"].startswith("bm_lookup"))
            send(id=seq,result={"thread":{"id":"room"}})
        elif method=="turn/start":
            send(id=seq,result={"turn":{"id":"task"}})
            send(id=100,method="item/tool/call",params={"threadId":"room","tool":tool["name"],"arguments":{"value":"codex"}})
        elif not method and seq==100:
            assert msg["result"]["success"]
            final=json.dumps({"result":msg["result"]["contentItems"][0]["text"]})
            send(method="item/completed",params={"threadId":"room","item":{"type":"agentMessage","text":final}})
            send(method="turn/completed",params={"threadId":"room","turn":{"status":"completed"}})
        elif method=="thread/unsubscribe":send(id=seq,result={})
    sys.exit(0)

if kind=="gemini":
    message=json.loads(sys.stdin.readline())["message"]["content"]
    data=json.loads(message.split("<업무자료_JSON>\n",1)[1].split("\n</업무자료_JSON>",1)[0])
    if data["mcpHistory"]:
        answer=dict(result=data["mcpHistory"][-1]["result"]["text"])
    else:
        answer=dict(mcpTool=next(t["name"] for t in data["mcpTools"] if t["name"].startswith("bm_lookup")),
                    argumentsJson=json.dumps(dict(value=kind)))
    print(json.dumps(dict(event="result",result=dict(status="SUCCESS",structured_output=dict(response=answer)))))
    sys.exit(0)

sys.stdin.read()
cfg=json.loads(Path(sys.argv[sys.argv.index("--mcp-config")+1]).read_text())
assert "mcp__bremen__*" in sys.argv
spec=cfg["mcpServers"]["bremen"]
with subprocess.Popen([spec["command"],*spec["args"]],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as proc:
    def request(method,params):
        proc.stdin.write(json.dumps(dict(jsonrpc="2.0",id=1,method=method,params=params))+"\n")
        proc.stdin.flush()
        return json.loads(proc.stdout.readline())["result"]
    request("initialize",dict(protocolVersion="2025-06-18"))
    tools=request("tools/list",{})["tools"]
    name=next(t["name"] for t in tools if t["annotations"]["readOnlyHint"])
    response=request("tools/call",{"name":name,"arguments":{"value":kind}})
    assert not response["isError"]
    result={"result":response["content"][0]["text"]}
    proc.stdin.close()
print(json.dumps({"structured_output":result}))
