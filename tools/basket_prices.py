#!/usr/bin/env python3
"""Build or refresh the price data used by the Basket tab. Source: NSE end-of-day files (official closes).
Needs only the `requests` package.

Usage:
    python3 tools/basket_prices.py basket            # daily refresh: adds every trading day after the stored one
    python3 tools/basket_prices.py basket --full     # rebuild 3 years of history from scratch (about 1,600 files)

Writes, inside the given folder:
    meta.json    {"v", "asOf", "start", "updated", "dates": [...], "nifty": [...]}  one Nifty 50 close per trading day
    stocks.json  [[symbol, name, last close, former symbols?], ...]  NSE stocks and ETFs (EQ/BE series) traded in
                 the last 30 days, most traded first
    px/<SYMBOL>.json  {"f": index of the first date with data, "c": [closes from that date to asOf],
                       "l": index of the last real trade, only when it is older than asOf}
    state.json   for this script only: ISIN and average daily turnover per symbol

Older closes are adjusted for bonuses, splits, consolidations and demergers, read from NSE's corporate-action
notices (bc*.csv in the daily PR zip): bonus a:b scales older prices by b/(a+b), a face-value split from Rs X to
Rs Y by Y/X, a demerger by the ex-date's opening price over the previous close. Dividends are not adjusted, so
returns are price returns, the same basis as the Nifty 50 index. A symbol change is followed through its ISIN. File names replace "&" with "_" (M&M -> M_M.json).
On success the script prints a line starting BASKET_OK. On a data problem it prints BASKET_ERROR, exits with code 4
and leaves the existing files untouched.
"""
import argparse, csv, datetime as dt, io, json, math, os, re, sys, threading, time, zipfile
import concurrent.futures as cf

import requests

ARCH = "https://nsearchives.nseindia.com"
UDIFF = ARCH + "/content/cm/BhavCopy_NSE_CM_0_0_0_{ymd}_F_0000.csv.zip"            # from Jan 2024
OLDBHAV = ARCH + "/content/historical/EQUITIES/{y}/{mon}/cm{dd}{mon}{y}bhav.csv.zip"  # until mid 2024
INDEX = ARCH + "/content/indices/ind_close_all_{dmy}.csv"
PRZIP = ARCH + "/archives/equities/bhavcopy/pr/PR{dmy2}.zip"                       # holds bc*.csv: bonus/split notices
EQLIST = ARCH + "/content/equities/EQUITY_L.csv"
SERIES = {"EQ", "BE"}
YEARS = 3
ACTIVE_DAYS = 30   # a stock must have traded this recently to show up in the stock search
WORKERS = 6
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
_tl = threading.local()


def sess():
    s = getattr(_tl, "s", None)
    if s is None:
        s = _tl.s = requests.Session()
        s.headers.update({"User-Agent": UA, "Accept": "*/*"})
    return s


def get(url, cache=None):
    """Body of url (bytes), None on 404. Retries other failures."""
    if cache:
        p = os.path.join(cache, url.rsplit("/", 1)[1])
        if os.path.exists(p):
            b = open(p, "rb").read()
            return b or None
    for attempt in range(5):
        try:
            r = sess().get(url, timeout=40)
            if r.status_code == 404:
                if cache:
                    open(p, "wb").close()
                return None
            if r.status_code == 200 and r.content:
                if cache:
                    open(p, "wb").write(r.content)
                return r.content
        except requests.RequestException:
            pass
        time.sleep(2 * (attempt + 1))
    raise RuntimeError("download failed: " + url)


def clean(row):
    """csv.DictReader row with trimmed keys and values (extra unnamed columns dropped)."""
    return {k.strip(): (v or "").strip() for k, v in row.items() if isinstance(k, str) and not isinstance(v, list)}


def fnum(x):
    try:
        return float(str(x).strip() or 0)
    except ValueError:
        return 0.0


def parse_bhav(raw):
    """{symbol: (close, prev close, isin, turnover, nse name, open)} for EQ/BE rows of one day."""
    z = zipfile.ZipFile(io.BytesIO(raw))
    text = z.read(z.namelist()[0]).decode("utf-8", "replace")
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        row = clean(row)
        if "TckrSymb" in row:  # UDiFF format
            sym, ser, c, pc, isin, tv, nm, op = (row["TckrSymb"], row["SctySrs"], row["ClsPric"], row["PrvsClsgPric"], row["ISIN"],
                                                 row["TtlTrfVal"], row["FinInstrmNm"], row["OpnPric"])
        else:  # old bhavcopy format
            sym, ser, c, pc, isin, tv, nm, op = (row.get("SYMBOL"), row.get("SERIES"), row.get("CLOSE"), row.get("PREVCLOSE"), row.get("ISIN"),
                                                 row.get("TOTTRDVAL"), "", row.get("OPEN"))
        if ser in SERIES and sym and fnum(c) > 0 and not RIGHTS_ENT.search(sym):
            out[sym] = (fnum(c), fnum(pc), isin or "", fnum(tv), nm or "", fnum(op))
    return out


def parse_date(s):
    s = (s or "").strip()
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%d-%m-%Y", "%d-%b-%y"):
        try:
            return dt.datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    return None


ACT = re.compile(r"BONUS|SPLIT|SPLT|SUB-? ?DIVISION|CONSOLID|DEMERGER")
SPLIT_WORDS = re.compile(r"SPLIT|SPLT|SUB-? ?DIVISION|CONSOLID")
RIGHTS_ENT = re.compile(r"-RE\d*$")  # rights entitlements trade for a few days under SYMBOL-RE; not stocks
NICE = [1 / 100, 1 / 50, 1 / 25, 1 / 20, 1 / 10, 1 / 5, 1 / 4, 1 / 3, 1 / 2, 2, 3, 4, 5, 10, 20, 25, 50, 100]


def parse_actions(raw):
    """[(symbol, ex date, purpose)] for bonus / split / consolidation / demerger notices in a PR zip."""
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        return []
    out = []
    for n in z.namelist():
        if not n.lower().startswith("bc"):
            continue
        for row in csv.DictReader(io.StringIO(z.read(n).decode("utf-8", "replace"))):
            row = clean(row)
            purpose = " ".join(row.get("PURPOSE", "").upper().split())
            ex = parse_date(row.get("EX_DT")) or parse_date(row.get("RECORD_DT"))
            if ex and row.get("SYMBOL") and ACT.search(purpose):
                out.append((row["SYMBOL"], ex, purpose))
    return out


def parts_of(purpose):
    """What one notice does to older prices: {"bonus": f, "split": f, "demerger": True}. Bonus a:b -> b/(a+b),
    split or consolidation from Rs X to Rs Y -> Y/X."""
    out, fb = {}, 1.0
    if re.search(r"NCRPS|PREF", purpose):  # bonus preference shares: the equity share count does not change
        return out
    for x, y in re.findall(r"BONUS[A-Z ]*?(\d+)\s*:\s*(\d+)", purpose):
        x, y = int(x), int(y)
        if x > 0 and y > 0:
            fb *= y / (x + y)
    if fb != 1.0:
        out["bonus"] = fb
    m = re.search(r"(?:FROM|FRM)\s*R[SE]\.?\s*([\d.]+).*?TO\s*R[SE]\.?\s*([\d.]+)", purpose)
    if m and SPLIT_WORDS.search(purpose):
        x, y = float(m.group(1).rstrip(".") or 0), float(m.group(2).rstrip(".") or 0)
        if x > 0 and y > 0 and x != y:
            out["split"] = y / x
    if "DEMERGER" in purpose:
        out["demerger"] = True
    return out


def parse_nifty(raw):
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8", "replace"))):
        row = clean(row)
        if row.get("Index Name", "").upper() == "NIFTY 50" and fnum(row.get("Closing Index Value")) > 0:
            return fnum(row["Closing Index Value"])
    return None


def fetch_day(d, cache=None):
    """(date, nifty close, rows, actions) for one day; nifty is None when NSE was closed."""
    ix = get(INDEX.format(dmy=d.strftime("%d%m%Y")), cache)
    nifty = parse_nifty(ix) if ix else None
    if nifty is None:
        return d.isoformat(), None, None, None
    raw = get(UDIFF.format(ymd=d.strftime("%Y%m%d")), cache) if d >= dt.date(2024, 1, 1) else None
    if raw is None:
        mon = d.strftime("%b").upper()
        raw = get(OLDBHAV.format(y=d.year, mon=mon, dd=d.strftime("%d")), cache)
    if raw is None:
        return d.isoformat(), None, None, None
    pr = get(PRZIP.format(dmy2=d.strftime("%d%m%y")), cache)
    return d.isoformat(), round(nifty, 2), parse_bhav(raw), parse_actions(pr) if pr else []


def fetch_days(days, cache=None):
    out, t0 = {}, time.time()
    with cf.ThreadPoolExecutor(WORKERS) as ex:
        for k, (d, n, rows, acts) in enumerate(ex.map(lambda x: fetch_day(x, cache), days), 1):
            if n is not None and rows:
                out[d] = (n, rows, acts)
            if k % 100 == 0:
                print("NOTE: %d/%d days fetched (%ds)" % (k, len(days), time.time() - t0))
                sys.stdout.flush()
    return out


def nice_name(nse_name):
    n = " ".join(nse_name.split())
    return n[:-8] + " Ltd" if n.lower().endswith(" limited") else n


def company_names():
    try:
        r = sess().get(EQLIST, timeout=30)
        r.raise_for_status()
        out = {}
        for row in csv.DictReader(io.StringIO(r.text)):
            row = clean(row)
            if row.get("SYMBOL"):
                out[row["SYMBOL"]] = nice_name(row.get("NAME OF COMPANY", ""))
        return out
    except Exception as e:  # noqa: BLE001
        print("NOTE: company list not reachable (%s); using names from the price files" % e)
        return {}


def weekdays(a, b):
    """Every calendar day: NSE also trades on some weekends (Muhurat, Budget day, special sessions)."""
    d, out = a, []
    while d <= b:
        out.append(d)
        d += dt.timedelta(days=1)
    return out


def load_px(pxdir, s, dates):
    """Stored closes of one symbol as [[date, close], ...] (real trading days only), or None."""
    p = os.path.join(pxdir, s.replace("&", "_") + ".json")
    if not os.path.exists(p):
        return None
    j = json.load(open(p))
    last = j.get("l", j["f"] + len(j["c"]) - 1)
    return [[dates[j["f"] + k], v] for k, v in enumerate(j["c"]) if j["f"] + k <= last and j["f"] + k < len(dates)]


def r2(v):
    return round(v, 2) if v >= 1 else round(v, 4)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--full", action="store_true", help="rebuild all history")
    ap.add_argument("--years", type=int, default=YEARS)
    ap.add_argument("--cache", help="keep downloaded NSE files in this folder")
    ap.add_argument("--until", help="stop at this date (YYYY-MM-DD), for testing")
    a = ap.parse_args()
    folder, pxdir = a.folder, os.path.join(a.folder, "px")
    if a.cache:
        os.makedirs(a.cache, exist_ok=True)
    now = dt.datetime.now(IST)
    today = dt.date.fromisoformat(a.until) if a.until else now.date()
    mp, sp = os.path.join(folder, "meta.json"), os.path.join(folder, "state.json")

    # ---- stored data: closes per symbol (real trading days only), NSE ISIN and turnover
    dates, nifty, ser, state, names = [], {}, {}, {}, {}
    full = a.full or not os.path.exists(mp)
    if not full:
        meta = json.load(open(mp))
        dates, nifty = list(meta["dates"]), dict(zip(meta["dates"], meta["nifty"]))
        state = json.load(open(sp)) if os.path.exists(sp) else {}
        for row in json.load(open(os.path.join(folder, "stocks.json"))):
            s = row[0]
            names[s] = row[1]
            h = load_px(pxdir, s, dates)
            if h:
                ser[s] = h
        first = dt.date.fromisoformat(dates[-1]) + dt.timedelta(days=1)
    else:
        first = today - dt.timedelta(days=int(365.25 * a.years) + 3)

    try:
        got = fetch_days(weekdays(first, today), a.cache)
    except Exception as e:  # noqa: BLE001
        print("BASKET_ERROR NSE files could not be downloaded: %s" % e)
        sys.exit(4)
    if full and len(got) < 200 * a.years:
        print("BASKET_ERROR only %d trading days found on NSE for %d years" % (len(got), a.years))
        sys.exit(4)
    if not got:
        print("BASKET_OK no new trading day after %s (market closed or files not out yet)" % (dates[-1] if dates else "-"))
        return

    # ---- pass 1: add the new days in order (raw NSE closes), following symbol changes through the ISIN
    isin_sym = {v["i"]: s for s, v in state.items() if isinstance(v, dict) and v.get("i")}
    renamed, alias, first_new = [], {}, {}
    for d in sorted(got):
        n, rows, _ = got[d]
        dates.append(d)
        nifty[d] = n
        for s, (c, pc, isin, tv, nm, op) in rows.items():
            if s not in ser:
                old = isin_sym.get(isin)
                if old and old != s and old in ser and old not in rows:
                    ser[s] = ser.pop(old)
                    state[s] = state.pop(old, {})
                    state[s]["o"] = [x for x in state[s].get("o", []) if x != s] + [old]
                    if old in first_new:
                        first_new[s] = first_new.pop(old)
                    alias[old] = s
                    renamed.append("%s->%s" % (old, s))
                elif not full:  # a stock that is back after a long pause keeps its stored history
                    h = load_px(pxdir, s, dates[:-1])
                    if h:
                        ser[s] = h
            hist = ser.setdefault(s, [])
            first_new.setdefault(s, len(hist))
            hist.append([d, c, pc, op])
            st = state.setdefault(s, {})
            st["i"] = isin
            st["t"] = tv if "t" not in st else st["t"] * 0.9 + tv * 0.1
            if nm and s not in names:
                names[s] = nm
            if isin:
                isin_sym[isin] = s
    if renamed:
        print("NOTE: symbol changes followed: " + ", ".join(renamed))

    # ---- pass 2: corporate actions. A notice is placed on the trading day, near its ex-date, whose price
    # change it explains; older closes are then scaled by its factor.
    def cur(sym):
        while sym in alias:
            sym = alias[sym]
        return sym
    done = set(state.pop("_done", []))
    notes = {}
    for sym, ex, purpose in state.pop("_pending", []) + [x for d in got for x in got[d][2]]:
        key = (cur(sym), ex)
        if "%s|%s" % key in done:
            continue
        part = notes.setdefault(key, [{}, []])
        for k, v in parts_of(purpose).items():
            part[0].setdefault(k, v)
        if purpose not in part[1]:
            part[1].append(purpose)
    last_new = max(got)
    adj, log, skipped, pending = {}, [], [], []
    for (sym, ex), (part, texts) in sorted(notes.items()):
        hist, k0 = ser.get(sym), first_new.get(sym)
        lo = (dt.date.fromisoformat(ex) - dt.timedelta(days=7)).isoformat()
        hi = (dt.date.fromisoformat(ex) + dt.timedelta(days=10)).isoformat()
        cands = [k for k in range(max(k0 or 0, 1), len(hist))] if hist and k0 is not None else []
        cands = [k for k in cands if lo <= hist[k][0] <= hi and hist[k - 1][1] > 0]
        best = None
        if "bonus" in part or "split" in part:
            f = part.get("bonus", 1.0) * part.get("split", 1.0)
            for k in cands:
                r = hist[k][1] / hist[k - 1][1] / adj.get(sym, {}).get(k, 1.0)  # what earlier notices leave unexplained
                miss = abs(math.log(r / f))
                # the notice must explain the day's move clearly better than "nothing happened"
                if miss + 0.02 < abs(math.log(r)) and 0.7 < r / f < 1.4 and (best is None or miss < best[1]):
                    best = (k, miss, f)
        elif part.get("demerger"):
            for k in cands:
                if hist[k][0] >= ex and len(hist[k]) > 3 and hist[k][2] > 0 and hist[k][3] > 0:
                    f = hist[k][3] / hist[k][2]  # opening price found in the special pre-open session / previous close
                    if 0.01 < f < 0.995:
                        best = (k, 0, f)
                    break
        else:
            continue
        if best:
            k, _, f = best
            adj.setdefault(sym, {})
            adj[sym][k] = adj[sym].get(k, 1.0) * f
            done.add("%s|%s" % (sym, ex))
            log.append("%s %s x%.4f %s" % (hist[k][0], sym, f, " / ".join(texts)))
        elif hi >= last_new:
            pending.append([sym, ex, texts[0]])  # its ex-date may still come
        elif cands:
            skipped.append("%s %s %s" % (ex, sym, texts[0]))
    # where no notice applied: NSE's own adjusted previous close (a relisting or a scheme of arrangement), else a
    # one-day move that circuit limits make impossible and that is almost exactly a split ratio (1/10, 1/5, 2x ...)
    for sym, k0 in first_new.items():
        hist = ser[sym]
        for k in range(max(k0, 1), len(hist)):
            pc, prev = hist[k][2], hist[k - 1][1]
            if k in adj.get(sym, {}) or prev <= 0:
                continue
            if pc > 0 and abs(pc / prev - 1) > 0.0005:
                adj.setdefault(sym, {})[k] = pc / prev
                log.append("%s %s x%.4f adjusted previous close" % (hist[k][0], sym, pc / prev))
                continue
            r = hist[k][1] / prev
            if r < 0.55 or r > 1.8:
                f = min(NICE, key=lambda x: abs(math.log(r / x)))
                if abs(math.log(r / f)) < math.log(1.12):
                    adj.setdefault(sym, {})[k] = f
                    log.append("%s %s x%.4f split without a notice (day ratio %.3f)" % (hist[k][0], sym, f, r))
    for sym, at in adj.items():  # scale everything before each adjustment day
        hist, cum = ser[sym], 1.0
        for i in range(len(hist) - 1, -1, -1):
            if cum != 1.0:
                hist[i][1] = r2(hist[i][1] * cum)
            cum *= at.get(i, 1.0)
    print("NOTE: %d price adjustments for bonus, split, demerger: %s" % (len(log), "; ".join(log[-12:])))
    if skipped:
        print("NOTE: %d notices did not match any price move: %s" % (len(skipped), "; ".join(skipped[:30])))
    if os.environ.get("BASKET_ADJ_LOG"):
        open(os.environ["BASKET_ADJ_LOG"], "w").write("\n".join(log + ["SKIPPED " + x for x in skipped]))
    keep_done = (dt.date.fromisoformat(last_new) - dt.timedelta(days=40)).isoformat()

    # ---- checks before writing anything
    asof = dates[-1]
    fresh = sum(1 for s in ser if ser[s] and ser[s][-1][0] == asof)
    if fresh < 1500:
        print("BASKET_ERROR only %d stocks have a close on %s" % (fresh, asof))
        sys.exit(4)
    listed = company_names()
    cut = (dt.date.fromisoformat(asof) - dt.timedelta(days=ACTIVE_DAYS)).isoformat()
    idx = {d: i for i, d in enumerate(dates)}

    os.makedirs(pxdir, exist_ok=True)
    rows = []
    for s, hist in ser.items():
        if not hist:
            continue
        by = {h[0]: h[1] for h in hist}
        f = idx[hist[0][0]]
        c, last, lastreal = [], None, f
        for i in range(f, len(dates)):
            v = by.get(dates[i])
            if v is None:
                v = last  # no trade that day: carry the previous close
            else:
                lastreal = i
            c.append(v)
            last = v
        j = {"f": f, "c": c}
        if lastreal < len(dates) - 1:
            j["l"] = lastreal
        with open(os.path.join(pxdir, s.replace("&", "_") + ".json"), "w") as fh:
            json.dump(j, fh, separators=(",", ":"))
        if hist[-1][0] >= cut:
            row = [s, listed.get(s) or nice_name(names.get(s) or s), c[-1]]
            if state.get(s, {}).get("o"):
                row.append(" ".join(state[s]["o"][-3:]))  # former symbols, for the search
            rows.append(row)
    rows.sort(key=lambda r: (-state.get(r[0], {}).get("t", 0), r[0]))  # most traded first
    keep = {r[0] for r in rows}
    with open(os.path.join(folder, "stocks.json"), "w") as fh:
        json.dump(rows, fh, separators=(",", ":"), ensure_ascii=False)
    with open(sp, "w") as fh:
        st = {s: dict({"i": v.get("i", ""), "t": round(v.get("t", 0))}, **({"o": v["o"][-3:]} if v.get("o") else {})) for s, v in state.items() if s in keep}
        st["_pending"] = pending  # notices whose ex-date is still ahead
        st["_done"] = sorted(x for x in done if x.split("|")[1] >= keep_done)
        json.dump(st, fh, separators=(",", ":"))
    with open(mp, "w") as fh:
        json.dump({"v": 1, "asOf": asof, "start": dates[0], "updated": now.strftime("%Y-%m-%d %H:%M IST"),
                   "dates": dates, "nifty": [nifty[d] for d in dates]}, fh, separators=(",", ":"))
    print("BASKET_OK asOf=%s new_days=%d stocks=%d traded_today=%d nifty=%s dates=%d" % (asof, len(got), len(rows), fresh, nifty[asof], len(dates)))


if __name__ == "__main__":
    main()
