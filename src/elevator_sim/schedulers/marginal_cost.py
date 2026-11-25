"""Marginal-cost destination-dispatch scheduler (minimum insertion cost).

For each eligible car, simulate that car alone forward from tick `t` until all of its
current riders and assigned passengers are delivered:
  - base_cost: sum((finish_time_i - request_time_i) ** alpha) for current passengers
  - new_cost:  same sum with the candidate passenger inserted into `assigned`
  - marginal_cost = new_cost - base_cost

With alpha == 1.0 this minimizes total passenger time (sum of wait + travel).
With alpha > 1.0 (e.g. 2.0) long waits/trips are penalized super-linearly, trading a
small amount of average efficiency for much better tail fairness and anti-starvation.
"""

from __future__ import annotations

import math
from typing import Sequence

from ..elevator import Elevator
from ..models import CarMode, Passenger
from .base import Scheduler


def simulate_car(
    car: Elevator,
    t: int,
    *,
    dwell_time: int = 0,
    extra_passenger: Passenger | None = None,
    max_ticks: int | None = None,
) -> dict[str, int]:
    """Pure, side-effect-free single-car rollout from tick `t` until idle.

    Clones `car` (and its passengers) and advances it one tick at a time using
    `Elevator.step`, returning `{passenger_id: arrival_time}` for every passenger
    present on the car (including `extra_passenger` if provided).
    """
    sim_car = car.clone()
    if extra_passenger is not None:
        sim_car.assigned.append(extra_passenger.clone())

    tracked = list(sim_car.riders) + list(sim_car.assigned)
    if not tracked:
        return {}

    if sim_car.mode is CarMode.OUT_OF_SERVICE:
        raise RuntimeError(f"cannot roll out out-of-service car {sim_car.name}")

    if max_ticks is None:
        floors = [sim_car.floor]
        for p in sim_car.riders:
            floors.append(p.dest)
        for p in sim_car.assigned:
            floors.append(p.source)
            floors.append(p.dest)
        span = max(floors) - min(floors)
        max_ticks = max(1_000, 4 * (span + dwell_time + 1) * (len(tracked) + 2))

    cur_t = t
    limit = t + max_ticks
    while sim_car.has_work:
        if cur_t >= limit:
            raise RuntimeError(
                f"simulate_car rollout for {sim_car.name} exceeded {max_ticks} ticks starting at t={t}"
            )
        sim_car.step(cur_t, dwell_time)
        cur_t += 1

    finish_times: dict[str, int] = {}
    for p in tracked:
        if p.arrival_time is None:
            raise RuntimeError(f"rollout for {sim_car.name} ended without delivering {p.id}")
        finish_times[p.id] = p.arrival_time
    return finish_times


class MarginalCostScheduler(Scheduler):
    """Minimum insertion cost destination dispatch with tunable fairness exponent `alpha`."""

    name: str = "marginal_cost"

    def __init__(self, alpha: float = 1.0) -> None:
        if math.isnan(alpha) or math.isinf(alpha) or alpha <= 0:
            raise ValueError(f"alpha must be a finite positive number, got {alpha!r}")
        self.alpha = float(alpha)
        self.name = "marginal_cost" if self.alpha == 1.0 else f"marginal_cost_a{self.alpha:g}"
        self._cache_t: int | None = None
        self._base_cache: dict[tuple, float] = {}

    def _car_cost(self, finish_times: dict[str, int], passengers: Sequence[Passenger]) -> float:
        if self.alpha == 1.0:
            return float(sum(finish_times[p.id] - p.request_time for p in passengers))
        alpha = self.alpha
        return sum((finish_times[p.id] - p.request_time) ** alpha for p in passengers)

    def _base_cost(self, car: Elevator, t: int, dwell_time: int) -> float:
        if not car.has_work:
            return 0.0
        if self._cache_t != t:
            self._cache_t = t
            self._base_cache.clear()
        key = (
            id(car),
            car.floor,
            int(car.direction),
            car.dwell_remaining,
            car._stopped_here,
            dwell_time,
            tuple(p.id for p in car.riders),
            tuple(p.id for p in car.assigned),
        )
        cached = self._base_cache.get(key)
        if cached is not None:
            return cached
        current = list(car.riders) + list(car.assigned)
        finish = simulate_car(car, t, dwell_time=dwell_time)
        cost = self._car_cost(finish, current)
        self._base_cache[key] = cost
        return cost

    def assign(self, passenger: Passenger, cars: Sequence[Elevator], t: int) -> Elevator:
        if len(cars) == 1:
            return cars[0]

        dwell_time = self.config.dwell_time if self.config is not None else 0

        best_car: Elevator | None = None
        best_key: tuple[float, int, int] | None = None

        for car in cars:
            base_cost = self._base_cost(car, t, dwell_time)
            finish_with = simulate_car(car, t, dwell_time=dwell_time, extra_passenger=passenger)
            all_passengers = list(car.riders) + list(car.assigned) + [passenger]
            new_cost = self._car_cost(finish_with, all_passengers)
            marginal_cost = new_cost - base_cost

            key = (marginal_cost, len(car.riders) + len(car.assigned), car.id)
            if best_key is None or key < best_key:
                best_key = key
                best_car = car

        assert best_car is not None
        return best_car
