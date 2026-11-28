import pytest

from elevator_sim import Elevator, Request, SimConfig, Simulation, simulate
from elevator_sim.analytics.output import write_outputs
from elevator_sim.analytics.stats import summarize
from elevator_sim.analytics.traffic import random_requests
from elevator_sim.core.models import Direction
from elevator_sim.core.requests_io import InvalidRequestError, RequestFeed, load_requests
from elevator_sim.schedulers import SCHEDULERS, make_scheduler
from elevator_sim.schedulers.base import Scheduler

SAMPLE = [
    Request(0, "passenger1", 1, 51),
    Request(0, "passenger2", 1, 37),
    Request(10, "passenger3", 20, 1),
]


def make(requests, scheduler="nearest", **cfg):
    cfg.setdefault("num_floors", 60)
    return Simulation(SimConfig(**cfg), make_scheduler(scheduler), requests)


# ---- the example from the brief -------------------------------------------------------

def test_sample_single_car(checked):
    sim = checked(make(SAMPLE, num_elevators=1))
    p1, p2, p3 = (sim.passengers[i] for i in ("passenger1", "passenger2", "passenger3"))
    assert (p1.wait_time, p1.total_time) == (0, 50)
    assert (p2.wait_time, p2.total_time) == (0, 36)
    # Car is heading up to 51 when p3 calls; it finishes the sweep, then comes back down.
    assert (p3.wait_time, p3.total_time) == (71, 90)


def test_sample_two_cars_nearest(checked):
    sim = checked(make(SAMPLE, num_elevators=2))
    p3 = sim.passengers["passenger3"]
    # The car going to 37 turns around sooner than the one going to 51, so it gets p3.
    assert sim.passengers["passenger1"].car_id != sim.passengers["passenger2"].car_id
    assert p3.car_id == sim.passengers["passenger2"].car_id
    assert (p3.wait_time, p3.total_time) == (43, 62)


# ---- serving everyone and physical invariants -----------------------------------------

@pytest.mark.parametrize("scheduler", sorted(SCHEDULERS))
@pytest.mark.parametrize("cars,capacity,dwell", [(1, 1, 0), (3, 4, 0), (4, 8, 1), (10, 20, 2)])
def test_everyone_delivered_under_random_load(checked, scheduler, cars, capacity, dwell):
    reqs = random_requests(300, num_floors=30, horizon=400, seed=cars * 7 + capacity)
    sim = checked(make(reqs, scheduler, num_elevators=cars, num_floors=30,
                       capacity=capacity, dwell_time=dwell))
    assert len(sim.passengers) == 300
    for p in sim.passengers.values():
        assert p.delivered
        assert p.board_time >= p.request_time
        assert p.travel_time >= p.distance  # can't beat one floor per tick


def test_position_log_has_a_row_for_every_tick():
    sim = make([Request(5, "a", 3, 1)], num_elevators=2, num_floors=5).run()
    assert len(sim.position_log) == sim.end_time + 1
    assert sim.position_log[0] == [1, 1]
    # Idle until t=5 even though nothing happens: the clock still ticks one unit at a time.
    assert all(row == [1, 1] for row in sim.position_log[:6])


# ---- no peeking ahead ------------------------------------------------------------------

class SpyScheduler(Scheduler):
    name = "spy"

    def __init__(self, sim_ref):
        self.sim_ref = sim_ref

    def assign(self, passenger, cars, t):
        assert passenger.request_time <= t
        visible = self.sim_ref[0].passengers.values()
        assert all(p.request_time <= t for p in visible), "scheduler could see a future request"
        return cars[0]


def test_scheduler_never_sees_future_requests():
    ref = []
    reqs = random_requests(100, 20, 200, seed=3)
    sim = Simulation(SimConfig(num_elevators=3, num_floors=20), SpyScheduler(ref), reqs)
    ref.append(sim)
    sim.run()


def test_feed_releases_only_due_requests():
    feed = RequestFeed([Request(5, "b", 1, 2), Request(0, "a", 1, 2), Request(5, "c", 2, 1)])
    assert [r.id for r in feed.release(0)] == ["a"]
    assert feed.release(4) == []
    assert [r.id for r in feed.release(5)] == ["b", "c"]
    assert feed.exhausted


# ---- direction and capacity logic ------------------------------------------------------

def test_car_passes_opposite_direction_passenger_and_returns():
    # One car takes "up" from 1 to 10. "down" calls from floor 5 at t=1 (car is at floor 2 going up).
    reqs = [Request(0, "up", 1, 10), Request(1, "down", 5, 1)]
    sim = make(reqs, num_elevators=1, num_floors=10).run()
    up, down = sim.passengers["up"], sim.passengers["down"]
    assert up.arrival_time == 9          # not delayed by the down passenger
    assert down.board_time == 14         # picked up on the way back: 10 at t=9, 5 at t=14
    assert down.arrival_time == 18


def test_capacity_forces_a_second_trip():
    reqs = [Request(0, "a", 1, 5), Request(0, "b", 1, 5)]
    sim = make(reqs, num_elevators=1, num_floors=5, capacity=1).run()
    a, b = sim.passengers["a"], sim.passengers["b"]
    assert (a.board_time, a.arrival_time) == (0, 4)
    assert (b.board_time, b.arrival_time) == (8, 12)  # car returns to floor 1 for b
    assert sim.elevators[0].capacity_denials >= 1


def test_dwell_time_adds_one_tick_per_stop():
    reqs = [Request(0, "a", 1, 5)]
    no_dwell = make(reqs, num_elevators=1, num_floors=5).run().passengers["a"]
    dwell = make(reqs, num_elevators=1, num_floors=5, dwell_time=1).run().passengers["a"]
    assert no_dwell.total_time == 4
    assert dwell.total_time == 5  # held one tick at floor 1 after boarding


def test_passenger_direction():
    from elevator_sim.core.models import Passenger

    assert Passenger("x", 3, 7, 0).direction is Direction.UP
    assert Passenger("x", 7, 3, 0).direction is Direction.DOWN


# ---- input validation ------------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    [Request(0, "a", 1, 1)],                          # source == dest
    [Request(0, "a", 0, 3)],                          # below ground
    [Request(0, "a", 1, 99)],                         # above the roof
    [Request(0, "a", 1, 2), Request(1, "a", 2, 1)],   # duplicate id
    [Request(-1, "a", 1, 2)],                         # negative time
])
def test_invalid_requests_rejected(bad):
    with pytest.raises(InvalidRequestError):
        make(bad, num_floors=10)


def test_load_requests_from_csv(tmp_path):
    f = tmp_path / "r.csv"
    f.write_text("time,id,source,dest\n0,passenger1,1,51\n10,passenger3,20,1\n")
    assert load_requests(f) == [Request(0, "passenger1", 1, 51), Request(10, "passenger3", 20, 1)]


# ---- Day-1 regression tests ------------------------------------------------------------

@pytest.mark.parametrize("dwell", [0, 1, 2])
def test_capacity_denial_counted_once_per_stop_with_dwell(checked, dwell):
    reqs = [Request(0, "a", 1, 5), Request(0, "b", 1, 5)]
    sim = checked(make(reqs, "nearest", num_elevators=1, num_floors=5, capacity=1, dwell_time=dwell))
    assert sim.elevators[0].capacity_denials == 1
    assert sim.elevators[0].stops == 4


def test_late_boarding_during_dwell_does_not_double_count_stop(checked):
    reqs = [Request(0, "a", 1, 5), Request(1, "b", 1, 5)]
    sim = checked(make(reqs, "nearest", num_elevators=1, num_floors=5, capacity=2, dwell_time=2))
    assert sim.elevators[0].stops == 2  # floor 1 pickup + floor 5 drop-off
    assert sim.passengers["a"].arrival_time == 6
    assert sim.passengers["b"].board_time == 1
    assert sim.passengers["b"].arrival_time == 6


def test_unserviceable_request_with_express_cars_fails_fast():
    cars = [
        Elevator(id=0, capacity=4, served_floors=frozenset({1, 2, 3})),
        Elevator(id=1, capacity=4, served_floors=frozenset({1, 8, 9, 10})),
    ]
    with pytest.raises(InvalidRequestError, match="no elevator serves"):
        Simulation(SimConfig(num_elevators=2, num_floors=10), make_scheduler("nearest"),
                   [Request(0, "x", 2, 9)], elevators=cars)


def test_output_writers_support_custom_car_ids(tmp_path):
    cars = [Elevator(id=10, capacity=4), Elevator(id=20, capacity=4)]
    sim = Simulation(
        SimConfig(num_elevators=2, num_floors=10),
        make_scheduler("round_robin"),
        [Request(0, "a", 1, 5), Request(0, "b", 1, 8)],
        elevators=cars,
    ).run()
    write_outputs(sim, tmp_path)
    pax_csv = (tmp_path / "passengers.csv").read_text()
    assert "E10" in pax_csv and "E20" in pax_csv


def test_simulate_helper_uses_default_and_named_scheduler():
    sim_default = simulate(SAMPLE, config=SimConfig(num_elevators=2, num_floors=60))
    assert sim_default.scheduler.name == "marginal_cost"
    assert sim_default.passengers["passenger3"].wait_time == 43

    sim_named = simulate(SAMPLE, scheduler="nearest", config=SimConfig(num_elevators=2, num_floors=60))
    assert sim_named.scheduler.name == "nearest"


def test_observations_flag_long_tail_when_median_wait_is_zero():
    # Two passengers board immediately (wait=0 -> median=0), one waits >20 ticks.
    reqs = [Request(0, "a", 1, 30), Request(0, "b", 1, 30), Request(1, "c", 15, 1)]
    sim = make(reqs, "nearest", num_elevators=1, num_floors=30).run()
    summary = summarize(sim)
    assert summary["wait_time"]["median"] == 0
    assert any("Long wait tail" in note for note in summary["observations"])
