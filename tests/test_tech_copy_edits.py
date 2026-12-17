#!/usr/bin/env python3
"""Edits keyed on a game tech reach the private copy the civ researches (qa_38).

A line moved to a building's second page takes its upgrades along as private
copies (civ_appender._resolve_button_collisions).  The tree's free/instant
Champi upgrades (#203) went to the game's ids, which this civ no longer
researches, so in game they kept their price.  civ_overrides.civ_tech_ids
sends tech edits and age moves to the copies too.

Also here: a renamed unique unit's Elite upgrade gets its own string id, so
its research button says "Upgrade to <b>Elite X<b> (<cost>)" with the tech's
price, not the Elite unit's "Create" text and train cost
(civ_overrides._own_elite_upgrade_strings).

And a UT of custom effects only takes the Castle's shared UT hotkeys (S, D);
it used to copy one from its first vanilla effect and so had none.

    venv/bin/python tests/test_tech_copy_edits.py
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


import dat_reader                                        # noqa: E402
from dat_reader import find_game_dat, load_dat          # noqa: E402
dat_path = find_game_dat()
if dat_path is None:
    print("  skip  no game DAT found")
    sys.exit(0)

from civ_overrides import apply_civ_with_overrides      # noqa: E402
from civ_schema import FORMAT_KEY, to_draft             # noqa: E402
from wizard_build import _draft_to_civ_def               # noqa: E402

SLOT = 1
CHAMPI = (2550, 2588, 2552, 2554)
CHAMPI_TECHS = (1402, 1351, 1352)                        # Runner, Warrior, Elite
FREE = {"cost": {"food": 0, "wood": 0, "stone": 0, "gold": 0}, "time": 0}
# A UT of custom effects only: no vanilla tech to take a hotkey from (qa_38).
CUSTOM_UT = {"mode": "custom", "description": "", "cost": {"food": 100, "wood": 0, "stone": 0, "gold": 100},
             "time": 10, "effects": [],
             "custom_bonuses": [{"targets": [{"type": "group", "id": "cavalry_archers"}],
                                 "effects": [{"attr": "attack_delay", "op": "mul", "value": -70}]}]}

src = json.loads((dat_reader.find_civtechtrees(dat_path) / "BRITONS.json").read_text(encoding="utf-8"))
tree = {"units": [], "buildings": [], "techs": []}
for sec in ("civ_techs_units", "civ_techs_buildings"):
    for node in src[sec]:
        key = {"Unit": "units", "Building": "buildings", "Tech": "techs"}.get(node.get("Use Type"))
        if key and node.get("Node Status") != "NotAvailable" and node["Node ID"] not in tree[key]:
            tree[key].append(node["Node ID"])
tree["units"] = sorted(set(tree["units"]) | set(CHAMPI))

civ = {"format": FORMAT_KEY, "alias": "Copies", "architecture": 1, "language": 0, "bonuses": [], "tree": tree,
       "tech_edits": {str(t): dict(FREE) for t in CHAMPI_TECHS},
       "unique_unit": {"km_idx": 2, "name": "Raider",
                       "elite_upgrade": {"cost": {"food": 300, "wood": 0, "stone": 0, "gold": 200}, "time": 20}},
       "castle_ut": dict(CUSTOM_UT, name="Quick Draw"),
       "imperial_ut": dict(CUSTOM_UT, name="Archer Draw", custom_bonuses=[   # one home per card: a different one
           {"targets": [{"type": "group", "id": "archers"}],
            "effects": [{"attr": "attack_delay", "op": "mul", "value": -40}]}])}
draft = to_draft(json.loads(json.dumps(civ)))
dat = load_dat(str(dat_path))
n_techs = len(dat.techs)
with contextlib.redirect_stdout(io.StringIO()):
    result, uu = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)

print("\n=== the Champi upgrades: free and instant on the copies the civ researches ===")
mine = [i for i in range(n_techs, len(dat.techs)) if dat.techs[i].civ == SLOT]
copies = {t: [i for i in mine if (dat.techs[i].name, dat.techs[i].language_dll_name)
              == (dat.techs[t].name, dat.techs[t].language_dll_name)] for t in CHAMPI_TECHS}
check("the Champi line moved to page 2, its upgrades as private copies",
      all(len(c) == 1 for c in copies.values())
      and all(rl.button_id > 20 for c in copies.values() for rl in dat.techs[c[0]].research_locations), copies)
ghost = [c for i in mine if dat.techs[i].name == "Tech tree edits"
         for c in dat.effects[dat.techs[i].effect_id].effect_commands]
cmds = {(c.type, int(c.a), int(c.b), int(c.c), c.d) for c in ghost}
for t, (cp,) in copies.items():
    have = [rc.type for rc in dat.techs[cp].resource_costs if rc.type in (0, 1, 2, 3) and rc.amount > 0]
    check(f"{dat.techs[t].name}: the copy ({cp}) is set to 0 cost and 0 s",
          all((101, cp, r, 0, 0.0) in cmds for r in have) and (103, cp, -1, 0, 0.0) in cmds,
          sorted(c for c in cmds if c[1] == cp))

print("\n=== the Elite upgrade's own text ===")
et = result.get("km_uu_elite_tech_id")
eu = dat.civs[SLOT].units[uu["elite_id"]]
tech = dat.techs[et] if isinstance(et, int) else None
check("the Elite upgrade no longer shares the Elite unit's name id",
      tech is not None and tech.language_dll_name != eu.language_dll_name,
      tech and (tech.language_dll_name, eu.language_dll_name))
ext = next((x for x in result.get("bonus_results", {}).get("extra_tech_strings", [])
            if tech is not None and x["sid"] == tech.language_dll_name), None)
check("its strings: Elite Raider, 'Upgrade to <b>Elite Raider<b> (<cost>)' (the game fills in the price)",
      ext is not None and ext["name"] == "Elite Raider"
      and ext["hover"].startswith("Upgrade to <b>Elite Raider<b> (<cost>)") and "Raider" in ext["hover"], ext)
check("the tech's help ids follow its own name id (+1000 label, +100000 help)",
      tech is not None and (tech.language_dll_description, tech.language_dll_help)
      == (tech.language_dll_name + 1000, tech.language_dll_name + 100000))

print("\n=== a UT of custom effects keeps the Castle's UT hotkeys ===")
for key, want in (("castle_ut_tech_id", 18442), ("imp_ut_tech_id", 18443)):
    t = dat.techs[result[key]] if isinstance(result.get(key), int) else None
    check(f"{key}: hotkey {want}, the one the Burgundians, Bohemians and Chinese share",
          t is not None and [rl.hot_key_id for rl in t.research_locations] == [want],
          t and (t.name, [(rl.location_id, rl.button_id, rl.hot_key_id) for rl in t.research_locations]))

print()
print("FAIL" if failures else "PASS", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
