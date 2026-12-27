"""Browser coverage for BATCH_4 of plan-spec-ux-trust-numbers.yaml (DESIGN.RUNNING_SCREEN):
#paceBox pace figure, #finishProgress bar and the whole-fleet / per-pilot cards."""
import re

from playwright.sync_api import expect

from test_stats_wave_ui import (REF_VARIANT, corp_body, seed_timed_run, start_ref_site, stub_corp)

PACE = "#paceBox"
MIN = 1_000_000


def seed_praxis(test_app, n, seconds=600):
    for _ in range(n):
        seed_timed_run(test_app, ship="Praxis", fit_label=None, seconds=seconds)


def corp_with_praxis():
    return corp_body(
        "ok", corporation_id=98000001, corporation_name="Test Corp",
        ship_sites=[{"ship_type_id": None, "ship": "Praxis", "site": "Angel Haven", "pilots": 2, "runs": 5,
                     "avg_duration": 790, "avg_isk": 40 * MIN, "avg_isk_hr": 91 * MIN}],
    )


def test_pace_estimate_progress_and_cards(page, test_app):
    seed_praxis(test_app, 4)
    stub_corp(page, corp_with_praxis())
    start_ref_site(page)
    box = page.locator(PACE)
    expect(box).to_contain_text("~6.00m/h")
    expect(box.locator(".pace-label").first).to_have_text("whole fleet")
    expect(box.locator(".pace-line .trust-badge.is-est")).to_have_count(1)
    bar = page.locator("#finishProgress")
    expect(bar).to_be_visible()
    expect(bar).to_contain_text("your confirmed runs, this variant")
    expect(bar).to_contain_text("to usual finish")
    marker = bar.locator(".finish-marker").evaluate("e => e.style.left")
    assert marker == "80%"
    expect(page.locator("#paceAvgCard")).to_contain_text("Your average")
    expect(page.locator("#paceAvgCard")).to_contain_text("whole fleet")
    ship = page.locator("#paceShipCard")
    expect(ship).to_contain_text("Per pilot: you vs corp in Praxis")
    expect(ship).to_contain_text("You · Playwright Pilot · per pilot")
    expect(ship).to_contain_text("Corp · Praxis · per pilot")
    expect(ship).to_contain_text("~91.00m/h")
    expect(page.locator("#paceBountyCard")).to_contain_text("awaits ESI")
    expect(page.locator("#paceSync")).not_to_have_text("")
    # existing reference card stays untouched
    expect(page.locator("#refTimeBox")).to_contain_text("Reference time")


def test_pace_pending_with_too_few_runs(page, test_app):
    seed_praxis(test_app, 2)
    start_ref_site(page)
    box = page.locator(PACE)
    expect(box.locator(".pace-line .trust-badge.is-pending")).to_have_count(1)
    expect(box).to_contain_text("you have 2")
    assert not re.search(r"~\d+\.\d\dm/h", box.locator(".pace-line").inner_text())
    expect(page.locator("#paceAvgCard")).to_contain_text("2 of 3 confirmed runs")


def test_pace_no_corp_data_for_ship(page, test_app):
    seed_praxis(test_app, 4)
    stub_corp(page, corp_body("ok", corporation_id=98000001, corporation_name="Test Corp"))
    start_ref_site(page)
    expect(page.locator("#paceShipCard")).to_contain_text("No corp data for this ship")


def test_pace_no_history_keeps_running_view_usable(page, test_app):
    start_ref_site(page)
    expect(page.locator("#timer")).to_be_visible()
    expect(page.locator(PACE)).to_contain_text("Needs 3 confirmed runs")
    expect(page.locator("#finishProgress")).to_have_count(0)
    page.locator(".wave-step").first.click()
    expect(page.locator(".wave-step.current")).to_have_count(1)


def test_pace_progress_turns_over_time(page, test_app):
    seed_praxis(test_app, 4, seconds=2)
    start_ref_site(page)
    bar = page.locator("#finishProgress")
    expect(bar).to_have_class(re.compile(r"is-over"), timeout=8000)
    expect(bar).to_contain_text("over usual")


def test_pace_own_row_is_pilot_share_not_fleet_total(page, test_app):
    import json
    import sqlite3
    from datetime import datetime, timedelta, timezone
    for i in range(3):
        end = datetime.now(timezone.utc) - timedelta(days=1, hours=i)
        start = end - timedelta(seconds=600)
        with sqlite3.connect(test_app["work"] / "ratting_tracker.db") as c:
            c.execute(
                """INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,notes,status,
                    combined_bounty,system_name,ships_json,paused_seconds,esi_synced_at,bounty_split_json)
                   VALUES(1,'Angel Haven',?,?,?,'[90000001,90000002]','','complete',?, 'W-16DY',?,0,?,?)""",
                (REF_VARIANT, start.isoformat(), end.isoformat(), 60 * MIN,
                 json.dumps([{"character_id": 90000001, "character": "Playwright Pilot", "ship": "Praxis",
                              "ship_type_id": None, "ship_source": "manual", "fit_label": None, "fit_eft": None}]),
                 end.isoformat(), json.dumps({"90000001": 15 * MIN, "90000002": 45 * MIN})),
            )
    start_ref_site(page)
    expect(page.locator("#paceAvgCard")).to_contain_text("~60.00m/run")
    own = page.locator("#paceShipCard .pace-row").first
    expect(own).to_contain_text("~15.00m/run")
    expect(own).not_to_contain_text("60.00m")
