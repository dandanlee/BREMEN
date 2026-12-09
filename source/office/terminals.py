"""Human-operated local pseudo-terminals. Each card owns a process and a PTY."""
import base64
from collections import deque
import fcntl
import os
from pathlib import Path
import pty
import pwd
import select
import signal
import struct
import subprocess
import sys
import termios
import threading
import uuid

from . import accounts


class Terminal:
    def __init__(self, argv, env, cwd, info, output_ready=None, check_submit=None):
        self.info = info
        self.output_ready = output_ready
        self.check_submit = check_submit
        self.input_notice = None
        self.notice_number = 0
        self.eof = False
        self.lock = threading.Lock()
        self.buffer = bytearray()
        self.start = 0
        self.pending = deque()
        self.pending_bytes = 0
        self.input_ready = threading.Condition()
        self.stopped = threading.Event()
        self.master, slave = pty.openpty()
        try:
            self.resize(80, 24)
            os.set_blocking(self.master, False)
            helper = Path(__file__).with_name("tty_child.py")
            self.process = subprocess.Popen(
                [sys.executable, "-B", str(helper), *argv],
                stdin=slave, stdout=slave, stderr=slave, env=env, cwd=cwd,
                start_new_session=True, close_fds=True,
            )
        except Exception:
            os.close(self.master)
            raise
        finally:
            os.close(slave)
        self.reader = threading.Thread(target=self.drain, daemon=True)
        self.writer = threading.Thread(target=self.feed, daemon=True)
        self.reader.start()
        self.writer.start()

    def resize(self, cols, rows):
        width = max(2, min(640, int(cols)))
        height = max(1, min(300, int(rows)))
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", height, width, 0, 0))

    def drain(self):
        try:
            while not self.stopped.is_set():
                if not select.select([self.master], [], [], .2)[0]:
                    continue
                try:
                    chunk = os.read(self.master, 32768)
                except BlockingIOError:
                    continue
                if not chunk:
                    break
                with self.lock:
                    self.buffer.extend(chunk)
                    excess = len(self.buffer) - 1_048_576
                    if excess > 0:
                        del self.buffer[:excess]
                        self.start += excess
                if self.output_ready:
                    self.output_ready()
        except OSError:
            pass  # Closing the slave can signal EOF as EIO.
        finally:
            with self.lock:
                self.eof = True
            if self.output_ready:
                self.output_ready()

    def read(self, cursor):
        with self.lock:
            try:
                flags=termios.tcgetattr(self.master)[3]
                private=bool(flags & termios.ICANON and not flags & termios.ECHO)
            except (OSError,termios.error):
                private=True
            off = max(0, min(len(self.buffer), int(cursor) - self.start))
            data = self.buffer[off:off + 98304]
            more = off + len(data) < len(self.buffer)
            return {**self.info, "cursor": self.start + off + len(data), "reset": cursor < self.start,
                    "inputNotice": self.input_notice, "privateInput": private,
                    "data": base64.b64encode(data).decode(), "more": more,
                    "exit": self.process.poll() if self.eof and not more else None}

    def write(self, data, edit_at=None):
        if self.process.poll() is not None:
            raise ValueError("종료된 터미널입니다.")
        if not isinstance(data, str) or len(data) > 131072:
            raise ValueError("터미널 입력이 너무 큽니다.")
        raw = data.encode()
        with self.input_ready:
            if edit_at is not None:
                with self.lock:
                    stale = edit_at != self.start + len(self.buffer) or self.eof
                if stale or self.pending_bytes or termios.tcgetattr(self.master)[3] & termios.ICANON:
                    raise ValueError("터미널 입력 상태가 바뀌었습니다. 현재 편집할 코드를 다시 선택해 주세요.")
            if self.pending_bytes + len(raw) > 2_097_152:
                return False
            self.pending.append(raw)
            self.pending_bytes += len(raw)
            self.input_ready.notify()
            return True

    def feed(self):
        try:
            while not self.stopped.is_set():
                with self.input_ready:
                    self.input_ready.wait_for(lambda: self.pending or self.stopped.is_set())
                    if self.stopped.is_set():
                        break
                    data = memoryview(self.pending.popleft())
                if self.check_submit and (13 in data or 10 in data):
                    try:
                        self.check_submit()
                    except accounts.SubscriptionError as exc:
                        with self.input_ready:
                            self.pending.clear()
                            self.pending_bytes=0
                        with self.lock:
                            self.notice_number+=1
                            self.input_notice={"number":self.notice_number,"message":str(exc)}
                        if self.output_ready:self.output_ready()
                        continue
                while data and not self.stopped.is_set():
                    if not select.select([], [self.master], [], .2)[1]:
                        continue
                    try:
                        used = os.write(self.master, data)
                    except BlockingIOError:
                        continue
                    with self.input_ready:
                        self.pending_bytes -= used
                    data = data[used:]
        except OSError:
            pass

    def close(self):
        self.stopped.set()
        with self.input_ready:
            self.input_ready.notify_all()
        try:
            if self.process.poll() is None:
                try:
                    foreground = os.tcgetpgrp(self.master)
                    if foreground > 1 and os.getsid(foreground) == self.process.pid:
                        os.killpg(foreground, signal.SIGHUP)
                except OSError:
                    pass
                try:
                    os.killpg(self.process.pid, signal.SIGHUP)
                except ProcessLookupError:
                    pass
                try:
                    self.process.wait(timeout=.5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
        finally:
            self.writer.join(timeout=.4)
            self.reader.join(timeout=.4)
            os.close(self.master)


class TerminalHub:
    def __init__(self, office, notify=None):
        self.office,self.items,self.counter=office,{},0
        self.notify = notify
        self.notice_lock = threading.Lock()
        self.notice_pending = False

    def output_ready(self):
        if self.notify:
            with self.notice_lock:
                if self.notice_pending:
                    return
                self.notice_pending = True
            self.notify()

    def create(self,p):
        kind=p.get("kind","office")
        with self.office.lock:
            profile=self.office.profile(p.get("account") or self.office.settings["provider"])
            if p.get("thread"):
                self.office.conversation(p["thread"])
        cwd=Path(p["cwd"]).expanduser() if p.get("cwd") else self.office.directory/"Workspace"
        if not p.get("cwd"):cwd.mkdir(exist_ok=True)
        if not cwd.is_absolute() or not cwd.is_dir():
            raise ValueError("사용할 작업 폴더를 선택해 주세요.")
        env=dict(os.environ)
        resources=Path(__file__).resolve().parents[1]
        if kind=="office":
            argv=[sys.executable,"-B","-u","-m","office.console","--data",str(self.office.directory),"--account",profile["id"]]
            if p.get("thread"):argv+=["--session",p["thread"]]
            if p.get("project"):argv+=["--project",p["project"]]
            env["PYTHONPATH"]=str(resources)
            label="BREMEN CLI"
        elif kind=="shell":
            shell=pwd.getpwuid(os.getuid()).pw_shell or "/bin/zsh"
            argv=[shell,"-i"]
            label=Path(shell).name
        elif kind=="provider":
            accounts.require_enabled(profile["kind"])
            raise ValueError("구독 한도를 요청마다 확인하도록 브레멘 대화나 BREMEN CLI를 사용해 주세요.")
        else:raise ValueError("터미널 종류를 선택해 주세요.")
        env.update(TERM="xterm-256color",COLORTERM="truecolor",PYTHONUTF8="1",ORCHESTRATOR_DATA_DIR=str(self.office.directory),
                   PATH=str(resources/"bin")+os.pathsep+str(resources)+os.pathsep+env.get("PATH","/usr/bin:/bin"))
        self.counter+=1
        key=uuid.uuid4().hex[:16]
        info=dict(id=key,number=self.counter,kind=kind,title=label,account=profile["label"] if kind!="shell" else "",
                  thread=p.get("thread"),cwd=str(cwd))
        self.items[key]=Terminal(argv,env,cwd,info,self.output_ready)
        return info

    def request(self,method,p):
        if method=="terminalCreate":return self.create(p)
        if method=="terminalPoll":
            with self.notice_lock:
                self.notice_pending = False
            cursors=p.get("cursors",{})
            return [term.read(cursors.get(k,0)) for k,term in self.items.items()]
        term=self.items.get(p["id"])
        if not term:raise ValueError("터미널을 찾을 수 없습니다.")
        if method=="terminalInput":return term.write(p["data"],p.get("editAt"))
        elif method=="terminalResize":term.resize(p["cols"],p["rows"])
        elif method=="terminalClose":
            self.items.pop(p["id"])
            term.close()
        else:raise ValueError("지원되지 않는 터미널 작업입니다.")
        return True

    def close(self):
        for term in self.items.values():term.close()
        self.items.clear()
