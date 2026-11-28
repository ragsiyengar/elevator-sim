"""Discrete-time simulation loop.

Order of events inside tick t:
  1. pre-tick hooks run (fault injection, fire recall, ... added by the safety layer)
  2. requests with time == t are released and turned into passengers
  3. each new (or still unassigned) passenger is assigned to a car, immediately
  4. every car's position at time t is logged
  5. each car alights/boards at its floor, then moves one floor (or holds)
  6. post-tick observers run (e.g. the safety monitor)

The position logged at time t, where the car is when the events of tick t occurs,
and a passenger who boards at t and gets off d floors away arrives at t + d (plus any door dwell time).
"""

from dataclasses import dataclass, field
from typing import Callable, Iterable, Sequence

from elevator_sim.core.elevator import Elevator
from elevator_sim.core.models import EventKind, Passenger, Request
from elevator_sim.core.requests_io import InvalidRequestError, RequestFeed, validate_requests
from elevator_sim.schedulers import make_scheduler
from elevator_sim.schedulers.base import Scheduler

Hook = Callable[["Simulation", int], None]


class SimulationStalled(RuntimeError):
    """Raised when the run exceeds max_ticks without delivering everyone."""


@dataclass
class SimConfig:
    num_elevators: int = 4
    num_floors: int = 20
    capacity: int = 10
    dwell_time: int = 0  # extra ticks a car holds at a floor after boarding/alighting
    start_floor: int = 1
    max_ticks: int = 1_000_000

    def __post_init__(self) -> None:
        if self.num_elevators < 1:
            raise ValueError("need at least one elevator")
        if self.num_floors < 2:
            raise ValueError("need at least two floors")
        if self.capacity < 1:
            raise ValueError("capacity must be at least 1")
        if self.dwell_time < 0:
            raise ValueError("dwell_time cannot be negative")
        if not 1 <= self.start_floor <= self.num_floors:
            raise ValueError("start_floor outside the building")


@dataclass
class LogEvent:
    time: int
    kind: EventKind | str  # request | assign | board | alight (safety events added later)
    passenger: str | None = None
    car: int | None = None
    floor: int | None = None
    detail: str = ""


class Simulation:
    def __init__(
        self,
        config: SimConfig,
        scheduler: Scheduler,
        requests: Iterable[Request],
        elevators: Sequence[Elevator] | None = None,
    ) -> None:
        requests = list(requests)
        validate_requests(requests, config.num_floors)
        self.config = config
        self.scheduler = scheduler
        self.scheduler.setup(config)
        self.feed = RequestFeed(requests)
        self.total_requests = len(requests)
        self.elevators: list[Elevator] = list(elevators) if elevators is not None else [
            Elevator(id=i, capacity=config.capacity, floor=config.start_floor)
            for i in range(config.num_elevators)
        ]
        if not self.elevators:
            raise ValueError("need at least one elevator")
        for r in requests:
            if not any(c.serves(r.source) and c.serves(r.dest) for c in self.elevators):
                raise InvalidRequestError(
                    f"{r.id}: no elevator serves both floor {r.source} and floor {r.dest}"
                )
        self.passengers: dict[str, Passenger] = {}
        self.unassigned: list[Passenger] = []
        self.position_log: list[list[int]] = []
        self.events: list[LogEvent] = []
        self.pre_tick_hooks: list[Hook] = []
        self.post_tick_hooks: list[Hook] = []
        self.t = 0

    # ---- main loop -----------------------------------------------------------
    def run(self) -> "Simulation":
        while True:
            if self.t > self.config.max_ticks:
                raise SimulationStalled(self._stall_message())
            self.tick()
            if self.done:
                return self

    def tick(self) -> None:
        t = self.t
        for hook in self.pre_tick_hooks:
            hook(self, t)

        for r in self.feed.release(t):
            p = Passenger.from_request(r)
            self.passengers[p.id] = p
            self.unassigned.append(p)
            self.events.append(LogEvent(t, EventKind.REQUEST, p.id, floor=p.source, detail=f"to {p.dest}"))

        self._assign_pending(t)
        self.position_log.append([car.floor for car in self.elevators])

        for car in self.elevators:
            floor = car.floor
            for kind, p in car.step(t, self.config.dwell_time):
                self.events.append(LogEvent(t, kind, p.id, car.id, floor))

        for hook in self.post_tick_hooks:
            hook(self, t)
        self.t += 1

    def _assign_pending(self, t: int) -> None:
        still_waiting = []
        for p in self.unassigned:
            cars = self.eligible_cars(p)
            if not cars:
                still_waiting.append(p)  # e.g. every suitable car is out of service
                continue
            car = self.scheduler.assign(p, cars, t)
            if car not in cars:
                raise RuntimeError(f"{self.scheduler.name} returned an ineligible car for {p.id}")
            car.assign(p)
            if p.car_id is not None:
                p.reassignments += 1
            p.car_id = car.id
            p.assign_time = t
            self.events.append(LogEvent(t, EventKind.ASSIGN, p.id, car.id, p.source))
        self.unassigned = still_waiting

    # ---- queries -------------------------------------------------------------
    def eligible_cars(self, p: Passenger) -> list[Elevator]:
        return [
            c for c in self.elevators
            if c.accepts_assignments and c.serves(p.source) and c.serves(p.dest)
        ]

    @property
    def done(self) -> bool:
        return (
            self.feed.exhausted
            and not self.unassigned
            and all(p.delivered or p.evacuated for p in self.passengers.values())
        )

    @property
    def end_time(self) -> int:
        """Last tick simulated."""
        return self.t - 1

    def _stall_message(self) -> str:
        waiting = [p.id for p in self.passengers.values() if not (p.delivered or p.evacuated)]
        return (
            f"simulation exceeded {self.config.max_ticks} ticks; "
            f"{len(waiting)} passenger(s) undelivered, e.g. {waiting[:5]}"
        )


def simulate(
    requests: Iterable[Request],
    scheduler: Scheduler | str | None = None,
    config: SimConfig | None = None,
) -> Simulation:
    """Convenience wrapper: build and run a simulation, returning it for inspection."""
    if scheduler is None:
        sched = make_scheduler("marginal_cost")
    elif isinstance(scheduler, str):
        sched = make_scheduler(scheduler)
    else:
        sched = scheduler
    return Simulation(config or SimConfig(), sched, requests).run()
