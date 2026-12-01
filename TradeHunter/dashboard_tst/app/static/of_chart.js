/* TradeHunter - the Option Finder's price chart (v4.276 / v4.277 / v4.286).
 *
 * Daily candles of a ticker with the Entry / Target / Worst prices as lines the member DRAGS; used by
 * the finder tab (under its price bar) and by the chart's own window (/options/finder-chart), so there
 * is one copy of the chart code. The chart knows nothing about the finder: it is given bars and prices
 * (setBars / setPrices) and reports a drag through onDrag(kind, price); the pages decide what that means.
 *
 * v4.286 (user: "in the TV chart in the option finder, i need to show the ATR(14). I also need to show the
 * EMA20 Red, EMA50 Green, EMA 200 Purple"): three EMA lines over the candles (TradingView's EMA: seeded with
 * the SMA of the first N closes, then alpha = 2 / (N + 1)) and ATR(14) (Wilder's smoothing of the true range)
 * in a legend at the chart's top-left - the hovered bar's figures, else the last bar's. The figures are
 * computed here from the bars given (no server call); indAt(time) / lastInd() hand them to a page.
 * Also v4.286 (user: "show the earnings in the chart, just same symbol used in tradingview" / "the Entry SL and
 * target when double clicked in the chart i need to be able to edit the value"): setEarnings(past, next) puts
 * TradingView's "E" badges ON THE TIME AXIS (user, 2026-12-01: "the earning should be in the x axis like the
 * tradingview style") - a boxed E at each past earnings date, a dashed purple E plus a dashed vertical line at the
 * upcoming one, placed by timeToCoordinate and re-placed as the chart scrolls - and a DOUBLE-CLICK on a line opens
 * a box at the line to type its price (Enter applies through onDrag, Esc cancels).
 *
 *   var c = new THFinderChart(el, {onDrag: function (k, price) {...}, onUnlock: function () {...}});
 *   THFinderChart.load(libUrl).then(function () { c.setBars(bars); c.setPrices({entry, target, worst, lock, levels}); });
 *
 * lock = true means the entry follows the last price (drawn dashed); a drag on it calls onUnlock first.
 * v4.293 (user: "when double click on entry, i need to be able to click a button to make the SL to be 1ATR"): the
 * Entry's and the Worst's price box carry a "SL = 1 ATR" button that puts the Worst case (the stop) one ATR(14) of
 * the last bar from the Entry - below it for a long (the Target above the Entry), above it otherwise - through
 * onDrag, as a drag would; an Entry typed in the box first counts as the Entry.
 * The price scale always includes the three lines, so a far target never falls off the chart.
 * v4.295 (CHART_DRAWINGS_DESIGN.md): attachDraw(symbol) mounts the shared drawing layer (/static/th_draw.js, the
 * TradingView tools) on this chart; the layer's shapes are the member's drawings of that ticker, the same list the
 * Watchlist chart shows. The Entry / Target / Worst drag keeps its capture-phase priority; while a drawing tool is
 * active or a shape is grabbed (draw.busy()) the lines are not grabbed, and while a line is dragged the layer is
 * blocked.
 * v4.297 (user: "it does not show in the option finder chart"): levels.as_of (when the MATP was calculated) puts a
 * small orange "cal dd.mm.yyyy" under the MATP label on the price axis, as the Watchlist chart has since v4.296.
 */
(function () {
  var COLORS = {entry: '#38bdf8', target: '#34d399', worst: '#fb7185'};
  var WORDS = {entry: 'Entry', target: 'Target', worst: 'Worst'};
  var LVL_COLORS = {matp: '#f97316', mbp: '#16a34a'};
  function calWords(iso) {                         // v4.297: "cal 28.11.2026" - the member's local day of a UTC stamp
    if (!iso) return '';
    var d = new Date(/Z|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + 'Z');
    if (isNaN(d.getTime())) return '';
    var p2 = function (n) { return (n < 10 ? '0' : '') + n; };
    return 'cal ' + p2(d.getDate()) + '.' + p2(d.getMonth() + 1) + '.' + d.getFullYear();
  }
  var EMAS = [{n: 20, color: '#ef4444'}, {n: 50, color: '#22c55e'}, {n: 200, color: '#a855f7'}];   // red, green, purple
  var ATR_N = 14;
  var libPromise = null;

  function ema(closes, n) {                      // TradingView's EMA: the SMA of the first n closes seeds it
    var out = new Array(closes.length).fill(null), k = 2 / (n + 1), sum = 0;
    for (var i = 0; i < closes.length; i++) {
      sum += closes[i];
      if (i === n - 1) out[i] = sum / n;
      else if (i >= n) out[i] = closes[i] * k + out[i - 1] * (1 - k);
    }
    return out;
  }
  function atr(rows, n) {                        // Wilder's ATR: the SMA of the first n true ranges seeds it
    var out = new Array(rows.length).fill(null), tr = [], sum = 0;
    for (var i = 0; i < rows.length; i++) {
      var r = rows[i], prev = i ? rows[i - 1].close : null;
      var t = prev == null ? r.high - r.low : Math.max(r.high - r.low, Math.abs(r.high - prev), Math.abs(r.low - prev));
      tr.push(t);
      sum += t;
      if (i === n - 1) out[i] = sum / n;
      else if (i >= n) out[i] = (out[i - 1] * (n - 1) + t) / n;
    }
    return out;
  }

  function FinderChart(el, opts) {
    this.el = el;
    this.opts = opts || {};
    this.prices = {};
    this.lock = true;
    this.levels = {};
    this.lines = {};
    this.lvl = {};
    this.drag = null;
    this.bars = 0;
    this.rows = [];
    this.ind = {};                               // v4.286: {ema20, ema50, ema200, atr} arrays, one per bar
    this.emaSeries = {};
    this.earn = {past: [], next: null};
    this.editor = null;
    this._build();
    el.thFinderChart = this;                     // the instance from its element (a page's checks, the console)
  }

  FinderChart.load = function (url) {          // the chart library, once per page
    if (window.LightweightCharts) return Promise.resolve();
    if (!libPromise) libPromise = new Promise(function (res, rej) {
      var s = document.createElement('script');
      s.src = url; s.async = true;
      s.onload = function () { res(); };
      s.onerror = function () { libPromise = null; rej(new Error('the chart library did not load')); };
      document.head.appendChild(s);
    });
    return libPromise;
  };

  FinderChart.prototype._build = function () {
    var self = this, el = this.el, lightMode = document.documentElement.classList.contains('light');
    this.chart = LightweightCharts.createChart(el, {
      autoSize: true,
      layout: {background: {color: lightMode ? '#ffffff' : '#0b1220'}, textColor: lightMode ? '#334155' : '#94a3b8', fontSize: 11},
      grid: {vertLines: {color: 'rgba(148,163,184,.08)'}, horzLines: {color: 'rgba(148,163,184,.08)'}},
      rightPriceScale: {borderVisible: false}, timeScale: {borderVisible: false, rightOffset: 6}, crosshair: {mode: 0},
    });
    this.series = this.chart.addCandlestickSeries({
      upColor: '#26a69a', downColor: '#ef5350', borderVisible: false, wickUpColor: '#26a69a', wickDownColor: '#ef5350',   // v4.292: TradingView's candle colours
      autoscaleInfoProvider: function (orig) {                 // the scale always shows the three lines
        var r = orig(), vals = self._vals();
        if (!r || !r.priceRange || !vals.length) return r;
        return {priceRange: {minValue: Math.min.apply(null, vals.concat([r.priceRange.minValue])),
                             maxValue: Math.max.apply(null, vals.concat([r.priceRange.maxValue]))}, margins: r.margins};
      },
    });
    ['worst', 'entry', 'target'].forEach(function (k) {
      self.lines[k] = self.series.createPriceLine({price: 0, color: COLORS[k], lineWidth: 2, lineStyle: 0, axisLabelVisible: false, lineVisible: false, title: WORDS[k]});
    });
    // v4.286: the EMA lines (no last-value label or price line of their own: the scale stays the candles')
    EMAS.forEach(function (e) {
      self.emaSeries[e.n] = self.chart.addLineSeries({color: e.color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
                                                      crosshairMarkerVisible: false, autoscaleInfoProvider: function () { return null; }});
    });
    // the legend: EMA20 / EMA50 / EMA200 / ATR(14) of the hovered bar (else the last), in the chart's corner
    this.legend = document.createElement('div');
    this.legend.className = 'th-ofc-legend';
    this.legend.style.cssText = 'position:absolute;left:8px;top:6px;z-index:3;pointer-events:none;font-size:11px;line-height:1.4;' +
                                'font-variant-numeric:tabular-nums;color:' + (lightMode ? '#334155' : '#94a3b8') + ';white-space:nowrap';
    el.appendChild(this.legend);
    this.chart.subscribeCrosshairMove(function (param) {
      var i = null;
      if (param && param.time != null && param.logical != null) i = Math.round(param.logical);
      self._legend(i);
    });
    // v4.286: the earnings badges live in a layer over the time axis, re-placed as the chart scrolls or resizes
    this.axis = document.createElement('div');
    this.axis.className = 'th-ofc-axis';
    this.axis.style.cssText = 'position:absolute;left:0;right:0;top:0;bottom:0;z-index:2;pointer-events:none;overflow:hidden';
    el.appendChild(this.axis);
    this.chart.timeScale().subscribeVisibleLogicalRangeChange(function () { self._place(); });
    if (window.ResizeObserver) new ResizeObserver(function () { self._place(); }).observe(el);
    // the drag is caught before the chart's own handlers (capture), so a line is dragged and the chart is not panned
    el.addEventListener('pointerdown', function (ev) { self._down(ev); }, true);
    el.addEventListener('pointermove', function (ev) { self._move(ev); }, true);
    el.addEventListener('pointerup', function (ev) { self._up(ev); }, true);
    el.addEventListener('pointercancel', function (ev) { self._up(ev); }, true);
    el.addEventListener('dblclick', function (ev) { self._dbl(ev); }, true);   // v4.286: type a line's price
  };

  // v4.295: the drawing layer, once per chart; a later call switches its ticker (daily bars, the store's plain key)
  FinderChart.prototype.attachDraw = function (symbol) {
    var self = this;
    if (!window.THDraw) return null;
    if (this.draw) { this.draw.setSymbol(symbol, 'daily'); return this.draw; }
    this.draw = new window.THDraw(this.el, this.chart, this.series, {
      symbol: symbol, tf: 'daily',
      blocked: function () { return self.drag != null; },
      onLayout: function (barWidth) { self.legend.style.left = (barWidth + 12) + 'px'; }   // the rail sits where the legend was
    });
    if (this.rows && this.rows.length) this.draw.setBars(this.rows);
    return this.draw;
  };

  // v4.286: the earnings marks - TradingView's "E" under the bar of each past earnings date that has a bar; the
  // next date (no bar yet) is said in the legend. past = [{on, when}] or [dates], next = {date | on, when | days}.
  FinderChart.prototype.setEarnings = function (past, next) {
    this.earn = {past: (past || []).map(function (e) { return typeof e === 'string' ? {on: e} : e; }).filter(function (e) { return e && e.on; }),
                 next: next || null};
    this._marks();
    this._legend(null);
  };
  FinderChart.prototype._marks = function () {                // (re)build the badges; _place puts them at their x
    var self = this, axis = this.axis;
    if (!axis) return;
    axis.innerHTML = '';
    this.badges = [];
    if (!this.rows.length) return;
    var bg = document.documentElement.classList.contains('light') ? '#ffffff' : '#0b1220';
    var have = {};
    this.rows.forEach(function (r) { have[r.time] = true; });
    function when(e) { return e.when === 'bmo' ? ' before the open' : (e.when === 'amc' ? ' after the close' : ''); }
    this.earn.past.forEach(function (e) {
      if (!have[e.on]) return;
      var b = document.createElement('div');
      b.className = 'th-ofc-e';
      b.textContent = 'E';
      b.title = 'Earnings ' + e.on + when(e);
      b.style.cssText = 'position:absolute;width:15px;height:15px;line-height:13px;text-align:center;font-size:10px;font-weight:600;' +
                        'border:1px solid #64748b;border-radius:3px;color:#64748b;background:' + bg + ';pointer-events:auto;transform:translateX(-50%)';
      axis.appendChild(b);
      self.badges.push({el: b, time: e.on, ahead: 0});
    });
    var n = this.earn.next, d = n && (n.date || n.on);
    if (d && !have[d]) {                                   // the upcoming date: no bar yet, so days ahead of the last bar
      var last = this.rows[this.rows.length - 1].time, ahead = weekdaysBetween(last, d);
      if (ahead > 0 && ahead < 400) {
        var b2 = document.createElement('div');
        b2.className = 'th-ofc-e th-ofc-e-next';
        b2.textContent = 'E';
        b2.title = 'Next earnings ' + d + when(n) + (n.days != null ? ' (in ' + n.days + ' days)' : '');
        b2.style.cssText = 'position:absolute;width:15px;height:15px;line-height:13px;text-align:center;font-size:10px;font-weight:600;' +
                           'border:1px dashed #a855f7;border-radius:3px;color:#a855f7;background:' + bg + ';pointer-events:auto;transform:translateX(-50%)';
        axis.appendChild(b2);
        var line = document.createElement('div');          // TradingView's dashed vertical line at the upcoming date
        line.className = 'th-ofc-e-line';
        line.style.cssText = 'position:absolute;top:0;width:0;border-left:1px dashed rgba(168,85,247,.55);pointer-events:none';
        axis.appendChild(line);
        self.badges.push({el: b2, line: line, time: d, ahead: ahead});
        if (ahead <= 60) {                                 // room on the right for it, as TradingView leaves
          try { this.chart.timeScale().applyOptions({rightOffset: ahead + 5}); } catch (err) { /* ignore */ }
        }
      }
    }
    this._place();
  };

  function weekdaysBetween(a, b) {                        // trading days from a (exclusive) to b (inclusive), roughly
    var da = new Date(a + 'T00:00:00Z'), db = new Date(b + 'T00:00:00Z'), n = 0;
    if (!(db > da)) return 0;
    for (var t = new Date(da); t < db;) {
      t.setUTCDate(t.getUTCDate() + 1);
      var wd = t.getUTCDay();
      if (wd !== 0 && wd !== 6) n++;
      if (n > 400) break;
    }
    return n;
  }

  FinderChart.prototype._place = function () {           // the badges at their dates' x, just above the time axis
    this._placeCal();                                          // v4.297: the MATP "cal" tag rides along
    var self = this;
    if (!this.axis || !this.badges || !this.badges.length) return;
    var ts = this.chart.timeScale(), h = this.el.clientHeight, axisH = 0, spacing = 0, lastX = null;
    try { axisH = ts.height() || 0; } catch (err) { axisH = 26; }
    try { spacing = ts.options().barSpacing || 0; } catch (err) { spacing = 0; }
    if (this.rows.length) { try { lastX = ts.timeToCoordinate(this.rows[this.rows.length - 1].time); } catch (err) { lastX = null; } }
    var bottom = axisH + 2, w = this.el.clientWidth;
    this.badges.forEach(function (b) {
      var x = null;
      if (b.ahead) { if (lastX != null && spacing) x = lastX + b.ahead * spacing; }
      else { try { x = ts.timeToCoordinate(b.time); } catch (err) { x = null; } }
      var on = x != null && x >= -8 && x <= w + 8;
      b.el.style.display = on ? '' : 'none';
      if (on) { b.el.style.left = Math.round(x) + 'px'; b.el.style.bottom = bottom + 'px'; }
      if (b.line) {
        b.line.style.display = on ? '' : 'none';
        if (on) { b.line.style.left = Math.round(x) + 'px'; b.line.style.height = Math.max(0, h - axisH) + 'px'; }
      }
    });
  };
  FinderChart.prototype._nextEarnWords = function () {
    var n = this.earn.next;
    if (!n) return '';
    var d = n.date || n.on;
    if (!d) return '';
    var when = n.when === 'bmo' ? ' before the open' : (n.when === 'amc' ? ' after the close' : '');
    var days = n.days != null ? ' (' + (n.days === 0 ? 'today' : 'in ' + n.days + ' day' + (n.days === 1 ? '' : 's')) + ')' : '';
    return '<span style="color:#60a5fa">E</span> next ' + d + when + days;
  };

  // v4.286: a double-click on a line opens a small box at the line to TYPE its price. Enter applies it (through
  // onDrag, as a drag would - the Entry unlocks first, as a drag does); Esc, a click elsewhere or a blur cancels.
  FinderChart.prototype._dbl = function (ev) {
    if (this.editor && this.editor.contains(ev.target)) return;   // v4.294: a double-click inside the box is its own
    if (this.draw && this.draw.busy()) return;                   // v4.295: a drawing tool has the pointer
    if (!this._vals().length) return;
    var k = this._hit(this._y(ev));
    if (!k) return;
    ev.preventDefault(); ev.stopPropagation();
    this._edit(k);
  };
  FinderChart.prototype._edit = function (k) {
    var self = this;
    this._closeEditor();
    var v = this.prices[k], y = this.series.priceToCoordinate(v);
    if (!(v > 0) || y == null) return;
    var box = document.createElement('div');
    box.className = 'th-ofc-edit';
    box.style.cssText = 'position:absolute;right:64px;top:' + Math.max(0, Math.round(y) - 13) + 'px;z-index:5;display:flex;align-items:center;gap:4px;' +
                        'padding:2px 4px;border-radius:4px;background:#0f172a;border:1px solid ' + COLORS[k] + ';font-size:11px;color:#e2e8f0';
    box.innerHTML = '<b style="color:' + COLORS[k] + '">' + WORDS[k] + '</b>';
    var inp = document.createElement('input');
    inp.type = 'number'; inp.step = '0.01'; inp.min = '0.01'; inp.value = (+v).toFixed(2);
    inp.style.cssText = 'width:84px;padding:1px 4px;border-radius:3px;border:1px solid #334155;background:#1e293b;color:#f8fafc;font-size:11px;font-variant-numeric:tabular-nums';
    inp.title = 'Type the ' + WORDS[k] + ' price - Enter applies, Esc cancels';
    box.appendChild(inp);
    if (k === 'entry' || k === 'worst') {                        // v4.293: the stop one ATR from the Entry, one click
      var a = this._lastAtr();
      var btn = document.createElement('button');
      btn.type = 'button'; btn.className = 'th-ofc-atr'; btn.textContent = 'SL = 1 ATR';
      btn.style.cssText = 'padding:1px 6px;border-radius:3px;border:1px solid ' + COLORS.worst + ';background:transparent;color:' +
                          COLORS.worst + ';font-size:11px;cursor:pointer;white-space:nowrap';
      if (a > 0) {
        btn.title = 'Set the Worst case (the stop) one ATR(' + ATR_N + ') = ' + a.toFixed(2) + ' from the Entry' +
                    (k === 'entry' ? ' (the price typed here, once applied)' : '');
      } else {
        btn.disabled = true; btn.style.opacity = '0.45'; btn.style.cursor = 'default';
        btn.title = 'ATR(' + ATR_N + ') is not known yet - fewer than ' + (ATR_N + 1) + ' bars';
      }
      // a press on the button must not blur the input first (the blur closes the box before the click lands)
      ['pointerdown', 'mousedown'].forEach(function (t) { btn.addEventListener(t, function (e) { e.preventDefault(); e.stopPropagation(); }); });
      btn.addEventListener('click', function (e) {
        e.preventDefault(); e.stopPropagation();
        self._stopAtAtr(k === 'entry' ? parseFloat(inp.value) : 0, 1);
      });
      box.appendChild(btn);
    }
    inp.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') {
        e.preventDefault();
        var p = parseFloat(inp.value);
        if (p > 0) {
          if (k === 'entry' && self.lock && self.opts.onUnlock) self.opts.onUnlock();
          if (self.opts.onDrag) self.opts.onDrag(k, p);
        }
        self._closeEditor();
      } else if (e.key === 'Escape') { e.preventDefault(); self._closeEditor(); }
      e.stopPropagation();
    });
    inp.addEventListener('blur', function () { setTimeout(function () { if (self.editor === box) self._closeEditor(); }, 120); });
    ['pointerdown', 'pointermove', 'pointerup', 'dblclick', 'wheel'].forEach(function (t) { box.addEventListener(t, function (e) { e.stopPropagation(); }); });
    this.el.appendChild(box);
    this.editor = box;
    this.el.dataset.editing = k;
    inp.focus(); inp.select();
  };
  FinderChart.prototype._closeEditor = function () {
    if (this.editor && this.editor.parentNode) this.editor.parentNode.removeChild(this.editor);
    this.editor = null;
    delete this.el.dataset.editing;
  };

  // v4.293: ATR(14) of the last bar that has one (the newest bars always do once there are 15)
  FinderChart.prototype._lastAtr = function () {
    var a = this.ind && this.ind.atr;
    if (!a) return null;
    for (var i = a.length - 1; i >= 0; i--) if (a[i] != null && a[i] > 0) return a[i];
    return null;
  };
  // v4.293: the Worst case (the stop) `mult` ATR(14) from the Entry: below it for a long (the Target above the
  // Entry, or no Target yet), above it for a short. `typedEntry` > 0 is the Entry the member typed in the box and
  // is applied first (unlocking the Entry, as a drag does); the stop goes out through onDrag like any drag.
  FinderChart.prototype._stopAtAtr = function (typedEntry, mult) {
    var a = this._lastAtr();
    if (!(a > 0)) return;
    var entry = typedEntry > 0 ? typedEntry : this.prices.entry;
    if (!(entry > 0)) return;
    // the side from the lines as they stand (the Target against the current Entry), not the Entry just typed
    var long = !(this.prices.target > 0) || !(this.prices.entry > 0) || this.prices.target >= this.prices.entry;
    var worst = Math.round((long ? entry - mult * a : entry + mult * a) * 100) / 100;
    if (!(worst > 0)) return;
    if (typedEntry > 0 && Math.abs(typedEntry - this.prices.entry) >= 0.005) {   // v4.294: the box shows cents
      if (this.lock && this.opts.onUnlock) this.opts.onUnlock();
      if (this.opts.onDrag) this.opts.onDrag('entry', typedEntry);
    }
    if (this.opts.onDrag) this.opts.onDrag('worst', worst);
    this._closeEditor();
  };

  FinderChart.prototype._vals = function () {
    var p = this.prices;
    return ['entry', 'target', 'worst'].map(function (k) { return p[k]; }).filter(function (v) { return v > 0; });
  };

  FinderChart.prototype.setBars = function (bars) {           // [{time, open, high, low, close}]
    var self = this;
    var rows = (bars || []).filter(function (b) { return b && b.time && b.close != null; })
      .map(function (b) { return {time: b.time, open: +b.open, high: +b.high, low: +b.low, close: +b.close}; });
    this.series.setData(rows);
    this.rows = rows;
    this.bars = rows.length;
    if (this.draw) this.draw.setBars(rows);                  // v4.295: the drawings re-anchor to the new bars
    // v4.286: the indicators from the bars given
    var closes = rows.map(function (r) { return r.close; });
    this.ind = {atr: atr(rows, ATR_N)};
    EMAS.forEach(function (e) {
      var v = ema(closes, e.n);
      self.ind['ema' + e.n] = v;
      self.emaSeries[e.n].setData(rows.map(function (r, i) { return v[i] == null ? null : {time: r.time, value: v[i]}; })
                                      .filter(function (x) { return x; }));
    });
    if (rows.length) this.chart.timeScale().setVisibleLogicalRange({from: Math.max(0, rows.length - 130), to: rows.length + 6});
    this._marks();
    this._sync();
    this._legend(null);
    return rows.length;
  };

  FinderChart.prototype.indAt = function (i) {                // the indicators at bar index i (the last when null)
    if (!this.rows.length) return null;
    if (i == null || i < 0 || i >= this.rows.length) i = this.rows.length - 1;
    var r = this.rows[i], out = {time: r.time, close: r.close, atr: this.ind.atr ? this.ind.atr[i] : null};
    EMAS.forEach(function (e) { out['ema' + e.n] = this.ind['ema' + e.n] ? this.ind['ema' + e.n][i] : null; }, this);
    return out;
  };
  FinderChart.prototype.lastInd = function () { return this.indAt(null); };

  FinderChart.prototype._legend = function (i) {
    if (!this.legend) return;
    var x = this.indAt(i);
    if (!x) { this.legend.innerHTML = ''; return; }
    function f(v) { return v == null ? '-' : (v >= 1000 ? v.toLocaleString(undefined, {maximumFractionDigits: 2}) : v.toFixed(2)); }
    var parts = EMAS.map(function (e) {
      return '<span style="color:' + e.color + '">EMA' + e.n + '</span> ' + f(x['ema' + e.n]);
    });
    var pct = x.atr != null && x.close > 0 ? ' (' + (x.atr / x.close * 100).toFixed(1) + '%)' : '';
    parts.push('<span style="color:#fbbf24">ATR(' + ATR_N + ')</span> ' + f(x.atr) + pct);
    var ne = this._nextEarnWords();
    if (ne) parts.push(ne);
    this.legend.innerHTML = parts.join('&nbsp;&nbsp;') + (i != null && i < this.rows.length - 1 ? ' <span style="opacity:.6">' + x.time + '</span>' : '');
  };

  FinderChart.prototype.setPrices = function (p) {            // {entry, target, worst, lock, levels: {matp, mbp}}
    p = p || {};
    var before = JSON.stringify(this._vals());
    this.prices = {entry: +p.entry || 0, target: +p.target || 0, worst: +p.worst || 0};
    this.lock = !!p.lock;
    this.levels = p.levels || {};
    if (JSON.stringify(this._vals()) !== before) this._rescale();   // the scale is only recomputed on a data change
    this._sync();
  };

  FinderChart.prototype._rescale = function () {              // make the price scale include the lines again
    var ps = this.chart.priceScale('right');
    try { ps.applyOptions({autoScale: false}); ps.applyOptions({autoScale: true}); } catch (err) { /* ignore */ }
  };

  FinderChart.prototype._sync = function () {
    var self = this, ys = {};
    Object.keys(this.lines).forEach(function (k) {
      var v = self.prices[k], on = v > 0;
      self.lines[k].applyOptions({price: on ? v : 0, lineVisible: on, axisLabelVisible: on, lineStyle: (k === 'entry' && self.lock) ? 2 : 0});
      if (on) { var y = self.series.priceToCoordinate(v); if (y != null) ys[k] = Math.round(y); }
    });
    ['matp', 'mbp'].forEach(function (k) {
      var v = self.levels[k], on = v != null && isFinite(v) && v > 0;
      if (!self.lvl[k]) self.lvl[k] = self.series.createPriceLine({price: 0, color: LVL_COLORS[k], lineWidth: 1, lineStyle: 2, axisLabelVisible: false, lineVisible: false, title: k.toUpperCase()});
      self.lvl[k].applyOptions({price: on ? +v : 0, lineVisible: on, axisLabelVisible: on});
    });
    this.el.dataset.lines = JSON.stringify(ys);                // where the lines sit, for a check from outside
    this._placeCal();
  };

  // v4.297: the day the MATP was calculated, just under its "MATP 135.00" label on the price axis; follows the
  // line on every pan / zoom / resize (_place) and on the price scale's own rescale (_move)
  FinderChart.prototype._placeCal = function () {
    var m = this.levels && this.levels.matp, on = m != null && isFinite(m) && m > 0, words = calWords(this.levels && this.levels.as_of);
    if (!this.calTag) {
      this.calTag = document.createElement('div');
      this.calTag.className = 'th-ofc-cal';
      this.calTag.style.cssText = 'position:absolute;right:2px;z-index:3;pointer-events:none;display:none;white-space:nowrap;' +
                                  'font:600 10px/1 ui-sans-serif,system-ui;color:' + LVL_COLORS.matp + ';text-align:right';
      this.el.appendChild(this.calTag);
    }
    var y = on && words ? this.series.priceToCoordinate(m) : null;
    if (y == null || !isFinite(y)) { this.calTag.style.display = 'none'; return; }
    this.calTag.textContent = words;
    this.calTag.style.display = '';
    this.calTag.style.top = Math.round(y + 9) + 'px';
  };

  FinderChart.prototype._y = function (ev) { return ev.clientY - this.el.getBoundingClientRect().top; };

  FinderChart.prototype._hit = function (y) {                 // the line within 8 px of y, the nearest when two overlap
    var self = this, best = null;
    Object.keys(this.prices).forEach(function (k) {
      var v = self.prices[k];
      if (!(v > 0)) return;
      var yy = self.series.priceToCoordinate(v);
      if (yy == null) return;
      var d = Math.abs(yy - y);
      if (d <= 8 && (!best || d < best.d)) best = {k: k, d: d};
    });
    return best ? best.k : null;
  };

  FinderChart.prototype._down = function (ev) {
    if (this.editor && !this.editor.contains(ev.target)) this._closeEditor();   // v4.286: a click elsewhere closes the box
    // v4.294: a press INSIDE the box (its input, its "SL = 1 ATR" button) is the box's own - these capture-phase
    // handlers run before the button's, and the box sits on the line's y, so without this the press was taken
    // as the start of a drag of that line, the pointer was captured and the button's click never came
    if (this.editor && this.editor.contains(ev.target)) return;
    if (this.draw && this.draw.busy()) return;                   // v4.295: a drawing tool has the pointer
    if (ev.button !== 0 || !this._vals().length) return;
    var k = this._hit(this._y(ev));
    if (!k) return;
    ev.preventDefault(); ev.stopPropagation();
    // v4.286: a second press on the same line within 400 ms is the double-click (the browser's own dblclick is
    // swallowed by the drag's pointer capture): open the price box instead of a drag
    var now = Date.now(), last = this._lastDown;
    this._lastDown = {k: k, at: now, y: this._y(ev)};
    if (last && last.k === k && now - last.at < 400 && Math.abs(last.y - this._y(ev)) < 8) {
      this._lastDown = null;
      this._edit(k);
      return;
    }
    if (k === 'entry' && this.lock && this.opts.onUnlock) this.opts.onUnlock();   // v4.277: the Entry is always draggable
    this.drag = k;
    this.chart.applyOptions({handleScroll: false, handleScale: false});
    try { this.el.setPointerCapture(ev.pointerId); } catch (err) { /* ignore */ }
  };

  FinderChart.prototype._move = function (ev) {
    if (this.drag) {
      ev.preventDefault(); ev.stopPropagation();
      var p = this.series.coordinateToPrice(this._y(ev));
      if (p != null && p > 0 && this.opts.onDrag) this.opts.onDrag(this.drag, p);
      return;
    }
    this._placeCal();                                            // v4.297: the price scale may have rescaled
    if (this.draw && this.draw.busy()) return;                   // v4.295: the layer owns the cursor meanwhile
    this.el.style.cursor = (this._vals().length && this._hit(this._y(ev))) ? 'ns-resize' : '';
  };

  FinderChart.prototype._up = function (ev) {
    if (!this.drag) return;
    ev.stopPropagation();
    this.drag = null;
    this.chart.applyOptions({handleScroll: true, handleScale: true});
  };

  window.THFinderChart = FinderChart;
})();
