#!/usr/bin/env python3
"""A civ in a vanilla civ's own slot can research that civ's regional upgrades (#180).

Taking a slot sends the old civ's own techs to civ 99 and takes them off their
buildings.  The tree's regional units then copy those techs for the new civ —
and a plain copy kept "researchable nowhere": the Romans' Legionary for a civ
in the Romans' slot, the Savar in the Persians', the Elite Bolas Rider in the
Mapuche's (14 upgrades in all).  civ_appender.shipped_tech_copy restores the
building.  DAT-gated.

    venv/bin/python tests/test_own_slot_copies.py
"""
import contextlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from civ_fixtures import base_tree  # noqa: E402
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

from civ_overrides import apply_civ_with_overrides           # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

units, buildings, techs = base_tree()
# Without the Cavalry Archer: it shares the Bolas Rider's button, which would
# (rightly) send the Rider and its upgrade to page 2.
units = [u for u in units if u not in (39, 474)]

# (what, the unit in the tree, the tech it researches, the slot that owns it)
CASES = [
    ("Legionary in the Romans' slot", 1793, 885, 43),
    ("Savar in the Persians' slot", 1813, 526, 8),
    ("Elite Bolas Rider in the Mapuche's slot", 2569, 1378, 58),
]

for what, unit, tech, slot in CASES:
    dat = load_dat(str(dat_path))
    shipped = [(r.location_id, r.button_id) for r in dat.techs[tech].research_locations]
    draft = {"alias": "Own Slot", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
             "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
             "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
             "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
             "tree": {"units": sorted(set(units) | {unit}), "buildings": buildings, "techs": techs},
             "added_lines": []}
    with contextlib.redirect_stdout(io.StringIO()):
        apply_civ_with_overrides(dat, _draft_to_civ_def(draft), slot, draft)
    name = dat.techs[tech].name
    mine = [(i, [(r.location_id, r.button_id) for r in t.research_locations])
            for i, t in enumerate(dat.techs) if t.civ == slot and t.name == name]
    check(f"{what}: the civ's own copy of {name} is on its building, as shipped {shipped}",
          mine and all(locs == shipped for _, locs in mine), mine)

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
