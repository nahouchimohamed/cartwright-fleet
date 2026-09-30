import pytest

from cartwright.events import BlockageAdded, BlockageExpired, event_to_dict
from cartwright.map import Warehouse
from cartwright.traffic import Blockage, BlockageBook, BlockageError


@pytest.fixture
def book(corridor_wh):
    return BlockageBook(corridor_wh)


def test_a_new_book_has_nothing_closed(book):
    assert len(book) == 0
    assert book.nodes() == frozenset()
    assert book.active() == []


def test_a_closed_node_is_listed_with_its_end(book):
    blockage, created = book.add("x2y0", 100.0, ttl_s=30.0, source="robot:amr-1")
    assert created
    assert (blockage.node, blockage.source, blockage.since_s, blockage.expires_s) == (
        "x2y0",
        "robot:amr-1",
        100.0,
        130.0,
    )
    assert "x2y0" in book
    assert book.get("x2y0") == blockage
    assert book.nodes() == frozenset({"x2y0"})


def test_a_blockage_without_a_ttl_stays_until_it_is_removed(book):
    book.add("x2y0", 0.0)
    assert book.expire(1e9) == []
    assert book.remove("x2y0") is not None
    assert "x2y0" not in book


def test_nodes_open_again_when_their_time_has_run_out(book):
    book.add("x4y0", 0.0, ttl_s=20.0)
    book.add("x2y0", 0.0, ttl_s=10.0)
    book.add("x5y0", 0.0, ttl_s=60.0)
    assert [b.node for b in book.expire(9.9)] == []
    assert [b.node for b in book.expire(20.0)] == ["x2y0", "x4y0"]
    assert book.nodes() == frozenset({"x5y0"})


def test_closing_a_node_twice_extends_it_and_is_not_new(book):
    book.add("x2y0", 0.0, ttl_s=10.0, source="robot:amr-1")
    again, created = book.add("x2y0", 5.0, ttl_s=30.0, source="api")
    assert not created
    assert again.expires_s == 35.0
    assert again.source == "robot:amr-1"
    assert again.since_s == 0.0
    assert len(book) == 1


def test_a_shorter_second_request_does_not_shorten_the_blockage(book):
    book.add("x2y0", 0.0, ttl_s=100.0)
    again, _ = book.add("x2y0", 1.0, ttl_s=5.0)
    assert again.expires_s == 100.0


def test_a_permanent_blockage_stays_permanent(book):
    book.add("x2y0", 0.0)
    again, _ = book.add("x2y0", 1.0, ttl_s=5.0)
    assert again.expires_s is None


def test_a_timed_blockage_can_be_made_permanent(book):
    book.add("x2y0", 0.0, ttl_s=5.0)
    again, _ = book.add("x2y0", 1.0)
    assert again.expires_s is None


def test_active_blockages_are_ordered_by_node(book):
    for node in ("x5y0", "x1y0", "x3y1"):
        book.add(node, 0.0)
    assert [b.node for b in book.active()] == ["x1y0", "x3y1", "x5y0"]


def test_removing_a_node_that_is_open_returns_nothing(book):
    assert book.remove("x2y0") is None


@pytest.mark.parametrize("ttl", [0, -1, -0.5])
def test_the_ttl_must_be_positive(book, ttl):
    with pytest.raises(BlockageError, match="ttl_s must be positive"):
        book.add("x2y0", 0.0, ttl_s=ttl)


def test_an_unknown_node_cannot_be_closed(book):
    with pytest.raises(BlockageError, match="unknown node 'x9y9'"):
        book.add("x9y9", 0.0)


def test_a_node_the_map_closes_cannot_be_closed_again():
    wh = Warehouse("m", ["..."], blocked=["x1y0"])
    with pytest.raises(BlockageError, match="x1y0 is closed on the map"):
        BlockageBook(wh).add("x1y0", 0.0)


def test_the_events_describe_themselves_for_the_dashboard():
    added = BlockageAdded(at_s=3.0, node="x2y0", source="api", expires_s=33.0)
    assert event_to_dict(added) == {
        "kind": "blockage_added",
        "at_s": 3.0,
        "node": "x2y0",
        "source": "api",
        "expires_s": 33.0,
    }
    assert event_to_dict(BlockageExpired(at_s=40.0, node="x2y0")) == {
        "kind": "blockage_expired",
        "at_s": 40.0,
        "node": "x2y0",
        "removed": False,
    }


def test_saved_blockages_are_taken_back_as_they_were(book):
    saved = [Blockage("x2y0", "api", 5.0, None), Blockage("x4y0", "robot:amr-1", 7.0, 70.0)]
    assert book.load(saved) == saved
    assert book.active() == saved
    assert book.expire(69.0) == [] and book.expire(70.0) == [saved[1]]


def test_saved_blockages_on_nodes_the_map_lost_are_left_out():
    wh = Warehouse("m", ["..."], blocked=["x1y0"])
    book = BlockageBook(wh)
    kept = book.load(
        [Blockage("x0y0", "api", 1.0), Blockage("x1y0", "api", 1.0), Blockage("x9y9", "api", 1.0)]
    )
    assert [b.node for b in kept] == ["x0y0"]
    assert book.nodes() == frozenset({"x0y0"})
