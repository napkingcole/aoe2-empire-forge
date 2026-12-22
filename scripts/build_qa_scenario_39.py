#!/usr/bin/env python3
"""qa_39 scenarios: the #205 aura and the #209/#210 Settle checks.

  QA_39_Aura (Britons slot, the Orialans): injured Militia beside each military
      building, and the same far from any.  60 HP/min is 1 HP a second, so the
      question is plain: before Relay Shelters, does the beside group heal?
      Then research it at the Castle and watch both groups.
  QA_39_Settle (Franks slot, QA Settle): a Settlement to research the Pasture
      upgrades at (#209); your Marksman and the Armenians' own Composite Bowman,
      each against a Battering Ram (180 pierce armor).  Flag A sets both
      shooting: yours should barely scratch its ram, theirs ignores the armor.

Play them like the others: Skirmish, "Custom Scenario", Data Mod "QA 3.9".

    venv/bin/python scripts/build_qa_scenario_39.py   # writes ignore/qa_39/
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from AoE2ScenarioParser.datasets.object_support import Civilization   # noqa: E402
from AoE2ScenarioParser.datasets.trigger_lists import AttackStance     # noqa: E402
from qa_scenario import QAScenario                                     # noqa: E402

OUT = ROOT / "ignore" / "qa_39"
CASTLE_B, BARRACKS, RANGE, STABLE, WORKSHOP, MILITIA = 82, 12, 87, 101, 49, 74
SETTLEMENT, VILLAGER, SCOUT, RAM, COMPOSITE_BOWMAN = 2556, 83, 448, 35, 1800
ATTACK = 0


def aura():
    q = QAScenario()
    q.players((Civilization.BRITONS, "castle", (40, 40)), (Civilization.FRANKS, "castle", (40, 40)))
    q.unit(1, CASTLE_B, 20, 40, caption="Castle: research Relay Shelters here")
    near, far = [], []
    for i, (b, name) in enumerate(((BARRACKS, "Barracks"), (RANGE, "Archery Range"),
                                   (STABLE, "Stable"), (WORKSHOP, "Siege Workshop"))):
        x = 34 + i * 10
        q.unit(1, b, x, 40, caption=name)
        near += q.row(1, MILITIA, x - 1, 42, 3)          # the row just below the building: in range 3
        far += q.row(1, MILITIA, x - 1, 60, 3)           # 18 tiles off: no building in reach
    q.injure(near + far, 30, 1)
    q.intro("QA 3.9 aura gate (#205): Relay Shelters, +60 HP/min to infantry near military buildings.", [
        "All Militia start at 10 HP. Those under each building are in the aura's reach; those far south are not.",
        "1. Before researching anything: watch for 30 s. Does the group under the buildings heal? "
        "Is a range ring drawn around the buildings?",
        "2. Research Relay Shelters at the Castle. Now the group under the buildings should heal 1 HP a second, "
        "the far group not at all.",
    ], teams="You alone (player 2 only keeps the game going).")
    return q


def settle():
    q = QAScenario()
    q.players((Civilization.FRANKS, "castle", (40, 40)), (Civilization.ARMENIANS, "castle", (40, 40)),
              (Civilization.TEUTONS, "castle", (40, 40)))
    q.unit(1, SETTLEMENT, 24, 30, caption="Settlement: the three Pasture upgrades are here (#209)")
    q.row(1, VILLAGER, 22, 34, 4)
    q.unit(1, SCOUT, 30, 44, caption="Scout: walk onto the flag")
    mine = q.unit(1, COMPOSITE_BOWMAN, 44, 40, caption="Your Marksman (box unticked)")
    theirs = q.unit(2, COMPOSITE_BOWMAN, 54, 40, caption="Armenians' Composite Bowman")
    ram_a = q.unit(3, RAM, 44, 34, caption="Ram vs yours")
    ram_b = q.unit(3, RAM, 54, 34, caption="Ram vs theirs")
    q.freeze([ram_a, ram_b], 3)
    q.stance([mine], 1)
    q.stance([theirs], 2)

    def shoot(t):
        for pid, a, w in ((1, mine, ram_a), (2, theirs, ram_b)):
            q.stance([a], pid, AttackStance.DEFENSIVE_STANCE, trigger=t)
            t.new_effect.task_object(source_player=pid, selected_object_ids=[a.reference_id],
                                     action_type=ATTACK, location_object_reference=w.reference_id)
    q.plate(36, 44, "both archers shoot their ram", then=shoot)
    q.intro("QA 3.9: Pasture upgrades at the Settlement (#209), a Composite Bowman that respects armor (#210).", [
        "1. Select the Settlement: the three Pasture upgrades should be on it. Research them there. "
        "Also look at the F2 tech tree: where are they drawn?",
        "2. Flag A: your Marksman (Attack Ignores Armor unticked) and the Armenians' own Composite Bowman each "
        "shoot a Battering Ram (180 pierce armor).",
        "Yours should do about 1 damage an arrow; theirs ignores the armor and does full damage.",
    ], teams="You and the Armenians against two frozen Teuton rams.")
    return q


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    aura().write(OUT / "QA_39_Aura.aoe2scenario")
    settle().write(OUT / "QA_39_Settle.aoe2scenario")


if __name__ == "__main__":
    main()
