"""Publisher: rebuilds data/catalog.json (every metric with owner, live value, freshness) and status/summary.json
(everything the Control Room shows). Every agent runs this before committing."""
import re, sys
from .common import ROOT, DATA, STATUS, rj, wj, now, registry, clean

VAL_IDX = "NIFTY 50"
SKIP = {"month", "quarter", "period", "month_end", "index", "currency", "partial_month", "history_from"}
WORD = re.compile(r"[a-z0-9]+")
# metric-name prefix -> (column, index) where the automatic match is wrong; column None = keep the text reading
OVERRIDE = {
    "Midcap 150 / Smallcap 250": ("pe", "NIFTY MIDCAP 150"),
    "Nifty P/B relative to midcaps": ("nifty_pb_rel_midcap150_pct", None), "Nifty Top 10 EW: P/E": ("pe_pctile_full_hist", "NIFTY TOP 10 EQUAL WEIGHT"),
    "Banks: Bank Nifty P/B": ("pb", "NIFTY BANK"), "FPI net equity flows": ("eq_usd_bn_roll12m", None),
    
    "Top 10 EW TRI / Nifty 500": ("top10ew_vs_nifty500_ratio_pctile", None), 
    "India–US CPI inflation differential": ("india_us_inflation_diff_pp", None),
    "USD/INR YoY": ("usdinr_yoy_pct", None), "IT: Nifty IT P/E": ("pe", "NIFTY IT"), "Pharma:": ("pe", "NIFTY PHARMA"),
    "US total credit to non-financial": ("total_nonfin_credit_pct_gdp_bis", None), "US federal interest payments": ("federal_interest_pct_gdp", None),
    "US fiscal deficit (3M avg)": ("fed_bs_12m_change_usd_bn", None), "US high-yield OAS": ("us_hy_oas_pct", None),
    "US M2 growth": ("us_m2_yoy_pct", None), "Gold fair value": ("gold_fair_midpoint", None), "Crude oil price": ("brent_usd_bbl_wb", None),
    "Private banks: loan growth": ("implied_roe_pct", "NIFTY PRIVATE BANK"),
    # recipe metrics that a live series now covers: (column, index, dataset)
    "US corporate profit margins": ("corp_profits_pct_gdp", None, "us_debt_stack_quarterly"),
    "US expansion length vs history": ("nominal_gdp_yoy_minus_fed_funds_pp", None, "us_debt_stack_quarterly"),
    "US AAA corporate spread": ("us_aaa_spread_over_10y_pp", None, "us_rates_liquidity_monthly"),
    "US housing:": ("us_30y_mortgage_rate_pct", None, "us_rates_liquidity_monthly"),
    "US labour:": ("us_job_openings_rate_pct", None, "us_rates_liquidity_monthly"),
    "Inflation-adjusted gold": ("gold_real_usd_oz_today", None, "gold_silver_fair_value_monthly"),
    "Rupee add-on to gold": ("rupee_addon_gold_5y_cagr_pp", None, "gold_silver_fair_value_monthly"),
    "Promoter selling — 12M sum": ("promoter_sell_usd_bn_12m", None, "promoter_selling_monthly"),
    "Estimated promoter supply": ("gross_supply_usd_bn_4q", None, "promoter_supply_quarterly"),
    "SMID promoter stake sales": ("promoter_sell_smid_cr_12m", None, "promoter_selling_monthly"),
    "Promoter / FII / DII / public ownership": ("promoter_share_of_mcap_pct", None, "market_cap_concentration_monthly"),
    "Top 10 / Nifty 50 share of total India market cap": ("top10_share_pct", None, "market_cap_concentration_monthly"),
    "Market cap share: Top 100": ("top100_share_pct", None, "market_cap_concentration_monthly"),
    "Insider (PIT) buy/sell value ratio": ("insider_buy_sell_ratio_3m", None, "promoter_selling_monthly"),
    # Market Regime agent
    "Nifty consecutive trading days below": ("dma200_streak_days", None, "nifty_regime_daily"),
    "Consecutive negative monthly": ("neg_month_streak", None, "nifty_regime_monthly"),
    "Starting 5Y-return decile": ("next_5y_cagr_pct", None, "fwd_returns_by_past_5y_decile"),
    "Forward returns by starting valuation band": ("next_5y_cagr_pct", None, "fwd_returns_by_pe_quintile"),
    "Avg change in P/E over next 3Y by sigma band": ("avg_pe_change_next_3y_pct", None, "pe_change_by_sigma_band"),
    "Sector base-rate score": ("base_rate_score_0_10", "NIFTY IT", "sector_base_rates"),
    "Sector 3Y CAGR vs own long-term mean": ("cagr_3y_pct", "NIFTY FMCG", "sector_base_rates"),
    "Private bank P/B premium": ("pvtbank_pb_premium_to_psubank_pct", None, "market_structure_signals_monthly"),
    "Market breadth:": ("pct_n500_above_200dma", None, "nifty_regime_monthly"),
    "India VIX level": ("india_vix_month_avg", None, "nifty_regime_monthly"),
    "Low-volatility calm": ("months_since_5pct_monthly_fall", None, "market_calm"),
    "FII index-futures short": ("fii_idx_fut_long_pct", None, "nifty_regime_monthly"),
    "DSP VMF volatility": ("vol_composite_z", None, "nifty_regime_monthly"),
    "US 6M realized volatility": ("us_realized_vol_6m_pct", None, "nifty_regime_monthly"),
    "Drawdown from all-time high": ("n50_drawdown_from_ath_pct", None, "nifty_regime_monthly"),
    "Wealth multiple missing 10 best": ("wealth_multiple_ex_10_best", None, "nifty_best_worst_days"),
    "Asset-class 20Y CAGRs": ("nifty50_tri_20y_cagr_pct", None, "india_multi_asset_cagr"),
    "Nifty price-to-peak earnings": ("price_to_peak_eps", None, "nifty_regime_monthly"),
    "FIIs follow returns": ("fpi_vs_past_return_corr_36m", None, "nifty_regime_monthly"),
    "Low vs high volatility stock returns": ("odds_beat_nifty200_3y_pct", "NIFTY100 LOW VOLATILITY 30", "factor_profiles"),
    "Quality index return profile": ("odds_beat_nifty200_3y_pct", "NIFTY200 QUALITY 30", "factor_profiles"),
    "Momentum correlation with SMID": ("corr_1y_rel_with_smid_rel", "NIFTY200 MOMENTUM 30", "factor_profiles"),
    "10Y SIP XIRR distribution": ("median_10y_sip_xirr_pct", None, "sip_10y_outcomes"),
    "PSU share of total market cap": ("psu_pse_share_of_mcap_pct", None, "nifty_regime_monthly"),
    "Metals: Bank/Metal ratio": ("bank_vs_metal_tri_ratio", None, "market_structure_signals_monthly"),
    "SMID vs large-cap relative price": ("smallcap250_vs_nifty100_ratio_pctile", None, "market_structure_signals_monthly"),
    # India Macro agent
    "Nominal GDP growth (YoY": ("nominal_gdp_yoy_4q_avg_pct", None, "india_gdp_quarterly"),
    "Nominal GDP growth minus 10Y": ("nominal_gdp_minus_10y_pp", None, "india_gdp_quarterly"),
    "Real GDP growth decomposition": ("real_gdp_yoy_pct", None, "india_gdp_quarterly"),
    "Frequency of 8%+ real GDP growth": ("years_8pct_plus_cumulative", None, "india_gdp_annual"),
    "GDP per capita path": ("gdp_per_capita_usd", "India", "world_peers_annual"),
    "Private final consumption (PFCE)": ("pfce_real_yoy_pct", None, "india_gdp_quarterly"),
    "Gross fixed capital formation by segment": ("gfcf_share_nominal_pct", None, "india_gdp_quarterly"),
    "IIP (headline, capital goods": ("iip_yoy_pct", None, "india_macro_monthly"),
    "Employment: EPFO": ("unemployment_rate_cws_15plus_pct", None, "india_macro_monthly"),
    "Rural vs urban CPI": ("cpi_rural_yoy_pct", None, "india_macro_monthly"),
    "Food inflation after monsoon": ("cpi_food_bev_yoy_pct", None, "india_macro_monthly"),
    "DSP Capex Tracker — Cement volumes": ("nonmetallic_minerals_yoy_pct", None, "india_macro_monthly"),
    "DSP Capex Tracker — IIP capital goods": ("capital_goods_yoy_pct", None, "india_macro_monthly"),
    "GFCF in US$ by country": ("gfcf_usd_bn", "India", "world_peers_annual"),
    "High-frequency indicators: PMI": ("gst_gross_collections_yoy_pct", None, "india_highfreq_monthly"),
    "DSP Capex Tracker — Central govt capex": ("central_capex_ytd_yoy_pct", None, "india_highfreq_monthly"),
    "Centre gross fiscal deficit": ("fiscal_deficit_ytd_pct_of_be", None, "india_highfreq_monthly"),
    "Gross tax revenue growth": ("gross_tax_revenue_ytd_yoy_pct", None, "india_highfreq_monthly"),
    # Rates & Credit agent
    "Yield curve: 10Y G-sec - repo": ("term_spread_10y_repo_pp", None, "rates_liquidity_monthly"),
    "Banking system liquidity (LAF net)": ("liquidity_surplus_lakh_cr", None, "rates_liquidity_daily"),
    "RBI OMO purchases / VRR auctions": ("var_repo_outstanding_lakh_cr", None, "rates_liquidity_daily"),
    "Broad money M3 growth": ("m3_yoy_pct", None, "money_supply_fortnightly"),
    "Market cap to M2": ("mcap_to_m3_pct", None, "money_supply_fortnightly"),
    "Bank credit growth (SCBs, YoY)": ("credit_yoy_xm_pct", None, "bank_credit_fortnightly"),
    "Credit-deposit ratio and incremental": ("cd_ratio_pct", None, "bank_credit_fortnightly"),
    "Credit growth by segment vs real demand": ("personal_loans_yoy_pct", None, "credit_by_sector_monthly"),
    "DSP Capex Tracker — Industrial credit": ("industry_yoy_pct", None, "credit_by_sector_monthly"),
    "DSP Capex Tracker — Housing loans": ("housing_yoy_pct", None, "credit_by_sector_monthly"),
    "India credit impulse": ("credit_impulse_pp", None, "credit_cycle_quarterly"),
    # External Sector agent
    "Balance of payments components": ("goods_balance_usd_bn", None, "bop_quarterly"),
    "Current account balance (% GDP": ("ca_pct_gdp", None, "bop_quarterly"),
    "Basic BoP": ("basic_bop_4q_pct_gdp", None, "bop_quarterly"),
    "Trade balance (monthly)": ("goods_balance_usd_bn", None, "external_trade_monthly"),
    "Services exports growth": ("services_exports_yoy_pct", None, "external_trade_monthly"),
    "External earnings per $100": ("services_remittances_per_100_imports", None, "bop_quarterly"),
    "Machinery & electronics exports per $100 GDP": ("hs84_85_exports_per_100_gdp", "India", "machinery_exports_annual"),
    "FX reserves (level": ("reserves_usd_bn", None, "fx_reserves_weekly"),
    "FDI: India vs China": ("fdi_net_4q_usd_bn", None, "bop_quarterly"),
    "India external vulnerability": ("debt_to_gdp_pct", None, "external_debt_quarterly"),
    "DSP Capex Tracker — Imports of engineering goods": ("hs84_85_imports_yoy_pct", None, "external_trade_monthly"),
    # Flows & Funds agent
    "FPI flows by sector": ("equity_net_12m_usd_bn", "Financial Services", "fpi_sector_fortnightly"),
    "FPI debt flows incl. FAR": ("debt_12m_usd_bn", None, "fpi_debt_monthly"),
    "DII / MF net equity purchases": ("mf_equity_12m_usd_bn", None, "domestic_flows_monthly"),
    "MF equity + hybrid net inflows": ("equity_hybrid_12m_usd_bn", None, "mf_flows_monthly"),
    "Category flows vs category returns": ("smallcap_flow_pct_aum_12m", None, "mf_flows_monthly"),
    "Small cap AUM of active equity funds": ("smallcap_aum_lakh_cr", None, "mf_flows_monthly"),
    "Silver / gold ETF flows vs price": ("gold_silver_etf_net_cr", None, "mf_flows_monthly"),
    "Cumulative foreign investment flows": ("fpi_plus_fdi_4q_usd_bn", None, "foreign_flows_quarterly"),
    "Equity bought on leverage": ("mtf_book_lakh_cr", None, "mtf_daily"),
    "SIP gross inflows, SIP accounts": ("sip_gross_inflow_cr", None, "sip_demat_monthly"),
    "Retail participation: demat accounts": ("demat_accounts_mn", None, "sip_demat_monthly"),
    # Global & EM Equities agent
    "India USD relative performance vs MSCI EM": ("india_minus_em_36m_pa_pp", None, "msci_relative_monthly"),
    "Winner's curse": ("rank_corr_next_year", None, "winners_curse_annual"),
    "Gold returns vs local equity in EMs": ("equity_minus_gold_pp", "India", "gold_vs_equity_local"),
    "Global midcap vs largecap; EM vs ACWI": ("em_minus_acwi_12m_pp", None, "msci_relative_monthly"),
    "Growth vs value correlation; quality factor": ("us_value_12m_pct", None, "factor_returns_monthly"),
    "S&P 500 valuation journal": ("cape", None, "us_equity_valuation_monthly"),
    "US equity ERP": ("ey_minus_10y_pp", None, "us_equity_valuation_monthly"),
    "US stock price vs earnings 10Y differential": ("price_minus_eps_10y_cagr_pp", None, "us_equity_valuation_monthly"),
    "G3/G4 central bank balance sheets": ("g3_bs_yoy_pct", None, "global_liquidity_cycle_monthly"),
    "US consumer credit & durable PCE": ("consumer_credit_yoy_pct", None, "global_liquidity_cycle_monthly"),
    "NY Fed Global Supply Chain Pressure Index": ("gscpi", None, "global_liquidity_cycle_monthly"),
    "Global growth barometer / OECD CLI": ("oecd_cli_g20", None, "global_liquidity_cycle_monthly"),
    "US Treasury net marketable borrowing; TGA": ("tga_usd_bn", None, "global_liquidity_cycle_monthly"),
    # India Co. Fundamentals agent
    "India Co. EPS — long-run": ("eps_cagr_pct", "Last 15 years", "india_co_eps_quality"),
    "Broad India Inc. aggregate revenue": ("pat_ex_oneoffs_yoy_pct", None, "india_inc_quarterly"),
    "Revenue CAGR vs PAT CAGR by cycle": ("pat_minus_revenue_cagr_pp", None, "india_inc_annual"),
    "Corporate profit-to-GDP": ("profit_to_gdp_ex_oneoffs_pct", None, "india_inc_quarterly"),
    "PAT growth vs nominal GDP growth": ("pat_minus_gdp_growth_pp", None, "india_inc_quarterly"),
    "Sector contribution to aggregate profit growth": ("pat_growth_contrib_pp", "Financial Services", "india_inc_sectors_quarterly"),
    "Profit concentration (top 20": ("top20_profit_share_pct", None, "india_inc_quarterly"),
    "Number of firms reporting losses": ("pct_loss_making_firms", None, "india_inc_quarterly"),
    "Earnings \"multibaggers\" count": ("earnings_3x_firms", None, "india_earnings_multibaggers"),
    "Corporate wage bill growth": ("n500_wage_bill_yoy_pct", None, "india_inc_quarterly"),
    "Sector 5Y PAT and market-cap CAGR": ("pat_5y_cagr_pct", "Financial Services", "india_inc_sectors_quarterly"),
    "Aggregate PAT margin (BSE 500": ("n500_pat_margin_nonfin_pct", None, "india_inc_quarterly"),
    "Sector aggregate EBITDA margin": ("ebitda_margin_pctile", "All ex-financials", "india_inc_sectors_quarterly"),
    "Median operating margin": ("median_operating_margin_pct", None, "india_inc_quarterly"),
    "DuPont: asset turnover": ("asset_turnover_x", None, "india_inc_balance_halfyearly"),
    "DuPont: equity multiplier": ("equity_multiplier_x", None, "india_inc_balance_halfyearly"),
    "Operating cash flow margin": ("cfo_margin_pct", None, "india_inc_balance_halfyearly"),
    "Median debt / assets": ("median_debt_to_assets_pct", None, "india_inc_balance_halfyearly"),
    "Net debt (ex-financials)": ("net_debt_to_ebitda_x", None, "india_inc_balance_halfyearly"),
    "Median net debt / equity": ("nifty50_median_net_debt_to_equity_x", None, "india_inc_balance_halfyearly"),
    "Interest coverage (median EBIT": ("median_interest_cover_x", None, "india_inc_balance_halfyearly"),
    "BSE 500 / BSE Allcap capex": ("capex_5y_cagr_pct", None, "india_inc_balance_halfyearly"),
    "DSP Capex Tracker — BSE 500 capex": ("n500_capex_yoy_pct", None, "india_inc_balance_halfyearly"),
    "Market cap to GDP": ("mcap_to_gdp_pct", None, "india_mcap_to_gdp_monthly"),
    "SMID median TTM P/E": ("median_pe_ttm", "SMID (101-500)", "india_pe_bands_monthly"),
    "Distribution of NSE 500 by P/E band": ("pct_pe_over_60", "Top 500", "india_pe_bands_monthly"),
    "BSE Allcap: # companies by P/E band": ("median_roe_pct", "Over 60x", "india_pe_band_roe"),
    "Banks: operating profit growth; banks mcap": ("bank_operating_profit_yoy_pct", None, "india_inc_quarterly"),
    "Realty: BSE Realty net debt": ("net_debt_to_ebitda_x", "Realty", "india_inc_sector_balance_halfyearly"),
    "Industries with trough sales growth": ("pct_sectors_sales_below_gdp", None, "india_inc_quarterly"),
}


def override(metric):
    for k, v in OVERRIDE.items():
        if metric.startswith(k):
            return v
    return False


def slug(s):
    return "-".join(WORD.findall(s.lower()))[:70]


def owner_of(sec_code, dataset, reg):
    for a in reg.values():
        if dataset and dataset in a.get("datasets", []):
            return a["id"]
    for a in reg.values():
        if sec_code in a.get("sections", []):
            return a["id"]
    return None


def pick_column(entry, cols):
    built = entry.get("built") or ""
    for part in re.split(r"[;,]", built.split(":", 1)[1] if ":" in built else built):
        c = part.strip().split(" ")[0]
        if c in cols:
            return c
    toks = set(WORD.findall((entry["metric"]).lower())) - {"nifty", "india", "co", "the", "of", "vs", "and", "in", "to"}
    best, score = None, 0
    for c in cols:
        if c in SKIP:
            continue
        ct = set(c.split("_"))
        sc = len(toks & ct) + (0.5 if ("pctile" in ct) == ("percentile" in toks or "pctile" in toks) else 0)
        if sc > score:
            best, score = c, sc
    return best if score >= 1.5 else None


def fmt(v, col):
    if v is None:
        return "—"
    if "usd_bn" in col and "pct" not in col:
        return (("-" if v < 0 else "+") + f"${abs(v):,.1f}bn") if any(w in col for w in ("roll", "change", "balance", "current_account", "_net", "basic_bop")) else f"{'-' if v < 0 else ''}${abs(v):,.1f}bn"
    if "pct_aum" in col:
        return f"{v:+.1f}% of AUM"
    if "per_100" in col:
        return f"${v:,.1f} per $100"
    if "lakh_cr" in col:
        return (f"{'+' if v >= 0 else '−'}₹{abs(v):,.2f} lakh cr {'surplus' if v >= 0 else 'deficit'}" if "surplus" in col else f"₹{v:,.2f} lakh cr")
    if col.endswith("_cr") or "_cr_" in col:
        return f"₹{v:,.0f} cr"
    if col.startswith("pct_"):
        return f"{v:.0f}%"
    if "streak" in col:
        return f"{v:+.0f} days" if "days" in col else f"{v:.0f}"
    if col.startswith(("months_since", "days_since")) or col.endswith(("_highs", "_lows", "_windows", "_firms")):
        return f"{v:,.0f}"
    if "corr" in col:
        return f"{v:+.2f}"
    if col.endswith("_z"):
        return f"{v:+.2f}σ"
    if "wealth_multiple" in col or col.startswith("price_to_peak"):
        return f"{v:,.1f}x"
    if "contracts" in col:
        return f"{v:+,.0f}"
    if col.endswith("_0_10"):
        return f"{v:.1f}/10"
    if "pct_gdp" in col:
        return f"{v:.1f}% of GDP"
    if col.endswith("_pct") or col.endswith("_pp"):
        return f"{v:+.1f}{'%' if col.endswith('_pct') else ' pp'}" if any(w in col for w in ("yoy", "change", "growth", "cagr", "rel_", "premium", "drawdown")) or any(w in col for w in ("spread", "diff", "erp")) else f"{v:.1f}{'%' if col.endswith('_pct') else ' pp'}"
    if "pctile" in col:
        n = round(v); suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        return f"{n}{suf} pctile"
    if col.endswith("_x"):
        return f"{v:.2f}x"
    if col in ("pe", "pb") or col.endswith("_ratio") or col.startswith("beer"):
        return f"{v:.2f}x"
    return f"{v:,.2f}" if abs(v) < 1000 else f"{v:,.0f}"


def latest(series, col, idx):
    ci = series["columns"].index(col)
    ii = series["columns"].index("index") if "index" in series["columns"] else None
    for r in reversed(series["rows"]):
        if ii is not None and r[ii] != idx:
            continue
        if r[ci] is not None:
            return r[ci], r[0]
    return None, None


KPIS = [  # id, label, dataset, column, index, sub-column, unit
    ("eps", "India Co. EPS", "india_co_valuations_monthly", "eps", "NIFTY 50", "eps_yoy_pct", "₹"),
    ("pe", "India Co. P/E", "india_co_valuations_monthly", "pe", "NIFTY 50", "pe_pctile_full_hist", "x"),
    ("roe", "India Co. ROE", "india_co_valuations_monthly", "implied_roe_pct", "NIFTY 50", None, "%"),
    ("fpi", "FPI equity, 12M", "fpi_flows_monthly", "eq_usd_bn_roll12m", None, "roll12m_pctile", "$bn"),
    ("reer", "Rupee REER", "rupee_rates_inflation_monthly", "india_reer_bis_broad", None, "reer_pctile_since_1994", ""),
    ("usdinr", "USD/INR", "rupee_rates_inflation_monthly", "usdinr_month_end", None, "usdinr_yoy_pct", "₹"),
]


def headline(reg):
    out = []
    for kid, label, ds, col, idx, sub, unit in KPIS:
        ser = rj(DATA / "series" / f"{ds}.json")
        if not ser:
            continue
        c = ser["columns"]
        if col not in c:
            col = {"usdinr_month_end": "usdinr_monthly_avg"}.get(col, col)
            if col not in c:
                continue
        ci = c.index(col); si = c.index(sub) if sub else None; ii = c.index("index") if "index" in c else None
        pts = [[r[0], r[ci], r[si] if si is not None else None] for r in ser["rows"] if (ii is None or r[ii] == idx) and r[ci] is not None]
        if "partial_month" in c:
            pi = c.index("partial_month"); full = {r[0] for r in ser["rows"] if not r[pi]}
            pts = [p for p in pts if p[0] in full]
        out.append({"id": kid, "label": label, "dataset": ds, "column": col, "sub": sub, "unit": unit, "agent": ser["agent"],
                    "updated": ser["updated"], "points": pts})
    eps = rj(DATA / "series" / "india_co_eps_yearly.json")
    snap = rj(DATA / "series" / "valuation_snapshot.json")
    wj(DATA / "headline.json", {"updated": now(), "kpis": out, "eps_yearly": eps, "snapshot": snap})


def build():
    reg = registry()
    seed = rj(ROOT / "agents" / "catalog_seed.json")
    statuses = {a: rj(STATUS / "agents" / f"{a}.json", {"id": a, "state": "planned" if reg[a]["phase"] == "planned" else "pending"}) for a in reg}
    cache, out = {}, []
    for e in seed:
        sec_code = e["sec"][:2]
        m = re.search(r"([a-z0-9_]+)\.csv", e.get("built") or "")
        ds = m.group(1) if m else ("india_co_valuations_monthly" if (e.get("built") or "").split(":")[0].strip() in
                                    ("pb", "div_yield_pct", "erp_ey_minus_10y_pct", "beer_10y_over_ey") or (e.get("built") or "").startswith("pe_pctile") else None)
        ov0 = override(e["metric"])
        if ov0 and len(ov0) == 3:   # an explicit dataset beats the one named in the seed's 'built' note
            ds = ov0[2]
        if ds and ds not in cache:
            cache[ds] = rj(DATA / "series" / f"{ds}.json")
        ser = cache.get(ds) if ds else None
        owner = owner_of(sec_code, ds, reg)
        rec = {"id": slug(e["metric"]), "section": e["sec"], "metric": e["metric"], "definition": e["defn"], "free_source": e["free"],
               "paid_source": e["paid"], "frequency": e["freq"], "history": e["hist"], "gotcha": e["gotcha"], "netra": e.get("netra", ""),
               "netra_count": e.get("n", 0), "also_used_by": e.get("also", ""), "owner": owner, "dataset": ds,
               "latest_text": e["latest"], "as_of": None, "value": None, "column": None}
        if ser:
            idx = VAL_IDX
            mi = re.search(r"\((NIFTY[^)]*)\)", e.get("built") or "")
            if mi and "24" not in mi.group(1):
                idx = mi.group(1)
            ov = override(e["metric"])
            col = pick_column(e, ser["columns"]) if ov is False else ov[0]
            if ov and ov[1]:
                idx = ov[1]
            if col and col in ser["columns"]:
                v, per = latest(ser, col, idx)
                if v is not None:
                    pre = (idx + " ") if "index" in ser["columns"] and idx != VAL_IDX else ""
                    rec.update(value=v, as_of=per, column=col, index=idx if "index" in ser["columns"] else None,
                               latest_text=f"{pre}{fmt(v, col)}" + ("" if per == idx else f" ({per})"))
            rec["series_updated"] = ser.get("updated")
        has = rec["column"] is not None
        live = has and owner and reg[owner]["phase"] == "live" and statuses[owner].get("last_success")
        rec["status"] = "live" if live else ("snapshot" if has else "recipe")
        out.append(rec)
    wj(DATA / "catalog.json", {"updated": now(), "metrics": out})

    runs = {a: (rj(STATUS / "runs" / f"{a}.json", []) or [])[:30] for a in reg}
    counts = {}
    for r in out:
        counts.setdefault(r["owner"] or "unassigned", {"live": 0, "snapshot": 0, "recipe": 0})[r["status"]] += 1
    summary = {"updated": now(), "repo": rj(ROOT / "agents" / "registry.json")["repo"],
               "agents": [{**reg[a], "status": statuses[a], "runs": runs[a], "metrics": counts.get(a, {})} for a in reg],
               "events": sorted((e for f in (DATA / "events").glob("*.json") for e in (rj(f, []) or [])), key=lambda e: e["t"], reverse=True)[:60],
               "totals": {k: sum(c[k] for c in counts.values()) for k in ("live", "snapshot", "recipe")}}
    wj(STATUS / "summary.json", summary, 1)
    headline(reg)
    print("catalog:", summary["totals"], "| mapped:", sum(1 for r in out if r["column"]))


if __name__ == "__main__":
    build()
