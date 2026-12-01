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

print(f"\n{'FAILED: ' + str(failures) if failures else 'all passed'}")
sys.exit(1 if failures else 0)
