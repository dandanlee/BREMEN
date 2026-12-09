"""Import existing 2.26 replies. No new requests, folder exports or external launches."""
from contextlib import contextmanager
import base64
import hashlib
import os
import re
import stat
import time
import unicodedata
import zipfile
from io import BytesIO
from pathlib import Path

from . import artifacts, materials, quality
from .files import safe_path

MAX_REPLY = 512_000
MAX_OUTPUT = 25_000_000


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_access(office, job):
    office.require_visible_thread(job["thread"])
    if (office.org_state["members"] and office.org_state["profile"]["privacy"]=="local"
            or materials.readers(office,job) is not None):
        raise ValueError("이 기기 전용 자료나 열람 제한 자료는 Work로 넘길 수 없습니다.")


def public(job):
    w=job["workTransfer"]
    return {k:w[k] for k in ("preparedAt","openedAt","receivedAt","source","issue","requestHash","answerHash","contextHash") if k in w}


def folder(office,job):
    ticket=job["workTransfer"]["ticket"]
    if not re.fullmatch("[0-9a-f]{32}",ticket):
        raise ValueError("Work 요청 번호를 확인해 주세요.")
    return Path(office.directory).resolve()/"Work"/ticket


@contextmanager
def directory_fd(path, parent=None):
    # Resolve each untrusted directory exactly once, including the output
    # subdirectory. A rename or symlink swap cannot redirect subsequent reads.
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def packet_fd(office,job):
    path=folder(office,job)
    with directory_fd(path.parent) as root, directory_fd(path.name,root) as packet:
        yield packet


def read_file(base,name,limit):
    # Untrusted output. Reject links, devices and FIFOs. Never execute returned files.
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=base)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>limit:
            raise ValueError("일반 파일만 허용되며 답변은 512KB, 결과물 합계는 25MB 이내여야 합니다.")
        raw=f.read(limit+1)
        if not raw or len(raw)>limit or len(raw)!=st.st_size:
            raise ValueError("빈 파일 또는 저장 중인 파일을 확인해 주세요.")
        return raw


def outputs(directory):
    result=[]
    names=set()
    left=MAX_OUTPUT
    for filename in os.listdir(directory):
        if filename==".DS_Store":
            continue
        name=unicodedata.normalize("NFC",safe_path(filename))
        kind=Path(name).suffix[1:].lower()
        if (kind not in ("txt","md","csv","json","docx","xlsx","pptx","pdf")
                or name.casefold() in names or len(result)>=artifacts.MAX_FILES):
            raise ValueError("결과물은 이름이 다른 문서, 표, 발표 자료, PDF, TXT, MD, CSV, JSON 파일만 지원합니다.")
        names.add(name.casefold())
        raw=read_file(directory,filename,left)
        left-=len(raw)
        if kind in ("docx","xlsx","pptx"):
            member={"docx":"word/document.xml","xlsx":"xl/workbook.xml","pptx":"ppt/presentation.xml"}[kind]
            with zipfile.ZipFile(BytesIO(raw)) as z:
                if member not in z.namelist() or "[Content_Types].xml" not in z.namelist():
                    raise ValueError("Office 결과물의 형식을 확인해 주세요.")
        elif kind=="pdf":
            if not raw.startswith(b"%PDF-"):
                raise ValueError("PDF 파일 형식을 확인해 주세요.")
        else:
            raw.decode("utf-8-sig")
        result.append(dict(name=name,kind=kind,size=len(raw),data=base64.b64encode(raw).decode(),checks={}))
    return result


def receive(office,job,text,source,packet=None):
    from .engine import event
    check_access(office,job)
    if job["status"]!="awaiting" or not job.get("workTransfer"):
        raise ValueError("이미 종료했거나 Work 답변을 기다리지 않는 요청입니다.")
    if not isinstance(text,str) or not text.strip() or len(text.encode())>MAX_REPLY:
        raise ValueError("비어 있지 않은 답변을 512KB 이내로 입력해 주세요.")
    w=job["workTransfer"]
    if w.get("openedAt") and packet is None and folder(office,job).exists():
        with packet_fd(office,job) as handle:
            return receive(office,job,text,source,handle)
    items=[]
    if packet is not None:
        with directory_fd("output",packet) as directory:
            items=outputs(directory)
    missing=quality.missing(job,{},items)+sorted(set(job["requiredFormats"])-{i["kind"] for i in items})
    if missing:
        raise ValueError("output 폴더에 필요한 파일을 넣어 주세요. "+", ".join(missing))
    w.update(receivedAt=time.time(),answerHash=digest(text.encode()),source=source,issue="")
    job.update(status="done",result=text,artifacts=items,error="")
    job["route"]["rationale"]="사용자가 가져온 외부 답변입니다. 브레멘에서 모델을 호출하지 않았습니다."
    stage=job["stages"][0]
    stage.update(state="done",title="답변 가져옴",brief="외부 실행과 결과 품질은 별도 확인이 필요합니다.")
    event(job,("Work 폴더에서" if source=="folder" else "사용자가 직접 붙여넣어")+" 답변을 가져왔습니다. 실행 모델과 품질은 미검증입니다.","hq")
    office.save(job)
    return True


def poll(office):
    # Called under the office lock. No scheduler slot, external request or
    # clipboard monitoring. A cancelled job cannot be reopened by a late file.
    for job in tuple(office.jobs.values()):
        w=job.get("workTransfer")
        if not w or job["status"]!="awaiting" or not w.get("openedAt"):
            continue
        try:
            with packet_fd(office,job) as packet:
                try:
                    marker=read_file(packet,"DONE.txt",128)
                except FileNotFoundError:
                    if w.get("issue"):
                        w["issue"]=""
                        office.save(job)
                    continue
                if marker.decode("utf-8-sig").strip()!=w["ticket"]:
                    raise ValueError("DONE.txt의 요청 번호가 다릅니다. 이번 요청의 START.txt를 확인해 주세요.")
                text=read_file(packet,"answer.md",MAX_REPLY).decode("utf-8-sig")
                receive(office,job,text,"folder",packet)
        except (OSError,ValueError,zipfile.BadZipFile,KeyError,RuntimeError) as exc:
            issue=str(exc) if type(exc) is ValueError else "답변과 결과 파일을 확인해 주세요. 수정 후 자동으로 다시 확인합니다."
            if issue!=w.get("issue"):
                w["issue"]=issue
                office.save(job)
