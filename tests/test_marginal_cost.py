"""Unit tests for MarginalCostScheduler and simulate_car."""

import pytest

from elevator_sim import (
    CarMode,
    Direction,
    Elevator,
    MarginalCostScheduler,
    Passenger,
    Request,
    SimConfig,
    Simulation,
    generate_requests,
    simulate_car,
)

SAMPLE = [
    Request(0, "passenger1", 1, 51),
    Request(0, "passenger2", 1, 37),
    Request(10, "passenger3", 20, 1),
]


def _snapshot_car(car: Elevator) -> dict:
    return {
        "id": car.id,
        "capacity": car.capacity,
        "floor": car.floor,
        "direction": car.direction,
        "mode": car.mode,
        "served_floors": car.served_floors,
        "dwell_remaining": car.dwell_remaining,
        "stopped_here": car._stopped_here,
        "denied_ids": set(car._denied_ids),
        "metrics": (
            car.floors_travelled,
            car.stops,
            car.passengers_served,
            car.max_load,
            car.ticks_moving,
            car.ticks_stopped,
            car.capacity_denials,
        ),
        "riders": [
            (p.id, p.source, p.dest, p.request_time, p.car_id, p.assign_time,
             p.board_time, p.arrival_time, p.reassignments)
            for p in car.riders
        ],
        "assigned": [
            (p.id, p.source, p.dest, p.request_time, p.car_id, p.assign_time,
             p.board_time, p.arrival_time, p.reassignments)
            for p in car.assigned
        ],
    }


def _snapshot_passenger(p: Passenger) -> tuple:
    return (
        p.id, p.source, p.dest, p.request_time, p.car_id, p.assign_time,
        p.board_time, p.arrival_time, p.reassignments,
    )


def test_constructor_names_and_validation():
    assert MarginalCostScheduler().name == "marginal_cost"
    assert MarginalCostScheduler(alpha=1.0).name == "marginal_cost"
    assert MarginalCostScheduler(alpha=2.0).name == "marginal_cost_a2"
    assert MarginalCostScheduler(alpha=1.5).name == "marginal_cost_a1.5"

    for bad in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            MarginalCostScheduler(alpha=bad)


def test_no_side_effects():
    """assign() must never mutate live Elevator or Passenger objects."""
    r0 = Passenger("r0", source=1, dest=12, request_time=0, car_id=0, assign_time=0, board_time=0)
    a0 = Passenger("a0", source=8, dest=2, request_time=3, car_id=0, assign_time=3)
    car0 = Elevator(
        id=0, capacity=4, floor=5, direction=Direction.UP,
        riders=[r0], assigned=[a0], dwell_remaining=1, _stopped_here=True,
    )

    r1 = Passenger("r1", source=10, dest=3, request_time=1, car_id=1, assign_time=1, board_time=2)
    car1 = Elevator(id=1, capacity=2, floor=7, direction=Direction.DOWN, riders=[r1])

    incoming = Passenger("new", source=6, dest=15, request_time=5)

    before_cars = [_snapshot_car(car0), _snapshot_car(car1)]
    before_incoming = _snapshot_passenger(incoming)

    sched = MarginalCostScheduler(alpha=2.0)
    sched.setup(SimConfig(num_elevators=2, num_floors=20, capacity=4, dwell_time=1))
    chosen = sched.assign(incoming, [car0, car1], t=5)

    assert chosen in (car0, car1)
    assert [_snapshot_car(car0), _snapshot_car(car1)] == before_cars
    assert _snapshot_passenger(incoming) == before_incoming


def test_destination_batching_with_dwell():
    """When two cars are equidistant, prefer the one already stopping at passenger.dest."""
    # Both cars at floor 2 going UP with 1 rider each.
    # Car 0 is already stopping at floor 10; Car 1 goes to floor 15 (would add a new stop at 10).
    car0 = Elevator(
        id=0, capacity=4, floor=2, direction=Direction.UP,
        riders=[Passenger("r0", source=1, dest=10, request_time=0, board_time=0)],
    )
    car1 = Elevator(
        id=1, capacity=4, floor=2, direction=Direction.UP,
        riders=[Passenger("r1", source=1, dest=15, request_time=0, board_time=0)],
    )
    # Give car1 lower id? No, test both car orderings to rule out tie-breaking by id!
    car_other = Elevator(
        id=0, capacity=4, floor=2, direction=Direction.UP,
        riders=[Passenger("r1", source=1, dest=15, request_time=0, board_time=0)],
    )
    car_match = Elevator(
        id=1, capacity=4, floor=2, direction=Direction.UP,
        riders=[Passenger("r0", source=1, dest=10, request_time=0, board_time=0)],
    )

    p = Passenger("p", source=5, dest=10, request_time=1)
    sched = MarginalCostScheduler(alpha=1.0)
    sched.setup(SimConfig(num_elevators=2, num_floors=20, capacity=4, dwell_time=1))

    # Even though car_other has the lower car id (0 < 1), car_match wins because
    # dropping p off at floor 10 shares r0's stop and saves 1 dwell tick on r1.
    assert sched.assign(p, [car_other, car_match], t=1) is car_match
    assert sched.assign(p, [car0, car1], t=1) is car0


def test_destination_batching_sweep_alignment_zero_dwell():
    """Even with dwell_time=0, prefer a car whose sweep already reaches passenger.dest."""
    # Both cars at floor 10 going UP with a return-sweep pickup waiting at their turnaround.
    # Car 0 turns around at floor 12 (taking p to 15 delays w0 by 6 ticks).
    # Car 1 already turns around at floor 15 (taking p to 15 adds 0 delay to w1).
    car0 = Elevator(
        id=0, capacity=4, floor=10, direction=Direction.UP,
        riders=[Passenger("r0", source=1, dest=12, request_time=0, board_time=0)],
        assigned=[Passenger("w0", source=12, dest=1, request_time=5)],
    )
    car1 = Elevator(
        id=1, capacity=4, floor=10, direction=Direction.UP,
        riders=[Passenger("r1", source=1, dest=15, request_time=0, board_time=0)],
        assigned=[Passenger("w1", source=15, dest=1, request_time=5)],
    )

    p = Passenger("p", source=10, dest=15, request_time=10)
    sched = MarginalCostScheduler(alpha=1.0)
    sched.setup(SimConfig(num_elevators=2, num_floors=20, capacity=4, dwell_time=0))

    # Car 1 has higher id (1 > 0) yet wins decisively because it avoids extending Car 0's sweep.
    assert sched.assign(p, [car0, car1], t=10) is car1


def test_fairness_knob_protects_waiting_passenger():
    """With alpha=2.0, avoids delaying an already-waiting passenger compared to alpha=1.0."""
    # At t=50:
    # Car 0 is at floor 10 going UP to drop r0 at 15, then picking up w0 (waiting since t=0!)
    # at floor 15 going to floor 1.
    #   - Baseline: r0 (wait 0, travel 14), w0 (boards at 55, wait 55, travel 14).
    #   - Taking p (10 -> 18, req=50): p has wait 0, travel 8; w0 boards at 61 (wait 61, +6).
    #     alpha=1.0 marginal cost: 8 + (61 - 55) = 14.
    #     alpha=2.0 marginal cost: (0^2 + 8) + (61^2 - 55^2) = 8 + 696 = 704.
    # Car 1 is idle at floor 1.
    #   - Taking p (10 -> 18, req=50): travels 1 -> 10 -> 18, boards at 59 (wait 9), arrives at 67 (travel 8).
    #     alpha=1.0 marginal cost: 9 + 8 = 17 (> 14 -> Car 0 wins for pure efficiency).
    #     alpha=2.0 marginal cost: 9^2 + 8 = 89 (< 704 -> Car 1 wins for fairness).
    car0 = Elevator(
        id=0, capacity=4, floor=10, direction=Direction.UP,
        riders=[Passenger("r0", source=1, dest=15, request_time=41, board_time=41)],
        assigned=[Passenger("w0", source=15, dest=1, request_time=0)],
    )
    car1 = Elevator(id=1, capacity=4, floor=1, direction=Direction.IDLE)
    p = Passenger("p", source=10, dest=18, request_time=50)

    cfg = SimConfig(num_elevators=2, num_floors=20, capacity=4, dwell_time=0)
    eff = MarginalCostScheduler(alpha=1.0)
    eff.setup(cfg)
    fair = MarginalCostScheduler(alpha=2.0)
    fair.setup(cfg)

    assert eff.assign(p, [car0, car1], t=50) is car0
    assert fair.assign(p, [car0, car1], t=50) is car1


def test_capacity_respect_avoids_full_car():
    """Rollout respects capacity and avoids a closer car that cannot board immediately."""
    # Capacity = 1.
    # Car 0 is right at floor 1 going UP, but already full (carrying r0 to floor 10).
    #   Taking p (1 -> 5): must go 1 -> 10 -> 1 -> 5 -> finish_time = 22.
    # Car 1 is idle at floor 4 with room.
    #   Taking p (1 -> 5): goes 4 -> 1 -> 5 -> finish_time = 7.
    car0 = Elevator(
        id=0, capacity=1, floor=1, direction=Direction.UP,
        riders=[Passenger("r0", source=1, dest=10, request_time=0, board_time=0)],
    )
    car1 = Elevator(id=1, capacity=1, floor=4, direction=Direction.IDLE)
    p = Passenger("p", source=1, dest=5, request_time=0)

    sched = MarginalCostScheduler(alpha=1.0)
    sched.setup(SimConfig(num_elevators=2, num_floors=10, capacity=1, dwell_time=0))

    assert sched.assign(p, [car0, car1], t=0) is car1


def test_simulate_car_matches_engine_and_enforces_tick_cap():
    car = Elevator(
        id=0, capacity=1, floor=1, direction=Direction.IDLE,
        assigned=[Passenger("a", 1, 5, 0), Passenger("b", 1, 5, 0)],
    )
    times = simulate_car(car, t=0, dwell_time=1)

    sim = Simulation(
        SimConfig(num_elevators=1, num_floors=5, capacity=1, dwell_time=1),
        MarginalCostScheduler(),
        [Request(0, "a", 1, 5), Request(0, "b", 1, 5)],
    ).run()
    assert times == {pid: p.arrival_time for pid, p in sim.passengers.items()}

    # Defensive tick cap triggers cleanly if exceeded.
    with pytest.raises(RuntimeError, match="exceeded"):
        simulate_car(car, t=0, dwell_time=1, max_ticks=3)

    # Out-of-service car cannot be rolled out.
    broken = Elevator(id=0, capacity=2, mode=CarMode.OUT_OF_SERVICE, assigned=[Passenger("a", 1, 5, 0)])
    with pytest.raises(RuntimeError, match="out-of-service"):
        simulate_car(broken, t=0)


@pytest.mark.parametrize("alpha", [1.0, 2.0])
def test_sample_input_numbers_preserved(checked, alpha):
    sim1 = checked(Simulation(SimConfig(num_elevators=1, num_floors=60), MarginalCostScheduler(alpha), SAMPLE))
    p3 = sim1.passengers["passenger3"]
    assert (p3.wait_time, p3.total_time) == (71, 90)

    sim2 = checked(Simulation(SimConfig(num_elevators=2, num_floors=60), MarginalCostScheduler(alpha), SAMPLE))
    p3_2 = sim2.passengers["passenger3"]
    assert (p3_2.wait_time, p3_2.total_time) == (43, 62)


def test_cost_penalizes_wait_not_ride_length():
    """alpha applies to wait time only; ride time stays linear."""
    sched = MarginalCostScheduler(alpha=2.0)
    long_ride = Passenger("a", source=1, dest=50, request_time=0, board_time=3, arrival_time=52)
    short_ride = Passenger("b", source=1, dest=3, request_time=0, board_time=3, arrival_time=5)
    # wait 3 -> 9, plus travel 49 / 2
    assert sched._car_cost([long_ride]) == 9 + 49
    assert sched._car_cost([short_ride]) == 9 + 2
    # alpha=1 is plain total time (wait + travel)
    assert MarginalCostScheduler(alpha=1.0)._car_cost([long_ride, short_ride]) == 52 + 5


def test_higher_alpha_reduces_max_wait_under_load():
    """End-to-end: the fairness knob should cut the worst wait in a congested up-peak."""
    reqs = generate_requests("up_peak", 500, 60, rate=0.75, seed=0)
    cfg = SimConfig(num_elevators=8, num_floors=60, capacity=12, dwell_time=1)

    def max_wait(alpha):
        sim = Simulation(cfg, MarginalCostScheduler(alpha=alpha), reqs).run()
        return max(p.wait_time for p in sim.passengers.values())

    assert max_wait(2.0) < max_wait(1.0)
