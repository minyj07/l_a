"""앱 디자인 체계: 색 토큰, 글꼴(Pretendard), 아이콘(Lucide SVG), 전역 스타일시트, 공용 위젯.

화면 코드에서는 색 값을 직접 쓰지 말고 ``C``(색 토큰), ``icon()``, ``set_variant()`` 와
``Card`` / ``StatCard`` / ``Pill`` 같은 공용 위젯을 씁니다.

- 글꼴: Pretendard (SIL OFL 1.1, resources/fonts) — 없으면 맑은 고딕
- 아이콘: Lucide (ISC, resources/icons) — SVG 를 원하는 색으로 그려 QIcon 으로 만듦
  (Qt 이미지 플러그인 없이 QtSvg 로 직접 그리므로 설치본에서도 그대로 동작)
"""

from __future__ import annotations

import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt, Signal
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
    """색 토큰."""

    BG = "#F4F6F9"            # 앱 바탕
    SURFACE = "#FFFFFF"       # 카드
    SUBTLE = "#F8FAFC"        # 표 머리글·보조 영역
    HOVER = "#F2F4F7"
    BORDER = "#E5E8EB"
    BORDER_STRONG = "#D1D6DB"
    TEXT = "#191F28"
    TEXT_2 = "#4E5968"
    TEXT_3 = "#8B95A1"
    TEXT_4 = "#B0B8C1"
    PRIMARY = "#3182F6"
    PRIMARY_HOVER = "#1B64DA"
    PRIMARY_PRESSED = "#1957C2"
    PRIMARY_SOFT = "#E8F3FF"
    SUCCESS = "#0E9F6E"
    SUCCESS_SOFT = "#E3F8EF"
    DANGER = "#E5484D"
    DANGER_SOFT = "#FFEDEE"
    WARNING = "#DC6803"
    WARNING_SOFT = "#FFF4E5"
    MONO = "'Cascadia Mono', Consolas, 'D2Coding', monospace"


# 탐지 유형별 색 (보고서와 같은 색상 계열) · 연한 배경
TECH_COLORS: dict[str, tuple[str, str]] = {
    "HOMOGLYPH": ("#7A5AF8", "#F1EEFF"),
    "JAMO": ("#0E9384", "#E6F7F4"),
    "TRANSPARENT": ("#DC6803", "#FFF4E5"),
    "OFFSCREEN": ("#D92D20", "#FEEEEC"),
    "ETC": ("#475467", "#EEF1F5"),
    "PAGES": (C.PRIMARY, C.PRIMARY_SOFT),
}
TECH_ICONS = {"HOMOGLYPH": "type", "JAMO": "ungroup", "TRANSPARENT": "eye-off", "OFFSCREEN": "square-dashed",
              "ETC": "layers", "PAGES": "files"}
# 처리 상태 색 (글자, 배경)
STATUS_COLORS = {
    "new": (C.PRIMARY, C.PRIMARY_SOFT),
    "confirmed": (C.DANGER, C.DANGER_SOFT),
    "false_positive": (C.TEXT_3, C.HOVER),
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


@lru_cache(maxsize=512)
def icon(name: str, color: str = C.TEXT_2, size: int = 18, checked_color: str = "", disabled_color: str = C.TEXT_4) -> QIcon:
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
    chev = asset_png("chevron-down", C.TEXT_3, 16)
    chev_dis = asset_png("chevron-down", C.TEXT_4, 16)
    up = asset_png("chevron-up", C.TEXT_3, 14)
    down = asset_png("chevron-down", C.TEXT_3, 14)
    check = asset_png("check", "#FFFFFF", 14)
    return f"""
QMainWindow, QDialog {{ background: {C.BG}; }}
QWidget {{ color: {C.TEXT}; }}
QWidget#page {{ background: {C.BG}; }}
QLabel {{ background: transparent; }}
QToolTip {{ background: #1F2937; color: #FFFFFF; border: none; border-radius: 6px; padding: 6px 8px; }}

/* 사이드바 */
QFrame#sidebar {{ background: {C.SURFACE}; border: none; border-right: 1px solid {C.BORDER}; }}
QLabel#brandName {{ font-size: 17px; font-weight: 700; color: {C.TEXT}; }}
QLabel#brandSub {{ font-size: 12px; color: {C.TEXT_3}; }}
QLabel#navSection {{ font-size: 11px; font-weight: 600; color: {C.TEXT_3}; padding: 0 12px; }}
QPushButton#navItem {{
    text-align: left; padding: 0 12px; min-height: 40px; border: none; border-radius: 10px;
    background: transparent; color: {C.TEXT_2}; font-size: 14px; font-weight: 500;
}}
QPushButton#navItem:hover {{ background: {C.HOVER}; color: {C.TEXT}; }}
QPushButton#navItem:checked {{ background: {C.PRIMARY_SOFT}; color: {C.PRIMARY}; font-weight: 600; }}
QLabel#sideMeta {{ font-size: 12px; color: {C.TEXT_3}; }}
QPushButton#sideLink {{
    text-align: left; padding: 0 10px; min-height: 32px; border: none; border-radius: 8px;
    background: transparent; color: {C.TEXT_2}; font-size: 13px;
}}
QPushButton#sideLink:hover {{ background: {C.HOVER}; color: {C.TEXT}; }}

/* 페이지 머리글 */
QLabel#pageTitle {{ font-size: 22px; font-weight: 700; color: {C.TEXT}; }}
QLabel#pageSubtitle {{ font-size: 13px; color: {C.TEXT_3}; }}
QLabel#sectionTitle {{ font-size: 15px; font-weight: 700; color: {C.TEXT}; }}
QLabel#fieldLabel {{ font-size: 13px; font-weight: 600; color: {C.TEXT_2}; }}
QLabel#hint {{ font-size: 12px; color: {C.TEXT_3}; }}
QLabel#statusText {{ font-size: 13px; color: {C.TEXT_2}; }}

/* 카드 */
QFrame#card, QFrame#statCard {{ background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 14px; }}
QFrame#statCard:hover {{ border-color: {C.BORDER_STRONG}; }}
QFrame#statCard[active="true"] {{ border: 1.5px solid {C.PRIMARY}; }}
QLabel#statValue {{ font-size: 26px; font-weight: 700; }}
QLabel#statLabel {{ font-size: 13px; font-weight: 600; color: {C.TEXT_2}; }}
QLabel#statCode {{ font-size: 11px; color: {C.TEXT_3}; }}
QLabel#metric {{
    background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 12px; padding: 10px; color: {C.TEXT_2};
}}

/* 버튼 */
QPushButton {{
    background: {C.SURFACE}; color: {C.TEXT}; border: 1px solid {C.BORDER_STRONG}; border-radius: 8px;
    padding: 0 14px; min-height: 34px; font-size: 13px; font-weight: 500;
}}
QPushButton:hover {{ background: {C.SUBTLE}; border-color: #B8C0CA; }}
QPushButton:pressed {{ background: {C.HOVER}; }}
QPushButton:disabled {{ color: {C.TEXT_4}; background: {C.SUBTLE}; border-color: {C.BORDER}; }}
QPushButton::menu-indicator {{ image: url("{chev}"); subcontrol-position: right center; subcontrol-origin: padding; right: 8px; width: 14px; }}
QPushButton[hasMenu="true"] {{ padding-right: 28px; }}
QPushButton[variant="primary"] {{ background: {C.PRIMARY}; color: #FFFFFF; border: 1px solid {C.PRIMARY}; font-weight: 600; }}
QPushButton[variant="primary"]:hover {{ background: {C.PRIMARY_HOVER}; border-color: {C.PRIMARY_HOVER}; }}
QPushButton[variant="primary"]:pressed {{ background: {C.PRIMARY_PRESSED}; }}
QPushButton[variant="primary"]:disabled {{ background: #A9C9FA; border-color: #A9C9FA; color: #FFFFFF; }}
QPushButton[variant="ghost"] {{ background: transparent; border: 1px solid transparent; color: {C.TEXT_2}; }}
QPushButton[variant="ghost"]:hover {{ background: {C.HOVER}; color: {C.TEXT}; }}
QPushButton[variant="danger"] {{ background: {C.DANGER_SOFT}; color: {C.DANGER}; border: 1px solid {C.DANGER_SOFT}; font-weight: 600; }}
QPushButton[variant="danger"]:hover {{ background: #FFDCDE; border-color: #FFDCDE; }}
QPushButton[variant="success"] {{ background: {C.SUCCESS_SOFT}; color: {C.SUCCESS}; border: 1px solid {C.SUCCESS_SOFT}; font-weight: 600; }}
QPushButton[variant="success"]:hover {{ background: #CFF2E3; border-color: #CFF2E3; }}
QPushButton[variant="danger"]:disabled, QPushButton[variant="success"]:disabled {{
    background: {C.SUBTLE}; color: {C.TEXT_4}; border: 1px solid {C.BORDER};
}}
QPushButton[size="lg"] {{ min-height: 44px; font-size: 14px; padding: 0 20px; border-radius: 10px; }}

/* 입력 */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {C.SURFACE}; border: 1px solid {C.BORDER_STRONG}; border-radius: 8px;
    selection-background-color: {C.PRIMARY_SOFT}; selection-color: {C.TEXT};
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ min-height: 34px; padding: 0 10px; font-size: 13px; }}
QPlainTextEdit, QTextEdit {{ padding: 6px 8px; }}
QLineEdit:hover, QPlainTextEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: #B8C0CA; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border: 1.5px solid {C.PRIMARY};
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {C.TEXT_4}; background: {C.SUBTLE}; }}
QLineEdit#urlInput {{ min-height: 44px; font-size: 15px; padding: 0 12px; border-radius: 10px; }}
QComboBox[size="lg"] {{ min-height: 44px; border-radius: 10px; }}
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

QCheckBox {{ spacing: 8px; font-size: 13px; color: {C.TEXT_2}; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 5px; border: 1.5px solid {C.BORDER_STRONG}; background: {C.SURFACE}; }}
QCheckBox::indicator:hover {{ border-color: {C.PRIMARY}; }}
QCheckBox::indicator:checked {{ background: {C.PRIMARY}; border-color: {C.PRIMARY}; image: url("{check}"); }}
QCheckBox::indicator:disabled {{ background: {C.SUBTLE}; border-color: {C.BORDER}; }}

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
    selection-background-color: {C.PRIMARY_SOFT}; selection-color: {C.TEXT}; outline: none; font-size: 13px;
}}
QTableView::item, QTableWidget::item {{ padding: 0 8px; border-bottom: 1px solid #EEF1F4; }}
QTableView::item:hover, QTableWidget::item:hover {{ background: {C.SUBTLE}; }}
QTableView::item:selected, QTableWidget::item:selected {{ background: {C.PRIMARY_SOFT}; color: {C.TEXT}; }}
QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {C.PRIMARY_SOFT}; color: {C.TEXT}; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{
    background: {C.SUBTLE}; color: {C.TEXT_3}; font-size: 12px; font-weight: 600; border: none;
    border-bottom: 1px solid {C.BORDER}; padding: 0 8px; min-height: 34px;
}}
QHeaderView::section:hover {{ color: {C.TEXT_2}; }}
QHeaderView::up-arrow, QHeaderView::down-arrow {{ width: 10px; height: 10px; }}
QTableCornerButton::section {{ background: {C.SUBTLE}; border: none; }}
QTableView#flatTable, QTableWidget#flatTable {{ border: none; border-radius: 0; }}
QTableWidget QSpinBox, QTableWidget QDoubleSpinBox {{ min-height: 0; margin: 5px 6px; padding: 0 8px; border-radius: 6px; }}
QTableWidget QCheckBox {{ background: transparent; }}

/* 탭 (밑줄형) */
QTabWidget::pane {{ border: none; top: -1px; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{
    background: transparent; color: {C.TEXT_3}; border: none; border-bottom: 2px solid transparent;
    padding: 8px 4px 9px 4px; margin-right: 18px; font-size: 13px; font-weight: 600;
}}
QTabBar::tab:hover {{ color: {C.TEXT_2}; }}
QTabBar::tab:selected {{ color: {C.PRIMARY}; border-bottom: 2px solid {C.PRIMARY}; }}
QTabWidget#segTabs > QTabBar {{ border-bottom: 1px solid {C.BORDER}; }}

/* 상세 보기 */
QTextBrowser {{ background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 10px; padding: 6px; font-size: 13px; }}
QTextBrowser#detail {{ border: none; padding: 0; }}
QPlainTextEdit#log {{ font-family: {C.MONO}; font-size: 12px; background: #0F172A; color: #E2E8F0; border: none; border-radius: 10px; padding: 10px; }}

/* 진행 막대 */
QProgressBar {{ background: {C.HOVER}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; text-align: center; color: transparent; }}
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
    p.setColor(QPalette.PlaceholderText, QColor(C.TEXT_3))
    p.setColor(QPalette.Button, QColor(C.SURFACE))
    p.setColor(QPalette.ButtonText, QColor(C.TEXT))
    p.setColor(QPalette.Highlight, QColor(C.PRIMARY))
    p.setColor(QPalette.HighlightedText, QColor("#FFFFFF"))
    p.setColor(QPalette.Link, QColor(C.PRIMARY))
    p.setColor(QPalette.ToolTipBase, QColor("#1F2937"))
    p.setColor(QPalette.ToolTipText, QColor("#FFFFFF"))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(C.TEXT_4))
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


def set_variant(button: QPushButton, variant: str, icon_name: str = "", size: str = "") -> QPushButton:
    """버튼 모양: primary / secondary(기본) / ghost / danger / success, size='lg' 큰 버튼."""
    if variant and variant != "secondary":
        button.setProperty("variant", variant)
    if size:
        button.setProperty("size", size)
    if icon_name:
        color = {"primary": "#FFFFFF", "danger": C.DANGER, "success": C.SUCCESS}.get(variant, C.TEXT_2)
        dis = "#FFFFFF" if variant == "primary" else C.TEXT_4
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


class Pill(QLabel):
    """둥근 이름표 (유형·상태 표시)."""

    def __init__(self, text: str = "", fg: str = C.TEXT_2, bg: str = C.HOVER) -> None:
        super().__init__(text)
        self.setObjectName("pill")
        self.setFixedHeight(24)  # Qt 는 모서리 반지름이 높이의 절반을 넘으면 둥글게 그리지 않음 → 높이 24, 반지름 11
        self.setAlignment(Qt.AlignCenter)
        self.set_colors(fg, bg)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def set_colors(self, fg: str, bg: str) -> None:
        self.setStyleSheet(f"color: {fg}; background: {bg}; border-radius: 11px; padding: 0 10px;"
                           " font-size: 12px; font-weight: 600;")


class StatCard(QFrame):
    """요약 숫자 카드 (누르면 해당 유형만 보기)."""

    clicked = Signal()

    def __init__(self, key: str, label: str, code: str = "") -> None:
        super().__init__()
        self.setObjectName("statCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(128)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        fg, bg = TECH_COLORS.get(key, (C.TEXT_2, C.HOVER))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        badge = QLabel()
        badge.setFixedSize(30, 30)
        badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet(f"background: {bg}; border-radius: 9px;")
        badge.setPixmap(pixmap(TECH_ICONS.get(key, "layers"), fg, 16))
        top.addWidget(badge)
        self.value = QLabel("0")
        self.value.setObjectName("statValue")
        self.value.setStyleSheet(f"color: {fg};")
        top.addStretch(1)
        top.addWidget(self.value)
        lay.addLayout(top)
        name = QLabel(label)
        name.setObjectName("statLabel")
        lay.addWidget(name)
        sub = QLabel(code or " ")
        sub.setObjectName("statCode")
        lay.addWidget(sub)
        self.key = key

    def set_value(self, n: int) -> None:
        self.value.setText(f"{n:,}")

    def set_active(self, on: bool) -> None:
        self.setProperty("active", "true" if on else "false")
        repolish(self)

    def mouseReleaseEvent(self, e: Any) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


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


class PillDelegate(QStyledItemDelegate):
    """표의 한 열을 둥근 이름표로 그림. 모델이 PILL_ROLE 로 (글자색, 배경색)을 돌려주면 사용."""

    PILL_ROLE = Qt.UserRole + 20

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: Any) -> None:
        colors = index.data(self.PILL_ROLE)
        text = index.data(Qt.DisplayRole)
        if not colors or not text:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        fg, bg = colors
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        f = QFont(opt.font)
        f.setPixelSize(12)
        f.setWeight(QFont.DemiBold)
        painter.setFont(f)
        fm = painter.fontMetrics()
        r = option.rect.adjusted(8, 0, -6, 0)
        avail = max(20, r.width() - 16)
        label = fm.elidedText(str(text), Qt.ElideRight, avail)
        w = min(r.width(), fm.horizontalAdvance(label) + 16)
        h = min(r.height() - 8, fm.height() + 6)
        pill = QRectF(r.left(), r.center().y() - h / 2 + 0.5, w, h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(pill, h / 2, h / 2)
        painter.setPen(QColor(fg))
        painter.drawText(pill, Qt.AlignCenter, label)
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index: Any) -> QSize:
        s = super().sizeHint(option, index)
        return QSize(s.width() + 16, max(s.height(), 30))



class ElideDelegate(QStyledItemDelegate):
    """열마다 글자 줄임 방향 지정 (주소·선택자는 끝부분이 중요하므로 앞쪽을 줄임)."""

    def __init__(self, parent: Any = None, mode: Qt.TextElideMode = Qt.ElideLeft) -> None:
        super().__init__(parent)
        self.mode = mode

    def initStyleOption(self, option: QStyleOptionViewItem, index: Any) -> None:  # noqa: N802
        super().initStyleOption(option, index)
        option.textElideMode = self.mode


def style_table(view: Any, row_height: int = 38) -> None:
    """표 공통 모양: 격자 없음, 넉넉한 행 높이, 머리글 왼쪽 정렬."""
    view.setShowGrid(False)
    view.setAlternatingRowColors(False)
    view.verticalHeader().setVisible(False)
    view.verticalHeader().setDefaultSectionSize(row_height)
    view.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    view.horizontalHeader().setHighlightSections(False)
    if view.objectName() == "flatTable":
        view.setFrameShape(QFrame.NoFrame)
    view.setMouseTracking(True)
