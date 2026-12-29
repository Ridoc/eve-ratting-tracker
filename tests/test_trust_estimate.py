"""TDD RED coverage for BATCH_1 of plan-spec-ux-trust-numbers.yaml (DESIGN.ESTIMATE + bounty_state).

Not implemented yet: ESTIMATE_MIN_RUNS, site_bounty_estimate, the `estimate` key of
GET /api/site-times and POST /api/run/{rid}/prepare-completion, and enrich()'s
bounty_state. Every test here must fail until BATCH_1 lands.

All timestamps are relative to app.utcnow() because of the rolling 90-day cutoff.
Postgres runs only when ACCOUNT_TEST_POSTGRES_URL is set (a disposable container).
"""
import importlib
import json
import os
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

MIN = 1_000_000
ROCK_HAVEN = "Rock Haven · Pirate Gate"
GAS_HAVEN = "Gas Haven · Chemical Factory"
SITE = "Angel Haven"
NUMBER_KEYS = ("avg_bounty", "median_bounty", "avg_isk_hr", "median_seconds")


# --- isolated app fixture: same shape as tests/test_ship_tracking.py:isolated ---
@pytest.fixture(params=["sqlite"] + (["postgres"] if os.getenv("ACCOUNT_TEST_POSTGRES_URL") else []))
def isolated(monkeypatch, tmp_path, request):
    monkeypatch.setenv("TRACKER_DB_PATH", str(tmp_path / "trust-estimate.db"))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("EVE_CALLBACK_URL", "https://testserver/callback")
    monkeypatch.setenv("EVE_CLIENT_ID", "test-client")
    pg_admin = None
    if request.param == "postgres":
        import psycopg
        import uuid
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        pg_admin = psycopg.connect(os.environ["ACCOUNT_TEST_POSTGRES_URL"], autocommit=True)
        database = "trust_estimate_test_" + uuid.uuid4().hex
        pg_admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        monkeypatch.setenv("DATABASE_URL", make_conninfo(os.environ["ACCOUNT_TEST_POSTGRES_URL"], dbname=database))
    import app
    app = importlib.reload(app)

    async def sync(cid):
        assert await app.row_char(cid) is not None

    app.real_sync_character = app.sync_character
    monkeypatch.setattr(app, "sync_character", sync)
    yield app
    if pg_admin:
        pg_admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
        pg_admin.close()


def authenticate(app, monkeypatch, client, cid, *, owner=None):
    start = client.get("/login")
    assert start.status_code == 303, start.text
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    claims = {"sub": f"CHARACTER:EVE:{cid}", "owner": owner or f"owner-{cid}", "name": f"Pilot {cid}", "exp": int(time.time()) + 1200}

    async def exchange(code, verifier):
        return {"access_token": "secret-access", "refresh_token": "secret-refresh"}

    async def validate(token):
        return claims

    monkeypatch.setattr(app.accounts, "exchange", exchange)
    monkeypatch.setattr(app.accounts, "validate_token", validate)
    result = client.get("/callback", params={"code": "valid-code", "state": state})
    if result.status_code == 303:
        client.headers["X-CSRF-Token"] = client.get("/api/account").json()["csrf"]
    return result


def api_client(app):
    return TestClient(app.app, base_url="https://testserver", follow_redirects=False)


def login(app, monkeypatch):
    c = api_client(app)
    assert authenticate(app, monkeypatch, c, 1001).status_code == 303
    return c


def seed_est_run(app, uid=1, *, duration=900, bounty=30 * MIN, hours_ago=2, anomaly=SITE, variant=ROCK_HAVEN,
                 status="complete", participants=(1001,), split=None, synced=True, ended=True):
    """One run of exactly `duration` seconds ended `hours_ago` ago. Confirmed (esi_synced_at set) by default."""
    now = app.utcnow()
    end_dt = now - timedelta(hours=hours_ago)
    started = app.iso(end_dt - timedelta(seconds=duration))
    with app.db() as c:
        if app.USE_POSTGRES:
            c.execute("INSERT INTO users(id,created_at) VALUES(?,?) ON CONFLICT(id) DO NOTHING", (uid, int(time.time())))
        else:
            c.execute("INSERT OR IGNORE INTO users(id,created_at) VALUES(?,?)", (uid, int(time.time())))
    sql = ("INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,status,combined_bounty,"
           "system_name,ships_json,bounty_split_json,esi_synced_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)")
    args = (uid, anomaly, variant, started, app.iso(end_dt) if ended else None, json.dumps(list(participants)), status,
            bounty, "W-16DY", "[]", json.dumps(split) if split is not None else None,
            app.iso(now) if synced else None)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def seed_three(app, uid=1, **kw):
    """Durations 600/900/1200 s, bounties 30M/60M/90M: avg 60M, median 60M, per-run isk/h 180M/240M/270M."""
    for d, b, h in ((600, 30 * MIN, 2), (900, 60 * MIN, 3), (1200, 90 * MIN, 4)):
        seed_est_run(app, uid, duration=d, bounty=b, hours_ago=h, **kw)


def site_estimate(c, variant=ROCK_HAVEN, anomaly=SITE):
    r = c.get("/api/site-times", params={"anomaly": anomaly, "variant": variant})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "estimate" in body, "site-times must carry the additive key `estimate`"
    return body["estimate"]


def pure_estimate(app, variant=ROCK_HAVEN, anomaly=SITE, uid=1):
    now = app.utcnow()
    with app.db() as c:
        runs = c.execute(f"SELECT * FROM runs WHERE user_id={int(uid)}").fetchall()
    return app.site_bounty_estimate(runs, anomaly=anomaly, variant=variant, cutoff=now - timedelta(days=90), now=now)


def assert_all_null(est):
    for k in NUMBER_KEYS:
        assert est[k] is None, k


def assert_three_run_numbers(est):
    assert est["ready"] is True
    assert est["runs"] == 3 and est["min_runs"] == 3 and est["days"] == 90 and est["unit"] == "fleet"
    assert est["avg_bounty"] == pytest.approx(60 * MIN)
    assert est["median_bounty"] == pytest.approx(60 * MIN)
    assert est["avg_isk_hr"] == pytest.approx((180 + 240 + 270) / 3 * MIN)
    assert est["median_seconds"] == 900


# ---------------------------------------------------------------------------
# constant + pure function
# ---------------------------------------------------------------------------

def test_estimate_min_runs_constant_is_three(isolated):
    assert isolated.ESTIMATE_MIN_RUNS == 3


def test_pure_ready_at_three_confirmed_runs_with_exact_numbers(isolated):
    seed_three(isolated)
    est = pure_estimate(isolated)
    assert_three_run_numbers(est)
    assert est["variant"] == ROCK_HAVEN


def test_pure_two_runs_not_ready_and_every_number_null(isolated):
    seed_est_run(isolated, duration=600, bounty=30 * MIN)
    seed_est_run(isolated, duration=900, bounty=60 * MIN, hours_ago=3)
    est = pure_estimate(isolated)
    assert est["ready"] is False and est["runs"] == 2 and est["min_runs"] == 3
    assert_all_null(est)


def test_pure_zero_runs_not_ready_and_every_number_null(isolated):
    est = pure_estimate(isolated)
    assert est["ready"] is False and est["runs"] == 0
    assert_all_null(est)


def test_pure_accepts_plain_dict_rows(isolated):
    app = isolated
    now = app.utcnow()
    runs = []
    for i, (d, b) in enumerate(((600, 30 * MIN), (900, 60 * MIN), (1200, 90 * MIN))):
        end = now - timedelta(hours=2 + i)
        runs.append({"id": i + 1, "status": "complete", "anomaly": SITE, "variant": ROCK_HAVEN,
                     "started_at": app.iso(end - timedelta(seconds=d)), "ended_at": app.iso(end),
                     "paused_at": None, "paused_seconds": 0, "combined_bounty": b,
                     "esi_synced_at": app.iso(now), "participants_json": "[1001]", "bounty_split_json": None})
    est = app.site_bounty_estimate(runs, anomaly=SITE, variant=ROCK_HAVEN, cutoff=now - timedelta(days=90), now=now)
    assert_three_run_numbers(est)


def test_pure_excludes_non_qualifying_runs(isolated):
    app = isolated
    seed_three(app)
    seed_est_run(app, duration=300, bounty=900 * MIN, synced=False)                    # pending
    seed_est_run(app, duration=300, bounty=0)                                          # zero bounty
    seed_est_run(app, duration=300, bounty=900 * MIN, variant=GAS_HAVEN)               # other variant
    seed_est_run(app, duration=300, bounty=900 * MIN, anomaly="Angel Hub")             # other site
    seed_est_run(app, duration=300, bounty=900 * MIN, hours_ago=91 * 24)               # older than 90 days
    seed_est_run(app, duration=300, bounty=900 * MIN, status="cancelled")              # not complete
    seed_est_run(app, uid=2, duration=300, bounty=900 * MIN)                           # other user's row, passed anyway below
    est = pure_estimate(app, uid=1)
    assert_three_run_numbers(est)


def test_pure_default_variant_normalisation(isolated):
    app = isolated
    seed_est_run(app, duration=600, bounty=30 * MIN, hours_ago=2, variant=None)
    seed_est_run(app, duration=900, bounty=60 * MIN, hours_ago=3, variant="")
    seed_est_run(app, duration=1200, bounty=90 * MIN, hours_ago=4, variant="Default")
    seed_est_run(app, duration=300, bounty=900 * MIN, variant=ROCK_HAVEN)  # named variant never blends in
    for asked in ("", "Default"):
        est = pure_estimate(app, variant=asked)
        assert_three_run_numbers(est)
    assert pure_estimate(app, variant=ROCK_HAVEN)["ready"] is False


# ---------------------------------------------------------------------------
# GET /api/site-times
# ---------------------------------------------------------------------------

def test_site_times_estimate_ready_at_three_confirmed_runs(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    seed_three(app)
    assert_three_run_numbers(site_estimate(c))


def test_site_times_estimate_two_runs_not_ready_all_null(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    seed_est_run(app, duration=600, bounty=30 * MIN)
    seed_est_run(app, duration=900, bounty=60 * MIN, hours_ago=3)
    est = site_estimate(c)
    assert est["ready"] is False and est["runs"] == 2
    assert_all_null(est)


@pytest.mark.parametrize("excluded", [
    dict(synced=False), dict(bounty=0), dict(variant=GAS_HAVEN), dict(anomaly="Angel Hub"),
    dict(hours_ago=91 * 24), dict(uid=2),
])
def test_site_times_estimate_never_counts(isolated, monkeypatch, excluded):
    app = isolated
    c = login(app, monkeypatch)
    seed_est_run(app, duration=600, bounty=30 * MIN, hours_ago=2)
    seed_est_run(app, duration=900, bounty=60 * MIN, hours_ago=3)
    kw = dict(duration=1200, bounty=90 * MIN, hours_ago=4)
    kw.update(excluded)
    seed_est_run(app, **kw)  # would be the 3rd run if it counted
    est = site_estimate(c)
    assert est["ready"] is False and est["runs"] == 2
    assert_all_null(est)


def test_site_times_estimate_other_user_runs_do_not_leak(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    seed_three(app, uid=2, participants=(5005,))
    est = site_estimate(c)
    assert est["ready"] is False and est["runs"] == 0
    assert_all_null(est)
    assert all(p["character_id"] != 5005 for p in est.get("per_pilot", []))


def test_site_times_existing_keys_unchanged_and_anonymous_still_401(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    body = c.get("/api/site-times", params={"anomaly": SITE, "variant": ROCK_HAVEN}).json()
    assert "estimate" in body  # guard: the 401 check below must not pass vacuously
    for k in ("ok", "anomaly", "variant", "days", "scope", "overall", "fits"):
        assert k in body
    anon = api_client(app)
    assert anon.get("/api/site-times", params={"anomaly": SITE}).status_code == 401


# ---------------------------------------------------------------------------
# POST /api/run/{rid}/prepare-completion
# ---------------------------------------------------------------------------

def test_prepare_completion_returns_same_estimate_as_site_times(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    seed_three(app)
    seed_est_run(app, uid=2, duration=300, bounty=900 * MIN)  # other user, must not count
    rid = seed_est_run(app, duration=500, bounty=0, hours_ago=0, status="active", ended=False, synced=False)
    r = c.post(f"/api/run/{rid}/prepare-completion", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["bounty_pending"] is True
    assert "estimate" in body
    assert_three_run_numbers(body["estimate"])
    assert body["estimate"] == site_estimate(c)


def test_prepare_completion_estimate_not_ready_below_three(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    seed_est_run(app, duration=600, bounty=30 * MIN)
    rid = seed_est_run(app, duration=500, bounty=0, hours_ago=0, status="active", ended=False, synced=False)
    body = c.post(f"/api/run/{rid}/prepare-completion", json={}).json()
    assert "estimate" in body
    assert body["estimate"]["ready"] is False and body["estimate"]["runs"] == 1
    assert_all_null(body["estimate"])


# ---------------------------------------------------------------------------
# enrich: bounty_state
# ---------------------------------------------------------------------------

def test_enrich_bounty_state_confirmed_iff_esi_synced_at(isolated):
    app = isolated
    synced = seed_est_run(app, synced=True)
    pending = seed_est_run(app, synced=False)
    with app.db() as c:
        s = c.execute("SELECT * FROM runs WHERE id=?", (synced,)).fetchone()
        p = c.execute("SELECT * FROM runs WHERE id=?", (pending,)).fetchone()
    assert app.enrich(s)["bounty_state"] == "confirmed"
    assert app.enrich(p)["bounty_state"] == "pending"


def test_dashboard_recent_runs_carry_bounty_state(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    seed_est_run(app, synced=True, hours_ago=1)
    seed_est_run(app, synced=False, hours_ago=2)
    recent = c.get("/api/dashboard").json()["recent"]
    assert sorted(r["bounty_state"] for r in recent) == ["confirmed", "pending"]


# ---------------------------------------------------------------------------
# per_pilot
# ---------------------------------------------------------------------------

def per_pilot(est, cid):
    return next((p for p in est["per_pilot"] if p["character_id"] == cid), None)


def test_per_pilot_solo_uses_combined_bounty(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    seed_three(app, participants=(1001,))
    est = site_estimate(c)
    p = per_pilot(est, 1001)
    assert p is not None
    assert p["runs"] == 3 and p["ready"] is True
    assert p["avg_bounty"] == pytest.approx(60 * MIN)
    assert p["avg_isk_hr"] == pytest.approx((180 + 240 + 270) / 3 * MIN)
    assert per_pilot(pure_estimate(app), 1001)["avg_bounty"] == pytest.approx(60 * MIN)


def test_per_pilot_fleet_uses_split_share_and_skips_splitless_multi_pilot_run(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    fleet = (1001, 1002)
    # pilot 1002 shares: 10M/600s, 20M/900s, 30M/1200s; the foreign key "9999" in the split is not an own run character
    for d, total, share, h in ((600, 30 * MIN, 10 * MIN, 2), (900, 60 * MIN, 20 * MIN, 3), (1200, 90 * MIN, 30 * MIN, 4)):
        seed_est_run(app, duration=d, bounty=total, hours_ago=h, participants=fleet,
                     split={"1001": total - share - MIN, "1002": share, "9999": MIN})
    seed_est_run(app, duration=300, bounty=500 * MIN, hours_ago=5, participants=fleet)  # split-less multi-pilot
    est = site_estimate(c)
    assert est["runs"] == 4 and est["ready"] is True  # fleet figure still counts the split-less run
    p = per_pilot(est, 1002)
    assert p["runs"] == 3 and p["ready"] is True
    assert p["avg_bounty"] == pytest.approx(20 * MIN)
    assert p["avg_isk_hr"] == pytest.approx((10 / 600 + 20 / 900 + 30 / 1200) / 3 * MIN * 3600)
    assert per_pilot(est, 9999) is None


def test_per_pilot_ready_only_at_three_runs_of_that_pilot(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    for d, total, h in ((600, 30 * MIN, 2), (900, 60 * MIN, 3), (1200, 90 * MIN, 4)):
        seed_est_run(app, duration=d, bounty=total, hours_ago=h, participants=(1001, 1003),
                     split={"1001": total / 2, "1003": total / 2})
    seed_est_run(app, duration=700, bounty=40 * MIN, hours_ago=5, participants=(1001,))
    est = site_estimate(c)
    assert est["runs"] == 4
    assert per_pilot(est, 1001)["ready"] is True and per_pilot(est, 1001)["runs"] == 4
    # 1003 has 3 runs: ready; now drop one of them below the minimum with a second pilot of only 2 runs
    seed_est_run(app, duration=800, bounty=40 * MIN, hours_ago=6, participants=(1004,))
    seed_est_run(app, duration=800, bounty=40 * MIN, hours_ago=7, participants=(1004,))
    est = site_estimate(c)
    low = per_pilot(est, 1004)
    assert low is not None and low["runs"] == 2 and low["ready"] is False
    assert low["avg_bounty"] is None and low["avg_isk_hr"] is None
    assert per_pilot(est, 1003)["ready"] is True


def test_per_pilot_character_ids_come_only_from_own_run_rows(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    seed_three(app, participants=(1001,))
    seed_three(app, uid=2, participants=(7007,))  # another user's pilot, same site and variant
    est = site_estimate(c)
    assert {p["character_id"] for p in est["per_pilot"]} <= {1001}
    assert per_pilot(est, 1001) is not None


# --- BATCH_2 TDD: pending_runs and stats.today_pending_runs (DESIGN.BADGE) ---
# Backend counts may already be implemented when this block runs; passing is fine here.
def boot_json(c, path):
    import re
    r = c.get(path)
    assert r.status_code == 200, r.text[:300]
    return json.loads(re.search(r"window\.__BOOTSTRAP__=(.*?);</script>", r.text, re.S)[1])


def seed_session_with_runs(app, uid, synced_flags, *, hours_ago=3):
    """A complete session of len(synced_flags) complete runs; flag True = confirmed (esi_synced_at set)."""
    now = app.utcnow()
    with app.db() as c:
        sql = ("INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value) "
               "VALUES(?,?,?,'complete',0,0)")
        args = (uid, app.iso(now - timedelta(hours=hours_ago + 1)), app.iso(now - timedelta(hours=hours_ago - 0.5)))
        if app.USE_POSTGRES:
            sid = c.execute(sql + " RETURNING id", args).fetchone()["id"]
        else:
            sid = c.execute(sql, args).lastrowid
    for i, synced in enumerate(synced_flags):
        rid = seed_est_run(app, uid, duration=600, bounty=10 * MIN, hours_ago=hours_ago + 0.1 * i, synced=synced)
        with app.db() as c:
            c.execute("UPDATE runs SET session_id=? WHERE id=?", (sid, rid))
    return sid


def perf_row(app, uid, sid):
    ctx = app.account_context.set(uid)
    try:
        perf = app.session_performance()
    finally:
        app.account_context.reset(ctx)
    return next(r for r in perf["rows"] if r["id"] == sid)


def test_session_performance_pending_runs_counts_unsynced_complete_runs(isolated, monkeypatch):
    app = isolated
    login(app, monkeypatch)
    sid = seed_session_with_runs(app, 1, [False, True, False, True, False])
    other = seed_session_with_runs(app, 1, [True, True], hours_ago=6)
    allsynced = perf_row(app, 1, other)
    assert allsynced["pending_runs"] == 0
    row = perf_row(app, 1, sid)
    assert row["pending_runs"] == 3
    assert row["sites"] == 5


def test_history_session_dicts_carry_pending_runs(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    sid = seed_session_with_runs(app, 1, [False, False, True])
    done = seed_session_with_runs(app, 1, [True], hours_ago=6)
    sessions = {s["id"]: s for s in boot_json(c, "/history")["history"]["sessions"]}
    assert sessions[sid]["pending_runs"] == 2
    assert sessions[done]["pending_runs"] == 0


def test_dashboard_today_pending_runs_counts_own_unsynced_runs_ended_today(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    assert c.get("/api/dashboard").json()["stats"]["today_pending_runs"] == 0
    seed_est_run(app, hours_ago=0.02, synced=False)
    seed_est_run(app, hours_ago=0.03, synced=False)
    seed_est_run(app, hours_ago=0.04, synced=True)       # confirmed: not counted
    seed_est_run(app, hours_ago=72, synced=False)        # not today: not counted
    seed_est_run(app, uid=2, hours_ago=0.02, synced=False)  # another user: never counted
    assert c.get("/api/dashboard").json()["stats"]["today_pending_runs"] == 2


def test_dashboard_today_pending_runs_zero_when_all_confirmed(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    seed_est_run(app, hours_ago=0.02, synced=True)
    seed_est_run(app, uid=2, hours_ago=0.02, synced=False)
    assert c.get("/api/dashboard").json()["stats"]["today_pending_runs"] == 0


# --- BATCH_3 TDD: History session total stays, ess / total_with_ess / escalation / rare added (A12, A34) ---
def seed_ess(app, uid, amount, *, session_id=None, minutes_ago=60, entry_id=None, character_id=1001):
    entry_id = entry_id or int(time.time_ns() % 10**12) + int(amount) % 997
    when = app.iso(app.utcnow() - timedelta(minutes=minutes_ago))
    with app.db() as c:
        c.execute("INSERT INTO ess_events(user_id,entry_id,character_id,date,amount,session_id,match_status) "
                  "VALUES(?,?,?,?,?,?,?)",
                  (uid, entry_id, character_id, when, amount, session_id, "auto" if session_id else "unassigned"))


def seed_money_session(app, uid, *, hours_ago=3, loot=0, salvage=0, escalation=0, status="Sold", rare=0, bounty=10 * MIN):
    """One complete session with one run carrying bounty/escalation/rare, plus session loot and salvage."""
    sid = seed_session_with_runs(app, uid, [True], hours_ago=hours_ago)
    with app.db() as c:
        c.execute("UPDATE sessions SET loot_value=?,salvage_value=? WHERE id=?", (loot, salvage, sid))
        c.execute("UPDATE runs SET combined_bounty=?,escalation_status=?,escalation_sale_value=?,rare_spawn_value=? "
                  "WHERE session_id=?", (bounty, status if escalation else None, escalation, rare, sid))
    return sid


def history_session(c, sid):
    return next(s for s in boot_json(c, "/history")["history"]["sessions"] if s["id"] == sid)


def test_history_session_total_unchanged_and_carries_ess_split_keys(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    sid = seed_money_session(app, 1, loot=2 * MIN, salvage=3 * MIN, escalation=30 * MIN, rare=5 * MIN)
    seed_ess(app, 1, 7 * MIN, session_id=sid, entry_id=9001)
    seed_ess(app, 1, 1 * MIN, session_id=sid, entry_id=9002)
    s = history_session(c, sid)
    assert s["total"] == 10 * MIN + 2 * MIN + 3 * MIN + 35 * MIN, "total must stay bounty+loot+salvage+bonus (no ESS)"
    assert s["bonus"] == 35 * MIN
    assert s["ess"] == 8 * MIN
    assert s["total_with_ess"] == s["total"] + 8 * MIN
    assert s["escalation"] == 30 * MIN
    assert s["rare"] == 5 * MIN


def test_history_session_escalation_counts_sold_and_ran_myself_only(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    ran = seed_money_session(app, 1, escalation=20 * MIN, status="Ran Myself", rare=1 * MIN)
    other = seed_money_session(app, 1, hours_ago=6, escalation=9 * MIN, status="Expired", rare=0)
    s = history_session(c, ran)
    assert s["escalation"] == 20 * MIN and s["rare"] == 1 * MIN and s["bonus"] == 21 * MIN
    o = history_session(c, other)
    assert o["escalation"] == 0 and o["bonus"] == 0 and o["ess"] == 0 and o["total_with_ess"] == o["total"]


def test_history_session_ess_is_user_scoped(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    sid = seed_money_session(app, 1)
    seed_est_run(app, uid=2)  # creates user 2
    seed_ess(app, 1, 4 * MIN, session_id=sid, entry_id=9101)
    seed_ess(app, 2, 99 * MIN, session_id=sid, entry_id=9102)  # foreign row pointing at my session id
    seed_ess(app, 1, 6 * MIN, session_id=None, entry_id=9103)  # unassigned: not part of any session
    s = history_session(c, sid)
    assert s["ess"] == 4 * MIN
    assert s["total_with_ess"] == s["total"] + 4 * MIN


def test_perf_rows_carry_escalation_and_rare_and_total_matches_history_total_with_ess(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    sid = seed_money_session(app, 1, loot=2 * MIN, salvage=3 * MIN, escalation=30 * MIN, rare=5 * MIN)
    seed_ess(app, 1, 7 * MIN, session_id=sid, entry_id=9201)
    row = perf_row(app, 1, sid)
    assert row["escalation"] == 30 * MIN and row["rare"] == 5 * MIN
    assert row["bonus"] == 35 * MIN
    assert row["total_isk"] == row["bounty"] + row["ess"] + row["loot"] + row["salvage"] + row["bonus"]
    s = history_session(c, sid)
    assert s["total_with_ess"] == row["total_isk"] == 10 * MIN + 7 * MIN + 2 * MIN + 3 * MIN + 35 * MIN
    assert s["total"] == row["total_isk"] - 7 * MIN


def test_dashboard_boot_perf_total_equals_sum_of_history_total_with_ess(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    a = seed_money_session(app, 1, hours_ago=3, escalation=30 * MIN, rare=5 * MIN)
    b = seed_money_session(app, 1, hours_ago=8, loot=4 * MIN)
    seed_ess(app, 1, 7 * MIN, session_id=a, entry_id=9301)
    seed_ess(app, 1, 2 * MIN, session_id=b, entry_id=9302)
    perf = boot_json(c, "/?days=7")["perf"]
    sessions = [s for s in boot_json(c, "/history")["history"]["sessions"] if s["id"] in (a, b)]
    assert perf["total_isk"] == sum(s["total_with_ess"] for s in sessions)


def test_total_panel_has_no_double_count_of_assigned_ess(isolated, monkeypatch):
    """The old heatmap panel's formula = sum(History session total) + every ESS event in the window.
    That must equal perf.total_isk + the unassigned ESS amount: assigned ESS is in perf once, never twice.
    The panel itself is now the Total ISK strip (dashboard_beta.js), but the underlying invariant this
    test checks - perf.total_isk never double-counts assigned ESS - is unchanged."""
    app = isolated
    c = login(app, monkeypatch)
    sid = seed_money_session(app, 1, hours_ago=3, loot=2 * MIN, escalation=30 * MIN, rare=5 * MIN)
    seed_ess(app, 1, 7 * MIN, session_id=sid, entry_id=9401, minutes_ago=90)
    seed_ess(app, 1, 3 * MIN, session_id=None, entry_id=9402, minutes_ago=80)
    cutoff = app.utcnow() - timedelta(days=7)
    history = boot_json(c, "/history?days=7")["history"]
    panel = (sum(s["total"] for s in history["sessions"] if app.parse_iso(s["ended_at"]) >= cutoff)
             + sum(e["amount"] for e in history["ess"] if app.parse_iso(e["date"]) >= cutoff))
    perf = boot_json(c, "/?days=7")["perf"]
    unassigned = sum(e["amount"] for e in history["ess"]
                     if e["session_id"] is None and app.parse_iso(e["date"]) >= cutoff)
    assert unassigned == 3 * MIN
    assert panel == perf["total_isk"] + unassigned


def test_runless_ess_only_session_has_history_row_total_with_ess_but_no_dashboard_row(isolated, monkeypatch):
    app = isolated
    c = login(app, monkeypatch)
    now = app.utcnow()
    with app.db() as conn:
        sql = "INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value) VALUES(?,?,?,'complete',0,0)"
        args = (1, app.iso(now - timedelta(hours=3)), app.iso(now - timedelta(hours=2)))
        sid = (conn.execute(sql + " RETURNING id", args).fetchone()["id"] if app.USE_POSTGRES
               else conn.execute(sql, args).lastrowid)
    seed_ess(app, 1, 9 * MIN, session_id=sid, entry_id=9501)
    s = history_session(c, sid)
    assert s["total"] == 0 and s["ess"] == 9 * MIN and s["total_with_ess"] == 9 * MIN
    assert s["escalation"] == 0 and s["rare"] == 0
    assert all(r["id"] != sid for r in boot_json(c, "/?days=7")["perf"]["rows"])
