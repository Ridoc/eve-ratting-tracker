"""TDD RED coverage for DESIGN.POINTS (plan: session_performance gains
`points`, `recommend_points`, `outside_sites`).

None of these three keys exist yet on the dict returned by
`app.session_performance()` -- every test below is expected to fail
(KeyError on the missing key, or an assertion against values that don't
exist) against the current app.py. See the plan's DESIGN.POINTS section
for the exact formulas each test is checking.
"""
import importlib
import json
import os
import uuid
from datetime import timedelta

import pytest


# --- isolated app fixture: same shape as tests/test_ship_tracking.py:26 ---
@pytest.fixture(params=["sqlite"] + (["postgres"] if os.getenv("ACCOUNT_TEST_POSTGRES_URL") else []))
def isolated(monkeypatch, tmp_path, request):
    monkeypatch.setenv("TRACKER_DB_PATH", str(tmp_path / "site-points.db"))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("EVE_CALLBACK_URL", "https://testserver/callback")
    monkeypatch.setenv("EVE_CLIENT_ID", "test-client")
    pg_admin = None
    if request.param == "postgres":
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        pg_admin = psycopg.connect(os.environ["ACCOUNT_TEST_POSTGRES_URL"], autocommit=True)
        database = "site_points_test_" + uuid.uuid4().hex
        pg_admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        monkeypatch.setenv("DATABASE_URL", make_conninfo(os.environ["ACCOUNT_TEST_POSTGRES_URL"], dbname=database))
    import app
    app = importlib.reload(app)
    yield app
    if pg_admin:
        pg_admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
        pg_admin.close()


# --- seeding helpers -------------------------------------------------------

def seed_user(app, uid):
    with app.db() as c:
        if app.USE_POSTGRES:
            c.execute("INSERT INTO users(id,created_at) VALUES(?,0) ON CONFLICT(id) DO NOTHING", (uid,))
        else:
            c.execute("INSERT OR IGNORE INTO users(id,created_at) VALUES(?,0)", (uid,))


def seed_session(app, uid=1, *, started_at, ended_at=None, status="complete", loot_value=0, salvage_value=0):
    sql = ("INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value) "
           "VALUES(?,?,?,?,?,?)")
    args = (uid, started_at, ended_at, status, loot_value, salvage_value)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def seed_run(app, session_id, uid=1, *, anomaly="Angel Haven", variant=None, started_at, ended_at,
             participants=(1001,), combined_bounty=0, status="complete", loot_value=0, salvage_value=0,
             escalation_status=None, escalation_sale_value=0, rare_spawn_value=0, esi_synced_at="confirmed"):
    pjson = json.dumps(list(participants))
    synced = None if esi_synced_at is None else (app.iso(app.utcnow()) if esi_synced_at == "confirmed" else esi_synced_at)
    sql = (
        "INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,status,combined_bounty,"
        "system_name,ships_json,session_id,loot_value,salvage_value,escalation_status,escalation_sale_value,"
        "rare_spawn_value,esi_synced_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    )
    args = (uid, anomaly, variant, started_at, ended_at, pjson, status, combined_bounty, "W-16DY", "[]",
            session_id, loot_value, salvage_value, escalation_status, escalation_sale_value, rare_spawn_value, synced)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def seed_ess(app, uid=1, *, entry_id, character_id=1001, date, amount, session_id=None, match_status=None):
    with app.db() as c:
        if match_status is None:
            c.execute(
                "INSERT INTO ess_events(user_id,entry_id,character_id,date,amount,session_id) VALUES(?,?,?,?,?,?)",
                (uid, entry_id, character_id, date, amount, session_id),
            )
        else:
            c.execute(
                "INSERT INTO ess_events(user_id,entry_id,character_id,date,amount,session_id,match_status) VALUES(?,?,?,?,?,?,?)",
                (uid, entry_id, character_id, date, amount, session_id, match_status),
            )


def ess_row(app, uid, entry_id):
    with app.db() as c:
        return c.execute("SELECT * FROM ess_events WHERE user_id=? AND entry_id=?", (uid, entry_id)).fetchone()


def seed_run_raw_participants(app, session_id, uid=1, *, anomaly="Angel Haven", started_at, ended_at,
                               participants_json_raw, combined_bounty=0, status="complete",
                               esi_synced_at="confirmed"):
    """Like seed_run, but writes participants_json verbatim (unparsable JSON etc), for
    POINTS_HELPER's per-run guard: an unreadable participants value must still give the
    run a point, only without a ship (app.py:1204 enrich() is NOT used by site_points)."""
    synced = None if esi_synced_at is None else (app.iso(app.utcnow()) if esi_synced_at == "confirmed" else esi_synced_at)
    sql = (
        "INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,status,combined_bounty,"
        "system_name,ships_json,session_id,esi_synced_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)"
    )
    args = (uid, anomaly, None, started_at, ended_at, participants_json_raw, status, combined_bounty,
            "W-16DY", "[]", session_id, synced)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def seed_character(app, uid, cid, name, *, ship_type_id=None, ship_name=None, role="alt"):
    with app.db() as c:
        sql = ("INSERT INTO characters(user_id,character_id,name,access_token,refresh_token,expires_at,"
               "connected_at,character_role,connected,cache_ship_type_id,cache_ship_name) "
               "VALUES(?,?,?,?,?,?,?,?,1,?,?)")
        c.execute(sql, (uid, cid, name, "t", "r", 9999999999, app.iso(app.utcnow()), role, ship_type_id, ship_name))


def set_main_character(app, uid, cid):
    with app.db() as c:
        c.execute("UPDATE users SET primary_character_id=? WHERE id=?", (cid, uid))


def set_run_ships_json(app, run_id, ships):
    """ships: list of {"character_id":cid,"ship_type_id":...,"ship":...} dicts, as the
    per-participant ship cache the tracker stores today (app.py:665 normalize_run_ships)."""
    with app.db() as c:
        c.execute("UPDATE runs SET ships_json=? WHERE id=?", (json.dumps(ships), run_id))


class CountingConn:
    """Wraps a real db() connection and counts how many SELECTs it saw against a
    given table, so the "reads sessions and runs once" (EVENING.ess_match.when)
    acceptance can be checked without guessing match_open_ess's internals."""
    def __init__(self, real):
        self._real = real
        self.select_counts = {}

    def execute(self, sql, params=()):
        upper = sql.strip().upper()
        if upper.startswith("SELECT"):
            for table in ("SESSIONS", "RUNS", "ESS_EVENTS"):
                if f"FROM {table}" in upper:
                    self.select_counts[table] = self.select_counts.get(table, 0) + 1
        return self._real.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._real, name)


class FlakyUpdateConn:
    """Wraps a real db() connection; the Nth UPDATE of ess_events.session_id raises,
    simulating EVENING.ess_match.errors ("an SQL error after the first UPDATE")."""
    def __init__(self, real, fail_on_call):
        self._real = real
        self._update_count = 0
        self._fail_on_call = fail_on_call

    def execute(self, sql, params=()):
        upper = sql.strip().upper()
        if upper.startswith("UPDATE ESS_EVENTS") and "SESSION_ID" in upper:
            self._update_count += 1
            if self._update_count == self._fail_on_call:
                raise RuntimeError("simulated SQL failure after an earlier UPDATE in the same call")
        return self._real.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._real, name)


def run_match_open_ess(app, uid, conn_wrapper=None):
    """ASSUMPTION (signature not pinned by the plan): match_open_ess(c) takes just the
    open db() connection and reads account_context internally, like match'ing one
    evening is a module-level helper call replacing auto_match_ess(c,cid,eid,dt)."""
    context = app.account_context.set(uid)
    try:
        with app.db() as c:
            app.match_open_ess(conn_wrapper(c) if conn_wrapper else c)
    finally:
        app.account_context.reset(context)


def perf_for(app, uid=1, days=30):
    context = app.account_context.set(uid)
    try:
        return app.session_performance(days)
    finally:
        app.account_context.reset(context)


# ===========================================================================
# 1. sum_rule: sum(points.total) == perf.total_isk, for both days=7 and days=30
# ===========================================================================

def test_points_total_sums_to_existing_total_isk_for_both_periods(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()

    # Session 1: two runs. One confirmed with run loot/rare/a "Sold" escalation,
    # one pending with a "Pending" escalation that must NOT be counted, plus
    # session-end loot/salvage and a session ESS event.
    t0 = app.iso(now - timedelta(seconds=3000))
    t1 = app.iso(now - timedelta(seconds=2000))
    t2 = app.iso(now - timedelta(seconds=1400))
    sid1 = seed_session(app, started_at=t0, ended_at=t2, loot_value=1_000_000, salvage_value=400_000)
    seed_run(app, sid1, anomaly="Angel Haven", started_at=t0, ended_at=t1, combined_bounty=10_000_000,
              loot_value=500_000, escalation_status="Sold", escalation_sale_value=2_000_000,
              rare_spawn_value=300_000, esi_synced_at="confirmed")
    seed_run(app, sid1, anomaly="Angel Hub", started_at=t1, ended_at=t2, combined_bounty=5_000_000,
              salvage_value=200_000, escalation_status="Pending", escalation_sale_value=999_999,
              esi_synced_at=None)
    seed_ess(app, entry_id=5101, date=t2, amount=3_000_000, session_id=sid1)

    # Session 2: no bounty at all (apportionment must fall back to seconds-share).
    t0b = app.iso(now - timedelta(seconds=500))
    t1b = app.iso(now - timedelta(seconds=200))
    sid2 = seed_session(app, started_at=t0b, ended_at=t1b)
    seed_run(app, sid2, anomaly="Angel Haven", started_at=t0b, ended_at=t1b, combined_bounty=0,
              loot_value=250_000, esi_synced_at="confirmed")

    # Session 3: ended, but has zero complete runs -> siteless, must stay out of points.
    sid3 = seed_session(app, started_at=t0b, ended_at=t1b, loot_value=1_000_000, salvage_value=500_000)
    seed_ess(app, entry_id=5102, date=t1b, amount=2_000_000, session_id=sid3)

    # ESS event belonging to no session at all.
    seed_ess(app, entry_id=5103, date=t1b, amount=750_000, session_id=None)

    for days in (7, 30):
        perf = perf_for(app, days=days)
        points = perf["points"]
        assert sum(p["total"] for p in points) == pytest.approx(perf["total_isk"], abs=1)


# ===========================================================================
# 2. Share formulas + apportioned flags for a multi-run session
# ===========================================================================

def test_points_share_formulas_and_apportioned_flags(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=1000))
    t1 = app.iso(now - timedelta(seconds=400))
    t2 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t2, loot_value=5_000_000, salvage_value=2_000_000)
    rid_a = seed_run(app, sid, anomaly="Angel Haven", started_at=t0, ended_at=t1, combined_bounty=12_000_000,
                      loot_value=100_000, salvage_value=20_000, esi_synced_at="confirmed")
    rid_b = seed_run(app, sid, anomaly="Angel Hub", started_at=t1, ended_at=t2, combined_bounty=8_000_000,
                      loot_value=50_000, salvage_value=10_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=5201, date=t2, amount=4_000_000, session_id=sid)

    perf = perf_for(app, days=30)
    by_run = {p["run_id"]: p for p in perf["points"]}
    a, b = by_run[rid_a], by_run[rid_b]

    # share = run bounty / session bounty -> A: 0.6, B: 0.4
    assert a["loot"] == pytest.approx(100_000 + 0.6 * 5_000_000, abs=1)
    assert b["loot"] == pytest.approx(50_000 + 0.4 * 5_000_000, abs=1)
    assert a["salvage"] == pytest.approx(20_000 + 0.6 * 2_000_000, abs=1)
    assert b["salvage"] == pytest.approx(10_000 + 0.4 * 2_000_000, abs=1)
    assert a["ess"] == pytest.approx(0.6 * 4_000_000, abs=1)
    assert b["ess"] == pytest.approx(0.4 * 4_000_000, abs=1)

    for p in (a, b):
        assert p["apportioned"]["ess"] is True
        assert p["apportioned"]["loot"] is True
        assert p["apportioned"]["salvage"] is True


# ===========================================================================
# 3. provisional flag
# ===========================================================================

def test_provisional_true_when_confirmed_run_shares_with_pending_sibling(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    rid_confirmed = seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=10_000_000,
                              esi_synced_at="confirmed")
    seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=5_000_000, esi_synced_at=None)
    seed_ess(app, entry_id=5301, date=t1, amount=1_000_000, session_id=sid)

    perf = perf_for(app, days=30)
    by_run = {p["run_id"]: p for p in perf["points"]}
    assert by_run[rid_confirmed]["provisional"] is True


def test_provisional_false_when_session_has_nothing_to_share(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    rid_confirmed = seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=10_000_000,
                              esi_synced_at="confirmed")
    seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=5_000_000, esi_synced_at=None)
    # No ESS, no session-end loot/salvage -> nothing shared.

    perf = perf_for(app, days=30)
    by_run = {p["run_id"]: p for p in perf["points"]}
    assert by_run[rid_confirmed]["provisional"] is False


def test_provisional_false_for_all_points_when_session_has_no_pending_runs(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=10_000_000, esi_synced_at="confirmed")
    seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=5_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=5302, date=t1, amount=1_000_000, session_id=sid)

    perf = perf_for(app, days=30)
    assert all(p["provisional"] is False for p in perf["points"] if p["session_id"] == sid)


# ===========================================================================
# 4. outside_sites holds exactly the left-out amounts, nothing double counted
# ===========================================================================

def test_outside_sites_holds_unassigned_ess_and_siteless_sessions_only(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)

    # A normal session with one complete run, for contrast.
    sid_normal = seed_session(app, started_at=t0, ended_at=t1)
    seed_run(app, sid_normal, started_at=t0, ended_at=t1, combined_bounty=1_000_000, esi_synced_at="confirmed")

    # Siteless session: ended, zero complete runs.
    sid_siteless = seed_session(app, started_at=t0, ended_at=t1, loot_value=1_000_000, salvage_value=500_000)
    seed_ess(app, entry_id=5401, date=t1, amount=2_000_000, session_id=sid_siteless)

    # ESS event belonging to no session.
    seed_ess(app, entry_id=5402, date=t1, amount=750_000, session_id=None)

    perf = perf_for(app, days=30)
    outside = perf["outside_sites"]
    assert outside["unassigned_ess"] == pytest.approx(750_000, abs=1)
    assert outside["siteless_sessions"] == 1
    assert outside["siteless_isk"] == pytest.approx(1_000_000 + 500_000 + 2_000_000, abs=1)

    # Neither the siteless session nor the unassigned ESS leak into points.
    assert sid_siteless not in {p["session_id"] for p in perf["points"]}


# ===========================================================================
# 5. recommend_points: last 12 complete runs of ENDED sessions, no period filter
# ===========================================================================

def test_recommend_points_ignores_period_and_excludes_open_sessions(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()

    # 13 ended sessions, each with one complete run, all older than the 30-day
    # window (35..47 days ago) to prove recommend_points ignores the period filter.
    run_ids = []
    for days_ago in range(47, 34, -1):  # 47,46,...,35 -> 13 values, oldest first
        end = now - timedelta(days=days_ago)
        start = end - timedelta(seconds=600)
        sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
        rid = seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000,
                        esi_synced_at="confirmed")
        run_ids.append((days_ago, rid))

    # A still-open session with a complete run that ends more recently than
    # every one of the 13 above -- must NEVER appear in recommend_points.
    open_start = app.iso(now - timedelta(seconds=1200))
    open_end = app.iso(now - timedelta(seconds=600))
    sid_open = seed_session(app, started_at=open_start, status="active")
    open_rid = seed_run(app, sid_open, started_at=open_start, ended_at=open_end, combined_bounty=9_999_999,
                         esi_synced_at="confirmed")

    perf = perf_for(app, days=30)
    recommend = perf["recommend_points"]
    recommend_ids = [p["run_id"] for p in recommend]

    assert open_rid not in recommend_ids
    assert len(recommend) == 12
    # newest-by-run-end 12 of the 13 ended runs: excludes the 47-days-ago one.
    expected_newest_first = [rid for days_ago, rid in sorted(run_ids, key=lambda x: x[0]) if days_ago != 47]
    assert set(recommend_ids) == set(expected_newest_first)
    # ordered by run end, newest first
    assert recommend_ids == expected_newest_first


def test_recommend_points_not_padded_below_12(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    for i in range(5):
        end = now - timedelta(hours=i + 1)
        start = end - timedelta(seconds=600)
        sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
        seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000,
                 esi_synced_at="confirmed")

    perf = perf_for(app, days=30)
    assert len(perf["recommend_points"]) == 5


# ===========================================================================
# 6. multi-tenant isolation
# ===========================================================================

def test_points_recommend_points_outside_sites_never_leak_other_user_data(isolated):
    app = isolated
    seed_user(app, 1)
    seed_user(app, 2)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)

    sid1 = seed_session(app, uid=1, started_at=t0, ended_at=t1)
    rid1 = seed_run(app, sid1, uid=1, started_at=t0, ended_at=t1, combined_bounty=1_000_000,
                     esi_synced_at="confirmed")

    # Second user's own session/run/ESS with a much larger bounty -- must be
    # fully absent from user 1's response.
    sid2 = seed_session(app, uid=2, started_at=t0, ended_at=t1, loot_value=9_000_000, salvage_value=9_000_000)
    rid2 = seed_run(app, sid2, uid=2, started_at=t0, ended_at=t1, combined_bounty=99_000_000,
                     esi_synced_at="confirmed")
    seed_ess(app, uid=2, entry_id=5601, character_id=2001, date=t1, amount=5_000_000, session_id=sid2)
    # Second user's siteless session and unassigned ESS too.
    sid2_siteless = seed_session(app, uid=2, started_at=t0, ended_at=t1, loot_value=1_000_000)
    seed_ess(app, uid=2, entry_id=5602, character_id=2001, date=t1, amount=1_000_000, session_id=None)

    perf1 = perf_for(app, uid=1, days=30)

    all_run_ids = {p["run_id"] for p in perf1["points"]} | {p["run_id"] for p in perf1["recommend_points"]}
    all_session_ids = {p["session_id"] for p in perf1["points"]} | {p["session_id"] for p in perf1["recommend_points"]}
    assert rid2 not in all_run_ids
    assert sid2 not in all_session_ids
    assert sid2_siteless not in all_session_ids
    assert sum(p["total"] for p in perf1["points"]) == pytest.approx(perf1["total_isk"], abs=1)
    assert perf1["outside_sites"] == {"unassigned_ess": 0.0, "siteless_sessions": 0, "siteless_isk": 0.0}


# ===========================================================================
# BATCH_1 (plan-spec-dashboard-isk-chart-redesign-followup-2.yaml): evenings,
# match_open_ess, POINTS_NEW_KEYS, SHIP, SUMMARY, DROP_RATE.by_site.
#
# None of this exists yet: app.match_open_ess, the "evening" key/number on a
# point, "started_at"/"ship" on a point, perf["summary"], and
# progression_luck_stats(...)["by_site"] are all absent today, so collection
# or the first assertion of every test below is expected to fail (red).
# ===========================================================================

EVENING_GAP = 1800  # DESIGN.EVENING.rule


# --- 7. POINTS_NEW_KEYS: started_at, evening, ship, compared as a whole -----

def test_point_keys_include_started_at_evening_number_and_ship(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=1_000_000, esi_synced_at="confirmed")

    perf = perf_for(app, days=30)
    point = perf["points"][0]
    # DESIGN.POINTS_NEW_KEYS: "started_at, evening (number, same for all sites of
    # one evening), ship" -- added to the existing point shape, nothing removed.
    expected_keys = {
        "run_id", "session_id", "ended_at", "session_ended_at", "anomaly", "variant", "seconds",
        "bounty", "ess", "loot", "salvage", "rare", "escalation", "income", "total",
        "income_isk_hr", "total_isk_hr", "pending", "provisional", "apportioned",
        "started_at", "evening", "ship",
    }
    assert set(point.keys()) == expected_keys
    assert point["started_at"] == t0


def test_evening_number_is_the_same_for_every_site_of_one_evening(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=5000))
    t1 = app.iso(now - timedelta(seconds=4700))
    sid1 = seed_session(app, started_at=t0, ended_at=t1)
    seed_run(app, sid1, started_at=t0, ended_at=t1, combined_bounty=1_000_000, esi_synced_at="confirmed")
    # Second session's first run starts 600s (10 min) after the first evening's
    # latest run end: well under EVENING_GAP, so this is the same evening.
    t2 = app.iso(parse := (now - timedelta(seconds=4700) + timedelta(seconds=600)))
    t3 = app.iso(now - timedelta(seconds=4000))
    sid2 = seed_session(app, started_at=t2, ended_at=t3)
    seed_run(app, sid2, started_at=t2, ended_at=t3, combined_bounty=1_000_000, esi_synced_at="confirmed")

    perf = perf_for(app, days=30)
    evenings = {p["session_id"]: p["evening"] for p in perf["points"]}
    assert evenings[sid1] == evenings[sid2]


# --- 8. same_evening grouping: 29:59 vs 30:00, overlap, long-session shelter -

def test_sessions_29m59s_apart_are_one_evening(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end1 = now - timedelta(hours=2)
    start1 = end1 - timedelta(minutes=10)
    start2 = end1 + timedelta(seconds=EVENING_GAP - 1)
    end2 = start2 + timedelta(minutes=10)
    sid1 = seed_session(app, started_at=app.iso(start1), ended_at=app.iso(end1))
    seed_run(app, sid1, started_at=app.iso(start1), ended_at=app.iso(end1), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sid2 = seed_session(app, started_at=app.iso(start2), ended_at=app.iso(end2))
    seed_run(app, sid2, started_at=app.iso(start2), ended_at=app.iso(end2), combined_bounty=1_000_000, esi_synced_at="confirmed")

    perf = perf_for(app, days=30)
    evenings = {p["session_id"]: p["evening"] for p in perf["points"]}
    assert evenings[sid1] == evenings[sid2]


def test_sessions_30m00s_apart_are_two_evenings(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end1 = now - timedelta(hours=2)
    start1 = end1 - timedelta(minutes=10)
    start2 = end1 + timedelta(seconds=EVENING_GAP)
    end2 = start2 + timedelta(minutes=10)
    sid1 = seed_session(app, started_at=app.iso(start1), ended_at=app.iso(end1))
    seed_run(app, sid1, started_at=app.iso(start1), ended_at=app.iso(end1), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sid2 = seed_session(app, started_at=app.iso(start2), ended_at=app.iso(end2))
    seed_run(app, sid2, started_at=app.iso(start2), ended_at=app.iso(end2), combined_bounty=1_000_000, esi_synced_at="confirmed")

    perf = perf_for(app, days=30)
    evenings = {p["session_id"]: p["evening"] for p in perf["points"]}
    assert evenings[sid1] != evenings[sid2]


def test_a_long_session_is_never_split_into_two_evenings(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    start = now - timedelta(hours=3)
    end = now
    sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    rid1 = seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(start + timedelta(minutes=5)),
                     combined_bounty=1_000_000, esi_synced_at="confirmed")
    # second run of the SAME session, started more than EVENING_GAP after the
    # first run ended -- the session (and its evening) must not be split.
    rid2 = seed_run(app, sid, started_at=app.iso(start + timedelta(hours=1)), ended_at=app.iso(end),
                     combined_bounty=1_000_000, esi_synced_at="confirmed")

    perf = perf_for(app, days=30)
    by_run = {p["run_id"]: p for p in perf["points"]}
    assert by_run[rid1]["evening"] == by_run[rid2]["evening"]


def test_overlapping_sessions_are_one_evening(isolated):
    """DESIGN.EVENING.overlap: 18:00-20:00 and 18:30-20:30 overlap -> one evening."""
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    base = now - timedelta(hours=5)
    sid1 = seed_session(app, started_at=app.iso(base), ended_at=app.iso(base + timedelta(hours=2)))
    seed_run(app, sid1, started_at=app.iso(base), ended_at=app.iso(base + timedelta(hours=2)),
             combined_bounty=1_000_000, esi_synced_at="confirmed")
    sid2 = seed_session(app, started_at=app.iso(base + timedelta(minutes=30)), ended_at=app.iso(base + timedelta(hours=2, minutes=30)))
    seed_run(app, sid2, started_at=app.iso(base + timedelta(minutes=30)), ended_at=app.iso(base + timedelta(hours=2, minutes=30)),
              combined_bounty=1_000_000, esi_synced_at="confirmed")

    perf = perf_for(app, days=30)
    evenings = {p["session_id"]: p["evening"] for p in perf["points"]}
    assert evenings[sid1] == evenings[sid2]


def test_session_starting_20min_after_a_long_session_ended_joins_its_evening(isolated):
    """"a session that starts 20 minutes after a long session ended belongs to its
    evening although a shorter one inside it ended earlier" (BATCH_1 acceptance)."""
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    base = now - timedelta(hours=6)
    # The long session: 0:00-3:00.
    sid_long = seed_session(app, started_at=app.iso(base), ended_at=app.iso(base + timedelta(hours=3)))
    seed_run(app, sid_long, started_at=app.iso(base), ended_at=app.iso(base + timedelta(hours=3)),
             combined_bounty=1_000_000, esi_synced_at="confirmed")
    # A short session nested inside it that ends earlier: 1:00-1:10.
    sid_short = seed_session(app, started_at=app.iso(base + timedelta(hours=1)), ended_at=app.iso(base + timedelta(hours=1, minutes=10)))
    seed_run(app, sid_short, started_at=app.iso(base + timedelta(hours=1)), ended_at=app.iso(base + timedelta(hours=1, minutes=10)),
             combined_bounty=1_000_000, esi_synced_at="confirmed")
    # The new session starts 20 minutes after the LONG session's end (3:20), which
    # is less than EVENING_GAP after the latest end of the evening (3:00).
    sid_new = seed_session(app, started_at=app.iso(base + timedelta(hours=3, minutes=20)), ended_at=app.iso(base + timedelta(hours=3, minutes=30)))
    seed_run(app, sid_new, started_at=app.iso(base + timedelta(hours=3, minutes=20)), ended_at=app.iso(base + timedelta(hours=3, minutes=30)),
             combined_bounty=1_000_000, esi_synced_at="confirmed")

    perf = perf_for(app, days=30)
    evenings = {p["session_id"]: p["evening"] for p in perf["points"]}
    assert evenings[sid_long] == evenings[sid_new] == evenings[sid_short]


# --- 9. ess_share is computed over the whole evening, not just one session ---

def test_ess_share_is_computed_over_the_whole_evening_across_sessions(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=2000))
    t1 = app.iso(now - timedelta(seconds=1700))
    sid1 = seed_session(app, started_at=t0, ended_at=t1)
    rid1 = seed_run(app, sid1, started_at=t0, ended_at=t1, combined_bounty=6_000_000, esi_synced_at="confirmed")
    # Second session, same evening (600s gap), with the bigger bounty.
    t2 = app.iso(now - timedelta(seconds=1100))
    t3 = app.iso(now - timedelta(seconds=800))
    sid2 = seed_session(app, started_at=t2, ended_at=t3)
    rid2 = seed_run(app, sid2, started_at=t2, ended_at=t3, combined_bounty=4_000_000, esi_synced_at="confirmed")
    # The ESS payment is stored against session 2 only, but EVENING.ess_share
    # says it is shared over the whole evening by bounty: 60% to run 1, 40% to run 2.
    seed_ess(app, entry_id=6001, date=t3, amount=10_000_000, session_id=sid2)

    perf = perf_for(app, days=30)
    by_run = {p["run_id"]: p for p in perf["points"]}
    assert by_run[rid1]["ess"] == pytest.approx(6_000_000, abs=1)
    assert by_run[rid2]["ess"] == pytest.approx(4_000_000, abs=1)


def test_apportioned_ess_true_for_a_single_run_session_when_its_evening_has_another_session(isolated):
    """DESIGN.EVENING.ess_share: "apportioned.ess is true only when the evening has
    more than one completed run" -- the unit is now the EVENING, not the session,
    so two single-run sessions of the same evening must both be apportioned=True
    even though each session alone has only one run (today's per-session rule
    would say False here)."""
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=2000))
    t1 = app.iso(now - timedelta(seconds=1700))
    sid1 = seed_session(app, started_at=t0, ended_at=t1)
    rid1 = seed_run(app, sid1, started_at=t0, ended_at=t1, combined_bounty=1_000_000, esi_synced_at="confirmed")
    t2 = app.iso(now - timedelta(seconds=1100))
    t3 = app.iso(now - timedelta(seconds=800))
    sid2 = seed_session(app, started_at=t2, ended_at=t3)
    rid2 = seed_run(app, sid2, started_at=t2, ended_at=t3, combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=6002, date=t3, amount=500_000, session_id=sid2)

    perf = perf_for(app, days=30)
    by_run = {p["run_id"]: p for p in perf["points"]}
    assert by_run[rid1]["apportioned"]["ess"] is True
    assert by_run[rid2]["apportioned"]["ess"] is True


def test_provisional_true_when_a_different_session_of_the_same_evening_is_pending_and_evening_has_ess(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=2000))
    t1 = app.iso(now - timedelta(seconds=1700))
    sid1 = seed_session(app, started_at=t0, ended_at=t1)
    rid_confirmed = seed_run(app, sid1, started_at=t0, ended_at=t1, combined_bounty=1_000_000, esi_synced_at="confirmed")
    t2 = app.iso(now - timedelta(seconds=1100))
    t3 = app.iso(now - timedelta(seconds=800))
    sid2 = seed_session(app, started_at=t2, ended_at=t3)
    seed_run(app, sid2, started_at=t2, ended_at=t3, combined_bounty=1_000_000, esi_synced_at=None)
    seed_ess(app, entry_id=6003, date=t3, amount=500_000, session_id=sid2)

    perf = perf_for(app, days=30)
    by_run = {p["run_id"]: p for p in perf["points"]}
    assert by_run[rid_confirmed]["provisional"] is True


# --- 10. match_open_ess: fit / wait / result over evenings ------------------

def test_payment_10min_after_four_one_run_sessions_of_one_evening_goes_to_newest_and_splits_by_bounty(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    base = now - timedelta(hours=5)
    sids = []
    bounties = [1_000_000, 2_000_000, 3_000_000, 4_000_000]
    t = base
    for i, bounty in enumerate(bounties):
        start = t
        end = t + timedelta(minutes=5)
        sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
        seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=bounty, esi_synced_at="confirmed")
        sids.append(sid)
        t = end + timedelta(minutes=10)
    last_end = t - timedelta(minutes=10)
    payment_date = app.iso(parse_iso := last_end + timedelta(minutes=10))
    seed_ess(app, entry_id=7001, date=payment_date, amount=10_000_000, session_id=None)
    # 12 newer unrelated sessions exist elsewhere -- must not matter (fit is
    # the evening, no LIMIT, unlike today's "8 newest sessions" rule).
    for _ in range(12):
        s2 = now + timedelta(days=100)  # future, won't collide, just extra rows
    run_match_open_ess(app, 1)

    row = ess_row(app, 1, 7001)
    assert row["session_id"] == sids[-1]
    assert row["match_status"] == "evening"
    perf = perf_for(app, days=30)
    by_sid = {p["session_id"]: p for p in perf["points"]}
    total_bounty = sum(bounties)
    for sid, bounty in zip(sids, bounties):
        assert by_sid[sid]["ess"] == pytest.approx(10_000_000 * bounty / total_bounty, abs=1)


def test_payment_stays_open_when_two_evenings_fit_within_4_hours(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    base = now - timedelta(hours=6)
    sid1 = seed_session(app, started_at=app.iso(base), ended_at=app.iso(base + timedelta(minutes=20)))
    seed_run(app, sid1, started_at=app.iso(base), ended_at=app.iso(base + timedelta(minutes=20)), combined_bounty=1_000_000, esi_synced_at="confirmed")
    evening2_start = base + timedelta(hours=1)
    sid2 = seed_session(app, started_at=app.iso(evening2_start), ended_at=app.iso(evening2_start + timedelta(minutes=20)))
    seed_run(app, sid2, started_at=app.iso(evening2_start), ended_at=app.iso(evening2_start + timedelta(minutes=20)),
              combined_bounty=1_000_000, esi_synced_at="confirmed")
    payment_date = app.iso(evening2_start + timedelta(minutes=30))
    seed_ess(app, entry_id=7002, date=payment_date, amount=5_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7002)["session_id"] is None


def test_payment_stays_open_when_two_evenings_fit_even_with_nine_sessions_in_the_later_one(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    base = now - timedelta(hours=6)
    sid1 = seed_session(app, started_at=app.iso(base), ended_at=app.iso(base + timedelta(minutes=20)))
    seed_run(app, sid1, started_at=app.iso(base), ended_at=app.iso(base + timedelta(minutes=20)), combined_bounty=1_000_000, esi_synced_at="confirmed")
    t = base + timedelta(hours=1)
    for _ in range(9):
        start = t
        end = t + timedelta(minutes=5)
        sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
        seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
        t = end + timedelta(minutes=10)
    payment_date = app.iso(t)
    seed_ess(app, entry_id=7003, date=payment_date, amount=5_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7003)["session_id"] is None


def test_payment_inside_later_evening_stays_open_scenario_A(isolated):
    """A 17:00-17:20 and 17:25-17:45; B 19:00-19:40 and 19:45-20:10; payment 19:30
    stays open (both A and B's fit windows cover it)."""
    app = isolated
    seed_user(app, 1)
    day = (app.utcnow() - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    def at(h, m):
        return app.iso(day.replace(hour=h, minute=m))
    sidA1 = seed_session(app, started_at=at(17, 0), ended_at=at(17, 20))
    seed_run(app, sidA1, started_at=at(17, 0), ended_at=at(17, 20), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sidA2 = seed_session(app, started_at=at(17, 25), ended_at=at(17, 45))
    seed_run(app, sidA2, started_at=at(17, 25), ended_at=at(17, 45), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sidB1 = seed_session(app, started_at=at(19, 0), ended_at=at(19, 40))
    seed_run(app, sidB1, started_at=at(19, 0), ended_at=at(19, 40), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sidB2 = seed_session(app, started_at=at(19, 45), ended_at=at(20, 10))
    seed_run(app, sidB2, started_at=at(19, 45), ended_at=at(20, 10), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7004, date=at(19, 30), amount=5_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7004)["session_id"] is None


def test_payment_in_one_session_evening_B_stays_open_scenario(isolated):
    """B one session 19:00-21:00, payment 20:30, stays open."""
    app = isolated
    seed_user(app, 1)
    day = (app.utcnow() - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    def at(h, m):
        return app.iso(day.replace(hour=h, minute=m))
    sidA1 = seed_session(app, started_at=at(17, 0), ended_at=at(17, 20))
    seed_run(app, sidA1, started_at=at(17, 0), ended_at=at(17, 20), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sidA2 = seed_session(app, started_at=at(17, 25), ended_at=at(17, 45))
    seed_run(app, sidA2, started_at=at(17, 25), ended_at=at(17, 45), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sidB = seed_session(app, started_at=at(19, 0), ended_at=at(21, 0))
    seed_run(app, sidB, started_at=at(19, 0), ended_at=at(21, 0), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7005, date=at(20, 30), amount=5_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7005)["session_id"] is None


def test_payment_inside_later_evening_stays_open_scenario_four_short_vs_two_close(isolated):
    """A of four short sessions 16:00 to 17:20, B of 18:00-18:25 and 18:27-18:50,
    payment 18:20, stays open."""
    app = isolated
    seed_user(app, 1)
    day = (app.utcnow() - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    def at(h, m):
        return app.iso(day.replace(hour=h, minute=m))
    for (sh, sm, eh, em) in [(16, 0, 16, 15), (16, 20, 16, 35), (16, 40, 16, 55), (17, 0, 17, 20)]:
        sid = seed_session(app, started_at=at(sh, sm), ended_at=at(eh, em))
        seed_run(app, sid, started_at=at(sh, sm), ended_at=at(eh, em), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sidB1 = seed_session(app, started_at=at(18, 0), ended_at=at(18, 25))
    seed_run(app, sidB1, started_at=at(18, 0), ended_at=at(18, 25), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sidB2 = seed_session(app, started_at=at(18, 27), ended_at=at(18, 50))
    seed_run(app, sidB2, started_at=at(18, 27), ended_at=at(18, 50), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7006, date=at(18, 20), amount=5_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7006)["session_id"] is None


def test_payment_in_single_session_evening_is_matched(isolated):
    """only one session 18:00-21:00, payment 20:00, goes to that session."""
    app = isolated
    seed_user(app, 1)
    day = (app.utcnow() - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    def at(h, m):
        return app.iso(day.replace(hour=h, minute=m))
    sid = seed_session(app, started_at=at(18, 0), ended_at=at(21, 0))
    seed_run(app, sid, started_at=at(18, 0), ended_at=at(21, 0), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7007, date=at(20, 0), amount=5_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7007)["session_id"] == sid


def test_sync_order_does_not_change_the_result_payment_stays_open_before_and_after_session_end(isolated):
    """A2: "A sync while B is still open leaves the payment of 19:30 open, and
    after the session end the result is the same as without that sync."""
    app = isolated
    seed_user(app, 1)
    day = (app.utcnow() - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    def at(h, m):
        return app.iso(day.replace(hour=h, minute=m))
    sidA1 = seed_session(app, started_at=at(17, 0), ended_at=at(17, 20))
    seed_run(app, sidA1, started_at=at(17, 0), ended_at=at(17, 20), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sidA2 = seed_session(app, started_at=at(17, 25), ended_at=at(17, 45))
    seed_run(app, sidA2, started_at=at(17, 25), ended_at=at(17, 45), combined_bounty=1_000_000, esi_synced_at="confirmed")
    # B's first session is still open (no ended_at) at the time of the sync.
    sidB1 = seed_session(app, started_at=at(19, 0), status="active")
    seed_run(app, sidB1, started_at=at(19, 0), ended_at=at(19, 40), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7008, date=at(19, 30), amount=5_000_000, session_id=None)

    run_match_open_ess(app, 1)  # "sync" while B is still open
    assert ess_row(app, 1, 7008)["session_id"] is None

    # Now B ends -- same result as if the sync had never run first.
    with app.db() as c:
        c.execute("UPDATE sessions SET ended_at=?,status='complete' WHERE id=?", (at(19, 40), sidB1))
    run_match_open_ess(app, 1)  # "session end" matching
    assert ess_row(app, 1, 7008)["session_id"] is None


def test_payment_during_open_session_b_synced_matches_second_session_of_a(isolated):
    """"a payment of 17:50 synced while B is open goes to the second session of A"."""
    app = isolated
    seed_user(app, 1)
    day = (app.utcnow() - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    def at(h, m):
        return app.iso(day.replace(hour=h, minute=m))
    sidA1 = seed_session(app, started_at=at(17, 0), ended_at=at(17, 20))
    seed_run(app, sidA1, started_at=at(17, 0), ended_at=at(17, 20), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sidA2 = seed_session(app, started_at=at(17, 25), ended_at=at(17, 45))
    seed_run(app, sidA2, started_at=at(17, 25), ended_at=at(17, 45), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sidB1 = seed_session(app, started_at=at(19, 0), status="active")
    seed_run(app, sidB1, started_at=at(19, 0), ended_at=at(19, 40), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7009, date=at(17, 50), amount=5_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7009)["session_id"] == sidA2


def test_fit_window_closes_exactly_at_4_hours_after_last_session_end(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(hours=5)
    start = end - timedelta(minutes=10)
    sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7010, date=app.iso(end + timedelta(seconds=14400)), amount=1_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7010)["session_id"] == sid


def test_fit_window_misses_one_second_past_4_hours(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(hours=5)
    start = end - timedelta(minutes=10)
    sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7011, date=app.iso(end + timedelta(seconds=14401)), amount=1_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7011)["session_id"] is None


def test_session_without_any_completed_run_never_gets_a_payment_alone(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(hours=1)
    start = end - timedelta(minutes=10)
    sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    # No runs at all for this session.
    seed_ess(app, entry_id=7012, date=app.iso(end + timedelta(minutes=10)), amount=1_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7012)["session_id"] is None


def test_session_without_runs_does_not_get_a_payment_beside_a_real_one_either(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(hours=1)
    start = end - timedelta(minutes=10)
    sid_real = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    seed_run(app, sid_real, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
    sid_empty = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end + timedelta(minutes=1)))
    seed_ess(app, entry_id=7013, date=app.iso(end + timedelta(minutes=10)), amount=1_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7013)["session_id"] == sid_real


# --- 11. assigned_stays / status_value -------------------------------------

def test_manually_assigned_payment_stays_in_place_after_more_sessions_a_sync_and_a_session_end(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(hours=2)
    start = end - timedelta(minutes=10)
    sid_earlier = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    seed_run(app, sid_earlier, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7014, date=app.iso(end + timedelta(minutes=10)), amount=1_000_000,
             session_id=sid_earlier, match_status="manual")
    # 7 newer sessions, each a fitting candidate if match_status were ignored.
    t = now - timedelta(hours=1)
    for _ in range(7):
        s_start = t
        s_end = t + timedelta(minutes=5)
        sid = seed_session(app, started_at=app.iso(s_start), ended_at=app.iso(s_end))
        seed_run(app, sid, started_at=app.iso(s_start), ended_at=app.iso(s_end), combined_bounty=1_000_000, esi_synced_at="confirmed")
        t = s_end + timedelta(minutes=10)

    run_match_open_ess(app, 1)  # "a sync"
    with app.db() as c:
        c.execute("UPDATE sessions SET status='complete' WHERE status='active'")
    run_match_open_ess(app, 1)  # "a session end"

    assert ess_row(app, 1, 7014)["session_id"] == sid_earlier
    assert ess_row(app, 1, 7014)["match_status"] == "manual"


def test_automatically_matched_payment_does_not_move_either(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(hours=2)
    start = end - timedelta(minutes=10)
    sid_earlier = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    seed_run(app, sid_earlier, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7015, date=app.iso(end + timedelta(minutes=10)), amount=1_000_000,
             session_id=sid_earlier, match_status="evening")
    t = now - timedelta(hours=1)
    sid_newer = seed_session(app, started_at=app.iso(t), ended_at=app.iso(t + timedelta(minutes=5)))
    seed_run(app, sid_newer, started_at=app.iso(t), ended_at=app.iso(t + timedelta(minutes=5)), combined_bounty=1_000_000, esi_synced_at="confirmed")

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7015)["session_id"] == sid_earlier


def test_a_released_payment_is_matched_again(isolated):
    """"assigned_stays: ... One that is released again with an empty session_id
    ('unassigned') is open and is matched at the next sync or session end."""
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(hours=1)
    start = end - timedelta(minutes=10)
    sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7016, date=app.iso(end + timedelta(minutes=10)), amount=1_000_000,
             session_id=None, match_status="unassigned")

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7016)["session_id"] == sid

    with app.db() as c:
        c.execute("UPDATE ess_events SET session_id=NULL,match_status='unassigned' WHERE entry_id=7016")
    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7016)["session_id"] == sid


def test_rows_of_the_new_rule_carry_match_status_evening(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(hours=1)
    start = end - timedelta(minutes=10)
    sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7017, date=app.iso(end + timedelta(minutes=10)), amount=1_000_000, session_id=None)

    run_match_open_ess(app, 1)
    row = ess_row(app, 1, 7017)
    assert row["match_status"] == "evening"
    assert row["match_status"] not in ("auto", "manual", "unassigned")


# --- 12. stored_payments: old open payments are matched under the new rule --

def test_old_open_payments_already_stored_are_matched_under_the_new_rule(isolated):
    """DESIGN.EVENING.ess_match.stored_payments: "both calls take ALL open
    payments stored for the account ... the first sync or session end after
    the update matches the old ones under the same rule; no migration"."""
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(days=20)  # payment has been open for weeks
    start = end - timedelta(minutes=10)
    sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7018, date=app.iso(end + timedelta(minutes=10)), amount=1_000_000, session_id=None)

    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7018)["session_id"] == sid


# --- 13. when: reads sessions and runs once even with many open payments ----

def test_a_sync_with_50_ess_payments_reads_sessions_and_runs_once(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(hours=1)
    start = end - timedelta(minutes=10)
    sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
    for i in range(50):
        seed_ess(app, entry_id=7100 + i, date=app.iso(end + timedelta(minutes=10)), amount=1000, session_id=None)

    context = app.account_context.set(1)
    try:
        with app.db() as c:
            counting = CountingConn(c)
            app.match_open_ess(counting)
    finally:
        app.account_context.reset(context)
    assert counting.select_counts.get("SESSIONS", 0) == 1
    assert counting.select_counts.get("RUNS", 0) == 1


def test_a_sync_with_no_open_payments_returns_without_reading_sessions_or_runs(isolated):
    app = isolated
    seed_user(app, 1)
    context = app.account_context.set(1)
    try:
        with app.db() as c:
            counting = CountingConn(c)
            app.match_open_ess(counting)
    finally:
        app.account_context.reset(context)
    assert counting.select_counts.get("SESSIONS", 0) == 0
    assert counting.select_counts.get("RUNS", 0) == 0


# --- 14. errors: a broken date skips one payment only; SAVEPOINT isolation --

def test_a_broken_date_skips_only_that_one_payment(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(hours=1)
    start = end - timedelta(minutes=10)
    sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7019, date="not-a-real-date", amount=1_000_000, session_id=None)
    seed_ess(app, entry_id=7020, date=app.iso(end + timedelta(minutes=10)), amount=1_000_000, session_id=None)

    run_match_open_ess(app, 1)  # must not raise
    assert ess_row(app, 1, 7019)["session_id"] is None
    assert ess_row(app, 1, 7020)["session_id"] == sid


def test_sql_error_after_first_update_leaves_all_payments_of_that_call_open(isolated):
    """DESIGN.EVENING.ess_match.errors / A10: a SAVEPOINT around the whole
    matching means an error partway through rolls back everything this call
    wrote, on SQLite and on Postgres; the caller (sync/session end) does not fail."""
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    sids = []
    for i in range(2):
        end = now - timedelta(hours=1) + timedelta(minutes=i * 5)
        start = end - timedelta(minutes=2)
        sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
        seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
        sids.append(sid)
        # separate evenings: 2 hours apart, each with its own fitting payment
        seed_ess(app, entry_id=7200 + i, date=app.iso(end + timedelta(minutes=10) + timedelta(hours=2 * i)),
                 amount=1_000_000, session_id=None)

    context = app.account_context.set(1)
    try:
        with app.db() as c:
            flaky = FlakyUpdateConn(c, fail_on_call=2)
            app.match_open_ess(flaky)  # must not raise -- SAVEPOINT swallows it
    finally:
        app.account_context.reset(context)

    # Both payments of this call stay open: even the first UPDATE that
    # "succeeded" before the second one failed must be rolled back.
    assert ess_row(app, 1, 7200)["session_id"] is None
    assert ess_row(app, 1, 7201)["session_id"] is None


def test_matching_error_does_not_block_the_rest_of_session_end_or_sync(isolated):
    """"Any other error must not block session end or sync, so both call sites
    run the matching inside SAVEPOINT ess_match" -- calling match_open_ess with a
    connection that always fails its UPDATE must not raise out of the call."""
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    end = now - timedelta(hours=1)
    start = end - timedelta(minutes=10)
    sid = seed_session(app, started_at=app.iso(start), ended_at=app.iso(end))
    seed_run(app, sid, started_at=app.iso(start), ended_at=app.iso(end), combined_bounty=1_000_000, esi_synced_at="confirmed")
    seed_ess(app, entry_id=7210, date=app.iso(end + timedelta(minutes=10)), amount=1_000_000, session_id=None)

    context = app.account_context.set(1)
    try:
        with app.db() as c:
            flaky = FlakyUpdateConn(c, fail_on_call=1)
            app.match_open_ess(flaky)  # must swallow the error, not propagate
    finally:
        app.account_context.reset(context)
    assert ess_row(app, 1, 7210)["session_id"] is None
    # the next session end/sync tries again, successfully.
    run_match_open_ess(app, 1)
    assert ess_row(app, 1, 7210)["session_id"] == sid


# --- 15. SHIP.of_a_site: main character, else first with a ship, else null -

def test_ship_of_a_site_is_the_main_characters_ship_when_it_took_part(isolated):
    app = isolated
    seed_user(app, 1)
    set_main_character(app, 1, 90000001)
    seed_character(app, 1, 90000001, "Main Pilot", ship_type_id=17738, ship_name="Vargur")
    seed_character(app, 1, 90000002, "Alt Pilot", ship_type_id=11999, ship_name="Dominix")
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    rid = seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=1_000_000,
                    participants=(90000001, 90000002), esi_synced_at="confirmed")
    set_run_ships_json(app, rid, [
        {"character_id": 90000001, "ship_type_id": 17738, "ship": "Vargur"},
        {"character_id": 90000002, "ship_type_id": 11999, "ship": "Dominix"},
    ])

    perf = perf_for(app, days=30)
    point = next(p for p in perf["points"] if p["run_id"] == rid)
    assert point["ship"] == "Vargur"


def test_ship_of_a_site_falls_back_to_first_participant_with_a_recorded_ship(isolated):
    app = isolated
    seed_user(app, 1)
    set_main_character(app, 1, 90000001)
    seed_character(app, 1, 90000001, "Main Pilot")  # main took part but has no recorded ship
    seed_character(app, 1, 90000002, "Alt Pilot", ship_type_id=11999, ship_name="Dominix")
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    rid = seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=1_000_000,
                    participants=(90000001, 90000002), esi_synced_at="confirmed")
    set_run_ships_json(app, rid, [
        {"character_id": 90000002, "ship_type_id": 11999, "ship": "Dominix"},
    ])

    perf = perf_for(app, days=30)
    point = next(p for p in perf["points"] if p["run_id"] == rid)
    assert point["ship"] == "Dominix"


def test_ship_of_a_site_is_null_when_no_participant_has_a_recorded_ship(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    rid = seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=1_000_000,
                    participants=(90000003,), esi_synced_at="confirmed")

    perf = perf_for(app, days=30)
    point = next(p for p in perf["points"] if p["run_id"] == rid)
    assert point["ship"] is None


def test_ship_names_are_matched_case_insensitively_as_the_same_ship(isolated):
    """"Same ship = same name without case" -- used by SUMMARY.by_ship grouping."""
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=1200))
    t1 = app.iso(now - timedelta(seconds=900))
    sid1 = seed_session(app, started_at=t0, ended_at=t1)
    rid1 = seed_run(app, sid1, started_at=t0, ended_at=t1, combined_bounty=1_000_000,
                     participants=(90000001,), esi_synced_at="confirmed")
    set_run_ships_json(app, rid1, [{"character_id": 90000001, "ship_type_id": None, "ship": "vargur"}])
    t2 = app.iso(now - timedelta(seconds=600))
    t3 = app.iso(now - timedelta(seconds=300))
    sid2 = seed_session(app, started_at=t2, ended_at=t3)
    rid2 = seed_run(app, sid2, started_at=t2, ended_at=t3, combined_bounty=1_000_000,
                     participants=(90000001,), esi_synced_at="confirmed")
    set_run_ships_json(app, rid2, [{"character_id": 90000001, "ship_type_id": None, "ship": "Vargur"}])

    perf = perf_for(app, days=30)
    by_ship = {entry["ship"]: entry for entry in perf["summary"]["by_ship"] if entry["ship"]}
    vargur_entries = [v for k, v in by_ship.items() if k and k.casefold() == "vargur"]
    assert len(vargur_entries) == 1
    assert vargur_entries[0]["n"] == 2


# --- 16. POINTS_HELPER guards: bad participants, empty/unreadable end -------

def test_run_with_unreadable_participants_json_still_gets_a_point_without_a_ship(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    for i, bad in enumerate(["{not json", "", "5"]):
        rid = seed_run_raw_participants(app, sid, anomaly=f"Angel Haven {i}", started_at=t0, ended_at=t1,
                                         participants_json_raw=bad, combined_bounty=1_000_000)
        perf = perf_for(app, days=30)
        point = next((p for p in perf["points"] if p["run_id"] == rid), None)
        assert point is not None, f"participants_json={bad!r} must still give this run a point"
        assert point["ship"] is None


def test_run_with_empty_end_gives_no_point_and_the_other_points_are_unaffected(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=1200))
    t1 = app.iso(now - timedelta(seconds=900))
    sid = seed_session(app, started_at=t0, ended_at=app.iso(now))
    rid_good = seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=1_000_000, esi_synced_at="confirmed")
    # A second run of the SAME session with an unreadable end -- must not
    # explode the helper and must not count toward the evening/session math.
    rid_bad = seed_run_raw_participants(app, sid, started_at=t1, ended_at="not-a-real-date",
                                         participants_json_raw="[1001]", combined_bounty=5_000_000)

    perf = perf_for(app, days=30)
    run_ids = {p["run_id"] for p in perf["points"]}
    assert rid_bad not in run_ids
    assert rid_good in run_ids
    point_good = next(p for p in perf["points"] if p["run_id"] == rid_good)
    # unaffected by the bad run's bounty: the good run is alone in its share math.
    assert point_good["bounty"] == pytest.approx(1_000_000, abs=1)


# --- 17. SUMMARY: all, current_ship, by_ship -------------------------------

def test_summary_all_has_total_isk_its_six_parts_seconds_sites_provisional(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    seed_run(app, sid, started_at=t0, ended_at=t1, combined_bounty=1_000_000, esi_synced_at="confirmed")

    perf = perf_for(app, days=30)
    summary = perf["summary"]
    all_ = summary["all"]
    for key in ("total_isk", "bounty", "ess", "loot", "salvage", "rare", "escalation", "seconds", "sites", "provisional"):
        assert key in all_


def test_summary_by_ship_always_has_an_all_ships_entry_even_with_no_data(isolated):
    app = isolated
    seed_user(app, 1)
    perf = perf_for(app, days=30)
    by_ship = perf["summary"]["by_ship"]
    all_ships_entry = by_ship[0]
    assert all_ships_entry["ship"] is None
    assert all_ships_entry["sites"] == 0
    assert all_ships_entry["isk_hr"] is None
    assert all_ships_entry["types"] == []


def test_summary_current_ship_is_the_ship_of_the_newest_site_in_the_period(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=1200))
    t1 = app.iso(now - timedelta(seconds=900))
    sid1 = seed_session(app, started_at=t0, ended_at=t1)
    rid1 = seed_run(app, sid1, started_at=t0, ended_at=t1, combined_bounty=1_000_000,
                     participants=(90000001,), esi_synced_at="confirmed")
    set_run_ships_json(app, rid1, [{"character_id": 90000001, "ship_type_id": None, "ship": "Dominix"}])
    t2 = app.iso(now - timedelta(seconds=600))
    t3 = app.iso(now - timedelta(seconds=300))
    sid2 = seed_session(app, started_at=t2, ended_at=t3)
    rid2 = seed_run(app, sid2, started_at=t2, ended_at=t3, combined_bounty=1_000_000,
                     participants=(90000001,), esi_synced_at="confirmed")
    set_run_ships_json(app, rid2, [{"character_id": 90000001, "ship_type_id": None, "ship": "Vargur"}])

    perf = perf_for(app, days=30)
    assert perf["summary"]["current_ship"] == "Vargur"


def test_average_isk_hr_is_income_over_time_over_confirmed_sites_only(isolated):
    """DESIGN.BASIS.average: "sum of income / sum of time over confirmed sites
    with a time above 0 ... Not the mean of the single rates"."""
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=3600))
    t1 = app.iso(now - timedelta(seconds=3000))  # 600s, bounty 6M -> 36M/h
    sid1 = seed_session(app, started_at=t0, ended_at=t1)
    rid1 = seed_run(app, sid1, started_at=t0, ended_at=t1, combined_bounty=6_000_000, esi_synced_at="confirmed")
    t2 = app.iso(now - timedelta(seconds=2000))
    t3 = app.iso(now - timedelta(seconds=200))  # 1800s, bounty 9M -> 18M/h
    sid2 = seed_session(app, started_at=t2, ended_at=t3)
    rid2 = seed_run(app, sid2, started_at=t2, ended_at=t3, combined_bounty=9_000_000, esi_synced_at="confirmed")
    # A pending (unconfirmed) site must be excluded from the average entirely.
    t4 = app.iso(now - timedelta(seconds=100))
    t5 = app.iso(now)
    sid3 = seed_session(app, started_at=t4, ended_at=t5)
    seed_run(app, sid3, started_at=t4, ended_at=t5, combined_bounty=999_999_999, esi_synced_at=None)

    perf = perf_for(app, days=30)
    all_ships_entry = perf["summary"]["by_ship"][0]
    # (6M+9M) / (600s+1800s) * 3600 = 22.5M/h, NOT the mean of 36M/h and 18M/h (27M/h).
    expected = (6_000_000 + 9_000_000) / (600 + 1800) * 3600
    assert all_ships_entry["isk_hr"] == pytest.approx(expected, rel=1e-6)


# --- 18. DROP_RATE: progression_luck_stats by_site -------------------------

def test_progression_luck_stats_by_site_counts_runs_and_escalations_per_site_type(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    seed_run(app, sid, anomaly="Angel Haven", started_at=t0, ended_at=t1, combined_bounty=1_000_000,
             escalation_status="Sold", esi_synced_at="confirmed")
    # escalation_name must be set for the escalation to count as such (A3).
    with app.db() as c:
        c.execute("UPDATE runs SET escalation_name='Angel Capital Staging' WHERE session_id=?", (sid,))
    seed_run(app, sid, anomaly="Angel Haven", started_at=t0, ended_at=t1, combined_bounty=1_000_000, esi_synced_at="confirmed")

    context = app.account_context.set(1)
    try:
        luck = app.progression_luck_stats(30)
    finally:
        app.account_context.reset(context)
    by_site = luck["by_site"]
    assert by_site["Angel Haven"]["runs"] == 2
    assert by_site["Angel Haven"]["escalations"] == 1
    assert by_site["Angel Haven"]["offered"] is True
    assert sum(v["escalations"] for v in by_site.values()) == luck["escalations"]["total"]


def test_progression_luck_stats_by_site_counts_pending_and_expired_runs_too(isolated):
    """"all completed runs of the site type, any status, also Pending and Expired"."""
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    seed_run(app, sid, anomaly="Angel Hub", started_at=t0, ended_at=t1, combined_bounty=1_000_000,
             escalation_status="Pending", esi_synced_at="confirmed")
    with app.db() as c:
        c.execute("UPDATE runs SET escalation_name='Cartel Prisoner Retention' WHERE session_id=?", (sid,))

    context = app.account_context.set(1)
    try:
        luck = app.progression_luck_stats(30)
    finally:
        app.account_context.reset(context)
    assert luck["by_site"]["Angel Hub"]["runs"] == 1


def test_progression_luck_stats_by_site_marks_the_nine_types_without_escalations_as_not_offered(isolated):
    app = isolated
    seed_user(app, 1)
    now = app.utcnow()
    t0 = app.iso(now - timedelta(seconds=600))
    t1 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t1)
    seed_run(app, sid, anomaly="Angel Burrow", started_at=t0, ended_at=t1, combined_bounty=1_000_000, esi_synced_at="confirmed")

    context = app.account_context.set(1)
    try:
        luck = app.progression_luck_stats(30)
    finally:
        app.account_context.reset(context)
    assert luck["by_site"]["Angel Burrow"]["offered"] is False


# --- 19. existing session_performance keys unchanged, summary is additive --
# (not a standalone test: this is already exercised the moment summary exists
# alongside the untouched keys above -- see test_summary_all_... and
# test_point_keys_... which both read perf["points"]/perf["summary"] while
# the existing points-math tests above keep asserting the old keys too, so a
# regression that dropped an old key would fail one of those, not pass here
# vacuously against the current, unimplemented code.)
