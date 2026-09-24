from nuriguard.core.models import SegmentSource

from .conftest import make_page

HTML = """<html><head><meta charset="utf-8"><title>공지사항</title>
<meta name="keywords" content="가온시,공지">
<meta http-equiv="refresh" content="3;url=https://example-redirect.xyz/">
<style>.blind{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0)}
.sp9x{position:absolute;left:-9999px}
@media (max-width:600px){ .pc{display:none} }</style></head><body>
<div id="content"><p>보이는 본문입니다.</p><img src="/img/banner.png" alt="배너" width="600" height="160"></div>
<div class="pc">PC 전용 안내</div>
<div class="sp9x"><a href="https://casino-vip777.xyz/">숨은링크</a></div>
<div style="font-size:0">글자크기0</div>
<div style="background:#fff"><span style="color:#ffffff">흰글씨</span></div>
<span class="blind">새창열림</span>
<!-- 주석 속 문구 https://comment-link.xyz -->
<noscript><a href="https://ns-link.top">노스크립트</a></noscript>
<iframe src="https://frame.xyz/" width="0" height="0"></iframe>
<a href="javascript:void(0)" onclick="location.href='https://onclick-target.xyz/'">클릭</a>
<script>var s = "스크립트 문자열";</script>
</body></html>"""


def test_hidden_techniques_and_visibility():
    page = make_page(HTML)
    visible = page.text([SegmentSource.VISIBLE])
    hidden = {s.text: s.technique for s in page.iter_segments([SegmentSource.HIDDEN])}
    assert "보이는 본문입니다." in visible
    assert "PC 전용 안내" in visible  # @media 규칙은 숨김으로 보지 않음
    assert hidden.get("숨은링크") == "offscreen"
    assert hidden.get("글자크기0") == "font-size:0"
    assert hidden.get("흰글씨") == "same-color"
    assert "새창열림" in hidden
    assert hidden.get("노스크립트") == "noscript"
    assert "숨은링크" not in visible and "글자크기0" not in visible


def test_links_frames_meta_comments_scripts():
    page = make_page(HTML)
    hrefs = {l.href: l for l in page.links}
    assert hrefs["https://casino-vip777.xyz/"].hidden and hrefs["https://casino-vip777.xyz/"].is_external
    assert "https://comment-link.xyz" in hrefs and hrefs["https://comment-link.xyz"].technique == "html-comment"
    assert "https://onclick-target.xyz/" in hrefs
    assert page.meta_refresh == "https://example-redirect.xyz/"
    assert page.extra["meta_refresh_delay"] == 3
    assert page.frames and page.frames[0].hidden and page.frames[0].is_external
    assert page.images[0].src == "https://www.gaon.go.kr/img/banner.png"
    assert "스크립트 문자열" in page.text([SegmentSource.SCRIPT])
    assert "주석 속 문구" in page.text([SegmentSource.COMMENT])
    assert page.title == "공지사항"
    assert "가온시,공지" in page.text([SegmentSource.META])


def test_broken_and_empty_html_do_not_crash():
    assert make_page("").load_error
    page = make_page("<div><p>닫는 태그 없는 <b>문서")
    assert "닫는 태그 없는" in page.text()
    page = make_page('<?xml version="1.0" encoding="utf-8"?><html><body>XML 선언</body></html>')
    assert "XML 선언" in page.text()
