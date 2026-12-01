/* TradeHunter - th_draw.js: TradingView-style drawing tools on a lightweight-charts candle chart.
 *
 * v4.295 (CHART_DRAWINGS_DESIGN.md; the user: "i need the drawing tool in the chart, the same tool in tradingview").
 * A canvas overlay (pointer-events: none) over the chart plus pointer listeners on the chart container in the BUBBLE
 * phase, so a host that catches the pointer first in the capture phase (the Option Finder chart's Entry / Target /
 * Worst drag) wins when it takes the press, and this layer sees only what the host let through.
 *
 *   var d = new THDraw(el, chart, series, {symbol: 'NVDA', tf: 'daily', light: false,
 *                                          blocked: function () { return hostIsDragging; }});
 *   d.setBars(rows);           // [{time, open, high, low, close}] - points are anchored to String(bar.time)
 *   d.setSymbol('AMD', 'daily');   // flushes a pending save, loads the new key's shapes
 *   d.busy()                   // a tool is active or a shape is grabbed: the host should not start a drag of its own
 *   d.destroy()
 *
 * Shapes are the store's schema (routes/drawings.py): a point is {t: <bar key>, o: <bars offset>, p: <price>}; the
 * same list the MATP price chart's own layer paints, so a line drawn here is on the Watchlist chart of that ticker.
 * Tools: cursor, trend line, ray, extended line, horizontal line, vertical line, rectangle, Fibonacci retracement,
 * text, measure (not stored), eraser, clear all, and the "others" toggle (other members' drawings, read-only).
 * Persisted per member and ticker at GET/PUT /drawings/<SYM>?tf= with a localStorage mirror; a save pip shows the
 * PUT in flight (amber) or failed (rose).
 * v4.298 (user: "if the tool are drawing in price level when double click user can adjust the value by typing in"):
 * the double-click box carries the shape's price(s) as inputs - a horizontal line's price, the A and B prices of a
 * two-point shape, a note's anchor price - Enter applies (the shape moves, the change is saved), Esc closes.
 */
(function () {
  'use strict';

  var DEF = {c: '#38bdf8', w: 1.5, s: 'solid'};
  var HIT = 6;                                   // px of slack when hit-testing a line
  var FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
  var FIB_C = {'0': '#787b86', '0.236': '#f23645', '0.382': '#ff9800', '0.5': '#4caf50', '0.618': '#089981',
               '0.786': '#00bcd4', '1': '#787b86'};
  var SWATCHES = ['#38bdf8', '#f59e0b', '#22c55e', '#ef4444', '#a855f7', '#f472b6', '#e2e8f0', '#64748b'];
  var DRAG_TOOLS = {tline: 1, ray: 1, xline: 1, rect: 1, fib: 1, measure: 1};
  var TWO_POINT = {tline: 1, ray: 1, xline: 1, rect: 1, fib: 1};
  var TOOLS = [
    {id: 'cursor', g: '↖', t: 'Cursor - click selects, drag moves, double-click edits, Delete removes'},
    {id: 'tline', g: '╱', t: 'Trend line - drag from A to B (Alt+T)'},
    {id: 'ray', g: '↗', t: 'Ray - drag from A through B, extended to the right'},
    {id: 'xline', g: '⤡', t: 'Extended line - drag through A and B, extended both ways'},
    {id: 'hline', g: '─', t: 'Horizontal line - click at a price (Alt+H)'},
    {id: 'vline', g: '│', t: 'Vertical line - click at a bar (Alt+V)'},
    {id: 'rect', g: '▭', t: 'Rectangle zone - drag a box'},
    {id: 'fib', g: '≡', t: 'Fibonacci retracement - drag from the 0 level to the 100 level (Alt+F)'},
    {id: 'text', g: 'T', t: 'Text - click, then type the note'},
    {id: 'measure', g: '⊢', t: 'Measure - drag between two points: the price change, the % and the bars'},
    {id: 'erase', g: '⌫', t: 'Eraser - click a drawing to delete it'},
    {id: 'clear', g: '✕', t: 'Delete ALL my drawings on this chart'},
    {id: 'others', g: '◎', t: 'Show other members\' drawings (read-only)'}
  ];
  var KEYS = {t: 'tline', h: 'hline', v: 'vline', f: 'fib'};

  function ls(k, v) {
    try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; }
  }
  function rgba(hex, a) {
    var m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex || '');
    if (!m) return 'rgba(56,189,248,' + a + ')';
    return 'rgba(' + parseInt(m[1], 16) + ',' + parseInt(m[2], 16) + ',' + parseInt(m[3], 16) + ',' + a + ')';
  }
  function f2(v) { return v == null ? '' : (+v).toFixed(2); }
  function distSeg(px, py, ax, ay, bx, by) {
    var dx = bx - ax, dy = by - ay, l2 = dx * dx + dy * dy;
    var t = l2 ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / l2)) : 0;
    var x = ax + t * dx, y = ay + t * dy;
    return Math.sqrt((px - x) * (px - x) + (py - y) * (py - y));
  }
  // the segment of the line through a-b that is inside a w x h box: extended to the right of a (ray), both ways
  // (xline), or just a-b (tline)
  function extend(ax, ay, bx, by, w, h, kind) {
    if (kind === 'tline' || (ax === bx && ay === by)) return [ax, ay, bx, by];
    var dx = bx - ax, dy = by - ay, far = (w + h) * 4;
    var n = Math.sqrt(dx * dx + dy * dy) || 1, ux = dx / n, uy = dy / n;
    var x2 = ax + ux * far, y2 = ay + uy * far;
    var x1 = kind === 'xline' ? ax - ux * far : ax, y1 = kind === 'xline' ? ay - uy * far : ay;
    return [x1, y1, x2, y2];
  }

  function THDraw(el, chart, series, opts) {
    var self = this;
    this.el = el; this.chart = chart; this.series = series; this.opts = opts || {};
    this.symbol = (this.opts.symbol || '').toUpperCase(); this.tf = this.opts.tf || 'daily';
    this.light = this.opts.light != null ? !!this.opts.light : document.documentElement.classList.contains('light');
    this.bars = []; this.keys = []; this.keyIdx = {};
    this.shapes = []; this.others = []; this.showOthers = ls('th:drawOthers') === '1';
    this.tool = 'cursor'; this.pending = null; this.sel = -1; this.hover = -1; this.hoverPart = null;
    this.grab = null; this.measure = null; this.down = null; this.hovered = false;
    this.editor = null; this.panel = null; this.saveTimer = 0; this.raf = 0; this.loadSeq = 0;
    if (getComputedStyle(el).position === 'static') el.style.position = 'relative';
    var cv = document.createElement('canvas');
    cv.className = 'th-draw-canvas';
    cv.style.cssText = 'position:absolute;left:0;top:0;right:0;bottom:0;z-index:3;pointer-events:none';
    el.appendChild(cv);
    this.cv = cv;
    this._bar();
    this._on = {
      down: function (ev) { self._down(ev); }, move: function (ev) { self._move(ev); },
      up: function (ev) { self._up(ev); }, click: function (ev) { self._click(ev); },
      dbl: function (ev) { self._dbl(ev); },
      enter: function () { self.hovered = true; }, leave: function () { self.hovered = false; self.hover = -1; self._schedule(); },
      key: function (ev) { self._key(ev); },
      theme: function (ev) {
        if (!el.isConnected) return;
        self.light = ev && ev.detail ? !!ev.detail.light : document.documentElement.classList.contains('light');
        self._styleBar(); self._schedule();
      }
    };
    el.addEventListener('pointerdown', this._on.down);
    el.addEventListener('pointermove', this._on.move);
    el.addEventListener('pointerup', this._on.up);
    el.addEventListener('pointercancel', this._on.up);
    el.addEventListener('click', this._on.click);
    el.addEventListener('dblclick', this._on.dbl);
    el.addEventListener('mouseenter', this._on.enter);
    el.addEventListener('mouseleave', this._on.leave);
    document.addEventListener('keydown', this._on.key);
    document.addEventListener('th:theme', this._on.theme);
    this.ts = chart.timeScale();
    this._range = function () { self._schedule(); };
    try { this.ts.subscribeVisibleLogicalRangeChange(this._range); } catch (e) { /* ignore */ }
    if (window.ResizeObserver) { try { this.ro = new ResizeObserver(this._range); this.ro.observe(el); } catch (e) { /* ignore */ } }
    if (this.symbol) this.load();
  }

  // ---- the store ---------------------------------------------------------------------------------------------
  THDraw.prototype.key = function () { return this.symbol + (this.tf && this.tf !== 'daily' ? '@' + this.tf.toUpperCase() : ''); };
  THDraw.prototype.url = function (tail) {
    return '/drawings/' + encodeURIComponent(this.symbol) + (tail || '') + '?tf=' + encodeURIComponent(this.tf || 'daily');
  };
  THDraw.prototype.load = function () {
    var self = this, seq = ++this.loadSeq;
    this.shapes = []; this.others = []; this.sel = -1; this.hover = -1; this._closePanel(); this._closeEditor();
    var local = ls('th:draw:' + this.key());
    if (local) { try { var a = JSON.parse(local); if (Array.isArray(a)) this.shapes = a; } catch (e) { /* ignore */ } }
    this._schedule();
    if (!this.symbol) return;
    fetch(this.url(''), {credentials: 'same-origin'}).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
      if (seq !== self.loadSeq || !j) return;
      self.shapes = Array.isArray(j.shapes) ? j.shapes : [];
      ls('th:draw:' + self.key(), JSON.stringify(self.shapes));
      self._schedule();
    }).catch(function () { /* the local mirror stands */ });
    if (this.showOthers) this.loadOthers();
  };
  THDraw.prototype.loadOthers = function () {
    var self = this, seq = this.loadSeq;
    if (!this.symbol) return;
    fetch(this.url('/others'), {credentials: 'same-origin'}).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
      if (seq !== self.loadSeq || !j) return;
      self.others = Array.isArray(j.members) ? j.members : [];
      self._schedule();
    }).catch(function () { /* nothing to show */ });
  };
  THDraw.prototype.save = function () {
    var self = this;
    ls('th:draw:' + this.key(), JSON.stringify(this.shapes));
    if (this.saveTimer) clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(function () { self.saveTimer = 0; self._push(); }, 400);
  };
  THDraw.prototype._push = function () {
    var self = this;
    if (!this.symbol) return;
    this._pip('saving');
    fetch(this.url(''), {method: 'PUT', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
                         body: JSON.stringify({shapes: this.shapes})})
      .then(function (r) { if (!r.ok) throw new Error(r.status); self._pip('idle'); })
      .catch(function () { self._pip('error'); });
  };
  THDraw.prototype.flush = function () {
    if (this.saveTimer) { clearTimeout(this.saveTimer); this.saveTimer = 0; this._push(); }
  };
  THDraw.prototype.setSymbol = function (sym, tf) {
    sym = (sym || '').toUpperCase(); tf = tf || 'daily';
    if (sym === this.symbol && tf === this.tf) return;
    this.flush();
    this.symbol = sym; this.tf = tf;
    this.load();
  };
  THDraw.prototype.setBars = function (rows) {
    this.bars = rows || [];
    this.keys = this.bars.map(function (b) { return String(b.time); });
    this.keyIdx = {};
    for (var i = 0; i < this.keys.length; i++) this.keyIdx[this.keys[i]] = i;
    this._schedule();
  };
  THDraw.prototype.setLight = function (l) { this.light = !!l; this._styleBar(); this._schedule(); };
  THDraw.prototype.busy = function () { return this.tool !== 'cursor' || !!this.grab || !!this.pending; };
  THDraw.prototype.destroy = function () {
    var el = this.el, on = this._on;
    this.flush();
    el.removeEventListener('pointerdown', on.down); el.removeEventListener('pointermove', on.move);
    el.removeEventListener('pointerup', on.up); el.removeEventListener('pointercancel', on.up);
    el.removeEventListener('click', on.click); el.removeEventListener('dblclick', on.dbl);
    el.removeEventListener('mouseenter', on.enter); el.removeEventListener('mouseleave', on.leave);
    document.removeEventListener('keydown', on.key); document.removeEventListener('th:theme', on.theme);
    try { this.ts.unsubscribeVisibleLogicalRangeChange(this._range); } catch (e) { /* ignore */ }
    if (this.ro) { try { this.ro.disconnect(); } catch (e) { /* ignore */ } }
    this._closePanel(); this._closeEditor();
    if (this.cv.parentNode) this.cv.parentNode.removeChild(this.cv);
    if (this.bar.parentNode) this.bar.parentNode.removeChild(this.bar);
  };

  // ---- coordinates: a point is {t: bar key, o: bars offset, p: price} ----------------------------------------
  THDraw.prototype._idx = function (key) {
    if (this.keyIdx.hasOwnProperty(key)) return this.keyIdx[key];
    var ks = this.keys, n = ks.length;
    if (!n) return -1;
    if (key <= ks[0]) return 0;
    if (key >= ks[n - 1]) return n - 1;
    var lo = 0, hi = n - 1;                        // keys of one chart are alike (dates, or unix seconds), so they order
    while (lo < hi) { var mid = (lo + hi) >> 1; if (ks[mid] < key) lo = mid + 1; else hi = mid; }
    return lo;
  };
  THDraw.prototype._l2x = function (l) {
    // lightweight-charts answers 0 for a NON-INTEGER logical index: ask for the two whole positions and interpolate
    var f = Math.floor(l), x0 = this.ts.logicalToCoordinate(f);
    if (x0 == null) return null;
    if (l === f) return x0;
    var x1 = this.ts.logicalToCoordinate(f + 1);
    return x1 == null ? x0 : x0 + (l - f) * (x1 - x0);
  };
  THDraw.prototype._lOf = function (pt) { var i = this._idx(pt.t); return i < 0 ? null : i + (pt.o || 0); };
  THDraw.prototype.xOf = function (pt) { var l = this._lOf(pt); return l == null ? null : this._l2x(l); };
  THDraw.prototype.yOf = function (p) { return this.series.priceToCoordinate(p); };
  THDraw.prototype.toPoint = function (x, y) {
    var l = this.ts.coordinateToLogical(x), p = this.series.coordinateToPrice(y);
    if (l == null || p == null || !this.keys.length) return null;
    return this._lp(l, p);
  };
  THDraw.prototype._lp = function (l, p) {        // a logical position + price -> a stored point
    var last = this.keys.length - 1, i = Math.round(l);
    if (i < 0) i = 0;
    if (i > last) i = last;
    return {t: this.keys[i], o: l - i, p: p};
  };
  THDraw.prototype._local = function (ev) {
    var r = this.el.getBoundingClientRect();
    return {x: ev.clientX - r.left, y: ev.clientY - r.top};
  };

  // ---- painting ----------------------------------------------------------------------------------------------
  THDraw.prototype._schedule = function () {
    var self = this;
    if (this.raf) return;
    this.raf = requestAnimationFrame(function () { self.raf = 0; self.redraw(); });
  };
  THDraw.prototype.redraw = function () {
    var cv = this.cv, w = this.el.clientWidth, h = this.el.clientHeight;
    if (!w || !h) return;
    var bw = this.bar.offsetWidth;                 // the rail's width (one column, or two on a short chart)
    if (bw !== this.barW) { this.barW = bw; if (this.opts.onLayout) { try { this.opts.onLayout(bw); } catch (e) { /* ignore */ } } }
    var dpr = window.devicePixelRatio || 1;
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
      cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
      cv.style.width = w + 'px'; cv.style.height = h + 'px';
    }
    var ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    var self = this;
    if (this.showOthers) {
      this.others.forEach(function (m) {
        (m.shapes || []).forEach(function (d) {
          ctx.save(); ctx.globalAlpha = 0.5;
          self._paint(ctx, d, w, h, false, m.name);
          ctx.restore();
        });
      });
    }
    this.shapes.forEach(function (d, i) { self._paint(ctx, d, w, h, i === self.sel || i === self.hover); });
    if (this.pending) this._paint(ctx, this.pending, w, h, true);
    if (this.measure) this._paintMeasure(ctx, this.measure, w, h);
  };
  THDraw.prototype._stroke = function (ctx, d, sel) {
    ctx.strokeStyle = d.c || DEF.c;
    ctx.lineWidth = (d.w || DEF.w) + (sel ? 0.8 : 0);
    ctx.setLineDash(d.s === 'dash' ? [6, 4] : []);
  };
  THDraw.prototype._tag = function (ctx, x, y, text, bg, fg, align) {
    ctx.save();
    ctx.setLineDash([]);
    ctx.font = '11px system-ui, sans-serif';
    var tw = ctx.measureText(text).width + 8, th = 16;
    var x0 = align === 'right' ? x - tw : (align === 'center' ? x - tw / 2 : x);
    var y0 = Math.max(0, Math.min(this.el.clientHeight - th, y - th / 2));
    ctx.fillStyle = bg;
    ctx.beginPath(); ctx.rect(x0, y0, tw, th); ctx.fill();
    ctx.fillStyle = fg || '#0b1220';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, x0 + 4, y0 + th / 2);
    ctx.restore();
  };
  THDraw.prototype._handle = function (ctx, x, y, c) {
    ctx.save(); ctx.setLineDash([]);
    ctx.beginPath(); ctx.arc(x, y, 4, 0, Math.PI * 2);
    ctx.fillStyle = this.light ? '#ffffff' : '#0f172a'; ctx.fill();
    ctx.lineWidth = 1.5; ctx.strokeStyle = c; ctx.stroke();
    ctx.restore();
  };
  THDraw.prototype._paint = function (ctx, d, w, h, sel, owner) {
    var c = d.c || DEF.c, ax, ay, bx, by, x, y;
    if (d.type === 'trade') return;              // the MATP chart's own setup tool: not painted here
    if (d.type === 'hline') {
      y = this.yOf(d.p); if (y == null) return;
      this._stroke(ctx, d, sel);
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
      this._tag(ctx, w - 2, y, f2(d.p), c, '#0b1220', 'right');
      if (owner) this._tag(ctx, 4, y, owner, rgba(c, 0.85), '#0b1220');
      if (sel) this._handle(ctx, w / 2, y, c);
      return;
    }
    if (d.type === 'vline') {
      x = this.xOf(d.a); if (x == null) return;
      this._stroke(ctx, d, sel);
      ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
      this._tag(ctx, x, h - 9, String(this._label(d.a)), c, '#0b1220', 'center');
      if (owner) this._tag(ctx, x + 4, 12, owner, rgba(c, 0.85), '#0b1220');
      if (sel) this._handle(ctx, x, h / 2, c);
      return;
    }
    if (d.type === 'text') {
      x = this.xOf(d.a); y = this.yOf(d.a.p);
      if (x == null || y == null) return;
      ctx.save(); ctx.setLineDash([]);
      ctx.font = '12px system-ui, sans-serif';
      var tw = ctx.measureText(d.text || '').width + 10;
      ctx.fillStyle = this.light ? 'rgba(255,255,255,.85)' : 'rgba(15,23,42,.85)';
      ctx.beginPath(); ctx.rect(x + 6, y - 10, tw, 20); ctx.fill();
      if (sel) { ctx.strokeStyle = c; ctx.lineWidth = 1; ctx.stroke(); }
      ctx.fillStyle = c; ctx.textBaseline = 'middle'; ctx.fillText(d.text || '', x + 11, y);
      ctx.restore();
      if (owner) this._tag(ctx, x + 6, y + 20, owner, rgba(c, 0.85), '#0b1220');
      this._handle(ctx, x, y, c);
      return;
    }
    ax = this.xOf(d.a); ay = this.yOf(d.a.p); bx = this.xOf(d.b); by = this.yOf(d.b.p);
    if (ax == null || ay == null || bx == null || by == null) return;
    if (d.type === 'rect') {
      this._stroke(ctx, d, sel);
      ctx.fillStyle = rgba(c, 0.12);
      ctx.beginPath(); ctx.rect(Math.min(ax, bx), Math.min(ay, by), Math.abs(bx - ax), Math.abs(by - ay));
      ctx.fill(); ctx.stroke();
    } else if (d.type === 'fib') {
      var top = Math.min(ay, by), x0 = Math.min(ax, bx), x1 = Math.max(ax, bx), self = this;
      ctx.save(); ctx.setLineDash([3, 3]); ctx.lineWidth = 1; ctx.strokeStyle = rgba(c, 0.8);
      ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(bx, by); ctx.stroke(); ctx.restore();
      var prevY = null, prevC = null;
      FIB.forEach(function (r) {
        var p = d.a.p + (d.b.p - d.a.p) * r, yy = self.yOf(p), lc = FIB_C[String(r)];
        if (yy == null) return;
        if (prevY != null) { ctx.fillStyle = rgba(lc, 0.06); ctx.beginPath(); ctx.rect(x0, Math.min(prevY, yy), x1 - x0, Math.abs(yy - prevY)); ctx.fill(); }
        ctx.save(); ctx.setLineDash(d.s === 'dash' ? [6, 4] : []); ctx.lineWidth = (d.w || 1) + (sel ? 0.6 : 0); ctx.strokeStyle = lc;
        ctx.beginPath(); ctx.moveTo(x0, yy); ctx.lineTo(x1, yy); ctx.stroke(); ctx.restore();
        self._tag(ctx, x0, yy, r + ' (' + f2(p) + ')', rgba(lc, 0.9), '#0b1220');
        prevY = yy; prevC = lc;
      });
      void prevC; void top;
    } else {
      var seg = extend(ax, ay, bx, by, w, h, d.type);
      this._stroke(ctx, d, sel);
      ctx.beginPath(); ctx.moveTo(seg[0], seg[1]); ctx.lineTo(seg[2], seg[3]); ctx.stroke();
    }
    if (owner) this._tag(ctx, ax + 4, ay - 10, owner, rgba(c, 0.85), '#0b1220');
    if (sel) { this._handle(ctx, ax, ay, c); this._handle(ctx, bx, by, c); }
  };
  THDraw.prototype._label = function (pt) {
    var i = this._idx(pt.t), b = i >= 0 ? this.bars[i] : null;
    if (!b) return pt.t;
    var t = b.time;
    if (typeof t === 'number') { var dt = new Date(t * 1000); return dt.toISOString().slice(0, 16).replace('T', ' '); }
    if (t && typeof t === 'object' && t.year) return t.year + '-' + ('0' + t.month).slice(-2) + '-' + ('0' + t.day).slice(-2);
    return String(t);
  };
  THDraw.prototype._paintMeasure = function (ctx, m, w, h) {
    var ax = this.xOf(m.a), ay = this.yOf(m.a.p), bx = this.xOf(m.b), by = this.yOf(m.b.p);
    if (ax == null || ay == null || bx == null || by == null) return;
    var up = m.b.p >= m.a.p, col = up ? '#26a69a' : '#ef5350';
    ctx.save(); ctx.setLineDash([]);
    ctx.fillStyle = rgba(col, 0.12); ctx.strokeStyle = rgba(col, 0.9); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.rect(Math.min(ax, bx), Math.min(ay, by), Math.abs(bx - ax), Math.abs(by - ay)); ctx.fill(); ctx.stroke();
    ctx.restore();
    var dp = m.b.p - m.a.p, pc = m.a.p ? dp / m.a.p * 100 : 0;
    var la = this._lOf(m.a), lb = this._lOf(m.b), bars = (la != null && lb != null) ? Math.round(Math.abs(lb - la)) : 0;
    var text = (dp >= 0 ? '+' : '') + f2(dp) + ' (' + (pc >= 0 ? '+' : '') + pc.toFixed(2) + ' %) · ' + bars + ' bar' + (bars === 1 ? '' : 's');
    var ty = up ? Math.min(ay, by) - 12 : Math.max(ay, by) + 12;
    this._tag(ctx, (ax + bx) / 2, Math.max(10, Math.min(h - 10, ty)), text, col, '#ffffff', 'center');
  };

  // ---- hit-testing -------------------------------------------------------------------------------------------
  THDraw.prototype._hitShape = function (d, x, y, w, h) {
    // returns 'a' | 'b' | 'body' | null
    var ax, ay, bx, by, px, py;
    if (d.type === 'trade') return null;
    if (d.type === 'hline') { py = this.yOf(d.p); return py != null && Math.abs(py - y) <= HIT ? 'body' : null; }
    if (d.type === 'vline') { px = this.xOf(d.a); return px != null && Math.abs(px - x) <= HIT ? 'body' : null; }
    if (d.type === 'text') {
      px = this.xOf(d.a); py = this.yOf(d.a.p);
      if (px == null || py == null) return null;
      if (Math.abs(px - x) <= HIT && Math.abs(py - y) <= HIT) return 'a';
      var tw = (d.text || '').length * 7 + 10;
      return (x >= px + 6 && x <= px + 6 + tw && y >= py - 10 && y <= py + 10) ? 'body' : null;
    }
    ax = this.xOf(d.a); ay = this.yOf(d.a.p); bx = this.xOf(d.b); by = this.yOf(d.b.p);
    if (ax == null || ay == null || bx == null || by == null) return null;
    if (Math.abs(ax - x) <= HIT + 1 && Math.abs(ay - y) <= HIT + 1) return 'a';
    if (Math.abs(bx - x) <= HIT + 1 && Math.abs(by - y) <= HIT + 1) return 'b';
    if (d.type === 'rect') {
      var x0 = Math.min(ax, bx), x1 = Math.max(ax, bx), y0 = Math.min(ay, by), y1 = Math.max(ay, by);
      var onEdge = (Math.abs(x - x0) <= HIT || Math.abs(x - x1) <= HIT) && y >= y0 - HIT && y <= y1 + HIT ||
                   (Math.abs(y - y0) <= HIT || Math.abs(y - y1) <= HIT) && x >= x0 - HIT && x <= x1 + HIT;
      return onEdge ? 'body' : null;
    }
    if (d.type === 'fib') {
      var xa = Math.min(ax, bx), xb = Math.max(ax, bx), self = this, hitL = false;
      FIB.forEach(function (r) { var yy = self.yOf(d.a.p + (d.b.p - d.a.p) * r); if (yy != null && Math.abs(yy - y) <= HIT && x >= xa - HIT && x <= xb + HIT) hitL = true; });
      return (hitL || distSeg(x, y, ax, ay, bx, by) <= HIT) ? 'body' : null;
    }
    var seg = extend(ax, ay, bx, by, w, h, d.type);
    return distSeg(x, y, seg[0], seg[1], seg[2], seg[3]) <= HIT ? 'body' : null;
  };
  THDraw.prototype._hit = function (x, y) {
    var w = this.el.clientWidth, h = this.el.clientHeight;
    for (var i = this.shapes.length - 1; i >= 0; i--) {
      var part = this._hitShape(this.shapes[i], x, y, w, h);
      if (part) return {i: i, part: part};
    }
    return null;
  };

  // ---- pointer -----------------------------------------------------------------------------------------------
  THDraw.prototype._blocked = function () { return !!(this.opts.blocked && this.opts.blocked()); };
  THDraw.prototype._lock = function (on) {
    try { this.chart.applyOptions({handleScroll: !on, handleScale: !on}); } catch (e) { /* ignore */ }
  };
  THDraw.prototype._down = function (ev) {
    if (ev.button !== 0) return;
    if (this.panel && this.panel.contains(ev.target)) return;
    if (this.editor && this.editor.contains(ev.target)) return;
    if (this.bar.contains(ev.target)) return;
    if (this._blocked()) return;
    this._closePanel();
    var q = this._local(ev);
    this.down = q;
    if (this.measure) { this.measure = null; this._schedule(); }
    if (this.tool === 'cursor') {
      var g = this._hit(q.x, q.y);
      if (!g) return;
      var d = this.shapes[g.i];
      this.sel = g.i;
      this.grab = {i: g.i, part: g.part, orig: JSON.parse(JSON.stringify(d)), l: this.ts.coordinateToLogical(q.x), p: this.series.coordinateToPrice(q.y), moved: false};
      ev.preventDefault(); ev.stopPropagation();
      this._lock(true);
      try { this.el.setPointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
      this._schedule();
      return;
    }
    if (!DRAG_TOOLS[this.tool]) return;
    var a = this.toPoint(q.x, q.y);
    if (!a) return;
    this.pending = this.tool === 'measure' ? null : {type: this.tool, a: a, b: a};
    if (this.tool === 'measure') this.measure = {a: a, b: a, live: true};
    ev.preventDefault(); ev.stopPropagation();
    this._lock(true);
    try { this.el.setPointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
  };
  THDraw.prototype._move = function (ev) {
    var q = this._local(ev);
    if (this.grab) {
      ev.preventDefault();
      this._drag(q.x, q.y);
      this._schedule();
      return;
    }
    if (this.pending || (this.measure && this.measure.live)) {
      ev.preventDefault();
      var b = this.toPoint(q.x, q.y);
      if (b) { if (this.pending) this.pending.b = b; else this.measure.b = b; }
      this._schedule();
      return;
    }
    if (this.tool === 'cursor' && !this._blocked()) {
      var g = this._hit(q.x, q.y), was = this.hover;
      this.hover = g ? g.i : -1; this.hoverPart = g ? g.part : null;
      this.el.style.cursor = g ? (g.part === 'body' ? 'move' : 'crosshair') : '';
      if (was !== this.hover) this._schedule();
    } else if (this.tool !== 'cursor') {
      this.el.style.cursor = 'crosshair';
    }
  };
  THDraw.prototype._drag = function (x, y) {
    var g = this.grab, d = this.shapes[g.i], o = g.orig;
    if (!d) return;
    g.moved = true;
    var l = this.ts.coordinateToLogical(x), p = this.series.coordinateToPrice(y);
    if (l == null || p == null) return;
    var dl = l - g.l, dp = p - g.p;
    function shift(pt, self) { var l0 = self._lOf(pt); return l0 == null ? pt : self._lp(l0 + dl, pt.p + dp); }
    if (d.type === 'hline') { d.p = o.p + dp; return; }
    if (d.type === 'vline') { var l0 = this._lOf(o.a); if (l0 != null) d.a = this._lp(l0 + dl, o.a.p); return; }
    if (g.part === 'a') { d.a = this.toPoint(x, y) || d.a; return; }
    if (g.part === 'b') { d.b = this.toPoint(x, y) || d.b; return; }
    d.a = shift(o.a, this);
    if (o.b) d.b = shift(o.b, this);
  };
  THDraw.prototype._up = function (ev) {
    var q = this._local(ev);
    try { this.el.releasePointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
    if (this.grab) {
      var moved = this.grab.moved;
      this.grab = null; this._lock(false);
      if (moved) this.save();
      this._schedule();
      return;
    }
    if (this.measure && this.measure.live) {
      var mb = this.toPoint(q.x, q.y);
      if (mb) this.measure.b = mb;
      this.measure.live = false;
      this._lock(false);
      this._setTool('cursor');
      this._schedule();
      return;
    }
    if (!this.pending) return;
    var moved2 = this.down && (Math.abs(q.x - this.down.x) > 4 || Math.abs(q.y - this.down.y) > 4);
    if (moved2) {
      var b = this.toPoint(q.x, q.y);              // land on the release point, not the last pointermove
      if (b) this.pending.b = b;
      this.shapes.push(this.pending);
      this.sel = this.shapes.length - 1;
      this.save();
    }
    this.pending = null; this._lock(false);
    this._setTool('cursor');
    this._schedule();
  };
  THDraw.prototype._click = function (ev) {
    if (this.bar.contains(ev.target) || (this.panel && this.panel.contains(ev.target)) || (this.editor && this.editor.contains(ev.target))) return;
    var q = this._local(ev);
    if (this.down && (Math.abs(q.x - this.down.x) > 4 || Math.abs(q.y - this.down.y) > 4)) return;   // that was a drag
    if (this._blocked()) return;
    if (this.tool === 'hline') {
      var p = this.series.coordinateToPrice(q.y);
      if (p != null) { this.shapes.push({type: 'hline', p: p}); this.sel = this.shapes.length - 1; this.save(); }
      this._setTool('cursor'); this._schedule(); return;
    }
    if (this.tool === 'vline') {
      var a = this.toPoint(q.x, q.y);
      if (a) { this.shapes.push({type: 'vline', a: a}); this.sel = this.shapes.length - 1; this.save(); }
      this._setTool('cursor'); this._schedule(); return;
    }
    if (this.tool === 'text') {
      var at = this.toPoint(q.x, q.y);
      this._setTool('cursor');
      if (at) this._editText(null, at, q.x, q.y);
      return;
    }
    if (this.tool === 'erase') {
      var g = this._hit(q.x, q.y);
      if (g) { this.shapes.splice(g.i, 1); this.sel = -1; this.hover = -1; this.save(); this._schedule(); }
      return;
    }
    if (this.tool !== 'cursor') return;
    var hit = this._hit(q.x, q.y);
    this.sel = hit ? hit.i : -1;
    this._schedule();
  };
  THDraw.prototype._dbl = function (ev) {
    if (this.bar.contains(ev.target) || (this.panel && this.panel.contains(ev.target)) || (this.editor && this.editor.contains(ev.target))) return;
    if (this.tool !== 'cursor' || this._blocked()) return;
    var q = this._local(ev), g = this._hit(q.x, q.y);
    if (!g) return;
    ev.preventDefault(); ev.stopPropagation();
    this.sel = g.i;
    var d = this.shapes[g.i];
    if (d.type === 'text') { this._editText(g.i, d.a, q.x, q.y); return; }
    this._openPanel(g.i, q.x, q.y);
  };
  THDraw.prototype._key = function (ev) {
    if (!this.el.isConnected) { document.removeEventListener('keydown', this._on.key); return; }
    var tag = ev.target && ev.target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (ev.target && ev.target.isContentEditable)) return;
    if (!this.hovered) return;
    if (ev.altKey && !ev.ctrlKey && !ev.metaKey && KEYS[ev.key.toLowerCase()]) {
      ev.preventDefault(); this._setTool(KEYS[ev.key.toLowerCase()]); return;
    }
    if (ev.key === 'Escape') {
      if (this.panel) { this._closePanel(); return; }
      if (this.measure) { this.measure = null; this._schedule(); }
      this.pending = null; this.sel = -1; this._setTool('cursor'); this._schedule(); return;
    }
    if ((ev.key === 'Delete' || ev.key === 'Backspace') && this.sel >= 0 && this.shapes[this.sel]) {
      ev.preventDefault();
      this._closePanel();
      this.shapes.splice(this.sel, 1); this.sel = -1; this.hover = -1; this.save(); this._schedule();
    }
  };

  // ---- the toolbar, the text box, the properties panel ------------------------------------------------------
  THDraw.prototype._bar = function () {
    var self = this;
    var bar = document.createElement('div');
    bar.className = 'th-draw-bar';
    // a short chart wraps the rail into a second column rather than running past the plot
    bar.style.cssText = 'position:absolute;left:4px;top:4px;z-index:6;display:flex;flex-direction:column;flex-wrap:wrap;gap:3px;' +
                        'max-height:calc(100% - 8px);opacity:.85;transition:opacity .15s';
    bar.addEventListener('mouseenter', function () { bar.style.opacity = '1'; });
    bar.addEventListener('mouseleave', function () { bar.style.opacity = '.85'; });
    this.btns = {};
    TOOLS.forEach(function (tl) {
      var b = document.createElement('button');
      b.type = 'button'; b.textContent = tl.g; b.title = tl.t; b.setAttribute('data-tool', tl.id);
      b.addEventListener('click', function (ev) {
        ev.preventDefault(); ev.stopPropagation();
        if (tl.id === 'clear') {
          if (self.shapes.length && window.confirm('Delete all ' + self.shapes.length + ' of my drawing(s) on ' + self.symbol + '?')) {
            self._closePanel(); self.shapes = []; self.sel = -1; self.hover = -1; self.save(); self._schedule();
          }
          return;
        }
        if (tl.id === 'others') {
          self.showOthers = !self.showOthers; ls('th:drawOthers', self.showOthers ? '1' : '0');
          if (self.showOthers) self.loadOthers(); else { self.others = []; self._schedule(); }
          self._styleBar(); return;
        }
        self._setTool(self.tool === tl.id ? 'cursor' : tl.id);
      });
      ['pointerdown', 'pointerup', 'dblclick', 'wheel'].forEach(function (t) { b.addEventListener(t, function (e) { e.stopPropagation(); }); });
      bar.appendChild(b);
      self.btns[tl.id] = b;
    });
    var pip = document.createElement('span');
    pip.className = 'th-draw-pip';
    pip.style.cssText = 'width:6px;height:6px;border-radius:50%;margin:3px auto 0;background:transparent;transition:background .2s';
    bar.appendChild(pip);
    this.pipEl = pip;
    this.el.appendChild(bar);
    this.bar = bar;
    this._styleBar();
  };
  THDraw.prototype._styleBar = function () {
    var self = this, light = this.light;
    Object.keys(this.btns).forEach(function (id) {
      var b = self.btns[id], on = id === self.tool || (id === 'others' && self.showOthers);
      b.style.cssText = 'width:30px;height:30px;line-height:1;font-size:15px;border-radius:6px;display:flex;align-items:center;' +
        'justify-content:center;cursor:pointer;padding:0;box-shadow:0 1px 3px rgba(0,0,0,.18);font-family:system-ui,sans-serif;' +
        'background:' + (light ? 'rgba(255,255,255,.97)' : 'rgba(15,23,42,.94)') + ';' +
        'border:1px solid ' + (on ? DEF.c : 'rgba(148,163,184,.55)') + ';color:' + (on ? DEF.c : (light ? '#334155' : '#cbd5e1')) + ';';
    });
  };
  THDraw.prototype._pip = function (s) {
    this.pipEl.style.background = s === 'saving' ? '#f59e0b' : (s === 'error' ? '#f43f5e' : 'transparent');
    this.pipEl.title = s === 'saving' ? 'Saving drawings…' : (s === 'error' ? 'The drawings could not be saved - they are on this device only' : '');
  };
  THDraw.prototype._setTool = function (t) {
    this.tool = t;
    this.el.style.cursor = t === 'cursor' ? '' : 'crosshair';
    this.el.setAttribute('data-draw-tool', t);
    this._styleBar();
  };
  THDraw.prototype._box = function (x, y) {
    var box = document.createElement('div');
    box.style.cssText = 'position:absolute;z-index:7;display:flex;align-items:center;gap:4px;padding:3px 5px;border-radius:5px;font-size:11px;' +
      'background:' + (this.light ? 'rgba(255,255,255,.98)' : '#0f172a') + ';color:' + (this.light ? '#0f172a' : '#e2e8f0') + ';' +
      'border:1px solid rgba(148,163,184,.5);box-shadow:0 2px 8px rgba(0,0,0,.25);font-family:system-ui,sans-serif';
    var w = this.el.clientWidth, h = this.el.clientHeight;
    box.style.left = Math.max(40, Math.min(w - 260, x + 8)) + 'px';
    box.style.top = Math.max(4, Math.min(h - 40, y + 8)) + 'px';
    ['pointerdown', 'pointerup', 'pointermove', 'click', 'dblclick', 'wheel', 'keydown'].forEach(function (t) { box.addEventListener(t, function (e) { e.stopPropagation(); }); });
    return box;
  };
  THDraw.prototype._editText = function (i, at, x, y) {
    var self = this;
    this._closeEditor(); this._closePanel();
    var box = this._box(x, y), inp = document.createElement('input');
    inp.type = 'text'; inp.maxLength = 200; inp.placeholder = 'note…';
    inp.value = i != null && this.shapes[i] ? (this.shapes[i].text || '') : '';
    inp.style.cssText = 'width:180px;padding:2px 5px;border-radius:3px;border:1px solid #334155;background:' + (this.light ? '#fff' : '#1e293b') + ';color:inherit;font-size:12px';
    inp.title = 'Enter keeps the note, Esc cancels';
    box.appendChild(inp);
    inp.addEventListener('keydown', function (e) {
      e.stopPropagation();
      if (e.key === 'Enter') {
        e.preventDefault();
        var txt = inp.value.trim();
        if (txt) {
          if (i != null && self.shapes[i]) self.shapes[i].text = txt;
          else { self.shapes.push({type: 'text', a: at, text: txt}); self.sel = self.shapes.length - 1; }
          self.save();
        }
        self._closeEditor(); self._schedule();
      } else if (e.key === 'Escape') { e.preventDefault(); self._closeEditor(); }
    });
    inp.addEventListener('blur', function () { setTimeout(function () { if (self.editor === box) self._closeEditor(); }, 150); });
    this.el.appendChild(box);
    this.editor = box;
    inp.focus(); inp.select();
  };
  THDraw.prototype._closeEditor = function () {
    if (this.editor && this.editor.parentNode) this.editor.parentNode.removeChild(this.editor);
    this.editor = null;
  };
  THDraw.prototype._openPanel = function (i, x, y) {
    var self = this, d = this.shapes[i];
    this._closePanel(); this._closeEditor();
    if (!d) return;
    var box = this._box(x, y);
    box.className = 'th-draw-panel';
    box.style.flexWrap = 'wrap'; box.style.maxWidth = '250px';
    // v4.298: the price(s) typed in - the first input is focused and selected, so a double-click then a number
    // moves the line without a mouse
    var first = null;
    function priceRow(label, get, set) {
      var wrap = document.createElement('label');
      wrap.style.cssText = 'display:flex;align-items:center;gap:4px;font-size:11px';
      var sp = document.createElement('span'); sp.textContent = label; sp.style.cssText = 'color:#94a3b8;min-width:14px';
      var inp = document.createElement('input');
      inp.type = 'number'; inp.step = '0.01'; inp.min = '0.01'; inp.value = (+get()).toFixed(2); inp.className = 'th-draw-price';
      inp.style.cssText = 'width:76px;padding:1px 4px;border-radius:3px;border:1px solid #334155;background:' +
                          (self.light ? '#fff' : '#1e293b') + ';color:inherit;font-size:11px;font-variant-numeric:tabular-nums';
      inp.title = 'Type the price - Enter applies, Esc closes';
      inp.addEventListener('keydown', function (e) {
        e.stopPropagation();
        if (e.key === 'Enter') {
          e.preventDefault();
          var v = parseFloat(inp.value);
          if (v > 0) { set(v); self.save(); self._schedule(); }
          self._closePanel();
        } else if (e.key === 'Escape') { e.preventDefault(); self._closePanel(); }
      });
      inp.addEventListener('change', function () { var v = parseFloat(inp.value); if (v > 0) { set(v); self.save(); self._schedule(); } });
      wrap.appendChild(sp); wrap.appendChild(inp);
      box.appendChild(wrap);
      if (!first) first = inp;
    }
    if (d.type === 'hline') priceRow('Price', function () { return d.p; }, function (v) { d.p = v; });
    else if (d.type === 'text') priceRow('Price', function () { return d.a.p; }, function (v) { d.a.p = v; });
    else if (d.type !== 'vline') {
      priceRow('A', function () { return d.a.p; }, function (v) { d.a.p = v; });
      priceRow('B', function () { return d.b.p; }, function (v) { d.b.p = v; });
    }
    function btn(label, title, on, fn) {
      var b = document.createElement('button'); b.type = 'button'; b.textContent = label; b.title = title;
      b.style.cssText = 'padding:1px 6px;border-radius:3px;border:1px solid ' + (on ? DEF.c : 'rgba(148,163,184,.5)') + ';background:transparent;color:inherit;font-size:11px;cursor:pointer';
      b.addEventListener('click', function (e) { e.preventDefault(); e.stopPropagation(); fn(); self._openPanel(i, x, y); });
      return b;
    }
    var sw = document.createElement('div'); sw.style.cssText = 'display:flex;gap:3px;flex-basis:100%';
    SWATCHES.forEach(function (c) {
      var s = document.createElement('button'); s.type = 'button'; s.title = c;
      s.style.cssText = 'width:16px;height:16px;border-radius:3px;cursor:pointer;background:' + c + ';border:2px solid ' + ((d.c || DEF.c) === c ? '#fff' : 'transparent');
      s.addEventListener('click', function (e) { e.preventDefault(); e.stopPropagation(); d.c = c; self.save(); self._schedule(); self._openPanel(i, x, y); });
      sw.appendChild(s);
    });
    box.appendChild(sw);
    [1, 2, 3].forEach(function (wv) {
      box.appendChild(btn(wv + 'px', 'Line width', Math.round(d.w || DEF.w) === wv, function () { d.w = wv; self.save(); self._schedule(); }));
    });
    box.appendChild(btn('solid', 'Solid line', (d.s || 'solid') === 'solid', function () { d.s = 'solid'; self.save(); self._schedule(); }));
    box.appendChild(btn('dashed', 'Dashed line', d.s === 'dash', function () { d.s = 'dash'; self.save(); self._schedule(); }));
    var del = document.createElement('button'); del.type = 'button'; del.textContent = 'Delete'; del.title = 'Delete this drawing (Delete key)';
    del.style.cssText = 'margin-left:auto;padding:1px 6px;border-radius:3px;border:1px solid #f43f5e;background:transparent;color:#fb7185;font-size:11px;cursor:pointer';
    del.addEventListener('click', function (e) {
      e.preventDefault(); e.stopPropagation();
      self._closePanel(); self.shapes.splice(i, 1); self.sel = -1; self.hover = -1; self.save(); self._schedule();
    });
    box.appendChild(del);
    this.el.appendChild(box);
    this.panel = box;
    if (first) { first.focus(); first.select(); }
  };
  THDraw.prototype._closePanel = function () {
    if (this.panel && this.panel.parentNode) this.panel.parentNode.removeChild(this.panel);
    this.panel = null;
  };

  THDraw.TOOLS = TOOLS;
  THDraw.FIB = FIB;
  window.THDraw = THDraw;
})();
