#!/usr/bin/env python3
"""On-hit effects (#133): damage over time and a slow.  DAT-gated past the
first section.

The game's own: a task on the attacker (action 157, "Stinger") switched on by
Combat Ability (attribute 63) bit 128.  search_wait_time is the stat it
changes — regeneration (109, HP per minute) for the Liao Dao's bleed and
Curare's poison, movement speed (5) for the White Feather Guard's slow —
work_value_1 the amount, work_value_2 the seconds.  A card writes the task into
the units and ADDs the bit, so an age or a unique tech gates it; the unique
unit's trait ships with the bit on.

    venv/bin/python tests/test_on_hit.py
"""
import contextlib
import io
import json
import sys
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


ARCHER = {"type": "unit", "id": 4, "kind": "unit", "name": "Archer"}
DOT = {"attr": "dot", "op": "add", "value": 5, "secs": 15, "kind": "poison"}
SLOW = {"attr": "slow", "op": "add", "value": 15, "secs": 10}


def card(effects, target=ARCHER, **kw):
    out = cb.normalize([{"targets": [target], "effects": effects, **kw}])
    return out[0] if out else None


print("=== the card ===")
c = card([DOT])
check("kept as typed", c and c["effects"][0] == DOT, c and c["effects"])
check("its text names the player's word",
      c and cb.card_text(card([{**DOT, "kind": "bleed"}])) == "Archer line: each hit deals 5 bleed damage over 15 seconds",
      c and cb.card_text(card([{**DOT, "kind": "bleed"}])))
check("a slow's text", cb.card_text(card([SLOW])) == "Archer line: each hit slows the target 15% for 10 seconds",
      cb.card_text(card([SLOW])))
check("an unknown word falls back to poison", card([{**DOT, "kind": "acid"}])["effects"][0]["kind"] == "poison")
check("seconds are kept to 1-60", card([{**DOT, "secs": 999}])["effects"][0]["secs"] == 60)
check("no seconds: the default", card([{k: v for k, v in DOT.items() if k != "secs"}])["effects"][0]["secs"] == 15)
check("a slow is capped at 90%", card([{**SLOW, "value": 500}])["effects"][0]["value"] == 90)
check("a negative amount is refused", card([{**DOT, "value": -3}]) is None)
check("units only: a building can't take it",
      card([DOT], target={"type": "unit", "id": 109, "kind": "building", "name": "Town Center"}) is None)
check("no team bonus: allies' units don't carry the task", bool(cb.team_problem(c)))
check("a unique tech can hold one", cb.ut_problem(c) is None, cb.ut_problem(c))
check("not per relic: the card has nothing left", card([DOT], when={"relics": 4}) is None)
grow = card([DOT, {"attr": "hp", "op": "add", "steps": {"0": 10, "102": 20}}], when={"steps": True})
check("on a growing card it comes with the first step",
      grow and any(e["attr"] == "dot" and "steps" not in e for e in grow["effects"]), grow)

print("\n=== values, as the game writes them ===")
v = cb.stinger_task_value
check("Liao Dao: 9 damage over 3 s -> -180 HP/min", v("dot", 9, 3) == -180.0)
check("Curare: 5 damage over 15 s -> -20 HP/min", v("dot", 5, 15) == -20.0)
check("White Feather Guard: 15% slower -> -0.15", v("slow", 15, 10) == -0.15)

from dat_reader import find_game_dat, load_dat     # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
import civ_appender as ca                          # noqa: E402
from civ_overrides import apply_civ_with_overrides  # noqa: E402
from retired_cards import TREE_VERSION              # noqa: E402
from wizard_build import _draft_to_civ_def          # noqa: E402

dat = load_dat(str(dat_path))
c0 = dat.civs[0].units


def stings(u):
    return [t for t in u.bird.tasks if t.action_type == 157]


print("\n=== the precedents ===")
liao = [(int(t.search_wait_time), t.work_value_1, t.work_value_2, t.class_id) for t in stings(c0[1920])]
check("Liao Dao: regen -180 for 3 s, all but buildings/siege/ships, bit 128",
      liao == [(109, -180.0, 3.0, -1448)] and int(c0[1920].type_50.break_off_combat) & 128, liao)
wfg = [(int(t.search_wait_time), round(t.work_value_1, 2), t.work_value_2) for t in stings(c0[1959])]
check("White Feather Guard: speed -0.15 for 10 s", wfg == [(5, -0.15, 10.0)], wfg)
curare = next(t for t in dat.techs if t.name == "Curare")
check("Curare runs the game's script: resource 33 += 25",
      any(cmd.type == 1 and int(cmd.a) == 33 and cmd.d == 25.0
          for cmd in dat.effects[curare.effect_id].effect_commands))

SLOT, OTHER = 5, 6
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]


def build(cards, flags=None):
    draft = {"alias": "Venom", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
             "bonuses": [], "team_bonuses": [], "custom_bonuses": cards,
             "unique_unit": {"km_idx": 11, **({"advanced_flags": flags} if flags else {})},
             "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
             "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
             "tree": {"units": units, "buildings": buildings, "techs": techs}}
    with contextlib.redirect_stdout(io.StringIO()) as out:
        r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
    cmds = [cmd for t in dat.techs if t.civ == SLOT and t.name == "C-Bonus, Custom"
            for cmd in dat.effects[t.effect_id].effect_commands]
    return r, cmds, [t for t in dat.techs if t.civ == SLOT and t.name == "C-Bonus, Custom"], out.getvalue()


print("\n=== a card, from the Castle Age ===")
r, cmds, ctechs, _ = build([card([DOT, SLOW], when={"age": 102})])
a = dat.civs[SLOT].units[4]
got = sorted((int(t.search_wait_time), round(t.work_value_1, 3), t.work_value_2, t.class_id) for t in stings(a))
check("the Archer carries both tasks: regen -20 for 15 s, speed -0.15 for 10 s, all but buildings/siege/ships",
      got == [(5, -0.15, 10.0, -1448), (109, -20.0, 15.0, -1448)], got)
ids = [t.id for t in a.bird.tasks]
check("task ids stay sequential", ids == list(range(len(ids))), ids)
check("...the bit isn't in the unit, so the age can hold it back", not int(a.type_50.break_off_combat) & 128)
adds = [cmd for cmd in cmds if int(cmd.a) == 4 and int(cmd.c) == 63 and cmd.type == 4]
check("the card ADDs 128 once (two effects, one bit)", [cmd.d for cmd in adds] == [128.0],
      [(cmd.type, cmd.d) for cmd in adds])
check("...and waits on the Castle Age", any(102 in t.required_techs for t in ctechs))
check("another civ's Archer is untouched", not stings(dat.civs[OTHER].units[4]))
check("the White Feather Guard keeps its own", len(stings(c0[1959])) == 1)

print("\n=== the unique unit's trait ===")
dat = load_dat(str(dat_path))
r, cmds, _, log = build([], {"dot_damage": 9, "dot_secs": 3, "dot_kind": "bleed", "slow_pct": 20, "slow_secs": 5})
for key in ("uu_id", "elite_uu_id"):
    uid = r.get(key)
    u = dat.civs[SLOT].units[uid] if uid is not None else None
    got = sorted((int(t.search_wait_time), round(t.work_value_1, 3), t.work_value_2) for t in stings(u)) if u else None
    check(f"{key}: bleed 9 over 3 s and a 20% slow for 5 s, switched on from the start",
          u is not None and got == [(5, -0.2, 5.0), (109, -180.0, 3.0)] and int(u.type_50.break_off_combat) & 128,
          (uid, got, u and u.type_50.break_off_combat))

import tempfile                                     # noqa: E402
from dat_lazy import save_bytes                     # noqa: E402
with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp) / "empires2_x2_p1.dat"
    out.write_bytes(save_bytes(dat))
    back = load_dat(str(out))
bu = back.civs[SLOT].units[r["elite_uu_id"]]
check("survives saving the DAT", sorted((int(t.search_wait_time), t.work_value_2) for t in stings(bu))
      == [(5, 5.0), (109, 3.0)] and int(bu.type_50.break_off_combat) & 128)

print("\n=== the summary ===")
import civ_summary  # noqa: E402
block = civ_summary._unit_block({"name": "Unit"}, {"advanced_flags": {"dot_damage": 9, "dot_kind": "bleed",
                                                                       "slow_pct": 20}})
traits = (block or {}).get("traits")
check("the civ page reads '+9 bleed damage per hit' and 'slows targets 20% on hit'",
      traits == ["+9 bleed damage per hit", "slows targets 20% on hit"], traits)

print()
print("FAIL" if failures else "PASS", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
