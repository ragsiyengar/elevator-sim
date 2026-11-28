"""Zone-based (sectoring) destination-dispatch scheduler.

Splits non-lobby floors into contiguous bands (zones) and assigns a dedicated group
of cars to each zone. A passenger is routed to the zone owning their non-lobby floor
(destination for lobby departures, source for lobby arrivals and inter-floor trips).
Within that zone, cars are ranked by `MarginalCostScheduler`.

If no eligible car belongs to the target zone (e.g. during an outage or with express
restrictions), the scheduler falls back to all eligible cars.
"""

from typing import TYPE_CHECKING, Sequence

from elevator_sim.core.elevator import Elevator
from elevator_sim.core.models import Passenger
from elevator_sim.schedulers.base import Scheduler
from elevator_sim.schedulers.marginal_cost import MarginalCostScheduler

if TYPE_CHECKING:
    from elevator_sim.core.simulation import SimConfig


class ZonedScheduler(Scheduler):
    """Contiguous floor-band zoning with intra-zone marginal-cost dispatch."""

    name: str = "zoned"

    def __init__(self, num_zones: int | None = None, alpha: float = 1.0) -> None:
        if num_zones is not None and num_zones < 1:
            raise ValueError(f"num_zones must be at least 1, got {num_zones!r}")
        self.requested_zones = num_zones
        self.alpha = float(alpha)
        self._inner = MarginalCostScheduler(alpha=alpha)

        parts = ["zoned"]
        if num_zones is not None:
            parts.append(f"z{num_zones}")
        if self.alpha != 1.0:
            parts.append(f"a{self.alpha:g}")
        self.name = "_".join(parts)

        self._num_zones: int = 1
        self._num_elevators: int = 1
        self._lobby: int = 1
        self._floor_to_zone: dict[int, int] = {}
        self._zone_bounds: list[tuple[int, int]] = []

    def setup(self, config: "SimConfig") -> None:
        super().setup(config)
        self._inner.setup(config)
        self._num_elevators = config.num_elevators
        self._lobby = config.start_floor

        non_lobby = [f for f in range(1, config.num_floors + 1) if f != self._lobby]
        if self.requested_zones is not None:
            z = min(self.requested_zones, config.num_elevators, len(non_lobby))
        elif config.num_elevators <= 3:
            z = min(config.num_elevators, len(non_lobby))
        else:
            # 2+ cars per zone so intra-zone marginal-cost dispatch still has choice.
            z = min(max(2, config.num_elevators // 2), len(non_lobby))
        self._num_zones = max(1, z)

        self._floor_to_zone = {}
        self._zone_bounds = []
        n = len(non_lobby)
        base, rem = divmod(n, self._num_zones)
        idx = 0
        for zone in range(self._num_zones):
            size = base + (1 if zone < rem else 0)
            band = non_lobby[idx : idx + size]
            idx += size
            for f in band:
                self._floor_to_zone[f] = zone
            if band:
                self._zone_bounds.append((band[0], band[-1]))

    @property
    def num_zones(self) -> int:
        return self._num_zones

    def zone_ranges(self) -> list[tuple[int, int]]:
        """Inclusive (low, high) non-lobby floor bounds for each zone."""
        return list(self._zone_bounds)

    def zone_for_floor(self, floor: int) -> int:
        if floor in self._floor_to_zone:
            return self._floor_to_zone[floor]
        return 0

    def zone_for_passenger(self, passenger: Passenger) -> int:
        target_floor = passenger.dest if passenger.source == self._lobby else passenger.source
        return self.zone_for_floor(target_floor)

    def zone_for_car(self, car: Elevator) -> int:
        if 0 <= car.id < self._num_elevators:
            return (car.id * self._num_zones) // self._num_elevators
        return car.id % self._num_zones

    def assign(self, passenger: Passenger, cars: Sequence[Elevator], t: int) -> Elevator:
        if len(cars) == 1:
            return cars[0]

        if self._floor_to_zone:
            target_zone = self.zone_for_passenger(passenger)
            zone_cars = [c for c in cars if self.zone_for_car(c) == target_zone]
            if zone_cars:
                return self._inner.assign(passenger, zone_cars, t)

        # Fallback if setup() wasn't called or the target zone has no eligible cars.
        return self._inner.assign(passenger, cars, t)
