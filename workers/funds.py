"""Flows & Funds agent.

Sources (all reachable from GitHub runners):
  * AMFI monthly report (portal.amfiindia.com/spages/am<mon><year>repo.xls, Apr-2018 on): MF flows, AUM and folios by category
  * SEBI daily MF trade data (sebi.gov.in OtherAction.do?doMfd=yes, back to 2007): MF net equity / debt investment
  * NSE FII/DII daily provisional figures (api/fiidiiTradeReact): kept from the first run on (NSE gives only the latest day)
  * NSDL fortnightly sector-wise FPI reports (2012 on): FPI equity flows and holdings by sector
  * NSDL monthly FPI net investment by calendar year: equity, debt (General / VRR / FAR), hybrid
  * NSE margin trading (MTF) daily file (nsearchives mrg_trading_DDMMYY.zip, 2022 on): MTF book
  * Supervisor's monthly manual entries (store/macro_manual.csv): SIP flows, SIP accounts, stoppage ratio, demat accounts
Derived with other agents' tables: USD conversion (External & Rupee), Nifty TRIs (Market Regime store), market cap (Ownership), FDI (External Sector).
"""
import io
import json
import re
import sys
import time
import zipfile

import numpy as np
import pandas as pd

from .common import DATA, STORE, run_agent, session, write_series, set_status, load_table, save_table

AGENT = "funds"
BUDGET_S = 24 * 60
T0 = time.time()
MON = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
FULLMON = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september",
                                       "october", "november", "december"], 1)}


def left():
    return BUDGET_S - (time.time() - T0)


def num(x):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return np.nan
    if isinstance(x, (int, float, np.floating)):
        return float(x)
    t = str(x).strip().replace(",", "")
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()").strip()
    if t in ("-", ""):
        return np.nan
    try:
        v = float(t)
    except ValueError:
        return np.nan
    return -v if neg else v


def cells_rows(page):
    out = []
    for tr in re.findall(r"<tr.*?</tr>", page, re.S | re.I):
        c = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x)).replace("&amp;", "&").replace("&nbsp;", " ").strip()
             for x in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
        c = [x for x in c if x != ""]
        if c:
            out.append(c)
    return out


def table(name):
    p = DATA / "series" / f"{name}.json"
    if not p.exists():
        return pd.DataFrame()
    j = json.loads(p.read_text())
    return pd.DataFrame(j["rows"], columns=j["columns"])


def usdinr_monthly():
    fx = table("rupee_rates_inflation_monthly")
    if not len(fx):
        return pd.Series(dtype=float)
    return pd.Series(fx["usdinr_monthly_avg"].values, index=pd.PeriodIndex(fx["month"], freq="M")).dropna()


# ---------------- AMFI monthly report ----------------
def amfi_group(lab):
    l = lab.lower()
    if "debt" in l or "income" in l:
        return "debt"
    if "equity" in l or "growth" in l:
        return "equity"
    if "hybrid" in l:
        return "hybrid"
    if "solution" in l:
        return "solution"
    if "index" in l:
        return "index"
    if "exchange traded" in l or "etf" in l:
        return "etf"
    if "fund of funds" in l and "overseas" in l:
        return "fof_overseas"
    if "life cycle" in l:
        return "lifecycle"
    if "other" in l:
        return "other"
    return re.sub(r"[^a-z]+", "_", l).strip("_")[:20]


def parse_amfi(content, month):
    eng = "openpyxl" if content[:2] == b"PK" else "xlrd"          # some '.xls' reports are really .xlsx
    df = list(pd.read_excel(io.BytesIO(content), sheet_name=None, header=None, engine=eng).values())[0]
    out, group = [], None
    for _, r in df.iterrows():
        sr, lab = str(r[0]).strip(), str(r[1]).strip()
        if lab == "nan":
            lab = sr if sr != "nan" else ""
        if re.match(r"total a", lab.lower()) or lab.lower().startswith("b close") or sr == "B":
            break
        if re.fullmatch(r"[IVX]+", sr) and np.isnan(num(r[3])):
            group = amfi_group(lab); continue
        vals = [num(r[j]) if j < len(r) else np.nan for j in range(2, 9)]
        if group is None or np.isnan(vals[4]) and np.isnan(vals[5]):
            continue
        kind = "subtotal" if lab.lower().startswith("sub total") or lab.lower().startswith("sub-total") else "category"
        name = "subtotal" if kind == "subtotal" else re.sub(r"\s+", " ", lab).strip().lower()
        out.append({"month": month, "group": group, "category": name, "folios": vals[1], "net_inflow_cr": vals[4], "aum_cr": vals[5]})
    for _, r in df.iterrows():
        if str(r[1]).strip().lower() == "grand total" or str(r[0]).strip().lower() == "grand total":
            out.append({"month": month, "group": "all", "category": "grand total", "folios": num(r[3]), "net_inflow_cr": num(r[6]), "aum_cr": num(r[7])})
            break
    return out


def amfi(s, warnings):
    t = load_table("funds_amfi", pd.DataFrame(columns=["month", "group", "category", "folios", "net_inflow_cr", "aum_cr"]))
    tried = load_table("funds_amfi_tried", pd.DataFrame(columns=["month", "status"]))
    have = set(t["month"].astype(str))
    today = pd.Timestamp.today()
    months = [str(p) for p in pd.period_range("2018-04", (today - pd.DateOffset(months=1)).strftime("%Y-%m"), freq="M")]
    bad = set(tried.loc[tried["status"].isin(["404", "noparse"]), "month"].astype(str))   # FY2018-19 reports use a per-AMC layout: skipped
    recent = {str(pd.Period(today, "M") - k) for k in (1, 2)}
    todo = [m for m in reversed(months) if m not in have and (m not in bad or m in recent)]
    new, tr = [], []
    for m in todo:
        if left() < 600:
            break
        p = pd.Period(m, "M")
        url = f"https://portal.amfiindia.com/spages/am{MON[p.month - 1]}{p.year}repo.xls"
        try:
            r = s.get(url, timeout=60)
            if r.status_code != 200 or b"<html" in r.content[:300].lower():
                tr.append({"month": m, "status": "404"}); continue
            rows = parse_amfi(r.content, m)
            if rows:
                new += rows; tr.append({"month": m, "status": "ok"})
            else:
                tr.append({"month": m, "status": "noparse"}); warnings.append(f"AMFI {m}: report layout not recognised")
        except Exception as e:
            print("AMFI", m, e)
        time.sleep(0.5)
    if new:
        t = pd.concat([t, pd.DataFrame(new)], ignore_index=True).drop_duplicates(["month", "group", "category"], keep="last")
        save_table("funds_amfi", t.sort_values(["month", "group", "category"]))
    if tr:
        tried = pd.concat([tried, pd.DataFrame(tr)], ignore_index=True).drop_duplicates("month", keep="last")
        save_table("funds_amfi_tried", tried)
    return t, len(new)


# ---------------- SEBI MF daily trades ----------------
def parse_sebi(page):
    out, cur = [], None
    for c in cells_rows(page):
        if len(c) == 5 and re.match(r"\d{1,2} [A-Za-z]{3}, \d{4}$", c[0]) and c[1] in ("Equity", "Debt"):
            cur = pd.to_datetime(c[0], format="%d %b, %Y")
            out.append({"date": cur.strftime("%Y-%m-%d"), "kind": c[1].lower(), "net_cr": num(c[4])})
        elif len(c) == 4 and c[0] in ("Equity", "Debt") and cur is not None:
            out.append({"date": cur.strftime("%Y-%m-%d"), "kind": c[0].lower(), "net_cr": num(c[3])})
        elif len(c) >= 5 and c[0].lower().startswith("period"):
            cur = None
    return out


def sebi(s, warnings):
    t = load_table("funds_sebi_mf", pd.DataFrame(columns=["date", "kind", "net_cr"]))
    stale = (not len(t)) or pd.to_datetime(t["date"]).max() < pd.Timestamp.today() - pd.Timedelta(days=25)
    url = "https://www.sebi.gov.in/sebiweb/other/OtherAction.do?doMfd=yes&type=" + ("4" if stale else "2")
    try:
        page = None
        for attempt in range(3):                        # the full history page is ~18 MB; stream it and retry on a dropped connection
            try:
                buf = io.BytesIO()
                with s.get(url, timeout=(30, 300), stream=True) as r:
                    for ch in r.iter_content(1 << 16):
                        buf.write(ch)
                page = buf.getvalue().decode("utf-8", "ignore")
                break
            except Exception as e:
                print("SEBI attempt", attempt + 1, e); time.sleep(10)
        if page is None and url.endswith("type=4"):
            url = url[:-1] + "2"                        # fall back to the current month so the daily series keeps going
            page = s.get(url, timeout=60).text
            warnings.append("SEBI full MF history didn't download; took the current month only (history retried next run)")
        rows = parse_sebi(page or "")
        if not rows and url.endswith("type=2"):
            # early in a month the current-month page is empty; late days of last month are only on the full history page
            print("SEBI current-month page empty; trying the full history")
            with s.get(url[:-1] + "4", timeout=(30, 300), stream=True) as r:
                page = b"".join(r.iter_content(1 << 16)).decode("utf-8", "ignore")
            rows = parse_sebi(page)
        if not rows:
            raise RuntimeError("no rows parsed")
        nd = pd.DataFrame(rows)
        t = pd.concat([t, nd], ignore_index=True).drop_duplicates(["date", "kind"], keep="last").sort_values(["date", "kind"])
        save_table("funds_sebi_mf", t)
        return t, len(nd)
    except Exception as e:
        warnings.append(f"SEBI MF data: {type(e).__name__}: {e}"[:200])
        return t, 0


# ---------------- NSE FII/DII daily ----------------
def nse_fiidii(s, warnings):
    t = load_table("funds_nse_fiidii", pd.DataFrame(columns=["date", "fii_net_cr", "dii_net_cr"]))
    try:
        s.get("https://www.nseindia.com/", timeout=30)
        r = s.get("https://www.nseindia.com/api/fiidiiTradeReact", timeout=40,
                  headers={"Referer": "https://www.nseindia.com/reports/fii-dii", "Accept": "application/json"})
        j = r.json()
        rec = {}
        for x in j:
            d = pd.to_datetime(x["date"], format="%d-%b-%Y").strftime("%Y-%m-%d")
            rec.setdefault("date", d)
            if x["category"].upper().startswith("DII"):
                rec["dii_net_cr"] = num(x["netValue"])
            elif "FII" in x["category"].upper():
                rec["fii_net_cr"] = num(x["netValue"])
        if "date" in rec:
            t = pd.concat([t, pd.DataFrame([rec])], ignore_index=True).drop_duplicates("date", keep="last").sort_values("date")
            save_table("funds_nse_fiidii", t)
    except Exception as e:
        warnings.append(f"NSE FII/DII: {type(e).__name__}: {e}"[:160])
    return t


# ---------------- NSDL fortnightly sector reports ----------------
SEL = "https://www.fpi.nsdl.co.in/web/Reports/FPI_Fortnightly_Selection.aspx"


def file_date(name):
    m = re.search(r"_([A-Za-z]+)(\d{1,2})(\d{4})\.html", name)
    if not m:
        return None
    mo = m.group(1).lower()
    mn = FULLMON.get(mo) or (MON.index(mo[:3]) + 1 if mo[:3] in MON else None)
    return pd.Timestamp(int(m.group(3)), mn, int(m.group(2))) if mn else None


def norm_sector(x):
    x = x.lower().replace("&", "and")
    x = re.sub(r"^total\s+", "", x)
    x = re.sub(r"\s+", " ", x).strip()
    x = re.sub(r"[\s*#$@]*\d*[*#$@]*$", "", x).strip()          # footnote markers like 'Utilities 3' or 'Others*'
    return x.title().replace(" And ", " and ")


def parse_sector(page, d):
    out = []
    for c in cells_rows(page):
        if len(c) < 10 or not re.fullmatch(r"\d+|total|grand total", c[0].strip().lower()):
            if not (c and c[0].strip().lower() in ("total", "grand total")):
                continue
        if c[0].strip().lower() in ("total", "grand total"):
            lab, vals = "Total", [num(v) for v in c[1:]]
        else:
            lab, vals = norm_sector(c[1]), [num(v) for v in c[2:]]
        vals = [v for v in vals]
        if len(vals) % 8:
            continue
        k = len(vals) // 8
        blk = lambda i: vals[i * k]                       # equity is the first column of every block
        out.append({"date": d.strftime("%Y-%m-%d"), "sector": lab, "net_usd_mn": blk(5), "auc_usd_mn": blk(7)})
    return out


def nsdl_sectors(s, warnings):
    t = load_table("funds_fpi_sector", pd.DataFrame(columns=["date", "sector", "net_usd_mn", "auc_usd_mn"]))
    tried = load_table("funds_fpi_sector_tried", pd.DataFrame(columns=["file", "status"]))
    try:
        sel = s.get(SEL, timeout=60).text
    except Exception as e:
        warnings.append(f"NSDL sector list: {e}"[:150]); return t, 0
    files = re.findall(r'(?:value|href)="~/(StaticReports/Fortnightly_Sector_wise_FII_Investment_Data/[^"]+\.html)"', sel)
    done = set(tried.loc[tried["status"].isin(["ok", "noparse"]), "file"]) if len(tried) else set()
    todo = [f for f in dict.fromkeys(files) if f not in done]
    todo.sort(key=lambda f: file_date(f) or pd.Timestamp(1990, 1, 1), reverse=True)
    new, tr = [], []
    for f in todo:
        if left() < 420:
            break
        d = file_date(f)
        if d is None:
            tr.append({"file": f, "status": "noparse"}); continue
        try:
            r = s.get("https://www.fpi.nsdl.co.in/web/" + f, timeout=40)
            rows = parse_sector(r.text, d) if r.status_code == 200 else []
            if rows:
                new += rows; tr.append({"file": f, "status": "ok"})
            else:
                tr.append({"file": f, "status": "noparse" if r.status_code == 200 else "err"})
        except Exception as e:
            print("NSDL sector", f, e); tr.append({"file": f, "status": "err"})
        time.sleep(0.3)
    if new:
        t = pd.concat([t, pd.DataFrame(new)], ignore_index=True).drop_duplicates(["date", "sector"], keep="last").sort_values(["date", "sector"])
        save_table("funds_fpi_sector", t)
    if tr:
        tried = pd.concat([tried, pd.DataFrame(tr)], ignore_index=True).drop_duplicates("file", keep="last")
        save_table("funds_fpi_sector_tried", tried)
    return t, len({x["date"] for x in new})


# ---------------- NSDL monthly FPI by category ----------------
RPT6 = "https://www.fpi.nsdl.co.in/web/Reports/Yearwise.aspx?RptType=6"


def parse_rpt6(page, year):
    C = cells_rows(page)
    labels = None
    for c in C:
        if c[0] == "Equity" and any("Debt" in x for x in c) and (labels is None or len(c) > len(labels)):
            labels = c
    if not labels:
        return []
    flat = [x for c in C for x in c]
    out = []
    idxs = [i for i, x in enumerate(flat) if x.lower() in FULLMON]
    for n, i in enumerate(idxs):
        j = idxs[n + 1] if n + 1 < len(idxs) else len(flat)
        vals = flat[i + 1:j]
        L = labels + (["Total"] if len(vals) >= len(labels) + 1 else [])
        if len(vals) < len(L):
            continue
        rec = {"month": f"{year}-{FULLMON[flat[i].lower()]:02d}"}
        seen = set()
        for lab, v in zip(L, vals):
            key = {"Equity": "equity", "Debt": "debt_general", "Debt-General Limit": "debt_general", "Debt-VRR": "debt_vrr",
                   "Debt-FAR": "debt_far", "Hybrid": "hybrid", "Total": "total"}.get(lab)
            if key and key not in seen:
                rec[key + "_usd_mn"] = num(v); seen.add(key)
        out.append(rec)
    return out


def nsdl_monthly(s, warnings):
    t = load_table("funds_fpi_monthly", pd.DataFrame(columns=["month"]))
    yrs_have = set(t["month"].astype(str).str[:4]) if len(t) else set()
    this = pd.Timestamp.today().year
    years = [y for y in range(2002, this + 1) if str(y) not in yrs_have or y >= this - 1]
    try:
        pg = s.get(RPT6, timeout=60).text
        hidden = dict(re.findall(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', pg))
        new = []
        for y in sorted(years, reverse=True):
            h = s.post(RPT6, data={**hidden, "__EVENTTARGET": "ddl", "__EVENTARGUMENT": "", "ddl": str(y), "hdnCurr": "USD"},
                       timeout=60, headers={"Referer": RPT6}).text
            new += parse_rpt6(h, y)
            time.sleep(0.6)
        if new:
            t = pd.concat([t, pd.DataFrame(new)], ignore_index=True).drop_duplicates("month", keep="last").sort_values("month")
            save_table("funds_fpi_monthly", t)
    except Exception as e:
        warnings.append(f"NSDL monthly FPI: {type(e).__name__}: {e}"[:160])
    return t


# ---------------- NSE MTF ----------------
def mtf(s, warnings):
    t = load_table("funds_mtf", pd.DataFrame(columns=["date", "book_lakh", "fresh_lakh", "liquidated_lakh"]))
    tried = load_table("funds_mtf_tried", pd.DataFrame(columns=["date", "status"]))
    done = set(t["date"].astype(str)) | set(tried.loc[tried["status"] == "404", "date"].astype(str))
    days = pd.bdate_range("2022-01-01", pd.Timestamp.today().normalize())
    todo = [d for d in reversed(days) if d.strftime("%Y-%m-%d") not in done][:450]
    new, tr = [], []
    for d in todo:
        if left() < 240:
            break
        url = f"https://nsearchives.nseindia.com/content/equities/mrg_trading_{d:%d%m%y}.zip"
        try:
            r = s.get(url, timeout=30, headers={"Referer": "https://www.nseindia.com/"})
            if r.status_code != 200 or not r.content.startswith(b"PK"):
                if d < pd.Timestamp.today() - pd.Timedelta(days=4):
                    tr.append({"date": d.strftime("%Y-%m-%d"), "status": "404"})
                continue
            z = zipfile.ZipFile(io.BytesIO(r.content))
            txt = z.read(z.namelist()[0]).decode("latin1")
            g = lambda pat: (lambda m: num(m.group(1)) if m else np.nan)(re.search(pat + r"[^,\n]*,\s*([\d.,]+)", txt, re.I))
            rec = {"date": d.strftime("%Y-%m-%d"), "book_lakh": g(r"net scripwise outstanding at the end of the day"),
                   "fresh_lakh": g(r"fresh exposure taken during the day"), "liquidated_lakh": g(r"exposure liquidated during the day")}
            if not np.isnan(rec["book_lakh"]):
                new.append(rec)
        except Exception as e:
            print("MTF", d.date(), e)
        time.sleep(0.25)
    if new:
        t = pd.concat([t, pd.DataFrame(new)], ignore_index=True).drop_duplicates("date", keep="last").sort_values("date")
    # a day far from its neighbours is a bad file (18-Aug-2026 came as 0.004). Left out of the store, so it is asked for again on the next run
    near = t["book_lakh"].rolling(11, center=True, min_periods=3).median()
    bad = (t["book_lakh"] < near * 0.5) | (t["book_lakh"] > near * 2)
    if bad.any():
        print("MTF days left out:", t.loc[bad, ["date", "book_lakh"]].values.tolist())
        t = t[~bad]
    if new or bad.any():
        save_table("funds_mtf", t)
    if tr:
        tried = pd.concat([tried, pd.DataFrame(tr)], ignore_index=True).drop_duplicates("date", keep="last")
        save_table("funds_mtf_tried", tried)
    return t, len(new)


# ---------------- derived ----------------
def irr_monthly(cfs):
    """IRR of monthly cash flows (investor view: −in, +out); bisection on the monthly rate."""
    cfs = np.asarray(cfs, float)
    if np.isnan(cfs).any() or len(cfs) < 3:
        return np.nan
    t = np.arange(len(cfs))
    f = lambda r: np.sum(cfs / (1 + r) ** t)
    lo, hi = -0.5, 0.5
    flo, fhi = f(lo), f(hi)
    if np.sign(flo) == np.sign(fhi):
        return np.nan
    for _ in range(80):
        mid = (lo + hi) / 2
        fm = f(mid)
        if np.sign(fm) == np.sign(flo):
            lo, flo = mid, fm
        else:
            hi = mid
    return (1 + (lo + hi) / 2) ** 12 - 1


def investor_vs_fund(aum, flow, window=36):
    """Rolling money-weighted (investor) vs time-weighted (fund) annual return, from month-end AUM and monthly net flows."""
    aum, flow = aum.astype(float), flow.astype(float)
    twr_m = (aum - flow) / aum.shift(1) - 1              # fund return net of flows (flows assumed mid/late month)
    out_m, out_t = {}, {}
    for i in range(window, len(aum)):
        a0, seg_f, a1 = aum.iloc[i - window], flow.iloc[i - window + 1: i + 1], aum.iloc[i]
        if a0 is None or np.isnan(a0) or a0 <= 0:
            continue
        cfs = [-a0] + list(-seg_f.values[:-1]) + [a1 - seg_f.values[-1]]
        out_m[aum.index[i]] = irr_monthly(cfs) * 100
        tw = twr_m.iloc[i - window + 1: i + 1]
        out_t[aum.index[i]] = ((1 + tw).prod() ** (12 / window) - 1) * 100 if tw.notna().all() else np.nan
    return pd.Series(out_m, dtype=float), pd.Series(out_t, dtype=float)


def tri_monthly(names):
    files = sorted((STORE / "regime_tri").glob("*.csv")) if (STORE / "regime_tri").exists() else []
    if not files:
        return pd.DataFrame()
    t = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    t = t[t["index"].isin(names)]
    t["date"] = pd.to_datetime(t["date"])
    w = t.pivot_table(index="date", columns="index", values="tri", aggfunc="last").sort_index()
    return w.groupby(w.index.to_period("M")).last()


def build(am, sb, nse, sec, fpm, mt):
    o = {}
    usd = usdinr_monthly()
    # ---- AMFI
    if len(am):
        a = am.copy()
        a["month"] = pd.PeriodIndex(a["month"], freq="M")
        sub = a[a["category"] == "subtotal"].pivot_table(index="month", columns="group", values=["net_inflow_cr", "aum_cr", "folios"], aggfunc="last")
        cat = a[a["category"] != "subtotal"]

        def pick(pat, col, group=None):
            c = cat[cat["category"].str.contains(pat, regex=True) & ((cat["group"] == group) if group else True)]
            return c.groupby("month")[col].sum(min_count=1)
        m = pd.DataFrame(index=sorted(a["month"].unique()))
        m["equity_net_cr"] = sub["net_inflow_cr"].get("equity")
        m["hybrid_net_cr"] = sub["net_inflow_cr"].get("hybrid")
        m["arbitrage_net_cr"] = pick(r"^arbitrage", "net_inflow_cr")
        m["equity_aum_cr"] = sub["aum_cr"].get("equity")
        m["hybrid_aum_cr"] = sub["aum_cr"].get("hybrid")
        m["smallcap_aum_cr"] = pick(r"^small cap", "aum_cr", "equity")
        m["midcap_aum_cr"] = pick(r"^mid cap", "aum_cr", "equity")
        m["largecap_aum_cr"] = pick(r"^large cap", "aum_cr", "equity")
        m["smallcap_net_cr"] = pick(r"^small cap", "net_inflow_cr", "equity")
        m["midcap_net_cr"] = pick(r"^mid cap", "net_inflow_cr", "equity")
        m["largecap_net_cr"] = pick(r"^large cap", "net_inflow_cr", "equity")
        m["sectoral_thematic_net_cr"] = pick(r"sectoral|thematic", "net_inflow_cr", "equity")
        m["index_fund_equity_net_cr"] = pick(r"^(equity funds|index funds)", "net_inflow_cr")
        m["equity_etf_net_cr"] = pick(r"^(equity etf|other etfs?)$", "net_inflow_cr")
        m["gold_etf_net_cr"] = pick(r"gold etf", "net_inflow_cr")
        m["gold_etf_aum_cr"] = pick(r"gold etf", "aum_cr")
        m["silver_etf_net_cr"] = pick(r"silver etf", "net_inflow_cr")
        m["silver_etf_aum_cr"] = pick(r"silver etf", "aum_cr")
        gt = a[a["category"] == "grand total"].set_index("month")
        m["total_aum_cr"] = gt["aum_cr"].reindex(m.index).fillna(sub["aum_cr"].sum(axis=1, min_count=1))
        m["total_folios_mn"] = gt["folios"].reindex(m.index).fillna(sub["folios"].sum(axis=1, min_count=1)) / 1e6
        m["equity_folios_mn"] = sub["folios"].get("equity") / 1e6 if "equity" in sub["folios"] else np.nan
        m["smallcap_aum_lakh_cr"] = m["smallcap_aum_cr"] / 1e5
        m["smallcap_share_of_equity_aum_pct"] = m["smallcap_aum_cr"] / m["equity_aum_cr"] * 100
        m["gold_silver_etf_net_cr"] = m["gold_etf_net_cr"].fillna(0) + m["silver_etf_net_cr"].fillna(0)
        eh = m["equity_net_cr"] + m["hybrid_net_cr"].fillna(0) - m["arbitrage_net_cr"].fillna(0)
        m["equity_hybrid_ex_arb_net_cr"] = eh
        u = usd.reindex(m.index)
        m["equity_hybrid_net_usd_bn"] = eh / u / 100        # ₹ cr / (₹ per $) -> $ cr; /100 -> $ bn
        m["equity_hybrid_12m_usd_bn"] = m["equity_hybrid_net_usd_bn"].rolling(12, min_periods=12).sum()
        # flows chase returns: 12M category flows as % of AUM vs 12M index TRI return
        tri = tri_monthly(["NIFTY SMALLCAP 250", "NIFTY MIDCAP 150", "NIFTY 100"])
        for k, ix in (("smallcap", "NIFTY SMALLCAP 250"), ("midcap", "NIFTY MIDCAP 150"), ("largecap", "NIFTY 100")):
            m[f"{k}_flow_pct_aum_12m"] = m[f"{k}_net_cr"].rolling(12, min_periods=12).sum() / m[f"{k}_aum_cr"].shift(12) * 100
            if len(tri) and ix in tri:
                r12 = (tri[ix] / tri[ix].shift(12) - 1) * 100
                m[f"{k}_index_return_12m_pct"] = r12.reindex(m.index)
        # gold / silver ETF investors: money-weighted vs fund (time-weighted) return, rolling 3 years
        for k in ("gold", "silver"):
            aum, fl = m[f"{k}_etf_aum_cr"], m[f"{k}_etf_net_cr"]
            if aum.notna().sum() > 40:
                mw, tw = investor_vs_fund(aum.dropna(), fl.reindex(aum.dropna().index).fillna(0))
                m[f"{k}_etf_investor_return_3y_pct"] = mw
                m[f"{k}_etf_fund_return_3y_pct"] = tw
                m[f"{k}_etf_behaviour_gap_3y_pp"] = mw - tw
        o["mf"] = m
    # ---- domestic flows (SEBI MF trades + NSE DII)
    if len(sb):
        d = sb.copy(); d["date"] = pd.to_datetime(d["date"])
        w = d.pivot_table(index="date", columns="kind", values="net_cr", aggfunc="last")
        mm = w.groupby(w.index.to_period("M")).sum(min_count=1).rename(columns={"equity": "mf_equity_net_cr", "debt": "mf_debt_net_cr"})
        u = usd.reindex(mm.index)
        mm["mf_equity_net_usd_bn"] = mm["mf_equity_net_cr"] / u / 100
        mm["mf_equity_12m_usd_bn"] = mm["mf_equity_net_usd_bn"].rolling(12, min_periods=12).sum()
        mm["mf_equity_12m_cr"] = mm["mf_equity_net_cr"].rolling(12, min_periods=12).sum()
        if len(nse):
            n = nse.copy(); n["date"] = pd.to_datetime(n["date"])
            nm = n.set_index("date").groupby(lambda x: x.to_period("M"))[["dii_net_cr", "fii_net_cr"]].sum(min_count=1)
            mm = mm.reindex(mm.index.union(nm.index))
            mm["dii_net_cr_nse"] = nm["dii_net_cr"]; mm["fii_net_cr_nse"] = nm["fii_net_cr"]
            mm["nse_days"] = n.groupby(n["date"].dt.to_period("M")).size()
        o["domestic"] = mm
    # ---- FPI by sector
    if len(sec):
        z = sec.copy(); z["date"] = pd.to_datetime(z["date"])
        z = z.sort_values(["sector", "date"])
        z["equity_net_12m_usd_bn"] = z.groupby("sector")["net_usd_mn"].transform(lambda x: x.rolling(24, min_periods=24).sum()) / 1000
        tot = z[z["sector"] == "Total"].set_index("date")["auc_usd_mn"]
        z["weight_pct"] = z["auc_usd_mn"] / z["date"].map(tot) * 100
        z["auc_usd_bn"] = z["auc_usd_mn"] / 1000
        z["equity_net_usd_bn"] = z["net_usd_mn"] / 1000
        o["sector"] = z[["date", "sector", "equity_net_usd_bn", "equity_net_12m_usd_bn", "auc_usd_bn", "weight_pct"]].rename(columns={"sector": "index"})
    # ---- FPI monthly by category + FDI
    if len(fpm):
        f = fpm.copy(); f.index = pd.PeriodIndex(f["month"], freq="M"); f = f.drop(columns="month").sort_index()
        f["debt_total_usd_mn"] = f[[c for c in ("debt_general_usd_mn", "debt_vrr_usd_mn", "debt_far_usd_mn") if c in f]].sum(axis=1, min_count=1)
        f["debt_12m_usd_bn"] = f["debt_total_usd_mn"].rolling(12, min_periods=12).sum() / 1000
        if "debt_far_usd_mn" in f:
            f["debt_far_12m_usd_bn"] = f["debt_far_usd_mn"].rolling(12, min_periods=12).sum() / 1000
        f["equity_12m_usd_bn"] = f["equity_usd_mn"].rolling(12, min_periods=12).sum() / 1000
        f["fpi_cumulative_usd_bn"] = (f["equity_usd_mn"].fillna(0) + f["debt_total_usd_mn"].fillna(0)).cumsum() / 1000
        o["fpi"] = f
        q = pd.DataFrame({"fpi_equity_usd_bn": f["equity_usd_mn"].groupby(f.index.asfreq("Q")).sum(min_count=1) / 1000,
                          "fpi_debt_usd_bn": f["debt_total_usd_mn"].groupby(f.index.asfreq("Q")).sum(min_count=1) / 1000})
        bq = table("bop_quarterly")
        if len(bq) and "fdi_net_usd_bn" in bq:
            q["fdi_net_usd_bn"] = pd.Series(bq["fdi_net_usd_bn"].values, index=pd.PeriodIndex(bq["quarter"], freq="Q")).reindex(q.index)
        r4 = lambda x: x.rolling(4, min_periods=4).sum()
        q["fpi_4q_usd_bn"] = r4(q["fpi_equity_usd_bn"].fillna(0) + q["fpi_debt_usd_bn"].fillna(0))
        if "fdi_net_usd_bn" in q:
            q["fdi_4q_usd_bn"] = r4(q["fdi_net_usd_bn"])
            q["fpi_plus_fdi_4q_usd_bn"] = q["fpi_4q_usd_bn"] + q["fdi_4q_usd_bn"]
        o["foreign_q"] = q.dropna(how="all")
    # ---- MTF
    if len(mt):
        x = mt.copy(); x["date"] = pd.to_datetime(x["date"]); x = x.set_index("date").sort_index()
        y = pd.DataFrame(index=x.index)
        y["mtf_book_cr"] = x["book_lakh"] / 100
        y["mtf_book_lakh_cr"] = y["mtf_book_cr"] / 1e5
        y["mtf_fresh_cr"] = x["fresh_lakh"] / 100
        mc = table("market_cap_concentration_monthly")
        if len(mc):
            mcs = pd.Series(mc["total_mcap_cr"].values, index=pd.PeriodIndex(mc["month"], freq="M"))
            y["mtf_pct_mcap"] = y["mtf_book_cr"] / mcs.reindex(y.index.to_period("M")).ffill().values * 100
        o["mtf"] = y
    # ---- Supervisor's manual SIP / demat entries
    mp = STORE / "macro_manual.csv"
    if mp.exists():
        man = pd.read_csv(mp)
        keep = ["sip_gross_inflow_cr", "sip_contributing_accounts_mn", "sip_new_registrations_mn", "sip_discontinued_mn",
                "sip_stoppage_ratio_pct", "sip_aum_lakh_cr", "demat_accounts_mn"]
        man = man[man["series"].isin(keep)]
        if len(man):
            w = man.pivot_table(index="month", columns="series", values="value", aggfunc="last").sort_index()
            w.index = pd.PeriodIndex(w.index, freq="M")
            if "sip_gross_inflow_cr" in w:
                w["sip_12m_cr"] = w["sip_gross_inflow_cr"].rolling(12, min_periods=12).sum()
                w["sip_gross_inflow_usd_bn"] = w["sip_gross_inflow_cr"] / usd.reindex(w.index) / 100
            o["sip"] = w
    return o


def per(df, key):
    df = df.copy()
    df.index = df.index.strftime("%Y-%m-%d") if isinstance(df.index, pd.DatetimeIndex) else df.index.astype(str)
    return df.rename_axis(key).reset_index()


def main():
    s = session(retries=2)
    warnings, ev = [], []
    set_status(AGENT, task="AMFI monthly reports")
    am, n_am = amfi(s, warnings)
    set_status(AGENT, task="SEBI MF trades, NSE FII/DII, NSDL monthly FPI")
    sb, n_sb = sebi(s, warnings)
    nse = nse_fiidii(s, warnings)
    fpm = nsdl_monthly(s, warnings)
    set_status(AGENT, task="NSE margin-trading book")
    mt, n_mt = mtf(s, warnings)
    set_status(AGENT, task="NSDL fortnightly FPI by sector")
    sec, n_sec = nsdl_sectors(s, warnings)
    set_status(AGENT, task="Computing flow tables")
    o = build(am, sb, nse, sec, fpm, mt)
    if "mf" in o:
        write_series("mf_flows_monthly", per(o["mf"], "month"), AGENT, "Mutual fund flows, AUM and folios by category — monthly (AMFI)", "M",
                     "₹ crore unless stated. Open-ended schemes, from AMFI's monthly report (Apr-2018 on). Equity+hybrid excludes arbitrage funds. "
                     "Flow % of AUM (12M) vs the matching Nifty TRI's 12M return shows flows chasing returns. "
                     "ETF investor vs fund return: 3-year money-weighted return from monthly flows and AUM vs the time-weighted return net of flows.")
    if "domestic" in o:
        write_series("domestic_flows_monthly", per(o["domestic"], "month"), AGENT, "MF net equity buying (SEBI) and DII/FII cash flows (NSE) — monthly", "M",
                     "SEBI custodian data on MF trades (equity, debt), back to 2007; US$ at the monthly average rupee. NSE provisional FII/DII cash-market figures "
                     "are kept from Dec-2026 on (NSE publishes only the latest day); nse_days = days captured that month.")
    if "sector" in o:
        write_series("fpi_sector_fortnightly", per(o["sector"].set_index("date"), "date"), AGENT, "FPI equity flows and holdings by sector — fortnightly (NSDL)", "F",
                     "US$ bn. Net = FPI net equity investment in the fortnight; 12M = last 24 fortnights; weight = sector share of FPI equity holdings (AUC). "
                     "NSDL changed its sector classification over time, so very old sector names may not line up.")
    if "fpi" in o:
        write_series("fpi_debt_monthly", per(o["fpi"], "month"), AGENT, "FPI net investment by category — monthly (NSDL)", "M",
                     "US$ mn unless stated. Debt split into General limit, VRR and FAR (index-eligible G-secs) where NSDL reports it. Cumulative = equity + debt since 2002.")
    if "foreign_q" in o:
        write_series("foreign_flows_quarterly", per(o["foreign_q"], "quarter"), AGENT, "Foreign investment flows: FPI + FDI — quarterly", "Q",
                     "FPI from NSDL (equity + debt), net FDI from RBI's BoP (External Sector agent, from 2015). US$ bn; 4Q = trailing four quarters.")
    if "mtf" in o:
        write_series("mtf_daily", per(o["mtf"], "date"), AGENT, "Margin trading facility (MTF) book — daily (NSE)", "D",
                     "Net scrip-wise MTF outstanding reported to NSE (₹). % of market cap uses NSE total market cap (Ownership agent, from mid-2024). "
                     "Bank and NBFC loans against shares are not public at this frequency.")
    if "sip" in o:
        write_series("sip_demat_monthly", per(o["sip"], "month"), AGENT, "SIP flows and demat accounts — monthly (AMFI, depositories; recorded by the Supervisor)", "M",
                     "Entered monthly by the Supervisor from AMFI's monthly note and depository / NSE statistics (store/macro_manual.csv).")
    if n_am and "mf" in o:
        r = o["mf"].dropna(subset=["equity_net_cr"]).iloc[-1]
        ev.append({"kind": "data", "text": f"AMFI {o['mf'].dropna(subset=['equity_net_cr']).index[-1]}: equity funds ₹{r['equity_net_cr']:,.0f} cr net inflow; "
                                           f"small-cap AUM ₹{r['smallcap_aum_lakh_cr']:.2f} lakh cr."})
    dt = None
    if "mtf" in o and len(o["mtf"]):
        dt = o["mtf"].index[-1].strftime("%Y-%m-%d")
    return {"rows": int(n_am + n_sb + n_mt + n_sec), "message": f"AMFI {n_am} rows, SEBI {n_sb} rows, MTF {n_mt} days, NSDL sector {n_sec} fortnights",
            "data_through": dt, "events": ev, "warnings": warnings}


if __name__ == "__main__":
    sys.exit(run_agent(AGENT, main))
