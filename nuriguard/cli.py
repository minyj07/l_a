"""명령줄 인터페이스 (nuriguard-cli.exe).

예시::

    nuriguard-cli audit https://www.example.go.kr/            # 사이트 점검 → result.json / result_extra.json
    nuriguard-cli audit https://www.example.go.kr/ --answers 정답.json   # 점검 + 채점
    nuriguard-cli score result.json 정답.json                 # 결과 파일 채점
    nuriguard-cli testsite --port 8765                         # 검증용 테스트 사이트 실행
    nuriguard-cli bench                                        # 벤치마크 사이트 8종으로 현재 설정 채점
    nuriguard-cli tune --apply                                 # 추천 설정 찾기 → 설정에 저장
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


def _own_console() -> bool:
    """Windows 에서 이 프로세스만 쓰는 콘솔 창인지 (탐색기에서 두 번 눌러 실행한 경우).

    cmd·PowerShell 창에서 실행했으면 그 셸도 같은 콘솔을 쓰므로 False.
    """
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes

        return int(ctypes.windll.kernel32.GetConsoleProcessList((ctypes.c_uint * 2)(), 2)) == 1  # type: ignore[attr-defined]
    except Exception:
        return False


def _interactive(parser: argparse.ArgumentParser) -> int:
    """명령 없이 두 번 눌러 실행한 경우: 창이 바로 닫히지 않게 도움말을 보여 주고 명령을 입력받아 실행."""
    import shlex

    parser.print_help()
    print("\n이 프로그램은 명령줄 도구입니다. 아래에 명령을 입력하면 실행합니다 (예: audit https://www.example.go.kr/).\n"
          "그냥 Enter 를 누르거나 exit 를 입력하면 창을 닫습니다.")
    while True:
        try:
            line = input("\nnuriguard-cli> ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if not line or line.lower() in ("exit", "quit", "q"):
            return 0
        try:
            argv = shlex.split(line.replace("\\", "\\\\"))   # 따옴표는 셸처럼, Windows 경로의 \ 는 그대로
        except ValueError as exc:
            print(f"입력 오류: {exc}")
            continue
        if argv and argv[0].lower() in ("nuriguard-cli", "nuriguard-cli.exe"):
            argv = argv[1:]
        if not argv:
            continue
        try:
            code = main(argv)
        except SystemExit as exc:   # argparse 의 사용법 오류·--help 는 창을 닫지 않음
            code = int(exc.code or 0) if isinstance(exc.code, int) or exc.code is None else 2
        print(f"\n(종료 코드 {code})")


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


def _audit_config(args: argparse.Namespace) -> Any:
    from .config import Config

    cfg = Config.load(args.config) if getattr(args, "config", None) else Config.load()
    if getattr(args, "mode", None):
        cfg.apply_preset(args.mode, persist=False)
    rt: dict[str, Any] = {"audit": {}}
    a = rt["audit"]
    if args.engine:
        a["engine"] = args.engine
    if args.budget is not None:
        a["time_budget_sec"] = args.budget
    if args.max_pages is not None:
        a["max_pages"] = args.max_pages
    if args.concurrency is not None:
        a["concurrency"] = args.concurrency
    if args.scope:
        a["scope"] = args.scope
    if args.browser:
        a["browser_path"] = args.browser
    if args.channel:
        a["browser_channel"] = args.channel
    if args.no_extra:
        a["write_extra"] = False
        a["run_deferred"] = False
    if args.no_deferred:
        a["run_deferred"] = False
    if args.no_llm:
        a["llm_verify"] = False
    if args.show_browser:
        a["headless"] = False
    if getattr(args, "no_challenge_window", False):
        a["challenge_manual"] = False
    return cfg.copy(rt)


def cmd_audit(args: argparse.Namespace) -> int:
    from .site.auditor import AuditCallbacks, run_audit

    cfg = _audit_config(args)
    quiet = args.quiet
    t0 = time.monotonic()

    def on_page(rep: Any) -> None:
        if quiet:
            return
        tag = "중복" if rep.duplicate_of else ("오류" if rep.error else f"{rep.findings}건")
        print(f"  [{time.monotonic() - t0:6.1f}s] {tag:>5} {rep.url}" + (f"  ({rep.error})" if rep.error else ""), flush=True)

    def on_status(msg: str) -> None:
        if not quiet:
            print(msg, flush=True)

    def on_challenge(kind: str, info: dict[str, Any]) -> None:
        # 조용히(-q) 실행해도 사용자가 창에서 확인해야 한다는 안내는 보여 줌
        if quiet and kind == "challenge":
            print(f"보안 확인 필요: 새로 열린 브라우저 창에서 확인을 마치면 이어서 점검합니다 "
                  f"(최대 {info.get('timeout', 0):.0f}초, 중지: Ctrl+C) · {info.get('url', '')}", file=sys.stderr, flush=True)

    cancel = threading.Event()
    out_dir = Path(args.out).resolve() if args.out else None
    try:
        res = run_audit(cfg, args.url, out_dir=out_dir, cancel_event=cancel,
                        callbacks=AuditCallbacks(on_page=on_page, on_status=on_status, on_challenge=on_challenge))
    except KeyboardInterrupt:
        cancel.set()
        return 130
    summary = res.summary_dict()
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print()
        print(f"탐지 완료: {summary['elapsed_sec']}초 · 방문 {summary['pages']}쪽 · 엔진 {summary['engine']}")
        print(f"검출 {summary['findings']}건 {summary['by_technique']} · 추가 유형 {summary['extra_findings']}건")
        print(f"result.json      : {res.result_path}")
        if res.extra_path:
            print(f"result_extra.json: {res.extra_path}")
        ch = summary.get("stats", {}).get("challenge")
        if ch:
            print(f"보안 확인: {ch['pages']}쪽 · 사용자 통과 {ch['user']}회 · 자동 통과 {ch['auto']}쪽 · "
                  f"점검하지 못함 {ch['failed'] + ch['blocked']}쪽")
        for note in res.notes:
            print(f"참고: {note}")
        if res.error:
            print(f"오류: {res.error}")
    if args.answers:
        from .site.scoring import load_answers, score

        answers = load_answers(args.answers, base=args.base or "")
        rep = score(res.result_path, answers, cfg, resolver="browser")
        print()
        print(rep.summary())
        for fp in rep.false_positives[:30]:
            print(f"  오탐 {fp['technique']:<11} {fp['url']} | {fp['location']} ({fp['reason']})")
        for m in rep.misses[:30]:
            print(f"  미탐 {m['technique']:<11} {m['url']} | {m['location']}")
    return 0 if res.result_path and not res.error else 1


def cmd_score(args: argparse.Namespace) -> int:
    from .config import Config
    from .site.scoring import load_answers, score

    answers = load_answers(args.answers, base=args.base or "")
    rep = score(args.result, answers, Config.load(), resolver=args.resolver)
    if args.json:
        print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))
        return 0
    print(rep.summary())
    for e in rep.schema_errors[:20]:
        print(f"  스키마: {e}")
    for fp in rep.false_positives[:50]:
        print(f"  오탐 {fp['technique']:<11} {fp['url']} | {fp['location']} ({fp['reason']})")
    for m in rep.misses[:50]:
        print(f"  미탐 {m['technique']:<11} {m['url']} | {m['location']}")
    return 0


def _bench_config(args: argparse.Namespace) -> Any:
    from .config import Config

    cfg = Config.load(args.config) if getattr(args, "config", None) else Config.load()
    rt: dict[str, Any] = {"audit": {}}
    if getattr(args, "no_llm", False):
        rt["llm"] = {"enabled": False}
    if getattr(args, "engine", None):
        rt["audit"]["engine"] = args.engine
    if getattr(args, "browser", None):
        rt["audit"]["browser_path"] = args.browser
    if getattr(args, "channel", None):
        rt["audit"]["browser_channel"] = args.channel
    return cfg.copy(rt)


def _parse_sets(items: list[str] | None) -> dict[str, Any]:
    import yaml

    out: dict[str, Any] = {}
    for it in items or []:
        if "=" not in it:
            raise ValueError(f"--set 은 '설정.키=값' 형식이어야 합니다: {it}")
        k, v = it.split("=", 1)
        out[k.strip()] = yaml.safe_load(v)
    return out


def cmd_benchsite(args: argparse.Namespace) -> int:
    from .site import bench

    if args.export:
        paths = bench.export_answers(args.export, base=args.base or "{BASE}")
        for p in paths:
            print(p)
        return 0
    srv = bench.start(args.port, args.host, latency=not args.no_latency)
    print(f"벤치마크 사이트: {srv.base}/  (Ctrl+C 로 종료)")
    for sid, site in bench.all_sites().items():
        sm = site.summary()
        print(f"  {sid:<10} {site.entry_url(srv.base):<40} 정답 {sm['answers']:>3}건 · {sm['pages']:>3}쪽 · {site.name}")
    print("정답 파일 저장: nuriguard-cli benchsite --export 폴더 --base " + srv.base)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    from .site.tuning import run_bench

    cfg = _bench_config(args)
    sites = _split(args.sites)
    overrides = _parse_sets(args.set)

    def on_site(s: Any) -> None:
        if not args.json and not args.quiet:
            print(f"  {s.id:<10} 검출 {s.tp}/{s.answers} · 오탐 {s.fp} · {s.elapsed_sec:.1f}초", flush=True)

    res = run_bench(cfg, sites, overrides=overrides, on_site=on_site)
    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return 0
    print()
    print(res.summary())
    for s in res.sites:
        for m in s.misses[:20]:
            print(f"  미탐 {s.id:<10} {m['technique']:<11} {m['url']} | {m['location']}")
        for f in s.false_positives[:20]:
            print(f"  오탐 {s.id:<10} {f['technique']:<11} {f['url']} | {f['location']} ({f['reason']})")
    return 0


def cmd_tune(args: argparse.Namespace) -> int:
    from .site.tuning import apply_recommendation, tune

    cfg = _bench_config(args)
    cancel = threading.Event()

    def progress(done: int, total: int, msg: str) -> None:
        if not args.json and not args.quiet:
            print(f"  [{done}/{total}] {msg}", flush=True)

    def on_log(msg: str) -> None:
        if not args.json and not args.quiet:
            print(msg, flush=True)

    try:
        rep = tune(cfg, "full" if args.full else "quick", _split(args.sites), cancel=cancel, progress=progress, on_log=on_log)
    except KeyboardInterrupt:
        cancel.set()
        return 130
    out = rep.save(Path(args.out).resolve() if args.out else None)
    if args.json:
        print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))
    else:
        print()
        print(rep.summary())
        print(f"보고서: {out / 'report.html'}")
    if args.apply and rep.recommended:
        from .config import Config

        user = Config.load(args.config) if args.config else Config.load()
        apply_recommendation(user, rep.recommended)
        p = user.save()
        if not args.json:
            print(f"추천 설정을 적용했습니다: {p}")
    return 0


def cmd_testsite(args: argparse.Namespace) -> int:
    from .site.testsite import start

    srv, base = start(args.port, args.host)
    print(f"테스트 사이트: {base}/  (Ctrl+C 로 종료)")
    print("정답 채점: nuriguard-cli score result.json test --base " + base)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nuriguard-cli", description=f"{APP_TITLE} (명령줄)")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true", help="상세 로그")
    sub = p.add_subparsers(dest="cmd")

    au = sub.add_parser("audit", help="사이트 점검 (진입 URL → result.json / result_extra.json)")
    au.add_argument("url", help="점검할 사이트의 진입 URL")
    au.add_argument("--out", "-o", help="결과 파일 폴더 (기본: 실행 파일 폴더)")
    au.add_argument("--mode", choices=["fast", "balanced", "thorough"], help="속도/정밀도 모드")
    au.add_argument("--engine", choices=["auto", "browser", "static"], help="탐색 엔진 (기본 auto)")
    au.add_argument("--browser", help="브라우저 실행 파일 경로 (기본: 내장 Chromium → Edge → Chrome 자동)")
    au.add_argument("--channel", choices=["msedge", "chrome", "chromium"], help="설치된 브라우저 종류를 지정 (예: msedge)")
    au.add_argument("--budget", type=float, help="전체 시간 예산(초, 기본 1200)")
    au.add_argument("--max-pages", type=int, help="최대 방문 페이지 수")
    au.add_argument("--concurrency", type=int, help="동시에 여는 탭 수")
    au.add_argument("--scope", choices=["host", "domain", "prefix"], help="탐색 범위")
    au.add_argument("--no-extra", action="store_true", help="추가 유형(result_extra.json) 끄기")
    au.add_argument("--no-deferred", action="store_true", help="탐지 완료 뒤 OCR 등 느린 추가 분석 끄기")
    au.add_argument("--no-llm", action="store_true", help="애매한 후보 sLLM 재확인 끄기")
    au.add_argument("--show-browser", action="store_true", help="브라우저 창을 보이게 실행 (문제 확인용)")
    au.add_argument("--no-challenge-window", action="store_true",
                    help="보안 확인(Cloudflare 등) 화면이 나와도 브라우저 창을 띄워 기다리지 않음 (해당 페이지는 점검하지 못함으로 기록)")
    au.add_argument("--answers", help="정답 파일이 있으면 점검 뒤 바로 채점")
    au.add_argument("--base", help="정답 파일의 상대 URL 에 붙일 주소")
    au.add_argument("--json", action="store_true", help="요약을 JSON 으로 출력")
    au.add_argument("--quiet", "-q", action="store_true")
    au.add_argument("--config", help="설정 파일(yaml) 경로")
    au.set_defaults(func=cmd_audit)

    sc = sub.add_parser("score", help="result.json 을 정답셋으로 채점 (적격평가 방식)")
    sc.add_argument("result", help="result.json 경로")
    sc.add_argument("answers", help="정답 파일 (JSON items/findings, CSV url,location,technique)")
    sc.add_argument("--base", help="정답 파일의 상대 URL 에 붙일 주소 (예: http://127.0.0.1:8765)")
    sc.add_argument("--resolver", choices=["browser", "static", "string"], default="browser",
                    help="선택자 비교 방법: browser(브라우저로 같은 요소인지 확인) / static(HTML 만으로 확인) / string(문자열 비교)")
    sc.add_argument("--json", action="store_true")
    sc.set_defaults(func=cmd_score)

    ts = sub.add_parser("testsite", help="검증용 테스트 사이트 실행 (정답셋 포함)")
    ts.add_argument("--port", type=int, default=8765)
    ts.add_argument("--host", default="127.0.0.1")
    ts.set_defaults(func=cmd_testsite)

    bs = sub.add_parser("benchsite", help="여러 형태의 벤치마크 사이트 8종 실행 (정답셋 포함)")
    bs.add_argument("--port", type=int, default=8766)
    bs.add_argument("--host", default="127.0.0.1")
    bs.add_argument("--no-latency", action="store_true", help="응답 지연 흉내 끄기")
    bs.add_argument("--export", help="사이트별 정답 파일(answers_<id>.json)을 이 폴더에 저장하고 종료")
    bs.add_argument("--base", help="--export 때 정답 URL 앞에 붙일 주소 (기본: {BASE} 그대로)")
    bs.set_defaults(func=cmd_benchsite)

    for name, helptext in (("bench", "현재 설정으로 벤치마크 사이트를 점검·채점 (추정 점수)"),
                           ("tune", "벤치마크 사이트로 추천 설정 찾기")):
        bp = sub.add_parser(name, help=helptext)
        bp.add_argument("--sites", help="사용할 사이트 ID (쉼표 구분, 기본: 모두)")
        bp.add_argument("--no-llm", action="store_true", help="sLLM 재확인 끄기")
        bp.add_argument("--engine", choices=["auto", "browser", "static"])
        bp.add_argument("--browser", help="브라우저 실행 파일 경로")
        bp.add_argument("--channel", choices=["msedge", "chrome", "chromium"])
        bp.add_argument("--json", action="store_true")
        bp.add_argument("--quiet", "-q", action="store_true")
        bp.add_argument("--config", help="설정 파일(yaml) 경로")
        if name == "bench":
            bp.add_argument("--set", action="append", metavar="설정.키=값", help="이번 실행에만 바꿀 설정 (여러 번 가능)")
            bp.set_defaults(func=cmd_bench)
        else:
            bp.add_argument("--full", action="store_true", help="모든 설정 항목 확인 (기본: 주요 항목만)")
            bp.add_argument("--apply", action="store_true", help="찾은 추천 설정을 사용자 설정에 저장")
            bp.add_argument("--out", help="보고서 폴더 (기본: 데이터 폴더/tuning/시각)")
            bp.set_defaults(func=cmd_tune)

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
    from .envfile import load_env

    load_env()
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not getattr(args, "cmd", None):
        if argv is None and _own_console():
            return _interactive(parser)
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
