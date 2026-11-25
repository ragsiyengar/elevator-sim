"""Express elevator floor-service specification parsing and bank construction.

Format for CLI `--express` specs:
    "E2,E3:1,30-60"
Multiple specs can be passed via repeated `--express` flags or separated by `;`:
    "E0,E1:1-30;E2,E3:1,31-60"
Cars not named in any spec serve all floors (`served_floors = None`).
"""

from __future__ import annotations

from typing import Sequence

from .elevator import Elevator
from .simulation import SimConfig


def _parse_car_id(token: str, num_elevators: int) -> int:
    raw = token.strip()
    if raw.upper().startswith("E"):
        raw = raw[1:]
    try:
        cid = int(raw)
    except ValueError:
        raise ValueError(f"invalid car identifier {token!r}; expected e.g. 'E0' or '0'") from None
    if not 0 <= cid < num_elevators:
        raise ValueError(f"car {token!r} out of range 0..{num_elevators - 1}")
    return cid


def _parse_floor_set(spec: str, num_floors: int) -> frozenset[int]:
    floors: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            pieces = part.split("-", 1)
            try:
                lo, hi = int(pieces[0]), int(pieces[1])
            except ValueError:
                raise ValueError(f"invalid floor range {part!r}") from None
            if lo > hi:
                raise ValueError(f"inverted floor range {part!r}")
            if lo < 1 or hi > num_floors:
                raise ValueError(f"floor range {part!r} outside 1..{num_floors}")
            floors.update(range(lo, hi + 1))
        else:
            try:
                f = int(part)
            except ValueError:
                raise ValueError(f"invalid floor {part!r}") from None
            if not 1 <= f <= num_floors:
                raise ValueError(f"floor {f} outside 1..{num_floors}")
            floors.add(f)
    if len(floors) < 2:
        raise ValueError(f"express car must serve at least two floors, got {sorted(floors)}")
    return frozenset(floors)


def parse_express_specs(
    specs: Sequence[str], num_elevators: int, num_floors: int
) -> dict[int, frozenset[int]]:
    """Parse one or more express spec strings into `{car_id: frozenset(served_floors)}`."""
    mapping: dict[int, frozenset[int]] = {}
    for entry in specs:
        for chunk in entry.split(";"):
            chunk = chunk.strip()
            if not chunk:
                continue
            if ":" not in chunk:
                raise ValueError(
                    f"invalid express spec {chunk!r}; expected '<cars>:<floors>', e.g. 'E2,E3:1,30-60'"
                )
            cars_part, floors_part = chunk.split(":", 1)
            car_ids = [_parse_car_id(tok, num_elevators) for tok in cars_part.split(",") if tok.strip()]
            if not car_ids:
                raise ValueError(f"no cars listed in express spec {chunk!r}")
            floors = _parse_floor_set(floors_part, num_floors)
            for cid in car_ids:
                if cid in mapping:
                    raise ValueError(f"duplicate express spec for E{cid}")
                mapping[cid] = floors
    return mapping


def build_elevators(
    config: SimConfig, express_specs: Sequence[str] = ()
) -> list[Elevator]:
    """Construct the elevator bank for `config`, applying any `--express` floor restrictions."""
    express_map = (
        parse_express_specs(express_specs, config.num_elevators, config.num_floors)
        if express_specs
        else {}
    )
    elevators: list[Elevator] = []
    for i in range(config.num_elevators):
        served = express_map.get(i)
        start = config.start_floor
        if served is not None and start not in served:
            start = min(served)
        elevators.append(
            Elevator(id=i, capacity=config.capacity, floor=start, served_floors=served)
        )
    return elevators
