"""정답셋 채점 (적격평가 방식 재현).

- url · location · technique 3개가 모두 정답과 일치해야 정답 검출
- URL 비교: 끝 '/' 유무, http/https, '#' 이하 무시, 쿼리 순서 무시 (값이 다르면 다른 페이지)
- location: 표기 방식이 달라도 '같은 요소'를 가리키면 정답. 두 곳 이상을 가리키면 오답
- 같은 (url, location, technique) 중복 제출은 1건으로 집계
- 스키마 미준수 항목은 채점 제외(오답 처리)

점수(추정): 정답 검출 개수 45점 × 재현율, 정답 추출 정확도 35점 × 정밀도,
검출 시간 20점 (공식 산식 미공개 → 30분 선형 감점으로 가정)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .model import CORE_TECHNIQUES
from .result import validate_document
from .urls import compare_key

log = logging.getLogger("nuriguard.site.scoring")

TIME_CAP_SEC = 1800.0

FIND_FRAME_JS = r"""(part) => {
  const norm = (u) => { try { const x = new URL(u, document.baseURI); x.hash = ''; return x.href.replace(/\/+$/, '').replace(/^https?:/, ''); } catch (e) { return u; } };
  const m = part.match(/^\s*(i?frame)\s*\[\s*src\s*=\s*"((?:[^"\\]|\\.)*)"\s*\]\s*$/i);
  let found = [];
  if (m) {
    const want = norm(m[2].replace(/\\(.)/g, '$1'));
    for (const f of document.querySelectorAll('iframe, frame')) {
      const s = f.getAttribute('src');
      if (s === null) continue;
      if (norm(s) === want) found.push(f);
    }
  }
  if (!found.length) {
    try { found = Array.from(document.querySelectorAll(part)).filter((e) => /^(iframe|frame)$/.test(e.localName)); } catch (e) { return { error: 'bad selector' }; }
  }
  if (found.length !== 1) return { count: found.length };
  const all = Array.from(document.getElementsByTagName('*'));
  const p = [];
  for (let x = found[0]; x && x.parentElement; x = x.parentElement) p.push(Array.prototype.indexOf.call(x.parentElement.children, x));
  return { count: 1, index: all.indexOf(found[0]), path: p.reverse().join('/') };
}"""

# 요소 식별: 문서 뿌리부터의 자식 순번 경로 ('더보기'로 뒤에 요소가 붙어도 앞선 요소의 값은 그대로)
QUERY_JS = r"""(sel) => {
  let list;
  try { list = Array.from(document.querySelectorAll(sel)); } catch (e) { return { error: 'bad selector' }; }
  const path = (e) => { const p = []; for (let x = e; x && x.parentElement; x = x.parentElement) p.push(Array.prototype.indexOf.call(x.parentElement.children, x)); return p.reverse().join('/'); };
  return { count: list.length, indexes: list.slice(0, 5).map(path) };
}"""


@dataclass
class Answer:
    url: str
    location: str
    technique: str

    def key(self) -> tuple[str, str, str]:
        return compare_key(self.url), norm_location(self.location), self.technique


@dataclass
class Submitted:
    id: str
    url: str
    location: str
    technique: str
    evidence_text: str = ""

    def key(self) -> tuple[str, str, str]:
        return compare_key(self.url), norm_location(self.location), self.technique


@dataclass
class ScoreReport:
    answers: int = 0
    submitted: int = 0
    valid: int = 0
    invalid: int = 0
    duplicates: int = 0
    tp: int = 0
    fp: int = 0
    fn: int = 0
    precision: float = 0.0
    recall: float = 0.0
    f1: float = 0.0
    elapsed_sec: float | None = None
    score_count: float = 0.0
    score_precision: float = 0.0
    score_time: float = 0.0
    score_total: float = 0.0
    resolver: str = "string"
    by_technique: dict[str, dict[str, int]] = field(default_factory=dict)
    matches: list[dict[str, Any]] = field(default_factory=list)
    false_positives: list[dict[str, Any]] = field(default_factory=list)
    misses: list[dict[str, Any]] = field(default_factory=list)
    schema_errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def summary(self) -> str:
        lines = [
            f"정답 {self.answers}건 / 제출 {self.submitted}건 (유효 {self.valid}, 스키마 오류 {self.invalid}, 중복 {self.duplicates})",
            f"정답 검출 {self.tp}건, 오탐 {self.fp}건, 미탐 {self.fn}건",
            f"재현율 {self.recall:.1%} · 정밀도 {self.precision:.1%} · F1 {self.f1:.3f}",
        ]
        if self.elapsed_sec is not None:
            lines.append(f"검출 시간 {self.elapsed_sec:.1f}초")
        lines.append(
            f"추정 점수 {self.score_total:.1f}/100 = 검출 개수 {self.score_count:.1f}/45 + 정확도 {self.score_precision:.1f}/35"
            f" + 시간 {self.score_time:.1f}/20 (시간 점수 산식은 가정)"
        )
        for tech, d in sorted(self.by_technique.items()):
            lines.append(f"  {tech}: 정답 {d.get('answers', 0)} / 검출 {d.get('tp', 0)} / 오탐 {d.get('fp', 0)} / 미탐 {d.get('fn', 0)}")
        return "\n".join(lines)


def norm_location(loc: str) -> str:
    s = " ".join((loc or "").split())
    s = re.sub(r"\s*>>>\s*", " >>> ", s)
    s = re.sub(r"\s*(?<!>)>(?!>)\s*", " > ", s)
    return s.strip()


# ---------------------------------------------------------------------------
# 입력 읽기
# ---------------------------------------------------------------------------
def load_answers(path: str | Path, base: str = "") -> list[Answer]:
    """정답 파일: {"items": [...]}, 목록, result.json 형식(findings) 또는 CSV(url,location,technique).

    path 가 'test' 이면 내장 테스트 사이트 정답셋을 사용합니다.
    """
    if str(path) in ("test", "testsite", "@test"):
        from .testsite import ANSWERS

        path = ANSWERS
    p = Path(path)
    text = p.read_text(encoding="utf-8-sig")
    items: list[dict[str, Any]]
    if p.suffix.lower() == ".csv":
        import csv
        import io

        items = list(csv.DictReader(io.StringIO(text)))
    else:
        data = json.loads(text)
        if isinstance(data, dict):
            items = data.get("items") or data.get("findings") or data.get("answers") or []
        else:
            items = data
    out = []
    for it in items:
        url = str(it.get("url", "")).strip()
        loc = str(it.get("location", "")).strip()
        tech = str(it.get("technique", "")).strip().upper()
        if base:
            base = base.rstrip("/")
            if url.startswith("/"):
                url = base + url
            loc = loc.replace("{BASE}", base)
        if url and loc and tech:
            out.append(Answer(url, loc, tech))
    return out


def load_submission(data: dict[str, Any] | str | Path) -> tuple[list[Submitted], list[str], dict[str, Any]]:
    if not isinstance(data, dict):
        raw = Path(data).read_bytes()
        notes = []
        if raw.startswith(b"\xef\xbb\xbf"):
            notes.append("UTF-8 BOM 이 있음 (주최 측 파서에 따라 파싱 실패 가능)")
            raw = raw[3:]
        data = json.loads(raw.decode("utf-8"))
    else:
        notes = []
    errors = validate_document(data)
    subs: list[Submitted] = []
    for f in data.get("findings") or []:
        if not isinstance(f, dict):
            continue
        ok = all(isinstance(f.get(k), str) and f.get(k) for k in ("id", "url", "location", "technique")) \
            and isinstance(f.get("is_violation"), bool) and isinstance(f.get("evidence_text"), str) \
            and f.get("technique") in CORE_TECHNIQUES
        if not ok:
            continue
        subs.append(Submitted(f["id"], f["url"], f["location"], f["technique"], f.get("evidence_text", "")))
    return subs, errors + notes, data.get("meta") or {}


# ---------------------------------------------------------------------------
# 같은 요소 판정 (브라우저)
# ---------------------------------------------------------------------------
class BrowserResolver:
    """페이지를 실제로 열어 선택자가 가리키는 요소를 비교."""

    def __init__(self, config: Any) -> None:
        self.config = config

    async def resolve_all(self, requests: dict[str, set[str]]) -> dict[tuple[str, str], Any]:
        """requests: {페이지 URL: {location, ...}} → {(url, location): 요소 식별자 또는 오류}"""
        from .browser import BrowserSession, expand_more, scroll_load, settle

        out: dict[tuple[str, str], Any] = {}
        session = BrowserSession(self.config)
        await session.start()
        try:
            page = await session.new_page()
            for url, locs in requests.items():
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=20000)
                    await settle(page, 500, 4000)
                except Exception as exc:
                    for loc in locs:
                        out[(url, loc)] = f"페이지 열기 실패: {str(exc)[:80]}"
                    continue
                res = {loc: await self._resolve(page, loc) for loc in locs}
                # 스크롤해야 불러오는 글(무한 스크롤)·'더보기'로 불러오는 댓글 등: 처음 화면에 없으면
                # 점검 때처럼 불러온 뒤 같은 상태에서 모두 다시 비교
                if any(isinstance(v, str) and v.endswith("(0개)") for v in res.values()) \
                        and self.config.get("audit.scroll_load", True):
                    try:
                        await scroll_load(page, self.config, 500, 4000)
                        res = {loc: await self._resolve(page, loc) for loc in locs}
                    except Exception:
                        pass
                if any(isinstance(v, str) and v.endswith("(0개)") for v in res.values()):
                    try:
                        info = await expand_more(page, self.config)
                    except Exception:
                        info = None
                    if info and info.get("added"):
                        res = {loc: await self._resolve(page, loc) for loc in locs}
                for loc, v in res.items():
                    out[(url, loc)] = v
        finally:
            await session.close()
        return out

    async def _resolve(self, page: Any, location: str) -> Any:
        parts = [p.strip() for p in location.split(">>>")]
        frame = page.main_frame
        chain: list[str] = []
        for part in parts[:-1]:
            try:
                info = await frame.evaluate(FIND_FRAME_JS, part)
            except Exception as exc:
                return f"iframe 선택자 오류: {str(exc)[:60]}"
            if info.get("count") != 1:
                return f"iframe 을 특정할 수 없음 ({info.get('count', 0)}개)"
            idx = int(info["index"])
            child = None
            for f in frame.child_frames:
                try:
                    el = await f.frame_element()
                    fi = await el.evaluate("(e) => Array.from(document.getElementsByTagName('*')).indexOf(e)")
                except Exception:
                    continue
                if fi == idx:
                    child = f
                    break
            if child is None:
                return "iframe 문서를 찾지 못함"
            chain.append(str(info.get("path") or idx))
            frame = child
        try:
            res = await frame.evaluate(QUERY_JS, parts[-1])
        except Exception as exc:
            return f"선택자 오류: {str(exc)[:60]}"
        if res.get("error"):
            return "선택자 문법 오류"
        if res.get("count") != 1:
            return f"요소를 특정할 수 없음 ({res.get('count', 0)}개)"
        return (tuple(chain), str(res["indexes"][0]))


def _lxml_path(el: Any) -> str:
    p = []
    while el is not None and el.getparent() is not None:
        par = el.getparent()
        p.append([c for c in par if isinstance(c.tag, str)].index(el))
        el = par
    return "/".join(str(i) for i in reversed(p))


class StaticResolver:
    """브라우저 없이 HTML 을 받아 lxml 로 선택자를 비교 (자바스크립트로 만든 요소는 확인 불가)."""

    def __init__(self, config: Any) -> None:
        from ..loaders.fetch import Fetcher

        self.fetcher = Fetcher(config)
        self._docs: dict[str, Any] = {}

    def _doc(self, url: str) -> Any:
        if url not in self._docs:
            import lxml.html

            res = self.fetcher.get(url, timeout=15)
            self._docs[url] = (lxml.html.document_fromstring(res.text or "<html></html>"), res.final_url or url) if res.ok else None
        return self._docs[url]

    def resolve(self, url: str, location: str) -> Any:
        from urllib.parse import urljoin

        from .css import compile_selector

        parts = [p.strip() for p in location.split(">>>")]
        cur_url = url
        chain: list[str] = []
        for part in parts[:-1]:
            d = self._doc(cur_url)
            if d is None:
                return "페이지를 열 수 없음"
            doc, base = d
            m = re.match(r'^\s*(i?frame)\s*\[\s*src\s*=\s*"((?:[^"\\]|\\.)*)"\s*\]\s*$', part, re.I)
            found = []
            if m:
                want = compare_key(m.group(2).replace('\\"', '"'))
                found = [f for f in doc.iter("iframe", "frame") if f.get("src") is not None and compare_key(urljoin(base, f.get("src"))) == want]
            if not found:
                xp = compile_selector(part)
                found = [e for e in (xp(doc) if xp is not None else []) if getattr(e, "tag", "") in ("iframe", "frame")]
            if len(found) != 1:
                return f"iframe 을 특정할 수 없음 ({len(found)}개)"
            chain.append(_lxml_path(found[0]))
            cur_url = urljoin(base, found[0].get("src") or "")
        d = self._doc(cur_url)
        if d is None:
            return "페이지를 열 수 없음"
        doc, _base = d
        xp = compile_selector(parts[-1])
        if xp is None:
            return "선택자 문법 오류"
        try:
            found = [e for e in xp(doc) if isinstance(e.tag, str)]
        except Exception:
            return "선택자 오류"
        if len(found) != 1:
            return f"요소를 특정할 수 없음 ({len(found)}개)"
        return (tuple(chain), _lxml_path(found[0]))

    def resolve_all(self, requests: dict[str, set[str]]) -> dict[tuple[str, str], Any]:
        return {(url, loc): self.resolve(url, loc) for url, locs in requests.items() for loc in locs}


# ---------------------------------------------------------------------------
# 채점
# ---------------------------------------------------------------------------
def score(submission: dict[str, Any] | str | Path, answers: list[Answer], config: Any = None,
          resolver: str = "browser", elapsed_sec: float | None = None,
          cache: dict[tuple[str, str, str], Any] | None = None) -> ScoreReport:
    """cache: 같은 사이트를 여러 번 채점할 때 (채점 방식, 페이지, 선택자) → 요소 결과를 재사용 (벤치마크·추천 설정 찾기용)."""
    subs, errors, meta = load_submission(submission)
    rep = ScoreReport(answers=len(answers), schema_errors=errors[:50])
    rep.submitted = len((json.loads(Path(submission).read_text(encoding="utf-8-sig")) if not isinstance(submission, dict) else submission).get("findings") or [])
    rep.valid = len(subs)
    rep.invalid = rep.submitted - rep.valid
    if elapsed_sec is None:
        try:
            elapsed_sec = float(meta.get("elapsed_sec"))
        except (TypeError, ValueError):
            elapsed_sec = None
    rep.elapsed_sec = elapsed_sec

    # 중복 제거
    uniq: dict[tuple[str, str, str], Submitted] = {}
    for s in subs:
        k = s.key()
        if k in uniq:
            rep.duplicates += 1
            continue
        uniq[k] = s
    subs = list(uniq.values())

    ans_by_page: dict[tuple[str, str], list[Answer]] = {}
    for a in answers:
        ans_by_page.setdefault((compare_key(a.url), a.technique), []).append(a)

    # 1) 문자열이 같은 것은 바로 일치
    matched_ans: set[int] = set()
    matched_sub: set[int] = set()
    pairs: list[tuple[Submitted, Answer, str]] = []
    ans_index = {id(a): n for n, a in enumerate(answers)}
    for si, s in enumerate(subs):
        for a in ans_by_page.get((compare_key(s.url), s.technique), []):
            ai = ans_index[id(a)]
            if ai in matched_ans:
                continue
            if norm_location(a.location) == norm_location(s.location):
                matched_ans.add(ai)
                matched_sub.add(si)
                pairs.append((s, a, "문자열 일치"))
                break

    # 2) 나머지는 같은 요소인지 브라우저로 확인
    element_of: dict[tuple[str, str], Any] = {}
    pending = [(si, s) for si, s in enumerate(subs) if si not in matched_sub and ans_by_page.get((compare_key(s.url), s.technique))]
    url_for_key: dict[str, str] = {}
    if pending and resolver in ("browser", "static"):
        requests: dict[str, set[str]] = {}
        for _si, s in pending:
            cands = [a for a in ans_by_page[(compare_key(s.url), s.technique)] if ans_index[id(a)] not in matched_ans]
            if not cands:
                continue
            url = cands[0].url
            url_for_key[compare_key(s.url)] = url
            requests.setdefault(url, set()).add(s.location)
            for a in cands:
                requests[url].add(a.location)
        missing = requests
        if cache is not None and requests:
            missing = {}
            for url, locs in requests.items():
                for loc in locs:
                    hit = cache.get((resolver, compare_key(url), loc))
                    if hit is not None:
                        element_of[(url, loc)] = hit
                    else:
                        missing.setdefault(url, set()).add(loc)
            rep.resolver = resolver
        found: dict[tuple[str, str], Any] = {}
        used = resolver
        if missing and resolver == "static":
            from ..config import Config

            found = StaticResolver(config or Config()).resolve_all(missing)
            rep.resolver = "static"
        elif missing:
            from ..config import Config

            try:
                found = asyncio.run(BrowserResolver(config or Config()).resolve_all(missing))
                rep.resolver = "browser"
            except Exception as exc:
                rep.notes.append(f"브라우저를 쓸 수 없어 정적 HTML 로 요소를 비교했습니다: {str(exc)[:120]}")
                found = StaticResolver(config or Config()).resolve_all(missing)
                rep.resolver = used = "static"
        element_of.update(found)
        if cache is not None:
            # 요소를 찾은 결과만 저장 (못 찾은 경우는 늦게 나타나는 요소일 수 있어 다음에 다시 확인)
            for (url, loc), v in found.items():
                if isinstance(v, tuple):
                    cache[(used, compare_key(url), loc)] = v
        for si, s in pending:
            key = compare_key(s.url)
            url = url_for_key.get(key)
            if url is None:
                continue
            mine = element_of.get((url, s.location))
            for a in ans_by_page.get((key, s.technique), []):
                ai = ans_index[id(a)]
                if ai in matched_ans:
                    continue
                theirs = element_of.get((url, a.location))
                if isinstance(mine, tuple) and isinstance(theirs, tuple) and mine == theirs:
                    matched_ans.add(ai)
                    matched_sub.add(si)
                    pairs.append((s, a, "같은 요소"))
                    break

    rep.tp = len(pairs)
    for si, s in enumerate(subs):
        if si in matched_sub:
            continue
        why = "정답셋에 없음"
        if ans_by_page.get((compare_key(s.url), s.technique)):
            res = element_of.get((url_for_key_get(ans_by_page, s), s.location)) if element_of else None
            why = res if isinstance(res, str) else "같은 페이지·기법의 정답과 다른 요소"
        rep.false_positives.append({"id": s.id, "url": s.url, "location": s.location, "technique": s.technique,
                                    "evidence_text": s.evidence_text[:200], "reason": why})
    for n, a in enumerate(answers):
        if n not in matched_ans:
            rep.misses.append(asdict(a))
    rep.matches = [{"id": s.id, "url": s.url, "location": s.location, "answer_location": a.location,
                    "technique": s.technique, "how": how} for s, a, how in pairs]
    rep.fp = len(rep.false_positives)
    rep.fn = len(rep.misses)
    denom = rep.valid - rep.duplicates if rep.valid - rep.duplicates > 0 else 0
    rep.precision = rep.tp / denom if denom else 0.0
    rep.recall = rep.tp / rep.answers if rep.answers else 0.0
    rep.f1 = (2 * rep.precision * rep.recall / (rep.precision + rep.recall)) if rep.precision + rep.recall else 0.0
    for a in answers:
        rep.by_technique.setdefault(a.technique, {"answers": 0, "tp": 0, "fp": 0, "fn": 0})["answers"] += 1
    for s, _a, _ in pairs:
        rep.by_technique.setdefault(s.technique, {"answers": 0, "tp": 0, "fp": 0, "fn": 0})["tp"] += 1
    for f in rep.false_positives:
        rep.by_technique.setdefault(f["technique"], {"answers": 0, "tp": 0, "fp": 0, "fn": 0})["fp"] += 1
    for m in rep.misses:
        rep.by_technique.setdefault(m["technique"], {"answers": 0, "tp": 0, "fp": 0, "fn": 0})["fn"] += 1
    rep.score_count = round(45.0 * rep.recall, 2)
    rep.score_precision = round(35.0 * rep.precision, 2)
    if rep.elapsed_sec is not None:
        rep.score_time = round(20.0 * max(0.0, 1.0 - rep.elapsed_sec / TIME_CAP_SEC), 2) if rep.elapsed_sec <= TIME_CAP_SEC else 0.0
    rep.score_total = round(rep.score_count + rep.score_precision + rep.score_time, 2)
    return rep


def url_for_key_get(ans_by_page: dict[tuple[str, str], list[Answer]], s: Submitted) -> str:
    cands = ans_by_page.get((compare_key(s.url), s.technique)) or []
    return cands[0].url if cands else s.url
