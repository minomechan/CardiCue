/* Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
   This source code is for educational/portfolio use only.
   Commercial use is strictly prohibited without written permission.
   CardiCue dock layout: drag panels by their title bar and drop them on the edge of another panel (IDE-style docking),
   drag the gutters to resize, hide/restore panels. Layout is a split tree saved in localStorage.
   React owns the panels' *contents*; this script only re-parents the panel elements, so nothing here touches React state. */
(function () {
  if (window.CCDock) return;
  var KEY = "cardicue_dock_v4";  // v4: audit layout is the default (Today's Patients, Follow-Ups); older saved layouts are dropped once
  var isLeaf = function (n) { return n.t === "leaf"; };
  var clone = function (o) { return JSON.parse(JSON.stringify(o)); };

  /* ------------------------------------------------------------------ pure tree operations */
  function normalize(n) {
    if (!n) return null;
    if (isLeaf(n)) return n;
    var kids = [], ws = [];
    n.c.forEach(function (c, i) {
      var nc = normalize(c); if (!nc) return;
      var w = n.w[i] == null ? 1 : n.w[i];
      if (!isLeaf(nc) && nc.t === n.t) {            // same direction nested -> flatten
        var sum = nc.w.reduce(function (a, b) { return a + b; }, 0) || 1;
        nc.c.forEach(function (g, j) { kids.push(g); ws.push(w * nc.w[j] / sum); });
      } else { kids.push(nc); ws.push(w); }
    });
    if (!kids.length) return null;
    if (kids.length === 1) return kids[0];
    return { t: n.t, c: kids, w: ws };
  }
  function removeKey(n, key) {
    if (!n) return null;
    if (isLeaf(n)) return n.k === key ? null : n;
    var c = [], w = [];
    n.c.forEach(function (ch, i) { var r = removeKey(ch, key); if (r) { c.push(r); w.push(n.w[i] == null ? 1 : n.w[i]); } });
    return c.length ? normalize({ t: n.t, c: c, w: w }) : null;
  }
  function leavesOf(n, out) { out = out || []; if (!n) return out; if (isLeaf(n)) out.push(n.k); else n.c.forEach(function (c) { leavesOf(c, out); }); return out; }
  function dockInto(tree, key, target, zone) {      // `tree` must not contain `key`
    var dir = (zone === "left" || zone === "right") ? "row" : "col";
    var before = zone === "left" || zone === "top";
    var leaf = { t: "leaf", k: key };
    function rec(n) {
      if (isLeaf(n)) { return n.k !== target ? n : { t: dir, c: before ? [leaf, n] : [n, leaf], w: [1, 1] }; }
      if (n.t === dir) {
        var i = n.c.findIndex(function (ch) { return isLeaf(ch) && ch.k === target; });
        if (i >= 0) {
          var c = n.c.slice(), w = n.w.slice(), tw = w[i];
          w[i] = tw / 2; c.splice(before ? i : i + 1, 0, leaf); w.splice(before ? i : i + 1, 0, tw / 2);
          return { t: n.t, c: c, w: w };
        }
      }
      return { t: n.t, c: n.c.map(rec), w: n.w.slice() };
    }
    return normalize(rec(tree));
  }
  function dockRoot(tree, key, zone) {
    var leaf = { t: "leaf", k: key };
    if (!tree) return leaf;
    var dir = (zone === "left" || zone === "right") ? "row" : "col";
    var before = zone === "left" || zone === "top";
    if (tree.t === dir) {
      var avg = tree.w.reduce(function (a, b) { return a + b; }, 0) / tree.w.length;
      var c = tree.c.slice(), w = tree.w.slice();
      if (before) { c.unshift(leaf); w.unshift(avg); } else { c.push(leaf); w.push(avg); }
      return { t: tree.t, c: c, w: w };
    }
    return { t: dir, c: before ? [leaf, tree] : [tree, leaf], w: before ? [1, 3] : [3, 1] };
  }
  function swapKeys(n, a, b) {
    if (isLeaf(n)) return n.k === a ? { t: "leaf", k: b } : n.k === b ? { t: "leaf", k: a } : n;
    return { t: n.t, c: n.c.map(function (c) { return swapKeys(c, a, b); }), w: n.w.slice() };
  }

  /* ------------------------------------------------------------------ the dock instance */
  function Dock(el, cfg) {
    this.el = el; this.cfg = cfg; this.keys = Object.keys(cfg.sections);
    this.panels = {}; this.chromes = {};
    var self = this;
    this.keys.forEach(function (k) { var p = el.querySelector("#cc-panel-" + k); if (p) self.panels[k] = p; });
    this.keys = this.keys.filter(function (k) { return self.panels[k]; });

    this.tray = document.createElement("div"); this.tray.className = "cc-tray";
    this.root = document.createElement("div"); this.root.className = "cc-root";
    this.store = document.createElement("div"); this.store.className = "cc-store"; this.store.style.display = "none";
    el.insertBefore(this.store, el.firstChild); el.insertBefore(this.root, el.firstChild); el.insertBefore(this.tray, el.firstChild);
    this.keys.forEach(function (k) { self._chrome(k); });
    this.load(); this.render();
  }
  Dock.prototype.validate = function (state) {
    var self = this, valid = this.keys;
    var tree = state && state.tree ? clone(state.tree) : null;
    var hidden = ((state && state.hidden) || []).filter(function (k) { return valid.indexOf(k) >= 0; });
    (leavesOf(tree) || []).forEach(function (k) { if (valid.indexOf(k) < 0 || hidden.indexOf(k) >= 0) tree = removeKey(tree, k); });
    var present = leavesOf(tree);
    valid.forEach(function (k) {                       // sections added in a later version appear at the bottom
      if (present.indexOf(k) < 0 && hidden.indexOf(k) < 0) tree = dockRoot(tree, k, "bottom");
    });
    return { tree: normalize(tree), hidden: hidden };
  };
  Dock.prototype.load = function () {
    var st = null;
    try { st = JSON.parse(localStorage.getItem(KEY) || "null"); } catch (e) {}
    this.state = this.validate(st || { tree: clone(this.cfg.def), hidden: [] });
  };
  /* Draft model: while "Customize layout" is on, every change (drag, resize, hide/show, reset) only updates the in-memory
     state ("draft"). Nothing reaches localStorage until commit() (the Save button); cancel() restores the snapshot taken
     when editing started. Outside edit mode (e.g. restoring a hidden panel from the tray) changes persist immediately. */
  Dock.prototype._editing = function () { return this.el.classList.contains("cc-editing"); };
  Dock.prototype._persist = function () { try { localStorage.setItem(KEY, JSON.stringify(this.state)); } catch (e) {} };
  Dock.prototype._mark = function (dirty) {
    this.dirty = !!dirty;
    var b = document.getElementById("cc-dirty-badge"); if (b) b.style.display = this.dirty ? "inline-flex" : "none";
    window.onbeforeunload = this.dirty ? function (e) { e.preventDefault(); e.returnValue = ""; return ""; } : null;
  };
  /* Undo / redo of draft changes (edit mode only): a stack of layout snapshots, the first one = the saved layout. */
  Dock.prototype._histInit = function () { this.hist = [clone(this.state)]; this.hi = 0; this._syncHist(); };
  Dock.prototype._histPush = function () {
    if (!this.hist) return;
    var s = JSON.stringify(this.state);
    if (JSON.stringify(this.hist[this.hi]) === s) return;       // nothing actually changed
    this.hist = this.hist.slice(0, this.hi + 1); this.hist.push(JSON.parse(s)); this.hi = this.hist.length - 1;
    if (this.hist.length > 60) { this.hist.shift(); this.hi--; }
    this._syncHist();
  };
  Dock.prototype._syncHist = function () {
    var u = document.getElementById("cc-undo"), r = document.getElementById("cc-redo");
    if (u) u.disabled = !(this.hist && this.hi > 0);
    if (r) r.disabled = !(this.hist && this.hi < this.hist.length - 1);
  };
  Dock.prototype._histGo = function (d) {
    if (!this._editing() || !this.hist) return;
    var n = this.hi + d; if (n < 0 || n >= this.hist.length) return;
    this.hi = n; this.state = this.validate(clone(this.hist[n])); this.render(); this._mark(n > 0 || this.hist.length > 1); this._syncHist();
  };
  Dock.prototype.save = function () { if (this._editing()) { this._mark(true); this._histPush(); } else this._persist(); };
  Dock.prototype.reset = function () {
    this.state = this.validate({ tree: clone(this.cfg.def), hidden: [] });
    if (this._editing()) { this._mark(true); this._histPush(); } else { try { localStorage.removeItem(KEY); } catch (e) {} }
    this.render();
  };
  Dock.prototype.commit = function () {
    this._persist(); this.snap = null; this._mark(false); this.edit(false);
  };
  Dock.prototype.cancel = function () {
    if (this.snap) { this.state = this.validate(this.snap); this.render(); }
    this.snap = null; this._mark(false); this.edit(false);
  };

  Dock.prototype._chrome = function (k) {
    var self = this, p = this.panels[k];
    var bar = document.createElement("div"); bar.className = "cc-chrome";
    bar.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><circle cx="9" cy="6" r="1"/><circle cx="15" cy="6" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="9" cy="18" r="1"/><circle cx="15" cy="18" r="1"/></svg>';
    var t = document.createElement("span"); t.className = "cc-title"; t.textContent = this.cfg.sections[k]; bar.appendChild(t);
    var x = document.createElement("button"); x.type = "button"; x.className = "cc-x"; x.title = "Hide this section"; x.setAttribute("aria-label", "Hide " + this.cfg.sections[k]);
    x.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg>';
    x.addEventListener("click", function (e) { e.stopPropagation(); self.hide(k); });
    bar.appendChild(x);
    bar.addEventListener("pointerdown", function (e) { if (e.button || (e.target.closest && e.target.closest("button"))) return; e.preventDefault(); self._drag(e, k); });
    var rz = document.createElement("div"); rz.className = "cc-resize"; rz.title = "Drag to set height - double-click for automatic";
    rz.addEventListener("pointerdown", function (e) { e.preventDefault(); e.stopPropagation(); self._resizeH(e, k); });
    rz.addEventListener("dblclick", function () { self._setH(k, null); });
    p.insertBefore(bar, p.firstChild); p.appendChild(rz);
    this.chromes[k] = bar;
  };

  Dock.prototype.render = function () {
    var self = this, hidden = this.state.hidden;
    this.keys.forEach(function (k) { self.store.appendChild(self.panels[k]); });   // park everything, then rebuild
    this.root.textContent = "";
    function build(n) {
      if (isLeaf(n)) {
        var d = document.createElement("div"); d.className = "cc-node cc-leaf"; d.dataset.k = n.k;
        if (n.h) d.style.height = n.h + "px";
        d.appendChild(self.panels[n.k]); return d;
      }
      var s = document.createElement("div"); s.className = "cc-node cc-split " + n.t;
      n.c.forEach(function (c, i) {
        var ch = build(c); ch.style.setProperty("--w", n.w[i]); ch._node = n; ch._i = i;
        if (i) { var g = document.createElement("div"); g.className = "cc-gutter"; g._split = n; g._i = i - 1; self._gutter(g, s); s.appendChild(g); }
        s.appendChild(ch);
      });
      return s;
    }
    if (this.state.tree) { var r = build(this.state.tree); r.style.setProperty("--w", 1); this.root.appendChild(r); }
    this.tray.textContent = "";
    var hint = document.createElement("span"); hint.className = "cc-hint";
    hint.textContent = "Drag a section by its title bar and drop it on the left, right, top or bottom of another section. Drag the gaps to resize.";
    this.tray.appendChild(hint);
    hidden.forEach(function (k) {
      var b = document.createElement("button"); b.type = "button"; b.className = "cc-chip"; b.textContent = "+ " + self.cfg.sections[k];
      b.title = "Show this section again"; b.addEventListener("click", function () { self.show(k); }); self.tray.appendChild(b);
    });
  };

  Dock.prototype.hide = function (k) {
    this.state.tree = removeKey(this.state.tree, k);
    if (this.state.hidden.indexOf(k) < 0) this.state.hidden.push(k);
    this.save(); this.render();
  };
  Dock.prototype.show = function (k) {
    this.state.hidden = this.state.hidden.filter(function (x) { return x !== k; });
    this.state.tree = dockRoot(this.state.tree, k, "bottom"); this.save(); this.render();
  };
  Dock.prototype.edit = function (on) {
    if (on && !this._editing()) { this.snap = clone(this.state); this._histInit(); }   // snapshot = last saved layout
    this.el.classList.toggle("cc-editing", !!on);
    if (!on) { this._mark(false); this.hist = null; }
    var self = this; setTimeout(function () { self._syncHist(); }, 120);
  };

  Dock.prototype._setH = function (k, h) {
    (function walk(n) { if (isLeaf(n)) { if (n.k === k) { if (h) n.h = Math.round(h); else delete n.h; } } else n.c.forEach(walk); })(this.state.tree);
    var leaf = this.root.querySelector('.cc-leaf[data-k="' + k + '"]'); if (leaf) leaf.style.height = h ? Math.round(h) + "px" : "";
    this.save();
  };
  Dock.prototype._resizeH = function (e, k) {
    var self = this, leaf = this.panels[k].parentNode, y0 = e.clientY, h0 = leaf.getBoundingClientRect().height;
    function mv(ev) { var h = Math.max(120, Math.min(1600, h0 + ev.clientY - y0)); leaf.style.height = h + "px"; leaf._h = h; }
    function up() { window.removeEventListener("pointermove", mv); window.removeEventListener("pointerup", up); if (leaf._h) self._setH(k, leaf._h); }
    window.addEventListener("pointermove", mv); window.addEventListener("pointerup", up);
  };
  Dock.prototype._gutter = function (g, splitEl) {
    var self = this;
    g.addEventListener("pointerdown", function (e) {
      if (g._split.t !== "row" || !self.el.classList.contains("cc-editing")) return;
      e.preventDefault();
      var n = g._split, i = g._i, a = splitEl.children[i * 2], b = splitEl.children[i * 2 + 2];
      var wa = a.getBoundingClientRect().width, wb = b.getBoundingClientRect().width, x0 = e.clientX, sum = n.w[i] + n.w[i + 1], tot = wa + wb;
      function mv(ev) {
        var minPx = Math.min(300, tot * 0.45); /* guardrail: a panel is never narrower than ~300px */
        var na = Math.max(minPx, Math.min(tot - minPx, wa + ev.clientX - x0));
        n.w[i] = sum * na / tot; n.w[i + 1] = sum - n.w[i];
        a.style.setProperty("--w", n.w[i]); b.style.setProperty("--w", n.w[i + 1]);
      }
      function up() { window.removeEventListener("pointermove", mv); window.removeEventListener("pointerup", up); self.save(); }
      window.addEventListener("pointermove", mv); window.addEventListener("pointerup", up);
    });
  };

  /* ---- drag & drop docking */
  Dock.prototype._zoneAt = function (x, y, srcKey) {
    var self = this, hit = null;
    var rr = this.root.getBoundingClientRect();
    this.keys.forEach(function (k) {
      if (k === srcKey || self.state.hidden.indexOf(k) >= 0) return;
      var r = self.panels[k].getBoundingClientRect();
      if (x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) hit = { k: k, r: r };
    });
    var E = 26;                                                     // outer window edges dock to the whole layout
    if (x >= rr.left - 40 && x <= rr.right + 40 && y >= rr.top - 40 && y <= rr.bottom + 40) {
      if (x < rr.left + E) return { root: true, zone: "left", rect: { l: rr.left, t: rr.top, w: rr.width * 0.28, h: rr.height } };
      if (x > rr.right - E) return { root: true, zone: "right", rect: { l: rr.right - rr.width * 0.28, t: rr.top, w: rr.width * 0.28, h: rr.height } };
      if (y < rr.top + E) return { root: true, zone: "top", rect: { l: rr.left, t: rr.top, w: rr.width, h: Math.min(180, rr.height * 0.25) } };
      if (y > rr.bottom - E) return { root: true, zone: "bottom", rect: { l: rr.left, t: rr.bottom - Math.min(180, rr.height * 0.25), w: rr.width, h: Math.min(180, rr.height * 0.25) } };
    }
    if (!hit) return null;
    var r = hit.r, fx = (x - r.left) / r.width, fy = (y - r.top) / r.height;
    var d = { left: fx, right: 1 - fx, top: fy, bottom: 1 - fy }, best = "left";
    Object.keys(d).forEach(function (z) { if (d[z] < d[best]) best = z; });
    var zone = d[best] > 0.3 ? "center" : best;
    var rect = { l: r.left, t: r.top, w: r.width, h: r.height };
    if (zone === "left") rect.w = r.width / 2;
    if (zone === "right") { rect.l = r.left + r.width / 2; rect.w = r.width / 2; }
    if (zone === "top") rect.h = r.height / 2;
    if (zone === "bottom") { rect.t = r.top + r.height / 2; rect.h = r.height / 2; }
    return { k: hit.k, zone: zone, rect: rect };
  };
  Dock.prototype._drag = function (e, key) {
    var self = this, x0 = e.clientX, y0 = e.clientY, started = false, ghost, drop, target = null;
    function begin() {
      started = true; self.el.classList.add("cc-dragging"); self.panels[key].classList.add("cc-src");
      ghost = document.createElement("div"); ghost.className = "cc-ghost"; ghost.textContent = self.cfg.sections[key];
      drop = document.createElement("div"); drop.className = "cc-drop"; drop.style.display = "none";
      document.body.appendChild(drop); document.body.appendChild(ghost);
    }
    function mv(ev) {
      if (!started) { if (Math.hypot(ev.clientX - x0, ev.clientY - y0) < 5) return; begin(); }
      ghost.style.left = ev.clientX + 14 + "px"; ghost.style.top = ev.clientY + 12 + "px";
      var z = self._zoneAt(ev.clientX, ev.clientY, key);
      target = z;
      if (!z) { drop.style.display = "none"; return; }
      drop.style.display = "block"; drop.dataset.zone = z.zone;
      drop.style.left = z.rect.l + "px"; drop.style.top = z.rect.t + "px"; drop.style.width = z.rect.w + "px"; drop.style.height = z.rect.h + "px";
    }
    function end(commit) {
      window.removeEventListener("pointermove", mv); window.removeEventListener("pointerup", up); window.removeEventListener("keydown", kd);
      if (started) {
        self.el.classList.remove("cc-dragging"); self.panels[key].classList.remove("cc-src");
        if (ghost) ghost.remove(); if (drop) drop.remove();
        if (commit && target) self._dock(key, target);
      }
    }
    function up() { end(true); }
    function kd(ev) { if (ev.key === "Escape") end(false); }
    window.addEventListener("pointermove", mv); window.addEventListener("pointerup", up); window.addEventListener("keydown", kd);
  };
  Dock.prototype._dock = function (key, t) {
    var tree = this.state.tree;
    if (t.root) tree = dockRoot(removeKey(tree, key), key, t.zone);
    else if (t.zone === "center") tree = swapKeys(tree, key, t.k);
    else tree = dockInto(removeKey(tree, key), key, t.k, t.zone);
    this.state.tree = tree; this.save(); this.render();
  };

  /* ------------------------------------------------------------------ public API */
  var cur = null;
  window.CCDock = {
    init: function (id, cfg) {
      var el = document.getElementById(id); if (!el) return;
      if (cur && cur.el === el && el.contains(cur.root)) { cur.render(); return; }
      cur = new Dock(el, cfg);
    },
    edit: function (on) { if (cur) cur.edit(on); },
    undo: function () { if (cur) cur._histGo(-1); },
    redo: function () { if (cur) cur._histGo(1); },
    reset: function () { if (cur) cur.reset(); },
    commit: function () { if (cur) cur.commit(); },
    cancel: function () { if (cur) cur.cancel(); },
    dirty: function () { return !!(cur && cur.dirty); },
    show: function (k) { if (cur) cur.show(k); },
    hide: function (k) { if (cur) cur.hide(k); },
    _ops: { normalize: normalize, removeKey: removeKey, dockInto: dockInto, dockRoot: dockRoot, swapKeys: swapKeys, leavesOf: leavesOf },
    _state: function () { return cur && cur.state; }
  };
})();
(function () {   // Ctrl/Cmd+Z = undo, Ctrl/Cmd+Shift+Z or Ctrl+Y = redo while customizing (not while typing in a field)
  if (window.__ccDockKeys) return; window.__ccDockKeys = 1;
  document.addEventListener("keydown", function (e) {
    var t = e.target, tag = t && t.tagName; if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (t && t.isContentEditable)) return;
    if (!(e.ctrlKey || e.metaKey) || !window.CCDock) return;
    var k = e.key.toLowerCase();
    if (k === "z" && !e.shiftKey) { e.preventDefault(); CCDock.undo(); } else if (k === "y" || (k === "z" && e.shiftKey)) { e.preventDefault(); CCDock.redo(); }
  });
})();
(function () {   // Front-Desk Follow-Ups: show as many no-show rows as fit so the card ends exactly where Today's Patients ends
  if (window.__ccFit) return; window.__ccFit = 1;
  var STEPS = [7, 14, 21, 30], raf = 0;
  function age(r) { return parseInt(r.getAttribute("data-age") || "0", 10) || 0; }
  function setText(el, v) { if (el && el.textContent !== String(v)) el.textContent = String(v); }
  function fit() {
    raf = 0;
    var list = document.getElementById("cc-fu-list"); if (!list) return;
    var rows = [].slice.call(list.children), n = rows.length;
    var fu = document.getElementById("cc-panel-followups"), td = document.getElementById("cc-panel-today"), dock = document.getElementById("cc-dock");
    function show(k) { rows.forEach(function (r, i) { r.classList.toggle("cc-fu-show", i < k); r.classList.toggle("cc-fu-off", i >= k); }); }
    var side = false;
    if (fu && td) {
      var f = fu.getBoundingClientRect(), t = td.getBoundingClientRect();
      side = f.width > 0 && t.width > 0 && f.top < t.bottom - 1 && t.top < f.bottom - 1 && (f.right <= t.left + 2 || t.right <= f.left + 2);
    }
    var shown;
    if (!side) { shown = Math.min(n, 5); show(shown); }              // stacked (narrow screen / rearranged): a compact list
    else {
      if (dock) dock.classList.add("cc-fitting");                     // no growing while we measure
      shown = Math.min(1, n); show(shown);
      var H = td.getBoundingClientRect().bottom;                      // bottom of the row with the left column at its smallest
      for (var i = shown; i < n; i++) {
        show(i + 1);
        if (fu.getBoundingClientRect().bottom > H + 0.5) break;
        shown = i + 1;
      }
      show(shown);
      if (dock) dock.classList.remove("cc-fitting");
    }
    var oldest = shown ? age(rows[shown - 1]) : 0, days = 30;
    for (var s = 0; s < STEPS.length; s++) if (STEPS[s] >= oldest) { days = STEPS[s]; break; }
    setText(document.getElementById("cc-fu-days"), days);
    setText(document.getElementById("cc-fu-count"), rows.filter(function (r) { return age(r) <= days; }).length);
  }
  function schedule() { if (!raf) raf = requestAnimationFrame(fit); }
  new MutationObserver(function () { if (document.getElementById("cc-fu-list")) schedule(); }).observe(document.body, { childList: true, subtree: true, characterData: true });
  window.addEventListener("resize", schedule);
  if (window.ResizeObserver) {
    var ro = new ResizeObserver(schedule), watched = null;
    setInterval(function () { var td = document.getElementById("cc-panel-today"); if (td !== watched) { if (watched) ro.unobserve(watched); watched = td; if (td) { ro.observe(td); schedule(); } } }, 500);
  }
})();

