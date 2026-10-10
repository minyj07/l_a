"""브라우저 엔진 (Playwright + Windows 기본 Edge / Chrome / 내장 Chromium).

실제 브라우저로 페이지를 열어 자바스크립트로 불러오는 댓글, 외부 CSS, 상속된 스타일까지
반영한 '계산된 스타일'로 은닉 여부를 판정합니다. Windows 11 에는 Edge 가 기본 설치되어 있으므로
추가 설치 없이 동작합니다. 브라우저를 찾지 못하면 정적 분석 엔진으로 자동 전환됩니다.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any, Callable

from .. import app_paths
from . import challenge
from .model import FrameSnapshot, PageSnapshot, element_from_js
from .urls import strip_fragment

log = logging.getLogger("nuriguard.site.browser")

_EXTRACT_JS: str | None = None

IFRAME_INFO_JS = """(e) => {
  const s = e.getAttribute('src');
  let abs = '';
  if (s !== null && s !== '') { try { abs = new URL(s, e.ownerDocument.baseURI).href; } catch (x) { abs = s; } }
  const g = window.__ngx;
  let sel = '', idx = -1;
  if (g) { idx = g.elems.indexOf(e); sel = g.selectorFor(e); }
  // 같은 주소의 iframe 이 여러 개면 src 만으로는 특정할 수 없음
  let dup = 0;
  for (const f of e.ownerDocument.querySelectorAll('iframe, frame')) {
    const fs = f.getAttribute('src');
    if (fs === null) continue;
    try { if (new URL(fs, e.ownerDocument.baseURI).href === abs) dup++; } catch (x) { if (fs === s) dup++; }
  }
  return { tag: e.localName, src: s, abs: abs, srcdoc: e.hasAttribute('srcdoc'), sel: sel, idx: idx, dup: dup };
}"""

SELECTORS_JS = """(ids) => {
  const g = window.__ngx;
  if (!g) return {};
  const out = {};
  for (const i of ids) { const el = g.elems[i]; if (el) out[i] = g.selectorFor(el); }
  return out;
}"""

STABLE_JS = """() => document.getElementsByTagName('*').length + ':' + (document.body ? document.body.innerText.length : 0)"""
_COUNT_JS = """() => document.getElementsByTagName('*').length"""

# 로딩 중(load 이벤트 처리까지)에 예약된 짧은 setTimeout 을 기록 → 분석 전에 실행될 때까지 기다림
# (불러온 뒤 조금 늦게 광고 문구를 끼워 넣는 스크립트 대비. 로딩이 끝난 뒤 새로 예약한 타이머는 기록하지 않음)
TIMER_HOOK_JS = """(() => {
  if (window.__ngT) return;
  const st = window.setTimeout, ct = window.clearTimeout, pend = new Map();
  let loaded = false;
  window.__ngT = pend;
  window.addEventListener('load', () => { st.call(window, () => { loaded = true; }, 0); });
  window.setTimeout = function (fn, ms) {
    const d = Number(ms) || 0;
    const track = !loaded && typeof fn === 'function' && d >= 50 && d <= __MAX__;
    let id = 0;
    const run = track ? function () { pend.delete(id); return fn.apply(this, arguments); } : fn;
    id = st.apply(window, [run].concat(Array.prototype.slice.call(arguments, 1)));
    if (track) pend.set(id, performance.now() + d);
    return id;
  };
  window.clearTimeout = function (id) { pend.delete(id); return ct.call(window, id); };
})();"""

PENDING_TIMERS_JS = """() => {
  const p = window.__ngT;
  if (!p || !p.size) return 0;
  const now = performance.now();
  let m = 0;
  for (const due of p.values()) m = Math.max(m, due - now);
  return m;
}"""

# 화면 아래쪽에 있어 지연 로딩(loading=lazy)되는 iframe·이미지를 바로 불러오게 함
EAGER_JS = """() => {
  let n = 0;
  for (const e of document.querySelectorAll('iframe[loading], img[loading]')) {
    if ((e.getAttribute('loading') || '').toLowerCase() === 'lazy') { e.loading = 'eager'; n++; }
  }
  return n;
}"""

# 스크립트로만 이동하는 링크(javascript:fn_view('1024'), onclick) 찾기 - 누르면 안 되는 것은 제외
_CLICK_BAD = (r"(삭제|탈퇴|로그아웃|log ?out|delete|remove|\bdel\(|추천|신고|좋아요|투표|구매|결제|전송|저장|등록|수정|쓰기|"
              r"write|submit|print|인쇄|닫기|close|share|공유|스크랩|facebook|twitter|kakao|카카오|네이버|blog|블로그|band|밴드|"
              r"download|다운로드|첨부|copy|복사|scrap|history\.(back|go)|window\.close|self\.close|확대|축소|zoom|login|로그인|"
              r"join|회원가입|agree|동의|reset|초기화|mailto|tel:)")

# '더보기'·'이전 댓글' 처럼 같은 페이지에 내용을 더 불러오는 버튼 문구
MORE_TEXT_RE = (r"(더\s*보기|더\s*불러오기|이전\s*댓글|지난\s*댓글|댓글\s*(보기|열기|펼치기|전체\s*보기|모두\s*보기)|"
                r"답글\s*(\d+\s*개\s*)?(보기|열기)|\bmore\b)")
# '더보기'라도 메뉴·사이트맵 펼치기처럼 댓글·목록을 불러오지 않는 버튼
MORE_SKIP_RE = r"(메뉴|menu|사이트\s*맵|sitemap|바로\s*가기|언어|language|검색|search|전체\s*서비스|로그인|login)"
# 머리말·메뉴·꼬리말 영역 (여기 있는 '더보기'는 메뉴 펼치기라 누르지 않음)
GLOBAL_AREA_SEL = ('header, nav, footer, [role="navigation"], [role="banner"], [role="contentinfo"], '
                   '#header, #footer, #gnb, #lnb, .header, .footer, .gnb, .lnb')
# 주소 없이 스크립트로 넘기는 목록의 페이지 번호·다음/이전
PAGE_TEXT_RE = (r"^(\d{1,4}|다음|이전|다음\s*페이지|이전\s*페이지|처음|맨\s*처음|마지막|맨\s*끝|"
                r"next|prev|previous|first|last|[<>‹›«»]{1,2})$")

_OPEN_PATCH_JS = r"""
  if (!window.__ngOpenPatched) {
    window.__ngOpened = [];
    window.open = function (u) { try { window.__ngOpened.push(String(u || '')); } catch (e) {} return null; };
    window.__ngOpenPatched = true;
  }
  // 스크립트가 여는 주소(location.href = …)는 기록만 하고 이동은 페이지 안에서 취소 (Navigation API).
  // 네트워크 단계에서 막으면 오류 화면으로 바뀌어 뒤이은 클릭이 모두 헛돌기 때문.
  if (!window.__ngNavHooked && window.navigation && navigation.addEventListener) {
    window.__ngNavHooked = true;
    navigation.addEventListener('navigate', (e) => {
      if (!window.__ngBlockNav) return;
      try {
        if (e.formData) {
          // POST 로 보내는 폼 이동(전자정부 게시판 fn_egov_inqire_notice 등): 폼 값을 붙인 GET 주소로 기록
          const u = new URL(e.destination.url);
          for (const [k, v] of e.formData.entries()) if (typeof v === 'string') u.searchParams.append(k, v);
          window.__ngOpened.push('ngpost:' + u.href);
        } else if (!e.hashChange) window.__ngOpened.push(String(e.destination.url || ''));
      } catch (x) {}
      if (e.cancelable) e.preventDefault();
    });
  }
  window.__ngBlockNav = true;"""

# 페이지 스크립트가 보내는 AJAX(fetch·XHR)와 응답 본문 읽기를 페이지 안에서 셈.
# 탭이 많아 요청 이벤트가 늦게 처리되거나 응답이 느려도(느린 PC·서버) 끝날 때까지 기다릴 수 있게 함.
_NET_PATCH_JS = r"""
  if (!window.__ngNetPatched) {
    window.__ngNetPatched = true;
    window.__ngInflight = 0;
    window.__ngNetLast = performance.now();
    const inc = () => { window.__ngInflight++; window.__ngNetLast = performance.now(); };
    const dec = () => { window.__ngInflight = Math.max(0, window.__ngInflight - 1); window.__ngNetLast = performance.now(); };
    const track = (p) => { Promise.resolve(p).then(dec, dec); return p; };
    if (typeof window.fetch === 'function') {
      const f = window.fetch;
      window.fetch = function () { inc(); try { return track(f.apply(window, arguments)); } catch (e) { dec(); throw e; } };
    }
    if (window.Response) {
      for (const m of ['json', 'text', 'blob', 'arrayBuffer', 'formData']) {
        const o = Response.prototype[m];
        if (typeof o !== 'function') continue;
        Response.prototype[m] = function () { inc(); try { return track(o.apply(this, arguments)); } catch (e) { dec(); throw e; } };
      }
    }
    if (window.XMLHttpRequest) {
      const send = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.send = function () {
        inc();
        let done = false;
        const d = () => { if (!done) { done = true; dec(); } };
        try { this.addEventListener('loadend', d); return send.apply(this, arguments); } catch (e) { d(); throw e; }
      };
    }
  }"""

NET_STATE_JS = """() => ({n: window.__ngInflight || 0, q: window.__ngNetLast ? performance.now() - window.__ngNetLast : 1e9})"""

DISCOVER_JS = r"""(opts) => {
  const bad = new RegExp(opts.bad, 'i');
  const more = new RegExp(opts.more, 'i');
  const moreSkip = new RegExp(opts.moreSkip, 'i');
  const pageRe = new RegExp(opts.page, 'i');
  const skip = new Set(opts.skip || []);
  const done = window.__ngMoreDone;
  const out = [];
  window.__ngClick = [];
  const textOf = (el) => ((el.localName === 'input' ? el.value : el.textContent) || el.getAttribute('title') ||
    el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 60);
  const push = (el, key, text, kind) => {
    skip.add(key);
    window.__ngClick.push(el);
    out.push({ k: window.__ngClick.length - 1, code: key.slice(0, 300), text: text, kind: kind });
  };
  // 1) onclick · javascript: 링크
  const cands = document.querySelectorAll('a[href^="javascript:" i], a[href="#"], a[href=""], a:not([href])[onclick], [onclick]');
  for (const el of cands) {
    if (out.length >= opts.max) break;
    const code = ((el.getAttribute('onclick') || '') + ' ' + (el.getAttribute('href') || '')).replace(/\s+/g, ' ').trim();
    if (!code || code === '#' || skip.has(code)) continue;
    const text = textOf(el);
    if (bad.test(text) || bad.test(code)) continue;
    if (!/[A-Za-z_$][\w$.]*\s*\(|location|href/.test(code)) continue;
    push(el, code, text, 'code');
  }
  // 2) 주소·onclick 없이 스크립트(이벤트)로 동작하는 페이지 번호·다음·더보기 (AJAX 목록 넘김)
  const here = location.pathname + location.search;
  const ui = document.querySelectorAll('a[href^="#"], a[href=""], a:not([href]), button, [role="button"], input[type="button"], [data-page], [data-pageno], [data-page-no]');
  for (const el of ui) {
    if (out.length >= opts.max) break;
    if (el.hasAttribute('onclick') || (done && done.has(el))) continue;
    if (el.localName === 'button' && (el.type || '').toLowerCase() === 'submit' && el.form) continue;
    const text = textOf(el);
    if (!text || text.length > 30 || bad.test(text)) continue;
    const paging = el.hasAttribute('data-page') || el.hasAttribute('data-pageno') || el.hasAttribute('data-page-no') ||
      !!(el.closest && el.closest('[class*="pag" i], [id*="pag" i]'));
    const isMore = more.test(text) && !moreSkip.test(text) && !(el.closest && el.closest(opts.global));
    if (!(isMore || (paging && pageRe.test(text)))) continue;
    const key = 'ui:' + here + '|' + text + '|' + (el.getAttribute('data-page') || el.getAttribute('href') || '');
    if (skip.has(key)) continue;
    push(el, key, text, 'ui');
  }
  return out;
}"""

CLICK_JS = r"""(k) => {
  const el = (window.__ngClick || [])[k];
  if (!el) return false;""" + _OPEN_PATCH_JS + _NET_PATCH_JS + r"""
  try { el.click(); } catch (e) { return false; }
  return true;
}"""

# 클릭으로 새로 생긴 링크 모으기 (목록을 통째로 바꾸는 AJAX 페이지 넘김도 중간 결과를 모두 수집)
HARVEST_START_JS = r"""() => {
  window.__ngNewLinks = new Set();
  window.__ngNewCodes = new Set();
  const add = (n) => {
    if (!n || n.nodeType !== 1) return;
    const one = (e) => {
      if (e.matches('a[href], area[href]')) { try { window.__ngNewLinks.add(e.href); } catch (x) {} }
      for (const k of ['onclick', 'data-href', 'data-url', 'data-link']) { const v = e.getAttribute(k); if (v) window.__ngNewCodes.add(v.slice(0, 500)); }
    };
    one(n);
    for (const e of n.querySelectorAll('a[href], area[href], [onclick], [data-href], [data-url], [data-link]')) one(e);
  };
  if (window.__ngObs) window.__ngObs.disconnect();
  window.__ngObs = new MutationObserver((ms) => {
    for (const m of ms) {
      if (window.__ngNewLinks.size > 3000) return;
      for (const n of m.addedNodes) add(n);
      if (m.type === 'attributes') add(m.target);
    }
  });
  window.__ngObs.observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ['href', 'onclick'] });
  return true;
}"""

HARVEST_END_JS = r"""() => {
  window.__ngBlockNav = false;
  if (window.__ngObs) { window.__ngObs.disconnect(); window.__ngObs = null; }
  const links = Array.from(window.__ngNewLinks || []).slice(0, 3000);
  const codes = Array.from(window.__ngNewCodes || []).slice(0, 1000);
  window.__ngNewLinks = null; window.__ngNewCodes = null;
  return { links: links, codes: codes, opened: window.__ngOpened || [], url: location.href };
}"""

# '더보기' 버튼 찾기 (처음 부를 때 지금 있는 요소를 모두 기억해 두고, 나중에 새로 생긴 요소만 분석)
MORE_FIND_JS = r"""(opts) => {
  const more = new RegExp(opts.more, 'i');
  const bad = new RegExp(opts.bad, 'i');
  const skipText = new RegExp(opts.skip, 'i');
  if (!window.__ngOld) {
    const all = document.getElementsByTagName('*');
    window.__ngOld = new WeakSet(all);
    window.__ngOldCount = all.length;
    window.__ngPrev = window.__ngx || null;  // 처음 분석 때의 요소 목록 (선택자 재확인용)
  }
  window.__ngMoreDone = window.__ngMoreDone || new WeakSet();
  window.__ngMore = [];
  const out = [];
  for (const el of document.querySelectorAll('button, [role="button"], a, input[type="button"], [onclick]')) {
    if (window.__ngMoreDone.has(el) || el.disabled) continue;
    if (el.localName === 'a') {
      const raw = (el.getAttribute('href') || '').trim();
      if (raw && !raw.startsWith('#') && !/^javascript:/i.test(raw)) continue;  // 주소가 있는 링크는 탐색에서 방문
    }
    if (el.localName === 'button' && (el.type || '').toLowerCase() === 'submit' && el.form) continue;
    const text = ((el.localName === 'input' ? el.value : el.textContent) || el.getAttribute('title') ||
      el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    if (!text || text.length > 30 || !more.test(text) || bad.test(text) || skipText.test(text)) continue;
    if (bad.test(el.getAttribute('onclick') || '')) continue;
    if (el.closest && el.closest(opts.global)) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const c = getComputedStyle(el);
    if (c.visibility !== 'visible' || parseFloat(c.opacity) < 0.1 || c.pointerEvents === 'none') continue;
    window.__ngMore.push(el);
    out.push({ k: window.__ngMore.length - 1, text: text.slice(0, 40) });
    if (out.length >= 10) break;
  }
  return out;
}"""

MORE_CLICK_JS = r"""(k) => {
  const el = (window.__ngMore || [])[k];
  if (!el || !el.isConnected) return false;
  window.__ngMoreDone.add(el);
  window.__ngMoreLast = el;""" + _OPEN_PATCH_JS + _NET_PATCH_JS + r"""
  try { el.click(); } catch (e) { return false; }
  return true;
}"""

# 내용이 더 붙은 버튼은 다시 누를 수 있게 (2쪽, 3쪽 … 계속 불러오기)
MORE_AGAIN_JS = r"""() => { if (window.__ngMoreLast && window.__ngMoreDone) window.__ngMoreDone.delete(window.__ngMoreLast); return true; }"""

# '더보기' 뒤 처음 분석한 요소의 선택자가 두 곳 이상을 가리키게 되면 지금 화면 기준으로 다시 계산.
# 뒤에 덧붙은 경우라 요소 위치가 그대로이므로 새 선택자는 처음 화면에서도 같은 요소를 가리킴.
# (앞쪽에 끼워 넣어 원래 선택자가 그 요소를 더는 가리키지 않으면 처음 화면 기준 선택자를 유지)
RELOCATE_JS = r"""(items) => {
  const prev = window.__ngPrev, cur = window.__ngx;
  const out = {};
  if (!prev || !cur) return out;
  for (const it of items) {
    const el = prev.elems[it[1]];
    if (!el || !el.isConnected) continue;
    let m;
    try { m = document.querySelectorAll(it[2]); } catch (e) { continue; }
    if (m.length === 1 && m[0] === el) continue;
    if (!Array.prototype.includes.call(m, el)) continue;
    const sel = cur.selectorFor(el);
    try { const n = document.querySelectorAll(sel); if (n.length === 1 && n[0] === el) out[it[0]] = sel; } catch (e) { /* 무시 */ }
  }
  return out;
}"""

MORE_STATS_JS = r"""() => {
  const all = document.getElementsByTagName('*');
  const old = window.__ngOld;
  let added = 0;
  if (old) for (const e of all) if (!old.has(e)) added++;
  return { added: added, removed: old ? Math.max(0, (window.__ngOldCount || 0) - (all.length - added)) : 0 };
}"""

# 스크롤에 반응하는 페이지인지 기록 (무한 스크롤·IntersectionObserver 지연 불러오기) - 점검 탭에만 넣음
# (Proxy 로 감싸 생성자·상속·instanceof 동작은 그대로)
LAZY_HOOK_JS = r"""(() => {
  try {
    if (window.__ngLazyHook) return;
    window.__ngLazyHook = 1;
    const IO = window.IntersectionObserver;
    if (IO) {
      window.IntersectionObserver = new Proxy(IO, {
        construct(t, args, nt) {
          window.__ngIO = (window.__ngIO || 0) + 1;
          // 페이지 안 스크롤 상자를 기준(root)으로 지켜보는 지연 불러오기
          const r = args[1] && args[1].root;
          if (r && r.nodeType === 1) (window.__ngScrollEls = window.__ngScrollEls || new Set()).add(r);
          return Reflect.construct(t, args, nt);
        },
      });
    }
    const proto = EventTarget.prototype;
    proto.addEventListener = new Proxy(proto.addEventListener, {
      apply(t, self, args) {
        if (args[0] === 'scroll') {
          if (self === window || self === document || self === document.documentElement || self === document.body) window.__ngScroll = 1;
          else if (self && self.nodeType === 1) (window.__ngScrollEls = window.__ngScrollEls || new Set()).add(self);
        }
        return Reflect.apply(t, self, args);
      },
    });
  } catch (e) { /* ignore */ }
})();"""

# 스크롤에 반응하는 긴 페이지만 from 위치부터 한 화면씩 내려 봄 (최대 max 화면 + 맨 아래). 맨 위로 되돌리는 것은 따로 함
SCROLL_LOAD_JS = r"""async (o) => {
  const reactive = (window.__ngIO || 0) > 0 || !!window.__ngScroll || !!window.onscroll || !!document.onscroll;
  const H = () => Math.max(document.documentElement ? document.documentElement.scrollHeight : 0, document.body ? document.body.scrollHeight : 0);
  const vh = window.innerHeight || 800;
  const h0 = H();
  if (!reactive || h0 <= vh * 1.2) return { scrolled: false, h0: h0, h: h0, y: 0 };
  const pause = () => new Promise((r) => setTimeout(r, o.pause));
  // 화면을 두 번 그릴 때까지 (IntersectionObserver 는 화면을 그릴 때 보임·안 보임 변화를 알림)
  const frames = () => Promise.race([new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))), new Promise((r) => setTimeout(r, 200))]);
  let y = o.from || 0, steps = 0, grow = 0, h = h0;
  // 이어서 내릴 때는 지난번 끝 위치(늘어난 뒤라 목록 끝 표시가 안 보이는 곳)를 먼저 그려 '안 보임'을 알림
  if (y > 0) { window.scrollTo(0, y); await frames(); }
  while (steps < o.max && y + vh < h) {
    y += vh;
    window.scrollTo(0, y);
    steps++;
    await pause();
    const h2 = H();
    if (h2 > h) { h = h2; if (++grow >= o.maxGrow) break; }
  }
  if (y + vh < h) { window.scrollTo(0, h); steps++; await pause(); }
  // 끝에 닿은 뒤 페이지가 반응(다음 글 요청)할 시간
  await frames();
  await new Promise((r) => setTimeout(r, o.react));
  h = Math.max(h, H());
  const y1 = window.scrollY || 0;
  // end: 끝까지 내려 봤는지 (내리는 동안 늘어난 부분이 남았으면 false → 다음 번에 이어서)
  return { scrolled: true, steps: steps, h0: h0, h: h, y: y1, end: y1 + vh >= h - 2 };
}"""
# 페이지 안 스크롤 상자(overflow:auto 댓글 상자 등)가 스크롤에 반응해 더 불러오면 상자를 한 화면씩 끝까지 내려 봄
INNER_SCROLL_JS = r"""async (o) => {
  const set = window.__ngScrollEls;
  const els = [];
  for (const e of [...(set ? Array.from(set) : []), ...document.querySelectorAll('[onscroll]')]) {
    if (!e.isConnected || els.includes(e) || e === document.body || e === document.documentElement) continue;
    const c = getComputedStyle(e);
    if (!/(auto|scroll|overlay)/.test(c.overflowY) || e.scrollHeight < e.clientHeight * 1.2 || e.clientHeight < 20) continue;
    els.push(e);
    if (els.length >= 4) break;
  }
  if (!els.length) return { scrolled: 0 };
  const frames = () => Promise.race([new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))), new Promise((r) => setTimeout(r, 200))]);
  let grew = false, end = true;
  const t0 = performance.now();
  for (const e of els) {
    const h0 = e.scrollHeight;
    let steps = 0;
    while (steps < o.max && e.scrollTop + e.clientHeight < e.scrollHeight - 2 && performance.now() - t0 < o.budget) {
      e.scrollTop = Math.min(e.scrollHeight, e.scrollTop + e.clientHeight);
      e.dispatchEvent(new Event('scroll'));
      steps++;
      await new Promise((r) => setTimeout(r, o.pause));
    }
    await frames();
    await new Promise((r) => setTimeout(r, o.react));
    if (e.scrollHeight > h0) grew = true;
    if (e.scrollTop + e.clientHeight < e.scrollHeight - 2) end = false;
  }
  window.__ngInnerScrolled = els;
  return { scrolled: els.length, grew: grew, end: end };
}"""
INNER_SCROLL_RESET_JS = "() => { for (const e of window.__ngInnerScrolled || []) { try { e.scrollTop = 0; } catch (x) {} } return true; }"
# 페이지가 연 새 창(window.open)의 주소 (새 창은 바로 닫고 주소만 따로 방문)
POPUP_HOOK_JS = r"""(() => {
  try {
    if (window.__ngPopHook) return;
    window.__ngPopHook = 1;
    window.__ngPopups = [];
    const o = window.open;
    window.open = function (u) {
      try { if (u) window.__ngPopups.push(new URL(String(u), document.baseURI).href); } catch (e) { /* ignore */ }
      return o.apply(this, arguments);
    };
  } catch (e) { /* ignore */ }
})();"""
POPUPS_JS = "() => (window.__ngPopups || []).slice(0, 50)"
PAGE_HEIGHT_JS = "() => Math.max(document.documentElement ? document.documentElement.scrollHeight : 0, document.body ? document.body.scrollHeight : 0)"

# 글자가 다른 요소(불투명한 상자·이미지) 뒤에 가려졌는지: 글자 가운데 몇 곳에서 맨 위에 그려진 요소를 확인.
# 화면에 고정된(fixed) 요소는 레이어 팝업·머리말이라 가림으로 보지 않음.
OCCLUDE_JS = r"""(ids) => {
  const g = window.__ngx;
  const out = {};
  if (!g) return out;
  const alpha = (s) => {
    const m = (s || '').match(/rgba?\(\s*[\d.]+[,\s]+[\d.]+[,\s]+[\d.]+(?:\s*[,/]\s*([\d.]+%?))?\s*\)/);
    if (!m) return 0;
    return m[1] === undefined ? 1 : (m[1].endsWith('%') ? parseFloat(m[1]) / 100 : parseFloat(m[1]));
  };
  const fixedUp = (e) => {
    for (let a = e, k = 0; a && a.nodeType === 1 && k < 12; a = a.parentElement, k++) {
      const p = getComputedStyle(a).position;
      if (p === 'fixed' || p === 'sticky') return true;
    }
    return false;
  };
  const opaque = (e) => {
    const c = getComputedStyle(e);
    if (parseFloat(c.opacity) < 0.9 || c.visibility !== 'visible') return false;
    if (/^(img|video|canvas|iframe|object|embed|svg|picture)$/.test(e.localName)) return true;
    if (c.backgroundImage && c.backgroundImage !== 'none') return true;
    return alpha(c.backgroundColor) >= 0.9;
  };
  const sx0 = window.scrollX, sy0 = window.scrollY;
  const vw = window.innerWidth, vh = window.innerHeight;
  try {
    for (const i of ids) {
      const el = g.elems[i];
      if (!el || !el.isConnected) continue;
      const rng = document.createRange();
      const pts = [];
      for (const n of el.childNodes) {
        if (n.nodeType !== 3 || !n.nodeValue.trim()) continue;
        rng.selectNodeContents(n);
        for (const b of rng.getClientRects()) {
          if (b.width > 2 && b.height > 2) pts.push([b.left + window.scrollX + b.width / 2, b.top + window.scrollY + b.height / 2]);
        }
      }
      if (!pts.length) continue;
      const sample = pts.length <= 3 ? pts : [pts[0], pts[Math.floor(pts.length / 2)], pts[pts.length - 1]];
      let covered = 0, by = null;
      for (const pt of sample) {
        window.scrollTo(Math.max(0, pt[0] - vw / 2), Math.max(0, pt[1] - vh / 2));
        const x = pt[0] - window.scrollX, y = pt[1] - window.scrollY;
        if (x < 0 || y < 0 || x >= vw || y >= vh) break;
        const stack = document.elementsFromPoint(x, y);
        const k = stack.findIndex((e) => e === el || el.contains(e));
        if (k <= 0) break;  // 맨 위에 보이거나(0) 찾을 수 없음(-1)
        const top = stack.slice(0, k).find((e) => !el.contains(e) && opaque(e) && !fixedUp(e));
        if (!top) break;
        covered++;
        by = by || top;
      }
      if (by && covered === sample.length) out[i] = g.selectorFor(by);
    }
  } finally {
    window.scrollTo(sx0, sy0);
  }
  return out;
}"""

BLOCKED_URL_PATTERNS = ["*.woff", "*.woff2", "*.ttf", "*.otf", "*.eot", "*.mp4", "*.webm", "*.mp3", "*.m4a",
                        "*.avi", "*.mov", "*.wmv", "*.flv", "*.ogg", "*.wav"]


class BrowserUnavailable(RuntimeError):
    pass


def extract_js() -> str:
    global _EXTRACT_JS
    if _EXTRACT_JS is None:
        _EXTRACT_JS = (app_paths.resources_dir() / "js" / "extract.js").read_text(encoding="utf-8")
        # 파일 앞 주석 제거 (evaluate 는 함수 식만 받음)
        idx = _EXTRACT_JS.find("(opts) =>")
        _EXTRACT_JS = _EXTRACT_JS[idx:]
    return _EXTRACT_JS


def playwright_available() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("playwright") is not None
    except Exception:
        return False


def _windows_browser_paths() -> list[tuple[str, str]]:
    out = []
    pf = [os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", r"C:\Program Files"),
          os.environ.get("LOCALAPPDATA", "")]
    for base in pf:
        if not base:
            continue
        out.append(("Microsoft Edge", os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")))
        out.append(("Google Chrome", os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")))
    return out


def find_browser_candidates(config: Any) -> list[dict[str, str]]:
    """시도할 브라우저 목록 (순서대로)."""
    cands: list[dict[str, str]] = []
    configured = str(config.get("audit.browser_path", "") or os.environ.get("NURIGUARD_BROWSER", "") or "").strip()
    if configured:
        cands.append({"label": f"지정 브라우저 ({configured})", "executable": configured})
    channel = str(config.get("audit.browser_channel", "auto") or "auto")
    if channel not in ("auto", ""):
        cands.append({"label": channel, "channel": channel})
    # 내장(동봉) Chromium: 설치 폴더의 browser/
    for sub in ("browser", "chromium"):
        base = app_paths.app_dir() / sub
        if base.is_dir():
            for name in ("chrome-headless-shell.exe", "chrome.exe", "headless_shell.exe", "chrome-headless-shell", "chrome", "headless_shell"):
                for p in base.rglob(name):
                    if p.is_file():
                        cands.append({"label": f"내장 Chromium ({p.name})", "executable": str(p)})
                        break
    if sys.platform.startswith("win"):
        cands.append({"label": "Microsoft Edge", "channel": "msedge"})
        cands.append({"label": "Google Chrome", "channel": "chrome"})
        for label, path in _windows_browser_paths():
            if os.path.isfile(path):
                cands.append({"label": label, "executable": path})
    else:
        cands.append({"label": "Playwright Chromium", "channel": ""})
        for path in ("/opt/pw-browsers/chromium", shutil.which("chromium") or "", shutil.which("chromium-browser") or "",
                     shutil.which("google-chrome") or "", shutil.which("microsoft-edge") or ""):
            if path and os.path.exists(path):
                cands.append({"label": f"Chromium ({path})", "executable": path})
        if sys.platform == "darwin":
            for path in ("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                         "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
                if os.path.exists(path):
                    cands.append({"label": path.split("/")[2], "executable": path})
    # 중복 제거
    seen = set()
    uniq = []
    for c in cands:
        key = (c.get("channel"), c.get("executable"))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(c)
    return uniq


class NetTracker:
    """탭 1개의 진행 중인 요청 수 (문서·스크립트·XHR 만, 이미지·글꼴·장시간 연결 제외)."""

    IGNORE = {"image", "media", "font", "websocket", "eventsource", "ping", "manifest", "texttrack", "beacon"}
    LONG_POLL_SEC = 2.5

    def __init__(self, page: Any) -> None:
        self.pending: dict[Any, float] = {}
        self.last = time.monotonic()
        page.on("request", self._start)
        page.on("requestfinished", self._end)
        page.on("requestfailed", self._end)

    def _start(self, req: Any) -> None:
        try:
            if req.resource_type in self.IGNORE:
                return
        except Exception:
            return
        self.pending[req] = time.monotonic()
        self.last = time.monotonic()

    def _end(self, req: Any) -> None:
        if self.pending.pop(req, None) is not None:
            self.last = time.monotonic()

    def busy(self) -> bool:
        now = time.monotonic()
        # 오래 열린 연결(롱 폴링 등)은 기다리지 않음
        return any(now - t < self.LONG_POLL_SEC for t in self.pending.values())

    def quiet_for(self) -> float:
        return time.monotonic() - self.last


class BrowserSession:
    """브라우저 1개 + 컨텍스트 1개 (탭 여러 개를 동시에 사용).

    ``headless=False`` 면 창이 보이는 브라우저 (보안 확인을 사용자가 직접 통과할 때):
    브라우저 기본 User-Agent 를 그대로 쓰고, 사용자가 보는 탭(``new_page(plain=True)``)은 창 크기를 따르며
    점검 도구의 스크립트·차단 규칙을 넣지 않습니다.
    """

    def __init__(self, config: Any, headless: bool | None = None) -> None:
        self.config = config
        self.headless = bool(config.get("audit.headless", True)) if headless is None else bool(headless)
        self._pw_cm: Any = None
        self.pw: Any = None
        self.browser: Any = None
        self.context: Any = None
        self.label = ""
        self.version = ""
        self.viewport = {"width": 1920, "height": 1080}
        self._init_js = ""
        self._our_pages: set[Any] = set()
        # 창을 숨긴 브라우저에서는 점검 탭마다 창을 따로 엶: 한 창의 뒤쪽 탭은 화면 그리기가 1초에 한 번 꼴로 느려져
        # IntersectionObserver·스크롤 이벤트(무한 스크롤·지연 불러오기)가 늦거나 빠짐
        self._win_lock: asyncio.Lock | None = None
        self._win_cdp: Any = None
        self._win_ctx_id: str | None = None
        self._win_off = False

    async def start(self) -> None:
        if not playwright_available():
            raise BrowserUnavailable("playwright 모듈이 없습니다")
        from playwright.async_api import async_playwright

        self._pw_cm = async_playwright()
        self.pw = await self._pw_cm.__aenter__()
        errors = []
        headless = self.headless
        args = ["--disable-extensions", "--disable-background-networking", "--no-first-run",
                "--disable-sync", "--disable-default-apps", "--mute-audio", "--disable-features=Translate,msEdgeSidebar"]
        cands = find_browser_candidates(self.config)
        if not headless:
            # 창을 띄울 수 없는 headless 전용 브라우저(설치본에 동봉한 chrome-headless-shell)는 건너뜀 → Edge·Chrome
            cands = [c for c in cands if "headless" not in os.path.basename(c.get("executable", "")).lower()]
        for cand in cands:
            kwargs: dict[str, Any] = {"headless": headless, "args": args, "timeout": 30000}
            if cand.get("executable"):
                kwargs["executable_path"] = cand["executable"]
            elif cand.get("channel"):
                kwargs["channel"] = cand["channel"]
            try:
                self.browser = await self.pw.chromium.launch(**kwargs)
                self.label = cand["label"]
                self.version = self.browser.version
                break
            except Exception as exc:  # 다음 후보 시도
                msg = str(exc).splitlines()[0][:200]
                errors.append(f"{cand['label']}: {msg}")
                log.info("브라우저 실행 실패 %s: %s", cand["label"], msg)
        if self.browser is None:
            await self.close()
            raise BrowserUnavailable("사용 가능한 브라우저를 찾지 못했습니다: " + " | ".join(errors[-4:]))
        vw, vh = self.config.get("audit.viewport", [1920, 1080])
        self.viewport = {"width": int(vw), "height": int(vh)}
        # 'HeadlessChrome' 이 들어간 기본 값 대신 일반 데스크톱 브라우저 값 (사용자에게 보이는 화면과 같게).
        # 창이 보이는 브라우저는 원래 값이 일반 브라우저 값이므로 그대로 사용
        ua = str(self.config.get("audit.user_agent", "") or "") or None
        if ua is None and headless:
            ua = str(self.config.get("network.user_agent", "") or "") or None
        opts: dict[str, Any] = {"viewport": self.viewport} if headless else {"no_viewport": True}
        self.context = await self.browser.new_context(
            ignore_https_errors=True,
            java_script_enabled=True,
            accept_downloads=False,
            user_agent=ua,
            locale="ko-KR",
            timezone_id="Asia/Seoul",
            **opts,
        )
        self.context.set_default_timeout(15000)
        self._init_js = ""
        if self.config.get("audit.wait_timers", True):
            max_ms = int(float(self.config.get("audit.timer_max_ms", 1500)))
            self._init_js = TIMER_HOOK_JS.replace("__MAX__", str(max(50, max_ms)))
        log.info("브라우저: %s %s%s", self.label, self.version, "" if headless else " (창 표시)")

    @staticmethod
    async def _close_quiet(page: Any) -> None:
        try:
            await asyncio.sleep(0)
            await page.close()
        except Exception:
            pass

    async def _page_in_own_window(self) -> Any | None:
        """같은 브라우저 컨텍스트(쿠키 공유)에 창을 하나 더 열어 그 탭을 돌려줌. 첫 탭은 컨텍스트의 첫 창 그대로.
        실패하면 None (보통 탭으로 엶)."""
        if self._win_off:
            return None
        if self._win_lock is None:
            self._win_lock = asyncio.Lock()
        async with self._win_lock:
            try:
                if self._win_ctx_id is None:
                    if not self.context.pages:
                        return await self.context.new_page()   # 첫 탭 (첫 창)
                    probe = await self.context.new_cdp_session(self.context.pages[0])
                    self._win_ctx_id = (await probe.send("Target.getTargetInfo"))["targetInfo"]["browserContextId"]
                    await probe.detach()
                    self._win_cdp = await self.browser.new_browser_cdp_session()
                known = set(self.context.pages)
                res = await self._win_cdp.send("Target.createTarget", {"url": "about:blank", "newWindow": True,
                                                                        "browserContextId": self._win_ctx_id})
                target = res.get("targetId")
                for _ in range(200):
                    for pg in self.context.pages:
                        if pg in known:
                            continue
                        known.add(pg)
                        try:
                            cdp = await self.context.new_cdp_session(pg)
                            info = (await cdp.send("Target.getTargetInfo"))["targetInfo"]
                            await cdp.detach()
                        except Exception:
                            continue
                        if info.get("targetId") == target:
                            return pg
                    await asyncio.sleep(0.02)
                raise RuntimeError("새 창의 탭을 찾지 못함")
            except Exception as exc:
                log.debug("탭을 새 창으로 열지 못해 같은 창의 탭으로 엶: %s", exc)
                self._win_off = True
                return None

    async def new_page(self, plain: bool = False) -> Any:
        """점검용 탭. ``plain`` 이면 사용자가 직접 쓰는 탭 (점검 도구의 스크립트·차단 규칙·대화상자 처리 없음)."""
        page = None
        if self.headless and not plain:
            page = await self._page_in_own_window()
        if page is None:
            page = await self.context.new_page()
        self._our_pages.add(page)
        page._ng_net = NetTracker(page)  # type: ignore[attr-defined]
        page._ng_crashed = False  # type: ignore[attr-defined]

        def _crashed(_p: Any = None, pg: Any = page) -> None:
            pg._ng_crashed = True

        page.on("crash", _crashed)
        if plain:
            return page
        if not self.headless:
            # 창 크기와 관계없이 점검 화면 크기는 창을 숨긴 브라우저와 같게
            try:
                await page.set_viewport_size(self.viewport)
            except Exception:
                pass
        for js in (self._init_js, LAZY_HOOK_JS if self.config.get("audit.scroll_load", True) else "", POPUP_HOOK_JS):
            if not js:
                continue
            try:
                await page.add_init_script(js)
            except Exception as exc:  # pragma: no cover
                log.debug("점검용 스크립트 등록 실패: %s", exc)
        page.on("dialog", lambda d: asyncio.ensure_future(self._dismiss(d)))
        # 페이지가 연 새 창(팝업)은 바로 닫음
        page.on("popup", lambda p: asyncio.ensure_future(self._close_quiet(p)))
        try:
            cdp = await self.context.new_cdp_session(page)
            await cdp.send("Network.enable")
            await cdp.send("Network.setBlockedURLs", {"urls": BLOCKED_URL_PATTERNS})
        except Exception:
            pass
        return page

    @staticmethod
    async def _dismiss(dialog: Any) -> None:
        try:
            await dialog.dismiss()
        except Exception:
            pass

    async def close(self) -> None:
        for obj in (self.context, self.browser):
            if obj is not None:
                try:
                    await obj.close()
                except Exception:
                    pass
        if self._pw_cm is not None:
            try:
                await self._pw_cm.__aexit__(None, None, None)
            except Exception:
                pass
        self.context = self.browser = self.pw = self._pw_cm = None


async def _frame_depth(frame: Any) -> int:
    d = 0
    f = frame.parent_frame
    while f is not None and d < 20:
        d += 1
        f = f.parent_frame
    return d


def _attr_value(v: str) -> str:
    return v.replace("\\", "\\\\").replace('"', '\\"')


async def settle(page: Any, idle_ms: int, max_wait_ms: int) -> None:
    """네트워크가 잠잠해지고 DOM 이 더 이상 바뀌지 않을 때까지 짧게 대기."""
    t0 = time.monotonic()
    try:
        for fr in page.frames:
            await fr.evaluate(EAGER_JS)
    except Exception:
        pass
    try:
        await page.wait_for_load_state("load", timeout=max(1000, max_wait_ms))
    except Exception:
        pass
    # 네트워크(문서·스크립트·XHR)가 idle_ms 동안 조용해질 때까지 (AJAX 로 불러오는 댓글 등)
    quiet = max(0.05, idle_ms / 1000)
    deadline = t0 + max_wait_ms / 1000
    await _net_quiet(page, quiet, deadline)
    # 로딩 중에 예약된 짧은 타이머가 남았으면 실행될 때까지 (늦게 끼워 넣는 문구)
    wait = await _pending_timers(page)
    if wait > 0 and time.monotonic() + wait / 1000 < deadline:
        await asyncio.sleep(wait / 1000 + 0.05)
        await _net_quiet(page, quiet, deadline)
    await _dom_settle(page, deadline)


async def _net_quiet(page: Any, quiet: float, deadline: float) -> None:
    tracker = getattr(page, "_ng_net", None)
    if tracker is not None:
        while time.monotonic() < deadline:
            if not tracker.busy() and tracker.quiet_for() >= quiet:
                break
            await asyncio.sleep(0.05)
    else:
        remaining = deadline - time.monotonic()
        if remaining > 0.2:
            try:
                await page.wait_for_load_state("networkidle", timeout=int(min(remaining, quiet + 1.5) * 1000))
            except Exception:
                pass


async def _pending_timers(page: Any) -> float:
    """모든 프레임에서 로딩 중 예약된 타이머가 실행될 때까지 남은 시간(ms)."""
    wait = 0.0
    for fr in page.frames:
        try:
            wait = max(wait, float(await fr.evaluate(PENDING_TIMERS_JS) or 0))
        except Exception:
            continue
    return wait


async def _dom_settle(page: Any, deadline: float) -> None:
    """DOM 이 더 바뀌지 않는지 짧게 확인."""
    last = None
    for _ in range(4):
        try:
            cur = await page.evaluate(STABLE_JS)
        except Exception:
            break
        if cur == last:
            break
        last = cur
        if time.monotonic() > deadline:
            break
        await asyncio.sleep(0.08)


async def _net_state(page: Any) -> dict[str, float]:
    """페이지 안에서 센 AJAX: {n: 진행 중인 요청·본문 읽기 수, q: 마지막 요청 시작·끝 뒤 지난 ms}."""
    try:
        st = await page.evaluate(NET_STATE_JS)
        return {"n": float(st.get("n") or 0), "q": float(st.get("q") if st.get("q") is not None else 1e9)}
    except Exception:  # 이동 중·닫힘
        return {"n": 0.0, "q": 1e9}


async def _after_click(page: Any, idle_ms: int, max_ms: int, min_ms: int, inflight_max_ms: int = 0) -> None:
    """클릭 뒤 기다리기: 최소 min_ms 동안 기다린 뒤, 진행 중인 요청이 끝나고 idle_ms 동안 조용해질 때까지 (최대 max_ms).

    로딩 표시 뒤 늦게 요청하는 사이트나 요청 이벤트가 늦게 도착하는 느린 PC 에서도
    AJAX 응답(댓글·목록)을 놓치지 않도록 요청이 시작될 시간을 먼저 줍니다.
    페이지 안에서 센 AJAX(fetch·XHR·응답 본문 읽기, ``_NET_PATCH_JS``)가 아직 끝나지 않았으면 끝날 때까지 기다립니다
    (inflight_max_ms 까지 늘려 기다림). 탭이 많아 요청 이벤트가 늦게 처리되거나 응답이 느려도 놓치지 않기 위함.
    """
    tracker = getattr(page, "_ng_net", None)
    t0 = time.monotonic()
    deadline = t0 + max_ms / 1000
    hard = t0 + max(max_ms, inflight_max_ms) / 1000
    quiet = max(0.05, idle_ms / 1000)
    while time.monotonic() < hard:
        await asyncio.sleep(0.05)
        if time.monotonic() - t0 < min_ms / 1000:
            continue
        st = await _net_state(page)
        if st["n"] > 0 or st["q"] < idle_ms:
            continue  # 페이지 스크립트의 AJAX 가 진행 중이거나 막 끝나 화면에 붙는 중
        if time.monotonic() >= deadline:
            break
        if tracker is None or (not tracker.busy() and tracker.quiet_for() >= quiet):
            break
    await _dom_settle(page, hard)


async def _goto(page: Any, url: str, timeout_ms: int) -> tuple[Any, str, bool]:
    """(응답, 오류 문구, 이어서 분석할 수 있는지)."""
    try:
        return await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms), "", True
    except Exception as exc:
        msg = str(exc).splitlines()[0][:300]
        if "Download is starting" in msg or "net::ERR_ABORTED" in msg:
            return None, "페이지가 아닌 파일", False
        if "Timeout" not in msg:
            return None, f"접속 실패: {msg}", False
        # 시간 초과여도 지금까지 그려진 내용은 분석
        return None, f"로딩 시간 초과(일부 분석): {msg[:120]}", True


async def page_challenge(page: Any, resp: Any) -> str:
    """열린 페이지가 보안 확인 화면이면 challenge / 접속 차단이면 blocked (일반 응답은 바로 빈 문자열)."""
    headers = resp.headers or {}
    if resp.status not in challenge.STATUSES and "cf-mitigated" not in headers and "x-amzn-waf-action" not in headers:
        return ""
    body = ""
    try:
        body = (await resp.body()).decode("utf-8", errors="replace")
    except Exception:
        try:
            body = await page.content()
        except Exception:
            pass
    try:
        title = await page.title()
    except Exception:
        title = ""
    return challenge.detect(resp.status, headers, title, body)


async def bounded(coro: Any, seconds: float, default: Any = None) -> Any:
    """브라우저 호출을 seconds 안에 끝내지 못하면 default (창이 보이는 브라우저의 탭이 잠들거나 응답이 없을 때 영원히 기다리지 않음)."""
    try:
        return await asyncio.wait_for(coro, timeout=seconds)
    except (asyncio.TimeoutError, Exception):
        return default


async def challenge_state(page: Any) -> dict[str, Any] | None:
    # 확인 화면 상태 읽기: 페이지가 이동 중이거나(예외) 응답이 없으면(시간 초과) None → '아직 확인 화면' 으로 보고 계속 기다림
    return await bounded(page.evaluate(challenge.STATE_JS), 10.0)


async def wait_challenge(page: Any, seconds: float, stop: Callable[[], bool] | None = None, poll: float = 0.5) -> bool:
    """보안 확인 화면이 (브라우저 스스로 또는 사용자가 확인을 마쳐) 넘어갈 때까지 기다림 → 넘어가면 True."""
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if page.is_closed():
            return False
        if not challenge.still_challenge(await challenge_state(page)):
            return True
        if time.monotonic() >= deadline or (stop is not None and stop()):
            return False
        await asyncio.sleep(poll)


async def scroll_load(page: Any, config: Any, idle_ms: int, settle_ms: int) -> None:
    """스크롤해야 불러오는 내용(무한 스크롤·지연 불러오기): 스크롤에 반응하는 긴 페이지만 한 화면씩 내려 보고,
    새로 요청했거나 페이지가 길어졌으면 안정될 때까지 기다린 뒤 늘어난 부분을 이어서 내림 (최대 scroll_rounds 번)."""
    tracker = getattr(page, "_ng_net", None)
    rounds = max(1, int(config.get("audit.scroll_rounds", 3)))
    opts = {"max": int(config.get("audit.scroll_max_steps", 12)), "pause": 40, "maxGrow": 5, "react": 100, "from": 0}
    scrolled = scrolled_inner = False
    try:
        for _ in range(rounds):
            t0 = time.monotonic()
            info = await page.evaluate(SCROLL_LOAD_JS, opts)
            if not info or not info.get("scrolled"):
                break
            scrolled = True
            h = float(info.get("h") or 0)
            grew = h > float(info.get("h0") or 0)
            if not (grew or (tracker is not None and (tracker.busy() or tracker.last > t0))):
                break
            await settle(page, idle_ms, settle_ms)
            if float(await page.evaluate(PAGE_HEIGHT_JS) or 0) <= h and info.get("end", True):
                break  # 끝까지 내려 봤고 기다리는 동안 더 길어지지 않음 → 더 불러올 내용 없음
            opts["from"] = int(info.get("y") or 0)
        # 페이지 안 스크롤 상자 (댓글 상자 등): 늘어나면 이어서 최대 scroll_rounds 번
        inner = {"max": opts["max"], "pause": 40, "react": 100, "budget": 1500}
        for _ in range(rounds):
            t0 = time.monotonic()
            info = await page.evaluate(INNER_SCROLL_JS, inner)
            if not info or not info.get("scrolled"):
                break
            scrolled_inner = True
            if not (info.get("grew") or (tracker is not None and (tracker.busy() or tracker.last > t0))):
                break
            await settle(page, idle_ms, settle_ms)
    except Exception as exc:
        log.debug("스크롤 불러오기 실패: %s", exc)
    finally:
        if scrolled:
            try:
                await page.evaluate("() => window.scrollTo(0, 0)")
            except Exception:
                pass
        if scrolled_inner:
            try:
                await page.evaluate(INNER_SCROLL_RESET_JS)
            except Exception:
                pass


async def snapshot_page(page: Any, url: str, config: Any, depth: int = 0, referrer: str = "",
                        challenge_wait: float | None = None) -> PageSnapshot:
    """URL 을 열어 모든 프레임의 요소 정보를 추출.

    보안 확인 화면(Cloudflare 등)이 나오면 ``challenge_wait`` 초(기본 audit.challenge_wait_sec)까지
    브라우저가 스스로 확인을 마치는지 기다렸다가 원래 주소를 다시 열어 분석합니다.
    넘어가지 않으면 ``snap.challenge`` 를 표시하고 분석하지 않습니다 (사용자 통과는 엔진이 처리).
    """
    t0 = time.monotonic()
    snap = PageSnapshot(url=strip_fragment(url), requested_url=url, depth=depth, referrer=referrer, engine="browser")
    nav_timeout = int(float(config.get("audit.nav_timeout_sec", 15)) * 1000)
    if challenge_wait is None:
        challenge_wait = float(config.get("audit.challenge_wait_sec", 8))
    resp, snap.error, ok = await _goto(page, url, nav_timeout)
    if not ok:
        return snap
    if resp is not None:
        snap.status = resp.status
        ctype = (resp.headers or {}).get("content-type", "")
        if ctype and "html" not in ctype and "xml" not in ctype and "text/plain" not in ctype:
            snap.error = f"페이지가 아님 ({ctype})"
            return snap
        kind = await page_challenge(page, resp)
        if kind:
            passed = kind == challenge.CHALLENGE and challenge_wait > 0 and await wait_challenge(page, challenge_wait)
            if passed:
                # 확인을 마친 브라우저로 원래 주소를 다시 열어 분석
                resp, snap.error, ok = await _goto(page, url, nav_timeout)
                if not ok:
                    return snap
                kind = await page_challenge(page, resp) if resp is not None else ""
                if resp is not None:
                    snap.status = resp.status
            if kind:
                snap.challenge, snap.error = kind, challenge.MESSAGES[kind]
                try:
                    snap.title = await page.title()
                except Exception:
                    pass
                return snap
            snap.challenge_passed = "auto"
    idle_ms = int(float(config.get("audit.idle_ms", 200)))
    settle_ms = int(float(config.get("audit.settle_max_sec", 4)) * 1000)
    await settle(page, idle_ms, settle_ms)
    if config.get("audit.scroll_load", True):
        await scroll_load(page, config, idle_ms, settle_ms)
    try:
        snap.discovered = [str(u) for u in await page.evaluate(POPUPS_JS) or []]
    except Exception:
        pass
    snap.url = strip_fragment(page.url or url)
    try:
        snap.title = await page.title()
    except Exception:
        pass
    if resp is not None:
        try:
            body = await resp.body()
            snap.html = body.decode(resp.headers.get("content-type", "").split("charset=")[-1].strip() if "charset=" in resp.headers.get("content-type", "") else "utf-8", errors="replace")[:3_000_000]
        except Exception:
            snap.html = ""
    snap.frames = await extract_frames(page, config)
    snap.load_ms = int((time.monotonic() - t0) * 1000)
    snap.content_hash = content_hash(snap)
    return snap


async def extract_frames(page: Any, config: Any, main_only: bool = False, mark_new: bool = False) -> list[FrameSnapshot]:
    """모든 프레임(main_only 면 메인 문서만) 추출. mark_new 면 '더보기' 전부터 있던 요소와 새 요소를 구분."""
    js = extract_js()
    opts = {
        "maxElements": int(config.get("audit.max_elements_per_frame", 8000)),
        "opacityMin": float(config.get("audit.opacity_threshold", 0.1)),
        "contrastMax": float(config.get("audit.contrast_threshold", 1.15)),
        "lowContrastMax": float(config.get("audit.low_contrast_threshold", 1.4)),
        "visibilityAs": str(config.get("audit.visibility_hidden_as", "TRANSPARENT") or "TRANSPARENT"),
        "markNew": bool(mark_new),
    }
    max_depth = int(config.get("audit.max_frame_depth", 5))
    frames = [page.main_frame] if main_only else [f for f in page.frames if not f.is_detached()]
    depths = {}
    for f in frames:
        depths[f] = await _frame_depth(f)
    frames.sort(key=lambda f: depths[f])
    index_of: dict[Any, int] = {}
    out: list[FrameSnapshot] = []
    for f in frames:
        if depths[f] > max_depth or len(out) >= int(config.get("audit.max_frames", 40)):
            continue
        parent = f.parent_frame
        if parent is not None and parent not in index_of:
            continue  # 상위 프레임을 분석하지 못했으면 경로를 만들 수 없음
        prefix = ""
        iframe_idx = None
        if parent is not None:
            try:
                el = await f.frame_element()
                info = await el.evaluate(IFRAME_INFO_JS)
            except Exception as exc:
                log.debug("iframe 정보 실패: %s", exc)
                continue
            iframe_idx = info.get("idx") if isinstance(info.get("idx"), int) and info.get("idx") >= 0 else None
            abs_src = info.get("abs") or ""
            tag = info.get("tag") or "iframe"
            if abs_src and not abs_src.startswith(("about:", "javascript:", "data:")) and not info.get("srcdoc") \
                    and int(info.get("dup") or 1) <= 1:
                step = f'{tag}[src="{_attr_value(abs_src)}"]'
            else:
                # src 가 없거나(srcdoc) 같은 주소 iframe 이 여러 개면 문서 안 고유 선택자로 지정
                step = info.get("sel") or tag
            prefix = out[index_of[parent]].prefix + step + " >>> "
        try:
            data = await asyncio.wait_for(f.evaluate(js, opts), timeout=float(config.get("audit.extract_timeout_sec", 20)))
        except Exception as exc:
            log.debug("프레임 추출 실패 %s: %s", f.url, exc)
            continue
        if not data or not data.get("ok"):
            continue
        fs = frame_from_js(len(out), data, prefix, depths[f])
        fs.parent = index_of.get(parent) if parent is not None else None
        fs.iframe_element = iframe_idx
        fs.selector_resolver = None
        index_of[f] = len(out)
        out.append(fs)
        fs._pw_frame = f  # type: ignore[attr-defined]
    return out


def frame_from_js(index: int, data: dict[str, Any], prefix: str, depth: int) -> FrameSnapshot:
    fs = FrameSnapshot(index=index, url=strip_fragment(data.get("url") or ""), prefix=prefix, depth=depth,
                       title=data.get("title") or "")
    for r in data.get("elements") or []:
        try:
            rec = element_from_js(r)
        except (KeyError, TypeError, ValueError):
            continue
        fs.elements[rec.i] = rec
    for key in ("links", "images", "iframes", "comments", "pseudo", "attrs", "meta", "scripts", "noscript"):
        setattr(fs, key, list(data.get(key) or []))
    fs.parents = [int(p) if p is not None else -1 for p in (data.get("parents") or [])]
    fs.tags = [str(t) for t in (data.get("tags") or [])]
    if data.get("newIdx") is not None:
        fs.new_elements = {int(i) for i in data.get("newIdx") or []}
    fs.truncated = bool(data.get("truncated"))
    fs.extract_ms = int(data.get("ms") or 0)
    return fs


async def occluded_elements(frame: FrameSnapshot, ids: list[int]) -> dict[int, str]:
    """다른 요소 뒤에 가려진 글 요소 → {요소 인덱스: 가린 요소 선택자}."""
    pw_frame = getattr(frame, "_pw_frame", None)
    if pw_frame is None or not ids:
        return {}
    try:
        res = await pw_frame.evaluate(OCCLUDE_JS, ids)
    except Exception as exc:
        log.debug("겹침 확인 실패: %s", exc)
        return {}
    return {int(k): str(v) for k, v in (res or {}).items() if v}


async def resolve_selectors(frame: FrameSnapshot, ids: list[int]) -> dict[int, str]:
    pw_frame = getattr(frame, "_pw_frame", None)
    if pw_frame is None or not ids:
        return {}
    try:
        res = await asyncio.wait_for(pw_frame.evaluate(SELECTORS_JS, ids), timeout=10)
    except Exception as exc:
        log.debug("선택자 계산 실패: %s", exc)
        return {}
    return {int(k): str(v) for k, v in (res or {}).items() if v}


def content_hash(snap: PageSnapshot) -> str:
    h = hashlib.sha1()
    for f in snap.frames:
        h.update(f.prefix.encode("utf-8", "ignore"))
        for rec in f.elements.values():
            if rec.has_text:
                h.update(rec.own.encode("utf-8", "ignore"))
                h.update(json.dumps([[x.technique, x.reason] for x in rec.hide], ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


def release_frames(snap: PageSnapshot) -> None:
    for f in snap.frames:
        if hasattr(f, "_pw_frame"):
            try:
                delattr(f, "_pw_frame")
            except AttributeError:
                pass


def browser_diagnose(config: Any) -> dict[str, Any]:
    """설정 화면/진단용: 실제로 브라우저를 띄워 확인."""

    async def run() -> dict[str, Any]:
        s = BrowserSession(config)
        t0 = time.monotonic()
        try:
            await s.start()
            page = await s.new_page()
            await page.set_content("<p style='color:#fff'>test</p>")
            data = await page.evaluate(extract_js(), {})
            ok = bool(data.get("ok"))
            return {"ok": ok, "browser": s.label, "version": s.version, "elapsed_sec": round(time.monotonic() - t0, 2)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:500]}
        finally:
            await s.close()

    return asyncio.run(run())


def installed_browser_label(config: Any) -> str:
    cands = find_browser_candidates(config)
    return ", ".join(c["label"] for c in cands[:3])


def default_viewport() -> list[int]:
    return [1920, 1080]


def _unused() -> Path:  # pragma: no cover - PyInstaller 가 모듈을 수집하도록
    return Path(".")


def _guard(found: list[str], state: dict[str, bool]) -> Any:
    """클릭하는 동안의 요청 처리: 페이지 이동은 주소만 기록하고 막음, 상태를 바꿀 수 있는 요청 차단.

    state["post_xhr"] 가 참이면 목록·댓글을 불러오는 POST 방식 AJAX(XHR/fetch)는 허용 (더보기·페이지 번호 버튼).
    """

    async def handler(route: Any, request: Any) -> None:
        try:
            if request.is_navigation_request():
                if request.method == "GET":
                    found.append(request.url)
                elif request.method == "POST":
                    ctype = (request.headers or {}).get("content-type", "")
                    data = request.post_data or ""
                    if "x-www-form-urlencoded" in ctype and len(data) < 2000:
                        found.append("ngpost:" + request.url + ("&" if "?" in request.url else "?") + data)
                # 204 응답이면 브라우저가 지금 페이지에 그대로 머묾 (abort 는 오류 화면으로 바뀜)
                await route.fulfill(status=204, body="")
            elif request.method != "GET" and not (state.get("post_xhr") and request.resource_type in ("xhr", "fetch")):
                await route.abort()  # 추천·신고 같은 상태 변경 요청 차단
            else:
                await route.continue_()
        except Exception:
            pass

    return handler


def _harvested_urls(data: dict[str, Any] | None, base: str) -> list[str]:
    from .urls import urls_from_script

    out: list[str] = []
    if not data:
        return out
    out.extend(str(u) for u in data.get("links") or [])
    out.extend(str(u) for u in data.get("opened") or [])
    for code in data.get("codes") or []:
        out.extend(urls_from_script(str(code), data.get("url") or base))
    return out


# POST 이동을 GET 으로 바꿔 방문할 때 건너뛰는 주소 (상태를 바꾸는 요청일 수 있음)
_STATEFUL_PATH_RE = re.compile(r"(insert|update|delete|remove|regist|save|modify|write|recommend|vote|logout|login|"
                               r"join|apply|order|pay|upload)", re.I)


def _clean_urls(urls: list[str]) -> list[str]:
    out = []
    for u in urls:
        if u and u.startswith("ngpost:"):
            # POST 로만 이동하는 게시글: 폼 값을 붙인 GET 주소로 방문 (대부분의 전자정부 게시판은 GET 도 받음)
            u = u[len("ngpost:"):]
            if _STATEFUL_PATH_RE.search(urlsplit(u).path):
                continue
        if u and not u.lower().startswith(("javascript:", "about:", "data:", "blob:")):
            out.append(u)
    return out


async def discover_js_links(page: Any, config: Any, clicked: set[str]) -> list[str]:
    """스크립트 링크·페이지 번호 버튼을 눌러 이동하려는 주소와 새로 생긴 링크만 알아내고
    실제 이동·상태 변경 요청은 막음."""
    if not config.get("audit.click_discovery", True):
        return []
    max_clicks = int(config.get("audit.max_clicks_per_page", 30))
    try:
        cands = await page.evaluate(DISCOVER_JS, {"bad": _CLICK_BAD, "more": MORE_TEXT_RE, "moreSkip": MORE_SKIP_RE,
                                                  "global": GLOBAL_AREA_SEL, "page": PAGE_TEXT_RE,
                                                  "max": max_clicks, "skip": list(clicked)[:3000]})
    except Exception:
        return []
    if not cands:
        return []
    found: list[str] = []
    state = {"post_xhr": False}
    handler = _guard(found, state)
    try:
        await page.route("**/*", handler)
    except Exception:
        return []
    harvested: dict[str, Any] | None = None
    try:
        try:
            await page.evaluate(HARVEST_START_JS)
        except Exception:
            pass
        for c in cands:
            clicked.add(c["code"])
            if c.get("kind") == "ui" and not state["post_xhr"]:
                await asyncio.sleep(0.15)  # 앞선 onclick 클릭의 요청이 끝난 뒤부터 AJAX POST 허용
                state["post_xhr"] = True
            try:
                await page.evaluate(CLICK_JS, c["k"])
            except Exception:
                pass
            await asyncio.sleep(0.05 if c.get("kind") == "ui" else 0.02)
        # AJAX 로 목록을 불러오는 경우 응답이 올 때까지 (주소 없는 버튼을 눌렀으면 요청 시작을 조금 더 기다림)
        ui = any(c.get("kind") == "ui" for c in cands)
        await _after_click(page, int(float(config.get("audit.idle_ms", 200))), 3000, 600 if ui else 250)
        try:
            harvested = await page.evaluate(HARVEST_END_JS)
        except Exception:
            try:
                found.extend(await page.evaluate("() => window.__ngOpened || []"))
            except Exception:
                pass
    finally:
        try:
            await page.unroute("**/*", handler)
        except Exception:
            pass
    return _clean_urls(found + _harvested_urls(harvested, page.url))


async def relocate_selectors(page: Any, items: list[tuple[Any, int, str]]) -> dict[Any, str]:
    """items: [(키, 처음 분석 때 요소 인덱스, 선택자)] → {키: 지금 화면에서 그 요소만 가리키는 새 선택자}"""
    if not items:
        return {}
    try:
        res = await page.evaluate(RELOCATE_JS, [[str(k), int(i), str(sel)] for k, i, sel in items])
    except Exception as exc:
        log.debug("선택자 재확인 실패: %s", exc)
        return {}
    keys = {str(k): k for k, _, _ in items}
    return {keys[k]: str(v) for k, v in (res or {}).items() if k in keys and v}


async def expand_more(page: Any, config: Any) -> dict[str, Any] | None:
    """'더보기'·'이전 댓글' 버튼을 눌러 같은 페이지에 덧붙는 댓글·목록을 불러옴.

    이미 분석한 요소는 그대로 두고 새로 생긴 요소만 다시 분석할 수 있도록, 누르기 전 요소를 기억해 둡니다.
    결과: {clicks, added, removed, url, links} (누를 버튼이 없으면 None)
    """
    if not config.get("audit.expand_more", True):
        return None
    max_clicks = int(config.get("audit.max_more_clicks", 5))
    if max_clicks <= 0:
        return None
    opts = {"bad": _CLICK_BAD, "more": MORE_TEXT_RE, "skip": MORE_SKIP_RE, "global": GLOBAL_AREA_SEL}
    try:
        cands = await page.evaluate(MORE_FIND_JS, opts)
    except Exception:
        return None
    if not cands:
        return None
    found: list[str] = []
    handler = _guard(found, {"post_xhr": True})
    try:
        await page.route("**/*", handler)
    except Exception:
        return None
    idle = int(float(config.get("audit.idle_ms", 200)))
    clicks = 0
    stale = 0
    harvested: dict[str, Any] | None = None
    stats: dict[str, Any] = {}
    try:
        await page.evaluate(HARVEST_START_JS)
        while cands and clicks < max_clicks and stale < 3:
            before = await page.evaluate(_COUNT_JS)
            await page.evaluate(MORE_CLICK_JS, cands[0]["k"])
            clicks += 1
            await _after_click(page, idle, 4000, 700, inflight_max_ms=10000)
            if await page.evaluate(_COUNT_JS) > before:
                # 요소가 늘었으면(댓글·목록이 붙음) 같은 버튼을 다시 눌러 다음 쪽도 불러옴
                stale = 0
                await page.evaluate(MORE_AGAIN_JS)
            else:
                stale += 1  # 메뉴 펼치기 같은 버튼은 한 번만 누름
            cands = await page.evaluate(MORE_FIND_JS, opts)
        harvested = await page.evaluate(HARVEST_END_JS)
        stats = await page.evaluate(MORE_STATS_JS)
    except Exception as exc:
        log.debug("더보기 불러오기 실패 %s: %s", page.url, exc)
    finally:
        try:
            await page.unroute("**/*", handler)
        except Exception:
            pass
    if not clicks:
        return None
    return {
        "clicks": clicks,
        "added": int(stats.get("added") or 0),
        "removed": int(stats.get("removed") or 0),
        "url": (harvested or {}).get("url") or page.url,
        "links": _clean_urls(found + _harvested_urls(harvested, page.url)),
    }
