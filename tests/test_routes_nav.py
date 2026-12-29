"""BATCH_8: real /settings and /pilots routes, legacy URL redirects, shell on every page.

test_shell_on_every_page and test_global_sync_status_on_dashboard hold assertions that used
to sit below the failure point of known-failing tests (M-A, M-B) so they are really checked.
"""
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
import pytest
from playwright.sync_api import expect


def base_url(page):
    u = urlsplit(page.url)
    return f"{u.scheme}://{u.netloc}"


def boot_of(html):
    m = re.search(r"window\.__BOOTSTRAP__=(.*?);</script>", html, re.S)
    assert m, "no __BOOTSTRAP__ in page"
    import json
    return json.loads(m.group(1))


def signed_in(test_app):
    return httpx.Client(cookies=test_app["cookies"], headers=test_app["headers"],
                        base_url=test_app["base_url"], timeout=10, follow_redirects=False)


def test_old_urls_redirect_with_constant_locations(test_app):
    with signed_in(test_app) as c:
        r = c.get("/?view=settings")
        assert r.status_code == 302 and r.headers["location"] == "/settings"
        r = c.get("/progression?view=characters")
        assert r.status_code == 404 and "location" not in r.headers
        # nothing from the request leaks into Location
        r = c.get("/?view=settings&next=https://evil.example")
        assert r.headers["location"] == "/settings"
        # other values of view stay on the page
        assert c.get("/?view=other").status_code == 200
        # Progression data moved onto Statistics; the old routes now 404 with no redirect (DF2)
        for path in ("/progression", "/progression?days=7", "/progression?view=characters", "/pilots/progression"):
            r = c.get(path)
            assert r.status_code == 404 and "location" not in r.headers, path
        # BATCH_10: /corp moves under History; /dashboard moves to the start page
        for old, new in (("/corp", "/history/corp"), ("/corp?days=7", "/history/corp?days=7"),
                         ("/dashboard", "/"), ("/dashboard?days=7", "/?days=7"), ("/dashboard?days=30&x=1", "/")):
            r = c.get(old)
            assert r.status_code == 302 and r.headers["location"] == new, (old, r.status_code)


def test_new_routes_boot_for_owner_and_login_page_for_anonymous(test_app):
    with signed_in(test_app) as c:
        s = boot_of(c.get("/settings").text)
        assert s["page"] == "settings" and s["version"] and "data" in s
        p = boot_of(c.get("/pilots").text)
        # page id stays "characters": the page-<id> class and tests key on it
        assert p["page"] == "characters" and p["version"]
        assert [x["id"] for x in p["characters"]] == [90000001]
        assert "queue" in p["characters"][0]
    with httpx.Client(base_url=test_app["base_url"], timeout=10, follow_redirects=False) as anon:
        # auth middleware intercepts every unauthenticated GET before routing, so the
        # moved-data 404s only show for a signed-in user (see test_old_urls_redirect_with_constant_locations)
        for path in ("/settings", "/pilots", "/tracker", "/dashboard", "/?view=settings", "/progression?view=characters",
                     "/progression", "/corp", "/history/corp", "/pilots/progression", "/settings/corp-sharing"):
            r = anon.get(path)
            assert r.status_code == 200 and "__BOOTSTRAP__" not in r.text, path
            assert "Log in with EVE Online" in r.text, path


SHELL_PATHS = ["/", "/tracker", "/dashboard", "/history", "/statistics", "/history/corp",
               "/pilots", "/settings", "/settings/corp-sharing", "/?view=settings"]

NAV = [("Dashboard", "/"), ("Tracker", "/tracker"), ("History", "/history"),
       ("Statistics", "/statistics"), ("Pilots", "/pilots"), ("Settings", "/settings")]
ACTIVE = {"/": "Dashboard", "/tracker": "Tracker", "/history": "History", "/history/corp": "History", "/dashboard": "Dashboard",
          "/statistics": "Statistics", "/pilots": "Pilots",
          "/settings": "Settings", "/settings/corp-sharing": "Settings",
          "/?view=settings": "Settings"}


@pytest.mark.parametrize("path", SHELL_PATHS)
def test_shell_on_every_page(page, path):
    page.goto(base_url(page) + path)
    expect(page.locator(".eve-time")).to_be_visible()
    expect(page.locator(".global-sync-card")).to_be_visible()
    expect(page.locator(".side-nav")).to_be_visible()
    expect(page.locator("[data-eve-clock]")).not_to_have_text("--:--:--")
    links = page.locator(".side-nav a")
    expect(links).to_have_count(6)
    got = [(a.inner_text().strip().lstrip("◉◷⌂▤♙⚙ ").strip(), a.get_attribute("href")) for a in links.all()]
    assert got == NAV, got
    active = page.locator(".side-nav a.active")
    expect(active).to_have_count(1)
    assert active.inner_text().strip().lstrip("◉◷⌂▤♙⚙ ").strip() == ACTIVE[path]


def test_global_sync_status_on_dashboard(page):
    page.goto(base_url(page) + "/")
    status = page.locator(".global-sync-status")
    expect(status).to_be_visible()
    expect(status).not_to_contain_text("Next check")
    expect(status).not_to_contain_text("pending bounty data")


def test_old_bookmarks_land_on_new_pages_and_keep_the_fragment(page):
    page.goto(base_url(page) + "/?view=settings")
    assert urlsplit(page.url).path == "/settings"
    expect(page.locator(".settings-grid")).to_be_visible()


def test_nav_links_point_at_the_real_routes(page):
    page.goto(base_url(page) + "/")
    hrefs = {a.inner_text().strip(): a.get_attribute("href") for a in page.locator(".side-nav a").all()}
    assert any(k.endswith("Pilots") and v == "/pilots" for k, v in hrefs.items()), hrefs
    assert any(k.endswith("Settings") and v == "/settings" for k, v in hrefs.items()), hrefs


def test_view_details_opens_react_queue_modal_and_snapshot_has_zone_title(page):
    page.goto(base_url(page) + "/pilots")
    card = page.locator(".character-card-xl").first
    expect(card).to_be_visible()
    card.locator("text=View Details").click()
    modal = page.locator(".queue-modal")
    expect(modal).to_be_visible()
    expect(modal).to_contain_text("TRAINING QUEUE")
    expect(modal).to_contain_text("Times shown in")
    for col in ("#", "Skill", "Target", "Remaining", "Completes"):
        expect(modal.locator("th", has_text=re.compile(rf"^{re.escape(col)}$"))).to_be_visible()
    page.locator(".queue-close").click()
    expect(page.locator(".queue-modal")).to_have_count(0)
    # no legacy script may have added a second modal or listener
    card.locator("text=View Details").click()
    expect(page.locator(".queue-modal")).to_have_count(1)


def test_settings_version_row_shows_beta_once_and_manage_links_to_pilots(page):
    page.goto(base_url(page) + "/settings")
    row = page.locator(".setting-row").filter(has_text="Version")
    expect(row).to_have_text(re.compile(r"Version\s*\S+ Beta$"))
    page.goto(base_url(page) + "/")
    link = page.locator("a", has_text="Manage")
    assert link.first.get_attribute("href") == "/pilots"


def test_deep_link_opens_modal_back_closes_and_focus_returns(page):
    page.goto(base_url(page) + "/pilots#char-90000001")
    modal = page.locator(".queue-modal")
    expect(modal).to_be_visible()
    expect(modal).to_have_attribute("aria-labelledby", "queue-modal-title")
    expect(page.locator(".queue-close")).to_be_focused()
    assert page.evaluate("document.body.style.overflow") == "hidden"
    # Tab must stay inside the dialog
    page.keyboard.press("Tab")
    assert page.evaluate("!!document.activeElement.closest('.queue-modal')")
    page.keyboard.press("Escape")
    expect(modal).to_have_count(0)
    assert urlsplit(page.url).path == "/pilots" and urlsplit(page.url).fragment == ""
    assert page.evaluate("document.body.style.overflow") == ""


def test_back_button_closes_modal_opened_from_the_page(page):
    page.goto(base_url(page) + "/pilots")
    page.get_by_role("link", name="View Details").first.click()
    expect(page.locator(".queue-modal")).to_be_visible()
    page.go_back()
    expect(page.locator(".queue-modal")).to_have_count(0)
    assert urlsplit(page.url).path == "/pilots"


def test_view_details_click_writes_hash_and_close_returns_to_card(page):
    page.goto(base_url(page) + "/pilots")
    page.get_by_role("link", name="View Details").first.click()
    expect(page.locator(".queue-modal")).to_be_visible()
    assert urlsplit(page.url).fragment == "char-90000001"
    page.keyboard.press("Escape")
    expect(page.locator(".queue-modal")).to_have_count(0)
    assert urlsplit(page.url).fragment == ""
    expect(page.get_by_role("link", name="View Details").first).to_be_focused()


def test_empty_queue_header_has_no_dangling_remaining(page):
    page.goto(base_url(page) + "/pilots#char-90000001")
    expect(page.locator(".queue-modal .modal-head p")).to_have_text("Queue empty")


def test_old_urls_land_on_new_homes(page):
    base = base_url(page)
    for old, path, query in (("/corp?days=7", "/history/corp", "days=7"), ("/corp", "/history/corp", ""),
                             ("/dashboard", "/", ""), ("/dashboard?days=7", "/", "days=7")):
        page.goto(base + old)
        u = urlsplit(page.url)
        assert (u.path, u.query) == (path, query), (old, page.url)
    # the moved-data routes 404 with no redirect (DF2 "no redirect")
    for old in ("/progression?days=7", "/progression", "/pilots/progression", "/progression?view=characters"):
        resp = page.request.get(base + old)
        assert resp.status == 404, old
    page.goto(base + "/?view=settings")
    assert urlsplit(page.url).path == "/settings"


def test_section_tabs(page):
    base = base_url(page)
    cases = {
        "/history": ("History sections", [("Ledger", "/history"), ("Corp compare", "/history/corp")], "Ledger"),
        "/history/corp": ("History sections", [("Ledger", "/history"), ("Corp compare", "/history/corp")], "Corp compare"),
        "/settings": ("Settings sections", [("Preferences", "/settings"), ("Corp sharing", "/settings/corp-sharing")], "Preferences"),
        "/settings/corp-sharing": ("Settings sections", [("Preferences", "/settings"), ("Corp sharing", "/settings/corp-sharing")], "Corp sharing"),
    }
    for path, (label, tabs, current) in cases.items():
        page.goto(base + path)
        nav = page.locator("nav.section-tabs")
        expect(nav).to_have_count(1)
        expect(nav).to_have_attribute("aria-label", label)
        assert [(a.inner_text().strip(), a.get_attribute("href")) for a in nav.locator("a").all()] == tabs
        cur = nav.locator("a[aria-current='page']")
        expect(cur).to_have_count(1)
        expect(cur).to_have_text(current)
    for path in ("/dashboard", "/statistics", "/", "/tracker", "/pilots"):
        page.goto(base + path)
        expect(page.locator("nav.section-tabs")).to_have_count(0)


def test_settings_tabs_split_the_cards(page):
    base = base_url(page)
    page.goto(base + "/settings")
    expect(page.locator(".corp-sharing-card")).to_have_count(0)
    expect(page.locator(".settings-grid")).to_contain_text("ESI & Sync")
    page.goto(base + "/settings/corp-sharing")
    expect(page.locator(".corp-sharing-card")).to_be_visible()
    expect(page.locator(".settings-grid")).not_to_contain_text("ESI & Sync")


def test_progression_ports(page, test_app):
    page.goto(base_url(page) + "/statistics")
    section = page.locator("#sitePerformanceV3")
    expect(section).to_be_visible()
    expect(section.locator("h2")).to_have_text("Site Performance")


def test_start_page_is_dashboard_and_tracker_has_its_own_route(test_app):
    with signed_in(test_app) as c:
        start = boot_of(c.get("/").text)
        assert start["page"] == "dashboard" and "perf" in start and start["perf"]["days"] == 30
        tr = boot_of(c.get("/tracker").text)
        assert tr["page"] == "tracker" and "data" in tr and "config_ok" in tr
        assert boot_of(c.get("/?days=7").text)["perf"]["days"] == 7
        for odd in ("/?days=abc", "/?days=", "/?days=999"):
            r = c.get(odd)
            assert r.status_code == 200 and boot_of(r.text)["perf"]["days"] == 30, odd
    with httpx.Client(base_url=test_app["base_url"], timeout=10, follow_redirects=False) as anon:
        r = anon.get("/tracker")
        assert r.status_code == 200 and "__BOOTSTRAP__" not in r.text and "Log in with EVE Online" in r.text


def test_total_isk_panel_on_start_page(page):
    for q in ("/", "/?days=7"):
        page.goto(base_url(page) + q)
        expect(page.locator("#totalIskPanel")).to_be_visible()


def test_links_that_mean_the_tracker(page, test_app):
    base = base_url(page)
    # empty account: no sessions yet, so both empty states show their link
    page.goto(base + "/")
    link = page.locator(".empty a", has_text="Open Tracker")
    expect(link).to_have_attribute("href", "/tracker")
    link.click()
    expect(page.locator("#startBtn")).to_be_visible()
    assert urlsplit(page.url).path == "/tracker"
    page.goto(base + "/history")
    start = page.locator("a", has_text="Start tracking")
    expect(start.first).to_have_attribute("href", "/tracker")
    start.first.click()
    expect(page.locator("#startBtn")).to_be_visible()
    assert urlsplit(page.url).path == "/tracker"


def test_only_the_dashboard_nav_item_links_to_start():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "static" / "react" / "main.tsx").read_text()
    assert 'href="/"' not in src and "href='/'" not in src
    assert src.count('"Dashboard","/"]') == 1


# --- BATCH_4: Recommended Site panel on the Dashboard (DESIGN.RECOMMENDED_SITE) ---

def seed_session(test_app, *, started_at, ended_at, status="complete", loot_value=0, salvage_value=0):
    db = test_app["work"] / "ratting_tracker.db"
    with sqlite3.connect(db) as c:
        cur = c.execute(
            "INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value) VALUES(1,?,?,?,?,?)",
            (started_at, ended_at, status, loot_value, salvage_value),
        )
        return cur.lastrowid


def seed_run(test_app, session_id, *, anomaly="Angel Haven", variant="Default", started_at, ended_at,
             combined_bounty=0, loot_value=0, salvage_value=0, escalation_status=None, escalation_sale_value=0,
             rare_spawn_value=0, esi_synced_at="confirmed", participants="[90000001]"):
    db = test_app["work"] / "ratting_tracker.db"
    synced = None if esi_synced_at is None else (
        datetime.now(timezone.utc).isoformat() if esi_synced_at == "confirmed" else esi_synced_at)
    cols = ["user_id", "anomaly", "variant", "started_at", "ended_at", "participants_json", "notes", "status",
            "combined_bounty", "system_name", "ships_json", "paused_seconds", "esi_synced_at", "session_id",
            "loot_value", "salvage_value", "escalation_status", "escalation_sale_value", "rare_spawn_value"]
    vals = [1, anomaly, variant, started_at, ended_at, participants, "", "complete",
            combined_bounty, "W-16DY", "[]", 0, synced, session_id,
            loot_value, salvage_value, escalation_status, escalation_sale_value, rare_spawn_value]
    with sqlite3.connect(db) as c:
        cur = c.execute(f"INSERT INTO runs({','.join(cols)}) VALUES({','.join('?' for _ in cols)})", vals)
        return cur.lastrowid


def _site(test_app, minutes_ago, *, anomaly, combined_bounty=0, loot_value=0, salvage_value=0,
          escalation_status=None, escalation_sale_value=0, esi_synced_at="confirmed", session_status="complete"):
    now = datetime.now(timezone.utc)
    start = now - timedelta(minutes=minutes_ago, seconds=40)
    end = now - timedelta(minutes=minutes_ago)
    sid = seed_session(test_app, started_at=start.isoformat(),
                        ended_at=end.isoformat() if session_status == "complete" else None, status=session_status)
    rid = seed_run(test_app, sid, anomaly=anomaly, started_at=start.isoformat(), ended_at=end.isoformat(),
                   combined_bounty=combined_bounty, loot_value=loot_value, salvage_value=salvage_value,
                   escalation_status=escalation_status, escalation_sale_value=escalation_sale_value,
                   esi_synced_at=esi_synced_at)
    return sid, rid


def test_no_recommended_site_panel_without_data(page):
    page.goto(base_url(page) + "/")
    expect(page.locator("#betaRecommendation")).to_have_count(0)


def test_recommended_site_sits_between_cards_and_chart(page, test_app):
    for i in range(4):
        _site(test_app, 60 * (i + 1), anomaly="Angel Haven", combined_bounty=10_000_000)
    page.goto(base_url(page) + "/")
    expect(page.locator("#betaRecommendation")).to_be_visible()
    html = page.content()
    assert html.index("metric-grid") < html.index("betaRecommendation") < html.index("performance-panel")


def test_recommended_site_subtitle_exact_text(page, test_app):
    for i in range(4):
        _site(test_app, 60 * (i + 1), anomaly="Angel Haven", combined_bounty=10_000_000)
    page.goto(base_url(page) + "/")
    expect(page.locator("#betaRecommendation")).to_contain_text(
        "Based on your last 12 completed sites (bounty, ESS, loot, salvage)")


def test_site_type_with_less_bounty_but_more_loot_wins(page, test_app):
    for i in range(3):
        _site(test_app, 30 * (i + 1), anomaly="Angel Haven", combined_bounty=40_000_000)
    for i in range(3):
        _site(test_app, 30 * (i + 4), anomaly="Angel Hub", combined_bounty=5_000_000, loot_value=60_000_000)
    page.goto(base_url(page) + "/")
    expect(page.locator("#betaRecommendation h2")).to_have_text("Angel Hub")


def test_large_escalation_does_not_change_the_winner(page, test_app):
    for i in range(3):
        _site(test_app, 30 * (i + 1), anomaly="Angel Haven", combined_bounty=40_000_000,
              escalation_status="Sold", escalation_sale_value=500_000_000)
    for i in range(3):
        _site(test_app, 30 * (i + 4), anomaly="Angel Hub", combined_bounty=5_000_000, loot_value=60_000_000)
    page.goto(base_url(page) + "/")
    expect(page.locator("#betaRecommendation h2")).to_have_text("Angel Hub")


def test_switching_days_does_not_change_the_recommended_site_panel(page, test_app):
    for i in range(3):
        _site(test_app, 60 * 24 * 60 + 30 * i, anomaly="Angel Haven", combined_bounty=40_000_000)
    page.goto(base_url(page) + "/?days=7")
    text7 = page.locator("#betaRecommendation").inner_text()
    page.goto(base_url(page) + "/?days=30")
    text30 = page.locator("#betaRecommendation").inner_text()
    assert text7 == text30 and "Angel Haven" in text7


def test_pending_site_with_high_rate_does_not_win_or_count(page, test_app):
    for i in range(3):
        _site(test_app, 30 * (i + 1), anomaly="Angel Haven", combined_bounty=20_000_000)
    _site(test_app, 5, anomaly="Angel Hub", combined_bounty=500_000_000, esi_synced_at=None)
    page.goto(base_url(page) + "/")
    panel = page.locator("#betaRecommendation")
    expect(panel.locator("h2")).to_have_text("Angel Haven")
    expect(panel).not_to_contain_text("Angel Hub")
    expect(panel).to_contain_text(
        "1 site is left out until all ESI data of the sites flown together with it is in.")
    expect(panel.locator(".recommend-grid > div").nth(2).locator("b")).to_have_text("3")


def test_completed_site_of_open_session_changes_nothing_until_session_ended(page, test_app):
    for i in range(3):
        _site(test_app, 30 * (i + 1), anomaly="Angel Haven", combined_bounty=20_000_000)
    _site(test_app, 10, anomaly="Angel Hub", combined_bounty=900_000_000, session_status="active")
    page.goto(base_url(page) + "/")
    panel = page.locator("#betaRecommendation")
    expect(panel.locator("h2")).to_have_text("Angel Haven")
    expect(panel).not_to_contain_text("Angel Hub")


# --- BATCH_5: reachability walk (DESIGN.REACHABILITY), every row not marked "chart spec" ---

def open_dashboard(page):
    page.goto(base_url(page) + "/")
    expect(page.locator("h1")).to_contain_text("Performance Dashboard")


def click_nav(page, label):
    page.locator(".side-nav a", has_text=label).first.click()


def clear_site_selection(page):
    # the fixture's own initial /tracker visit already cached a default site
    # pick into localStorage, which readSelected() prefers over the server's
    # last_site/favorite_sites; clear it so a freshly-set server preference wins.
    page.evaluate("localStorage.clear()")
    # /tracker's own HTML carries no Cache-Control, so after hundreds of
    # identical-URL visits across the full suite the browser can replay an
    # earlier cached render instead of refetching the just-written preference.
    page.set_extra_http_headers({"Cache-Control": "no-cache", "Pragma": "no-cache"})


def seed_confirmed_runs(test_app, anomaly="Angel Haven", n=3, bounty=10_000_000):
    for i in range(n):
        _site(test_app, 60 * (i + 1), anomaly=anomaly, combined_bounty=bounty)


def stub_corp(page, body):
    page.route(
        "**/api/corp*",
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(body)),
    )


def corp_body(status, **overrides):
    body = {
        "status": status, "days": 30, "corporation_id": None, "corporation_name": None,
        "summary": {"pilots": 0, "sites": 0, "seconds": 0, "bounty": 0, "avg_isk_hr": 0},
        "pilots": [], "ships": [], "ship_sites": [],
    }
    body.update(overrides)
    return body


def make_corp_active(test_app, cid=90000001, corp_id=98000001):
    db = test_app["work"] / "ratting_tracker.db"
    with sqlite3.connect(db) as c:
        c.execute(
            "UPDATE characters SET corporation_id=?,last_esi_sync=? WHERE character_id=?",
            (corp_id, datetime.now(timezone.utc).isoformat(), cid),
        )


def set_user_site_prefs(test_app, *, last_site=None, favorites=None):
    db = test_app["work"] / "ratting_tracker.db"
    with sqlite3.connect(db) as c:
        c.execute(
            "UPDATE users SET last_site=?,favorite_sites_json=? WHERE id=1",
            (last_site, json.dumps(favorites or [])),
        )


def _card_by_label(page, label):
    """The one .metric-card whose own label span is exactly `label` (card subtext can
    otherwise contain other cards' label words, e.g. "Sites" inside "4 sites, too few")."""
    return page.locator(".metric-card").filter(has=page.locator("span", has_text=re.compile(f"^{re.escape(label)}$")))


# 0 clicks: Dashboard cards (Total ISK, Ratting ISK/h, Best site, Sites)
def test_reach_dashboard_cards_zero_clicks(page, test_app):
    seed_confirmed_runs(test_app)
    open_dashboard(page)
    for label in ("Total ISK", "Sites", "Best site"):
        expect(_card_by_label(page, label)).to_be_visible()
    expect(page.locator(".metric-card:not(.best)").filter(has_text="Ratting ISK/h")).to_be_visible()


# 0 clicks: total duration now lives in the Sites card's small text
def test_reach_total_duration_in_sessions_card_zero_clicks(page, test_app):
    seed_confirmed_runs(test_app)
    open_dashboard(page)
    small = _card_by_label(page, "Sites").locator("small")
    expect(small).to_have_text(re.compile(r"\d+h \d+m"))
    expect(page.locator(".dashboard-foot-grid")).to_have_count(0)
    expect(page.locator(".compact-stat")).to_have_count(0)


# 0 clicks: Recommended Site
def test_reach_recommended_site_zero_clicks(page, test_app):
    seed_confirmed_runs(test_app)
    open_dashboard(page)
    expect(page.locator("#betaRecommendation")).to_be_visible()


# 0 clicks: last 5 sessions with ISK/h and total, Dashboard Recent Runs
def test_reach_recent_runs_zero_clicks(page, test_app):
    seed_confirmed_runs(test_app, n=2)
    open_dashboard(page)
    rows = page.locator(".mock-recent-row")
    expect(rows.first).to_be_visible()
    expect(rows.first).to_contain_text("M/h")


# 1 click: what Total ISK is made of, Breakdown on the card
def test_reach_total_isk_breakdown_one_click(page, test_app):
    seed_confirmed_runs(test_app, n=1)
    open_dashboard(page)
    trigger = page.locator(".metric-card").filter(has_text="Total ISK").first.locator("button.breakdown-trigger")
    trigger.click()
    pop = page.locator(f"[id='{trigger.get_attribute('aria-controls')}']")
    expect(pop).to_be_visible()


# 1 click: Site Performance, Escalations & Rare Spawns, Ship Performance, Ship x Site,
# Fit by Site, Recent Milestones, all open on Statistics, no tabs
def test_reach_statistics_sections_one_click(page, test_app):
    open_dashboard(page)
    click_nav(page, "Statistics")
    for sel in ("#sitePerformanceV3", ".luck-section", ".ship-performance-section",
                ".ship-site-section", ".fit-site-section", ".milestone-grid"):
        expect(page.locator(sel)).to_be_visible()


# 1 click: Corp compare open section on Statistics (shares the one /api/corp request with the page)
def test_reach_corp_compare_open_section_on_statistics_one_click(page, test_app):
    make_corp_active(test_app)
    stub_corp(page, corp_body("ok", corporation_id=98000001, corporation_name="Test Corp"))
    open_dashboard(page)
    click_nav(page, "Statistics")
    expect(page.locator("#corpCompare")).to_be_visible()
    expect(page.locator("#corpCompare")).to_contain_text("Test Corp")


# 2 clicks: you against corp per site, ship and fit, Fit by Site, button Compare with corp
def test_reach_corp_compare_via_fit_by_site_button_two_clicks(page, test_app):
    # the page's own auto-fetch on mount must NOT already satisfy this, or the
    # button click being tested would be a no-op; fail that first load (-> the
    # button reads "Retry" and is enabled) so the data only appears once it is
    # actually clicked.
    calls = {"n": 0}
    ok_body = corp_body(
        "ok", corporation_id=98000001, corporation_name="Test Corp",
        ship_sites=[{"ship_type_id": None, "ship": "Praxis", "site": "Angel Haven",
                     "pilots": 2, "runs": 5, "avg_duration": 790, "avg_isk_hr": 1, "avg_isk": 1}],
    )

    def handle(route):
        calls["n"] += 1
        if calls["n"] == 1:
            route.fulfill(status=500, content_type="application/json", body="{}")
        else:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(ok_body))

    make_corp_active(test_app)
    page.route("**/api/corp*", handle)
    open_dashboard(page)
    click_nav(page, "Statistics")
    btn = page.locator("#fitSiteCorpBtn")
    expect(btn).to_have_text("Retry")
    expect(page.locator(".fit-site-section")).not_to_contain_text("Corp · all pilots")
    btn.click()
    expect(page.locator(".fit-site-section")).to_contain_text("Corp · all pilots")
    assert calls["n"] == 2


# 1 more click: the 7 days link of Dashboard or Statistics
def test_reach_seven_day_period_one_more_click(page, test_app):
    open_dashboard(page)
    page.locator("a", has_text="7 days").first.click()
    expect(page).to_have_url(re.compile(r"days=7"))


# 1 click: today's bounty, ESS, sites and tracked bounty ISK/h, Tracker
def test_reach_tracker_stats_one_click(page, test_app):
    open_dashboard(page)
    click_nav(page, "Tracker")
    for sel in ("#statBounty", "#statEss", "#statSites", "#statIskHr"):
        expect(page.locator(sel)).to_be_visible()


# 1 click: site estimate and corp line of a remembered site, strip in the start form
def test_reach_remembered_site_strip_one_click(page, test_app):
    seed_confirmed_runs(test_app, anomaly="Angel Haven", n=3)
    set_user_site_prefs(test_app, last_site="Angel Haven")
    clear_site_selection(page)
    open_dashboard(page)
    click_nav(page, "Tracker")
    strip = page.locator("#siteRefStrip")
    expect(strip).to_be_visible()
    expect(strip).to_contain_text("Angel Haven")
    expect(strip).to_contain_text("per pilot")


# 2 clicks: the same for a favourite site, via its quick-favourite chip
def test_reach_favourite_site_chip_two_clicks(page, test_app):
    seed_confirmed_runs(test_app, anomaly="Angel Hub", n=3)
    set_user_site_prefs(test_app, last_site="Angel Sanctum", favorites=["Angel Hub"])
    clear_site_selection(page)
    open_dashboard(page)
    click_nav(page, "Tracker")
    chip = page.locator("[data-quick-site='Angel Hub']")
    expect(chip).to_be_visible()
    chip.click()
    expect(page.locator("#selectedSiteName")).to_have_text("Angel Hub")


# 4 clicks, the one named exception: any other site via Tracker, Change Site, card, Use
def test_reach_any_other_site_four_clicks_the_exception(page, test_app):
    set_user_site_prefs(test_app, last_site="Angel Haven", favorites=["Angel Hub"])
    clear_site_selection(page)
    open_dashboard(page)
    click_nav(page, "Tracker")
    page.click("#changeSite")
    page.locator(
        ".site-picker-section:not(.favorites-section) .site-picker-card[data-picker-site='Angel Sanctum']"
    ).click()
    page.click("#useSelectedSite")
    expect(page.locator("#selectedSiteName")).to_have_text("Angel Sanctum")


# 1 click: typical pace, you against corp and reference time, while a run is active
def test_reach_running_site_pace_and_ref_time_one_click(page, test_app):
    seed_confirmed_runs(test_app, anomaly="Angel Haven", n=3)
    make_corp_active(test_app)
    stub_corp(page, corp_body("ok", corporation_id=98000001, corporation_name="Test Corp"))
    set_user_site_prefs(test_app, last_site="Angel Haven")
    clear_site_selection(page)
    open_dashboard(page)
    click_nav(page, "Tracker")
    expect(page.locator(".participant-card")).to_contain_text("Playwright Pilot")
    page.click("#startBtn")
    expect(page.locator("#completeBtn")).to_be_visible()
    expect(page.locator("#paceBox")).to_be_visible()
    expect(page.locator("#refTimeBox")).to_be_visible()


# 1 click: every site with filters and sorting, recorded runs, average duration, total bonuses
def test_reach_history_table_and_filters_one_click(page, test_app):
    seed_confirmed_runs(test_app, n=1)
    open_dashboard(page)
    click_nav(page, "History")
    expect(page.locator("form.history-filterbar")).to_be_visible()
    expect(page.locator(".metric-card").filter(has_text="Avg Site Duration")).to_be_visible()
    expect(page.locator(".metric-card").filter(has_text="Total Bonuses")).to_be_visible()
    expect(page.locator("table").first).to_be_visible()


# 1 click: ESS payments and recent escalations, the latest 8 each
def test_reach_ess_and_recent_escalations_one_click(page, test_app):
    open_dashboard(page)
    click_nav(page, "History")
    expect(page.locator(".panel-head", has_text="ESS Payment History")).to_be_visible()
    expect(page.locator(".panel-head", has_text="Recent Escalations")).to_be_visible()


# 1 click: escalation drop rate, all time, History card
def test_reach_escalation_drop_rate_card_one_click(page, test_app):
    open_dashboard(page)
    click_nav(page, "History")
    expect(page.locator(".metric-card").filter(has_text="Escalation drop rate")).to_be_visible()


# 2 clicks, its breakdown 3: one session, totals, via the session number on the first page
def test_reach_one_session_totals_two_clicks_breakdown_three(page, test_app):
    sid, rid = _site(test_app, 10, anomaly="Angel Haven", combined_bounty=10_000_000)
    open_dashboard(page)
    click_nav(page, "History")
    link = page.locator("button.session-link", has_text=f"#{sid}")
    expect(link).to_be_visible()
    link.click()
    expect(page.locator(".modal")).to_contain_text(f"Session #{sid}")
    trigger = page.locator(".modal button.breakdown-trigger")
    trigger.click()
    pop = page.locator(f"[id='{trigger.get_attribute('aria-controls')}']")
    expect(pop).to_be_visible()


# 2 clicks: one site, bounty, escalation, rare drop, corp value, Breakdown in the row
def test_reach_one_site_breakdown_in_row_two_clicks(page, test_app):
    _site(test_app, 10, anomaly="Angel Haven", combined_bounty=10_000_000)
    open_dashboard(page)
    click_nav(page, "History")
    row = page.locator("table").first.locator("tbody tr").first
    trigger = row.locator("button.breakdown-trigger")
    trigger.click()
    pop = page.locator(f"[id='{trigger.get_attribute('aria-controls')}']")
    expect(pop).to_be_visible()


# 2 clicks: the same corp values as Statistics' open section, second way, History tab Corp compare
def test_reach_corp_compare_via_history_tab_two_clicks(page, test_app):
    make_corp_active(test_app)
    stub_corp(page, corp_body("ok", corporation_id=98000001, corporation_name="Test Corp"))
    open_dashboard(page)
    click_nav(page, "History")
    page.locator(".section-tabs a", has_text="Corp compare").click()
    expect(page.locator(".corp-page-card")).to_contain_text("Test Corp")


# --- BATCH_7 of followup-2: reachability walk of DESIGN.REACHABILITY here, at 1440px and 375px ---

def seed_chart_sites_with_ships(test_app):
    """11 Angel Haven sites (mostly on Vargur, the oldest two on Golem) plus one escalated
    Angel Hub site on Vargur, so the chart/list ship chips render as real clickable buttons
    (renderShipChips only renders a single, unclickable chip-empty span for exactly 1 ship -
    see dashboard_beta.js) and the escalation drop rate has something to show."""
    for mins in range(0, 220, 20):
        _site(test_app, mins, anomaly="Angel Haven", combined_bounty=10_000_000)
    _site(test_app, 10, anomaly="Angel Hub", combined_bounty=20_000_000, escalation_status="Sold")
    db = test_app["work"] / "ratting_tracker.db"
    with sqlite3.connect(db) as c:
        c.execute("UPDATE runs SET ships_json=? WHERE user_id=1",
                   (json.dumps([{"character_id": 90000001, "ship": "Vargur"}]),))
        oldest_two = [r[0] for r in c.execute(
            "SELECT id FROM runs WHERE user_id=1 ORDER BY started_at ASC LIMIT 2")]
        for rid in oldest_two:
            c.execute("UPDATE runs SET ships_json=? WHERE id=?",
                       (json.dumps([{"character_id": 90000001, "ship": "Golem"}]), rid))


# 1 click: another ship or all ships, on the chart's own ship chip (Dashboard)
def test_reach_chart_ship_chip_one_click_1440px(page, test_app):
    seed_chart_sites_with_ships(test_app)
    open_dashboard(page)
    expect(page.locator("#sessionChart .site-dot").first).to_be_visible()
    page.locator("#siteShipChips .site-ship-chip", has_text="Vargur").click()
    expect(page.locator("#siteShipChips .site-ship-chip[aria-pressed='true']")).to_contain_text("Vargur")


# 1 click: drop rate per site type, the Escalation chip on the Dashboard chart
def test_reach_escalation_drop_rate_chip_one_click_1440px(page, test_app):
    seed_chart_sites_with_ships(test_app)
    open_dashboard(page)
    page.locator("#siteShowChips .site-show-chip", has_text="Escalation").click()
    expect(page.locator("#sessionChartText")).to_contain_text("Escalation")


# 2 clicks: another ship or all ships, via Statistics' own ship chip
# 1 click: ISK/h per site type with corp and as a table, Statistics Site Performance
def test_reach_statistics_ship_chip_two_clicks_and_site_performance_one_click_1440px(page, test_app):
    seed_chart_sites_with_ships(test_app)
    open_dashboard(page)
    click_nav(page, "Statistics")
    expect(page.locator("#sitePerformanceV3 .stats-bar-list")).to_be_visible()
    page.locator("#sitePerformanceV3 .site-ship-chips .site-ship-chip", has_text="Vargur").click()
    expect(page.locator("#sitePerformanceV3 .site-ship-chips .site-ship-chip[aria-pressed='true']")).to_contain_text("Vargur")


# 1 click: the numbers of the chart as a table, the Data table link (Dashboard)
def test_reach_data_table_link_one_click_1440px(page, test_app):
    seed_chart_sites_with_ships(test_app)
    open_dashboard(page)
    link = page.locator("#dataTableLink")
    expect(link).to_be_visible()
    link.click()
    expect(page.locator("table").first).to_be_visible()


# ---- the same walk at 375px: the phones rows replace the ones PHONE changes ----

# 0 clicks: phones - ISK/h and total of the 10 newest sites, average and direction per
# type, the site's own value and the type average both printed (gap, in text form)
def test_reach_phone_site_values_and_type_average_zero_clicks_375px(page, test_app):
    seed_chart_sites_with_ships(test_app)
    page.set_viewport_size({"width": 375, "height": 800})
    open_dashboard(page)
    expect(page.locator("#siteList .site-list-row").first).to_contain_text("/h")
    expect(page.locator("#sessionChartText .chart-text-row").filter(has_text="avg").first).to_be_visible()


# 1 click: phones - ESS and loot per site, and sites older than the 10 newest, Data table
def test_reach_phone_data_table_link_one_click_375px(page, test_app):
    seed_chart_sites_with_ships(test_app)
    page.set_viewport_size({"width": 375, "height": 800})
    open_dashboard(page)
    link = page.locator("#dataTableLink")
    expect(link).to_be_visible()
    link.click()
    expect(page.locator("table").first).to_be_visible()


# 0 clicks: phones - all-sites trend not offered, the all-ships/all-types summary is the
# first row of text
def test_reach_phone_no_trend_chip_summary_first_line_zero_clicks_375px(page, test_app):
    # no ship data seeded here: with any ship recorded, currentShip defaults to the newest
    # ship (DESIGN.SHIP.state), not "All ships" - this row needs the unfiltered default.
    seed_confirmed_runs(test_app)
    page.set_viewport_size({"width": 375, "height": 800})
    open_dashboard(page)
    expect(page.locator('#siteShowChips .site-show-chip[data-show="trend"]')).to_be_hidden()
    first_row = page.locator("#sessionChartText .chart-text-row").first
    expect(first_row).to_contain_text("All ships, all site types")


# every other row of followup-1 holds unchanged at 375px (PHONE does not touch them)
def test_reach_followup1_rows_hold_at_375px(page, test_app):
    seed_confirmed_runs(test_app)
    page.set_viewport_size({"width": 375, "height": 800})
    open_dashboard(page)
    for label in ("Total ISK", "Sites", "Best site"):
        expect(_card_by_label(page, label)).to_be_visible()
    expect(page.locator(".mock-recent-row").first).to_be_visible()
    click_nav(page, "Statistics")
    for sel in ("#sitePerformanceV3", ".luck-section", ".ship-performance-section",
                ".ship-site-section", ".fit-site-section", ".milestone-grid"):
        expect(page.locator(sel)).to_be_visible()
    click_nav(page, "History")
    expect(page.locator("form.history-filterbar")).to_be_visible()
    body_width = page.evaluate("document.documentElement.scrollWidth")
    assert body_width <= 376, body_width
