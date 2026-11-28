"""A single elevator car and its movement rule (LOOK).

Each tick a car:
  1. lets riders off at the current floor,
  2. picks up assigned passengers waiting here who are going its way (capacity permitting),
  3. moves one floor (or holds while doors are open / when it has no work).

LOOK rule: keep traveling in the current direction while there is work ahead
(a rider's destination or an assigned pickup); otherwise reverse; with no work, idle.
A waiting passenger only boards if they're traveling in the car's direction, so a car
heading up with riders passes a down-bound passenger and collects them on the way back.

Internally, stops are tracked with an O(log S) `StopSchedule` dual-heap cursor and
passengers are bucketed by floor (`_riders_by_dest`, `_assigned_by_source`) so per-floor
servicing avoids scanning unrelated riders or waiters.
"""

from __future__ import annotations

import heapq
from typing import Iterable

from .models import CarMode, Direction, DoorState, EventKind, Passenger
from .schedule import StopSchedule

Event = tuple[EventKind, Passenger]
_WaiterEntry = tuple[int, str, int, Passenger]


class Elevator:
    """Individual elevator car with floor-indexed passenger buckets and LOOK stop schedule."""

    def __init__(
        self,
        id: int,
        capacity: int,
        floor: int = 1,
        direction: Direction = Direction.IDLE,
        mode: CarMode = CarMode.NORMAL,
        served_floors: frozenset[int] | None = None,
        recall_floor: int = 1,
        riders: Iterable[Passenger] | None = None,
        assigned: Iterable[Passenger] | None = None,
        dwell_remaining: int = 0,
        _stopped_here: bool = False,
        _denied_ids: set[str] | None = None,
        door_state: DoorState | None = None,
    ) -> None:
        self.id = id
        self.capacity = capacity
        self.floor = floor
        self.direction = direction
        self.mode = mode
        self.served_floors = served_floors
        self.recall_floor = recall_floor
        self.dwell_remaining = dwell_remaining
        self._stopped_here = _stopped_here
        self.door_state = (
            door_state
            if door_state is not None
            else (DoorState.OPEN if (_stopped_here or dwell_remaining > 0) else DoorState.CLOSED)
        )
        self._denied_ids: set[str] = set(_denied_ids) if _denied_ids is not None else set()

        self._schedule = StopSchedule(cursor=floor)
        self._riders_by_dest: dict[int, list[Passenger]] = {}
        self._assigned_by_source: dict[int, dict[Direction, list[_WaiterEntry]]] = {}
        self._rider_count = 0
        self._assigned_count = 0

        # metrics
        self.floors_travelled: int = 0
        self.stops: int = 0
        self.passengers_served: int = 0
        self.max_load: int = 0
        self.ticks_moving: int = 0
        self.ticks_stopped: int = 0
        self.capacity_denials: int = 0  # times a waiting passenger couldn't board because the car was full

        if riders:
            for p in riders:
                self._add_rider(p)
        if assigned:
            for p in assigned:
                self._add_assigned(p)

    def _add_rider(self, passenger: Passenger) -> None:
        bucket = self._riders_by_dest.get(passenger.dest)
        if bucket is None:
            self._riders_by_dest[passenger.dest] = [passenger]
        else:
            bucket.append(passenger)
        self._rider_count += 1
        self._schedule.add(passenger.dest)

    def _add_assigned(self, passenger: Passenger) -> None:
        by_dir = self._assigned_by_source.get(passenger.source)
        if by_dir is None:
            by_dir = {}
            self._assigned_by_source[passenger.source] = by_dir
        pdir = passenger.direction
        heap = by_dir.get(pdir)
        entry: _WaiterEntry = (passenger.request_time, passenger.id, id(passenger), passenger)
        if heap is None:
            by_dir[pdir] = [entry]
        else:
            heapq.heappush(heap, entry)
        self._assigned_count += 1
        self._schedule.add(passenger.source)

    def clone(self) -> "Elevator":
        """Lightweight copy of movement/passenger state for side-effect-free rollouts."""
        copy = Elevator(
            id=self.id,
            capacity=self.capacity,
            floor=self.floor,
            direction=self.direction,
            mode=self.mode,
            served_floors=self.served_floors,
            recall_floor=self.recall_floor,
            dwell_remaining=self.dwell_remaining,
            _stopped_here=self._stopped_here,
            _denied_ids=self._denied_ids,
            door_state=self.door_state,
        )
        copy._schedule = self._schedule.clone()
        copy._rider_count = self._rider_count
        copy._assigned_count = self._assigned_count
        copy._riders_by_dest = {
            dest: [p.clone() for p in bucket]
            for dest, bucket in self._riders_by_dest.items()
        }
        copy._assigned_by_source = {
            src: {
                pdir: [(rt, pid, id(cloned := p.clone()), cloned) for rt, pid, _, p in heap]
                for pdir, heap in by_dir.items()
            }
            for src, by_dir in self._assigned_by_source.items()
        }
        return copy

    # ---- queries -------------------------------------------------------------
    @property
    def load(self) -> int:
        return self._rider_count

    @property
    def assigned_count(self) -> int:
        return self._assigned_count

    @property
    def riders(self) -> list[Passenger]:
        return [p for bucket in self._riders_by_dest.values() for p in bucket]

    @property
    def assigned(self) -> list[Passenger]:
        return [
            entry[3]
            for by_dir in self._assigned_by_source.values()
            for heap in by_dir.values()
            for entry in heap
        ]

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
        return bool(self._rider_count or self._assigned_count)

    def targets(self) -> set[int]:
        """Floors the car must visit: rider drop-offs and pickups of assigned passengers."""
        return self._schedule.floors()

    def has_targets(self, direction: Direction) -> bool:
        """Is there any target strictly ahead of the car in `direction`?"""
        if direction == Direction.UP:
            return self._schedule.has_up()
        if direction == Direction.DOWN:
            return self._schedule.has_down()
        return False

    def next_stop(self, direction: Direction) -> int | None:
        """Closest active stop strictly ahead in `direction`, or None."""
        if direction == Direction.UP:
            return self._schedule.next_up()
        if direction == Direction.DOWN:
            return self._schedule.next_down()
        return None

    # ---- explicit mutations --------------------------------------------------
    def assign(self, passenger: Passenger) -> None:
        """Assign a waiting passenger to this car. Rejects non-NORMAL cars."""
        if self.mode is not CarMode.NORMAL:
            raise RuntimeError(f"cannot assign {passenger.id} to {self.name} in mode {self.mode.value}")
        self._add_assigned(passenger)

    def clear_assigned(self) -> list[Passenger]:
        """Remove and return all assigned-but-unboarded passengers."""
        if not self._assigned_count:
            return []
        waiting = self.assigned
        for src, by_dir in self._assigned_by_source.items():
            total_at_src = sum(len(heap) for heap in by_dir.values())
            self._schedule.remove(src, total_at_src)
        self._assigned_by_source.clear()
        self._assigned_count = 0
        return waiting

    def set_mode(
        self,
        mode: CarMode,
        *,
        recall_floor: int | None = None,
        reset_direction: bool = False,
    ) -> None:
        """Transition operating mode cleanly, updating door/recall state."""
        self.mode = mode
        if recall_floor is not None:
            self.recall_floor = recall_floor
        if mode in (CarMode.OUT_OF_SERVICE, CarMode.FIRE_RECALL):
            self.dwell_remaining = 0
            self._stopped_here = False
            self.door_state = DoorState.CLOSED
            self._denied_ids.clear()
        if reset_direction:
            self.direction = Direction.IDLE

    # ---- per-tick behaviour --------------------------------------------------
    def step(self, t: int, dwell_time: int = 0) -> list[Event]:
        """Advance this car by one tick at time t. Returns boarding/alighting/evacuation events."""
        if self.mode is CarMode.OUT_OF_SERVICE:
            for bucket in self._riders_by_dest.values():
                for p in bucket:
                    p.stuck_ticks += 1
            self.ticks_stopped += 1
            return []
        if self.mode is CarMode.FIRE_RECALL:
            return self._step_fire_recall(t)
        events = self.service_floor(t)
        if events and not self._stopped_here:
            self.stops += 1
            self._stopped_here = True
            self.door_state = DoorState.OPEN
            self.dwell_remaining = dwell_time
        if self.mode is CarMode.DRAINING and not self._rider_count:
            self.set_mode(CarMode.OUT_OF_SERVICE, reset_direction=True)
            self.ticks_stopped += 1
            return events
        self._move()
        return events

    def _step_fire_recall(self, t: int) -> list[Event]:
        """Phase I fire recall: go nonstop to recall_floor, evacuate all riders, then park."""
        self.dwell_remaining = 0
        self._stopped_here = False
        self.door_state = DoorState.CLOSED
        self._denied_ids.clear()
        if self.floor == self.recall_floor:
            events: list[Event] = []
            if self._rider_count:
                for dest, bucket in self._riders_by_dest.items():
                    for p in bucket:
                        p.evacuated = True
                        p.evacuation_time = t
                        events.append((EventKind.EVACUATE, p))
                    self._schedule.remove(dest, len(bucket))
                self._riders_by_dest.clear()
                self._rider_count = 0
                self.stops += 1
                self.door_state = DoorState.OPEN
            self.direction = Direction.IDLE
            self.ticks_stopped += 1
            return events
        step_dir = Direction.UP if self.recall_floor > self.floor else Direction.DOWN
        self.direction = step_dir
        self.floor += int(step_dir)
        self._schedule.move_to(self.floor)
        self.floors_travelled += 1
        self.ticks_moving += 1
        return []

    def service_floor(self, t: int) -> list[Event]:
        events: list[Event] = []

        # 1. Alight riders whose destination is this floor.
        alighting = self._riders_by_dest.pop(self.floor, None)
        if alighting:
            for p in alighting:
                p.arrival_time = t
                self.passengers_served += 1
                events.append((EventKind.ALIGHT, p))
            self._rider_count -= len(alighting)
            self._schedule.remove(self.floor, len(alighting))

        # 2. Board assigned passengers waiting here, oldest request first.
        bucket = self._assigned_by_source.get(self.floor)
        if bucket:
            self.direction = self._direction_at_floor(bucket)
            heap = bucket.get(self.direction)
            if heap:
                boarded = 0
                while heap and self._rider_count < self.capacity:
                    _, _, _, p = heapq.heappop(heap)
                    self._assigned_count -= 1
                    boarded += 1
                    self._denied_ids.discard(p.id)
                    p.board_time = t
                    self._add_rider(p)
                    events.append((EventKind.BOARD, p))
                if boarded:
                    self._schedule.remove(self.floor, boarded)
                for _, _, _, p in heap:
                    if p.id not in self._denied_ids:
                        self.capacity_denials += 1
                        self._denied_ids.add(p.id)
                if not heap:
                    del bucket[self.direction]
                    if not bucket:
                        del self._assigned_by_source[self.floor]
            self.max_load = max(self.max_load, self._rider_count)
        return events

    def _direction_at_floor(self, bucket: dict[Direction, list[_WaiterEntry]]) -> Direction:
        """Which way the car will leave this floor, given passengers waiting here."""
        if self.direction != Direction.IDLE and self.has_targets(self.direction):
            return self.direction  # work ahead: keep sweeping
        if self._rider_count:
            # Riders' destinations are all behind us: reverse toward them.
            return (
                Direction.UP
                if any(dest > self.floor for dest in self._riders_by_dest)
                else Direction.DOWN
            )
        # Empty car with nothing ahead: keep direction if someone here wants it;
        # otherwise (true turnaround or idle) serve the longest-waiting passenger's direction.
        if bucket.get(self.direction):
            return self.direction
        up_heap = bucket.get(Direction.UP)
        down_heap = bucket.get(Direction.DOWN)
        if up_heap and down_heap:
            return Direction.UP if up_heap[0][:2] <= down_heap[0][:2] else Direction.DOWN
        return Direction.UP if up_heap else Direction.DOWN

    def _update_direction(self) -> None:
        if not self.has_work:
            self.direction = Direction.IDLE
            return
        if self.has_targets(self.direction):
            return
        up_stop = self._schedule.next_up()
        down_stop = self._schedule.next_down()
        if up_stop is not None and down_stop is not None:  # only possible when idle
            nearest = self._schedule.nearest()
            assert nearest is not None
            self.direction = Direction.UP if nearest > self.floor else Direction.DOWN
        elif up_stop is not None:
            self.direction = Direction.UP
        elif down_stop is not None:
            self.direction = Direction.DOWN
        # else: only target is this floor; keep direction and service it next tick

    def _move(self) -> None:
        if self.dwell_remaining > 0:
            self.dwell_remaining -= 1
            self.ticks_stopped += 1
            return
        self._update_direction()
        if self.direction == Direction.IDLE or not self.has_targets(self.direction):
            self._stopped_here = False
            self.door_state = DoorState.CLOSED
            self._denied_ids.clear()
            self.ticks_stopped += 1
            return
        self.floor += int(self.direction)
        self._schedule.move_to(self.floor)
        self._stopped_here = False
        self.door_state = DoorState.CLOSED
        self._denied_ids.clear()
        self.floors_travelled += 1
        self.ticks_moving += 1
