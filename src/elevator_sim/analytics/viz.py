"""Zero-dependency SVG visualizations for simulation runs and scheduler comparisons.

Uses pure Python stdlib to emit crisp vector SVG charts that render natively on
GitHub, in browsers, and in slide decks without requiring matplotlib.
"""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..core.simulation import Simulation

PALETTE = [
    "#2563eb",  # blue
    "#dc2626",  # red
    "#059669",  # emerald
    "#d97706",  # amber
    "#7c3aed",  # violet
    "#0891b2",  # cyan
    "#db2777",  # pink
    "#4f46e5",  # indigo
    "#65a30d",  # lime
    "#ea580c",  # orange
]


def _svg_header(width: int, height: int, title: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-label="{escape(title)}">',
        "<style>",
        '  text { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; fill: #1f2937; }',
        "  .title { font-size: 16px; font-weight: 700; }",
        "  .subtitle { font-size: 11px; fill: #6b7280; }",
        "  .axis-label { font-size: 12px; font-weight: 600; fill: #374151; }",
        "  .tick { font-size: 10px; fill: #4b5563; }",
        "  .legend { font-size: 11px; fill: #1f2937; }",
        "  .grid { stroke: #e5e7eb; stroke-width: 1; }",
        "  .axis { stroke: #9ca3af; stroke-width: 1.2; }",
        "</style>",
        f'<rect width="{width}" height="{height}" fill="#ffffff" rx="6"/>',
    ]


def _nice_ticks(lo: float, hi: float, count: int = 5) -> list[float]:
    if hi <= lo:
        return [lo]
    step = (hi - lo) / count
    mag = 10 ** (len(str(int(max(step, 1)))) - 1) if step >= 1 else 0.1
    for mult in (1, 2, 2.5, 5, 10):
        nice = mag * mult
        if nice >= step:
            step = nice
            break
    start = int(lo // step) * step
    ticks = []
    v = start
    while v <= hi + 1e-9:
        if v >= lo - 1e-9:
            ticks.append(round(v, 4))
        v += step
    return ticks or [lo, hi]


def plot_space_time(
    sim: Simulation,
    path: str | Path,
    *,
    title: str | None = None,
    max_tick: int | None = None,
    width: int = 920,
    height: int = 440,
) -> Path:
    """Plot elevator floor trajectories over time, with board/alight/evacuate markers."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    log = sim.position_log
    t_max = min(len(log) - 1, max_tick) if max_tick is not None else max(len(log) - 1, 1)
    n_floors = sim.config.num_floors
    chart_title = title or f"Space-Time Diagram ({sim.scheduler.name}, {len(sim.elevators)} cars)"

    ml, mr, mt, mb = 64, 130, 52, 52
    pw, ph = width - ml - mr, height - mt - mb

    def sx(t: float) -> float:
        return ml + (t / max(t_max, 1)) * pw

    def sy(floor: float) -> float:
        return mt + ph - ((floor - 1) / max(n_floors - 1, 1)) * ph

    lines = _svg_header(width, height, chart_title)
    lines.append(f'<text x="{ml}" y="28" class="title">{escape(chart_title)}</text>')
    lines.append(
        f'<text x="{ml}" y="44" class="subtitle">'
        f"Floors 1..{n_floors}, ticks 0..{t_max} | circles=board, squares=alight, x=evacuate</text>"
    )

    # Shade fire-recall / breakdown windows if present in events.
    fire_starts = [e.time for e in sim.events if e.kind == "fire_start"]
    fire_ends = [e.time for e in sim.events if e.kind == "fire_end"]
    for idx, fs in enumerate(fire_starts):
        fe = fire_ends[idx] if idx < len(fire_ends) else t_max
        if fs <= t_max:
            x1, x2 = sx(fs), sx(min(fe, t_max))
            lines.append(
                f'<rect x="{x1:.1f}" y="{mt}" width="{max(1.0, x2 - x1):.1f}" height="{ph}" '
                f'fill="#fee2e2" opacity="0.65"/>'
            )
            lines.append(
                f'<text x="{x1 + 4:.1f}" y="{mt + 14}" class="tick" fill="#991b1b">FIRE RECALL</text>'
            )

    # Grid & axes.
    for f in _nice_ticks(1, n_floors, 6):
        if f < 1 or f > n_floors:
            continue
        y = sy(f)
        lines.append(f'<line x1="{ml}" y1="{y:.1f}" x2="{ml + pw}" y2="{y:.1f}" class="grid"/>')
        lines.append(f'<text x="{ml - 8}" y="{y + 4:.1f}" text-anchor="end" class="tick">{int(f)}</text>')
    for tv in _nice_ticks(0, t_max, 8):
        x = sx(tv)
        lines.append(f'<line x1="{x:.1f}" y1="{mt}" x2="{x:.1f}" y2="{mt + ph}" class="grid"/>')
        lines.append(f'<text x="{x:.1f}" y="{mt + ph + 16}" text-anchor="middle" class="tick">{int(tv)}</text>')

    lines.append(f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt + ph}" class="axis"/>')
    lines.append(f'<line x1="{ml}" y1="{mt + ph}" x2="{ml + pw}" y2="{mt + ph}" class="axis"/>')
    lines.append(
        f'<text x="{ml + pw / 2:.1f}" y="{height - 12}" text-anchor="middle" class="axis-label">Time (ticks)</text>'
    )
    lines.append(
        f'<text x="18" y="{mt + ph / 2:.1f}" text-anchor="middle" class="axis-label" '
        f'transform="rotate(-90 18 {mt + ph / 2:.1f})">Floor</text>'
    )

    # Car polylines (decimate only collinear interior points to keep SVG compact).
    car_colors = {c.id: PALETTE[i % len(PALETTE)] for i, c in enumerate(sim.elevators)}
    for ci, car in enumerate(sim.elevators):
        pts: list[tuple[int, int]] = []
        for t in range(t_max + 1):
            fl = log[t][ci]
            if len(pts) >= 2:
                (t0, f0), (t1, f1) = pts[-2], pts[-1]
                if (f1 - f0) * (t - t1) == (fl - f1) * (t1 - t0):
                    pts[-1] = (t, fl)
                    continue
            pts.append((t, fl))
        coord_str = " ".join(f"{sx(t):.1f},{sy(fl):.1f}" for t, fl in pts)
        color = car_colors[car.id]
        lines.append(
            f'<polyline fill="none" stroke="{color}" stroke-width="2" '
            f'stroke-linejoin="round" points="{coord_str}"/>'
        )

    # Event markers (limit density if huge run so SVG stays readable).
    ev_filtered = [
        e for e in sim.events if e.time <= t_max and e.kind in ("board", "alight", "evacuate")
    ]
    if len(ev_filtered) <= 600:
        for e in ev_filtered:
            if e.car is None or e.floor is None:
                continue
            x, y = sx(e.time), sy(e.floor)
            color = car_colors.get(e.car, "#111827")
            if e.kind == "board":
                lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="{color}" stroke="#fff" stroke-width="0.8"/>')
            elif e.kind == "alight":
                lines.append(
                    f'<rect x="{x - 2.6:.1f}" y="{y - 2.6:.1f}" width="5.2" height="5.2" '
                    f'fill="#fff" stroke="{color}" stroke-width="1.3"/>'
                )
            else:
                lines.append(
                    f'<path d="M{x-3.5:.1f},{y-3.5:.1f} L{x+3.5:.1f},{y+3.5:.1f} '
                    f'M{x-3.5:.1f},{y+3.5:.1f} L{x+3.5:.1f},{y-3.5:.1f}" stroke="#991b1b" stroke-width="1.6"/>'
                )

    # Legend.
    lx = ml + pw + 16
    for i, car in enumerate(sim.elevators):
        ly = mt + 14 + i * 20
        color = car_colors[car.id]
        lines.append(f'<line x1="{lx}" y1="{ly - 4}" x2="{lx + 18}" y2="{ly - 4}" stroke="{color}" stroke-width="2.5"/>')
        lines.append(f'<text x="{lx + 24}" y="{ly}" class="legend">{escape(car.name)}</text>')

    lines.append("</svg>")
    out.write_text("\n".join(lines) + "\n")
    return out


def plot_wait_cdf(
    wait_series: Mapping[str, Sequence[float]],
    path: str | Path,
    *,
    title: str = "Wait-Time Cumulative Distribution (CDF)",
    subtitle: str = "Further left and higher is better (shorter waits, tighter tails)",
    width: int = 860,
    height: int = 420,
) -> Path:
    """Plot empirical CDF curves of wait times for multiple schedulers."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    ml, mr, mt, mb = 64, 170, 56, 52
    pw, ph = width - ml - mr, height - mt - mb

    all_vals = [v for vals in wait_series.values() for v in vals]
    x_max = max(all_vals) if all_vals else 1.0
    x_max = max(x_max, 1.0)

    def sx(v: float) -> float:
        return ml + (v / x_max) * pw

    def sy(p: float) -> float:
        return mt + ph - p * ph

    lines = _svg_header(width, height, title)
    lines.append(f'<text x="{ml}" y="28" class="title">{escape(title)}</text>')
    lines.append(f'<text x="{ml}" y="44" class="subtitle">{escape(subtitle)}</text>')

    # Horizontal grid (0%..100%) + p95 reference line.
    for pct in (0, 25, 50, 75, 95, 100):
        y = sy(pct / 100)
        dash = ' stroke-dasharray="4 3"' if pct == 95 else ""
        stroke = "#ef4444" if pct == 95 else "#e5e7eb"
        lines.append(f'<line x1="{ml}" y1="{y:.1f}" x2="{ml + pw}" y2="{y:.1f}" stroke="{stroke}" stroke-width="1"{dash}/>')
        lines.append(f'<text x="{ml - 8}" y="{y + 4:.1f}" text-anchor="end" class="tick">{pct}%</text>')

    for xv in _nice_ticks(0, x_max, 6):
        x = sx(xv)
        lines.append(f'<line x1="{x:.1f}" y1="{mt}" x2="{x:.1f}" y2="{mt + ph}" class="grid"/>')
        lines.append(f'<text x="{x:.1f}" y="{mt + ph + 16}" text-anchor="middle" class="tick">{int(xv)}</text>')

    lines.append(f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt + ph}" class="axis"/>')
    lines.append(f'<line x1="{ml}" y1="{mt + ph}" x2="{ml + pw}" y2="{mt + ph}" class="axis"/>')
    lines.append(f'<text x="{ml + pw / 2:.1f}" y="{height - 12}" text-anchor="middle" class="axis-label">Wait Time (ticks)</text>')
    lines.append(
        f'<text x="18" y="{mt + ph / 2:.1f}" text-anchor="middle" class="axis-label" '
        f'transform="rotate(-90 18 {mt + ph / 2:.1f})">Share of Passengers</text>'
    )

    lx = ml + pw + 16
    for idx, (label, vals) in enumerate(wait_series.items()):
        color = PALETTE[idx % len(PALETTE)]
        xs = sorted(vals)
        if xs:
            n = len(xs)
            # Sample up to 250 quantiles for smooth, compact polylines.
            step = max(1, n // 250)
            pts = [(0.0, 0.0)]
            for i in range(0, n, step):
                pts.append((xs[i], (i + 1) / n))
            if pts[-1][0] != xs[-1] or pts[-1][1] != 1.0:
                pts.append((xs[-1], 1.0))
            coord_str = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in pts)
            lines.append(
                f'<polyline fill="none" stroke="{color}" stroke-width="2.4" points="{coord_str}"/>'
            )
        ly = mt + 18 + idx * 24
        lines.append(f'<line x1="{lx}" y1="{ly - 4}" x2="{lx + 20}" y2="{ly - 4}" stroke="{color}" stroke-width="2.6"/>')
        lines.append(f'<text x="{lx + 26}" y="{ly}" class="legend">{escape(label)}</text>')

    lines.append("</svg>")
    out.write_text("\n".join(lines) + "\n")
    return out


def plot_fairness_curve(
    rows: Sequence[Mapping[str, Any]],
    path: str | Path,
    *,
    title: str = "Fairness vs Efficiency Trade-Off (alpha sweep)",
    subtitle: str = "MarginalCostScheduler: wait-time metrics across fairness exponent alpha",
    width: int = 860,
    height: int = 420,
) -> Path:
    """Plot mean, p95, and max wait time vs alpha."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    ml, mr, mt, mb = 64, 150, 56, 56
    pw, ph = width - ml - mr, height - mt - mb

    alphas = [float(r["alpha"]) for r in rows]
    y_max = max(
        max(float(r["wait_max"]), float(r["wait_p95"]), float(r["wait_mean"]))
        for r in rows
    ) if rows else 1.0
    y_max = max(y_max * 1.12, 1.0)

    def sx(i: int) -> float:
        if len(rows) <= 1:
            return ml + pw / 2
        return ml + (i / (len(rows) - 1)) * pw

    def sy(v: float) -> float:
        return mt + ph - (v / y_max) * ph

    lines = _svg_header(width, height, title)
    lines.append(f'<text x="{ml}" y="28" class="title">{escape(title)}</text>')
    lines.append(f'<text x="{ml}" y="44" class="subtitle">{escape(subtitle)}</text>')

    for yv in _nice_ticks(0, y_max, 5):
        y = sy(yv)
        lines.append(f'<line x1="{ml}" y1="{y:.1f}" x2="{ml + pw}" y2="{y:.1f}" class="grid"/>')
        lines.append(f'<text x="{ml - 8}" y="{y + 4:.1f}" text-anchor="end" class="tick">{yv:.0f}</text>')

    for i, a in enumerate(alphas):
        x = sx(i)
        lines.append(f'<line x1="{x:.1f}" y1="{mt}" x2="{x:.1f}" y2="{mt + ph}" class="grid"/>')
        lines.append(f'<text x="{x:.1f}" y="{mt + ph + 18}" text-anchor="middle" class="tick">alpha={a:g}</text>')

    lines.append(f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt + ph}" class="axis"/>')
    lines.append(f'<line x1="{ml}" y1="{mt + ph}" x2="{ml + pw}" y2="{mt + ph}" class="axis"/>')
    lines.append(f'<text x="{ml + pw / 2:.1f}" y="{height - 12}" text-anchor="middle" class="axis-label">Fairness Exponent (alpha)</text>')
    lines.append(
        f'<text x="18" y="{mt + ph / 2:.1f}" text-anchor="middle" class="axis-label" '
        f'transform="rotate(-90 18 {mt + ph / 2:.1f})">Wait Time (ticks)</text>'
    )

    metrics = [
        ("wait_mean", "Mean wait", PALETTE[0]),
        ("wait_p95", "p95 wait", PALETTE[3]),
        ("wait_max", "Max wait", PALETTE[1]),
    ]
    lx = ml + pw + 18
    for mi, (key, label, color) in enumerate(metrics):
        pts = [(sx(i), sy(float(r[key]))) for i, r in enumerate(rows)]
        coord_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        lines.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.5" points="{coord_str}"/>')
        for (x, y), r in zip(pts, rows):
            val = float(r[key])
            lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.2" fill="{color}" stroke="#fff" stroke-width="1.2"/>')
            lines.append(
                f'<text x="{x:.1f}" y="{y - 8:.1f}" text-anchor="middle" class="tick">{val:.1f}</text>'
            )
        ly = mt + 20 + mi * 24
        lines.append(f'<line x1="{lx}" y1="{ly - 4}" x2="{lx + 20}" y2="{ly - 4}" stroke="{color}" stroke-width="2.5"/>')
        lines.append(f'<text x="{lx + 26}" y="{ly}" class="legend">{escape(label)}</text>')

    lines.append("</svg>")
    out.write_text("\n".join(lines) + "\n")
    return out


def plot_pattern_comparison(
    rows: Sequence[Mapping[str, Any]],
    path: str | Path,
    *,
    metric: str = "wait_mean",
    title: str = "Mean Wait Time by Traffic Pattern & Scheduler",
    subtitle: str = "Averaged across seeds (lower is better)",
    width: int = 920,
    height: int = 430,
) -> Path:
    """Grouped bar chart of `metric` across traffic patterns and schedulers."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    ml, mr, mt, mb = 64, 165, 56, 56
    pw, ph = width - ml - mr, height - mt - mb

    patterns = list(dict.fromkeys(str(r["pattern"]) for r in rows))
    schedulers = list(dict.fromkeys(str(r["scheduler"]) for r in rows))
    lookup = {(str(r["pattern"]), str(r["scheduler"])): float(r[metric]) for r in rows}

    y_max = max(lookup.values(), default=1.0) * 1.15
    y_max = max(y_max, 1.0)

    def sy(v: float) -> float:
        return mt + ph - (v / y_max) * ph

    lines = _svg_header(width, height, title)
    lines.append(f'<text x="{ml}" y="28" class="title">{escape(title)}</text>')
    lines.append(f'<text x="{ml}" y="44" class="subtitle">{escape(subtitle)}</text>')

    for yv in _nice_ticks(0, y_max, 5):
        y = sy(yv)
        lines.append(f'<line x1="{ml}" y1="{y:.1f}" x2="{ml + pw}" y2="{y:.1f}" class="grid"/>')
        lines.append(f'<text x="{ml - 8}" y="{y + 4:.1f}" text-anchor="end" class="tick">{yv:.0f}</text>')

    lines.append(f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt + ph}" class="axis"/>')
    lines.append(f'<line x1="{ml}" y1="{mt + ph}" x2="{ml + pw}" y2="{mt + ph}" class="axis"/>')
    lines.append(
        f'<text x="18" y="{mt + ph / 2:.1f}" text-anchor="middle" class="axis-label" '
        f'transform="rotate(-90 18 {mt + ph / 2:.1f})">Mean Wait (ticks)</text>'
    )

    n_groups = max(len(patterns), 1)
    n_bars = max(len(schedulers), 1)
    group_w = pw / n_groups
    bar_pad = group_w * 0.14
    bar_w = (group_w - 2 * bar_pad) / n_bars

    for gi, pat in enumerate(patterns):
        gx = ml + gi * group_w
        lines.append(
            f'<text x="{gx + group_w / 2:.1f}" y="{mt + ph + 20}" text-anchor="middle" class="axis-label">{escape(pat)}</text>'
        )
        for bi, sched in enumerate(schedulers):
            val = lookup.get((pat, sched), 0.0)
            bx = gx + bar_pad + bi * bar_w + 1
            bw = max(bar_w - 2, 2)
            by = sy(val)
            bh = mt + ph - by
            color = PALETTE[bi % len(PALETTE)]
            lines.append(
                f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" fill="{color}" rx="2"/>'
            )
            lines.append(
                f'<text x="{bx + bw / 2:.1f}" y="{by - 4:.1f}" text-anchor="middle" class="tick">{val:.0f}</text>'
            )

    lx = ml + pw + 16
    for bi, sched in enumerate(schedulers):
        ly = mt + 20 + bi * 24
        color = PALETTE[bi % len(PALETTE)]
        lines.append(f'<rect x="{lx}" y="{ly - 10}" width="14" height="12" fill="{color}" rx="2"/>')
        lines.append(f'<text x="{lx + 20}" y="{ly}" class="legend">{escape(sched)}</text>')

    lines.append("</svg>")
    out.write_text("\n".join(lines) + "\n")
    return out
