"""Resolve only attributed Commons photographs from the job's public evidence."""
import http.client
import json
import re
from html import unescape
from urllib.parse import unquote, urlencode, urlsplit

from . import retrieval

def file_title(url):
    u = urlsplit(retrieval.public_url(url))
    path = unquote(u.path)
    if u.scheme == "https" and u.hostname == "commons.wikimedia.org" and path.startswith("/wiki/File:"):
        return path[6:].replace("_", " ")
    return ""

def fetch_photo(title, page):
    query = urlencode(dict(action="query", format="json", titles=title, prop="imageinfo",
                           iiprop="url|extmetadata|mime", iiurlwidth=960))
    _, _, body = retrieval.read_public("https://commons.wikimedia.org/w/api.php?" + query)
    result = next(iter(json.loads(body)["query"]["pages"].values()))
    info = result["imageinfo"][0]
    meta = info["extmetadata"]
    license_name = meta["LicenseShortName"]["value"]
    if info["mime"] != "image/jpeg" or not re.fullmatch(r"CC (?:BY(?:-SA)? [1-4]\.0|0)|CC0|Public domain", license_name, re.I):
        return None
    credit = unescape(re.sub(r"<[^>]*>", "", meta.get("Attribution", {}).get("value") or meta.get("Artist", {}).get("value", "")))
    credit = " ".join(credit.split())
    if len(credit) > 200 or not credit:
        return None
    license_url = retrieval.public_url(meta.get("LicenseUrl", {}).get("value", ""))
    license_text = f"[{license_name}]({license_url})" if license_url else license_name
    width, height = int(info["thumbwidth"]), int(info["thumbheight"])
    if min(width, height) <= 0 or max(width, height) > 10000:
        return None
    _, _, image = retrieval.read_public(info["thumburl"], limit=1_500_000, image=True)
    return dict(data=image, width=width, height=height, credit=f"{credit} · {license_text} · [사진 원본]({page})")

def resolver(evidence, stop):
    pages = {file_title(row.get("url")):row["url"] for row in evidence.get("web", []) if file_title(row.get("url"))}
    cache = {}
    def resolve(page):
        title = file_title(page)
        if title not in pages or stop.is_set():
            return None
        if title not in cache and len(cache) < 3:
            try:
                cache[title] = fetch_photo(title, pages[title])
            except (OSError, ValueError, KeyError, TypeError, IndexError, StopIteration, http.client.HTTPException):
                cache[title] = None
        return cache.get(title)
    return resolve
