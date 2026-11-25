"""A single elevator car and its movement rule (LOOK).

Each tick a car:
  1. lets riders off at the current floor,
  2. picks up assigned passengers waiting here who are going its way (capacity permitting),
  3. moves one floor (or holds while doors are open / when it has no work).

LOOK rule: keep travelling in the current direction while there is work ahead
(a rider's destination or an assigned pickup); otherwise reverse; with no work, idle.
A waiting passenger only boards if they're travelling in the car's direction, so a car
heading up with riders passes a down-bound passenger and collects them on the way back.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import CarMode, Direction, Passenger

Event = tuple[str, Passenger]  # ("board" | "alight", passenger)


@dataclass(eq=False)
class Elevator:
    id: int
    capacity: int
    floor: int = 1
    direction: Direction = Direction.IDLE
    mode: CarMode = CarMode.NORMAL
    served_floors: frozenset[int] | None = None  # None = stops at every floor
    recall_floor: int = 1
    riders: list[Passenger] = field(default_factory=list)
    assigned: list[Passenger] = field(default_factory=list)  # assigned, not yet boarded
    dwell_remaining: int = 0
    _stopped_here: bool = False  # doors already opened during this floor visit
    _denied_ids: set[str] = field(default_factory=set)  # already refused boarding at this floor

    # metrics
    floors_travelled: int = 0
    stops: int = 0
    passengers_served: int = 0
    max_load: int = 0
    ticks_moving: int = 0
    ticks_stopped: int = 0
    capacity_denials: int = 0  # times a waiting passenger couldn't board because the car was full

    def clone(self) -> "Elevator":
        """Lightweight copy of movement/passenger state for side-effect-free rollouts."""
        return Elevator(
            id=self.id,
            capacity=self.capacity,
            floor=self.floor,
            direction=self.direction,
            mode=self.mode,
            served_floors=self.served_floors,
            recall_floor=self.recall_floor,
            riders=[p.clone() for p in self.riders],
            assigned=[p.clone() for p in self.assigned],
            dwell_remaining=self.dwell_remaining,
            _stopped_here=self._stopped_here,
            _denied_ids=set(self._denied_ids),
        )

    # ---- queries -------------------------------------------------------------
    @property
    def load(self) -> int:
        return len(self.riders)

    @property
    def name(self) -> str:
        return f"E{self.id}"

    def serves(self, floor: int) -> bool:
        return self.served_floors is None or floor in self.served_floors

    @property
    def accepts_assignments(self) -> bool:
        return self.mode is CarMode.NORMAL

    @property
    def has_work(self) -> bool:
        return bool(self.riders or self.assigned)

    def targets(self) -> set[int]:
        """Floors the car must visit: rider drop-offs and pickups of assigned passengers."""
        return {p.dest for p in self.riders} | {p.source for p in self.assigned}

    def has_targets(self, direction: Direction) -> bool:
        """Is there any target strictly ahead of the car in `direction`?"""
        if direction == Direction.IDLE:
            return False
        return any((f - self.floor) * direction > 0 for f in self.targets())

    # ---- per-tick behaviour --------------------------------------------------
    def step(self, t: int, dwell_time: int = 0) -> list[Event]:
        """Advance this car by one tick at time t. Returns boarding/alighting/evacuation events."""
        if self.mode is CarMode.OUT_OF_SERVICE:
            for p in self.riders:
                p.stuck_ticks += 1
            self.ticks_stopped += 1
            return []
        if self.mode is CarMode.FIRE_RECALL:
            return self._step_fire_recall(t)
        events = self.service_floor(t)
        if events and not self._stopped_here:
            self.stops += 1
            self._stopped_here = True
            self.dwell_remaining = dwell_time
        if self.mode is CarMode.DRAINING and not self.riders:
            self.mode = CarMode.OUT_OF_SERVICE
            self.direction = Direction.IDLE
            self.dwell_remaining = 0
            self._stopped_here = False
            self._denied_ids.clear()
            self.ticks_stopped += 1
            return events
        self._move()
        return events

    def _step_fire_recall(self, t: int) -> list[Event]:
        """Phase I fire recall: go nonstop to recall_floor, evacuate all riders, then park."""
        self.dwell_remaining = 0
        self._stopped_here = False
        self._denied_ids.clear()
        if self.floor == self.recall_floor:
            events: list[Event] = []
            if self.riders:
                for p in self.riders:
                    p.evacuated = True
                    p.evacuation_time = t
                    events.append(("evacuate", p))
                self.riders = []
                self.stops += 1
            self.direction = Direction.IDLE
            self.ticks_stopped += 1
            return events
        step_dir = Direction.UP if self.recall_floor > self.floor else Direction.DOWN
        self.direction = step_dir
        self.floor += int(step_dir)
        self.floors_travelled += 1
        self.ticks_moving += 1
        return []

    def service_floor(self, t: int) -> list[Event]:
        events: list[Event] = []

        # 1. Alight riders whose destination is this floor.
        staying = []
        for p in self.riders:
            if p.dest == self.floor:
                p.arrival_time = t
                self.passengers_served += 1
                events.append(("alight", p))
            else:
                staying.append(p)
        self.riders = staying

        # 2. Board assigned passengers waiting here, oldest request first.
        here = sorted(
            (p for p in self.assigned if p.source == self.floor),
            key=lambda p: (p.request_time, p.id),
        )
        if here:
            self.direction = self._direction_at_floor(here)
            for p in here:
                if p.direction != self.direction:
                    continue  # going the other way; collected on the return sweep
                if self.load >= self.capacity:
                    if p.id not in self._denied_ids:
                        self.capacity_denials += 1
                        self._denied_ids.add(p.id)
                    continue
                self.assigned.remove(p)
                self._denied_ids.discard(p.id)
                p.board_time = t
                self.riders.append(p)
                events.append(("board", p))
            self.max_load = max(self.max_load, self.load)
        return events

    def _direction_at_floor(self, here: list[Passenger]) -> Direction:
        """Which way the car will leave this floor, given passengers waiting here."""
        if self.direction != Direction.IDLE and self.has_targets(self.direction):
            return self.direction  # work ahead: keep sweeping
        if self.riders:
            # Riders' destinations are all behind us: reverse toward them.
            return Direction.UP if any(p.dest > self.floor for p in self.riders) else Direction.DOWN
        # Empty car with nothing ahead: keep direction if someone here wants it;
        # otherwise (true turnaround or idle) serve the longest-waiting passenger's direction.
        if any(p.direction == self.direction for p in here):
            return self.direction
        return here[0].direction

    def _update_direction(self) -> None:
        if not self.has_work:
            self.direction = Direction.IDLE
            return
        if self.has_targets(self.direction):
            return
        up, down = self.has_targets(Direction.UP), self.has_targets(Direction.DOWN)
        if up and down:  # only possible when idle: head to the nearest target
            nearest = min(self.targets(), key=lambda f: (abs(f - self.floor), f))
            self.direction = Direction.UP if nearest > self.floor else Direction.DOWN
        elif up:
            self.direction = Direction.UP
        elif down:
            self.direction = Direction.DOWN
        # else: only target is this floor; keep direction and service it next tick

    def _move(self) -> None:
        if self.dwell_remaining > 0:
            self.dwell_remaining -= 1
            self.ticks_stopped += 1
            return
        self._update_direction()
        if self.direction == Direction.IDLE or not (self.has_targets(self.direction)):
            self._stopped_here = False
            self._denied_ids.clear()
            self.ticks_stopped += 1
            return
        self.floor += int(self.direction)
        self._stopped_here = False
        self._denied_ids.clear()
        self.floors_travelled += 1
        self.ticks_moving += 1
