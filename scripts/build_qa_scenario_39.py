#!/usr/bin/env python3
"""qa_39 scenarios: the #205 aura and the #209/#210 Settle checks.

  QA_39_Aura (Britons slot, the Orialans): injured Militia beside each military
      building, and the same far from any.  60 HP/min is 1 HP a second, so the
      question is plain: before Relay Shelters, does the beside group heal?
      Then research it at the Castle and watch both groups.
  QA_39_Settle (Franks slot, QA Settle): a Settlement to research the Pasture
      upgrades at (#209); your Marksman and the Armenians' own Composite Bowman
      against frozen targets.  Round 1 used Battering Rams and both did 1: the
      game's armor-ignore didn't show against siege.  So: a Teutonic Knight
      (2 pierce armor) and a Huskarl (6) each.  A 4-attack arrow does 2 / 1
      with armor respected, 4 / 4 with it ignored, 3 / 1 with half ignored.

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
SETTLEMENT, VILLAGER, SCOUT, TKNIGHT, HUSKARL, COMPOSITE_BOWMAN = 2556, 83, 448, 25, 41, 1800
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
    targets = {}
    for uid, name, y in ((TKNIGHT, "Teutonic Knight, 2 pierce armor", 34), (HUSKARL, "Huskarl, 6 pierce armor", 46)):
        targets[uid] = (q.unit(3, uid, 44, y, caption=name), q.unit(3, uid, 54, y, caption=name))
    q.freeze([u for pair in targets.values() for u in pair], 3)
    q.stance([mine], 1)
    q.stance([theirs], 2)

    def shoot(uid):
        def then(t):
            for pid, a, w in ((1, mine, targets[uid][0]), (2, theirs, targets[uid][1])):
                t.new_effect.stop_object(source_player=pid, selected_object_ids=[a.reference_id])
                q.stance([a], pid, AttackStance.DEFENSIVE_STANCE, trigger=t)
                t.new_effect.task_object(source_player=pid, selected_object_ids=[a.reference_id],
                                         action_type=ATTACK, location_object_reference=w.reference_id)
        return then
    q.plate(36, 44, "both archers shoot a Teutonic Knight", then=shoot(TKNIGHT))
    q.plate(36, 48, "both archers shoot a Huskarl", then=shoot(HUSKARL))
    q.intro("QA 3.9: Pasture upgrades at the Settlement (#209), a Composite Bowman that respects armor (#210).", [
        "1. Select the Settlement: the three Pasture upgrades should be on it. Research them there. "
        "Also look at the F2 tech tree: where are they drawn?",
        "2. Flag A: your Marksman (Attack Ignores Armor unticked) and the Armenians' own Composite Bowman each "
        "shoot a Teutonic Knight (2 pierce armor). Flag B: each shoots a Huskarl (6).",
        "Damage per arrow, Knight / Huskarl: armor respected 2 / 1; ignored 4 / 4; half ignored 3 / 1. "
        "Yours should be 2 / 1.",
    ], teams="You and the Armenians against frozen Teuton targets.")
    return q


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    aura().write(OUT / "QA_39_Aura.aoe2scenario")
    settle().write(OUT / "QA_39_Settle.aoe2scenario")


if __name__ == "__main__":
    main()
