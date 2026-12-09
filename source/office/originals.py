"""Edit selected paragraphs in a copy of the original Office package."""
from . import document_xml
import base64
import io
import os
from pathlib import Path
import re
import stat
import zipfile

from .files import safe_path
from .documents import MAX_INPUT
SUPPORTED = (".docx",".pptx")
NS_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS_SLIDE = "http://schemas.openxmlformats.org/drawingml/2006/main"

def read_selected(path):
    if os.name=="nt":
        initial=os.lstat(path)
        if initial.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or not stat.S_ISREG(initial.st_mode):
            raise ValueError("일반 파일만 선택해 주세요.")
        flags=os.O_RDONLY|os.O_BINARY
    else:
        flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
    with os.fdopen(os.open(path,flags),"rb") as stream:
        if os.name=="nt" and not os.path.samestat(initial,os.fstat(stream.fileno())):
            raise ValueError("선택한 파일이 변경되었습니다.")
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_INPUT:
            raise ValueError("25MB 이내의 Office 파일을 선택해 주세요.")
        raw=stream.read(MAX_INPUT+1)
        if len(raw)>MAX_INPUT:
            raise ValueError("원본이 변경되었습니다. 다시 첨부해 주세요.")
        return raw


def sections(raw, name):
    kind=Path(name).suffix.lower()
    match = r"ppt/slides/[\w.-]+\.xml" if kind==".pptx" else r"word/document\.xml"
    ns=NS_SLIDE if kind==".pptx" else NS_WORD
    result={}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members=archive.infolist()
        if len(members)>3500 or sum(i.file_size for i in members)>85_000_000 or len(set(i.filename for i in members))!=len(members):
            raise ValueError("원본 Office 패키지의 크기와 항목을 확인해 주세요.")
        for part in members:
            if not re.fullmatch(match,part.filename):
                continue
            data=archive.read(part)
            if b"<!DOCTYPE" in data.upper() or len(data)>14_000_000:
                raise ValueError("지원하지 않는 Office 본문입니다.")
            doc=document_xml.dom(data)
            blocks={}
            paragraphs={p:part.filename+"#"+str(n) for n,p in enumerate(doc.getElementsByTagNameNS(ns,"p"),1)}
            for node in doc.getElementsByTagNameNS(ns,"t"):
                if not node.firstChild or node.firstChild.nodeType!=node.TEXT_NODE:
                    continue
                parent=node.parentNode
                while parent is not None and parent not in paragraphs:
                    parent=parent.parentNode
                if parent is not None:
                    blocks.setdefault(paragraphs[parent],[]).append(node)
            result[part.filename]=(doc,blocks)
    return result


def inventory(raw, name):
    rows={k:"".join(t.firstChild.data for t in nodes) for _,blocks in sections(raw,name).values() for k,nodes in blocks.items()}
    if not rows or sum(len(v.encode())+len(k) for k,v in rows.items())>480000:
        raise ValueError("원본 문서의 편집 가능한 본문 분량을 확인해 주세요.")
    return rows


def edit(raw, name, changes):
    if not 1<=len(changes)<=200:
        raise ValueError("실제로 변경할 문구와 위치를 지정해 주세요.")
    parts=sections(raw,name)
    blocks={k:v for _,rows in parts.values() for k,v in rows.items()}
    modified=set()
    for change in changes:
        block, before, after=change["block"],change["before"],change["after"]
        nodes=blocks.get(block,[])
        strings=[n.firstChild.data for n in nodes]
        whole="".join(strings)
        if not before or before==after or whole.count(before)!=1 or len(after)>40000:
            raise ValueError("선택한 단락에서 유일하게 찾을 수 있는 원문을 지정해 주세요. "+block[:160])
        start=whole.index(before);end=start+len(before);offset=0
        for node, word in zip(nodes,strings):
            right=offset+len(word)
            if offset<end and right>start:
                node.firstChild.data=word[:max(0,start-offset)]+(after if offset<=start<right else "")+word[max(0,end-offset):]
                if node.firstChild.data.startswith(" ") or node.firstChild.data.endswith(" "):
                    node.setAttribute("xml:space","preserve")
            offset=right
        modified.add(block.split("#")[0])
    output=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(output,"w") as dest:
        dest.comment=src.comment
        for item in src.infolist():
            data=parts[item.filename][0].toxml(encoding="utf-8") if item.filename in modified else src.read(item)
            dest.writestr(item,data)
    result=output.getvalue()
    with zipfile.ZipFile(io.BytesIO(result)) as check:
        if check.testzip():
            raise ValueError("원본 수정본 무결성 확인에 실패했습니다.")
    kind=Path(name).suffix.lower()[1:]
    report={"packageReadable":True,"editedParagraphs":len({c["block"] for c in changes})}
    if kind=="pptx": report["slideCount"]=len(parts)
    text="\n".join("[["+part+"]]\n"+"\n".join("".join(t.firstChild.data for t in nodes) for nodes in rows.values())
                   for part,(_,rows) in parts.items())
    if len(text.encode())>480000 or len(result)>MAX_INPUT:
        raise ValueError("수정본이 문서 편집 한도를 넘습니다.")
    return dict(name=safe_path(Path(name).name), kind=kind,size=len(result),data=base64.b64encode(result).decode("ascii"),
                checks=report,editedText=text)
