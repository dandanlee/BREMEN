import ast
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from . import documents, artifact_checks, web_app


# Bound the saved working set, not the amount included in a single model turn.
MAX_FILES = 512
MAX_FILE = 1_048_576
MAX_TOTAL = 4_194_304
IGNORED = {"node_modules", "venv", "Pods", "build", "dist", "vendor", "__pycache__", "coverage",
           "DerivedData", "target", "Library", "keychains"}
EXTENSIONS = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".json", ".html", ".htm",
              ".css", ".scss", ".vue", ".svelte", ".md", ".txt", ".sql", ".yaml", ".yml", ".toml",
              ".ini", ".cfg", ".xml", ".svg", ".swift", ".kt", ".java", ".rs", ".go", ".c",
              ".cpp", ".h", ".hpp", ".sh", ".command", ".rb", ".php", ".dart", ".csv", ".graphql", ".log", ".jsonl", ".ndjson"}
SPECIAL = {"Dockerfile", "Makefile", "LICENSE", "README", ".gitignore"}
PRIVATE = re.compile(r"^(\.env(?:\..*)?|auth\.json|credentials?(?:\..*)?|secrets?(?:\..*)?|"
                     r"id_(?:rsa|dsa|ed25519|ecdsa).*|.*\.(?:key|pem|p12|pfx|mobileprovision))$", re.I)


def safe_path(value):
    if not isinstance(value, str) or not value or len(value) > 250 or "\\" in value or ":" in value or any(ord(c) < 32 for c in value):
        raise ValueError("유효하지 않은 산출물 경로입니다.")
    parts = value.split("/")
    for i, part in enumerate(parts):
        if i == len(parts)-1 and part in {".gitignore", ".env.example"}:
            continue
        if not part or part.startswith(".") or PRIVATE.match(part):
            raise ValueError(f"{value} · 숨김 경로와 인증 파일은 저장할 수 없습니다. 설정 예시는 .env.example에 자리표시자로 작성하세요.")
    return value


def check_tree(files):
    total = 0
    for name, body in files.items():
        safe_path(name)
        if not isinstance(body, str) or "\0" in body:
            raise ValueError("UTF-8 텍스트 파일만 지원합니다.")
        size = len(body.encode("utf-8"))
        if size > MAX_FILE:
            raise ValueError(f"{name} 파일이 {MAX_FILE:,}바이트를 넘습니다.")
        total += size
    conflict = paths_overlap(files)
    if conflict:
        raise ValueError(f"파일 이름 또는 폴더 이름이 겹칩니다. {conflict}")
    if len(files) > MAX_FILES or total > MAX_TOTAL:
        raise ValueError(f"작업 단위 한도는 텍스트 파일 {MAX_FILES}개, 총 {MAX_TOTAL:,}바이트입니다. 필요한 하위 폴더를 선택해 주세요.")


def paths_overlap(paths):
    seen, dirs = set(), set()
    for name in paths:
        key = unicodedata.normalize("NFC", name).casefold()
        parents = {str(p) for p in PurePosixPath(key).parents} - {"."}
        if key in seen or key in dirs or seen & parents:
            return name
        seen.add(key)
        dirs.update(parents)
    return None


def import_sources(paths):
    files, skipped = {}, 0

    def read(p, name):
        nonlocal skipped
        ext = p.suffix.lower()
        if p.is_symlink() or not p.is_file() or (ext not in EXTENSIONS | documents.FORMATS and p.name not in SPECIAL) or PRIVATE.match(p.name):
            skipped += 1
            return
        safe_path(name)
        if ext in documents.FORMATS:
            body = documents.extract(p)
            name += ".txt"
        elif p.stat().st_size > MAX_FILE:
            raise ValueError(f"{name} 파일이 너무 큽니다. 필요한 파일만 선택해 주세요.")
        else:
            try:
                body = p.read_text(encoding="utf-8-sig")
            except UnicodeError:
                skipped += 1
                return
        if name in files:
            raise ValueError(f"서로 다른 원본이 같은 위치를 가리킵니다. {name}")
        files[name] = body
        check_tree(files)

    for raw in paths:
        root = Path(raw)
        if root.is_symlink():
            skipped += 1
        elif root.is_dir():
            prefix = root.name + "/" if len(paths) > 1 else ""
            for base, subdirs, names in os.walk(root):
                subdirs[:] = sorted(n for n in subdirs if not n.startswith(".") and n not in IGNORED and not (Path(base) / n).is_symlink())
                for n in sorted(names):
                    if n.startswith(".") and n not in SPECIAL:
                        skipped += 1
                        continue
                    p = Path(base) / n
                    read(p, prefix + p.relative_to(root).as_posix())
        else:
            read(root, root.name)
    return files, skipped


def merge_edits(current, edits, ownership):
    changed = dict(current)
    seen = set()
    for edit in edits:
        path = safe_path(edit["path"])
        if path in seen or (ownership and path not in ownership):
            raise ValueError(f"중복이거나 담당 범위를 벗어난 파일입니다. {path}")
        seen.add(path)
        if edit["operation"] == "delete":
            if path not in changed:
                raise ValueError(f"삭제할 파일이 없습니다. {path}")
            del changed[path]
        else:
            changed[path] = edit["content"]
    check_tree(changed)
    return changed


def export_zip(path, files, report, artifacts=()):
    check_tree(files)
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for name, body in files.items():
                entry = "project/" + name
                if web_app.shell_for(name, body):
                    entry = zipfile.ZipInfo(entry)
                    entry.create_system = 3
                    entry.external_attr = 0o100700 << 16
                    entry.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(entry, body)
            for item in artifacts:
                z.writestr("artifacts/" + safe_path(item["name"]), base64.b64decode(item["data"], validate=True))
            z.writestr("업무보고.md", web_app.report_note(files) + report)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.duplicates = []

    def handle_starttag(self, tag, attrs):
        ident = dict(attrs).get("id")
        if ident:
            if ident in self.ids:
                self.duplicates.append(ident)
            self.ids.add(ident)


def run_checks(files):
    results = []
    node = shutil.which("node")
    for name, content in files.items():
        ext = PurePosixPath(name).suffix.lower()
        label = {".json": "JSON 파싱", ".py": "Python 구문", ".js": "JavaScript 구문",
                 ".cjs": "JavaScript 구문", ".mjs": "JavaScript 구문", ".html": "HTML 중복 ID",
                 ".htm": "HTML 중복 ID", ".css": "CSS 구분자", ".sql": "SQL 구분자"}.get(ext)
        if ext == ".command":
            label = "Mac 실행 파일 구문"
        if not label:
            continue
        status, detail = "pass", ""
        try:
            if ext == ".command":
                shell = web_app.shell_for(name,content)
                if not shell:
                    status,detail = "skipped","실행 형식을 확인하지 못했습니다. ZIP에 실행 권한을 넣으려면 LF 줄바꿈과 sh, bash 또는 zsh 시작 줄을 사용하세요."
                elif not Path("/bin",shell).is_file():
                    status,detail = "skipped","이 환경에 해당 셸이 없습니다."
                else:
                    # Parse only. Never start a submitted app as part of packaging or preview.
                    args = ["/bin/"+shell] + (["-f"] if shell=="zsh" else []) + ["-n"]
                    proc = subprocess.run(args,input=content,capture_output=True,text=True,timeout=5,env={"PATH":"/usr/bin:/bin"})
                    if proc.returncode:
                        raise ValueError(proc.stderr[:650] or "실행 파일 구문 오류")
                    detail = "구문만 확인했습니다. 앱 시작과 재연결은 별도 확인이 필요합니다."
            elif ext == ".json":
                json.loads(content)
            elif ext in (".css",".sql"):
                artifact_checks.delimiters(content,ext[1:])
            elif ext == ".py":
                ast.parse(content, filename=name)
            elif ext in (".html", ".htm"):
                p = PageParser()
                p.feed(content)
                p.close()
                if p.duplicates:
                    raise ValueError("중복 ID " + ", ".join(p.duplicates[:6]))
            elif node:
                module = ext == ".mjs" or (ext == ".js" and re.search(r"(?m)^\s*(?:export\b|import\s+[^(])", content))
                modes = ["module" if module else "commonjs"]
                if ext==".js":
                    modes.append("commonjs" if module else "module")
                first_error = ""
                for mode in modes:
                    proc = subprocess.run([node,"--input-type="+mode,"--check"],input=content,capture_output=True,text=True,timeout=5)
                    if not proc.returncode:
                        break
                    first_error = first_error or proc.stderr[:650]
                else:
                    raise ValueError(first_error)
            else:
                status, detail = "skipped", "Node.js를 찾을 수 없습니다."
        except (ValueError, SyntaxError, OSError, subprocess.TimeoutExpired) as exc:
            status, detail = "fail", str(exc)[:650]
        results.append(dict(path=name, check=label, status=status, detail=detail))
    return results
