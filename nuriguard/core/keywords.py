"""불법광고 키워드 사전 로드 및 매칭 엔진.

- 사전: ``resources/keywords/*.yaml`` + 사용자 사전 ``data/keywords/*.yaml``
- 매칭: 정규화 텍스트(공백 유지)와 압축 텍스트(공백·기호 제거) 양쪽에서 검색해
  ``카 지 노``, ``카.지.노``, ``ㅋr지노`` 같은 변형도 찾습니다.
- 정상 맥락 감쇠: 키워드 주변(±window)에 '예방·단속·캠페인' 같은 표현이 있으면
  해당 키워드의 가중치를 낮춰 공공기관의 계도성 게시물 오탐을 줄입니다.
"""

from __future__ import annotations

import bisect
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import yaml

from .. import app_paths
from .textnorm import CompactText, compact, compose_jamo, deleet, make_snippet, normalize, normalize_basic

log = logging.getLogger("nuriguard.keywords")

AD = "_ad"
BENIGN_ALL = "*"
SEG_SEP = " ǂ "  # 세그먼트 경계 표시 (압축 후에도 남아 경계를 넘는 매칭 방지)
MAX_OCC = 20

DEFAULT_SOURCE_WEIGHTS = {
    "visible": 1.0,
    "title": 1.0,
    "meta": 0.9,
    "hidden": 1.15,
    "comment": 0.8,
    "attribute": 0.9,
    "script": 0.8,
    "ocr": 1.0,
    "cloaked": 1.2,
    "plain": 1.0,
    "attachment": 1.0,
}

STRONG_CONTACT_PATTERNS = {"텔레그램 아이디", "텔레그램 링크", "카카오톡 아이디", "오픈채팅 링크", "가입/추천 코드", "난독화 도메인 표기"}


@dataclass(frozen=True)
class KwEntry:
    term: str
    norm: str
    compact: str
    category: str      # 유형 ID, "_ad"(광고신호) 또는 benign 대상 유형
    tier: str          # strong / medium / weak / ad / benign / pattern
    weight: float
    latin: bool = False
    benign: bool = False


@dataclass
class Occurrence:
    entry: KwEntry
    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass
class KeywordHit:
    term: str
    category: str
    tier: str
    weight: float
    effective: float
    source: str
    snippet: str
    count: int = 1
    benign_terms: list[str] = field(default_factory=list)
    locator: str = ""
    technique: str = ""


@dataclass
class KeywordAnalysis:
    hits: list[KeywordHit] = field(default_factory=list)
    ad_hits: list[KeywordHit] = field(default_factory=list)
    benign_terms: list[str] = field(default_factory=list)
    category_scores: dict[str, float] = field(default_factory=dict)
    score: float = 0.0
    category: str | None = None
    strong_contact: bool = False

    def hits_for(self, category: str) -> list[KeywordHit]:
        return [h for h in self.hits if h.category == category]

    def top_terms(self, n: int = 5) -> list[str]:
        best: dict[str, float] = {}
        for h in self.hits:
            best[h.term] = max(best.get(h.term, 0.0), h.effective)
        return [t for t, _ in sorted(best.items(), key=lambda kv: -kv[1])[:n]]


def _parse_items(items: Any, default_weight: float) -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    for item in items or []:
        if isinstance(item, dict):
            for k, v in item.items():
                out.append((str(k), float(v)))
        elif isinstance(item, (int, float)):
            out.append((str(item), default_weight))
        elif isinstance(item, str):
            out.append((item, default_weight))
    return out


class KeywordMatcher:
    def __init__(self, dictionaries: Sequence[dict[str, Any]]) -> None:
        self.entries: list[KwEntry] = []
        self.patterns: list[tuple[re.Pattern[str], KwEntry]] = []
        self.benign_window = 120
        self.tiers = {"strong": 0.55, "medium": 0.25, "weak": 0.08}
        self.categories: set[str] = set()
        for d in dictionaries:
            self._load_dict(d)
        self._build()

    # ------------------------------------------------------------------
    @classmethod
    def load_default(cls, config: Any = None) -> "KeywordMatcher":
        paths: list[Path] = sorted((app_paths.resources_dir() / "keywords").glob("*.yaml"))
        user_dir = app_paths.data_dir() / "keywords"
        if user_dir.is_dir():
            paths.extend(sorted(user_dir.glob("*.yaml")))
        extra = config.get("keywords.extra_files", []) if config is not None else []
        for p in extra or []:
            paths.append(Path(p))
        dicts = []
        for p in paths:
            try:
                with open(p, "r", encoding="utf-8") as fh:
                    data = yaml.safe_load(fh) or {}
                data["_path"] = str(p)
                dicts.append(data)
            except Exception as exc:  # 잘못된 사용자 사전은 건너뜀
                log.warning("키워드 사전 로드 실패 %s: %s", p, exc)
        return cls(dicts)

    def _make_entry(self, term: str, category: str, tier: str, weight: float, benign: bool = False) -> KwEntry | None:
        norm = compose_jamo(normalize(term))
        if not norm:
            return None
        comp = compact(norm).text
        return KwEntry(
            term=term,
            norm=norm,
            compact=comp,
            category=category,
            tier=tier,
            weight=float(weight),
            latin=norm.isascii() and any(c.isalpha() for c in norm),
            benign=benign,
        )

    def _load_dict(self, d: dict[str, Any]) -> None:
        self.tiers.update({k: float(v) for k, v in (d.get("tiers") or {}).items()})
        if d.get("benign_window"):
            self.benign_window = int(d["benign_window"])
        for cat, spec in (d.get("categories") or {}).items():
            self.categories.add(cat)
            for tier in ("strong", "medium", "weak"):
                for term, w in _parse_items(spec.get(tier), self.tiers.get(tier, 0.1)):
                    e = self._make_entry(term, cat, tier, w)
                    if e:
                        self.entries.append(e)
            for term, w in _parse_items(spec.get("benign"), 0.3):
                e = self._make_entry(term, cat, "benign", w, benign=True)
                if e:
                    self.entries.append(e)
        for term, w in _parse_items(d.get("ad_signals"), 0.1):
            e = self._make_entry(term, AD, "ad", w)
            if e:
                self.entries.append(e)
        for term, w in _parse_items(d.get("benign_common"), 0.1):
            e = self._make_entry(term, BENIGN_ALL, "benign", w, benign=True)
            if e:
                self.entries.append(e)
        for p in d.get("patterns") or []:
            try:
                rx = re.compile(p["regex"], re.IGNORECASE)
            except (re.error, KeyError, TypeError) as exc:
                log.warning("잘못된 정규식 패턴 %s: %s", p, exc)
                continue
            cat = p.get("category", AD)
            entry = KwEntry(
                term=str(p.get("name") or p["regex"]),
                norm="",
                compact="",
                category=cat,
                tier="ad" if cat == AD else "pattern",
                weight=float(p.get("weight", 0.3)),
            )
            if cat != AD:
                self.categories.add(cat)
            self.patterns.append((rx, entry))

    def _build(self) -> None:
        # 같은 (정규화 형태, 유형, 등급) 중복 제거 - 가중치는 최대값
        uniq: dict[tuple[str, str, str], KwEntry] = {}
        for e in self.entries:
            # 압축 검색 대상은 "무직자대출"/"무직자 대출" 같은 띄어쓰기 변형을 하나로 취급
            compact_searched = (
                not e.latin and len(e.compact) >= 3 and not re.search(r"[^\w\s]", e.norm)
            )
            key = (e.compact if compact_searched else e.norm, e.category, e.tier)
            if key not in uniq or uniq[key].weight < e.weight:
                uniq[key] = e
        self.entries = list(uniq.values())

        # 검색 방식별 분류
        by_compact: dict[str, list[KwEntry]] = {}
        by_norm: dict[str, list[KwEntry]] = {}
        latin_terms: dict[str, list[KwEntry]] = {}
        latin_long: dict[str, list[KwEntry]] = {}
        for e in self.entries:
            if e.latin:
                latin_terms.setdefault(e.norm, []).append(e)
                if len(e.compact) >= 5:
                    latin_long.setdefault(e.compact, []).append(e)
                continue
            has_symbol = bool(re.search(r"[^\w\s]", e.norm))
            if len(e.compact) >= 3 and not has_symbol:
                by_compact.setdefault(e.compact, []).append(e)
            else:
                by_norm.setdefault(e.norm, []).append(e)
        self._by_compact = sorted(by_compact.items(), key=lambda kv: -len(kv[0]))
        self._by_norm = sorted(by_norm.items(), key=lambda kv: -len(kv[0]))
        self._latin_map = latin_terms
        self._latin_long = sorted(latin_long.items(), key=lambda kv: -len(kv[0]))
        if latin_terms:
            alts = sorted(latin_terms, key=len, reverse=True)
            self._latin_re: re.Pattern[str] | None = re.compile(
                r"(?<![a-z0-9])(" + "|".join(re.escape(a) for a in alts) + r")(?![a-z0-9])"
            )
        else:
            self._latin_re = None

    # ------------------------------------------------------------------
    # 검색
    # ------------------------------------------------------------------
    def find_occurrences(self, norm: str, comp: CompactText, leet: bool = True) -> list[Occurrence]:
        occs: list[Occurrence] = []
        ctext = comp.text
        # 1) 압축 텍스트 검색 (3글자 이상)
        for key, entries in self._by_compact:
            idx = ctext.find(key)
            n = 0
            while idx != -1 and n < MAX_OCC:
                s, e = comp.span_to_source(idx, idx + len(key))
                for ent in entries:
                    occs.append(Occurrence(ent, s, e))
                n += 1
                idx = ctext.find(key, idx + 1)
        # 2) 정규화 텍스트 검색 (짧은 키워드, 기호 포함 키워드)
        for key, entries in self._by_norm:
            idx = norm.find(key)
            n = 0
            while idx != -1 and n < MAX_OCC:
                for ent in entries:
                    occs.append(Occurrence(ent, idx, idx + len(key)))
                n += 1
                idx = norm.find(key, idx + 1)
        # 3) 영문 키워드 (단어 경계)
        if self._latin_re is not None and any("a" <= ch <= "z" for ch in norm[:200000]):
            counts: dict[str, int] = {}
            for m in self._latin_re.finditer(norm):
                term = m.group(1)
                if counts.get(term, 0) >= MAX_OCC:
                    continue
                counts[term] = counts.get(term, 0) + 1
                for ent in self._latin_map.get(term, []):
                    occs.append(Occurrence(ent, m.start(1), m.end(1)))
            # leet 변형 (c4sino 등) - 5자 이상 영문 키워드만
            if leet and self._latin_long:
                dl = deleet(ctext)
                if dl != ctext:
                    for key, entries in self._latin_long:
                        idx = dl.find(key)
                        n = 0
                        while idx != -1 and n < MAX_OCC:
                            s, e = comp.span_to_source(idx, idx + len(key))
                            for ent in entries:
                                occs.append(Occurrence(ent, s, e))
                            n += 1
                            idx = dl.find(key, idx + 1)
        # 4) 정규식 패턴
        for rx, ent in self.patterns:
            n = 0
            for m in rx.finditer(norm):
                occs.append(Occurrence(ent, m.start(), m.end()))
                n += 1
                if n >= MAX_OCC:
                    break
        return self._dedupe(occs)

    @staticmethod
    def _dedupe(occs: list[Occurrence]) -> list[Occurrence]:
        """같은 위치 중복 제거 + 더 긴 키워드에 포함된 짧은 키워드 제거."""
        seen: set[tuple[str, str, str, int, int]] = set()
        unique: list[Occurrence] = []
        for o in occs:
            key = (o.entry.norm or o.entry.term, o.entry.category, o.entry.tier, o.start, o.end)
            if key not in seen:
                seen.add(key)
                unique.append(o)
        benign = [o for o in unique if o.entry.benign]
        kws = [o for o in unique if not o.entry.benign and o.entry.category != AD]
        ads = [o for o in unique if o.entry.category == AD]

        def contained(o: Occurrence, others: Iterable[Occurrence]) -> bool:
            for p in others:
                if p is o:
                    continue
                if p.start <= o.start and o.end <= p.end and p.length > o.length:
                    return True
            return False

        kept_kws: list[Occurrence] = []
        for o in sorted(kws, key=lambda x: -x.length):
            same_cat = [p for p in kept_kws if p.entry.category == o.entry.category]
            if contained(o, same_cat):
                continue
            # 정상 맥락 표현(예: 마약김밥, 아이스크림)에 포함된 키워드는 제외
            ben = [b for b in benign if b.entry.category in (o.entry.category, BENIGN_ALL)]
            if contained(o, ben):
                continue
            kept_kws.append(o)
        kept_ads: list[Occurrence] = []
        for o in sorted(ads, key=lambda x: -x.length):
            if contained(o, kept_ads) or contained(o, kept_kws):
                continue
            kept_ads.append(o)
        kept_benign: list[Occurrence] = []
        for o in sorted(benign, key=lambda x: -x.length):
            if contained(o, [p for p in kept_benign if p.entry.category == o.entry.category]):
                continue
            kept_benign.append(o)
        return kept_kws + kept_ads + kept_benign

    # ------------------------------------------------------------------
    # 분석
    # ------------------------------------------------------------------
    def analyze_texts(
        self,
        items: Sequence[tuple[str, str, str, str]],
        source_weights: dict[str, float] | None = None,
        extra_benign: dict[str, float] | None = None,
    ) -> KeywordAnalysis:
        """items: (text, source, locator, technique) 목록."""
        weights = dict(DEFAULT_SOURCE_WEIGHTS)
        weights.update(source_weights or {})

        # 소스별로 묶어서 한 번에 검색
        groups: dict[str, list[tuple[str, str, str]]] = {}
        for text, source, locator, technique in items:
            if text and text.strip():
                groups.setdefault(source, []).append((text, locator, technique))

        per_group: list[tuple[str, str, list[Occurrence], list[int], list[tuple[str, str]]]] = []
        strong_contact = False
        for source, segs in groups.items():
            norm_parts: list[str] = []
            starts: list[int] = []
            metas: list[tuple[str, str]] = []
            pos = 0
            for text, locator, technique in segs:
                n = compose_jamo(normalize(text))
                if not n:
                    continue
                starts.append(pos)
                metas.append((locator, technique))
                norm_parts.append(n)
                pos += len(n) + len(SEG_SEP)
            if not norm_parts:
                continue
            joined = SEG_SEP.join(norm_parts)[:400000]
            comp = compact(joined)
            occs = self.find_occurrences(joined, comp)
            if any(o.entry.term in STRONG_CONTACT_PATTERNS for o in occs):
                strong_contact = True
            per_group.append((source, joined, occs, starts, metas))

        analysis = KeywordAnalysis(strong_contact=strong_contact)
        cat_terms: dict[str, dict[str, KeywordHit]] = {}
        ad_terms: dict[str, KeywordHit] = {}
        benign_seen: set[str] = set()
        W = self.benign_window
        global_benign = dict(extra_benign or {})

        for source, joined, occs, starts, metas in per_group:
            src_w = float(weights.get(source, 1.0))
            benign_occs = [o for o in occs if o.entry.benign]
            for b in benign_occs:
                benign_seen.add(b.entry.term)
            for o in occs:
                ent = o.entry
                if ent.benign:
                    continue
                seg_idx = max(0, bisect.bisect_right(starts, o.start) - 1)
                locator, technique = metas[seg_idx] if metas else ("", "")
                snippet = make_snippet(joined, o.start, o.end, 40).replace(SEG_SEP.strip(), "|")
                if ent.category == AD:
                    hit = ad_terms.get(ent.term)
                    if hit is None:
                        ad_terms[ent.term] = KeywordHit(
                            term=ent.term, category=AD, tier=ent.tier, weight=ent.weight,
                            effective=ent.weight, source=source, snippet=snippet,
                            locator=locator, technique=technique,
                        )
                    else:
                        hit.count += 1
                    continue
                # 정상 맥락 감쇠 (주변 window 안의 benign 표현)
                local: dict[str, float] = {}
                for b in benign_occs:
                    if b.entry.category not in (ent.category, BENIGN_ALL):
                        continue
                    if b.end >= o.start - W and b.start <= o.end + W:
                        local[b.entry.term] = max(local.get(b.entry.term, 0.0), b.entry.weight)
                for term, w in global_benign.items():
                    local[term] = max(local.get(term, 0.0), w)
                damp = min(0.8, sum(local.values()))
                effective = ent.weight * (1.0 - damp) * src_w
                effective = max(0.0, min(0.95, effective))
                bucket = cat_terms.setdefault(ent.category, {})
                prev = bucket.get(ent.term)
                if prev is None:
                    bucket[ent.term] = KeywordHit(
                        term=ent.term, category=ent.category, tier=ent.tier, weight=ent.weight,
                        effective=effective, source=source, snippet=snippet,
                        benign_terms=sorted(local), locator=locator, technique=technique,
                    )
                else:
                    prev.count += 1
                    if effective > prev.effective:
                        prev.effective = effective
                        prev.source = source
                        prev.snippet = snippet
                        prev.benign_terms = sorted(local)
                        prev.locator = locator
                        prev.technique = technique

        # 강한 연락처 신호가 있으면 정상 맥락 감쇠를 절반으로 (예방을 가장한 스팸 대응)
        if strong_contact:
            for bucket in cat_terms.values():
                for hit in bucket.values():
                    if hit.benign_terms:
                        base = hit.weight * float(weights.get(hit.source, 1.0))
                        hit.effective = min(0.95, (hit.effective + base) / 2.0)

        ad_score = 1.0
        for hit in ad_terms.values():
            ad_score *= 1.0 - hit.weight
        ad_score = min(0.8, 1.0 - ad_score)

        for cat, bucket in cat_terms.items():
            sm_prod, wk_prod, total = 1.0, 1.0, 0
            for hit in bucket.values():
                if hit.tier == "weak":
                    wk_prod *= 1.0 - hit.effective
                else:
                    sm_prod *= 1.0 - hit.effective
                    total += hit.count
            sm = 1.0 - sm_prod
            wk = min(0.2, 1.0 - wk_prod)
            kw = 1.0 - (1.0 - sm) * (1.0 - wk)
            if sm <= 0.0:
                kw = min(kw, 0.2)
            if total >= 5:
                kw = 1.0 - (1.0 - kw) * 0.85
            boost = ad_score * min(1.0, sm / 0.25) * 0.6
            analysis.category_scores[cat] = round(1.0 - (1.0 - kw) * (1.0 - boost), 4)

        analysis.hits = sorted(
            (h for b in cat_terms.values() for h in b.values()), key=lambda h: -h.effective
        )
        analysis.ad_hits = sorted(ad_terms.values(), key=lambda h: -h.weight)
        analysis.benign_terms = sorted(benign_seen)
        if analysis.category_scores:
            cat, score = max(analysis.category_scores.items(), key=lambda kv: kv[1])
            analysis.score = score
            analysis.category = cat if score > 0 else None
        return analysis

    def analyze_text(self, text: str, source: str = "plain") -> KeywordAnalysis:
        return self.analyze_texts([(text, source, "", "")])

    def analyze_page(
        self,
        page: Any,
        sources: Iterable[Any] | None = None,
        source_weights: dict[str, float] | None = None,
    ) -> KeywordAnalysis:
        items = []
        allowed = {getattr(s, "value", s) for s in sources} if sources else None
        title_benign: dict[str, float] = {}
        for seg in page.segments:
            src = seg.source.value
            if allowed is not None and src not in allowed:
                continue
            items.append((seg.text, src, seg.locator, seg.technique))
        # 페이지 제목의 정상 맥락 표현은 문서 전체에 절반 강도로 적용
        title = getattr(page, "title", "") or ""
        if title:
            n = compose_jamo(normalize(title))
            for occ in self.find_occurrences(n, compact(n)):
                if occ.entry.benign and occ.entry.weight >= 0.2:
                    title_benign[occ.entry.term] = occ.entry.weight * 0.5
        return self.analyze_texts(items, source_weights, extra_benign=title_benign)

    def match_terms(self, text: str, mode: str = "full") -> set[str]:
        """정규화 방식별로 찾은 (정상 맥락 표현 제외) 키워드·패턴 이름.

        mode: full(전체 정규화) / no_jamo(자모 조합 안 함) / basic(전각·동형·leet 치환 안 함)
        """
        if mode == "no_jamo":
            n = normalize(text)
        elif mode == "basic":
            n = compose_jamo(normalize_basic(text))
        else:
            n = compose_jamo(normalize(text))
        if not n:
            return set()
        occs = self.find_occurrences(n, compact(n), leet=(mode != "basic"))
        return {o.entry.term for o in occs if not o.entry.benign}

    def quick_score(self, text: str) -> tuple[float, str | None]:
        a = self.analyze_text(text)
        return a.score, a.category
