"""Extract labelled passages from common Mac project attachments."""
from . import document_xml
import json
import re
import subprocess
import zipfile
import sys
from pathlib import Path
from xml.etree import ElementTree as ET


FORMATS = {".pdf", ".docx", ".pptx", ".xlsx"}
MAX_INPUT = 25_000_000
MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def native_helper(pdf=False):
    base = Path(__file__).resolve()
    relative = Path("Helpers/BremenPDF" if pdf else "MacOS/OrchestratorOffice")
    options = [base.parents[2]/relative,base.parents[1]/"BREMEN.app/Contents"/relative,
               base.parents[1]/"Orchestrator.app/Contents"/relative]
    helper = next((p for p in options if p.is_file()), None)
    if not helper and pdf and sys.platform=="win32":
        raise ValueError("Windows에서는 PDF를 직접 처리할 수 없습니다. Word 또는 텍스트 파일을 사용해 주세요.")
    if not helper:
        raise ValueError("파일 처리에 필요한 BREMEN.app을 찾을 수 없습니다.")
    return helper


def pdf_text(path):
    proc = subprocess.run([str(native_helper(pdf=True)), "--pdf-text", str(path)], capture_output=True, timeout=35)
    if proc.returncode:
        raise ValueError(proc.stderr.decode("utf-8", "replace").strip()[-220:] or "PDF 텍스트를 읽을 수 없습니다.")
    pages = json.loads(proc.stdout)
    return "\n".join(f"[[페이지 {i}]]\n{s.strip()}" for i, s in enumerate(pages, 1) if s.strip())


def text_nodes(element, tag):
    return "".join(node.text or "" for node in element.iter() if node.tag.rsplit("}", 1)[-1] == tag)


def office_text(path):
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if (len(members) > 6000 or sum(v.file_size for v in members) > 85_000_000
                or any(v.flag_bits & 1 for v in members)):
            raise ValueError("암호화되었거나 압축 해제 한도를 넘는 문서입니다.")

        def xml(name):
            info = archive.getinfo(name)
            if info.file_size > 14_000_000:
                raise ValueError("문서 본문이 너무 큽니다.")
            content = archive.read(info)
            if b"<!DOCTYPE" in content.upper():
                raise ValueError("지원하지 않는 문서 XML입니다.")
            return document_xml.tree(content)

        ext = path.suffix.lower()
        if ext == ".docx":
            return "\n".join(text_nodes(p, "t") for p in xml("word/document.xml").iterfind(".//{*}p"))
        if ext == ".pptx":
            targets = {r.get("Id"): r.get("Target", "") for r in xml("ppt/_rels/presentation.xml.rels")}
            order = [targets.get(s.get(REL+"id"), "") for s in xml("ppt/presentation.xml").iterfind(".//{*}sldId")]
            slides = [n.lstrip("/") if n.startswith("/") else "ppt/"+n for n in order]
            return "\n".join(f"[[슬라이드 {i}]]\n" + "\n".join(text_nodes(p, "t")
                             for p in xml(name).iterfind(".//{*}p")) for i, name in enumerate(slides, 1)
                             if re.fullmatch(r"ppt/slides/[\w.-]+\.xml", name))
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = [text_nodes(v, "t") for v in xml("xl/sharedStrings.xml")]
        targets = {r.get("Id"): r.get("Target", "") for r in xml("xl/_rels/workbook.xml.rels")}
        output = []
        for sheet in xml("xl/workbook.xml").iter(MAIN+"sheet"):
            target = targets.get(sheet.get(REL+"id"), "")
            target = target.lstrip("/") if target.startswith("/") else "xl/" + target
            if not re.fullmatch(r"xl/worksheets/[\w.-]+\.xml", target):
                continue
            output.append("[[시트 " + sheet.get("name", "") + "]]")
            for row in xml(target).iter(MAIN+"row"):
                cells = []
                for cell in row.findall(MAIN+"c"):
                    val = cell.findtext(MAIN+"v", "")
                    if cell.get("t") == "inlineStr":
                        val = text_nodes(cell, "t")
                    elif cell.get("t") == "s" and val.isdigit() and int(val) < len(strings):
                        val = strings[int(val)]
                    if val:
                        cells.append(cell.get("r", "") + "=" + val)
                if cells:
                    output.append("  ".join(cells))
        return "\n".join(output)


def extract(path):
    if path.stat().st_size > MAX_INPUT:
        raise ValueError(f"{path.name} 파일은 25MB를 넘습니다. 필요한 부분을 나누어 첨부해 주세요.")
    try:
        text = pdf_text(path) if path.suffix.lower() == ".pdf" else office_text(path)
    except (KeyError, ET.ParseError, zipfile.BadZipFile, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"{path.name} 문서의 텍스트를 읽지 못했습니다.") from exc
    if path.suffix.lower()==".pptx" and text.startswith("[[슬라이드 "):
        return text
    if not re.sub(r"^\[\[.*?\]\]$", "", text, flags=re.M).strip():
        raise ValueError(f"{path.name}에서 읽을 텍스트를 찾지 못했습니다. 스캔 문서는 OCR 후 첨부해 주세요.")
    return text
