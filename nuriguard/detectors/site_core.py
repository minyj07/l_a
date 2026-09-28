"""사이트 점검 - 적격평가 대상 4종 탐지기 (result.json).

- HOMOGLYPH  닮은꼴 글자 위장 : 키릴·그리스·전각·수학 영숫자 등 유사 문자를 섞은 불법광고 문구
- JAMO       자모 분해       : 음절을 자모로 쪼갠 불법광고 문구 (ㅋㅏㅈㅣㄴㅗ, 조합형 자모 포함)
- TRANSPARENT 투명 텍스트    : 배경색과 같은 글자색, color:transparent, opacity:0, visibility:hidden
- OFFSCREEN  화면 밖 은닉    : display:none, font-size 0~1px, left:-9999px 등 화면 밖 배치,
                              text-indent, 0~1px 상자·clip 잘림

은닉·난독화 기법이 있어도 문구가 불법광고가 아니면 검출하지 않습니다 (예: '본문 바로가기').
location 은 '기법이 적용된 요소'입니다.
- 투명/화면 밖: 숨김 스타일이 지정된 요소 (예: left:-9999px 이 걸린 span)
- 자모/닮은꼴: 변형된 글자를 직접 담고 있는 요소
같은 요소에 두 기법이 겹치면 기법별로 따로 기록합니다.
"""

from __future__ import annotations

from typing import Any, ClassVar, Iterable

from ..core.detector import ElementDetector
from ..site.charclass import confusables, jamo_info
from ..site.model import ElementFinding, FrameSnapshot, PageSnapshot

BLOCKED_ORIGIN_TAGS = {"html", "body", "head"}


def confidence_of(verdict: Any) -> float:
    """표시용 신뢰도: 기법 자체는 확인됐으므로 광고 점수(판정 기준 0.22 전후)를 0.55~0.99 로 환산."""
    if verdict is None:
        return 0.9
    return round(min(0.99, 0.55 + 0.45 * min(1.0, float(verdict.score) / 0.5)), 2)


def _finding(det: ElementDetector, frame: FrameSnapshot, element: int, evidence: str, verdict: Any,
             reason: str, **detail: Any) -> ElementFinding:
    if verdict is not None:
        detail.setdefault("ad_score", verdict.score)
    return ElementFinding(
        technique=det.technique,
        evidence=evidence,
        frame=frame.index,
        element=element,
        confidence=confidence_of(verdict),
        category=verdict.category if verdict is not None else None,
        reason=reason,
        detector=det.id,
        terms=list(verdict.terms) if verdict is not None else [],
        detail={"gray": bool(verdict is not None and not verdict.is_ad), **detail},
        frame_url=frame.url,
    )


def _outermost(frame: FrameSnapshot, findings: list[ElementFinding]) -> list[ElementFinding]:
    """같은 기법으로 검출된 요소가 조상-자손 관계면 바깥 요소만 남김."""
    ids = {f.element for f in findings if f.element is not None}
    out = []
    for f in findings:
        if f.element is None:
            out.append(f)
            continue
        if any(a in ids for a in frame.ancestors(f.element)):
            continue
        out.append(f)
    return out


class _HiddenTechnique(ElementDetector):
    """숨김 기법 공통 로직: 기법이 적용된 요소(origin)별로 묶어 판정."""

    technique: ClassVar[str] = ""
    default_options: ClassVar[dict[str, Any]] = {
        "big_container_chars": 400,   # 이보다 긴 숨김 영역은 메뉴·탭 같은 정상 컨테이너로 보고 안쪽 요소별 판정
        "page_share": 0.6,            # 페이지 텍스트의 60% 이상이 한꺼번에 숨겨지면(로딩 효과 등) 제외
        "include_gray": True,
    }
    option_help: ClassVar[dict[str, str]] = {
        "big_container_chars": "숨김 영역 글자 수가 이보다 많으면 영역 전체 대신 안쪽 요소별로 판정",
        "page_share": "페이지 전체 텍스트 중 이 비율 이상이 한 요소로 숨겨지면 판정에서 제외",
        "include_gray": "애매한 문구도 후보로 올려 sLLM 재확인 (모델이 없으면 제외)",
    }

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out: list[ElementFinding] = []
        big = int(self.options.get("big_container_chars", 400))
        share = float(self.options.get("page_share", 0.6))
        for frame in page.frames:
            total = frame.total_text_len() or 1
            groups: dict[int, list[tuple[Any, str]]] = {}
            for rec in frame.text_elements():
                own = [(h.origin, h.reason) for h in rec.hide if h.technique == self.technique]
                if len(own) > 1:
                    # 같은 글이 여러 요소의 숨김에 걸리면 바깥 요소만 (예: 높이 0·overflow:hidden 상자와 그 안의 글)
                    origins = {o for o, _ in own}
                    own = [(o, r) for o, r in own if not any(a in origins for a in frame.ancestors(o))]
                for origin, reason in own:
                    groups.setdefault(origin, []).append((rec, reason))
            found: list[ElementFinding] = []
            for oi, members in groups.items():
                origin = frame.elements.get(oi)
                tag = frame.tag_of(oi)
                if tag in BLOCKED_ORIGIN_TAGS:
                    continue
                hidden_len = sum(len(m.own) for m, _ in members)
                if total > 200 and hidden_len / total >= share:
                    continue
                reasons = sorted({r for _, r in members})
                text = (origin.full_text if origin is not None else "") or " ".join(m.own for m, _ in members)
                if len(text) > big:
                    # 큰 정상 컨테이너 안에 끼워 넣은 광고: 안쪽 요소별 판정
                    inner: list[ElementFinding] = []
                    for m, r in members:
                        v = ctx.ad(m.full_text, "hidden")
                        if v.is_ad or (v.gray and self.options.get("include_gray", True)):
                            inner.append(_finding(self, frame, m.i, m.full_text, v,
                                                  f"{r} 로 숨겨진 영역 안의 불법광고 문구 · {v.describe()}",
                                                  css=[r], container=oi))
                    found.extend(_outermost(frame, inner))
                    continue
                v = ctx.ad(text, "hidden")
                if v.is_ad and not v.ad_terms and not v.strong_contact and len(members) > 1:
                    # 여러 문장·댓글에 유형 단어가 하나씩 흩어진 정상 언급 → 재확인 후보로
                    ids = {m.i for m, _ in members}
                    tops = [m.full_text for m, _ in members if not any(a in ids for a in frame.ancestors(m.i))]
                    scorer = getattr(ctx, "scorer", None)
                    if scorer is not None and len(tops) > 1 and scorer.separate_mentions(tops, "hidden"):
                        v = v.as_gray("여러 문장에 유형 단어가 하나씩")
                if v.is_ad or (v.gray and self.options.get("include_gray", True)):
                    found.append(_finding(self, frame, oi, text, v,
                                          f"{', '.join(reasons)} · {v.describe()}", css=reasons))
            out.extend(found)
            out.extend(self._hidden_iframes(page, frame, ctx))
        return out

    def _hidden_iframes(self, page: PageSnapshot, frame: FrameSnapshot, ctx: Any) -> list[ElementFinding]:
        """iframe 요소 자체가 숨겨진 경우: iframe 안 문서의 텍스트로 판정."""
        out = []
        for info in frame.iframes:
            hides = [h for h in info.get("hide") or [] if h[0] == self.technique]
            if not hides:
                continue
            child = next((f for f in page.frames if f.parent == frame.index and f.iframe_element == info.get("i")), None)
            if child is None:
                continue
            text = " ".join(r.own for r in child.text_elements())[:3000]
            if not text.strip():
                continue
            v = ctx.ad(text, "hidden")
            if not (v.is_ad or v.gray):
                continue
            origin = int(hides[0][2])
            reasons = sorted({str(h[1]) for h in hides})
            out.append(_finding(self, frame, origin, text, v,
                                f"iframe({info.get('abs') or info.get('src') or ''}) {', '.join(reasons)} · {v.describe()}",
                                css=reasons, iframe=info.get("abs")))
        return out


class TransparentTextDetector(_HiddenTechnique):
    id = "transparent_text"
    name = "투명 텍스트"
    version = "1.0.0"
    author = "NuriGuard"
    technique = "TRANSPARENT"
    description = ("배경색과 같은(대비 1.15:1 이하) 글자색, color:transparent, opacity 0.1 미만, "
                   "visibility:hidden 으로 보이지 않게 만든 불법광고 문구를 찾습니다. "
                   "브라우저가 실제로 계산한 스타일(상속·외부 CSS 포함)로 판정합니다.")


class OffscreenTextDetector(_HiddenTechnique):
    id = "offscreen_text"
    name = "화면 밖 은닉"
    version = "1.0.0"
    author = "NuriGuard"
    technique = "OFFSCREEN"
    description = ("display:none, 글자 크기 0~1px, position:absolute;left:-9999px 처럼 문서 밖 배치, "
                   "text-indent:-9999px, 0~1px 상자·clip 잘림(sr-only), 닫힌 details 로 숨긴 불법광고 문구를 찾습니다.")


class JamoDetector(ElementDetector):
    id = "jamo"
    name = "자모 분해"
    version = "1.0.0"
    author = "NuriGuard"
    technique = "JAMO"
    description = ("음절을 자모로 쪼갠 문구(ㅋㅏㅈㅣㄴㅗ, 조합형·반각 자모)를 다시 조합했을 때 "
                   "불법광고 문구가 되면 검출합니다. 'ㅋㅋㅋ', 'ㅎㅎ' 같은 자음만 쓴 표현은 제외합니다.")
    default_options: ClassVar[dict[str, Any]] = {"include_gray": True}

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out: list[ElementFinding] = []
        for frame in page.frames:
            found = []
            for rec in frame.text_elements():
                info = jamo_info(rec.own)
                if not info.any:
                    continue
                text = rec.full_text
                v = ctx.ad(text, "obfuscated")
                if not (v.is_ad or (v.gray and self.options.get("include_gray", True))):
                    continue
                revealed = ctx.scorer.evasion_terms(text, "no_jamo" if info.cv_pairs else "basic")
                if not info.strong and not revealed:
                    continue
                reason = f"자모 분해: {info.describe()}"
                if revealed:
                    reason += f" → 조합 시 '{', '.join(sorted(revealed)[:4])}'"
                found.append(_finding(self, frame, rec.i, text, v, f"{reason} · {v.describe()}",
                                      jamo=info.describe(), revealed=sorted(revealed)))
            out.extend(_outermost(frame, found))
        return out


class HomoglyphDetector(ElementDetector):
    id = "homoglyph"
    name = "닮은꼴 글자 위장"
    version = "1.0.0"
    author = "NuriGuard"
    technique = "HOMOGLYPH"
    description = ("키릴·그리스·전각·수학 영숫자·원문자 등 닮은꼴 문자나 모음 대신 쓴 영문(ㅋr), 숫자 섞은 영단어(c4sino)로 "
                   "필터를 피한 불법광고 문구를 찾습니다. '（주）' 같은 일반 전각 괄호는 제외합니다.")
    default_options: ClassVar[dict[str, Any]] = {"include_gray": True}

    def detect_page(self, page: PageSnapshot, ctx: Any) -> Iterable[ElementFinding]:
        out: list[ElementFinding] = []
        for frame in page.frames:
            found = []
            for rec in frame.text_elements():
                info = confusables(rec.own)
                if not info.any:
                    continue
                text = rec.full_text
                v = ctx.ad(text, "obfuscated")
                if not (v.is_ad or (v.gray and self.options.get("include_gray", True))):
                    continue
                revealed = ctx.scorer.evasion_terms(text, "basic")
                if not info.strong and not revealed:
                    continue
                reason = f"닮은꼴 문자: {info.describe()}"
                if revealed:
                    reason += f" → 정규화 시 '{', '.join(sorted(revealed)[:4])}'"
                found.append(_finding(self, frame, rec.i, text, v, f"{reason} · {v.describe()}",
                                      confusables=info.describe(), revealed=sorted(revealed)))
            out.extend(_outermost(frame, found))
        return out
