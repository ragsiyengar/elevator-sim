"""Scheduler interface: decides which car a new passenger is assigned to."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Sequence

from ..core.elevator import Elevator
from ..core.models import Passenger

if TYPE_CHECKING:
    from ..core.simulation import SimConfig


class Scheduler(ABC):
    """Dispatch policy.

    The simulation calls `assign` once per new passenger, at the tick their request
    arrives, passing only cars that are able to take them (in NORMAL mode and serving
    both the source and destination floors). The scheduler never sees future requests.
    """

    name: str = "base"
    config: "SimConfig | None" = None

    def setup(self, config: "SimConfig") -> None:
        """Called once before the run, so a scheduler can read capacity, dwell time, etc."""
        self.config = config

    @abstractmethod
    def assign(self, passenger: Passenger, cars: Sequence[Elevator], t: int) -> Elevator:
        """Return the car (from `cars`, never empty) that should serve `passenger`."""
