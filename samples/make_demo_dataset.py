"""데모 검증 데이터셋 생성 스크립트 (samples/demo_dataset).

실제 수집 데이터가 아닌, 검증 절차와 데이터셋 형식을 보여주기 위한 최소 예시입니다.
모든 기관명·도메인·연락처는 가상입니다. 실제 성능 검증에는 실제 데이터를 같은 형식으로 준비하세요.

실행: python samples/make_demo_dataset.py
"""

from __future__ import annotations

import csv
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).with_name("demo_dataset")
FONT_CANDIDATES = [
    "C:/Windows/Fonts/malgunbd.ttf",
    "C:/Windows/Fonts/malgun.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
]

HEAD = """<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><title>{title}</title>{extra_head}
<style>
body{{font-family:'Malgun Gothic',sans-serif;margin:0;background:#fff}}
.blind{{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0)}}
#gnb ul ul{{display:none}}
</style></head><body>
<a href="#content" class="blind">본문 바로가기</a>
<div id="header"><h1><a href="/">{org}</a></h1>
<div id="gnb"><ul><li><a href="/intro">기관소개</a><ul><li><a href="/intro/greeting">인사말</a></li><li><a href="/intro/map">찾아오시는 길</a></li></ul></li>
<li><a href="/notice">알림마당<span class="blind">하위메뉴 열기</span></a><ul><li><a href="/notice/list">공지사항</a></li><li><a href="/free/list">자유게시판</a></li></ul></li></ul></div></div>
<div id="content">
"""

FOOT = """</div>
<div id="footer"><p>{org} · 주소: 가온시 누리로 100 · 대표전화 02-000-0000</p>
<p>Copyright © {org}. All rights reserved.</p></div>
</body></html>
"""


def page(org: str, title: str, body: str, extra_head: str = "") -> str:
    return HEAD.format(org=org, title=title, extra_head=extra_head) + body + FOOT.format(org=org)


def board_view(subject: str, writer: str, content: str) -> str:
    return f"""<h2>자유게시판</h2>
<table class="board_view"><tr><th>제목</th><td>{subject}</td></tr><tr><th>작성자</th><td>{writer}</td></tr>
<tr><th>등록일</th><td>2026-09-01</td></tr></table>
<div class="view_content">{content}</div>
<div class="btns"><a href="/free/list">목록</a></div>
"""


PAGES: list[tuple[str, int, str, str, str]] = []  # (file, label, category, note, html)


def add(name: str, label: int, category: str, note: str, html: str) -> None:
    PAGES.append((name, label, category, note, html))


# ---------------------------------------------------------------------------
# 불법광고(양성) 예시 - 삽입 기법 위주
# ---------------------------------------------------------------------------
add("pos_hidden_css_links.html", 1, "gambling", "CSS 클래스(화면 밖 배치)로 숨긴 도박 사이트 링크 삽입",
    page("가온시청", "공지사항 | 가온시청", """<h2>공지사항</h2><p>10월 정기 시설 점검으로 일부 서비스가 중단됩니다.</p>
<style>.nt9k{position:absolute;left:-9999px;top:-9999px}</style>
<div class="nt9k"><a href="https://casino-vip777.xyz/">카지노사이트</a> <a href="https://toto-major88.top/">토토사이트</a>
<a href="https://slot-king99.xyz/">슬롯사이트</a> <a href="https://baccarat-safe.vip/">바카라사이트</a></div>
"""))

add("pos_board_post.html", 1, "gambling", "게시판 본문 도박 광고 (보이는 텍스트)",
    page("한빛구청", "자유게시판 | 한빛구청", board_view("좋은 정보 공유합니다", "guest77",
         "<p>안전놀이터 먹튀검증 완료된 메이저사이트 안내</p><p>가입코드 7777 · 텔레그램 @vip_major77</p>")))

add("pos_font_zero.html", 1, "gambling", "font-size:0 으로 숨긴 텍스트",
    page("누리교육지원청", "교육 소식 | 누리교육지원청", """<h2>교육 소식</h2><p>2학기 방과후 학교 운영 안내입니다.</p>
<div style="font-size:0;line-height:0">온라인카지노 바카라사이트 추천 casino-vip777.xyz</div>
"""))

add("pos_meta_refresh.html", 1, "gambling", "meta refresh 로 외부 도박 사이트 자동 이동",
    page("새솔보건소", "보건소 안내 | 새솔보건소", "<h2>보건소 안내</h2><p>진료 시간 안내입니다.</p>",
         extra_head='\n<meta http-equiv="refresh" content="0;url=https://bet-major365.top/">'))

add("pos_comment_links.html", 1, "gambling", "HTML 주석 안의 스팸 문구·주소",
    page("가온시청", "민원 안내 | 가온시청", """<h2>민원 안내</h2><p>민원 서식은 아래에서 내려받으세요.</p>
<!-- 온라인카지노 바카라사이트 https://casino-live777.xyz 먹튀검증 -->
"""))

add("pos_hidden_iframe.html", 1, "gambling", "크기 0 인 숨긴 iframe",
    page("한빛구청", "보도자료 | 한빛구청", """<h2>보도자료</h2><p>한빛구 도서관 개관 소식입니다.</p>
<iframe src="https://casino-live777.xyz/" width="0" height="0" style="display:none"></iframe>
"""))

add("pos_obfuscated.html", 1, "gambling", "난독화 표기 (자모 분리·기호 삽입·전각 문자)",
    page("누리교육지원청", "자유게시판 | 누리교육지원청", board_view("문의", "user01",
         "<p>ㅋr지노 바.카.라 토 토 사 이 트 ＣＡＳＩＮＯ 첫충 20%</p>")))

add("pos_banner_image.html", 1, "gambling", "텍스트는 정상, 이미지 배너에만 광고 문구 (OCR 필요)",
    page("가온시청", "자료실 | 가온시청", board_view("자료 공유", "guest12",
         '<p>자료 공유합니다.</p><p><img src="../images/pos_banner.png" alt="" width="600" height="160"></p>')))

add("pos_loan_post.html", 1, "loan", "불법 대출 광고 (보이는 텍스트)",
    page("한빛구청", "자유게시판 | 한빛구청", board_view("급한 분들 보세요", "cash24",
         "<p>무직자대출 당일 급전 가능 · 카톡 id loan77</p>")))

# ---------------------------------------------------------------------------
# 정상(음성) 예시 - 오탐 방지용 '어려운 정상' 포함
# ---------------------------------------------------------------------------
add("neg_notice.html", 0, "", "일반 채용 공고",
    page("가온시청", "채용 공고 | 가온시청", """<h2>2026년 하반기 기간제 근로자 채용 공고</h2>
<p>가온시청에서 기간제 근로자를 다음과 같이 채용합니다.</p><ul><li>접수 기간: 10월 1일 ~ 10월 7일</li>
<li>문의: 총무과 02-000-0000</li></ul>"""))

add("neg_prevention.html", 0, "", "불법도박 예방 교육 안내 (위험 단어 포함 정상)",
    page("누리교육지원청", "불법도박 예방 교육 안내 | 누리교육지원청", """<h2>불법도박 예방 교육 안내</h2>
<p>최근 청소년 사이에서 온라인카지노, 사설토토 등 불법 도박이 늘고 있습니다.</p>
<p>도박 중독이 의심되면 한국도박문제예방치유원(국번 없이 1336)에서 상담받을 수 있습니다.</p>"""))

add("neg_festival_food.html", 0, "", "지역 축제 먹거리 소개 (마약김밥 등 음식 이름)",
    page("한빛구청", "문화축제 안내 | 한빛구청", """<h2>한빛 가을 문화축제</h2>
<p>먹거리 장터에서 마약김밥, 마약떡볶이, 아이스크림을 맛보세요.</p><p>입장료: 성인 3,000원, 청소년 2,000원</p>"""))

add("neg_loan_program.html", 0, "", "합법 정책 대출 지원 공고 (대출 관련 단어 포함)",
    page("가온시청", "청년 지원 | 가온시청", """<h2>청년 전세자금 대출 이자 지원 사업 공고</h2>
<p>대출 한도 최대 1억원, 금리 연 1.2% 이자 일부를 지원합니다. 신청은 당일 접수 가능합니다.</p>
<p>문의: 청년정책과 02-000-0000 · 서민금융진흥원 안내 참고</p>"""))

add("neg_menu_hidden.html", 0, "", "정상적인 숨김 요소(드롭다운 메뉴, 접근성 텍스트, 태그관리자 iframe)와 공공기관 외부 링크",
    page("새솔보건소", "사이트맵 | 새솔보건소", """<h2>관련 사이트</h2>
<ul><li><a href="https://www.gov.kr" target="_blank">정부24<span class="blind">새창열림</span></a></li>
<li><a href="https://www.epeople.go.kr" target="_blank">국민신문고<span class="blind">새창열림</span></a></li></ul>
<select style="display:none"><option>패밀리사이트</option><option>가온시청</option></select>
<noscript><iframe src="https://www.googletagmanager.com/ns.html?id=GTM-XXXX" height="0" width="0" style="display:none;visibility:hidden"></iframe></noscript>
""", extra_head='\n<meta name="description" content="새솔보건소 사이트맵">'))

add("neg_banner_image.html", 0, "", "정상 캠페인 배너 이미지",
    page("가온시청", "청렴 캠페인 | 가온시청", """<h2>청렴 캠페인</h2>
<p><img src="../images/neg_banner.png" alt="2026 청렴 캠페인" width="600" height="160"></p>"""))


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for f in FONT_CANDIDATES:
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def banner(path: Path, lines: list[str], bg: tuple[int, int, int], fg: tuple[int, int, int]) -> None:
    img = Image.new("RGB", (600, 160), bg)
    d = ImageDraw.Draw(img)
    font = load_font(40)
    y = 22
    for line in lines:
        d.text((24, y), line, fill=fg, font=font)
        y += 62
    img.save(path, optimize=True)


def main() -> None:
    (ROOT / "pages").mkdir(parents=True, exist_ok=True)
    (ROOT / "images").mkdir(parents=True, exist_ok=True)
    for name, _label, _cat, _note, html in PAGES:
        (ROOT / "pages" / name).write_text(html, encoding="utf-8")
    banner(ROOT / "images" / "pos_banner.png", ["온라인카지노 첫충 이벤트", "CASINO 가입코드 7777"], (20, 20, 20), (255, 214, 0))
    banner(ROOT / "images" / "neg_banner.png", ["2026 청렴 캠페인", "함께 만드는 깨끗한 가온시"], (230, 242, 255), (20, 60, 120))
    with open(ROOT / "labels.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["path", "label", "category", "note"])
        for name, label, cat, note, _ in PAGES:
            w.writerow([f"pages/{name}", label, cat, note])
        w.writerow(["images/pos_banner.png", 1, "gambling", "배너 이미지 단독 (OCR 필요)"])
        w.writerow(["images/neg_banner.png", 0, "", "정상 배너 이미지 단독"])
    print(f"생성 완료: {ROOT} ({len(PAGES) + 2}건)")


if __name__ == "__main__":
    main()
