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
check("Fort Walls: Castle, 200 food + 150 wood (City Walls' 350), 50 s; built after Revetments",
      [e["id"] for e in norm_building_upgrades([{"id": "fort_walls"}, {"id": "revetments"}])]
      == ["revetments", "fort_walls"]
      and norm_building_upgrades([{"id": "fort_walls"}])
      == [{"id": "fort_walls", "age": 3, "cost": {"food": 200, "wood": 150}, "time": 50}],
      norm_building_upgrades([{"id": "fort_walls"}, {"id": "revetments"}]))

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


def build(blds, ups, unit_edits=None):
    draft = to_draft({"unit_edits": unit_edits or {}, "format": FORMAT_KEY, "alias": "Wallers", "tree_version": TREE_VERSION, "architecture": 2,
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

print("\n=== Fort Walls, after Revetments ===")
FORT_WALL, FORT_GATES = 2678, range(2679, 2695)
dat, civ_def, r = build(buildings, [{"id": "fort_walls"}, {"id": "revetments"}])
done = {b["id"]: b for b in r.get("building_upgrades") or []}
check("both built", set(done) == {"revetments", "fort_walls"}, r.get("warnings"))
if len(done) == 2:
    t = dat.techs[done["fort_walls"]["tech"]]
    check("a tech of this civ's own: Castle Age and Revetments", t.civ == SLOT and t.required_tech_count == 2
          and t.required_techs[:2] == (102, done["revetments"]["tech"]), (t.civ, t.required_techs))
    check("200 food + 150 wood, 50 s at the Town Center",
          sorted((c.type, c.amount) for c in t.resource_costs if c.type >= 0) == [(0, 200), (1, 150)]
          and [(rl.location_id, rl.research_time) for rl in t.research_locations] == [(TC, 50)])
    rb = dat.techs[done["revetments"]["tech"]].research_locations[0].button_id
    check("Revetments' Town Center button, which is free by then (qa_32: its own sat under the Imperial Age)",
          t.research_locations[0].button_id == rb, (t.research_locations[0].button_id, rb))
    cmds = [(c.type, int(c.a), int(c.b), int(c.c), round(c.d, 3)) for c in dat.effects[t.effect_id].effect_commands]
    check("Palisade Wall and Fortified Palisade Wall -> Fort Wall",
          (3, PALISADE, FORT_WALL, -1, 0.0) in cmds and (3, FORT_PALISADE, FORT_WALL, -1, 0.0) in cmds, cmds[:3])
    U = dat.civs[SLOT].units
    check("every Fort Gate part x1.6 HP (500 -> 800)",
          all((5, g, -1, 0, 1.6) in cmds for g in FORT_GATES) and len(cmds) == 18, cmds)
    w = U[FORT_WALL]
    arm = {a.class_: a.amount for a in w.type_50.armours}
    check("Fort Wall: 480 HP, 3/7 armour, 5 wood", w.hit_points == 480
          and (arm[4], arm[3], arm[31]) == (3, 7, 3)
          and (w.type_50.displayed_melee_armour, w.creatable.displayed_pierce_armour) == (3, 7)
          and [(c.type, c.amount) for c in w.creatable.resource_costs if c.type >= 0] == [(1, 5)],
          (w.hit_points, arm, [(c.type, c.amount) for c in w.creatable.resource_costs]))
    check("...on the palisade's Villager button, so the upgrade moves it",
          [(tl.unit_id, tl.button_id) for tl in w.creatable.train_locations][:1]
          == [(tl.unit_id, tl.button_id) for tl in U[PALISADE].creatable.train_locations][:1])
    from civ_appender import _OWN_STRING_NAMES                # noqa: E402
    ustr = {e["sid"]: e for e in r["bonus_results"].get("extra_unit_strings", [])}
    tstr = {e["sid"]: e for e in r["bonus_results"].get("extra_tech_strings", [])}
    sid = w.language_dll_name
    check("named Fort Wall, with the palisade's tooltip shape", _OWN_STRING_NAMES.get(sid) == "Fort Wall"
          and sid in ustr and ustr[sid]["help_text"].startswith("Build <b>Fort Wall<b> (<cost>)\\nWooden wall stacked")
          and "<hp>" in ustr[sid]["help_text"], ustr.get(sid))
    check("the tech: our own name and tooltip", t.language_dll_name in tstr
          and tstr[t.language_dll_name]["name"] == "Fort Walls"
          and "Fort Walls" in tstr[t.language_dll_name]["hover"], tstr.get(t.language_dll_name))
    check("another civ's Fort Wall is the game's", dat.civs[2].units[FORT_WALL].hit_points == 2500)
    game_json = Path(dat_path).parent / "CivTechTrees" / "BRITONS.json"
    out = json.loads(_patch_per_civ_techtree(game_json, civ_def, dat, SLOT, r))
    node = next((n for n in out["civ_techs_buildings"] if n.get("Node ID") == FORT_WALL), None)
    check("F2: the Fort Wall hangs under the Fortified Palisade Wall, needing Fort Walls",
          node is not None and node["Name"] == "Fort Wall" and node["Building upgraded from ID"] == FORT_PALISADE
          and node["Prerequisite IDs"][0] == done["fort_walls"]["tech"] and node["Age ID"] == 3, node)
    # The game's own nodes: tooltip = name + 100000 (Fortified Wall 5204 -> 105204);
    # +21000 gave none in game (qa_32).
    tnode = next((n for n in out["civ_techs_units"] if n.get("Node ID") == done["fort_walls"]["tech"]), {})
    pnode = next((n for n in out["civ_techs_buildings"] if n.get("Node ID") == FORT_PALISADE), {})
    check("F2 tooltips: name + 100000 on the walls and the tech, as the game's own nodes",
          node and node["Help String ID"] == w.language_dll_name + 100000
          and tnode.get("Help String ID") == t.language_dll_name + 100000
          and pnode.get("Help String ID") == U[FORT_PALISADE].language_dll_name + 100000,
          (node and node["Help String ID"], tnode.get("Help String ID"), pnode.get("Help String ID")))

_, _, r3 = build(buildings, [{"id": "fort_walls"}])
check("Fort Walls without Revetments: left out, with a warning", not r3.get("building_upgrades")
      and any("needs Revetments" in w for w in r3.get("warnings") or []), r3.get("warnings"))

print("\n=== City Walls in the tree (cards 239/400 until 2.8.0) ===")
from retired_cards import retire_cards                       # noqa: E402
civ = {"bonuses": [{"id": 400, "multiplier": 1}, {"id": 239, "multiplier": 1}, {"id": 1, "multiplier": 1}],
       "tree_version": TREE_VERSION, "tree": {"units": [83], "buildings": [155], "techs": [194]}}
retire_cards(civ)
check("cards 239 and 400 move into the tree as one City Walls upgrade, with its age, price and time",
      [e["id"] for e in civ["bonuses"]] == [1]
      and civ.get("building_upgrades") == [{"id": "city_walls", "age": 4, "cost": {"stone": 350}, "time": 50}],
      (civ["bonuses"], civ.get("building_upgrades")))
bare = {"bonuses": [{"id": 400, "multiplier": 1}]}
retire_cards(bare)
check("...a civ with no tree keeps the card, which builds it", [e["id"] for e in bare["bonuses"]] == [400])
dat, civ_def, r = build(buildings, [{"id": "city_walls"}])
cwu = next((b for b in r.get("building_upgrades") or [] if b["id"] == "city_walls"), None)
check("built", cwu is not None, r.get("warnings"))
if cwu:
    t = dat.techs[cwu["tech"]]
    fw = dat.techs[194]
    check("a tech of this civ's own at the University, on Fortified Wall's button, after it in the Imperial Age",
          t.civ == SLOT and [(rl.location_id, rl.button_id, rl.research_time) for rl in t.research_locations]
          == [(209, fw.research_locations[0].button_id, 50)] and tuple(t.required_techs[:2]) == (103, 194)
          and t.required_tech_count == 2, ([(rl.location_id, rl.button_id) for rl in t.research_locations], t.required_techs))
    check("350 stone", [(c.type, c.amount) for c in t.resource_costs if c.type >= 0] == [(2, 350)])
    cmds = {(c.type, int(c.a), int(c.b)) for c in dat.effects[t.effect_id].effect_commands}
    check("both wall tiers and all 16 gate pieces upgrade into the City ones (34)",
          len(cmds) == 34 and (3, 117, 370) in cmds and (3, 155, 370) in cmds and (3, 488, 1582) in cmds, len(cmds))
    U = dat.civs[SLOT].units
    check("this civ's City Wall is buildable from the Villager's wall slot, five angles, no damage stages",
          [(tl.unit_id, tl.button_id) for tl in U[370].creatable.train_locations][:1]
          == [(tl.unit_id, tl.button_id) for tl in U[155].creatable.train_locations][:1]
          and U[370].building.construction_graphic_id == U[155].building.construction_graphic_id
          and not U[370].damage_graphics)
    check("another civ's City Wall is the game's", not dat.civs[2].units[370].creatable.train_locations
          or dat.civs[2].units[370].creatable.train_locations[0].unit_id != 118)
    game_json = Path(dat_path).parent / "CivTechTrees" / "BRITONS.json"
    with contextlib.redirect_stdout(io.StringIO()):
        out = json.loads(_patch_per_civ_techtree(game_json, civ_def, dat, SLOT, r))
    node = next((n for n in out["civ_techs_buildings"] if n.get("Node ID") == 370), None)
    res = next((n for n in out["civ_techs_units"] if n.get("Node ID") == cwu["tech"]), None)
    check("F2: City Wall under the Fortified Wall, needing the tech; City Walls at the University",
          node is not None and node["Building upgraded from ID"] == 155 and node["Age ID"] == 4
          and node["Prerequisite IDs"][0] == cwu["tech"] and res is not None and res["Building ID"] == 209, (node, res))

print("\n=== all three, the F2 tree and the walls' own edits (qa_34) ===")
dat, civ_def, r = build(buildings, [{"id": "revetments"}, {"id": "fort_walls"}, {"id": "city_walls"}],
                        {"370": {"hp": 6000}, "2678": {"hp": 700}})
U = dat.civs[SLOT].units
check("built, all three", len(r.get("building_upgrades") or []) == 3, r.get("warnings"))
check("an edit on the City Wall and the Fort Wall wins over what the upgrade sets",
      U[370].hit_points == 6000 and U[2678].hit_points == 700, (U[370].hit_points, U[2678].hit_points))
strings = {e["sid"]: e for e in (r.get("bonus_results") or {}).get("extra_unit_strings") or []}
check("the City Wall has a name of our own with a build tooltip (the game has none: blank in F2)",
      U[370].language_dll_name in strings and "City Wall" in strings[U[370].language_dll_name]["help_text"]
      and strings[U[370].language_dll_name]["ext_sid"] == U[370].language_dll_name + 21000,
      strings.get(U[370].language_dll_name))
check("the City Gates take the Fortified Gate's tooltip", all(
    U[1579 + i].language_dll_help == U[g].language_dll_help
    for i, g in enumerate((63, 67, 80, 488, 85, 90, 92, 491, 660, 662, 664, 666, 668, 670, 672, 674))))
with contextlib.redirect_stdout(io.StringIO()):
    out = json.loads(_patch_per_civ_techtree(Path(dat_path).parent / "CivTechTrees" / "BRITONS.json",
                                             civ_def, dat, SLOT, r))
order = [n["Node ID"] for n in out["civ_techs_buildings"]]
walls = [i for i in order if i in (72, 792, 487, 117, 155, 370, 119, 2678)]
check("F2: City Wall in the stone walls' stack, then the Fortified Palisade Wall and Fort Wall in a column "
      "of their own (the game starts one when the age goes back)",
      walls == [72, 792, 487, 117, 155, 370, 119, 2678] and order.index(2678) + 1 == order.index(82), order)
node = next(n for n in out["civ_techs_buildings"] if n["Node ID"] == 370)
check("F2: the City Wall's tooltip is its own name + 100000",
      node["Name String ID"] == U[370].language_dll_name and node["Help String ID"] == U[370].language_dll_name + 100000)

print("\n=== custom bonus cards on the upgrades (#173) ===")
# The techs are made after the cards, so a card names a placeholder
# (added_lines.UPGRADE_CARD_TECHS) that the build swaps for the civ's own.
import custom_bonus as cb                                    # noqa: E402
from added_lines import UPGRADE_CARD_TECHS                   # noqa: E402
REV, FW = UPGRADE_CARD_TECHS["revetments"], UPGRADE_CARD_TECHS["fort_walls"]
cards = cb.normalize([
    {"targets": [{"type": "tech", "id": REV, "name": "Revetments"}],
     "effects": [{"attr": "tech_cost", "op": "add", "value": -100, "resource": "food"}]},
    {"targets": [{"type": "tech", "id": FW, "name": "Fort Walls"}], "effects": [{"attr": "free", "op": "set"}]},
])
check("the cards keep their placeholder targets", len(cards) == 2, cards)


def build_cards(ups):
    draft = to_draft({"format": FORMAT_KEY, "alias": "Wallers", "tree_version": TREE_VERSION, "architecture": 2,
                      "language": 0, "bonuses": [], "team_bonuses": [], "custom_bonuses": cards,
                      "unique_unit": {"km_idx": 11},
                      "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
                      "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
                      "tree": {"units": units, "buildings": buildings, "techs": techs}, "building_upgrades": ups})
    d = load_dat(str(dat_path))
    with contextlib.redirect_stdout(io.StringIO()):
        res, _ = apply_civ_with_overrides(d, _draft_to_civ_def(draft), SLOT, draft)
    tech_cmds = [(c.type, int(c.a), int(c.b), int(c.c), c.d) for e in d.effects if e
                 for c in e.effect_commands if c.type in (101, 103)]
    return d, res, tech_cmds


d4, r4, cmds4 = build_cards([{"id": "revetments"}, {"id": "fort_walls"}])
own = {x["id"]: x["tech"] for x in r4.get("building_upgrades") or []}
check("no placeholder reaches the game", not any(a in (REV, FW) for _, a, *_ in cmds4),
      [c for c in cmds4 if c[1] in (REV, FW)])
check("Revetments -100 food lands on the civ's own Revetments (150 food -> 50), and on nothing else",
      [c for c in cmds4 if c[1] == own.get("revetments")] == [(101, own.get("revetments"), 0, 1, -100.0)],
      [c for c in cmds4 if c[1] == own.get("revetments")])
check("Fort Walls free and instant on the civ's own Fort Walls",
      {(101, own.get("fort_walls"), r, 0, 0.0) for r in range(4)} | {(103, own.get("fort_walls"), -1, 0, 0.0)}
      <= set(cmds4), [c for c in cmds4 if c[1] == own.get("fort_walls")])
d5, r5, cmds5 = build_cards([{"id": "revetments"}])
check("without Fort Walls in the tree, its card's commands are dropped, with a warning",
      not any(a in (REV, FW) for _, a, *_ in cmds5)
      and any("Fort Walls" in w and "tree doesn't have it" in w for w in r5.get("warnings") or []),
      r5.get("warnings"))

print("\n=== a civ with no Palisade Walls ===")
_, _, r2 = build([b for b in buildings if b != PALISADE], [{"id": "revetments"}])
check("left out, with a warning", not r2.get("building_upgrades")
      and any("Fortified Palisade Wall" in w for w in r2.get("warnings") or []), r2.get("warnings"))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
