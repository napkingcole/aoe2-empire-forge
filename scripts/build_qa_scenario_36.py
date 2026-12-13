#!/usr/bin/env python3
"""Test scenarios for qa_36, one per test civ (see build_qa_mod_36.py).

Play each from Single Player → Skirmish, game type "Custom Scenario", Data
Mod "QA 3.6" (the Scenario menu skips the data mod).  Everyone starts with
20,000 of each resource; flags are plates: walk any unit onto one.

  QA_36_Kilwa   Town Center aura on 3 villagers at 5 HP (#182), farm food and
                carry after Horse Collar/Wheelbarrow (#191 #188), double armour
                (465/466) beside Celtic controls, Incendiary Trade Cogs on a
                lake (467), a high-ground duel against the Celts (#168)
  QA_36_Legion  Feudal start: walls (#176); flags for Castle, Imperial and the
                swordsman line — Fortified Church Templar (#186), Legionary
                (#180), Elephant Archer only in the Imperial Age
  QA_36_Looks   Imperial start beside Spanish controls: scout and Keshik looks,
                no Elite Keshik, Pagan Shrine, the Serjeant at the Castle, an
                archery test against walking targets (#200 #189 #181) and
                Knights against injured and healthy elephants (#193)

Needs AoE2ScenarioParser (dev-only):
    venv/bin/python scripts/build_qa_scenario_36.py   # writes ignore/qa_36/
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from AoE2ScenarioParser.datasets.object_support import Civilization   # noqa: E402
from AoE2ScenarioParser.datasets.trigger_lists import AttackStance    # noqa: E402
from qa_scenario import CASTLE, FEUDAL, IMPERIAL, QAScenario           # noqa: E402
# The Serjeant and Elite Serjeant (their Watch Tower, as built).
PROBE_YARD = (1658, 1659)

OUT = ROOT / "ignore" / "qa_36"
TC, HOUSE, BARRACKS, RANGE, CASTLE_B, MONASTERY, CHURCH, DOCK = 109, 70, 12, 87, 82, 104, 1806, 45
VIL_M, VIL_F, SCOUT, ARCHER, KNIGHT, SPEAR = 83, 293, 448, 4, 38, 93
TRADE_COG, WAR_GALLEY, PALADIN, BATTLE_ELE = 17, 21, 569, 1132
VIL_HP, ELE_HP = 25, 250                       # the game's; the enemy (Byzantines) is vanilla
HORSE_COLLAR, WHEELBARROW, SCALE_BARD, CHAIN_BARD, PADDED, LEATHER = 14, 213, 81, 82, 211, 212
SIPHONS, INCENDIARIES, MAA, LONG_SWORD = 909, 910, 222, 207


def base(q, pid, x, y, villagers=3, houses=0):
    q.unit(pid, TC, x, y)
    q.row(pid, VIL_M, x - 2, y + 4, villagers, dx=1.5)
    for i in range(houses):
        q.unit(pid, HOUSE, x - 12 + (i % 4) * 3, y - 10 - (i // 4) * 3)


def kilwa():
    q = QAScenario()
    q.players((Civilization.BRITONS, "dark", (25, 50)), (Civilization.CELTS, "dark", (25, 50)),
              (Civilization.BYZANTINES, "dark", (80, 40)))
    base(q, 1, 20, 50, villagers=3, houses=4)
    q.unit(1, SCOUT, 24, 46)

    # #182: three villagers at 5/25 HP, 16 tiles from the Town Center (aura range 8).
    hurt = [q.unit(1, v, 36, 48 + i, caption="Walk me to the Town Center") for i, v in enumerate((VIL_M, VIL_F, VIL_M))]
    q.injure(hurt, VIL_HP - 5, player=1)

    # 465/466: read the armour before and after the flags; the Celts are the control.
    q.row(1, KNIGHT, 30, 30, 2); q.row(1, ARCHER, 30, 32, 2)
    q.row(2, KNIGHT, 36, 30, 2); q.row(2, ARCHER, 36, 32, 2)
    q.unit(2, KNIGHT, 38, 30, caption="Celts (control)")

    # 467: a lake, a Dock, Trade Cogs; enemy War Galleys standing their ground far out.
    q.water(59, 0, 99, 45)
    q.unit(1, DOCK, 59, 22)
    q.row(1, TRADE_COG, 64, 14, 4, dx=2)
    q.row(1, WAR_GALLEY, 64, 18, 2, dx=3)
    foes = q.row(3, WAR_GALLEY, 90, 38, 3, dx=2)
    q.stance(foes, 3, AttackStance.STAND_GROUND)

    # #168: archers on two equal hills, enemy Spearmen (0 pierce armour) frozen below.
    q.hill(2, 19, 78, 24, 81)
    q.hill(2, 39, 78, 44, 81)
    ours = q.row(1, ARCHER, 20, 81, 4)
    theirs = q.row(2, ARCHER, 40, 81, 4)
    q.unit(2, ARCHER, 44, 81, caption="Celtic archers (control)")
    q.stance(ours, 1); q.stance(theirs, 2)
    targets = q.row(3, SPEAR, 20, 85, 3, dx=1.5) + q.row(3, SPEAR, 40, 85, 3, dx=1.5)
    q.freeze(targets, 3)

    both = lambda *t: {1: list(t), 2: list(t)}                               # noqa: E731
    q.plate(14, 64, "Horse Collar + Wheelbarrow", both(HORSE_COLLAR, WHEELBARROW))
    q.plate(18, 64, "Scale Barding + Padded Archer Armor", both(SCALE_BARD, PADDED))
    q.plate(22, 64, "Chain Barding + Leather Archer Armor", both(CHAIN_BARD, LEATHER))
    q.plate(26, 64, "Siphons + Incendiaries", {1: [SIPHONS, INCENDIARIES]})
    q.plate(30, 64, "Start the high-ground duel", then=lambda t: (
        q.stance(ours, 1, AttackStance.AGGRESSIVE_STANCE, t), q.stance(theirs, 2, AttackStance.AGGRESSIVE_STANCE, t)))
    q.intro("QA Kilwa.", [
        "1. TC aura: walk the 3 hurt villagers (east of the TC) next to it: +20 HP/min, 5 to 25 in about a minute. "
        "Select the TC: one healing icon, 'Aura' text.",
        "2. Farm and carry (Dark Age): build a Farm (262 food); a villager carries 15.",
        "3. Flag A, then build another Farm (375) and check carry (about 19).",
        "4. Armour: read the Knights and Archers north of the TC (ours left, Celts right), take Flag B, read "
        "again, Flag C, read again.",
        "5. Flag D, then sink a Trade Cog on the lake (north-east): Delete it, or sail it to the enemy galleys.",
        "6. Flag E: the archers on the two hills (south; ours left, Celts right) open fire. Compare how fast "
        "the Spearmen fall."],
        teams="Teams (locked): you and the Celts (the control, allied, no AI) against the Byzantines (targets).")
    q.write(OUT / "QA_36_Kilwa.aoe2scenario")


def legion():
    q = QAScenario()
    q.players((Civilization.ROMANS, "feudal", (25, 50)))
    base(q, 1, 20, 50, villagers=5, houses=8)
    q.unit(1, BARRACKS, 32, 42)
    q.unit(1, RANGE, 32, 58)
    # A Monastery, not the church: the civ upgrades it into the church at the
    # start, and only that one trains (a placed church trained nothing, qa_36).
    q.unit(1, MONASTERY, 44, 50)
    q.plate(14, 64, "Castle Age", {1: [CASTLE]})
    q.plate(18, 64, "Imperial Age", {1: [IMPERIAL]})
    q.plate(22, 64, "Man-at-Arms + Long Swordsman", {1: [MAA, LONG_SWORD]})
    q.intro("QA Legion (the Romans' own slot).", [
        "1. Feudal: a villager's build menu has Palisade Wall, Palisade Gate and Gate, no Stone Wall.",
        "2. Flag A (Castle Age): the Fortified Church trains Monks and the Templar; the Archery Range has "
        "no Elephant Archer yet.",
        "3. Flag B (Imperial Age): the Elephant Archer appears at the Archery Range.",
        "4. Flag C: the Barracks offers the Legionary upgrade.",
        "5. F2: Templar under the Fortified Church, Elephant Archer in the Imperial Age, no Stone Wall."],
        teams="Just you: no other players.")
    q.write(OUT / "QA_36_Legion.aoe2scenario")


def looks():
    q = QAScenario()
    # Dark Age: a later start upgrades the starting scout to Light Cavalry
    # (qa_36), so the look is checked first and Flag A ages up.
    q.players((Civilization.FRANKS, "dark", (30, 50)), (Civilization.SPANISH, "dark", (30, 50)),
              (Civilization.BYZANTINES, "dark", (70, 60)))
    base(q, 1, 20, 50, villagers=5, houses=8)
    q.unit(1, CASTLE_B, 32, 62)
    q.unit(1, MONASTERY, 32, 38)
    q.unit(1, SCOUT, 26, 49, caption="Scout (Xolotl look)")
    q.unit(2, SCOUT, 26, 52, caption="Spanish scout (control)")

    # #200 #189 #181: two archer columns standing their ground; enemy Paladins
    # (no attack) patrol past both once the flag is taken.
    ours = q.row(1, ARCHER, 50, 28, 5, dx=0, dy=1)
    theirs = q.row(2, ARCHER, 50, 40, 5, dx=0, dy=1)
    q.unit(2, ARCHER, 50, 45, caption="Spanish archers (control)")
    q.stance(ours, 1, AttackStance.STAND_GROUND); q.stance(theirs, 2, AttackStance.STAND_GROUND)
    walkers = q.row(3, PALADIN, 54, 14, 2, dx=1)
    q.stance(walkers, 3)
    q.plate(14, 64, "Imperial Age (you and the Spanish)", {p: [FEUDAL, CASTLE, IMPERIAL] for p in (1, 2)})

    # #194: the Serjeants, each building Watch Towers; a villager to compare.
    for i, uid in enumerate(PROBE_YARD):
        q.unit(1, uid, 14 + i * 2, 74)
    q.unit(1, VIL_M, 14 + len(PROBE_YARD) * 2, 74)

    q.plate(18, 64, "Start the archery test", then=lambda t: t.new_effect.patrol(
        source_player=3, selected_object_ids=[u.reference_id for u in walkers], location_x=54, location_y=56))

    # #193: a Knight per enemy elephant (frozen): two at 25% HP, two healthy.
    knights, ele_hurt = [], []
    for (x, y), pid, hurt, cap in (((70, 60), 1, True, "Looks Knight vs injured"),
                                   ((70, 72), 2, True, "Spanish Knight vs injured"),
                                   ((86, 60), 1, False, "Looks Knight vs healthy"),
                                   ((86, 72), 2, False, "Spanish Knight vs healthy")):
        k = q.unit(pid, KNIGHT, x - 2, y, caption=cap)
        q.stance([k], pid)
        knights.append((pid, k))
        e = q.unit(3, BATTLE_ELE, x, y)
        q.freeze([e], 3)
        if hurt:
            ele_hurt.append(e)
    q.injure(ele_hurt, ELE_HP * 3 // 4, player=3)
    q.plate(22, 64, "Start the Knight duel", then=lambda t: [
        q.stance([k], pid, AttackStance.AGGRESSIVE_STANCE, t) for pid, k in knights])
    q.intro("QA Looks.", [
        "1. Before any flag: your scout (Xolotl look) beside the Spanish scout.",
        "2. Flag A (Imperial Age). The Monastery is the Pagan Shrine (build one with a villager too). "
        "Castle: train a Keshik (Lautaro's look; no Elite Keshik button).",
        "3. South of the flags: a Serjeant and an Elite Serjeant. Each has a Watch Tower button "
        "(bottom right, slot 15) and builds one; the villager beside them for comparison.",
        "4. Flag B: enemy Paladins walk past the two archer columns (east; ours north, Spanish south). "
        "Our arrows: never miss, about 3 times as fast.",
        "5. Flag C: four Knights attack frozen elephants (far east). West pair = injured: ours should kill "
        "clearly faster. East pair = healthy: about the same."],
        teams="Teams (locked): you and the Spanish (the control, allied, no AI) against the Byzantines (targets).")
    q.write(OUT / "QA_36_Looks.aoe2scenario")


if __name__ == "__main__":
    kilwa()
    legion()
    looks()
