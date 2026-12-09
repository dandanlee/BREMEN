"""Read portable skill instructions and retain only local, text-based reference material."""
import ast
import hashlib
import json
import os
import re
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath

from .files import PRIVATE, safe_path


MAIN_LIMIT = 128_000
REFERENCE_LIMIT = 96_000
REFERENCE_EXTENSIONS = {".md", ".txt", ".csv", ".json", ".yaml", ".yml", ".html", ".css", ".sql", ".xml", ".toml"}
MAX_SELECTION = 12


def metadata(text):
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("SKILL.md 맨 위에 name과 description이 있는 YAML 머리말이 필요합니다.")
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() in ("---", "...")), None)
    if end is None:
        raise ValueError("SKILL.md의 YAML 머리말이 닫히지 않았습니다.")
    fields = {}
    for i, line in enumerate(lines[1:end], 1):
        match = re.match(r"^(name|description):\s*(.*?)\s*$", line)
        if not match:
            continue
        key, scalar = match.groups()
        more = []
        for following in lines[i+1:end]:
            if following and not following[0].isspace():
                break
            more.append(following.strip())
        if re.fullmatch(r"[>|][-+]?|", scalar):
            value = " ".join(more)
        else:
            value = " ".join([scalar, *more]).strip()
            if value.startswith("'") and value.endswith("'"):
                value = value[1:-1].replace("''", "'")
            elif value.startswith('"') and value.endswith('"'):
                try:
                    value = ast.literal_eval(value)
                except (ValueError, SyntaxError):
                    value = value[1:-1]
        fields[key] = " ".join(value.split())
    name = unicodedata.normalize("NFC", fields.get("name", "")).strip()
    description = fields.get("description", "").strip()
    if not re.fullmatch(r"[\w][\w .-]{0,79}", name) or not description:
        raise ValueError("스킬의 name과 description을 확인해 주세요.")
    return {"id": re.sub(r"\s+", "-", name.casefold()), "name": name, "description": description[:1200]}, "\n".join(lines[end+1:]).strip()


def written_skill(name, description, instructions):
    if not all(isinstance(v,str) and v.strip() for v in (name,description,instructions)):
        raise ValueError("스킬 이름, 용도와 수행 지침을 모두 입력해 주세요.")
    if len(instructions.encode())>MAIN_LIMIT or len(description)>1200:
        raise ValueError("스킬 설명은 1,200자, 수행 지침은 128KB 이내로 입력해 주세요.")
    front="---\nname: "+json.dumps(name,ensure_ascii=False)+"\ndescription: "+json.dumps(description,ensure_ascii=False)+"\n---\n"
    spec,body=metadata(front+instructions)
    return dict(spec,instructions=body,references={},omitted=0)


EDIT_FIELDS = ("name", "description", "instructions", "references")


def editable_skill(spec):
    fields = {key: spec[key] for key in EDIT_FIELDS}
    stamp = hashlib.sha256(json.dumps(fields, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {**fields, "revision": stamp}


def edited_fields(spec, change):
    if change.get("revision") != editable_skill(spec)["revision"]:
        raise ValueError("스킬이 변경되었습니다. 다시 열어 최신 내용을 확인해 주세요.")
    if not all(isinstance(change.get(k), str) and change[k].strip() for k in EDIT_FIELDS[:3]):
        raise ValueError("스킬 이름, 용도와 수행 지침을 모두 입력해 주세요.")
    name, description, instructions = (change[k].strip() for k in EDIT_FIELDS[:3])
    if len(name) > 80 or any(ord(c) < 32 for c in name):
        raise ValueError("스킬 이름은 한 줄, 80자 이내로 입력해 주세요.")
    if len(description) > 1200 or len(instructions.encode()) > MAIN_LIMIT:
        raise ValueError("용도는 1,200자, 수행 지침은 128KB 이내로 입력해 주세요.")
    refs = change.get("references")
    if not isinstance(refs, dict) or refs.keys() != spec["references"].keys() or not all(isinstance(v, str) for v in refs.values()):
        raise ValueError("참고 자료 목록이 변경되었습니다. 스킬을 다시 열어 주세요.")
    if sum(len(v.encode()) for v in refs.values()) > REFERENCE_LIMIT:
        raise ValueError("참고 자료는 합계 96KB 이내로 입력해 주세요.")
    return dict(name=name, description=description, instructions=instructions, references=dict(refs))


def reference_path(name, links):
    p = PurePosixPath(name)
    try:
        safe_path(name)
    except ValueError:
        return False
    return (p.suffix.lower() in REFERENCE_EXTENSIONS and not PRIVATE.match(p.name)
            and (name in links or p.parts[0] in ("references", "assets", "templates", "docs")))


def decode(raw):
    value = raw.decode("utf-8-sig")
    if "\x00" in value:
        raise ValueError("텍스트 자료만 불러올 수 있습니다.")
    return value


def read_skill(path):
    path = Path(path)
    references, skipped = {}, 0
    total = 0

    def linked_files(raw):
        text = decode(raw)
        paths = re.findall(r"\]\((?:<([^>]+)>|([^\s)]+))\)|\x60([^\x60\n]+)\x60", text)
        result = set()
        for parts in paths:
            name = next((s for s in parts if s), "").split("#", 1)[0]
            if name.startswith("./"):
                name = name[2:]
            if name and reference_path(name, {name}):
                result.add(name)
        return result

    def add_reference(name, size, read):
        nonlocal skipped, total
        if not reference_path(name, links) or size > REFERENCE_LIMIT-total or len(references) >= 40:
            skipped += 1
            return
        try:
            raw = read()
            if len(raw) > REFERENCE_LIMIT-total:
                skipped += 1
                return
            references[name] = decode(raw)
            total += len(raw)
        except (OSError, UnicodeError, ValueError):
            skipped += 1

    try:
        if path.is_file() and path.suffix.lower() in (".zip", ".skill"):
            with zipfile.ZipFile(path) as z:
                entries = [v for v in z.infolist() if not v.is_dir() and not v.filename.startswith("__MACOSX/")]
                main = [v for v in entries if PurePosixPath(v.filename).name == "SKILL.md"]
                if len(main) != 1 or main[0].file_size > MAIN_LIMIT:
                    raise ValueError("패키지에 128KB 이하의 SKILL.md 한 개가 필요합니다.")
                entry = main[0]
                safe_path(entry.filename)
                prefix = entry.filename[:-len("SKILL.md")]
                raw = z.read(entry)
                links = linked_files(raw)
                for v in sorted(entries, key=lambda item: item.filename):
                    if v is not entry and v.filename.startswith(prefix):
                        add_reference(v.filename[len(prefix):], v.file_size, lambda: z.read(v))
        else:
            main = path / "SKILL.md" if path.is_dir() else path
            if main.name != "SKILL.md" or not main.is_file() or main.stat().st_size > MAIN_LIMIT:
                raise ValueError("SKILL.md, 해당 스킬 폴더 또는 스킬 ZIP을 선택해 주세요.")
            root = main.parent.resolve()
            if main.is_symlink() and main.resolve().parent != root:
                raise ValueError("스킬 폴더 안의 SKILL.md를 선택해 주세요.")
            raw = main.read_bytes()
            links = linked_files(raw)
            # Selecting a standalone document grants access to its named references,
            # even when it sits alongside unrelated files in Downloads.
            if not path.is_dir():
                for name in sorted(links):
                    ref = root / name
                    if ref.resolve() == ref and ref.is_file():
                        add_reference(name, ref.stat().st_size, ref.read_bytes)
                    else:
                        skipped += 1
            for base, dirs, names in (os.walk(root, followlinks=False) if path.is_dir() else ()):
                here = Path(base)
                if here == root:
                    skipped += int("scripts" in dirs)
                    dirs[:] = sorted(d for d in dirs if d in ("references", "assets", "templates", "docs"))
                dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (here / d).is_symlink())
                for n in sorted(names):
                    p = here / n
                    if p == root / "SKILL.md" or n.startswith(".") or p.is_symlink() or not p.is_file():
                        continue
                    add_reference(p.relative_to(root).as_posix(), p.stat().st_size, p.read_bytes)
        if len(raw) > MAIN_LIMIT:
            raise ValueError("SKILL.md 본문은 128KB까지 지원합니다.")
        spec, body = metadata(decode(raw))
        if not body:
            raise ValueError("SKILL.md에 수행 지침을 작성해 주세요.")
    except (OSError, UnicodeError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError("스킬 파일을 읽을 수 없습니다. UTF-8 또는 ZIP 형식을 확인해 주세요.") from exc
    spec.update(instructions=body, references=references, omitted=skipped)
    return spec


def discover():
    home = Path.home()
    codex = Path(os.environ.get("CODEX_HOME") or (home / ".codex"))
    dirs = ((home / ".agents/skills", "개인 스킬"), (codex / "skills", "Codex 스킬"),
            (Path("/etc/codex/skills"), "공용 스킬"))
    candidates = []
    for root, origin in dirs:
        for pattern in ("*/SKILL.md", ".system/*/SKILL.md"):
            candidates.extend((p, origin) for p in root.glob(pattern))
    cache = codex / "plugins/cache"
    candidates.extend((p, "설치된 플러그인") for p in cache.glob("*/*/*/skills/*/SKILL.md"))
    # Multiple installed versions of a plugin can expose the same skill.
    found, seen = {}, set()
    for main, origin in sorted(candidates, key=lambda item: str(item[0]), reverse=True):
        try:
            if not main.is_file() or main.stat().st_size > MAIN_LIMIT:
                continue
            with main.open("r", encoding="utf-8-sig") as f:
                spec, _ = metadata(f.read(16000))
        except (OSError, UnicodeError, ValueError):
            continue
        family = (origin, str(main.parent.parent.parent.parent) if origin == "설치된 플러그인" else "", spec["id"])
        if family in seen:
            continue
        seen.add(family)
        token = hashlib.sha256(str(main).encode()).hexdigest()[:24]
        found[token] = (main, {**spec, "token": token, "origin": origin})
    return found


def public_skill(skill):
    return {k: skill[k] for k in ("id", "name", "description", "group", "omitted")} | {"referenceCount": len(skill["references"])}
