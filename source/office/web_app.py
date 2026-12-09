"""Identify pages that need a running service. Inspect saved text only."""
import posixpath
import re
from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit


SHELL = re.compile(r"^#![ \t]*(?:/bin/|/usr/bin/env[ \t]+)(sh|bash|zsh)[ \t]*(?:\n|$)")
REQUEST = re.compile(r"\b(?:fetch|axios(?:\.(?:get|post|put|patch|delete))?|WebSocket|EventSource)\s*\(|\bXMLHttpRequest\b")
LOCAL = re.compile(r"""['"` ](?:\.?/|\.\./)*(?:api(?:/|['"`?])|(?:https?|wss?)://(?:127\.0\.0\.1|localhost)\b)""")
SERVER = re.compile(r"\b(?:HTTPServer|ThreadingHTTPServer|BaseHTTPRequestHandler|Flask|FastAPI|express|createServer|uvicorn|Django)\b")
LANGUAGES = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}
IMPORT = re.compile(r"""\b(?:from\s*|import\s*(?:\(\s*)?)['"](\.{0,2}/[^'"\n]+)['"]""")


def shell_for(path, body):
    if not path.lower().endswith(".command") or "\r" in body:
        return None
    match = SHELL.match(body)
    return match.group(1) if match else None


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sources = []
        self.scripts = []
        self.inline = False
        self.posts = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            src = attrs.get("src")
            self.inline = not src
            if src:
                self.sources.append(src)
        if tag == "form" and (attrs.get("method") or "").lower() == "post":
            action = attrs.get("action") or ""
            self.posts |= not (action.startswith("//") or re.match(r"^[a-zA-Z][\w+.-]*:", action))

    def handle_endtag(self, tag):
        if tag == "script":
            self.inline = False

    def handle_data(self, data):
        if self.inline:
            self.scripts.append(data)


def needs_service(path, files):
    page = Page()
    try:
        page.feed(files[path])
        page.close()
    except (ValueError, AssertionError):
        return False
    if page.posts:
        return True
    scripts = list(page.scripts)
    pending = [(path, raw) for raw in page.sources]
    pending.extend((path, raw) for code in page.scripts for raw in IMPORT.findall(code))
    seen = set()
    while pending:
        parent, raw = pending.pop()
        try:
            url = urlsplit(raw)
        except ValueError:
            continue
        if url.scheme or url.netloc:
            continue
        name = unquote(url.path)
        target = posixpath.normpath(posixpath.join(posixpath.dirname(parent), name)).lstrip("/")
        # Static directories are frequently mounted at the web root.
        matches = [target] if target in files else [k for k in files if name.startswith("/") and k.endswith(name)]
        for key in matches:
            if key in seen:
                continue
            seen.add(key)
            scripts.append(files[key])
            pending.extend((key, dep) for dep in IMPORT.findall(files[key]))
    code = "\n".join(scripts)
    if not REQUEST.search(code):
        return False
    if LOCAL.search(code):
        return True
    return any(PurePosixPath(k).suffix.lower() in LANGUAGES | {".py"} and SERVER.search(v)
               for k,v in files.items())


def guide(files):
    commands = sorted(k for k,v in files.items() if shell_for(k,v))
    docs = sorted((k for k in files if PurePosixPath(k).name.lower() in ("readme", "readme.md", "readme.txt")),
                  key=lambda k:(k.count("/"), k))
    return dict(commands=commands, guides=docs)


def report_note(files):
    if not any(needs_service(k,files) for k in files if k.lower().endswith((".html",".htm"))):
        return ""
    info = guide(files)
    lines = ["## 로컬 앱 열기", "",
             "저장된 화면에서 서버 요청을 발견했습니다. HTML만 열면 일부 기능이 연결되지 않을 수 있습니다.",
             "압축을 풀고 project 폴더의 안내와 코드를 확인한 뒤 앱을 시작하세요. 실행 중 표시되는 주소를 사용하세요.",
             "연결이 끊기면 실행 창을 확인하고 다시 접속하세요. 저장이나 발송을 반복하기 전에 기존 이력을 확인하세요.",
             "다시 연결한 뒤 같은 화면에서 입력이 남았는지, 저장 결과와 경고가 맞는지, 이력이 중복되지 않았는지 확인하세요.",
             "이 안내는 파일을 읽어 작성했습니다. 실제 실행과 재연결은 별도로 확인하세요."]
    if not info["guides"] and not info["commands"]:
        lines.append("README와 인식 가능한 Mac 실행 파일을 찾지 못했습니다. 실행 방법을 확인한 뒤 사용하세요.")
    for label, names in [("사용 안내", info["guides"]), ("Mac 실행 파일 후보", info["commands"])]:
        if names:
            lines.extend(["", "### "+label, ""] + ["    project/"+name for name in names])
    return "\n".join(lines)+"\n\n"
