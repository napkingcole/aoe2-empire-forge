#!/usr/bin/env python3
"""City Walls (bonus 400), issue #152: walls could only be built facing one way.

The upgrade puts City Wall (370), a scenario-only unit, on Fortified Wall's
build button.  A wall picks its piece for each direction from the angles of its
graphics, and 370 was placed on the palisade foundation (graphic 214), which has
ONE angle — Fortified Wall's own construction graphic has five, as its standing
graphic does.  The City Gates are fine: each already matches its Fortified Gate
in shape.  DAT-gated.

    venv/bin/python tests/test_city_walls.py
"""
import contextlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
if dat_path is None:
    print("  skip  no game DAT found")
    sys.exit(0)
import civ_appender as ca                                    # noqa: E402

CITY_WALL, FORT_WALL = 370, 155
GATES = ((63, 1579), (67, 1580), (80, 1581), (488, 1582), (85, 1583), (90, 1584), (92, 1585), (491, 1586),
         (660, 1587), (662, 1588), (664, 1589), (666, 1590), (668, 1591), (670, 1592), (672, 1593), (674, 1594))
dat = load_dat(str(dat_path))
G = dat.graphics


def angles(gid):
    return G[gid].angle_count if 0 <= gid < len(G) and G[gid] is not None else None


SLOT = 5
civ = {"alias": "Walls", "tagline": "", "architecture": 1, "language": 0, "wonder": -1, "castle": -1,
       "bonuses": [[[400, 1]], [], [], [], []], "tree": [[], [], []]}
with contextlib.redirect_stdout(io.StringIO()):
    ca.apply_civ(dat, civ, target_slot=SLOT)
U = dat.civs[SLOT].units
cw, fw = U[CITY_WALL], U[FORT_WALL]

print("=== the wall ===")
check("City Wall takes Fortified Wall's build button",
      [(t.unit_id, t.button_id) for t in cw.creatable.train_locations][:1]
      == [(t.unit_id, t.button_id) for t in fw.creatable.train_locations][:1])
check("its standing graphic has a piece for every direction (5 angles)", angles(cw.standing_graphic[0]) == 5)
check("...and so does the graphic it is placed and built as (was the palisade foundation, 1 angle)",
      angles(cw.building.construction_graphic_id) == angles(fw.building.construction_graphic_id) == 5,
      (cw.building.construction_graphic_id, angles(cw.building.construction_graphic_id)))

print("\n=== the gates ===")
bad = [(f, c) for f, c in GATES
       if (angles(U[c].standing_graphic[0]), angles(U[c].building.construction_graphic_id))
       != (angles(U[f].standing_graphic[0]), angles(U[f].building.construction_graphic_id))]
check("every City Gate's graphics match its Fortified Gate's in angles", not bad, bad)
check("no damage stages on the City Wall: the game's are one-angle (TWAL0D1-3)", not cw.damage_graphics,
      [d.graphic_id for d in cw.damage_graphics])
check("...the City Gates keep theirs", all(U[c].damage_graphics for _, c in GATES), [c for _, c in GATES if not U[c].damage_graphics])

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
