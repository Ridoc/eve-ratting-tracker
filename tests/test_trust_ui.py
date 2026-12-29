"""TDD RED browser coverage for BATCH_2 of plan-spec-ux-trust-numbers.yaml
(DESIGN.BADGE + DESIGN.COMPLETION_DIALOG). Style and fixtures follow tests/test_tracker_ui.py.

Badge markup contract: <span class="trust-badge is-pending|is-est|is-confirmed">.
"""
import re
from pathlib import Path
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from playwright.sync_api import expect

from test_tracker_ui import base_url, choose_site, complete_site, save_completed_site, start_site

SITE = "Angel Haven"
MIN = 1_000_000


def db_path(test_app):
    return test_app["work"] / "ratting_tracker.db"


def seed_run(test_app, *, variant, duration=900, bounty=60 * MIN, minutes_ago=30, synced=True, anomaly=SITE,
             session_id=None):
    now = datetime.now(timezone.utc)
    end = now - timedelta(minutes=minutes_ago)
    start = end - timedelta(seconds=duration)
    with sqlite3.connect(db_path(test_app)) as c:
        return c.execute(
            """INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,notes,status,
                combined_bounty,system_name,ships_json,paused_seconds,esi_synced_at,session_id)
               VALUES(1,?,?,?,?,'[90000001]','','complete',?,'W-16DY','[]',0,?,?)""",
            (anomaly, variant, start.isoformat(), end.isoformat(), bounty,
             end.isoformat() if synced else None, session_id),
        ).lastrowid


def seed_session(test_app, run_flags, *, variant="Default"):
    """One complete session holding len(run_flags) runs; True = confirmed."""
    now = datetime.now(timezone.utc)
    with sqlite3.connect(db_path(test_app)) as c:
        sid = c.execute(
            "INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value) "
            "VALUES(1,?,?,'complete',0,0)",
            ((now - timedelta(hours=2)).isoformat(), (now - timedelta(minutes=5)).isoformat()),
        ).lastrowid
    for i, synced in enumerate(run_flags):
        seed_run(test_app, variant=variant, minutes_ago=10 + i * 15, synced=synced, session_id=sid)
    return sid


def selected_variant(page):
    choose_site(page, SITE)
    return page.locator("#variant").input_value()


def summary_cell(page, label):
    return page.locator(".result-summary > div").filter(has_text=label).first.locator("b")


def start_and_complete(page, run_seconds=0):
    start_site(page, SITE)
    # A zero-length run has no ISK/h; the est. figure needs a positive duration_seconds.
    time.sleep(run_seconds)
    complete_site(page)


def test_completion_dialog_with_zero_confirmed_runs_shows_pending_badges_only(page, test_app):
    start_and_complete(page)
    expect(page.locator("#modalContent h2")).to_have_text(SITE)
    expect(page.locator("#estimateNote")).to_contain_text("(0 of 3)")
    for label in ("Bounty", "ISK/h"):
        cell = summary_cell(page, label)
        expect(cell.locator(".trust-badge.is-pending")).to_have_count(1)
        assert "~" not in cell.inner_text()
        assert not re.search(r"\d+(\.\d+)?\s?[MBK]", cell.inner_text()), cell.inner_text()
    expect(page.locator("#cancelCompletion")).to_have_text("Back to run")
    expect(page.locator("#saveNext")).to_have_text("Save and next site")
    expect(page.locator("#modalContent")).to_contain_text("Back to run returns to the timer without saving.")
    expect(page.locator("#modalContent")).not_to_contain_text("Cancel Completion")


def test_completion_dialog_with_three_confirmed_runs_shows_estimate_and_est_badge(page, test_app):
    variant = selected_variant(page)
    for i in range(3):
        seed_run(test_app, variant=variant, duration=900, bounty=60 * MIN, minutes_ago=60 + i * 30)
    start_and_complete(page, run_seconds=2.2)
    expect(page.locator("#modalContent h2")).to_have_text(SITE)
    bounty = summary_cell(page, "Bounty")
    expect(bounty.locator(".trust-badge.is-pending")).to_have_count(1)
    assert re.search(r"~\s?\d", bounty.inner_text()), bounty.inner_text()
    iskhr = summary_cell(page, "ISK/h")
    expect(iskhr.locator(".trust-badge.is-est")).to_have_count(1)
    assert re.search(r"~\s?\d", iskhr.inner_text()), iskhr.inner_text()
    expect(page.locator("#estimateNote")).to_contain_text("3 confirmed runs")
    expect(page.locator("#estimateNote")).not_to_contain_text("(0 of 3)")


def test_back_to_run_resumes_timer_and_save_and_next_site_saves(page, test_app):
    variant = selected_variant(page)
    for i in range(3):
        seed_run(test_app, variant=variant, minutes_ago=60 + i * 30)
    start_and_complete(page)
    page.click("#cancelCompletion")
    expect(page.locator("#modalBackdrop")).to_have_class(re.compile(r"\bhidden\b"))
    expect(page.locator("#completeBtn")).to_be_visible()
    active = page.evaluate("() => fetch('/api/dashboard').then(r => r.json())")
    assert active["active"] is not None
    complete_site(page)
    expect(page.locator("#saveNext")).to_have_text("Save and next site")
    save_completed_site(page)
    saved = page.evaluate("() => fetch('/api/dashboard').then(r => r.json())")
    assert saved["active"] is None and len(saved["recent"]) == 4


def test_tracker_recent_cards_flip_from_pending_to_confirmed(page, test_app):
    rid = seed_run(test_app, variant="Default", synced=False, minutes_ago=20)
    page.reload()
    card = page.locator(".recent-card")
    expect(card).to_have_count(1)
    expect(card.locator(".trust-badge.is-pending")).to_have_count(1)
    expect(card.locator(".trust-badge.is-confirmed")).to_have_count(0)
    with sqlite3.connect(db_path(test_app)) as c:
        c.execute("UPDATE runs SET esi_synced_at=? WHERE id=?", (datetime.now(timezone.utc).isoformat(), rid))
    page.reload()
    expect(page.locator(".recent-card .trust-badge.is-confirmed")).to_have_count(1)
    expect(page.locator(".recent-card .trust-badge.is-pending")).to_have_count(0)


def test_todays_bounty_subtitle_counts_pending_runs_and_is_absent_at_zero(page, test_app):
    card = page.locator(".tracker-stats .card").filter(has_text="Today's Bounty")
    expect(card).to_have_count(1)
    expect(card).not_to_contain_text("not matched yet")
    seed_run(test_app, variant="Default", synced=False, minutes_ago=3)
    seed_run(test_app, variant="Default", synced=False, minutes_ago=4)
    seed_run(test_app, variant="Default", synced=True, minutes_ago=5)
    page.reload()
    card = page.locator(".tracker-stats .card").filter(has_text="Today's Bounty")
    expect(card).to_contain_text("2 of today's runs not matched yet")
    expect(card.locator("span").first).to_have_text("Today's Bounty")
    with sqlite3.connect(db_path(test_app)) as c:
        c.execute("UPDATE runs SET esi_synced_at=ended_at WHERE esi_synced_at IS NULL")
    page.reload()
    card = page.locator(".tracker-stats .card").filter(has_text="Today's Bounty")
    expect(card).not_to_contain_text("not matched yet")


def test_history_run_and_session_rows_show_pending_then_no_pending_badge(page, test_app):
    seed_session(test_app, [False, True])
    page.goto(base_url(page) + "/history?days=30")
    expect(page.locator(".history-main")).to_be_visible()
    rows = page.locator(".history-main tbody tr[id^=runRow]")
    expect(rows).to_have_count(2)
    expect(rows.locator(".trust-badge.is-pending")).to_have_count(1)
    rows.first.locator(".session-link").click()
    expect(page.locator(".modal .trust-badge.is-pending")).to_have_count(1)
    page.click(".modal .icon-btn")
    with sqlite3.connect(db_path(test_app)) as c:
        c.execute("UPDATE runs SET esi_synced_at=ended_at WHERE esi_synced_at IS NULL")
    page.reload()
    expect(page.locator(".history-main tbody tr[id^=runRow] .trust-badge.is-pending")).to_have_count(0)
    page.locator(".history-main tbody tr[id^=runRow]").first.locator(".session-link").click()
    expect(page.locator(".modal .trust-badge.is-pending")).to_have_count(0)


def test_dashboard_recent_session_rows_show_badge(page, test_app):
    seed_session(test_app, [False, False])
    page.goto(base_url(page) + "/")
    row = page.locator(".mock-recent-row")
    expect(row.first).to_be_visible()
    expect(row.first.locator(".trust-badge.is-pending")).to_have_count(1)


# --- BATCH_3 TDD RED: Breakdown popovers (DESIGN.BREAKDOWN) and the Total ISK panel ---
# Markup contract: button.breakdown-trigger[aria-expanded][aria-controls][data-isk] holds the formatted total;
# div.breakdown-pop#<aria-controls> lists [data-part=bounty|ess|loot|salvage|escalation|rare][data-isk].
import json
import random

PARTS = ("bounty", "ess", "loot", "salvage", "escalation", "rare")


def cents(v):
    return round(float(v) * 100)


def seed_money_session_ui(test_app, *, loot=0, salvage=0, escalation=0, rare=0, ess=0, bounty=10 * MIN, ended_minutes_ago=1,
                          with_run=True):
    """Complete session ended just now; one run with bounty/escalation/rare, optional assigned ESS event.
    Returns (session_id, run_id or None)."""
    now = datetime.now(timezone.utc)
    ended = now - timedelta(minutes=ended_minutes_ago)
    with sqlite3.connect(db_path(test_app)) as c:
        sid = c.execute(
            "INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value) VALUES(1,?,?,'complete',?,?)",
            ((ended - timedelta(hours=1)).isoformat(), ended.isoformat(), loot, salvage)).lastrowid
        rid = None
        if with_run:
            rid = c.execute(
                """INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,notes,status,
                    combined_bounty,system_name,ships_json,paused_seconds,esi_synced_at,session_id,
                    escalation_status,escalation_sale_value,rare_spawn_value)
                   VALUES(1,?,?,?,?,'[90000001]','','complete',?,'W-16DY','[]',0,?,?,?,?,?)""",
                (SITE, "Default", (ended - timedelta(minutes=20)).isoformat(), (ended - timedelta(minutes=5)).isoformat(),
                 bounty, ended.isoformat(), sid, "Sold" if escalation else None, escalation, rare)).lastrowid
        if ess:
            c.execute("INSERT INTO ess_events(user_id,entry_id,character_id,date,amount,session_id,match_status) "
                      "VALUES(1,?,?,?,?,?,'auto')",
                      (random.randint(10**9, 10**12), 90000001, ended.isoformat(), ess, sid))
    return sid, rid


def boot_of(page, path):
    html = page.evaluate("(p) => fetch(p).then(r => r.text())", path)
    return json.loads(re.search(r"window\.__BOOTSTRAP__=(.*?);</script>", html, re.S)[1])


def trigger_parts(page, trigger):
    """(popover locator, {part: data-isk}) after opening the popover."""
    trigger.scroll_into_view_if_needed()
    # The popover closes on scroll; let the scroll event from the line above land before opening.
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    pop_id = trigger.get_attribute("aria-controls")
    assert pop_id, "trigger needs aria-controls"
    if trigger.get_attribute("aria-expanded") != "true":
        trigger.dispatch_event("click")
    expect(trigger).to_have_attribute("aria-expanded", "true")
    pop = page.locator(f"[id='{pop_id}']")
    expect(pop).to_have_class(re.compile(r"\bbreakdown-pop\b"))
    expect(pop).to_be_visible()
    parts = {}
    for el in pop.locator("[data-part]").all():
        name = el.get_attribute("data-part")
        assert name in PARTS and name not in parts, name
        parts[name] = el.get_attribute("data-isk")
    return pop, parts


def assert_sum_rule(trigger, parts):
    assert parts, "popover lists no parts"
    assert "bounty" in parts, "Bounty is always shown, even at zero"
    total = cents(trigger.get_attribute("data-isk"))
    assert sum(cents(v) for v in parts.values()) == total, (parts, total)
    assert re.search(r"\d", trigger.inner_text()), trigger.inner_text()


def close_all(page):
    page.keyboard.press("Escape")
    page.mouse.move(0, 0)


def open_dashboard(page):
    page.goto(base_url(page) + "/?days=7")
    expect(page.locator("h1")).to_contain_text("Performance Dashboard")


def test_dashboard_total_isk_surfaces_breakdown_parts_sum_exactly_to_total(page, test_app):
    seed_money_session_ui(test_app, loot=2 * MIN, salvage=3 * MIN, escalation=30 * MIN, rare=5 * MIN, ess=7 * MIN)
    open_dashboard(page)
    perf = boot_of(page, "/?days=7")["perf"]
    card = page.locator(".metric-card").filter(has_text="Total ISK").first
    rows = page.locator(".mock-recent-row")
    expect(rows.first).to_be_visible()
    for host in (card, rows.first):
        trigger = host.locator("button.breakdown-trigger")
        expect(trigger).to_have_count(1)
        expect(trigger).to_have_attribute("aria-expanded", "false")
        pop, parts = trigger_parts(page, trigger)
        assert_sum_rule(trigger, parts)
        close_all(page)
    card_trigger = card.locator("button.breakdown-trigger")
    assert cents(card_trigger.get_attribute("data-isk")) == cents(perf["total_isk"])
    newest = perf["rows"][-1]
    row_trigger = rows.first.locator("button.breakdown-trigger")
    assert cents(row_trigger.get_attribute("data-isk")) == cents(newest["total_isk"])
    _, parts = trigger_parts(page, row_trigger)
    assert {k: cents(v) for k, v in parts.items()} == {
        "bounty": cents(newest["bounty"]), "ess": cents(newest["ess"]), "loot": cents(newest["loot"]),
        "salvage": cents(newest["salvage"]), "escalation": cents(newest["escalation"]), "rare": cents(newest["rare"])}


def test_dashboard_breakdown_hides_zero_parts_except_bounty(page, test_app):
    seed_money_session_ui(test_app, escalation=0, rare=0, ess=0, bounty=4 * MIN)
    open_dashboard(page)
    trigger = page.locator(".mock-recent-row").first.locator("button.breakdown-trigger")
    _, parts = trigger_parts(page, trigger)
    assert set(parts) == {"bounty"}, parts
    assert_sum_rule(trigger, parts)


def test_breakdown_label_span_stays_first_span_in_metric_card_and_recent_row(page, test_app):
    seed_money_session_ui(test_app, ess=1 * MIN)
    open_dashboard(page)
    card = page.locator(".metric-card").filter(has_text="Total ISK").first
    expect(card.locator("span").first).to_have_text("Total ISK")
    expect(card.locator("span").first.locator(".breakdown-trigger")).to_have_count(0)
    row = page.locator(".mock-recent-row").first
    first = row.locator("span").first
    expect(first).not_to_contain_text("sites")
    expect(first).not_to_contain_text("M/h")
    expect(first.locator(".breakdown-trigger")).to_have_count(0)
    assert first.evaluate("(el, r) => el === r.querySelector(':scope > span')", row.element_handle())
    expect(row.locator("span").nth(1)).to_contain_text("sites")


def test_breakdown_hover_opens_and_leaving_closes(page, test_app):
    seed_money_session_ui(test_app, ess=2 * MIN)
    open_dashboard(page)
    trigger = page.locator(".metric-card").filter(has_text="Total ISK").first.locator("button.breakdown-trigger")
    pop = page.locator(f"[id='{trigger.get_attribute('aria-controls')}']")
    expect(pop).not_to_be_visible()
    trigger.hover()
    expect(trigger).to_have_attribute("aria-expanded", "true")
    expect(pop).to_be_visible()
    page.mouse.move(0, 0)
    expect(trigger).to_have_attribute("aria-expanded", "false")
    expect(pop).not_to_be_visible()


def test_breakdown_focus_opens_escape_closes_enter_toggles(page, test_app):
    seed_money_session_ui(test_app, ess=2 * MIN)
    open_dashboard(page)
    trigger = page.locator(".metric-card").filter(has_text="Total ISK").first.locator("button.breakdown-trigger")
    pop = page.locator(f"[id='{trigger.get_attribute('aria-controls')}']")
    # focus() may scroll the trigger into view and the popover closes on scroll by design,
    # so settle the scroll position first.
    trigger.scroll_into_view_if_needed()
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    trigger.focus()
    expect(trigger).to_have_attribute("aria-expanded", "true")
    expect(pop).to_be_visible()
    page.keyboard.press("Escape")
    expect(trigger).to_have_attribute("aria-expanded", "false")
    expect(pop).not_to_be_visible()
    page.keyboard.press("Enter")
    expect(trigger).to_have_attribute("aria-expanded", "true")
    page.keyboard.press("Enter")
    expect(trigger).to_have_attribute("aria-expanded", "false")


def test_breakdown_click_toggles_and_outside_click_closes(page, test_app):
    seed_money_session_ui(test_app, ess=2 * MIN)
    open_dashboard(page)
    trigger = page.locator(".mock-recent-row").first.locator("button.breakdown-trigger")
    pop = page.locator(f"[id='{trigger.get_attribute('aria-controls')}']")
    trigger.dispatch_event("click")
    expect(trigger).to_have_attribute("aria-expanded", "true")
    expect(pop).to_be_visible()
    trigger.dispatch_event("click")
    expect(trigger).to_have_attribute("aria-expanded", "false")
    trigger.dispatch_event("click")
    expect(trigger).to_have_attribute("aria-expanded", "true")
    page.locator("h1").click(force=True)
    expect(trigger).to_have_attribute("aria-expanded", "false")
    expect(pop).not_to_be_visible()


def test_history_session_total_cell_shows_total_with_ess_and_breakdown(page, test_app):
    sid, rid = seed_money_session_ui(test_app, loot=2 * MIN, salvage=3 * MIN, escalation=30 * MIN, rare=5 * MIN, ess=7 * MIN)
    page.goto(base_url(page) + "/history?days=30")
    session = next(s for s in boot_of(page, "/history?days=30")["history"]["sessions"] if s["id"] == sid)
    assert session["total_with_ess"] == session["total"] + 7 * MIN
    page.locator(f"#runRow{rid} .session-link").click()
    trigger = page.locator(".modal button.breakdown-trigger")
    expect(trigger).to_have_count(1)
    assert cents(trigger.get_attribute("data-isk")) == cents(session["total_with_ess"])
    _, parts = trigger_parts(page, trigger)
    assert_sum_rule(trigger, parts)
    assert {k: cents(v) for k, v in parts.items()} == {
        "bounty": cents(10 * MIN), "ess": cents(7 * MIN), "loot": cents(2 * MIN), "salvage": cents(3 * MIN),
        "escalation": cents(30 * MIN), "rare": cents(5 * MIN)}


def test_history_runless_ess_only_session_has_no_row_but_shows_in_ess_payment_history(page, test_app):
    """A session with no runs left (e.g. all its runs were deleted) has no row in the Session & Site
    History table any more, since that table is keyed off runs; its ESS payment still shows in the
    separate ESS Payment History panel. There is no dialog for it to open (nothing links to it)."""
    sid, rid = seed_money_session_ui(test_app, ess=9 * MIN, with_run=False, ended_minutes_ago=2)
    assert rid is None
    page.goto(base_url(page) + "/history?days=30")
    expect(page.locator("tr[id^='runRow']")).to_have_count(0)
    ess = boot_of(page, "/history?days=30")["history"]["ess"]
    assert any(cents(e["amount"]) == cents(9 * MIN) for e in ess)
    ess_panel = page.locator(".panel", has_text="ESS Payment History")
    expect(ess_panel.locator("tbody tr")).to_have_count(1)
    assert re.search(r"\d", ess_panel.locator("tbody tr td b").inner_text())


def test_history_run_bounty_cell_breakdown_has_bounty_escalation_rare(page, test_app):
    _, rid = seed_money_session_ui(test_app, escalation=30 * MIN, rare=5 * MIN, bounty=12 * MIN)
    page.goto(base_url(page) + "/history?days=30")
    trigger = page.locator(f"#runRow{rid} button.breakdown-trigger")
    expect(trigger).to_have_count(1)
    assert cents(trigger.get_attribute("data-isk")) == cents(47 * MIN)
    _, parts = trigger_parts(page, trigger)
    assert_sum_rule(trigger, parts)
    assert {k: cents(v) for k, v in parts.items()} == {
        "bounty": cents(12 * MIN), "escalation": cents(30 * MIN), "rare": cents(5 * MIN)}


def fmt_total(n):
    """Mirror of isk() in static/dashboard_beta.js (what #totalIskValue shows, without the ' ISK' suffix)."""
    return f"{n / 1e6:.1f}M"


def test_dashboard_total_isk_panel_has_no_double_count_of_assigned_ess(page, test_app):
    """Strip total (all types on) = perf.total_isk exactly: unmatched ESS and run-less sessions show only in
    #totalIskNote (DESIGN.STRIP.note), never folded into #totalIskValue."""
    seed_money_session_ui(test_app, loot=2 * MIN, escalation=30 * MIN, rare=5 * MIN, ess=7 * MIN, bounty=10 * MIN)
    now = datetime.now(timezone.utc)
    with sqlite3.connect(db_path(test_app)) as c:
        c.execute("INSERT INTO ess_events(user_id,entry_id,character_id,date,amount,session_id,match_status) "
                  "VALUES(1,?,?,?,?,NULL,'unassigned')",
                  (random.randint(10**9, 10**12), 90000001, (now - timedelta(minutes=30)).isoformat(), 3 * MIN))
    open_dashboard(page)
    expect(page.locator("#totalIskValue")).to_contain_text("ISK")
    expect(page.locator("#totalIskValue")).not_to_have_text("—")
    remaining = page.locator('.site-type-chip[aria-pressed="false"]')
    while remaining.count():
        remaining.first.click()
    perf = boot_of(page, "/?days=7")["perf"]
    unassigned = perf["outside_sites"]["unassigned_ess"]
    assert unassigned >= 3 * MIN
    expect(page.locator("#totalIskValue")).to_have_text(f"{fmt_total(perf['total_isk'])} ISK")
    expect(page.locator("#totalIskNote")).to_contain_text(f"{fmt_total(unassigned)} ESS without a session")


# ---------------------------------------------------------------------------
# BATCH_6: per-site loot and salvage UI
# ---------------------------------------------------------------------------
def run_loot_db(test_app):
    with sqlite3.connect(db_path(test_app)) as c:
        return c.execute("SELECT id,loot_value,salvage_value FROM runs ORDER BY id DESC LIMIT 1").fetchone()


def bonus_bodies(page):
    bodies = []
    page.on("request", lambda r: bodies.append(r.post_data) if r.url.endswith("/bonus") else None)
    return bodies


def test_loot_row_starts_collapsed_and_empty_save_sends_no_loot_keys(page, test_app):
    bodies = bonus_bodies(page)
    start_and_complete(page)
    row = page.locator("details#runLootRow")
    expect(row).to_have_count(1)
    assert row.get_attribute("open") is None
    expect(page.locator("#runLoot")).to_be_hidden()
    save_completed_site(page)
    assert bodies and "loot_value" not in bodies[0] and "salvage_value" not in bodies[0], bodies
    assert run_loot_db(test_app)[1:] == (0.0, 0.0)


def test_run_loot_saved_counted_once_and_clearable_in_history(page, test_app):
    start_and_complete(page)
    page.click("details#runLootRow summary")
    page.fill("#runLoot", "5000000")
    page.fill("#runSalvage", "2000000")
    save_completed_site(page)
    rid, loot, salv = run_loot_db(test_app)
    assert (loot, salv) == (5_000_000.0, 2_000_000.0)
    run = page.evaluate("id => fetch('/api/run/' + id).then(r => r.json())", rid)["run"]
    assert run["total_isk"] == run["combined_bounty"] + run["bonus"] + 7_000_000
    base = base_url(page)
    page.goto(base + "/history")
    page.get_by_role("button", name=re.compile("Edit", re.I)).first.click()
    expect(page.locator("#hLoot")).to_have_value(re.compile("5"))
    page.fill("#hLoot", "0")
    page.click("#histSaveBtn")
    for _ in range(50):  # save posts then reloads; wait for the write
        if run_loot_db(test_app)[1] == 0.0:
            break
        time.sleep(0.1)
    assert run_loot_db(test_app)[1:] == (0.0, 2_000_000.0)


def test_end_session_shows_already_entered_per_site_sums(page, test_app):
    start_and_complete(page)
    page.click("details#runLootRow summary")
    page.fill("#runLoot", "5000000")
    page.fill("#runSalvage", "2000000")
    save_completed_site(page)
    page.click("#endSessionBtn")
    hint = page.locator("#endSessionCounted")
    expect(hint).to_contain_text("Already entered per site this session: 5.00m loot, 2.00m salvage")
    expect(hint).to_contain_text("Add only what is not counted yet.")


# ---------------------------------------------------------------------------
# BATCH_7: wording + "Run same as last time"
# ---------------------------------------------------------------------------
OLD_WORDING = ("Delete Test", "Start Site", "Pause Timer", "Resume Timer", "Complete Site")


def test_tracker_button_labels_use_new_wording(page, test_app):
    expect(page.locator("#startBtn")).to_have_text("▶ Start")
    start_site(page, SITE)
    expect(page.locator("#pauseBtn")).to_have_text("⏸ Pause")
    expect(page.locator("#completeBtn")).to_have_text("✓ Complete")
    expect(page.locator("#cancelBtn")).to_have_text("Discard")
    page.click("#pauseBtn")
    expect(page.locator("#pauseBtn")).to_have_text("▶ Resume")
    text = page.locator("#trackerContent").inner_text()
    for old in OLD_WORDING:
        assert old not in text, old


def test_discard_asks_new_confirm_and_removes_the_run(page, test_app):
    start_site(page, SITE)
    messages = []

    def on_dialog(d):
        messages.append(d.message)
        d.accept()

    page.once("dialog", on_dialog)
    page.click("#cancelBtn")
    expect(page.locator("#startBtn")).to_be_visible()
    assert messages == ["Discard this run? Nothing is saved to History."], messages
    data = page.evaluate("() => fetch('/api/dashboard').then(r => r.json())")
    assert data["active"] is None and data["recent"] == []


def test_unconfigured_esi_start_label(page, test_app):
    page.wait_for_function("typeof renderEsiStatus === 'function' && window.DATA")
    page.evaluate("""() => {
      window.DATA.esi.configured = false;
      window.DATA.esi.connected_characters = 0;
      renderEsiStatus();
    }""")
    expect(page.locator("#startBtn")).to_have_text("▶ Start")
    expect(page.locator(".esi-stack #systemStatus")).to_contain_text("ESI not configured")
    expect(page.locator("#syncBtn")).to_be_disabled()


def test_repeat_last_hidden_on_fresh_account(page, test_app):
    expect(page.locator("#startBtn")).to_be_visible()
    expect(page.locator("#repeatLastBtn")).to_have_count(0)


def test_repeat_last_restores_site_variant_pilots_and_starts(page, test_app):
    choose_site(page, SITE)
    variant = page.locator("#variant").input_value()
    start_site(page, SITE)
    complete_site(page)
    save_completed_site(page)
    page.reload()
    btn = page.locator("#repeatLastBtn")
    expect(btn).to_be_visible()
    expect(btn).to_contain_text("Run same as last time")
    expect(page.locator("#repeatLastSummary")).to_have_text(f"{SITE} · {variant} · 1 pilot")
    choose_site(page, "Angel Hub")
    btn.click()
    expect(page.locator("#completeBtn")).to_be_visible()
    data = page.evaluate("() => fetch('/api/dashboard').then(r => r.json())")
    run = data["active"]
    assert run["anomaly"] == SITE and run["variant"] == variant
    assert [int(x) for x in run["participants"]] == [90000001]


# ---- BATCH_9: variant cards, reference strip, optional wave timing -------------------------------
def variant_names(page):
    return page.locator("#variant option").all_inner_texts()


def test_variant_cards_are_a_radiogroup_mirroring_the_hidden_select(page, test_app):
    choose_site(page, SITE)
    group = page.locator("#variantCards")
    expect(group).to_have_attribute("role", "radiogroup")
    names = variant_names(page)
    assert len(names) >= 2
    cards = page.locator(".variant-card")
    expect(cards).to_have_count(len(names))
    expect(page.locator(".variant-card[aria-checked='true']")).to_have_count(1)
    expect(page.locator(".variant-card[aria-checked='true']")).to_have_attribute("data-variant", page.locator("#variant").input_value())
    # native select stays in the DOM as the payload source but is not on screen
    assert page.locator("#variant").count() == 1
    box = page.locator(".variant-native").bounding_box()
    assert box is None or (box["width"] <= 2 and box["height"] <= 2)
    other = [n for n in names if n != page.locator("#variant").input_value()][0]
    page.locator(f'.variant-card[data-variant="{other}"]').click()
    expect(page.locator("#variant")).to_have_value(other)
    expect(page.locator(f'.variant-card[data-variant="{other}"]')).to_have_attribute("aria-checked", "true")
    expect(page.locator(".variant-card[aria-checked='true']")).to_have_count(1)


def test_variant_cards_arrow_keys_move_selection_and_wrap(page, test_app):
    choose_site(page, SITE)
    names = variant_names(page)
    first = page.locator(f'.variant-card[data-variant="{names[0]}"]')
    first.click()
    first.focus()
    page.keyboard.press("ArrowRight")
    expect(page.locator("#variant")).to_have_value(names[1])
    expect(page.locator(f'.variant-card[data-variant="{names[1]}"]')).to_be_focused()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")
    expect(page.locator("#variant")).to_have_value(names[-1])  # wraps from the first to the last
    # roving tabindex: only the selected card is in the tab order
    expect(page.locator(".variant-card[tabindex='0']")).to_have_count(1)


def test_remembered_variant_is_preselected_after_a_run(page, test_app):
    choose_site(page, SITE)
    names = variant_names(page)
    target = names[1]
    page.locator(f'.variant-card[data-variant="{target}"]').click()
    start_site(page, SITE)
    complete_site(page)
    save_completed_site(page)
    page.reload()
    choose_site(page, SITE)
    expect(page.locator(f'.variant-card[data-variant="{target}"]')).to_have_attribute("aria-checked", "true")
    expect(page.locator("#variant")).to_have_value(target)


def test_site_ref_strip_shows_unit_labels_and_pending_without_runs(page, test_app):
    choose_site(page, SITE)
    strip = page.locator("#siteRefStrip")
    expect(strip).to_contain_text("Your average · whole fleet")
    expect(strip).to_contain_text("You · Playwright Pilot · per pilot")
    expect(strip).to_contain_text("per pilot, all variants, 30 days")
    expect(strip.locator(".trust-badge.is-pending").first).to_be_visible()
    txt = strip.inner_text()
    # the whole-fleet line and the corp line are never one comparison: fleet line comes first, in its own row
    assert txt.index("whole fleet") < txt.index("Corp ·")


def test_site_ref_strip_shows_estimate_after_three_confirmed_runs(page, test_app):
    variant = selected_variant(page)
    for i in range(3):
        seed_run(test_app, variant=variant, minutes_ago=30 + i * 40, bounty=60 * MIN, duration=900)
    page.reload()
    choose_site(page, SITE)
    strip = page.locator("#siteRefStrip")
    expect(strip.locator(".trust-badge.is-est").first).to_be_visible()
    expect(strip).to_contain_text("60.00m/run")


def test_start_form_requests_corp_at_most_once_per_page_load(page, test_app):
    corp_calls = []
    page.on("request", lambda r: corp_calls.append(r.url) if "/api/corp" in r.url else None)
    page.reload()
    choose_site(page, SITE)
    names = variant_names(page)
    for n in names:
        page.locator(f'.variant-card[data-variant="{n}"]').click()
    choose_site(page, "Angel Hub")
    page.wait_for_timeout(300)
    assert len(corp_calls) <= 1, corp_calls


def test_untouched_wave_stepper_leaves_no_wave_split_elements(page, test_app):
    start_site(page, SITE)
    expect(page.locator("#waveNow")).to_have_count(0)
    complete_site(page)
    expect(page.locator("#waveSplits")).to_have_count(0)


def test_using_the_wave_stepper_shows_current_wave_time_and_splits_in_dialog(page, test_app):
    start_site(page, SITE)
    steps = page.locator(".wave-step")
    if steps.count() < 2:
        pytest.skip("variant has no wave data")
    expect(page.locator("#waveNow")).to_have_count(0)
    time.sleep(1.2)
    steps.nth(1).click()
    expect(page.locator("#waveNow")).to_contain_text("This wave:")
    time.sleep(1.2)
    complete_site(page)
    splits = page.locator("#waveSplits")
    expect(splits).to_have_count(1)
    assert splits.get_attribute("open") is None  # collapsed by default
    splits.locator("summary").click()
    expect(splits.locator("li")).to_have_count(2)
    expect(splits.locator("li").first).to_contain_text("Wave 1")


# ---- BATCH_10: corp reference lines in the completion dialog and the History breakdown ------------
from test_stats_wave_ui import corp_ref_body, seed_timed_run, stub_corp  # noqa: E402


def corp_line_body():
    body = corp_ref_body("ok")
    body["ship_sites"] = [{"ship_type_id": None, "ship": "Praxis", "site": "Angel Haven", "pilots": 2,
                           "runs": 5, "avg_duration": 790, "avg_isk": 48_000_000, "avg_isk_hr": 200_000_000}]
    return body


def test_history_breakdown_corp_line_is_lazy_per_pilot_and_fetched_once(page, test_app):
    seed_timed_run(test_app, ship="Praxis", fit_label=None, seconds=600)
    seed_timed_run(test_app, ship="Praxis", fit_label=None, seconds=700)
    stub_corp(page, corp_line_body())
    page.goto(base_url(page) + "/history")
    rows = page.locator("tr", has_text=SITE)
    expect(rows.first).to_be_visible()
    page.wait_for_timeout(400)
    corp_calls = lambda: page.evaluate("() => performance.getEntriesByType('resource').filter(e => e.name.includes('/api/corp')).length")
    assert corp_calls() == 0, "History must not fetch corp data before a breakdown is opened"
    for i in range(2):
        rows.nth(i).locator("button.breakdown-trigger").first.focus()
        line = page.locator(".breakdown-pop:not([hidden]) .corp-ref-line")
        expect(line).to_contain_text("Corp · Praxis · per pilot, this site, all variants, 30 days")
        expect(line).to_contain_text("48.00m/run")
        page.keyboard.press("Escape")
    assert corp_calls() == 1


def test_completion_dialog_corp_line_is_per_pilot_and_never_beside_the_fleet_figure(page, test_app):
    seed_timed_run(test_app, ship="Praxis", fit_label=None, seconds=600)
    stub_corp(page, corp_line_body())
    page.reload()
    choose_site(page, SITE)
    start_site(page, SITE)
    complete_site(page)
    line = page.locator("#corpRefLine")
    expect(line).to_contain_text("Corp · ")
    expect(line).to_contain_text("per pilot, this site, all variants, 30 days")
    note = page.locator("#estimateNote").inner_text()
    assert "Corp" not in note
    # the corp line follows the ships section, never the whole-fleet summary or its note
    assert page.locator("#corpRefLine").evaluate("e => e.previousElementSibling && e.previousElementSibling.id === 'shipFitsBox'") is True


# ---- BATCH_11: escalation lists now come from the server only (beta_features.js retired) -----------
def test_escalation_lists_cover_lower_angel_sites_and_non_angel_sites():
    import app as app_module
    esc = app_module.ESCALATIONS
    assert esc["Angel Refuge"] == ["Angel's Red Light District (5/10)"]
    assert esc["Angel Forlorn Rally Point"] == ["Cartel Prisoner Retention"]
    assert esc["Blood Haven"] == ["Blood Raider Naval Shipyard"]
    for unverified in ("Angel Burrow", "Angel Hidden Den", "Angel Forsaken Den", "Angel Forlorn Den"):
        assert unverified not in esc


def test_no_legacy_beta_scripts_and_no_console_errors(page, test_app):
    html = page.content()
    assert "beta_features" not in html
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    for path in ("/", "/tracker", "/history", "/pilots", "/settings"):
        page.goto(base_url(page) + path)
        page.wait_for_timeout(700)
    assert errors == [], errors


def test_brand_and_dashboard_labels_render_natively(page, test_app):
    page.goto(base_url(page) + "/")
    expect(page.locator(".brand small")).to_contain_text("Beta")
    expect(page.locator(".metric-card span").filter(has_text="Best site")).to_have_count(1)
    expect(page.locator(".performance-panel h2")).to_have_text("Ratting ISK/h per site")
    page.goto(base_url(page) + "/tracker")
    expect(page.locator(".tracker-stats .card span").filter(has_text="Tracked Bounty ISK/h")).to_have_count(1)


# ---- BATCH_12: prod_update_v3.js and release_v4.js retired -------------------------------------------
def test_legacy_shell_scripts_gone_and_sync_card_native(page, test_app):
    loaded = []
    page.on("request", lambda r: loaded.append(r.url))
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    for path in ("/", "/tracker", "/history", "/statistics", "/pilots", "/settings"):
        page.goto(base_url(page) + path)
        expect(page.locator(".global-sync-status").first, path).to_be_visible()
    assert not [u for u in loaded if "prod_update_v3.js" in u or "release_v4.js" in u], loaded
    assert errors == [], errors


def test_dashboard_makes_no_history_request(page, test_app):
    """The Total ISK strip reads perf.points/perf.outside_sites straight from the Dashboard's own boot
    data (BATCH_3); the old heatmap panel's own /history?days=...&analytics=1 fetch is gone with it."""
    page.goto(base_url(page) + "/")
    page.wait_for_timeout(800)
    urls = page.evaluate("performance.getEntriesByType('resource').map(r=>r.name).filter(n=>n.includes('/history?days='))")
    assert urls == [], urls


# ---- BATCH_13: site_results.js and the batch1 status rewrite retired ----------------------------------
def test_history_has_native_escalation_and_rare_columns(page, test_app):
    from test_history_ledger_ui import seed_run as seed_hist_run
    rid = seed_hist_run(test_app, anomaly="Angel Hub", minutes_ago=15)
    with sqlite3.connect(test_app["work"] / "ratting_tracker.db") as c:
        c.execute("UPDATE runs SET escalation_name='Angel Capital Staging',escalation_status='Sold',escalation_sale_value=123456789,"
                  "rare_spawn_type='Commander',rare_spawn_name='Ghost',rare_spawn_value=2000000 WHERE id=?", (rid,))
    other = seed_hist_run(test_app, anomaly="Angel Hub", minutes_ago=25)
    page.goto(base_url(page) + "/history?days=30")
    heads = page.locator(".history-main table").first.locator("thead th").evaluate_all("e=>e.map(x=>x.textContent.trim())")
    assert "Escalation" in heads and "Rare Spawn" in heads and "Bonus" not in heads
    row = page.locator(f"#runRow{rid}")
    expect(row.locator(".topic5-result").first).to_contain_text("Angel Capital Staging")
    expect(row).to_contain_text("Sold")
    expect(row).to_contain_text("123.46m ISK")
    expect(row.locator(".topic5-result").nth(1)).to_contain_text("Commander")
    expect(row).to_contain_text("Ghost")
    expect(row).to_contain_text("2.00m ISK")
    assert page.locator(f"#runRow{other} td").count() == len(heads)
    expect(page.locator(f"#runRow{other} td").nth(heads.index("Escalation"))).to_have_text("—")


def test_completion_dialog_rare_fields_and_status_text_native(page, test_app):
    expect(page.locator("#systemStatus")).to_have_text(re.compile(r"^(Synced .+|Not synced yet|ESI not configured|ESI sync issue)$"))
    start_site(page, "Angel Hub")
    complete_site(page)
    modal = page.locator("#modalContent")
    expect(modal.locator("#gotRare + span")).to_have_text("Commander / rare spawn")
    page.check("#gotRare")
    page.check("#gotRareLoot")
    expect(modal.locator("#gotRareLoot + span")).to_have_text("Rare drop / loot value")
    page.fill("#rareName", "Ghost")
    page.fill("#rareValue", "5000000")
    save_completed_site(page)
    data = page.evaluate("() => fetch('/api/dashboard').then(r => r.json())")
    run = page.evaluate(f"() => fetch('/api/run/{data['recent'][0]['id']}').then(r => r.json())")["run"]
    assert run["rare_spawn_type"] == "Commander" and run["rare_spawn_name"] == "Ghost" and run["rare_spawn_value"] == 5_000_000


# ---- BATCH_14: one stylesheet, no CSS or ordering script ----------------------------------------------
def test_single_stylesheet_and_no_injected_css(page, test_app):
    html = (Path(__file__).resolve().parent.parent / "templates" / "react.html").read_text(encoding="utf-8")
    assert html.count('rel="stylesheet"') == 1 and "batch1_ui" not in html and "\\n<link" not in html
    for path in ("/", "/tracker", "/history", "/statistics"):
        page.goto(base_url(page) + path)
        page.wait_for_timeout(1200)
        hrefs = page.evaluate("() => [...document.styleSheets].map(s => s.href).filter(Boolean)")
        assert len(hrefs) == 1 and "/static/app.css" in hrefs[0], (path, hrefs)
