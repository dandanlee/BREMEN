"""Read-only Tableau Cloud access using a site-scoped PAT session."""
import csv
import io
import re
import threading
from contextlib import contextmanager, suppress
from itertools import islice
from urllib.parse import quote, unquote, urlencode, urlsplit

from . import connector_api as api

REST = "/api/3.24"
CATEGORIES = {"views": "뷰·시트", "datasources": "게시된 데이터 원본"}
# Signing in twice with one PAT invalidates its previous session.
_session_lock = threading.Lock()


def configure(config):
    raw = config.get("host", "")
    url = urlsplit(raw if "://" in raw else "https://" + raw)
    if url.scheme != "https" or url.username or url.password or url.query:
        raise ValueError("Tableau Cloud의 HTTPS 사이트 주소를 입력해 주세요.")
    base = api.api_host(url.netloc, ("online.tableau.com",))
    site = config.get("site") or ""
    match = re.search(r"(?:^|/)site/([^/?#]+)", url.fragment or url.path)
    if match:
        parsed = unquote(match[1])
        if site and site != parsed:
            raise ValueError("사이트 주소와 입력한 사이트 ID가 다릅니다.")
        site = parsed
    if not site or any(ch in site for ch in "/?#") or not config.get("tokenName"):
        raise ValueError("사이트 ID와 개인 액세스 토큰 이름을 입력해 주세요.")
    return dict(host=base, site=site, tokenName=config["tokenName"])


@contextmanager
def session(config, secret):
    base = api.api_host(config["host"], ("online.tableau.com",))
    with _session_lock:
        result = api.http(base + REST + "/auth/signin", method="POST", payload={"credentials": {
            "personalAccessTokenName": config["tokenName"], "personalAccessTokenSecret": secret,
            "site": {"contentUrl": config["site"]}}})
        credentials = result.get("credentials", {})
        if not credentials.get("token") or not credentials.get("site", {}).get("id"):
            raise ValueError("Tableau 사이트와 개인 액세스 토큰을 확인해 주세요.")
        headers = {"X-Tableau-Auth": credentials["token"]}
        try:
            yield base, base + REST + "/sites/" + quote(credentials["site"]["id"], safe=""), headers
        finally:
            with suppress(ValueError):
                api.http(base + REST + "/auth/signout", method="POST", headers=headers)


def browse(config, secret, parent, search, after):
    with session(config, secret) as (_, site, headers):
        if parent is None:
            return [dict(type="folder", name=name, id=key) for key, name in CATEGORIES.items()], ""
        resource = parent["id"]
        singular = {"views": "view", "datasources": "datasource"}[resource]
        page = int(after or 1)
        if page < 1:
            raise ValueError("목록을 다시 열어 주세요.")
        size = 200 if search else 60
        for _ in range(10):
            params = urlencode({"pageSize": size, "pageNumber": page})
            data = api.http(f"{site}/{resource}?{params}", headers=headers)
            items = []
            for row in (data.get(resource) or {}).get(singular, []):
                context = (row.get("project") or {}).get("name") or row.get("contentUrl", "").split("/")[0]
                name = " / ".join(filter(None, (context if context != row["name"] else "", row["name"])))
                if search.casefold() in name.casefold():
                    items.append(dict(type=singular, name=name, id=row["id"]))
            pagination = data["pagination"]
            more = page * int(pagination["pageSize"]) < int(pagination["totalAvailable"])
            page += 1
            if items or not more:
                break
        return items, str(page) if more else ""


def vds(base, headers, method, item, **params):
    body = {"datasource": {"datasourceLuid": item["id"]}, **params}
    result = api.http(base + "/api/v1/vizql-data-service/" + method,
                      method="POST", headers=headers, payload=body)
    if "error" in result or not isinstance(result.get("data"), list):
        raise ValueError("게시된 원본을 조회하지 못했습니다. 필드 조합과 API 조회 권한을 확인해 주세요.")
    return result["data"]


def columns(config, secret, item):
    with session(config, secret) as (base, _, headers):
        fields = vds(base, headers, "read-metadata", item)
        return list(dict.fromkeys(f["fieldCaption"] for f in fields if f.get("fieldCaption")))


def query(config, secret, item, fields, limit):
    with session(config, secret) as (base, site, headers):
        if item["type"] == "view":
            raw = api.http(site + "/views/" + quote(item["id"], safe="") + "/data",
                           headers={**headers, "Accept": "text/csv"}, raw=True)
            reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
            return next(reader, []), list(islice(reader, limit + 1))
        if not isinstance(fields, list) or not 1 <= len(fields) <= 24 or any(
                f not in item.get("columns", ()) for f in fields):
            raise ValueError("원본에서 조회할 필드를 1~24개 선택해 주세요.")
        records = vds(base, headers, "query-datasource", item,
                      query={"fields": [{"fieldCaption": f} for f in fields]},
                      options={"returnFormat": "OBJECTS", "rowLimit": limit + 1})
        names = list(records[0]) if records else fields
        return names, [[row.get(n) for n in names] for row in records]
