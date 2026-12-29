// dashboard_beta.js - SVG renderer for the "Ratting ISK/h per site" chart. One dot per site
// (never merged into a day), a smooth line through confirmed dots, straight dotted type-average
// lines, and type/show chips. All math lives in chart_math.js; this file is DOM/wiring only.
(function () {
  const CM = window.ChartMath;
  const BOOT = window.__BOOTSTRAP__ || {};
  const perf = BOOT.perf || {};
  const anomaliesList = BOOT.anomalies || [];
  const accountId = BOOT.account && BOOT.account.id != null ? BOOT.account.id : '';

  const host = document.getElementById('sessionChart');
  const tip = document.getElementById('sessionTooltip');
  const shipChipsBox = document.getElementById('siteShipChips');
  const typeChipsBox = document.getElementById('siteTypeChips');
  const showChipsBox = document.getElementById('siteShowChips');
  const textBox = document.getElementById('sessionChartText');
  const summaryBody = document.getElementById('sessionChartSummaryBody');
  const listHost = document.getElementById('siteList');
  const stripHost = document.getElementById('totalIskStrip');
  const stripValueEl = document.getElementById('totalIskValue');
  const stripLegendEl = document.getElementById('totalIskSplitLegend');
  const stripNoteEl = document.getElementById('totalIskNote');
  const corpNoteEl = document.getElementById('corpCompareNote');
  const corpFeatureEnabled = !!BOOT.corp_feature_enabled;
  const ownShipSites = BOOT.own_ship_sites || [];
  const escalationBySite = BOOT.escalation_by_site || {};

  if (!host) return;
  if (!CM) { host.textContent = 'Chart library failed to load.'; return; }

  const isk = (v) => (Number(v || 0) / 1e6).toFixed(1) + 'M';

  const sites = (perf.points || []).map((p) => ({
    id: p.run_id,
    type: p.anomaly,
    variant: p.variant,
    ship: p.ship || null,
    endedAt: p.ended_at,
    seconds: p.seconds,
    rate: p.income_isk_hr,
    bounty: p.bounty,
    ess: p.ess,
    loot: p.loot,
    salvage: p.salvage,
    rare: p.rare,
    escalation: p.escalation,
    totalIsk: p.total,
    totalRate: p.total_isk_hr,
    hasRate: p.income_isk_hr != null,
    confirmed: !p.provisional,
    pending: !!p.pending,
    apportioned: p.apportioned || {},
  }));

  const pauses = CM.findPauses(sites.map((s) => ({ id: s.id, endedAt: s.endedAt })));

  const CONF = window.eveConfidence || ((n) => ({ word: n >= 10 ? 'high confidence' : 'too few', grey: n < 10 }));

  const shipsByRecency = [...new Set(sites.filter((s) => s.ship).map((s) => s.ship))].sort((a, b) => {
    const newest = (ship) => Math.max(...sites.filter((s) => s.ship === ship).map((s) => new Date(s.endedAt).getTime()));
    return newest(b) - newest(a);
  });
  const sitesWithoutShip = sites.filter((s) => !s.ship).length;
  const shipParam = new URLSearchParams(location.search).get('ship');
  let currentShip = shipParam && shipsByRecency.includes(shipParam) ? shipParam : shipsByRecency[0] || null;

  function shipFilteredSites() {
    return currentShip == null ? sites : sites.filter((s) => s.ship === currentShip);
  }

  const shipTypeKey = 'dash_ship_site_types_' + accountId;
  function shipStoreKey(ship) {
    return ship == null ? '' : ship.toLowerCase();
  }
  function loadRememberedByShip() {
    try {
      const v = JSON.parse(localStorage.getItem(shipTypeKey));
      return v && typeof v === 'object' && !Array.isArray(v) ? v : {};
    } catch {
      return {};
    }
  }
  let rememberedByShip = loadRememberedByShip();
  function saveRememberedForShip(ship, types) {
    rememberedByShip[shipStoreKey(ship)] = types;
    try {
      localStorage.setItem(shipTypeKey, JSON.stringify(rememberedByShip));
    } catch {}
  }

  let typeNamesByCount = [];
  let selectedTypes = [];
  function recomputeTypesForShip() {
    const { ranked, selected } = CM.selectTypesForShip(sites, currentShip, rememberedByShip[shipStoreKey(currentShip)]);
    typeNamesByCount = ranked;
    selectedTypes = selected;
  }
  recomputeTypesForShip();

  function syncShipInUrl() {
    const url = new URL(location.href);
    if (currentShip) url.searchParams.set('ship', currentShip);
    else url.searchParams.delete('ship');
    history.replaceState(null, '', url);
    ['periodLink7', 'periodLink30'].forEach((id) => {
      const a = document.getElementById(id);
      if (!a) return;
      const u = new URL(a.getAttribute('href'), location.href);
      if (currentShip) u.searchParams.set('ship', currentShip);
      else u.searchParams.delete('ship');
      a.setAttribute('href', u.pathname + u.search);
    });
  }
  syncShipInUrl();

  function syncDataTableLink() {
    // keeps the "Data table" link's ship/site in step with the chips: DESIGN.DATA_TABLE
    // wants the table scoped to what the chart is currently showing, not the page-load state.
    const a = document.getElementById('dataTableLink');
    if (!a) return;
    const u = new URL(a.getAttribute('href'), location.href);
    if (currentShip) u.searchParams.set('ship', currentShip);
    else u.searchParams.delete('ship');
    if (selectedTypes.length === 1) u.searchParams.set('site', selectedTypes[0]);
    else u.searchParams.delete('site');
    a.setAttribute('href', u.pathname + u.search + u.hash);
  }

  let showOpts = CM.parseShow(new URLSearchParams(location.search).get('show'));
  function syncShowInUrl() {
    const s = CM.serializeShow(showOpts);
    const url = new URL(location.href);
    if (s) url.searchParams.set('show', s);
    else url.searchParams.delete('show');
    history.replaceState(null, '', url);
    ['periodLink7', 'periodLink30'].forEach((id) => {
      const a = document.getElementById(id);
      if (!a) return;
      const u = new URL(a.getAttribute('href'), location.href);
      if (s) u.searchParams.set('show', s);
      else u.searchParams.delete('show');
      a.setAttribute('href', u.pathname + u.search);
    });
  }

  function escalationOn() {
    return showOpts.includes('escalation');
  }
  function basisRate(s) {
    return escalationOn() ? s.totalRate : s.rate;
  }

  function corpOn() {
    return showOpts.includes('corp');
  }
  // 'idle' (never asked), 'loading', 'ok'/'no_player_corp' (cached until the page is left),
  // or 'unverified'/'error' (cleared so the next click asks again, per DESIGN.CORP.source/answers).
  let corpState = { status: 'idle', data: null };
  let corpFetchStarted = false;
  function corpNeedsFetch() {
    return corpFeatureEnabled && corpOn() && !corpFetchStarted;
  }
  function fetchCorpIfNeeded() {
    if (!corpNeedsFetch()) return;
    corpFetchStarted = true;
    corpState = { status: 'loading', data: null };
    fetch('/api/corp?days=' + (perf.days || 30))
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error('http'))))
      .then((d) => {
        corpState = { status: d.status, data: d };
        if (d.status === 'unverified' || d.status === 'error') {
          corpFetchStarted = false;
          showOpts = showOpts.filter((x) => x !== 'corp');
          syncShowInUrl();
        }
      })
      .catch(() => {
        corpState = { status: 'error', data: null };
        corpFetchStarted = false;
        showOpts = showOpts.filter((x) => x !== 'corp');
        syncShowInUrl();
      })
      .then(render);
  }
  // CORP_PER_SHIP: matched by ship name (case-insensitive) on both sides; under All ships this
  // is the same all-ships average the chart spec always showed.
  function corpRows() {
    return (corpState.data && corpState.data.ship_sites) || [];
  }
  function corpEntryForType(type) {
    const entries = CM.weightedCorpAverage(corpRows(), currentShip);
    return entries[type] || null;
  }

  let currentDots = [];
  let focusIdx = -1;
  let dotsByRunId = {};
  let barsByRunId = {};
  let activeRunId = null;

  function visibleSites() {
    return [...shipFilteredSites()].sort((a, b) => new Date(a.endedAt) - new Date(b.endedAt)).filter((s) => selectedTypes.includes(s.type));
  }

  function buildLayout() {
    const vis = visibleSites();
    const layout = CM.computeLayout(vis.map((s) => ({ id: s.id, endedAt: s.endedAt })), pauses);
    let pos = 0;
    const posById = {};
    vis.forEach((s, i) => {
      if (i > 0) pos += layout[i].step;
      posById[s.id] = pos;
    });
    return { vis, layout, posById, maxPos: Math.max(1, pos) };
  }

  function provisionalCount(type) {
    return shipFilteredSites().filter((s) => !s.confirmed && s.type === type).length;
  }

  function computeTypeStats(posById) {
    const confirmed = shipFilteredSites().filter((s) => s.confirmed && s.hasRate);
    const stats = {};
    selectedTypes.forEach((type) => {
      const typeConfirmed = confirmed.filter((s) => s.type === type && posById[s.id] != null);
      const pts = typeConfirmed.map((s) => ({ x: posById[s.id], y: basisRate(s), w: s.seconds }));
      const trend = CM.weightedTrend(pts);
      const { mean, direction } = CM.weightedMeanAndDirection(pts);
      stats[type] = { count: typeConfirmed.length, mean, direction, trend, provisional: provisionalCount(type) };
    });
    return stats;
  }

  function computeAllTypesStat() {
    const base = shipFilteredSites();
    const sortedAll = [...base].sort((a, b) => new Date(a.endedAt) - new Date(b.endedAt));
    const layoutAll = CM.computeLayout(sortedAll.map((s) => ({ id: s.id, endedAt: s.endedAt })), pauses);
    let pos = 0;
    const posByIdAll = {};
    sortedAll.forEach((s, i) => {
      if (i > 0) pos += layoutAll[i].step;
      posByIdAll[s.id] = pos;
    });
    const confirmedAll = sortedAll.filter((s) => s.confirmed && s.hasRate);
    const pts = confirmedAll.map((s) => ({ x: posByIdAll[s.id], y: basisRate(s), w: s.seconds }));
    const { mean, direction } = CM.weightedMeanAndDirection(pts);
    const provisional = base.filter((s) => !s.confirmed).length;
    const noTime = base.length > 0 && confirmedAll.length === 0 && provisional === 0;
    return { count: confirmedAll.length, mean, direction, provisional, noTime };
  }

  const SUBTITLE = {
    off: 'Bounty + ESS + loot + salvage of each site. Rare drops count as loot. Escalations are not counted.',
    on: 'Bounty + ESS + loot + salvage of each site. Rare drops count as loot. Sold and Ran Myself escalations are counted.',
  };
  function renderSubtitle() {
    const el = document.getElementById('sessionChartSubtitle');
    if (el) el.textContent = SUBTITLE[escalationOn() ? 'on' : 'off'];
  }

  function render() {
    if (shipChipsBox) renderShipChips();
    if (typeChipsBox) renderTypeChips();
    if (showChipsBox) renderShowChips();
    renderSubtitle();
    fetchCorpIfNeeded();
    const { vis, layout, posById, maxPos } = buildLayout();
    const typeStats = computeTypeStats(posById);
    renderSvg(vis, layout, posById, maxPos, typeStats);
    renderText(vis, typeStats);
    renderStrip(vis, posById, maxPos);
    renderSiteList(vis);
    renderCorpRow();
    syncDataTableLink();
  }

  // PHONE.list: below 700px #siteList stands in for #sessionChart and the strip bars. Always
  // rendered regardless of viewport - CSS alone decides which form is visible, same as the
  // existing #sessionChart/#totalIskPanel pair, so there is no separate narrow-width code path.
  function renderSiteList(vis) {
    if (!listHost) return;
    listHost.textContent = '';
    if (!vis.length) {
      const empty = document.createElement('p');
      empty.className = 'chart-empty';
      empty.textContent = emptyChartMessage();
      listHost.append(empty);
      return;
    }
    const newest = [...vis].sort((a, b) => new Date(b.endedAt) - new Date(a.endedAt)).slice(0, 10);
    const maxVal = Math.max(1, ...vis.filter((s) => s.hasRate).map((s) => basisRate(s)));
    newest.forEach((s) => {
      const row = document.createElement('div');
      row.className = 'site-list-row' + (s.confirmed ? '' : ' provisional');
      const style = CM.typeStyle(s.type, anomaliesList);
      const marker = document.createElement('i');
      marker.className = 'chip-swatch shape-' + style.shape;
      marker.style.background = style.color;
      const dateStr = new Date(s.endedAt).toLocaleString(undefined, { month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' });
      const nameText = s.type + (currentShip == null && s.ship ? ' \u00b7 ' + s.ship : '');
      const head = document.createElement('div');
      head.className = 'site-list-head';
      head.append(document.createTextNode(dateStr + ' \u00b7 '), marker, document.createTextNode(' ' + nameText));
      row.append(head);
      const track = document.createElement('div');
      track.className = 'site-list-bar-track';
      const bar = document.createElement('i');
      bar.className = 'site-list-bar' + (s.confirmed ? '' : ' site-list-bar-dashed');
      if (s.hasRate) {
        bar.style.width = Math.min(100, (basisRate(s) / maxVal) * 100) + '%';
        if (s.confirmed) {
          bar.style.background = style.color;
        } else {
          bar.style.borderColor = style.color;
        }
      } else {
        bar.style.width = '0%';
      }
      track.append(bar);
      row.append(track);
      const values = document.createElement('div');
      values.className = 'site-list-values';
      const rateText = (s.hasRate ? isk(basisRate(s)) + '/h' : '\u2014') + (s.confirmed ? '' : ' (waiting for ESI)');
      const escText = s.escalation ? `Total ${isk(s.totalIsk)}, incl. ${isk(s.escalation)} escalation` : `Total ${isk(s.totalIsk)}`;
      values.textContent = `${rateText} \u00b7 ${escText}`;
      row.append(values);
      listHost.append(row);
    });
  }

  function renderTypeChips() {
    typeChipsBox.textContent = '';
    if (!typeNamesByCount.length) {
      const m = document.createElement('span');
      m.className = 'chip-empty';
      m.textContent = 'No sites in this period yet.';
      typeChipsBox.append(m);
      return;
    }
    typeNamesByCount.forEach((n) => {
      const on = selectedTypes.includes(n);
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'site-type-chip';
      b.dataset.type = n;
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      const style = CM.typeStyle(n, anomaliesList);
      const sw = document.createElement('i');
      sw.className = 'chip-swatch shape-' + style.shape;
      sw.style.background = style.color;
      const prov = provisionalCount(n);
      const label = n + ' (' + CM.siteCount(shipFilteredSites(), n) + ')' + (prov ? ' +' + prov + ' waiting for ESI' : '');
      b.append(sw, document.createTextNode(label));
      b.addEventListener('click', () => {
        selectedTypes = selectedTypes.includes(n) ? selectedTypes.filter((x) => x !== n) : [...selectedTypes, n];
        saveRememberedForShip(currentShip, selectedTypes);
        hideTip();
        render();
      });
      typeChipsBox.append(b);
    });
  }

  function selectShip(ship) {
    if (ship === currentShip) return;
    currentShip = ship;
    recomputeTypesForShip();
    syncShipInUrl();
    hideTip();
    render();
  }

  function renderShipChips() {
    shipChipsBox.textContent = '';
    if (!shipsByRecency.length) {
      if (sitesWithoutShip) {
        const note = document.createElement('span');
        note.className = 'chip-empty';
        note.textContent = `${sitesWithoutShip} site${sitesWithoutShip === 1 ? '' : 's'} without a recorded ship`;
        shipChipsBox.append(note);
      }
      return;
    }
    if (shipsByRecency.length === 1 && !sitesWithoutShip) {
      const span = document.createElement('span');
      span.className = 'chip-empty';
      span.textContent = shipsByRecency[0];
      shipChipsBox.append(span);
      return;
    }
    const confirmedAll = CM.filterForStats(sites);
    const allBtn = document.createElement('button');
    allBtn.type = 'button';
    allBtn.className = 'site-ship-chip';
    allBtn.setAttribute('aria-pressed', currentShip == null ? 'true' : 'false');
    allBtn.textContent = 'All ships (' + confirmedAll.length + ')';
    allBtn.addEventListener('click', () => selectShip(null));
    shipChipsBox.append(allBtn);
    shipsByRecency.forEach((ship) => {
      const n = confirmedAll.filter((s) => s.ship === ship).length;
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'site-ship-chip';
      b.setAttribute('aria-pressed', currentShip === ship ? 'true' : 'false');
      b.textContent = ship + ' (' + n + ')';
      b.addEventListener('click', () => selectShip(ship));
      shipChipsBox.append(b);
    });
    if (sitesWithoutShip) {
      const note = document.createElement('span');
      note.className = 'chip-empty';
      note.textContent = `${sitesWithoutShip} site${sitesWithoutShip === 1 ? '' : 's'} without a recorded ship`;
      shipChipsBox.append(note);
    }
  }

  const SHOW_LABELS = { trend: 'All-sites trend', gap: 'Gap to average', split: 'Split total ISK' };
  const ESCALATION_LABELS = { off: 'Escalation: not counted', on: 'Escalation: counted in ISK/h' };
  function corpChipLabel(on) {
    if (corpState.status === 'loading') return 'Corp average: loading\u2026';
    return on ? 'Corp average: on' : 'Corp average: off';
  }
  function renderShowChips() {
    showChipsBox.textContent = '';
    const names = ['trend', 'gap', 'split', 'escalation'];
    if (corpFeatureEnabled) names.push('corp');
    names.forEach((name) => {
      const on = showOpts.includes(name);
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'site-show-chip';
      b.dataset.show = name;
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (name === 'trend' && selectedTypes.length < 2) b.disabled = true;
      b.textContent = name === 'escalation' ? ESCALATION_LABELS[on ? 'on' : 'off'] : name === 'corp' ? corpChipLabel(on) : SHOW_LABELS[name];
      b.addEventListener('click', () => {
        showOpts = showOpts.includes(name) ? showOpts.filter((x) => x !== name) : [...showOpts, name];
        syncShowInUrl();
        hideTip();
        render();
      });
      showChipsBox.append(b);
    });
  }

  function emptyChartMessage() {
    if (!typeNamesByCount.length) return 'Complete a ratting session to see this chart.';
    if (!selectedTypes.length) return 'Select a site type above.';
    return 'No sites of the selected type in this period.';
  }

  function chartWidthMetrics(el) {
    const W = Math.max(320, el.clientWidth || 640);
    const narrow = (el.clientWidth || W) < 480;
    return { W, narrow, l: 46, r: narrow ? 12 : 150 };
  }

  const NS = 'http://www.w3.org/2000/svg';
  function averageTooltipText(count, confWord, flat, direction) {
    const base = `Average of ${count} site${count === 1 ? '' : 's'}, ${confWord}`;
    return flat ? `${base}.` : `${base}, ${direction}. The slope of the line shows the direction.`;
  }

  function svgEl(tag, attrs) {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    return e;
  }

  function starPoints(cx, cy, r) {
    const pts = [];
    for (let i = 0; i < 10; i++) {
      const ang = (Math.PI / 2) * 3 + (i * Math.PI) / 5;
      const rad = i % 2 === 0 ? r : r * 0.45;
      pts.push(cx + rad * Math.cos(ang) + ',' + (cy + rad * Math.sin(ang)));
    }
    return pts.join(' ');
  }

  function makeShape(shape, x, y, r) {
    switch (shape) {
      case 'diamond':
        return svgEl('rect', { x: x - r, y: y - r, width: r * 2, height: r * 2, transform: `rotate(45 ${x} ${y})` });
      case 'square':
        return svgEl('rect', { x: x - r, y: y - r, width: r * 2, height: r * 2 });
      case 'triangle':
        return svgEl('polygon', { points: `${x},${y - r} ${x + r},${y + r} ${x - r},${y + r}` });
      case 'star':
        return svgEl('polygon', { points: starPoints(x, y, r) });
      case 'cross':
        return svgEl('path', { d: `M${x - r},${y - r} L${x + r},${y + r} M${x + r},${y - r} L${x - r},${y + r}`, 'stroke-width': '2', fill: 'none' });
      default:
        return svgEl('circle', { cx: x, cy: y, r });
    }
  }

  function samplePath(pts, step) {
    if (pts.length < 2) return '';
    const x0 = pts[0].x;
    const x1 = pts[pts.length - 1].x;
    let d = `M ${pts[0].x} ${pts[0].y}`;
    for (let x = x0 + step; x < x1; x += step) {
      d += ` L ${x} ${CM.monotoneInterpolate(pts, x)}`;
    }
    d += ` L ${x1} ${pts[pts.length - 1].y}`;
    return d;
  }

  function renderSvg(vis, layout, posById, maxPos, typeStats) {
    host.textContent = '';
    currentDots = [];
    focusIdx = -1;
    dotsByRunId = {};
    if (!vis.length) {
      const empty = document.createElement('p');
      empty.className = 'chart-empty';
      empty.textContent = emptyChartMessage();
      host.append(empty);
      return;
    }
    const { W, narrow, l, r } = chartWidthMetrics(host);
    const Hp = { l, r, t: 18, b: 34 };
    const H = 280;
    const innerW = Math.max(1, W - Hp.l - Hp.r);
    const innerH = H - Hp.t - Hp.b;
    const confirmed = vis.filter((s) => s.confirmed && s.hasRate);
    const corpVals =
      corpOn() && corpState.status === 'ok'
        ? selectedTypes
            .map((t) => corpEntryForType(t))
            .filter((v) => v != null)
            .map((v) => v.avg)
        : [];
    const maxVal = Math.max(1, ...confirmed.map((s) => basisRate(s)), ...corpVals, 1);
    const scale = CM.yScale(maxVal);
    const xOf = (s) => Hp.l + (posById[s.id] / maxPos) * innerW;
    const xOfPos = (pos) => Hp.l + (pos / maxPos) * innerW;
    const yOf = (v) => Hp.t + innerH - (v / (scale.max || 1)) * innerH;
    const radius = Math.max(3, Math.min(6, innerW / Math.max(1, vis.length) / 3));

    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', height: H, tabindex: '0', role: 'group', 'aria-label': 'Site dots' });

    for (let i = 0; i <= 3; i++) {
      const v = (scale.max * i) / 3;
      const y = yOf(v);
      svg.append(svgEl('line', { x1: Hp.l, x2: W - Hp.r, y1: y, y2: y, class: 'chart-grid' }));
      const t = svgEl('text', { x: 4, y: y + 4, class: 'chart-axis-label' });
      t.textContent = isk(v);
      svg.append(t);
    }
    const axisTitle = svgEl('text', { x: 4, y: Hp.t - 6, class: 'chart-axis-title' });
    axisTitle.textContent = escalationOn() ? 'Ratting ISK/h + escalation' : 'Ratting ISK/h';
    svg.append(axisTitle);

    const shipTickById = {};
    if (currentShip == null) {
      CM.shipChangeTicks(vis.map((s) => ({ id: s.id, endedAt: s.endedAt, ship: s.ship }))).forEach((t) => {
        if (t.shipChangeLabel) shipTickById[t.id] = t.shipChangeLabel;
      });
    }
    layout.forEach((l, i) => {
      const shipLabel = shipTickById[vis[i].id];
      if (l.pauseDaysLabel == null && !shipLabel) return;
      const x = xOf(vis[i]);
      svg.append(svgEl('line', { x1: x - radius - 6, x2: x - radius - 6, y1: Hp.t, y2: H - Hp.b, class: 'chart-pause-tick' }));
      const lbl = svgEl('text', { x: x - radius - 6, y: Hp.t - 4, class: 'chart-pause-label', 'text-anchor': 'middle' });
      const parts = [];
      if (l.pauseDaysLabel != null) parts.push(l.pauseDaysLabel + 'd later');
      if (shipLabel) parts.push(shipLabel);
      lbl.textContent = parts.join(' \u00b7 ');
      svg.append(lbl);
    });

    if (confirmed.length > 1) {
      const linePts = confirmed.map((s) => ({ x: xOf(s), y: yOf(basisRate(s)) }));
      let seg = [linePts[0]];
      const segments = [];
      for (let i = 1; i < linePts.length; i++) {
        const a = linePts[i - 1];
        const b = linePts[i];
        const paused = layout.some((l, li) => l.pauseDaysLabel != null && xOf(vis[li]) > a.x && xOf(vis[li]) <= b.x);
        seg.push(b);
        if (paused) {
          segments.push({ pts: seg, faint: true });
          seg = [b];
        }
      }
      if (seg.length > 1) segments.push({ pts: seg, faint: false });
      segments.forEach((s2) => {
        svg.append(svgEl('path', { d: samplePath(s2.pts, 4), fill: 'none', class: s2.faint ? 'chart-line chart-line-pause' : 'chart-line' }));
      });
    } else if (confirmed.length === 1) {
      // nothing to draw a line through - the single dot speaks for itself.
    }

    const endLabels = [];
    selectedTypes.forEach((type) => {
      const st = typeStats[type];
      if (!st || !st.count) return;
      const style = CM.typeStyle(type, anomaliesList);
      const x1 = Hp.l;
      const x2 = W - Hp.r;
      const y1 = yOf(st.trend.flat ? st.mean : st.trend.slope * 0 + st.trend.intercept);
      const y2 = yOf(st.trend.flat ? st.mean : st.trend.slope * maxPos + st.trend.intercept);
      const avgLine = svgEl('line', { x1, x2, y1, y2, class: 'chart-type-avg', stroke: style.color });
      const typeConf = CONF(st.count);
      const typeTip = averageTooltipText(st.count, typeConf.word, st.trend.flat, st.direction);
      const avgLineTitle = svgEl('title', {});
      avgLineTitle.textContent = typeTip;
      avgLine.append(avgLineTitle);
      svg.append(avgLine);
      endLabels.push({
        id: 'type:' + type,
        kind: 'type',
        y: y2,
        siteCount: st.count,
        text: `${type} avg ${isk(st.mean)}/h, ${st.direction}`,
        smallText: `${st.count} site${st.count === 1 ? '' : 's'}, ${typeConf.word}`,
        color: style.color,
        tooltip: typeTip,
      });

      if (corpOn() && corpState.status === 'ok') {
        const corpEntry = corpEntryForType(type);
        if (corpEntry != null) {
          const cy = yOf(corpEntry.avg);
          svg.append(svgEl('line', { x1, x2, y1: cy, y2: cy, class: 'chart-type-corp' }));
          endLabels.push({
            id: 'corp:' + type,
            kind: 'corp',
            y: cy,
            text: `Corp ${type} ~${isk(corpEntry.avg)} (${corpEntry.runs} run${corpEntry.runs === 1 ? '' : 's'}, ${CONF(corpEntry.runs).word}), bounty only`,
            color: '#008a17',
          });
        }
      }

      if (showOpts.includes('gap')) {
        confirmed
          .filter((s) => s.type === type)
          .forEach((s) => {
            const x = xOf(s);
            const yDot = yOf(basisRate(s));
            const yLine = yOf(st.trend.flat ? st.mean : st.trend.slope * posById[s.id] + st.trend.intercept);
            svg.append(svgEl('line', { x1: x, x2: x, y1: yDot, y2: yLine, class: 'chart-gap-stem', stroke: style.color }));
          });
      }
    });

    if (showOpts.includes('trend') && selectedTypes.length >= 2 && confirmed.length) {
      const pts = confirmed.map((s) => ({ x: posById[s.id], y: basisRate(s), w: s.seconds }));
      const trend = CM.weightedTrend(pts);
      const { mean, direction } = CM.weightedMeanAndDirection(pts);
      const x1 = Hp.l;
      const x2 = W - Hp.r;
      const y1 = yOf(trend.flat ? mean : trend.slope * 0 + trend.intercept);
      const y2 = yOf(trend.flat ? mean : trend.slope * maxPos + trend.intercept);
      const trendLine = svgEl('line', { x1, x2, y1, y2, class: 'chart-all-trend' });
      const trendConf = CONF(confirmed.length);
      const trendTip = averageTooltipText(confirmed.length, trendConf.word, trend.flat, direction);
      const trendLineTitle = svgEl('title', {});
      trendLineTitle.textContent = trendTip;
      trendLine.append(trendLineTitle);
      svg.append(trendLine);
      endLabels.push({
        id: 'trend',
        kind: 'trend',
        y: y2,
        text: `All sites avg ${isk(mean)}/h, ${direction}`,
        smallText: `${confirmed.length} sites, ${trendConf.word}`,
        color: '#c3d4e0',
        tooltip: trendTip,
      });
    }

    const keptLabelIds = narrow ? new Set() : new Set(CM.layoutEndLabels(endLabels));
    endLabels
      .filter((l) => keptLabelIds.has(l.id))
      .forEach((l) => {
        const t = svgEl('text', { x: W - Hp.r + 8, y: l.y + 4, class: 'chart-end-label', fill: l.color });
        t.textContent = l.text;
        if (l.tooltip) {
          const tt = svgEl('title', {});
          tt.textContent = l.tooltip;
          t.append(tt);
        }
        svg.append(t);
        if (l.smallText) {
          const t2 = svgEl('text', { x: W - Hp.r + 8, y: l.y + 16, class: 'chart-end-label chart-end-label-small', fill: l.color });
          t2.textContent = l.smallText;
          if (l.tooltip) {
            const tt2 = svgEl('title', {});
            tt2.textContent = l.tooltip;
            t2.append(tt2);
          }
          svg.append(t2);
        }
      });

    vis.forEach((s) => {
      if (!s.hasRate) return;
      const x = xOf(s);
      const y = yOf(basisRate(s));
      const style = CM.typeStyle(s.type, anomaliesList);
      const dotDateStr = new Date(s.endedAt).toLocaleString(undefined, { month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' });
      const g = svgEl('g', {
        class: 'site-dot',
        tabindex: '-1',
        role: 'button',
        'data-run-id': s.id,
        'data-anomaly': s.type,
        'data-provisional': (!s.confirmed).toString(),
        'data-x': x.toFixed(1),
        'aria-label': `${s.type}, ${dotDateStr}, ${isk(basisRate(s))} ISK/h`,
      });
      const shape = makeShape(style.shape, x, y, s.confirmed ? radius : radius * 0.8);
      shape.setAttribute('stroke', style.color);
      if (style.shape === 'cross') {
        // an open, unfilled path - fill never makes it visible, only stroke does
        shape.setAttribute('fill', 'none');
        shape.setAttribute('stroke-width', '2');
      } else {
        shape.setAttribute('fill', s.confirmed ? style.color : 'none');
        shape.setAttribute('stroke-width', s.confirmed ? '0' : '2');
      }
      if (escalationOn() && s.escalation) {
        const yNoEsc = yOf(s.rate);
        g.append(svgEl('line', { x1: x, x2: x, y1: yNoEsc, y2: y, class: 'chart-escalation-stem' }));
        g.append(svgEl('circle', { cx: x, cy: yNoEsc, r: radius + 2, class: 'chart-escalation-ring' }));
      }
      g.append(shape);
      g.addEventListener('mouseenter', () => showTip(s, g));
      g.addEventListener('mouseleave', hideTip);
      g.addEventListener('focus', () => showTip(s, g));
      g.addEventListener('click', () => showTip(s, g));
      svg.append(g);
      currentDots.push({ site: s, el: g });
      dotsByRunId[s.id] = g;
    });

    if (currentDots.length) {
      focusIdx = 0;
      currentDots[0].el.setAttribute('tabindex', '0');
    }
    svg.addEventListener('keydown', onKeydown);
    svg.addEventListener('blur', hideTip, true);
    host.append(svg);
  }

  const SPLIT_LEGEND = [
    { label: 'Bounty (incl. ESS), in each site\u2019s own colour', swatch: null },
    { label: 'Loot (incl. salvage and rare drops), in its light shade', swatch: null },
    { label: 'Escalation', swatch: 'var(--amber)' },
  ];

  function renderStrip(vis, posById, maxPos) {
    const barSites = vis.filter((s) => s.hasRate);
    const allTypesOn = typeNamesByCount.length === 0 || selectedTypes.length === typeNamesByCount.length;
    const totalAll = perf.total_isk || 0;
    const sumSelected = barSites.reduce((a, s) => a + (s.totalIsk || 0), 0);
    if (stripValueEl) {
      if (currentShip != null) {
        stripValueEl.textContent = `${currentShip}: ${isk(sumSelected)} of ${isk(totalAll)}`;
      } else if (allTypesOn) {
        stripValueEl.textContent = `${isk(totalAll)} ISK`;
      } else {
        stripValueEl.textContent = `Selected sites: ${isk(sumSelected)} of ${isk(totalAll)}`;
      }
    }
    const splitOn = showOpts.includes('split');
    if (stripLegendEl) {
      stripLegendEl.classList.toggle('hidden', !splitOn);
      stripLegendEl.textContent = '';
      if (splitOn) {
        SPLIT_LEGEND.forEach((entry) => {
          const span = document.createElement('span');
          if (entry.swatch) {
            const sw = document.createElement('i');
            sw.style.background = entry.swatch;
            span.append(sw);
          }
          span.append(document.createTextNode(entry.label));
          stripLegendEl.append(span);
        });
      }
    }
    if (stripNoteEl) {
      const out = perf.outside_sites || {};
      const notes = [];
      if (out.unassigned_ess) notes.push(`Not included: ${isk(out.unassigned_ess)} ESS without a session`);
      if (out.siteless_sessions) {
        notes.push(`${out.siteless_sessions} session${out.siteless_sessions === 1 ? '' : 's'} without sites (${isk(out.siteless_isk || 0)})`);
      }
      stripNoteEl.textContent = notes.join(' · ');
    }
    if (!stripHost) return;
    stripHost.textContent = '';
    barsByRunId = {};
    if (!barSites.length) {
      const empty = document.createElement('p');
      empty.className = 'chart-empty';
      empty.textContent = emptyChartMessage();
      stripHost.append(empty);
      return;
    }
    const { W, l, r } = chartWidthMetrics(stripHost);
    const Hp = { l, r, t: 10, b: 10 };
    const H = 160;
    const innerW = Math.max(1, W - Hp.l - Hp.r);
    const innerH = H - Hp.t - Hp.b;
    const maxVal = Math.max(1, ...barSites.map((s) => s.totalIsk || 0));
    const xOf = (s) => Hp.l + (posById[s.id] / maxPos) * innerW;
    const barW = Math.max(3, Math.min(10, innerW / Math.max(1, barSites.length) / 2));
    const yBottom = Hp.t + innerH;

    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', height: H, role: 'group', 'aria-label': 'Total ISK per site' });

    barSites.forEach((s) => {
      const x = xOf(s);
      const style = CM.typeStyle(s.type, anomaliesList);
      const seg = CM.stripSegments(s);
      const total = Math.max(0, seg.total || 0);
      const g = svgEl('g', {
        class: 'total-isk-bar' + (s.confirmed ? '' : ' provisional'),
        tabindex: '0',
        role: 'button',
        'data-run-id': s.id,
        'data-x': x.toFixed(1),
        'aria-label': `${s.type}, ${isk(total)} total ISK`,
      });
      if (splitOn) {
        const parts = [
          { v: seg.bounty, color: style.color, opacity: 1 },
          { v: seg.loot, color: style.color, opacity: 0.45 },
          { v: seg.escalation, color: 'var(--amber)', opacity: 1 },
        ];
        let yCursor = yBottom;
        parts.forEach((p) => {
          if (!p.v) return;
          const ph = (p.v / maxVal) * innerH;
          const rect = svgEl('rect', { x: x - barW / 2, y: yCursor - ph, width: barW, height: Math.max(0, ph), fill: p.color, 'fill-opacity': String(p.opacity) });
          if (!s.confirmed) rect.setAttribute('stroke-dasharray', '3 3');
          g.append(rect);
          yCursor -= ph;
        });
      } else {
        const h = (total / maxVal) * innerH;
        const rect = svgEl('rect', { x: x - barW / 2, y: yBottom - h, width: barW, height: Math.max(0, h), fill: s.confirmed ? style.color : 'none', stroke: style.color });
        if (!s.confirmed) rect.setAttribute('stroke-dasharray', '3 3');
        g.append(rect);
      }
      g.addEventListener('mouseenter', () => showTip(s, g, stripHost.parentElement));
      g.addEventListener('mouseleave', hideTip);
      g.addEventListener('focus', () => showTip(s, g, stripHost.parentElement));
      g.addEventListener('click', () => showTip(s, g, stripHost.parentElement));
      g.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') hideTip();
        else if (e.key === 'Enter' || e.key === ' ') {
          showTip(s, g, stripHost.parentElement);
          e.preventDefault();
        }
      });
      svg.append(g);
      barsByRunId[s.id] = g;
    });

    stripHost.append(svg);
  }

  document.addEventListener('pointerdown', (e) => {
    if (tip && !tip.classList.contains('hidden') && !tip.contains(e.target) && !host.contains(e.target) && !(stripHost && stripHost.contains(e.target))) hideTip();
  });

  function onKeydown(e) {
    if (!currentDots.length) return;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
      moveFocus(1);
      e.preventDefault();
    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
      moveFocus(-1);
      e.preventDefault();
    } else if (e.key === 'Home') {
      setFocus(0);
      e.preventDefault();
    } else if (e.key === 'End') {
      setFocus(currentDots.length - 1);
      e.preventDefault();
    } else if (e.key === 'Escape') {
      hideTip();
    }
  }
  function moveFocus(d) {
    setFocus(Math.max(0, Math.min(currentDots.length - 1, focusIdx + d)));
  }
  function setFocus(i) {
    if (focusIdx >= 0 && currentDots[focusIdx]) currentDots[focusIdx].el.setAttribute('tabindex', '-1');
    focusIdx = i;
    const cur = currentDots[focusIdx];
    if (cur) {
      cur.el.setAttribute('tabindex', '0');
      cur.el.focus();
      showTip(cur.site, cur.el);
    }
  }

  function addLine(container, text, cls) {
    const d = document.createElement('div');
    if (cls) d.className = cls;
    d.textContent = text;
    container.append(d);
  }

  function setHighlight(id) {
    if (activeRunId === id) return;
    if (activeRunId != null) {
      const d = dotsByRunId[activeRunId];
      if (d) d.classList.remove('site-dot-active');
      const b = barsByRunId[activeRunId];
      if (b) b.classList.remove('total-isk-bar-active');
    }
    activeRunId = id;
    if (id != null) {
      const d = dotsByRunId[id];
      if (d) d.classList.add('site-dot-active');
      const b = barsByRunId[id];
      if (b) b.classList.add('total-isk-bar-active');
    }
  }
  function hideTip() {
    if (tip) tip.classList.add('hidden');
    setHighlight(null);
  }
  function showTip(s, g, container) {
    if (!tip) return;
    setHighlight(s.id);
    const box = container || host.parentElement;
    if (tip.parentElement !== box) box.appendChild(tip);
    tip.textContent = '';
    const head = document.createElement('b');
    head.textContent = s.type + (s.variant ? ' · ' + s.variant : '') + (s.ship ? ' · ' + s.ship : '');
    tip.append(head);
    const dateStr = new Date(s.endedAt).toLocaleString(undefined, { month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' });
    const dur = Math.round((s.seconds || 0) / 60);
    addLine(tip, `${dateStr} · ${Math.floor(dur / 60)}h ${dur % 60}m`);
    const fromStrip = stripHost && container === stripHost.parentElement;
    addLine(tip, s.hasRate ? `${isk(fromStrip ? s.rate : basisRate(s))} ISK/h` : 'No rate (0-second run)', 'chart-tooltip-rate');
    const appo = s.apportioned || {};
    addLine(tip, `Bounty: ${isk(s.bounty)}`);
    addLine(tip, `ESS${appo.ess ? '*' : ''}: ${isk(s.ess)}`);
    addLine(tip, `Loot${appo.loot ? '*' : ''}: ${s.loot ? isk(s.loot) : 'not entered'}`);
    addLine(tip, `Salvage${appo.salvage ? '*' : ''}: ${s.salvage ? isk(s.salvage) : 'not entered'}`);
    const escNote = fromStrip ? '(included below)' : escalationOn() ? '(counted in ISK/h)' : '(not counted)';
    addLine(tip, `Escalation ${escNote}: ${isk(s.escalation)}`);
    addLine(tip, `Total ISK: ${isk(s.totalIsk)}`);
    if (s.pending) {
      addLine(tip, 'Waiting for ESI, not in the averages', 'chart-tooltip-note');
    } else if (!s.confirmed) {
      addLine(
        tip,
        'Another site flown together with this one is waiting for ESI, so the shares of ESS, session-end loot and salvage are not final. Not in the averages',
        'chart-tooltip-note'
      );
    }
    if (appo.ess || appo.loot || appo.salvage) {
      addLine(tip, '* estimated share: ESS over the sites flown together, session-end loot and salvage over the session', 'chart-tooltip-note');
    }
    tip.classList.remove('hidden');
    const hostRect = box.getBoundingClientRect();
    const tw = tip.offsetWidth;
    const th = tip.offsetHeight;
    const gx = parseFloat(g.getAttribute('data-x')) || 0;
    tip.style.left = Math.min(Math.max(4, gx + 8), Math.max(4, hostRect.width - tw - 4)) + 'px';
    tip.style.top = Math.max(4, hostRect.height ? hostRect.height / 2 - th / 2 : 4) + 'px';
  }

  function renderText(vis, typeStats) {
    if (textBox) {
      textBox.textContent = '';
      if (!selectedTypes.length) {
        const span = document.createElement('span');
        span.className = 'chart-empty-text';
        span.textContent = emptyChartMessage();
        textBox.append(span);
      } else {
        const shipLabel = currentShip || 'All ships';
        const allStat = computeAllTypesStat();
        const firstLine = document.createElement('span');
        firstLine.className = 'chart-text-row';
        firstLine.textContent = allStat.count
          ? `${shipLabel}, all site types: ${isk(allStat.mean)}/h · ${allStat.count} site${allStat.count === 1 ? '' : 's'}, ${CONF(allStat.count).word}, ${allStat.direction}`
          : allStat.noTime
          ? `${shipLabel}, all site types: no site with a recorded time`
          : `${shipLabel}, all site types: no average yet, ${allStat.provisional} waiting for ESI`;
        textBox.append(firstLine);
      }
      selectedTypes.forEach((type) => {
        const st = typeStats[type] || { count: 0, mean: 0, direction: 'steady', provisional: provisionalCount(type) };
        const span = document.createElement('span');
        span.className = 'chart-text-row';
        const provSuffix = st.provisional ? ` · +${st.provisional} waiting for ESI` : '';
        const dropRate = escalationOn() ? CM.dropRateText(escalationBySite, type) : null;
        // ux-reviewer: the row's own "N sites" is ship-filtered, but the escalation count never is
        // (same rate whichever ship is chosen) - say so when a ship is selected, so the two counts
        // in one sentence aren't read as contradicting each other.
        const dropRateQualified = dropRate && currentShip != null && dropRate.startsWith('Escalation') ? `${dropRate}, all ships` : dropRate;
        const dropSuffix = dropRateQualified ? ` · ${dropRateQualified}` : '';
        span.textContent =
          (st.count
            ? `${type}: ${st.count} site${st.count === 1 ? '' : 's'} · avg ${isk(st.mean)}/h · ${CONF(st.count).word}, ${st.direction}${provSuffix}`
            : `${type}: no average yet, ${st.provisional} waiting for ESI`) + dropSuffix;
        textBox.append(span);
      });
      const selConfirmed = shipFilteredSites().filter((s) => s.confirmed && s.hasRate && selectedTypes.includes(s.type));
      if (selConfirmed.length) {
        const best = selConfirmed.reduce((a, b) => (basisRate(b) > basisRate(a) ? b : a));
        const bestLine = document.createElement('span');
        bestLine.className = 'chart-text-row';
        bestLine.textContent = `Best single site: ${best.type} ${isk(basisRate(best))}/h`;
        textBox.append(bestLine);
      }
    }
    if (summaryBody) {
      summaryBody.textContent = '';
      const list = document.createElement('ul');
      vis.forEach((s) => {
        const li = document.createElement('li');
        const dateStr = new Date(s.endedAt).toLocaleString(undefined, { month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' });
        li.textContent = `${dateStr} - ${s.type}${s.variant ? ' (' + s.variant + ')' : ''}: ${s.hasRate ? isk(basisRate(s)) + ' ISK/h' : 'no rate'}${s.confirmed ? '' : ' (provisional)'}`;
        list.append(li);
      });
      summaryBody.append(list);
    }
  }

  const CORP_ANSWER_TEXT = {
    unverified: "Couldn't verify your corporation yet. Sync a character with EVE Online.",
    no_player_corp: 'You are not in a player corporation.',
    error: 'Corp data could not be loaded. Try again.',
  };
  function renderCorpRow() {
    if (!corpNoteEl) return;
    // the chip itself is already off again for 'unverified'/'error' (so the next click re-asks),
    // but the message that explains why must still show - corpOn() alone would hide it too.
    const showMessage = corpOn() || corpState.status === 'unverified' || corpState.status === 'error';
    if (!corpFeatureEnabled || !showMessage) {
      corpNoteEl.textContent = '';
      return;
    }
    if (corpState.status === 'loading') {
      corpNoteEl.textContent = 'Loading corp data\u2026';
      return;
    }
    if (CORP_ANSWER_TEXT[corpState.status]) {
      corpNoteEl.textContent = CORP_ANSWER_TEXT[corpState.status];
      return;
    }
    if (corpState.status !== 'ok') {
      corpNoteEl.textContent = '';
      return;
    }
    // CORP_PER_SHIP: corpAllShips decides whether corp has anything at all for a type; shipEntry
    // (== corpAllShips under All ships) decides whether it has a row for the selected ship.
    const corpAllShips = CM.weightedCorpAverage(corpRows());
    const ownAllShips = CM.weightedCorpAverage(ownShipSites);
    const ownByShip = currentShip != null ? CM.weightedCorpAverage(ownShipSites, currentShip) : null;
    corpNoteEl.textContent = '';
    selectedTypes.forEach((type) => {
      const row = document.createElement('div');
      const allEntry = corpAllShips[type];
      const shipEntry = currentShip != null ? corpEntryForType(type) : allEntry;
      if (!allEntry) {
        row.textContent =
          currentShip != null ? `${type}: No corp data for your ship at this site type.` : `${type}: No corp data for this site type.`;
      } else if (!shipEntry) {
        row.textContent = `${type}: No corp data for your ship at this site type. All corp ships: ~${isk(allEntry.avg)}/h (${allEntry.runs} run${allEntry.runs === 1 ? '' : 's'}, ${CONF(allEntry.runs).word}), bounty only, per pilot`;
      } else {
        const ownEntry = currentShip != null ? ownByShip[type] : ownAllShips[type];
        // ux-reviewer: own and corp come from separately-scoped queries, so a type/ship combo with
        // a corp row can in principle have no matching own row - say so instead of a bare dash.
        const ownText = ownEntry != null
          ? `~${isk(ownEntry.avg)}/h (${ownEntry.runs} run${ownEntry.runs === 1 ? '' : 's'}, ${CONF(ownEntry.runs).word})`
          : 'no data for you at this site type' + (currentShip != null ? ' with this ship' : '');
        row.textContent = `${type} \u2014 Bounty only, per pilot: you ${ownText}, corp ~${isk(shipEntry.avg)}/h (${shipEntry.runs} run${shipEntry.runs === 1 ? '' : 's'}, ${CONF(shipEntry.runs).word})`;
      }
      corpNoteEl.append(row);
    });
  }

  render();
  window.addEventListener('resize', () => {
    hideTip();
    render();
  });
})();
