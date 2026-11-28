"""Summary statistics and plain-language observations for a finished run."""

from __future__ import annotations

import math
from typing import Any, Sequence

from ..core.simulation import Simulation


def percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolation percentile, q in [0, 100]."""
    if not values:
        return math.nan
    xs = sorted(values)
    pos = (len(xs) - 1) * q / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def describe(values: Sequence[float]) -> dict[str, float]:
    if not values:
        return {}
    return {
        "min": min(values),
        "max": max(values),
        "mean": sum(values) / len(values),
        "median": percentile(values, 50),
        "p90": percentile(values, 90),
        "p95": percentile(values, 95),
        "p99": percentile(values, 99),
    }


def summarize(sim: Simulation) -> dict[str, Any]:
    ps = [p for p in sim.passengers.values()]
    done = [p for p in ps if p.delivered]
    evacuated = [p for p in ps if p.evacuated]
    waits = [p.wait_time for p in done if p.wait_time is not None]
    totals = [p.total_time for p in done if p.total_time is not None]
    travels = [p.travel_time for p in done if p.travel_time is not None]
    # How much longer than the ideal (direct, no-wait) trip each passenger took.
    slowdowns = [p.total_time / p.distance for p in done if p.total_time is not None]
    duration = sim.end_time + 1

    cars = []
    for c in sim.elevators:
        cars.append({
            "car": c.name,
            "passengers": c.passengers_served,
            "floors_travelled": c.floors_travelled,
            "stops": c.stops,
            "utilisation": c.ticks_moving / duration if duration else 0.0,
            "max_load": c.max_load,
            "capacity_denials": c.capacity_denials,
        })

    # Safety & resilience telemetry from simulation events and passengers.
    recall_durations = []
    for e in sim.events:
        if e.kind == "fire_recall_complete" and e.detail.startswith("elapsed="):
            recall_durations.append(int(e.detail.split("=", 1)[1]))
    stuck_pax = [p for p in ps if p.stuck_ticks > 0]
    safety = {
        "violations": sum(1 for e in sim.events if e.kind == "safety_violation"),
        "wait_alarms": sum(1 for e in sim.events if e.kind == "wait_alarm"),
        "no_service_alarms": sum(1 for e in sim.events if e.kind == "no_service"),
        "reassignments": sum(p.reassignments for p in ps),
        "stuck_passengers": len(stuck_pax),
        "max_stuck_ticks": max((p.stuck_ticks for p in stuck_pax), default=0),
        "evacuated": len(evacuated),
        "fire_recall_ticks": recall_durations,
    }

    longest = max(done, key=lambda p: p.wait_time, default=None)
    return {
        "scheduler": sim.scheduler.name,
        "config": {
            "elevators": len(sim.elevators),
            "floors": sim.config.num_floors,
            "capacity": sim.config.capacity,
            "dwell_time": sim.config.dwell_time,
        },
        "passengers": len(ps),
        "delivered": len(done),
        "evacuated": len(evacuated),
        "duration_ticks": duration,
        "wait_time": describe(waits),
        "travel_time": describe(travels),
        "total_time": describe(totals),
        "slowdown": describe(slowdowns),
        "zero_wait_share": sum(1 for w in waits if w == 0) / len(waits) if waits else 0.0,
        "longest_wait": {"passenger": longest.id, "wait": longest.wait_time} if longest else None,
        "cars": cars,
        "safety": safety,
        "observations": observations(sim, waits, totals, slowdowns, cars, safety),
    }


def observations(sim, waits, totals, slowdowns, cars, safety=None) -> list[str]:
    """Short notes on things worth pointing out about the run."""
    notes: list[str] = []
    if not waits:
        if safety and safety.get("evacuated"):
            return [f"All {safety['evacuated']} onboard passenger(s) were evacuated during fire recall."]
        return ["No passengers were served."]
    med_w, p95_w = percentile(waits, 50), percentile(waits, 95)
    if med_w > 0 and p95_w >= 3 * med_w:
        notes.append(
            f"Long wait tail: p95 wait ({p95_w:.0f}) is {p95_w / med_w:.1f}x the median ({med_w:.0f})."
        )
    elif med_w == 0 and p95_w >= 20:
        notes.append(
            f"Long wait tail: median wait is 0, but p95 wait reaches {p95_w:.0f}."
        )
    share_wait = sum(waits) / sum(totals) if sum(totals) else 0
    notes.append(f"Waiting is {share_wait:.0%} of total passenger time; riding is {1 - share_wait:.0%}.")
    notes.append(
        f"On average a trip took {sum(slowdowns) / len(slowdowns):.1f}x the direct-ride minimum "
        f"(1.0x = no wait, no detours)."
    )
    served = [c["passengers"] for c in cars]
    if len(cars) > 1 and sum(served):
        busiest = max(cars, key=lambda c: c["passengers"])
        share = busiest["passengers"] / sum(served)
        if share > 1.5 / len(cars):
            notes.append(f"Load is uneven: {busiest['car']} carried {share:.0%} of passengers.")
        idle = [c["car"] for c in cars if c["passengers"] == 0]
        if idle:
            notes.append(f"Unused cars: {', '.join(idle)}.")
    denials = sum(c["capacity_denials"] for c in cars)
    if denials:
        notes.append(f"Capacity was a constraint: {denials} boarding(s) refused because a car was full.")
    if safety:
        if safety["stuck_passengers"]:
            notes.append(
                f"Breakdown impact: {safety['stuck_passengers']} rider(s) stuck "
                f"(max {safety['max_stuck_ticks']} ticks); {safety['reassignments']} waiting passenger(s) reassigned."
            )
        if safety["evacuated"]:
            recall_str = (
                f" (all cars recalled in {max(safety['fire_recall_ticks'])} ticks)"
                if safety["fire_recall_ticks"]
                else ""
            )
            notes.append(f"Fire recall evacuated {safety['evacuated']} rider(s){recall_str}.")
        if safety["wait_alarms"]:
            notes.append(f"Starvation guard triggered {safety['wait_alarms']} wait alarm(s).")
    return notes


def format_summary(s: dict[str, Any]) -> str:
    cfg = s["config"]
    evac_part = f" (evacuated: {s['evacuated']})" if s.get("evacuated") else ""
    lines = [
        f"Scheduler: {s['scheduler']}  |  {cfg['elevators']} cars, {cfg['floors']} floors, "
        f"capacity {cfg['capacity']}, dwell {cfg['dwell_time']}",
        f"Passengers delivered: {s['delivered']}/{s['passengers']}{evac_part}   Duration: {s['duration_ticks']} ticks",
        "",
        f"{'':12}{'min':>7}{'mean':>8}{'median':>8}{'p95':>8}{'max':>7}",
    ]
    for key, label in (("wait_time", "wait"), ("travel_time", "travel"), ("total_time", "total")):
        d = s[key]
        if d:
            lines.append(
                f"{label:12}{d['min']:>7.0f}{d['mean']:>8.1f}{d['median']:>8.1f}{d['p95']:>8.1f}{d['max']:>7.0f}"
            )
    lines += ["", f"{'car':6}{'pax':>6}{'floors':>8}{'stops':>7}{'util':>7}{'maxload':>9}{'full':>6}"]
    for c in s["cars"]:
        lines.append(
            f"{c['car']:6}{c['passengers']:>6}{c['floors_travelled']:>8}{c['stops']:>7}"
            f"{c['utilisation']:>7.0%}{c['max_load']:>9}{c['capacity_denials']:>6}"
        )
    safety = s.get("safety")
    if safety and any(
        safety[k] for k in ("violations", "wait_alarms", "no_service_alarms",
                            "reassignments", "stuck_passengers", "evacuated", "fire_recall_ticks")
    ):
        recall_str = (
            ", ".join(str(x) for x in safety["fire_recall_ticks"])
            if safety["fire_recall_ticks"]
            else "-"
        )
        lines += [
            "",
            "Safety:",
            f"  violations={safety['violations']}  wait_alarms={safety['wait_alarms']}  "
            f"no_service={safety['no_service_alarms']}  reassignments={safety['reassignments']}  "
            f"stuck={safety['stuck_passengers']} (max {safety['max_stuck_ticks']}t)  "
            f"evacuated={safety['evacuated']}  recall_ticks={recall_str}",
        ]
    lines += ["", "Observations:"] + [f"  - {n}" for n in s["observations"]]
    return "\n".join(lines)
