#!/usr/bin/env python3
"""Minimum range (#135) and melee damage reflection (#138) as unit values: on
the tech tree's unit panel and the unique unit's stats, and reflection as a
custom card effect.  Reflection is attribute 118, a fraction of the melee
damage taken (Lamellar Armor ADDs 0.25 for "reflect 25%"); minimum range is
type_50.min_range, which has no displayed copy.  DAT-gated past the first
section.

    venv/bin/python tests/test_min_range_reflect.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import custom_bonus as cb                                    # noqa: E402
from civ_schema import FORMAT_KEY, from_draft, norm_unit_edits, to_draft  # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


print("=== the saved civ ===")
n = norm_unit_edits({"6": {"min_range": 2.5, "reflect": 30}, "74": {"reflect": 500, "min_range": -3}})
check("kept as typed", n.get("6") == {"min_range": 2.5, "reflect": 30}, n)
check("clamped: reflection to 100%, minimum range to 0", n.get("74") == {"reflect": 100, "min_range": 0}, n)
rt = to_draft(from_draft({"unit_edits": {"6": {"min_range": 2, "reflect": 25}}}))
check("survives save and load", rt.get("unit_edits") == {"6": {"min_range": 2, "reflect": 25}}, rt.get("unit_edits"))

print("\n=== the card ===")
INF = {"type": "group", "id": "infantry"}
card = cb.normalize([{"targets": [INF], "effects": [{"attr": "reflect", "op": "add", "value": 25}]}])
check("its text", card and cb.card_text(card[0]) == "Infantry: +25% melee damage reflected",
      card and cb.card_text(card[0]))
cmds = cb.effect_commands(card[0]["effects"][0], [(-1, 6)])
check("ADD 0.25 to attribute 118, as Lamellar Armor", [(c.type, c.c, c.d) for c in cmds] == [(4, 118, 0.25)],
      [(c.type, c.c, c.d) for c in cmds])
check("units only", not cb.normalize([{"targets": [{"type": "group", "id": "towers"}],
                                        "effects": [{"attr": "reflect", "op": "add", "value": 25}]}]))
check("a negative is refused", not cb.normalize([{"targets": [INF],
                                                   "effects": [{"attr": "reflect", "op": "add", "value": -5}]}]))

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from civ_overrides import apply_civ_with_overrides         # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

dat = load_dat(str(dat_path))
c0 = dat.civs[0].units
lam = next(e for e in dat.effects if e.name == "Lamellar Armor")
check("precedent: Lamellar Armor ADDs 0.25 to 118",
      any(c.type == 4 and int(c.c) == 118 and c.d == 0.25 for c in lam.effect_commands))

SLOT = 1
SKIRM, MANGONEL, MILITIA, KNIGHT = 6, 280, 74, 38
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = to_draft({
    "format": FORMAT_KEY, "alias": "Thorns", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [], "team_bonuses": [], "custom_bonuses": [],
    "unique_unit": {"km_idx": 11, "overrides": {"reflect_base": 20, "reflect_elite": 40}},
    "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
    "tree": {"units": units + [SKIRM, MANGONEL], "buildings": buildings, "techs": techs},
    "unit_edits": {str(SKIRM): {"min_range": 0}, str(MANGONEL): {"min_range": 1.5},
                   str(MILITIA): {"reflect": 30, "min_range": 2}},
})
before = {u: c0[u].type_50.min_range for u in (SKIRM, MANGONEL)}
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
U = dat.civs[SLOT].units

print("\n=== the tech tree's unit panel ===")
check(f"Skirmisher: no minimum range (was {before[SKIRM]:g})", U[SKIRM].type_50.min_range == 0)
check(f"Mangonel: minimum range 1.5 (was {before[MANGONEL]:g})", U[MANGONEL].type_50.min_range == 1.5)
check("Militia reflects 30% (0.3 in the DAT)", abs(U[MILITIA].type_50.damage_reflection - 0.3) < 1e-6,
      U[MILITIA].type_50.damage_reflection)
check("...and a minimum range edit on a melee unit is ignored", U[MILITIA].type_50.min_range == 0)
check("another civ's Militia is untouched", dat.civs[2].units[MILITIA].type_50.damage_reflection == 0)

print("\n=== the unique unit ===")
for key, want in (("uu_id", 0.2), ("elite_uu_id", 0.4)):
    u = U[r[key]]
    check(f"{key} reflects {want:.0%}", abs(u.type_50.damage_reflection - want) < 1e-6, u.type_50.damage_reflection)

print("\n=== the panel reads it back ===")
import app                                                    # noqa: E402
client = app.app.test_client()
info = client.get(f"/api/builder/node-info?kind=unit&id={MANGONEL}&dat_path={dat_path}").get_json()
check("node-info gives the Mangonel's minimum range and no reflection",
      info.get("min_range") == round(c0[MANGONEL].type_50.min_range, 2) and info.get("reflect") == 0,
      {k: info.get(k) for k in ("min_range", "reflect")})

print()
print("FAIL" if failures else "PASS", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
