"""One-off: which data sources answer GitHub's runners? Writes status/source_probe.json. Never prints secrets."""
import json, os, time, re
import requests
from datetime import datetime, timezone

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
KEY = os.environ.get("FRED_API_KEY", "").strip()
TARGETS = [  # name, method, url, body, needed_for
    ("World Bank commodity page", "GET", "https://www.worldbank.org/en/research/commodity-markets", None, "commodities"),
    ("World Bank CMO monthly xlsx", "GET", "https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/CMO-Historical-Data-Monthly.xlsx", None, "commodities"),
    ("ECB data API (euro M2)", "GET", "https://data-api.ecb.europa.eu/service/data/BSI/M.U2.Y.V.M20.X.1.U2.2300.Z01.E?format=csvdata&lastNObservations=3", None, "commodities"),
    ("FRED API", "GET", "FRED_API", None, "global, commodities, external"),
    ("niftyindices P/E history", "POST", "https://www.niftyindices.com/BackPage/getpepbHistoricaldataDBtoString",
     {"cinfo": "{'name':'NIFTY 50','startDate':'01-Dec-2026','endDate':'18-Dec-2026','indexName':'NIFTY 50'}"}, "regime"),
    ("niftyindices TRI history", "POST", "https://www.niftyindices.com/BackPage/getTotalReturnIndexString",
     {"cinfo": "{'name':'NIFTY 50','startDate':'01-Dec-2026','endDate':'18-Dec-2026','indexName':'NIFTY 50'}"}, "regime"),
    ("nseindia.com home", "GET", "https://www.nseindia.com/", None, "ownership"),
    ("nseindia.com API (bulk deals)", "GET", "https://www.nseindia.com/api/snapshot-capital-market-largedeal", None, "ownership"),
    ("NSE archive bulk deals csv", "GET", "https://nsearchives.nseindia.com/content/equities/bulk.csv", None, "ownership"),
    ("BSE API", "GET", "https://api.bseindia.com/BseIndiaAPI/api/DefaultData/w", None, "ownership"),
    ("MOSPI eSankhyiki API", "GET", "https://api.mospi.gov.in/", None, "india_macro"),
    ("MOSPI site", "GET", "https://www.mospi.gov.in/", None, "india_macro"),
    ("RBI site (WSS)", "GET", "https://www.rbi.org.in/Scripts/BS_ViewWssExtractdetails.aspx", None, "rates"),
    ("RBI DBIE", "GET", "https://data.rbi.org.in/", None, "rates, india_macro"),
    ("CBOE VIX csv", "GET", "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv", None, "global"),
]

s = requests.Session()
s.headers.update({"User-Agent": UA, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9"})
out = []
for name, method, url, body, need in TARGETS:
    if url == "FRED_API":
        if not KEY:
            out.append({"source": name, "needed_for": need, "ok": False, "result": "no FRED_API_KEY secret"}); continue
        url = f"https://api.stlouisfed.org/fred/series/observations?series_id=M2SL&api_key={KEY}&file_type=json&sort_order=desc&limit=1"
    t0 = time.time()
    try:
        h = {"Referer": "https://www.niftyindices.com/", "Content-Type": "application/json; charset=UTF-8",
             "X-Requested-With": "XMLHttpRequest"} if "niftyindices" in url else {"Referer": "https://www.nseindia.com/"} if "nseindia" in url else {}
        r = s.request(method, url, json=body, headers=h, timeout=25)
        snippet = re.sub(r"\s+", " ", r.text[:160]) if "text" in r.headers.get("content-type", "") or "json" in r.headers.get("content-type", "") else r.headers.get("content-type", "")
        out.append({"source": name, "needed_for": need, "ok": r.status_code == 200 and len(r.content) > 200, "status": r.status_code,
                    "bytes": len(r.content), "secs": round(time.time() - t0, 1), "snippet": snippet.replace(KEY, "***") if KEY else snippet})
    except Exception as e:
        out.append({"source": name, "needed_for": need, "ok": False, "result": f"{type(e).__name__}: {str(e)[:120]}".replace(KEY or "\0", "***"),
                    "secs": round(time.time() - t0, 1)})
    print(("OK  " if out[-1]["ok"] else "FAIL") + f" {name}: {out[-1].get('status', out[-1].get('result'))}", flush=True)

os.makedirs("status", exist_ok=True)
json.dump({"probed": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "runner": "github-actions", "results": out},
          open("status/source_probe.json", "w"), indent=1)


# ---- Rates & Credit: which RBI / FBIL / CCIL / BIS / FRED feeds give data (shape only) ----
def rates_probe():
    """Flows & Funds sources: AMFI, NSDL FPI, SEBI, NSE FII/DII and MTF, depositories, MSCI."""
    res = {}
    def g(name, url, method="GET", find=None, save=None, **kw):
        t0 = time.time()
        try:
            r = s.request(method, url, timeout=40, **kw)
            ct = r.headers.get("content-type", "")
            rec = {"status": r.status_code, "bytes": len(r.content), "ct": ct[:45], "secs": round(time.time() - t0, 1), "final": r.url[:120]}
            txt = r.text if any(w in ct for w in ("text", "json", "xml", "csv", "javascript")) else ""
            if find and txt:
                rec["hits"] = sorted(set(re.findall(find, txt, re.I)))[:40]
            elif txt:
                rec["snip"] = re.sub(r"\s+", " ", txt[:300])
            res[name] = rec
            return r
        except Exception as e:
            res[name] = f"{type(e).__name__}: {str(e)[:150]}"
    # AMFI
    g("amfi_monthly_page", "https://www.amfiindia.com/research-information/amfi-monthly", find=r'href="([^"]+\.(?:xlsx?|pdf|zip)[^"]*)"')
    g("amfi_portal_repo_nov", "https://portal.amfiindia.com/spages/amnov2026repo.xls")
    g("amfi_portal_repo_oct", "https://portal.amfiindia.com/spages/amoct2026repo.xls")
    g("amfi_portal_repo_2019", "https://portal.amfiindia.com/spages/amjun2019repo.xls")
    g("amfi_navall", "https://portal.amfiindia.com/spages/NAVAll.txt")
    g("amfi_navhist", "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx?frmdt=01-Dec-2026&todt=03-Dec-2026")
    g("amfi_home", "https://www.amfiindia.com/", find=r'(?:href|src)="([^"]*(?:api|monthly|aum|sip|json)[^"]*)"')
    g("amfi_aum_page", "https://www.amfiindia.com/research-information/aum-data", find=r'(?:href|src|action)="([^"]+)"')
    # NSDL FPI
    g("nsdl_fortnight_sel", "https://www.fpi.nsdl.co.in/web/Reports/FPI_Fortnightly_Selection.aspx", find=r'(?:value|href)="([^"]*(?:Sector|sector|\.html)[^"]*)"')
    for d in ("Nov302026", "Nov152026", "Dec152026", "Mar312019"):
        g("nsdl_sector_" + d, f"https://www.fpi.nsdl.co.in/web/StaticReports/Fortnightly_Sector_wise_FII_Investment_Data/FIIInvestSector_{d}.html")
    g("nsdl_monthly", "https://www.fpi.nsdl.co.in/web/Reports/Monthly.aspx", find=r'>([^<]*(?:Debt|VRR|FAR|Equity)[^<]*)<')
    g("nsdl_yearwise_debt", "https://www.fpi.nsdl.co.in/web/Reports/Yearwise.aspx?RptType=5", find=r'>([^<]*(?:Debt|VRR|FAR)[^<]*)<')
    # depositories (demat accounts)
    g("nsdl_stats", "https://nsdl.co.in/about/statistics.php", find=r'>([^<]*(?:accounts|Accounts)[^<]*)<')
    g("cdsl_home", "https://www.cdslindia.com/", find=r'>([^<]*(?:BO Accounts|accounts)[^<]*)<')
    # SEBI MF statistics
    g("sebi_mf", "https://www.sebi.gov.in/statistics/mutual-fund/mutualfunddata.html", find=r'href="([^"]+)"')
    g("sebi_mf_action", "https://www.sebi.gov.in/sebiweb/other/OtherAction.do?doMfd=yes&type=2")
    # NSE
    from requests import Session as _S
    ns = _S(); ns.headers.update(s.headers)
    try:
        ns.get("https://www.nseindia.com/", timeout=30)
    except Exception as e:
        res["nse_home"] = str(e)[:100]
    def ng(name, path):
        try:
            r = ns.get("https://www.nseindia.com/api/" + path, timeout=40, headers={"Referer": "https://www.nseindia.com/reports/fii-dii", "Accept": "application/json"})
            res[name] = {"status": r.status_code, "snip": r.text[:400]}
        except Exception as e:
            res[name] = str(e)[:150]
    ng("nse_fiidii", "fiidiiTradeReact")
    ng("nse_fiidii_nse", "fiidiiTradeNse")
    ng("nse_business_growth_cm", "historical/cm/businessGrowth?type=yearly")
    ng("nse_business_growth_fo", "historical/fo/businessGrowth?type=yearly")
    for u in ("https://nsearchives.nseindia.com/content/equities/mrg_trading_181226.zip", "https://nsearchives.nseindia.com/archives/equities/mrg_trading/mrg_trading_181226.zip",
              "https://nsearchives.nseindia.com/content/equities/mrg_trading_18122026.zip", "https://nsearchives.nseindia.com/archives/equities/mtf/mrg_trading_181226.zip"):
        g("mtf_" + u.split("/")[-2] + "_" + u.split("/")[-1], u, headers={"Referer": "https://www.nseindia.com/"})
    # MSCI end-of-day index levels (EM, India, world) — public chart endpoint
    g("msci_em", "https://app2.msci.com/products/service/index/indexmaster/getLevelDataForGraph?currency_symbol=USD&index_variant=STRD&start_date=20261101&end_date=20261218&data_frequency=DAILY&index_codes=891800")
    g("msci_india", "https://app2.msci.com/products/service/index/indexmaster/getLevelDataForGraph?currency_symbol=USD&index_variant=STRD&start_date=20261101&end_date=20261218&data_frequency=DAILY&index_codes=935600")
    return res


json.dump({"probed": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "rates": rates_probe()},
          open("status/source_probe_ownership.json", "w"), indent=1)
raise SystemExit(0)


# ---- Ownership & Supply feeds: record shape only (keys, counts, date span) — never values or names (public repo) ----
import io as _io, zipfile as _zip


def shape(name, url, kind="json"):
    t0 = time.time()
    rec = {"source": name, "url_pattern": re.sub(r"\d{2}-\d{2}-\d{4}", "DD-MM-YYYY", url)}
    try:
        r = s.get(url, timeout=30, headers={"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-insider-trading",
                                            "Accept": "application/json, text/plain, */*"})
        rec.update(status=r.status_code, bytes=len(r.content), secs=round(time.time() - t0, 1))
        if r.status_code != 200:
            return rec
        if kind == "zip":
            z = _zip.ZipFile(_io.BytesIO(r.content))
            rec["members"] = z.namelist()
            mc = [n for n in z.namelist() if n.lower().startswith("mcap")]
            if mc:
                lines = z.read(mc[0]).decode("latin-1").splitlines()
                rec.update(mcap_header=lines[0], mcap_rows=len(lines) - 1)
            return rec
        j = r.json()
        rows = j.get("data", j) if isinstance(j, dict) else j
        if isinstance(rows, dict):
            rec["top_keys"] = list(rows)[:20]; rows = next((v for v in rows.values() if isinstance(v, list)), [])
        rec["n"] = len(rows) if isinstance(rows, list) else None
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            rec["keys"] = list(rows[0].keys())
            for k in rec["keys"]:
                if re.search(r"date|dt$|Date", k):
                    vals = sorted(str(x.get(k)) for x in rows if x.get(k))
                    if vals:
                        rec.setdefault("date_fields", {})[k] = [vals[0][:20], vals[-1][:20]]
            for k in ("personCategory", "acqMode", "tdpTransactionType", "secType", "buySell", "BD_BUY_SELL"):
                if k in rec["keys"]:
                    rec.setdefault("categories", {})[k] = sorted({str(x.get(k)) for x in rows})[:25]
    except Exception as e:
        rec["result"] = f"{type(e).__name__}: {str(e)[:120]}"
    print(("OK  " if rec.get("status") == 200 else "FAIL") + f" {name}: {rec.get('status', rec.get('result'))} n={rec.get('n')}", flush=True)
    return rec


API = "https://www.nseindia.com/api/"
from collections import Counter as _C


def pit_months(name, url):
    rec = shape(name, url)
    try:
        if rec.get("status") == 200:
            j = s.get(url, timeout=30, headers={"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-insider-trading"}).json()
            rows = j.get("data", []) if isinstance(j, dict) else j
            rec["top_keys"] = list(j)[:10] if isinstance(j, dict) else "list"
            rec["by_month"] = dict(sorted(_C(datetime.strptime(x["date"][:11], "%d-%b-%Y").strftime("%Y-%m") for x in rows if x.get("date")).items()))
            rec["promoter_sales"] = sum(1 for x in rows if x.get("personCategory") in ("Promoters", "Promoter Group") and x.get("tdpTransactionType") == "Sell")
            if not rows:
                rec["raw"] = str(j)[:200]
    except Exception as e:
        rec["by_month_error"] = f"{type(e).__name__}: {e}"[:150]
    return rec


def raw(name, url):
    rec = shape(name, url)
    try:
        r = s.get(url, timeout=30, headers={"Referer": "https://www.nseindia.com/report-detail/display-bulk-and-block-deals"})
        rec["head"] = re.sub(r"\s+", " ", r.text[:220]); rec["ctype"] = r.headers.get("content-type")
    except Exception as e:
        rec["head"] = str(e)[:120]
    return rec


def mcap_member(d):
    url = f"https://nsearchives.nseindia.com/archives/equities/bhavcopy/pr/PR{d}.zip"
    try:
        r = s.get(url, timeout=30)
        if r.status_code != 200:
            return {"date": d, "status": r.status_code}
        names = _zip.ZipFile(_io.BytesIO(r.content)).namelist()
        return {"date": d, "status": 200, "mcap": [n for n in names if n.lower().startswith("mcap")]}
    except Exception as e:
        return {"date": d, "error": str(e)[:100]}


def api_paths(page):
    """Read an NSE page and its scripts from GitHub and list the /api/ paths they call."""
    out = {"page": page}
    try:
        r = s.get("https://www.nseindia.com/" + page, timeout=30)
        out["status"] = r.status_code
        srcs = sorted(set(re.findall(r'src="([^"]+\.js[^"]*)"', r.text)))
        out["scripts"] = len(srcs)
        found = set(re.findall(r'["\'`](/api/[A-Za-z0-9_\-/]+)', r.text))
        for src in srcs[:40]:
            u = src if src.startswith("http") else "https://www.nseindia.com" + (src if src.startswith("/") else "/" + src)
            try:
                found |= set(re.findall(r'["\'`](/?api/[A-Za-z0-9_\-/]+)', s.get(u, timeout=30).text))
            except Exception:
                pass
        out["api_paths"] = sorted(found)
    except Exception as e:
        out["error"] = str(e)[:120]
    return out


WANT = ["corporates-pit-gg", "corporates-pit", "XBRL-announcements", "corporate-pledgedata-sast3132", "corporate-pledge-holding",
        "corporate-pledgedata", "corporate-sast-reg29", "corporate-further-issues-qip", "corporate-IT-PIT-Annual"]


def contexts(page):
    """Where the page scripts call the wanted APIs: ~260 chars around each call, to read the query parameters."""
    r = s.get("https://www.nseindia.com/" + page, timeout=30)
    srcs = sorted(set(re.findall(r'src="([^"]+\.js[^"]*)"', r.text)))
    ctx = {}
    for src in srcs[:40]:
        u = src if src.startswith("http") else "https://www.nseindia.com" + (src if src.startswith("/") else "/" + src)
        try:
            js = s.get(u, timeout=30).text
        except Exception:
            continue
        for w in WANT:
            for m_ in re.finditer(re.escape("api/" + w) + r"(?![A-Za-z0-9_\-])", js):
                snippet = re.sub(r"\s+", " ", js[max(0, m_.start() - 120): m_.end() + 260])
                ctx.setdefault(w, [])
                if len(ctx[w]) < 3 and snippet not in ctx[w]:
                    ctx[w].append(snippet)
    return ctx


def tryget(name, url):
    rec = raw(name, url)
    return {k: rec.get(k) for k in ("source", "status", "bytes", "n", "keys", "date_fields", "categories", "head", "top_keys")}


def pit_xbrl_shape():
    """Fetch three new-format PIT filings and record their XBRL element names and the values of category-like fields only."""
    j = s.get(API + "corporates-pit-gg?index=equities&from_date=15-12-2026&to_date=19-12-2026", timeout=30).json()
    rows = j.get("data", [])
    out = {"filings": len(rows), "regulation_values": sorted({str(r.get("regulation")) for r in rows}),
           "submission_types": sorted({str(r.get("typeOfSubmission")) for r in rows}), "files": []}
    for r in rows[:3]:
        f = {"xmlFileName_pattern": re.sub(r"[0-9]{3,}", "N", str(r.get("xmlFileName")))[:200], "ixbrl_pattern": re.sub(r"[0-9]{3,}", "N", str(r.get("ixbrl")))[:200]}
        url = r.get("xmlFileName") or ""
        if url and not url.startswith("http"):
            url = "https://nsearchives.nseindia.com/" + url.lstrip("/")
        try:
            x = s.get(url, timeout=30)
            f["status"], f["bytes"] = x.status_code, len(x.content)
            tags = re.findall(r"<([A-Za-z0-9_\-]+:[A-Za-z0-9_\-]+)[ >]", x.text)
            f["tags"] = sorted(set(tags))[:200]
            keep = {}
            for t in set(tags):
                if re.search(r"Category|Mode|TypeOf|Nature|Transaction|Security|Exchange|Currency|Unit", t.split(":")[1]):
                    keep[t] = sorted(set(re.findall(r"<" + re.escape(t) + r"[^>]*>([^<]{0,60})<", x.text)))[:8]
            f["category_values"] = keep
            f["has_value_tags"] = [t for t in set(tags) if re.search(r"Value|Consideration|Price", t)]
        except Exception as e:
            f["error"] = str(e)[:120]
        out["files"].append(f)
    return out


# ---- Market Regime feeds ----
NI = "https://www.niftyindices.com/BackPage/"
NIH = {"Referer": "https://www.niftyindices.com/reports/historical-data", "Content-Type": "application/json; charset=UTF-8",
       "X-Requested-With": "XMLHttpRequest"}


def ni(endpoint, name, a="01-Dec-2026", b="18-Dec-2026"):
    body = {"cinfo": "{'name':'%s','startDate':'%s','endDate':'%s','indexName':'%s'}" % (name, a, b, name)}
    rec = {"endpoint": endpoint, "index": name, "range": f"{a}..{b}"}
    try:
        r = s.post(NI + endpoint, json=body, headers=NIH, timeout=40)
        rec["status"] = r.status_code
        j = r.json(); d = json.loads(j["d"]) if isinstance(j, dict) and "d" in j else j
        rec["n"] = len(d) if isinstance(d, list) else None
        if isinstance(d, list) and d:
            rec["keys"] = list(d[0].keys()); rec["first"] = {k: d[0][k] for k in list(d[0])[:6] if k != "RequestNumber"}
            rec["last_date"] = d[-1].get("Date") or d[-1].get("DATE") or d[-1].get("HistoricalDate")
    except Exception as e:
        rec["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    return rec


def regime_probe():
    out = {"tri": [], "other": []}
    for nm in ["NIFTY 200", "NIFTY200 MOMENTUM 30", "NIFTY200 QUALITY 30", "NIFTY100 LOW VOLATILITY 30", "NIFTY ALPHA 50",
               "NIFTY HEALTHCARE INDEX", "NIFTY CONSUMER DURABLES", "NIFTY OIL & GAS", "NIFTY PSE", "NIFTY MEDIA",
               "NIFTY 10 YR BENCHMARK G-SEC", "NIFTY 50"]:
        out["tri"].append(ni("getTotalReturnIndexString", nm))
    out["tri"].append(ni("getTotalReturnIndexString", "NIFTY200 MOMENTUM 30", "01-Jan-2005", "18-Dec-2026"))   # full history in one call?
    out["tri"].append(ni("getHistoricaldatatabletoString", "NIFTY 10 YR BENCHMARK G-SEC"))
    for ep in ["getVixHistoricaldata", "getVixHistoricaldatatabletoString", "getIndiaVIXHistoricaldata"]:
        out["other"].append(ni(ep, "INDIA VIX"))
    for name, url in [
        ("NSE VIX history API", "https://www.nseindia.com/api/historical/vixhistory?from=01-12-2026&to=18-12-2026"),
        ("NSE VIX history API (old dates)", "https://www.nseindia.com/api/historical/vixhistory?from=01-03-2008&to=31-03-2008"),
        ("Nifty 500 list (nsearchives)", "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"),
        ("Nifty 500 list (niftyindices)", "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv"),
        ("Nifty PSE list (niftyindices)", "https://www.niftyindices.com/IndexConstituent/ind_niftypselist.csv"),
        ("Bhavcopy full 18-Dec-2026", "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_18122026.csv"),
        ("Bhavcopy full 02-Jan-2024", "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_02012024.csv"),
        ("Participant OI 18-Dec-2026", "https://nsearchives.nseindia.com/content/nsccl/fao_participant_oi_18122026.csv"),
        ("Participant OI 01-Jan-2019", "https://nsearchives.nseindia.com/content/nsccl/fao_participant_oi_01012019.csv"),
        ("MTF zip 18-Dec-2026", "https://nsearchives.nseindia.com/content/equities/mrg_trading_181226.zip"),
        ("MTF csv 18-Dec-2026", "https://nsearchives.nseindia.com/content/equities/mrg_trading_18122026.csv"),
        ("FINRA margin statistics page", "https://www.finra.org/rules-guidance/key-topics/margin-accounts/margin-statistics"),
    ]:
        rec = {"source": name}
        try:
            r = s.get(url, timeout=40, headers={"Referer": "https://www.nseindia.com/"} if "nse" in url else {})
            rec.update(status=r.status_code, bytes=len(r.content), ctype=r.headers.get("content-type"))
            if r.status_code == 200:
                txt = r.text if "zip" not in (r.headers.get("content-type") or "") else ""
                if url.endswith(".zip"):
                    rec["members"] = _zip.ZipFile(_io.BytesIO(r.content)).namelist()
                elif "finra" in url:
                    rec["xlsx_links"] = sorted(set(re.findall(r'href="([^"]+\.xlsx)"', txt)))[:5]
                elif "json" in (r.headers.get("content-type") or ""):
                    j = r.json(); d = j.get("data", j) if isinstance(j, dict) else j
                    rec["n"] = len(d) if isinstance(d, list) else None
                    if isinstance(d, list) and d: rec["keys"] = list(d[0])[:15]
                else:
                    lines = txt.splitlines(); rec["header"] = lines[0][:300] if lines else ""; rec["rows"] = len(lines) - 1
        except Exception as e:
            rec["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        out["other"].append(rec)
    return out


def regime_probe2():
    out = {"ni": [ni("getHistoricaldatatabletoString", n) for n in ["INDIA VIX", "India VIX"]]
                 + [ni("getTotalReturnIndexString", n) for n in ["NIFTY HEALTHCARE", "NIFTY HEALTHCARE INDEX"]]
                 + [ni("getHistoricaldatatabletoString", "INDIA VIX", "01-Mar-2008", "31-Mar-2008")]}
    # where NSE's pages reference the MTF and VIX files
    hits = {}
    for page in ["all-reports", "reports/vix-historical-data", "market-data/india-vix", "all-reports-derivatives"]:
        try:
            r = s.get("https://www.nseindia.com/" + page, timeout=30)
            srcs = sorted(set(re.findall(r'src="([^"]+\.js[^"]*)"', r.text)))
            txt = r.text
            for src in srcs[:40]:
                u = src if src.startswith("http") else "https://www.nseindia.com" + (src if src.startswith("/") else "/" + src)
                try:
                    txt += s.get(u, timeout=30).text
                except Exception:
                    pass
            for w in ["mrg_trad", "MRG_TRAD", "margin-trading", "MarginTrading", "vixhistory", "vix-history", "hist_india_vix", "VIX"]:
                for m_ in re.finditer(re.escape(w), txt):
                    snip = re.sub(r"\s+", " ", txt[max(0, m_.start() - 140): m_.end() + 160])
                    hits.setdefault(page + " :: " + w, [])
                    if len(hits[page + " :: " + w]) < 2 and snip not in hits[page + " :: " + w]:
                        hits[page + " :: " + w].append(snip)
        except Exception as e:
            hits[page] = [str(e)[:100]]
    out["hits"] = hits
    # India VIX row in the daily all-indices close file (already used by Valuation)
    r = s.get("https://nsearchives.nseindia.com/content/indices/ind_close_all_18122026.csv", timeout=30)
    out["vix_in_ind_close_all"] = [l[:160] for l in r.text.splitlines() if "vix" in l.lower()][:3]
    r = s.get("https://nsearchives.nseindia.com/content/indices/ind_close_all_03032008.csv", timeout=30)
    out["ind_close_all_2008"] = {"status": r.status_code, "vix": [l[:160] for l in r.text.splitlines() if "vix" in l.lower()][:2]}
    return out


class MCP:
    """Minimal MCP client over streamable HTTP (JSON-RPC; replies may come as SSE)."""
    def __init__(self, url):
        self.url, self.sid, self.n = url, None, 0
        self.call_raw("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "ndu", "version": "1"}})
        self.notify("notifications/initialized")

    def _post(self, body):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        r = s.post(self.url, json=body, headers=h, timeout=90)
        self.sid = r.headers.get("Mcp-Session-Id", self.sid)
        return r

    def notify(self, method):
        self._post({"jsonrpc": "2.0", "method": method})

    def call_raw(self, method, params=None):
        self.n += 1
        r = self._post({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        txt = r.text
        if "text/event-stream" in r.headers.get("content-type", ""):
            datas = [l[5:].strip() for l in txt.splitlines() if l.startswith("data:")]
            txt = datas[-1] if datas else "{}"
        return json.loads(txt)

    def tool(self, name, args):
        res = self.call_raw("tools/call", {"name": name, "arguments": args})
        if "error" in res:
            return {"error": res["error"]}
        parts = res.get("result", {}).get("content", [])
        txt = "".join(p.get("text", "") for p in parts if p.get("type") == "text")
        try:
            return json.loads(txt)
        except Exception:
            return txt


def summarize(md):
    """Keys of a metadata reply with the first few values of each list."""
    if not isinstance(md, dict):
        return str(md)[:1500]
    d = md.get("data", md)
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            out[k] = v[:6] if isinstance(v, list) else v
    else:
        out["data"] = str(d)[:800]
    for k in ("_note", "note", "next_step"):
        if k in md:
            out[k] = str(md[k])[:900]
    return out


def mcp_probe():
    import sys as _s; _s.path.insert(0, ".")
    from workers.mospi import Mospi
    out = {}
    m = Mospi(s)
    def t(label, ds, f):
        try:
            r = m.tool("get_data", {"dataset": ds, "filters": f})
            d = r.get("data") if isinstance(r, dict) else None
            out[label] = {"error": r.get("error") if isinstance(r, dict) else None, "hint": str(r.get("hint", ""))[:200] if isinstance(r, dict) else "",
                          "n": len(d) if isinstance(d, list) else None, "meta": str(r.get("meta_data", ""))[:150] if isinstance(r, dict) else "",
                          "first": d[0] if isinstance(d, list) and d else str(r)[:300]}
        except Exception as e:
            out[label] = f"exception {e}"[:300]
    base = {"base_year": "2012", "series": "Back", "state_code": "99", "sector_code": "3", "group_code": "0"}
    t("cpi_limit30", "CPI", {**base, "limit": "30"})
    t("cpi_limit100", "CPI", {**base, "limit": "100"})
    t("cpi_limit1000", "CPI", {**base, "limit": "1000"})
    t("cpi_limit100_page1", "CPI", {**base, "limit": "100", "page": "1"})
    t("cpi_current_limit100", "CPI", {"base_year": "2012", "series": "Current", "state_code": "99", "sector_code": "3", "group_code": "0", "limit": "100"})
    t("cpi_current_year2025", "CPI", {"base_year": "2012", "series": "Current", "year": "2025", "state_code": "99", "sector_code": "3", "group_code": "0"})
    t("cpi2024", "CPI", {"base_year": "2024", "series": "Current", "state_code": "1", "sector_code": "3", "division_code": "0", "limit": "50"})
    md24 = m.metadata("CPI", base_year="2024", level="Group")
    out["cpi2024_md"] = str(md24)[:2500]
    p0 = {"indicator_code": "3", "frequency_code": "3", "state_code": "99", "age_code": "1", "gender_code": "3", "sector_code": "3"}
    t("plfs_all_limit100", "PLFS", {**p0, "year": "all", "limit": "100"})
    t("plfs_2026", "PLFS", {**p0, "year": "2026", "limit": "50"})
    t("plfs_all_page2", "PLFS", {**p0, "year": "all", "limit": "100", "page": "2"})
    ind = m.tool("get_indicators", {"dataset": "NAS"})
    out["nas_ind_type"] = str(type(ind)) + " keys " + str(list(ind)[:5] if isinstance(ind, dict) else "")
    items = ind.get("data", {}).get("indicator", []) if isinstance(ind, dict) and isinstance(ind.get("data"), dict) else []
    out["nas_names"] = [(i.get("indicator_code"), i.get("name")) for i in items]
    t("nas_2223_q", "NAS", {"base_year": "2022-23", "indicator_code": "5", "series": "Current", "frequency_code": "2", "limit": "100"})
    t("nas_2223_a", "NAS", {"base_year": "2022-23", "indicator_code": "5", "series": "Current", "frequency_code": "1", "limit": "100"})
    t("nas_1112_back_a", "NAS", {"base_year": "2011-12", "indicator_code": "5", "series": "Back", "frequency_code": "1", "limit": "100"})
    for ind_ in ["NE.GFI.TOTL.CD", "NE.GFI.TOTL.ZS", "NE.GDI.FTOT.ZS", "NE.GDI.FTOT.CD", "NY.GDP.PCAP.CD"]:
        try:
            r = s.get(f"https://api.worldbank.org/v2/country/IND;CHN/indicator/{ind_}?format=json&per_page=50&mrv=2", timeout=40)
            out["wb_" + ind_] = r.text[:220]
        except Exception as e:
            out["wb_" + ind_] = str(e)[:150]
    return out


try:
    _mcp = mcp_probe()
except Exception as e:
    _mcp = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
json.dump({"probed": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "mcp": _mcp},
          open("status/source_probe_ownership.json", "w"), indent=1)
raise SystemExit(0)
def macro_probe():
    out = []

    def rec(name, method, url, **kw):
        r_ = {"source": name}
        try:
            r = s.request(method, url, timeout=40, **kw)
            ct = r.headers.get("content-type", "")
            r_.update(status=r.status_code, bytes=len(r.content), ctype=ct[:40])
            if "json" in ct or r.text[:1] in "[{":
                r_["head"] = re.sub(r"\s+", " ", r.text[:400])
            elif "text/event-stream" in ct:
                r_["head"] = re.sub(r"\s+", " ", r.text[:600])
            elif "html" in ct:
                r_["title"] = (re.findall(r"<title>([^<]{0,90})", r.text) or [""])[0]
                r_["xls_links"] = sorted(set(re.findall(r'href="([^"]+\.(?:xlsx?|csv))"', r.text, re.I)))[:8]
            else:
                r_["head"] = r.text[:200] if "text" in ct else ""
        except Exception as e:
            r_["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        out.append(r_)
        return r_

    # MOSPI official API without a token (expect 10-record sample)
    rec("MOSPI API CPI (no token)", "POST", "https://api.mospi.gov.in/api/getCPIIndex", params={"Year": "2026", "Format": "JSON"})
    rec("MOSPI API IIP (no token, guess)", "POST", "https://api.mospi.gov.in/api/getIIPIndex", params={"Year": "2026", "Format": "JSON"})
    # MOSPI MCP server (JSON-RPC over HTTP)
    H = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    init = rec("MOSPI MCP initialize", "POST", "https://mcp.mospi.gov.in/", headers=H,
               json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "ndu-probe", "version": "0"}}})
    rec("MOSPI MCP initialize (/mcp)", "POST", "https://mcp.mospi.gov.in/mcp", headers=H,
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "ndu-probe", "version": "0"}}})
    for name, url in [
        ("eSankhyiki portal", "https://esankhyiki.mospi.gov.in/"),
        ("OEA DPIIT (WPI, core sector)", "https://eaindustry.nic.in/"),
        ("OEA core sector page", "https://eaindustry.nic.in/home_eight_core.asp"),
        ("CGA monthly accounts", "https://cga.nic.in/MonthlyReport/Published/12/2025-2026.aspx"),
        ("CGA home", "https://cga.nic.in/"),
        ("RBI DBIE", "https://data.rbi.org.in/DBIE/"),
        ("RBI WSS", "https://www.rbi.org.in/Scripts/BS_ViewWssExtractdetails.aspx"),
        ("PPAC consumption", "https://ppac.gov.in/consumption/products-wise"),
        ("Grid-India reports", "https://grid-india.in/en/reports/daily-psp-report"),
        ("GST statistics", "https://www.gst.gov.in/download/gststatistics"),
        ("IMF DataMapper GDP per capita", "https://www.imf.org/external/datamapper/api/v1/NGDPDPC/IND/CHN/IDN?periods=2024,2025"),
        ("World Bank WDI GFCF", "https://api.worldbank.org/v2/country/IND;CHN/indicator/NE.GFI.TOTL.CD?format=json&date=2022:2024"),
        ("MOSPI press releases", "https://www.mospi.gov.in/press-release"),
    ]:
        rec(name, "GET", url)
    return out


json.dump({"probed": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "macro": macro_probe()},
          open("status/source_probe_ownership.json", "w"), indent=1)
raise SystemExit(0)

json.dump({"probed": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "regime2": regime_probe2()},
          open("status/source_probe_ownership.json", "w"), indent=1)
raise SystemExit(0)
pit_shape = pit_xbrl_shape()
json.dump({"probed": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "pit_xbrl": pit_shape},
          open("status/source_probe_ownership.json", "w"), indent=1)
