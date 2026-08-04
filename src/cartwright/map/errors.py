"""Errors raised while reading a map."""

from __future__ import annotations


class MapError(ValueError):
    """The map definition is invalid. ``errors`` lists every problem found."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors
