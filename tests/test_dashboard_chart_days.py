"""Dashboard 'Ratting ISK per Hour' plots one point per DAY (sessions of a day merged), and the
History bounty cell keeps its trust badge clear of the breakdown underline."""
import sqlite3

from playwright.sync_api import expect

MIN = 1_000_000
FMT = "strftime('%Y-%m-%dT%H:%M:%S+00:00',{})"


def seed_session(c, end_expr, bounty):
    """One completed session holding one completed 1h site that ended at `end_expr` (SQLite datetime expr)."""
    end, start = FMT.format(end_expr), FMT.format(end_expr.replace(")", ",'-1 hours')", 1) if end_expr.startswith("datetime(") else end_expr)
    sid = c.execute(f"INSERT INTO sessions(user_id,started_at,ended_at,status) VALUES(1,{start},{end},'complete')").lastrowid
    rid = c.execute("INSERT INTO runs(user_id,anomaly,started_at,ended_at,participants_json,status,combined_bounty,system_name,ships_json,session_id) "
                    f"VALUES(1,'Angel Haven',{start},{end},'[90000001]','complete',?,'W-16DY','[]',?)", (bounty, sid)).lastrowid
    return sid, rid


def test_chart_merges_sessions_of_a_day_and_badge_clears_underline(page, test_app):
    db = sqlite3.connect(test_app["work"] / "ratting_tracker.db")
    made = []
    try:
        with db:
            # three sessions ended within the last hour (same local day unless the test runs right at midnight), one 5 days ago
            for mins, b in ((5, 10 * MIN), (25, 20 * MIN), (45, 30 * MIN)):
                made.append(seed_session(db, f"datetime('now','-{mins} minutes')", b))
            made.append(seed_session(db, "datetime('now','-5 days')", 40 * MIN))
        page.goto(test_app["base_url"] + "/?days=30")
        expect(page.locator("canvas").first).to_be_visible()
        days = page.evaluate("window.SESSION_CHART_DATA")
        mine = [d for d in days if d["sessions"] >= 1 and d["sites"] == d["sessions"]]
        merged = [d for d in mine if d["sessions"] == 3] or [d for d in mine if d["sessions"] == 2]  # tolerate a midnight split
        assert merged, days
        d = merged[0]
        if d["sessions"] == 3:
            assert d["bounty"] == 60 * MIN and d["sites"] == 3
            assert round(d["ratting_isk_hr"]) == round(60 * MIN / 3)  # 60M over 3h, not three separate points
            assert d["duration_seconds"] == 3 * 3600
        # no two points share a calendar day
        labels = [x["date"] for x in days]
        assert len(labels) == len(set(labels)), labels

        page.goto(test_app["base_url"] + "/history")
        badge = page.locator("td > .breakdown + .trust-badge").first
        expect(badge).to_be_visible()
        trig = page.locator("td > .breakdown .breakdown-trigger").first.bounding_box()
        b = badge.bounding_box()
        assert b["y"] >= trig["y"] + trig["height"] - 1, (trig, b)
    finally:
        with db:
            for sid, rid in made:
                db.execute("DELETE FROM runs WHERE id=?", (rid,))
                db.execute("DELETE FROM sessions WHERE id=?", (sid,))
        db.close()
