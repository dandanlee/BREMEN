"""One-shot statusLine receiver. Do not save the transcript, workspace or raw event."""
import json
import os
from pathlib import Path
import sys
import tempfile


def capture(status, dest):
    if (status.get("product")!="antigravity" or status.get("agent_state")!="idle"
            or not status.get("plan_tier") or not status.get("email")):
        return
    with tempfile.NamedTemporaryFile(dir=dest.parent,mode="w",delete=False) as f:
        json.dump({k:status[k] for k in ("plan_tier","email")},f)
    os.replace(f.name,dest)


if __name__=="__main__":
    capture(json.load(sys.stdin),Path(sys.argv[1]))
