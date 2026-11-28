"""Core data types: requests, passengers, directions, and state enums."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, StrEnum


class Direction(IntEnum):
    DOWN = -1
    IDLE = 0
    UP = 1


class CarMode(StrEnum):
    """Operating mode of a car. Only NORMAL cars accept new assignments."""

    NORMAL = "normal"
    DRAINING = "draining"
    OUT_OF_SERVICE = "out_of_service"
    FIRE_RECALL = "fire_recall"


class DoorState(StrEnum):
    """Physical door state at the current floor."""

    CLOSED = "closed"
    OPEN = "open"


class PassengerState(StrEnum):
    """Derived lifecycle state of a passenger."""

    WAITING = "waiting"
    ASSIGNED = "assigned"
    RIDING = "riding"
    DELIVERED = "delivered"
    EVACUATED = "evacuated"


class EventKind(StrEnum):
    """Log event types emitted by the simulation and safety layers."""

    REQUEST = "request"
    ASSIGN = "assign"
    BOARD = "board"
    ALIGHT = "alight"
    EVACUATE = "evacuate"
    WAIT_ALARM = "wait_alarm"
    SAFETY_VIOLATION = "safety_violation"
    NO_SERVICE = "no_service"
    BREAKDOWN_START = "breakdown_start"
    BREAKDOWN_END = "breakdown_end"
    INSPECTION_START = "inspection_start"
    INSPECTION_END = "inspection_end"
    FIRE_START = "fire_start"
    FIRE_END = "fire_end"
    FIRE_RECALL_COMPLETE = "fire_recall_complete"


@dataclass(frozen=True)
class Request:
    """One row of the input: at `time`, passenger `id` asks to go source -> dest."""

    time: int
    id: str
    source: int
    dest: int


@dataclass(eq=False)
class Passenger:
    """A passenger's journey through the system, with timestamps filled in as it happens."""

    id: str
    source: int
    dest: int
    request_time: int
    car_id: int | None = None
    assign_time: int | None = None
    board_time: int | None = None
    arrival_time: int | None = None
    reassignments: int = 0
    evacuated: bool = False
    evacuation_time: int | None = None
    stuck_ticks: int = 0

    @classmethod
    def from_request(cls, r: Request) -> "Passenger":
        return cls(id=r.id, source=r.source, dest=r.dest, request_time=r.time)

    def clone(self) -> "Passenger":
        """Lightweight copy for side-effect-free scheduler rollouts."""
        return Passenger(
            id=self.id,
            source=self.source,
            dest=self.dest,
            request_time=self.request_time,
            car_id=self.car_id,
            assign_time=self.assign_time,
            board_time=self.board_time,
            arrival_time=self.arrival_time,
            reassignments=self.reassignments,
            evacuated=self.evacuated,
            evacuation_time=self.evacuation_time,
            stuck_ticks=self.stuck_ticks,
        )

    @property
    def direction(self) -> Direction:
        return Direction.UP if self.dest > self.source else Direction.DOWN

    @property
    def distance(self) -> int:
        """Floors between source and dest: the ideal (minimum possible) travel time."""
        return abs(self.dest - self.source)

    @property
    def state(self) -> PassengerState:
        if self.evacuated:
            return PassengerState.EVACUATED
        if self.arrival_time is not None:
            return PassengerState.DELIVERED
        if self.board_time is not None:
            return PassengerState.RIDING
        if self.car_id is not None:
            return PassengerState.ASSIGNED
        return PassengerState.WAITING

    @property
    def wait_time(self) -> int | None:
        return None if self.board_time is None else self.board_time - self.request_time

    @property
    def travel_time(self) -> int | None:
        if self.board_time is None or self.arrival_time is None:
            return None
        return self.arrival_time - self.board_time

    @property
    def total_time(self) -> int | None:
        return None if self.arrival_time is None else self.arrival_time - self.request_time

    @property
    def delivered(self) -> bool:
        return self.arrival_time is not None
