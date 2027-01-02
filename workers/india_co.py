"""India Co. Fundamentals agent: company results filed with NSE, added up into India Inc. aggregates.

Source: NSE results filings (XBRL), all NSE-listed companies.
  * Old feed  api/corporates-financial-results (Quarterly): quarters from Jan-Mar 2018 to Oct-Dec 2024
  * New feed  api/integrated-filing-results (Integrated Filing - Financials): Jan-Mar 2025 on
What the filings carry: P&L from 2018; cash flow (half-yearly) from Sep-2020; balance sheet (half-yearly) from about FY23.
Joined with other agents' tables: market cap by company (Ownership store), nominal GDP (India Macro), Nifty 50 EPS (Valuation).

Rules that keep the totals honest
  * Growth uses a common sample: a company counts only if it reported in both periods on the same basis (consolidated, else standalone).
  * Consolidated accounts are used when filed. Standalone is also read where it is needed to match an older standalone-only year.
  * Banks, NBFCs and insurers are left out of revenue, margin, debt and cash-flow totals (they stay in profit totals).
  * "Ex one-offs" profit = reported profit minus the filing's exceptional items (not tax-adjusted) and profit from discontinued operations
    (where demerger gains are booked). Insurers don't report either.
  * Filings that cover more than one quarter, or whose size is out of line with the company's own history (unit errors), are screened out
    and listed in india_co_screened.
  * A quarter is published only once at least 97% of its filings have been tried.
History is backfilled newest quarter first, within a time budget per run.
"""
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from io import StringIO

import numpy as np
import pandas as pd

from . import common
from .common import DATA, run_agent, session, write_series, set_status, load_table, save_table

common.PARTS.setdefault("indco_filings", ("q", 4))
common.PARTS.setdefault("indco_fin", ("q", 4))

AGENT = "india_co"
API = "https://www.nseindia.com/api/"
REF = {"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-financial-results", "Accept": "application/json, text/plain, */*"}
FILES = "https://nsearchives.nseindia.in/corporate/xbrl/"
LISTS = "https://nsearchives.nseindia.com/content/indices/"
OLD_FROM, OLD_TO = "2018-04", "2025-06"       # filing months covered by the old feed
NEW_FROM = "2025Q1"                           # first quarter taken from the new feed
FIRST_Q = "2018Q1"
BUDGET_S = 36 * 60
MIN_DONE = 0.97
FIN_FAM = ("BANKING", "NBFC", "INS")
EXCLUDE_NONFIN = {"RAJESHEXPO": "gold trading: revenue of lakhs of crores on almost no profit would swamp revenue and margin totals"}
T0 = time.time()
P = pd.Period

VALS = ["rev", "oi", "emp", "fin", "dep", "pbe", "exc", "disc", "pat", "eps", "shares", "assets", "equity", "debt", "cash", "cfo", "capex"]


def left():
    return BUDGET_S - (time.time() - T0)


# ---------------- listing ----------------
def api(s, path, tries=4):
    err = None
    for k in range(tries):
        try:
            r = s.get(API + path, timeout=90, headers=REF)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            err = e
            time.sleep(4 * (k + 1))
    raise RuntimeError(f"NSE {path.split('?')[0]}: {type(err).__name__}: {str(err)[:120]}")


def family(fn):
    f = re.sub(r"_?\d.*", "", fn).replace("INTEGRATED_FILING_", "")
    if f.startswith("BANKING"):
        return "BANKING"
    if f.startswith("NBFC"):
        return "NBFC"
    if f in ("LI", "GI") or "INS" in f:
        return "INS"
    return "NONINDAS" if f.startswith("NONINDAS") else "INDAS"


def quarter_of(d):
    return str(P(pd.Timestamp(d), "Q"))


def rows_old(j):
    out = []
    for r in j if isinstance(j, list) else []:
        x = str(r.get("xbrl") or "")
        if not x.lower().endswith(".xml"):
            continue
        try:
            a, b = pd.to_datetime(r["fromDate"], format="%d-%b-%Y"), pd.to_datetime(r["toDate"], format="%d-%b-%Y")
            filed = pd.to_datetime(str(r.get("broadCastDate") or r.get("filingDate"))[:11], format="%d-%b-%Y")
        except Exception:
            continue
        out.append({"q": quarter_of(b), "sym": r["symbol"], "b": "C" if r.get("consolidated") == "Consolidated" else "S",
                    "file": x.split("/")[-1], "filed": filed.strftime("%Y-%m-%d"), "m": round((b - a).days / 30.4)})
    return out


def rows_new(j):
    out = []
    for r in j.get("data") or []:
        x = str(r.get("xbrl") or "")
        if not x.lower().endswith(".xml") or not r.get("qe_Date"):
            continue
        try:
            qe = pd.to_datetime(r["qe_Date"].title(), format="%d-%b-%Y")
            filed = pd.to_datetime(str(r.get("creation_Date") or r.get("broadcast_Date")).title(), format="%d-%b-%Y %H:%M:%S")
        except Exception:
            continue
        out.append({"q": quarter_of(qe), "sym": r["symbol"], "b": "C" if r.get("consolidated") == "Consolidated" else "S",
                    "file": x.split("/")[-1], "filed": filed.strftime("%Y-%m-%d %H:%M:%S"), "m": np.nan})
    return out


def need(idx):
    """Consolidated where filed, else standalone. Standalone is kept as well where a year-ago comparison (4 to 7 quarters back)
    exists only on a standalone basis, so that growth compares like with like."""
    has = {}
    for sym, q, b in idx[["sym", "q", "b"]].itertuples(index=False):
        has.setdefault(sym, {}).setdefault(P(q, "Q").ordinal, set()).add(b)
    keep = []
    for sym, q, b in idx[["sym", "q", "b"]].itertuples(index=False):
        h, o = has[sym], P(q, "Q").ordinal
        keep.append(b == "C" or "C" not in h[o] or any(o - k in h and "C" not in h[o - k] for k in range(4, 8)))
    return idx[keep]


def update_index(s):
    cols = ["q", "sym", "b", "file", "filed", "m", "st", "tries"]
    idx = load_table("indco_filings", pd.DataFrame(columns=cols), dtype={"sym": str, "st": str}, keep_default_na=False, na_values=[""])
    idx["st"] = idx["st"].fillna("")
    before, fresh, n_new = set(idx["file"]), [], 0
    if not (idx["q"] < NEW_FROM).any():                 # the old feed is closed: listed once
        for m in pd.period_range(OLD_FROM, OLD_TO, freq="M"):
            set_status(AGENT, task=f"Listing results filed in {m.strftime('%b %Y')}")
            fresh += [r for r in rows_old(api(s, f"corporates-financial-results?index=equities&period=Quarterly&from_date={m.start_time:%d-%m-%Y}&to_date={m.end_time:%d-%m-%Y}"))
                      if FIRST_Q <= r["q"] < NEW_FROM]
            time.sleep(0.5)
        if len(fresh) < 40000:
            raise RuntimeError(f"NSE's old results feed listed only {len(fresh)} filings; expected over 40,000")
    now_q = P(pd.Timestamp.today(), "Q")
    for q in pd.period_range(NEW_FROM, now_q - 1, freq="Q"):   # a quarter still running has no results yet, and NSE answers an empty body for it
        if (idx["q"] == str(q)).any() and q < now_q - 3:
            continue
        set_status(AGENT, task=f"Listing results for {q}")
        got, pg = [], 1
        while True:
            j = api(s, f"integrated-filing-results?index=equities&type=Integrated%20Filing-%20Financials&period_ended={q.end_time:%d-%b-%Y}&page={pg}&size=5000")
            d = rows_new(j)
            got += d
            if len(j.get("data") or []) < 5000 or pg >= 5:
                break
            pg += 1
        fresh += [r for r in got if r["q"] == str(q)]
        time.sleep(0.5)
    if fresh:
        f = pd.DataFrame(fresh).sort_values("filed").drop_duplicates(["q", "sym", "b"], keep="last")   # the latest version of each filing
        f["st"], f["tries"] = "", 0
        old = idx.set_index(["q", "sym", "b"])["file"] if len(idx) else pd.Series(dtype=object)
        key = pd.MultiIndex.from_frame(f[["q", "sym", "b"]])
        changed = old.reindex(key).values != f["file"].values if len(old) else np.ones(len(f), bool)
        f = f[changed]
        idx = need(pd.concat([idx, f], ignore_index=True).drop_duplicates(["q", "sym", "b"], keep="last"))
    idx = idx.sort_values(["q", "sym", "b"]).reset_index(drop=True)[cols]
    idx["tries"] = idx["tries"].fillna(0).astype(int)
    n_new = len(set(idx["file"]) - before)
    save_table("indco_filings", idx)
    return idx, n_new


# ---------------- one filing ----------------
FACT = re.compile(r"<[\w-]+:(\w+)\b[^>]*?contextRef=\"(OneD|FourD|OneI)\"[^>]*>([^<]*)<")


def parse(txt, fn, q, m_listed):
    d = {}
    for n, c, v in FACT.findall(txt):
        d.setdefault((n, c), v.strip())
    if not d:
        return None

    def g(c, *names):
        for n in names:
            try:
                return float(d[(n, c)])
            except (KeyError, ValueError):
                pass
        return np.nan

    def nz(*v):                                            # first value that is present and not zero, else zero/NaN
        v = [x for x in v if not np.isnan(x)]
        return next((x for x in v if x != 0), v[0] if v else np.nan)

    def add(*v):
        v = [x for x in v if not np.isnan(x)]
        return sum(v) if v else np.nan
    fam, D, I = family(fn), "OneD", "OneI"
    r = {"fam": fam}
    a, b = d.get(("DateOfStartOfReportingPeriod", D)), d.get(("DateOfEndOfReportingPeriod", D))
    if not (a and b):
        x = re.search(r'context id="OneD".*?startDate>([\d-]+)<.*?endDate>([\d-]+)<', txt, re.S)
        a, b = x.groups() if x else (None, None)
    try:
        r["m"] = round((pd.Timestamp(b) - pd.Timestamp(a)).days / 30.4) if a and b else m_listed
    except Exception:
        r["m"] = m_listed
    if fam == "BANKING":
        r["rev"] = g(D, "InterestEarned")
        r["oi"], r["emp"], r["fin"] = g(D, "OtherIncome"), g(D, "EmployeesCost"), g(D, "InterestExpended")
        r["pat"] = nz(g(D, "ProfitLossAfterTaxesMinorityInterestAndShareOfProfitLossOfAssociates"), g(D, "ProfitLossForThePeriod"))
        r["pbe"] = g(D, "OperatingProfitBeforeProvisionAndContingencies")            # banks: operating profit before provisions
        gap = g(D, "ProfitLossFromOrdinaryActivitiesBeforeTax") - (r["pbe"] - g(D, "ProvisionsOtherThanTaxAndContingencies"))
        own = abs(g(D, "ExceptionalItems"))
        r["exc"] = gap if own > 0 and abs(abs(gap) - own) <= 0.1 * own else 0.0
        r["equity"] = add(g(I, "Capital"), g(I, "ReservesAndSurplus"))
        r["eps"] = g(D, "BasicEarningsPerShareAfterExtraordinaryItems", "BasicEarningsPerShareBeforeExtraordinaryItems")
    elif fam == "INS":
        r["rev"] = g(D, "GrossPremiumIncome", "GrossPremiumsWritten", "InsuranceRevenue")
        r["emp"] = g(D, "EmployeesRemunerationAndWelfareExpenses")
        r["pat"] = nz(g(D, "ProfitOrLossAttributableToOwnersOfParent"), g(D, "ProfitLossForPeriod"), g(D, "ProfitLossAfterTaxAndExtraordinaryItems"),
                      g(D, "ProfitLossAfterTax"))
        r["equity"] = nz(g(I, "Equity"), add(g(I, "PaidUpEquityShareCapital", "PaidUpEquityCapital"),
                                             g(D, "ReservesAndSurplusExcludingRevaluationReserve")))
        r["eps"] = g(D, "BasicAndDilutedEPSAfterExtraordinaryItemsNetOfTaxExpenseForThePeriodNotToBeAnnualized")
    else:
        r["rev"], r["oi"] = g(D, "RevenueFromOperations"), g(D, "OtherIncome")
        r["emp"], r["fin"] = g(D, "EmployeeBenefitExpense"), g(D, "FinanceCosts")
        r["dep"] = g(D, "DepreciationDepletionAndAmortisationExpense", "DepreciationAndAmortisationExpense")
        r["pbe"] = g(D, "ProfitBeforeExceptionalItemsAndTax", "ProfitBeforeExceptionalAndExtraordinaryItemsAndTax", "ProfitBeforeTax")
        # exceptional items: signs vary between filers, so take profit after minus profit before, and only when the filing's own figure agrees
        gap = g(D, "ProfitBeforeTax") - r["pbe"]
        own = abs(add(g(D, "ExceptionalItemsBeforeTax", "ExceptionalItems"), g(D, "ExtraordinaryItems")))
        r["exc"] = gap if own > 0 and r["pbe"] != 0 and abs(abs(gap) - own) <= 0.1 * own else 0.0
        r["disc"] = g(D, "ProfitLossFromDiscontinuedOperationsAfterTax", "ProfitLossFromDiscontinuingOperationAfterTax")
        r["pat"] = nz(g(D, "ProfitOrLossAttributableToOwnersOfParent"), g(D, "ProfitLossForPeriod", "ProfitLossForThePeriod"))
        r["equity"] = nz(g(I, "EquityAttributableToOwnersOfParent"), g(I, "Equity"), g(I, "ShareholdersFunds"))
        r["debt"] = add(g(I, "BorrowingsNoncurrent", "LongTermBorrowings"), g(I, "BorrowingsCurrent", "ShortTermBorrowings"),
                        g(I, "Borrowings"), g(I, "DebtSecurities"), g(I, "SubordinatedLiabilities"))
        r["cash"] = add(g(I, "CashAndCashEquivalents", "CashAndBankBalances"), g(I, "BankBalanceOtherThanCashAndCashEquivalents"))
        r["eps"] = g(D, "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations", "BasicEarningsLossPerShareFromContinuingOperations")
        # cash flow is cumulative from the start of the company's financial year; only April-March companies are used
        fy = d.get(("DateOfStartOfFinancialYear", D), "")
        if fy[5:7] in ("04", "") and q[-1] in "13":
            cf = "FourD" if ("CashFlowsFromUsedInOperatingActivities", "FourD") in d else "OneD"
            r["cfo"] = g(cf, "CashFlowsFromUsedInOperatingActivities")
            r["capex"] = add(*[abs(g(cf, n)) for n in ("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
                                                      "PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities",
                                                      "PurchaseOfIntangibleAssetsUnderDevelopment")])
    r["assets"] = g(I, "Assets")
    pu, fv = g(D, "PaidUpValueOfEquityShareCapital"), g(D, "FaceValueOfEquityShareCapital")
    r["shares"] = pu / fv / 1e7 if fv and not np.isnan(pu) and not np.isnan(fv) else np.nan        # crore shares
    for k in VALS:
        v = r.get(k, np.nan)
        r[k] = v if k in ("eps", "shares") else v / 1e7                                             # rupees -> ₹ crore
        r[k] = round(r[k], 2) if not np.isnan(r[k]) else np.nan
    return r if not np.isnan(r["pat"]) else None


class Pace:
    """Keeps downloads to a steady rate across threads; NSE refuses (403) when asked too fast."""

    def __init__(self, gap):
        self.gap, self.next, self.lock = gap, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            t = max(time.time(), self.next)
            self.next = t + self.gap
        time.sleep(max(0, t - time.time()))


def fetch_all(s, idx):
    fin = load_table("indco_fin", pd.DataFrame(columns=["q", "sym", "b", "fam", "m"] + VALS), dtype={"sym": str}, keep_default_na=False, na_values=[""])
    if len(fin) and any(c not in fin for c in VALS):           # a column was added to the parser: read everything again
        idx.loc[idx["st"] == "ok", ["st", "tries"]] = ["", 0]
        fin = fin.iloc[0:0]
    todo = idx[~idx["st"].isin(["ok", "gone", "bad"]) & (idx["tries"] < 4)].sort_values(["q", "b"], ascending=[False, True])

    pace = Pace(0.16)

    def one(t):
        i, q, fn, m = t
        pace.wait()
        try:
            r = s.get(FILES + fn, timeout=40, headers={"Referer": "https://www.nseindia.com/"})
            if r.status_code == 404:
                return i, "gone", None
            if r.status_code != 200:
                return i, f"http{r.status_code}", None
            rec = parse(r.text, fn, q, m)
            return i, "ok" if rec else "bad", rec
        except Exception as e:
            return i, "err" + type(e).__name__[:12], None
    work = [(i, r.q, r.file, r.m) for i, r in zip(todo.index, todo.itertuples(index=False))]
    recs, codes, n, pauses, k = [], {}, 0, 0, 0
    with ThreadPoolExecutor(3) as ex:
        while k < len(work) and left() > 200:
            batch = work[k:k + 60]
            if (k // 60) % 10 == 0:
                set_status(AGENT, task=f"Reading results filings for {batch[0][1]} — {len(work) - k:,} to go")
            refused = []
            for t, (i, st, rec) in zip(batch, ex.map(one, batch)):
                codes[st] = codes.get(st, 0) + 1
                idx.at[i, "st"], idx.at[i, "tries"] = st, int(idx.at[i, "tries"]) + (0 if st.startswith("http") else 1)
                n += 1
                if rec:
                    rec.update(q=idx.at[i, "q"], sym=idx.at[i, "sym"], b=idx.at[i, "b"])
                    recs.append(rec)
                elif st.startswith("http"):
                    refused.append(t)
            k += len(batch)
            if len(refused) > 6:                       # too fast for NSE: wait, slow down, and put the refused ones back in the queue
                pauses += 1
                if pauses > 6 or left() < 500:
                    print("NSE keeps refusing downloads; stopping this run early")
                    break
                pace.gap = min(1.0, pace.gap * 1.4)
                print(f"refused {len(refused)} of {len(batch)} after {n} files; pausing, then one file every {pace.gap:.2f}s")
                work[k:k] = refused
                time.sleep(90 * pauses)
    if recs:
        nd = pd.DataFrame(recs)[["q", "sym", "b", "fam", "m"] + VALS]
        fin = pd.concat([fin, nd], ignore_index=True) if len(fin) else nd
        fin = fin.drop_duplicates(["q", "sym", "b"], keep="last").sort_values(["q", "sym", "b"]).reset_index(drop=True)
        save_table("indco_fin", fin)
    save_table("indco_filings", idx)
    return fin, n, codes


# ---------------- universe + screening ----------------
def universe(s, warnings):
    try:
        g = lambda f: pd.read_csv(StringIO(s.get(LISTS + f, timeout=40).text))
        tm, n5, n50 = g("ind_niftytotalmarket_list.csv"), g("ind_nifty500list.csv"), g("ind_nifty50list.csv")
        u = tm[["Symbol", "Industry"]].rename(columns={"Symbol": "sym", "Industry": "industry"})
        u["n500"], u["n50"] = u["sym"].isin(n5["Symbol"]).astype(int), u["sym"].isin(n50["Symbol"]).astype(int)
        if len(u) < 600 or u["n500"].sum() < 450:
            raise RuntimeError("index lists look short")
        save_table("indco_universe", u)
        return u
    except Exception as e:
        warnings.append(f"Index lists: {type(e).__name__}: {e}"[:140] + "; using the stored copy")
        return load_table("indco_universe", pd.DataFrame(columns=["sym", "industry", "n500", "n50"]))


def screen(fin):
    """Drop filings that aren't one quarter long, or that are out of line with the company's own history (unit errors)."""
    f = fin.copy()
    f["o"] = [P(q, "Q").ordinal for q in f["q"]]
    f["why"] = ""
    f.loc[f["m"].notna() & (f["m"] != 3), "why"] = "covers " + f["m"].fillna(0).astype(int).astype(str) + " months"
    for i in f.index[f["why"].str.startswith("covers")]:       # wrong dates but a quarter's worth of revenue: keep
        n = f[(f["sym"] == f.at[i, "sym"]) & (f["b"] == f.at[i, "b"]) & (f["why"] == "") & ((f["o"] - f.at[i, "o"]).abs() <= 4)]["rev"]
        if len(n) >= 2 and n.median() > 5 and 0.5 < f.at[i, "rev"] / n.median() < 1.5:
            f.at[i, "why"] = ""
    hy = f[f["m"].notna()].groupby("sym")["m"].apply(lambda x: (x == 6).mean() >= 0.6)      # small companies that report only half-yearly
    f.loc[f["sym"].isin(hy[hy].index) & (f["why"] != "") & ~f["sym"].isin(EXCLUDE_NONFIN), "why"] = "half-yearly filer"
    sh = f[f["shares"] > 0].groupby(["sym", "b"])["shares"].median()

    def eps_agrees(i):                                         # profit matches EPS x the company's usual share count: a real jump, not a unit error
        e, n, m = f.at[i, "eps"], f.at[i, "shares"], sh.get((f.at[i, "sym"], f.at[i, "b"]), np.nan)
        return e != 0 and n > 0 and 0.2 < n / m < 5 and 0.5 < f.at[i, "pat"] / (e * n) < 2
    ok = f["why"] == ""
    for col, floor, times in (("rev", 20, 30), ("assets", 50, 30)):
        base = f[ok & f[col].notna()].sort_values(["sym", "b", "o"])
        for (_, _), g in base.groupby(["sym", "b"], sort=False):
            if len(g) < 5:
                continue
            v = g[col].abs().values
            for k in range(len(v)):
                nb = np.concatenate([v[max(0, k - 4):k], v[k + 1:k + 5]])
                med = np.median(nb)
                if (med > floor and v[k] > 0 and med / v[k] > times and v[k] < floor) or (v[k] > floor and med > 0.05 and v[k] / med > times * 3) \
                        or (med > floor and v[k] / med > times):
                    if col == "rev" and eps_agrees(g.index[k]):
                        continue
                    if col == "rev":
                        f.at[g.index[k], "why"] = f"revenue ₹{v[k]:,.1f} cr against ₹{med:,.1f} cr in nearby quarters"
                    else:                                      # only the balance sheet is off: keep the P&L
                        f.loc[g.index[k], ["assets", "equity", "debt", "cash"]] = np.nan
        ok = f["why"] == ""
    # profit: reject only when it disagrees with the filing's own EPS by 20x and is far outside the company's own range
    e = f[ok & (f["pat"].abs() > 100) & f["eps"].notna() & (f["eps"] != 0) & (f["shares"] > 0)]
    ratio = (e["pat"].abs() / (e["eps"].abs() * e["shares"])).replace([np.inf], np.nan)
    med = f[ok].groupby(["sym", "b"])["pat"].apply(lambda x: x.abs().median())
    for i in ratio[(ratio > 20) | (ratio < 0.05)].index:
        md = med.get((f.at[i, "sym"], f.at[i, "b"]), np.nan)
        if md > 0 and abs(f.at[i, "pat"]) / md > 20:
            f.at[i, "why"] = f"profit ₹{f.at[i, 'pat']:,.0f} cr doesn't match the filing's own EPS"
    # profit must add up from its own parts (associates and tax explain modest gaps, not 20x the company's normal profit)
    parts = f[["pbe", "exc", "disc"]].fillna(0)
    gap = (f["pat"] - parts.sum(axis=1)).abs()
    usual = pd.Series([med.get(k, np.nan) for k in zip(f["sym"], f["b"])], index=f.index)
    odd = (f["why"] == "") & (f["fam"] != "INS") & f["pbe"].notna() & (f["pat"].abs() > 1000) & (f["pat"].abs() > 20 * usual) & (gap > 3 * parts.abs().sum(axis=1) + 100) \
        & (f["pat"].abs() > 20 * f.groupby("sym")["rev"].transform(lambda x: x.abs().max()))
    for i in f.index[odd]:
        f.at[i, "why"] = f"profit ₹{f.at[i, 'pat']:,.0f} cr doesn't add up from the filing's own lines"
    # companies with next to no business can't have thousands of crores of loss or balance sheet: unit errors
    tiny = f.groupby("sym")["rev"].transform(lambda x: x.abs().max()).fillna(0) < 5
    f.loc[tiny & (f["why"] == "") & (f["pbe"].abs() > 1000), "why"] = "loss out of all proportion to a company with no revenue"
    big = tiny & ~f["fam"].isin(FIN_FAM) & ((f[["assets", "equity", "debt", "cash", "cfo", "capex"]].abs() > 5000).any(axis=1))
    f.loc[big, ["assets", "equity", "debt", "cash", "cfo", "capex"]] = np.nan
    # the same results filed under a second symbol (DVR shares): keep the symbol with the most recent filings
    d = f[(f["why"] == "") & (f["rev"] > 10) & (f["pat"] != 0)]
    d = d.assign(end=d.groupby("sym")["o"].transform("max"), n=d.groupby("sym")["o"].transform("size")).sort_values(["end", "n", "sym"], ascending=[False, False, True])
    dup = d[d.duplicated(["q", "b", "rev", "pat", "pbe"], keep="first")]
    f.loc[dup.index, "why"] = "same results as another listed symbol"
    return f


# ---------------- aggregates ----------------
class Panel:
    """Company x quarter tables. Rows are (symbol, basis); C (consolidated) sorts before S, so de-duplicating keeps consolidated."""

    def __init__(self, f, quarters):
        self.q = quarters
        self.f = f
        self.t = {}

    def m(self, col):
        if col not in self.t:
            self.t[col] = self.f.pivot_table(index=["sym", "b"], columns="q", values=col, aggfunc="last").reindex(columns=self.q).sort_index()
        return self.t[col]

    def ttm(self, col, loose=False):
        k = col + ("_l" if loose else "_t")
        if k not in self.t:
            x = self.m(col).T.rolling(4, min_periods=3 if loose else 4)
            self.t[k] = ((x.mean() * 4) if loose else x.sum()).T      # loose: one missing quarter is filled with the other three's average
        return self.t[k]


def one_each(df):
    """One row per company, consolidated first."""
    return df[~df.index.get_level_values(0).duplicated()]


def pick(df, syms):
    return df[df.index.get_level_values(0).isin(syms)] if syms is not None else df


def growth(M, a, b, syms=None, n_min=5):
    """Common-sample growth of the total from column b to column a, %. Returns (growth, companies)."""
    if a not in M or b not in M:
        return np.nan, 0
    x = one_each(pick(M[[b, a]].dropna(), syms))
    if len(x) < n_min or x[b].sum() <= 0:
        return np.nan, len(x)
    return (x[a].sum() / x[b].sum() - 1) * 100, len(x)


def ratio(N, D, q, syms=None, n_min=20):
    if q not in N or q not in D:
        return np.nan
    x = one_each(pick(pd.concat([N[q], D[q]], axis=1, keys=["n", "d"]).dropna(), syms))
    return x["n"].sum() / x["d"].sum() * 100 if len(x) >= n_min and x["d"].sum() > 0 else np.nan


def table(name):
    p = DATA / "series" / f"{name}.json"
    if not p.exists():
        return pd.DataFrame()
    j = json.loads(p.read_text())
    return pd.DataFrame(j["rows"], columns=j["columns"])


def gdp_ttm():
    g = table("india_gdp_quarterly")
    if not len(g) or "nominal_gdp_cr" not in g:
        return pd.Series(dtype=float)
    x = pd.Series(g["nominal_gdp_cr"].values, index=g["quarter"], dtype=float).dropna()
    x = x[~x.index.duplicated(keep="last")].sort_index()
    x.index = pd.PeriodIndex(x.index, freq="Q")
    x = x.reindex(pd.period_range(x.index.min(), x.index.max(), freq="Q")).rolling(4, min_periods=4).sum()
    x.index = x.index.astype(str)
    return x


def back(q, n):
    return str(P(q, "Q") - n)


def build(fin, idx, uni):
    o = {}
    done = idx.assign(d=idx["st"].isin(["ok", "gone", "bad"]) | (idx["tries"] >= 4)).groupby("q")["d"].agg(["mean", "size"])
    # the season is on for the latest quarter until most of the previous quarter's filers have reported
    full = [q for q in done.index if done.at[q, "mean"] >= MIN_DONE]
    if full:                                       # same quarter last year is the yardstick: small companies file only for March and September
        ref = back(full[-1], 4)
        if ref in done.index and done.at[full[-1], "size"] < 0.9 * done.at[ref, "size"]:
            full = full[:-1]
    if not full:
        return o, None, []
    quarters = [str(x) for x in pd.period_range(min(full), max(full), freq="Q")]
    f = screen(fin[fin["q"].isin(full)])
    bad = f[f["why"] != ""]
    f = f[f["why"] == ""].copy()
    f["ebitda"] = f["pbe"] + f["fin"].fillna(0) + f["dep"].fillna(0) - f["oi"].fillna(0)
    f["ebit"] = f["pbe"] + f["fin"].fillna(0)
    f["patx"] = f["pat"] - f["exc"].fillna(0) - f["disc"].fillna(0)
    ind = dict(zip(uni["sym"], uni["industry"]))
    fins = set(f.loc[f["fam"].isin(FIN_FAM), "sym"]) | {k for k, v in ind.items() if v == "Financial Services"}
    allc = set(f["sym"])
    nonfin = allc - fins - set(EXCLUDE_NONFIN)
    n500 = set(uni.loc[uni["n500"] == 1, "sym"])
    n50 = set(uni.loc[uni["n50"] == 1, "sym"])
    pn = Panel(f, quarters)
    pf = Panel(f[f["sym"].isin(nonfin)], quarters)               # non-financials only
    last = quarters[-1]
    gdp = gdp_ttm()
    gdp_g = ((gdp / gdp.shift(4) - 1) * 100) if len(gdp) else pd.Series(dtype=float)
    banks = set(f.loc[f["fam"] == "BANKING", "sym"])
    mc = load_table("own_mcap", pd.DataFrame(columns=["month", "symbol", "mcap_cr"]))
    mcq = {str(P(m, "M").asfreq("Q")): g.drop_duplicates("symbol").set_index("symbol")["mcap_cr"] for m, g in mc.groupby("month") if P(m, "M").month % 3 == 0}

    # ---- India Inc., quarterly
    rows = []
    for q in quarters:
        y, r = back(q, 4), {"quarter": q}
        r["revenue_yoy_pct"], r["companies_growth"] = growth(pf.m("rev"), q, y, n_min=300)
        r["pat_yoy_pct"], _ = growth(pn.m("pat"), q, y, n_min=300)
        r["pat_ex_oneoffs_yoy_pct"], _ = growth(pn.m("patx"), q, y, n_min=300)
        r["pat_nonfin_yoy_pct"], _ = growth(pf.m("pat"), q, y, n_min=300)
        r["pat_nonfin_ex_oneoffs_yoy_pct"], _ = growth(pf.m("patx"), q, y, n_min=300)
        r["bank_operating_profit_yoy_pct"], _ = growth(pn.m("pbe"), q, y, banks, n_min=15)
        r["ebitda_nonfin_yoy_pct"], _ = growth(pf.m("ebitda"), q, y, n_min=300)
        r["wage_bill_yoy_pct"], _ = growth(pn.m("emp"), q, y, n_min=300)
        r["n500_revenue_yoy_pct"], _ = growth(pf.m("rev"), q, y, n500, n_min=150)
        r["n500_pat_yoy_pct"], _ = growth(pn.m("pat"), q, y, n500, n_min=150)
        r["n500_wage_bill_yoy_pct"], _ = growth(pn.m("emp"), q, y, n500, n_min=150)
        r["pat_margin_nonfin_pct"] = ratio(pf.m("pat"), pf.m("rev"), q)
        r["ebitda_margin_nonfin_pct"] = ratio(pf.m("ebitda"), pf.m("rev"), q)
        r["n500_pat_margin_nonfin_pct"] = ratio(pf.m("pat"), pf.m("rev"), q, n500)
        x = one_each(pd.concat([pf.m("ebitda")[q], pf.m("rev")[q]], axis=1, keys=["e", "r"]).dropna())
        x = x[x["r"] > 25]
        r["median_operating_margin_pct"] = (x["e"] / x["r"]).median() * 100 if len(x) > 100 else np.nan
        r["ttm_revenue_growth_pct"], _ = growth(pf.ttm("rev"), q, y, n_min=300)
        r["ttm_pat_growth_pct"], r["companies_ttm"] = growth(pn.ttm("pat"), q, y, n_min=300)
        r["ttm_pat_ex_oneoffs_growth_pct"], _ = growth(pn.ttm("patx"), q, y, n_min=300)
        r["ttm_pat_margin_nonfin_pct"] = ratio(pf.ttm("pat"), pf.ttm("rev"), q)
        lv = one_each(pn.ttm("pat", loose=True)[[q]].dropna())[q]
        if len(lv) > 800 and q >= "2020Q1":                      # quarterly consolidated results became standard only from Apr-2019
            r["ttm_pat_lakh_cr"] = lv.sum() / 1e5
            r["profit_to_gdp_pct"] = lv.sum() / gdp[q] * 100 if q in gdp.index and not np.isnan(gdp[q]) else np.nan
            lx = one_each(pn.ttm("patx", loose=True)[[q]].dropna())[q]
            r["ttm_oneoffs_lakh_cr"] = (lv.sum() - lx.sum()) / 1e5
            r["profit_to_gdp_ex_oneoffs_pct"] = lx.sum() / gdp[q] * 100 if q in gdp.index and not np.isnan(gdp[q]) else np.nan
            r["top20_profit_share_pct"] = lx.nlargest(20).sum() / lx.sum() * 100
            r["pct_loss_making_firms"] = (lv < 0).mean() * 100
            r["loss_making_firms"] = int((lv < 0).sum())
            z = lv[lv.index.get_level_values(0).isin(n500)]
            r["n500_pct_loss_making"] = (z < 0).mean() * 100
            r["companies"] = len(lv)
            r["n500_bank_pat_share_pct"] = z[z.index.get_level_values(0).isin(banks)].sum() / z.sum() * 100
            w = mcq.get(q)
            if w is not None:
                w = w[w.index.isin(n500)]
                r["n500_bank_mcap_share_pct"] = w[w.index.isin(banks)].sum() / w.sum() * 100
        rows.append(r)
    inc = pd.DataFrame(rows).set_index("quarter")
    if len(gdp):
        inc["ttm_nominal_gdp_growth_pct"] = gdp_g.reindex(inc.index)
        inc["pat_minus_gdp_growth_pp"] = inc["ttm_pat_ex_oneoffs_growth_pct"] - inc["ttm_nominal_gdp_growth_pct"]
    o["inc"] = inc

    # ---- by financial year (four quarters to March), with chained growth
    rows, ri, pi = [], 100.0, 100.0
    for q in [x for x in quarters if x.endswith("Q1")]:
        rg, pg = inc.at[q, "ttm_revenue_growth_pct"], inc.at[q, "ttm_pat_ex_oneoffs_growth_pct"]
        r = {"fy": "FY" + q[2:4], "revenue_growth_pct": rg, "pat_ex_oneoffs_growth_pct": pg, "pat_reported_growth_pct": inc.at[q, "ttm_pat_growth_pct"], "pat_margin_nonfin_pct": inc.at[q, "ttm_pat_margin_nonfin_pct"],
             "profit_to_gdp_pct": inc.at[q, "profit_to_gdp_pct"] if "profit_to_gdp_pct" in inc else np.nan}
        if rows and not np.isnan(rg) and not np.isnan(pg):
            ri, pi = ri * (1 + rg / 100), pi * (1 + pg / 100)
            n = sum(1 for z in rows if z.get("_c")) + 1
            r.update(revenue_index=ri, pat_index=pi, revenue_cagr_since_start_pct=((ri / 100) ** (1 / n) - 1) * 100,
                     pat_cagr_since_start_pct=((pi / 100) ** (1 / n) - 1) * 100, _c=1)
            r["pat_minus_revenue_cagr_pp"] = r["pat_cagr_since_start_pct"] - r["revenue_cagr_since_start_pct"]
        rows.append(r)
    if rows:
        o["fy"] = pd.DataFrame(rows).drop(columns="_c", errors="ignore").set_index("fy").dropna(how="all")

    # ---- multibaggers: trailing-12M profit now vs five years ago
    rows, T = [], pn.ttm("patx")
    for q in quarters:
        b = back(q, 20)
        if b not in T or q not in T:
            continue
        x = one_each(T[[b, q]].dropna())
        x = x[x[b] >= 10]
        if len(x) < 100:
            continue
        k = x[q] / x[b]
        rows.append({"quarter": q, "earnings_3x_firms": int((k >= 3).sum()), "earnings_5x_firms": int((k >= 5).sum()), "firms_compared": len(x),
                     "pct_firms_3x": (k >= 3).mean() * 100, "median_5y_pat_cagr_pct": (np.sign(k.median()) * abs(k.median()) ** 0.2 - 1) * 100})
    if rows:
        o["multi"] = pd.DataFrame(rows).set_index("quarter")

    # ---- sectors
    groups = {"All ex-financials": nonfin, "Financial Services": fins}
    for sec in sorted(set(ind.values()) - {"Financial Services"}):
        groups[sec] = {k for k, v in ind.items() if v == sec} & nonfin
    rows = []
    for q in quarters:
        y = back(q, 4)
        T4 = one_each(T[[y, q]].dropna()) if y in T else pd.DataFrame()
        tot, dlt = (T4[y].sum(), T4[q].sum() - T4[y].sum()) if len(T4) else (np.nan, np.nan)
        for g, syms in groups.items():
            fing = g == "Financial Services"
            pp = pn if fing else pf
            r = {"quarter": q, "index": g}
            r["revenue_yoy_pct"] = np.nan if fing else growth(pp.m("rev"), q, y, syms)[0]
            r["pat_yoy_pct"] = growth(pp.m("patx"), q, y, syms)[0]
            r["wage_bill_yoy_pct"] = growth(pp.m("emp"), q, y, syms)[0]
            if not fing:
                r["ttm_revenue_growth_pct"] = growth(pp.ttm("rev"), q, y, syms)[0]
                r["ttm_revenue_minus_gdp_growth_pp"] = r["ttm_revenue_growth_pct"] - gdp_g.get(q, np.nan)
                r["ttm_ebitda_margin_pct"] = ratio(pp.ttm("ebitda"), pp.ttm("rev"), q, syms, 5)
                r["ttm_pat_margin_pct"] = ratio(pp.ttm("pat"), pp.ttm("rev"), q, syms, 5)
                x = one_each(pick(pd.concat([pp.ttm("ebitda")[q], pp.ttm("rev")[q]], axis=1, keys=["e", "r"]).dropna(), syms))
                x = x[x["r"] > 100]
                r["median_operating_margin_pct"] = (x["e"] / x["r"]).median() * 100 if len(x) >= 5 else np.nan
            if len(T4) and tot > 0:
                z = pick(T4, syms)
                r["pat_growth_contrib_pp"] = (z[q].sum() - z[y].sum()) / tot * 100
                r["share_of_profit_growth_pct"] = (z[q].sum() - z[y].sum()) / dlt * 100 if abs(dlt) > 0.02 * tot else np.nan
                r["share_of_profit_pct"] = z[q].sum() / T4[q].sum() * 100
            g5, n5y = growth(T, q, back(q, 20), syms)
            r["pat_5y_cagr_pct"] = ((1 + g5 / 100) ** 0.2 - 1) * 100 if n5y >= 5 and g5 > -100 else np.nan
            rows.append(r)
    sec = pd.DataFrame(rows)
    if len(sec):
        h = sec.groupby("index")["ttm_ebitda_margin_pct"]
        sec["ebitda_margin_pctile"] = h.transform(lambda x: x.expanding(min_periods=8).apply(lambda v: (v[:-1] < v[-1]).mean() * 100 if not np.isnan(v[-1]) else np.nan, raw=True))
        sec["ebitda_margin_minus_avg_pp"] = sec["ttm_ebitda_margin_pct"] - h.transform(lambda x: x.expanding(min_periods=8).mean())
        o["sector"] = sec
        z = sec[~sec["index"].isin(["All ex-financials", "Financial Services"])].dropna(subset=["ttm_revenue_minus_gdp_growth_pp"])
        inc["pct_sectors_sales_below_gdp"] = z.groupby("quarter")["ttm_revenue_minus_gdp_growth_pp"].apply(lambda x: (x < 0).mean() * 100).reindex(inc.index)

    # ---- balance sheet and cash flow, half-yearly
    rows, srows = [], []

    def ttm_cf(col, q):                     # filings give April-to-date: full year at March; at September add the previous year's second half
        M = pf.m(col)
        if q.endswith("Q1"):
            return M[q]
        a, b = back(q, 2), back(q, 4)
        return M[q] + M[a] - M[b] if a in M and b in M else M[q] * np.nan
    cf = {c: pd.DataFrame({q: ttm_cf(c, q) for q in quarters if q[-1] in "13"}) for c in ("cfo", "capex")}
    for q in [x for x in quarters if x[-1] in "13"]:
        r = {"half_end": q}
        x = one_each(pd.concat([pf.m(c)[q] for c in ("assets", "equity", "debt", "cash")] + [pf.ttm("ebitda")[q], pf.ttm("rev")[q], pf.ttm("pat")[q], pf.ttm("ebit")[q], pf.ttm("fin")[q]],
                               axis=1, keys=["assets", "equity", "debt", "cash", "ebitda", "rev", "pat", "ebit", "fin"]))
        for g, syms in groups.items():
            if g in ("All ex-financials", "Financial Services"):
                continue
            z = pick(x[x["assets"].gt(0) & x["ebitda"].notna()], syms).fillna({"debt": 0, "cash": 0})
            cx = one_each(pick(pd.concat([cf["capex"][q], pf.ttm("rev")[q]], axis=1, keys=["c", "r"]).dropna(), syms))
            if len(z) >= 5 or len(cx) >= 5:
                w = {"half_end": q, "index": g}
                if len(z) >= 5:
                    n = z["debt"].sum() - z["cash"].sum()
                    w.update(companies=len(z), net_debt_cr=n, net_debt_to_ebitda_x=n / z["ebitda"].sum() if z["ebitda"].sum() > 0 else np.nan)
                if len(cx) >= 5:
                    w.update(capex_cr=cx["c"].sum(), capex_to_sales_pct=cx["c"].sum() / cx["r"].sum() * 100, capex_yoy_pct=growth(cf["capex"], q, back(q, 4), syms)[0])
                srows.append(w)
        b = x[x["assets"].gt(0) & x["equity"].notna()].copy()
        if len(b) >= 400:
            b[["debt", "cash"]] = b[["debt", "cash"]].fillna(0)
            nd = b["debt"] - b["cash"]
            r["companies_balance_sheet"] = len(b)
            r["gross_debt_lakh_cr"], r["net_debt_lakh_cr"] = b["debt"].sum() / 1e5, nd.sum() / 1e5
            e = b["ebitda"].notna()
            r["net_debt_to_ebitda_x"] = nd[e].sum() / b.loc[e, "ebitda"].sum()
            r["net_debt_to_equity_x"] = nd.sum() / b["equity"].sum()
            big = b[b["assets"] > 50]
            r["median_debt_to_assets_pct"] = (big["debt"] / big["assets"]).median() * 100
            z = b[b.index.get_level_values(0).isin(n500)]
            r["n500_median_debt_to_assets_pct"] = (z["debt"] / z["assets"]).median() * 100
            r["n500_net_debt_lakh_cr"] = (z["debt"] - z["cash"]).sum() / 1e5
            ze = z[z["ebitda"].notna()]
            r["n500_net_debt_to_ebitda_x"] = (ze["debt"] - ze["cash"]).sum() / ze["ebitda"].sum()
            w = b[b.index.get_level_values(0).isin(n50) & (b["equity"] > 0)]
            r["nifty50_median_net_debt_to_equity_x"] = ((w["debt"] - w["cash"]) / w["equity"]).median()
            v = b[b["rev"].notna()]
            r["asset_turnover_x"] = v["rev"].sum() / v["assets"].sum()
            r["equity_multiplier_x"] = b["assets"].sum() / b["equity"].sum()
            v = b[b["pat"].notna()]
            r["roe_nonfin_pct"] = v["pat"].sum() / v["equity"].sum() * 100
        i = x[x["fin"] > 1].dropna(subset=["ebit"])
        if len(i) >= 400:
            icr = i["ebit"] / i["fin"]
            r["median_interest_cover_x"], r["pct_firms_icr_below_1"] = icr.median(), (icr < 1).mean() * 100
            r["pct_debt_cost_with_icr_below_1"] = i.loc[icr < 1, "fin"].sum() / i["fin"].sum() * 100
        c = one_each(pd.concat([cf["cfo"][q], pf.ttm("rev")[q], cf["capex"][q], pf.ttm("ebitda")[q]], axis=1, keys=["cfo", "rev", "capex", "ebitda"]).dropna())
        if len(c) >= 400:
            r["companies_cash_flow"] = len(c)
            r["cfo_margin_pct"] = c["cfo"].sum() / c["rev"].sum() * 100
            r["cfo_to_ebitda_pct"] = c["cfo"].sum() / c["ebitda"].sum() * 100
            r["capex_lakh_cr"] = c["capex"].sum() / 1e5
            r["capex_to_sales_pct"] = c["capex"].sum() / c["rev"].sum() * 100
            r["capex_yoy_pct"], _ = growth(cf["capex"], q, back(q, 4), None, 400)
            r["n500_capex_yoy_pct"], _ = growth(cf["capex"], q, back(q, 4), n500, 150)
            v = one_each(pd.concat([cf["capex"][q], pf.ttm("dep")[q]], axis=1, keys=["c", "d"]).dropna())
            r["capex_to_depreciation_x"] = v["c"].sum() / v["d"].sum()
            g5, n = growth(cf["capex"], q, back(q, 20))
            r["capex_5y_cagr_pct"] = ((1 + g5 / 100) ** 0.2 - 1) * 100 if n >= 200 else np.nan
            r["capex_5y_cagr_companies"] = n if n >= 200 else np.nan
        if len(r) > 1:
            rows.append(r)
    if rows:
        o["bs"] = pd.DataFrame(rows).set_index("half_end")
    if srows:
        o["bs_sector"] = pd.DataFrame(srows)

    # ---- valuation bands (market cap by company from the Ownership agent, mid-2024 on)
    eq = pn.m("equity").T.ffill(limit=3).T
    rows, snap = [], None
    PE = [(-np.inf, 0, "loss"), (0, 10, "0_10"), (10, 20, "10_20"), (20, 30, "20_30"), (30, 40, "30_40"), (40, 60, "40_60"), (60, np.inf, "over_60")]
    PB = [(-np.inf, 0, "neg"), (0, 3, "0_3"), (3, 6, "3_6"), (6, np.inf, "over_6")]
    for m, g in mc.groupby("month"):
        x = P(m, "M") - 2
        q = str(x.asfreq("Q") if x.month % 3 == 0 else x.asfreq("Q") - 1)
        if q not in T:                                           # results for quarter q are taken as known two months after it ends
            continue
        e = one_each(T[[q]].dropna())[q].droplevel(1)
        k = one_each(eq[[q]].dropna())[q].droplevel(1)
        d = g.drop_duplicates("symbol").set_index("symbol")["mcap_cr"].sort_values(ascending=False).to_frame("mcap")
        d["rank"] = range(1, len(d) + 1)
        d["pat"], d["eq"] = e.reindex(d.index), k.reindex(d.index)
        d = d[d["pat"].notna()]
        d["pe"], d["pb"] = d["mcap"] / d["pat"], d["mcap"] / d["eq"]
        for nm, z in (("Top 500", d[d["rank"] <= 500]), ("Large (1-100)", d[d["rank"] <= 100]), ("SMID (101-500)", d[(d["rank"] > 100) & (d["rank"] <= 500)])):
            if len(z) < 50:
                continue
            r = {"month": m, "index": nm, "companies": len(z), "median_pe_ttm": z.loc[z["pat"] > 0, "pe"].median(), "median_pb": z.loc[z["eq"] > 0, "pb"].median(),
                 "aggregate_pe_ttm": z["mcap"].sum() / z["pat"].sum()}
            lp = np.where(z["pat"] <= 0, -1, z["pe"])
            for a, b, t in PE:
                r[f"pct_pe_{t}"] = ((lp > a) & (lp <= b)).mean() * 100
            y = z[z["eq"].notna()]
            lb = np.where(y["eq"] <= 0, -1, y["pb"])
            for a, b, t in PB:
                r[f"pct_pb_{t}"] = ((lb > a) & (lb <= b)).mean() * 100 if len(y) else np.nan
            rows.append(r)
        snap = (m, d)
    if rows:
        o["bands"] = pd.DataFrame(rows)
        m, d = snap
        d = d[d["eq"] > 0].copy()
        d["roe"] = (d["pat"] / d["eq"] * 100).clip(-100, 200)
        lp = np.where(d["pat"] <= 0, -1, d["pe"])
        nm = {"loss": "Loss-making", "0_10": "0-10x", "10_20": "10-20x", "20_30": "20-30x", "30_40": "30-40x", "40_60": "40-60x", "over_60": "Over 60x"}
        o["band_roe"] = pd.DataFrame([{"month": m, "index": nm[t], "companies": int(((lp > a) & (lp <= b)).sum()), "median_roe_pct": d["roe"][(lp > a) & (lp <= b)].median(),
                                       "average_roe_pct": d["roe"][(lp > a) & (lp <= b)].mean(), "share_of_mcap_pct": d["mcap"][(lp > a) & (lp <= b)].sum() / d["mcap"].sum() * 100}
                                      for a, b, t in PE])

    # ---- market cap to GDP
    c = table("market_cap_concentration_monthly")
    if len(c) and len(gdp.dropna()):
        gd = gdp.dropna()
        rows = []
        for r in c.itertuples(index=False):
            q = str(P(r.month, "M").asfreq("Q"))
            known = gd[gd.index <= q]
            if len(known):
                x = r.total_mcap_cr / known.iloc[-1] * 100
                rows.append({"month": r.month, "mcap_to_gdp_pct": x, "large_1_100_pct": x * r.top100_share_pct / 100, "mid_101_250_pct": x * r.rank101_250_share_pct / 100,
                             "small_251_plus_pct": x * r.rank251_plus_share_pct / 100, "gdp_through": known.index[-1]})
        o["mcap_gdp"] = pd.DataFrame(rows).set_index("month")

    # ---- Nifty 50 EPS quality (long history, from the Valuation agent)
    y = table("india_co_eps_yearly")
    if len(y):
        y = y[y["period"].str.startswith("CY") & y["month_end"].str.endswith("-12")].sort_values("period")
        e = pd.Series(y["eps_consolidated_basis"].values, index=y["period"].str[2:].astype(int), dtype=float).dropna()
        e = e[e.index < pd.Timestamp.today().year]
        rows = []
        for nm, n in (("Last 15 years", 15), ("Last 10 years", 10), ("Since 2000", len(e) - 1)):
            w = e.iloc[-(n + 1):]
            if len(w) < n + 1 or n < 5:
                continue
            ch = w.pct_change().dropna() * 100
            rows.append({"through": f"CY{w.index[-1]}", "index": nm, "eps_cagr_pct": ((w.iloc[-1] / w.iloc[0]) ** (1 / n) - 1) * 100, "median_yoy_pct": ch.median(),
                         "down_years": int((ch < 0).sum()), "years": n, "eps_volatility_pct": ch.std(), "max_eps_drawdown_pct": (w / w.cummax() - 1).min() * 100})
        if rows:
            o["eps"] = pd.DataFrame(rows)

    # ---- what was screened out
    n_hy = bad.loc[bad["why"] == "half-yearly filer", "sym"].nunique()
    bad = bad[bad["why"] != "half-yearly filer"]
    b = bad.assign(size=bad["rev"].abs().fillna(0)).sort_values(["q", "size"], ascending=[False, False])
    s1 = b[["q", "sym", "b", "rev", "pat", "why"]].head(300).rename(columns={"q": "quarter", "sym": "symbol", "b": "basis", "rev": "revenue_cr", "pat": "pat_cr", "why": "reason"})
    s1["basis"] = s1["basis"].map({"C": "Consolidated", "S": "Standalone"})
    ex = pd.DataFrame([{"quarter": last, "symbol": k, "basis": "All", "revenue_cr": np.nan, "pat_cr": np.nan, "reason": "Left out of revenue, margin and debt totals — " + v}
                       for k, v in EXCLUDE_NONFIN.items()]
                      + [{"quarter": last, "symbol": f"{n_hy} small companies", "basis": "All", "revenue_cr": np.nan, "pat_cr": np.nan,
                          "reason": "Report only every six months, so they can't be placed in a quarter"}])
    o["screened"] = pd.concat([ex, s1], ignore_index=True)
    return o, last, bad


def per(df, key):
    return df.rename_axis(key).reset_index()


NOTE = ("NSE results filings, all NSE-listed companies that file quarterly. Growth compares only companies that reported in both periods on the same basis. "
        "Consolidated accounts where filed. Revenue, margins, debt and cash flow leave out banks, NBFCs, insurers and Rajesh Exports. "
        "Listed subsidiaries are counted alongside their listed parents. A few large companies whose results don't appear in NSE's feed (e.g. MCX, Abbott India) are missing. ")


def publish(o):
    W = lambda sid, df, title, fr, note="": write_series(sid, df, AGENT, title, fr, NOTE + note)
    if "inc" in o:
        W("india_inc_quarterly", per(o["inc"], "quarter"), "India Inc. — revenue, profit, margins, wages, breadth (quarterly)", "Q",
          "Ex one-offs leaves out exceptional items (as filed, no tax adjustment) and profit from discontinued operations, where demerger gains sit: "
          "Tata Motors' demerger put about ₹80,000 cr into Jul–Sep 2025, and Vodafone Idea's AGR relief about ₹57,500 cr into Jan–Mar 2026. Bank operating profit = before provisions. TTM = trailing four quarters. Profit = net profit attributable to owners. Operating margin leaves out other income. Profit-to-GDP uses MOSPI nominal GDP; "
          "for totals, a company missing one quarter is filled with the average of its other three; totals start in Mar-2020, the first year with quarterly consolidated results. Top-20 share is on profit ex one-offs. n500 = today's Nifty 500, so its history favours past winners. Calendar quarters (2026Q3 = Jul–Sep 2026).")
    if "fy" in o:
        W("india_inc_annual", per(o["fy"], "fy"), "India Inc. — revenue vs profit growth by financial year", "A",
          "Profit growth, index and CAGR leave out one-offs; reported growth is alongside. Growth indices chain each year's common-sample growth; the CAGR starts from the first year shown. Filings start in 2018, so earlier cycles aren't covered.")
    if "multi" in o:
        W("india_earnings_multibaggers", per(o["multi"], "quarter"), "Companies whose earnings multiplied over five years", "Q",
          "Trailing 12M profit ex one-offs vs five years earlier, companies with at least ₹10 cr of profit in the base year. Delisted companies drop out, which flatters the count.")
    if "sector" in o:
        W("india_inc_sectors_quarterly", o["sector"], "India Inc. by sector — growth, margins, share of profit growth (quarterly)", "Q",
          "Profit growth and contribution leave out one-offs. NSE's sector for each Nifty Total Market company (about 750); other companies count only in the totals. Margin percentile is against the sector's own history since 2018. "
          "Contribution = the sector's change in TTM profit ÷ last year's total profit.")
    if "bs" in o:
        W("india_inc_balance_halfyearly", per(o["bs"], "half_end"), "India Inc. ex-financials — debt, interest cover, cash flow, capex (half-yearly)", "H",
          "March and September ends (Q1 = March). NSE filings carry balance sheets from about FY23 and cash flows from Sep-2020. Net debt = borrowings − cash and bank balances; lease liabilities aren't included. Groups that own lenders (Grasim, L&T, M&M, Bajaj Auto) carry those borrowings too, which lifts debt and debt ratios. "
          "Capex = purchase of fixed and intangible assets. Interest cover = (profit before exceptionals and tax + finance cost) ÷ finance cost, companies paying over ₹1 cr of interest a year.")
    if "bs_sector" in o:
        W("india_inc_sector_balance_halfyearly", o["bs_sector"], "Net debt and capex by sector, ex-financials (half-yearly)", "H",
          "NSE's sectors, Nifty Total Market companies. Trailing 12M EBITDA and capex; March and September ends. Groups that own lenders carry those borrowings: Grasim lifts Construction Materials, L&T Construction, M&M and Bajaj Auto the auto sector.")
    if "bands" in o:
        W("india_pe_bands_monthly", o["bands"], "How stocks are spread across P/E and P/B bands (monthly)", "M",
          "Top 500 by market cap that month (NSE market-cap file, from mid-2024). TTM profit (ex one-offs) is taken as known two months after the quarter ends. Median P/E leaves out loss-makers.")
    if "band_roe" in o:
        W("india_pe_band_roe", o["band_roe"], "ROE by P/E band — all NSE companies, latest month", "M", "ROE = TTM profit ÷ latest net worth, capped at −100% to 200% for the average.")
    if "mcap_gdp" in o:
        W("india_mcap_to_gdp_monthly", per(o["mcap_gdp"], "month"), "India market cap to GDP, by size bucket (monthly)", "M", "NSE total market cap ÷ trailing four-quarter nominal GDP (latest published).")
    if "eps" in o:
        write_series("india_co_eps_quality", o["eps"], AGENT, "Nifty 50 EPS — long-run quality stats", "A",
                     "Calendar-year-end trailing EPS on a consolidated basis (NSE P/E and close, Valuation agent): CAGR, median growth, down years, volatility, worst fall from a peak.")
    if "screened" in o:
        write_series("india_co_screened", o["screened"], AGENT, "Results filings left out of the totals, and why", "Q",
                     "Filings that cover more than a quarter or carry an apparent unit error. Largest first within each quarter, up to 300 rows. Figures as filed.")


def main():
    s = session(retries=2)
    warnings, ev = [], []
    uni = universe(s, warnings)
    idx, n_new = update_index(s)
    fin, n, codes = fetch_all(s, idx)
    set_status(AGENT, task="Adding up India Inc.")
    prev = table("india_inc_quarterly")
    o, last, bad = build(fin, idx, uni)
    publish(o)
    todo = int((~idx["st"].isin(["ok", "gone", "bad"]) & (idx["tries"] < 4)).sum())
    lost = idx[idx["st"].isin(["gone", "bad"]) | ((idx["tries"] >= 4) & (idx["st"] != "ok"))]
    if todo:
        pend = idx.loc[~idx["st"].isin(["ok", "gone", "bad"]) & (idx["tries"] < 4), "q"]
        warnings.append(f"Backfill in progress: {todo:,} filings queued ({pend.min()} to {pend.max()})")
    if len(lost):
        warnings.append(f"{len(lost):,} of {len(idx):,} listed filings are missing from NSE's archive or unreadable")
    odd = {k: v for k, v in codes.items() if k not in ("ok", "gone", "bad")}
    if codes.get("ok", 0) + codes.get("gone", 0) + codes.get("bad", 0) < sum(odd.values()):
        warnings.append("NSE refused many downloads: " + ", ".join(f"{k} {v}" for k, v in sorted(odd.items(), key=lambda x: -x[1])[:3]))
        if codes.get("ok", 0) == 0 and n >= 50:
            raise RuntimeError(f"No results filing could be read: {odd}")
    if last and "inc" in o:
        r = o["inc"].loc[last]
        if (not len(prev) or prev["quarter"].iloc[-1] != last) and not np.isnan(r["pat_yoy_pct"]):
            ev.append({"kind": "data", "text": f"India Inc. {last}: profit {r['pat_yoy_pct']:+.1f}% YoY ({r['pat_ex_oneoffs_yoy_pct']:+.1f}% ex one-offs), revenue ex-financials {r['revenue_yoy_pct']:+.1f}% ({int(r['companies_growth']):,} companies)."})
    return {"rows": int(codes.get("ok", 0)), "message": f"{codes.get('ok', 0):,} filings read" + (f", {todo:,} queued" if todo else "") + f"; {n_new:,} new listed; {len(bad):,} screened out",
            "data_through": last, "events": ev, "warnings": warnings}


if __name__ == "__main__":
    sys.exit(run_agent(AGENT, main))
