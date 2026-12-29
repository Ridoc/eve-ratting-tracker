// tests/chart_math.test.mjs
//
// TDD red phase for plan-spec-dashboard-isk-chart-redesign.yaml BATCH_1 ("chart maths, tested first").
// static/chart_math.js does not exist yet. This file documents the inferred API contract that the
// implementer (a later, separate step) must build to make these tests pass. Nothing here is implemented
// by the test-writer; it only defines the contract and proves RED.
//
// chart_math.js must be CommonJS (ASSUMPTIONS.A1: package.json has no "type", so a .js file is CommonJS
// for node and a classic script in the browser). It is imported here via a default import and destructured,
// so the test does not depend on named-export static analysis of a CJS module:
//
//   import chartMath from '../static/chart_math.js';
//   const { PAUSE_DAYS, findPauses, ... } = chartMath;
//
// ---------------------------------------------------------------------------------------------------
// INFERRED API CONTRACT (static/chart_math.js, module.exports = { ... }, pure, no DOM):
//
// Shared shapes:
//   Site = { id, endedAt: <ISO 8601 string, with offset or Z>, type: <string>, confirmed: <bool>,
//            hasRate: <bool>, iskPerHour: <number|null>, totalIsk: <number>, escalation: <number|null> }
//   Point = { x: <number>, y: <number> }
//
// 1. PAUSE_DAYS
//    Constant = 3. A pause is 3 or more calendar days between two sites that follow each other among
//    ALL sites of the period (LAYOUT.pause, INTERVIEW A2/A7).
//
// 2. calendarDayKey(isoString) -> "YYYY-MM-DD"
//    Local calendar date of an ISO timestamp (not a UTC slice), used as the day-grouping key.
//
// 3. calendarDaysBetween(isoA, isoB) -> integer
//    Number of calendar days between the local dates of isoA and isoB (isoB's day minus isoA's day),
//    computed from local date components, not divided milliseconds - so it survives a month boundary or
//    a daylight-saving change without drifting by a fraction.
//
// 4. findPauses(allSitesSortedOrNot) -> Array<{ afterId, days }>
//    allSites = every site of the period (any type, provisional or without a rate), found once. Sorts by
//    endedAt internally. For each adjacent pair, if calendarDaysBetween(prev, next) >= PAUSE_DAYS, emits
//    { afterId: prev.id, days: thatGap }. A type filter is never applied before this call, so a filter can
//    never invent a pause (LAYOUT.pause).
//
// 5. computeLayout(visibleSites, pauses) -> Array<{ id, step, pauseDaysLabel }>
//    visibleSites = sites already filtered to the selected type(s), in chronological order, including a
//    site without a rate (LAYOUT.x, MARKS.no_rate). pauses = output of findPauses(allSites) (the full,
//    unfiltered list). Output is parallel to visibleSites (same length and order):
//      - step: distance from the previous VISIBLE site, in steps - 1 for the same local day, 1.5 for a new
//        day with no real pause between, 2.5 for a new day where at least one real pause (from `pauses`)
//        falls between the previous and this visible site (the new day step plus exactly one step). The
//        first entry always has step 0.
//      - pauseDaysLabel: null, or the integer calendarDaysBetween(prev.endedAt, this.endedAt) when at least
//        one real pause lies between the two visible sites - even when two (or more) pauses from the full
//        list fall in that gap, this is still one label with the total calendar days between the two
//        visible endpoints (LAYOUT.pause: "the number is the calendar days between these two sites").
//
// 6. monotoneInterpolate(points, x) -> number
//    points sorted ascending by x. Returns the y value of a monotone cubic interpolation at x, which must
//    never leave the range [min(neighbour ys), max(neighbour ys)] of the two points surrounding x
//    (MARKS.line: "never above or below its neighbours").
//
// 7. computeTrend(points) -> { slope, intercept, flat }
//    points = confirmed, rated dots of one type; x is dot position (not time). Least-squares straight line.
//    flat = true (slope = 0, intercept = mean of ys) when points.length < 4 (MARKS.type_average: "SITE_COUNT
//    under 4 gives a flat line at the mean").
//
// 8. meanAndDirection(points) -> { mean, direction }
//    mean = mean of the ys. direction = 'steady' | 'rising' | 'falling': 'steady' when the change of
//    computeTrend(points) across the visible x range is under 5% of the mean, else the sign of the slope's
//    change (MARKS.average_value).
//
// 9. layoutEndLabels(labels) -> Array<string>  (ids of the labels that are kept, in input order)
//    labels: Array<{ id, kind: 'corp'|'trend'|'type', siteCount?, y }>, kind='type' entries carry
//    siteCount. Labels are kept 28 px apart by y; when not all fit, they are dropped in this fixed order:
//    all 'corp' labels first, then the 'trend' label, then 'type' labels starting from the smallest
//    siteCount, until the remaining labels are each >= 28px apart (MARKS.end_labels).
//
// 10. yScale(maxVisibleValue) -> { min, max }
//     min = 0, max = maxVisibleValue * 1.1 (LAYOUT.y: "from 0 to the largest visible dot or corp line plus
//     10 percent").
//
// 11. stripSegments(site) -> { bounty, loot, escalation, total }
//     site = { bounty, ess, loot, salvage, escalation, totalIsk }. bounty segment includes ESS
//     (ASSUMPTIONS.A4), loot segment includes salvage and rare drops, escalation is its own segment.
//     bounty + loot + escalation === total (STRIP.split_chip, acceptance "segments that add up to total").
//
// 12. weightedCorpAverage(rows) -> { [typeName]: number }
//     rows: Array<{ site?, anomaly?, avg_isk_hr, runs }>. Groups by (row.site ?? row.anomaly) - the one
//     average function reads `site`, else `anomaly` (CORP.row_forms) - and returns, per type,
//     sum(avg_isk_hr * runs) / sum(runs) (CORP.line formula).
//
// 13. typeStyle(typeName, anomalies) -> { shape, color }
//     anomalies = ordered array of known type names (ANOMALIES). 'Angel Haven' -> { shape:'circle',
//     color:'#257de0' }, 'Angel Hub' -> { shape:'diamond', color:'#ee7fac' } always. Every other name in
//     `anomalies` gets one of 5 shapes x 6 colours (30 combinations) by its place in the list, each
//     combination unique. A name not found in `anomalies` gets { shape:'cross', color:'#8aa0b5' }
//     (MARKS.colours).
//
// 14. filterForStats(sites) -> Array<Site>
//     Keeps only sites with confirmed === true && hasRate === true. Used before feeding dots into the
//     line, the averages, the gap stems and siteCount (MARKS.confirmed, MARKS.no_rate, MARKS.SITE_COUNT -
//     "provisional and rate-less sites in no line, average or SITE_COUNT").
//
// 15. siteCount(sites, type) -> integer
//     Count of filterForStats(sites) whose type === type (MARKS.SITE_COUNT).
//
// 16. selectTypes(remembered, availableTypesRanked) -> Array<string>
//     availableTypesRanked = all site types of the period, already ordered by SITE_COUNT desc then name
//     (ties broken by name). remembered = null/undefined (never stored) -> first three of
//     availableTypesRanked. remembered = [] (explicit empty list, every type switched off) -> []
//     (CHIPS.types: "the old key may hold an empty list, which would now mean an empty chart"). remembered
//     = a non-empty list with no overlap with availableTypesRanked -> first three (fallback).
//     remembered = a non-empty list that does overlap -> the overlapping subset, in availableTypesRanked
//     order.
//
// 17. FIXED_SHOW_NAMES
//     Array of the only option names the show= query param may carry: ['trend','gap','split','escalation',
//     'corp'] (CHIPS.options/options_state).
//
// 18. parseShow(showString) -> Array<string>
//     Comma-split showString, keeping only tokens in FIXED_SHOW_NAMES in FIXED_SHOW_NAMES order; any other
//     token is ignored (CHIPS.options_state: "anything else ignored").
//
// 19. serializeShow(optionNames) -> string
//     Comma-joined, filtered to FIXED_SHOW_NAMES, in FIXED_SHOW_NAMES order; '' when none are on.
// ---------------------------------------------------------------------------------------------------
//
// --- BATCH_3 additions (plan-spec-dashboard-isk-chart-redesign-followup-2.yaml, DESIGN.BASIS.average, ---
// --- DESIGN.CHART.average/filter/ship_tick, DESIGN.CHART.end_label) - RED, not yet implemented -------
//
// WeightedPoint = { x: <number>, y: <number>, w: <number> }  (y = the site's own rate, w = its time
// weight, e.g. seconds; this mirrors the {x, y} shape dashboard_beta.js already builds for
// computeTrend/meanAndDirection at dashboard_beta.js:162-164, just adding `w` so the call site only
// needs to add one field, not restructure)
//
// 20. weightedAverage(points: WeightedPoint[]) -> number
//     sum(y*w) / sum(w) over all points - i.e. sum(income)/sum(time) when y = income/seconds and
//     w = seconds (DESIGN.BASIS.average: "sum of income / sum of time ... not the mean of the single
//     rates"). 0 when points is empty or every w is 0.
//
// 21. weightedTrend(points: WeightedPoint[]) -> { slope, intercept, flat }
//     Weighted least-squares line (minimising sum(w*(y - (slope*x+intercept))^2)). Same flat-under-4
//     threshold as computeTrend: points.length < 4 -> { slope: 0, intercept: weightedAverage(points),
//     flat: true }. With >= 4 points of unequal x the fitted line always passes through the weighted
//     centroid (mean x weighted by w, weightedAverage(points)) - this is the acceptance oracle: the
//     slope*x+intercept value at the weighted-mean x always equals weightedAverage(points) (DESIGN.CHART
//     "the sloped line ... runs through that average"). One point: flat, intercept = that point's own y.
//
// 22. weightedMeanAndDirection(points: WeightedPoint[]) -> { mean, direction }
//     mean = weightedAverage(points). direction = 'steady'|'rising'|'falling', computed from
//     weightedTrend(points) across the visible x range exactly as meanAndDirection does from
//     computeTrend (same 5%-of-mean threshold, same flat-under-4 behaviour so direction is always
//     'steady' with fewer than 4 points).
//
// 23. selectTypesForShip(sites, ship, remembered) -> { ranked, counts, selected }
//     sites: Array<Site & { ship: string|null }>. ship: string|null|undefined - null/undefined means
//     "All ships" (no filtering by ship); otherwise only sites with that exact ship name are considered
//     (DESIGN.SHIP.of_a_site: ship matching is by name, case-insensitive elsewhere, but this helper takes
//     an already-normalised ship string). `ranked`: type names of filterForStats(sites) restricted to
//     `ship`, ordered by count desc then name asc (same rule as the existing typeNamesByCount in
//     dashboard_beta.js, just ship-scoped - DESIGN.CHART.filter: "SITE_COUNT, type chips ... follow the
//     ship chip"). `counts`: { [type]: n } for that same ship-restricted set. `selected`:
//     selectTypes(remembered, ranked) - the top-3-or-remembered chip selection, now computed from the
//     ship-scoped ranking so a ship change can change which 3 types are on by default.
//     Pauses are NOT part of this contract: findPauses must still always be called with the full,
//     unfiltered site list of the period regardless of which ship is selected (DESIGN.CHART.filter:
//     "Pauses are still found from all sites of the period") - selectTypesForShip has no say over, and
//     never substitutes for, the list handed to findPauses.
//
// 24. shipChangeTicks(visibleSites) -> Array<{ id, shipChangeLabel }>
//     visibleSites: Array<{ id, endedAt, ship: string|null }>, any order (sorted internally by endedAt,
//     like computeLayout). Output is parallel to the sorted input (same length and order). The first
//     entry always has shipChangeLabel: null. For i > 0: when sorted[i-1].ship and sorted[i].ship are
//     both non-null and different, shipChangeLabel = "now " + sorted[i].ship (DESIGN.CHART.ship_tick:
//     "axis tick \"now Vargur\""); otherwise null. This is meaningful only "under All ships" per the
//     design text, but the function itself is a pure, ship-chip-agnostic helper - the caller (not
//     chart_math.js) decides to call it only when the All ships chip is active. A ship-change tick that
//     lands on the same visible boundary as a pause is reported as two independent facts for the same
//     id - this ship-change label here, and computeLayout's own pauseDaysLabel for that id from the
//     ordinary pause computation - the caller combines them into one on-axis tick with both texts
//     (DESIGN.CHART.ship_tick: "together with a pause one tick with both texts. No extra distance").
// ---------------------------------------------------------------------------------------------------

import { test } from 'node:test';
import assert from 'node:assert/strict';
import chartMath from '../static/chart_math.js';

const {
  PAUSE_DAYS,
  calendarDayKey,
  calendarDaysBetween,
  findPauses,
  computeLayout,
  monotoneInterpolate,
  computeTrend,
  meanAndDirection,
  layoutEndLabels,
  yScale,
  stripSegments,
  weightedCorpAverage,
  dropRateText,
  typeStyle,
  filterForStats,
  siteCount,
  selectTypes,
  FIXED_SHOW_NAMES,
  parseShow,
  serializeShow,
  weightedAverage,
  weightedTrend,
  weightedMeanAndDirection,
  selectTypesForShip,
  shipChangeTicks,
} = chartMath ?? {};

function siteAt(id, endedAt, overrides = {}) {
  return {
    id,
    endedAt,
    type: 'Angel Haven',
    confirmed: true,
    hasRate: true,
    iskPerHour: 50_000_000,
    totalIsk: 50_000_000,
    escalation: null,
    ...overrides,
  };
}

// --- 1. a curve that never leaves the range of its two neighbours -----------------------------------

test('monotoneInterpolate never leaves the range of its two surrounding neighbours', () => {
  const points = [
    { x: 0, y: 10 },
    { x: 1, y: 90 },
    { x: 2, y: 20 },
    { x: 3, y: 95 },
  ];
  for (let i = 0; i < points.length - 1; i++) {
    const lo = Math.min(points[i].y, points[i + 1].y);
    const hi = Math.max(points[i].y, points[i + 1].y);
    for (const frac of [0.1, 0.25, 0.5, 0.75, 0.9]) {
      const x = points[i].x + frac * (points[i + 1].x - points[i].x);
      const y = monotoneInterpolate(points, x);
      assert.ok(
        y >= lo - 1e-6 && y <= hi + 1e-6,
        `interpolated y=${y} at x=${x} left the neighbour range [${lo}, ${hi}]`
      );
    }
  }
});

// --- 2. one connected line across a real pause, that piece marked as pause --------------------------

test('a real pause keeps one connected line, with the crossing piece marked as a pause', () => {
  const all = [
    siteAt('a', '2026-01-01T12:00:00Z'),
    siteAt('b', '2026-01-10T12:00:00Z'), // 9 days later: real pause
    siteAt('c', '2026-01-11T12:00:00Z'),
  ];
  const pauses = findPauses(all);
  assert.equal(pauses.length, 1);
  assert.equal(pauses[0].afterId, 'a');

  const layout = computeLayout(all, pauses);
  assert.equal(layout.length, 3, 'the line stays connected: every site keeps its slot');
  assert.equal(layout[0].pauseDaysLabel, null);
  assert.equal(layout[1].pauseDaysLabel, 9, 'the b slot is marked with the pause it follows');
  assert.equal(layout[1].step, 2.5);
  assert.equal(layout[2].pauseDaysLabel, null);
});

// --- 3. 4 sites of one type 4 days apart with other types between them, filtered: no pause ----------

test('4 sites of one type 4 days apart, with other types filling the gaps, give one connected line and no pause when filtered to that type', () => {
  const all = [
    siteAt('s1', '2026-02-01T12:00:00Z', { type: 'Angel Sanctum' }),
    siteAt('x1', '2026-02-02T12:00:00Z', { type: 'Angel Haven' }),
    siteAt('x2', '2026-02-03T12:00:00Z', { type: 'Angel Hub' }),
    siteAt('s2', '2026-02-05T12:00:00Z', { type: 'Angel Sanctum' }),
    siteAt('x3', '2026-02-06T12:00:00Z', { type: 'Angel Haven' }),
    siteAt('x4', '2026-02-07T12:00:00Z', { type: 'Angel Hub' }),
    siteAt('x5', '2026-02-08T12:00:00Z', { type: 'Angel Haven' }),
    siteAt('s3', '2026-02-09T12:00:00Z', { type: 'Angel Sanctum' }),
    siteAt('x6', '2026-02-10T12:00:00Z', { type: 'Angel Hub' }),
    siteAt('x7', '2026-02-11T12:00:00Z', { type: 'Angel Haven' }),
    siteAt('x8', '2026-02-12T12:00:00Z', { type: 'Angel Hub' }),
    siteAt('s4', '2026-02-13T12:00:00Z', { type: 'Angel Sanctum' }),
  ];
  const pauses = findPauses(all);
  assert.equal(pauses.length, 0, 'no gap in the full list ever reaches PAUSE_DAYS');

  const sanctumOnly = all.filter((s) => s.type === 'Angel Sanctum');
  const layout = computeLayout(sanctumOnly, pauses);
  assert.equal(layout.length, 4, 'one connected line of 4 sites');
  for (const slot of layout) {
    assert.equal(slot.pauseDaysLabel, null, 'no pause tick is invented by the filter');
  }
});

// --- 4. a real pause under a filter: one tick with the days between the two visible sites -----------

test('under a filter, a real pause between two visible sites gives one tick with the calendar days between them', () => {
  const all = [
    siteAt('a', '2026-03-01T12:00:00Z', { type: 'Angel Haven' }),
    siteAt('b', '2026-03-02T12:00:00Z', { type: 'Angel Hub' }), // filtered out
    siteAt('c', '2026-03-10T12:00:00Z', { type: 'Angel Haven' }), // 9 days after b: pause
  ];
  const pauses = findPauses(all);
  assert.equal(pauses.length, 1);

  const havenOnly = all.filter((s) => s.type === 'Angel Haven');
  const layout = computeLayout(havenOnly, pauses);
  assert.equal(layout.length, 2);
  assert.equal(layout[1].pauseDaysLabel, 9, 'the label is the days between the two VISIBLE sites, not the hidden one');
  assert.equal(layout[1].step, 2.5);
});

test('two pauses lying between two visible sites still give exactly one tick, labelled with the total days between them', () => {
  const all = [
    siteAt('a', '2026-04-01T12:00:00Z', { type: 'Angel Haven' }),
    siteAt('b', '2026-04-10T12:00:00Z', { type: 'Angel Hub' }), // 9 days: pause #1, filtered out
    siteAt('c', '2026-04-20T12:00:00Z', { type: 'Angel Haven' }), // 10 days after b: pause #2
  ];
  const pauses = findPauses(all);
  assert.equal(pauses.length, 2, 'two real pauses in the full list');

  const havenOnly = all.filter((s) => s.type === 'Angel Haven');
  const layout = computeLayout(havenOnly, pauses);
  assert.equal(layout.length, 2);
  assert.equal(layout[1].pauseDaysLabel, calendarDaysBetween(all[0].endedAt, all[2].endedAt));
  assert.equal(layout[1].step, 2.5, 'still only one 2.5-step tick, not one per pause');
});

// --- 5. slot distances 1, 1.5, 2.5 - same day, new day, pause, month crossing, DST -------------------

test('slot distance is 1 for two sites on the same local day', () => {
  const sites = [
    siteAt('a', '2026-05-05T09:00:00Z'),
    siteAt('b', '2026-05-05T18:00:00Z'),
  ];
  const layout = computeLayout(sites, []);
  assert.equal(layout[1].step, 1);
});

test('slot distance is 1.5 for a new day with no pause between', () => {
  const sites = [
    siteAt('a', '2026-05-05T23:00:00Z'),
    siteAt('b', '2026-05-06T01:00:00Z'),
  ];
  const layout = computeLayout(sites, []);
  assert.equal(layout[1].step, 1.5);
});

test('slot distance is 2.5 across a real pause', () => {
  const sites = [
    siteAt('a', '2026-05-05T12:00:00Z'),
    siteAt('b', '2026-05-15T12:00:00Z'),
  ];
  const pauses = findPauses(sites);
  const layout = computeLayout(sites, pauses);
  assert.equal(layout[1].step, 2.5);
});

test('slot distance stays correct for a new day across a month boundary', () => {
  const sites = [
    siteAt('a', '2026-01-31T23:30:00Z'),
    siteAt('b', '2026-02-01T00:30:00Z'),
  ];
  const layout = computeLayout(sites, []);
  assert.equal(layout[1].step, 1.5, 'a new calendar day across a month end is still just one day later');
});

test('slot distance stays correct for a new day across a daylight-saving change', () => {
  // EU spring-forward, 2026-03-29: clocks jump 02:00 -> 03:00 local. Real elapsed time between these two
  // moments is only 23 hours, but it is still exactly one new calendar day.
  const sites = [
    siteAt('a', '2026-03-29T00:30:00+01:00'),
    siteAt('b', '2026-03-29T23:30:00+02:00'),
  ];
  const layout = computeLayout(sites, []);
  assert.equal(layout[1].step, 1.5, 'a DST jump must not be mistaken for a 2-day gap or for no day change at all');
});

// --- calendarDaysBetween / calendarDayKey directly, incl. DST --------------------------------------

test('calendarDaysBetween counts whole calendar days, not fractional elapsed time, across a DST change', () => {
  assert.equal(calendarDaysBetween('2026-03-29T00:30:00+01:00', '2026-03-29T23:30:00+02:00'), 1);
});

test('calendarDayKey gives the local calendar date', () => {
  assert.equal(typeof calendarDayKey('2026-05-05T09:00:00Z'), 'string');
});

test('PAUSE_DAYS is 3', () => {
  assert.equal(PAUSE_DAYS, 3);
});

// --- 6. a site without a rate keeps its slot ---------------------------------------------------------

test('a site without a rate (0 seconds) keeps its slot in the layout', () => {
  const sites = [
    siteAt('a', '2026-06-01T12:00:00Z'),
    siteAt('b', '2026-06-02T12:00:00Z', { hasRate: false, iskPerHour: null }),
    siteAt('c', '2026-06-03T12:00:00Z'),
  ];
  const layout = computeLayout(sites, []);
  assert.equal(layout.length, 3, 'the rate-less site is not dropped from the layout');
  assert.equal(layout.find((s) => s.id === 'b') !== undefined, true);
});

// --- 7. a flat trend under 4 sites -------------------------------------------------------------------

test('computeTrend is flat (slope 0, intercept = mean) under 4 points', () => {
  const points = [
    { x: 0, y: 10 },
    { x: 1, y: 100 },
    { x: 2, y: 10 },
  ];
  const trend = computeTrend(points);
  assert.equal(trend.flat, true);
  assert.equal(trend.slope, 0);
  const mean = (10 + 100 + 10) / 3;
  assert.ok(Math.abs(trend.intercept - mean) < 1e-6);
});

test('computeTrend is not flat with 4 or more points', () => {
  const points = [
    { x: 0, y: 10 },
    { x: 1, y: 20 },
    { x: 2, y: 30 },
    { x: 3, y: 40 },
  ];
  const trend = computeTrend(points);
  assert.equal(trend.flat, false);
});

// --- 8. end labels 14px apart, or dropped in order corp, all-sites trend, smallest SITE_COUNT --------

test('end labels are kept when 28px apart', () => {
  const labels = [
    { id: 'haven', kind: 'type', siteCount: 20, y: 0 },
    { id: 'hub', kind: 'type', siteCount: 10, y: 28 },
  ];
  const kept = layoutEndLabels(labels);
  assert.deepEqual(kept.sort(), ['haven', 'hub'].sort());
});

test('end labels that collide drop corp first, then the all-sites trend, then the smallest SITE_COUNT type', () => {
  const labels = [
    { id: 'corp-haven', kind: 'corp', y: 0 },
    { id: 'trend', kind: 'trend', y: 2 },
    { id: 'haven', kind: 'type', siteCount: 20, y: 4 },
    { id: 'hub', kind: 'type', siteCount: 3, y: 6 },
  ];
  const kept = layoutEndLabels(labels);
  assert.ok(!kept.includes('corp-haven'), 'corp is dropped first');
  assert.ok(!kept.includes('trend'), 'the all-sites trend is dropped next');
  assert.ok(!kept.includes('hub'), 'the smallest SITE_COUNT type is dropped before a larger one');
  assert.ok(kept.includes('haven'), 'the largest SITE_COUNT type survives');
});

// --- y scale -------------------------------------------------------------------------------------

test('yScale runs from 0 to the largest visible value plus 10 percent', () => {
  const scale = yScale(100);
  assert.equal(scale.min, 0);
  assert.ok(Math.abs(scale.max - 110) < 1e-6);
});

// --- 9. segments that add up to total -----------------------------------------------------------

test('strip segments (bounty incl. ESS, loot incl. salvage, escalation) add up to the site total', () => {
  const site = { bounty: 30_000_000, ess: 5_000_000, loot: 10_000_000, salvage: 2_000_000, escalation: 3_000_000, totalIsk: 50_000_000 };
  const segs = stripSegments(site);
  assert.ok(Math.abs(segs.bounty + segs.loot + segs.escalation - segs.total) < 1e-6);
  assert.ok(Math.abs(segs.total - site.totalIsk) < 1e-6);
});

// --- 10. the same corp average from rows with `site` and rows with `anomaly`, weighted by runs -------

test('weightedCorpAverage gives the same result whether rows use `site` or `anomaly` for the type', () => {
  const rowsWithSite = [
    { site: 'Angel Haven', avg_isk_hr: 60_000_000, runs: 10 },
    { site: 'Angel Haven', avg_isk_hr: 80_000_000, runs: 5 },
  ];
  const rowsWithAnomaly = [
    { anomaly: 'Angel Haven', avg_isk_hr: 60_000_000, runs: 10 },
    { anomaly: 'Angel Haven', avg_isk_hr: 80_000_000, runs: 5 },
  ];
  const expected = (60_000_000 * 10 + 80_000_000 * 5) / 15;
  const r1 = weightedCorpAverage(rowsWithSite);
  const r2 = weightedCorpAverage(rowsWithAnomaly);
  assert.ok(Math.abs(r1['Angel Haven'].avg - expected) < 1e-6);
  assert.ok(Math.abs(r2['Angel Haven'].avg - expected) < 1e-6);
  assert.equal(r1['Angel Haven'].avg, r2['Angel Haven'].avg);
  assert.equal(r1['Angel Haven'].runs, 15);
});

test('weightedCorpAverage filters by ship, case-insensitively, when a ship is given', () => {
  const rows = [
    { site: 'Angel Haven', ship: 'Vargur', avg_isk_hr: 60_000_000, runs: 10 },
    { site: 'Angel Haven', ship: 'Golem', avg_isk_hr: 10_000_000, runs: 1 },
  ];
  const vargurOnly = weightedCorpAverage(rows, 'vargur');
  assert.equal(vargurOnly['Angel Haven'].avg, 60_000_000);
  assert.equal(vargurOnly['Angel Haven'].runs, 10);
  const golemOnly = weightedCorpAverage(rows, 'GOLEM');
  assert.equal(golemOnly['Angel Haven'].avg, 10_000_000);
  const noMatch = weightedCorpAverage(rows, 'Ishtar');
  assert.equal(noMatch['Angel Haven'], undefined);
  const allShips = weightedCorpAverage(rows);
  assert.equal(allShips['Angel Haven'].runs, 11);
});

// --- DROP_RATE ------------------------------------------------------------------------------

test('dropRateText reports the escalation percentage and site count when the type is offered', () => {
  const bySite = { 'Angel Haven': { runs: 8, escalations: 2, offered: true } };
  assert.equal(dropRateText(bySite, 'Angel Haven'), 'Escalation 25%, 2 of 8 sites');
});

test('dropRateText says 0% when none of the offered type\'s sites escalated', () => {
  const bySite = { 'Angel Hub': { runs: 3, escalations: 0, offered: true } };
  assert.equal(dropRateText(bySite, 'Angel Hub'), 'Escalation 0%, 0 of 3 sites');
});

test('dropRateText says no escalation is offered when the type never offers one', () => {
  const bySite = { 'Angel Burrow': { runs: 4, escalations: 0, offered: false } };
  assert.equal(dropRateText(bySite, 'Angel Burrow'), 'no escalation offered for this site type');
});

test('dropRateText returns null when the type has no entry at all', () => {
  assert.equal(dropRateText({}, 'Angel Haven'), null);
  assert.equal(dropRateText(undefined, 'Angel Haven'), null);
});

test('dropRateText trusts a recorded escalation over a stale "not offered" entry', () => {
  const bySite = { 'Angel Burrow': { runs: 4, escalations: 2, offered: false } };
  assert.equal(dropRateText(bySite, 'Angel Burrow'), 'Escalation 50%, 2 of 4 sites');
});

// --- 11. 32 types with 32 different styles, grey cross for an unknown type ---------------------------

test('32 types each get a style, all 32 are different, and an unknown type gets the grey cross', () => {
  const anomalies = ['Angel Haven', 'Angel Hub'];
  for (let i = 0; i < 30; i++) anomalies.push(`Type ${i}`);
  assert.equal(anomalies.length, 32);

  const styles = anomalies.map((name) => typeStyle(name, anomalies));
  const keys = styles.map((s) => `${s.shape}:${s.color}`);
  assert.equal(new Set(keys).size, 32, 'all 32 styles are distinct');

  const haven = typeStyle('Angel Haven', anomalies);
  assert.equal(haven.shape, 'circle');
  assert.equal(haven.color, '#257de0');
  const hub = typeStyle('Angel Hub', anomalies);
  assert.equal(hub.shape, 'diamond');
  assert.equal(hub.color, '#ee7fac');

  const unknown = typeStyle('Some Ancient Site Nobody Has Seen Since', anomalies);
  assert.equal(unknown.shape, 'cross');
  assert.equal(unknown.color, '#8aa0b5');
});

// --- 12. provisional and rate-less sites are in no line, average or SITE_COUNT -----------------------

test('filterForStats drops provisional and rate-less sites', () => {
  const sites = [
    siteAt('a', '2026-07-01T12:00:00Z'),
    siteAt('b', '2026-07-02T12:00:00Z', { confirmed: false }), // provisional
    siteAt('c', '2026-07-03T12:00:00Z', { hasRate: false }), // rate-less
    siteAt('d', '2026-07-04T12:00:00Z'),
  ];
  const stats = filterForStats(sites);
  assert.deepEqual(stats.map((s) => s.id), ['a', 'd']);
});

test('siteCount counts only confirmed, rated sites of the given type', () => {
  const sites = [
    siteAt('a', '2026-07-01T12:00:00Z', { type: 'Angel Haven' }),
    siteAt('b', '2026-07-02T12:00:00Z', { type: 'Angel Haven', confirmed: false }),
    siteAt('c', '2026-07-03T12:00:00Z', { type: 'Angel Haven', hasRate: false }),
    siteAt('d', '2026-07-04T12:00:00Z', { type: 'Angel Haven' }),
    siteAt('e', '2026-07-05T12:00:00Z', { type: 'Angel Hub' }),
  ];
  assert.equal(siteCount(sites, 'Angel Haven'), 2);
  assert.equal(siteCount(sites, 'Angel Hub'), 1);
});

// --- 13. remembered types that are absent give the first three; an empty list gives none -------------

test('selectTypes falls back to the first three when none of the remembered types is in the period', () => {
  const available = ['Angel Haven', 'Angel Hub', 'Angel Sanctum', 'Angel Refuge'];
  const selected = selectTypes(['Some Old Type'], available);
  assert.deepEqual(selected, available.slice(0, 3));
});

test('selectTypes gives none when the remembered list is explicitly empty', () => {
  const available = ['Angel Haven', 'Angel Hub', 'Angel Sanctum'];
  const selected = selectTypes([], available);
  assert.deepEqual(selected, []);
});

test('selectTypes gives the first three when nothing was ever remembered', () => {
  const available = ['Angel Haven', 'Angel Hub', 'Angel Sanctum', 'Angel Refuge'];
  const selected = selectTypes(null, available);
  assert.deepEqual(selected, available.slice(0, 3));
});

test('selectTypes keeps the overlap when some remembered types are still in the period', () => {
  const available = ['Angel Haven', 'Angel Hub', 'Angel Sanctum', 'Angel Refuge'];
  const selected = selectTypes(['Angel Sanctum', 'Something Gone'], available);
  assert.deepEqual(selected, ['Angel Sanctum']);
});

// --- 14. unknown show names are ignored ---------------------------------------------------------

test('parseShow keeps only fixed option names and ignores unknown ones', () => {
  assert.deepEqual(parseShow('gap,escalation,bogus,corp'), ['gap', 'escalation', 'corp']);
  assert.deepEqual(parseShow(''), []);
  assert.deepEqual(parseShow('nonsense'), []);
});

test('serializeShow round-trips through parseShow for fixed names only', () => {
  const serialized = serializeShow(['corp', 'gap', 'nonsense']);
  assert.deepEqual(parseShow(serialized).sort(), ['corp', 'gap'].sort());
});

test('FIXED_SHOW_NAMES names every valid show option', () => {
  for (const name of ['trend', 'gap', 'split', 'escalation', 'corp']) {
    assert.ok(FIXED_SHOW_NAMES.includes(name));
  }
});

// --- 15. empty and one-site input ----------------------------------------------------------------

test('empty input is handled across every function', () => {
  assert.deepEqual(findPauses([]), []);
  assert.deepEqual(computeLayout([], []), []);
  assert.deepEqual(filterForStats([]), []);
  assert.equal(siteCount([], 'Angel Haven'), 0);
  assert.deepEqual(layoutEndLabels([]), []);
});

test('one-site input is handled across every function', () => {
  const site = siteAt('only', '2026-08-01T12:00:00Z');
  assert.deepEqual(findPauses([site]), []);

  const layout = computeLayout([site], []);
  assert.equal(layout.length, 1);
  assert.equal(layout[0].step, 0);
  assert.equal(layout[0].pauseDaysLabel, null);

  const trend = computeTrend([{ x: 0, y: 50 }]);
  assert.equal(trend.flat, true);

  assert.equal(monotoneInterpolate([{ x: 0, y: 50 }], 0), 50);

  assert.equal(siteCount([site], 'Angel Haven'), 1);
});

// =========================================================================================================
// BATCH_3 (plan-spec-dashboard-isk-chart-redesign-followup-2.yaml) - RED phase, chart_math.js does not
// yet export weightedAverage, weightedTrend, weightedMeanAndDirection, selectTypesForShip or
// shipChangeTicks. See the "BATCH_3 additions" contract comment near the top of this file.
// =========================================================================================================

// --- 20. weighted average is sum(income)/sum(time), not the mean of the single rates -------------------

test('weightedAverage is sum(y*w)/sum(w), not the unweighted mean', () => {
  // y = site's own rate, w = its time weight (e.g. seconds). Two sites of very different weight: the
  // unweighted mean (60) must NOT be what comes out; the time-weighted figure must.
  const points = [
    { x: 0, y: 10, w: 9000 }, // a long, slow site
    { x: 1, y: 100, w: 1000 }, // a short, fast site
  ];
  const expected = (10 * 9000 + 100 * 1000) / (9000 + 1000); // 19
  assert.ok(Math.abs(weightedAverage(points) - expected) < 1e-6);
  assert.notEqual(weightedAverage(points), (10 + 100) / 2, 'must not equal the unweighted mean of 55');
});

test('weightedAverage of a single point is that point\'s own rate, whatever its weight', () => {
  assert.equal(weightedAverage([{ x: 5, y: 42, w: 1 }]), 42);
  assert.equal(weightedAverage([{ x: 5, y: 42, w: 999999 }]), 42);
});

// --- 21. the weighted trend line always runs through the weighted average, at the weighted mean x -------

test('weightedTrend with a single point degenerates to that point\'s own rate, flat, no slope', () => {
  const trend = weightedTrend([{ x: 5, y: 42, w: 100 }]);
  assert.equal(trend.flat, true);
  assert.equal(trend.slope, 0);
  assert.equal(trend.intercept, 42);
});

test('weightedTrend is flat (slope 0) under 4 points, intercept = weightedAverage', () => {
  const points = [
    { x: 0, y: 10, w: 9000 },
    { x: 1, y: 100, w: 1000 },
  ];
  const trend = weightedTrend(points);
  assert.equal(trend.flat, true);
  assert.equal(trend.slope, 0);
  assert.ok(Math.abs(trend.intercept - weightedAverage(points)) < 1e-6);
});

test('the weighted trend value at the weighted-mean x equals the weighted average (2 points of different weight)', () => {
  const points = [
    { x: 0, y: 10, w: 9000 },
    { x: 1, y: 100, w: 1000 },
  ];
  const sumW = points.reduce((s, p) => s + p.w, 0);
  const xbar = points.reduce((s, p) => s + p.w * p.x, 0) / sumW;
  const trend = weightedTrend(points);
  const valueAtXbar = trend.slope * xbar + trend.intercept;
  assert.ok(Math.abs(valueAtXbar - weightedAverage(points)) < 1e-6);
});

test('the weighted trend value at the weighted-mean x equals the weighted average (4+ points, real slope)', () => {
  const points = [
    { x: 0, y: 10, w: 100 },
    { x: 1, y: 30, w: 50 },
    { x: 2, y: 20, w: 200 },
    { x: 3, y: 50, w: 10 },
  ];
  const trend = weightedTrend(points);
  assert.equal(trend.flat, false, 'with 4 or more points and unequal x the line must not be forced flat');
  const sumW = points.reduce((s, p) => s + p.w, 0);
  const xbar = points.reduce((s, p) => s + p.w * p.x, 0) / sumW;
  const valueAtXbar = trend.slope * xbar + trend.intercept;
  assert.ok(
    Math.abs(valueAtXbar - weightedAverage(points)) < 1e-6,
    `weighted least-squares line must pass through the weighted centroid: got ${valueAtXbar}, expected ${weightedAverage(points)}`
  );
});

// --- 22. weightedMeanAndDirection: same flat-under-4 and direction rule as meanAndDirection, on weighted inputs ---

test('weightedMeanAndDirection is steady under 4 points, whatever the two rates are', () => {
  const points = [
    { x: 0, y: 10, w: 100 },
    { x: 1, y: 90, w: 100 },
  ];
  const { mean, direction } = weightedMeanAndDirection(points);
  assert.ok(Math.abs(mean - weightedAverage(points)) < 1e-6);
  assert.equal(direction, 'steady');
});

test('weightedMeanAndDirection reports rising when the weighted trend climbs by more than 5% of the mean', () => {
  const points = [
    { x: 0, y: 10, w: 100 },
    { x: 1, y: 20, w: 100 },
    { x: 2, y: 30, w: 100 },
    { x: 3, y: 90, w: 100 },
  ];
  const { direction } = weightedMeanAndDirection(points);
  assert.equal(direction, 'rising');
});

// --- 23. the ship filter changes which types rank and their counts (n), but never which sites give a pause ---

test('selectTypesForShip ranks types and counts (n) from only the selected ship\'s sites', () => {
  const sites = [
    siteAt('v1', '2026-01-01T12:00:00Z', { type: 'Angel Haven', ship: 'Vargur' }),
    siteAt('v2', '2026-01-02T12:00:00Z', { type: 'Angel Haven', ship: 'Vargur' }),
    siteAt('v3', '2026-01-03T12:00:00Z', { type: 'Angel Haven', ship: 'Vargur' }),
    siteAt('v4', '2026-01-04T12:00:00Z', { type: 'Angel Hub', ship: 'Vargur' }),
    siteAt('i1', '2026-01-05T12:00:00Z', { type: 'Angel Haven', ship: 'Ishtar' }),
    siteAt('i2', '2026-01-06T12:00:00Z', { type: 'Angel Hub', ship: 'Ishtar' }),
    siteAt('i3', '2026-01-07T12:00:00Z', { type: 'Angel Hub', ship: 'Ishtar' }),
    siteAt('i4', '2026-01-08T12:00:00Z', { type: 'Angel Hub', ship: 'Ishtar' }),
    siteAt('i5', '2026-01-09T12:00:00Z', { type: 'Angel Hub', ship: 'Ishtar' }),
    siteAt('i6', '2026-01-10T12:00:00Z', { type: 'Angel Hub', ship: 'Ishtar' }),
  ];
  // All ships: Angel Hub has 6 sites, Angel Haven has 4 - Hub ranks first.
  const allShips = selectTypesForShip(sites, null, null);
  assert.deepEqual(allShips.ranked, ['Angel Hub', 'Angel Haven']);
  assert.deepEqual(allShips.counts, { 'Angel Hub': 6, 'Angel Haven': 4 });

  // Restricted to Vargur alone: Angel Haven has 3, Angel Hub has 1 - the ranking flips, and n changes.
  const vargurOnly = selectTypesForShip(sites, 'Vargur', null);
  assert.deepEqual(vargurOnly.ranked, ['Angel Haven', 'Angel Hub']);
  assert.deepEqual(vargurOnly.counts, { 'Angel Haven': 3, 'Angel Hub': 1 });
  assert.notDeepEqual(vargurOnly.ranked, allShips.ranked, 'the ship filter must change which type ranks first');
});

test('findPauses always sees the full, unfiltered site list - a ship filter must never hide the sites that create a pause', () => {
  // v1 (Vargur) and i1 (Ishtar) are 9 days apart - a real pause - but they are the ONLY two sites, and
  // each belongs to a different ship, so filtering to either single ship would leave just one site and
  // the pause could never be computed from that filtered set at all.
  const v1 = siteAt('v1', '2026-01-01T12:00:00Z', { ship: 'Vargur' });
  const i1 = siteAt('i1', '2026-01-10T12:00:00Z', { ship: 'Ishtar' });
  const full = [v1, i1];

  const pauses = findPauses(full.map((s) => ({ id: s.id, endedAt: s.endedAt })));
  assert.equal(pauses.length, 1);
  assert.equal(pauses[0].afterId, 'v1');
  assert.equal(pauses[0].days, 9);

  // Proof that a per-ship view really does strip the gap-creating sites down to one each - so pauses
  // must come from the full list above, never from either of these restricted views.
  const vargurView = selectTypesForShip(full, 'Vargur', null);
  const ishtarView = selectTypesForShip(full, 'Ishtar', null);
  assert.deepEqual(vargurView.counts, { 'Angel Haven': 1 });
  assert.deepEqual(ishtarView.counts, { 'Angel Haven': 1 });
});

// --- 24. a ship-change tick only makes sense between two different, non-null ships -----------------------

test('shipChangeTicks marks only the boundary where the ship actually changes', () => {
  const sites = [
    { id: 's1', endedAt: '2026-01-01T12:00:00Z', ship: 'Vargur' },
    { id: 's2', endedAt: '2026-01-02T12:00:00Z', ship: 'Vargur' },
    { id: 's3', endedAt: '2026-01-03T12:00:00Z', ship: 'Ishtar' },
  ];
  const ticks = shipChangeTicks(sites);
  assert.equal(ticks.length, 3);
  assert.equal(ticks[0].shipChangeLabel, null);
  assert.equal(ticks[1].shipChangeLabel, null, 'same ship as its predecessor: no tick');
  assert.equal(ticks[2].shipChangeLabel, 'now Ishtar');
});

test('shipChangeTicks gives no label across a site with no recorded ship', () => {
  const sites = [
    { id: 's1', endedAt: '2026-01-01T12:00:00Z', ship: 'Vargur' },
    { id: 's2', endedAt: '2026-01-02T12:00:00Z', ship: null },
    { id: 's3', endedAt: '2026-01-03T12:00:00Z', ship: 'Ishtar' },
  ];
  const ticks = shipChangeTicks(sites);
  assert.equal(ticks[1].shipChangeLabel, null);
  assert.equal(ticks[2].shipChangeLabel, null, 'the ship before s3 is unknown, not provably different');
});

test('a ship-change tick and a pause on the same boundary are both reported, for the caller to merge into one tick', () => {
  const a = { id: 'a', endedAt: '2026-01-01T12:00:00Z', ship: 'Vargur' };
  const b = { id: 'b', endedAt: '2026-01-20T12:00:00Z', ship: 'Ishtar' }; // 19 days later: real pause AND ship change
  const pauses = findPauses([a, b]);
  const layout = computeLayout([a, b], pauses);
  const ticks = shipChangeTicks([a, b]);

  const layoutForB = layout.find((l) => l.id === 'b');
  const tickForB = ticks.find((t) => t.id === 'b');
  assert.ok(layoutForB.pauseDaysLabel != null, 'the pause fact must still be present for b');
  assert.ok(tickForB.shipChangeLabel != null, 'the ship-change fact must still be present for b');
  assert.equal(tickForB.shipChangeLabel, 'now Ishtar');
});

// --- end-label minimum distance is now 28px, not 14 -------------------------------------------------

test('layoutEndLabels now needs 28px between labels, not 14: two labels 20px apart now collide', () => {
  const labels = [
    { id: 'haven', kind: 'type', siteCount: 20, y: 0 },
    { id: 'hub', kind: 'type', siteCount: 10, y: 20 },
  ];
  const kept = layoutEndLabels(labels);
  // Under the old 14px rule both fit (20 >= 14); under the new 28px rule they collide and the
  // smaller-SITE_COUNT type ("hub") must be dropped.
  assert.equal(kept.length, 1, 'labels 20px apart must now collide under the 28px minimum');
  assert.deepEqual(kept, ['haven']);
});
