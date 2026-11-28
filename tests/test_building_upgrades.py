#!/usr/bin/env python3
"""The game's own building upgrades a tree "+" adds (#141): Revetments, Palisade
Wall to Fortified Palisade Wall.

The DAT has it unused: effect 580 upgrades the Palisade Wall (72) to the
Fortified Palisade Wall (119, double the HP) and doubles the Palisade Gates'
HP, and tech 525 carries its name and tooltips (7164, 8164, 28164).  The build
makes it a tech of the civ's own at the Town Center, as Fortified Wall is at
the University; the F2 tree gets the game's Fortified Wall shape.  DAT-gated
past the first section.

    venv/bin/python tests/test_building_upgrades.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from civ_schema import FORMAT_KEY, from_draft, norm_building_upgrades, to_draft   # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


print("=== the saved civ ===")
check("defaults: Feudal, 150 food + 100 wood, 40 s",
      norm_building_upgrades([{"id": "revetments"}])
      == [{"id": "revetments", "age": 2, "cost": {"food": 150, "wood": 100}, "time": 40}],
      norm_building_upgrades([{"id": "revetments"}]))
check("an unknown upgrade and a repeat are dropped",
      len(norm_building_upgrades([{"id": "moat"}, {"id": "revetments"}, {"id": "revetments", "age": 4}])) == 1)
check("its own price, zeros left out", norm_building_upgrades([{"id": "revetments", "age": 3,
                                                                  "cost": {"food": 200, "wood": 0, "gold": 50}}])[0]
      ["cost"] == {"food": 200, "gold": 50})
rt = to_draft(from_draft({"building_upgrades": [{"id": "revetments", "age": 3, "cost": {"food": 100}, "time": 30}]}))
check("survives save and load", rt.get("building_upgrades")
      == [{"id": "revetments", "age": 3, "cost": {"food": 100}, "time": 30}], rt.get("building_upgrades"))

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from build_civ import _patch_per_civ_techtree               # noqa: E402
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

SLOT, PALISADE, FORT_PALISADE, TC = 1, 72, 119, 109
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]


def build(blds, ups):
    draft = to_draft({"format": FORMAT_KEY, "alias": "Wallers", "tree_version": TREE_VERSION, "architecture": 2,
                      "language": 0, "bonuses": [], "team_bonuses": [], "custom_bonuses": [],
                      "unique_unit": {"km_idx": 11},
                      "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
                      "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
                      "tree": {"units": units, "buildings": blds, "techs": techs}, "building_upgrades": ups})
    dat = load_dat(str(dat_path))
    civ_def = _draft_to_civ_def(draft)
    with contextlib.redirect_stdout(io.StringIO()):
        r, _ = apply_civ_with_overrides(dat, civ_def, SLOT, draft)
    return dat, civ_def, r


dat, civ_def, r = build(buildings, [{"id": "revetments"}])
bu = (r.get("building_upgrades") or [None])[0]
print("\n=== the build ===")
check("built", bu is not None, r.get("warnings"))
if bu:
    t = dat.techs[bu["tech"]]
    check("a tech of this civ's own, from the Feudal Age", t.civ == SLOT and t.required_techs[0] == 101)
    check("150 food + 100 wood, 40 s at the Town Center",
          sorted((c.type, c.amount) for c in t.resource_costs if c.type >= 0) == [(0, 150), (1, 100)]
          and [(rl.location_id, rl.research_time) for rl in t.research_locations] == [(TC, 40)],
          ([(c.type, c.amount) for c in t.resource_costs], [(rl.location_id, rl.research_time) for rl in t.research_locations]))
    btn = t.research_locations[0].button_id
    others = [o for o in dat.techs if o is not t and (o.civ in (-1, SLOT))
              and any(rl.location_id == TC and rl.button_id == btn for rl in o.research_locations)]
    check(f"its Town Center button ({btn}) is off the units' row, and no other tech of the civ's has it",
          (btn - 1) % 20 >= 5 and not others, [(o.name, o.civ) for o in others])
    check("the game's name and tooltips: Revetments", (t.language_dll_name, t.language_dll_description,
                                                        t.language_dll_help) == (7164, 8164, 28164))
    cmds = [(c.type, int(c.a), int(c.b)) for c in dat.effects[t.effect_id].effect_commands]
    check("the game's effect: Palisade Wall -> Fortified Palisade Wall", (3, PALISADE, FORT_PALISADE) in cmds, cmds[:3])
    gates = [(789 + i, 2679 + i) for i in range(16)]
    check("every Palisade Gate part -> its Fort Gate part, in place of x2 HP",
          all((3, a, b, ) in cmds for a, b in gates) and not any(c[0] == 5 for c in cmds), cmds)
    check("...as a copy: the game's effect 580 is untouched", t.effect_id != 580
          and sum(1 for c in dat.effects[580].effect_commands if c.type == 5) == 16)
    U = dat.civs[SLOT].units
    check("Fort Gates: 500 HP, a Palisade Gate's price (30 wood)",
          all(U[b].hit_points == 500 for _, b in gates)
          and [(c.type, c.amount) for c in U[2682].creatable.resource_costs if c.type >= 0] == [(1, 30)],
          ([U[b].hit_points for _, b in gates][:3], [(c.type, c.amount) for c in U[2682].creatable.resource_costs]))
    check("...the gate button moves to the Fort Gate (the Palisade Gate's train locations)",
          all([(tl.unit_id, tl.button_id) for tl in U[b].creatable.train_locations]
              == [(tl.unit_id, tl.button_id) for tl in U[a].creatable.train_locations] for a, b in gates))
    from civ_appender import _OWN_STRING_NAMES                # noqa: E402
    strings = {e["sid"]: e for e in r.get("bonus_results", {}).get("extra_unit_strings", [])}
    sid = U[2682].language_dll_name
    check("...named Fort Gate, with the Palisade Gate's tooltip", _OWN_STRING_NAMES.get(sid) == "Fort Gate"
          and sid in strings and "Build <b>Fort Gate<b> (<cost>)" in strings[sid]["help_text"]
          and "Reinforced wooden gate" in strings[sid]["help_text"], strings.get(sid))
    check("another civ's Fort Gate is the game's", dat.civs[2].units[2682].hit_points == 3250)
    check("the upgrade takes over the build button (same Villager slot)",
          [(tl.unit_id, tl.button_id) for tl in U[FORT_PALISADE].creatable.train_locations][:1]
          == [(tl.unit_id, tl.button_id) for tl in U[PALISADE].creatable.train_locations][:1])

    print("\n=== the F2 tree ===")
    game_json = Path(dat_path).parent / "CivTechTrees" / "BRITONS.json"
    out = json.loads(_patch_per_civ_techtree(game_json, civ_def, dat, SLOT, r))
    node = next((n for n in out["civ_techs_buildings"] if n.get("Node ID") == FORT_PALISADE), None)
    check("Fortified Palisade Wall hangs under the Palisade Wall, needing the tech",
          node is not None and node["Building upgraded from ID"] == PALISADE and node["Link ID"] == PALISADE
          and node["Prerequisite IDs"][0] == bu["tech"] and node["Age ID"] == 2, node)
    res = next((n for n in out["civ_techs_units"] if n.get("Node ID") == bu["tech"]), None)
    check("Revetments is researched at the Town Center", res is not None and res["Building ID"] == TC
          and res["Node Type"] == "Research", res)

print("\n=== a civ with no Palisade Walls ===")
_, _, r2 = build([b for b in buildings if b != PALISADE], [{"id": "revetments"}])
check("left out, with a warning", not r2.get("building_upgrades")
      and any("Fortified Palisade Wall" in w for w in r2.get("warnings") or []), r2.get("warnings"))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
