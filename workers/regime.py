"""Market Regime agent: size/style/sector relatives, streaks and drawdowns, India VIX, breadth, FII futures positioning,
base-rate tables (forward returns by valuation and by past returns, sector base rates, factor odds, SIP outcomes,
best/worst days, multi-asset CAGRs), volatility composite and a few cross-agent ratios.

Sources: niftyindices (total-return indices, India VIX, 10Y G-sec index), NSE archive (daily price file for breadth,
participant-wise open interest, Nifty 500 / PSE constituents), FRED API (S&P 500, VIX), and other agents' stores
(Valuation P/E, Flows FPI, Commodities gold in rupees, Ownership market caps)."""
import io, json, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import numpy as np, pandas as pd
from .common import STORE, DATA, IST, run_agent, session, write_series, set_status, load_table
from .fredlib import refresh, load, monthly as fm

AGENT = "regime"
NI = "https://www.niftyindices.com/BackPage/"
NIH = {"Referer": "https://www.niftyindices.com/reports/historical-data", "Content-Type": "application/json; charset=UTF-8",
       "X-Requested-With": "XMLHttpRequest"}
TRI_INDICES = ["NIFTY 50", "NIFTY 100", "NIFTY 200", "NIFTY 500", "NIFTY NEXT 50", "NIFTY MIDCAP 100", "NIFTY MIDCAP 150",
               "NIFTY SMALLCAP 100", "NIFTY SMALLCAP 250", "NIFTY MIDSMALLCAP 400", "NIFTY TOP 10 EQUAL WEIGHT",
               "NIFTY AUTO", "NIFTY BANK", "NIFTY PRIVATE BANK", "NIFTY PSU BANK", "NIFTY FINANCIAL SERVICES", "NIFTY FMCG",
               "NIFTY IT", "NIFTY METAL", "NIFTY PHARMA", "NIFTY HEALTHCARE", "NIFTY REALTY", "NIFTY ENERGY", "NIFTY OIL & GAS",
               "NIFTY INFRASTRUCTURE", "NIFTY CONSUMER DURABLES", "NIFTY MEDIA", "NIFTY CPSE", "NIFTY PSE", "NIFTY INDIA DEFENCE",
               "NIFTY200 MOMENTUM 30", "NIFTY200 QUALITY 30", "NIFTY100 LOW VOLATILITY 30", "NIFTY ALPHA 50"]
SECTORS = ["NIFTY AUTO", "NIFTY BANK", "NIFTY PRIVATE BANK", "NIFTY PSU BANK", "NIFTY FINANCIAL SERVICES", "NIFTY FMCG", "NIFTY IT",
           "NIFTY METAL", "NIFTY PHARMA", "NIFTY HEALTHCARE", "NIFTY REALTY", "NIFTY ENERGY", "NIFTY OIL & GAS", "NIFTY INFRASTRUCTURE",
           "NIFTY CONSUMER DURABLES", "NIFTY MEDIA", "NIFTY CPSE", "NIFTY INDIA DEFENCE"]
FACTORS = ["NIFTY200 MOMENTUM 30", "NIFTY200 QUALITY 30", "NIFTY100 LOW VOLATILITY 30", "NIFTY ALPHA 50"]
P = {k: STORE / f"regime_{k}.csv" for k in ("vix", "gsec", "fii_oi")}
PARTS = {"tri": ("regime_tri", lambda d: d.str[:4]), "n500_closes": ("regime_n500_closes", lambda d: d.str[:7])}   # big stores: one file per year / month


def load_store(key):
    if key in PARTS:
        files = sorted((STORE / PARTS[key][0]).glob("*.csv"))
        return pd.concat([pd.read_csv(f) for f in files], ignore_index=True) if files else pd.DataFrame(columns=["date"])
    return pd.read_csv(P[key]) if P[key].exists() else pd.DataFrame(columns=["date"])


def save_store(key, df):
    """Write only partitions whose content changed, so the repo's history grows by the current year/month only."""
    if key not in PARTS:
        df.to_csv(P[key], index=False); return
    folder, part = STORE / PARTS[key][0], PARTS[key][1]
    folder.mkdir(exist_ok=True)
    for k_, g in df.groupby(part(df["date"].astype(str))):
        f = folder / f"{k_}.csv"; txt = g.to_csv(index=False)
        if not f.exists() or f.read_text() != txt:
            f.write_text(txt)
BREADTH_START, OI_START = date(2023, 6, 1), date(2019, 1, 1)
BUDGET_S = 25 * 60


def ni(s, endpoint, name, a, b):
    """niftyindices errors when the end date has no data yet (weekend, holiday, before the evening update): step it back."""
    last = None
    for back in range(0, 6):
        e = b - timedelta(days=back)
        if e < a:
            return []
        body = {"cinfo": "{'name':'%s','startDate':'%s','endDate':'%s','indexName':'%s'}" % (name, f"{a:%d-%b-%Y}", f"{e:%d-%b-%Y}", name)}
        time.sleep(0.4 + back)
        try:
            r = s.post(NI + endpoint, json=body, headers=NIH, timeout=90)
            last = r.status_code
            if r.status_code == 200:
                j = r.json()
                return json.loads(j["d"]) if isinstance(j, dict) and "d" in j else j
        except Exception as ex:
            last = f"{type(ex).__name__}: {str(ex)[:80]}"
    raise RuntimeError(f"niftyindices {endpoint} did not answer for {name} (last response: {last})")


# ---------------- index data ----------------
def update_tri(s):
    have = load_store("tri")
    if have.empty:
        have = pd.DataFrame(columns=["date", "index", "tri"])
    today = datetime.now(IST).date(); rows = 0
    for nm in TRI_INDICES:
        sub = have[have["index"] == nm]
        start = date(1995, 1, 1) if sub.empty else pd.to_datetime(sub["date"]).max().date() - timedelta(days=7)
        set_status(AGENT, task=f"Total-return index: {nm}")
        d = ni(s, "getTotalReturnIndexString", nm, start, today)
        new = pd.DataFrame({"date": [datetime.strptime(x["Date"], "%d %b %Y").strftime("%Y-%m-%d") for x in d],
                            "index": nm, "tri": pd.to_numeric([x["TotalReturnsIndex"] for x in d], errors="coerce")}).dropna()
        rows += len(new)
        have = pd.concat([have, new])
    have = have.drop_duplicates(["date", "index"], keep="last").sort_values(["date", "index"])
    save_store("tri", have)
    return rows


def update_level(s, key, name):
    have = pd.read_csv(P[key]) if P[key].exists() else pd.DataFrame(columns=["date", "close"])
    today = datetime.now(IST).date()
    start = date(1995, 1, 1) if have.empty else pd.to_datetime(have["date"]).max().date() - timedelta(days=7)
    set_status(AGENT, task=f"History: {name}")
    rows, a = [], start
    while a <= today:   # this endpoint answers in yearly chunks
        b = min(today, date(a.year, 12, 31))
        for x in ni(s, "getHistoricaldatatabletoString", name, a, b):
            rows.append({"date": datetime.strptime(x["HistoricalDate"], "%d %b %Y").strftime("%Y-%m-%d"), "close": pd.to_numeric(x["CLOSE"], errors="coerce")})
        a = b + timedelta(days=1)
    have = pd.concat([have, pd.DataFrame(rows)]).dropna().drop_duplicates("date", keep="last").sort_values("date")
    have.to_csv(P[key], index=False)
    return len(rows)


# ---------------- NSE archive: breadth and FII futures (back-filled within a time budget) ----------------
def trading_days(a, b):
    d = a
    while d <= b:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def backfill(s, key, start, fetch, label, t0):
    have = load_store(key)
    tried = set(pd.read_csv(STORE / f"regime_{key}_tried.csv")["date"]) if (STORE / f"regime_{key}_tried.csv").exists() else set()
    today = datetime.now(IST).date()
    todo = [d for d in trading_days(start, today) if d.isoformat() not in set(have["date"].astype(str)) and
            (d.isoformat() not in tried or d >= today - timedelta(days=5))]
    rows, done = [], []
    with ThreadPoolExecutor(3) as ex:
        while todo and time.time() - t0 < BUDGET_S:
            batch, todo = todo[:45], todo[45:]
            for d, recs in zip(batch, ex.map(lambda d_: fetch(s, d_), batch)):
                done.append(d.isoformat())
                rows += recs or []
            set_status(AGENT, task=f"{label}: {len(done)} days read, {len(todo)} left")
    if rows:
        have = pd.concat([have, pd.DataFrame(rows)]).drop_duplicates([c for c in ("date", "symbol") if c in rows[0]], keep="last")
        save_store(key, have.sort_values(list(rows[0])[:2]))
    old = [d for d in done if d < (today - timedelta(days=5)).isoformat()]
    pd.DataFrame({"date": sorted(tried | set(old))}).to_csv(STORE / f"regime_{key}_tried.csv", index=False)
    return len(done), len(todo)


def get_n500(s):
    r = s.get("https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv", timeout=40); r.raise_for_status()
    return set(pd.read_csv(io.StringIO(r.text))["Symbol"].str.strip())


N500 = set()


def fetch_closes(s, d):
    time.sleep(0.3)
    try:
        r = s.get(f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv", timeout=40)
        if r.status_code != 200:
            return []
        f = pd.read_csv(io.StringIO(r.text)); f.columns = [c.strip() for c in f.columns]
        f = f[(f["SERIES"].str.strip() == "EQ") & f["SYMBOL"].str.strip().isin(N500)]
        return [{"date": d.isoformat(), "symbol": sy.strip(), "close": float(c)} for sy, c in zip(f["SYMBOL"], pd.to_numeric(f["CLOSE_PRICE"], errors="coerce")) if pd.notna(c)]
    except Exception:
        return []


def fetch_oi(s, d):
    time.sleep(0.3)
    try:
        r = s.get(f"https://nsearchives.nseindia.com/content/nsccl/fao_participant_oi_{d:%d%m%Y}.csv", timeout=40)
        if r.status_code != 200:
            return []
        f = pd.read_csv(io.StringIO(r.text), skiprows=1); f.columns = [str(c).strip() for c in f.columns]
        f["Client Type"] = f["Client Type"].astype(str).str.strip().str.upper()
        out = {"date": d.isoformat()}
        for who in ("FII", "CLIENT", "DII", "PRO"):
            x = f[f["Client Type"] == who]
            if len(x):
                out[f"{who.lower()}_idx_fut_long"] = float(x["Future Index Long"].iloc[0]); out[f"{who.lower()}_idx_fut_short"] = float(x["Future Index Short"].iloc[0])
        return [out] if len(out) > 1 else []
    except Exception:
        return []


# ---------------- helpers ----------------
def pct_rank_expanding(x, minp=24):
    return x.expanding(minp).apply(lambda v: (v[:-1] < v[-1]).mean() * 100 if len(v) > 1 else np.nan, raw=True)


def episodes(mask, values, min_len, value_fn):
    """Runs of True in mask -> list of (start, end, length, value)."""
    out, start = [], None
    idx = list(mask.index)
    for i, (k, v) in enumerate(mask.items()):
        if v and start is None:
            start = i
        if (not v or i == len(idx) - 1) and start is not None:
            end = i if v else i - 1
            if end - start + 1 >= min_len:
                out.append((idx[start], idx[end], end - start + 1, value_fn(start, end), bool(v and i == len(idx) - 1)))
            start = None
    return out


def xirr(cfs, dates):
    t = np.array([(d - dates[0]).days / 365.25 for d in dates]); c = np.array(cfs)
    lo, hi = -0.99, 2.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if (c / (1 + mid) ** t).sum() > 0:
            lo = mid
        else:
            hi = mid
    return mid * 100


def series_json(name):
    j = json.load(open(DATA / "series" / f"{name}.json"))
    return pd.DataFrame(j["rows"], columns=j["columns"])


# ---------------- compute ----------------
def compute():
    tri = load_store("tri").assign(date=lambda x: pd.to_datetime(x["date"])).pivot(index="date", columns="index", values="tri").sort_index()
    tm = tri.resample("ME").last(); tm.index = tm.index.to_period("M")
    val = load_table("valuation_daily").assign(date=lambda x: pd.to_datetime(x["date"]))
    n50 = val[val["index"] == "NIFTY 50"].set_index("date")["close"].sort_index()
    vm = series_json("india_co_valuations_monthly")
    vpe = vm.pivot(index="month", columns="index", values="pe"); vpb = vm.pivot(index="month", columns="index", values="pb")
    veps = vm[vm["index"] == "NIFTY 50"].set_index("month")["eps"]
    for d_ in (vpe, vpb):
        d_.index = pd.PeriodIndex(d_.index, freq="M")
    veps.index = pd.PeriodIndex(veps.index, freq="M")

    # ---- monthly structure signals (same column names as the starter snapshot, plus more) ----
    ms = pd.DataFrame(index=tm.index)
    pairs = {"smallcap250_vs_nifty100": ("NIFTY SMALLCAP 250", "NIFTY 100"), "midcap150_vs_nifty100": ("NIFTY MIDCAP 150", "NIFTY 100"),
             "top10ew_vs_nifty500": ("NIFTY TOP 10 EQUAL WEIGHT", "NIFTY 500"), "it_vs_nifty50": ("NIFTY IT", "NIFTY 50"),
             "pvtbank_vs_nifty50": ("NIFTY PRIVATE BANK", "NIFTY 50"), "fmcg_vs_nifty50": ("NIFTY FMCG", "NIFTY 50"),
             "fmcg_vs_auto": ("NIFTY FMCG", "NIFTY AUTO"), "bank_vs_metal": ("NIFTY BANK", "NIFTY METAL"),
             "defence_vs_nifty50": ("NIFTY INDIA DEFENCE", "NIFTY 50"), "pse_vs_nifty50": ("NIFTY PSE", "NIFTY 50")}
    for k, (a, b) in pairs.items():
        if a in tm and b in tm:
            r = tm[a] / tm[b]
            ms[f"{k}_tri_ratio"] = r; ms[f"{k}_ratio_pctile"] = pct_rank_expanding(r.dropna()).reindex(r.index)
            ms[f"{k}_1y_rel_pct"] = (tm[a].pct_change(12, fill_method=None) - tm[b].pct_change(12, fill_method=None)) * 100
    ms["smallcap250_vs_nifty100_2y_rel_pct"] = ((tm["NIFTY SMALLCAP 250"] / tm["NIFTY SMALLCAP 250"].shift(24)) ** 0.5 - (tm["NIFTY 100"] / tm["NIFTY 100"].shift(24)) ** 0.5) * 100
    for nm, col in (("NIFTY 100", "nifty100"), ("NIFTY MIDCAP 150", "niftymidcap150"), ("NIFTY SMALLCAP 250", "niftysmallcap250"), ("NIFTY 500", "nifty500")):
        c5 = ((tm[nm] / tm[nm].shift(60)) ** 0.2 - 1) * 100
        ms[f"{col}_5y_cagr_pct"] = c5; ms[f"{col}_5y_cagr_pctile"] = pct_rank_expanding(c5.dropna()).reindex(c5.index)
    ms["nifty_midcap150_pe_premium_to_nifty50_pct"] = (vpe["NIFTY MIDCAP 150"] / vpe["NIFTY 50"] - 1).reindex(ms.index) * 100
    ms["nifty_pb_rel_midcap150_pct"] = (vpb["NIFTY 50"] / vpb["NIFTY MIDCAP 150"] - 1).reindex(ms.index) * 100
    ms["pvtbank_pb_premium_to_psubank_pct"] = (vpb["NIFTY PRIVATE BANK"] / vpb["NIFTY PSU BANK"] - 1).reindex(ms.index) * 100
    ms = ms.loc[pd.Period("2000-01", "M"):].dropna(how="all")

    # ---- daily regime: 200-DMA, drawdowns, VIX, breadth, FII futures ----
    dd = pd.DataFrame({"nifty50": n50})
    dd["dma200"] = n50.rolling(200).mean()
    above = (n50 >= dd["dma200"]).where(dd["dma200"].notna())
    run = above.ne(above.shift()).cumsum()
    dd["dma200_streak_days"] = above.groupby(run).cumcount().add(1).where(above.notna()) * np.where(above, 1, -1)
    dd["dist_from_dma200_pct"] = (n50 / dd["dma200"] - 1) * 100
    for nm, col in (("NIFTY 50", "n50"), ("NIFTY MIDCAP 150", "mid150"), ("NIFTY SMALLCAP 250", "small250")):
        t = tri[nm].dropna(); dd[f"{col}_drawdown_from_ath_pct"] = (t / t.cummax() - 1).reindex(dd.index) * 100
    if P["vix"].exists():
        vx = pd.read_csv(P["vix"], parse_dates=["date"]).set_index("date")["close"]
        dd["india_vix"] = vx.reindex(dd.index)
    cl = load_store("n500_closes")
    if len(cl):
        c = cl.assign(date=lambda x: pd.to_datetime(x["date"])).pivot(index="date", columns="symbol", values="close").sort_index()
        ok = c.notna().sum(axis=1) > 300
        m50, m200 = c.rolling(50, min_periods=45).mean(), c.rolling(200, min_periods=180).mean()
        hi, lo = c.rolling(252, min_periods=240).max(), c.rolling(252, min_periods=240).min()
        br = pd.DataFrame({"pct_n500_above_50dma": (c > m50).sum(axis=1) / m50.notna().sum(axis=1) * 100,
                           "pct_n500_above_200dma": (c > m200).sum(axis=1) / m200.notna().sum(axis=1) * 100,
                           "n500_52w_highs": (c >= hi).sum(axis=1).where(hi.notna().sum(axis=1) > 300),
                           "n500_52w_lows": (c <= lo).sum(axis=1).where(lo.notna().sum(axis=1) > 300)})
        br.loc[m200.notna().sum(axis=1) < 300, "pct_n500_above_200dma"] = np.nan
        br.loc[m50.notna().sum(axis=1) < 300, "pct_n500_above_50dma"] = np.nan
        dd = dd.join(br[ok], how="left")
    if P["fii_oi"].exists():
        oi = pd.read_csv(P["fii_oi"], parse_dates=["date"]).set_index("date").sort_index()
        dd["fii_idx_fut_net_contracts"] = (oi["fii_idx_fut_long"] - oi["fii_idx_fut_short"]).reindex(dd.index)
        dd["fii_idx_fut_long_pct"] = (oi["fii_idx_fut_long"] / (oi["fii_idx_fut_long"] + oi["fii_idx_fut_short"]) * 100).reindex(dd.index)
    daily = dd.loc["2005-01-01":]

    # ---- monthly regime ----
    mr = pd.DataFrame(index=tm.index)
    n50m = n50.resample("ME").last(); n50m.index = n50m.index.to_period("M")
    ret = n50m.pct_change() * 100
    mr["nifty50_month_ret_pct"] = ret
    neg = ret < 0
    mr["neg_month_streak"] = neg.groupby(neg.ne(neg.shift()).cumsum()).cumcount().add(1).where(neg, 0)
    fall5 = ret <= -5
    mr["months_since_5pct_monthly_fall"] = (~fall5).groupby(fall5.cumsum()).cumcount().where(~fall5, 0)
    dl = daily.resample("ME").last(); dl.index = dl.index.to_period("M")
    for c_ in ["dma200_streak_days", "n50_drawdown_from_ath_pct", "mid150_drawdown_from_ath_pct", "small250_drawdown_from_ath_pct",
               "pct_n500_above_50dma", "pct_n500_above_200dma", "n500_52w_highs", "n500_52w_lows", "fii_idx_fut_net_contracts", "fii_idx_fut_long_pct"]:
        if c_ in dl:
            mr[c_] = dl[c_]
    dd10 = (n50 / n50.cummax() - 1) <= -0.10
    last10 = dd10[dd10].index.max() if dd10.any() else None
    if "india_vix" in daily:
        vmo = daily["india_vix"].resample("ME").mean(); vmo.index = vmo.index.to_period("M")
        mr["india_vix_month_avg"] = vmo; mr["india_vix_pctile"] = pct_rank_expanding(vmo.dropna(), 12).reindex(mr.index)
    eps_c = veps.copy()
    try:
        splice = val[(val["index"] == "NIFTY 50") & (val["date"] <= "2021-03-30")]["pe"].iloc[-1] / val[(val["index"] == "NIFTY 50") & (val["date"] == "2021-03-31")]["pe"].iloc[0]
        eps_c[eps_c.index < pd.Period("2021-03", "M")] *= splice
    except Exception:
        pass
    mr["price_to_peak_eps"] = (n50m / eps_c.reindex(n50m.index).cummax())
    # US realized vol vs VIX, volatility composite
    try:
        spx = load("SP500"); vix_us = load("VIXCLS")
        rv = np.log(spx).diff().rolling(126).std() * np.sqrt(252) * 100
        mr["us_realized_vol_6m_pct"] = fm(rv).reindex(mr.index); mr["us_vix_month_avg"] = fm(vix_us, "mean").reindex(mr.index)
        inr = load("DEXINUS"); inr_rv = fm(np.log(inr).diff().rolling(21).std() * np.sqrt(252) * 100).reindex(mr.index)
        z = lambda x: (x - x.expanding(36).mean()) / x.expanding(36).std()
        parts = [z(mr["us_vix_month_avg"]), z(inr_rv)] + ([z(mr["india_vix_month_avg"])] if "india_vix_month_avg" in mr else [])
        mr["vol_composite_z"] = pd.concat(parts, axis=1).mean(axis=1, skipna=False)
    except Exception as e:
        print("volatility inputs missing:", e)
    # FIIs follow returns
    try:
        fp = series_json("fpi_flows_monthly").set_index("month")["eq_usd_mn"]; fp.index = pd.PeriodIndex(fp.index, freq="M")
        f12 = fp.rolling(12).sum() / 1000; r12 = tm["NIFTY 500"].pct_change(12, fill_method=None) * 100
        mr["fpi_12m_usd_bn"] = f12.reindex(mr.index); mr["nifty500_12m_ret_pct"] = r12.reindex(mr.index)
        mr["fpi_vs_past_return_corr_36m"] = f12.rolling(36).corr(r12.shift(12)).reindex(mr.index)
        mr["fpi_vs_same_period_return_corr_36m"] = f12.rolling(36).corr(r12).reindex(mr.index)
    except Exception as e:
        print("flows input missing:", e)
    # PSU share of market cap (current Nifty PSE constituents x Ownership agent's MCAP file)
    try:
        mc = load_table("own_mcap"); pse = set(pd.read_csv(STORE / "regime_pse_list.csv")["symbol"])
        g = mc.groupby("month").apply(lambda x: x[x["symbol"].isin(pse)]["mcap_cr"].sum() / x["mcap_cr"].sum() * 100, include_groups=False)
        g.index = pd.PeriodIndex(g.index, freq="M"); mr["psu_pse_share_of_mcap_pct"] = g.reindex(mr.index)
    except Exception as e:
        print("PSE share input missing:", e)
    mr = mr.loc[pd.Period("2000-01", "M"):].dropna(how="all")

    # ---- episode tables ----
    below = (dd["nifty50"] < dd["dma200"]).where(dd["dma200"].notna()).fillna(False).astype(bool)   # full history from 1999
    eps_ = episodes(below, dd, 20, lambda a, b: dd["dist_from_dma200_pct"].iloc[a:b + 1].min())
    t200 = pd.DataFrame([(str(a.date()), "ongoing" if on else str(b.date()), n, v) for a, b, n, v, on in eps_],
                        columns=["start", "end", "days", "max_distance_pct"]).sort_values("days", ascending=False).head(20)
    def streaks(px, min_len):
        r_ = px.pct_change(); neg_ = (r_ < 0)
        e = episodes(neg_, px, min_len, lambda a, b: (px.iloc[b] / px.iloc[a - 1] - 1) * 100 if a > 0 else np.nan)
        return pd.DataFrame([(str(a.date()), "ongoing" if on else str(b.date()), n, v) for a, b, n, v, on in e],
                            columns=["start", "end", "length", "cum_decline_pct"]).sort_values("cum_decline_pct")
    nm_ = n50.resample("ME").last(); nw_ = n50.resample("W-FRI").last()
    tneg_m, tneg_w = streaks(nm_, 4), streaks(nw_, 5)
    # VIX > 25 episodes and what Nifty did next
    vrows = []
    if "india_vix" in daily:
        v = daily["india_vix"].dropna(); hiv = v > 25
        spikes = []
        for a, b, n, mx, on in episodes(hiv, v, 1, lambda a, b: v.iloc[a:b + 1].max()):
            if spikes and (a - spikes[-1][1]).days < 30:   # spikes less than a month apart are one episode
                spikes[-1] = [spikes[-1][0], b, max(spikes[-1][2], mx), on]
            else:
                spikes.append([a, b, mx, on])
        for a, b, mx, on in spikes:
            p0 = n50.asof(a); row = [str(a.date()), "ongoing" if on else str(b.date()), round(mx, 1)]
            for mths in (3, 6, 12):
                t_ = a + pd.DateOffset(months=mths)
                row.append((n50.asof(t_) / p0 - 1) * 100 if t_ <= n50.index[-1] else np.nan)
            vrows.append(row)
    tvix = pd.DataFrame(vrows, columns=["start", "end", "peak_vix", "nifty_3m_ret_pct", "nifty_6m_ret_pct", "nifty_12m_ret_pct"])
    # drawdown recoveries ("years of zero returns"), Nifty 50 TRI
    t = tri["NIFTY 50"].dropna(); peak = t.cummax(); under = t < peak
    rec = []
    for a, b, n, mn, on in episodes(under, t, 60, lambda a, b: (t.iloc[a:b + 1] / peak.iloc[a:b + 1]).min() - 1):
        rec.append([str(t.index[t.index.get_loc(a) - 1].date()), "not yet" if on else str(t.index[min(t.index.get_loc(b) + 1, len(t) - 1)].date()),
                    round(n / 252, 2), mn * 100])
    trec = pd.DataFrame(rec, columns=["peak_date", "recovered", "years_below_peak", "max_drawdown_pct"]).sort_values("years_below_peak", ascending=False).head(15)

    # ---- base-rate tables (Nifty 50 TRI) ----
    n50t = tm["NIFTY 50"].dropna()
    fwd = lambda yrs: ((n50t.shift(-12 * yrs) / n50t) ** (1 / yrs) - 1) * 100
    pe = vpe["NIFTY 50"].reindex(n50t.index)
    pe_c = pe.copy()
    try:
        pe_c[pe_c.index < pd.Period("2021-03", "M")] /= splice   # standalone P/E on a consolidated basis
    except Exception:
        pass
    b = pd.DataFrame({"pe": pe_c, "f3": fwd(3), "f5": fwd(5)}).dropna(subset=["pe"])
    b["q"] = pd.qcut(b["pe"], 5, labels=False) + 1
    tq = b.groupby("q").agg(pe_from=("pe", "min"), pe_to=("pe", "max"), next_3y_cagr_pct=("f3", "mean"), next_5y_cagr_pct=("f5", "mean"),
                            months=("pe", "size")).reset_index()
    tq.insert(0, "pe_quintile", ["Q" + str(int(x)) + (" (cheapest)" if x == 1 else " (dearest)" if x == 5 else "") for x in tq.pop("q")])
    past5 = ((n50t / n50t.shift(60)) ** 0.2 - 1) * 100
    c5 = pd.DataFrame({"past": past5, "next": fwd(5)}).dropna()
    c5["d"] = pd.qcut(c5["past"], 10, labels=False) + 1
    td = c5.groupby("d").agg(past_5y_from=("past", "min"), past_5y_to=("past", "max"), next_5y_cagr_pct=("next", "mean"), windows=("next", "size")).reset_index()
    td.insert(0, "past_5y_decile", [f"D{int(x)}" + (" (lowest)" if x == 1 else " (highest)" if x == 10 else "") for x in td.pop("d")])
    td = td.iloc[::-1].reset_index(drop=True)   # lowest decile last, as Netra quotes it
    zz = (pe_c - pe_c.expanding(36).mean()) / pe_c.expanding(36).std()
    sg = pd.DataFrame({"z": zz, "chg": (pe_c.shift(-36) / pe_c - 1) * 100}).dropna()
    bands = pd.cut(sg["z"], [-9, -1.5, -0.5, 0.5, 1.5, 9], labels=["< -1.5σ", "-1.5σ to -0.5σ", "-0.5σ to +0.5σ", "+0.5σ to +1.5σ", "> +1.5σ"])
    tsig = sg.groupby(bands, observed=False).agg(avg_pe_change_next_3y_pct=("chg", "mean"), months=("chg", "size")).reset_index().rename(columns={"z": "pe_sigma_band"})
    tsig.columns = ["pe_sigma_band", "avg_pe_change_next_3y_pct", "months"]; tsig["pe_sigma_band"] = tsig["pe_sigma_band"].astype(str)

    # sector base rates
    srows = []
    for sct in SECTORS:
        if sct not in tm:
            continue
        x = tm[sct].dropna()
        c3, c5_ = ((x / x.shift(36)) ** (1 / 3) - 1) * 100, ((x / x.shift(60)) ** 0.2 - 1) * 100
        if c3.dropna().empty:
            continue
        p3, p5 = (c3.dropna() < c3.dropna().iloc[-1]).mean() * 100, (c5_.dropna() < c5_.dropna().iloc[-1]).mean() * 100 if c5_.notna().any() else np.nan
        srows.append([sct, c3.dropna().iloc[-1], c3.mean(), c3.quantile(0.1), c3.quantile(0.9), p3, c5_.dropna().iloc[-1] if c5_.notna().any() else np.nan, p5,
                      (100 - np.nanmean([p3, p5])) / 10])   # DSP convention: 10 = most washed out
    tsec = pd.DataFrame(srows, columns=["index", "cagr_3y_pct", "cagr_3y_longrun_mean_pct", "cagr_3y_p10_pct", "cagr_3y_p90_pct", "cagr_3y_pctile",
                                        "cagr_5y_pct", "cagr_5y_pctile", "base_rate_score_0_10"]).sort_values("base_rate_score_0_10", ascending=False)

    # factor profiles vs Nifty 200
    frows = []
    base = tm["NIFTY 200"].dropna()
    smid_rel = (tm["NIFTY SMALLCAP 250"].pct_change(12, fill_method=None) - tm["NIFTY 100"].pct_change(12, fill_method=None))
    for fct in FACTORS:
        if fct not in tm:
            continue
        x = tm[fct].dropna(); j = pd.concat([x, base], axis=1, join="inner"); j.columns = ["f", "b"]
        r3 = (j["f"] / j["f"].shift(36)) ** (1 / 3) - (j["b"] / j["b"].shift(36)) ** (1 / 3)
        r1 = j["f"].pct_change(12) - j["b"].pct_change(12)
        frows.append([fct, (r3.dropna() > 0).mean() * 100, r3.dropna().iloc[-1] * 100, r1.dropna().iloc[-1] * 100,
                      ((j["f"].iloc[-1] / j["f"].iloc[0]) ** (12 / (len(j) - 1)) - 1) * 100, ((j["b"].iloc[-1] / j["b"].iloc[0]) ** (12 / (len(j) - 1)) - 1) * 100,
                      r1.corr(smid_rel.reindex(r1.index)), j.index[0].strftime("%Y-%m")])
    tfac = pd.DataFrame(frows, columns=["index", "odds_beat_nifty200_3y_pct", "rel_3y_cagr_pp", "rel_1y_pct", "cagr_since_start_pct",
                                        "nifty200_cagr_same_period_pct", "corr_1y_rel_with_smid_rel", "data_from"])

    # 10Y SIP outcomes vs 10Y G-sec index
    sip = []
    gs = None
    if P["gsec"].exists():
        gs = pd.read_csv(P["gsec"], parse_dates=["date"]).set_index("date")["close"].resample("ME").last(); gs.index = gs.index.to_period("M")
    months_ = list(n50t.index)
    for i in range(len(months_) - 120):
        w = months_[i:i + 121]
        dts = [p.to_timestamp(how="end").date() for p in w]
        units = sum(1 / n50t[p] for p in w[:-1]); fv = units * n50t[w[-1]]
        eq = xirr([-1] * 120 + [fv], dts)
        dbt = np.nan
        if gs is not None and all(p in gs.index and pd.notna(gs[p]) for p in w):
            fvd = sum(1 / gs[p] for p in w[:-1]) * gs[w[-1]]; dbt = xirr([-1] * 120 + [fvd], dts)
        sip.append((w[-1], eq, dbt))
    sp = pd.DataFrame(sip, columns=["end", "eq", "debt"])
    tsip = pd.DataFrame([{"as_of": str(n50t.index[-1]), "windows": len(sp), "median_10y_sip_xirr_pct": sp["eq"].median(),
                          "p10_10y_sip_xirr_pct": sp["eq"].quantile(0.1), "p90_10y_sip_xirr_pct": sp["eq"].quantile(0.9),
                          "worst_10y_sip_xirr_pct": sp["eq"].min(), "latest_10y_sip_xirr_pct": sp["eq"].iloc[-1] if len(sp) else np.nan,
                          "pct_windows_below_gsec_sip": (sp.dropna()["eq"] < sp.dropna()["debt"]).mean() * 100 if sp["debt"].notna().any() else np.nan}])
    # best / worst days
    dr = tri["NIFTY 50"].dropna().pct_change().dropna()
    allx = (1 + dr).prod()
    tbw = pd.DataFrame([{"as_of": str(dr.index[-1].date()), "from": str(dr.index[0].date()), "wealth_multiple_all_days": allx,
                         "wealth_multiple_ex_10_best": allx / (1 + dr.nlargest(10)).prod(), "wealth_multiple_ex_10_worst": allx / (1 + dr.nsmallest(10)).prod()}])
    # India multi-asset CAGRs
    gold = None
    try:
        gj = series_json("gold_silver_fair_value_monthly").set_index("month")["gold_inr_oz"]; gj.index = pd.PeriodIndex(gj.index, freq="M"); gold = gj.dropna()
    except Exception:
        pass
    ma = {"as_of": str(n50t.index[-1])}
    for yrs in (5, 10, 20):
        ma[f"nifty50_tri_{yrs}y_cagr_pct"] = ((n50t.iloc[-1] / n50t.shift(12 * yrs).iloc[-1]) ** (1 / yrs) - 1) * 100
        if gold is not None and len(gold) > 12 * yrs:
            g_ = gold.reindex(n50t.index).ffill(); ma[f"gold_inr_{yrs}y_cagr_pct"] = ((g_.iloc[-1] / g_.shift(12 * yrs).iloc[-1]) ** (1 / yrs) - 1) * 100
        if gs is not None and gs.dropna().size > 12 * yrs:
            g2 = gs.reindex(n50t.index).ffill(); ma[f"gsec10y_index_{yrs}y_cagr_pct"] = ((g2.iloc[-1] / g2.shift(12 * yrs).iloc[-1]) ** (1 / yrs) - 1) * 100
    tma = pd.DataFrame([ma])
    calm = pd.DataFrame([{"as_of": str(n50.index[-1].date()), "months_since_5pct_monthly_fall": int(mr["months_since_5pct_monthly_fall"].iloc[-1]),
                          "record_months_without_5pct_fall": int(mr["months_since_5pct_monthly_fall"].max()),
                          "days_since_10pct_drawdown": int((n50.index[-1] - last10).days) if last10 is not None else None,
                          "current_dma200_streak_days": daily["dma200_streak_days"].iloc[-1]}])
    tables = {"nifty_below_200dma_streaks": t200, "nifty_negative_month_streaks": tneg_m, "nifty_negative_week_streaks": tneg_w,
              "india_vix_spikes": tvix, "nifty_drawdown_recoveries": trec, "fwd_returns_by_pe_quintile": tq, "fwd_returns_by_past_5y_decile": td,
              "pe_change_by_sigma_band": tsig, "sector_base_rates": tsec, "factor_profiles": tfac, "sip_10y_outcomes": tsip,
              "nifty_best_worst_days": tbw, "india_multi_asset_cagr": tma, "market_calm": calm}
    return ms, mr, daily, tables


def main():
    global N500
    s = session(retries=2)
    t0 = time.time()
    n_tri = update_tri(s)
    n_vix = update_level(s, "vix", "INDIA VIX")
    n_gs = update_level(s, "gsec", "NIFTY 10 YR BENCHMARK G-SEC")
    set_status(AGENT, task="Constituent lists (Nifty 500, Nifty PSE)")
    N500 = get_n500(s)
    try:
        r = s.get("https://www.niftyindices.com/IndexConstituent/ind_niftypselist.csv", timeout=40); r.raise_for_status()
        pd.DataFrame({"symbol": pd.read_csv(io.StringIO(r.text))["Symbol"].str.strip()}).to_csv(STORE / "regime_pse_list.csv", index=False)
    except Exception as e:
        print("PSE list:", e)
    rows, fails, latest = refresh(AGENT, s, ["SP500", "VIXCLS"])
    d_oi, left_oi = backfill(s, "fii_oi", OI_START, fetch_oi, "FII futures positioning", t0)
    d_br, left_br = backfill(s, "n500_closes", BREADTH_START, fetch_closes, "Nifty 500 prices for breadth", t0)
    set_status(AGENT, task="Computing regime signals and base-rate tables")
    ms, mr, daily, tables = compute()
    k = lambda d_: d_.rename_axis("month").reset_index().assign(month=lambda x: x["month"].astype(str))
    write_series("market_structure_signals_monthly", k(ms), AGENT, "Market structure — size, style and sector ratios (TRI), monthly", "M",
                 "Ratios of total-return indices with their percentile in their own history. Valuation spreads from Valuation agent P/E and P/B.")
    write_series("nifty_regime_monthly", k(mr), AGENT, "Nifty regime — streaks, drawdowns, VIX, breadth, positioning, volatility — monthly", "M",
                 "Breadth uses today's Nifty 500 constituents (survivorship bias) and starts in 2024. PSU share uses today's Nifty PSE constituents.")
    dly = daily.drop(columns=["nifty50", "dma200"]).dropna(how="all")
    write_series("nifty_regime_daily", dly.rename_axis("date").reset_index().assign(date=lambda x: x["date"].dt.strftime("%Y-%m-%d")), AGENT,
                 "Nifty regime — daily", "D", "Distance from and streak vs the 200-day average (positive = days above, negative = days below).")
    notes = {"fwd_returns_by_pe_quintile": "Nifty 50 month-end P/E on a consolidated basis (pre-2021 standalone P/E adjusted); returns are TRI.",
             "pe_change_by_sigma_band": "σ = distance of P/E from its expanding mean in standard deviations.",
             "sector_base_rates": "Score 0–10 = 10 minus the average of the 3Y and 5Y TRI CAGR percentiles in the sector's own history /10 (10 = most washed out, DSP's convention).",
             "sip_10y_outcomes": "Monthly ₹1 SIP into Nifty 50 TRI over every 10-year window; debt = same SIP into the NIFTY 10 yr Benchmark G-Sec index.",
             "factor_profiles": "Odds = share of 3-year windows in which the factor index beat the Nifty 200 (TRI).",
             "india_vix_spikes": "niftyindices keeps India VIX from 2018 only, so earlier spikes (2008, 2011) are missing.",
             "india_multi_asset_cagr": "G-sec = NIFTY 10 yr Benchmark G-Sec total-return index (from 2011, so no 20-year figure)."}
    for name, t in tables.items():
        write_series(name, t, AGENT, name.replace("_", " ").capitalize(), "T", notes.get(name, ""))
    cur = mr.iloc[-1]
    ev = [{"kind": "data", "text": f"Nifty {'above' if daily['dma200_streak_days'].iloc[-1] > 0 else 'below'} its 200-DMA for {abs(int(daily['dma200_streak_days'].iloc[-1]))} days; "
                                   f"drawdown {daily['n50_drawdown_from_ath_pct'].iloc[-1]:.1f}%; "
                                   + (f"India VIX {daily['india_vix'].dropna().iloc[-1]:.1f}; " if "india_vix" in daily else "")
                                   + (f"{daily['pct_n500_above_200dma'].dropna().iloc[-1]:.0f}% of Nifty 500 above 200-DMA" if "pct_n500_above_200dma" in daily and daily['pct_n500_above_200dma'].notna().any() else "")}]
    back = (f"; backlog: {left_oi} OI days, {left_br} price days" if left_oi or left_br else "")
    return {"rows": n_tri + n_vix + n_gs + d_oi + d_br, "message": f"{len(TRI_INDICES)} TRI indices, VIX, G-sec; {d_oi} OI days and {d_br} price days read" + back,
            "data_through": str(daily.index[-1].date()), "events": ev, "warnings": fails + ([f"Backlog {left_oi + left_br} days continues next run"] if left_oi or left_br else [])}


if __name__ == "__main__":
    sys.exit(run_agent(AGENT, main))
