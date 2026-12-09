"""Apply presentation design decisions to existing DrawingML, keeping original assets and relationships."""
from . import document_xml
import base64
import io
import posixpath
import re
import zipfile
from pathlib import Path

from . import originals
from .documents import MAX_INPUT, REL
from .artifacts import MAX_SOURCE

A = originals.NS_SLIDE
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
DESIGN = re.compile(r"디자인|레이아웃|스타일|서식|배색|색상|폰트|글꼴|가독성|예쁘게|꾸며|보기\s*좋게|리디자인|redesign|restyl|typograph|colou?r|font",re.I)
EDIT = re.compile(r"수정|개선|변경|바꿔|바꾸|손봐|다듬|고쳐|꾸며|디자인\s*해|적용|입혀|리디자인|예쁘게|보기\s*좋게|다시\s*(?:디자인|만들)|redesign|restyl|reformat|change|improve|apply",re.I)
NEW = re.compile(r"새(?:로운|로|롭게)?\s*(?:발표|자료|피피티|PPT|프레젠테이션).{0,12}(?:만들|작성|제작)|(?:요약본|요약판).{0,12}(?:만들|작성|제작)|(?:new|separate) (?:deck|presentation)",re.I)
ADVICE = re.compile(r"(?:개선|수정|변경)\s*(?:방향|방안|방법|의견|가이드|제안)(?:[을를만 ]|$)|(?:피드백|평가|진단|비교|분석)(?:만|해\s*줘|해\s*주)|how (?:can|do|should) I|suggestions? (?:for|on)",re.I)


def requested(command):
    return bool(DESIGN.search(command) and EDIT.search(command) and not NEW.search(command) and not ADVICE.search(command))


def child(node, ns, name):
    return next((n for n in node.childNodes if n.namespaceURI==ns and n.localName==name),None) if node is not None else None


def value(node, key):
    return node.getAttribute(key) if node is not None else ""


def txt(node):
    return "".join(n.data for n in node.childNodes if n.nodeType==n.TEXT_NODE) if node is not None else ""


def slide_order(archive):
    def xml(name):
        raw = archive.read(name)
        if len(raw)>14_000_000 or b"<!DOCTYPE" in raw.upper():
            raise ValueError("지원하지 않는 PowerPoint 구조입니다.")
        return document_xml.tree(raw)
    targets={r.get("Id"):r.get("Target","") for r in xml("ppt/_rels/presentation.xml.rels") if r.get("TargetMode")!="External"}
    return [posixpath.normpath(posixpath.join("ppt",targets[s.get(REL+"id")])).lstrip("/")
            for s in xml("ppt/presentation.xml").findall("./{*}sldIdLst/{*}sldId")]


def scan(raw, name):
    parts=originals.sections(raw,name)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        ordered=slide_order(archive)
        notes=sum(bool(re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml",p)) for p in archive.namelist())
    if not ordered or any(p not in parts for p in ordered):
        raise ValueError("PowerPoint 슬라이드 순서와 원본 파일을 확인해 주세요.")
    styles, slots, pages = {}, {}, []
    def record(key, node, page, sample):
        if key not in styles:
            styles[key]={"id":f"S{len(styles)+1}","type":key[0],"oldColor":key[1],"oldSizePt":key[2],"font":key[3],"bold":key[4],
                         "examples":[],"pages":[],"uses":0}
        style=styles[key]
        style["uses"]+=1
        if not style["pages"] or style["pages"][-1]!=page: style["pages"].append(page)
        if sample and len(style["examples"])<3 and sample not in style["examples"]:
            style["examples"].append(sample[:64])
        slots.setdefault(style["id"],[]).append((page,node))
    for page,part in enumerate(ordered,1):
        doc=parts[part][0]
        snippets=[]
        for run in doc.getElementsByTagNameNS(A,"r"):
            text=txt(child(run,A,"t"))
            if not text.strip(): continue
            props=child(run,A,"rPr")
            if len(snippets)<3: snippets.append(text[:65])
            if props is not None and any(child(props,A,q) is not None for q in ("hlinkClick","hlinkMouseOver","gradFill","pattFill","blipFill","noFill")): continue
            fill=child(props,A,"solidFill")
            rgb=child(fill,A,"srgbClr")
            scheme=child(fill,A,"schemeClr")
            original_color=rgb or scheme
            if fill is not None and (original_color is None or any(n.nodeType==n.ELEMENT_NODE for n in original_color.childNodes)): continue
            font=child(props,A,"ea") or child(props,A,"latin")
            size=value(props,"sz")
            record(("text",value(rgb,"val").upper() or ("scheme:"+value(scheme,"val") if scheme else "inherit"),int(size)/100 if size.isdecimal() else 0,value(font,"typeface"),value(props,"b")),run,page,text)
        for fill in doc.getElementsByTagNameNS(A,"solidFill"):
            parent=fill.parentNode
            if parent.namespaceURI==P and parent.localName in ("spPr","bgPr"):
                kind="background" if parent.localName=="bgPr" else "fill"
            elif parent.namespaceURI==A and parent.localName in ("ln","tcPr"):
                kind="line" if parent.localName=="ln" else "cell"
            else: continue
            rgb=child(fill,A,"srgbClr")
            if rgb is not None and not any(n.nodeType==n.ELEMENT_NODE for n in rgb.childNodes):
                record((kind,value(rgb,"val").upper(),0,"",""),rgb,page,"")
        pages.append({"page":page,"sample":" · ".join(snippets),"pictures":len(doc.getElementsByTagNameNS(P,"pic")),
                      "tables":len(doc.getElementsByTagNameNS(A,"tbl"))})
    return parts,ordered,{"slides":pages,"notes":notes,"styles":sorted(styles.values(),key=lambda s:-s["uses"])[:240]},slots


def ensure(node, name, before=()):
    existing=child(node,A,name)
    if existing is not None: return existing
    prefix=node.prefix
    new=node.ownerDocument.createElementNS(A,(prefix+":" if prefix else "")+name)
    ref=next((n for n in node.childNodes if n.nodeType==n.ELEMENT_NODE and n.localName in before),None)
    node.insertBefore(new,ref)
    return new


def recolor_text(run, color, size, font):
    props=ensure(run,"rPr",("t",))
    if color:
        fill=ensure(props,"solidFill",("effectLst","effectDag","highlight","uLnTx","uLn","uFillTx","uFill","latin","ea","cs","sym","rtl","extLst"))
        scheme=child(fill,A,"schemeClr")
        if scheme is not None: fill.removeChild(scheme)
        ensure(fill,"srgbClr").setAttribute("val",color)
    if size: props.setAttribute("sz",str(size*100))
    if font:
        ensure(props,"latin",("ea","cs","sym","rtl","extLst")).setAttribute("typeface",font)
        ensure(props,"ea",("cs","sym","rtl","extLst")).setAttribute("typeface",font)


def luminance(rgb):
    channels=[int(rgb[i:i+2],16)/255 for i in (0,2,4)]
    linear=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in channels]
    return sum(v*w for v,w in zip(linear,(.2126,.7152,.0722)))


def text_contrast(doc):
    # Check only text with its own opaque backing. A separate picture or overlapping
    # shape can make the apparent canvas color different from the slide background.
    def flat_color(props):
        node=child(child(props,A,"solidFill"),A,"srgbClr")
        rgb=value(node,"val")
        if re.fullmatch("[0-9a-fA-F]{6}",rgb) and not any(n.nodeType==n.ELEMENT_NODE for n in node.childNodes):
            return luminance(rgb)
        return None
    contrast={}
    for shape in doc.getElementsByTagNameNS(P,"sp"):
        bg=flat_color(child(shape,P,"spPr"))
        if bg is None: continue
        shape_id=value(child(child(shape,P,"nvSpPr"),P,"cNvPr"),"id")
        for index,run in enumerate(shape.getElementsByTagNameNS(A,"r")):
            fg=flat_color(child(run,A,"rPr"))
            if fg is not None:
                contrast[shape_id,index]=(max(bg,fg)+.05)/(min(bg,fg)+.05)
    return contrast


def protected(doc):
    # Text and linked drawing objects, including screenshot callouts and their coordinates.
    names=("cNvPr","off","ext","chOff","chExt","blip","hlinkClick","hlinkMouseOver","t","tblGrid")
    return tuple(n.toxml() for n in doc.getElementsByTagName("*") if n.localName in names)


def apply(raw, name, edits, scanned=None):
    parts,order,inventory,slots=scanned or scan(raw,name)
    styles={s["id"]:s for s in inventory["styles"]}
    changed, claimed = set(),set()
    if len(edits)>250: raise ValueError("디자인 변경 지시를 공통 서식 단위로 묶어 주세요.")
    signatures={p:protected(parts[p][0]) for p in order}
    old_contrast={p:text_contrast(parts[p][0]) for p in order}
    for edit in edits:
        key=edit["style"]
        if key not in styles: raise ValueError("원본의 designInventory에 있는 서식 ID를 사용해 주세요.")
        pages=set(edit["pages"] or range(1,len(order)+1))
        if not pages.issubset(range(1,len(order)+1)): raise ValueError("원본에 있는 슬라이드 번호를 사용해 주세요.")
        color=edit["color"].removeprefix("#").upper()
        size,font=edit["sizePt"],edit["font"].strip()
        style=styles[key]
        if (color and not re.fullmatch(r"[0-9A-F]{6}",color) or size and not 6<=size<=120 or len(font)>64 or
                any(ord(c)<32 for c in font) or style["type"]!="text" and (size or font)):
            raise ValueError("원본 서식 변경값을 확인해 주세요. 글꼴과 크기는 텍스트에만 지정합니다.")
        if color==style["oldColor"]: color=""
        if size==style["oldSizePt"]: size=0
        if font==style["font"]: font=""
        if not (color or size or font): continue
        for page,node in slots[key]:
            if page not in pages: continue
            if node in claimed: raise ValueError("같은 페이지·서식에는 한 번의 변경 지시로 합쳐 주세요.")
            if style["type"]=="text": recolor_text(node,color,size,font)
            else: node.setAttribute("val",color)
            claimed.add(node)
            changed.add(order[page-1])
    if not changed: raise ValueError("기존과 다른 서식 값을 적용할 슬라이드를 지정해 주세요.")
    output=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(output,"w") as dest:
        dest.comment=src.comment
        for item in src.infolist():
            data=parts[item.filename][0].toxml(encoding="utf-8") if item.filename in changed else src.read(item)
            dest.writestr(item,data)
    result=output.getvalue()
    if len(result)>MAX_INPUT: raise ValueError("수정 파일이 PowerPoint 편집 크기 한도를 넘습니다.")
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(io.BytesIO(result)) as out:
        if (src.namelist()!=out.namelist() or out.testzip() or
                any(src.getinfo(p).CRC!=out.getinfo(p).CRC for p in src.namelist() if p not in changed)):
            raise ValueError("원본의 첨부 미디어·노트·연결 보존 검사에 실패했습니다.")
        for part in changed:
            checked=document_xml.dom(out.read(part))
            contrast=text_contrast(checked)
            if any(contrast.get(k,ratio)<min(3.0,ratio)-.02 for k,ratio in old_contrast[part].items()):
                raise ValueError(f"{order.index(part)+1}쪽의 글자와 도형 배경 대비가 낮아졌습니다. 두 색을 함께 조정해 주세요.")
            if protected(checked)!=signatures[part]:
                raise ValueError("원본의 문구·개체·연결 위치 보존 검사에 실패했습니다.")
    checks=dict(packageReadable=True,slideCount=len(order),restyledPages=len(changed),preservedPictures=sum(p["pictures"] for p in inventory["slides"]),preservedNotes=inventory["notes"])
    stem=Path(name).stem.removesuffix("_디자인수정")
    text="\n".join(f"[[슬라이드 {page}]]\n"+"\n".join("".join(txt(n) for n in nodes) for nodes in parts[p][1].values())
                   for page,p in enumerate(order,1))
    return dict(editedText=text.encode()[:MAX_SOURCE].decode("utf-8","ignore"),name=stem+"_디자인수정.pptx",kind="pptx",size=len(result),data=base64.b64encode(result).decode(),checks=checks)
