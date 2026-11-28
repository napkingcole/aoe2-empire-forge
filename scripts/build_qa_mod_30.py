#!/usr/bin/env python3
"""Test mod for feature/tier-units (after qa_29): everything since 2.8.0-preview.2.
Special abilities are set high, so they're easy to see (the user, 2026-11-26).

  QA Venom (over Britons): on-hit effects, reflection, range, charge, the
  starting unit.
    UU        Longbowman: each hit bleeds 100 over 10 s (trait, #133)
    2nd UU    Huskarl: each hit slows 75% for 15 s (trait, #133)
    Cards     Archer line: each hit poisons 100 over 10 s (#133)
              Militia line: each hit slows 75% for 15 s (#133)
              Infantry reflect 50% of melee damage (#138)
    Tree      Skirmisher minimum range 4 (#135)
              Knight: charge attack 20, +0.5/s (#137), named "Outrider",
              300 HP, 8 line of sight — and the starting unit (#134)

  QA Lines (over Franks): added lines and names.
    UU        Ahosi (a from-scratch unique unit; its strings, #147)
    Hero      Leonidas (a Chronicles hero's name, #151)
    Lines     Barracks: Norse Warrior (Feudal) -> Berserk (Castle) -> Elite
              Berserk (Imperial), each tier its own unit (493da34)
              Archery Range: the Achaemenids' Archer line as a line (#145)
              Monastery: "Abbot" after the Monk, Orthodox skin, 150 HP (#139)
              Siege Workshop: "Royal Chariot" after the War Chariot, 400 HP (#143)
    Tree      the War Chariot (regional, from the tree)

  QA Walls (over Goths): buildings, gates, mercenaries.
    Civ bonus 400 City Walls (#152)
    Upgrade   Revetments at the Town Center, Feudal (#141)
    UU        Gbeto "Warlord" in the Chakram Thrower's look, with Cuman
              Mercenaries as the Imperial UT (#142)
    Cards     Gunpowder +100% HP once Chemistry is researched (#144)
              Camel Rider line +1 blast radius (#140: spares trees and mines)
    Tree      Spearman needs Loom (#144); Camel Rider added
              Siege Workshop from Feudal, listed as a civ bonus; Monastery
              from Feudal, NOT listed (#149)

    venv/bin/python scripts/build_qa_mod_30.py   # writes ignore/qa_30/
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_all                                            # noqa: E402
from build_qa_mod_branch import B, civ, preset, tree_from   # noqa: E402
from dat_reader import find_game_dat                        # noqa: E402
from retired_cards import TREE_VERSION                      # noqa: E402

OUT = ROOT / "ignore" / "qa_30"
LONGBOW, HUSKARL, AHOSI, GBETO = 0, 2, 69, 25               # km indices
ARCHER, XBOW, ARBALESTER, SKIRM, MILITIA, SPEAR, KNIGHT, CAMEL = 4, 24, 492, 7, 74, 93, 38, 329
MONK, NORSE, BERSERK, E_BERSERK, FOCUS = 125, 361, 692, 694, 1962
LEONIDAS, CHAKRAM = 2316, 1741
BARRACKS, RANGE, MONASTERY, WORKSHOP = 12, 87, 104, 49
LOOM, CHEMISTRY = 22, 47
CUMAN_MERCENARIES = 9                                        # the Imperial UT entry


def tree(*extra_units):
    t = tree_from("SPANISH.json")
    t["units"] += [u for u in extra_units if u not in t["units"]]
    return t


def card(cid, targets, effects, when=None):
    c = {"id": cid, "targets": targets, "effects": effects}
    if when is not None:
        c["when"] = when
    return c


def unit(uid, name):
    return {"type": "unit", "id": uid, "kind": "unit", "name": name}


def group(gid):
    return {"type": "group", "id": gid}


QA = [
    ("britons", civ(
        "QA Venom", "Venom",
        share_description="Test: bleed, poison and slow on hit, melee reflection, minimum range, a charging Knight to start with.",
        tree_version=TREE_VERSION,
        unique_unit={"km_idx": LONGBOW, "name": "", "description": "",
                     "advanced_flags": {"dot_damage": 100, "dot_secs": 10, "dot_kind": "bleed"}},
        second_uu={"km_idx": HUSKARL, "name": "", "description": "",
                   "advanced_flags": {"slow_pct": 75, "slow_secs": 15}},
        bonuses=B(),
        castle_ut=preset(2, "castle"), imperial_ut=preset(0, "imperial"),
        tree=tree(),
        starting_scout=KNIGHT,
        unit_edits={str(SKIRM): {"min_range": 4},
                    str(KNIGHT): {"name": "Outrider", "hp": 300, "los": 8, "charge_pool": 20, "charge_rate": 0.5}},
        custom_bonuses=[
            card("qa-poison", [unit(ARCHER, "Archer")],
                 [{"attr": "dot", "op": "add", "value": 100, "secs": 10, "kind": "poison"}]),
            card("qa-slow", [unit(MILITIA, "Militia")], [{"attr": "slow", "op": "add", "value": 75, "secs": 15}]),
            card("qa-reflect", [group("infantry")], [{"attr": "reflect", "op": "add", "value": 50}]),
        ],
    )),
    ("franks", civ(
        "QA Lines", "Lines",
        share_description="Test: a line of three different units, a Chronicles line, a Monk line, a War Chariot upgrade, names.",
        tree_version=TREE_VERSION,
        unique_unit={"km_idx": AHOSI, "name": "", "description": ""},
        # The wizard fills the name in from the catalog when a hero is picked.
        hero_unit={"base_unit_id": LEONIDAS, "name": "Leonidas", "description": "", "overrides": {}, "flags": {}},
        bonuses=B(),
        castle_ut=preset(2, "castle"), imperial_ut=preset(0, "imperial"),
        tree=tree(FOCUS),
        added_lines=[
            {"id": 1, "building": BARRACKS, "base": NORSE,
             "tiers": [{"age": 2}, {"age": 3, "base": BERSERK}, {"age": 4, "base": E_BERSERK}]},
            # As a player builds it: each tier picks the next unit, worn in the
            # Achaemenids' version (Bowman, Laminated Bowman, Recurve Bowman).
            {"id": 2, "building": RANGE, "base": ARCHER, "skin": "Achaemenids",
             "tiers": [{"age": 2}, {"age": 3, "base": XBOW}, {"age": 4, "base": ARBALESTER}]},
            {"id": 3, "building": MONASTERY, "base": MONK, "from": MONK,
             "tiers": [{"age": 4, "name": "Abbot", "monk_skin": 7, "edits": {"hp": 150}}]},
            {"id": 4, "building": WORKSHOP, "base": FOCUS, "from": FOCUS,
             "tiers": [{"age": 4, "name": "Royal Chariot", "edits": {"hp": 400}}]},
        ],
    )),
    ("goths", civ(
        "QA Walls", "Walls",
        share_description="Test: City Walls, Revetments, Cuman Mercenaries, tech-gated card and unit, blast that spares trees, age moves.",
        tree_version=TREE_VERSION,
        unique_unit={"km_idx": GBETO, "name": "Warlord", "description": "", "appearance": CHAKRAM},
        bonuses=B(400),
        castle_ut=preset(2, "castle"), imperial_ut=preset(CUMAN_MERCENARIES, "imperial"),
        tree=tree(CAMEL),
        building_upgrades=[{"id": "revetments", "age": 2}],
        unit_edits={str(SPEAR): {"needs": LOOM},
                    str(WORKSHOP): {"age": 2},
                    str(MONASTERY): {"age": 2, "show_bonus": False}},
        custom_bonuses=[
            card("qa-chem", [group("gunpowder")], [{"attr": "hp", "op": "mul", "value": 100}],
                 when={"tech": CHEMISTRY, "tech_name": "Chemistry"}),
            card("qa-camel-blast", [unit(CAMEL, "Camel Rider")], [{"attr": "blast_radius", "op": "add", "value": 1}]),
        ],
    )),
]


def main() -> None:
    dat_path = find_game_dat()
    if dat_path is None:
        sys.exit("No game DAT found.")
    OUT.mkdir(parents=True, exist_ok=True)
    entries = []
    for replace, c in QA:
        f = OUT / f"{c['alias'].replace(' ', '_')}.civbuilder.json"
        f.write_text(json.dumps(c, indent=2) + "\n", encoding="utf-8")
        entries.append({"json": str(f), "replace": replace})
    cfg = OUT / "qa_mod_config.json"
    cfg.write_text(json.dumps({"mod_name": "QA 3.0", "prefix": "qa_30", "civs": entries}, indent=2),
                   encoding="utf-8")
    build_all.build_mod(cfg, Path(dat_path), OUT / "qa_30.zip")
    print(f"\nWrote {OUT / 'qa_30.zip'}.")


if __name__ == "__main__":
    main()
