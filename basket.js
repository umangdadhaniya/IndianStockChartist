/* Basket tab: build a basket of NSE stocks, compare it with Nifty 50, save it, share it.
   Prices: basket/meta.json (trading dates + Nifty 50 closes), basket/stocks.json (stock list),
   basket/px/<SYMBOL>.json (daily closes). They are made by tools/basket_prices.py.
   Share link: #bk=<buy date>/<SYMBOL>:<qty>[:<buy price>],.../<name>  (the whole basket lives in the link). */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var panel = $("p-basket");
  if (!panel) return;

  var BASE = "basket/", MAX = 50, LS_SAVED = "isc_baskets_v1", LS_DRAFT = "isc_basket_draft_v1";
  var EXAMPLE = [["RELIANCE", 0], ["TATASTEEL", 0], ["TCS", 0], ["HDFCBANK", 0]];
  var I = window.ISC_ICONS || {};

  /* ---------- formatting ---------- */
  var esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); };
  var nf = function (n, d) { return Number(n).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }); };
  var rs = function (x) { var r = Math.round(x); return (r < 0 ? "−" : "") + "₹" + nf(Math.abs(r), 0); };
  var rsS = function (x) { var r = Math.round(x); return (r > 0 ? "+" : r < 0 ? "−" : "") + "₹" + nf(Math.abs(r), 0); };
  var px2 = function (x) { return nf(x, x < 1 ? 4 : 2); };
  var pct = function (x, d) { d = d == null ? 1 : d; var r = Number((x * 100).toFixed(d)); return (r > 0 ? "+" : r < 0 ? "−" : "") + nf(Math.abs(r), d) + "%"; };
  var sgn = function (x, d) { var r = Number((x * 100).toFixed(d == null ? 1 : d)); return r > 0 ? "pos" : r < 0 ? "neg" : ""; };
  var dstr = function (iso, o) { return new Date(iso + "T00:00:00").toLocaleDateString("en-IN", o || { day: "numeric", month: "short", year: "numeric" }); };
  var isoOf = function (d) { return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2); };
  function span(a, b) { /* "9 months", "1 year 2 months", "12 days" */
    var x = new Date(a + "T00:00:00"), y = new Date(b + "T00:00:00");
    var m = (y.getFullYear() - x.getFullYear()) * 12 + y.getMonth() - x.getMonth() - (y.getDate() < x.getDate() ? 1 : 0);
    if (m < 1) { var dd = Math.round((y - x) / 864e5); return dd + (dd === 1 ? " day" : " days"); }
    var yr = Math.floor(m / 12), mo = m % 12, out = [];
    if (yr) out.push(yr + (yr === 1 ? " year" : " years"));
    if (mo) out.push(mo + (mo === 1 ? " month" : " months"));
    return out.join(" ");
  }
  function readLS(k, def) { try { var v = localStorage.getItem(k); return v ? JSON.parse(v) : def; } catch (e) { return def; } }
  function writeLS(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch (e) { return false; } }

  /* ---------- data ---------- */
  var META = null, STOCKS = [], BY = {}, ALIAS = {}, PXD = {}, PXP = {}, loading = null;
  function json(r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); }
  function loadBase() {
    if (loading) return loading;
    loading = Promise.all([
      fetch(BASE + "meta.json", { cache: "no-cache" }).then(json),
      fetch(BASE + "stocks.json", { cache: "no-cache" }).then(json)
    ]).then(function (r) {
      META = r[0]; STOCKS = r[1];
      STOCKS.forEach(function (x, i) {
        var old = x[3] ? String(x[3]).split(" ") : [];
        BY[x[0]] = { s: x[0], n: x[1], last: x[2], rank: i, up: x[0].toUpperCase(), nu: String(x[1]).toUpperCase(), old: old };
        old.forEach(function (o) { ALIAS[o] = x[0]; }); /* renamed symbols, e.g. ZOMATO -> ETERNAL */
      });
    });
    loading.catch(function () { loading = null; });
    return loading;
  }
  function loadPx(s) {
    if (!PXP[s]) {
      PXP[s] = fetch(BASE + "px/" + encodeURIComponent(s.replace(/&/g, "_")) + ".json?v=" + encodeURIComponent(META.asOf))
        .then(json).then(function (x) { PXD[s] = x; return x; }, function (e) { PXD[s] = null; throw e; });
    }
    return PXP[s];
  }
  function startIndex(iso) { /* last trading day on or before iso */
    var D = META.dates, lo = 0, hi = D.length - 1;
    if (!iso || iso <= D[0]) return 0;
    if (iso >= D[hi]) return hi;
    while (lo < hi) { var mid = (lo + hi + 1) >> 1; if (D[mid] <= iso) lo = mid; else hi = mid - 1; }
    return lo;
  }
  function monthsBackRaw(m) { /* asOf minus m months (calendar date) */
    var d = new Date(META.asOf + "T00:00:00"), day = d.getDate();
    d.setDate(1); d.setMonth(d.getMonth() - m);
    d.setDate(Math.min(day, new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate()));
    return isoOf(d);
  }
  function monthsBack(m) { return META.dates[startIndex(monthsBackRaw(m))]; } /* as a trading day */

  /* ---------- state ---------- */
  var cur = blank(), sharedView = false, started = false, timer = 0;
  function blank() { return { id: null, n: "", d: "", h: [] }; }
  function fromStore(o) {
    return { id: o.id || null, n: String(o.n || "").slice(0, 60), d: /^\d{4}-\d{2}-\d{2}$/.test(o.d || "") ? o.d : "",
      h: (o.h || []).slice(0, MAX).map(function (x) { return { s: String(x[0]).toUpperCase(), q: Math.max(0, Math.round(+x[1] || 0)), p: +x[2] > 0 ? Math.round(+x[2] * 100) / 100 : null }; }) };
  }
  function toStore(b) { return { id: b.id, n: b.n, d: b.d, h: b.h.map(function (x) { return [x.s, x.q, x.p]; }) }; }
  function encode(b) {
    var h = b.h.map(function (x) { return encodeURIComponent(x.s) + ":" + (x.q > 0 ? x.q : 0) + (x.p > 0 ? ":" + x.p : ""); }).join(",");
    return "bk=" + (b.d || "") + "/" + h + (b.n ? "/" + encodeURIComponent(b.n) : "");
  }
  function dec(s) { try { return decodeURIComponent(s); } catch (e) { return s; } }
  function decode(str) {
    var parts = String(str).replace(/^#?bk=/, "").split("/"), seen = {};
    var h = (parts[1] || "").split(",").map(function (t) {
      var a = t.split(":"), s = dec(a[0] || "").trim().toUpperCase();
      if (!s || seen[s] || !/^[A-Z0-9&.\-]{1,20}$/.test(s)) return null;
      seen[s] = 1;
      return { s: s, q: Math.max(0, Math.round(+a[1] || 0)), p: +a[2] > 0 ? Math.round(+a[2] * 100) / 100 : null };
    }).filter(Boolean).slice(0, MAX);
    return { id: null, n: parts.length > 2 ? dec(parts.slice(2).join("/")).slice(0, 60) : "", d: /^\d{4}-\d{2}-\d{2}$/.test(parts[0]) ? parts[0] : "", h: h };
  }
  function title(b) {
    if (b.n) return b.n;
    var s = b.h.map(function (x) { return x.s; });
    return s.length ? (s.slice(0, 3).join(", ") + (s.length > 3 ? " +" + (s.length - 3) : "")) : "My basket";
  }

  /* ---------- elements ---------- */
  var rowsEl = $("bkRows"), outEl = $("bkOut"), holdEl = $("bkHold"), find = $("bkFind"), list = $("bkList");
  var nameEl = $("bkName"), dateEl = $("bkDate"), preEl = $("bkPre");

  /* ---------- rows (the builder) ---------- */
  function renderRows() {
    if (!cur.h.length) { rowsEl.innerHTML = ""; return; }
    rowsEl.innerHTML = '<div class="bk-head" aria-hidden="true"><span>Stock</span><span>Qty</span><span>Buy price ₹</span><span></span></div>' +
      cur.h.map(function (h, i) {
        var info = BY[h.s];
        return '<div class="bk-row" data-i="' + i + '"><div class="bk-nm"><div class="s">' + esc(h.s) + '</div><div class="nm">' + esc(info ? info.n : "Not in the NSE list") + "</div></div>" +
          '<label class="bk-in"><span>Qty</span><input data-k="q" type="number" inputmode="numeric" min="1" step="1" value="' + (h.q > 0 ? h.q : "") + '" aria-label="Quantity of ' + esc(h.s) + '"></label>' +
          '<label class="bk-in"><span>Buy price ₹</span><input data-k="p" type="number" inputmode="decimal" min="0" step="0.05" value="' + (h.p > 0 ? h.p : "") + '" aria-label="Buy price of ' + esc(h.s) + ' in rupees"></label>' +
          '<button type="button" class="bk-x" data-del="' + i + '" aria-label="Remove ' + esc(h.s) + '">×</button></div>';
      }).join("");
  }
  function syncForm() {
    nameEl.value = cur.n;
    if (META) { dateEl.min = META.start; dateEl.max = META.asOf; }
    dateEl.value = cur.d;
    renderRows();
  }
  rowsEl.addEventListener("input", function (e) {
    var t = e.target, row = t.closest(".bk-row");
    if (!row) return;
    var h = cur.h[+row.dataset.i];
    if (!h) return;
    if (t.dataset.k === "q") h.q = t.value === "" ? 0 : Math.max(0, Math.floor(+t.value || 0));
    if (t.dataset.k === "p") h.p = +t.value > 0 ? Math.round(+t.value * 100) / 100 : null;
    changed();
  });
  rowsEl.addEventListener("change", function (e) { /* tidy what was typed */
    var t = e.target, row = t.closest(".bk-row"), h = row && cur.h[+row.dataset.i];
    if (!h) return;
    if (t.dataset.k === "q") t.value = h.q > 0 ? h.q : "";
    if (t.dataset.k === "p") t.value = h.p > 0 ? h.p : "";
  });
  rowsEl.addEventListener("click", function (e) {
    var b = e.target.closest("[data-del]");
    if (!b) return;
    var i = +b.dataset.del;
    cur.h.splice(i, 1);
    renderRows();
    changed();
    var next = rowsEl.querySelector('[data-i="' + Math.min(i, cur.h.length - 1) + '"] .bk-x');
    (next || find).focus();
  });
  nameEl.addEventListener("input", function () { cur.n = nameEl.value.slice(0, 60); changed(); });
  dateEl.addEventListener("change", function () { if (/^\d{4}-\d{2}-\d{2}$/.test(dateEl.value)) { cur.d = dateEl.value; changed(); } });
  preEl.addEventListener("click", function (e) {
    var b = e.target.closest("[data-m]");
    if (!b || !META) return;
    cur.d = monthsBack(+b.dataset.m);
    dateEl.value = cur.d;
    changed();
  });

  /* ---------- stock search ---------- */
  var opts = [], act = -1;
  function wordStart(n, w) { return n.indexOf(w) === 0 || n.indexOf(" " + w) >= 0 || n.indexOf("(" + w) >= 0 || n.indexOf("-" + w) >= 0 || n.indexOf("&" + w) >= 0; }
  function matches(q) {
    q = q.trim().toUpperCase().replace(/\s+/g, " ");
    if (!q) return [];
    var words = q.split(" "), hit = [];
    for (var i = 0; i < STOCKS.length; i++) {
      var o = BY[STOCKS[i][0]], tier = 9;
      if (o.up === q || o.old.indexOf(q) >= 0) tier = 0;
      else if (o.up.indexOf(q) === 0 || o.nu.indexOf(q) === 0 || o.old.some(function (x) { return x.indexOf(q) === 0; })) tier = 1;
      else if (words.every(function (w) { return wordStart(o.nu, w); })) tier = 2;
      else if (o.up.indexOf(q) > 0 || o.nu.indexOf(q) > 0) tier = 3;
      if (tier < 9) hit.push([tier, o.rank, o]);
    }
    hit.sort(function (a, b) { return a[0] - b[0] || a[1] - b[1]; });
    return hit.slice(0, 8).map(function (x) { return x[2]; });
  }
  function openList(html) { list.innerHTML = html; list.hidden = false; find.setAttribute("aria-expanded", "true"); }
  function closeList() { list.hidden = true; list.innerHTML = ""; opts = []; act = -1; find.setAttribute("aria-expanded", "false"); find.removeAttribute("aria-activedescendant"); }
  function search() {
    var q = find.value;
    if (!q.trim()) { closeList(); return; }
    if (!META) { openList('<li class="none">Loading the stock list…</li>'); return; }
    opts = matches(q); act = opts.length ? 0 : -1;
    if (!opts.length) { openList('<li class="none">No NSE stock matches “' + esc(q.trim()) + '”.</li>'); return; }
    openList(opts.map(function (o, i) {
      var inB = cur.h.some(function (h) { return h.s === o.s; });
      return '<li role="option" id="bkOpt' + i + '" data-s="' + esc(o.s) + '" aria-selected="' + (i === act) + '"><b>' + esc(o.s) + '</b><span class="nm">' + esc(o.n) +
        (o.old.length ? " · was " + esc(o.old.join(", ")) : "") + (inB ? " · in basket" : "") + '</span><span class="num">₹' + px2(o.last) + "</span></li>";
    }).join(""));
    find.setAttribute("aria-activedescendant", "bkOpt0");
  }
  function moveAct(k) {
    if (!opts.length) return;
    act = (act + k + opts.length) % opts.length;
    Array.prototype.forEach.call(list.children, function (li, i) { li.setAttribute("aria-selected", String(i === act)); });
    find.setAttribute("aria-activedescendant", "bkOpt" + act);
    var li = list.children[act]; if (li && li.scrollIntoView) li.scrollIntoView({ block: "nearest" });
  }
  function pick(s) {
    closeList();
    find.value = "";
    var i = -1;
    cur.h.forEach(function (h, k) { if (h.s === s) i = k; });
    if (i < 0) {
      if (cur.h.length >= MAX) { note("bkFormNote", "A basket can hold up to " + MAX + " stocks."); return; }
      cur.h.push({ s: s, q: 1, p: null });
      i = cur.h.length - 1;
      renderRows();
      changed();
      loadPx(s).then(changed, changed);
    }
    var q = rowsEl.querySelector('[data-i="' + i + '"] input[data-k="q"]');
    if (q) { q.focus(); q.select(); }
  }
  find.addEventListener("input", search);
  find.addEventListener("focus", function () { if (find.value.trim()) search(); });
  find.addEventListener("blur", function () { setTimeout(closeList, 120); });
  find.addEventListener("keydown", function (e) {
    if (e.key === "ArrowDown") { e.preventDefault(); if (list.hidden) search(); else moveAct(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); moveAct(-1); }
    else if (e.key === "Enter") { e.preventDefault(); if (opts[act]) pick(opts[act].s); }
    else if (e.key === "Escape") { if (!list.hidden) { e.preventDefault(); closeList(); } }
  });
  list.addEventListener("pointerdown", function (e) {
    var li = e.target.closest("li[data-s]");
    if (!li) return;
    e.preventDefault();
    pick(li.dataset.s);
  });

  function note(id, text) {
    var el = $(id), old = el.dataset.base || el.textContent;
    el.dataset.base = old;
    el.textContent = text;
    clearTimeout(el._t);
    el._t = setTimeout(function () { el.textContent = old; }, 4000);
  }

  /* ---------- the numbers ---------- */
  function compute() {
    var D = META.dates, L = D.length - 1, NF = META.nifty;
    var si = startIndex(cur.d), rows = [], inv = 0;
    cur.h.forEach(function (h) {
      var info = BY[h.s] || { s: h.s, n: "" }, px = PXD[h.s];
      if (px === undefined) { rows.push({ h: h, info: info, err: "Loading price…" }); return; }
      if (px === null) { rows.push({ h: h, info: info, err: "No price data for this stock" }); return; }
      var f = px.f, c = px.c;
      var at = function (i) { return i < f ? null : c[Math.min(i - f, c.length - 1)]; };
      var auto = at(si), late = auto == null;
      if (late) auto = c[0];
      if (!(h.q > 0)) { rows.push({ h: h, info: info, err: "Enter the quantity", auto: auto }); return; }
      var buy = h.p > 0 ? h.p : auto, now = at(L), from = Math.max(si, f);
      var r = { h: h, info: info, q: h.q, at: at, f: f, auto: auto, late: late, buy: buy, now: now,
        inv: h.q * buy, val: h.q * now, nifty: NF[L] / NF[from] - 1, stale: px.l != null && px.l < L ? D[px.l] : null };
      r.ret = r.val / r.inv - 1;
      rows.push(r);
      inv += r.inv;
    });
    var ok = rows.filter(function (r) { return !r.err; }), pts = [];
    /* "same money in Nifty 50": each stock's money goes into Nifty on the day it went into the basket
       (the buy date, or the listing day for a stock listed later); until then it is cash on both sides */
    ok.forEach(function (r) { r.from = Math.max(si, r.f); });
    if (ok.length) {
      for (var i = si; i <= L; i++) {
        var v = 0, nv = 0;
        for (var k = 0; k < ok.length; k++) {
          var o = ok[k], x = o.at(i);
          v += o.q * (x == null ? o.buy : x);
          nv += i < o.from ? o.inv : o.inv * NF[i] / NF[o.from];
        }
        pts.push({ i: i, d: D[i], v: v, b: v / inv - 1, n: nv / inv - 1, nv: nv, lvl: NF[i] });
      }
    }
    var end = pts[pts.length - 1];
    return { si: si, L: L, rows: rows, ok: ok, inv: inv, pts: pts, val: end ? end.v : 0, rb: end ? end.b : 0, rn: end ? end.n : 0,
      n0: NF[si], n1: NF[L], d0: D[si], d1: D[L] };
  }

  /* ---------- output ---------- */
  function shareRow(url, text) {
    var u = encodeURIComponent(url), t = encodeURIComponent(text);
    return '<div class="share-row"><button type="button" class="btn" data-share="' + esc(url.split("#")[1]) + '" data-title="' + esc(text) + '">' + (I.share || "") + "Share link</button>" +
      '<a class="btn" target="_blank" rel="noopener" href="' + esc("https://t.me/share/url?url=" + u + "&text=" + t) + '">' + (I.tg || "") + "Telegram</a>" +
      '<a class="btn" target="_blank" rel="noopener" href="' + esc("https://wa.me/?text=" + encodeURIComponent(text + " " + url)) + '">' + (I.wa || "") + "WhatsApp</a>" +
      '<a class="btn" target="_blank" rel="noopener" href="' + esc("https://x.com/intent/post?text=" + t + "&url=" + u) + '" aria-label="Share on X">' + (I.x || "X") + "</a>" +
      '<span class="ok" hidden>Link copied</span></div>';
  }
  function tile(label, value, sub, c) {
    return '<div class="card"><div class="label">' + label + '</div><div class="val ' + (c || "") + '">' + value + "</div>" + (sub ? '<div class="sub">' + sub + "</div>" : "") + "</div>";
  }
  function render() {
    if (!META) return;
    $("bkAsOf").textContent = "Prices: close of " + dstr(META.asOf);
    Array.prototype.forEach.call(preEl.children, function (b) {
      var mm = +b.dataset.m;
      b.hidden = monthsBackRaw(mm) < META.dates[0];
      b.setAttribute("aria-pressed", String(!b.hidden && !!cur.d && META.dates[startIndex(cur.d)] === monthsBack(mm)));
    });
    var R = compute();
    // date note
    var dn = "";
    if (cur.d && cur.d < META.start) dn = "Price history starts " + dstr(META.start) + ", so the basket is counted from that day.";
    else if (cur.d && cur.d > META.asOf) dn = "That date is after the latest prices (" + dstr(META.asOf) + ").";
    else if (cur.d && R.d0 !== cur.d) dn = "No trading on " + dstr(cur.d) + "; using the close of " + dstr(R.d0) + ".";
    $("bkDateNote").textContent = dn;
    // placeholders = auto buy price
    R.rows.forEach(function (r, i) {
      var row = rowsEl.querySelector('[data-i="' + i + '"]');
      if (!row) return;
      var p = row.querySelector('input[data-k="p"]');
      if (p) p.placeholder = r.auto != null ? px2(r.auto) : "";
      row.classList.toggle("bad", r.err === "No price data for this stock");
    });
    $("bkShared").hidden = !sharedView;
    renderMine();

    if (!cur.h.length) {
      outEl.innerHTML = '<div class="card bk-empty"><div class="label">Start here</div><p>Type a stock name or symbol in <b>+ Add a stock</b>, then set the quantity and the price you paid. The comparison with Nifty 50 shows up here.</p>' +
        '<button type="button" class="btn" id="bkExample">Try an example basket</button></div>';
      holdEl.innerHTML = "";
      $("bkLive").textContent = "";
      return;
    }
    if (!R.ok.length) {
      var waiting = R.rows.some(function (r) { return r.err === "Loading price…"; });
      outEl.innerHTML = '<div class="card empty">' + (waiting ? "Loading prices…" : "Enter a quantity for at least one stock to see the comparison.") + "</div>";
      holdEl.innerHTML = holdings(R);
      return;
    }
    var diff = R.rb - R.rn, money = R.val - R.inv * (1 + R.rn), days = (new Date(R.d1) - new Date(R.d0)) / 864e5;
    var pp = Number((Math.abs(diff) * 100).toFixed(1));
    var verdict = pp === 0 ? "Level with Nifty 50 over this period." :
      (diff > 0 ? "Ahead of Nifty 50 by <b>" : "Behind Nifty 50 by <b>") + nf(pp, 1) + "%</b>: " + rs(Math.abs(money)) + (diff > 0 ? " more" : " less") +
      " than the same " + rs(R.inv) + " put in Nifty 50 on " + dstr(R.d0) + ".";
    var late = R.ok.filter(function (r) { return r.late; });
    if (late.length) verdict += " " + late.map(function (r) { return esc(r.h.s); }).join(", ") + (late.length === 1 ? " was" : " were") +
      " listed after the buy date, so " + (late.length === 1 ? "its" : "their") + " money is counted from the listing day, in the basket and in Nifty 50.";
    var cagr = "";
    if (days > 380) { /* per-year figures only once the basket is clearly older than a year */
      var y = days / 365.25, cb = Math.pow(1 + R.rb, 1 / y) - 1, cn = Math.pow(1 + R.rn, 1 / y) - 1;
      cagr = '<p class="bk-cagr">Per year (CAGR): basket ' + pct(cb) + " · Nifty 50 " + pct(cn) + "</p>";
    }
    var url = location.href.split("#")[0] + "#" + encode(cur);
    var shareText = title(cur) + ": " + pct(R.rb) + " vs Nifty 50 " + pct(R.rn) + " since " + dstr(R.d0);
    outEl.innerHTML =
      '<div class="card bk-hero"><div class="label">' + esc(title(cur)) + " · since " + dstr(R.d0) + " · " + span(R.d0, R.d1) + "</div>" +
        '<div class="bk-vs"><div><div class="label k"><span class="lk b"></span>Basket</div><div class="v ' + sgn(R.rb) + '">' + pct(R.rb) + "</div></div>" +
        '<div><div class="label k"><span class="lk n"></span>Nifty 50</div><div class="v ' + sgn(R.rn) + '">' + pct(R.rn) + "</div></div></div>" +
        '<p class="bk-verdict">' + verdict + "</p>" + cagr + "</div>" +
      '<div class="bk-tiles">' +
        tile("Invested", rs(R.inv), R.ok.length + (R.ok.length === 1 ? " stock" : " stocks")) +
        tile("Value now", rs(R.val), "close of " + dstr(R.d1, { day: "numeric", month: "short" })) +
        tile("Profit / loss", rsS(R.val - R.inv), pct(R.rb), sgn(R.rb)) +
        tile("Same money in Nifty 50", rs(R.inv * (1 + R.rn)), "Nifty " + nf(R.n0, 0) + " → " + nf(R.n1, 0)) +
      "</div>" +
      '<div class="card"><div class="bk-ch-head"><div class="label">Return since ' + dstr(R.d0) + '</div><div class="bk-legend" aria-hidden="true"><span><i class="lk b"></i>Basket</span><span><i class="lk n"></i>Nifty 50</span></div></div>' +
        '<div class="bk-chart" id="bkChart" tabindex="0" role="img" aria-label="' + esc("Line chart of returns since " + dstr(R.d0) + ": basket " + pct(R.rb) + ", Nifty 50 " + pct(R.rn) + ". Use the left and right arrow keys to read each day.") + '"></div>' +
        chartTable(R) + "</div>" +
      shareRow(url, shareText);
    drawChart($("bkChart"), R);
    holdEl.innerHTML = holdings(R);
    $("bkLive").textContent = "Basket " + pct(R.rb) + ", Nifty 50 " + pct(R.rn) + ".";
  }

  function holdings(R) {
    if (!R.rows.length) return "";
    var rows = R.rows.map(function (r) {
      var name = '<b>' + esc(r.h.s) + '</b><span class="nm">' + esc(r.info.n || "") + "</span>";
      if (r.err) return "<tr><td>" + name + '</td><td class="num">' + (r.h.q || "") + '</td><td colspan="8" style="text-align:left;color:var(--muted)">' + esc(r.err) + "</td></tr>";
      var tags = (r.h.p > 0 ? "" : '<span class="bk-tag" title="Close on the buy date">close</span>') + (r.late ? '<span class="bk-tag" title="Listed after the buy date; counted from its first close">from ' + dstr(META.dates[r.f], { day: "numeric", month: "short", year: "2-digit" }) + "</span>" : "");
      var rel = r.ret - r.nifty;
      return "<tr><td>" + name + '</td><td class="num">' + nf(r.q, 0) + '</td><td class="num">' + px2(r.buy) + tags + '</td><td class="num">' + px2(r.now) +
        (r.stale ? '<span class="bk-tag" title="No trade since then">' + dstr(r.stale, { day: "numeric", month: "short" }) + "</span>" : "") +
        '</td><td class="num">' + rs(r.inv) + '</td><td class="num">' + rs(r.val) + '</td><td class="num ' + sgn(r.ret) + '">' + rsS(r.val - r.inv) +
        '</td><td class="num ' + sgn(r.ret) + '">' + pct(r.ret) + '</td><td class="num ' + sgn(rel) + '">' + pct(rel) + '</td><td class="num">' + nf(r.val / R.val * 100, 1) + "%</td></tr>";
    }).join("");
    var foot = R.ok.length ? '<tfoot><tr><td>Total</td><td></td><td></td><td></td><td class="num">' + rs(R.inv) + '</td><td class="num">' + rs(R.val) + '</td><td class="num ' + sgn(R.rb) + '">' + rsS(R.val - R.inv) +
      '</td><td class="num ' + sgn(R.rb) + '">' + pct(R.rb) + '</td><td class="num ' + sgn(R.rb - R.rn) + '">' + pct(R.rb - R.rn) + '</td><td class="num">100%</td></tr></tfoot>' : "";
    return '<div class="label" style="margin-bottom:8px">Stocks in this basket</div><div class="table-wrap"><table><thead><tr><th>Stock</th><th>Qty</th><th>Buy price ₹</th><th>Price now ₹</th><th>Invested</th><th>Value now</th><th>Profit / loss</th><th>Return</th><th>vs Nifty 50</th><th>Weight</th></tr></thead><tbody>' +
      rows + "</tbody>" + foot + "</table></div>";
  }

  function chartTable(R) { /* the chart's numbers, month by month, for anyone who can't use the chart */
    var P = R.pts, pick = [];
    if (P.length < 2) return "";
    P.forEach(function (p, k) { if (P.length <= 40 || k === 0 || k === P.length - 1 || p.d.slice(0, 7) !== P[k + 1].d.slice(0, 7)) pick.push(p); });
    return '<details class="bk-data"><summary>Show chart data</summary><div class="table-wrap"><table><thead><tr><th>Date</th><th>Basket</th><th>Nifty 50</th><th>Basket value</th><th>Same money in Nifty</th></tr></thead><tbody>' +
      pick.reverse().map(function (p) {
        return "<tr><td>" + dstr(p.d) + '</td><td class="num ' + sgn(p.b) + '">' + pct(p.b) + '</td><td class="num ' + sgn(p.n) + '">' + pct(p.n) + '</td><td class="num">' + rs(p.v) + '</td><td class="num">' + rs(p.nv) + "</td></tr>";
      }).join("") + "</tbody></table></div></details>";
  }

  /* ---------- chart: two lines (basket, Nifty 50), % return since the buy date ---------- */
  function niceStep(raw) { var p = Math.pow(10, Math.floor(Math.log10(raw))), m = raw / p; return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p; }
  function drawChart(host, R) {
    var P = R.pts, n = P.length;
    if (n < 2) { host.innerHTML = '<div class="bk-nochart">The buy date is the latest trading day, so there is nothing to compare yet. Pick an earlier date, or check again after a few market days.</div>'; host.removeAttribute("tabindex"); return; }
    var W = Math.max(280, Math.round(host.clientWidth || 600)), H = W < 480 ? 230 : 270;
    var m = { l: 50, r: 64, t: 12, b: 28 }, pw = W - m.l - m.r, ph = H - m.t - m.b;
    var lo = 0, hi = 0;
    P.forEach(function (p) { lo = Math.min(lo, p.b, p.n); hi = Math.max(hi, p.b, p.n); });
    if (hi - lo < 0.01) { hi += 0.005; lo -= 0.005; }
    var step = niceStep((hi - lo) / 4);
    lo = Math.floor(lo / step - 1e-9) * step; hi = Math.ceil(hi / step + 1e-9) * step;
    var X = function (i) { return m.l + pw * i / (n - 1); }, Y = function (v) { return m.t + ph * (hi - v) / (hi - lo); };
    var dp = step * 100 < 1 ? 1 : 0, s = "";
    for (var v = lo; v <= hi + step / 2; v += step) {
      var y = Y(v).toFixed(1), zero = Math.abs(v) < step / 2;
      s += '<line class="' + (zero ? "zero-l" : "grid-l") + '" x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + y + '" y2="' + y + '"/>' +
        '<text class="ax" x="' + (m.l - 8) + '" y="' + y + '" dy="0.35em" text-anchor="end">' + (zero ? "0%" : pct(v, dp)) + "</text>";
    }
    // x labels: month starts for long spans, evenly spaced days for short ones
    var maxL = Math.max(2, Math.floor(pw / 74)), cand = [], days = (new Date(R.d1) - new Date(R.d0)) / 864e5, fmtX;
    if (days > 70) {
      for (var i = 1; i < n; i++) if (P[i].d.slice(0, 7) !== P[i - 1].d.slice(0, 7)) cand.push(i);
      var every = Math.ceil(cand.length / maxL);
      cand = cand.filter(function (_, k) { return k % every === 0; });
      fmtX = function (d) { return new Date(d + "T00:00:00").toLocaleDateString("en-IN", { month: "short" }) + " \u2019" + d.slice(2, 4); };
    } else {
      var c = Math.min(maxL, n);
      for (var k = 0; k < c; k++) cand.push(Math.round(k * (n - 1) / Math.max(1, c - 1)));
      fmtX = function (d) { return dstr(d, { day: "numeric", month: "short" }); };
    }
    cand.forEach(function (i) {
      var x = X(i), a = x < m.l + 20 ? "start" : x > W - m.r - 20 ? "end" : "middle";
      s += '<text class="ax" x="' + x.toFixed(1) + '" y="' + (H - 8) + '" text-anchor="' + a + '">' + fmtX(P[i].d) + "</text>";
    });
    var path = function (key) { return P.map(function (p, i) { return (i ? "L" : "M") + X(i).toFixed(1) + " " + Y(p[key]).toFixed(1); }).join(""); };
    s += '<path class="ln n" d="' + path("n") + '"/><path class="ln b" d="' + path("b") + '"/>';
    // end dots + labels (nudged apart with a leader when the two ends meet)
    var ex = X(n - 1), yb = Y(P[n - 1].b), yn = Y(P[n - 1].n), lb = yb, ln = yn;
    if (Math.abs(lb - ln) < 16) { var mid = (lb + ln) / 2, up = yb <= yn; lb = mid + (up ? -8 : 8); ln = mid + (up ? 8 : -8); }
    [[yn, ln, "n", P[n - 1].n], [yb, lb, "b", P[n - 1].b]].forEach(function (e) {
      if (Math.abs(e[0] - e[1]) > 2) s += '<line class="lead" x1="' + (ex + 5) + '" y1="' + e[0].toFixed(1) + '" x2="' + (ex + 10) + '" y2="' + e[1].toFixed(1) + '"/>';
      s += '<circle class="dot ' + e[2] + '" cx="' + ex.toFixed(1) + '" cy="' + e[0].toFixed(1) + '" r="4"/>' +
        '<text class="end" x="' + (ex + 12) + '" y="' + e[1].toFixed(1) + '" dy="0.35em">' + pct(e[3]) + "</text>";
    });
    s += '<g class="hov" style="display:none"><line class="xh" y1="' + m.t + '" y2="' + (H - m.b) + '"/><circle class="dot n" r="4"/><circle class="dot b" r="4"/></g>';
    s += '<rect x="' + m.l + '" y="0" width="' + pw + '" height="' + H + '" fill="transparent"/>';
    host.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" width="' + W + '" height="' + H + '" aria-hidden="true">' + s + '</svg><div class="bk-tip" hidden></div>';

    var svg = host.firstChild, tip = host.lastChild, hov = svg.querySelector(".hov"), xh = hov.firstChild, cn = hov.children[1], cb = hov.children[2], curI = -1;
    function row(cls, val, label, extra) {
      var r = document.createElement("div"), k = document.createElement("i"), b = document.createElement("strong"), e = document.createElement("em");
      r.className = "r"; k.className = "lk " + cls; b.textContent = val; e.textContent = label + (extra ? " · " + extra : "");
      r.appendChild(k); r.appendChild(b); r.appendChild(e);
      return r;
    }
    function showAt(i) {
      i = Math.max(0, Math.min(n - 1, i)); curI = i;
      var p = P[i], x = X(i), sc = svg.getBoundingClientRect().width / W || 1;
      hov.style.display = "";
      xh.setAttribute("x1", x); xh.setAttribute("x2", x);
      cn.setAttribute("cx", x); cn.setAttribute("cy", Y(p.n));
      cb.setAttribute("cx", x); cb.setAttribute("cy", Y(p.b));
      tip.textContent = "";
      var d = document.createElement("div"); d.className = "d"; d.textContent = dstr(p.d, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
      tip.appendChild(d);
      tip.appendChild(row("b", pct(p.b), "Basket", rs(p.v)));
      tip.appendChild(row("n", pct(p.n), "Nifty 50", nf(p.lvl, 0)));
      tip.hidden = false;
      var tw = tip.offsetWidth, hw = host.clientWidth, left = x * sc + 14;
      if (left + tw > hw) left = x * sc - tw - 14;
      tip.style.left = Math.max(0, left) + "px";
      tip.style.top = Math.max(0, Math.min(Y(Math.max(p.b, p.n)) * sc - 20, host.clientHeight - tip.offsetHeight)) + "px";
    }
    function hide() { hov.style.display = "none"; tip.hidden = true; curI = -1; }
    function fromEvent(e) { var r = svg.getBoundingClientRect(); return Math.round(((e.clientX - r.left) * W / r.width - m.l) / pw * (n - 1)); }
    svg.addEventListener("pointermove", function (e) { showAt(fromEvent(e)); });
    svg.addEventListener("pointerdown", function (e) { showAt(fromEvent(e)); });
    svg.addEventListener("pointerleave", function (e) { if (e.pointerType === "mouse") hide(); });
    host.onkeydown = function (e) {
      var k = { ArrowLeft: -1, ArrowRight: 1, PageDown: -20, PageUp: 20 }[e.key];
      if (k) { e.preventDefault(); showAt((curI < 0 ? n - 1 : curI) + k); }
      else if (e.key === "Home") { e.preventDefault(); showAt(0); }
      else if (e.key === "End") { e.preventDefault(); showAt(n - 1); }
      else if (e.key === "Escape") hide();
    };
    host.onfocus = function () { if (curI < 0) showAt(n - 1); };
    host.onblur = hide;
  }

  /* ---------- saved baskets (this browser only) ---------- */
  function renderMine() {
    var L = readLS(LS_SAVED, []), el = $("bkMine");
    if (!L.length) { el.innerHTML = ""; return; }
    el.innerHTML = '<div class="label">My baskets · saved in this browser</div><div class="bk-mine-list">' + L.map(function (b) {
      var o = fromStore(b), names = o.h.map(function (x) { return x.s; });
      return '<div class="card item' + (b.id === cur.id ? " on" : "") + '"><button type="button" class="open" data-open="' + esc(b.id) + '"><b>' + esc(title(o)) + "</b><span>" +
        o.h.length + (o.h.length === 1 ? " stock" : " stocks") + (o.d ? " · since " + dstr(o.d) : "") + " · " + esc(names.slice(0, 4).join(", ")) + "</span></button>" +
        '<button type="button" class="bk-x del" data-drop="' + esc(b.id) + '" aria-label="Delete ' + esc(title(o)) + '">×</button></div>';
    }).join("") + "</div>";
  }
  $("bkMine").addEventListener("click", function (e) {
    var o = e.target.closest("[data-open]"), d = e.target.closest("[data-drop]"), L = readLS(LS_SAVED, []);
    if (o) {
      L.forEach(function (b) { if (b.id === o.dataset.open) { set(fromStore(b)); sharedView = false; } });
      panel.scrollIntoView({ block: "start" });
      changed(true);
    } else if (d) {
      if (!d.classList.contains("sure")) { d.classList.add("sure"); d.textContent = "Delete?"; setTimeout(function () { if (d.isConnected) { d.classList.remove("sure"); d.textContent = "×"; } }, 3000); return; }
      writeLS(LS_SAVED, L.filter(function (b) { return b.id !== d.dataset.drop; }));
      if (cur.id === d.dataset.drop) cur.id = null;
      saveDraft();
      renderMine();
    }
  });
  function save() {
    if (!cur.h.length) { note("bkFormNote", "Add at least one stock first."); find.focus(); return; }
    var L = readLS(LS_SAVED, []), id = cur.id || ("b" + Date.now().toString(36)), item = toStore(cur), at = -1;
    item.id = id; item.n = cur.n || title(cur); item.t = Date.now();
    L.forEach(function (b, k) { if (b.id === id) at = k; });
    if (at >= 0) L[at] = item; else L.unshift(item);
    if (!writeLS(LS_SAVED, L.slice(0, 30))) { note("bkFormNote", "This browser did not allow saving. Use Share link to keep the basket."); return; }
    cur.id = id; cur.n = item.n; nameEl.value = cur.n; sharedView = false;
    var ok = $("bkSaved"); ok.hidden = false; clearTimeout(ok._t); ok._t = setTimeout(function () { ok.hidden = true; }, 2500);
    changed(true);
  }
  $("bkSave").addEventListener("click", save);
  $("bkSaveCopy").addEventListener("click", save);
  $("bkNew").addEventListener("click", function () {
    set(blank()); cur.d = META ? monthsBack(12) : ""; sharedView = false;
    syncForm(); changed(true); find.focus();
  });
  outEl.addEventListener("click", function (e) {
    if (!e.target.closest("#bkExample") || !META) return;
    var b = blank(); b.n = "Example basket"; b.d = monthsBack(12);
    EXAMPLE.forEach(function (x) { var o = BY[x[0]]; if (o) b.h.push({ s: o.s, q: Math.max(1, Math.round(25000 / o.last)), p: null }); });
    set(b); sharedView = false; syncForm(); changed(true);
  });

  /* ---------- glue ---------- */
  function saveDraft() { if (!sharedView) writeLS(LS_DRAFT, toStore(cur)); }
  function set(b) { cur = b; syncForm(); }
  function changed(now) {
    if (sharedView && now !== true) sharedView = false; /* edits make the basket the visitor's own */
    saveDraft();
    clearTimeout(timer);
    timer = setTimeout(function () {
      if (!META) return;
      var need = cur.h.filter(function (h) { return PXD[h.s] === undefined; });
      render();
      if (need.length) Promise.all(need.map(function (h) { return loadPx(h.s).catch(function () { return null; }); })).then(render);
      if (!panel.hidden) {
        var h = cur.h.length ? "#" + encode(cur) : "#basket";
        if (location.hash !== h) history.replaceState(null, "", h);
      }
    }, now === true ? 0 : 120);
  }
  function boot(after) {
    if (!started) { started = true; outEl.innerHTML = '<div class="card empty">Loading prices…</div>'; }
    loadBase().then(function () {
      $("bkSrc").textContent = "Prices are NSE closing prices up to " + dstr(META.asOf) + ", adjusted for bonuses, splits and demergers. Returns are price returns without dividends, the same basis as the Nifty 50 index. " +
        "If you type your own buy price from before a bonus, split or demerger, use your broker's adjusted average price. " +
        "“vs Nifty 50” is the stock's return minus Nifty 50's return over the same days. Saved baskets stay in this browser; the share link carries the whole basket. For learning only, not a buy or sell recommendation.";
      after();
      cur.h.forEach(function (h) { if (!BY[h.s] && ALIAS[h.s]) h.s = ALIAS[h.s]; }); /* a stock renamed since the basket was made */
      if (!cur.d) cur.d = monthsBack(12);
      syncForm();
      changed(true);
    }, function () {
      started = false;
      outEl.innerHTML = '<div class="card empty">Could not load the price data. Check your connection and open this tab again.</div>';
    });
  }
  var draftLoaded = false;
  window.ISC_BASKET = {
    show: function () {
      boot(function () {
        if (!draftLoaded) { draftLoaded = true; var d = readLS(LS_DRAFT, null); if (d && d.h && !cur.h.length) cur = fromStore(d); }
      });
    },
    open: function (hash) {
      var b = decode(hash);
      draftLoaded = true;
      boot(function () { cur = b; sharedView = b.h.length > 0; });
    }
  };
  var resizeT = 0, lastW = window.innerWidth;
  window.addEventListener("resize", function () {
    if (window.innerWidth === lastW) return;
    lastW = window.innerWidth;
    clearTimeout(resizeT);
    resizeT = setTimeout(function () { if (!panel.hidden && META) render(); }, 150);
  });
  // the main script has already routed the page: pick up a #bk= link or an open Basket tab
  if (!panel.hidden) {
    var h0 = location.hash.slice(1);
    if (h0.indexOf("bk=") === 0) window.ISC_BASKET.open(h0); else window.ISC_BASKET.show();
  }
})();
