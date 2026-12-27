"""BATCH_8: real /settings and /pilots routes, legacy URL redirects, shell on every page.

test_shell_on_every_page and test_global_sync_status_on_dashboard hold assertions that used
to sit below the failure point of known-failing tests (M-A, M-B) so they are really checked.
"""
import re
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
        assert r.status_code == 302 and r.headers["location"] == "/pilots"
        # nothing from the request leaks into Location
        r = c.get("/?view=settings&next=https://evil.example")
        assert r.headers["location"] == "/settings"
        # other values of view stay on the page
        assert c.get("/?view=other").status_code == 200
        # BATCH_10: /progression and /corp move under their sections; ?days=7 is the only query kept
        for old, new in (("/progression", "/pilots/progression"), ("/progression?days=7", "/pilots/progression?days=7"),
                         ("/progression?days=30&x=1", "/pilots/progression"), ("/corp", "/history/corp"),
                         ("/corp?days=7", "/history/corp?days=7"),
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
        for path in ("/settings", "/pilots", "/tracker", "/dashboard", "/?view=settings", "/progression?view=characters", "/progression", "/corp",
                     "/history/corp", "/pilots/progression", "/settings/corp-sharing"):
            r = anon.get(path)
            assert r.status_code == 200 and "__BOOTSTRAP__" not in r.text, path
            assert "Log in with EVE Online" in r.text, path


SHELL_PATHS = ["/", "/tracker", "/dashboard", "/history", "/statistics", "/history/corp", "/pilots/progression",
               "/pilots", "/settings", "/settings/corp-sharing", "/progression?view=characters", "/?view=settings"]

NAV = [("Dashboard", "/"), ("Tracker", "/tracker"), ("History", "/history"),
       ("Statistics", "/statistics"), ("Pilots", "/pilots"), ("Settings", "/settings")]
ACTIVE = {"/": "Dashboard", "/tracker": "Tracker", "/history": "History", "/history/corp": "History", "/dashboard": "Dashboard",
          "/statistics": "Statistics", "/pilots": "Pilots", "/pilots/progression": "Pilots",
          "/settings": "Settings", "/settings/corp-sharing": "Settings",
          "/progression?view=characters": "Pilots", "/?view=settings": "Settings"}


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
    page.goto(base_url(page) + "/progression?view=characters#char-90000001")
    assert urlsplit(page.url).path == "/pilots" and urlsplit(page.url).fragment == "char-90000001"
    expect(page.locator("#char-90000001")).to_be_visible()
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
    for old, path, query in (("/corp?days=7", "/history/corp", "days=7"), ("/progression?days=7", "/pilots/progression", "days=7"),
                             ("/progression", "/pilots/progression", ""), ("/corp", "/history/corp", ""),
                             ("/dashboard", "/", ""), ("/dashboard?days=7", "/", "days=7")):
        page.goto(base + old)
        u = urlsplit(page.url)
        assert (u.path, u.query) == (path, query), (old, page.url)
    page.goto(base + "/progression?view=characters#char-90000001")
    assert urlsplit(page.url).path == "/pilots" and urlsplit(page.url).fragment == "char-90000001"
    page.goto(base + "/?view=settings")
    assert urlsplit(page.url).path == "/settings"


def test_section_tabs(page):
    base = base_url(page)
    cases = {
        "/history": ("History sections", [("Ledger", "/history"), ("Corp compare", "/history/corp")], "Ledger"),
        "/history/corp": ("History sections", [("Ledger", "/history"), ("Corp compare", "/history/corp")], "Corp compare"),
        "/pilots": ("Pilots sections", [("Characters", "/pilots"), ("Progression", "/pilots/progression")], "Characters"),
        "/pilots/progression": ("Pilots sections", [("Characters", "/pilots"), ("Progression", "/pilots/progression")], "Progression"),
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
    for path in ("/dashboard", "/statistics", "/", "/tracker"):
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
    page.goto(base_url(page) + "/pilots/progression")
    expect(page.locator(".progression-metrics .metric-card span").first).to_have_text("Recent Bounty ISK/h")
    page.wait_for_timeout(600)
    n = page.locator("#betaRecommendation").count()
    recent = page.evaluate("() => fetch('/api/dashboard').then(r => r.json()).then(d => (d.recent || []).filter(r => r.isk_hr && r.duration_seconds).length)")
    assert (n == 1) == (recent > 0), (n, recent)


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
