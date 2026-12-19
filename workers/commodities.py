"""Commodities agent: gold & silver fair value (money-supply model), gold/silver and gold/copper ratios, Brent, real and rupee gold.
Sources: World Bank Pink Sheet (monthly prices), ECB data API (euro M2), FRED API (US M2, EUR/USD, US CPI); USD/INR from the External agent's store."""
import io, re, sys
import pandas as pd
from .common import STORE, run_agent, session, write_series, set_status
from .fredlib import refresh, load, monthly as m

AGENT = "commodities"
WB_PAGE = "https://www.worldbank.org/en/research/commodity-markets"
WB_FALLBACK = "https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/CMO-Historical-Data-Monthly.xlsx"
ECB = "https://data-api.ecb.europa.eu/service/data/BSI/M.U2.Y.V.M20.X.1.U2.2300.Z01.E?format=csvdata"
FRED = ["M2SL", "EXUSEU", "CPIAUCSL"]
GOLD_STOCK_T, STOCK_AT, MINE_T_YR, OZ_PER_T = 225265, "2026-06", 3600, 32150.7466  # DSP's above-ground stock, back-cast by mine supply


def world_bank(s):
    set_status(AGENT, task="Finding this year's World Bank Pink Sheet file")
    url = WB_FALLBACK
    try:
        hit = re.search(r'https://thedocs\.worldbank\.org/[^"\']+CMO-Historical-Data-Monthly\.xlsx', s.get(WB_PAGE, timeout=30).text)
        url = hit.group(0) if hit else WB_FALLBACK
    except Exception:
        pass
    set_status(AGENT, task="Reading World Bank monthly commodity prices")
    r = s.get(url, timeout=60); r.raise_for_status()
    cmo = pd.read_excel(io.BytesIO(r.content), sheet_name="Monthly Prices", header=4)
    cmo = cmo.rename(columns={cmo.columns[0]: "m"}).dropna(subset=["m"])
    cmo = cmo[cmo["m"].astype(str).str.match(r"^\d{4}M\d{2}$")]
    out = pd.DataFrame({"month": [x.replace("M", "-") for x in cmo["m"]]})
    for key, name in {"gold": "gold", "silver": "silver", "brent": "crude oil, brent", "copper": "copper"}.items():
        c = [x for x in cmo.columns if str(x).strip().lower().startswith(name)]
        if not c:
            raise RuntimeError(f"World Bank sheet has no '{name}' column — layout changed")
        out[key] = pd.to_numeric(cmo[c[0]], errors="coerce").values
    return out.dropna(subset=["gold"]), url


def ecb_m2(s):
    set_status(AGENT, task="Reading ECB euro-area M2")
    r = s.get(ECB, timeout=60); r.raise_for_status()
    e = pd.read_csv(io.StringIO(r.text))[["TIME_PERIOD", "OBS_VALUE"]]
    e.columns = ["month", "ez_m2_eur_mn"]
    return e


def compute():
    wb = pd.read_csv(STORE / "worldbank_cmo_monthly.csv"); wb.index = pd.PeriodIndex(wb.pop("month"), freq="M")
    ez = pd.read_csv(STORE / "ecb_euro_m2.csv"); ez.index = pd.PeriodIndex(ez.pop("month"), freq="M")
    g = pd.DataFrame({"us_m2_usd_bn": m(load("M2SL")), "ez_m2_eur_bn": ez["ez_m2_eur_mn"] / 1000, "eurusd": m(load("EXUSEU")),
                      "gold_usd_oz_wb": wb["gold"], "silver_usd_oz_wb": wb["silver"], "brent_usd_bbl_wb": wb["brent"], "copper_usd_t_wb": wb["copper"]})
    g = g.loc[pd.Period("1999-01", "M"):]
    g["ez_m2_usd_bn"] = g["ez_m2_eur_bn"] * g["eurusd"]
    back = (pd.Period(STOCK_AT, "M") - g.index).map(lambda x: x.n)
    g["above_ground_gold_bn_oz_est"] = (GOLD_STOCK_T - MINE_T_YR * back / 12) * OZ_PER_T / 1e9
    g["gold_fair_us_m2_only"] = g["us_m2_usd_bn"] / g["above_ground_gold_bn_oz_est"]
    g["gold_fair_us_plus_half_ez_m2"] = (g["us_m2_usd_bn"] + 0.5 * g["ez_m2_usd_bn"]) / g["above_ground_gold_bn_oz_est"]
    g["gold_fair_midpoint"] = (g["gold_fair_us_m2_only"] + g["gold_fair_us_plus_half_ez_m2"]) / 2
    g["gold_premium_to_mid_pct"] = (g["gold_usd_oz_wb"] / g["gold_fair_midpoint"] - 1) * 100
    g["gold_silver_ratio"] = g["gold_usd_oz_wb"] / g["silver_usd_oz_wb"]
    g["silver_fair_mid_gsr60"] = g["gold_fair_midpoint"] / 60
    g["silver_premium_to_mid_pct"] = (g["silver_usd_oz_wb"] / g["silver_fair_mid_gsr60"] - 1) * 100
    g["gold_copper_ratio_oz_per_t"] = g["gold_usd_oz_wb"] / g["copper_usd_t_wb"]
    g["gold_drawdown_from_ath_pct"] = (g["gold_usd_oz_wb"] / g["gold_usd_oz_wb"].cummax() - 1) * 100
    cpi = m(load("CPIAUCSL")).reindex(g.index).ffill()
    g["gold_real_usd_oz_today"] = g["gold_usd_oz_wb"] * cpi.iloc[-1] / cpi
    g["silver_real_usd_oz_today"] = g["silver_usd_oz_wb"] * cpi.iloc[-1] / cpi
    try:  # rupee add-on: INR 5Y CAGR minus USD 5Y CAGR (USD/INR from the External agent's store)
        inr = m(load("EXINUS")).reindex(g.index)
        gi = g["gold_usd_oz_wb"] * inr
        g["gold_inr_oz"] = gi
        g["rupee_addon_gold_5y_cagr_pp"] = (((gi / gi.shift(60)) ** 0.2 - 1) - ((g["gold_usd_oz_wb"] / g["gold_usd_oz_wb"].shift(60)) ** 0.2 - 1)) * 100
    except FileNotFoundError:
        pass
    return g.dropna(how="all").rename_axis("month").reset_index().assign(month=lambda d: d["month"].astype(str))


def main():
    s = session(retries=1)
    wb_old = pd.read_csv(STORE / "worldbank_cmo_monthly.csv")
    wb, url = world_bank(s)
    wb.to_csv(STORE / "worldbank_cmo_monthly.csv", index=False)
    ez = ecb_m2(s); ez.to_csv(STORE / "ecb_euro_m2.csv", index=False)
    rows, fails, latest = refresh(AGENT, s, FRED)
    set_status(AGENT, task="Computing gold and silver fair value")
    g = compute()
    write_series("gold_silver_fair_value_monthly", g, AGENT, "Gold & silver fair value (money-supply model) and commodity ratios", "M",
                 "Fair value = (US M2 [+ ½ euro M2 in USD]) ÷ above-ground gold (225,265 t mid-2026, back-cast at 3,600 t/yr). "
                 "Silver fair value = gold midpoint ÷ 60. Prices: World Bank monthly averages.")
    new_months = sorted(set(wb["month"]) - set(wb_old["month"]))
    ev = []
    if new_months:
        last = g.dropna(subset=["gold_usd_oz_wb"]).iloc[-1]
        fv = g.dropna(subset=["gold_fair_midpoint"]).iloc[-1]
        ev.append({"kind": "month", "text": f"World Bank prices for {', '.join(new_months)}: gold ${last['gold_usd_oz_wb']:,.0f}/oz, "
                                            f"fair value midpoint ${fv['gold_fair_midpoint']:,.0f} ({fv['month']}), gold/silver {last['gold_silver_ratio']:.1f}x, "
                                            f"Brent ${last['brent_usd_bbl_wb']:.1f}"})
    rows += len(new_months)
    through = g.dropna(subset=["gold_usd_oz_wb"])["month"].iloc[-1]
    return {"rows": rows, "message": (f"New World Bank month(s): {', '.join(new_months)}" if new_months else "No new World Bank month yet")
            + f"; prices through {through}", "data_through": through, "events": ev, "warnings": fails}


if __name__ == "__main__":
    sys.exit(run_agent(AGENT, main))
