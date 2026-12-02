#!/usr/bin/env python3
"""No drop-off for a villager job (#164): the Khmer farmers' bonus for any
gatherer.  The game's script sets Combat Level Flag 1 on the farmers' gather
task (Effects.xs patchKhmerNoDropsite); the Villager's and Mule Cart's own
pickup tasks ship with it.  The card writes it onto this civ's units, so it is
from the start only, never a team bonus or a unique tech.  DAT-gated past the
first section.

    venv/bin/python tests/test_no_drop_off.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import custom_bonus                                          # noqa: E402
from civ_schema import FORMAT_KEY, to_draft                  # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


def card(job, when=None, more=()):
    raw = {"targets": [{"type": "job", "id": job}], "effects": [{"attr": "no_drop_off", "op": "set"}, *more]}
    if when:
        raw["when"] = when
    got = custom_bonus.normalize([raw])
    return got[0] if got else None


print("=== the card ===")
c = card("gold_miner")
check("kept, valueless", c is not None and c["effects"] == [{"attr": "no_drop_off", "op": "set"}], c)
check("reads as the job's", c and "Gold miners" in custom_bonus.card_text(c)
      and "no drop-off" in custom_bonus.card_text(c), c and custom_bonus.card_text(c))
check("only on a villager job", custom_bonus.normalize([{"targets": [{"type": "group", "id": "cavalry"}],
                                                         "effects": [{"attr": "no_drop_off", "op": "set"}]}]) == [])
check("a card that waits loses it (nothing switches it on later)", card("farmer", {"age": 102}) is None)
check("...and keeps its other effects", (card("farmer", {"age": 102}, [{"attr": "work_rate", "op": "mul", "value": 10}])
                                         or {}).get("effects", [{}])[0].get("attr") == "work_rate")
check("never a team bonus", custom_bonus.team_problem(c) is not None)
check("never in a unique tech", custom_bonus.ut_problem(c) is not None)

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from retired_cards import TREE_VERSION                        # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

SLOT = 1
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = to_draft({
    "format": FORMAT_KEY, "alias": "Keepers", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [], "team_bonuses": [], "unique_unit": {"km_idx": 11},
    "custom_bonuses": [{"targets": [{"type": "job", "id": "gold_miner"}, {"type": "job", "id": "lumberjack"}],
                        "effects": [{"attr": "no_drop_off", "op": "set"}]}],
    "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
    "tree": {"units": units, "buildings": buildings, "techs": techs}})
dat = load_dat(str(dat_path))
out = io.StringIO()
with contextlib.redirect_stdout(out):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
print("\n=== the build ===")
U, other = dat.civs[SLOT].units, dat.civs[2].units


def gather(u):
    return [t for t in u.bird.tasks if t.action_type in (5, 110) and t.resource_in >= 0]


jobs = custom_bonus.JOBS
check("every gold miner and lumberjack gather task: Combat Level Flag 1",
      all(t.combat_level_flag == 1 for j in ("gold_miner", "lumberjack") for uid in jobs[j]["units"]
          for t in gather(U[uid])) and all(gather(U[uid]) for j in ("gold_miner", "lumberjack")
                                           for uid in jobs[j]["units"]))
check("the farmers are left alone", all(t.combat_level_flag == 0 for uid in jobs["farmer"]["units"]
                                        for t in gather(U[uid])))
check("another civ's gold miners are left alone", all(t.combat_level_flag == 0 for uid in jobs["gold_miner"]["units"]
                                                     for t in gather(other[uid])))
check("no 'did nothing' warning", not any("no drop-off" in w.lower() for w in r.get("warnings") or []),
      r.get("warnings"))
check("logged as written onto the units", "written onto 4 units" in out.getvalue(),
      [l for l in out.getvalue().splitlines() if "no drop-off" in l.lower()])

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
