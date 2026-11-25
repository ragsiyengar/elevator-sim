"""Unit tests for ZonedScheduler."""

import pytest

from elevator_sim import (
    CarMode,
    Direction,
    Elevator,
    Passenger,
    Request,
    SimConfig,
    Simulation,
    ZonedScheduler,
)


def test_constructor_names_and_validation():
    assert ZonedScheduler().name == "zoned"
    assert ZonedScheduler(num_zones=3).name == "zoned_z3"
    assert ZonedScheduler(alpha=2.0).name == "zoned_a2"
    assert ZonedScheduler(num_zones=4, alpha=2.0).name == "zoned_z4_a2"

    for bad in (0, -2):
        with pytest.raises(ValueError):
            ZonedScheduler(num_zones=bad)
    with pytest.raises(ValueError):
        ZonedScheduler(alpha=0.0)


def test_floor_partitioning_is_contiguous_and_complete():
    # 8 cars, 60 floors -> auto 4 zones of 2 cars covering floors 2..60 contiguously.
    sched = ZonedScheduler()
    sched.setup(SimConfig(num_elevators=8, num_floors=60))
    assert sched.num_zones == 4
    bounds = sched.zone_ranges()
    assert len(bounds) == 4
    assert bounds[0][0] == 2
    assert bounds[-1][1] == 60
    for (_, hi), (lo_next, _) in zip(bounds, bounds[1:]):
        assert lo_next == hi + 1

    # Cars split evenly: 2 cars per zone.
    car_zones = [sched.zone_for_car(Elevator(id=i, capacity=10)) for i in range(8)]
    assert car_zones == [0, 0, 1, 1, 2, 2, 3, 3]


def test_zone_count_clamps_to_cars_and_floors():
    # Requesting 10 zones with 3 cars clamps to 3 zones.
    s1 = ZonedScheduler(num_zones=10)
    s1.setup(SimConfig(num_elevators=3, num_floors=20))
    assert s1.num_zones == 3

    # 2-floor building has only 1 non-lobby floor -> clamps to 1 zone.
    s2 = ZonedScheduler(num_zones=4)
    s2.setup(SimConfig(num_elevators=4, num_floors=2))
    assert s2.num_zones == 1


def test_routes_lobby_and_upper_trips_to_matching_zone():
    # 2 cars, 60 floors -> Zone 0 (E0): floors 2..31, Zone 1 (E1): floors 32..60.
    sched = ZonedScheduler(num_zones=2)
    sched.setup(SimConfig(num_elevators=2, num_floors=60))
    c0 = Elevator(id=0, capacity=4, floor=1, direction=Direction.IDLE)
    c1 = Elevator(id=1, capacity=4, floor=50, direction=Direction.IDLE)

    # Lobby -> high floor goes to Zone 1 (c1), even though c0 is right at floor 1.
    assert sched.assign(Passenger("p_hi", 1, 55, 0), [c0, c1], t=0) is c1
    # Lobby -> low floor goes to Zone 0 (c0).
    assert sched.assign(Passenger("p_lo", 1, 10, 0), [c0, c1], t=0) is c0
    # Upper -> lobby uses origin floor's zone.
    assert sched.assign(Passenger("p_down_hi", 45, 1, 0), [c0, c1], t=0) is c1
    assert sched.assign(Passenger("p_down_lo", 15, 1, 0), [c0, c1], t=0) is c0
    # Inter-floor uses origin floor's zone.
    assert sched.assign(Passenger("p_inter", 40, 5, 0), [c0, c1], t=0) is c1


def test_intra_zone_uses_marginal_cost_and_respects_capacity():
    # 4 cars, 40 floors -> Zone 0 has E0 & E1 (floors 2..21), Zone 1 has E2 & E3 (floors 22..40).
    sched = ZonedScheduler(num_zones=2)
    sched.setup(SimConfig(num_elevators=4, num_floors=40, capacity=1))

    # In Zone 0: E0 is at floor 1 but FULL; E1 is idle at floor 5 with space.
    # In Zone 1: E2 is idle at floor 1 (closer than E1, but wrong zone!).
    e0 = Elevator(
        id=0, capacity=1, floor=1, direction=Direction.UP,
        riders=[Passenger("r0", 1, 20, 0, board_time=0)],
    )
    e1 = Elevator(id=1, capacity=1, floor=5, direction=Direction.IDLE)
    e2 = Elevator(id=2, capacity=1, floor=1, direction=Direction.IDLE)
    e3 = Elevator(id=3, capacity=1, floor=30, direction=Direction.IDLE)

    p = Passenger("p", 1, 10, 0)  # belongs to Zone 0
    # Must stay in Zone 0 (ignoring E2) AND pick E1 over full E0 via marginal cost.
    assert sched.assign(p, [e0, e1, e2, e3], t=0) is e1


def test_fallback_when_target_zone_has_no_eligible_cars(checked):
    # E0 owns Zone 0 (low-rise) and is OUT_OF_SERVICE; E1 owns Zone 1 (high-rise).
    # Low-rise passenger must still be served by falling back to E1.
    e0 = Elevator(id=0, capacity=4, mode=CarMode.OUT_OF_SERVICE)
    e1 = Elevator(id=1, capacity=4, mode=CarMode.NORMAL)
    sim = checked(Simulation(
        SimConfig(num_elevators=2, num_floors=20, capacity=4),
        ZonedScheduler(num_zones=2),
        [Request(0, "low", 1, 5), Request(0, "high", 1, 18)],
        elevators=[e0, e1],
    ))
    assert sim.passengers["low"].delivered and sim.passengers["low"].car_id == 1
    assert sim.passengers["high"].delivered and sim.passengers["high"].car_id == 1


def test_sample_input_two_cars_zoned(checked):
    # With 2 zones (2..31 and 32..60), E1 handles both high-rise lobby departures (37, 51)
    # while E0 stays in low-rise and immediately serves passenger3 (20 -> 1) at t=10!
    sample = [
        Request(0, "passenger1", 1, 51),
        Request(0, "passenger2", 1, 37),
        Request(10, "passenger3", 20, 1),
    ]
    sim = checked(Simulation(SimConfig(num_elevators=2, num_floors=60), ZonedScheduler(), sample))
    assert sim.passengers["passenger1"].car_id == 1
    assert sim.passengers["passenger2"].car_id == 1
    assert sim.passengers["passenger3"].car_id == 0
    assert (sim.passengers["passenger3"].wait_time, sim.passengers["passenger3"].total_time) == (19, 38)
