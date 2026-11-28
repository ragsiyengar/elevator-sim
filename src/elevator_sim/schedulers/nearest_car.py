"""Nearest car: assign to the car with the shortest estimated time to reach the passenger.

The estimate is direction-aware (the classic "figure of suitability" idea):
  * idle car                      -> straight-line distance
  * car already heading toward the passenger, in the passenger's direction
                                  -> straight-line distance (it can pick them up on the way)
  * otherwise                     -> distance to the far end of the car's current sweep,
                                     then back to the passenger
Ties go to the less busy car, then the lower car id.
"""

from typing import Sequence

from elevator_sim.core.elevator import Elevator
from elevator_sim.core.models import Direction, Passenger
from elevator_sim.schedulers.base import Scheduler


def pickup_eta(car: Elevator, p: Passenger) -> int:
    d = p.source - car.floor
    if car.direction == Direction.IDLE or not car.has_work:
        return abs(d)
    on_the_way = d * car.direction >= 0 and p.direction == car.direction
    if on_the_way:
        return abs(d)
    ahead = [f for f in car.targets() if (f - car.floor) * car.direction > 0]
    turn = (max(ahead) if car.direction == Direction.UP else min(ahead)) if ahead else car.floor
    return abs(turn - car.floor) + abs(turn - p.source)


class NearestCarScheduler(Scheduler):
    name = "nearest"

    def assign(self, passenger: Passenger, cars: Sequence[Elevator], t: int) -> Elevator:
        return min(
            cars,
            key=lambda c: (pickup_eta(c, passenger), c.load + c.assigned_count, c.id),
        )
