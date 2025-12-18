"""Lock-based traffic control: released base, horizon and deadlock resolution."""

from cartwright.traffic.locks import LockError, LockTable

__all__ = ["LockError", "LockTable"]
