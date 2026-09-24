"""sLLM 재검증 프롬프트.

모델에게 한 글자(A~G 또는 N)로만 답하게 하고, 다음 토큰 확률에서
불법광고 확률 = P(A..G) / P(A..G, N) 을 계산합니다. (생성 없이 1회 추론 → CPU 에서 빠름)
"""

from __future__ import annotations

from typing import Any

from ..core.models import AggregateResult, PageContent, SegmentSource

CHOICES: dict[str, str | None] = {
    "A": "gambling",
    "B": "adult",
    "C": "loan",
    "D": "drug",
    "E": "medicine",
    "F": "fraud",
    "G": "other",
    "N": None,
}

SYSTEM_PROMPT = (
    "당신은 공공기관 웹사이트 게시물을 검수하는 담당자입니다. "
    "주어진 페이지 내용에 불법 광고가 있는지 판정합니다. "
    "불법 광고란 불법 도박, 성매매·음란물, 불법 대출·현금화, 마약류 판매, 불법 의약품 판매, "
    "위조·대포통장·개인정보 거래·투자 사기 등을 홍보하거나 연락처·사이트 주소로 유도하는 글입니다. "
    "기관 공지, 정책·행사 안내, 불법 행위를 경고하는 예방·단속·캠페인 안내, 합법 상품 소개는 정상입니다."
)

ANSWER_GUIDE = (
    "답은 아래 중 하나의 영문 대문자 한 글자로만 하세요.\n"
    "A: 불법 도박 광고\n"
    "B: 성매매·음란 광고\n"
    "C: 불법 대출·현금화 광고\n"
    "D: 마약류 판매 광고\n"
    "E: 불법 의약품 판매 광고\n"
    "F: 위조·불법거래·투자사기 광고\n"
    "G: 기타 불법 광고\n"
    "N: 정상 (불법 광고 아님)"
)


def _similar(a: str, b: str) -> bool:
    """근거 문장 중복 판단 (글자 bigram 자카드 유사도)."""
    def grams(t: str) -> set[str]:
        t = t.replace("…", "").replace(" ", "")
        return {t[i:i + 2] for i in range(max(1, len(t) - 1))}

    ga, gb = grams(a), grams(b)
    if not ga or not gb:
        return False
    return len(ga & gb) / len(ga | gb) >= 0.5


def _clip(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def build_user_prompt(page: PageContent, prelim: AggregateResult | None, detector_results: dict[str, Any] | None,
                      max_chars: int = 1200) -> str:
    """페이지에서 판단에 필요한 핵심 근거만 골라 짧은 프롬프트를 만든다."""
    budget = max(300, int(max_chars))
    parts: list[str] = []
    title = _clip(page.title, 120)
    if title:
        parts.append(f"[페이지 제목] {title}")

    evidence: list[str] = []
    suspicious_locators: set[str] = set()
    if detector_results:
        findings = []
        for res in detector_results.values():
            findings.extend(getattr(res, "findings", []) or [])
        findings.sort(key=lambda f: -f.score)
        for f in findings:
            if f.locator:
                suspicious_locators.add(f.locator)
            ev = _clip(f.evidence or f.message, 160)
            if ev and not any(_similar(ev, e) for e in evidence):
                evidence.append(ev)
            if len(evidence) >= 5:
                break
    if evidence:
        parts.append("[의심 구간]\n" + "\n".join(f"- {e}" for e in evidence))

    used = sum(len(p) for p in parts)
    sections = [
        ("이미지 속 글자(OCR)", SegmentSource.OCR, 0.3),
        ("숨겨진 영역", SegmentSource.HIDDEN, 0.25),
        ("본문", SegmentSource.VISIBLE, 0.45),
        ("텍스트", SegmentSource.PLAIN, 0.6),
    ]
    remaining = max(200, budget - used)
    for label, source, share in sections:
        segs = list(page.iter_segments([source]))
        # 탐지 근거가 나온 구간(의심 구간)을 앞에 배치 → 잘려도 핵심이 남도록
        segs.sort(key=lambda sg: 0 if sg.locator in suspicious_locators else 1)
        text = " / ".join(sg.text for sg in segs if sg.text.strip())
        if not text.strip():
            continue
        parts.append(f"[{label}] {_clip(text, max(80, int(remaining * share)))}")

    body = "\n".join(parts)
    body = body[: budget + 200]
    return f"다음은 공공기관 웹사이트 한 페이지에서 추출한 내용입니다.\n\n{body}\n\n{ANSWER_GUIDE}"


def probs_to_result(probs: dict[str, float]) -> tuple[float, str | None, str]:
    """선택지 확률 → (불법광고 확률, 유형, 최다 선택지)."""
    total = sum(max(0.0, v) for v in probs.values())
    if total <= 0:
        return 0.5, None, "?"
    norm = {k: max(0.0, v) / total for k, v in probs.items()}
    p_illegal = 1.0 - norm.get("N", 0.0)
    illegal = {k: v for k, v in norm.items() if k != "N"}
    best = max(illegal.items(), key=lambda kv: kv[1])[0] if illegal else "N"
    top = max(norm.items(), key=lambda kv: kv[1])[0]
    return p_illegal, CHOICES.get(best), top
