"""
custom_bonus.py — user-composed civ bonus cards.

A custom card is one or more targets plus a list of stat effects:

    {"targets": [{"type": "group", "id": "archers"},
                 {"type": "unit", "id": 539, "name": "Galley"}],
     "effects": [{"attr": "range",        "op": "add", "value": 1},
                 {"attr": "pierce_armor", "op": "add", "value": 2}],
     "text":    ""}                  # optional; generated when blank

`value` is always what the player typed: a flat amount for op "add", a percent
for op "mul".  Each card becomes one civ-owned auto-fire tech (see
civ_appender._apply_custom_bonuses), so the ~189-command Effect cap applies per
card, not per civ.  A card can also be picked as a team bonus or folded into a
Custom unique tech — see team_problem / ut_problem for what those refuse.

Several targets (#76) must share a family — units, buildings and villager
jobs mix; techs mix only with techs; the Civilization target stands alone —
and a card offers only the effects EVERY target can take, so Archers + Castles
gets range but not movement speed.  Targets that overlap (Archers and Cavalry
archers, Cavalry and the Knight line) reach each unit once: see _selectors.

Cards before #76 had a single "target"; normalize reads it, and a one-target
card is still written with "target" beside "targets" so an older Empire Forge
reading a shared file keeps it.

Every mechanism here copies a vanilla precedent — nothing is invented:

  * Groups are the class lists vanilla bonuses target, e.g. Cavalry is exactly
    "C-Bonus, Cavalry +20% HP" / Bloodlines / Husbandry (12, 23, 36, 47).
  * Class targeting is a=-1, b=class — Forging, Bloodlines, Husbandry.
  * Armor/attack encode class*256 + amount; a reduction is the negated whole,
    as Forging writes -1025 on unit 1923.
  * Range also raises LOS (1) and search radius (23), as Fletching does;
    LOS also raises search radius, as Tracking does.
  * "N% faster" divides by (1 + N/100) — Aztecs "created 15% faster" is
    0.8696, "Cavalry Archers fire 25% faster" is 0.8.
"""
from __future__ import annotations

import json
import os
import re
import sys
import uuid
from pathlib import Path

from genieutils.effect import EffectCommand

_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

EC_SET       = 0
EC_RESOURCE  = 1
EC_ADD       = 4
EC_MULTIPLY  = 5
EC_TECH_COST = 101    # a=tech, b=resource (0 food 1 wood 2 stone 3 gold, -1 all), c=mode, d
EC_TECH_TIME = 103    # a=tech, b=-1, c=mode, d
TECH_SET, TECH_ADD, TECH_MUL = 0, 1, 2   # EC_TECH_COST/TIME mode (c)

# ── Targets ───────────────────────────────────────────────────────────────────
# A group selects by exactly one of:
#   classes     a=-1, b=class — how Forging, Bloodlines and Husbandry target.
#   units       an exact vanilla list (plus alternate forms), copied from the
#               game's own bonus for that group — pinned by name in the tests.
#   buildings   representatives expanded at build time to every copy and age
#               version, the way "TC Wood cost" names 20 Town Centers.
#   trained_at  resolved at build time: what THIS civ trains at that building.
#   uu          resolved at build time: this civ's unique unit, base and elite.
# kind: "unit" or "building" — decides which attributes the wizard offers.
# tab / section: where the wizard shows the tile.  icon: static/icons/units/
# file, or a Font Awesome class.
_DROP_OFF = [109, 68, 562, 584, 45, 2556, 1711, 1808]   # TC, Mill, Lumber Camp,
                                                         # Mining Camp, Dock,
                                                         # Settlement, Folwark,
                                                         # Mule Cart
GROUPS: dict[str, dict] = {
    # ── Group tab: unit types ──
    "infantry":        {"label": "Infantry",        "kind": "unit", "tab": "group", "section": "Unit types", "icon": "infantry.png",            "classes": [6, 45, 46, 50]},
    "archers":         {"label": "Archers",         "kind": "unit", "tab": "group", "section": "Unit types", "icon": "crossbowman.png",         "classes": [0, 23, 36, 44]},
    "foot_archers":    {"label": "Foot archers",    "kind": "unit", "tab": "group", "section": "Unit types", "icon": "archer.png",              "classes": [0, 44]},
    "cavalry_archers": {"label": "Cavalry archers", "kind": "unit", "tab": "group", "section": "Unit types", "icon": "cavalry_archer.png",      "classes": [36]},
    "cavalry":         {"label": "Cavalry",         "kind": "unit", "tab": "group", "section": "Unit types", "icon": "elite_conquistador.png",  "classes": [12, 23, 36, 47]},
    "melee_cavalry":   {"label": "Melee cavalry",   "kind": "unit", "tab": "group", "section": "Unit types", "icon": "knight.png",              "classes": [12, 47]},
    "foot_soldiers":   {"label": "Foot soldiers",   "kind": "unit", "tab": "group", "section": "Unit types", "icon": "spearman.png",            "classes": [6, 45, 46, 50, 0, 44]},
    "gunpowder":       {"label": "Gunpowder units", "kind": "unit", "tab": "group", "section": "Unit types", "icon": "hand_cannoneer.png",
                        # "C-Bonus, Gunpowder +25% HP" (Turks) — the fuller of
                        # the game's two gunpowder lists.
                        "units": [5, 36, 46, 420, 557, 691, 771, 773, 831, 832, 1001, 1003,
                                  1704, 1706, 1709, 1901, 1903, 1904, 1907, 1911]},
    "camels":          {"label": "Camel units",     "kind": "unit", "tab": "group", "section": "Unit types", "icon": "camel_rider.png",
                        # "C-Bonus, Camels +25% HP"
                        "units": [207, 282, 329, 330, 556, 1007, 1009, 1263, 1755, 1923]},
    "elephants":       {"label": "Elephant units",  "kind": "unit", "tab": "group", "section": "Unit types", "icon": "battle_elephant.png",
                        # "C-Bonus, Elephant resistance"
                        "units": [239, 558, 873, 875, 1120, 1122, 1132, 1134, 1744, 1746]},
    "siege":           {"label": "Siege weapons",   "kind": "unit", "tab": "group", "section": "Unit types", "icon": "mangonel.png",       "classes": [13, 35, 51, 54, 55]},
    "monks":           {"label": "Monks",           "kind": "unit", "tab": "group", "section": "Unit types", "icon": "monk.png",           "classes": [18, 43]},
    "ships":           {"label": "Ships",           "kind": "unit", "tab": "group", "section": "Unit types", "icon": "ship.png",           "classes": [2, 20, 21, 22, 53]},
    "warships":        {"label": "Warships",        "kind": "unit", "tab": "group", "section": "Unit types", "icon": "galley.png",         "classes": [22, 53]},
    # ── Group tab: by training building ──
    "barracks_units":  {"label": "Barracks units",       "kind": "unit", "tab": "group", "section": "Trained at", "icon": "barracks.png",       "trained_at": 12},
    "archery_units":   {"label": "Archery Range units",  "kind": "unit", "tab": "group", "section": "Trained at", "icon": "archery_range.png",  "trained_at": 87},
    "stable_units":    {"label": "Stable units",         "kind": "unit", "tab": "group", "section": "Trained at", "icon": "stable.png",         "trained_at": 101},
    "siege_shop_units":{"label": "Siege Workshop units", "kind": "unit", "tab": "group", "section": "Trained at", "icon": "siege_workshop.png", "trained_at": 49},
    "dock_units":      {"label": "Dock units",           "kind": "unit", "tab": "group", "section": "Trained at", "icon": "dock.png",           "trained_at": 45},
    # ── Group tab: other ──
    "military":        {"label": "Military units",  "kind": "unit", "tab": "group", "section": "Other", "icon": "fa-shield-halved",
                        # "C-Bonus, Military cost -15%" — land military; no
                        # siege or ships, as the game defines it.
                        "classes": [0, 6, 12, 23, 35, 36, 44, 47]},
    "trade":           {"label": "Trade units",     "kind": "unit", "tab": "group", "section": "Other", "icon": "trade_cart.png",
                        "units": [128, 204, 17]},                    # Trade Cart empty/full, Trade Cog
    # ── Unit tab ──
    "unique_unit":     {"label": "Unique unit",     "kind": "unit", "tab": "unit", "section": "", "icon": "unique_unit.png", "uu": True},
    # ── Villager tab ──
    "villagers":       {"label": "Villagers",       "kind": "unit", "tab": "villager", "section": "", "icon": "villager.png", "classes": [4]},
    # ── Building tab ──
    "buildings":       {"label": "All buildings",   "kind": "building", "tab": "building", "section": "", "icon": "house.png",      "classes": [3, 27, 39, 49, 52]},
    "economic":        {"label": "Economic buildings", "kind": "building", "tab": "building", "section": "", "icon": "market.png",
                        "buildings": _DROP_OFF + [84, 1021, 1754]},  # + Market, Feitoria, Caravanserai
    "drop_off":        {"label": "Drop-off sites",  "kind": "building", "tab": "building", "section": "", "icon": "lumber_camp.png",
                        # "C-Bonus, Dropsites +35 food, +10 stone", plus the
                        # Town Center, Dock and the mobile Mule Cart.
                        "buildings": _DROP_OFF},
    # Farms and churches had only single tiles (a player asked, 2026-10-10).
    # Listed, not class 49: that class also holds the Pasture's Argali and Ibex
    # and the farm drop/stack helpers, which a farm bonus must not touch.
    "farms":           {"label": "Farms and Fish Traps", "kind": "building", "tab": "building", "section": "", "icon": "farm.png",
                        "buildings": [50, 199, 1187, 1889, 1893, 1897]},   # Farm, Fish Trap, Rice Farm, Pasture x3
    "churches":        {"label": "Monasteries",     "kind": "building", "tab": "building", "section": "", "icon": "monastery.png",
                        "buildings": [104, 1806]},                         # Monastery, Fortified Church
    "military_buildings": {"label": "Military buildings", "kind": "building", "tab": "building", "section": "", "icon": "fa-flag",
                        # "C-Bonus, Military Buildings +55f"
                        "buildings": [12, 87, 101, 49, 45]},
    "defensive":       {"label": "Defensive buildings", "kind": "building", "tab": "building", "section": "", "icon": "castle.png",
                        # "C-Bonus, Towers and Castles x2 arrows": every tower
                        # (Donjon and Bombard Tower included), Castle, Krepost;
                        # plus the Fortified Outpost (2415/2417, team bonus 87),
                        # which the game classes as a plain building, not a tower.
                        "classes": [52], "buildings": [82, 1251, 2415, 2417]},
    "towers":          {"label": "Towers",          "kind": "building", "tab": "building", "section": "", "icon": "tower.png",      "classes": [52]},
    "walls":           {"label": "Walls and gates", "kind": "building", "tab": "building", "section": "", "icon": "stone_wall.png", "classes": [27, 39]},
}

# ── Tech groups ───────────────────────────────────────────────────────────────
# kind "tech".  A tech group selects by exactly one of:
#   techs         an explicit list (age advances, upgrade sets).  Resolved at
#                 build time to this civ's own copies too — a Pasture civ
#                 researches copies of the Khitan Mill techs, not the originals.
#   researched_at every tech this civ can research at that building (and its
#                 copies), age advances excluded — they have their own tiles.
#   uts           this civ's Castle and Imperial unique techs.
_FARM_UPGRADES = [14, 13, 12,             # Horse Collar, Heavy Plow, Crop Rotation
                  1014, 1013, 1012]       # their Pasture replacements
TECH_AGES = (101, 102, 103)              # Feudal, Castle, Imperial
_TG = lambda label, section, icon, **sel: {"label": label, "kind": "tech", "tab": "tech",   # noqa: E731
                                           "section": section, "icon": icon, **sel}
TECH_GROUPS: dict[str, dict] = {
    "age_feudal":     _TG("Feudal Age",   "Ages", "feudal_age.png",   techs=[101]),
    "age_castle":     _TG("Castle Age",   "Ages", "castle_age.png",   techs=[102]),
    "age_imperial":   _TG("Imperial Age", "Ages", "imperial_age.png", techs=[103]),
    "age_all":        _TG("All ages",     "Ages", "fa-hourglass-half", techs=list(TECH_AGES)),
    "techs_tc":         _TG("Town Center techs",    "Researched at", "town_center.png",    researched_at=109),
    "techs_mill":       _TG("Mill techs",           "Researched at", "mill.png",           researched_at=68),
    "techs_lumber":     _TG("Lumber Camp techs",    "Researched at", "lumber_camp.png",    researched_at=562),
    "techs_mining":     _TG("Mining Camp techs",    "Researched at", "mining_camp.png",    researched_at=584),
    "techs_market":     _TG("Market techs",         "Researched at", "market.png",         researched_at=84),
    "techs_blacksmith": _TG("Blacksmith techs",     "Researched at", "blacksmith.png",     researched_at=103),
    "techs_university": _TG("University techs",     "Researched at", "university.png",     researched_at=209),
    "techs_monastery":  _TG("Monastery techs",      "Researched at", "monastery.png",      researched_at=104),
    "techs_dock":       _TG("Dock techs",           "Researched at", "dock.png",           researched_at=45),
    "techs_barracks":   _TG("Barracks techs",       "Researched at", "barracks.png",       researched_at=12),
    "techs_archery":    _TG("Archery Range techs",  "Researched at", "archery_range.png",  researched_at=87),
    "techs_stable":     _TG("Stable techs",         "Researched at", "stable.png",         researched_at=101),
    "techs_siege":      _TG("Siege Workshop techs", "Researched at", "siege_workshop.png", researched_at=49),
    "techs_castle":     _TG("Castle techs",         "Researched at", "castle.png",         researched_at=82),
    "set_farm":         _TG("Farm upgrades",        "Upgrade sets", "farm.png",           techs=_FARM_UPGRADES),
    "set_lumber":       _TG("Lumber upgrades",      "Upgrade sets", "wood.png",           techs=[202, 203, 221]),
    "set_gold":         _TG("Gold mining upgrades", "Upgrade sets", "gold_mining.png",    techs=[55, 182]),
    "set_stone":        _TG("Stone mining upgrades","Upgrade sets", "stone_mining.png",   techs=[278, 279]),
    "set_carts":        _TG("Wheelbarrow & Hand Cart", "Upgrade sets", "villager.png",    techs=[213, 249]),
    "set_melee_attack": _TG("Melee attack upgrades", "Upgrade sets", "fa-hand-fist",      techs=[67, 68, 75]),
    "set_archer_attack":_TG("Archer attack upgrades","Upgrade sets", "fa-bullseye",       techs=[199, 200, 201]),
    "set_inf_armor":    _TG("Infantry armor",       "Upgrade sets", "infantry_pierce_armor.png", techs=[74, 76, 77]),
    "set_archer_armor": _TG("Archer armor",         "Upgrade sets", "archer_armor.png",   techs=[211, 212, 219]),
    "set_cav_armor":    _TG("Cavalry armor",        "Upgrade sets", "fa-horse-head",      techs=[81, 82, 80]),
    "set_building_armor": _TG("Masonry & Architecture", "Upgrade sets", "stone_wall.png", techs=[50, 51]),
    "set_ships":        _TG("Ship upgrades",        "Upgrade sets", "ship.png",           techs=[374, 375, 373]),
    "unique_techs":     _TG("Unique techs",         "Special", "fa-star",                 uts=True),
}
GROUPS.update(TECH_GROUPS)

# Villager jobs.  Every job is its own unit, in a male/female pair, and the
# game's own job bonuses target exactly these pairs — "Lumberjacks 15% faster"
# is 123/218, "+25% Shepherd" 590/592, Treadmill Crane 118/212.  Herders work
# Pastures only (they gather from the Pasture units), so they are not Shepherds.
# `work` names attribute 13 for this job; `icon` is a static/icons/units file,
# or a Font Awesome class where we have no art.
JOBS: dict[str, dict] = {
    "lumberjack":  {"label": "Lumberjacks",       "units": [123, 218],   "work": "gather rate",  "icon": "wood.png"},
    "farmer":      {"label": "Farmers",           "units": [214, 259],   "work": "gather rate",  "icon": "farm.png"},
    "forager":     {"label": "Foragers",          "units": [120, 354],   "work": "gather rate",  "icon": "berries.png"},
    "hunter":      {"label": "Hunters",           "units": [122, 216],   "work": "gather rate",  "icon": "boar.png"},
    "shepherd":    {"label": "Shepherds",         "units": [590, 592],   "work": "gather rate",  "icon": "sheep.png"},
    "herder":      {"label": "Herders (Pasture)", "units": [1891, 1892], "work": "gather rate",  "icon": "pasture.png"},
    "fisherman":   {"label": "Fishermen",         "units": [56, 57],     "work": "gather rate",  "icon": "fish.png"},
    "pearler":     {"label": "Pearlers",          "units": [2333, 2334], "work": "gather rate",  "icon": "fa-gem"},
    "gold_miner":  {"label": "Gold miners",       "units": [579, 581],   "work": "gather rate",  "icon": "gold_mining.png"},
    "stone_miner": {"label": "Stone miners",      "units": [124, 220],   "work": "gather rate",  "icon": "stone_mining.png"},
    "builder":     {"label": "Builders",          "units": [118, 212],   "work": "build speed",  "icon": "fa-hammer"},
    "repairer":    {"label": "Repairers",         "units": [156, 222],   "work": "repair speed", "icon": "fa-screwdriver-wrench"},
}

# ── Attributes ────────────────────────────────────────────────────────────────
# ops:    which of "add" / "mul" the attribute accepts.
# fields: attribute ids written for a plain add/mul.
# armor:  damage class for class*256 encoding (3 = pierce, 4 = melee).
# faster: "N% faster" — the multiplier is 1 / (1 + N/100).
# kinds:  target kinds the attribute makes sense for.
#
# "job" (a villager job) takes only STATELESS attributes — ones read from
# whichever unit the villager is right now, so they switch on and off cleanly
# as it changes job.  HP is stateful (current HP carries across the swap) and
# what the engine does there is untested, so it stays off until an in-game test
# says otherwise.  Cost and train time do nothing on a job: only the base
# Villager is ever trained.
_RES_COST = {"food": 103, "wood": 104, "gold": 105, "stone": 106}

# What an aura can give, and how the game writes each (task work_value_1),
# read off its own auras:
#   work rate      a fraction, multiply flag: Georgian Fortified Church 0.18
#                  farmers / 0.1 villagers, Thracian Castle 0.15
#   speed          the factor, multiply flag: Caravanserai 1.2 Trade Carts
#   attack speed   1 - 1/(1+p), multiply flag: Cao Cao (Campaign) 0.0909 =
#                  +10% (reload x 1/1.1); the Centurion's 0.1667 = +20%
#   regeneration   HP per minute: Stronghold 30, Bimaristan 75
#   attack         +N: the Strategos's +1 / +2
#   armour         116 melee, 117 pierce — no table names them; the Sparabara
#                  gives nearby units +2 on 117, the Hoplite phalanx 116
#                  (inferred, so check in game)
# "icon" is the aura's button in the unit panel (the task's gather_type), as
# the game's own auras set it: 19 armour (Clever Tactics), 21 healing (Liu
# Bei, Bimaristan), 22 attack speed (Cao Cao), 23 speed (Sun Jian, the
# Caravanserai).  The game has none for work rate or attack (20 is range).
AURA_STATS: dict[str, dict] = {
    "work_rate":    {"label": "work rate",           "attr": 13,  "pct": True, "max": 100},
    "speed":        {"label": "movement speed",      "attr": 5,   "pct": True, "max": 100, "icon": 23},
    "attack_speed": {"label": "attack speed",        "attr": 10,  "pct": True, "max": 100, "icon": 22},
    "regen":        {"label": "HP regeneration per minute", "attr": 109, "max": 300, "icon": 21},
    "attack":       {"label": "attack",              "attr": 9,   "max": 20},
    "melee_armor":  {"label": "melee armor",         "attr": 116, "max": 20, "icon": 19},
    "pierce_armor": {"label": "pierce armor",        "attr": 117, "max": 20, "icon": 19},
}
AURA_RANGE = (1, 20, 8)          # min, max, default — the game's run 3 to 16

# #133.  On-hit effects: each hit changes one stat of the target for a few
# seconds.  The game's own are a DAT task on the attacker (action 157,
# "Stinger"), switched on by Combat Ability bit 128 — the Liao Dao's bleed, the
# White Feather Guard's slow; Curare (Tupi) writes the same task from its
# script.  search_wait_time names the stat, work_value_1 the amount,
# work_value_2 the seconds:
#   damage over time  regeneration (109), in HP per MINUTE, negative: the Liao
#                     Dao's -180 for 3 s is 9 damage; Curare's -20 for 15 s, 5
#   slow              movement speed (5), a fraction: the White Feather Guard's
#                     and Bolas Rider's -0.15 for 10 s
# Both hit everything but buildings, siege and ships (class -1448), as all of
# the game's do.  The stats panel shows the one damage-over-time icon, a blood
# drop, whatever the word: the game has no poison or fire icon.
STINGERS: dict[str, dict] = {
    "dot":  {"attr": 109, "template": 1920, "max": 100, "secs": (1, 60, 15), "default": 5},   # Liao Dao
    "slow": {"attr": 5,   "template": 1959, "max": 90,  "secs": (1, 60, 10), "default": 15},  # White Feather Guard
}
DOT_KINDS = ("poison", "bleed", "burn")
_STINGER_BIT = 128


def stinger_task_value(kind: str, value: float, secs: float) -> float:
    """work_value_1 for `value` (damage per hit, or % slower) over `secs`."""
    if kind == "dot":
        return -float(value) * 60.0 / float(secs)
    return -float(value) / 100.0


def stinger_text(kind: str, value: float, secs: float, word: str | None = None) -> str:
    if kind == "dot":
        return f"each hit deals {_fmt_num(value)} {word or 'poison'} damage over {_fmt_num(secs)} seconds"
    return f"each hit slows the target {_fmt_num(value)}% for {_fmt_num(secs)} seconds"


def norm_stinger(kind: str, value, secs, word=None) -> dict | None:
    """A cleaned on-hit effect {value, secs[, kind]}, or None if it does nothing."""
    spec = STINGERS[kind]
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    lo, hi, default = spec["secs"]
    try:
        secs = float(secs if secs is not None else default)
    except (TypeError, ValueError):
        secs = default
    value = min(value, spec["max"])
    if value <= 0:
        return None
    out = {"value": int(value) if value == int(value) else value,
           "secs": int(max(lo, min(hi, round(secs))))}
    if kind == "dot":
        out["kind"] = word if word in DOT_KINDS else DOT_KINDS[0]
    return out


# Whose units an aura reaches (#170): the task's target_diplomacy, named in
# the UGC guide's xsAddAura constants — 1 "you", 2 "neutral and enemy".  The
# game's own enemy auras: Zhuge Liang slows nearby enemies (speed x0.9, range
# 10), and the Mounted Trebuchet's ground fire burns them (-120 HP a minute).
# On enemies the amount is a reduction.
AURA_WHO = {"own": 1, "enemy": 2}


def aura_task_value(stat: str, value: float, enemy: bool = False) -> tuple[float, bool]:
    """(work_value_1, multiply flag) for an aura of +`value` (% or flat), or
    of -`value` on enemies.  A reduction is the raise's encoding turned round:
    speed x(1 - p) as Zhuge Liang's 0.9; work rate -p; attack speed -p (the
    reload x(1 + p)); a flat stat -value, regeneration as the ground fire's.
    Only the speed one is the game's own; the rest are inferred."""
    p = value / 100
    if stat == "work_rate":
        return (-p if enemy else p), True
    if stat == "speed":
        return (1 - p if enemy else 1 + p), True
    if stat == "attack_speed":
        return (-p if enemy else 1 - 1 / (1 + p)), True
    return float(-value if enemy else value), False


def _aura_enemy_ok(affects: str) -> bool:
    """An enemy aura reaches whole classes or a villager job (the same unit
    ids for every civ); a group of what this civ trains means nothing there."""
    if affects.startswith("job:"):
        return affects[4:] in JOBS
    g = GROUPS.get(affects) or {}
    return g.get("kind") == "unit" and bool(g.get("classes")) and not (
        g.get("units") or g.get("trained_at") or g.get("uu") or g.get("buildings"))


def aura_affects_options() -> list[dict]:
    """Who an aura can reach: every unit group, then each villager job."""
    return ([{"id": g, "label": v["label"], "enemy": _aura_enemy_ok(g)} for g, v in GROUPS.items()
             if v["kind"] == "unit"]
            + [{"id": f"job:{j}", "label": v["label"], "enemy": True} for j, v in JOBS.items()])


def norm_aura(raw) -> dict | None:
    """{stat, value, affects, range[, who]} — one aura, as a card's effect or a
    unique unit's trait holds it; None when it can't be built.  `who` is kept
    only for enemies, so an aura saved before it reads the same."""
    if not isinstance(raw, dict):
        return None
    stat, affects = raw.get("stat"), raw.get("affects")
    if stat not in AURA_STATS or not isinstance(affects, str) or _aura_target(affects) is None:
        return None
    try:
        value = float(raw.get("value"))
    except (TypeError, ValueError):
        return None
    value = min(round(value), AURA_STATS[stat]["max"])
    if value <= 0:
        return None
    enemy = raw.get("who") == "enemy"
    if enemy and (not _aura_enemy_ok(affects) or (AURA_STATS[stat].get("pct") and value >= 100)):
        return None                              # nothing to reach, or speed x0
    lo, hi, default = AURA_RANGE
    try:
        rng = float(raw.get("range", default))
    except (TypeError, ValueError):
        rng = default
    out = {"stat": stat, "value": int(value), "affects": affects, "range": int(max(lo, min(hi, round(rng))))}
    if enemy:
        out["who"] = "enemy"
    return out


def aura_text(a: dict) -> str:
    st = AURA_STATS[a["stat"]]
    amount = f"{_fmt_num(a['value'])}{'%' if st.get('pct') else ''}"
    if a.get("who") == "enemy":
        return (f"gives nearby enemy {_aura_affects_label(a['affects'])} -{amount} {st['label']} "
                f"(range {a['range']})")
    return f"gives nearby {_aura_affects_label(a['affects'])} +{amount} {st['label']} (range {a['range']})"


def aura_tooltip(a: dict) -> str:
    """The aura button's hover in the unit panel, in the game's shape: a bold
    name, then what it does ("<b>Protector of the People<b>\\nNearby units
    regenerate hitpoints.")."""
    st = AURA_STATS[a["stat"]]
    amount = f"{_fmt_num(a['value'])}{'%' if st.get('pct') else ''}"
    whose = "enemy " if a.get("who") == "enemy" else ""
    sign = "-" if whose else "+"
    return (f"<b>Aura<b>\\nNearby {whose}{_aura_affects_label(a['affects'])}: {sign}{amount} "
            f"{st['label']} (range {_fmt_num(a['range'])}).")


def _aura_target(affects: str) -> dict | None:
    if affects.startswith("job:"):
        return {"type": "job", "id": affects[4:]} if affects[4:] in JOBS else None
    g = GROUPS.get(affects)
    return {"type": "group", "id": affects} if g and g["kind"] == "unit" else None


def _aura_affects_label(affects: str) -> str:
    t = _aura_target(affects)
    if t is None:
        return affects
    return (JOBS if t["type"] == "job" else GROUPS)[t["id"]]["label"]

# Armour class names, from the UGC guide's damage table (docs/general/
# damage_calculation.md); 41 and 60 are named from the units that carry them
# (fire ships; galleys, caravels and the other warships).  The unit editor's
# armour panel and the "bonus damage" effect offer these classes.
#
# The building classes (#208) are for bonus damage only: the armour panel
# hides them (app._ARMOUR_NOT_OFFERED), as no unit should carry them.  The
# game writes bonus damage against each, flat and as a percentage: Siege
# Engineers multiplies 22 and 26, "Gunpowder units +25% attack" 21, Sappers
# adds to 13, the Hindustanis team bonus adds to 11 and 21.  Who carries which:
# siege and villagers 11 (Ram 150, Trebuchet 250), the swordsmen and spearmen
# 21 (Long Swordsman 3), the Bombard Cannon and War Elephant 13 too, the
# Petard, Tarkan, Dromon and Rocket Cart 22 and 26 — so "against buildings"
# for a mixed target can take more than one row.
DAMAGE_CLASSES: dict[int, str] = {
    1: "Infantry", 2: "Turtle Ships", 5: "War Elephants", 8: "Cavalry", 15: "Archers",
    16: "Ships", 17: "Rams, Trebuchets, Siege Towers", 19: "Unique Units", 20: "Siege Weapons",
    23: "Gunpowder Units", 25: "Monks", 27: "Spearmen", 28: "Cavalry Archers",
    29: "Eagle Warriors", 30: "Camels", 32: "Condottieri", 34: "Fishing Ships", 35: "Mamelukes",
    36: "Heroes and Kings", 37: "Hussite Wagons", 38: "Skirmishers", 41: "Fire Ships", 60: "Warships",
    11: "All Buildings", 21: "Standard Buildings", 13: "Stone Defenses", 22: "Walls & Gates",
    26: "Castles",
}

ATTRS: dict[str, dict] = {
    "hp":            {"label": "HP",               "ops": ("add", "mul"), "fields": [0],         "kinds": ("unit", "building")},
    "melee_armor":   {"label": "melee armor",      "ops": ("add",),       "field": 8, "armor": 4, "kinds": ("unit", "building", "job")},
    "pierce_armor":  {"label": "pierce armor",     "ops": ("add",),       "field": 8, "armor": 3, "kinds": ("unit", "building", "job")},
    "melee_attack":  {"label": "melee attack",     "ops": ("add",),       "field": 9, "armor": 4, "kinds": ("unit", "job")},
    "pierce_attack": {"label": "pierce attack",    "ops": ("add",),       "field": 9, "armor": 3, "kinds": ("unit", "building")},
    # Bonus damage against one armour class (a Discord request, 2026-11-18):
    # the same packed attack, its class picked from DAMAGE_CLASSES.  Flat goes
    # either way: a minus past the unit's own bonus is a penalty, as the game's
    # Hand Cannoneer has -10 vs Condottieri (261 negative entries ship).  A
    # percentage only raises it — vanilla multiplies bonus damage 697 times,
    # never by under 1 ("+20/30/40% Cav bonus damage" is x1.20, x1.11, x1.05).
    "bonus_damage":  {"label": "bonus damage",     "ops": ("add", "mul"), "field": 9, "damage_class": True,
                      "kinds": ("unit", "building")},
    "range":         {"label": "range",            "ops": ("add",),       "fields": [12, 1, 23], "kinds": ("unit", "building")},
    "los":           {"label": "line of sight",    "ops": ("add",),       "fields": [1, 23],     "kinds": ("unit", "building", "job")},
    "speed":         {"label": "movement speed",   "ops": ("mul",),       "fields": [5],         "kinds": ("unit", "job")},
    "attack_speed":  {"label": "attack speed",     "ops": ("mul",),       "fields": [10], "faster": True, "kinds": ("unit", "building")},
    # #148.  How long into the attack animation the hit lands or the shot
    # leaves: attribute 41, Frame Delay, in frames of that unit's own
    # animation (Archer 15, Cavalry Archer 35).  A percentage multiplies each
    # unit's own frames, so one card fits every unit.  No game effect writes
    # 41 — whether a multiply reaches it is for the game to show.
    "attack_delay":  {"label": "attack delay",     "ops": ("mul",),       "fields": [41],        "kinds": ("unit",)},
    "train_speed":   {"label": "train speed",      "ops": ("mul",),       "fields": [101], "faster": True, "kinds": ("unit",)},
    "build_speed":   {"label": "build speed",      "ops": ("mul",),       "fields": [101], "faster": True, "kinds": ("building",)},
    "cost":          {"label": "cost",             "ops": ("mul",),       "fields": [103, 104, 105, 106], "kinds": ("unit", "building")},
    # What a unit costs, replaced (2026-10-24, a player's request): one effect
    # per resource, at most two (_COST_SET_MAX), the way the game's own do it —
    # Corvinian Army (Magyar Huszar gold -> food) and Hussite Reforms (Monk
    # gold -> food) EC_SET the old resource's cost to 0 first, then the new.
    # The build zeroes every resource the card doesn't name (_plain_commands).
    "cost_set":      {"label": "cost, replaced",   "ops": ("set",), "positive": True, "max": 2000,
                      "fields": [], "kinds": ("unit", "building")},
    # A building that generates a resource, as the Feitoria does (2026-10-24,
    # a player's request): N per minute, one resource per effect.  The build
    # gives the buildings a generate task and this civ the rate (see the
    # "trickle" resolver in civ_appender); other civs' copies make nothing.
    # A villager job too (#113): the Puru stone miners' food, all in the DAT —
    # a generate task aimed at what the job works on, so it runs only while
    # working (Paper Money and the Portuguese foragers are the same task, added
    # by the game's script).
    "trickle":       {"label": "generates per minute", "ops": ("add",), "positive": True, "max": 300,
                      "fields": [], "kinds": ("building", "job")},
    "regen":         {"label": "HP regeneration per minute", "ops": ("add",), "fields": [109], "kinds": ("unit", "building")},
    # On a building, attribute 13 is how fast it trains and researches — as
    # Conscription, Chivalry, Perfusion and the Goths', Huns' and Britons' team
    # bonuses write it, on every age form of the building.
    "work_rate":     {"label": "work rate",        "ops": ("mul",),       "fields": [13],        "kinds": ("unit", "job", "building")},
    # +N or +N% (#188): a percentage keeps its worth after Wheelbarrow and
    # Hand Cart, which multiply (x1.27, x1.5), as the Spartans' x1.1 does.
    "carry":         {"label": "carry capacity",   "ops": ("add", "mul"), "fields": [14],        "kinds": ("unit", "job")},
    # Food in a Farm (#191): player resources, not a unit field.  36 is a
    # farm's food and 69 the multiplier on what Horse Collar, Heavy Plow and
    # Crop Rotation add (they add 75/125/175 x resource 69); 237 is the
    # Folwark's tenth, refreshed after every change as those techs do.  A
    # percentage is the Chinese team bonus exactly (effect 240), Pastures (288)
    # included; a flat amount is the farm techs' add.  Farms only (FARM_FOOD).
    "farm_food":     {"label": "farm food",        "ops": ("add", "mul"), "fields": [],          "kinds": ("building",),
                      "max": 1000},
    "garrison":      {"label": "garrison space",   "ops": ("add",),       "fields": [2],         "kinds": ("unit", "building")},
    # Population a building supports (#64): attribute 21, the amount of its
    # first resource storage — vanilla's "Houses +5 pop" and Chinese "Town
    # Centers support 15 population".  Only means population when that slot is
    # population, so it is written per building, never class-wide (a Farm's
    # slot is its food); see POP_SPACE_SKIP_CLASSES and pop_space_ok.
    "pop_space":     {"label": "population space", "ops": ("add",), "positive": True, "max": 200,
                      "fields": [21], "per_building": True, "kinds": ("building",)},
    # #67.  Written per unit, only on units that have the stat, as ADDs so
    # cards stack (vanilla adds blast radius: Logistica, Greek Fire, Warwolf);
    # a reduction is clamped to the unit's own value — "-1 minimum range" on
    # a Skirmisher (1) is -1, on an Archer (0) nothing.  "No minimum range" is
    # Andean Sling's SET to 0.
    "min_range":     {"label": "minimum range", "ops": ("add",), "max": 10, "unit_field": "min_range",
                      "fields": [20], "kinds": ("unit", "building")},
    "no_min_range":  {"label": "no minimum range", "ops": ("set",), "novalue": True, "unit_field": "min_range",
                      "fields": [20], "kinds": ("unit", "building")},
    "blast_radius":  {"label": "blast radius", "ops": ("add",), "max": 5, "unit_field": "blast_width",
                      "fields": [22], "kinds": ("unit", "building")},
    # #86.  Percentage POINTS, as vanilla writes it: the Huns' "Trebuchets +35%
    # accuracy" is an ADD of 35 to attribute 11.  Per unit like the two above,
    # and `ceiling` keeps a unit at or under 100% — vanilla never goes past it
    # (Thumb Ring and Warwolf SET 100), so what the engine does there is untested.
    # #138.  Melee damage sent back to the attacker, in percent; written as
    # a fraction, as Lamellar Armor ADDs 0.25 to attribute 118 for "reflect
    # 25% melee damage".  Melee only (UGC guide); no unit ships with any.
    "reflect":       {"label": "melee damage reflected", "ops": ("add",), "positive": True, "pct": True,
                      "max": 100, "fraction": True, "fields": [118], "kinds": ("unit",)},
    "accuracy":      {"label": "accuracy", "ops": ("add",), "max": 100, "pct": True, "ceiling": 100,
                      "unit_field": "accuracy_percent", "fields": [11], "kinds": ("unit", "building")},
    # #114/#111.  Extra shots: attribute 102 (projectiles fired) and 107 (the
    # most it can fire), ADDed together as every vanilla one does — Bolt
    # Magazine, Yasama, Hul'che Spearthrowers, "Navy +1 projectile".  Per unit,
    # only units that fire a projectile, so a card on the Unique unit skips a
    # melee one.  A unit with no secondary projectile repeats its own, as the
    # Longship, Organ Gun and Turtle Ship already do.
    "projectiles":   {"label": "projectiles", "ops": ("add",), "positive": True, "max": 20,
                      "unit_field": "total_projectiles", "unit_part": "creatable",
                      "fields": [102, 107], "kinds": ("unit", "building")},
    # #111.  How far a melee unit reaches: its range, attribute 12, which the
    # Kamayuk and Steppe Lancer (1), Hoplite (0.5) and Phalangite (1.8) ship
    # with.  No vanilla effect grants it to a unit at 0, so that is inferred.
    # Melee units only — on a ranged one it would be "range", which also
    # widens line of sight.
    "reach":         {"label": "melee reach", "ops": ("add",), "max": 3, "unit_field": "max_range",
                      "fields": [12], "kinds": ("unit",)},
    # #103.  An aura: nearby units get a stat while they stand in range.  The
    # game's own are DAT tasks (action 155) on the source, switched on by
    # Combat Ability bit 32 — the Caravanserai, Centurion, Thracian Castle;
    # Thracians and Delian League switch theirs on with an EC_SET of 63.  One
    # effect carries its stat (AURA_STATS), who it reaches (`affects`, a unit
    # group or villager job) and its range.  See the "aura" resolver.
    "aura":          {"label": "aura", "ops": ("add",), "positive": True, "aura": True,
                      "fields": [], "kinds": ("unit", "building", "job")},
    # #133.  On hit: damage over time (the player names it poison, bleed or
    # burn) and a slow.  Tasks on the units (the build), switched on by the
    # card — see STINGERS and the "stinger" resolver.  Units only.
    "dot":           {"label": "damage over time", "ops": ("add",), "positive": True, "stinger": True,
                      "fields": [], "kinds": ("unit",)},
    "slow":          {"label": "slows on hit", "ops": ("add",), "positive": True, "stinger": True,
                      "pct": True, "fields": [], "kinds": ("unit",)},
    # #164.  Gathered resources go straight to the stockpile, as the Khmer
    # farmers' do: Combat Level Flag 1 on the job's gather tasks — what the
    # game's script writes for Khmer farmers (Effects.xs patchKhmerNoDropsite)
    # and what the Villager's and Mule Cart's own pickup tasks ship with.  A
    # task field no effect command reaches, so it is written onto this civ's
    # units by the build (`dat_only`): from the start only, never a team
    # bonus or a unique tech.  Other resources than farm food inferred; check
    # in game.
    "no_drop_off":   {"label": "no drop-off needed", "ops": ("set",), "novalue": True, "dat_only": True,
                      "fields": [], "kinds": ("job",)},
    # ── Techs ── (EC_TECH_COST / EC_TECH_TIME; see tech_effect_commands)
    "tech_cost":     {"label": "cost",             "ops": ("mul", "add"),                        "kinds": ("tech",)},
    "research_speed":{"label": "research speed",   "ops": ("mul",), "faster": True,             "kinds": ("tech",)},
    # Valueless.  "Free" is free AND instant, as the game's own free techs are
    # (Bulgarians, Lithuanians/Poles) — _free_tech_cmds writes exactly this.
    "free":          {"label": "free and instant", "ops": ("set",), "novalue": True,            "kinds": ("tech",)},
    "instant":       {"label": "instant research", "ops": ("set",), "novalue": True,            "kinds": ("tech",)},
    # ── Civilization ── (#65)  Resource 32 "Bonus Population Cap": population
    # on top of the lobby's limit — exactly what vanilla's "+10 population in
    # Imperial Age" (tech 406) adds.  Flat and positive only: the lobby limit
    # is a game setting no resource exposes, so a percentage would be a guess,
    # and nothing in vanilla ever lowers resource 32.
    "pop_cap":       {"label": "population limit", "ops": ("add",), "positive": True, "max": 1000,
                      "kinds": ("civ",)},
    # One-time resources, built the way vanilla's are (see civ_steps): at the
    # start ("+100 stone", or the Chinese "-200 food" penalty) or on reaching
    # an age ("+200 wood in age2").  A negative amount only at the start —
    # vanilla never takes resources away on age-up.
    "resources":     {"label": "resources", "ops": ("add",), "max": 10000, "kinds": ("civ",)},
    # Conversion (#67) is player-level.  Your Monks: resources 176/177, the
    # monk-seconds before a conversion can happen / is forced — Inquisition
    # takes 1 off both.  Your units resisting enemy Monks: 178/179 — Faith
    # adds 4 to both.  Same amount on both, as those do.
    "convert_time":  {"label": "monk conversion time", "ops": ("add",), "max": 10, "kinds": ("civ",)},
    "convert_resist": {"label": "conversion resistance", "ops": ("add",), "positive": True, "max": 10,
                       "kinds": ("civ",)},
    # High ground (#168), player-wide as the game's own are — no per-unit
    # field exists, and nothing changes speed with elevation.  Resource 211
    # adds to the x1.25 damage from higher ground (Tatars +0.25, card 95);
    # 273 is damage taken when attacked from lower ground (Georgians -0.15,
    # card 320); 272 damage taken from higher ground (Macedonians -0.1).
    "high_ground_attack":  {"label": "damage from higher ground", "ops": ("add",), "positive": True, "max": 100,
                            "pct": True, "kinds": ("civ",)},
    "high_ground_defense": {"label": "less damage taken on higher ground", "ops": ("add",), "positive": True,
                            "max": 90, "pct": True, "kinds": ("civ",)},
    "low_ground_defense":  {"label": "less damage taken from higher ground", "ops": ("add",), "positive": True,
                            "max": 90, "pct": True, "kinds": ("civ",)},
}
# Attribute -> (resource, sign): what a high-ground card adds, in fractions.
_ELEVATION_RES = {"high_ground_attack": (211, 1), "high_ground_defense": (273, -1), "low_ground_defense": (272, -1)}
_ELEVATION_TEXT = {"high_ground_attack": "Units deal +{n}% damage from higher ground",
                   "high_ground_defense": "Units take -{n}% damage when on higher ground",
                   "low_ground_defense": "Units take -{n}% damage from enemies on higher ground"}

CIV_RESOURCES = ("food", "wood", "stone", "gold", "each")
_RES_INDEX = {"food": 0, "wood": 1, "stone": 2, "gold": 3}
_STARTING_RES = 91                     # 91-94 Starting Food/Wood/Stone/Gold
_TC_SPAWN, _TC_EXISTS = 639, 307       # "Town Center Spawn", "Shadow TC Annex" (Nomad-safe)

# Civilization cards can wait for an age, as vanilla's "+10 population in
# Imperial Age" does.  Absent = from the start.
CIV_AGES = {101: "Feudal", 102: "Castle", 103: "Imperial"}
_POP_CAP_RESOURCE = 32
# Farm food (#191): what a target must be, and the resources it writes.
FARM_FOOD_UNITS = frozenset({50, 1187})                  # Farm, Rice Farm
_FARMISH = frozenset(GROUPS["farms"]["buildings"])      # ...and the rest of the Farms group
_FARM_FOOD, _FARM_FOOD_MULT, _FOLWARK_SHARE, _PASTURE_FOOD = 36, 69, 237, 288


def farm_food_ok(ids) -> bool:
    """Farm food fits a target of farms: a Farm or Rice Farm among them, and
    nothing that isn't a farm (a Fish Trap's food is another resource)."""
    ids = set(ids)
    return bool(ids & FARM_FOOD_UNITS) and ids <= _FARMISH


def _building_ids(targets) -> set[int]:
    """The building ids a card's targets name; -1 for a class-wide group,
    which reaches more than its list."""
    out: set[int] = set()
    for t in targets:
        if t["type"] == "group":
            g = GROUPS.get(t["id"]) or {}
            out |= set(g.get("buildings", ())) | ({-1} if g.get("classes") else set())
        elif t["type"] == "unit":
            out.add(int(t["id"]))
        else:
            out.add(-1)
    return out


def farm_food_commands(eff: dict) -> list:
    v = float(eff["value"])
    if eff["op"] == "mul":
        m = 1 + v / 100
        cmds = [EffectCommand(type=EC_RESOURCE, a=_FARM_FOOD, b=0, c=_FARM_FOOD, d=m),
                EffectCommand(type=EC_RESOURCE, a=_PASTURE_FOOD, b=0, c=_PASTURE_FOOD, d=m),
                EffectCommand(type=6, a=_FARM_FOOD_MULT, b=-1, c=-1, d=m)]
    else:
        cmds = [EffectCommand(type=EC_RESOURCE, a=_FARM_FOOD, b=1, c=-1, d=v)]
    return cmds + [EffectCommand(type=EC_RESOURCE, a=_FOLWARK_SHARE, b=0, c=_FARM_FOOD, d=0.1)]

# ── When a card takes effect ─────────────────────────────────────────────────
# card["when"], optional — absent = from the start, as every card before it:
#   {"age": 102}                     from the Castle Age
#   {"steps": True}                  grows each age: every effect carries
#                                    "steps" {"0"|"101"|"102"|"103": TOTAL}
#   {"building": 68, "building_name": "Mill"}   once the first Mill is built
#   {"tech": 47, "tech_name": "Chemistry"}      once Chemistry is researched (#144)
# A building and a tech combine with either, and with each other: each is one
# more prerequisite of the card's techs, as vanilla's "C-Bonus" techs that
# wait on a researched tech do.  Each step is one civ-owned auto-fire tech
# whose prerequisites are the age and/or the building's marker, which is how
# vanilla writes them: Vietnamese "+2% arc HP feudal/castle/imp" (642-644) and
# Malians "inf +1 armor feudal/castle/imp" (591-593) are one tech per age, each
# adding THAT age's increment.  The player types totals; card_steps works out
# the increments (a ratio for percentages, which compound).
STEP_AGES = (0, 101, 102, 103)          # 0 = the start (Dark Age)

# "Per relic" (#112): {"relics": N} — the card's effects once per relic the
# player holds, up to N.  Vanilla's Lithuanian "+1 attack per relic" (techs
# 699-702) is the shape: a chain of auto-fire techs, the first needing the Dark
# Age and a Monastery built, each later one the step before; tech k "costs" k
# relics (resource 7).  The game takes a step back when relics are lost (the
# user, 2026-11-18) — nothing in the DAT does that, so it's the engine's.
RELIC_RESOURCE = 7
RELIC_MAX = 10
_DARK_AGE = 104
_MONASTERY = 104                        # the building, whose marker is tech 107
AGE_NAMES = {0: "Dark", **CIV_AGES}

# "Once a X is built": a building's "initiates tech" (unit.building.tech_id)
# fires a marker tech when the first one completes — the age-ups wait on these.
# All are civ -1 with no prerequisites (checked against the DAT 2026-10-15).
# The marker shown is vanilla's; the build reads the civ's own unit, so a
# building whose marker moved still works.  Curated, not swept: a Town
# Center's fires for the starting one.  Houses, towers, walls and the Wonder
# have none; the towers and the Outpost get one of this civ's own from the build
# (marker None here, MADE_TRIGGERS; #123).
TRIGGER_BUILDINGS: dict[int, tuple[str, int | None]] = {
    68:   ("Mill", 110),            # Folwark too: same marker
    562:  ("Lumber Camp", 258),
    584:  ("Mining Camp", 282),
    50:   ("Farm", 109),            # Fish Trap and Pasture too: same marker
    12:   ("Barracks", 122),
    87:   ("Archery Range", 132),
    101:  ("Stable", 130),
    49:   ("Siege Workshop", 138),
    103:  ("Blacksmith", 106),
    84:   ("Market", 128),
    104:  ("Monastery", 107),
    45:   ("Dock", 108),
    209:  ("University", 146),
    82:   ("Castle", 266),
    1251: ("Krepost", 292),
    1665: ("Donjon", 291),
    2556: ("Settlement", 1357),
    1808: ("Mule Cart", 933),
    598:  ("Outpost", None),
    79:   ("Tower", None),
    236:  ("Bombard Tower", None),
}
# The buildings that fire the marker the build makes: a Tower is any of the
# three (a Guard Tower is what the button builds after the upgrade).
MADE_TRIGGERS: dict[int, tuple[int, ...]] = {
    598: (598,),
    79:  (79, 234, 235),
    236: (236,),
}

COST_RESOURCES = ("all", *_RES_COST)
# A unit has three cost slots, one usually population (quirk 14): two
# resources at most, as every vanilla unit.
_COST_SET_MAX = 2

# Alternate forms of one unit that no EC_UPGRADE connects — packing, stance
# switches and dismounting swap the unit for a different id.  A card on one form
# must reach the others, or "Trebuchet +100 HP" only holds while it's packed.
# The FIRST id is the one the picker shows (it has tree art), under `label`;
# the rest are hidden from the picker and reached through this table.
FORMS: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("Trebuchet",    (331, 42)),           # packed / unpacked
    ("Ratha",        (1759, 1738)),        # ranged / melee stance
    ("Elite Ratha",  (1761, 1740)),
    ("Konnik",       (1225, 1254, 1252)),  # mounted / dismounted
    ("Elite Konnik", (1227, 1255, 1253)),
    ("War Chariot",  (1962, 1980)),        # focus fire / barrage — vanilla
                                           # "Siege +10% movement" lists both
)

# Kept out of the single-unit picker.  Villager's gathering forms (lumberjack,
# farmer, ...) are separate units no upgrade links; the Villager tab covers
# them, all at once or job by job.  Plus every non-representative form above.
PICKER_HIDDEN: frozenset[int] = frozenset(
    {83, 293} | {uid for _, ids in FORMS for uid in ids[1:]})
PICKER_NAMES: dict[int, str] = {ids[0]: label for label, ids in FORMS}

# Buildings kept out of the picker because another tile already reaches them.
# Harbor (1189) is the Malay Dock: Thalassocracy upgrades Docks into it, so the
# Dock's upgrade line covers it and a separate tile only invites confusion.
PICKER_HIDDEN_BUILDINGS: frozenset[int] = frozenset({1189})

# Buildings the tree data has no node for, offered anyway: id -> (name, the
# building icon index for aoe2techtree's img/Building/).  The Fortified
# Outpost (2415/2417) is the Outpost upgraded through the Macedonians' team
# bonus (team bonus 87 here); the game's strings name it, the tree data doesn't.
PICKER_EXTRA_BUILDINGS: dict[int, tuple[str, int]] = {2415: ("Fortified Outpost", 116)}

# Buildings a card means EXACTLY, not with their upgrade line.  A building
# target normally reaches every age version of it, and the game builds the
# Fortified Outpost as an upgrade of the Outpost, so without this the tile
# and Defensive buildings also reached plain Outposts (user's call,
# 2026-10-19: the fortified one only).
EXACT_BUILDINGS: dict[int, frozenset[int]] = {
    2415: frozenset({2415, 2417}), 2417: frozenset({2415, 2417}),
}


def with_forms(unit_ids: set[int]) -> set[int]:
    """unit_ids plus every alternate form of any of them."""
    out = set(unit_ids)
    for _, ids in FORMS:
        if out.intersection(ids):
            out.update(ids)
    return out


# ── What each target can actually take ──────────────────────────────────────
# ATTRS' `kinds` only says unit / building / job, so every unit was offered
# every unit effect: garrison space on Villagers (a user spotted it), range on
# a Champion, pierce attack on a Knight.  These effects change a stat the unit
# must already have, so a target offers one only when some unit it reaches has
# that stat in the DAT.  Effects not listed here (HP, armour, LOS, speed, cost,
# regeneration, train/build speed) apply to anything of the right kind.
#
# carry / work rate: a task that moves a resource (resource_in/out set) is a
# gatherer or trader — every villager job, Fishing Ship, Trade Cart and Cog —
# and a Monk's heal task (action 105) is the other thing attribute 13 speeds up.
_HEAL_ACTION = 105

# Population space: walls, gates and palisades never get it, at the user's
# call (#64) — every segment would become a house.  A building qualifies when
# its first resource storage is population (type 4) or empty (-1; the build
# turns it into a population slot).  Anything else stores something else
# there: a Farm its food, an Outpost resource 508.
# Farms (class 49) never either: their first slot is food, and the one that
# looked empty is the Pasture's construction stage.
POP_SPACE_SKIP_CLASSES = frozenset({27, 39, 49})    # walls, gates, farms
_POP_STORAGE = 4
_TARGETED_ONLY = 3                     # blast attack level: no splash
_UNITS_ONLY = 2                        # ...splash on units, not trees or resources
_BLAST_LEVEL = 44                      # attribute: Blast Attack Level


# The Fortified Church reaches a custom civ only by UPGRADING the Monastery
# (card 316), and a +5 blast card on it never showed on a built church in game
# (2026-10-10) while the Castle's did.  Not offered until that is understood.
_NO_BLAST_UNITS = frozenset({1806})


def _splashes(u) -> bool:
    """Has a blast attack — even at width 0 (Warwolf widens the Trebuchet's).

    Only on something that attacks: a building with no attack keeps the default
    blast level, which read as a blast attack, so every Farm, Monastery and
    Wonder was offered a blast radius that could never do anything."""
    return (bool(u.type_50) and (u.type_50.blast_attack_level & 3) != _TARGETED_ONLY
            and any(a.amount > 0 for a in u.type_50.attacks)
            and getattr(u, "id", -1) not in _NO_BLAST_UNITS)


def pop_space_ok(u) -> bool:
    return (u is not None and u.type == 80 and u.class_ not in POP_SPACE_SKIP_CLASSES
            and bool(u.resource_storages) and u.resource_storages[0].type in (_POP_STORAGE, -1))


_BUILD_ACTION, _REPAIR_ACTION = 101, 106


GATHER_ACTIONS = (5, 110)              # gather, and hunt / chop


def _moves_resources(u) -> bool:
    return bool(u.bird) and any(t.resource_in >= 0 or t.resource_out >= 0 for t in u.bird.tasks)


def _attack(u, cls: int) -> bool:
    return bool(u.type_50) and any(a.class_ == cls and a.amount > 0 for a in u.type_50.attacks)


_COMBAT_ABILITY = 63
_AURA_BIT = 32
# "Bulk volley release": every projectile leaves at once.  Without it the
# first goes and the rest follow a moment later.  The units Bolt Magazine and
# Hul'che give extra shots carry it (Archer, Skirmisher lines, Genitour), as
# do the Mounted Crossbowman and Kipchak; the Longbowman and Cavalry Archer
# don't, so an extra-projectiles card adds it — to units only: towers and
# Castles fire one after another, as Yasama's do (the user, 2026-11-18).
_VOLLEY_BIT = 16

_CAPABLE = {
    "garrison":      lambda u: (u.garrison_capacity or 0) > 0,
    "range":         lambda u: bool(u.type_50) and u.type_50.max_range > 0,
    "melee_attack":  lambda u: _attack(u, 4),
    "pierce_attack": lambda u: _attack(u, 3),
    "bonus_damage":  lambda u: bool(u.type_50) and any(a.amount > 0 for a in u.type_50.attacks),
    "attack_speed":  lambda u: bool(u.type_50) and u.type_50.reload_time > 0
                               and any(a.amount > 0 for a in u.type_50.attacks),
    "carry":         _moves_resources,
    "attack_delay":  lambda u: bool(u.type_50) and (u.type_50.frame_delay or 0) > 0
                               and any(a.amount > 0 for a in u.type_50.attacks),
    "no_drop_off":   lambda u: bool(u.bird) and any(t.action_type in GATHER_ACTIONS and t.resource_in >= 0
                                                    for t in u.bird.tasks),
    # A building generates all the time; a villager job only while gathering,
    # so Builders and Repairers have nothing to aim it at.
    "trickle":       lambda u: u.type == 80 or _moves_resources(u),
    # Something to replace: it costs a resource now.
    "cost_set":      lambda u: bool(u.creatable) and any(
                         r.flag and r.type in (0, 1, 2, 3) and r.amount > 0 for r in u.creatable.resource_costs),
    "pop_space":     pop_space_ok,
    "min_range":     lambda u: bool(u.type_50) and u.type_50.min_range > 0,
    "no_min_range":  lambda u: bool(u.type_50) and u.type_50.min_range > 0,
    "blast_radius":  _splashes,
    "projectiles":   lambda u: bool(u.type_50) and bool(u.creatable) and u.type_50.projectile_unit_id >= 0
                               and u.type_50.max_range > 0 and any(a.amount > 0 for a in u.type_50.attacks),
    "reach":         lambda u: bool(u.type_50) and u.type != 80 and u.type_50.projectile_unit_id < 0
                               and any(a.amount > 0 for a in u.type_50.attacks),
    # Ranged and with an attack, or there is nothing to miss.
    "accuracy":      lambda u: bool(u.type_50) and u.type_50.max_range > 0
                               and any(a.amount > 0 for a in u.type_50.attacks),
    # Gathering, healing, building or repairing: Builders and Repairers move no
    # resources, and the filter hid their work rate (#119).
    "work_rate":     lambda u: _moves_resources(u) or (
                         bool(u.bird) and any(t.action_type in (_HEAL_ACTION, _BUILD_ACTION, _REPAIR_ACTION)
                                              for t in u.bird.tasks)),
}


def _target_members(dat, entries) -> dict[str, tuple[str, set[int] | None]]:
    """target key -> (kind, the unit ids it reaches, or None for "Unique unit").

    `entries` is (key, kind, id or ids) for the composer's individual units,
    buildings and lines ("unit:38", "building:68", "line:74"); groups and
    villager jobs are added
    here.  Membership is the catalog-time view, from the template civ: class
    groups take every trainable unit (or building) of the class, "trained at"
    groups what trains there, and "Unique unit" — resolved per civ at build
    time — is left unfiltered."""
    units = dat.civs[1].units
    trainable = [(i, u) for i, u in enumerate(units) if u is not None and u.creatable
                 and any(l.unit_id > 0 for l in u.creatable.train_locations)]

    def members(kind, g) -> set[int] | None:
        if g.get("uu"):
            return None
        ids = set(with_forms(set(g.get("units", ())))) | set(g.get("buildings", ()))
        classes = set(g.get("classes", ()))
        if kind == "building":
            ids |= {i for i, u in enumerate(units) if u is not None and u.class_ in classes
                    and u.type == 80}
        else:
            ids |= {i for i, u in trainable if u.class_ in classes}
        if "trained_at" in g:
            ids |= {i for i, u in trainable
                    if any(l.unit_id == g["trained_at"] for l in u.creatable.train_locations)}
        return ids

    out = {key: (kind, with_forms(set(tid) if isinstance(tid, (set, frozenset, list, tuple)) else {tid}))
           for key, kind, tid in entries}
    for gid, g in GROUPS.items():
        if g["kind"] in ("unit", "building"):
            out[f"group:{gid}"] = (g["kind"], members(g["kind"], g))
    for jid, j in JOBS.items():
        out[f"job:{jid}"] = ("job", set(j["units"]))
    return out


def allowed_attrs(dat, entries: list[tuple[str, str, int]]) -> dict[str, list[str]]:
    """target key -> the effect ids that do something for it (see _target_members)."""
    units = dat.civs[1].units

    def real(uid):
        return units[uid] if 0 <= uid < len(units) else None

    trainable = [(i, u) for i, u in enumerate(units) if u is not None and u.creatable
                 and any(l.unit_id > 0 for l in u.creatable.train_locations)]

    # A building works if something trains or is researched there.
    workplaces = ({l.unit_id for _, u in trainable for l in u.creatable.train_locations}
                  | {r.location_id for t in dat.techs for r in (getattr(t, "research_locations", None) or ())})

    def capable(k, kind, u, uid) -> bool:
        if k == "work_rate" and kind == "building":
            return uid in workplaces
        return _CAPABLE[k](u)

    def allowed(kind, ids) -> list[str]:
        us = [(u, i) for i in ids if (u := real(i)) is not None] if ids is not None else None
        return [k for k, a in ATTRS.items() if kind in a["kinds"]
                and (k != "farm_food" or (ids is not None and farm_food_ok(ids)))
                and (k not in _CAPABLE or us is None or any(capable(k, kind, u, i) for u, i in us))]

    return {key: allowed(kind, ids) for key, (kind, ids) in _target_members(dat, entries).items()}


def bonus_classes(dat, entries: list[tuple[str, str, int]]) -> dict[str, list[int]]:
    """target key -> the DAMAGE_CLASSES some unit it reaches already deals bonus
    damage to (#208).  A percentage multiplies the bonus a unit has, so on a
    target with none against that class it does nothing; the composer warns.
    "Unique unit" (resolved per civ) is left out: nothing to judge yet."""
    units = dat.civs[1].units
    out = {}
    for key, (kind, ids) in _target_members(dat, entries).items():
        if ids is None or kind == "job":
            continue
        has = {a.class_ for i in ids if 0 <= i < len(units) and (u := units[i]) is not None and u.type_50
               for a in u.type_50.attacks if a.amount > 0 and a.class_ in DAMAGE_CLASSES}
        out[key] = sorted(has)
    return out


# ── Unit lines (#63) ─────────────────────────────────────────────────────────
# The composer's line tiles, per military building.  A line is everything an
# EC_UPGRADE chain connects — alternates included, so the Militia line reaches
# the Legionary and the Knight line the Savar — and it is named after its base:
# a member trained there that nothing upgrades into (lowest id on a tie, so
# Camel Rider rather than Camel Scout).  Only lines of two or more: a lone unit
# is already its own tile in the unit list.
LINE_BUILDINGS = ((12, "Barracks"), (87, "Archery Range"), (101, "Stable"),
                  (49, "Siege Workshop"), (45, "Dock"))
# Presentation only: the base the graph finds -> the unit the line is called
# after.  The Gurjaras' Camel Scout upgrades into the Camel Rider, so it is the
# graph's base, but the line is the Camel Rider line.
LINE_NAMED_AFTER = {1755: 329}


def upgrade_edges(dat) -> dict[int, set[int]]:
    """unit -> the units an EC_UPGRADE turns it into (directed)."""
    fwd: dict[int, set[int]] = {}
    for tech in dat.techs:
        if 0 <= tech.effect_id < len(dat.effects):
            for ec in dat.effects[tech.effect_id].effect_commands:
                if ec.type == 3 and ec.a >= 0 and ec.b >= 0:
                    fwd.setdefault(int(ec.a), set()).add(int(ec.b))
    return fwd


def upgrades_after(fwd: dict[int, set[int]], uid: int) -> set[int]:
    """uid and every unit its upgrades lead to — "and up"."""
    seen, stack = {uid}, [uid]
    while stack:
        for nxt in fwd.get(stack.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def unit_lines(dat, pickable: set[int]) -> list[dict]:
    """[{building, building_name, base, members}] for the composer's line tiles.

    `pickable` is the unit ids the composer offers, which keeps campaign-only
    units out of the lines and their names."""
    fwd = upgrade_edges(dat)
    both: dict[int, set[int]] = {}
    for a, bs in fwd.items():
        for b in bs:
            both.setdefault(a, set()).add(b)
            both.setdefault(b, set()).add(a)
    has_pred = {b for bs in fwd.values() for b in bs}
    units = dat.civs[1].units
    out, seen = [], set()
    for bid, bname in LINE_BUILDINGS:
        here = sorted(i for i, u in enumerate(units) if u is not None and u.creatable
                      and i in pickable
                      and any(l.unit_id == bid for l in u.creatable.train_locations))
        for uid in here:
            if uid in seen:
                continue
            line, stack = {uid}, [uid]
            while stack:
                for nxt in both.get(stack.pop(), ()):
                    if nxt not in line:
                        line.add(nxt)
                        stack.append(nxt)
            seen |= line
            members = sorted(line & pickable)
            if len(members) < 2:
                continue
            bases = [u for u in members if u in here and u not in has_pred] or [uid]
            base = min(bases)
            out.append({"building": bid, "building_name": bname,
                        "base": LINE_NAMED_AFTER.get(base, base),
                        "members": _chain_order(members, fwd)})
    return out


def _chain_order(members: list[int], fwd: dict[int, set[int]]) -> list[int]:
    """Members in upgrade order (Galley, War Galley, Galleon); ties by id."""
    inside = set(members)
    preds = {m: {a for a in inside if m in fwd.get(a, ())} for m in inside}
    out, ready = [], sorted(m for m in inside if not preds[m])
    while ready:
        m = ready.pop(0)
        out.append(m)
        for n in sorted(fwd.get(m, ())):
            if n in preds and m in preds[n]:
                preds[n].discard(m)
                if not preds[n] and n not in out and n not in ready:
                    ready.append(n)
        ready.sort()
    return out + sorted(inside - set(out))             # a cycle, never seen: still listed


def catalog() -> dict:
    """What the wizard needs to draw the composer — groups and attributes."""
    return {
        "groups": [{"id": k, "label": g["label"], "kind": g["kind"], "icon": g["icon"],
                    "tab": g["tab"], "section": g["section"]}
                   for k, g in GROUPS.items()],
        "jobs":   [{"id": k, "label": j["label"], "work": j["work"], "icon": j["icon"]}
                   for k, j in JOBS.items()],
        "attrs":  [{"id": k, "label": a["label"], "ops": list(a["ops"]),
                    "kinds": list(a["kinds"]), "novalue": bool(a.get("novalue")),
                    "positive": bool(a.get("positive")), "pct": bool(a.get("pct")),
                    "dat_only": bool(a.get("dat_only"))}
                   for k, a in ATTRS.items()],
        "cost_resources": list(COST_RESOURCES),
        "damage_classes": [{"id": k, "name": v} for k, v in DAMAGE_CLASSES.items()],
        "civ_ages": [{"id": k, "label": f"{v} Age"} for k, v in CIV_AGES.items()],
        "step_ages": [{"id": k, "label": f"{AGE_NAMES[k]} Age"} for k in STEP_AGES],
        "triggers": [{"id": k, "label": label} for k, (label, _) in
                     sorted(TRIGGER_BUILDINGS.items(), key=lambda kv: kv[1][0])],
        "civ_resources": list(CIV_RESOURCES),
        "relic_max": RELIC_MAX,
        "aura_stats": [{"id": k, "label": v["label"], "pct": bool(v.get("pct")), "max": v["max"]}
                       for k, v in AURA_STATS.items()],
        "aura_affects": aura_affects_options(),
        "aura_range": {"min": AURA_RANGE[0], "max": AURA_RANGE[1], "default": AURA_RANGE[2]},
        "stingers": {k: {"max": v["max"], "default": v["default"], "secs_min": v["secs"][0],
                         "secs_max": v["secs"][1], "secs_default": v["secs"][2]} for k, v in STINGERS.items()},
        "dot_kinds": list(DOT_KINDS),
        "tokens": {k: {"word": w, "icon": f"/static/icons/{icon}"} for k, (w, icon) in TEXT_TOKENS.items()},
    }


# ── Normalisation ─────────────────────────────────────────────────────────────

def normalize(raw) -> list[dict]:
    """Clean a custom_bonuses list from a draft/JSON; drop what can't be built.

    Tolerant by design: a hand-edited JSON with one bad effect should lose that
    effect, not the build.  validate() reports what was dropped.
    """
    return [c for c in (_norm_card(r) for r in (raw or [])) if c is not None]


def _norm_card(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    raw_targets = raw.get("targets")
    if not isinstance(raw_targets, list):
        raw_targets = [raw.get("target")]
    targets: list[dict] = []
    for t in raw_targets:
        n = _norm_target(t)
        if n is not None and not any(same_target(n, x) for x in targets):
            targets.append(n)
    if not targets:
        return None
    # One family per card, the first target's — a hand-edited file that mixes
    # a tech into a unit card loses the tech, not the card.  The Civilization
    # target is a family of its own, and only ever one.
    family = target_family(targets[0])
    targets = [t for t in targets if target_family(t) == family]
    if family == "civ":
        targets = targets[:1]

    # Enforced here, not just in the wizard: a hand-edited or shared file must not
    # be able to put HP on a villager job.  With several targets, an effect must
    # suit every one of them.
    kinds = {target_kind(t) for t in targets}
    when = _norm_when(raw.get("when"), family, targets[0])
    norm_eff = _norm_stepped_effect if when.get("steps") else _norm_effect
    effects = [e for e in (norm_eff(x) for x in (raw.get("effects") or []))
               if e and kinds <= set(ATTRS[e["attr"]]["kinds"])]
    if any(e["attr"] == "farm_food" for e in effects) and not farm_food_ok(_building_ids(targets)):
        effects = [e for e in effects if e["attr"] != "farm_food"]     # farms only (#191)
    # A replaced cost: one effect per resource (the last wins), at most
    # _COST_SET_MAX, and not on a card that grows — "costs 60 food" has no
    # running total to step.  A generating building does grow: each age adds
    # its increment to the buildings' rate resource (#117; it was stripped
    # here while the wizard offered it, so the card did nothing).
    if when.get("steps"):
        effects = [e for e in effects if e["attr"] != "cost_set"]
    if when:
        # Written into the units, with no switch for a later age or building.
        effects = [e for e in effects if not ATTRS[e["attr"]].get("dat_only")]
    if when.get("relics"):
        # Switched on, not stacked: an aura is the same at one relic as at four,
        # and so is an on-hit effect.
        effects = [e for e in effects if not (ATTRS[e["attr"]].get("aura") or ATTRS[e["attr"]].get("stinger"))]
    named: dict[str, int] = {}
    for i, e in enumerate(effects):
        if e["attr"] == "cost_set":
            named[e["resource"]] = i
    keep = set(sorted(named.values())[:_COST_SET_MAX])
    effects = [e for i, e in enumerate(effects) if e["attr"] != "cost_set" or i in keep]
    if when.get("steps") and not any("steps" in e for e in effects):
        when.pop("steps")                   # nothing left that grows
    if family == "civ" and (when.get("age") or when.get("building")):
        # Taking resources away on age-up has no vanilla precedent.
        effects = [e for e in effects if not (e["attr"] == "resources" and e["value"] < 0)]
    if not effects:
        return None
    card = {"targets": targets, "effects": effects, "text": str(raw.get("text") or "").strip()[:160]}
    if when:
        card["when"] = when
    if family == "civ":
        # The age's home is `when`; the target keeps a copy because Empire
        # Forge before card gating reads it there (#65).
        targets[0].pop("age", None)
        if when.get("age"):
            targets[0]["age"] = when["age"]
    if len(targets) == 1:
        card["target"] = targets[0]          # what Empire Forge before #76 reads
    # Optional card image: one or two target references whose icons the card
    # shows instead of its targets' — only art Empire Forge ships, never an
    # upload.  Display only; the build never reads it.  Any family will do: it's
    # just a picture.  A lone object (the first shape) still reads.
    raw_art = raw.get("art")
    art: list[dict] = []
    for a in (raw_art if isinstance(raw_art, list) else [raw_art]):
        n = _norm_target(a)
        if n is None:
            continue
        n.pop("age", None)
        n.pop("top", None)
        if not any(same_target(n, x) for x in art):
            art.append(n)
    if art:
        card["art"] = art[:2]
    # The library id.  A civ keeps it on its copy, which is how the wizard knows
    # which library card a civ's bonus came from.
    cid = raw.get("id")
    if isinstance(cid, str) and _ID_RE.fullmatch(cid):
        card["id"] = cid
    return card


def same_target(a: dict, b: dict) -> bool:
    keys = ("type", "id", "kind", "scope", "age")
    return all(str(a.get(k, "")) == str(b.get(k, "")) for k in keys)


def target_family(target: dict) -> str:
    """Which targets can share a card: "stats" (units, buildings, jobs),
    "tech" or "civ"."""
    kind = target_kind(target)
    return kind if kind in ("tech", "civ") else "stats"


def card_family(card: dict) -> str:
    return target_family(card["targets"][0])


def _norm_target(t) -> dict | None:
    if not isinstance(t, dict):
        return None
    ttype = t.get("type")
    if ttype == "group":
        if t.get("id") not in GROUPS:
            return None
        target = {"type": "group", "id": t["id"]}
    elif ttype == "tech":
        try:
            tid = int(t.get("id"))
        except (TypeError, ValueError):
            return None
        if tid < 0:
            return None
        target = {"type": "tech", "id": tid, "name": str(t.get("name") or "")}
    elif ttype == "job":
        if t.get("id") not in JOBS:
            return None
        target = {"type": "job", "id": t["id"]}
    elif ttype == "civ":
        target = {"type": "civ", "id": "civ"}
        try:
            age = int(t.get("age"))
        except (TypeError, ValueError):
            age = None
        if age in CIV_AGES:
            target["age"] = age
    elif ttype == "line":
        # A "+ Add Unit" line of this civ's (added_lines.py), by its draft id;
        # resolved at build time to the line's units ("added_line").
        try:
            lid = int(t.get("id"))
        except (TypeError, ValueError):
            return None
        if lid < 1:
            return None
        target = {"type": "line", "id": lid, "name": str(t.get("name") or "")}
    elif ttype == "unit":
        try:
            uid = int(t.get("id"))
        except (TypeError, ValueError):
            return None
        if uid < 0:
            return None
        target = {"type": "unit", "id": uid, "name": str(t.get("name") or ""),
                  "kind": "building" if t.get("kind") == "building" else "unit"}
        # scope (units only): absent = the whole upgrade line, alternates
        # included — what every card meant before #63, so saved cards keep it.
        # "up" = this unit and the upgrades after it ("Long Swordsman and up":
        # Two-Handed, Champion, Legionary — not Militia).  `top` marks a unit
        # nothing upgrades from, whose "and up" is just itself.
        if target["kind"] == "unit" and t.get("scope") == "up":
            target["scope"] = "up"
            if t.get("top"):
                target["top"] = True
    else:
        return None
    return target


def _norm_effect(raw) -> dict | None:
    if not isinstance(raw, dict) or raw.get("attr") not in ATTRS:
        return None
    spec = ATTRS[raw["attr"]]
    op = raw.get("op")
    if op not in spec["ops"]:
        return None
    if spec.get("novalue"):
        return {"attr": raw["attr"], "op": "set"}
    try:
        value = float(raw.get("value"))
    except (TypeError, ValueError):
        return None
    if value == 0:
        return None
    if spec.get("positive"):
        if value < 0:
            return None
        value = float(min(round(value), spec.get("max", value)))
        if value <= 0:
            return None
    if op == "mul" and not spec.get("faster") and value <= -100:
        return None                      # x0 or negative stat — never intended
    if spec.get("faster") and value <= -100:
        return None                      # 1/(1+N/100) blows up at -100%
    if value == int(value):
        value = int(value)
    out = {"attr": raw["attr"], "op": op, "value": value}
    if spec.get("damage_class"):
        try:
            cls = int(raw.get("class"))
        except (TypeError, ValueError):
            return None
        if cls not in DAMAGE_CLASSES or (op == "mul" and value < 0):
            return None                  # no class to aim at; a percent only raises it
        out["class"] = cls
    if raw["attr"] in ("cost", "tech_cost"):
        res = raw.get("resource", "all")
        out["resource"] = res if res in COST_RESOURCES else "all"
    if raw["attr"] in ("cost_set", "trickle"):
        if raw.get("resource") not in _RES_COST:
            return None                  # a replaced cost or a trickle names its resource
        out["resource"] = raw["resource"]
    if spec.get("max") and not spec.get("positive") and raw["attr"] != "resources":
        value = max(-spec["max"], min(spec["max"], value))
        if value == 0:
            return None
        out["value"] = int(value) if value == int(value) else value
    if spec.get("aura"):
        a = norm_aura({**raw, "value": out["value"]})
        if a is None:
            return None
        out.update(a)
    if spec.get("stinger"):
        hit = norm_stinger(raw["attr"], out["value"], raw.get("secs"), raw.get("kind"))
        if hit is None:
            return None
        out.update(hit)
    if raw["attr"] == "resources":
        res = raw.get("resource", "gold")
        out["resource"] = res if res in CIV_RESOURCES else "gold"
        cap = spec["max"]
        out["value"] = int(max(-cap, min(cap, round(value))))
        if out["value"] == 0:
            return None
    return out


def _norm_when(raw, family: str, first_target: dict) -> dict:
    """A card's `when` (see STEP_AGES), cleaned; {} = from the start.

    A Civilization card saved before gating kept its age on the target (#65),
    which still reads.  Civilization cards don't grow each age: their one-time
    grants have no running total to step."""
    raw = raw if isinstance(raw, dict) else {}
    when: dict = {}
    if raw.get("relics") and family != "civ":
        # Alone: it waits on a Monastery itself, and an age or a growing
        # amount on top would be a second gate nobody asked for.
        try:
            n = int(raw["relics"])
        except (TypeError, ValueError):
            n = 4
        return {"relics": max(1, min(RELIC_MAX, n))}
    if raw.get("steps") and family != "civ":
        when["steps"] = True
    else:
        age = raw.get("age", first_target.get("age") if family == "civ" else None)
        try:
            age = int(age)
        except (TypeError, ValueError):
            age = None
        if age in CIV_AGES:
            when["age"] = age
    try:
        bid = int(raw.get("building"))
    except (TypeError, ValueError):
        bid = None
    if bid in TRIGGER_BUILDINGS:
        when["building"] = bid
        when["building_name"] = TRIGGER_BUILDINGS[bid][0]
    # Once a tech is researched (#144).  Not an age tech: an age has its own gate.
    try:
        tid = int(raw.get("tech"))
    except (TypeError, ValueError):
        tid = None
    if tid is not None and tid >= 0 and tid not in TECH_AGES:
        name = raw.get("tech_name")
        name = "".join(c for c in name if c.isprintable()).strip()[:60] if isinstance(name, str) else ""
        when["tech"] = tid
        when["tech_name"] = name or f"tech {tid}"
    return when


def _norm_stepped_effect(raw) -> dict | None:
    """An effect on a card that grows each age: `steps` maps an age (STEP_AGES,
    as a string — JSON keys) to the TOTAL from that age on.  Each total is
    checked as a plain effect would be, so a step can't do what the effect
    can't; a bad or zero step is dropped, not the effect.  `value` is the first
    step — what Empire Forge before gating applies, from the start, so an old
    reader under-delivers rather than over-delivers.  An effect with no amount
    (free, instant) takes effect at the card's first step instead."""
    if not isinstance(raw, dict):
        return None
    spec = ATTRS.get(raw.get("attr"))
    if spec is None:
        return None
    if spec.get("novalue") or spec.get("aura") or spec.get("stinger"):
        return _norm_effect(raw)                 # an aura doesn't grow: it comes with the first step
    raw_steps = raw.get("steps")
    if not isinstance(raw_steps, dict):
        raw_steps = {"0": raw.get("value")}          # a plain effect: from the start
    steps: dict[str, float] = {}
    base = None
    for age in STEP_AGES:
        if str(age) not in raw_steps:
            continue
        e = _norm_effect({**raw, "value": raw_steps[str(age)]})
        if e is None:
            continue
        if steps and list(steps.values())[-1] == e["value"]:
            continue                        # repeats the step before: changes nothing
        base = base or e
        steps[str(age)] = e["value"]
    if base is None:
        return None
    return {**base, "value": next(iter(steps.values())), "steps": steps}


# ── Card text ─────────────────────────────────────────────────────────────────

def _fmt_num(v) -> str:
    v = float(v)
    return str(int(v)) if v == int(v) else f"{v:g}"


def target_kind(target: dict) -> str:
    if target["type"] == "group":
        return GROUPS[target["id"]]["kind"]
    if target["type"] == "job":
        return "job"
    if target["type"] == "tech":
        return "tech"
    if target["type"] == "civ":
        return "civ"
    if target["type"] == "line":
        return "unit"
    return "building" if target.get("kind") == "building" else "unit"


def target_label(target: dict) -> str:
    if target["type"] == "group":
        return GROUPS[target["id"]]["label"]
    if target["type"] == "job":
        return JOBS[target["id"]]["label"]
    if target["type"] == "tech":
        return target.get("name") or f"Tech {target['id']}"
    if target["type"] == "civ":
        return "Civilization"
    if target["type"] == "line":
        return target.get("name") or f"Added line {target['id']}"
    return target.get("name") or f"Unit {target['id']}"


def effect_text(eff: dict, target: dict | None = None) -> str:
    """'+20% HP', 'attack 25% faster' — or, growing each age, the game's own
    '+5/+10/+15 HP in the Feudal/Castle/Imperial Age'."""
    spec  = ATTRS[eff["attr"]]
    if spec.get("novalue"):
        return spec["label"]
    steps = eff.get("steps") or {}
    vals  = [float(v) for v in steps.values()] or [float(eff["value"])]
    v     = vals[-1]                       # faster/slower follows where it ends up
    pct   = "%" if eff["op"] == "mul" or eff["attr"] == "cost" or spec.get("pct") else ""

    def signed(unit: str = "") -> str:
        return "/".join(f"{'+' if x > 0 else '-'}{_fmt_num(abs(x))}{unit}" for x in vals)

    def bare(unit: str = "") -> str:
        return "/".join(f"{_fmt_num(abs(x))}{unit}" for x in vals)

    if eff["attr"] == "aura":
        return aura_text({**eff, "value": v})
    if spec.get("stinger"):
        return stinger_text(eff["attr"], v, eff["secs"], eff.get("kind"))
    if eff["attr"] == "cost_set":
        text = f"costs {_fmt_num(v)} {eff['resource']}"
    elif eff["attr"] == "trickle":
        text = f"generate {_fmt_num(v)} {eff['resource']} per minute"
    elif eff["attr"] in ("tech_cost", "cost"):
        res = eff.get("resource", "all")
        text = f"{signed(pct)} {'cost' if res == 'all' else f'{res} cost'}"
    elif spec.get("damage_class"):
        text = f"{signed(pct)} bonus damage vs {DAMAGE_CLASSES.get(eff.get('class'), 'class ' + str(eff.get('class')))}"
    elif eff["attr"] == "research_speed":
        text = f"research {bare('%')} {'faster' if v > 0 else 'slower'}"
    elif spec.get("faster"):
        verb = {"attack_speed": "attack", "train_speed": "train", "build_speed": "build"}[eff["attr"]]
        text = f"{verb} {bare('%')} {'faster' if v > 0 else 'slower'}"
    else:
        label = spec["label"]
        if eff["attr"] == "work_rate" and target and target_kind(target) == "building":
            # A building's work rate is its training and research speed.
            return (f"train and research {bare('%')} {'faster' if v > 0 else 'slower'}"
                    + _steps_suffix(steps))
        if eff["attr"] == "work_rate" and target and target["type"] == "job":
            label = JOBS[target["id"]]["work"]          # "gather rate", "build speed"
        text = f"{signed(pct)} {label}"
    return text + _steps_suffix(steps)


def _steps_suffix(steps: dict) -> str:
    """' in the Feudal/Castle/Imperial Age'; one step from an age reads
    ' from the Castle Age'; a lone start step, nothing."""
    ages = [int(a) for a in steps]
    if not ages or ages == [0]:
        return ""
    if len(ages) == 1:
        return f" from the {AGE_NAMES[ages[0]]} Age"
    return f" in the {'/'.join(AGE_NAMES[a] for a in ages)} Age"


def _a(name: str) -> str:
    return f"{'an' if name[:1].lower() in 'aeiou' else 'a'} {name}"


def gate_text(card: dict) -> str:
    """' from the Castle Age', ' once a Mill is built', both, or ''.  A growing
    card names its ages per effect, so only the building is left here."""
    when = card.get("when") or {}
    if when.get("relics"):
        return f" per relic in a Monastery (up to {when['relics']})"
    parts = []
    if when.get("age") and card_family(card) != "civ":    # a civ card says it per grant
        parts.append(f"from the {CIV_AGES[when['age']]} Age")
    if when.get("building_name"):
        parts.append(f"once {_a(when['building_name'])} is built")
    if when.get("tech_name"):
        parts.append(f"once {when['tech_name']} is researched")
    return (" " + ", ".join(parts)) if parts else ""


def _civ_effect_text(eff: dict, age, building: bool = False) -> str:
    """'+25 population limit in the Imperial Age', '+100 stone at the start',
    '+200 wood on reaching the Castle Age' — the game's own phrasing.  With a
    building gate a grant isn't "at the start"; gate_text says when."""
    v = eff["value"]
    num = f"{'+' if v > 0 else '-'}{_fmt_num(abs(v))}"
    era = CIV_AGES.get(age)
    if eff["attr"] == "resources":
        what = "of each resource" if eff.get("resource") == "each" else eff.get("resource", "gold")
        when = f" on reaching the {era} Age" if era else "" if building else " at the start"
        return f"{num} {what}{when}"
    if eff["attr"] in _ELEVATION_TEXT:
        return _ELEVATION_TEXT[eff["attr"]].format(n=_fmt_num(abs(v))) + (f" from the {era} Age" if era else "")
    if eff["attr"] == "convert_time":
        n = abs(v)
        text = f"Monks convert {_fmt_num(n)} second{'s' if n != 1 else ''} {'faster' if v < 0 else 'slower'}"
        return text + (f" from the {era} Age" if era else "")
    return f"{num} {ATTRS[eff['attr']]['label']}" + (f" in the {era} Age" if era else "")


def civ_steps(card: dict, resolve=None) -> list[dict]:
    """The techs a Civilization card builds: [{cmds, reqs, after}].

    `reqs` are prerequisite tech ids; `after` is the index of an earlier step
    whose tech this one also waits on.  Mirrors vanilla exactly:
      population limit / age grants  one tech gated on the age (or nothing)
      start, positive   Starting X (91-94) once a Town Center exists (639 +
                        307, so a Nomad start is paid when the TC goes up),
                        then the stockpile on a second tech after it —
                        "C-Bonus, +50g" -> "Post-TC +50g"
      start, negative   Starting X only, on 639 — the Chinese "-200f -50w"
    A building gate makes every grant a gated one: it's paid when the building
    goes up (and the age, if there is one, is reached).
    """
    gate = _gate_reqs(card, resolve)
    age = gate[0] if gate else None          # anything gated takes the gated path
    gated: list = []
    start_pos_start: list = []
    start_pos_stock: list = []
    start_neg: list = []
    for e in card["effects"]:
        if e["attr"] == "pop_cap":
            gated.append(EffectCommand(type=1, a=_POP_CAP_RESOURCE, b=1, c=-1, d=float(e["value"])))
        elif e["attr"] in _ELEVATION_RES:
            res, sign = _ELEVATION_RES[e["attr"]]
            gated.append(EffectCommand(type=1, a=res, b=1, c=-1, d=sign * float(e["value"]) / 100))
        elif e["attr"] in ("convert_time", "convert_resist"):
            for r in ((176, 177) if e["attr"] == "convert_time" else (178, 179)):
                gated.append(EffectCommand(type=1, a=r, b=1, c=-1, d=float(e["value"])))
        elif e["attr"] == "resources":
            res = list(_RES_INDEX.values()) if e["resource"] == "each" else [_RES_INDEX[e["resource"]]]
            for r in res:
                d = float(e["value"])
                if age:
                    gated.append(EffectCommand(type=1, a=r, b=1, c=-1, d=d))
                elif d > 0:
                    start_pos_start.append(EffectCommand(type=1, a=_STARTING_RES + r, b=1, c=-1, d=d))
                    start_pos_stock.append(EffectCommand(type=1, a=r, b=1, c=-1, d=d))
                else:
                    start_neg.append(EffectCommand(type=1, a=_STARTING_RES + r, b=1, c=-1, d=d))
    steps: list[dict] = []
    if gated:
        steps.append({"cmds": gated, "reqs": gate, "after": None})
    if start_pos_start:
        steps.append({"cmds": start_pos_start, "reqs": [_TC_SPAWN, _TC_EXISTS], "after": None})
        steps.append({"cmds": start_pos_stock, "reqs": [], "after": len(steps) - 1})
    if start_neg:
        steps.append({"cmds": start_neg, "reqs": [_TC_SPAWN], "after": None})
    return steps


def _gate_reqs(card: dict, resolve=None, age=None) -> list[int]:
    """Prerequisite tech ids for a card's gate: the age (or `age`, for one step
    of a growing card), then the building's marker.  The build resolves the
    marker from the civ's own building; without it (a pure test), vanilla's."""
    when = card.get("when") or {}
    age = when.get("age") if age is None else age
    reqs = [age] if age else []
    bid = when.get("building")
    if bid in TRIGGER_BUILDINGS:
        marker = resolve("trigger", bid) if resolve else TRIGGER_BUILDINGS[bid][1]
        reqs.append(marker if marker is not None else -1)    # -1: never fires; the build warns
    if when.get("tech") is not None:
        reqs.append(when["tech"])                            # once researched (#144)
    return reqs


def _increment(eff: dict, total: float, prev: float) -> float:
    """What one step adds so the running total reaches `total`.  A flat amount
    is the difference; a percentage is the ratio, because each step multiplies
    on top of the last: +10% then +20% total is x1.1 then x1.2/1.1, not x1.1
    twice.  "N% faster" divides by (1 + N/100), so its ratio works the same."""
    if eff["op"] == "mul" or ATTRS[eff["attr"]].get("faster"):
        return round(((1 + total / 100) / (1 + prev / 100) - 1) * 100, 9)
    return total - prev


def card_steps(card: dict, line_of, resolve=None) -> list[dict]:
    """The techs a card builds, [{cmds, reqs, after}] (see civ_steps).

      from the start      one step, no prerequisites — every card before gating
      from an age / once a building is built   one step, gated
      per relic           one step per relic, each the card's whole effect,
                          chained, step k costing k relics (see RELIC_RESOURCE)
      grows each age      one step per age that changes something, each gated
                          on its age (and the building), adding the increment
    """
    if card_family(card) == "civ":
        return civ_steps(card, resolve)
    when = card.get("when") or {}
    if when.get("relics"):
        cmds = _plain_commands(card, line_of, resolve)
        if not cmds:
            return []
        marker = resolve("trigger", _MONASTERY) if resolve else TRIGGER_BUILDINGS[_MONASTERY][1]
        return [{"cmds": cmds, "after": None if k == 1 else k - 2, "relics": k,
                 "reqs": [_DARK_AGE] + ([marker if marker is not None else -1] if k == 1 else [])}
                for k in range(1, when["relics"] + 1)]
    if not when.get("steps"):
        cmds = _plain_commands(card, line_of, resolve)
        return [{"cmds": cmds, "reqs": _gate_reqs(card, resolve), "after": None}] if cmds else []
    first = min((int(a) for e in card["effects"] for a in e.get("steps", {})), default=0)
    out: list[dict] = []
    for age in STEP_AGES:
        effects = []
        for e in card["effects"]:
            if "steps" not in e:
                if age == first:                       # free / instant: at the first step
                    effects.append(e)
                continue
            if str(age) not in e["steps"]:
                continue
            before = [v for a, v in sorted((int(a), v) for a, v in e["steps"].items()) if a < age]
            inc = _increment(e, e["steps"][str(age)], before[-1] if before else 0)
            if inc:
                effects.append({k: v for k, v in e.items() if k != "steps"} | {"value": inc})
        if not effects:
            continue
        cmds = _plain_commands({**card, "effects": effects}, line_of, resolve)
        if cmds:
            # A growing card has no `when.age`; age 0 (the start) gates on nothing.
            out.append({"cmds": cmds, "reqs": _gate_reqs(card, resolve, age=age), "after": None})
    return out


# ── Shortcodes in the player's own card text ────────────────────────────────
# "[gold]" draws the gold icon on the card and reads "gold" in game.  The text
# is stored exactly as typed; each side translates it in ONE place:
#   game     card_text() -> game_text(): every build route, View Civ and the
#            team line already read card text through card_text()
#   card     custom_bonuses.js renders the icon from catalog()["tokens"]
#   browser  cbCardText() strips them the same way, for anything that becomes
#            game text later (a unique tech's auto-filled description)
# One table, served to the browser, so the two sides can't drift.  Same icons
# as the wizard's vanilla cards (builder.js _TOKEN_ICONS).
TEXT_TOKENS: dict[str, tuple[str, str]] = {
    "food":          ("food",          "resources/food.png"),
    "wood":          ("wood",          "resources/wood.png"),
    "gold":          ("gold",          "resources/gold.png"),
    "stone":         ("stone",         "resources/stone.png"),
    "relic":         ("relic",         "resources/relic.png"),
    "heart":         ("HP",            "properties/heart.png"),
    "heartplus":     ("HP",            "properties/heartplus.png"),
    "plus":          ("+",             "properties/plus.png"),
    "reload":        ("reload time",   "properties/reload_time.png"),
    "workrate":      ("work rate",     "properties/work_rate.png"),
    "armor":         ("melee armor",   "properties/armor.png"),
    "pierce_armor":  ("pierce armor",  "properties/pierce_armor.png"),
    "attack":        ("attack",        "properties/attack.png"),
    "pierce_attack": ("pierce attack", "properties/pierce_attack.png"),
    "speed":         ("speed",         "properties/speed.png"),
    "blast_radius":  ("blast radius",  "properties/blast_radius.png"),
    "range":         ("range",         "properties/range.png"),
}
_TOKEN_RE = re.compile(r"\[(\w+)\]")


def game_text(text: str) -> str:
    """Player text as the game shows it: "[gold]" -> "gold".  An unknown
    "[word]" is left alone, as the card leaves it."""
    return _TOKEN_RE.sub(lambda m: TEXT_TOKENS[m.group(1)][0] if m.group(1) in TEXT_TOKENS
                         else m.group(0), text)


def card_text(card: dict) -> str:
    """'Cavalry: +20% HP, +2 pierce armor' — or the player's own text, with any
    shortcodes turned into words (see TEXT_TOKENS)."""
    if card.get("text"):
        return game_text(card["text"])
    targets = card["targets"]
    when = card.get("when") or {}
    if targets[0]["type"] == "civ":
        return ", ".join(_civ_effect_text(e, when.get("age"), bool(when.get("building") or when.get("tech") is not None))
                         for e in card["effects"]) + gate_text(card)
    subject = _join([target_subject(t) for t in targets])
    effects = _merge_cost_set(card["effects"])
    # A job's own word for work rate ("gather rate") only when it is the only
    # target; a building's ("train and research faster") when all are buildings.
    named = (targets[0] if len(targets) == 1 or all(target_kind(t) == "building" for t in targets)
             else None)
    return f"{subject}: " + ", ".join(e if isinstance(e, str) else effect_text(e, named)
                                      for e in effects) + gate_text(card)


def _merge_cost_set(effects: list[dict]) -> list:
    """A card's effects with its replaced costs as one phrase, where the first
    stood: "costs 60 food + 20 gold"."""
    sets = [e for e in effects if e["attr"] == "cost_set"]
    if not sets:
        return effects
    phrase = "costs " + " + ".join(f"{_fmt_num(e['value'])} {e['resource']}" for e in sets)
    out, done = [], False
    for e in effects:
        if e["attr"] != "cost_set":
            out.append(e)
        elif not done:
            out.append(phrase)
            done = True
    return out


def target_subject(t: dict) -> str:
    """A target as card text names it: "Militia line", "Long Swordsman and up"."""
    subject = target_label(t)
    if t["type"] == "line":
        return subject + " line"
    if t["type"] == "unit" and t.get("kind") != "building":
        if t.get("scope") != "up":
            subject += " line"
        elif not t.get("top"):
            subject += " and up"
    return subject


def _join(parts: list[str]) -> str:
    """'Archers', 'Archers and Galleys', 'Archers, Galleys and Castles'."""
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


# ── Effect commands ───────────────────────────────────────────────────────────

def _selectors(card: dict, line_of, resolve=None) -> list[tuple[int, int]]:
    """(a, b) pairs the commands address — classes and/or individual units.

    `line_of(uid)` expands a unit or building to its line and copies;
    `resolve(kind, arg)` answers the build-time questions ("trained_at",
    building id) and ("uu", None) for this civ.  Without `resolve` those parts
    resolve to nothing, which is what a pure test wants.

    Each unit is addressed ONCE, however many targets reach it (#76).  A class
    command already covers every unit of that class, so a unit one target names
    by id is dropped when another target takes its whole class — Cavalry plus
    the Knight line would otherwise give the Knight +20% HP twice, and two
    multiplies compound.  `resolve("class_of", uid)` answers the class; without
    it (a pure test) only identical ids collapse.
    """
    classes: list[int] = []
    ids: set[int] = set()
    for t in card["targets"]:
        c, i = _target_selectors(t, line_of, resolve)
        classes += [k for k in c if k not in classes]
        ids |= i
    if classes and resolve:
        ids = {uid for uid in ids if resolve("class_of", uid) not in classes}
    return [(-1, cls) for cls in classes] + [(uid, -1) for uid in sorted(ids)]


def _target_selectors(t: dict, line_of, resolve) -> tuple[list[int], set[int]]:
    """(classes, unit ids) one target reaches."""
    if t["type"] == "job":
        # The exact pair, never an upgrade line — jobs don't upgrade.
        return [], set(JOBS[t["id"]]["units"])
    if t["type"] == "line":
        return [], set(resolve("added_line", t["id"]) if resolve else ())
    if t["type"] != "group":
        if t["id"] in EXACT_BUILDINGS:
            return [], set(EXACT_BUILDINGS[t["id"]])
        if t.get("scope") == "up":
            return [], set(resolve("up", t["id"]) if resolve else with_forms({t["id"]}))
        return [], set(line_of(t["id"]))

    g = GROUPS[t["id"]]
    ids: set[int] = set()
    if "units" in g:
        ids |= resolve("units", g["units"]) if resolve else with_forms(set(g["units"]))
    for b in g.get("buildings", ()):
        ids |= EXACT_BUILDINGS.get(b) or line_of(b)
    if "trained_at" in g and resolve:
        ids |= resolve("trained_at", g["trained_at"])
    if g.get("uu") and resolve:
        ids |= resolve("uu", None)
    return list(g.get("classes", ())), ids


def effect_commands(eff: dict, selectors: list[tuple[int, int]]) -> list[EffectCommand]:
    spec = ATTRS[eff["attr"]]
    v    = float(eff["value"])
    out: list[EffectCommand] = []

    if spec.get("damage_class"):
        return _bonus_damage_commands(eff, v, selectors)

    if "armor" in spec:
        # The amount is one byte: past 255 it would spill into the class, so
        # larger values go out as several commands (issue #49's sweep).
        total = int(abs(v))
        chunks = [255] * (total // 255) + ([total % 255] if total % 255 else [])
        for amount in chunks:
            d = float(spec["armor"] * 256 + amount)
            d = d if v > 0 else -d
            for a, b in selectors:
                out.append(EffectCommand(type=EC_ADD, a=a, b=b, c=spec["field"], d=d))
        return out

    fields = spec["fields"]
    if eff["attr"] == "cost" and eff.get("resource", "all") != "all":
        fields = [_RES_COST[eff["resource"]]]

    if eff["op"] == "add":
        cmd_type, d = EC_ADD, (v / 100.0 if spec.get("fraction") else v)
    elif spec.get("faster"):
        cmd_type, d = EC_MULTIPLY, 1.0 / (1.0 + v / 100.0)
    else:
        cmd_type, d = EC_MULTIPLY, 1.0 + v / 100.0

    for a, b in selectors:
        for c in fields:
            out.append(EffectCommand(type=cmd_type, a=a, b=b, c=c, d=d))
    return out


_RES_INDEX = {"food": 0, "wood": 1, "stone": 2, "gold": 3}   # EC_TECH_COST b


def _bonus_damage_commands(eff: dict, v: float, selectors) -> list[EffectCommand]:
    """Bonus damage vs eff["class"], packed as class*256 + a byte.  Flat: the
    byte is the amount, a reduction the negated whole, past 255 several
    commands (as armour above).  Percent: the byte is the factor x100, as
    "C-Bonus, +20% Cav bonus damage" writes 120 — at most x2.55 a command, so
    a bigger factor is several that multiply up to it."""
    cls = int(eff["class"])
    if eff["op"] == "add":
        total = int(round(abs(v)))
        chunks = [255] * (total // 255) + ([total % 255] if total % 255 else [])
        cmd_type, ds = EC_ADD, [float(cls * 256 + n) * (1 if v > 0 else -1) for n in chunks]
    else:
        factor, chunks = 1 + v / 100, []
        while factor > 2.55:
            chunks.append(255)
            factor /= 2.55
        if round(factor * 100) > 100:
            chunks.append(round(factor * 100))
        cmd_type, ds = EC_MULTIPLY, [float(cls * 256 + n) for n in chunks]
    return [EffectCommand(type=cmd_type, a=a, b=b, c=9, d=d) for d in ds for a, b in selectors]


def _tech_ids(card: dict, resolve=None) -> list[int]:
    """Tech ids a tech card addresses — resolved to this civ when building.
    A set, so a tech two targets share (Forging is a Blacksmith tech AND a
    melee attack upgrade) is changed once."""
    ids: set[int] = set()
    for t in card["targets"]:
        if t["type"] == "tech":
            ids |= resolve("techs", [t["id"]]) if resolve else {t["id"]}
            continue
        g = GROUPS[t["id"]]
        if "techs" in g:
            ids |= resolve("techs", g["techs"]) if resolve else set(g["techs"])
        if "researched_at" in g and resolve:
            ids |= resolve("researched_at", g["researched_at"])
        if g.get("uts") and resolve:
            ids |= resolve("uts", None)
    return sorted(ids)


def tech_effect_commands(eff: dict, tech_ids: list[int], costs_of=None) -> list[EffectCommand]:
    """EC_TECH_COST / EC_TECH_TIME for one effect over these techs.

    `costs_of(tid)` -> {resource index: amount} the tech charges; a flat change
    only touches resources the tech already charges (a tech has three cost
    slots, like a unit — quirk 14), and never takes one below zero, since a
    negative cost would pay the player.  Without it, all four are assumed.
    """
    a, v = eff["attr"], float(eff.get("value") or 0)
    out: list[EffectCommand] = []
    for tid in tech_ids:
        if a == "free":
            out += [EffectCommand(type=EC_TECH_COST, a=tid, b=r, c=TECH_SET, d=0.0) for r in range(4)]
            out.append(EffectCommand(type=EC_TECH_TIME, a=tid, b=-1, c=TECH_SET, d=0.0))
        elif a == "instant":
            # One second, as the Goths' Instant Loom (effect 341): still
            # clicked and paid for.  The game only ever sets a time of 0 on a
            # tech it also makes free, and a player saw "instant" research
            # come free.
            out.append(EffectCommand(type=EC_TECH_TIME, a=tid, b=-1, c=TECH_SET, d=1.0))
        elif a == "research_speed":
            out.append(EffectCommand(type=EC_TECH_TIME, a=tid, b=-1, c=TECH_MUL, d=1.0 / (1.0 + v / 100.0)))
        elif a == "tech_cost":
            res = eff.get("resource", "all")
            if eff["op"] == "mul":
                # b=-1 is "every resource" — the Italians' age discount.
                b = -1 if res == "all" else _RES_INDEX[res]
                out.append(EffectCommand(type=EC_TECH_COST, a=tid, b=b, c=TECH_MUL, d=1.0 + v / 100.0))
            else:
                charged = costs_of(tid) if costs_of else {r: None for r in range(4)}
                wanted = charged if res == "all" else {_RES_INDEX[res]: charged.get(_RES_INDEX[res])} \
                    if _RES_INDEX[res] in charged else {}
                for r, amount in sorted(wanted.items()):
                    if amount is not None and amount + v <= 0:
                        out.append(EffectCommand(type=EC_TECH_COST, a=tid, b=r, c=TECH_SET, d=0.0))
                    else:
                        out.append(EffectCommand(type=EC_TECH_COST, a=tid, b=r, c=TECH_ADD, d=v))
    return out


def card_commands(card: dict, line_of, resolve=None) -> list[EffectCommand]:
    """Every command one card writes, in step order (see card_steps) — for a
    team bonus or unique tech, which only take ungated cards, that is simply
    card order."""
    return [c for step in card_steps(card, line_of, resolve) for c in step["cmds"]]


def _plain_commands(card: dict, line_of, resolve=None) -> list[EffectCommand]:
    """The commands for a card's effects at their `value`, in card order — one
    step's worth, ignoring `when`.  See _selectors."""
    if card_family(card) == "tech":
        tids = _tech_ids(card, resolve)
        costs_of = (lambda tid: resolve("tech_costs", tid)) if resolve else None
        cmds: list[EffectCommand] = []
        for eff in card["effects"]:
            cmds.extend(tech_effect_commands(eff, tids, costs_of))
        return cmds
    sel = _selectors(card, line_of, resolve)
    cmds: list[EffectCommand] = []
    named = {e["resource"]: float(e["value"]) for e in card["effects"] if e["attr"] == "cost_set"}
    cost_sel = sel
    if named:
        # The engine only writes a cost slot that already holds that resource
        # (the Monk ships a 0-food slot for Hussite Reforms to fill): a SET of
        # a resource the unit has no slot for is lost, so the build readies the
        # slots and drops units it can't (resolve "cost_slots").  Without it,
        # nothing — a Knight zeroed to free was the in-game result, 2026-10-26.
        gated = bool((card.get("when") or {}).get("age") or (card.get("when") or {}).get("building"))
        cost_sel = resolve("cost_slots", (sel, named, gated)) if resolve else []
        # Every resource the card doesn't name goes to 0 first, as Corvinian
        # Army and Hussite Reforms do before they set the new one.
        for res, c in _RES_COST.items():
            if res not in named:
                cmds.extend(EffectCommand(type=EC_SET, a=a, b=b, c=c, d=0.0) for a, b in cost_sel)
    for eff in card["effects"]:
        spec = ATTRS[eff["attr"]]
        if eff["attr"] == "cost_set":
            cmds.extend(EffectCommand(type=EC_SET, a=a, b=b, c=_RES_COST[eff["resource"]], d=float(eff["value"]))
                        for a, b in cost_sel)
        elif eff["attr"] == "aura":
            # Tasks on this civ's sources, the switch (bit 32) in the units
            # (the build), then the gates, as Ends of the World and Agoge set
            # theirs (#201, civ_appender._aura_gate): the card's on, the aura
            # it replaces off.
            if resolve and resolve("aura", (sel, eff)):
                on, off = resolve("aura_gates", (sel, eff))
                cmds.extend(EffectCommand(type=EC_RESOURCE, a=r, b=0, c=-1, d=v)
                            for r, v in ((on, 1.0), (off, 0.0)) if r is not None)
        elif spec.get("stinger"):
            # The same, for an on-hit effect: its task on the units (the
            # build), then Combat Ability bit 128 — what Curare's script ADDs.
            if resolve:
                cmds.extend(EffectCommand(type=EC_ADD, a=uid, b=-1, c=_COMBAT_ABILITY, d=float(_STINGER_BIT))
                            for uid in resolve("stinger", (sel, eff))
                            if resolve("ability_bit", (uid, _STINGER_BIT, eff)))
        elif spec.get("dat_only"):
            continue                    # written onto the units by the build (dat_only_units)
        elif eff["attr"] == "farm_food":
            cmds.extend(farm_food_commands(eff))           # player resources (#191)
        elif eff["attr"] == "trickle":
            # The buildings get a generate task scaled by a civ resource of its
            # own; this card adds its rate to that resource (an add, so two
            # cards on the same buildings stack).  Only a build can do it.
            rate_res = resolve("trickle", (sel, eff["resource"])) if resolve else None
            if rate_res is not None:
                cmds.append(EffectCommand(type=EC_RESOURCE, a=rate_res, b=1, c=-1, d=float(eff["value"])))
        elif spec.get("unit_field"):
            # Per unit, only units that have the stat (see _CAPABLE).  An ADD,
            # so cards and bonuses stack as vanilla's do; a reduction takes at
            # most what the unit has, so it never goes below 0.  "No minimum
            # range" is Andean Sling's SET to 0.  Without the build, nothing.
            if resolve:
                for uid, base in resolve("unit_values", (eff["attr"], sel)):
                    if spec.get("novalue"):
                        cmds.append(EffectCommand(type=EC_SET, a=uid, b=-1, c=spec["fields"][0], d=0.0))
                        continue
                    v = float(eff["value"])
                    d = v if v > 0 else -min(-v, base)
                    if spec.get("ceiling") is not None:
                        d = min(d, spec["ceiling"] - base)      # accuracy stops at 100%
                    if d:
                        cmds.extend(EffectCommand(type=EC_ADD, a=uid, b=-1, c=f, d=d) for f in spec["fields"])
                        if eff["attr"] == "blast_radius" and d > 0:
                            # Blast level 0 reaches everything in the radius,
                            # trees and gold and stone included (#140): 274
                            # units ship with it and no splash, the Camel
                            # Rider and the villagers among them.  2 reaches
                            # units only, as the Knight's and the Cataphract's
                            # do; Peltasts SETs attribute 44 the same way.
                            # Level 1 (Onager, Trebuchet) cuts trees on
                            # purpose and stays.
                            lvl = resolve("blast_level", uid)
                            if lvl is not None and lvl & 3 == 0:
                                cmds.append(EffectCommand(type=EC_SET, a=uid, b=-1, c=_BLAST_LEVEL,
                                                          d=float((lvl & ~3) | _UNITS_ONLY)))
                        if (eff["attr"] == "projectiles" and not resolve("is_building", uid)
                                and resolve("ability_bit", (uid, _VOLLEY_BIT, eff))):
                            cmds.append(EffectCommand(type=EC_ADD, a=uid, b=-1, c=_COMBAT_ABILITY,
                                                      d=float(_VOLLEY_BIT)))
        elif ATTRS[eff["attr"]].get("per_building"):
            # Class-wide would reach Farms and walls; the build expands the
            # selectors to the buildings that qualify (and readies their slot).
            ids = resolve("pop_space", sel) if resolve else sorted({a for a, _ in sel if a >= 0})
            cmds.extend(effect_commands(eff, [(uid, -1) for uid in ids]))
        else:
            cmds.extend(effect_commands(eff, sel))
    return cmds


# ── Other homes for a card: team bonus (#54), unique tech (#75) ─────────────
# A library card is written for the civ that picks it.  Two other places can
# hold one, and each refuses what it can't build faithfully — the wizard greys
# those cards out with this reason, and the build skips them with it.

def team_problem(card: dict) -> str | None:
    """Why this card can't be a team bonus, or None.

    Team bonus commands go into the one Effect the engine runs for every
    player on the team, so the card must mean the same thing for an ally:
      * techs — allies research their own copies of some techs, and no
        vanilla team bonus changes tech costs to copy from;
      * the Civilization target — start resources and age grants are built as
        gated techs (civ_steps), which a team bonus has no way to be;
      * the Unique unit — it is resolved to OUR unique unit's ids;
      * population space — the slot it lands in is readied on our buildings
        only, so an ally's Market would gain nothing.
    """
    fam = card_family(card)
    if fam == "tech":
        return "Tech bonuses can't be team bonuses — allies research their own copies of some techs."
    if fam == "civ":
        return "Civilization bonuses can't be team bonuses — they're built as one-off events for this civ."
    if card.get("when"):
        # Gates are techs of our own; the team Effect has no prerequisites, and
        # no vanilla team bonus waits for an age or a building.
        return "Bonuses that wait for an age or a building can't be team bonuses — the game's own never do."
    if any(t["type"] == "group" and GROUPS[t["id"]].get("uu") for t in card["targets"]):
        return "\"Unique unit\" means this civ's unique unit, which allies don't train."
    if any(t["type"] == "line" for t in card["targets"]):
        return "An added line is this civ's own, which allies don't train."
    if any(e["attr"] == "pop_space" for e in card["effects"]):
        return "Population space only works on this civ's own buildings."
    if any(e["attr"] == "aura" for e in card["effects"]):
        return "An aura is written onto this civ's own units and buildings, which allies don't have."
    if any(ATTRS[e["attr"]].get("stinger") for e in card["effects"]):
        return "An on-hit effect is written onto this civ's own units, which allies don't have."
    if any(ATTRS[e["attr"]].get("dat_only") for e in card["effects"]):
        return "No drop-off is written onto this civ's own villagers, which allies don't have."
    return None


def ut_problem(card: dict) -> str | None:
    """Why this card can't be part of a unique tech, or None.

    The card's commands are added to the unique tech's own Effect, so they run
    once, when the tech is researched.  Civilization cards are not plain
    commands: start resources wait for a Town Center and age grants for an
    age, each as its own tech (civ_steps)."""
    if card_family(card) == "civ":
        return "Civilization bonuses can't go in a unique tech — they're tied to the start of the game or an age."
    if card.get("when"):
        return "Bonuses that wait for an age or a building can't go in a unique tech — researching it is the trigger."
    if any(ATTRS[e["attr"]].get("dat_only") for e in card["effects"]):
        return "No drop-off is there from the start: nothing in the game can switch it on when a tech is researched."
    return None


def dat_only_units(card: dict, line_of, resolve=None) -> list[int]:
    """The units a card's `dat_only` effects were written onto (the build's
    resolver writes them) — no effect commands, so card_steps has none.  An
    aura or on-hit effect also lands here when every unit it went onto
    already had its switch on (the Hippeus ships with auras): its tasks are
    in the units, with no command left to write (qa_34 called that card
    empty, "this civ has none")."""
    if not resolve:
        return []
    sel = None
    out = []
    for e in card["effects"]:
        spec = ATTRS[e["attr"]]
        if not (spec.get("dat_only") or spec.get("aura") or spec.get("stinger")):
            continue
        sel = sel if sel is not None else _selectors(card, line_of, resolve)
        if spec.get("dat_only"):
            out += list(resolve(e["attr"], sel))
        else:
            got = resolve("aura" if spec.get("aura") else "stinger", (sel, e))
            out += [x[0] if isinstance(x, tuple) else x for x in got]      # auras: (uid, ability)
    return out


def card_key(card: dict) -> str:
    """What makes two copies the same card: its library id, or — for a card
    with none (an old or hand-made file) — its content."""
    if card.get("id"):
        return f"id:{card['id']}"
    return "content:" + json.dumps({k: v for k, v in card.items() if k != "id"}, sort_keys=True)


def placed_cards(raw, problem) -> tuple[list[dict], list[tuple[dict, str]]]:
    """(usable cards, [(card, reason)] refused) for a team bonus or UT list."""
    ok, refused = [], []
    for card in normalize(raw):
        why = problem(card)
        if why:
            refused.append((card, why))
        else:
            ok.append(card)
    return ok, refused


# ── Library ───────────────────────────────────────────────────────────────────
# The player's own cards live in one JSON file outside any civ, so a card is made
# once and picked by many civs.  A civ stores a COPY of each card it uses (tagged
# with the card's id), never a reference: a shared civ file has to build on a
# machine that has never seen the author's library.
#
# The share format is the same file shape, so exporting a selection and the
# library file itself are interchangeable.

PACK_FORMAT = "empireforge_bonuses_v1"
LIBRARY_FILE = "custom_bonuses.json"


def data_dir() -> Path:
    """Per-user directory for Empire Forge's own files.

    `EMPIREFORGE_DATA_DIR` overrides it — the tests point it at a scratch dir.
    """
    override = os.environ.get("EMPIREFORGE_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "EmpireForge"


def library_path() -> Path:
    return data_dir() / LIBRARY_FILE


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def pack(cards: list[dict]) -> dict:
    return {"format": PACK_FORMAT, "custom_bonuses": cards}


def unpack(data) -> list:
    """Raw card list from a pack, a bare list, or a single card."""
    if isinstance(data, dict) and isinstance(data.get("custom_bonuses"), list):
        return data["custom_bonuses"]
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and ("target" in data or "targets" in data):
        return [data]
    return []


def load_library() -> list[dict]:
    try:
        raw = json.loads(library_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    cards = normalize(unpack(raw))
    # Every library card has an id — a hand-edited file may have dropped some.
    for c in cards:
        c.setdefault("id", new_id())
    return cards


def save_library(cards: list[dict]) -> None:
    path = library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(pack(cards), indent=2), encoding="utf-8")
    tmp.replace(path)            # atomic: a crash mid-write never eats the library


def upsert(card_raw) -> dict | None:
    """Add or replace one card by id.  Returns the stored card, or None if invalid."""
    cards = normalize([card_raw])
    if not cards:
        return None
    card = cards[0]
    card.setdefault("id", new_id())
    lib = load_library()
    for i, c in enumerate(lib):
        if c["id"] == card["id"]:
            lib[i] = card
            break
    else:
        lib.append(card)
    save_library(lib)
    return card


def delete(card_id: str) -> bool:
    lib = load_library()
    kept = [c for c in lib if c["id"] != card_id]
    if len(kept) == len(lib):
        return False
    save_library(kept)
    return True


def _same(a: dict, b: dict) -> bool:
    strip = lambda c: {k: v for k, v in c.items() if k != "id"}   # noqa: E731
    return strip(a) == strip(b)


def import_cards(data) -> dict:
    """Merge a shared file into the library.

    A card already in the library — same id, or identical content under another
    id — is skipped.  A card whose id collides with a DIFFERENT card is kept
    under a fresh id rather than overwriting the player's own.
    """
    raw = unpack(data)
    incoming = normalize(raw)
    lib = load_library()
    ids = {c["id"] for c in lib}
    added = skipped = 0
    for card in incoming:
        if any(_same(card, c) for c in lib):
            skipped += 1
            continue
        if card.get("id") in ids or "id" not in card:
            card["id"] = new_id()
        lib.append(card)
        ids.add(card["id"])
        added += 1
    if added:
        save_library(lib)
    return {"added": added, "skipped": skipped, "invalid": len(raw) - len(incoming)}
