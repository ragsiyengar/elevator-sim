"""Core data types: requests, passengers, directions and car modes."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, IntEnum


class Direction(IntEnum):
    DOWN = -1
    IDLE = 0
    UP = 1


class CarMode(Enum):
    """Operating mode of a car. Only NORMAL cars accept new assignments."""

    NORMAL = "normal"
    DRAINING = "draining"
    OUT_OF_SERVICE = "out_of_service"
    FIRE_RECALL = "fire_recall"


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
