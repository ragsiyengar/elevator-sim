"""Tests for realistic traffic generators, express elevators, experiments, and SVG viz."""

import pytest

from elevator_sim import (
    Request,
    SimConfig,
    Simulation,
    TRAFFIC_PATTERNS,
    build_elevators,
    generate_requests,
    make_scheduler,
    parse_express_specs,
)
from elevator_sim.analytics.experiments import run_comparison
from elevator_sim.analytics.viz import plot_space_time


@pytest.mark.parametrize("pattern", TRAFFIC_PATTERNS)
def test_traffic_patterns_are_seeded_and_valid(pattern):
    r1 = generate_requests(pattern, 200, num_floors=30, rate=0.5, seed=7)
    r2 = generate_requests(pattern, 200, num_floors=30, rate=0.5, seed=7)
    assert r1 == r2
    assert len(r1) == 200
    assert [r.time for r in r1] == sorted(r.time for r in r1)
    assert all(1 <= r.source <= 30 and 1 <= r.dest <= 30 and r.source != r.dest for r in r1)


def test_traffic_pattern_directional_distributions():
    up = generate_requests("up_peak", 400, num_floors=40, rate=0.5, seed=1)
    assert sum(1 for r in up if r.source == 1) / len(up) > 0.75

    down = generate_requests("down_peak", 400, num_floors=40, rate=0.5, seed=1)
    assert sum(1 for r in down if r.dest == 1) / len(down) > 0.75

    lunch = generate_requests("lunch", 400, num_floors=40, rate=0.5, seed=1)
    from_lobby = sum(1 for r in lunch if r.source == 1) / len(lunch)
    to_lobby = sum(1 for r in lunch if r.dest == 1) / len(lunch)
    assert 0.30 < from_lobby < 0.60 and 0.30 < to_lobby < 0.60


def test_express_parsing_and_simulation(checked):
    mapping = parse_express_specs(["E0:1-10;E1,E2:1,11-20"], num_elevators=3, num_floors=20)
    assert mapping[0] == frozenset(range(1, 11))
    assert mapping[1] == frozenset({1} | set(range(11, 21)))
    assert mapping[2] == mapping[1]

    cfg = SimConfig(num_elevators=3, num_floors=20, capacity=4)
    cars = build_elevators(cfg, ["E0:1-10", "E1,E2:1,11-20"])
    reqs = [
        Request(0, "lo", 1, 8),
        Request(0, "hi1", 1, 18),
        Request(2, "hi2", 15, 1),
    ]
    sim = checked(Simulation(cfg, make_scheduler("marginal_cost"), reqs, elevators=cars))
    assert sim.passengers["lo"].car_id == 0
    assert sim.passengers["hi1"].car_id in (1, 2)
    assert sim.passengers["hi2"].car_id in (1, 2)


@pytest.mark.parametrize("bad_spec", [
    "E0",               # missing colon
    "E9:1-5",           # car out of range
    "E0:1-99",          # floor out of range
    "E0:10-5",          # inverted range
    "E0:1",             # fewer than 2 floors
    "E0:1-5;E0:1-10",   # duplicate car
])
def test_express_invalid_specs_rejected(bad_spec):
    with pytest.raises(ValueError):
        parse_express_specs([bad_spec], num_elevators=4, num_floors=20)


def test_experiments_and_svg_plots(tmp_path):
    res = run_comparison(
        tmp_path,
        seeds=(0,),
        n_requests=30,
        num_elevators=4,
        num_floors=20,
        capacity=6,
        rate=0.6,
        dwells=(1,),
        schedulers=("nearest", "zoned", "marginal_cost"),
        patterns=("up_peak", "lunch"),
        alphas=(1.0, 2.0),
        plots=True,
    )
    for fname in (
        "comparison.csv",
        "comparison.md",
        "express_comparison.csv",
        "fairness_sweep.csv",
        "scenarios_comparison.csv",
    ):
        assert (tmp_path / fname).exists()
    assert len(res["figures"]) >= 3
    for fig in res["figures"]:
        text = open(fig).read()
        assert text.startswith("<svg") and text.strip().endswith("</svg>")


def test_plot_space_time_writes_svg(tmp_path):
    sim = Simulation(
        SimConfig(num_elevators=2, num_floors=10),
        make_scheduler("marginal_cost"),
        [Request(0, "a", 1, 9), Request(2, "b", 7, 1)],
    ).run()
    svg = plot_space_time(sim, tmp_path / "st.svg")
    content = svg.read_text()
    assert "<svg" in content and "<polyline" in content and "</svg>" in content
