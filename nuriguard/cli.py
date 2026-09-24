"""명령줄 인터페이스 (nuriguard-cli.exe).

예시::

    nuriguard-cli scan https://www.example.go.kr/board/list --crawl --depth 1 --out 결과.xlsx
    nuriguard-cli scan 저장폴더\\ urls.txt --mode fast --out result.csv
    nuriguard-cli evaluate 검증데이터셋폴더 --set-baseline
    nuriguard-cli plugins list
    nuriguard-cli plugins add 내탐지기.py
    nuriguard-cli plugins validate 내탐지기ID
    nuriguard-cli train-ngram 검증데이터셋폴더
    nuriguard-cli diagnose --bench
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import APP_TITLE, __version__
from .core.categories import category_label


def _setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def _load_config(args: argparse.Namespace) -> Any:
    from .config import Config

    cfg = Config.load(args.config) if getattr(args, "config", None) else Config.load()
    mode = getattr(args, "mode", None)
    if mode:
        cfg.apply_preset(mode, persist=False)
    rt: dict[str, Any] = {}

    def put(path: str, value: Any) -> None:
        node = rt
        parts = path.split(".")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = value

    if getattr(args, "no_ocr", False):
        put("ocr.enabled", False)
    if getattr(args, "no_llm", False):
        put("llm.enabled", False)
    if getattr(args, "timeout_per_target", None) is not None:
        put("scan.per_target_timeout_sec", args.timeout_per_target)
    if getattr(args, "total_timeout", None) is not None:
        put("scan.total_timeout_sec", args.total_timeout)
    if getattr(args, "workers", None):
        put("app.max_workers", args.workers)
    if getattr(args, "threshold", None) is not None:
        put("scan.decision_threshold", args.threshold)
    if getattr(args, "crawl", False):
        put("crawl.enabled", True)
    if getattr(args, "depth", None) is not None:
        put("crawl.max_depth", args.depth)
    if getattr(args, "max_pages", None) is not None:
        put("crawl.max_pages", args.max_pages)
    if getattr(args, "cloaking", False):
        put("network.cloaking_check", True)
    if getattr(args, "model", None):
        put("llm.model_path", str(Path(args.model).resolve()))
        put("llm.enabled", True)
    if rt:
        cfg = cfg.copy(rt)
    return cfg


def _add_scan_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--mode", choices=["fast", "balanced", "thorough"], help="속도/정밀도 모드 프리셋")
    p.add_argument("--no-ocr", action="store_true", help="이미지 OCR 끄기")
    p.add_argument("--no-llm", action="store_true", help="sLLM 재검증 끄기")
    p.add_argument("--timeout-per-target", type=float, help="대상 1건당 제한 시간(초)")
    p.add_argument("--total-timeout", type=float, help="전체 제한 시간(초)")
    p.add_argument("--workers", type=int, help="동시 처리 수")
    p.add_argument("--threshold", type=float, help="불법광고 판정 임계값 (기본 0.5)")
    p.add_argument("--only", help="이 탐지기들만 사용 (쉼표 구분 ID)")
    p.add_argument("--exclude", help="제외할 탐지기 (쉼표 구분 ID)")
    p.add_argument("--model", help="sLLM GGUF 모델 경로")
    p.add_argument("--config", help="설정 파일(yaml) 경로")


def _split(v: str | None) -> list[str] | None:
    return [x.strip() for x in v.split(",") if x.strip()] if v else None


def cmd_scan(args: argparse.Namespace) -> int:
    from .core.pipeline import Engine, ScanCallbacks
    from .exporters import export_results

    cfg = _load_config(args)
    inputs = list(args.inputs)
    if args.list:
        inputs.append(args.list)
    if not inputs:
        print("검사할 URL/파일/폴더를 입력하세요.", file=sys.stderr)
        return 2
    engine = Engine(cfg, only=_split(args.only), exclude=_split(args.exclude))
    print(f"{APP_TITLE} v{__version__}")
    status = engine.prepare(progress=None if args.quiet else (lambda m: print("  " + m)))
    for st in status.values():
        if st.enabled and not st.available:
            print(f"  [사용 불가] {st.name}: {st.reason}")
    cancel = threading.Event()

    def on_result(r: Any) -> None:
        if args.quiet:
            return
        mark = "■ 불법광고" if r.is_illegal and not r.error else ("× 오류" if r.error else "□ 정상")
        cat = f" [{category_label(r.category)}]" if r.is_illegal else ""
        print(f"{mark}{cat} {r.score:.2f}  {r.elapsed_ms / 1000:.2f}s  {r.target.display[:100]}")
        if r.error:
            print(f"      오류: {r.error}")
        elif r.is_illegal:
            for f in r.top_findings(2):
                print(f"      - {f.message}")

    try:
        summary = engine.scan(inputs, ScanCallbacks(on_result=on_result), cancel)
    except KeyboardInterrupt:
        cancel.set()
        print("중지됨")
        return 130
    finally:
        engine.close()
    print(f"\n완료: {summary.done}건 중 불법광고 {summary.illegal}건, 오류 {summary.errors}건, {summary.elapsed_sec:.1f}초")
    out = args.out or f"nuriguard_결과_{time.strftime('%Y%m%d_%H%M%S')}.{args.format or 'xlsx'}"
    path = export_results(summary.results, out, args.format)
    print(f"결과 저장: {path}")
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    from .evaluation.dataset import load_dataset
    from .evaluation.evaluator import Evaluator, apply_tuning, load_baseline, set_baseline
    from .evaluation.report import render_eval_html

    cfg = _load_config(args)
    ds = load_dataset(args.dataset)
    print(ds.summary())
    for w in ds.warnings[:10]:
        print("  경고:", w)
    from .core.pipeline import Engine

    engine = Engine(cfg.copy({"crawl": {"enabled": False}}), only=_split(args.only), exclude=_split(args.exclude))

    def prog(done: int, total: int, msg: str) -> None:
        if not args.quiet:
            print(f"\r  진행 {done}/{total}", end="", flush=True)

    ev = Evaluator(cfg)
    report = ev.run(ds, progress=prog, ablation=not args.no_ablation, tune=not args.no_tune, engine=engine)
    engine.close()
    print()
    run_dir = report.save(args.out_dir)
    o = report.overall
    print(f"F1 {o['f1']:.3f} · 정밀도 {o['precision']:.3f} · 재현율 {o['recall']:.3f} · 정확도 {o['accuracy']:.3f} · "
          f"AUC {o['auc'] if o['auc'] is not None else '-'}")
    print(f"TP {o['tp']} FP {o['fp']} TN {o['tn']} FN {o['fn']} · 평균 {report.timing['mean']:.2f}s · p95 {report.timing['p95']:.2f}s")
    print("\n탐지기별 (단독 F1 / 기여도 ΔF1 / 평균 ms)")
    for d in report.detectors:
        if not d.available:
            print(f"  - {d.id:18s} 사용 불가: {d.reason}")
            continue
        f1 = d.standalone["f1"] if d.standalone else None
        print(f"  - {d.id:18s} {('-' if f1 is None else f'{f1:.3f}'):>6s}  "
              f"{('-' if d.delta_f1 is None else f'{d.delta_f1:+.3f}'):>7s}  {d.avg_ms:8.1f}")
    if args.compare_baseline:
        base = load_baseline()
        if base is None:
            print("기준선이 없습니다 (--set-baseline 으로 지정).")
        else:
            comp = report.compare(base)
            print("기준선 대비:", json.dumps(comp["deltas"], ensure_ascii=False),
                  f"새로 맞힘 {len(comp['fixed'])}건, 새로 틀림 {len(comp['broken'])}건")
            (Path(run_dir) / "report.html").write_text(render_eval_html(report, comp), encoding="utf-8")
    if report.tuned:
        t = report.tuned
        cv = t.get("cross_validation")
        print(f"\n가중치 자동 보정 제안: bias={t['bias']} weights={t['weights']}"
              + (f" (교차검증 F1 {cv['f1']:.3f})" if cv else ""))
        if args.apply_tuning:
            apply_tuning(cfg, t)
            cfg.runtime = {}
            cfg.save()
            print("  → 설정에 적용했습니다.")
    if args.set_baseline:
        print("기준선 저장:", set_baseline(report))
    print(f"보고서: {Path(run_dir) / 'report.html'}")
    return 0


def cmd_plugins(args: argparse.Namespace) -> int:
    from .config import Config
    from .core.registry import PluginRegistry

    cfg = Config.load()
    reg = PluginRegistry(cfg).discover()
    if args.action == "list":
        for e in reg.entries():
            on = "사용" if reg.is_enabled(e.id) else "중지"
            print(f"[{on}] {e.id:20s} {e.kind:9s} w={reg.weight(e.id):.2f} v{e.version:8s} {e.origin:9s} {e.name}")
        for e in reg.failures():
            print(f"[오류] {e.id:20s} {e.path or e.module}: {e.error}")
        return 0
    if args.action == "validate":
        from .evaluation.validator import validate_plugin

        ids = args.ids or reg.ids()
        worst = 0
        for pid in ids:
            e = reg.get(pid)
            if e is None:
                print(f"없는 플러그인: {pid}")
                worst = 1
                continue
            rep = validate_plugin(e, cfg)
            print(rep.to_text())
            if rep.status == "FAIL":
                worst = 1
        return worst
    if args.action == "add":
        added = reg.import_plugin(args.ids[0])
        print("추가됨:", ", ".join(added) or "(새 ID 없음 - 기존 플러그인을 교체했을 수 있음)")
        from .evaluation.validator import validate_plugin

        for pid in added:
            print(validate_plugin(reg.get(pid), cfg).to_text())
        return 0
    if args.action == "remove":
        print("이동됨:", reg.remove_plugin(args.ids[0]))
        return 0
    if args.action in ("enable", "disable"):
        for pid in args.ids:
            cfg.set_plugin_enabled(pid, args.action == "enable")
        cfg.save()
        print("저장했습니다.")
        return 0
    return 2


def cmd_train(args: argparse.Namespace) -> int:
    from .ml.train import train_ngram

    cfg = _load_config(args)
    res = train_ngram(args.dataset, cfg, out_path=args.out, epochs=args.epochs, use_ocr=args.ocr,
                      progress=lambda d, t, m: print(f"\r  텍스트 추출 {d}/{t}", end="", flush=True))
    print()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_diagnose(args: argparse.Namespace) -> int:
    from .diagnostics import benchmark, component_status, recommend, system_info

    cfg = _load_config(args)
    info = system_info()
    print(json.dumps(info, ensure_ascii=False, indent=2))
    print(json.dumps(component_status(cfg), ensure_ascii=False, indent=2))
    if args.bench:
        b = benchmark(cfg, with_llm=not args.no_llm)
        print(json.dumps(b, ensure_ascii=False, indent=2, default=str))
        print("권장 설정:", json.dumps(recommend(info, b), ensure_ascii=False))
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    from .config import Config, user_config_path

    cfg = Config.load()
    if args.action == "path":
        print(user_config_path())
    elif args.action == "reset":
        cfg.reset_user()
        cfg.save()
        print("사용자 설정을 초기화했습니다.")
    else:
        import yaml

        print(yaml.safe_dump(cfg.merged(), allow_unicode=True, sort_keys=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nuriguard-cli", description=f"{APP_TITLE} (명령줄)")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true", help="상세 로그")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("scan", help="URL/파일/폴더 검사")
    s.add_argument("inputs", nargs="*", help="URL, HTML/이미지/텍스트 파일, 폴더, URL 목록(.txt/.csv)")
    s.add_argument("--list", help="URL 목록 파일")
    s.add_argument("--out", "-o", help="결과 파일 (.xlsx/.csv/.json/.html)")
    s.add_argument("--format", choices=["xlsx", "csv", "json", "html"])
    s.add_argument("--crawl", action="store_true", help="같은 사이트 내부 링크도 검사")
    s.add_argument("--depth", type=int, help="크롤링 깊이")
    s.add_argument("--max-pages", type=int, help="크롤링 최대 페이지 수")
    s.add_argument("--cloaking", action="store_true", help="검색봇 위장 재요청으로 클로킹 확인")
    s.add_argument("--quiet", "-q", action="store_true")
    _add_scan_options(s)
    s.set_defaults(func=cmd_scan)

    e = sub.add_parser("evaluate", help="정답 데이터셋으로 검증")
    e.add_argument("dataset", help="labels.csv 가 있는 폴더, positive/negative 폴더, 또는 JSONL")
    e.add_argument("--out-dir", help="결과 저장 폴더")
    e.add_argument("--no-ablation", action="store_true", help="탐지기별 기여도 분석 생략")
    e.add_argument("--no-tune", action="store_true", help="가중치 자동 보정 생략")
    e.add_argument("--apply-tuning", action="store_true", help="보정 결과를 설정에 적용")
    e.add_argument("--set-baseline", action="store_true", help="이번 결과를 기준선으로 저장")
    e.add_argument("--compare-baseline", action="store_true", help="기준선과 비교")
    e.add_argument("--quiet", "-q", action="store_true")
    _add_scan_options(e)
    e.set_defaults(func=cmd_evaluate)

    pl = sub.add_parser("plugins", help="플러그인(탐지 알고리즘) 관리")
    pl.add_argument("action", choices=["list", "validate", "add", "remove", "enable", "disable"])
    pl.add_argument("ids", nargs="*", help="플러그인 ID 또는 추가할 파일 경로")
    pl.set_defaults(func=cmd_plugins)

    t = sub.add_parser("train-ngram", help="ML 텍스트 분류기 학습")
    t.add_argument("dataset")
    t.add_argument("--out", help="모델 저장 경로 (기본: data/models/ngram.npz)")
    t.add_argument("--epochs", type=int, default=300)
    t.add_argument("--ocr", action="store_true", help="이미지 OCR 텍스트도 학습에 사용")
    t.add_argument("--config")
    t.set_defaults(func=cmd_train)

    d = sub.add_parser("diagnose", help="실행 환경 진단 및 속도 측정")
    d.add_argument("--bench", action="store_true", help="OCR/sLLM 속도 측정")
    d.add_argument("--no-llm", action="store_true")
    d.add_argument("--model", help="속도 측정에 사용할 GGUF 모델 경로")
    d.add_argument("--config")
    d.set_defaults(func=cmd_diagnose)

    c = sub.add_parser("config", help="설정 보기/경로/초기화")
    c.add_argument("action", nargs="?", default="show", choices=["show", "path", "reset"])
    c.set_defaults(func=cmd_config)
    return p


def main(argv: list[str] | None = None) -> int:
    _setup_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        logging.getLogger("nuriguard").debug("오류", exc_info=True)
        print(f"오류: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
