import pytest

from elevator_sim.core.simulation import Simulation
from elevator_sim.safety import SafetyMonitor


class InvariantChecker(SafetyMonitor):
    """Thin test wrapper around strict SafetyMonitor."""

    def __init__(self) -> None:
        super().__init__(max_wait=None, strict=True)


@pytest.fixture
def checked():
    """Attach the strict SafetyMonitor to a simulation and run it."""

    def run(sim: Simulation) -> Simulation:
        sim.post_tick_hooks.append(InvariantChecker())
        return sim.run()

    return run
