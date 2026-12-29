"""TDD RED coverage for BATCH_1 of plan-spec-eve-ratting-ship-corp-sharing.yaml:
F1_DATA_MODEL (bounty_split_json, cache_ship_type_id, pure pilot helpers, enrich output).

None of the new columns/helpers exist yet in app.py -- every test here is expected
to fail (AttributeError for missing helpers, OperationalError/UndefinedColumn for
missing columns, or a plain assertion mismatch against current behaviour).
"""
import asyncio
import importlib
import json
import os
import re
import threading
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient


# --- isolated app fixture: same shape as tests/test_accounts.py:isolated / ---
# --- tests/test_account_merge.py:isolated_merge, duplicated per that file's own convention ---
@pytest.fixture(params=["sqlite"] + (["postgres"] if os.getenv("ACCOUNT_TEST_POSTGRES_URL") else []))
def isolated(monkeypatch, tmp_path, request):
    monkeypatch.setenv("TRACKER_DB_PATH", str(tmp_path / "ship-tracking.db"))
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
        database = "ship_tracking_test_" + uuid.uuid4().hex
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


def authenticate(app, monkeypatch, client, cid, *, connect=False, owner=None):
    if connect:
        start = client.post("/connect")
        assert start.status_code == 200, start.text
        url = start.json()["url"]
    else:
        start = client.get("/login")
        assert start.status_code == 303, start.text
        url = start.headers["location"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    claims = {"sub": f"CHARACTER:EVE:{cid}", "owner": owner or f"owner-{cid}", "name": f"Pilot {cid}", "exp": int(time.time()) + 1200}

    async def exchange(code, verifier):
        assert code == "valid-code" and len(verifier) >= 32
        return {"access_token": "secret-access", "refresh_token": "secret-refresh"}

    async def validate(token):
        assert token == "secret-access"
        return claims

    monkeypatch.setattr(app.accounts, "exchange", exchange)
    monkeypatch.setattr(app.accounts, "validate_token", validate)
    result = client.get("/callback", params={"code": "valid-code", "state": state})
    if result.status_code == 303:
        info = client.get("/api/account").json()
        client.headers["X-CSRF-Token"] = info["csrf"]
    return result


def api_client(app):
    return TestClient(app.app, base_url="https://testserver", follow_redirects=False)


def run_coroutine_isolated(coro):
    # A dedicated thread + fresh loop, so a stray "running loop" marker left
    # behind on the main thread by an earlier Playwright/ASGI test (observed
    # under the full suite, not in isolation) can never collide with this.
    box = {}
    def runner():
        loop = asyncio.new_event_loop()
        try:
            box["value"] = loop.run_until_complete(coro)
        except BaseException as e:
            box["error"] = e
        finally:
            loop.close()
    t = threading.Thread(target=runner)
    t.start()
    t.join()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def seed_run(app, *, participants, started_at, ended_at, status="complete", ships_json="[]", combined_bounty=0):
    pjson = participants if isinstance(participants, str) else json.dumps(participants)
    sql = (
        "INSERT INTO runs(user_id,anomaly,started_at,ended_at,participants_json,status,combined_bounty,system_name,ships_json) "
        "VALUES(1,'Angel Haven',?,?,?,?,?,?,?)"
    )
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", (started_at, ended_at, pjson, status, combined_bounty, "W-16DY", ships_json)).fetchone()["id"]
        return c.execute(sql, (started_at, ended_at, pjson, status, combined_bounty, "W-16DY", ships_json)).lastrowid


def seed_tick(app, entry_id, cid, date, amount):
    with app.db() as c:
        c.execute(
            "INSERT INTO wallet_entries(user_id,entry_id,character_id,date,amount,balance,ref_type,description,raw_json) "
            "VALUES(1,?,?,?,?,0,'bounty_prizes','tick','{}')",
            (entry_id, cid, date, amount),
        )


def get_run(app, rid):
    with app.db() as c:
        return dict(c.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone())


def reconcile(app):
    context = app.account_context.set(1)
    try:
        app.reconcile_bounties()
    finally:
        app.account_context.reset(context)


# ---------------------------------------------------------------------------
# ACCEPTANCE 1: single run, A=10M, B=4M -> split {A:10M,B:4M}, combined 14M;
# ACCEPTANCE 2 continues this as a two-run overlap invariant below.
# ---------------------------------------------------------------------------

def test_reconcile_bounties_splits_single_run_by_character_ticks(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, a, 1002, connect=True).status_code == 303

    started = "2026-09-05T12:00:00+00:00"
    ended = "2026-09-05T12:10:00+00:00"
    rid = seed_run(app, participants=[1001, 1002], started_at=started, ended_at=ended)
    seed_tick(app, 9001, 1001, ended, 10_000_000)
    seed_tick(app, 9002, 1002, ended, 4_000_000)

    reconcile(app)

    run = get_run(app, rid)
    assert run["combined_bounty"] == pytest.approx(14_000_000, rel=1e-6)
    split = json.loads(run["bounty_split_json"])
    assert split[str(1001)] == pytest.approx(10_000_000, rel=1e-6)
    assert split[str(1002)] == pytest.approx(4_000_000, rel=1e-6)


def test_reconcile_bounties_split_sums_to_combined_across_overlapping_runs(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, a, 1002, connect=True).status_code == 303

    r1 = seed_run(app, participants=[1001, 1002], started_at="2026-09-05T12:00:00+00:00", ended_at="2026-09-05T12:10:00+00:00")
    r2 = seed_run(app, participants=[1001, 1002], started_at="2026-09-05T12:10:00+00:00", ended_at="2026-09-05T12:20:00+00:00")
    # One payout per character at the end of r2; the conservative 20-minute
    # earning window spans both equal-length runs -> an even 50/50 split.
    seed_tick(app, 9101, 1001, "2026-09-05T12:20:00+00:00", 20_000_000)
    seed_tick(app, 9102, 1002, "2026-09-05T12:20:00+00:00", 10_000_000)

    reconcile(app)

    for rid in (r1, r2):
        run = get_run(app, rid)
        split = json.loads(run["bounty_split_json"])
        assert sum(split.values()) == pytest.approx(run["combined_bounty"], rel=1e-6)


# ---------------------------------------------------------------------------
# ACCEPTANCE 3a: ticks only for A -> split {A:x, B:0}
# ---------------------------------------------------------------------------

def test_reconcile_bounties_character_with_no_ticks_gets_zero_split(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, a, 1002, connect=True).status_code == 303

    started = "2026-09-05T12:00:00+00:00"
    ended = "2026-09-05T12:10:00+00:00"
    rid = seed_run(app, participants=[1001, 1002], started_at=started, ended_at=ended)
    seed_tick(app, 9201, 1001, ended, 10_000_000)

    reconcile(app)

    split = json.loads(get_run(app, rid)["bounty_split_json"])
    assert split[str(1001)] == pytest.approx(10_000_000, rel=1e-6)
    assert split[str(1002)] == 0


# ---------------------------------------------------------------------------
# ACCEPTANCE 3b: a run with unparseable participants_json has bounty_split_json
# NULL after reconcile.
# ---------------------------------------------------------------------------

def test_reconcile_bounties_unparseable_participants_leaves_split_null(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    rid = seed_run(app, participants="{not-valid-json", started_at="2026-09-05T12:00:00+00:00", ended_at="2026-09-05T12:10:00+00:00")

    reconcile(app)

    assert get_run(app, rid)["bounty_split_json"] is None


# ---------------------------------------------------------------------------
# ACCEPTANCE 4: aggregate_pilot_entries on one run flown by A and B in the same
# ship -> runs 1, pilots 2.
# ---------------------------------------------------------------------------

def test_aggregate_pilot_entries_counts_distinct_runs_and_pilots(isolated):
    app = isolated
    entries = [
        {"run_id": 1, "character_id": 1001, "anomaly": "Angel Haven", "ship_key": "n:Praxis",
         "ship_type_id": None, "ship": "Praxis", "fit_label": None, "seconds": 600, "bounty": 6_000_000, "isk_hr": 36_000_000},
        {"run_id": 1, "character_id": 1002, "anomaly": "Angel Haven", "ship_key": "n:Praxis",
         "ship_type_id": None, "ship": "Praxis", "fit_label": None, "seconds": 600, "bounty": 9_000_000, "isk_hr": 54_000_000},
    ]
    groups = app.aggregate_pilot_entries(entries, lambda e: e["ship_key"])
    group = groups["n:Praxis"] if isinstance(groups, dict) else next(g for g in groups if g.get("ship_key") == "n:Praxis" or g.get("name") == "n:Praxis")
    assert group["runs"] == 1
    assert group["pilots"] == 2


# ---------------------------------------------------------------------------
# ACCEPTANCE 5: pilot_match on a 2-participant legacy run with one legacy
# entry named after A -> 2 rows, A has that ship, B's ship is null.
# ---------------------------------------------------------------------------

def test_pilot_match_two_participant_legacy_run_matches_by_name(isolated):
    app = isolated
    run = {
        "participants_json": json.dumps([1001, 1002]),
        "ships_json": json.dumps([{"character": "Alice", "ship": "Praxis"}]),
    }
    names_by_cid = {1001: "Alice", 1002: "Bob"}
    rows = app.pilot_match(run, names_by_cid)
    assert len(rows) == 2
    by_cid = {r["character_id"]: r for r in rows}
    assert by_cid[1001]["ship"] == "Praxis"
    assert by_cid[1002]["ship"] is None


# ---------------------------------------------------------------------------
# ACCEPTANCE 6: POST /api/run/start with the existing test fixture's cached
# ship -> 200; run.ships pins the exact SHIPS_JSON_V2_ENTRY shape.
# ---------------------------------------------------------------------------

def test_run_start_uses_cached_ship_v2_entry(test_app):
    c = httpx.Client(cookies=test_app["cookies"], headers=test_app["headers"], base_url=test_app["base_url"], timeout=5, trust_env=False)
    try:
        r = c.post("/api/run/start", json={"anomaly": "Angel Haven", "variant": "Default", "participants": [90000001], "notes": ""})
        assert r.status_code == 200, r.text
        run = r.json()["run"]
        assert run["ships"] == [{
            "character_id": 90000001,
            "character": "Playwright Pilot",
            "ship_type_id": None,
            "ship": "Praxis",
            "ship_source": "cache",
            "fit_label": None,
            "has_fit_eft": False,
        }]
    finally:
        c.close()


# ---------------------------------------------------------------------------
# ACCEPTANCE 7: normalize_run_ships tolerates NULL, "[]", malformed JSON, and
# legacy shape; legacy rows get ship_source "legacy".
# ---------------------------------------------------------------------------

def test_normalize_run_ships_tolerates_null_empty_and_malformed(isolated):
    app = isolated
    assert app.normalize_run_ships(None) == []
    assert app.normalize_run_ships("[]") == []
    assert app.normalize_run_ships("{bad") == []  # malformed JSON must not raise


def test_normalize_run_ships_legacy_entries_get_legacy_ship_source(isolated):
    app = isolated
    raw = json.dumps([{"character": "Alice", "ship": "Praxis"}])
    out = app.normalize_run_ships(raw)
    assert len(out) == 1
    assert out[0]["ship_source"] == "legacy"


# ---------------------------------------------------------------------------
# ACCEPTANCE 8a: pilot_run_entries(only_characters={A}) on a multi-pilot run
# yields no entry for B, and A's bounty equals the split value for A, never
# the full combined_bounty.
# ---------------------------------------------------------------------------

def test_pilot_run_entries_only_characters_filters_and_uses_split_not_combined(isolated):
    app = isolated
    now = app.utcnow()
    ended = now - timedelta(seconds=100)
    started = ended - timedelta(seconds=600)
    run = {
        "id": 1, "status": "complete", "anomaly": "Angel Haven",
        "started_at": app.iso(started), "ended_at": app.iso(ended),
        "participants_json": json.dumps([1001, 1002]),
        "ships_json": "[]",
        "combined_bounty": 15_000_000,
        "bounty_split_json": json.dumps({"1001": 6_000_000, "1002": 9_000_000}),
        "esi_synced_at": app.iso(now),
        "paused_seconds": 0, "paused_at": None,
    }
    names_by_cid = {1001: "Alice", 1002: "Bob"}
    entries = list(app.pilot_run_entries([run], names_by_cid, cutoff=now - timedelta(days=1), now=now, only_characters={1001}))
    assert [e["character_id"] for e in entries] == [1001]
    assert entries[0]["bounty"] == pytest.approx(6_000_000, rel=1e-6)
    assert entries[0]["bounty"] != pytest.approx(15_000_000, rel=1e-6)


# ---------------------------------------------------------------------------
# ACCEPTANCE 8b: a multi-pilot run with no split yields no entries at all.
# ---------------------------------------------------------------------------

def test_pilot_run_entries_multi_pilot_without_split_yields_nothing(isolated):
    app = isolated
    now = app.utcnow()
    ended = now - timedelta(seconds=100)
    started = ended - timedelta(seconds=600)
    run = {
        "id": 2, "status": "complete", "anomaly": "Angel Haven",
        "started_at": app.iso(started), "ended_at": app.iso(ended),
        "participants_json": json.dumps([1001, 1002]),
        "ships_json": "[]",
        "combined_bounty": 15_000_000,
        "bounty_split_json": None,
        "esi_synced_at": app.iso(now),
        "paused_seconds": 0, "paused_at": None,
    }
    names_by_cid = {1001: "Alice", 1002: "Bob"}
    entries = list(app.pilot_run_entries([run], names_by_cid, cutoff=now - timedelta(days=1), now=now))
    assert entries == []


# ---------------------------------------------------------------------------
# ACCEPTANCE 9: enrich() output has no "ships_json" key anywhere, and no
# fit_eft raw text anywhere in its output.
# ---------------------------------------------------------------------------

def test_enrich_output_drops_ships_json_key_and_fit_eft_text(isolated):
    app = isolated
    secret_fit = "[Praxis, Secret Fit]\nSECRET-MODULE-TEXT"
    run = {
        "id": 1, "anomaly": "Angel Haven", "status": "complete",
        "started_at": "2026-09-05T12:00:00+00:00", "ended_at": "2026-09-05T12:10:00+00:00",
        "participants_json": json.dumps([90000001]),
        "ships_json": json.dumps([{
            "character_id": 90000001, "character": "Playwright Pilot",
            "ship_type_id": None, "ship": "Praxis", "ship_source": "cache",
            "fit_label": "pve", "fit_eft": secret_fit,
        }]),
        "combined_bounty": 1000, "paused_at": None, "paused_seconds": 0,
        "escalation_status": None, "escalation_sale_value": 0, "rare_spawn_value": 0,
    }
    out = app.enrich(run)
    assert "ships_json" not in out
    assert secret_fit not in json.dumps(out)


# ---------------------------------------------------------------------------
# ACCEPTANCE 10: sync_character, with ESI mocked, persists cache_ship_type_id.
# ---------------------------------------------------------------------------

def test_sync_character_persists_cache_ship_type_id(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    async def fake_esi_get(path, token=None, params=None):
        if path.endswith("/ship/"):
            return {"ship_type_id": 99999}
        if path.endswith("/skills/"):
            return {"total_sp": 0, "skills": []}
        if path.endswith("/skillqueue/"):
            return []
        if path.endswith("/wallet/journal/"):
            return []
        if path.endswith("/location/"):
            return {"solar_system_id": 30000142}
        if path.startswith("/universe/systems/"):
            return {"name": "Test System"}
        if path.startswith("/universe/types/"):
            return {"name": "TestShip"}
        return {}

    monkeypatch.setattr(app, "esi_get", fake_esi_get)

    async def exercise():
        context = app.account_context.set(1)
        try:
            await app.real_sync_character(1001)
        finally:
            app.account_context.reset(context)

    run_coroutine_isolated(exercise())

    with app.db() as c:
        row = c.execute("SELECT cache_ship_type_id FROM characters WHERE character_id=?", (1001,)).fetchone()
    assert row["cache_ship_type_id"] == 99999


# ===========================================================================
# BATCH_2: F1_API_AND_PROGRESSION
# None of POST /api/run/{rid}/ships, POST /api/run/{rid}/ships/detect,
# GET /api/ships/known, api_get_run's "pilots" key, or ship_performance /
# ship_site_performance / ship_coverage exist yet -- every test below is
# expected to fail (404 for a missing route, AttributeError for a missing
# function, or a KeyError/assertion on a missing "pilots" key).
# ===========================================================================

FAR_FUTURE = "2099-01-01T00:00:00+00:00"


def seed_ship_fixtures(app):
    """DESIGN.TEST_ESI_SEED: Praxis/Gila resolvable from type_names + esi_cache
    with zero network, plus the "Gunnery" skill-not-ship trap (ASSUMPTIONS
    app.py:187,398 -- type_names also holds skill names)."""
    with app.db() as c:
        for tid, name in ((47466, "Praxis"), (17715, "Gila"), (3300, "Gunnery")):
            if app.USE_POSTGRES:
                c.execute("INSERT INTO type_names(type_id,name) VALUES(?,?) ON CONFLICT(type_id) DO UPDATE SET name=EXCLUDED.name", (tid, name))
            else:
                c.execute("INSERT OR REPLACE INTO type_names(type_id,name) VALUES(?,?)", (tid, name))
        for key, payload in (
            ('public:/universe/types/47466/?{}', {"type_id": 47466, "name": "Praxis", "group_id": 27}),
            ('public:/universe/types/17715/?{}', {"type_id": 17715, "name": "Gila", "group_id": 26}),
            ('public:/universe/groups/27/?{}', {"group_id": 27, "category_id": 6}),
            ('public:/universe/groups/26/?{}', {"group_id": 26, "category_id": 6}),
            ('public:/universe/types/3300/?{}', {"type_id": 3300, "name": "Gunnery", "group_id": 255}),
            ('public:/universe/groups/255/?{}', {"group_id": 255, "category_id": 16}),
        ):
            c.execute(
                "INSERT INTO esi_cache(cache_key,payload_json,expires_at,updated_at) VALUES(?,?,?,?)",
                (key, json.dumps(payload), FAR_FUTURE, app.iso()),
            )


def upsert_type_name(app, tid, name):
    with app.db() as c:
        if app.USE_POSTGRES:
            c.execute("INSERT INTO type_names(type_id,name) VALUES(?,?) ON CONFLICT(type_id) DO UPDATE SET name=EXCLUDED.name", (tid, name))
        else:
            c.execute("INSERT OR REPLACE INTO type_names(type_id,name) VALUES(?,?)", (tid, name))


def set_character_cache(app, cid, *, ship_name=None, ship_type_id=None):
    with app.db() as c:
        c.execute("UPDATE characters SET cache_ship_name=?,cache_ship_type_id=? WHERE character_id=?", (ship_name, ship_type_id, cid))


def seed_run_v2(app, *, participants, started_at, ended_at, status="complete", ships_json="[]",
                 combined_bounty=0, bounty_split_json=None, esi_synced_at=None, anomaly="Angel Haven"):
    """Like seed_run, with the extra BATCH_2 columns a progression test needs."""
    pjson = participants if isinstance(participants, str) else json.dumps(participants)
    sql = (
        "INSERT INTO runs(user_id,anomaly,started_at,ended_at,participants_json,status,combined_bounty,"
        "system_name,ships_json,bounty_split_json,esi_synced_at) VALUES(1,?,?,?,?,?,?,?,?,?,?)"
    )
    args = (anomaly, started_at, ended_at, pjson, status, combined_bounty, "W-16DY", ships_json, bounty_split_json, esi_synced_at)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


class FakeESIResponse:
    def __init__(self, status_code=200, json_data=None, headers=None):
        self.status_code = status_code
        self._json = json_data if json_data is not None else {}
        self.headers = headers or {"cache-control": "public, max-age=1800"}

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(f"status {self.status_code}", request=None, response=self)


class FakeESI:
    """Stand-in for app.httpx.AsyncClient. Records every call and answers from
    a per-test routing table keyed by a substring of the request URL, per
    BATCH_2 EDIT 8 ("ESI stubbed at the HTTP layer, pattern
    tests/test_accounts.py:214-216")."""

    def __init__(self):
        self.calls = []
        self.routes = []  # list of (substring, handler(method,url,**kw)->FakeESIResponse|Exception)

    def on(self, substring, handler):
        # Later registrations for the same substring override earlier ones
        # (tests re-stub a route mid-test, e.g. to simulate a timeout then a
        # recovery), so a newer entry is checked before older ones.
        self.routes.insert(0, (substring, handler))
        return self

    def __call__(self, *a, **kw):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def _dispatch(self, method, url, **extra):
        self.calls.append((method, url))
        for sub, handler in self.routes:
            if sub in url:
                result = handler(method, url, **extra)
                if isinstance(result, BaseException):
                    raise result
                return result
        raise AssertionError(f"unstubbed ESI call in a RED-phase test: {method} {url}")

    async def get(self, url, headers=None, params=None, **kw):
        return await self._dispatch("GET", url, params=params)

    async def post(self, url, headers=None, params=None, json=None, data=None, auth=None, **kw):
        return await self._dispatch("POST", url, json=json, data=data)


def universe_ids_route(catalog):
    """catalog: {name.casefold(): type_id}. Answers POST /universe/ids/ like
    ESI: a name with no inventory_types hit is simply absent from the list."""
    def handler(method, url, json=None, **kw):
        names = json or []
        hits = [{"id": catalog[n.casefold()], "name": n} for n in names if n.casefold() in catalog]
        body = {"inventory_types": hits} if hits else {}
        return FakeESIResponse(200, body)
    return handler


def ship_category_routes(fake, type_id, group_id, category_id, *, name=None):
    fake.on(f"/universe/types/{type_id}/", lambda m, u, **kw: FakeESIResponse(200, {"group_id": group_id, "name": name or str(type_id)}))
    fake.on(f"/universe/groups/{group_id}/", lambda m, u, **kw: FakeESIResponse(200, {"category_id": category_id}))


def install_fake_esi(app, monkeypatch):
    fake = FakeESI()
    monkeypatch.setattr(app.httpx, "AsyncClient", fake)
    return fake


def get_run_json(c, rid):
    r = c.get(f"/api/run/{rid}")
    assert r.status_code == 200, r.text
    body = r.json()
    # pilots is top-level per ENRICH_OUTPUT (RunEditModal posts its whole
    # state.data to /bonus, so pilots/fit_eft must never ride inside run);
    # merged here so existing run["pilots"] call sites don't need to change.
    return {**body["run"], "pilots": body["pilots"]}


def reload_app_with_env(monkeypatch, tmp_path, extra_env):
    """Sqlite-only reload with extra env, for the one test whose behaviour
    (ESI_SHIP_DETECT read at import time, like every other env var in app.py)
    depends on an env value the shared `isolated` fixture does not parametrize."""
    monkeypatch.setenv("TRACKER_DB_PATH", str(tmp_path / "ship-tracking-env.db"))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("EVE_CALLBACK_URL", "https://testserver/callback")
    monkeypatch.setenv("EVE_CLIENT_ID", "test-client")
    for k, v in extra_env.items():
        monkeypatch.setenv(k, v)
    import app
    app = importlib.reload(app)

    async def sync(cid):
        assert await app.row_char(cid) is not None
    app.real_sync_character = app.sync_character
    monkeypatch.setattr(app, "sync_character", sync)
    return app


def start_active_run(c, participants, anomaly="Angel Haven"):
    r = c.post("/api/run/start", json={"anomaly": anomaly, "variant": "Default", "participants": participants, "notes": ""})
    assert r.status_code == 200, r.text
    return r.json()["run"]["id"]


# ---------------------------------------------------------------------------
# ACCEPTANCE: detect (refresh/esi_get mocked) sets ship_type_id + ship with
# ship_source "esi"; a "manual" entry stays untouched; one pilot's ESI
# failure leaves the others updated.
# ---------------------------------------------------------------------------

def test_detect_sets_esi_ship_source_and_skips_manual_and_tolerates_partial_failure(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, a, 1002, connect=True).status_code == 303
    assert authenticate(app, monkeypatch, a, 1003, connect=True).status_code == 303
    seed_ship_fixtures(app)

    rid = start_active_run(a, [1001, 1002, 1003])

    # 1003 overrides to a manual ship before detect ever runs.
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1003, "ship_name": "Praxis"}]})
    assert r.status_code == 200, r.text

    fake = install_fake_esi(app, monkeypatch)
    fake.on(f"/characters/1001/ship/", lambda m, u, **kw: FakeESIResponse(200, {"ship_type_id": 17715}))
    fake.on(f"/characters/1002/ship/", lambda m, u, **kw: httpx.TimeoutException("esi timeout"))
    fake.on(f"/characters/1003/ship/", lambda m, u, **kw: FakeESIResponse(200, {"ship_type_id": 47466}))
    ship_category_routes(fake, 17715, 26, 6, name="Gila")

    r = a.post(f"/api/run/{rid}/ships/detect", json={})
    assert r.status_code == 200, r.text
    assert r.json()["detected"] is True

    run = get_run_json(a, rid)
    pilots = {p["character_id"]: p for p in run["pilots"]}
    assert pilots[1001]["ship"] == "Gila"
    assert pilots[1001]["ship_source"] == "esi"
    assert pilots[1003]["ship"] == "Praxis"
    assert pilots[1003]["ship_source"] == "manual"


# ---------------------------------------------------------------------------
# ACCEPTANCE: ESI_SHIP_DETECT=0 -> 200 {ok:true, detected:false} with zero
# ESI calls.
# ---------------------------------------------------------------------------

def test_detect_disabled_env_makes_zero_esi_calls(monkeypatch, tmp_path):
    app = reload_app_with_env(monkeypatch, tmp_path, {"ESI_SHIP_DETECT": "0"})
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    fake = install_fake_esi(app, monkeypatch)  # no routes registered -> any call is a hard failure
    rid = start_active_run(a, [1001])

    r = a.post(f"/api/run/{rid}/ships/detect", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["detected"] is False
    assert fake.calls == []


# ---------------------------------------------------------------------------
# ACCEPTANCE: detect on an active run holding a legacy entry for the pilot ->
# exactly one entry for that pilot afterwards, ship_source "esi", character_id
# set.
# ---------------------------------------------------------------------------

def test_detect_upgrades_legacy_entry_to_single_v2_entry(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    seed_ship_fixtures(app)

    rid = seed_run_v2(
        app, participants=[1001],
        started_at="2026-09-05T12:00:00+00:00", ended_at=None, status="active",
        ships_json=json.dumps([{"character": "Pilot 1001", "ship": "Praxis"}]),
    )

    fake = install_fake_esi(app, monkeypatch)
    fake.on("/characters/1001/ship/", lambda m, u, **kw: FakeESIResponse(200, {"ship_type_id": 17715}))
    ship_category_routes(fake, 17715, 26, 6, name="Gila")

    r = a.post(f"/api/run/{rid}/ships/detect", json={})
    assert r.status_code == 200, r.text

    raw = get_run(app, rid)["ships_json"]
    entries = app.normalize_run_ships(raw)
    assert len(entries) == 1
    assert entries[0]["character_id"] == 1001
    assert entries[0]["ship_source"] == "esi"
    assert entries[0]["ship"] == "Gila"


# ---------------------------------------------------------------------------
# NEGATIVE ACCEPTANCE: detect on a completed run -> 404; detect and override
# on another user's run -> 404.
# ---------------------------------------------------------------------------

def test_detect_404_on_completed_run_and_cross_user_run(isolated, monkeypatch):
    app = isolated
    a, b = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, b, 2002).status_code == 303
    seed_ship_fixtures(app)

    # Sanity leg: detect on the caller's OWN active run must succeed, so the
    # 404s below are proven to come from ownership/status, not from the whole
    # route being absent (a missing route would 404 on every case here too).
    own_rid = start_active_run(a, [1001])
    fake = install_fake_esi(app, monkeypatch)
    fake.on("/characters/1001/ship/", lambda m, u, **kw: FakeESIResponse(200, {"ship_type_id": 47466}))
    ship_category_routes(fake, 47466, 27, 6, name="Praxis")
    assert a.post(f"/api/run/{own_rid}/ships/detect", json={}).status_code == 200

    completed_rid = seed_run_v2(app, participants=[1001], started_at="2026-09-05T12:00:00+00:00",
                                  ended_at="2026-09-05T12:10:00+00:00", status="complete")
    assert a.post(f"/api/run/{completed_rid}/ships/detect", json={}).status_code == 404

    other_rid = seed_run_v2(app, participants=[2002], started_at="2026-09-05T12:00:00+00:00",
                              ended_at=None, status="active")
    with app.db() as c:
        c.execute("UPDATE runs SET user_id=2 WHERE id=?", (other_rid,))
    assert a.post(f"/api/run/{other_rid}/ships/detect", json={}).status_code == 404
    assert a.post(f"/api/run/{other_rid}/ships", json={"pilots": [{"character_id": 2002, "fit_label": "stolen"}]}).status_code == 404


# ---------------------------------------------------------------------------
# NEGATIVE ACCEPTANCE: override validation runs before any ESI call and
# leaves the run unchanged on every rejection path.
# ---------------------------------------------------------------------------

def test_override_rejects_invalid_inputs_and_leaves_run_unchanged(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    seed_ship_fixtures(app)
    rid = start_active_run(a, [1001])
    before = get_run(app, rid)["ships_json"]

    fake = install_fake_esi(app, monkeypatch)  # any network call here is a test bug, not RED-phase behaviour

    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 9999, "fit_label": "x"}]})
    assert r.status_code == 400, r.text
    assert get_run(app, rid)["ships_json"] == before

    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "fit_label": "x" * 81}]})
    assert r.status_code == 400, r.text
    assert get_run(app, rid)["ships_json"] == before

    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "fit_eft": "x" * 8001}]})
    assert r.status_code == 400, r.text
    assert get_run(app, rid)["ships_json"] == before

    fake.on("/universe/ids", universe_ids_route({}))
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Totally Unknown Ship"}]})
    assert r.status_code == 400, r.text
    assert get_run(app, rid)["ships_json"] == before


# ---------------------------------------------------------------------------
# ACCEPTANCE: override with a ship name present in type_names -> no
# /universe/ids call; ship change -> "manual"; fit-only change keeps
# ship_source.
# ---------------------------------------------------------------------------

def test_override_resolves_locally_known_name_without_universe_ids_and_fit_only_keeps_source(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    seed_ship_fixtures(app)  # Praxis/Gila fully resolvable from type_names + esi_cache -> zero network
    rid = start_active_run(a, [1001])

    fake = install_fake_esi(app, monkeypatch)  # unstubbed call = hard failure

    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Gila"}]})
    assert r.status_code == 200, r.text
    assert fake.calls == []
    run = get_run_json(a, rid)
    pilot = next(p for p in run["pilots"] if p["character_id"] == 1001)
    assert pilot["ship"] == "Gila"
    assert pilot["ship_source"] == "manual"

    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "fit_label": "pve"}]})
    assert r.status_code == 200, r.text
    assert fake.calls == []
    run = get_run_json(a, rid)
    pilot = next(p for p in run["pilots"] if p["character_id"] == 1001)
    assert pilot["ship"] == "Gila"
    assert pilot["ship_source"] == "manual"
    assert pilot["fit_label"] == "pve"


# ---------------------------------------------------------------------------
# NEGATIVE ACCEPTANCE: name length/control-char validation happens before any
# ESI call; a type_names hit that is not a ship (category != 6) is rejected;
# a repeated unknown name hits the negative cache; an ESI timeout returns 503
# and starts the backoff window.
# ---------------------------------------------------------------------------

def test_override_name_validation_category_negative_cache_and_backoff(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    seed_ship_fixtures(app)
    rid = start_active_run(a, [1001])
    before = get_run(app, rid)["ships_json"]
    fake = install_fake_esi(app, monkeypatch)

    # too long, zero ESI calls
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "A" * 101}]})
    assert r.status_code == 400, r.text
    assert fake.calls == []
    assert get_run(app, rid)["ships_json"] == before

    # control char, zero ESI calls
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Pra\x07xis"}]})
    assert r.status_code == 400, r.text
    assert fake.calls == []
    assert get_run(app, rid)["ships_json"] == before

    # "Gunnery" is a type_names hit but category 16 (skill), not 6 (ship)
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Gunnery"}]})
    assert r.status_code == 400, r.text
    assert get_run(app, rid)["ships_json"] == before

    # unknown name -> 400, negative-cached
    fake.on("/universe/ids", universe_ids_route({}))
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Totally Unknown Ship"}]})
    assert r.status_code == 400, r.text
    first_call_count = len(fake.calls)
    assert first_call_count > 0
    assert get_run(app, rid)["ships_json"] == before

    # same unknown name again -> negative cache hit, zero further ESI calls
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Totally Unknown Ship"}]})
    assert r.status_code == 400, r.text
    assert len(fake.calls) == first_call_count
    assert get_run(app, rid)["ships_json"] == before

    # a distinct name whose /universe/ids call times out -> 503, backoff starts
    fake.on("/universe/ids", lambda m, u, **kw: httpx.TimeoutException("esi timeout"))
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Another Unknown Ship"}]})
    assert r.status_code == 503, r.text
    assert get_run(app, rid)["ships_json"] == before
    calls_after_timeout = len(fake.calls)

    # retry within the 60s backoff window -> 503 again, zero further network
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Yet Another Unknown Ship"}]})
    assert r.status_code == 503, r.text
    assert len(fake.calls) == calls_after_timeout
    assert get_run(app, rid)["ships_json"] == before


# ---------------------------------------------------------------------------
# NEGATIVE ACCEPTANCE: an ESI 4xx that isn't 420/429 (e.g. 403, or a malformed
# response body) means "ESI rejected this input", not "ESI is down" -> 400,
# never the shared backoff; only timeout/connection-error/420/429/5xx may
# arm it (flagged by security-reviewer as broader-than-spec in BATCH_2).
# ---------------------------------------------------------------------------

def test_override_non_outage_esi_errors_never_arm_the_backoff(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    seed_ship_fixtures(app)
    rid = start_active_run(a, [1001])
    fake = install_fake_esi(app, monkeypatch)

    # 403 from /universe/ids -> 400, no backoff.
    fake.on("/universe/ids", lambda m, u, **kw: FakeESIResponse(403, {}))
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "First Unknown Hull"}]})
    assert r.status_code == 400, r.text

    # A malformed body (hit missing its "id") from /universe/ids -> 502, no backoff.
    fake.on("/universe/ids", lambda m, u, **kw: FakeESIResponse(200, {"inventory_types": [{"name": "Second Unknown Hull"}]}))
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Second Unknown Hull"}]})
    assert r.status_code == 502, r.text

    # Backoff never armed by either of the above: a distinct name that *would*
    # succeed still reaches ESI and resolves, rather than getting 503.
    fake.on("/universe/ids", universe_ids_route({"third hull": 90777}))
    ship_category_routes(fake, 90777, 2777, 6, name="Third Hull")
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Third Hull"}]})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# NEGATIVE ACCEPTANCE: hidden/spoofing Unicode (bidi override, zero-width
# space) is rejected in ship_name and stripped from fit_label, the same as
# an ASCII control character, since fit_label becomes visible to other corp
# members from BATCH_4 on (security-reviewer finding, BATCH_2).
# ---------------------------------------------------------------------------

def test_override_rejects_hidden_unicode_in_ship_name_and_strips_it_from_fit_label(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    seed_ship_fixtures(app)
    rid = start_active_run(a, [1001])
    fake = install_fake_esi(app, monkeypatch)

    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Pra‮xis"}]})
    assert r.status_code == 400, r.text
    assert fake.calls == []

    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "fit_label": "pve​-fit"}]})
    assert r.status_code == 200, r.text
    run = get_run_json(a, rid)
    pilot = next(p for p in run["pilots"] if p["character_id"] == 1001)
    assert pilot["fit_label"] == "pve-fit"


# ---------------------------------------------------------------------------
# ACCEPTANCE: per-user network-lookup budget (10/60s); a successful lookup is
# upserted into type_names and a repeat of that name consumes no budget and
# makes zero further /universe/ids calls; a second user's lookup in the same
# window still reaches ESI.
# ---------------------------------------------------------------------------

def test_override_ship_lookup_budget_is_per_user_and_cache_is_free_on_repeat(isolated, monkeypatch):
    app = isolated
    a, b = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, b, 2002).status_code == 303
    seed_ship_fixtures(app)
    rid_a = start_active_run(a, [1001])
    rid_b = seed_run_v2(app, participants=[2002], started_at="2026-09-05T12:00:00+00:00", ended_at=None, status="active")
    with app.db() as c:
        c.execute("UPDATE runs SET user_id=2 WHERE id=?", (rid_b,))

    catalog = {}
    fake = install_fake_esi(app, monkeypatch)
    fake.on("/universe/ids", lambda m, u, **kw: universe_ids_route(catalog)(m, u, **kw))
    for i in range(1, 12):
        tid = 90000 + i
        name = f"TestShip{i}"
        catalog[name.casefold()] = tid
        ship_category_routes(fake, tid, 2000 + i, 6, name=name)

    # 10 distinct new names for user 1001 -> all succeed and consume the budget.
    for i in range(1, 11):
        r = a.post(f"/api/run/{rid_a}/ships", json={"pilots": [{"character_id": 1001, "ship_name": f"TestShip{i}"}]})
        assert r.status_code == 200, (i, r.text)

    # Repeating the first name again costs nothing: resolved locally now, zero
    # /universe/ids calls for it.
    calls_before_repeat = len([c for c in fake.calls if "/universe/ids" in c[1]])
    r = a.post(f"/api/run/{rid_a}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "TestShip1"}]})
    assert r.status_code == 200, r.text
    calls_after_repeat = len([c for c in fake.calls if "/universe/ids" in c[1]])
    assert calls_after_repeat == calls_before_repeat

    with app.db() as c:
        row = c.execute("SELECT name FROM type_names WHERE type_id=?", (90001,)).fetchone()
    assert row["name"] == "TestShip1"

    # The 11th *distinct* network lookup within 60s for user 1001 -> 429.
    r = a.post(f"/api/run/{rid_a}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "TestShip11"}]})
    assert r.status_code == 429, r.text
    assert get_run(app, rid_a)["ships_json"] != json.dumps([{"ship": "TestShip11"}])  # nothing written

    # A second user's lookup in the same window still reaches ESI.
    r = b.post(f"/api/run/{rid_b}/ships", json={"pilots": [{"character_id": 2002, "ship_name": "TestShip11"}]})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# ACCEPTANCE: a /universe/ids 404 response is "not found" (400 + negative
# cache) but must NOT start ESI_PUBLIC_BACKOFF -- the next distinct name still
# reaches ESI.
# ---------------------------------------------------------------------------

def test_override_universe_ids_404_does_not_start_backoff(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    seed_ship_fixtures(app)
    rid = start_active_run(a, [1001])
    fake = install_fake_esi(app, monkeypatch)
    fake.on("/universe/ids", lambda m, u, **kw: FakeESIResponse(404, {}))

    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Nonexistent Hull"}]})
    assert r.status_code == 400, r.text

    catalog = {"second hull": 90555}
    ship_category_routes(fake, 90555, 2555, 6, name="Second Hull")
    fake.on("/universe/ids", universe_ids_route(catalog))
    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "Second Hull"}]})
    assert r.status_code == 200, r.text  # a 4xx never starts the backoff


# ---------------------------------------------------------------------------
# ACCEPTANCE: whitespace-only ship_name clears the ship with zero ESI calls.
# ---------------------------------------------------------------------------

def test_override_whitespace_only_name_clears_ship_with_zero_esi_calls(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    seed_ship_fixtures(app)
    set_character_cache(app, 1001, ship_name="Praxis", ship_type_id=47466)
    rid = start_active_run(a, [1001])
    fake = install_fake_esi(app, monkeypatch)

    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "ship_name": "   "}]})
    assert r.status_code == 200, r.text
    assert fake.calls == []
    run = get_run_json(a, rid)
    pilot = next(p for p in run["pilots"] if p["character_id"] == 1001)
    assert pilot["ship"] is None
    assert pilot["ship_type_id"] is None


# ---------------------------------------------------------------------------
# ACCEPTANCE: remembered fit -> override fit on ship X for pilot A, a new run
# with cached ship X prefills fit_label/fit_eft; a new run with cached ship Y
# gets no prefill.
# ---------------------------------------------------------------------------

def test_override_remembered_fit_prefills_only_for_the_matching_cached_ship(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    seed_ship_fixtures(app)
    set_character_cache(app, 1001, ship_name="Praxis", ship_type_id=47466)

    rid1 = start_active_run(a, [1001])
    r = a.post(f"/api/run/{rid1}/ships", json={"pilots": [{"character_id": 1001, "fit_label": "pve-praxis", "fit_eft": "[Praxis, pve]"}]})
    assert r.status_code == 200, r.text
    assert a.post(f"/api/run/{rid1}/complete").status_code == 200

    # Same cached ship (Praxis) -> prefilled.
    rid2 = start_active_run(a, [1001])
    run2 = get_run_json(a, rid2)
    pilot2 = next(p for p in run2["pilots"] if p["character_id"] == 1001)
    assert pilot2["fit_label"] == "pve-praxis"
    assert a.post(f"/api/run/{rid2}/complete").status_code == 200

    # Different cached ship (Gila) -> no prefill.
    set_character_cache(app, 1001, ship_name="Gila", ship_type_id=17715)
    rid3 = start_active_run(a, [1001])
    run3 = get_run_json(a, rid3)
    pilot3 = next(p for p in run3["pilots"] if p["character_id"] == 1001)
    assert pilot3["fit_label"] is None


# ---------------------------------------------------------------------------
# ACCEPTANCE: legacy run -> GET /api/run/{rid} pilots pins the exact shape;
# overriding fit_label on it upgrades the legacy entry to exactly one v2
# entry with character_id set, never duplicated.
# ---------------------------------------------------------------------------

def test_api_get_run_pilots_key_on_legacy_run_and_override_upgrades_it(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    rid = seed_run_v2(
        app, participants=[1001],
        started_at="2026-09-05T12:00:00+00:00", ended_at=None, status="active",
        ships_json=json.dumps([{"character": "Pilot 1001", "ship": "Praxis"}]),
    )

    run = get_run_json(a, rid)
    assert run["pilots"] == [{
        "character_id": 1001, "name": "Pilot 1001",
        "ship_type_id": None, "ship": "Praxis", "ship_source": "legacy",
        "fit_label": None, "fit_eft": None,
    }]

    r = a.post(f"/api/run/{rid}/ships", json={"pilots": [{"character_id": 1001, "fit_label": "pve"}]})
    assert r.status_code == 200, r.text
    raw = get_run(app, rid)["ships_json"]
    entries = app.normalize_run_ships(raw)
    assert len(entries) == 1
    assert entries[0]["character_id"] == 1001
    assert entries[0]["ship"] == "Praxis"
    assert entries[0]["fit_label"] == "pve"


# ---------------------------------------------------------------------------
# ACCEPTANCE: progression ship aggregation -- pilot A's two Gila runs average
# 90M isk/h over 2 runs; the Ishtar run flown by A and B averages 45M isk/h
# (per-pilot split values only) over 1 run / 2 pilots; a run with
# esi_synced_at NULL is excluded entirely; a run with no ship is absent from
# the ship tables and counted in ship_coverage.
# ---------------------------------------------------------------------------

def test_progression_ship_performance_site_performance_and_coverage(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, a, 1002, connect=True).status_code == 303

    now = app.utcnow()

    def window(seconds_ago_start, duration):
        ended = now - timedelta(seconds=seconds_ago_start)
        started = ended - timedelta(seconds=duration)
        return app.iso(started), app.iso(ended)

    gila_ship = json.dumps([{"character_id": 1001, "character": "Pilot 1001", "ship_type_id": 17715, "ship": "Gila", "ship_source": "manual", "fit_label": None, "fit_eft": None}])
    s1, e1 = window(3600, 600)
    seed_run_v2(app, participants=[1001], started_at=s1, ended_at=e1, status="complete",
                ships_json=gila_ship, combined_bounty=10_000_000, bounty_split_json=json.dumps({"1001": 10_000_000}),
                esi_synced_at=app.iso(now))
    s2, e2 = window(2400, 600)
    seed_run_v2(app, participants=[1001], started_at=s2, ended_at=e2, status="complete",
                ships_json=gila_ship, combined_bounty=20_000_000, bounty_split_json=json.dumps({"1001": 20_000_000}),
                esi_synced_at=app.iso(now))

    ishtar_ships = json.dumps([
        {"character_id": 1001, "character": "Pilot 1001", "ship_type_id": 12005, "ship": "Ishtar", "ship_source": "manual", "fit_label": None, "fit_eft": None},
        {"character_id": 1002, "character": "Pilot 1002", "ship_type_id": 12005, "ship": "Ishtar", "ship_source": "manual", "fit_label": None, "fit_eft": None},
    ])
    s3, e3 = window(1200, 600)
    seed_run_v2(app, participants=[1001, 1002], started_at=s3, ended_at=e3, status="complete",
                ships_json=ishtar_ships, combined_bounty=15_000_000, bounty_split_json=json.dumps({"1001": 6_000_000, "1002": 9_000_000}),
                esi_synced_at=app.iso(now))

    # Pending run: esi_synced_at NULL -> excluded entirely.
    s4, e4 = window(600, 600)
    seed_run_v2(app, participants=[1001], started_at=s4, ended_at=e4, status="complete",
                ships_json=gila_ship, combined_bounty=99_000_000, bounty_split_json=json.dumps({"1001": 99_000_000}),
                esi_synced_at=None)

    # No-ship run: counted in coverage, absent from the ship tables.
    s5, e5 = window(300, 600)
    seed_run_v2(app, participants=[1001], started_at=s5, ended_at=e5, status="complete",
                ships_json="[]", combined_bounty=5_000_000, bounty_split_json=json.dumps({"1001": 5_000_000}),
                esi_synced_at=app.iso(now))

    context = app.account_context.set(1)
    try:
        ship_perf = app.ship_performance(30)
        site_perf = app.ship_site_performance(30)
        coverage = app.ship_coverage(30)
    finally:
        app.account_context.reset(context)

    gila = next(g for g in ship_perf if g.get("ship") == "Gila")
    assert gila["runs"] == 2
    assert gila["avg_isk_hr"] == pytest.approx(90_000_000, rel=1e-6)
    assert "99000000" not in json.dumps(ship_perf)  # the pending run never contributes

    ishtar = next(g for g in ship_perf if g.get("ship") == "Ishtar")
    assert ishtar["runs"] == 1
    assert ishtar["pilots"] == 2
    assert ishtar["avg_isk_hr"] == pytest.approx(45_000_000, rel=1e-6)

    ishtar_site = next(g for g in site_perf if g.get("ship") == "Ishtar")
    assert ishtar_site["runs"] == 1

    assert coverage["with_ship"] >= 3  # the 2 Gila entries + the Ishtar pair's pilot-A entry, at minimum
    assert coverage["entries"] > coverage["with_ship"]  # the no-ship run adds an entry without adding to with_ship


# ---------------------------------------------------------------------------
# EDITS item 3 (KNOWN_SHIPS_API): distinct own ships from runs + characters
# cache, sorted by name. Not pinned by an explicit ACCEPTANCE bullet; this
# test encodes a reasonable reading of DESIGN.KNOWN_SHIPS_API and should be
# double-checked against the implementer's actual choice.
# ---------------------------------------------------------------------------

def test_known_ships_api_returns_distinct_own_ships_sorted_by_name(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    seed_ship_fixtures(app)
    set_character_cache(app, 1001, ship_name="Gila", ship_type_id=17715)
    seed_run_v2(app, participants=[1001], started_at="2026-09-05T12:00:00+00:00",
                ended_at="2026-09-05T12:10:00+00:00", status="complete",
                ships_json=json.dumps([{"character_id": 1001, "character": "Pilot 1001", "ship_type_id": 47466, "ship": "Praxis", "ship_source": "manual", "fit_label": None, "fit_eft": None}]))

    r = a.get("/api/ships/known")
    assert r.status_code == 200, r.text
    ships = r.json()["ships"]
    names = [s["ship"] for s in ships]
    assert "Praxis" in names and "Gila" in names
    assert names == sorted(names)


# ---------------------------------------------------------------------------
# TDD RED coverage for BATCH_1 of plan-spec-stats-corp-wave-enhancements.yaml:
# DESIGN.OWN_FIT_SITE (fit_site_performance) and DESIGN.STATISTICS_ROUTE
# (new GET /statistics page). Neither app.fit_site_performance nor the
# /statistics route exists yet -- every test below is expected to fail
# (AttributeError for the missing function, or 404/missing-boot-key for the
# missing route).
# ---------------------------------------------------------------------------

def boot_json(r):
    assert r.status_code == 200, r.text
    m = re.search(r"window\.__BOOTSTRAP__=(.*?);</script>", r.text, re.S)
    assert m, "no __BOOTSTRAP__ found in response body"
    return json.loads(m[1])


def seed_run_v2_for_user(app, uid, *, participants, started_at, ended_at, status="complete",
                          ships_json="[]", combined_bounty=0, bounty_split_json=None,
                          esi_synced_at=None, anomaly="Angel Haven"):
    """Like seed_run_v2, but for an arbitrary user_id -- needed to prove a
    cross-user run never appears in fit_site_performance (acceptance_check 1)."""
    pjson = participants if isinstance(participants, str) else json.dumps(participants)
    with app.db() as c:
        if app.USE_POSTGRES:
            c.execute("INSERT INTO users(id,created_at) VALUES(?,?) ON CONFLICT(id) DO NOTHING", (uid, int(time.time())))
        else:
            c.execute("INSERT OR IGNORE INTO users(id,created_at) VALUES(?,?)", (uid, int(time.time())))
    sql = (
        "INSERT INTO runs(user_id,anomaly,started_at,ended_at,participants_json,status,combined_bounty,"
        "system_name,ships_json,bounty_split_json,esi_synced_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)"
    )
    args = (uid, anomaly, started_at, ended_at, pjson, status, combined_bounty, "W-16DY", ships_json, bounty_split_json, esi_synced_at)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def gila_fit_a_ships_json():
    return json.dumps([{"character_id": 1001, "character": "Pilot 1001", "ship_type_id": 17715,
                         "ship": "Gila", "ship_source": "manual", "fit_label": "FIT-A", "fit_eft": None}])


def praxis_no_fit_ships_json():
    return json.dumps([{"character_id": 1001, "character": "Pilot 1001", "ship_type_id": 47466,
                         "ship": "Praxis", "ship_source": "manual", "fit_label": None, "fit_eft": None}])


def test_fit_site_performance_groups_own_ship_fit_site_and_excludes_others(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    now = app.utcnow()

    def window(seconds_ago_start, duration):
        ended = now - timedelta(seconds=seconds_ago_start)
        started = ended - timedelta(seconds=duration)
        return app.iso(started), app.iso(ended)

    # Own Gila "FIT-A": 2x Angel Haven (60M/hr, 120M/hr -> mean 90M/hr) + 1x Angel Hub (90M/hr).
    s1, e1 = window(4800, 600)
    seed_run_v2(app, participants=[1001], started_at=s1, ended_at=e1, status="complete",
                ships_json=gila_fit_a_ships_json(), combined_bounty=10_000_000,
                bounty_split_json=json.dumps({"1001": 10_000_000}), esi_synced_at=app.iso(now),
                anomaly="Angel Haven")
    s2, e2 = window(3600, 600)
    seed_run_v2(app, participants=[1001], started_at=s2, ended_at=e2, status="complete",
                ships_json=gila_fit_a_ships_json(), combined_bounty=20_000_000,
                bounty_split_json=json.dumps({"1001": 20_000_000}), esi_synced_at=app.iso(now),
                anomaly="Angel Haven")
    s3, e3 = window(2400, 600)
    seed_run_v2(app, participants=[1001], started_at=s3, ended_at=e3, status="complete",
                ships_json=gila_fit_a_ships_json(), combined_bounty=15_000_000,
                bounty_split_json=json.dumps({"1001": 15_000_000}), esi_synced_at=app.iso(now),
                anomaly="Angel Hub")

    # Own Praxis, no fit label: 1x Angel Haven.
    s4, e4 = window(1800, 600)
    seed_run_v2(app, participants=[1001], started_at=s4, ended_at=e4, status="complete",
                ships_json=praxis_no_fit_ships_json(), combined_bounty=12_000_000,
                bounty_split_json=json.dumps({"1001": 12_000_000}), esi_synced_at=app.iso(now),
                anomaly="Angel Haven")

    # ESI-pending run -> excluded entirely, even though it is huge.
    s5, e5 = window(1200, 600)
    seed_run_v2(app, participants=[1001], started_at=s5, ended_at=e5, status="complete",
                ships_json=gila_fit_a_ships_json(), combined_bounty=999_000_000,
                bounty_split_json=json.dumps({"1001": 999_000_000}), esi_synced_at=None,
                anomaly="Angel Haven")

    # Another user's run -> must never appear, even with a distinctive bounty.
    seed_run_v2_for_user(app, 2, participants=[1001], started_at=window(600, 600)[0],
                          ended_at=window(600, 600)[1], status="complete",
                          ships_json=gila_fit_a_ships_json(), combined_bounty=777_000_000,
                          bounty_split_json=json.dumps({"1001": 777_000_000}), esi_synced_at=app.iso(now),
                          anomaly="Angel Haven")

    context = app.account_context.set(1)
    try:
        rows = app.fit_site_performance(30)
    finally:
        app.account_context.reset(context)

    assert len(rows) == 3

    haven_fit_a = next(r for r in rows if r["ship"] == "Gila" and r["fit_label"] == "FIT-A" and r["anomaly"] == "Angel Haven")
    assert haven_fit_a["runs"] == 2
    assert haven_fit_a["avg_isk_hr"] == pytest.approx(90_000_000, rel=1e-6)

    hub_fit_a = next(r for r in rows if r["ship"] == "Gila" and r["fit_label"] == "FIT-A" and r["anomaly"] == "Angel Hub")
    assert hub_fit_a["runs"] == 1
    assert hub_fit_a["avg_isk_hr"] == pytest.approx(90_000_000, rel=1e-6)

    praxis_row = next(r for r in rows if r["ship"] == "Praxis" and r["anomaly"] == "Angel Haven")
    assert praxis_row["runs"] == 1
    assert praxis_row["fit_label"] is None

    dumped = json.dumps(rows)
    assert "999000000" not in dumped  # the ESI-pending run never contributes
    assert "777000000" not in dumped  # another user's run never appears


# ---------------------------------------------------------------------------
# DESIGN.STATISTICS_ROUTE: GET /statistics boot shape, days clamp and the
# corp_feature_enabled flag. The route does not exist yet -> 404 today.
# ---------------------------------------------------------------------------

def test_statistics_page_boot_contract_and_days_clamp(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    now = app.utcnow()
    ended = app.iso(now - timedelta(minutes=10))
    started = app.iso(now - timedelta(minutes=20))
    seed_run_v2(app, participants=[1001], started_at=started, ended_at=ended, status="complete",
                ships_json=gila_fit_a_ships_json(), combined_bounty=10_000_000,
                bounty_split_json=json.dumps({"1001": 10_000_000}), esi_synced_at=app.iso(now),
                anomaly="Angel Haven")

    context = app.account_context.set(1)
    try:
        expected_rows = app.fit_site_performance(30)
    finally:
        app.account_context.reset(context)

    boot = boot_json(a.get("/statistics?days=30"))
    assert boot["page"] == "statistics"
    assert boot["days"] == 30
    assert boot["fit_site_performance"] == expected_rows
    assert boot["own_character_ids"] == [1001]
    assert boot["corp_feature_enabled"] is True

    # days=99 is not a valid choice (only 7/30) -> normalized to 30.
    boot99 = boot_json(a.get("/statistics?days=99"))
    assert boot99["days"] == 30


def test_statistics_page_corp_feature_disabled_via_env(isolated, monkeypatch, tmp_path):
    app = reload_app_with_env(monkeypatch, tmp_path, {"CORP_SHARING_ENABLED": "0"})
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    boot = boot_json(a.get("/statistics"))
    assert boot["corp_feature_enabled"] is False


# ---------------------------------------------------------------------------
# DESIGN.STATISTICS_ROUTE.private: no session -> the auth middleware returns
# the login page before the route runs; no __BOOTSTRAP__, no leaked data.
# ---------------------------------------------------------------------------

def test_statistics_page_without_session_returns_login_page(isolated, monkeypatch):
    app = isolated
    a, anon = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    # Prove the route actually exists and boots first -- otherwise the
    # "no __BOOTSTRAP__" assertion below would also be true of a codebase
    # where /statistics was never implemented, and this test would pass
    # with zero BATCH_1 route code written (the auth middleware shortcuts
    # unauthenticated requests to the login page before routing even runs).
    assert "__BOOTSTRAP__" in a.get("/statistics").text

    r = anon.get("/statistics")
    assert r.status_code == 200, r.text
    assert "__BOOTSTRAP__" not in r.text
    assert "Log in with EVE Online" in r.text


# ---------------------------------------------------------------------------
# DESIGN.OWN_FIT_SITE.boot: the moved per-site/per-ship stats live ONLY in the
# /statistics boot; /pilots' boot keeps its own keys and gains none of them.
# ---------------------------------------------------------------------------

def test_pilots_boot_unchanged_no_statistics_keys(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    seed_run_v2(app, participants=[1001], started_at="2026-09-05T12:00:00+00:00",
                ended_at="2026-09-05T12:10:00+00:00", status="complete",
                ships_json=gila_fit_a_ships_json(), combined_bounty=10_000_000,
                bounty_split_json=json.dumps({"1001": 10_000_000}), esi_synced_at="2026-09-05T12:10:00+00:00")

    boot = boot_json(a.get("/pilots"))
    for key in ("fit_site_performance", "luck_stats", "site_performance", "ship_performance", "ship_site_performance"):
        assert key not in boot
    for key in ("page", "characters", "version"):
        assert key in boot

    stats_boot = boot_json(a.get("/statistics"))
    for key in ("fit_site_performance", "luck_stats", "site_performance", "ship_performance",
                "ship_site_performance", "ship_coverage", "version"):
        assert key in stats_boot


# ===========================================================================
# BATCH_3: SITE_LINES on the Dashboard chart
# session_performance() rows have no "site_breakdown" key yet -- every test
# below is expected to fail (KeyError on row["site_breakdown"]) against the
# current app.py.
# ===========================================================================

def seed_session(app, *, started_at, ended_at, loot_value=0, salvage_value=0):
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(
                "INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value) "
                "VALUES(1,?,?,'complete',?,?) RETURNING id",
                (started_at, ended_at, loot_value, salvage_value),
            ).fetchone()["id"]
        return c.execute(
            "INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value) "
            "VALUES(1,?,?,'complete',?,?)",
            (started_at, ended_at, loot_value, salvage_value),
        ).lastrowid


def seed_session_run(app, session_id, *, anomaly, started_at, ended_at, participants, combined_bounty):
    pjson = json.dumps(participants)
    sql = (
        "INSERT INTO runs(user_id,anomaly,started_at,ended_at,participants_json,status,combined_bounty,"
        "system_name,ships_json,session_id) VALUES(1,?,?,?,?,'complete',?,?,?,?)"
    )
    args = (anomaly, started_at, ended_at, pjson, combined_bounty, "W-16DY", "[]", session_id)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def seed_session_ess(app, session_id, *, entry_id, character_id, date, amount):
    with app.db() as c:
        c.execute(
            "INSERT INTO ess_events(user_id,entry_id,character_id,date,amount,session_id) VALUES(1,?,?,?,?,?)",
            (entry_id, character_id, date, amount, session_id),
        )


def session_performance_row(app, sid):
    context = app.account_context.set(1)
    try:
        perf = app.session_performance()
    finally:
        app.account_context.reset(context)
    return next(r for r in perf["rows"] if r["id"] == sid)


def test_session_performance_site_breakdown_splits_bounty_ess_and_rate_per_anomaly(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    now = app.utcnow()
    t0 = app.iso(now - timedelta(minutes=30))
    t10 = app.iso(now - timedelta(minutes=20))
    t20 = app.iso(now - timedelta(minutes=10))
    t30 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t30)
    # Angel Haven: 2 runs, 20M bounty total, 1200s total.
    seed_session_run(app, sid, anomaly="Angel Haven", started_at=t0,
                      ended_at=t10, participants=[1001], combined_bounty=12_000_000)
    seed_session_run(app, sid, anomaly="Angel Haven", started_at=t10,
                      ended_at=t20, participants=[1001], combined_bounty=8_000_000)
    # Angel Hub: 1 run, 10M bounty, 600s.
    seed_session_run(app, sid, anomaly="Angel Hub", started_at=t20,
                      ended_at=t30, participants=[1001], combined_bounty=10_000_000)
    # Session-level ESS total: 3M, matched to the session (not a per-run split).
    seed_session_ess(app, sid, entry_id=5001, character_id=1001, date=t30, amount=3_000_000)

    row = session_performance_row(app, sid)
    by_site = {s["anomaly"]: s for s in row["site_breakdown"]}
    assert set(by_site) == {"Angel Haven", "Angel Hub"}

    haven = by_site["Angel Haven"]
    assert haven["runs"] == 2
    assert haven["seconds"] == 1200
    assert haven["bounty"] == pytest.approx(20_000_000, rel=1e-6)
    assert haven["ess"] == pytest.approx(2_000_000, rel=1e-6)  # site's 20/30 share of the 3M session ESS
    assert haven["ratting_isk"] == pytest.approx(22_000_000, rel=1e-6)
    assert haven["ratting_isk_hr"] == pytest.approx(22_000_000 / 1200 * 3600, rel=1e-6)

    hub = by_site["Angel Hub"]
    assert hub["runs"] == 1
    assert hub["seconds"] == 600
    assert hub["bounty"] == pytest.approx(10_000_000, rel=1e-6)
    assert hub["ess"] == pytest.approx(1_000_000, rel=1e-6)  # site's 10/30 share of the 3M session ESS
    assert hub["ratting_isk"] == pytest.approx(11_000_000, rel=1e-6)
    assert hub["ratting_isk_hr"] == pytest.approx(11_000_000 / 600 * 3600, rel=1e-6)

    # Sum of site ratting_isk reconstructs the session's own ratting_isk.
    assert sum(s["ratting_isk"] for s in row["site_breakdown"]) == pytest.approx(row["ratting_isk"], abs=1)

    # Sort order: most runs first, ties broken alphabetically by anomaly name.
    assert [s["anomaly"] for s in row["site_breakdown"]] == ["Angel Haven", "Angel Hub"]


def test_session_performance_site_breakdown_zero_bounty_session_has_zero_ess_no_division_error(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    now = app.utcnow()
    t0 = app.iso(now - timedelta(minutes=10))
    t10 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t10)
    seed_session_run(app, sid, anomaly="Angel Haven", started_at=t0,
                      ended_at=t10, participants=[1001], combined_bounty=0)
    seed_session_run(app, sid, anomaly="Angel Hub", started_at=t0,
                      ended_at=t10, participants=[1001], combined_bounty=0)

    row = session_performance_row(app, sid)
    assert row["site_breakdown"], "site_breakdown must still be populated when session bounty is 0"
    for site in row["site_breakdown"]:
        assert site["ess"] == 0
        assert site["bounty"] == 0


def test_session_performance_site_breakdown_is_purely_additive_to_existing_row_keys(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    now = app.utcnow()
    t0 = app.iso(now - timedelta(minutes=30))
    t10 = app.iso(now - timedelta(minutes=20))
    t20 = app.iso(now - timedelta(minutes=10))
    t30 = app.iso(now)
    sid = seed_session(app, started_at=t0, ended_at=t30,
                        loot_value=2_000_000, salvage_value=1_000_000)
    seed_session_run(app, sid, anomaly="Angel Haven", started_at=t0,
                      ended_at=t10, participants=[1001], combined_bounty=12_000_000)
    seed_session_run(app, sid, anomaly="Angel Haven", started_at=t10,
                      ended_at=t20, participants=[1001], combined_bounty=8_000_000)
    seed_session_run(app, sid, anomaly="Angel Hub", started_at=t20,
                      ended_at=t30, participants=[1001], combined_bounty=10_000_000)
    seed_session_ess(app, sid, entry_id=5002, character_id=1001, date=t30, amount=3_000_000)

    row = session_performance_row(app, sid)
    assert row["bounty"] == pytest.approx(30_000_000, rel=1e-6)
    assert row["ess"] == pytest.approx(3_000_000, rel=1e-6)
    assert row["loot"] == pytest.approx(2_000_000, rel=1e-6)
    assert row["salvage"] == pytest.approx(1_000_000, rel=1e-6)
    assert row["sites"] == 3
    assert row["ratting_isk"] == pytest.approx(33_000_000, rel=1e-6)
    assert row["ratting_isk_hr"] == pytest.approx(33_000_000 / 1800 * 3600, rel=1e-6)
    assert "site_breakdown" in row


# ---------------------------------------------------------------------------
# BATCH_4 (plan-spec-stats-corp-wave-enhancements.yaml) DESIGN.SITE_TIMES:
# site_time_summary pure function + GET /api/site-times. Neither exists yet
# (AttributeError on app.site_time_summary, 404 on the route).
# All timestamps are relative to app.utcnow() because of the rolling 90-day cutoff.
# ---------------------------------------------------------------------------

ROCK_HAVEN = "Rock Haven · Pirate Gate"
GAS_HAVEN = "Gas Haven · Chemical Factory"


def seed_timed_run(app, uid=1, *, duration, hours_ago=2, anomaly="Angel Haven", variant=None,
                   status="complete", participants=(1001,), ships_json="[]", esi_synced_at=None,
                   ended=True):
    """One run of exactly `duration` seconds that ended `hours_ago` ago. esi_synced_at defaults
    to NULL on purpose: an ESI-pending run must still count (A12)."""
    now = app.utcnow()
    end_dt = now - timedelta(hours=hours_ago)
    started = app.iso(end_dt - timedelta(seconds=duration))
    ended_at = app.iso(end_dt) if ended else None
    with app.db() as c:
        if app.USE_POSTGRES:
            c.execute("INSERT INTO users(id,created_at) VALUES(?,?) ON CONFLICT(id) DO NOTHING", (uid, int(time.time())))
        else:
            c.execute("INSERT OR IGNORE INTO users(id,created_at) VALUES(?,?)", (uid, int(time.time())))
    sql = ("INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,status,combined_bounty,"
           "system_name,ships_json,esi_synced_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)")
    args = (uid, anomaly, variant, started, ended_at, json.dumps(list(participants)), status, 0, "W-16DY", ships_json, esi_synced_at)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def run_site_time_summary(app, anomaly, variant, names=None):
    now = app.utcnow()
    with app.db() as c:
        runs = c.execute("SELECT * FROM runs WHERE user_id=1").fetchall()
    return app.site_time_summary(runs, names or {1001: "Pilot 1001", 1002: "Pilot 1002"},
                                 anomaly=anomaly, variant=variant,
                                 cutoff=now - timedelta(days=90), now=now)


def test_site_time_summary_variant_scope_then_falls_back_to_whole_site(isolated, monkeypatch):
    app = isolated
    for d in (600, 900, 1200):
        seed_timed_run(app, duration=d, variant=ROCK_HAVEN)
    seed_timed_run(app, duration=300, variant=GAS_HAVEN)

    exact = run_site_time_summary(app, "Angel Haven", ROCK_HAVEN)
    assert exact["scope"] == "variant"
    assert exact["overall"]["runs"] == 3
    assert exact["overall"]["median_seconds"] == 900
    assert exact["overall"]["best_seconds"] == 600
    assert exact["overall"]["mean_seconds"] == pytest.approx(900)

    fallback = run_site_time_summary(app, "Angel Haven", "nope")
    assert fallback["scope"] == "site"
    assert fallback["overall"]["runs"] == 4
    assert fallback["overall"]["median_seconds"] == 750
    assert fallback["overall"]["best_seconds"] == 300


def test_site_time_summary_counts_esi_pending_and_excludes_other_runs(isolated, monkeypatch):
    app = isolated
    seed_timed_run(app, duration=600, esi_synced_at=None)                       # ESI-pending: counts
    seed_timed_run(app, duration=1000, esi_synced_at=app.iso(app.utcnow()))     # synced: counts
    seed_timed_run(app, duration=5000, status="cancelled")                      # not complete
    seed_timed_run(app, duration=5000, status="active", ended=False)            # still running
    seed_timed_run(app, duration=7000, hours_ago=91 * 24)                       # older than 90 days
    seed_timed_run(app, duration=2000, anomaly="Angel Hub")                     # other anomaly

    s = run_site_time_summary(app, "Angel Haven", "")
    assert s["overall"]["runs"] == 2
    assert s["overall"]["median_seconds"] == 800
    assert s["overall"]["best_seconds"] == 600


def test_site_time_summary_fit_groups_dedupe_two_pilot_run(isolated, monkeypatch):
    app = isolated
    gila_a = lambda cid: {"character_id": cid, "character": f"Pilot {cid}", "ship_type_id": 17715,
                          "ship": "Gila", "ship_source": "manual", "fit_label": "FIT-A", "fit_eft": None}
    praxis = {"character_id": 1001, "character": "Pilot 1001", "ship_type_id": 47466,
              "ship": "Praxis", "ship_source": "manual", "fit_label": None, "fit_eft": None}
    seed_timed_run(app, duration=600, ships_json=json.dumps([gila_a(1001)]))
    seed_timed_run(app, duration=900, ships_json=json.dumps([gila_a(1001)]))
    seed_timed_run(app, duration=300, ships_json=json.dumps([praxis]))
    # two pilots, both Gila FIT-A: ONE run in the group and ONE in overall
    seed_timed_run(app, duration=1200, participants=(1001, 1002), ships_json=json.dumps([gila_a(1001), gila_a(1002)]))
    seed_timed_run(app, duration=1500)  # no ship info: overall only, no fit group

    s = run_site_time_summary(app, "Angel Haven", "")
    assert s["overall"]["runs"] == 5
    assert len(s["fits"]) == 2
    gila, prax = s["fits"]  # sorted -runs
    assert (gila["ship_key"], gila["fit_label"], gila["runs"]) == ("t:17715", "FIT-A", 3)
    assert gila["median_seconds"] == 900 and gila["best_seconds"] == 600
    assert gila["mean_seconds"] == pytest.approx(900)
    assert (prax["ship_key"], prax["fit_label"], prax["runs"]) == ("t:47466", None, 1)
    assert prax["median_seconds"] == 300 and prax["best_seconds"] == 300


def test_site_time_summary_no_runs_returns_null_overall_and_empty_fits(isolated, monkeypatch):
    app = isolated
    s = run_site_time_summary(app, "Angel Haven", ROCK_HAVEN)
    assert s["overall"] is None
    assert s["fits"] == []
    assert s["scope"] == "site"


def test_site_times_endpoint_validation_and_auth(isolated, monkeypatch):
    app = isolated
    a, anon = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    ok = a.get("/api/site-times", params={"anomaly": "Angel Haven", "variant": ""})
    assert ok.status_code == 200, ok.text  # route exists (else the 401/400 checks below prove nothing)

    assert a.get("/api/site-times", params={"anomaly": "Not A Site", "variant": ""}).status_code == 400
    assert a.get("/api/site-times", params={"anomaly": "Angel Haven", "variant": "x" * 121}).status_code == 400
    assert a.get("/api/site-times", params={"anomaly": "Angel Haven", "variant": "x" * 120}).status_code == 200

    assert anon.get("/api/site-times", params={"anomaly": "Angel Haven"}).status_code == 401


def test_site_times_endpoint_no_runs_returns_null_overall_and_empty_fits(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    r = a.get("/api/site-times", params={"anomaly": "Angel Haven", "variant": ROCK_HAVEN})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["anomaly"] == "Angel Haven" and body["variant"] == ROCK_HAVEN and body["days"] == 90
    assert body["scope"] == "site"
    assert body["overall"] is None
    assert body["fits"] == []


def test_site_times_endpoint_is_own_only_and_returns_fit_rows(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    gila = json.dumps([{"character_id": 1001, "character": "Pilot 1001", "ship_type_id": 17715,
                        "ship": "Gila", "ship_source": "manual", "fit_label": "FIT-A", "fit_eft": None}])
    seed_timed_run(app, 1, duration=600, variant=ROCK_HAVEN, ships_json=gila)  # ESI-pending, still counts
    seed_timed_run(app, 1, duration=900, variant=ROCK_HAVEN, ships_json=gila)
    seed_timed_run(app, 2, duration=9999, variant=ROCK_HAVEN, ships_json=gila)  # another account
    seed_timed_run(app, 1, duration=4444, anomaly="Angel Hub")                  # another site

    r = a.get("/api/site-times", params={"anomaly": "Angel Haven", "variant": ROCK_HAVEN})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["scope"] == "variant"
    assert body["overall"]["runs"] == 2
    assert body["overall"]["median_seconds"] == 750 and body["overall"]["best_seconds"] == 600
    assert len(body["fits"]) == 1
    fit = body["fits"][0]
    assert (fit["ship_key"], fit["ship_type_id"], fit["ship"], fit["fit_label"], fit["runs"]) == ("t:17715", 17715, "Gila", "FIT-A", 2)
    assert {"median_seconds", "mean_seconds", "best_seconds"} <= set(fit)
    assert "9999" not in r.text and "4444" not in r.text
