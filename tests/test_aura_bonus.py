#!/usr/bin/env python3
"""Custom bonus auras (#103).  DAT-gated past the first section.

An aura is the game's own: action-155 tasks on the source — one per class or
unit it reaches — switched on by Combat Ability (attribute 63) bit 32.  The
Caravanserai and Centurion ship with the bit; Thracians and Delian League SET
it from a tech, which is how the card's tech switches ours on, so an age, a
building or a unique tech gates it for free.  Each stat's value is written the
way the game's own auras write it (custom_bonus.AURA_STATS).

    venv/bin/python tests/test_aura_bonus.py
"""
import contextlib
import io
import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import custom_bonus as cb                           # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


TC = {"type": "unit", "id": 109, "kind": "building", "name": "Town Center"}
AURA = {"attr": "aura", "op": "add", "value": 15, "stat": "work_rate", "affects": "villagers", "range": 8}


def card(effects, target=TC, **kw):
    out = cb.normalize([{"targets": [target], "effects": effects, **kw}])
    return out[0] if out else None


print("=== the card ===")
c = card([AURA])
check("kept as typed", c and c["effects"][0] == AURA, c and c["effects"])
check("its text", c and cb.card_text(c) == "Town Center: gives nearby Villagers +15% work rate (range 8)",
      c and cb.card_text(c))
check("an unknown stat is dropped", card([{**AURA, "stat": "luck"}]) is None)
check("an unknown group is dropped", card([{**AURA, "affects": "dragons"}]) is None)
check("a villager job can be reached", card([{**AURA, "affects": "job:lumberjack"}]) is not None)
check("range is kept to 1-20", card([{**AURA, "range": 99}])["effects"][0]["range"] == 20)
check("the amount is capped per stat", card([{**AURA, "stat": "attack", "value": 500}])["effects"][0]["value"] == 20)
check("a negative amount is refused", card([{**AURA, "value": -10}]) is None)
check("no team bonus: allies' buildings don't carry the tasks", bool(cb.team_problem(c)))
check("a unique tech can hold one", cb.ut_problem(c) is None, cb.ut_problem(c))
check("not per relic: the card has nothing left", card([AURA], when={"relics": 4}) is None)
grow = card([AURA, {"attr": "hp", "op": "add", "steps": {"0": 10, "102": 20}}], when={"steps": True})
check("on a growing card it comes with the first step",
      grow and any(e["attr"] == "aura" and "steps" not in e for e in grow["effects"]), grow)

print("\n=== on enemies (#170) ===")
ENEMY = {**AURA, "who": "enemy", "stat": "speed", "value": 10, "affects": "cavalry", "range": 10}
e = card([ENEMY])
check("kept, with who", e and e["effects"][0] == ENEMY, e and e["effects"])
check("its text", e and cb.card_text(e) == "Town Center: gives nearby enemy Cavalry -10% movement speed (range 10)",
      e and cb.card_text(e))
check("an aura saved before keeps its shape (no who)", "who" not in c["effects"][0])
check("an enemy aura can't reach a group of what this civ trains", card([{**ENEMY, "affects": "barracks_units"}]) is None)
check("...nor take 100% of a percentage", card([{**ENEMY, "value": 100}]) is None)
check("...but a villager job, yes", card([{**ENEMY, "affects": "job:farmer", "stat": "work_rate"}]) is not None)
opts = {o["id"]: o["enemy"] for o in cb.aura_affects_options()}
check("the options say which reach enemies", opts["cavalry"] and not opts["barracks_units"] and opts["job:farmer"], opts)

print("\n=== values, as the game writes them ===")
v = cb.aura_task_value
check("speed +20% -> 1.2 multiply (Caravanserai)", v("speed", 20) == (1.2, True))
check("work rate +15% -> 0.15 multiply (Thracian Castle)", v("work_rate", 15) == (0.15, True))
check("attack speed +10% -> 1-1/1.1 multiply (Cao Cao, campaign)",
      math.isclose(v("attack_speed", 10)[0], 0.0909091, abs_tol=1e-6) and v("attack_speed", 10)[1])
check("regeneration 30 HP/min -> 30 (Stronghold)", v("regen", 30) == (30.0, False))
check("enemy speed -10% -> 0.9 multiply (Zhuge Liang)", v("speed", 10, True) == (0.9, True))
check("enemy regeneration 120 -> -120 (the Mounted Trebuchet's ground fire)", v("regen", 120, True) == (-120.0, False))
check("enemy attack -2 -> -2 flat", v("attack", 2, True) == (-2.0, False))
check("enemy work rate -20% -> -0.2 multiply", v("work_rate", 20, True) == (-0.2, True))

from dat_reader import find_game_dat, load_dat     # noqa: E402

dat_path = find_game_dat()
if dat_path is None:
    print("  skip  no game DAT found")
    sys.exit(1 if failures else 0)
import civ_appender as ca                          # noqa: E402
from dat_lazy import save_bytes                    # noqa: E402

dat = load_dat(str(dat_path))
c0 = dat.civs[0].units


def auras(uid, civ=0):
    return [t for t in c0[uid].bird.tasks if t.action_type == 155] if civ == 0 else \
        [t for t in dat.civs[civ].units[uid].bird.tasks if t.action_type == 155]


print("\n=== the precedents ===")
cara = {(int(t.search_wait_time), round(t.work_value_1, 4), t.combat_level_flag, t.class_id) for t in auras(1754)}
check("Caravanserai: Trade Carts (class 19) x1.2 speed, multiply + range shown",
      (5, 1.2, 5, 19) in cara and int(c0[1754].type_50.break_off_combat) & 32, cara)
thrace = {(int(t.search_wait_time), round(t.work_value_1, 4)) for t in auras(2418)}
check("Thracian Castle: work rate 0.15", (13, 0.15) in thrace, thrace)
cao = {(int(t.search_wait_time), round(t.work_value_1, 4)) for t in auras(2052)}
check("Cao Cao (campaign): attack speed 0.0909", (10, 0.0909) in cao, cao)
thr = next(e for e in dat.effects if e.name == "Thracians Static Bonuses")
check("Thracians switch theirs on with an EC_SET of 63 = 34",
      any(c.type == 0 and int(c.c) == 63 and c.d == 34.0 for c in thr.effect_commands))


def build(slot, cards):
    civ = {"alias": f"Aura {slot}", "tagline": "", "architecture": 1, "language": 0, "wonder": -1,
           "castle": -1, "bonuses": [[], [], [], [], []], "tree": [[], [], []], "custom_bonuses": cards}
    with contextlib.redirect_stdout(io.StringIO()):
        ca.apply_civ(dat, civ, target_slot=slot)
    return [t for t in dat.techs if t.civ == slot and t.name == "C-Bonus, Custom"]


print("\n=== the build ===")
SLOT, OTHER = 5, 6
other_before = len(auras(109, OTHER))
techs = build(SLOT, [c, card([{**AURA, "stat": "regen", "value": 20, "affects": "military", "range": 6}])])
tc = dat.civs[SLOT].units[109]
mine = auras(109, SLOT)
check("the Town Center's own dormant auras (+15 HP/min) are gone from this civ's copy",
      not any(int(t.search_wait_time) == 109 and t.work_value_1 == 15.0 for t in mine), len(mine))
wr = [t for t in mine if int(t.search_wait_time) == 13]
check("one work-rate task, on the Villager class, 0.15, range 8, multiply + circular + shown (39), own units",
      [(t.class_id, t.unit_id, round(t.work_value_1, 4), t.work_range, t.combat_level_flag, t.target_diplomacy)
       for t in wr] == [(4, -1, 0.15, 8.0, 39, 1)],
      [(t.class_id, t.unit_id, t.work_value_1, t.work_range, t.combat_level_flag, t.target_diplomacy) for t in wr])
mil_classes = set(cb.GROUPS["military"].get("classes", ()))
rg = {t.class_id for t in mine if int(t.search_wait_time) == 109 and t.class_id >= 0}
check("the second card kept the first's: a regen task per military class, 20 HP/min, no multiply",
      rg == mil_classes and all(t.work_value_1 == 20.0 and t.combat_level_flag == 38
                                for t in mine if int(t.search_wait_time) == 109), (sorted(rg), sorted(mil_classes)))
ids = [t.id for t in tc.bird.tasks]
check("task ids stay sequential", ids == list(range(len(ids))), ids)
check("another civ's Town Center is untouched", len(auras(109, OTHER)) == other_before)
sets = [(int(cmd.a), cmd.type, cmd.d) for t in techs for cmd in dat.effects[t.effect_id].effect_commands
        if int(cmd.c) == 63 and cmd.type in (0, 4)]
check("the switch (bit 32) is in every Town Center copy, and no card ADDs it (#201: 32 + 32 = 64)",
      all(int(dat.civs[SLOT].units[u].type_50.break_off_combat) & 32 for u in (71, 109, 141, 142)) and not sets, sets)
gates = {t.enabled for t in mine}
ons = sorted((int(cmd.a), cmd.d) for t in techs for cmd in dat.effects[t.effect_id].effect_commands if cmd.type == 1)
check("each card's tasks wait on a gate of their own, 0 at the start, that its tech sets to 1",
      len(gates) == 2 and -1 not in gates and all(tc_civ == 0 for tc_civ in
                                                  (dat.civs[SLOT].resources[g] for g in gates))
      and [x for x in ons if x[1] == 1.0] == sorted((g, 1.0) for g in gates), (gates, ons))

dat2 = load_dat(str(dat_path))
dat, keep = dat2, dat
techs = build(SLOT, [card([AURA], when={"age": 102})])
gate = {t.enabled for t in dat.civs[SLOT].units[109].bird.tasks if t.action_type == 155}
check("from the Castle Age: the gate's switch waits on 102",
      len(gate) == 1 and any(102 in t.required_techs and any(cmd.type == 1 and int(cmd.a) in gate and cmd.d == 1.0
                                                              for cmd in dat.effects[t.effect_id].effect_commands)
                             for t in techs), gate)

with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp) / "empires2_x2_p1.dat"
    out.write_bytes(save_bytes(dat))
    back = load_dat(str(out))
saved = [(t.class_id, round(t.work_value_1, 4), int(t.search_wait_time))
         for t in back.civs[SLOT].units[109].bird.tasks if t.action_type == 155]
check("survives saving the DAT", saved == [(4, 0.15, 13)], saved)

# #174: the Hippeus ships with Combat Ability 96 — 32 (auras on) and 64 (every
# aura boosts the unit itself, near Polemarchs).  A card's regen aura on it
# reached the Hippeus, not the villagers it named.  Its own inward auras and
# bit 64 give way.
dat = load_dat(str(dat_path))
HIPPEUS = 2107
check("the Hippeus ships with bits 32 and 64 and its own auras",
      int(dat.civs[SLOT].units[HIPPEUS].type_50.break_off_combat) & 96 == 96 and len(auras(HIPPEUS, SLOT)) > 1)
techs = build(SLOT, [card([{**AURA, "stat": "regen", "value": 30, "affects": "villagers", "range": 6}],
                          target={"type": "unit", "id": HIPPEUS, "name": "Hippeus", "kind": "unit"})])
hip = dat.civs[SLOT].units[HIPPEUS]
mine = [(t.class_id, t.unit_id, int(t.search_wait_time), t.work_value_1) for t in auras(HIPPEUS, SLOT)]
check("its own (Polemarch) auras are gone; only the card's, on the Villager class", mine == [(4, -1, 109, 30.0)], mine)
check("bit 64 is off, so the aura points outward; 32 stays on",
      int(hip.type_50.break_off_combat) & 96 == 32, hip.type_50.break_off_combat)
sets = [cmd for t in techs for cmd in dat.effects[t.effect_id].effect_commands if int(cmd.c) == 63]
check("...and no card command adds to it (32 + 32 would be 64)", not any(int(c.a) == HIPPEUS for c in sets), sets)

# An aura and extra projectiles on one unit: both bits, neither wiping the other.
dat = load_dat(str(dat_path))
TOWER = {"type": "group", "id": "towers"}
techs = build(SLOT, [card([{"attr": "projectiles", "op": "add", "value": 2}], target=TOWER),
                     card([{**AURA, "stat": "regen", "value": 30, "affects": "military"}], target=TOWER)])
bits = sorted(cmd.d for t in techs for cmd in dat.effects[t.effect_id].effect_commands
              if int(cmd.a) == 79 and int(cmd.c) == 63 and cmd.type == 4)
check("a Watch Tower with both cards: bit 32 (aura) in its data, no ADD — towers fire one after another, "
      "no volley bit", not bits and int(dat.civs[SLOT].units[79].type_50.break_off_combat) & 48 == 32, bits)

print("\n=== an enemy aura in the build ===")
dat = load_dat(str(dat_path))
build(SLOT, [card([ENEMY])])
got = {(t.class_id, round(t.work_value_1, 4), t.target_diplomacy, t.combat_level_flag, int(t.search_wait_time))
       for t in auras(109, SLOT)}
cav = cb.GROUPS["cavalry"]["classes"]
check("Town Center: every cavalry class, speed x0.9, neutral and enemy (2)",
      got == {(k, 0.9, 2, 39, 5) for k in cav}, got)

print("\n=== the unique unit's aura (#167) ===")
import json                                                    # noqa: E402
from civ_schema import FORMAT_KEY, to_draft                    # noqa: E402
from civ_overrides import apply_civ_with_overrides            # noqa: E402
from retired_cards import TREE_VERSION                          # noqa: E402
from wizard_build import _draft_to_civ_def                      # noqa: E402
civ_file = Path(__file__).resolve().parent.parent / "my_civs" / "19_Cannoneers.json"
units_, buildings_, techs_ = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
RAJPUT = {"stat": "speed", "value": 10, "affects": "camels", "range": 6}
draft = to_draft({
    "format": FORMAT_KEY, "alias": "Auras", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [], "team_bonuses": [], "custom_bonuses": [],
    "unique_unit": {"km_idx": 11, "advanced_flags": {"aura": RAJPUT}},
    "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
    "tree": {"units": units_, "buildings": buildings_, "techs": techs_}})
dat = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, uu = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), 1, draft)
camel_cls = set(cb.GROUPS["camels"].get("classes") or [])
for uid in dict.fromkeys((uu["unit_id"], uu["elite_id"])):
    u = dat.civs[1].units[uid]
    mine = [t for t in u.bird.tasks if t.action_type == 155]
    check(f"unit {uid}: aura tasks at camels, speed x1.1, your units, range 6",
          mine and all(round(t.work_value_1, 4) == 1.1 and t.target_diplomacy == 1 and t.work_range == 6
                       for t in mine), [(t.class_id, t.unit_id, round(t.work_value_1, 3)) for t in mine])
    check(f"unit {uid}: switched on (bit 32) in its data", int(u.type_50.break_off_combat) & 32)
    check(f"unit {uid}: one task per aim, not doubled",
          len(mine) == len({(t.class_id, t.unit_id) for t in mine}), len(mine))
check("another civ's unit is untouched",
      not int(dat.civs[2].units[uu["unit_id"]].type_50.break_off_combat or 0) & 32
      or dat.civs[2].units[uu["unit_id"]].type_50.break_off_combat
      == load_dat(str(dat_path)).civs[2].units[uu["unit_id"]].type_50.break_off_combat)

print("\n=== a unique tech's aura in place of the unique unit's own (#201) ===")
# A player gave a unit a 50 HP/min healing aura and its unique tech a 75 one:
# the tech's card ADDed bit 32 to a unit that had it, 32 + 32 = 64, and every
# aura turned inward.  Now the card's aura waits on a gate of its own, and the
# unit's own aura of the same stat on one that starts at 1, which the card's
# tech sets to 0, as Agoge swaps the Hoplite's.  The card is the truth,
# stronger or weaker (the user, 2026-12-13).
UUG = {"type": "group", "id": "unique_unit", "name": "Unique unit", "kind": "unit"}
HEAL = {"stat": "regen", "value": 50, "affects": "infantry", "range": 6}


def uu_with_ut(trait_flags, ut_effects):
    d = to_draft({
        "format": FORMAT_KEY, "alias": "Heal", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
        "bonuses": [], "team_bonuses": [], "custom_bonuses": [],
        "unique_unit": {"km_idx": 11, "advanced_flags": trait_flags},
        "castle_ut": {"mode": "custom", "name": "Probe UT", "description": "",
                      "cost": {"food": 100, "wood": 0, "stone": 0, "gold": 100}, "time": 30, "effects": [],
                      "custom_bonuses": [{"targets": [UUG], "effects": ut_effects}]},
        "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
        "tree": {"units": units_, "buildings": buildings_, "techs": techs_}})
    global dat
    dat = load_dat(str(dat_path))
    n = len(dat.techs)
    with contextlib.redirect_stdout(io.StringIO()):
        _, info = apply_civ_with_overrides(dat, _draft_to_civ_def(d), 1, d)
    ut = [dat.techs[i] for i in range(n, len(dat.techs)) if dat.techs[i].civ == 1
          and dat.techs[i].name.endswith("Castle UT")]
    return info, [c for t in ut for c in dat.effects[t.effect_id].effect_commands]


for value in (75, 25):
    info, cmds = uu_with_ut({"aura": HEAL}, [{"attr": "aura", "op": "add", "value": value, "stat": "regen",
                                              "affects": "infantry", "range": 6}])
    sets = {int(c.a): c.d for c in cmds if c.type == 1}
    for uid in dict.fromkeys((info["unit_id"], info["elite_id"])):
        u = dat.civs[1].units[uid]
        gate = {t.work_value_1: t.enabled for t in u.bird.tasks if t.action_type == 155}
        own, card_ = gate.get(50.0), gate.get(float(value))
        check(f"{value} HP/min UT, unit {uid}: its own 50 on at the start (gate 1), the UT's off (gate 0)",
              own is not None and card_ is not None and own != card_ and own >= 0 and card_ >= 0
              and dat.civs[1].resources[own] == 1 and dat.civs[1].resources[card_] == 0, (gate,))
        check(f"...the UT sets the UT's to 1 and its own to 0", sets.get(card_) == 1.0 and sets.get(own) == 0.0, sets)
        check("...and leaves bit 32 alone (32 + 32 = 64)", int(u.type_50.break_off_combat) & 96 == 32
              and not any(c.type == 4 and int(c.c) == 63 for c in cmds), u.type_50.break_off_combat)
    check("...another civ's start values untouched",
          all(dat.civs[2].resources[r] == 0 for r in sets), [dat.civs[2].resources[r] for r in sets])

info, cmds = uu_with_ut({"aura": HEAL}, [{"attr": "aura", "op": "add", "value": 10, "stat": "speed",
                                          "affects": "infantry", "range": 6}])
u = dat.civs[1].units[info["unit_id"]]
gate = {int(t.search_wait_time): t.enabled for t in u.bird.tasks if t.action_type == 155}
check("a UT aura of another stat: the unit's own heal stays ungated, the UT's speed waits on its gate",
      gate.get(109) == -1 and gate.get(5, -1) >= 0 and dat.civs[1].resources[gate[5]] == 0
      and {int(c.a): c.d for c in cmds if c.type == 1} == {gate[5]: 1.0}, gate)

info, cmds = uu_with_ut({"slow_pct": 20, "slow_secs": 3}, [{"attr": "slow", "op": "add", "value": 30, "secs": 3}])
u = dat.civs[1].units[info["unit_id"]]
check("on-hit: a UT slow on a unit that slows already doesn't ADD bit 128 (128 + 128 = 256)",
      int(u.type_50.break_off_combat) & 384 == 128
      and not any(c.type == 4 and int(c.c) == 63 and int(c.a) == u.id for c in cmds), u.type_50.break_off_combat)

print("\n=== aura gates are per civ: a 20-civ mod (#205) ===")
# The gates were mod-wide: 31 spare resources, two per civ with a trait aura
# and a UT aura, gone at the 16th civ, and every aura after that ran from the
# Dark Age.  A player's resources are its own, so each civ draws its own.
d = to_draft({
    "format": FORMAT_KEY, "alias": "Heal", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [], "team_bonuses": [], "custom_bonuses": [],
    "unique_unit": {"km_idx": 11, "advanced_flags": {"aura": HEAL}},
    "castle_ut": {"mode": "custom", "name": "Probe UT", "description": "",
                  "cost": {"food": 100, "wood": 0, "stone": 0, "gold": 100}, "time": 30, "effects": [],
                  "custom_bonuses": [{"targets": [UUG], "effects": [
                      {"attr": "aura", "op": "add", "value": 75, "stat": "regen", "affects": "infantry", "range": 6}]}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
    "tree": {"units": units_, "buildings": buildings_, "techs": techs_}})
dat = load_dat(str(dat_path))
held, wrong = [], []
for slot in range(1, 21):
    n = len(dat.techs)
    with contextlib.redirect_stdout(io.StringIO()):
        _, info = apply_civ_with_overrides(dat, _draft_to_civ_def(d), slot, d)
    ut = [dat.techs[i] for i in range(n, len(dat.techs)) if dat.techs[i].civ == slot
          and dat.techs[i].name.endswith("Castle UT")]
    sets = {int(c.a): c.d for t in ut for c in dat.effects[t.effect_id].effect_commands if c.type == 1}
    gate = {t.work_value_1: t.enabled for t in dat.civs[slot].units[info["unit_id"]].bird.tasks
            if t.action_type == 155}
    res = dat.civs[slot].resources
    own, card_ = gate.get(50.0, -1), gate.get(75.0, -1)
    held.append(card_ >= 0 and res[card_] == 0 and sets.get(card_) == 1.0)
    if not (own >= 0 and res[own] == 1 and sets.get(own) == 0.0):
        wrong.append(slot)
check("every civ's UT aura waits for its UT (gate 0 at the start, the UT sets it to 1)", all(held),
      [i + 1 for i, h in enumerate(held) if not h])
check("...and every civ's own aura gives way to it", not wrong, wrong)
check("...the civs share the same few resources", len(getattr(dat, "_ef_res_gates", ())) <= 4,
      sorted(getattr(dat, "_ef_res_gates", ())))

print("\n=== a Town Center is one building, not its parts (#182) ===")
# The TC is assembled from quadrants (618-620, swapped per age for 614-616,
# 481-483, 611-613) and foundations (621/617/484/597) that share its name and
# class.  An aura on each stacked: +20 HP/min gave +80, -25% reload gave -80%.
TC_FORMS = (71, 109, 141, 142)
TC_PARTS = (481, 482, 483, 484, 597, 611, 612, 613, 614, 615, 616, 617, 618, 619, 620, 621)
dat = load_dat(str(dat_path))
TC71 = {"type": "unit", "id": 71, "kind": "building", "name": "Town Center"}
techs = build(SLOT, [card([{**AURA, "stat": "regen", "value": 20}], target=TC71),
                     card([{"attr": "pop_space", "op": "add", "value": 5}], target=TC71)])
on = [u for u in TC_FORMS + TC_PARTS if any(t.action_type == 155 and int(t.search_wait_time) == 109
                                            for t in dat.civs[SLOT].units[u].bird.tasks)]
check("the aura is on each age's Town Center, none of its parts", on == list(TC_FORMS), on)
switched = sorted({int(c.a) for t in techs for c in dat.effects[t.effect_id].effect_commands
                   if int(c.c) == 63 and int(c.a) in TC_PARTS})
check("...and no part is switched on", not switched, switched)
pop = sorted({int(c.a) for t in techs for c in dat.effects[t.effect_id].effect_commands
              if c.type == 4 and int(c.c) == 21 and int(c.a) in TC_PARTS})
check("population space: on the Town Center only, not each part", not pop, pop)

print("\n=== the aura's button in the unit panel ===")
# gather_type = the icon, the two Wwise sound fields = the hover text's string
# id, on the aura's first task only (the game's twin tasks carry 0).  Copied
# from the Caravanserai as they were, every aura showed its speed foot and
# "Nearby Trade units move faster and regenerate health".
cara_ids = {t.wwise_resource_gathering_sound_id for t in auras(1754)} - {0}
dat = load_dat(str(dat_path))
d2 = {**draft, "custom_bonuses": [card([{**AURA, "stat": "regen", "value": 20, "range": 8}], target=TC71),
                                  card([{**AURA, "stat": "regen", "value": 20, "affects": "military"}],
                                       target=TC71)]}
with contextlib.redirect_stdout(io.StringIO()):
    r, uu = apply_civ_with_overrides(dat, _draft_to_civ_def(d2), 1, d2)
strings = {e["sid"]: e["name"] for e in r["bonus_results"].get("extra_unit_strings", [])}
tc_tasks = [t for t in dat.civs[1].units[71].bird.tasks if t.action_type == 155]
shown = [t for t in tc_tasks if t.wwise_resource_gathering_sound_id]
check("Town Center: one button per card (two), not one per task",
      len(shown) == 2 and len(tc_tasks) > 2, (len(shown), len(tc_tasks)))
check("...the healing icon (21), as Liu Bei's and the Bimaristan's", all(t.gather_type == 21 for t in shown),
      [t.gather_type for t in shown])
check("...the other tasks carry no icon and no text",
      all(t.gather_type == 0 and t.wwise_resource_deposit_sound_id == 0 for t in tc_tasks if t not in shown))
check("...never the Caravanserai's text", not {t.wwise_resource_gathering_sound_id for t in tc_tasks} & cara_ids)
texts = [strings.get(t.wwise_resource_gathering_sound_id) for t in shown]
check("...each text written with the build's strings, as the game words its own",
      texts == ["<b>Aura<b>\\nNearby Villagers: +20 HP regeneration per minute (range 8).",
                "<b>Aura<b>\\nNearby Military units: +20 HP regeneration per minute (range 8)."]
      and all(t.wwise_resource_deposit_sound_id == t.wwise_resource_gathering_sound_id for t in shown), texts)
u = dat.civs[1].units[uu["unit_id"]]
ut = [t for t in u.bird.tasks if t.action_type == 155 and t.wwise_resource_gathering_sound_id]
check("the unique unit's camel aura: the speed icon (23) and its own text",
      [t.gather_type for t in ut] == [23] and "+10% movement speed" in (strings.get(
          ut[0].wwise_resource_gathering_sound_id) or "") if ut else False,
      [(t.gather_type, strings.get(t.wwise_resource_gathering_sound_id)) for t in ut])

print()
print("FAIL" if failures else "PASS", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
