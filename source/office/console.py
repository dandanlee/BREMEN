"""One local office for desktop chats, desktop consoles and terminal clients."""
import argparse
import base64
import json
import os
from pathlib import Path
import shlex
import socket
import socketserver
import subprocess
import sys
import threading
import time
import uuid

from .accounts import SubscriptionError


HELP = """GPT는 일반 질문과 개발 요청을 같은 구독 연결에서 처리합니다.
new [--screens off|on] [--review off|on|final] [--support off|auto] [--worker auto|development|operations|document|team] [--account ID] [--project ID] [--reference 파일명] [--web auto|on|off] 업무  ·  새 병렬 세션
send 세션ID [--worker auto|development|operations|document|original|team] [--reference 파일명] 업무  ·  같은 세션에 후속 요청
sessions  ·  세션과 현재 업무 목록
use 세션ID  ·  세션 전환
accounts / usage / projects  ·  계정, 구독 사용량, 프로젝트
departments / mcp  ·  담당 부서와 등록한 외부 서버 ID
new --assignee 부서ID [--mcp 서버ID | --no-mcp] 업무  ·  담당과 외부 도구 지정
send 세션ID --independent 업무  ·  같은 계정으로 이전 판단을 분리해 읽기 전용 검토
new --mode ideas --account codex --compare claude 업무  ·  각 구독에서 독립 답변 받기. --compare를 반복해 대상 추가
choose 업무ID  ·  비교 답변 한 개를 채택하고 같은 세션에서 이어가기
new --mode ideas --account codex --debate claude 업무  ·  이번 요청만 두 구독으로 익명 평가 (요청·자료 공유, 기본 6회, 코드 작성 시 상대가 최종 검토)
new --mode development --account codex --review-account claude 업무  ·  토론 없이 상대에게 조건·최종 소스 공유 및 교차 검토
new --format pptx --ppt-designer 구성원ID 업무  ·  PPT 디자인 담당 지정
status 업무ID  ·  진행 상황과 결과
save 업무ID 파일명 [저장경로]  ·  완성한 아티팩트 저장
follow 업무ID  ·  터미널에서 완료까지 보기
pause / resume / cancel 업무ID  ·  업무 제어
approve 업무ID 단계ID 승인ID  ·  검토한 단계 승인
revise 업무ID 단계ID 승인ID 수정의견  ·  작성자에게 보완 요청
login 계정ID  ·  터미널에서 공식 CLI 로그인
help / exit"""
TERMINAL = {"done","failed","blocked","paused","cancelled","awaiting"}


def interactive_reader():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return input
    # Keep the editor and its character-width tables available in a clean macOS Python.
    sys.path.insert(0,str(Path(__file__).parent/"vendor/terminal-input.zip"))
    from prompt_toolkit import PromptSession
    from prompt_toolkit.filters import has_selection
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.styles import Style
    keys=KeyBindings()

    @keys.add("delete",filter=has_selection)
    @keys.add("backspace",filter=has_selection)
    def remove_range(event):
        event.current_buffer.cut_selection()

    @keys.add("enter")
    def send(event):
        event.current_buffer.validate_and_handle()

    @keys.add("escape","enter")
    def newline(event):
        event.current_buffer.insert_text("\n")

    session=PromptSession(multiline=True,mouse_support=True,key_bindings=keys,
                          style=Style.from_dict({"selected-text":"bg:#365570 #ffffff"}))
    return session.prompt


def execute(bridge, argv, context=None):
    office = bridge.office
    ctx = context or {}
    if not argv or len(argv)>1500:
        raise ValueError("help로 사용 가능한 명령을 확인해 주세요.")
    cmd, args = argv[0].lstrip("/").lower(), list(argv[1:])
    if cmd == "help":
        return {"text":HELP}
    if cmd in ("departments","mcp"):
        state=office.snapshot()
        rows=state["departments"] if cmd=="departments" else state["mcpServers"]
        return dict(rows=rows,text="\n".join(r["id"]+"  "+r["name"] for r in rows) or "등록된 항목이 없습니다.")
    if cmd in ("accounts","usage","sessions","projects"):
        bridge.refresh()
        state = office.snapshot()
        if cmd in ("accounts","usage"):
            rows = state["profiles"]
            lines = []
            for p in rows:
                h, u = p["health"],p["usage"]
                windows = h.get("windows",[])
                remaining = ", ".join(f"{w['label']} {w['period']} 잔여 {w['remaining']:g}%"+
                                      (f" ({time.strftime('%m-%d %H:%M',time.localtime(w['resets']))} 갱신)" if w.get("resets") else "")
                                      if not w.get("resets") or w["resets"]>time.time() else f"{w['label']} {w['period']} 갱신 확인 중"
                                      for w in windows) or "잔여 한도 수치 없음"
                plan = " · "+h["plan"] if h.get("plan") else ""
                if h.get("billingNote"):remaining+=" · "+h["billingNote"]
                lines.append(f"{p['id']}  {p['label']}{plan}  {h.get('state','조회 중')}  입력 {u['input']:,} / 출력 {u['output']:,}  {remaining}")
        elif cmd == "sessions":
            rows = state["threads"]
            lines = [f"{t['id']}  {t['channel'].upper()}  {t['profileId']}  {t['status']}  #{t['number']} {t['title']}  job={t['latest']}" for t in rows]
        else:
            rows = state["projects"]
            lines = [f"{p['id']}  {p['name']}" for p in rows]
        return {"text":"\n".join(lines) or "표시할 항목이 없습니다.","rows":rows}
    if cmd == "use":
        if len(args)!=1:
            raise ValueError("use 세션ID")
        c = office.conversation(args[0])
        return dict(thread=c["id"],text=c["title"])
    if cmd in ("status","pause","resume","cancel","save","approve","revise","choose"):
        if cmd == "revise" and len(args) < 4:
            raise ValueError("revise 업무ID 단계ID 승인ID 수정의견")
        if cmd == "approve" and len(args) != 3:
            raise ValueError("approve 업무ID 단계ID 승인ID")
        if cmd not in ("approve", "revise") and len(args) != (2 if cmd == "save" else 1):
            raise ValueError("save 업무ID 파일명 [저장경로]" if cmd=="save" else cmd+" 업무ID")
        with office.lock:
            target = args[0].lstrip("#")
            if target not in office.jobs and target.isdigit():
                target = next((j["id"] for j in office.jobs.values() if j["number"]==int(target)),target)
            if target not in office.jobs:
                raise ValueError("업무 ID를 확인해 주세요.")
            if cmd=="choose":
                job=office.jobs[target]
                if not job.get("flow",{}).get("comparison"):
                    raise ValueError("답변 비교의 업무 ID를 선택해 주세요.")
                bridge.request("selectAnswer",dict(thread=job["thread"],job=target))
                return dict(thread=job["thread"],text=f"선택한 답변 #{job['number']}")
            if cmd=="save":
                return {"artifact":bridge.request("artifactData",{"id":target,"name":args[1]})}
            if cmd in ("approve", "revise"):
                office.control(target, "approve" if cmd == "approve" else "requestChanges",
                              " ".join(args[3:]), stage_id=args[1], approval_id=args[2])
            elif cmd!="status":
                office.control(target,cmd)
            d=office.detail(target)
        events=d["events"][-16:]
        progress="업무 배정을 기다리고 있습니다."
        for stage in d["stages"]:
            if stage["state"]=="running":
                progress=stage["title"]+(" · 검토 중" if stage["phase"]=="reviewer" else " · 작성 중")
                break
        lines = [f"#{d['number']} {d['status']} · {d['command']}",d["result"] or d["error"] or progress]
        metrics = d.get("metrics") or {}
        if "executionSeconds" in metrics and d["status"] in TERMINAL:
            times = [f"{label} {metrics[key]}초" for key, label in (
                ("firstCallSeconds","첫 호출"), ("firstFileSeconds","첫 파일"), ("executionSeconds","실행"),
                ("waitingSeconds","대기"), ("unknownSeconds","확인 불가")) if key in metrics]
            lines.append(" · ".join(times))
            lines.append(f"모델 호출 {metrics['modelCalls']}회 · 단계 재실행 {metrics['retries']}회 · 사용자 조작 {metrics['userActions']}회")
            if metrics["savedChanges"]:
                lines.append(f"저장한 초안 변경 {metrics['savedChanges']}개")
        for stage in d["stages"]:
            if stage["state"] == "approval":
                gate = stage["approval"]
                description = ", ".join(gate["files"]) or stage["draft"].get("summary") or stage["brief"]
                lines.append(f"  {stage['title']} · {gate['reason']} · {description} · /approve {d['number']} {stage['id']} {gate['id']}")
        for item in d.get("artifacts",[]):
            lines.append(f"  {item['name']} ({item['size']:,} B)  ·  /save {d['number']} {shlex.quote(item['name'])}")
        if d.get("handoffName"):
            lines.append(f"  개발 인계 기록 · /save {d['number']} {d['handoffName']}")
        return dict(job=target,status=d["status"],thread=d["thread"],events=events,metrics=metrics,artifacts=d.get("artifacts",[]),text="\n".join(lines))
    if cmd not in ("new","send"):
        raise ValueError("알 수 없는 명령입니다. help로 명령을 확인해 주세요.")
    params = {"project":ctx.get("project"),"account":ctx.get("account"),"searchMode":ctx.get("searchMode","auto"),
              "channel":"cli","skills":ctx.get("skills",[]),"attachment":ctx.get("attachment"),
              "messageId":ctx.get("messageId") or uuid.uuid4().hex}
    if cmd=="send":
        if not args:
            raise ValueError("send 세션ID 요청")
        params["thread"] = args.pop(0)
        params["project"] = None
    flags={"--scope":"scope","--screens":"screenPlan","--review":"milestoneReview","--support":"support","--account":"account","--worker":"worker","--project":"project","--web":"searchMode","--format":"artifactFormat","--reference":"projectFiles","--assignee":"assignee","--mcp":"mcpServers","--ppt-designer":"pptDesigner"}
    flags.update({"--mode":"mode","--compare":"compareAccounts","--debate":"debateAccount","--review-account":"reviewAccount"})
    while args and (args[0] in flags or args[0] in ("--no-mcp","--independent")):
        if args[0]=="--independent":
            params["isolatedReview"]=True
            args.pop(0)
            continue
        if args[0]=="--no-mcp":
            params["mcpServers"]=[]
            args.pop(0)
            continue
        if len(args)<2:
            raise ValueError("옵션에 값을 지정해 주세요.")
        flag,value=args[:2]
        if flag in ("--reference","--mcp","--compare"):
            params.setdefault(flags[flag],[]).append(value)
        else:
            params[flags[flag]]=value
        del args[:2]
    params["command"]=" ".join(args)
    row=bridge.request("primarySend",params)
    text=f"접수됨  session={row['thread']}  job={row['job']}"
    if params.get("compareAccounts"):
        with office.lock:
            group=[j for j in office.chat_turns(row["thread"]) if j.get("flow",{}).get("batch")==row["job"]]
            text+="".join(f"\n{j['profileLabel']}  /status {j['number']}  /choose {j['number']}" for j in group)
    return {**row,"text":text}


class OfficeServer:
    def __init__(self, directory, bridge):
        self.path, self.server = Path(directory)/"office.sock", None
        self.bridge = bridge

    def start(self):
        bridge=self.bridge
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.request.settimeout(20)
                try:
                    # Read complete frames. Reject an oversized command explicitly instead of
                    # parsing (or even executing) a valid prefix with a missing tail.
                    line=self.rfile.readline(16*1024*1024+1)
                    if len(line)>16*1024*1024:
                        raise ValueError("명령 전송 용량 16MiB를 넘었습니다. 큰 자료는 파일로 첨부해 주세요.")
                    p=json.loads(line)
                    if not isinstance(p,dict) or not isinstance(p.get("argv"),list) or not all(isinstance(a,str) for a in p["argv"]):
                        raise ValueError("명령 형식을 확인해 주세요.")
                    if p["argv"][:1]==["login"] and len(p["argv"])==2:
                        login=bridge.request("profileLogin",{"account":p["argv"][1]})
                        out={"text":"브라우저에서 계정을 연결한 뒤 브레멘에서 크레딧 차단을 확인해 주세요."} if login is True else {"loginFile":login}
                    else:
                        out=execute(bridge,p["argv"])
                except (ValueError,KeyError,TypeError,OSError,SubscriptionError) as exc:
                    out={"error":str(exc)}
                self.wfile.write(json.dumps(out,ensure_ascii=False).encode()+b"\n")
        class Server(socketserver.ThreadingUnixStreamServer):
            daemon_threads=True
        if self.path.is_socket():
            self.path.unlink()
        self.server=Server(str(self.path),Handler)
        self.path.chmod(0o600)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            if self.path.is_socket():
                self.path.unlink()


def call(path, argv):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(22)
        client.connect(str(path))
        client.sendall(json.dumps({"argv":argv},ensure_ascii=False).encode()+b"\n")
        with client.makefile("rb") as f:
            value=json.load(f)
    if value.get("error"):
        raise ValueError(value["error"])
    return value


def main():
    parser = argparse.ArgumentParser(description="BREMEN 로컬 CLI",epilog=HELP,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json",action="store_true",help="한 명령의 결과를 JSON으로 출력")
    parser.add_argument("--data",type=Path,default=Path(os.environ.get("ORCHESTRATOR_DATA_DIR") or Path.home()/"Library/Application Support/OrchestratorOffice"))
    parser.add_argument("--session",help="대화형 CLI에서 이어갈 세션 ID")
    parser.add_argument("--account",help="새 업무의 기본 계정 ID")
    parser.add_argument("--project",help="새 업무의 기본 프로젝트 ID")
    parser.add_argument("args",nargs=argparse.REMAINDER)
    opt=parser.parse_args()
    if opt.args in (["help"],["--help"]):
        print(HELP)
        return 0
    path=opt.data/"office.sock"
    def connect():
        try:
            call(path,["help"])
            return
        except (FileNotFoundError,ConnectionRefusedError):
            base=Path(__file__).resolve()
            bundle=next((p for p in base.parents if p.suffix==".app"),base.parents[1]/"BREMEN.app")
            if not bundle.is_dir() or opt.data!=Path.home()/"Library/Application Support/OrchestratorOffice":
                raise ValueError("해당 데이터 폴더의 BREMEN.app을 열어 주세요.")
            subprocess.run(["/usr/bin/open","-g",str(bundle)],check=True)
            for _ in range(60):
                try:
                    call(path,["help"])
                    return
                except (FileNotFoundError,ConnectionRefusedError):
                    time.sleep(.25)
            raise ValueError("로컬 사무실에 연결하지 못했습니다.")

    def run(argv):
        argv=list(argv)
        argv[0]=argv[0].lstrip("/")
        if argv[0]=="save":
            if len(argv) not in (3,4):
                raise ValueError("save 업무ID 파일명 [저장경로]")
            item=call(path,argv[:3])["artifact"]
            target=Path(argv[3]).expanduser() if len(argv)==4 else Path(item["name"])
            if target.is_dir():
                target=target/item["name"]
            content=base64.b64decode(item["data"],validate=True)
            with target.open("xb") as f:
                try:
                    f.write(content)
                except OSError:
                    target.unlink(missing_ok=True)
                    raise
            saved={"path":str(target.resolve()),"text":"저장했습니다. "+str(target)}
            print(json.dumps(saved,ensure_ascii=False) if opt.json else saved["text"])
            return saved
        if argv[0]=="new":
            for flag,value in (("--account",opt.account),("--project",opt.project)):
                if value and flag not in argv[1:]:
                    argv[1:1]=[flag,value]
        if argv[0].lstrip("/")=="follow" and len(argv)==2:
            last=""
            while True:
                value=call(path,["status",argv[1]])
                line=value["text"]
                if line!=last:
                    print(json.dumps(value,ensure_ascii=False) if opt.json else line,flush=True)
                    last=line
                if value["status"] in TERMINAL:
                    return value
                time.sleep(1)
        value=call(path,argv)
        if value.get("loginFile"):
            subprocess.run([value["loginFile"]],check=True)
        else:
            print(json.dumps(value,ensure_ascii=False) if opt.json else value["text"])
        return value
    try:
        connect()
        if opt.args:
            v=run(opt.args)
            return 1 if v.get("status") in ("failed","blocked","cancelled") else 0
        thread=call(path,["use",opt.session])["thread"] if opt.session else None
        read_command=interactive_reader()
        print("BREMEN CLI · /help 명령 목록 · /new 새 업무")
        while True:
            line=read_command("bremen"+(" "+thread[:6] if thread else "")+" › ")
            if line.strip() in ("exit","/exit","quit"):
                break
            if not line.strip():
                continue
            try:
                args=shlex.split(line)
                natural=args[0].lstrip("/") not in ("new","send","use","help","sessions","projects","usage","accounts","login","status","follow","save","pause","resume","cancel","approve","revise")
                if natural:
                    args=(["send",thread] if thread else ["new"])+[line]
                result=run(args)
                if result.get("thread"):
                    thread=result["thread"]
                if natural and result.get("job"):
                    run(["follow",result["job"]])
            except KeyboardInterrupt:
                print("\n출력 대기를 종료했습니다.")
            except (OSError,ValueError) as exc:
                print(str(exc),file=sys.stderr)
        return 0
    except (EOFError,KeyboardInterrupt):
        return 0
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        print(str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
