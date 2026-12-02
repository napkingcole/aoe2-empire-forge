#!/usr/bin/env python3
"""Follow-up to qa_32: the same two civs, rebuilt with its fixes — drop-off
through dropsites.json, circular auras, Fort Walls on Revetments' button, F2
tooltips for the wall upgrades — plus the checks it couldn't do: the
Arbalester's look (the Crossbowman line is added to the tree) and both dodge
kinds (Knight melee, 3 stored; Cavalier ranged, 3 stored).

  QA Herders (over Britons, Western European; compare the Celts)
    Walls         Revetments (Feudal) then Fort Walls (Castle, 200F 150W) at the Town Center
    Pastures      the Pasture instead of the Farm, the Khitans' farm upgrades
    No drop-off   gold miners and lumberjacks (#164)
    Drop-off      stone at the Castle, food at the Market (#165)
    Looks         Chronicles villagers, the Japanese King and Trade Cart (#157);
                  Japanese Trade Cog, Chronicles Fishing Ship (#157)

  QA Auras (over Franks, Mediterranean; compare the Byzantines)
    Huskarl       Aura trait: +2 attack to your infantry within 6 (#167); +10 HP per age (#160)
    Knight        enemy military within 6: -3 attack (#170); holds 3 dodges (#158)
    Castle        enemy military within 10: -3 pierce armour (#170)
    Archers       -50% attack delay, civ bonus (#148)
    Scout         +1 attack, +10 HP per age (#160); "Outrider" line at the Stable,
                  +1 pierce armour per age
    Arbalester    wears the Athenians' Hand Cannoneer, the Gastraphetoros (#159)
    Hand Cann.    a second line at the Archery Range, "Bombardier", waiting on Chemistry (#161)
    Ships         Trade Cog and Transport Ship in Mediterranean dress (8610049)

    venv/bin/python scripts/build_qa_mod_32.py   # writes ignore/qa_33/
"""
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

OUT = ROOT / "ignore" / "qa_33"
HUSKARL = 2                                                  # km index
FARM, PASTURE = 50, 1889
FARM_TECHS, PASTURE_TECHS = (14, 13, 12), (1014, 1013, 1012)
CASTLE, MARKET, STABLE, RANGE = 82, 84, 101, 87
KNIGHT, SCOUT, ARBALESTER, HAND_CANNONEER, CHEMISTRY = 38, 448, 492, 5, 47
CROSSBOW, CAVALIER = 24, 283
CROSSBOW_TECH, ARBALESTER_TECH = 100, 237
TRADE_COG, FISHING_SHIP = 17, 13


def tree(*extra_units):
    t = tree_from("SPANISH.json")
    t["units"] += [u for u in extra_units if u not in t["units"]]
    return t


def enemy_aura(target, stat, value, rng):
    return {"targets": [target],
            "effects": [{"attr": "aura", "op": "add", "who": "enemy", "stat": stat, "value": value,
                         "affects": "military", "range": rng}]}


def main() -> None:
    dat_path = find_game_dat()
    if dat_path is None:
        sys.exit("No game DAT found.")
    names = [c.name for c in load_dat(str(dat_path)).civs]
    ach, jap = names.index("Achaemenids"), names.index("Japanese")

    herders_tree = tree(HAND_CANNONEER)
    herders_tree["buildings"] = [b for b in herders_tree["buildings"] if b != FARM] + [PASTURE]
    herders_tree["techs"] = [dict(zip(FARM_TECHS, PASTURE_TECHS)).get(t, t) for t in herders_tree["techs"]]

    qa = [
        ("britons", civ(
            "QA Herders", "Herders",
            share_description="Test: Fort Walls, Pastures, miners and lumberjacks without drop-off, "
                              "stone at the Castle and food at the Market, Chronicles villagers.",
            tree_version=TREE_VERSION, architecture=2, bonuses=B(),
            castle_ut=preset(2, "castle"), imperial_ut=preset(0, "imperial"),
            unique_unit={"km_idx": HUSKARL, "name": "", "description": ""},
            tree=herders_tree,
            building_upgrades=[{"id": "revetments"}, {"id": "fort_walls"}],
            custom_bonuses=[{"targets": [{"type": "job", "id": "gold_miner"}, {"type": "job", "id": "lumberjack"}],
                             "effects": [{"attr": "no_drop_off", "op": "set"}]}],
            unit_edits={str(CASTLE): {"drop_off": ["stone"]}, str(MARKET): {"drop_off": ["food"]},
                        str(TRADE_COG): {"skin": "Japanese"}, str(FISHING_SHIP): {"skin": "Achaemenids"}},
            villager_skin=ach, king_skin=jap, trade_cart_skin=jap,
        )),
        ("franks", civ(
            "QA Auras", "Auras",
            share_description="Test: Huskarls lift nearby infantry; Knights and Castles weaken enemies; "
                              "quick archers; Scouts and Huskarls grow each age.",
            tree_version=TREE_VERSION, architecture=6, bonuses=B(),
            castle_ut=preset(2, "castle"), imperial_ut=preset(0, "imperial"),
            unique_unit={"km_idx": HUSKARL, "name": "", "description": "",
                         "advanced_flags": {"aura": {"stat": "attack", "value": 2, "affects": "infantry", "range": 6},
                                            "age_gains": {"hp": 10}}},
            tree={**tree(HAND_CANNONEER, CROSSBOW, ARBALESTER),
                  "techs": tree()["techs"] + [CROSSBOW_TECH, ARBALESTER_TECH]},
            custom_bonuses=[
                enemy_aura({"type": "unit", "id": KNIGHT, "kind": "unit", "name": "Knight"}, "attack", 3, 6),
                enemy_aura({"type": "unit", "id": CASTLE, "kind": "building", "name": "Castle"}, "pierce_armor", 3, 10),
                {"targets": [{"type": "group", "id": "archers"}],
                 "effects": [{"attr": "attack_delay", "op": "mul", "value": -50}]},
            ],
            unit_edits={str(SCOUT): {"age_gains": {"attack": 1, "hp": 10}},
                        str(KNIGHT): {"defense_charge": "melee", "defense_stored": 3},
                        str(CAVALIER): {"defense_charge": "ranged", "defense_stored": 3},
                        str(ARBALESTER): {"appearance": HAND_CANNONEER, "appearance_civ": "Athenians"}},
            added_lines=[
                {"id": 1, "building": STABLE, "base": SCOUT,
                 "tiers": [{"age": 2, "name": "Outrider", "edits": {"age_gains": {"pierce": 1}}}]},
                {"id": 2, "building": RANGE, "base": HAND_CANNONEER,
                 "tiers": [{"age": 3, "name": "Bombardier", "edits": {"needs": CHEMISTRY}}]},
            ],
        )),
    ]

    OUT.mkdir(parents=True, exist_ok=True)
    entries = []
    for replace, c in qa:
        f = OUT / f"{c['alias'].replace(' ', '_')}.civbuilder.json"
        f.write_text(json.dumps(c, indent=2) + "\n", encoding="utf-8")
        entries.append({"json": str(f), "replace": replace})
    cfg = OUT / "qa_mod_config.json"
    cfg.write_text(json.dumps({"mod_name": "QA 3.3", "prefix": "qa_33", "civs": entries}, indent=2),
                   encoding="utf-8")
    build_all.build_mod(cfg, Path(dat_path), OUT / "qa_33.zip")
    print(f"\nWrote {OUT / 'qa_33.zip'}.")


if __name__ == "__main__":
    main()
