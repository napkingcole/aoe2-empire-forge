#!/usr/bin/env python3
"""Pin the bonus fixes from docs/AUDIT-bonus-catalog-mismaps.md.

Each of these was a silent no-op or a mismap before 2026-09-10, so the useful
assertion is "the command actually reaches the built DAT", not "the catalog says
so".  Builds one civ carrying all seven bonuses and reads the result back.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dat_reader import find_game_dat, load_dat
from civ_appender import apply_civ

failures = 0


def check(label, ok, detail=""):
    global failures
    print(f"  {'ok  ' if ok else 'FAIL'} {label}")
    if not ok:
        failures += 1
        if detail:
            print(f"       {detail}")


BONUSES = [
    # ── round 1 (2026-09-10) ──
    [76, 1],    # Villagers +5% Dark / +10% Feudal speed  — Feudal tech was missing
    [108, 1],   # Farm upgrades +125% food                — used to unlock Flemish Militia
    [302, 1],   # Ships get blacksmith armor              — Galleon was missing
    [306, 1],   # Scorpions -50% gold                     — dropped the RESERVED tech
    [342, 1],   # Careening / Dry Dock free               — dropped two RESERVED techs
    [357, 1],   # Shepherds/Herders +10% food             — was entirely inert
    [360, 1],   # Heavy Cavalry Archer in Castle, -50%    — prereq was never re-pointed
    # ── round 2 (2026-09-13) ──
    [52, 1],    # Gunpowder -20% cost      — vanilla gave 5 units +25% HP instead
    [140, 1],   # Wonders                  — "cost no wood" was never implemented
    [191, 1],   # Explosive units 2x HP    — demo ships are class 22, needed ids
    [312, 1],   # Drop-off buildings -25%  — only the Mule Cart was discounted
    # ── round 3 (2026-09-15) ──
    [339, 1],   # Buildings give food      — vanilla hit every building, incl. Houses
    # ── round 4 (2026-09-17) ──
    [67, 1],    # Ships +10/15/20% HP      — the Castle and Imperial techs were missing
    [418, 1],   # Villagers drop off +10% food   — new, the 190 "all sources" lever
    [422, 1],   # Villagers + Fishing Ships +5%  — the Danes-style combined card
    # ── round 5 (2026-09-17) ──
    [25, 1],    # TC + Dock 2x HP          — the Dock half (tech 349) was missing
    [73, 1],    # Buildings -15% wood      — the Town Center step (156) was missing
    [345, 1],   # Free villager per eco up — 4 of the 14 techs were missing
    [356, 1],   # Pastures                 — the Khitan Mill upgrades never came
]

CIV_DEF = {
    "alias": "AuditFixes",
    "bonuses": [{"id": b, "multiplier": m} for b, m in BONUSES],
    "team_bonuses": [],
}

print("=== audit fixes, end to end ===")
if find_game_dat() is None:
    print("  skip  no game DAT found")
    sys.exit(0)
dat = load_dat(find_game_dat())
n_techs_before = len(dat.techs)
apply_civ(dat, CIV_DEF, target_slot=1)

civ_techs = [(i, t) for i, t in enumerate(dat.techs)
             if i >= n_techs_before or t.civ == 1]


def cmds_of(tech):
    eid = tech.effect_id
    if not (0 <= eid < len(dat.effects)):
        return []
    return dat.effects[eid].effect_commands


all_cmds = [c for _, t in civ_techs for c in cmds_of(t)]

# ── 76: both age steps present ───────────────────────────────────────────────
speed = [c.d for c in all_cmds
         if c.type == 5 and c.a == -1 and c.b == 4 and c.c == 5]
check("bonus 76 applies two villager-speed steps, not one",
      len(speed) == 2, f"found {speed}")
check("bonus 76's steps compound to ~+10%",
      abs(speed[0] * speed[1] - 1.10) < 0.01 if len(speed) == 2 else False,
      f"product = {speed[0] * speed[1] if len(speed) == 2 else '?'}")

# ── 108: no Flemish Militia ──────────────────────────────────────────────────
flemish = [c for c in all_cmds if c.type == 2 and c.a in (1663, 1697, 1699)]
check("bonus 108 no longer unlocks the Flemish Militia",
      not flemish, f"{len(flemish)} EC_ENABLE on Flemish Pikeman units")
farm_food = [c for c in all_cmds if c.type == 6 and c.a == 69]
check("bonus 108 still grants the farm food bonus", bool(farm_food))

# ── 302: now vanilla tech 888, which covers all four hulls at +1/+1 ──────────
for uid, name in ((21, "Galley"), (442, "War Galley"), (539, "Galleon"), (1795, "Dromon")):
    got = sorted(c.d for c in all_cmds if c.type == 4 and c.a == uid and c.c == 8)
    check(f"bonus 302 arms the {name} ({uid}) +1/+1", got == [769.0, 1025.0], f"found {got}")

# ── 306 / 342: the RESERVED techs are gone, the real work remains ────────────
gold = [c for c in all_cmds if c.type == 5 and c.a in (279, 542) and c.c == 105]
check("bonus 306 still halves Scorpion gold cost", len(gold) == 2, f"found {len(gold)}")
free_naval = [c for c in all_cmds if c.type in (101, 103) and c.a in (374, 375)]
check("bonus 342 still zeroes Careening / Dry Dock", len(free_naval) >= 4,
      f"found {len(free_naval)}")

# ── 357: no longer inert ─────────────────────────────────────────────────────
livestock = [c for c in all_cmds if c.type == 6 and c.a == 216]
check("bonus 357 emits a livestock-food multiplier at all", bool(livestock),
      "this bonus was a complete no-op before the fix")
check("bonus 357 multiplies livestock food by 1.1",
      any(abs(c.d - 1.1) < 1e-6 for c in livestock),
      f"found {[c.d for c in livestock]}")

# ── 360: tech 218 can now be satisfied in the Castle Age ─────────────────────
hca = dat.techs[218]
copies = [i for i, t in civ_techs
          if any(c.type == 101 and c.a == 218 for c in cmds_of(t))]
check("bonus 360 allocated a civ-owned copy of the Khitan trigger", bool(copies),
      f"required_techs = {hca.required_techs}")

# The copy sits behind an OR-gate, so every civ in a mod shares one of 218's
# slots (see _alt_prereq_gate); follow gates down to the copies they hold.
def _via_gates(tid, depth=0):
    t = dat.techs[tid]
    if depth > 8 or not t.name.startswith("EF alt-prereq gate"):
        return {tid}
    return set().union(*(_via_gates(r, depth + 1)
                         for r in t.required_techs if r != -1))


repointed = [r for r in hca.required_techs
             if r != -1 and _via_gates(r) & set(copies)]
check("bonus 360 re-pointed tech 218 at that copy", bool(repointed),
      f"required_techs = {hca.required_techs}, copies = {copies}")
check("bonus 360 left required_tech_count alone (2 of N)",
      hca.required_tech_count == 2, f"count = {hca.required_tech_count}")
check("bonus 360 keeps Castle Age reachable (192 + trigger = 2)",
      192 in hca.required_techs and bool(repointed))

# ── 52: every gunpowder unit gets the discount, nobody gets stray HP ─────────
GUNPOWDER = (5, 36, 420, 691, 1709, 1001, 1003, 1901, 1903, 1904, 1907, 1911)
disc = {c.a for c in all_cmds if c.type == 5 and c.c == 100 and abs(c.d - 0.8) < 1e-6}
check("bonus 52 discounts every listed gunpowder unit",
      set(GUNPOWDER) <= disc, f"missing {sorted(set(GUNPOWDER) - disc)}")
stray_hp = [c.a for c in all_cmds
            if c.type == 5 and c.c == 0 and c.a in (1904, 1907, 1901, 1903, 1911)
            and abs(c.d - 1.25) < 1e-6]
check("bonus 52 no longer hands out +25% HP instead of the discount",
      not stray_hp, f"still boosting HP on {stray_hp}")

# ── 140: no wood, +50 population and limit, one Wonder at a time (#172) ─────
# The catalog's EC_ADD attribute 21 +50 changed an empty storage slot (every
# Wonder ships them typed -1), so the card did nothing in game while an older
# version of this test, which checked for that command, passed.  Read the
# built Wonders instead.
WONDERS = (182, 276, 1096, 1367, 1368, 1369, 1622)
civ = dat.civs[1]
bad = {}
for uid in WONDERS:
    u = civ.units[uid]
    st = [(r.type, r.amount, r.flag) for r in u.resource_storages]
    cost = {r.type: (r.amount, r.flag) for r in u.creatable.resource_costs if r.type != -1}
    if st != [(4, 50.0, 4), (32, 50.0, 4), (56, -1.0, 2)] or 1 in cost or cost.get(56) != (1, 0):
        bad[uid] = (st, cost)
check("bonus 140: every Wonder houses 50, raises the limit 50, costs no wood, needs the one-Wonder token",
      not bad, bad)
check("bonus 140: the civ starts with one Wonder token (resource 56 = 1.1)",
      abs(civ.resources[56] - 1.1) < 1e-6, civ.resources[56])
check("bonus 140: another civ's Wonder is untouched",
      dat.civs[2].units[276].resource_storages[0].type == -1
      and any(r.type == 1 for r in dat.civs[2].units[276].creatable.resource_costs))

# ── 191: demolition ships are class 22, so they need explicit ids ────────────
hp2 = [(c.a, c.b) for c in all_cmds if c.type == 5 and c.c == 0 and c.d == 2.0]
check("bonus 191 still covers class 35 (Petard, Flaming Camel)",
      (-1, 35) in hp2, f"found {hp2}")
for uid, name in ((527, "Demolition Raft"), (528, "Demolition Ship"),
                  (1104, "Heavy Demolition Ship"), (1911, "Grenadier")):
    check(f"bonus 191 covers the {name} ({uid})", (uid, -1) in hp2)

# ── 312: the buildings, not just the Mule Cart ───────────────────────────────
DROPOFF = (68, 129, 130, 131, 562, 563, 564, 565, 584, 585, 586, 587,
           1734, 1711, 1720, 2556, 2558, 2560)
cheap = {c.a for c in all_cmds if c.type == 5 and c.c == 100 and abs(c.d - 0.75) < 1e-6}
check("bonus 312 discounts every drop-off building",
      set(DROPOFF) <= cheap, f"missing {sorted(set(DROPOFF) - cheap)}")
check("bonus 312 still discounts the Mule Cart (vanilla tech 958)", 1808 in cheap)
check("bonus 312 still applies the upgrade-effectiveness half",
      len([c for c in all_cmds
           if c.type == 5 and c.c == 13 and c.a in (123, 218, 579, 581, 124, 220)]) >= 8)

# ── 339: only the named buildings, and the two empty slots got opened ────────
FOOD_BUILDINGS = (45, 133, 47, 51, 1189, 12, 498, 132, 20, 101, 86, 153,
                  87, 10, 14, 49, 150, 82, 1251)
fed = {c.a for c in all_cmds if c.type == 4 and c.c == 27 and abs(c.d - 55.0) < 1e-6}
check("bonus 339 feeds every named building",
      set(FOOD_BUILDINGS) <= fed, f"missing {sorted(set(FOOD_BUILDINGS) - fed)}")
check("bonus 339 no longer feeds every building via class 3",
      not any(c.type == 4 and c.c == 27 and c.a == -1 for c in all_cmds),
      "still using the class-wide command")
for uid, name in ((70, "House"), (68, "Mill"), (50, "Farm"), (109, "Town Center")):
    check(f"bonus 339 leaves the {name} ({uid}) alone", uid not in fed)
# the Krepost and Harbor ship resource_storages[2] empty; an EC can set a slot's
# amount but never its type, so they need the slot opened on the unit itself
for uid, name in ((1251, "Krepost"), (1189, "Harbor")):
    slot = dat.civs[1].units[uid].resource_storages[2]
    check(f"bonus 339 opened the {name}'s third storage slot to food",
          slot.type == 0 and slot.flag == 8, f"slot = {(slot.type, slot.amount, slot.flag)}")
check("bonus 339 did not disturb a building whose slot was already food",
      dat.civs[1].units[45].resource_storages[2].type == 0)

# ── 67: all three age steps, compounding to +20% ─────────────────────────────
ship_hp = sorted({round(c.d, 4) for c in all_cmds
                  if c.type == 5 and c.a == -1 and c.b == 22 and c.c == 0})
check("bonus 67 applies three ship-HP steps, not one", len(ship_hp) == 3, f"found {ship_hp}")
prod = 1.0
for d in ship_hp:
    prod *= d
check("bonus 67's steps compound to ~+20%", abs(prod - 1.20) < 0.01, f"product = {prod}")

# ── the drop-off family: productivity pool AND carry capacity ────────────────
prod6 = {c.a: round(c.d, 4) for c in all_cmds if c.type == 6}
check("bonus 418 multiplies Food Gathering Productivity (190)", prod6.get(190) is not None,
      f"type-6 commands: {prod6}")
check("bonus 422 multiplies Fishing Productivity (219)", prod6.get(219) is not None)
carry = [c for c in all_cmds if c.type == 5 and c.c == 14]
check("the drop-off family also raises carry capacity", len(carry) >= 12, f"found {len(carry)}")
check("carry covers fishing boats by class, not just villagers",
      any(c.a == -1 and c.b == 21 for c in carry))

# ── 25: the Dock half ────────────────────────────────────────────────────────
DOCKS = (45, 133, 47, 51, 805, 806, 807, 808)
dbl = {c.a for c in all_cmds if c.type == 5 and c.c == 0 and c.d == 2.0}
check("bonus 25 doubles Dock HP, not just Town Centers", set(DOCKS) <= dbl,
      f"missing {sorted(set(DOCKS) - dbl)}")
check("bonus 25 still doubles Town Centers", 109 in dbl)

# ── 73: the Nomad-gated Town Center step.  tech 595 discounts building classes
# then cancels it for Town Centers; tech 156 re-applies it once tech 307
# ("Shadow TC Annex") fires, which is the documented Nomad carve-out.
tc_wood = sorted(round(c.d, 4) for c in all_cmds
                 if c.type == 5 and c.a == 109 and c.c == 104)
check("bonus 73 both cancels and re-applies the TC wood discount",
      tc_wood == [0.85, 1.1765], f"found {tc_wood}")
check("…composing with the class-wide 0.85 to a net 15% off",
      abs(0.85 * 1.1765 * 0.85 - 0.85) < 0.001)
step = next((t for i, t in civ_techs if t.effect_id == dat.techs[156].effect_id
             or (0 <= t.effect_id < len(dat.effects)
                 and any(c.a == 109 and c.c == 104 and abs(c.d - 0.85) < 1e-4
                         for c in dat.effects[t.effect_id].effect_commands))), None)
check("the TC step is still gated on a completed Town Center (tech 307)",
      step is not None and 307 in step.required_techs,
      f"reqs = {step.required_techs if step else None}")

# ── 345: every economic upgrade ──────────────────────────────────────────────
# 14 vanilla eco upgrades, plus 3 more because this civ also takes 356: Pastures
# replace Horse Collar / Heavy Plow / Crop Rotation with Khitan techs at fresh
# ids, and 345 used to pay nothing for them (found in-game 2026-09-18).  The
# pairing is covered properly in tests/test_spawn_and_flags.py; here it just has
# to not be 14 any more.
spawns = [c for c in all_cmds if c.type == 7]
check("bonus 345 spawns a villager for all 14 economic upgrades, "
      "plus the 3 Pasture upgrades this civ also has",
      len(spawns) == 17, f"found {len(spawns)}")

# ── 356: Pastures must bring their own Mill upgrades ─────────────────────────
KHITAN_MILL = {"Grazing Grasslands", "Enclosures", "Livestock Husbandry"}
got = {t.name.strip("\x00") for _, t in civ_techs} & KHITAN_MILL
check("bonus 356 allocates the Khitan Mill upgrades it replaces the Mill line with",
      got == KHITAN_MILL, f"found {sorted(got)}")
check("bonus 356 still disables the vanilla Mill line",
      {14, 13, 12} <= {int(c.d) for c in
                       dat.effects[dat.civs[1].tech_tree_id].effect_commands
                       if c.type == 102})

print(f"\n{'All checks passed.' if not failures else f'{failures} check(s) failed.'}")
sys.exit(0 if not failures else 1)
