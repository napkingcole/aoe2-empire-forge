#!/usr/bin/env python3
"""+X per age reached (#160): a unit gains stats on reaching the Feudal,
Castle and Imperial Age, as the game's Scout and Camel Scout do (tech 20
"Auto upgrade Scout Feudal Age": waits on 101, adds attack, speed, line of
sight).  On a tree unit, an added line's tier and the unique unit: one
civ-owned auto-fire tech per age (civ_overrides.write_age_gains).
DAT-gated past the first section.

    venv/bin/python tests/test_age_gains.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from civ_schema import FORMAT_KEY, norm_age_gains, norm_unit_edits, to_draft    # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


print("=== the saved civ ===")
check("kept as typed", norm_age_gains({"hp": 10, "attack": 1}) == {"hp": 10, "attack": 1})
check("zero, negative and unknown are dropped", norm_age_gains({"hp": 0, "melee": -1, "luck": 3}) == {})
check("capped", norm_age_gains({"range": 40})["range"] == 5)
check("on a unit edit", norm_unit_edits({"448": {"age_gains": {"attack": 2}}}) == {"448": {"age_gains": {"attack": 2}}})

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from retired_cards import TREE_VERSION                        # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

SLOT, SCOUT, ARCHER = 1, 448, 4
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = to_draft({
    "format": FORMAT_KEY, "alias": "Growers", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [], "team_bonuses": [], "custom_bonuses": [],
    "unique_unit": {"km_idx": 11, "advanced_flags": {"age_gains": {"hp": 5}}},
    "unit_edits": {str(SCOUT): {"age_gains": {"attack": 1, "hp": 10, "melee": 1}},
                   str(ARCHER): {"age_gains": {"attack": 1, "range": 1}}},
    "added_lines": [{"id": 1, "building": 101, "base": SCOUT, "role": None, "appearance": None,
                     "tiers": [{"age": 2, "name": "Outrider", "edits": {"age_gains": {"pierce": 1}}}]}],
    "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
    "tree": {"units": units, "buildings": buildings, "techs": techs}})
dat = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, uu = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
print("\n=== the build ===")
mine = [(i, t) for i, t in enumerate(dat.techs) if t.civ == SLOT and t.name.startswith("Age gains")]


def gains(label):
    return {t.required_techs[0]: [(c.type, int(c.a), int(c.c), c.d) for c in dat.effects[t.effect_id].effect_commands]
            for _, t in mine if f", {label}," in t.name}


sc = gains(f"unit {SCOUT}")
check("the Scout: a tech for each of Feudal, Castle and Imperial", sorted(sc) == [101, 102, 103], sorted(sc))
want = {(4, SCOUT, 0, 10.0), (4, SCOUT, 9, 4 * 256 + 1.0), (4, SCOUT, 8, 4 * 256 + 1.0)}
check("...each +10 HP, +1 melee attack, +1 melee armor", all(set(v) >= want for v in sc.values()), sc.get(101))
check("...owned by this civ, fired by the age alone",
      all(t.civ == SLOT and t.required_tech_count == 1 and not any(rl.location_id >= 0 for rl in t.research_locations)
          for _, t in mine))
ar = gains(f"unit {ARCHER}")
check("the Archer: +1 PIERCE attack (it shoots), and range with line of sight",
      ar and all((4, ARCHER, 9, 3 * 256 + 1.0) in v and (4, ARCHER, 12, 1.0) in v and (4, ARCHER, 1, 1.0) in v
                 for v in ar.values()), ar.get(101))
added = [t for _, t in mine if ", added unit " in t.name]
check("the added line's tier: its own three", len(added) == 3, [t.name for t in added])
check("...+1 pierce armor", added and all(any(c.type == 4 and int(c.c) == 8 and c.d == 3 * 256 + 1.0
                                              for c in dat.effects[t.effect_id].effect_commands) for t in added))
# Its tiers are edited as tree units (#202), so each tier takes its own three.
uu_t = {tier: gains(f"unit {uu[k]}") for tier, k in (("base", "unit_id"), ("elite", "elite_id"))}
check("the unique unit: base and Elite three each (Feudal, Castle, Imperial), +5 HP",
      all(sorted(v) == [101, 102, 103] and all(any(c[0] == 4 and c[1] == uu[k] and c[2] == 0 and c[3] == 5.0 for c in cmds)
                                               for cmds in v.values())
          for (tier, v), k in zip(uu_t.items(), ("unit_id", "elite_id"))), uu_t)
check("the Scout's own HP is the game's (gains come in game)",
      dat.civs[SLOT].units[SCOUT].hit_points == dat.civs[2].units[SCOUT].hit_points)

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
