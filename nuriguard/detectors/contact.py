"""연락처·유도 채널 탐지기: 텔레그램/카카오톡/라인 ID, 오픈채팅, 가입코드, 난독화 도메인, 휴대전화 번호.

공공기관 게시물에는 개인 메신저 ID·가입코드·"쩜컴" 같은 표기가 거의 없으므로,
유형 키워드가 없어도 독립적인 광고 신호가 됩니다 (단독 점수는 중간 수준).
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ..core.detector import Phase, PluginKind, TextDetector
from ..core.models import SOURCE_LABELS, DetectorResult, Finding, PageContent, SegmentSource
from ..core.textnorm import compose_jamo, make_snippet, normalize

PATTERNS: list[tuple[str, str, float, re.Pattern[str]]] = [
    ("telegram_id", "텔레그램 ID", 0.45,
     re.compile(r"(?:텔레그램|텔레|텔그|telegram|tg|텔)\s*(?:id|아이디)?\s*[:：\-]?\s*@\s?([a-z][a-z0-9_]{3,31})", re.I)),
    ("telegram_link", "텔레그램 링크", 0.45, re.compile(r"(?:t\.me|telegram\.me|telegram\.dog)/([a-z0-9_+]{4,})", re.I)),
    ("kakao_id", "카카오톡 ID", 0.3,
     re.compile(r"(?:카톡|카카오톡|카카오|kakao|ka톡|k톡)\s*(?:id|아이디)?\s*[:：\-]\s*([a-z0-9_.\-]{3,20})", re.I)),
    ("kakao_id2", "카카오톡 ID", 0.3, re.compile(r"(?:카톡|카카오톡)\s*(?:id|아이디)\s*([a-z0-9_.\-]{3,20})", re.I)),
    ("openchat", "오픈채팅 링크", 0.3, re.compile(r"open\.kakao\.com/o/([a-z0-9]+)", re.I)),
    ("line_id", "라인 ID", 0.3, re.compile(r"(?:라인|line)\s*(?:id|아이디)\s*[:：\-]?\s*([a-z0-9_.\-]{3,20})", re.I)),
    ("wechat_id", "위챗 ID", 0.25, re.compile(r"(?:위챗|wechat)\s*(?:id|아이디)?\s*[:：\-]\s*([a-z0-9_\-]{4,20})", re.I)),
    ("invite_code", "가입/추천 코드", 0.45,
     re.compile(r"(?:가입|추천|추천인|초대|파트너)\s*코드\s*[:：\-]?\s*([a-z0-9]{2,12})", re.I)),
    ("obf_domain", "난독화 도메인 표기", 0.45,
     re.compile(r"([a-z0-9\-]{2,})\s*(?:쩜|점|닷|\(\.\)|\[\.\]|\(dot\)|\[dot\])\s*(com|net|kr|xyz|top|vip|me|io|co|org|cc)\b", re.I)),
    ("domain_change", "도메인/주소 변경 안내", 0.35,
     re.compile(r"(?:도메인|주소|사이트)\s*(?:변경|이전|우회|최신)|(?:우회|최신|변경)\s*(?:주소|도메인|링크)", re.I)),
]
PHONE_RE = re.compile(r"(?<!\d)(01[016789])[\s.\-)]*(\d{3,4})[\s.\-]*(\d{4})(?!\d)")
VIRTUAL_PHONE_RE = re.compile(r"(?<!\d)(050\d)[\s.\-]*(\d{3,4})[\s.\-]*(\d{4})(?!\d)")
SUSPICIOUS_PHONE_SOURCES = {"hidden", "ocr", "comment", "cloaked", "script"}


class ContactDetector(TextDetector):
    id = "contact"
    name = "연락처·유도 채널"
    version = "1.0.0"
    author = "NuriGuard"
    description = "텔레그램/카카오톡/라인 ID, 오픈채팅·텔레그램 링크, 가입코드, '쩜컴' 같은 난독화 도메인, 도메인 변경 안내, 휴대전화 번호를 찾습니다."
    kind: ClassVar[PluginKind] = PluginKind.TEXT
    phase: ClassVar[Phase] = Phase.FINAL
    default_weight = 0.7
    cost = "low"
    default_options: ClassVar[dict[str, Any]] = {"phone_score": 0.08, "phone_hidden_score": 0.25}

    def detect(self, page: PageContent, ctx: Any) -> DetectorResult:
        found: dict[str, tuple[float, str, str, str, str]] = {}
        phones: dict[str, tuple[str, str]] = {}
        for seg in page.iter_segments(self.allowed_sources()):
            norm = compose_jamo(normalize(seg.text))
            if not norm:
                continue
            for key, label, weight, rx in PATTERNS:
                for m in rx.finditer(norm):
                    ident = f"{key}:{m.group(1).lower() if m.groups() and m.group(1) else m.group(0)}"
                    if ident not in found:
                        found[ident] = (weight, label, make_snippet(norm, m.start(), m.end(), 30), seg.source.value, seg.locator)
                    if len(found) > 40:
                        break
            for rx in (PHONE_RE, VIRTUAL_PHONE_RE):
                for m in rx.finditer(norm):
                    num = "-".join(m.groups())
                    if num not in phones or seg.source.value in SUSPICIOUS_PHONE_SOURCES:
                        phones[num] = (seg.source.value, make_snippet(norm, m.start(), m.end(), 30))
        findings: list[Finding] = []
        prod = 1.0
        # 같은 종류는 가장 강한 것 + 추가 개수 소폭 가산
        by_kind: dict[str, list[tuple[float, str, str, str, str]]] = {}
        for ident, item in found.items():
            by_kind.setdefault(item[1], []).append(item)
        for label, items in by_kind.items():
            items.sort(key=lambda x: -x[0])
            w = items[0][0]
            if len(items) > 1:
                w = min(0.7, w + 0.05 * (len(items) - 1))
            prod *= 1.0 - w
            weight, _lbl, snippet, source, locator = items[0]
            findings.append(
                Finding(
                    detector=self.id, category="other", score=round(w, 3),
                    message=f"[{SOURCE_LABELS.get(source, source)}] {label}" + (f" {len(items)}건" if len(items) > 1 else ""),
                    evidence=snippet, source=source, locator=locator,
                )
            )
        phone_hidden = [n for n, (src, _) in phones.items() if src in SUSPICIOUS_PHONE_SOURCES]
        if phones:
            w = float(self.options.get("phone_hidden_score", 0.25)) if phone_hidden else float(self.options.get("phone_score", 0.08))
            w = min(0.35, w + 0.03 * (len(phones) - 1))
            prod *= 1.0 - w
            num, (src, snippet) = next(iter(phones.items())) if not phone_hidden else (phone_hidden[0], phones[phone_hidden[0]])
            findings.append(
                Finding(
                    detector=self.id, category="other", score=round(w, 3),
                    message=f"[{SOURCE_LABELS.get(src, src)}] 휴대전화 번호 {len(phones)}개",
                    evidence=snippet, source=src,
                )
            )
        score = min(0.85, 1.0 - prod)
        return DetectorResult(detector=self.id, score=score, category=None, findings=findings,
                              meta={"contacts": len(found), "phones": len(phones)})
