"""Per-request retrieval of public evidence and passages from the user's own files."""
import collections
import datetime as dt
import http.client
import ipaddress
import json
import math
import re
import socket
import ssl
import time
import unicodedata

from .brand import USER_AGENT
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit


NO_WEB = re.compile(r"(?:웹|인터넷|외부|온라인|검색)[\s\S]{0,9}(?:없이|쓰지|찾지|보지|하지\s*마|하지\s*말|금지|제외)|(?:don't|do not|without|no)\s+(?:use |using |search(?:ing)? )?(?:the )?(?:web|internet|online|browsing)", re.I)
LOCAL_ONLY = re.compile(r"(?:첨부|프로젝트|내부|제공|이\s*문서|이\s*파일).{0,22}(?:에서만|만으로|자료만|파일만|문서만|만\s*(?:참고|사용|보고|근거))")
WEB_HINT = re.compile(r"https?://|웹\s*검색|인터넷|공식\s*(?:문서|자료|사이트|발표)|최신|실시간|뉴스|날씨|기온|예보|환율|주가|시세|출처|구글링|찾아\s*(?:봐|보|줘|주|줄)|검색해|릴리스\s*노트|\b(?:weather|forecast|latest|today.s|current price|news|look up|search online|web search|official docs|release notes)\b", re.I)
LOCAL_HINT = re.compile(r"첨부|프로젝트\s*(?:파일|자료|문서)|이\s*(?:파일|문서)|내부\s*(?:문서|자료)|uploaded|attached", re.I)
CITATION = re.compile(r"`{3}[^\n]*\n[\s\S]*?(?:\n[ \t]*`{3}|\Z)|`[^`\n]*`|\[((?:P\d+)?[WD]\d+)\]")


def citation_ids(text):
    return {m[1] for m in CITATION.finditer(text) if m[1]}


def replace_citations(text, replace):
    return CITATION.sub(lambda m: replace(m[1]) if m[1] else m[0], text)


def without_citations(text):
    return replace_citations(text, lambda key: "")


SOURCE_NOUN = r"(?:참고\s*자료|자료|출처|근거|논문|문헌|레퍼런스|기사|문서|sources?|references?|papers?|articles?|studies)"
BROAD = re.compile(r"비교|심층|종합|문헌|체계적|시장\s*조사|동향|검증|compare|systematic|in.depth|comprehensive", re.I)
LINK_ONLY = re.compile(r"(?:링크|주소|URL|원문|페이지|사이트)(?:들)?\s*(?:에서)?만|only\s+(?:these|the (?:provided|given))",re.I)
SOURCE_LIST = re.compile(r"(?:출처|참고\s*자료|참고\s*문헌|논문|원문|링크|자료).{0,28}(?:목록|나열|제시|열거|링크를?\s*(?:달|붙))|(?:list|provide).{0,30}(?:sources|references|papers)",re.I)
MUST_CITE = re.compile(r"인용(?:해|하|할|한|해서|하여)|\bcite\b",re.I)


def source_range(query):
    # Korean native numbers enter only when immediately followed by a source counter.
    native = {"한":1,"두":2,"세":3,"네":4,"다섯":5,"여섯":6,"일곱":7,"여덟":8,"아홉":9,"열":10,"열한":11,"열두":12,
              "열세":13,"열네":14,"열다섯":15,"스무":20}
    query = re.sub(r"(?<![가-힣])("+"|".join(native)+r")(?=\s*(?:개|편|건|곳))",lambda m:str(native[m[1]]),query)
    noun = SOURCE_NOUN
    number = r"(\d{1,4})(?!\d)\s*(?:개|건|편|곳)?(?!\s*(?:장|페이지|쪽|년|월|시간|분|명|%))"
    span = rf"{number}\s*(?:[~～–—-]|에서|부터|to)\s*{number}"
    interval = re.search(rf"{noun}\s*{span}|{span}\s*(?:의\s*)?{noun}", query, re.I)
    if interval:
        lo, hi = [int(n) for n in interval.groups() if n is not None]
        return min(lo,hi), max(lo,hi)
    modifiers = r"(?:(?:공식|서로\s*다른|독립적인|동료평가|official|different|distinct|independent|primary|peer-reviewed)\s*)*"
    pattern = rf"{noun}(?:를|을|는|은|가|의)?\s*(?:최소|최대|적어도|약)?\s*{number}|{number}\s*(?:이상|이하|이내|정도)?\s*(?:의\s*)?{modifiers}{noun}"
    match = re.search(pattern,query,re.I)
    if not match:
        return 0, None
    count = int(match[1] or match[2])
    before, after = query[max(0,match.start()-12):match.end()], query[match.end():match.end()+8]
    if re.match(r"\s*(?:로|에|만)?\s*(?:제한하지|국한하지|보지\s*말|보지\s*마|넘어서|이상으로\s*넓)",query[match.end():]):
        return 0, None
    if re.search(r"최대|이하|이내|up to|at most",before,re.I) or re.match(r"\s*(?:이하|이내)",after):
        return 0, count
    return count, None if re.search(r"최소|이상|적어도|at least",before,re.I) or re.match(r"\s*이상",after) else count


def evidence_context(rows):
    # Keep every source addressable while bounding the text in a single model call.
    share = max(1, 65000 // max(1, len(rows)))
    return [{**r, "text":r["text"][:share]} for r in rows]


def product_training(command):
    return bool(re.search(r"교육|교안|실습|tutorial|training",command,re.I) and
                re.search(r"태블로|tableau|snowflake|power\s*bi|세일즈포스|salesforce|figma|kubernetes|엑셀|excel",command,re.I))


def search_policy(command, mode, has_files):
    if mode not in ("auto", "on", "off"):
        raise ValueError("웹 검색 방식을 다시 선택해 주세요.")
    if mode == "off" or NO_WEB.search(command):
        return "off"
    if LOCAL_ONLY.search(command) and not (re.search(r"https?://",command) and LINK_ONLY.search(command)):
        return "off"
    minimum, maximum = source_range(command)
    if maximum == 0:
        return "off"
    if mode == "on":
        return "pending"
    if has_files and LOCAL_HINT.search(command) and not re.search(r"웹|인터넷|온라인|https?://|공식\s*문서", command):
        return "off"
    return "pending" if not has_files and product_training(command) or WEB_HINT.search(command) or minimum or maximum is not None else "auto"


def tokens(value):
    words = re.findall(r"[가-힣]+|[^\W_]+", unicodedata.normalize("NFKC", value).casefold())
    terms = set()
    for word in words:
        if len(word) < 2:
            continue
        terms.add(word)
        if re.fullmatch("[가-힣]+", word):
            terms.update(word[i:i+2] for i in range(len(word)-1))
    return terms


def passages(body):
    lines, parts, length, start, location = body.splitlines(), [], 0, 1, ""
    for number, line in enumerate(lines, 1):
        marker = re.fullmatch(r"\[\[((?:페이지|슬라이드|시트) .{1,100}?)\]\]", line)
        if marker:
            if parts:
                yield start, end, location, "\n".join(parts)
            location, parts, length = marker[1], [], 0
            continue
        for pos in range(0, max(1, len(line)), 850):
            fragment = line[pos:pos+850]
            if parts and length + len(fragment) > 1100:
                yield start, end, location, "\n".join(parts)
                parts, length = [], 0
            if not parts:
                start = number
            parts.append(fragment)
            length += 1 + len(fragment)
            end = number
    if parts:
        yield start, end, location, "\n".join(parts)


def passage_key(row):
    return tuple(row.get(k) for k in ("scope", "title", "first", "last", "location", "text"))


def document_hits(command, project_files, files, previous=()):
    query = tokens(command)
    chunks, frequency = [], collections.Counter()
    for scope, tree in (("프로젝트", project_files), ("업무 파일", files)):
        for path, body in sorted(tree.items()):
            filename = tokens(path)
            for first, last, location, text in passages(body):
                matched = query & tokens(text)
                name_match = query & filename
                chunks.append((scope, path, first, last, location, text, matched, name_match))
                frequency.update(matched | name_match)
    ranked = []
    for scope, path, first, last, location, text, matched, name_match in chunks:
        if not matched and not name_match:
            continue
        def weight(t):
            return math.log1p(len(chunks) / frequency[t]) * (1.7 if len(t) > 2 else 1)
        score = sum(weight(t) for t in matched) + 1.5 * sum(weight(t) for t in name_match)
        ranked.append((-score, scope, path, first, last, location, text))
    if not ranked and re.search(r"요약|정리|종합|무슨\s*내용|summari[sz]e|overview", command, re.I):
        seen = set()
        for scope, path, first, last, location, text, _, _ in chunks:
            if (scope,path) not in seen:
                ranked.append((0,scope,path,first,last,location,text))
                seen.add((scope,path))
    ordered = sorted(ranked)
    broad = BROAD.search(command) or re.search(r"모든|각각|전체|전부|all (?:files|documents)", command, re.I)
    requested, _ = source_range(command)
    if broad or requested:
        first, rest, seen = [], [], set()
        if broad:
            # Include material even when its filename has no word in common with "all files".
            present = {(v[1],v[2]) for v in ordered}
            for scope,path,start,end,location,body,_,_ in chunks:
                if (scope,path) not in present:
                    ordered.append((0,scope,path,start,end,location,body))
                    present.add((scope,path))
        for row in ordered:
            key = row[1:3]
            (rest if key in seen else first).append(row)
            seen.add(key)
        ordered = (first + rest)[:max(len(first) if broad else 0, requested, 12)]
    else:
        ordered = ordered[:8]
    # A short follow-up need not repeat a keyword. Only cite a passage that
    # exists in the current, already permission-filtered set. New hits win.
    if previous and len(ordered) < 8:
        wanted = {passage_key(row) for row in previous}
        wanted.difference_update(row[1:] for row in ordered)
        for chunk in chunks:
            key = chunk[:6]
            if key in wanted:
                ordered.append((0, *key))
                if len(ordered) == 8:
                    break
    return [dict(id="D"+str(n), kind="document", scope=scope, title=path, first=first, last=last, location=location, text=text)
            for n, (_, scope, path, first, last, location, text) in enumerate(ordered, 1)]


def direct_citations(text, supplied):
    """Native search returns URLs without local citation IDs. Keep supplied IDs, prior references and code intact."""
    def replace(match):
        key = match[1]
        if not key or key.startswith("P") or key in supplied:
            return match[0]
        return "[출처]" if text.startswith("(",match.end()) else ""
    return CITATION.sub(replace,text)


# Only explicit links in the saved answer can be opened via the Mac source action.
# Match one balanced level in URLs (common in map links) just as the renderer does.
ANSWER_LINK = re.compile(r"\[[^\]\n]+\]\(((?:[^()\n]|\([^()\n]*\))+)\)")


def answer_links(text):
    links = {}
    # Code examples are inert in the renderer and must not inflate link totals.
    visible=re.sub(r"```[\s\S]*?(?:```|\Z)|`[^`\n]+`","",text or "")
    for match in ANSWER_LINK.finditer(visible):
        target = match[1]
        raw = target[1:-1] if target.startswith("<") and target.endswith(">") else target
        if not raw.lower().startswith("https://") or not raw.isprintable() or any(c in raw for c in '<>"'):
            continue
        safe = public_url(raw)
        if not safe:
            continue
        host = urlsplit(safe).hostname
        # Browsers also interpret abbreviated, octal and hexadecimal IPv4 forms.
        if re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*",host):
            continue
        fragment = urlsplit(raw).fragment
        links[target] = safe + ("#" + fragment if fragment else "")
    return links


def public_url(raw):
    if not isinstance(raw, str) or len(raw) > 3500 or re.search(r"[\s\\\x00-\x1f]", raw):
        return ""
    try:
        u = urlsplit(raw)
        host = (u.hostname or "").rstrip(".").encode("idna").decode().lower()
        if (u.scheme not in ("http", "https") or u.username is not None or u.password is not None
                or not host or "." not in host or host.endswith((".local", ".internal", ".localhost", ".test"))
                or u.port not in (None, 80 if u.scheme == "http" else 443)):
            return ""
        try:
            if not ipaddress.ip_address(host).is_global:
                return ""
        except ValueError:
            if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", part) for part in host.split(".")):
                return ""
        return urlunsplit((u.scheme, host, u.path or "/", u.query, ""))
    except (ValueError, UnicodeError):
        return ""


def read_public(url, limit=420_000, redirects=3, *, image=False):
    # Pin the connection to the vetted address and keep TLS verification against
    # the real host. Re-evaluate each redirect before making a new connection.
    for _ in range(redirects+1):
        url = public_url(url)
        if not url or not url.startswith("https://"):
            raise ValueError("공개 HTTPS 주소를 확인할 수 없습니다.")
        u = urlsplit(url)
        if image and u.hostname not in ("upload.wikimedia.org", "thumb.wikimedia.org"):
            raise ValueError("Wikimedia 사진 주소가 필요합니다.")
        addresses = socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
            raise ValueError("공개 웹 주소만 읽을 수 있습니다.")
        link = http.client.HTTPSConnection(u.hostname, timeout=6)
        try:
            raw = socket.create_connection((addresses[0][4][0], 443), timeout=5)
            try:
                context = ssl.create_default_context()
                context.minimum_version = ssl.TLSVersion.TLSv1_2
                link.sock = context.wrap_socket(raw, server_hostname=u.hostname)
            except Exception:
                raw.close()
                raise
            link.request("GET", urlunsplit(("", "", u.path, u.query, "")),
                         headers={"User-Agent":USER_AGENT, "Accept-Encoding":"identity"})
            response = link.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                url = urljoin(url, response.getheader("Location") or "")
                continue
            if response.status != 200:
                raise ValueError(f"자료 응답 HTTP {response.status}")
            mime = response.headers.get_content_type()
            if image:
                if mime != "image/jpeg":
                    raise ValueError("지원하는 JPEG 사진이 아닙니다.")
                body = response.read(limit + 1)
                if len(body) > limit or not body.startswith(b"\xff\xd8\xff") or not body.endswith(b"\xff\xd9"):
                    raise ValueError("사진 크기나 형식을 확인해 주세요.")
                return url, mime, body
            if not (mime.startswith("text/") or mime in ("application/json", "application/xhtml+xml")):
                raise ValueError("읽을 수 있는 웹 문서 형식이 아닙니다.")
            body = response.read(limit).decode(response.headers.get_content_charset() or "utf-8", "replace")
            return url, mime, body
        finally:
            link.close()
    raise ValueError("웹 문서의 최종 주소를 확인하지 못했습니다.")


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden, self.title_tag, self.title, self.body = 0, False, [], []
        self.in_main, self.main = 0, []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg", "nav", "footer"):
            self.hidden += 1
        if tag in ("main", "article"):
            self.in_main += 1
        if tag == "title":
            self.title_tag = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg", "nav", "footer"):
            self.hidden = max(0, self.hidden-1)
        if tag in ("main", "article"):
            self.in_main = max(0, self.in_main-1)
        if tag == "title":
            self.title_tag = False

    def handle_data(self, text):
        if not self.hidden and text.strip():
            (self.title if self.title_tag else self.body).append(" ".join(text.split()))
            if self.in_main and not self.title_tag:
                self.main.append(" ".join(text.split()))


def page_evidence(raw, query, overview=False):
    url, mime, body = read_public(raw)
    title = urlsplit(url).hostname
    if "html" in mime:
        page = PageText()
        page.feed(body)
        title = " ".join(page.title)[:180] or title
        body = "\n".join(page.main or page.body)
    hits = document_hits(query, {}, {title: body})
    limit = 3400 if overview else 2400
    selected = sorted(hits[:3 if overview else 2], key=lambda h: h["first"])
    passage = "\n…\n".join(h["text"] for h in selected) or body.strip()[:limit if overview else 1200]
    if len(passage.strip()) < 35:
        raise ValueError("읽을 수 있는 본문이 없습니다.")
    return dict(url=url, title=title, text=passage[:limit])


KOREAN_CITIES = {"서울": (37.5665,126.9780), "부산": (35.1796,129.0756), "인천": (37.4563,126.7052),
                 "대구": (35.8714,128.6014), "대전": (36.3504,127.3845), "광주": (35.1595,126.8526),
                 "울산": (35.5384,129.3114), "제주시": (33.4996,126.5312), "수원": (37.2636,127.0286),
                 "여수": (34.7604,127.6622), "세종": (36.4800,127.2890)}
SKY = {0:"맑음",1:"대체로 맑음",2:"부분적으로 흐림",3:"흐림",45:"안개",48:"착빙 안개",
       51:"약한 이슬비",53:"이슬비",55:"강한 이슬비",56:"약한 어는 이슬비",57:"어는 이슬비",
       61:"약한 비",63:"비",65:"강한 비",66:"약한 어는 비",67:"어는 비",71:"약한 눈",73:"눈",75:"강한 눈",
       77:"싸락눈",80:"약한 소나기",81:"소나기",82:"강한 소나기",85:"약한 소낙눈",86:"강한 소낙눈",
       95:"뇌우",96:"우박 동반 뇌우",99:"강한 우박 동반 뇌우"}


def current_city(query):
    if (not re.search(r"날씨|기온|weather|temperature", query, re.I)
            or re.search(r"예보|내일|모레|어제|지난|다음|주말|이번\s*주|최[고저]|시간대|오[전후]|밤|미세먼지|강수확률|비교|일교차|tomorrow|forecast|week|\d+\s*(?:월|시|일)|공식|기상청|출처.{0,8}제한", query, re.I)):
        return None
    found = [name for name in KOREAN_CITIES if name in query]
    if not found and re.search(r"\bseoul\b", query, re.I):
        found = ["서울"]
    if len(found) != 1:
        return None
    # Leave mixed questions, named neighbourhoods and cross-city requests to
    # the general search. A single city reading cannot answer those faithfully.
    remainder = re.sub(r"지금|현재|오늘|실시간|지금은|날씨|기온|온도|습도|바람|알려|찾아|검색|확인|해줘|해주|주세요|볼래|봐|어때|어떤가|어떻|상태|정보|서울특별시|what|is|the|current|weather|temperature|in|now|seoul|today", "", query, flags=re.I)
    remainder = remainder.replace(found[0], "")
    if re.sub(r"(?:은|는|이|가|의|을|를|좀|지|요|에|서|줘|줘요|해|어|니|인지|런지|한지|까|야|까요|알|래|줄|지금|만|도)|[\W_]", "", remainder, flags=re.I):
        return None
    return found[0]


def current_weather(city):
    lat, lon = KOREAN_CITIES[city]
    url = "https://api.open-meteo.com/v1/forecast?" + urlencode(dict(latitude=lat, longitude=lon,
            current="temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m", timezone="Asia/Seoul", wind_speed_unit="ms"))
    _, _, body = read_public(url, limit=12000)
    data = json.loads(body)
    cur, units = data["current"], data["current_units"]
    kst = dt.timezone(dt.timedelta(hours=9))
    observed = dt.datetime.fromisoformat(cur["time"]).replace(tzinfo=kst)
    if not -900 <= time.time()-observed.timestamp() <= 7200:
        raise ValueError("기상 자료의 기준 시각이 현재와 맞지 않습니다.")
    temp, humidity, wind = (cur[k] for k in ("temperature_2m","relative_humidity_2m","wind_speed_10m"))
    if (not all(isinstance(x,(int,float)) and math.isfinite(x) for x in (temp,humidity,wind))
            or not -95 <= temp <= 65 or not 0 <= humidity <= 100 or not 0 <= wind <= 150
            or units.get("temperature_2m") != "°C" or units.get("relative_humidity_2m") != "%"
            or units.get("wind_speed_10m") != "m/s" or data.get("utc_offset_seconds") != 32400):
        raise ValueError("기상 값 또는 단위를 확인할 수 없습니다.")
    text = (f"{city} · {observed:%Y-%m-%d %H:%M} 한국 시각 · {SKY[cur['weather_code']]} · "
            f"기온 {temp}°C, 습도 {humidity}%, 풍속 {wind}m/s. Open-Meteo의 15분 단위 기상 모델 자료.")
    return dict(title=f"Open-Meteo · {city} 현재 날씨", url=url, text=text, observedAt=observed.isoformat())


def source_identity(url):
    parts = urlsplit(url)
    query = [(k,v) for k,v in parse_qsl(parts.query,keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in ("gclid","fbclid")]
    return urlunsplit((parts.scheme,parts.netloc,parts.path,urlencode(query),""))


def web_sources(items):
    result, seen = [], set()
    for item in items:
        url = public_url(item.get("url"))
        if url and source_identity(url) not in seen and item.get("text", "").strip():
            seen.add(source_identity(url))
            result.append({**item, "id":f"W{len(result)+1}", "kind":"web", "url":url, "checkedAt":int(time.time())})
    return result
