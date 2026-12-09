"""Private, local MCP fixture with a lookup and a single observable write."""
import json
import os
from pathlib import Path
import sys

for line in sys.stdin:
    msg=json.loads(line)
    if "id" not in msg:continue
    method=msg["method"]
    desc=dict(inputSchema={"type":"object","properties":{"value":{"type":"string"}}})
    if method=="initialize":
        result=dict(protocolVersion="2025-06-18",capabilities={"tools":{}},serverInfo={"name":"fixture","version":"1"})
    elif method=="tools/list":
        if not msg["params"].get("cursor"):
            result=dict(tools=[dict(desc,name="lookup",description="Return the supplied label",annotations={"readOnlyHint":True})],nextCursor="next")
        else:
            result=dict(tools=[dict(desc,name="remember",description="Save a label")])
    elif method=="tools/call":
        p=msg["params"]
        value=p["arguments"]["value"]
        if p["name"]=="remember":
            with Path(sys.argv[1]).open("a") as f:f.write(value+"\n")
        result={"content":[{"type":"text","text":"received "+value}],"structuredContent":{"authenticated":bool(os.getenv("TEST_MCP_SECRET"))}}
    else:continue
    print(json.dumps(dict(jsonrpc="2.0",id=msg["id"],result=result)),flush=True)
