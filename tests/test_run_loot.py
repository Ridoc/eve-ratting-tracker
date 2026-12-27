"""TDD RED coverage for BATCH_5 of plan-spec-ux-trust-numbers.yaml (DESIGN.RUN_LOOT backend).

Not implemented yet: runs.loot_value / runs.salvage_value, the present-key update in
POST /api/run/{rid}/bonus, and the run-loot terms in enrich, session_performance, /history,
the History chart buckets and dashboard_payload. Every test here must fail until BATCH_5 lands.
Postgres runs only when ACCOUNT_TEST_POSTGRES_URL is set.
"""
import importlib
import json
import os
import re
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

MIN = 1_000_000


@pytest.fixture(params=["sqlite"] + (["postgres"] if os.getenv("ACCOUNT_TEST_POSTGRES_URL") else []))
def isolated(monkeypatch, tmp_path, request):
    monkeypatch.setenv("TRACKER_DB_PATH", str(tmp_path / "run-loot.db"))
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
        database = "run_loot_test_" + uuid.uuid4().hex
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


def authenticate(app, monkeypatch, client, cid):
    start = client.get("/login")
    assert start.status_code == 303, start.text
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    claims = {"sub": f"CHARACTER:EVE:{cid}", "owner": f"owner-{cid}", "name": f"Pilot {cid}", "exp": int(time.time()) + 1200}

    async def exchange(code, verifier):
        return {"access_token": "secret-access", "refresh_token": "secret-refresh"}

    async def validate(token):
        return claims

    monkeypatch.setattr(app.accounts, "exchange", exchange)
    monkeypatch.setattr(app.accounts, "validate_token", validate)
    result = client.get("/callback", params={"code": "valid-code", "state": state})
    assert result.status_code == 303, result.text
    client.headers["X-CSRF-Token"] = client.get("/api/account").json()["csrf"]


@pytest.fixture
def client(isolated, monkeypatch):
    c = TestClient(isolated.app, base_url="https://testserver", follow_redirects=False)
    authenticate(isolated, monkeypatch, c, 1001)
    return c


def boot_of(response):
    assert response.status_code == 200, response.text[:300]
    return json.loads(re.search(r"window\.__BOOTSTRAP__=(.*?);</script>", response.text, re.S)[1])


def insert_row(app, sql, args):
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def seed_session(app, *, ended_ago_min=30, loot=0, salvage=0, active=False):
    now = app.utcnow()
    return insert_row(
        app, "INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value) VALUES(?,?,?,?,?,?)",
        (1, app.iso(now - timedelta(hours=2)), None if active else app.iso(now - timedelta(minutes=ended_ago_min)),
         "active" if active else "complete", loot, salvage))


def seed_run(app, session_id, *, bounty=10 * MIN, ended_ago_min=40, status="complete"):
    now = app.utcnow()
    end = now - timedelta(minutes=ended_ago_min)
    return insert_row(
        app, "INSERT INTO runs(user_id,anomaly,started_at,ended_at,participants_json,status,combined_bounty,"
             "system_name,ships_json,session_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (1, "Angel Haven", app.iso(end - timedelta(minutes=10)), app.iso(end), "[1001]", status, bounty,
         "W-16DY", "[]", session_id))


def set_run_loot(app, rid, loot, salvage):
    with app.db() as c:
        c.execute("UPDATE runs SET loot_value=?,salvage_value=? WHERE id=?", (loot, salvage, rid))


def stored(app, rid):
    with app.db() as c:
        r = c.execute("SELECT loot_value,salvage_value FROM runs WHERE id=?", (rid,)).fetchone()
    return float(r["loot_value"]), float(r["salvage_value"])


def post_bonus(client, rid, body):
    r = client.post(f"/api/run/{rid}/bonus", json=body)
    assert r.status_code == 200, r.text
    return r


def seeded_loot_run(app, *, session_loot=0, session_salvage=0, loot=3 * MIN, salvage=2 * MIN, active=False):
    sid = seed_session(app, loot=session_loot, salvage=session_salvage, active=active)
    rid = seed_run(app, sid)
    set_run_loot(app, rid, loot, salvage)
    return sid, rid


# --- schema / migration ---
def test_runs_columns_exist_default_zero(isolated, client):
    app = isolated
    rid = seed_run(app, None)
    assert stored(app, rid) == (0.0, 0.0)


def test_migration_is_idempotent(isolated, client):
    app = isolated
    rid = seed_run(app, None)
    set_run_loot(app, rid, 5 * MIN, 1 * MIN)
    app.init_db()
    app.init_db()
    assert stored(app, rid) == (5 * MIN, 1 * MIN)


# --- bonus endpoint write rules ---
def test_bonus_saves_loot_and_salvage_when_present(isolated, client):
    rid = seed_run(isolated, None)
    post_bonus(client, rid, {"loot_value": 4 * MIN, "salvage_value": 1.5 * MIN})
    assert stored(isolated, rid) == (4 * MIN, 1.5 * MIN)


def test_bonus_absent_keys_leave_values_untouched(isolated, client):
    rid = seed_run(isolated, None)
    set_run_loot(isolated, rid, 4 * MIN, 1 * MIN)
    post_bonus(client, rid, {"notes": "only a note"})
    assert stored(isolated, rid) == (4 * MIN, 1 * MIN)


def test_bonus_only_one_key_present_updates_only_that_column(isolated, client):
    rid = seed_run(isolated, None)
    set_run_loot(isolated, rid, 4 * MIN, 1 * MIN)
    post_bonus(client, rid, {"salvage_value": 9 * MIN})
    assert stored(isolated, rid) == (4 * MIN, 9 * MIN)
    post_bonus(client, rid, {"loot_value": 2 * MIN})
    assert stored(isolated, rid) == (2 * MIN, 9 * MIN)


def test_beta_repair_body_does_not_zero_loot(isolated, client):
    """Bonus body without loot/salvage keys (an older client shape): stored values must not be zeroed."""
    rid = seed_run(isolated, None)
    set_run_loot(isolated, rid, 4 * MIN, 1 * MIN)
    post_bonus(client, rid, {"escalation_name": "", "escalation_status": "", "escalation_sale_value": 0,
                             "rare_spawn_type": "", "rare_spawn_name": "", "rare_spawn_value": 0, "notes": ""})
    assert stored(isolated, rid) == (4 * MIN, 1 * MIN)


def test_bonus_negative_values_clamp_to_zero(isolated, client):
    rid = seed_run(isolated, None)
    set_run_loot(isolated, rid, 4 * MIN, 1 * MIN)
    post_bonus(client, rid, {"loot_value": -5 * MIN, "salvage_value": -1})
    assert stored(isolated, rid) == (0.0, 0.0)


def test_bonus_explicit_zero_clears_value(isolated, client):
    rid = seed_run(isolated, None)
    set_run_loot(isolated, rid, 4 * MIN, 1 * MIN)
    post_bonus(client, rid, {"loot_value": 0, "salvage_value": 0})
    assert stored(isolated, rid) == (0.0, 0.0)


# --- totals ---
def test_enrich_total_isk_includes_loot_and_salvage(isolated, client):
    app = isolated
    rid = seed_run(app, None, bounty=10 * MIN)
    set_run_loot(app, rid, 3 * MIN, 2 * MIN)
    run = client.get(f"/api/run/{rid}").json()["run"]
    assert run["loot_value"] == 3 * MIN and run["salvage_value"] == 2 * MIN
    assert run["bonus"] == 0
    assert run["total_isk"] == 15 * MIN


def test_history_session_run_and_session_loot_split_and_summed(isolated, client):
    app = isolated
    sid, _ = seeded_loot_run(app, session_loot=1 * MIN, session_salvage=500_000)
    h = boot_of(client.get("/history"))["history"]
    s = next(x for x in h["sessions"] if x["id"] == sid)
    assert (s["run_loot"], s["run_salvage"]) == (3 * MIN, 2 * MIN)
    assert (s["session_loot"], s["session_salvage"]) == (1 * MIN, 500_000)
    assert s["loot"] == 4 * MIN and s["salvage"] == 2.5 * MIN
    assert s["total"] == 10 * MIN + 4 * MIN + 2.5 * MIN
    assert s["ess"] == 0 and s["total_with_ess"] == s["total"]


def test_history_total_stays_ess_free_but_total_with_ess_adds_it(isolated, client):
    app = isolated
    sid, _ = seeded_loot_run(app)
    with app.db() as c:
        c.execute("INSERT INTO ess_events(user_id,entry_id,character_id,date,amount,session_id,match_status) "
                  "VALUES(1,?,?,?,?,?,?)", (881, 1001, app.iso(app.utcnow() - timedelta(minutes=35)), 6 * MIN, sid, "auto"))
    s = next(x for x in boot_of(client.get("/history"))["history"]["sessions"] if x["id"] == sid)
    assert s["total"] == 15 * MIN
    assert s["ess"] == 6 * MIN and s["total_with_ess"] == 21 * MIN


def test_history_chart_buckets_add_run_loot_on_run_end_day(isolated, client):
    app = isolated
    seeded_loot_run(app)
    chart = boot_of(client.get("/history"))["history"]["chart_data"]
    assert sum(d["loot"] for d in chart) == 3 * MIN
    assert sum(d["salvage"] for d in chart) == 2 * MIN
    day = (app.utcnow() - timedelta(minutes=40)).date().isoformat()
    bucket = next(d for d in chart if d["date"] == day)
    assert (bucket["loot"], bucket["salvage"]) == (3 * MIN, 2 * MIN)


def test_session_performance_rows_carry_loot_fields_and_total(isolated, client):
    app = isolated
    sid, _ = seeded_loot_run(app, session_loot=1 * MIN, session_salvage=0)
    perf = boot_of(client.get("/dashboard?days=7"))["perf"]
    row = next(r for r in perf["rows"] if r["id"] == sid)
    assert (row["run_loot"], row["run_salvage"]) == (3 * MIN, 2 * MIN)
    assert (row["session_loot"], row["session_salvage"]) == (1 * MIN, 0)
    assert row["total_isk"] == 10 * MIN + 4 * MIN + 2 * MIN
    assert perf["total_isk"] == row["total_isk"]


def test_dashboard_payload_active_session_sums_run_loot(isolated, client):
    app = isolated
    sid = seed_session(app, active=True)
    for loot, salvage in ((3 * MIN, 1 * MIN), (2 * MIN, 0)):
        rid = seed_run(app, sid)
        set_run_loot(app, rid, loot, salvage)
    session = client.get("/api/dashboard").json()["session"]
    assert session["id"] == sid
    assert session["run_loot"] == 5 * MIN and session["run_salvage"] == 1 * MIN


def test_bonus_rejects_non_finite_or_huge_loot(isolated, client):
    rid = seed_run(isolated, None)
    for bad in (1e999, 1e308, 2e15):
        r = client.post(f"/api/run/{rid}/bonus", content='{"loot_value": %s}' % repr(bad).replace("inf", "1e999"), headers={"Content-Type": "application/json"})
        assert r.status_code == 400, bad
    assert stored(isolated, rid) == (0.0, 0.0)
    assert client.get(f"/api/run/{rid}").status_code == 200
