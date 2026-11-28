"""Thread-safe live request ingestion and single-writer simulation runner.

Concurrency model (Multi-Producer, Single-Consumer / Single-Writer):
  - Any number of producer threads (kiosks, network handlers, stdin readers) call
    `LiveInputHandler.submit(...)` or `submit_line(...)`.
  - Producers NEVER touch `Simulation`, `Elevator`, or `Scheduler` directly.
    Instead, a narrow lock inside `LiveInputHandler` atomically handles:
      1. idempotency deduplication,
      2. backpressure (`max_pending`),
      3. per-request validation (invalid floors, same floor, duplicate ID, express reachability),
      4. FIFO enqueueing and condition-variable notification.
  - A single consumer thread (`LiveRunner`, or manual `sim.tick()` calls) owns the
    `Simulation` exclusively, draining accepted requests at tick `t` via `release(t)`
    (stamping `Request.time = t` so no-peek and monotonicity invariants hold) and
    resolving each caller's `Future[Assignment]` once a car is assigned.
"""

import threading
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass
from enum import StrEnum
from typing import Iterable, Sequence

from elevator_sim.core.elevator import Elevator
from elevator_sim.core.models import Request
from elevator_sim.core.simulation import Simulation
from elevator_sim.safety import SafetyMonitor


class RejectionReason(StrEnum):
    EMPTY_ID = "empty_id"
    DUPLICATE_ID = "duplicate_id"
    INVALID_FLOOR = "invalid_floor"
    SAME_FLOOR = "same_floor"
    UNREACHABLE = "unreachable"
    INVALID_FORMAT = "invalid_format"
    QUEUE_FULL = "queue_full"
    CLOSED = "closed"


@dataclass(frozen=True)
class Assignment:
    """Confirmed destination-dispatch assignment returned to a live caller."""

    passenger_id: str
    car_id: int
    car_name: str
    source: int
    dest: int
    request_time: int
    assign_time: int


@dataclass(frozen=True)
class RejectionRecord:
    """Audit record for a single rejected live request (never aborts the sim)."""

    reason: RejectionReason
    detail: str
    passenger_id: str | None = None
    source: int | None = None
    dest: int | None = None
    idempotency_key: str | None = None


@dataclass(frozen=True)
class SubmissionResult:
    """Immediate response returned to a producer thread from `submit()`."""

    accepted: bool
    passenger_id: str | None = None
    deduplicated: bool = False
    rejection: RejectionRecord | None = None
    assignment_future: Future[Assignment] | None = None


@dataclass(frozen=True)
class TickSnapshot:
    """Immutable read-only state snapshot published after each tick."""

    tick: int
    car_floors: dict[str, int]
    car_modes: dict[str, str]
    car_loads: dict[str, int]
    unassigned_count: int
    delivered_count: int
    active_count: int
    rejected_count: int


@dataclass(frozen=True)
class _QueuedInput:
    passenger_id: str
    source: int
    dest: int


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class LiveInputHandler:
    """Thread-safe MPSC ingestion boundary and drop-in `RequestFeed` for `Simulation`.

    Validates each request independently at submission time: bad inputs (non-existent
    floors, `source == dest`, duplicate IDs, unreachable express pairs, full queue,
    closed handler) are rejected individually and recorded for auditing without
    disrupting active passengers or the simulation loop.
    """

    def __init__(
        self,
        num_floors: int,
        elevators: Sequence[Elevator] | None = None,
        *,
        max_pending: int | None = 1024,
        id_prefix: str = "live",
        initial_seen_ids: Iterable[str] = (),
    ) -> None:
        if num_floors < 2:
            raise ValueError("num_floors must be at least 2")
        if max_pending is not None and max_pending < 1:
            raise ValueError("max_pending must be at least 1 or None")

        self.num_floors = num_floors
        self.max_pending = max_pending
        self._id_prefix = id_prefix

        # Snapshot immutable express floor sets so producer threads never touch live Elevator objects.
        self._car_floor_sets: tuple[frozenset[int] | None, ...] | None = None
        if elevators is not None:
            if not elevators:
                raise ValueError("need at least one elevator")
            self._car_floor_sets = tuple(c.served_floors for c in elevators)

        self._lock = threading.Lock()
        self._not_empty = threading.Condition(self._lock)
        self._pending: deque[_QueuedInput] = deque()
        self._seen_ids: set[str] = set(initial_seen_ids)
        self._idempotency_map: dict[str, tuple[str, Future[Assignment]]] = {}
        self._pending_futures: dict[str, Future[Assignment]] = {}
        self._rejected: list[RejectionRecord] = []
        self._next_seq = 1
        self._closed = False

    # ---- producer API (thread-safe) ------------------------------------------

    def submit(
        self,
        source: int,
        dest: int,
        *,
        passenger_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> SubmissionResult:
        """Validate and enqueue a live request from any thread."""
        with self._lock:
            if idempotency_key is not None and idempotency_key in self._idempotency_map:
                existing_id, existing_future = self._idempotency_map[idempotency_key]
                return SubmissionResult(
                    accepted=True,
                    passenger_id=existing_id,
                    deduplicated=True,
                    assignment_future=existing_future,
                )

            if self._closed:
                return self._reject(
                    RejectionReason.CLOSED,
                    "live input handler is closed",
                    passenger_id=passenger_id,
                    source=source if _is_int(source) else None,
                    dest=dest if _is_int(dest) else None,
                    idempotency_key=idempotency_key,
                )

            if self.max_pending is not None and len(self._pending) >= self.max_pending:
                return self._reject(
                    RejectionReason.QUEUE_FULL,
                    f"pending queue reached capacity ({self.max_pending})",
                    passenger_id=passenger_id,
                    source=source if _is_int(source) else None,
                    dest=dest if _is_int(dest) else None,
                    idempotency_key=idempotency_key,
                )

            pid = self._resolve_id(passenger_id)
            if pid is None:
                return self._reject(
                    RejectionReason.EMPTY_ID,
                    "passenger_id cannot be empty",
                    passenger_id=passenger_id,
                    source=source if _is_int(source) else None,
                    dest=dest if _is_int(dest) else None,
                    idempotency_key=idempotency_key,
                )
            if pid in self._seen_ids:
                return self._reject(
                    RejectionReason.DUPLICATE_ID,
                    f"duplicate passenger id {pid!r}",
                    passenger_id=pid,
                    source=source if _is_int(source) else None,
                    dest=dest if _is_int(dest) else None,
                    idempotency_key=idempotency_key,
                )

            for label, floor in (("source", source), ("dest", dest)):
                if not _is_int(floor) or not 1 <= floor <= self.num_floors:
                    return self._reject(
                        RejectionReason.INVALID_FLOOR,
                        f"{pid}: {label} floor {floor!r} outside 1..{self.num_floors}",
                        passenger_id=pid,
                        source=source if _is_int(source) else None,
                        dest=dest if _is_int(dest) else None,
                        idempotency_key=idempotency_key,
                    )

            if source == dest:
                return self._reject(
                    RejectionReason.SAME_FLOOR,
                    f"{pid}: source and dest are both floor {source}",
                    passenger_id=pid,
                    source=source,
                    dest=dest,
                    idempotency_key=idempotency_key,
                )

            if not self._is_reachable(source, dest):
                return self._reject(
                    RejectionReason.UNREACHABLE,
                    f"{pid}: no elevator serves both floor {source} and floor {dest}",
                    passenger_id=pid,
                    source=source,
                    dest=dest,
                    idempotency_key=idempotency_key,
                )

            self._seen_ids.add(pid)
            future: Future[Assignment] = Future()
            self._pending_futures[pid] = future
            if idempotency_key is not None:
                self._idempotency_map[idempotency_key] = (pid, future)
            self._pending.append(_QueuedInput(passenger_id=pid, source=source, dest=dest))
            self._not_empty.notify_all()
            return SubmissionResult(
                accepted=True,
                passenger_id=pid,
                assignment_future=future,
            )

    def submit_line(
        self,
        line: str,
        *,
        idempotency_key: str | None = None,
    ) -> SubmissionResult:
        """Parse and submit a raw text line: 'source dest', 'source,dest', or 'id,source,dest'."""
        text = line.strip()
        if not text:
            with self._lock:
                return self._reject(
                    RejectionReason.INVALID_FORMAT,
                    "empty input line",
                    idempotency_key=idempotency_key,
                )

        parts = [p.strip() for p in text.split(",")] if "," in text else text.split()
        try:
            if len(parts) == 2:
                pid: str | None = None
                source = int(parts[0])
                dest = int(parts[1])
            elif len(parts) == 3:
                pid = parts[0]
                source = int(parts[1])
                dest = int(parts[2])
            else:
                raise ValueError("expected 2 or 3 fields")
        except ValueError as exc:
            with self._lock:
                return self._reject(
                    RejectionReason.INVALID_FORMAT,
                    f"malformed input {line!r}: {exc}",
                    idempotency_key=idempotency_key,
                )

        return self.submit(source, dest, passenger_id=pid, idempotency_key=idempotency_key)

    def close(self) -> None:
        """Stop accepting new requests; already-accepted passengers will still be delivered."""
        with self._lock:
            self._closed = True
            self._not_empty.notify_all()

    # ---- consumer / Simulation feed API (single simulation thread) -----------

    def release(self, t: int) -> list[Request]:
        """Drain all queued live requests and stamp them with current simulation tick `t`."""
        with self._lock:
            if not self._pending:
                return []
            out: list[Request] = []
            while self._pending:
                item = self._pending.popleft()
                out.append(
                    Request(
                        time=t,
                        id=item.passenger_id,
                        source=item.source,
                        dest=item.dest,
                    )
                )
            return out

    @property
    def exhausted(self) -> bool:
        """True only once closed AND every queued request has been drained."""
        with self._lock:
            return self._closed and not self._pending

    def wait_for_input(self, timeout: float | None = None) -> bool:
        """Block until at least one request is queued, the handler closes, or timeout expires."""
        with self._not_empty:
            if self._pending or self._closed:
                return True
            self._not_empty.wait(timeout=timeout)
            return bool(self._pending or self._closed)

    def resolve_assignments(self, sim: Simulation, t: int) -> None:
        """Post-tick hook: fulfill assignment futures for newly assigned passengers."""
        with self._lock:
            pending_ids = list(self._pending_futures.keys())
        if not pending_ids:
            return

        car_names = {c.id: c.name for c in sim.elevators}
        resolved: list[tuple[str, Assignment]] = []
        for pid in pending_ids:
            passenger = sim.passengers.get(pid)
            if passenger is None:
                continue
            if passenger.car_id is not None and passenger.assign_time is not None:
                resolved.append(
                    (
                        pid,
                        Assignment(
                            passenger_id=pid,
                            car_id=passenger.car_id,
                            car_name=car_names.get(passenger.car_id, f"E{passenger.car_id}"),
                            source=passenger.source,
                            dest=passenger.dest,
                            request_time=passenger.request_time,
                            assign_time=passenger.assign_time,
                        ),
                    )
                )

        if not resolved:
            return

        futures_to_set: list[tuple[Future[Assignment], Assignment]] = []
        with self._lock:
            for pid, assignment in resolved:
                fut = self._pending_futures.pop(pid, None)
                if fut is not None:
                    futures_to_set.append((fut, assignment))

        # Resolve futures outside the lock so callbacks on futures cannot deadlock.
        for fut, assignment in futures_to_set:
            if not fut.done():
                fut.set_result(assignment)

    def fail_pending(self, exc: BaseException) -> None:
        """Fail all unresolved assignment futures (e.g., on abnormal runner shutdown)."""
        with self._lock:
            remaining = list(self._pending_futures.values())
            self._pending_futures.clear()
        for fut in remaining:
            if not fut.done():
                fut.set_exception(exc)

    # ---- read-only observability (thread-safe) -------------------------------

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)

    @property
    def rejected_count(self) -> int:
        with self._lock:
            return len(self._rejected)

    def rejected_records(self) -> list[RejectionRecord]:
        with self._lock:
            return list(self._rejected)

    # ---- internals (caller must hold self._lock) -----------------------------

    def _resolve_id(self, passenger_id: str | None) -> str | None:
        if passenger_id is not None:
            cleaned = passenger_id.strip()
            return cleaned if cleaned else None
        while True:
            candidate = f"{self._id_prefix}-{self._next_seq}"
            self._next_seq += 1
            if candidate not in self._seen_ids:
                return candidate

    def _is_reachable(self, source: int, dest: int) -> bool:
        if self._car_floor_sets is None:
            return True
        for served in self._car_floor_sets:
            if served is None or (source in served and dest in served):
                return True
        return False

    def _reject(
        self,
        reason: RejectionReason,
        detail: str,
        *,
        passenger_id: str | None = None,
        source: int | None = None,
        dest: int | None = None,
        idempotency_key: str | None = None,
    ) -> SubmissionResult:
        record = RejectionRecord(
            reason=reason,
            detail=detail,
            passenger_id=passenger_id,
            source=source,
            dest=dest,
            idempotency_key=idempotency_key,
        )
        self._rejected.append(record)
        return SubmissionResult(
            accepted=False,
            passenger_id=passenger_id,
            rejection=record,
        )


class LiveRunner:
    """Runs a `Simulation` on a dedicated single-writer thread fed by `LiveInputHandler`.

    All mutable simulation state is accessed strictly on the runner thread. External
    threads submit requests via `handler` and observe state via immutable `snapshot`.
    """

    def __init__(
        self,
        sim: Simulation,
        handler: LiveInputHandler,
        *,
        tick_interval: float = 0.0,
        attach_safety_monitor: bool = True,
        max_wait: int | None = None,
    ) -> None:
        if tick_interval < 0:
            raise ValueError("tick_interval cannot be negative")
        self.sim = sim
        self.handler = handler
        self.tick_interval = tick_interval

        # Wire the live handler into Simulation without altering Simulation's core loop.
        self.sim.feed = handler
        self.sim.post_tick_hooks.append(handler.resolve_assignments)
        if attach_safety_monitor:
            self.sim.post_tick_hooks.append(SafetyMonitor(max_wait=max_wait, strict=True))
        self.sim.post_tick_hooks.append(self._publish_snapshot)

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: BaseException | None = None
        self._snapshot: TickSnapshot = self._build_snapshot(tick=-1)

    @property
    def snapshot(self) -> TickSnapshot:
        """Latest tick-aligned immutable snapshot (safe to read from any thread)."""
        return self._snapshot

    @property
    def error(self) -> BaseException | None:
        return self._error

    def start(self) -> "LiveRunner":
        if self._thread is not None:
            raise RuntimeError("LiveRunner has already been started")
        self._thread = threading.Thread(
            target=self._loop,
            name="elevator-sim-live-runner",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self, *, drain: bool = True, timeout: float | None = 5.0) -> Simulation:
        """Close the handler and wait for the simulation thread to finish.

        - `drain=True` (default): stops accepting new requests and finishes delivering
          every already-accepted passenger before exiting.
        - `drain=False`: interrupts the runner loop promptly and fails any unresolved
          assignment futures.
        """
        self.handler.close()
        if not drain:
            self._stop_event.set()
        return self.join(timeout=timeout)

    def join(self, timeout: float | None = None) -> Simulation:
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            if self._thread.is_alive():
                raise TimeoutError("LiveRunner thread did not finish before timeout")
        if self._error is not None:
            raise self._error
        return self.sim

    # ---- single-writer simulation loop ---------------------------------------

    def _has_active_work(self) -> bool:
        if self.sim.unassigned or self.handler.pending_count > 0:
            return True
        for car in self.sim.elevators:
            if car.has_work:
                return True
        return False

    def _loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                if self.sim.done:
                    break
                if not self._has_active_work() and not self.handler.closed:
                    # Idle without spinning CPU; wake immediately on new input or close().
                    self.handler.wait_for_input(timeout=0.05)
                    continue
                if self.sim.t > self.sim.config.max_ticks:
                    raise RuntimeError(
                        f"live simulation exceeded max_ticks ({self.sim.config.max_ticks})"
                    )
                self.sim.tick()
                if self.tick_interval > 0 and not self.sim.done and not self._stop_event.is_set():
                    self._stop_event.wait(timeout=self.tick_interval)
            if self._stop_event.is_set():
                self.handler.fail_pending(RuntimeError("live runner stopped before assignment"))
        except BaseException as exc:
            self._error = exc
            self.handler.fail_pending(exc)

    def _build_snapshot(self, tick: int) -> TickSnapshot:
        car_floors: dict[str, int] = {}
        car_modes: dict[str, str] = {}
        car_loads: dict[str, int] = {}
        for car in self.sim.elevators:
            car_floors[car.name] = car.floor
            car_modes[car.name] = car.mode.value
            car_loads[car.name] = car.load

        delivered = 0
        active = 0
        for p in self.sim.passengers.values():
            if p.delivered:
                delivered += 1
            elif not p.evacuated:
                active += 1

        return TickSnapshot(
            tick=tick,
            car_floors=car_floors,
            car_modes=car_modes,
            car_loads=car_loads,
            unassigned_count=len(self.sim.unassigned),
            delivered_count=delivered,
            active_count=active,
            rejected_count=self.handler.rejected_count,
        )

    def _publish_snapshot(self, sim: Simulation, t: int) -> None:
        self._snapshot = self._build_snapshot(tick=t)
