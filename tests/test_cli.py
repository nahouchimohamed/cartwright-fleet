import time

import pytest
from fastapi.testclient import TestClient

import cartwright.cli as cli
from cartwright.api.auth import KeyBook
from cartwright.cli import main
from cartwright.store import SqliteStore

MAPS = cli.Path(__file__).resolve().parent.parent / "maps"
DEMO = str(MAPS / "demo-dc.yaml")


def run(capsys, *argv):
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture
def served(monkeypatch):
    """Replaces the blocking server with a recorder."""
    calls = []

    def fake(app, host, port):
        calls.append((app, host, port))
        return 0

    monkeypatch.setattr(cli, "run_server", fake)
    return calls


# -- map-check --------------------------------------------------------------------------------


def test_map_check_describes_the_layout(capsys):
    code, out, _ = run(capsys, "map-check", DEMO)
    assert code == 0
    assert out.splitlines() == [
        "demo-dc: 26x15 cells of 1 m",
        "  214 nodes, 289 edges, 15 one-way rules, 0 blocked cells",
        "  stations: 4 charger, 6 standby, 2 dock, 4 pick_bay",
        "  zones: 12, 0 with a capacity, 12 no_stop",
        "ok",
    ]


def test_map_check_counts_the_zones(capsys, tmp_path):
    zoned = tmp_path / "zoned.yaml"
    zoned.write_text(
        "name: zoned\ngrid: ['....', '....']\nzones:\n"
        "  - {name: gate, rect: [1, 0, 2, 1], capacity: 1}\n"
        "  - {name: bay, rect: [0, 0, 0, 1], no_stop: true}\n",
        encoding="utf-8",
    )
    code, out, _ = run(capsys, "map-check", str(zoned))
    assert code == 0
    assert "  zones: 2, 1 with a capacity, 1 no_stop" in out.splitlines()


def test_map_check_finds_a_bundled_map_by_name(capsys, monkeypatch):
    monkeypatch.setattr("cartwright.server.BUNDLED_MAPS", (MAPS,))
    code, out, _ = run(capsys, "map-check", "corridor")
    assert code == 0 and out.startswith("corridor: 7x2 cells")


def test_map_check_can_write_the_svg(capsys, tmp_path):
    target = tmp_path / "layout.svg"
    code, out, _ = run(capsys, "map-check", DEMO, "--svg", str(target))
    assert code == 0 and f"layout written to {target}" in out
    assert target.read_text(encoding="utf-8").startswith("<svg")


def test_map_check_lists_every_problem(capsys, tmp_path):
    broken = tmp_path / "broken.yaml"
    broken.write_text(
        "name: broken\ngrid: ['..#.', '....']\nstations:\n"
        "  - {name: a, kind: dock, at: [0, 0]}\n  - {name: a, kind: robot_hat, at: [9, 9]}\n",
        encoding="utf-8",
    )
    code, out, err = run(capsys, "map-check", str(broken))
    assert code == 1 and out == ""
    assert "duplicate station name 'a'" in err
    assert "unknown kind 'robot_hat'" in err


def test_map_check_names_the_map_it_could_not_find(capsys):
    code, _, err = run(capsys, "map-check", "no-such-map")
    assert code == 1
    assert err == "cartwright: no map file or bundled map named 'no-such-map'\n"


# -- keys -------------------------------------------------------------------------------------


def make_key(capsys, db, *extra):
    code, out, err = run(capsys, "keys", "create", "--db", str(db), "--name", "wms", *extra)
    assert code == 0, err
    return out.strip(), err


def test_a_key_is_printed_once_and_works(capsys, tmp_path):
    db = tmp_path / "cw.db"
    key, note = make_key(capsys, db, "--scopes", "dispatch,read")
    assert key.startswith("ck_") and key not in note
    assert "only time" in note
    store = SqliteStore(db)
    found = KeyBook(store).verify(key, time.time())
    assert found is not None and found.name == "wms"
    assert found.scopes == {"dispatch", "read"}


def test_a_key_can_expire(capsys, tmp_path):
    db = tmp_path / "cw.db"
    key, _ = make_key(capsys, db, "--expires-in-days", "2")
    book = KeyBook(SqliteStore(db))
    assert book.verify(key, time.time()) is not None
    assert book.verify(key, time.time() + 3 * 86400) is None


def test_the_list_never_shows_a_key(capsys, tmp_path):
    db = tmp_path / "cw.db"
    first, _ = make_key(capsys, db)
    code, out, _ = run(capsys, "keys", "list", "--db", str(db))
    assert code == 0 and first not in out
    rows = out.splitlines()
    assert rows[0].split() == ["id", "prefix", "name", "scopes", "status"]
    assert rows[1].split() == ["1", first[:8], "wms", "read", "active"]


def test_an_empty_list_says_how_to_make_a_key(capsys, tmp_path):
    code, out, _ = run(capsys, "keys", "list", "--db", str(tmp_path / "cw.db"))
    assert code == 0 and "cartwright keys create" in out


def test_a_revoked_key_stops_working(capsys, tmp_path):
    db = tmp_path / "cw.db"
    key, _ = make_key(capsys, db)
    assert run(capsys, "keys", "revoke", "--db", str(db), "1")[:2] == (0, "key 1 revoked\n")
    assert KeyBook(SqliteStore(db)).verify(key, time.time()) is None
    assert "revoked" in run(capsys, "keys", "list", "--db", str(db))[1]
    code, _, err = run(capsys, "keys", "revoke", "--db", str(db), "1")
    assert code == 2 and "there is no active key 1" in err


def test_an_unknown_scope_is_a_usage_error(capsys, tmp_path):
    code, _, err = run(
        capsys, "keys", "create", "--db", str(tmp_path / "cw.db"), "--name", "x", "--scopes", "root"
    )
    assert code == 2 and "unknown scope 'root'" in err


# -- serve and sim ----------------------------------------------------------------------------


def test_serve_builds_the_app_from_the_flags(capsys, served, tmp_path, monkeypatch):
    monkeypatch.setenv("CARTWRIGHT_ROBOT_TOKEN", "robot-secret")
    db = tmp_path / "cw.db"
    code, _, _ = run(
        capsys, "serve", "--map", DEMO, "--db", str(db), "--host", "0.0.0.0", "--port", "9100"
    )
    assert code == 0
    ((app, host, port),) = served
    assert (host, port) == ("0.0.0.0", 9100)
    service = app.state.service
    assert service.store.path == str(db) and service.dev is False
    assert service.robot_token == "robot-secret"
    assert len(service.manager.wh.nodes) == 214


def test_serve_reads_the_map_from_the_settings_file(capsys, served, tmp_path):
    config = tmp_path / "cartwright.yaml"
    config.write_text(
        f"server:\n  map: {DEMO!r}\n  port: 9300\nstore:\n  path: {str(tmp_path / 'a.db')!r}\n",
        encoding="utf-8",
    )
    assert run(capsys, "serve", "--config", str(config))[0] == 0
    ((app, _, port),) = served
    assert port == 9300 and app.state.service.manager.wh.name == "demo-dc"


def test_dev_turns_authentication_off(capsys, served, tmp_path):
    assert run(capsys, "serve", "--map", DEMO, "--db", str(tmp_path / "cw.db"), "--dev")[0] == 0
    ((app, _, _),) = served
    with TestClient(app) as client:
        assert client.get("/v1/tasks").status_code == 200


def test_without_dev_the_api_wants_a_key(capsys, served, tmp_path):
    assert run(capsys, "serve", "--map", DEMO, "--db", str(tmp_path / "cw.db"))[0] == 0
    ((app, _, _),) = served
    with TestClient(app) as client:
        assert client.get("/v1/tasks").status_code == 401
        assert client.get("/healthz").status_code == 200


def test_serve_needs_a_map(capsys, served):
    code, _, err = run(capsys, "serve")
    assert code == 2 and "no map" in err and served == []


def test_serve_reports_a_bad_settings_file(capsys, served, tmp_path):
    config = tmp_path / "cartwright.yaml"
    config.write_text("traffic:\n  lookahead: 0\nwms:\n  webhook_url: https://wms/h\n", "utf-8")
    code, _, err = run(capsys, "serve", "--map", DEMO, "--config", str(config))
    assert code == 1 and served == []
    assert "traffic.lookahead" in err and "needs a secret" in err


def test_sim_runs_in_memory_with_simulated_robots(capsys, served):
    code, _, _ = run(
        capsys, "sim", "--map", DEMO, "--robots", "3", "--backlog", "5", "--tick-s", "0.25"
    )
    assert code == 0
    ((app, host, port),) = served
    service = app.state.service
    assert (host, port) == ("127.0.0.1", 8000)
    assert service.store.path == ":memory:" and service.dev is True
    assert service.manager.settings.fleet.tick_s == 0.25
    assert len(service.step_hooks) == 1
    assert len(service.step_hooks[0].__self__.hub.robots) == 3


def test_sim_wants_enough_standby_stations(capsys, served):
    with pytest.raises(ValueError, match="6 standby stations for 9 robots"):
        run(capsys, "sim", "--map", DEMO, "--robots", "9")
