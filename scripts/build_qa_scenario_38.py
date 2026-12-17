#!/usr/bin/env python3
"""Test scenario for qa_38 (see build_qa_mod_38.py).

Play it from Single Player → Skirmish, game type "Custom Scenario", Data Mod
"QA 3.8" (the Scenario menu skips the data mod).  Everyone starts with 20,000
of each resource; flags are plates: walk any unit onto one.

  QA_38_Pane  Feudal start: the unique unit (Raider) and its Elite, the Champi
              line in looks that build, the Builder Knight after the Castle
              Age, three rows of archers shooting at frozen Teuton
              Huskarls for attack delay (#206), bonus damage vs buildings
              (#208), a Scout by the Town Center

Needs AoE2ScenarioParser (dev-only):
    venv/bin/python scripts/build_qa_scenario_38.py   # writes ignore/qa_38/
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from AoE2ScenarioParser.datasets.object_support import Civilization   # noqa: E402
from AoE2ScenarioParser.datasets.trigger_lists import ObjectAttribute, Operation   # noqa: E402
from qa_scenario import CASTLE, IMPERIAL, QAScenario                    # noqa: E402

OUT = ROOT / "ignore" / "qa_38"
TC, HOUSE, CASTLE_B, STABLE, BARRACKS = 109, 70, 82, 101, 12
VIL_M, HUSKARL, E_HUSKARL, SCOUT = 83, 41, 555, 448
CHAMPI_RUNNER, CHAMPI_WARRIOR = 2588, 2552
CAV_ARCHER, ARCHER, CROSSBOW = 39, 4, 24
RAM = 1258


def base(q, pid, x, y, villagers=6, houses=4):
    q.unit(pid, TC, x, y)
    q.row(pid, VIL_M, x - 2, y + 4, villagers, dx=1.5)
    for i in range(houses):
        q.unit(pid, HOUSE, x - 12 + (i % 4) * 3, y - 10 - (i // 4) * 3)


def pane():
    q = QAScenario()
    q.players((Civilization.BRITONS, "feudal", (30, 40)), (Civilization.FRANKS, "feudal", (30, 80)),
              (Civilization.TEUTONS, "dark", (85, 50)))
    base(q, 1, 20, 40)
    q.unit(1, SCOUT, 25, 44, caption="Scout")
    q.unit(1, CASTLE_B, 34, 26, caption="Castle: Raider 9 s, Elite Raider 300F 200G, Quick Draw")
    q.unit(1, STABLE, 26, 26, caption="Stable: Builder Knight (Castle Age)")
    q.unit(1, BARRACKS, 18, 26, caption="Barracks page 2: the Champi line, upgrades free and instant")
    q.row(1, HUSKARL, 34, 34, 2, dx=1.5)
    q.unit(1, E_HUSKARL, 38, 34, caption="Elite Raider")
    q.unit(1, CHAMPI_RUNNER, 30, 38, caption="Champi Runner: builds in the Man-at-Arms' attack")
    q.unit(1, CHAMPI_WARRIOR, 32, 38, caption="Champi Warrior: builds as the Serjeant")
    # #206: three rows, each 4 tiles south of a row of frozen Teuton Elite
    # Huskarls (high pierce armour: they last).  Rows 16 apart, so each row's
    # own targets are the nearest by far (round 1: 6 apart, and the Cavalry
    # Archers shot the next row's targets).
    rows = ((CAV_ARCHER, 28, "Cavalry Archers: Quick Draw -70% (the card)"),
            (ARCHER, 44, "Archers: set to 5 frames at Flag C"),
            (CROSSBOW, 60, "Crossbowmen: 0.12 s in the data"))
    for uid, y, caption in rows:
        q.unit(1, uid, 60, y, caption=caption)
        q.row(1, uid, 61, y, 3, dx=1.5)
        q.freeze(q.row(3, E_HUSKARL, 61, y - 4, 4, dx=1.5), 3)
    # #208: a Teuton House for the Archers, a Teuton Barracks for the Ram.
    q.unit(3, HOUSE, 84, 82, caption="Archers: 5 a hit (1 without the card)")
    q.row(1, ARCHER, 82, 77, 2, dx=1.5)
    q.unit(3, BARRACKS, 68, 90, caption="Ram: 227 a hit (152 without the card)")
    q.unit(1, RAM, 68, 84, caption="Battering Ram: +50% vs all buildings")
    q.plate(14, 56, "Castle Age", {1: [CASTLE]})
    q.plate(18, 56, "Imperial Age", {1: [IMPERIAL]})
    q.plate(22, 56, "Archers: frame delay set to 5 (from 15)", then=lambda t: t.new_effect.modify_attribute(
        quantity=5, object_list_unit_id=ARCHER, source_player=1, operation=Operation.SET,
        object_attributes=ObjectAttribute.FRAME_DELAY))
    q.intro("QA Pane.", [
        "1. (#202) Raider (the Huskarl, north-east): the Champion's look, 77 HP. Elite Raider: the Long Swordsman's look, "
        "99 HP. At the Castle: Raider costs 30 food 70 gold and trains in 9 s.",
        "2. (#203) Barracks, page 2 (the Champi line shares the Militia's button): the Champi Runner, Champi Warrior "
        "and Elite Champi upgrades cost nothing and finish at once "
        "(Warrior after Flag A, Elite after Flag B).",
        "3. (#204) The Champi Runner builds an Outpost swinging as a Man-at-Arms; the Champi Warrior builds as the "
        "Serjeant does. No Champi body mid-build.",
        "4. (#207) After Flag A: the Builder Knight at the Stable builds Outposts (bottom right); so does its upgrade.",
        "5. (#206) East: three archer rows, each shooting at the frozen Teuton Huskarls just north of it. Flag A, then research Quick Draw at the "
        "Castle: do the Cavalry Archers shoot a little sooner into their draw (0.91 s to 0.27 s), or at once? "
        "Flag C: the Archers' delay set to 5 frames (0.35 s to 0.12 s). The Crossbowmen have 0.12 s from the start.",
        "6. (#202) After Flag B: research Elite Raider at the Castle (300 food 200 gold, 20 s).",
        "7. (#208) South-east: send the two Archers at the Teuton House: 5 HP a hit (1 without the card). "
        "Send the Ram at the Teuton Barracks: 1200 HP to 973 on the first hit (1048 without).",
    ], teams="You (QA Pane) and the Franks (control) against the Teutons.")
    return q


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "QA_38_Pane.aoe2scenario"
    pane().write(path)


if __name__ == "__main__":
    main()
