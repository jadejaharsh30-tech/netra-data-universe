"""Rates & Credit agent.

Sources (all reachable from GitHub runners):
  * RBI press releases (rbi.org.in), listed month by month from the press-release archive:
      - Money Market Operations (daily): overnight rates, net LAF liquidity, variable-rate repo outstanding
      - Scheduled Banks' Statement of Position (fortnightly): deposits, credit, food credit, G-sec holdings
      - Sectoral Deployment of Bank Credit (monthly Excel): credit by sector
      - Money Supply (fortnightly Excel): M3
  * BIS statistics API: policy repo rate, credit to the private non-financial sector, credit-to-GDP gap, debt-service ratio
  * Other agents' tables: India 10Y G-sec (External & Rupee), CPI (India Macro), total market cap (Ownership)

History is backfilled a few years per run (time budget); the newest releases are read first.
"""
import html as H
import io
import json
import re
import sys
import time
from datetime import datetime

import numpy as np
import pandas as pd

from . import common
from .common import DATA, run_agent, session, write_series, set_status, load_table, save_table

common.PARTS.setdefault("rates_mmo", ("date", 4))   # daily liquidity store: one CSV per year

AGENT = "rates"
BASE = "https://www.rbi.org.in/Scripts/"
LIST = BASE + "BS_PressReleaseDisplay.aspx"
FLOOR = (2008, 1)               # how far back the archive is listed
BUDGET_S = 24 * 60              # stop fetching releases after this many seconds; the rest waits for the next run
KINDS = {"mmo": r"^money market operations as on", "scb": r"statement of position in india",
         "ms": r"money supply for the fortnight", "sect": r"^sectoral deployment of bank credit"}
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}
T0 = time.time()


# ---------------- helpers ----------------
def num(x):
    if x is None:
        return np.nan
    if isinstance(x, (int, float, np.floating)) and not isinstance(x, bool):
        return float(x)
    t = str(x).strip().replace(",", "").replace("\u2212", "-").rstrip("*#$£@Â¥").strip()
    return float(t) if re.fullmatch(r"-?\d+(\.\d+)?", t) else np.nan


def cell_pair(x):
    """'19167252.99 (19016793.79)' -> (19167252.99, 19016793.79); plain numbers -> (v, nan)."""
    t = str(x).replace(",", "")
    m = re.match(r"\s*(-?\d+(?:\.\d+)?)", t)
    if not m:
        return np.nan, np.nan
    p = re.search(r"\((-?\d+(?:\.\d+)?)\)", t[m.end():])
    return float(m.group(1)), (float(p.group(1)) if p else np.nan)


def rows(page):
    out = []
    for tr in re.findall(r"<tr.*?</tr>", page, re.S | re.I):
        cells = [re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
        cells = [c for c in cells if c]
        if cells:
            out.append(cells)
    return out


def title_date(title):
    m = re.search(r"([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})", title)
    if m and m.group(1).lower() in MONTHS:
        return pd.Timestamp(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
    return None


def title_month(title):
    m = re.search(r"([A-Za-z]+),?\s+(\d{4})\s*$", title.strip())
    if m and m.group(1).lower() in MONTHS:
        return f"{m.group(2)}-{MONTHS[m.group(1).lower()]:02d}"
    return None


def unit_mult(text):
    return 100.0 if re.search(r"amount in[^)]{0,30}billion|\(rs\.?\s*billion\)|\(₹\s*billion\)|billions of", text, re.I) else 1.0


def budget_left():
    return BUDGET_S - (time.time() - T0)


# ---------------- release index ----------------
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
            t = H.unescape(re.sub(r"\s+", " ", t)).strip()
            for k, pat in KINDS.items():
                if re.search(pat, t.lower()):
                    found.append({"prid": int(pid), "kind": k, "title": t, "listed": f"{y}-{m:02d}"})
        time.sleep(0.4)
    return found


def update_index(s):
    set_status(AGENT, task="Listing RBI press releases")
    page = s.get(LIST, timeout=45).text
    hidden = dict(re.findall(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', page))
    idx = load_table("rates_releases", pd.DataFrame(columns=["prid", "kind", "title", "listed", "status", "tries"]))
    done_months = set(idx["listed"].astype(str)) if len(idx) else set()
    today = pd.Timestamp.today()
    cur = [(today.year, today.month), ((today - pd.DateOffset(months=1)).year, (today - pd.DateOffset(months=1)).month)]
    back = []
    y, m = (today - pd.DateOffset(months=2)).year, (today - pd.DateOffset(months=2)).month
    while (y, m) >= FLOOR:
        if f"{y}-{m:02d}" not in done_months:
            back.append((y, m))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    back = back[:36]                                   # at most three years of listings per run
    new = list_months(s, cur + back, hidden)
    nd = pd.DataFrame(new)
    if len(nd):
        nd["status"], nd["tries"] = "", 0
        idx = pd.concat([idx, nd[~nd["prid"].isin(idx["prid"])]], ignore_index=True) if len(idx) else nd
    # remember months listed with no matching release too (so they are not re-listed)
    marks = pd.DataFrame([{"prid": -(yy * 100 + mm), "kind": "month", "title": "", "listed": f"{yy}-{mm:02d}", "status": "listed", "tries": 0}
                          for yy, mm in back if f"{yy}-{mm:02d}" not in set(nd["listed"] if len(nd) else [])])
    if len(marks):
        idx = pd.concat([idx, marks[~marks["prid"].isin(idx["prid"])]], ignore_index=True)
    idx["prid"] = idx["prid"].astype(int)
    save_table("rates_releases", idx.sort_values("prid"))
    return idx, len(back)


# ---------------- parsers ----------------
def parse_mmo(page, title):
    d = title_date(title)
    R = rows(page)
    txt = " ".join(" | ".join(r) for r in R[:12])
    mult = unit_mult(txt)
    rec = {"date": d.strftime("%Y-%m-%d") if d is not None else None}
    in_ops, cur, slf_done = False, None, False
    derived = 0.0; derived_n = 0
    vrepo = 0.0
    for r in R:
        lab = r[0].lower()
        nums = [num(c) for c in r[1:]]
        nums = [v for v in nums if not np.isnan(v)]
        if lab.startswith("a. overnight segment") and "overnight_war" not in rec and len(r) > 2:
            rec["overnight_war"] = num(r[2])
        elif re.match(r"i\.\s*call money", lab) and "call_rate" not in rec and len(r) > 2:
            rec["call_vol_cr"] = num(r[1]) * mult; rec["call_rate"] = num(r[2])
        elif re.match(r"ii\.\s*(triparty repo|cblo)", lab) and "triparty_rate" not in rec and len(r) > 2:
            rec["triparty_rate"] = num(r[2])
        if "net liquidity injected" in lab and nums:
            if "including today" in lab or lab.startswith("f."):
                rec["net_liq_cr"] = nums[-1] * mult; rec["net_liq_source"] = "reported"
        if "net durable liquidity" in lab and nums:
            rec["durable_liq_cr"] = nums[-1] * mult
        if "rbi operations" in lab:
            in_ops = True; continue
        if lab.startswith(("reserve position", "of which")) or "cash reserves position" in lab:
            in_ops = False
        if not in_ops:
            continue
        # classify the current label (continuation rows start with a date)
        is_cont = bool(re.match(r"^(mon|tue|wed|thu|fri|sat|sun)?,?\s*\d{1,2}/\d{1,2}/\d{4}", lab))
        if not is_cont:
            if "reverse repo" in lab or re.match(r"^4\.\s*sdf", lab) or "standing deposit" in lab:
                cur = "rev"
            elif re.match(r"^2\.\s*variable rate", lab):
                cur = "varhdr"
            elif re.match(r"^1\.\s*fixed rate", lab):
                cur = "fixhdr"
            elif re.match(r"^\(a\)\s*repo", lab):
                cur = "vrepo" if cur in ("varhdr",) else "repo"
            elif "repo" in lab and "variable" in lab:
                cur = "vrepo"
            elif re.match(r"^\(ii\.[ab]\)", lab) and cur == "vrepo":
                cur = "vrepo"
            elif "repo" in lab or "long term repo" in lab or "long-term repo" in lab:
                cur = "repo"
            elif "marginal standing" in lab or re.match(r"^3\.\s*msf", lab):
                cur = "msf"
            elif "standing liquidity facility" in lab:
                cur = "slf"
            elif re.match(r"^(i|ii)\.\s*(today|outstanding)", lab):
                cur = None
            elif "net liquidity" in lab:
                cur = None
            else:
                cur = cur if cur in ("varhdr", "fixhdr") else None
        if not nums or cur in (None, "varhdr", "fixhdr"):
            continue
        amt = nums[-2] if len(nums) >= 2 else nums[-1]
        if cur == "slf":
            if slf_done:
                continue
            amt = nums[0]; slf_done = True
        if cur == "rev":
            derived -= amt
        else:
            derived += amt
        derived_n += 1
        if cur == "vrepo":
            vrepo += amt
        if cur == "msf" and "msf_cr" not in rec and not is_cont:
            rec["msf_cr"] = amt * mult
            if len(nums) >= 2 and 0 < nums[-1] < 20:
                rec["msf_rate"] = nums[-1]
        if cur == "rev" and ("sdf" in lab or "standing deposit" in lab) and "sdf_cr" not in rec:
            rec["sdf_cr"] = amt * mult
            if len(nums) >= 2 and 0 < nums[-1] < 20:
                rec["sdf_rate"] = nums[-1]
    if "net_liq_cr" not in rec and derived_n:
        rec["net_liq_cr"] = derived * mult; rec["net_liq_source"] = "derived"
    rec["var_repo_outstanding_cr"] = vrepo * mult
    return rec if rec["date"] and ("call_rate" in rec or "net_liq_cr" in rec) else None


def parse_scb(page, title):
    d = title_date(title)
    R = rows(page)
    mult = unit_mult(" ".join(" | ".join(r) for r in R[:12]))
    rec = {"date": d.strftime("%Y-%m-%d") if d is not None else None}
    food_next = False
    for r in R:
        if re.fullmatch(r"[IVX]+", r[0]) and len(r) > 1:
            lab, vals = r[1].lower(), r[2:]
        else:
            lab, vals = r[0].lower(), r[1:]
        if "food credit outstanding" in lab:
            food_next = True; continue
        if len(vals) < 3:
            continue
        p = [cell_pair(v) for v in vals[:3]]
        if lab.startswith("a) deposits (other than from banks)") and "deposits_cr" not in rec:
            rec.update(deposits_ya_cr=p[0][0] * mult, deposits_cr=p[2][0] * mult, deposits_xm_cr=p[2][1] * mult)
        elif lab.startswith("bank credit") and "credit_cr" not in rec:
            rec.update(credit_ya_cr=p[0][0] * mult, credit_cr=p[2][0] * mult, credit_xm_cr=p[2][1] * mult)
        elif lab.startswith("a) central & state govt") and "gsec_cr" not in rec:
            rec.update(gsec_ya_cr=p[0][0] * mult, gsec_cr=p[2][0] * mult)
        elif food_next and lab.startswith("scheduled commercial banks"):
            rec.update(food_ya_cr=p[0][0] * mult, food_cr=p[2][0] * mult); food_next = False
    return rec if rec["date"] and "credit_cr" in rec and "deposits_cr" in rec else None


SECT = [("bank_credit", r"^(gross )?bank credit"), ("non_food", r"^non-?food credit"), ("agriculture", r"^agriculture"),
        ("industry", r"^industry"), ("msme_small", r"^micro (and|&) small$"), ("large_industry", r"^large$"),
        ("services", r"^services$"), ("nbfc", r"^non-banking financial"), ("commercial_real_estate", r"^commercial real estate"),
        ("personal_loans", r"^personal loans"), ("consumer_durables", r"^consumer durables"),
        ("housing", r"^housing(\s*\(incl|$)"), ("credit_card", r"^credit card"), ("vehicle_loans", r"^vehicle loans"),
        ("gold_loans", r"gold jewellery"), ("other_personal", r"^other personal loans"), ("infrastructure", r"^infrastructure$"),
        ("construction", r"^construction$")]


def clean_label(x):
    t = re.sub(r"\s+", " ", str(x)).strip()
    t = re.sub(r"^([IVX]+\.|\d+(\.\d+)*\.?|\([ivx]+\))\s*", "", t)
    return re.sub(r"\d+$", "", t).strip().lower()


def parse_sect(content, ext, title):
    month = title_month(title)
    sheets = pd.read_excel(io.BytesIO(content), sheet_name=None, header=None, engine="xlrd" if ext == "xls" else "openpyxl")
    out, seen = [], set()
    for df in sheets.values():
        head = " ".join(str(v) for v in df.head(6).values.ravel() if isinstance(v, str))
        mult = unit_mult(head)
        vals = df.values
        yoy_start = None
        for hr in vals[:10]:
            hit = [j for j, v in enumerate(hr) if isinstance(v, str) and "year-on-year" in v.lower()]
            if hit:
                yoy_start = hit[0]; break
        for i in range(len(vals)):
            row = vals[i]
            li = next((j for j, v in enumerate(row) if isinstance(v, str) and re.search(r"[A-Za-z]{3}", v)
                       and not re.fullmatch(r"\s*[IVXivx]+\.?\s*", v)), None)
            if li is None:
                continue
            lab = clean_label(row[li])
            key = next((k for k, p in SECT if re.search(p, lab)), None)
            if not key or key in seen:
                continue
            pos = [(j, num(v)) for j, v in enumerate(row) if j > li and not np.isnan(num(v))]
            if yoy_start is not None:
                lv = [p for p in pos if p[0] < yoy_start]
                yy = [p for p in pos if p[0] >= yoy_start]
                if not lv or len(yy) < 2:
                    continue
                level, (yoy_col, yoy) = lv[-1][1], yy[1]
            elif len(pos) >= 7:
                level, (yoy_col, yoy) = pos[4][1], pos[6]
            else:
                continue
            seen.add(key)
            xm = np.nan
            if i + 1 < len(vals):
                nxt = vals[i + 1]
                if yoy_col < len(nxt) and isinstance(nxt[yoy_col], str):
                    m = re.search(r"\((-?\d+(?:\.\d+)?)\)", nxt[yoy_col])
                    xm = float(m.group(1)) if m else np.nan
            out.append({"month": month, "series": key, "level_cr": level * mult, "yoy_pct": yoy, "yoy_xm_pct": xm})
    return out if month else []


def parse_ms(content, ext, title):
    df = list(pd.read_excel(io.BytesIO(content), sheet_name=None, header=None, engine="xlrd" if ext == "xls" else "openpyxl").values())[0]
    dates = [v for v in df.iloc[:9].values.ravel() if isinstance(v, (datetime, pd.Timestamp))]
    for row in df.values:
        if any(isinstance(v, str) and v.strip() == "M3" for v in row):
            nums = [num(v) for v in row]
            nums = [v for v in nums if not np.isnan(v)]
            if len(nums) < 4:
                return None
            mult = unit_mult(" ".join(str(v) for v in df.head(4).values.ravel() if isinstance(v, str)))
            d = max(dates) if dates else title_date(title)
            return {"date": pd.Timestamp(d).strftime("%Y-%m-%d"), "m3_cr": nums[1] * mult, "m3_yoy_pct": nums[-1]}
    return None


# ---------------- fetching ----------------
def fetch_releases(s, idx):
    tabs = {k: load_table(f"rates_{k}") for k in ("mmo", "scb", "sect", "ms")}
    if len(tabs["mmo"]) and "msf_rate" not in tabs["mmo"].columns:      # one-off: re-read liquidity releases for the policy corridor
        idx.loc[(idx["kind"] == "mmo") & (idx["status"].astype(str) == "done"), "status"] = ""
    todo = idx[(idx["kind"].isin(KINDS)) & (~idx["status"].astype(str).isin(["done", "skip"])) & (idx["tries"].fillna(0) < 3)]
    todo = todo.sort_values("prid", ascending=False)
    new = {k: [] for k in tabs}
    n_ok = n_fail = 0
    for k_i, (i, r) in enumerate(todo.iterrows()):
        if budget_left() < 60:
            break
        if k_i % 25 == 0:
            set_status(AGENT, task=f"Reading RBI releases — {k_i}/{len(todo)} (newest first)")
        try:
            page = s.get(f"{LIST}?prid={int(r['prid'])}", timeout=40).text
            kind, title = r["kind"], r["title"]
            if kind == "mmo":
                rec = parse_mmo(page, title); recs = [rec] if rec else []
            elif kind == "scb":
                rec = parse_scb(page, title); recs = [rec] if rec else []
            else:
                links = re.findall(r"href=['\"]?(https?://rbidocs[^'\" >]+\.(xlsx?|XLSX?))['\"]?[^>]*>([^<]*)<", page)
                if kind == "ms":
                    links = [l for l in links if "money supply" in l[2].lower()] or [l for l in links if re.search(r"MS\d", l[0].split("/")[-1], re.I)]
                if not links:
                    idx.loc[i, "status"] = "skip"; continue
                url, ext = links[0][0].replace("http://", "https://"), links[0][1].lower()
                c = s.get(url, timeout=60).content
                if kind == "sect":
                    recs = parse_sect(c, ext, title)
                else:
                    rec = parse_ms(c, ext, title); recs = [rec] if rec else []
            if recs:
                new[kind] += recs; idx.loc[i, "status"] = "done"; n_ok += 1
            else:
                idx.loc[i, "tries"] = int(r["tries"] or 0) + 1; idx.loc[i, "status"] = "noparse"; n_fail += 1
        except Exception as e:
            print("release", r["prid"], r["title"][:60], e)
            idx.loc[i, "tries"] = int(r["tries"] or 0) + 1; idx.loc[i, "status"] = "error"; n_fail += 1
        time.sleep(0.35)
    keys = {"mmo": ["date"], "scb": ["date"], "sect": ["month", "series"], "ms": ["date"]}
    for k, recs in new.items():
        if recs:
            nd = pd.DataFrame(recs)
            t = pd.concat([tabs[k], nd], ignore_index=True) if len(tabs[k]) else nd
            tabs[k] = t.drop_duplicates(keys[k], keep="last").sort_values(keys[k]).reset_index(drop=True)
            save_table(f"rates_{k}", tabs[k])
    save_table("rates_releases", idx.sort_values("prid"))
    left = int(((idx["kind"].isin(KINDS)) & (~idx["status"].astype(str).isin(["done", "skip"])) & (idx["tries"].fillna(0) < 3)).sum())
    return tabs, n_ok, n_fail, left


# ---------------- BIS ----------------
def bis(s, key, start=None):
    url = f"https://stats.bis.org/api/v2/data/dataflow/BIS/{key}?format=csv" + (f"&startPeriod={start}" if start else "")
    r = s.get(url, timeout=60); r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    return pd.Series(pd.to_numeric(df["OBS_VALUE"], errors="coerce").values, index=df["TIME_PERIOD"].astype(str)).dropna()


def table(name):
    p = DATA / "series" / f"{name}.json"
    if not p.exists():
        return pd.DataFrame()
    j = json.loads(p.read_text())
    return pd.DataFrame(j["rows"], columns=j["columns"])


# ---------------- build outputs ----------------
def build(tabs, repo_d, cycle):
    out = {}
    # liquidity daily
    m = tabs["mmo"].copy()
    if len(m):
        m["date"] = pd.to_datetime(m["date"])
        m = m.sort_values("date").drop_duplicates("date", keep="last").set_index("date")
        rp = repo_d.reindex(m.index.union(repo_d.index)).ffill().reindex(m.index) if len(repo_d) else pd.Series(np.nan, index=m.index)
        # RBI's corridor is printed every day: repo = midpoint of SDF and MSF (Apr-2022 on), MSF − 25 bp (Apr-2017 to Apr-2022).
        # BIS's daily series can lag a policy change by weeks, so the corridor wins where it exists.
        msf_r = m["msf_rate"] if "msf_rate" in m else pd.Series(np.nan, index=m.index)
        sdf_r = m["sdf_rate"] if "sdf_rate" in m else pd.Series(np.nan, index=m.index)
        corr = ((msf_r + sdf_r) / 2).where(msf_r.notna() & sdf_r.notna() & ((msf_r - sdf_r).round(2) == 0.5))
        corr = corr.fillna((msf_r - 0.25).where(m.index >= pd.Timestamp("2017-04-06")))
        rp = corr.round(2).fillna(rp)
        repo_d = pd.concat([repo_d[repo_d.index < m.index.min()], rp.dropna()]).sort_index() if len(rp.dropna()) else repo_d
        dd = pd.DataFrame(index=m.index)
        dd["repo_rate"] = rp
        dd["call_rate_wacr"] = m.get("call_rate")
        dd["overnight_war"] = m.get("overnight_war")
        dd["triparty_rate"] = m.get("triparty_rate")
        dd["call_minus_repo_pp"] = dd["call_rate_wacr"] - dd["repo_rate"]
        dd["liquidity_surplus_lakh_cr"] = -m.get("net_liq_cr") / 1e5          # RBI prints net injection; surplus = −injection
        dd["durable_liquidity_lakh_cr"] = (m["durable_liq_cr"] / 1e5) if "durable_liq_cr" in m else np.nan
        dd["var_repo_outstanding_lakh_cr"] = m.get("var_repo_outstanding_cr") / 1e5
        dd["msf_lakh_cr"] = (m["msf_cr"] / 1e5) if "msf_cr" in m else np.nan
        dd["sdf_lakh_cr"] = (m["sdf_cr"] / 1e5) if "sdf_cr" in m else np.nan
        dd["net_liq_source"] = m.get("net_liq_source")
        out["daily"] = dd
    # bank credit fortnightly
    b = tabs["scb"].copy()
    if len(b):
        b["date"] = pd.to_datetime(b["date"])
        b = b.sort_values("date").drop_duplicates("date", keep="last").set_index("date")
        bb = pd.DataFrame(index=b.index)
        bb["credit_lakh_cr"] = b["credit_cr"] / 1e5
        bb["deposits_lakh_cr"] = b["deposits_cr"] / 1e5
        bb["credit_yoy_pct"] = (b["credit_cr"] / b["credit_ya_cr"] - 1) * 100
        bb["deposit_yoy_pct"] = (b["deposits_cr"] / b["deposits_ya_cr"] - 1) * 100
        cx = b["credit_xm_cr"].where(b["credit_xm_cr"].notna(), b["credit_cr"]) if "credit_xm_cr" in b else b["credit_cr"]
        dx = b["deposits_xm_cr"].where(b["deposits_xm_cr"].notna(), b["deposits_cr"]) if "deposits_xm_cr" in b else b["deposits_cr"]
        bb["credit_yoy_xm_pct"] = (cx / b["credit_ya_cr"] - 1) * 100
        bb["deposit_yoy_xm_pct"] = (dx / b["deposits_ya_cr"] - 1) * 100
        if "food_cr" in b:
            bb["nonfood_credit_yoy_pct"] = ((b["credit_cr"] - b["food_cr"]) / (b["credit_ya_cr"] - b["food_ya_cr"]) - 1) * 100
        bb["credit_minus_deposit_growth_pp"] = bb["credit_yoy_xm_pct"] - bb["deposit_yoy_xm_pct"]
        bb["credit_yoy_10y_avg_pct"] = bb["credit_yoy_xm_pct"].rolling("3653D", min_periods=200).mean()
        bb["cd_ratio_pct"] = b["credit_cr"] / b["deposits_cr"] * 100
        bb["incremental_cd_ratio_pct"] = (cx - b["credit_ya_cr"]) / (dx - b["deposits_ya_cr"]) * 100
        bb["gsec_to_deposits_pct"] = b["gsec_cr"] / b["deposits_cr"] * 100 if "gsec_cr" in b else np.nan
        out["credit"] = bb
    # money supply
    ms = tabs["ms"].copy()
    if len(ms):
        ms["date"] = pd.to_datetime(ms["date"])
        ms = ms.sort_values("date").drop_duplicates("date", keep="last").set_index("date")
        mm = pd.DataFrame({"m3_lakh_cr": ms["m3_cr"] / 1e5, "m3_yoy_pct": ms["m3_yoy_pct"]})
        mc = table("market_cap_concentration_monthly")
        if len(mc):
            mcs = pd.Series(mc["total_mcap_cr"].values, index=pd.PeriodIndex(mc["month"], freq="M"))
            per = mm.index.to_period("M")
            mm["mcap_to_m3_pct"] = (mcs.reindex(per).values / 1e5) / mm["m3_lakh_cr"].values * 100
        out["m3"] = mm
    # sectors
    sc = tabs["sect"].copy()
    if len(sc):
        sc = sc.drop_duplicates(["month", "series"], keep="last")
        w = sc.pivot(index="month", columns="series", values="yoy_pct").add_suffix("_yoy_pct")
        wx = sc.pivot(index="month", columns="series", values="yoy_xm_pct")
        lv = sc.pivot(index="month", columns="series", values="level_cr")
        if "bank_credit" in wx:
            w["bank_credit_yoy_xm_pct"] = wx["bank_credit"]
        if "personal_loans" in lv and "bank_credit" in lv:
            w["personal_loans_share_pct"] = lv["personal_loans"] / lv["bank_credit"] * 100
        if "personal_loans" in lv and "housing" in lv:
            ex = lv["personal_loans"] - lv["housing"]
            w["personal_ex_housing_lakh_cr"] = ex / 1e5
        if "bank_credit" in lv:
            w["bank_credit_lakh_cr"] = lv["bank_credit"] / 1e5
        out["sect"] = w.sort_index()
    # monthly rates
    months = pd.period_range("2008-01", pd.Timestamp.today().strftime("%Y-%m"), freq="M")
    mo = pd.DataFrame(index=months)
    if len(repo_d):
        mo["repo_rate"] = repo_d.groupby(repo_d.index.to_period("M")).last().reindex(months).ffill()
    if "daily" in out:
        d = out["daily"]
        g = d.groupby(d.index.to_period("M"))
        mo["call_rate_wacr_avg"] = g["call_rate_wacr"].mean()
        mo["call_minus_repo_avg_pp"] = g["call_minus_repo_pp"].mean()
        mo["liquidity_surplus_avg_lakh_cr"] = g["liquidity_surplus_lakh_cr"].mean()
    if "credit" in out:
        dep = out["credit"]["deposits_lakh_cr"]
        dep_m = dep.groupby(dep.index.to_period("M")).last().reindex(months).ffill()
        if "liquidity_surplus_avg_lakh_cr" in mo:
            mo["liquidity_surplus_pct_of_deposits"] = mo["liquidity_surplus_avg_lakh_cr"] / dep_m * 100
    fx = table("rupee_rates_inflation_monthly")
    if len(fx):
        y10 = pd.Series(fx["india_10y_gsec_pct"].values, index=pd.PeriodIndex(fx["month"], freq="M"))
        mo["india_10y_gsec_pct"] = y10.reindex(months)
        mo["term_spread_10y_repo_pp"] = mo["india_10y_gsec_pct"] - mo.get("repo_rate")
    im = table("india_macro_monthly")
    cpi = None
    if len(im) and "cpi_headline_yoy_pct" in im:
        cpi = pd.Series(im["cpi_headline_yoy_pct"].values, index=pd.PeriodIndex(im["month"], freq="M"))
    if (cpi is None or cpi.dropna().empty) and len(fx):
        cpi = pd.Series(fx["india_cpi_yoy_pct"].values, index=pd.PeriodIndex(fx["month"], freq="M"))
    if cpi is not None:
        mo["cpi_yoy_pct"] = cpi.reindex(months)
        mo["real_repo_pp"] = mo.get("repo_rate") - mo["cpi_yoy_pct"]
        if "india_10y_gsec_pct" in mo:
            mo["real_10y_pp"] = mo["india_10y_gsec_pct"] - mo["cpi_yoy_pct"]
    out["monthly"] = mo.dropna(how="all")
    out["cycle"] = cycle
    return out


def credit_cycle(s):
    tc = bis(s, "WS_TC/2.0/Q.IN.P.A.M.770.A")          # credit to private non-financial sector, % of GDP
    gap = bis(s, "WS_CREDIT_GAP/1.0/Q.IN.P.A.C")
    dsr = bis(s, "WS_DSR/1.0/Q.IN.P")
    bank = None
    try:
        bank = bis(s, "WS_TC/2.0/Q.IN.P.B.M.770.A")       # of which from banks
    except Exception as e:
        print("BIS bank credit", e)
    q = pd.DataFrame({"credit_pnfs_pct_gdp": tc, "credit_gap_pp": gap, "debt_service_ratio_pct": dsr})
    if bank is not None:
        q["bank_credit_pnfs_pct_gdp"] = bank
    q.index = pd.PeriodIndex([x.replace("-", "") for x in q.index], freq="Q")
    q = q.sort_index()
    ch = q["credit_pnfs_pct_gdp"] - q["credit_pnfs_pct_gdp"].shift(4)
    q["credit_to_gdp_4q_change_pp"] = ch
    q["credit_impulse_pp"] = ch - ch.shift(4)            # change in the 4Q flow of credit relative to GDP
    return q


def per(df, key):
    df = df.copy()
    df.index = df.index.astype(str) if not isinstance(df.index, pd.DatetimeIndex) else df.index.strftime("%Y-%m-%d")
    return df.rename_axis(key).reset_index()


def main():
    s = session(retries=2)
    s.headers.update({"Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.rbi.org.in/"})
    warnings, ev = [], []
    idx, n_listed = update_index(s)
    tabs, n_ok, n_fail, left = fetch_releases(s, idx)
    set_status(AGENT, task="BIS policy rate and credit cycle")
    try:
        rd = bis(s, "WS_CBPOL/1.0/D.IN", start="2007-01-01")
        repo_d = pd.Series(rd.values, index=pd.to_datetime(rd.index)).sort_index()
    except Exception as e:
        warnings.append(f"BIS daily policy rate: {e}"[:200])
        try:
            rm = bis(s, "WS_CBPOL/1.0/M.IN")
            repo_d = pd.Series(rm.values, index=pd.to_datetime(rm.index) + pd.offsets.MonthEnd(0)).sort_index()
        except Exception as e2:
            # BIS down (e.g. repeated 503s): keep the repo series already published rather than fail the whole run
            warnings.append(f"BIS monthly policy rate: {type(e2).__name__}; kept last published repo rate"[:200])
            prev = table("rates_liquidity_daily")
            repo_d = (pd.Series(pd.to_numeric(prev["repo_rate"], errors="coerce").values, index=pd.to_datetime(prev["date"])).dropna().sort_index()
                      if len(prev) and "repo_rate" in prev else pd.Series(dtype=float))
    try:
        cycle = credit_cycle(s)
    except Exception as e:
        cycle = pd.DataFrame(); warnings.append(f"BIS credit cycle: {type(e).__name__}: {e}"[:200])
    set_status(AGENT, task="Computing rates, liquidity and credit tables")
    o = build(tabs, repo_d, cycle)
    if "daily" in o:
        write_series("rates_liquidity_daily", per(o["daily"], "date"), AGENT, "Money-market rates and system liquidity — daily (RBI Money Market Operations)", "D",
                     "Call rate = weighted average call money rate (WACR). Liquidity surplus (+) / deficit (−) = minus RBI's net LAF injection incl. today's operations; "
                     "before RBI printed that line (c. 2019) it is derived as repo + MSF + SLF − reverse repo − SDF (column net_liq_source). "
                     "Variable-rate repo = VRR outstanding. Repo rate: BIS policy-rate series. ₹ lakh crore.")
    if "monthly" in o:
        write_series("rates_liquidity_monthly", per(o["monthly"], "month"), AGENT, "Policy rate, curve, real rates and liquidity — monthly", "M",
                     "Repo at month-end (BIS). 10Y G-sec: OECD long-term rate via the External & Rupee agent (monthly average). CPI: MOSPI via India Macro. "
                     "Liquidity surplus % of deposits uses SCB aggregate deposits as a stand-in for NDTL.")
    if "credit" in o:
        write_series("bank_credit_fortnightly", per(o["credit"], "date"), AGENT, "Bank credit and deposits — fortnightly (RBI Scheduled Banks' Statement)", "F",
                     "Scheduled commercial banks. YoY uses the year-ago figure printed in each statement. '_xm' = excluding the HDFC–HDFC Bank merger "
                     "(Jul-2023), using RBI's own ex-merger figures for the year after it. 10Y average = trailing 10-year mean of ex-merger credit growth. "
                     "Incremental C/D = 12-month change in credit ÷ change in deposits. From Nov-2026 RBI reports on the 15th and month-end.")
    if "m3" in o:
        write_series("money_supply_fortnightly", per(o["m3"], "date"), AGENT, "Broad money (M3) — fortnightly (RBI Money Supply)", "F",
                     "M3 outstanding and RBI's year-on-year growth. Market cap ÷ M3 uses NSE total market cap (Ownership agent), so from mid-2024.")
    if "sect" in o:
        write_series("credit_by_sector_monthly", per(o["sect"], "month"), AGENT, "Bank credit by sector — monthly (RBI Sectoral Deployment)", "M",
                     "YoY growth as printed by RBI (select banks, ~95% of non-food credit). bank_credit_yoy_xm = RBI's ex-merger figure where given. "
                     "Housing = personal-loan housing incl. priority-sector housing.")
    if isinstance(o.get("cycle"), pd.DataFrame) and len(o["cycle"]):
        write_series("credit_cycle_quarterly", per(o["cycle"], "quarter"), AGENT, "India credit cycle — quarterly (BIS)", "Q",
                     "Credit to the private non-financial sector, % of GDP (BIS, all lenders). Credit impulse = change in the 4-quarter change of credit/GDP. "
                     "Credit gap = BIS credit-to-GDP gap. DSR = BIS debt-service ratio.")
    # events
    last = {}
    if "credit" in o and len(o["credit"]):
        c = o["credit"].iloc[-1]
        last["credit"] = o["credit"].index[-1].strftime("%d-%b-%Y")
        if n_ok:
            ev.append({"kind": "data", "text": f"Bank credit {c['credit_yoy_xm_pct']:+.1f}% YoY, deposits {c['deposit_yoy_xm_pct']:+.1f}% (as on {last['credit']}); C/D {c['cd_ratio_pct']:.1f}%."})
    if "daily" in o and len(o["daily"]):
        d = o["daily"].dropna(subset=["liquidity_surplus_lakh_cr"])
        if len(d) >= 2 and n_ok:
            a, b2 = d["liquidity_surplus_lakh_cr"].iloc[-2], d["liquidity_surplus_lakh_cr"].iloc[-1]
            if np.sign(a) != np.sign(b2) and d.index[-1] >= pd.Timestamp.today() - pd.Timedelta(days=10):
                ev.append({"kind": "signal", "text": f"System liquidity flipped to {'surplus' if b2 > 0 else 'deficit'}: ₹{b2:+.2f} lakh cr on {d.index[-1]:%d-%b-%Y}."})
        rp = o["daily"]["repo_rate"].dropna()
        if len(rp) > 5 and rp.iloc[-1] != rp.iloc[-6] and rp.index[-1] >= pd.Timestamp.today() - pd.Timedelta(days=10):
            ev.append({"kind": "signal", "text": f"Repo rate changed to {rp.iloc[-1]:.2f}% (from {rp.iloc[-6]:.2f}%)."})
    if n_fail:
        warnings.append(f"{n_fail} RBI release(s) could not be parsed this run; retried up to 3 times")
    if left:
        warnings.append(f"Backfill in progress: {left} RBI releases queued for the next runs")
    dt = o["daily"].index[-1].strftime("%Y-%m-%d") if "daily" in o and len(o["daily"]) else None
    span = {k: (str(v.index.min())[:10], str(v.index.max())[:10]) for k, v in o.items() if isinstance(v, pd.DataFrame) and len(v)}
    print("spans", span)
    return {"rows": int(n_ok), "message": f"{n_ok} RBI releases read" + (f", {left} queued" if left else "") + f"; {n_listed} archive months listed",
            "data_through": dt, "events": ev, "warnings": warnings}


if __name__ == "__main__":
    sys.exit(run_agent(AGENT, main))
