"""Local structural checks on the bytes BREMEN delivers. Source files are never run."""
from . import document_xml
import csv
import io
import json
import math
import re
import zipfile
from xml.etree import ElementTree as ET



def office_package(kind, raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as package:
        if package.testzip() is not None:
            raise ValueError("Office 파일을 다시 열 수 없습니다.")
        if kind=="docx":
            doc = document_xml.tree(package.read("word/document.xml"))
            if not any(t.text for t in doc.findall(".//{*}t")):
                raise ValueError("Word 문서에 표시할 본문이 없습니다.")
            return dict(packageReadable=True, paragraphs=len(doc.findall(".//{*}p")),
                        tables=len(doc.findall(".//{*}tbl")), hyperlinks=len(doc.findall(".//{*}hyperlink")))
        workbook = document_xml.tree(package.read("xl/workbook.xml"))
        sheets = []
        for i, entry in enumerate(workbook.findall(".//{*}sheet"),1):
            sheet = document_xml.tree(package.read(f"xl/worksheets/sheet{i}.xml"))
            sheets.append(dict(name=entry.get("name"),rows=len(sheet.findall(".//{*}row")),
                               columns=len(sheet.findall(".//{*}col")),formulas=len(sheet.findall(".//{*}f")),
                               filtered=sheet.find("{*}autoFilter") is not None))
        return dict(packageReadable=True, sheetCount=len(sheets), sheets=sheets)


def csv_table(source):
    try:
        rows = [r for r in csv.reader(io.StringIO(source.lstrip("\ufeff"),newline=""),strict=True) if r]
    except csv.Error as exc:
        raise ValueError("CSV 따옴표 또는 행 구분을 확인해 주세요.") from exc
    if not rows or not any(cell.strip() for row in rows for cell in row):
        raise ValueError("CSV에 실제 데이터가 필요합니다.")
    columns = len(rows[0])
    for i,row in enumerate(rows[1:],2):
        if len(row)!=columns:
            raise ValueError(f"CSV의 {i}번째 레코드는 {len(row)}열입니다. 첫 행의 {columns}열에 맞춰 주세요.")
    return dict(rows=len(rows),columns=columns)


def json_value(source):
    def invalid(value):
        raise ValueError(f"JSON 값 {value}은 유효한 숫자가 아닙니다.")
    def pairs(items):
        result = {}
        for key,value in items:
            if key in result:
                raise ValueError(f"JSON에 중복된 키가 있습니다. {key[:90]}")
            result[key] = value
        return result
    obj = json.loads(source,parse_constant=invalid,object_pairs_hook=pairs)
    shape = {dict:"object", list:"array", str:"string", bool:"boolean", int:"number", float:"number", type(None):"null"}
    return dict(rootType=shape[type(obj)], entries=len(obj) if isinstance(obj,(dict,list)) else 1)


def vector(source):
    try:
        root = document_xml.tree(source)
    except ET.ParseError as exc:
        raise ValueError("SVG의 XML 구조를 확인해 주세요.") from exc
    ns = "{http://www.w3.org/2000/svg}"
    if root.tag!=ns+"svg":
        raise ValueError("SVG에는 올바른 svg 루트 요소가 필요합니다.")
    if "viewBox" in root.attrib:
        try:
            dims = [float(v) for v in re.split(r"[\s,]+",root.get("viewBox").strip())]
        except ValueError:
            dims = []
        if len(dims)!=4 or not all(map(math.isfinite,dims)) or min(dims[2:])<=0:
            raise ValueError("SVG viewBox의 너비와 높이는 양수여야 합니다.")
    shapes = {"path","circle","rect","ellipse","line","polyline","polygon","text","image","use","foreignObject"}
    ids, refs = set(), set()
    drawings = 0
    for node in root.iter():
        tag = node.tag[len(ns):] if node.tag.startswith(ns) else ""
        if tag in shapes:
            drawings += 1
        ident = node.get("id")
        if ident:
            if ident in ids:
                raise ValueError("SVG의 ID가 중복되었습니다. "+ident[:90])
            ids.add(ident)
        if tag=="use":
            href = node.get("href") or node.get("{http://www.w3.org/1999/xlink}href","")
            if href.startswith("#"):
                refs.add(href[1:])
    if not drawings:
        raise ValueError("SVG에 도형, 이미지 또는 텍스트를 추가해 주세요.")
    if refs-ids:
        raise ValueError("SVG에서 참조한 요소를 찾을 수 없습니다. "+", ".join(sorted(refs-ids))[:160])
    return dict(elements=drawings,viewBox=root.get("viewBox",""))


DOLLAR_QUOTE = re.compile(r"\$(?:[A-Za-z_][A-Za-z_0-9]*)?\$")


def _delimiters(source, kind, bracket_ids=False, backslash_escapes=True):
    """Check CSS and dialect-neutral SQL structure without connecting to a database."""
    stack = []
    sql = kind=="sql"
    pairs = {")":"(", "]":"[", "}":"{"}
    i, size = 0, len(source)
    while i<size:
        c = source[i]
        if source.startswith("/*",i):
            i += 2
            depth = 1
            while depth and i<size:
                if source.startswith("*/",i):
                    depth -= 1
                    i += 2
                elif sql and source.startswith("/*",i):
                    depth += 1
                    i += 2
                else:
                    i += 1
            if depth:
                raise ValueError(kind.upper()+"의 블록 주석이 닫히지 않았습니다.")
            continue
        if sql and source.startswith("--",i):
            end = source.find("\n",i+2)
            i = size if end==-1 else end+1
            continue
        if sql and c=="$":
            tag = DOLLAR_QUOTE.match(source,i)
            if tag:
                end = source.find(tag[0],tag.end())
                if end==-1:
                    raise ValueError("SQL의 달러 인용 문자열이 닫히지 않았습니다.")
                i = end+len(tag[0])
                continue
        if bracket_ids and c=="[":
            i += 1
            while i<size:
                if source.startswith("]]",i):
                    i += 2
                elif source[i]=="]":
                    i += 1
                    break
                else:
                    i += 1
            else:
                raise ValueError("SQL에 닫히지 않은 대괄호가 있습니다.")
            continue
        if c in ("'",'"') or sql and c=="`":
            quote = c
            i += 1
            while i<size:
                if source[i]==quote:
                    i += 1
                    if sql and i<size and source[i]==quote:
                        i += 1
                        continue
                    break
                if backslash_escapes and source[i]=="\\":
                    i += 1
                i += 1
            else:
                raise ValueError(kind.upper()+"의 문자열이 닫히지 않았습니다.")
            continue
        if c=="\\" and not sql:
            i += 2
            continue
        if c in "([{":
            stack.append(c)
        elif c in pairs:
            if not stack or stack.pop()!=pairs[c]:
                raise ValueError(kind.upper()+"의 괄호 짝을 확인해 주세요.")
        i += 1
    if stack:
        raise ValueError(kind.upper()+"에 닫히지 않은 괄호가 있습니다.")
    return dict(structureChecked=True)


def delimiters(source,kind):
    try:
        return _delimiters(source,kind)
    except ValueError as first:
        if kind!="sql":
            raise
        # SQL dialects differ on bracket-quoted identifiers and backslash escapes.
        for brackets,backslashes in ((True,True),(False,False),(True,False)):
            try:
                return _delimiters(source,kind,brackets,backslashes)
            except ValueError:
                continue
        raise first


def text_file(kind, name, raw):
    source = raw.decode("utf-8-sig")
    if kind=="csv":
        return csv_table(source)
    if kind=="json":
        return json_value(source)
    if kind=="svg":
        return vector(source)
    lines = source.splitlines()
    checks = dict(lines=len(lines))
    if kind in ("py","js"):
        from .files import run_checks
        result, = run_checks({name:source})
        if result["status"]=="fail":
            raise ValueError(f"{name}의 구문을 확인해 주세요. {result['detail']}")
        checks.update(syntax=result["status"],detail=result["detail"])
    elif kind in ("css","sql"):
        checks.update(delimiters(source,kind))
    elif kind=="md":
        fence = ""
        headings = 0
        for line in lines:
            marker = re.match(r"^ {0,3}(`{3,}|~{3,})",line)
            if marker:
                if fence and marker[1].startswith(fence) and not line.strip().strip(fence[0]):
                    fence = ""
                elif not fence:
                    fence = marker[1]
            elif not fence and re.match(r"^ {0,3}#{1,6}(?:\s|$)",line):
                headings += 1
        checks.update(headings=headings)
    else:
        checks.update(characters=len(source))
    return checks
