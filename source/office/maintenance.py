"""Apply a confirmed workspace operation while the desktop holds its exclusive lock."""
import json
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile

from . import backup
from .connectors import keychain


MARKER = "workspace-maintenance.json"
CONFIRM = {"conversations": "대화 전체 삭제", "workspace": "초기화"}


def stage(directory, params):
    action = params.get("action")
    if action not in CONFIRM or params.get("confirmation") != CONFIRM[action]:
        raise ValueError("삭제할 범위와 확인 문구를 확인해 주세요.")
    with tempfile.NamedTemporaryFile(dir=directory, mode="w", delete=False) as pending:
        temp = Path(pending.name)
        try:
            json.dump(action, pending)
            pending.flush()
            os.fsync(pending.fileno())
            os.replace(temp, directory / MARKER)
        finally:
            temp.unlink(missing_ok=True)


def apply_pending(directory):
    marker = directory / MARKER
    if not marker.exists():
        return
    action = json.loads(marker.read_text())
    if action not in CONFIRM:
        raise ValueError("초기화 요청을 읽을 수 없습니다.")
    database = directory / "office.sqlite3"
    servers = directory / "mcp-servers.json"
    if database.exists():
        with closing(sqlite3.connect(database)) as db:
            db.execute("pragma secure_delete=on")
            if action == "workspace":
                connections = db.execute("select body from meta where id='connections'").fetchone()
                slots = {row.get("key") for row in json.loads(connections[0]).values()} if connections else set()
                if servers.exists():
                    slots.update(row.get("slot") for row in json.loads(servers.read_text()).values())
                for slot in filter(None, slots):
                    keychain("delete", slot)
            with db:
                db.execute("delete from jobs")
                if action == "workspace":
                    db.execute("delete from meta")
                else:
                    db.execute("delete from meta where id in ('watches','thread_state','thread_projects') or id like 'document:%'")
                    org = db.execute("select body from meta where id='org_state'").fetchone()
                    if org:
                        state = json.loads(org[0])
                        for entry in state.get("growthLog", []):
                            entry["evidence"] = []
                        db.execute("update meta set body=? where id='org_state'", (json.dumps(state, ensure_ascii=False),))
            db.execute("pragma wal_checkpoint(truncate)")
    if action == "workspace":
        servers.unlink(missing_ok=True)
    launchers = directory / "launchers"
    if launchers.is_dir() and not launchers.is_symlink():
        for path in launchers.glob("*.command"):
            if path.name.endswith("-console.command") or action == "workspace" and path.name.endswith("-login.command"):
                path.unlink(missing_ok=True)
    (directory / backup.PENDING).unlink(missing_ok=True)
    marker.unlink()
