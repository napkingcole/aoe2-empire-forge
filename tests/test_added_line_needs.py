#!/usr/bin/env python3
"""An added line can wait for a tech (#161), as a tree unit can (#144: the
Hand Cannoneer waits for Chemistry).  The line's first tier is made available
by a hidden tech of the civ's own, so that tech takes the requirement.  Only a
plain line: an extension's or replacement's tiers come from researching.
DAT-gated.

    venv/bin/python tests/test_added_line_needs.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from civ_schema import norm_added_lines                     # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


HC, CHEMISTRY, ARCHERY_RANGE, CASTLE_AGE = 5, 47, 87, 102

print("=== the saved civ ===")
ln = norm_added_lines([{"id": 1, "building": ARCHERY_RANGE, "base": HC,
                        "tiers": [{"age": 3, "edits": {"needs": CHEMISTRY}}]}])[0]
check("tier 1 keeps what it waits for", ln["tiers"][0].get("edits", {}).get("needs") == CHEMISTRY, ln)

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from retired_cards import TREE_VERSION                        # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = {"alias": "Watch", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
         "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
         "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
         "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
         "tree": {"units": units, "buildings": buildings + [ARCHERY_RANGE], "techs": techs + [CHEMISTRY]},
         "added_lines": [{"id": 1, "building": ARCHERY_RANGE, "base": HC,
                          "tiers": [{"age": 3, "edits": {"needs": CHEMISTRY}}]},
                         {"id": 2, "building": ARCHERY_RANGE, "base": HC, "tiers": [{"age": 3}]}]}
dat = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), 1, draft)
lines = r.get("added_lines") or []


def avail(line):
    t = dat.techs[line["techs"][0]]
    return sorted(x for x in t.required_techs if x >= 0), t.required_tech_count


check("the line waits for the Castle Age and Chemistry, both",
      lines and avail(lines[0]) == (sorted([CASTLE_AGE, CHEMISTRY]), 2), lines and avail(lines[0]))
check("a line without one waits for its age only", len(lines) > 1 and avail(lines[1]) == ([CASTLE_AGE], 1),
      len(lines) > 1 and avail(lines[1]))

print(f"\n{'FAILED: ' + str(failures) if failures else 'all passed'}")
sys.exit(1 if failures else 0)
