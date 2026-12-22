# Site front end

These files drive `chartbook.html`, the new site, built beside the current `index.html`. `index.html` uses none of them.

Plain HTML, CSS and ES modules. No build step and no libraries. The site only reads `data/` and `status/`; it never writes.

| File | What it does |
|---|---|
| `core.js` | Loads datasets, formats numbers and dates, percentiles, agent state. `HOLD` lists readings left out because the source is wrong. |
| `charts.js` | The chart kit: line, bars, hbar, dumbbell, range, table, heat, quilt, history strip. |
| `pages.js` | Which charts and readings each page shows. |
| `app.js` | Today, theme pages, Explorer, Agents, routing, search, and the five-minute check for new data. |
| `motion.js`, `motion.css` | Transitions: what moves, when, and for how long. |

**Add a chart:** append an entry to a page's group in `pages.js`: `{ id, ds:[datasets], cols:[columns], make:()=>({ title, sub, kind, ... }) }`. Build the title from the data so it stays true after the next run.

**Add a dataset:** nothing to do. Anything listed under an agent's `datasets` in `agents/registry.json` appears in Explorer.

**After changing any file here:** raise every `?v=` number in `chartbook.html` by one. GitHub Pages lets browsers keep files for 10 minutes; the number makes them fetch the matching set at once, instead of pairing a new page with old scripts.

**When an agent publishes:** nothing to do. An open page looks for new data every five minutes, fetches again only the datasets whose agent has run, and changes only the figures and charts that differ. `check()` in `app.js` does this and `pull()` in `core.js` finds what changed.

**After fixing a bad series:** delete its line from `HOLD` in `core.js`.

Links from the current site work here too: `#universe` opens Today and `#control-room` opens Agents.
