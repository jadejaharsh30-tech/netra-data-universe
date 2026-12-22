"""External Sector (RBI) agent.

Reads the tables RBI prints inside its press releases (no attached files needed):
  * Weekly Statistical Supplement extract (every Friday): FX reserves, US$
  * Quarterly BoP release (BPM6 tables, credit/debit/net): current account, goods (incl. oil), services, income, FDI, FPI, NRI, ECB, reserves
  * Monthly BoP release (where RBI publishes one): the same items month by month
  * Monthly services trade release: services exports and imports
  * Quarterly external debt release: total and short-term debt, ratios
  * Quarterly International Investment Position (IIP): net IIP
Plus UN Comtrade (public preview API, one period per call): India's HS 84+85 imports (monthly) and machinery & electronics
exports of India and peers (annual), with World Bank GDP.

History is backfilled over the first few runs (time budget), newest releases first.
"""
import json
import re
import sys
import time

import numpy as np
import pandas as pd

from .common import DATA, run_agent, session, write_series, set_status, load_table, save_table
from .rates import rows, num, MONTHS, LIST

AGENT = "bop"
FLOOR = (2008, 1)
BUDGET_S = 24 * 60
KINDS = {"wss": r"weekly statistical supplement", "bopq": r"balance of payments during the", "bopm": r"balance of payments for the month",
         "svc": r"trade in services", "debt": r"external debt as at", "iip": r"international investment position",
         "var": r"sources of variation in"}
T0 = time.time()
MON3 = {m[:3]: i for m, i in MONTHS.items()}


def budget_left():
    return BUDGET_S - (time.time() - T0)


def text_of(page):
    t = re.sub(r"<[^>]+>", " ", page)
    return re.sub(r"\s+", " ", t)


def to_month(tok):
    return MON3.get(tok.strip().lower()[:3])


def vals_of(cells):
    return [num(c) for c in cells]


def label_quarter(lab):
    """'July-September 2026' / 'Jul - Sep 2013' / 'April-June 2019 (P)' -> Period('2026Q3'); half-years and others -> None."""
    m = re.search(r"([A-Za-z]{3})[a-z]*\.?\s*[-–]\s*([A-Za-z]{3})[a-z]*\.?,?\s*(\d{4})", lab)
    if not m:
        return None
    a, b, y = to_month(m.group(1)), to_month(m.group(2)), int(m.group(3))
    if not a or not b or (b - a) % 12 != 2:
        return None
    return pd.Period(f"{y}-{b:02d}", "M").asfreq("Q")


def label_month(lab):
    """'October 2026 P' / 'April-2019' / 'July 2013' -> Period; ranges like 'April-October 2026' -> None."""
    names = re.findall(r"[A-Za-z]{3,}", lab)
    if sum(1 for n_ in names if to_month(n_) and n_.lower()[:3] in MON3 and len(n_) >= 3 and n_.lower() in
           [m for m in MONTHS] + [m[:3] for m in MONTHS] + ["sept"]) != 1:
        return None
    m = re.match(r"\s*([A-Za-z]+)[\s\-–]*(\d{4})", lab)
    if m and to_month(m.group(1)):
        return pd.Period(f"{m.group(2)}-{to_month(m.group(1)):02d}", "M")
    return None


def title_date(title):
    m = re.search(r"([A-Za-z]+)\.?\s+(\d{1,2}),?\s*(\d{4})", title)
    if m and to_month(m.group(1)):
        return pd.Timestamp(int(m.group(3)), to_month(m.group(1)), int(m.group(2)))
    return None


# ---------------- parsers ----------------
def parse_wss(page, title):
    R = rows(page)
    out = None
    for i, r in enumerate(R):
        j = " | ".join(r)
        if re.match(r"item \| as on", j, re.I):
            d = title_date(j)
            for r2 in R[i + 1:i + 8]:
                lab = r2[0].lower()
                v = [x for x in vals_of(r2[1:]) if not np.isnan(x)]
                if re.match(r"^(1 )?total reserves", lab) and len(v) >= 2:
                    out = {"date": d.strftime("%Y-%m-%d") if d is not None else None, "reserves_usd_mn": v[1]}
                    if len(v) >= 8:
                        out["fy_change_usd_mn"], out["yoy_change_usd_mn"] = v[5], v[7]
                elif out and re.match(r"^(1\.1 |\(a\) )?foreign currency assets", lab) and len(v) >= 2:
                    out["fca_usd_mn"] = v[1]
                elif out and re.match(r"^(1\.2 |\(b\) )?gold", lab) and len(v) >= 2:
                    out["gold_usd_mn"] = v[1]
            break
    return [out] if out and out["date"] else []


BOPQ_ROWS = [("current_account", r"^a\.?\s*current account"), ("goods", r"^1\.\s*goods"), ("pol", r"^pol\b"), ("services", r"^2\.\s*services"),
             ("primary_income", r"^3\.\s*primary income"), ("secondary_income", r"^4\.\s*secondary income"),
             ("capital_financial", r"^b\.\s*capital account and financial"), ("fdi", r"^1\.\s*direct investment"),
             ("fpi", r"^2\.\s*portfolio investment"), ("other_investment", r"^3\.\s*other investments?"), ("nri", r"^nri deposits"),
             ("ecb", r"^ecbs? to india"), ("reserves", r"^4\.\s*reserve assets"), ("errors", r"^c\.\s*errors")]


def parse_bopq(page, title):
    R = rows(page)
    hdr = None
    for i, r in enumerate(R[:-1]):
        if R[i + 1][:3] == ["Credit", "Debit", "Net"]:
            hdr = [label_quarter(x) for x in r]
            start = i + 2
            break
    if hdr is None:
        return []
    ng = len(hdr)
    out = []
    for r in R[start:]:
        lab = r[0].strip().lower()
        key = next((k for k, p in BOPQ_ROWS if re.search(p, lab)), None)
        if not key:
            continue
        v = vals_of(r[1:])
        if len(v) != 3 * ng:
            continue
        for g, q in enumerate(hdr):
            if q is None:
                continue
            cr, db, nt = v[3 * g: 3 * g + 3]
            out.append({"quarter": str(q), "item": key + "_net", "value": nt})
            if key in ("goods", "services", "secondary_income", "pol", "primary_income"):
                out += [{"quarter": str(q), "item": key + "_x", "value": cr}, {"quarter": str(q), "item": key + "_m", "value": db}]
    # RBI's own CAD as % of GDP for the latest quarter (first mention in the text)
    t = text_of(page)
    m = re.search(r"current account (deficit|surplus)[^%]{0,60}?US\$\s*([\d.]+)\s*billion\s*\(([\d.]+) per cent of GDP", t, re.I)
    qs = [q for q in hdr if q is not None]
    if m and qs:
        sign = -1 if m.group(1).lower() == "deficit" else 1
        out.append({"quarter": str(max(qs)), "item": "ca_pct_gdp_rbi", "value": sign * float(m.group(3))})
    return out


BOPM_PARENTS = {"a.1": "goods", "a.2": "services", "a.3": "transfers", "a.4": "income", "b.1": "fdi", "b.2": "fpi", "b.3": "ecb",
                "b.4": "st_credit", "b.5": "banking", "b.6": "other_capital"}


def parse_bopm(page, title):
    R = rows(page)
    hdr = None
    for i, r in enumerate(R):
        if r[0].lower() == "item" and len(r) >= 3:
            hdr = [label_month(x) for x in r[1:]]
            start = i + 1
            break
    if hdr is None:
        return []
    out, parent = [], None
    for r in R[start:]:
        lab = r[0].strip().lower()
        v = vals_of(r[1:])
        if len(v) != len(hdr):
            continue
        m = re.match(r"^([ab]\.\d)\s", lab)
        key = None
        if lab.startswith("a. current account"):
            key = "current_account_net"
        elif m and m.group(1) in BOPM_PARENTS:
            parent = BOPM_PARENTS[m.group(1)]; key = parent + "_net"
        elif lab.startswith("b. capital account"):
            key = "capital_account_net"
        elif lab.startswith("c. overall balance"):
            key = "overall_balance"
        elif "nri deposits" in lab:
            key = "nri_net"
        elif lab.startswith(("a. ", "b. ")) and parent:
            sub = "x" if lab.startswith("a. ") else "m"
            key = f"{parent}_{sub}" if parent in ("goods", "services") else (f"{parent}_{'in' if sub == 'x' else 'out'}")
        if not key:
            continue
        for p, x in zip(hdr, v):
            if p is not None:
                out.append({"month": str(p), "item": key, "value": x})
    return out


def parse_svc(page, title):
    R = rows(page)
    out = []
    fy = None
    for r in R:
        if all(re.fullmatch(r"\d{4}-\d{2}", c) for c in r) and len(r) == 4:
            fy = [int(c[:4]) for c in r]           # new layout: X prev FY, X cur FY, M prev FY, M cur FY
            continue
        lab = r[0]
        cells = r[1:]
        if fy and len(cells) == 4:
            mo = re.match(r"([A-Za-z]+)", lab)
            mn = to_month(mo.group(1)) if mo else None
            if not mn or "-" in lab:
                continue
            for k, (fyy, c) in enumerate(zip(fy, cells)):
                y = fyy if mn >= 4 else fyy + 1
                out.append({"month": f"{y}-{mn:02d}", "item": "services_x" if k < 2 else "services_m", "value": num(c.split("(")[0])})
        elif len(cells) == 2:
            p = label_month(lab)
            if p is None:
                continue
            out += [{"month": str(p), "item": "services_x", "value": num(cells[0].split("(")[0])},
                    {"month": str(p), "item": "services_m", "value": num(cells[1].split("(")[0])}]
    return [o for o in out if not np.isnan(o["value"])]


def parse_debt(page, title):
    m = re.search(r"end[- ]of\s+([A-Za-z]+)\s+(\d{4})|end-?\s*([A-Za-z]+)\s+(\d{4})", title, re.I)
    if not m:
        return []
    mon, yr = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
    if not to_month(mon):
        return []
    q = str(pd.Period(f"{yr}-{to_month(mon):02d}", "M").asfreq("Q"))
    rec = {"quarter": q}
    for r in rows(page):
        lab = r[0].lower().strip()
        v = [x for x in vals_of([re.sub(r"\s*\(\s*[\d.]+\s*\)\s*$", "", c) for c in r[1:]]) if not np.isnan(x)]     # "221,212 (100.0)" -> 221,212
        # three levels, then their changes. Most releases run oldest to newest; the Mar-2008 one runs newest first (level 1 - level 2 = first change)
        now = v[0] if len(v) >= 4 and abs(v[0] - v[1] - v[3]) < 2 and abs(v[1] - v[0] - v[3]) > 2 else v[2] if len(v) >= 3 else np.nan
        if re.match(r"^total (external )?debt", lab) and "total_debt" not in rec and len(v) >= 3:
            rec["total_debt"] = now
        elif re.match(r"^b\.\s*short[- ]term debt", lab) and "short_term_debt" not in rec and len(v) >= 3:
            rec["short_term_debt"] = now
        elif "residual maturity" in lab and "per cent of total" in lab and v:
            rec["st_residual_pct_of_total"] = v[-1]
    for k in ("total_debt", "short_term_debt"):
        if k in rec and rec[k] > 5000:            # old releases print US$ million
            rec[k] /= 1000.0
    t = text_of(page)
    g = re.search(r"to GDP ratio[^%]{0,80}?(\d+\.\d)\s*per cent", t, re.I)
    if g:
        rec["debt_to_gdp_pct"] = float(g.group(1))
    if not 100 < rec.get("total_debt", 0) < 5000:     # US$ bn; anything else is a misread table
        return []
    out = [{"quarter": q, "item": k, "value": v} for k, v in rec.items() if k != "quarter"]
    return out if any(o["item"] == "total_debt" for o in out) else []


def parse_iip(page, title):
    R = rows(page)
    hdr = None
    out = []
    for r in R:
        if r[0].lower() == "period" and hdr is None:
            hdr = []
            for c in r[1:]:
                m = re.search(r"([A-Za-z]{3})[a-z]*\s*[-'’]?\s*(\d{2,4})", c.replace("12-", "-12"))
                if m and to_month(m.group(1)):
                    y = int(m.group(2)); y = y + 2000 if y < 100 else y
                    hdr.append(str(pd.Period(f"{y}-{to_month(m.group(1)):02d}", "M").asfreq("Q")))
                else:
                    hdr.append(None)
            continue
        if hdr and re.match(r"^net iip", r[0].lower()):
            v = vals_of(r[1:])
            for q, x in zip(hdr, v):
                if q and not np.isnan(x):
                    out.append({"quarter": q, "item": "net_iip", "value": x})
            break
    return out


VAR_ROWS = [("current_account", r"current account balance"), ("fdi", r"foreign direct investment"), ("fpi", r"portfolio investment"),
            ("nri", r"nri deposits"), ("ecb", r"external commercial borrowings"), ("valuation", r"^valuation change"),
            ("reserves_change", r"^total \(i\+ii\+iii\)")]


def vnum(x):
    t = str(x).replace(",", "").replace("\u2013", "-").replace("–", "-").strip()
    neg = t.startswith("(-)")
    t = re.sub(r"^-\s+", "-", t.replace("(-)", "").strip())
    v = num(t)
    return -v if neg and not np.isnan(v) else v


def parse_var(page, title):
    """'Sources of variation in FX reserves during April-June 2019' -> FY-cumulative BoP items (old format), US$ bn."""
    tl = title.lower()
    mons = [to_month(w) for w in re.findall(r"(january|february|march|april|may|june|july|august|september|october|november|december)", tl)]
    end = mons[-1] if mons else 3
    if end not in (6, 9, 12, 3):
        return []
    R = rows(page)
    fys = None
    out = []
    for r in R:
        if r[0].lower() == "items" and fys is None:
            fys = []
            for c in r[1:]:
                m = re.search(r"(\d{4})-(\d{2})\b", c)
                y = re.search(r"\b(\d{4})\b", c)
                fys.append(f"{m.group(1)}-{m.group(2)}" if m else (f"{y.group(1)}-{(int(y.group(1)) + 1) % 100:02d}" if y else None))
            continue
        if not fys:
            continue
        if r[0].lower() == "items":
            break
        n = len(fys)
        if len(r) < n + 1:
            continue
        lab = " ".join(r[:-n]).lower()
        lab = re.sub(r"^([ivx]+\.|[a-f]\.|\([ivx]+\)|\d+)\s*\|?\s*", "", lab).strip()
        key = next((k for k, p in VAR_ROWS if re.search(p, lab)), None)
        if not key:
            continue
        for fy, c in zip(fys, r[-n:]):
            v = vnum(c)
            if fy and not np.isnan(v):
                out.append({"fy": fy, "end_month": end, "item": key, "value": v})
    if out and max(abs(o["value"]) for o in out) > 2000:       # old releases: US$ million
        for o in out:
            o["value"] /= 1000.0
    seen = {}
    for o in out:                                             # first match per (fy, item) is the main table
        seen.setdefault((o["fy"], o["item"]), o)
    return list(seen.values())


PARSERS = {"wss": parse_wss, "bopq": parse_bopq, "bopm": parse_bopm, "svc": parse_svc, "debt": parse_debt, "iip": parse_iip, "var": parse_var}
KEYS = {"wss": ["date"], "bopq": ["quarter", "item"], "bopm": ["month", "item"], "svc": ["month", "item"], "debt": ["quarter", "item"], "iip": ["quarter", "item"],
        "var": ["fy", "end_month", "item"]}


# ---------------- release index + fetch ----------------
def list_months(s, months, hidden):
    found = []
    for y, m in months:
        for attempt in range(3):
            try:
                r = s.post(LIST, data={**hidden, "hdnYear": str(y), "hdnMonth": str(m), "UsrFontCntr$txtSearch": "", "UsrFontCntr$btn": ""}, timeout=45)
                r.raise_for_status()
                break
            except Exception as e:
                print("list", y, m, e); time.sleep(5 * (attempt + 1))
        else:
            raise RuntimeError(f"RBI press-release archive unreachable for {y}-{m:02d}")
        for pid, t in re.findall(r"prid=(\d+)['\"]?>([^<]+)</a>", r.text):
            t = re.sub(r"\s+", " ", t).strip()
            for k, pat in KINDS.items():
                if re.search(pat, t.lower()):
                    found.append({"prid": int(pid), "kind": k, "title": t, "listed": f"{y}-{m:02d}"})
                    break
        time.sleep(0.4)
    return found


def update_index(s):
    set_status(AGENT, task="Listing RBI press releases")
    page = s.get(LIST, timeout=45).text
    hidden = dict(re.findall(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', page))
    idx = load_table("bop_releases", pd.DataFrame(columns=["prid", "kind", "title", "listed", "status", "tries"]))
    done = set(idx["listed"].astype(str)) if len(idx) else set()
    today = pd.Timestamp.today()
    cur = [(today.year, today.month), ((today - pd.DateOffset(months=1)).year, (today - pd.DateOffset(months=1)).month)]
    back = []
    y, m = (today - pd.DateOffset(months=2)).year, (today - pd.DateOffset(months=2)).month
    while (y, m) >= FLOOR:
        if f"{y}-{m:02d}" not in done:
            back.append((y, m))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    back = back[:60]
    nd = pd.DataFrame(list_months(s, cur + back, hidden))
    if len(nd):
        nd["status"], nd["tries"] = "", 0
        idx = pd.concat([idx, nd[~nd["prid"].isin(idx["prid"])]], ignore_index=True) if len(idx) else nd
    listed_new = set(nd["listed"]) if len(nd) else set()
    marks = pd.DataFrame([{"prid": -(yy * 100 + mm), "kind": "month", "title": "", "listed": f"{yy}-{mm:02d}", "status": "listed", "tries": 0}
                          for yy, mm in back if f"{yy}-{mm:02d}" not in listed_new])
    if len(marks):
        idx = pd.concat([idx, marks[~marks["prid"].isin(idx["prid"])]], ignore_index=True)
    idx["prid"] = idx["prid"].astype(int)
    save_table("bop_releases", idx.sort_values("prid"))
    return idx, len(back)


def fetch(s, idx):
    tabs = {k: load_table(f"bop_{k}") for k in PARSERS}
    pend = (idx["kind"].isin(PARSERS)) & (~idx["status"].astype(str).isin(["done", "skip"])) & (idx["tries"].fillna(0) < 3)
    # quarterly/monthly releases first (few, high value), then weekly reserves; newest first within each
    todo = idx[pend].assign(pri=lambda d: (d["kind"] == "wss").astype(int)).sort_values(["pri", "prid"], ascending=[True, False])
    new = {k: [] for k in PARSERS}
    ok = bad = 0
    for n, (i, r) in enumerate(todo.iterrows()):
        if budget_left() < 120:
            break
        if n % 25 == 0:
            set_status(AGENT, task=f"Reading RBI releases — {n}/{len(todo)}")
        try:
            page = s.get(f"{LIST}?prid={int(r['prid'])}", timeout=40).text
            recs = PARSERS[r["kind"]](page, r["title"])
            for x in recs:
                x["prid"] = int(r["prid"])
            if recs:
                new[r["kind"]] += recs; idx.loc[i, "status"] = "done"; ok += 1
            else:
                idx.loc[i, "status"] = "noparse"; idx.loc[i, "tries"] = int(r["tries"] or 0) + 1; bad += 1
        except Exception as e:
            print("release", r["prid"], r["title"][:60], e)
            idx.loc[i, "status"] = "error"; idx.loc[i, "tries"] = int(r["tries"] or 0) + 1; bad += 1
        time.sleep(0.35)
    for k, recs in new.items():
        if recs:
            nd = pd.DataFrame(recs)
            t = pd.concat([tabs[k], nd], ignore_index=True) if len(tabs[k]) else nd
            # a later release (higher prid) carries the revised figure
            tabs[k] = t.sort_values("prid", kind="stable").drop_duplicates(KEYS[k], keep="last").sort_values(KEYS[k]).reset_index(drop=True)
            save_table(f"bop_{k}", tabs[k])
    save_table("bop_releases", idx.sort_values("prid"))
    left = int(((idx["kind"].isin(PARSERS)) & (~idx["status"].astype(str).isin(["done", "skip"])) & (idx["tries"].fillna(0) < 3)).sum())
    return tabs, ok, bad, left


# ---------------- Comtrade ----------------
CT = "https://comtradeapi.un.org/public/v1/preview/C/{f}/HS?reporterCode={r}&period={p}&partnerCode=0&flowCode={fl}&cmdCode=84,85"
PEERS = {699: ("India", "IND"), 156: ("China", "CHN"), 410: ("Korea", "KOR"), 704: ("Vietnam", "VNM"), 484: ("Mexico", "MEX"),
         458: ("Malaysia", "MYS"), 764: ("Thailand", "THA"), 392: ("Japan", "JPN"), 276: ("Germany", "DEU"), 842: ("United States", "USA")}


def comtrade(s, warnings):
    mon = load_table("bop_ct_monthly", pd.DataFrame(columns=["month", "hs84_85_imports_usd", "status"]))
    ann = load_table("bop_ct_annual", pd.DataFrame(columns=["year", "reporter", "hs84_85_exports_usd"]))
    have_m = set(mon["month"].astype(str))
    today = pd.Timestamp.today()
    want = [str(p) for p in pd.period_range("2012-01", (today - pd.DateOffset(months=2)).strftime("%Y-%m"), freq="M")]
    # recent months that came back empty are retried; older ones are fetched newest first
    recent_empty = set(mon.loc[(mon["status"] == "empty") & (pd.PeriodIndex(mon["month"], freq="M") >= pd.Period(today, "M") - 8), "month"].astype(str)) if len(mon) else set()
    todo = [m for m in reversed(want) if m not in have_m or m in recent_empty][:36]
    years_have = set(ann["year"].astype(int)) if len(ann) else set()
    ytodo = [y for y in range(today.year - 1, 2011, -1) if y not in years_have][:4]
    calls = 0

    def call(url):
        nonlocal calls
        for attempt in range(3):
            time.sleep(6 if calls else 0)
            calls += 1
            r = s.get(url, timeout=60)
            if r.status_code == 429:
                time.sleep(30 * (attempt + 1)); continue
            r.raise_for_status()
            return r.json().get("data") or []
        raise RuntimeError("Comtrade rate limit")

    rows_m, rows_a = [], []
    try:
        for m in todo:
            if time.time() - T0 > 300:                     # at most ~5 minutes of Comtrade per run
                break
            d = call(CT.format(f="M", r=699, p=m.replace("-", ""), fl="M"))
            v = sum(float(x.get("primaryValue") or 0) for x in d)
            rows_m.append({"month": m, "hs84_85_imports_usd": v if d else np.nan, "status": "ok" if d else "empty"})
        for y in ytodo:
            if time.time() - T0 > 360:
                break
            d = call(CT.format(f="A", r=",".join(map(str, PEERS)), p=y, fl="X"))
            agg = {}
            for x in d:
                agg[x["reporterCode"]] = agg.get(x["reporterCode"], 0) + float(x.get("primaryValue") or 0)
            rows_a += [{"year": y, "reporter": PEERS[k][0], "hs84_85_exports_usd": v} for k, v in agg.items() if k in PEERS]
    except Exception as e:
        warnings.append(f"Comtrade: {type(e).__name__}: {e}"[:200])
    if rows_m:
        mon = pd.concat([mon[~mon["month"].isin([r["month"] for r in rows_m])], pd.DataFrame(rows_m)], ignore_index=True).sort_values("month")
        save_table("bop_ct_monthly", mon)
    if rows_a:
        ann = pd.concat([ann, pd.DataFrame(rows_a)], ignore_index=True).drop_duplicates(["year", "reporter"], keep="last").sort_values(["year", "reporter"])
        save_table("bop_ct_annual", ann)
    return mon, ann, calls


def wb_gdp(s):
    out = []
    for code, (name, iso) in PEERS.items():
        try:
            r = s.get(f"https://api.worldbank.org/v2/country/{iso}/indicator/NY.GDP.MKTP.CD?format=json&per_page=100&date=2010:2030", timeout=60)
            j = r.json()
            for x in (j[1] if len(j) > 1 and j[1] else []):
                if x.get("value") is not None:
                    out.append({"year": int(x["date"]), "reporter": name, "gdp_usd": float(x["value"])})
        except Exception as e:
            print("WB", iso, e)
    return pd.DataFrame(out)


# ---------------- outputs ----------------
def table(name):
    p = DATA / "series" / f"{name}.json"
    if not p.exists():
        return pd.DataFrame()
    j = json.loads(p.read_text())
    return pd.DataFrame(j["rows"], columns=j["columns"])


def wide(t, key):
    if not len(t):
        return pd.DataFrame()
    return t.pivot_table(index=key, columns="item", values="value", aggfunc="last")


def per(df, key):
    df = df.copy()
    df.index = df.index.strftime("%Y-%m-%d") if isinstance(df.index, pd.DatetimeIndex) else df.index.astype(str)
    return df.rename_axis(key).reset_index()


def usd_gdp_quarterly():
    g = table("india_gdp_quarterly")
    fx = table("rupee_rates_inflation_monthly")
    if not len(g) or not len(fx) or "nominal_gdp_cr" not in g:
        return pd.Series(dtype=float)
    gq = pd.Series(g["nominal_gdp_cr"].values, index=pd.PeriodIndex(g["quarter"], freq="Q")).dropna()
    gq = gq[~gq.index.duplicated(keep="last")]
    usd = pd.Series(fx["usdinr_monthly_avg"].values, index=pd.PeriodIndex(fx["month"], freq="M")).dropna()
    uq = usd.groupby(usd.index.asfreq("Q")).mean()
    return (gq * 1e7 / uq.reindex(gq.index) / 1e9).dropna()       # US$ bn per quarter


def build(tabs, ct_m, ct_a, gdp_a):
    o = {}
    # ---- reserves, weekly
    w = tabs["wss"].copy()
    goods_m_12m = None
    q = wide(tabs["bopq"], "quarter")
    if len(q):
        q.index = pd.PeriodIndex(q.index, freq="Q")
        q = q.sort_index()
    if len(w):
        w["date"] = pd.to_datetime(w["date"])
        w = w.drop_duplicates("date", keep="last").set_index("date").sort_index()
        r = pd.DataFrame(index=w.index)
        r["reserves_usd_bn"] = w["reserves_usd_mn"] / 1000
        r["fca_usd_bn"] = w.get("fca_usd_mn") / 1000 if "fca_usd_mn" in w else np.nan
        r["gold_usd_bn"] = w.get("gold_usd_mn") / 1000 if "gold_usd_mn" in w else np.nan
        r["change_52w_usd_bn"] = (w["yoy_change_usd_mn"] / 1000) if "yoy_change_usd_mn" in w else np.nan
        r["change_fytd_usd_bn"] = (w["fy_change_usd_mn"] / 1000) if "fy_change_usd_mn" in w else np.nan
        r["gold_share_pct"] = r["gold_usd_bn"] / r["reserves_usd_bn"] * 100
        if len(q) and "goods_m" in q:
            gm = q["goods_m"].rolling(4, min_periods=4).sum() / 12            # avg monthly goods imports, trailing 4Q (US$ bn)
            gm.index = gm.index.to_timestamp(how="end").normalize()
            goods_m_12m = gm.dropna()
            if len(goods_m_12m):
                g2 = goods_m_12m.reindex(r.index.union(goods_m_12m.index)).ffill().reindex(r.index)
                r["import_cover_months"] = r["reserves_usd_bn"] / g2
        o["reserves"] = r
    # ---- FY-cumulative 'sources of variation' data -> quarters (old-format BoP; fills FDI/FPI/NRI/ECB history)
    vq = pd.DataFrame()
    v = tabs.get("var", pd.DataFrame())
    if len(v):
        order = {6: 1, 9: 2, 12: 3, 3: 4}
        v = v.assign(k=v["end_month"].map(order)).dropna(subset=["k"])
        recs = []
        for (fy, item), g in v.groupby(["fy", "item"]):
            g = g.sort_values("k").set_index("k")["value"]
            y0 = int(fy[:4])
            for k in range(1, 5):
                if k in g.index and (k == 1 or k - 1 in g.index):
                    val = g[k] - (g[k - 1] if k > 1 else 0)
                    per_ = pd.Period(f"{y0 + (1 if k == 4 else 0)}-{[6, 9, 12, 3][k - 1]:02d}", "M").asfreq("Q")
                    recs.append({"quarter": per_, "item": item, "value": val})
        if recs:
            vq = pd.DataFrame(recs).pivot_table(index="quarter", columns="item", values="value", aggfunc="last").sort_index()
    if len(vq):
        fill = {"fdi": "fdi_net", "fpi": "fpi_net", "nri": "nri_net", "ecb": "ecb_net", "current_account": "current_account_net"}
        q = q.reindex(q.index.union(vq.index)) if len(q) else pd.DataFrame(index=vq.index)
        for a, b_ in fill.items():
            if a in vq:
                q[b_] = q[b_].fillna(vq[a]) if b_ in q else vq[a]
        if "valuation" in vq:
            q["valuation_change"] = vq["valuation"]
        if "reserves_change" in vq:
            q["reserves_change_incl_valuation"] = vq["reserves_change"]
    # ---- quarterly BoP
    if len(q):
        b = pd.DataFrame(index=q.index)
        names = {"current_account_net": "current_account_usd_bn", "goods_x": "goods_exports_usd_bn", "goods_m": "goods_imports_usd_bn",
                 "goods_net": "goods_balance_usd_bn", "pol_net": "oil_balance_usd_bn", "services_x": "services_exports_usd_bn",
                 "services_m": "services_imports_usd_bn", "services_net": "services_balance_usd_bn", "primary_income_net": "primary_income_usd_bn",
                 "secondary_income_x": "secondary_income_receipts_usd_bn", "secondary_income_net": "secondary_income_usd_bn",
                 "fdi_net": "fdi_net_usd_bn", "fpi_net": "fpi_net_usd_bn", "nri_net": "nri_deposits_usd_bn", "ecb_net": "ecb_net_usd_bn"}
        for c, nm in names.items():
            if c in q:
                b[nm] = q[c]
        if "reserves_net" in q:
            b["reserves_accretion_usd_bn"] = -q["reserves_net"]            # BPM6: increase shown as (−)
        for c in ("valuation_change", "reserves_change_incl_valuation"):
            if c in q:
                b[c + "_usd_bn"] = q[c]
        if "goods_net" in q and "pol_net" in q:
            b["non_oil_goods_balance_usd_bn"] = q["goods_net"] - q["pol_net"]
        if "fdi_net_usd_bn" in b and "current_account_usd_bn" in b:
            b["basic_bop_usd_bn"] = b["current_account_usd_bn"] + b["fdi_net_usd_bn"]
        gdp = usd_gdp_quarterly()
        g = gdp.reindex(b.index)
        b["ca_pct_gdp"] = q["ca_pct_gdp_rbi"] if "ca_pct_gdp_rbi" in q else np.nan
        b["ca_pct_gdp_calc"] = b["current_account_usd_bn"] / g * 100
        b["ca_pct_gdp"] = b["ca_pct_gdp"].fillna(b["ca_pct_gdp_calc"])
        r4 = lambda s_: s_.rolling(4, min_periods=4).sum()
        g4 = r4(g)
        b["ca_4q_usd_bn"] = r4(b["current_account_usd_bn"])
        b["ca_4q_pct_gdp"] = b["ca_4q_usd_bn"] / g4 * 100
        if "basic_bop_usd_bn" in b:
            b["basic_bop_4q_usd_bn"] = r4(b["basic_bop_usd_bn"])
            b["basic_bop_4q_pct_gdp"] = b["basic_bop_4q_usd_bn"] / g4 * 100
        if "fdi_net_usd_bn" in b:
            b["fdi_net_4q_usd_bn"] = r4(b["fdi_net_usd_bn"])
        if "oil_balance_usd_bn" in b:
            b["oil_deficit_4q_pct_gdp"] = -r4(b["oil_balance_usd_bn"]) / g4 * 100
        need = {"goods_exports_usd_bn", "services_exports_usd_bn", "secondary_income_receipts_usd_bn", "goods_imports_usd_bn"}
        if need <= set(b.columns):
            b["external_earnings_per_100_imports"] = (r4(b["goods_exports_usd_bn"]) + r4(b["services_exports_usd_bn"])
                                                      + r4(b["secondary_income_receipts_usd_bn"])) / r4(b["goods_imports_usd_bn"]) * 100
            # Netra's "buffer": services exports + remittances (secondary-income receipts) per $100 of goods imports
            b["services_remittances_per_100_imports"] = (r4(b["services_exports_usd_bn"]) + r4(b["secondary_income_receipts_usd_bn"])) / r4(b["goods_imports_usd_bn"]) * 100
        o["bopq"] = b.dropna(how="all")
    # ---- monthly BoP + services
    m = wide(tabs["bopm"], "month")
    sv = wide(tabs["svc"], "month")
    if len(sv):
        sv.index = pd.PeriodIndex(sv.index, freq="M"); sv = sv.sort_index()
    if len(m) or len(sv):
        idx = pd.PeriodIndex(sorted(set(map(str, m.index)) | set(map(str, sv.index))), freq="M")
        mm = pd.DataFrame(index=idx)
        if len(m):
            m.index = pd.PeriodIndex(m.index, freq="M")
            ren = {"goods_x": "goods_exports", "goods_m": "goods_imports", "goods_net": "goods_balance", "services_x": "bop_services_exports",
                   "services_m": "bop_services_imports", "services_net": "services_balance", "current_account_net": "current_account"}
            for c in m.columns:
                mm[ren.get(c, c) + "_usd_bn"] = m[c]
        if len(sv):
            mm["services_exports_usd_bn"] = sv.get("services_x") / 1000
            mm["services_imports_usd_bn"] = sv.get("services_m") / 1000
            full = mm["services_exports_usd_bn"].reindex(pd.period_range(idx.min(), idx.max(), freq="M"))
            mm["services_exports_yoy_pct"] = (full / full.shift(12) - 1).reindex(idx) * 100
            fullm = mm["services_imports_usd_bn"].reindex(pd.period_range(idx.min(), idx.max(), freq="M"))
            mm["services_imports_yoy_pct"] = (fullm / fullm.shift(12) - 1).reindex(idx) * 100
        if len(ct_m):
            cm = pd.Series(ct_m["hs84_85_imports_usd"].values, index=pd.PeriodIndex(ct_m["month"], freq="M")).dropna() / 1e9
            mm = mm.reindex(mm.index.union(cm.index))
            mm["hs84_85_imports_usd_bn"] = cm
            fullc = cm.reindex(pd.period_range(cm.index.min(), cm.index.max(), freq="M"))
            mm["hs84_85_imports_yoy_pct"] = (fullc / fullc.shift(12) - 1).reindex(mm.index) * 100
            mm["hs84_85_imports_3m_yoy_pct"] = (fullc.rolling(3).sum() / fullc.rolling(3).sum().shift(12) - 1).reindex(mm.index) * 100
        o["monthly"] = mm.dropna(how="all")
    # ---- debt + IIP
    d = wide(tabs["debt"], "quarter")
    ii = wide(tabs["iip"], "quarter")
    if len(d) or len(ii):
        qi = pd.PeriodIndex(sorted(set(map(str, d.index)) | set(map(str, ii.index))), freq="Q")
        dd = pd.DataFrame(index=qi)
        if len(d):
            d.index = pd.PeriodIndex(d.index, freq="Q")
            dd["total_debt_usd_bn"] = d.get("total_debt")
            dd["short_term_debt_usd_bn"] = d.get("short_term_debt")
            dd["st_debt_residual_pct_of_total"] = d.get("st_residual_pct_of_total")
            dd["debt_to_gdp_pct"] = d.get("debt_to_gdp_pct")
            dd["short_term_share_pct"] = dd["short_term_debt_usd_bn"] / dd["total_debt_usd_bn"] * 100
        if len(ii):
            ii.index = pd.PeriodIndex(ii.index, freq="Q")
            dd["net_iip_usd_bn"] = ii.get("net_iip")
        if "reserves" in o:
            rq = o["reserves"]["reserves_usd_bn"]
            rq = rq.groupby(rq.index.to_period("Q")).last()
            dd["reserves_usd_bn"] = rq.reindex(dd.index)
            if "total_debt_usd_bn" in dd:
                dd["reserves_to_debt_pct"] = dd["reserves_usd_bn"] / dd["total_debt_usd_bn"] * 100
                dd["reserves_to_st_residual_debt_x"] = dd["reserves_usd_bn"] / (dd["total_debt_usd_bn"] * dd["st_debt_residual_pct_of_total"] / 100)
        gdp = usd_gdp_quarterly()
        if len(gdp) and "net_iip_usd_bn" in dd:
            dd["net_iip_pct_gdp"] = dd["net_iip_usd_bn"] / gdp.rolling(4, min_periods=4).sum().reindex(dd.index) * 100
        o["debt"] = dd.dropna(how="all")
    # ---- machinery & electronics exports per $100 of GDP
    if len(ct_a):
        a = ct_a.copy()
        if len(gdp_a):
            a = a.merge(gdp_a, on=["year", "reporter"], how="left")
            a["hs84_85_exports_per_100_gdp"] = a["hs84_85_exports_usd"] / a["gdp_usd"] * 100
        a["hs84_85_exports_usd_bn"] = a["hs84_85_exports_usd"] / 1e9
        a = a.rename(columns={"reporter": "index"})[["year", "index", "hs84_85_exports_usd_bn"] + (["hs84_85_exports_per_100_gdp"] if "hs84_85_exports_per_100_gdp" in a else [])]
        o["machinery"] = a.sort_values(["year", "index"])
    return o


def main():
    s = session(retries=2)
    s.headers.update({"Referer": "https://www.rbi.org.in/"})
    warnings, ev = [], []
    set_status(AGENT, task="UN Comtrade: machinery & electronics trade")
    ct_m, ct_a, calls = comtrade(s, warnings)          # small, rate-limited: done first so the RBI backfill can use the rest of the budget
    idx, n_listed = update_index(s)
    tabs, ok, bad, left = fetch(s, idx)
    gdp_a = wb_gdp(s) if len(ct_a) else pd.DataFrame()
    set_status(AGENT, task="Computing reserves, BoP, debt tables")
    o = build(tabs, ct_m, ct_a, gdp_a)
    if "reserves" in o:
        write_series("fx_reserves_weekly", per(o["reserves"], "date"), AGENT, "India FX reserves — weekly (RBI WSS)", "W",
                     "US$ bn. 52-week and financial-year changes as printed by RBI (include valuation changes). Import cover = reserves ÷ average monthly goods imports over the last 4 quarters (BoP).")
    if "bopq" in o:
        write_series("bop_quarterly", per(o["bopq"], "quarter"), AGENT, "Balance of payments — quarterly (RBI, BPM6)", "Q",
                     "US$ bn, net unless _x (credit) / _m (debit). Oil balance = POL. Basic BoP = current account + net FDI. ca_pct_gdp = RBI's stated ratio (computed from MOSPI GDP and the rupee average where RBI's figure is missing). "
                     "External earnings per $100 of goods imports = (goods + services exports + secondary-income receipts) ÷ goods imports, 4 quarters. Quarters are calendar quarters (2026Q3 = Jul–Sep 2026).")
    if "monthly" in o:
        write_series("external_trade_monthly", per(o["monthly"], "month"), AGENT, "Trade and BoP — monthly (RBI; UN Comtrade)", "M",
                     "Monthly BoP items (US$ bn, where RBI publishes a monthly BoP), services exports/imports (RBI monthly release) with YoY, and India's imports of HS 84+85 (machinery, electrical & electronics) from UN Comtrade.")
    if "debt" in o:
        write_series("external_debt_quarterly", per(o["debt"], "quarter"), AGENT, "External debt and net IIP — quarterly (RBI)", "Q",
                     "Total and short-term (original maturity) external debt, US$ bn; short-term by residual maturity as % of total; debt/GDP as stated by RBI; reserves cover from the weekly series; net IIP (−: net liabilities).")
    if "machinery" in o:
        write_series("machinery_exports_annual", o["machinery"], AGENT, "Machinery & electronics exports (HS 84+85) per $100 of GDP — India vs peers", "A",
                     "UN Comtrade exports of HS chapters 84+85 ÷ World Bank GDP. Taiwan isn't in the World Bank's GDP data, so it is left out.")
    b = o.get("bopq")
    if b is not None and len(b) and ok:
        last = b.dropna(subset=["current_account_usd_bn"]).iloc[-1]
        last = last.fillna(0) if np.isnan(last.get("ca_pct_gdp", np.nan)) is False else last
        qn = b.dropna(subset=["current_account_usd_bn"]).index[-1]
        ev.append({"kind": "data", "text": f"Current account {last['current_account_usd_bn']:+.1f} US$ bn ({last['ca_pct_gdp']:+.1f}% of GDP) in {qn}."})
    if "reserves" in o and len(o["reserves"]):
        rr = o["reserves"].iloc[-1]
        if ok:
            ev.append({"kind": "data", "text": f"FX reserves ${rr['reserves_usd_bn']:,.1f} bn ({rr['change_52w_usd_bn']:+.1f} bn over 52 weeks) on {o['reserves'].index[-1]:%d-%b-%Y}."})
    if bad:
        warnings.append(f"{bad} RBI release(s) could not be parsed this run; retried up to 3 times")
    if left:
        warnings.append(f"Backfill in progress: {left} RBI releases queued for the next runs")
    dt = o["reserves"].index[-1].strftime("%Y-%m-%d") if "reserves" in o and len(o["reserves"]) else None
    print("spans", {k: (str(v.index.min()), str(v.index.max())) for k, v in o.items() if hasattr(v, "index") and len(v)})
    return {"rows": ok, "message": f"{ok} RBI releases read" + (f", {left} queued" if left else "") + f"; {calls} Comtrade calls",
            "data_through": dt, "events": ev, "warnings": warnings}


if __name__ == "__main__":
    sys.exit(run_agent(AGENT, main))
