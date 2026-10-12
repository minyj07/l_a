"""앱 디자인 체계: 색 토큰, 글꼴(Pretendard), 아이콘(Lucide SVG), 전역 스타일시트, 공용 위젯.

화면 코드에서는 색 값을 직접 쓰지 말고 ``C``(색 토큰), ``icon()``, ``set_variant()`` 와
``Card`` / ``GlassPanel`` / ``StatCard`` / ``Pill`` / ``TabButton`` 같은 공용 위젯을 씁니다.

- 글꼴: Pretendard (SIL OFL 1.1, resources/fonts) — 없으면 맑은 고딕
- 아이콘: Lucide (ISC, resources/icons) — SVG 를 원하는 색으로 그려 QIcon 으로 만듦
  (Qt 이미지 플러그인 없이 QtSvg 로 직접 그리므로 설치본에서도 그대로 동작)
- 색·치수는 디자인 시안(NuriGuard App.dc.html)을 따름: 바탕 #DBDFE6, 사이드바 #ECEEF2, 강조 #4A86E8
"""

from __future__ import annotations

import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QEvent, QObject, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from .. import app_paths


class C:
    """색 토큰 (디자인 시안의 값)."""

    BG = "#DBDFE6"            # 앱 바탕 (주 화면)
    SIDEBAR = "#ECEEF2"       # 왼쪽 메뉴 바탕
    SURFACE = "#FFFFFF"       # 카드·입력칸
    SUBTLE = "#F4F6F9"        # 값 상자·보조 영역
    HOVER = "#F3F5F8"         # 단추 위에 올렸을 때
    ROW_HOVER = "#F3F6FB"     # 표 줄 위에 올렸을 때
    ROW_SELECTED = "#EAF1FD"  # 표에서 고른 줄
    BORDER = "#E6E9EF"        # 구역 경계선
    BORDER_SOFT = "#EEF0F4"   # 패널 안쪽 경계선
    BORDER_ROW = "#F1F3F6"    # 표 줄 구분선
    BORDER_STRONG = "#DDE1E8"  # 입력칸·단추 테두리
    BORDER_BTN = "#CFD5DF"    # 강조 단추 테두리
    TEXT = "#1F2A3A"
    TEXT_2 = "#3A4250"
    TEXT_3 = "#6B7380"
    TEXT_4 = "#8A919C"        # 작은 이름표·보조 글
    DISABLED = "#B3BAC5"
    PRIMARY = "#4A86E8"
    PRIMARY_HOVER = "#3D76D6"
    PRIMARY_PRESSED = "#2F64C8"
    PRIMARY_TEXT = "#2F64C8"  # 연한 파랑 바탕 위 글자
    PRIMARY_SOFT = "#E3ECFB"
    NAV_ACTIVE = "#D3DEF3"
    NAV_HOVER = "#E1E5EC"
    SUCCESS = "#0E8F78"
    SUCCESS_SOFT = "#E1F4EF"
    DANGER = "#D9443A"
    DANGER_HOVER = "#C23A31"
    DANGER_TEXT = "#D23F35"
    DANGER_SOFT = "#FCE8E6"
    WARNING = "#C8640F"
    WARNING_SOFT = "#FDEFE1"
    GLASS = "rgba(255, 255, 255, 209)"         # 반투명 흰 패널 (0.82)
    GLASS_CARD = "rgba(255, 255, 255, 199)"    # 요약 카드 (0.78)
    GLASS_BORDER = "rgba(255, 255, 255, 230)"  # 흰 테두리 (0.9)
    GLASS_BTN = "rgba(255, 255, 255, 153)"     # 내보내기 단추 (0.6)
    MONO = "'Cascadia Mono', Consolas, 'D2Coding', monospace"


# 탐지 유형별 색 (글자·점, 연한 배경)
TECH_COLORS: dict[str, tuple[str, str]] = {
    "HOMOGLYPH": ("#7253D9", "#EFEAFD"),
    "JAMO": ("#0E8F78", "#E1F4EF"),
    "TRANSPARENT": ("#C8640F", "#FDEFE1"),
    "OFFSCREEN": ("#D23F35", "#FCE8E6"),
    "ETC": ("#4E5868", "#ECEEF2"),
    "PAGES": (C.PRIMARY, C.PRIMARY_SOFT),
}
TECH_ICONS = {"HOMOGLYPH": "type", "JAMO": "ungroup", "TRANSPARENT": "eye-off", "OFFSCREEN": "square-dashed",
              "ETC": "layers", "PAGES": "files"}
# 처리 상태 색 (글자, 배경)
STATUS_COLORS = {
    "new": (C.PRIMARY_TEXT, C.PRIMARY_SOFT),
    "confirmed": (C.DANGER_TEXT, C.DANGER_SOFT),
    "false_positive": (C.TEXT_3, "#ECEEF2"),
    "resolved": (C.SUCCESS, C.SUCCESS_SOFT),
}

FONT_FAMILY = "Pretendard"
BASE_PT = 10


# ---------------------------------------------------------------------- 글꼴
def load_fonts() -> str:
    """동봉 글꼴 등록 → 사용할 글꼴 이름."""
    global FONT_FAMILY
    family = ""
    folder = app_paths.resources_dir() / "fonts"
    for f in sorted(folder.glob("*.otf")) + sorted(folder.glob("*.ttf")):
        fid = QFontDatabase.addApplicationFont(str(f))
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        if fams and not family:
            family = fams[0]
    if not family:
        family = "Malgun Gothic" if sys.platform.startswith("win") else QApplication.font().family()
    FONT_FAMILY = family
    return family


def font(pt: float = BASE_PT, weight: QFont.Weight = QFont.Normal) -> QFont:
    f = QFont(FONT_FAMILY)
    f.setPointSizeF(pt)
    f.setWeight(weight)
    return f


def px_font(px: int, weight: QFont.Weight = QFont.Normal, letter_spacing: float = 0.0) -> QFont:
    """픽셀 크기 글꼴 (스타일시트로 못 주는 자간 등)."""
    f = QFont(FONT_FAMILY)
    f.setPixelSize(px)
    f.setWeight(weight)
    if letter_spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, letter_spacing)
    return f


def load_translations(app: QApplication) -> None:
    """Qt 기본 대화상자 단추(OK/Yes/No…)를 한국어로."""
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator

    path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    tr = QTranslator(app)
    if tr.load(QLocale("ko_KR"), "qtbase", "_", path):
        app.installTranslator(tr)
        app._nuriguard_translator = tr  # type: ignore[attr-defined]  # 참조 유지


# ---------------------------------------------------------------------- 아이콘
def _svg(name: str, color: str) -> bytes | None:
    path = app_paths.resources_dir() / "icons" / f"{name}.svg"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    return text.replace("currentColor", color).encode("utf-8")


def pixmap(name: str, color: str = C.TEXT_2, size: int = 18, scale: float = 2.0) -> QPixmap:
    px = max(1, int(round(size * scale)))
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    data = _svg(name, color)
    if data:
        r = QSvgRenderer(QByteArray(data))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        r.render(p, QRectF(0, 0, px, px))
        p.end()
    pm.setDevicePixelRatio(scale)
    return pm


def svg_pixmap(name: str, width: int, height: int, scale: float = 2.0) -> QPixmap:
    """색을 바꾸지 않는 SVG(로고 등)를 주어진 크기로."""
    w, h = max(1, int(round(width * scale))), max(1, int(round(height * scale)))
    pm = QPixmap(w, h)
    pm.fill(Qt.transparent)
    data = _svg(name, "currentColor")
    if data:
        r = QSvgRenderer(QByteArray(data))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        r.render(p, QRectF(0, 0, w, h))
        p.end()
    pm.setDevicePixelRatio(scale)
    return pm


def square_pixmap(color: str, size: int = 10, radius: float = 2.0, scale: float = 2.0) -> QPixmap:
    """작은 색 네모 (중지 단추 표시)."""
    px = int(size * scale)
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(0, 0, px, px), radius * scale, radius * scale)
    p.end()
    pm.setDevicePixelRatio(scale)
    return pm


@lru_cache(maxsize=512)
def icon(name: str, color: str = C.TEXT_2, size: int = 18, checked_color: str = "", disabled_color: str = C.DISABLED) -> QIcon:
    """Lucide 아이콘 → QIcon (checked_color: 선택된(On) 상태 색)."""
    ic = QIcon()
    for scale in (1.0, 2.0):
        ic.addPixmap(pixmap(name, color, size, scale), QIcon.Normal, QIcon.Off)
        ic.addPixmap(pixmap(name, disabled_color, size, scale), QIcon.Disabled, QIcon.Off)
        if checked_color:
            ic.addPixmap(pixmap(name, checked_color, size, scale), QIcon.Normal, QIcon.On)
            ic.addPixmap(pixmap(name, checked_color, size, scale), QIcon.Active, QIcon.On)
    return ic


_ASSET_DIR: Path | None = None


def asset_png(name: str, color: str, size: int = 16) -> str:
    """스타일시트 image: url() 용 PNG (임시 폴더에 한 번만 그림) → '/' 경로."""
    global _ASSET_DIR
    if _ASSET_DIR is None:
        _ASSET_DIR = Path(tempfile.gettempdir()) / "nuriguard_ui"
        _ASSET_DIR.mkdir(parents=True, exist_ok=True)
    out = _ASSET_DIR / f"{name}_{color.strip('#')}_{size}.png"
    if not out.exists():
        pm = pixmap(name, color, size, 2.0)
        pm.setDevicePixelRatio(1.0)
        pm.save(str(out), "PNG")
    return out.as_posix()


# ---------------------------------------------------------------------- 스타일시트
def stylesheet() -> str:
    chev = asset_png("chevron-down", C.TEXT_4, 16)
    chev_dis = asset_png("chevron-down", C.DISABLED, 16)
    up = asset_png("chevron-up", C.TEXT_4, 14)
    down = asset_png("chevron-down", C.TEXT_4, 14)
    check = asset_png("check", "#FFFFFF", 14)
    return f"""
QMainWindow {{ background: {C.BG}; }}
QDialog {{ background: #F6F7FA; }}
QWidget {{ color: {C.TEXT}; }}
QWidget#page {{ background: {C.BG}; }}
QLabel {{ background: transparent; }}
QToolTip {{ background: #1F2A3A; color: #FFFFFF; border: none; border-radius: 6px; padding: 6px 8px; }}

/* 사이드바 */
QFrame#sidebar {{ background: {C.SIDEBAR}; border: none; border-right: 1px solid {C.BORDER_STRONG}; }}
QLabel#brandName {{ font-size: 20px; font-weight: 700; color: #1A1F29; }}
QLabel#brandSub {{ font-size: 12px; color: {C.TEXT_3}; }}
QLabel#navSection {{ font-size: 11px; font-weight: 600; color: {C.TEXT_4}; padding: 0 10px; }}
QFrame#navDivider {{ background: #DCE0E7; border: none; max-height: 1px; min-height: 1px; }}
QPushButton#navItem {{
    text-align: left; padding: 0 12px; min-height: 40px; border: none; border-radius: 10px;
    background: transparent; color: {C.TEXT_2}; font-size: 14px; font-weight: 500;
}}
QPushButton#navItem:hover {{ background: {C.NAV_HOVER}; color: {C.TEXT}; }}
QPushButton#navItem:checked {{ background: {C.NAV_ACTIVE}; color: {C.PRIMARY_TEXT}; font-weight: 600; }}
QLabel#sideMeta {{ font-size: 12px; color: {C.TEXT_3}; }}
QLabel#sideVersion {{ font-size: 12px; color: {C.TEXT_4}; }}
QPushButton#sideLink {{
    text-align: left; padding: 0 10px; min-height: 34px; border: none; border-radius: 8px;
    background: transparent; color: {C.TEXT_2}; font-size: 13px;
}}
QPushButton#sideLink:hover {{ background: {C.NAV_HOVER}; color: {C.TEXT}; }}

/* 페이지 머리글 */
QLabel#pageTitle {{ font-size: 22px; font-weight: 700; color: {C.TEXT}; }}
QLabel#pageSubtitle {{ font-size: 13px; color: {C.TEXT_3}; }}
QLabel#sectionTitle {{ font-size: 15px; font-weight: 700; color: {C.TEXT}; }}
QLabel#fieldLabel {{ font-size: 13px; font-weight: 600; color: {C.TEXT_2}; }}
QLabel#sectionLabel {{ font-size: 12px; font-weight: 600; color: {C.TEXT_4}; }}
QLabel#hint {{ font-size: 12px; color: {C.TEXT_3}; }}
QLabel#statusText {{ font-size: 13px; color: {C.TEXT_2}; }}

/* 카드·패널 */
QFrame#card {{ background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 14px; }}
QFrame#glass {{ background: {C.GLASS}; border: 1px solid {C.GLASS_BORDER}; border-radius: 18px; }}
QLabel#statValue {{ font-size: 28px; font-weight: 700; }}
QLabel#statLabel {{ font-size: 13px; font-weight: 600; color: #2A3240; }}
QLabel#statCode {{ color: {C.TEXT_4}; }}
QLabel#metric {{
    background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 12px; padding: 10px; color: {C.TEXT_2};
}}

/* 버튼 */
QPushButton {{
    background: {C.SURFACE}; color: {C.TEXT_2}; border: 1px solid {C.BORDER_STRONG}; border-radius: 9px;
    padding: 0 14px; min-height: 34px; font-size: 13px; font-weight: 500;
}}
QPushButton:hover {{ background: {C.HOVER}; }}
QPushButton:pressed {{ background: #E9ECF1; }}
QPushButton:disabled {{ color: {C.DISABLED}; background: #F7F8FA; border-color: {C.BORDER}; }}
QPushButton::menu-indicator {{ image: url("{chev}"); subcontrol-position: right center; subcontrol-origin: padding; right: 8px; width: 14px; }}
QPushButton[hasMenu="true"] {{ padding-right: 28px; }}
QPushButton[variant="primary"] {{ background: {C.PRIMARY}; color: #FFFFFF; border: 1px solid {C.PRIMARY}; font-weight: 600; }}
QPushButton[variant="primary"]:hover {{ background: {C.PRIMARY_HOVER}; border-color: {C.PRIMARY_HOVER}; }}
QPushButton[variant="primary"]:pressed {{ background: {C.PRIMARY_PRESSED}; }}
QPushButton[variant="primary"]:disabled {{ background: #A9C4F2; border-color: #A9C4F2; color: #FFFFFF; }}
QPushButton[variant="ghost"] {{ background: transparent; border: 1px solid transparent; color: {C.TEXT_2}; }}
QPushButton[variant="ghost"]:hover {{ background: {C.HOVER}; color: {C.TEXT}; }}
QPushButton[variant="glass"] {{
    background: {C.GLASS_BTN}; border: 1px solid transparent; border-radius: 10px; color: #2A3240; min-height: 36px;
}}
QPushButton[variant="glass"]:hover {{ background: #FFFFFF; }}
QPushButton[variant="outline"] {{ border: 1px solid {C.BORDER_BTN}; border-radius: 10px; font-weight: 600; min-height: 38px; padding: 0 16px; }}
QPushButton[variant="danger"] {{ background: {C.DANGER}; color: #FFFFFF; border: 1px solid {C.DANGER}; font-weight: 600; }}
QPushButton[variant="danger"]:hover {{ background: {C.DANGER_HOVER}; border-color: {C.DANGER_HOVER}; }}
QPushButton[variant="danger"]:disabled {{ background: #EFC5C1; border-color: #EFC5C1; color: #FFFFFF; }}
QPushButton[variant="success"] {{ background: {C.SUCCESS_SOFT}; color: {C.SUCCESS}; border: 1px solid {C.SUCCESS_SOFT}; font-weight: 600; }}
QPushButton[variant="success"]:hover {{ background: #CDEDE3; border-color: #CDEDE3; }}
QPushButton[variant="success"]:disabled {{ background: #F7F8FA; color: {C.DISABLED}; border: 1px solid {C.BORDER}; }}
QPushButton[size="lg"] {{ min-height: 44px; font-size: 14px; padding: 0 20px; border-radius: 12px; }}
QPushButton[size="md"] {{ min-height: 40px; border-radius: 10px; font-weight: 600; }}
QPushButton#sendBtn {{ background: {C.PRIMARY}; border: none; border-radius: 26px; padding: 0; min-height: 52px; }}
QPushButton#sendBtn:hover {{ background: {C.PRIMARY_HOVER}; }}
QPushButton#sendBtn:disabled {{ background: #A9C4F2; }}
QPushButton#clearBtn {{ background: #E3E6EC; border: none; border-radius: 15px; padding: 0; min-height: 30px; }}
QPushButton#clearBtn:hover {{ background: #D6DAE2; }}
QPushButton#clearBtn:disabled {{ background: #EEF0F4; }}
QPushButton#stopBtn, QPushButton#restartBtn {{ min-height: 44px; border-radius: 12px; font-size: 14px; font-weight: 600; padding: 0 18px; }}
QPushButton#restartBtn {{ background: {C.PRIMARY}; color: #FFFFFF; border: 1px solid {C.PRIMARY}; padding: 0 20px; }}
QPushButton#restartBtn:hover {{ background: {C.PRIMARY_HOVER}; border-color: {C.PRIMARY_HOVER}; }}
QPushButton#iconBtn {{ padding: 0; min-width: 34px; max-width: 34px; }}
QPushButton#detailAct {{ padding: 0 4px; font-size: 12px; }}
QPushButton#segTab {{
    background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0; padding: 0; min-height: 48px;
}}
QPushButton#segTab:checked {{ border-bottom: 2px solid {C.PRIMARY}; }}
QLabel#segTabText {{ font-size: 14px; font-weight: 600; color: {C.TEXT_4}; }}
QLabel#segTabText[active="true"] {{ color: {C.TEXT}; }}

/* 입력 */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {C.SURFACE}; border: 1px solid {C.BORDER_STRONG}; border-radius: 9px;
    selection-background-color: {C.PRIMARY_SOFT}; selection-color: {C.TEXT};
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ min-height: 34px; padding: 0 10px; font-size: 13px; color: #2A3240; }}
QPlainTextEdit, QTextEdit {{ padding: 6px 8px; }}
QLineEdit:hover, QPlainTextEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: {C.BORDER_BTN}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border: 1.5px solid {C.PRIMARY};
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {C.DISABLED}; background: #F7F8FA; }}
QLineEdit#urlInput, QLineEdit#urlInput:hover, QLineEdit#urlInput:focus {{
    background: transparent; border: none; min-height: 44px; font-size: 17px; padding: 0; color: {C.TEXT};
}}
QFrame#searchBox {{ background: {C.SURFACE}; border: 1px solid {C.BORDER_STRONG}; border-radius: 9px; }}
QFrame#searchBox:hover {{ border-color: {C.BORDER_BTN}; }}
QLineEdit#searchInput, QLineEdit#searchInput:hover, QLineEdit#searchInput:focus {{
    background: transparent; border: none; min-height: 30px; padding: 0; font-size: 13px;
}}
QComboBox[size="lg"], QComboBox#modeSelect {{ min-height: 44px; border-radius: 12px; font-size: 14px; padding-left: 14px; }}
QComboBox {{ padding-right: 30px; }}
QComboBox::drop-down {{ border: none; width: 28px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url("{chev}"); width: 16px; height: 16px; }}
QComboBox::down-arrow:disabled {{ image: url("{chev_dis}"); }}
QComboBox QAbstractItemView {{
    background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 8px; padding: 4px; outline: none;
    selection-background-color: {C.PRIMARY_SOFT}; selection-color: {C.TEXT};
}}
QSpinBox, QDoubleSpinBox {{ padding-right: 24px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border; subcontrol-position: top right; width: 22px; border: none; border-top-right-radius: 8px;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; subcontrol-position: bottom right; width: 22px; border: none; border-bottom-right-radius: 8px;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: {C.HOVER}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{up}"); width: 12px; height: 12px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{down}"); width: 12px; height: 12px; }}

QCheckBox {{ spacing: 6px; font-size: 13px; color: #4A5260; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border-radius: 4px; border: 1.5px solid {C.BORDER_BTN}; background: {C.SURFACE}; }}
QCheckBox::indicator:hover {{ border-color: {C.PRIMARY}; }}
QCheckBox::indicator:checked {{ background: {C.PRIMARY}; border-color: {C.PRIMARY}; image: url("{check}"); }}
QCheckBox::indicator:disabled {{ background: #F7F8FA; border-color: {C.BORDER}; }}

/* 묶음(그룹 상자) → 카드 */
QGroupBox {{
    background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 14px;
    margin-top: 12px; padding: 22px 14px 12px 14px; font-size: 14px; font-weight: 700;
}}
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 14px; top: 20px; padding: 0 2px; color: {C.TEXT}; }}
QGroupBox QLabel, QGroupBox QCheckBox, QGroupBox QPushButton, QGroupBox QLineEdit, QGroupBox QComboBox,
QGroupBox QSpinBox, QGroupBox QDoubleSpinBox {{ font-weight: normal; }}

/* 표 */
QTableView, QTableWidget, QListWidget, QTreeView {{
    background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 10px; gridline-color: {C.BORDER};
    selection-background-color: transparent; selection-color: {C.TEXT}; outline: none; font-size: 13px; color: #2A3240;
}}
QTableView::item, QTableWidget::item {{ padding: 0 8px; border: none; }}
QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {C.PRIMARY_SOFT}; color: {C.TEXT}; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{
    background: transparent; color: {C.TEXT_4}; font-size: 12px; font-weight: 600; border: none;
    border-bottom: 1px solid {C.BORDER_SOFT}; padding: 0 8px; min-height: 38px;
}}
QHeaderView::section:hover {{ color: {C.TEXT_2}; }}
QHeaderView::up-arrow, QHeaderView::down-arrow {{ width: 10px; height: 10px; }}
QTableCornerButton::section {{ background: transparent; border: none; }}
QTableView#flatTable, QTableWidget#flatTable {{ background: transparent; border: none; border-radius: 0; }}
QTableWidget QSpinBox, QTableWidget QDoubleSpinBox {{ min-height: 0; margin: 5px 6px; padding: 0 8px; border-radius: 6px; }}
QTableWidget QCheckBox {{ background: transparent; }}
QLabel#emptyMsg {{ font-size: 13px; color: {C.TEXT_4}; }}

/* 탭 (밑줄형) */
QTabWidget::pane {{ border: none; top: -1px; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{
    background: transparent; color: {C.TEXT_4}; border: none; border-bottom: 2px solid transparent;
    padding: 8px 4px 9px 4px; margin-right: 18px; font-size: 13px; font-weight: 600;
}}
QTabBar::tab:hover {{ color: {C.TEXT_2}; }}
QTabBar::tab:selected {{ color: {C.TEXT}; border-bottom: 2px solid {C.PRIMARY}; }}
QTabWidget#segTabs > QTabBar {{ border-bottom: 1px solid {C.BORDER}; }}

/* 상세 보기 */
QTextBrowser {{ background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 10px; padding: 6px; font-size: 13px; }}
QTextBrowser#detail {{ background: transparent; border: none; padding: 0; }}
QPlainTextEdit#log {{ font-family: {C.MONO}; font-size: 12px; background: #0F172A; color: #E2E8F0; border: none; border-radius: 10px; padding: 10px; }}
QWidget#panelTabs {{ border-bottom: 1px solid {C.BORDER}; }}
QWidget#panelFilter, QWidget#detailHead {{ border-bottom: 1px solid {C.BORDER_SOFT}; }}
QWidget#detailFoot {{ border-top: 1px solid {C.BORDER_SOFT}; }}
QLabel#detailUrl {{ font-size: 15px; font-weight: 600; color: {C.TEXT}; }}
QLabel#detailId {{ font-size: 12px; color: {C.TEXT_4}; }}
QLabel#emptyIcon {{ background: {C.PRIMARY_SOFT}; border-radius: 16px; }}
QLabel#emptyTitle {{ font-size: 15px; font-weight: 600; color: {C.TEXT}; }}
QLabel#emptyText {{ font-size: 13px; color: {C.TEXT_3}; }}
QLabel#exportLabel {{ font-size: 12px; color: {C.TEXT_3}; }}
QLabel#capsuleStatus {{ font-size: 13px; color: #4A5260; }}
QFrame#vdivider {{ background: {C.BORDER_STRONG}; border: none; }}
QLabel#heroTitle {{ font-size: 36px; font-weight: 800; color: {C.PRIMARY}; }}
QLabel#heroSub {{ font-size: 26px; font-weight: 500; color: {C.PRIMARY}; }}

/* 진행 막대 */
QProgressBar {{ background: #E3E7EE; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {C.PRIMARY}; border-radius: 3px; }}

/* 스크롤바 */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #CBD2D9; border-radius: 3px; min-height: 32px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: #AEB6BF; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #CBD2D9; border-radius: 3px; min-width: 32px; margin: 2px 0; }}
QScrollBar::handle:horizontal:hover {{ background: #AEB6BF; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 14px; }}
QSplitter::handle:vertical {{ height: 14px; }}

/* 메뉴 */
QMenuBar {{ background: {C.SURFACE}; border-bottom: 1px solid {C.BORDER}; }}
QMenu {{ background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 7px 16px 7px 12px; border-radius: 6px; font-size: 13px; }}
QMenu::item:selected {{ background: {C.PRIMARY_SOFT}; color: {C.TEXT}; }}
QMenu::separator {{ height: 1px; background: {C.BORDER}; margin: 5px 6px; }}
QStatusBar {{ background: {C.SURFACE}; border-top: 1px solid {C.BORDER}; color: {C.TEXT_3}; }}
QMessageBox QLabel {{ font-size: 13px; }}
"""


def palette() -> QPalette:
    p = QPalette()
    p.setColor(QPalette.Window, QColor(C.BG))
    p.setColor(QPalette.WindowText, QColor(C.TEXT))
    p.setColor(QPalette.Base, QColor(C.SURFACE))
    p.setColor(QPalette.AlternateBase, QColor(C.SUBTLE))
    p.setColor(QPalette.Text, QColor(C.TEXT))
    p.setColor(QPalette.PlaceholderText, QColor(C.TEXT_4))
    p.setColor(QPalette.Button, QColor(C.SURFACE))
    p.setColor(QPalette.ButtonText, QColor(C.TEXT))
    p.setColor(QPalette.Highlight, QColor(C.PRIMARY))
    p.setColor(QPalette.HighlightedText, QColor("#FFFFFF"))
    p.setColor(QPalette.Link, QColor(C.PRIMARY))
    p.setColor(QPalette.ToolTipBase, QColor("#1F2A3A"))
    p.setColor(QPalette.ToolTipText, QColor("#FFFFFF"))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(C.DISABLED))
    return p


def apply_theme(app: QApplication) -> None:
    """앱 전체에 글꼴·색·스타일시트 적용 (QApplication 생성 직후 한 번)."""
    app.setStyle("Fusion")
    family = load_fonts()
    f = QFont(family)
    f.setPointSizeF(BASE_PT)
    f.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(f)
    app.setPalette(palette())
    app.setStyleSheet(stylesheet())
    load_translations(app)


def set_variant(button: QPushButton, variant: str, icon_name: str = "", size: str = "") -> QPushButton:
    """버튼 모양: primary / secondary(기본) / ghost / glass / outline / danger / success, size='lg'·'md'."""
    if variant and variant != "secondary":
        button.setProperty("variant", variant)
    if size:
        button.setProperty("size", size)
    if icon_name:
        color = {"primary": "#FFFFFF", "danger": "#FFFFFF", "success": C.SUCCESS}.get(variant, C.TEXT_2)
        dis = "#FFFFFF" if variant in ("primary", "danger") else C.DISABLED
        button.setIcon(icon(icon_name, color, 16, disabled_color=dis))
        button.setIconSize(QSize(16, 16))
    if button.menu() is not None:
        button.setProperty("hasMenu", True)
    button.setCursor(Qt.PointingHandCursor)
    button.style().unpolish(button)
    button.style().polish(button)
    return button


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


# ---------------------------------------------------------------------- 공용 위젯
class Card(QFrame):
    """흰 바탕 둥근 카드."""

    def __init__(self, parent: QWidget | None = None, margins: tuple[int, int, int, int] = (18, 16, 18, 16),
                 spacing: int = 12) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(*margins)
        self.lay.setSpacing(spacing)


class GlassPanel(QFrame):
    """바탕이 비치는 흰 패널 (사이트 점검 화면의 결과 목록·상세)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("glass")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(0)


class Pill(QLabel):
    """둥근 이름표 (유형·상태 표시). radius 를 주면 모서리만 둥근 네모 이름표."""

    def __init__(self, text: str = "", fg: str = C.TEXT_2, bg: str = C.HOVER, radius: int | None = None,
                 height: int = 24) -> None:
        super().__init__(text)
        self.setObjectName("pill")
        self.setFixedHeight(height)  # Qt 는 모서리 반지름이 높이의 절반을 넘으면 둥글게 그리지 않음
        self._radius = radius if radius is not None else height // 2
        self.setAlignment(Qt.AlignCenter)
        self.set_colors(fg, bg)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def set_colors(self, fg: str, bg: str) -> None:
        self.setStyleSheet(f"color: {fg}; background: {bg}; border-radius: {self._radius}px; padding: 0 9px;"
                           " font-size: 12px; font-weight: 600;")

    def sizeHint(self) -> QSize:  # noqa: N802  (스타일시트 padding 은 QLabel 의 크기 계산에 들어가지 않음)
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 20, self.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()


class ElideLabel(QLabel):
    "칸이 좁으면 끝을 줄임표로 줄이는 한 줄 이름표 (text() 는 원래 글을 돌려줌)."

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = text
        self.setToolTip("")
        self._refresh()

    def text(self) -> str:
        return self._full

    def resizeEvent(self, e: Any) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._refresh()

    def _refresh(self) -> None:
        shown = self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(10, self.width() - 2))
        super().setText(shown)
        if shown != self._full:
            self.setToolTip(self._full)


class StatCard(QFrame):
    """유형별 요약 카드 (누르면 해당 유형만 보기). 디자인: 점 + 이름 / 영문 코드 + 큰 숫자."""

    clicked = Signal()

    def __init__(self, key: str, label: str, code: str = "") -> None:
        super().__init__()
        self.setObjectName("statCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.key = key
        self.fg, self.bg = TECH_COLORS.get(key, (C.TEXT_2, C.HOVER))
        self._active = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setStyleSheet(f"background: {self.fg}; border-radius: 4px;")
        top.addWidget(dot)
        name = QLabel(label)
        name.setObjectName("statLabel")
        top.addWidget(name, 1)
        lay.addLayout(top)
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        sub = ElideLabel(code or " ")
        sub.setObjectName("statCode")
        sub.setFont(px_font(11, QFont.Medium, 0.6))
        bottom.addWidget(sub, 1, Qt.AlignBottom)
        self.value = QLabel("0")
        self.value.setObjectName("statValue")
        self.value.setStyleSheet(f"color: {self.fg};")
        bottom.addWidget(self.value, 0, Qt.AlignBottom)
        lay.addLayout(bottom)
        self._apply()

    def _apply(self) -> None:
        border = self.fg if self._active else C.GLASS_BORDER
        hover = self.fg if self._active else C.BORDER_BTN
        self.setStyleSheet(f"QFrame#statCard {{ background: {C.GLASS_CARD}; border: 1px solid {border}; border-radius: 16px; }}"
                           f"QFrame#statCard:hover {{ border-color: {hover}; }}")

    def set_value(self, n: int) -> None:
        self.value.setText(f"{n:,}")

    def set_active(self, on: bool) -> None:
        self._active = on
        self._apply()

    def mouseReleaseEvent(self, e: Any) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class TabButton(QPushButton):
    """밑줄형 탭 단추 (글 + 건수 이름표)."""

    def __init__(self, text: str, count_fg: str = C.PRIMARY_TEXT, count_bg: str = C.PRIMARY_SOFT) -> None:
        super().__init__()
        self.setObjectName("segTab")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.setSpacing(6)
        self.label = QLabel(text)
        self.label.setObjectName("segTabText")
        self.label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay.addWidget(self.label)
        self.count = Pill("", count_fg, count_bg, radius=10, height=20)
        self.count.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.count.setVisible(False)
        lay.addWidget(self.count)
        self.toggled.connect(self._refresh)
        self._refresh(False)

    def set_count(self, n: int | None) -> None:
        self.count.setVisible(n is not None)
        if n is not None:
            self.count.setText(f"{n:,}")
        self.updateGeometry()

    def sizeHint(self) -> QSize:  # noqa: N802  (QPushButton 은 안의 레이아웃 크기를 모름)
        return self.layout().sizeHint()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.layout().minimumSize()

    def _refresh(self, on: bool) -> None:
        self.label.setProperty("active", "true" if on else "false")
        repolish(self.label)


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        t = QLabel(title)
        t.setObjectName("pageTitle")
        lay.addWidget(t)
        if subtitle:
            s = QLabel(subtitle)
            s.setObjectName("pageSubtitle")
            s.setWordWrap(True)
            lay.addWidget(s)


# ---------------------------------------------------------------------- 표 그리기
class RowDelegate(QStyledItemDelegate):
    """표 한 줄의 모양: 줄 구분선, 올린 줄·고른 줄 배경(고른 줄은 왼쪽 파란 막대), 글자 줄임 방향.

    모델이 PILL_ROLE 로 (글자색, 배경색)을 돌려주는 칸은 둥근 이름표로 그림.
    """

    PILL_ROLE = Qt.UserRole + 20

    def __init__(self, parent: Any = None, elide: Qt.TextElideMode | None = None, pill: bool = False) -> None:
        super().__init__(parent)
        self.elide = elide
        self.pill = pill

    def initStyleOption(self, option: QStyleOptionViewItem, index: Any) -> None:  # noqa: N802
        super().initStyleOption(option, index)
        if self.elide is not None:
            option.textElideMode = self.elide

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: Any) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        view = opt.widget
        selected = bool(opt.state & QStyle.State_Selected)
        hovered = getattr(view, "hover_row", -1) == index.row()
        painter.save()
        if selected:
            painter.fillRect(opt.rect, QColor(C.ROW_SELECTED))
        elif hovered:
            painter.fillRect(opt.rect, QColor(C.ROW_HOVER))
        painter.setPen(QColor(C.BORDER_ROW))
        painter.drawLine(opt.rect.bottomLeft(), opt.rect.bottomRight())
        if selected and opt.rect.left() <= 0:
            painter.fillRect(opt.rect.left(), opt.rect.top(), 3, opt.rect.height(), QColor(C.PRIMARY))
        painter.restore()
        opt.state &= ~(QStyle.State_Selected | QStyle.State_MouseOver | QStyle.State_HasFocus)
        colors = index.data(self.PILL_ROLE) if self.pill else None
        text = index.data(Qt.DisplayRole)
        style = view.style() if view else QApplication.style()
        if not colors or not text:
            style.drawControl(QStyle.CE_ItemViewItem, opt, painter, view)
            return
        opt.text = ""
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, view)
        fg, bg = colors
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        f = QFont(opt.font)
        f.setPixelSize(12)
        f.setWeight(QFont.DemiBold)
        painter.setFont(f)
        fm = painter.fontMetrics()
        r = option.rect.adjusted(6, 0, -4, 0)
        avail = max(20, r.width() - 16)
        label = fm.elidedText(str(text), Qt.ElideRight, avail)
        w = min(r.width(), fm.horizontalAdvance(label) + 16)
        h = min(r.height() - 8, fm.height() + 6)
        pill = QRectF(r.left(), r.center().y() - h / 2 + 0.5, w, h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(pill, 7, 7)
        painter.setPen(QColor(fg))
        painter.drawText(pill, Qt.AlignCenter, label)
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index: Any) -> QSize:
        s = super().sizeHint(option, index)
        return QSize(s.width() + (16 if self.pill else 0), max(s.height(), 30))


class PillDelegate(RowDelegate):
    """이름표 열 (유형·상태)."""

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent, pill=True)


class ElideDelegate(RowDelegate):
    """열마다 글자 줄임 방향 지정 (주소·선택자는 끝부분이 중요하므로 앞쪽을 줄임)."""

    def __init__(self, parent: Any = None, mode: Qt.TextElideMode = Qt.ElideLeft) -> None:
        super().__init__(parent, elide=mode)


class _RowHover(QObject):
    """표 위의 마우스 위치를 줄 단위로 기억 (RowDelegate 가 그 줄을 밝게 그림)."""

    def __init__(self, view: Any) -> None:
        super().__init__(view)
        self.view = view
        view.hover_row = -1
        view.setMouseTracking(True)
        view.viewport().installEventFilter(self)

    def eventFilter(self, obj: QObject, ev: QEvent) -> bool:  # noqa: N802
        t = ev.type()
        if t == QEvent.MouseMove:
            row = self.view.indexAt(ev.position().toPoint()).row()
            if row != self.view.hover_row:
                self.view.hover_row = row
                self.view.viewport().update()
        elif t == QEvent.Leave:
            if self.view.hover_row != -1:
                self.view.hover_row = -1
                self.view.viewport().update()
        return False


def style_table(view: Any, row_height: int = 38) -> None:
    """표 공통 모양: 격자 없음, 넉넉한 행 높이, 머리글 왼쪽 정렬, 줄 단위 강조."""
    view.setShowGrid(False)
    view.setAlternatingRowColors(False)
    view.verticalHeader().setVisible(False)
    view.verticalHeader().setDefaultSectionSize(row_height)
    view.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    view.horizontalHeader().setHighlightSections(False)
    if view.objectName() == "flatTable":
        view.setFrameShape(QFrame.NoFrame)
    view.setItemDelegate(RowDelegate(view))
    _RowHover(view)
