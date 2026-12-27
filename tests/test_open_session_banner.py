"""BATCH_4 (ux-trust-numbers-followup-1): open-session banner on the Dashboard start page.

Boot-data tests run on SQLite and Postgres (fixtures from test_run_loot); the UI tests drive the
shared subprocess app and clean up every session row they create.
"""
import sqlite3
from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect
from test_run_loot import boot_of, client, insert_row, isolated, seed_run  # noqa: F401  (fixtures)

MIN = 1_000_000


def new_session(app, *, started_ago_h=2):
    return insert_row(app, "INSERT INTO sessions(user_id,started_at,status) VALUES(?,?,?)",
                      (1, app.iso(app.utcnow() - timedelta(hours=started_ago_h)), "active"))


def set_run_loot(app, rid, loot, salvage):
    with app.db() as c:
        c.execute("UPDATE runs SET loot_value=?,salvage_value=? WHERE id=?", (loot, salvage, rid))


def active_run(app, sid, *, paused=False, variant="Rock Haven"):
    now = app.iso(app.utcnow())
    return insert_row(app, "INSERT INTO runs(user_id,anomaly,variant,started_at,participants_json,status,system_name,ships_json,session_id,paused_at) "
                           "VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (1, "Angel Haven", variant, now, "[1001]", "active", "W-16DY", "[]", sid, now if paused else None))


def open_session_of(client):
    return boot_of(client.get("/"))["open_session"]


def test_no_open_session_is_null(isolated, client):
    assert open_session_of(client) is None
    seed_run(isolated, None)  # a site without a session is not an open session
    assert open_session_of(client) is None


def test_boot_matches_the_seeded_session_and_api(isolated, client):
    sid = new_session(isolated)
    r1 = seed_run(isolated, sid)
    r2 = seed_run(isolated, sid)
    set_run_loot(isolated, r1, 3 * MIN, 1 * MIN)
    set_run_loot(isolated, r2, 2 * MIN, 0)
    o = open_session_of(client)
    api = client.get("/api/dashboard").json()["session"]
    assert o["id"] == sid == api["id"]
    assert o["sites"] == 2 == api["sites"]
    assert o["run_loot"] == 5 * MIN == api["run_loot"] and o["run_salvage"] == 1 * MIN == api["run_salvage"]
    assert o["started_at"] and o["active"] is None and o["open_count"] == 1


def test_active_site_and_pause_state(isolated, client):
    sid = new_session(isolated)
    rid = active_run(isolated, sid)
    o = open_session_of(client)
    assert o["active"] == {"anomaly": "Angel Haven", "variant": "Rock Haven", "is_paused": False}
    assert o["sites"] == 0
    with isolated.db() as c:
        c.execute("UPDATE runs SET paused_at=? WHERE id=?", (isolated.iso(isolated.utcnow()), rid))
    assert open_session_of(client)["active"]["is_paused"] is True


def test_several_open_sessions_describe_the_newest(isolated, client):
    old = new_session(isolated, started_ago_h=144)
    mid = new_session(isolated, started_ago_h=48)
    new = new_session(isolated, started_ago_h=1)
    o = open_session_of(client)
    assert o["id"] == new and o["open_count"] == 3
    assert client.post("/api/session/end", json={"session_id": new, "loot_value": 7}).status_code == 200
    o = open_session_of(client)
    assert o["id"] == mid and o["open_count"] == 2
    assert client.post("/api/session/end", json={"session_id": mid}).status_code == 200
    o = open_session_of(client)
    assert o["id"] == old and o["open_count"] == 1
    assert client.post("/api/session/end", json={"session_id": old}).status_code == 200
    assert open_session_of(client) is None


# ---------------------------------------------------------------- UI (shared subprocess app)

def db_of(test_app):
    return sqlite3.connect(test_app["work"] / "ratting_tracker.db")


@pytest.fixture()
def sessions(test_app):
    """Start from no open session (closes every open row in the shared app DB, on purpose: open_count must start at 0); delete what the test created and close whatever it left open."""
    created = []

    def add(hours_ago=2, completed_sites=0, running=False, paused=False):
        with db_of(test_app) as c:
            start = f"datetime('now','-{hours_ago} hours')"
            sid = c.execute(f"INSERT INTO sessions(user_id,started_at,status) VALUES(1,strftime('%Y-%m-%dT%H:%M:%S+00:00',{start}),'active')").lastrowid
            for i in range(completed_sites):
                c.execute("INSERT INTO runs(user_id,anomaly,started_at,ended_at,participants_json,status,combined_bounty,system_name,ships_json,session_id) "
                          "VALUES(1,'Angel Haven',strftime('%Y-%m-%dT%H:%M:%S+00:00','now','-3 hours'),strftime('%Y-%m-%dT%H:%M:%S+00:00','now','-170 minutes'),'[90000001]','complete',1000000,'W-16DY','[]',?)", (sid,))
            if running:
                c.execute("INSERT INTO runs(user_id,anomaly,variant,started_at,participants_json,status,system_name,ships_json,session_id,paused_at) "
                          "VALUES(1,'Angel Haven','Rock Haven',strftime('%Y-%m-%dT%H:%M:%S+00:00','now','-5 minutes'),'[90000001]','active','W-16DY','[]',?,?)",
                          (sid, "2026-01-01T00:00:00+00:00" if paused else None))
        created.append(sid)
        return sid

    def close_all():
        with db_of(test_app) as c:
            c.execute("UPDATE runs SET status='complete',ended_at=started_at WHERE status='active'")
            c.execute("UPDATE sessions SET status='complete',ended_at=started_at WHERE status='active'")
    close_all()
    yield add
    with db_of(test_app) as c:
        for sid in created:
            c.execute("DELETE FROM runs WHERE session_id=?", (sid,))
            c.execute("DELETE FROM sessions WHERE id=?", (sid,))
    close_all()


def open_dashboard(page, test_app):
    page.goto(test_app["base_url"] + "/")
    expect(page.locator("h1").first).to_be_visible()


def test_no_banner_without_a_session(page, test_app, sessions):
    open_dashboard(page, test_app)
    expect(page.locator("#openSessionBanner")).to_have_count(0)


def test_banner_text_and_resume_link(page, test_app, sessions):
    sid = sessions(completed_sites=2)
    open_dashboard(page, test_app)
    banner = page.locator("#openSessionBanner")
    expect(banner).to_contain_text(f"Session #{sid} is still open")
    expect(banner).to_contain_text("2 completed sites")
    expect(banner).not_to_contain_text("more open session")
    expect(page.locator("#openSessionResume")).to_have_attribute("href", "/tracker")
    expect(page.locator("#openSessionEnd")).to_be_enabled()
    page.click("#openSessionResume")
    expect(page.locator("#startBtn")).to_be_visible()
    assert urlsplit(page.url).path == "/tracker"


def test_banner_counts_further_open_sessions(page, test_app, sessions):
    sessions(hours_ago=150)
    sessions(hours_ago=3)
    open_dashboard(page, test_app)
    expect(page.locator("#openSessionBanner")).to_contain_text("1 more open session")
    expect(page.locator("#openSessionBanner")).to_contain_text("no completed sites yet")
    sessions(hours_ago=1)
    open_dashboard(page, test_app)
    expect(page.locator("#openSessionBanner")).to_contain_text("2 more open sessions")


def test_end_is_disabled_while_a_site_runs(page, test_app, sessions):
    sessions(running=True)
    open_dashboard(page, test_app)
    expect(page.locator("#openSessionBanner")).to_contain_text("Running now: Angel Haven")
    expect(page.locator("#openSessionBanner")).to_contain_text("Rock Haven")
    expect(page.locator("#openSessionEnd")).to_be_disabled()
    expect(page.locator("#openSessionBanner")).to_contain_text("Complete or discard the running site first.")


def test_end_session_from_the_banner_stores_values(page, test_app, sessions):
    sid = sessions(completed_sites=1)
    open_dashboard(page, test_app)
    page.click("#openSessionEnd")
    expect(page.locator("#lootValue")).to_be_focused()
    page.fill("#lootValue", "12000000")
    page.fill("#salvageValue", "3000000")
    page.fill("#sessionNote", "from banner")
    page.click("#finishSession")
    expect(page.locator("#openSessionBanner")).to_have_count(0)
    with db_of(test_app) as c:
        row = c.execute("SELECT status,loot_value,salvage_value,notes FROM sessions WHERE id=?", (sid,)).fetchone()
    assert row == ("complete", 12000000.0, 3000000.0, "from banner")


def test_two_open_sessions_end_newest_first(page, test_app, sessions):
    old = sessions(hours_ago=150)
    new = sessions(hours_ago=2)
    open_dashboard(page, test_app)
    expect(page.locator("#openSessionBanner")).to_contain_text(f"Session #{new}")
    page.click("#openSessionEnd")
    page.fill("#lootValue", "5000000")
    page.click("#finishSession")
    expect(page.locator("#openSessionBanner")).to_contain_text(f"Session #{old}")
    expect(page.locator("#openSessionBanner")).not_to_contain_text("more open session")
    with db_of(test_app) as c:
        assert c.execute("SELECT status,loot_value FROM sessions WHERE id=?", (new,)).fetchone() == ("complete", 5000000.0)
        assert c.execute("SELECT status,COALESCE(loot_value,0) FROM sessions WHERE id=?", (old,)).fetchone() == ("active", 0)
    page.click("#openSessionEnd")
    page.click("#finishSession")
    expect(page.locator("#openSessionBanner")).to_have_count(0)


def test_escape_closes_without_a_request(page, test_app, sessions):
    sessions()
    open_dashboard(page, test_app)
    seen = []
    page.on("request", lambda r: seen.append(r.url) if "/api/session/end" in r.url else None)
    page.click("#openSessionEnd")
    expect(page.locator("#finishSession")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#finishSession")).to_have_count(0)
    expect(page.locator("#openSessionEnd")).to_be_focused()
    assert seen == []


def test_server_errors_keep_values_and_close_reloads(page, test_app, sessions):
    sid = sessions()
    open_dashboard(page, test_app)
    page.click("#openSessionEnd")
    page.fill("#lootValue", "2000000000000000")  # above the 1e15 cap
    page.click("#finishSession")
    expect(page.get_by_role("alert")).to_contain_text("between 0 and 1,000 trillion")
    expect(page.locator("#lootValue")).to_have_value("2,000,000,000,000,000")
    # the session was ended elsewhere meanwhile: 404 text, then closing reloads the page
    with db_of(test_app) as c:
        c.execute("UPDATE sessions SET status='complete',ended_at=started_at WHERE id=?", (sid,))
    page.fill("#lootValue", "1000")
    page.click("#finishSession")
    expect(page.get_by_role("alert")).to_contain_text("Reload to see the current state")
    expect(page.locator("#finishSession")).to_have_text("Reload")  # no dead end: the primary button reloads
    page.click("#finishSession")
    expect(page.locator("#openSessionBanner")).to_have_count(0)


def test_different_open_session_gives_409_message(page, test_app, sessions):
    old = sessions(hours_ago=100)
    open_dashboard(page, test_app)  # banner shows `old`
    sessions(hours_ago=1)           # a newer one opens meanwhile
    page.click("#openSessionEnd")
    page.fill("#lootValue", "1000")
    page.click("#finishSession")
    expect(page.get_by_role("alert")).to_contain_text("no longer open")
    with db_of(test_app) as c:
        assert c.execute("SELECT status FROM sessions WHERE id=?", (old,)).fetchone() == ("active",)
    page.keyboard.press("Escape")
    expect(page.locator("#openSessionBanner")).to_contain_text("1 more open session")


def test_banner_fits_375px(page, test_app, sessions):
    sessions(completed_sites=1, running=True)
    sessions(hours_ago=150)
    page.set_viewport_size({"width": 375, "height": 800})
    open_dashboard(page, test_app)
    expect(page.locator("#openSessionBanner")).to_be_visible()
    box = page.locator("#openSessionBanner").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 376
    for sel in ("#openSessionResume", "#openSessionEnd"):
        assert page.locator(sel).bounding_box()["height"] >= 40
    assert page.evaluate("document.querySelector('#openSessionBanner').scrollWidth <= document.querySelector('#openSessionBanner').clientWidth + 1")
