"""디자인 작업용 화면 캡처: 프로그램의 모든 화면·대화상자·메뉴와 결과 보고서를 PNG 로 저장합니다.

    python tools/capture_screens.py                       # 바탕 화면 폴더 'NuriGuard_화면캡처' 에 저장
    python tools/capture_screens.py --out D:\\캡처 --quick  # 오래 걸리는 단계(추천 설정 찾기) 생략
    python tools/capture_screens.py --scale 1.5           # 150% 배율(고해상도)로 그리기

- 설정·점검 이력은 임시 데이터 폴더를 쓰므로 실제 설정과 점검 이력에는 영향이 없습니다.
- 프로그램에 들어 있는 테스트 사이트·벤치마크 사이트를 실제로 점검해 결과가 채워진 화면도 찍습니다
  (점검용 브라우저 필요, 전체 약 5분 · --quick 약 2분).
- 창을 화면에 띄우지 않고(offscreen) 그립니다. 파일 선택 창처럼 Windows 가 직접 그리는 창과 창 제목 표시줄은 빠집니다.
- 찍은 파일 목록과 설명은 같은 폴더의 index.html 에서 한눈에 볼 수 있습니다.
"""

from __future__ import annotations

import argparse
import html
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent

# 미리 정해 둔 예시 값 (실제 점검 결과가 아닌 화면 요소 시연용)
EXAMPLE_CHALLENGE_URL = "https://www.example.go.kr/bbs/selectBoardArticle.do?nttId=1024"
EXAMPLE_MEMO = "담당 부서에 게시글 삭제 요청함"


def _default_out() -> Path:
    desk = Path.home() / "Desktop"
    return (desk if desk.is_dir() else Path.home()) / "NuriGuard_화면캡처"


class Capture:
    """화면을 그려 저장하고, 모달 대화상자·팝업 메뉴가 뜨면 찍은 뒤 닫는다."""

    def __init__(self, app: Any, win: Any, out: Path) -> None:
        from PySide6.QtCore import QTimer

        self.app, self.win, self.out = app, win, out
        self.items: list[tuple[str, str, str, str]] = []   # (파일, 묶음, 제목, 설명)
        self.section = ""
        self.errors: list[str] = []
        self.expect: list[dict[str, Any]] = []
        self.opened: list[str] = []                          # 프로그램이 열려고 한 파일·폴더
        self._seen: Any = None
        self._seen_t = 0.0
        self._stray_t = 0.0
        self.timer = QTimer()
        self.timer.timeout.connect(self._tick)
        self.timer.start(100)

    # ------------------------------------------------------------ 저장
    def save(self, pm: Any, title: str, desc: str = "") -> None:
        n = len(self.items) + 1
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in title.replace(" ", "_")).strip("_")
        name = f"{n:02d}_{safe}.png"
        pm.save(str(self.out / name), "PNG")
        self.items.append((name, self.section, title, desc))
        print(f"  [{n:02d}] {title}", flush=True)

    def save_file(self, src: Path, title: str, desc: str = "") -> None:
        n = len(self.items) + 1
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in title.replace(" ", "_")).strip("_")
        name = f"{n:02d}_{safe}{src.suffix}"
        shutil.copyfile(src, self.out / name)
        self.items.append((name, self.section, title, desc))
        print(f"  [{n:02d}] {title}", flush=True)

    def pump(self, sec: float = 0.3) -> None:
        from PySide6.QtCore import QEventLoop

        end = time.monotonic() + sec
        while time.monotonic() < end:
            self.app.processEvents(QEventLoop.AllEvents, 50)
            time.sleep(0.01)

    def wait(self, cond: Callable[[], bool], timeout: float = 180.0, what: str = "") -> bool:
        from PySide6.QtCore import QEventLoop

        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.app.processEvents(QEventLoop.AllEvents, 50)
            if cond():
                return True
            time.sleep(0.03)
        self.errors.append(f"시간 초과: {what or cond}")
        return False

    def snap(self, title: str, desc: str = "", widget: Any = None, settle: float = 0.6) -> None:
        self.pump(settle)
        self.save((widget or self.win).grab(), title, desc)

    def over_window(self, popup: Any) -> Any:
        """팝업(메뉴·목록)을 창 그림 위 제자리에 겹쳐 그림."""
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QPainter

        base = self.win.grab()
        pos = popup.mapToGlobal(QPoint(0, 0)) - self.win.mapToGlobal(QPoint(0, 0))
        p = QPainter(base)
        p.drawPixmap(pos, popup.grab())
        p.end()
        return base

    # ------------------------------------------------------------ 대화상자·메뉴
    def on_modal(self, title: str, desc: str = "", after: Callable[[Any], None] | None = None,
                 popup: bool = False) -> dict[str, Any]:
        e = {"title": title, "desc": desc, "after": after, "popup": popup, "done": False}
        self.expect.append(e)
        return e

    @staticmethod
    def close(w: Any) -> None:
        from PySide6.QtWidgets import QDialog

        if isinstance(w, QDialog):
            w.reject()
        else:
            w.close()

    def _tick(self) -> None:
        from PySide6.QtWidgets import QApplication

        modal, popup = QApplication.activeModalWidget(), QApplication.activePopupWidget()
        if not self.expect:
            stray = modal or popup
            if stray is None or not stray.isVisible():
                self._stray_t = 0.0
                return
            if not self._stray_t:
                self._stray_t = time.monotonic()
            elif time.monotonic() - self._stray_t > 2.0:   # 예상하지 못한 창: 찍어 두고 닫음
                self._stray_t = 0.0
                self.timer.stop()
                try:
                    self.save(stray.grab(), "예상하지_못한_창", stray.windowTitle())
                    self.close(stray)
                finally:
                    self.timer.start(100)
            return
        e = self.expect[0]
        w = popup if e["popup"] else modal
        if w is None or not w.isVisible():
            self._seen = None
            return
        if self._seen is not w:
            self._seen, self._seen_t = w, time.monotonic()
            return
        if time.monotonic() - self._seen_t < 0.6:
            return
        self.timer.stop()
        try:
            self.save(self.over_window(w) if e["popup"] else w.grab(), e["title"], e["desc"])
            self.expect.pop(0)
            (e["after"] or self.close)(w)
        except Exception:
            self.errors.append(f"{e['title']}: {traceback.format_exc()}")
            self.expect.pop(0) if self.expect and self.expect[0] is e else None
            self.close(w)
        finally:
            e["done"] = True
            self._seen = None
            self.timer.start(100)

    def trigger(self, fn: Callable[[], Any], title: str, desc: str = "", after: Callable[[Any], None] | None = None,
                popup: bool = False, timeout: float = 30.0) -> None:
        """fn 이 띄우는 대화상자(또는 팝업)를 찍고 닫음."""
        e = self.on_modal(title, desc, after, popup)
        fn()
        self.wait(lambda: e["done"], timeout, title)
        if not e["done"] and e in self.expect:
            self.expect.remove(e)

    def step(self, name: str, fn: Callable[[], Any]) -> None:
        try:
            fn()
        except Exception:
            self.errors.append(f"{name}: {traceback.format_exc()}")
            print(f"  ! {name} 실패", flush=True)


# ---------------------------------------------------------------------------
def _screenshot_html(paths: list[tuple[Path, str, str]], cap: Capture) -> None:
    """HTML 보고서를 브라우저로 열어 페이지 전체를 찍음."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        cap.errors.append("playwright 없음: 보고서 화면 생략")
        return
    from nuriguard.config import Config
    from nuriguard.site.browser import find_browser_candidates

    with sync_playwright() as p:
        browser = None
        for c in find_browser_candidates(Config()):   # 점검과 같은 순서 (내장 Chromium → Edge → Chrome)
            kw = {"executable_path": c["executable"]} if c.get("executable") else ({"channel": c["channel"]} if c.get("channel") else {})
            try:
                browser = p.chromium.launch(**kw)
                break
            except Exception:
                continue
        if browser is None:
            cap.errors.append("브라우저를 열 수 없음: 보고서 화면 생략")
            return
        page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
        for path, title, desc in paths:
            try:
                page.goto(path.resolve().as_uri())
                page.wait_for_timeout(500)
                shot = cap.out / "_tmp_report.png"
                page.screenshot(path=str(shot), full_page=True)
                cap.save_file(shot, title, desc)
                shot.unlink()
            except Exception:
                cap.errors.append(f"{title}: {traceback.format_exc()}")
        browser.close()


def _write_index(cap: Capture, meta: dict[str, str]) -> None:
    rows, cur = [], None
    for name, section, title, desc in cap.items:
        if section != cur:
            rows.append(f"<h2>{html.escape(section)}</h2>")
            cur = section
        rows.append(f"<figure><figcaption><b>{html.escape(name)}</b> · {html.escape(title)}"
                    f"{'<br><span>' + html.escape(desc) + '</span>' if desc else ''}</figcaption>"
                    f"<a href='{html.escape(name)}'><img src='{html.escape(name)}' loading='lazy'></a></figure>")
    info = " · ".join(f"{k}: {html.escape(v)}" for k, v in meta.items())
    (cap.out / "index.html").write_text(f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<title>NuriGuard 화면 캡처</title><style>
body{{font-family:Pretendard,'Malgun Gothic',sans-serif;background:#F4F6F9;color:#191F28;margin:0;padding:24px 32px}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:17px;margin:34px 0 10px;padding-top:12px;border-top:1px solid #D1D6DB}}
.meta{{color:#4E5968;font-size:13px}} figure{{margin:0 0 26px}} figcaption{{font-size:14px;margin-bottom:6px}}
figcaption span{{color:#4E5968;font-size:13px}} img{{max-width:100%;border:1px solid #D1D6DB;border-radius:6px;background:#fff}}
</style></head><body><h1>NuriGuard 화면 캡처 ({len(cap.items)}장)</h1><p class="meta">{info}</p>
{''.join(rows)}</body></html>""", encoding="utf-8")


# ---------------------------------------------------------------------------
def run(args: argparse.Namespace) -> int:
    out = Path(args.out) / time.strftime("%Y%m%d_%H%M%S")   # 찍을 때마다 새 폴더 (기존 파일은 건드리지 않음)
    out.mkdir(parents=True, exist_ok=True)
    data = Path(tempfile.mkdtemp(prefix="nuriguard_shots_"))
    os.environ["QT_QPA_PLATFORM"] = args.platform
    os.environ["NURIGUARD_DATA_DIR"] = str(data)
    if args.scale and args.scale != 1.0:
        os.environ["QT_SCALE_FACTOR"] = str(args.scale)
    sys.path.insert(0, str(ROOT))

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

    from nuriguard import __version__
    from nuriguard.gui import audit_tab, bench_panel, detectors_tab, eval_tab, main_window, settings_tab
    from nuriguard.gui.theme import apply_theme

    app = QApplication.instance() or QApplication(["NuriGuard"])
    apply_theme(app)
    win = main_window.MainWindow()
    win.resize(args.width, args.height)
    win.show()
    cap = Capture(app, win, out)

    def fake_open(path: Any) -> None:   # 파일·폴더를 실제로 열지 않고 경로만 기록
        cap.opened.append(str(path))

    for mod in (audit_tab, bench_panel, detectors_tab, eval_tab, main_window, settings_tab):
        mod.open_path = fake_open
    cap.pump(1.0)
    t_start = time.monotonic()
    reports: list[tuple[Path, str, str]] = []

    def page(i: int) -> None:
        win.show_page(i)
        cap.pump(0.4)

    def button(parent: Any, text: str) -> QPushButton:
        return next(b for b in parent.findChildren(QPushButton) if b.text() == text)

    # 테스트 사이트·벤치마크 사이트 (프로그램에 들어 있는 정답 포함 사이트)
    from nuriguard.site import bench, testsite

    test_srv, test_base = testsite.start()
    bench_srv = bench.start()
    at = win.audit_tab

    # ── 1. 사이트 점검 ─────────────────────────────────────────────
    cap.section = "1. 사이트 점검"
    print(cap.section, flush=True)
    cap.snap("사이트 점검 - 첫 화면", "처음 실행했을 때 화면 (큰 문구 + 가운데 주소 캡슐, 천천히 도는 배경)")
    cap.step("주소 필요", lambda: cap.trigger(at.btn_start.click, "대화상자 - 주소 필요 (안내)",
                                               "주소 없이 [탐지 시작]을 누른 경우 (QMessageBox 안내)"))

    def first_audit() -> None:      # 점검 이력에 두 번째 줄을 만들기 위한 점검
        at.start(bench.get_site("egov").entry_url(bench_srv.base))
        cap.wait(lambda: not at.running, 240, "egov 점검")
    cap.step("egov 점검", first_audit)

    def score_after(box: Any) -> None:
        box.adjustSize()
        for b in box.buttons():
            if box.buttonRole(b) == QMessageBox.ActionRole:      # '자세히'
                b.click()
                cap.pump(0.6)
                cap.save(box.grab(), "대화상자 - 채점 결과 (자세히 펼침)", "정답 대비 오탐·미탐 목록")
                break
        box.reject()

    score_dialog = cap.on_modal("대화상자 - 채점 결과", "테스트 사이트 점검이 끝나면 자동으로 채점해 보여 주는 창",
                                after=score_after)

    def test_audit() -> None:
        at.start(test_base + "/", score_with={"answers": "test", "base": test_base})
        cap.pump(0.35)
        cap.snap("사이트 점검 - 화면 전환 중", "주소 캡슐이 위로 올라가 넓은 판으로 바뀌고 결과 구역이 아래에서 올라오는 중간 모습")
        cap.wait(lambda: len(at.model.rows) >= 4, 120, "검출 4건")
        cap.snap("사이트 점검 - 탐지 중", "점검 진행 중 (진행 막대·경과 시간·실시간 검출 수)")
        at.challenge_banner.waiting(EXAMPLE_CHALLENGE_URL, 287)
        cap.snap("사이트 점검 - 보안 확인 안내", "Cloudflare 같은 보안 확인 화면을 만났을 때 나오는 안내 띠 (주소는 예시)")
        at.challenge_banner.done()
        cap.wait(lambda: score_dialog["done"], 300, "채점 결과 창")
        cap.wait(lambda: not at.running, 60, "점검 종료")
    cap.step("테스트 사이트 점검", test_audit)
    if not score_dialog["done"] and score_dialog in cap.expect:
        cap.expect.remove(score_dialog)

    def rows_of(technique: str) -> list[int]:
        out_rows = []
        for r in range(at.proxy.rowCount()):
            f = at.proxy.data(at.proxy.index(r, 0), Qt.UserRole)
            if f is not None and (not technique or f.technique == technique):
                out_rows.append(r)
        return out_rows

    def results() -> None:
        at.show_list("results")
        at.table.setFocus()
        at.table.selectRow(0)
        cap.snap("사이트 점검 - 결과와 상세", "점검이 끝난 뒤 첫 항목을 고른 화면 (오른쪽: 근거 원문·위치·판단 근거)")
        for r, st in ((1, "confirmed"), (2, "false_positive"), (3, "resolved")):
            if r < at.proxy.rowCount():
                at.table.selectRow(r)
                cap.pump(0.1)
                at._set_status(st)
        at.table.selectRow(1)
        cap.snap("사이트 점검 - 처리 상태", "항목별 처리 상태(불법광고 확인·오탐·조치 완료)를 바꾼 화면")
    cap.step("결과 화면", results)

    def card_filter() -> None:
        at.cards["TRANSPARENT"].clicked.emit()
        at.table.selectRow(0)
        cap.snap("사이트 점검 - 유형 카드로 거르기", "요약 카드(투명 텍스트)를 눌러 그 유형만 보는 화면")
        at.cards["TRANSPARENT"].clicked.emit()
    cap.step("카드 필터", card_filter)

    def inner_tabs() -> None:
        at.filter_tech.setCurrentIndex(max(0, at.filter_tech.findData("ETC")))
        at.table.selectRow(0)
        cap.snap("사이트 점검 - 추가 유형만 보기", "유형 거르기에서 '추가 유형'을 고른 화면 (result_extra.json 항목)")
        at.filter_tech.setCurrentIndex(0)
        at.show_list("pages")
        cap.snap("사이트 점검 - 점검한 페이지 탭", "방문한 페이지 목록 (깊이·검출 수·비고)")
        at.show_list("history")
        cap.snap("사이트 점검 - 점검 이력 탭", "지난 점검 목록 (두 번 누르면 다시 불러옴)")
        at.show_list("results")
    cap.step("안쪽 탭", inner_tabs)

    def menus() -> None:
        at.table.selectRow(0)
        rect = at.table.visualRect(at.proxy.index(0, 3))
        cap.trigger(lambda: at.table.customContextMenuRequested.emit(rect.center()), "메뉴 - 검출 항목 오른쪽 클릭",
                    "검출 목록에서 오른쪽 단추를 누른 경우", popup=True)

        def memo_after(dlg: Any) -> None:
            dlg.setTextValue(EXAMPLE_MEMO)
            cap.pump(0.2)
            cap.save(dlg.grab(), "대화상자 - 메모 (입력 후)", "메모를 입력한 상태")
            dlg.accept()
        cap.trigger(at.detail_buttons[6].click, "대화상자 - 메모", "[메모] 단추 (QInputDialog)", after=memo_after)
        cap.snap("사이트 점검 - 메모가 있는 상세", "메모를 남긴 항목의 상세 화면")
        at.mode.showPopup()
        cap.pump(0.6)
        from PySide6.QtWidgets import QApplication as _A
        if _A.activePopupWidget() is not None:
            cap.save(cap.over_window(_A.activePopupWidget()), "메뉴 - 점검 모드 선택", "균형·빠름·정밀 모드 목록")
        at.mode.hidePopup()
        at.filter_tech.showPopup()
        cap.pump(0.6)
        if _A.activePopupWidget() is not None:
            cap.save(cap.over_window(_A.activePopupWidget()), "메뉴 - 유형 거르기", "결과 목록 위의 유형 선택 목록")
        at.filter_tech.hidePopup()
        cap.pump(0.3)
    cap.step("메뉴·메모", menus)

    def evidence() -> None:
        rows = rows_of("TRANSPARENT") or rows_of("")
        if not rows:
            return
        at.table.selectRow(rows[0])
        n = len(cap.opened)
        at.detail_buttons[2].click()
        if cap.wait(lambda: len(cap.opened) > n, 120, "근거 화면"):
            p = Path(cap.opened[-1])
            if p.suffix.lower() == ".png" and p.exists():
                cap.save_file(p, "결과물 - 근거 화면", "[근거 화면] 단추: 숨김을 풀고 빨간 테두리로 강조해 저장한 그림")
    cap.step("근거 화면", evidence)

    def report() -> None:
        n = len(cap.opened)
        at._report_html()
        if len(cap.opened) > n:
            reports.append((Path(cap.opened[-1]), "결과물 - 사이트 점검 보고서 (HTML)", "[보고서] 단추로 만든 보고서 (전체 길이)"))
    cap.step("보고서", report)

    def sidebar() -> None:
        cap.trigger(win.sidebar.info_btn.click, "대화상자 - 정보", "왼쪽 아래 [정보]")
        cap.trigger(win.sidebar.folder_btn.click, "메뉴 - 폴더 열기", "왼쪽 아래 [폴더 열기]", popup=True)
    cap.step("사이드바", sidebar)

    def small() -> None:
        win.resize(1180, 720)
        at.table.selectRow(0)
        cap.snap("사이트 점검 - 가장 작은 창 (1180x720)", "창을 최소 크기로 줄였을 때")
        win.resize(args.width, args.height)
        cap.pump(0.4)
    cap.step("작은 창", small)

    def home_again() -> None:
        at.go_home()
        cap.pump(0.35)
        cap.snap("사이트 점검 - 첫 화면으로 돌아가는 중", "[×] 를 누르면 결과 구역이 내려가고 캡슐이 가운데로 돌아감")
        cap.pump(1.2)
        cap.snap("사이트 점검 - 첫 화면 (결과 지운 뒤)", "[×] 로 결과를 지운 첫 화면")
    cap.step("첫 화면으로", home_again)

    # ── 2. 페이지·파일 검사 ────────────────────────────────────────
    cap.section = "2. 페이지·파일 검사"
    print(cap.section, flush=True)
    st = win.scan_tab
    page(1)
    cap.snap("페이지·파일 검사 - 대기")

    def scan() -> None:
        pages = sorted((ROOT / "samples" / "demo_dataset" / "pages").glob("*.html"))
        st.input.setPlainText("\n".join(str(p) for p in pages))
        st.btn_start.click()
        cap.wait(lambda: not win.state.busy, 300, "페이지 검사")
        st.table.setFocus()
        row = 0
        for r in range(st.proxy.rowCount()):     # 상세 화면이 채워지도록 불법광고로 판정한 항목을 고름
            src = st.proxy.mapToSource(st.proxy.index(r, 0))
            if 0 <= src.row() < len(st.model.rows) and st.model.rows[src.row()].is_illegal:
                row = r
                break
        st.table.selectRow(row)
        cap.snap("페이지·파일 검사 - 결과", "예제 데이터셋 HTML 15개를 검사한 결과와 근거")
        cap.trigger(st.btn_export.showMenu, "메뉴 - 결과 저장", "[결과 저장] 단추의 형식 목록", popup=True)
        try:
            from nuriguard.exporters import export_results

            p = export_results(st.results, data / "scan_report.html", "html")
            reports.append((Path(p), "결과물 - 페이지·파일 검사 보고서 (HTML)", "[결과 저장] → HTML 보고서"))
        except Exception:
            cap.errors.append(traceback.format_exc())
    cap.step("페이지 검사", scan)

    # ── 3. 탐지기 관리 ─────────────────────────────────────────────
    cap.section = "3. 탐지기 관리"
    print(cap.section, flush=True)
    dt = win.detectors_tab
    page(2)
    cap.snap("탐지기 관리 - 목록")

    def detectors() -> None:
        dt.table.selectRow(0)
        dt._validate_selected()
        cap.wait(lambda: "검증 중…" not in dt.validation.toPlainText(), 120, "계약 검증")
        cap.snap("탐지기 관리 - 선택·계약 검증", "탐지기를 고르고 [선택 검증]을 누른 화면 (옵션 YAML·검증 결과)")
        cap.trigger(button(dt, "플러그인 추가").showMenu, "메뉴 - 플러그인 추가", popup=True)
        cap.trigger(button(dt, "새 플러그인 만들기").click, "대화상자 - 새 플러그인 이름", "[새 플러그인 만들기] (QInputDialog)")
        cap.trigger(button(dt, "선택 플러그인 제거").click, "대화상자 - 기본 탐지기 제거 안내",
                    "기본 탐지기를 고르고 [선택 플러그인 제거]를 누른 경우")
    cap.step("탐지기", detectors)

    # ── 4. 검증 ──────────────────────────────────────────────────
    cap.section = "4. 검증"
    print(cap.section, flush=True)
    et = win.eval_tab
    bp = et.bench
    page(3)
    cap.snap("검증 - 벤치마크 대기")

    def set_sites(ids: list[str] | None) -> None:
        for r in range(bp.site_table.rowCount()):
            it = bp.site_table.item(r, 0)
            it.setCheckState(Qt.Checked if ids is None or it.data(Qt.UserRole) in ids else Qt.Unchecked)

    def tune() -> None:
        bp.mode.setCurrentIndex(max(0, bp.mode.findData("quick")))
        if args.quick:
            cap.trigger(bp.btn_tune.click, "대화상자 - 추천 설정 찾기 확인", "[추천 설정 찾기]를 누르면 묻는 창")
            return
        set_sites(["gov", "clean"])

        def yes(box: Any) -> None:
            box.button(QMessageBox.Yes).click()
        cap.trigger(bp.btn_tune.click, "대화상자 - 추천 설정 찾기 확인", "[추천 설정 찾기]를 누르면 묻는 창", after=yes)
        cap.pump(1.0)
        cap.snap("검증 - 추천 설정 찾는 중", "설정 값을 바꿔 가며 점검하는 중 (진행 막대·현재 단계)")
        cap.wait(lambda: not win.state.busy, 1200, "추천 설정 찾기")
        bp.tabs.setCurrentIndex(1)
        cap.snap("검증 - 추천 설정 탭", "추천 설정 찾기 결과 (사이트 2곳으로 짧게 실행)")
        bp.tabs.setCurrentIndex(2)
        cap.snap("검증 - 시도한 값 탭")
        if bp.btn_apply.isEnabled():
            cap.trigger(bp.btn_apply.click, "대화상자 - 추천 설정 적용 확인")
        n = len(cap.opened)
        bp._open_report()
        if len(cap.opened) > n:
            reports.append((Path(cap.opened[-1]), "결과물 - 추천 설정 보고서 (HTML)", "[보고서 열기]"))
    cap.step("추천 설정 찾기", tune)

    def bench_all() -> None:
        set_sites(None)
        bp.btn_eval.click()
        cap.pump(1.5)
        cap.snap("검증 - 벤치마크 채점 중")
        cap.wait(lambda: not win.state.busy, 900, "벤치마크")
        bp.tabs.setCurrentIndex(0)
        cap.snap("검증 - 벤치마크 결과 (사이트별)", "벤치마크 사이트 8종을 현재 설정으로 채점한 결과")
        bp.tabs.setCurrentIndex(3)
        cap.snap("검증 - 남은 미탐·오탐 탭")
        bp.tabs.setCurrentIndex(0)
    cap.step("벤치마크", bench_all)

    def dataset() -> None:
        et.sections.setCurrentIndex(1)
        cap.snap("검증 - 페이지 판정 데이터셋 대기")
        et.path.setText(str(ROOT / "samples" / "demo_dataset"))
        et._peek()
        et.btn_run.click()
        cap.wait(lambda: not win.state.busy, 600, "데이터셋 검증")
        for i in range(et.tabs.count()):
            et.tabs.setCurrentIndex(i)
            cap.snap(f"검증 - 데이터셋 결과 ({et.tabs.tabText(i)})", "예제 데이터셋(정답 포함)으로 페이지 판정 성능을 잰 화면" if i == 0 else "")
        et.tabs.setCurrentIndex(0)
        n = len(cap.opened)
        et._open_report()
        if len(cap.opened) > n:
            reports.append((Path(cap.opened[-1]), "결과물 - 데이터셋 검증 보고서 (HTML)", "[보고서 열기]"))
        et.sections.setCurrentIndex(0)
    cap.step("데이터셋", dataset)

    # ── 5. 설정 ──────────────────────────────────────────────────
    cap.section = "5. 설정"
    print(cap.section, flush=True)
    sett = win.settings_tab
    page(4)
    cap.snap("설정 - 첫 화면")

    def settings() -> None:
        button(sett, "진단 및 속도 측정").click()
        cap.wait(lambda: not win.state.busy and sett.diag_text.toPlainText().strip() != "", 600, "진단")
        cap.wait(lambda: not win.state.busy, 600, "진단 끝")
        from PySide6.QtWidgets import QScrollArea

        scroll = sett.findChild(QScrollArea)
        inner = scroll.widget()
        extra = win.height() - scroll.viewport().height()
        win.resize(args.width, inner.sizeHint().height() + extra + 4)
        cap.pump(0.6)
        bar = scroll.verticalScrollBar()
        if bar.maximum() > 0:
            win.resize(args.width, win.height() + bar.maximum() + 4)
        cap.snap("설정 - 전체 (진단 결과 포함)", "설정 화면 전체를 한 장으로 (창을 세로로 늘려 그림)")
        win.resize(args.width, args.height)
        cap.pump(0.4)
        cap.trigger(button(sett, "기본값으로 초기화").click, "대화상자 - 초기화 확인", "[기본값으로 초기화] (예/아니요 질문)")
    cap.step("설정", settings)

    # ── 6. 로그 ──────────────────────────────────────────────────
    cap.section = "6. 로그"
    print(cap.section, flush=True)
    page(5)
    cap.snap("로그", "프로그램 동작 기록 (위 작업들을 실행한 뒤)")
    page(0)

    # ── 7. 결과물 (보고서) ────────────────────────────────────────
    cap.section = "7. 결과물 (프로그램이 만드는 보고서)"
    print(cap.section, flush=True)
    _screenshot_html(reports, cap)

    test_srv.shutdown()
    bench_srv.shutdown()
    win.close()
    meta = {"버전": __version__, "창 크기": f"{args.width}x{args.height}", "배율": str(args.scale),
            "찍은 시각": time.strftime("%Y-%m-%d %H:%M"), "걸린 시간": f"{time.monotonic() - t_start:.0f}초"}
    _write_index(cap, meta)
    print(f"\n{len(cap.items)}장 저장: {out}")
    if cap.errors:
        (out / "errors.txt").write_text("\n\n".join(cap.errors), encoding="utf-8")
        print(f"문제 {len(cap.errors)}건 (errors.txt)")
    shutil.rmtree(data, ignore_errors=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="NuriGuard 의 모든 화면·대화상자·보고서를 PNG 로 저장")
    ap.add_argument("--out", default=str(_default_out()), help="저장할 폴더 (기본: 바탕 화면\\NuriGuard_화면캡처)")
    ap.add_argument("--width", type=int, default=1360, help="창 너비 (기본 1360 = 프로그램 기본 크기)")
    ap.add_argument("--height", type=int, default=880, help="창 높이 (기본 880)")
    ap.add_argument("--scale", type=float, default=1.0, help="화면 배율 (예: 1.5 → 150%%)")
    ap.add_argument("--quick", action="store_true", help="오래 걸리는 '추천 설정 찾기' 실행을 건너뜀")
    ap.add_argument("--platform", default="offscreen", help="Qt 플랫폼 (기본 offscreen: 창을 띄우지 않음)")
    return run(ap.parse_args())


if __name__ == "__main__":
    sys.exit(main())
