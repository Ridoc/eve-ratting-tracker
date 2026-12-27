import json
import sqlite3
import time
from datetime import datetime, timezone

from playwright.sync_api import expect

CONSENT_PHRASES = [
    "Corp mates logged into this tracker who are currently in your same player corporation",
    "is the one corporation their own Corp page shows",
    "sites completed, ratting time, bounty ISK, bounty ISK/h, best ISK/h, top site, ship types flown",
    "This includes your history from before you opted in and from earlier corporations",
    "Also shares the fit labels you typed per ship",
    "The pasted EFT fitting text itself is never shared",
    "Wallet, ESS, loot/salvage, escalations and rare spawns, notes, systems/locations",
    "Corp members may be able to infer which characters fly together",
    "Characters in an NPC corporation are never shared",
    "Takes effect immediately",
    "your earliest-connected character who is in a player corporation and has synced recently",
]


def base_url(page):
    from urllib.parse import urlsplit
    u = urlsplit(page.url)
    return f"{u.scheme}://{u.netloc}"


def goto_settings(page):
    page.goto(base_url(page) + "/settings/corp-sharing")
    expect(page.locator(".corp-sharing-card")).to_be_visible()


def set_character_row(test_app, cid, **fields):
    db = test_app["work"] / "ratting_tracker.db"
    sets = ",".join(f"{k}=?" for k in fields)
    with sqlite3.connect(db) as c:
        c.execute(f"UPDATE characters SET {sets} WHERE character_id=?", (*fields.values(), cid))


def get_character_row(test_app, cid):
    db = test_app["work"] / "ratting_tracker.db"
    with sqlite3.connect(db) as c:
        c.row_factory = sqlite3.Row
        return c.execute(
            "SELECT share_corp_stats,share_corp_fits FROM characters WHERE character_id=?", (cid,)
        ).fetchone()


def make_active(test_app, cid=90000001, corp_id=98000001):
    set_character_row(
        test_app, cid,
        corporation_id=corp_id,
        last_esi_sync=datetime.now(timezone.utc).isoformat(),
    )


def test_corp_sharing_toggle_defaults_off_and_persists(page, test_app):
    make_active(test_app)
    goto_settings(page)
    toggle = page.locator("#corp-share-90000001")
    expect(toggle).to_have_attribute("aria-checked", "false")

    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "true")
    # the toggle flips optimistically; the server write lands a moment later
    for _ in range(50):
        if get_character_row(test_app, 90000001)["share_corp_stats"] == 1:
            break
        page.wait_for_timeout(100)
    assert get_character_row(test_app, 90000001)["share_corp_stats"] == 1

    goto_settings(page)
    expect(page.locator("#corp-share-90000001")).to_have_attribute("aria-checked", "true")

    page.locator("#corp-share-90000001").click()
    expect(page.locator("#corp-share-90000001")).to_have_attribute("aria-checked", "false")
    for _ in range(50):
        if get_character_row(test_app, 90000001)["share_corp_stats"] == 0:
            break
        page.wait_for_timeout(100)
    assert get_character_row(test_app, 90000001)["share_corp_stats"] == 0

    goto_settings(page)
    expect(page.locator("#corp-share-90000001")).to_have_attribute("aria-checked", "false")


def test_fit_toggle_visibility_and_persistence(page, test_app):
    make_active(test_app)
    goto_settings(page)
    share = page.locator("#corp-share-90000001")
    fits = page.locator("#corp-fits-90000001")

    expect(fits).to_have_count(0)

    share.click()
    expect(share).to_have_attribute("aria-checked", "true")
    expect(fits).to_have_count(1)
    expect(fits).to_have_attribute("aria-checked", "false")

    fits.click()
    expect(fits).to_have_attribute("aria-checked", "true")
    row = get_character_row(test_app, 90000001)
    assert row["share_corp_fits"] == 1

    goto_settings(page)
    expect(page.locator("#corp-fits-90000001")).to_have_attribute("aria-checked", "true")

    page.locator("#corp-share-90000001").click()
    expect(page.locator("#corp-share-90000001")).to_have_attribute("aria-checked", "false")
    expect(page.locator("#corp-fits-90000001")).to_have_count(0)
    row = get_character_row(test_app, 90000001)
    assert row["share_corp_stats"] == 0 and row["share_corp_fits"] == 0

    goto_settings(page)
    expect(page.locator("#corp-fits-90000001")).to_have_count(0)
    page.locator("#corp-share-90000001").click()
    expect(page.locator("#corp-fits-90000001")).to_have_attribute("aria-checked", "false")


def test_toggle_revert_and_error_shown_on_server_failure(page, test_app):
    make_active(test_app)
    goto_settings(page)
    toggle = page.locator("#corp-share-90000001")
    expect(toggle).to_have_attribute("aria-checked", "false")

    page.route(
        "**/api/character/*/corp-sharing",
        lambda route: route.fulfill(status=500, content_type="application/json", body='{"ok":false}'),
    )
    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "false")
    expect(page.locator(".corp-sharing-card .setting-row-error")).to_contain_text("Could not update")
    row = get_character_row(test_app, 90000001)
    assert row["share_corp_stats"] == 0


def test_turning_sharing_off_reverts_fit_toggle_too_on_server_failure(page, test_app):
    make_active(test_app)
    goto_settings(page)
    share = page.locator("#corp-share-90000001")
    share.click()
    expect(share).to_have_attribute("aria-checked", "true")
    fits = page.locator("#corp-fits-90000001")
    fits.click()
    expect(fits).to_have_attribute("aria-checked", "true")

    page.route(
        "**/api/character/*/corp-sharing",
        lambda route: route.fulfill(status=500, content_type="application/json", body='{"ok":false}'),
    )
    share.click()
    expect(share).to_have_attribute("aria-checked", "true")
    expect(page.locator("#corp-fits-90000001")).to_have_attribute("aria-checked", "true")
    row = get_character_row(test_app, 90000001)
    assert row["share_corp_stats"] == 1 and row["share_corp_fits"] == 1


def test_second_users_opted_in_character_never_appears_on_settings_or_api(page, test_app):
    db = test_app["work"] / "ratting_tracker.db"
    now = int(time.time())
    with sqlite3.connect(db) as c:
        c.execute("INSERT INTO users(id,created_at,primary_character_id) VALUES(9001,?,90099001)", (now,))
        c.execute("INSERT INTO account_sync_state(user_id) VALUES(9001)")
        c.execute(
            """INSERT INTO characters(user_id,character_id,name,access_token,refresh_token,
                expires_at,connected_at,corporation_id,share_corp_stats,last_esi_sync)
            VALUES(9001,90099001,'Rival Corpmate','t','r',4102444800,?,98000001,1,?)""",
            (datetime.now(timezone.utc).isoformat(), datetime.now(timezone.utc).isoformat()),
        )
    try:
        make_active(test_app)
        goto_settings(page)
        expect(page.locator(".corp-sharing-card")).not_to_contain_text("Rival Corpmate")
        body = page.evaluate("() => fetch('/api/corp-sharing').then(r => r.json())")
        names = [c["name"] for c in body["characters"]]
        assert "Rival Corpmate" not in names
    finally:
        with sqlite3.connect(db) as c:
            c.execute("DELETE FROM characters WHERE user_id=9001")
            c.execute("DELETE FROM auth_sessions WHERE user_id=9001")
            c.execute("DELETE FROM account_sync_state WHERE user_id=9001")
            c.execute("DELETE FROM users WHERE id=9001")


def test_consent_card_contains_every_required_disclosure(page, test_app):
    make_active(test_app)
    goto_settings(page)
    page.locator(".consent-details summary").click()
    card_text = page.locator(".corp-sharing-card").inner_text()
    for phrase in CONSENT_PHRASES:
        assert phrase in card_text, f"missing consent copy: {phrase!r}"


def test_npc_corporation_shows_notice_and_no_toggle(page, test_app):
    set_character_row(
        test_app, 90000001,
        corporation_id=1000167,
        last_esi_sync=datetime.now(timezone.utc).isoformat(),
    )
    goto_settings(page)
    expect(page.locator(".corp-sharing-card")).to_contain_text("Not shared while in an NPC corporation")
    expect(page.locator("#corp-share-90000001")).to_have_count(0)


def test_security_access_card_shows_corp_sharing_row(page, test_app):
    page.goto(base_url(page) + "/settings")  # Preferences tab; the sharing card itself lives on /settings/corp-sharing
    row = page.locator(".setting-row", has_text="Corp sharing")
    expect(row).to_contain_text("Off by default, opt-in per character")


def test_corp_sharing_load_failure_shows_error_not_fake_empty_state(page, test_app):
    page.route(
        "**/api/corp-sharing",
        lambda route: route.fulfill(status=500, content_type="application/json", body='{"ok":false}'),
    )
    goto_settings(page)
    card = page.locator(".corp-sharing-card")
    expect(card).to_contain_text("Couldn't load sharing settings")
    expect(card).not_to_contain_text("Connect a character to configure corp sharing")
    retry = page.locator(".corp-sharing-card button", has_text="Retry")
    expect(retry).to_have_count(1)

    page.unroute("**/api/corp-sharing")
    retry.click()
    expect(page.locator("#corp-share-90000001, .corp-sharing-card")).to_be_visible()
    expect(card).not_to_contain_text("Couldn't load sharing settings")


def test_pending_verification_shows_notice_and_no_toggle(page, test_app):
    # corporation_id is NULL by default (clean_runtime_data resets it) -> pending.
    goto_settings(page)
    expect(page.locator(".corp-sharing-card")).to_contain_text("Pending EVE verification")
    expect(page.locator("#corp-share-90000001")).to_have_count(0)


def test_stale_sync_shows_notice_with_sync_now_action_and_no_toggle(page, test_app):
    set_character_row(
        test_app, 90000001,
        corporation_id=98000001,
        last_esi_sync="2020-01-01T00:00:00+00:00",
    )
    goto_settings(page)
    expect(page.locator(".corp-sharing-card")).to_contain_text("Sync ESI to share")
    expect(page.locator("#corp-share-90000001")).to_have_count(0)
    expect(page.locator(".corp-sharing-card button", has_text="Sync Now")).to_have_count(1)


def goto_corp(page, days=None):
    url = base_url(page) + "/history/corp" + (f"?days={days}" if days else "")
    page.goto(url)
    expect(page.locator(".corp-page-card")).to_be_visible()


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


def test_corp_compare_tab_replaces_nav_item(page, test_app):
    base = base_url(page)
    for path in ["/", "/dashboard", "/history", "/history/corp", "/pilots/progression", "/settings", "/statistics"]:
        page.goto(base + path)
        expect(page.locator(".side-nav a", has_text="Corp")).to_have_count(0)
    for path in ["/history", "/history/corp"]:
        page.goto(base + path)
        tab = page.locator(".section-tabs a", has_text="Corp compare")
        expect(tab).to_have_attribute("href", "/history/corp")


def test_corp_page_unverified_state(page, test_app):
    stub_corp(page, corp_body("unverified"))
    goto_corp(page)
    expect(page.locator(".corp-page-card")).to_contain_text("Couldn't verify your corporation")
    expect(page.locator(".metric-grid")).to_have_count(0)


def test_corp_page_no_player_corp_state(page, test_app):
    stub_corp(page, corp_body("no_player_corp"))
    goto_corp(page)
    expect(page.locator(".corp-page-card")).to_contain_text(
        "None of your characters are currently in a player corporation"
    )
    expect(page.locator(".corp-page-card a", has_text="Open Settings")).to_have_count(1)


def test_corp_page_load_failure_shows_retry_that_recovers(page, test_app):
    page.route(
        "**/api/corp*",
        lambda route: route.fulfill(status=500, content_type="application/json", body='{"ok":false}'),
    )
    goto_corp(page)
    expect(page.locator(".corp-page-card")).to_contain_text("Couldn't load corp activity")
    retry = page.locator(".corp-page-card button", has_text="Retry")
    expect(retry).to_have_count(1)

    page.unroute("**/api/corp*")
    stub_corp(page, corp_body("ok", corporation_id=98000001, corporation_name="Test Corp"))
    retry.click()
    expect(page.locator(".corp-page-card")).to_contain_text("Test Corp")
    expect(page.locator(".corp-page-card")).not_to_contain_text("Couldn't load corp activity")


def test_corp_page_disabled_state(page, test_app):
    page.route(
        "**/api/corp*",
        lambda route: route.fulfill(status=404, content_type="application/json", body='{"detail":"Not Found"}'),
    )
    goto_corp(page)
    expect(page.locator(".corp-page-card")).to_contain_text("Corp sharing is disabled on this server")


def test_corp_page_ok_but_no_activity_shows_no_activity_message_and_settings_link(page, test_app):
    stub_corp(page, corp_body("ok", corporation_id=98000001, corporation_name="Test Corp"))
    goto_corp(page)
    expect(page.locator(".corp-page-card")).to_contain_text("No shared activity in the last 30 days")
    expect(page.locator(".corp-page-card a", has_text="Open Settings")).to_have_count(1)
    expect(page.locator(".metric-grid")).to_have_count(0)


def test_corp_page_ok_renders_header_metrics_tables_and_no_corp_selector(page, test_app):
    body = corp_body(
        "ok", corporation_id=98000001, corporation_name="Test Corp",
        summary={"pilots": 2, "sites": 5, "seconds": 9000, "bounty": 500000000, "avg_isk_hr": 200000000},
        pilots=[
            {"character_id": 1, "name": "Pilot One", "sites": 3, "seconds": 5400, "bounty": 300000000,
             "avg_isk_hr": 200000000, "best_isk_hr": 250000000, "top_site": "Angel Haven", "top_ship": "Ishtar",
             "fits": [{"ship_type_id": 1, "ship": "Ishtar", "fit_label": "Ratting fit", "sites": 3, "avg_isk_hr": 200000000}]},
            {"character_id": 2, "name": "Pilot Two", "sites": 2, "seconds": 3600, "bounty": 200000000,
             "avg_isk_hr": 200000000, "best_isk_hr": 210000000, "top_site": "Angel Hub", "top_ship": "Gila",
             "fits": []},
        ],
        ships=[{"ship_type_id": 1, "ship": "Ishtar", "pilots": 1, "runs": 3, "avg_duration": 1800, "avg_isk_hr": 200000000}],
        ship_sites=[{"ship_type_id": 1, "ship": "Ishtar", "site": "Angel Haven", "pilots": 1, "runs": 3, "avg_duration": 1800, "avg_isk_hr": 200000000}],
    )
    stub_corp(page, body)
    goto_corp(page)
    expect(page.locator(".corp-page-card h2")).to_have_text("Test Corp")
    expect(page.locator(".metric-grid")).to_be_visible()
    expect(page.locator("table", has_text="Pilot One").first).to_be_visible()
    expect(page.locator("table", has_text="Pilot Two").first).to_be_visible()
    expect(page.get_by_text("Ratting fit")).to_be_visible()
    assert "?corp=" not in page.content()
    assert page.locator("select").count() == 0


def test_corp_page_no_pilots_share_fits_shows_empty_state(page, test_app):
    body = corp_body(
        "ok", corporation_id=98000001, corporation_name="Test Corp",
        summary={"pilots": 1, "sites": 2, "seconds": 3600, "bounty": 100000000, "avg_isk_hr": 100000000},
        pilots=[{"character_id": 1, "name": "Pilot One", "sites": 2, "seconds": 3600, "bounty": 100000000,
                 "avg_isk_hr": 100000000, "best_isk_hr": 100000000, "top_site": "Angel Haven", "top_ship": "Ishtar",
                 "fits": []}],
    )
    stub_corp(page, body)
    goto_corp(page)
    expect(page.get_by_text("No pilots share fit labels.")).to_be_visible()


def test_corp_page_fit_label_xss_renders_as_text(page, test_app):
    evil = "<img src=x onerror=window.__xss=1>"
    body = corp_body(
        "ok", corporation_id=98000001, corporation_name="Test Corp",
        summary={"pilots": 1, "sites": 1, "seconds": 1800, "bounty": 50000000, "avg_isk_hr": 100000000},
        pilots=[{"character_id": 1, "name": "Pilot One", "sites": 1, "seconds": 1800, "bounty": 50000000,
                 "avg_isk_hr": 100000000, "best_isk_hr": 100000000, "top_site": "Angel Haven", "top_ship": "Ishtar",
                 "fits": [{"ship_type_id": 1, "ship": "Ishtar", "fit_label": evil, "sites": 1, "avg_isk_hr": 100000000}]}],
    )
    stub_corp(page, body)
    goto_corp(page)
    expect(page.get_by_text(evil)).to_be_visible()
    assert page.evaluate("() => window.__xss") is None


def test_corp_page_header_card_does_not_stretch_to_full_screen(page, test_app):
    body = corp_body(
        "ok", corporation_id=98000001, corporation_name="Test Corp",
        summary={"pilots": 1, "sites": 3, "seconds": 5400, "bounty": 300000000, "avg_isk_hr": 200000000},
        pilots=[{"character_id": 1, "name": "Pilot One", "sites": 3, "seconds": 5400, "bounty": 300000000,
                 "avg_isk_hr": 200000000, "best_isk_hr": 250000000, "top_site": "Angel Haven", "top_ship": "Ishtar",
                 "fits": []}],
        ships=[{"ship_type_id": 1, "ship": "Ishtar", "pilots": 1, "runs": 3, "avg_duration": 1800, "avg_isk_hr": 200000000}],
        ship_sites=[],
    )
    stub_corp(page, body)
    page.set_viewport_size({"width": 1400, "height": 900})
    goto_corp(page)
    expect(page.locator(".corp-page-card h2")).to_have_text("Test Corp")
    assert page.locator(".corp-page-card").bounding_box()["height"] < 300
    assert page.locator(".metric-grid").bounding_box()["y"] < 450  # first screen, not a page below
