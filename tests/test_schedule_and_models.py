"""Unit tests for StopSchedule, StrEnum states, Elevator encapsulation, and event-jumping parity."""

import pytest

from elevator_sim import (
    CarMode,
    Direction,
    DoorState,
    Elevator,
    EventKind,
    MarginalCostScheduler,
    Passenger,
    PassengerState,
    Request,
    ScenarioType,
    SimConfig,
    Simulation,
    StopSchedule,
    simulate_car,
)


def test_stop_schedule_refcounts_lazy_deletion_and_nearest():
    sched = StopSchedule(cursor=10)
    assert not sched
    assert len(sched) == 0
    assert sched.next_up() is None
    assert sched.next_down() is None
    assert sched.nearest() is None

    sched.add(15)
    sched.add(15)
    sched.add(5)
    sched.add(10)
    assert len(sched) == 3
    assert sched.floors() == {5, 10, 15}
    assert sched.has_floor(10)
    assert sched.next_up() == 15
    assert sched.next_down() == 5
    # Equal distance (5 vs 15 from cursor 10): ties go to lower floor.
    assert sched.nearest() == 5

    # Refcount keeps floor 15 active until count reaches zero.
    sched.remove(15)
    assert sched.has_floor(15)
    assert sched.next_up() == 15
    sched.remove(15)
    assert not sched.has_floor(15)
    assert sched.next_up() is None

    # Re-add and remove non-existent floor safely.
    sched.remove(99)
    sched.add(20)
    assert sched.next_up() == 20


def test_stop_schedule_move_to_jumps_and_clone_isolation():
    sched = StopSchedule(cursor=1)
    for f in (1, 5, 10, 20, 30):
        sched.add(f)

    # Multi-floor jump upward past 1, 5, 10 -> 15 shifts them to down-heap.
    sched.move_to(15)
    assert sched.cursor == 15
    assert sched.next_up() == 20
    assert sched.next_down() == 10

    # Multi-floor jump downward past 10 -> 3 shifts 10 and 5 back to up-heap.
    sched.move_to(3)
    assert sched.cursor == 3
    assert sched.next_up() == 5
    assert sched.next_down() == 1

    # Single-step movement onto an active stop and past it.
    sched.move_to(5)
    assert sched.next_up() == 10
    assert sched.next_down() == 1
    sched.move_to(6)
    assert sched.next_down() == 5

    # Clone is completely independent.
    clone = sched.clone()
    clone.add(50)
    clone.move_to(25)
    assert sched.cursor == 6
    assert not sched.has_floor(50)
    assert clone.has_floor(50)


def test_strenum_states_and_passenger_lifecycle():
    assert CarMode.NORMAL == "normal"
    assert DoorState.CLOSED == "closed"
    assert DoorState.OPEN == "open"
    assert EventKind.BOARD == "board"
    assert ScenarioType.FIRE == "fire"

    p = Passenger("p1", source=1, dest=10, request_time=0)
    assert p.state is PassengerState.WAITING
    p.car_id = 0
    p.assign_time = 0
    assert p.state is PassengerState.ASSIGNED
    p.board_time = 2
    assert p.state is PassengerState.RIDING
    p.arrival_time = 11
    assert p.state is PassengerState.DELIVERED

    evac = Passenger("p2", source=1, dest=10, request_time=0, evacuated=True, evacuation_time=5)
    assert evac.state is PassengerState.EVACUATED


def test_elevator_encapsulation_and_mode_guards():
    car = Elevator(id=0, capacity=2, floor=1)
    assert car.door_state is DoorState.CLOSED

    for mode in (CarMode.OUT_OF_SERVICE, CarMode.DRAINING, CarMode.FIRE_RECALL):
        car.set_mode(mode)
        with pytest.raises(RuntimeError, match="cannot assign"):
            car.assign(Passenger("x", 1, 5, 0))

    car.set_mode(CarMode.NORMAL, reset_direction=True)
    p1 = Passenger("p1", 1, 5, 0)
    p2 = Passenger("p2", 3, 8, 1)
    car.assign(p1)
    car.assign(p2)
    assert car.assigned_count == 2
    assert car.targets() == {1, 3}

    cleared = car.clear_assigned()
    assert {p.id for p in cleared} == {"p1", "p2"}
    assert car.assigned_count == 0
    assert not car.has_work
    assert car.targets() == set()


@pytest.mark.parametrize("dwell_time", [0, 1, 2])
def test_event_jumping_simulate_car_matches_full_simulation_large_building(dwell_time):
    reqs = [
        Request(0, "p1", 1, 450),
        Request(0, "p2", 1, 320),
        Request(0, "p3", 1, 450),  # capacity denial at floor 1 (capacity=2)
        Request(0, "p4", 210, 5),  # return sweep pickup
        Request(0, "p5", 499, 120),
    ]
    sim = Simulation(
        SimConfig(num_elevators=1, num_floors=500, capacity=2, dwell_time=dwell_time),
        MarginalCostScheduler(),
        reqs,
    ).run()

    car = Elevator(
        id=0,
        capacity=2,
        floor=1,
        assigned=[Passenger.from_request(r) for r in reqs],
    )
    rollout = simulate_car(car, t=0, dwell_time=dwell_time)
    expected = {pid: p.arrival_time for pid, p in sim.passengers.items()}
    assert rollout == expected
    assert car.assigned_count == 5  # original car unmutated
    assert car.floor == 1
