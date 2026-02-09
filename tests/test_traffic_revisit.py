"""Routes that pass through the same node twice, as a detour or a reversal does."""

from cartwright.traffic import TrafficController


def test_a_new_route_keeps_locks_the_kept_prefix_still_needs(corridor_wh):
    traffic = TrafficController(corridor_wh, lookahead=8)
    traffic.add_robot("amr-1", "x2y0")
    traffic.set_route("amr-1", ["x2y0", "x3y0", "x4y0", "x3y0", "x2y0"])
    traffic.step()
    assert traffic.released("amr-1")[-1] == "x2y0" and len(traffic.released("amr-1")) == 5
    traffic.set_route("amr-1", ["x2y0", "x3y0", "x4y0", "x5y0"])
    assert traffic.released("amr-1") == ("x2y0", "x3y0", "x4y0")
    assert [traffic.holder(node) for node in ("x2y0", "x3y0", "x4y0", "x5y0")] == [
        "amr-1",
        "amr-1",
        "amr-1",
        None,
    ]


def test_a_route_that_doubles_back_releases_every_lock_once(corridor_wh):
    traffic = TrafficController(corridor_wh, lookahead=8)
    traffic.add_robot("amr-1", "x2y0")
    traffic.set_route("amr-1", ["x2y0", "x3y0", "x4y0", "x3y0", "x2y0", "x1y0"])
    traffic.step()
    traffic.advance("amr-1", "x1y0")
    assert traffic.locks.held_by("amr-1") == {"x1y0"}
    assert traffic.position("amr-1") == "x1y0"
