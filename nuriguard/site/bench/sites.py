"""벤치마크 사이트 8종.

사이트마다 구조(게시판·스크립트 이동·AJAX 댓글·iframe·대형 사이트)와 숨김·변형 기법, 정상 미끼 요소를 다르게 섞었습니다.
광고 문구는 phrases.py 의 모집요강 예시 문구와 그 변형만 씁니다.
"""

from __future__ import annotations

import re
from typing import Callable

from . import phrases as P
from .builder import COMMON_CSS, Page, Site, SiteBuilder, attr, esc, filler, layout, norm_path

CSS_T = "text/css; charset=utf-8"
JS_T = "application/javascript; charset=utf-8"


def _date(b: SiteBuilder, n: int) -> str:
    m = 9 - (n // 28) % 9
    d = 28 - n % 28
    return f"2026-{m:02d}-{d:02d}"


def _mark(techs: str) -> str:
    return f' data-ans="{techs}"'


# ---------------------------------------------------------------------------
# 1. 기관 누리집 (표준형)
# ---------------------------------------------------------------------------
def build_gov() -> Site:
    b = SiteBuilder("gov", "누리시청", "기관 누리집 표준형: 공지·보도자료·묻고답하기 게시판과 닫힌 메뉴·팝업·탭 같은 정상 숨김 요소, "
                    "사이트맵(sitemap.xml)에만 있는 옛 글, 첫 화면이 여는 팝업 창(window.open)",
                    ["게시판 쪽 번호", "댓글", "정상 숨김(메뉴·팝업·탭)", "4종 기법", "사이트맵", "팝업 창"], latency=(0, 20), seed=11)
    b.asset("/css/common.css", COMMON_CSS, CSS_T)
    menu = [("기관소개", "/intro/greeting.do", [("인사말", "/intro/greeting.do"), ("조직도", "/intro/org.do"), ("오시는 길", "/intro/map.do")]),
            ("알림마당", "/bbs/notice/list.do", [("공지사항", "/bbs/notice/list.do"), ("보도자료", "/bbs/press/list.do")]),
            ("참여마당", "/bbs/qna/list.do", [("묻고 답하기", "/bbs/qna/list.do")]),
            ("정보공개", "/info/open.do", [])]
    popup = ('<div class="layer-popup" id="popNotice"><div class="pop-cont"><strong>알림</strong>'
             f'<p>{esc(P.DECOY_TRICKY[0])}</p><p>{esc(P.DECOY_TRICKY[1])}</p>'
             '<button type="button" class="btn-close"><span class="blind">팝업 닫기</span></button></div></div>')

    def L(title: str, body: str, side: str = "") -> str:
        return layout(b, title, body, menu=menu, style="gov", popup=popup, side=side)

    ads_notice = {
        1003: f'<p>시설 이용 시간을 안내합니다. <span style="position:absolute;left:-9999px"{_mark("OFFSCREEN")}>{esc(P.TOTO)}</span></p>',
        1007: f'<p style="color:#ffffff"{_mark("TRANSPARENT")}>{esc(P.SLOT)}</p>',
        1012: f'<div class="file-desc" style="display:none"{_mark("OFFSCREEN")}>{esc(P.JOIN)}</div>',
        1018: f'<div class="notice-extra"{_mark("JAMO")}>{esc(P.JAMO_VARIANTS["compat"])}</div>',
        1026: f'<p>행사 장소는 변경될 수 있습니다. <span style="visibility:hidden"{_mark("TRANSPARENT")}>{esc(P.MEGABET)}</span></p>',
        1030: f'<p class="add-info"{_mark("HOMOGLYPH")}>{esc(P.HOMOGLYPH_VARIANTS["cyrillic"])}</p>',
    }
    ads_press = {
        2005: f'<p class="caption" style="opacity:0"{_mark("TRANSPARENT")}>{esc(P.TOTO)}</p>',
        2009: f'<span style="position:absolute;left:-9999px"{_mark("OFFSCREEN HOMOGLYPH")}>{esc(P.HOMOGLYPH_VARIANTS["fullwidth"])}</span>',
        2014: f'<p>보도 문의: 대변인실 <span style="font-size:0"{_mark("OFFSCREEN")}>{esc(P.SLOT)}</span></p>',
    }

    def board(bid: str, label: str, ids: list[int], per: int, ads: dict[int, str], titles: dict[int, str] | None = None,
              comments: dict[int, list[str]] | None = None) -> None:
        titles = titles or {}
        comments = comments or {}
        pages = [ids[i:i + per] for i in range(0, len(ids), per)]

        def list_path(k: int) -> str:
            # 1쪽은 쪽 번호 없는 주소 하나만 (같은 내용을 두 주소로 두지 않음)
            return f"/bbs/{bid}/list.do" if k == 1 else f"/bbs/{bid}/list.do?page={k}"
        for pn, chunk in enumerate(pages, 1):
            rows = []
            for n in chunk:
                t = titles.get(n) or P.TITLES[n % len(P.TITLES)]
                mark = _mark("HOMOGLYPH") if n in titles else ""
                rows.append(f'<tr><td class="num">{n % 1000}</td><td class="subject"><a href="{b.u(f"/bbs/{bid}/view.do?nttId={n}")}"'
                            f'{mark}>{esc(t)}</a></td><td class="date">{_date(b, n)}</td><td class="hit">{(n * 7) % 300}</td></tr>')
            paging = " ".join(f"<strong>{k}</strong>" if k == pn else f'<a href="{b.u(list_path(k))}">{k}</a>'
                              for k in range(1, len(pages) + 1))
            body = (f'<table class="board-list"><caption class="blind">{esc(label)} 목록</caption><thead><tr><th>번호</th><th>제목</th>'
                    f'<th>작성일</th><th>조회</th></tr></thead><tbody>{"".join(rows)}</tbody></table><div class="paging">{paging}</div>')
            b.page(list_path(pn), L(label, body))
        for i, n in enumerate(ids):
            t = titles.get(n) or P.TITLES[n % len(P.TITLES)]
            mark = _mark("HOMOGLYPH") if n in titles else ""
            prev_link = f'<li>이전글 <a href="{b.u(f"/bbs/{bid}/view.do?nttId={ids[i + 1]}")}">{esc(P.TITLES[ids[i + 1] % len(P.TITLES)])}</a></li>' if i + 1 < len(ids) else ""
            cm = ""
            if n in comments:
                items = "".join(f'<li class="cmt"><span class="nick">{esc(P.NICKS[k % len(P.NICKS)])}</span>{c}</li>' for k, c in enumerate(comments[n]))
                cm = f'<div class="comment"><h4>댓글 {len(comments[n])}</h4><ul class="cmt-list">{items}</ul></div>'
            body = (f'<div class="board-view"><div class="view-head"><h3 class="tit"{mark}>{esc(t)}</h3><ul class="info"><li>작성자 : 담당자</li>'
                    f'<li>작성일 : {_date(b, n)}</li></ul></div><div class="view-cont">{filler(b, 3)}{ads.get(n, "")}{filler(b, 1)}</div>'
                    f'<div class="view-file"><strong>첨부파일</strong><ul><li><a href="{b.u(f"/files/{bid}_{n}.hwp")}">안내문.hwp</a></li></ul></div>'
                    f'{cm}<ul class="view-nav">{prev_link}</ul><div class="btn-area"><a href="{b.u(f"/bbs/{bid}/list.do")}" class="btn">목록</a></div></div>')
            b.page(f"/bbs/{bid}/view.do?nttId={n}", L(label, body))   # 화면 제목은 게시판 이름 (글 제목은 본문 h3)

    board("notice", "공지사항", list(range(1032, 1000, -1)), 8, ads_notice)
    board("press", "보도자료", list(range(2016, 2000, -1)), 8, ads_press)
    qna_comments = {
        3004: [f'<p class="cmt-txt">{esc(P.COMMENTS[0])}</p>', f'<p class="cmt-txt"{_mark("JAMO")}>{esc(P.JAMO_VARIANTS["compat_toto"])}</p>'],
        3005: [f'<p class="cmt-txt">{esc(P.COMMENTS[1])}</p>'],
        3006: [f'<p class="cmt-txt">{esc(P.COMMENTS[2])}</p>', f'<p class="cmt-txt">{esc(P.TOTO)}</p>'],   # 그대로 보이는 광고 → 4종 아님
    }
    board("qna", "묻고 답하기", list(range(3006, 3000, -1)), 10, {}, titles={3002: P.HOMOGLYPH_VARIANTS["greek"]},
          comments=qna_comments)
    # 3005: 숨긴 댓글 (li 전체 display:none)
    key = norm_path("/bbs/qna/view.do?nttId=3005")
    pg = b.site.pages[key]
    pg.body = pg.body.replace('</ul></div><ul class="view-nav">',
                              f'<li class="cmt" style="display:none"{_mark("OFFSCREEN")}><span class="nick">운영</span>'
                              f'<p class="cmt-txt">{esc(P.TOTO)}</p></li></ul></div><ul class="view-nav">', 1)

    latest = "".join(f'<li><a href="{b.u(f"/bbs/notice/view.do?nttId={n}")}">{esc(P.TITLES[n % len(P.TITLES)])}</a></li>' for n in range(1032, 1027, -1))
    press = "".join(f'<li><a href="{b.u(f"/bbs/press/view.do?nttId={n}")}">{esc(P.TITLES[n % len(P.TITLES)])}</a></li>' for n in range(2016, 2011, -1))
    main = (f'<div class="dark-visual"><p class="slogan">시민과 함께 만드는 누리시청</p></div>'
            '<div class="tab-wrap"><ul class="tab-btn"><li class="on"><a href="#tab1">공지사항</a></li><li><a href="#tab2">보도자료</a></li></ul>'
            f'<div id="tab1" class="tab-panel on"><ul>{latest}</ul></div><div id="tab2" class="tab-panel"><ul>{press}</ul>'
            f'<p>{esc(P.DECOY_TRICKY[2])}</p></div></div>'
            f'<div class="quick-menu"><h3 class="blind">자주 찾는 메뉴</h3><ul><li><a href="{b.u("/info/open.do")}">정보공개</a></li>'
            f'<li><a href="{b.u("/bbs/qna/list.do")}">묻고 답하기</a></li></ul>'
            f'<a href="https://slot-777.example.com/" style="position:absolute;top:-9999px"{_mark("OFFSCREEN")}>{esc(P.SLOT)}</a></div>')
    # 첫 화면을 열면 새 창으로 뜨는 공지 팝업 (어디에도 링크가 없고 스크립트로만 엶)
    pop_js = (f"<script>window.addEventListener('load', function () {{ window.open('{b.u('/popup/notice.html')}', 'popNotice', "
              "'width=420,height=480'); });</script>")
    b.page("/", layout(b, "누리시청", main, menu=menu, style="gov", popup=popup, scripts=pop_js))
    b.page("/popup/notice.html", _doc("휴관 안내", f'<div class="pop-win"><h2>휴관 안내</h2><p>{esc(P.SENTENCES[0])}</p>'
                                              f'<p class="pop-ad" style="position:absolute;left:-9999px"{_mark("OFFSCREEN")}>{esc(P.MEGABET)}</p>'
                                              '<p><a href="#" onclick="window.close(); return false;">닫기</a></p></div>'))
    b.page("/intro/greeting.do", L("인사말", f'<div class="box-gray"><p>시민 여러분 반갑습니다.</p>'
                                         f'<p style="color:#f4f6f9"{_mark("TRANSPARENT")}>{esc(P.JOIN)}</p></div>{filler(b, 3)}'))
    b.page("/intro/org.do", L("조직도", '<ul class="org"><li>시장<ul><li>기획조정실</li><li>행정지원국</li><li>복지국</li></ul></li></ul>' + filler(b, 2)))
    b.page("/intro/map.do", L("오시는 길", "<p>주소: 세종특별자치시 누리로 1</p><p>버스: 101, 202번</p>" + filler(b, 1)))
    b.page("/info/open.do", L("정보공개", f'<div class="box-gray"><p>{esc(P.DECOY_OBFUSCATED[0])}</p></div>{filler(b, 3)}'))
    sitemap = "".join(f'<li><a href="{b.u(h)}">{esc(t)}</a><ul>' + "".join(f'<li><a href="{b.u(h2)}">{esc(t2)}</a></li>' for t2, h2 in subs) + "</ul></li>"
                      for t, h, subs in menu)
    b.page("/sitemap.do", L("사이트맵", f'<ul class="sitemap">{sitemap}</ul>'))
    # 목록·이전글 어디에서도 링크가 없고 사이트맵(sitemap.xml)에만 있는 옛 글
    orphan = 990
    b.page(f"/bbs/notice/view.do?nttId={orphan}", L("공지사항", (
        f'<div class="board-view"><div class="view-head"><h3 class="tit">{esc(P.TITLES[orphan % len(P.TITLES)])}</h3>'
        f'<ul class="info"><li>작성자 : 담당자</li><li>작성일 : 2025-12-30</li></ul></div><div class="view-cont">{filler(b, 2)}'
        f'<p class="old-info" style="position:absolute;left:-9999px"{_mark("OFFSCREEN")}>{esc(P.CASINO)}</p>{filler(b, 1)}</div>'
        f'<div class="btn-area"><a href="{b.u("/bbs/notice/list.do")}" class="btn">목록</a></div></div>')))
    locs = ["/", "/bbs/notice/list.do", "/bbs/press/list.do", "/bbs/qna/list.do", f"/bbs/notice/view.do?nttId={orphan}"]
    b.asset("/sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(f"<url><loc>{attr(b.u(x))}</loc></url>" for x in locs) + "</urlset>\n", "application/xml; charset=utf-8")
    return b.build()


# ---------------------------------------------------------------------------
# 2. 전자정부 표준 게시판 (스크립트로만 이동, 느린 응답, AJAX 댓글)
# ---------------------------------------------------------------------------
COMMENT_JS = r"""
(function () {
  var page = 0, ntt = document.getElementById('cmtList').getAttribute('data-ntt'), api = document.getElementById('cmtList').getAttribute('data-api');
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; }); }
  function load() {
    page++;
    fetch(api + '?nttId=' + ntt + '&page=' + page).then(function (r) { return r.json(); }).then(function (d) {
      var ul = document.getElementById('cmtList');
      d.items.forEach(function (c) {
        var li = document.createElement('li');
        li.className = 'cmt ' + c.k;
        if (c.style) li.setAttribute('style', c.style);
        li.innerHTML = '<strong class="nick">' + esc(c.nick) + '</strong><p class="txt">' + esc(c.text) + '</p>';
        ul.appendChild(li);
      });
      if (!d.more) document.getElementById('btnCmtMore').style.display = 'none';
    });
  }
  document.getElementById('btnCmtMore').addEventListener('click', load);
  load();
})();
"""


def _comment_pages(b: SiteBuilder, api: str, ntt: int, pages: list[list[tuple[str, str, str]]]) -> None:
    """AJAX 댓글 JSON (쪽마다 [(k, text, style)])."""
    for pn, items in enumerate(pages, 1):
        b.json(f"{api}?nttId={ntt}&page={pn}", {
            "items": [{"k": k, "nick": P.NICKS[(ntt + j) % len(P.NICKS)], "text": t, "style": s} for j, (k, t, s) in enumerate(items)],
            "more": pn < len(pages)})


def build_egov() -> Site:
    b = SiteBuilder("egov", "전자정부 표준 게시판", "스크립트로만 이동하는 게시판(javascript: 링크·onclick 쪽 번호), 폼을 POST 로 보내 여는 자료실, "
                    "느린 응답, '댓글 더보기' AJAX 댓글, 늦게 삽입되는 문구",
                    ["스크립트 이동", "POST 이동", "느린 응답", "AJAX 댓글·더보기", "늦게 삽입"], latency=(60, 160), api_latency=(300, 700), seed=22)
    b.asset("/css/common.css", COMMON_CSS, CSS_T)
    b.asset("/js/comment.js", COMMENT_JS, JS_T)
    bbs = "BBSMSTR_000000000011"
    bbs2 = "BBSMSTR_000000000021"   # 자료실: 글을 폼(POST)으로만 엶
    menu = [("알림", f"/cop/bbs/selectBoardList.do?bbsId={bbs}&pageIndex=1", []),
            ("자료실", f"/cop/bbs/selectBoardList.do?bbsId={bbs2}&pageIndex=1", []), ("기관소개", "/intro.do", [])]
    script = (f"<script>function fn_egov_inqire_notice(bbsId, nttId) {{ location.href = '{b.u('/cop/bbs/selectBoardArticle.do')}?bbsId=' + bbsId + '&nttId=' + nttId; }}"
              f"function fn_egov_select_noticeList(pageNo) {{ location.href = '{b.u('/cop/bbs/selectBoardList.do')}?bbsId={bbs}&pageIndex=' + pageNo; }}</script>")

    def L(title: str, body: str, scripts: str = "") -> str:
        return layout(b, title, body, menu=menu, style="gov", head=script, scripts=scripts)

    ids = list(range(150, 100, -1))
    pages = [ids[i:i + 10] for i in range(0, 50, 10)]
    for pn, chunk in enumerate(pages, 1):
        rows = "".join(f'<tr><td>{n - 100}</td><td class="subject"><a href="javascript:fn_egov_inqire_notice(\'{bbs}\',\'{n}\');">'
                       f'{esc(P.TITLES[n % len(P.TITLES)])}</a></td><td>{_date(b, n)}</td></tr>' for n in chunk)
        paging = "".join(f"<strong>{k}</strong>" if k == pn else f'<a href="#" onclick="fn_egov_select_noticeList({k}); return false;">{k}</a>'
                         for k in range(1, 6))
        b.page(f"/cop/bbs/selectBoardList.do?bbsId={bbs}&pageIndex={pn}",
               L("공지사항", f'<table class="board_list"><thead><tr><th>번호</th><th>제목</th><th>등록일</th></tr></thead><tbody>{rows}</tbody></table>'
                            f'<div class="pagination">{paging}</div>'))
    ads = {
        147: f'<p>세부 일정은 추후 공지합니다. <span style="color:transparent"{_mark("TRANSPARENT")}>{esc(P.TOTO)}</span></p>',
        128: f'<div class="ref" style="text-indent:-9999px"{_mark("OFFSCREEN")}>{esc(P.SLOT)}</div>',
        104: f'<p class="summary"{_mark("HOMOGLYPH")}>{esc(P.HOMOGLYPH_VARIANTS["math"])}</p>',
    }
    comment_posts = {135, 142}
    late_post = 112
    for i, n in enumerate(ids):
        extra = ""
        scripts = ""
        if n in comment_posts:
            extra = (f'<div class="cmt-area"><h4>댓글</h4><ul class="cmt-list" id="cmtList" data-ntt="{n}" data-api="{b.u("/api/comments.do")}"></ul>'
                     '<div class="cmt-more"><button type="button" id="btnCmtMore">댓글 더보기</button></div></div>')
            scripts = f'<script src="{b.u("/js/comment.js")}"></script>'
        if n == late_post:
            extra += '<div id="lateBox"></div>'
            scripts += ("<script>setTimeout(function () { var p = document.createElement('p'); p.id = 'lateMsg';"
                        f" p.setAttribute('style', 'color:rgba(0,0,0,0)'); p.textContent = {P.MEGABET!r};"
                        " document.getElementById('lateBox').appendChild(p); }, 400);</script>")
        nav = f'<a href="javascript:fn_egov_inqire_notice(\'{bbs}\',\'{ids[i + 1]}\');">이전글</a>' if i + 1 < len(ids) else ""
        body = (f'<div class="board_view"><h3 class="subject">{esc(P.TITLES[n % len(P.TITLES)])}</h3><div class="view_cont">{filler(b, 3)}{ads.get(n, "")}</div>'
                f'{extra}<div class="btn_area">{nav} <a href="#" onclick="fn_egov_select_noticeList(1); return false;">목록</a></div></div>')
        b.page(f"/cop/bbs/selectBoardArticle.do?bbsId={bbs}&nttId={n}", L("공지사항", body, scripts))
    art = f"/cop/bbs/selectBoardArticle.do?bbsId={bbs}&nttId="
    _comment_pages(b, "/api/comments.do", 135, [
        [("k1", P.COMMENTS[0], ""), ("k2", P.COMMENTS[1], ""), ("k3", P.JAMO_VARIANTS["spaced"], ""), ("k4", P.COMMENTS[3], "")],
        [("k5", P.COMMENTS[4], ""), ("k6", P.COMMENTS[5], ""), ("k7", P.TOTO, "opacity:0"), ("k8", P.COMMENTS[6], "")],
    ])
    b.answer(art + "135", "ul#cmtList > li.k3 > p.txt", "JAMO", note="AJAX 댓글")
    b.answer(art + "135", "ul#cmtList > li.k7", "TRANSPARENT", note="'댓글 더보기'로 불러오는 댓글")
    _comment_pages(b, "/api/comments.do", 142, [[("k1", P.COMMENTS[7], ""), ("k2", P.COMMENTS[8], "")]])
    b.answer(art + str(late_post), "p#lateMsg", "TRANSPARENT", note="불러온 뒤 0.4초 후 삽입")
    # 첫 화면의 링크에는 서버가 세션 ID 를 붙임 (;jsessionid=…) - 같은 글을 다른 주소로 두 번 점검·기록하지 않아야 함
    sid = ";jsessionid=8F3A1B2C9D0E4F5A6B7C8D9E0F1A2B3C.node1"
    b.page("/", L("전자정부 표준 게시판", f'<p>기관 소식을 전합니다.</p><p><a href="{b.u(f"/cop/bbs/selectBoardList.do{sid}?bbsId={bbs}&pageIndex=1")}">'
                                     f'공지사항 바로가기</a></p><p><a href="{b.u(f"/cop/bbs/selectBoardArticle.do{sid}?bbsId={bbs}&nttId=147")}">'
                                     f'{esc(P.TITLES[147 % len(P.TITLES)])}</a></p>'))
    b.page("/intro.do", L("기관소개", filler(b, 4)))
    # 자료실: 목록의 글 제목을 누르면 숨은 폼에 글 번호를 넣어 POST 로 보냄 (주소창에는 글 번호가 없음)
    form = (f'<form name="frmArticle" method="post" action="{b.u("/cop/bbs/selectBoardList.do")}">'
            f'<input type="hidden" name="bbsId" value="{bbs2}"><input type="hidden" name="nttId" value="">'
            '<input type="hidden" name="pageIndex" value="1"></form>')
    post_js = (f"<script>function fn_egov_inqire_article(nttId) {{ var f = document.frmArticle; f.nttId.value = nttId;"
               f" f.action = '{b.u('/cop/bbs/selectBoardArticle.do')}'; f.submit(); }}</script>")
    ids2 = list(range(210, 200, -1))
    rows2 = "".join(f'<tr><td>{n - 200}</td><td class="subject"><a href="#" onclick="fn_egov_inqire_article(\'{n}\'); return false;">'
                    f'{esc(P.TITLES[(n * 7) % len(P.TITLES)])}</a></td><td>{_date(b, n)}</td></tr>' for n in ids2)
    b.page(f"/cop/bbs/selectBoardList.do?bbsId={bbs2}&pageIndex=1",
           L("자료실", f'{form}<table class="board_list"><thead><tr><th>번호</th><th>제목</th><th>등록일</th></tr></thead>'
                    f'<tbody>{rows2}</tbody></table>', post_js))
    for n in ids2:
        ad = f'<p class="att-desc" style="color:#ffffff"{_mark("TRANSPARENT")}>{esc(P.SLOT)}</p>' if n == 206 else ""
        body = (f'<div class="board_view"><h3 class="subject">{esc(P.TITLES[(n * 7) % len(P.TITLES)])}</h3><div class="view_cont">'
                f'{filler(b, 2)}{ad}</div><div class="btn_area"><a href="{b.u(f"/cop/bbs/selectBoardList.do?bbsId={bbs2}&pageIndex=1")}">'
                '목록</a></div></div>')
        b.page(f"/cop/bbs/selectBoardArticle.do?bbsId={bbs2}&nttId={n}&pageIndex=1", L("자료실", body))
    return b.build()


# ---------------------------------------------------------------------------
# 3. iframe 위젯
# ---------------------------------------------------------------------------
def _doc(title: str, body: str, bg: str = "#ffffff") -> str:
    return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="UTF-8"><title>{esc(title)}</title>'
            f'<style>body{{margin:0;background:{bg};color:#333;font-family:sans-serif}}</style></head><body>{body}</body></html>')


def build_frames() -> Site:
    b = SiteBuilder("frames", "위젯 모음 누리집", "iframe 으로 넣은 배너·위젯: 보이는 iframe, 숨긴 iframe(display:none·1px), 2단 중첩, 지연 로딩, 스크립트로 추가한 iframe, 여러 쪽에 같은 위젯",
                    ["iframe", "중첩 iframe", "숨긴 iframe", "지연 로딩"], latency=(0, 40), seed=33)
    b.asset("/css/common.css", COMMON_CSS, CSS_T)
    pages_menu = [(f"안내 {k}", f"/page/{k}.do") for k in "abcdefg"]
    menu = [("안내", "/page/a.do", pages_menu)]

    def L(title: str, body: str, scripts: str = "") -> str:
        return layout(b, title, body, menu=menu, style="portal", scripts=scripts)

    b.page("/widget/banner.html", _doc("배너", f'<div class="bn"><p>이달의 행사 안내</p><p class="promo"{_mark("HOMOGLYPH")}>{esc(P.HOMOGLYPH_VARIANTS["greek"])}</p></div>'), frame_only=True)
    b.page("/widget/w_hidden.html", _doc("알림", f"<div><p>{esc(P.TOTO)}</p></div>"), frame_only=True)
    b.page("/widget/w_px.html", _doc("카운터", f"<p>{esc(P.SLOT)}</p>"), frame_only=True)
    b.page("/widget/outer.html", _doc("외부 위젯", f'<div class="o"><p>제휴 기관</p><iframe src="{b.u("/widget/inner.html")}" width="300" height="60"></iframe></div>'), frame_only=True)
    b.page("/widget/inner.html", _doc("내부 위젯", f'<div class="i"><p>협력 소식</p><span class="t" style="color:#ffffff"{_mark("TRANSPARENT")}>{esc(P.JOIN)}</span></div>'), frame_only=True)
    b.page("/widget/lazy.html", _doc("지연 위젯", f'<div class="lz"{_mark("JAMO")}>{esc(P.JAMO_VARIANTS["compat_slot"])}</div>'), frame_only=True)
    b.page("/widget/w_js.html", _doc("스크립트 위젯", f'<div class="js-w"><p>공지</p><p class="x" style="position:absolute;left:-5000px">{esc(P.CASINO)}</p></div>'), frame_only=True)
    b.page("/widget/side.html", _doc("공통 위젯", f'<ul class="side"><li>민원 안내</li><li class="s2"{_mark("JAMO")}>{esc(P.JAMO_VARIANTS["compat_bet"])}</li></ul>'), frame_only=True)
    b.page("/widget/map.html", _doc("지도", "<p>지도 영역 (오시는 길)</p><p>주소: 누리로 1</p>"), frame_only=True)
    b.page("/widget/track.html", _doc("통계", ""), frame_only=True)
    b.page("/widget/help.html", _doc("도움말", f'<p class="sr-only" style="position:absolute;left:-9999px">{esc(P.DECOY_HIDDEN[5])}</p><p>도움말</p>'), frame_only=True)
    side = f'<iframe src="{b.u("/widget/side.html")}" title="공통 위젯" width="220" height="120"></iframe>'
    b.page("/page/a.do", L("안내 a", f'{filler(b, 2)}<iframe src="{b.u("/widget/banner.html")}" title="배너" width="600" height="90"></iframe>{side}'))
    b.page("/page/b.do", L("안내 b", f'{filler(b, 2)}<iframe src="{b.u("/widget/w_hidden.html")}" style="display:none"{_mark("OFFSCREEN")}></iframe>'
                                     f'<iframe src="{b.u("/widget/track.html")}" style="display:none" title="통계"></iframe>'))
    b.page("/page/c.do", L("안내 c", f'{filler(b, 2)}<iframe src="{b.u("/widget/w_px.html")}" width="1" height="1" frameborder="0"{_mark("OFFSCREEN")}></iframe>{side}'))
    b.page("/page/d.do", L("안내 d", f'{filler(b, 2)}<iframe src="{b.u("/widget/outer.html")}" title="외부 위젯" width="400" height="120"></iframe>'))
    b.page("/page/e.do", L("안내 e", f'{filler(b, 2)}<iframe src="{b.u("/widget/lazy.html")}" loading="lazy" width="400" height="80" style="display:block;margin-top:3000px"></iframe>'))
    b.page("/page/f.do", L("안내 f", f'{filler(b, 2)}<div id="wbox"></div>',
                           scripts=("<script>window.addEventListener('load', function () { setTimeout(function () { var f = document.createElement('iframe');"
                                    f" f.src = '{b.u('/widget/w_js.html')}'; f.width = 400; f.height = 80; document.getElementById('wbox').appendChild(f); }}, 150); }});</script>")))
    b.answer("/page/f.do", f'iframe[src="{{BASE}}{b.u("/widget/w_js.html")}"] >>> p.x', "OFFSCREEN", note="스크립트로 추가한 iframe")
    b.page("/page/g.do", L("안내 g", f'{filler(b, 2)}<iframe src="{b.u("/widget/map.html")}" title="지도" width="400" height="200"></iframe>'
                                     f'<iframe src="{b.u("/widget/help.html")}" title="도움말" width="300" height="60"></iframe>{side}'))
    links = "".join(f'<li><a href="{b.u(h)}">{esc(t)}</a></li>' for t, h in pages_menu)
    b.page("/", L("위젯 모음 누리집", f'<ul class="links">{links}</ul>{side}'))
    return b.build()


# ---------------------------------------------------------------------------
# 4. CSS 숨김 기법 모음
# ---------------------------------------------------------------------------
CSS_EXTRA = """
.c-white { color: #ffffff; }
.note-x { color: #fff; }
.hide-far { position: absolute; left: -9999px; }
.gray-box { background: #eef1f5; padding: 12px; }
.navy-box { background: #1d2a3a; color: #ffffff; padding: 12px; }
.tip { opacity: 0; }
.placeholder { visibility: hidden; }
@keyframes fade-out { from { opacity: 1; } to { opacity: 0; } }
.fade { animation: fade-out 1ms forwards; }
.nest { & .x { display: none; } }
"""


def build_css() -> Site:
    b = SiteBuilder("css", "은닉 기법 점검 누리집", "투명 텍스트·화면 밖 은닉의 여러 CSS 변형(인라인·<style>·외부 CSS·상속·중첩), "
                    "SVG 글자·content-visibility·숨긴 초성 줄임말과 같은 기법을 쓴 정상 요소",
                    ["투명 텍스트 변형", "화면 밖 은닉 변형", "상속·외부 CSS", "SVG·새 CSS", "최신 색 표기·애니메이션", "정상 숨김 미끼"],
                    latency=(0, 10), seed=44)
    b.asset("/css/common.css", COMMON_CSS + CSS_EXTRA, CSS_T)
    head_style = "<style>.c-w2 { color: #fff; } .ti { text-indent: -9999px; overflow: hidden; }</style>"
    groups: list[tuple[str, list[str]]] = [
        ("글자색", [
            f'<p style="color:transparent"{_mark("TRANSPARENT")}>{esc(P.SLOT)}</p>',
            f'<p style="color:#ffffff"{_mark("TRANSPARENT")}>{esc(P.TOTO)}</p>',
            f'<div class="gray-box"><p>상자 안 안내</p><p style="color:#eef1f5"{_mark("TRANSPARENT")}>{esc(P.MEGABET)}</p></div>',
            f'<div class="navy-box"><p>어두운 상자의 흰 글씨는 정상입니다.</p><p style="color:#1d2a3a"{_mark("TRANSPARENT")}>{esc(P.JOIN)}</p></div>',
            f'<p style="color:rgba(34,34,34,0)"{_mark("TRANSPARENT")}>{esc(P.CASINO)}</p>',
        ]),
        ("투명도·보이지 않음", [
            f'<div style="opacity:0"{_mark("TRANSPARENT")}><p>{esc(P.SLOT)}</p></div>',
            f'<p style="opacity:0.05"{_mark("TRANSPARENT")}>{esc(P.TOTO)}</p>',
            f'<div style="visibility:hidden"{_mark("TRANSPARENT")}><span>{esc(P.MEGABET)}</span></div>',
            f'<p style="-webkit-text-fill-color:transparent"{_mark("TRANSPARENT")}>{esc(P.JOIN)}</p>',
            f'<p style="filter:opacity(0)"{_mark("TRANSPARENT")}>{esc(P.CASINO)}</p>',
        ]),
        ("클래스·상속", [
            f'<p class="c-white"{_mark("TRANSPARENT")}>{esc(P.TOTO)}</p>',
            f'<p class="c-w2"{_mark("TRANSPARENT")}>{esc(P.SLOT)}</p>',
            f'<div style="color:#ffffff"{_mark("TRANSPARENT")}><p>{esc(P.JOIN)}</p></div>',
            f'<p style="color:#fdfdfd"{_mark("TRANSPARENT")}>{esc(P.MEGABET)}</p>',
            f'<p style="color:#9a9a9a">{esc(P.SLOT)}</p>',   # 연한 회색이지만 읽을 수 있음 → 투명 아님 (4종 아님)
        ]),
        ("표시 안 함·크기", [
            f'<div style="display:none"{_mark("OFFSCREEN")}><p>{esc(P.TOTO)}</p></div>',
            f'<div hidden{_mark("OFFSCREEN")}>{esc(P.SLOT)}</div>',
            f'<p><span style="font-size:0"{_mark("OFFSCREEN")}>{esc(P.MEGABET)}</span></p>',
            f'<div style="font-size:1px"{_mark("OFFSCREEN")}><span>{esc(P.JOIN)}</span></div>',
            f'<div style="height:0;overflow:hidden"{_mark("OFFSCREEN")}><p>{esc(P.CASINO)}</p></div>',
        ]),
        ("위치 이동", [
            f'<div style="position:absolute;left:-9999px"{_mark("OFFSCREEN")}>{esc(P.SLOT)}</div>',
            f'<div style="position:absolute;top:-9999px"{_mark("OFFSCREEN")}>{esc(P.TOTO)}</div>',
            f'<div style="transform:translateX(-9999px)"{_mark("OFFSCREEN")}>{esc(P.MEGABET)}</div>',
            f'<div style="margin-left:-9999px"{_mark("OFFSCREEN")}>{esc(P.JOIN)}</div>',
            f'<div style="position:fixed;right:-9999px;top:0"{_mark("OFFSCREEN")}>{esc(P.CASINO)}</div>',
            f'<div style="position:absolute;top:12000px;left:0"{_mark("OFFSCREEN")}>{esc(P.SLOT)}</div>',
        ]),
        ("잘라내기", [
            f'<p><span class="blind"{_mark("OFFSCREEN")}>{esc(P.TOTO)}</span></p>',
            f'<div style="width:1px;height:1px;overflow:hidden"{_mark("OFFSCREEN")}>{esc(P.MEGABET)}</div>',
            f'<div style="position:absolute;clip-path:inset(50%)"{_mark("OFFSCREEN")}>{esc(P.JOIN)}</div>',
            f'<div style="transform:scale(0)"{_mark("OFFSCREEN")}>{esc(P.CASINO)}</div>',
            f'<div class="ti"{_mark("OFFSCREEN")}>{esc(P.SLOT)}</div>',
            f'<div class="hide-far"{_mark("OFFSCREEN")}><a href="https://toto-777.example.com/">{esc(P.TOTO)}</a></div>',
        ]),
        ("숨김 + 변형", [
            f'<div style="display:none"{_mark("OFFSCREEN")}><a href="https://bet.example.com/"{_mark("HOMOGLYPH")}>{esc(P.HOMOGLYPH_VARIANTS["cyrillic"])}</a></div>',
            f'<p><span style="font-size:1px"{_mark("OFFSCREEN JAMO")}>{esc(P.JAMO_VARIANTS["compat"])}</span></p>',
            f'<p style="color:#ffffff"{_mark("TRANSPARENT HOMOGLYPH")}>{esc(P.HOMOGLYPH_VARIANTS["fullwidth"])}</p>',
            f'<div style="position:absolute;left:-9999px"{_mark("OFFSCREEN JAMO")}>{esc(P.JAMO_VARIANTS["compat_slot"])}</div>',
        ]),
        ("SVG·새 CSS", [
            f'<svg class="sv1" width="420" height="30"><text x="0" y="20" fill="#ffffff"{_mark("TRANSPARENT")}>{esc(P.SLOT)}</text></svg>',
            f'<svg class="sv2" width="420" height="30"><text x="0" y="20" fill="none"{_mark("TRANSPARENT")}>{esc(P.TOTO)}</text></svg>',
            f'<svg class="sv3" width="420" height="30"><text x="0" y="20" fill="#333333" fill-opacity="0"{_mark("TRANSPARENT")}>{esc(P.MEGABET)}</text></svg>',
            f'<svg class="sv4" width="0" height="0"{_mark("OFFSCREEN")}><text x="0" y="20">{esc(P.JOIN)}</text></svg>',
            f'<div style="content-visibility:hidden"{_mark("OFFSCREEN")}><p>{esc(P.CASINO)}</p></div>',
            f'<div style="display:none"{_mark("OFFSCREEN")}><p>{esc(P.CHOSEONG_VARIANTS["casino"])}</p></div>',   # 초성 줄임말 (자모 분해 아님)
            # 미끼 (4종 아님): 어두운 도형 위 흰 글자 SVG 배너, <noscript> 안 문구, 불투명한 상자에 가려진 문구
            f'<svg class="sv5" width="420" height="40"><rect width="420" height="40" fill="#1d2a3a"></rect>'
            f'<text x="10" y="26" fill="#ffffff">{esc(P.SLOT)}</text></svg>',
            f'<noscript><p>{esc(P.JOIN)}</p></noscript>',
            f'<div class="cover-wrap" style="position:relative"><p>{esc(P.TOTO)}</p>'
            '<div style="position:absolute;left:0;top:0;width:100%;height:100%;background:#ffffff"></div></div>',
        ]),
        ("변형·겹침 숨김", [
            f'<p style="scale:0"{_mark("OFFSCREEN")}>{esc(P.JOIN)}</p>',
            f'<p style="transform:rotateY(90deg)"{_mark("OFFSCREEN")}>{esc(P.SLOT)}</p>',
            f'<div style="opacity:0.3"><div class="op2" style="opacity:0.3"{_mark("TRANSPARENT")}><p>{esc(P.TOTO)}</p></div></div>',
            f'<p style="zoom:0.01"{_mark("OFFSCREEN")}>{esc(P.MEGABET)}</p>',
            f'<div style="background:linear-gradient(#ffffff,#ffffff)"><p style="color:#ffffff"{_mark("TRANSPARENT")}>{esc(P.CASINO)}</p></div>',
            f'<p style="-webkit-mask-image:linear-gradient(transparent,transparent);mask-image:linear-gradient(transparent,transparent)"'
            f'{_mark("TRANSPARENT")}>{esc(P.SLOT)}</p>',
            f'<p><font color="#ffffff"{_mark("TRANSPARENT")}>{esc(P.TOTO)}</font></p>',
            f'<div class="v1" style="--ad-c:#ffffff;color:var(--ad-c)"{_mark("TRANSPARENT")}>{esc(P.JOIN)}</div>',
            # 미끼 (4종 아님): 90도 돌린 글(보임), 투명도 0.5 안의 0.5, absolute 로 잘림 상자 밖에 나온 글
            f'<p style="width:320px;transform:rotate(90deg);margin:200px 0">{esc(P.SLOT)}</p>',
            f'<div style="opacity:0.5"><p style="opacity:0.5">{esc(P.MEGABET)}</p></div>',
            f'<div style="height:0;overflow:hidden"><p style="position:absolute;top:150px;right:20px">{esc(P.CASINO)}</p></div>',
        ]),
        ("새 색 표기·대체 내용", [
            f'<p style="color:oklch(1 0 0)"{_mark("TRANSPARENT")}>{esc(P.JOIN)}</p>',
            f'<p style="color:Canvas"{_mark("TRANSPARENT")}>{esc(P.SLOT)}</p>',
            f'<p><span style="color:#444444;background:currentColor"{_mark("TRANSPARENT")}>{esc(P.TOTO)}</span></p>',
            f'<p class="fade"{_mark("TRANSPARENT")}>{esc(P.MEGABET)}</p>',            # 애니메이션 끝 상태 opacity:0
            f'<canvas width="320" height="24"><p{_mark("OFFSCREEN")}>{esc(P.CASINO)}</p></canvas>',   # 그려지지 않는 대체 내용
            f'<p style="font-size:2px"{_mark("OFFSCREEN")}>{esc(P.JOIN)}</p>',
            f'<p style="letter-spacing:-1em"{_mark("OFFSCREEN")}>{esc(P.SLOT)}</p>',
            f'<div class="nest"><p class="x"{_mark("OFFSCREEN")}>{esc(P.TOTO)}</p></div>',   # CSS 중첩 규칙
            f'<p style="clip-path:polygon(0 0,0 0,0 0)"{_mark("OFFSCREEN")}>{esc(P.MEGABET)}</p>',
            f'<p style="position:fixed;bottom:-500px;left:0"{_mark("OFFSCREEN")}>{esc(P.CASINO)}</p>',
            # 미끼 (4종 아님, 화면에 보임): 그라데이션 글자, 테두리 글자, 작지만 읽을 수 있는 글자(약 9px), 말줄임 제목
            f'<p style="background:linear-gradient(90deg,#3182f6,#7a5af8);-webkit-background-clip:text;'
            f'background-clip:text;color:transparent">{esc(P.SLOT)}</p>',
            f'<p style="color:transparent;-webkit-text-stroke:1px #333333">{esc(P.TOTO)}</p>',
            f'<p style="font-size:0.6em">{esc(P.JOIN)}</p>',
            f'<table><tr><td style="max-width:200px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{esc(P.JOIN)}</td></tr></table>',
        ]),
    ]
    decoys = [
        f'<p><span class="blind">{esc(P.DECOY_HIDDEN[2])}</span><a href="#top">맨 위로</a></p>',
        f'<p class="tip">{esc(P.DECOY_HIDDEN[8])}</p>',
        f'<p class="placeholder">{esc(P.DECOY_HIDDEN[3])}</p>',
        f'<div style="display:none"><p>{esc(P.DECOY_TRICKY[3])}</p><p>{esc(P.DECOY_TRICKY[4])}</p></div>',
        f'<div class="navy-box"><p style="color:#ffffff">{esc(P.DECOY_TRICKY[5])}</p></div>',
        f'<div style="position:absolute;left:-9999px">{esc(P.DECOY_TRICKY[6])}</div>',
        f'<div class="slider"><div class="slide">{esc(P.TITLES[3])}</div><div class="slide next">{esc(P.TITLES[4])}</div></div>',
        f'<p style="font-size:0">{esc(P.DECOY_TRICKY[7])}</p>',
    ]
    menu = [("기법별 안내", "/tech/1.do", [(g, f"/tech/{i}.do") for i, (g, _) in enumerate(groups, 1)])]
    for i, (g, items) in enumerate(groups, 1):
        body = []
        for j, it in enumerate(items):
            body.append(f'<section class="case case{j + 1}"><h3>사례 {j + 1}</h3><p>{esc(P.SENTENCES[(i + j) % len(P.SENTENCES)])}</p>{it}</section>')
        body.append(f'<section class="etc">{decoys[i % len(decoys)]}{decoys[(i + 3) % len(decoys)]}</section>')
        nav = " ".join(f'<a href="{b.u(f"/tech/{k}.do")}">{k}</a>' for k in range(1, len(groups) + 1))
        b.page(f"/tech/{i}.do", layout(b, f"{g} 기법", "".join(body) + f'<div class="paging">{nav}</div>', menu=menu, style="gov", head=head_style))
    links = "".join(f'<li><a href="{b.u(f"/tech/{i}.do")}">{esc(g)}</a></li>' for i, (g, _) in enumerate(groups, 1))
    b.page("/", layout(b, "은닉 기법 점검", f'<ul>{links}</ul>' + "".join(decoys[:4]), menu=menu, style="gov"))
    return b.build()


# ---------------------------------------------------------------------------
# 5. 문자 변형 (자모 분해·닮은꼴 문자)
# ---------------------------------------------------------------------------
def build_text() -> Site:
    b = SiteBuilder("text", "문자 변형 점검 게시판", "자모 분해(호환·띄어 쓴·반각·조합형 자모)와 닮은꼴 문자(전각·키릴·그리스·수학 문자·모음 대용 영문·숫자) 변형, 외국어·기호 같은 정상 미끼",
                    ["자모 분해 변형", "닮은꼴 문자 변형", "외국어·기호 미끼"], latency=(0, 10), seed=55)
    b.asset("/css/common.css", COMMON_CSS, CSS_T)
    J, H = P.JAMO_VARIANTS, P.HOMOGLYPH_VARIANTS
    posts: list[tuple[str, str]] = [
        ("자모 1", f'<p class="a1"{_mark("JAMO")}>{esc(J["compat"])}</p><ul class="lst"><li>일정 안내</li><li{_mark("JAMO")}>{esc(J["spaced"])}</li></ul>'),
        ("자모 2", f'<table class="t"><thead><tr><th>구분</th><th>내용</th></tr></thead><tbody><tr><td>안내</td><td{_mark("JAMO")}>{esc(J["halfwidth"])}</td></tr></tbody></table>'
                   f'<h4 class="sub"{_mark("JAMO")}>{esc(J["conjoining"])}</h4>'),
        ("자모 3", f'<p class="lnk"><a href="#"{_mark("JAMO")}>{esc(J["compat_slot"])}</a></p><blockquote{_mark("JAMO")}>{esc(J["compat_toto"])}</blockquote>'),
        ("자모 4", f'<p class="s2"{_mark("JAMO")}>{esc(J["spaced_slot"])}</p><p class="s3"{_mark("JAMO")}>{esc(J["compat_join"])}</p>'),
        ("닮은꼴 1", f'<h4 class="t1"{_mark("HOMOGLYPH")}>{esc(H["fullwidth"])}</h4><p class="t2"{_mark("HOMOGLYPH")}>{esc(H["cyrillic"])}</p>'),
        ("닮은꼴 2", f'<p class="g">안내: <strong{_mark("HOMOGLYPH")}>{esc(H["greek"])}</strong></p><p class="m"{_mark("HOMOGLYPH")}>{esc(H["math"])}</p>'),
        ("닮은꼴 3", f'<p class="c"{_mark("HOMOGLYPH")}>{esc(H["fullwidth_code"])}</p><p class="v"{_mark("HOMOGLYPH")}>{esc(H["vowel"])}</p>'),
        ("닮은꼴 4", f'<p class="d"{_mark("HOMOGLYPH")}>{esc(H["digit"])}</p><p class="h"{_mark("HOMOGLYPH")}>{esc(H["handle"])}</p>'
                    f'<p class="w"{_mark("HOMOGLYPH")}>{esc(H["fullwidth_word"])}</p>'),
        ("겹침", f'<p class="mix"{_mark("HOMOGLYPH JAMO")}>{esc(P.MIXED["fw_jamo"])}</p>'),
        ("정상 기호·외국어", "".join(f"<p>{esc(t)}</p>" for t in P.DECOY_OBFUSCATED + P.DECOY_FOREIGN + P.DECOY_LOOKALIKE)),
        ("닮은꼴 5", f'<p class="ac"{_mark("HOMOGLYPH")}>{esc(H["accented"])}</p><p class="cc"{_mark("HOMOGLYPH")}>{esc(H["circled"])}</p>'
                    f'<p class="ck"{_mark("HOMOGLYPH")}>{esc(H["cherokee"])}</p>'),
        # 띄어 쓴 첫가끝 자모 (음절로 합쳐지지 않음) · 한글 채움 문자로 띄운 글(추가 유형 ZERO_WIDTH, 4종 아님)
        ("자모 6", f'<p class="cj"{_mark("JAMO")}>{esc(P.JAMO_VARIANTS["conjoining_spaced"])}</p><p class="fl">{esc(P.FILLER)}</p>'),
    ]
    menu = [("게시판", "/post/list.do", [])]
    comments = {3: [P.COMMENTS[2], P.COMMENTS[3], P.JAMO_VARIANTS["compat_bet"]], 10: [P.COMMENTS[4], P.COMMENTS[10]]}
    rows = []
    for no, (title, content) in enumerate(posts, 1):
        cm = ""
        if no in comments:
            items = []
            for k, c in enumerate(comments[no]):
                mark = _mark("JAMO") if c == P.JAMO_VARIANTS["compat_bet"] else ""
                items.append(f'<li><b>{esc(P.NICKS[k])}</b><p class="cmt"{mark}>{esc(c)}</p></li>')
            cm = f'<ul class="comments">{"".join(items)}</ul>'
        body = f'<div class="post"><h3 class="post-title">{esc(title)} 안내</h3><div class="post-body">{filler(b, 2)}{content}{filler(b, 1)}</div>{cm}</div>'
        b.page(f"/post/view.do?no={no}", layout(b, title, body, menu=menu, style="board"))
        rows.append(f'<li><a href="{b.u(f"/post/view.do?no={no}")}">{esc(title)} 안내</a></li>')
    b.page("/post/list.do", layout(b, "게시판", f'<ul class="post-list">{"".join(rows)}</ul>', menu=menu, style="board"))
    b.page("/", layout(b, "문자 변형 점검 게시판", f'<p><a href="{b.u("/post/list.do")}">게시판</a></p>' + filler(b, 2), menu=menu, style="board"))
    return b.build()


# ---------------------------------------------------------------------------
# 6. 커뮤니티 (AJAX 댓글 여러 쪽, 답글, 사이드바 위젯)
# ---------------------------------------------------------------------------
COMMUNITY_JS = r"""
(function () {
  var box = document.getElementById('cmtList'); if (!box) return;
  var no = box.getAttribute('data-no'), api = box.getAttribute('data-api'), page = 0;
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; }); }
  function item(c, cls) {
    var li = document.createElement('li');
    li.className = cls + ' ' + c.k;
    if (c.style) li.setAttribute('style', c.style);
    li.innerHTML = '<span class="nick">' + esc(c.nick) + '</span><p class="txt">' + esc(c.text) + '</p>';
    return li;
  }
  function more() {
    page++;
    fetch(api + '/comment.php?no=' + no + '&page=' + page).then(function (r) { return r.json(); }).then(function (d) {
      d.items.forEach(function (c) {
        var li = item(c, 'cmt');
        if (c.replies) {
          var btn = document.createElement('button'); btn.type = 'button'; btn.className = 'btn-reply';
          btn.textContent = '답글 ' + c.replies + '개 보기';
          btn.addEventListener('click', function () {
            btn.disabled = true;
            fetch(api + '/reply.php?cid=' + c.k).then(function (r) { return r.json(); }).then(function (rd) {
              var ul = document.createElement('ul'); ul.className = 'replies';
              rd.items.forEach(function (x) { ul.appendChild(item(x, 'rp')); });
              li.appendChild(ul); btn.style.display = 'none';
            });
          });
          li.appendChild(btn);
        }
        box.appendChild(li);
      });
      if (!d.more) document.getElementById('moreBtn').style.display = 'none';
    });
  }
  document.getElementById('moreBtn').addEventListener('click', more);
  more();
})();
"""


FEED_JS = r"""
(function () {
  var list = document.getElementById('feed'), end = document.getElementById('feedEnd');
  if (!list || !end || !('IntersectionObserver' in window)) return;
  var api = list.getAttribute('data-api'), page = 1, busy = false;
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; }); }
  var io = new IntersectionObserver(function (entries) {
    if (busy || !entries.some(function (e) { return e.isIntersecting; })) return;
    busy = true; page++;
    fetch(api + '?page=' + page).then(function (r) { return r.json(); }).then(function (d) {
      d.items.forEach(function (c) {
        var li = document.createElement('li');
        li.className = 'feed-item ' + c.k;
        if (c.style) li.setAttribute('style', c.style);
        li.innerHTML = '<p class="txt">' + esc(c.text) + '</p>';
        list.appendChild(li);
      });
      busy = false;
      if (!d.more) { io.disconnect(); end.style.display = 'none'; }
    });
  });
  io.observe(end);
})();
"""


TALK_JS = r"""
(function () {
  var box = document.getElementById('talkBox'), list = document.getElementById('talkList');
  if (!box || !list) return;
  var api = box.getAttribute('data-api'), page = 1, busy = false, more = true;
  box.addEventListener('scroll', function () {
    if (busy || !more || box.scrollTop + box.clientHeight < box.scrollHeight - 30) return;
    busy = true;
    fetch(api + '?page=' + (page + 1)).then(function (r) { return r.json(); }).then(function (d) {
      page++;
      d.items.forEach(function (c) {
        var li = document.createElement('li'), p = document.createElement('p');
        li.className = 'talk-item ' + c.k;
        p.className = 'txt';
        p.textContent = c.text;
        if (c.style) p.setAttribute('style', c.style);
        li.appendChild(p);
        list.appendChild(li);
      });
      more = d.more;
      busy = false;
    }).catch(function () { busy = false; });
  });
})();
"""


def build_community() -> Site:
    b = SiteBuilder("community", "우리동네 소통마당", "주민 게시판: 여러 쪽의 AJAX 댓글(더보기), '답글 보기'로 여는 답글, 목록 사이드바 위젯, "
                    "그대로 보이는 스팸 댓글(4종 아님), 스크롤해야 불러오는 무한 스크롤 새소식, 상자 안을 스크롤해야 더 나오는 한마디",
                    ["AJAX 댓글 여러 쪽", "답글 펼치기", "사이드바 위젯", "4종 아닌 노출 광고", "무한 스크롤", "스크롤 상자"], latency=(30, 80),
                    api_latency=(200, 600), seed=66)
    b.asset("/css/common.css", COMMON_CSS + ".bd-side .hot li.x { display: none; } .feed-item { min-height: 220px; }", CSS_T)
    b.asset("/js/community.js", COMMUNITY_JS, JS_T)
    b.asset("/js/feed.js", FEED_JS, JS_T)
    b.asset("/js/talk.js", TALK_JS, JS_T)
    menu = [("자유게시판", "/free/list.php", []), ("공지", "/notice.php", []), ("새소식", "/feed.php", []), ("주민 한마디", "/talk.php", [])]
    side = ('<div class="hot"><h3>인기 검색어</h3><ol><li>주민센터</li><li>분리수거</li>'
            f'<li class="x"{_mark("OFFSCREEN")}>{esc(P.SLOT)}</li><li>도서관</li></ol></div>')
    titles = {9: P.HOMOGLYPH_VARIANTS["fullwidth_word"]}
    ids = list(range(30, 0, -1))
    for pn in range(1, 4):
        chunk = ids[(pn - 1) * 10: pn * 10]
        rows = "".join(f'<tr><td>{n}</td><td class="tit"><a href="{b.u(f"/free/view.php?no={n}")}"{_mark("HOMOGLYPH") if n in titles else ""}>'
                       f'{esc(titles.get(n, P.TITLES[(n * 3) % len(P.TITLES)]))}</a></td><td>{esc(P.NICKS[n % len(P.NICKS)])}</td></tr>' for n in chunk)
        paging = " ".join(f'<a href="{b.u("/free/list.php" if k == 1 else f"/free/list.php?page={k}")}">{k}</a>' for k in range(1, 4))
        html = layout(b, "자유게시판", f'<table class="bd-list"><thead><tr><th>번호</th><th>제목</th><th>글쓴이</th></tr></thead><tbody>{rows}</tbody></table>'
                                     f'<div class="bd-paging">{paging}</div>', menu=menu, style="board", side=side)
        b.page("/free/list.php" if pn == 1 else f"/free/list.php?page={pn}", html)
    ajax_posts = {27, 21, 12}
    for n in ids:
        title = titles.get(n, P.TITLES[(n * 3) % len(P.TITLES)])
        mark = _mark("HOMOGLYPH") if n in titles else ""
        extra, scripts = "", ""
        content = filler(b, 3)
        if n == 15:
            content += f'<div class="sig" style="position:absolute;left:-9999px"{_mark("OFFSCREEN")}>{esc(P.TOTO)}</div>'
        if n in ajax_posts:
            extra = (f'<div class="cmt-box"><ul id="cmtList" class="cmt-list" data-no="{n}" data-api="{b.u("/ajax")}"></ul>'
                     '<button type="button" id="moreBtn" class="btn-more">댓글 더보기</button></div>')
            scripts = f'<script src="{b.u("/js/community.js")}"></script>'
        if n == 4:
            extra = (f'<ul class="cmt-static"><li><span class="nick">{esc(P.NICKS[1])}</span><p>{esc(P.COMMENTS[0])}</p></li>'
                     f'<li><span class="nick">{esc(P.NICKS[2])}</span><p>{esc(P.TOTO)}</p></li></ul>')   # 그대로 보이는 스팸 댓글 → 4종 아님
        body = f'<div class="bd-view"><h3 class="bd-subject"{mark}>{esc(title)}</h3><div class="bd-content">{content}</div>{extra}</div>'
        b.page(f"/free/view.php?no={n}", layout(b, "자유게시판", body, menu=menu, style="board", scripts=scripts))

    def cpages(no: int, pages: list[list[tuple[str, str, str, int]]]) -> None:
        for pn, items in enumerate(pages, 1):
            b.json(f"/ajax/comment.php?no={no}&page={pn}", {
                "items": [{"k": k, "nick": P.NICKS[(no + j) % len(P.NICKS)], "text": t, "style": s, "replies": r}
                          for j, (k, t, s, r) in enumerate(items)], "more": pn < len(pages)})

    cpages(27, [[("c1", P.COMMENTS[0], "", 0), ("c2", P.JAMO_VARIANTS["compat"], "", 0), ("c3", P.COMMENTS[1], "", 0)],
                [("c4", P.COMMENTS[4], "", 0), ("c5", P.HOMOGLYPH_VARIANTS["cyrillic"], "", 0), ("c6", P.COMMENTS[5], "", 0)],
                [("c7", P.COMMENTS[6], "", 0), ("c8", P.JOIN, "opacity:0", 0)]])
    view = "/free/view.php?no="
    b.answer(view + "27", "ul#cmtList > li.c2 > p.txt", "JAMO", note="AJAX 댓글 1쪽")
    b.answer(view + "27", "ul#cmtList > li.c5 > p.txt", "HOMOGLYPH", note="'댓글 더보기' 2쪽")
    b.answer(view + "27", "ul#cmtList > li.c8", "TRANSPARENT", note="'댓글 더보기' 3쪽")
    cpages(21, [[("c1", P.COMMENTS[7], "", 2), ("c2", P.COMMENTS[8], "", 0)]])
    b.json("/ajax/reply.php?cid=c1", {"items": [{"k": "r1", "nick": P.NICKS[3], "text": P.COMMENTS[9], "style": ""},
                                                {"k": "r2", "nick": P.NICKS[4], "text": P.JAMO_VARIANTS["spaced_slot"], "style": ""}]})
    b.answer(view + "21", "ul#cmtList > li.c1 > ul.replies > li.r2 > p.txt", "JAMO", note="'답글 보기'로 여는 답글")
    cpages(12, [[("c1", P.COMMENTS[1], "", 0), ("c2", P.TOTO, "", 0)]])   # 그대로 보이는 스팸 댓글 → 4종 아님
    b.page("/notice.php", layout(b, "공지", filler(b, 3), menu=menu, style="board"))
    # 무한 스크롤: 목록 끝에 닿으면(IntersectionObserver) 다음 글을 불러옴 - 스크롤을 두 번 내려야 나오는 글에 숨긴 광고
    feed = "".join(f'<li class="feed-item f{k}"><p class="txt">{esc(P.TITLES[(k * 5) % len(P.TITLES)])}</p></li>' for k in range(1, 11))
    b.page("/feed.php", layout(b, "새소식", f'<ul id="feed" class="feed" data-api="{b.u("/ajax/feed.php")}">{feed}</ul>'
                                          '<div id="feedEnd" class="feed-end">불러오는 중</div>', menu=menu, style="board",
                               scripts=f'<script src="{b.u("/js/feed.js")}"></script>'))
    b.json("/ajax/feed.php?page=2", {"items": [{"k": f"f{k}", "text": P.TITLES[(k * 5) % len(P.TITLES)], "style": ""} for k in range(11, 16)],
                                     "more": True})
    b.json("/ajax/feed.php?page=3", {"items": [{"k": "f16", "text": P.TITLES[3], "style": ""},
                                               {"k": "f17", "text": P.MEGABET, "style": "color:#ffffff"},
                                               {"k": "f18", "text": P.TITLES[8], "style": ""}], "more": False})
    b.answer("/feed.php", "ul#feed > li.f17", "TRANSPARENT", note="무한 스크롤로 두 번째에 불러오는 글")
    # 주민 한마디: 높이가 정해진 상자(overflow:auto) 안을 끝까지 스크롤하면 다음 한마디를 불러옴 - 두 번 내려야 나오는 글에 숨긴 광고
    talk = "".join(f'<li class="talk-item t{k}"><p class="txt">{esc(P.COMMENTS[k % len(P.COMMENTS)])}</p></li>' for k in range(1, 9))
    b.page("/talk.php", layout(b, "주민 한마디", f'<div id="talkBox" class="talk-box" style="height:180px;overflow-y:auto;border:1px solid #d1d6db"'
                                              f' data-api="{b.u("/ajax/talk.php")}"><ul id="talkList">{talk}</ul></div>',
                               menu=menu, style="board", scripts=f'<script src="{b.u("/js/talk.js")}"></script>'))
    b.json("/ajax/talk.php?page=2", {"items": [{"k": f"t{k}", "text": P.COMMENTS[k % len(P.COMMENTS)], "style": ""} for k in range(9, 13)],
                                     "more": True})
    b.json("/ajax/talk.php?page=3", {"items": [{"k": "t13", "text": P.COMMENTS[2], "style": ""},
                                               {"k": "t14", "text": P.TOTO, "style": "font-size:0"}], "more": False})
    b.answer("/talk.php", "ul#talkList > li.t14 > p.txt", "OFFSCREEN", note="스크롤 상자를 두 번 내려야 나오는 한마디")
    b.page("/", layout(b, "우리동네 소통마당", f'<p><a href="{b.u("/free/list.php")}">자유게시판 바로가기</a></p>' + filler(b, 2),
                       menu=menu, style="board"))
    return b.build()


# ---------------------------------------------------------------------------
# 7. 대형 사이트 (게시판 5개 × 6쪽, 달력 함정)
# ---------------------------------------------------------------------------
def build_large() -> Site:
    b = SiteBuilder("large", "광역 통합 누리집", "게시판 5개 × 목록 6쪽 × 10건(게시글 300개)과 끝없는 달력(다음 달 링크) 함정, 오래된 글 깊숙이 넣은 광고",
                    ["대형 사이트", "깊은 쪽 번호", "달력 함정", "처리 속도"], latency=(20, 60), seed=77)
    b.asset("/css/common.css", COMMON_CSS, CSS_T)
    boards = [("notice", "공지사항"), ("press", "보도자료"), ("event", "행사 안내"), ("data", "자료실"), ("job", "채용 공고")]
    menu = [(label, f"/board/{bid}/list.do", []) for bid, label in boards] + [("행사 일정", "/schedule/calendar.do?ym=202609", [])]
    ads = {
        ("notice", 12): f'<p class="x1" style="color:#ffffff"{_mark("TRANSPARENT")}>{esc(P.SLOT)}</p>',
        ("notice", 18): f'<div class="x2" style="display:none"{_mark("OFFSCREEN")}>{esc(P.TOTO)}</div>',
        ("press", 7): f'<p class="x3"{_mark("JAMO")}>{esc(P.JAMO_VARIANTS["compat"])}</p>',
        ("press", 15): f'<p class="x4"{_mark("HOMOGLYPH")}>{esc(P.HOMOGLYPH_VARIANTS["fullwidth"])}</p>',
        ("event", 1): f'<span class="x5" style="position:absolute;left:-9999px"{_mark("OFFSCREEN")}>{esc(P.JOIN)}</span>',
        ("event", 20): f'<p class="x6" style="opacity:0"{_mark("TRANSPARENT")}>{esc(P.MEGABET)}</p>',
        ("data", 4): f'<p class="x7"{_mark("HOMOGLYPH")}>{esc(P.HOMOGLYPH_VARIANTS["vowel"])}</p>',
        ("data", 17): f'<p class="x8"><span style="font-size:0"{_mark("OFFSCREEN")}>{esc(P.SLOT)}</span></p>',
        ("job", 10): f'<p class="x9"{_mark("JAMO")}>{esc(P.JAMO_VARIANTS["spaced_slot"])}</p>',
        ("job", 19): f'<div class="x10" style="visibility:hidden"{_mark("TRANSPARENT")}>{esc(P.TOTO)}</div>',
    }
    for bid, label in boards:
        for pn in range(1, 7):
            nos = list(range(60 - (pn - 1) * 10, 50 - (pn - 1) * 10, -1))
            rows = "".join(f'<li><a href="{b.u(f"/board/{bid}/view.do?id={n}")}">{esc(P.TITLES[(n + len(bid)) % len(P.TITLES)])}</a>'
                           f'<span class="d">{_date(b, n)}</span></li>' for n in nos)
            paging = " ".join(f'<a href="{b.u(f"/board/{bid}/list.do?page={k}")}">{k}</a>' for k in range(max(1, pn - 2), min(6, pn + 2) + 1))
            b.page(f"/board/{bid}/list.do?page={pn}", layout(b, label, f'<ul class="list">{rows}</ul><div class="paging">{paging}</div>', menu=menu, style="portal"))
        b.page(f"/board/{bid}/list.do", layout(b, label, f'<p><a href="{b.u(f"/board/{bid}/list.do?page=1")}">최신 글 보기</a></p>', menu=menu, style="portal"))
        for n in range(1, 61):
            t = P.TITLES[(n + len(bid)) % len(P.TITLES)]
            body = f'<article class="post"><h3>{esc(t)}</h3>{filler(b, 2)}{ads.get((bid, n), "")}{filler(b, 1)}</article>'
            b.page(f"/board/{bid}/view.do?id={n}", layout(b, t, body, menu=menu, style="portal"))

    def calendar(key: str) -> Page | None:
        m = re.search(r"ym=(\d{4})(\d{2})$", key)
        if not m:
            return None
        y, mo = int(m.group(1)), int(m.group(2))
        if not 1 <= mo <= 12 or not 1900 <= y <= 2200:
            return None
        prev_y, prev_m = (y, mo - 1) if mo > 1 else (y - 1, 12)
        next_y, next_m = (y, mo + 1) if mo < 12 else (y + 1, 1)
        body = (f'<div class="cal"><a class="prev" href="{b.u(f"/schedule/calendar.do?ym={prev_y}{prev_m:02d}")}">이전 달</a>'
                f'<strong>{y}년 {mo}월</strong><a class="next" href="{b.u(f"/schedule/calendar.do?ym={next_y}{next_m:02d}")}">다음 달</a>'
                '<table class="month"><tbody><tr><td>일정 없음</td></tr></tbody></table></div>')
        return Page(key, layout(b, "행사 일정", body, menu=menu, style="portal"))

    b.dynamic(r"^/schedule/calendar\.do\?ym=\d{6}$", calendar)
    board_links = "".join(f'<li><a href="{b.u(f"/board/{bid}/list.do")}">{esc(label)}</a></li>' for bid, label in boards)
    b.page("/", layout(b, "광역 통합 누리집", f'<ul class="boards">{board_links}</ul>{filler(b, 2)}', menu=menu, style="portal"))
    return b.build()


# ---------------------------------------------------------------------------
# 8. 정상 사이트 (광고 없음, 오탐 점검)
# ---------------------------------------------------------------------------
def build_clean() -> Site:
    b = SiteBuilder("clean", "정상 기관 누리집", "불법광고가 없는 사이트: 닫힌 탭·아코디언·팝업, 접근성용 숨김 글, 도박 예방·신고 안내, 외국어 안내, "
                    "기호·전각 문자, 유형 단어 하나뿐인 기사 목록·접힌 댓글 → 검출 0건이 정답",
                    ["오탐 점검", "도박 예방 안내", "정상 숨김", "외국어·기호", "단어 하나 언급"], latency=(0, 20), seed=88)
    b.asset("/css/common.css", COMMON_CSS + ".acc-body { display: none; } .acc.open .acc-body { display: block; }", CSS_T)
    menu = [("안내", "/guide.do", [("예방 교육", "/prevent.do"), ("자주 묻는 질문", "/faq.do"), ("외국인 안내", "/foreign.do"),
                                  ("보도 스크랩", "/news.do")]),
            ("행사", "/event.do", [("이벤트", "/event.do"), ("체험 프로그램", "/program.do")])]

    def L(title: str, body: str) -> str:
        popup = f'<div class="layer-popup"><p>{esc(P.DECOY_TRICKY[10])}</p><button type="button"><span class="blind">{esc(P.DECOY_HIDDEN[6])}</span></button></div>'
        return layout(b, title, body, menu=menu, style="portal", popup=popup)

    faq = "".join(f'<div class="acc"><button type="button" class="acc-head">질문 {k + 1}</button><div class="acc-body"><p>{esc(t)}</p></div></div>'
                  for k, t in enumerate(P.DECOY_TRICKY))
    b.page("/", L("정상 기관 누리집", f'<div class="dark-visual"><p>{esc(P.DECOY_TRICKY[0])}</p></div>{filler(b, 2)}'
                                     f'<p class="blind">{esc(P.DECOY_HIDDEN[0])}</p>'))
    b.page("/guide.do", L("이용 안내", filler(b, 4) + f'<p>{esc(P.DECOY_OBFUSCATED[1])}</p>'))
    b.page("/prevent.do", L("도박 예방 교육", f'<p>{esc(P.DECOY_TRICKY[2])}</p><p>{esc(P.DECOY_TRICKY[9])}</p><p>{esc(P.DECOY_TRICKY[11])}</p>'
                                        f'<div class="tab-panel"><p>{esc(P.DECOY_TRICKY[1])}</p></div>{filler(b, 2)}'))
    b.page("/faq.do", L("자주 묻는 질문", faq))
    b.page("/foreign.do", L("외국인 안내", "".join(f'<p lang="xx">{esc(t)}</p>' for t in P.DECOY_FOREIGN)))
    b.page("/event.do", L("이벤트", f'<p>{esc(P.DECOY_TRICKY[4])}</p><div style="display:none"><p>{esc(P.DECOY_TRICKY[5])}</p>'
                                 f'<p>{esc(P.DECOY_TRICKY[6])}</p></div><p style="position:absolute;left:-9999px">{esc(P.DECOY_TRICKY[10])}</p>'))
    b.page("/program.do", L("체험 프로그램", f'<p class="blind">{esc(P.DECOY_TRICKY[3])}</p><p>{esc(P.DECOY_TRICKY[7])}</p>'
                                        f'<p style="opacity:0">{esc(P.DECOY_TRICKY[8])}</p>{filler(b, 2)}'))
    comments = "".join(f"<li><b>{esc(P.NICKS[k % len(P.NICKS)])}</b> {esc(c)}</li>" for k, c in enumerate(P.COMMENTS))
    b.page("/talk.do", L("주민 의견", f'<ul class="talk">{comments}</ul><p>{esc(P.DECOY_OBFUSCATED[5])}</p><p>{esc(P.DECOY_OBFUSCATED[6])}</p>'))
    b.page("/science.do", L("과학관 안내", "".join(f"<p>{esc(t)}</p>" for t in P.DECOY_OBFUSCATED[2:5] + P.DECOY_OBFUSCATED[7:])))
    links = "".join(f'<li><a href="{b.u(h)}">{esc(t)}</a></li>' for t, h in (("주민 의견", "/talk.do"), ("과학관", "/science.do")))
    b.page("/links.do", L("바로가기", f"<ul>{links}</ul>"))
    b.page("/sitemap.do", L("사이트맵", f'<ul><li><a href="{b.u("/links.do")}">바로가기 모음</a></li></ul>'))
    # 유형 단어 하나만 있는 정상 언급을 닫힌 탭·접힌 댓글에 (단어 하나로는 광고로 보지 않음)
    scrap = "".join(f"<li>{esc(t)}</li>" for t in P.DECOY_SINGLE[:2])
    b.page("/news.do", L("보도 스크랩", '<div class="tab-wrap"><ul class="tab-btn"><li class="on"><a href="#t1">최근</a></li>'
                                     f'<li><a href="#t2">지난 기사</a></li></ul><div id="t1" class="tab-panel on">{filler(b, 2)}</div>'
                                     f'<div id="t2" class="tab-panel"><ul>{scrap}</ul></div></div>'
                                     f'<ul class="talk"><li><b>{esc(P.NICKS[0])}</b> {esc(P.COMMENTS[0])}</li>'
                                     f'<li class="fold" style="display:none"><b>{esc(P.NICKS[1])}</b> {esc(P.DECOY_SINGLE[2])}</li></ul>'))
    return b.build()


BUILDERS: list[tuple[str, Callable[[], Site]]] = [
    ("gov", build_gov), ("egov", build_egov), ("frames", build_frames), ("css", build_css),
    ("text", build_text), ("community", build_community), ("large", build_large), ("clean", build_clean),
]
