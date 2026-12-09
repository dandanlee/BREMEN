"""Editable 16:9 PowerPoint layouts. All coordinates below use a 960 × 540 artboard."""
import json
import math
import re
import unicodedata
from xml.sax.saxutils import escape, quoteattr

RULES = """PPTX 파일의 content에는 {"slides":[...]} JSON을 문자열로 넣는다.
최상위 theme은 선택 문자열이다. 장면에 맞춰 lantern(등불·먹색·따뜻한 종이), coast(바다·청록·백사장), garden(숲·녹색·미색), ink(남색·서늘한 회색)를 고른다. 사용자 지정 서식이 있으면 우선한다.
덱에 직접 색을 지정할 때는 최상위 palette에 {"paper":"FFF9F2","ink":"302537","accent":"A54328"}처럼 밝은 바탕, 짙은 글자, 바탕에서 읽히는 강조색의 6자리 HEX를 넣는다. palette가 theme에 우선한다.
장소를 소개하는 표지에서 가로로 잘라도 주요 피사체가 보이면 photoFrame을 panorama로 지정해 사진을 넓게 쓴다. 표지의 기본 photoFrame은 split이다. 분할형 cover와 focus의 photoSide는 left 또는 right다. 사진이 있으면 이쪽에 사진을 놓고 맞은편에 설명을 둔다. stat은 value에 단위를 포함한 핵심 수치 문자열, label에 지표 이름·기준, lead에 해석을 담는다. 확인한 수치를 사용한다.
route는 날짜·지역·이정표의 연결과 세부 활동을 그린다. stops에 2~4개의 정차점을 넣는다. 예: {"period":"첫날","label":"하카타 · 나카스","branches":[{"when":"오후","activity":"하카타에 짐 맡기기"},{"when":"저녁","activity":"강변에서 라멘 한 그릇"}]}. period는 선택이다. 가지는 1~3개이며 짧은 문자열도 쓸 수 있다. 한 장에는 독자가 따라갈 수 있는 하나의 일정 축을 둔다.
cover와 focus는 photoPage에 evidence에서 확인한 Wikimedia Commons의 개별 File: 사진 페이지 URL을 넣을 수 있다. 표지와 본문에는 서로 다른 질문에 답하는 장면을 고른다. 사진 없이도 의미가 통하는 제목과 lead를 쓰고, 장소·기간 등 제목을 보완할 실제 맥락이 있을 때만 kicker를 추가한다.
각 장에 title(핵심 메시지), layout, 선택적 lead(한 문장), source(확인한 자료의 Markdown 링크)를 둔다.
cover는 제목·lead, process는 순서가 있는 2~4개 items, compare는 두 대안, exercise는 '해볼 일'과 '기대 결과' 두 개, cards는 1~4개 항목을 쓴다.
items 형식은 [{"label":"짧은 소제목","detail":"구체적인 설명"}]이다. table은 rows에 표 머리글을 포함한 2차원 배열, bars는 values에 [{"label":"항목","value":12}]와 unit을 쓴다.
한 장에는 한 가지 시각적 논점을 둔다. 실제 데이터와 예시 데이터를 구분하고 장수 상한을 지킨다. 표지 이외의 각 장은 내용에 맞는 레이아웃으로 완성한다."""
LAYOUTS = {"cover","process","compare","exercise","table","bars","cards","focus","route","stat"}
NAVY, TEAL, BLUE, PAPER, INK, MUTED = "102E3B","007F78","235CB5","FAF9F4","142F3B","45616B"
# Paper, dark ink and accent are paired for legible text on each background.
THEMES = {
    "lantern": ("FFF7E9", "302735", "A84020"),
    "coast": ("F3FBFC", "123B50", "086D76"),
    "garden": ("F8F8ED", "243F31", "47672F"),
    "ink": ("F4F6FA", "192D48", "365B89"),
}
EMU = 12700

def contents(source, blocks):
    if source.lstrip().startswith(("{","[")):
        try:
            data=json.loads(source)
        except ValueError as exc:
            raise ValueError("PPTX 슬라이드 JSON의 형식을 확인해 주세요.") from exc
        slides=data.get("slides") if isinstance(data,dict) else data
        if not isinstance(slides,list) or not 1<=len(slides)<=100:
            raise ValueError("PPTX에는 1~100장의 슬라이드가 필요합니다.")
        theme = data.get("theme", "") if isinstance(data, dict) else ""
        pages = [structured(s) for s in slides]
        palette = THEMES.get(theme) if isinstance(theme,str) else None
        if isinstance(data,dict) and "palette" in data:
            colors = data["palette"]
            keys = ("paper","ink","accent")
            if not isinstance(colors,dict) or not all(isinstance(colors.get(k),str) and re.fullmatch(r"#?[0-9a-fA-F]{6}",colors[k]) for k in keys):
                raise ValueError("PPT palette의 paper, ink, accent에 6자리 HEX 색을 지정해 주세요.")
            palette = tuple(colors[k].removeprefix("#").upper() for k in keys)
        if palette:
            for page in pages:
                page["palette"] = palette
        return pages
    pages=[]
    for kind,value in blocks(source):
        if kind=="h1":
            pages.append((value,[]))
        elif not pages:
            raise ValueError("PPTX는 슬라이드 JSON 또는 '# 제목'으로 시작해 주세요.")
        else:
            pages[-1][1].append((kind,value))
    if not 1<=len(pages)<=100:
        raise ValueError("PPTX에는 1~100장의 슬라이드가 필요합니다.")
    return [markdown(title,body,i) for i,(title,body) in enumerate(pages)]

def structured(raw):
    if not isinstance(raw,dict):raise ValueError("각 장에 제목과 레이아웃을 지정해 주세요.")
    def field(key):
        value=raw.get(key,"")
        if not isinstance(value,str):raise ValueError(f"PPTX {key}에는 텍스트가 필요합니다.")
        return value.strip()
    layout=field("layout") or "cards"
    page=dict(title=field("title"),layout=layout,lead=field("lead"),source=field("source"),items=[])
    if not page["title"] or layout not in LAYOUTS:
        raise ValueError("PPTX 제목과 지원하는 레이아웃을 확인해 주세요.")
    items=raw.get("items",[])
    if not isinstance(items,list) or len(items)>4:raise ValueError("한 장의 설명 항목은 최대 4개입니다.")
    for item in items:
        if not isinstance(item,dict) or not isinstance(item.get("label"),str) or not item["label"].strip() or not isinstance(item.get("detail",""),str):
            raise ValueError("PPTX 설명 항목에 label과 detail을 입력해 주세요.")
        page["items"].append((item["label"].strip(),item.get("detail","").strip()))
    if layout in ("compare","exercise") and len(items)!=2 or layout=="process" and len(items)<2 or layout=="cards" and not items:
        raise ValueError("비교·실습은 두 항목, 절차는 2~4단계, 카드는 1~4개 항목을 입력해 주세요.")
    if layout in ("cover","focus","table","bars","stat") and items:
        raise ValueError("이 레이아웃의 설명은 lead에 입력해 주세요.")
    if layout == "route":
        stops = raw.get("stops")
        if not isinstance(stops, list) or not 2 <= len(stops) <= 4 or items:
            raise ValueError("일정 노선에 2~4개의 정차점을 입력해 주세요.")
        page["stops"] = []
        for stop in stops:
            if not isinstance(stop, dict) or not isinstance(stop.get("label"), str) or not stop["label"].strip():
                raise ValueError("각 정차점에 이름을 입력해 주세요.")
            branches = stop.get("branches")
            period = stop.get("period", "")
            if not isinstance(period, str) or not isinstance(branches, list) or not 1 <= len(branches) <= 3:
                raise ValueError("정차점마다 1~3개의 세부 일정을 입력해 주세요.")
            activities = []
            for branch in branches:
                if isinstance(branch, str) and branch.strip():
                    activities.append(("", branch.strip()))
                elif isinstance(branch, dict) and all(isinstance(branch.get(k), str) and branch[k].strip() for k in ("when","activity")):
                    activities.append((branch["when"].strip(), branch["activity"].strip()))
                else:
                    raise ValueError("각 가지에 일정 문구 또는 when과 activity를 입력해 주세요.")
            page["stops"].append(dict(period=period.strip(), label=stop["label"].strip(), branches=activities))
    if layout in ("cover", "focus"):
        page["photoPage"] = field("photoPage")
        page["kicker"] = field("kicker")
        page["photoSide"] = field("photoSide") or ("right" if layout=="cover" else "left")
        if page["photoSide"] not in ("left","right"):
            raise ValueError("사진 위치 photoSide는 left 또는 right입니다.")
    if layout=="cover":
        page["photoFrame"] = field("photoFrame") or "split"
        if page["photoFrame"] not in ("split","panorama"):
            raise ValueError("표지 photoFrame은 split 또는 panorama입니다.")
    if layout=="stat":
        page.update(value=field("value"),label=field("label"))
        if not page["value"] or not page["label"]:
            raise ValueError("핵심 수치 장의 value와 label을 입력해 주세요.")
    if layout=="table":
        rows=raw.get("rows")
        if not isinstance(rows,list) or not 2<=len(rows)<=8 or not all(isinstance(r,list) and 1<=len(r)<=6 for r in rows):
            raise ValueError("표는 머리글을 포함해 2~8행, 1~6열로 나눠 주세요.")
        if any(len(r)!=len(rows[0]) or any(type(c) not in (str,int,float) for c in r) for r in rows):
            raise ValueError("표의 열 수와 셀 값을 확인해 주세요.")
        page["rows"]=[[str(c) for c in row] for row in rows]
    if layout=="bars":
        vals=raw.get("values")
        if not isinstance(vals,list) or not 1<=len(vals)<=6 or any(not isinstance(v,dict) or not isinstance(v.get("label"),str)
            or not v["label"].strip() or type(v.get("value")) not in (int,float) or not math.isfinite(v["value"]) for v in vals):
            raise ValueError("막대에는 이름과 유한한 수치를 가진 항목 1~6개가 필요합니다.")
        page.update(values=vals,unit=field("unit"))
    return page

def markdown(title,body,index):
    # Preserve every line of older sources, including the headings and cells of mixed tables.
    page=dict(title=title,layout="focus",lead="",source="",items=[])
    tables=[v for k,v in body if k=="table"]
    if len(tables)==1 and len(tables[0])<=10 and max(map(len,tables[0]),default=0)<=8:
        page.update(layout="table",rows=tables[0],lead="\n".join(v for k,v in body if k!="table"))
        return page
    items=[]
    for k,v in body:
        if k=="table":
            items.extend(" · ".join(row) for row in v)
        else:
            items.append(v)
    if not items or len(items)==1:
        page.update(layout="cover" if index==0 else "focus",lead="\n".join(items))
    elif len(items)<=4:
        numbered=all(re.match(r"^\d+[.)]\s",v) for v in items)
        procedure=re.search(r"실습\s*(?:[①-⑳]|\d+)|따라\s*하기|작업\s*순서|절차|단계별|walkthrough|step.by.step",title,re.I)
        exercise=len(items)==2 and re.search(r"^(?:•\s*)?(?:기대\s*결과|확인할\s*결과|expected\s+result)\s*[:：]",items[1],re.I)
        comparison=len(items)==2 and re.search(r"비교|차이|\b(?:vs|versus|comparison)\b",title,re.I)
        if exercise:
            page["layout"]="exercise"
        elif numbered or procedure:
            page["layout"]="process"
        elif comparison:
            page["layout"]="compare"
        else:
            page["layout"]="cards"
        for line in items:
            line=re.sub(r"^(?:•|\d+[.)])\s+", "",line)
            parts=re.split(r"\s*[:：]\s+|\s+[—–]\s+",line,maxsplit=1)
            if len(parts)==1 and page["layout"]=="process":
                parts=re.split(r"(?<=[.!?。])\s+(?=\S)",line,maxsplit=1)
            page["items"].append((parts[0],parts[1] if len(parts)>1 else ""))
    else:
        page.update(layout="focus",lead="\n".join(items))
    return page

def units(s):
    return sum(1 if unicodedata.east_asian_width(c) in ("W","F") else .55 for c in s)

def fit(text,w,h,cap,minimum=10):
    # Deck coordinates use points. For Markdown links only the visible label occupies space.
    value=re.sub(r"\[([^\]]+)\]\(https?://[^)]*\)",r"\1",text)
    for size in range(cap,minimum-1,-1):
        lines=sum(max(1,math.ceil(units(s)*size/max(1,w-4))) for s in value.split("\n"))
        if lines*size*1.35<=h:return size
    return minimum

def chart_parts(page):
    from .artifacts import spreadsheet, OFFICE
    vals=page["values"]
    unit=page["unit"]
    caption=unit or "값"
    data=[["항목",caption]]+[[v["label"],v["value"]] for v in vals]
    workbook=spreadsheet(json.dumps({"sheets":[{"name":"Data","rows":data}]},ensure_ascii=False))
    def values(series,column,kind):
        tag="str" if kind=="cat" else "num"
        points="".join(f'<c:pt idx="{i}"><c:v>{escape(str(v))}</c:v></c:pt>' for i,v in enumerate(series))
        numformat="<c:formatCode>General</c:formatCode>" if tag=="num" else ""
        return f'<c:{kind}><c:{tag}Ref><c:f>Data!$' + column + '$2:$' + column + '$' + str(len(series)+1) + f'</c:f><c:{tag}Cache>{numformat}<c:ptCount val="{len(series)}"/>{points}</c:{tag}Cache></c:{tag}Ref></c:{kind}>'
    axis_color='<c:spPr><a:ln w="9525"><a:solidFill><a:srgbClr val="C4D4CE"/></a:solidFill></a:ln></c:spPr>'
    def label_style(size,color):
        return f'<c:txPr><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr sz="{size}"><a:solidFill><a:srgbClr val="{color}"/></a:solidFill><a:latin typeface="Aptos"/><a:ea typeface="맑은 고딕"/></a:defRPr></a:pPr><a:endParaRPr lang="ko-KR"/></a:p></c:txPr>'
    fmt='0.##'+('"'+unit.replace('"','""')+'"' if unit else '')
    numbers=[v["value"] for v in vals]
    zero_bound='<c:min val="0"/>' if min(numbers)>=0 else '<c:max val="0"/>' if max(numbers)<=0 else ''
    chart_accent = page["palette"][2] if page.get("palette") else TEAL
    chart=(f'<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{OFFICE}/relationships"><c:lang val="ko-KR"/><c:chart><c:autoTitleDeleted val="1"/><c:plotArea><c:layout/>'
           '<c:barChart><c:barDir val="bar"/><c:grouping val="clustered"/><c:varyColors val="0"/><c:ser><c:idx val="0"/><c:order val="0"/>'
           +f'<c:tx><c:v>{escape(caption)}</c:v></c:tx><c:spPr><a:solidFill><a:srgbClr val="{chart_accent}"/></a:solidFill><a:ln><a:noFill/></a:ln></c:spPr>'
           +values([v["label"] for v in vals],"A","cat")+values([v["value"] for v in vals],"B","val")
           +f'</c:ser><c:dLbls><c:numFmt formatCode={quoteattr(fmt)} sourceLinked="0"/>'+label_style(1500,INK)+'<c:dLblPos val="outEnd"/><c:showLegendKey val="0"/><c:showVal val="1"/><c:showCatName val="0"/><c:showSerName val="0"/></c:dLbls><c:gapWidth val="85"/><c:axId val="1"/><c:axId val="2"/></c:barChart>'
           +'<c:catAx><c:axId val="1"/><c:scaling><c:orientation val="maxMin"/></c:scaling><c:delete val="0"/><c:axPos val="l"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="low"/>'
           +axis_color+label_style(1500,INK)+'<c:crossAx val="2"/><c:crosses val="autoZero"/><c:lblAlgn val="ctr"/><c:lblOffset val="100"/></c:catAx>'
           +'<c:valAx><c:axId val="2"/><c:scaling><c:orientation val="minMax"/>'+zero_bound+'</c:scaling><c:delete val="0"/><c:axPos val="b"/><c:majorGridlines>'+axis_color+'</c:majorGridlines><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/>'+label_style(1000,MUTED)
           +'<c:crossAx val="1"/><c:crosses val="max"/><c:crossBetween val="between"/></c:valAx></c:plotArea><c:plotVisOnly val="1"/></c:chart><c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr><c:externalData r:id="rId1"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>')
    return chart,workbook


def render(page,index,total,rels,style="intro",photo=None):
    from .artifacts import slide_box,slide_runs,plain
    parts=[]
    serial=1
    def ident():
        nonlocal serial
        serial+=1
        return serial
    def rect(x,y,w,h):
        return tuple(round(v*EMU) for v in (x,y,w,h))
    def solid(ink):
        return '<a:solidFill><a:srgbClr val="'+ink+'"/></a:solidFill>'
    def shape(name,x,y,w,h,color,geom="rect"):
        i=ident()
        x,y,w,h=rect(x,y,w,h)
        parts.append(f'<p:sp><p:nvSpPr><p:cNvPr id="{i}" name="{name}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm><a:prstGeom prst="{geom}"><a:avLst/></a:prstGeom>{solid(color)}<a:ln><a:noFill/></a:ln></p:spPr></p:sp>')
    def text(name,s,x,y,w,h,size=20,ink=INK,bold=False):
        if s:
            size=fit(s,w,h,size)
            parts.append(slide_box(ident(),name,s.split("\n"),rect(x,y,w,h),size*100,ink,rels,bold))
    def table(rows,x,y,w,h):
        cols=max(map(len,rows))
        weights=[min(30,max(8,max(units(str(r[j])) for r in rows if len(r)>j))) for j in range(cols)]
        widths=[w*v/sum(weights) for v in weights]
        grid="".join(f'<a:gridCol w="{round(v*EMU)}"/>' for v in widths)
        matrix=[]
        rowh=h/len(rows)
        for r,row in enumerate(rows):
            cells=[]
            for c,width in enumerate(widths):
                value=str(row[c]) if c<len(row) else ""
                size=fit(value,width-16,rowh-6,17 if len(rows)<6 else 15)
                runs=slide_runs(plain(value),size*100,"FFFFFF" if r==0 else ink,r==0,rels)
                background=ink if r==0 else tint if r%2 else "FFFFFF"
                cells.append('<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p>'+runs+'</a:p></a:txBody><a:tcPr marL="101600" marR="101600" marT="25400" marB="25400" anchor="ctr">'+solid(background)+'</a:tcPr></a:tc>')
            matrix.append(f'<a:tr h="{round(rowh*EMU)}">'+''.join(cells)+'</a:tr>')
        i=ident()
        x,y,w,h=rect(x,y,w,h)
        parts.append(f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{i}" name="편집 가능한 표"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></p:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblPr/><a:tblGrid>{grid}</a:tblGrid>'+''.join(matrix)+'</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')
    layout=page["layout"]
    cover=layout=="cover"
    paper={"casual":"FFF7ED","intro":"FFFFFF","report":"FFFFFF"}[style]
    accent={"casual":"9D3718","intro":"006E69","report":"21486E"}[style]
    ink, body_ink, muted = NAVY, INK, MUTED
    tint = "EDF4F1"
    if page.get("palette"):
        paper, ink, accent = page["palette"]
        body_ink = ink
        muted = "".join(f"{round(int(paper[i:i+2],16)*.22 + int(ink[i:i+2],16)*.78):02X}" for i in (0,2,4))
        tint = "".join(f"{round(int(paper[i:i+2],16)*.92 + int(accent[i:i+2],16)*.08):02X}" for i in (0,2,4))
    def draw_photo(left, top, width, height, crop=""):
        x, y, w, h = rect(left, top, width, height)
        i = ident()
        rels.append(("image", photo["target"]))
        parts.append(f'<p:pic><p:nvPicPr><p:cNvPr id="{i}" name="현장 사진"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="rId{len(rels)}"/>{crop}<a:stretch><a:fillRect/></a:stretch></p:blipFill><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>')

    panorama = bool(cover and photo and page.get("photoFrame")=="panorama")
    dark_footer = cover and (style=="intro" or panorama)
    shape("배경",0,0,960,540,ink if dark_footer else paper)
    if panorama:
        # Center-crop the photo in PowerPoint so the original remains available for editing.
        scale = max(960/photo["width"],330/photo["height"])
        crop_x = round(50000*(1-960/(photo["width"]*scale)))
        crop_y = round(50000*(1-330/(photo["height"]*scale)))
        draw_photo(0,0,960,330,f'<a:srcRect l="{crop_x}" t="{crop_y}" r="{crop_x}" b="{crop_y}"/>')
        kicker = page.get("kicker","")
        text("장면 정보",kicker,44,347,500,21,15,paper,True)
        text("제목",page["title"],42,377 if kicker else 351,505 if page["lead"] else 873,88,41,"FFFFFF",True)
        text("소개",page["lead"],583,359,333,100,20,paper)
        text("사진 저작자와 이용 조건",photo["credit"]+" · 화면에 맞춰 자름",44,469,873,23,11,paper)
    elif photo:
        # Split layouts keep the entire image, including edge subjects.
        photo_left = page.get("photoSide", "right" if cover else "left")=="left"
        panel_w = 557 if cover else 520
        margin = 0 if cover else 44
        panel_x = margin if photo_left else 960-margin-panel_w
        panel_y, panel_h = (0,462) if cover else (56,379)
        scale = min(panel_w/photo["width"], panel_h/photo["height"])
        pw, ph = photo["width"]*scale, photo["height"]*scale
        draw_photo(panel_x+(panel_w-pw)/2, panel_y+(panel_h-ph)/2, pw, ph)
        light = cover and style == "intro"
        tw = 328 if cover else 321
        tx = 960-44-tw if photo_left else 44
        text("장면 정보",page.get("kicker",""),tx,45,tw,30,16,paper if light else accent,True)
        text("제목",page["title"],tx,87,tw,168,43 if cover else 34,"FFFFFF" if light else ink,True)
        text("도입" if cover else "본문",page["lead"],tx,276,tw,162,23 if cover else 20,paper if light else ink)
        cy = panel_y+(panel_h+ph)/2
        shape("사진 출처 바탕",panel_x,cy,panel_w,28,paper)
        text("사진 저작자와 이용 조건",photo["credit"],panel_x+8,cy+4,panel_w-16,23,11,ink)
    elif cover and page.get("routePreview") and style == "intro":
        text("장면 정보",page.get("kicker",""),48,47,522,30,16,paper,True)
        text("제목",page["title"],48,100,522,166,47,"FFFFFF",True)
        text("소개",page["lead"],50,290,507,133,24,"F4F1EA")
        names = page["routePreview"]
        step = 250/(len(names)-1)
        shape("여정 미리보기",620,132,4,252,paper)
        for i, label in enumerate(names):
            y = 132 + step*i
            shape("일정 지점",612,y-8,20,20,paper,"ellipse")
            shape("일정 표시",617,y-3,10,10,accent,"ellipse")
            text("일정 이름",label,649,y-13,269,60,22,"FFFFFF",True)
    elif cover:
        text("장면 정보",page.get("kicker",""),50,26,850,30,16,paper if style=="intro" else accent,True)
        if style=="casual":
            text("제목",page["title"],56,88,850,178,58,accent,True)
            text("도입",page["lead"],60,301,787,132,27,body_ink)
        elif style=="report":
            text("제목",page["title"],48,63,855,109,37,body_ink,True)
            if page["lead"]:
                shape("요약 배경",48,213,864,183,tint if page.get("palette") else "EDF2F6")
                text("보고 요약",page["lead"],70,237,814,135,24,body_ink)
        else:
            text("제목",page["title"],50,108,835,148,48,"FFFFFF",True)
            text("소개",page["lead"],53,293,786,134,25,"D5EAE8")
    else:
        kicker=page.get("kicker","")
        text("장면 정보",kicker,44,22,876,25,15,accent,True)
        text("제목",page["title"],42,54 if kicker else 42,876,68,34 if style!="report" else 29,ink,True)
        if layout=="stat":
            value_width = 486 if page["lead"] else 865
            text("핵심 수치",page["value"],43,154,value_width,153,100,accent,True)
            text("지표 기준",page["label"],48,322,value_width-10,95,23,ink,True)
            if page["lead"]:
                shape("해석 구분선",548,175,3,210,accent)
                text("수치 해석",page["lead"],580,185,334,192,24,ink)
        elif layout=="focus":
            if style=="intro":
                shape("사용 장면",46,153,867,284,tint if page.get("palette") else "EFF6F4")
            text("본문",page["lead"],63,159,827,292,34 if style=="casual" else 26,accent if style=="casual" else ink)
        else:
            lead=page["lead"]
            y=176 if lead else 141
            h=475-y
            text("핵심 메시지",lead,44,113,873,51,19,muted)
            if layout == "route":
                stops = page["stops"]
                col = 872 / len(stops)
                start = 53
                spine = y + 76
                shape("일정 노선",start,spine,col*(len(stops)-1),5,accent)
                has_periods = any(stop["period"] for stop in stops)
                for n, stop in enumerate(stops):
                    x = start + col*n
                    text("날짜",stop["period"],x-6,y-4,col-18,22,15,accent,True)
                    label_y = y+20 if has_periods else y
                    text("정차점 이름",stop["label"],x-6,label_y,col-18,spine-label_y-8,23,ink,True)
                    last = spine + 44 + (len(stop["branches"])-1)*59
                    shape("일정 가지",x+1,spine,3,last-spine,accent)
                    shape("정차점",x-8,spine-8,20,20,accent,"ellipse")
                    shape("정차점 안쪽",x-3,spine-3,10,10,paper,"ellipse")
                    for b, (when,detail) in enumerate(stop["branches"]):
                        by = spine + 44 + 59*b
                        shape("세부 일정 연결",x+1,by,17,3,accent)
                        if when:
                            text("시간대",when,x+24,by-12,col-42,19,13,accent,True)
                        text("세부 일정",detail,x+24,by+7 if when else by-12,col-42,38 if when else 47,18,ink)
            elif layout=="table":
                grid_h=min(h, max(120,len(page["rows"])*40)) if style=="report" else h
                table(page["rows"],44,y,872,grid_h)
            elif layout=="bars":
                rels.append(("chart",f"../charts/chart{index}.xml"))
                if page["unit"]:
                    text("차트 단위","단위  "+page["unit"],46,y,800,20,12,muted)
                    y+=23;h-=23
                x,cy,w,ch=rect(46,y,862,h)
                parts.append(f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{ident()}" name="데이터 편집 가능한 막대 차트"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="{x}" y="{cy}"/><a:ext cx="{w}" cy="{ch}"/></p:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart"><c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" r:id="rId{len(rels)}"/></a:graphicData></a:graphic></p:graphicFrame>')
            elif layout in ("process","compare","exercise","cards"):
                items=page["items"];n=len(items)
                grid=layout=="cards" and n==4
                cols=2 if grid else n
                gap=24 if layout=="process" else 15
                width=(872-(cols-1)*gap)/cols
                for i,(label,detail) in enumerate(items):
                    x=44+(i%cols)*(width+gap);hh=(h-14)/2 if grid else h; yy=y+(i//cols)*(hh+14)
                    dark=layout=="exercise" and i==0
                    if dark or (style=="intro" and i==n-1):
                        shape("항목 패널",x,yy,width,hh,ink if dark else tint if page.get("palette") else "ECF5F3")
                    top=yy+20
                    if layout=="process":
                        shape("단계 번호 바탕",x+14,top,30,30,accent,"ellipse")
                        text("단계 번호",str(i+1),x+23,top+4,17,22,15,"FFFFFF",True)
                        if i<n-1:shape("다음 단계",x+width+5,yy+hh*.5,14,15,"719790","chevron")
                        top+=57
                    labelh=min(hh*.36,70) if detail else yy+hh-top-16
                    text(("실습 입력" if i==0 else "실습 확인") if layout=="exercise" else "항목 제목",label,x+16,top,width-32,labelh,22,"FFFFFF" if dark else body_ink,True)
                    if detail:text("항목 설명",detail,x+16,top+labelh+5,width-32,yy+hh-top-labelh-19,18,"D6EBE8" if dark else muted)
    text("출처",page["source"],44,498,791,30,11,"D6EBE8" if dark_footer else muted)
    text("페이지",f"{index} / {total}",851,499,67,23,12,"E0EFEB" if dark_footer else muted)
    return "".join(parts)
