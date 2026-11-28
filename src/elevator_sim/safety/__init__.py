"""Independent safety layer: physical invariant monitoring and fault/fire scenarios.

Safety features are modeled on real-world standards (ASME A17.1 Phase I fire recall,
NYC DOB out-of-service coverage alarms) for simulation realism, not regulatory compliance.
"""

from elevator_sim.safety.monitor import SafetyMonitor, SafetyViolation
from elevator_sim.safety.scenarios import ScenarioEvent, ScenarioRunner, ScenarioType, load_scenario

__all__ = [
    "SafetyMonitor",
    "SafetyViolation",
    "ScenarioEvent",
    "ScenarioRunner",
    "ScenarioType",
    "load_scenario",
]
