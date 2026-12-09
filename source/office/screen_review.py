"""A frozen interactive design and local, human-observed UI checks for one primary job."""
import base64
import copy
import hashlib
import re
import struct
import time
import zlib

from . import workflow as wf
from .independent_review import fingerprint

STEP = wf.obj(title=wf.STR, action=wf.STR, expected=wf.STR)
PLAN = wf.obj(goal=wf.STR, decisions=wf.STR, assumptions=wf.STR, scenes=wf.arr(STEP), html=wf.STR)
SPEC = dict(type="function", name="save_screen_plan", inputSchema=PLAN, description=(
    "Freeze the first interactive UI prototype and observable acceptance scenarios before implementation. "
    "Use one self-contained HTML document with inline CSS, JavaScript and sample data. "
    "No network, external files, real accounts or secrets. This snapshot is separate from delivered source."))
GENERAL = """
화면이 핵심인 요청이면 실제 사용자의 가장 중요한 행동부터 정한다. 처음 보는 정보, 조작 뒤 달라지는 상태,
잘못된 입력의 복구와 작은 창에서의 조작을 설계한다. 사용자가 요청한 조건과 구현상 가정을 구분한다.
목록이 중심이면 항목이 여러 개일 때 찾기, 선택 대상과 저장 결과를 다시 확인할 수 있는지 검토한다.
대표 데이터로 주요 흐름을 확인한다. 실행 화면을 직접 보지 못했으면 화면 검증은 미확인으로 남긴다.
화면이 없는 작업에는 이 절차를 적용하지 않는다.
"""
GUIDE = """
기존 파일 수정에는 read_work_file로 현재 부분을 읽고 replace_work_text로 작은 단위부터 즉시 저장한다.
긴 파일 전체를 반복해서 보내지 않는다. 새 파일은 write_work_file로 저장하고 저장된 변경을 검사한다.
이번 요청에는 기준 시안과 실행 화면의 비교가 포함된다. 한 명의 주 담당자가 원문을 유지해 기획부터 구현까지 진행한다.
기존 screenBaseline이 없으면 첫 구현 파일을 쓰기 전에 save_screen_plan으로 한 번만 기준을 저장한다.
goal은 사용자와 성공 장면, decisions는 정보 우선순위와 데이터·서비스 구조 및 선택 이유, assumptions는
원문 밖 가정과 모의·실제 경계다. 한국어로 짧게 쓴다. scenes는 중요한 행동 1~6개다. 각 장면에 짧은 제목,
같은 예제 데이터로 재현할 조작과 눈으로 확인할 결과를 구체적으로 적는다.
한 장면은 한 화면에서 확인할 수 있게 나눈다. 성공에 필요한 값이 시안과 구현 양쪽에 실제로 보이게 한다. 목록 탐색, 편집·저장, 결과 확인,
빈 화면·오류 복구 중 요청에 중요한 장면을 고른다. html은 장면을 직접 조작할 수 있는 한 파일 시안이다.
외부 의존성, 저장소, 네트워크 없이 메모리의 예제 데이터로 작동시킨다. alert 대신 화면에 결과를 보인다.
읽기 쉬운 한글, 명확한 상태와 주요 동작, 일관된 간격을 사용한다. 높이 720에서도 핵심 조작을 찾을 수 있게 한다.
시안은 별도로 보존되므로 납품 파일에 중복하지 않는다. 도구가 실패하면 이유를 명시하고 원래 작업은 계속한다.
기존 기준이 있으면 그 흐름과 이전 관찰을 참고한다. 같은 사용 흐름과 예제 데이터를 실제 구현으로 연결한다.
이전 관찰은 비교 메모로만 읽는다. 수정 필요 항목을 우선 해결하고 화면별 차이와 재확인 방법을 보고한다.
원문 기능, 변경한 설계와 이유, 실행 방법과 시험 결과를 간결하게 보고한다. 로컬 웹 앱은 데모 실행 주소와
시연 순서를 안내한다. 화면 비교 판정은 실제 캡처 후 별도로 기록한다. 스스로 통과 처리하거나 사용자 확인을 기다리지 않는다.
"""

def requested(job):
    return (job.get("flow") or {}).get("screenPlan")=="on"

def text(value,limit):
    if not isinstance(value,str) or not value.strip() or len(value)>limit:
        raise ValueError(f"내용을 1~{limit:,}자로 입력하세요.")
    return value.strip()

def validate(plan):
    wf.validate(plan,PLAN)
    for k in ("goal","decisions","assumptions"):
        text(plan[k],1500)
    if not 1<=len(plan["scenes"])<=6:
        raise ValueError("비교할 장면을 1~6개 지정하세요.")
    for step in plan["scenes"]:
        for k in STEP["properties"]:
            text(step[k],80 if k=="title" else 600)
    if len({s["title"].strip() for s in plan["scenes"]})!=len(plan["scenes"]):
        raise ValueError("장면마다 구별되는 제목이 필요합니다.")
    html=text(plan["html"],80000)
    if not re.search(r"<html(?:\s|>)",html,re.I) or not re.search(r"<body(?:\s|>)",html,re.I):
        raise ValueError("html과 body를 포함한 한 파일 시안이 필요합니다.")

def public(job):
    board=job.get("screenBoard")
    if not board:
        return dict(state="missing",total=0,passed=0,failed=0)
    rows=board["rows"]
    source=fingerprint(job["files"]) if job["status"]=="done" else None
    current=[r for r in rows if source and r.get("actual",{}).get("source")==source]
    passed=sum(r.get("verdict")=="pass" for r in current)
    failed=sum(r.get("verdict")=="changes" for r in current)
    return dict(state="changes" if failed else "checked" if passed==len(rows) else "pending",
                total=len(rows),passed=passed,failed=failed,origin=board["origin"],early=board["early"],
                revision=board["revision"])

def summary(job):
    board=job["screenBoard"]
    plan=board["plan"]
    scenes=[]
    source=fingerprint(job["files"]) if job["status"]=="done" else None
    for step,row in zip(plan["scenes"],board["rows"]):
        stale="actual" in row and row["actual"]["source"]!=source
        scenes.append(dict(step,verdict="unverified" if stale else row.get("verdict","unverified"),
                           observation=("이전 소스 · " if stale else "")+row.get("note","")))
    return dict(goal=plan["goal"],decisions=plan["decisions"],assumptions=plan["assumptions"],
                scenes=scenes,origin=board["origin"],early=board["early"],digest=board["digest"])

def handoff(job):
    if not requested(job):
        return []
    if not job.get("screenBoard"):
        return ["## 화면 비교","기준 시안이 저장되지 않아 화면은 미검증입니다."]
    board=job["screenBoard"]
    plan=summary(job)
    lines=["## 시안과 실행 화면 비교",plan["goal"],"설계 · "+plan["decisions"],"가정 · "+plan["assumptions"],
           f"기준 업무 #{board['origin']:03d} · "+("구현 전" if board["early"] else "구현 중")+" · "+board["digest"],
           "화면 판정은 캡처를 대조한 관찰 기록입니다. 소스 검사와 사용자 최초 검수는 별도입니다."]
    for step,row in zip(plan["scenes"],board["rows"]):
        label={"pass":"확인","changes":"수정 필요","unverified":"미검증"}[step["verdict"]]
        lines.extend([f"- {step['title']} · {label}", "  - 조작 · "+step["action"],"  - 기대 · "+step["expected"]])
        if step["observation"]:lines.append("  - 관찰 · "+step["observation"])
        for key,name in (("prototype","시안"),("actual","실행")):
            if key in row:
                f=row[key]
                lines.append(f"  - {name} {f['width']}×{f['height']} · {f['sha256'][:12]}")
        if "actual" in row:lines.append("  - 비교 대상 저장 소스 · "+row["actual"]["source"]+" · "+row["actual"]["origin"])
        for prior in row.get("history",[]):
            lines.append("  - 이전 관찰 · "+prior["verdict"]+" · "+prior["note"])
    if any(s["verdict"]=="changes" for s in plan["scenes"]):
        lines.append("같은 대화에서 수정할 장면과 관찰 내용을 알려 주세요. 수정 후 새 실행 화면을 기준 시안과 다시 비교하세요.")
    return lines

def prepare(office,token,job,work,external,data,event):
    if not requested(job):
        return external,GENERAL if work else ""
    # Follow the selected branch through intervening questions without borrowing another thread's design.
    with office.lock:
        parent=job
        seen=set()
        prior=None
        while parent.get("parent") and parent["parent"] not in seen:
            seen.add(parent["parent"])
            parent=office.jobs.get(parent["parent"]) or {}
            if parent.get("thread")!=job["thread"]:break
            prior=parent.get("screenBoard")
            if prior:
                data["previousScreenObservations"]=summary(parent)
                break
    if not work:
        return external,GENERAL+"\n이 실행에는 시안 저장 도구가 없다. 화면 비교를 미검증으로 표시한다."
    with office.lock:
        if prior and not job.get("screenBoard"):
            # Carry forward the original, never another revision's observed result.
            board=dict(plan=copy.deepcopy(prior["plan"]),origin=prior["origin"],digest=prior["digest"],
                       early=prior["early"],created=prior["created"],revision=0,
                       rows=[dict(prototype=copy.deepcopy(r["prototype"])) if "prototype" in r else {} for r in prior["rows"]])
            job["screenBoard"]=board
            office.save(job)
        if job.get("screenBoard"):
            data["screenBaseline"]=dict(summary(job),html=job["screenBoard"]["plan"]["html"])
            return external,GENERAL+GUIDE
    return Tools(office,token,job,external,event,work),GENERAL+GUIDE

class Tools:
    def __init__(self,office,token,job,external,event,work):
        self.work=work
        self.office,self.token,self.job,self.external,self.event=office,token,job,external,event
        self.specs=list(external.specs if external else [])+[SPEC]
        self.entries=dict(external.entries if external else {})
        self.entries[SPEC["name"]]=(None,{"readOnly":False})
        self.has_references=bool(external and getattr(external,"has_references",external.specs))
        self.closed=False

    def without_support(self):
        # A rejected registration must not silently mark a missing prototype as reviewed.
        return self.external.without_support() if hasattr(self.external,"without_support") else self.external

    def call(self,name,args):
        if name!=SPEC["name"]:
            return self.external.call(name,args)
        try:
            validate(args)
            with self.office.lock:
                job=self.job
                live=self.office.live.get(self.token)
                if self.closed or self.office.halt.is_set() or not live or live["stop"].is_set() or job["status"]!="running":
                    raise ValueError("종료된 작업의 시안을 저장할 수 없습니다.")
                digest=fingerprint(args)
                if job.get("screenBoard"):
                    if job["screenBoard"]["digest"]!=digest:
                        raise ValueError("첫 시안은 이미 보존됐습니다. 구현에서 필요한 변경을 반영하세요.")
                else:
                    job["screenBoard"]=dict(plan=copy.deepcopy(args),origin=job["number"],digest=digest,
                        early=not job.get("firstFileAt"),created=time.time(),revision=0,rows=[{} for _ in args["scenes"]])
                    self.event(job,"화면 기획과 실행 가능한 시안 저장 · "+digest[:12],kind="screenPlan")
                    self.office.save(job)
                    self.work.screen_plan_saved=True
                return dict(text="시안 저장 완료 · "+digest[:12]+" · 구현을 계속하세요. 화면 비교는 아직 미검증입니다.",isError=False)
        except ValueError as exc:
            return dict(text=str(exc),isError=True)

    def close(self):
        self.closed=True
        if self.external:self.external.close()

def png(encoded,width,height):
    if not isinstance(encoded,str) or len(encoded)>4_200_000:
        raise ValueError("화면 파일이 너무 큽니다.")
    raw=base64.b64decode(encoded,validate=True)
    if (not raw.startswith(b"\x89PNG\r\n\x1a\n") or len(raw)<45 or raw[12:16]!=b'IHDR'
            or struct.unpack(">II",raw[16:24])!=(width,height)):
        raise ValueError("화면 크기와 PNG 파일이 일치하지 않습니다.")
    offset=8
    seen=False
    while offset+12<=len(raw):
        size=int.from_bytes(raw[offset:offset+4],"big")
        end=offset+8+size
        if end+4>len(raw) or zlib.crc32(raw[offset+4:end])!=int.from_bytes(raw[end:end+4],"big"):
            break
        kind=raw[offset+4:offset+8]
        seen |= kind==b'IDAT' and size>0
        offset=end+4
        if kind==b'IEND':
            if seen and offset==len(raw):return hashlib.sha256(raw).hexdigest()
            break
    raise ValueError("캡처 파일이 손상됐습니다.")

def request(office,method,p):
    with office.lock:
        job=office.jobs[p["id"]]
        office.require_visible_thread(job["thread"])
        board=job.get("screenBoard")
        if not board:raise ValueError("저장된 화면 기획이 없습니다.")
        index=p.get("index",0)
        if type(index)!=int or not 0<=index<len(board["rows"]):raise ValueError("장면을 다시 선택하세요.")
        row=board["rows"][index]
        done=job["status"]=="done" and bool(job["files"])
        if method=="screenInfo":
            return dict(public(job),**{k:v for k,v in summary(job).items() if k not in ("origin","early")},
                        row=copy.deepcopy(row),ready=done,
                        lastOrigin=next((r["actual"]["origin"] for r in board["rows"] if "actual" in r),""))
        if method=="screenPrototype":
            return dict(html=board["plan"]["html"],digest=board["digest"])
        if p.get("revision")!=board["revision"]:
            raise ValueError("비교 내용이 바뀌었습니다. 다시 열어 확인하세요.")
        if method=="screenStore":
            kind=p.get("kind")
            if kind not in ("prototype","actual") or (kind=="actual" and not done):
                raise ValueError("실행 화면은 소스가 저장되어 완료된 뒤에 기록하세요.")
            w,h=p["width"],p["height"]
            if any(type(v)!=int or not 240<=v<=2400 for v in (w,h)):raise ValueError("화면 크기를 확인하세요.")
            frame=dict(width=w,height=h,sha256=png(p["image"],w,h),image=p["image"],at=time.time())
            if kind=="actual":
                frame["source"]=fingerprint(job["files"])
                origin=text(p.get("origin"),100)
                match=re.fullmatch(r"http://(?:127\.0\.0\.1|localhost):([1-9][0-9]{0,4})",origin)
                if not match or int(match[1])>65535:raise ValueError("로컬 데모의 기본 주소만 저장할 수 있습니다.")
                frame["origin"]=origin
            if row.get("verdict"):
                row.setdefault("history",[]).append(dict(verdict=row.pop("verdict"),note=row.pop("note"),
                    at=row.pop("checkedAt"),prototype=row["prototype"]["sha256"],actual=row["actual"]["sha256"]))
            row[kind]=frame
        elif method=="screenVerdict":
            if not done or not all(k in row for k in ("prototype","actual")):
                raise ValueError("시안과 실행 화면을 모두 저장한 뒤 비교하세요.")
            a,b=row["prototype"],row["actual"]
            if b["source"]!=fingerprint(job["files"]):raise ValueError("소스가 변경됐습니다. 실행 화면을 다시 저장하세요.")
            verdict=p.get("verdict")
            if verdict not in ("pass","changes"):raise ValueError("비교 결과를 선택하세요.")
            if verdict=="pass" and (a["width"],a["height"])!=(b["width"],b["height"]):
                raise ValueError("같은 창 크기에서 다시 비교하세요.")
            note=text(p.get("note"),900)
            if row.get("verdict"):
                row.setdefault("history",[]).append(dict(verdict=row["verdict"],note=row["note"],
                    at=row["checkedAt"],prototype=a["sha256"],actual=b["sha256"]))
            row.update(verdict=verdict,note=note,checkedAt=time.time())
        else:raise ValueError("알 수 없는 화면 비교 요청입니다.")
        board["revision"]+=1
        office.save(job)
        return public(job)
