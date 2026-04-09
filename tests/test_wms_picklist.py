import pytest

from cartwright.tasks import StopAction, TaskKind
from cartwright.wms.picklist import PickListInvalid, parse_pick_list

HEADER = "order_id,priority,sku,qty,location\n"


def parse(text, **options):
    options.setdefault("dropoff", "pack-1")
    return parse_pick_list(text, **options)


def problems(text, **options):
    with pytest.raises(PickListInvalid) as info:
        parse(text, **options)
    return [(e.line, e.message) for e in info.value.errors]


def test_rows_of_one_order_become_one_pick_assist_task():
    tasks = parse(HEADER + "SO-1,7,BOLT-M8,40,A-01-02\nSO-1,7,NUT-M8,40,A-01-05\n")
    assert len(tasks) == 1
    task = tasks[0]
    assert task.kind is TaskKind.PICK_ASSIST
    assert task.external_ref == "SO-1" and task.priority == 7
    assert [(s.action, s.location, s.sku, s.qty) for s in task.stops] == [
        (StopAction.PICK, "A-01-02", "BOLT-M8", 40),
        (StopAction.PICK, "A-01-05", "NUT-M8", 40),
        (StopAction.UNLOAD, "pack-1", None, None),
    ]


def test_orders_come_out_in_the_order_they_first_appear():
    text = HEADER + "SO-2,,A,1,L1\nSO-1,,B,1,L2\nSO-2,,C,2,L3\n"
    tasks = parse(text)
    assert [t.external_ref for t in tasks] == ["SO-2", "SO-1"]
    assert [s.location for s in tasks[0].stops] == ["L1", "L3", "pack-1"]


def test_a_blank_priority_takes_the_default():
    tasks = parse(HEADER + "SO-1,,A,1,L1\nSO-2,3,A,1,L1\n", default_priority=6)
    assert [t.priority for t in tasks] == [6, 3]


def test_one_row_may_give_the_priority_for_the_whole_order():
    tasks = parse(HEADER + "SO-1,,A,1,L1\nSO-1,9,B,1,L2\n")
    assert tasks[0].priority == 9


def test_columns_may_come_in_any_order_and_extra_ones_are_ignored():
    text = "Location, QTY ,note,sku,order_id,priority\nL1,2,fragile,A,SO-1,4\n"
    (task,) = parse(text)
    assert task.priority == 4
    assert (task.stops[0].location, task.stops[0].sku, task.stops[0].qty) == ("L1", "A", 2)


def test_quotes_whitespace_blank_lines_and_windows_line_ends_are_handled():
    text = HEADER.replace("\n", "\r\n") + '\r\n SO-1 ,5,"BOLT, M8", 4 ,A-01\r\n\r\n'
    (task,) = parse(text)
    assert task.external_ref == "SO-1"
    assert (task.stops[0].sku, task.stops[0].qty) == ("BOLT, M8", 4)


def test_bytes_with_a_byte_order_mark_are_read():
    (task,) = parse(("\ufeff" + HEADER + "SO-1,,A,1,L1\n").encode("utf-8"))
    assert task.external_ref == "SO-1"


def test_trailing_empty_fields_are_allowed():
    (task,) = parse(HEADER + "SO-1,,A,1,L1,,\n")
    assert task.external_ref == "SO-1"


def test_a_file_that_is_not_utf8_is_refused():
    assert problems(b"\xff\xfe\x00") == [(1, "the file is not valid UTF-8")]


def test_an_empty_file_and_a_header_alone_are_refused():
    assert problems("") == [(1, "the file is empty")]
    assert problems("\n\n") == [(1, "the file is empty")]
    assert problems(HEADER) == [(1, "the file has a header but no pick lines")]


def test_a_missing_column_is_named():
    assert problems("order_id,sku,qty\nSO-1,A,1\n") == [
        (1, "the header lacks the column(s): priority, location")
    ]


@pytest.mark.parametrize("qty", ["0", "-2", "two", "1.5", "1_0", ""])
def test_a_quantity_must_be_a_whole_number_of_at_least_one(qty):
    ((line, message),) = problems(HEADER + f"SO-1,,A,{qty},L1\n")
    assert line == 2 and message.startswith("qty must be a whole number of at least 1")


@pytest.mark.parametrize("priority", ["10", "-1", "high", "5.0"])
def test_a_priority_must_be_a_whole_number_from_zero_to_nine(priority):
    ((line, message),) = problems(HEADER + f"SO-1,{priority},A,1,L1\n")
    assert line == 2 and message.startswith("priority must be a whole number from 0 to 9")


def test_blank_cells_are_named():
    found = problems(HEADER + ",,,1,\n")
    assert found == [(2, "order_id is empty"), (2, "sku is empty"), (2, "location is empty")]


def test_an_order_id_has_a_length_limit():
    assert problems(HEADER + f"{'X' * 129},,A,1,L1\n") == [
        (2, "order_id is longer than 128 characters")
    ]


def test_an_order_cannot_disagree_with_itself_about_its_priority():
    text = HEADER + "SO-1,3,A,1,L1\nSO-2,5,A,1,L1\nSO-1,4,B,1,L2\n"
    assert problems(text) == [(4, "order SO-1 has priority 4 here but 3 on line 2")]


def test_a_row_with_missing_fields_is_refused():
    assert problems(HEADER + "SO-1,,A\nSO-2,,A,1,L1,extra\n") == [
        (2, "expected 5 fields, found 3"),
        (3, "expected 5 fields, found 6"),
    ]


def test_every_problem_is_reported_with_its_line():
    text = HEADER + "SO-1,,A,0,L1\nSO-2,,B,1,L2\nSO-3,11,C,1,L3\n,,D,1,L4\n"
    found = problems(text)
    assert [line for line, _ in found] == [2, 4, 5]
    assert "SO-3" not in " ".join(message for _, message in found)


def test_the_error_summarises_the_first_problems():
    with pytest.raises(PickListInvalid) as info:
        parse(HEADER + "".join(f"SO-{n},,A,0,L1\n" for n in range(5)))
    assert str(info.value).endswith("(and 2 more)")
    assert len(info.value.errors) == 5


def test_a_file_with_too_many_rows_is_refused():
    text = HEADER + "".join(f"SO-{n},,A,1,L1\n" for n in range(6))
    assert problems(text, max_rows=5) == [(7, "more than 5 rows; split the file")]
