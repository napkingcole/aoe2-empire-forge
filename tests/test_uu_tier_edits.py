#!/usr/bin/env python3
"""The unique unit in the tech tree's own unit pane (#202).

A unique unit's tiers are edited as tree units: unique_unit.edits =
{"base": <unit edit>, "elite": <unit edit>}, built by the tree's own writers
(civ_overrides._uu_tier_edits -> _apply_unit_edits / _apply_unit_skins), so
every tree field reaches it (accuracy, projectile speed, vs injured, the
Elite's own look...).  Cost, train time and what it builds flow from the base
to the Elite, as down a tree line.  The old Unique Unit step's overrides, its
builds and the traits the pane has boxes for move into the edits on every
door (civ_schema.migrate_uu), so an old civ builds as before.

    venv/bin/python tests/test_uu_tier_edits.py
"""
import contextlib
import copy
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from civ_schema import FORMAT_KEY, from_draft, migrate_uu, norm_second_uu, to_draft   # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


print("\n=== the old step's keys move into the tier edits ===")
OLD = {"km_idx": 2, "name": "Raider",
       "overrides": {"hp_base": 70, "hp_elite": 90, "reload_elite": 1.8, "cost_food": 50, "cost_gold": 40,
                     "bonus_elite": {"15": 3}, "armour_base": {"8": 2}},
       "builds": 598,
       "advanced_flags": {"no_convert": True, "trample": True, "charge_pool": 10, "charge_rate": 0.5,
                          "age_gains": {"hp": 5}}}
m = migrate_uu(copy.deepcopy(OLD))
check("per-tier stats, bonus and armour land on their tier",
      m["edits"]["base"]["hp"] == 70 and m["edits"]["elite"]["hp"] == 90 and m["edits"]["elite"]["reload"] == 1.8
      and m["edits"]["elite"]["bonus"] == {"15": 3} and m["edits"]["base"]["armour"] == {"8": 2}, m.get("edits"))
check("the shared cost and builds on the base (the Elite inherits them)",
      m["edits"]["base"]["cost"] == {"food": 50, "wood": 0, "stone": 0, "gold": 40}
      and m["edits"]["base"]["builds"] == 598 and "cost" not in m["edits"]["elite"], m.get("edits"))
check("the traits the pane has boxes for go to both tiers; the others stay traits",
      all(m["edits"][t].get("no_convert") and m["edits"][t].get("charge_pool") == 10
          and m["edits"][t].get("age_gains") == {"hp": 5} for t in ("base", "elite"))
      and m["advanced_flags"] == {"trample": True}, (m.get("edits"), m.get("advanced_flags")))
check("the old keys are gone", not {"overrides", "builds"} & set(m), sorted(m))
check("an edit already there wins over an old override",
      migrate_uu({"km_idx": 2, "overrides": {"hp_base": 70}, "edits": {"base": {"hp": 75}}})["edits"]["base"]["hp"] == 75)
check("migrating twice changes nothing", migrate_uu(copy.deepcopy(m)) == m)
d = to_draft({"format": FORMAT_KEY, "unique_unit": copy.deepcopy(OLD), "second_uu": copy.deepcopy(OLD)})
check("every door migrates: to_draft, norm_second_uu (the second unit, a library unit), from_draft",
      d["unique_unit"]["edits"] == m["edits"] and d["second_uu"]["edits"] == m["edits"]
      and norm_second_uu(copy.deepcopy(OLD))["edits"] == m["edits"]
      and from_draft(copy.deepcopy(d))["unique_unit"]["edits"] == m["edits"])
check("the base look keeps a civ's version of it (#159)",
      to_draft({"format": FORMAT_KEY, "unique_unit": {"km_idx": 2, "appearance": 75, "appearance_civ": "Spartans"}})
      ["unique_unit"].get("appearance_civ") == "Spartans")

from dat_reader import find_game_dat, load_dat          # noqa: E402
dat_path = find_game_dat()
if dat_path is None:
    print("  skip  no game DAT found")
    sys.exit(1 if failures else 0)

from civ_overrides import apply_civ_with_overrides      # noqa: E402
from wizard_build import _draft_to_civ_def               # noqa: E402

SLOT = 1
HUSKARL, E_HUSKARL, MAA, LONGSWORD, OUTPOST = 41, 555, 75, 77, 598


def build(uu):
    c = {"format": FORMAT_KEY, "alias": "Tiers", "architecture": 1, "language": 0, "bonuses": [],
         "unique_unit": uu,
         "castle_ut": {"mode": "vanilla", "effects": [{"id": 0, "multiplier": 1}]},
         "imperial_ut": {"mode": "vanilla", "effects": [{"id": 0, "multiplier": 1}]}}
    draft = to_draft(json.loads(json.dumps(c)))
    dat = load_dat(str(dat_path))
    with contextlib.redirect_stdout(io.StringIO()):
        r, info = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
    return dat, r, info


def art(u):
    return (u.standing_graphic, u.dead_fish.walking_graphic, u.type_50.attack_graphic)


def cost(u):
    return {rc.type: rc.amount for rc in u.creatable.resource_costs if rc.type in (0, 1, 2, 3) and rc.amount > 0}


print("\n=== the pane's edits, built ===")
dat, r, info = build({"km_idx": 2, "appearance": MAA,
                      "edits": {"base": {"hp": 77, "cost": {"food": 30, "wood": 0, "stone": 0, "gold": 70},
                                         "train": 9, "builds": OUTPOST, "melee": 4},
                                "elite": {"hp": 99, "appearance": LONGSWORD, "injured_bonus": 50}}})
U, G = dat.civs[SLOT].units, dat.civs[0].units
b, e = info["unit_id"], info["elite_id"]
check("the unique unit is the Huskarl, base and Elite", (b, e) == (HUSKARL, E_HUSKARL), (b, e))
check("HP per tier (77, 99): a stat doesn't flow", U[b].hit_points == 77 and U[e].hit_points == 99,
      (U[b].hit_points, U[e].hit_points))
check("the base's melee armour stays the base's", U[b].type_50.displayed_melee_armour == 4
      and U[e].type_50.displayed_melee_armour == G[E_HUSKARL].type_50.displayed_melee_armour)
check("cost flows to the Elite", cost(U[b]) == cost(U[e]) == {0: 30, 3: 70}, (cost(U[b]), cost(U[e])))
check("train time flows to the Elite, at every place it trains",
      all(tl.train_time == 9 for u in (U[b], U[e]) for tl in u.creatable.train_locations),
      [[tl.train_time for tl in u.creatable.train_locations] for u in (U[b], U[e])])
check("both tiers build Outposts", all(u.nothing == OUTPOST for u in (U[b], U[e])))
from civ_overrides import read_unit_stats   # noqa: E402
inj = read_unit_stats(U[e], dat.graphics).get("injured_bonus")
check("a field the old step never had: the Elite deals +50% vs injured (#193); the base doesn't",
      inj == 50 and not read_unit_stats(U[b], dat.graphics).get("injured_bonus"), inj)
check("the base wears its look (the Man-at-Arms)", art(U[b]) == art(G[MAA]), (art(U[b]), art(G[MAA])))
check("the Elite wears its own look (the Long Swordsman) over the base's",
      art(U[e]) == art(G[LONGSWORD]), (art(U[e]), art(G[LONGSWORD])))

print("\n=== an old civ builds as before ===")
OLD_BUILD = {"km_idx": 2, "overrides": {"hp_base": 70, "hp_elite": 90, "cost_food": 50, "cost_gold": 40},
             "builds": OUTPOST, "advanced_flags": {"no_convert": True}}
dat_old, _, io_ = build(copy.deepcopy(OLD_BUILD))
dat_new, _, in_ = build(migrate_uu(copy.deepcopy(OLD_BUILD)))
Uo, Un = dat_old.civs[SLOT].units, dat_new.civs[SLOT].units
same = all((Uo[u].hit_points, cost(Uo[u]), Uo[u].nothing, Uo[u].creatable.min_conversion_time_mod)
           == (Un[u].hit_points, cost(Un[u]), Un[u].nothing, Un[u].creatable.min_conversion_time_mod)
           for u in (io_["unit_id"], io_["elite_id"]))
check("the old format and its tier edits build the same units", same,
      [(Uo[u].hit_points, cost(Uo[u]), Uo[u].nothing) for u in (io_["unit_id"], io_["elite_id"])])
check("...with the old values: 70/90 HP, 50 food 40 gold on both, Outposts, can't be converted",
      [Uo[u].hit_points for u in (io_["unit_id"], io_["elite_id"])] == [70, 90]
      and all(cost(Uo[u]) == {0: 50, 3: 40} and Uo[u].nothing == OUTPOST
              and Uo[u].creatable.min_conversion_time_mod >= 32767 for u in (io_["unit_id"], io_["elite_id"])))

print()
print("FAIL" if failures else "PASS", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
