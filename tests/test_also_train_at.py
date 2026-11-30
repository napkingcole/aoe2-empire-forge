#!/usr/bin/env python3
""""Also train at": one unit trained at more buildings, Anarchy-style.

The same units, not copies: each gets one more train location, on one button
for the whole line at that building (quirk 3: an upgrade turns a button into
the next tier only when that tier trains on the same button).  An added line's
own upgrades are researched there too, as the Elite Konnik is at the Krepost;
a tree line's stay home, since the game's upgrade techs are every civ's.  At
the Monastery, the line counts as Monks (#154).  DAT-gated.

    venv/bin/python tests/test_also_train_at.py
"""
import contextlib
import io
import json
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
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(0)

from civ_overrides import apply_civ_with_overrides           # noqa: E402
from civ_schema import from_draft, to_draft                  # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

SLOT, MONASTERY, BARRACKS, RANGE, STABLE, DOCK, CASTLE = 1, 104, 12, 87, 101, 45, 82
KNIGHT, CAVALIER, PALADIN, MONK = 38, 283, 569, 125
CAVALIER_TECH = 209
SANCTITY, FERVOR, BLOCK_PRINTING, ILLUMINATION = 231, 252, 230, 233
ORTHODOXY = 30                                               # the Castle UT list's index
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]


def build(lines, unit_edits=None):
    draft = {"alias": "Templars", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
             "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
             "castle_ut": {"mode": "vanilla", "effects": [{"id": ORTHODOXY, "multiplier": 1}]},
             "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
             "tree": {"units": units, "buildings": buildings, "techs": techs}, "added_lines": lines,
             "unit_edits": unit_edits or {}}
    dat = load_dat(str(dat_path))
    with contextlib.redirect_stdout(io.StringIO()):
        r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
    return dat, r


def at(dat, uid, building):
    """(button, hotkey) of uid's train locations at building."""
    u = dat.civs[SLOT].units[uid]
    return [(tl.button_id, tl.train_time) for tl in u.creatable.train_locations if tl.unit_id == building]


def researched_at(dat, tid):
    return sorted((rl.location_id, rl.button_id) for rl in dat.techs[tid].research_locations if rl.location_id >= 0)


def buttons(dat, building, skip=()):
    """Buttons every other present unit trains on at building."""
    out = set()
    for i, u in enumerate(dat.civs[SLOT].units):
        if u is not None and u.creatable is not None and i not in skip and u.enabled:
            out |= {tl.button_id for tl in u.creatable.train_locations if tl.unit_id == building}
    return out


def on(dat, uid, attr):
    """(tech, type, value) of every HP/speed/armour command naming uid."""
    out = []
    for tid, t in enumerate(dat.techs):
        if t.civ in (-1, SLOT) and 0 <= t.effect_id < len(dat.effects):
            out += [(tid, c.type, round(c.d, 2)) for c in dat.effects[t.effect_id].effect_commands
                    if c.type in (0, 4, 5) and int(c.a) == uid and int(c.c) == attr]
    return out


def line(building, base, **kw):
    return dict({"id": 1, "building": building, "base": base, "tiers": [{"age": 3}, {"age": 4}]}, **kw)



print("=== an added line also trained at the Archery Range ===")
dat, r = build([line(BARRACKS, KNIGHT, also_at=[RANGE])])
rec = r["added_lines"][0]
t1, t2 = rec["units"]
home = at(dat, t1, BARRACKS)
there = at(dat, t1, RANGE)
check("tier 1 trains at both buildings", len(home) == 1 and len(there) == 1, (home, there))
check("...tier 2 on the same Range button (so the upgrade turns it over)",
      at(dat, t2, RANGE) == there, (at(dat, t2, RANGE), there))
check("...the same train time as at home", there[0][1] == home[0][1], (there, home))
check("...on a button nothing else at the Range uses",
      there[0][0] not in buttons(dat, RANGE, skip=rec["units"]), (there, sorted(buttons(dat, RANGE, skip=rec["units"]))))
up = rec["techs"][-1]
locs = researched_at(dat, up)
check("its upgrade is researched at both, as the Elite Konnik is",
      [b for b, _ in locs] == sorted([BARRACKS, RANGE]), locs)
check("...on another Range button than the unit's", len({btn for _, btn in locs if True}) >= 1
      and dict(locs)[RANGE] != there[0][0], locs)
check("the build reports where", rec["also_at"] and rec["also_at"][0]["building"] == RANGE, rec.get("also_at"))

print("\n=== an added line also at the Monastery counts as Monks ===")
dat, r = build([line(BARRACKS, KNIGHT, also_at=[MONASTERY])])
u = r["added_lines"][0]["units"][0]
check("Sanctity +15 HP", [x for x in on(dat, u, 0) if x[0] == SANCTITY] == [(SANCTITY, 4, 15.0)], on(dat, u, 0))
dat, r = build([line(BARRACKS, KNIGHT, also_at=[MONASTERY], as_monk=False)])
u = r["added_lines"][0]["units"][0]
check("...unless unticked", not [x for x in on(dat, u, 0) if x[0] == SANCTITY], on(dat, u, 0))

print("\n=== where it can't go ===")
dat, r = build([line(BARRACKS, KNIGHT, also_at=[DOCK])])
u = r["added_lines"][0]["units"][0]
check("a land unit isn't trained at the Dock", not at(dat, u, DOCK), at(dat, u, DOCK))
check("...and the build says so", any("Dock" in w for w in r.get("warnings", [])), r.get("warnings"))

print("\n=== a tree line: the Knight line also at the Barracks ===")
dat, r = build([], {str(KNIGHT): {"also_at": [BARRACKS]}})
k = at(dat, KNIGHT, BARRACKS)
check("the Knight trains at the Barracks", len(k) == 1, k)
check("...the Cavalier and Paladin on the same button",
      at(dat, CAVALIER, BARRACKS) == k and at(dat, PALADIN, BARRACKS) == k,
      (at(dat, CAVALIER, BARRACKS), at(dat, PALADIN, BARRACKS)))
check("...still at the Stable", len(at(dat, KNIGHT, STABLE)) == 1)
check("...on a free Barracks button",
      k and k[0][0] not in buttons(dat, BARRACKS, skip={KNIGHT, CAVALIER, PALADIN}),
      (k, sorted(buttons(dat, BARRACKS, skip={KNIGHT, CAVALIER, PALADIN}))))
check("the Cavalier upgrade stays at the Stable (every civ's tech)",
      [b for b, _ in researched_at(dat, CAVALIER_TECH)] == [STABLE], researched_at(dat, CAVALIER_TECH))
other = dat.civs[2].units[KNIGHT]
check("another civ's Knight is untouched",
      not any(tl.unit_id == BARRACKS for tl in other.creatable.train_locations))

print("\n=== an upgrade added after the Paladin trains wherever the Paladin does ===")
dat, r = build([{"id": 1, "building": STABLE, "base": PALADIN, "from": PALADIN, "tiers": [{"age": 4, "name": "Templar"}]}],
               {str(KNIGHT): {"also_at": [BARRACKS]}})
u = r["added_lines"][0]["units"][0]
check("the extension trains at the Barracks, on the Paladin's button",
      at(dat, u, BARRACKS) and at(dat, u, BARRACKS)[0][0] == at(dat, PALADIN, BARRACKS)[0][0],
      (at(dat, u, BARRACKS), at(dat, PALADIN, BARRACKS)))

print("\n=== a tree line at the Monastery counts as Monks, in this civ alone ===")


def after(dat, tid, uid, attr):
    """(type, value) of the civ's own techs that wait on tid and name uid."""
    return [(c.type, round(c.d, 2)) for t in dat.techs if t.civ == SLOT and tid in t.required_techs
            and 0 <= t.effect_id < len(dat.effects)
            for c in dat.effects[t.effect_id].effect_commands if int(c.a) == uid and int(c.c) == attr]


dat, r = build([], {str(KNIGHT): {"also_at": [MONASTERY]}})
check("the Knight takes Sanctity's +15 HP, from a tech of this civ's that waits on it",
      after(dat, SANCTITY, KNIGHT, 0) == [(4, 15.0)], after(dat, SANCTITY, KNIGHT, 0))
check("...the Paladin too", after(dat, SANCTITY, PALADIN, 0) == [(4, 15.0)])
check("...and Fervor's speed", after(dat, FERVOR, KNIGHT, 5) == [(5, 1.15)], after(dat, FERVOR, KNIGHT, 5))
shared = [c for t in (SANCTITY, FERVOR) for c in dat.effects[dat.techs[t].effect_id].effect_commands
          if int(c.a) in (KNIGHT, CAVALIER, PALADIN)]
check("never in Sanctity or Fervor themselves: every civ researches those", not shared, shared)
dat, r = build([], {str(KNIGHT): {"also_at": [MONASTERY], "as_monk": False}})
check("...unless unticked", not after(dat, SANCTITY, KNIGHT, 0), after(dat, SANCTITY, KNIGHT, 0))

print("\n=== saved with the civ ===")
keep = to_draft(from_draft({"added_lines": [line(BARRACKS, KNIGHT, also_at=[RANGE, BARRACKS, CASTLE, RANGE, "x"])]}))
check("an added line keeps its buildings, without its own, the Castle or repeats",
      keep["added_lines"][0].get("also_at") == [RANGE], keep["added_lines"][0])
ext = to_draft(from_draft({"added_lines": [{"id": 1, "building": STABLE, "base": PALADIN, "from": PALADIN,
                                            "tiers": [{"age": 4}], "also_at": [RANGE]}]}))
check("...an upgrade after a unit has none of its own (it follows its unit)",
      "also_at" not in ext["added_lines"][0], ext["added_lines"][0])
tree = to_draft(from_draft({"unit_edits": {str(KNIGHT): {"also_at": [MONASTERY], "as_monk": False}}}))["unit_edits"]
check("a tree line keeps its buildings and the Monk opt-out",
      tree.get(str(KNIGHT)) == {"also_at": [MONASTERY], "as_monk": False}, tree)
tree = to_draft(from_draft({"unit_edits": {str(KNIGHT): {"also_at": [RANGE], "as_monk": False}}}))["unit_edits"]
check("...the opt-out only matters at the Monastery", tree.get(str(KNIGHT)) == {"also_at": [RANGE]}, tree)

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
