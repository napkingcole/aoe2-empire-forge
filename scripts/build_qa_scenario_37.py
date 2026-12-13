#!/usr/bin/env python3
"""Test scenarios for qa_37, one per test civ (see build_qa_mod_37.py).

Play each from Single Player → Skirmish, game type "Custom Scenario", Data
Mod "QA 3.7" (the Scenario menu skips the data mod).  Everyone starts with
20,000 of each resource; flags are plates: walk any unit onto one.

  QA_37_Fortress  Feudal start beside the Sicilians: the Donjon in the towers'
                  place, the Huskarl and Keshik there in the Feudal Age (weaker),
                  Knights and Militia who build; flags for the Castle Age (the
                  units' stats come back, the Krepost) and the Imperial Age
                  (the Caravanserai, Arrowslits)
  QA_37_Harbor    Dark start on a lake, with a Dock placed (it should stand as a
                  Harbor): the ships, the Dromon beside the Cannon Galleon, the
                  Feitoria; flags for the ages and Fletching (Harbor arrows)

Needs AoE2ScenarioParser (dev-only):
    venv/bin/python scripts/build_qa_scenario_37.py   # writes ignore/qa_37/
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from AoE2ScenarioParser.datasets.object_support import Civilization   # noqa: E402
from qa_scenario import CASTLE, FEUDAL, IMPERIAL, QAScenario           # noqa: E402

OUT = ROOT / "ignore" / "qa_37"
TC, HOUSE, DOCK, CASTLE_B = 109, 70, 45, 82
VIL_M, SCOUT, KNIGHT, MILITIA, MAA, SPEAR = 83, 448, 38, 74, 75, 93
FLETCHING, GALLEY = 199, 539


def base(q, pid, x, y, villagers=6, houses=4):
    q.unit(pid, TC, x, y)
    q.row(pid, VIL_M, x - 2, y + 4, villagers, dx=1.5)
    for i in range(houses):
        q.unit(pid, HOUSE, x - 12 + (i % 4) * 3, y - 10 - (i // 4) * 3)


def fortress():
    q = QAScenario()
    q.players((Civilization.BRITONS, "feudal", (25, 40)), (Civilization.SICILIANS, "feudal", (25, 70)),
              (Civilization.BYZANTINES, "dark", (80, 50)))
    base(q, 1, 20, 40)
    base(q, 2, 20, 72, villagers=3, houses=2)
    q.row(1, KNIGHT, 34, 34, 2, dx=2)
    q.row(1, MILITIA, 34, 38, 2, dx=2)
    q.unit(1, MAA, 38, 38, caption="Man-at-Arms: builds Outposts too")
    q.injure(q.row(1, MILITIA, 30, 28, 3, dx=1.5), 35, 1)            # #201: 40 HP, down to 5
    q.unit(1, CASTLE_B, 42, 26, caption="Castle: Field Surgeons (#201)")
    q.plate(14, 56, "Castle Age (you and the Sicilians)", {p: [CASTLE] for p in (1, 2)})
    q.plate(18, 56, "Imperial Age (you and the Sicilians)", {p: [IMPERIAL] for p in (1, 2)})
    q.intro("QA Fortress.", [
        "1. Villager build menu, military page: a Donjon on the Watch Tower's button (9); no Watch Tower. "
        "Build one (the Sicilians, south, have theirs as a control).",
        "2. At the Donjon, in the Feudal Age: Spearmen, the Huskarl (40 HP, 6 attack, 0/3 armour) "
        "and the Keshik (80 HP, 6 attack, 0/1). Train one of each.",
        "3. Knights (north-east) build Donjons and Militia/Man-at-Arms Outposts: select one, "
        "the button is bottom right. Build one each; watch the animation.",
        "4. Flag A (Castle Age): the Huskarl and Keshik you trained become 60 HP, 10 attack, 0/6 and "
        "120 HP, 9 attack, 1/2. Build a Krepost (you keep the Castle): Huskarl, Keshik, Krepost Archer.",
        "5. Flag B (Imperial Age): build a Caravanserai (economic page). University: Arrowslits, "
        "no Guard Tower or Keep upgrade.",
        "6. (#201) The Huskarl heals nearby infantry 30 HP/min: stand one beside the three wounded Militia (north). "
        "After Flag A, research Field Surgeons at the Castle (north-east): 300 HP/min instead, "
        "full in seconds. The Huskarl's aura must still reach them (not heal only itself).",
    ], teams="You (QA Fortress) and the Sicilians (control) against the Byzantines.")
    return q


def harbor():
    q = QAScenario()
    q.players((Civilization.FRANKS, "dark", (30, 50)), (Civilization.MALAY, "dark", (30, 80)),
              (Civilization.BYZANTINES, "dark", (85, 50)))
    base(q, 1, 22, 50)
    q.water(50, 20, 99, 99)
    q.unit(1, DOCK, 49, 44, caption="Placed as a Dock")
    # Targets for the Harbor's arrows, frozen within its range.
    q.freeze([q.unit(3, GALLEY, 55, 40 + i * 3) for i in range(2)], 3)
    q.plate(14, 64, "Feudal and Castle Age", {1: [FEUDAL, CASTLE]})
    q.plate(18, 64, "Imperial Age", {1: [IMPERIAL]})
    q.plate(22, 64, "Fletching", {1: [FLETCHING]})
    q.intro("QA Harbor.", [
        "1. The Dock placed at the shore stands as a Harbor. The villager's economic page: "
        "a Harbor on the Dock's button, no Dock.",
        "2. At the Harbor: Fishing Ships, the Galley line, and the Dock's techs.",
        "3. Flag A (Feudal + Castle): the Turtle Ship and Caravel (page 2 if they share a button), "
        "the Harbor shooting arrows at the enemy's ships.",
        "4. Flag B (Imperial): the Thirisadai, the Cannon Galleon AND the Dromon (one of them on page 2); "
        "a Feitoria (economic page).",
        "5. Flag C (Fletching): the Harbor's arrows +1.",
    ], teams="You (QA Harbor) and the Malay (control: Harbors after Thalassocracy) against the Byzantines.")
    return q


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, make in (("Fortress", fortress), ("Harbor", harbor)):
        path = OUT / f"QA_37_{name}.aoe2scenario"
        make().write(path)
        print(f"Wrote {path}")


if __name__ == "__main__":
    main()
