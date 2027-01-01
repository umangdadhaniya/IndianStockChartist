#!/usr/bin/env python3
"""
OH/OL Kite scanner: Open = High / Open = Low on the first 1-hour candle (09:15-10:15 IST), from one Kite (Zerodha) snapshot.
Read at 10:15, the day's open/high/low and last price ARE the first 1-hour candle, so one snapshot of ~2,000 stocks is enough.

Universe: Nifty 500 + the next listed NSE stocks by 20-day average turnover (NSE bhavcopy, EQ series, ETFs excluded),
1,998 stocks in all, so with NIFTY 50 and INDIA VIX it is exactly 4 Kite calls of 500.
Rules:
  Open = Low  (buy) : open within 0.1% of the low, green candle;  Open = High (sell): open within 0.1% of the high, red candle
  Body 65-85% of the range; wick on the other side 15-30% ("studied" when it is 20-25%, the range of the 2-year study)
  Strong = studied wick (20-25%) + all 4 checks: Nifty first hour same direction | India VIX prev close <= 15 |
           gap in trade direction <= 0.3% | prev close position >= 0.4 (buy) / <= 0.6 (sell)
  Liquidity: first-hour turnover (Kite volume x VWAP) of Rs 1 crore or more = OK, below = Low (hard to trade fast)
  VWAP side: Right = buy above VWAP / sell below VWAP at 10:15
SL = candle low (buy) / high (sell).

  python3 ohol_kite_scanner.py prep             -> universe.json + prints 'BATCH n: [...]' (4 lists of 500 Kite instruments)
  python3 ohol_kite_scanner.py wait HH:MM:SS    -> sleeps until that IST time (or 'now'); records the time in wait_done.txt
  python3 ohol_kite_scanner.py scan [--auto] [--dry] [FILES...]
        FILES = the saved Kite market (mode=quote) results; --auto also picks up recent saved tool results
        writes ohol_kite.html, ohol_kite.txt, ohol_kite_summary.json, OHOL_Kite_<date>.xlsx; prints SUBJECT: and ATTACH: lines
Exit codes: 3 MARKET_CLOSED, 4 DATA_ERROR.
"""
import sys, io, os, glob, json, time, hashlib, datetime as dt, concurrent.futures as cf
import numpy as np, pandas as pd, requests

HDR = {"User-Agent": "Mozilla/5.0"}
NIFTY500 = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"
EQUITY_L = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
BHAV = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{:%d%m%Y}.csv"
TOL, BODY, WICK, WICK_WIDE = 0.001, (65, 85), (20, 25), (15, 30)
VIX_MAX, GAP_MAX, POS_MIN = 15.0, 0.3, 0.4
LIQ_MIN_CR = 1.0
TOTAL, DAYS, BATCH = 1998, 20, 500
TICK, CROSS = "✓", "✗"
NIFTY, VIX = "NSE:NIFTY 50", "NSE:INDIA VIX"
AUTO_GLOBS = ["/tmp/claude-tool-results/*/*.txt", "/tmp/claude-tool-results/*.txt",
              "/root/.claude/projects/*/*/tool-results/*.txt"]
TURN_COL = "1st hr turnover (Rs Cr)"


def ist_now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=5, minutes=30)


def read_csv(url):
    df = pd.read_csv(io.StringIO(requests.get(url, headers=HDR, timeout=30).text))
    df.columns = [c.strip().upper() for c in df.columns]
    return df


def bhav(d):
    for _ in range(2):
        try:
            r = requests.get(BHAV.format(d), headers=HDR, timeout=30)
            if r.status_code == 404:
                return d, None
            if r.status_code == 200 and len(r.content) > 1000:
                x = pd.read_csv(io.StringIO(r.text)); x.columns = [c.strip() for c in x.columns]
                x["SYMBOL"] = x["SYMBOL"].astype(str).str.strip()
                x = x[x["SERIES"].astype(str).str.strip() == "EQ"].copy()
                for c in ["HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "TURNOVER_LACS"]:
                    x[c] = pd.to_numeric(x[c], errors="coerce")
                return d, x
        except Exception:
            time.sleep(1)
    return d, None


def prep():
    t0 = time.time(); day = ist_now().date()
    n5 = read_csv(NIFTY500); al = read_csv(EQUITY_L)
    al = al[al["SERIES"].astype(str).str.strip() == "EQ"]
    names = dict(zip(al["SYMBOL"].astype(str).str.strip(), al["NAME OF COMPANY"].astype(str).str.strip()))
    names.update(dict(zip(n5["SYMBOL"].astype(str).str.strip(), n5["COMPANY NAME"].astype(str).str.strip())))
    s500 = [s for s in n5["SYMBOL"].astype(str).str.strip() if not s.upper().startswith("DUMMY")]
    cands = [day - dt.timedelta(days=i) for i in range(1, 50)]
    cands = [d for d in cands if d.weekday() < 5][:32]
    with cf.ThreadPoolExecutor(8) as ex:
        res = list(ex.map(bhav, cands))
    got = sorted([(d, x) for d, x in res if x is not None], key=lambda t: t[0], reverse=True)[:DAYS]
    if not got:
        print("DATA_ERROR: no NSE bhavcopy"); sys.exit(4)
    tv = pd.concat([pd.DataFrame({"s": x["SYMBOL"], "t": x["TURNOVER_LACS"]}) for _, x in got]).groupby("s")["t"].mean()
    eq = set(al["SYMBOL"].astype(str).str.strip())
    rest = tv[(~tv.index.isin(set(s500))) & tv.index.isin(eq)].sort_values(ascending=False).head(TOTAL - len(s500))
    group = {s: "Nifty 500" for s in s500}
    for i, s in enumerate(rest.index):
        group[s] = "Rank 501-1000" if i < 500 else ("Rank 1001-1500" if i < 1000 else "Rank 1501-2000")
    pday, px = got[0]
    prev = {r.SYMBOL: [float(r.HIGH_PRICE), float(r.LOW_PRICE), float(r.CLOSE_PRICE)] for r in px.itertuples()
            if pd.notna(r.HIGH_PRICE) and pd.notna(r.LOW_PRICE) and pd.notna(r.CLOSE_PRICE)}
    syms = list(group)
    turn = {s: round(float(tv[s]) / 100, 2) for s in syms if s in tv.index and pd.notna(tv[s])}
    inst = [NIFTY, VIX] + ["NSE:" + s for s in syms]
    batches = [inst[i:i + BATCH] for i in range(0, len(inst), BATCH)]
    json.dump(dict(day=str(day), prev_day=str(pday), bhav_days=len(got), symbols=syms, group=group,
                   names={s: names.get(s, s) for s in syms}, prev=prev, turn=turn), open("universe.json", "w"))
    json.dump(batches, open("kite_batches.json", "w"))
    print(f"PREP_OK universe {len(syms)} stocks (Nifty 500: {len(s500)}, next: {len(rest)}) | prev day {pday} | "
          f"bhav days {len(got)} | {len(batches)} Kite batches {[len(b) for b in batches]} | {time.time() - t0:.1f}s")
    for i, b in enumerate(batches, 1):
        print(f"BATCH {i}: " + json.dumps(b))


def wait(arg):
    now = ist_now()
    if arg != "now":
        hh, mm, ss = map(int, arg.split(":"))
        tgt = now.replace(hour=hh, minute=mm, second=ss, microsecond=0)
        if tgt > now:
            time.sleep((tgt - now).total_seconds())
    t = ist_now(); open("wait_done.txt", "w").write(t.isoformat())
    print(f"WAIT_DONE {t:%H:%M:%S} IST - fetch Kite now")


def load_kite(files):
    data, meta, used = {}, [], []
    for f in files:
        try:
            j = json.loads(open(f).read().strip())
        except Exception:
            continue
        if isinstance(j, list):
            try:
                j = json.loads("".join(p.get("text", "") for p in j if isinstance(p, dict)))
            except Exception:
                continue
        if isinstance(j, dict) and isinstance(j.get("data"), dict) and any(
                isinstance(v, dict) and "ohlc" in v for v in j["data"].values()):
            meta.append(j.get("meta", {})); data.update(j["data"]); used.append(f)
    return data, meta, used


def shape(c):
    """Candle rules. Returns (setup, direction, body %, wick %, studied wick?) or None."""
    r = c["H"] - c["L"]
    if r <= 0:
        return None
    body = abs(c["C"] - c["O"]) / r * 100; upw = (c["H"] - max(c["O"], c["C"])) / r * 100; loww = (min(c["O"], c["C"]) - c["L"]) / r * 100
    if not (BODY[0] <= body <= BODY[1]):
        return None
    if c["O"] - c["L"] <= TOL * c["O"] and c["C"] > c["O"] and WICK_WIDE[0] <= upw <= WICK_WIDE[1]:
        return "Open = Low", 1, body, upw, WICK[0] <= upw <= WICK[1]
    if c["H"] - c["O"] <= TOL * c["O"] and c["C"] < c["O"] and WICK_WIDE[0] <= loww <= WICK_WIDE[1]:
        return "Open = High", -1, body, loww, WICK[0] <= loww <= WICK[1]
    return None


def cpr_note(o, pH, pL, pC):
    P = (pH + pL + pC) / 3; bc = (pH + pL) / 2; tc = 2 * P - bc; top, bot = max(tc, bc), min(tc, bc)
    if bot <= o <= top:
        return "Inside CPR"
    dd = min(abs(o - top), abs(o - bot)) / o * 100
    return "Within 0.5%" if dd <= 0.5 else f"{dd:.1f}% away"


def scan(args):
    t0 = time.time(); dry = "--dry" in args
    files = [a for a in args if not a.startswith("--")]
    if "--auto" in args:
        cut = time.time() - 40 * 60
        files += [f for g in AUTO_GLOBS for f in glob.glob(g) if os.path.getmtime(f) >= cut]
    U = json.load(open("universe.json")); data, meta, used = load_kite(sorted(set(files), key=os.path.getmtime))
    if not data:
        print("DATA_ERROR: no Kite quote results found (files: %d)" % len(files)); sys.exit(4)
    day = ist_now().date()
    n, v = data.get(NIFTY), data.get(VIX)
    if not n or not n.get("ohlc") or not n["ohlc"].get("open"):
        print("DATA_ERROR: NIFTY 50 missing from the Kite results"); sys.exit(4)
    ts = str(n.get("timestamp") or "")
    at = ts[11:19] if len(ts) >= 19 else f"{ist_now():%H:%M:%S}"
    same = tot = 0  # holiday check: on a closed day the last price equals yesterday's bhavcopy close for almost every stock
    for s_ in U["symbols"]:
        q, p_ = data.get("NSE:" + s_), U["prev"].get(s_)
        if q and p_ and q.get("last_price"):
            tot += 1; same += abs(float(q["last_price"]) - p_[2]) < 1e-6
    if tot > 200 and same / tot > 0.8:
        print(f"MARKET_CLOSED ({same}/{tot} stocks unchanged from the {U['prev_day']} close)"); sys.exit(3)
    nO, nC = float(n["ohlc"]["open"]), float(n["last_price"])
    ndir = 1 if nC > nO else -1; nchg = (nC / nO - 1) * 100
    vix = float(v["ohlc"]["close"]) if v and v.get("ohlc") and v["ohlc"].get("close") else None
    vix_ok = vix is not None and vix <= VIX_MAX
    turn20 = U.get("turn", {})
    rows, scanned, missing, times = [], 0, [], []
    for s in U["symbols"]:
        q = data.get("NSE:" + s)
        if not q or not q.get("ohlc"):
            missing.append(s); continue
        o = q["ohlc"]; O, H, L, C = float(o.get("open") or 0), float(o.get("high") or 0), float(o.get("low") or 0), float(q.get("last_price") or 0)
        kpc = float(o.get("close") or 0)
        if min(O, H, L, C) <= 0:
            continue
        kt = str(q.get("timestamp") or "")[11:19]
        if kt:
            times.append(kt)
        p = U["prev"].get(s)
        pH, pL, pC = (p if p else [np.nan, np.nan, kpc])
        pC = kpc if kpc > 0 else pC
        scanned += 1
        k = shape(dict(O=O, H=H, L=L, C=C))
        if not k:
            continue
        typ, d, body, wick, studied = k
        vwap = float(q.get("average_price") or 0) or (O + C) / 2
        fh_turn = float(q.get("volume") or 0) * vwap / 1e7
        gap = (O / pC - 1) * 100 if pC and pC > 0 else np.nan
        rng = pH - pL if p else np.nan
        pos = (pC - pL) / rng if (p and rng > 0) else np.nan
        posd = pos if d > 0 else (1 - pos if not np.isnan(pos) else np.nan)
        sl = L if d > 0 else H
        checks = {"Nifty same direction": d == ndir, "VIX <= 15": bool(vix_ok),
                  "Gap <= 0.3%": bool(gap * d <= GAP_MAX) if not np.isnan(gap) else False,
                  "Prev close OK": bool(posd >= POS_MIN) if not np.isnan(posd) else False}
        rows.append({"Symbol": s, "Company": U["names"].get(s, s), "Group": U["group"].get(s, ""), "Setup": typ,
                     "Side": "Buy" if d > 0 else "Sell", "Open": round(O, 2), "High": round(H, 2), "Low": round(L, 2),
                     "Close 10:15": round(C, 2), "SL (candle)": round(sl, 2), "Risk %": round(abs(C - sl) / C * 100, 2),
                     "Body %": round(body, 1), "Wick %": round(wick, 1),
                     "Wick type": "Studied 20-25%" if studied else "Wide 15-30%",
                     TURN_COL: round(fh_turn, 2), "Avg day turnover 20d (Rs Cr)": turn20.get(s),
                     "Liquidity": "OK" if fh_turn >= LIQ_MIN_CR else "Low",
                     "VWAP": round(vwap, 2), "VWAP side": "Right" if (C - vwap) * d >= 0 else "Wrong",
                     "Gap %": None if np.isnan(gap) else round(gap, 2),
                     "Prev close position": None if np.isnan(pos) else round(pos, 2),
                     "Open vs CPR": cpr_note(O, pH, pL, pC) if p else "", "Kite time": kt,
                     **{kk: (TICK if vv else CROSS) for kk, vv in checks.items()},
                     "Checks passed": int(sum(checks.values())),
                     "Strong": "Yes" if (all(checks.values()) and studied) else "No"})
    df = pd.DataFrame(rows)
    if len(df):
        df["_n"] = (df["Nifty same direction"] == TICK).astype(int)
        df["_l"] = (df["Liquidity"] == "OK").astype(int)
        df["_w"] = (df["Wick type"] == "Studied 20-25%").astype(int)
        df = df.sort_values(["Strong", "_n", "_l", "Checks passed", "_w", TURN_COL],
                            ascending=False).drop(columns=["_n", "_l", "_w"]).reset_index(drop=True)
    strong = df[df.Strong == "Yes"].reset_index(drop=True) if len(df) else df
    ndf = df[(df["Nifty same direction"] == TICK) & (df.Strong != "Yes")].reset_index(drop=True) if len(df) else df
    against = int((df["Nifty same direction"] == CROSS).sum()) if len(df) else 0
    low = int((df["Liquidity"] == "Low").sum()) if len(df) else 0
    studied_n = int((df["Wick type"] == "Studied 20-25%").sum()) if len(df) else 0
    at_last = max(times) if times else at
    hh = dt.time(*map(int, at.split(":")))
    late, early = hh > dt.time(10, 17, 0), hh < dt.time(10, 15, 0)
    lag = None
    if os.path.exists("wait_done.txt"):
        try:
            w = dt.datetime.fromisoformat(open("wait_done.txt").read().strip())
            lag = round((dt.datetime.combine(w.date(), hh) - w).total_seconds())
        except Exception:
            pass
    s = dict(date=str(day), at=at, at_last=at_last, nifty="Green" if ndir > 0 else "Red", nifty_chg=round(nchg, 2),
             vix=None if vix is None else round(vix, 2), vix_ok=bool(vix_ok), strong=len(strong),
             strong_symbols=list(strong.Symbol) if len(strong) else [], all=len(df), nifty_dir=len(strong) + len(ndf),
             against=against, low_liq=low, studied=studied_n,
             scanned=scanned, universe=len(U["symbols"]), missing=len(missing), kite_files=len(used),
             prev_day=U["prev_day"], late=late, early=early, dry=dry, fetch_lag_s=lag, seconds=round(time.time() - t0, 1))
    head = (f"{day} | Kite data {at}" + (f" to {at_last}" if at_last != at else "") + f" | Nifty first hour {s['nifty']} ({nchg:+.2f}%) | India VIX "
            f"{'n/a' if vix is None else f'{vix:.2f}'} ({'OK' if vix_ok else 'above 15 or unavailable'}) | scanned {scanned} stocks")
    warn = []
    if dry:
        warn.append(f"DRY RUN (test): data {at} ka hai, first-hour candle abhi poora nahi bana. Is list pe trade mat lena.")
    elif late:
        warn.append(f"Run late shuru hua, data {at} ka hai, exact 10:15 candle nahi.")
    elif early:
        warn.append(f"Data {at} ka hai (10:15 se thoda pehle), candle ke aakhri kuch second shamil nahi.")
    if not vix_ok:
        warn.append(f"India VIX {'n/a' if vix is None else f'{vix:.2f}'} (15 se upar ya data nahi): aaj koi Strong nahi. "
                    "Aapki 2 saal ki study me VIX 15 se upar wale din is setup ka average result negative tha.")
    if scanned < 1500:
        warn.append(f"PARTIAL SCAN: sirf {scanned} stocks ka data aaya.")
    json.dump(s, open("ohol_kite_summary.json", "w"), indent=1)
    xl = os.path.abspath(f"OHOL_Kite_{day}{'_DRYRUN' if dry else ''}.xlsx")
    write_excel(df, strong, head, warn, xl)
    write_html(strong, ndf, s, head, warn, "ohol_kite.html")
    lines = [head] + warn + [f"Setups: {len(df)} | Nifty direction: {s['nifty_dir']} | Strong: {len(strong)} | "
                             f"Low volume: {low} | Wick 20-25% (studied): {studied_n}"]
    lines.append("STRONG:" if len(strong) else "STRONG: aaj koi nahi")
    for _, r in strong.iterrows():
        lines.append(f"  {r.Symbol} | {r.Side} | close {r['Close 10:15']} | SL {r['SL (candle)']} | risk {r['Risk %']}% | "
                     f"1st hr turnover Rs {r[TURN_COL]} Cr ({r.Liquidity}) | VWAP {r['VWAP side']}")
    lines.append(f"NIFTY DIRECTION, baaki setups ({len(ndf)}, zyada volume upar):")
    for _, r in ndf.head(25).iterrows():
        lines.append(f"  {r.Symbol} | {r.Side} | {r['Checks passed']}/4 checks | {r['Wick type']} | Rs {r[TURN_COL]} Cr ({r.Liquidity}) | "
                     f"SL {r['SL (candle)']}")
    if len(ndf) > 25:
        lines.append(f"  ... aur {len(ndf) - 25} (Excel me)")
    lines.append(f"Nifty ke against: {against} setups (Excel me).")
    open("ohol_kite.txt", "w").write("\n".join(lines))
    subj = (("[DRY RUN] " if dry else "") + f"OH/OL Scan {day} - Strong: {len(strong)}"
            + (": " + ", ".join(s["strong_symbols"][:5]) if len(strong) else "")
            + f" | Setups {len(df)} (Nifty dir {s['nifty_dir']}) | VIX {'n/a' if vix is None else f'{vix:.1f}'} | data {at}"
            + (" | LATE" if (late and not dry) else "") + (" | PARTIAL SCAN" if scanned < 1500 else ""))
    print("\n".join(lines[:3 + len(warn)]))
    print(f"SCAN_OK kite files {len(used)} | universe {len(U['symbols'])} | missing {len(missing)} | setups {len(df)} | "
          f"Nifty direction {s['nifty_dir']} | low volume {low} | data {at} to {at_last} | fetch lag {lag if lag is not None else 'n/a'}s | took {s['seconds']}s")
    print("SUBJECT: " + subj)
    print("ATTACH: sha256:" + hashlib.sha256(open(xl, "rb").read()).hexdigest() + ":" + xl)
    print("FILENAME: " + os.path.basename(xl))


def write_excel(df, strong, head, warn, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter as CL
    F = "Arial"; H = Font(name=F, bold=True, color="FFFFFF"); HF = PatternFill("solid", fgColor="1D3A4F")
    G = PatternFill("solid", fgColor="E2F5E7"); RD = PatternFill("solid", fgColor="FBE2DF"); Y = PatternFill("solid", fgColor="FFF2A8")
    wb = Workbook(); ws1 = wb.active; ws1.title = "Strong setups"; ws2 = wb.create_sheet("All setups"); ws3 = wb.create_sheet("Rules")
    for ws, d, title in [(ws1, strong, "STRONG: wick 20-25% + all 4 checks pass"),
                         (ws2, df, "ALL Open = High / Low setups (wick 15-30%), Nifty direction and liquid first, with each check")]:
        ws["A1"] = title; ws["A1"].font = Font(name=F, bold=True, size=12)
        ws["A2"] = head; ws["A2"].font = Font(name=F, size=10)
        if warn:
            ws["A3"] = " ".join(warn); ws["A3"].font = Font(name=F, size=10, bold=True, color="C00000")
        if not len(d):
            ws["A5"] = "No stock today."; ws["A5"].font = Font(name=F); continue
        cols = list(d.columns)
        for j, c in enumerate(cols):
            cell = ws.cell(5, 1 + j, c); cell.font = H; cell.fill = HF; cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
        ws.row_dimensions[5].height = 32
        for i, row in enumerate(d.itertuples(index=False)):
            for j, v in enumerate(row):
                cell = ws.cell(6 + i, 1 + j, None if (isinstance(v, float) and np.isnan(v)) else v); cell.font = Font(name=F, size=10)
                col = cols[j]
                if col == "Setup":
                    cell.fill = G if v == "Open = Low" else RD
                if v == TICK:
                    cell.fill = G; cell.alignment = Alignment(horizontal="center")
                if v == CROSS:
                    cell.fill = RD; cell.alignment = Alignment(horizontal="center")
                if col in ("Liquidity", "VWAP side"):
                    cell.fill = G if v in ("OK", "Right") else RD
                if col == "Wick type" and v == "Studied 20-25%":
                    cell.fill = G
                if col == "Strong" and v == "Yes":
                    cell.fill = Y; cell.font = Font(name=F, size=10, bold=True)
        widths = {"Company": 30, "Group": 16, "Open vs CPR": 12, "Setup": 12, "Wick type": 15, TURN_COL: 13,
                  "Avg day turnover 20d (Rs Cr)": 13}
        for j, c in enumerate(cols):
            ws.column_dimensions[CL(j + 1)].width = widths.get(c, 10)
        ws.freeze_panes = "C6"; ws.auto_filter.ref = f"A5:{CL(len(cols))}{5 + len(d)}"
    rules = [("Candle (all setups)", "First 1-hour candle 09:15-10:15. Open = Low (buy): open within 0.1% of the low, green. Open = High (sell): open within 0.1% of the high, red. Body 65-85% of the range; wick on the other side 15-30%."),
             ("Wick type", "Studied 20-25% = the exact range of your 2-year study. Wide 15-30% = shown so no near setup is missed; the study's success numbers apply only to the studied range."),
             ("Check 1: Nifty same direction", "Nifty 50's first 1-hour candle is green for buys, red for sells."),
             ("Check 2: VIX <= 15", "India VIX closed at 15 or below on the previous trading day (market-wide check)."),
             ("Check 3: Gap <= 0.3%", "Buy: the stock did not open more than 0.3% above yesterday's close. Sell: it did not open more than 0.3% below it."),
             ("Check 4: Prev close OK", "Prev close position = where yesterday closed inside its high-low range (0 = at the low, 1 = at the high). Buy needs 0.4 or more; sell needs 0.6 or less."),
             ("Strong", "Studied wick (20-25%) and all four checks pass."),
             ("Liquidity", f"1st hr turnover = Kite volume x VWAP at 10:15, in Rs crore. OK = Rs {LIQ_MIN_CR:g} crore or more; Low = below that, so fast entry and exit are harder. In the 2-year study volume did not change the success rate; use it for execution, not as a signal."),
             ("VWAP side", "Right = a buy trading above VWAP (or a sell below VWAP) at 10:15. Information only, not a filter."),
             ("Sorting", "Strong first, then setups in Nifty's direction, liquid before low volume, more checks first, studied wick first, then higher turnover."),
             ("SL", "Candle low for buys, candle high for sells. Risk % = distance from the 10:15 close to the SL."),
             ("Groups", "Nifty 500, then the next listed NSE stocks (EQ series, ETFs excluded) by 20-day average turnover from NSE bhavcopy: Rank 501-1000, Rank 1001-1500 and Rank 1501-2000. The last group is the least liquid."),
             ("Data", "Zerodha Kite (NSE official prices). Day open/high/low, last price, volume and VWAP are read once, starting at 10:15, so they form the first 1-hour candle. The four Kite calls take about 2 minutes; 'Kite time' shows each stock's own timestamp. Yesterday's high/low/close come from the NSE bhavcopy."),
             ("Note", "Mechanical screen of your own rules for study, not investment advice.")]
    ws3["A1"] = "Rules"; ws3["A1"].font = Font(name=F, bold=True, size=12)
    for i, (k, v) in enumerate(rules):
        ws3.cell(3 + i, 1, k).font = Font(name=F, bold=True); ws3.cell(3 + i, 2, v).font = Font(name=F)
    ws3.column_dimensions["A"].width = 30; ws3.column_dimensions["B"].width = 150
    wb.save(path)


def write_html(strong, ndf, s, head, warn, path):
    from html import escape
    td = "border:1px solid #ccc;padding:4px 8px"
    cols = ["Symbol", "Side", "Close 10:15", "SL (candle)", "Risk %", "Checks passed", "Wick type", TURN_COL, "Liquidity", "VWAP side"]

    def table(d):
        h = "".join(f"<th style=\"{td};background:#f2f2f2\">{escape(c)}</th>" for c in cols)
        b = ""
        for _, r in d.iterrows():
            grey = r["Liquidity"] == "Low"
            cells = ""
            for c in cols:
                style = td + (";color:#999" if grey else "")
                if c == "Liquidity" and not grey:
                    style += ";background:#E2F5E7"
                if c == "Wick type" and r[c] == "Studied 20-25%":
                    style += ";font-weight:bold"
                cells += f"<td style=\"{style}\">{escape(str(r[c]))}</td>"
            b += f"<tr>{cells}</tr>\n"
        return f"<table style=\"border-collapse:collapse;font-family:Arial;font-size:13px\"><tr>{h}</tr>\n{b}</table>"
    out = f"<p style=\"font-family:Arial\"><b>{escape(head)}</b></p>"
    for w in warn:
        out += f"<p style=\"font-family:Arial;color:#c00000\"><b>{escape(w)}</b></p>"
    out += (f"<p style=\"font-family:Arial\">Setups: {s['all']} | Nifty ki direction me: {s['nifty_dir']} | Strong: {s['strong']} | "
            f"Low volume: {s['low_liq']} | Wick 20-25% (studied): {s['studied']}</p>")
    out += "<h3 style=\"font-family:Arial\">Strong (wick 20-25% + all 4 checks)</h3>"
    out += table(strong) if len(strong) else "<p style=\"font-family:Arial\">Aaj koi Strong stock nahi.</p>"
    out += "<h3 style=\"font-family:Arial\">Nifty ki direction me baaki setups (liquid aur zyada checks wale upar)</h3>"
    out += table(ndf) if len(ndf) else "<p style=\"font-family:Arial\">Koi nahi.</p>"
    out += (f"<p style=\"font-family:Arial;color:#666\">Nifty ke against {s['against']} setups aur poori list attached Excel me (3 tabs). "
            f"Low (grey) = pehle ghante ka turnover Rs {LIQ_MIN_CR:g} crore se kam, isliye fast entry/exit mushkil. "
            "Wide 15-30% = wick aapki study ki range (20-25%) se bahar, sirf dikhane ke liye. "
            "Mechanical screen of your own rules, not investment advice.</p>")
    open(path, "w").write(out)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["prep"]:
        prep()
    elif a[:1] == ["wait"] and len(a) > 1:
        wait(a[1])
    elif a[:1] == ["scan"]:
        scan(a[1:])
    else:
        print(__doc__); sys.exit(1)
