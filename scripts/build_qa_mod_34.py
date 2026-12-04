#!/usr/bin/env python3
"""The 2.8.0-preview.5 test round: the bug fixes and the four tree changes on
fix/standard-graphics-art.

  QA Walls (over Britons, Western European; compare the Celts)
    Walls         Revetments, Fort Walls and City Walls (Imperial, University) from the tree;
                  new City Walls and Gates at every angle, no damage stages (#152)
    Cards         Revetments free and instant; Fort Walls researched twice as fast (25 s);
                  City Walls -100 stone (250) (#173)
    Wonder        +50 population and +50 population limit, no wood, one at a time (#172)
    Church        the Fortified Church in the Monastery's place, from the tree (#171)
    Reflect       the Militia line reflects 25% of melee damage (the "%" label, 231c00f)

  QA Hippeus (over Franks, Mediterranean; compare the Byzantines)
    Hippeus       the unique unit, with a card: villagers within 6 regenerate
                  +30 HP a minute (#174: it healed the Hippeus instead)

    venv/bin/python scripts/build_qa_mod_34.py   # writes ignore/qa_34/
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_all                                            # noqa: E402
from added_lines import UPGRADE_CARD_TECHS                  # noqa: E402
from build_qa_mod_branch import B, civ, preset, tree_from   # noqa: E402
from dat_reader import find_game_dat                        # noqa: E402
from retired_cards import TREE_VERSION                      # noqa: E402

OUT = ROOT / "ignore" / "qa_34"
HUSKARL, HIPPEUS = 2, 99                                     # km indices
MONASTERY, CHURCH = 104, 1806
MILITIA = 74
WONDER_POP = 140
WONDER_SPEED = 464


def tech(key, name):
    return {"type": "tech", "id": UPGRADE_CARD_TECHS[key], "name": name}


def main() -> None:
    dat_path = find_game_dat()
    if dat_path is None:
        sys.exit("No game DAT found.")

    walls_tree = tree_from("SPANISH.json")
    walls_tree["buildings"] = [b for b in walls_tree["buildings"] if b != MONASTERY] + [CHURCH]

    qa = [
        ("britons", civ(
            "QA Walls", "Walls",
            share_description="Test: Revetments, Fort Walls and City Walls from the tree, their cards, "
                              "the Wonder's population, the Fortified Church, reflecting Militia.",
            tree_version=TREE_VERSION, architecture=2, bonuses=B(WONDER_POP, WONDER_SPEED),
            castle_ut=preset(2, "castle"), imperial_ut=preset(0, "imperial"),
            unique_unit={"km_idx": HUSKARL, "name": "", "description": ""},
            tree=walls_tree,
            building_upgrades=[{"id": "revetments"}, {"id": "fort_walls"}, {"id": "city_walls"}],
            custom_bonuses=[
                {"targets": [tech("revetments", "Revetments")], "effects": [{"attr": "free", "op": "set"}]},
                {"targets": [tech("fort_walls", "Fort Walls")],
                 "effects": [{"attr": "research_speed", "op": "mul", "value": 100}]},
                {"targets": [tech("city_walls", "City Walls")],
                 "effects": [{"attr": "tech_cost", "op": "add", "value": -100, "resource": "stone"}]},
                {"targets": [{"type": "unit", "id": MILITIA, "name": "Militia", "kind": "unit", "scope": "up"}],
                 "effects": [{"attr": "reflect", "op": "add", "value": 25}]},
            ],
        )),
        ("franks", civ(
            "QA Hippeus", "Hippeus",
            share_description="Test: the Hippeus heals nearby villagers, not itself.",
            tree_version=TREE_VERSION, architecture=6, bonuses=B(),
            castle_ut=preset(2, "castle"), imperial_ut=preset(0, "imperial"),
            unique_unit={"km_idx": HIPPEUS, "name": "", "description": ""},
            tree=tree_from("SPANISH.json"),
            custom_bonuses=[
                {"targets": [{"type": "group", "id": "unique_unit"}],
                 "effects": [{"attr": "aura", "op": "add", "who": "own", "stat": "regen", "value": 30,
                              "affects": "villagers", "range": 6}]},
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
    cfg.write_text(json.dumps({"mod_name": "QA 3.4", "prefix": "qa_34", "civs": entries}, indent=2),
                   encoding="utf-8")
    build_all.build_mod(cfg, Path(dat_path), OUT / "qa_34.zip")
    print(f"\nWrote {OUT / 'qa_34.zip'}.")


if __name__ == "__main__":
    main()
