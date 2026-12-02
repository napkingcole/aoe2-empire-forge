#!/usr/bin/env python3
"""A charge attack or a dodge on any unit (#137): the unique unit's Charge
Attack (the Comitatenses' charge) and Defensive Charge (the Iron Pagoda's one
melee hit, the Shrivamsha Rider's projectile dodge), now on the tree's unit
panel too — one writer, civ_overrides.write_charge.  DAT-gated past the first
section.

    venv/bin/python tests/test_charge_any_unit.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from civ_schema import FORMAT_KEY, norm_unit_edits, to_draft   # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


print("=== the saved civ ===")
e = norm_unit_edits({"74": {"charge_pool": 15, "charge_rate": 0.5}, "4": {"defense_charge": "ranged",
                                                                          "defense_recharge": 6},
                     "38": {"defense_charge": "melee", "charge_pool": 10}, "7": {"defense_charge": "teleport"}})
check("a charge attack, as typed", e.get("74") == {"charge_pool": 15, "charge_rate": 0.5}, e.get("74"))
check("a dodge, as typed", e.get("4") == {"defense_charge": "ranged", "defense_recharge": 6}, e.get("4"))
check("one charge per unit: a dodge wins over a charge attack", e.get("38") == {"defense_charge": "melee"}, e.get("38"))
check("an unknown dodge is dropped", "7" not in e, e.get("7"))
check("charges stored: a whole number, 1 to 100 (#158)",
      norm_unit_edits({"4": {"defense_charge": "ranged", "defense_stored": 2.6}}).get("4", {}).get("defense_stored") == 3
      and norm_unit_edits({"4": {"defense_charge": "ranged", "defense_stored": 900}}).get("4", {}).get("defense_stored") == 100)

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from retired_cards import TREE_VERSION                        # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

MILITIA, ARCHER, KNIGHT = 74, 4, 38
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = to_draft({
    "format": FORMAT_KEY, "alias": "Chargers", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
    "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
    "tree": {"units": units + [MILITIA, ARCHER, KNIGHT], "buildings": buildings, "techs": techs},
    "unit_edits": {str(MILITIA): {"charge_pool": 15, "charge_rate": 0.5},
                   str(ARCHER): {"defense_charge": "ranged", "defense_recharge": 6},
                   str(KNIGHT): {"defense_charge": "melee", "defense_stored": 3}},
    "added_lines": [{"id": 1, "building": 12, "base": MILITIA, "tiers": [{"age": 2, "edits": {"charge_pool": 8}}]}],
})
dat = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), 1, draft)
U = dat.civs[1].units


def charge(u):
    c = U[u].creatable
    return (c.charge_type, c.charge_event, round(c.max_charge, 3), round(c.recharge_rate, 4))


print("\n=== the build ===")
check("Militia: a charge attack of +15, 0.5 back a second (type 1, spent attacking)",
      charge(MILITIA) == (1, 1, 15.0, 0.5), charge(MILITIA))
check("Archer: dodges 5 projectiles, one back every 6 s (type 4, passive)",
      charge(ARCHER) == (4, 0, 5.0, round(1 / 6, 4)), charge(ARCHER))
check("Knight: ignores melee hits, 3 stored (#158), one back every 40 s",
      charge(KNIGHT) == (5, 0, 3.0, 0.025), charge(KNIGHT))
check("another civ's Militia is untouched", dat.civs[2].units[MILITIA].creatable.charge_type == 0)
line = (r.get("added_lines") or [None])[0]
check("an added tier takes one too", line is not None and charge(line["units"][0])[:3] == (1, 1, 8.0),
      line and charge(line["units"][0]))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
