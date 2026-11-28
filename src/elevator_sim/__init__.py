"""Destination-dispatch elevator simulator."""

from .elevator import Elevator
from .express import build_elevators, parse_express_specs
from .models import CarMode, Direction, DoorState, EventKind, Passenger, PassengerState, Request
from .requests_io import load_requests
from .safety import (
    SafetyMonitor,
    SafetyViolation,
    ScenarioEvent,
    ScenarioRunner,
    ScenarioType,
    load_scenario,
)
from .schedule import StopSchedule
from .schedulers import (
    SCHEDULERS,
    MarginalCostScheduler,
    NearestCarScheduler,
    RoundRobinScheduler,
    Scheduler,
    ZonedScheduler,
    make_scheduler,
    simulate_car,
)
from .simulation import SimConfig, Simulation, simulate
from .traffic import TRAFFIC_PATTERNS, generate_requests


def main() -> None:
    from .cli import main as cli_main

    raise SystemExit(cli_main())


__all__ = [
    "CarMode", "Direction", "DoorState", "Elevator", "EventKind", "Passenger", "PassengerState",
    "Request", "StopSchedule",
    "SimConfig", "Simulation", "load_requests", "simulate", "main",
    "build_elevators", "parse_express_specs",
    "SafetyMonitor", "SafetyViolation", "ScenarioEvent", "ScenarioRunner", "ScenarioType", "load_scenario",
    "Scheduler", "SCHEDULERS", "make_scheduler",
    "MarginalCostScheduler", "NearestCarScheduler", "RoundRobinScheduler", "ZonedScheduler",
    "simulate_car", "TRAFFIC_PATTERNS", "generate_requests",
]
