"""Zero-dependency ordered stop schedule backed by a dual-heap cursor.

Provides O(log S) amortized insert, delete, next-up, and next-down lookups over
active floor stops using Python's stdlib `heapq` and reference-counted floor
entries (lazy deletion), avoiding external dependencies such as `sortedcontainers`.
"""

from __future__ import annotations

import heapq


class StopSchedule:
    """Reference-counted ordered stop set partitioned around a movable floor cursor."""

    def __init__(self, cursor: int = 1) -> None:
        self.cursor: int = cursor
        self._counts: dict[int, int] = {}
        self._up: list[int] = []  # min-heap of floors > cursor
        self._down: list[int] = []  # max-heap (stored as -floor) of floors < cursor

    def clone(self) -> "StopSchedule":
        """Lightweight copy for side-effect-free scheduler rollouts."""
        copy = StopSchedule(self.cursor)
        copy._counts = dict(self._counts)
        copy._up = list(self._up)
        copy._down = list(self._down)
        return copy

    def add(self, floor: int) -> None:
        """Increment stop demand at `floor`, inserting into the directional heap if newly active."""
        prev = self._counts.get(floor, 0)
        self._counts[floor] = prev + 1
        if prev == 0:
            if floor > self.cursor:
                heapq.heappush(self._up, floor)
            elif floor < self.cursor:
                heapq.heappush(self._down, -floor)

    def remove(self, floor: int, count: int = 1) -> None:
        """Decrement stop demand at `floor`; lazily deleted from heaps when count hits zero."""
        if count <= 0:
            return
        cur = self._counts.get(floor)
        if cur is None:
            return
        nxt = cur - count
        if nxt <= 0:
            del self._counts[floor]
        else:
            self._counts[floor] = nxt

    def clear(self) -> None:
        self._counts.clear()
        self._up.clear()
        self._down.clear()

    def move_to(self, new_floor: int) -> None:
        """Advance the cursor to `new_floor`, shifting any active stops crossed to the other heap."""
        if new_floor == self.cursor:
            return
        if new_floor > self.cursor:
            if self.cursor in self._counts:
                heapq.heappush(self._down, -self.cursor)
            last: int | None = None
            while self._up and self._up[0] <= new_floor:
                f = heapq.heappop(self._up)
                if f < new_floor and f != last and f in self._counts:
                    heapq.heappush(self._down, -f)
                    last = f
        else:
            if self.cursor in self._counts:
                heapq.heappush(self._up, self.cursor)
            last = None
            while self._down and -self._down[0] >= new_floor:
                f = -heapq.heappop(self._down)
                if f > new_floor and f != last and f in self._counts:
                    heapq.heappush(self._up, f)
                    last = f
        self.cursor = new_floor

    def next_up(self) -> int | None:
        """Return the closest active stop strictly above `cursor`, or None."""
        while self._up:
            f = self._up[0]
            if f <= self.cursor or f not in self._counts:
                heapq.heappop(self._up)
                continue
            return f
        return None

    def next_down(self) -> int | None:
        """Return the closest active stop strictly below `cursor`, or None."""
        while self._down:
            f = -self._down[0]
            if f >= self.cursor or f not in self._counts:
                heapq.heappop(self._down)
                continue
            return f
        return None

    def has_up(self) -> bool:
        return self.next_up() is not None

    def has_down(self) -> bool:
        return self.next_down() is not None

    def nearest(self) -> int | None:
        """Return the nearest active stop strictly above or below `cursor` (ties go lower)."""
        u = self.next_up()
        d = self.next_down()
        if u is None:
            return d
        if d is None:
            return u
        du = u - self.cursor
        dd = self.cursor - d
        return d if dd <= du else u

    def has_floor(self, floor: int) -> bool:
        return floor in self._counts

    def floors(self) -> set[int]:
        return set(self._counts)

    def __bool__(self) -> bool:
        return bool(self._counts)

    def __len__(self) -> int:
        return len(self._counts)
