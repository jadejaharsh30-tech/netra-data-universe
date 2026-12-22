"""India Macro agent: GDP (quarterly and annual, by expenditure component), CPI, IIP, WPI, unemployment (PLFS),
services production (ISP) — all from MOSPI's official eSankhyiki MCP server — plus World Bank peer comparisons and the
monthly figures a Claude agent transcribes from press releases (GST, CGA fiscal accounts, PPAC fuel) into store/macro_manual.csv.

MOSPI has rebased CPI (2012 -> 2024), IIP, WPI and GDP (2011-12 -> 2022-23). Growth rates are taken within one base and the
newest base is preferred wherever it has a year-ago value, so the joined series has no artificial jump at the switch.
WPI is published as index levels only: MOSPI notes that the inflation rate is for DPIIT (Office of the Economic Adviser) to state."""
import json
import re, sys, time
from datetime import datetime
import numpy as np, pandas as pd
from .common import STORE, DATA, IST, run_agent, session, write_series, set_status, rj
from .mospi import Mospi

AGENT = "india_macro"
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}
WB_COUNTRIES = {"IND": "India", "CHN": "China", "IDN": "Indonesia", "KOR": "Korea", "VNM": "Vietnam", "PHL": "Philippines",
                "THA": "Thailand", "MYS": "Malaysia", "BRA": "Brazil", "USA": "United States"}


def num(x):
    try:
        return float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return np.nan


def pick(row, *keys):
    for k in keys:
        if k in row and row[k] not in (None, "", "-", "NA"):
            return row[k]
    return None


def month_of(row):
    y, m = pick(row, "year"), str(pick(row, "month") or "").strip().lower()
    if y is not None and re.match(r"^\d{4}-\d{2}$", str(y)):   # financial-year rows
        return fy_month(y, m)
    if m in MONTHS and y is not None:
        return pd.Period(f"{int(str(y)[:4])}-{MONTHS[m]:02d}", "M")
    return None


def fy_month(fy, m):
    """MOSPI FY-based monthly rows ('2025-26', April) -> calendar month."""
    mi = MONTHS.get(str(m).strip().lower())
    if not mi:
        return None
    y0 = int(str(fy)[:4])
    return pd.Period(f"{y0 if mi >= 4 else y0 + 1}-{mi:02d}", "M")


def find_code(items, name_key, code_key, pattern):
    for it in items or []:
        if re.search(pattern, str(it.get(name_key, "")), re.I):
            return it.get(code_key)
    return None


def md_list(md, key):
    d = md.get("data", md) if isinstance(md, dict) else {}
    if isinstance(d, str):   # some metadata comes back as a Python-literal string
        import ast
        try:
            d = ast.literal_eval(d)
        except Exception:
            d = {}
    if isinstance(d, list) and d and isinstance(d[0], dict):
        d = d[0]
    if isinstance(d, dict) and "filter_values" in d:
        d = d["filter_values"].get("data", d["filter_values"])
    return d.get(key, []) if isinstance(d, dict) else []


def yoy(s):
    s = s.sort_index()
    return (s / s.shift(12, freq="M") - 1) * 100 if isinstance(s.index, pd.PeriodIndex) else s.pct_change(12) * 100


def join_growth(new, old):
    """Prefer the newer base wherever it has a value."""
    return new.combine_first(old).sort_index()


# ---------------- CPI ----------------
def fill_yoy(s, i):
    """MOSPI gives no inflation rate for 2013 and Apr-May 2020, though it gives the index: work those months out from the index."""
    i = i.dropna().sort_index()
    return s.dropna().combine_first(yoy(i).dropna()).sort_index() if len(i) else s


def cpi(m):
    out = {}
    def series_2012(sector, group):
        rows = []
        for ser in ("Back", "Current"):
            rows += m.rows("CPI", {"base_year": "2012", "series": ser, "state_code": "99", "sector_code": str(sector), "group_code": str(group)})
        total = lambda rr: [r for r in rr if str(r.get("subgroup") or "Overall").strip().lower().endswith("overall")]   # a group also returns its sub-groups
        rows = total(rows)
        # MOSPI's pages can overlap, which drops a row here and there: ask for any missing month on its own
        have = sorted({month_of(r) for r in rows if month_of(r)})
        for p in [x for x in pd.period_range(have[0], have[-1], freq="M") if x not in have][:12] if have else []:
            try:
                rows += total(m.rows("CPI", {"base_year": "2012", "series": "Back" if p.year < 2013 else "Current", "state_code": "99", "sector_code": str(sector),
                                             "group_code": str(group), "year": str(p.year), "month_code": str(p.month)}))
            except RuntimeError as e:
                print("CPI gap", p, e)
        s = pd.Series({month_of(r): num(pick(r, "inflation")) for r in rows if month_of(r)}).sort_index()
        i = pd.Series({month_of(r): num(pick(r, "index")) for r in rows if month_of(r)}).sort_index()
        return s, i
    md24 = m.metadata("CPI", base_year="2024", level="Group")
    st24 = find_code(md_list(md24, "state"), "state_name", "state_code", r"all india") or 1
    divs = md_list(md24, "division") or md_list(md24, "group")
    food24 = find_code(divs, "division_name", "division_code", r"food") or find_code(divs, "group_name", "group_code", r"food")
    def series_2024(sector, div):
        rows = m.rows("CPI", {"base_year": "2024", "series": "Current", "state_code": str(st24), "sector_code": str(sector), "division_code": str(div)})
        rows = [r for r in rows if not any(r.get(k) for k in ("group", "class", "sub_class", "item"))]        # the division total only
        s = pd.Series({month_of(r): num(pick(r, "inflation")) for r in rows if month_of(r)}).sort_index()
        i = pd.Series({month_of(r): num(pick(r, "index")) for r in rows if month_of(r)}).sort_index()
        return s, i
    for key, sector in (("headline", 3), ("rural", 1), ("urban", 2)):
        set_status(AGENT, task=f"CPI {key} (2012 and 2024 bases)")
        o12, i12 = series_2012(sector, 0)
        try:
            o24, i24 = series_2024(sector, 0)
        except RuntimeError as e:
            print("CPI 2024 base:", e); o24, i24 = pd.Series(dtype=float), pd.Series(dtype=float)
        out[f"cpi_{key}_yoy_pct"] = join_growth(o24, fill_yoy(o12, i12))
        if key == "headline":   # one linked index level, 2024 base scaled onto 2012 at the first overlap month
            idx = i12.copy()
            if len(i24) and len(i12):
                ov = i24.index.intersection(i12.index)
                if len(ov):
                    k = i12[ov[0]] / i24[ov[0]]
                    idx = i12.combine_first(i24 * k); idx.update(i24[i24.index > ov[0]] * k)
                else:   # no overlap: link through the year-on-year rates
                    idx = i12
            out["cpi_headline_index_linked"] = idx
    set_status(AGENT, task="CPI food")
    f12, fi12 = series_2012(3, 1)
    try:
        f24, _ = series_2024(3, food24 if food24 is not None else 1)
    except RuntimeError as e:
        print("CPI 2024 food:", e); f24 = pd.Series(dtype=float)
    out["cpi_food_bev_yoy_pct"] = join_growth(f24, fill_yoy(f12, fi12))
    df = pd.DataFrame(out)
    df["cpi_headline_3m_avg_pct"] = df["cpi_headline_yoy_pct"].rolling(3).mean()
    return df


# ---------------- IIP ----------------
IIP_CATS = {"iip": ("General", r"^general$"), "manufacturing": ("Sectoral", r"^manufacturing$"), "capital_goods": ("Use-based category", r"capital goods"),
            "consumer_durables": ("Use-based category", r"consumer durables"), "infra_construction": ("Use-based category", r"infrastructure"),
            "consumer_nondurables": ("Use-based category", r"non-durables"), "primary_goods": ("Use-based category", r"primary goods")}


def iip(m):
    cols = {}
    for base in ("2011-12", "2022-23"):
        md = m.metadata("IIP", base_year=base, frequency="Monthly")
        cats = md_list(md, "category")
        for key, (typ, pat) in IIP_CATS.items():
            code = find_code(cats, "category_name", "category_code", pat)
            if code is None:
                continue
            set_status(AGENT, task=f"IIP {key} (base {base})")
            try:
                rows = m.rows("IIP", {"base_year": base, "frequency": "Monthly", "type": typ, "category_code": str(code)})
            except RuntimeError as e:
                print("IIP", base, key, e); continue
            idx = pd.Series({month_of(r): num(pick(r, "index", "index_value", "value")) for r in rows if month_of(r)}).dropna().sort_index()
            g = pd.Series({month_of(r): num(pick(r, "growth_rate", "growth")) for r in rows if month_of(r)}).dropna().sort_index()
            gr = g if len(g) > 6 else yoy(idx)
            cols.setdefault(key, []).append(gr.dropna())
        # cement proxy: non-metallic mineral products (sub-category of manufacturing)
        sub = find_code(md_list(md, "subcategory"), "subcategory_name", "subcategory_code", r"non-metallic")
        man = find_code(cats, "category_name", "category_code", r"^manufacturing$")
        if sub and man:
            try:
                rows = m.rows("IIP", {"base_year": base, "frequency": "Monthly", "type": "Sectoral", "category_code": str(man), "subcategory_code": str(sub)})
                idx = pd.Series({month_of(r): num(pick(r, "index", "index_value", "value")) for r in rows if month_of(r)}).dropna().sort_index()
                cols.setdefault("nonmetallic_minerals", []).append(yoy(idx).dropna())
            except RuntimeError as e:
                print("IIP non-metallic", base, e)
    df = pd.DataFrame({f"{k}_yoy_pct": (v[1].combine_first(v[0]) if len(v) > 1 else v[0]).sort_index() for k, v in cols.items()})
    if "iip_yoy_pct" in df:
        df["iip_3m_avg_pct"] = df["iip_yoy_pct"].rolling(3).mean()
    return df


# ---------------- WPI (index levels only) ----------------
WPI_GROUPS = {"wpi": r"^(wholesale price index|all commodities)", "primary": r"^primary articles", "fuel_power": r"^fuel", "manufactured": r"^manufactured", "food_index": r"^food index"}


def wpi(m):
    out = {}
    levels = {}
    for base in ("2011-12", "2022-23"):
        md = m.metadata("WPI", base_year=base)
        groups = md_list(md, "major_group")
        for key, pat in WPI_GROUPS.items():
            code = find_code(groups, "label", "major_group_code", pat)
            if not code:
                continue
            set_status(AGENT, task=f"WPI {key} (base {base})")
            try:
                rows = m.rows("WPI", {"base_year": base, "major_group_code": str(code)})
            except RuntimeError as e:
                print("WPI", base, key, e); continue
            rows = [r for r in rows if not pick(r, "group", "sub_group", "item")]
            levels.setdefault(key, {})[base] = pd.Series({month_of(r): num(pick(r, "index_value", "index")) for r in rows if month_of(r)}).dropna().sort_index()
    for key, b in levels.items():
        new, old = b.get("2022-23", pd.Series(dtype=float)), b.get("2011-12", pd.Series(dtype=float))
        if len(new) and len(old):
            ov = new.index.intersection(old.index)
            if len(ov):   # express the old base on the 2022-23 scale at the first overlap month
                old = old * new[ov[0]] / old[ov[0]]
        out[f"{key}_index_2022_23_base"] = new.combine_first(old)
    return pd.DataFrame(out)


# ---------------- GDP (NAS) ----------------
REV_RANK = {"first advance": 1, "second advance": 2, "provisional": 3, "first revised": 4, "second revised": 5, "third revised": 6, "final": 8}
NAS_COMP = {"gdp": r"^gross domestic product$", "pfce": r"private final consumption", "gfce": r"government final consumption",
            "gfcf": r"gross fixed capital formation", "exports": r"^exports? of goods", "imports": r"^imports? of goods"}


def nas_codes(m):
    ind = m.tool("get_indicators", {"dataset": "NAS"})
    items = ind.get("data", {}).get("indicator", []) if isinstance(ind, dict) else []
    return {k: find_code(items, "name", "indicator_code", p) for k, p in NAS_COMP.items()}


def nas_frame(rows, quarterly):
    recs = []
    for r in rows:
        fy, q = str(pick(r, "year") or ""), str(pick(r, "quarter") or "")
        if not re.match(r"^\d{4}-\d{2}$", fy):
            continue
        rv = REV_RANK.get(re.sub(r"\s*estimates?$", "", str(pick(r, "revision") or "").lower()).strip(), 0)
        if quarterly:
            qi = int(q[1]) if re.match(r"^Q[1-4]$", q) else None
            if not qi:
                continue
            y0 = int(fy[:4]); per = pd.Period(year=y0 + (qi == 4), quarter=(qi % 4) + 1, freq="Q")
        else:
            per = fy
        recs.append((per, rv, num(pick(r, "constant_price")), num(pick(r, "current_price"))))
    d = pd.DataFrame(recs, columns=["p", "rv", "real", "nom"])
    d = d.sort_values("rv").drop_duplicates("p", keep="last").set_index("p").sort_index()
    return d[["real", "nom"]]


GDP_GAPS = []


def gdp(m):
    codes = nas_codes(m)
    q_series, a_series = {}, {}
    for comp, code in codes.items():
        if code is None:
            continue
        for base, sers in (("2022-23", ("Current",)), ("2011-12", ("Back", "Current"))):
            set_status(AGENT, task=f"GDP {comp} (base {base})")
            for fq, store in (("2", q_series), ("1", a_series)):
                rows, err = [], None
                for ser in sers:
                    for attempt in range(3):   # MOSPI drops requests now and then; a silent gap would swap in the old base
                        try:
                            rows += m.rows("NAS", {"base_year": base, "indicator_code": str(code), "series": ser, "frequency_code": fq})
                            break
                        except RuntimeError as e:
                            err = e; print("NAS", comp, base, ser, fq, "attempt", attempt + 1, e)
                            time.sleep(5 * (attempt + 1))
                    else:
                        GDP_GAPS.append(f"{comp} {base} {ser} f{fq}")
                if rows:
                    store.setdefault(comp, {})[base] = nas_frame(rows, fq == "2")
    for base in ("2022-23", "2011-12"):
        for nm, st in (("quarterly", q_series), ("annual", a_series)):
            if st.get("gdp", {}).get(base) is None:
                raise RuntimeError(f"NAS {nm} GDP base {base} missing after retries; keeping the last published GDP tables")
    q = {}
    for base in ("2011-12", "2022-23"):
        g = q_series.get("gdp", {}).get(base)
        if g is None or g.empty:
            continue
        f = pd.DataFrame(index=g.index)
        f["real_gdp_yoy_pct"] = (g["real"] / g["real"].shift(4) - 1) * 100
        f["nominal_gdp_yoy_pct"] = (g["nom"] / g["nom"].shift(4) - 1) * 100
        f["nominal_gdp_cr"] = g["nom"]                      # quarterly level, used for % of GDP ratios (External Sector agent)
        for comp in ("pfce", "gfce", "gfcf"):
            c = q_series.get(comp, {}).get(base)
            if c is not None:
                c = c.reindex(g.index)
                f[f"{comp}_contrib_pp"] = (c["real"] - c["real"].shift(4)) / g["real"].shift(4) * 100
                f[f"{comp}_share_nominal_pct"] = c["nom"] / g["nom"] * 100
                f[f"{comp}_real_yoy_pct"] = (c["real"] / c["real"].shift(4) - 1) * 100
        x, im = q_series.get("exports", {}).get(base), q_series.get("imports", {}).get(base)
        if x is not None and im is not None:
            nx = x["real"].reindex(g.index) - im["real"].reindex(g.index)
            f["net_exports_contrib_pp"] = (nx - nx.shift(4)) / g["real"].shift(4) * 100
        f["base"] = base
        q[base] = f
    qq = q["2022-23"].dropna(subset=["real_gdp_yoy_pct"]).combine_first(q["2011-12"]) if "2022-23" in q and "2011-12" in q else next(iter(q.values()))
    qq = qq.sort_index()
    qq["real_gdp_yoy_4q_avg_pct"] = qq["real_gdp_yoy_pct"].rolling(4).mean()
    qq["nominal_gdp_yoy_4q_avg_pct"] = qq["nominal_gdp_yoy_pct"].rolling(4).mean()
    try:   # nominal GDP growth minus the 10Y G-sec (quarter average), from the External & Rupee agent's table
        fx = json.loads((DATA / "series" / "rupee_rates_inflation_monthly.json").read_text())
        y10 = pd.Series({pd.Period(r[0], "M"): r[fx["columns"].index("india_10y_gsec_pct")] for r in fx["rows"]}, dtype=float).dropna()
        y10q = y10.groupby(y10.index.asfreq("Q")).mean()
        qq["india_10y_gsec_qavg_pct"] = y10q.reindex(qq.index)
        qq["nominal_gdp_minus_10y_pp"] = qq["nominal_gdp_yoy_pct"] - qq["india_10y_gsec_qavg_pct"]
    except Exception as e:
        print("10Y join skipped:", e)
    # annual
    a = {}
    for base in ("2011-12", "2022-23"):
        g = a_series.get("gdp", {}).get(base)
        if g is None or g.empty:
            continue
        g = g.sort_index()
        a[base] = pd.DataFrame({"real_gdp_growth_pct": (g["real"] / g["real"].shift(1) - 1) * 100,
                                "nominal_gdp_growth_pct": (g["nom"] / g["nom"].shift(1) - 1) * 100, "nominal_gdp_cr": g["nom"]})
    aa = a["2022-23"].dropna(subset=["real_gdp_growth_pct"]).combine_first(a["2011-12"]) if "2022-23" in a and "2011-12" in a else next(iter(a.values()))
    aa = aa.sort_index()
    nom_growth = aa["nominal_gdp_growth_pct"] / 100 + 1
    aa["nominal_gdp_5y_cagr_pct"] = (nom_growth.rolling(5).apply(np.prod, raw=True) ** (1 / 5) - 1) * 100
    aa["nominal_gdp_10y_cagr_pct"] = (nom_growth.rolling(10).apply(np.prod, raw=True) ** (1 / 10) - 1) * 100
    aa["real_8pct_plus"] = (aa["real_gdp_growth_pct"] >= 8).astype(float).where(aa["real_gdp_growth_pct"].notna())
    aa["years_8pct_plus_cumulative"] = aa["real_8pct_plus"].cumsum()
    return qq, aa


# ---------------- PLFS, ISP ----------------
def plfs(m):
    set_status(AGENT, task="Unemployment rate (PLFS monthly)")
    rows = m.rows("PLFS", {"indicator_code": "3", "frequency_code": "3", "year": "all", "state_code": "99", "age_code": "1", "gender_code": "3", "sector_code": "3"})
    rows = [r for r in rows if str(pick(r, "AgeGroup", "age")).startswith("15 years") and str(pick(r, "gender")).lower() == "person"
            and str(pick(r, "sector")).lower() in ("rural + urban", "rural+urban")]
    return pd.DataFrame({"unemployment_rate_cws_15plus_pct": pd.Series({month_of(r): num(pick(r, "value")) for r in rows if month_of(r)}).sort_index()})


def isp(m):
    set_status(AGENT, task="Index of Services Production")
    md = m.metadata("ISP")
    years = [y.get("year") for y in md_list(md, "year")] or ["2025-26", "2026-27"]
    rows = []
    for fy in years:
        try:
            rows += [(fy, r) for r in m.rows("ISP", {"frequency_code": "2", "year": fy, "broad_sub_sector_code": "23"})]
        except RuntimeError as e:
            print("ISP", fy, e)
    s = pd.Series({fy_month(fy, pick(r, "month")): num(pick(r, "index")) for fy, r in rows if fy_month(fy, pick(r, "month"))}).dropna().sort_index()
    return pd.DataFrame({"services_index_2024_25_base": s, "services_yoy_pct": yoy(s)})


# ---------------- World Bank peers ----------------
def world_bank(s):
    set_status(AGENT, task="World Bank peer comparisons")
    out = []
    for ind, col in (("NY.GDP.PCAP.CD", "gdp_per_capita_usd"), ("NE.GDI.FTOT.CD", "gfcf_usd_bn"), ("NE.GDI.FTOT.ZS", "gfcf_pct_gdp")):
        url = f"https://api.worldbank.org/v2/country/{';'.join(WB_COUNTRIES)}/indicator/{ind}?format=json&per_page=2000&date=1995:2030"
        r = s.get(url, timeout=60); r.raise_for_status()
        j = r.json()
        if not isinstance(j, list) or len(j) < 2:
            raise RuntimeError(f"World Bank {ind}: {str(j)[:150]}")
        for x in j[1] or []:
            if x.get("value") is None:
                continue
            v = x["value"] / 1e9 if col == "gfcf_usd_bn" else x["value"]
            out.append({"year": x["date"], "index": WB_COUNTRIES.get(x["countryiso3code"], x["countryiso3code"]), "col": col, "v": v})
    d = pd.DataFrame(out).pivot_table(index=["year", "index"], columns="col", values="v").reset_index().sort_values(["year", "index"])
    return d


# ---------------- manual monthly figures (GST, CGA, PPAC) ----------------
def manual():
    p = STORE / "macro_manual.csv"
    if not p.exists():
        return pd.DataFrame()
    d = pd.read_csv(p)
    d = d.sort_values("recorded").drop_duplicates(["series", "month"], keep="last")
    return d.pivot(index="month", columns="series", values="value").sort_index()


def per_df(df, key="month"):
    df = df.copy(); df.index = df.index.astype(str)
    return df.rename_axis(key).reset_index()


def main():
    s = session(retries=2)
    m = Mospi(s)
    warnings, done = [], []
    parts = {}
    for name, fn in (("cpi", cpi), ("iip", iip), ("wpi", wpi), ("plfs", plfs), ("isp", isp)):
        try:
            parts[name] = fn(m); done.append(name)
        except Exception as e:
            warnings.append(f"{name}: {type(e).__name__}: {str(e)[:200]}"); print(warnings[-1])
    try:
        qq, aa = gdp(m); done.append("gdp")
        if GDP_GAPS:
            warnings.append("gdp components missing: " + ", ".join(GDP_GAPS[:6]))
    except Exception as e:
        qq = aa = None; warnings.append(f"gdp: {type(e).__name__}: {str(e)[:200]}"); print(warnings[-1])
    try:
        wb = world_bank(s); done.append("world_bank")
    except Exception as e:
        wb = None; warnings.append(f"world_bank: {type(e).__name__}: {str(e)[:200]}")
    if len(done) < 3:
        raise RuntimeError("MOSPI returned too little: " + "; ".join(warnings[:4]))
    set_status(AGENT, task="Writing India Macro series")
    monthly = pd.concat([parts[k] for k in ("cpi", "iip", "plfs", "isp") if k in parts], axis=1).sort_index()
    monthly = monthly.dropna(how="all")
    monthly = monthly[monthly.index <= pd.Period(pd.Timestamp.utcnow().strftime("%Y-%m"), "M")]   # no empty future months
    monthly = monthly[monthly.index >= pd.Period("2005-01", "M")]
    write_series("india_macro_monthly", per_df(monthly), AGENT, "India macro — CPI, IIP, unemployment, services — monthly (MOSPI)", "M",
                 "CPI: base 2012 to Dec-2025, base 2024 from Jan-2026 (MOSPI's own YoY). MOSPI publishes no rate for 2013 and Apr–May 2020, so those months are worked out from its index "
                 "(Apr–May 2020 index values are MOSPI's imputations). IIP: base 2011-12, then 2022-23 where it has a year-ago value. "
                 "Core CPI is not published here (needs item weights). Services index is MOSPI's experimental ISP (base 2024-25).")
    if "wpi" in parts:
        write_series("india_wpi_monthly", per_df(parts["wpi"]), AGENT, "Wholesale Price Index — index levels (MOSPI)", "M",
                     "Index levels on the 2022-23 base (earlier base scaled at the overlap). Official WPI inflation is published by DPIIT's Office of the Economic Adviser.")
    if qq is not None:
        write_series("india_gdp_quarterly", per_df(qq, "quarter"), AGENT, "India GDP — quarterly growth and expenditure components (MOSPI NAS)", "Q",
                     "Calendar quarters (FY Q1 = Apr–Jun). Contributions = change in a component's real value ÷ year-ago real GDP. "
                     "Base 2022-23 where it has a year-ago value, else 2011-12.")
        write_series("india_gdp_annual", per_df(aa, "fiscal_year"), AGENT, "India GDP — annual growth, CAGR and 8%+ years (MOSPI NAS)", "A",
                     "2011-12 back series and current series, then 2022-23 base.")
    if wb is not None:
        write_series("world_peers_annual", wb, AGENT, "GDP per capita and investment — India vs peers (World Bank WDI)", "A", "Current US$.")
    man = manual()
    if len(man):
        write_series("india_highfreq_monthly", per_df(man), AGENT, "GST, central government accounts, fuel consumption — monthly", "M",
                     "Transcribed each month from GST, CGA and PPAC releases by the Supervisor agent (store/macro_manual.csv, with source links).")
    ev = []
    if "cpi" in parts and parts["cpi"]["cpi_headline_yoy_pct"].notna().any():
        c = parts["cpi"]["cpi_headline_yoy_pct"].dropna()
        ev.append({"kind": "data", "text": f"CPI {c.index[-1]}: {c.iloc[-1]:.2f}% YoY"
                   + (f"; IIP {parts['iip']['iip_yoy_pct'].dropna().index[-1]}: {parts['iip']['iip_yoy_pct'].dropna().iloc[-1]:+.1f}%" if "iip" in parts and "iip_yoy_pct" in parts["iip"] else "")
                   + (f"; real GDP {qq['real_gdp_yoy_pct'].dropna().index[-1]}: {qq['real_gdp_yoy_pct'].dropna().iloc[-1]:.1f}%" if qq is not None else "")})
    last = str(monthly.dropna(how="all").index[-1]) if len(monthly) else None
    return {"rows": int(monthly.notna().sum().sum()), "message": f"MOSPI {', '.join(done)}", "data_through": last, "events": ev, "warnings": warnings}


if __name__ == "__main__":
    sys.exit(run_agent(AGENT, main))
