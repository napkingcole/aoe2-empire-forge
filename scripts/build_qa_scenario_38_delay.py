#!/usr/bin/env python3
"""Attack-delay race for qa_38 (#206): see the delay, not the rate of fire.

Frame delay (attribute 41) is where in the attack animation the arrow leaves
the bow.  It does not change how often a unit shoots: that is reload time
(attribute 10, 2.0 s for all three archers here), so counting shots in ten
seconds gives 5 whatever the delay.  What moves is the first arrow after an
order, so this scenario lines up three lanes per archer type and starts them
on the same trigger:

  west    the Franks (ally), vanilla        Cavalry Archer 0.91 s, Archer and Crossbowman 0.35 s
  middle  QA Pane (you)                     Cavalry Archer 0.27 s after Quick Draw (-70%),
                                            Archer 0.12 s (set to 5 frames at the start),
                                            Crossbowman 0.12 s (in the data)
  east    the Saracens (ally), set to 0     the arrow leaves on the first frame

All archers start on No Attack, so nothing shoots until a flag sets a row to
Defensive and tasks it at its lane's frozen Teuton Elite Huskarl, all lanes
in the same instant.
If the middle lane's arrows leave with the east lane's, the delay is gone
(the #206 report); between west and east, it is cut as asked.

Play it like QA_38_Pane: Skirmish, "Custom Scenario", Data Mod "QA 3.8".

    venv/bin/python scripts/build_qa_scenario_38_delay.py   # writes ignore/qa_38/
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from AoE2ScenarioParser.datasets.object_support import Civilization   # noqa: E402
from AoE2ScenarioParser.datasets.trigger_lists import (                # noqa: E402
    AttackStance, DiplomacyState, ObjectAttribute, Operation)
from qa_scenario import QAScenario                                     # noqa: E402

OUT = ROOT / "ignore" / "qa_38"
CASTLE_B, E_HUSKARL, SCOUT = 82, 555, 448
CAV_ARCHER, ARCHER, CROSSBOW = 39, 4, 24
ATTACK = 0                                   # Task Object "default": on an enemy, attack (1 is Move)
LANES = ((2, 30, "Franks: vanilla"), (1, 50, "You"), (4, 70, "Saracens: 0 frames"))
ROWS = ((CAV_ARCHER, 30, "Cavalry Archers", {2: "0.91 s", 1: "0.27 s with Quick Draw", 4: "0"}),
        (ARCHER, 52, "Archers", {2: "0.35 s", 1: "0.12 s", 4: "0"}),
        (CROSSBOW, 74, "Crossbowmen", {2: "0.35 s", 1: "0.12 s", 4: "0"}))


def race():
    q = QAScenario()
    q.players((Civilization.BRITONS, "castle", (50, 30)), (Civilization.FRANKS, "castle", (50, 30)),
              (Civilization.TEUTONS, "castle", (50, 30)), (Civilization.SARACENS, "castle", (50, 30)))
    p = q.pm.players
    p[4].set_player_diplomacy([1, 2], DiplomacyState.ALLY)
    p[4].set_player_diplomacy([3], DiplomacyState.ENEMY)
    for a in (1, 2):
        p[a].set_player_diplomacy([4], DiplomacyState.ALLY)
    p[3].set_player_diplomacy([4], DiplomacyState.ENEMY)

    q.unit(1, CASTLE_B, 12, 30, caption="Castle: research Quick Draw before Flag A")
    q.unit(1, SCOUT, 12, 40, caption="Scout: walk onto the flags")
    lanes = {}                                # (row unit, player) -> (archers, target)
    for uid, y, name, delays in ROWS:
        for pid, x, who in LANES:
            archers = [q.unit(pid, uid, x - 1.5, y), q.unit(pid, uid, x, y, caption=f"{who}: {delays[pid]}"),
                       q.unit(pid, uid, x + 1.5, y)]
            target = q.unit(3, E_HUSKARL, x, y - 3)
            q.freeze([target], 3)
            q.stance(archers, pid)
            lanes[uid, pid] = (archers, target)

    def set_delay(pid, uid, frames):
        q.at_start(f"P{pid} unit {uid}: {frames} frames", lambda e: e.modify_attribute(
            quantity=frames, object_list_unit_id=uid, source_player=pid, operation=Operation.SET,
            object_attributes=ObjectAttribute.FRAME_DELAY))
    set_delay(1, ARCHER, 5)
    for uid in (CAV_ARCHER, ARCHER, CROSSBOW):
        set_delay(4, uid, 0)

    def fire(uid):
        def effects(t):
            for pid, _, _ in LANES:
                archers, target = lanes[uid, pid]
                ids = [a.reference_id for a in archers]
                q.stance(archers, pid, AttackStance.DEFENSIVE_STANCE, trigger=t)   # No Attack ends here
                t.new_effect.stop_object(source_player=pid, selected_object_ids=ids)
                t.new_effect.task_object(source_player=pid, selected_object_ids=ids, action_type=ATTACK,
                                         location_object_reference=target.reference_id)
        return effects

    for i, (uid, _, name, _) in enumerate(ROWS * 2):
        q.plate(8 + (i % 3) * 4, 50 + (i // 3) * 4, f"Fire: {name}" + (" (again)" if i >= 3 else ""),
                then=fire(uid))
    q.intro("QA 3.8 attack-delay race (#206).", [
        "Frame delay is where in the draw the arrow leaves; reload (2 s) sets how often they shoot, so every "
        "lane shoots 5 times in 10 s. Watch the FIRST arrow after a flag.",
        "Each row has three lanes, west to east: the Franks (vanilla), you, and the Saracens set to 0 frames "
        "(the arrow leaves at once). One flag orders all three lanes in the same instant.",
        "Research Quick Draw at the Castle first. Then take a flag and watch its row: the Franks should shoot "
        "last, the Saracens first. If your lane fires WITH the Saracens, the delay is gone; if between, it works.",
        "Easier to see on Slow game speed, or film the screen in slow motion and step through it.",
        "Cavalry Archers: 0.91 s, 0.27 s, 0. Archers and Crossbowmen: 0.35 s, 0.12 s, 0.",
    ], teams="You, the Franks and the Saracens against the Teutons (frozen targets).")
    return q


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    race().write(OUT / "QA_38_Delay.aoe2scenario")


if __name__ == "__main__":
    main()
