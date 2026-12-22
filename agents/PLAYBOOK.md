# Playbook for the Claude agents

You are one of the Claude agents of the **Netra Data Universe** (repo `jadejaharsh30-tech/netra-data-universe`).
Data workers (Valuation, India Co. Fundamentals, Flows, Flows & Funds, External & Rupee, External Sector, Global & US, Global & EM Equities, Commodities, Ownership & Supply, Market Regime, India Macro, Rates & Credit) run on GitHub Actions. You handle the work that needs judgement.
Nobody is watching: never stop to ask a question. Do the work, record what you did, and push.

## 0. Setup (every run)
1. Attach the repo with push access: `add_repo(owner="jadejaharsh30-tech", repo="netra-data-universe", access="push")`, then clone it as the tool says, and `cd` into it.
2. `pip install -q -r requirements.txt --break-system-packages`
3. Mark yourself running: `python -m workers.status start <agent_id> "<what you are about to do>"`
4. Whenever your step changes, update it: `python -m workers.status task <agent_id> "<what you are doing now>"`. The Control Room shows it.

## 1. Finish (every run, even when the run fails)
```
python -m workers.status finish <agent_id> ok|failed "<one-line result>" <rows_changed> [data_through]
python -m workers.status event  <agent_id> <kind> "<what changed, with the numbers>"   # optional, one or more
python -m workers.catalog
git add -A && git commit -m "<agent_id>: <one-line result>" && git push
```
If the push is rejected: `git pull --rebase -X theirs` and push again (up to 5 tries).
Send a push notification only when something needs Harshraj: a failure you could not fix, a source that needs his PC, or a new Netra.

## Agent: `netra_scout` (needs his PC and Chrome)
Goal: find a new DSP Netra, file it, and fold it into the universe.
1. Read `agents/netra_editions.json`. The next edition is the month after the last one listed.
2. In Claude in Chrome, open `https://www.dspim.com/latest-literature?search=Netra`. Find the newest Netra and its month (from the title or the cover date, not the file date).
   - If it is not newer than the last listed edition, finish `ok "No new edition yet"` with 0 rows and stop.
3. Download the PDF in Chrome. Then use the device tools to move it from Downloads to
   `C:\Users\harsh\Downloads\DSP_Netra_Archive\<YYYY>\Netra_<YYYY-MM>.pdf`. Create the year folder if needed. Never delete anything; if a file with that name exists, leave both and add `_new` to yours.
4. Stage the PDF into the workspace and run `python -m workers.netra_scan <staged.pdf> <YYYY-MM>`.
   This updates `agents/catalog_seed.json` (Netra usage counts) and writes `data/netra/<YYYY-MM>.json`.
5. Read the edition (pdftotext). Then:
   - For each catalog metric whose `latest` reading comes from Netra (`"Netra Mon-YY: ..."`), and which the new edition shows, replace it with the new reading in the same style, e.g. `Netra Dec-26: CAD 1.1% of GDP`.
   - For each page in `candidates` that shows a genuinely new number (not a restyle of an existing metric), append a catalog entry to `agents/catalog_seed.json` with all fields: `sec, metric, defn, latest, rx, free, paid, freq, hist, gotcha, built:"", also:"", n:1, netra:"1 editions (<ed> → <ed>)"`. Use the existing section names. Be honest about free sources; say "paid only" when it is.
   - Cross-check: compare Netra's India Co. P/E, EPS growth, FPI 12M flows, REER and gold fair value with `data/headline.json`. Note any gap above 3% as an event of kind `crosscheck`.
6. Finish `ok "Netra <Mon-YY> ingested: <n> metrics used, <k> new, <j> readings updated" <k+j> <YYYY-MM>` and send a push notification with the headline numbers.

## Agent: `supervisor` (Duty Analyst; cloud only)
Goal: keep every agent healthy and the numbers sane.
Runs at 08:41 IST, because GitHub starts the evening agents hours late and most finish by about 04:30 IST. So you are checking last evening's runs.
1. Read `status/summary.json` and `agents/registry.json`. For each live agent work out its state:
   failed; stuck (running for more than 45 min); stale (`last_success` older than `max_age_hours`); healthy.
2. If everything is healthy and was checked within 36 h, run the sanity checks (step 4), then finish `ok "All agents healthy"` and stop. Keep this path short.
3. For each unhealthy agent:
   - Read `status/agents/<id>.json` (`error`, `trace`) and the worker code in `workers/<id>.py`.
   - Your workspace cannot reach NSE, NSDL or FRED from the shell. Use WebFetch on the source page to see what changed (a new layout, renamed index or column, or a moved URL).
   - If the fix is clear, edit the worker, keep the change small, and commit with message `fix(<id>): <what changed>`. A push touching `workers/<id>.py` re-runs that agent on GitHub automatically.
   - If the source refuses GitHub's servers (HTTP 403, timeouts on every request), do not change code. Record an event of kind `blocked`, and push a notification saying which source and that the agent needs a PC or browser fallback.
   - Stuck: record it as an event; the next scheduled run resets it.
4. Sanity checks on `data/headline.json`. Flag any of these as an event of kind `anomaly`:
   - Nifty 50 P/E outside 10–45.
   - EPS moved more than 8% in a month, other than at the 31-Mar-2021 break.
   - P/E percentiles, growth and 10-year averages are on one earnings basis (`like_for_like` in `workers/valuation.py`). If NSE changes how it computes P/E again, every index's EPS jumps on one day: record it, because the scaling needs a second break date.
   - FPI 12M flows outside ±$60bn.
   - REER outside 70–120.
   - Any KPI's last point older than its agent's `max_age_hours` plus 3 days.
   From `data/series/gold_silver_fair_value_monthly.json` and `data/series/us_rates_liquidity_monthly.json` / `us_debt_stack_quarterly.json`:
   - Gold more than 60% above or below the fair-value midpoint, or the gold/silver ratio outside 30–130.
   - World Bank commodity prices more than 75 days old. The Pink Sheet comes out in the first week of each month, and its file link changes every January; the worker finds it on the commodity-markets page.
   - US HY spread outside 2–12%, or the AAA spread over the 10Y outside 0–3 pp.
   - US federal debt or total non-financial credit moving more than 5 pp of GDP in one quarter.
   From `data/series/promoter_selling_monthly.json`, `promoter_supply_quarterly.json` and `market_cap_concentration_monthly.json`:
   - 12M promoter selling outside $2–100bn, or a single month more than 4x its 12-month average (check for a filing error, e.g. value in lakhs).
   - Estimated promoter supply (gross, 4Q) below 1x or above 4x the 12M promoter selling (normal is about 2x: supply also counts dilution by new issues): one of the two feeds may be incomplete.
   - Known gap: before mid-2024 there is no market-cap check, so a mis-keyed old filing can still slip through (2020 holds one suspect ₹47,690 cr Sumitomo Chemical India sale). Don't re-flag it daily.
   - Top-10 share of market cap outside 10–40%, or the MCAP file covering fewer than 2,000 companies.
   - Over 30% of new insider XBRL files unreadable (the run fails), or the XBRL tag names changed (the parser finds no trades in a month with filings).
   From the Market Regime datasets (`nifty_regime_monthly.json`, `nifty_regime_daily.json`, `market_structure_signals_monthly.json`):
   - Breadth (% of Nifty 500 above its 200-DMA) outside 0–100, or the daily price files covering fewer than 400 of the 500 stocks.
   - India VIX outside 8–90, or the total-return store missing any of the 34 indices for more than 5 trading days.
   - A backlog of price or open-interest days still pending after 3 runs (check the agent's warnings).
   - The 200-DMA streak flipping sign without the Nifty crossing its 200-DMA in `nifty_regime_daily.json`.
   From the India Macro datasets: CPI YoY outside −3–15%, CPI food YoY more than 8 pp away from headline or moving more than 6 pp in a month (a sub-group read in place of the total), IIP YoY outside −25–30% (outside 2020), real GDP growth outside −10–15% (outside 2020–21),
   or CPI more than 45 days behind (MOSPI releases on the 12th). A sudden jump at a base-year switch (Jan-2026 CPI, Apr-2024 IIP) means the join needs checking.
   From the Rates & Credit datasets (`rates_liquidity_daily.json`, `bank_credit_fortnightly.json`, `credit_by_sector_monthly.json`, `money_supply_fortnightly.json`):
   - Call rate more than 1.5 pp away from repo on a normal day, or repo not one of RBI's announced rates.
   - Liquidity surplus/deficit beyond ±₹6 lakh cr, or a figure 100x off its neighbours (a ₹ billion vs ₹ crore unit slip in an old release).
   - Bank credit or deposit YoY outside −5–30% (the HDFC merger year Jul-2023 to Jun-2024 uses the `_xm` columns), or C/D ratio outside 60–100%.
   - Sector YoY for bank credit more than 3 pp away from the fortnightly statement's credit growth for the same month.
   - The latest bank statement more than 25 days old, or liquidity more than 5 working days old. RBI's archive URL or table layout changing shows up as `noparse` releases in the agent's warnings.
   From the External Sector datasets (`fx_reserves_weekly.json`, `bop_quarterly.json`, `external_trade_monthly.json`, `external_debt_quarterly.json`):
   - FX reserves outside US$250–1,000 bn, or a week-on-week move above US$25 bn (check for a ₹ crore vs US$ million column slip in an old WSS page).
   - Current account outside −6% to +4% of GDP, or goods + services + primary + secondary income not adding up to the current account within US$1.5 bn.
   - Services exports YoY outside −25% to +45%, or external debt/GDP outside 15–30%. Total external debt moving more than 10% in a quarter.
   - Latest reserves more than 10 days old, or the latest quarterly BoP more than 100 days past quarter-end. Comtrade months that stay empty for over 6 months after the month ends.
   From the Flows & Funds datasets (`mf_flows_monthly.json`, `domestic_flows_monthly.json`, `fpi_sector_fortnightly.json`, `fpi_debt_monthly.json`, `mtf_daily.json`):
   - Equity fund net inflow outside −₹25,000 to +₹75,000 cr in a month, or total MF AUM moving more than 12% month on month (an AMFI layout change shifting columns).
   - SEBI MF equity buying in a month more than ₹1.5 lakh cr either way, or the latest SEBI date more than 7 days old.
   - FPI sector weights not adding to 95–105%, or a fortnight missing for more than 25 days.
   - MTF book outside ₹0.3–5 lakh cr, or a day-on-day move above 15%. The worker leaves out days under half or over double their neighbours; a day still missing after a week means NSE never corrected its file.
   - NSE FII/DII: a weekday with no new row (NSE gives only the latest day, so missed days are lost; note them as events).
   From the Global & EM Equities datasets (`msci_relative_monthly.json`, `msci_code_checks.json`, `us_equity_valuation_monthly.json`, `global_liquidity_cycle_monthly.json`):
   - Any MSCI country whose status in `msci_code_checks.json` changed from ok to rejected (a code MSCI reassigned, or the OECD check series stopped).
   - A month-on-month move above 35% in any MSCI USD index, or CAPE outside 5–60.
   - G3 balance sheets YoY outside ±40%, or GSCPI outside ±5.
   - MSCI data more than 40 days old, or Shiller EPS more than 5 months behind price.
   From the India Co. Fundamentals datasets (`india_inc_quarterly.json`, `india_inc_balance_halfyearly.json`, `india_pe_bands_monthly.json`, `india_co_screened.json`):
   - Revenue YoY (ex-financials) outside −35% to +70%, profit-to-GDP outside 2–9%, or the share of loss-making firms outside 10–50%.
   - `companies_growth` falling more than 15% against the same quarter a year earlier, or the latest quarter still missing 75 days after it ended (results are due in 45 days; 60 for the March quarter).
   - Aggregate PAT margin moving more than 4 pp in one quarter: look for one company with a unit error (compare with `india_co_screened.json`). If you confirm one from its filing, record an event with the symbol, quarter and figure; don't edit the store by hand.
   - More than 25% of a run's downloads refused by NSE (agent warnings), or a new XBRL file prefix that `family()` in `workers/india_co.py` doesn't know.
   - A new large company with trading revenue out of all proportion to its profit (as with Rajesh Exports) belongs in `EXCLUDE_NONFIN`; propose it as an event.
5. Monthly releases (only between the 2nd and 10th of a month, and only for a month not yet in `store/macro_manual.csv`). Use WebSearch/WebFetch on official pages only (pib.gov.in, gst.gov.in, cga.nic.in, ppac.gov.in):
   - GST: the month's gross GST collections in ₹ crore and the YoY % stated in the release.
   - CGA "Monthly Accounts" for the latest month: fiscal deficit year-to-date as % of Budget Estimates; gross tax revenue YTD YoY %; central capital expenditure YTD YoY % (compute YoY from the two YTD figures CGA gives, and say so in `note`).
   - PPAC: total petroleum product consumption for the month and its YoY %.
   - AMFI monthly note / press release (amfiindia.com): SIP gross contribution (₹ crore), contributing SIP accounts (million), new SIP registrations and SIPs discontinued or matured (million), SIP stoppage ratio (discontinued ÷ new registrations, %, as AMFI states it or computed from its two figures — say which in `note`), SIP AUM (₹ lakh crore).
   - Demat accounts: total demat accounts (million) for the month, from NSE Market Pulse (nseindia.com), SEBI Bulletin (sebi.gov.in) or the depositories' own pages (nsdl.co.in, cdslindia.com) — NSDL + CDSL combined; name the page in `source`.
   Append one row per figure to `store/macro_manual.csv` (create it with the header if missing):
   `series,month,value,unit,source,recorded,note` where series is one of `gst_gross_collections_cr`, `gst_gross_collections_yoy_pct`,
   `fiscal_deficit_ytd_pct_of_be`, `gross_tax_revenue_ytd_yoy_pct`, `central_capex_ytd_yoy_pct`, `petroleum_consumption_kt`, `petroleum_consumption_yoy_pct`,
   `sip_gross_inflow_cr`, `sip_contributing_accounts_mn`, `sip_new_registrations_mn`, `sip_discontinued_mn`, `sip_stoppage_ratio_pct`, `sip_aum_lakh_cr`, `demat_accounts_mn`;
   month is `YYYY-MM` of the data; source is the exact page URL; recorded is today's date. Copy numbers exactly as published; if a figure isn't stated, leave it out.
   Also add pib.gov.in, amfiindia.com, nseindia.com and sebi.gov.in to the official pages you may use for these. You don't need to run any worker: the India Macro and Flows & Funds agents pick the file up on their next runs. Record an event of kind `data` listing what you added.
6. Finish with a one-line summary, e.g. `ok "2 healthy, 1 fixed (flows: NSDL table moved), 0 anomalies"`.

## Rules for every Claude agent
- Commit only inside this repo. Never write secrets, tokens or personal data into it. The repo is public.
- Keep the site's numbers derived, so publish no raw paid data. Free public series are fine.
- Prefer a small, reviewable change over a rewrite. If you are unsure a change is right, record an event and leave the code alone.
- Times in messages are IST.
