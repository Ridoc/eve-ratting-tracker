import json
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from playwright.sync_api import expect

XSS_PAYLOAD = "<img src=x onerror=window.__xss=1>"


def base_url(page):
    from urllib.parse import urlsplit
    u = urlsplit(page.url)
    return f"{u.scheme}://{u.netloc}"


def seed_run(test_app, *, ships_json, participants="[90000001]", bounty=10_000_000,
             anomaly="Angel Haven", minutes_ago=30):
    db = test_app["work"] / "ratting_tracker.db"
    now = datetime.now(timezone.utc)
    start = now - timedelta(minutes=minutes_ago, seconds=30)
    end = now - timedelta(minutes=minutes_ago)
    with sqlite3.connect(db) as c:
        cur = c.execute(
            """INSERT INTO runs(user_id,
                anomaly,variant,started_at,ended_at,participants_json,notes,status,
                combined_bounty,system_name,ships_json,paused_seconds,esi_synced_at
            ) VALUES(1,?,?,?,?,?,?, 'complete',?,?,?,?,?)""",
            (
                anomaly, "Default", start.isoformat(), end.isoformat(), participants, "",
                bounty, "W-16DY", ships_json, 0, end.isoformat(),
            ),
        )
        return cur.lastrowid


def own_ship_json(fit_label="shield-rep"):
    return json.dumps([{
        "character_id": 90000001, "character": "Playwright Pilot",
        "ship_type_id": 17715, "ship": "Gila", "ship_source": "manual",
        "fit_label": fit_label, "fit_eft": None,
    }])


def stub_corp(page, body):
    page.route(
        "**/api/corp*",
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(body)),
    )


EMPTY_SUMMARY = {"pilots": 0, "sites": 0, "seconds": 0, "bounty": 0, "avg_isk_hr": 0}


def corp_body(status, **overrides):
    body = {
        "status": status, "days": 30, "corporation_id": None, "corporation_name": None,
        "summary": dict(EMPTY_SUMMARY), "pilots": [], "ships": [], "ship_sites": [],
    }
    body.update(overrides)
    return body


def goto_statistics(page, days=None):
    url = base_url(page) + "/statistics" + (f"?days={days}" if days else "")
    page.goto(url)
    expect(page.locator(".fit-site-section")).to_be_visible()


def test_statistics_nav_link_active_and_title(page, test_app):
    goto_statistics(page)
    link = page.locator(".side-nav a", has_text="Statistics")
    expect(link).to_have_class("active")
    expect(link).to_have_attribute("href", "/statistics")
    expect(page.locator(".page-access-title")).to_have_text("STATISTICS")


def test_fit_site_section_ranks_own_data_by_site(page, test_app):
    seed_run(test_app, ships_json=own_ship_json(), bounty=36_000_000, anomaly="Angel Haven", minutes_ago=20)
    seed_run(test_app, ships_json=own_ship_json(), bounty=20_000_000, anomaly="Angel Haven", minutes_ago=10)
    seed_run(test_app, ships_json=own_ship_json("no-prop"), bounty=5_000_000, anomaly="Angel Hub", minutes_ago=5)
    goto_statistics(page, days=30)
    expect(page.locator("#fitSiteSelect")).to_have_count(0)
    rows = page.locator(".fit-site-section tbody tr")
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text("Angel Haven")
    expect(rows.nth(0)).to_contain_text("Gila")
    expect(rows.nth(1)).to_contain_text("Angel Hub")
    expect(rows.nth(1)).to_contain_text("no-prop")
    # rank restarts at 1 for each site so the sites compare side by side
    expect(rows.nth(1).locator("td").nth(1)).to_have_text("1")
    expect(page.locator(".progression-periods a", has_text="30 days")).to_have_class(
        "button secondary selected"
    )


def test_empty_state_when_no_own_data_and_corp_disabled(page, test_app, monkeypatch=None):
    goto_statistics(page)
    expect(page.locator(".fit-site-section .empty")).to_have_text("No fit × site data for this period yet.")
    expect(page.locator("#fitSiteSelect")).to_have_count(0)


def test_corp_compare_shows_pilot_and_all_pilots_rows_excludes_own(page, test_app):
    seed_run(test_app, ships_json=own_ship_json(), bounty=36_000_000, anomaly="Angel Haven", minutes_ago=10)
    body = corp_body(
        "ok", corporation_id=98000001, corporation_name="Test Corp",
        pilots=[
            {"character_id": 90000001, "name": "Playwright Pilot", "sites": 1, "seconds": 1200,
             "bounty": 36000000, "avg_isk_hr": 100000000, "best_isk_hr": 100000000,
             "top_site": "Angel Haven", "top_ship": "Gila", "fits": []},
            {"character_id": 90099123, "name": "Corp Mate", "sites": 2, "seconds": 2400,
             "bounty": 50000000, "avg_isk_hr": 80000000, "best_isk_hr": 90000000,
             "top_site": "Angel Haven", "top_ship": "Ishtar", "fits": [
                 {"ship": "Ishtar", "fit_label": "ratting fit", "runs": 2, "avg_isk": 25000000,
                  "avg_isk_hr": 80000000, "best_run": 30000000,
                  "site_breakdown": [{"site": "Angel Haven", "runs": 2, "avg_duration": 1200, "avg_isk_hr": 80000000}]},
             ]},
        ],
        ships=[{"ship_type_id": 1, "ship": "Ishtar", "pilots": 1, "runs": 2, "avg_duration": 1200, "avg_isk_hr": 80000000}],
        ship_sites=[{"ship_type_id": 1, "ship": "Ishtar", "site": "Angel Haven", "pilots": 2, "runs": 3, "avg_duration": 1300, "avg_isk_hr": 85000000}],
    )
    stub_corp(page, body)
    goto_statistics(page, days=30)
    page.click("#fitSiteCorpBtn")
    table = page.locator(".fit-site-section .table-wrap")
    expect(table).to_contain_text("Corp Mate")
    expect(table).to_contain_text("Corp · all pilots")
    expect(table).not_to_contain_text("Playwright Pilot")
    expect(page.locator(".fit-site-corp")).to_contain_text("includes every sharing corp mate")


def test_corp_compare_unavailable_state(page, test_app):
    stub_corp(page, corp_body("unverified"))
    goto_statistics(page)
    page.click("#fitSiteCorpBtn")
    expect(page.locator(".fit-site-corp")).to_contain_text("Corp comparison unavailable")
    expect(page.locator(".fit-site-corp")).to_contain_text("couldn't verify your corporation")


def test_corp_compare_network_error_allows_retry(page, test_app):
    attempts = {"n": 0}

    def handler(route):
        attempts["n"] += 1
        if attempts["n"] == 1:
            route.abort()
        else:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(corp_body("unverified")))

    page.route("**/api/corp*", handler)
    goto_statistics(page)
    page.click("#fitSiteCorpBtn")
    expect(page.locator(".fit-site-corp")).to_contain_text("Couldn't load corp data")
    btn = page.locator("#fitSiteCorpBtn")
    expect(btn).to_have_text("Retry")
    btn.click()
    expect(page.locator(".fit-site-corp")).to_contain_text("couldn't verify your corporation")
    assert attempts["n"] == 2


def test_corp_data_xss_renders_as_text(page, test_app):
    body = corp_body(
        "ok", corporation_id=98000001, corporation_name="Test Corp",
        pilots=[
            {"character_id": 90099124, "name": XSS_PAYLOAD, "sites": 1, "seconds": 1200,
             "bounty": 10000000, "avg_isk_hr": 30000000, "best_isk_hr": 30000000,
             "top_site": "Angel Haven", "top_ship": XSS_PAYLOAD, "fits": [
                 {"ship": XSS_PAYLOAD, "fit_label": XSS_PAYLOAD, "runs": 1, "avg_isk": 10000000,
                  "avg_isk_hr": 30000000, "best_run": 10000000,
                  "site_breakdown": [{"site": XSS_PAYLOAD, "runs": 1, "avg_duration": 1200, "avg_isk_hr": 30000000}]},
             ]},
        ],
        ships=[], ship_sites=[{"ship_type_id": 1, "ship": XSS_PAYLOAD, "site": XSS_PAYLOAD, "pilots": 1, "runs": 1, "avg_duration": 1200, "avg_isk_hr": 30000000}],
    )
    stub_corp(page, body)
    goto_statistics(page)
    page.click("#fitSiteCorpBtn")
    expect(page.locator(".fit-site-section")).to_contain_text(XSS_PAYLOAD)
    assert page.evaluate("window.__xss") is None


def test_corp_button_absent_when_feature_disabled(page, test_app):
    def handler(route):
        response = route.fetch()
        html = re.sub(r'("corp_feature_enabled"\s*:\s*)true', r"\1false", response.text())
        route.fulfill(response=response, body=html)

    page.route("**/statistics*", handler)
    goto_statistics(page)
    expect(page.locator("#fitSiteCorpBtn")).to_have_count(0)


def test_corp_only_site_selectable_with_no_own_rows(page, test_app):
    body = corp_body(
        "ok", corporation_id=98000001, corporation_name="Test Corp",
        pilots=[],
        ships=[],
        ship_sites=[{"ship_type_id": 1, "ship": "Ishtar", "site": "Angel Hub", "pilots": 2, "runs": 3, "avg_duration": 1300, "avg_isk_hr": 85000000}],
    )
    stub_corp(page, body)
    goto_statistics(page)
    expect(page.locator(".fit-site-section .empty")).to_have_text("No fit × site data for this period yet.")
    page.click("#fitSiteCorpBtn")
    expect(page.locator("#fitSiteSelect")).to_have_count(0)
    expect(page.locator(".fit-site-section .table-wrap")).to_contain_text("Angel Hub")
    expect(page.locator(".fit-site-section .table-wrap")).to_contain_text("Corp · all pilots")
    expect(page.locator(".fit-site-section .table-wrap")).not_to_contain_text("You")


def test_fit_label_xss_renders_as_text(page, test_app):
    seed_run(test_app, ships_json=own_ship_json(XSS_PAYLOAD), bounty=10_000_000, anomaly="Angel Haven")
    goto_statistics(page)
    expect(page.locator(".fit-site-section")).to_contain_text(XSS_PAYLOAD)
    assert page.evaluate("window.__xss") is None


def test_consent_v2_reconsent_button(page, test_app):
    db = test_app["work"] / "ratting_tracker.db"
    with sqlite3.connect(db) as c:
        c.execute(
            "UPDATE characters SET corporation_id=98000001,last_esi_sync=?,share_corp_stats=1,share_corp_fits=1,share_corp_fits_version=0 WHERE character_id=90000001",
            (datetime.now(timezone.utc).isoformat(),),
        )
    page.goto(base_url(page) + "/settings/corp-sharing")
    expect(page.locator(".corp-sharing-card")).to_be_visible()
    btn = page.locator("#corp-fits-sites-90000001")
    expect(btn).to_be_visible()
    btn.click()
    expect(btn).to_have_count(0)
    with sqlite3.connect(db) as c:
        c.row_factory = sqlite3.Row
        row = c.execute(
            "SELECT share_corp_fits_version FROM characters WHERE character_id=90000001"
        ).fetchone()
    assert row["share_corp_fits_version"] == 2


def test_corp_page_still_has_zero_selects_and_statistics_consent_phrases_present(page, test_app):
    page.goto(base_url(page) + "/settings/corp-sharing")
    expect(page.locator(".corp-sharing-card")).to_contain_text("Also shares the fit labels you typed per ship")
    expect(page.locator(".corp-sharing-card")).to_contain_text("per-site results for each fit")
    page.click(".consent-details summary")
    assert page.locator("select").count() == 0


# ---- BATCH_5: REF_TIME tracker UI -------------------------------------------

REF_VARIANT = "Rock Haven · Pirate Gate"
BOX = "#refTimeBox"


def seed_timed_run(test_app, *, ship, fit_label, seconds, anomaly="Angel Haven",
                   variant=REF_VARIANT, ship_type_id=None, days_ago=1):
    """Completed own run whose effective duration is exactly `seconds`."""
    db = test_app["work"] / "ratting_tracker.db"
    end = datetime.now(timezone.utc) - timedelta(days=days_ago)
    start = end - timedelta(seconds=seconds)
    ships = json.dumps([{
        "character_id": 90000001, "character": "Playwright Pilot",
        "ship_type_id": ship_type_id, "ship": ship, "ship_source": "manual",
        "fit_label": fit_label, "fit_eft": None,
    }])
    with sqlite3.connect(db) as c:
        c.execute(
            """INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,notes,
                status,combined_bounty,system_name,ships_json,paused_seconds,esi_synced_at)
            VALUES(1,?,?,?,?,?,?, 'complete',?,?,?,?,?)""",
            (anomaly, variant, start.isoformat(), end.isoformat(), "[90000001]", "",
             1_000_000, "W-16DY", ships, 0, end.isoformat()),
        )


def seed_ref_history(test_app, praxis_fit=None):
    for _ in range(3):
        seed_timed_run(test_app, ship="Praxis", fit_label=praxis_fit, seconds=600)
    for _ in range(4):
        seed_timed_run(test_app, ship="Gila", fit_label="shield-rep", seconds=1200)


def start_ref_site(page, anomaly="Angel Haven", variant=REF_VARIANT):
    expect(page.locator("#changeSite")).to_be_visible()
    if page.locator("#selectedSiteName").inner_text().strip() != anomaly:
        page.click("#changeSite")
        page.locator(
            f".site-picker-section:not(.favorites-section) .site-picker-card[data-picker-site='{anomaly}']"
        ).click()
        page.click("#useSelectedSite")
        expect(page.locator("#selectedSiteName")).to_have_text(anomaly)
    if variant:
        page.locator(f'.variant-card[data-variant="{variant}"]').click()
    expect(page.locator(".participant-card")).to_contain_text("Playwright Pilot")
    page.click("#startBtn")
    expect(page.locator("#completeBtn")).to_be_visible()


def corp_ref_body(status="ok"):
    return corp_body(
        status, corporation_id=98000001, corporation_name="Test Corp",
        site_times=[{"site": "Angel Haven", "runs": 23, "pilots": 6, "median_duration": 840}],
        ship_sites=[{"ship_type_id": None, "ship": "Praxis", "site": "Angel Haven",
                     "pilots": 2, "runs": 5, "avg_duration": 790, "avg_isk_hr": 1}],
    )


def test_ref_time_no_history_shows_empty_text_and_timer_fast(page, test_app):
    started = time.monotonic()
    choose_start = page.locator("#startBtn")
    expect(choose_start).to_be_visible()
    page.click("#startBtn")
    expect(page.locator("#timer")).to_be_visible(timeout=1000)
    assert time.monotonic() - started < 3.0
    box = page.locator(BOX)
    expect(box).to_contain_text("No reference yet. Complete this site to start your own baseline.")
    assert not re.search(r"\d+m \d\ds", box.inner_text())
    expect(page.locator("#refShipSelect")).to_have_count(0)


def test_ref_time_defaults_to_main_ship_and_all_ships_switch(page, test_app):
    seed_ref_history(test_app)
    start_ref_site(page)
    select = page.locator("#refShipSelect")
    expect(select).to_be_visible()
    selected_text = select.locator("option:checked").inner_text()
    assert selected_text.startswith("Praxis"), selected_text
    line = page.locator(f"{BOX} .ref-time-line").first
    expect(line).to_contain_text("You: median 10m 00s")
    expect(line).to_contain_text("3 runs")
    expect(line).to_contain_text("this variant")

    delta = page.locator("#refTimeDelta")
    expect(delta).to_contain_text("left to your median")
    first = delta.inner_text()
    select.select_option("all")
    expect(line).to_contain_text("7 runs")
    expect(line).to_contain_text("median 20m 00s")
    expect(delta).to_contain_text("left to your median")
    assert delta.inner_text() != first
    # live: the countdown text changes as the timer runs
    before = delta.inner_text()
    page.wait_for_function(
        "b => document.querySelector('#refTimeDelta').textContent !== b", arg=before, timeout=4000
    )


def test_ref_time_corp_lines_when_corp_ok(page, test_app):
    seed_ref_history(test_app)
    stub_corp(page, corp_ref_body("ok"))
    start_ref_site(page)
    box = page.locator(BOX)
    expect(box).to_contain_text("Corp · this site: median 14m 00s · 23 runs · 6 pilots (30 days)")
    expect(box).to_contain_text("Corp · Praxis: avg 13m 10s · 5 runs")


def test_ref_time_corp_unavailable_has_no_corp_lines_or_errors(page, test_app):
    seed_ref_history(test_app)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    cases = [
        lambda r: r.fulfill(status=200, content_type="application/json",
                            body=json.dumps(corp_ref_body("unverified"))),
        lambda r: r.fulfill(status=404, content_type="application/json", body='{"ok":false}'),
        lambda r: r.abort(),
    ]
    for i, handler in enumerate(cases):
        page.unroute("**/api/corp*")
        page.route("**/api/corp*", handler)
        if i:
            db = test_app["work"] / "ratting_tracker.db"
            with sqlite3.connect(db) as c:
                c.execute("DELETE FROM runs WHERE status!='complete'")
            page.reload()
        start_ref_site(page)
        expect(page.locator(f"{BOX} .ref-time-line").first).to_contain_text("You: median")
        txt = page.locator(BOX).inner_text()
        assert "Corp ·" not in txt, (i, txt)
        assert "error" not in txt.lower(), (i, txt)
    assert errors == []


def test_ref_time_fit_label_xss_is_inert(page, test_app):
    seed_ref_history(test_app, praxis_fit=XSS_PAYLOAD)
    start_ref_site(page)
    select = page.locator("#refShipSelect")
    expect(select).to_be_visible()
    assert any(XSS_PAYLOAD in t for t in select.locator("option").all_inner_texts())
    assert page.locator(f"{BOX} img").count() == 0
    assert page.evaluate("window.__xss") is None


def test_ref_time_corp_request_counts(page, test_app):
    seed_ref_history(test_app)
    stub_corp(page, corp_ref_body("ok"))
    count = {"n": 0}
    page.on("request", lambda r: count.__setitem__("n", count["n"] + 1) if "/api/corp" in r.url else None)

    start_ref_site(page)
    expect(page.locator(BOX)).to_contain_text("Corp · this site")
    assert count["n"] == 1

    # Sync ESI: in-page re-render from a fresh dashboard, no extra corp fetch
    dashboard = page.evaluate("() => fetch('/api/dashboard').then(r => r.json())")
    page.route("**/api/sync", lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "dashboard": dashboard})))
    page.click("#syncBtn")
    expect(page.locator("#saveStatus")).to_contain_text("ESI updated")
    expect(page.locator(BOX)).to_contain_text("Corp · this site")
    assert count["n"] == 1

    # cancel-completion: in-page re-render of the same run
    page.click("#completeBtn")
    expect(page.locator("#modalContent")).to_contain_text("Site complete")
    page.click("#cancelCompletion")
    expect(page.locator("#completeBtn")).to_be_visible()
    expect(page.locator(BOX)).to_contain_text("Corp · this site")
    assert count["n"] == 1

    # full reload wipes the in-memory cache: exactly one new request
    page.reload()
    expect(page.locator(BOX)).to_contain_text("Corp · this site")
    assert count["n"] == 2

    # completing and starting a new site reuses the page-load corp data (BATCH_9: one /api/corp per page load)
    page.click("#completeBtn")
    expect(page.locator("#modalContent")).to_contain_text("Site complete")
    page.click("#saveNext")
    expect(page.locator("#startBtn")).to_be_enabled()
    page.click("#startBtn")
    expect(page.locator("#completeBtn")).to_be_visible()
    expect(page.locator(BOX)).to_contain_text("Corp · this site")
    assert count["n"] == 2


# ---- BATCH_6: EWAR schema + renderer ----------------------------------------
# Test tags are injected through page.evaluate only; the shipped table stays empty.

HIDEAWAY = "Angel Hidden Hideaway"
EWAR_SRC_A = "https://example.invalid/a"
EWAR_SRC_B = "https://example.invalid/b"


def require_ewar(page):
    """Fail on the missing contract itself, not on a downstream timeout."""
    assert page.evaluate("typeof window.NpcEwar") == "object", "window.NpcEwar is not defined"
    assert page.evaluate("typeof window.EWAR_TAG_INFO") == "object", "window.EWAR_TAG_INFO is not defined"
    assert page.evaluate("typeof window.WAVE_EWAR") == "object", "window.WAVE_EWAR is not defined"


SITE = "Angel Haven"
W1_ROW = "Arch Gistii Impaler / Raider / Hunter"
BS_ROW = "Gist Cherubim / Seraphim"


def inject_ewar(page, waves):
    """waves: {wave title: {row names: [tags]}} for the reference Rock Haven variant."""
    require_ewar(page)
    page.evaluate(
        "([site, variant, waves, src]) => { window.WAVE_EWAR = {[site]: {[variant]: waves}}; window.EWAR_SOURCES = {[site]: src} }",
        [SITE, REF_VARIANT, waves, EWAR_SRC_A])


def open_wave(page, index):
    page.locator(f".wave-step[data-wave='{index}']").click()
    expect(page.locator(f".wave-step[data-wave='{index}']")).to_have_class(re.compile(r"current"))


def test_ewar_expand_names(page, test_app):
    require_ewar(page)
    expand = lambda s: page.evaluate("s => window.NpcEwar.expandNames(s)", s)
    assert expand("Arch Gistii Hunter / Impaler / Raider") == [
        "Arch Gistii Hunter", "Arch Gistii Impaler", "Arch Gistii Raider"]
    assert expand("Gist Warlord / War General") == ["Gist Warlord", "Gist War General"]
    assert expand("Gistii + Arch Gistii") == []
    assert expand("") == []
    assert expand("Sentry Angel II") == ["Sentry Angel II"]


def test_ewar_tags_apply_only_to_the_wave_they_are_listed_for(page, test_app):
    inject_ewar(page, {"1st Reinforcement": {W1_ROW: ["web", "scram"], BS_ROW: ["paint"]}})
    start_ref_site(page)
    open_wave(page, 1)
    priority = page.locator("#waveBox .ewar-priority")
    expect(priority).to_have_count(1)
    names = priority.locator("ol li b").all_inner_texts()
    assert names == ["Arch Gistii Hunter", "Arch Gistii Impaler", "Arch Gistii Raider", "Gist Cherubim", "Gist Seraphim"]
    row = page.locator("#waveBox .rat-row", has_text="Arch Gistii Impaler")
    expect(row.locator(".ewar-badge.ewar-scram")).to_have_count(1)
    expect(row.locator(".ewar-badge.ewar-web")).to_have_count(1)
    expect(page.locator("#waveBox .rat-row", has_text="Gist Cherubim").locator(".ewar-badge.ewar-paint")).to_have_count(1)
    # same battleship row exists in the next wave and must stay untagged there
    open_wave(page, 2)
    expect(page.locator("#waveBox .ewar-priority")).to_have_count(0)
    expect(page.locator("#waveBox .ewar-badge")).to_have_count(0)


def test_ewar_unknown_tag_ignored_and_links_are_safe(page, test_app):
    inject_ewar(page, {"1st Reinforcement": {W1_ROW: ["web", "bogus"], BS_ROW: ["paint"]}})
    page.evaluate("window.EWAR_SOURCES = {'Angel Haven': 'javascript:alert(1)'}")
    start_ref_site(page)
    open_wave(page, 1)
    expect(page.locator("#waveBox .rat-row .ewar-badge.ewar-web")).to_have_count(1)
    assert page.locator("#waveBox .ewar-badge.ewar-bogus").count() == 0
    assert "bogus" not in page.locator("#waveBox .ewar-priority").inner_text().lower()
    assert page.locator("#waveBox a[href^='javascript']").count() == 0
    assert page.locator("#waveBox .ewar-source a").count() == 0


def test_ewar_source_link_is_rendered_safely(page, test_app):
    inject_ewar(page, {"1st Reinforcement": {W1_ROW: ["web"]}})
    start_ref_site(page)
    open_wave(page, 1)
    links = page.locator("#waveBox .ewar-source a")
    hrefs = links.evaluate_all("els => els.map(a => a.getAttribute('href'))")
    assert hrefs == [EWAR_SRC_A]
    expect(links.first).to_have_attribute("rel", "noopener noreferrer")
    expect(links.first).to_have_attribute("target", "_blank")


def test_ewar_name_is_escaped(page, test_app):
    require_ewar(page)
    rows = [["frigate", "1", "Frigate", XSS_PAYLOAD, ["scram"], EWAR_SRC_A]]
    html = page.evaluate("r => window.NpcEwar.priorityHtml(r)", rows)
    assert "<img" not in html
    assert "&lt;img" in html
    page.evaluate("h => { const d = document.createElement('div'); d.innerHTML = h; document.body.appendChild(d) }", html)
    assert page.locator("body img[src='x']").count() == 0
    assert page.evaluate("window.__xss") is None
    badges = page.evaluate("r => window.NpcEwar.rowBadgesHtml(r)", rows[0])
    assert "<img" not in badges


def test_ewar_priority_list_sorted_by_min_tag_priority_then_name(page, test_app):
    require_ewar(page)
    page.evaluate("window.WAVE_EWAR = {}")
    rows = [
        ["frigate", "3", "Elite Frigate", "Arch Gistii Impaler / Raider / Hunter", ["web", "scram"], EWAR_SRC_A],
        ["battleship", "3", "Battleship", "Gist Cherubim / Seraphim", ["paint"], EWAR_SRC_B],
        ["battleship", "1", "Battleship", "Gist Throne", ["bogus"], EWAR_SRC_B],
    ]
    got = page.evaluate("r => window.NpcEwar.priorityList(r)", rows)
    assert got == ["Arch Gistii Hunter", "Arch Gistii Impaler", "Arch Gistii Raider", "Gist Cherubim", "Gist Seraphim"]
    assert "Gist Throne" not in got


def test_ewar_empty_table_renders_nothing(page, test_app):
    require_ewar(page)
    page.evaluate("window.WAVE_EWAR = {}")
    start_ref_site(page)
    expect(page.locator("#waveBox .wave-composition")).to_be_visible()
    steps = page.locator(".wave-step").count()
    assert steps > 1
    for i in range(steps):
        open_wave(page, i)
        assert page.locator("#waveBox .ewar-priority").count() == 0
        assert page.locator("#waveBox .ewar-badge").count() == 0


def test_ewar_script_aborted_wave_helper_still_renders(page, test_app):
    hits = {"n": 0}

    def block(route):
        hits["n"] += 1
        route.abort()

    page.route("**/npc_ewar.js*", block)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.reload()
    start_ref_site(page)
    expect(page.locator("#waveBox .wave-composition")).to_be_visible()
    assert hits["n"] >= 1, "templates/react.html never requested npc_ewar.js"
    assert page.evaluate("typeof window.NpcEwar") == "undefined"
    assert page.locator("#waveBox .ewar-priority").count() == 0
    assert errors == []


def test_ewar_shipped_data_contract(page, test_app):
    """Every shipped tag must point at a real wave row; a stale key would silently show nothing."""
    require_ewar(page)
    res = page.evaluate("""() => {
        const bad = [], badTag = [], badSrc = [];
        Object.entries(window.WAVE_EWAR).forEach(([site, vs]) => {
            if (!String((window.EWAR_SOURCES || {})[site] || '').startsWith('https://')) badSrc.push(site);
            Object.entries(vs).forEach(([variant, ws]) => Object.entries(ws).forEach(([wave, rows]) => {
                const w = ((window.SITE_DATA[site] || {variants: {}}).variants[variant] || []).find(x => x[0] === wave);
                Object.entries(rows).forEach(([names, tags]) => {
                    if (!w || !w[1].some(r => r[3] === names)) bad.push([site, variant, wave, names]);
                    tags.forEach(t => { if (!(t in window.EWAR_TAG_INFO)) badTag.push([site, wave, t]) });
                });
            }));
        });
        return {bad, badTag, badSrc, n: Object.keys(window.WAVE_EWAR).length};
    }""")
    assert res["bad"] == [] and res["badTag"] == [] and res["badSrc"] == []
    assert res["n"] >= 14  # 15 Angel sites + the other factions


def test_ewar_shipped_rock_haven_paints_on_3rd_and_4th_reinforcement(page, test_app):
    start_ref_site(page)
    # wiki: Arch Gistii Nomad/Ruffian (3rd) and Arch Gistum cruisers (4th) both carry a target painter
    open_wave(page, 3)
    assert page.locator("#waveBox .ewar-priority ol li b").all_inner_texts() == ["Arch Gistii Nomad", "Arch Gistii Ruffian"]
    expect(page.locator("#waveBox .rat-row", has_text="Arch Gistii Nomad").locator(".ewar-badge.ewar-paint")).to_have_count(1)
    open_wave(page, 4)
    assert page.locator("#waveBox .ewar-priority ol li b").all_inner_texts() == [
        "Arch Gistum Breaker", "Arch Gistum Defeater", "Arch Gistum Smasher"]
    open_wave(page, 2)  # warp disruptor + web, no painter
    expect(page.locator("#waveBox .ewar-priority .ewar-point").first).to_be_visible()
    expect(page.locator("#waveBox .ewar-priority .ewar-paint")).to_have_count(0)
    open_wave(page, 0)
    expect(page.locator("#waveBox .ewar-priority")).to_have_count(0)


def test_fit_site_table_shows_isk_per_run_and_all_sites_without_dropdown(page, test_app):
    seed_run(test_app, ships_json=own_ship_json(), bounty=36_000_000, anomaly="Angel Haven", minutes_ago=20)
    seed_run(test_app, ships_json=own_ship_json(), bounty=20_000_000, anomaly="Angel Haven", minutes_ago=10)
    seed_run(test_app, ships_json=own_ship_json("no-prop"), bounty=5_000_000, anomaly="Angel Hub", minutes_ago=5)
    goto_statistics(page, days=30)
    expect(page.locator("select")).to_have_count(0)
    heads = page.locator(".fit-site-section thead th")
    for h in ["Site", "Ship", "ISK/run", "Avg ISK/h"]:
        expect(heads.filter(has_text=h).first).to_be_visible()
    expect(page.locator(".fit-site-section tbody tr")).to_have_count(2)
    expect(page.locator(".fit-site-section tbody")).to_contain_text("Angel Haven")
    expect(page.locator(".fit-site-section tbody")).to_contain_text("Angel Hub")
    expect(page.locator('.fit-site-section tbody td[data-label="ISK/run"]').first).not_to_have_text("—")


def test_level_9_10_wave_data_matches_wiki_rows(page, test_app):
    """Angel Haven (class 9) and Sanctum (class 10) rows as listed on the EVE University wiki."""
    res = page.evaluate("""() => {
        const rows = (site, v, w) => (window.SITE_DATA[site].variants[v].find(x => x[0] === w) || [0, []])[1].map(r => [r[1], r[2], r[3]]);
        return {
            rare: rows('Angel Haven', 'Rock Haven · Pirate Gate', '5th Reinforcement').slice(-2),
            gasInit: rows('Angel Haven', 'Gas Haven · Chemical Factory', 'Initial Defenders').filter(r => r[1] === 'Battleship'),
            sanctum: window.SITE_DATA['Angel Sanctum'].variants['Ring'].map(w => w[0]),
        };
    }""")
    assert res["rare"] == [["0–1", "Dreadnought", "Angel Dreadnought / Angel Domination Dreadnought"],
                           ["0–1", "Titan", "Angel Domination Titan"]]
    assert res["gasInit"] == [["2–4", "Battleship", "Gist Cherubim / Seraphim"], ["2–4", "Battleship", "Gist Malakim / Throne"]]
    assert res["sanctum"] == ["Initial Defenders", "First Wave", "Second Wave", "Third Wave", "Fourth Wave · Final"]


def test_other_faction_level_9_10_sites_shipped_from_wiki(page, test_app):
    """Blood/Guristas/Sansha/Serpentis Haven + Sanctum: every variant has waves (Serpentis Sanctum Type 2 is an
    intentional stub: the wiki page is incomplete) and each site links its wiki page."""
    res = page.evaluate("""() => {
        const sites = ['Blood Haven','Blood Sanctum','Guristas Haven','Guristas Sanctum','Sansha Haven','Sansha Sanctum',
            'Sansha Forsaken Sanctum','Serpentis Haven','Serpentis Sanctum','Serpentis Forsaken Sanctum'];
        const empty = [], missing = [];
        sites.forEach(s => {
            const d = window.SITE_DATA[s]; if (!d) { missing.push(s); return; }
            if (JSON.stringify(Object.keys(d.variants)) !== JSON.stringify(window.VARIANTS[s])) missing.push(s + ' variants');
            Object.entries(d.variants).forEach(([v, ws]) => { if (!ws.length) empty.push(s + ' / ' + v); });
        });
        const find = (s, v, w) => window.SITE_DATA[s].variants[v].find(x => x[0] === w);
        return {missing, empty,
            src: window.EWAR_SOURCES['Serpentis Sanctum'],
            serpScram: (window.WAVE_EWAR['Serpentis Sanctum']['Type 1'] || {}),
            rock5: find('Blood Haven', 'Rock Haven · Pirate Gate', 'Fifth')[1].map(r => r[0])};
    }""")
    assert res["missing"] == []
    assert res["empty"] == ["Serpentis Sanctum / Type 2 · wiki incomplete"]
    assert res["src"] == "https://wiki.eveuniversity.org/Serpentis_Sanctum"
    assert any("scram" in t for rows in res["serpScram"].values() for t in rows.values())


def test_site_picker_faction_filter_narrows_and_resets(page, test_app):
    page.click("#changeSite")
    cards = page.locator(".site-picker-section:not(.favorites-section) .site-picker-card")
    total = cards.count()
    assert total >= 32
    page.select_option("#siteFaction", label="Serpentis")
    assert cards.count() == 3
    expect(page.locator(".site-picker-card[data-picker-site='Angel Haven']")).to_have_count(0)
    page.fill("#siteSearch", "forsaken")
    assert cards.count() == 1
    page.click("#clearSiteSearch")
    assert cards.count() == total
    assert page.locator("#siteFaction").input_value() == ""


def test_site_picker_preselects_faction_from_character_region(page, test_app):
    """Region reported by the HUD picks the faction (wiki-named regions only); unknown regions keep All factions."""
    import json as _json

    def serve(region):
        def handler(route):
            resp = route.fetch()
            body = resp.json()
            body.setdefault("hud", {})["region_name"] = region
            route.fulfill(response=resp, body=_json.dumps(body), headers={**resp.headers, "content-type": "application/json"})
        return handler

    page.route("**/api/dashboard", serve("Venal"))
    page.click("#changeSite")
    expect(page.locator("#siteFaction")).to_have_value("Guristas")
    page.locator("#siteFaction").evaluate("e=>e.value")  # settled
    cards = page.locator(".site-picker-section:not(.favorites-section) .site-picker-card")
    assert cards.count() == 2
    page.click("#cancelSitePicker")
    page.unroute("**/api/dashboard")
    page.route("**/api/dashboard", serve("Pure Blind"))
    page.click("#changeSite")
    page.wait_for_timeout(500)
    assert page.locator("#siteFaction").input_value() == ""


# ---- BATCH_15: Statistics fits every width without any horizontal slider ---------------------------------
import pytest  # noqa: E402


@pytest.mark.parametrize("width", [375, 768, 1024, 1440])
def test_statistics_has_no_horizontal_overflow_and_period_buttons_fit(page, test_app, width):
    for anomaly, bounty in (("Angel Haven", 36_000_000), ("Angel Hub", 20_000_000)):
        seed_run(test_app, ships_json=own_ship_json(), bounty=bounty, anomaly=anomaly, minutes_ago=15)
    page.set_viewport_size({"width": width, "height": 900})
    goto_statistics(page, days=30)
    page.wait_for_timeout(500)
    assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
    sliders = page.evaluate("""() => [...document.querySelectorAll('.fit-site-section, .fit-site-section *')].filter(e => {
        const o = getComputedStyle(e).overflowX;
        return (o === 'auto' || o === 'scroll') && e.scrollWidth > e.clientWidth + 1;
    }).map(e => e.className)""")
    assert sliders == []
    for label in ("7 days", "30 days"):
        box = page.locator(".fit-site-section .progression-periods").get_by_text(label, exact=True).bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= width


def test_statistics_stacked_cards_have_one_group_divider_each(page, test_app):
    for anomaly in ("Angel Haven", "Angel Hub"):
        seed_run(test_app, ships_json=own_ship_json(), bounty=20_000_000, anomaly=anomaly, minutes_ago=15)
    page.set_viewport_size({"width": 375, "height": 900})
    goto_statistics(page, days=30)
    cells = page.locator(".fit-site-section tbody tr.site-group-start td")
    assert cells.count() >= 2
    assert all(w == "0px" for w in cells.evaluate_all("els => els.map(e => getComputedStyle(e).borderTopWidth)"))
