#!/usr/bin/env python3
"""The civ-unique buildings in the tree (2.8.0, the user 2026-12-12).

The Krepost, Donjon, Feitoria and Caravanserai were cards (93, 109, 68, 287);
the tree holds them now, and a tree building builds its card.  The Donjon
replaces the tower line and takes the Watch Tower's villager button; the
Harbor replaces the Dock from the start (the Malay's Thalassocracy, as a tech
of the civ's own); the Krepost trains both unique units and takes added lines;
the unique units can reach the Donjon in the Feudal Age, weaker until the
Castle Age if picked.  Also: any land soldier can be given a building, and the
Dock's siege ship variants stand beside the Cannon Galleon.  Inferred from the
DAT; the in-game checks are QA round 37.  DAT-gated.

    venv/bin/python tests/test_tree_buildings.py
"""
import contextlib
import copy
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


from civ_appender import _tree_unit_ids, get_civ_bonuses   # noqa: E402
from retired_cards import retire_cards                      # noqa: E402

KREPOST, DONJON, FEITORIA, CARAVANSERAI, HARBOR = 1251, 1665, 1021, 1754, 1189
WATCH, GUARD, KEEP, DOCK = 79, 234, 235, 45

print("=== a tree building is its card ===")
cards = {e[0] for e in get_civ_bonuses({"tree": {"units": [83], "buildings": [KREPOST, DONJON, FEITORIA],
                                                  "techs": []}, "bonuses": []})}
check("Krepost 93, Donjon 109, Feitoria 68 from the tree", {93, 109, 68} <= cards and 287 not in cards, cards)

print("\n=== the cards retire into the tree ===")
d = {"bonuses": [{"id": 109, "multiplier": 1}, {"id": 68, "multiplier": 1}, {"id": 287, "multiplier": 1}],
     "tree": {"units": [83, 74], "buildings": [109, WATCH, GUARD, KEEP, DOCK], "techs": [140, 63, 608]},
     "tree_version": 3}
notes = retire_cards(d, None)
b, t = set(d["tree"]["buildings"]), set(d["tree"]["techs"])
check("card 109: the Donjon in, the tower line and its University upgrades out, Arrowslits kept",
      DONJON in b and not {WATCH, GUARD, KEEP} & b and not {140, 63} & t and 608 in t, (b, t))
check("cards 68 and 287 (one villager button): the first, the Feitoria, alone",
      FEITORIA in b and CARAVANSERAI not in b and any("same button" in n for n in notes), (b, notes))
check("...and no card is left", not d["bonuses"], d["bonuses"])

print("\n=== the siege ship variants stand beside the Cannon Galleon ===")
check("a tree with the Cannon Galleon and the Dromon keeps both",
      {420, 691, 1795} <= _tree_unit_ids({"tree": {"units": [420, 691, 1795]}}))

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)

import civ_appender as ca                                    # noqa: E402
from civ_overrides import apply_civ_with_overrides           # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

SLOT, KNIGHT = 1, 38
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
tree_b = sorted((set(buildings) - {WATCH, GUARD, KEEP}) | {KREPOST, DONJON, CARAVANSERAI, HARBOR, DOCK})
tree_t = sorted(set(techs) - {140, 63})
tree_u = sorted(set(units) | {KNIGHT, 420, 691, 1795})
draft = {"alias": "Towers", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
         "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 1},   # the Longbowman
         "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
         "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
         "donjon_uu": "feudal_weaker",
         "tree": {"units": tree_u, "buildings": tree_b, "techs": tree_t},
         "unit_edits": {str(KNIGHT): {"builds": WATCH}},
         "added_lines": [{"id": 1, "building": KREPOST, "base": 4, "role": None, "appearance": None,
                          "tiers": [{"age": 3, "name": "Krepost Archer"}]},
                         {"id": 2, "building": DONJON, "base": 7, "role": None, "appearance": None,   # the Skirmisher
                          "tiers": [{"age": 2, "name": "Donjon Skirmisher"}]}]}
dat = load_dat(str(dat_path))
n_techs = len(dat.techs)
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(copy.deepcopy(draft)), SLOT, copy.deepcopy(draft))
U = dat.civs[SLOT].units
cards = {e[0] for e in get_civ_bonuses(_draft_to_civ_def(draft))}
check("the build runs cards 93, 109, 287", {93, 109, 287} <= cards, cards)

vil = lambda b: [(tl.unit_id, tl.button_id) for tl in U[b].creatable.train_locations if tl.unit_id == 118]   # noqa: E731
check("the Donjon on the Watch Tower's villager button (9), the Krepost keeps 5",
      vil(DONJON) == [(118, 9)] and vil(KREPOST) == [(118, 5)], (vil(DONJON), vil(KREPOST)))
check("another civ's Donjon keeps 5", [(tl.unit_id, tl.button_id) for tl in dat.civs[2].units[DONJON]
                                       .creatable.train_locations if tl.unit_id == 118] == [(118, 5)])

tt = dat.effects[dat.civs[SLOT].tech_tree_id].effect_commands
off = {int(c.d) for c in tt if c.type == 102}
check("no Watch Tower (127), Guard Tower (140) or Keep (63); Arrowslits (608) not switched off",
      {127, 140, 63} <= off and 608 not in off, sorted({127, 140, 63, 608} & off))

harbor = [i for i in range(n_techs, len(dat.techs)) if dat.techs[i].civ == SLOT
          and dat.techs[i].name == "EF Harbor replaces Dock"]
ups = {(int(c.a), int(c.b)) for i in harbor for c in dat.effects[dat.techs[i].effect_id].effect_commands
       if c.type == 3}
check("the Harbor: a tech of the civ's own upgrades the four Docks into it, from the start",
      len(harbor) == 1 and ups == {(45, HARBOR), (133, HARBOR), (47, HARBOR), (51, HARBOR)}
      and dat.techs[harbor[0]].required_tech_count == 0, (harbor, ups))
gate = ca._alt_prereq_gate(dat, 624, n_techs)
check("...and the Harbor's arrows (669: Fletching) wait for it as for Thalassocracy",
      gate != -1 and harbor and harbor[0] in dat.techs[gate].required_techs
      and gate in dat.techs[669].required_techs, gate)
check("...the Dock stays enabled (its button turns into the Harbor's)", 127 in off and U[DOCK].enabled)

uu = r.get("uu_id") or 8                                      # the Longbowman
locs = {tl.unit_id: tl.button_id for tl in U[uu].creatable.train_locations}
check("the unique unit at the Castle, the Krepost and the Donjon, button 1",
      locs.get(82) == 1 and locs.get(KREPOST) == 1 and locs.get(DONJON) == 1, locs)
line = next((ln for ln in r.get("added_lines") or [] if ln["building"] == KREPOST), None)
lbtn = [tl.button_id for tl in U[line["units"][0]].creatable.train_locations if tl.unit_id == KREPOST] if line else []
check("a line added at the Krepost trains there, clear of the unique units' buttons (1, 4)",
      len(lbtn) == 1 and lbtn[0] not in (1, 4), lbtn)
dline = next((ln for ln in r.get("added_lines") or [] if ln["building"] == DONJON), None)
dbtn = [tl.button_id for tl in U[dline["units"][0]].creatable.train_locations if tl.unit_id == DONJON] if dline else []
check("...and at the Donjon (the user, 2026-12-13), clear of the unique units (1, 4) and Spearmen (2)",
      len(dbtn) == 1 and dbtn[0] not in (1, 2, 4), (dline, dbtn))

early = [i for i in range(n_techs, len(dat.techs)) if dat.techs[i].civ == SLOT and dat.techs[i].name.startswith("EF Donjon")]
feudal = [i for i in early if 101 in dat.techs[i].required_techs]
castle = [i for i in early if 102 in dat.techs[i].required_techs]
en = [(int(c.type), int(c.a)) for i in feudal for c in dat.effects[dat.techs[i].effect_id].effect_commands]
check("Feudal at the Donjon: a Feudal tech enables the unique unit", feudal and (2, uu) in en, en)
src = load_dat(str(dat_path)).civs[SLOT].units[uu]
back = [(int(c.c), c.d) for i in castle for c in dat.effects[dat.techs[i].effect_id].effect_commands]
check("...weaker until the Castle Age: a third less HP, given back then",
      U[uu].hit_points == round(src.hit_points * 2 / 3) and (0, float(src.hit_points - U[uu].hit_points)) in back,
      (src.hit_points, U[uu].hit_points, back))
check("...its armour halved, never below 0, and its attack 37.5% less, all given back",
      all(a.amount >= 0 for a in U[uu].type_50.armours) and any(c == 9 for c, _ in back), back)

ktasks = [(t.action_type, t.unit_id, t.working_graphic_id) for t in U[KNIGHT].bird.tasks if t.action_type in (101, 106)]
check("a Knight given the Watch Tower: build and repair, in its attack animation",
      sorted(a for a, _, _ in ktasks) == [101, 106]
      and all(u == WATCH and g == U[KNIGHT].type_50.attack_graphic for _, u, g in ktasks), ktasks)
check("...its button: trait 4, piece the Watch Tower", U[KNIGHT].trait & 4 and U[KNIGHT].nothing == WATCH,
      (U[KNIGHT].trait, U[KNIGHT].nothing))
check("...the Cavalier and Paladin too", all(U[u].nothing == WATCH for u in (283, 569)),
      [U[u].nothing for u in (283, 569)])
check("another civ's Knight builds nothing", not any(t.action_type == 101 for t in dat.civs[2].units[KNIGHT].bird.tasks))
check("the Cannon Galleon and the Dromon both enabled", {420, 1795} <= set(ca._civ_present_units(
      _draft_to_civ_def(draft), dat, SLOT)))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
