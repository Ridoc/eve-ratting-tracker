"""BATCH_2 of the ISK-chart redesign: one dot per site, smooth line, straight type averages,
and type-filter chips. See plan-spec-dashboard-isk-chart-redesign.yaml / DESIGN for the contract."""
import json
import re
import sqlite3
from datetime import datetime, timezone

from playwright.sync_api import expect

MIN = 1_000_000
FMT = "strftime('%Y-%m-%dT%H:%M:%S+00:00',{})"


def seed_site(c, anomaly, end_expr, bounty, *, synced=True, escalation_status=None, escalation_value=0):
    """One completed session holding one completed 1h site of `anomaly` ending at `end_expr`."""
    end = FMT.format(end_expr)
    start = FMT.format(end_expr.replace(")", ",'-1 hours')", 1) if end_expr.startswith("datetime(") else end_expr)
    sid = c.execute(f"INSERT INTO sessions(user_id,started_at,ended_at,status) VALUES(1,{start},{end},'complete')").lastrowid
    rid = c.execute(
        "INSERT INTO runs(user_id,anomaly,started_at,ended_at,participants_json,status,combined_bounty,system_name,ships_json,session_id,esi_synced_at,escalation_status,escalation_sale_value) "
        f"VALUES(1,?,{start},{end},'[90000001]','complete',?,'W-16DY','[]',?,?,?,?)",
        (anomaly, bounty, sid, end_expr if synced else None, escalation_status, escalation_value),
    ).lastrowid
    return sid, rid


def cleanup(db, made):
    with db:
        for sid, rid in made:
            db.execute("DELETE FROM runs WHERE id=?", (rid,))
            db.execute("DELETE FROM sessions WHERE id=?", (sid,))


def set_run_ship(c, rid, ship):
    # legacy single-pilot/single-ship shape: pilot_match() falls back to it whenever a run has
    # exactly one participant and one ships_json entry, no character_id needed (app.py:688-716).
    c.execute("UPDATE runs SET ships_json=? WHERE id=?", (json.dumps([{"ship": ship}]), rid))


def set_run_ship_for_main(c, rid, ship, cid=90000001):
    # ship_of_run() (DESIGN.SHIP.of_a_site, used by the dashboard chart) only credits a ship
    # to the main character when the ships_json entry carries that character_id.
    c.execute("UPDATE runs SET ships_json=? WHERE id=?", (json.dumps([{"character_id": cid, "ship": ship}]), rid))


def make_corp_active(test_app, cid=90000001, corp_id=98000001):
    db = test_app["work"] / "ratting_tracker.db"
    with sqlite3.connect(db) as c:
        c.execute(
            "UPDATE characters SET corporation_id=?,last_esi_sync=? WHERE character_id=?",
            (corp_id, datetime.now(timezone.utc).isoformat(), cid),
        )


def corp_body(status, **overrides):
    body = {
        "status": status, "days": 30, "corporation_id": None, "corporation_name": None,
        "summary": {"pilots": 0, "sites": 0, "seconds": 0, "bounty": 0, "avg_isk_hr": 0},
        "pilots": [], "ships": [], "ship_sites": [],
    }
    body.update(overrides)
    return body


def stub_corp(page, body):
    page.route(
        "**/api/corp*",
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(body)),
    )


def test_type_chips_show_counts_and_persist_selection(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins in (5, 25, 45, 65, 85):
                made.append(seed_site(db, "Angel Haven", f"datetime('now','-{mins} minutes')", 10 * MIN))
            for mins in (10, 30):
                made.append(seed_site(db, "Angel Hub", f"datetime('now','-{mins} minutes')", 10 * MIN))
        page.goto(test_app["base_url"] + "/?days=30")
        chips = page.locator("#siteTypeChips .site-type-chip")
        expect(chips).to_have_count(2)
        expect(chips.filter(has_text="Angel Haven (5)")).to_have_count(1)
        expect(chips.filter(has_text="Angel Hub (2)")).to_have_count(1)
        expect(page.locator("#sessionChart .site-dot")).to_have_count(7)
        # BATCH_3 of the followup-2 redesign: an all-ships/all-types summary line and a
        # "Best single site" line now bracket the 2 per-type rows (DESIGN.CHART.row).
        expect(page.locator("#sessionChartText .chart-text-row")).to_have_count(4)

        chips.filter(has_text="Angel Hub").first.click()
        expect(page.locator("#sessionChart .site-dot")).to_have_count(5)

        page.reload()
        expect(page.locator("#sessionChart .site-dot")).to_have_count(5)  # chip choice remembered via localStorage
    finally:
        cleanup(db, made)
        db.close()


def test_provisional_sites_are_hollow_and_excluded_from_average(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins, synced in ((10, True), (30, True), (50, True), (70, True), (90, False)):
                made.append(seed_site(db, "Angel Haven", f"datetime('now','-{mins} minutes')", 10 * MIN, synced=synced))
        page.goto(test_app["base_url"] + "/?days=30")
        dots = page.locator("#sessionChart .site-dot")
        expect(dots).to_have_count(5)
        provisional_dots = page.locator('#sessionChart .site-dot[data-provisional="true"]')
        expect(provisional_dots).to_have_count(1)
        confirmed_dots = page.locator('#sessionChart .site-dot[data-provisional="false"]')
        expect(confirmed_dots).to_have_count(4)
        # the one provisional site never counts toward the chip's or text row's site count
        expect(page.locator("#siteTypeChips .site-type-chip").first).to_contain_text("(4)")
        expect(page.locator("#sessionChartText .chart-text-row").first).to_contain_text("4 sites")
    finally:
        cleanup(db, made)
        db.close()


def test_dot_is_keyboard_reachable_and_shows_tooltip(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins in (10, 30, 50):
                made.append(seed_site(db, "Angel Haven", f"datetime('now','-{mins} minutes')", 15 * MIN))
        page.goto(test_app["base_url"] + "/?days=30")
        first_dot = page.locator("#sessionChart .site-dot").first
        expect(first_dot).to_have_attribute("tabindex", "0")
        first_dot.focus()
        expect(page.locator("#sessionTooltip")).to_be_visible()
        expect(page.locator("#sessionTooltip")).to_contain_text("Angel Haven")
        page.keyboard.press("ArrowRight")
        second_dot = page.locator("#sessionChart .site-dot").nth(1)
        expect(second_dot).to_have_attribute("tabindex", "0")
    finally:
        cleanup(db, made)
        db.close()


def test_load_error_shown_when_chart_script_blocked_but_cards_still_work(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    with db:
        made = [seed_site(db, "Angel Haven", "datetime('now','-10 minutes')", 10 * MIN)]
    try:
        page.route("**/dashboard_beta.js*", lambda route: route.abort())
        page.goto(test_app["base_url"] + "/?days=30")
        expect(page.locator(".chart-load-error")).to_be_visible()
        expect(page.locator(".metric-card")).to_have_count(4)  # metric cards render independently of the chart script
    finally:
        cleanup(db, made)
        db.close()


def test_escalation_switch_moves_only_sites_with_a_sold_escalation(page, test_app):
    """BATCH_4: off by default, kept across period links, moves only sites with a Sold/Ran Myself
    escalation (amber ring at the value without it), and a Pending escalation changes nothing."""
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            made.append(seed_site(db, "Angel Haven", "datetime('now','-10 minutes')", 10 * MIN))
            made.append(seed_site(db, "Angel Haven", "datetime('now','-30 minutes')", 10 * MIN, escalation_status="Sold", escalation_value=5 * MIN))
            made.append(seed_site(db, "Angel Haven", "datetime('now','-50 minutes')", 10 * MIN, escalation_status="Pending", escalation_value=5 * MIN))
        page.goto(test_app["base_url"] + "/?days=30")
        chip = page.locator('#siteShowChips .site-show-chip[data-show="escalation"]')
        expect(chip).to_have_text("Escalation: not counted")
        expect(chip).to_have_attribute("aria-pressed", "false")
        expect(page.locator(".chart-escalation-ring")).to_have_count(0)
        expect(page.locator("#sessionChartSubtitle")).to_contain_text("Escalations are not counted")

        chip.click()
        expect(chip).to_have_text("Escalation: counted in ISK/h")
        expect(chip).to_have_attribute("aria-pressed", "true")
        # only the one Sold-escalation site moves and gets a ring; Pending changes nothing
        expect(page.locator(".chart-escalation-ring")).to_have_count(1)
        expect(page.locator(".chart-escalation-stem")).to_have_count(1)
        expect(page.locator("#sessionChartSubtitle")).to_contain_text("Sold and Ran Myself escalations are counted")

        # the Sold site's dot (middle of the 3, by ended_at) now reports the escalation-counted
        # rate in both its accessible label and its tooltip, matching where it's actually plotted
        sold_dot = page.locator("#sessionChart .site-dot").nth(1)
        expect(sold_dot).to_have_attribute("aria-label", re.compile(r"15\.0M ISK/h"))
        sold_dot.focus()
        tip = page.locator("#sessionTooltip")
        expect(tip).to_contain_text("15.0M ISK/h")
        expect(tip).to_contain_text("Escalation (counted in ISK/h): 5.0M")

        href7 = page.locator("#periodLink7").get_attribute("href")
        href30 = page.locator("#periodLink30").get_attribute("href")
        assert "show=escalation" in href7, href7
        assert "show=escalation" in href30, href30

        page.goto(test_app["base_url"] + href30)
        chip = page.locator('#siteShowChips .site-show-chip[data-show="escalation"]')
        expect(chip).to_have_attribute("aria-pressed", "true")
        expect(page.locator(".chart-escalation-ring")).to_have_count(1)
    finally:
        cleanup(db, made)
        db.close()


def test_chart_panel_no_horizontal_scroll_on_mobile(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins in range(0, 300, 20):
                made.append(seed_site(db, "Angel Haven", f"datetime('now','-{mins} minutes')", 10 * MIN))
        page.set_viewport_size({"width": 375, "height": 800})
        page.goto(test_app["base_url"] + "/?days=30")
        # PHONE (BATCH_7): below 700px #siteList stands in for #sessionChart; the chart itself is hidden
        expect(page.locator("#sessionChart")).to_be_hidden()
        expect(page.locator("#siteList .site-list-row").first).to_be_visible()
        body_width = page.evaluate("document.documentElement.scrollWidth")
        assert body_width <= 376, body_width
    finally:
        cleanup(db, made)
        db.close()


def test_corp_chip_shows_up_front_and_compares_on_one_click(page, test_app):
    """BATCH_5: every Show chip (corp included) is visible with no click, and the first
    click on Corp average fetches and shows the you-vs-corp comparison. See DESIGN.CORP."""
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins in (10, 30, 50):
                sid, rid = seed_site(db, "Angel Haven", f"datetime('now','-{mins} minutes')", 10 * MIN)
                made.append((sid, rid))
                set_run_ship(db, rid, "Praxis")
        make_corp_active(test_app)
        stub_corp(page, corp_body(
            "ok", corporation_id=98000001, corporation_name="Test Corp",
            ship_sites=[{"site": "Angel Haven", "ship": "Praxis", "runs": 4, "avg_isk_hr": 61_000_000}],
        ))
        page.goto(test_app["base_url"] + "/?days=30")

        # every Show chip, corp included, is there without a click
        for name in ("trend", "gap", "split", "escalation", "corp"):
            expect(page.locator(f'#siteShowChips .site-show-chip[data-show="{name}"]')).to_be_visible()
        corp_chip = page.locator('#siteShowChips .site-show-chip[data-show="corp"]')
        expect(corp_chip).to_have_text("Corp average: off")
        expect(page.locator("#corpCompareNote")).to_have_text("")

        corp_chip.click()
        expect(corp_chip).to_have_text("Corp average: on")
        # CORP_PER_SHIP: own avg for the 3 seeded 10M/hr "Praxis" sites, matched against the
        # corp's own "Praxis" row by ship name; both sides show runs and CONFIDENCE
        expect(page.locator("#corpCompareNote")).to_contain_text(
            "Bounty only, per pilot: you ~10.0M/h (3 runs, too few), corp ~61.0M/h (4 runs, too few)"
        )
    finally:
        cleanup(db, made)
        db.close()


def test_ship_chips_filter_the_chart_and_follow_period_links(page, test_app):
    """BATCH_3 of the followup-2 redesign: ship chips (DESIGN.SHIP), newest-first, filter the
    dots/types/strip, and the selection survives via ?ship= on the 7/30-day period links."""
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins in (10, 30, 50):
                sid, rid = seed_site(db, "Angel Haven", f"datetime('now','-{mins} minutes')", 10 * MIN)
                made.append((sid, rid))
                set_run_ship_for_main(db, rid, "Vargur")
            sid, rid = seed_site(db, "Angel Haven", "datetime('now','-70 minutes')", 10 * MIN)
            made.append((sid, rid))
            set_run_ship_for_main(db, rid, "Rattlesnake")
        page.goto(test_app["base_url"] + "/?days=30")
        ship_chips = page.locator("#siteShipChips .site-ship-chip")
        expect(ship_chips).to_have_count(3)
        expect(ship_chips.nth(0)).to_have_text("All ships (4)")
        # newest-first by last site: Vargur (3 sites, most recent 10 min ago) before Rattlesnake (1)
        expect(ship_chips.nth(1)).to_have_text("Vargur (3)")
        expect(ship_chips.nth(2)).to_have_text("Rattlesnake (1)")
        # DESIGN.SHIP.state: current ship defaults to the newest site's ship (Vargur), not "All ships"
        expect(ship_chips.filter(has_text="Vargur")).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#sessionChart .site-dot")).to_have_count(3)

        ship_chips.filter(has_text="All ships").click()
        expect(ship_chips.filter(has_text="All ships")).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#sessionChart .site-dot")).to_have_count(4)

        ship_chips.filter(has_text="Vargur").click()

        href30 = page.locator("#periodLink30").get_attribute("href")
        assert "ship=Vargur" in href30, href30
        page.goto(test_app["base_url"] + href30)
        expect(page.locator('#siteShipChips .site-ship-chip[aria-pressed="true"]')).to_have_text("Vargur (3)")
        expect(page.locator("#sessionChart .site-dot")).to_have_count(3)
    finally:
        cleanup(db, made)
        db.close()


def test_single_ship_shows_no_chips_and_no_recorded_ship_note(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            sid, rid = seed_site(db, "Angel Haven", "datetime('now','-10 minutes')", 10 * MIN)
            made.append((sid, rid))
            set_run_ship_for_main(db, rid, "Vargur")
        page.goto(test_app["base_url"] + "/?days=30")
        expect(page.locator("#siteShipChips .site-ship-chip")).to_have_count(0)
        expect(page.locator("#siteShipChips")).to_contain_text("Vargur")

        with db:
            made.append(seed_site(db, "Angel Haven", "datetime('now','-30 minutes')", 10 * MIN))
        page.goto(test_app["base_url"] + "/?days=30")
        expect(page.locator("#siteShipChips")).to_contain_text("1 site without a recorded ship")
    finally:
        cleanup(db, made)
        db.close()


def test_chart_heading_and_confidence_words_use_ratting_isk_wording(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins in range(10, 10 + 20 * 15, 15):
                made.append(seed_site(db, "Angel Haven", f"datetime('now','-{mins} minutes')", 10 * MIN))
        page.goto(test_app["base_url"] + "/?days=30")
        expect(page.locator(".performance-panel h2")).to_have_text("Ratting ISK/h per site")
        expect(page.locator("body")).not_to_contain_text("Rat income")
        expect(page.locator("#sessionChartText")).to_contain_text("medium confidence")
    finally:
        cleanup(db, made)
        db.close()


def test_type_chip_memory_is_scoped_per_ship(page, test_app):
    """DESIGN.CHART.types: the remembered type selection is keyed by ship, under the new
    dash_ship_site_types_<account id> localStorage key (the old dash_site_types_ key is gone)."""
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            sid, rid = seed_site(db, "Angel Haven", "datetime('now','-10 minutes')", 10 * MIN)
            made.append((sid, rid))
            set_run_ship_for_main(db, rid, "Vargur")
            sid2, rid2 = seed_site(db, "Angel Hub", "datetime('now','-20 minutes')", 10 * MIN)
            made.append((sid2, rid2))
            set_run_ship_for_main(db, rid2, "Rattlesnake")
        page.goto(test_app["base_url"] + "/?days=30")
        page.locator("#siteShipChips .site-ship-chip", has_text="Vargur").click()
        page.locator("#siteTypeChips .site-type-chip", has_text="Angel Haven").click()
        expect(page.locator('#siteTypeChips .site-type-chip[aria-pressed="false"]')).to_have_count(1)

        keys = page.evaluate("Object.keys(localStorage)")
        assert any(k.startswith("dash_ship_site_types_") for k in keys), keys
        assert not any(k.startswith("dash_site_types_") for k in keys), keys

        page.locator("#siteShipChips .site-ship-chip", has_text="Rattlesnake").click()
        expect(page.locator('#siteTypeChips .site-type-chip[aria-pressed="true"]')).to_have_count(1)
    finally:
        cleanup(db, made)
        db.close()


def test_corp_chip_shows_error_text_then_asks_again_on_next_click(page, test_app):
    """DESIGN.CORP.answers: error turns the chip off but must still show its text, and the
    next click asks again (unlike no_player_corp, which never re-asks)."""
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            made.append(seed_site(db, "Angel Haven", "datetime('now','-10 minutes')", 10 * MIN))
        make_corp_active(test_app)
        calls = {"n": 0}

        def respond_error(route):
            calls["n"] += 1
            route.fulfill(status=500, content_type="application/json", body="{}")

        def respond_ok(route):
            calls["n"] += 1
            route.fulfill(status=200, content_type="application/json", body=json.dumps(
                corp_body("ok", ship_sites=[{"site": "Angel Haven", "runs": 4, "avg_isk_hr": 61_000_000}])
            ))

        page.goto(test_app["base_url"] + "/?days=30")
        corp_chip = page.locator('#siteShowChips .site-show-chip[data-show="corp"]')

        # Chromium/Playwright route interception can occasionally report one real
        # fetch() to the browser twice for a single click (confirmed via a raw
        # click-count probe: exactly one DOM click, one app-level fetch() call, yet
        # the mocked route was invoked twice). Route each click's expected response
        # through its own handler, unrouted immediately after firing once, so a
        # stray duplicate falls through with no handler instead of consuming the
        # next click's response.
        page.route("**/api/corp*", respond_error)
        corp_chip.click()
        expect(corp_chip).to_have_text("Corp average: off")
        expect(page.locator("#corpCompareNote")).to_contain_text("Corp data could not be loaded. Try again.")
        # drain any stray duplicate of click 1's own request on this same handler
        # before swapping handlers, so it can never be mistaken for click 2's.
        page.wait_for_timeout(300)
        page.unroute("**/api/corp*", respond_error)

        page.route("**/api/corp*", respond_ok)
        corp_chip.click()
        expect(corp_chip).to_have_text("Corp average: on")
        expect(page.locator("#corpCompareNote")).to_contain_text("corp ~61.0M")
        page.wait_for_timeout(300)
        page.unroute("**/api/corp*", respond_ok)
        assert calls["n"] >= 2
    finally:
        cleanup(db, made)
        db.close()


def test_provisional_dot_tooltip_distinguishes_own_pending_sites(page, test_app):
    # BATCH_3 of followup-2 (ux-reviewer finding 2): a site that is itself still waiting on ESI
    # must say so plainly, distinct from the sibling-caused wording checked elsewhere.
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            made.append(seed_site(db, "Angel Haven", "datetime('now','-10 minutes')", 10 * MIN, synced=False))
        page.goto(test_app["base_url"] + "/?days=30")
        dot = page.locator('#sessionChart .site-dot[data-provisional="true"]').first
        dot.focus()
        expect(page.locator("#sessionTooltip")).to_contain_text("Waiting for ESI, not in the averages")
        expect(page.locator("#sessionTooltip")).not_to_contain_text("flown together")
    finally:
        cleanup(db, made)
        db.close()


def test_ship_with_only_pending_sites_shows_waiting_count_in_first_row(page, test_app):
    # ux-reviewer finding 1: the all-types-of-ship summary row must name how many sites are
    # waiting on ESI when there is no average yet, same as the per-type row already does.
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            made.append(seed_site(db, "Angel Haven", "datetime('now','-10 minutes')", 10 * MIN, synced=False))
            r = made[-1]
            set_run_ship_for_main(db, r[1], "Vargur")
        page.goto(test_app["base_url"] + "/?days=30")
        first_row = page.locator("#sessionChartText .chart-text-row").first
        expect(first_row).to_have_text("Vargur, all site types: no average yet, 1 waiting for ESI")
    finally:
        cleanup(db, made)
        db.close()


def test_average_line_end_label_has_explanatory_title(page, test_app):
    # ux-reviewer finding 4: hovering/focusing the average line or its end label must explain
    # what it is - there was previously no title/tooltip attached to it at all.
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins in (10, 30, 50, 70, 90):
                made.append(seed_site(db, "Angel Haven", f"datetime('now','-{mins} minutes')", 10 * MIN))
        page.goto(test_app["base_url"] + "/?days=30")
        title = page.locator("text.chart-end-label title").first
        expect(title).to_have_text(re.compile(r"Average of 5 sites, too few, .*\. The slope of the line shows the direction\."))
    finally:
        cleanup(db, made)
        db.close()


def test_ship_chips_show_shipless_note_even_with_no_ships_recorded(page, test_app):
    # ux-reviewer finding 5: with zero ships recorded at all, the row must still explain that
    # sites exist without a recorded ship, instead of rendering a blank gap.
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            made.append(seed_site(db, "Angel Haven", "datetime('now','-10 minutes')", 10 * MIN))
            made.append(seed_site(db, "Angel Haven", "datetime('now','-30 minutes')", 10 * MIN))
        page.goto(test_app["base_url"] + "/?days=30")
        expect(page.locator("#siteShipChips .site-ship-chip")).to_have_count(0)
        expect(page.locator("#siteShipChips")).to_contain_text("2 sites without a recorded ship")
    finally:
        cleanup(db, made)
        db.close()


# --- BATCH_4 of the followup-2 redesign: drop rate and corp per ship (DROP_RATE, CORP_PER_SHIP) ---


def test_drop_rate_shown_in_text_row_when_escalation_switch_on_same_for_any_ship(page, test_app):
    """DROP_RATE: the per-type text row's escalation fragment is the site type's own
    completed-run rate for the period, the same whichever ship is chosen; off hides it."""
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for i in range(8):
                mins = 10 + i * 5
                sid, rid = seed_site(db, "Angel Haven", f"datetime('now','-{mins} minutes')", 10 * MIN)
                made.append((sid, rid))
                set_run_ship_for_main(db, rid, "Vargur" if i < 5 else "Golem")
                if i < 2:
                    db.execute("UPDATE runs SET escalation_name=? WHERE id=?", ("Angel Capital Staging", rid))
        page.goto(test_app["base_url"] + "/?days=30")
        row = page.locator("#sessionChartText .chart-text-row", has_text=re.compile(r"^Angel Haven:"))
        expect(row).not_to_contain_text("Escalation")

        page.locator('#siteShowChips .site-show-chip[data-show="escalation"]').click()
        expect(row).to_contain_text("Escalation 25%, 2 of 8 sites")

        page.locator("#siteShipChips .site-ship-chip", has_text="Golem").click()
        expect(row).to_contain_text("Escalation 25%, 2 of 8 sites")
        # ux-reviewer finding: with a ship chosen, the row's own site count is ship-filtered but
        # the escalation count never is - the "all ships" qualifier says so instead of two
        # unexplained "N sites" in one sentence.
        expect(row).to_contain_text("Escalation 25%, 2 of 8 sites, all ships")
    finally:
        cleanup(db, made)
        db.close()


def test_drop_rate_zero_percent_when_offered_but_none_recorded(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins in (10, 30, 50):
                made.append(seed_site(db, "Angel Hub", f"datetime('now','-{mins} minutes')", 10 * MIN))
        page.goto(test_app["base_url"] + "/?days=30&show=escalation")
        row = page.locator("#sessionChartText .chart-text-row", has_text=re.compile(r"^Angel Hub:"))
        expect(row).to_contain_text("Escalation 0%, 0 of 3 sites")
    finally:
        cleanup(db, made)
        db.close()


def test_drop_rate_says_no_escalation_offered_for_unlisted_site_type(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins in (10, 30, 50, 70):
                made.append(seed_site(db, "Angel Burrow", f"datetime('now','-{mins} minutes')", 10 * MIN))
        page.goto(test_app["base_url"] + "/?days=30&show=escalation")
        row = page.locator("#sessionChartText .chart-text-row", has_text=re.compile(r"^Angel Burrow:"))
        expect(row).to_contain_text("no escalation offered for this site type")
    finally:
        cleanup(db, made)
        db.close()


def test_corp_per_ship_empty_states_and_matched_row(page, test_app):
    """CORP_PER_SHIP: matched by ship name on both sides. Golem has a corp row for Haven but
    the pilot flies Vargur there - the ship-specific empty text and its all-ships value; Hub has
    no corp row from any ship under Ishtar, and none at all under All ships."""
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            sid, rid = seed_site(db, "Angel Haven", "datetime('now','-10 minutes')", 10 * MIN)
            made.append((sid, rid))
            set_run_ship_for_main(db, rid, "Vargur")
            sid, rid = seed_site(db, "Angel Hub", "datetime('now','-70 minutes')", 10 * MIN)
            made.append((sid, rid))
            set_run_ship_for_main(db, rid, "Ishtar")
        make_corp_active(test_app)
        stub_corp(page, corp_body(
            "ok", corporation_id=98000001, corporation_name="Test Corp",
            ship_sites=[{"site": "Angel Haven", "ship": "Golem", "runs": 1, "avg_isk_hr": 61_000_000}],
        ))

        page.goto(test_app["base_url"] + "/?days=30&ship=Vargur&show=corp")
        haven_row = page.locator("#corpCompareNote")
        expect(haven_row).to_contain_text("No corp data for your ship at this site type")
        expect(haven_row).to_contain_text("All corp ships: ~61.0M/h (1 run, too few), bounty only, per pilot")
        expect(page.locator(".chart-type-corp")).to_have_count(0)

        page.goto(test_app["base_url"] + "/?days=30&ship=Ishtar&show=corp")
        hub_row = page.locator("#corpCompareNote")
        expect(hub_row).to_have_text("Angel Hub: No corp data for your ship at this site type.")

        page.goto(test_app["base_url"] + "/?days=30&ship=Vargur&show=corp")
        page.locator("#siteShipChips .site-ship-chip", has_text="All ships").click()
        all_text = page.locator("#corpCompareNote").inner_text()
        assert "corp ~61.0M/h (1 run, too few)" in all_text
        assert "Angel Hub: No corp data for this site type." in all_text
    finally:
        cleanup(db, made)
        db.close()


# ---- BATCH_7 of followup-2: PHONE (DESIGN.PHONE) - #siteList stands in for the chart below 700px ----

def test_phone_list_shows_newest_sites_with_ship_name_and_escalation(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins in range(0, 220, 20):
                made.append(seed_site(db, "Angel Haven", f"datetime('now','-{mins} minutes')", 10 * MIN))
            made.append(seed_site(db, "Angel Hub", "datetime('now','-10 minutes')", 20 * MIN,
                                   escalation_status="Sold", escalation_value=5 * MIN))
            sid, rid = made[-1]
            set_run_ship_for_main(db, rid, "Vargur")
        page.set_viewport_size({"width": 375, "height": 800})
        page.goto(test_app["base_url"] + "/?days=30")
        expect(page.locator("#sessionChart")).to_be_hidden()
        expect(page.locator("#totalIskStrip")).to_be_hidden()
        # default ship selection is the newest recorded ship, not "All ships" (DESIGN.SHIP.state);
        # select "All ships" explicitly to assert the unfiltered list first.
        page.locator("#siteShipChips .site-ship-chip", has_text="All ships").click()
        rows = page.locator("#siteList .site-list-row")
        expect(rows).to_have_count(10)
        esc_row = rows.filter(has_text="Angel Hub")
        expect(esc_row).to_contain_text("Vargur")
        expect(esc_row).to_contain_text("incl.")
        expect(esc_row).to_contain_text("escalation")
        # single-ship selection: the ship name is dropped from the row (DESIGN.PHONE.list)
        page.locator("#siteShipChips .site-ship-chip", has_text="Vargur").click()
        expect(page.locator("#siteList .site-list-row").filter(has_text="Angel Hub")).not_to_contain_text("Vargur")
        # the totalIskPanel stays visible with its sum, heading and note; only its bars are hidden
        expect(page.locator("#totalIskPanel")).to_be_visible()
        expect(page.locator("#totalIskValue")).to_be_visible()
        caption = page.locator("#siteListCaption")
        expect(caption).to_be_visible()
        expect(caption).to_contain_text("One bar = one site, newest first")
        expect(caption).not_to_contain_text("dot")
        expect(caption).not_to_contain_text("line")
        # Gap to average, All-sites trend and Split total ISK chips are hidden; others stay
        shown = page.locator("#siteShowChips .site-show-chip")
        expect(shown.filter(has_text="Gap to average")).to_be_hidden()
        expect(shown.filter(has_text="All-sites trend")).to_be_hidden()
        expect(shown.filter(has_text="Split total ISK")).to_be_hidden()
        expect(shown.filter(has_text="Escalation")).to_be_visible()
        expect(page.locator("#siteTypeChips .site-type-chip").first).to_be_visible()
        body_width = page.evaluate("document.documentElement.scrollWidth")
        assert body_width <= 376, body_width
    finally:
        cleanup(db, made)
        db.close()


def test_phone_list_provisional_dashed_and_empty_state(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            made.append(seed_site(db, "Angel Haven", "datetime('now','-10 minutes')", 10 * MIN, synced=False))
        page.set_viewport_size({"width": 375, "height": 800})
        page.goto(test_app["base_url"] + "/?days=30")
        row = page.locator("#siteList .site-list-row").first
        expect(row).to_have_class(re.compile("provisional"))
        expect(row).to_contain_text("waiting for ESI")
        expect(page.locator("#siteList .site-list-bar-dashed")).to_have_count(1)
    finally:
        cleanup(db, made)
        db.close()
    # no sites at all: the empty text, and 0 ISK on the strip
    page.goto(test_app["base_url"] + "/?days=30")
    expect(page.locator("#siteList")).to_contain_text("Complete a ratting session to see this chart.")
    expect(page.locator("#totalIskValue")).to_have_text("0.0M ISK")


def test_phone_list_turns_back_to_chart_at_desktop_width(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            for mins in (10, 30, 50):
                made.append(seed_site(db, "Angel Haven", f"datetime('now','-{mins} minutes')", 10 * MIN))
        page.set_viewport_size({"width": 375, "height": 800})
        page.goto(test_app["base_url"] + "/?days=30")
        expect(page.locator("#sessionChart")).to_be_hidden()
        page.set_viewport_size({"width": 900, "height": 800})
        expect(page.locator("#sessionChart")).to_be_visible()
        expect(page.locator("#sessionChart .site-dot")).to_have_count(3)
        expect(page.locator("#siteList")).to_be_hidden()
    finally:
        cleanup(db, made)
        db.close()
