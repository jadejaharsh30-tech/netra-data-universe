"""Global & EM Equities agent.

Sources (all reachable from GitHub runners):
  * MSCI public index-level service (app2.msci.com getLevelDataForGraph): World, ACWI, EM and country indices, month-end, from 1997,
    USD price, USD gross and local-currency gross. Country codes follow MSCI's '9 + ISO numeric + 00' pattern; every country code is
    checked against FRED exchange rates (the local/USD index ratio must move with that country's currency) before it is published.
  * Shiller data (shillerdata.com ie_data.xls): S&P 500 price, earnings, CAPE, 10Y yield
  * Ken French data library: US, developed and EM factor returns (value, profitability/quality, momentum, size)
  * NY Fed GSCPI; OECD composite leading indicators (SDMX API)
  * FRED API: Fed / ECB / BoJ balance sheets, US consumer credit, durable PCE, saving rate, Cass freight, Treasury General Account, FX rates
"""
import io
import re
import sys
import time
import zipfile

import numpy as np
import pandas as pd

from .common import run_agent, session, write_series, set_status, load_table, save_table
from .fredlib import refresh, load

AGENT = "global_eq"
MSCI = ("https://app2.msci.com/products/service/index/indexmaster/getLevelDataForGraph?currency_symbol={ccy}&index_variant={var}"
        "&start_date={s}&end_date={e}&data_frequency=END_OF_MONTH&index_codes={code}")
# name: (MSCI code, ISO currency, OECD share-price index on FRED used to verify the code)
COUNTRIES = {
    "India": (935600, "INR", "SPASTT01INM661N"), "China": (302400, "CNY", "SPASTT01CNM661N"), "Korea": (941000, "KRW", "SPASTT01KRM661N"),
    "Brazil": (907600, "BRL", "SPASTT01BRM661N"), "South Africa": (971000, "ZAR", "SPASTT01ZAM661N"), "Mexico": (948400, "MXN", "SPASTT01MXM661N"),
    "Indonesia": (936000, "IDR", "SPASTT01IDM661N"), "Poland": (961600, "PLN", "SPASTT01PLM661N"), "Turkey": (979200, "TRY", "SPASTT01TRM661N"),
    "Chile": (915200, "CLP", "SPASTT01CLM661N"), "USA": (984000, "USD", "SPASTT01USM661N"), "Japan": (939200, "JPY", "SPASTT01JPM661N"),
    "UK": (982600, "GBP", "SPASTT01GBM661N"), "France": (925000, "EUR", "SPASTT01FRM661N"), "Germany": (927600, "EUR", "SPASTT01DEM661N"),
    "Italy": (938000, "EUR", "SPASTT01ITM661N"), "Spain": (972400, "EUR", "SPASTT01ESM661N"), "Netherlands": (952800, "EUR", "SPASTT01NLM661N"),
    "Canada": (912400, "CAD", "SPASTT01CAM661N"), "Australia": (903600, "AUD", "SPASTT01AUM661N"), "Switzerland": (975600, "CHF", "SPASTT01CHM661N"),
    "Sweden": (975200, "SEK", "SPASTT01SEM661N"),
}
# Taiwan and Hong Kong have no OECD share-price index to verify a code against, so they are left out.
AGGREGATES = {"World": 990100, "ACWI": 892400, "EM": 891800}
EM_SET = ["India", "China", "Korea", "Brazil", "South Africa", "Mexico", "Indonesia", "Poland", "Turkey", "Chile"]
CHECK_IDS = sorted({v[2] for v in COUNTRIES.values()})
FRED_IDS = ["WALCL", "ECBASSETSW", "JPNASSETS", "TOTALSL", "PCEDG", "PSAVERT", "FRGSHPUSM649NCIS", "WTREGEN", "DEXUSEU", "DEXJPUS"]
FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FRENCH_FILES = {"us": ("F-F_Research_Data_5_Factors_2x3_CSV.zip", "F-F_Momentum_Factor_CSV.zip"),
                "developed": ("Developed_5_Factors_CSV.zip", "Developed_Mom_Factor_CSV.zip"),
                "em": ("Emerging_5_Factors_CSV.zip", "Emerging_MOM_Factor_CSV.zip")}
CLI_AREAS = ["G20", "G7", "USA", "CHN", "IND", "JPN", "DEU", "GBR", "KOR", "BRA", "IDN", "MEX", "TUR", "ZAF", "A5M"]


# ---------------- MSCI ----------------
def msci_series(s, code, ccy, var):
    """Month-end levels from 1997 (MSCI's floor). Long ranges are split into 5-year calls."""
    out = {}
    start, end = pd.Timestamp("1997-01-01"), pd.Timestamp.today()
    cur = start
    while cur <= end:
        nxt = min(cur + pd.DateOffset(years=5) - pd.Timedelta(days=1), end)
        url = MSCI.format(ccy=ccy, var=var, s=cur.strftime("%Y%m%d"), e=nxt.strftime("%Y%m%d"), code=code)
        for attempt in range(3):
            try:
                j = s.get(url, timeout=40).json()
                for x in (j.get("indexes", {}) or {}).get("INDEX_LEVELS", []) or []:
                    out[pd.Timestamp(str(x["calc_date"]))] = float(x["level_eod"])
                break
            except Exception as e:
                print("MSCI", code, ccy, var, cur.date(), e); time.sleep(3 * (attempt + 1))
        cur = nxt + pd.Timedelta(days=1)
        time.sleep(0.3)
    sr = pd.Series(out, dtype=float).sort_index()
    if len(sr):
        sr = sr.groupby(sr.index.to_period("M")).last()
    return sr


def fx_monthly(sid):
    try:
        x = load(sid)
    except Exception:
        return pd.Series(dtype=float)
    return x.groupby(x.index.to_period("M")).mean()


def validate(name, loc):
    """An MSCI country index in local currency must move with that country's OECD share-price index (FRED, monthly average).
    3-month log changes, correlation >= 0.75 over the overlap; a code for another market fails."""
    code, ccy, chk = COUNTRIES[name]
    try:
        o = load(chk)
    except Exception:
        return False, f"no OECD series {chk}"
    o = o.groupby(o.index.to_period("M")).mean()
    mlocal = loc.rolling(2).mean()                          # month-end levels, smoothed toward a monthly average
    j = pd.concat([np.log(mlocal).diff(3), np.log(o).diff(3)], axis=1, keys=["msci", "oecd"]).dropna()
    if len(j) < 36:
        return False, f"only {len(j)} months overlap with {chk}"
    c = j["msci"].corr(j["oecd"])
    return c >= 0.75, f"corr {c:.2f} with {chk} over {len(j)} months"


def msci_all(s, warnings):
    rows, checks = [], []
    for name, code in AGGREGATES.items():
        set_status(AGENT, task=f"MSCI {name}")
        up, ug = msci_series(s, code, "USD", "STRD"), msci_series(s, code, "USD", "GRTR")
        if not len(up):
            warnings.append(f"MSCI {name} ({code}) returned no data")
            continue
        for p in up.index:
            rows.append({"month": str(p), "index": name, "usd_price": up.get(p), "usd_gross": ug.get(p, np.nan), "local_gross": np.nan})
        checks.append({"index": name, "code": code, "status": "ok", "check": "aggregate (well-known code)"})
    for name, (code, ccy, chk) in COUNTRIES.items():
        set_status(AGENT, task=f"MSCI {name}")
        up = msci_series(s, code, "USD", "STRD")
        if not len(up):
            checks.append({"index": name, "code": code, "status": "no data", "check": ""}); continue
        ug = msci_series(s, code, "USD", "GRTR")
        lg = msci_series(s, code, ccy, "GRTR") if ccy != "USD" else ug
        lp = msci_series(s, code, ccy, "STRD") if ccy != "USD" else up
        if not len(lp):
            checks.append({"index": name, "code": code, "status": "no local", "check": ""}); continue
        ok, why = validate(name, lp)
        checks.append({"index": name, "code": code, "status": "ok" if ok else "rejected", "check": why})
        if not ok:
            warnings.append(f"MSCI {name} ({code}) failed the market check ({why}); left out")
            continue
        for p in up.index:
            rows.append({"month": str(p), "index": name, "usd_price": up.get(p), "usd_gross": ug.get(p, np.nan), "local_gross": lg.get(p, np.nan)})
    return pd.DataFrame(rows), pd.DataFrame(checks)


# ---------------- other sources ----------------
def shiller(s):
    h = s.get("https://shillerdata.com/", timeout=40).text
    link = next(iter(re.findall(r'href="([^"]*ie_data\.xls[^"]*)"', h)), None)
    if not link:
        raise RuntimeError("Shiller ie_data.xls link not found on shillerdata.com")
    url = ("https:" + link) if link.startswith("//") else link
    c = s.get(url, timeout=90).content
    d = pd.read_excel(io.BytesIO(c), sheet_name="Data", header=None, engine="xlrd")
    d = d.iloc[8:, :17]
    d = d[pd.to_numeric(d[0], errors="coerce").notna()]
    yr = pd.to_numeric(d[0]).astype(float)
    y = np.floor(yr).astype(int)
    mo = np.rint((yr - y) * 100).astype(int)
    idx = pd.PeriodIndex([f"{a}-{b:02d}" for a, b in zip(y, mo)], freq="M")
    f = lambda k: pd.to_numeric(d[k], errors="coerce").values
    return pd.DataFrame({"sp500": f(1), "dividend": f(2), "eps": f(3), "cpi": f(4), "gs10": f(6), "real_price": f(7), "real_eps": f(10),
                         "cape": f(12), "tr_cape": f(14), "excess_cape_yield": f(16)}, index=idx)


def french_csv(s, fn):
    z = zipfile.ZipFile(io.BytesIO(s.get(FRENCH + fn, timeout=60).content))
    t = z.read(z.namelist()[0]).decode("latin1").splitlines()
    hdr = next(i for i, l in enumerate(t) if re.match(r"^\s*,\s*(Mkt-RF|Mom|WML)", l, re.I) or re.match(r"^\s*,\s*Mom", l))
    cols = [c.strip() for c in t[hdr].split(",")]
    rows = []
    for l in t[hdr + 1:]:
        p = [x.strip() for x in l.split(",")]
        if not p or not re.fullmatch(r"\d{6}", p[0]):
            break
        rows.append(p)
    df = pd.DataFrame(rows, columns=cols[:len(rows[0])])
    df.index = pd.PeriodIndex([f"{x[:4]}-{x[4:]}" for x in df.iloc[:, 0]], freq="M")
    df = df.iloc[:, 1:].apply(pd.to_numeric, errors="coerce").replace(-99.99, np.nan)
    return df


def french(s, warnings):
    out = {}
    for reg, (f5, fm) in FRENCH_FILES.items():
        try:
            a = french_csv(s, f5)
            b = french_csv(s, fm)
            b.columns = ["MOM"]
            out[reg] = a.join(b, how="outer")
        except Exception as e:
            warnings.append(f"Ken French {reg}: {type(e).__name__}: {e}"[:160])
        time.sleep(0.5)
    return out


def gscpi(s):
    c = s.get("https://www.newyorkfed.org/medialibrary/research/interactives/gscpi/downloads/gscpi_data.xlsx", timeout=60).content
    d = list(pd.read_excel(io.BytesIO(c), sheet_name=None, header=None, engine="openpyxl" if c[:2] == b"PK" else "xlrd").values())[0]   # '.xlsx' is really .xls
    d = d[pd.to_datetime(d[0], errors="coerce", format="mixed").notna()]
    return pd.Series(pd.to_numeric(d[1], errors="coerce").values, index=pd.to_datetime(d[0], format="mixed").dt.to_period("M")).dropna()


def oecd_cli(s):
    url = ("https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES@DF_CLI,4.1/" + "+".join(CLI_AREAS) +
           ".M.LI...AA...H?startPeriod=1990-01&format=csvfilewithlabels")
    c = pd.read_csv(io.StringIO(s.get(url, timeout=90).text))
    c = c[["REF_AREA", "TIME_PERIOD", "OBS_VALUE"]]
    w = c.pivot_table(index="TIME_PERIOD", columns="REF_AREA", values="OBS_VALUE", aggfunc="last")
    w.index = pd.PeriodIndex(w.index, freq="M")
    return w.sort_index()


# ---------------- build ----------------
def build(ms, sh, ff, gs, cli, warnings):
    o = {}
    # ---- MSCI country table + relative performance
    if len(ms):
        m = ms.copy()
        m["month"] = pd.PeriodIndex(m["month"], freq="M")
        m = m.sort_values(["index", "month"])
        g = m.groupby("index")
        # The gross (total-return) series starts in Dec-2000. A window uses gross only if both of its ends have it, else the price index at both ends.
        gross12 = g["usd_gross"].transform(lambda x: x / x.shift(12))
        m["return_12m_usd_pct"] = (gross12.fillna(g["usd_price"].transform(lambda x: x / x.shift(12))) - 1) * 100
        m["return_12m_local_pct"] = (g["local_gross"].transform(lambda x: x / x.shift(12)) - 1) * 100
        o["country"] = m[["month", "index", "usd_price", "usd_gross", "local_gross", "return_12m_usd_pct", "return_12m_local_pct"]]
        wg = m.pivot_table(index="month", columns="index", values="usd_gross", aggfunc="last").sort_index()
        wp = m.pivot_table(index="month", columns="index", values="usd_price", aggfunc="last").sort_index()
        wg = wg.reindex(index=wp.index.union(wg.index), columns=wp.columns.union(wg.columns)); wp = wp.reindex_like(wg)
        w = wg.where(wg.notna(), wp)                       # which months and countries exist
        rel = pd.DataFrame(index=w.index)

        def grow(a, b, n):  # growth multiples of a and b over n months, both on the same index type
            ga, gb, pa_, pb_ = (x[c] / x[c].shift(n) for x, c in ((wg, a), (wg, b), (wp, a), (wp, b)))
            both = ga.notna() & gb.notna()
            return ga.where(both, pa_), gb.where(both, pb_)

        def pa(a, b, n):  # annualised return difference over n months, pp
            ga, gb = grow(a, b, n)
            return (ga ** (12 / n) - gb ** (12 / n)) * 100
        if "India" in w and "EM" in w:
            ga, gb = grow("India", "EM", 1)                 # chained month by month, so the switch to gross leaves no jump
            step = ga / gb
            rel["india_vs_em_index"] = step.fillna(1).cumprod().where(step.notna() | (w["India"].notna() & w["EM"].notna())) * 100
            for n, lab in ((12, "12m"), (36, "36m_pa"), (60, "60m_pa"), (120, "120m_pa")):
                rel[f"india_minus_em_{lab}_pp"] = pa("India", "EM", n)
        if "EM" in w and "ACWI" in w:
            rel["em_minus_acwi_12m_pp"] = pa("EM", "ACWI", 12)
            rel["em_minus_acwi_60m_pa_pp"] = pa("EM", "ACWI", 60)
        if "USA" in w and "ACWI" in w:
            rel["usa_minus_acwi_12m_pp"] = pa("USA", "ACWI", 12)
        if "India" in w and "World" in w:
            rel["india_minus_world_12m_pp"] = pa("India", "World", 12)
        o["relative"] = rel.dropna(how="all")
        # ---- winner's curse: calendar-year USD total-return ranks and next year's rank
        cs = [c for c in w.columns if c in COUNTRIES]
        ag, ap = wg[cs].groupby(wg.index.year).last(), wp[cs].groupby(wp.index.year).last()
        yr = ((ag / ag.shift(1)).fillna(ap / ap.shift(1)) - 1) * 100     # gross where both year-ends have it, else price
        this_year = pd.Timestamp.today().year
        yr = yr[yr.index < this_year].dropna(how="all")
        ranks = yr.rank(axis=1, ascending=False)
        recs, summ = [], []
        for y in ranks.index:
            for c in ranks.columns:
                if not np.isnan(ranks.loc[y, c]):
                    nx = ranks.loc[y + 1, c] if y + 1 in ranks.index else np.nan
                    recs.append({"year": int(y), "index": c, "usd_return_pct": yr.loc[y, c], "rank": ranks.loc[y, c], "next_year_rank": nx})
            if y + 1 in ranks.index:
                a, b = ranks.loc[y], ranks.loc[y + 1]
                j = pd.concat([a, b], axis=1).dropna()
                top = a.nsmallest(3).index
                summ.append({"year": int(y), "countries": len(j), "rank_corr_next_year": j.rank().iloc[:, 0].corr(j.rank().iloc[:, 1]),   # Spearman = Pearson on ranks (no scipy on runners)
                             "top3_avg_next_rank": b.reindex(top).mean(), "top3_next_year_return_pct": yr.loc[y + 1].reindex(top).mean(),
                             "all_next_year_return_pct": yr.loc[y + 1].mean()})
        o["ranks"] = pd.DataFrame(recs)
        o["curse"] = pd.DataFrame(summ).set_index("year") if summ else pd.DataFrame()
        # ---- gold in local currency vs local equity (gross), EMs, since 1999
        try:
            import json
            from .common import DATA
            gsj = json.loads((DATA / "series" / "gold_silver_fair_value_monthly.json").read_text())
            gold = pd.Series([r[gsj["columns"].index("gold_usd_oz_wb")] for r in gsj["rows"]], index=pd.PeriodIndex([r[0] for r in gsj["rows"]], freq="M"), dtype=float).dropna()
            lg = m.pivot_table(index="month", columns="index", values="local_gross", aggfunc="last")
            rows = []
            for c in [x for x in EM_SET + ["USA", "Japan", "UK"] if x in lg]:
                fx = (lg[c] / m[m["index"] == c].set_index("month")["usd_gross"]).dropna()   # local per USD (gross/gross)
                gl = (gold.reindex(fx.index) * fx).dropna()
                eq = lg[c].dropna()
                j = pd.concat([gl, eq], axis=1, keys=["gold", "eq"]).dropna()
                j = j[j.index >= pd.Period("1999-01", "M")]
                if len(j) < 60:
                    continue
                n = (j.index[-1] - j.index[0]).n / 12
                gc = ((j["gold"].iloc[-1] / j["gold"].iloc[0]) ** (1 / n) - 1) * 100
                ec = ((j["eq"].iloc[-1] / j["eq"].iloc[0]) ** (1 / n) - 1) * 100
                rows.append({"through": str(j.index[-1]), "index": c, "since": str(j.index[0]), "gold_local_cagr_pct": gc,
                             "equity_local_cagr_pct": ec, "equity_minus_gold_pp": ec - gc})
            if rows:
                o["gold_eq"] = pd.DataFrame(rows)
        except Exception as e:
            warnings.append(f"gold vs equity: {type(e).__name__}: {e}"[:160])
    # ---- US valuation (Shiller)
    if sh is not None and len(sh):
        v = pd.DataFrame(index=sh.index)
        v["sp500"] = sh["sp500"]
        eps = sh["eps"].ffill(limit=6)                    # Shiller's EPS lags price by 2-3 months: carry the last figure forward
        v["eps_trailing"] = eps
        v["pe_trailing"] = sh["sp500"] / eps
        v["cape"] = sh["cape"]
        v["tr_cape"] = sh["tr_cape"]
        v["us_10y_pct"] = sh["gs10"]
        v["earnings_yield_pct"] = 100 / v["pe_trailing"]
        v["ey_minus_10y_pp"] = v["earnings_yield_pct"] - v["us_10y_pct"]
        v["excess_cape_yield_pct"] = sh["excess_cape_yield"] * 100
        e_ok = sh["eps"].dropna()
        p10 = (sh["sp500"] / sh["sp500"].shift(120)) ** (1 / 10) - 1
        e10 = (eps / eps.shift(120)) ** (1 / 10) - 1
        v["price_cagr_10y_pct"] = p10 * 100
        v["eps_cagr_10y_pct"] = e10 * 100
        v["price_minus_eps_10y_cagr_pp"] = (p10 - e10) * 100
        v["cape_pctile_since_1881"] = v["cape"].expanding(min_periods=120).apply(lambda x: (x < x[-1]).mean() * 100, raw=True)
        v["eps_through"] = str(e_ok.index[-1]) if len(e_ok) else None
        o["usval"] = v[v.index >= pd.Period("1900-01", "M")]
    # ---- factors (Ken French)
    if ff:
        f = pd.DataFrame()
        for reg, d in ff.items():
            for col, nm in (("HML", "value"), ("RMW", "quality"), ("MOM", "momentum"), ("SMB", "size"), ("Mkt-RF", "market")):
                if col in d:
                    f[f"{reg}_{nm}_pct"] = d[col]
        f = f.sort_index()
        for c in list(f.columns):
            f[c.replace("_pct", "_12m_pct")] = ((1 + f[c] / 100).rolling(12, min_periods=12).apply(np.prod, raw=True) - 1) * 100
        if "us_value_pct" in f and "us_market_pct" in f:
            f["us_value_corr_market_36m"] = f["us_value_pct"].rolling(36, min_periods=36).corr(f["us_market_pct"])
        if "us_value_pct" in f and "us_quality_pct" in f:
            f["us_value_corr_quality_36m"] = f["us_value_pct"].rolling(36, min_periods=36).corr(f["us_quality_pct"])
        o["factors"] = f
    # ---- global liquidity + cycle (FRED, GSCPI, OECD)
    cyc = pd.DataFrame()
    try:
        fed = load("WALCL"); fed = fed.groupby(fed.index.to_period("M")).last() / 1000                     # $ bn
        ecb = load("ECBASSETSW"); ecb = ecb.groupby(ecb.index.to_period("M")).last() / 1000                # € bn
        boj = load("JPNASSETS"); boj = boj.groupby(boj.index.to_period("M")).last() / 10                   # ¥ bn (100 mn yen units)
        eur = fx_monthly("DEXUSEU"); jpy = fx_monthly("DEXJPUS")
        cyc["fed_bs_usd_bn"] = fed
        cyc["ecb_bs_usd_bn"] = ecb * eur.reindex(ecb.index)
        cyc["boj_bs_usd_bn"] = boj / jpy.reindex(boj.index)
        cyc = cyc.sort_index()
        g3 = cyc[["fed_bs_usd_bn", "ecb_bs_usd_bn", "boj_bs_usd_bn"]].ffill(limit=2)
        cyc["g3_bs_usd_bn"] = g3.sum(axis=1, min_count=3)
        cyc["g3_bs_yoy_pct"] = (cyc["g3_bs_usd_bn"] / cyc["g3_bs_usd_bn"].shift(12) - 1) * 100
        if "relative" in o and len(ms):
            acwi = ms[ms["index"] == "ACWI"].set_index(pd.PeriodIndex(ms[ms["index"] == "ACWI"]["month"], freq="M"))["usd_price"]
            cyc["acwi_usd_yoy_pct"] = (acwi / acwi.shift(12) - 1).reindex(cyc.index) * 100
            cyc["g3_bs_yoy_minus_acwi_pp"] = cyc["g3_bs_yoy_pct"] - cyc["acwi_usd_yoy_pct"]
        for sid, col, how in (("TOTALSL", "consumer_credit_usd_bn", "last"), ("PCEDG", "durable_pce_usd_bn_saar", "last"),
                              ("PSAVERT", "personal_saving_rate_pct", "last"), ("FRGSHPUSM649NCIS", "cass_shipments_index", "last"),
                              ("WTREGEN", "tga_usd_bn", "mean")):
            x = load(sid)
            x = x.groupby(x.index.to_period("M")).last() if how == "last" else x.groupby(x.index.to_period("M")).mean()
            cyc[col] = x.reindex(cyc.index.union(x.index)).reindex(cyc.index) if len(cyc) else x
        cyc["consumer_credit_usd_bn"] = cyc["consumer_credit_usd_bn"] / 1000                                  # FRED: $ mn
        cyc["tga_usd_bn"] = cyc["tga_usd_bn"] / 1000
        cyc["consumer_credit_yoy_pct"] = (cyc["consumer_credit_usd_bn"] / cyc["consumer_credit_usd_bn"].shift(12) - 1) * 100
        cyc["durable_pce_yoy_pct"] = (cyc["durable_pce_usd_bn_saar"] / cyc["durable_pce_usd_bn_saar"].shift(12) - 1) * 100
        cyc["cass_shipments_yoy_pct"] = (cyc["cass_shipments_index"] / cyc["cass_shipments_index"].shift(12) - 1) * 100
    except Exception as e:
        warnings.append(f"FRED liquidity/consumer: {type(e).__name__}: {e}"[:160])
    if gs is not None and len(gs):
        cyc = cyc.reindex(cyc.index.union(gs.index)) if len(cyc) else pd.DataFrame(index=gs.index)
        cyc["gscpi"] = gs
    if cli is not None and len(cli):
        cyc = cyc.reindex(cyc.index.union(cli.index))
        for a in cli.columns:
            cyc[f"oecd_cli_{a.lower()}"] = cli[a]
        if "G20" in cli:
            cyc["oecd_cli_g20_6m_change"] = cli["G20"] - cli["G20"].shift(6)
    if len(cyc):
        o["cycle"] = cyc[cyc.index >= pd.Period("1990-01", "M")].sort_index().dropna(how="all")
    return o


def per(df, key):
    df = df.copy()
    df.index = df.index.astype(str)
    return df.rename_axis(key).reset_index()


def main():
    s = session(retries=2)
    s.headers.update({"Accept": "application/json, text/plain, */*"})
    warnings, ev = [], []
    n_new, fails, _ = refresh(AGENT, s, FRED_IDS)
    if fails:
        warnings += [f"FRED {f}" for f in fails[:4]]
    try:                                    # OECD share-price series used only to verify MSCI codes; a missing one just drops that country
        _, f2, _ = refresh(AGENT, s, CHECK_IDS)
        if f2:
            warnings.append(f"{len(f2)} OECD check series unavailable: " + ", ".join(x.split(":")[0] for x in f2[:6]))
    except Exception as e:
        warnings.append(f"OECD check series: {e}"[:160])
    ms, checks = msci_all(s, warnings)
    if len(ms):
        save_table("global_msci_monthly", ms.sort_values(["index", "month"]))
    else:
        ms = load_table("global_msci_monthly")
        warnings.append("MSCI returned nothing this run; using the stored copy")
    set_status(AGENT, task="Shiller, Ken French, GSCPI, OECD CLI")
    sh = ff = gs = cli = None
    try:
        sh = shiller(s)
    except Exception as e:
        warnings.append(f"Shiller: {type(e).__name__}: {e}"[:160])
    ff = french(s, warnings)
    try:
        gs = gscpi(s)
    except Exception as e:
        warnings.append(f"GSCPI: {type(e).__name__}: {e}"[:160])
    try:
        cli = oecd_cli(s)
    except Exception as e:
        warnings.append(f"OECD CLI: {type(e).__name__}: {e}"[:160])
    set_status(AGENT, task="Computing global tables")
    o = build(ms, sh, ff, gs, cli, warnings)
    if "country" in o:
        write_series("msci_country_monthly", o["country"].assign(month=o["country"]["month"].astype(str)), AGENT,
                     "MSCI World, ACWI, EM and country indices — month-end (MSCI)", "M",
                     "USD price, USD gross (total return) and local-currency gross levels; 12M returns use gross where both ends have it (from Dec-2001), else price. "
                     "Each country code is checked against that country's OECD share-price index (FRED) before publishing — see msci_code_checks. "
                     "Taiwan and Hong Kong have no OECD index to check against, so they are not included.")
    if "relative" in o:
        write_series("msci_relative_monthly", per(o["relative"], "month"), AGENT, "India vs EM, EM vs ACWI — relative performance (MSCI, USD)", "M",
                     "Differences of annualised USD total returns, percentage points. Windows that start before Dec-2000 use price returns, because MSCI's "
                     "total-return levels start then. india_vs_em_index = India ÷ EM, chained monthly, 100 at the start.")
    if "curse" in o and len(o["curse"]):
        write_series("winners_curse_annual", per(o["curse"], "year"), AGENT, "Winner's curse — do last year's top markets stay on top? (MSCI, USD)", "A",
                     "Calendar-year USD total returns of the MSCI country indices that pass the currency check. rank_corr_next_year = Spearman correlation "
                     "of this year's ranks with next year's (near 0: no persistence). top3 = this year's three best markets.")
    if "ranks" in o and len(o["ranks"]):
        write_series("country_ranks_annual", o["ranks"], AGENT, "Country USD return ranks by year (MSCI)", "A", "Rank 1 = best calendar-year USD return (price return to 2000, total return from 2001).")
    if "gold_eq" in o:
        write_series("gold_vs_equity_local", o["gold_eq"], AGENT, "Gold vs local equity since 1999 — in local currency", "A",
                     "Gold (World Bank, US$/oz) converted at the MSCI-implied exchange rate vs the MSCI country gross index in local currency; CAGR %.")
    if "usval" in o:
        write_series("us_equity_valuation_monthly", per(o["usval"], "month"), AGENT, "S&P 500 valuation: P/E, CAPE, ERP, price vs earnings (Shiller)", "M",
                     "Shiller data: trailing 12M reported EPS, carried forward for the 2–3 months it lags price (eps_through), CAPE = price ÷ 10Y average real EPS. ERP = earnings yield − 10Y Treasury. "
                     "Price vs EPS = difference of 10-year CAGRs.")
    if "factors" in o:
        write_series("factor_returns_monthly", per(o["factors"], "month"), AGENT, "Factor returns: value, quality, momentum, size — US, developed, EM (Ken French)", "M",
                     "Monthly long-short returns, %. value = HML (value minus growth), quality = RMW (robust minus weak profitability), momentum = UMD/WML, size = SMB.")
    if "cycle" in o:
        write_series("global_liquidity_cycle_monthly", per(o["cycle"], "month"), AGENT, "G3 central-bank balance sheets, US consumer, freight, GSCPI, OECD CLI — monthly", "M",
                     "Fed + ECB + BoJ total assets in US$ (FRED). US consumer credit, durable PCE, saving rate, Cass shipments, Treasury cash (TGA) from FRED. "
                     "GSCPI from the NY Fed (std. dev. from average). OECD composite leading indicators (amplitude adjusted, 100 = trend).")
    if len(checks):
        write_series("msci_code_checks", checks, AGENT, "MSCI index codes used and their currency checks", "A",
                     "A country index is published only if its local-currency 3-month changes correlate ≥ 0.75 with that country's OECD share-price index (FRED).")
    ok_c = [c for c in checks.to_dict("records") if c["status"] == "ok"] if len(checks) else []
    rej = [c["index"] for c in checks.to_dict("records") if c["status"] == "rejected"] if len(checks) else []
    if "relative" in o and "india_minus_em_12m_pp" in o["relative"] and o["relative"]["india_minus_em_12m_pp"].notna().any():
        r = o["relative"].dropna(subset=["india_minus_em_12m_pp"]).iloc[-1]
        ev.append({"kind": "data", "text": f"India vs MSCI EM (USD): {r['india_minus_em_12m_pp']:+.1f} pp over 12M, {r.get('india_minus_em_36m_pa_pp', np.nan):+.1f} pp a year over 3Y."})
    dt = str(o["relative"].index[-1]) if "relative" in o and len(o["relative"]) else None
    return {"rows": int(len(ms)), "message": f"MSCI {len(ok_c)} indices passed checks" + (f" ({', '.join(rej)} rejected)" if rej else "")
            + f"; FRED {len(FRED_IDS) - len(fails)}/{len(FRED_IDS)}; Shiller {'ok' if sh is not None else 'missing'}",
            "data_through": dt, "events": ev, "warnings": warnings}


if __name__ == "__main__":
    sys.exit(run_agent(AGENT, main))
