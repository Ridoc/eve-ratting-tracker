import csv
import io
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect

XSS_PAYLOAD = "<img src=x onerror=window.__xss=1>"
ROOT = Path(__file__).resolve().parents[1]
SITE_A = "Angel Hub"
SITE_B = "Angel Haven"


def base_url(page):
    from urllib.parse import urlsplit
    u = urlsplit(page.url)
    return f"{u.scheme}://{u.netloc}"


def ship_json(name="Gila"):
    return json.dumps([{
        "character_id": 90000001, "character": "Playwright Pilot",
        "ship_type_id": 17715, "ship": name, "ship_source": "manual",
        "fit_label": "", "fit_eft": None,
    }])


def seed_run(test_app, *, anomaly=SITE_A, bounty=10_000_000, minutes_ago=30,
             duration_min=10, ships_json="[]", system="W-16DY"):
    """Insert a completed run; timestamps are relative to now so nothing ages out."""
    db = test_app["work"] / "ratting_tracker.db"
    now = datetime.now(timezone.utc)
    end = now - timedelta(minutes=minutes_ago)
    start = end - timedelta(minutes=duration_min)
    with sqlite3.connect(db) as c:
        cur = c.execute(
            """INSERT INTO runs(user_id,
                anomaly,variant,started_at,ended_at,participants_json,notes,status,
                combined_bounty,system_name,ships_json,paused_seconds,esi_synced_at
            ) VALUES(1,?,?,?,?,?,?, 'complete',?,?,?,?,?)""",
            (anomaly, "Default", start.isoformat(), end.isoformat(), "[90000001]", "",
             bounty, system, ships_json, 0, end.isoformat()),
        )
        return cur.lastrowid


def seed_many(test_app, n_a=35, n_b=2):
    a = [seed_run(test_app, anomaly=SITE_A, bounty=1_000_000 + i * 100_000,
                  minutes_ago=10 + i) for i in range(n_a)]
    b = [seed_run(test_app, anomaly=SITE_B, bounty=500_000 + i * 100_000,
                  minutes_ago=5 + i) for i in range(n_b)]
    return a, b


def goto_history(page, query="days=30"):
    page.goto(base_url(page) + "/history?" + query)
    expect(page.locator("#root .history-main")).to_be_visible()


def run_table(page):
    return page.locator(".history-main table").first


def th(page, label):
    return run_table(page).locator("thead th").filter(has_text=re.compile(label))


def row_ids(page):
    ids = page.locator(".history-main table").first.locator("tbody tr[id^=runRow]").evaluate_all(
        "els => els.map(e => Number(e.id.replace('runRow','')))")
    return ids


def query_of(page):
    return {k: v[0] for k, v in parse_qs(urlparse(page.url).query).items()}


def count_text(page):
    return page.locator(".history-main .history-page-count").first


# ---- sorting -------------------------------------------------------------

def test_isk_hr_header_sorts_desc_then_asc(page, test_app):
    ids = [seed_run(test_app, bounty=b, minutes_ago=10 + i)
           for i, b in enumerate([2_000_000, 9_000_000, 5_000_000])]
    low, high, _mid = ids[0], ids[1], ids[2]
    goto_history(page)
    link = th(page, "ISK/hr").locator("a.sort-link")
    expect(link).to_have_count(1)
    link.click()
    expect(page).to_have_url(re.compile(r"sort=isk_hr"))
    q = query_of(page)
    assert q["sort"] == "isk_hr" and q["dir"] == "desc"
    expect(page.locator("tbody tr[id^=runRow]").first).to_have_attribute("id", f"runRow{high}")
    assert row_ids(page)[-1] == low

    th(page, "ISK/hr").locator("a.sort-link").click()
    expect(page).to_have_url(re.compile(r"dir=asc"))
    assert query_of(page)["dir"] == "asc"
    expect(page.locator("tbody tr[id^=runRow]").first).to_have_attribute("id", f"runRow{low}")


def test_anomaly_header_first_click_is_asc(page, test_app):
    seed_run(test_app, anomaly="Zeta Site", minutes_ago=10)
    first = seed_run(test_app, anomaly="Alpha Site", minutes_ago=20)
    goto_history(page)
    th(page, "Anomaly").locator("a.sort-link").click()
    expect(page).to_have_url(re.compile(r"sort=site"))
    assert query_of(page)["dir"] == "asc"
    expect(page.locator("tbody tr[id^=runRow]").first).to_have_attribute("id", f"runRow{first}")


def test_th_aria_sort_values(page, test_app):
    seed_run(test_app)
    goto_history(page, "days=30&sort=isk_hr&dir=desc")
    expect(th(page, "ISK/hr")).to_have_attribute("aria-sort", "descending")
    expect(th(page, "Anomaly")).to_have_attribute("aria-sort", "none")
    goto_history(page, "days=30&sort=isk_hr&dir=asc")
    expect(th(page, "ISK/hr")).to_have_attribute("aria-sort", "ascending")


# ---- filters -------------------------------------------------------------

def test_site_select_apply_filters_rows_and_count(page, test_app):
    a, b = seed_many(test_app, n_a=3, n_b=2)
    goto_history(page)
    expect(count_text(page)).to_have_text("5 runs")
    page.locator("form.history-filterbar select[name=site]").select_option(SITE_A)
    page.locator("form.history-filterbar button[type=submit]", has_text="Apply").click()
    expect(page).to_have_url(re.compile(r"site="))
    expect(count_text(page)).to_have_text("3 of 5 runs")
    assert set(row_ids(page)) == set(a)


def test_ship_select_apply_filters_rows(page, test_app):
    gila = seed_run(test_app, ships_json=ship_json("Gila"), minutes_ago=10)
    seed_run(test_app, ships_json=ship_json("Praxis"), minutes_ago=20)
    seed_run(test_app, ships_json="[]", minutes_ago=30)
    goto_history(page)
    page.locator("form.history-filterbar select[name=ship]").select_option("Gila")
    page.locator("form.history-filterbar button[type=submit]", has_text="Apply").click()
    expect(page).to_have_url(re.compile(r"ship=Gila"))
    expect(count_text(page)).to_have_text("1 of 3 runs")
    assert row_ids(page) == [gila]


def test_date_range_excludes_older_run(page, test_app):
    recent = seed_run(test_app, minutes_ago=10)
    seed_run(test_app, minutes_ago=60 * 24 * 10)
    goto_history(page, "days=30")
    today = page.evaluate(
        "() => { const d=new Date(); const p=n=>String(n).padStart(2,'0');"
        " return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())}` }")
    page.locator("form.history-filterbar input[name=date_from]").fill(today)
    page.locator("form.history-filterbar input[name=date_to]").fill(today)
    page.locator("form.history-filterbar button[type=submit]", has_text="Apply").click()
    expect(page).to_have_url(re.compile(r"date_from="))
    q = query_of(page)
    assert q["date_from"] == today and q["date_to"] == today and "tzo" in q
    expect(count_text(page)).to_have_text("1 of 2 runs")
    assert row_ids(page) == [recent]


def test_text_filter_and_clear_link_reset(page, test_app):
    seed_many(test_app, n_a=2, n_b=2)
    goto_history(page, f"days=30&site={SITE_A}")
    expect(count_text(page)).to_have_text("2 of 4 runs")
    clear = page.locator("form.history-filterbar").get_by_role("link", name="Clear")
    expect(clear).to_have_count(1)
    clear.click()
    expect(count_text(page)).to_have_text("4 runs")
    assert "site" not in query_of(page)
    expect(page.locator("form.history-filterbar select[name=site]")).to_have_value("")


def test_empty_state_when_filter_matches_nothing(page, test_app):
    seed_run(test_app)
    goto_history(page, "days=30&q=zzz-no-such-run")
    expect(page.locator(".history-main .empty")).to_have_text(
        re.compile(r"No runs match these filters\."))
    assert page.locator("tbody tr[id^=runRow]").count() == 0
    # empty state lives outside tbody
    assert page.locator(".history-main tbody .empty").count() == 0


def test_q_xss_payload_is_inert_and_echoed_as_value(page, test_app):
    seed_run(test_app)
    goto_history(page, "days=30&q=" + XSS_PAYLOAD.replace("<", "%3C").replace(">", "%3E"))
    page.wait_for_timeout(500)
    assert page.evaluate("window.__xss") is None
    expect(page.locator("form.history-filterbar input[name=q]")).to_have_value(XSS_PAYLOAD)


# ---- paging --------------------------------------------------------------

def test_filtered_paging_keeps_filters(page, test_app):
    seed_many(test_app, n_a=35, n_b=2)
    goto_history(page, f"days=30&site={SITE_A}")
    runs_pager = page.locator("[data-pagination=runs]")
    expect(runs_pager.locator(".page-label")).to_have_text("Page 1 of 2")
    expect(count_text(page)).to_have_text("35 of 37 runs")
    assert page.locator("tbody tr[id^=runRow]").count() == 30
    runs_pager.get_by_role("link", name="Next →").click()
    expect(page).to_have_url(re.compile(r"run_page=2"))
    q = query_of(page)
    assert q["site"] == SITE_A and q["run_page"] == "2"
    expect(runs_pager.locator(".page-label")).to_have_text("Page 2 of 2")
    assert page.locator("tbody tr[id^=runRow]").count() == 5
    expect(runs_pager.get_by_role("link", name="← Previous")).to_have_count(1)


def test_day_toggle_links_keep_filters_and_sort(page, test_app):
    seed_run(test_app)
    goto_history(page, f"days=7&site={SITE_A}&sort=isk_hr&dir=asc")
    link = page.locator("form.history-filterbar").get_by_role("link", name="30 days")
    href = link.get_attribute("href")
    q = {k: v[0] for k, v in parse_qs(urlparse(href).query).items()}
    assert q["days"] == "30" and q["site"] == SITE_A
    assert q["sort"] == "isk_hr" and q["dir"] == "asc"
    seven = page.locator("form.history-filterbar").get_by_role("link", name="7 days")
    q7 = {k: v[0] for k, v in parse_qs(urlparse(seven.get_attribute("href")).query).items()}
    assert q7["site"] == SITE_A and q7["days"] == "7"


# ---- CSV link ------------------------------------------------------------

def test_csv_link_is_visible_anchor_with_filters_and_downloads_matches(page, test_app):
    a, b = seed_many(test_app, n_a=35, n_b=2)
    goto_history(page, f"days=30&site={SITE_A}&sort=isk_hr&dir=desc")
    link = page.locator("a.history-csv-link")
    expect(link).to_have_count(1)
    expect(link).to_have_text("Download CSV")
    assert page.locator("button.history-csv-link").count() == 0
    # the CSV export is an <a> and must stay visible
    page.wait_for_timeout(1000)
    expect(link).to_be_visible()
    href = link.get_attribute("href")
    assert href.startswith("/api/history/runs.csv")
    q = {k: v[0] for k, v in parse_qs(urlparse(href).query).items()}
    assert q["site"] == SITE_A and q["sort"] == "isk_hr" and q["dir"] == "desc"
    assert "run_page" not in q and "days" not in q
    body = page.evaluate("href => fetch(href).then(r => r.text())", href)
    rows = list(csv.DictReader(io.StringIO(body)))
    assert len(rows) == 35
    assert {r["site"] for r in rows} == {SITE_A}


# ---- legacy DOM contract (L1-L6) -----------------------------------------

def test_legacy_columns_and_td_th_alignment(page, test_app):
    seed_run(test_app, anomaly="Gila Site", ships_json=ship_json("Gila"), minutes_ago=10)
    seed_run(test_app, ships_json="[]", minutes_ago=20)
    goto_history(page)
    # new Ship column must exist alongside legacy-injected ones
    expect(th(page, r"^\s*Ship")).to_have_count(1)
    expect(th(page, "Escalation")).to_have_count(1)
    expect(th(page, "Rare Spawn")).to_have_count(1)
    # L2: the Escalation th is plain text
    # (no sort link or other child elements) and no "Bonus" th survives the rename.
    expect(th(page, "Bonus")).to_have_count(0)
    assert th(page, "Escalation").locator("*").count() == 0
    assert th(page, "Escalation").locator("a").count() == 0
    th_count = run_table(page).locator("thead th").count()
    rows = run_table(page).locator("tbody tr[id^=runRow]")
    assert rows.count() == 2
    for i in range(rows.count()):
        assert rows.nth(i).locator("td").count() == th_count  # L3


def test_first_cell_is_localized_date_and_ship_column_shows_names(page, test_app):
    rid = seed_run(test_app, ships_json=ship_json("Gila"), minutes_ago=10)
    goto_history(page)
    row = page.locator(f"#runRow{rid}")
    expect(row).to_be_visible()
    first = row.locator("td").first.inner_text().strip()
    assert first == "—"  # Session cell: this run has no session
    heads = run_table(page).locator("thead th").evaluate_all("els => els.map(e => e.textContent.trim())")
    date_idx = next(i for i, t in enumerate(heads) if t.startswith("Date"))
    date = row.locator("td").nth(date_idx).inner_text().strip()
    assert date not in ("", "—")
    assert re.search(r"\d", date)
    ship_idx = next(i for i, t in enumerate(heads) if t.startswith("Ship"))
    assert row.locator("td").nth(ship_idx).inner_text().strip() == "Gila"


def test_react_template_links_single_stylesheet_with_history_ledger_rules():
    html = (ROOT / "templates" / "react.html").read_text(encoding="utf-8")
    assert html.count('rel="stylesheet"') == 1 and '/static/app.css' in html
    assert "/* ---- history_ledger.css ---- */" in (ROOT / "static" / "app.css").read_text(encoding="utf-8")


def test_recent_escalation_dates_survive_sorted_view(page, test_app):
    """Each escalation row's date must stay the one of its own run when the run table is sorted differently."""
    db = test_app["work"] / "ratting_tracker.db"
    old = seed_run(test_app, anomaly="Angel Hub", ships_json="[]", bounty=90_000_000, minutes_ago=60 * 24 * 3)
    new = seed_run(test_app, anomaly="Angel Hub", ships_json="[]", bounty=1_000_000, minutes_ago=60)
    with sqlite3.connect(db) as c:
        for rid, name in ((old, "Old Fortress"), (new, "New Fortress")):
            c.execute("UPDATE runs SET escalation_name=?, escalation_status='Sold', escalation_sale_value=1000000 WHERE id=?", (name, rid))
    expected = {}
    goto_history(page)
    rows = page.locator(".escalation-list > div:not([hidden])")
    expect(rows).to_have_count(2)
    for i in range(2):
        expected[rows.nth(i).locator("b").inner_text()] = rows.nth(i).locator("time").inner_text()
    assert expected["Old Fortress"] != expected["New Fortress"]
    goto_history(page, "days=30&sort=bounty&dir=desc")  # page order is old-first, recency order is new-first
    page.wait_for_timeout(300)
    rows = page.locator(".escalation-list > div:not([hidden])")
    expect(rows).to_have_count(2)
    for i in range(2):
        assert rows.nth(i).locator("time").inner_text() == expected[rows.nth(i).locator("b").inner_text()]
    assert page.locator(".escalation-list > div[hidden]").count() == 6


def test_history_page_does_not_scroll_sideways(page, test_app):
    seed_run(test_app, ships_json=ship_json("Gila"), minutes_ago=10)
    for width in (1024, 375):
        page.set_viewport_size({"width": width, "height": 800})
        goto_history(page)
        page.wait_for_timeout(800)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), width
