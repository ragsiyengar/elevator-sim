"""Fault, maintenance, and fire-recall scenario runner (pre-tick hook).

Event types supported in scenario JSON files:
  - breakdown:  {"type": "breakdown",  "car": 0, "start": 100, "end": 250}
  - inspection: {"type": "inspection", "car": 1, "start": 150, "end": 300}
  - fire:       {"type": "fire", "start": 200, "end": 280, "recall_floor": 1}

After any outage starts, checks whether every floor still has at least one NORMAL
car serving it; if not, logs a `no_service` coverage alarm (modeled on NYC DOB rules).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from ..models import CarMode, Direction

if TYPE_CHECKING:
    from ..elevator import Elevator
    from ..simulation import Simulation

VALID_SCENARIO_TYPES = ("breakdown", "inspection", "fire")


@dataclass(frozen=True)
class ScenarioEvent:
    type: str  # "breakdown" | "inspection" | "fire"
    start: int
    end: int
    car: int | None = None
    recall_floor: int = 1

    def __post_init__(self) -> None:
        if self.type not in VALID_SCENARIO_TYPES:
            raise ValueError(
                f"unknown scenario event type {self.type!r}; choose from {VALID_SCENARIO_TYPES}"
            )
        if self.start < 0 or self.end <= self.start:
            raise ValueError(f"invalid scenario window [{self.start}, {self.end})")
        if self.type in ("breakdown", "inspection") and self.car is None:
            raise ValueError(f"{self.type} event requires a 'car' id")


def load_scenario(path: str | Path) -> list[ScenarioEvent]:
    """Load a list of ScenarioEvents from a JSON file."""
    raw = json.loads(Path(path).read_text())
    items = raw["events"] if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError(f"{path}: expected a JSON list or {{\"events\": [...]}}")
    events: list[ScenarioEvent] = []
    for item in items:
        events.append(
            ScenarioEvent(
                type=item["type"],
                start=int(item["start"]),
                end=int(item["end"]),
                car=int(item["car"]) if "car" in item and item["car"] is not None else None,
                recall_floor=int(item.get("recall_floor", 1)),
            )
        )
    return events


class ScenarioRunner:
    """Pre-tick hook applying breakdowns, planned inspections, and Phase I fire recall."""

    def __init__(self, events: Sequence[ScenarioEvent]) -> None:
        self.events = list(events)
        self._active_breakdowns: set[int] = set()
        self._active_inspections: set[int] = set()
        self._fire_active: bool = False
        self._fire_start_tick: int | None = None
        self._fire_recall_floor: int = 1
        self._fire_recall_completed: bool = False
        self.fire_recall_durations: list[int] = []

    def _car_by_id(self, sim: "Simulation", car_id: int) -> "Elevator":
        for c in sim.elevators:
            if c.id == car_id:
                return c
        raise ValueError(f"scenario references unknown car id {car_id}")

    def _requeue_waiting(self, sim: "Simulation", car: "Elevator") -> int:
        """Return assigned-but-not-boarded passengers to sim.unassigned for reassignment."""
        if not car.assigned:
            return 0
        count = len(car.assigned)
        sim.unassigned.extend(car.assigned)
        car.assigned.clear()
        return count

    def _check_coverage(self, sim: "Simulation", t: int) -> None:
        from ..simulation import LogEvent

        normal_cars = [c for c in sim.elevators if c.mode is CarMode.NORMAL]
        uncovered = [
            f
            for f in range(1, sim.config.num_floors + 1)
            if not any(c.serves(f) for c in normal_cars)
        ]
        if uncovered:
            detail = (
                f"{len(uncovered)} floor(s) without NORMAL service "
                f"(e.g. {uncovered[:5]})"
            )
            sim.events.append(LogEvent(t, "no_service", detail=detail))

    def _check_fire_recall_complete(self, sim: "Simulation", t: int) -> None:
        from ..simulation import LogEvent

        if not self._fire_active or self._fire_recall_completed:
            return
        recalled = [c for c in sim.elevators if c.mode is CarMode.FIRE_RECALL]
        if recalled and all(c.floor == self._fire_recall_floor and not c.riders for c in recalled):
            assert self._fire_start_tick is not None
            # All cars finished arriving/evacuating on the previous tick (t - 1) if t > start.
            elapsed = max(0, (t - 1) - self._fire_start_tick) if t > self._fire_start_tick else 0
            self._fire_recall_completed = True
            self.fire_recall_durations.append(elapsed)
            sim.events.append(
                LogEvent(
                    max(self._fire_start_tick, t - 1),
                    "fire_recall_complete",
                    floor=self._fire_recall_floor,
                    detail=f"elapsed={elapsed}",
                )
            )

    def __call__(self, sim: "Simulation", t: int) -> None:
        from ..simulation import LogEvent

        # Check whether an active fire recall finished on the prior tick.
        self._check_fire_recall_complete(sim, t)

        outage_started = False

        # 1. Process endings before new starts at the same tick.
        for ev in self.events:
            if ev.end != t:
                continue
            if ev.type == "breakdown":
                assert ev.car is not None
                car = self._car_by_id(sim, ev.car)
                self._active_breakdowns.discard(car.id)
                if not self._fire_active and car.id not in self._active_inspections:
                    car.mode = CarMode.NORMAL
                elif self._fire_active:
                    car.mode = CarMode.FIRE_RECALL
                    car.recall_floor = self._fire_recall_floor
                sim.events.append(LogEvent(t, "breakdown_end", car=car.id, floor=car.floor))
            elif ev.type == "inspection":
                assert ev.car is not None
                car = self._car_by_id(sim, ev.car)
                self._active_inspections.discard(car.id)
                if not self._fire_active and car.id not in self._active_breakdowns:
                    car.mode = CarMode.NORMAL
                elif self._fire_active and car.id not in self._active_breakdowns:
                    car.mode = CarMode.FIRE_RECALL
                    car.recall_floor = self._fire_recall_floor
                sim.events.append(LogEvent(t, "inspection_end", car=car.id, floor=car.floor))
            elif ev.type == "fire":
                self._fire_active = False
                for car in sim.elevators:
                    if car.id not in self._active_breakdowns and car.id not in self._active_inspections:
                        car.mode = CarMode.NORMAL
                        car.direction = Direction.IDLE
                sim.events.append(LogEvent(t, "fire_end", floor=ev.recall_floor))

        # 2. Process starts at tick t.
        for ev in self.events:
            if ev.start != t:
                continue
            if ev.type == "breakdown":
                assert ev.car is not None
                car = self._car_by_id(sim, ev.car)
                self._active_breakdowns.add(car.id)
                requeued = self._requeue_waiting(sim, car)
                car.mode = CarMode.OUT_OF_SERVICE
                car.dwell_remaining = 0
                car._stopped_here = False
                car._denied_ids.clear()
                sim.events.append(
                    LogEvent(
                        t,
                        "breakdown_start",
                        car=car.id,
                        floor=car.floor,
                        detail=f"stuck={len(car.riders)},requeued={requeued}",
                    )
                )
                outage_started = True
            elif ev.type == "inspection":
                assert ev.car is not None
                car = self._car_by_id(sim, ev.car)
                self._active_inspections.add(car.id)
                requeued = self._requeue_waiting(sim, car)
                if not self._fire_active and car.id not in self._active_breakdowns:
                    car.mode = CarMode.DRAINING if car.riders else CarMode.OUT_OF_SERVICE
                    if car.mode is CarMode.OUT_OF_SERVICE:
                        car.direction = Direction.IDLE
                        car.dwell_remaining = 0
                        car._stopped_here = False
                sim.events.append(
                    LogEvent(
                        t,
                        "inspection_start",
                        car=car.id,
                        floor=car.floor,
                        detail=f"draining={len(car.riders)},requeued={requeued}",
                    )
                )
                outage_started = True
            elif ev.type == "fire":
                if not 1 <= ev.recall_floor <= sim.config.num_floors:
                    raise ValueError(
                        f"fire recall_floor {ev.recall_floor} outside 1..{sim.config.num_floors}"
                    )
                self._fire_active = True
                self._fire_start_tick = t
                self._fire_recall_floor = ev.recall_floor
                self._fire_recall_completed = False
                requeued_total = 0
                for car in sim.elevators:
                    if car.id in self._active_breakdowns:
                        continue
                    requeued_total += self._requeue_waiting(sim, car)
                    car.mode = CarMode.FIRE_RECALL
                    car.recall_floor = ev.recall_floor
                    car.dwell_remaining = 0
                    car._stopped_here = False
                    car._denied_ids.clear()
                sim.events.append(
                    LogEvent(
                        t,
                        "fire_start",
                        floor=ev.recall_floor,
                        detail=f"requeued={requeued_total}",
                    )
                )
                outage_started = True

        if outage_started:
            self._check_coverage(sim, t)
