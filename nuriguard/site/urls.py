"""사이트 점검용 URL 규칙.

모집요강(붙임4 평가 참고사항)의 URL 비교 규칙을 그대로 구현합니다.

- 끝의 ``/`` 유무, ``http``/``https`` 차이, ``#`` 이하는 비교하지 않음
- ``?`` 뒤 쿼리 값이 다르면 다른 페이지, 쿼리 항목 순서만 다르면 같은 페이지
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit

# 페이지가 아닌 파일 (탐색하지 않음)
SKIP_EXTENSIONS = {
    "pdf", "hwp", "hwpx", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf",
    "zip", "rar", "7z", "gz", "tgz", "tar", "bz2", "xz", "egg", "alz",
    "exe", "msi", "apk", "ipa", "dmg", "iso", "bin", "dll", "jar",
    "jpg", "jpeg", "png", "gif", "bmp", "webp", "svg", "ico", "tif", "tiff", "heic", "avif",
    "mp3", "mp4", "m4a", "m4v", "avi", "mov", "wmv", "mkv", "webm", "wav", "ogg", "flac", "flv", "swf",
    "css", "js", "mjs", "map", "json", "xml", "rss", "atom", "csv", "txt",
    "woff", "woff2", "ttf", "eot", "otf",
}

# 상태를 바꿀 수 있는 주소 (방문하지 않음)
DANGEROUS_RE = re.compile(
    r"(log-?out|log_out|sign-?out|sign_out|/delete|delete[_.=/]|[?&](mode|act|action|cmd)=(del|delete|remove|drop)"
    r"|/remove|remove[_.=/]|/destroy|withdraw|/unsubscribe|truncate|/drop[_/]|reset_?password"
    r"|삭제|로그아웃|탈퇴)",
    re.I,
)

_JS_URL_RES = [
    re.compile(r"""(?:location(?:\.href)?|window\.location(?:\.href)?|document\.location(?:\.href)?)\s*=\s*['"]([^'"]+)['"]"""),
    re.compile(r"""location\.(?:replace|assign)\(\s*['"]([^'"]+)['"]"""),
    re.compile(r"""window\.open\(\s*['"]([^'"]+)['"]"""),
    re.compile(r"""['"]((?:https?:)?/[^'"\s]*?\.(?:html?|php|jsp|asp|aspx|do)(?:\?[^'"\s]*)?)['"]"""),
    re.compile(r"""['"]((?:https?:)?/[^'"\s]+\?[^'"\s]*=[^'"\s]*)['"]"""),
]


# 세션 ID (쿠키를 못 쓸 때 서버가 주소에 붙이는 값): /list.do;jsessionid=8F3A…?id=1, ?PHPSESSID=…
# 같은 페이지가 여러 주소로 갈라지고, 결과 url 이 정답의 주소와 달라지므로 떼어 냄
_SESSION_PATH_RE = re.compile(r";(?:jsessionid|phpsessid|sessionid)=[^/?#;]*", re.I)
_SESSION_PARAMS = {"jsessionid", "phpsessid", "sessionid", "aspsessionid", "cfid", "cftoken"}


def strip_session(url: str) -> str:
    """주소에서 세션 ID 를 뗌 (;jsessionid=…, ?PHPSESSID=…)."""
    if not url or ("sess" not in url.lower() and "cfid" not in url.lower()):
        return url
    parts = urlsplit(url)
    path = _SESSION_PATH_RE.sub("", parts.path)
    query = parts.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        kept = [(k, v) for k, v in pairs if k.lower() not in _SESSION_PARAMS]
        if len(kept) != len(pairs):
            query = urlencode(kept, doseq=True)
    return urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


def strip_fragment(url: str) -> str:
    """# 이하와 세션 ID 를 뗀 주소."""
    parts = urlsplit(strip_session(url.strip()))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def _host_port(parts) -> str:
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        port = None
    if port and not ((parts.scheme == "http" and port == 80) or (parts.scheme == "https" and port == 443)):
        return f"{host}:{port}"
    return host


def compare_key(url: str) -> str:
    """두 URL 이 '같은 페이지'인지 비교하기 위한 키 (모집요강 규칙)."""
    if not url:
        return ""
    parts = urlsplit(strip_session(url.strip()))
    host = _host_port(parts)
    path = unquote(parts.path or "")
    path = re.sub(r"/+$", "", path)
    path = quote(path, safe="/:@!$&'()*+,;=-._~")
    pairs = sorted(parse_qsl(parts.query, keep_blank_values=True))
    query = urlencode(pairs, doseq=True)
    return host + path + ("?" + query if query else "")


def same_page(a: str, b: str) -> bool:
    return compare_key(a) == compare_key(b)


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def site_key(url: str) -> str:
    """같은 사이트 판단용 (호스트+포트, 스킴 무시)."""
    try:
        return _host_port(urlsplit(url))
    except ValueError:
        return ""


def _registrable(host: str) -> str:
    try:
        from ..core.domains import registrable_domain

        return registrable_domain(host)
    except Exception:  # pragma: no cover
        parts = host.split(".")
        return ".".join(parts[-2:])


def _strip_www(key: str) -> str:
    return key[4:] if key.startswith("www.") else key


def in_scope(url: str, entry_url: str, scope: str = "host") -> bool:
    """탐색 범위: host(같은 호스트·포트, www. 유무 무시), domain(같은 등록 도메인), prefix(진입 경로 하위)."""
    if not url.lower().startswith(("http://", "https://")):
        return False
    if scope == "domain":
        return _registrable(host_of(url)) == _registrable(host_of(entry_url))
    if _strip_www(site_key(url)) != _strip_www(site_key(entry_url)):
        return False
    if scope == "prefix":
        base = urlsplit(entry_url).path or "/"
        base = base if base.endswith("/") else base.rsplit("/", 1)[0] + "/"
        return (urlsplit(url).path or "/").startswith(base)
    return True


def extension_of(url: str) -> str:
    path = urlsplit(url).path
    last = path.rsplit("/", 1)[-1]
    if "." not in last:
        return ""
    return last.rsplit(".", 1)[-1].lower()


def is_crawlable(url: str) -> bool:
    low = url.lower()
    if not low.startswith(("http://", "https://")):
        return False
    if extension_of(url) in SKIP_EXTENSIONS:
        return False
    if DANGEROUS_RE.search(unquote(url)):
        return False
    return True


def urls_from_script(code: str, base: str) -> list[str]:
    """onclick / data-href 등에 들어 있는 이동 주소 추출."""
    out: list[str] = []
    if not code:
        return out
    for rx in _JS_URL_RES:
        for m in rx.finditer(code):
            raw = m.group(1).strip()
            if not raw or raw.startswith(("javascript:", "#", "mailto:", "tel:")):
                continue
            try:
                out.append(urljoin(base, raw))
            except ValueError:
                continue
    # data-href="..." 처럼 주소만 들어 있는 경우
    stripped = code.strip()
    if stripped.startswith(("/", "http://", "https://", "./", "../")) and " " not in stripped:
        out.append(urljoin(base, stripped))
    return out


def normalize_link(href: str, base: str) -> str:
    """링크를 절대 주소로 바꾸고 # 이하 제거."""
    if not href:
        return ""
    href = href.strip()
    if href.lower().startswith(("javascript:", "mailto:", "tel:", "data:", "about:", "blob:")):
        return ""
    try:
        absu = urljoin(base, href)
    except ValueError:
        return ""
    return strip_fragment(absu)


# 달력·일정 주소의 날짜 쿼리 (예: ym=202610, year=2026&month=10, searchDate=2026-10-01)
_DATE_KEY_RE = re.compile(r"^[a-z_]{0,8}?(year|yr|yyyy|month|mon|mm|ym|yymm|yyyymm|ymd|yyyymmdd|date|day|dd|dt|week)$", re.I)
_DATE_VAL_RE = re.compile(r"^((19|20)\d{2}([-./]?\d{1,2}){0,2}|\d{1,2})$")


def date_step(ref: str, link: str) -> bool:
    """link 가 ref 와 날짜 값만 다른 주소인지 (달력의 '이전 달·다음 달' 링크처럼 끝없이 이어지는 주소 판별)."""
    try:
        a, b = urlsplit(ref), urlsplit(link)
    except ValueError:
        return False
    if (a.hostname or "").lower() != (b.hostname or "").lower():
        return False
    qa = dict(parse_qsl(a.query, keep_blank_values=True))
    qb = dict(parse_qsl(b.query, keep_blank_values=True))
    if a.path.rstrip("/") == b.path.rstrip("/"):
        diff = [k for k in set(qa) | set(qb) if qa.get(k) != qb.get(k)]
        return bool(diff) and all(_DATE_KEY_RE.match(k) and _DATE_VAL_RE.match(qb.get(k) or qa.get(k) or "") for k in diff)
    # 경로에 날짜가 들어간 달력: /calendar/2026/10 → /calendar/2026/11
    pa, pb = a.path.strip("/").split("/"), b.path.strip("/").split("/")
    if len(pa) != len(pb) or qa != qb:
        return False
    diff = [(x, y) for x, y in zip(pa, pb) if x != y]
    return (bool(diff) and all(re.fullmatch(r"\d{1,8}", x) and re.fullmatch(r"\d{1,8}", y) for x, y in diff)
            and any(re.fullmatch(r"(19|20)\d{2}(\d{2}){0,2}", s) for s in pb))


# 목록 상태(쪽 번호·검색어·정렬 등)만 나타내는 쿼리 이름 - 같은 게시글을 여러 주소로 연결할 때 붙는 값
LIST_STATE_PARAMS = {
    "page", "pageindex", "pageno", "pagenum", "pagenumber", "cpage", "curpage", "currpage", "currentpage", "npage",
    "pg", "start", "offset", "limit", "rows", "listsize", "pagesize", "perpage", "pageunit", "recordcountperpage",
    "searchcnd", "searchwrd", "searchkeyword", "searchcondition", "searchtype", "searchword", "keyword", "kwd",
    "sort", "order", "orderby", "sortorder", "sortfield", "listtype", "viewtype", "sca", "stx", "sfl", "sop", "spt",
    "sst", "sod", "menuno", "menuid", "mid", "tab", "ref", "from", "utm_source", "utm_medium", "utm_campaign",
}
_INDEX_RE = re.compile(r"/(index|default)\.(html?|php|jsp|asp|aspx|do)$", re.I)


def alias_key(url: str) -> str:
    """같은 페이지를 가리키는 다른 주소(목록 상태 쿼리, index 파일)를 하나로 묶는 키."""
    if not url:
        return ""
    parts = urlsplit(strip_session(url.strip()))
    host = _host_port(parts)
    path = _INDEX_RE.sub("/", unquote(parts.path or ""))
    path = re.sub(r"/+$", "", path)
    pairs = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.lower() not in LIST_STATE_PARAMS)
    query = urlencode(pairs, doseq=True)
    return host + path + ("?" + query if query else "")
