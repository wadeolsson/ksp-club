#!/usr/bin/env python3
"""
Generate merger/data/bodies.json — the stock solar system, as the merger sees it.

KSP does not ship its planets as config files; stock body parameters live in
the game assembly, so they cannot be read off disk the way part stats can.
What this script does instead is keep the *irreducible* numbers in one place
and compute everything derived from them, so the file the merger reads is
never hand-maintained and the relationships between the numbers are checked
rather than assumed.

Primitives per body: gravitational parameter, radius, atmosphere depth, parent,
and its own orbit about that parent. Everything else — sphere of influence
above all — is derived here:

    SOI = a * (mu_body / mu_parent) ** 0.4

That is the check that makes this trustworthy. The published stock SOI radii
are not inputs; they are in VERIFY below, and the generator refuses to write
the file if its own arithmetic disagrees with them. Getting mu or the orbit
wrong by any meaningful amount makes the SOI wrong too, so one assertion
guards the whole table.

Re-run after any change:  python3 tools/gen_bodies.py
"""

from __future__ import annotations

import json
import pathlib
import sys


OUT = pathlib.Path(__file__).resolve().parent.parent / "merger" / "data" / "bodies.json"

# ref: the ORBIT REF index KSP writes in save files, which is how the merger
# identifies a body. mu in m^3/s^2, distances in m, angles in degrees.
BODIES: dict[str, dict] = {
    "Kerbol": dict(ref=0,  mu=1.1723328e18, radius=261_600_000, atmosphere=600_000,
                   parent=None, orbit=None),
    "Kerbin": dict(ref=1,  mu=3.5316000e12, radius=600_000,  atmosphere=70_000,
                   parent="Kerbol",
                   orbit=dict(sma=13_599_840_256.0, ecc=0.0, inc=0.0,
                              lpe=0.0, lan=0.0, mna=3.14, eph=0.0)),
    "Mun": dict(ref=2,     mu=6.5138398e10, radius=200_000,  atmosphere=0,
                parent="Kerbin",
                orbit=dict(sma=12_000_000.0, ecc=0.0, inc=0.0,
                           lpe=0.0, lan=0.0, mna=1.7, eph=0.0)),
    "Minmus": dict(ref=3,  mu=1.7658000e9,  radius=60_000,   atmosphere=0,
                   parent="Kerbin",
                   orbit=dict(sma=47_000_000.0, ecc=0.0, inc=6.0,
                              lpe=38.0, lan=78.0, mna=0.9, eph=0.0)),
    "Moho": dict(ref=4,    mu=1.6860938e11, radius=250_000,  atmosphere=0,
                 parent="Kerbol",
                 orbit=dict(sma=5_263_138_304.0, ecc=0.2, inc=7.0,
                            lpe=15.0, lan=70.0, mna=3.14, eph=0.0)),
    "Eve": dict(ref=5,     mu=8.1717302e12, radius=700_000,  atmosphere=90_000,
                parent="Kerbol",
                orbit=dict(sma=9_832_684_544.0, ecc=0.01, inc=2.1,
                           lpe=0.0, lan=15.0, mna=3.14, eph=0.0)),
    "Duna": dict(ref=6,    mu=3.0136321e11, radius=320_000,  atmosphere=50_000,
                 parent="Kerbol",
                 orbit=dict(sma=20_726_155_264.0, ecc=0.051, inc=0.06,
                            lpe=0.0, lan=135.5, mna=3.14, eph=0.0)),
    "Ike": dict(ref=7,     mu=1.8568369e10, radius=130_000,  atmosphere=0,
                parent="Duna",
                orbit=dict(sma=3_200_000.0, ecc=0.03, inc=0.2,
                           lpe=0.0, lan=0.0, mna=1.7, eph=0.0)),
    "Jool": dict(ref=8,    mu=2.8252800e14, radius=6_000_000, atmosphere=200_000,
                 parent="Kerbol",
                 orbit=dict(sma=68_773_560_320.0, ecc=0.05, inc=1.304,
                            lpe=0.0, lan=52.0, mna=0.1, eph=0.0)),
    "Laythe": dict(ref=9,  mu=1.9620000e12, radius=500_000,  atmosphere=50_000,
                   parent="Jool",
                   orbit=dict(sma=27_184_000.0, ecc=0.0, inc=0.0,
                              lpe=0.0, lan=0.0, mna=3.14, eph=0.0)),
    "Vall": dict(ref=10,   mu=2.0748150e11, radius=300_000,  atmosphere=0,
                 parent="Jool",
                 orbit=dict(sma=43_152_000.0, ecc=0.0, inc=0.0,
                            lpe=0.0, lan=0.0, mna=0.9, eph=0.0)),
    "Bop": dict(ref=11,    mu=2.4868349e9,  radius=65_000,   atmosphere=0,
                parent="Jool",
                orbit=dict(sma=128_500_000.0, ecc=0.235, inc=15.0,
                           lpe=25.0, lan=10.0, mna=0.9, eph=0.0)),
    "Tylo": dict(ref=12,   mu=2.8252800e12, radius=600_000,  atmosphere=0,
                 parent="Jool",
                 orbit=dict(sma=68_500_000.0, ecc=0.0, inc=0.025,
                            lpe=0.0, lan=0.0, mna=3.14, eph=0.0)),
    "Gilly": dict(ref=13,  mu=8.2894498e6,  radius=13_000,   atmosphere=0,
                  parent="Eve",
                  orbit=dict(sma=31_500_000.0, ecc=0.55, inc=12.0,
                             lpe=10.0, lan=80.0, mna=0.9, eph=0.0)),
    "Pol": dict(ref=14,    mu=7.2170208e8,  radius=44_000,   atmosphere=0,
                parent="Jool",
                orbit=dict(sma=179_890_000.0, ecc=0.17, inc=4.25,
                           lpe=15.0, lan=2.0, mna=0.9, eph=0.0)),
    "Dres": dict(ref=15,   mu=2.1484489e10, radius=138_000,  atmosphere=0,
                 parent="Kerbol",
                 orbit=dict(sma=40_839_348_203.0, ecc=0.145, inc=5.0,
                            lpe=90.0, lan=280.0, mna=3.14, eph=0.0)),
    "Eeloo": dict(ref=16,  mu=7.4410815e10, radius=210_000,  atmosphere=0,
                  parent="Kerbol",
                  orbit=dict(sma=90_118_820_000.0, ecc=0.26, inc=6.15,
                             lpe=260.0, lan=50.0, mna=3.14, eph=0.0)),
}

# Published stock SOI radii, in metres. NOT inputs — the generator computes
# its own and refuses to write if the two disagree by more than 0.1%.
VERIFY: dict[str, float] = {
    "Kerbin": 84_159_286.0,
    "Mun":     2_429_559.1,
    "Minmus":  2_247_428.4,
    "Moho":    9_646_663.0,
    "Eve":    85_109_365.0,
    "Duna":   47_921_949.0,
    "Ike":     1_049_598.9,
    "Jool":  2_455_985_200.0,
    "Laythe":  3_723_645.8,
    "Vall":    2_406_401.4,
    "Tylo":   10_856_518.0,
    "Bop":     1_221_060.9,
    "Gilly":     126_123.27,
    "Pol":     1_042_138.9,
    "Dres":   32_832_840.0,
    "Eeloo":  119_082_940.0,
}

TOLERANCE = 1e-3   # 0.1%


def soi_of(name: str) -> float:
    """a * (m/M)^(2/5) — the standard patched-conic sphere of influence."""
    body = BODIES[name]
    if body["parent"] is None:
        return float("inf")
    parent = BODIES[body["parent"]]
    return body["orbit"]["sma"] * (body["mu"] / parent["mu"]) ** 0.4


def build() -> dict:
    out: dict = {"_generated_by": "tools/gen_bodies.py", "bodies": {}}
    problems: list[str] = []

    for name in BODIES:
        soi = soi_of(name)
        expected = VERIFY.get(name)
        if expected is not None:
            error = abs(soi - expected) / expected
            if error > TOLERANCE:
                problems.append(
                    f"{name}: derived SOI {soi:,.1f} m disagrees with the "
                    f"published {expected:,.1f} m by {error:.2%} — a primitive "
                    f"(mu, parent mu, or orbit sma) is wrong"
                )
        body = BODIES[name]
        out["bodies"][name] = {
            "ref":        body["ref"],
            "mu":         body["mu"],
            "radius":     body["radius"],
            "atmosphere": body["atmosphere"],
            "parent":     body["parent"],
            "soi":        soi,
            "orbit":      body["orbit"],
        }

    if problems:
        for line in problems:
            print("FAIL:", line, file=sys.stderr)
        raise SystemExit(1)
    return out


if __name__ == "__main__":
    data = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    print(f"wrote {OUT} — {len(data['bodies'])} bodies, "
          f"{len(VERIFY)} sphere-of-influence checks passed")
