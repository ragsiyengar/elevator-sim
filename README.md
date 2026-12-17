# Elevator System Simulation (Destination Dispatch)

Discrete-time Python simulation of a **Destination Dispatch** elevator system. Built with **Python 3.12+ and zero runtime dependencies** (stdlib only — no external data-structure, math, or plotting libraries).

![Mean Wait by Traffic Pattern & Scheduler](results/figures/pattern_comparison.svg)

---

## Quick Start

### Run directly (no install required)

```bash
# Run the sample input (default: marginal_cost scheduler)
PYTHONPATH=src python3 -m elevator_sim run examples/sample_requests.csv --elevators 2 --plot

# Try other schedulers, fairness tuning, express banks, or safety scenarios
PYTHONPATH=src python3 -m elevator_sim run examples/sample_requests.csv -e 2 -s nearest
PYTHONPATH=src python3 -m elevator_sim run examples/sample_requests.csv -e 2 -s marginal_cost --alpha 2.0
PYTHONPATH=src python3 -m elevator_sim run examples/sample_requests.csv -e 2 -s zoned
PYTHONPATH=src python3 -m elevator_sim run examples/sample_requests.csv -e 4 -f 60 --express "E1:1-30" --express "E2,E3:1,31-60"
PYTHONPATH=src python3 -m elevator_sim run examples/sample_requests.csv -e 2 --scenario scenarios/fire_drill.json --max-wait 120

# Generate synthetic building traffic (up_peak, down_peak, lunch, inter_floor)
PYTHONPATH=src python3 -m elevator_sim generate --pattern up_peak -n 500 -f 60 --rate 0.75 --seed 0 -o /tmp/up_peak.csv

# Reproduce all benchmark tables and SVG figures in results/
PYTHONPATH=src python3 -m elevator_sim compare -o results -n 500 -e 8 -f 60 -c 12 --rate 0.75 --seeds 3
```

### Optional editable install & test suite

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

elevator-sim run examples/sample_requests.csv --elevators 2
pytest -q
```

### Python API

```python
from elevator_sim import Request, SimConfig, simulate

requests = [
    Request(0, "passenger1", 1, 51),
    Request(0, "passenger2", 1, 37),
    Request(10, "passenger3", 20, 1),
]
sim = simulate(requests, scheduler="marginal_cost", config=SimConfig(num_elevators=2, num_floors=60))
print(sim.passengers["passenger3"].wait_time, sim.passengers["passenger3"].total_time)  # 43, 62
```

---

## Input & Output

**Input CSV** (`time,id,source,dest`):
```csv
time,id,source,dest
0,passenger1,1,51
0,passenger2,1,37
10,passenger3,20,1
```
Requests enter exclusively through `RequestFeed.release(t)`, so schedulers cannot peek ahead beyond tick `t`. Validation rejects negative times, duplicate/empty IDs, out-of-range floors, `source == dest`, and trips unreachable by any car when `--express` is used.

**Outputs** (written to `./output/` by default):
- `positions.csv` — floor of every car at every tick from `0` (`time,E0,E1,...`)
- `passengers.csv` — per-passenger timestamps, `wait_time`, `travel_time`, `total_time`, `reassignments`, `evacuated`, `stuck_ticks`
- `events.csv` — full event log (`request`, `assign`, `board`, `alight`, `evacuate`, fault/fire/alarm events)
- `summary.json` / `summary.txt` — min/mean/median/p95/max wait & total times, per-car utilization, capacity denials, safety counts, and observations
- `space_time.svg` — trajectory chart (when `--plot` is passed)

---

## Architecture & Design

See [docs/design.md](docs/design.md) for Mermaid diagrams of the package architecture, entities, tick/MPSC flow, and state lifecycles.

### Zero-Dependency Architecture & Scaling Design

A core constraint of this repository is **zero runtime dependencies** (`PYTHONPATH=src python3 -m elevator_sim ...` runs out of the box on stock Python 3.12+ without sacrificing asymptotic scaling):

- **Explicit State Modeling (`core/models.py`, `safety/scenarios.py`):** Uses Python `StrEnum` / `IntEnum` types (`Direction`, `CarMode`, `DoorState`, `PassengerState`, `EventKind`, `ScenarioType`) so operational modes, door states, and lifecycle transitions are type-safe while remaining directly serializable to CSV/JSON.
- **$O(\log S)$ Dual-Heap Stop Cursor (`core/schedule.py`):** Because Python's stdlib has no `TreeSet` (in an environment allowing one external dependency, `sortedcontainers.SortedSet` is the natural choice), `StopSchedule` implements the same `next_up` / `next_down` / `nearest` interface using two `heapq` heaps (`_up` min-heap, `_down` max-heap) partitioned around the car's current floor cursor and backed by reference-counted stop demand (lazy deletion).
- **Floor-Indexed Passenger Buckets (`core/elevator.py`):** Cars index riders by destination (`_riders_by_dest`) and waiting passengers by `(source, direction)` min-heap (`_assigned_by_source`), so `service_floor()` only touches passengers getting on/off at the current floor — no $O(R + A)$ full-car scans or quadratic list removals as floor counts and passenger loads scale.
- **Real-Time MPSC Ingestion (`realtime/live.py`):** `LiveInputHandler` + `LiveRunner` decouple concurrent producer threads from the single-writer `Simulation` loop with idempotency keys, backpressure, per-request validation, and `Future[Assignment]` resolution.
- **Simulation Loop (`core/simulation.py`, 1 tick = 1 floor):** Each tick `t` executes in a fixed order:
  1. Pre-tick hooks (faults, inspections, fire recall)
  2. Release requests with `time == t` via `RequestFeed`
  3. Immediately assign each new/unassigned passenger to an eligible `NORMAL` car via `car.assign(p)`
  4. Log every car's floor at tick `t`
  5. Step each car using **LOOK** movement: alight riders, board same-direction assigned passengers (oldest first, respecting capacity), then move 1 floor or hold for `--dwell` ticks
  6. Post-tick `SafetyMonitor` verifies shaft bounds, ≤1 floor/tick step, capacity, floor-event consistency, outage immobility, and `--max-wait` starvation alarms

### Dispatch Schedulers

| Scheduler | CLI Flag | Approach | Trade-Off |
|---|---|---|---|
| **Round Robin** | `-s round_robin` | Cycles across eligible cars ignoring state. | Simple baseline; high wait, even car count. |
| **Nearest Car** | `-s nearest` | Direction-aware pickup ETA, load tie-breaker. | Fast heuristic; collapses under bursts because it ignores capacity and herds passengers onto full cars. |
| **Zone-Based** | `-s zoned` | Splits non-lobby floors into contiguous bands with dedicated car groups; marginal-cost dispatch inside each zone (falls back to all cars on zone outage). | Strong in **up-peak** (fast low-rise turnarounds, destination clustering); less flexible in uniform inter-floor traffic. |
| **Marginal Cost** *(default)* | `-s marginal_cost` | **Minimum Insertion Cost Destination Dispatch.** Clones each candidate car and runs a pure single-car rollout (`simulate_car`) from `t` until idle, minimizing $\Delta C = \sum_i (w_i'^{\,\alpha} + r_i') - \sum_i (w_i^{\,\alpha} + r_i)$, where $w$ is wait and $r$ is ride time. | With `alpha=1` this directly optimizes `total_time`; batches shared stops/sweeps and accounts for capacity & dwell with zero future lookahead. |
| **Fair Marginal Cost** | `-s fair` (`--alpha 2.0`) | `MarginalCostScheduler(alpha=2.0)`. | Penalizes long waits super-linearly: lower max wait in exchange for a slightly higher mean (see the sweep below). |

### Safety & Fault Layer
- **`SafetyMonitor`** ([src/elevator_sim/safety/monitor.py](src/elevator_sim/safety/monitor.py)) runs independently post-tick in strict mode by default, raising `SafetyViolation` on any physical invariant breach.
- **`ScenarioRunner`** ([src/elevator_sim/safety/scenarios.py](src/elevator_sim/safety/scenarios.py)) supports JSON scenarios ([scenarios/](scenarios/)) for **breakdowns** (riders stuck until repair; waiting passengers reassigned), **planned inspections** (`DRAINING` lets riders exit before parking), **Phase I fire recall** (nonstop return to recall floor, rider evacuation, resume on all-clear), and **no-service coverage alarms**.
- Safety behaviors are **modeled on** ASME A17.1 and NYC DOB concepts for realism (not regulatory compliance). In real buildings, safety interlocks reside in certified on-site hardware, never cloud software.

---

## Benchmark Results

Results from [`results/comparison.md`](results/comparison.md): 8 cars, 60 floors, capacity 12, 500 requests per run at Poisson rate `0.75`/tick, averaged over 3 seeds. Raw CSVs are in [`results/`](results/). Every scheduler is shown for every pattern; `marginal_cost_a2` is the `fair` preset (`alpha=2.0`). Three seeds is a small sample, so differences of a few ticks are within run-to-run noise.

### Schedulers × Traffic Patterns (`dwell=1`)

| Pattern | Scheduler | Mean Wait | p95 Wait | Max Wait | Mean Total | p95 Total | Full Denials |
|---|---|---:|---:|---:|---:|---:|---:|
| `up_peak` (85% lobby→upper) | `round_robin` | 58.7 | 117.3 | 176.7 | 92.0 | 160.4 | 1.0 |
|  | `nearest` | 108.1 | 342.4 | 544.7 | 142.0 | 374.6 | 381.7 |
|  | `zoned` | 30.6 | 76.4 | 108.7 | 62.5 | 128.1 | 2.3 |
|  | `marginal_cost` | 30.1 | 54.4 | 73.0 | 64.0 | 110.3 | 0.0 |
|  | `marginal_cost_a2` | 31.4 | 53.0 | 59.3 | 65.6 | 110.0 | 0.0 |
| `down_peak` (85% upper→lobby) | `round_robin` | 58.7 | 118.3 | 232.0 | 92.0 | 160.0 | 2.3 |
|  | `nearest` | 37.2 | 145.2 | 480.3 | 70.1 | 166.8 | 68.0 |
|  | `zoned` | 35.5 | 88.0 | 238.3 | 67.5 | 138.4 | 5.3 |
|  | `marginal_cost` | 19.2 | 53.0 | 96.3 | 51.2 | 109.4 | 2.7 |
|  | `marginal_cost_a2` | 18.2 | 51.7 | 74.0 | 50.7 | 109.0 | 0.7 |
| `lunch` (45/45/10 mixed) | `round_robin` | 57.4 | 115.7 | 129.7 | 90.0 | 156.4 | 0.0 |
|  | `nearest` | 29.3 | 135.1 | 202.3 | 62.6 | 157.4 | 35.0 |
|  | `zoned` | 29.9 | 85.8 | 118.3 | 61.9 | 138.4 | 0.0 |
|  | `marginal_cost` | 12.6 | 32.4 | 66.7 | 45.1 | 82.0 | 0.0 |
|  | `marginal_cost_a2` | 12.1 | 35.4 | 59.0 | 45.1 | 84.4 | 0.3 |
| `inter_floor` (uniform) | `round_robin` | 62.2 | 123.7 | 140.7 | 86.8 | 158.3 | 0.0 |
|  | `nearest` | 23.0 | 95.7 | 148.0 | 48.6 | 117.0 | 0.3 |
|  | `zoned` | 39.8 | 93.0 | 125.7 | 65.7 | 124.7 | 0.0 |
|  | `marginal_cost` | 16.0 | 39.7 | 93.3 | 40.6 | 78.4 | 0.0 |
|  | `marginal_cost_a2` | 12.8 | 32.0 | 58.7 | 37.9 | 75.7 | 0.0 |

![Wait-Time CDF — Up-Peak Rush](results/figures/wait_cdf_up_peak.svg)

### Express Hybrid Bank vs Standard Bank (`up_peak`, `dwell=1`)

2 all-floor cars + 3 local (`1–30`) + 3 high-rise express (`1, 31–60`). Express lowers mean wait for `marginal_cost` (30.1 → 24.1, -20%) and `nearest` (108.1 → 58.5, -46%), but the worst case gets worse: `marginal_cost` max wait goes 73.0 → 110.7 (+52%) and `nearest` 544.7 → 601.3. A likely cause is that fewer cars serve each floor, so an unlucky passenger has fewer options.

| Bank | Scheduler | Mean Wait | p95 Wait | Max Wait | Mean Total | Full Denials |
|---|---|---:|---:|---:|---:|---:|
| `standard` | `nearest` | 108.1 | 342.4 | 544.7 | 142.0 | 381.7 |
| `standard` | `marginal_cost` | 30.1 | 54.4 | 73.0 | 64.0 | 0.0 |
| `standard` | `marginal_cost_a2` | 31.4 | 53.0 | 59.3 | 65.6 | 0.0 |
| `express_hybrid` | `nearest` | 58.5 | 194.0 | 601.3 | 91.9 | 159.7 |
| `express_hybrid` | `marginal_cost` | 24.1 | 56.4 | 110.7 | 57.1 | 0.0 |
| `express_hybrid` | `marginal_cost_a2` | 24.3 | 55.7 | 97.3 | 57.4 | 0.0 |

### Fairness Exponent Sweep (`up_peak`, `dwell=1`)

`alpha` applies to wait time only (cost per passenger = `wait^alpha + travel`). Going from `alpha=1` to `alpha=2` cuts max wait 73.0 → 59.3 (-19%) for a small rise in mean wait (30.1 → 31.4). Above `alpha≈1.5` there is little further gain.

| Alpha | Mean Wait | p95 Wait | Max Wait | Mean Total | p95 Total | Full Denials |
|---|---|---:|---:|---:|---:|---:|
| 1 | 30.1 | 54.4 | 73.0 | 64.0 | 110.3 | 0.0 |
| 1.25 | 32.9 | 54.7 | 65.0 | 67.0 | 111.3 | 0.0 |
| 1.5 | 32.5 | 54.3 | 59.0 | 66.8 | 110.7 | 0.0 |
| 2 | 31.4 | 53.0 | 59.3 | 65.6 | 110.0 | 0.0 |
| 3 | 31.6 | 53.4 | 61.7 | 65.9 | 110.0 | 0.0 |

![Fairness vs Efficiency Trade-Off](results/figures/fairness_curve.svg)

### Fire Recall Trajectory

![Space-Time Trajectory During Fire Recall](results/figures/space_time_fire_drill.svg)

---

## Assumptions, Simplifications & Trade-Offs

- **Kinematics:** Constant speed (1 floor/tick), no acceleration/jerk curves; door dwell is a configurable integer `--dwell` (default `0`, compared at `1`).
- **Floor numbering:** Floors `1..n`, lobby at floor `1`; cars start at floor `1` (or lowest served floor for express cars).
- **Permanent assignment:** Under normal operation passengers never switch cars, even if a car arrives full (making capacity-aware dispatch critical). The only exception is a car leaving `NORMAL` mode (`breakdown`, `inspection`, `fire`), where *not-yet-boarded* passengers are reassigned without changing their destination.
- **Event-jumping rollouts:** `MarginalCostScheduler` clones candidate cars and jumps directly between active stop floors (`simulate_car`) when doors are closed, designed to give the same arrival times as tick-by-tick `Elevator.step()` (capacity, dwell, turnarounds) without scanning every intermediate floor; a test checks this against the full `Simulation` on a small capacity-and-dwell case.
- **Express single-leg trips:** Express banks require at least one car serving both `source` and `dest` (validated upfront); multi-leg sky-lobby transfers are out of scope.

---

## Time Spent & Tooling

~6–7 hours covering architecture, core simulation & invariant testing, five dispatch schedulers, express banks, safety/fault scenarios, reproducible benchmarking/SVG charts, and documentation. Built with **Antigravity** and **Gemini 4 Neon**.

---

## What I'd Improve With More Time

- **Regime-adaptive dispatch:** Detect up-peak/down-peak/off-peak from rolling arrival statistics and blend soft zone affinity into `MarginalCostScheduler`.
- **Idle car parking:** Proactively stage idle cars at the lobby during morning up-peak or distribute them across zones during lulls.
- **Sky lobbies & transfers:** Multi-leg routing between express shuttles and local sky-lobby banks.
- **Richer physics & energy:** Acceleration profiles, load-dependent door dwell times, and counterweight energy terms in the cost function.
- **Composite per-bank schedulers:** Compose different inner `Scheduler` policies per elevator bank (e.g., batched up-peak express shuttles + marginal-cost local banks) without changing `Simulation`.
