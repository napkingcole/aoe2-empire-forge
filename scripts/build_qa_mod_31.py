#!/usr/bin/env python3
"""Test mod for 194155d (after qa_30): attack delay, Fort Gates, a switching
unit's other form, and Building Ages.  Each civ also takes one Building Ages
option on a different architecture, with a vanilla civ of that architecture
left alone for comparison.

  QA Quickdraw (over Britons, Western European; compare the Celts)
    Attack delay  Cavalry Archer 0.1 s (game 0.91), Skirmisher and Elite 1.17 s (game
                  0.51, the longest its animation allows), the Longbowman UU and its Elite
                  0.1 s (game 0.5)
    Buildings     keep the Feudal look
    Hand Cannon.  the Athenians' version, the Gastraphetoros: fires bolts (#156)

  QA Forms (over Franks, Mediterranean; compare the Byzantines)
    War Chariot   attack 20; its Barrage form attack 3, range 9, delay 0.1 s
    Buildings     Castle look from the Feudal Age

  QA Gates (over Goths, Central European; compare the Teutons)
    Revetments    at the Town Center in the Feudal Age; Palisade Gates become
                  500 HP Fort Gates
    Buildings     keep the Castle look

  QA Dawn (over Aztecs, Mesoamerican; compare the Mayans)
    Buildings     the Feudal look from the start
    Monastery     a Knight line, "Templar", that counts as a Monk (#154):
                  Sanctity, Fervor and Orthodoxy (its Castle UT) reach it

    venv/bin/python scripts/build_qa_mod_31.py   # writes ignore/qa_31/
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

OUT = ROOT / "ignore" / "qa_31"
LONGBOW, HUSKARL = 0, 2                                     # km indices
SKIRM, E_SKIRM, CAV_ARCHER, WAR_CHARIOT, KNIGHT, MONASTERY = 7, 6, 39, 1962, 38, 104
MILITIA, BARRACKS, RANGE = 74, 12, 87
HAND_CANNONEER = 5
ORTHODOXY = 30                                               # the Castle UT list's index


def tree(*extra_units):
    t = tree_from("SPANISH.json")
    t["units"] += [u for u in extra_units if u not in t["units"]]
    return t


def base(alias, tagline, desc, arch, ages, **kw):
    return civ(alias, tagline, share_description=desc, tree_version=TREE_VERSION,
               architecture=arch, building_ages=ages, bonuses=B(),
               castle_ut=preset(2, "castle"), imperial_ut=preset(0, "imperial"), **kw)


QA = [
    ("britons", base(
        "QA Quickdraw", "Quickdraw",
        "Test: quick Cavalry Archers and Longbowmen, slow Skirmishers; Feudal buildings for good.",
        2, "keep_feudal",
        unique_unit={"km_idx": LONGBOW, "name": "", "description": "",
                     "overrides": {"attack_delay_base": 0.1, "attack_delay_elite": 0.1}},
        tree=tree(CAV_ARCHER),
        unit_edits={str(CAV_ARCHER): {"attack_delay": 0.1}, str(SKIRM): {"attack_delay": 1.17}, str(E_SKIRM): {"attack_delay": 1.17},
                    # #156: the Athenians' version of the Hand Cannoneer fires bolts
                    str(HAND_CANNONEER): {"skin": "Athenians", "name": "Gastraphetoros"}},
    )),
    ("franks", base(
        "QA Forms", "Forms",
        "Test: a War Chariot whose Barrage form has its own numbers; Castle buildings from the Feudal Age; Knights at the Barracks too.",
        6, "castle_from_feudal",
        unique_unit={"km_idx": HUSKARL, "name": "", "description": ""},
        tree=tree(WAR_CHARIOT),
        unit_edits={str(WAR_CHARIOT): {"attack": 20, "form": {"attack": 3, "range": 9, "attack_delay": 0.1}},
                    # "Also train at": the whole Knight line at the Barracks too
                    str(KNIGHT): {"also_at": [BARRACKS]}},
    )),
    ("goths", base(
        "QA Gates", "Gates",
        "Test: Revetments turns Palisade Gates into Fort Gates; Castle buildings for good; the Militia line at the Monastery too, as Monks.",
        1, "keep_castle",
        unique_unit={"km_idx": HUSKARL, "name": "", "description": ""},
        tree=tree(),
        building_upgrades=[{"id": "revetments", "age": 2}],
        # "Also train at" the Monastery: counts as Monks (Sanctity, Fervor)
        unit_edits={str(MILITIA): {"also_at": [MONASTERY]}},
    )),
    ("aztecs", civ(
        "QA Dawn", "Dawn", share_description="Test: Feudal buildings from the Dark Age; Templars at the Monastery that count as Monks, also trained at the Archery Range.",
        tree_version=TREE_VERSION, architecture=5, building_ages="feudal_from_start", bonuses=B(),
        castle_ut=preset(ORTHODOXY, "castle"), imperial_ut=preset(0, "imperial"),
        unique_unit={"km_idx": HUSKARL, "name": "", "description": ""},
        tree=tree(),
        # Also trained at the Archery Range, its Elite researched at both
        added_lines=[{"id": 1, "building": MONASTERY, "base": KNIGHT, "also_at": [RANGE],
                      "tiers": [{"age": 3, "name": "Templar"}, {"age": 4}]}],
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
    cfg.write_text(json.dumps({"mod_name": "QA 3.1", "prefix": "qa_31", "civs": entries}, indent=2),
                   encoding="utf-8")
    build_all.build_mod(cfg, Path(dat_path), OUT / "qa_31.zip")
    print(f"\nWrote {OUT / 'qa_31.zip'}.")


if __name__ == "__main__":
    main()
