"""도메인 평판 유틸리티 (허용/차단 목록, 의심 TLD, 단축 URL, 도메인 내 의심 단어).

목록 파일: ``resources/domains/*.txt`` 와 사용자 폴더 ``data/domains/*.txt``
  - allowlist.txt  : 신뢰 도메인 (정부·포털·SNS 등) - 하위 도메인 포함
  - blocklist.txt  : 알려진 불법광고 도메인 - 하위 도메인 포함
  - shorteners.txt : 단축 URL 서비스
  - suspicious_tlds.txt : "tld 가중치" 형식
한 줄에 하나, ``#`` 뒤는 주석.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .. import app_paths

log = logging.getLogger("nuriguard.domains")

# 2단계 공공/국가 도메인 접미사 (등록 가능 도메인 계산용)
_MULTI_LEVEL_SUFFIXES = {
    "go.kr", "or.kr", "co.kr", "ac.kr", "ne.kr", "re.kr", "pe.kr", "mil.kr", "hs.kr", "ms.kr",
    "es.kr", "sc.kr", "kg.kr", "seoul.kr", "busan.kr", "daegu.kr", "incheon.kr", "gwangju.kr",
    "daejeon.kr", "ulsan.kr", "sejong.kr", "gyeonggi.kr", "gangwon.kr", "chungbuk.kr",
    "chungnam.kr", "jeonbuk.kr", "jeonnam.kr", "gyeongbuk.kr", "gyeongnam.kr", "jeju.kr",
    "co.jp", "or.jp", "ne.jp", "ac.jp", "go.jp", "com.cn", "net.cn", "org.cn", "gov.cn",
    "co.uk", "org.uk", "ac.uk", "gov.uk", "com.au", "net.au", "org.au", "com.tw", "com.hk",
    "com.sg", "com.ph", "com.vn", "co.th", "in.th", "com.br",
}

# 도메인 이름 안의 의심 단어 (영문 표기)
DEFAULT_DOMAIN_TOKENS: dict[str, tuple[str, float]] = {
    "casino": ("gambling", 0.55),
    "baccarat": ("gambling", 0.55),
    "bacara": ("gambling", 0.55),
    "bakara": ("gambling", 0.55),
    "toto": ("gambling", 0.35),
    "totosite": ("gambling", 0.6),
    "slot": ("gambling", 0.35),
    "holdem": ("gambling", 0.45),
    "poker": ("gambling", 0.35),
    "powerball": ("gambling", 0.5),
    "betting": ("gambling", 0.5),
    "bet": ("gambling", 0.25),
    "jackpot": ("gambling", 0.35),
    "mukti": ("gambling", 0.45),
    "meoktwi": ("gambling", 0.5),
    "muktu": ("gambling", 0.45),
    "sureman": ("gambling", 0.35),
    "evolution": ("gambling", 0.3),
    "porn": ("adult", 0.6),
    "yadong": ("adult", 0.6),
    "sex": ("adult", 0.4),
    "xxx": ("adult", 0.4),
    "adult": ("adult", 0.25),
    "opsite": ("adult", 0.55),
    "anma": ("adult", 0.35),
    "hookup": ("adult", 0.45),
    "loan": ("loan", 0.3),
    "daechul": ("loan", 0.4),
    "viagra": ("medicine", 0.6),
    "cialis": ("medicine", 0.6),
    "pharm": ("medicine", 0.25),
    "replica": ("fraud", 0.35),
    "backlink": ("fraud", 0.45),
}

DEFAULT_SUSPICIOUS_TLDS: dict[str, float] = {
    "xyz": 0.3, "top": 0.3, "vip": 0.3, "club": 0.2, "bet": 0.5, "casino": 0.6, "poker": 0.5,
    "win": 0.3, "icu": 0.3, "live": 0.15, "fun": 0.2, "site": 0.15, "online": 0.15, "buzz": 0.3,
    "monster": 0.3, "click": 0.25, "link": 0.2, "work": 0.2, "loan": 0.4, "cc": 0.2, "ws": 0.2,
    "tk": 0.35, "ml": 0.35, "ga": 0.35, "cf": 0.35, "gq": 0.35, "pw": 0.3, "sbs": 0.3, "cfd": 0.3,
    "cyou": 0.3, "rest": 0.2, "bond": 0.25, "lol": 0.25, "games": 0.25, "sex": 0.6, "xxx": 0.6,
    "porn": 0.6, "adult": 0.5,
}

DEFAULT_SHORTENERS = {
    "bit.ly", "bitly.com", "t.ly", "tinyurl.com", "is.gd", "v.gd", "goo.gl", "han.gl", "me2.do",
    "vo.la", "url.kr", "c11.kr", "buly.kr", "zrr.kr", "shorturl.at", "rebrand.ly", "cutt.ly",
    "tiny.cc", "ow.ly", "t.co", "s.id", "rb.gy", "linktr.ee", "lrl.kr", "muz.so",
}

DEFAULT_ALLOWLIST = {
    # 공공
    "go.kr", "gov.kr", "korea.kr", "mil.kr", "or.kr", "ac.kr", "re.kr", "kr.gov",
    # 포털/서비스
    "naver.com", "naver.net", "pstatic.net", "daum.net", "kakao.com", "kakaocdn.net", "google.com",
    "googleapis.com", "gstatic.com", "googletagmanager.com", "google-analytics.com", "youtube.com",
    "youtu.be", "ytimg.com", "facebook.com", "fbcdn.net", "instagram.com", "twitter.com", "x.com",
    "apple.com", "microsoft.com", "windows.com", "adobe.com", "w3.org", "jquery.com",
    "jsdelivr.net", "cloudflare.com", "cdnjs.cloudflare.com", "unpkg.com", "bootstrapcdn.com",
    "wikipedia.org", "nate.com", "tistory.com", "blog.naver.com", "band.us", "kakaocorp.com",
}


def host_of(url: str) -> str:
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return host.lower().rstrip(".")


def registrable_domain(host: str) -> str:
    host = (host or "").lower().strip(".")
    if not host:
        return ""
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    last2 = ".".join(parts[-2:])
    if last2 in _MULTI_LEVEL_SUFFIXES:
        return ".".join(parts[-3:])
    return last2


def is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def same_site(host_a: str, host_b: str) -> bool:
    return bool(host_a) and registrable_domain(host_a) == registrable_domain(host_b)


def _read_list(path: Path) -> list[str]:
    items: list[str] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                items.append(line.lower())
    except OSError:
        pass
    return items


@dataclass
class DomainVerdict:
    host: str
    score: float = 0.0
    category: str | None = None
    reasons: list[str] = field(default_factory=list)
    allowlisted: bool = False
    blocklisted: bool = False


class DomainLists:
    def __init__(
        self,
        allow: set[str] | None = None,
        block: set[str] | None = None,
        shorteners: set[str] | None = None,
        tlds: dict[str, float] | None = None,
        tokens: dict[str, tuple[str, float]] | None = None,
    ) -> None:
        self.allow = set(allow or DEFAULT_ALLOWLIST)
        self.block = set(block or set())
        self.shorteners = set(shorteners or DEFAULT_SHORTENERS)
        self.tlds = dict(tlds or DEFAULT_SUSPICIOUS_TLDS)
        self.tokens = dict(tokens or DEFAULT_DOMAIN_TOKENS)
        self._token_re = re.compile("|".join(sorted((re.escape(t) for t in self.tokens), key=len, reverse=True)))

    @classmethod
    def load_default(cls) -> "DomainLists":
        dirs = [app_paths.resources_dir() / "domains", app_paths.data_dir() / "domains"]
        allow, block, short = set(DEFAULT_ALLOWLIST), set(), set(DEFAULT_SHORTENERS)
        tlds = dict(DEFAULT_SUSPICIOUS_TLDS)
        for d in dirs:
            if not d.is_dir():
                continue
            allow.update(_read_list(d / "allowlist.txt"))
            block.update(_read_list(d / "blocklist.txt"))
            short.update(_read_list(d / "shorteners.txt"))
            for line in _read_list(d / "suspicious_tlds.txt"):
                parts = line.split()
                try:
                    tlds[parts[0].lstrip(".")] = float(parts[1]) if len(parts) > 1 else 0.3
                except (ValueError, IndexError):
                    continue
        return cls(allow, block, short, tlds)

    @staticmethod
    def _matches(host: str, domains: set[str]) -> bool:
        if host in domains:
            return True
        parts = host.split(".")
        for i in range(1, len(parts)):
            if ".".join(parts[i:]) in domains:
                return True
        return False

    def is_allowed(self, host: str) -> bool:
        return bool(host) and self._matches(host, self.allow)

    def is_blocked(self, host: str) -> bool:
        return bool(host) and self._matches(host, self.block)

    def is_shortener(self, host: str) -> bool:
        return bool(host) and self._matches(host, self.shorteners)

    def assess(self, host: str) -> DomainVerdict:
        """호스트 이름만으로 의심 점수 산정 (0~1)."""
        host = (host or "").lower()
        v = DomainVerdict(host=host)
        if not host:
            return v
        if self.is_blocked(host):
            v.blocklisted = True
            v.score = 0.95
            v.reasons.append("차단 목록 도메인")
            return v
        if self.is_allowed(host):
            v.allowlisted = True
            return v
        probs: list[float] = []
        if is_ip(host):
            probs.append(0.3)
            v.reasons.append("IP 주소로 된 링크")
        if self.is_shortener(host):
            probs.append(0.3)
            v.reasons.append("단축 URL")
        tld = host.rsplit(".", 1)[-1]
        if tld in self.tlds:
            probs.append(self.tlds[tld])
            v.reasons.append(f"의심 최상위도메인 .{tld}")
        name = registrable_domain(host)
        label = name.split(".")[0] if name else host
        # 퓨니코드(한글 도메인) 디코드
        if "xn--" in host:
            try:
                decoded = host.encode("ascii").decode("idna")
                v.reasons.append(f"국제화 도메인({decoded})")
                label = label + " " + decoded
            except (UnicodeError, ValueError):
                pass
        best_cat, best_w = None, 0.0
        for m in self._token_re.finditer(label):
            cat, w = self.tokens[m.group()]
            if w > best_w:
                best_cat, best_w = cat, w
        if best_w:
            probs.append(best_w)
            v.category = best_cat
            v.reasons.append("도메인에 의심 단어 포함")
        digits = sum(ch.isdigit() for ch in label)
        if digits >= 3 and len(label) <= 20:
            probs.append(0.15)
            v.reasons.append("숫자가 많은 도메인")
        if label.count("-") >= 2:
            probs.append(0.08)
        prod = 1.0
        for p in probs:
            prod *= 1.0 - p
        v.score = round(1.0 - prod, 4)
        return v
