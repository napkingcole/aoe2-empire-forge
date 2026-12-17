#!/usr/bin/env python3
"""The 2026-12-16 issues round: one civ, QA Pane (over Britons, the Britons' tree).

  #202  the unique unit edited in the tree's own pane: the Huskarl as "Raider",
        77 HP and 9 s at the Castle, 30 food + 70 gold, in the Champion's look;
        its Elite 99 HP, +50% vs injured, in the Long Swordsman's look; the
        Elite upgrade 300 food + 200 gold, 20 s
  #203  the Champi line's upgrades free and instant (Runner, Warrior, Elite)
  #204  a Champi Runner in the Man-at-Arms' look builds in its attack; the
        Champi Warrior in the Serjeant's look builds in the Serjeant's
  #207  an added line that builds: "Builder Knight" at the Stable puts up
        Outposts, its second tier too
  #206  attack delay, three ways (frame_delay, attribute 41):
          Cavalry Archers  the Castle UT "Quick Draw": the card's -70%, the
                           reporter's command shape (EC_MULTIPLY class 36, x0.3; they had x0.6)
          Archers          a trigger SETs it to 5 frames (from 15), Flag C
          Crossbowmen      0.12 s written into the unit's data (qa_31: works)
  #208  bonus damage against buildings, two cards: Archers (and up) +5 flat vs
        Standard Buildings, a class they have none of (1 a hit on a House -> 5);
        Battering Rams +50% vs All Buildings (150 -> 225: 152 a hit on a
        Barracks -> 227)

    venv/bin/python scripts/build_qa_mod_38.py [--verify]   # writes ignore/qa_38/
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_all                                            # noqa: E402
from build_qa_mod_branch import B, civ, preset, tree_from   # noqa: E402
from dat_reader import find_game_dat, load_dat              # noqa: E402
from retired_cards import TREE_VERSION                      # noqa: E402

OUT = ROOT / "ignore" / "qa_38"
HUSKARL = 2                                                  # km index
CHAMPI_SCOUT, CHAMPI_RUNNER, CHAMPI_WARRIOR, E_CHAMPI = 2550, 2588, 2552, 2554
CHAMPI_TECHS = (1402, 1351, 1352)
MAA, LONGSWORD, CHAMPION, SERJEANT, OUTPOST, KNIGHT = 75, 77, 567, 1658, 598, 38
CAV_ARCHER, CROSSBOW, ARCHER, RAM = 39, 24, 4, 1258
BLDG_CARDS = [{"targets": [{"type": "unit", "id": ARCHER, "name": "Archer", "kind": "unit", "scope": "up"}],
               "effects": [{"attr": "bonus_damage", "op": "add", "value": 5, "class": 21}]},
              {"targets": [{"type": "unit", "id": RAM, "name": "Battering Ram", "kind": "unit", "scope": "up"}],
               "effects": [{"attr": "bonus_damage", "op": "mul", "value": 50, "class": 11}]}]
FREE = {"cost": {"food": 0, "wood": 0, "stone": 0, "gold": 0}, "time": 0}
QUICK_DRAW = {"mode": "custom", "name": "Quick Draw", "description": "Cavalry archers: -70% attack delay",
              "cost": {"food": 100, "wood": 0, "stone": 0, "gold": 100}, "time": 10, "effects": [],
              "custom_bonuses": [{"targets": [{"type": "group", "id": "cavalry_archers"}],
                                  "effects": [{"attr": "attack_delay", "op": "mul", "value": -70}]}]}


def civs() -> list:
    t = tree_from("BRITONS.json")
    t["units"] = sorted(set(t["units"]) | {CHAMPI_SCOUT, CHAMPI_RUNNER, CHAMPI_WARRIOR, E_CHAMPI,
                                           KNIGHT, 283, CAV_ARCHER, 474, CROSSBOW})
    return [("britons", civ(
        "QA Pane", "Pane",
        share_description="Test: the unique unit in the tree's pane, free Champi upgrades, looks that build, "
                          "an added line that builds, attack delay three ways.",
        tree_version=TREE_VERSION, architecture=1, bonuses=B(), custom_bonuses=BLDG_CARDS,
        castle_ut=QUICK_DRAW, imperial_ut=preset(0, "imperial"),
        unique_unit={"km_idx": HUSKARL, "name": "Raider", "description": "", "appearance": CHAMPION,
                     "edits": {"base": {"hp": 77, "train": 9,
                                        "cost": {"food": 30, "wood": 0, "stone": 0, "gold": 70}},
                               "elite": {"hp": 99, "injured_bonus": 50, "appearance": LONGSWORD}},
                     "elite_upgrade": {"cost": {"food": 300, "wood": 0, "stone": 0, "gold": 200}, "time": 20}},
        tree=t,
        tech_edits={str(tid): FREE for tid in CHAMPI_TECHS},
        unit_edits={str(CHAMPI_RUNNER): {"appearance": MAA}, str(CHAMPI_WARRIOR): {"appearance": SERJEANT},
                    str(CROSSBOW): {"attack_delay": 0.12}},
        added_lines=[{"id": 1, "building": 101, "base": KNIGHT,
                      "tiers": [{"age": 3, "name": "Builder Knight", "edits": {"builds": OUTPOST}}, {"age": 4}]}],
    ))]


def verify(dat_path: Path, qa: list) -> int:
    from civ_overrides import apply_civ_with_overrides, read_unit_stats
    from wizard_build import _draft_to_civ_def
    from civ_schema import to_draft
    bad = 0

    def ok(label, cond, extra=""):
        nonlocal bad
        print(f"  {'ok  ' if cond else 'FAIL'} {label}" + ("" if cond else f"  {extra}"))
        bad += not cond

    for replace, c in qa:
        dat = load_dat(str(dat_path))
        n = len(dat.techs)
        draft = to_draft(json.loads(json.dumps(c)))
        with contextlib.redirect_stdout(io.StringIO()):
            r, uu = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), 1, draft)
        U, G = dat.civs[1].units, dat.civs[0].units
        mine = [dat.techs[i] for i in range(n, len(dat.techs)) if dat.techs[i].civ == 1]
        print(f"\n{c['alias']}")
        for w in r.get("warnings") or []:
            print(f"       warning: {w}")
        b, e = uu["unit_id"], uu["elite_id"]
        art = lambda u: (u.standing_graphic, u.type_50.attack_graphic)              # noqa: E731
        ok("#202 base: 77 HP, 9 s, 30 food 70 gold, the Champion's look",
           U[b].hit_points == 77 and all(tl.train_time == 9 for tl in U[b].creatable.train_locations)
           and art(U[b]) == art(G[CHAMPION]), (U[b].hit_points, art(U[b])))
        ok("#202 Elite: 99 HP, the base's cost and time, +50% vs injured, the Long Swordsman's look",
           U[e].hit_points == 99 and read_unit_stats(U[e], dat.graphics).get("injured_bonus") == 50
           and art(U[e]) == art(G[LONGSWORD]) and all(tl.train_time == 9 for tl in U[e].creatable.train_locations))
        et = next((t for t in dat.techs if t.civ == 1 and t.effect_id >= 0 and any(
            x.type == 3 and int(x.b) == e for x in dat.effects[t.effect_id].effect_commands)), None)
        ok("#202 the Elite upgrade: 300 food 200 gold, 20 s", et is not None and sorted(
            (rc.type, rc.amount) for rc in et.resource_costs if rc.amount > 0) == [(0, 300), (3, 200)]
            and any(rl.research_time == 20 for rl in et.research_locations),
           et and [(rc.type, rc.amount) for rc in et.resource_costs])
        ghost = [x for t in mine if t.name == "Tech tree edits" for x in dat.effects[t.effect_id].effect_commands]
        # The techs the civ researches: page 2 makes private copies (round 1
        # checked the game's ids, which the civ no longer uses, and passed).
        gc = [(x.type, int(x.a), int(x.b), int(x.c), x.d) for x in ghost]
        researched = [i for i in range(n, len(dat.techs)) if dat.techs[i].civ == 1 and any(
            (dat.techs[i].name, dat.techs[i].language_dll_name) == (dat.techs[t].name, dat.techs[t].language_dll_name)
            for t in CHAMPI_TECHS)]
        ok("#203 the Champi upgrades the civ researches (its page-2 copies) set to 0 cost and 0 s",
           len(researched) == 3 and all((101, tid, res, 0, 0.0) in gc and (103, tid, -1, 0, 0.0) in gc
                                         for tid in researched for res in (0, 3)), (researched, gc))
        ext = {x["sid"]: x for x in r.get("bonus_results", {}).get("extra_tech_strings", [])}
        tip = ext.get(et.language_dll_name, {}).get("hover", "") if et is not None else ""
        ok("#202 the Elite upgrade's hover is its own: 'Upgrade to Elite Raider (<cost>)'",
           tip.startswith("Upgrade to <b>Elite Raider<b> (<cost>)")
           and et.language_dll_name != U[e].language_dll_name, tip)
        build = lambda u: {t.working_graphic_id for t in u.bird.tasks if t.action_type in (101, 106)}   # noqa: E731
        ok("#204 the Champi Runner builds in the Man-at-Arms' attack",
           build(U[CHAMPI_RUNNER]) == {G[MAA].type_50.attack_graphic}, build(U[CHAMPI_RUNNER]))
        ok("#204 the Champi Warrior builds in the Serjeant's build animation",
           build(U[CHAMPI_WARRIOR]) == build(G[SERJEANT]), build(U[CHAMPI_WARRIOR]))
        line = next((ln for ln in r.get("added_lines") or [] if ln["building"] == 101), None)
        ok("#207 Builder Knight, both tiers, build Outposts",
           line is not None and all(U[i].nothing == OUTPOST for i in line["units"]), line)
        ut = [x for t in mine if t.name.endswith("Castle UT") for x in dat.effects[t.effect_id].effect_commands]
        ok("#206 Quick Draw: x0.3 on attribute 41 for class 36, the reporter's command",
           [(x.type, int(x.a), int(x.b), int(x.c), round(x.d, 3)) for x in ut if int(x.c) == 41] == [(5, -1, 36, 41, 0.3)],
           [(x.type, int(x.a), int(x.b), int(x.c), x.d) for x in ut])
        ok("#206 Crossbowmen: 0.12 s in the data", abs(read_unit_stats(U[CROSSBOW], dat.graphics)["attack_delay"] - 0.12) < 0.03,
           read_unit_stats(U[CROSSBOW], dat.graphics).get("attack_delay"))
        cmds = {(x.type, int(x.a), int(x.b), int(x.c), x.d) for t in mine
                for x in dat.effects[t.effect_id].effect_commands}
        ok("#208 Archer and up: +5 vs Standard Buildings (EC_ADD 21*256+5)",
           {(4, u, -1, 9, 21 * 256 + 5.0) for u in (ARCHER, CROSSBOW)} <= cmds,
           sorted(c for c in cmds if c[3] == 9))
        ok("#208 Battering Ram and up: +50% vs All Buildings (EC_MULTIPLY 11*256+150)",
           {(5, u, -1, 9, 11 * 256 + 150.0) for u in (RAM, 35, 422, 548)} <= cmds,
           sorted(c for c in cmds if c[3] == 9))
        print(f"       frames: Cavalry Archer {U[CAV_ARCHER].type_50.frame_delay}, Archer {U[4].type_50.frame_delay}, "
              f"Crossbowman {U[CROSSBOW].type_50.frame_delay}")
    return bad


def main() -> None:
    dat_path = find_game_dat()
    if dat_path is None:
        sys.exit("No game DAT found.")
    qa = civs()
    if "--verify" in sys.argv:
        sys.exit(1 if verify(Path(dat_path), qa) else 0)
    OUT.mkdir(parents=True, exist_ok=True)
    entries = []
    for replace, c in qa:
        f = OUT / f"{c['alias'].replace(' ', '_')}.civbuilder.json"
        f.write_text(json.dumps(c, indent=2) + "\n", encoding="utf-8")
        entries.append({"json": str(f), "replace": replace})
    cfg = OUT / "qa_mod_config.json"
    cfg.write_text(json.dumps({"mod_name": "QA 3.8", "prefix": "qa_38", "civs": entries}, indent=2),
                   encoding="utf-8")
    build_all.build_mod(cfg, Path(dat_path), OUT / "qa_38.zip")
    print(f"\nWrote {OUT / 'qa_38.zip'}.")


if __name__ == "__main__":
    main()
