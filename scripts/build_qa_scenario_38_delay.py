#!/usr/bin/env python3
"""Attack-delay race for qa_38 (#206): see the delay, not the rate of fire.

Frame delay (attribute 41) is where in the attack animation the arrow leaves
the bow.  It does not change how often a unit shoots: that is reload time
(attribute 10, 2.0 s for all three archers here), so counting shots in ten
seconds gives 5 whatever the delay, and a unit left shooting shows its delay
only on its first arrow.  So each flag starts a loop that stops a row and
orders it to attack again every 4 seconds: every order is a fresh draw.

Trigger timers count whole seconds and the gaps are 0.1-0.9 s, so a
walk-stop-shoot cycle can't be timed finely enough to tell them apart.
Instead each row puts reference archers beside yours, each its own player
with the delay set by a trigger, all ordered in the same instant:

  west to east   0 frames (Saracens) | YOU | the expected value (Ethiopians) | vanilla (Franks)
  Cavalry Archer 0                   | ?   | 10 frames, 0.26 s (35 x 0.3)   | 35 frames, 0.91 s
  Archer         0                   | ?   | 5 frames, 0.12 s               | 15 frames, 0.35 s
  Crossbowman    0                   | ?   | 5 frames, 0.12 s               | 15 frames, 0.35 s

Your arrow should leave with the expected archer's, after the 0-frame one's
and before the vanilla one's.  Leaving with the 0-frame archer is the #206
report (the delay gone).  Targets are Teuton stone walls: no attack, and
arrows barely scratch them, so the loop can run as long as needed.

Play it like QA_38_Pane: Skirmish, "Custom Scenario", Data Mod "QA 3.8".

    venv/bin/python scripts/build_qa_scenario_38_delay.py   # writes ignore/qa_38/
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from AoE2ScenarioParser.datasets.object_support import Civilization   # noqa: E402
from AoE2ScenarioParser.datasets.trigger_lists import (                # noqa: E402
    DiplomacyState, ObjectAttribute, Operation)
from qa_scenario import QAScenario                                     # noqa: E402

OUT = ROOT / "ignore" / "qa_38"
CASTLE_B, STONE_WALL, SCOUT = 82, 117, 448
CAV_ARCHER, ARCHER, CROSSBOW = 39, 4, 24
ATTACK = 0                     # Task Object "default": on an enemy, attack (1 is Move)
PERIOD = 4                     # seconds between fresh orders (reload is 2 s)
ZERO, YOU, EXPECTED, VANILLA = 5, 1, 4, 2           # players, west to east
ROWS = ((CAV_ARCHER, 30, "Cavalry Archers", {ZERO: 0, EXPECTED: 10, VANILLA: 35}, "with Quick Draw"),
        (ARCHER, 52, "Archers", {ZERO: 0, EXPECTED: 5, VANILLA: 15}, "set to 5 frames"),
        (CROSSBOW, 74, "Crossbowmen", {ZERO: 0, EXPECTED: 5, VANILLA: 15}, "0.12 s in the data"))
X0, DX = 44, 4                 # the four archers of a row: x = 44, 48, 52, 56


def race():
    q = QAScenario()
    view = (50, 30)
    q.players((Civilization.BRITONS, "castle", view), (Civilization.FRANKS, "castle", view),
              (Civilization.TEUTONS, "castle", view), (Civilization.ETHIOPIANS, "castle", view),
              (Civilization.SARACENS, "castle", view))
    p = q.pm.players
    friends = (1, 2, 4, 5)
    for a in friends:
        p[a].set_player_diplomacy([b for b in friends if b != a], DiplomacyState.ALLY)
        p[a].set_player_diplomacy([3], DiplomacyState.ENEMY)
    p[3].set_player_diplomacy(list(friends), DiplomacyState.ENEMY)

    q.unit(1, CASTLE_B, 12, 30, caption="Castle: research Quick Draw before Flag A")
    q.unit(1, SCOUT, 12, 40, caption="Scout: walk onto the flags")
    archers = {}                                  # row unit -> [(player, unit, wall)]
    for uid, y, name, frames, how in ROWS:
        archers[uid] = []
        for i, pid in enumerate((ZERO, YOU, EXPECTED, VANILLA)):
            label = f"You: {how}" if pid == YOU else f"{frames[pid]} frames"
            a = q.unit(pid, uid, X0 + i * DX, y, caption=label)
            w = q.unit(3, STONE_WALL, X0 + i * DX, y - 3)
            q.stance([a], pid)                    # nothing shoots until its row's flag
            archers[uid].append((pid, a, w))
        for pid, f in frames.items():
            q.at_start(f"P{pid} unit {uid}: {f} frames", lambda e, pid=pid, f=f, uid=uid: e.modify_attribute(
                quantity=f, object_list_unit_id=uid, source_player=pid, operation=Operation.SET,
                object_attributes=ObjectAttribute.FRAME_DELAY))
    q.at_start("You: Archers 5 frames", lambda e: e.modify_attribute(
        quantity=5, object_list_unit_id=ARCHER, source_player=1, operation=Operation.SET,
        object_attributes=ObjectAttribute.FRAME_DELAY))

    def loop(uid, name):
        """Two triggers that switch each other on: every PERIOD seconds the row
        stops and attacks its walls again, all four in the same instant."""
        shoot = q.tm.add_trigger(f"{name}: shoot", enabled=0)
        wait = q.tm.add_trigger(f"{name}: wait", enabled=0)
        shoot.new_condition.timer(timer=PERIOD // 2)
        for pid, a, w in archers[uid]:
            shoot.new_effect.stop_object(source_player=pid, selected_object_ids=[a.reference_id])
            shoot.new_effect.task_object(source_player=pid, selected_object_ids=[a.reference_id],
                                         action_type=ATTACK, location_object_reference=w.reference_id)
        shoot.new_effect.activate_trigger(trigger_id=wait.trigger_id)
        wait.new_condition.timer(timer=PERIOD - PERIOD // 2)
        wait.new_effect.activate_trigger(trigger_id=shoot.trigger_id)
        return shoot

    for i, (uid, _, name, _, _) in enumerate(ROWS):
        start = loop(uid, name)
        q.plate(8 + i * 4, 50, f"{name}: fire every {PERIOD} s",
                then=lambda t, start=start: t.new_effect.activate_trigger(trigger_id=start.trigger_id))
    q.intro("QA 3.8 attack-delay race (#206).", [
        "Frame delay is where in the draw the arrow leaves; reload (2 s) sets how often they shoot. So each flag "
        f"starts a loop: every {PERIOD} s its row stops and is ordered to attack again, a fresh draw each time.",
        "Each row, west to east: an archer at 0 frames, YOURS, one at the value we expect yours to have, and a "
        "vanilla one. All four get each order in the same instant.",
        "Yours should loose WITH the expected one: after the 0-frame archer, before the vanilla one. "
        "Loosing with the 0-frame archer means the delay is gone (#206).",
        "Research Quick Draw at the Castle before Flag A. Slow game speed or a slow-motion video helps.",
    ], teams="You and three reference players against Teuton stone walls.")
    return q


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    race().write(OUT / "QA_38_Delay.aoe2scenario")


if __name__ == "__main__":
    main()
