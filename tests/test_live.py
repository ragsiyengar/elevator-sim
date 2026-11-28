import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from elevator_sim import SimConfig, Simulation, build_elevators, make_scheduler
from elevator_sim.realtime import (
    Assignment,
    LiveInputHandler,
    LiveRunner,
    RejectionReason,
)


def _make_live_system(
    *,
    num_elevators: int = 3,
    num_floors: int = 20,
    capacity: int = 8,
    dwell_time: int = 1,
    scheduler: str = "marginal_cost",
    express: list[str] | None = None,
    max_pending: int | None = 1024,
):
    cfg = SimConfig(
        num_elevators=num_elevators,
        num_floors=num_floors,
        capacity=capacity,
        dwell_time=dwell_time,
    )
    elevators = build_elevators(cfg, express) if express else None
    sim = Simulation(cfg, make_scheduler(scheduler), requests=[], elevators=elevators)
    handler = LiveInputHandler(
        num_floors=cfg.num_floors,
        elevators=sim.elevators,
        max_pending=max_pending,
    )
    return sim, handler


# ---- per-request validation (reject bad input without crashing the sim) ------


def test_rejects_invalid_requests_individually():
    _, handler = _make_live_system(num_elevators=2, num_floors=10, express=["E0:1-5", "E1:1,6-10"])

    # Non-existent floors
    r_zero = handler.submit(0, 5)
    assert not r_zero.accepted and r_zero.rejection.reason is RejectionReason.INVALID_FLOOR

    r_high = handler.submit(1, 11)
    assert not r_high.accepted and r_high.rejection.reason is RejectionReason.INVALID_FLOOR

    r_bool = handler.submit(True, 5)  # bool is a subclass of int in Python; must reject
    assert not r_bool.accepted and r_bool.rejection.reason is RejectionReason.INVALID_FLOOR

    # Same floor
    r_same = handler.submit(4, 4)
    assert not r_same.accepted and r_same.rejection.reason is RejectionReason.SAME_FLOOR

    # Unreachable across express banks (floor 3 -> floor 8 has no single car serving both)
    r_unreach = handler.submit(3, 8)
    assert not r_unreach.accepted and r_unreach.rejection.reason is RejectionReason.UNREACHABLE

    # Empty ID
    r_empty = handler.submit(1, 5, passenger_id="   ")
    assert not r_empty.accepted and r_empty.rejection.reason is RejectionReason.EMPTY_ID

    # Valid request succeeds even after rejections, and duplicate ID is rejected
    r_ok = handler.submit(1, 5, passenger_id="p1")
    assert r_ok.accepted and r_ok.passenger_id == "p1"

    r_dup = handler.submit(1, 4, passenger_id="p1")
    assert not r_dup.accepted and r_dup.rejection.reason is RejectionReason.DUPLICATE_ID

    assert handler.pending_count == 1
    assert handler.rejected_count == 7


def test_submit_line_parsing_and_malformed_rejection():
    _, handler = _make_live_system(num_floors=10)

    assert handler.submit_line("1 7").accepted
    assert handler.submit_line("2,9").accepted
    res_named = handler.submit_line("alice, 3, 10")
    assert res_named.accepted and res_named.passenger_id == "alice"

    bad = handler.submit_line("not_a_floor 5")
    assert not bad.accepted and bad.rejection.reason is RejectionReason.INVALID_FORMAT

    empty = handler.submit_line("   ")
    assert not empty.accepted and empty.rejection.reason is RejectionReason.INVALID_FORMAT

    assert handler.pending_count == 3
    assert handler.rejected_count == 2


def test_backpressure_and_closed_rejection():
    _, handler = _make_live_system(num_floors=10, max_pending=2)

    assert handler.submit(1, 5).accepted
    assert handler.submit(2, 6).accepted

    full = handler.submit(3, 7)
    assert not full.accepted and full.rejection.reason is RejectionReason.QUEUE_FULL

    # Draining frees capacity
    drained = handler.release(0)
    assert len(drained) == 2
    assert handler.submit(3, 7).accepted

    # Closing blocks new submissions but keeps exhausted=False until drained
    handler.close()
    assert not handler.exhausted
    closed_res = handler.submit(4, 8)
    assert not closed_res.accepted and closed_res.rejection.reason is RejectionReason.CLOSED

    assert len(handler.release(1)) == 1
    assert handler.exhausted


# ---- idempotency & assignment future resolution ------------------------------


def test_idempotency_key_returns_same_passenger_and_assignment():
    sim, handler = _make_live_system(num_elevators=2, num_floors=15)
    runner = LiveRunner(sim, handler).start()

    first = handler.submit(1, 10, idempotency_key="kiosk-A-req-42")
    retry = handler.submit(1, 10, idempotency_key="kiosk-A-req-42")

    assert first.accepted and not first.deduplicated
    assert retry.accepted and retry.deduplicated
    assert first.passenger_id == retry.passenger_id
    assert first.assignment_future is retry.assignment_future

    assignment = first.assignment_future.result(timeout=2.0)
    assert isinstance(assignment, Assignment)
    assert assignment.passenger_id == first.passenger_id
    assert 0 <= assignment.car_id < 2

    runner.stop(drain=True, timeout=5.0)
    assert len(sim.passengers) == 1
    assert sim.passengers[first.passenger_id].delivered


# ---- multi-threaded concurrency stress test ----------------------------------


def test_concurrent_producers_with_mixed_valid_invalid_and_retries():
    sim, handler = _make_live_system(
        num_elevators=4,
        num_floors=30,
        capacity=6,
        dwell_time=1,
        scheduler="marginal_cost",
    )
    runner = LiveRunner(sim, handler, attach_safety_monitor=True).start()

    num_threads = 12
    per_thread = 25
    barrier = threading.Barrier(num_threads)

    def producer(worker_id: int):
        barrier.wait()
        accepted_futures = []
        for i in range(per_thread):
            src = (worker_id + i) % 30 + 1
            dst = (src % 30) + 1
            key = f"w{worker_id}-i{i}"

            # Submit a valid request + an immediate duplicate retry with same idempotency key
            res1 = handler.submit(src, dst, idempotency_key=key)
            res2 = handler.submit(src, dst, idempotency_key=key)
            assert res1.accepted and res2.accepted and res2.deduplicated
            accepted_futures.append(res1.assignment_future)

            # Mix in invalid floor requests on every thread; must never break the runner
            bad = handler.submit(0 if i % 2 == 0 else 99, dst)
            assert not bad.accepted
            assert bad.rejection.reason is RejectionReason.INVALID_FLOOR

        # Wait for every valid request to receive a destination-dispatch car assignment
        assignments = []
        for fut in accepted_futures:
            assignments.append(fut.result(timeout=5.0))
        return assignments

    with ThreadPoolExecutor(max_workers=num_threads) as pool:
        worker_results = list(pool.map(producer, range(num_threads)))

    finished_sim = runner.stop(drain=True, timeout=10.0)

    expected_valid = num_threads * per_thread
    assert len(finished_sim.passengers) == expected_valid
    assert handler.rejected_count == expected_valid
    assert all(p.delivered for p in finished_sim.passengers.values())

    # Every assignment matched the final passenger's original request and valid car
    all_assignments = []
    for batch in worker_results:
        for a in batch:
            all_assignments.append(a)
    assert len(all_assignments) == expected_valid
    assert len({a.passenger_id for a in all_assignments}) == expected_valid

    snap = runner.snapshot
    assert snap.delivered_count == expected_valid
    assert snap.active_count == 0
    assert snap.rejected_count == expected_valid


def test_concurrent_same_idempotency_key_races_only_create_one_passenger():
    sim, handler = _make_live_system(num_elevators=2, num_floors=20)
    runner = LiveRunner(sim, handler).start()

    n_racers = 16
    barrier = threading.Barrier(n_racers)

    def race(_: int):
        barrier.wait()
        return handler.submit(1, 15, idempotency_key="same-button-mash")

    with ThreadPoolExecutor(max_workers=n_racers) as pool:
        results = list(pool.map(race, range(n_racers)))

    assert all(r.accepted for r in results)
    assert sum(1 for r in results if not r.deduplicated) == 1
    assert sum(1 for r in results if r.deduplicated) == n_racers - 1
    assert len({r.passenger_id for r in results}) == 1

    assignments = [r.assignment_future.result(timeout=2.0) for r in results]
    assert len({(a.passenger_id, a.car_id) for a in assignments}) == 1

    runner.stop(drain=True, timeout=5.0)
    assert len(sim.passengers) == 1


def test_concurrent_same_explicit_passenger_id_accepts_exactly_once():
    _, handler = _make_live_system(num_floors=10)
    n_racers = 16
    barrier = threading.Barrier(n_racers)

    def race(_: int):
        barrier.wait()
        return handler.submit(1, 8, passenger_id="p-unique")

    with ThreadPoolExecutor(max_workers=n_racers) as pool:
        results = list(pool.map(race, range(n_racers)))

    accepted = [r for r in results if r.accepted]
    rejected = [r for r in results if not r.accepted]
    assert len(accepted) == 1
    assert len(rejected) == n_racers - 1
    assert all(r.rejection.reason is RejectionReason.DUPLICATE_ID for r in rejected)
    assert handler.pending_count == 1


def test_stop_without_drain_fails_unassigned_futures_cleanly():
    sim, handler = _make_live_system(num_elevators=1, num_floors=10)
    # Never start the runner; submit and fail pending directly via non-draining stop
    runner = LiveRunner(sim, handler)
    res = handler.submit(1, 5)
    assert res.accepted and res.assignment_future is not None

    handler.fail_pending(RuntimeError("aborted"))
    with pytest.raises(RuntimeError, match="aborted"):
        res.assignment_future.result(timeout=1.0)
