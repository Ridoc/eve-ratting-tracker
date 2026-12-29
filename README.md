# EVE Ratting Tracker

A web-based tracker for EVE Online ratting sessions. It combines a live site timer and site helper with ESI data so you can keep track of **bounties, ESS payouts, loot, salvage, escalations, rare spawns, session performance, and ISK per hour** across one or multiple characters.

**Live tracker:** https://eve-ratting-tracker.onrender.com

The tracker is designed to stay useful even when ESI is delayed or temporarily unavailable: site timing and manual results are saved first, while ESI synchronization catches up separately.

## Screenshots

### Performance Dashboard

Review session income, average ratting ISK/h, best sessions, recent activity, and connected characters.

[![EVE Ratting Tracker Dashboard](docs/screenshots/dashboard.webp)](docs/screenshots/dashboard.webp?raw=1)

### Live Site Tracker

Choose the site and variant, track the active timer, and use the wave/trigger helper while running the anomaly.

[![EVE Ratting Tracker active site](docs/screenshots/tracker.webp)](docs/screenshots/tracker.svg?raw=1)

### History

Browse every completed site in one table, including duration, bounty, ISK/h, bonuses, loot, salvage, ESS payments, escalations, and rare-spawn results. A site that belongs to a session shows the session number; click it to see and correct the session's totals.

[![EVE Ratting Tracker History](docs/screenshots/history.webp)](docs/screenshots/history.webp?raw=1)

> The screenshots above use fictional characters and generated demo values. No real player or account data is shown.

## Main Features

- **EVE SSO / ESI integration** for character data, wallet activity, bounty information, ESS payouts, location, ship information, skills, and training queue.
- **Multiple characters** under the same tracker account, with one character designated as Main.
- **Site timer** with pause/resume support and immediate local saving.
- **Site and variant selection** with an Angel Cartel anomaly catalog covering the available anomaly tiers.
- **Wave and trigger helper** for supported sites, including site-specific variants where applicable.
- **Reference time** card while a site runs: your own median/best completed time for that site (per ship and fit), a live "left to / over your median" delta, and corp median lines when corp sharing is on.
- **EWAR kill-first infrastructure** for the wave helper: renders priority callouts and row badges from `static/npc_ewar_data.js` (only NPCs with a cited source are listed).
  - Add an NPC: one line in `npc_ewar_data.js` (`'<exact name>':{tags:[...],src:'https://...'}`) with a source that states the EWAR, then bump its `?v=` token in `templates/react.html`.
  - Add a tag: an `EWAR_TAG_INFO` entry plus a `.ewar-<tag>` rule in `static/app.css` (stats_wave section).
- **Session tracking** so multiple sites can be grouped into one ratting session, and sessions on the same evening grouped for ESS matching.
- **Income tracking** for bounty, ESS, loot, salvage, sold escalations, escalations run personally, and commander/rare-spawn drops.
- **Performance dashboard** with Total ISK, one Ratting ISK/h (by ship or all ships, with its bounty/ESS/loot/salvage/rare parts), Sites, Best site, Recommended Site, and Recent Runs grouped by evening.
  - **Recommended Site** names the best current site type, based on your last 12 completed sites (bounty, ESS, loot, salvage); sites still awaiting ESI confirmation for their session are left out and named.
- **History** with one site table and editable results; a session is corrected by clicking its number in the Session column, which opens its totals, loot, salvage and a Delete option. Its ISK/hr column is the dashboard chart's Ratting ISK/h basis (bounty + ESS share + loot + salvage + rare drop), not bounty alone, so a site reads the same way everywhere.
  - Filter the site table by text (anomaly, variant, system, ship, fit), site, ship and date range, and sort by Date, System, Anomaly, Ship, Time, Bounty or ISK/hr. Filter and sort state lives in the URL, so views can be bookmarked and the pager keeps them.
  - **Download CSV** exports every run matching the current filters and sort (not just the visible page) from `/api/history/runs.csv`, `isk_per_hour` on the same Ratting ISK/h basis as the site table; `ess_share_isk`, `session_loot_share_isk` and `session_salvage_share_isk` break that figure's shares out, and `income_isk` is their sum with bounty and the rare drop (bounty_isk, loot_value_isk, salvage_value_isk and total_isk stay the run's own, unapportioned values). Text cells starting with `=`, `+`, `-`, `@`, tab or CR are prefixed with `'` so spreadsheets do not run them as formulas.
  - TODO: `docs/screenshots/history.webp` predates the filter bar and Ship column and needs to be retaken.
- **Statistics** for site performance, escalation rates, rare spawns, ship performance, ship × site, fits by site and milestones, with a Corp compare section (character SP and training queue stay under **Pilots**).
- **Statistics → Fit by Site** ranks your own ships and fits by average ISK/h at each site, with an on-demand corp comparison; **History → Corp compare** and **Statistics → Corp compare** share the same data and request.
- **Background ESI synchronization** so an ESI delay does not stop the active tracker.

## How to Use

1. Open the app and **Log in with EVE Online**. It opens on the **Dashboard**.
2. Use **Connect Another Character** if you want to track additional characters on the same account.
3. In **Pilots**, choose which connected character should be your **Main**.
4. Open **Tracker** (second menu item) and select the site, variant, and participating character(s).
5. Press **Start Site** when you begin the site. The timer starts immediately.
6. Follow the **wave composition and trigger helper** when the selected site has confirmed helper data.
7. When the site is finished, press **Complete Site** and record any escalation, rare spawn, or other result that applies.
8. When you are finished ratting, end the session (in the **Tracker**) and add any **loot or salvage** collected during that session. A session you leave open shows as a banner at the top of the **Dashboard**, where you can resume it or end it.
9. Use **Sync ESI** when needed. Bounty and ESS information is matched to your tracked activity as ESI data becomes available.
10. Review your results in **Dashboard**, **History**, and **Statistics**.

## Ship Tracking

- The ship flown is filled in from your ESI-synced character data as each site run starts. `ESI_SHIP_DETECT` only controls the manual **Detect Ship** action for an already-active run.
- **Statistics → Ship Performance** breaks down sites, pilots, average ISK/site and ISK/h, and best bounty of one site by ship.
- **Statistics → Ship × Site** shows which ships perform best on which anomaly.
- You can set a personal fit label per ship (e.g. "Ishtar - ratting fit") to tell builds apart in your own stats. The pasted EFT fitting text itself always stays private to you — only the label can ever be shared, and only if you opt in separately (see Corp Sharing & Privacy).

## Corp Sharing & Privacy

Corp sharing is **off by default** and opt-in per character, configured in **Settings**.

- When you opt a character in, the **Corp compare** tab (under **History**) becomes visible to other tracker users whose characters are currently in the same player corporation as yours.
- It shows exactly one corporation per viewer: your Main character's corporation, or — if your Main isn't currently in a player corp or hasn't synced with EVE recently — that of your earliest-connected character who is in a player corporation and has synced recently. There is no corp picker; each account can only ever see its own corp.
- Shared data is limited to: your character/pilot name, your corporation's name, sites completed, ratting time, bounty ISK, bounty ISK/h, best ISK/h, top site, ship types flown (with per-ship pilot counts and average durations), ship × site breakdowns, and per-site median run durations (with run and pilot counts, never the site variant) — never wallet, ESS, loot/salvage, escalations, rare spawns, notes, or systems/locations.
- Fit labels are a second, separate opt-in. When enabled, only the label you typed is shared (e.g. "Ishtar - ratting fit") — the EFT fitting text itself is never shared. Fit sharing also shares per-site run counts, average duration and ISK/h for each fit (shown on the **Statistics** page). If you turned fit sharing on before this existed, per-site results stay private until you press "Also share per-site fit stats" in Settings.
- Characters in an NPC corporation are never shared, and sharing requires an ESI sync within the last ~6 hours to stay live; a character that goes stale drops out of the corp view until it syncs again.
- Toggling sharing off takes effect immediately. Set `CORP_SHARING_ENABLED=0` to disable the feature for the whole server.

## Understanding the Income Numbers

**Ratting ISK/h** measures ratting performance using **Bounty + ESS + loot + salvage** over the tracked site time (rare drops count as loot); escalations are not counted. The Dashboard shows it for your current ship, or for all ships together, with the number of sites it's based on and a confidence word ("4 sites, too few" up to "40+ sites, high confidence"). The Dashboard chart shows the same basis per site — each loot/salvage share is estimated from the session's own loot/salvage when it wasn't entered per site.

**Best site** is the site type with the best average Ratting ISK/h for that ship, shown as soon as one is completed, with the same confidence word as above since it can still move a lot on few sites.

**Total ISK** represents the actual recorded session income and can also include **loot, salvage, rare drops, and realized escalation value**.

For escalations:

- **Sold** counts the sale value as realized income.
- **Ran Myself** counts the recorded escalation loot value as realized income.
- Pending/unrealized escalations do not inflate the income totals.

When corp sharing is on, the Dashboard chart's **Corp average** chip draws a flat line per
site type from your corporation's shared ISK/h (bounty only, per pilot - not the same basis
as your own dots) and a like-for-like row comparing the two. It fetches corp data only once
you turn it on.

## Site Helper Notes

The site helper only shows wave/trigger information that has been added to the tracker. Some sites have multiple layouts or variants, while others use a single standard layout.

When a variant can be identified directly from EVE's site information, the tracker may show a short hint under the variant selector. For example, **Angel Haven's Rock Haven / Pirate Gate** can be identified by its warp-in popup.

---

This is a community EVE Online tracking project. EVE Online and all related trademarks are the property of CCP hf.
