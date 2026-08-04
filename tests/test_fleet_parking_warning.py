"""The manager says so when there are more robots than places to park them."""

import logging

from fleet_helpers import make_fleet


def test_a_fleet_that_fits_the_parking_is_not_reported(corridor_wh, caplog):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0", "amr-2": "x6y0"})
    with caplog.at_level(logging.WARNING, logger="cartwright.fleet"):
        fleet.run(3)
    assert "parks" not in caplog.text


def test_a_fleet_larger_than_the_parking_is_reported_once(corridor_wh, caplog):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0", "amr-2": "x6y0", "amr-3": "x3y0"})
    with caplog.at_level(logging.WARNING, logger="cartwright.fleet"):
        fleet.run(5)
    assert caplog.text.count("3 robots but map corridor parks 2") == 1


def test_each_new_robot_beyond_the_parking_is_reported(corridor_wh, caplog):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0", "amr-2": "x6y0", "amr-3": "x3y0"})
    with caplog.at_level(logging.WARNING, logger="cartwright.fleet"):
        fleet.run(3)
        fleet.add_robot("amr-4", "x3y1")
        fleet.run(3)
    assert "4 robots but map corridor parks 2" in caplog.text
