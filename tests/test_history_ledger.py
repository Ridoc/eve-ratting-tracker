"""TDD RED coverage for BATCH_1 of plan-spec-history-ledger-ux.yaml (HISTORY_QUERY backend).

app.py does not yet expose HISTORY_SORT_KEYS, HISTORY_DEFAULT_DIR, parse_history_filters,
history_row_keys, filter_sort_history_runs, history_filter_options or
_history_completed_runs, and /history does not yet echo filters / run_filtered_total.
Every test here is expected to fail (AttributeError / KeyError / assertion mismatch)
until BATCH_1 lands.
"""
import importlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
import time


# --- isolated app fixture: same shape as tests/test_ship_tracking.py:isolated ---
@pytest.fixture(params=["sqlite"] + (["postgres"] if os.getenv("ACCOUNT_TEST_POSTGRES_URL") else []))
def isolated(monkeypatch, tmp_path, request):
    monkeypatch.setenv("TRACKER_DB_PATH", str(tmp_path / "history-ledger.db"))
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
        database = "history_ledger_test_" + uuid.uuid4().hex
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


def api_client(app):
    return TestClient(app.app, base_url="https://testserver", follow_redirects=False)


NOW = datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.isoformat()


def ships(*entries):
    return json.dumps(list(entries))


def ship(name, fit=None, cid=1):
    return {"character_id": cid, "character": "Pilot", "ship_type_id": 1, "ship": name, "ship_source": "manual", "fit_label": fit, "fit_eft": None}


def mk(rid, ended, *, anomaly="Angel Haven", variant="", system="W-16DY", ships_json="[]", secs=60, bounty=0):
    """A plain dict that quacks like a runs row (r["col"] only)."""
    started = None if ended is None else ended - timedelta(seconds=secs)
    return {
        "id": rid,
        "anomaly": anomaly,
        "variant": variant,
        "system_name": system,
        "ships_json": ships_json,
        "started_at": iso(started if started else NOW - timedelta(seconds=secs)),
        "ended_at": iso(ended) if ended else None,
        "paused_seconds": 0,
        "paused_at": None,
        "combined_bounty": bounty,
        "participants_json": "[90000001]",
        "status": "complete",
    }


def ids(rows):
    return [r["id"] for r in rows]


def flt(app, **qp):
    return app.parse_history_filters(qp)


# ---------------------------------------------------------------------------
# HISTORY_PARAMS normalization
# ---------------------------------------------------------------------------

def test_constants_sort_keys_and_default_dirs(isolated):
    app = isolated
    assert tuple(app.HISTORY_SORT_KEYS) == ("date", "site", "system", "ship", "duration", "bounty", "isk_hr")
    assert dict(app.HISTORY_DEFAULT_DIR) == {
        "date": "desc", "duration": "desc", "bounty": "desc", "isk_hr": "desc",
        "site": "asc", "system": "asc", "ship": "asc",
    }


def test_parse_defaults_for_empty_params(isolated):
    f = isolated.parse_history_filters({})
    assert f == {"q": "", "site": "", "ship": "", "date_from": "", "date_to": "", "tzo": 0,
                 "sort": "date", "dir": "desc", "active": False}


def test_parse_strips_and_truncates_text_to_100(isolated):
    f = flt(isolated, q="  " + "x" * 200 + "  ", site="  Angel Haven  ", ship=" " + "s" * 150)
    assert f["q"] == "x" * 100
    assert f["site"] == "Angel Haven"
    assert f["ship"] == "s" * 100
    assert f["active"] is True


@pytest.mark.parametrize("raw,expected", [
    ("abc", 0), ("", 0), ("1.5", 0), ("+120", 0), ("12345", 0),
    ("120", 120), ("-300", -300), ("0", 0),
    ("841", 840), ("9999", 840), ("-841", -840), ("-9999", -840),
])
def test_parse_tzo_table(isolated, raw, expected):
    assert flt(isolated, tzo=raw)["tzo"] == expected


@pytest.mark.parametrize("raw", ["2026-13-40", "2026-02-30", "26-01-01", "2026-1-1", "abc", "", "2026-01-01x", " 2026-01-01", "2026/01/01"])
def test_parse_bad_dates_become_empty(isolated, raw):
    f = flt(isolated, date_from=raw, date_to=raw)
    assert f["date_from"] == "" and f["date_to"] == ""
    assert f["active"] is False


def test_parse_valid_dates_kept_and_active(isolated):
    f = flt(isolated, date_from="2026-03-01", date_to="2026-03-05")
    assert (f["date_from"], f["date_to"]) == ("2026-03-01", "2026-03-05")
    assert f["active"] is True


def test_parse_swaps_reversed_date_range(isolated):
    f = flt(isolated, date_from="2026-03-09", date_to="2026-03-01")
    assert (f["date_from"], f["date_to"]) == ("2026-03-01", "2026-03-09")


def test_parse_single_bound_not_swapped_or_dropped(isolated):
    f = flt(isolated, date_from="2026-03-09")
    assert (f["date_from"], f["date_to"]) == ("2026-03-09", "")
    assert f["active"] is True


@pytest.mark.parametrize("sort,dir_,exp_sort,exp_dir", [
    ("evil", "up", "date", "desc"),
    ("evil", "asc", "date", "asc"),
    ("site", "", "site", "asc"),
    ("site", "up", "site", "asc"),
    ("site", "desc", "site", "desc"),
    ("bounty", "bogus", "bounty", "desc"),
    ("bounty", "asc", "bounty", "asc"),
    ("isk_hr", "ASC", "isk_hr", "desc"),
    ("duration", None, "duration", "desc"),
    ("ship", None, "ship", "asc"),
    ("system", "desc", "system", "desc"),
])
def test_parse_sort_and_dir_normalization(isolated, sort, dir_, exp_sort, exp_dir):
    qp = {"sort": sort}
    if dir_ is not None:
        qp["dir"] = dir_
    f = isolated.parse_history_filters(qp)
    assert (f["sort"], f["dir"]) == (exp_sort, exp_dir)


def test_parse_sort_alone_does_not_make_filters_active(isolated):
    assert flt(isolated, sort="bounty", dir="asc", tzo="60")["active"] is False


def test_parse_never_raises_on_garbage(isolated):
    f = isolated.parse_history_filters({"q": None, "tzo": None, "sort": None, "dir": None, "date_from": None})
    assert f["tzo"] == 0 and f["sort"] == "date" and f["date_from"] == ""


# ---------------------------------------------------------------------------
# ROW_KEYS
# ---------------------------------------------------------------------------

def test_row_keys_ship_and_fit_dedup_casefold_sorted(isolated):
    app = isolated
    r = mk(1, NOW, anomaly="Haven", variant="Large", system="J1", secs=120, bounty=2_000_000,
           ships_json=ships(ship("Praxis", "PvE Full"), ship("praxis", "pve full"), ship(" Vexor ", None), ship("", "x"), ship("Armageddon", "Alpha")))
    k = app.history_row_keys(r)
    assert k["ship_names"] == ["Armageddon", "Praxis", "Vexor"]
    assert k["fit_labels"] == ["Alpha", "PvE Full", "x"]
    assert (k["anomaly"], k["variant"], k["system_name"]) == ("Haven", "Large", "J1")
    assert k["seconds"] == 120
    assert k["bounty"] == 2_000_000
    assert k["isk_hr"] == pytest.approx(2_000_000 / 120 * 3600)


def test_row_keys_legacy_character_ship_entry(isolated):
    r = mk(1, NOW, ships_json=json.dumps([{"character": "Bob", "ship": "Praxis"}]))
    assert isolated.history_row_keys(r)["ship_names"] == ["Praxis"]


def test_row_keys_ended_is_utc_aware_and_naive_assumed_utc(isolated):
    app = isolated
    aware = app.history_row_keys(mk(1, NOW))["ended"]
    assert aware == NOW and aware.utcoffset() == timedelta(0)
    r = mk(2, NOW)
    r["ended_at"] = NOW.replace(tzinfo=None).isoformat()
    naive = app.history_row_keys(r)["ended"]
    assert naive.tzinfo is not None and naive == NOW


def test_row_keys_missing_or_garbage_never_raises(isolated):
    app = isolated
    r = mk(1, None)
    k = app.history_row_keys(r)
    assert k["ended"] is None and k["ship_names"] == [] and k["fit_labels"] == []
    r2 = mk(2, NOW, ships_json="not json", bounty=None)
    r2["ended_at"] = "garbage"
    r2["anomaly"] = None
    k2 = app.history_row_keys(r2)
    assert k2["ended"] is None and k2["anomaly"] == "" and k2["ship_names"] == []
    assert k2["bounty"] == 0 and k2["isk_hr"] == 0


def test_row_keys_zero_seconds_means_zero_isk_hr(isolated):
    r = mk(1, NOW, secs=0, bounty=5_000_000)
    k = isolated.history_row_keys(r)
    assert k["seconds"] == 0 and k["isk_hr"] == 0


# ---------------------------------------------------------------------------
# FILTER_RULES
# ---------------------------------------------------------------------------

def filtered_ids(app, rows, **qp):
    return ids(app.filter_sort_history_runs(rows, app.parse_history_filters(qp)))


def haystack_rows():
    return [
        mk(1, NOW - timedelta(hours=1), anomaly="Angel Haven", variant="Large", system="W-16DY",
           ships_json=ships(ship("Praxis", "PvE Full"))),
        mk(2, NOW - timedelta(hours=2), anomaly="Guristas Hub", variant="Small", system="J123456",
           ships_json=json.dumps([{"character": "Bob", "ship": "Vexor"}])),
        mk(3, NOW - timedelta(hours=3), anomaly="Blood Den", variant="", system="Tama", ships_json="[]"),
    ]


@pytest.mark.parametrize("q,expected", [
    ("haven", [1]),            # anomaly, case-insensitive
    ("LARGE", [1]),            # variant
    ("j1234", [2]),            # system
    ("praxis", [1]),           # ship
    ("pve full", [1]),         # fit label
    ("vexor", [2]),            # legacy entry ship
    ("bob", []),               # character names are NOT in the haystack
    ("zzz", []),
    ("", [1, 2, 3]),
])
def test_filter_q_haystack(isolated, q, expected):
    assert sorted(filtered_ids(isolated, haystack_rows(), q=q)) == expected


def test_filter_site_casefold_equality_not_substring(isolated):
    rows = haystack_rows()
    assert filtered_ids(isolated, rows, site="angel haven") == [1]
    assert filtered_ids(isolated, rows, site="ANGEL HAVEN") == [1]
    assert filtered_ids(isolated, rows, site="Angel") == []


def test_filter_ship_casefold_equality_incl_legacy(isolated):
    rows = haystack_rows()
    assert filtered_ids(isolated, rows, ship="PRAXIS") == [1]
    assert filtered_ids(isolated, rows, ship="vexor") == [2]   # legacy {character, ship}
    assert filtered_ids(isolated, rows, ship="vex") == []
    assert filtered_ids(isolated, rows, ship="Rifter") == []


def test_filter_filters_are_anded(isolated):
    rows = haystack_rows()
    assert filtered_ids(isolated, rows, site="Angel Haven", ship="Praxis", q="large") == [1]
    assert filtered_ids(isolated, rows, site="Angel Haven", ship="Vexor") == []


def test_filter_date_inclusive_range_utc(isolated):
    day = (NOW - timedelta(days=5)).date()
    rows = [
        mk(1, datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=10)),
        mk(2, datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=10)),
        mk(3, datetime.combine(day + timedelta(days=2), datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=10)),
    ]
    d1, d2, d3 = (day + timedelta(days=i) for i in range(3))
    assert sorted(filtered_ids(isolated, rows, date_from=d2.isoformat(), date_to=d2.isoformat())) == [2]
    assert sorted(filtered_ids(isolated, rows, date_from=d2.isoformat())) == [2, 3]   # open upper bound
    assert sorted(filtered_ids(isolated, rows, date_to=d2.isoformat())) == [1, 2]     # open lower bound
    assert sorted(filtered_ids(isolated, rows, date_from=d3.isoformat(), date_to=d1.isoformat())) == [1, 2, 3]  # swapped


def test_filter_date_excludes_runs_without_ended(isolated):
    day = (NOW - timedelta(days=1)).date().isoformat()
    rows = [mk(1, None), mk(2, NOW - timedelta(days=1))]
    assert filtered_ids(isolated, rows, date_from=day) == [2]


def test_filter_date_boundary_positive_tzo_pushes_to_next_day(isolated):
    day = (NOW - timedelta(days=3)).date()
    ended = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=23, minutes=30)
    rows = [mk(1, ended)]
    nxt = (day + timedelta(days=1)).isoformat()
    assert filtered_ids(isolated, rows, date_from=nxt, date_to=nxt, tzo="120") == [1]
    assert filtered_ids(isolated, rows, date_from=day.isoformat(), date_to=day.isoformat(), tzo="120") == []
    # same run without an offset belongs to day D, not D+1
    assert filtered_ids(isolated, rows, date_from=day.isoformat(), date_to=day.isoformat()) == [1]
    assert filtered_ids(isolated, rows, date_from=nxt, date_to=nxt) == []


def test_filter_date_boundary_negative_tzo_pulls_to_previous_day(isolated):
    day = (NOW - timedelta(days=3)).date()
    ended = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc) + timedelta(minutes=30)
    rows = [mk(1, ended)]
    prev = (day - timedelta(days=1)).isoformat()
    assert filtered_ids(isolated, rows, date_from=prev, date_to=prev, tzo="-60") == [1]
    assert filtered_ids(isolated, rows, date_from=day.isoformat(), date_to=day.isoformat(), tzo="-60") == []


def test_filter_accepts_precomputed_keys_keyed_by_row_id(isolated):
    app = isolated
    rows = haystack_rows()
    keys = {r["id"]: app.history_row_keys(r) for r in rows}
    out = app.filter_sort_history_runs(rows, app.parse_history_filters({"site": "Blood Den"}), keys)
    assert ids(out) == [3]


# ---------------------------------------------------------------------------
# SORT_RULES
# ---------------------------------------------------------------------------

def sort_rows():
    return [
        mk(1, NOW - timedelta(hours=3), anomaly="Beta Site", variant="Gamma", system="J2", secs=300, bounty=3_000_000,
           ships_json=ships(ship("Zeta"))),
        mk(2, NOW - timedelta(hours=1), anomaly="alpha site", variant="Delta", system="j1", secs=100, bounty=2_000_000,
           ships_json=ships(ship("Apple"))),
        mk(3, NOW - timedelta(hours=2), anomaly="Charlie site", variant="Beta", system="k9", secs=200, bounty=1_000_000,
           ships_json=ships(ship("Mango"))),
    ]


def missing_row():
    return mk(4, None, anomaly="", variant="", system="", ships_json="[]", secs=10, bounty=0)


def sorted_ids(app, rows, **qp):
    return ids(app.filter_sort_history_runs(rows, app.parse_history_filters(qp)))


@pytest.mark.parametrize("key,direction,expected", [
    ("date", "desc", [2, 3, 1]), ("date", "asc", [1, 3, 2]),
    ("site", "asc", [2, 1, 3]), ("site", "desc", [3, 1, 2]),
    ("system", "asc", [2, 1, 3]), ("system", "desc", [3, 1, 2]),
    ("ship", "asc", [2, 3, 1]), ("ship", "desc", [1, 3, 2]),
    ("duration", "asc", [2, 3, 1]), ("duration", "desc", [1, 3, 2]),
    ("bounty", "asc", [3, 2, 1]), ("bounty", "desc", [1, 2, 3]),
    ("isk_hr", "asc", [3, 1, 2]), ("isk_hr", "desc", [2, 1, 3]),
])
def test_sort_every_key_both_directions(isolated, key, direction, expected):
    assert sorted_ids(isolated, sort_rows(), sort=key, dir=direction) == expected


def test_sort_default_is_date_desc(isolated):
    assert sorted_ids(isolated, sort_rows()) == [2, 3, 1]


def test_sort_default_dir_per_key_when_dir_omitted(isolated):
    rows = sort_rows()
    assert sorted_ids(isolated, rows, sort="site") == [2, 1, 3]       # asc by default
    assert sorted_ids(isolated, rows, sort="bounty") == [1, 2, 3]     # desc by default


def test_sort_site_breaks_on_variant_casefold(isolated):
    rows = [
        mk(1, NOW - timedelta(hours=1), anomaly="Haven", variant="beta"),
        mk(2, NOW - timedelta(hours=2), anomaly="haven", variant="Alpha"),
    ]
    assert sorted_ids(isolated, rows, sort="site", dir="asc") == [2, 1]


@pytest.mark.parametrize("key", ["date", "site", "system", "ship"])
@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_sort_missing_value_last_in_both_directions(isolated, key, direction):
    out = sorted_ids(isolated, sort_rows() + [missing_row()], sort=key, dir=direction)
    assert out[-1] == 4
    assert sorted(out[:-1]) == [1, 2, 3]


def test_sort_ties_break_ended_desc_then_id_desc_in_both_directions(isolated):
    rows = [
        mk(5, NOW - timedelta(hours=1), bounty=1_000_000),
        mk(6, NOW - timedelta(hours=2), bounty=1_000_000),
        mk(7, NOW - timedelta(hours=1), bounty=1_000_000),
        mk(8, NOW - timedelta(hours=9), bounty=5_000_000),
    ]
    assert sorted_ids(isolated, rows, sort="bounty", dir="desc") == [8, 7, 5, 6]
    assert sorted_ids(isolated, rows, sort="bounty", dir="asc") == [7, 5, 6, 8]


def test_sort_date_ties_break_id_desc(isolated):
    rows = [mk(1, NOW), mk(3, NOW), mk(2, NOW)]
    assert sorted_ids(isolated, rows, sort="date", dir="desc") == [3, 2, 1]
    assert sorted_ids(isolated, rows, sort="date", dir="asc") == [3, 2, 1]


# ---------------------------------------------------------------------------
# FILTER_OPTIONS
# ---------------------------------------------------------------------------

def test_filter_options_distinct_casefold_sorted_from_all_runs(isolated):
    app = isolated
    rows = [
        mk(1, NOW, anomaly="Haven", ships_json=ships(ship("Praxis"), ship("vexor"))),
        mk(2, NOW, anomaly="haven", ships_json=ships(ship("praxis"), ship("Armageddon"))),
        mk(3, NOW, anomaly="Blood Den", ships_json="[]"),
        mk(4, NOW, anomaly="", ships_json=json.dumps([{"character": "Bob", "ship": "Rifter"}])),
    ]
    keys = {r["id"]: app.history_row_keys(r) for r in rows}
    opts = app.history_filter_options(keys)
    assert set(opts) == {"sites", "ships"}
    assert opts["sites"] == ["Blood Den", "Haven"]
    assert opts["ships"] == ["Armageddon", "Praxis", "Rifter", "vexor"]


# ---------------------------------------------------------------------------
# _history_completed_runs (shared SELECT)
# ---------------------------------------------------------------------------

def insert_run(app, *, ended, anomaly="Angel Haven", variant="", system="W-16DY", ships_json="[]", secs=60,
               bounty=0, status="complete", user_id=1):
    started = ended - timedelta(seconds=secs)
    sql = (
        "INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,notes,status,"
        "combined_bounty,system_name,ships_json,paused_seconds) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)"
    )
    args = (user_id, anomaly, variant, iso(started), iso(ended), "[90000001]", "", status, bounty, system, ships_json, 0)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def test_history_completed_runs_returns_complete_runs_for_user_newest_first(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    old = insert_run(app, ended=NOW - timedelta(hours=5))
    new = insert_run(app, ended=NOW - timedelta(hours=1))
    insert_run(app, ended=NOW - timedelta(hours=2), status="active")
    token = app.account_context.set(1)
    try:
        with app.db() as c:
            rows = app._history_completed_runs(c)
            got = [r["id"] for r in rows]
    finally:
        app.account_context.reset(token)
    assert got == [new, old]


# ---------------------------------------------------------------------------
# ROUTE_CONTRACT: /history
# ---------------------------------------------------------------------------

def boot_of(response):
    assert response.status_code == 200, response.text[:300]
    m = re.search(r"window\.__BOOTSTRAP__=(.*?);</script>", response.text, re.S)
    assert m, "bootstrap payload missing"
    return json.loads(m.group(1))


def get_history(client, **params):
    return boot_of(client.get("/history", params=params))["history"]


@pytest.fixture
def seeded(isolated, monkeypatch):
    """35 'Angel Haven' runs + 2 'Blood Den' runs, newest first by id order."""
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    a_ids, b_ids = [], []
    for i in range(35):
        a_ids.append(insert_run(
            app, ended=NOW - timedelta(minutes=10 + i * 7), anomaly="Angel Haven", variant="Large",
            bounty=1_000_000 + i, ships_json=ships(ship("Praxis", "PvE Full")) if i % 2 == 0 else ships(ship("Vexor"))))
    for j in range(2):
        b_ids.append(insert_run(
            app, ended=NOW - timedelta(minutes=3 + j), anomaly="Blood Den", variant="",
            bounty=9_000_000 + j, ships_json=ships(ship("Rifter"))))
    return {"app": app, "client": client, "a": a_ids, "b": b_ids}


def test_route_no_params_orders_by_ended_desc_and_echoes_default_filters(seeded):
    h = get_history(seeded["client"])
    rows = h["runs"]
    ended = [r["ended_at"] for r in rows]
    assert ended == sorted(ended, reverse=True)
    assert len(rows) == 30 and h["run_total"] == 37
    # page 2 continues the same global ordering
    p2 = get_history(seeded["client"], run_page=2)["runs"]
    assert len(p2) == 7
    assert [r["ended_at"] for r in rows + p2] == sorted((r["ended_at"] for r in rows + p2), reverse=True)
    assert h["filters"] == {"q": "", "site": "", "ship": "", "date_from": "", "date_to": "", "tzo": 0, "sort": "date", "dir": "desc"}
    assert h["filter_active"] is False
    assert h["run_filtered_total"] == 37


def test_route_site_filter_totals_pages_and_rows(seeded):
    h = get_history(seeded["client"], site="Angel Haven")
    assert h["run_filtered_total"] == 35
    assert h["run_total"] == 37
    assert h["run_pages"] == 2
    assert h["filter_active"] is True
    assert h["filters"]["site"] == "Angel Haven"
    assert len(h["runs"]) == 30
    assert {r["anomaly"] for r in h["runs"]} == {"Angel Haven"}
    p2 = get_history(seeded["client"], site="Angel Haven", run_page=2)
    assert len(p2["runs"]) == 5 and {r["anomaly"] for r in p2["runs"]} == {"Angel Haven"}


def test_route_filtered_pages_come_from_filtered_set_and_page_clamps(seeded):
    h = get_history(seeded["client"], site="Blood Den", run_page=5)
    assert h["run_pages"] == 1
    assert h["run_page"] == 1
    assert h["run_filtered_total"] == 2
    assert h["run_total"] == 37
    assert sorted(r["id"] for r in h["runs"]) == sorted(seeded["b"])
    over = get_history(seeded["client"], site="Angel Haven", run_page=99)
    assert over["run_page"] == 2 and len(over["runs"]) == 5


def test_route_unfiltered_aggregates_unchanged_by_filters(seeded):
    base = get_history(seeded["client"])
    f = get_history(seeded["client"], site="Blood Den", q="rifter")
    assert f["filters"]["q"] == "rifter"
    assert f["run_total"] == base["run_total"] == 37
    assert f["summary"] == base["summary"]
    assert f["chart_data"] == base["chart_data"]
    assert f["session_total"] == base["session_total"]
    assert f["recent_escalations"] == base["recent_escalations"]


def test_route_ship_and_q_filters_and_options(seeded):
    h = get_history(seeded["client"], ship="rifter")
    assert h["run_filtered_total"] == 2
    assert {r["anomaly"] for r in h["runs"]} == {"Blood Den"}
    q = get_history(seeded["client"], q="pve full")
    assert q["run_filtered_total"] == 18   # even indices 0..34
    opts = q["filter_options"]
    assert opts["sites"] == ["Angel Haven", "Blood Den"]
    assert opts["ships"] == ["Praxis", "Rifter", "Vexor"]   # from ALL runs, not the filtered set


def test_route_sort_bounty_asc_orders_page(seeded):
    h = get_history(seeded["client"], sort="bounty", dir="asc")
    bounties = [r["combined_bounty"] for r in h["runs"]]
    assert bounties == sorted(bounties)
    assert h["filters"]["sort"] == "bounty" and h["filters"]["dir"] == "asc"
    desc = get_history(seeded["client"], sort="bounty")
    assert desc["filters"]["dir"] == "desc"
    assert desc["runs"][0]["combined_bounty"] == 9_000_001


def test_route_date_filter_with_tzo(seeded):
    app = seeded["app"]
    day = (NOW - timedelta(days=20)).date()
    late = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=23, minutes=30)
    rid = insert_run(app, ended=late, anomaly="Late Site")
    nxt = (day + timedelta(days=1)).isoformat()
    hit = get_history(seeded["client"], date_from=nxt, date_to=nxt, tzo=120)
    assert [r["id"] for r in hit["runs"]] == [rid]
    assert hit["filters"]["tzo"] == 120 and hit["run_filtered_total"] == 1
    miss = get_history(seeded["client"], date_from=day.isoformat(), date_to=day.isoformat(), tzo=120)
    assert miss["runs"] == [] and miss["run_filtered_total"] == 0 and miss["run_pages"] == 1


def test_route_analytics_ignores_filter_params(seeded):
    base = get_history(seeded["client"], analytics=1)
    withf = get_history(seeded["client"], analytics=1, site="Blood Den", sort="bounty", dir="asc", q="zzz")
    assert [r["id"] for r in withf["runs"]] == [r["id"] for r in base["runs"]]
    assert [r["id"] for r in withf["analytics_runs"]] == [r["id"] for r in base["analytics_runs"]]
    assert withf["filters"]["site"] == "Blood Den"            # still echoed
    assert withf["run_filtered_total"] == withf["run_total"] == 37   # filtered = rs under analytics


def test_route_garbage_new_params_return_200_with_normalized_echo(seeded):
    r = seeded["client"].get("/history", params={
        "tzo": "abc", "date_from": "2026-13-40", "date_to": "nope", "sort": "evil", "dir": "up", "q": "x" * 300})
    h = boot_of(r)["history"]
    assert h["filters"]["tzo"] == 0
    assert h["filters"]["date_from"] == "" and h["filters"]["date_to"] == ""
    assert h["filters"]["sort"] == "date" and h["filters"]["dir"] == "desc"
    assert h["filters"]["q"] == "x" * 100


def test_route_script_breakout_q_never_raw_in_html(seeded):
    payload = "</script><img src=x onerror=alert(1)>"
    r = seeded["client"].get("/history", params={"q": payload, "site": payload, "ship": payload})
    assert r.status_code == 200
    assert payload not in r.text
    assert "<img src=x" not in r.text
    h = boot_of(r)["history"]
    assert h["filters"]["q"] == payload       # echoed intact through tojson escaping
    assert h["run_filtered_total"] == 0


# ---------------------------------------------------------------------------
# BATCH_2 TDD RED: CSV_ENDPOINT  GET /api/history/runs.csv + pure writer history_csv(rows)
# ---------------------------------------------------------------------------
import csv as _csv
import io as _io

CSV_HEADER = ["run_id", "session_id", "started_at_utc", "ended_at_utc", "system", "site", "variant", "ships",
              "fit_labels", "duration_seconds", "bounty_isk", "isk_per_hour", "escalation", "escalation_status",
              "escalation_value_isk", "rare_spawn", "rare_spawn_value_isk", "loot_value_isk", "salvage_value_isk",
              "total_isk", "ess_share_isk", "session_loot_share_isk", "session_salvage_share_isk", "income_isk"]
CSV_URL = "/api/history/runs.csv"


def insert_csv_run(app, *, ended, anomaly="Angel Haven", variant="", system="W-16DY", ships_json="[]", secs=60,
                   bounty=0, user_id=1, notes="", participants="[90000001]", esc_name=None, esc_status=None,
                   esc_value=0, rare_type=None, rare_value=0, session_id=None):
    started = ended - timedelta(seconds=secs)
    sql = (
        "INSERT INTO runs(user_id,anomaly,variant,started_at,ended_at,participants_json,notes,status,"
        "combined_bounty,system_name,ships_json,paused_seconds,escalation_name,escalation_status,"
        "escalation_sale_value,rare_spawn_type,rare_spawn_value,session_id) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    )
    args = (user_id, anomaly, variant, iso(started), iso(ended), participants, notes, "complete", bounty, system,
            ships_json, 0, esc_name, esc_status, esc_value, rare_type, rare_value, session_id)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def parse_csv(text):
    return list(_csv.reader(_io.StringIO(text)))


def csv_dicts(text):
    rows = parse_csv(text)
    assert rows, "empty body"
    return [dict(zip(rows[0], r)) for r in rows[1:]]


@pytest.fixture
def csv_seeded(isolated, monkeypatch):
    """35 'Angel Haven' runs (distinct isk/hr) + 2 'Blood Den' runs for user 1."""
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    a_ids = []
    for i in range(35):
        a_ids.append(insert_csv_run(
            app, ended=NOW - timedelta(minutes=10 + i * 7), anomaly="Angel Haven", variant="Large",
            secs=600 + i * 13, bounty=1_000_000 + i * 37_000,
            ships_json=ships(ship("Praxis", "PvE Full")) if i % 2 == 0 else ships(ship("Vexor"))))
    b_ids = [insert_csv_run(app, ended=NOW - timedelta(minutes=3 + j), anomaly="Blood Den", bounty=9_000_000 + j,
                            ships_json=ships(ship("Rifter"))) for j in range(2)]
    return {"app": app, "client": client, "a": a_ids, "b": b_ids}


def get_csv(client, **params):
    return client.get(CSV_URL, params=params)


def test_csv_header_row_exact(csv_seeded):
    r = get_csv(csv_seeded["client"])
    assert r.status_code == 200, r.text[:300]
    assert parse_csv(r.text)[0] == CSV_HEADER


def test_csv_all_rows_not_paged_to_30(csv_seeded):
    r = get_csv(csv_seeded["client"], site="Angel Haven")
    assert r.status_code == 200
    assert len(parse_csv(r.text)) == 1 + 35
    # paging/days params are ignored: whole set still exported
    r2 = get_csv(csv_seeded["client"], days=1, run_page=2, session_page=3, analytics=1)
    assert r2.status_code == 200
    assert len(parse_csv(r2.text)) == 1 + 37


def test_csv_site_filter_sorted_by_isk_hr_desc(csv_seeded):
    r = get_csv(csv_seeded["client"], site="Angel Haven", sort="isk_hr", dir="desc")
    assert r.status_code == 200
    rows = csv_dicts(r.text)
    assert len(rows) == 35
    assert {x["site"] for x in rows} == {"Angel Haven"}
    vals = [float(x["isk_per_hour"]) for x in rows]
    assert vals == sorted(vals, reverse=True)
    assert len(set(vals)) > 1


def test_csv_default_order_date_desc_and_q_filter(csv_seeded):
    rows = csv_dicts(get_csv(csv_seeded["client"]).text)
    ended = [x["ended_at_utc"] for x in rows]
    assert len(ended) == 37 and ended == sorted(ended, reverse=True)
    q = csv_dicts(get_csv(csv_seeded["client"], q="rifter").text)
    assert len(q) == 2 and {x["site"] for x in q} == {"Blood Den"}


def test_csv_column_values_for_plain_run(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    ended = datetime(2026, 3, 4, 12, 30, 0, tzinfo=timezone.utc)
    rid = insert_csv_run(app, ended=ended, anomaly="Angel Haven", variant="Large", system="J1", secs=1800,
                         bounty=3_000_000, esc_name="Hideaway", esc_status="Sold", esc_value=5_000_000,
                         rare_type="Rare Spawn", rare_value=2_000_000,
                         ships_json=ships(ship("Praxis", "PvE Full"), ship("Vexor", "Alpha")))
    [row] = csv_dicts(get_csv(client).text)
    assert row["run_id"] == str(rid)
    assert row["started_at_utc"] == "2026-03-04T12:00:00+00:00"
    assert row["ended_at_utc"] == "2026-03-04T12:30:00+00:00"
    assert (row["system"], row["site"], row["variant"]) == ("J1", "Angel Haven", "Large")
    assert row["ships"] == "Praxis; Vexor"
    assert row["fit_labels"] == "Alpha; PvE Full"
    assert row["duration_seconds"] == "1800"
    assert row["bounty_isk"] == "3000000"
    # BATCH_5: isk_per_hour moved to the Ratting ISK/h basis (bounty + rare, here, since this
    # plain run has no session to pool loot/salvage/ESS with).
    assert row["isk_per_hour"] == "10000000"
    assert row["escalation"] == "Hideaway" and row["escalation_status"] == "Sold"
    assert row["escalation_value_isk"] == "5000000"
    assert row["rare_spawn"] == "Rare Spawn" and row["rare_spawn_value_isk"] == "2000000"
    assert row["total_isk"] == "10000000"   # bounty + escalation + rare


@pytest.mark.parametrize("status,counted", [("Sold", True), ("Ran Myself", True), ("Not Sold", False), (None, False)])
def test_csv_escalation_value_only_for_sold_or_ran_myself(isolated, monkeypatch, status, counted):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    insert_csv_run(app, ended=NOW - timedelta(hours=1), bounty=1_000_000, esc_name="Esc" if status else None,
                   esc_status=status, esc_value=4_000_000, rare_value=500_000)
    [row] = csv_dicts(get_csv(client).text)
    assert row["escalation_value_isk"] == ("4000000" if counted else "0")
    assert row["total_isk"] == ("5500000" if counted else "1500000")


@pytest.mark.parametrize("lead", ["=", "+", "-", "@", "\t", "\r"])
def test_csv_formula_guard_text_columns(isolated, monkeypatch, lead):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    insert_csv_run(app, ended=NOW - timedelta(hours=1), anomaly=lead + "SITE", variant=lead + "VAR",
                   system=lead + "SYS", esc_name=lead + "ESC", esc_status="Sold", esc_value=1, bounty=1_000_000,
                   ships_json=ships(ship(lead + "SHIP", lead + "FIT")))
    [row] = csv_dicts(get_csv(client).text)
    for col, tail in [("system", "SYS"), ("site", "SITE"), ("variant", "VAR"), ("ships", "SHIP"),
                      ("fit_labels", "FIT"), ("escalation", "ESC")]:
        # ROW_KEYS strips ship names/fit labels, so a leading TAB/CR cannot survive into those two cells.
        stripped = col in ("ships", "fit_labels") and lead in ("\t", "\r")
        assert row[col] == (tail if stripped else "'" + lead + tail), col
    assert row["bounty_isk"] == "1000000"   # numeric columns never altered


def test_csv_formula_guard_hyperlink_system_and_negative_numbers_untouched(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    insert_csv_run(app, ended=NOW - timedelta(hours=1), system='=HYPERLINK("http://x","y")', bounty=2_000_000)
    [row] = csv_dicts(get_csv(client).text)
    assert row["system"] == "'=HYPERLINK(\"http://x\",\"y\")"
    assert not any(row[c].startswith("'") for c in
                   ("run_id", "duration_seconds", "bounty_isk", "isk_per_hour", "escalation_value_isk",
                    "rare_spawn_value_isk", "total_isk"))


def test_csv_excludes_notes_fit_eft_and_character_names(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    entry = ship("Praxis", "PvE Full")
    entry["fit_eft"] = "[Praxis, SECRETEFT]\nSecret Module II"
    entry["character"] = "Zzyzx Secretname"
    insert_csv_run(app, ended=NOW - timedelta(hours=1), notes="PRIVATE-NOTES-TEXT", bounty=1_000_000,
                   ships_json=ships(entry), participants=json.dumps([90000001, 90000077]))
    body = get_csv(client).text
    for needle in ("PRIVATE-NOTES-TEXT", "SECRETEFT", "Secret Module", "Zzyzx", "Secretname", "Pilot 90000001", "90000077"):
        assert needle not in body
    assert "Praxis" in body and "PvE Full" in body   # allowed fields do appear


def test_csv_response_headers(csv_seeded):
    r = get_csv(csv_seeded["client"])
    assert r.status_code == 200
    assert r.headers["content-type"].lower().replace(" ", "") == "text/csv;charset=utf-8"
    assert re.fullmatch(r'attachment;\s*filename="eve-ratting-history-\d{8}\.csv"', r.headers["content-disposition"])
    assert "no-store" in r.headers["cache-control"].lower()
    assert not r.content.startswith(b"\xef\xbb\xbf")   # no BOM
    assert "\r\n" in r.text                              # csv.writer default dialect


def test_csv_no_matches_is_header_only(csv_seeded):
    r = get_csv(csv_seeded["client"], q="no-such-thing-zzz")
    assert r.status_code == 200
    assert parse_csv(r.text) == [CSV_HEADER]


def test_csv_empty_account_is_header_only(isolated, monkeypatch):
    client = api_client(isolated)
    authenticate(isolated, monkeypatch, client, 90000001)
    r = get_csv(client)
    assert r.status_code == 200 and parse_csv(r.text) == [CSV_HEADER]


def test_csv_unauthenticated_is_401(isolated, monkeypatch):
    r = api_client(isolated).get(CSV_URL)
    assert r.status_code == 401
    # guard against a vacuous pass (middleware 401s any unknown /api path): the route must exist when logged in
    client = api_client(isolated)
    authenticate(isolated, monkeypatch, client, 90000001)
    ok = client.get(CSV_URL)
    assert ok.status_code == 200 and ok.headers["content-type"].lower().startswith("text/csv")


def test_csv_user_isolation_header_only_for_other_user(csv_seeded, monkeypatch):
    app = csv_seeded["app"]
    a = get_csv(csv_seeded["client"])
    assert len(parse_csv(a.text)) == 1 + 37
    client_b = api_client(app)
    authenticate(app, monkeypatch, client_b, 90000002)
    # B owns one private run so a leak in either direction is visible
    with app.db() as c:
        b_uid = c.execute("SELECT id FROM users ORDER BY id DESC LIMIT 1").fetchone()["id"]
    assert b_uid != 1
    insert_csv_run(app, ended=NOW - timedelta(hours=1), anomaly="B Only Site", user_id=b_uid, bounty=1)
    rows_b = csv_dicts(get_csv(client_b).text)
    assert [x["site"] for x in rows_b] == ["B Only Site"]
    # and A never sees B's run
    assert "B Only Site" not in get_csv(csv_seeded["client"]).text


def test_csv_user_with_no_runs_is_header_only_while_other_has_runs(csv_seeded, monkeypatch):
    app = csv_seeded["app"]
    client_b = api_client(app)
    authenticate(app, monkeypatch, client_b, 90000002)
    assert parse_csv(get_csv(client_b).text) == [CSV_HEADER]
    assert len(parse_csv(get_csv(csv_seeded["client"]).text)) == 1 + 37


def test_csv_malformed_participants_json_does_not_500(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    insert_csv_run(app, ended=NOW - timedelta(hours=1), participants="{not json", bounty=1_000_000)
    insert_csv_run(app, ended=NOW - timedelta(hours=2), participants="", bounty=2_000_000, ships_json="garbage")
    r = get_csv(client)
    assert r.status_code == 200
    assert len(parse_csv(r.text)) == 1 + 2


def test_csv_pure_writer_header_and_rows(isolated):
    app = isolated
    assert hasattr(app, "history_csv")
    assert parse_csv(app.history_csv([])) == [CSV_HEADER]
    r = mk(7, NOW, anomaly="=Evil", variant="V", system="J1", secs=3600, bounty=2_000_000,
           ships_json=ships(ship("Praxis", "Fit")))
    r.update({"session_id": None, "escalation_name": None, "escalation_status": "Sold", "escalation_sale_value": 1_000_000,
              "rare_spawn_type": None, "rare_spawn_value": 500_000, "notes": "SECRETNOTE"})
    out = app.history_csv([r])
    [row] = csv_dicts(out)
    assert row["run_id"] == "7" and row["site"] == "'=Evil"
    assert row["total_isk"] == "3500000" and row["isk_per_hour"] == "2000000"
    assert "SECRETNOTE" not in out


# ---------------------------------------------------------------------------
# BATCH_5 TDD RED (plan-spec-ux-trust-numbers): per-run loot/salvage columns in the CSV
# ---------------------------------------------------------------------------
def test_csv_header_has_loot_and_salvage_before_total(csv_seeded):
    r = get_csv(csv_seeded["client"])
    assert r.status_code == 200
    # BATCH_5: loot_value_isk/salvage_value_isk/total_isk keep their relative order; the four
    # new ess/share/income columns follow total_isk rather than sitting between them.
    assert parse_csv(r.text)[0][-7:-4] == ["loot_value_isk", "salvage_value_isk", "total_isk"]
    assert parse_csv(r.text)[0][-4:] == ["ess_share_isk", "session_loot_share_isk", "session_salvage_share_isk", "income_isk"]


def test_csv_row_total_includes_run_loot_and_salvage(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    rid = insert_csv_run(app, ended=datetime(2026, 3, 4, 12, 30, 0, tzinfo=timezone.utc), bounty=3_000_000,
                         esc_name="Hideaway", esc_status="Sold", esc_value=5_000_000,
                         rare_type="Rare Spawn", rare_value=2_000_000)
    with app.db() as c:
        c.execute("UPDATE runs SET loot_value=?,salvage_value=? WHERE id=?", (4_000_000, 1_500_000, rid))
    [row] = csv_dicts(get_csv(client).text)
    assert row["loot_value_isk"] == "4000000" and row["salvage_value_isk"] == "1500000"
    assert row["total_isk"] == "15500000"   # bounty + escalation + rare + loot + salvage


# ---------------------------------------------------------------------------
# BATCH_2 (plan-spec-dashboard-isk-chart-redesign-followup-1): run_sessions
# and summary.escalations / summary.escalation_rate on the /history route
# ---------------------------------------------------------------------------

def insert_session(app, *, started, ended, status="complete", user_id=1, loot=0, salvage=0):
    sql = "INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value) VALUES(?,?,?,?,?,?)"
    args = (user_id, iso(started), iso(ended), status, loot, salvage)
    with app.db() as c:
        if app.USE_POSTGRES:
            return c.execute(sql + " RETURNING id", args).fetchone()["id"]
        return c.execute(sql, args).lastrowid


def test_summary_escalation_rate_is_zero_with_no_runs(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    h = get_history(client)
    assert h["summary"]["escalations"] == 0
    assert h["summary"]["escalation_rate"] == 0
    assert h["run_sessions"] == {}


def test_summary_escalation_rate_counts_only_runs_with_an_escalation_name(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    insert_csv_run(app, ended=NOW - timedelta(hours=1), esc_name="Hideaway", esc_status="Sold", esc_value=1)
    insert_csv_run(app, ended=NOW - timedelta(hours=2))
    insert_csv_run(app, ended=NOW - timedelta(hours=3))
    h = get_history(client)
    assert h["summary"]["escalations"] == 1
    assert h["summary"]["escalation_rate"] == pytest.approx(100 / 3)


def test_run_sessions_omits_a_run_whose_session_is_still_open(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    sid = insert_session(app, started=NOW - timedelta(hours=1), ended=NOW - timedelta(minutes=30), status="active")
    insert_csv_run(app, ended=NOW - timedelta(minutes=40), session_id=sid)
    h = get_history(client)
    assert h["run_sessions"] == {}


def test_run_sessions_never_includes_another_users_session(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    other_uid = 9001
    with app.db() as c:
        c.execute("INSERT INTO users(id,created_at) VALUES(?,?) ON CONFLICT(id) DO NOTHING", (other_uid, int(time.time())))
    other_sid = insert_session(app, started=NOW - timedelta(hours=2), ended=NOW - timedelta(hours=1), user_id=other_uid)
    insert_csv_run(app, ended=NOW - timedelta(minutes=50), session_id=other_sid, user_id=other_uid)
    my_sid = insert_session(app, started=NOW - timedelta(hours=2), ended=NOW - timedelta(hours=1))
    insert_csv_run(app, ended=NOW - timedelta(minutes=40), session_id=my_sid)
    h = get_history(client)
    assert set(h["run_sessions"]) == {str(my_sid)}


def test_run_sessions_includes_a_session_outside_the_first_20(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    sids = []
    for i in range(25):
        sid = insert_session(app, started=NOW - timedelta(hours=i + 1), ended=NOW - timedelta(minutes=i + 1))
        insert_csv_run(app, ended=NOW - timedelta(minutes=i + 1), session_id=sid)
        sids.append(sid)
    h = get_history(client, days=30)
    assert h["session_total"] == 25
    assert len(h["sessions"]) == 20  # session_slice, page 1 of sessions_per_page=20
    oldest_sid = sids[-1]  # ended earliest -> last by ended_at DESC -> outside the 20-item session_slice
    assert oldest_sid not in [s["id"] for s in h["sessions"]]
    assert str(oldest_sid) in h["run_sessions"]  # but its run is on run_page 1, so it must still be present


# ---------------------------------------------------------------------------
# BATCH_5 (plan-spec-dashboard-isk-chart-redesign-followup-2): DESIGN.HISTORY
# ratting_isk_hr/income/income_parts/provisional/income_note, evening_sessions
# and evening_sites on run_sessions/sessions.
# ---------------------------------------------------------------------------

def test_income_note_no_session_when_run_has_no_session(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    insert_csv_run(app, ended=NOW - timedelta(minutes=30), bounty=1_000_000, session_id=None)
    h = get_history(client)
    run = h["runs"][0]
    assert run["income"] is not None
    assert run["income_note"] == "no session, ESS not included"
    assert run["provisional"] is True  # bounty itself is still unconfirmed by ESI


def test_income_note_open_when_session_still_active(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    sid = insert_session(app, started=NOW - timedelta(hours=1), ended=NOW, status="active")
    insert_csv_run(app, ended=NOW - timedelta(minutes=30), bounty=1_000_000, session_id=sid)
    h = get_history(client)
    run = h["runs"][0]
    assert run["income_note"] == "session still open, ESS missing"


def test_income_note_bad_end_when_session_end_is_in_the_future(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    sid = insert_session(app, started=NOW - timedelta(hours=1), ended=NOW + timedelta(hours=1))
    insert_csv_run(app, ended=NOW - timedelta(minutes=30), bounty=1_000_000, session_id=sid)
    h = get_history(client)
    run = h["runs"][0]
    assert run["income_note"] == "session end not valid, ESS not included"


def test_evening_sessions_and_sites_count_across_the_whole_account(isolated, monkeypatch):
    app = isolated
    client = api_client(app)
    authenticate(app, monkeypatch, client, 90000001)
    sid1 = insert_session(app, started=NOW - timedelta(hours=2), ended=NOW - timedelta(hours=1, minutes=30))
    sid2 = insert_session(app, started=NOW - timedelta(hours=1, minutes=20), ended=NOW - timedelta(minutes=50))
    insert_csv_run(app, ended=NOW - timedelta(hours=1, minutes=35), bounty=1_000_000, session_id=sid1)
    insert_csv_run(app, ended=NOW - timedelta(minutes=55), bounty=1_000_000, session_id=sid2)
    insert_csv_run(app, ended=NOW - timedelta(minutes=52), bounty=1_000_000, session_id=sid2)
    h = get_history(client)
    for sid in (sid1, sid2):
        rs = h["run_sessions"][str(sid)]
        assert rs["evening_sessions"] == 2
        assert rs["evening_sites"] == 3
