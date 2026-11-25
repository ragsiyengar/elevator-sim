"""Loading, validating and releasing requests."""

from __future__ import annotations

import csv
from collections import deque
from pathlib import Path
from typing import Iterable

from .models import Request

REQUIRED_COLUMNS = ("time", "id", "source", "dest")


class InvalidRequestError(ValueError):
    pass


def load_requests(path: str | Path) -> list[Request]:
    """Read a CSV with columns time,id,source,dest."""
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise InvalidRequestError(f"{path}: missing column(s) {missing}")
        out = []
        for line_no, row in enumerate(reader, start=2):
            try:
                out.append(
                    Request(
                        time=int(row["time"]),
                        id=row["id"].strip(),
                        source=int(row["source"]),
                        dest=int(row["dest"]),
                    )
                )
            except (TypeError, ValueError) as e:
                raise InvalidRequestError(f"{path}:{line_no}: bad row {row}: {e}") from None
    return out


def write_requests(requests: Iterable[Request], path: str | Path) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(REQUIRED_COLUMNS)
        for r in requests:
            w.writerow([r.time, r.id, r.source, r.dest])


def validate_requests(requests: Iterable[Request], num_floors: int) -> None:
    seen: set[str] = set()
    for r in requests:
        if not r.id:
            raise InvalidRequestError(f"request at t={r.time} has an empty id")
        if r.id in seen:
            raise InvalidRequestError(f"duplicate passenger id {r.id!r}")
        seen.add(r.id)
        if r.time < 0:
            raise InvalidRequestError(f"{r.id}: negative time {r.time}")
        for label, floor in (("source", r.source), ("dest", r.dest)):
            if not 1 <= floor <= num_floors:
                raise InvalidRequestError(f"{r.id}: {label} floor {floor} outside 1..{num_floors}")
        if r.source == r.dest:
            raise InvalidRequestError(f"{r.id}: source and dest are both floor {r.source}")


class RequestFeed:
    """Releases requests to the simulation only when their time arrives.

    This is the only path from the input list into the simulation, so the scheduler
    structurally cannot see a request before its time (no peeking ahead).
    """

    def __init__(self, requests: Iterable[Request]) -> None:
        # Stable sort keeps input order for requests made at the same time.
        self._pending = deque(sorted(requests, key=lambda r: r.time))

    def release(self, t: int) -> list[Request]:
        out = []
        while self._pending and self._pending[0].time <= t:
            out.append(self._pending.popleft())
        return out

    @property
    def exhausted(self) -> bool:
        return not self._pending

    def __len__(self) -> int:
        return len(self._pending)
