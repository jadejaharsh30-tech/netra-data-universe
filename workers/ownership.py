"""Ownership & Supply agent: promoter selling, estimated promoter supply, insider buy/sell ratio, market-cap concentration.

Sources (NSE, all public disclosures):
- Insider trades (SEBI PIT Reg 7): old JSON feed /api/corporates-pit (Jan-2018 to Apr-2026); from May-2026 the XBRL feed
  /api/corporates-pit-gg, one XML file per filing (NSE circular NSE/CML/2026/12, 4-May-2026).
- Shareholding patterns: /api/corporate-share-holdings-master (promoter % per company per quarter).
- Market cap: MCAP file inside the daily PR bhavcopy zip (available from mid-2024).
The repo is public, so the store keeps company-level totals only — never the names of the people who traded."""
import io, re, sys, time, zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import pandas as pd
from .common import STORE, IST, run_agent, session, write_series, set_status, load_table, save_table
from .fredlib import load, monthly as m

AGENT = "ownership"
API = "https://www.nseindia.com/api/"
REF = {"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-insider-trading", "Accept": "application/json, text/plain, */*"}
OLD_END = date(2026, 4, 30)          # last month the old PIT feed covers
NEW_START = date(2026, 5, 1)         # XBRL PIT feed starts
HIST_START = date(2018, 1, 1)
MCAP_START = date(2024, 6, 1)        # first month NSE's PR zip carries an MCAP file
BUDGET_S = 30 * 60                   # time allowed per run for reading XBRL filings
MAX_TRADE_RS = 5e11                  # ₹50,000 cr: no single promoter trade is larger; bigger values are unit errors in filings
MAX_PRICE_RS = 3e5                   # ₹3 lakh a share: implied prices above this are unit errors
STORE_VERSION = 2                    # bump to force a re-read of the old feed when filters change
T = {k: f"own_{k}" for k in ("pit_old", "pit_new", "shp", "mcap")}   # store tables (partitioned by year)
SALE_MODES = {"market sale": "market", "market": "market", "off market": "off_market", "block deal": "off_market",
              "invocation of pledge": "pledge_invoked", "pledge invoke": "pledge_invoked"}


def is_promoter(cat):
    return "promoter" in str(cat).lower()


def mode_group(mode, side):
    m_ = str(mode).strip().lower()
    if side != "Sell":
        return "market" if "market purchase" in m_ else "other"
    for k, v in SALE_MODES.items():
        if m_.startswith(k):
            return v
    return "other"   # gifts, inter-se transfers, ESOP etc. are not supply


def plausible(value, qty):
    if value > MAX_TRADE_RS:
        return False
    q = pd.to_numeric(qty, errors="coerce")
    return not (pd.notna(q) and q > 0 and value / q > MAX_PRICE_RS)


def months(a, b):
    out, d = [], date(a.year, a.month, 1)
    while d <= b:
        out.append(d); d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return out


def month_end(d):
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1) - timedelta(days=1)


def get_rows(s, url):
    """NSE answers either {"data": [...]} or a bare list. A web page instead of data means a refusal: retry twice, then raise."""
    last = None
    for wait in (0.6, 6, 20):
        time.sleep(wait)   # be polite to NSE
        try:
            r = s.get(url, headers=REF, timeout=60)
            last = r.status_code
            if r.status_code == 200:
                j = r.json()
                return j if isinstance(j, list) else (j.get("data") or [])
        except ValueError:
            last = "non-JSON reply (NSE refused)"
        except Exception as e:
            last = type(e).__name__
    raise RuntimeError(f"NSE gave no data for {url.split('/api/')[-1][:60]} ({last})")


# ---------------- insider trades, old feed (static after Apr-2026) ----------------
def pit_old(s):
    have = load_table(T["pit_old"], pd.DataFrame(columns=["month"]))
    if "v" not in have or (have["v"] < STORE_VERSION).any():
        have = pd.DataFrame(columns=["month"])   # filters changed: read the old feed again
    done = set(have["month"].astype(str))
    rows, dropped = [], 0
    for d in months(HIST_START, OLD_END):
        k = d.strftime("%Y-%m")
        if k in done:
            continue
        set_status(AGENT, task=f"Back-filling insider trades {k} (old feed)")
        data = get_rows(s, API + f"corporates-pit?index=equities&from_date={d:%d-%m-%Y}&to_date={month_end(d):%d-%m-%Y}")
        for x in data:
            side = x.get("tdpTransactionType")
            if side not in ("Buy", "Sell") or str(x.get("secType", "")).lower() not in ("equity shares", "equity"):
                continue
            v = pd.to_numeric(x.get("secVal"), errors="coerce")
            if pd.isna(v):
                continue
            if not plausible(float(v), x.get("secAcq")):
                dropped += 1; continue
            rows.append({"month": k, "symbol": x.get("symbol"), "promoter": int(is_promoter(x.get("personCategory"))),
                         "side": side, "mode": mode_group(x.get("acqMode"), side), "value_rs": float(v)})
        if not data:
            rows.append({"month": k, "symbol": "", "promoter": 0, "side": "none", "mode": "none", "value_rs": 0.0})
    if rows:
        new = pd.DataFrame(rows).groupby(["month", "symbol", "promoter", "side", "mode"], as_index=False).agg(value_rs=("value_rs", "sum"), n=("value_rs", "size"))
        new["v"] = STORE_VERSION
        have = pd.concat([have, new], ignore_index=True)
        save_table(T["pit_old"], have)
    return len(rows), dropped


# ---------------- insider trades, XBRL feed (May-2026 onwards) ----------------
def parse_pit_xml(text):
    """One filing may hold several transactions, each in its own XBRL context. Pair facts by contextRef."""
    by_ctx = {}
    for name, rx in (("cat", "CategoryOfPerson"), ("side", "SecuritiesAcquiredOrDisposedTransactionType"),
                     ("mode", "ModeOfAcquisitionOrDisposal"), ("val", "SecuritiesAcquiredOrDisposedValueOfSecurity"), ("type", "TypeOfInstrument"),
                     ("qty", "SecuritiesAcquiredOrDisposedNumberOfSecurity")):
        for ctx, val in re.findall(r"<in-bse-co:" + rx + r"\b[^>]*contextRef=\"([^\"]+)\"[^>]*>([^<]*)<", text):
            by_ctx.setdefault(ctx, {})[name] = val.strip()
    # facts reported once for the whole filing fill in contexts that lack them
    whole = {k: {f[k] for f in by_ctx.values() if k in f} for k in ("cat", "mode", "type")}
    out = []
    for f in by_ctx.values():
        for k, vals in whole.items():
            if k not in f and len(vals) == 1:
                f[k] = next(iter(vals))
        side = f.get("side")
        if side not in ("Buy", "Sell") or f.get("type", "Equity").lower() not in ("equity", "equity shares"):
            continue
        v = pd.to_numeric(f.get("val"), errors="coerce")
        if pd.notna(v) and plausible(float(v), f.get("qty")):
            out.append((int(is_promoter(f.get("cat"))), side, mode_group(f.get("mode"), side), float(v)))
    return out


def pit_new(s):
    have = load_table(T["pit_new"], pd.DataFrame(columns=["appId", "prevAppId", "month", "symbol", "promoter", "side", "mode", "value_rs", "n"]),
                      dtype={"appId": str, "prevAppId": str})
    seen = set(have["appId"].astype(str))
    today = datetime.now(IST).date()
    filings, d, skipped, windows = [], NEW_START, [], 0   # list every filing since the switch each run (cheap); only unseen ones are downloaded
    while d <= today:   # 15-day windows keep each list response small
        e = min(today, d + timedelta(days=14))
        set_status(AGENT, task=f"Listing insider filings {d:%d-%b} to {e:%d-%b-%Y} (XBRL feed)")
        try:
            filings += get_rows(s, API + f"corporates-pit-gg?index=equities&from_date={d:%d-%m-%Y}&to_date={e:%d-%m-%Y}")
        except RuntimeError as ex:
            skipped.append(f"{d:%d-%b}..{e:%d-%b}")   # caught up on the next run
            print(ex)
        windows += 1
        d = e + timedelta(days=1)
    if skipped and len(skipped) == windows:
        raise RuntimeError(f"NSE refused every insider-filing list request ({windows} windows)")
    todo = {str(f["appId"]): f for f in filings if str(f.get("appId")) not in seen and f.get("xmlFileName")}
    set_status(AGENT, task=f"Reading {len(todo)} new insider XBRL filings")

    def fetch(f):
        url = f["xmlFileName"] if f["xmlFileName"].startswith("http") else "https://nsearchives.nseindia.com/" + f["xmlFileName"].lstrip("/")
        code = None
        for wait in (0, 3, 10):
            time.sleep(wait + 0.25)
            try:
                r = s.get(url, timeout=40, headers={"Referer": "https://www.nseindia.com/"})
                code = r.status_code
                if code == 200:
                    return f, parse_pit_xml(r.text), code
                if code not in (403, 429, 500, 502, 503, 504):
                    break
            except Exception as e:
                code = type(e).__name__
        return f, None, code

    rows, failed, codes, t0 = [], 0, {}, time.time()
    pending = list(todo.values())
    with ThreadPoolExecutor(3) as ex:
        while pending and time.time() - t0 < BUDGET_S:   # backlog beyond the time budget waits for the next run
            batch, pending = pending[:60], pending[60:]
            for f, tx, code in ex.map(fetch, batch):
                codes[str(code)] = codes.get(str(code), 0) + 1
                k = datetime.strptime(f["broadcastDateTime"][:11], "%d-%b-%Y").strftime("%Y-%m")
                if tx is None:
                    failed += 1
                    if code == 404:   # NSE removed the file: remember it so later runs don't retry
                        rows.append({"appId": str(f["appId"]), "prevAppId": str(f.get("prevAppId") or ""), "month": k, "symbol": f.get("symbol"),
                                     "promoter": 0, "side": "missing", "mode": "none", "value_rs": 0.0, "n": 0})
                    continue
                agg = {}
                for prom, side, mode, v in tx:
                    agg.setdefault((prom, side, mode), [0.0, 0]); agg[(prom, side, mode)][0] += v; agg[(prom, side, mode)][1] += 1
                for (prom, side, mode), (v, n) in agg.items():
                    rows.append({"appId": str(f["appId"]), "prevAppId": str(f.get("prevAppId") or ""), "month": k, "symbol": f.get("symbol"),
                                 "promoter": prom, "side": side, "mode": mode, "value_rs": v, "n": n})
                if not agg:   # remember filings with no countable trade so they are not fetched again
                    rows.append({"appId": str(f["appId"]), "prevAppId": str(f.get("prevAppId") or ""), "month": k, "symbol": f.get("symbol"),
                                 "promoter": 0, "side": "none", "mode": "none", "value_rs": 0.0, "n": 0})
            set_status(AGENT, task=f"Read {len(todo) - len(pending) - failed}/{len(todo)} insider XBRL filings ({failed} unreadable so far)")
    if rows:
        new = pd.DataFrame(rows)
        revised = set(new["prevAppId"]) - {"", "nan", "None"}
        have = pd.concat([have[~have["appId"].astype(str).isin(revised)], new], ignore_index=True)   # a revision replaces its original
        save_table(T["pit_new"], have.sort_values(["month", "appId"], kind="stable"))
    read = len(todo) - len(pending) - failed
    if len(todo) >= 10 and read == 0:
        raise RuntimeError(f"Could not read any of {len(todo)} insider XBRL files from NSE; responses: {codes}")
    return read, failed, len(pending), codes, skipped


# ---------------- shareholding patterns ----------------
def shareholding(s):
    have = load_table(T["shp"], pd.DataFrame(columns=["symbol", "quarter", "promoter_pct", "broadcast"]))
    today = datetime.now(IST).date()
    start = HIST_START if have.empty else today - timedelta(days=150)
    rows, d = [], start
    while d <= today:
        e = min(today, d + timedelta(days=60))
        set_status(AGENT, task=f"Reading shareholding filings {d:%b-%Y} to {e:%b-%Y}")
        for x in get_rows(s, API + f"corporate-share-holdings-master?index=equities&from_date={d:%d-%m-%Y}&to_date={e:%d-%m-%Y}"):
            pp = pd.to_numeric(x.get("pr_and_prgrp"), errors="coerce")
            try:
                asof = datetime.strptime(str(x.get("date")).title(), "%d-%b-%Y").date()
            except ValueError:
                continue
            if (asof.month, asof.day) not in ((3, 31), (6, 30), (9, 30), (12, 31)):
                continue   # event-based filings (listing, capital changes) are not quarterly patterns
            q = pd.Period(asof, "Q")
            if pd.notna(pp) and x.get("symbol"):
                rows.append({"symbol": x["symbol"], "quarter": str(q), "promoter_pct": float(pp), "broadcast": str(x.get("broadcastDate"))})
        d = e + timedelta(days=1)
    if rows:
        have = pd.concat([have, pd.DataFrame(rows)], ignore_index=True)
        have["_t"] = pd.to_datetime(have["broadcast"], format="%d-%b-%Y %H:%M:%S", errors="coerce")
        have = have.sort_values("_t").drop_duplicates(["symbol", "quarter"], keep="last").drop(columns="_t")   # latest revision wins
        save_table(T["shp"], have.sort_values(["quarter", "symbol"], kind="stable"))
    return len(rows)


# ---------------- market cap (month-end MCAP file) ----------------
def mcap(s):
    have = load_table(T["mcap"], pd.DataFrame(columns=["month", "symbol", "mcap_cr"]))
    done = set(have["month"].astype(str))
    today = datetime.now(IST).date()
    rows = []
    for mo in months(MCAP_START, today):
        k = mo.strftime("%Y-%m")
        last = month_end(mo)
        if k in done and last < today:
            continue
        d = min(last, today)
        for _ in range(8):   # walk back to the month's last trading day with a file
            if d.weekday() < 5:
                r = s.get(f"https://nsearchives.nseindia.com/archives/equities/bhavcopy/pr/PR{d:%d%m%y}.zip", timeout=60)
                if r.status_code == 200:
                    z = zipfile.ZipFile(io.BytesIO(r.content))
                    mc = [n for n in z.namelist() if n.lower().startswith("mcap")]
                    if mc:
                        f = pd.read_csv(io.BytesIO(z.read(mc[0])))
                        f.columns = [c.strip() for c in f.columns]
                        f = f[f["Series"].astype(str).str.strip().isin(["EQ", "BE", "BZ", "SM", "ST"])]
                        cap = pd.to_numeric(f["Market Cap(Rs.)"], errors="coerce") / 1e7
                        rows.append(pd.DataFrame({"month": k, "symbol": f["Symbol"].str.strip(), "mcap_cr": cap}).dropna())
                        break
            d -= timedelta(days=1)
        set_status(AGENT, task=f"Market cap file for {k}")
    if rows:
        new = pd.concat(rows)
        have = pd.concat([have[~have["month"].astype(str).isin(new["month"].unique())], new], ignore_index=True)
        have = have.sort_values("mcap_cr", ascending=False).drop_duplicates(["month", "symbol"]).sort_values(["month", "mcap_cr"], ascending=[True, False])
        save_table(T["mcap"], have)
    return len(rows)


# ---------------- derived series ----------------
def usdinr():
    try:
        return m(load("EXINUS"))
    except FileNotFoundError:
        return pd.Series(dtype=float)


def compute():
    fx = usdinr()
    old = load_table(T["pit_old"], pd.DataFrame())
    new = load_table(T["pit_new"], pd.DataFrame())
    if len(new):   # the same trade filed again under a new id (no revision link): keep one
        new = new.drop_duplicates(["month", "symbol", "promoter", "side", "mode", "value_rs", "n"])
    pit = pd.concat([old.drop(columns=["v"], errors="ignore"), new.drop(columns=["appId", "prevAppId"], errors="ignore")], ignore_index=True)
    pit = pit[pit["side"].isin(["Buy", "Sell"]) & (pit["value_rs"] <= MAX_TRADE_RS)]
    mc = load_table(T["mcap"], pd.DataFrame(columns=["month", "symbol", "mcap_cr"]))
    mc["rank"] = mc.groupby("month")["mcap_cr"].rank(ascending=False, method="first")
    top100 = {(r.month, r.symbol) for r in mc[mc["rank"] <= 100].itertuples()}
    cap = mc.set_index(["month", "symbol"])["mcap_cr"]   # a month's sales above 80% of the company's market cap are filing errors (control sales can reach ~50%)
    key = list(zip(pit["month"], pit["symbol"]))
    lim = pd.Series([cap.get(k_) for k_ in key], index=pit.index, dtype=float) * 0.8 * 1e7
    pit = pit[~(lim.notna() & (pit["value_rs"] > lim))]
    first_rank_month = mc["month"].min() if len(mc) else None

    def cr(df):
        return df["value_rs"].sum() / 1e7

    out = []
    for k, g in pit.groupby("month"):
        p = g[g["promoter"] == 1]; o = g[g["promoter"] == 0]
        sell = p[(p["side"] == "Sell") & p["mode"].isin(["market", "off_market"])]
        rec = {"month": k, "promoter_sell_cr": cr(sell), "promoter_market_sell_cr": cr(sell[sell["mode"] == "market"]),
               "promoter_offmarket_sell_cr": cr(sell[sell["mode"] == "off_market"]),
               "promoter_pledge_invoked_cr": cr(p[(p["side"] == "Sell") & (p["mode"] == "pledge_invoked")]),
               "promoter_buy_cr": cr(p[(p["side"] == "Buy") & (p["mode"] == "market")]),
               "insider_other_buy_cr": cr(o[(o["side"] == "Buy") & (o["mode"] == "market")]),
               "insider_other_sell_cr": cr(o[(o["side"] == "Sell") & o["mode"].isin(["market", "off_market"])]),
               "feed": "XBRL" if k >= NEW_START.strftime("%Y-%m") else "JSON"}
        ref_m = max(k, first_rank_month) if first_rank_month else None
        if ref_m and k >= first_rank_month:   # size split needs a market-cap rank: from mid-2024
            big = sell[[(ref_m, s_) in top100 for s_ in sell["symbol"]]]
            rec["promoter_sell_top100_cr"] = cr(big); rec["promoter_sell_smid_cr"] = rec["promoter_sell_cr"] - rec["promoter_sell_top100_cr"]
        out.append(rec)
    ps = pd.DataFrame(out).sort_values("month")
    ps["usdinr"] = [fx.get(pd.Period(x, "M"), None) for x in ps["month"]]
    ps["usdinr"] = ps["usdinr"].ffill()
    ps["promoter_net_sell_cr"] = ps["promoter_sell_cr"] - ps["promoter_buy_cr"]
    ps["promoter_sell_usd_bn"] = ps["promoter_sell_cr"] * 1e7 / ps["usdinr"] / 1e9
    ps["promoter_sell_usd_bn_12m"] = ps["promoter_sell_usd_bn"].rolling(12).sum()
    ps["promoter_sell_cr_12m"] = ps["promoter_sell_cr"].rolling(12).sum()
    if "promoter_sell_smid_cr" in ps:
        ps["promoter_sell_smid_cr_12m"] = ps["promoter_sell_smid_cr"].rolling(12, min_periods=12).sum()
    b3 = (ps["promoter_buy_cr"] + ps["insider_other_buy_cr"]).rolling(3).sum()
    s3 = (ps["promoter_sell_cr"] + ps["insider_other_sell_cr"]).rolling(3).sum()
    ps["insider_buy_sell_ratio_3m"] = b3 / s3
    cur = datetime.now(IST).strftime("%Y-%m")
    ps["partial_month"] = (ps["month"] == cur).astype(int)
    roll_cols = [c for c in ps.columns if c.endswith(("_12m", "_3m"))]
    ps.loc[ps["partial_month"] == 1, roll_cols] = None   # a part-month would understate rolling sums

    # Estimated promoter supply (DSP method): -(Δ promoter %) × prior quarter-end market cap, summed over companies
    shp = load_table(T["shp"], pd.DataFrame(columns=["symbol", "quarter", "promoter_pct"]))
    shp = shp.sort_values(["symbol", "quarter"])
    shp["prev_pct"] = shp.groupby("symbol")["promoter_pct"].shift()
    shp["prev_q"] = shp.groupby("symbol")["quarter"].shift()
    shp = shp[shp["prev_q"] == [str(pd.Period(q, "Q") - 1) for q in shp["quarter"]]]   # consecutive quarters only
    shp["prev_q_end_month"] = [str((pd.Period(q, "Q") - 1).asfreq("M", "end")) for q in shp["quarter"]]
    sup = shp.merge(mc[["month", "symbol", "mcap_cr"]], left_on=["prev_q_end_month", "symbol"], right_on=["month", "symbol"], how="inner")
    sup["delta_pp"] = sup["promoter_pct"] - sup["prev_pct"]
    sup["supply_cr"] = -sup["delta_pp"] / 100 * sup["mcap_cr"]
    q = sup.groupby("quarter").agg(companies=("symbol", "size"), cut_stake=("delta_pp", lambda x: int((x < -0.01).sum())),
                                   gross_supply_cr=("supply_cr", lambda x: x[x > 0].sum()), net_supply_cr=("supply_cr", "sum")).reset_index()
    qfx = [fx.get(pd.Period(x, "Q").asfreq("M", "end"), None) for x in q["quarter"]]
    q["usdinr"] = pd.Series(qfx, dtype=float).ffill().values
    q["gross_supply_usd_bn"] = q["gross_supply_cr"] * 1e7 / q["usdinr"] / 1e9
    q["net_supply_usd_bn"] = q["net_supply_cr"] * 1e7 / q["usdinr"] / 1e9
    q["gross_supply_usd_bn_4q"] = q["gross_supply_usd_bn"].rolling(4).sum()
    q["net_supply_usd_bn_4q"] = q["net_supply_usd_bn"].rolling(4).sum()

    # Market-cap concentration and promoter share of market cap
    conc = []
    allp = load_table(T["shp"], pd.DataFrame(columns=["symbol", "quarter", "promoter_pct"]))
    for k, g in mc.groupby("month"):
        tot = g["mcap_cr"].sum()
        rec = {"month": k, "total_mcap_cr": tot, "companies": len(g),
               "top10_share_pct": g[g["rank"] <= 10]["mcap_cr"].sum() / tot * 100,
               "top100_share_pct": g[g["rank"] <= 100]["mcap_cr"].sum() / tot * 100,
               "rank101_250_share_pct": g[(g["rank"] > 100) & (g["rank"] <= 250)]["mcap_cr"].sum() / tot * 100,
               "rank251_plus_share_pct": g[g["rank"] > 250]["mcap_cr"].sum() / tot * 100}
        qk = str(pd.Period(k, "M").asfreq("Q"))
        pq = allp[allp["quarter"] <= qk].sort_values("quarter").drop_duplicates("symbol", keep="last")
        j = g.merge(pq[["symbol", "promoter_pct"]], on="symbol", how="inner")
        if len(j):
            rec["promoter_share_of_mcap_pct"] = (j["promoter_pct"] * j["mcap_cr"]).sum() / j["mcap_cr"].sum()
            rec["promoter_coverage_pct"] = j["mcap_cr"].sum() / tot * 100
        conc.append(rec)
    cc = pd.DataFrame(conc)
    return ps, q, cc


def main():
    s = session(retries=2)
    s.headers.update({"Accept-Language": "en-US,en;q=0.9"})
    n_old, n_dropped = pit_old(s)
    n_new, failed, backlog, codes, skipped = pit_new(s)
    n_shp = shareholding(s)
    n_mc = mcap(s)
    set_status(AGENT, task="Computing promoter selling, supply and concentration")
    ps, q, cc = compute()
    write_series("promoter_selling_monthly", ps, AGENT, "Promoter selling and insider trades — monthly (SEBI PIT disclosures)", "M",
                 "Promoter selling = sales by promoters/promoter group by market sale or off-market sale (block deals). Gifts, inter-se transfers, "
                 "ESOPs and pledges are excluded. Insider filings moved to NSE's XBRL system in May-2026 (column 'feed'). SMID = outside the top 100 "
                 "by market cap (from mid-2024). Latest month is partial.")
    write_series("promoter_supply_quarterly", q, AGENT, "Estimated promoter supply — quarterly (Δ promoter % × prior market cap)", "Q",
                 "DSP's method: fall in promoter holding × previous quarter-end market cap. Includes dilution by fresh issuance. "
                 "Gross = companies where promoters cut their stake; net = after increases. Market caps from NSE's MCAP file, so from Q3-2024.")
    write_series("market_cap_concentration_monthly", cc, AGENT, "Market-cap concentration and promoters' share of market cap — monthly", "M",
                 "NSE MCAP file at month-end (EQ/BE/BZ and SME series). Promoter share = market-cap-weighted promoter holding from the latest shareholding pattern.")
    full = ps[ps["partial_month"] == 0].iloc[-1]
    ev = []
    if n_new or n_shp:
        ev.append({"kind": "data", "text": f"Promoter selling {full['month']}: ₹{full['promoter_sell_cr']:,.0f} cr; 12M ${full['promoter_sell_usd_bn_12m']:.1f}bn. "
                                           + (f"Estimated supply 4Q to {q.iloc[-1]['quarter']}: ${q.iloc[-1]['gross_supply_usd_bn_4q']:.1f}bn gross." if len(q) and pd.notna(q.iloc[-1]['gross_supply_usd_bn_4q']) else "")})
    return {"rows": int(n_old + n_new + n_shp + n_mc),
            "message": f"{n_new} new insider filings read" + (f" ({failed} unreadable)" if failed else "") + (f", {backlog} left for the next run" if backlog else "")
                       + f", {n_shp} shareholding rows, {n_mc} market-cap months",
            "data_through": ps["month"].iloc[-1], "events": ev,
            "warnings": ([f"NSE refused {len(skipped)} insider-list window(s) ({', '.join(skipped)}); retried next run"] if skipped else [])
                        + ([f"{n_dropped} old-feed insider trades dropped as unit errors"] if n_dropped else []) + ([f"{failed} insider XBRL files unreadable; NSE responses {codes}"] if failed else []) + ([f"{backlog} insider filings queued for the next run"] if backlog else [])}


if __name__ == "__main__":
    sys.exit(run_agent(AGENT, main))
