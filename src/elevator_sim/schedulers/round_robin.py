"""Round robin: hand passengers to cars in turn. A baseline that ignores car state."""

from typing import Sequence

from elevator_sim.core.elevator import Elevator
from elevator_sim.core.models import Passenger
from elevator_sim.schedulers.base import Scheduler


class RoundRobinScheduler(Scheduler):
    name = "round_robin"

    def __init__(self) -> None:
        self._next = 0

    def assign(self, passenger: Passenger, cars: Sequence[Elevator], t: int) -> Elevator:
        # Walk forward from the pointer to the next eligible car, by car id.
        ordered = sorted(cars, key=lambda c: c.id)
        for car in ordered:
            if car.id >= self._next:
                break
        else:
            car = ordered[0]
        self._next = car.id + 1
        return car
