#!/usr/bin/env python3
"""A builder unit's building (#194: "replace the Donjon the Serjeant makes").

The Serjeant's Build (101) and Repair (106) tasks name the Donjon (1665); the
Donjon lists only the Villager as its builder.  A "builds" edit retargets
both, down the line (the Elite Serjeant too), and the trait piece
(unit.nothing) with them: that is the build button (qa_36 probe, in game:
tasks moved, piece left = the old building's button or none).  DAT-gated.

    venv/bin/python tests/test_builder_unit.py
"""
import contextlib
import io
import json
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


from civ_schema import norm_unit_edits                       # noqa: E402

check("the draft keeps it", norm_unit_edits({"1658": {"builds": 79}})["1658"] == {"builds": 79})

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)

import civ_overrides as co                                   # noqa: E402
from civ_overrides import apply_civ_with_overrides           # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

SLOT, SERJEANT, ELITE_SERJEANT, DONJON, WATCH_TOWER, VILLAGER = 1, 1658, 1659, 1665, 79, 83
SERJEANT_KM, CHAMPI_WARRIOR, OUTPOST = 36, 2552, 598
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
dat = load_dat(str(dat_path))
U0 = dat.civs[SLOT].units
check("the game's: the Serjeant builds the Donjon; a Villager builds by class",
      co.own_building(U0[SERJEANT]) == DONJON and co.own_building(U0[VILLAGER]) is None)

draft = {"alias": "Builders", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
         "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
         "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
         "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
         # The Serjeant reaches a civ as a unique unit (the "+" doesn't offer it):
         # its panel's "Builds"; the Champi Warrior is a tree unit, its node's.
         "second_uu": {"km_idx": SERJEANT_KM, "builds": WATCH_TOWER},
         "tree": {"units": sorted(set(units) | {CHAMPI_WARRIOR}), "buildings": buildings, "techs": techs},
         "unit_edits": {str(CHAMPI_WARRIOR): {"builds": WATCH_TOWER}}}
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
U = dat.civs[SLOT].units
second = r.get("second_uu") or {}
check("the Serjeant is the second unique unit", second.get("unit_id") == SERJEANT, second)
for uid, name in ((SERJEANT, "Serjeant"), (ELITE_SERJEANT, "Elite Serjeant")):
    tasks = [(t.action_type, t.unit_id) for t in U[uid].bird.tasks if t.action_type in (101, 106)]
    check(f"{name}: builds and repairs Watch Towers, not the Donjon",
          tasks and all(u == WATCH_TOWER for _, u in tasks), tasks)
    check(f"{name}: its build button (trait 4, piece) is the Watch Tower",
          U[uid].trait & 4 and U[uid].nothing == WATCH_TOWER, (U[uid].trait, U[uid].nothing))
check("another civ's Serjeant still builds the Donjon", co.own_building(dat.civs[2].units[SERJEANT]) == DONJON)
champi = [t.unit_id for t in U[CHAMPI_WARRIOR].bird.tasks if t.action_type in (101, 106)]
check("a tree unit's node (the Champi Warrior's Outposts) to Watch Towers",
      champi and all(u == WATCH_TOWER for u in champi) and co.own_building(U0[CHAMPI_WARRIOR]) == OUTPOST, champi)
check("the Champi Warrior's button too (trait 20 kept, piece the Watch Tower)",
      U[CHAMPI_WARRIOR].trait == 20 and U[CHAMPI_WARRIOR].nothing == WATCH_TOWER,
      (U[CHAMPI_WARRIOR].trait, U[CHAMPI_WARRIOR].nothing))
check("another civ's Serjeant keeps the Donjon's button", dat.civs[2].units[SERJEANT].nothing == DONJON)

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
