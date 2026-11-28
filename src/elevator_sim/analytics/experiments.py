"""Reproducible experiment suite comparing schedulers, express banks, fairness, and safety scenarios."""

import csv
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

from elevator_sim.core.express import build_elevators
from elevator_sim.core.simulation import SimConfig, Simulation
from elevator_sim.safety import SafetyMonitor, ScenarioEvent, ScenarioRunner
from elevator_sim.schedulers import MarginalCostScheduler, make_scheduler
from elevator_sim.analytics.stats import summarize
from elevator_sim.analytics.traffic import TRAFFIC_PATTERNS, generate_requests
from elevator_sim.analytics.viz import (
    plot_fairness_curve,
    plot_pattern_comparison,
    plot_space_time,
    plot_wait_cdf,
)

DEFAULT_SCHEDULERS = ("round_robin", "nearest", "zoned", "marginal_cost", "fair")
DEFAULT_ALPHAS = (1.0, 1.25, 1.5, 2.0, 3.0)


def _mean(vals: Sequence[float]) -> float:
    return sum(vals) / len(vals) if vals else 0.0


def _run_one(
    *,
    requests,
    config: SimConfig,
    scheduler,
    express_specs: Sequence[str] = (),
    scenario_events: Sequence[ScenarioEvent] = (),
    max_wait: int | None = None,
) -> tuple[Simulation, dict[str, Any]]:
    elevators = build_elevators(config, express_specs) if express_specs else None
    sim = Simulation(config, scheduler, requests, elevators=elevators)
    if scenario_events:
        sim.pre_tick_hooks.append(ScenarioRunner(scenario_events))
    sim.post_tick_hooks.append(SafetyMonitor(max_wait=max_wait, strict=True))
    sim.run()
    return sim, summarize(sim)


def _row_from_summary(
    meta: dict[str, Any], summary: dict[str, Any]
) -> dict[str, Any]:
    w = summary["wait_time"] or {}
    t = summary["total_time"] or {}
    util = _mean([c["utilisation"] for c in summary["cars"]])
    denials = sum(c["capacity_denials"] for c in summary["cars"])
    safety = summary["safety"]
    return {
        **meta,
        "scheduler": summary["scheduler"],
        "delivered": summary["delivered"],
        "evacuated": summary["evacuated"],
        "duration_ticks": summary["duration_ticks"],
        "wait_mean": round(w.get("mean", 0.0), 2),
        "wait_median": round(w.get("median", 0.0), 2),
        "wait_p95": round(w.get("p95", 0.0), 2),
        "wait_max": round(w.get("max", 0.0), 2),
        "total_mean": round(t.get("mean", 0.0), 2),
        "total_median": round(t.get("median", 0.0), 2),
        "total_p95": round(t.get("p95", 0.0), 2),
        "total_max": round(t.get("max", 0.0), 2),
        "utilisation": round(util, 4),
        "capacity_denials": denials,
        "reassignments": safety["reassignments"],
        "stuck_passengers": safety["stuck_passengers"],
        "wait_alarms": safety["wait_alarms"],
        "recall_ticks": max(safety["fire_recall_ticks"], default=0),
    }


def _write_csv(rows: Sequence[dict[str, Any]], path: Path) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = list(rows[0].keys())
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def _aggregate(
    rows: Sequence[dict[str, Any]], group_keys: Sequence[str]
) -> list[dict[str, Any]]:
    grouped: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        grouped[tuple(r[k] for k in group_keys)].append(r)

    num_fields = (
        "wait_mean", "wait_median", "wait_p95", "wait_max",
        "total_mean", "total_median", "total_p95", "total_max",
        "duration_ticks", "utilisation", "capacity_denials",
        "reassignments", "stuck_passengers", "evacuated", "recall_ticks",
    )
    out: list[dict[str, Any]] = []
    for ktuple, items in grouped.items():
        agg: dict[str, Any] = dict(zip(group_keys, ktuple))
        for field in num_fields:
            if field in items[0]:
                agg[field] = round(_mean([float(it[field]) for it in items]), 2)
        out.append(agg)
    return out


def _md_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" if i < 2 else "---:" for i in range(len(headers))) + " |",
    ]
    for r in rows:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def run_comparison(
    out_dir: str | Path = "results",
    *,
    seeds: Sequence[int] = (0, 1, 2),
    n_requests: int = 500,
    num_elevators: int = 8,
    num_floors: int = 60,
    capacity: int = 12,
    rate: float = 0.75,
    dwells: Sequence[int] = (0, 1),
    schedulers: Sequence[str] = DEFAULT_SCHEDULERS,
    patterns: Sequence[str] = TRAFFIC_PATTERNS,
    alphas: Sequence[float] = DEFAULT_ALPHAS,
    plots: bool = True,
) -> dict[str, Any]:
    """Run the full comparison suite and write CSVs, Markdown summary, and optional SVG figures."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    fig_dir = out / "figures"

    # 1. Core grid: pattern x dwell x scheduler x seed.
    main_rows: list[dict[str, Any]] = []
    up_peak_waits: dict[str, list[float]] = defaultdict(list)

    for pattern in patterns:
        for seed in seeds:
            reqs = generate_requests(pattern, n_requests, num_floors, rate=rate, seed=seed)
            for dwell in dwells:
                cfg = SimConfig(
                    num_elevators=num_elevators,
                    num_floors=num_floors,
                    capacity=capacity,
                    dwell_time=dwell,
                )
                for sname in schedulers:
                    sim, summary = _run_one(
                        requests=reqs,
                        config=cfg,
                        scheduler=make_scheduler(sname),
                    )
                    main_rows.append(
                        _row_from_summary(
                            {"pattern": pattern, "dwell": dwell, "seed": seed},
                            summary,
                        )
                    )
                    if pattern == "up_peak" and dwell == max(dwells):
                        waits = up_peak_waits[summary["scheduler"]]
                        for p in sim.passengers.values():
                            wt = p.wait_time
                            if p.delivered and wt is not None:
                                waits.append(wt)

    _write_csv(main_rows, out / "comparison.csv")
    main_agg = _aggregate(main_rows, ("pattern", "dwell", "scheduler"))

    # 2. Express vs standard bank under up-peak (dwell=1).
    # Hybrid bank: E0-E1 all-floor (covers cross-zone inter-floor trips),
    # E2-E4 local (1..mid), E5-E7 express (1, mid+1..top).
    express_rows: list[dict[str, Any]] = []
    if num_elevators >= 4 and num_floors >= 10:
        mid = num_floors // 2
        local_end = max(2, num_elevators // 2)
        if num_elevators >= 6:
            all_ids = [0, 1]
            local_ids = list(range(2, 2 + (num_elevators - 2) // 2))
            express_ids = list(range(2 + (num_elevators - 2) // 2, num_elevators))
        else:
            all_ids = [0]
            local_ids = [1]
            express_ids = list(range(2, num_elevators))
        _ = all_ids
        express_spec = [
            f"{','.join(f'E{i}' for i in local_ids)}:1-{mid}",
            f"{','.join(f'E{i}' for i in express_ids)}:1,{mid + 1}-{num_floors}",
        ]
        cfg_exp = SimConfig(
            num_elevators=num_elevators,
            num_floors=num_floors,
            capacity=capacity,
            dwell_time=1,
        )
        for seed in seeds:
            reqs = generate_requests("up_peak", n_requests, num_floors, rate=rate, seed=seed)
            for bank_label, specs in (("standard", ()), ("express_hybrid", express_spec)):
                for sname in ("nearest", "marginal_cost", "fair"):
                    _, summary = _run_one(
                        requests=reqs,
                        config=cfg_exp,
                        scheduler=make_scheduler(sname),
                        express_specs=specs,
                    )
                    express_rows.append(
                        _row_from_summary({"bank": bank_label, "seed": seed}, summary)
                    )
        _write_csv(express_rows, out / "express_comparison.csv")
    express_agg = _aggregate(express_rows, ("bank", "scheduler"))

    # 3. Fairness alpha sweep under congested up-peak (dwell=1).
    fairness_rows: list[dict[str, Any]] = []
    cfg_fair = SimConfig(
        num_elevators=num_elevators,
        num_floors=num_floors,
        capacity=capacity,
        dwell_time=1,
    )
    for seed in seeds:
        reqs = generate_requests("up_peak", n_requests, num_floors, rate=rate, seed=seed)
        for alpha in alphas:
            _, summary = _run_one(
                requests=reqs,
                config=cfg_fair,
                scheduler=MarginalCostScheduler(alpha=alpha),
            )
            fairness_rows.append(
                _row_from_summary({"alpha": alpha, "seed": seed}, summary)
            )
    _write_csv(fairness_rows, out / "fairness_sweep.csv")
    fairness_agg = _aggregate(fairness_rows, ("alpha",))

    # 4. Safety scenarios under lunch traffic (dwell=1).
    scenario_defs: list[tuple[str, list[ScenarioEvent]]] = [
        ("normal", []),
        ("one_car_down", [ScenarioEvent("breakdown", start=150, end=300, car=0)]),
        ("inspection", [ScenarioEvent("inspection", start=150, end=300, car=1)]),
        ("fire_drill", [ScenarioEvent("fire", start=200, end=280, recall_floor=1)]),
    ]
    scenario_rows: list[dict[str, Any]] = []
    fire_sim_for_plot: Simulation | None = None
    cfg_scen = SimConfig(
        num_elevators=num_elevators,
        num_floors=num_floors,
        capacity=capacity,
        dwell_time=1,
    )
    for seed in seeds:
        reqs = generate_requests("lunch", n_requests, num_floors, rate=rate, seed=seed)
        for scen_name, events in scenario_defs:
            for sname in ("nearest", "zoned", "marginal_cost", "fair"):
                sim, summary = _run_one(
                    requests=reqs,
                    config=cfg_scen,
                    scheduler=make_scheduler(sname),
                    scenario_events=events,
                    max_wait=180,
                )
                scenario_rows.append(
                    _row_from_summary({"scenario": scen_name, "seed": seed}, summary)
                )
                if seed == seeds[0] and scen_name == "fire_drill" and sname == "marginal_cost":
                    fire_sim_for_plot = sim
    _write_csv(scenario_rows, out / "scenarios_comparison.csv")
    scenario_agg = _aggregate(scenario_rows, ("scenario", "scheduler"))

    # 5. Write comparison.md report.
    md_parts = [
        "# Benchmark Comparison Results",
        "",
        f"Configuration: **{num_elevators} cars**, **{num_floors} floors**, "
        f"**capacity {capacity}**, **{n_requests} requests/run** (Poisson rate `{rate}`/tick), "
        f"averaged over **{len(seeds)} seed(s)** (`{list(seeds)}`).",
        "",
    ]
    for dwell in dwells:
        subset = [r for r in main_agg if r["dwell"] == dwell]
        md_parts.append(f"## Traffic Patterns × Schedulers (dwell={dwell})")
        md_parts.append("")
        md_parts.append(
            _md_table(
                ["Pattern", "Scheduler", "Mean Wait", "p95 Wait", "Max Wait", "Mean Total", "p95 Total", "Full Denials"],
                [
                    [
                        str(r["pattern"]),
                        str(r["scheduler"]),
                        f"{r['wait_mean']:.1f}",
                        f"{r['wait_p95']:.1f}",
                        f"{r['wait_max']:.1f}",
                        f"{r['total_mean']:.1f}",
                        f"{r['total_p95']:.1f}",
                        f"{r['capacity_denials']:.1f}",
                    ]
                    for r in subset
                ],
            )
        )
        md_parts.append("")

    if express_agg:
        md_parts += [
            "## Express Hybrid Bank vs Standard All-Floor Bank (`up_peak`, `dwell=1`)",
            "",
            _md_table(
                ["Bank", "Scheduler", "Mean Wait", "p95 Wait", "Max Wait", "Mean Total", "Full Denials"],
                [
                    [
                        str(r["bank"]),
                        str(r["scheduler"]),
                        f"{r['wait_mean']:.1f}",
                        f"{r['wait_p95']:.1f}",
                        f"{r['wait_max']:.1f}",
                        f"{r['total_mean']:.1f}",
                        f"{r['capacity_denials']:.1f}",
                    ]
                    for r in express_agg
                ],
            ),
            "",
        ]

    md_parts += [
        "## Fairness Exponent Sweep (`up_peak`, `dwell=1`)",
        "",
        _md_table(
            ["Alpha", "Mean Wait", "p95 Wait", "Max Wait", "Mean Total", "p95 Total", "Full Denials"],
            [
                [
                    f"{float(r['alpha']):g}",
                    f"{r['wait_mean']:.1f}",
                    f"{r['wait_p95']:.1f}",
                    f"{r['wait_max']:.1f}",
                    f"{r['total_mean']:.1f}",
                    f"{r['total_p95']:.1f}",
                    f"{r['capacity_denials']:.1f}",
                ]
                for r in fairness_agg
            ],
        ),
        "",
        "## Safety & Resilience Scenarios (`lunch`, `dwell=1`)",
        "",
        _md_table(
            ["Scenario", "Scheduler", "Mean Wait", "p95 Wait", "Max Wait", "Reassigned", "Stuck", "Evacuated", "Recall Ticks"],
            [
                [
                    str(r["scenario"]),
                    str(r["scheduler"]),
                    f"{r['wait_mean']:.1f}",
                    f"{r['wait_p95']:.1f}",
                    f"{r['wait_max']:.1f}",
                    f"{r['reassignments']:.1f}",
                    f"{r['stuck_passengers']:.1f}",
                    f"{r['evacuated']:.1f}",
                    f"{r['recall_ticks']:.1f}",
                ]
                for r in scenario_agg
            ],
        ),
        "",
    ]
    (out / "comparison.md").write_text("\n".join(md_parts))

    # 6. Generate SVG figures.
    generated_figures: list[Path] = []
    if plots:
        dwell_plot = max(dwells)
        plot_rows = [r for r in main_agg if r["dwell"] == dwell_plot]
        generated_figures.append(
            plot_pattern_comparison(
                plot_rows,
                fig_dir / "pattern_comparison.svg",
                title=f"Mean Wait Time by Traffic Pattern & Scheduler (dwell={dwell_plot})",
            )
        )
        if up_peak_waits:
            generated_figures.append(
                plot_wait_cdf(
                    up_peak_waits,
                    fig_dir / "wait_cdf_up_peak.svg",
                    title=f"Wait-Time CDF — Up-Peak Rush (dwell={dwell_plot})",
                )
            )
        if fairness_agg:
            generated_figures.append(
                plot_fairness_curve(
                    fairness_agg,
                    fig_dir / "fairness_curve.svg",
                    title="Fairness vs Efficiency Trade-Off (Up-Peak, dwell=1)",
                )
            )
        if fire_sim_for_plot is not None:
            generated_figures.append(
                plot_space_time(
                    fire_sim_for_plot,
                    fig_dir / "space_time_fire_drill.svg",
                    title="Space-Time Trajectory During Phase I Fire Recall (Lunch Traffic)",
                    max_tick=360,
                )
            )

    return {
        "comparison": main_agg,
        "express": express_agg,
        "fairness": fairness_agg,
        "scenarios": scenario_agg,
        "figures": [str(p) for p in generated_figures],
    }
