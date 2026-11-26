#!/usr/bin/env python3
"""The unit library (#150): added lines and a game line's changes, saved
outside any civ (unit_library.py) and shared as a file, as the custom bonus
library is.  Writes only to a temp data dir.  The last section builds a civ
from a saved line, and is DAT-gated.

    venv/bin/python tests/test_unit_library.py
"""
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["EMPIREFORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="ef_units_")

import unit_library as ul                                   # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


LINE = {"id": 7, "building": 87, "base": 492, "role": None, "appearance": None, "description": "Bows of yew",
        "tiers": [{"age": 2, "name": "Yew Archer", "edits": {"hp": 55}},
                  {"age": 4, "name": "Elite Yew Archer", "edits": {"hp": 70}, "upgrade": {"cost": {"food": 300}}}]}

print("=== saving ===")
e = ul.upsert({"kind": "line", "name": "Yew Archer", "line": LINE})
check("a line is kept, without its civ's line id", e and e["kind"] == "line" and "id" not in e["line"]
      and [t["name"] for t in e["line"]["tiers"]] == ["Yew Archer", "Elite Yew Archer"], e)
check("...under an id of its own", e and isinstance(e.get("id"), str))
again = ul.upsert({"kind": "line", "name": "Yew Archer", "line": dict(LINE, id=3)})
check("saving the same line again is the same entry", again and again["id"] == e["id"] and len(ul.load_library()) == 1)
nameless = ul.normalize_entry({"kind": "line", "line": LINE})
check("no name: its first tier's", nameless and nameless["name"] == "Yew Archer")
check("a line nothing can build is refused", ul.upsert({"kind": "line", "line": dict(LINE, building=999)}) is None)
ed = ul.upsert({"kind": "edits", "name": "Militia line", "unit": 74,
                "unit_edits": {"75": {"hp": 60}, "77": {"bogus": 1}}, "tech_edits": {"222": {"time": 20}}})
check("a game line's changes", ed and ed["unit_edits"] == {"75": {"hp": 60}} and ed["tech_edits"] == {"222": {"time": 20}}, ed)
check("changes that change nothing are refused",
      ul.upsert({"kind": "edits", "unit": 74, "unit_edits": {"75": {"bogus": 1}}}) is None)
check("an unknown kind is refused", ul.upsert({"kind": "hero", "unit": 74}) is None)

print("\n=== sharing ===")
packed = ul.pack(ul.load_library())
check("the file names its format", packed["format"] == "empireforge_units_v1" and len(packed["units"]) == 2)
r = ul.import_entries(packed)
check("importing what's already there adds nothing", r == {"added": 0, "skipped": 2, "invalid": 0}, r)
other = json.loads(json.dumps(packed))
other["units"][0]["line"]["description"] = "Someone else's"
other["units"].append({"kind": "nonsense"})
r = ul.import_entries(other)
check("a different unit under a known id: added under a fresh id", r == {"added": 1, "skipped": 1, "invalid": 1}
      and len({x["id"] for x in ul.load_library()}) == 3, r)
check("a single entry imports too", ul.unpack({"kind": "line", "line": LINE}) != [])
check("delete", ul.delete(e["id"]) and not ul.delete(e["id"]) and len(ul.load_library()) == 2)

import app                                                   # noqa: E402

client = app.app.test_client()
print("\n=== the routes ===")
check("list", len(client.get("/api/unit-library").get_json()["units"]) == 2)
res = client.get(f"/api/unit-library/export?ids={ed['id']}")
check("download one, named for it", res.status_code == 200 and 'filename="Militia_line.json"' in res.headers["Content-Disposition"]
      and len(res.get_json()["units"]) == 1, res.headers.get("Content-Disposition"))
check("nothing to save: an error", client.post("/api/unit-library", json={"kind": "line"}).status_code == 400)
check("not a unit file: an error", client.post("/api/unit-library/import", json={"custom_bonuses": []}).status_code == 400)

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from retired_cards import TREE_VERSION                        # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

print("\n=== a saved line, built ===")
saved = ul.normalize_entry({"kind": "line", "line": LINE})
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = {"alias": "Yew", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
         "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
         "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
         "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
         "tree": {"units": units, "buildings": buildings + [87], "techs": techs},
         "added_lines": [dict(saved["line"], id=1)]}
dat = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), 1, draft)
line = (r.get("added_lines") or [None])[0]
check("both tiers, named as saved", line and line["names"] == ["Yew Archer", "Elite Yew Archer"], line and line.get("names"))
if line:
    U = dat.civs[1].units
    check("...with their stats", [U[u].hit_points for u in line["units"]] == [55, 70],
          [U[u].hit_points for u in line["units"]])

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
