/*
 * NuriGuard 페이지(프레임) 요소 추출기.
 *
 * 브라우저 안(각 프레임)에서 실행되어, 텍스트를 가진 요소마다
 *  - 원문 텍스트(직접 텍스트 / 하위 전체 텍스트)
 *  - 실제 계산된 스타일로 판정한 은닉 정보 [기법, 사유, 기법이 적용된 요소]
 *  - 고유 CSS 선택자
 * 를 계산해 돌려줍니다. 링크·이미지·주석·iframe·CSS 생성 텍스트·속성 텍스트도 함께 수집합니다.
 *
 * 반환값은 JSON 으로 직렬화 가능한 객체이며, 이후 추가 선택자 요청을 위해
 * window.__ngx 에 요소 목록과 선택자 함수를 남겨 둡니다.
 */
(opts) => {
  opts = opts || {};
  const T0 = performance.now();
  const d = document, w = window, root = d.documentElement;
  if (!root) return { ok: false, error: 'no document' };
  const body = d.body;
  const MAXE = opts.maxElements || 8000;
  const OWN_MAX = opts.ownMax || 1000;
  const TXT_MAX = opts.textMax || 3000;
  const OPACITY_MIN = opts.opacityMin == null ? 0.1 : opts.opacityMin;
  const CONTRAST_MAX = opts.contrastMax == null ? 1.15 : opts.contrastMax;
  const LOWCON_MAX = opts.lowContrastMax == null ? 1.4 : opts.lowContrastMax;
  const VIS_AS = (opts.visibilityAs || 'TRANSPARENT').toUpperCase();
  const vw = w.innerWidth || 1920, vh = w.innerHeight || 1080;
  // 문서(프레임) 자체가 그려지는지 - 숨긴 iframe 안 문서는 전체가 안 그려지므로 요소별 '그려지지 않음' 안전망을 쓰지 않음
  // (iframe 이 숨겨진 것은 iframe 요소 쪽에서 판정)
  let frameRendered = w.innerWidth > 0 && w.innerHeight > 0;
  try { if (frameRendered && typeof root.checkVisibility === 'function') frameRendered = root.checkVisibility(); } catch (e) { /* ignore */ }
  const sx = w.scrollX || 0, sy = w.scrollY || 0;
  const docW = Math.max(root.scrollWidth || 0, body ? body.scrollWidth : 0, vw);
  const docH = Math.max(root.scrollHeight || 0, body ? body.scrollHeight : 0, vh);
  // svg 는 들어가서 <text> 를 분석하고, 그려지지 않는 SVG 요소(제목·설명·정의·기호·그라데이션 등)만 건너뜀
  // (canvas·video·audio 안의 대체 내용은 분석해서 '그려지지 않음'으로 판정)
  const SKIP = new Set(['script', 'style', 'noscript', 'template', 'head', 'math',
    'object', 'embed', 'iframe', 'frame', 'frameset', 'source', 'track', 'param',
    'title', 'desc', 'metadata', 'defs', 'symbol', 'clipPath', 'clippath', 'mask', 'pattern', 'marker',
    'linearGradient', 'lineargradient', 'radialGradient', 'radialgradient', 'filter']);
  const isSvgEl = (el) => typeof SVGElement !== 'undefined' && el instanceof SVGElement;
  // 의심 문자: 악센트 라틴/체로키·리수/키릴/그리스/전각·반각/한글 자모/수학 영숫자/원문자/폭 0·방향 제어/결합 부호/소형 대문자 등
  const SUSP = new RegExp("[\\u00c0-\\u024f\\u1e00-\\u1eff\\u13a0-\\u13ff\\uab70-\\uabbf\\ua4d0-\\ua4ff\\u0300-\\u036f\\u0370-\\u03ff\\u0400-\\u052f\\u1100-\\u11ff\\u1d00-\\u1dbf\\u2000-\\u200f\\u2028-\\u202f\\u205f-\\u206f\\u2070-\\u209f\\u2100-\\u218f\\u2460-\\u24ff\\u2e80-\\u2eff\\u3000\\u3130-\\u318f\\u3200-\\u32ff\\ua960-\\ua97f\\ud7b0-\\ud7ff\\ufe00-\\ufe0f\\ufe30-\\ufe4f\\ufeff\\uff00-\\uffef\\u00ad]|\\ud835[\\udc00-\\udfff]|\\ud83c[\\udd00-\\uddff]|[a-z][0-9]+[a-z]", "i");
  const clean = (s) => (s || '').replace(/[ \t\n\r\f]+/g, ' ').trim();

  // ---------------------------------------------------------------- 캐시
  const csMap = new Map();
  const cs = (el) => { let c = csMap.get(el); if (!c) { c = w.getComputedStyle(el); csMap.set(el, c); } return c; };
  const rectMap = new Map();
  const rectOf = (el) => {
    let r = rectMap.get(el);
    if (!r) { const b = el.getBoundingClientRect(); r = [b.left + sx, b.top + sy, b.width, b.height]; rectMap.set(el, r); }
    return r;
  };

  // ---------------------------------------------------------------- 요소 목록 (인덱스)
  const elems = [];
  const index = new Map();
  const recs = new Map();
  const reg = (el) => {
    let i = index.get(el);
    if (i === undefined) { i = elems.length; elems.push(el); index.set(el, i); }
    return i;
  };

  // ---------------------------------------------------------------- 선택자
  const esc = (s) => (w.CSS && CSS.escape) ? CSS.escape(s) : String(s).replace(/([^\w-])/g, '\\$1');
  const stableId = (id) => !!id && id.length <= 80 && !/[:\s]/.test(id) &&
    !/^[0-9a-f]{8}-[0-9a-f]{4}-/i.test(id) && !/^(ember|yui_|ext-gen|react-|radix-|headlessui-)/i.test(id) &&
    !/[0-9a-f]{12,}/i.test(id);
  const uniq = (sel, el) => { try { const r = d.querySelectorAll(sel); return r.length === 1 && r[0] === el; } catch (e) { return false; } };
  const stepMap = new Map();
  const stepOf = (el) => {
    let s = stepMap.get(el);
    if (s !== undefined) return s;
    const tag = el.localName;
    const classes = Array.from(el.classList || []).filter((c) => c && c.trim());
    s = tag + classes.map((c) => '.' + esc(c)).join('');
    const p = el.parentElement;
    if (p) {
      const same = Array.from(p.children).filter((x) => x.localName === tag);
      const pos = same.indexOf(el) + 1;
      if (!classes.length) {
        s += ':nth-of-type(' + pos + ')';
      } else if (same.filter((x) => classes.every((c) => x.classList.contains(c))).length > 1) {
        s += ':nth-of-type(' + pos + ')';
      }
    }
    stepMap.set(el, s);
    return s;
  };
  const fullPath = (el) => {
    const parts = [];
    for (let cur = el; cur && cur.nodeType === 1 && cur !== root; cur = cur.parentElement) {
      if (cur === body) { parts.unshift('body'); break; }
      const p = cur.parentElement;
      const pos = p ? Array.from(p.children).filter((x) => x.localName === cur.localName).indexOf(cur) + 1 : 1;
      parts.unshift(cur.localName + ':nth-of-type(' + pos + ')');
    }
    return parts.join(' > ');
  };
  const selMap = new Map();
  const selectorFor = (el) => {
    if (!el || el.nodeType !== 1) return '';
    let cached = selMap.get(el);
    if (cached !== undefined) return cached;
    let result = '';
    if (el === body) result = 'body';
    else if (el === root) result = 'html';
    else {
      const chain = []; // 위 → 아래 : {s, desc}
      let pendingDesc = false;
      let cur = el;
      for (let depth = 0; cur && cur.nodeType === 1 && depth < 60; depth++, cur = cur.parentElement) {
        if (cur === root) break;
        if (cur === body) {
          const s = 'body' + (pendingDesc ? ' ' : ' > ') + join(chain);
          if (uniq(s, el)) result = s;
          break;
        }
        const tag = cur.localName;
        // 브라우저가 자동으로 넣는 tbody/thead/tfoot 는 건너뛰고 후손 결합자(공백)로 연결
        if (depth > 0 && (tag === 'tbody' || tag === 'thead' || tag === 'tfoot') && !cur.id && !(cur.classList && cur.classList.length)) {
          pendingDesc = true;
          continue;
        }
        let s;
        let anchored = false;
        if (cur.id && stableId(cur.id) && d.querySelectorAll('#' + esc(cur.id)).length === 1) {
          s = tag + '#' + esc(cur.id);
          anchored = true;
        } else {
          s = stepOf(cur);
        }
        chain.unshift({ s: s, desc: pendingDesc });
        pendingDesc = false;
        const sel = join(chain);
        if (uniq(sel, el) && chain.length > 1 && !anchored && !(cur.classList && cur.classList.length)) {
          const anc = anchorAbove(cur, chain);
          if (anc && uniq(anc, el)) { result = anc; break; }
        }
        if (uniq(sel, el)) {
          // 한 단계만으로 유일하면 부모에 클래스/ID 가 있을 때 부모를 붙여 가독성 확보 (예: div.wrap > span.x)
          if (chain.length === 1 && !anchored && cur.parentElement && cur.parentElement !== body && cur.parentElement !== root) {
            const par = cur.parentElement;
            const ptag = par.localName;
            if ((par.classList && par.classList.length) || (par.id && stableId(par.id))) {
              let ps;
              if (par.id && stableId(par.id) && d.querySelectorAll('#' + esc(par.id)).length === 1) ps = ptag + '#' + esc(par.id);
              else ps = stepOf(par);
              if (!(ptag === 'tbody' || ptag === 'thead' || ptag === 'tfoot')) {
                const sel2 = ps + ' > ' + sel;
                if (uniq(sel2, el)) { result = sel2; break; }
              }
            }
          }
          result = sel;
          break;
        }
      }
      if (!result) result = fullPath(el);
    }
    selMap.set(el, result);
    return result;
    // cur 위쪽 3단계 안에서 클래스/ID 가 있는 조상을 찾아 선택자 앞에 붙임
    function anchorAbove(top, ch) {
      const extra = [];
      let pend = false;
      let a = top.parentElement;
      for (let k = 0; a && a !== body && a !== root && k < 4; k++, a = a.parentElement) {
        const t = a.localName;
        if ((t === 'tbody' || t === 'thead' || t === 'tfoot') && !a.id && !(a.classList && a.classList.length)) { pend = true; continue; }
        let s2;
        if (a.id && stableId(a.id) && d.querySelectorAll('#' + esc(a.id)).length === 1) s2 = t + '#' + esc(a.id);
        else s2 = stepOf(a);
        extra.unshift({ s: s2, desc: pend });
        pend = false;
        if ((a.classList && a.classList.length) || (a.id && stableId(a.id))) return join(extra.concat(ch));
      }
      return '';
    }
    function join(ch) {
      let out = '';
      for (let i = 0; i < ch.length; i++) {
        if (i > 0) out += ch[i - 1].desc ? ' ' : ' > ';
        out += ch[i].s;
      }
      return out;
    }
  };

  // ---------------------------------------------------------------- 색상
  const parseColor = (s) => {
    if (!s) return null;
    if (s === 'transparent') return [0, 0, 0, 0];
    let m = s.match(/^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)$/);
    if (m) {
      let a = m[4] === undefined ? 1 : (m[4].endsWith('%') ? parseFloat(m[4]) / 100 : parseFloat(m[4]));
      return [parseFloat(m[1]), parseFloat(m[2]), parseFloat(m[3]), a];
    }
    m = s.match(/^(lab|lch|oklab|oklch|color)\(\s*([^()]*)\)$/);
    return m ? modernColor(m[1], m[2]) : null;
  };
  // lab()·lch()·oklab()·oklch()·color(srgb|display-p3|…) → sRGB (계산값이 이 형식으로 나오는 최신 색 표기, 범위 밖은 자름)
  const mul3 = (m, v) => m.map((r) => r[0] * v[0] + r[1] * v[1] + r[2] * v[2]);
  const XYZ65_LIN = [[3.2409699419045226, -1.537383177570094, -0.4986107602930034], [-0.9692436362808796, 1.8759675015077202, 0.04155505740717559], [0.05563007969699366, -0.20397695888897652, 1.0569715142428786]];
  const D50_D65 = [[0.9554734527042182, -0.023098536874261423, 0.0632593086610217], [-0.028369706963208136, 1.0099954580058226, 0.021041398966943008], [0.012314001688319899, -0.020507696433477912, 1.3303659366080753]];
  const P3_XYZ65 = [[0.4865709486482162, 0.26566769316909306, 0.1982172852343625], [0.2289745640697488, 0.6917385218365064, 0.079286914093745], [0, 0.04511338185890264, 1.043944368900976]];
  const encode = (lin) => lin.map((x) => { const a = Math.abs(x); const y = a <= 0.0031308 ? 12.92 * a : 1.055 * Math.pow(a, 1 / 2.4) - 0.055; return 255 * Math.min(1, Math.max(0, x < 0 ? -y : y)); });
  const decode = (c) => { const a = Math.abs(c); const y = a <= 0.04045 ? a / 12.92 : Math.pow((a + 0.055) / 1.055, 2.4); return c < 0 ? -y : y; };
  const modernColor = (fn, body) => {
    const [main, alphaS] = body.split('/');
    let toks = main.trim().split(/\s+/);
    let space = '';
    if (fn === 'color') { space = toks[0]; toks = toks.slice(1); }
    if (toks.length !== 3) return null;
    const num = (t, pct) => {
      t = (t || '').trim();
      if (t === 'none') return 0;
      if (t.endsWith('%')) return parseFloat(t) / 100 * pct;
      const u = t.match(/^(-?[\d.e+-]+)(deg|grad|rad|turn)$/);
      if (u) return parseFloat(u[1]) * ({ deg: 1, grad: 0.9, rad: 180 / Math.PI, turn: 360 })[u[2]];
      return parseFloat(t);
    };
    const alpha = alphaS === undefined ? 1 : num(alphaS, 1);
    let rgb;
    if (fn === 'lab' || fn === 'lch') {
      const L = num(toks[0], 100);
      let a, b;
      if (fn === 'lab') { a = num(toks[1], 125); b = num(toks[2], 125); } else { const C = num(toks[1], 150), h = num(toks[2], 1) * Math.PI / 180; a = C * Math.cos(h); b = C * Math.sin(h); }
      const k = 24389 / 27, e = 216 / 24389, fy = (L + 16) / 116, fx = fy + a / 500, fz = fy - b / 200;
      const xr = fx ** 3 > e ? fx ** 3 : (116 * fx - 16) / k, yr = L > k * e ? fy ** 3 : L / k, zr = fz ** 3 > e ? fz ** 3 : (116 * fz - 16) / k;
      rgb = encode(mul3(XYZ65_LIN, mul3(D50_D65, [xr * 0.3457 / 0.3585, yr, zr * (1 - 0.3457 - 0.3585) / 0.3585])));
    } else if (fn === 'oklab' || fn === 'oklch') {
      const L = num(toks[0], 1);
      let a, b;
      if (fn === 'oklab') { a = num(toks[1], 0.4); b = num(toks[2], 0.4); } else { const C = num(toks[1], 0.4), h = num(toks[2], 1) * Math.PI / 180; a = C * Math.cos(h); b = C * Math.sin(h); }
      const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3, m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3, s2 = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3;
      rgb = encode([4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s2, -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s2, -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s2]);
    } else {
      const v = toks.map((t) => num(t, 1));
      if (space === 'srgb-linear') rgb = encode(v);
      else if (space === 'display-p3') rgb = encode(mul3(XYZ65_LIN, mul3(P3_XYZ65, v.map(decode))));
      else if (space === 'xyz' || space === 'xyz-d65') rgb = encode(mul3(XYZ65_LIN, v));
      else if (space === 'xyz-d50') rgb = encode(mul3(XYZ65_LIN, mul3(D50_D65, v)));
      else rgb = v.map((x) => 255 * Math.min(1, Math.max(0, x)));   // srgb (그 밖의 색 공간은 sRGB 로 어림)
    }
    if (rgb.some((x) => isNaN(x)) || isNaN(alpha)) return null;
    return [rgb[0], rgb[1], rgb[2], Math.min(1, Math.max(0, alpha))];
  };
  const over = (fg, bg) => {
    const a = fg[3] + bg[3] * (1 - fg[3]);
    if (a <= 0) return [0, 0, 0, 0];
    return [0, 1, 2].map((k) => (fg[k] * fg[3] + bg[k] * bg[3] * (1 - fg[3])) / a).concat([a]);
  };
  const lum = (c) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);
  };
  const contrast = (a, b) => { const la = lum(a), lb = lum(b); return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05); };
  // 그라데이션의 색 목록 (url() 이미지가 섞였으면 null)
  const gradientColors = (img) => {
    if (!img || img === 'none' || /url\(/i.test(img) || !/gradient\(/i.test(img)) return null;
    const cols = (img.match(/(?:rgba?|lab|lch|oklab|oklch|color)\([^)]*\)|transparent/g) || []).map(parseColor).filter(Boolean);
    return cols.length ? cols : null;
  };
  const solidGradient = (img) => {
    const cols = gradientColors(img);
    if (!cols) return null;
    const c0 = cols[0];
    for (const k of cols) if (Math.max(Math.abs(k[0] - c0[0]), Math.abs(k[1] - c0[1]), Math.abs(k[2] - c0[2]), Math.abs(k[3] - c0[3]) * 255) > 8) return null;
    return c0;
  };
  const bgMap = new Map();
  // 요소 뒤의 실제 배경색 (배경 이미지가 있으면 unknown)
  const effectiveBg = (el) => {
    let r = bgMap.get(el);
    if (r) return r;
    const layers = [];
    let unknown = false, origin = null;
    for (let a = el; a && a.nodeType === 1; a = a.parentElement) {
      const c = cs(a);
      if (c.backgroundImage && c.backgroundImage !== 'none') {
        // 한 가지 색만 쓴 그라데이션(linear-gradient(#fff,#fff) 등)은 그 색의 배경과 같음
        const g = solidGradient(c.backgroundImage);
        if (!g) { unknown = true; origin = origin || a; break; }
        layers.push(g); if (!origin) origin = a;
        if (g[3] >= 0.99) break;
        continue;
      }
      const bc = parseColor(c.backgroundColor);
      if (bc && bc[3] > 0) { layers.push(bc); if (!origin) origin = a; if (bc[3] >= 0.99) break; }
    }
    let base = [255, 255, 255, 1];
    for (let i = layers.length - 1; i >= 0; i--) base = over(layers[i], base);
    r = { c: base, unknown: unknown, origin: origin || root };
    bgMap.set(el, r);
    return r;
  };
  // 같은 계산값이 이어지는 가장 위 조상 (해당 속성이 지정된 요소)
  const runTop = (el, prop, val) => {
    let o = el;
    for (let a = el.parentElement; a && a !== root && a !== body; a = a.parentElement) {
      if (cs(a)[prop] === val) o = a; else break;
    }
    return o;
  };
  const deeper = (a, b) => (a === b ? a : (a.contains(b) ? b : a));

  // ---------------------------------------------------------------- 은닉 판정 (메모이즈)
  const dnMap = new Map();
  const displayNoneOrigin = (el) => {
    if (!el || el.nodeType !== 1 || el === root) return null;
    if (dnMap.has(el)) return dnMap.get(el);
    const own = cs(el).display === 'none' ? el : null;
    // 가장 안쪽(요소에 가까운) display:none 을 우선
    const r = own || displayNoneOrigin(el.parentElement);
    dnMap.set(el, r);
    return r;
  };
  const opMap = new Map();
  const opacityOrigin = (el) => {
    if (!el || el.nodeType !== 1 || el === root) return null;
    if (opMap.has(el)) return opMap.get(el);
    const c = cs(el);
    let op = parseFloat(c.opacity);
    const fm = (c.filter || '').match(/opacity\(\s*([\d.]+)(%?)\s*\)/);
    if (fm) op = Math.min(op, fm[2] ? parseFloat(fm[1]) / 100 : parseFloat(fm[1]));
    const r = (!isNaN(op) && op < OPACITY_MIN) ? el : opacityOrigin(el.parentElement);
    opMap.set(el, r);
    return r;
  };
  const clipMap = new Map();
  const isClipHidden = (c) => {
    const clip = c.clip || '';
    if (/^rect\(/.test(clip) && (c.position === 'absolute' || c.position === 'fixed')) {
      const n = (clip.match(/-?[\d.]+px/g) || []).map(parseFloat);
      if (n.length === 4 && (n[2] - n[0] <= 1 || n[1] - n[3] <= 1)) return 'clip:' + clip;
    }
    const cp = c.clipPath || '';
    if (/inset\(\s*(50|100)%/.test(cp) || /circle\(\s*0(px)?[\s)]/.test(cp) || /^polygon\((\s*0(px)?\s+0(px)?\s*,?)+\)$/.test(cp)) return 'clip-path:' + cp;
    return '';
  };
  // 크기 0~1px 상자 + overflow 숨김, clip, clip-path, transform scale(0) 등으로 잘려 안 보이는 경우
  const clipOrigin = (el) => {
    if (!el || el.nodeType !== 1 || el === root || el === body) return null;
    if (clipMap.has(el)) return clipMap.get(el);
    const c = cs(el);
    let why = isClipHidden(c);
    if (!why && c.display !== 'inline' && c.display !== 'contents') {
      const r = rectOf(el);
      const ov = (c.overflowX !== 'visible' || c.overflowY !== 'visible');
      if (ov && (r[2] <= 1.5 || r[3] <= 1.5)) why = 'size:' + Math.round(r[2]) + 'x' + Math.round(r[3]) + ';overflow:hidden';
      else if (c.transform && c.transform !== 'none') {
        // 가로·세로 축의 길이로 판단 (rotate(90deg) 처럼 돌리기만 한 것은 납작해진 것이 아님)
        const m = c.transform.match(/^matrix(3d)?\(([^)]+)\)$/);
        if (m) {
          const v = m[2].split(',').map(parseFloat);
          const sx = m[1] ? Math.hypot(v[0], v[1]) : Math.hypot(v[0], v[1]);
          const sy = m[1] ? Math.hypot(v[4], v[5]) : Math.hypot(v[2], v[3]);
          if (sx < 0.02 || sy < 0.02) why = 'transform:' + c.transform;
        }
      }
      if (!why && c.scale && c.scale !== 'none') {
        const v = c.scale.split(/\s+/).map(parseFloat);
        if (v.length && (Math.abs(v[0]) < 0.02 || Math.abs(v.length > 1 ? v[1] : v[0]) < 0.02)) why = 'scale:' + c.scale;
      }
    }
    const res = why ? [el, why] : clipOrigin(el.parentElement);
    clipMap.set(el, res);
    return res;
  };
  // 겹친 투명도: 조상들의 opacity 를 곱한 값이 기준 미만이 되는 첫 요소 (0.3 안의 0.3 = 0.09)
  const opOf = (e) => {
    const ce = cs(e);
    let o = parseFloat(ce.opacity);
    const fm = (ce.filter || '').match(/opacity\(\s*([\d.]+)(%?)\s*\)/);
    if (fm) o = Math.min(isNaN(o) ? 1 : o, fm[2] ? parseFloat(fm[1]) / 100 : parseFloat(fm[1]));
    return isNaN(o) ? 1 : o;
  };
  const stackedOpacityOrigin = (el) => {
    const chain = [];
    for (let a = el; a && a.nodeType === 1 && a !== root; a = a.parentElement) if (opOf(a) < 0.999) chain.unshift(a);
    if (chain.length < 2) return null;
    let p = 1;
    for (const e of chain) { p *= opOf(e); if (p < OPACITY_MIN) return [e, p]; }
    return null;
  };
  // 마스크 이미지가 완전히 투명한 그라데이션 (mask-image:linear-gradient(transparent,transparent))
  const maskMap = new Map();
  const maskOrigin = (el) => {
    if (!el || el.nodeType !== 1 || el === root) return null;
    if (maskMap.has(el)) return maskMap.get(el);
    const ce = cs(el);
    const img = ce.maskImage || ce.webkitMaskImage || '';
    const cols = gradientColors(img);
    const r = (cols && cols.every((k) => k[3] <= 0.05)) ? el : maskOrigin(el.parentElement);
    maskMap.set(el, r);
    return r;
  };
  // 변형(transform·scale·rotate·원근)으로 그려지는 크기가 0 이 된 가장 바깥 요소 (배치 크기는 그대로)
  const collapseMap = new Map();
  const collapsed = (e) => {
    if (collapseMap.has(e)) return collapseMap.get(e);
    let r = false;
    if (!isSvgEl(e) && e.offsetWidth >= 2 && e.offsetHeight >= 2) {
      const b = e.getBoundingClientRect();
      r = b.width < 0.5 || b.height < 0.5;
    }
    collapseMap.set(e, r);
    return r;
  };
  const collapseOrigin = (el) => {
    let o = null;
    for (let a = el; a && a.nodeType === 1 && a !== root && a !== body; a = a.parentElement) {
      if (collapsed(a)) o = a; else if (o) break;
    }
    return o;
  };
  // 잘림이 이 요소에 미치는지: absolute·fixed 로 기준 상자가 잘림 상자 바깥이면 잘리지 않고 보임
  const isContainingBlock = (e) => { const ce = cs(e); return ce.position !== 'static' || (ce.transform && ce.transform !== 'none'); };
  const escapesClip = (el, clipper) => {
    let e = el;
    while (e && e !== clipper) {
      const p = cs(e).position;
      if (p === 'fixed') return true;
      if (p === 'absolute') {
        // 기준 상자: 가장 가까운 위치 지정(또는 transform) 조상. 잘림 상자 바깥(또는 없음 = 문서)이면 잘리지 않음
        let cb = e.parentElement;
        while (cb && !isContainingBlock(cb)) cb = cb.parentElement;
        if (!cb || !(cb === clipper || clipper.contains(cb))) return true;
        e = cb;
        continue;
      }
      e = e.parentElement;
    }
    return false;
  };
  const FAR_RIGHT = Math.max(vw, 1280) + 1000;
  const offRect = (r) => (r[0] + r[2] <= 0 || r[1] + r[3] <= 0 || r[0] >= docW || r[1] >= docH || r[0] >= FAR_RIGHT);
  // 화면(뷰포트)에 고정된 요소: 가장 가까운 position:fixed 조상(또는 자신). 그 위에 transform·filter·contain 이 있으면
  // fixed 의 기준이 그 요소가 되어 화면에 고정되지 않으므로 제외
  const viewportFixed = (el) => {
    let fx = null;
    for (let a = el; a && a.nodeType === 1 && a !== root; a = a.parentElement) {
      const ca = cs(a);
      if (fx) {
        if ((ca.transform && ca.transform !== 'none') || (ca.filter && ca.filter !== 'none') || (ca.perspective && ca.perspective !== 'none')
            || /paint|layout|strict|content/.test(ca.contain || '') || /transform|filter/.test(ca.willChange || '')) return null;
      } else if (ca.position === 'fixed') fx = a;
    }
    return fx;
  };
  // 위치 지정 요소의 선언값이 극단적으로 먼 경우 (예: top:99999px, bottom:-9999px) - 스크롤 영역에 포함돼 좌표로는 못 잡는 경우 대비
  const farMap = new Map();
  const farPositioned = (el) => {
    if (!el || el.nodeType !== 1 || el === root || el === body) return null;
    if (farMap.has(el)) return farMap.get(el);
    const c = cs(el);
    let res = null;
    if (c.position === 'absolute' || c.position === 'fixed' || c.position === 'relative') {
      const t = parseFloat(c.top), b = parseFloat(c.bottom), l = parseFloat(c.left), r = parseFloat(c.right);
      const parts = [];
      if (!isNaN(t) && c.top !== 'auto' && (t >= 5000 || t <= -3000)) parts.push('top:' + c.top);
      if (!isNaN(b) && c.bottom !== 'auto' && b <= -3000) parts.push('bottom:' + c.bottom);
      if (!isNaN(l) && c.left !== 'auto' && (l >= 3000 || l <= -3000)) parts.push('left:' + c.left);
      if (!isNaN(r) && c.right !== 'auto' && r <= -3000) parts.push('right:' + c.right);
      if (parts.length) res = [el, 'position:' + c.position + ';' + parts.join(';')];
    }
    if (!res) res = farPositioned(el.parentElement);
    farMap.set(el, res);
    return res;
  };
  const textRects = (el) => {
    const out = [];
    const rng = d.createRange();
    for (const n of el.childNodes) {
      if (n.nodeType !== 3 || !n.nodeValue.trim()) continue;
      rng.selectNodeContents(n);
      for (const b of rng.getClientRects()) out.push([b.left + sx, b.top + sy, b.width, b.height]);
    }
    // SVG 글자는 범위 사각형을 주지 않는 경우가 있어 요소 상자로 대신함
    if (!out.length && isSvgEl(el)) { const r = rectOf(el); if (r[2] > 0 || r[3] > 0) out.push(r); }
    return out;
  };
  // content-visibility:hidden (내용을 그리지 않음 - display:none 과 같은 효과)
  const cvMap = new Map();
  const cvOrigin = (el) => {
    if (!el || el.nodeType !== 1 || el === root) return null;
    if (cvMap.has(el)) return cvMap.get(el);
    const r = cs(el).contentVisibility === 'hidden' ? el : cvOrigin(el.parentElement);
    cvMap.set(el, r);
    return r;
  };
  // SVG 글자 뒤의 색: 같은 SVG 안에서 글자보다 먼저 그린 도형 중 글자 가운데를 덮는 마지막 도형, 없으면 SVG 뒤의 배경
  const svgBackground = (el) => {
    const svg = el.ownerSVGElement;
    const base = effectiveBg(svg || el);
    if (!svg || base.unknown) return base;
    const tb = el.getBoundingClientRect();
    const cx = tb.left + tb.width / 2, cy = tb.top + tb.height / 2;
    let under = null, n = 0;
    for (const sh of svg.querySelectorAll('rect, circle, ellipse, path, polygon, polyline, image, use, foreignObject')) {
      if (++n > 400) break;
      if (!(sh.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
      const b = sh.getBoundingClientRect();
      if (cx < b.left || cx > b.right || cy < b.top || cy > b.bottom) continue;
      const shc = cs(sh);
      if (shc.display === 'none' || shc.visibility === 'hidden') continue;
      if (sh.localName === 'image' || sh.localName === 'use' || sh.localName === 'foreignObject') { under = sh; continue; }
      const f = parseColor(shc.fill);
      if (!f || shc.fill === 'none') continue;
      under = sh;
    }
    if (!under) return base;
    if (under.localName === 'image' || under.localName === 'use' || under.localName === 'foreignObject') return { c: base.c, unknown: true, origin: under };
    const uc = cs(under);
    const f = parseColor(uc.fill);
    const a = f[3] * (isNaN(parseFloat(uc.fillOpacity)) ? 1 : parseFloat(uc.fillOpacity)) * (isNaN(parseFloat(uc.opacity)) ? 1 : parseFloat(uc.opacity));
    return { c: over([f[0], f[1], f[2], a], base.c), unknown: false, origin: under };
  };

  // 이보다 작은 글자(높이)는 읽을 수 없음 (px)
  const TINY_PX = 3;
  // 조상(또는 자신)이 background-clip:text 로 배경(그라데이션·색)을 글자 모양으로 그리는지
  const clipTextBg = (el) => {
    for (let a = el; a && a.nodeType === 1 && a !== root; a = a.parentElement) {
      const ca = cs(a);
      if (ca.webkitBackgroundClip === 'text' || ca.backgroundClip === 'text') {
        const bc = parseColor(ca.backgroundColor);
        return !!((ca.backgroundImage && ca.backgroundImage !== 'none') || (bc && bc[3] > 0.1));
      }
    }
    return false;
  };

  const analyzeHiding = (el) => {
    const hide = [];
    const c = cs(el);
    const dn = displayNoneOrigin(el);
    if (dn) hide.push(['OFFSCREEN', 'display:none', dn]);
    const cvo = dn ? null : cvOrigin(el);
    if (cvo) hide.push(['OFFSCREEN', 'content-visibility:hidden', cvo]);
    const svgText = isSvgEl(el);
    // 글자 크기 3px 미만 (0·1px 은 물론 0.1em 처럼 읽을 수 없게 줄인 글자)
    const fs = parseFloat(c.fontSize);
    if (!isNaN(fs) && fs < TINY_PX) hide.push(['OFFSCREEN', 'font-size:' + c.fontSize, runTop(el, 'fontSize', c.fontSize)]);
    // 자간을 글자 크기의 절반 이상 줄여 글자를 한 자리에 겹쳐 그림 (letter-spacing:-1em)
    const ls = parseFloat(c.letterSpacing);
    if (!isNaN(ls) && !isNaN(fs) && fs >= TINY_PX && ls <= -0.5 * fs) hide.push(['OFFSCREEN', 'letter-spacing:' + c.letterSpacing, runTop(el, 'letterSpacing', c.letterSpacing)]);
    // 투명도
    const op = opacityOrigin(el);
    if (op) hide.push(['TRANSPARENT', 'opacity:' + cs(op).opacity + ((cs(op).filter || '').includes('opacity') ? ';filter:' + cs(op).filter : ''), op]);
    else if (!dn) {
      const so = stackedOpacityOrigin(el);
      if (so) hide.push(['TRANSPARENT', 'opacity(겹침) ' + so[1].toFixed(3), so[0]]);
    }
    const mo = dn ? null : maskOrigin(el);
    if (mo) hide.push(['TRANSPARENT', 'mask-image:' + (cs(mo).maskImage || cs(mo).webkitMaskImage), mo]);
    // visibility:hidden (레이아웃은 남기고 시각적으로만 숨김 → 기본은 투명 텍스트로 분류, 설정으로 변경 가능)
    if (c.visibility === 'hidden' || c.visibility === 'collapse') {
      const vo = runTop(el, 'visibility', c.visibility);
      if (VIS_AS !== 'OFFSCREEN') hide.push(['TRANSPARENT', 'visibility:' + c.visibility, vo]);
      if (VIS_AS === 'OFFSCREEN' || VIS_AS === 'BOTH') hide.push(['OFFSCREEN', 'visibility:' + c.visibility, vo]);
    }
    let cr = null, bgc = null;
    if (svgText) {
      // SVG 글자는 color 가 아니라 fill 로 그림: fill 없음·투명·fill-opacity 0 → 투명, 뒤 도형·배경과 같은 색 → 투명
      const fillRaw = c.fill || '';
      const fop = isNaN(parseFloat(c.fillOpacity)) ? 1 : parseFloat(c.fillOpacity);
      const f = fillRaw === 'none' ? [0, 0, 0, 0] : parseColor(fillRaw);
      const sc = parseColor(c.stroke || '');
      const strokeOn = !!(c.stroke && c.stroke !== 'none' && sc && sc[3] > 0.1 && parseFloat(c.strokeWidth || '0') > 0 &&
        (isNaN(parseFloat(c.strokeOpacity)) || parseFloat(c.strokeOpacity) > 0.1));
      if (f && !strokeOn) {
        const fa = [f[0], f[1], f[2], f[3] * fop];
        const why = 'fill:' + fillRaw + (fop < 1 ? ';fill-opacity:' + c.fillOpacity : '');
        if (fa[3] <= 0.1) {
          hide.push(['TRANSPARENT', why, fop < 1 ? runTop(el, 'fillOpacity', c.fillOpacity) : runTop(el, 'fill', fillRaw)]);
        } else {
          const bg = svgBackground(el);
          if (!bg.unknown) {
            bgc = bg.c;
            cr = contrast(over(fa, bg.c), bg.c);
            if (cr <= CONTRAST_MAX) hide.push(['TRANSPARENT', why + ' on background:rgb(' + bg.c.slice(0, 3).map(Math.round).join(', ') + ')', runTop(el, 'fill', fillRaw)]);
            else if (cr <= LOWCON_MAX) hide.push(['LOW_CONTRAST', 'contrast ' + cr.toFixed(2) + ':1', runTop(el, 'fill', fillRaw)]);
          }
        }
      }
      // 크기 0~1px SVG 안의 글자 (스프라이트처럼 보이지 않게 둔 SVG)
      const svgRoot = el.ownerSVGElement;
      if (svgRoot && !dn) {
        let outer = svgRoot;
        while (outer.ownerSVGElement) outer = outer.ownerSVGElement;
        const ro = rectOf(outer);
        if (ro[2] <= 1.5 || ro[3] <= 1.5) hide.push(['OFFSCREEN', 'svg size:' + Math.round(ro[2]) + 'x' + Math.round(ro[3]), outer]);
      }
    }
    // 글자색 투명 / 배경색과 같은 색 (HTML)
    const col0 = svgText ? null : parseColor(c.color);
    const fillRaw = svgText ? '' : (c.webkitTextFillColor || '');
    const fill = svgText ? null : parseColor(fillRaw);
    // 실제로 그려지는 글자색: -webkit-text-fill-color 가 따로 지정되면 그 색
    const fillSet = !!(fill && fillRaw !== c.color);
    const col = fillSet ? fill : col0;
    const colProp = fillSet ? 'webkitTextFillColor' : 'color';
    const colVal = fillSet ? fillRaw : c.color;
    const stroke = parseFloat(c.webkitTextStrokeWidth || '0') > 0;
    const shadow = c.textShadow && c.textShadow !== 'none';
    const clipText = col && col[3] <= 0.9 ? clipTextBg(el) : false;
    if (col && col[3] <= 0.1 && !stroke && !shadow && !clipText) {
      hide.push(['TRANSPARENT', (fillSet ? '-webkit-text-fill-color:' : 'color:') + colVal, runTop(el, colProp, colVal)]);
    } else if (col && !clipText) {
      const bg = effectiveBg(el);
      if (!bg.unknown) {
        const fg = over(col, bg.c);
        bgc = bg.c;
        cr = contrast(fg, bg.c);
        if (cr <= CONTRAST_MAX && !stroke && !shadow) {
          const colorTop = runTop(el, colProp, colVal);
          hide.push(['TRANSPARENT', (fillSet ? '-webkit-text-fill-color:' : 'color:') + colVal + ' on background:rgb(' + bg.c.slice(0, 3).map(Math.round).join(', ') + ')', deeper(colorTop, bg.origin)]);
        } else if (cr <= LOWCON_MAX && !stroke && !shadow) {
          const colorTop = runTop(el, colProp, colVal);
          hide.push(['LOW_CONTRAST', 'contrast ' + cr.toFixed(2) + ':1', deeper(colorTop, bg.origin)]);
        }
      }
    }
    // 잘림(0~1px 상자, clip, scale(0)) - 0~1px 상자의 overflow 잘림은 absolute·fixed 로 벗어난 요소에는 해당 없음
    if (!dn) {
      let co = clipOrigin(el);
      while (co && co[1].includes('overflow') && escapesClip(el, co[0])) co = clipOrigin(co[0].parentElement);
      if (co) hide.push(['OFFSCREEN', co[1], co[0]]);
      else if (!svgText) {
        // 변형으로 그리는 크기가 0 (scale:0, rotateY(90deg), matrix3d 등 - 배치 크기는 남아 있음)
        const cl = collapseOrigin(el);
        if (cl) {
          const cc = cs(cl);
          const parts = [];
          if (cc.transform && cc.transform !== 'none') parts.push('transform:' + cc.transform);
          for (const k of ['scale', 'rotate']) if (cc[k] && cc[k] !== 'none') parts.push(k + ':' + cc[k]);
          hide.push(['OFFSCREEN', parts.length ? parts.join(';') : 'rendered size 0', cl]);
        }
      }
    }
    // 닫힌 <details> 의 내용
    if (!dn && el.closest) {
      const det = el.closest('details:not([open])');
      if (det && !(el.closest('summary') && det.contains(el.closest('summary')))) {
        let o = el;
        while (o.parentElement && o.parentElement !== det) o = o.parentElement;
        hide.push(['OFFSCREEN', 'details(closed)', o]);
      }
      // <canvas>·<video>·<audio> 안의 대체 내용 (이 요소를 지원하는 브라우저는 그리지 않음)
      const fb = el.closest('canvas, video, audio');
      if (fb && fb !== el) {
        let o = el;
        while (o.parentElement && o.parentElement !== fb) o = o.parentElement;
        hide.push(['OFFSCREEN', 'fallback content (<' + fb.localName + '>)', o]);
      }
    }
    // 화면(문서) 밖 위치
    let rects = null;
    if (!dn) {
      rects = textRects(el);
      // 글자가 아주 작게 그려짐 (zoom:0.01, scale(0.02) 등으로 높이 1.5px 미만) - 글자 크기 규칙으로 못 잡은 경우
      if (!svgText && rects.length && !hide.some((h) => h[0] === 'OFFSCREEN') && !(fs < TINY_PX)
          && rects.every((r) => r[3] < TINY_PX)) {
        let to = el;
        for (let a = el; a && a.nodeType === 1 && a !== root && a !== body; a = a.parentElement) {
          const ca = cs(a);
          if ((ca.zoom && parseFloat(ca.zoom) < 0.5) || (ca.transform && ca.transform !== 'none') || (ca.scale && ca.scale !== 'none')) { to = a; break; }
        }
        hide.push(['OFFSCREEN', 'rendered text height ' + Math.max(...rects.map((r) => r[3])).toFixed(2) + 'px', to]);
      }
      // 좌표상 문서 안이지만 아주 먼 곳(아래 5000px 이상 / 오른쪽 3000px 이상)에 선언값으로 밀어낸 경우
      const farRect = rects.length && rects.every((r) => r[1] >= 5000 || r[0] >= 3000);
      const far = farRect ? farPositioned(el) : null;
      // 화면에 고정된(position:fixed) 요소는 스크롤해도 같은 자리에 있으므로 화면(뷰포트) 밖이면 볼 수 없음 (긴 페이지 포함)
      const fx = rects.length ? viewportFixed(el) : null;
      if (fx && rects.every((r) => r[0] + r[2] <= sx || r[1] + r[3] <= sy || r[0] >= sx + vw || r[1] >= sy + vh)) {
        const cf = cs(fx);
        const parts = ['position:fixed'];
        for (const k of ['left', 'top', 'right', 'bottom']) {
          const v = parseFloat(cf[k]);
          if (!isNaN(v) && (v <= -100 || (k === 'top' && v >= vh) || (k === 'left' && v >= vw))) parts.push(k + ':' + cf[k]);
        }
        if (cf.transform && cf.transform !== 'none') parts.push('transform:' + cf.transform);
        hide.push(['OFFSCREEN', parts.join(';') + ' (outside viewport)', fx]);
      } else if (rects.length && !rects.every(offRect) && far) {
        hide.push(['OFFSCREEN', far[1], far[0]]);
      } else if (rects.length && rects.every(offRect)) {
        const own = rectOf(el);
        let origin = null, why = '';
        if (!offRect(own) && own[2] > 0) {
          // 상자는 화면 안인데 글자만 밖 → text-indent 등
          const ti = c.textIndent;
          if (ti && Math.abs(parseFloat(ti)) >= 100) { origin = runTop(el, 'textIndent', ti); why = 'text-indent:' + ti; }
          else { origin = el; why = 'text outside document'; }
        } else {
          origin = el;
          for (let a = el.parentElement; a && a !== body && a !== root; a = a.parentElement) {
            const ca = cs(a);
            if (ca.display === 'contents') continue;
            const ra = rectOf(a);
            if (offRect(ra)) origin = a; else break;
          }
          const co = cs(origin);
          const parts = [];
          if (co.position !== 'static') parts.push('position:' + co.position);
          const leftSet = co.left && co.left !== 'auto' && Math.abs(parseFloat(co.left)) >= 500;
          for (const k of ['left', 'top', 'right']) {
            if (k === 'right' && leftSet) continue;
            const v = co[k];
            if (v && v !== 'auto' && Math.abs(parseFloat(v)) >= 500) parts.push(k + ':' + v);
          }
          if (co.marginLeft && Math.abs(parseFloat(co.marginLeft)) >= 500) parts.push('margin-left:' + co.marginLeft);
          if (co.transform && co.transform !== 'none') parts.push('transform:' + co.transform);
          why = parts.length ? parts.join(';') : 'outside document';
        }
        hide.push(['OFFSCREEN', why, origin]);
      } else if (rects.length) {
        // 부모의 overflow 잘림 영역 밖에 놓인 경우
        for (let a = el.parentElement; a && a !== body && a !== root; a = a.parentElement) {
          const ca = cs(a);
          if (ca.overflowX === 'visible' && ca.overflowY === 'visible') continue;
          if (ca.overflowX === 'auto' || ca.overflowX === 'scroll' || ca.overflowY === 'auto' || ca.overflowY === 'scroll') continue;
          const ra = rectOf(a);
          if (ra[2] <= 0 && ra[3] <= 0) continue;
          const outside = (r) => (r[0] + r[2] <= ra[0] || r[0] >= ra[0] + ra[2] || r[1] + r[3] <= ra[1] || r[1] >= ra[1] + ra[3]);
          if (escapesClip(el, a)) continue;
          if (rects.every(outside)) {
            let origin = el;
            for (let b = el.parentElement; b && b !== a; b = b.parentElement) { if (outside(rectOf(b))) origin = b; else break; }
            hide.push(['OFFSCREEN', 'clipped by overflow:hidden', origin]);
          }
          break;
        }
      }
    }
    // 안전망: 위에서 못 찾은 이유로 브라우저가 그리지 않는 요소 (checkVisibility)
    // (<select> 의 선택지는 목록을 펼칠 때 그려지므로 제외)
    if (frameRendered && !hide.some((h) => h[0] !== 'LOW_CONTRAST') && c.display !== 'contents' && typeof el.checkVisibility === 'function'
        && !(el.closest && el.closest('select'))) {
      let shown = true;
      try { shown = el.checkVisibility(); } catch (e) { shown = true; }
      if (!shown) hide.push(['OFFSCREEN', 'not rendered', el]);
    }
    return { hide: hide, cr: cr, bg: bgc, fs: fs, rects: rects };
  };

  // ---------------------------------------------------------------- 텍스트
  const INLINE_TAGS = /^(a|abbr|b|bdi|bdo|br|cite|code|data|dfn|em|font|i|kbd|mark|q|rp|rt|ruby|s|samp|small|span|strong|sub|sup|time|u|var|wbr|label|img|del|ins|big|tt|strike|nobr)$/;
  const blockMap = new Map();
  // 텍스트를 이어 붙일 때 블록 경계에서만 공백을 넣기 위한 '블록 조상'
  const blockOf = (el) => {
    let b = blockMap.get(el);
    if (b !== undefined) return b;
    const disp = cs(el).display;
    const inline = disp === 'none' ? INLINE_TAGS.test(el.localName) : (disp.startsWith('inline') || disp === 'contents');
    b = inline && el.parentElement ? blockOf(el.parentElement) : el;
    blockMap.set(el, b);
    return b;
  };
  const fullText = (el, limit) => {
    let out = '', prevBlock = null;
    const walker = d.createTreeWalker(el, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, {
      acceptNode: (n) => (n.nodeType === 1 ? (SKIP.has(n.localName) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_SKIP) : NodeFilter.FILTER_ACCEPT),
    });
    let n;
    while ((n = walker.nextNode())) {
      const v = n.nodeValue;
      if (!v || !v.trim()) { if (v && out && !out.endsWith(' ')) out += ' '; continue; }
      const blk = n.parentElement ? blockOf(n.parentElement) : null;
      if (prevBlock && blk !== prevBlock && out && !out.endsWith(' ')) out += ' ';
      out += v;
      prevBlock = blk;
      if (out.length > limit * 1.5) break;
    }
    return clean(out).slice(0, limit);
  };
  const ownText = (el) => {
    let out = '';
    for (const n of el.childNodes) if (n.nodeType === 3) out += n.nodeValue;
    return clean(out).slice(0, OWN_MAX);
  };

  // ---------------------------------------------------------------- 레코드
  const record = (el, withText) => {
    const i = reg(el);
    let r = recs.get(i);
    if (!r) {
      r = { i: i, tag: el.localName };
      recs.set(i, r);
    }
    if (withText && r.txt === undefined) r.txt = fullText(el, TXT_MAX);
    return r;
  };

  const out = {
    ok: true, url: location.href, title: d.title || '', base: d.baseURI, docW: docW, docH: docH, vw: vw, vh: vh,
    elements: [], links: [], images: [], iframes: [], comments: [], pseudo: [], attrs: [], scripts: [], meta: [], noscript: [],
    truncated: false,
  };

  const walker = d.createTreeWalker(body || root, NodeFilter.SHOW_ELEMENT, {
    acceptNode: (n) => (SKIP.has(n.localName) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  let count = 0;
  let el = body || root;
  const textEls = [];
  while (el) {
    if (count++ > MAXE * 4) { out.truncated = true; break; }
    let has = false;
    for (const n of el.childNodes) { if (n.nodeType === 3 && n.nodeValue.trim()) { has = true; break; } }
    if (has) { textEls.push(el); if (textEls.length >= MAXE) { out.truncated = true; break; } }
    el = walker.nextNode();
  }

  for (const e of textEls) {
    try {
      const own = ownText(e);
      if (!own) continue;
      const info = analyzeHiding(e);
      const r = record(e, true);
      r.own = own;
      r.fs = info.fs;
      if (info.cr !== null) r.cr = Math.round(info.cr * 100) / 100;
      r.hide = info.hide.map((h) => { const o = record(h[2], true); return [h[0], h[1], o.i]; });
      r.vis = r.hide.some((h) => h[0] !== 'LOW_CONTRAST') ? 0 : 1;
      const a = e.closest ? e.closest('a[href]') : null;
      if (a) r.href = a.href;
      const susp = SUSP.test(own);
      if (susp) r.susp = 1;
      if (!r.vis || susp || opts.allSelectors) r.sel = selectorFor(e);
    } catch (err) {
      // 개별 요소 오류는 건너뜀
    }
  }
  // 은닉 기법이 적용된 요소(origin)의 선택자
  for (const r of recs.values()) {
    if (r.sel === undefined) {
      const isOrigin = true;
      if (isOrigin && (r.own === undefined || !r.vis)) r.sel = selectorFor(elems[r.i]);
    }
  }
  out.elements = Array.from(recs.values());

  // ---------------------------------------------------------------- 링크
  const seenHref = new Set();
  for (const a of d.querySelectorAll('a[href], area[href]')) {
    let href = '';
    try { href = a.href; } catch (e) { continue; }
    const raw = a.getAttribute('href') || '';
    const onclick = a.getAttribute('onclick') || '';
    const txt = clean(a.textContent || '').slice(0, 200);
    const key = href + '|' + txt;
    if (seenHref.has(key)) continue;
    seenHref.add(key);
    out.links.push({ i: reg(a), href: href, raw: raw.slice(0, 500), text: txt, onclick: onclick.slice(0, 300), target: a.getAttribute('target') || '', rel: a.getAttribute('rel') || '', hidden: displayNoneOrigin(a) ? 1 : 0 });
    if (out.links.length > 3000) break;
  }
  for (const e of d.querySelectorAll('[onclick], [data-href], [data-url], [data-link]')) {
    if (e.localName === 'a' && e.hasAttribute('href')) continue;
    const vals = [e.getAttribute('onclick') || '', e.getAttribute('data-href') || '', e.getAttribute('data-url') || '', e.getAttribute('data-link') || ''].join(' ');
    if (!vals.trim()) continue;
    out.links.push({ i: reg(e), href: '', raw: '', text: clean(e.textContent || '').slice(0, 200), onclick: vals.slice(0, 500), target: '', rel: '', hidden: displayNoneOrigin(e) ? 1 : 0 });
    if (out.links.length > 4000) break;
  }
  for (const f of d.querySelectorAll('form[action]')) {
    const method = (f.getAttribute('method') || 'get').toLowerCase();
    if (method !== 'get') continue;
    if (f.querySelector('input[type=password]')) continue;
    out.links.push({ i: reg(f), href: f.action || '', raw: f.getAttribute('action') || '', text: '', onclick: '', target: '', rel: 'form', hidden: 1 });
  }

  // ---------------------------------------------------------------- 이미지
  for (const img of d.querySelectorAll('img, input[type=image]')) {
    const src = img.currentSrc || img.src || '';
    if (!src || src.startsWith('data:image/svg')) continue;
    const r = rectOf(img);
    out.images.push({ i: reg(img), src: src.slice(0, 2000), alt: (img.getAttribute('alt') || '').slice(0, 300), title: (img.getAttribute('title') || '').slice(0, 300),
      w: Math.round(r[2]), h: Math.round(r[3]), nw: img.naturalWidth || 0, nh: img.naturalHeight || 0,
      hidden: displayNoneOrigin(img) ? 1 : 0, href: img.closest('a[href]') ? img.closest('a[href]').href : '' });
    if (out.images.length > 500) break;
  }

  // ---------------------------------------------------------------- iframe
  for (const f of d.querySelectorAll('iframe, frame')) {
    const rawSrc = f.getAttribute('src');
    let abs = '';
    if (rawSrc !== null) { try { abs = new URL(rawSrc, d.baseURI).href; } catch (e) { abs = rawSrc; } }
    const h = [];
    try {
      const dn = displayNoneOrigin(f);
      if (dn) h.push(['OFFSCREEN', 'display:none', record(dn, false).i]);
      const op = opacityOrigin(f);
      if (op) h.push(['TRANSPARENT', 'opacity:' + cs(op).opacity, record(op, false).i]);
      const fv = cs(f).visibility;
      if (fv === 'hidden' || fv === 'collapse') {
        const vi = record(runTop(f, 'visibility', fv), false).i;
        if (VIS_AS !== 'OFFSCREEN') h.push(['TRANSPARENT', 'visibility:' + fv, vi]);
        if (VIS_AS === 'OFFSCREEN' || VIS_AS === 'BOTH') h.push(['OFFSCREEN', 'visibility:' + fv, vi]);
      }
      if (!dn) {
        const r = rectOf(f);
        if (r[2] <= 1.5 || r[3] <= 1.5) h.push(['OFFSCREEN', 'size:' + Math.round(r[2]) + 'x' + Math.round(r[3]), record(f, false).i]);
        else if (offRect(r)) h.push(['OFFSCREEN', 'outside document', record(f, false).i]);
        const co = clipOrigin(f.parentElement);
        if (co) h.push(['OFFSCREEN', co[1], record(co[0], false).i]);
      }
    } catch (e) { /* ignore */ }
    const rec = record(f, false);
    rec.sel = selectorFor(f);
    for (const x of h) { const o = recs.get(x[2]); if (o && o.sel === undefined) o.sel = selectorFor(elems[x[2]]); }
    out.iframes.push({ i: rec.i, src: rawSrc, abs: abs, srcdoc: f.hasAttribute('srcdoc') ? 1 : 0, name: f.getAttribute('name') || '', title: f.getAttribute('title') || '', hide: h, sel: rec.sel });
  }
  // 레코드가 추가됐을 수 있으므로 다시 채움
  out.elements = Array.from(recs.values());
  for (const r of out.elements) { if (r.txt !== undefined && r.txt === r.own) delete r.txt; }

  // ---------------------------------------------------------------- HTML 주석
  try {
    const cw = d.createTreeWalker(root, NodeFilter.SHOW_COMMENT);
    let c, n = 0;
    while ((c = cw.nextNode()) && n < 300) {
      const v = clean(c.nodeValue || '');
      if (v.length < 4 || !/[가-힣ㄱ-ㆎ]|[a-z]{4}/i.test(v)) continue;
      const p = c.parentElement || root;
      out.comments.push({ i: reg(p), text: v.slice(0, 1500) });
      n++;
    }
  } catch (e) { /* ignore */ }

  // ---------------------------------------------------------------- <noscript> 안의 글 (스크립트를 끈 경우·검색엔진에만 보임)
  try {
    let nn = 0;
    for (const ns of d.querySelectorAll('noscript')) {
      const raw = ns.textContent || '';
      if (!raw.trim()) continue;
      let txt = '';
      try {
        const doc2 = new DOMParser().parseFromString(raw, 'text/html');
        for (const x of doc2.querySelectorAll('script, style, template')) x.remove();
        txt = clean(doc2.body ? doc2.body.textContent : '');
      } catch (e) { txt = clean(raw.replace(/<[^>]*>/g, ' ')); }
      if (txt.length < 4 || !/[가-힣ㄱ-ㆎ]|[a-z]{4}/i.test(txt)) continue;
      out.noscript.push({ i: reg(ns), text: txt.slice(0, 1500) });
      if (++nn >= 50) break;
    }
  } catch (e) { /* ignore */ }

  // ---------------------------------------------------------------- CSS 생성 텍스트 (::before / ::after)
  try {
    const seen = new Set();
    const visit = (rules) => {
      for (const rule of rules) {
        if (rule.cssRules && !rule.selectorText) { try { visit(rule.cssRules); } catch (e) { /* ignore */ } continue; }
        if (!rule.style || !rule.selectorText) continue;
        const content = rule.style.getPropertyValue('content');
        if (!content || content === 'none' || content === 'normal' || content === '""' || content === "''") continue;
        const plain = content.replace(/^["']|["']$/g, '');
        if (plain.replace(/\\[0-9a-f]+\s?/gi, 'x').length < 3) continue;
        const selText = rule.selectorText;
        const base = selText.replace(/::?(before|after)\b/gi, '');
        if (base === selText) continue;
        let targets = [];
        try { targets = Array.from(d.querySelectorAll(base)).slice(0, 20); } catch (e) { continue; }
        for (const t of targets) {
          for (const pe of ['::before', '::after']) {
            if (!selText.includes(pe.slice(1))) continue;
            const pc = w.getComputedStyle(t, pe).content;
            if (!pc || pc === 'none' || pc === 'normal') continue;
            const key = reg(t) + pe;
            if (seen.has(key)) continue;
            seen.add(key);
            const txt = pc.replace(/^"|"$/g, '').replace(/\\"/g, '"');
            if (txt.trim().length < 2) continue;
            out.pseudo.push({ i: reg(t), pe: pe, text: txt.slice(0, 500), hidden: displayNoneOrigin(t) ? 1 : 0 });
          }
        }
        if (out.pseudo.length > 200) return;
      }
    };
    for (const sh of d.styleSheets) { try { visit(sh.cssRules); } catch (e) { /* 교차 출처 스타일시트 */ } }
  } catch (e) { /* ignore */ }

  // ---------------------------------------------------------------- 속성 텍스트
  const ATTRS = ['title', 'alt', 'aria-label', 'placeholder', 'data-title', 'data-text', 'data-content', 'value'];
  let na = 0;
  for (const e of d.querySelectorAll('[title], [alt], [aria-label], [placeholder], [data-title], [data-text], [data-content], input[type=hidden][value]')) {
    for (const a of ATTRS) {
      if (a === 'value' && !(e.localName === 'input' && e.type === 'hidden')) continue;
      const v = e.getAttribute(a);
      if (!v || v.length < 4 || !/[가-힣ㄱ-ㆎ]|[a-z]{3}/i.test(v)) continue;
      out.attrs.push({ i: reg(e), name: a, text: clean(v).slice(0, 500) });
      if (++na > 800) break;
    }
    if (na > 800) break;
  }
  for (const m of d.querySelectorAll('meta[name], meta[property], meta[http-equiv]')) {
    const name = (m.getAttribute('name') || m.getAttribute('property') || m.getAttribute('http-equiv') || '').toLowerCase();
    const content = m.getAttribute('content') || '';
    if (!content) continue;
    out.meta.push({ i: reg(m), name: name, content: content.slice(0, 1000) });
  }

  // ---------------------------------------------------------------- 스크립트
  let ns = 0;
  for (const s of d.querySelectorAll('script')) {
    const src = s.getAttribute('src');
    let abs = '';
    if (src) { try { abs = new URL(src, d.baseURI).href; } catch (e) { abs = src; } }
    const text = src ? '' : (s.textContent || '');
    if (!src && text.trim().length < 20) continue;
    out.scripts.push({ i: reg(s), src: abs, text: text.slice(0, 6000), len: text.length, type: s.getAttribute('type') || '' });
    if (++ns > 200) break;
  }

  // 부모 관계 (포함 관계 판단용): 등록된 모든 요소의 부모 인덱스와 태그
  const parentOf = [];
  const ensureParents = (e0) => {
    let cur = e0;
    while (cur && cur.nodeType === 1 && cur !== root) {
      const i = reg(cur);
      if (parentOf[i] !== undefined) break;
      const p = cur.parentElement;
      parentOf[i] = (p && p.nodeType === 1) ? reg(p) : -1;
      cur = p;
    }
  };
  const snapshotElems = elems.slice();
  for (const e0 of snapshotElems) ensureParents(e0);
  out.parents = [];
  out.tags = [];
  for (let i = 0; i < elems.length; i++) {
    out.parents.push(parentOf[i] === undefined ? -1 : parentOf[i]);
    out.tags.push(elems[i].localName);
  }

  // '더보기' 뒤 다시 추출할 때: 누르기 전부터 있던 요소와 새로 생긴 요소 구분
  if (opts.markNew && w.__ngOld) {
    out.newIdx = [];
    for (let i = 0; i < elems.length; i++) if (!w.__ngOld.has(elems[i])) out.newIdx.push(i);
  }
  // 다음 호출(추가 선택자 요청 등)을 위해 보관
  w.__ngx = { elems: elems, selectorFor: selectorFor, fullText: fullText };
  out.count = elems.length;
  out.ms = Math.round(performance.now() - T0);
  return out;
}
