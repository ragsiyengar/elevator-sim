# Destination-Dispatch Elevator Simulator — Build & Regeneration Specification

This document describes the project's architecture, physics, algorithms, CLI, outputs and test guarantees. It is a guide, not a byte-for-byte rebuild recipe: where it and the code or tests disagree, the code and tests are the source of truth.

---

## 1. Constraints & Project Setup

- **Language & Runtime:** Python **3.12+**, **zero runtime dependencies** (Python standard library only, including SVG chart generation).
- **Packaging (`pyproject.toml`):**
  - Build backend: `setuptools.build_meta` (`requires = ["setuptools>=61.0"]`), `src/` layout (`where = ["src"]`).
  - Package name: `elevator-sim`, CLI entry point: `elevator-sim = "elevator_sim:main"`.
  - Optional dev dependency: `pytest>=8.0` under `[project.optional-dependencies] dev`.
  - Must also run directly without installation via `PYTHONPATH=src python3 -m elevator_sim ...`.

### Directory Layout
```text
pyproject.toml
README.md
examples/
  sample_requests.csv
scenarios/
  one_car_down.json
  inspection.json
  fire_drill.json
src/elevator_sim/
  __init__.py          # Public API re-exports + main()
  __main__.py          # python3 -m elevator_sim entry point
  cli.py               # Subcommands: run, generate, compare
  core/
    __init__.py
    models.py          # Direction, CarMode, DoorState, PassengerState, EventKind, Request, Passenger
    schedule.py        # StopSchedule: ordered stop set (two heaps around the car's floor)
    elevator.py        # Elevator car kinematics (LOOK), dwell, DRAINING, FIRE_RECALL
    requests_io.py     # CSV load/write, validation, no-peek RequestFeed
    express.py         # --express spec parser and elevator bank builder
    simulation.py      # SimConfig, LogEvent, Simulation tick loop, simulate()
  schedulers/
    __init__.py        # SCHEDULERS registry + make_scheduler()
    base.py            # Abstract Scheduler interface
    round_robin.py     # RoundRobinScheduler
    nearest_car.py     # NearestCarScheduler + pickup_eta()
    marginal_cost.py   # MarginalCostScheduler + pure simulate_car() rollout
    zoned.py           # ZonedScheduler (floor bands + intra-zone marginal cost)
  safety/
    __init__.py
    monitor.py         # Independent post-tick SafetyMonitor + SafetyViolation
    scenarios.py       # Pre-tick ScenarioRunner (breakdown, inspection, fire, coverage alarm)
  realtime/
    __init__.py
    live.py            # Thread-safe MPSC LiveInputHandler, LiveRunner, TickSnapshot
  analytics/
    __init__.py
    traffic.py         # Seeded Poisson traffic generators + random_requests
    stats.py           # Percentiles, summary dict, safety stats, observations, text table
    output.py          # positions.csv, passengers.csv, events.csv, summary.{json,txt}
    viz.py             # Pure-stdlib SVG charts (space-time, wait CDF, fairness, pattern bars)
    experiments.py     # Reproducible multi-seed comparison grids + comparison.md
tests/
  conftest.py          # InvariantChecker (thin wrapper on strict SafetyMonitor) + checked fixture
  test_simulation.py
  test_marginal_cost.py
  test_zoned.py
  test_safety.py
  test_traffic_express_viz.py
  test_cli.py
  test_live.py
  test_schedule_and_models.py
```

---

## 2. Core Data Model (`models.py`)

- **`Direction(IntEnum)`:** `DOWN = -1`, `IDLE = 0`, `UP = 1`.
- **`CarMode(StrEnum)`:** `NORMAL = "normal"`, `DRAINING = "draining"`, `OUT_OF_SERVICE = "out_of_service"`, `FIRE_RECALL = "fire_recall"`. Only `NORMAL` cars accept new assignments.
- **`DoorState(StrEnum)`:** `CLOSED`, `OPEN`. **`PassengerState(StrEnum)`** (derived from timestamps): `WAITING`, `ASSIGNED`, `RIDING`, `DELIVERED`, `EVACUATED`. **`EventKind(StrEnum)`:** every log event type (`request`, `assign`, `board`, `alight`, `evacuate`, `wait_alarm`, `safety_violation`, `no_service`, breakdown/inspection/fire start and end, `fire_recall_complete`).
- **`Request` (`@dataclass(frozen=True)`):** `time: int`, `id: str`, `source: int`, `dest: int`.
- **`Passenger` (`@dataclass(eq=False)` — identity equality for safe list removal):**
  - Required: `id: str`, `source: int`, `dest: int`, `request_time: int`.
  - Lifecycle fields: `car_id: int | None = None`, `assign_time: int | None = None`, `board_time: int | None = None`, `arrival_time: int | None = None`, `reassignments: int = 0`, `evacuated: bool = False`, `evacuation_time: int | None = None`, `stuck_ticks: int = 0`.
  - Methods/properties:
    - `from_request(r: Request) -> Passenger`
    - `clone() -> Passenger` (lightweight direct-constructor copy; do **not** rely on `copy.deepcopy`)
    - `direction -> Direction` (`UP` if `dest > source` else `DOWN`)
    - `distance -> int` (`abs(dest - source)`)
    - `wait_time -> int | None` (`board_time - request_time`)
    - `travel_time -> int | None` (`arrival_time - board_time`)
    - `total_time -> int | None` (`arrival_time - request_time`)
    - `delivered -> bool` (`arrival_time is not None`)

---

## 3. Input Validation & No-Peek Feed (`requests_io.py`)

- CSV columns: `time,id,source,dest` (raises `InvalidRequestError(ValueError)` on missing columns or unparseable rows).
- `validate_requests(requests, num_floors)` rejects:
  - empty `id` or duplicate `id`
  - `time < 0`
  - `source` or `dest` outside `1..num_floors`
  - `source == dest`
- **`RequestFeed`:**
  - Initializes `self._pending = deque(sorted(requests, key=lambda r: r.time))` (Python stable sort preserves input order for ties).
  - `release(t)` pops and returns only requests with `time <= t`.
  - This is the **sole** ingestion channel into `Simulation`, structurally preventing any scheduler from peeking at future requests.

---

## 4. Single-Car Physics & LOOK Movement (`elevator.py`)

### State & Metrics
- State: `id`, `capacity`, `floor=1`, `direction=Direction.IDLE`, `mode=CarMode.NORMAL`, `served_floors: frozenset[int] | None = None`, `recall_floor=1`, `dwell_remaining=0`, `_stopped_here=False`, `_denied_ids: set[str]`, `door_state: DoorState`. Passengers are bucketed rather than kept in flat lists: riders by destination (`_riders_by_dest`), assigned waiters by `(source, direction)` in heaps ordered by `(request_time, id)` (`_assigned_by_source`). `riders` / `assigned` are read-only list properties built from those buckets. Stops are tracked in a `StopSchedule`.
- Metrics: `floors_travelled`, `stops`, `passengers_served`, `max_load`, `ticks_moving`, `ticks_stopped`, `capacity_denials`.
- `clone() -> Elevator`: lightweight copy of movement/passenger state (cloning `riders`, `assigned`, and `_denied_ids`) for fast, side-effect-free scheduler rollouts.
- `targets() -> set[int]`: active floors in the `StopSchedule` (rider destinations and assigned pickups).
- `has_targets(direction)` / `next_stop(direction)`: nearest active stop strictly ahead in `direction`, via `StopSchedule.next_up()` / `next_down()`.

### Per-Tick `step(t, dwell_time=0) -> list[tuple[EventKind, Passenger]]`
1. **`OUT_OF_SERVICE`:** Increment `p.stuck_ticks += 1` for every rider, increment `ticks_stopped += 1`, return `[]`.
2. **`FIRE_RECALL`:** Life-safety override (clears `dwell_remaining`, `_stopped_here`, `_denied_ids`).
   - If `floor == recall_floor`: evacuate every rider (`p.evacuated = True`, `p.evacuation_time = t`, emit `("evacuate", p)`), empty `riders`, increment `stops` if anyone exited, set `direction = IDLE`, `ticks_stopped += 1`, return events.
   - Else: move 1 floor directly toward `recall_floor` (no stops, no boarding, no intermediate alighting), increment `floors_travelled` and `ticks_moving`, return `[]`.
3. **`NORMAL` or `DRAINING`:**
   - Run `service_floor(t)`:
     1. Alight all `riders` with `p.dest == floor` (`p.arrival_time = t`, `passengers_served += 1`, emit `("alight", p)`).
     2. Find assigned waiters at `floor`, sorted by `(p.request_time, p.id)` (oldest first).
        - Determine departure direction via `_direction_at_floor(here)`:
          - Keep `self.direction` if `direction != IDLE` and `has_targets(direction)`.
          - Else if `riders` non-empty: `UP` if `any(p.dest > floor for p in riders)` else `DOWN`.
          - Else if any waiter in `here` wants `self.direction`: keep `self.direction`.
          - Else (true turnaround or idle): `here[0].direction` (longest-waiting passenger).
        - For each waiter matching `self.direction`:
          - If `load >= capacity`: if `p.id not in _denied_ids`, increment `capacity_denials` and add `p.id` to `_denied_ids`; skip. (Prevents recounting the same denied passenger across multiple dwell ticks.)
          - Else: remove from `assigned`, discard from `_denied_ids`, set `p.board_time = t`, append to `riders`, emit `("board", p)`.
        - Update `max_load = max(max_load, load)`.
   - Stop & dwell accounting: if `events` is non-empty **and** `not self._stopped_here`: increment `stops`, set `_stopped_here = True`, set `dwell_remaining = dwell_time`. (Passengers boarding into already-open doors do not double-count `stops` or reset dwell.)
   - If `mode is CarMode.DRAINING` and `not riders`: transition to `OUT_OF_SERVICE`, reset `direction = IDLE`, `dwell_remaining = 0`, `_stopped_here = False`, `_denied_ids.clear()`, `ticks_stopped += 1`, return `events`.
   - Call `_move()`:
     - If `dwell_remaining > 0`: decrement `dwell_remaining`, `ticks_stopped += 1`, return.
     - `_update_direction()`:
       - If `not has_work`: `direction = IDLE`.
       - Else if `has_targets(direction)`: keep direction.
       - Else if targets exist both above and below (only when idle): head toward nearest target `(abs(f - floor), f)`.
       - Else pick whichever side (`UP` or `DOWN`) has targets.
     - If `direction == IDLE` or `not has_targets(direction)`: clear `_stopped_here` & `_denied_ids`, `ticks_stopped += 1`, return.
     - Move `floor += int(direction)`, clear `_stopped_here` & `_denied_ids`, increment `floors_travelled` and `ticks_moving`.

---

## 5. Simulation Loop (`simulation.py`)

- **`SimConfig`:** `num_elevators=4` (>=1), `num_floors=20` (>=2), `capacity=10` (>=1), `dwell_time=0` (>=0), `start_floor=1` (`1..num_floors`), `max_ticks=1_000_000`.
- **Upfront reachability check:** In `Simulation.__init__`, after validating requests and constructing/accepting `elevators`, raise `InvalidRequestError` immediately if any request has no car serving both `source` and `dest`.
- **Fixed tick order at tick `t`:**
  1. Run `pre_tick_hooks(sim, t)`
  2. Release due requests via `feed.release(t)` → create `Passenger`, append to `unassigned`, log `"request"`
  3. `_assign_pending(t)`: for each passenger in `unassigned`, compute `eligible_cars(p)` (`accepts_assignments and serves(source) and serves(dest)`). If empty, keep in `unassigned` for next tick. Otherwise call `scheduler.assign(p, cars, t)`, verify returned car is in `cars`, append `p` to `car.assigned`, increment `p.reassignments` if `p.car_id is not None`, update `car_id` & `assign_time`, log `"assign"`.
  4. Append `[c.floor for c in elevators]` to `position_log` (**before** cars move).
  5. For each car, record `floor = car.floor`, call `car.step(t, dwell_time)`, log returned `("board" | "alight" | "evacuate", p)` events at `floor`.
  6. Run `post_tick_hooks(sim, t)`, then increment `self.t += 1`.
- **Termination (`done`):** `feed.exhausted and not unassigned and all(p.delivered or p.evacuated for p in passengers.values())`. Raises `SimulationStalled` if `t > max_ticks`.
- **Convenience API:** `simulate(requests, scheduler=None, config=None)` accepts a `Scheduler`, scheduler name `str`, or `None` (defaults to `"marginal_cost"`).

---

## 6. Dispatch Schedulers (`schedulers/`)

All schedulers subclass `Scheduler` (`name: str`, `config: SimConfig | None = None`, `setup(config)`, `assign(passenger, cars, t) -> Elevator`).

1. **`RoundRobinScheduler` (`name = "round_robin"`):**
   - Tracks `_next = 0`; selects the first car in `sorted(cars, key=lambda c: c.id)` with `car.id >= _next` (wrapping to `ordered[0]`), then sets `_next = car.id + 1`.
2. **`NearestCarScheduler` (`name = "nearest"`):**
   - `pickup_eta(car, p)`:
     - Idle / no work → `abs(p.source - car.floor)`.
     - Heading toward `p.source` in `p.direction` (`(p.source - car.floor) * car.direction >= 0 and p.direction == car.direction`) → `abs(p.source - car.floor)`.
     - Otherwise → distance to furthest target ahead (`turn`) + `abs(turn - p.source)`.
   - Minimize `(pickup_eta(c, p), len(c.riders) + len(c.assigned), c.id)`.
3. **`MarginalCostScheduler` (`name = "marginal_cost"`, or `f"marginal_cost_a{alpha:g}"` when `alpha != 1.0`):**
   - Constructor: `__init__(self, alpha: float = 1.0)` (rejects non-positive / NaN / infinite `alpha`).
   - Registry also registers `"fair"` preset → `MarginalCostScheduler(alpha=2.0)`.
   - **`simulate_car(car, t, *, dwell_time=0, extra_passenger=None, max_ticks=None) -> dict[str, int]`:**
     - Pure, side-effect-free rollout: clones `car` via `car.clone()`, optionally assigns `extra_passenger.clone()`, then runs from `t` until `not sim_car.has_work`, returning `{p.id: p.arrival_time}`. While the car is `NORMAL`, doors are closed and no stop is at the current floor, it jumps straight to the next stop (adding the distance to the clock); otherwise it calls `sim_car.step(cur_t, dwell_time)` for one tick. Arrival times must match a tick-by-tick run.
     - Enforces a defensive tick cap (`max(1_000, 4 * (span + dwell_time + 1) * (len(tracked) + 2))` by default) and rejects `OUT_OF_SERVICE` cars.
   - **Cost formula:**
     - Per-passenger cost from the rollout: $w_i^\alpha + r_i$, where $w_i$ = `board_time - request_time` (wait) and $r_i$ = `arrival_time - board_time` (ride). Only waiting is raised to `alpha`, so `alpha > 1` protects long waiters without favoring long trips; with `alpha = 1` the cost is total passenger time.
     - `base_cost` = sum of that cost over $c.\text{riders} \cup c.\text{assigned}$ (0 if idle; cached per tick `t` by car state + passenger IDs).
     - `new_cost` = same sum over $c.\text{riders} \cup c.\text{assigned} \cup \{p\}$ with `extra_passenger=p`.
     - `marginal_cost = new_cost - base_cost`.
   - Short-circuit `if len(cars) == 1: return cars[0]`.
   - Tie-break: `(marginal_cost, len(c.riders) + len(c.assigned), c.id)`.
4. **`ZonedScheduler` (`name = "zoned"`, with optional `_z{num_zones}` / `_a{alpha:g}` suffix):**
   - Constructor: `__init__(self, num_zones: int | None = None, alpha: float = 1.0)`.
   - In `setup(config)`:
     - Partitions non-lobby floors (`f != start_floor`) into `Z` contiguous bands as evenly as possible.
     - Auto `Z`: `min(num_elevators, len(non_lobby))` if `num_elevators <= 3`, else `min(max(2, num_elevators // 2), len(non_lobby))` (ensuring ≥2 cars/zone for ≥4 cars). Explicit `num_zones` clamps to `min(num_zones, num_elevators, len(non_lobby))`.
     - Maps car `id` to zone `(car.id * Z) // num_elevators` (or `car.id % Z` for custom IDs).
   - Passenger target zone: `zone(p.dest)` if `p.source == lobby`, else `zone(p.source)`.
   - Filters `cars` to those in the target zone and delegates to an internal `MarginalCostScheduler(alpha=alpha)`. If no eligible car is in the target zone, falls back to all eligible `cars`.

---

## 7. Express Banks (`express.py`)

- Spec format: `"<cars>:<floors>"`, repeatable via `--express` or `;`-separated (e.g. `"E0:1-30;E1,E2:1,31-60"`).
- Parses car IDs (`E0` or `0`), comma-separated floors and `lo-hi` ranges; requires ≥2 served floors per car, valid bounds, and no duplicate car specs.
- Unspecified cars keep `served_floors = None` (all floors). If an express car does not serve `config.start_floor`, starts at `min(served_floors)`.

---

## 8. Safety Layer (`safety/`)

- **`SafetyMonitor(max_wait=None, strict=True)` (`safety/monitor.py`):**
  - Independent post-tick hook checking every tick `t`:
    1. Every car stays in `1..num_floors`, moves at most 1 floor (`abs(f_after - f_before) <= 1`), stays within `load <= capacity`, and carries only boarded, undelivered, non-evacuated riders.
    2. `OUT_OF_SERVICE` cars do not move (`f_after == f_before`).
    3. Every `board`, `alight`, and `evacuate` event at tick `t` matches `position_log[t]` for that car, matches `p.source` / `p.dest` / `car.recall_floor`, and no `board` occurs during `OUT_OF_SERVICE` or `FIRE_RECALL`.
    4. Starvation guard: if `max_wait is not None`, logs `LogEvent(t, "wait_alarm", ...)` once per unboarded, non-evacuated passenger whose `t - request_time > max_wait`.
  - Records `safety_violation` event on breach; raises `SafetyViolation` if `strict=True`.
- **`ScenarioRunner(events)` (`safety/scenarios.py`):**
  - Loads JSON arrays or `{"events": [...]}` with `ScenarioEvent(type, start, end, car=None, recall_floor=1)`.
  - `breakdown`: at `start`, requeue `car.assigned` to `sim.unassigned`, set `OUT_OF_SERVICE` (riders remain stuck until `end`); restore `NORMAL` at `end`. Active windows are counted per car, so overlapping breakdowns on one car keep it out of service until the last one ends.
  - `inspection`: at `start`, requeue `car.assigned`, set `DRAINING` if riders aboard else `OUT_OF_SERVICE`; restore `NORMAL` at `end` (overlapping inspections are counted per car the same way).
  - `fire`: at `start`, requeue waiting passengers on all non-broken-down cars and set `FIRE_RECALL` with `recall_floor`; track elapsed ticks until all recalled cars reach `recall_floor` with empty cabins and log `fire_recall_complete`; restore `NORMAL` at `end`.
  - Coverage alarm: after any outage starts, if any floor `1..num_floors` has no `NORMAL` car serving it, emit `LogEvent(t, "no_service", ...)`.
  - Bundle three ready-to-use JSON files under `scenarios/`: `one_car_down.json`, `inspection.json`, `fire_drill.json`.

---

## 9. Traffic, Outputs, Benchmarks & SVG Charts

- **`traffic.py`:** `random_requests(n, num_floors, horizon, seed=0)` plus seeded Poisson (`expovariate(rate)`) `generate_requests(pattern, n, num_floors, rate=0.5, seed=0, lobby=1)` for:
  - `up_peak`: 85% `lobby → upper`, 15% random inter-floor
  - `down_peak`: 85% `upper → lobby`, 15% random inter-floor
  - `lunch`: 45% `upper → lobby`, 45% `lobby → upper`, 10% random inter-floor
  - `inter_floor`: 100% uniform distinct pairs
- **`output.py` & `stats.py`:**
  - Writes `positions.csv`, `passengers.csv` (using `{c.id: c.name}` lookup, not list indexing), `events.csv`, `summary.json`, `summary.txt`.
  - `summarize(sim)` computes `min/max/mean/median/p90/p95/p99` for `wait_time`, `travel_time`, `total_time`, and `slowdown` (`total_time / distance`) over delivered passengers (keeping `evacuated` separate), per-car metrics, `safety` counters, and plain-language `observations` (including long-tail detection even when median wait is `0`).
- **`viz.py` (pure stdlib SVG):**
  - `plot_space_time(sim, path, max_tick=None)` — car polylines (with collinear-point compression), board/alight/evacuate markers, shaded fire-recall bands.
  - `plot_wait_cdf(wait_series, path)` — empirical wait-time CDFs with p95 reference line.
  - `plot_fairness_curve(rows, path)` — mean / p95 / max wait vs `alpha`.
  - `plot_pattern_comparison(rows, path)` — grouped bar chart across traffic patterns and schedulers.
- **`experiments.py`:** `run_comparison(out_dir, ...)` runs:
  1. 5 schedulers × 4 traffic patterns × dwell `{0, 1}` × seeds → `comparison.csv`
  2. Standard vs hybrid express bank (`up_peak`, `dwell=1`) → `express_comparison.csv`
  3. Fairness `alpha` sweep `(1.0, 1.25, 1.5, 2.0, 3.0)` (`up_peak`, `dwell=1`) → `fairness_sweep.csv`
  4. Safety scenarios (`normal`, `one_car_down`, `inspection`, `fire_drill`) (`lunch`, `dwell=1`) → `scenarios_comparison.csv`
  5. Writes Markdown report `comparison.md` and SVG charts in `results/figures/`.

---

## 10. CLI Contract (`cli.py`)

- `elevator-sim run REQUESTS [-e 4] [-f AUTO] [-c 10] [-s marginal_cost] [--alpha FLOAT] [--zones INT] [--express SPEC ...] [--dwell 0] [--scenario JSON] [--max-wait INT] [--plot] [-o output] [-q]`
  - Note: check `if args.floors is not None` (never `args.floors or ...`) so `--floors 0` fails validation with exit code `1`.
  - Always attaches `SafetyMonitor(max_wait=args.max_wait, strict=True)`.
- `elevator-sim generate [--pattern up_peak] [-n 500] [-f 60] [--rate 0.5] [--seed 0] -o PATH`
- `elevator-sim compare [-o results] [-n 500] [-e 8] [-f 60] [-c 12] [--rate 0.75] [--seeds 3] [--no-plots] [-q]`

---

## 11. Verification & Acceptance Tests

Regeneration is complete only when all of the following pass under `pytest`:

1. **Golden sample input (`examples/sample_requests.csv`: `0,passenger1,1,51`, `0,passenger2,1,37`, `10,passenger3,20,1`, 60 floors, dwell=0):**
   - 1 car (`nearest`, `marginal_cost`, `fair`): `passenger3` → `wait=71, total=90`.
   - 2 cars (`nearest`, `marginal_cost`, `fair`): `passenger3` → `wait=43, total=62`.
   - 2 cars (`zoned`): `passenger3` → `wait=19, total=38`.
2. **No-peek guarantee:** `SpyScheduler` asserts every visible passenger has `request_time <= t`; `RequestFeed` releases only due requests.
3. **Physical invariants under random load:** Parametrized across all 5 schedulers × `(cars, capacity, dwell)` in `[(1,1,0), (3,4,0), (4,8,1), (10,20,2)]` with strict `SafetyMonitor` attached; every passenger delivered with `board_time >= request_time` and `travel_time >= distance`.
4. **Dwell & capacity-denial regressions:**
   - 1 car, capacity 1, two simultaneous `1→5` requests: `capacity_denials == 1` and `stops == 4` for `dwell` in `{0, 1, 2}`.
   - Late arrival during open doors (`dwell=2`) does not double-count `stops` or reset dwell.
5. **`MarginalCostScheduler` unit tests:**
   - Zero side effects on live `Elevator` and `Passenger` objects.
   - Destination batching preferred over equidistant non-matching car (both `dwell=1` shared stop and `dwell=0` sweep alignment).
   - Fairness knob: `alpha=2.0` avoids delaying an already-waiting passenger where `alpha=1.0` delays them for lower sum total; the cost formula raises wait (not ride time) to `alpha`; and `alpha=2.0` lowers max wait vs `alpha=1.0` in a congested 500-request up-peak.
   - Capacity respect: avoids a closer full car in favor of a farther car with space.
   - `simulate_car` matches full `Simulation` arrival times exactly and enforces `max_ticks`.
6. **`ZonedScheduler` unit tests:** contiguous band coverage, clamping, lobby/upper/inter-floor routing, intra-zone marginal-cost capacity awareness, and fallback when target zone has no eligible cars.
7. **Safety tests:** deliberately broken teleporting/overloading cars caught in strict and lenient modes; `wait_alarm` fires once per starving passenger; `breakdown` sticks riders and reassigns waiting passengers; `inspection` drains riders with `0` stuck ticks; `fire` recall evacuates all riders nonstop within `num_floors` ticks with zero boarding during recall and resumes delivery after `end`; `no_service` alarm emitted on lone-car outage; overlapping breakdown or inspection windows on one car keep it out of service until the last window ends.
8. **Express, traffic, viz & CLI tests:** spec parsing & rejection of invalid/unserviceable specs; seeded directional ratios for all 4 traffic patterns; SVG validity (`<svg` … `</svg>`); CLI end-to-end tests for `run`, `generate`, `compare`, `--floors 0`, `--alpha`, `--zones`, `--express`, `--scenario`, `--plot`.
