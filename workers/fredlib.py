"""FRED helpers shared by the Global & US and Commodities agents (official API; the key comes from the FRED_API_KEY secret).
fred.stlouisfed.org itself refuses GitHub runners, so there is no keyless fallback here."""
import os
import pandas as pd
from .common import STORE, set_status

API = "https://api.stlouisfed.org/fred/series/observations?series_id={}&api_key={}&file_type=json&observation_start=2000-01-01"
KEY = os.environ.get("FRED_API_KEY", "").strip()


def pull(s, sid):
    if not KEY:
        raise RuntimeError("FRED_API_KEY secret is missing")
    try:
        r = s.get(API.format(sid, KEY), timeout=20)
        r.raise_for_status()
    except Exception as e:  # the URL holds the key, and errors are published to a public repo
        raise RuntimeError(f"{type(e).__name__}: {e}".replace(KEY, "***")) from None
    df = pd.DataFrame(r.json()["observations"])[["date", "value"]]
    df.columns = ["observation_date", sid]
    p = STORE / "fred" / f"{sid}.csv"
    if p.exists():  # keep pre-2000 history from the store
        old = pd.read_csv(p)
        old = old[old["observation_date"] < df["observation_date"].min()]
        df = pd.concat([old.astype({sid: str}), df.astype({sid: str})])
    df[sid] = pd.to_numeric(df[sid], errors="coerce")
    return df.dropna()


def refresh(agent, s, series):
    """Pull every series into store/fred. Returns (new observations, failures, latest date per series)."""
    rows, fails, latest = 0, [], {}
    for n, sid in enumerate(series):
        set_status(agent, task=f"Pulling FRED {sid} ({n + 1}/{len(series)})")
        try:
            new = pull(s, sid)
        except Exception as e:
            fails.append(f"{sid}: {str(e)[:140]}")
            print(fails[-1], flush=True)
            if n == 2 and len(fails) == 3:
                raise RuntimeError("FRED API not answering (first 3 series failed): " + fails[0])
            continue
        p = STORE / "fred" / f"{sid}.csv"
        old_n = len(pd.read_csv(p)) if p.exists() else 0
        rows += max(0, len(new) - old_n)
        new.to_csv(p, index=False)
        latest[sid] = new["observation_date"].iloc[-1]
    if len(fails) > len(series) // 2:
        raise RuntimeError(f"FRED API failed for {len(fails)}/{len(series)} series: " + "; ".join(fails[:3]))
    return rows, fails, latest


def load(sid):
    return pd.read_csv(STORE / "fred" / f"{sid}.csv", parse_dates=["observation_date"]).set_index("observation_date").iloc[:, 0]


def monthly(s, how="last"):
    s = s.copy(); s.index = s.index.to_period("M")
    return s.groupby(level=0).last() if how == "last" else s.groupby(level=0).mean()


def quarterly(s):
    return s.resample("QE").last()
