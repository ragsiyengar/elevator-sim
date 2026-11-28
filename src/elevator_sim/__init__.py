"""Destination-dispatch elevator simulator."""

from elevator_sim.analytics import TRAFFIC_PATTERNS, generate_requests
from elevator_sim.core import (
    CarMode,
    Direction,
    DoorState,
    Elevator,
    EventKind,
    Passenger,
    PassengerState,
    Request,
    SimConfig,
    Simulation,
    StopSchedule,
    build_elevators,
    load_requests,
    parse_express_specs,
    simulate,
)
from elevator_sim.realtime import (
    Assignment,
    LiveInputHandler,
    LiveRunner,
    RejectionReason,
    RejectionRecord,
    SubmissionResult,
    TickSnapshot,
)
from elevator_sim.safety import (
    SafetyMonitor,
    SafetyViolation,
    ScenarioEvent,
    ScenarioRunner,
    ScenarioType,
    load_scenario,
)
from elevator_sim.schedulers import (
    SCHEDULERS,
    MarginalCostScheduler,
    NearestCarScheduler,
    RoundRobinScheduler,
    Scheduler,
    ZonedScheduler,
    make_scheduler,
    simulate_car,
)


def main() -> None:
    from elevator_sim.cli import main as cli_main

    raise SystemExit(cli_main())


__all__ = [
    "CarMode", "Direction", "DoorState", "Elevator", "EventKind", "Passenger", "PassengerState",
    "Request", "StopSchedule",
    "SimConfig", "Simulation", "load_requests", "simulate", "main",
    "build_elevators", "parse_express_specs",
    "Assignment", "LiveInputHandler", "LiveRunner", "RejectionReason", "RejectionRecord",
    "SubmissionResult", "TickSnapshot",
    "SafetyMonitor", "SafetyViolation", "ScenarioEvent", "ScenarioRunner", "ScenarioType", "load_scenario",
    "Scheduler", "SCHEDULERS", "make_scheduler",
    "MarginalCostScheduler", "NearestCarScheduler", "RoundRobinScheduler", "ZonedScheduler",
    "simulate_car", "TRAFFIC_PATTERNS", "generate_requests",
]
