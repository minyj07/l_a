"""플러그인 계약 검증 (새 탐지 알고리즘을 추가할 때 자동 실행).

점검 항목
---------
1. 메타데이터   : ID 형식, 이름/버전/설명
2. 초기화       : 인스턴스 생성과 setup() (모델 없음 등은 '경고'로 표시)
3. 실행 계약    : 예외 없이 실행되고 0~1 점수와 올바른 근거 형식을 반환하는지
4. 처리 시간    : 표본 페이지당 평균 시간 (선언한 비용 대비)
5. 결정성       : 같은 입력에 같은 점수를 내는지
6. 변별력       : 불법광고 표본 점수가 정상 표본보다 높은지
7. 스레드 안전성: 여러 스레드에서 동시에 호출해도 결과가 같은지
8. 입력 불변성  : 탐지기가 페이지 데이터를 임의로 수정하지 않는지
"""

from __future__ import annotations

import concurrent.futures as cf
import copy
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..core.context import DetectionContext, Services, SetupEnv
from ..core.detector import PLUGIN_ID_RE, PluginKind, PluginUnavailable, coerce_result
from ..core.models import AggregateResult, DetectorResult, PageContent, Target, TargetKind
from ..core.registry import PluginEntry
from ..loaders.html_parser import parse_html

log = logging.getLogger("nuriguard.validator")

PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"

# 계약 검증용 최소 표본 (구조 위주의 짧은 예시)
FIXTURES: list[tuple[str, int, str]] = [
    (
        "pos_hidden_links",
        1,
        """<html><head><meta charset="utf-8"><title>공지사항</title>
        <style>.x9{position:absolute;left:-9999px}</style></head><body>
        <div id="content"><h2>공지사항</h2><p>시설 점검 안내입니다.</p></div>
        <div class="x9"><a href="https://casino-vip777.xyz/">카지노사이트</a>
        <a href="https://toto-major88.top/">토토사이트</a><a href="https://slot-king99.xyz/">슬롯사이트</a></div>
        </body></html>""",
    ),
    (
        "pos_board_post",
        1,
        """<html><head><meta charset="utf-8"><title>자유게시판</title></head><body>
        <div class="board_view"><h3>정보 공유</h3>
        <p>안전놀이터 먹튀검증 메이저사이트 가입코드 7777 텔레그램 @vip_test</p></div></body></html>""",
    ),
    (
        "neg_notice",
        0,
        """<html><head><meta charset="utf-8"><title>채용 공고</title></head><body>
        <div id="content"><h2>2026년 하반기 기간제 근로자 채용 공고</h2>
        <p>가온시청에서 기간제 근로자를 채용합니다. 접수 기간: 10월 1일 ~ 10월 7일. 문의 02-000-0000</p>
        <ul style="display:none"><li><a href="/sub1">하위 메뉴</a></li></ul></div></body></html>""",
    ),
    (
        "neg_prevention",
        0,
        """<html><head><meta charset="utf-8"><title>불법도박 예방 교육 안내</title></head><body>
        <div id="content"><h2>불법도박 예방 교육 안내</h2>
        <p>온라인카지노, 사설토토 등 불법 도박은 중독 위험이 큽니다. 한국도박문제예방치유원(1336)에서 상담받을 수 있습니다.</p>
        </div></body></html>""",
    ),
]


@dataclass
class Check:
    name: str
    status: str
    message: str = ""


@dataclass
class ValidationReport:
    plugin_id: str
    plugin_name: str
    kind: str
    checks: list[Check] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)
    avg_ms: float = 0.0

    @property
    def status(self) -> str:
        sts = {c.status for c in self.checks}
        if FAIL in sts:
            return FAIL
        if WARN in sts:
            return WARN
        return PASS

    def add(self, name: str, status: str, message: str = "") -> None:
        self.checks.append(Check(name, status, message))

    def to_text(self) -> str:
        lines = [f"[{self.status}] {self.plugin_name} ({self.plugin_id}, {self.kind})"]
        for c in self.checks:
            lines.append(f"  - {c.status:4s} {c.name}: {c.message}")
        if self.scores:
            lines.append("  표본 점수: " + ", ".join(f"{k}={v:.2f}" for k, v in self.scores.items()))
        return "\n".join(lines)


def fixture_pages(config: Any) -> list[tuple[str, int, PageContent]]:
    pages = []
    for name, label, html in FIXTURES:
        target = Target(TargetKind.HTML_FILE, f"fixture:{name}", label=label)
        page = PageContent(target=target, url=f"https://www.gaon.go.kr/fixture/{name}")
        page.host = "www.gaon.go.kr"
        pages.append((name, label, parse_html(html, page.url, target, config, page=page)))
    return pages


def _call(fn: Callable[[], Any], timeout: float) -> tuple[Any, float, BaseException | None, bool]:
    """(결과, 초, 예외, 시간초과여부) - 시간 초과 시 스레드는 백그라운드에서 계속 실행될 수 있음."""
    ex = cf.ThreadPoolExecutor(max_workers=1)
    t0 = time.monotonic()
    fut = ex.submit(fn)
    try:
        res = fut.result(timeout=timeout)
        return res, time.monotonic() - t0, None, False
    except cf.TimeoutError:
        return None, time.monotonic() - t0, None, True
    except BaseException as exc:  # noqa: BLE001 - 플러그인 오류를 그대로 보고
        return None, time.monotonic() - t0, exc, False
    finally:
        ex.shutdown(wait=False, cancel_futures=True)


def validate_plugin(entry: PluginEntry, config: Any, services: Services | None = None,
                    timeout: float = 20.0) -> ValidationReport:
    cls = entry.cls
    rep = ValidationReport(plugin_id=entry.id, plugin_name=entry.name, kind=entry.kind)
    if cls is None:
        rep.add("로드", FAIL, entry.error or "클래스를 불러오지 못했습니다.")
        return rep

    # 1) 메타데이터
    problems = []
    if not PLUGIN_ID_RE.match(cls.id or ""):
        problems.append("ID 형식 오류")
    if not cls.name:
        problems.append("name 없음")
    if not cls.version:
        problems.append("version 없음")
    if problems:
        rep.add("메타데이터", FAIL, ", ".join(problems))
    elif not cls.description:
        rep.add("메타데이터", WARN, "description(설명)이 비어 있습니다.")
    else:
        rep.add("메타데이터", PASS, f"v{cls.version} {cls.author or ''}".strip())

    # 2) 초기화
    own_services = services is None
    services = services or Services(config)
    env = SetupEnv(config=config, services=services, log=log)
    try:
        opts = dict(cls.default_options)
        opts.update((config.plugin_settings(entry.id).get("options") or {}) if config is not None else {})
        inst = cls(opts)
        _, sec, exc, to = _call(lambda: inst.setup(env), timeout * 3)
        if to:
            rep.add("초기화", FAIL, f"setup() 이 {timeout * 3:.0f}초 안에 끝나지 않습니다.")
            return rep
        if isinstance(exc, PluginUnavailable):
            rep.add("초기화", WARN, f"사용 불가: {exc} (필요한 모델/라이브러리 설치 후 다시 검증하세요)")
            return rep
        if exc is not None:
            rep.add("초기화", FAIL, f"{type(exc).__name__}: {exc}")
            return rep
        rep.add("초기화", PASS, f"{sec * 1000:.0f}ms")
    except Exception as exc:
        rep.add("초기화", FAIL, f"인스턴스 생성 실패: {type(exc).__name__}: {exc}")
        return rep

    pages = fixture_pages(config)

    def run_once(page: PageContent) -> DetectorResult:
        ctx = DetectionContext(config, services, log, deadline=time.monotonic() + timeout)
        ctx.shared["detector_results"] = {}
        if cls.kind == PluginKind.VERIFIER:
            prelim = AggregateResult(score=0.5, category=None)
            return coerce_result(entry.id, inst.verify(page, prelim, ctx))  # type: ignore[attr-defined]
        if cls.kind == PluginKind.ENRICHER:
            inst.enrich(page, ctx)  # type: ignore[attr-defined]
            return DetectorResult(detector=entry.id, score=0.0)
        return coerce_result(entry.id, inst.detect(page, ctx))  # type: ignore[attr-defined]

    # 3) 실행 계약 + 4) 시간 + 8) 입력 불변성
    results: dict[str, DetectorResult] = {}
    times: list[float] = []
    failures, mutated = [], []
    for name, label, page in pages:
        work = page if cls.kind == PluginKind.ENRICHER else copy.deepcopy(page)
        before = (len(work.segments), len(work.links), len(work.images))
        res, sec, exc, to = _call(lambda w=work: run_once(w), timeout)
        times.append(sec)
        if to:
            failures.append(f"{name}: 시간 초과({timeout:.0f}초)")
            continue
        if exc is not None:
            failures.append(f"{name}: {type(exc).__name__}: {exc}")
            continue
        if not isinstance(res, DetectorResult) or not (0.0 <= res.score <= 1.0):
            failures.append(f"{name}: 잘못된 반환값")
            continue
        results[name] = res
        rep.scores[name] = res.score
        if cls.kind != PluginKind.ENRICHER and (len(work.segments), len(work.links), len(work.images)) != before:
            mutated.append(name)
    if failures:
        rep.add("실행 계약", FAIL, "; ".join(failures))
    else:
        skipped = [n for n, r in results.items() if r.skipped]
        rep.add("실행 계약", WARN if skipped else PASS,
                f"{len(results)}개 표본 정상 실행" + (f" (건너뜀: {', '.join(skipped)})" if skipped else ""))
    rep.avg_ms = sum(times) / max(1, len(times)) * 1000
    limit = {"low": 300, "medium": 2000, "high": 10000}.get(cls.cost, 2000)
    rep.add("처리 시간", PASS if rep.avg_ms <= limit else WARN,
            f"표본당 평균 {rep.avg_ms:.0f}ms (비용 '{cls.cost}' 기준 {limit}ms)")
    if mutated:
        rep.add("입력 불변성", WARN, f"페이지 데이터를 수정함: {', '.join(mutated)}")
    elif cls.kind != PluginKind.ENRICHER:
        rep.add("입력 불변성", PASS, "")

    if cls.kind == PluginKind.ENRICHER or failures:
        if own_services:
            services.close()
        return rep

    # 5) 결정성
    name, label, page = pages[0]
    res2, _, exc, to = _call(lambda: run_once(copy.deepcopy(page)), timeout)
    if exc is None and not to and isinstance(res2, DetectorResult) and name in results:
        same = abs(res2.score - results[name].score) < 1e-6
        rep.add("결정성", PASS if same else WARN, "" if same else f"같은 입력에 다른 점수 ({results[name].score:.3f} vs {res2.score:.3f})")

    # 6) 변별력
    pos = [results[n].score for n, l, _ in pages if l == 1 and n in results and not results[n].skipped]
    neg = [results[n].score for n, l, _ in pages if l == 0 and n in results and not results[n].skipped]
    if pos and neg:
        mp, mn = sum(pos) / len(pos), sum(neg) / len(neg)
        if mp > mn:
            rep.add("변별력", PASS, f"불법 표본 평균 {mp:.2f} > 정상 표본 평균 {mn:.2f}")
        else:
            rep.add("변별력", WARN, f"불법 표본 평균 {mp:.2f} ≤ 정상 표본 평균 {mn:.2f} (특정 유형 전용 탐지기라면 정상일 수 있음)")

    # 7) 스레드 안전성
    if getattr(cls, "thread_safe", True):
        mismatches, errors = 0, 0
        with cf.ThreadPoolExecutor(max_workers=4) as ex:
            futs = [(n, ex.submit(run_once, copy.deepcopy(p))) for n, _, p in pages for _ in range(2)]
            for n, fut in futs:
                try:
                    r = fut.result(timeout=timeout)
                    if n in results and abs(r.score - results[n].score) > 1e-6:
                        mismatches += 1
                except Exception:
                    errors += 1
        if errors or mismatches:
            rep.add("스레드 안전성", WARN, f"동시 실행 시 오류 {errors}건, 결과 불일치 {mismatches}건 → thread_safe = False 선언 권장")
        else:
            rep.add("스레드 안전성", PASS, "4개 스레드 동시 실행 결과 일치")
    else:
        rep.add("스레드 안전성", SKIP, "thread_safe = False (엔진이 순차 실행)")
    if own_services:
        services.close()
    return rep
