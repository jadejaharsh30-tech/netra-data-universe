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


own = [pit_months("PIT default (no dates)", API + "corporates-pit?index=equities")]
for a, b in [("01-12-2026", "07-12-2026"), ("08-12-2026", "14-12-2026"), ("15-12-2026", "19-12-2026"), ("18-12-2026", "18-12-2026"),
             ("01-11-2026", "07-11-2026"), ("01-10-2026", "31-10-2026"), ("01-06-2026", "30-06-2026"), ("01-01-2025", "31-01-2025"),
             ("01-01-2022", "31-01-2022"), ("01-12-2025", "30-11-2026")]:
    own.append(pit_months(f"PIT {a}..{b}", API + f"corporates-pit?index=equities&from_date={a}&to_date={b}"))
own += [raw("Pledge default", API + "corporate-pledgedata?index=equities"),
        raw("Pledge with dates", API + "corporate-pledgedata?index=equities&from_date=01-11-2026&to_date=19-12-2026"),
        raw("Bulk deals historicalOR", API + "historicalOR/bulk-block-short-deals?optionType=bulk_deals&from=01-11-2026&to=30-11-2026"),
        raw("Block deals historicalOR", API + "historicalOR/bulk-block-short-deals?optionType=block_deals&from=01-11-2026&to=30-11-2026"),
        raw("Bulk deals historical (old path)", API + "historical/bulk-deals?from=01-11-2026&to=30-11-2026")]
mc = [mcap_member(d) for d in ["290319", "300919", "310320", "300920", "310321", "301221", "300622", "301222", "290623", "291223", "280624"]]
json.dump({"probed": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "results": own, "mcap_history": mc},
          open("status/source_probe_ownership.json", "w"), indent=1)
