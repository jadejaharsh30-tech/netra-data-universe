# Netra Data Universe

A live, public map of the macro, earnings and flow numbers behind DSP's **Netra**, plus the agents that keep them fresh.

- **Site:** `https://jadejaharsh30-tech.github.io/netra-data-universe/` has two views: *Data Universe* (`#universe`) and *Control Room* (`#control-room`).
- **309 metrics.** Each comes with its definition, free source, paid source, gotchas and Netra usage. They live in `agents/catalog_seed.json`, and the published version is in `data/catalog.json`.

## Agents
| Agent | Runs on | Schedule (IST) | Owns |
|---|---|---|---|
| Valuation | GitHub Actions | Weekdays 19:07, catch-up 07:53 | P/E, P/B, DY, EPS, ROE for 24 Nifty indices; India Co. EPS by year |
| India Co. Fundamentals | GitHub Actions | Mon–Sat 22:53 | Results of every NSE-listed company that files quarterly (XBRL, 2018 on): revenue and profit growth, margins, profit-to-GDP, sector contribution, concentration, loss-makers, multibaggers, wage bill, debt, interest cover, cash flow, capex, P/E and P/B bands, market cap to GDP |
| Flows | GitHub Actions | Mon–Sat 09:11 | FPI monthly flows (NSDL), rolling sums, percentiles |
| External & Rupee | GitHub Actions | Weekdays 07:23 | USD/INR, BIS REER/NEER, India–US rates, real rates, EM FX (needs the FRED_API_KEY secret) |
| Global & US | GitHub Actions | Tue & Fri 07:37 | US debt stack, interest burden, Treasury holders, profits, AI capex; real yields, spreads, curve, Fed, dollar, M2, housing, jobs |
| Global & EM Equities | GitHub Actions | Weekdays 22:23 | MSCI World/ACWI/EM/countries (India vs EM, winner's curse, gold vs local equity); S&P 500 P/E, CAPE, ERP (Shiller); factors (Ken French); G3 balance sheets, US consumer, GSCPI, OECD CLI, TGA |
| Commodities | GitHub Actions | Weekdays 09:23 | Gold & silver fair value (money-supply model), gold/silver and gold/copper ratios, Brent, real and rupee gold |
| Ownership & Supply | GitHub Actions | Weekdays 20:37 | Promoter selling, estimated promoter supply, SMID promoter sales, insider buy/sell ratio, promoter share of market cap, concentration |
| Market Regime | GitHub Actions | Weekdays 19:47 | Size/style/sector relatives, 200-DMA and red-streak base rates, drawdowns, India VIX, breadth, FII futures, forward-return and sector base-rate tables, factor odds, SIP outcomes |
| India Macro | GitHub Actions | Weekdays 18:41 | GDP and components, CPI, IIP, WPI index, unemployment, services (MOSPI MCP); World Bank peers; GST/CGA/PPAC monthly via Supervisor |
| Flows & Funds | GitHub Actions | Weekdays 21:41 | MF flows/AUM by category, small-cap AUM, flows vs returns, gold/silver ETF investor returns; MF equity buying (SEBI); FII/DII daily; FPI by sector; FPI debt incl. FAR; FPI+FDI; MTF book; SIP, demat (via Supervisor) |
| External Sector | GitHub Actions | Weekdays 21:07 | FX reserves and import cover; BoP (current account, oil, services, remittances, FDI, FPI, basic BoP); services trade; external debt, net IIP; HS 84+85 trade (Comtrade) |
| Rates & Credit | GitHub Actions | Weekdays 20:13 | Repo, call rate, system liquidity, VRR; bank credit/deposits (ex-merger), C/D; credit by sector; M3; 10Y–repo, real rates; BIS credit impulse, gap, DSR |
| Netra Scout | Claude (needs PC + Chrome) | 5th–9th monthly 11:47 | New Netra editions → archive, catalog, cross-checks |
| Supervisor | Claude | Daily 19:59 + on call | Health checks, failure fixes, anomaly checks |

Metrics without a live agent show their starter data as *snapshot*.

**On call**
- **GitHub agents:** Actions tab → pick the agent → *Run workflow*. Any push that changes `workers/<agent>.py` also re-runs that agent.
- **Claude agents:** ask Claude "run the Supervisor agent".

## Layout
```
agents/      registry.json (who does what), catalog_seed.json (the 309 metrics), PLAYBOOK.md (Claude agents' instructions)
workers/     one Python file per data agent, plus common.py, catalog.py (publisher), status.py (status CLI), netra_scan.py
store/       raw history the workers extend (NSE daily valuations, NSDL monthly, FRED series)
data/        published: catalog.json, headline.json, events.json, series/*.json, netra/*.json
status/      agents/<id>.json (current state), runs/<id>.json (history), summary.json (Control Room feed)
```

## Run an agent on your PC (Windows cmd)
```
pip install -r requirements.txt
python -m workers.valuation
python -m workers.catalog
```
Then open the site locally with `python -m http.server 8000` and go to http://localhost:8000.

Data: NSE, NSDL, FRED (BIS, OECD), World Bank, ECB. Derived figures are for research only and are not investment advice.
