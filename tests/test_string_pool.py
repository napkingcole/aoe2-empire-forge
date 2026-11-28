#!/usr/bin/env python3
"""The string ids every block hands out (#147).

A unit or tech takes one pool id for its name and writes fixed offsets from it
(+1000, +21000, +100000, +150000).  The custom unique units took the pool's
first ids, 69800-70738, whose +100000 is the lobby (170036 "Accept", 170037
"Decline", 170013 "Invite Only") and whose +21000 is text a mod can't
override: a civ in a high slot put its unit's text on the lobby's buttons.
Every block's derived ids must now stay out of those ranges and clear of each
other's.  Pure arithmetic, no DAT; the game's strings file, when found, also
confirms no derived id lands on its lobby text.

    venv/bin/python tests/test_string_pool.py
"""
import re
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
        print(f"  FAIL {label}" + (f" — {extra}" if extra else ""))


import civ_appender as c  # noqa: E402

P = c.CAMPAIGN_STRING_POOL
civs = c.MAX_TOTAL_CIVS
blocks = {
    "custom unique units": [c._km_uu_sid(i, k) for i in range(civs) for k in (0, 1)],
    "unique techs": [P[c.UT_POOL_OFFSET + i] for i in range(civs * c.UT_POOL_SLOTS_PER_CIV)],
    "bonus units, heroes, Chronicles": [P[i] for i in range(c.BONUS_FIXED_POOL_OFFSET,
                                                             c.CHRONICLES_UNIT_POOL_OFFSET + len(c.CHRONICLES_SIDS))],
    "tree editor": list(c.EDITOR_STRING_POOL),
}


def derived(sid):
    return {sid + o for o in c._SID_OFFSETS}


print("=== each block ===")
for name, ids in blocks.items():
    d = [x for s in ids for x in derived(s)]
    check(f"{name}: real pool ids", set(ids) <= set(P))
    bad = sorted({x for x in d for a, b in c._UNOVERRIDABLE_SIDS if a <= x <= b})
    check(f"{name}: no derived id on the lobby or the civ-picker text", not bad, bad[:6])
    check(f"{name}: no two of its own ids share a derived id", len(d) == len(set(d)))

print("\n=== between blocks ===")
names = list(blocks)
for i, a in enumerate(names):
    for b in names[i + 1:]:
        shared = {x for s in blocks[a] for x in derived(s)} & {x for s in blocks[b] for x in derived(s)}
        check(f"{a} / {b}: no shared id", not shared, sorted(shared)[:6])

print("\n=== the reported ids ===")
uu = {x for s in blocks["custom unique units"] for x in derived(s)}
check("170013 / 170036 / 170037 are nobody's", not ({170013, 170036, 170037} & uu))
check("room for every civ slot's unit and Elite", len(blocks["custom unique units"]) == civs * 2)
check(f"the tree editor keeps room for hundreds of names ({len(c.EDITOR_STRING_POOL)})",
      len(c.EDITOR_STRING_POOL) >= 400)

try:
    src = c._strings_source()
except Exception:                                            # noqa: BLE001
    src = None
if src is not None and Path(src).exists():
    print("\n=== against the game's strings ===")
    game = {}
    with open(src, encoding="utf-8") as fh:
        for line in fh:
            m = re.match(r"^(\d+)\s+\"(.*)\"", line)
            if m:
                game[int(m.group(1))] = m.group(2)
    every = {x for ids in blocks.values() for s in ids for x in derived(s)}
    lobby = sorted(x for x in every if 170000 <= x <= 170999 and x in game)
    check("no derived id is a lobby string in this game", not lobby, [(x, game[x]) for x in lobby[:4]])
    check("every name id is a real string in this game", all(s in game for ids in blocks.values() for s in ids))
else:
    print("  skip  no game strings file found")

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
