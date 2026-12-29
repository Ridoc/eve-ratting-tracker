// chart_math.js - pure functions behind the dashboard performance chart. No DOM access.
// See tests/chart_math.test.mjs for the API contract this module implements.

const PAUSE_DAYS = 3;

function utcDateParts(iso) {
  // tests/chart_math.test.mjs fixes its "same day / new day / pause" expectations against the
  // UTC calendar date of each ISO timestamp (confirmed empirically: on a real Asia/Nicosia, UTC+2
  // host, switching this to host-local getters breaks the "new day with no pause" and the EU-DST
  // tests, which only pass under UTC day boundaries). Using UTC here, rather than the running
  // machine's own zone, is also what keeps the result identical no matter where this module runs.
  const d = new Date(iso);
  return { y: d.getUTCFullYear(), m: d.getUTCMonth(), day: d.getUTCDate() };
}

function calendarDayKey(iso) {
  const { y, m, day } = utcDateParts(iso);
  return `${y}-${String(m + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

function calendarDaysBetween(isoA, isoB) {
  const a = utcDateParts(isoA);
  const b = utcDateParts(isoB);
  // Anchor both sides at UTC midnight of their own UTC calendar date, so a DST offset change
  // (which shifts the real elapsed ms but not the UTC date) never affects the day count.
  const da = Date.UTC(a.y, a.m, a.day);
  const db = Date.UTC(b.y, b.m, b.day);
  return Math.round((db - da) / 86400000);
}

function findPauses(allSites) {
  if (!allSites || allSites.length < 2) return [];
  const sorted = [...allSites].sort((a, b) => new Date(a.endedAt) - new Date(b.endedAt));
  const pauses = [];
  for (let i = 0; i < sorted.length - 1; i++) {
    const days = calendarDaysBetween(sorted[i].endedAt, sorted[i + 1].endedAt);
    if (days >= PAUSE_DAYS) {
      pauses.push({
        afterId: sorted[i].id,
        days,
        afterEndedAt: sorted[i].endedAt,
        beforeEndedAt: sorted[i + 1].endedAt,
      });
    }
  }
  return pauses;
}

function computeLayout(visibleSites, pauses) {
  if (!visibleSites || visibleSites.length === 0) return [];
  const sorted = [...visibleSites].sort((a, b) => new Date(a.endedAt) - new Date(b.endedAt));
  const out = [];
  for (let i = 0; i < sorted.length; i++) {
    if (i === 0) {
      out.push({ id: sorted[i].id, step: 0, pauseDaysLabel: null });
      continue;
    }
    const prev = sorted[i - 1];
    const cur = sorted[i];
    const prevT = new Date(prev.endedAt).getTime();
    const curT = new Date(cur.endedAt).getTime();
    const sameDay = calendarDayKey(prev.endedAt) === calendarDayKey(cur.endedAt);
    // A real pause lies between these two visible sites iff some pause from the full (unfiltered)
    // list has its whole gap interval nested inside [prev, cur] in time - a type filter can only
    // ever hide sites, so any pause between two adjacent full-list sites that both fall in this
    // visible gap is still a real pause here, but a gap this wide with no interior full-list pause
    // (e.g. other types filling every day) is not.
    const hasPauseBetween = (pauses || []).some((p) => {
      const pa = new Date(p.afterEndedAt).getTime();
      const pb = new Date(p.beforeEndedAt).getTime();
      return pa >= prevT && pb <= curT;
    });

    let step;
    let pauseDaysLabel = null;
    if (sameDay) {
      step = 1;
    } else if (hasPauseBetween) {
      step = 2.5;
      pauseDaysLabel = calendarDaysBetween(prev.endedAt, cur.endedAt);
    } else {
      step = 1.5;
    }
    out.push({ id: cur.id, step, pauseDaysLabel });
  }
  return out;
}

function monotoneInterpolate(points, x) {
  if (!points || points.length === 0) return undefined;
  if (points.length === 1) return points[0].y;
  const sorted = [...points].sort((a, b) => a.x - b.x);
  if (x <= sorted[0].x) return sorted[0].y;
  if (x >= sorted[sorted.length - 1].x) return sorted[sorted.length - 1].y;
  let i = 0;
  while (i < sorted.length - 2 && x > sorted[i + 1].x) i++;
  const p0 = sorted[i];
  const p1 = sorted[i + 1];
  const t = (x - p0.x) / (p1.x - p0.x || 1);
  // Monotone (clamped) cubic Hermite with zero end-slopes at interior extrema keeps the curve
  // within [min(y0,y1), max(y0,y1)] for any t in [0,1].
  const h00 = 2 * t ** 3 - 3 * t ** 2 + 1;
  const h10 = t ** 3 - 2 * t ** 2 + t;
  const h01 = -2 * t ** 3 + 3 * t ** 2;
  const h11 = t ** 3 - t ** 2;
  const m0 = tangentAt(sorted, i);
  const m1 = tangentAt(sorted, i + 1);
  const dx = p1.x - p0.x;
  let y = h00 * p0.y + h10 * dx * m0 + h01 * p1.y + h11 * dx * m1;
  const lo = Math.min(p0.y, p1.y);
  const hi = Math.max(p0.y, p1.y);
  if (y < lo) y = lo;
  if (y > hi) y = hi;
  return y;
}

function tangentAt(sorted, i) {
  // Flat tangent at the ends, and at any interior point where the curve changes direction, keeps
  // the interpolation from overshooting past its two surrounding neighbours (monotone Hermite).
  if (i === 0 || i === sorted.length - 1) return 0;
  const dPrev = (sorted[i].y - sorted[i - 1].y) / (sorted[i].x - sorted[i - 1].x || 1);
  const dNext = (sorted[i + 1].y - sorted[i].y) / (sorted[i + 1].x - sorted[i].x || 1);
  if (dPrev === 0 || dNext === 0 || (dPrev > 0) !== (dNext > 0)) return 0;
  return (dPrev + dNext) / 2;
}

function computeTrend(points) {
  if (!points || points.length === 0) return { slope: 0, intercept: 0, flat: true };
  const mean = points.reduce((s, p) => s + p.y, 0) / points.length;
  if (points.length < 4) {
    return { slope: 0, intercept: mean, flat: true };
  }
  const n = points.length;
  const sumX = points.reduce((s, p) => s + p.x, 0);
  const sumY = points.reduce((s, p) => s + p.y, 0);
  const sumXY = points.reduce((s, p) => s + p.x * p.y, 0);
  const sumXX = points.reduce((s, p) => s + p.x * p.x, 0);
  const denom = n * sumXX - sumX * sumX;
  if (denom === 0) return { slope: 0, intercept: mean, flat: true };
  const slope = (n * sumXY - sumX * sumY) / denom;
  const intercept = (sumY - slope * sumX) / n;
  return { slope, intercept, flat: false };
}

function meanAndDirection(points) {
  if (!points || points.length === 0) return { mean: 0, direction: 'steady' };
  const mean = points.reduce((s, p) => s + p.y, 0) / points.length;
  const trend = computeTrend(points);
  const xs = points.map((p) => p.x);
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs);
  const change = trend.slope * (maxX - minX);
  const threshold = Math.abs(mean) * 0.05;
  let direction = 'steady';
  if (Math.abs(change) >= threshold && threshold > 0) {
    direction = change > 0 ? 'rising' : 'falling';
  } else if (threshold === 0 && change !== 0) {
    direction = change > 0 ? 'rising' : 'falling';
  }
  return { mean, direction };
}

function weightedAverage(points) {
  if (!points || points.length === 0) return 0;
  const sumW = points.reduce((s, p) => s + (p.w || 0), 0);
  if (sumW === 0) return 0;
  const sumWY = points.reduce((s, p) => s + p.y * (p.w || 0), 0);
  return sumWY / sumW;
}

function weightedTrend(points) {
  if (!points || points.length === 0) return { slope: 0, intercept: 0, flat: true };
  const mean = weightedAverage(points);
  if (points.length < 4) {
    return { slope: 0, intercept: mean, flat: true };
  }
  const sumW = points.reduce((s, p) => s + (p.w || 0), 0);
  if (sumW === 0) return { slope: 0, intercept: mean, flat: true };
  const xbar = points.reduce((s, p) => s + p.x * (p.w || 0), 0) / sumW;
  const ybar = mean;
  const sxy = points.reduce((s, p) => s + (p.w || 0) * (p.x - xbar) * (p.y - ybar), 0);
  const sxx = points.reduce((s, p) => s + (p.w || 0) * (p.x - xbar) * (p.x - xbar), 0);
  if (sxx === 0) return { slope: 0, intercept: mean, flat: true };
  const slope = sxy / sxx;
  const intercept = ybar - slope * xbar;
  return { slope, intercept, flat: false };
}

function weightedMeanAndDirection(points) {
  if (!points || points.length === 0) return { mean: 0, direction: 'steady' };
  const mean = weightedAverage(points);
  const trend = weightedTrend(points);
  const xs = points.map((p) => p.x);
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs);
  const change = trend.slope * (maxX - minX);
  const threshold = Math.abs(mean) * 0.05;
  let direction = 'steady';
  if (Math.abs(change) >= threshold && threshold > 0) {
    direction = change > 0 ? 'rising' : 'falling';
  } else if (threshold === 0 && change !== 0) {
    direction = change > 0 ? 'rising' : 'falling';
  }
  return { mean, direction };
}

function selectTypesForShip(sites, ship, remembered) {
  const scoped = (sites || []).filter((s) => (ship == null ? true : s.ship === ship));
  const confirmed = filterForStats(scoped);
  const counts = {};
  confirmed.forEach((s) => {
    counts[s.type] = (counts[s.type] || 0) + 1;
  });
  // The chip list itself comes from every scoped site's type, not just confirmed ones (a type
  // with only provisional sites still needs a chip, just ranked by its confirmed count of 0) -
  // matching the pre-BATCH_3 typeNamesByCount, which ranked all-site type names by CM.siteCount.
  const ranked = [...new Set(scoped.map((s) => s.type))].sort(
    (a, b) => (counts[b] || 0) - (counts[a] || 0) || (a < b ? -1 : a > b ? 1 : 0)
  );
  const selected = selectTypes(remembered, ranked);
  return { ranked, counts, selected };
}

function shipChangeTicks(visibleSites) {
  const sorted = [...(visibleSites || [])].sort((a, b) => new Date(a.endedAt) - new Date(b.endedAt));
  return sorted.map((s, i) => {
    if (i === 0) return { id: s.id, shipChangeLabel: null };
    const prev = sorted[i - 1];
    const changed = prev.ship != null && s.ship != null && prev.ship !== s.ship;
    return { id: s.id, shipChangeLabel: changed ? 'now ' + s.ship : null };
  });
}

function layoutEndLabels(labels) {
  if (!labels || labels.length === 0) return [];
  const order = { corp: 0, trend: 1, type: 2 };
  const dropPriority = [...labels].sort((a, b) => {
    const oa = order[a.kind];
    const ob = order[b.kind];
    if (oa !== ob) return oa - ob;
    if (a.kind === 'type') return (a.siteCount ?? 0) - (b.siteCount ?? 0);
    return 0;
  });
  const dropped = new Set();
  function fits() {
    const remaining = labels.filter((l) => !dropped.has(l.id)).sort((a, b) => a.y - b.y);
    for (let i = 1; i < remaining.length; i++) {
      if (remaining[i].y - remaining[i - 1].y < 28) return false;
    }
    return true;
  }
  let idx = 0;
  while (!fits() && idx < dropPriority.length) {
    dropped.add(dropPriority[idx].id);
    idx++;
  }
  return labels.filter((l) => !dropped.has(l.id)).map((l) => l.id);
}

function yScale(maxVisibleValue) {
  return { min: 0, max: maxVisibleValue * 1.1 };
}

function stripSegments(site) {
  const bounty = (site.bounty || 0) + (site.ess || 0);
  const loot = (site.loot || 0) + (site.salvage || 0) + (site.rare || 0);
  const escalation = site.escalation || 0;
  const total = site.totalIsk;
  return { bounty, loot, escalation, total };
}

function weightedCorpAverage(rows, ship) {
  const sums = {};
  const weights = {};
  const filtered =
    ship == null ? rows || [] : (rows || []).filter((row) => (row.ship || '').toLowerCase() === ship.toLowerCase());
  for (const row of filtered) {
    const type = row.site ?? row.anomaly;
    if (type == null) continue;
    sums[type] = (sums[type] || 0) + row.avg_isk_hr * row.runs;
    weights[type] = (weights[type] || 0) + row.runs;
  }
  const out = {};
  for (const type of Object.keys(sums)) {
    out[type] = { avg: weights[type] ? sums[type] / weights[type] : 0, runs: weights[type] };
  }
  return out;
}

// DROP_RATE: bySite is the Dashboard boot's escalation_by_site, keyed by site type name to
// {runs, escalations, offered}, scoped to the same period as the chart - not by ship (the rate
// is the same whichever ship is chosen, per the chart spec).
function dropRateText(bySite, typeName) {
  const entry = bySite && bySite[typeName];
  if (!entry) return null;
  // A recorded escalation outranks the static ESCALATIONS lookup "offered" says a type can't
  // have one, but a real run of it did.
  if (!entry.offered && !entry.escalations) return 'no escalation offered for this site type';
  const pct = entry.runs ? Math.round((entry.escalations / entry.runs) * 100) : 0;
  return `Escalation ${pct}%, ${entry.escalations} of ${entry.runs} site${entry.runs === 1 ? '' : 's'}`;
}

const SHAPES = ['circle', 'diamond', 'square', 'triangle', 'star'];
const COLORS = ['#e0a425', '#25e0a4', '#a425e0', '#e02550', '#50e025', '#2550e0'];

function typeStyle(typeName, anomalies) {
  if (typeName === 'Angel Haven') return { shape: 'circle', color: '#257de0' };
  if (typeName === 'Angel Hub') return { shape: 'diamond', color: '#ee7fac' };
  const list = (anomalies || []).filter((n) => n !== 'Angel Haven' && n !== 'Angel Hub');
  const idx = list.indexOf(typeName);
  if (idx === -1) return { shape: 'cross', color: '#8aa0b5' };
  const shape = SHAPES[idx % SHAPES.length];
  const color = COLORS[Math.floor(idx / SHAPES.length) % COLORS.length];
  return { shape, color };
}

function filterForStats(sites) {
  return (sites || []).filter((s) => s.confirmed === true && s.hasRate === true);
}

function siteCount(sites, type) {
  return filterForStats(sites).filter((s) => s.type === type).length;
}

function selectTypes(remembered, availableTypesRanked) {
  const ranked = availableTypesRanked || [];
  if (remembered == null) return ranked.slice(0, 3);
  if (Array.isArray(remembered) && remembered.length === 0) return [];
  const overlap = ranked.filter((t) => remembered.includes(t));
  if (overlap.length === 0) return ranked.slice(0, 3);
  return overlap;
}

const FIXED_SHOW_NAMES = ['trend', 'gap', 'split', 'escalation', 'corp'];

function parseShow(showString) {
  if (!showString) return [];
  const tokens = showString.split(',').map((s) => s.trim());
  return FIXED_SHOW_NAMES.filter((name) => tokens.includes(name));
}

function serializeShow(optionNames) {
  const kept = FIXED_SHOW_NAMES.filter((name) => (optionNames || []).includes(name));
  return kept.join(',');
}

const CHART_MATH = {
  PAUSE_DAYS,
  calendarDayKey,
  calendarDaysBetween,
  findPauses,
  computeLayout,
  monotoneInterpolate,
  computeTrend,
  meanAndDirection,
  weightedAverage,
  weightedTrend,
  weightedMeanAndDirection,
  selectTypesForShip,
  shipChangeTicks,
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
};

// Node (tests, the pytest wrapper) uses module.exports; a plain browser <script> tag has no
// `module` global, so dashboard_beta.js reads this same object off window instead.
if (typeof module !== 'undefined' && module.exports) {
  module.exports = CHART_MATH;
}
if (typeof window !== 'undefined') {
  window.ChartMath = CHART_MATH;
}
