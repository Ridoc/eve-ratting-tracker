"""BATCH_3 (ux-trust-numbers-followup-1): both session endpoints reject bad money values and a wrong session_id.

NaN and the huge literals are sent as raw bodies (content=): httpx refuses nan in json=.
"""
import pytest
from test_run_loot import client, insert_row, isolated  # noqa: F401  (fixtures)

MIN = 1_000_000
HDR = {"Content-Type": "application/json"}


def open_session(app):
    return insert_row(app, "INSERT INTO sessions(user_id,started_at,status) VALUES(?,?,?)", (1, app.iso(app.utcnow()), "active"))


def ended_session(app):
    now = app.iso(app.utcnow())
    return insert_row(app, "INSERT INTO sessions(user_id,started_at,ended_at,status,loot_value,salvage_value,notes) VALUES(?,?,?,?,?,?,?)",
                      (1, now, now, "complete", 1.0, 2.0, "old"))


def state(app, sid):
    with app.db() as c:
        r = c.execute("SELECT status,loot_value,salvage_value,notes FROM sessions WHERE id=?", (sid,)).fetchone()
    return (r["status"], float(r["loot_value"] or 0), float(r["salvage_value"] or 0), r["notes"] or "")


def end(client, raw):
    return client.post("/api/session/end", content=raw, headers=HDR)


def edit(client, sid, raw):
    return client.post(f"/api/session/{sid}", content=raw, headers=HDR)


BAD_NUMBERS = ["NaN", "Infinity", "-Infinity", "1e999", "-1e999", '"1e999"', '"abc"', "1e16", "10000000000000001", "9" * 400, "[1]", '{"a":1}']
BAD_BODIES = [b"not json", b"[1,2]", b'"text"', b"123", b"[" * 200000]


@pytest.mark.parametrize("bad", BAD_NUMBERS)
@pytest.mark.parametrize("key", ["loot_value", "salvage_value"])
def test_end_rejects_bad_values_and_stays_open(isolated, client, key, bad):
    sid = open_session(isolated)
    r = end(client, '{"%s": %s}' % (key, bad))
    assert r.status_code == 400, (key, bad, r.text)
    assert r.json()["ok"] is False and r.json()["error"]
    assert state(isolated, sid) == ("active", 0.0, 0.0, "")


@pytest.mark.parametrize("bad", BAD_NUMBERS)
@pytest.mark.parametrize("key", ["loot_value", "salvage_value"])
def test_edit_rejects_bad_values_and_changes_nothing(isolated, client, key, bad):
    sid = ended_session(isolated)
    r = edit(client, sid, '{"%s": %s}' % (key, bad))
    assert r.status_code == 400, (key, bad, r.text)
    assert state(isolated, sid) == ("complete", 1.0, 2.0, "old")


@pytest.mark.parametrize("raw", BAD_BODIES)
def test_malformed_bodies_are_400_not_500(isolated, client, raw):
    sid = open_session(isolated)
    assert end(client, raw).status_code == 400
    assert state(isolated, sid)[0] == "active"
    done = ended_session(isolated)
    assert edit(client, done, raw).status_code == 400
    assert state(isolated, done) == ("complete", 1.0, 2.0, "old")


@pytest.mark.parametrize("notes", ["1", "[1]", '{"a":1}', "true", '"\\ud800"', '"a\\u0000b"', '"%s"' % ("x" * 2001)])
def test_notes_that_are_not_text_are_400(isolated, client, notes):
    sid = open_session(isolated)
    assert end(client, '{"notes": %s}' % notes).status_code == 400
    assert state(isolated, sid)[0] == "active"
    done = ended_session(isolated)
    assert edit(client, done, '{"notes": %s}' % notes).status_code == 400


def test_values_at_the_cap_and_defaults_still_work(isolated, client):
    sid = open_session(isolated)
    r = end(client, '{"loot_value": 1e15, "salvage_value": 0, "notes": null}')
    assert r.status_code == 200
    assert state(isolated, sid) == ("complete", 1e15, 0.0, "")
    sid2 = open_session(isolated)
    assert end(client, "{}").status_code == 200
    assert state(isolated, sid2) == ("complete", 0.0, 0.0, "")
    sid3 = open_session(isolated)
    assert end(client, '{"loot_value": -5, "salvage_value": "7", "notes": "  hi  "}').status_code == 200
    assert state(isolated, sid3) == ("complete", 0.0, 7.0, "hi")
    done = ended_session(isolated)
    assert edit(client, done, '{"loot_value": 3, "salvage_value": -1, "notes": null}').status_code == 200
    assert state(isolated, done) == ("complete", 3.0, 0.0, "")


def test_session_id_checks_on_end(isolated, client):
    older = open_session(isolated)
    newest = open_session(isolated)
    r = end(client, '{"session_id": %d, "loot_value": 5}' % older)
    assert r.status_code == 409 and "no longer open" in r.json()["error"]
    assert state(isolated, older)[0] == "active" and state(isolated, newest)[0] == "active"
    assert end(client, '{"session_id": 999999}').status_code == 409
    assert end(client, '{"session_id": "5"}').status_code == 400
    assert end(client, '{"session_id": 1.5}').status_code == 400
    assert end(client, '{"session_id": [1]}').status_code == 400
    assert end(client, '{"session_id": true}').status_code == 400
    assert end(client, '{"session_id": %d, "loot_value": 5}' % newest).status_code == 200
    assert state(isolated, newest) == ("complete", 5.0, 0.0, "")
    assert state(isolated, older)[0] == "active"
    # session_id null and a missing key both mean "the open session", as before
    assert end(client, '{"session_id": null}').status_code == 200
    assert state(isolated, older)[0] == "complete"


def test_invalid_values_win_over_other_errors(isolated, client):
    # no open session at all: still 400 for a bad body (validation first, as on /bonus)
    assert end(client, '{"loot_value": 1e999}').status_code == 400
    assert end(client, "{}").status_code == 404


def test_huge_session_id_in_path_is_404_not_500(isolated, client):
    big = "9" * 30
    assert client.get(f"/api/session/{big}").status_code == 404
    assert edit(client, big, "{}").status_code == 404
