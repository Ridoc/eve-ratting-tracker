"""BATCH_13: the bonus endpoint normalizes what a retired browser script used to rewrite."""
import pytest
from test_run_loot import client, isolated, post_bonus, seed_run  # noqa: F401  (fixtures)

MIN = 1_000_000


def row(app, rid):
    with app.db() as c:
        r = c.execute(
            "SELECT escalation_name,escalation_status,escalation_sale_value,rare_spawn_type,rare_spawn_name,rare_spawn_value FROM runs WHERE id=?",
            (rid,),
        ).fetchone()
    cols = ("escalation_name", "escalation_status", "escalation_sale_value", "rare_spawn_type", "rare_spawn_name", "rare_spawn_value")
    return tuple(r[k] for k in cols)


def test_empty_escalation_name_clears_status_and_value(isolated, client):
    rid = seed_run(isolated, None)
    post_bonus(client, rid, {"escalation_name": "", "escalation_status": "Sold", "escalation_sale_value": 5 * MIN})
    name, status, value, *_ = row(isolated, rid)
    assert not name and status == "" and value == 0


def test_escalation_value_kept_only_for_realized_status(isolated, client):
    rid = seed_run(isolated, None)
    post_bonus(client, rid, {"escalation_name": "Fort", "escalation_status": "Pending", "escalation_sale_value": 5 * MIN})
    assert row(isolated, rid)[2] == 0
    post_bonus(client, rid, {"escalation_name": "Fort", "escalation_status": "Sold", "escalation_sale_value": 5 * MIN})
    assert row(isolated, rid)[2] == 5 * MIN
    post_bonus(client, rid, {"escalation_name": "Fort", "escalation_status": "Ran Myself", "escalation_sale_value": 2 * MIN})
    assert row(isolated, rid)[2] == 2 * MIN


def test_no_rare_type_clears_rare_name_and_value(isolated, client):
    rid = seed_run(isolated, None)
    post_bonus(client, rid, {"rare_spawn_type": "", "rare_spawn_name": "Ghost", "rare_spawn_value": 7 * MIN})
    _, _, _, rtype, rname, rvalue = row(isolated, rid)
    assert not rtype and not rname and rvalue == 0


def test_rare_type_keeps_name_and_value(isolated, client):
    rid = seed_run(isolated, None)
    post_bonus(client, rid, {"rare_spawn_type": "Commander", "rare_spawn_name": " Ghost ", "rare_spawn_value": 7 * MIN})
    _, _, _, rtype, rname, rvalue = row(isolated, rid)
    assert (rtype, rname, rvalue) == ("Commander", "Ghost", 7 * MIN)


@pytest.mark.parametrize("key", ["escalation_sale_value", "rare_spawn_value"])
@pytest.mark.parametrize("bad", ["1e999", 1e16])
def test_unbounded_values_rejected(isolated, client, key, bad):
    rid = seed_run(isolated, None)
    body = {"escalation_name": "Fort", "escalation_status": "Sold", "rare_spawn_type": "Commander", key: bad}
    r = client.post(f"/api/run/{rid}/bonus", json=body)
    assert r.status_code == 400


def test_oversized_or_malformed_input_is_a_400_not_a_500(isolated, client):
    rid = seed_run(isolated, None)
    for body in ({"rare_spawn_type": "Commander", "rare_spawn_name": "x" * 121},
                 {"notes": "n" * 2001},
                 {"escalation_name": ["Fort"]},
                 {"rare_spawn_type": "Commander", "rare_spawn_value": "abc"},
                 {"rare_spawn_type": "Commander", "rare_spawn_value": [1]}):
        assert client.post(f"/api/run/{rid}/bonus", json=body).status_code == 400, body
    assert client.post(f"/api/run/{rid}/bonus", content=b"not json", headers={"Content-Type": "application/json"}).status_code == 400
