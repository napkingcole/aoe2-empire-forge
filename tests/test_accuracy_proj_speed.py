#!/usr/bin/env python3
"""Accuracy and projectile speed as tree unit values (#189, #181).

Accuracy is the unit's own field.  Projectile speed is the projectile's, and a
projectile is shared (the Crossbowman's flies for 16 units), so an edited unit
fires its own copy: a new unit in every civ, the speed on this civ's alone.
DAT-gated.

    venv/bin/python tests/test_accuracy_proj_speed.py
"""
import contextlib
import io
import json
import sys
import tempfile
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

print("=== the draft ===")
e = norm_unit_edits({"4": {"accuracy": 95, "proj_speed": 10}, "24": {"accuracy": 140, "proj_speed": 0}})
check("kept as typed", e.get("4") == {"accuracy": 95, "proj_speed": 10.0}, e)
check("clamped to what the game holds (accuracy at most 100, speed at least 0.5)",
      e.get("24") == {"accuracy": 100, "proj_speed": 0.5}, e.get("24"))

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)

from civ_overrides import apply_civ_with_overrides, read_unit_stats   # noqa: E402
from dat_lazy import save_bytes                               # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

SLOT, OTHER = 1, 2
ARCHER, XBOW, CHU_KO_NU, KNIGHT, RANGE = 4, 24, 73, 38, 87
WAR_DOG, KONA = 2612, 2566
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = {"alias": "Sharpshooters", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
         "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
         "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
         "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
         "tree": {"units": sorted(set(units) | {CHU_KO_NU}), "buildings": buildings, "techs": techs},
         "unit_edits": {str(ARCHER): {"accuracy": 95, "proj_speed": 10},
                        str(CHU_KO_NU): {"proj_speed": 12},
                        str(KNIGHT): {"accuracy": 50, "proj_speed": 10, "injured_bonus": 50},
                        str(WAR_DOG): {"injured_bonus": 0}, str(KONA): {"injured_bonus": 150}},
         "added_lines": [{"id": 1, "building": RANGE, "base": ARCHER,
                          "tiers": [{"age": 3, "name": "Sharpshooter", "edits": {"proj_speed": 10}}]}]}
dat = load_dat(str(dat_path))
shipped = load_dat(str(dat_path))
n_before = len(dat.civs[SLOT].units)
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
U, V, S = dat.civs[SLOT].units, dat.civs[OTHER].units, shipped.civs[SLOT].units
arrow = S[ARCHER].type_50.projectile_unit_id

print("\n=== the Archer ===")
a = U[ARCHER].type_50
check("accuracy 95", a.accuracy_percent == 95, a.accuracy_percent)
check("fires a projectile of its own, at speed 10",
      a.projectile_unit_id != arrow and U[a.projectile_unit_id].speed == 10.0, (a.projectile_unit_id, arrow))
check("...a copy of its arrow (same art)",
      U[a.projectile_unit_id].standing_graphic == S[arrow].standing_graphic)
check("the panel reads it back", read_unit_stats(U[ARCHER], dat.graphics, U).get("proj_speed") == 10.0)
check("the arrow it shared is untouched", U[arrow].speed == S[arrow].speed)
xp = U[XBOW].type_50.projectile_unit_id
check("the Crossbowman keeps its own projectile and speed",
      xp == S[XBOW].type_50.projectile_unit_id and U[xp].speed == S[xp].speed)
check("another civ's copy of the new projectile keeps the game's speed",
      V[a.projectile_unit_id].speed == S[arrow].speed, V[a.projectile_unit_id].speed)
check("every civ has the same number of units",
      len({len(c.units) for c in dat.civs}) == 1, sorted({len(c.units) for c in dat.civs}))

print("\n=== shared copies, extra arrows, melee ===")
tier = r["added_lines"][0]["units"][0]
check("the added tier at the same speed shares the Archer's copy",
      U[tier].type_50.projectile_unit_id == a.projectile_unit_id, U[tier].type_50.projectile_unit_id)
ck = U[CHU_KO_NU]
check("Chu Ko Nu: its extra arrows fly with the first, on one new projectile",
      ck.type_50.projectile_unit_id == ck.creatable.secondary_projectile_unit != S[CHU_KO_NU].type_50.projectile_unit_id
      and U[ck.type_50.projectile_unit_id].speed == 12.0)
check("a melee unit has neither (the Knight)",
      U[KNIGHT].type_50.accuracy_percent == S[KNIGHT].type_50.accuracy_percent
      and U[KNIGHT].type_50.projectile_unit_id == S[KNIGHT].type_50.projectile_unit_id)
check("two new projectiles in all (Archer + tier share one; Chu Ko Nu's own)",
      len(U) - n_before - len(r["added_lines"][0]["units"]) == 2, len(U) - n_before)

print("\n=== damage vs injured units (#193) ===")
hp_mod = lambda uid: [round(t.work_value_1, 3) for t in U[uid].bird.tasks if t.action_type == 160]  # noqa: E731
check("the War Dog at 0: its HP Modifier task is gone", hp_mod(WAR_DOG) == [] and S[WAR_DOG].bird.tasks
      and any(t.action_type == 160 for t in S[WAR_DOG].bird.tasks))
check("...its task ids stay sequential", [t.id for t in U[WAR_DOG].bird.tasks] == list(range(len(U[WAR_DOG].bird.tasks))))
check("the Kona at 150: up to +150%", hp_mod(KONA) == [1.5], hp_mod(KONA))
check("a Knight at 50 gets the War Dog's task, at +50%", hp_mod(KNIGHT) == [0.5], hp_mod(KNIGHT))
check("the panel reads it back", read_unit_stats(U[KNIGHT], dat.graphics).get("injured_bonus") == 50)

with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp) / "empires2_x2_p1.dat"
    out.write_bytes(save_bytes(dat))
    back = load_dat(str(out))
bp = back.civs[SLOT].units[ARCHER].type_50.projectile_unit_id
check("survives saving the DAT", bp == a.projectile_unit_id and back.civs[SLOT].units[bp].speed == 10.0)

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
