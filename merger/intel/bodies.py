"""
The solar system, loaded from the generated table.

`merger/data/bodies.json` is written by `tools/gen_bodies.py`, which derives
each sphere of influence from the body's mass and orbit and refuses to write
the file if its arithmetic disagrees with the published stock radii. Nothing
here hardcodes a number.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "bodies.json"


@dataclass(frozen=True)
class Body:
    name:       str
    ref:        int      # the index KSP writes as ORBIT { REF = n }
    mu:         float    # m^3/s^2
    radius:     float    # m
    atmosphere: float    # m above the surface; 0 for an airless body
    soi:        float    # m; inf for the sun
    parent:     str | None
    orbit:      dict | None   # the body's own orbit about its parent

    @property
    def atmosphere_top(self) -> float:
        """Orbital radius below which drag decays an orbit without a burn."""
        return self.radius + self.atmosphere

    @property
    def has_atmosphere(self) -> bool:
        return self.atmosphere > 0


class System:
    """Every body, indexed by name and by save-file REF."""

    def __init__(self, data: dict):
        self.by_name: dict[str, Body] = {}
        for name, entry in data["bodies"].items():
            self.by_name[name] = Body(
                name=name, ref=int(entry["ref"]), mu=float(entry["mu"]),
                radius=float(entry["radius"]), atmosphere=float(entry["atmosphere"]),
                soi=float(entry["soi"]), parent=entry["parent"],
                orbit=entry["orbit"],
            )
        self.by_ref: dict[int, Body] = {b.ref: b for b in self.by_name.values()}
        self._children: dict[str, list[Body]] = {}
        for body in self.by_name.values():
            if body.parent:
                self._children.setdefault(body.parent, []).append(body)

    def get(self, key: str | int) -> Body:
        if isinstance(key, Body):                      # pragma: no cover
            return key
        if isinstance(key, int):
            return self.by_ref[key]
        text = str(key).strip()
        if text in self.by_name:
            return self.by_name[text]
        return self.by_ref[int(float(text))]

    def find(self, key) -> Body | None:
        try:
            return self.get(key)
        except (KeyError, ValueError):
            return None

    def children(self, body: Body | str) -> list[Body]:
        name = body if isinstance(body, str) else body.name
        return list(self._children.get(name, []))

    def parent_of(self, body: Body) -> Body | None:
        return self.by_name[body.parent] if body.parent else None


@lru_cache(maxsize=1)
def system() -> System:
    with open(DATA_FILE, encoding="utf-8") as f:
        return System(json.load(f))
