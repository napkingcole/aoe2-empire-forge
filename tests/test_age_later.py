#!/usr/bin/env python3
"""A unit or building available LATER than the game has it (Mahazona,
2026-12-08: "you can only change a unit's age to an earlier one").

"Available from" a later age is "Also needs" (#144) with the age's own tech:
a private copy of a shared make-available tech needing it too, the original
switched off for this civ; a unit there from the start gets its own enable
tech on the age.  A researched upgrade can't (the computer player researches
the game's ids).  DAT-gated.

    venv/bin/python tests/test_age_later.py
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


from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(0)

import civ_overrides as co                                   # noqa: E402
from civ_overrides import apply_civ_with_overrides           # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

SLOT = 1
ELEPHANT_ARCHER, MILITIA, CROSSBOW = 873, 74, 24
FEUDAL, IMPERIAL = 101, 103
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
dat0 = load_dat(str(dat_path))
ea_tech = co.enabling_tech(dat0, SLOT, ELEPHANT_ARCHER)
check("the Elephant Archer comes in the Castle Age as the game has it", co.unit_age(dat0, SLOT, ELEPHANT_ARCHER) == 3)

draft = {"alias": "Late", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
         "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
         "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
         "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
         "tree": {"units": sorted(set(units) | {ELEPHANT_ARCHER}), "buildings": buildings, "techs": techs},
         "unit_edits": {str(ELEPHANT_ARCHER): {"age": 4}, str(MILITIA): {"age": 2}, str(CROSSBOW): {"age": 4}}}
dat = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
tt = dat.effects[dat.civs[SLOT].tech_tree_id].effect_commands
off = {int(c.d) for c in tt if c.type == 102}
on = {int(c.a) for c in tt if c.type == 8}


def enables(tid, uid):
    t = dat.techs[tid]
    return 0 <= t.effect_id < len(dat.effects) and any(
        c.type == 2 and int(c.a) == uid and int(c.b) == 1 for c in dat.effects[t.effect_id].effect_commands)


mine = [i for i, t in enumerate(dat.techs) if t.civ == SLOT and enables(i, ELEPHANT_ARCHER)]
check("Elephant Archer: the game's tech is off for this civ (and not unlocked)", ea_tech in off and ea_tech not in on)
check("...its own copy needs the Imperial Age",
      len(mine) == 1 and IMPERIAL in dat.techs[mine[0]].required_techs, [(i, list(dat.techs[i].required_techs)) for i in mine])
mil = [i for i, t in enumerate(dat.techs) if t.civ == SLOT and enables(i, MILITIA)]
check("Militia (there from the start): off, then switched on by a tech on the Feudal Age",
      dat.civs[SLOT].units[MILITIA].enabled == 0 and mil and FEUDAL in dat.techs[mil[0]].required_techs, mil)
check("the F2 tree hears of both", r.get("age_moves", {}).get(f"Unit:{ELEPHANT_ARCHER}") == 4
      and r.get("age_moves", {}).get(f"Unit:{MILITIA}") == 2, r.get("age_moves"))
check("a researched upgrade can't come later: the Crossbowman is warned about, left alone",
      any("Crossbowman" in w and "later" in w for w in r.get("warnings", [])), r.get("warnings"))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
