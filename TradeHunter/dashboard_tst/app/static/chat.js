/* chat.js (v4.288) - the Discussions chat window, styled and behaving like Telegram Web (desktop).
 *
 *   THChat.mount(rootEl, {did, me, status, messages, links, pollMs: 4000, compact: true|false|'auto'})
 *   THChat.destroy(did)
 *
 * rootEl is the shell rendered by _discussion_chat.html: it holds [data-role=list], [data-role=down],
 * [data-role=composer] ... (the shell) - this file draws the bubbles, polls
 *   GET  /discussions/<did>/messages?after=<last_id>      (new messages, oldest first)
 * and posts
 *   POST /discussions/<did>/post   JSON {body, reply_to}   -> {ok, message} | {ok: false, error}
 *
 * Message: {id, author, author_key, me, text, ts_iso, channel, source, is_opener, edited,
 *           reply: {id, author, excerpt} | null, photo: url | null}
 *
 * The fragment is swapped into #dscbox by HTMX on several pages, so a registry on window keeps one live
 * instance per discussion: a new mount for the same did (or a root that left the page) stops the old poller.
 * The last message seen is kept per discussion in localStorage (th.chat.seen.<did>) for the unread line
 * and for the Discussions list's unread dot; the window tells the page through document events
 * 'thchat:seen' {did, id} and 'thchat:message' {did, message}.
 */
(function () {
  'use strict';
  var PALETTE = ['#e17076', '#7bc862', '#e5ca77', '#65aadd', '#a695e7', '#ee7aae', '#6ec9cb', '#faa774'];
  var RUN_GAP_MS = 5 * 60 * 1000;          // a run of bubbles by the same author breaks after 5 minutes
  var BOTTOM_PX = 40;                      // "at the bottom" = within 40 px
  var SEEN_KEY = 'th.chat.seen.';
  var REG = window.__thChats = window.__thChats || {};
  var tmpSeq = 0;

  // ── small helpers ──────────────────────────────────────────────────────────────────────────────
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function hash(s) {
    s = String(s || '');
    var h = 0;
    for (var i = 0; i < s.length; i++) h = ((h << 5) - h + s.charCodeAt(i)) | 0;
    return Math.abs(h);
  }
  function colorOf(key) { return PALETTE[hash(key) % PALETTE.length]; }
  function initials(name) {
    var parts = String(name || '?').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '?';
    var a = parts[0].charAt(0), b = parts.length > 1 ? parts[parts.length - 1].charAt(0) : '';
    return (a + b).toUpperCase();
  }
  function parseTs(iso) {
    if (!iso) return null;
    var d = new Date(iso);
    return isNaN(d.getTime()) ? null : d;
  }
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function hhmm(d) { return d ? pad(d.getHours()) + ':' + pad(d.getMinutes()) : ''; }
  function dayKey(d) { return d ? d.getFullYear() + '-' + (d.getMonth() + 1) + '-' + d.getDate() : ''; }
  function dayLabel(d) {
    if (!d) return '';
    var now = new Date(), y = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    if (dayKey(d) === dayKey(now)) return 'Today';
    if (dayKey(d) === dayKey(y)) return 'Yesterday';
    return d.toLocaleDateString('en-GB', {day: 'numeric', month: 'long', year: 'numeric'});
  }
  function authorKey(m) { return String(m.author_key || m.author || ''); }
  function getSeen(did) {
    try { var v = localStorage.getItem(SEEN_KEY + did); return v == null ? null : (parseInt(v, 10) || 0); }
    catch (e) { return null; }
  }
  function setSeen(did, id) {
    try {
      var cur = getSeen(did);
      if (cur == null || id > cur) localStorage.setItem(SEEN_KEY + did, String(id));
    } catch (e) { /* private window: no unread line, nothing else breaks */ }
  }
  function emit(name, detail) {
    try { document.dispatchEvent(new CustomEvent(name, {detail: detail})); } catch (e) { /* old browser */ }
  }

  // text with line breaks kept (CSS pre-wrap) and http(s) links clickable - built as DOM, never innerHTML
  var URL_RE = /https?:\/\/[^\s<>"']+/g;
  function richText(parent, text) {
    text = String(text || '');
    var last = 0, m;
    URL_RE.lastIndex = 0;
    while ((m = URL_RE.exec(text))) {
      var url = m[0], trail = '';
      while (/[.,;:!?)\]]$/.test(url)) { trail = url.slice(-1) + trail; url = url.slice(0, -1); }
      if (m.index > last) parent.appendChild(document.createTextNode(text.slice(last, m.index)));
      var a = el('a', 'thc-link', url);
      a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer';
      parent.appendChild(a);
      if (trail) parent.appendChild(document.createTextNode(trail));
      last = m.index + m[0].length;
    }
    if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
  }

  var SVG_NS = 'http://www.w3.org/2000/svg';
  function icon(path, cls, vb) {
    var s = document.createElementNS(SVG_NS, 'svg');
    s.setAttribute('viewBox', vb || '0 0 24 24');
    s.setAttribute('class', cls || 'thc-ico');
    s.setAttribute('aria-hidden', 'true');
    var p = document.createElementNS(SVG_NS, 'path');
    p.setAttribute('d', path);
    s.appendChild(p);
    return s;
  }
  var I_CHECK = 'M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4z';
  var I_CLOCK = 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 18a8 8 0 1 1 0-16 8 8 0 0 1 0 16zm.5-13H11v6l5.2 3.2.8-1.3-4.5-2.7z';
  var I_REPLY = 'M10 9V5l-7 7 7 7v-4.1c5 0 8.5 1.6 11 5.1-1-5-4-10-11-11z';

  // ── one chat window ────────────────────────────────────────────────────────────────────────────
  function Chat(root, opts) {
    this.root = root;
    this.did = opts.did;
    this.me = opts.me || {};
    this.status = opts.status || 'open';
    this.pollMs = opts.pollMs || 4000;
    this.compact = opts.compact;
    this.msgs = [];               // rendered messages, in order (server ones + pending ones)
    this.byId = {};               // id -> {m, row}
    this.lastId = 0;              // the highest server id seen (the poll's "after")
    this.unreadNew = 0;           // arrived while scrolled up (the ↓ badge)
    this.unreadDiv = null;        // the "Unread messages" divider, when drawn
    this.replyTo = null;          // the message being replied to
    this.timer = null;
    this.dead = false;
    this._stick = true;           // was the list at the bottom before the last change (images that load later)
    this.list = root.querySelector('[data-role=list]');
    this.down = root.querySelector('[data-role=down]');
    this.downN = root.querySelector('[data-role=down-n]');
    this.ta = root.querySelector('[data-role=input]');
    this.sendBtn = root.querySelector('[data-role=send]');
    this.replyBar = root.querySelector('[data-role=replybar]');
    this.composer = root.querySelector('[data-role=composer]');
    this.closedBar = root.querySelector('[data-role=closed]');
    this.empty = root.querySelector('[data-role=empty]');
    this.init(opts.messages || []);
  }

  Chat.prototype.init = function (initial) {
    var self = this, seen = getSeen(this.did), firstUnread = null;
    this.applyCompact();
    initial.forEach(function (m) {
      if (seen != null && firstUnread == null && !m.me && m.id > seen) firstUnread = m.id;
    });
    initial.forEach(function (m) {
      if (m.id === firstUnread) self.drawUnreadDivider();
      self.append(m);
    });
    this.updateEmpty();
    this.wire();
    this.setStatus(this.status);
    // first mount: the unread line in view, else the bottom
    var go = function () {
      if (self.unreadDiv) self.list.scrollTop = Math.max(0, self.unreadDiv.offsetTop - 8);
      else self.scrollBottom();
      self.onScroll();
    };
    go();
    requestAnimationFrame(go);   // again once fonts / layout settle
    this.schedule();
  };

  Chat.prototype.applyCompact = function () {
    var c = this.compact;
    if (c === 'auto' || c == null) c = (this.root.clientWidth || 9999) < 560;
    this.root.classList.toggle('thc-compact', !!c);
  };

  Chat.prototype.wire = function () {
    var self = this;
    this._onScroll = function () { self.onScroll(); };
    this.list.addEventListener('scroll', this._onScroll, {passive: true});
    if (this.down) this.down.addEventListener('click', function () { self.scrollBottom(true); });
    if (window.ResizeObserver && this.compact === 'auto') {
      this._ro = new ResizeObserver(function () { self.applyCompact(); });
      this._ro.observe(this.root);
    }
    this._onVis = function () { if (document.visibilityState === 'visible') self.poll(); };
    document.addEventListener('visibilitychange', this._onVis);
    var cancel = this.replyBar && this.replyBar.querySelector('[data-role=reply-cancel]');
    if (cancel) cancel.addEventListener('click', function () { self.setReply(null); if (self.ta) self.ta.focus(); });
    if (this.ta) {
      var grow = function () { self.grow(); };
      this.ta.addEventListener('input', grow);
      this.ta.addEventListener('keydown', function (e) {
        // Enter sends, Shift+Enter is a new line (never while an IME is composing)
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
          e.preventDefault();
          self.send();
        } else if (e.key === 'Escape') {
          if (self.replyTo) { e.preventDefault(); self.setReply(null); }
        } else if (e.key === 'PageUp' || e.key === 'PageDown') {
          e.preventDefault();
          self.list.scrollBy({top: (e.key === 'PageUp' ? -1 : 1) * self.list.clientHeight * 0.9});
        }
      });
      this.grow();
    }
    if (this.sendBtn) this.sendBtn.addEventListener('click', function (e) { e.preventDefault(); self.send(); });
    var form = this.root.querySelector('[data-role=form]');
    if (form) form.addEventListener('submit', function (e) { e.preventDefault(); self.send(); });
    this._onKey = function (e) {   // Esc anywhere in the window cancels the reply bar
      if (e.key === 'Escape' && self.replyTo && self.root.contains(document.activeElement)) self.setReply(null);
    };
    this.root.addEventListener('keydown', this._onKey);
  };

  Chat.prototype.grow = function () {
    var ta = this.ta;
    if (!ta) return;
    var lh = parseFloat(getComputedStyle(ta).lineHeight) || 20;
    ta.style.height = 'auto';
    var max = lh * 6 + 4;
    ta.style.height = Math.min(ta.scrollHeight, max) + 'px';
    ta.style.overflowY = ta.scrollHeight > max ? 'auto' : 'hidden';
  };

  Chat.prototype.atBottom = function () {
    var l = this.list;
    return l.scrollHeight - l.scrollTop - l.clientHeight <= BOTTOM_PX;
  };
  Chat.prototype.scrollBottom = function (smooth) {
    var l = this.list;
    if (smooth && l.scrollTo) l.scrollTo({top: l.scrollHeight, behavior: 'smooth'});
    else l.scrollTop = l.scrollHeight;
  };
  Chat.prototype.onScroll = function () {
    var bottom = this.atBottom();
    this._stick = bottom;
    if (bottom) {
      this.unreadNew = 0;
      this.markSeen();
    }
    if (this.down) this.down.classList.toggle('thc-show', !bottom);
    if (this.downN) {
      this.downN.textContent = this.unreadNew > 99 ? '99+' : String(this.unreadNew);
      this.downN.style.display = this.unreadNew ? '' : 'none';
    }
  };
  Chat.prototype.markSeen = function () {
    if (!this.lastId) return;
    setSeen(this.did, this.lastId);
    emit('thchat:seen', {did: this.did, id: this.lastId});
  };

  Chat.prototype.updateEmpty = function () {
    if (this.empty) this.empty.style.display = this.msgs.length ? 'none' : '';
  };

  Chat.prototype.drawUnreadDivider = function () {
    if (this.unreadDiv) return;
    var d = el('div', 'thc-unread');
    d.appendChild(el('span', null, 'Unread messages'));
    this.list.appendChild(d);
    this.unreadDiv = d;
    this.breakRun = true;
  };

  // ── drawing a message ──────────────────────────────────────────────────────────────────────────
  Chat.prototype.append = function (m) {
    var prev = this.msgs.length ? this.msgs[this.msgs.length - 1] : null;
    var t = parseTs(m.ts_iso), pt = prev ? parseTs(prev.ts_iso) : null;
    if (!prev || dayKey(t || new Date()) !== dayKey(pt || new Date())) {
      var dv = el('div', 'thc-day');
      dv.appendChild(el('span', null, dayLabel(t || new Date())));
      this.list.appendChild(dv);
      this.breakRun = true;
    }
    var cont = prev && !this.breakRun && authorKey(prev) === authorKey(m) && !!prev.me === !!m.me &&
               t && pt && (t - pt) <= RUN_GAP_MS && !prev.is_opener && !m.is_opener;
    this.breakRun = false;
    var row = this.buildRow(m, !cont);
    if (cont && prev && this.byId[prev.id]) this.byId[prev.id].row.classList.remove('thc-last');
    this.list.appendChild(row);
    this.msgs.push(m);
    this.byId[m.id] = {m: m, row: row};
    if (typeof m.id === 'number' && m.id > this.lastId) this.lastId = m.id;
    return row;
  };

  Chat.prototype.buildRow = function (m, first) {
    var self = this, out = !!m.me;
    var row = el('div', 'thc-row ' + (out ? 'thc-out' : 'thc-in') + (first ? ' thc-first' : '') + ' thc-last');
    row.setAttribute('data-id', String(m.id));
    var col = colorOf(authorKey(m));
    if (!out) {
      var av = el('div', 'thc-av', initials(m.author));
      av.style.background = col;
      av.title = m.author || '';
      row.appendChild(av);
    }
    var b = el('div', 'thc-bubble' + (m.is_opener ? ' thc-opener' : '') + (m.photo ? ' thc-has-photo' : '') +
                      (!m.text && m.photo ? ' thc-photo-only' : ''));
    if (!out) {
      var nm = el('div', 'thc-name', m.author || 'member');
      nm.style.color = col;
      b.appendChild(nm);
    }
    if (m.is_opener) b.appendChild(el('div', 'thc-opener-tag', 'Opener'));
    if (m.reply) {
      var q = el('div', 'thc-quote');
      q.style.setProperty('--thc-q', colorOf(m.reply.author));
      q.appendChild(el('div', 'thc-quote-name', m.reply.author || 'member'));
      q.appendChild(el('div', 'thc-quote-text', m.reply.excerpt || ''));
      q.title = 'Go to the message';
      q.addEventListener('click', function () { self.jumpTo(m.reply.id); });
      b.appendChild(q);
    }
    if (m.photo) {
      var a = el('a', 'thc-photo');
      a.href = m.photo; a.target = '_blank'; a.rel = 'noopener';
      var img = el('img');
      img.src = m.photo; img.alt = 'photo'; img.loading = 'lazy';
      img.addEventListener('load', function () { if (self._stick) self.scrollBottom(); });
      a.appendChild(img);
      b.appendChild(a);
    }
    var tx = el('div', 'thc-text');
    if (m.text) richText(tx, m.text);
    tx.appendChild(this.buildMeta(m));
    b.appendChild(tx);
    // reply: the hover action, a double click, a long press or a tap on the time (touch)
    var act = el('button', 'thc-act');
    act.type = 'button';
    act.title = 'Reply';
    act.appendChild(icon(I_REPLY));
    act.addEventListener('click', function (e) { e.stopPropagation(); self.setReply(m); });
    row.appendChild(b);
    row.appendChild(act);
    b.addEventListener('dblclick', function (e) {
      if (e.target.closest && e.target.closest('a')) return;
      if (window.getSelection) { try { window.getSelection().removeAllRanges(); } catch (er) { /* */ } }
      self.setReply(m);
    });
    var lp = null;
    b.addEventListener('touchstart', function () { lp = setTimeout(function () { lp = null; self.setReply(m); }, 500); }, {passive: true});
    ['touchend', 'touchmove', 'touchcancel'].forEach(function (ev) {
      b.addEventListener(ev, function () { if (lp) { clearTimeout(lp); lp = null; } }, {passive: true});
    });
    return row;
  };

  Chat.prototype.buildMeta = function (m) {
    var self = this, meta = el('span', 'thc-meta');
    if (m.source === 'telegram' || m.channel === 'telegram') {
      var tg = el('span', 'thc-src thc-src-tg', 'TG'); tg.title = 'written in Telegram'; meta.appendChild(tg);
    } else if (m.source === 'discord' || m.channel === 'discord') {
      var dc = el('span', 'thc-src thc-src-dc', 'DC'); dc.title = 'written in Discord'; meta.appendChild(dc);
    }
    if (m.edited) meta.appendChild(el('span', 'thc-edited', 'edited'));
    var t = parseTs(m.ts_iso);
    var tm = el('time', 'thc-time', hhmm(t));
    if (m.ts_iso) tm.setAttribute('datetime', m.ts_iso);
    if (t) tm.title = t.toLocaleString();
    tm.addEventListener('click', function (e) {     // a tap on the time = reply (touch screens)
      if (window.matchMedia && window.matchMedia('(hover: none)').matches) { e.stopPropagation(); self.setReply(m); }
    });
    meta.appendChild(tm);
    if (m._state === 'sending') meta.appendChild(icon(I_CLOCK, 'thc-ico thc-tick'));
    else if (m.me && m._state !== 'failed') meta.appendChild(icon(I_CHECK, 'thc-ico thc-tick'));
    return meta;
  };

  Chat.prototype.jumpTo = function (id) {
    var hit = this.byId[id];
    if (!hit) return;
    hit.row.scrollIntoView({block: 'center', behavior: 'smooth'});
    hit.row.classList.remove('thc-flash');
    void hit.row.offsetWidth;            // restart the animation
    hit.row.classList.add('thc-flash');
    setTimeout(function () { hit.row.classList.remove('thc-flash'); }, 1600);
  };

  // ── reply bar ──────────────────────────────────────────────────────────────────────────────────
  Chat.prototype.setReply = function (m) {
    if (m && (m._state === 'sending' || m._state === 'failed')) return;
    if (this.status !== 'open') m = null;
    this.replyTo = m || null;
    if (!this.replyBar) return;
    if (!m) { this.replyBar.style.display = 'none'; return; }
    var nm = this.replyBar.querySelector('[data-role=reply-name]');
    var tx = this.replyBar.querySelector('[data-role=reply-text]');
    if (nm) { nm.textContent = 'Reply to ' + (m.author || 'member'); nm.style.color = colorOf(authorKey(m)); }
    if (tx) tx.textContent = (m.text || (m.photo ? 'Photo' : '')).replace(/\s+/g, ' ').slice(0, 160);
    this.replyBar.style.setProperty('--thc-q', colorOf(authorKey(m)));
    this.replyBar.style.display = '';
    if (this.ta) this.ta.focus();
  };

  // ── sending ────────────────────────────────────────────────────────────────────────────────────
  Chat.prototype.send = function (retry) {
    if (this.status !== 'open') return;
    var self = this, text, replyTo, m;
    if (retry) {
      m = retry; text = m.text; replyTo = m._reply_to;
    } else {
      text = (this.ta ? this.ta.value : '').replace(/^\s+|\s+$/g, '');
      if (!text) return;
      replyTo = this.replyTo ? this.replyTo.id : null;
      m = {id: 'tmp-' + (++tmpSeq), author: this.me.name || 'me', author_key: 'u' + (this.me.id || ''), me: true,
           text: text, ts_iso: new Date().toISOString(), channel: 'app', source: 'web', is_opener: false,
           edited: false, photo: null, _state: 'sending', _reply_to: replyTo,
           reply: this.replyTo ? {id: this.replyTo.id, author: this.replyTo.author,
                                  excerpt: (this.replyTo.text || '').replace(/\s+/g, ' ').slice(0, 120)} : null};
      this.ta.value = '';
      this.grow();
      this.setReply(null);
      this.ta.focus();
      this.append(m);
      this.updateEmpty();
      this.scrollBottom();
    }
    m._state = 'sending';
    this.refreshRow(m);
    var did = this.did;
    fetch('/discussions/' + did + '/post', {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', 'Accept': 'application/json'},
      body: JSON.stringify({body: text, reply_to: replyTo})
    }).then(function (r) {
      return r.json().catch(function () { return {ok: false, error: 'HTTP ' + r.status}; });
    }).then(function (j) {
      if (!j || !j.ok || !j.message) throw new Error((j && j.error) || 'not sent');
      self.confirm(m, j.message);
    }).catch(function (err) {
      m._state = 'failed';
      m._error = String((err && err.message) || err || 'not sent');
      self.refreshRow(m);
    });
  };

  // the server's copy replaces the pending one (unless the poll already brought it in)
  Chat.prototype.confirm = function (pending, real) {
    var hit = this.byId[pending.id];
    if (this.byId[real.id]) {               // the poll was faster: drop the pending bubble
      if (hit) { this.removeRow(pending); }
      return;
    }
    delete this.byId[pending.id];
    var i = this.msgs.indexOf(pending);
    if (i >= 0) this.msgs[i] = real;
    if (hit) {
      hit.row.setAttribute('data-id', String(real.id));
      this.byId[real.id] = {m: real, row: hit.row};
      this.refreshRow(real);
    }
    emit('thchat:message', {did: this.did, message: real});
  };

  Chat.prototype.removeRow = function (m) {
    var hit = this.byId[m.id];
    if (!hit) return;
    var row = hit.row, prevRow = row.previousElementSibling;
    var wasLast = row.classList.contains('thc-last');
    row.parentNode && row.parentNode.removeChild(row);
    delete this.byId[m.id];
    var i = this.msgs.indexOf(m);
    if (i >= 0) this.msgs.splice(i, 1);
    if (wasLast && prevRow && prevRow.classList.contains('thc-row')) prevRow.classList.add('thc-last');
    this.updateEmpty();
  };

  Chat.prototype.refreshRow = function (m) {
    var hit = this.byId[m.id];
    if (!hit) return;
    var row = hit.row, self = this;
    row.classList.toggle('thc-sending', m._state === 'sending');
    row.classList.toggle('thc-failed', m._state === 'failed');
    var tx = row.querySelector('.thc-text');
    var old = tx && tx.querySelector('.thc-meta');
    if (old) tx.replaceChild(this.buildMeta(m), old);
    var f = row.querySelector('.thc-retry');
    if (m._state === 'failed') {
      if (!f) {
        f = el('button', 'thc-retry');
        f.type = 'button';
        f.addEventListener('click', function () { self.send(m); });
        row.querySelector('.thc-bubble').appendChild(f);
      }
      f.textContent = 'not sent - retry';
      f.title = m._error || '';
    } else if (f) {
      f.parentNode.removeChild(f);
    }
  };

  // ── live: polling ──────────────────────────────────────────────────────────────────────────────
  Chat.prototype.schedule = function () {
    var self = this;
    if (this.dead) return;
    clearTimeout(this.timer);
    this.timer = setTimeout(function () { self.poll(); }, this.pollMs);
  };

  Chat.prototype.poll = function () {
    var self = this;
    if (this.dead) return;
    if (!this.root.isConnected) { this.destroy(); return; }
    if (document.visibilityState === 'hidden') { this.schedule(); return; }   // paused while the tab is hidden
    if (this.inflight) return;
    this.inflight = true;
    var did = this.did;
    fetch('/discussions/' + did + '/messages?after=' + (this.lastId || 0), {
      credentials: 'same-origin', headers: {'Accept': 'application/json'}
    }).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) { if (j && j.ok) self.take(j); })
      .catch(function () { /* offline: try again next tick */ })
      .then(function () { self.inflight = false; self.schedule(); });
  };

  Chat.prototype.take = function (j) {
    var self = this, stick = this.atBottom(), fresh = [];
    (j.messages || []).forEach(function (m) {
      if (self.byId[m.id]) return;                              // already shown (e.g. our own post)
      // our own pending bubble with the same text: the server's copy takes its place
      var pend = null;
      if (m.me) {
        for (var i = 0; i < self.msgs.length; i++) {
          var p = self.msgs[i];
          if (p._state === 'sending' && p.text === m.text) { pend = p; break; }
        }
      }
      if (pend) { self.confirm(pend, m); return; }
      if (!stick && !m.me) {
        if (!self.unreadDiv) self.drawUnreadDivider();
        self.unreadNew++;
      }
      self.append(m);
      fresh.push(m);
    });
    if (typeof j.last_id === 'number' && j.last_id > this.lastId) this.lastId = j.last_id;
    if (j.status && j.status !== this.status) this.setStatus(j.status);
    if (fresh.length) {
      this.updateEmpty();
      emit('thchat:message', {did: this.did, message: fresh[fresh.length - 1]});
      if (stick) this.scrollBottom();
    }
    this.onScroll();
  };

  Chat.prototype.setStatus = function (st) {
    this.status = st || 'open';
    var open = this.status === 'open';
    if (this.composer) this.composer.style.display = open ? '' : 'none';
    if (this.closedBar) this.closedBar.style.display = open ? 'none' : '';
    if (!open) this.setReply(null);
  };

  Chat.prototype.destroy = function () {
    this.dead = true;
    clearTimeout(this.timer);
    if (this._onVis) document.removeEventListener('visibilitychange', this._onVis);
    if (this._ro) this._ro.disconnect();
    if (REG[this.did] === this) delete REG[this.did];
  };

  // ── public ─────────────────────────────────────────────────────────────────────────────────────
  function sweep() {
    Object.keys(REG).forEach(function (k) {
      var c = REG[k];
      if (c && (!c.root || !c.root.isConnected)) c.destroy();
    });
  }

  window.THChat = {
    PALETTE: PALETTE,
    colorOf: colorOf,
    initials: initials,
    getSeen: getSeen,
    mount: function (root, opts) {
      if (!root) return null;
      opts = opts || {};
      sweep();
      var prev = REG[opts.did];
      if (prev) prev.destroy();                                  // one live window (and poller) per discussion
      if (root.__thchat) root.__thchat.destroy();
      var c = new Chat(root, opts);
      REG[opts.did] = c;
      root.__thchat = c;
      return c;
    },
    destroy: function (did) { if (REG[did]) REG[did].destroy(); }
  };
})();
