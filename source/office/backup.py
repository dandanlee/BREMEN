"""A portable snapshot of BREMEN's local office. Credentials reside outside the database."""
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import uuid
from contextlib import closing
from . import execution

PENDING = "restore-pending.sqlite3"


def reader(path):
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)


def write_copy(source, destination):
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".bremen-", delete=False) as tmp:
        staging = Path(tmp.name)
    try:
        with closing(sqlite3.connect(staging)) as target:
            source.backup(target)
            target.execute("pragma journal_mode=delete")
            if target.execute("pragma quick_check").fetchone()!=("ok",):
                raise ValueError("사무실 백업 파일의 무결성을 확인할 수 없습니다.")
        os.replace(staging,destination)
    finally:
        staging.unlink(missing_ok=True)


def export(db, destination, directory):
    destination=destination.resolve()
    if destination.parent==directory.resolve() and destination.name in ("office.sqlite3","office.sqlite3-wal","office.sqlite3-shm","office.lock",PENDING):
        raise ValueError("업무 엔진이 사용하는 파일과 다른 이름을 선택해 주세요.")
    write_copy(db,destination)


def stage(path, directory):
    try:
        with closing(reader(path)) as src:
            src.execute("pragma trusted_schema=off")
            schema=src.execute("select type,name,sql from sqlite_master where name not like 'sqlite_%'").fetchall()
            if {(kind,name) for kind,name,_ in schema}!={("table","jobs"),("table","meta")}:
                raise ValueError("BREMEN에서 저장한 사무실 백업을 선택해 주세요.")
            for _,name,sql in schema:
                if "virtual" in sql.lower() or [r[1] for r in src.execute("pragma table_info("+name+")")]!=["id","body"]:
                    raise ValueError("지원하지 않는 사무실 백업 형식입니다.")
            for key,body in src.execute("select id,body from jobs"):
                job=json.loads(body)
                if not isinstance(job,dict) or job.get("id")!=key or not isinstance(job.get("stages"),list) or "number" not in job:
                    raise ValueError("업무 기록을 읽을 수 없습니다.")
            for key,body in src.execute("select id,body from meta"):
                value=json.loads(body)
                if key=="org_state" and (not isinstance(value,dict) or not isinstance(value.get("members"),list)):
                    raise ValueError("저장된 권한 정보를 읽을 수 없습니다.")
                if key=="profiles" and (not isinstance(value,dict) or any(not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}",k) for k in value)):
                    raise ValueError("계정 프로필을 읽을 수 없습니다.")
            with tempfile.TemporaryDirectory(dir=directory) as trial:
                from .engine import Office
                sample=Path(trial)/"office.sqlite3"
                write_copy(src,sample)
                office=Office(trial,start=False)
                try:
                    office.snapshot()
                    office.org.snapshot_for_job()
                finally:
                    office.close()
                write_copy(src,directory/PENDING)
    except sqlite3.Error as exc:
        raise ValueError("BREMEN 백업을 열 수 없습니다.") from exc
    except (KeyError,TypeError,AttributeError,IndexError) as exc:
        raise ValueError("이 버전에서 읽을 수 있는 BREMEN 백업을 선택해 주세요.") from exc


def apply_pending(directory):
    pending=directory/PENDING
    if not pending.is_file():
        return
    current=directory/"office.sqlite3"
    if current.exists():
        with closing(sqlite3.connect(current)) as old:
            write_copy(old,directory/("before-restore-"+uuid.uuid4().hex[:12]+".sqlite3"))
            old.execute("pragma wal_checkpoint(truncate)")
            old.execute("pragma journal_mode=delete")
    with closing(sqlite3.connect(pending)) as db, db:
        for ident,body in db.execute("select id,body from jobs").fetchall():
            job=json.loads(body)
            if job["status"] in ("running","queued"):
                execution.interrupt(job)
                db.execute("update jobs set body=? where id=?",(json.dumps(job,ensure_ascii=False),ident))
        for key,body in db.execute("select id,body from meta where id in ('watches','settings','profiles','org_state')").fetchall():
            record=json.loads(body)
            if key=="watches":
                for watch in record.values():
                    if watch.get("enabled"):
                        watch.update(enabled=False,previouslyEnabled=True)
            elif key=="profiles":
                for profile in record.values():
                    profile.pop("keychainSlot",None)
            elif key=="org_state":
                record["growthPolicy"]={}
            else:
                record.pop("allowMeteredApi",None)
            db.execute("update meta set body=? where id=?",(json.dumps(record,ensure_ascii=False),key))
    os.replace(pending,current)
