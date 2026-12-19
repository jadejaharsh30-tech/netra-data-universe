"""Global & US agent: US debt stack (quarterly) and US rates, credit, liquidity, housing and labour (monthly). Source: FRED API."""
import sys
import pandas as pd
from .common import run_agent, session, write_series, set_status
from .fredlib import refresh, load, monthly as m, quarterly as q

AGENT = "global_us"
DEBT = ["QUSPAM770A", "QUSGAM770A", "QUSHAM770A", "QUSNAM770A", "GFDEGDQ188S", "GDP", "GFDEBTN", "FDHBFIN", "FDHBFRBN",
        "NCBDBIQ027S", "CMDEBT", "SLGSDODNS", "A091RC1Q027SBEA", "B935RC1Q027SBEA", "CP"]
RATES = ["DFII10", "BAMLH0A0HYM2", "T10Y2Y", "FEDFUNDS", "WALCL", "DTWEXBGS", "M2SL", "PCU33443344",
         "AAA10Y", "MORTGAGE30US", "JTSJOR"]


def debt_stack():
    us = pd.DataFrame({"private_nonfin_credit_pct_gdp_bis": q(load("QUSPAM770A")), "govt_credit_pct_gdp_bis": q(load("QUSGAM770A")),
                       "household_credit_pct_gdp_bis": q(load("QUSHAM770A")), "nonfin_corp_credit_pct_gdp_bis": q(load("QUSNAM770A")),
                       "federal_debt_pct_gdp": q(load("GFDEGDQ188S")), "nominal_gdp_usd_bn_saar": q(load("GDP")),
                       "federal_debt_usd_mn": q(load("GFDEBTN")), "foreign_held_federal_debt_usd_bn": q(load("FDHBFIN")),
                       "fed_held_federal_debt_usd_bn": q(load("FDHBFRBN")), "nf_corp_debt_usd_mn": q(load("NCBDBIQ027S")),
                       "household_debt_usd_mn": q(load("CMDEBT")), "state_local_debt_usd_mn": q(load("SLGSDODNS")),
                       "federal_interest_payments_usd_bn_saar": q(load("A091RC1Q027SBEA")),
                       "computers_peripherals_investment_usd_bn_saar": q(load("B935RC1Q027SBEA")), "corporate_profits_usd_bn_saar": q(load("CP"))})
    us["total_nonfin_credit_pct_gdp_bis"] = us["private_nonfin_credit_pct_gdp_bis"] + us["govt_credit_pct_gdp_bis"]
    us["foreign_share_of_federal_debt_pct"] = us["foreign_held_federal_debt_usd_bn"] * 1000 / us["federal_debt_usd_mn"] * 100
    us["federal_interest_pct_gdp"] = us["federal_interest_payments_usd_bn_saar"] / us["nominal_gdp_usd_bn_saar"] * 100
    us["corp_profits_pct_gdp"] = us["corporate_profits_usd_bn_saar"] / us["nominal_gdp_usd_bn_saar"] * 100
    ff = q(load("FEDFUNDS"))
    us["nominal_gdp_yoy_minus_fed_funds_pp"] = (us["nominal_gdp_usd_bn_saar"].pct_change(4) * 100) - ff.reindex(us.index)
    us = us.loc["1980":].dropna(how="all")
    us.index = us.index.to_period("Q").astype(str)
    return us.rename_axis("quarter").reset_index()


def rates():
    u = pd.DataFrame({"us_10y_real_tips_pct": m(load("DFII10"), "mean"), "us_hy_oas_pct": m(load("BAMLH0A0HYM2"), "mean"),
                      "us_10y_minus_2y_pp": m(load("T10Y2Y"), "mean"), "fed_funds_pct": m(load("FEDFUNDS")),
                      "fed_balance_sheet_usd_mn": m(load("WALCL")), "broad_dollar_index": m(load("DTWEXBGS"), "mean"),
                      "us_m2_usd_bn": m(load("M2SL")), "ppi_semiconductors_index": m(load("PCU33443344")),
                      "us_aaa_spread_over_10y_pp": m(load("AAA10Y"), "mean"), "us_30y_mortgage_rate_pct": m(load("MORTGAGE30US"), "mean"),
                      "us_job_openings_rate_pct": m(load("JTSJOR"))})
    u["us_m2_yoy_pct"] = u["us_m2_usd_bn"].pct_change(12, fill_method=None) * 100
    u["ppi_semis_yoy_pct"] = u["ppi_semiconductors_index"].pct_change(12, fill_method=None) * 100
    u["fed_bs_12m_change_usd_bn"] = u["fed_balance_sheet_usd_mn"].diff(12) / 1000
    u = u.loc[pd.Period("2000-01", "M"):].dropna(how="all")
    return u.rename_axis("month").reset_index().assign(month=lambda d: d["month"].astype(str))


def main():
    rows, fails, latest = refresh(AGENT, session(retries=1), DEBT + RATES)
    set_status(AGENT, task="Computing US debt stack and rates")
    d, r = debt_stack(), rates()
    write_series("us_debt_stack_quarterly", d, AGENT, "US debt stack — quarterly", "Q",
                 "BIS credit-to-GDP lags ~2 quarters; federal and NIPA series lag ~1 quarter.")
    write_series("us_rates_liquidity_monthly", r, AGENT, "US rates, credit spreads, liquidity, housing and labour — monthly", "M",
                 "Daily series are monthly averages; Fed balance sheet and M2 are month-end/level.")
    lq = d.dropna(subset=["federal_debt_pct_gdp"]).iloc[-1]; lm = r.dropna(subset=["us_hy_oas_pct"]).iloc[-1]
    ev = [{"kind": "data", "text": f"US federal debt {lq['federal_debt_pct_gdp']:.1f}% of GDP ({lq['quarter']}); interest "
                                   f"{d.dropna(subset=['federal_interest_pct_gdp']).iloc[-1]['federal_interest_pct_gdp']:.1f}% of GDP. "
                                   f"HY spread {lm['us_hy_oas_pct']:.2f}%, real 10Y {lm['us_10y_real_tips_pct']:.2f}% ({lm['month']})"}] if rows else []
    return {"rows": rows, "message": f"{len(DEBT + RATES) - len(fails)}/{len(DEBT + RATES)} FRED series, {rows} new observations",
            "data_through": max(latest.values()) if latest else None, "events": ev, "warnings": fails}


if __name__ == "__main__":
    sys.exit(run_agent(AGENT, main))
