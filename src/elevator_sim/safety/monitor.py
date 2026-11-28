"""Independent post-tick safety monitor that never trusts the scheduler.

Checks physical invariants on every tick:
  - every car stays within 1..num_floors and moves at most 1 floor per tick
  - every car's load stays <= capacity
  - every board/alight/evacuate event at tick t matches the car's logged floor at t
  - OUT_OF_SERVICE cars do not move or board/alight passengers
  - FIRE_RECALL cars do not board passengers
  - starvation guard: logs a `wait_alarm` once per passenger exceeding `max_wait`
"""

from typing import TYPE_CHECKING

from elevator_sim.core.models import CarMode, EventKind, PassengerState

if TYPE_CHECKING:
    from elevator_sim.core.simulation import Simulation


class SafetyViolation(RuntimeError):
    """Raised in strict mode when a physical or safety invariant is violated."""


class SafetyMonitor:
    """Post-tick hook enforcing physical invariants and wait-time starvation alarms."""

    def __init__(self, *, max_wait: int | None = None, strict: bool = True) -> None:
        if max_wait is not None and max_wait < 0:
            raise ValueError(f"max_wait cannot be negative, got {max_wait!r}")
        self.max_wait = max_wait
        self.strict = strict
        self.violations: list[str] = []
        self.wait_alarms: list[tuple[int, str, int]] = []  # (tick, passenger_id, wait)
        self._alarmed: set[str] = set()
        self._event_cursor = 0

    def _record_violation(self, sim: "Simulation", t: int, message: str) -> None:
        from elevator_sim.core.simulation import LogEvent

        self.violations.append(message)
        sim.events.append(LogEvent(t, EventKind.SAFETY_VIOLATION, detail=message))
        if self.strict:
            raise SafetyViolation(message)

    def __call__(self, sim: "Simulation", t: int) -> None:
        from elevator_sim.core.simulation import LogEvent

        n = sim.config.num_floors
        before = sim.position_log[t]
        after = [c.floor for c in sim.elevators]
        before_by_id = {c.id: f for c, f in zip(sim.elevators, before)}
        cars_by_id = {c.id: c for c in sim.elevators}

        # 1. Per-car physical invariants.
        for c, f_before, f_after in zip(sim.elevators, before, after):
            if not 1 <= f_before <= n:
                self._record_violation(sim, t, f"t={t}: {c.name} logged outside shaft (floor {f_before})")
            if not 1 <= f_after <= n:
                self._record_violation(sim, t, f"t={t}: {c.name} left the shaft (floor {f_after})")
            if abs(f_after - f_before) > 1:
                self._record_violation(
                    sim, t, f"t={t}: {c.name} moved more than one floor ({f_before} -> {f_after})"
                )
            if c.load > c.capacity:
                self._record_violation(
                    sim, t, f"t={t}: {c.name} overloaded ({c.load} > {c.capacity})"
                )
            if c.mode is CarMode.OUT_OF_SERVICE and f_after != f_before:
                self._record_violation(
                    sim, t, f"t={t}: out-of-service {c.name} moved ({f_before} -> {f_after})"
                )
            for p in c.riders:
                if p.board_time is None or p.arrival_time is not None or p.evacuated:
                    self._record_violation(
                        sim, t, f"t={t}: {c.name} carrying passenger {p.id} in invalid state"
                    )

        # 2. Event-to-floor & mode consistency for tick t.
        for e in sim.events[self._event_cursor:]:
            if e.time != t:
                continue
            if e.kind in (EventKind.BOARD, EventKind.ALIGHT, EventKind.EVACUATE):
                if e.car is None or e.passenger is None:
                    self._record_violation(sim, t, f"t={t}: malformed {e.kind} event")
                    continue
                car = cars_by_id[e.car]
                if e.floor != before_by_id[e.car]:
                    self._record_violation(
                        sim,
                        t,
                        f"t={t}: {e.kind} for {e.passenger} at floor {e.floor}, "
                        f"but {car.name} was at {before_by_id[e.car]}",
                    )
                if e.kind == EventKind.BOARD and car.mode in (CarMode.OUT_OF_SERVICE, CarMode.FIRE_RECALL):
                    self._record_violation(
                        sim, t, f"t={t}: {e.passenger} boarded {car.name} while in {car.mode.value}"
                    )
                p = sim.passengers[e.passenger]
                if e.kind == EventKind.BOARD and e.floor != p.source:
                    self._record_violation(
                        sim, t, f"t={t}: {p.id} boarded at {e.floor} != source {p.source}"
                    )
                elif e.kind == EventKind.ALIGHT and e.floor != p.dest:
                    self._record_violation(
                        sim, t, f"t={t}: {p.id} alighted at {e.floor} != dest {p.dest}"
                    )
                elif e.kind == EventKind.EVACUATE and e.floor != car.recall_floor:
                    self._record_violation(
                        sim,
                        t,
                        f"t={t}: {p.id} evacuated at {e.floor} != recall floor {car.recall_floor}",
                    )
        self._event_cursor = len(sim.events)

        # 3. Starvation guard (once per passenger).
        if self.max_wait is not None:
            for p in sim.passengers.values():
                if p.id in self._alarmed or p.state not in (PassengerState.WAITING, PassengerState.ASSIGNED):
                    continue
                waited = t - p.request_time
                if waited > self.max_wait:
                    self._alarmed.add(p.id)
                    self.wait_alarms.append((t, p.id, waited))
                    sim.events.append(
                        LogEvent(
                            t,
                            EventKind.WAIT_ALARM,
                            passenger=p.id,
                            car=p.car_id,
                            floor=p.source,
                            detail=f"wait={waited} > {self.max_wait}",
                        )
                    )
