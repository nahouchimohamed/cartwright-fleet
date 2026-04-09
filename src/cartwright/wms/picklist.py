"""Pick lists from a WMS export: one CSV row per order line.

The columns are ``order_id,priority,sku,qty,location``, in any order, with a header row. Rows of
the same order become one pick-assist task that visits the locations in the order the rows
appear. ``priority`` may be blank; an order that gives it on several rows must give the same
number each time. Every problem found in the file is reported at once, with its line number, and
nothing is imported unless the whole file is sound.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

from cartwright.tasks import Task

COLUMNS = ("order_id", "priority", "sku", "qty", "location")
MAX_ORDER_ID = 128
MAX_ROWS = 5000


@dataclass(frozen=True, slots=True)
class PickListError:
    line: int
    message: str


class PickListInvalid(ValueError):
    def __init__(self, errors: list[PickListError]) -> None:
        shown = "; ".join(f"line {e.line}: {e.message}" for e in errors[:3])
        more = f" (and {len(errors) - 3} more)" if len(errors) > 3 else ""
        super().__init__(shown + more)
        self.errors = errors


@dataclass(slots=True)
class _Order:
    priority: int | None = None
    priority_line: int = 0
    picks: list[tuple[str, str, int]] = field(default_factory=list)


def parse_pick_list(
    source: str | bytes,
    *,
    dropoff: str,
    default_priority: int = 5,
    max_rows: int = MAX_ROWS,
) -> list[Task]:
    """One pick-assist task per order, in the order the orders first appear."""
    text = _decode(source)
    reader = csv.reader(io.StringIO(text, newline=""))
    errors: list[PickListError] = []
    header: dict[str, int] | None = None
    width = 0
    orders: dict[str, _Order] = {}
    rows = 0

    for row in reader:
        line = reader.line_num
        if not any(cell.strip() for cell in row):
            continue
        if header is None:
            header = {name.strip().lower(): index for index, name in enumerate(row)}
            width = len(row)
            missing = [name for name in COLUMNS if name not in header]
            if missing:
                raise PickListInvalid(
                    [PickListError(line, f"the header lacks the column(s): {', '.join(missing)}")]
                )
            continue
        rows += 1
        if rows > max_rows:
            errors.append(PickListError(line, f"more than {max_rows} rows; split the file"))
            break
        problem = _row_problem(row, width)
        if problem is not None:
            errors.append(PickListError(line, problem))
            continue
        cells = {name: row[index].strip() for name, index in header.items() if index < len(row)}
        _add_line(orders, cells, line, errors)

    if header is None:
        raise PickListInvalid([PickListError(1, "the file is empty")])
    if not errors and not orders:
        raise PickListInvalid([PickListError(1, "the file has a header but no pick lines")])
    if errors:
        raise PickListInvalid(sorted(errors, key=lambda e: e.line))
    return [
        Task.pick_assist(
            order.picks,
            dropoff,
            external_ref=order_id,
            priority=default_priority if order.priority is None else order.priority,
        )
        for order_id, order in orders.items()
    ]


def _decode(source: str | bytes) -> str:
    if isinstance(source, str):
        return source.removeprefix("\ufeff")
    try:
        return source.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PickListInvalid([PickListError(1, "the file is not valid UTF-8")]) from exc


def _row_problem(row: list[str], width: int) -> str | None:
    if len(row) < width:
        return f"expected {width} fields, found {len(row)}"
    if any(cell.strip() for cell in row[width:]):
        return f"expected {width} fields, found {len(row)}"
    return None


def _whole_number(text: str) -> int | None:
    """Digits only: no sign, no spaces, no underscores and no digits from other scripts."""
    return int(text) if text.isascii() and text.isdigit() else None


def _add_line(
    orders: dict[str, _Order], cells: dict[str, str], line: int, errors: list[PickListError]
) -> None:
    found = len(errors)
    order_id, sku, location = cells["order_id"], cells["sku"], cells["location"]
    if not order_id:
        errors.append(PickListError(line, "order_id is empty"))
    elif len(order_id) > MAX_ORDER_ID:
        errors.append(PickListError(line, f"order_id is longer than {MAX_ORDER_ID} characters"))
    if not sku:
        errors.append(PickListError(line, "sku is empty"))
    if not location:
        errors.append(PickListError(line, "location is empty"))
    qty = _whole_number(cells["qty"])
    if qty is None or qty < 1:
        errors.append(
            PickListError(line, f"qty must be a whole number of at least 1, got {cells['qty']!r}")
        )
    priority = None
    if cells["priority"]:
        priority = _whole_number(cells["priority"])
        if priority is None or not 0 <= priority <= 9:
            errors.append(
                PickListError(
                    line, f"priority must be a whole number from 0 to 9, got {cells['priority']!r}"
                )
            )
    if len(errors) > found:
        return
    assert qty is not None
    order = orders.setdefault(order_id, _Order())
    if priority is not None:
        if order.priority is None:
            order.priority, order.priority_line = priority, line
        elif order.priority != priority:
            errors.append(
                PickListError(
                    line,
                    f"order {order_id} has priority {priority} here "
                    f"but {order.priority} on line {order.priority_line}",
                )
            )
            return
    order.picks.append((location, sku, qty))
