# Site front end

These files drive `chartbook.html`, the new site, built beside the current `index.html`. `index.html` uses none of them.

Plain HTML, CSS and ES modules. No build step and no libraries. The site only reads `data/` and `status/`; it never writes.

| File | What it does |
|---|---|
| `core.js` | Loads datasets, formats numbers and dates, percentiles, agent state. `HOLD` lists readings left out because the source is wrong. |
| `charts.js` | The chart kit: line, bars, hbar, dumbbell, range, table, heat, quilt, history strip. |
| `pages.js` | Which charts and readings each page shows. |
| `app.js` | Today, theme pages, Explorer, Agents, routing. |

**Add a chart:** append an entry to a page's group in `pages.js`: `{ id, ds:[datasets], cols:[columns], make:()=>({ title, sub, kind, ... }) }`. Build the title from the data so it stays true after the next run.

**Add a dataset:** nothing to do. Anything listed under an agent's `datasets` in `agents/registry.json` appears in Explorer.

**After fixing a bad series:** delete its line from `HOLD` in `core.js`.

Links from the current site work here too: `#universe` opens Today and `#control-room` opens Agents.
