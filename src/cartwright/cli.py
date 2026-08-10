"""Command line: ``serve``, ``sim``, ``bench``, ``map-check`` and ``keys``.

Exit codes: 0 done, 1 the work failed (a bad config or map, for example), 2 the command was used
wrongly.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from fastapi import FastAPI

from cartwright import __version__
from cartwright.api.auth import SCOPES, InvalidScope, KeyBook
from cartwright.config import ConfigError, Settings, load_settings
from cartwright.logging import configure_logging
from cartwright.map import MapError, Warehouse
from cartwright.map.render import render_svg
from cartwright.server import MapNotFound, build_app, load_map
from cartwright.sim import Scenario, SimOptions, run_scenario
from cartwright.store import SqliteStore

ROBOT_TOKEN_ENV = "CARTWRIGHT_ROBOT_TOKEN"
STRATEGIES = ("hungarian", "greedy", "auction")


class UsageError(Exception):
    """The command was used wrongly. Shown without a traceback and ends with exit code 2."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cartwright", description="Fleet manager for pick-assist AMRs."
    )
    parser.add_argument("--version", action="version", version=f"cartwright {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    def common(sub: argparse.ArgumentParser, *, db: bool = True) -> None:
        sub.add_argument("--config", metavar="FILE", help="settings file (YAML)")
        if db:
            sub.add_argument("--db", metavar="PATH", help="SQLite file, overrides store.path")

    def network(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--host", help="address to listen on, overrides server.host")
        sub.add_argument("--port", type=int, help="port to listen on, overrides server.port")

    serve = commands.add_parser("serve", help="run the fleet manager and its API")
    common(serve)
    network(serve)
    serve.add_argument("--map", metavar="FILE|NAME", help="warehouse map, overrides server.map")
    serve.add_argument(
        "--dev", action="store_true", help="turn authentication off (never on a shared network)"
    )
    serve.set_defaults(handler=cmd_serve)

    sim = commands.add_parser("sim", help="run the service with simulated robots and demand")
    common(sim)
    network(sim)
    sim.add_argument("--map", metavar="FILE|NAME", default="demo-dc", help="default: demo-dc")
    sim.add_argument("--robots", type=int, default=6, help="robots to simulate (default 6)")
    sim.add_argument("--backlog", type=int, default=12, help="open tasks to keep (default 12)")
    sim.add_argument("--seed", type=int, default=1)
    sim.add_argument("--tick-s", type=float, metavar="SECONDS", help="seconds per tick")
    sim.add_argument(
        "--no-picker", action="store_true", help="leave picks waiting for a confirmation"
    )
    sim.set_defaults(handler=cmd_sim)

    bench = commands.add_parser("bench", help="run a simulated workload and print the results")
    bench.add_argument("--config", metavar="FILE", help="settings file (YAML)")
    bench.add_argument("--map", metavar="FILE|NAME", default="demo-dc", help="default: demo-dc")
    bench.add_argument("--robots", type=int, default=12, help="default 12")
    bench.add_argument("--tasks", type=int, default=300, help="default 300")
    bench.add_argument("--seed", type=int, default=1)
    bench.add_argument(
        "--strategy",
        choices=(*STRATEGIES, "all"),
        default="hungarian",
        help="allocation strategy, or all to compare them",
    )
    bench.add_argument("--max-ticks", type=int, default=20_000, help="stop here (default 20000)")
    bench.set_defaults(handler=cmd_bench)

    check = commands.add_parser("map-check", help="validate a warehouse map and describe it")
    check.add_argument("map", metavar="FILE|NAME")
    check.add_argument("--svg", metavar="FILE", help="also write the layout as an SVG file")
    check.set_defaults(handler=cmd_map_check)

    keys = commands.add_parser("keys", help="manage API keys")
    keys_actions = keys.add_subparsers(dest="action", required=True, metavar="action")
    create = keys_actions.add_parser("create", help="make a key and print it once")
    common(create)
    create.add_argument("--name", required=True, help="who the key is for")
    create.add_argument(
        "--scopes",
        default="read",
        help=f"comma separated, from {', '.join(SCOPES)} (default read)",
    )
    create.add_argument("--expires-in-days", type=float, metavar="DAYS")
    listing = keys_actions.add_parser("list", help="show the keys that exist")
    common(listing)
    revoke = keys_actions.add_parser("revoke", help="stop a key from working")
    common(revoke)
    revoke.add_argument("id", type=int)
    keys.set_defaults(handler=cmd_keys)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except UsageError as exc:
        print(f"cartwright: {exc}", file=sys.stderr)
        return 2
    except (ConfigError, MapError) as exc:
        for problem in getattr(exc, "errors", [str(exc)]):
            print(f"cartwright: {problem}", file=sys.stderr)
        return 1
    except MapNotFound as exc:
        print(f"cartwright: {exc}", file=sys.stderr)
        return 1


# -- serve and sim ----------------------------------------------------------------------------


def _with(settings: Settings, **sections: dict[str, object]) -> Settings:
    """``settings`` with some keys of some sections replaced; the result is validated again."""
    data = settings.model_dump()
    for name, values in sections.items():
        data[name].update(values)
    return Settings.model_validate(data)


def _settings(args: argparse.Namespace) -> Settings:
    """The settings file and environment, then what was given on the command line."""
    settings = load_settings(args.config)
    server = {
        key: value for key in ("host", "port") if (value := getattr(args, key, None)) is not None
    }
    store = {"path": args.db} if getattr(args, "db", None) else {}
    return _with(settings, server=server, store=store)


def run_server(app: FastAPI, host: str, port: int) -> int:
    """Serve until interrupted, then close the store."""
    import uvicorn

    try:
        uvicorn.run(app, host=host, port=port, log_config=None, access_log=False)
    finally:
        store = app.state.service.store
        if store is not None:
            store.close()
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    settings = _settings(args)
    spec = args.map or settings.server.map
    if not spec:
        raise UsageError("no map: pass --map or set server.map in the settings file")
    configure_logging(settings.log.level, settings.log.format)
    wh = load_map(spec)
    app = build_app(settings, wh, dev=args.dev, robot_token=os.environ.get(ROBOT_TOKEN_ENV))
    return run_server(app, settings.server.host, settings.server.port)


def cmd_sim(args: argparse.Namespace) -> int:
    settings = _settings(args)
    if args.db is None:
        settings = _with(settings, store={"path": ":memory:"})
    if args.tick_s is not None:
        settings = _with(settings, fleet={"tick_s": args.tick_s})
    configure_logging(settings.log.level, settings.log.format)
    wh = load_map(args.map)
    options = SimOptions(
        robots=args.robots, backlog=args.backlog, seed=args.seed, picker=not args.no_picker
    )
    app = build_app(settings, wh, dev=True, simulate=options)
    return run_server(app, settings.server.host, settings.server.port)


# -- bench ------------------------------------------------------------------------------------


def cmd_bench(args: argparse.Namespace) -> int:
    """Prints the results as JSON. Exits with 1 when a run left work undone."""
    settings = load_settings(args.config)
    wh = load_map(args.map)
    names = STRATEGIES if args.strategy == "all" else (args.strategy,)
    results = {}
    for name in names:
        scenario = Scenario(
            robots=args.robots,
            tasks=args.tasks,
            seed=args.seed,
            strategy=name,
            max_ticks=args.max_ticks,
        )
        results[name] = run_scenario(wh, scenario, settings)
    document = (
        results[names[0]].to_dict()
        if len(names) == 1
        else {name: result.to_dict() for name, result in results.items()}
    )
    print(json.dumps(document, indent=2))
    unfinished = [name for name, r in results.items() if r.completed < r.tasks]
    for name in unfinished:
        print(
            f"cartwright: {name} left work undone after {results[name].ticks} ticks",
            file=sys.stderr,
        )
    return 1 if unfinished else 0


# -- map-check --------------------------------------------------------------------------------


def describe(wh: Warehouse) -> list[str]:
    edges = sum(len(wh.neighbors(node)) for node in wh.nodes)
    kinds = ", ".join(
        f"{len(wh.stations_of(kind))} {kind}"
        for kind in ("charger", "standby", "dock", "pick_bay")
        if wh.stations_of(kind)
    )
    lines = [
        f"{wh.name}: {wh.width}x{wh.height} cells of {wh.cell_size_m:g} m",
        f"  {len(wh.nodes)} nodes, {edges} edges, {len(wh.one_way)} one-way rules,"
        f" {len(wh.blocked)} blocked cells",
        f"  stations: {kinds or 'none'}",
    ]
    if wh.zones:
        limited = sum(zone.capacity is not None for zone in wh.zones)
        sealed = sum(zone.no_stop for zone in wh.zones)
        lines.append(f"  zones: {len(wh.zones)}, {limited} with a capacity, {sealed} no_stop")
    return lines


def cmd_map_check(args: argparse.Namespace) -> int:
    wh = load_map(args.map)
    print("\n".join(describe(wh)))
    if args.svg:
        Path(args.svg).write_text(render_svg(wh, title=wh.name), encoding="utf-8")
        print(f"  layout written to {args.svg}")
    cut_off = wh.cut_off()
    if cut_off:
        shown = ", ".join(cut_off[:8]) + (", ..." if len(cut_off) > 8 else "")
        raise MapError([f"{len(cut_off)} cells are cut off from the rest of the map: {shown}"])
    print("ok")
    return 0


# -- keys -------------------------------------------------------------------------------------


def cmd_keys(args: argparse.Namespace) -> int:
    settings = _settings(args)
    store = SqliteStore(settings.store.path)
    try:
        return _KEY_ACTIONS[args.action](KeyBook(store), args)
    finally:
        store.close()


def _create_key(book: KeyBook, args: argparse.Namespace) -> int:
    now = time.time()
    expires = now + args.expires_in_days * 86400 if args.expires_in_days else None
    scopes = [scope.strip() for scope in args.scopes.split(",") if scope.strip()]
    try:
        key, plain = book.create(args.name, scopes, now_s=now, expires_at=expires)
    except InvalidScope as exc:
        raise UsageError(str(exc)) from exc
    print(plain)
    print(
        f"key {key.id} for {key.name} ({', '.join(sorted(key.scopes))}); this is the only time"
        " the key is shown",
        file=sys.stderr,
    )
    return 0


def _list_keys(book: KeyBook, args: argparse.Namespace) -> int:
    keys = book.list()
    if not keys:
        print("no keys yet; make one with: cartwright keys create --name NAME --scopes dispatch")
        return 0
    print(f"{'id':>3}  {'prefix':<8}  {'name':<20}  {'scopes':<24}  status")
    now = time.time()
    for key in keys:
        status = "revoked" if key.revoked_at else "expired" if not key.usable(now) else "active"
        scopes = ",".join(sorted(key.scopes))
        print(f"{key.id:>3}  {key.prefix:<8}  {key.name:<20}  {scopes:<24}  {status}")
    return 0


def _revoke_key(book: KeyBook, args: argparse.Namespace) -> int:
    if not book.revoke(args.id, time.time()):
        raise UsageError(f"there is no active key {args.id}")
    print(f"key {args.id} revoked")
    return 0


_KEY_ACTIONS: dict[str, Callable[[KeyBook, argparse.Namespace], int]] = {
    "create": _create_key,
    "list": _list_keys,
    "revoke": _revoke_key,
}

if __name__ == "__main__":
    raise SystemExit(main())
