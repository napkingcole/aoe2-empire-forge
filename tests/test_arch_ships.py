#!/usr/bin/env python3
"""Architecture reaches the Trade Cog and Transport Ship (2026-12-01).

Both carry per-architecture art in the same groups as the warships, but their
classes (2 Trade Boat, 20 Transport Boat) were missing from the architecture
copy, so every custom civ sailed the Britons' ones.  The Transport Ship's
loaded look (garrison_graphic) differs per civ too.  DAT-gated.

    venv/bin/python tests/test_arch_ships.py
"""
import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
if dat_path is None:
    print("  skip  no game DAT found")
    sys.exit(0)
import civ_appender as ca                                    # noqa: E402

TRADE_COG, TRANSPORT = 17, 545
dat = load_dat(str(dat_path))
persians = next(c for c in dat.civs if c.name == "Persians")
britons = copy.deepcopy(dat.civs[1])
ca._copy_architecture(persians, britons)

for uid, label in ((TRADE_COG, "Trade Cog"), (TRANSPORT, "Transport Ship")):
    src, dst = persians.units[uid], britons.units[uid]
    check(f"the Britons' {label} differs from the Persians' to begin with",
          list(dat.civs[1].units[uid].standing_graphic) != list(src.standing_graphic))
    check(f"{label}: standing, walking and attack art follow the architecture",
          list(dst.standing_graphic) == list(src.standing_graphic)
          and dst.dead_fish.walking_graphic == src.dead_fish.walking_graphic
          and dst.type_50.attack_graphic == src.type_50.attack_graphic)
check("the loaded Transport Ship looks like the Persians' too",
      britons.units[TRANSPORT].creatable.garrison_graphic == persians.units[TRANSPORT].creatable.garrison_graphic)

print("\n=== a ship's Look in the tree (#157) ===")
FISHING = 13
check("every architecture's Trade Cog and Transport Ship is a Look, the Britons' too",
      [len(ca.unit_skins(dat, u)) for u in (TRADE_COG, TRANSPORT)] == [10, 11]
      and all(any(s["civ"] == "British" for s in ca.unit_skins(dat, u)) for u in (TRADE_COG, TRANSPORT)),
      [len(ca.unit_skins(dat, u)) for u in (TRADE_COG, TRANSPORT)])
check("the Fishing Ship: the common one and the Chronicles civs'",
      sorted(s["civ"] for s in ca.unit_skins(dat, FISHING)) == ["Achaemenids", "British"])
check("other units keep only their renamed or Chronicles versions",
      [s["civ"] for s in ca.unit_skins(dat, 4)] == ["Achaemenids"])

import contextlib, io, json                                  # noqa: E401,E402
from pathlib import Path                                     # noqa: E402
from civ_schema import FORMAT_KEY, to_draft                  # noqa: E402
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from retired_cards import TREE_VERSION                        # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402
units_, buildings_, techs_ = json.loads((Path(__file__).resolve().parent.parent / "my_civs"
                                         / "19_Cannoneers.json").read_text(encoding="utf-8"))["tree"]
draft = to_draft({
    "format": FORMAT_KEY, "alias": "Sailors", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
    "unit_edits": {str(TRADE_COG): {"skin": "Japanese"}, str(FISHING): {"skin": "Achaemenids"}},
    "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
    "tree": {"units": units_, "buildings": buildings_, "techs": techs_}})
built = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    apply_civ_with_overrides(built, _draft_to_civ_def(draft), 1, draft)
names = [c.name for c in dat.civs]


def art(u):
    return (list(u.standing_graphic), u.dead_fish.walking_graphic,
            [(t.proceeding_graphic_id, t.working_graphic_id, t.carrying_graphic_id) for t in u.bird.tasks])


check("a Western civ's Trade Cog in the Japanese look",
      art(built.civs[1].units[TRADE_COG]) == art(dat.civs[names.index("Japanese")].units[TRADE_COG]))
check("its Fishing Ship in the Achaemenids', fishing in their art too",
      art(built.civs[1].units[FISHING]) == art(dat.civs[names.index("Achaemenids")].units[FISHING]))

print(f"\n{'FAILED: ' + str(failures) if failures else 'all passed'}")
sys.exit(1 if failures else 0)
