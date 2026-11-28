"""Available dispatch policies, by name."""

from typing import Callable

from elevator_sim.schedulers.base import Scheduler
from elevator_sim.schedulers.marginal_cost import MarginalCostScheduler, simulate_car
from elevator_sim.schedulers.nearest_car import NearestCarScheduler
from elevator_sim.schedulers.round_robin import RoundRobinScheduler
from elevator_sim.schedulers.zoned import ZonedScheduler

SCHEDULERS: dict[str, Callable[[], Scheduler]] = {
    MarginalCostScheduler.name: MarginalCostScheduler,
    "fair": lambda: MarginalCostScheduler(alpha=2.0),
    NearestCarScheduler.name: NearestCarScheduler,
    RoundRobinScheduler.name: RoundRobinScheduler,
    ZonedScheduler.name: ZonedScheduler,
}


def make_scheduler(
    name: str,
    *,
    alpha: float | None = None,
    num_zones: int | None = None,
) -> Scheduler:
    if num_zones is not None and name != ZonedScheduler.name:
        raise ValueError(f"--zones is only supported for 'zoned', not {name!r}")
    if alpha is not None and name not in (MarginalCostScheduler.name, "fair", ZonedScheduler.name):
        raise ValueError(
            f"--alpha is only supported for 'marginal_cost', 'fair', or 'zoned', not {name!r}"
        )
    if name == ZonedScheduler.name and (num_zones is not None or alpha is not None):
        return ZonedScheduler(num_zones=num_zones, alpha=1.0 if alpha is None else alpha)
    if alpha is not None:
        return MarginalCostScheduler(alpha=alpha)
    try:
        return SCHEDULERS[name]()
    except KeyError:
        raise ValueError(f"unknown scheduler {name!r}; choose from {sorted(SCHEDULERS)}") from None


__all__ = [
    "Scheduler",
    "SCHEDULERS",
    "make_scheduler",
    "MarginalCostScheduler",
    "NearestCarScheduler",
    "RoundRobinScheduler",
    "ZonedScheduler",
    "simulate_car",
]
