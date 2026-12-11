#!/usr/bin/env python3
"""A look of the other ranged kind can keep the unit's own projectile (#200).

Across bow and gun the missile goes with the look (#159): a bow-looking unit
shouldn't fire bullets.  The Gastraphetoros is the exception that asked for a
choice — a crossbowman on the Hand Cannoneer's gunpowder slot — so an archer
line dressed as it fired its gunpowder-slot bolt.  `keep_projectile` keeps the
unit's own.  DAT-gated.

    venv/bin/python tests/test_keep_projectile.py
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


from civ_schema import norm_added_lines, norm_unit_edits      # noqa: E402

print("=== the draft ===")
line = {"id": 1, "building": 87, "base": 4, "appearance": 5, "appearance_civ": "Athenians",
        "keep_projectile": True, "tiers": [{"age": 3}]}
check("an added line keeps it", norm_added_lines([line])[0].get("keep_projectile") is True)
check("...and drops it when off", "keep_projectile" not in norm_added_lines([{**line, "keep_projectile": False}])[0])
check("a tree unit's edit keeps it with its look",
      norm_unit_edits({"4": {"appearance": 5, "keep_projectile": True}})["4"].get("keep_projectile") is True)

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)

from civ_appender import skin_source_civ                     # noqa: E402
from civ_overrides import apply_civ_with_overrides           # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
ARCHER, HC = 4, 5


def build(keep):
    draft = {"alias": "Bolts", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
             "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
             "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
             "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
             "tree": {"units": units, "buildings": buildings, "techs": techs},
             "unit_edits": {str(ARCHER): {"appearance": HC, "appearance_civ": "Athenians",
                                          **({"keep_projectile": True} if keep else {})}},
             "added_lines": [{**line, "keep_projectile": keep}]}
    dat = load_dat(str(dat_path))
    with contextlib.redirect_stdout(io.StringIO()):
        r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), 1, draft)
    return dat, r


dat, r = build(False)
gastra = skin_source_civ(dat, "Athenians").units[HC].type_50.projectile_unit_id
own = load_dat(str(dat_path)).civs[1].units[ARCHER].type_50.projectile_unit_id
U = dat.civs[1].units
tier = r["added_lines"][0]["units"][0]
check("by default the look's shot: the Gastraphetoros bolt (#159)",
      U[ARCHER].type_50.projectile_unit_id == gastra and U[tier].type_50.projectile_unit_id == gastra,
      (U[ARCHER].type_50.projectile_unit_id, U[tier].type_50.projectile_unit_id, gastra))

print("\n=== kept ===")
dat, r = build(True)
U = dat.civs[1].units
tier = r["added_lines"][0]["units"][0]
check("the Archer keeps its arrow under the look", U[ARCHER].type_50.projectile_unit_id == own,
      (U[ARCHER].type_50.projectile_unit_id, own))
check("...the line's tier too", U[tier].type_50.projectile_unit_id == own, U[tier].type_50.projectile_unit_id)
check("...still dressed as the Gastraphetoros",
      U[ARCHER].standing_graphic == skin_source_civ(dat, "Athenians").units[HC].standing_graphic)

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
