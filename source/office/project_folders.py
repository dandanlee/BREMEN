"""A native folder choice grants one project access to a particular directory on this Mac."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import time

from .files import EXTENSIONS, SPECIAL, IGNORED, MAX_FILE, MAX_FILES, MAX_TOTAL, check_tree, safe_path

STALE = "연결한 폴더가 바뀌었거나 접근할 수 없습니다. 프로젝트 설정에서 다시 선택해 주세요."
CHANGED = "작업 중 원본이 변경됐습니다. 최신 폴더를 기준으로 다시 요청해 주세요."
SKIP = IGNORED | {"builds", "out", "cache", "logs", "backups"}
SENSITIVE = re.compile(r"(^|[._-])(passwords?|tokens?|cookies?|private[-_]?key|service[-_]?account|oauth|auth|credentials?|secrets?|api[-_]?keys?)([._-]|$)", re.I)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def valid(name):
    try:
        safe_path(name)
    except ValueError:
        return False
    parts = name.split("/")
    return (not any(part.startswith(".") or part in SKIP or SENSITIVE.search(part) for part in parts)
            and (Path(name).suffix.lower() in EXTENSIONS - {".log", ".jsonl", ".ndjson"} or parts[-1] in SPECIAL))


def identity(st):
    return [st.st_dev, st.st_ino]


def pick(directory, raw):
    if os.name != "posix" or not isinstance(raw, str) or not Path(raw).is_absolute():
        raise ValueError("프로젝트 폴더를 선택해 주세요.")
    path = Path(raw).resolve(strict=True)
    if (not path.is_dir() or path == Path.home() or path == Path(path.anchor)
            or Path(directory).resolve().is_relative_to(path) or path.is_relative_to(Path(directory).resolve())):
        raise ValueError("업무 자료가 있는 하위 폴더를 선택해 주세요.")
    if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        raise ValueError("선택한 폴더의 읽기와 쓰기 권한을 확인해 주세요.")
    return dict(path=str(path), identity=identity(path.stat()))


def grant_file(directory, token):
    if not isinstance(token,str) or not re.fullmatch("[a-f0-9]{32}",token):
        raise ValueError(STALE)
    return Path(directory) / "folder-grants" / (token+".json")


def authorize(directory, project, choice):
    if pick(directory, choice["path"]) != choice:
        raise ValueError(STALE)
    token = secrets.token_hex(16)
    path = grant_file(directory, token)
    path.parent.mkdir(mode=0o700,exist_ok=True)
    with path.open("x") as stream:
        os.fchmod(stream.fileno(),0o600)
        json.dump(dict(choice, project=project),stream)
    return dict(token=token, path=choice["path"])


def revoke(directory, grant):
    if grant:
        grant_file(directory,grant["token"]).unlink(missing_ok=True)


@contextlib.contextmanager
def root(directory, project, grant):
    try:
        saved = json.loads(grant_file(directory,grant["token"]).read_text())
        target = Path(saved["path"])
        if (saved["project"] != project or str(target) != grant["path"] or
                target.resolve(strict=True) != target or pick(directory,str(target))["identity"] != saved["identity"]):
            raise ValueError(STALE)
        fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(STALE) from exc
    try:
        if identity(os.fstat(fd)) != saved["identity"]:
            raise ValueError(STALE)
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def parent(root_fd, name, create=False):
    if not valid(name):
        raise ValueError("지원하지 않는 경로입니다.")
    parts = name.split("/")
    fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            if create:
                try:os.mkdir(part,0o755,dir_fd=fd)
                except FileExistsError:pass
            nxt=os.open(part,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd)
            fd=nxt
        yield fd,parts[-1]
    finally:
        os.close(fd)


def load_at(fd, leaf):
    with os.fdopen(os.open(leaf,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,dir_fd=fd),"rb") as stream:
        st=os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:
            raise ValueError("링크 또는 일반 파일이 아닌 항목은 변경하지 않습니다.")
        raw=stream.read(MAX_FILE+1)
        if len(raw)>MAX_FILE:
            raise ValueError("파일이 너무 큽니다. 더 작은 프로젝트 폴더를 연결해 주세요.")
        return raw,st.st_mode & 0o777


def snapshot(directory, project, grant):
    files={}
    total=0
    try:
        with root(directory,project,grant) as fd:
            def fail(exc):raise exc
            for base,dirs,names,sub in os.fwalk(".",dir_fd=fd,follow_symlinks=False,onerror=fail):
                dirs[:]=[d for d in dirs if not d.startswith(".") and d not in SKIP and not SENSITIVE.search(d)]
                for leaf in sorted(names):
                    name=str(Path(base)/leaf)
                    if not valid(name):continue
                    st=os.stat(leaf,dir_fd=sub,follow_symlinks=False)
                    if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:continue
                    raw,_=load_at(sub,leaf)
                    try:text=raw.decode("utf-8")
                    except UnicodeError:continue
                    if "\x00" in text:continue
                    files[name]=text
                    total+=len(raw)
                    if len(files)>MAX_FILES or total>MAX_TOTAL:
                        raise ValueError("작업 한도보다 큰 폴더입니다. 필요한 하위 폴더를 연결해 주세요.")
    except OSError as exc:
        raise ValueError(STALE) from exc
    check_tree(files)
    return files


def hashes(files):
    return {name:digest(body.encode()) for name,body in files.items()}


def original(fd,name,expected):
    try:
        with parent(fd,name) as (sub,leaf):raw,mode=load_at(sub,leaf)
    except FileNotFoundError:
        if expected is None:return None,0o644
        raise ValueError(CHANGED)
    if digest(raw)!=expected:raise ValueError(CHANGED)
    return raw,mode


def write(fd,name,raw,expected,mode):
    with parent(fd,name,True) as (sub,leaf):
        temp=".bremen-"+secrets.token_hex(16)
        dest=os.open(temp,os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,0o600,dir_fd=sub)
        try:
            with os.fdopen(dest,"wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fchmod(stream.fileno(),mode)
                os.fsync(stream.fileno())
            original(fd,name,expected)
            if expected is None:
                os.link(temp,leaf,src_dir_fd=sub,dst_dir_fd=sub,follow_symlinks=False)
            else:
                os.replace(temp,leaf,src_dir_fd=sub,dst_dir_fd=sub)
        finally:
            try:os.unlink(temp,dir_fd=sub)
            except FileNotFoundError:pass


def publish(office,job):
    """Write only completed, requested source edits. Preserve user deletions and external changes."""
    link=job.get("folderWork")
    if not link or link.get("report"):return
    written=[]
    report=link["report"]=dict(written=written,state="unchanged",message="연결 폴더에 변경 사항이 없습니다.")
    if not job.get("editCode") or job.get("flow",{}).get("editPermission")=="read":
        report.update(state="read",message="연결 폴더를 읽기 전용으로 사용했습니다.")
        return
    project=link["project"]
    grant=office.projects.get(project,{}).get("folder") or {}
    try:
        if (grant.get("token")!=link["token"] or office.thread_projects.get(job["thread"])!=project):
            raise ValueError("폴더 연결 또는 대화의 프로젝트가 바뀌었습니다.")
        original_hash=link["baseline"]
        result=hashes(job["files"])
        edits=[name for name,h in result.items() if original_hash.get(name)!=h]
        skipped=[name for name in edits if not valid(name)]
        edits=[name for name in edits if valid(name)]
        removed=original_hash.keys()-result.keys()
        with root(office.directory,project,grant) as fd:
            # Check the entire set before touching any file. Keep complete originals
            # and a manifest even if the volume becomes unavailable during an edit.
            prior={name:original(fd,name,original_hash.get(name)) for name in edits}
            if edits:
                backups=Path(office.directory)/"folder-backups"
                backups.mkdir(mode=0o700,exist_ok=True)
                backup=Path(tempfile.mkdtemp(prefix=str(time.time_ns())+"-",dir=backups))
                for name,(raw,_) in prior.items():
                    if raw is None:continue
                    path=backup/"original"/name
                    path.parent.mkdir(parents=True,exist_ok=True)
                    path.write_bytes(raw)
                (backup/"changes.json").write_text(json.dumps(dict(project=project,job=job["id"],
                    folder=grant["path"],files={n:dict(before=original_hash.get(n),after=result[n],mode=prior[n][1]) for n in edits}),ensure_ascii=False))
                report["backup"]=backup.name
                for name in edits:
                    write(fd,name,job["files"][name].encode(),original_hash.get(name),prior[name][1])
                    written.append(name)
                    original(fd,name,result[name])
                report.update(state="saved",message=f"연결 폴더에 {len(written)}개 파일을 저장했습니다.")
        if removed or skipped:
            report.update(state="partial",preserved=sorted(removed),skipped=skipped)
            report["message"]+=f" 삭제 대상 {len(removed)}개와 지원하지 않는 경로 {len(skipped)}개는 원본에 반영하지 않았습니다."
    except (OSError,ValueError) as exc:
        reason=str(exc) if isinstance(exc,ValueError) else "폴더 접근 권한과 파일 경로를 확인해 주세요."
        report.update(state="partial" if written else "conflict",
                      message=f"폴더 반영이 중단됐습니다. 저장된 파일은 {len(written)}개입니다. {reason} 작업 사본은 브레멘에 남아 있습니다.")
