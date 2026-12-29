import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from playwright.sync_api import expect

XSS_PAYLOAD = "<img src=x onerror=window.__xss=1>"


def base_url(page):
    from urllib.parse import urlsplit
    u = urlsplit(page.url)
    return f"{u.scheme}://{u.netloc}"


def choose_site(page, anomaly):
    selected = page.locator("#selectedSiteName")
    expect(page.locator("#changeSite")).to_be_visible()
    if selected.inner_text().strip() == anomaly:
        return
    page.click("#changeSite")
    expect(page.locator("#modalContent")).to_have_class(re.compile(r"site-picker-modal"))
    card = page.locator(
        f".site-picker-section:not(.favorites-section) .site-picker-card[data-picker-site='{anomaly}']"
    )
    expect(card).to_have_count(1)
    card.click()
    expect(page.locator("#sitePickerDetail")).to_contain_text(anomaly)
    page.click("#useSelectedSite")
    expect(selected).to_have_text(anomaly)


def start_site(page, anomaly="Angel Haven"):
    choose_site(page, anomaly)
    expect(page.locator(".participant-card")).to_contain_text("Playwright Pilot")
    page.click("#startBtn")
    expect(page.locator("#completeBtn")).to_be_visible()
    expect(page.locator("#saveStatus")).to_contain_text("Local data saved")


def complete_site(page):
    page.click("#completeBtn")
    expect(page.locator("#modalBackdrop")).not_to_have_class(re.compile(r"\bhidden\b"))
    expect(page.locator("#modalContent")).to_contain_text("Site complete")
    expect(page.locator("#shipFitsBox .ship-fit-row")).to_have_count(1)


def save_completed_site(page):
    page.click("#saveNext")
    expect(page.locator("#modalBackdrop")).to_have_class(re.compile(r"\bhidden\b"))
    expect(page.locator("#startBtn")).to_be_enabled()


def latest_run_id(test_app):
    db = test_app["work"] / "ratting_tracker.db"
    with sqlite3.connect(db) as c:
        row = c.execute("SELECT id FROM runs WHERE user_id=1 ORDER BY id DESC LIMIT 1").fetchone()
    return row[0]


def seed_run(test_app, *, ships_json, participants="[90000001]", bounty=10_000_000,
             esi_synced=True, anomaly="Angel Hub", minutes_ago=30):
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
                bounty, "W-16DY", ships_json, 0,
                end.isoformat() if esi_synced else None,
            ),
        )
        return cur.lastrowid


def test_completion_modal_shows_ship_and_persists_fit_label(page, test_app):
    start_site(page)
    complete_site(page)
    row = page.locator(".ship-fit-row").first
    expect(row.locator(".ship-fit-name")).to_have_text("Playwright Pilot")
    expect(row.locator(".ship-fit-ship")).to_have_value("Praxis")
    row.locator(".ship-fit-label").fill("pve-full")
    save_completed_site(page)

    rid = latest_run_id(test_app)
    run = page.evaluate("id => fetch(`/api/run/${id}`).then(r => r.json())", rid)
    assert run["ok"]
    assert run["pilots"][0]["fit_label"] == "pve-full"


def test_ships_save_failure_does_not_block_completion(page, test_app):
    page.route("**/api/run/*/ships", lambda route: route.fulfill(
        status=500, content_type="application/json", body='{"ok":false,"error":"boom"}',
    ))
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))

    start_site(page)
    complete_site(page)
    page.locator(".ship-fit-row .ship-fit-label").first.fill("pve-full")
    save_completed_site(page)

    expect(page.locator("#saveStatus")).to_contain_text("not saved", timeout=5000)
    assert dialogs == []


def test_fit_label_xss_renders_as_text_everywhere(page, test_app):
    start_site(page)
    complete_site(page)
    page.locator(".ship-fit-row .ship-fit-label").first.fill(XSS_PAYLOAD)
    save_completed_site(page)
    assert page.evaluate("window.__xss") is None

    rid = latest_run_id(test_app)
    db = test_app["work"] / "ratting_tracker.db"
    with sqlite3.connect(db) as c:
        c.execute(
            "UPDATE runs SET esi_synced_at=? WHERE id=?",
            (datetime.now(timezone.utc).isoformat(), rid),
        )

    page.goto(base_url(page) + "/history?days=7")
    page.locator(f"#runRow{rid} button", has_text="Edit").click()
    edit_row = page.locator(".ship-fit-row").first
    expect(edit_row.locator(".ship-fit-label")).to_have_value(XSS_PAYLOAD)
    assert page.evaluate("window.__xss") is None
    page.click(".modal .icon-btn")

    page.goto(base_url(page) + "/statistics?days=7")
    expect(page.locator(".ship-performance-section")).to_contain_text(XSS_PAYLOAD)
    assert page.evaluate("window.__xss") is None


def test_progression_ship_tables_show_seeded_data_and_empty_state(page, test_app):
    page.goto(base_url(page) + "/statistics?days=7")
    expect(page.locator(".ship-performance-section")).to_contain_text("No ship data")
    expect(page.locator(".ship-site-section")).to_contain_text("No ship × site data")

    gila = json.dumps([{
        "character_id": 90000001, "character": "Playwright Pilot",
        "ship_type_id": 17715, "ship": "Gila", "ship_source": "manual",
        "fit_label": "shield-rep", "fit_eft": None,
    }])
    seed_run(test_app, ships_json=gila, bounty=36_000_000, anomaly="Angel Hub", minutes_ago=20)
    seed_run(test_app, ships_json="[]", bounty=5_000_000, anomaly="Angel Haven", minutes_ago=10)

    page.goto(base_url(page) + "/statistics?days=7")
    perf = page.locator(".ship-performance-section")
    expect(perf).to_contain_text("Gila")
    expect(perf).to_contain_text("shield-rep")
    site = page.locator(".ship-site-section")
    expect(site).to_contain_text("Gila")
    expect(site).to_contain_text("Angel Hub")
    expect(perf).to_contain_text("have a ship recorded")
    expect(page.locator("#sitePerformanceV3")).to_be_visible()
    expect(page.locator(".luck-section")).to_be_visible()


# ---- BATCH_7 of followup-2: PHONE.statistics - bars stay, the corp mark is hidden below 700px ----

def test_statistics_corp_mark_hidden_at_phone_width_text_line_stays(page, test_app):
    from test_stats_wave_ui import corp_body, stub_corp

    gila = json.dumps([{
        "character_id": 90000001, "character": "Playwright Pilot",
        "ship_type_id": 17715, "ship": "Gila", "ship_source": "manual",
        "fit_label": "shield-rep", "fit_eft": None,
    }])
    db = test_app["work"] / "ratting_tracker.db"
    now = datetime.now(timezone.utc)
    start = now - timedelta(minutes=20, seconds=30)
    end = now - timedelta(minutes=20)
    with sqlite3.connect(db) as c:
        # A run must belong to a session for its stats to reach site_performance's
        # "points"/types list (app.py groups by session, not bare runs).
        ses = c.execute(
            "INSERT INTO sessions(user_id,started_at,ended_at,status) VALUES(1,?,?,'complete')",
            (start.isoformat(), end.isoformat()),
        ).lastrowid
        c.execute(
            """INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,notes,status,
                combined_bounty,system_name,ships_json,paused_seconds,esi_synced_at,session_id)
            VALUES(1,?,?,?,?,?,?, 'complete',?,?,?,?,?,?)""",
            ("Angel Hub", "Default", start.isoformat(), end.isoformat(), "[90000001]", "",
             36_000_000, "W-16DY", gila, 0, end.isoformat(), ses),
        )
        c.execute(
            "UPDATE characters SET corporation_id=?,last_esi_sync=? WHERE character_id=?",
            (98000001, datetime.now(timezone.utc).isoformat(), 90000001),
        )
    stub_corp(page, corp_body(
        "ok", corporation_id=98000001, corporation_name="Test Corp",
        ship_sites=[{"ship_type_id": None, "ship": "Gila", "site": "Angel Hub",
                     "pilots": 2, "runs": 5, "avg_duration": 790, "avg_isk_hr": 60_000_000}],
    ))

    page.goto(base_url(page) + "/statistics?days=30")
    row = page.locator(".stats-bar-row", has_text="Angel Hub")
    expect(row.locator(".stats-bar-corp-mark")).to_be_visible()
    expect(row).to_contain_text("Bounty only, per pilot")

    page.set_viewport_size({"width": 375, "height": 900})
    page.reload()
    row = page.locator(".stats-bar-row", has_text="Angel Hub")
    expect(row.locator(".stats-bar-own")).to_be_visible()
    expect(row.locator(".stats-bar-corp-fill")).to_be_visible()
    expect(row.locator(".stats-bar-corp-mark")).to_be_hidden()
    expect(row).to_contain_text("Bounty only, per pilot")


def test_history_edit_ship_override_and_legacy_run_pilot_row(page, test_app):
    praxis = json.dumps([{
        "character_id": 90000001, "character": "Playwright Pilot",
        "ship_type_id": 47466, "ship": "Praxis", "ship_source": "manual",
        "fit_label": None, "fit_eft": None,
    }])
    rid = seed_run(test_app, ships_json=praxis, anomaly="Angel Hub")

    page.goto(base_url(page) + "/history?days=7")
    page.locator(f"#runRow{rid} button", has_text="Edit").click()
    row = page.locator(".ship-fit-row").first
    expect(row.locator(".ship-fit-ship")).to_have_value("Praxis")
    row.locator(".ship-fit-ship").fill("Gila")
    with page.expect_response(lambda r: "/ships" in r.url and r.request.method == "POST"):
        page.click("#histSaveBtn")
    page.wait_for_load_state("load")
    expect(page).to_have_url(re.compile(r"/history"))

    db = test_app["work"] / "ratting_tracker.db"
    with sqlite3.connect(db) as c:
        raw = c.execute("SELECT ships_json FROM runs WHERE id=?", (rid,)).fetchone()[0]
    entries = json.loads(raw)
    assert entries[0]["ship"] == "Gila"
    assert entries[0]["ship_source"] == "manual"

    legacy = json.dumps([{"character": "Playwright Pilot", "ship": "Praxis"}])
    legacy_rid = seed_run(test_app, ships_json=legacy, anomaly="Angel Sanctum", minutes_ago=45)
    page.goto(base_url(page) + "/history?days=7")
    page.locator(f"#runRow{legacy_rid} button", has_text="Edit").click()
    expect(page.locator(".ship-fit-row")).to_have_count(1)
    expect(page.locator(".ship-fit-row .ship-fit-ship")).to_have_value("Praxis")
    page.click("#histSaveBtn")
    expect(page).to_have_url(re.compile(r"/history"))


def test_cache_bust_tokens_are_versioned(page):
    tracker_src = page.evaluate("document.getElementById('legacy-tracker') && document.getElementById('legacy-tracker').src")
    assert tracker_src
    m = re.search(r"tracker-next-(\d+)", tracker_src)
    assert m and int(m.group(1)) >= 3, tracker_src

    app_src = page.evaluate("""
        () => { const s=[...document.scripts].find(x=>x.src.includes('/static/react/app.js')); return s && s.src }
    """)
    assert app_src
    assert re.search(r"\?v=.+-[a-z]+\d+$", app_src), app_src
