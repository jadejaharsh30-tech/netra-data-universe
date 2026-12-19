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
