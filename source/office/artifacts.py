"""Render model-authored documents locally. Only approved bytes are delivered."""
from . import document_xml
import base64
import datetime as dt
import io
import json
import math
import os
import re
import subprocess
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.sax.saxutils import escape, quoteattr

from . import artifact_checks
from . import slides as slide_layouts
from .documents import native_helper
from .files import PageParser, run_checks, safe_path
from .retrieval import citation_ids


FORMATS = ("docx", "xlsx", "pptx", "pdf", "html", "csv", "md", "txt", "json", "py", "js", "css", "sql", "svg")
MAX_SOURCE = 480_000
MAX_FILES = 16
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
SLIDE = "http://schemas.openxmlformats.org/presentationml/2006/main"
DRAW = "http://schemas.openxmlformats.org/drawingml/2006/main"
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
RULES = """사용자가 직접 열어 쓸 완성 파일을 artifacts에 제출한다. name은 확장자를 포함한 파일명, content는 전체 원본 문자열이다.
지원 확장자는 """ + ", ".join(FORMATS) + """. 바이너리, base64, 도구 호출, 사용법만 적은 답변이나 빈 견본을 제출하지 않는다.
여러 파일을 요구하면 모두 작성한다. 형식 변환·수정에는 previousArtifacts의 원본과 첨부 자료를 사용한다.
수정본은 바뀐 파일의 전체 내용과 기존 이름을 유지한다(사용자가 다른 이름 또는 형식을 요청하면 해당 요청을 따른다).
summary는 사용자에게 보여 줄 결과 설명이다. 검토할 때 파일 본문이 요청 내용, 수치, 분량과 일치하는지 확인한다."""


FORMAT_RULES = {
    "docx":"Word의 content는 Markdown이다. 제목·단락·목록·표와 [표시명](https://주소) 링크, 코드 블록을 사용할 수 있다.",
    "pdf":"PDF의 content는 Markdown이다. 단락·목록·표·코드·출처 링크를 지원한다. 표는 비교 항목이 인쇄 너비에서 읽히게 나눈다.",
    "xlsx":'XLSX의 content는 {"sheets":[{"name":"실적","formats":["date","krw","percent"],"rows":[["일자","매출","달성률"],["2026-01-01",3200,0.8]]}]}를 직렬화한 JSON이다. formats는 선택적이며 general, text, integer, number, krw, percent, date 순서 무관 열별로 지정한다. 비율은 100%=1 기준, 날짜는 ISO 문자열이다. 숫자·불리언·null 자료형을 유지하고 합계는 같은 시트의 {"formula":"SUM(B2:B3)"} 형식으로 작성한다. 필터 필요 시 시트에 filter 불리언을 지정한다.',
    "pptx":slide_layouts.RULES,
    "html":"HTML은 브라우저로 열어 보이는 완성 페이지다. 기본적으로 CSS·스크립트·데이터를 인라인으로 담는다. 분리 파일을 요청하면 실제 제출한 상대 파일명에 맞춰 연결한다. 외부 자료를 인용한 링크와 화면 동작에 필요한 자원을 구분한다.",
    "csv":"CSV에는 요청한 필드와 행만 담고 설명은 summary에 쓴다. 쉼표·따옴표·줄바꿈이 있는 필드는 CSV 인용 규칙에 맞춘다.",
    "json":"JSON에는 요청한 스키마와 자료형을 그대로 담는다. JSON 주석·후행 쉼표·NaN을 사용하지 않는다.",
    "md":"Markdown 문법으로 문서를 완성하고 코드 블록·표·링크의 경계를 확인한다.",
    "txt":"TXT는 그대로 복사할 수 있는 일반 텍스트다. 사용자가 정한 행 구분·들여쓰기·인코딩 요구를 보존한다.",
    "py":"Python 파일에는 실제 소스 전체를 담는다. 실행 환경, 필요한 입력, 가져오는 모듈을 실제 구현에 맞춘다.",
    "js":"JavaScript 파일에는 실제 소스를 담고 브라우저·Node 또는 모듈 방식에 맞춰 진입점을 작성한다.",
    "css":"CSS 파일에는 선택자와 선언을 담는다. 함께 제출한 HTML의 클래스와 상태 및 화면 크기를 대조한다.",
    "sql":"SQL 파일에는 요청한 DB 방언에 맞는 문장을 담는다. 스키마·필드명·기간 경계·집계 단위를 요청과 맞춘다.",
    "svg":"SVG는 UTF-8 XML과 SVG 네임스페이스를 사용한다. 도형과 글자를 좌표 영역 안에 배치하고 defs와 use를 연결한다.",
}


def format_rules(formats):
    # With an open format choice the author still needs the three native input protocols.
    kinds = formats or ("docx","xlsx","pptx")
    return RULES+"\n"+"\n".join(FORMAT_RULES[k] for k in dict.fromkeys(kinds) if k in FORMAT_RULES)


def xmlzip(parts, types, main):
    overrides = "".join(f'<Override PartName="/{p}" ContentType="{t}"/>' for p, t in types.items())
    parts = {**parts, "_rels/.rels": relationships([("officeDocument", main)]),
             "[Content_Types].xml": f'<Types xmlns="{PACKAGE}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>{overrides}</Types>'}
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
        for path, body in parts.items():
            z.writestr(path, body if isinstance(body,bytes) else XML + body)
    return stream.getvalue()


def relationships(items):
    rows=[]
    for i,(kind,target) in enumerate(items,1):
        mode=' TargetMode="External"' if kind=="hyperlink" else ""
        rows.append(f'<Relationship Id="rId{i}" Type="{OFFICE}/relationships/{kind}" Target={quoteattr(target)}{mode}/>')
    return f'<Relationships xmlns="{PACKAGE}/relationships">'+"".join(rows)+"</Relationships>"


def blocks(source):
    """A common, deliberately small Markdown vocabulary for Word, slides and PDF."""
    result, para, table = [], [], []
    def flush():
        if para:
            result.append(("p", " ".join(para)))
            para.clear()
        if table:
            result.append(("table", table.copy()))
            table.clear()
    fence, code = "", []
    for raw in source.splitlines():
        line = raw.strip()
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                result.append(("code","\n".join(code)))
                fence, code = "", []
            else:
                code.append(raw)
            continue
        marker = re.match(r"^(`{3,}|~{3,})",line)
        if marker:
            flush()
            fence = marker[1]
            continue
        if line.startswith("|") and line.endswith("|") and line.count("|") >= 2:
            if para:
                flush()
            cells = [x.strip().replace(r"\|","|") for x in re.split(r"(?<!\\)\|", line[1:-1])]
            if not all(re.fullmatch(r":?-{3,}:?", x) for x in cells):
                table.append(cells)
            continue
        if table:
            flush()
        h = re.match(r"^(#{1,6})\s+(.+)$", line)
        bullet = re.match(r"^(?:[-*+]\s+|([0-9]+[.)])\s+)(.+)$", line)
        if h or bullet or not line:
            flush()
            if h:
                result.append(("h" + str(min(3, len(h[1]))), h[2]))
            elif bullet:
                result.append(("li", (bullet[1] or "•") + " " + bullet[2]))
        else:
            para.append(line)
    flush()
    if fence:
        result.append(("code","\n".join(code)))
    return result


def plain(text):
    return re.sub(r"\*\*(.+?)\*\*|`([^`]+)`", lambda m: m[1] or m[2], text)


INLINE = re.compile(r"(\*\*.+?\*\*|`[^`]+`|\[[^\]\n]+\]\(https?://[^\s)]+\))")
LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")


def word_paragraph(kind, text, links):
    sizes = {"h1": 40, "h2": 31, "h3": 26, "code": 19}
    heading = kind in ("h1","h2","h3")
    runs = []
    for piece in ([text] if kind=="code" else INLINE.split(text)):
        if not piece:
            continue
        link = LINK.fullmatch(piece) if kind!="code" else None
        code = kind=="code" or piece.startswith("`") and piece.endswith("`")
        bold = heading or kind=="th" or piece.startswith("**") and piece.endswith("**") and not code
        font = "Consolas" if code else "Aptos"
        color = "155E75" if link or heading else "203844"
        style = f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:eastAsia="맑은 고딕"/>'
        style += ('<w:b/>' if bold else '') + f'<w:color w:val="{color}"/><w:sz w:val="{sizes.get(kind,22)}"/>'
        if link:
            style += '<w:u w:val="single"/>'
        value = link[1] if link else piece if kind=="code" else plain(piece)
        lines = value.split("\n")
        content = '<w:br/>'.join('<w:t xml:space="preserve">'+escape(line)+'</w:t>' for line in lines)
        run = '<w:r><w:rPr>'+style+'</w:rPr>'+content+'</w:r>'
        if link:
            url = link[2]
            if url not in links:
                links[url] = len(links)+2  # Styles occupy rId1.
            run = f'<w:hyperlink r:id="rId{links[url]}">{run}</w:hyperlink>'
        runs.append(run)
    props = f'<w:pStyle w:val="Heading{kind[1]}"/><w:keepNext/>' if heading else ''
    if kind=="code":
        props += '<w:shd w:fill="F1F5F6"/>'
    props += '<w:spacing w:before="160" w:after="100"/>' if heading else '<w:spacing w:after="100"/>'
    if kind=="li":
        props += '<w:ind w:left="360" w:hanging="180"/>'
    return '<w:p><w:pPr>'+props+'</w:pPr>'+''.join(runs)+'</w:p>'


def word(source):
    content, links = [], {}
    for kind, value in blocks(source):
        if kind != "table":
            content.append(word_paragraph(kind, value, links))
            continue
        n = max(map(len, value))
        grid = '<w:tblGrid>' + f'<w:gridCol w:w="{9000//n}"/>' * n + '</w:tblGrid>'
        borders = "".join(f'<w:{s} w:val="single" w:sz="4" w:color="CBD5E1"/>' for s in ("top","left","bottom","right","insideH","insideV"))
        rows = []
        for index, row in enumerate(value):
            cells = []
            for item in row + [""]*(n-len(row)):
                fill = '<w:shd w:fill="E3EEF6"/>' if index == 0 else ''
                cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{9000//n}" w:type="dxa"/>{fill}</w:tcPr>{word_paragraph("th" if index==0 else "p",item,links)}</w:tc>')
            header = '<w:trPr><w:tblHeader/></w:trPr>' if index==0 else ''
            rows.append('<w:tr>' + header + "".join(cells) + '</w:tr>')
        content.append('<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/><w:tblBorders>' + borders +
                       '</w:tblBorders><w:tblCellMar><w:top w:w="65" w:type="dxa"/><w:left w:w="100" w:type="dxa"/><w:bottom w:w="65" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr>' + grid + "".join(rows) + '</w:tbl>')
    document = f'<w:document xmlns:w="{WORD}" xmlns:r="{OFFICE}/relationships"><w:body>' + "".join(content) + (
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1200" w:bottom="1200" w:left="1300" w:right="1300"/></w:sectPr></w:body></w:document>')
    styles = f'<w:styles xmlns:w="{WORD}"><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>' + "".join(
        f'<w:style w:type="paragraph" w:styleId="Heading{i}"><w:name w:val="heading {i}"/><w:basedOn w:val="Normal"/><w:pPr><w:outlineLvl w:val="{i-1}"/></w:pPr></w:style>' for i in (1,2,3)) + '</w:styles>'
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml."
    return xmlzip({"word/document.xml": document, "word/styles.xml": styles, "word/_rels/document.xml.rels": relationships([("styles", "styles.xml")]+[("hyperlink",url) for url in links])},
                  {"word/document.xml": mime+"document.main+xml", "word/styles.xml": mime+"styles+xml"}, "word/document.xml")


def colname(n):
    chars = []
    while n:
        n, digit = divmod(n-1, 26)
        chars.append(chr(65+digit))
    return "".join(reversed(chars))


def range_total(formula, rows):
    match=re.fullmatch(r"(SUM|AVERAGE|MIN|MAX|COUNT|COUNTA)\(\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)\)",formula.replace(" ","").upper())
    if not match:return None
    def col(s):
        n=0
        for ch in s:n=n*26+ord(ch)-64
        return n-1
    op,left,top,right,bottom=match.groups()
    start,end=col(left),col(right)+1
    cells=[v for row in rows[max(0,int(top)-1):int(bottom)] if isinstance(row,list) for v in row[start:end]]
    if any(isinstance(v,dict) for v in cells):return None
    numbers=[v for v in cells if type(v) in (int,float)]
    if op=="COUNTA":return sum(v is not None for v in cells)
    if op=="COUNT":return len(numbers)
    if op=="SUM":return sum(numbers)
    if not numbers:return None
    if op=="AVERAGE":return sum(numbers)/len(numbers)
    return (min if op=="MIN" else max)(numbers)


COLUMN_FORMATS = {"general":0, "integer":3, "number":4, "percent":10, "date":164, "krw":165, "text":49}


def sheet_cell(addr, value, header, rows, formatting="general"):
    index = 1 if header else list(COLUMN_FORMATS).index(formatting)+1 if formatting!="general" else 0
    style = f' s="{index}"' if index else ''
    if not header and formatting=="date" and isinstance(value,str):
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value):
                raise ValueError
            date = dt.date.fromisoformat(value)
        except ValueError:
            raise ValueError(f"{addr}의 날짜를 YYYY-MM-DD로 입력해 주세요.") from None
        value = (date - dt.date(1899,12,31)).days + int(date>=dt.date(1900,3,1))
    if value is None:
        return ""
    if isinstance(value, bool):
        return f'<c r="{addr}"{style} t="b"><v>{int(value)}</v></c>'
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise ValueError("엑셀에는 유한한 숫자를 사용해 주세요.")
        return f'<c r="{addr}"{style}><v>{value}</v></c>'
    if isinstance(value, dict) and set(value) == {"formula"} and isinstance(value["formula"], str):
        formula = value["formula"].strip().lstrip("=")
        fn = re.findall(r"([A-Za-z][A-Za-z0-9_.]*)\s*\(", formula)
        if (not formula or len(formula)>2048 or not re.fullmatch(r'[A-Za-z0-9$:+\-*/^%.<>=(), "\t]+', formula)
                or any(f.upper() not in {"SUM","AVERAGE","MIN","MAX","COUNT","COUNTA","COUNTIF","SUMIF","ROUND","IF","ABS","AND","OR","IFERROR"} for f in fn)):
            raise ValueError("엑셀 수식에는 같은 시트의 기본 함수와 산술식만 사용할 수 있습니다.")
        total=range_total(formula, rows)
        cache=f"<v>{total}</v>" if total is not None else ""
        return f'<c r="{addr}"{style}><f>{escape(formula)}</f>{cache}</c>'
    if not isinstance(value,str) or len(value)>32767 or ILLEGAL_XML.search(value):
        raise ValueError("엑셀 셀에는 텍스트, 숫자, 불리언, null 또는 기본 수식을 입력해 주세요.")
    return f'<c r="{addr}"{style} t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>'


def spreadsheet(source):
    data = json.loads(source)
    sheets = data.get("sheets") if isinstance(data,dict) else None
    if not isinstance(sheets,list) or not 1 <= len(sheets) <= 64:
        raise ValueError("엑셀에는 sheets 목록과 한 개 이상의 시트가 필요합니다.")
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    parts, types, names, entries, rels = {}, {}, set(), [], []
    for i, sheet in enumerate(sheets, 1):
        name = sheet.get("name") if isinstance(sheet,dict) else None
        if (not isinstance(name,str) or not name.strip() or len(name)>31 or re.search(r"[\\/\[\]:*?]",name)
                or name.strip("'")!=name or ILLEGAL_XML.search(name) or name.casefold() in names):
            raise ValueError("엑셀 시트에는 중복되지 않는 유효한 1~31자 이름을 지정해 주세요.")
        names.add(name.casefold())
        rows = sheet.get("rows")
        if not isinstance(rows,list) or not rows or len(rows)>1_048_576 or not any(isinstance(r,list) and any(v is not None and v!="" for v in r) for r in rows):
            raise ValueError("시트에 한 행 이상의 실제 데이터가 필요합니다.")
        formats = sheet.get("formats",[])
        auto_filter = sheet.get("filter")
        if (not isinstance(formats,list) or any(not isinstance(f,str) or f not in COLUMN_FORMATS for f in formats)
                or auto_filter is not None and type(auto_filter) is not bool):
            raise ValueError("엑셀 시트의 formats와 filter 설정을 확인해 주세요.")
        xmlrows, widths = [], {}
        for r, row in enumerate(rows, 1):
            if not isinstance(row,list) or len(row)>16384:
                raise ValueError("엑셀 rows의 각 행은 셀 목록이어야 합니다.")
            cells = []
            for c, cell in enumerate(row, 1):
                cells.append(sheet_cell(colname(c)+str(r),cell,r==1,rows,formats[c-1] if c<=len(formats) else "general"))
                value = cell if isinstance(cell,str) else ""
                width = sum(2 if unicodedata.east_asian_width(ch) in ("W","F") else 1 for ch in value[:55])
                widths[c] = max(widths.get(c,12), min(54,width+3))
            xmlrows.append(f'<row r="{r}">' + "".join(cells) + '</row>')
        cols = "".join(f'<col min="{c}" max="{c}" width="{w}" customWidth="1"/>' for c,w in widths.items())
        columns = max(widths)
        if len(formats)>columns:
            raise ValueError("엑셀 formats의 열 개수가 실제 열보다 많습니다.")
        if auto_filter is None:
            auto_filter = len(rows)>1 and len(rows[0])==columns and all(isinstance(v,str) and v.strip() for v in rows[0])
        filter_xml = f'<autoFilter ref="A1:{colname(columns)}{len(rows)}"/>' if auto_filter else ""
        path = f"xl/worksheets/sheet{i}.xml"
        parts[path] = f'<worksheet xmlns="{SHEET}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews><cols>{cols}</cols><sheetData>' + "".join(xmlrows) + '</sheetData>'+filter_xml+'</worksheet>'
        types[path] = mime+"worksheet+xml"
        rels.append(("worksheet",f"worksheets/sheet{i}.xml"))
        entries.append(f'<sheet name={quoteattr(name)} sheetId="{i}" r:id="rId{i}"/>')
    data_styles = "".join(f'<xf numFmtId="{n}" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>' for k,n in COLUMN_FORMATS.items() if k!="general")
    styles = (f'<styleSheet xmlns="{SHEET}"><numFmts count="2"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/><numFmt numFmtId="165" formatCode="&quot;₩&quot;#,##0"/></numFmts><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font></fonts>'
              '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF20556C"/><bgColor indexed="64"/></patternFill></fill></fills>'
              '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="8"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>' + data_styles + '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
    parts["xl/styles.xml"] = styles
    rels.append(("styles","styles.xml"))
    parts["xl/workbook.xml"] = f'<workbook xmlns="{SHEET}" xmlns:r="{OFFICE}/relationships"><sheets>' + "".join(entries) + '</sheets><calcPr fullCalcOnLoad="1"/></workbook>'
    parts["xl/_rels/workbook.xml.rels"] = relationships(rels)
    types.update({"xl/workbook.xml":mime+"sheet.main+xml","xl/styles.xml":mime+"styles+xml"})
    return xmlzip(parts,types,"xl/workbook.xml")


def slide_theme(theme=None, palette=None):
    colors = {"dk1":"172832", "lt1":"FFFFFF", "dk2":"284655", "lt2":"ECF3F6", "accent1":"23647B",
              "accent2":"CD714B", "accent3":"458678", "accent4":"79639C", "accent5":"D5AB45",
              "accent6":"49759A", "hlink":"155EA1", "folHlink":"714C82"}
    palette = palette or slide_layouts.THEMES.get(theme)
    if palette:
        paper, ink, accent = palette
        colors.update(dk1=ink, lt2=paper, accent1=accent)
    palette = "".join(f'<a:{k}><a:srgbClr val="{v}"/></a:{k}>' for k,v in colors.items())
    font = '<a:latin typeface="Aptos"/><a:ea typeface="맑은 고딕"/><a:cs typeface="Arial"/>'
    fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    lines = "".join(f'<a:ln w="{w}">{fill}<a:prstDash val="solid"/></a:ln>' for w in (9525,25400,38100))
    return (f'<a:theme xmlns:a="{DRAW}" name="Office"><a:themeElements><a:clrScheme name="Office">{palette}</a:clrScheme>'
            f'<a:fontScheme name="Office"><a:majorFont>{font}</a:majorFont><a:minorFont>{font}</a:minorFont></a:fontScheme>'
            f'<a:fmtScheme name="Office"><a:fillStyleLst>{fill*3}</a:fillStyleLst><a:lnStyleLst>{lines}</a:lnStyleLst>'
            + '<a:effectStyleLst>' + '<a:effectStyle><a:effectLst/></a:effectStyle>'*3 + '</a:effectStyleLst>'
            + f'<a:bgFillStyleLst>{fill*3}</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>')


SLIDE_LINK = re.compile(r"\[([^]\n]+)\]\((https?://[^<>\s)]+)\)|(https?://[^\s<>()\[\]]+)", re.I)

def slide_runs(text, size, color, bold, rels):
    runs=[]
    def append(label, rid=None):
        if not label:return
        underline=' u="sng"' if rid else ""
        link=f'<a:hlinkClick r:id="rId{rid}"/>' if rid else ""
        runs.append(f'<a:r><a:rPr lang="ko-KR" sz="{size}" b="{int(bold)}"{underline}><a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
                    f'<a:latin typeface="Aptos"/><a:ea typeface="맑은 고딕"/>{link}</a:rPr><a:t>{escape(label)}</a:t></a:r>')
    start=0
    for match in SLIDE_LINK.finditer(text):
        url=match[2] or match[3].rstrip(".,;!?")
        try:
            parsed=urlsplit(url)
            if not parsed.hostname or parsed.username or parsed.password:continue
        except ValueError:
            continue
        append(text[start:match.start()])
        rels.append(("hyperlink",url))
        append(match[1] or url,len(rels))
        start=match.end() if match[2] else match.start()+len(url)
    append(text[start:])
    return "".join(runs)

def slide_box(idx, name, lines, rect, size, color, rels, bold=False):
    x,y,w,h = rect
    paragraphs = []
    for text in lines:
        paragraphs.append('<a:p><a:pPr><a:spcAft><a:spcPts val="0"/></a:spcAft></a:pPr>'+
                          slide_runs(plain(text),size,color,bold,rels)+'</a:p>')
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{idx}" name="{name}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr>'
            f'<a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
            '<p:txBody><a:bodyPr wrap="square" lIns="0" rIns="0" tIns="0" bIns="0"><a:normAutofit/></a:bodyPr><a:lstStyle/>' + "".join(paragraphs)+'</p:txBody></p:sp>')


def presentation(source, style="intro", photo_resolver=None):
    slides = slide_layouts.contents(source,blocks)
    overview = next((page["stops"] for page in slides if page["layout"] == "route"), None)
    if overview and slides[0]["layout"] == "cover":
        slides[0]["routePreview"] = [" · ".join(filter(None,(stop["period"],stop["label"]))) for stop in overview]
    ns = f'xmlns:p="{SLIDE}" xmlns:a="{DRAW}" xmlns:r="{OFFICE}/relationships"'
    group = ('<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr>'
             '<a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>')
    empty = '<p:cSld><p:spTree>'+group+'</p:spTree></p:cSld>'
    cmap = '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" ' + " ".join(f'{k}="{k}"' for k in ["accent"+str(i) for i in range(1,7)]+["hlink","folHlink"]) + '/>'
    inherit = '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
    mime = "application/vnd.openxmlformats-officedocument.presentationml."
    main = "ppt/presentation.xml"
    master, layout, theme = "ppt/slideMasters/slideMaster1.xml","ppt/slideLayouts/slideLayout1.xml","ppt/theme/theme1.xml"
    parts = {master: f'<p:sldMaster {ns}>{empty}{cmap}<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst><p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>',
             layout: f'<p:sldLayout {ns} type="blank" preserve="1">{empty}{inherit}</p:sldLayout>', theme:slide_theme(palette=slides[0].get("palette")),
             "ppt/slideMasters/_rels/slideMaster1.xml.rels":relationships([("slideLayout","../slideLayouts/slideLayout1.xml"),("theme","../theme/theme1.xml")]),
             "ppt/slideLayouts/_rels/slideLayout1.xml.rels":relationships([("slideMaster","../slideMasters/slideMaster1.xml")])}
    types = {main:mime+"presentation.main+xml",master:mime+"slideMaster+xml",layout:mime+"slideLayout+xml",theme:"application/vnd.openxmlformats-officedocument.theme+xml"}
    rels = [("slideMaster","slideMasters/slideMaster1.xml")]
    ids = []
    for i,page in enumerate(slides,1):
        slide_rels=[("slideLayout","../slideLayouts/slideLayout1.xml")]
        photo = photo_resolver(page["photoPage"]) if photo_resolver and page.get("photoPage") else None
        if photo:
            filename = f"photo{i}.jpg"
            parts["ppt/media/"+filename] = photo["data"]
            types["ppt/media/"+filename] = "image/jpeg"
            photo = dict(photo, target="../media/"+filename)
        shapes=slide_layouts.render(page,i,len(slides),slide_rels,style,photo)
        if page["layout"]=="bars":
            chart,workbook=slide_layouts.chart_parts(page)
            chart_path=f"ppt/charts/chart{i}.xml"
            data_path=f"ppt/embeddings/data{i}.xlsx"
            parts[chart_path],parts[data_path]=chart,workbook
            types[chart_path]="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"
            types[data_path]="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            parts[f"ppt/charts/_rels/chart{i}.xml.rels"]=relationships([("package",f"../embeddings/data{i}.xlsx")])
        part = f"ppt/slides/slide{i}.xml"
        parts[part] = f'<p:sld {ns}><p:cSld><p:spTree>{group}{shapes}</p:spTree></p:cSld>{inherit}</p:sld>'
        parts[f"ppt/slides/_rels/slide{i}.xml.rels"] = relationships(slide_rels)
        types[part] = mime+"slide+xml"
        ids.append(f'<p:sldId id="{255+i}" r:id="rId{i+1}"/>')
        rels.append(("slide",f"slides/slide{i}.xml"))
    parts[main] = (f'<p:presentation {ns}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>'
                   + "".join(ids)+'</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>')
    parts["ppt/_rels/presentation.xml.rels"] = relationships(rels)
    return xmlzip(parts,types,main)


def render_pdf(source):
    paragraphs = []
    for kind, value in blocks(source):
        if kind == "table":
            paragraphs.append({"kind":"table","rows":[list(map(plain,row)) for row in value]})
        else:
            paragraphs.append({"kind":kind,"text":value if kind=="code" else plain(value)})
    proc = subprocess.run([str(native_helper(pdf=True)),"--render-pdf"], input=json.dumps(paragraphs,ensure_ascii=False).encode(),
                          capture_output=True,timeout=45)
    if proc.returncode or not proc.stdout.startswith(b"%PDF-"):
        raise ValueError("PDF 생성 실패. " + proc.stderr.decode("utf-8","replace")[-200:])
    marker = b"BREMEN_PDF_CHECKS "
    diagnostic = next((line[len(marker):] for line in proc.stderr.splitlines() if line.startswith(marker)),None)
    if diagnostic is None:
        raise ValueError("PDF를 다시 읽은 결과를 확인할 수 없습니다.")
    checks = json.loads(diagnostic)
    return proc.stdout, checks


class HTMLContent(PageParser):
    def __init__(self):
        super().__init__()
        self.tags = set()
        self.hidden = []
        self.text = []
        self.anchors = set()
        self.targets = set()
        self.scripts = {}
        self.script = None
        self.dynamic = False
        self.has_base = False
        self.styled = False
        self.assets = set()
        self.external_script = False

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        attrs = dict(attrs)
        resource = attrs.get("src") if tag in ("script","img","audio","video","source","track","iframe","embed") else None
        if tag=="link" and "stylesheet" in (attrs.get("rel") or "").lower().split():
            resource = attrs.get("href")
        if resource:
            self.assets.add(resource)
        if self.hidden == ["head"] and tag not in ("base","link","meta","title","style","script","noscript","template"):
            self.hidden.clear()
        if tag in ("head", "script", "style", "title", "template"):
            self.hidden.append(tag)
        if tag == "script" and "template" not in self.hidden:
            kind = (attrs.get("type") or "").split(";")[0].strip().lower()
            if kind in ("", "module", "text/javascript", "application/javascript", "text/ecmascript", "application/ecmascript"):
                self.dynamic = True
                if attrs.get("src"):
                    self.external_script = True
                else:
                    suffix = "mjs" if kind == "module" else "cjs"
                    self.script = f"script-{len(self.scripts) + 1}.{suffix}"
                    self.scripts[self.script] = ""
        if tag == "base" and attrs.get("href"):
            self.has_base = True
        if any(key.startswith("on") and value for key,value in attrs.items()):
            self.dynamic = True
        if self.hidden:
            return
        self.tags.add(tag)
        if attrs.get("style"):
            self.styled = True
        if tag == "a":
            if attrs.get("name"):
                self.targets.add(attrs["name"])
            href = attrs.get("href") or ""
            if href.startswith("#") and len(href) > 1 and not href.startswith(("#/", "#!", "#:~:")):
                self.anchors.add(unquote(href[1:].split(":~:")[0]))

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = None
        if tag in self.hidden:
            del self.hidden[self.hidden.index(tag):]

    def handle_data(self, data):
        if self.script:
            self.scripts[self.script] += data
        elif "style" in self.hidden and "template" not in self.hidden and data.strip():
            self.styled = True
        elif not self.hidden:
            self.text.append(data)

    def checks(self, companions=()):
        local, remote = set(), set()
        for resource in self.assets:
            parts = urlsplit(resource)
            if parts.scheme in ("https","http") or parts.netloc or (self.has_base and not parts.scheme):
                remote.add(resource)
            elif not parts.scheme and parts.path:
                path = unicodedata.normalize("NFC",unquote(parts.path))
                if path.startswith("./"):
                    path = path[2:]
                if not path.startswith("/"):
                    local.add(path)
                else:
                    remote.add(resource)
        missing_assets = local - set(companions)
        if missing_assets:
            raise ValueError("HTML에서 사용하는 파일을 함께 제출하거나 문서에 포함해 주세요. "+", ".join(sorted(missing_assets))[:180])
        visible = "".join(self.text).strip()
        graphics = {"img", "input", "select", "textarea", "canvas", "video", "audio", "path", "circle", "rect", "line",
                    "ellipse", "polyline", "polygon", "image", "use", "math", "iframe"}
        has_visual = self.tags & graphics or self.styled and self.tags - {"html", "body", "meta", "link"}
        if not (self.tags and (visible or has_visual) or self.external_script or self.dynamic and any(v.strip() for v in self.scripts.values())):
            raise ValueError("HTML에는 화면에 표시할 본문이나 콘텐츠를 생성하는 스크립트가 필요합니다.")
        if self.duplicates:
            raise ValueError("HTML에 중복 ID가 있습니다. " + ", ".join(self.duplicates[:6]))
        static = not self.dynamic and not self.has_base
        missing = {a for a in self.anchors - self.ids - self.targets if a and a.casefold() != "top"}
        if static and missing:
            raise ValueError("HTML 안에서 이동할 위치를 찾을 수 없습니다. " + ", ".join("#"+s for s in sorted(missing)[:6]))
        scripts = run_checks({k:v for k,v in self.scripts.items() if v.strip()})
        for result in scripts:
            if result["status"] == "fail":
                raise ValueError(f"HTML 안의 JavaScript 구문을 확인해 주세요. {result['path']} · {result['detail']}")
        return dict(localAssets=sorted(local),networkAssets=len(remote),visibleTextLength=len(visible), ids=len(self.ids), staticAnchors=len(self.anchors) if static else None,
                    scriptsChecked=sum(r["status"] == "pass" for r in scripts),
                    scriptsSkipped=sum(r["status"] == "skipped" for r in scripts), citationIds=sorted(citation_ids(visible)))


class PreviewResources(PageParser):
    """Substitute only submitted sibling assets for the offline WebKit preview."""
    def __init__(self, source, files):
        super().__init__()
        self.files = files
        self.offsets = [0]+[m.end() for m in re.finditer("\n",source)]
        self.replacements = []

    def handle_starttag(self, tag, attrs):
        from html import escape as attr_escape
        src = dict(attrs)
        key = "href" if tag=="link" and "stylesheet" in (src.get("rel") or "").lower().split() else "src" if tag in ("script","img","source") else None
        if not key or not src.get(key):
            return
        url = urlsplit(src[key])
        if url.scheme or url.netloc or url.path.startswith("/"):
            return
        name = unicodedata.normalize("NFC",unquote(url.path)).removeprefix("./")
        part = self.files.get(name)
        mime = {"css":"text/css","js":"text/javascript","svg":"image/svg+xml"}.get(part["kind"]) if part else None
        if not mime:
            return
        data_url = "data:"+mime+";base64,"+part["data"]+("#"+url.fragment if url.fragment else "")
        rendered = []
        for k,v in attrs:
            rendered.append(k if v is None else k+'="'+attr_escape(data_url if k==key else v,quote=True)+'"')
        original = self.get_starttag_text()
        line,col = self.getpos()
        start = self.offsets[line-1]+col
        self.replacements.append((start,start+len(original),"<"+tag+" "+" ".join(rendered)+("/>" if original.endswith("/>") else ">")))


def for_preview(item, siblings):
    if item["kind"]!="html" or not item.get("checks",{}).get("localAssets"):
        return item
    source = base64.b64decode(item["data"]).decode("utf-8")
    parser = PreviewResources(source,{a["name"]:a for a in siblings})
    parser.feed(source)
    parser.close()
    for start,end,value in reversed(parser.replacements):
        source = source[:start]+value+source[end:]
    return dict(item,previewHTML=source)


def render_checked(kind, source, name, ppt_style="intro", photo_resolver=None):
    if not source.strip() or ILLEGAL_XML.search(source):
        raise ValueError("파일의 실제 본문이 비었거나 지원하지 않는 제어 문자가 있습니다.")
    if kind=="pptx":
        return presentation(source,ppt_style,photo_resolver), {}
    if kind in ("docx","xlsx"):
        raw = {"docx":word,"xlsx":spreadsheet}[kind](source)
        return raw, artifact_checks.office_package(kind,raw)
    if kind=="pdf":
        return render_pdf(source)
    raw = source.lstrip("\ufeff").encode("utf-8-sig") if kind=="csv" else source.encode("utf-8")
    return raw, {} if kind=="html" else artifact_checks.text_file(kind,name,raw)


def render(kind, source):
    return render_checked(kind,source,"artifact."+kind)[0]


def requested_slides(command):
    # Only an unambiguous deck length is binding. Ranges and slide references
    # such as "3장에 추가" describe a different operation.
    if re.search(r"\d+\s*(?:[~–—-]|에서|또는|혹은|내지)\s*\d+\s*(?:장|슬라이드|slides?)", command, re.I):
        return None
    if re.search(r"(?:장|slides?)\s*(?:추가|삭제|제거)|\b(?:add|remove|delete)\s+\d+\s+slides?",command,re.I):
        return None
    if re.search(r"(?:최대|최소|약)\s*(?:\d+|한|두|세|네)\s*장|장\s*(?:이[상하내]|안팎|정도|내외|가량)|\b(?:at least|at most|up to|about|around)\s+\d+\s+slides?", command, re.I):
        return None
    words = {"한":1,"두":2,"세":3,"네":4,"다섯":5,"여섯":6,"일곱":7,"여덟":8,"아홉":9,"열":10}
    numbers = re.findall(r"(?<![\w.])(?:총\s*)?(\d{1,3}|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*장(?=\s|$|[.!?,]|짜리|으로|만|분량|의\s*(?:PPT|발표))", command, re.I)
    numbers += re.findall(r"\b(\d{1,3})[- ]+slides?\b", command, re.I)
    counts = {int(n) if n.isdigit() else words[n] for n in numbers}
    return counts.pop() if len(counts) == 1 else None


def maximum_slides(command):
    if re.search(r"(?:장|slides?)\s*(?:추가|삭제|제거)|\b(?:add|remove|delete)\b",command,re.I):
        return None
    quantities = re.findall(r"(?:최대\s*(\d{1,3})\s*(?:장|슬라이드)|(\d{1,3})\s*(?:장|슬라이드)\s*(?:이내|이하|까지)|(?:at most|up to|no more than)\s+(\d{1,3})\s+slides?)",command,re.I)
    limits={int(next(v for v in q if v)) for q in quantities}
    return limits.pop() if len(limits)==1 else None


def prepare(items, required=(), command="", ppt_style="auto", photo_resolver=None):
    from .ppt_styles import choose
    if not 1 <= len(items) <= MAX_FILES:
        raise ValueError(f"한 번에 완성 파일 1~{MAX_FILES}개를 제출해 주세요.")
    if sum(len(x["content"].encode()) for x in items)>MAX_SOURCE:
        raise ValueError("완성 파일의 원본은 한 요청당 총 480KB까지 지원합니다.")
    out, names = [], set()
    companions = {unicodedata.normalize("NFC",item["name"]) for item in items}
    for item in items:
        name = unicodedata.normalize("NFC", safe_path(item["name"]))
        kind = Path(name).suffix[1:].lower()
        if "/" in name or name != name.strip() or len(name.encode())>220 or name.casefold() in names or kind not in FORMATS:
            raise ValueError("지원하는 확장자와 서로 다른 파일 이름을 지정해 주세요. " + name)
        names.add(name.casefold())
        style = choose(command,ppt_style) if kind=="pptx" else "intro"
        raw, checks = render_checked(kind,item["content"],name,style,photo_resolver)
        item_out = dict(name=name,kind=kind,size=len(raw),checks=checks,data=base64.b64encode(raw).decode("ascii"))
        if kind == "html":
            page = HTMLContent()
            page.feed(raw.decode("utf-8"))
            page.close()
            item_out["checks"] = page.checks(companions)
        if kind == "pptx":
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                count = len(document_xml.tree(z.read("ppt/presentation.xml")).findall(".//{*}sldId"))
                titles, links, visuals = [], [], dict(tables=0,charts=0,diagrams=0,exercises=0)
                for n in range(1, count + 1):
                    page = document_xml.tree(z.read(f"ppt/slides/slide{n}.xml"))
                    visuals["tables"]+=len(page.findall(".//{*}tbl"))
                    visuals["charts"]+=len(page.findall(".//{*}chart"))
                    shape_names={sp.get("name") for sp in page.findall(".//{*}cNvPr")}
                    visuals["diagrams"]+=int(bool({"다음 단계","일정 노선"} & shape_names))
                    if "현장 사진" in shape_names:
                        visuals["photos"] = visuals.get("photos",0) + 1
                    visuals["exercises"]+=int("실습 입력" in shape_names)
                    title=next((sp for sp in page.findall(".//{*}sp") if sp.find(".//{*}cNvPr").get("name")=="제목"),None)
                    titles.append("".join(t.text or "" for t in title.findall(".//{*}t"))[:160] if title is not None else "")
                    targets={r.get("Id"):r.get("Target") for r in document_xml.tree(z.read(f"ppt/slides/_rels/slide{n}.xml.rels"))
                             if r.get("TargetMode")=="External" and r.get("Type","").endswith("/hyperlink")}
                    for link in page.findall(".//{*}hlinkClick"):
                        target=targets.get(link.get("{"+OFFICE+"/relationships}id"))
                        if not target:raise ValueError("PPTX에 연결 대상이 없는 링크가 있습니다.")
                        links.append(dict(slide=n,url=target))
                if not count or z.testzip() is not None or not all(titles):
                    raise ValueError("생성한 PPTX의 슬라이드 구조 또는 제목을 확인해 주세요.")
            item_out["checks"] = dict(presentationStyle=style, slideCount=count, titles=titles, hyperlinks=links, visuals=visuals, packageReadable=True)
        out.append(item_out)
    missing = set(required) - {a["kind"] for a in out}
    if missing:
        raise ValueError("요청한 형식의 파일을 제출해 주세요. " + ", ".join(sorted(missing)))
    decks = [a for a in out if a["kind"] == "pptx"]
    expected = requested_slides(command) if len(decks) == 1 else None
    maximum = maximum_slides(command) if len(decks)==1 else None
    if maximum is not None and decks[0]["checks"]["slideCount"]>maximum:
        raise ValueError(f"PPTX는 최대 {maximum}장입니다. {decks[0]['checks']['slideCount']}장을 핵심 내용 위주로 합쳐 주세요.")
    if expected is not None and decks[0]["checks"]["slideCount"] != expected:
        raise ValueError(f"PPTX는 요청한 {expected}장이어야 합니다. 생성된 파일은 {decks[0]['checks']['slideCount']}장입니다.")
    return out


GUIDE_PURPOSE = "developmentGuide"
PLAN_PURPOSE = "productPlan"


def available(job):
    return [a for a in job.get("artifacts", ()) if job.get("status") == "done" or a.get("purpose") in (GUIDE_PURPOSE, PLAN_PURPOSE)]


def delivered_text(job):
    """Expose the exact saved bytes of standalone text outputs, including older turns."""
    if job.get("status") != "done" or not job.get("flow", {}).get("primary"):
        return
    names = {a["name"] for a in available(job)}
    changed = {edit["path"] for s in job.get("stages", ()) if s.get("primaryOutput")
               for edit in (s.get("draft") or {}).get("files", ()) if edit.get("operation") == "write"}
    for name in sorted(changed):
        kind = Path(name).suffix[1:].lower()
        if (kind not in ("md","txt","csv","json") or "/" in name or name in names
                or name not in job.get("files", {}) or name == "HANDOFF.md"):
            continue
        if len(changed) > 1 and name not in job["flow"].get("delivery", {}).get("requiredFiles", ()):
            continue
        try:
            safe_path(name)
        except ValueError:
            continue
        yield name, kind, job["files"][name].encode("utf-8")


def metadata(job):
    files = []
    for a in available(job):
        row = {k:a[k] for k in ("name", "kind", "size")}
        if a.get("purpose") in (GUIDE_PURPOSE, PLAN_PURPOSE):
            row.update(purpose=a["purpose"], sourceNumber=a["sourceNumber"])
        checks = a.get("checks", {})
        if "slideCount" in checks:
            row["slideCount"] = checks["slideCount"]
        if "restyledPages" in checks:
            row["fileChecks"]={k:checks[k] for k in ("restyledPages","preservedPictures","preservedNotes")}
        if a["kind"] == "html" and "staticAnchors" in checks:
            row["htmlChecks"] = {k:checks[k] for k in ("ids", "staticAnchors", "scriptsChecked", "scriptsSkipped","localAssets","networkAssets") if k in checks}
        if checks and a["kind"] not in ("html","pptx"):
            row["fileChecks"] = {k:v for k,v in checks.items() if k in (
                "pageCount","sheetCount","tables","hyperlinks","paragraphs","rows","columns","rootType","entries",
                "elements","lines","headings","characters","syntax","detail","structureChecked")}
        files.append(row)
    files.extend(dict(name=name, kind=kind, size=len(raw), sourceFile=True)
                 for name,kind,raw in delivered_text(job))
    return files


def approved(job, name):
    for a in available(job):
        if a["name"] == name:
            return a
    for path,kind,raw in delivered_text(job):
        if path == name:
            return dict(name=path, kind=kind, size=len(raw), checks={}, data=base64.b64encode(raw).decode("ascii"))
    raise ValueError("이 업무에서 완성된 파일을 찾을 수 없습니다.")


def write_file(item, path):
    target = Path(path)
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_bytes(base64.b64decode(item["data"],validate=True))
        os.replace(tmp,target)
    finally:
        tmp.unlink(missing_ok=True)


# Explicit format choices are binding. Natural-language hints are conservative so
# an attachment's input format or a question about a file does not become an output.
LABELS = {"docx":r"docx|word|워드", "xlsx":r"xlsx|excel|엑셀|스프레드시트|통합\s*문서", "pptx":r"pptx?|파워포인트|슬라이드|피피티|발표\s*자료|프레젠테이션",
          "pdf":r"pdf", "html":r"html", "csv":r"csv", "md":r"markdown|마크다운|md", "json":r"json", "txt":r"txt|텍스트\s*파일|plain\s+text",
          "py":r"python|파이썬|py", "js":r"javascript|자바스크립트|js", "css":r"css", "sql":r"sql", "svg":r"svg"}
FORMAT_WORD = re.compile(r"(?<![a-z])(?:" + "|".join(f"(?P<{k}>{v})" for k,v in LABELS.items()) + r")(?![a-z])", re.I)
CREATE = re.compile(r"만들|만든|생성|내보내|내려받|다운로드|변환|저장|작성해|작성하|제작|만들어|만들자|뽑아|정리해|정리하|바꿔|주세요|\b(?:create|generate|export|make|build|convert|deliver|save)\b", re.I)
EXPLAIN = re.compile(r"방법|하는\s*법|하는\s*(?:코드|기능|프로그램)|어떻게|뭐[지야]|what is|how (?:do|to)|(?:대해|기능.{0,5})\s*설명",re.I)
REVISE = re.compile(r"수정해|수정하|바꿔|고쳐|추가해|추가하|줄여|늘려|다시\s*만들|교체해|\b(?:revise|update|edit)\b",re.I)


def suggested_formats(command, required, previous=()):
    """Soft authoring hints for an open format choice; only required formats bind delivery."""
    if required:
        return list(required)
    if REVISE.search(command):
        earlier = [a["kind"] for a in previous if a.get("kind") in FORMATS]
        mentioned = [a["kind"] for a in previous if a.get("name","") and a["name"].casefold() in command.casefold()]
        if mentioned or len(set(earlier))==1:
            return list(dict.fromkeys(mentioned or earlier))
    for kind, pattern in (
        ("xlsx",r"통합\s*문서|스프레드시트|workbook"),
        ("html",r"웹\s*페이지|웹사이트|랜딩\s*페이지|web\s*page"),
        ("docx",r"보고서|제안서|회의록|업무\s*매뉴얼|report\b"),
        ("md",r"리드미|readme"),
    ):
        if re.search(pattern,command,re.I):
            return [kind]
    return []


def request_formats(command, selection):
    if selection and selection not in ("auto","file",*FORMATS):
        raise ValueError("지원하는 아티팩트 형식을 선택해 주세요.")
    chosen = [] if selection in (None,"","auto","file") else [selection]
    if not CREATE.search(command) or EXPLAIN.search(command):
        return chosen
    matches = list(FORMAT_WORD.finditer(command))
    for i,m in enumerate(matches):
        tail = command[m.end():matches[i+1].start() if i+1<len(matches) else None]
        if re.match(r"\s*(?:파일|문서|자료|표)?\s*(?:에서|에\s*있는|을\s*(?:읽|참고|분석|사용)|[을를]\s*(?:기반|바탕)|첨부|원본)",tail):
            continue
        # A source before a different target (e.g. PDF를 읽고 엑셀로) is input.
        if i+1<len(matches) and not re.fullmatch(r"[\s,·/&+와과및랑하고]*",tail):
            continue
        explicit_target = re.match(r"\s*(?:파일|문서|형식|포맷|자료)?\s*(?:으?로|형태로|포맷으로|파일로|(?:[을를]|만)?\s*(?:만들|제작|생성|작성|저장|내보내)|[0-9]+\s*장)",tail)
        slide_length = m.lastgroup=="pptx" and (requested_slides(command) is not None or maximum_slides(command) is not None)
        format_suffix = re.fullmatch(r"\s*(?:임|입니다|이요|요)?[.!?\s]*",tail)
        if explicit_target or slide_length or format_suffix or len(matches)>1 or re.search(r"\b(?:create|generate|export|make|convert)\b",command,re.I):
            if m.lastgroup not in chosen:
                chosen.append(m.lastgroup)
    return chosen
