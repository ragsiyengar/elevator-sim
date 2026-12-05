# `elevator-sim` Design Diagrams

Four focused Mermaid views of the architecture, entities, execution loop, and state lifecycles across `core`, `schedulers`, `safety`, `realtime`, and `analytics`.

---

## 1. System & Package Architecture

```mermaid
flowchart LR
    CLI["cli.py (run, generate, compare)"]

    subgraph realtime["realtime/"]
        LIH["LiveInputHandler (MPSC queue + validation)"]
        LR["LiveRunner (single writer)"]
    end

    subgraph core["core/"]
        FEED["RequestFeed (no-peek)"]
        SIM["Simulation (tick clock)"]
        CAR["Elevator (floor buckets + LOOK)"]
        SCHED_DS["StopSchedule (dual-heap cursor)"]
    end

    subgraph schedulers["schedulers/"]
        POL["Scheduler ABC (RoundRobin, Nearest, MarginalCost, Zoned)"]
    end

    subgraph safety["safety/"]
        SCEN["ScenarioRunner (pre-tick faults)"]
        MON["SafetyMonitor (post-tick invariants)"]
    end

    subgraph analytics["analytics/"]
        GEN["traffic.py"]
        OUT["stats.py + output.py + viz.py"]
        EXP["experiments.py"]
    end

    CLI --> GEN
    CLI --> SIM
    CLI --> OUT
    CLI --> EXP

    LIH -->|"release(t)"| SIM
    LR -->|"drives tick()"| SIM
    FEED -->|"release(t)"| SIM

    SIM -->|"pre-tick"| SCEN
    SIM -->|"assign(p, cars, t)"| POL
    SIM -->|"step(t)"| CAR
    CAR --> SCHED_DS
    SIM -->|"post-tick"| MON

    SIM -->|"positions, events, passengers"| OUT
    EXP --> GEN
    EXP --> SIM
    EXP --> OUT
```

---

## 2. Core Entities & Relationships

```mermaid
classDiagram
    class Simulation {
        +SimConfig config
        +list~Elevator~ elevators
        +Scheduler scheduler
        +tick()
        +run()
    }

    class Elevator {
        +int floor
        +Direction direction
        +CarMode mode
        +DoorState door_state
        +assign(passenger)
        +step(t, dwell_time)
        +clone()
        +set_mode(mode)
    }

    class StopSchedule {
        +int cursor
        +add(floor)
        +remove(floor)
        +move_to(new_floor)
        +next_up()
        +next_down()
    }

    class Passenger {
        +int source
        +int dest
        +PassengerState state
        +int wait_time
        +int travel_time
    }

    class Scheduler {
        <<interface>>
        +assign(passenger, cars, t)
    }

    class RoundRobinScheduler
    class NearestCarScheduler
    class MarginalCostScheduler
    class ZonedScheduler

    class ScenarioRunner {
        +__call__(sim, t)
    }

    class SafetyMonitor {
        +__call__(sim, t)
    }

    Simulation "1" *-- "1..*" Elevator
    Simulation "1" o-- "1" Scheduler
    Simulation "1" o-- "0..*" Passenger
    Simulation ..> ScenarioRunner : pre-tick hook
    Simulation ..> SafetyMonitor : post-tick hook
    Elevator "1" *-- "1" StopSchedule
    Elevator "1" o-- "0..*" Passenger : assigned / riders
    Scheduler <|.. RoundRobinScheduler
    Scheduler <|.. NearestCarScheduler
    Scheduler <|.. MarginalCostScheduler
    Scheduler <|.. ZonedScheduler
```

---

## 3. Tick Loop & Real-Time MPSC Boundary

```mermaid
sequenceDiagram
    participant P as Producers
    participant LIH as LiveInputHandler
    participant Sim as Simulation
    participant Scen as ScenarioRunner
    participant Sched as Scheduler
    participant Car as Elevator
    participant Mon as SafetyMonitor

    Note over P,LIH: Concurrent producer threads never touch Simulation
    P->>LIH: submit(source, dest, idempotency_key)
    LIH-->>P: SubmissionResult(Future)

    rect rgb(245, 248, 252)
        Note over Sim,Mon: Single deterministic tick t
        Sim->>Scen: pre_tick(sim, t)
        Sim->>LIH: release(t)
        LIH-->>Sim: due Requests

        loop each unassigned passenger
            Sim->>Sched: assign(p, eligible_cars, t)
            Note right of Sched: MarginalCost clones cars for event-jumping rollouts
            Sched-->>Sim: chosen car
            Sim->>Car: assign(p)
        end

        Sim->>Car: step(t, dwell_time)
        Note right of Car: alight -> board (floor buckets) -> LOOK move / dwell
        Car-->>Sim: board / alight / evacuate events

        Sim->>Mon: post_tick(sim, t)
        Note right of Mon: verify bounds, step <= 1, capacity, wait_alarm
    end

    Sim-->>LIH: resolve assignment Futures / TickSnapshot
```

---

## 4. State Lifecycles

### `CarMode`

```mermaid
stateDiagram-v2
    [*] --> NORMAL
    NORMAL --> DRAINING : inspection (riders aboard)
    NORMAL --> OUT_OF_SERVICE : breakdown / inspection (empty)
    DRAINING --> OUT_OF_SERVICE : last rider alights
    OUT_OF_SERVICE --> NORMAL : outage window ends
    NORMAL --> FIRE_RECALL : fire alarm
    DRAINING --> FIRE_RECALL : fire alarm
    FIRE_RECALL --> NORMAL : fire all-clear
```

### `PassengerState`

```mermaid
stateDiagram-v2
    [*] --> WAITING : request released
    WAITING --> ASSIGNED : scheduler assigns car
    ASSIGNED --> WAITING : car outage requeues waiters
    ASSIGNED --> RIDING : boards car
    RIDING --> DELIVERED : alights at dest
    RIDING --> EVACUATED : fire recall evacuates at recall_floor
    DELIVERED --> [*]
    EVACUATED --> [*]
```
