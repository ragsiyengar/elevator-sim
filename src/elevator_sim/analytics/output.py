"""Write the run's outputs to disk."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from ..core.simulation import Simulation
from .stats import format_summary, summarize


def write_positions(sim: Simulation, path: Path) -> None:
    """One row per tick: time, then each car's floor at that time."""
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time"] + [c.name for c in sim.elevators])
        for t, floors in enumerate(sim.position_log):
            w.writerow([t] + floors)


def write_passengers(sim: Simulation, path: Path) -> None:
    cols = ["id", "source", "dest", "car", "request_time", "board_time", "arrival_time",
            "wait_time", "travel_time", "total_time", "reassignments", "evacuated", "stuck_ticks"]
    car_names = {c.id: c.name for c in sim.elevators}
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for p in sorted(sim.passengers.values(), key=lambda p: (p.request_time, p.id)):
            car = car_names[p.car_id] if p.car_id is not None else ""
            w.writerow([p.id, p.source, p.dest, car, p.request_time, p.board_time, p.arrival_time,
                        p.wait_time, p.travel_time, p.total_time, p.reassignments,
                        int(p.evacuated), p.stuck_ticks])


def write_events(sim: Simulation, path: Path) -> None:
    car_names = {c.id: c.name for c in sim.elevators}
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "event", "passenger", "car", "floor", "detail"])
        for e in sim.events:
            car = car_names[e.car] if e.car is not None else ""
            w.writerow([e.time, e.kind, e.passenger or "", car, e.floor if e.floor is not None else "", e.detail])


def write_outputs(sim: Simulation, out_dir: str | Path) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    write_positions(sim, out / "positions.csv")
    write_passengers(sim, out / "passengers.csv")
    write_events(sim, out / "events.csv")
    summary = summarize(sim)
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    (out / "summary.txt").write_text(format_summary(summary) + "\n")
    return summary
