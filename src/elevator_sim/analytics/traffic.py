"""Request generators for testing and realistic building traffic experiments.

All generators are deterministic given `seed`. Realistic traffic patterns use
Poisson arrivals (exponential inter-arrival times at `rate` requests per tick):
  - up_peak:     85% lobby -> upper floor, 15% inter-floor (morning arrival)
  - down_peak:   85% upper floor -> lobby, 15% inter-floor (evening departure)
  - lunch:       45% upper -> lobby, 45% lobby -> upper, 10% inter-floor
  - inter_floor: 100% uniform random distinct pairs across the building
"""

from __future__ import annotations

import random

from ..core.models import Request

TRAFFIC_PATTERNS = ("up_peak", "down_peak", "lunch", "inter_floor")


def random_requests(n: int, num_floors: int, horizon: int, seed: int = 0) -> list[Request]:
    """n requests at uniformly random times in [0, horizon) between random distinct floors."""
    if n < 0:
        raise ValueError("n cannot be negative")
    if num_floors < 2:
        raise ValueError("need at least two floors")
    if horizon < 1:
        raise ValueError("horizon must be at least 1")
    rng = random.Random(seed)
    out = []
    for i in range(n):
        src = rng.randint(1, num_floors)
        dst = rng.randint(1, num_floors - 1)
        if dst >= src:
            dst += 1
        out.append(Request(rng.randrange(horizon), f"p{i}", src, dst))
    return sorted(out, key=lambda r: r.time)


def _poisson_times(n: int, rate: float, rng: random.Random) -> list[int]:
    """Generate `n` non-decreasing integer arrival ticks from a Poisson process."""
    if rate <= 0:
        raise ValueError(f"rate must be positive, got {rate!r}")
    t = 0.0
    times: list[int] = []
    for i in range(n):
        if i > 0:
            t += rng.expovariate(rate)
        times.append(int(t))
    return times


def _random_pair(rng: random.Random, num_floors: int) -> tuple[int, int]:
    src = rng.randint(1, num_floors)
    dst = rng.randint(1, num_floors - 1)
    if dst >= src:
        dst += 1
    return src, dst


def _random_non_lobby(rng: random.Random, num_floors: int, lobby: int) -> int:
    f = rng.randint(1, num_floors - 1)
    return f + 1 if f >= lobby else f


def generate_requests(
    pattern: str,
    n: int,
    num_floors: int,
    *,
    rate: float = 0.5,
    seed: int = 0,
    lobby: int = 1,
) -> list[Request]:
    """Generate `n` seeded requests following a realistic building traffic pattern."""
    if pattern not in TRAFFIC_PATTERNS:
        raise ValueError(f"unknown pattern {pattern!r}; choose from {TRAFFIC_PATTERNS}")
    if n < 0:
        raise ValueError("n cannot be negative")
    if num_floors < 2:
        raise ValueError("need at least two floors")
    if not 1 <= lobby <= num_floors:
        raise ValueError("lobby floor outside the building")

    rng = random.Random(seed)
    times = _poisson_times(n, rate, rng)
    out: list[Request] = []
    for i, t in enumerate(times):
        u = rng.random()
        if pattern == "up_peak":
            if u < 0.85:
                src, dst = lobby, _random_non_lobby(rng, num_floors, lobby)
            else:
                src, dst = _random_pair(rng, num_floors)
        elif pattern == "down_peak":
            if u < 0.85:
                src, dst = _random_non_lobby(rng, num_floors, lobby), lobby
            else:
                src, dst = _random_pair(rng, num_floors)
        elif pattern == "lunch":
            if u < 0.45:
                src, dst = _random_non_lobby(rng, num_floors, lobby), lobby
            elif u < 0.90:
                src, dst = lobby, _random_non_lobby(rng, num_floors, lobby)
            else:
                src, dst = _random_pair(rng, num_floors)
        else:  # inter_floor
            src, dst = _random_pair(rng, num_floors)
        out.append(Request(t, f"p{i}", src, dst))
    return out


def up_peak_requests(
    n: int, num_floors: int, *, rate: float = 0.5, seed: int = 0, lobby: int = 1
) -> list[Request]:
    return generate_requests("up_peak", n, num_floors, rate=rate, seed=seed, lobby=lobby)


def down_peak_requests(
    n: int, num_floors: int, *, rate: float = 0.5, seed: int = 0, lobby: int = 1
) -> list[Request]:
    return generate_requests("down_peak", n, num_floors, rate=rate, seed=seed, lobby=lobby)


def lunch_requests(
    n: int, num_floors: int, *, rate: float = 0.5, seed: int = 0, lobby: int = 1
) -> list[Request]:
    return generate_requests("lunch", n, num_floors, rate=rate, seed=seed, lobby=lobby)


def inter_floor_requests(
    n: int, num_floors: int, *, rate: float = 0.5, seed: int = 0, lobby: int = 1
) -> list[Request]:
    return generate_requests("inter_floor", n, num_floors, rate=rate, seed=seed, lobby=lobby)
