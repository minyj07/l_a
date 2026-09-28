"""보안 확인(봇 확인) 페이지 판별 — Cloudflare '잠시만 기다리십시오…' 같은 화면.

점검 도구는 이런 화면을 우회하지 않습니다 (자동 풀이·브라우저 위장 없음).
1. 브라우저가 스스로 확인을 마치면(자동 확인) 이어서 점검하고,
2. 그렇지 않으면 보이는 브라우저 창을 띄워 **사용자가 직접 확인을 마치도록** 기다린 뒤 같은 창에서 이어서 점검하며,
3. 끝내 통과하지 못한 페이지는 '보안 확인 페이지를 통과하지 못해 점검하지 못함'으로 기록합니다.

판별 신호
- 응답 헤더 ``cf-mitigated: challenge`` (Cloudflare 가 확인 화면을 보낼 때 붙이는 헤더)
- 403·429·503 응답 + 확인 화면 표시(``_cf_chl_opt``, ``/cdn-cgi/challenge-platform/h/…/orchestrate/…``, ``challenge-form``)
  또는 확인 화면 제목('Just a moment...', '잠시만 기다리십시오…')
- 일반 페이지에 들어가는 Cloudflare 스크립트(``/cdn-cgi/challenge-platform/scripts/jsd/``)나
  로그인 양식의 Turnstile 위젯만으로는 확인 화면으로 보지 않습니다.
"""

from __future__ import annotations

import re
from typing import Any

CHALLENGE = "challenge"   # 확인을 마치면 통과 (자동 또는 사용자)
BLOCKED = "blocked"       # 접속 차단 (확인으로 풀 수 없음, 예: Cloudflare 오류 1020)

# 확인 화면이 돌려주는 상태 코드 (Cloudflare: 403, 예전 '공격 받는 중' 모드: 503)
STATUSES = (403, 429, 503)

TITLES = ("just a moment", "잠시만 기다리십시오", "잠시만 기다려 주십시오", "checking your browser",
          "checking if the site connection is secure", "attention required! | cloudflare", "one more step",
          "please wait while we verify", "보안 확인")

_MARK_RE = re.compile(
    r"_cf_chl_opt|/cdn-cgi/challenge-platform/h/[^\"']*orchestrate/|__cf_chl_(?:f_tk|rt_tk|tk)|"
    r"id=[\"']?(?:challenge-form|challenge-stage|challenge-running|cf-challenge-running)\b|cf-chl-widget",
    re.I)
# Cloudflare 오류 화면 (1006~1020: IP·규칙 차단, 1015: 요청이 너무 많음) — 확인으로 풀 수 없음
_BLOCK_RE = re.compile(r"you have been blocked|you are being rate limited|error code:?\s*10[0-2]\d\b", re.I)

MESSAGES = {
    CHALLENGE: "보안 확인(Cloudflare 등) 페이지를 통과하지 못해 점검하지 못함",
    BLOCKED: "사이트 보안 설정(Cloudflare 등)이 접속을 차단해 점검하지 못함 — 누리집 운영 기관에 점검 PC 접속 허용을 요청하세요",
}


def title_says(title: str) -> bool:
    t = " ".join((title or "").split()).lower()
    return bool(t) and any(t.startswith(x) or t == x for x in TITLES)


def detect(status: int | None, headers: dict[str, Any] | None, title: str = "", html: str = "") -> str:
    """보안 확인 화면이면 ``challenge``, 접속 차단 화면이면 ``blocked``, 아니면 빈 문자열."""
    h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    if "challenge" in h.get("cf-mitigated", "").lower():
        return CHALLENGE
    # AWS WAF 의 확인·CAPTCHA 화면
    if h.get("x-amzn-waf-action", "").lower() in ("challenge", "captcha"):
        return CHALLENGE
    if status not in STATUSES:
        return ""
    body = (html or "")[:300_000]
    cloudflare = "cloudflare" in h.get("server", "").lower() or "cf-ray" in h or "/cdn-cgi/" in body
    if _MARK_RE.search(body):
        return CHALLENGE
    if cloudflare and status in (403, 429) and _BLOCK_RE.search(body):
        return BLOCKED
    if title_says(title) and cloudflare:
        return CHALLENGE
    return ""


# 열린 페이지가 아직 확인 화면인지 (브라우저에서 1초마다 확인)
STATE_JS = r"""
() => {
  let chl = false;
  try {
    chl = !!window._cf_chl_opt ||
      !!document.querySelector('#challenge-form, #challenge-stage, #challenge-running, #cf-challenge-running') ||
      Array.from(document.scripts).some(s => /\/cdn-cgi\/challenge-platform\/h\/[^"']*orchestrate\//.test(s.src || ''));
  } catch (e) {}
  return {title: document.title || '', chl: chl, ready: document.readyState, url: location.href};
}
"""


def still_challenge(state: dict[str, Any] | None) -> bool:
    """STATE_JS 결과가 아직 확인 화면이면 True (읽지 못했으면 이동 중으로 보고 True)."""
    if not state or str(state.get("url") or "").startswith("about:"):
        return True
    return bool(state.get("chl")) or title_says(str(state.get("title") or "")) or state.get("ready") == "loading"
