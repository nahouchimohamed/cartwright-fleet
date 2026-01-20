"""Bertsekas auction algorithm for the assignment problem.

Rows bid for columns. A row takes the column with the best ``benefit - price`` and raises that
price by its lead over its second choice plus ``eps``; whoever held the column bids again. With
``eps`` below ``1 / size`` the result is exactly optimal when benefits are integers, and within
``size * eps`` of optimal otherwise. ``eps`` starts large and shrinks by a constant factor so the
prices settle quickly. The only state is the price list, so the same loop also runs distributed.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence

SCALING = 5.0


def solve_assignment(
    benefit: Sequence[Sequence[float]], final_eps: float | None = None
) -> list[int]:
    """Column chosen for every row of a square ``benefit`` matrix, maximising the total.

    Ties go to the lowest column index and rows are served first come first served, so equal
    input always gives equal output.
    """
    size = len(benefit)
    if size == 0:
        return []
    if any(len(row) != size for row in benefit):
        raise ValueError("benefit matrix must be square")
    if final_eps is None:
        final_eps = 1.0 / (size + 1)
    if final_eps <= 0:
        raise ValueError("final_eps must be positive")

    prices = [0.0] * size
    spread = max(abs(value) for row in benefit for value in row)
    eps = max(spread / SCALING, final_eps)
    while True:
        column_of = _bid_until_settled(benefit, prices, eps)
        if eps <= final_eps:
            return column_of
        eps = max(eps / SCALING, final_eps)


def _bid_until_settled(
    benefit: Sequence[Sequence[float]], prices: list[float], eps: float
) -> list[int]:
    size = len(benefit)
    owner: list[int | None] = [None] * size
    column_of: list[int] = [-1] * size
    queue = deque(range(size))
    while queue:
        row = queue.popleft()
        best_col, best, second = -1, float("-inf"), float("-inf")
        for col in range(size):
            value = benefit[row][col] - prices[col]
            if value > best:
                best_col, second, best = col, best, value
            elif value > second:
                second = value
        lead = best - second if second != float("-inf") else 0.0
        prices[best_col] += lead + eps
        previous = owner[best_col]
        owner[best_col] = row
        column_of[row] = best_col
        if previous is not None:
            column_of[previous] = -1
            queue.append(previous)
    return column_of
