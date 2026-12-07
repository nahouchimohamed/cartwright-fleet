import pytest

from api_helpers import running_api
from cartwright.api.auth import KeyBook, hash_key
from cartwright.store import SqliteStore

TRANSPORT = {"kind": "TRANSPORT", "pickup": "x2y0", "dropoff": "x4y0"}


@pytest.fixture
def store():
    return SqliteStore()


def secured(wh, store, *, clock=None):
    options = {"dev": False, "store": store}
    if clock is not None:
        options["clock"] = clock
    return running_api(wh, **options)


def make_key(store, scopes, *, name="ops", now_s=0.0, **kwargs):
    return KeyBook(store).create(name, scopes, now_s=now_s, **kwargs)[1]


def bearer(key):
    return {"X-API-Key": key}


def test_requests_without_a_key_are_refused(corridor_wh, store):
    with secured(corridor_wh, store) as (client, _, _):
        response = client.get("/v1/tasks")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "ApiKey"
    assert response.json()["error"]["code"] == "unauthorized"
    assert "X-API-Key" in response.json()["error"]["message"]


def test_an_unknown_key_is_refused(corridor_wh, store):
    with secured(corridor_wh, store) as (client, _, _):
        response = client.get("/v1/tasks", headers=bearer("ck_not-a-real-key"))
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "the API key is not valid"


def test_health_checks_need_no_key(corridor_wh, store):
    with secured(corridor_wh, store) as (client, _, _):
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 200


def test_a_read_key_reads_but_cannot_change_anything(corridor_wh, store):
    key = make_key(store, ["read"])
    with secured(corridor_wh, store) as (client, fleet, _):
        assert client.get("/v1/tasks", headers=bearer(key)).status_code == 200
        assert client.get("/v1/map", headers=bearer(key)).status_code == 200
        denied = client.post("/v1/tasks", json=TRANSPORT, headers=bearer(key))
        assert not fleet.manager.tasks()
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "forbidden"
    assert '"dispatch"' in denied.json()["error"]["message"]


def test_a_dispatch_key_manages_tasks(corridor_wh, store):
    key = make_key(store, ["dispatch"])
    with secured(corridor_wh, store) as (client, _, _):
        created = client.post("/v1/tasks", json=TRANSPORT, headers=bearer(key))
        patched = client.patch("/v1/tasks/t-00001", json={"priority": 1}, headers=bearer(key))
        cancelled = client.post("/v1/tasks/t-00001/cancel", headers=bearer(key))
        read = client.get("/v1/tasks/t-00001", headers=bearer(key))
    assert [r.status_code for r in (created, patched, cancelled, read)] == [201, 200, 200, 200]


def test_scopes_are_checked_on_every_changing_endpoint(corridor_wh, store):
    key = make_key(store, ["read"])
    with secured(corridor_wh, store) as (client, _, _):
        admin = make_key(store, ["admin"], name="root")
        client.post("/v1/tasks", json=TRANSPORT, headers=bearer(admin))
        attempts = [
            client.patch("/v1/tasks/t-00001", json={"priority": 1}, headers=bearer(key)),
            client.post("/v1/tasks/t-00001/cancel", headers=bearer(key)),
            client.post("/v1/tasks/t-00001/confirm", headers=bearer(key)),
            client.post("/v1/robots/amr-1/quarantine", headers=bearer(key)),
            client.post("/v1/robots/amr-1/release-quarantine", headers=bearer(key)),
        ]
    assert [r.status_code for r in attempts] == [403] * 5


def test_an_admin_key_can_do_everything_below_it(corridor_wh, store):
    key = make_key(store, ["admin"])
    with secured(corridor_wh, store) as (client, _, _):
        assert client.post("/v1/tasks", json=TRANSPORT, headers=bearer(key)).status_code == 201
        assert client.get("/v1/tasks", headers=bearer(key)).status_code == 200


def test_whoami_describes_the_key(corridor_wh, store):
    key = make_key(store, ["read", "dispatch"], name="picking-screen")
    with secured(corridor_wh, store) as (client, _, _):
        body = client.get("/v1/whoami", headers=bearer(key)).json()
    assert body == {"name": "picking-screen", "scopes": ["dispatch", "read"], "prefix": key[:8]}


def test_a_revoked_key_stops_working(corridor_wh, store):
    book = KeyBook(store)
    created, key = book.create("old", ["read"], now_s=0.0)
    with secured(corridor_wh, store) as (client, _, _):
        assert client.get("/v1/tasks", headers=bearer(key)).status_code == 200
        assert book.revoke(created.id, now_s=5.0) is True
        assert client.get("/v1/tasks", headers=bearer(key)).status_code == 401
    assert book.revoke(created.id, now_s=6.0) is False


def test_an_expired_key_stops_working(corridor_wh, store):
    now = [1000.0]
    key = make_key(store, ["read"], now_s=1000.0, expires_at=1060.0)
    with secured(corridor_wh, store, clock=lambda: now[0]) as (client, _, _):
        assert client.get("/v1/tasks", headers=bearer(key)).status_code == 200
        now[0] = 1060.0
        assert client.get("/v1/tasks", headers=bearer(key)).status_code == 401


def test_dev_mode_lets_everything_through(corridor_wh, store):
    with running_api(corridor_wh, dev=True, store=store) as (client, _, _):
        assert client.post("/v1/tasks", json=TRANSPORT).status_code == 201
        assert client.get("/v1/whoami").json()["name"] == "dev"


def test_without_a_store_no_key_can_be_checked(corridor_wh):
    with running_api(corridor_wh, dev=False) as (client, _, _):
        response = client.get("/v1/tasks", headers=bearer("ck_anything"))
    assert response.status_code == 401


def test_only_the_hash_of_a_key_is_stored(store):
    created, key = KeyBook(store).create("ops", ["admin"], now_s=3.0)
    (row,) = store.api_keys()
    assert row.key_hash == hash_key(key) and len(row.key_hash) == 64
    assert row.prefix == key[:8] == created.prefix
    dump = [str(tuple(r)) for r in store._conn.execute("SELECT * FROM api_keys")]
    assert key not in " ".join(dump)


def test_keys_that_share_a_prefix_are_told_apart(store):
    book = KeyBook(store)
    store.add_api_key(
        prefix="ck_same1",
        key_hash=hash_key("ck_same1-a"),
        name="a",
        scopes=["read"],
        created_at=0.0,
    )
    store.add_api_key(
        prefix="ck_same1",
        key_hash=hash_key("ck_same1-b"),
        name="b",
        scopes=["admin"],
        created_at=0.0,
    )
    assert book.verify("ck_same1-b", 1.0).name == "b"
    assert book.verify("ck_same1-a", 1.0).name == "a"
    assert book.verify("ck_same1-c", 1.0) is None


def test_keys_are_unique_and_listed_in_order(store):
    book = KeyBook(store)
    first, one = book.create("first", ["read"], now_s=1.0)
    second, two = book.create("second", ["admin"], now_s=2.0)
    assert one != two and one.startswith("ck_")
    assert [k.name for k in book.list()] == ["first", "second"]
    assert (first.created_at, second.created_at) == (1.0, 2.0)


def test_scopes_are_validated_when_a_key_is_made(store):
    book = KeyBook(store)
    with pytest.raises(ValueError, match="unknown scope 'root'"):
        book.create("bad", ["root"], now_s=0.0)
    with pytest.raises(ValueError, match="at least one scope"):
        book.create("bad", [], now_s=0.0)
    assert store.api_keys() == []
