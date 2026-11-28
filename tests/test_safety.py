"""Tests for SafetyMonitor, breakdown/inspection outages, fire recall, and coverage alarms."""

from pathlib import Path

import pytest

from elevator_sim import (
    CarMode,
    Elevator,
    MarginalCostScheduler,
    Request,
    SafetyMonitor,
    SafetyViolation,
    ScenarioEvent,
    ScenarioRunner,
    SimConfig,
    Simulation,
    load_scenario,
    make_scheduler,
)
from elevator_sim.analytics.stats import format_summary, summarize


class _TeleportCar(Elevator):
    """Broken car that jumps 2 floors in a single tick."""

    def step(self, t: int, dwell_time: int = 0):
        self.floor += 2
        return []


class _OverloadCar(Elevator):
    """Broken car that ignores its capacity limit."""

    def service_floor(self, t: int):
        saved = self.capacity
        self.capacity = 999
        events = super().service_floor(t)
        self.capacity = saved
        return events


def test_safety_monitor_catches_teleport_and_overload():
    # 1. Strict mode raises SafetyViolation on teleporting car.
    sim = Simulation(
        SimConfig(num_elevators=1, num_floors=10, capacity=2),
        MarginalCostScheduler(),
        [Request(0, "a", 1, 8)],
        elevators=[_TeleportCar(id=0, capacity=2)],
    )
    sim.post_tick_hooks.append(SafetyMonitor(strict=True))
    with pytest.raises(SafetyViolation, match="more than one floor"):
        sim.run()

    # 2. Lenient mode records violation without raising on overloaded car.
    sim2 = Simulation(
        SimConfig(num_elevators=1, num_floors=10, capacity=1),
        MarginalCostScheduler(),
        [Request(0, "a", 1, 5), Request(0, "b", 1, 5)],
        elevators=[_OverloadCar(id=0, capacity=1)],
    )
    mon = SafetyMonitor(strict=False)
    sim2.post_tick_hooks.append(mon)
    sim2.run()
    assert any("overloaded" in v for v in mon.violations)
    assert summarize(sim2)["safety"]["violations"] >= 1


def test_starvation_guard_fires_once_per_passenger():
    reqs = [Request(0, "a", 1, 30), Request(1, "b", 15, 1)]
    sim = Simulation(SimConfig(num_elevators=1, num_floors=30), MarginalCostScheduler(), reqs)
    mon = SafetyMonitor(max_wait=10, strict=True)
    sim.post_tick_hooks.append(mon)
    sim.run()

    assert [pid for _, pid, _ in mon.wait_alarms] == ["b"]
    summary = summarize(sim)
    assert summary["safety"]["wait_alarms"] == 1
    assert "wait alarm" in " ".join(summary["observations"]).lower()


def test_breakdown_sticks_riders_and_reassigns_waiting(checked):
    # E0 carries r0 (1 -> 20) and breaks down at t=5 until t=25 while r0 is on board.
    # At t=2, w1 calls (10 -> 20) and gets assigned; when E0 breaks down (if assigned to E0)
    # or when E0 has waiting passengers, they get reassigned to E1.
    reqs = [
        Request(0, "r0", 1, 20),
        Request(2, "w1", 8, 20),
        Request(3, "w2", 12, 20),
    ]
    sim = Simulation(SimConfig(num_elevators=2, num_floors=20, capacity=4), MarginalCostScheduler(), reqs)
    # Force w1 onto E0 at t=2? Even simpler: use 1 breakdown on car 0 after assigning w1 there.
    sim.pre_tick_hooks.append(ScenarioRunner([ScenarioEvent("breakdown", car=0, start=5, end=25)]))
    checked(sim)

    r0 = sim.passengers["r0"]
    assert r0.delivered
    assert r0.stuck_ticks == 20  # stuck from t=5..24 inclusive
    assert all(p.delivered for p in sim.passengers.values())
    summary = summarize(sim)
    assert summary["safety"]["stuck_passengers"] >= 1
    assert summary["safety"]["max_stuck_ticks"] == 20


def test_breakdown_reassigns_waiting_passengers_to_healthy_car(checked):
    # Put both a rider and a waiting passenger on E0, then break down E0 before pickup.
    reqs = [
        Request(0, "rider", 1, 20),
        Request(0, "waiter", 10, 20),
    ]
    # Single-car assignment for waiter onto E0? Let's make E1 start at floor 20 so E0 wins waiter at t=0.
    cars = [Elevator(id=0, capacity=4, floor=1), Elevator(id=1, capacity=4, floor=20)]
    sim = Simulation(
        SimConfig(num_elevators=2, num_floors=20, capacity=4),
        MarginalCostScheduler(),
        reqs,
        elevators=cars,
    )
    sim.pre_tick_hooks.append(ScenarioRunner([ScenarioEvent("breakdown", car=0, start=3, end=40)]))
    checked(sim)

    waiter = sim.passengers["waiter"]
    assert waiter.delivered
    assert waiter.reassignments == 1
    assert waiter.car_id == 1
    assert sim.passengers["rider"].stuck_ticks == 37


def test_inspection_drains_onboard_riders_without_sticking_them(checked):
    reqs = [Request(0, "r0", 1, 15), Request(4, "p1", 1, 10)]
    sim = Simulation(SimConfig(num_elevators=2, num_floors=20, capacity=4), MarginalCostScheduler(), reqs)
    sim.pre_tick_hooks.append(ScenarioRunner([ScenarioEvent("inspection", car=0, start=3, end=40)]))
    checked(sim)

    r0 = sim.passengers["r0"]
    assert r0.delivered
    assert r0.stuck_ticks == 0  # drained cleanly, never stuck
    assert r0.arrival_time == 14
    assert sim.passengers["p1"].car_id == 1  # E0 rejected new assignments while draining/out


def test_fire_recall_evacuates_nonstop_within_n_ticks_and_resumes(checked):
    # r0 boards E0 at t=0 going 1 -> 30. At t=15 (E0 is at floor 16), fire recall fires to floor 1.
    # During recall [15, 50), p_during arrives at t=20 and must NOT board until all-clear at t=50.
    reqs = [
        Request(0, "r0", 1, 30),
        Request(20, "p_during", 5, 15),
    ]
    sim = Simulation(SimConfig(num_elevators=2, num_floors=30, capacity=4), MarginalCostScheduler(), reqs)
    runner = ScenarioRunner([ScenarioEvent("fire", start=15, end=50, recall_floor=1)])
    sim.pre_tick_hooks.append(runner)
    checked(sim)

    r0 = sim.passengers["r0"]
    p_during = sim.passengers["p_during"]

    # r0 was onboard at floor 16 at t=15 -> reaches floor 1 at t=30 (15 ticks <= 30 floors) and evacuates.
    assert r0.evacuated and not r0.delivered
    assert r0.evacuation_time == 30
    assert runner.fire_recall_durations == [15]
    assert runner.fire_recall_durations[0] <= 30

    # No boarding happened during fire recall [15, 50).
    for e in sim.events:
        if e.kind == "board":
            assert not (15 <= e.time < 50)

    # p_during was delivered after all-clear at t=50.
    assert p_during.delivered and not p_during.evacuated
    assert p_during.board_time >= 50

    summary = summarize(sim)
    assert summary["delivered"] == 1
    assert summary["evacuated"] == 1
    assert summary["safety"]["no_service_alarms"] >= 1
    assert summary["safety"]["fire_recall_ticks"] == [15]
    text = format_summary(summary)
    assert "Safety:" in text and "evacuated=1" in text


def test_coverage_alarm_on_lone_car_outage(checked):
    sim = Simulation(
        SimConfig(num_elevators=1, num_floors=10, capacity=4),
        MarginalCostScheduler(),
        [Request(0, "a", 1, 10)],
    )
    sim.pre_tick_hooks.append(ScenarioRunner([ScenarioEvent("breakdown", car=0, start=2, end=10)]))
    checked(sim)
    assert summarize(sim)["safety"]["no_service_alarms"] == 1


@pytest.mark.parametrize("name", ["one_car_down.json", "inspection.json", "fire_drill.json"])
def test_bundled_scenario_json_files_load(name):
    path = Path(__file__).resolve().parent.parent / "scenarios" / name
    events = load_scenario(path)
    assert len(events) >= 1


def test_overlapping_breakdowns_keep_car_down_until_last_window_ends():
    reqs = [Request(i * 5, f"p{i}", 1, 9) for i in range(20)]
    sim = Simulation(SimConfig(num_elevators=1, num_floors=10), make_scheduler("nearest"), reqs)
    runner = ScenarioRunner([
        ScenarioEvent("breakdown", start=10, end=20, car=0),
        ScenarioEvent("breakdown", start=15, end=60, car=0),
    ])
    sim.pre_tick_hooks.append(runner)
    modes = {}
    sim.post_tick_hooks.append(lambda s, t: modes.__setitem__(t, s.elevators[0].mode))
    sim.post_tick_hooks.append(SafetyMonitor(strict=True))
    sim.run()
    assert all(modes[t] is CarMode.OUT_OF_SERVICE for t in range(10, 60))
    assert modes[60] is CarMode.NORMAL


def test_overlapping_inspections_keep_car_parked_until_last_window_ends():
    sim = Simulation(
        SimConfig(num_elevators=2, num_floors=10),
        make_scheduler("nearest"),
        [Request(0, "a", 1, 5), Request(70, "b", 1, 5)],
    )
    sim.pre_tick_hooks.append(ScenarioRunner([
        ScenarioEvent("inspection", start=10, end=20, car=1),
        ScenarioEvent("inspection", start=15, end=50, car=1),
    ]))
    modes = {}
    sim.post_tick_hooks.append(lambda s, t: modes.__setitem__(t, s.elevators[1].mode))
    sim.run()
    assert all(modes[t] is CarMode.OUT_OF_SERVICE for t in range(10, 50))
    assert modes[50] is CarMode.NORMAL


def test_overlapping_fire_windows_keep_recall_until_last_ends():
    sim = Simulation(
        SimConfig(num_elevators=2, num_floors=10),
        make_scheduler("nearest"),
        [Request(0, "a", 1, 5), Request(40, "b", 1, 5)],
    )
    sim.pre_tick_hooks.append(ScenarioRunner([
        ScenarioEvent("fire", start=10, end=20, recall_floor=1),
        ScenarioEvent("fire", start=15, end=35, recall_floor=1),
    ]))
    modes = {}
    sim.post_tick_hooks.append(lambda s, t: modes.__setitem__(t, s.elevators[0].mode))
    sim.post_tick_hooks.append(SafetyMonitor(strict=True))
    sim.run()
    assert all(modes[t] is CarMode.FIRE_RECALL for t in range(10, 35))
    assert modes[35] is CarMode.NORMAL
