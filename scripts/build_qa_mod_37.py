#!/usr/bin/env python3
"""The 2.8.0 tree round (2026-12-12): buildings and ships into the tree.

  QA Fortress (over Britons, the Britons' tree)
    Donjon      in place of the Watch Tower, Guard Tower and Keep; on the Watch
                Tower's villager button (9); Arrowslits kept
    Feudal UUs  "Feudal, weaker": the Huskarl and the Keshik train at the Donjon
                in the Feudal Age with a third less HP, half the armour and
                37.5% less attack, given back in the Castle Age
    Krepost     beside the Castle: trains both unique units, and a line added
                there (the "Krepost Archer", from the Archer)
    Caravanserai  in the tree (was card 287)
    Builders    the Knight line builds Donjons, the Militia line Outposts, in
                their attack animations
    #201        the Huskarl heals nearby infantry 30 HP/min; the Castle UT gives
                it a 300 HP/min aura in that one's place (the card is the truth)

  QA Harbor (over Franks, the Franks' tree)
    Harbor      in the Dock's place from the start: the Dock's ships and techs
                there, its arrows with Fletching
    Ships       the Turtle Ship, Caravel and Thirisadai, and the Dromon beside
                the Cannon Galleon (page 2)
    Feitoria    in the tree (was card 68)

    venv/bin/python scripts/build_qa_mod_37.py [--verify]   # writes ignore/qa_37/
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

OUT = ROOT / "ignore" / "qa_37"
HUSKARL, KESHIK = 2, 32                                      # km indices
WATCH, GUARD, KEEP, KREPOST, DONJON, CARAVANSERAI, FEITORIA, HARBOR, DOCK, OUTPOST = \
    79, 234, 235, 1251, 1665, 1754, 1021, 1189, 45, 598
ARCHER, KNIGHT, MILITIA = 4, 38, 74
HEAL = {"stat": "regen", "value": 30, "affects": "infantry", "range": 6}
UUG = {"type": "group", "id": "unique_unit", "name": "Unique unit", "kind": "unit"}
HEAL_UT = {"mode": "custom", "name": "Field Surgeons", "description": "Unique unit heals nearby infantry 300 HP/min",
           "cost": {"food": 100, "wood": 0, "stone": 0, "gold": 100}, "time": 10, "effects": [],
           "custom_bonuses": [{"targets": [UUG], "effects": [{"attr": "aura", "op": "add", "value": 300,
                                                              "stat": "regen", "affects": "infantry", "range": 6}]}]}
SHIPS = (831, 832, 1004, 1006, 1750, 1795, 420, 691)


def civs() -> list:
    britons = tree_from("BRITONS.json")
    britons["buildings"] = sorted((set(britons["buildings"]) - {WATCH, GUARD, KEEP}) | {KREPOST, DONJON, CARAVANSERAI})
    britons["techs"] = [t for t in britons["techs"] if t not in (140, 63)]
    britons["units"] = sorted(set(britons["units"]) | {KNIGHT, 283, 569, MILITIA})
    franks = tree_from("FRANKS.json")
    franks["buildings"] = sorted(set(franks["buildings"]) | {HARBOR, FEITORIA} - {DOCK})
    franks["units"] = sorted(set(franks["units"]) | set(SHIPS))
    return [
        ("britons", civ(
            "QA Fortress", "Fortress",
            share_description="Test: the Donjon for the towers, unique units there in the Feudal Age (weaker), "
                              "the Krepost with a line of its own, the Caravanserai, soldiers who build.",
            tree_version=TREE_VERSION, architecture=1, bonuses=B(),
            castle_ut=HEAL_UT, imperial_ut=preset(0, "imperial"),
            unique_unit={"km_idx": HUSKARL, "name": "", "description": "", "advanced_flags": {"aura": HEAL}},
            second_uu={"km_idx": KESHIK, "name": "", "description": ""},
            donjon_uu="feudal_weaker",
            tree=britons,
            unit_edits={str(KNIGHT): {"builds": DONJON}, str(MILITIA): {"builds": OUTPOST}},
            added_lines=[{"id": 1, "building": KREPOST, "base": ARCHER,
                          "tiers": [{"age": 3, "name": "Krepost Archer"}]}],
        )),
        ("franks", civ(
            "QA Harbor", "Harbor",
            share_description="Test: the Harbor for the Dock, the Turtle Ship, Caravel and Thirisadai, "
                              "the Dromon beside the Cannon Galleon, the Feitoria.",
            tree_version=TREE_VERSION, architecture=2, bonuses=B(),
            castle_ut=preset(2, "castle"), imperial_ut=preset(0, "imperial"),
            unique_unit={"km_idx": HUSKARL, "name": "", "description": ""},
            tree=franks,
        )),
    ]


def verify(dat_path: Path, qa: list) -> int:
    from civ_overrides import apply_civ_with_overrides
    from wizard_build import _draft_to_civ_def
    from civ_schema import to_draft
    bad = 0

    def ok(label, cond, extra=""):
        nonlocal bad
        print(f"  {'ok  ' if cond else 'FAIL'} {label}" + ("" if cond else f"  {extra}"))
        bad += not cond

    slots = {"britons": 1, "franks": 2}
    for replace, c in qa:
        dat = load_dat(str(dat_path))
        n = len(dat.techs)
        draft = to_draft(json.loads(json.dumps(c)))
        with contextlib.redirect_stdout(io.StringIO()):
            r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), slots[replace], draft)
        slot = slots[replace]
        U = dat.civs[slot].units
        off = {int(x.d) for x in dat.effects[dat.civs[slot].tech_tree_id].effect_commands if x.type == 102}
        mine = [dat.techs[i] for i in range(n, len(dat.techs)) if dat.techs[i].civ == slot]
        print(f"\n{c['alias']}")
        for w in r.get("warnings") or []:
            print(f"       warning: {w}")
        if c["alias"] == "QA Fortress":
            vil = [tl.button_id for tl in U[DONJON].creatable.train_locations if tl.unit_id == 118]
            ok("the Donjon on villager button 9", vil == [9], vil)
            ok("no Watch Tower, Guard Tower or Keep", {127, 140, 63} <= off, sorted({127, 140, 63} - off))
            uu, uu2 = r.get("uu_id"), (r.get("second_uu") or {}).get("unit_id")
            for u in (uu, uu2):
                locs = {tl.unit_id for tl in U[u].creatable.train_locations} if u is not None else set()
                ok(f"unit {u} at the Castle, Krepost and Donjon", {82, KREPOST, DONJON} <= locs, locs)
            ok("Feudal techs at the Donjon for both", sum(t.name.startswith("EF Donjon") and 101 in t.required_techs
                                                         for t in mine) == 2, [t.name for t in mine])
            ok("...and their Castle Age give-backs", sum(t.name.startswith("EF Donjon") and 102 in t.required_techs
                                                        for t in mine) == 2)
            line = next((ln for ln in r.get("added_lines") or [] if ln["building"] == KREPOST), None)
            ok("the Krepost Archer at the Krepost", line is not None and any(
                tl.unit_id == KREPOST for tl in U[line["units"][0]].creatable.train_locations))
            ok("Knights build Donjons", all(U[u].nothing == DONJON and U[u].trait & 4 for u in (KNIGHT, 283, 569)))
            ok("Militia build Outposts", all(U[u].nothing == OUTPOST for u in (MILITIA, 75, 77, 473, 567)))
            hus = {t.work_value_1: t.enabled for t in U[uu].bird.tasks if t.action_type == 155}
            res = dat.civs[slot].resources
            ok("#201: the Huskarl's 30 heal on at the start, the UT's 300 waiting",
               hus.get(30.0, -1) >= 0 and hus.get(300.0, -1) >= 0 and res[hus[30.0]] == 1 and res[hus[300.0]] == 0
               and int(U[uu].type_50.break_off_combat) & 96 == 32, hus)
            ok("the Caravanserai's make-avail (card 287) is the civ's own", any("Caravanserai" in t.name for t in mine),
               [t.name for t in mine])
        else:
            ok("the Harbor tech", any(t.name == "EF Harbor replaces Dock" for t in mine), [t.name for t in mine])
            ok("the Feitoria's make-avail (card 68) is the civ's own", any("Feitoria" in t.name for t in mine))
            from civ_appender import _civ_present_units
            have = _civ_present_units(_draft_to_civ_def(draft), dat, slot)
            ok("the Cannon Galleon, Dromon, Turtle Ship, Caravel and Thirisadai",
               {420, 1795, 831, 1004, 1750} <= set(have), sorted({420, 1795, 831, 1004, 1750} - set(have)))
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
    cfg.write_text(json.dumps({"mod_name": "QA 3.7", "prefix": "qa_37", "civs": entries}, indent=2),
                   encoding="utf-8")
    build_all.build_mod(cfg, Path(dat_path), OUT / "qa_37.zip")
    print(f"\nWrote {OUT / 'qa_37.zip'}.")


if __name__ == "__main__":
    main()
