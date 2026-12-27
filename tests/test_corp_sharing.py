"""TDD RED coverage for BATCH_4 of plan-spec-eve-ratting-ship-corp-sharing.yaml:
F2_ACCESS_CONTROL_CORE (corp-sharing consent columns/API, affiliation fetch,
CORP SHARING ACCESS CONTROL section, GET /api/corp).

None of this exists in app.py yet (no share_corp_stats/share_corp_fits/
corporation_id columns, no fetch_affiliations, no /api/corp or
/api/corp-sharing routes, no corp_viewer_corp/corp_visible_characters/
corp_load_runs/corp_stats helpers) -- every test here is expected to fail,
either with a 404 (route does not exist), an OperationalError/UndefinedColumn
(column does not exist), or an AttributeError (helper does not exist).
"""
import importlib
import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient


# --- isolated app fixture: same shape as tests/test_accounts.py:isolated / ---
# --- tests/test_ship_tracking.py:isolated, duplicated per that file's own convention ---
@pytest.fixture(params=["sqlite"] + (["postgres"] if os.getenv("ACCOUNT_TEST_POSTGRES_URL") else []))
def isolated(monkeypatch, tmp_path, request):
    monkeypatch.setenv("TRACKER_DB_PATH", str(tmp_path / "corp-sharing.db"))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("EVE_CALLBACK_URL", "https://testserver/callback")
    monkeypatch.setenv("EVE_CLIENT_ID", "test-client")
    pg_admin = None
    if request.param == "postgres":
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        pg_admin = psycopg.connect(os.environ["ACCOUNT_TEST_POSTGRES_URL"], autocommit=True)
        database = "corp_sharing_test_" + uuid.uuid4().hex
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


@pytest.fixture(autouse=True)
def _reset_esi_process_state(request):
    """TEST_HARNESS: clears the affiliation memo, ESI_PUBLIC_BACKOFF, ship
    negative cache and SHIP_LOOKUP_BUDGET before each test. Defensive via
    getattr because, pre-implementation, most of these module attributes
    (e.g. the affiliation memo) do not exist yet -- a reload of app already
    resets every module-level global per test, this is a belt-and-braces
    guard for any test that imports app directly without going through the
    isolated fixture, and for attributes that might end up process-wide.
    """
    yield
    try:
        import app
    except Exception:
        return
    for name in ("_AFFILIATION_MEMO", "_SHIP_NEG_CACHE", "_SHIP_LOOKUP_BUDGET"):
        obj = getattr(app, name, None)
        if obj is not None:
            try:
                obj.clear()
            except Exception:
                pass
    if hasattr(app, "_ESI_BACKOFF_UNTIL"):
        app._ESI_BACKOFF_UNTIL = None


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


def reload_app_with_env(monkeypatch, tmp_path, extra_env):
    """Sqlite-only reload with extra env, for the two tests (kill switch,
    CORP_OPTIN_AFFILIATION=0) whose behaviour depends on an env value the
    shared `isolated` fixture does not parametrize -- same precedent as
    tests/test_ship_tracking.py:reload_app_with_env for ESI_SHIP_DETECT."""
    monkeypatch.setenv("TRACKER_DB_PATH", str(tmp_path / "corp-sharing-env.db"))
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


# ---------------------------------------------------------------------------
# Fake ESI transport: records every call (method, url, json body) and answers
# from a per-test routing table. Pattern per tests/test_accounts.py:214-216 /
# tests/test_ship_tracking.py:FakeESI, extended to record POST bodies because
# N19/N20 assert on the recorded affiliation request bodies.
# ---------------------------------------------------------------------------

class FakeESIResponse:
    def __init__(self, status_code=200, json_data=None, headers=None):
        self.status_code = status_code
        self._json = json_data if json_data is not None else {}
        self.headers = headers or {"cache-control": "public, max-age=3600"}

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(f"status {self.status_code}", request=None, response=self)


class FakeESI:
    def __init__(self):
        self.calls = []  # (method, url, json_body)
        self.routes = []  # list of (substring, handler(method,url,body)->FakeESIResponse|Exception)

    def on(self, substring, handler):
        self.routes.insert(0, (substring, handler))
        return self

    def __call__(self, *a, **kw):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def _dispatch(self, method, url, body=None):
        self.calls.append((method, url, body))
        for sub, handler in self.routes:
            if sub in url:
                result = handler(method, url, body)
                if isinstance(result, BaseException):
                    raise result
                return result
        raise AssertionError(f"unstubbed ESI call in a RED-phase test: {method} {url} body={body}")

    async def get(self, url, headers=None, params=None, **kw):
        return await self._dispatch("GET", url)

    async def post(self, url, headers=None, params=None, json=None, data=None, auth=None, **kw):
        return await self._dispatch("POST", url, json)

    def affiliation_bodies(self):
        return [b for (m, u, b) in self.calls if m == "POST" and "affiliation" in u]


def install_fake_esi(app, monkeypatch):
    fake = FakeESI()
    monkeypatch.setattr(app.httpx, "AsyncClient", fake)
    return fake


def affiliation_route(fake, corp_by_cid, *, omit=(), no_corp=()):
    """Answers POST .../characters/affiliation/ like ESI: a dedupe-friendly
    list of character ids in -> a list of {character_id, corporation_id}
    out. `omit` ids are entirely absent from the response (AFFILIATION_RULES:
    an id absent from the response gives the viewer no corp through it).
    `no_corp` ids are present but carry no corporation_id."""
    def handler(method, url, body):
        ids = body or []
        out = []
        for cid in ids:
            if cid in omit:
                continue
            entry = {"character_id": cid}
            if cid in no_corp:
                out.append(entry)
                continue
            if cid in corp_by_cid:
                entry["corporation_id"] = corp_by_cid[cid]
                out.append(entry)
        return FakeESIResponse(200, out)
    fake.on("/characters/affiliation", handler)
    return fake


def corp_name_route(fake, corp_id, name):
    fake.on(f"/corporations/{corp_id}/", lambda m, u, b: FakeESIResponse(200, {"name": name}))
    return fake


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------

def now_utc():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.isoformat()


def set_character(app, cid, **fields):
    cols = ",".join(f"{k}=?" for k in fields)
    with app.db() as c:
        c.execute(f"UPDATE characters SET {cols} WHERE character_id=?", (*fields.values(), cid))


def get_character(app, cid):
    with app.db() as c:
        return dict(c.execute("SELECT * FROM characters WHERE character_id=?", (cid,)).fetchone())


def seed_run_for(app, uid, participants, *, started_at, ended_at, ships_json="[]",
                  bounty_split_json=None, combined_bounty=0, esi_synced_at="set", status="complete"):
    if esi_synced_at == "set":
        esi_synced_at = iso(now_utc())
    pjson = json.dumps(participants)
    sql = ("INSERT INTO runs(user_id,anomaly,started_at,ended_at,participants_json,status,combined_bounty,"
           "system_name,ships_json,bounty_split_json,esi_synced_at) VALUES(?,'Angel Haven',?,?,?,?,?,?,?,?,?)")
    args = (uid, started_at, ended_at, pjson, status, combined_bounty, "W-16DY", ships_json,
            json.dumps(bounty_split_json) if bounty_split_json is not None else None, esi_synced_at)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def ship_entry(cid, name, *, ship_type_id=None, fit_label=None):
    return {"character_id": cid, "character": None, "ship_type_id": ship_type_id, "ship": name,
            "ship_source": "manual", "fit_label": fit_label, "fit_eft": None}


def corp_sharing_post(c, cid, **body):
    return c.post(f"/api/character/{cid}/corp-sharing", json=body)


def get_corp(c, **params):
    return c.get("/api/corp", params=params)


def opt_in(app, c, cid, *, fits=False, fresh_hours_ago=1.0, corp_id=98000001, connected=1, ensure_affiliation=True):
    """Convenience: mark a character as opted-in + recently synced + stored
    in corp_id. Does not perform the HTTP opt-in flow (useful when a test
    wants to control the flags via direct SQL and only exercise GET /api/corp)."""
    set_character(
        app, cid,
        share_corp_stats=1, share_corp_fits=1 if fits else 0,
        connected=connected,
        last_esi_sync=iso(now_utc() - timedelta(hours=fresh_hours_ago)),
        corporation_id=corp_id, corporation_checked_at=iso(now_utc()),
    )


# ---------------------------------------------------------------------------
# POSITIVE A: opted-in sharer visible to a same-corp viewer.
# ---------------------------------------------------------------------------

def test_positive_a_opted_in_sharer_visible_to_same_corp_viewer(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303  # sharer A, user1
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303  # viewer Main, user2

    opt_in(app, a, 1001, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715)]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["corporation_id"] == 98000001
    assert body["corporation_name"] == "Test Corp Alpha"
    assert [p["character_id"] for p in body["pilots"]] == [1001]
    assert body["pilots"][0]["bounty"] == pytest.approx(6_000_000, rel=1e-6)
    assert body["pilots"][0]["fits"] == []


# ---------------------------------------------------------------------------
# POSITIVE FIT A: fit labels shown only once both opt-ins are on.
# ---------------------------------------------------------------------------

def test_positive_fit_a_shows_fit_label_when_both_opt_ins_on(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303

    opt_in(app, a, 1001, fits=True, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    fits = next(p for p in body["pilots"] if p["character_id"] == 1001)["fits"]
    assert len(fits) == 1
    assert fits[0]["ship_type_id"] == 17715
    assert fits[0]["ship"] == "Gila"
    assert fits[0]["fit_label"] == "FIT-A-GILA"
    raw = r.text
    assert raw.count("FIT-A-GILA") == 1  # nowhere else in the body


# ---------------------------------------------------------------------------
# POSITIVE FALLBACK (a): viewer's Main is in an NPC corp (fails R5); the
# earliest-connected fresh alt's corp wins over a later-connected alt with a
# smaller character_id.
# ---------------------------------------------------------------------------

def test_positive_fallback_a_earliest_connected_alt_wins_over_main_in_npc_corp(isolated, monkeypatch):
    app = isolated
    a, b, v = api_client(app), api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303  # sharer A in corp 98000001
    assert authenticate(app, monkeypatch, b, 3003).status_code == 303  # sharer B in corp 98000003
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303  # viewer Main, NPC corp
    assert authenticate(app, monkeypatch, v, 2900, connect=True).status_code == 303  # alt X, connected first
    assert authenticate(app, monkeypatch, v, 2050, connect=True).status_code == 303  # alt Y, connected later, smaller id

    opt_in(app, a, 1001, corp_id=98000001)
    opt_in(app, b, 3003, corp_id=98000003)

    fresh = iso(now_utc() - timedelta(hours=1))
    set_character(app, 2002, last_esi_sync=fresh)
    set_character(app, 2900, last_esi_sync=fresh, connected_at="2026-01-01T00:00:00+00:00")
    set_character(app, 2050, last_esi_sync=fresh, connected_at="2026-01-02T00:00:00+00:00")

    seed_run_for(app, 2, [3003], started_at="2026-09-05T11:50:00+00:00", ended_at="2026-09-05T12:00:00+00:00",
                 ships_json=json.dumps([ship_entry(3003, "Gila", ship_type_id=17715)]),
                 bounty_split_json={"3003": 6_000_000}, combined_bounty=6_000_000)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 3003: 98000003, 2002: 1000167, 2900: 98000003, 2050: 98000001})
    corp_name_route(fake, 98000003, "Test Corp Gamma")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["corporation_id"] == 98000003
    assert [p["character_id"] for p in body["pilots"]] == [3003]
    assert "Alice" not in r.text  # sanity: A never appears
    assert str(1001) not in [str(p["character_id"]) for p in body["pilots"]]


# ---------------------------------------------------------------------------
# POSITIVE FALLBACK (b): viewer's Main sync is stale; the one fresh alt's
# corp is used instead.
# ---------------------------------------------------------------------------

def test_positive_fallback_b_falls_back_to_fresh_alt_when_main_stale(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    assert authenticate(app, monkeypatch, v, 2050, connect=True).status_code == 303

    opt_in(app, a, 1001, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=7)))
    set_character(app, 2050, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {2050: 98000001, 1001: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["corporation_id"] == 98000001
    assert [p["character_id"] for p in body["pilots"]] == [1001]


# ---------------------------------------------------------------------------
# N1: not opted in -> hidden.
# ---------------------------------------------------------------------------

def test_n1_not_opted_in_hidden(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    set_character(app, 1001, connected=1, last_esi_sync=iso(now_utc() - timedelta(hours=1)), corporation_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ok"
    assert r.json()["pilots"] == []


# ---------------------------------------------------------------------------
# N2: opted in, stored + live corp differs from viewer's -> hidden.
# ---------------------------------------------------------------------------

def test_n2_opted_in_different_corp_hidden(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, corp_id=98000002)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000002, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert r.json()["pilots"] == []


# ---------------------------------------------------------------------------
# N3: stored corp matches but live corp differs (left corp) -> hidden, no
# SQL error (empty visible set must not reach IN ()).
# ---------------------------------------------------------------------------

def test_n3_stored_corp_differs_from_live_corp_hidden(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000002, 2002: 98000001})  # A actually left to 98000002
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["corporation_id"] == 98000001
    assert body["corporation_name"] == "Test Corp Alpha"
    assert body["pilots"] == []


# ---------------------------------------------------------------------------
# N4: both in an NPC corp -> no_player_corp, nothing listed, no SQL error.
# ---------------------------------------------------------------------------

def test_n4_both_in_npc_corp_no_player_corp(isolated, monkeypatch):
    app = isolated
    v = api_client(app)
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {2002: 1000167})

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "no_player_corp"
    assert body["corporation_id"] is None
    assert body["pilots"] == [] and body["ships"] == [] and body["ship_sites"] == []


# ---------------------------------------------------------------------------
# N5: DELETE /api/character/{cid} resets both consent flags; subsequent
# /api/corp hides the character.
# ---------------------------------------------------------------------------

def test_n5_delete_character_resets_consent_flags_and_hides(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, a, 1002, connect=True).status_code == 303  # keep a connected char
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=True, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    # 1001 is the account's Main; promote 1002 first so deleting 1001 isn't
    # blocked by the pre-existing "set a new Main before removing the
    # current one" guard (app.py api_remove_character) -- unrelated to
    # corp-sharing consent, which is what this test actually exercises.
    assert a.post("/api/character/1002/main").status_code == 200
    assert a.delete("/api/character/1001").status_code == 200

    row = get_character(app, 1001)
    assert row["share_corp_stats"] in (0, False, None) or int(row["share_corp_stats"] or 0) == 0
    assert int(row["share_corp_fits"] or 0) == 0

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {2002: 98000001})

    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert r.json()["pilots"] == []


# ---------------------------------------------------------------------------
# N6: sharer's own sync is stale (>6h) -> hidden (empty visible set at F8,
# no SQL error).
# ---------------------------------------------------------------------------

def test_n6_sharer_stale_sync_hidden(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, corp_id=98000001, fresh_hours_ago=7)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert r.json()["pilots"] == []


# ---------------------------------------------------------------------------
# N7: every viewer character stale -> unverified, zero affiliation calls.
# ---------------------------------------------------------------------------

def test_n7_viewer_all_characters_stale_unverified_no_esi_calls(isolated, monkeypatch):
    app = isolated
    v = api_client(app)
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=7)))

    fake = install_fake_esi(app, monkeypatch)

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "unverified"
    assert body["corporation_id"] is None
    assert fake.calls == []


# ---------------------------------------------------------------------------
# N8: opt-out (share=false) takes effect on the very next request.
# ---------------------------------------------------------------------------

def test_n8_opt_out_takes_effect_next_request(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    assert corp_sharing_post(a, 1001, share=False).status_code == 200
    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert r.json()["pilots"] == []


# ---------------------------------------------------------------------------
# N9: affiliation failures fail closed; 4xx never arms the shared backoff.
# ---------------------------------------------------------------------------

def test_n9a_affiliation_timeout_fails_closed_and_memoizes_for_60s(isolated, monkeypatch):
    app = isolated
    v = api_client(app)
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    fake.on("/characters/affiliation", lambda m, u, b: httpx.TimeoutException("esi timeout"))

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "unverified"
    assert body["pilots"] == [] and body["ships"] == [] and body["ship_sites"] == []
    assert "Pilot 2002" not in r.text

    calls_before = len(fake.calls)
    r2 = get_corp(v)
    assert r2.status_code == 200, r2.text
    assert r2.json()["status"] == "unverified"
    assert len(fake.calls) == calls_before  # memo/backoff: zero new HTTP calls


def test_n9b_affiliation_503_fails_closed(isolated, monkeypatch):
    app = isolated
    v = api_client(app)
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    fake.on("/characters/affiliation", lambda m, u, b: FakeESIResponse(503))

    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "unverified"


def test_n9c_affiliation_404_fails_closed_but_never_arms_backoff(isolated, monkeypatch):
    app = isolated
    v = api_client(app)
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    fake.on("/characters/affiliation", lambda m, u, b: FakeESIResponse(404))

    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "unverified"

    # A 4xx must never start ESI_PUBLIC_BACKOFF: the next request still calls ESI.
    fake.on("/characters/affiliation", lambda m, u, b: FakeESIResponse(200, [{"character_id": 2002, "corporation_id": 1000167}]))
    calls_before = len(fake.calls)
    r2 = get_corp(v)
    assert r2.status_code == 200, r2.text
    assert r2.json()["status"] == "no_player_corp"
    assert len(fake.calls) > calls_before


def test_n9d_affiliation_200_but_omits_viewers_own_characters_fails_closed(isolated, monkeypatch):
    """A 200 response that simply leaves out every one of the viewer's own
    fresh character ids (e.g. a malformed/partial ESI reply) means the
    viewer's own corp is unknown, not verified-NPC/no-player-corp -- this
    must fail closed to "unverified", the same as a timeout or 5xx."""
    app = isolated
    v = api_client(app)
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {}, omit=(2002,))

    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "unverified"


# ---------------------------------------------------------------------------
# N10: multi-pilot run, one pilot opted in / one not (same user) -> only the
# opted-in pilot's split is shown; never the combined bounty.
# ---------------------------------------------------------------------------

def test_n10_multi_pilot_run_never_leaks_combined_bounty_or_unopted_alt(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303  # A, opted in
    assert authenticate(app, monkeypatch, a, 1002, connect=True).status_code == 303  # A2, not opted in
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, corp_id=98000001)
    set_character(app, 1002, connected=1, last_esi_sync=iso(now_utc() - timedelta(hours=1)))
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001, 1002], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715), ship_entry(1002, "Praxis", ship_type_id=47466)]),
                 bounty_split_json={"1001": 6_000_000, "1002": 9_000_000}, combined_bounty=15_000_000)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    pilots = {p["character_id"]: p for p in body["pilots"]}
    assert set(pilots) == {1001}
    assert pilots[1001]["bounty"] == pytest.approx(6_000_000, rel=1e-6)
    raw = r.text
    assert "Pilot 1002" not in raw
    assert "1002" not in json.dumps([p["character_id"] for p in body["pilots"]])
    assert "9000000" not in raw and "15000000" not in raw


# ---------------------------------------------------------------------------
# N11: ONE CORP -- the Main's corp always wins, even when an alt with an
# earlier connected_at sits in a corp that has a sharer; ?corp= is a no-op.
# ---------------------------------------------------------------------------

def test_n11_one_corp_main_always_wins_and_corp_query_param_is_noop(isolated, monkeypatch):
    app = isolated
    b, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, b, 3003).status_code == 303
    assert authenticate(app, monkeypatch, v, 2050, connect=False).status_code == 303  # becomes Main below via timestamp trick
    # Make 2050 the connected-first (hence candidate "earlier") character, then
    # add the real Main-role character 2002 later; Main role always wins
    # regardless of connected_at ordering (F2_VISIBILITY_RULE.VIEWER_CORP).
    assert authenticate(app, monkeypatch, v, 2002, connect=True).status_code == 303
    with app.db() as c:
        c.execute("UPDATE users SET primary_character_id=2002 WHERE id=(SELECT user_id FROM characters WHERE character_id=2002)")

    opt_in(app, b, 3003, corp_id=98000003)
    fresh = iso(now_utc() - timedelta(hours=1))
    set_character(app, 2002, last_esi_sync=fresh, connected_at="2026-01-02T00:00:00+00:00")
    set_character(app, 2050, last_esi_sync=fresh, connected_at="2026-01-01T00:00:00+00:00")

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {2002: 98000001, 2050: 98000003, 3003: 98000003})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["corporation_id"] == 98000001
    assert body["summary"] == {"pilots": 0, "sites": 0, "seconds": 0, "bounty": 0, "avg_isk_hr": 0}
    assert body["pilots"] == [] and body["ships"] == [] and body["ship_sites"] == []
    assert "3003" not in r.text

    r2 = get_corp(v, corp="98000003")
    assert r2.status_code == 200, r2.text
    assert r2.json() == body


# ---------------------------------------------------------------------------
# N12-N14: ownership / CSRF / anonymous boundaries on the new endpoints.
# ---------------------------------------------------------------------------

def test_n12_corp_sharing_post_cross_user_404(isolated, monkeypatch):
    app = isolated
    a, b = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, b, 2002).status_code == 303
    # The route must actually work for the owner first -- otherwise a 404 for
    # the cross-user request below would just be "route not found" and this
    # test would pass against no implementation at all.
    assert corp_sharing_post(a, 1001, share=True).status_code == 200
    before = get_character(app, 1001)
    r = corp_sharing_post(b, 1001, share=False)
    assert r.status_code == 404, r.text
    assert get_character(app, 1001) == before


def test_n13_corp_sharing_post_missing_csrf_403(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    csrf = a.headers.pop("X-CSRF-Token")
    before = get_character(app, 1001)
    r1 = a.post("/api/character/1001/corp-sharing", json={"share": True})
    assert r1.status_code == 403, r1.text
    r2 = a.post("/api/character/1001/corp-sharing", json={"share_fits": True})
    assert r2.status_code == 403, r2.text
    assert get_character(app, 1001) == before
    # With a valid token the same request must actually succeed -- otherwise
    # the 403s above are indistinguishable from "route does not exist yet".
    a.headers["X-CSRF-Token"] = csrf
    assert corp_sharing_post(a, 1001, share=True).status_code == 200


def test_n14_anonymous_401(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    # Prove the routes exist and work for an authenticated user first --
    # otherwise the anonymous 401s below are just the generic "no session on
    # any /api/* path" middleware behaviour and would pass with zero BATCH_4
    # code written.
    assert get_corp(a).status_code == 200
    assert a.get("/api/corp-sharing").status_code == 200

    anon = api_client(app)
    assert get_corp(anon).status_code == 401
    assert anon.get("/api/corp-sharing").status_code == 401


# ---------------------------------------------------------------------------
# N15: refresh() owner mismatch resets both consent flags.
# ---------------------------------------------------------------------------

def test_n15_refresh_owner_mismatch_resets_consent_flags(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=True, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    # Force the cached access token to look expired so refresh() actually
    # exchanges it (and hits the ownership check) instead of returning the
    # still-valid cached token early.
    set_character(app, 1001, expires_at=int(time.time()) - 10)
    row = get_character(app, 1001)

    # refresh() posts the refresh-token grant straight to SSO_TOKEN via
    # httpx, not through accounts.exchange -- stub that call so refresh()
    # reaches the ownership check instead of hitting the real network.
    fake = install_fake_esi(app, monkeypatch)
    fake.on("oauth/token", lambda m, u, b: FakeESIResponse(200, {"access_token": "secret-access-2", "refresh_token": "secret-refresh-2", "expires_in": 1200}))

    async def validate(token):
        return {"sub": "CHARACTER:EVE:1001", "owner": "a-different-owner-hash", "name": "Pilot 1001", "exp": int(time.time()) + 1200}

    monkeypatch.setattr(app.accounts, "validate_token", validate)
    monkeypatch.setattr(app, "row_char", app.row_char)  # no-op, keeps intent explicit

    async def run_refresh():
        context = app.account_context.set(1)
        try:
            r = await app.row_char(1001)
            with pytest.raises(Exception):
                await app.refresh(r)
        finally:
            app.account_context.reset(context)

    import asyncio
    asyncio.run(run_refresh())

    after = get_character(app, 1001)
    assert int(after["share_corp_stats"] or 0) == 0
    assert int(after["share_corp_fits"] or 0) == 0

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {2002: 98000001})
    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert r.json()["pilots"] == []


# ---------------------------------------------------------------------------
# N16 / SHAPE: every 200 body stays within OUTPUT_KEY_WHITELIST, recursively.
# ---------------------------------------------------------------------------

OUTPUT_KEY_WHITELIST = {
    "status", "days", "corporation_id", "corporation_name", "summary", "pilots", "ships", "ship_sites",
    "pilots.character_id", "pilots.name", "pilots.sites", "pilots.seconds", "pilots.bounty",
    "pilots.avg_isk_hr", "pilots.best_isk_hr", "pilots.top_site", "pilots.top_ship", "pilots.fits",
    "pilots.fits.ship_type_id", "pilots.fits.ship", "pilots.fits.fit_label", "pilots.fits.sites", "pilots.fits.avg_isk_hr",
    "summary.pilots", "summary.sites", "summary.seconds", "summary.bounty", "summary.avg_isk_hr",
    "ships.ship_type_id", "ships.ship", "ships.pilots", "ships.runs", "ships.avg_duration", "ships.avg_isk_hr",
    "ship_sites.ship_type_id", "ship_sites.ship", "ship_sites.site", "ship_sites.pilots", "ship_sites.runs",
    "ship_sites.avg_duration", "ship_sites.avg_isk_hr", "ship_sites.avg_isk",
    # BATCH_1 (plan-spec-stats-corp-wave-enhancements.yaml) DESIGN.CORP_FIT_SITE:
    # pilots[].fits[] gains a nested site_breakdown list. fit_label must never
    # appear inside it (SHARED_FILE_RULES.CORP_FIT_SITE / the FIT_RULE still
    # holds), which is exactly why it is not in this whitelist.
    "pilots.fits.site_breakdown",
    "pilots.fits.site_breakdown.site", "pilots.fits.site_breakdown.runs",
    "pilots.fits.site_breakdown.avg_duration", "pilots.fits.site_breakdown.avg_isk_hr", "pilots.fits.site_breakdown.avg_isk",
    # BATCH_4 (plan-spec-stats-corp-wave-enhancements.yaml) DESIGN.SITE_TIMES.corp: per-site
    # median run durations. 'variant' must never appear, so it is deliberately absent here.
    "site_times", "site_times.site", "site_times.runs", "site_times.pilots", "site_times.median_duration",
}


def _recursive_keys(node, context=None):
    """Collects dotted key paths (e.g. "pilots.fits.fit_label") found anywhere
    in a JSON body, using the nearest enclosing dict key as the path segment
    so a list-of-dicts (pilots, ships, fits...) contributes one dotted path
    per field regardless of list length."""
    keys = set()
    if isinstance(node, dict):
        for k, v in node.items():
            path = f"{context}.{k}" if context else k
            keys.add(path)
            keys |= _recursive_keys(v, path)
    elif isinstance(node, list):
        for item in node:
            keys |= _recursive_keys(item, context)
    return keys


def test_n16_output_key_whitelist_is_a_strict_subset(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=True, corp_id=98000001)
    # BATCH_1 (plan-spec-stats-corp-wave-enhancements.yaml) acceptance_check
    # 10: a version=2 sharer must be covered by this whitelist test too, so
    # pilots.fits.site_breakdown{,.site,.runs,.avg_duration,.avg_isk_hr}
    # actually appear in a real response, not just sit unused in the set.
    set_character(app, 1001, share_corp_fits_version=2)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    for required in ("status", "days", "corporation_id", "corporation_name", "summary", "pilots", "ships", "ship_sites", "site_times"):
        assert required in body
    found = _recursive_keys(body)
    unexpected = {k for k in found if k not in OUTPUT_KEY_WHITELIST}
    assert not unexpected, f"unexpected keys in /api/corp body: {unexpected}"
    for forbidden in ("user_id", "notes", "system_name", "combined_bounty", "participants", "fit_eft", "variant"):
        assert forbidden not in r.text

    pilot = next(p for p in body["pilots"] if p["character_id"] == 1001)
    fit = next(f for f in pilot["fits"] if f["fit_label"] == "FIT-A-GILA")
    assert fit["site_breakdown"] == [{"site": "Angel Haven", "runs": 1, "avg_duration": pytest.approx(600, rel=1e-3), "avg_isk": pytest.approx(6_000_000, rel=1e-3), "avg_isk_hr": pytest.approx(36_000_000, rel=1e-3)}]
    assert "fit_label" not in json.dumps(fit["site_breakdown"][0])  # FIT_RULE still holds inside site_breakdown


# ---------------------------------------------------------------------------
# N17: kill switch.
# ---------------------------------------------------------------------------

def test_n17_kill_switch_disables_all_three_endpoints(monkeypatch, tmp_path):
    # First prove the feature actually works when enabled (the default) --
    # otherwise "all three 404 when disabled" would also be true of a
    # codebase where the routes never existed at all, and this test would
    # pass with zero BATCH_4 code written.
    enabled_app = reload_app_with_env(monkeypatch, tmp_path, {"CORP_SHARING_ENABLED": "1"})
    enabled_client = api_client(enabled_app)
    assert authenticate(enabled_app, monkeypatch, enabled_client, 1001).status_code == 303
    assert enabled_client.get("/api/corp-sharing").status_code == 200
    assert get_corp(enabled_client).status_code == 200
    assert corp_sharing_post(enabled_client, 1001, share=True).status_code == 200

    app = reload_app_with_env(monkeypatch, tmp_path, {"CORP_SHARING_ENABLED": "0"})
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    before = get_character(app, 1001)

    assert get_corp(a).status_code == 404
    assert a.get("/api/corp-sharing").status_code == 404
    assert corp_sharing_post(a, 1001, share=True).status_code == 404

    assert get_character(app, 1001) == before


# ---------------------------------------------------------------------------
# N18: CONSENT_RECHECK -- an opt-out that lands mid-request (while the
# affiliation HTTP call for A's id is in flight) is honoured.
# ---------------------------------------------------------------------------

def test_n18_consent_recheck_honours_opt_out_that_races_the_request(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    saw_a = {"value": False}

    def affiliation_handler(method, url, body):
        ids = body or []
        if 1001 in ids:
            saw_a["value"] = True
            with app.db() as c:
                c.execute("UPDATE characters SET share_corp_stats=0 WHERE character_id=1001")
        out = []
        for cid in ids:
            corp = {1001: 98000001, 2002: 98000001}.get(cid)
            if corp is not None:
                out.append({"character_id": cid, "corporation_id": corp})
        return FakeESIResponse(200, out)

    fake = install_fake_esi(app, monkeypatch)
    fake.on("/characters/affiliation", affiliation_handler)
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert saw_a["value"] is True
    assert body["status"] == "ok"
    assert body["corporation_id"] == 98000001
    assert body["corporation_name"] == "Test Corp Alpha"
    assert body["pilots"] == []


# ---------------------------------------------------------------------------
# N19: a candidate whose affiliation response omits it, or lacks a
# corporation_id, is hidden in both cases.
# ---------------------------------------------------------------------------

def test_n19_candidate_missing_or_corpless_affiliation_response_hidden(isolated, monkeypatch):
    app = isolated
    a, b, v = api_client(app), api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303  # A: omitted from response
    assert authenticate(app, monkeypatch, b, 3003).status_code == 303  # B: present but no corporation_id
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, corp_id=98000001)
    opt_in(app, b, 3003, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {2002: 98000001}, omit=(1001,), no_corp=(3003,))
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["pilots"] == []


# ---------------------------------------------------------------------------
# N20: affiliation POST bodies are deduped, non-empty, and no id is posted
# twice within a single request (viewer's own char is also a candidate).
# ---------------------------------------------------------------------------

def test_n20_affiliation_request_bodies_deduped_and_no_double_post(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, corp_id=98000001)
    # Viewer's own character is also an opted-in candidate in the same corp.
    opt_in(app, v, 2002, corp_id=98000001)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text

    bodies = fake.affiliation_bodies()
    assert bodies, "expected at least one affiliation POST"
    seen = set()
    for body in bodies:
        assert body, "affiliation POST body must never be empty"
        ids = list(body)
        assert len(ids) == len(set(ids)), f"duplicate ids within one POST: {ids}"
        assert not (seen & set(ids)), f"id posted twice across requests: {seen & set(ids)}"
        seen |= set(ids)


# ---------------------------------------------------------------------------
# N21-N26: FIT_RULE.
# ---------------------------------------------------------------------------

def test_n21_fit_master_only_hides_fit_label(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=False, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [p["character_id"] for p in body["pilots"]] == [1001]
    assert body["pilots"][0]["fits"] == []
    assert "FIT-A-GILA" not in r.text


def test_n22_fit_toggle_off_hides_label_next_request(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=True, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    assert corp_sharing_post(a, 1001, share_fits=False).status_code == 200
    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [p["character_id"] for p in body["pilots"]] == [1001]
    assert "FIT-A-GILA" not in r.text


def test_n23_share_off_then_on_resets_fits(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=True, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    assert corp_sharing_post(a, 1001, share=False).status_code == 200
    row = get_character(app, 1001)
    assert int(row["share_corp_fits"] or 0) == 0

    r1 = get_corp(v)
    assert r1.status_code == 200, r1.text
    assert r1.json()["pilots"] == []

    assert corp_sharing_post(a, 1001, share=True).status_code == 200
    r2 = get_corp(v)
    assert r2.status_code == 200, r2.text
    body2 = r2.json()
    assert [p["character_id"] for p in body2["pilots"]] == [1001]
    assert "FIT-A-GILA" not in r2.text


def test_n24_post_corp_sharing_validation_rules(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303

    # (a) share=0, fits=0 -> POST {share_fits:true} -> 400, DB unchanged.
    r = corp_sharing_post(a, 1001, share_fits=True)
    assert r.status_code == 400, r.text
    row = get_character(app, 1001)
    assert int(row["share_corp_stats"] or 0) == 0 and int(row["share_corp_fits"] or 0) == 0

    # (b) share=1, fits=0 -> POST {share:false, share_fits:true} -> 400, DB share stays 1, fits stays 0.
    assert corp_sharing_post(a, 1001, share=True).status_code == 200
    r = corp_sharing_post(a, 1001, share=False, share_fits=True)
    assert r.status_code == 400, r.text
    row = get_character(app, 1001)
    assert int(row["share_corp_stats"] or 0) == 1 and int(row["share_corp_fits"] or 0) == 0

    # (c) empty body / non-bool value -> 400, flags unchanged.
    before = get_character(app, 1001)
    assert a.post("/api/character/1001/corp-sharing", json={}).status_code == 400
    assert a.post("/api/character/1001/corp-sharing", json={"share_fits": "yes"}).status_code == 400
    assert get_character(app, 1001) == before

    # (d) DB forced to share=0, fits=1 (stray state) -> GET /api/corp never
    # exposes the fit label; re-enabling share always starts fits at 0.
    set_character(app, 1001, share_corp_stats=0, share_corp_fits=1)
    v = api_client(app)
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    set_character(app, 1001, corporation_id=98000001, connected=1, last_esi_sync=iso(now_utc() - timedelta(hours=1)))
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))
    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)
    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")
    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert r.json()["pilots"] == []
    assert "FIT-A-GILA" not in r.text

    r2 = corp_sharing_post(a, 1001, share=True)
    assert r2.status_code == 200, r2.text
    assert r2.json()["share_fits"] is False
    row = get_character(app, 1001)
    assert int(row["share_corp_fits"] or 0) == 0

    r3 = get_corp(v)
    assert r3.status_code == 200, r3.text
    assert [p["character_id"] for p in r3.json()["pilots"]] == [1001]
    assert "FIT-A-GILA" not in r3.text


def test_n25_fit_consent_recheck_race_reads_fit_flag(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=True, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)

    saw_a = {"value": False}

    def affiliation_handler(method, url, body):
        ids = body or []
        if 1001 in ids:
            saw_a["value"] = True
            with app.db() as c:
                c.execute("UPDATE characters SET share_corp_fits=0 WHERE character_id=1001")
        out = []
        for cid in ids:
            corp = {1001: 98000001, 2002: 98000001}.get(cid)
            if corp is not None:
                out.append({"character_id": cid, "corporation_id": corp})
        return FakeESIResponse(200, out)

    fake = install_fake_esi(app, monkeypatch)
    fake.on("/characters/affiliation", affiliation_handler)
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert saw_a["value"] is True
    body = r.json()
    assert [p["character_id"] for p in body["pilots"]] == [1001]
    assert "FIT-A-GILA" not in r.text


def test_n26_fit_label_isolated_per_character_on_shared_run(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303  # A: share + fits
    assert authenticate(app, monkeypatch, a, 1003, connect=True).status_code == 303  # A3: share only
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=True, corp_id=98000001)
    opt_in(app, a, 1003, fits=False, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001, 1003], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([
                     ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA"),
                     ship_entry(1003, "Gila", ship_type_id=17715, fit_label="FIT-A3-GILA"),
                 ]),
                 bounty_split_json={"1001": 6_000_000, "1003": 6_000_000}, combined_bounty=12_000_000)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 1003: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    pilots = {p["character_id"]: p for p in body["pilots"]}
    assert "FIT-A3-GILA" not in r.text
    assert sum(1 for p in pilots.values() for f in p["fits"] if f["fit_label"] == "FIT-A-GILA") == 1
    a1001_fits = pilots[1001]["fits"]
    assert any(f["fit_label"] == "FIT-A-GILA" for f in a1001_fits)
    assert all(f["fit_label"] != "FIT-A3-GILA" for p in pilots.values() for f in p["fits"])


# ---------------------------------------------------------------------------
# idempotent / immediate opt-in / sync persists corporation_id
# ---------------------------------------------------------------------------

def test_idempotent_post_corp_sharing(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001})

    for _ in range(2):
        r = corp_sharing_post(a, 1001, share=True)
        assert r.status_code == 200, r.text
    row = get_character(app, 1001)
    assert int(row["share_corp_stats"] or 0) == 1

    for _ in range(2):
        r = corp_sharing_post(a, 1001, share_fits=True)
        assert r.status_code == 200, r.text
    row = get_character(app, 1001)
    assert int(row["share_corp_fits"] or 0) == 1

    for _ in range(2):
        r = corp_sharing_post(a, 1001, share_fits=False)
        assert r.status_code == 200, r.text
    row = get_character(app, 1001)
    assert int(row["share_corp_fits"] or 0) == 0

    for _ in range(2):
        r = corp_sharing_post(a, 1001, share=False)
        assert r.status_code == 200, r.text
    row = get_character(app, 1001)
    assert int(row["share_corp_stats"] or 0) == 0 and int(row["share_corp_fits"] or 0) == 0


def test_immediate_opt_in_visible_without_sync(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    set_character(app, 1001, connected=1, last_esi_sync=iso(now_utc() - timedelta(hours=1)))
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    assert corp_sharing_post(a, 1001, share=True).status_code == 200
    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert [p["character_id"] for p in r.json()["pilots"]] == [1001]


def test_immediate_opt_in_with_affiliation_disabled_makes_zero_http_calls(monkeypatch, tmp_path):
    app = reload_app_with_env(monkeypatch, tmp_path, {"CORP_OPTIN_AFFILIATION": "0"})
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    before = get_character(app, 1001)["corporation_id"]

    fake = install_fake_esi(app, monkeypatch)
    r = corp_sharing_post(a, 1001, share=True)
    assert r.status_code == 200, r.text
    assert fake.calls == []
    after = get_character(app, 1001)["corporation_id"]
    assert after == before


def test_sync_character_persists_corporation_id(isolated, monkeypatch):
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    monkeypatch.setattr(app, "sync_character", app.real_sync_character)

    async def fake_refresh(row):
        return "tok"

    monkeypatch.setattr(app, "refresh", fake_refresh)
    fake = install_fake_esi(app, monkeypatch)

    async def esi_get_stub(path, token=None, params=None):
        if "/skills/" in path:
            return {"total_sp": 0, "skills": []}
        if "/skillqueue/" in path:
            return []
        if "/wallet/journal/" in path:
            return []
        if "/ship/" in path:
            return {"ship_type_id": 17715}
        if "/characters/1001/" in path and "/" == path[-1] and path.count("/") == 2:
            return {}
        return {}

    monkeypatch.setattr(app, "esi_get", esi_get_stub)
    affiliation_route(fake, {1001: 98000001})

    async def run_sync():
        context = app.account_context.set(1)
        try:
            await app.sync_character(1001)
        finally:
            app.account_context.reset(context)

    import asyncio
    asyncio.run(run_sync())

    row = get_character(app, 1001)
    assert row["corporation_id"] == 98000001


# ---------------------------------------------------------------------------
# GET /api/corp-sharing: own connected characters only, zero ESI calls.
# ---------------------------------------------------------------------------

def test_get_corp_sharing_lists_own_connected_characters_without_esi_call(isolated, monkeypatch):
    app = isolated
    a, b = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, a, 1002, connect=True).status_code == 303
    assert authenticate(app, monkeypatch, b, 2002).status_code == 303

    fake = install_fake_esi(app, monkeypatch)
    r = a.get("/api/corp-sharing")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["feature_enabled"] is True
    ids = {c["character_id"] for c in body["characters"]}
    assert ids == {1001, 1002}
    assert fake.calls == []


# ---------------------------------------------------------------------------
# AFFILIATION_RULES: an unrequested id in ESI's reply must never be trusted,
# even to resolve the viewer's own corp (security-reviewer finding, BATCH_4).
# ---------------------------------------------------------------------------

def test_fetch_affiliations_ignores_entries_for_ids_not_requested(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303           # viewer main
    assert authenticate(app, monkeypatch, v, 2050, connect=True).status_code == 303  # viewer alt
    opt_in(app, a, 1001, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=7)))  # main STALE
    set_character(app, 2050, last_esi_sync=iso(now_utc() - timedelta(hours=1)))  # alt fresh, NPC corp

    fake = install_fake_esi(app, monkeypatch)

    def handler(method, url, body):
        out = [{"character_id": cid, "corporation_id": {2050: 1_000_167}.get(cid)} for cid in body]
        if 2050 in body:
            # ESI echoes an id nobody asked about -- must not be trusted for anything.
            out.append({"character_id": 2002, "corporation_id": 98000001})
        return FakeESIResponse(200, out)

    fake.on("/characters/affiliation", handler)

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    # 2002 (stale main) must stay unresolved; only 2050's own (NPC) corp was requested/returned.
    assert body["status"] == "no_player_corp", body
    assert 2002 not in app._AFFILIATION_MEMO or app._AFFILIATION_MEMO[2002][0] is None


# ---------------------------------------------------------------------------
# TDD RED coverage for BATCH_1 of plan-spec-stats-corp-wave-enhancements.yaml:
# DESIGN.CONSENT_V2 + DESIGN.CORP_FIT_SITE. None of share_corp_fits_version,
# FIT_CONSENT_VERSION, the site_breakdown gate, or share_fits_sites in the
# consent API exist yet -- every test below is expected to fail (missing
# column/OperationalError, KeyError on a missing response field, or a plain
# assertion mismatch against today's behaviour).
# ---------------------------------------------------------------------------

def test_site_breakdown_empty_for_version0_sharer_even_with_fit_label_shown(isolated, monkeypatch):
    """acceptance_check 5: share_fits=1, version=0 (the pre-existing default
    for any fit sharer who opted in before per-site results existed) ->
    fits[].fit_label still shown, but fits[].site_breakdown == []."""
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=True, corp_id=98000001)  # version defaults to 0
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    fits = next(p for p in r.json()["pilots"] if p["character_id"] == 1001)["fits"]
    assert len(fits) == 1
    assert fits[0]["fit_label"] == "FIT-A-GILA"
    assert fits[0]["site_breakdown"] == []


def test_site_breakdown_rows_for_version2_sharer_across_two_sites(isolated, monkeypatch):
    """acceptance_check 6: version=2 -> site_breakdown has one row per site
    with correct runs/avg_duration/avg_isk_hr, sorted -avg_isk_hr."""
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=True, corp_id=98000001)
    set_character(app, 1001, share_corp_fits_version=2)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended1 = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended1 - timedelta(minutes=10)), ended_at=iso(ended1),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)
    ended2 = now_utc() - timedelta(minutes=20)
    with app.db() as c:
        c.execute(
            "INSERT INTO runs(user_id,anomaly,started_at,ended_at,participants_json,status,combined_bounty,"
            "system_name,ships_json,bounty_split_json,esi_synced_at) VALUES(1,'Angel Hub',?,?,?,?,?,?,?,?,?)",
            (iso(ended2 - timedelta(minutes=10)), iso(ended2), json.dumps([1001]), "complete", 12_000_000, "W-16DY",
             json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
             json.dumps({"1001": 12_000_000}), iso(now_utc())),
        )

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    fits = next(p for p in r.json()["pilots"] if p["character_id"] == 1001)["fits"]
    assert len(fits) == 1
    breakdown = fits[0]["site_breakdown"]
    assert {row["site"] for row in breakdown} == {"Angel Haven", "Angel Hub"}
    haven = next(row for row in breakdown if row["site"] == "Angel Haven")
    assert haven["runs"] == 1
    assert haven["avg_duration"] == pytest.approx(600, rel=1e-3)
    assert haven["avg_isk_hr"] == pytest.approx(36_000_000, rel=1e-3)
    hub = next(row for row in breakdown if row["site"] == "Angel Hub")
    assert hub["runs"] == 1
    assert hub["avg_isk_hr"] == pytest.approx(72_000_000, rel=1e-3)
    # sorted -avg_isk_hr: Hub (72M) before Haven (36M).
    assert [row["site"] for row in breakdown] == ["Angel Hub", "Angel Haven"]


def test_fits_empty_when_share_fits_off_even_with_version2(isolated, monkeypatch):
    """acceptance_check 7: share_fits=0 -> fits == [] (as today), regardless
    of a stray version=2 value."""
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=False, corp_id=98000001)
    set_character(app, 1001, share_corp_fits_version=2)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    pilot = next(p for p in r.json()["pilots"] if p["character_id"] == 1001)
    assert pilot["fits"] == []


def test_site_breakdown_recheck_honours_version_revoked_mid_request(isolated, monkeypatch):
    """acceptance_check 8, pattern N25 (test_corp_sharing.py:1213-1250): the
    version is dropped back to 0 while the affiliation HTTP call for A is in
    flight -> the CONSENT_RECHECK must re-read it and produce no
    site_breakdown data for that pilot's fits."""
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, fits=True, corp_id=98000001)
    set_character(app, 1001, share_corp_fits_version=2)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                 ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="FIT-A-GILA")]),
                 bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)

    saw_a = {"value": False}

    def affiliation_handler(method, url, body):
        ids = body or []
        if 1001 in ids:
            saw_a["value"] = True
            with app.db() as c:
                c.execute("UPDATE characters SET share_corp_fits_version=0 WHERE character_id=1001")
        out = []
        for cid in ids:
            corp = {1001: 98000001, 2002: 98000001}.get(cid)
            if corp is not None:
                out.append({"character_id": cid, "corporation_id": corp})
        return FakeESIResponse(200, out)

    fake = install_fake_esi(app, monkeypatch)
    fake.on("/characters/affiliation", affiliation_handler)
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert saw_a["value"] is True
    pilot = next(p for p in r.json()["pilots"] if p["character_id"] == 1001)
    fit = next(f for f in pilot["fits"] if f["fit_label"] == "FIT-A-GILA")
    assert fit["site_breakdown"] == []


def test_corp_sharing_post_share_fits_true_sets_version2_and_response_flag(isolated, monkeypatch):
    """acceptance_check 9: POST {share_fits:true} -> DB share_corp_fits_version
    == FIT_CONSENT_VERSION (2) and the response carries share_fits_sites=true;
    GET /api/corp-sharing's share_fits_sites for that character matches the DB."""
    app = isolated
    a = api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert corp_sharing_post(a, 1001, share=True).status_code == 200

    r = corp_sharing_post(a, 1001, share_fits=True)
    assert r.status_code == 200, r.text
    assert r.json()["share_fits_sites"] is True

    row = get_character(app, 1001)
    assert int(row["share_corp_fits_version"] or 0) == 2

    listing = a.get("/api/corp-sharing")
    assert listing.status_code == 200, listing.text
    entry = next(c for c in listing.json()["characters"] if c["character_id"] == 1001)
    assert entry["share_fits_sites"] is True


# ---------------------------------------------------------------------------
# BATCH_4 (plan-spec-stats-corp-wave-enhancements.yaml) DESIGN.SITE_TIMES.corp:
# /api/corp site_times = per site, one seconds value per DISTINCT run.
# ---------------------------------------------------------------------------

def test_corp_site_times_counts_distinct_runs_median_and_pilots_without_variant(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303  # user 1
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303  # user 2
    opt_in(app, a, 1001, corp_id=98000001)
    opt_in(app, v, 2002, corp_id=98000001)

    def seed(uid, participants, seconds, split, minutes_ago):
        ended = now_utc() - timedelta(minutes=minutes_ago)
        return seed_run_for(app, uid, participants, started_at=iso(ended - timedelta(seconds=seconds)),
                            ended_at=iso(ended), bounty_split_json=split, combined_bounty=sum(split.values()))

    ids = [
        seed(1, [1001], 600, {"1001": 5_000_000}, 60),
        seed(2, [2002], 1000, {"2002": 5_000_000}, 50),
        seed(1, [1001, 2002], 700, {"1001": 3_000_000, "2002": 3_000_000}, 40),  # shared run: ONE value
    ]
    with app.db() as c:
        for rid in ids:
            c.execute("UPDATE runs SET variant=? WHERE id=?", ("Rock Haven · Pirate Gate", rid))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    rows = [x for x in body["site_times"] if x["site"] == "Angel Haven"]
    assert len(rows) == 1
    row = rows[0]
    assert row["runs"] == 3  # distinct runs, not 4 pilot entries
    assert row["pilots"] == 2
    assert row["median_duration"] == pytest.approx(700, abs=2)
    assert set(row) == {"site", "runs", "pilots", "median_duration"}
    assert "variant" not in r.text and "Rock Haven" not in r.text
    # corp_load_runs is deliberately not widened to the variant column
    import inspect
    assert "variant" not in inspect.getsource(app.corp_load_runs)


def test_corp_site_times_defaults_to_empty_list_when_no_runs(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, corp_id=98000001)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))
    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")
    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ok"
    assert r.json()["site_times"] == []


# ---------------------------------------------------------------------------
# BATCH_5 (plan-spec-ux-trust-numbers, DESIGN.RUN_LOOT.privacy): per-run loot/salvage
# values never reach a corp mate.
# ---------------------------------------------------------------------------

def test_corp_mate_never_sees_seeded_per_run_loot_or_salvage(isolated, monkeypatch):
    app = isolated
    a, v = api_client(app), api_client(app)
    assert authenticate(app, monkeypatch, a, 1001).status_code == 303
    assert authenticate(app, monkeypatch, v, 2002).status_code == 303
    opt_in(app, a, 1001, corp_id=98000001, fits=True)
    set_character(app, 2002, last_esi_sync=iso(now_utc() - timedelta(hours=1)))

    ended = now_utc() - timedelta(minutes=10)
    rid = seed_run_for(app, 1, [1001], started_at=iso(ended - timedelta(minutes=10)), ended_at=iso(ended),
                       ships_json=json.dumps([ship_entry(1001, "Gila", ship_type_id=17715, fit_label="PvE")]),
                       bounty_split_json={"1001": 6_000_000}, combined_bounty=6_000_000)
    with app.db() as c:
        c.execute("UPDATE runs SET loot_value=?,salvage_value=? WHERE id=?", (777_777_777, 555_555_555, rid))

    fake = install_fake_esi(app, monkeypatch)
    affiliation_route(fake, {1001: 98000001, 2002: 98000001})
    corp_name_route(fake, 98000001, "Test Corp Alpha")

    r = get_corp(v)
    assert r.status_code == 200, r.text
    assert [p["character_id"] for p in r.json()["pilots"]] == [1001]   # sharer is visible, so absence is meaningful
    for needle in ("777777777", "555555555", "777_777_777", "7.77777777e"):
        assert needle not in r.text
    assert "loot" not in r.text.lower() and "salvage" not in r.text.lower()
