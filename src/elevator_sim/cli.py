"""Command-line entry point: `elevator-sim {run,generate,compare}`."""

import argparse
import sys
from pathlib import Path

from elevator_sim.analytics.experiments import run_comparison
from elevator_sim.analytics.output import write_outputs
from elevator_sim.analytics.stats import format_summary
from elevator_sim.analytics.traffic import TRAFFIC_PATTERNS, generate_requests
from elevator_sim.analytics.viz import plot_space_time
from elevator_sim.core.express import build_elevators
from elevator_sim.core.requests_io import InvalidRequestError, load_requests, write_requests
from elevator_sim.core.simulation import SimConfig, Simulation, SimulationStalled
from elevator_sim.safety import SafetyMonitor, SafetyViolation, ScenarioRunner, load_scenario
from elevator_sim.schedulers import SCHEDULERS, make_scheduler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="elevator-sim", description="Destination-dispatch elevator simulator"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # ---- run -----------------------------------------------------------------
    run = sub.add_parser("run", help="simulate a requests CSV (time,id,source,dest)")
    run.add_argument("requests", help="path to the requests CSV")
    run.add_argument("-e", "--elevators", type=int, default=4)
    run.add_argument(
        "-f", "--floors", type=int, default=None,
        help="number of floors (default: highest floor in the requests)",
    )
    run.add_argument("-c", "--capacity", type=int, default=10)
    run.add_argument("-s", "--scheduler", choices=sorted(SCHEDULERS), default="marginal_cost")
    run.add_argument(
        "--alpha", type=float, default=None,
        help="fairness exponent for marginal_cost/zoned (1.0=efficiency, >1.0=fairness)",
    )
    run.add_argument(
        "--zones", type=int, default=None,
        help="number of floor zones for the zoned scheduler (default: auto)",
    )
    run.add_argument(
        "--express", action="append", default=[],
        help="express car floor spec, e.g. 'E2,E3:1,30-60' (repeatable)",
    )
    run.add_argument("--dwell", type=int, default=0, help="extra ticks a car holds at each stop (default 0)")
    run.add_argument("--scenario", default=None, help="optional fault/fire scenario JSON path")
    run.add_argument("--max-wait", type=int, default=None, help="starvation guard alarm threshold (ticks)")
    run.add_argument("--plot", action="store_true", help="also write space_time.svg to the output directory")
    run.add_argument("-o", "--out", default="output", help="output directory (default ./output)")
    run.add_argument("-q", "--quiet", action="store_true", help="don't print the summary")

    # ---- generate ------------------------------------------------------------
    gen = sub.add_parser("generate", help="generate a synthetic building traffic CSV")
    gen.add_argument("--pattern", choices=TRAFFIC_PATTERNS, default="up_peak")
    gen.add_argument("-n", "--count", type=int, default=500, help="number of requests (default 500)")
    gen.add_argument("-f", "--floors", type=int, default=60, help="number of floors (default 60)")
    gen.add_argument("--rate", type=float, default=0.5, help="Poisson arrival rate per tick (default 0.5)")
    gen.add_argument("--seed", type=int, default=0, help="RNG seed (default 0)")
    gen.add_argument("-o", "--out", required=True, help="output CSV path")

    # ---- compare -------------------------------------------------------------
    cmp_p = sub.add_parser("compare", help="run the multi-scheduler benchmark & scenario comparison suite")
    cmp_p.add_argument("-o", "--out", default="results", help="output directory (default ./results)")
    cmp_p.add_argument("-n", "--count", type=int, default=500, help="requests per run (default 500)")
    cmp_p.add_argument("-e", "--elevators", type=int, default=8)
    cmp_p.add_argument("-f", "--floors", type=int, default=60)
    cmp_p.add_argument("-c", "--capacity", type=int, default=12)
    cmp_p.add_argument("--rate", type=float, default=0.75, help="Poisson arrival rate per tick (default 0.75)")
    cmp_p.add_argument("--seeds", type=int, default=3, help="number of seeds to average (default 3)")
    cmp_p.add_argument("--no-plots", action="store_true", help="skip generating SVG figures")
    cmp_p.add_argument("-q", "--quiet", action="store_true", help="suppress progress output")

    return parser


def cmd_run(args: argparse.Namespace) -> int:
    requests = load_requests(args.requests)
    floors = (
        args.floors
        if args.floors is not None
        else max([2] + [max(r.source, r.dest) for r in requests])
    )
    config = SimConfig(
        num_elevators=args.elevators,
        num_floors=floors,
        capacity=args.capacity,
        dwell_time=args.dwell,
    )
    scheduler = make_scheduler(args.scheduler, alpha=args.alpha, num_zones=args.zones)
    elevators = build_elevators(config, args.express) if args.express else None
    sim = Simulation(config, scheduler, requests, elevators=elevators)
    if args.scenario:
        sim.pre_tick_hooks.append(ScenarioRunner(load_scenario(args.scenario)))
    sim.post_tick_hooks.append(SafetyMonitor(max_wait=args.max_wait, strict=True))
    sim.run()
    summary = write_outputs(sim, args.out)
    if args.plot:
        plot_space_time(sim, Path(args.out) / "space_time.svg")
    if not args.quiet:
        print(format_summary(summary))
        extra = ", space_time.svg" if args.plot else ""
        print(
            f"\nOutputs written to {args.out}/ "
            f"(positions.csv, passengers.csv, events.csv, summary.json, summary.txt{extra})"
        )
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    reqs = generate_requests(
        args.pattern, args.count, args.floors, rate=args.rate, seed=args.seed
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    write_requests(reqs, out)
    print(f"Generated {len(reqs)} {args.pattern} requests -> {out}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    if args.seeds < 1:
        raise ValueError("--seeds must be at least 1")
    result = run_comparison(
        args.out,
        seeds=tuple(range(args.seeds)),
        n_requests=args.count,
        num_elevators=args.elevators,
        num_floors=args.floors,
        capacity=args.capacity,
        rate=args.rate,
        plots=not args.no_plots,
    )
    if not args.quiet:
        print(f"Comparison complete -> {args.out}/comparison.md ({len(result['figures'])} figure(s))")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "run":
            return cmd_run(args)
        if args.command == "generate":
            return cmd_generate(args)
        if args.command == "compare":
            return cmd_compare(args)
    except (InvalidRequestError, SimulationStalled, SafetyViolation, ValueError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0
