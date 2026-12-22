"""
civ_appender.py — Append or overwrite a civilization in an AoE2 DE DatFile.
"""

import json
import re
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

from genieutils.datfile import DatFile
from genieutils.civ import Civ
from genieutils.effect import Effect, EffectCommand
from genieutils.tech import Tech, ResearchLocation, ResearchResourceCost
from genieutils.unit import AttackOrArmor, TrainLocation, ResourceCost, ResourceStorage
from civ_schema import RETIRED_CIV_BONUSES, RETIRED_INTO_TREE

from bonus_catalog import civ_bonus_techs, team_bonus_tech, civ_bonus_ec_list, team_bonus_ec_list
import km_custom_uu

# ── EffectCommand types ───────────────────────────────────────────────────────
EC_SET       = 0
EC_RESOURCE  = 1
EC_ENABLE    = 2
EC_UPGRADE   = 3
EC_ADD       = 4
EC_MULTIPLY  = 5
EC_MUL_RESOURCE = 6  # cMulResource: a=resource_id, d=multiplier.  Scales a player
                     # resource rather than a unit attribute — the lever behind
                     # every "drop off +N%" and "resources last N% longer" bonus.
EC_SPAWN     = 7     # Spawn units: a=unit_id, b=building_id, c=COUNT, d unused.
                     # The count lives in `c`, and `d` is 0.0 on all 17 vanilla
                     # spawn commands — so this is the one scalable command type
                     # whose multiplier does NOT touch `d`.  Verified against the
                     # shipped DAT: "Start w/ 6 villagers" is c=3, "Free
                     # Villagers" c=2, "First Crusade" c=5 Serjeants.
EC_TECH_COST = 101   # Modify tech research cost: a=tech_id, b=res(0-3), c=mode, d=val
EC_TECH_TIME = 103   # Modify tech research time: a=tech_id, c=mode, d=val

# The `c` field on EC_TECH_COST / EC_TECH_TIME is a MODE, and it has four
# values, not the two an older comment here claimed.  Counted across the whole
# shipped DAT: mode 0 is "set" (169 cost commands, 141 of them to 0.0 = make it
# free), mode 1 and -1 add or subtract a flat amount (2 and 25 commands), and
# mode 2 MULTIPLIES — all 173 cost and 51 time commands using it carry a
# fraction (0.5, 0.75, 0.6, 0.25, 0.85, 0.67), which is how every "-50% tech
# cost" civ bonus is expressed.  Mode 2 therefore scales like EC_MULTIPLY.
TECH_MODE_SET      = 0
TECH_MODE_MULTIPLY = 2

# Resource 234, "Spawn Limit" (UGC guide): the number of spawning BUILDINGS that
# may produce units from an EC_SPAWN command in a technology.  Paired with an
# EC_SPAWN in every vanilla per-building spawn bonus, and never scaled by a card
# multiplier — see _scale_ec_for_multiplier.
RES_SPAWN_LIMIT = 234

# Resource 33, "Effect Function Number" (UGC guide): writing a non-zero N makes
# the engine call EffectFunction<N> in its own Effects.xs.  A tech that does this
# is implemented in a GAME SCRIPT, not in the DAT, so we cannot retarget what it
# affects — 24 vanilla effects use it and 10 are offered as UT presets here.
RES_EFFECT_FUNCTION = 33

# The ten unique techs that write resource 33 are implemented in the game's own
# Effects.xs, which we do not ship and cannot edit — the script has its unit ids
# baked in.  That only *matters* when the script names a unit our civ does not
# have, which in practice means another civ's unique unit; a script that works on
# Monks, cavalry, farmers or lumberjacks is fine, because we have those too.
#
# Keyed by EffectFunction number.  Only the ones we have something to say about
# are listed — a UT absent from this table gets no warning.
#   6  Coiled Serpent Array  CONFIRMED broken in-game 2026-09-18: the spearman
#      half of the aura worked, the unique-unit half did not, because the script
#      names the Shu White Feather Guard by id.
#   10 Red Cliffs Tactics    its DAT half sets fire damage on units 1968/1970
#      (Fire Archer, the Wu unique unit) and 2044 (Zhou Yu), so a civ without
#      Fire Archers loses that half; the scripted half very likely names them too.
# Known GOOD and deliberately not warned about: 14 Burgundian Vineyards and
# 15 Paper Money (both confirmed working once tech.repeatable was fixed).
# Untested but structurally safe — the card describes generic units only:
# 3 Ordo Cavalry (cavalry), 7 Bimaristan (Monks), 4 Tuntian (soldiers),
# 8 Stronghold (castles/towers), 5 Viking Chieftains (infantry), 25 Curare
# (foot archers + fortifications).
_XS_UT_NOTES: dict[int, str] = {
    6:  ("Coiled Serpent Array is implemented in one of the game's own scripts, "
         "which grants the bonus to the Shu unique unit by name. The Spearman "
         "half will work for your civ; the unique-unit half cannot be "
         "redirected and will not fire."),
    10: ("Red Cliffs Tactics targets the Wu Fire Archer specifically. Unless "
         "your civ fields Fire Archers, only the Demolition Ship half applies."),
    51: ("Butalmapu's Castle unique unit discount now runs from one of the "
         "game's own scripts, which knows the vanilla unique units by name. "
         "The Bolas Rider half still applies if your civ fields them; the "
         "discount will not reach your own unique unit."),
}

# ── Building IDs ──────────────────────────────────────────────────────────────
BUILDING_CASTLE      = 82
BUILDING_WONDER      = 276
BUILDING_BLACKSMITH  = 103

# ── Architecture ──────────────────────────────────────────────────────────────
# KM architecture value is 1-based; maps to a representative vanilla DAT civ
# whose building graphics are copied to the custom civ.
# Source: KM civbuilder.cpp repArch[] = {3,1,5,8,15,7,20,22,25,28,33}
_ARCH_REP_CIVS = [3, 1, 5, 8, 15, 7, 20, 22, 25, 28, 33, 21, 11]
# 12 = South American (Inca), 13 = Nordic (Vikings).  icon_set 13 is NEW in
# Viking Sagas — before it the Vikings were Central European (icon_set 1).
_ARCH_BUILDING_CLASSES = frozenset({3, 52, 27, 39})   # Building, Wall, Gate, Tower
# King/Cart/Merchant, Monk, Monk with Relic, Trade Cart, warship, and the Trade
# Cog (2) and Transport Ship (20): both have the warships' per-architecture art
# and were missed until 2026-12-01 (every custom civ sailed the Britons').
_ARCH_MOBILE_CLASSES   = frozenset({59, 18, 43, 19, 22, 2, 20})
# Units the class filters miss but that still carry regional art.  Unit 134
# (MONKX_D) is the dead Monk's corpse, left by both the Monk (125) and the Monk
# carrying a relic (286, class 43, swept in by class): its class (11) is shared
# with projectiles, so it can't be swept in by class.  Without it a fallen Monk
# leaves the replaced civ's body behind, whatever the Monk looked like alive.
_ARCH_EXTRA_UNITS = (134,)

# ── Monk skin ─────────────────────────────────────────────────────────────────
# Monk appearance is its own axis, NOT the architecture set: the Monk partitions
# the civs into 11 groups that cut across architecture (Britons and Goths share
# a Monk but not an architecture; Byzantines and Slavs share a Monk but not an
# architecture either).  Exactly three units carry it — verified by comparing
# every unit's per-civ graphic partition against the Monk's.
_MONK_SKIN_UNITS = (125, 134, 286)   # Monk, its corpse (MONKX_D), Monk with a relic (RMONK)
# value = the DAT civ index whose Monk art is copied.  Chronicles civs have a
# 12th skin but are excluded from the catalogue entirely (see memory).
MONK_SKIN_OPTIONS: list[dict] = [
    {"value": 1,  "label": "European",      "example": "Britons, Franks, Teutons, Poles"},
    {"value": 7,  "label": "Orthodox",      "example": "Byzantines, Slavs, Bulgarians"},
    {"value": 14, "label": "Mediterranean", "example": "Spanish, Italians, Portuguese"},
    {"value": 8,  "label": "Middle Eastern","example": "Persians, Saracens, Turks"},
    {"value": 12, "label": "Central Asian", "example": "Mongols, Huns, Cumans"},
    {"value": 5,  "label": "East Asian",    "example": "Japanese, Chinese, Koreans"},
    {"value": 28, "label": "South Asian",   "example": "Khmer, Dravidians, Gurjaras"},
    {"value": 25, "label": "African",       "example": "Ethiopians, Malians"},
    {"value": 15, "label": "Mesoamerican",  "example": "Aztecs, Mayans"},
    {"value": 21, "label": "Andean",        "example": "Inca, Mapuche, Muisca, Tupi"},
    # Civ 11's Monk (standing graphic 19519) is its own partition, shared only
    # with the Varangians and Danes.  NEW in Viking Sagas: before it the Vikings
    # used the European Monk, so this option is filtered out for a player whose
    # DAT predates the DLC.  The only other unoffered Monk belongs to the
    # Chronicles civs, which are deliberately blacklisted.
    {"value": 11, "label": "Nordic",        "example": "Vikings, Varangians, Danes"},
    # Scenario-editor Monks (2026-10-24, a player's request): value = the
    # Monk's unit id, never a civ index (those stop near 60).  Each has the
    # Monk's full trio — see SCENARIO_MONK_SKINS.
    {"value": 1023, "label": "Priest",        "example": "scenario editor"},
    {"value": 1940, "label": "Pagan Priest",  "example": "scenario editor"},
]
# Monk-skin value -> its units in _MONK_SKIN_UNITS order: the Monk, its corpse,
# the Monk carrying a relic.  Both priests leave the Priest's corpse (1024); the
# Pagan Priest draws its own decay over it (an undead graphic, copied with it).
# Same 30-task layout as the Monk, so the heal/convert graphics line up.
SCENARIO_MONK_SKINS: dict[int, tuple[int, int, int]] = {
    # The Priest picks a relic up into 1400 ("Priest with Relic", its own
    # icon), not 1025 — the same art, but 1025 shows the Monk's icon (#139,
    # read off its pick-up task: civ_overrides.relic_partner).
    1023: (1023, 1024, 1400),     # PRIEST, PRIEST_D, RPRIEST
    1940: (1940, 1024, 1941),     # PGPRIEST, PRIEST_D, RPGPRIEST
}


def monk_skin_units(dat: DatFile, value) -> list | None:
    """The source units for a Monk-skin value, in _MONK_SKIN_UNITS order, or
    None when this game doesn't have them: a scenario Monk's (SCENARIO_MONK_
    SKINS, from civ 0 — scenario units are the same for every civ) or a vanilla
    civ's own Monk, Monk corpse and Monk with a relic, as shipped."""
    if not isinstance(value, int):
        return None
    if value in SCENARIO_MONK_SKINS:
        units = dat.civs[0].units
        ids = SCENARIO_MONK_SKINS[value]
        got = [units[i] if i < len(units) else None for i in ids]
        # The Monk, its corpse and the relic carrier, or nothing.
        if any(u is None for u in got) or [u.class_ for u in got] != [18, 11, 43]:
            return None
        return got
    if 0 < value < len(dat.civs):
        units = _original_civ(dat, value).units
        return [units[i] if i < len(units) else None for i in _MONK_SKIN_UNITS]
    return None

# ── Unit skins: Trade Cart, King, Villager (#157) ────────────────────────────
# More units whose look is a civ's, separate from architecture as the Monk's
# is: the architecture's by default (_copy_architecture already gives the
# civ that), or one civ's when picked.  value = the DAT civ index whose
# units are copied, as shipped (_original_civ).  The options are the looks
# this game has, by the axis's `key` unit (skin_axis_options): the Trade Cart
# has five, the King ten, the Villager two (the Chronicles civs' is the other).
# `units` carry the look with their corpses; the Villager is every unit of its
# class (each job is a unit, and their tasks hold the carrying and working art).
UNIT_SKIN_AXES: dict[str, dict] = {
    "trade_cart_skin": {"label": "Trade Cart", "key": 128, "units": (128, 204)},
    "king_skin":       {"label": "King",       "key": 434, "units": (434,)},
    # Every architecture shares one Villager; the other is the Chronicles
    # civs', so the picker offers just that one, by that name (the user).
    "villager_skin":   {"label": "Villager",   "key": 83,  "class": 4,           # the villager class
                        "default_label": "Default", "named": "Chronicles"},
}
# A task's art, copied by position: every civ's villagers share one task layout.
_TASK_ART = ("moving_graphic_id", "proceeding_graphic_id", "working_graphic_id", "carrying_graphic_id")


def skin_axis_units(units, axis: str) -> list[int]:
    """The units an axis dresses, and the corpses they leave."""
    spec = UNIT_SKIN_AXES[axis]
    ids = list(spec.get("units", ()))
    if "class" in spec:
        ids = [i for i, u in enumerate(units) if u is not None and u.class_ == spec["class"]]
    out = []
    for i in ids:
        u = units[i] if 0 <= i < len(units) else None
        if u is None:
            continue
        out.append(i)
        if u.dead_unit_id >= 0 and u.dead_unit_id not in out:
            out.append(u.dead_unit_id)
    return out


def skin_axis_options(dat: DatFile, axis: str) -> list[dict]:
    """[{value: civ index, civs: [civ index, ...]}] — one per look the game
    has, the first civ that wears it standing for the rest."""
    key = UNIT_SKIN_AXES[axis]["key"]
    groups: dict = {}
    for i in range(1, len(dat.civs)):
        units = _original_civ(dat, i).units
        u = units[key] if key < len(units) else None
        if u is not None:
            groups.setdefault(tuple(u.standing_graphic), []).append(i)
    return [{"value": civs[0], "civs": civs} for civs in groups.values()]


def copy_skin_axis(src_civ, dst_civ, axis: str) -> int:
    """One civ's look of an axis onto another: _UNIT_SKIN_FIELDS, and each
    task's art by position.  Sounds stay (the voice axis owns them).
    Returns the units dressed."""
    n = 0
    for i in skin_axis_units(src_civ.units, axis):
        src = src_civ.units[i]
        dst = dst_civ.units[i] if i < len(dst_civ.units) else None
        if dst is None:
            continue
        copy_unit_skin(src, dst)
        dst.undead_graphic = src.undead_graphic
        copy_task_art(src, dst)
        n += 1
    return n


# ── Monastery skin ────────────────────────────────────────────────────────────
# The Monastery is its own axis too: its art is per civ, not per architecture
# set (Goths and Teutons share one; the Mongols, Huns, Cumans and Khitans build
# an animated shrine).  Five units carry it: the Monastery (104), its three
# age versions (30-32) and its rubble (1421, class 14, which the architecture
# pass never reached).  value = the DAT civ index whose Monastery is copied;
# the draft key is the schema's long-reserved `monastery_skin_building`.
# Chronicles civs' Monasteries are left out, as their Monks are.
_MONASTERY_SKIN_UNITS = (30, 31, 32, 104)
_MONASTERY_RUBBLE = 1421
MONASTERY_SKIN_OPTIONS: list[dict] = [
    {"value": 1,  "label": "Western European", "example": "Britons, Franks, Celts, Burgundians"},
    {"value": 3,  "label": "Central European", "example": "Goths, Teutons"},
    {"value": 22, "label": "Eastern European", "example": "Slavs, Magyars, Poles, Bohemians"},
    {"value": 7,  "label": "Byzantine",        "example": "Byzantines, Sicilians, Romans, Armenians"},
    {"value": 14, "label": "Mediterranean",    "example": "Spanish, Italians, Portuguese"},
    {"value": 11, "label": "Nordic",           "example": "Vikings, Varangians, Danes"},
    {"value": 8,  "label": "Middle Eastern",   "example": "Persians, Saracens, Turks, Berbers"},
    {"value": 12, "label": "Steppe Shrine",    "example": "Mongols, Huns, Cumans, Khitans"},
    {"value": 33, "label": "Central Asian",    "example": "Tatars"},
    {"value": 5,  "label": "East Asian",       "example": "Japanese, Chinese, Koreans"},
    {"value": 28, "label": "Southeast Asian",  "example": "Khmer, Malay, Burmese"},
    {"value": 20, "label": "South Asian",      "example": "Hindustanis, Dravidians, Bengalis"},
    {"value": 25, "label": "Ethiopian",        "example": "Ethiopians"},
    {"value": 26, "label": "West African",     "example": "Malians"},
    {"value": 15, "label": "Mesoamerican",     "example": "Aztecs, Mayans"},
    {"value": 21, "label": "Andean",           "example": "Incas, Muisca, Mapuche, Tupi"},
    # Scenario buildings on the Monastery's 3x3 (#198), as the Priest is a Monk
    # look: value is the unit id, past the civs (SCENARIO_MONASTERY_SKINS).
    {"value": 1712, "label": "Pagan Shrine",   "example": "scenario editor", "scenario": True},
    {"value": 1264, "label": "Shrine",         "example": "scenario editor", "scenario": True},
]
SCENARIO_MONASTERY_SKINS = frozenset(o["value"] for o in MONASTERY_SKIN_OPTIONS if o.get("scenario"))


# A destroyed building leaves its rubble: a separate unit (its dead_unit_id,
# class 14, or 11 for a few Dark Age ones) whose art is per civ like the
# building's.  No class filter reaches it, so until 2026-10-24 every custom civ
# left the template's (Western European) rubble for every building — the
# Monastery's was found first and fixed on its own (1421).
_RUBBLE_CLASSES = frozenset({11, 14})


def _copy_rubble(src_units, dst_units, building_ids, skip=frozenset()) -> None:
    """Give each building's rubble the source civ's art, except the rubble
    units in `skip`."""
    for b in building_ids:
        src = src_units[b] if b < len(src_units) else None
        if src is None or not 0 <= src.dead_unit_id < min(len(src_units), len(dst_units)):
            continue
        if src.dead_unit_id in skip:
            continue
        r_src, r_dst = src_units[src.dead_unit_id], dst_units[src.dead_unit_id]
        if r_src is None or r_dst is None or r_src.class_ not in _RUBBLE_CLASSES:
            continue
        r_dst.standing_graphic = r_src.standing_graphic
        r_dst.dying_graphic    = r_src.dying_graphic
        r_dst.undead_graphic   = r_src.undead_graphic


def _copy_scenario_monastery_skin(dat: DatFile, unit_id: int, dst_civ) -> bool:
    """A scenario building's art on the four Monastery units (#198): the
    Pagan Shrine and Shrine stand on the Monastery's 3x3 with its box.  Its
    graphics only, every age alike (the shrine has one look); the Monastery
    keeps its own building data — garrison, sounds, what it trains — and its
    rubble takes the shrine's.  False when this game lacks the unit."""
    src_units = dat.civs[0].units
    src = src_units[unit_id] if 0 <= unit_id < len(src_units) else None
    if src is None or src.type != 80:
        return False
    for i in _MONASTERY_SKIN_UNITS:
        dst = dst_civ.units[i] if i < len(dst_civ.units) else None
        if dst is None:
            continue
        dst.standing_graphic = src.standing_graphic
        dst.dying_graphic    = src.dying_graphic
        dst.undead_graphic   = src.undead_graphic
        dst.damage_graphics  = deepcopy(src.damage_graphics)
        if src.building is not None and dst.building is not None:
            for f in ("construction_graphic_id", "snow_graphic_id", "destruction_graphic_id",
                      "destruction_rubble_graphic_id", "researching_graphic", "research_completed_graphic"):
                setattr(dst.building, f, getattr(src.building, f))
    rubble = src_units[src.dead_unit_id] if 0 <= src.dead_unit_id < len(src_units) else None
    mine = dst_civ.units[_MONASTERY_RUBBLE] if _MONASTERY_RUBBLE < len(dst_civ.units) else None
    if rubble is not None and mine is not None:
        mine.standing_graphic, mine.dying_graphic = rubble.standing_graphic, rubble.dying_graphic
    return True


def _copy_monastery_skin(src_civ, dst_civ) -> None:
    """Copy the Monastery's look (MONASTERY_SKIN_OPTIONS) from one civ to
    another: the same fields _copy_architecture copies for a building, on the
    four Monastery units, and the rubble's graphics.  Runs after the
    architecture pass, so an explicit choice wins; with no choice it copies
    the architecture's own, which is how the rubble gets there at all."""
    src_units, dst_units = src_civ.units, dst_civ.units
    for i in _MONASTERY_SKIN_UNITS:
        if i >= len(src_units) or i >= len(dst_units):
            continue
        src, dst = src_units[i], dst_units[i]
        if src is None or dst is None:
            continue
        dst.standing_graphic = src.standing_graphic
        dst.dying_graphic    = src.dying_graphic
        dst.undead_graphic   = src.undead_graphic
        dst.damage_graphics  = deepcopy(src.damage_graphics)
        dst.building         = deepcopy(src.building)
        if src.creatable is not None and dst.creatable is not None:
            dst.creatable.garrison_graphic = src.creatable.garrison_graphic
    i = _MONASTERY_RUBBLE
    if i < len(src_units) and i < len(dst_units) and src_units[i] is not None and dst_units[i] is not None:
        dst_units[i].standing_graphic = src_units[i].standing_graphic
        dst_units[i].dying_graphic    = src_units[i].dying_graphic
        dst_units[i].undead_graphic   = src_units[i].undead_graphic


# ── Starting scout ────────────────────────────────────────────────────────────
# civ.resources[263] holds the unit the civ starts the game with alongside its
# Villagers.  Vanilla uses only four values: every civ is 448 (Scout Cavalry)
# except Aztecs/Mayans (751), Gurjaras (1755) and the four Andean civs (2550).
# The unit does NOT have to be trainable by the civ — Incas start with a Champi
# Runner while training the Militia line — so this is a free choice.
STARTING_SCOUT_RESOURCE = 263
STARTING_SCOUT_UNITS: dict[int, str] = {
    448:  "Scout Cavalry",
    751:  "Eagle Scout",
    1755: "Camel Scout",
    2550: "Champi Runner",
}


def starting_scout_ok(dat: DatFile, value) -> bool:
    """May a civ start with unit `value` (#134)?  Any land unit the game has —
    one the civ can't train too, as the Incas' Champi Runner — but not a
    building, a ship (it would start on land) or a dead-unit/projectile."""
    from added_lines import NAVAL_CLASSES
    if not isinstance(value, int) or isinstance(value, bool):
        return False
    units = dat.civs[0].units
    u = units[value] if 0 <= value < len(units) else None
    return (u is not None and u.type == 70 and u.creatable is not None
            and u.class_ not in NAVAL_CLASSES and u.speed > 0)

# ── KM UU index → (make_avail_tech_id, elite_upgrade_tech_id) ────────────────
# Source: fritz-net/AoE2-Civbuilder modding/civbuilder.cpp uuTechIDs[] init +
#         modding/enums/tech_ids.h.  Indices 0-38, 45, and 78-87 are real
#         vanilla DE units. The rest of 39-77 (there is no 88+ — KM's
#         uu_ids.h tops out at 77) are from-scratch KM creations with no
#         vanilla unit to point to; those are handled by km_custom_uu.py
#         instead of this dict (see apply_civ's km_uu_is_custom branch).
_KM_UU_TECHS: dict[int, tuple[int, int]] = {
    0:  (263, 360),   # Longbowman
    1:  (275, 363),   # Throwing Axeman
    2:  (446, 365),   # Huskarl
    3:  (276, 364),   # Teutonic Knight
    4:  (262, 366),   # Samurai
    5:  (268, 362),   # Chu Ko Nu
    6:  (267, 361),   # Cataphract
    7:  (269, 368),   # Mameluke
    8:  (274, 367),   # War Elephant
    9:  (271, 369),   # Janissary
    10: (399, 398),   # Berserk
    11: (273, 371),   # Mangudai
    12: (277, 370),   # Woad Raider
    13: (58,  60),    # Conquistador
    14: (431, 432),   # Jaguar Warrior
    15: (26,  27),    # Plumed Archer
    16: (1,   2),     # Tarkan
    17: (449, 450),   # War Wagon
    18: (467, 468),   # Genoese Crossbowman
    19: (839, 840),   # Ghulam
    20: (508, 509),   # Kamayuk
    21: (471, 472),   # Magyar Huszar
    22: (503, 504),   # Boyar
    23: (562, 563),   # Organ Gun
    24: (568, 569),   # Shotel Warrior
    25: (566, 567),   # Gbeto
    26: (564, 565),   # Camel Archer
    27: (614, 615),   # Ballista Elephant
    28: (616, 617),   # Karambit Warrior
    29: (618, 619),   # Arambai
    30: (620, 621),   # Rattan Archer
    31: (677, 678),   # Konnik
    32: (679, 680),   # Keshik
    33: (681, 682),   # Kipchak
    34: (683, 684),   # Leitis
    35: (750, 751),   # Coustillier
    36: (752, 753),   # Serjeant
    37: (778, 779),   # Obuch
    38: (780, 781),   # Hussite Wagon
    78: (829, 830),   # Chakram Thrower
    79: (825, 826),   # Urumi Swordsman
    80: (827, 828),   # Ratha
    81: (917, 918),   # Composite Bowman
    82: (919, 920),   # Monaspa
    83: (1063, 1064), # White Feather Guard (HKUCAV)
    84: (1073, 1074), # Fire Archer
    85: (1035, 1036), # Tiger Cavalry
    86: (990, 991),   # Iron Pagoda
    87: (1001, 1002), # Liao Dao
    45: (881, 882),   # Centurion — real vanilla DE unit (Romans, civ 43),
                      # not a KM-custom creation despite sitting inside the
                      # 39-77 custom-UU index range.
    # Mesoamerican DLC unique units (confirmed DAT enable/elite tech IDs)
    88: (1375, 1376), # Kona (Mapuche)
    89: (1377, 1378), # Bolas Rider (Mapuche)
    90: (1388, 1389), # Blackwood Archer (Tupi)
    91: (1390, 1391), # Ibirapema Warrior (Tupi)
    92: (1363, 1364), # Guecha Warrior (Muisca)
    93: (1400, 1401), # Temple Guard (Muisca)
    # Viking Sagas unique units.  Same shape as the Mesoamerican set: the
    # make-avail tech is civ-gated (60/61/62) and auto-fires in the Castle Age,
    # the elite upgrade researches at the Castle.
    94: (1461, 1462), # Hearth Troop (Saxons)
    95: (1471, 1472), # Jarl (Varangians)
    96: (1481, 1482), # Jomsviking (Danes)
    # Chronicles Castle units (2026-10-10).  Their make-avail techs are
    # civ-gated on the standard Castle Age and the elite upgrades on the
    # standard Imperial Age, like the Viking Sagas set.  They were unlock cards
    # (447-450, 452, 453); as unique units they train at the Castle in the UU
    # slot.  Their names live in the Chronicles string table, so apply_civ
    # names them through _name_chronicles_units (_CHRONICLES_UU_CARDS).
    97:  (1114, 1115), # Immortal (Achaemenids)
    98:  (1124, 1125), # Strategos (Athenians)
    99:  (1134, 1135), # Hippeus (Athenians)
    100: (1288, 1289), # Companion Cavalry (Macedonians)
    101: (1300, 1301), # Rhomphaia Warrior (Thracians)
    102: (1325, 1326), # Pattiyodha Longbowman (Puru)
}

# Chronicles UU index -> the unlock card whose spec names the unit's forms.
_CHRONICLES_UU_CARDS: dict[int, int] = {97: 447, 98: 448, 99: 449, 100: 450, 101: 452, 102: 453}

# Display names for KM UU indices. Vanilla indices (0-38, 78-87) are creatable
# units in our pipeline. KM-custom indices (39-77, 88+) are not creatable here,
# but we still surface their names for the civ-picker description block.
# Mirrors the full `uniqueNames` table in Fritz's process_mod/modStrings.js.
_KM_UU_NAMES: dict[int, str] = {
    0:  "Longbowman",
    1:  "Throwing Axeman",
    2:  "Huskarl",
    3:  "Teutonic Knight",
    4:  "Samurai",
    5:  "Chu Ko Nu",
    6:  "Cataphract",
    7:  "Mameluke",
    8:  "War Elephant",
    9:  "Janissary",
    10: "Berserk",
    11: "Mangudai",
    12: "Woad Raider",
    13: "Conquistador",
    14: "Jaguar Warrior",
    15: "Plumed Archer",
    16: "Tarkan",
    17: "War Wagon",
    18: "Genoese Crossbowman",
    19: "Ghulam",
    20: "Kamayuk",
    21: "Magyar Huszar",
    22: "Boyar",
    23: "Organ Gun",
    24: "Shotel Warrior",
    25: "Gbeto",
    26: "Camel Archer",
    27: "Ballista Elephant",
    28: "Karambit Warrior",
    29: "Arambai",
    30: "Rattan Archer",
    31: "Konnik",
    32: "Keshik",
    33: "Kipchak",
    34: "Leitis",
    35: "Coustillier",
    36: "Serjeant",
    37: "Obuch",
    38: "Hussite Wagon",
    39: "Crusader Knight",
    40: "Xolotl Warrior",
    41: "Saboteur",
    42: "Ninja",
    43: "Flamethrower",
    44: "Photonman",
    45: "Centurion",
    46: "Apukispay",
    47: "Monkey Boy",
    48: "Amazon Warrior",
    49: "Amazon Archer",
    50: "Iroquois Warrior",
    51: "Hetaireia",
    52: "Gendarme",
    53: "Cuahchiqueh",
    54: "Ritterbruder",
    55: "Kazak",
    56: "Szlachcic",
    57: "Cuirassier",
    58: "Rajput",
    59: "Seljuk Archer",
    60: "Numidian Javelinman",
    61: "Sosso Guard",
    62: "Swiss Pikeman",
    63: "Headhunter",
    64: "Teulu",
    65: "Maillotin",
    66: "Hashashin",
    67: "Highlander",
    68: "Stradiot",
    69: "Ahosi",
    70: "Landsknecht",
    71: "Clibinarii",
    72: "Silahtar",
    73: "Jaridah",
    74: "Wolf Warrior",
    75: "Warrior Monk",
    76: "Castellan",
    77: "Wind Warrior",
    78: "Chakram Thrower",
    79: "Urumi Swordsman",
    80: "Ratha",
    81: "Composite Bowman",
    82: "Monaspa",
    83: "White Feather Guard",
    84: "Fire Archer",
    85: "Tiger Cavalry",
    86: "Iron Pagoda",
    87: "Liao Dao",
    # Mesoamerican DLC
    88: "Kona",
    89: "Bolas Rider",
    90: "Blackwood Archer",
    91: "Ibirapema Warrior",
    92: "Guecha Warrior",
    93: "Temple Guard",
    # Viking Sagas
    94: "Hearth Troop",
    95: "Jarl",
    96: "Jomsviking",
    # Chronicles (Castle units)
    97:  "Immortal",
    98:  "Strategos",
    99:  "Hippeus",
    100: "Companion Cavalry",
    101: "Rhomphaia Warrior",
    102: "Pattiyodha Longbowman",
    # Scenario units, 103-117: km_custom_uu.SCENARIO_UUS names them.
    **{i: name for i, (name, _base, _elite) in km_custom_uu.SCENARIO_UUS.items()},
}

# ── Display names for build-log messages ─────────────────────────────────────
# `unit.name` is the DAT's internal codename, which is frequently nothing like
# what the player sees — 775 is 'MONKY' (the Missionary), 1137 is 'TIGER' (an
# elephant slot), 1572 is 'MERCHANT'.  A warning naming 'MONKY' sends the user
# hunting for a unit that does not exist under that name, so log messages
# resolve the real name through unit.language_dll_name against the game's
# vanilla string table, and keep the id and codename alongside it.
#
# Only the player's own copy, so names follow their patch (our bundled copy was
# removed 2026-10-21).  The custom bonus picker names every unit, building and
# tech from this table too: with no game found it has no names to show, and
# once came up with only the six whose names are hard-coded — the wizard asks
# for the game first.
_STRING_LINE_RE = re.compile(r'^\s*(\d+)\s+"(.*)"\s*$')
_vanilla_strings: dict[int, str] | None = None
_vanilla_strings_key: Path | None = None    # dat_reader.last_loaded it was read for


def _strings_source() -> Path | None:
    """The key-value file _string_table reads: the loaded game's, or None."""
    import dat_reader
    dat = dat_reader.last_loaded or dat_reader.find_game_dat()
    return dat_reader.find_game_strings(dat)


def _string_table() -> dict[int, str]:
    """id -> English display string, from the game's key-value file.

    Re-read when a different DAT has been loaded since, so the strings belong
    to the game being built."""
    global _vanilla_strings, _vanilla_strings_key
    import dat_reader
    if _vanilla_strings is None or dat_reader.last_loaded != _vanilla_strings_key:
        _vanilla_strings_key = dat_reader.last_loaded
        table: dict[int, str] = {}
        path = _strings_source()
        try:
            if path:
                with open(path, encoding="utf-8") as fh:
                    for line in fh:
                        m = _STRING_LINE_RE.match(line)
                        if m:
                            table[int(m.group(1))] = m.group(2)
        except OSError:
            pass  # log prettiness is never worth failing a build over
        if not table:
            print("[strings] WARNING: no key-value strings found — unit, building "
                  "and tech names will be missing", flush=True)
        _vanilla_strings = table
    return _vanilla_strings


def _is_enable(ec) -> bool:
    """EC_ENABLE that shows a unit.  b=1 is the usual form, but vanilla also
    enables with b=-1 (27 commands: Hearth Troop, Flemish Revolution, every
    Chronicles unit), and only b=0 hides — so "enable" is b != 0."""
    return ec.type == 2 and int(ec.b) != 0


# Names we wrote ourselves, by string id.  Every CAMPAIGN_STRING_POOL id is a
# vanilla CAMPAIGN line we repurpose, so looking one up in the vanilla table
# returns dialogue ("Bertrand: Mmmm...venison.") — never the unit's name.
_OWN_STRING_NAMES: dict[int, str] = {}


def _display_name(sid: int, codename: str | None) -> str | None:
    """A unit's display name for logs and warnings: our own name for a pool id,
    otherwise the vanilla string, otherwise the codename."""
    if sid in _CAMPAIGN_POOL_SET:
        return _OWN_STRING_NAMES.get(sid) or codename
    return _string_table().get(sid) or codename


def unit_label(dat: DatFile, civ_index: int, unit_id: int) -> str:
    """'775 (Missionary)' for logs — display name, falling back to the codename.

    Always keeps the id, because the id is what the user reports back to us and
    what every other tool in the pipeline speaks.
    """
    try:
        unit = dat.civs[civ_index].units[unit_id]
    except (IndexError, TypeError):
        unit = None
    if unit is None:
        return f"{unit_id} (?)"
    name = _display_name(getattr(unit, "language_dll_name", -1) or -1,
                         getattr(unit, "name", None)) or "?"
    return f"{unit_id} ({name})"


def unit_labels(dat: DatFile, civ_index: int, unit_ids) -> str:
    """Comma-joined unit_label() for a collection, in id order."""
    return ", ".join(unit_label(dat, civ_index, u) for u in sorted(unit_ids))


_TEAM_BONUS_NAMES_PATH = Path(__file__).parent / "team_bonus_names.json"
_team_bonus_names: dict[str, str] | None = None


def team_bonus_label(tb_id: int) -> str:
    """'#75 (Mounted archers -50% frame delay)' for logs."""
    global _team_bonus_names
    if _team_bonus_names is None:
        try:
            _team_bonus_names = json.loads(
                _TEAM_BONUS_NAMES_PATH.read_text(encoding="utf-8"))
        except OSError:
            _team_bonus_names = {}
    name = _team_bonus_names.get(str(tb_id))
    return f"#{tb_id} ({name})" if name else f"#{tb_id}"


# ── String ID allocation ──────────────────────────────────────────────────────
# Confirmed by scanning the actual shipped key-value-strings-utf8.txt (a real
# extract, not a guess): vanilla content is NOT confined to a low range like
# "0-26xxx" — campaign dialogue, scenario strings, and UI text are scattered
# as high as ~590000, including dense clusters throughout 40000-47000 and
# 75000-76000+ (e.g. 75001 = "Alexios Komnenos", a campaign character name).
# Our previous bases (40000, 75000) collided with real, currently-shipped
# vanilla strings — not a future risk, an active one. 600000+ is the first
# verified-clear range (checked 600000-900000 plus every offset we actually
# compute from these bases: +0, +1000, +100000, +150000). No range is
# permanently guaranteed against a future DLC ever reaching this high, but
# at ~300k IDs of headroom past anything currently shipped, that's about as
# future-proof as a shared, vendor-controlled namespace allows — and if it
# ever does need to move again, it's a one-line constant change.
# Each custom civ gets a block of STRING_BLOCK_SIZE IDs.
STRING_BASE       = 620000
STRING_BLOCK_SIZE = 100

# Offsets within each civ's string block
STR_CIV_NAME    = 0
STR_UU_NAME     = 1
STR_CASTLE_UT   = 2
STR_IMPERIAL_UT = 3

# AoE2 DLL offset conventions: name+0, creation tooltip = name+1000, help = name+100000
DLL_CREATION_OFFSET  = 1000
DLL_HELP_OFFSET      = 100000
DLL_TECH_TREE_OFFSET = 150000

# UT name strings live in their own high-range block so the engine treats them as
# brand-new strings rather than overrides of vanilla 7xxx tech names. Overriding
# vanilla IDs works for the "research complete" toast but NOT for the in-game
# Castle UT button label — confirmed in-game by comparing our mod (which reused
# vanilla 7419 for Britons' Yeomen slot and showed "Yeomen" on the button) to
# NapKingCole's Unhinged Empires mod (which uses 79xxx-range IDs and shows the
# correct UT name). Moved off the original 75000 base (see STRING_BASE comment
# above — that range is live vanilla campaign content) to a verified-clear
# range; still conflict-free with NapKingCole's 79xxx since we're nowhere near it.
STR_UT_BASE       = 650000
STR_UT_PER_CIV    = 10  # 0=Castle UT, 1=Imperial UT, 2=Imperial Scorpion (308),
                        # 3=Royal Battle Elephant (309), 4=Royal Lancer (310),
                        # 5=KM-custom UU elite TECH name (km_custom_uu.py),
                        # 6=KM-custom UU unit name, 7=KM-custom UU elite unit
                        # name — all 10 slots now spoken for; bump this
                        # constant if a future feature needs an 11th.

# llm/advanced_techniques.md (empirically tested, not a DAT-format limit —
# the unit/tech struct fields are full 32-bit ints) found that the engine's
# in-game "currently training" hover tooltip silently shows nothing if
# language_dll_creation exceeds 65535. Needs its own low, verified-clear
# range distinct from STRING_BASE/STR_UT_BASE above (those are deliberately
# high specifically to dodge vanilla content, which would be wrong here).
# Confirmed clear via the same extracted-strings scan: only 9 vanilla IDs
# exist in 50000-60000 (all in 50001-50013, scenario-editor UI text) —
# starting at 50100 stays clear with room to spare under the 65536 ceiling.
LOW_STR_BASE    = 50100
LOW_STR_PER_CIV = 4   # 0=KM-custom UU creation tooltip, 1=KM-custom Elite
                      # unit creation tooltip, 2-3 reserved.

# ── Campaign-string override pool (the ONLY working string mechanism) ──────
# *** CONFIRMED: AoE2 DE's modded-strings overlay can ONLY override IDs that
# already exist in the base game's string table. *** A brand-new id (the
# old STRING_BASE/STR_UT_BASE/LOW_STR_BASE scheme, and the fixed
# 660001+/50090+ ids this section used to hardcode) is silently ignored, no
# matter how correctly it's written to the DAT or the strings file — verified
# live, including via an actual Steam Workshop publish, not just a local
# install. Overriding an EXISTING vanilla id worked immediately. See memory
# project_string_id_engine_limit.md for the full incident writeup.
#
# Pool of 1813 real, currently-defined vanilla string IDs, harvested from
# two groups of historically-themed campaigns/scenario packs (Bayinnaung 1-5
# + Le Loi 1-6 + Palermo/Prague/Porto/Plymouth/Philadelphia/Peru campaigns;
# and separately Wallace 1-7 + Joan 1-6 + Barbarossa 1-6 + Saladin 1-6 +
# Genghis Khan 1-6 + Attila 1-6 + El Cid 1-6 + Montezuma 1-6 + the single
# historical-battle scenarios Tours/Vinlandsaga/Hastings/Manzikert/
# Agincourt/Lepanto/Kyoto/Noryang Point). Deliberately restricted to IDs
# ACTUALLY DEFINED in the vanilla file (not just numerically in-range) —
# undefined-but-nearby IDs are unverified and might behave like brand-new
# ones. One known dangerous gap was found and excluded while building this:
# ids 50001-50013 sit physically between two campaign sections in the
# shipped file but are GENERIC scenario-difficulty-selector UI text used by
# every campaign, not scoped to one — confirmed by content ("Standard --
# Choose this if you have played the William Wallace campaign...") and
# excluded from the pool.
#
# Cost of using this pool: any player who has this mod's UI half active AND
# specifically plays one of the campaigns/scenarios above will see our
# override text instead of that mission's real dialogue/player names.
# Skirmish, multiplayer, and every other campaign are unaffected. Document
# this trade-off for end users (e.g. "disable the UI mod before playing
# campaigns").
CAMPAIGN_STRING_POOL: list[int] = [
    69800, 69801, 69802, 69803, 69804, 69805, 69808, 69809, 69810, 69811,
    69812, 69813, 69814, 69815, 69816, 69817, 69818, 69819, 69820, 69821,
    69822, 69823, 69824, 69825, 69826, 69827, 69828, 69829, 69830, 69831,
    69832, 69833, 69834, 69835, 69836, 69837, 69838, 69900, 69901, 69902,
    69903, 69904, 69905, 69908, 69909, 69910, 69911, 69912, 69913, 69914,
    69915, 69916, 69917, 69918, 69919, 69920, 69921, 69922, 69923, 69924,
    69925, 69926, 69927, 69928, 70000, 70001, 70002, 70003, 70004, 70005,
    70008, 70009, 70010, 70011, 70012, 70013, 70014, 70015, 70016, 70017,
    70018, 70019, 70020, 70021, 70022, 70023, 70024, 70025, 70026, 70027,
    70028, 70029, 70030, 70031, 70032, 70033, 70034, 70035, 70036, 70037,
    70038, 70100, 70101, 70102, 70103, 70104, 70105, 70106, 70108, 70109,
    70110, 70111, 70112, 70113, 70114, 70115, 70116, 70117, 70118, 70119,
    70120, 70121, 70122, 70123, 70124, 70125, 70126, 70127, 70128, 70129,
    70130, 70131, 70132, 70133, 70134, 70135, 70136, 70200, 70201, 70202,
    70203, 70204, 70205, 70206, 70208, 70209, 70210, 70211, 70212, 70213,
    70214, 70215, 70216, 70217, 70218, 70219, 70220, 70221, 70222, 70223,
    70224, 70225, 70226, 70227, 70228, 70229, 70230, 70231, 70232, 70233,
    70234, 70235, 70236, 70237, 70238, 70300, 70301, 70302, 70303, 70304,
    70305, 70306, 70307, 70308, 70309, 70310, 70311, 70312, 70313, 70314,
    70315, 70316, 70317, 70318, 70319, 70320, 70321, 70322, 70323, 70324,
    70325, 70326, 70331, 70332, 70333, 70338, 70339, 70400, 70401, 70402,
    70403, 70404, 70408, 70409, 70410, 70411, 70412, 70413, 70414, 70415,
    70416, 70417, 70418, 70419, 70420, 70421, 70422, 70423, 70424, 70425,
    70426, 70427, 70428, 70429, 70430, 70431, 70432, 70500, 70501, 70502,
    70503, 70504, 70508, 70509, 70510, 70511, 70512, 70513, 70514, 70515,
    70516, 70517, 70518, 70519, 70520, 70521, 70522, 70523, 70524, 70525,
    70526, 70527, 70528, 70529, 70530, 70531, 70532, 70533, 70534, 70535,
    70536, 70537, 70538, 70539, 70540, 70541, 70542, 70543, 70544, 70600,
    70601, 70602, 70603, 70604, 70605, 70608, 70609, 70610, 70611, 70612,
    70613, 70614, 70615, 70616, 70617, 70618, 70619, 70620, 70621, 70622,
    70623, 70624, 70700, 70701, 70702, 70703, 70704, 70705, 70708, 70709,
    70710, 70711, 70712, 70713, 70714, 70715, 70716, 70717, 70718, 70719,
    70720, 70721, 70722, 70723, 70724, 70725, 70726, 70727, 70728, 70729,
    70730, 70731, 70732, 70733, 70734,
    44000, 44001, 44008, 44009, 44010, 44011, 44012, 44013, 44014, 44015, 44016,
    44017, 44018, 44019, 44020, 44021, 44022, 44023, 44024, 44025, 44026, 44027,
    44028, 44029, 44030, 44031, 44100, 44108, 44109, 44110, 44111, 44112, 44113,
    44114, 44115, 44116, 44117, 44118, 44119, 44120, 44121, 44122, 44123, 44124,
    44125, 44126, 44200, 44208, 44209, 44210, 44211, 44212, 44213, 44214, 44215,
    44216, 44217, 44218, 44219, 44220, 44221, 44222, 44223, 44224, 44225, 44226,
    44227, 44228, 44229, 44230, 44231, 44300, 44301, 44308, 44309, 44310, 44311,
    44312, 44313, 44314, 44315, 44316, 44317, 44318, 44319, 44320, 44321, 44322,
    44323, 44324, 44325, 44326, 44327, 44328, 44329, 44330, 44331, 44400, 44401,
    44408, 44409, 44410, 44411, 44412, 44413, 44414, 44415, 44416, 44417, 44418,
    44419, 44420, 44421, 44422, 44423, 44424, 44425, 44426, 44427, 44428, 44429,
    44430, 44431, 44432, 44433, 44434, 44435, 44436, 44437, 44438, 44439, 44500,
    44501, 44502, 44508, 44509, 44510, 44511, 44512, 44513, 44514, 44515, 44516,
    44517, 44518, 44519, 44520, 44521, 44522, 44523, 44524, 44525, 44526, 44527,
    44528, 44529, 44530, 44531, 44532, 44533, 44534, 44535, 44536, 44537, 44600,
    44601, 44602, 44608, 44609, 44610, 44611, 44612, 44613, 44614, 44615, 44616,
    44617, 44618, 44619, 44620, 44621, 44622, 44623, 44624, 44625, 44626, 44627,
    44628, 44629, 44630, 44700, 44701, 44702, 44703, 44704, 44705, 44708, 44709,
    44710, 44711, 44712, 44713, 44714, 44715, 44716, 44717, 44718, 44719, 44720,
    44721, 44722, 44723, 44724, 44725, 44726, 44727, 44728, 44729, 44730, 44731,
    44732, 44733, 44734, 44735, 44736, 44737, 44738, 44800, 44801, 44802, 44803,
    44804, 44805, 44806, 44808, 44809, 44810, 44811, 44812, 44813, 44814, 44815,
    44816, 44817, 44818, 44819, 44820, 44821, 44822, 44823, 44824, 44825, 44826,
    44827, 44828, 44829, 44830, 44831, 44832, 44833, 44834, 44835, 44836, 44900,
    44901, 44902, 44903, 44908, 44909, 44910, 44911, 44912, 44913, 44914, 44915,
    44916, 44917, 44918, 44919, 44920, 44921, 44922, 44923, 44924, 44925, 44926,
    44927, 44928, 44929, 45000, 45001, 45002, 45003, 45004, 45008, 45009, 45010,
    45011, 45012, 45013, 45014, 45015, 45016, 45017, 45018, 45019, 45020, 45021,
    45022, 45023, 45024, 45025, 45026, 45027, 45028, 45029, 45100, 45101, 45102,
    45103, 45104, 45108, 45109, 45110, 45111, 45112, 45113, 45114, 45115, 45116,
    45117, 45118, 45119, 45120, 45121, 45122, 45123, 45124, 45125, 45126, 45127,
    45128, 45129, 45130, 45131, 45200, 45201, 45202, 45203, 45208, 45209, 45210,
    45211, 45212, 45213, 45214, 45215, 45216, 45217, 45218, 45219, 45220, 45221,
    45222, 45223, 45224, 45225, 45226, 45227, 45228, 45229, 45230, 45231, 45232,
    45233, 45234, 45235, 45236, 45300, 45301, 45302, 45303, 45304, 45305, 45306,
    45307, 45308, 45309, 45310, 45311, 45312, 45313, 45314, 45315, 45316, 45317,
    45400, 45401, 45402, 45403, 45404, 45408, 45409, 45410, 45411, 45412, 45413,
    45414, 45415, 45416, 45417, 45418, 45500, 45501, 45502, 45503, 45504, 45508,
    45509, 45510, 45511, 45512, 45513, 45514, 45515, 45516, 45517, 45518, 45519,
    45600, 45601, 45602, 45603, 45604, 45608, 45609, 45610, 45611, 45612, 45613,
    45614, 45615, 45616, 45700, 45701, 45702, 45703, 45704, 45705, 45708, 45709,
    45710, 45711, 45712, 45713, 45714, 45715, 45716, 45717, 45718, 45719, 45720,
    45721, 45722, 45723, 45724, 45725, 45726, 45727, 45728, 45729, 45730, 45800,
    45801, 45802, 45803, 45804, 45808, 45809, 45810, 45811, 45812, 45813, 45814,
    45815, 45816, 45817, 45818, 45819, 45820, 45821, 45822, 45823, 45824, 45825,
    45826, 45827, 45828, 45829, 45830, 45900, 45901, 45902, 45903, 45908, 45909,
    45910, 45911, 45912, 45913, 45914, 45915, 45916, 45917, 45918, 45919, 45920,
    45921, 45922, 45923, 45924, 45925, 45926, 46001, 46002, 46003, 46004, 46005,
    46008, 46009, 46010, 46011, 46012, 46013, 46014, 46015, 46016, 46017, 46018,
    46019, 46020, 46021, 46022, 46023, 46024, 46025, 46101, 46102, 46103, 46104,
    46108, 46109, 46110, 46111, 46112, 46113, 46114, 46115, 46116, 46117, 46201,
    46202, 46203, 46208, 46209, 46210, 46211, 46212, 46213, 46214, 46215, 46216,
    46217, 46218, 46219, 46220, 46221, 46222, 46223, 46224, 46225, 46226, 46301,
    46302, 46303, 46304, 46305, 46308, 46309, 46310, 46311, 46312, 46313, 46314,
    46318, 46319, 46320, 46321, 46322, 46323, 46401, 46402, 46403, 46404, 46405,
    46406, 46408, 46409, 46410, 46411, 46412, 46413, 46414, 46415, 46416, 46417,
    46418, 46419, 46420, 46500, 46501, 46502, 46503, 46504, 46505, 46506, 46507,
    46508, 46509, 46510, 46511, 46512, 46513, 46514, 46515, 46516, 46517, 46518,
    46519, 46520, 46521, 46522, 46523, 46524, 46525, 46526, 46527, 46528, 46529,
    46530, 46531, 46532, 46533, 46534, 46535, 46536, 46537, 46538, 46600, 46601,
    46602, 46603, 46608, 46609, 46610, 46611, 46612, 46613, 46614, 46615, 46616,
    46617, 46618, 46619, 46620, 46621, 46701, 46702, 46703, 46704, 46705, 46708,
    46709, 46710, 46711, 46712, 46713, 46714, 46715, 46716, 46801, 46802, 46803,
    46808, 46809, 46810, 46811, 46812, 46813, 46814, 46815, 46816, 46817, 46818,
    46819, 46820, 46821, 46822, 46823, 46824, 46825, 46826, 46827, 46900, 46901,
    46902, 46903, 46908, 46909, 46910, 46911, 46912, 46913, 46914, 46915, 46916,
    46917, 46918, 46919, 46920, 46921, 46922, 46923, 46924, 46925, 46926, 46927,
    46928, 47001, 47008, 47009, 47010, 47011, 47012, 47013, 47014, 47015, 47016,
    47017, 47018, 47019, 47020, 47021, 47022, 47023, 60000, 60001, 60002, 60003,
    60004, 60008, 60009, 60010, 60011, 60012, 60013, 60014, 60015, 60016, 60017,
    60018, 60019, 60020, 60021, 60022, 60023, 60024, 60025, 60026, 60027, 60028,
    60029, 60030, 60031, 60032, 60033, 60034, 60035, 60036, 60037, 60038, 60039,
    60040, 60041, 60042, 60043, 60044, 60045, 60046, 60047, 60048, 60049, 60050,
    60051, 60052, 60053, 60054, 60055, 60056, 60057, 60058, 60059, 60060, 60061,
    60100, 60101, 60102, 60103, 60104, 60105, 60106, 60107, 60108, 60109, 60110,
    60111, 60112, 60113, 60114, 60115, 60116, 60117, 60118, 60119, 60120, 60121,
    60122, 60123, 60124, 60125, 60126, 60127, 60128, 60129, 60130, 60131, 60132,
    60133, 60134, 60200, 60201, 60202, 60203, 60208, 60209, 60210, 60211, 60212,
    60213, 60214, 60215, 60216, 60217, 60218, 60219, 60220, 60221, 60222, 60223,
    60224, 60225, 60226, 60227, 60300, 60301, 60302, 60303, 60304, 60308, 60309,
    60310, 60311, 60312, 60313, 60314, 60315, 60316, 60317, 60318, 60319, 60320,
    60321, 60322, 60323, 60324, 60325, 60326, 60327, 60328, 60400, 60401, 60402,
    60403, 60404, 60405, 60408, 60409, 60410, 60411, 60412, 60413, 60414, 60415,
    60416, 60417, 60418, 60419, 60500, 60501, 60502, 60503, 60504, 60505, 60508,
    60509, 60510, 60511, 60512, 60513, 60514, 60515, 60516, 60517, 60518, 60519,
    60521, 60522, 60523, 60524, 60525, 60700, 60701, 60702, 60703, 60704, 60705,
    60708, 60709, 60710, 60711, 60712, 60713, 60714, 60715, 60716, 60717, 60718,
    60719, 60720, 60721, 60722, 60723, 60724, 60725, 60726, 60727, 60728, 60729,
    60730, 60731, 60732, 60733, 60734, 60735, 60736, 60737, 60738, 60739, 60740,
    60741, 60742, 60743, 60744, 60745, 60746, 60800, 60801, 60802, 60803, 60804,
    60805, 60808, 60809, 60810, 60811, 60812, 60813, 60814, 60815, 60816, 60817,
    60818, 60819, 60820, 60821, 60822, 60823, 60824, 60825, 60826, 60827, 60828,
    60900, 60901, 60902, 60903, 60908, 60909, 60910, 60911, 60912, 60913, 60914,
    60915, 60916, 60917, 60918, 60919, 60920, 60921, 60922, 60923, 60924, 60925,
    60926, 60927, 60928, 60929, 60930, 60931, 60932, 60933, 61000, 61001, 61002,
    61003, 61004, 61008, 61009, 61010, 61011, 61012, 61013, 61014, 61015, 61016,
    61017, 61018, 61019, 61020, 61021, 61022, 61023, 61024, 61025, 61026, 61027,
    61028, 61029, 61030, 61031, 61032, 61033, 61034, 61035, 61036, 61037, 61038,
    61039, 61040, 61041, 61042, 61043, 61044, 61045, 61046, 61047, 61048, 61049,
    61050, 61051, 61052, 61053, 61054, 61055, 61056, 61057, 61100, 61101, 61102,
    61103, 61104, 61108, 61109, 61110, 61111, 61112, 61113, 61114, 61115, 61116,
    61117, 61118, 61119, 61120, 61121, 61122, 61123, 61124, 61125, 61126, 61127,
    61128, 61129, 61130, 61200, 61201, 61202, 61203, 61204, 61208, 61209, 61210,
    61211, 61212, 61213, 61214, 61215, 61216, 61217, 61218, 61300, 61301, 61302,
    61303, 61308, 61309, 61310, 61311, 61312, 61313, 61314, 61315, 61316, 61400,
    61401, 61402, 61403, 61404, 61408, 61409, 61410, 61411, 61412, 61413, 61414,
    61415, 61416, 61417, 61418, 61419, 61420, 61421, 61422, 61423, 61424, 61425,
    61426, 61427, 61428, 61429, 61430, 61431, 61432, 61433, 61434, 61435, 61436,
    61437, 61438, 61439, 61500, 61501, 61502, 61503, 61508, 61509, 61510, 61511,
    61512, 61513, 61514, 61515, 61516, 61517, 61518, 61519, 61520, 61521, 61522,
    61523, 61524, 61525, 61600, 61601, 61602, 61603, 61608, 61609, 61610, 61611,
    61612, 61613, 61614, 61615, 61616, 61617, 61618, 61619, 61620, 61621, 61622,
    61623, 61624, 61625, 61626, 61627, 61628, 61629, 61700, 61701, 61702, 61708,
    61709, 61710, 61711, 61712, 61713, 61714, 61715, 61716, 61717, 61718, 61719,
    61720, 61721, 61800, 61801, 61802, 61803, 61808, 61809, 61810, 61811, 61812,
    61813, 61814, 61815, 61816, 61817, 61818, 61819, 61900, 61901, 61902, 61903,
    61908, 61909, 61910, 61911, 61912, 61913, 61914, 61915, 61916, 61917, 61918,
    61919, 61920, 61921, 61922, 61923, 61924, 61925, 61926, 61927, 62000, 62001,
    62002, 62003, 62008, 62009, 62010, 62011, 62012, 62013, 62014, 62015, 62016,
    62017, 62018, 62019, 62020, 62021, 62022, 62023, 62024, 62025, 62026, 62027,
    62028, 62029, 62100, 62101, 62102, 62103, 62104, 62108, 62109, 62110, 62111,
    62112, 62113, 62114, 62115, 62116, 62117, 62118, 62119, 62120, 62121, 62122,
    62123, 62200, 62201, 62202, 62203, 62204, 62205, 62208, 62209, 62210, 62211,
    62212, 62213, 62214, 62215, 62216, 62217, 62218, 62219, 62220, 62221, 62222,
    62223, 62224, 62225, 62226, 62227, 62228, 62229, 62230, 62231, 62232, 62300,
    62301, 62302, 62303, 62304, 62305, 62308, 62309, 62310, 62311, 62312, 62313,
    62314, 62315, 62316, 62317, 62318, 62319, 62320, 62321, 62322, 62323, 62324,
    62325, 62326, 62327, 62328, 62329, 62330, 62331, 62332, 62333, 62334, 62335,
    62336, 62337, 62338, 62339, 62340, 62341, 62342, 62343, 62400, 62401, 62402,
    62408, 62409, 62410, 62411, 62412, 62413, 62414, 62415, 62416, 62417, 62418,
    62419, 62420, 62421, 62422, 62500, 62501, 62502, 62503, 62504, 62508, 62509,
    62510, 62511, 62512, 62513, 62514, 62515, 62516, 62517, 62518, 62519, 62520,
    62521, 62522, 62523, 62524, 62600, 62601, 62602, 62603, 62604, 62608, 62609,
    62610, 62611, 62612, 62613, 62614, 62615, 62616, 62617, 62618, 62619, 62620,
    62621, 62622, 62623, 62624,
]


_CAMPAIGN_POOL_SET: frozenset[int] = frozenset(CAMPAIGN_STRING_POOL)


def _campaign_sid(slot_index: int) -> int:
    """Look up a campaign-override string id by absolute slot index.

    Raises if the pool is exhausted — fail loudly rather than silently
    reusing an id across two unrelated allocations.
    """
    if slot_index >= len(CAMPAIGN_STRING_POOL):
        raise ValueError(
            f"CAMPAIGN_STRING_POOL exhausted: need slot {slot_index}, "
            f"only have {len(CAMPAIGN_STRING_POOL)} entries."
        )
    return CAMPAIGN_STRING_POOL[slot_index]


# Vanilla's own units/techs aren't independently-numbered per field — every
# unit/tech's secondary strings sit at a FIXED arithmetic offset from its own
# "name" string id (confirmed by surveying the live dat: 593-1129 units/techs
# matching each pattern, plus matching build.py's own Budget Knight line
# `language_dll_help = BUDGET_KNIGHT_NAME_ID + 100000`). The in-game Castle
# "create unit" hover tooltip apparently relies on this offset (not on the
# unit's `language_dll_help` field having ANY value, but on it specifically
# equaling name+100000) — using an unrelated pool id for help/desc, as we did
# previously, produced a blank tooltip even though the id itself was a real,
# pre-existing one. One pool slot (the name id) is now sufficient per
# unit/tech; creation/description/help/tech-tree are all DERIVED from it.
def _creation_sid(name_sid: int) -> int:
    """Unit creation-button / tech description string: name + DLL_CREATION_OFFSET."""
    return name_sid + DLL_CREATION_OFFSET


def _help_sid(name_sid: int) -> int:
    """Unit/tech tooltip help string: name + DLL_HELP_OFFSET."""
    return name_sid + DLL_HELP_OFFSET


def _extended_tooltip_sid(name_sid: int) -> int:
    """Unit Castle-train-button EXTENDED hover tooltip: name + DLL_CREATION_OFFSET + 20000.

    Confirmed live (2026-06-22): the Castle "create unit" button's hover
    tooltip for a custom unit is NOT read from language_dll_help (name+
    100000) — that convention is correct for TECH research-button tooltips
    (Castle/Imperial UT, confirmed working) but not for a UNIT's train
    button. build.py writes real text at name+21000 for every custom unit
    WITHOUT ever assigning any unit field to that id (confirmed via grep) —
    the engine appears to derive this id automatically from
    language_dll_creation (+20000), purely a strings-file addition, no DAT
    field needed. User confirmed seeing exactly this text in-game for Elite
    Budget Knight ("Create <b>Elite Budget Knight<b> (<cost>) \\n95 HP | 12
    attack | 1/2 armor. [Budget Bois unique unit]", plus an engine-appended
    "(Hotkey: Q)" line) while the same unit's name+100000 entry never showed.
    """
    return name_sid + DLL_CREATION_OFFSET + 20000


def _tech_tree_sid(name_sid: int) -> int:
    """Tech-tree-viewer string (techs only): name + DLL_TECH_TREE_OFFSET."""
    return name_sid + DLL_TECH_TREE_OFFSET


# Vanilla AoE2 DE (all DLC) ships with 60 civs. Community testing suggests
# crashes occur around 64+; keep a small buffer.
MAX_TOTAL_CIVS = 63

# ── Pool allocation map ─────────────────────────────────────────────────────
# Three independent consumers, each given a non-overlapping block. Each unit
# or tech now needs only ONE pool slot (the "name" id) — creation/help/
# tech-tree are all derived from it via _creation_sid/_help_sid/_tech_tree_sid.
#   1. KM-custom UU strings (km_custom_uu.py): 2 slots/civ (UU name, Elite
#      name) from KM_UU_STRING_POOL, picked clear of the lobby (#147) — see
#      there.  No longer pool indices 0-125.
#   2. Castle/Imperial UT button names (_append_unique_tech_stubs): 2 more
#      slots/civ, offset to start right after block 1's full reservation.
#   3. Bonus 308/309/310 unit strings (Imperial Scorpion/Royal Battle
#      Elephant/Royal Lancer): FIXED, non-per-civ (these are SHARED/universal
#      unit slots — same physical data in every civ's array, text never
#      varies by civ) — 3 fixed slots, offset past block 2's full reservation.
# Worst case (all 3 features, all MAX_TOTAL_CIVS civs) needs
# 63*2 + 63*2 + 3 = 255 slots; the pool has 1813, comfortable headroom.
KM_UU_POOL_SLOTS_PER_CIV = 2   # 0=UU name, 1=Elite name.
# UT name SIDs must be in the 44000-52678 range so that name_sid+21000 (the
# Castle hover-tooltip slot) lands in 65000-73678 (safe and overridable).
# The 70000-70734 range used previously put +21000 in 91000-91734, which
# overlaps the game's language-DLL civ-picker strings (e.g. 91300 = "Click
# to play as the Burmese") that mod key-value files cannot override.
# CAMPAIGN_STRING_POOL index 335 is the first 44000-range entry.
UT_POOL_OFFSET = 335                                                         # 44000-range SIDs
UT_POOL_SLOTS_PER_CIV = 2      # 0=Castle UT name, 1=Imperial UT name.
BONUS_FIXED_POOL_OFFSET = UT_POOL_OFFSET + MAX_TOTAL_CIVS * UT_POOL_SLOTS_PER_CIV  # 461

# UT hover-tooltip help strings: a SEPARATE pool block using IDs in the
# 60000-68999 range (existing vanilla campaign narrative strings). These IDs
# are used DIRECTLY as language_dll_help (not via name+100000 offset) so the
# Castle UT research-button hover tooltip shows cost details without touching
# the 170000-170999 live multiplayer lobby UI range.
#   safe derivatives: +21000 = 81000-89999 (empty in vanilla)
#                     +100000 = 160000-168999 (empty in vanilla)
UT_HELP_POOL_OFFSET = next(
    i for i, sid in enumerate(CAMPAIGN_STRING_POOL)
    if 60000 <= sid <= 68999
)  # = 1090; first pool entry in the 60000-68999 safe zone
UT_HELP_SLOTS_PER_CIV = 2  # 0=Castle UT help, 1=Imperial UT help

# Fixed (non-per-civ) sids for bonus 308/309/310 — computed once at import
# time since CAMPAIGN_STRING_POOL is a plain list, not dependent on any
# build-time state. Creation/help text ids are DERIVED (_creation_sid/
# _help_sid), not separate pool slots — see the offset-convention note above
# _creation_sid's definition.
#
# LATENT RISK: because these SIDs are shared across all civs, the help text
# written to _help_sid(NAME_SID) in extra_unit_strings is first-definition-wins
# in multi-civ batches. Currently safe because _setup_*_unit sets identical
# base stats for every civ, so every civ's help_text is the same string.
# If per-civ stat differences are ever introduced for these units (e.g. a
# separate bonus modifying their HP), the tooltip will show the first-processed
# civ's stats for all civs. To fix at that point: allocate per-civ SIDs using
# UT_POOL_OFFSET pattern and set u.language_dll_help per-civ in _create_bonus_handler.
IMP_SCORPION_NAME_SID      = _campaign_sid(BONUS_FIXED_POOL_OFFSET + 0)
ROYAL_ELEPHANT_NAME_SID    = _campaign_sid(BONUS_FIXED_POOL_OFFSET + 1)
ROYAL_LANCER_NAME_SID      = _campaign_sid(BONUS_FIXED_POOL_OFFSET + 2)
CITY_WALLS_NAME_SID        = _campaign_sid(BONUS_FIXED_POOL_OFFSET + 3)

# City Walls help SID: first pool slot AFTER the per-civ UT_HELP block.
# Comes from the 60000-68999 safe range (confirmed working as language_dll_help for techs).
CITY_WALLS_HELP_SID        = _campaign_sid(UT_HELP_POOL_OFFSET + MAX_TOTAL_CIVS * UT_HELP_SLOTS_PER_CIV)

# Hero unit name SIDs: one per civ from the 44000-range pool.
# _apply_hero_unit sets unit.language_dll_name = hero_name_sid so wizard_build
# can write the custom strings at hero_name_sid, +1000, +21000.
HERO_POOL_OFFSET = BONUS_FIXED_POOL_OFFSET + 4   # 4 fixed bonus slots before hero block

# Chronicles unit names (the unlock cards 447-454): one fixed slot per unit and
# per elite-upgrade tech, right after the hero block.  These units' own name
# ids (405xxx) live in the Chronicles string table, which nothing guarantees a
# normal match loads, so the cards write their own text — the same way custom
# UUs do.  Shared across civs: the unit data is identical in every civ.
CHRONICLES_UNIT_POOL_OFFSET = HERO_POOL_OFFSET + MAX_TOTAL_CIVS

# (sid, text) pairs callers should write UNCONDITIONALLY, once per build —
# not per-civ-looped, since these are the fixed/shared strings above.
# Harmless to write even if no civ in this build uses bonus 308/309/310.
# Deliberately NO desc/help entries here — the richer, stat-aware help text
# (built by format_unit_tooltip_help, which needs the actual unit object) is
# written per-civ by _create_bonus_handler's 308/309/310 blocks via
# bonus_results["extra_unit_strings"] instead, using _help_sid(NAME_SID) as
# the target id.
FIXED_UNIT_NAME_STRINGS: list[tuple[int, str]] = [
    (IMP_SCORPION_NAME_SID, "Imperial Scorpion"),
    (ROYAL_ELEPHANT_NAME_SID, "Royal Battle Elephant"),
    (ROYAL_LANCER_NAME_SID, "Royal Lancer"),
]
_OWN_STRING_NAMES.update(FIXED_UNIT_NAME_STRINGS)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _str_id(civ_slot: int, offset: int) -> int:
    """Language DLL string ID for a named element of this civ."""
    return STRING_BASE + civ_slot * STRING_BLOCK_SIZE + offset


def _zero_costs() -> tuple:
    """Three empty ResearchResourceCosts (type=-1 means unused slot)."""
    empty = ResearchResourceCost(type=-1, amount=0, flag=0)
    return (deepcopy(empty), deepcopy(empty), deepcopy(empty))


# ── Tech-tree editor node universe ───────────────────────────────────────────
#
# Which ids the user could actually have ticked.  Absence from a civ's tree
# array only means "the user turned this off" for things the editor draws as a
# node; everything else is absent because the editor never offered it, and
# sweeping those would disable them for every civ.  Fish Trap (unit 199) is the
# cautionary case — it has no node in any shipped layout, so its absence carries
# no intent and it must not be swept.  (That also means "disable Fish Traps"
# cannot work until the editor grows a node for it.)
_FULL_TREE_PATH = Path(__file__).parent / "static" / "aoe2techtree" / "data" / "trees" / "FULL.json"
_editor_nodes_cache: dict[str, set[int]] | None = None


def patch_civilizations_list(civ_list: list[dict], civs_overrides: dict) -> None:
    """Point each replaced civ's civilizations.json entry at the new civ.

    The entry is the game's own description of the civ, separate from the DAT,
    and nothing else rewrites it: a replaced civ kept naming the original
    civ's UU (Britons stayed on the Longbowman), unique techs and UU line.
    Shared by all three build routes (app, build_all, wizard_build), which each
    carried a copy of this until 2026-10-08.

    `civs_overrides` is slot -> the dict each route builds: name_sid, icon_id,
    uu_unit_id, uu_elite_id, uu_upgrade_tech_id, uu_name_sid, uu_desc_sid,
    castle_ut_tech_id, imp_ut_tech_id.

    unique_tech_id_1 is the Imperial UT and _2 the Castle UT, as in 49 of the
    game's 60 entries.  unique_unit_line is an id space nothing local defines,
    so it is copied from the vanilla civ whose UU this is (Teutonic Knight ->
    the Teutons' -272) and left alone for a KM-custom UU, which has none.
    """
    # Read before any entry is rewritten, so a civ can take a line from a slot
    # another civ in the same mod replaced.
    line_of = {e.get("unique_unit_id"): e.get("unique_unit_line")
               for e in civ_list if e.get("unique_unit_line") is not None}
    for slot_idx, ov in civs_overrides.items():
        if slot_idx >= len(civ_list):
            continue
        entry = civ_list[slot_idx]
        entry["name_string_id"] = ov["name_sid"]
        if ov.get("icon_id") is not None:
            entry["unique_unit_image_paths"] = [
                f"/resources/uniticons/{ov['icon_id']:03d}_50730.png"
            ]
        for field, key in (("unique_tech_id_1", "imp_ut_tech_id"),
                           ("unique_tech_id_2", "castle_ut_tech_id")):
            if ov.get(key) is not None:
                entry[field] = ov[key]
        uu_unit_id = ov.get("uu_unit_id")
        if uu_unit_id is None:
            continue
        entry["unique_unit_id"] = uu_unit_id
        if uu_unit_id in line_of:
            entry["unique_unit_line"] = line_of[uu_unit_id]
        if ov.get("uu_elite_id") is not None:
            entry["elite_unique_unit_id"] = ov["uu_elite_id"]
        if ov.get("uu_upgrade_tech_id") is not None:
            entry["unique_unit_upgrade_id"] = ov["uu_upgrade_tech_id"]
        if ov.get("uu_name_sid") is not None:
            # The explicit desc sid is a real id for vanilla and KM-custom UUs
            # alike; name + DLL_HELP_OFFSET only holds for vanilla ones.
            desc_sid_uu = ov.get("uu_desc_sid") or (ov["uu_name_sid"] + DLL_HELP_OFFSET)
            entry["unique_unit_string_ids"] = [
                {"name": ov["uu_name_sid"], "description": desc_sid_uu}
            ]


def patch_future_units(future: dict, base_civ_list: list[dict], civs_overrides: dict,
                       trees: dict[str, bytes] | None = None) -> list[str]:
    """Rewrite each replaced civ's entry in futuravailableunits.json, the
    game's list of the greyed "available in a later age" buttons.  Returns
    the civ names it changed.

    The file is keyed by civ name, not slot, and nothing else touches it: a
    custom civ over the Goths showed a greyed Huskarl on Castle button 1
    through the Dark and Feudal Ages (on maps that start with a Castle), and
    its own UU only once the Castle Age came (in game, 2026-10-23).

    `base_civ_list` is the game's civilizations.json as shipped — its entry
    names the replaced civ's UU, Elite, upgrade and UTs, which become the new
    civ's (a UT by its age: Castle Age is the Castle UT).  `trees` is the
    mod's per-civ CivTechTrees files: a button the new tree marks
    NotAvailable is dropped, and one it has that the replaced civ lacked is
    added from the game's FullTechCiv entry, so the greyed buttons are the
    new civ's.  A button the tree has no node for is kept — upgrade techs
    (Pikeman, Crossbowman) are none, the tree shows their unit.  Without a
    tree only the unique items are swapped."""
    full = {b["ID"]: b for b in future.get("FullTechCiv", {}).get("Buildings", [])}
    changed = []
    for slot_idx, ov in civs_overrides.items():
        if slot_idx >= len(base_civ_list):
            continue
        base = base_civ_list[slot_idx]
        civ = future.get(base.get("internal_name"))
        if civ is None:
            continue
        units = {}
        if ov.get("uu_unit_id") is not None:
            units = {base.get("unique_unit_id"): ov["uu_unit_id"],
                     base.get("elite_unique_unit_id"): ov.get("uu_elite_id")}
        techs = {}
        if ov.get("uu_unit_id") is not None:
            techs[base.get("unique_unit_upgrade_id")] = ov.get("uu_upgrade_tech_id")
        uts = {base.get("unique_tech_id_1"), base.get("unique_tech_id_2")} - {None}
        by_age = {3: ov.get("castle_ut_tech_id"), 4: ov.get("imp_ut_tech_id")}

        status = None
        tree = (trees or {}).get(f"{base.get('tech_tree_name', '')}.json")
        if tree is not None:
            doc = json.loads(tree)
            status = {(n.get("Use Type"), n["Node ID"]): n.get("Node Status")
                      for sec in ("civ_techs_units", "civ_techs_buildings") for n in doc.get(sec, [])}

        def tree_says(kind, item):
            """The tree's node status for this button, or None if it has no
            node (an upgrade tech like Pikeman: the tree shows the unit)."""
            if status is None:
                return None
            return status.get((kind, item["ID"]), status.get(("Building", item["ID"])) if kind == "Unit" else None)

        def available(kind, item):
            return tree_says(kind, item) != "NotAvailable"

        def tree_has(kind, item):
            return tree_says(kind, item) not in (None, "NotAvailable")

        def swap(kind, item):
            """The item as the new civ has it, or None to drop it."""
            item = dict(item)
            if kind == "Unit" and item["ID"] in units:
                if units[item["ID"]] is None:
                    return None
                item["ID"] = units[item["ID"]]
                return item
            if kind == "Tech" and item["ID"] in techs:
                if techs[item["ID"]] is None:
                    return None
                item["ID"] = techs[item["ID"]]
                return item               # an elite upgrade is no tree node
            if kind == "Tech" and item["ID"] in uts:
                new = by_age.get(item.get("RequiredAge"))
                if new is None:
                    return None
                item["ID"] = new
                return item
            if kind == "Tech" and tree_says(kind, item) is None and item.get("Name") in gone_units:
                return None               # Elite Elephant Archer, its unit gone (#108)
            return item if available(kind, item) else None

        # An upgrade tech has no tree node, so it is judged by its unit: the
        # file names both alike (tech 481 and unit 875, "Elite Elephant Archer").
        gone_units = {u.get("Name") for b in (*civ.get("Buildings", []), *full.values())
                      for u in b.get("Units", []) if tree_says("Unit", u) == "NotAvailable"}

        buildings = []
        seen = set()
        for b in civ.get("Buildings", []):
            nb = dict(b)
            seen.add(b["ID"])
            for key, kind in (("Units", "Unit"), ("Techs", "Tech")):
                if key not in b:
                    continue
                items = [x for x in (swap(kind, i) for i in b[key]) if x is not None]
                have = {i["ID"] for i in items}
                if status is not None:
                    items += [dict(i) for i in full.get(b["ID"], {}).get(key, [])
                              if i["ID"] not in have and tree_has(kind, i)]
                nb[key] = items
            buildings.append(nb)
        if status is not None:
            for bid, b in full.items():
                if bid in seen:
                    continue
                nb = {**b, **{key: [dict(i) for i in b.get(key, []) if tree_has(kind, i)]
                              for key, kind in (("Units", "Unit"), ("Techs", "Tech")) if key in b}}
                if any(nb.get(k) for k in ("Units", "Techs")):
                    buildings.append(nb)
        civ["Buildings"] = buildings
        changed.append(base.get("internal_name"))
    return changed


# unitlines.json says LineIDs "have to be between (-400, -199)".
_UNIT_LINE_RANGE = range(-399, -199)


def patch_unitlines(unit_lines: list[dict], civ_list: list[dict], civs_overrides: dict) -> list[int]:
    """Point each replaced civ's `unique_unit_line` at a line holding its UU,
    adding a line to `unit_lines` (unitlines.json's "UnitLines") when no line
    does.  Returns the slots that got a new line.

    The AI addresses a civ's unique unit by line (`my-unique-unit-line`), and
    a UU that is no vanilla civ's own (a KM-custom one) kept the replaced
    civ's line: an Amazon Archer civ over the Goths still named the Huskarl
    line, and its AI acknowledged "train unique units" and never did, while
    the same order to a civ with a vanilla UU (Mangudai) worked (in game,
    2026-10-19).  Run after patch_civilizations_list; it reads that entry's
    UU ids."""
    used = {int(l.get("LineID", 0)) for l in unit_lines}
    free = [i for i in _UNIT_LINE_RANGE if i not in used]
    added: list[int] = []
    for slot_idx in sorted(civs_overrides):
        ov = civs_overrides[slot_idx]
        uu = ov.get("uu_unit_id")
        if uu is None or slot_idx >= len(civ_list):
            continue
        existing = next((l for l in unit_lines if uu in (l.get("IDChain") or [])), None)
        if existing is not None:
            civ_list[slot_idx]["unique_unit_line"] = existing["LineID"]
            continue
        if not free:
            print(f"  WARNING: unitlines.json has no free LineID left; slot {slot_idx}'s "
                  "unique unit keeps the replaced civ's line")
            continue
        line_id = free.pop(0)
        chain = [uu] + ([ov["uu_elite_id"]] if ov.get("uu_elite_id") is not None else [])
        unit_lines.append({"Name": f"Empire Forge Unique Unit Line (slot {slot_idx})",
                           "Identifier": f"empire-forge-slot-{slot_idx}-unique-line",
                           "LineID": line_id, "IDChain": chain})
        civ_list[slot_idx]["unique_unit_line"] = line_id
        added.append(slot_idx)
    return added


def _team_revived_techs(dat: DatFile) -> set[int]:
    """Techs a team bonus re-enables by disabling the tech that disables them.

    The shape is team effect -> type=102 on a "disabler" tech -> type=102 in the
    disabler's own effect; the last ids are the answer.  Today that is only
    Imperial Skirmisher 655 (Vietnamese team bonus 653 -> 656), read from the
    DAT so the next bonus built this way is covered without a code change.
    """
    out: set[int] = set()
    for civ in dat.civs:
        if not 0 <= civ.team_bonus_id < len(dat.effects):
            continue
        for ec in dat.effects[civ.team_bonus_id].effect_commands:
            tid = int(ec.d)
            if ec.type != 102 or not 0 <= tid < len(dat.techs):
                continue
            eid = dat.techs[tid].effect_id
            if 0 <= eid < len(dat.effects):
                out |= {int(c.d) for c in dat.effects[eid].effect_commands if c.type == 102}
    return out


def _global_default_resources(dat: DatFile, tech_id: int) -> set[int]:
    """Resources a free, global default tech sets; empty for anything else.

    "Free global default" = civ -1, researched nowhere (auto-fire), and an
    effect made only of EC_RESOURCE commands: Monk Ranged Heal 407 today.
    """
    if not 0 <= tech_id < len(dat.techs):
        return set()
    t = dat.techs[tech_id]
    if t.civ != -1 or any(r.location_id >= 0 for r in t.research_locations):
        return set()
    if not 0 <= t.effect_id < len(dat.effects):
        return set()
    cmds = dat.effects[t.effect_id].effect_commands
    if not cmds or any(c.type != 1 for c in cmds):
        return set()
    return {int(c.a) for c in cmds}


def _bonus_resource_writes(dat: DatFile, civ_def: dict) -> set[int]:
    """Resources this civ's cards set or add (EC_RESOURCE), vanilla techs and KM lists."""
    from bonus_catalog import civ_bonus_techs, civ_bonus_ec_list
    out: set[int] = set()
    for entry in get_civ_bonuses(civ_def):
        bid = entry[0] if isinstance(entry, (list, tuple)) else entry
        try:
            bid = int(bid)
        except (TypeError, ValueError):
            continue
        for tid in civ_bonus_techs(bid):
            if 0 <= tid < len(dat.techs) and 0 <= dat.techs[tid].effect_id < len(dat.effects):
                out |= {int(c.a) for c in dat.effects[dat.techs[tid].effect_id].effect_commands
                        if c.type == 1}
        for block in civ_bonus_ec_list(bid):
            out |= {int(e["A"]) for e in block.get("ecs", []) if e.get("type") == 1}
    return out


def _editor_nodes() -> dict[str, set[int]]:
    """Return {'techs','units','buildings'} — the ids FULL.json draws as nodes."""
    global _editor_nodes_cache
    if _editor_nodes_cache is not None:
        return _editor_nodes_cache

    techs: set[int] = set()
    units: set[int] = set()
    buildings: set[int] = set()
    try:
        with open(_FULL_TREE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        buildings = {int(b["node_id"]) for b in data.get("buildings", [])}
        pattern = re.compile(r"^(Unit|Tech)_(\d+)_(\d+)$")

        def walk(obj):
            if isinstance(obj, dict):
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)
            elif isinstance(obj, str):
                m = pattern.match(obj)
                if m:
                    (units if m.group(1) == "Unit" else techs).add(int(m.group(2)))

        walk(data)
    except Exception as e:                       # asset missing → sweep nothing
        print(f"       WARNING: could not read {_FULL_TREE_PATH.name} ({e}) — "
              f"tech-tree disabling falls back to the vanilla type=102 pool only")

    _editor_nodes_cache = {"techs": techs, "units": units, "buildings": buildings}
    return _editor_nodes_cache


# Never disabled, however the tree arrives.  Ticking these off cannot produce a
# civ anyone wants to play, and the editor has no business offering them.
_PROTECTED_TECHS     = {101, 102, 103}   # Feudal / Castle / Imperial advance
_PROTECTED_BUILDINGS = {109}             # Town Center
_PROTECTED_UNITS     = {83}              # Villager

# Buildings that exist only as an EC_UPGRADE of another one, keyed on the
# building the user picks.  The Folwark ships enabled=0 and reaches the Villager
# by converting the Mill's button, so the Mill has to stay enabled even though
# the editor drops its node — forcing it off took the Folwark down with it
# (issues #40/#41).  Legacy bonus ids are honoured like Step 5b's table.
_UPGRADE_ONLY_BUILDINGS = {
    1734: {"from": (68,), "bonus_ids": {280}},   # Folwark ← Mill
    1806: {"from": (104,), "bonus_ids": {316}},  # Fortified Church ← Monastery (#171)
    1189: {"from": (45,), "bonus_ids": set()},   # Harbor ← Dock (2.8.0, _apply_harbor)
}

# Civ-unique buildings the tree holds (2.8.0, the user 2026-12-12).  Each is
# the card that built it before: a tree holding the building builds the card,
# derived in get_civ_bonuses as the Pasture's and the Fortified Church's are,
# and the card retires into the tree (retired_cards.BUILDING_CARDS).  The
# Harbor has no card; _apply_harbor builds it.
TREE_BUILDING_CARDS: dict[int, int] = {
    1021: 68,    # Feitoria (Imperial Age), the Portuguese tech 570
    1754: 287,   # Caravanserai (Imperial Age), the Hindustanis' 518
    1251: 93,    # Krepost, the Bulgarians' 695
    1665: 109,   # Donjon, the Sicilians' 775
}
# Civ-unique buildings we do NOT know how to grant, dropped from a tree rather
# than half-honoured (issue #31: a civ replacing the Portuguese "got" a
# Feitoria it could not place).  Empty since 2.8.0: every one the tree offers
# is granted.  Kept as the guard for the next one.
UNSUPPORTED_UNIQUE_BUILDINGS: frozenset[int] = frozenset()
# The Pasture (#162) is the Farm's variant in the tree: a tree holding it
# builds bonus 356 (get_civ_bonuses), with the Khitan Mill upgrades in place of
# the farm ones.  Card 356 itself is hidden and moves into the tree
# (retired_cards), as the Folwark's 280 did.
PASTURE, FARM = 1889, 50
PASTURE_TECHS = {14: 1014, 13: 1013, 12: 1012}     # Horse Collar .. Crop Rotation -> the Khitans'
# The Fortified Church (#171) is the Monastery's variant in the tree, as the
# Pasture is the Farm's: a tree holding it builds card 316 (get_civ_bonuses),
# which upgrades the Monastery into it and gives it its tower upgrades; the
# Monastery stays enabled under it (_UPGRADE_ONLY_BUILDINGS).
FORTIFIED_CHURCH, MONASTERY = 1806, 104



def _append_effect(dat: DatFile, effect: Effect) -> int:
    dat.effects.append(effect)
    return len(dat.effects) - 1


def _append_tech(dat: DatFile, tech: Tech) -> int:
    dat.techs.append(tech)
    return len(dat.techs) - 1


def _make_tech(name: str, effect_id: int, civ_index: int,
               age_req: int = -1, location: int = -1,
               button: int = -1, research_time: int = 60,
               icon_id: int = -1,
               lang_name: int = -1, lang_desc: int = -1,
               lang_help: int = -1, lang_tech_tree: int = -1,
               hot_key_id: int = -1) -> Tech:
    """Construct a Tech with sensible defaults."""
    req = (age_req, -1, -1, -1, -1, -1) if age_req != -1 else (-1, -1, -1, -1, -1, -1)
    if location != -1:
        locations = [ResearchLocation(
            location_id=location,
            research_time=research_time,
            button_id=button,
            hot_key_id=hot_key_id,
        )]
    else:
        # Vanilla auto-fire techs always carry exactly one ResearchLocation with
        # location_id=-1, research_time=0.  An empty list causes the engine to
        # silently ignore the tech.
        locations = [ResearchLocation(location_id=-1, research_time=0,
                                      button_id=0, hot_key_id=-1)]
    return Tech(
        required_techs=req,
        resource_costs=_zero_costs(),
        required_tech_count=(1 if age_req != -1 else 0),
        civ=civ_index,
        full_tech_mode=0,
        language_dll_name=lang_name,
        language_dll_description=lang_desc,
        effect_id=effect_id,
        type=0,
        icon_id=icon_id,
        language_dll_help=lang_help,
        language_dll_tech_tree=lang_tech_tree,
        name=name,
        repeatable=0,
        research_locations=locations,
    )


# ── Tech tree wiring ─────────────────────────────────────────────────────────

def _apply_tree_wiring(dat: DatFile, civ_index: int, civ_def: dict,
                       base_unit_count: int) -> None:
    """
    Populate the civ's tech_tree effect (indexed by tech_tree_id, which is an
    EFFECT index) with two kinds of commands:

    1. EC type=8 'unlock tech' — for make-avail techs that the game locks by
       default and each civ must explicitly enable (e.g. Battle Elephant tech
       630, Elephant Archer tech 480).  These techs are NOT in any civ's
       type=102 disable list; instead every civ that wants them adds a type=8
       command to its TT effect.  Without this, the units never appear in
       training buildings even if the unit is "enabled" by a global tech.

    2. EC type=102 'disable tech' — for all unit-line / upgrade techs NOT in
       the civ's tree specification.

    tree[0] = unit IDs the civ can train.
    tree[1] = building IDs the civ can build.
    tree[2] = research tech IDs the civ can research.
    """
    raw_tree = civ_def.get("tree") or [[], [], []]
    if isinstance(raw_tree, dict):
        tree_units     = set(raw_tree.get("units", []))
        tree_buildings = set(raw_tree.get("buildings", []))
        tree_techs     = set(raw_tree.get("techs", []))
    else:
        tree_units     = set(raw_tree[0] if len(raw_tree) > 0 and isinstance(raw_tree[0], list) else [])
        tree_buildings = set(raw_tree[1] if len(raw_tree) > 1 and isinstance(raw_tree[1], list) else [])
        tree_techs     = set(raw_tree[2] if len(raw_tree) > 2 and isinstance(raw_tree[2], list) else [])
    # No tree at all means "leave the civ's tree alone", so ask before any
    # derivation: a retired card (Longboats) would otherwise make an empty
    # tree look like one holding just the Longship, and the sweep would then
    # disable everything else.
    if not tree_units and not tree_buildings and not tree_techs:
        return
    tree_units = _apply_unit_replacements({int(u) for u in tree_units}, civ_def)

    # Unique buildings we cannot grant are dropped rather than half-honoured:
    # the DAT refuses them anyway, and leaving them in only lit the node up in
    # the F2 viewer (issue #31).  Say so, since the tree editor let them through.
    _unsupported = tree_buildings & UNSUPPORTED_UNIQUE_BUILDINGS
    if _unsupported:
        tree_buildings -= _unsupported
        print(f"       Dropped {len(_unsupported)} unique building(s) this builder "
              f"cannot grant: {sorted(_unsupported)}")

    # The Dock's siege ship is the tree's (a variant is a replacement of the
    # Cannon Galleon line: SIEGE_SHIP_REPLACEMENTS).  A civ from before
    # 2026-11-11 had it from the wizard's picker, moved into its tree once by
    # retired_cards (TREE_VERSION 3).

    # A Turtle Ship or Caravel keeps the demolition line beside it: both want
    # Dock button 8, and the button planner puts one on page 2 (2026-11-12;
    # KM's cards 50/69 dropped the line instead).
    _civ_bonus_ids_early = {e[0] for e in get_civ_bonuses(civ_def)}

    # ── Step 0: Build EC type=8 'unlock' map from all civ TT effects.
    # ec8_info[tech_id] = (a, b, c, d) template for the type=8 command.
    # ec8_unit_techs[unit_id] = [tech_ids] that need type=8 to unlock and
    # whose effect enables or upgrades to unit_id.
    ec8_info: dict[int, tuple[int, int, int, float]] = {}
    for civ in dat.civs:
        tti = civ.tech_tree_id
        if 0 <= tti < len(dat.effects):
            for c in dat.effects[tti].effect_commands:
                if c.type == 8:
                    tid = int(c.a)
                    if tid not in ec8_info:
                        ec8_info[tid] = (int(c.a), int(c.b), int(c.c), c.d)
    # Opt-in techs no civ's tree unlocks, only a team bonus (quirk 5: "a tech
    # no civ unlocks has no template and needs an explicit entry").
    for tid in _TEAM_ONLY_OPTIN_TECHS:
        if tid < len(dat.techs):
            ec8_info.setdefault(tid, (tid, 12, -1, 1.0))
    ec8_unit_techs: dict[int, list[int]] = {}
    for tech_id, _ in ec8_info.items():
        if tech_id >= len(dat.techs):
            continue
        eid = dat.techs[tech_id].effect_id
        if eid < 0 or eid >= len(dat.effects):
            continue
        for c in dat.effects[eid].effect_commands:
            if _is_enable(c):
                ec8_unit_techs.setdefault(int(c.a), []).append(tech_id)
            elif c.type == 3:                     # EC_UPGRADE → to unit b
                ec8_unit_techs.setdefault(int(c.b), []).append(tech_id)

    # ── Step 0b: Propagate ec8_unit_techs through global upgrade chains.
    # Some ec8-unlocked unit lines have auto-fire upgrade techs (e.g. tech 860
    # "Upgrade Camel Scouts to Riders" fires globally at Castle Age, upgrades
    # unit 1755→329) that live in neither the ec8 nor the disableable pool.
    # Without this pass ec8_unit_techs[329] stays empty, so no type=8 for
    # tech 235 (the camel opt-in) ever gets written for a civ with 329 in tree[0].
    # Build a forward upgrade map from every civ-agnostic (civ=-1) tech, then
    # propagate ec8 requirements downstream until stable.
    fwd_upgrade: dict[int, list[int]] = {}  # src_unit → [dest_units]
    for tech in dat.techs:
        if tech.civ != -1:
            continue
        eid = tech.effect_id
        if eid < 0 or eid >= len(dat.effects):
            continue
        for c in dat.effects[eid].effect_commands:
            if c.type == 3:
                fwd_upgrade.setdefault(int(c.a), []).append(int(c.b))
    changed = True
    while changed:
        changed = False
        for src_unit, dest_units in fwd_upgrade.items():
            src_ec8 = set(ec8_unit_techs.get(src_unit, []))
            if not src_ec8:
                continue
            for dest_unit in dest_units:
                new = src_ec8 - set(ec8_unit_techs.get(dest_unit, []))
                if new:
                    ec8_unit_techs.setdefault(dest_unit, []).extend(new)
                    changed = True

    # ── Step 1: Collect all potentially-disableable tech IDs from vanilla civs.
    all_disableable: set[int] = set()
    for civ in dat.civs:
        tti = civ.tech_tree_id
        if 0 <= tti < len(dat.effects):
            for c in dat.effects[tti].effect_commands:
                if c.type == 102:
                    all_disableable.add(int(c.d))

    # ── Step 1b: Widen the candidate pool to everything the editor can toggle.
    #
    # all_disableable only holds techs some vanilla civ already switches off, so
    # anything outside it was silently ignored no matter what the user unticked
    # — Monks, Fish Traps, Gold/Stone Mining, Fishing Lines and Gillnets all sat
    # in that blind spot (issues #32, #33).  The engine has no such restriction:
    # type=102 takes any tech id, which _lock_unclaimed_optin_techs already
    # relies on for the 30-odd opt-in techs vanilla never disables.
    #
    # The candidates are the techs the editor draws as nodes, because those are
    # exactly the ones whose absence from tree[2] means "the user turned this
    # off".  Age advances are excluded: a civ that cannot reach Castle Age is
    # nobody's intent.
    nodes = _editor_nodes()
    all_disableable |= (nodes["techs"] - _PROTECTED_TECHS)

    # ── Step 1c: ...but never a tech some team bonus brings back.
    #
    # Imperial Skirmisher 655 is off for everyone by the game's own means: tech
    # 656 auto-fires after Elite Skirmisher and disables it, and the Vietnamese
    # team bonus disables 656 so the team keeps it.  655 reached the pool only
    # because the Turks — who have no Skirmishers — disable it, and from there
    # the sweep wrote it into every civ without the unit, where no team bonus
    # can undo it: allies of a civ with the card never got the upgrade (#62).
    all_disableable -= _team_revived_techs(dat)

    # ── Step 1d: ...nor a free global default some vanilla civ replaces.
    #
    # Monk Ranged Heal 407 is an auto-fire civ=-1 tech that sets the heal range
    # (resource 90) to 4 for everyone.  It reached the pool only because the
    # Teutons disable it, so it cannot overwrite their own range of 8 (tech 347,
    # card 11).  It is no editor node, so no tree could ever keep it, and every
    # custom civ lost ranged healing: Monks walked up to heal (players' report,
    # on 2.6.x too, 2026-10-25).  Such a default stays on unless this civ's own
    # cards set the same resource, which is exactly the Teutons' reason.
    _own_res = _bonus_resource_writes(dat, civ_def)
    for _tid in all_disableable - nodes["techs"]:
        _res = _global_default_resources(dat, _tid)
        if _res and not (_res & _own_res):
            all_disableable.discard(_tid)

    # ── Step 2: Build reverse maps from effect inspection of each disableable tech.
    # enable_map:  unit/building_id → [tech_ids that make it available via EC_ENABLE b=1]
    # upgrade_map: new_unit_id      → [tech_ids that upgrade to it via EC_UPGRADE]
    enable_map:  dict[int, list[int]] = {}
    upgrade_map: dict[int, list[int]] = {}
    for tech_id in all_disableable:
        if tech_id >= len(dat.techs):
            continue
        eid = dat.techs[tech_id].effect_id
        if eid < 0 or eid >= len(dat.effects):
            continue
        for c in dat.effects[eid].effect_commands:
            if _is_enable(c):                   # EC_ENABLE → makes unit available
                enable_map.setdefault(c.a, []).append(tech_id)
            elif c.type == 3:                    # EC_UPGRADE → produces new unit b
                upgrade_map.setdefault(c.b, []).append(tech_id)

    # ── Step 2b: Extend enable_map for "proxy unit" equivalences.
    # Some make-avail techs enable a proxy unit (e.g. 1755 CAMELSC) rather than
    # the canonical unit the user puts in tree[0] (e.g. 329 CVLRY/Camel Rider).
    # The link: a single upgrade tech upgrades BOTH the proxy and the canonical
    # to the same destination (tech 236 upgrades 1755→330 and 329→330).  Detect
    # these groups by collecting, per upgrade tech, which source units share the
    # same destination, then propagate make-avail entries across each group.
    upgrade_sources: dict[int, set[int]] = {}  # dest_unit → equivalent source set
    for tech_id in all_disableable:
        if tech_id >= len(dat.techs):
            continue
        eid = dat.techs[tech_id].effect_id
        if eid < 0 or eid >= len(dat.effects):
            continue
        per_dest: dict[int, list[int]] = {}
        for c in dat.effects[eid].effect_commands:
            if c.type == 3:
                per_dest.setdefault(int(c.b), []).append(int(c.a))
        for dest, srcs in per_dest.items():
            if len(srcs) > 1:
                upgrade_sources.setdefault(dest, set()).update(srcs)
    for sources in upgrade_sources.values():
        combined: set[int] = set()
        for src in sources:
            combined.update(enable_map.get(src, []))
        for src in sources:
            new_entries = combined - set(enable_map.get(src, []))
            if new_entries:
                enable_map.setdefault(src, []).extend(new_entries)

    # ── Step 3: Compute "keep enabled" = techs the civ must NOT disable.
    keep_enabled: set[int] = set(tree_techs)  # directly specified researchable techs
    for uid in tree_units | tree_buildings:
        keep_enabled.update(enable_map.get(uid, []))   # make-avail techs
        keep_enabled.update(upgrade_map.get(uid, []))  # upgrade techs producing this unit

    # ── Step 3b: Collect EC type=8 unlocks needed for tree units.
    ec8_to_add: set[int] = set()
    for uid in tree_units | tree_buildings:
        for tech_id in ec8_unit_techs.get(uid, []):
            ec8_to_add.add(tech_id)

    # A tech can be globally disabled in its own right, not only as some unit's
    # make-avail tech.  Cranequins (1452) is the first: Viking Sagas put a
    # *researchable* Archery Range tech into tech 79 'Disable Regionals', so
    # ticking it in the tree is not enough — the civ has to opt in exactly as it
    # does for a regional unit, or `_lock_unclaimed_optin_techs` turns straight
    # round and disables the thing the user just asked for.  Keyed on "vanilla
    # unlocks this tech somewhere", the same template rule used above, so the
    # next regional tech needs no code change.
    for tech_id in tree_techs:
        if tech_id in ec8_info:
            ec8_to_add.add(tech_id)

    # ── Step 3b': Keep the prerequisites of everything the civ keeps.
    #
    # A ticked node can depend on an unticked one, and disabling the prerequisite
    # silently strands it: tech 35 (the Dock's Galleon research) has no effect of
    # its own, but 911 — the War Galley -> Galleon upgrade, which is not an editor
    # node — requires it, as do Fast Fire Ship 246, Carrack 904 and Dragon Ship
    # 1010.  The editor hangs the Galleon off the War Galley, never off 35, so a
    # civ saved with the unit and without 35 got a Galleon it could never reach
    # (and Gillnets 65 without Fishing Lines 906 the same way).  Decided
    # 2026-10-08: a ticked unit or tech wins over its unticked prerequisite.
    #
    # Roots are the ticked techs plus every tech that makes a tree unit available
    # or upgrades to one, whether or not it is an editor node.  Only editor-node
    # prerequisites are re-kept — those are the ones a player can untick.  A
    # root that needs a non-node tech staying disabled is dead and contributes
    # nothing: Chronicles' own Champion upgrade 1174 sits behind shadow tech
    # 1138, and following it would switch on Chronicles techs for every civ
    # with Champions.  required_tech_count is "k of the listed n": Gillnets 65
    # lists (Castle Age, 912, 906) and needs two, where 912 "Gillnets
    # requirement" itself needs 906 — so 906 is required in practice.  When a
    # requirement is met by what is already live it is left alone; otherwise
    # every reachable prerequisite is followed.
    _producers: dict[int, set[int]] = {}
    for _tid, _t in enumerate(dat.techs):
        if _t.civ not in (-1, civ_index) or not 0 <= _t.effect_id < len(dat.effects):
            continue
        for _c in dat.effects[_t.effect_id].effect_commands:
            _out = int(_c.b) if _c.type == 3 else int(_c.a) if _is_enable(_c) else None
            if _out is not None:
                _producers.setdefault(_out, set()).add(_tid)

    def _reqs(tid):
        """(listed prerequisites, how many of them are needed)."""
        t = dat.techs[tid]
        reqs = [r for r in t.required_techs if 0 <= r < len(dat.techs)]
        return reqs, min(t.required_tech_count, len(reqs))

    def _memo(test):
        cache: dict[int, bool] = {}

        def run(tid):
            if tid not in cache:
                cache[tid] = False               # a cycle satisfies nothing
                reqs, need = _reqs(tid)
                cache[tid] = test(tid) and sum(map(run, reqs)) >= need
            return cache[tid]
        return run

    _off = lambda t: t in all_disableable and t not in keep_enabled      # noqa: E731
    # free: fires as things stand.  reachable: fires once node prereqs are kept.
    _free      = _memo(lambda t: not _off(t))
    _reachable = _memo(lambda t: not (_off(t) and t not in nodes["techs"]))

    _roots = {t for t in tree_techs if 0 <= t < len(dat.techs)}
    for _uid in tree_units | tree_buildings:
        _roots |= {t for t in _producers.get(_uid, ()) if not _off(t)}
    _prereq_kept: dict[int, int] = {}            # kept tech -> the tech needing it
    _seen: set[int] = set()
    _stack = [t for t in _roots if _reachable(t)]
    while _stack:
        _tid = _stack.pop()
        _reqs_of, _need = _reqs(_tid)
        if sum(map(_free, _reqs_of)) >= _need:
            continue
        for _r in _reqs_of:
            if _r in _seen or not _reachable(_r):
                continue
            _seen.add(_r)
            _stack.append(_r)
            if _off(_r) and _r not in _PROTECTED_TECHS:
                _prereq_kept[_r] = _tid
    keep_enabled |= set(_prereq_kept)
    if _prereq_kept:
        print(f"       Kept {len(_prereq_kept)} unticked prerequisite(s) of ticked "
              f"nodes: " + ", ".join(f"{r} (for {w})" for r, w in sorted(_prereq_kept.items())))

    # ── Step 3c: Mutual exclusions and bonus-driven keep-alive.
    # Armored Elephants replace the ram-line for Indian civs — disable rams when present.
    _ARMORED_ELEPHANT_MAKE_AVAIL = 837
    _RAM_TECHS = {162, 712}  # Bat Ram (make avail), Upgrade Rams
    if _ARMORED_ELEPHANT_MAKE_AVAIL in keep_enabled:
        keep_enabled -= _RAM_TECHS

    # City Walls (the tree's building upgrade, or cards 239/400 on a civ with
    # no tree) requires Fortified Wall (tech 194) to be researchable.  Keep 194
    # out of to_disable so City Walls can appear and be researched at the
    # University even if the user didn't explicitly add it to tree_techs.
    _FORTIFIED_WALL_TECH_ID = 194
    _city_walls = {239, 400} & _civ_bonus_ids_early or any(
        isinstance(e, dict) and e.get("id") == "city_walls" for e in civ_def.get("building_upgrades") or [])
    if _city_walls and _FORTIFIED_WALL_TECH_ID in all_disableable:
        keep_enabled.add(_FORTIFIED_WALL_TECH_ID)

    # ── Step 3d: Switch off editor-visible units/buildings the user unticked.
    #
    # Two different mechanisms, picked per unit by what the DAT actually gives us:
    #
    #   a) the unit has a make-avail tech (Monk 157, Fish Trap 357) → disable
    #      that tech.  Only safe when EVERY unit the tech enables is also absent
    #      from the tree, or turning off the Monk would take a shared make-avail
    #      tech down with unrelated units still in the tree.
    #   b) the unit has no make-avail tech at all and ships enabled (Militia 74,
    #      House 70, Fishing Ship 13) → there is no tech to disable, so clear the
    #      civ's own unit.enabled.  This is the long-standing Militia treatment,
    #      now applied to everything in the same situation rather than a
    #      hardcoded list of one.
    #
    # Protected ids are skipped in both branches: the Town Center and the
    # Villager are load-bearing, and the editor should not be able to remove
    # them.  Houses deliberately ARE removable — the Huns bonus is exactly that.
    _tree_all = tree_units | tree_buildings
    _editor_entities = ((nodes["units"] - _PROTECTED_UNITS)
                        | (nodes["buildings"] - _PROTECTED_BUILDINGS))
    _unticked = _editor_entities - _tree_all
    for _bid, _spec in _UPGRADE_ONLY_BUILDINGS.items():
        if _bid in tree_buildings or _spec["bonus_ids"] & _civ_bonus_ids_early:
            _unticked -= set(_spec["from"])

    # Which units each tech enables, across ALL techs — not just the disableable
    # pool, since the whole point is to reach make-avail techs vanilla never
    # disables.  Built once here rather than per unit.
    _enables: dict[int, set[int]] = {}
    for _tid, _t in enumerate(dat.techs):
        _eid = _t.effect_id
        if _eid < 0 or _eid >= len(dat.effects):
            continue
        for _c in dat.effects[_eid].effect_commands:
            if _is_enable(_c):
                _enables.setdefault(_tid, set()).add(int(_c.a))
    # ...and what those units become with no click: an auto-fire upgrade
    # (no research building).  "Make Camels Available" (235) enables the Camel
    # Scout, which 860 turns into the Camel Rider the moment it arrives, so a
    # tree with Camel Riders and no Camel Scout needs 235 kept (#110) — as
    # every vanilla camel civ but the Gurjaras has it.
    _auto_up: dict[int, set[int]] = {}
    for _t in dat.techs:
        if _t.civ == -1 and 0 <= _t.effect_id < len(dat.effects) \
                and not any(rl.location_id >= 0 for rl in _t.research_locations):
            for _c in dat.effects[_t.effect_id].effect_commands:
                if _c.type == EC_UPGRADE and _c.a >= 0 and _c.b >= 0:
                    _auto_up.setdefault(int(_c.a), set()).add(int(_c.b))
    _direct = {t: set(us) for t, us in _enables.items()}
    for _us in _enables.values():
        _us |= {b for a in list(_us) for b in _auto_up.get(a, ())}

    _extra_disable: set[int] = set()
    _forced_off:    list[int] = []
    _partial: dict[int, set[int]] = {}      # shared make-avail tech -> unticked units it enables
    for _uid in sorted(_unticked):
        _makers = [t for t, us in _enables.items() if _uid in us]
        # Only techs whose entire enable set is unticked — a tech shared with a
        # unit the civ keeps must survive.
        _safe = [t for t in _makers
                 if not (_enables[t] & _tree_all) and t not in _PROTECTED_TECHS]
        if _safe:
            _extra_disable.update(_safe)
        elif _makers:
            # ...but not as it is: "Wall 2 (make avail)" (189) enables the Stone
            # Wall AND the Gate, so a tree keeping gates kept Stone Walls too
            # (#176); the Palisade Wall and Palisade Gate share 523 the same way.
            # Those are the only two shared pairs among the editor's nodes.
            # Not when the kept unit IS this one upgraded with no click: the
            # Camel Rider arrives as a Camel Scout (#110), so 235 stays whole.
            for t in _makers:
                if dat.techs[t].civ == -1 and t not in _PROTECTED_TECHS \
                        and _uid in _direct.get(t, ()) and not (_auto_up.get(_uid, set()) & _tree_all):
                    _partial.setdefault(t, set()).add(_uid)
        elif not _makers:
            # No make-avail tech anywhere → the enabled flag is the only lever.
            try:
                u = dat.civs[civ_index].units[_uid]
            except IndexError:
                continue
            if u is not None and u.enabled:
                u.enabled = 0
                _forced_off.append(_uid)

    # A shared make-avail tech goes off for this civ, and a private copy
    # enables only what the tree keeps (the shape of the "Also needs" copy,
    # civ_overrides; a type=102 can't take one unit out of a tech).
    for _tid, _drop in sorted(_partial.items()):
        _src = dat.techs[_tid]
        _cmds = [deepcopy(c) for c in dat.effects[_src.effect_id].effect_commands
                 if not (_is_enable(c) and int(c.a) in _drop)]
        dat.effects.append(Effect(name=f"{_src.name}, {dat.civs[civ_index].name} tree", effect_commands=_cmds))
        _copy = shipped_tech_copy(dat, _tid, civ_index)
        _copy.effect_id = len(dat.effects) - 1
        _add_alt_prereq(dat, _tid, _append_tech(dat, _copy))
        _extra_disable.add(_tid)
        keep_enabled.discard(_tid)
        print(f"       Unticked {unit_labels(dat, civ_index, sorted(_drop))}: "
              f"tech {_tid} ({_src.name}) replaced by a copy without them")

    all_disableable |= _extra_disable

    # ── Step 4: Write type=8 unlock + type=102 disable commands into TT effect.
    to_disable = all_disableable - keep_enabled
    tt_eff_id  = dat.civs[civ_index].tech_tree_id
    ec8_cmds = [
        EffectCommand(type=8, a=ec8_info[tid][0], b=ec8_info[tid][1],
                      c=ec8_info[tid][2], d=ec8_info[tid][3])
        for tid in sorted(ec8_to_add)
    ]
    dat.effects[tt_eff_id].effect_commands = ec8_cmds + [
        EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(tid))
        for tid in sorted(to_disable)
    ]
    n_unlocked = len(ec8_cmds)
    print(f"       Tech tree: {len(to_disable)} techs disabled, "
          f"{len(keep_enabled & all_disableable)} unit-line techs kept"
          + (f", {n_unlocked} type=8 unlocks" if n_unlocked else ""))
    if _extra_disable or _forced_off:
        print(f"       Unticked entities: {len(_extra_disable)} make-avail techs disabled"
              + (f", {len(_forced_off)} units forced off (no make-avail tech): "
                 f"{unit_labels(dat, civ_index, _forced_off)}" if _forced_off else ""))

    # ── Step 5: Dragon Ship.
    #
    # This used to hand-build a replica of tech 1010 here, keyed on civ bonus
    # 402.  In a real build it emitted nothing (issue #28) while bonus 362 —
    # which simply deepcopies vanilla tech 1010 through the ordinary catalog
    # path — worked first try in-game (confirmed 2026-09-01).  So 402 is now
    # mapped to [1010] in bonus_catalog_raw.json alongside 362, and both go
    # through _apply_bonuses like every other tech-backed bonus.
    #
    # Do not reintroduce a bespoke replica here: _allocate_tech already handles
    # the civ=6 gating that made tech 1010 look unusable (CLAUDE.md quirk 9).

    # ── Step 5b: Regional resource buildings (Settlement / Folwark / Mule Cart).
    #
    # Each of these replaces one or more of the standard resource camps and is
    # picked in the tech tree editor, so tree[1] membership is the source of
    # truth.  They reach the game three different ways in the shipped DAT and we
    # reproduce each faithfully rather than inventing a uniform one:
    #
    #   Settlement (2556)  global make-avail tech 1353, opted into with a type=8
    #                      unlock (Step 3b already emits it from tree[1]).  The
    #                      three camps are hidden by type=2 commands in the civ's
    #                      own TT effect — exactly what the Mapuche effect does.
    #   Folwark (1734)     no make-avail tech at all: Poles tech 793 upgrades the
    #                      Mill (and its age variants 129/130/131) into a Folwark,
    #                      with 794-796 doing the per-age upgrades.  The Mill is
    #                      NOT hidden — EC_UPGRADE converts its Villager button,
    #                      which works because 1734's train_location is already
    #                      (118, 2), the Mill's own slot.  See CLAUDE.md quirk 3.
    #   Mule Cart (1808)   Armenians tech 940 (civ-specific, so it needs a civ
    #                      reassignment rather than a type=8).  Its effect 944
    #                      already contains all three commands — show 1808, hide
    #                      562, hide 584 — so nothing else is needed.
    #
    # Legacy bonus IDs are still honoured so civs saved before the tech-tree swap
    # existed (and KM-imported civs that only carry the bonus) keep working.
    _REGIONAL_RESOURCE_BUILDINGS = {
        2556: {"name": "Settlement", "bonus_ids": {403, 367, 371, 374},
               "unlock_techs": (), "hide": (68, 562, 584)},
        1734: {"name": "Folwark", "bonus_ids": {280},
               "unlock_techs": (793, 794, 795, 796), "hide": ()},
        1808: {"name": "Mule Cart", "bonus_ids": set(),
               "unlock_techs": (940,), "hide": ()},
    }
    for _bid, _spec in _REGIONAL_RESOURCE_BUILDINGS.items():
        _from_tree = _bid in tree_buildings
        if not _from_tree and not (_spec["bonus_ids"] & _civ_bonus_ids_early):
            continue

        # Step 3b already emitted the type=8 unlock when the building came from
        # tree[1]; only the legacy bonus-only path still needs it added here.
        # (Duplicate commands are not free — effects blow up the engine past ~189.)
        _n8 = 0
        if not _from_tree:
            for _tid in ec8_unit_techs.get(_bid, []):
                if _tid in ec8_info:
                    a, b, c, d = ec8_info[_tid]
                    dat.effects[tt_eff_id].effect_commands.append(
                        EffectCommand(type=8, a=a, b=b, c=c, d=d)
                    )
                    _n8 += 1

        # Civ-specific unlock/upgrade techs need a copy reassigned to our civ, or
        # they simply never fire (they are gated on tech.civ, not on the TT
        # effect).  Same pattern as the Dragon Ship replication above.
        _seen: dict = {}
        _n_alloc = 0
        for _tid in _spec["unlock_techs"]:
            if _allocate_tech(dat, _tid, civ_index, _seen) != -1:
                _n_alloc += 1

        for _uid in _spec["hide"]:
            dat.effects[tt_eff_id].effect_commands.append(
                EffectCommand(type=2, a=_uid, b=0, c=-1, d=0.0)
            )

        _parts = []
        if _n8:
            _parts.append(f"{_n8} type=8")
        if _n_alloc:
            _parts.append(f"{_n_alloc} techs allocated")
        if _spec["hide"]:
            _parts.append(f"{len(_spec['hide'])} camps hidden")
        print(f"       {_spec['name']} enabled: " + (", ".join(_parts) or "no-op"))


# ── Bonus application ────────────────────────────────────────────────────────

def _train_button(dat: DatFile, civ_index: int, unit_id: int) -> tuple[int, int] | None:
    """Return the (building_id, button_id) a unit trains from, or None."""
    units = dat.civs[civ_index].units
    if unit_id < 0 or unit_id >= len(units):
        return None
    u = units[unit_id]
    if u is None or u.creatable is None or not u.creatable.train_locations:
        return None
    loc = u.creatable.train_locations[0]
    return None if loc.unit_id < 0 else (loc.unit_id, loc.button_id)


# ── Button pages ─────────────────────────────────────────────────────────────
# A building's command panel is a 5x3 grid, and the engine adds a second page on
# its own: buttons 21-35 are page 2, and the page arrows appear as soon as any
# button there is used (confirmed in-game 2026-09-25).  There is no page 3.  The
# fifth column of each page is reserved — gather point (5/25), the page arrow
# (15/35) and nothing vanilla ever uses (10/30) — leaving four slots per row.
#
# Before this, two lines on one (building, button) meant only one was
# reachable.  _resolve_button_collisions keeps one line on page 1 and moves the
# rest, whole upgrade line and all, to the next free page-2 slot.
_PAGE2_SLOTS = (21, 22, 23, 24, 26, 27, 28, 29, 31, 32, 33, 34)
_PAGE2_USABLE = frozenset(_PAGE2_SLOTS)
_PAGE_ARROW_BUTTON = 15      # a real slot until page 2 exists (Thirisadai, doctrines)

# Which line keeps page 1 when several share a slot, keyed by (building,
# button); the first line present wins and the rest go to page 2 in this order.
# Any member of a line names it.  Lines not listed follow, by lowest unit id.
# The player can override the winner per slot (civ_def["button_moves"]).
_PAGE_ONE_PRIORITY: dict[tuple[int, int], tuple[int, ...]] = {
    (12, 1):   (74, 2550),                              # Militia line, Champi
    (12, 4):   (751, 1901, 1699, 1974, 2582, 2586, 2703, 41),  # Eagle, Fire Lancer, Flemish, Jian, Ibirapema, Temple Guard, Varangian Guard, Huskarl (Anarchy)
    (49, 1):   (1258, 1744),                            # Ram line, Armored Elephant
    (49, 2):   (280, 1904),                             # Mangonel line, Rocket Cart
    (49, 3):   (279, 1962),                             # Scorpion line, War Chariot
    (49, 4):   (36, 1942, 1923),                        # Bombard Cannon, Traction / Mounted Trebuchet
    (87, 3):   (39, 873, 2569, 1952, 2700),             # Cavalry Archer, Elephant Archer, Bolas, Xianbei, Mounted Crossbowman
    (87, 4):   (5, 185, 1911),                          # Hand Cannoneer, Slinger, Grenadier
    (101, 2):  (38, 1751, 1944),                        # Knight line, Shrivamsha, Hei Guang
    (101, 4):  (1370, 1132, 755),                       # Steppe Lancer, Battle Elephant, Tarkan (Marauders)
    (104, 14): (1811, 2586),                            # Warrior Priest, Temple Guard
}


def _upgrade_neighbours(dat: DatFile) -> dict[int, set[int]]:
    """unit id -> units an EC_UPGRADE anywhere connects it to (either way)."""
    out: dict[int, set[int]] = {}
    for tech in dat.techs:
        if 0 <= tech.effect_id < len(dat.effects):
            for ec in dat.effects[tech.effect_id].effect_commands:
                if ec.type == EC_UPGRADE and ec.a >= 0 and ec.b >= 0:
                    out.setdefault(int(ec.a), set()).add(int(ec.b))
                    out.setdefault(int(ec.b), set()).add(int(ec.a))
    return out


def _grid_hotkeys(dat: DatFile) -> tuple[dict, dict]:
    """Hotkey ids by page-1 grid position: ({(building, pos): id}, {pos: id}).

    `hot_key_id` names a rebindable ACTION, not a key; its default key follows
    the grid (Q W E R / A S D F / Z X C V).  Reusing the id of whatever sits at
    the same page-1 position gives a page-2 button the same key — an id from a
    different building works too (tested 2026-09-25), hence the fallback.
    Majority vote, so a page-1 slot we have already moved doesn't skew it.
    """
    by_bldg: dict = defaultdict(Counter)
    by_pos: dict = defaultdict(Counter)

    def note(bldg, pos, hk):
        if bldg >= 0 and 1 <= pos <= 14 and hk > 0:
            by_bldg[(bldg, pos)][hk] += 1
            by_pos[pos][hk] += 1

    # dat_lazy.train_locations reads an untouched civ's from the load cache —
    # parsing every unit of all 63 civs just to vote made every build slow.
    import dat_lazy
    for civ in dat.civs:
        for bldg, btn, hk in dat_lazy.train_locations(civ.units):
            note(bldg, btn, hk)
    for tech in dat.techs:
        for rl in tech.research_locations:
            note(rl.location_id, rl.button_id, rl.hot_key_id)
    return ({k: c.most_common(1)[0][0] for k, c in by_bldg.items()},
            {k: c.most_common(1)[0][0] for k, c in by_pos.items()})


def _runtime_train_locations(dat: DatFile, civ_index: int) -> dict[tuple[int, int], int]:
    """(unit, train-location index) -> building, as this civ's own techs set it in-game.

    Marauders and Anarchy don't list the Stable/Barracks as a train location:
    the unit carries a dormant (-1, button 4) entry, and the tech points it at
    the building with EC_SET attr 158 (which entry) then attr 42 (where).  So a
    civ with Marauders and Battle Elephants clashes on Stable 4 only in-game —
    this makes those slots visible to the resolver.  Only techs the civ owns
    (its UT and bonus copies) count.

    MULTIPLY attr 158 is the other verb: it *inserts* an entry (32767 = at the
    tail) and selects it, so the attr 42 that follows names a building for an
    entry the DAT list does not have.  Mapuche's "Spearman and Skirmisher lines
    train at Settlements" (bonus 371) is built that way; read as a select, its
    Settlement landed on entry 0 — the Barracks and Archery Range — and the
    resolver moved the Barracks Spearman to page 2 to clear a Settlement clash
    that never exists (issue #61).  Inserted entries are left out: the
    resolver can only move entries the DAT holds.  Vanilla inserts only at the
    tail; an insert mid-list would also shift the entries after it.
    """
    units = dat.civs[civ_index].units
    out: dict[tuple[int, int], int] = {}
    for tech in dat.techs:
        if tech.civ != civ_index or not (0 <= tech.effect_id < len(dat.effects)):
            continue
        entry: dict[int, int] = {}
        for ec in dat.effects[tech.effect_id].effect_commands:
            if ec.a < 0 or int(ec.c) not in (42, 158):
                continue
            uid = int(ec.a)
            if int(ec.c) == 158 and ec.type == EC_MULTIPLY:
                entry[uid] = -1                     # a new entry, not in the DAT
            elif ec.type != EC_SET:
                continue
            elif int(ec.c) == 158:
                entry[uid] = int(ec.d)
            elif ec.d >= 0 and entry.get(uid, 0) >= 0:
                u = units[uid] if 0 <= uid < len(units) else None
                n = len(u.creatable.train_locations) if u is not None and u.creatable else 0
                if entry.get(uid, 0) < n:
                    out[(uid, entry.get(uid, 0))] = int(ec.d)
    return out


def _ftt_movers(dat: DatFile) -> dict[int, set[int]]:
    """Conditional "[FTT] Move ..." techs -> the units they re-position.

    DE untangles "all techs" games with these: global auto-fire techs that
    rewrite a unit's train button once a civ owns a clashing pair (Shrivamsha +
    Knight -> Shrivamsha to button 22; add Elite Battle Elephant -> button 9).
    A custom civ can own the same pair in a normal game, and then the tech
    overrides the resolver's layout (seen in-game 2026-09-26).  The
    unconditional ones ([FTT] Adjust Regionals Positions) only run in an
    all-techs lobby and are left alone.
    """
    out: dict[int, set[int]] = {}
    for tid, tech in enumerate(dat.techs):
        if not tech.name.startswith("[FTT]") or tech.required_tech_count <= 0:
            continue
        if not (0 <= tech.effect_id < len(dat.effects)):
            continue
        moved = {int(ec.a) for ec in dat.effects[tech.effect_id].effect_commands
                 if ec.type == EC_SET and int(ec.c) in (42, 43) and ec.a >= 0}
        if moved:
            out[tid] = moved
    return out


def _button_picks(civ_def: dict) -> dict[tuple[int, int], int]:
    """civ_def["button_moves"] -> {(building, button): unit that keeps page 1}."""
    picks = {}
    for entry in civ_def.get("button_moves") or []:
        if isinstance(entry, dict) and "page_one" in entry:
            try:
                picks[(int(entry["building"]), int(entry["button"]))] = int(entry["page_one"])
            except (KeyError, TypeError, ValueError):
                continue
    return picks


def _plan_button_layout(dat: DatFile, units, present: set[int],
                        runtime: dict[tuple[int, int], int], tech_ok,
                        picks: dict[tuple[int, int], int],
                        favoured: frozenset = frozenset()) -> dict:
    """Decide which lines keep page 1 and where the rest go.  Reads, never writes.

    Shared by the build (_resolve_button_collisions) and the wizard's preview
    (button_layout_preview), so what the player is shown is what gets built.

      units    the civ's unit list (the built civ, or the Britons template it clones)
      present  unit ids the civ can have
      runtime  (unit, train-location index) -> building set by the civ's own techs
      tech_ok  tech id -> can this civ research it
      picks    (building, button) -> unit whose line keeps page 1
      favoured unit ids whose line wins its slot by default — the civ's own
               unique unit and Elite.  Without it the lowest unit id won, so a
               UU built as a new unit (2752) lost Castle button 1 to a leftover
               Huskarl node in the tree (41) and went to page 2 (QA, 2026-10-23).

    Returns {"conflicts": [...], "moves": [...]}: a conflict lists a slot's lines
    in page order (winner first) with the default winner; a move is one line
    leaving (building, button) for page-2 slot "to" (None when the building is
    full), with its techs as (tech id, research-location index, new button).
    """
    def building_of(uid, idx, tl):
        return runtime.get((uid, idx), tl.unit_id)

    # Buildings only.  A villager (118) or Fishing Ship builds from menus, not
    # pages: its economic and military menus reuse button numbers (Lumber Camp
    # and Siege Workshop both on 4, told apart by interface_kind), and moving a
    # building to "page 2" there left it with no button — the Mule Cart, beside
    # card 99's Siege Workshop (#129).
    def is_building(bldg):
        return 0 <= bldg < len(units) and units[bldg] is not None and units[bldg].type == 80

    slot_units: dict[tuple[int, int], set[int]] = defaultdict(set)
    for uid, u in enumerate(units):
        if u is not None and u.creatable is not None:
            for idx, tl in enumerate(u.creatable.train_locations):
                bldg = building_of(uid, idx, tl)
                if tl.button_id > 0 and is_building(bldg):
                    slot_units[(bldg, tl.button_id)].add(uid)

    neighbours = _upgrade_neighbours(dat)

    def lines_at(slot) -> list[set[int]]:
        """Upgrade lines sharing `slot` that the civ has, joined only within it."""
        members = slot_units.get(slot, set())
        seen: set[int] = set()
        found = []
        for uid in sorted(members):
            if uid in seen:
                continue
            line, stack = {uid}, [uid]
            while stack:
                for nxt in neighbours.get(stack.pop(), ()):
                    if nxt in members and nxt not in line:
                        line.add(nxt)
                        stack.append(nxt)
            seen |= line
            if line & present:
                found.append(line)
        return found

    def default_order(slot, lines):
        prio = _PAGE_ONE_PRIORITY.get(slot, ())

        def rank(line):
            hits = [prio.index(u) for u in line if u in prio]
            return (0 if line & favoured else 1, min(hits) if hits else len(prio), min(line))
        return sorted(lines, key=rank)

    conflicts: list[dict] = []
    movers: dict[int, list[tuple[int, set[int]]]] = defaultdict(list)
    for slot in sorted(slot_units):
        if slot[1] >= 21:
            continue
        found = lines_at(slot)
        if len(found) <= 1:
            continue
        by_default = default_order(slot, found)
        lines = by_default
        pick = picks.get(slot)
        if pick is not None and any(pick in l for l in lines):
            lines = [l for l in lines if pick in l] + [l for l in lines if pick not in l]
        conflicts.append({"building": slot[0], "button": slot[1],
                          "lines": [sorted(l) for l in lines], "default": sorted(by_default[0]),
                          # stable order for a picker, whatever was picked
                          "default_order": [sorted(l) for l in by_default]})
        for line in lines[1:]:
            movers[slot[0]].append((slot[1], line))
    # A page 2 turns button 15 into the page arrow, so whatever sat there moves too.
    for bldg in list(movers):
        for line in lines_at((bldg, _PAGE_ARROW_BUTTON)):
            movers[bldg].append((_PAGE_ARROW_BUTTON, line))

    effects = dat.effects

    def line_techs(bldg, line):
        """Techs this civ can research at `bldg` that belong to `line`.

        Its upgrades (EC_UPGRADE into the line), and techs that require the
        line's make-avail tech — Cranequins, which improves the Mounted
        Crossbowman, shares Archery Range button 13 with Parthian Tactics and
        so has to move with its line (in-game 2026-09-26).  Across the DAT that
        second rule matches only Cranequins, so it catches no bystanders.
        """
        make_avail = {tid for tid, t in enumerate(dat.techs)
                      if 0 <= t.effect_id < len(effects)
                      and any(_is_enable(ec) and int(ec.a) in line
                              for ec in effects[t.effect_id].effect_commands)}
        out = []
        for tid, tech in enumerate(dat.techs):
            if not tech_ok(tid) or not (0 <= tech.effect_id < len(effects)):
                continue
            upgrades = any(ec.type == EC_UPGRADE and int(ec.b) in line
                           for ec in effects[tech.effect_id].effect_commands)
            if not upgrades and not (set(tech.required_techs) & make_avail):
                continue
            for i, rl in enumerate(tech.research_locations):
                if rl.location_id == bldg and 0 < rl.button_id < 21:
                    out.append((tid, i))
        return out

    moves: list[dict] = []
    for bldg, moving in movers.items():
        taken = {btn for (b, btn), uids in slot_units.items()
                 if b == bldg and btn >= 21 and uids & present}
        taken |= {rl.button_id for tid, t in enumerate(dat.techs) if tech_ok(tid)
                  for rl in t.research_locations if rl.location_id == bldg and rl.button_id >= 21}
        plans = [(old, line, line_techs(bldg, line)) for old, line in moving]
        # Lines with upgrades need the slot below them too, so they go first.
        plans.sort(key=lambda p: not p[2])
        for old, line, techs in plans:
            offsets = {dat.techs[t].research_locations[i].button_id - old for t, i in techs}
            slot = next((s for s in _PAGE2_SLOTS if s not in taken
                         and all(s + d in _PAGE2_USABLE and s + d not in taken for d in offsets)),
                        None)
            if slot is None:
                slot = next((s for s in _PAGE2_SLOTS if s not in taken), None)
            if slot is None:
                moves.append({"building": bldg, "button": old, "units": sorted(line),
                              "to": None, "techs": []})
                continue
            taken.add(slot)
            placed = []
            own_slots: set[int] = set()     # a line's upgrades stack in one slot, as on page 1
            for tid, i in techs:
                want = slot + dat.techs[tid].research_locations[i].button_id - old
                if want not in _PAGE2_USABLE or (want in taken and want not in own_slots):
                    want = next((s for s in _PAGE2_SLOTS if s not in taken), None)
                    if want is None:
                        continue
                taken.add(want)
                own_slots.add(want)
                placed.append((tid, i, want))
            moves.append({"building": bldg, "button": old, "units": sorted(line),
                          "to": slot, "techs": placed})
    return {"conflicts": conflicts, "moves": moves}


def _units_enabled_by(dat: DatFile, tech_id: int) -> set[int]:
    """Units a tech makes available (its EC_ENABLE show commands)."""
    if not (0 <= tech_id < len(dat.techs)):
        return set()
    eid = dat.techs[tech_id].effect_id
    if not (0 <= eid < len(dat.effects)):
        return set()
    return {int(ec.a) for ec in dat.effects[eid].effect_commands
            if _is_enable(ec) and ec.a >= 0}


def _team_bonus_units(dat: DatFile, civ_def: dict) -> set[int]:
    """Units the civ's team bonuses make trainable — the Genitour, from team bonus 1.

    Read from the same commands _apply_bonuses writes: the vanilla effect while
    it still has any, else the catalog fallback (Viking Sagas emptied the
    Genitour, Llama and Condottiero effects).  The unit arrives as an EC_ENABLE,
    a tech unlock (type 8), or — before Viking Sagas — a cost-gate release
    (type 101/103 zeroing the make-avail tech's cost and time).
    """
    out: set[int] = set()
    for entry in get_team_bonuses(civ_def):
        if not isinstance(entry, (list, tuple)) or not entry:
            continue
        tb_id = int(entry[0])
        eff_idx = team_bonus_tech(tb_id)
        cmds = []
        if eff_idx is not None and 0 <= eff_idx < len(dat.effects):
            cmds = [(ec.type, int(ec.a), int(ec.b))
                    for ec in dat.effects[eff_idx].effect_commands]
        if not cmds:
            cmds = [(c["type"], int(c["A"]), int(c["B"])) for c in team_bonus_ec_list(tb_id)]
        for kind, a, b in cmds:
            if kind == EC_ENABLE and b != 0:     # b=1 or -1; only 0 hides
                out.add(a)
            elif kind in (8, EC_TECH_COST, EC_TECH_TIME):
                # type 8 unlocks the make-avail tech (Viking Sagas onward);
                # before that the bonus released DE's cost gate by zeroing the
                # tech's cost (101) and time (103).  Either way, it's a grant.
                out |= _units_enabled_by(dat, a)
    return out


def _trainable_tree_units(dat: DatFile, units, tree: set[int], own) -> set[int]:
    """The tree units the civ can actually get.

    A full wizard tree lists every vanilla unique unit (the editor has a node for
    each), and that is harmless everywhere but here: a UU's make-avail and elite
    techs are civ-gated (quirk 9), so they never fire for our civ.  Counting them
    put ~50 lines on Castle button 1 and warned that the Castle was full
    (reported 2026-09-28).

    A unit is reachable when a tech enabling it is global or `own(tid)` — or,
    with no enabling tech anywhere, when it ships enabled in the civ's own unit
    list (Tarkan, the Three Kingdoms heroes) — and so is whatever such a tech
    upgrades a reachable unit into.  The upgrade must start from a reachable
    unit: the Elite Qizilbash Warrior's upgrade is global, but nothing ever
    enables the campaign-only Qizilbash Warrior it upgrades.
    """
    def allowed(tid):
        return dat.techs[tid].civ == -1 or own(tid)

    enablers: dict[int, set[int]] = defaultdict(set)
    upgrades: list[tuple[int, int]] = []
    for tid, tech in enumerate(dat.techs):
        if 0 <= tech.effect_id < len(dat.effects):
            for ec in dat.effects[tech.effect_id].effect_commands:
                if _is_enable(ec) and ec.a >= 0:
                    enablers[int(ec.a)].add(tid)
                elif ec.type == EC_UPGRADE and ec.a >= 0 and ec.b >= 0 and allowed(tid):
                    upgrades.append((int(ec.a), int(ec.b)))
    reachable = {uid for uid, u in enumerate(units)
                 if u is not None and (any(allowed(t) for t in enablers[uid])
                                       if uid in enablers else u.enabled)}
    grew = True
    while grew:
        new = {b for a, b in upgrades if a in reachable} - reachable
        reachable |= new
        grew = bool(new)
    return tree & reachable


def _civ_present_units(civ_def: dict, dat: DatFile | None = None,
                       civ_index: int | None = None) -> set[int]:
    """Units the civ can have: its tree, what its "Unlock ..." cards bring along
    (a KM-format civ can carry the card without the unit in tree[0]), and — given
    the DAT — what its team bonuses grant.

    Given the DAT, tree units the civ can't train are dropped (see
    _trainable_tree_units).  With `civ_index` the civ is built, and its own tech
    copies decide; without it (the wizard preview) the Britons template stands
    in, and only the techs its cards and KM UU will copy count as its own.
    """
    present = set(_tree_unit_ids(civ_def))
    # "+ Add Unit" lines built for this civ (added_lines.apply_added_lines).
    if dat is not None and civ_index is not None:
        present |= getattr(dat, "_ef_added_units", {}).get(civ_index, set())
    card_techs = card_unlock_techs(civ_def)
    for entry in get_civ_bonuses(civ_def):
        if isinstance(entry, (list, tuple)) and entry:
            spec = _UNLOCK_UNIT_BONUSES.get(int(entry[0]))
            if spec:
                present |= set(spec["units"])
    if dat is not None:
        if civ_index is not None:
            units = dat.civs[civ_index].units
            # The cards' own copies are made with the bonuses, after the tree
            # page's added lines ask: until then the originals stand in.
            own = lambda tid: dat.techs[tid].civ == civ_index or tid in card_techs    # noqa: E731
        else:
            units = dat.civs[1].units
            card_techs |= set(_KM_UU_TECHS.get(get_km_uu_index(civ_def), ()))
            own = card_techs.__contains__
        tree = set(_tree_unit_ids(civ_def))
        present -= tree - _trainable_tree_units(dat, units, tree, own)
        # A KM catalog unit's card makes its own tech at build time, so until
        # then there is nothing for `own` to find: the Caravel left out of the
        # preview never met the demolition line on Dock button 8.
        present |= tree & {u for bid, ids in KM_UNIT_CARDS.items()
                           if any(e and int(e[0]) == bid for e in get_civ_bonuses(civ_def)
                                  if isinstance(e, (list, tuple)))
                           for u in ids}
        present |= _team_bonus_units(dat, civ_def)
        # Only on top of a real tree: an empty set means "bare tree, no
        # constraint" to every caller, and own-tech units alone would turn
        # that into "only these few units".
        if civ_index is not None and present:
            present |= _own_tech_units(dat, civ_index)
    return present


def card_unlock_techs(civ_def: dict) -> set[int]:
    """The game's techs this civ's "Unlock ..." cards (a tree node stands in
    for one) copy for it while the bonuses are applied: the War Chariot's
    1065, the Immortal's 1114/1115.  Anything that looks before then — the
    tree page's added lines — counts them as the civ's own; added_lines.
    relink_card_techs points what it built at the copies afterwards."""
    out: set[int] = set()
    for entry in get_civ_bonuses(civ_def):
        if isinstance(entry, (list, tuple)) and entry:
            spec = _UNLOCK_UNIT_BONUSES.get(int(entry[0]))
            if spec:
                out |= set(spec["techs"])
    return out


def _own_tech_units(dat: DatFile, civ_index: int) -> set[int]:
    """Units a built civ's own techs enable — bonus cards included.

    A civ bonus like "Can train Missionaries" or "Mounted Trebuchet available"
    copies its make-avail tech for the civ, and a KM tree has no node for the
    unit, so neither the tree nor the unlock-card table knew it was there.  The
    button planner then left it on the vanilla button, on top of a unit the civ
    already had: Wololo's Mounted Trebuchet over the Bombard Cannon, its
    Missionary over the Warrior Priest, and the War Chariot over the Scorpion
    for two more civs (Unhinged Empires, 2026-09-28).  Techs the civ's tree
    disables are skipped.
    """
    tt = dat.effects[dat.civs[civ_index].tech_tree_id].effect_commands
    disabled = {int(ec.d) for ec in tt if ec.type == 102}
    out: set[int] = set()
    for tid, tech in enumerate(dat.techs):
        if tech.civ != civ_index or tid in disabled:
            continue
        if 0 <= tech.effect_id < len(dat.effects):
            out |= {int(ec.a) for ec in dat.effects[tech.effect_id].effect_commands
                    if _is_enable(ec) and ec.a >= 0}
    return out


# Tech 104 "Dark Age" fires for every civ at the start and switches a handful of
# techs off for good — Supplies among them, since DE removed it.  The preview
# honours that list; the build never needs to, since the game does it anyway.
_DARK_AGE_TECH = 104

# Display names where the game's string reads oddly out of context.
_DISPLAY_NAMES = {1962: "War Chariot"}      # "War Chariot (Focus Fire)"


_GRID_KEYS = "QWERASDFZXCV"


def _grid_key(button: int) -> str:
    """Default key for a grid position (Q W E R / A S D F / Z X C V), '' for column 5."""
    pos = (button - 1) % 20 + 1
    row, col = divmod(pos - 1, 5)
    return _GRID_KEYS[row * 4 + col] if col < 4 and row < 3 else ""


def button_layout_preview(dat: DatFile, civ_def: dict, tree_techs: set[int]) -> list[dict]:
    """The wizard's view of what _resolve_button_collisions will build.

    Same planner, fed from the draft instead of a built civ: the Britons
    template the build clones (civ 1), the draft's units, and a tech counts when
    it is global and not an unticked tree node, or belongs to an unlock card.
    Reads the (shared, cached) DAT and never writes it.

    Known gaps: units the civ's own techs place in a building in-game
    (Anarchy's UU in the Barracks) only exist once the civ is built, and the
    hero and a second unique unit are moved to their Castle buttons by the
    build (_place_hero, _apply_second_uu), so none are in the preview; the build
    still resolves them, with the default order (the second unique unit keeps
    button 4, the hero goes to page 2).

    Returns one entry per building with a clash: its conflicts (each slot's
    lines, current winner first) and both pages as 15 cells each.
    """
    units = dat.civs[1].units
    present = _civ_present_units(civ_def, dat)
    if not present:
        return []
    unticked = _editor_nodes()["techs"] - set(tree_techs)
    card_techs = {t for entry in get_civ_bonuses(civ_def)
                  if isinstance(entry, (list, tuple)) and entry
                  and (spec := _UNLOCK_UNIT_BONUSES.get(int(entry[0])))
                  for t in spec["techs"]}

    dark_age = dat.techs[_DARK_AGE_TECH] if _DARK_AGE_TECH < len(dat.techs) else None
    never = ({int(ec.d) for ec in dat.effects[dark_age.effect_id].effect_commands if ec.type == 102}
             if dark_age is not None and 0 <= dark_age.effect_id < len(dat.effects) else set())

    def tech_ok(tid):
        tech = dat.techs[tid]
        if tid in never:
            return False
        if tid in card_techs:
            return True
        return tech.civ == -1 and tid not in unticked

    picks = _button_picks(civ_def)
    # The civ's own UU wins its Castle slot, as in the build.  Only a vanilla
    # UU exists in the template; a custom or scenario one is built later.
    favoured = frozenset()
    km = get_km_uu_index(civ_def)
    if km in _KM_UU_TECHS:
        make_avail = _KM_UU_TECHS[km][0]
        if 0 <= make_avail < len(dat.techs) and dat.techs[make_avail].effect_id >= 0:
            favoured = frozenset(int(c.a) for c in dat.effects[dat.techs[make_avail].effect_id].effect_commands
                                 if c.type in (2, 3) and c.a >= 0)
            favoured |= {m for u in favoured for m in _upgrade_neighbours(dat).get(u, ())}
    favoured |= _replacement_units(civ_def)
    plan = _plan_button_layout(dat, units, present, {}, tech_ok, picks, favoured)
    if not plan["conflicts"]:
        return []

    neighbours = _upgrade_neighbours(dat)
    upgrades_from: dict[int, int] = {}          # unit -> the unit an EC_UPGRADE turns it into
    upgrade_target: dict[int, int] = {}         # tech -> unit it upgrades to
    upgrade_sources: dict[int, set[int]] = defaultdict(set)   # tech -> units it upgrades from
    for tid, tech in enumerate(dat.techs):
        if 0 <= tech.effect_id < len(dat.effects):
            for ec in dat.effects[tech.effect_id].effect_commands:
                if ec.type == EC_UPGRADE and ec.a >= 0 and ec.b >= 0:
                    upgrades_from.setdefault(int(ec.a), int(ec.b))
                    upgrade_target.setdefault(tid, int(ec.b))
                    upgrade_sources[tid].add(int(ec.a))

    def unit_name(uid):
        u = units[uid]
        return _DISPLAY_NAMES.get(uid) or _display_name(u.language_dll_name, u.name)

    # Which page-1 techs could this civ actually research?  The game only shows
    # a tech once its prerequisites are met, so the preview must not list the
    # Eagle Warrior upgrade for a civ without Eagles (seen 2026-09-27: it sat
    # under the Fire Lancer), nor Champi upgrades under Man-at-Arms.
    make_avail = {tid: u for tid in range(len(dat.techs)) if (u := _units_enabled_by(dat, tid))}
    reachable = set(present)
    frontier = list(present)
    while frontier:                       # everything the civ's units upgrade into
        nxt = upgrades_from.get(frontier.pop())
        if nxt is not None and nxt not in reachable:
            reachable.add(nxt)
            frontier.append(nxt)

    def attainable(tid):
        if not (0 <= tid < len(dat.techs)) or tid in never:
            return False
        tech = dat.techs[tid]
        # A cost gate: auto-fire (nowhere to research it) yet it costs something,
        # so it can never be paid — "Paphos Shadow Tech" (1138), which is why the
        # Chronicles copies of Two-Handed Swordsman / Champion never appear.
        if (tech.research_locations
                and all(r.location_id == -1 for r in tech.research_locations)
                and any(c.type >= 0 and c.amount > 0 and c.flag for c in tech.resource_costs)):
            return False
        if tid in make_avail:
            return bool(make_avail[tid] & present)
        return tech.civ == -1 or tid in card_techs

    def relevant(tid):
        tech = dat.techs[tid]
        if tid in make_avail and not (make_avail[tid] & present):
            return False
        ups = upgrade_sources.get(tid)
        if ups and not (ups & reachable):
            return False
        reqs = [r for r in tech.required_techs if r >= 0]
        return sum(1 for r in reqs if attainable(r)) >= min(tech.required_tech_count, len(reqs))

    def tech_name(tid):
        t = dat.techs[tid]
        return _string_table().get(t.language_dll_name) or t.name

    def base_of(line):
        """The line's first tier: the member nothing in the line upgrades into."""
        targets = {upgrades_from[u] for u in line if u in upgrades_from}
        return min((u for u in line if u not in targets), default=min(line))

    moves_by_bldg: dict[int, list[dict]] = defaultdict(list)
    for m in plan["moves"]:
        moves_by_bldg[m["building"]].append(m)
    conflicts_by_bldg: dict[int, list[dict]] = defaultdict(list)
    for c in plan["conflicts"]:
        conflicts_by_bldg[c["building"]].append(c)

    out = []
    for bldg, conflicts in sorted(conflicts_by_bldg.items()):
        moves = moves_by_bldg.get(bldg, [])
        moved_units = {u for m in moves for u in m["units"]}
        moved_techs = {(t, i) for m in moves for t, i, _ in m["techs"]}
        cells: dict[int, list[dict]] = defaultdict(list)

        # Units that stay: every present line on page 1 minus the movers, one cell per line.
        at_slot: dict[int, set[int]] = defaultdict(set)
        for uid in present - moved_units:
            u = units[uid] if uid < len(units) else None
            if u is not None and u.creatable is not None:
                for tl in u.creatable.train_locations:
                    if tl.unit_id == bldg and 0 < tl.button_id <= 15:
                        at_slot[tl.button_id].add(uid)
        for btn, uids in at_slot.items():
            left = set(uids)
            while left:
                line, stack = set(), [min(left)]
                while stack:
                    v = stack.pop()
                    if v in left:
                        left.discard(v)
                        line.add(v)
                        stack.extend(neighbours.get(v, ()))
                base = base_of(line)
                cells[btn].append({"kind": "unit", "id": base, "name": unit_name(base),
                                   "units": sorted(line)})
        # Techs that stay on page 1.
        for tid, tech in enumerate(dat.techs):
            if not tech_ok(tid) or not relevant(tid):
                continue
            for i, rl in enumerate(tech.research_locations):
                if rl.location_id == bldg and 0 < rl.button_id <= 15 and (tid, i) not in moved_techs:
                    cells[rl.button_id].append({"kind": "tech", "id": tid, "name": tech_name(tid),
                                                "upgrades_to": upgrade_target.get(tid)})
        # Page 2: the movers and their techs.
        overflow = []
        for m in moves:
            base = base_of(set(m["units"]))
            if m["to"] is None:
                overflow.append(unit_name(base))
                continue
            cells[m["to"]].append({"kind": "unit", "id": base, "name": unit_name(base),
                                   "units": m["units"], "moved": True})
            for tid, i, want in m["techs"]:
                cells[want].append({"kind": "tech", "id": tid, "name": tech_name(tid),
                                    "upgrades_to": upgrade_target.get(tid), "moved": True})

        def page(first):
            grid = []
            for b in range(first, first + 15):
                col = (b - first) % 5
                if b - first == 4:
                    grid.append({"button": b, "kind": "gather"})
                elif b - first == 14:
                    grid.append({"button": b, "kind": "arrow"})
                elif col == 4:
                    grid.append({"button": b, "kind": "reserved"})
                else:
                    stack = cells.get(b, [])
                    # Units first, then techs in research order: a tech the
                    # others in the slot require comes before them (Man-at-Arms,
                    # then Long Swordsman, ...), as the game shows them.
                    ids = {c["id"] for c in stack if c["kind"] == "tech"}
                    stack = sorted(stack, key=lambda c: (
                        c["kind"] != "unit",
                        len(set(dat.techs[c["id"]].required_techs) & ids) if c["kind"] == "tech" else 0,
                        c["id"]))
                    grid.append({"button": b, "key": _grid_key(b),
                                 "kind": stack[0]["kind"] if stack else "empty",
                                 "items": stack})
            return grid

        out.append({
            "building": bldg,
            "name": unit_name(bldg),
            "conflicts": [{
                "button": c["button"],
                "lines": [{"base": base_of(set(l)), "name": unit_name(base_of(set(l))),
                           "units": l} for l in c["default_order"]],
                "winner": base_of(set(c["lines"][0])),
                "default": base_of(set(c["default"])),
            } for c in conflicts],
            "pages": [page(1), page(21)],
            "overflow": overflow,
        })
    return out


# The hero trains at the Castle on button 4 (hotkey 16730, button 4's own),
# not button 2: button 2 is the Trebuchet's (packed) slot, and a hero there
# simply took the Trebuchet away (reported 2026-10-05).  Button 4 is free in the
# vanilla Castle layout; when something else claims it — the Cuman Mercenaries'
# Kipchak, a Crusader Knight UU — _resolve_button_collisions moves one of the
# two to page 2 like any other clash.
HERO_CASTLE_BUTTON, HERO_CASTLE_HOTKEY = 4, 16730
UT_CASTLE_HOTKEY, UT_IMPERIAL_HOTKEY = 18442, 18443   # S and D in the Castle
SETTLEMENT = 2556                  # the Mapuche camp: Mill, Lumber and Mining Camp in one


def _hero_unit_id(civ_def: dict) -> int | None:
    hero = civ_def.get("hero_unit") or {}
    base_id = hero.get("base_unit_id") if isinstance(hero, dict) else None
    return int(base_id) if base_id is not None else None


def _place_hero(dat: DatFile, civ_index: int, civ_def: dict) -> None:
    """Put the hero on its Castle button before the button planner runs."""
    hero = _hero_unit_id(civ_def)
    units = dat.civs[civ_index].units
    if hero is None or not 0 <= hero < len(units) or units[hero] is None:
        return
    unit = units[hero]
    if unit.creatable and unit.creatable.train_locations:
        loc = unit.creatable.train_locations[0]
        loc.unit_id    = BUILDING_CASTLE
        loc.button_id  = HERO_CASTLE_BUTTON
        loc.hot_key_id = HERO_CASTLE_HOTKEY


def _resolve_button_collisions(dat: DatFile, civ_index: int, civ_def: dict,
                               favoured: frozenset = frozenset()) -> list[dict]:
    """Move colliding unit lines to the building's second page.  Returns a log.

    Runs after the tree and bonuses have enabled everything.  Only lines the civ
    actually has count, so a civ without clashes is left untouched.  A moving
    line takes its whole upgrade chain along — both units must share a slot or
    EC_UPGRADE stops redirecting the train button (quirk 3) — and its techs
    follow one row below the unit, as on page 1.  _plan_button_layout decides;
    this applies.

    Units are per-civ in the DAT, so they are edited in place.  Techs are
    shared by every civ, so a tech that has to move gets a private copy for
    this civ and the original is disabled for it (the _allocate_tech pattern).
    """
    present = _civ_present_units(civ_def, dat, civ_index)
    # The unique units, both of them, are never tree nodes either.
    present |= set(favoured)
    # The hero is enabled later (civ_overrides) and is never in the tree, but
    # _place_hero has already put it on its Castle button — it must count.
    hero = _hero_unit_id(civ_def)
    if hero is not None:
        present.add(hero)
    # ...and units its own techs place in a building in-game (Anarchy).
    runtime = _runtime_train_locations(dat, civ_index)
    present |= {uid for uid, _ in runtime}
    if not present:
        return []
    units = dat.civs[civ_index].units
    tt_eff = dat.effects[dat.civs[civ_index].tech_tree_id]
    disabled = {int(ec.d) for ec in tt_eff.effect_commands if ec.type == 102}

    # This layout is authoritative, so DE's all-techs movers must not rewrite it.
    for tid, moved in sorted(_ftt_movers(dat).items()):
        if moved & present and tid not in disabled:
            tt_eff.effect_commands.append(
                EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(tid)))
            disabled.add(tid)

    # A global tech is superseded when one of this civ's own techs performs the
    # same upgrades — a rebuilt unlock card's elite tech (Elite Hoplite) beside
    # the original it replaced.  Moving both made a second, unresearchable copy.
    def upgrades(t):
        if not 0 <= t.effect_id < len(dat.effects):
            return frozenset()
        return frozenset((int(c.a), int(c.b)) for c in dat.effects[t.effect_id].effect_commands
                         if c.type == EC_UPGRADE)
    owned = {upgrades(t) for t in dat.techs if t.civ == civ_index} - {frozenset()}

    def tech_ok(tid):
        t = dat.techs[tid]
        if t.civ == -1 and upgrades(t) in owned:
            return False
        return t.civ in (-1, civ_index) and tid not in disabled

    plan = _plan_button_layout(dat, units, present, runtime, tech_ok, _button_picks(civ_def), favoured)
    if not plan["moves"]:
        return []

    hk_by_bldg, hk_by_pos = _grid_hotkeys(dat)

    def hotkey(bldg, button, fallback):
        pos = button - 20
        return hk_by_bldg.get((bldg, pos), hk_by_pos.get(pos, fallback))

    log: list[dict] = []
    copies: dict[int, int] = {}                      # original tech -> private copy
    for move in plan["moves"]:
        bldg, old, slot = move["building"], move["button"], move["to"]
        if slot is None:
            log.append(dict(move))
            continue
        for uid in move["units"]:
            for idx, tl in enumerate(units[uid].creatable.train_locations):
                if runtime.get((uid, idx), tl.unit_id) == bldg and tl.button_id == old:
                    tl.button_id = slot
                    tl.hot_key_id = hotkey(bldg, slot, tl.hot_key_id)
        moved_techs = []
        for tid, i, want in move["techs"]:
            own = tid
            if dat.techs[tid].civ != civ_index:
                if tid not in copies:
                    copies[tid] = _append_tech(dat, shipped_tech_copy(dat, tid, civ_index))
                    # Drop the tree's unlock of the original as well as
                    # disabling it: with both a type=8 and a later type=102,
                    # the original STILL showed on page 1 (Elite Battle
                    # Elephant over Elite Steppe Lancer, in-game 2026-09-26).
                    tt_eff.effect_commands = [
                        ec for ec in tt_eff.effect_commands
                        if not (ec.type == 8 and int(ec.a) == tid)]
                    tt_eff.effect_commands.append(
                        EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(tid)))
                own = copies[tid]
            rl = dat.techs[own].research_locations[i]
            rl.button_id = want
            rl.hot_key_id = hotkey(bldg, want, rl.hot_key_id)
            moved_techs.append(own)
        log.append({"building": bldg, "button": old, "units": move["units"],
                    "to": slot, "techs": moved_techs})
        print(f"       Page 2: {unit_labels(dat, civ_index, move['units'])} at "
              f"{unit_label(dat, civ_index, bldg)} button {old} -> {slot}"
              + (f" (+{len(moved_techs)} tech(s))" if moved_techs else ""))
    # A copied upgrade must still satisfy whatever named the original (the next
    # upgrade in the chain, most often) — the other half of quirk 9.
    for original, copy_tid in copies.items():
        _add_alt_prereq(dat, original, copy_tid)
    return log


def _allocate_tech(dat: DatFile, tech_id: int, civ_index: int,
                   _seen: dict | None = None,
                   tech_remaps: dict | None = None) -> int:
    """
    Deepcopy tech_id and assign it exclusively to civ_index.

    Also recursively allocates any civ-specific required techs so the whole
    dependency chain fires correctly for our civ.  _seen maps original tech
    IDs to our allocated copies (prevents infinite recursion and reuse).

    tech_remaps maps a global tech ID to a civ-specific replacement (e.g.
    Chemistry 47 → a civ-specific Castle-Age clone).  Any required_techs
    entry in the new clone that matches a key in tech_remaps is redirected
    to the mapped replacement so the prerequisite chain stays intact even
    after the original global tech is disabled.
    """
    if _seen is None:
        _seen = {}
    if tech_id in _seen:
        return _seen[tech_id]
    if tech_id < 0 or tech_id >= len(dat.techs):
        return -1

    src_tech = dat.techs[tech_id]

    # Global techs (civ=-1) already fire for all civs — no copy needed.
    if src_tech.civ == -1:
        return tech_id

    new_tech  = shipped_tech_copy(dat, tech_id, civ_index)

    # Deepcopy the effect so multiplying it later cannot affect other civs.
    src_eff_id = src_tech.effect_id
    if 0 <= src_eff_id < len(dat.effects):
        new_eff = deepcopy(dat.effects[src_eff_id])
        dat.effects.append(new_eff)
        new_tech.effect_id = len(dat.effects) - 1

    # Register before recursing so circular refs don't loop.
    dat.techs.append(new_tech)
    new_tid = len(dat.techs) - 1
    _seen[tech_id] = new_tid

    # Some chains continue through a helper unit whose creation researches the
    # next tech (building.tech_id): the free relic spawns "Relic building" 1118,
    # which researches 957.  Pointing our civ's copy of that unit at our copy of
    # the tech is the downstream half of the fix — the original stays gated on
    # its vanilla civ and the chain stopped one step short (issue #41).
    for _u in dat.civs[civ_index].units:
        if _u is not None and _u.building is not None and _u.building.tech_id == tech_id:
            _u.building.tech_id = new_tid

    # Fix required_techs: any pointer to a civ-specific tech that isn't ours
    # must be redirected to our own allocated copy of that tech.
    reqs = list(new_tech.required_techs)
    changed = False
    for i, req_id in enumerate(reqs):
        if req_id < 0:
            continue
        # Apply explicit substitutions first (e.g. Chemistry 47 → civ-specific
        # clone created by bonus 283).  Without this, a tech whose prerequisite
        # is a global tech that bonus 283 disabled would stall forever.
        if tech_remaps and req_id in tech_remaps:
            reqs[i] = tech_remaps[req_id]
            changed = True
            continue
        if req_id >= len(dat.techs) - 1:   # guard (techs grew as we append)
            continue
        req_civ = dat.techs[req_id].civ
        if req_civ == -1 or req_civ == civ_index:
            continue  # global or already ours — leave pointer as-is
        our_req = _allocate_tech(dat, req_id, civ_index, _seen, tech_remaps)
        if our_req >= 0:
            reqs[i] = our_req
            changed = True
    if changed:
        new_tech.required_techs = reqs

    return new_tid


def _remap_sibling_tech_refs(dat: DatFile, seen: dict[int, int]) -> int:
    """Point tech ids named INSIDE the copied effects at our copies.

    _allocate_tech fixes required_techs, but an effect can name a tech too:
    type=102 disables one (d), 101/103 change its cost/time (a).  Vanilla 242
    "Disable Horse2" disables 238 "Start w/ Horse" by id, and against the
    original that is a no-op for a custom civ — its copy of 238 is what fires.
    Only techs copied in the same batch are rewritten; global ones map to
    themselves and are left alone.  Returns the number of commands changed.
    """
    remap = {old: new for old, new in seen.items() if old != new}
    if not remap:
        return 0
    changed = 0
    for new_tid in set(remap.values()):
        eid = dat.techs[new_tid].effect_id
        if not 0 <= eid < len(dat.effects):
            continue
        for c in dat.effects[eid].effect_commands:
            if c.type == 102 and int(c.d) in remap:
                c.d = float(remap[int(c.d)])
                changed += 1
            elif c.type in (EC_TECH_COST, EC_TECH_TIME) and int(c.a) in remap:
                c.a = remap[int(c.a)]
                changed += 1
    return changed


def _scale_ec_for_multiplier(ec: EffectCommand, multiplier: int) -> EffectCommand:
    """Return a copy of ec whose d value is scaled so that applying the result
    once produces the same game effect as applying the original ec multiplier
    times.  EC_MULTIPLY, EC_MUL_RESOURCE and mode-2 EC_TECH_COST/EC_TECH_TIME
    compound (d ** N); EC_ADD and EC_RESOURCE accumulate (d * N); everything
    else is left alone.

    Leaving a command alone is not always the same as "it is idempotent".  Some
    are genuinely unscalable — EC_SET with c=57 (ATTR_DEAD_UNIT) carries a unit
    id in d, so scaling it would spawn a different unit (civ bonuses 100 and
    139).  Others are set-to-an-absolute-value and have no meaningful Nth
    application.  Cards whose whole effect falls in this group should be marked
    "multiplier": false rather than silently offering a control that does
    nothing.

    Special case: attack (c=9) and armour (c=8), ADD and MULTIPLY alike, pack
    d = class << 8 | value; only the value scales (see _PACKED_DAMAGE_ATTRS).
    When the scaled value outgrows its byte this returns just the first
    command — callers that build effects use _scale_ec_cmds, which splits."""
    result = deepcopy(ec)
    if multiplier <= 1:
        return result
    if _is_packed_damage(result):
        # Attack/armour: class and amount share d.  A single command can only
        # carry what fits the amount byte; _scale_ec_cmds splits the rest.
        result.d = _scale_packed_cmds(result, multiplier)[0].d
    elif result.type == EC_MULTIPLY:
        result.d = result.d ** multiplier
    elif result.type == EC_MUL_RESOURCE:
        # cMulResource multiplies a player resource, so it compounds exactly
        # like EC_MULTIPLY.  Leaving it alone was worse than a no-op for the
        # "resources last N% longer" family (132, 235-240): those pair a
        # productivity gain with a compensating work-rate CUT, and the cut is an
        # EC_MULTIPLY that did scale.  At x2 the villager slowed to d**2 while
        # the productivity stayed at d, so the card's own multiplier reduced the
        # player's income.  Same inversion the mode-2 EC_TECH_COST bug had.
        result.d = result.d ** multiplier
    elif (result.type in (EC_TECH_COST, EC_TECH_TIME)
          and int(result.c) == TECH_MODE_MULTIPLY):
        # "-50% cost" is d=0.5, so x2 must compound to 0.25 (-75%), exactly
        # like EC_MULTIPLY.  Multiplying d instead would make the bonus WEAKER.
        result.d = result.d ** multiplier
    elif result.type == EC_SPAWN:
        # The only scalable type whose count is not in `d`.  `d` is 0.0 on every
        # vanilla spawn command, so the generic "scale d" rule could never do
        # anything here — which is exactly how civ bonus 345 ("free Villager per
        # economic upgrade") shipped with a multiplier control that spawned the
        # same single Villager at x3 (reported in-game 2026-09-18).
        result.c = int(result.c) * multiplier
    elif result.type == EC_RESOURCE and int(result.a) == RES_SPAWN_LIMIT:
        # Deliberately NOT scaled.  Resource 234 is "Spawn Limit" — how many
        # spawning BUILDINGS may participate, a different axis from how many
        # units each one produces.  Scaling it turned "1 Villager from your Town
        # Center" into "1 Villager from each of up to N Town Centers", so the
        # card did nothing on one TC and multiplied per-TC on several.
        pass
    elif result.type == EC_RESOURCE and int(result.a) == RES_EFFECT_FUNCTION:
        # Also deliberately NOT scaled, and this one is worse than a no-op.
        # Resource 33 is "Effect Function Number": its `d` SELECTS which routine
        # in the game's own Effects.xs runs.  Multiplying it does not make the
        # effect stronger, it calls a DIFFERENT function — x2 would turn
        # Hamask's 30 into 60, Shield Wall's 31 into 62, Coiled Serpent Array's
        # 6 into 12.  Whatever that number lands on is unrelated to the card,
        # and `ut_overrides.json` currently marks Coiled Serpent Array as
        # scalable, so this was reachable.
        pass
    elif result.type in (EC_ADD, EC_RESOURCE):
        result.d = result.d * multiplier
    return result


# Attack (9) and armour (8) pack two values into d: |d| = class * 256 + value,
# negated as a whole for a negative ADD.  The value byte caps at 255 — for
# EC_MULTIPLY it is the factor x100, so one command multiplies by at most 2.55
# and "more" means several commands (UGC guide, xs/tricks.md).  Vanilla packs
# all 1,425 of its attack commands this way, ADD and MULTIPLY alike.
#
# The generic rules corrupted both halves.  `d * N` on a "+1 melee attack"
# (1025) at x2 gave 2050 — class 8, cavalry.  `d ** N` on "x1.25 vs buildings"
# (2941) at x10 gave 6.6e39, past float32, and the build died writing the DAT
# (issue #49); at smaller N it wrote a random class instead.
_PACKED_DAMAGE_ATTRS = (8, 9)


def _is_packed_damage(ec: EffectCommand) -> bool:
    return ec.type in (EC_ADD, EC_MULTIPLY) and int(ec.c) in _PACKED_DAMAGE_ATTRS


def _scale_packed_cmds(ec: EffectCommand, multiplier: int) -> list[EffectCommand]:
    """One packed attack/armour command scaled N times, split so that every
    command's value byte fits.  Order of the split commands doesn't matter:
    they are all adds, or all multiplies, of the same class."""
    sign = -1 if ec.d < 0 else 1
    packed = abs(int(ec.d))
    cls, value = packed >> 8, packed & 0xFF

    def cmd(v: int) -> EffectCommand:
        out = deepcopy(ec)
        out.d = float(sign * ((cls << 8) | v))
        return out

    if ec.type == EC_ADD:
        total = value * multiplier
        chunks = [255] * (total // 255) + ([total % 255] if total % 255 else [])
        return [cmd(v) for v in chunks] or [cmd(0)]
    # EC_MULTIPLY: the byte is a percentage; compound the factor, not the bits.
    factor = (value / 100) ** multiplier
    chunks = []
    while factor > 2.55:
        chunks.append(255)
        factor /= 2.55
    chunks.append(max(0, min(255, round(factor * 100))))
    return [cmd(v) for v in chunks]


def _scale_ec_cmds(ec: EffectCommand, multiplier: int) -> list[EffectCommand]:
    """_scale_ec_for_multiplier, as a list: the result for a packed attack/armour
    command that outgrows its value byte is several commands, not one."""
    if multiplier > 1 and _is_packed_damage(ec):
        return _scale_packed_cmds(ec, multiplier)
    return [_scale_ec_for_multiplier(ec, multiplier)]


def _is_trigger_helper(dat: DatFile, unit_id: int) -> bool:
    """True for an invisible helper unit that exists only to research the next
    tech in a chain (its building.tech_id names a civ-gated tech): 1118 for the
    free relic, 1640 for the free horse, 1700 for the TC sheep.

    Spawning one is a trigger, not the payload, so a card multiplier must leave
    its count alone — the payload spawn further down the chain is what scales.
    Scaling both would multiply twice: the relic tech is repeatable, so x3
    helpers each firing a x3 relic spawn is nine relics, not three."""
    try:
        b = dat.civs[0].units[unit_id].building
    except (IndexError, AttributeError):
        return False
    if b is None or not 0 <= b.tech_id < len(dat.techs):
        return False
    return dat.techs[b.tech_id].civ != -1


def _multiply_effect(dat: DatFile, effect_id: int, multiplier: int) -> None:
    """Scale each EffectCommand in the effect so that applying it once is
    equivalent to applying the original effect multiplier times.

    Uses mathematical scaling instead of command duplication, keeping the
    effect command count constant and avoiding engine limits on large effect
    lists.  Delegates to _scale_ec_for_multiplier so the two cannot drift
    apart — this logic used to be copy-pasted in both, which is how a new
    scalable command type would have been added to one and not the other.

    Copies back **both `c` and `d`**, the two fields the scaler may touch.  It
    used to copy back `d` alone, on the reasonable assumption that every
    scalable command carries its magnitude there — which held until EC_SPAWN,
    whose count is in `c` and whose `d` is always 0.0.  Delegating was supposed
    to stop exactly this kind of divergence and did not, because the delegation
    discarded the part of the result it did not expect to change."""
    if multiplier <= 1 or effect_id < 0 or effect_id >= len(dat.effects):
        return
    out: list = []
    for ec in dat.effects[effect_id].effect_commands:
        if ec.type == EC_SPAWN and _is_trigger_helper(dat, int(ec.a)):
            out.append(ec)
            continue
        scaled = _scale_ec_cmds(ec, multiplier)
        ec.c, ec.d = scaled[0].c, scaled[0].d
        out.append(ec)
        out.extend(scaled[1:])
    dat.effects[effect_id].effect_commands = out


def _apply_ec_list_entry(dat: DatFile, civ_index: int, ec_entry: dict,
                         multiplier: int = 1) -> None:
    """Create a civ-owned auto-fire tech+effect from one ec_list catalog entry.

    ec_entry format:
      {"requires": [tech_id, ...], "ecs": [{"type": T, "A": A, "B": B, "C": C, "D": D}, ...]}
    """
    requires: list[int] = ec_entry.get("requires", [])
    ecs_dicts: list[dict] = ec_entry.get("ecs", [])
    if not ecs_dicts:
        return

    cmds = [EffectCommand(type=d["type"], a=d["A"], b=d["B"], c=d["C"], d=d["D"])
            for d in ecs_dicts]
    if multiplier > 1:
        cmds = [s for cmd in cmds for s in _scale_ec_cmds(cmd, multiplier)]

    eff = Effect(name="C-Bonus EC-list", effect_commands=cmds)
    dat.effects.append(eff)
    eff_id = len(dat.effects) - 1

    # Build 6-slot required_techs tuple
    n = min(len(requires), 6)
    req_tuple = tuple(requires[:n]) + (-1,) * (6 - n)

    tech = Tech(
        required_techs=req_tuple,
        resource_costs=_zero_costs(),
        required_tech_count=n,
        civ=civ_index,
        full_tech_mode=0,
        language_dll_name=-1,
        language_dll_description=-1,
        effect_id=eff_id,
        type=0,
        icon_id=-1,
        language_dll_help=-1,
        language_dll_tech_tree=-1,
        name="C-Bonus EC-list",
        repeatable=1,
        research_locations=[ResearchLocation(location_id=-1, research_time=0,
                                             button_id=0, hot_key_id=-1)],
    )
    dat.techs.append(tech)


# ── createCivBonus implementation ────────────────────────────────────────────
# These bonus IDs cannot be expressed as vanilla tech deepcopies; they need
# custom EffectCommand lists built from scratch.

# Monastery tech IDs (vanilla AoE2 DE)
_SANCTITY       = 231
_FERVOR         = 252
_THEOCRACY      = 438
_BLOCK_PRINTING = 230
_ATONEMENT      = 319
_ILLUMINATION   = 233
_REDEMPTION     = 316

# ── Regional / second unique units, unlocked by a bonus card ─────────────────
# These units are gated on `tech.civ`, not on the tech-tree effect, so neither a
# type=8 unlock nor keeping their make-avail tech out of the type=102 disable
# list makes them appear — the tech simply never fires for anyone but its owner
# civ.  _allocate_tech reassigns a private copy of the whole prerequisite chain
# to our civ, the same mechanism Folwark/Mule Cart use in Step 5b.
#
# They live on bonus cards rather than in the tech tree because they are extras
# on top of a civ's normal roster, not either/or swaps for a standard line —
# putting eleven of them in the tree editor would crowd it for no gain.
#
# `units` is only used to warn about training-button collisions; `techs` is what
# actually gets allocated.  Elite upgrades are listed after their make-avail
# tech, but _allocate_tech follows required_techs either way.
_UNLOCK_UNIT_BONUSES: dict[int, dict] = {
    405: {"name": "Bolas Rider",      "techs": (1377, 1378), "units": (2569, 2571)},
    406: {"name": "Xianbei Raider",   "techs": (1037,),      "units": (1952,)},
    407: {"name": "Grenadier",        "techs": (992,),       "units": (1911,)},
    408: {"name": "Jian Swordsman",   "techs": (1075,),      "units": (1974,)},
    409: {"name": "Temple Guard",     "techs": (1400, 1401), "units": (2586, 2587)},
    410: {"name": "Ibirapema Warrior","techs": (1390, 1391), "units": (2582, 2584)},
    411: {"name": "War Chariot",      "techs": (1065,),      "units": (1962,)},
    # Vanilla names this one inconsistently: tech 1005 is "Mounted Trebuchet
    # (make avail)" but its effect and unit 1923 are "SIEGECAMEL". The player-
    # facing unit is the Khitan Mounted Trebuchet — a trebuchet mounted on two
    # camels — so "Siege Camel" is a leftover development name.
    412: {"name": "Mounted Trebuchet", "techs": (1005,),     "units": (1923,)},
    413: {"name": "Shrivamsha Rider", "techs": (842, 843),   "units": (1751, 1753)},
    414: {"name": "Warrior Priest",   "techs": (948,),       "units": (1811,)},
    415: {"name": "Thirisadai",       "techs": (841,),       "units": (1750,)},
    # Upgrade-only: these replace an existing line's button rather than claiming
    # one of their own.  Their prerequisites (Long Swordsman 207 / Cavalier 209)
    # are global techs, so the unlock simply never fires for a civ whose tree
    # lacks them — which is the right behaviour.  The button is SHARED with the
    # upgrade they replace (Legionary and Two-Handed Swordsman are both Barracks
    # button 6, Savar and Paladin both Stable button 7) and the game shows only
    # one, so each needs its civ's switch-off tech as well, as the Romans and
    # Persians have it: 895 disables Two-Handed Swordsman and Champion, 527 the
    # Paladin.  Without them the Legionary could never be researched (#91).
    416: {"name": "Legionary",        "techs": (885, 895),   "units": (1793,)},
    417: {"name": "Savar",            "techs": (526, 527),   "units": (1813,)},
    # Added 2026-09-20 to restore a unit that lost its only path.  Bonus 108
    # ("Farm upgrades +125% food") used to map techs 773/774 alongside its own
    # 772, so every civ taking a FARM bonus silently gained the Flemish Militia.
    # Trimming 108 to {772} on 2026-09-10 was right — and removed the only way
    # to reach the unit, because 1699 is not a node in FULL.json either.
    # Only 773 needs claiming: 774 ("Flemish Militia Age3", +15 HP and attack)
    # is civ=-1, so it fires on its own once the unit exists.
    # Shares Barracks button 4 with the Eagle Warrior and Fire Lancer —
    # _resolve_button_collisions moves whichever loses to page 2.
    428: {"name": "Flemish Militia",  "techs": (773,),       "units": (1699,)},
    # Chronicles unique units (2026-10-03).  Each is a civ-gated make-avail tech
    # requiring the STANDARD Castle Age (102) plus an elite upgrade requiring
    # the standard Imperial Age (103) — no Chronicles-only ages.  The unit data
    # is complete in every civ (Britons included), just disabled.  "names" are
    # written as our own strings (CHRONICLES_UNIT_POOL_OFFSET); "elite_tech"
    # names the upgrade button.  EC_ENABLE here is b=-1, as in vanilla's
    # Flemish Revolution and Hearth Troop, both of which work in normal games.
    # "units" is what the card makes trainable; alternate forms the unit
    # switches into (Immortal ranged 2174/2175, the second Hippeus 2168/2169)
    # are never enabled directly, so they appear only in "names".
    447: {"name": "Immortal",          "techs": (1114, 1115), "units": (2101, 2102),
          "chronicles": True, "elite_tech": (1115, "Elite Immortal"),
          "names": {2101: "Immortal (Melee)", 2174: "Immortal (Ranged)",
                    2102: "Elite Immortal (Melee)", 2175: "Elite Immortal (Ranged)"}},
    448: {"name": "Strategos",         "techs": (1124, 1125), "units": (2104, 2105),
          "chronicles": True, "elite_tech": (1125, "Elite Strategos"),
          "names": {2104: "Strategos", 2105: "Elite Strategos"}},
    449: {"name": "Hippeus",           "techs": (1134, 1135), "units": (2107, 2108),
          "chronicles": True, "elite_tech": (1135, "Elite Hippeus"),
          "names": {2107: "Hippeus", 2168: "Hippeus", 2108: "Elite Hippeus", 2169: "Elite Hippeus"}},
    450: {"name": "Companion Cavalry", "techs": (1288, 1289), "units": (2382, 2383),
          "chronicles": True, "elite_tech": (1289, "Elite Companion Cavalry"),
          "names": {2382: "Companion Cavalry", 2383: "Elite Companion Cavalry"}},
    451: {"name": "Phalangite",        "techs": (1290, 1291), "units": (2384, 2385),
          "chronicles": True, "elite_tech": (1291, "Elite Phalangite"),
          "names": {2384: "Phalangite", 2385: "Elite Phalangite"}},
    452: {"name": "Rhomphaia Warrior", "techs": (1300, 1301), "units": (2386, 2387),
          "chronicles": True, "elite_tech": (1301, "Elite Rhomphaia Warrior"),
          "names": {2386: "Rhomphaia Warrior", 2387: "Elite Rhomphaia Warrior"}},
    453: {"name": "Pattiyodha Longbowman", "techs": (1325, 1326), "units": (2388, 2389),
          "chronicles": True, "elite_tech": (1326, "Elite Pattiyodha Longbowman"),
          "names": {2388: "Pattiyodha Longbowman", 2389: "Elite Pattiyodha Longbowman"}},
    454: {"name": "Sannāhya",          "techs": (1327, 1328), "units": (2390, 2391),
          "chronicles": True, "elite_tech": (1328, "Elite Sannāhya"),
          "names": {2390: "Sannāhya", 2391: "Elite Sannāhya"},
          # The Chronicles unit ships at 300/400 HP; the user's call (2026-10-10)
          # is the Battle Elephant's 250/300 for normal games.
          "hp": {2390: 250, 2391: 300}},
    # These two are GLOBAL techs (civ=-1) gated on Chronicles-only prerequisites,
    # so _allocate_tech would hand back the original untouched.  "rebuild" makes
    # civ-owned copies with standard prerequisites instead: {tech: requires},
    # where a required tech that is itself rebuilt means its copy.
    #   Hoplite: 1136 needs Paphos Shadow Tech 1138 and is cost-gated (1 food);
    #   Elite Hoplite 1137 needs the Spartan-only 1267.
    #   Scythian Horse Archer: 1336 needs the duplicate Castle Age 113 and its
    #   empty trigger 1335; the elite 1334 needs the duplicate Imperial Age 115.
    455: {"name": "Hoplite",           "techs": (1136, 1137), "units": (2110, 2111),
          "chronicles": True, "elite_tech": (1137, "Elite Hoplite"),
          "names": {2110: "Hoplite", 2111: "Elite Hoplite"},
          "rebuild": {1136: (102,), 1137: (103, 1136)}},
    # A REPLACEMENT, as in the game: 1336 also hides the Cavalry Archer (39).
    # "replaces" takes the Cavalry Archer line out of the tree too (see
    # _apply_unit_replacements), or researching Heavy Cavalry Archer would
    # upgrade into a trainable unit on the same button and bring the line back.
    456: {"name": "Scythian Horse Archer", "techs": (1336, 1334), "units": (2485, 2486),
          "chronicles": True, "elite_tech": (1334, "Elite Scythian Horse Archer"),
          "names": {2485: "Scythian Horse Archer", 2486: "Elite Scythian Horse Archer"},
          "rebuild": {1336: (102,), 1334: (103, 1336)},
          "replaces": (39, 474)},
}


# Units the game gives only through a team bonus, which a civ can also have
# in its own tree: the Genitour (Berbers' team bonus 1) and the Condottiero
# (Italians' team bonus 16).  Both are switched off for everyone by tech 79
# Disable Regionals, and no civ's tech tree unlocks them, so the tree's type=8
# has no template to copy — these are it, in vanilla's make-avail shape
# (b=12, c=-1, d=1, as the team bonuses themselves write).
_TEAM_ONLY_OPTIN_TECHS = (601, 599, 522)   # Genitour, Elite Genitour, Condottiero

# The KM catalog's own unit cards, whose units the tree now holds instead: a
# civ whose tree has the unit gets the card (get_civ_bonuses), so a tree node
# builds exactly what the card did.  Their techs are the catalog's.
KM_UNIT_CARDS: dict[int, tuple[int, ...]] = {
    43: (775,),          # Missionary
    50: (831, 832),      # Turtle Ship, Elite
    69: (1004, 1006),    # Caravel, Elite
    322: (1263,),        # Flaming Camel
}

# The game's own units that take a line's place, each with what it replaces,
# paired in order: the first replaced unit's node becomes the first unit, and
# so on; a replaced unit with no pair (the Champion, after the Legionary) goes.
# "line" replaces a line from its first unit; the others take its last
# upgrade, as their civs have them.  The tree holds the unit (card derived in
# get_civ_bonuses); the card is retired into it (retired_cards).
LINE_REPLACEMENTS: dict[int, dict] = {
    456: {"units": (2485, 2486), "replaces": (39, 474), "line": True},   # Scythian Horse Archer
    416: {"units": (1793,), "replaces": (473, 567)},   # Legionary: Two-Handed Swordsman, Champion
    417: {"units": (1813,), "replaces": (569,)},       # Savar: Paladin
    282: {"units": (1707,), "replaces": (441,)},       # Winged Hussar: Hussar
    362: {"units": (1302,), "replaces": (532,)},       # Dragon Ship: Fast Fire Ship
}
# KM's duplicates of the same cards (same techs).
REPLACEMENT_CARD_ALIASES = {307: 416, 314: 417, 402: 362}

_BUTTON_EIGHT_SHIPS = frozenset((831, 832, 1004, 1006))   # Turtle Ship, Caravel and Elites

# The Dock's siege ship variants (2026-11-11; the wizard's Siege Ship picker
# before).  No card stands behind them — a tree unit is all they need — and the
# F2 viewer draws them from their own shipped node (build_civ.
# _inject_regional_unit_nodes).  Since 2.8.0 (the user, 2026-12-12) each is a
# node of its own beside the Cannon Galleon, off by default, as the Rocket Cart
# is beside the Mangonel: a tree may hold both, and the button planner puts the
# second on page 2 (all of them train at Dock button 9).  A civ's own template
# still comes with its variant alone, as the Byzantines field the Dromon.
SIEGE_SHIP_REPLACEMENTS: dict[str, dict] = {
    "catapult_galleon": {"units": (2633,), "replaces": (420, 691), "line": True},
    "dromon":           {"units": (1795,), "replaces": (420, 691), "line": True},
    "lou_chuan":        {"units": (1948,), "replaces": (420, 691), "line": True},
}

# Tree units that may need their unlock techs copied (step 6b of apply_civ):
# unit -> its make-avail tech and elite upgrade, in that order.
_CIV_LOCKED_TREE_UNITS: dict[int, tuple[int, ...]] = {
    250: (272, 372),        # Longship: Vikings-only before Viking Sagas
}


def _raw_civ_bonus_ids(civ_def: dict) -> set[int]:
    """Civ bonus ids as saved, before get_civ_bonuses retires or derives any."""
    raw = (civ_def or {}).get("bonuses") or []
    if raw and isinstance(raw[0], dict):
        return {int(e["id"]) for e in raw if isinstance(e, dict) and "id" in e}
    if raw and isinstance(raw[0], list):
        return {int(e[0]) for e in raw[0] if isinstance(e, (list, tuple)) and e}
    return set()


def _apply_unit_replacements(units: set, civ_def: dict | None = None) -> set:
    """Tree units after any picked replacement: a tree holding a unit whose
    unlock card "replaces" others (the Scythian Horse Archer replaces the
    Cavalry Archer line) does not hold those others.  A card retired into the
    tree (civ_schema.RETIRED_INTO_TREE, e.g. Longboats) adds its units here.
    Every reader of tree units goes through this, so the tree, the sweep and
    the F2 viewer agree."""
    out = set(units)
    raw = _raw_civ_bonus_ids(civ_def)
    for bid in raw & RETIRED_INTO_TREE.keys():
        out = (out - RETIRED_INTO_TREE[bid]["remove"]) | RETIRED_INTO_TREE[bid]["add"]
    cards = raw | {REPLACEMENT_CARD_ALIASES[b] for b in raw & REPLACEMENT_CARD_ALIASES.keys()}
    for bid, spec in LINE_REPLACEMENTS.items():
        # From the tree or from the card itself: a card-only Scythian Horse
        # Archer left the Cavalry Archer in the tree, where it held button 3
        # though the card hides it (#108).
        if out & set(spec["units"]) or bid in cards:
            out -= set(spec["replaces"])
    return out


def _replacement_units(civ_def: dict) -> frozenset:
    """Units the civ has that replace another line (the Scythian Horse Archer
    for the Cavalry Archer).  They take that line's button by default, as in
    the game: over the Gurjaras the Elephant Archer kept Archery Range button 3
    and the Scythian Horse Archer went to page 2, where nobody looked (#108).
    The Turtle Ship and Caravel count too: they share Dock button 8 with the
    demolition line, and the ship the player added keeps page 1 (2026-11-12)."""
    tree = _tree_unit_ids(civ_def)          # drops the replaced line, keeps the replacement
    raw = _raw_civ_bonus_ids(civ_def)
    return frozenset(u for bid, spec in _UNLOCK_UNIT_BONUSES.items() if spec.get("replaces")
                     and (tree & set(spec["units"]) or bid in raw) for u in spec["units"]) \
        | (tree & _BUTTON_EIGHT_SHIPS)


def _card_tech_copies(dat: DatFile, civ_index: int) -> dict[int, int]:
    """{the game's tech: this civ's copy} for the unlock cards built so far
    (see card_unlock_techs)."""
    if not hasattr(dat, "_ef_card_tech_copies"):
        dat._ef_card_tech_copies = {}
    return dat._ef_card_tech_copies.setdefault(civ_index, {})


def _rebuild_unlock_techs(dat: DatFile, civ_index: int, spec: dict) -> dict:
    """Civ-owned copies of an unlock card's global techs, with the standard
    prerequisites in spec["rebuild"].  Returns {original: copy}, the same
    shape _allocate_tech fills in, so naming can find the elite copy."""
    made: dict[int, int] = {}
    for tid in spec["techs"]:
        src = dat.techs[tid]
        tech = deepcopy(src)
        eff = deepcopy(dat.effects[src.effect_id])
        dat.effects.append(eff)
        tech.effect_id = len(dat.effects) - 1
        tech.civ = civ_index
        # The Scythian Horse Archer's techs ship with full_tech_mode 13, the
        # value vanilla's [SCEN] techs carry: they never fire in a normal game,
        # so the card unlocked nothing (#108).  1 is what every civ-owned
        # unlock in the game uses (Hoplite 1136, the regional units).
        tech.full_tech_mode = 1
        req = [made.get(r, r) for r in spec["rebuild"][tid]]
        tech.required_techs = tuple(req) + (-1,) * (6 - len(req))
        tech.required_tech_count = len(req)
        if all(loc.location_id == -1 for loc in tech.research_locations):
            # An unlock fires on its own: no cost gate, no delay (quirk 6 keeps
            # the single (-1, 0) location rather than an empty list).
            tech.resource_costs = _zero_costs()
            tech.research_locations = [ResearchLocation(location_id=-1, research_time=0,
                                                        button_id=0, hot_key_id=-1)]
        dat.techs.append(tech)
        made[tid] = len(dat.techs) - 1
    return made

# Unit skins: another civ's version of the SAME unit slots, copied onto this
# civ.  The Chronicles civs don't have a separate Palintonon unit — they give
# units 42/331 (Trebuchet, unpacked/packed) different art and name strings.
# Diffing Britons vs Athenians, exactly these fields differ (stats, cost and
# sounds are identical), so exactly these are copied; the names are written as
# our own strings because 405062/405063 are Chronicles-only.  Every Trebuchet
# tech keeps working: same unit ids.
# Every art field that differs between two civs' versions of one unit (swept
# over the whole DAT 2026-11-15).  The list was first worked out from the
# Trebuchet and missed the last four: a Pikeman dressed as the Guardsman turned
# back into a Pikeman for a moment when it attacked (#124).  And what it fires:
# the Chronicles civs' Hand Cannoneer is the Gastraphetoros, the same slot
# firing a crossbow bolt (2307), so without it the skin shot bullets (#156).
# The only unit whose versions differ there (swept 2026-11-29).
_UNIT_SKIN_FIELDS = (
    "standing_graphic", "dying_graphic", "icon_id",
    ("dead_fish", "walking_graphic"),
    ("type_50", "attack_graphic"), ("type_50", "frame_delay"), ("type_50", "graphic_displacement"),
    ("type_50", "projectile_unit_id"), ("creatable", "secondary_projectile_unit"),
    ("building", "construction_graphic_id"),
    ("type_50", "attack_graphic_2"),
    ("creatable", "idle_attack_graphic"), ("creatable", "special_graphic"),
    ("creatable", "garrison_graphic"),
)
_UNIT_SKIN_BONUSES: dict[int, dict] = {
    # "attack_bonus": % added to every attack entry of the listed (firing) units,
    # as vanilla's own "+25% attack" bonus (104) writes it: a packed EC_MULTIPLY
    # per attack class, displayed attack untouched.  Unpacked form only — the
    # packed Trebuchet doesn't fire (user, 2026-10-05).
    457: {"name": "Palintonon", "source_civ": "Athenians", "chronicles": True,
          "units": (42, 331),
          "names": {42: "Palintonon", 331: "Palintonon (Packed)"},
          "attack_bonus": {42: 15}},
}


# Fixed string ids for the Chronicles unlock cards: every named unit, then every
# elite-upgrade tech, in table order.  Computed once — the pool is a plain list.
_CHRONICLES_SID_KEYS: list = [
    *[("unit", uid) for spec in _UNLOCK_UNIT_BONUSES.values() if spec.get("chronicles")
      for uid in spec["names"]],
    *[("tech", spec["elite_tech"][0]) for spec in _UNLOCK_UNIT_BONUSES.values()
      if spec.get("chronicles")],
    # Unit skins last, so adding one never shifts an id already handed out.
    *[("unit", uid) for spec in _UNIT_SKIN_BONUSES.values() for uid in spec["names"]],
]
CHRONICLES_SIDS: dict = {k: _campaign_sid(CHRONICLES_UNIT_POOL_OFFSET + i)
                         for i, k in enumerate(_CHRONICLES_SID_KEYS)}


# ── Tree-editor names (renamed and added units), allocated per MOD ───────────
# Every other block reserves a fixed slice per civ slot, which would leave the
# editor 8 ids a civ.  These are handed out in order across the whole build
# instead (_editor_sid), so a 10-civ mod has ~50 a civ.  Eligible: the pool ids
# no block claims, whose derived ids (+1000, +21000, +100000, +150000) stay
# clear of every claimed id's own and of the ranges a mod can't override
# (91000-91734: the civ-picker DLL text; 170000-170999: lobby UI), and of each
# other.  Only the NAME must be a real vanilla id; derived ids need not exist
# (a confirmed custom UU's +21000 exists in 4 of 126).  Pure arithmetic over
# the pool, so the list is the same on every machine (539 ids, 2026-11-09).
# Unhinged Empires (~/Sites/aoe2/build.py) takes the pool from this index on.
EXTERNAL_MOD_POOL_START = 1700
_SID_OFFSETS = (0, DLL_CREATION_OFFSET, DLL_CREATION_OFFSET + 20000, DLL_HELP_OFFSET,
                DLL_TECH_TREE_OFFSET)
# 90000-90999 is the lobby's own text too: 69800-69928's +21000 lands on
# "Select a region filter..." (90800s).
_UNOVERRIDABLE_SIDS = ((90000, 90999), (91000, 91734), (170000, 170999))


def _block_pool_indices() -> set[int]:
    """The fixed per-civ blocks: UTs, bonus units, heroes, Chronicles, UT help,
    and Unhinged Empires' tail."""
    per_civ = MAX_TOTAL_CIVS
    return (set(range(UT_POOL_OFFSET, CHRONICLES_UNIT_POOL_OFFSET + len(CHRONICLES_SIDS)))
            | set(range(UT_POOL_OFFSET + 0, UT_POOL_OFFSET + per_civ * UT_POOL_SLOTS_PER_CIV))
            | set(range(UT_HELP_POOL_OFFSET, UT_HELP_POOL_OFFSET + per_civ * UT_HELP_SLOTS_PER_CIV + 1))
            | set(range(EXTERNAL_MOD_POOL_START, len(CAMPAIGN_STRING_POOL))))


def _clear_pool(claimed: set[int], also_taken: set[int] = frozenset(), need: int | None = None) -> list[int]:
    """Pool ids, in order, outside `claimed`, whose derived ids stay clear of
    every claimed id's, of `also_taken`, of _UNOVERRIDABLE_SIDS and of each
    other; at most `need` of them."""
    taken = {CAMPAIGN_STRING_POOL[i] + o for i in claimed for o in _SID_OFFSETS} | set(also_taken)
    out: list[int] = []
    for i, sid in enumerate(CAMPAIGN_STRING_POOL):
        if need is not None and len(out) >= need:
            break
        if i in claimed:
            continue
        ids = {sid + o for o in _SID_OFFSETS}
        if ids & taken or any(a <= x <= b for x in ids for a, b in _UNOVERRIDABLE_SIDS):
            continue
        out.append(sid)
        taken |= ids
    return out


# The custom unique units' names: two a civ slot (unit, Elite).  They were the
# pool's first 126 ids, 69800-70738, whose derived ids are the game's own UI:
# +100000 the lobby (70036 -> 170036 "Accept", 170037 "Decline"), +21000 the
# civ-picker DLL a mod can't override (so the train-button hover never showed).
# A civ in a high slot wrote its unit's text over the lobby's (#147).
KM_UU_STRING_POOL: list[int] = _clear_pool(_block_pool_indices(),
                                           need=MAX_TOTAL_CIVS * KM_UU_POOL_SLOTS_PER_CIV)


def _km_uu_sid(civ_index: int, k: int) -> int:
    """The custom unique unit's name id for this civ slot: k 0 = unit, 1 = Elite."""
    return KM_UU_STRING_POOL[civ_index * KM_UU_POOL_SLOTS_PER_CIV + k]


def _claimed_pool_indices() -> set[int]:
    km = set(KM_UU_STRING_POOL)
    return _block_pool_indices() | {i for i, sid in enumerate(CAMPAIGN_STRING_POOL) if sid in km}


def _editor_pool() -> list[int]:
    return _clear_pool(_claimed_pool_indices())


EDITOR_STRING_POOL: list[int] = _editor_pool()


def _editor_sid(dat: DatFile) -> int:
    """The next tree-editor name id for this build (one DatFile = one mod)."""
    n = getattr(dat, "_ef_editor_sids", 0)
    if n >= len(EDITOR_STRING_POOL):
        raise ValueError(
            f"This mod renames or adds more units than the game has spare names for "
            f"({len(EDITOR_STRING_POOL)} across all its civs). Build fewer civs at once, "
            f"or rename or add fewer units.")
    dat._ef_editor_sids = n + 1
    return EDITOR_STRING_POOL[n]

_TRAIN_BUILDING_NAMES = {82: "Castle", 12: "Barracks", 101: "Stable", 87: "Archery Range"}

def copy_unit_skin(ref, dst) -> None:
    """Dress `dst` in `ref`'s art: _UNIT_SKIN_FIELDS, nothing else."""
    for field in _UNIT_SKIN_FIELDS:
        if isinstance(field, tuple):
            a, b = getattr(dst, field[0], None), getattr(ref, field[0], None)
            if a is not None and b is not None:
                setattr(a, field[1], deepcopy(getattr(b, field[1])))
        else:
            setattr(dst, field, deepcopy(getattr(ref, field)))


def skin_source_civ(dat: DatFile, civ_name: str):
    """The civ named `civ_name`, as the game shipped it, or None."""
    return next((c for c in [*_original_civs(dat).values(), *dat.civs] if c.name == civ_name), None)


def look_units(dat: DatFile, civ_name: str | None):
    """Where a look's units come from: a civ's own versions when the look
    names one (`appearance_civ`, #159: the Athenians' Hand Cannoneer is the
    Gastraphetoros), else the game's plain ones.  None for a civ this game
    doesn't have."""
    if not civ_name:
        return dat.civs[0].units
    src = skin_source_civ(dat, civ_name)
    return src.units if src is not None else None


# The Chronicles civs draw their own version of many shared units under the
# same name (their Battering Ram, Skirmisher, Scout...), art no architecture
# set gives.  Other same-name versions are architecture's: every civ's ships.
_CHRONICLES_CIVS = frozenset({"Achaemenids", "Athenians", "Spartans", "Macedonians", "Thracians", "Puru"})


def unit_skins(dat: DatFile, uid: int) -> list[dict]:
    """Other civs' own versions of one unit slot: same unit, their art and
    their name — the Athenians' Trebuchet is the Palintonon, the Chronicles
    civs' Knight the Lancer.  Versions that differ from the Britons' in both
    look and name, and the Chronicles civs' own art under the same name (their
    Battering Ram, #120); one per look.  The Monk is left out: its look is the
    identity step's own choice (CLAUDE.md quirk 12).
    [{civ (the one the build copies), civ_index, name, icon_id, civs (all with it)}]"""
    from added_lines import chronicles_strings
    if uid in _MONK_SKIN_UNITS:
        return []
    names, chron = _string_table(), chronicles_strings()
    shown = lambda u: names.get(u.language_dll_name) or chron.get(u.language_dll_name)   # noqa: E731
    base = _original_civ(dat, 1).units[uid] if uid < len(_original_civ(dat, 1).units) else None
    # A villager changes unit with every job, and the skin dresses only this one.
    if base is None or base.class_ == 4:
        return []
    # The ships follow architecture under one name (#157): every set's is a
    # look, the Britons' too, so any civ can sail any of them.
    every = base.class_ in _EVERY_LOOK_CLASSES
    out: dict = {}                                   # look -> its entry, first civ first
    for i in range(1, len(dat.civs)):
        c = _original_civ(dat, i)
        u = c.units[uid] if uid < len(c.units) else None
        if u is None or (u.standing_graphic == base.standing_graphic and not every):
            continue
        nm = shown(u)
        if not nm:
            continue
        key = tuple(u.standing_graphic) if isinstance(u.standing_graphic, (list, tuple)) else u.standing_graphic
        entry = out.setdefault(key, {"civ": c.name, "civ_index": i, "name": nm,
                                     "icon_id": u.icon_id, "civs": [], "_same": nm == shown(base)})
        entry["civs"].append(c.name)
    # Under the same name, only art the Chronicles civs alone wear: theirs, not
    # an architecture set's they borrow (their Galleon is the Goths').
    return [{k: v for k, v in e.items() if k != "_same"} for e in out.values()
            if not e["_same"] or every or set(e["civs"]) <= _CHRONICLES_CIVS]


# Units whose every civ version is a Look, not only the renamed ones (#157):
# the Trade Cog, Transport Ship and Fishing Ship.
_EVERY_LOOK_CLASSES = frozenset({2, 20, 21})


def copy_task_art(src, dst) -> None:
    """Each task's art, by position, when both units have the same tasks (a
    civ's version of a unit does: the Chronicles Fishing Ship fishes in its
    own art)."""
    if src.bird is None or dst.bird is None or \
            [t.action_type for t in src.bird.tasks] != [t.action_type for t in dst.bird.tasks]:
        return
    for st, dt in zip(src.bird.tasks, dst.bird.tasks):
        for f in _TASK_ART:
            setattr(dt, f, getattr(st, f))


def _apply_unit_skin(dat: DatFile, civ_index: int, spec: dict,
                     extra_unit_strings: list | None) -> bool:
    # By vanilla name, and as shipped: a replaced slot keeps its vanilla name.
    src = skin_source_civ(dat, spec["source_civ"])
    if src is None:
        print(f"       WARNING: {spec['name']}: no {spec['source_civ']} civ in this DAT — skipped")
        return True
    units = dat.civs[civ_index].units
    for uid in spec["units"]:
        dst, ref = units[uid], src.units[uid]
        if dst is None or ref is None:
            continue
        copy_unit_skin(ref, dst)
    _name_chronicles_units(dat, civ_index, spec, {}, None, extra_unit_strings)
    cmds = []
    for uid, pct in spec.get("attack_bonus", {}).items():
        for atk in units[uid].type_50.attacks:
            cmds.append(EffectCommand(type=EC_MULTIPLY, a=uid, b=-1, c=9,
                                      d=float((atk.class_ << 8) | (100 + pct))))
    if cmds:
        _add_auto_fire_tech(dat, civ_index, cmds, name=f"C-Bonus, {spec['name']} attack")
    print(f"       {spec['name']}: skin from {spec['source_civ']} on units {spec['units']}"
          + (f", +{list(spec['attack_bonus'].values())[0]}% attack" if cmds else ""))
    return True


def _name_chronicles_units(dat: DatFile, civ_index: int, spec: dict, seen: dict,
                           extra_strings: list | None,
                           extra_unit_strings: list | None) -> None:
    """Give an unlocked Chronicles unit, its elite form and its elite-upgrade
    tech our own name/tooltip strings (see CHRONICLES_UNIT_POOL_OFFSET).

    Only this civ's copies are touched: the units are per-civ data, and the
    elite tech is the copy _allocate_tech made (`seen[original]`).
    """
    units = dat.civs[civ_index].units
    for uid, name in spec["names"].items():
        u = units[uid] if uid < len(units) else None
        if u is None:
            continue
        sid = CHRONICLES_SIDS[("unit", uid)]
        _OWN_STRING_NAMES[sid]  = name
        u.language_dll_name     = sid
        u.language_dll_creation = _creation_sid(sid)
        u.language_dll_help     = _help_sid(sid)
        if extra_unit_strings is not None:
            where = ""
            if u.creatable and u.creatable.train_locations:
                where = _TRAIN_BUILDING_NAMES.get(u.creatable.train_locations[0].unit_id, "")
            extra_unit_strings.append({
                "sid": sid, "name": name, "desc_sid": _help_sid(sid),
                "help_text": format_unit_tooltip_help(
                    u, name, extra=f"Trainable at {where}." if where else ""),
                "ext_sid": _extended_tooltip_sid(sid),
                "ext_text": format_unit_extended_tooltip(u, name, tag="Chronicles unit"),
            })
    if not spec.get("elite_tech"):
        return
    elite_tid, elite_name = spec["elite_tech"]
    new_tid = seen.get(elite_tid)
    if new_tid is None or new_tid == elite_tid:
        return
    sid = CHRONICLES_SIDS[("tech", elite_tid)]
    tech = dat.techs[new_tid]
    tech.language_dll_name        = sid
    tech.language_dll_description = sid + 1000
    tech.language_dll_help        = sid + 21000
    tech.language_dll_tech_tree   = sid + 150000
    if extra_strings is not None:
        extra_strings.append({"sid": sid, "name": elite_name})

# Mining Camp tech IDs (vanilla AoE2 DE) — the four techs the Bohemians get
# for free.  Vanilla implements this inside the Bohemian tech-tree effect (803)
# rather than as a civ tech; we mirror the Burmese free-lumberjack tech (645)
# and use a civ-owned auto-fire tech instead, which is what bonus 404 needs.
_MINING_CAMP_TECHS = [55, 182, 278, 279]   # Gold/Gold Shaft/Stone/Stone Shaft Mining

# Elephant unit IDs — every trainable unit carrying elephant armour class 5,
# base and elite, plus our Royal Battle Elephant (1180, bonus 309).  The
# Sannahya (2390/2391, Chronicles, unlocked by card 454) was missing until
# 2026-10-08.  Campaign heroes on class 5 are left out.
_ELEPHANT_UNITS = [239, 558, 873, 875, 1120, 1122, 1132, 1134, 1744, 1746, 1180,
                   2390, 2391]

# Farmer unit IDs and their work-rate multipliers (from KM source)
_FARMER_WORK_RATES = [(214, 1.23), (259, 1.23), (50, 1.15), (1187, 1.15)]

# Foot archer unit IDs (unitClasses["footArcher"] from KM civbuilder.cpp line 130)
_FOOT_ARCHER_UNITS = [
    4, 8, 24, 73, 185, 492, 530, 559,      # Archer line + Longbow/ChuKoNu/Crossbow/Slinger/Arbalest variants
    763, 765, 866, 868, 1129, 1131,         # Plumed, Genoese, Rattan (base + elite)
    1800, 1802, 1968, 1970,                 # Composite Bowman, Fire Archer (base + elite)
]
_SKIRMISHER_UNITS = [6, 7, 1155]   # Skirmisher, Elite Skirmisher, Imperial Skirmisher

# Feudal Knight unit ID (reuses Ekeshik slot 1262 per KM convention)
_FEUDAL_KNIGHT  = 1262
_KNIGHT         = 38

# Farm unit IDs and their variants (for 2×2 farm resizing)
_FARM_UNITS = [50, 357, 1187, 1188, 1193, 1194, 1195]

# ── Elite-tier "next step" units (bonuses 308/309/310) ───────────────────────
# KM repurposes unused/spare vanilla unit slots for these rather than growing
# every civ's unit array. Verified present (non-None) in the DE dat via
# inspection: 1179/1180/1181 are disguised camel-scout leftovers
# (HLELAIDISGUISED/HLELAI/HLETRIEN); 1113/1114 are an unused duplicate pair of
# the Heavy Scorpion projectile. Source: fritz-net/AoE2-Civbuilder
# civbuilder.cpp "Create Royal Lancer/Royal Battle Elephant/Imperial Scorpion".
_SCORPION                     = 279
_HEAVY_SCORPION               = 542
_IMP_SCORPION                 = 1179   # spare slot HLELAIDISGUISED
_IMP_SCORPION_PROJECTILE      = 1113   # spare slot "Projectile Heavy Scorpion"
_IMP_SCORPION_PROJECTILE_FIRE = 1114   # spare slot "Projectile Heavy Scorpion (Fire)"

_BATTLE_ELEPHANT       = 1132
_ELITE_BATTLE_ELEPHANT = 1134
_ROYAL_ELEPHANT        = 1180   # spare slot HLELAI

_STEPPE_LANCER       = 1370
_ELITE_STEPPE_LANCER = 1372
_ROYAL_LANCER        = 1181   # spare slot HLETRIEN

# What each card's unit is, in the tree editor's terms: the stats its setup
# writes over the unit it copies, its upgrade's price, and its look.  The cards
# and the tree's suggested upgrades (added_lines.suggested_upgrades) read this
# one table.  The Imperial Scorpion's stronger pass-through bolts (projectile
# 1113) are the card's alone: a tree tier can't edit a projectile.
CARD_UPGRADE_UNITS: dict[int, dict] = {
    308: {"from": _HEAVY_SCORPION, "name": "Imperial Scorpion",
          "edits": {"hp": 60, "attack": 18},
          "upgrade": {"cost": {"food": 1200, "wood": 1000}, "time": 150}},
    309: {"from": _ELITE_BATTLE_ELEPHANT, "name": "Royal Battle Elephant",
          "edits": {"hp": 330, "attack": 15, "pierce": 4},
          "upgrade": {"cost": {"food": 1200, "gold": 1000}, "time": 200}},
    310: {"from": _ELITE_STEPPE_LANCER, "name": "Royal Lancer",
          "edits": {"hp": 100, "attack": 13}, "appearance": 1268,      # the Cuman Chief
          "upgrade": {"cost": {"food": 1200, "gold": 900}, "time": 100}},
}

# Vanilla hotkey IDs for the predecessor tech at the same building/button slot.
# AoE2 DE's hotkey binding is keyed per-tech (not per button position), so the
# "next tier" research must reuse its predecessor's hot_key_id for the S/D
# shortcuts to keep working once the button is occupied by our new tech.
_HEAVY_SCORPION_HOTKEY       = 18244
_ELITE_BATTLE_ELEPHANT_HOTKEY = 18299
_ELITE_STEPPE_LANCER_HOTKEY  = 18402

_RES_NAMES = {0: "food", 1: "wood", 2: "stone", 3: "gold"}


def _format_cost_text(unit) -> str:
    """'55 gold' / '95 food, 85 gold' — for the manual flavor-text cost line.

    Distinct from the engine-substituted <cost> token (which AoE2 fills in
    automatically inside <b>...<b> (<cost>) lines) — this is the SECOND,
    human-readable line vanilla-style tooltips also carry. Pattern source:
    ~/Sites/aoe2/build.py's Elite Budget Knight tooltip — confirmed working
    in-game — "Train <b>Elite Budget Knight<b> (<cost>) \\n95 HP | 12 attack
    | 1/2 armor. Cost: 55 gold. Trainable at Castle and Krepost."
    """
    if not unit.creatable:
        return ""
    parts = [f"{rc.amount} {_RES_NAMES.get(rc.type, '?')}"
             for rc in unit.creatable.resource_costs if rc.flag == 1 and rc.amount > 0]
    return ", ".join(parts)


def format_unit_tooltip_help(unit, name: str, verb: str = "Train",
                             extra: str = "") -> str:
    """Build a unit tooltip for language_dll_help.

    Format verified byte-for-byte against the user's own CONFIRMED-WORKING
    build.py output (Elite Budget Knight, actually shipped and playtested
    "dozens of times" — id 105821 in the real built mod):
        'Train <b>Elite Budget Knight<b> (<cost>) \\n95 HP | 12 attack | 1/2
        armor. Cost: 55 gold. Trainable at Castle and Krepost.'

    An earlier revision of this function instead matched a real VANILLA
    unit's tooltip (Mameluke, id 26103) — verb "Create", no space before
    "\\n", plus a trailing "<hp> <attack> <armor> <piercearmor> <range>"
    token line. That change did NOT fix the blank Gendarme tooltip it was
    meant to address, and turned out to directly contradict the actual
    confirmed-working reference for CUSTOM (non-vanilla) units — vanilla's
    own tooltip format is evidently not the right thing to copy here.
    Reverted to match build.py exactly: verb "Train", space kept before
    "\\n", no trailing token line.

    `extra` appends free-form text (e.g. "Trainable at Castle and Krepost.").
    <cost> is an engine token, auto-substituted by AoE2 itself.
    """
    melee = getattr(unit.type_50, "displayed_melee_armour", None) if unit.type_50 else None
    pierce = getattr(unit.creatable, "displayed_pierce_armour", None) if unit.creatable else None
    attack = getattr(unit.type_50, "displayed_attack", None) if unit.type_50 else None
    armor_text = f"{melee if melee is not None else 0}/{pierce if pierce is not None else 0}"
    cost_text = _format_cost_text(unit)
    line2 = f"{unit.hit_points} HP | {attack if attack is not None else 0} attack | {armor_text} armor."
    if cost_text:
        line2 += f" Cost: {cost_text}."
    if extra:
        line2 += f" {extra}"
    return f"{verb} <b>{name}<b> (<cost>) \\n{line2}"


def format_unit_extended_tooltip(unit, name: str, tag: str = "", desc: str = "") -> str:
    """Build the Castle train-button EXTENDED hover tooltip (name+21000).

    This is a SEPARATE string slot from format_unit_tooltip_help's name+
    100000 entry — see _extended_tooltip_sid's docstring for how this was
    discovered (the user's confirmed-working Elite Budget Knight showed
    EXACTLY this text in-game, not the name+100000 one). Matches build.py's
    own format precisely: verb "Create" (not "Train" — different from
    format_unit_tooltip_help), no "Cost:" breakdown line, ends with a
    bracketed tag instead (e.g. "[Budget Bois unique unit]").
    `desc` appends the wizard's custom description after the tag line.
    """
    melee = getattr(unit.type_50, "displayed_melee_armour", None) if unit.type_50 else None
    pierce = getattr(unit.creatable, "displayed_pierce_armour", None) if unit.creatable else None
    attack = getattr(unit.type_50, "displayed_attack", None) if unit.type_50 else None
    armor_text = f"{melee if melee is not None else 0}/{pierce if pierce is not None else 0}"
    line2 = f"{unit.hit_points} HP | {attack if attack is not None else 0} attack | {armor_text} armor."
    if tag:
        line2 += f" [{tag}]"
    if desc:
        line2 += f"\\n{desc}"
    return f"Create <b>{name}<b> (<cost>) \\n{line2}"


# Attributes that place a unit on a button rather than change it: the Imperial
# Scorpion takes the Heavy Scorpion's button through the upgrade already.
_PLACEMENT_ATTRS = (42, 43, 158)


def _extend_to_imperial_scorpion(dat: DatFile) -> int:
    """Copy every stat command aimed at the Heavy Scorpion onto the Imperial
    Scorpion, in the same effect.  Chemistry, Rocketry, Ballistas, Double
    Crossbow and the gold discount all name 279 and 542 by id, so the upgrade
    lost them (#92).  Global effects are safe to extend: only a civ that can
    research the upgrade ever fields unit 1179.  Idempotent, so every civ
    with the upgrade in a multi-civ build can run it."""
    added = 0
    for eid in sorted({t.effect_id for t in dat.techs if 0 <= t.effect_id < len(dat.effects)}):
        eff = dat.effects[eid]
        new = [EffectCommand(type=c.type, a=_IMP_SCORPION, b=c.b, c=c.c, d=c.d)
               for c in eff.effect_commands
               if c.type in (EC_SET, EC_ADD, EC_MULTIPLY) and int(c.a) == _HEAVY_SCORPION
               and int(c.c) not in _PLACEMENT_ATTRS]
        new = [c for c in new if not _already_targets(eff, c)]
        if new:
            eff.effect_commands = [*eff.effect_commands, *new]
            added += len(new)
    return added


def _setup_imperial_scorpion_unit(dat: DatFile) -> None:
    """Write Imperial Scorpion unit data into slot 1179 for every civ.

    Matches civ.Units[UNIT_IMP_SCORPION] = civ.Units[542] in KM's civbuilder.cpp,
    plus the buffed projectile pair (1113/1114). Identical for every civ — only
    the upgrade tech (civ-specific, added by the caller) decides who can
    actually research their way into fielding one.
    """
    # Idempotency guard — multiple civs with bonus 308 each call this; only
    # the first call needs to do work since the result is identical for all civs.
    if dat.civs[0].units[_IMP_SCORPION] is not None and dat.civs[0].units[_IMP_SCORPION].name == "IMPBAL":
        return
    for civ in _every_civ(dat):           # kept originals too (_original_civs)
        src = civ.units[_HEAVY_SCORPION]
        if src is None:
            continue
        u = deepcopy(src)
        u.id = _IMP_SCORPION
        # See km_custom_uu.py's identical fix — base_id/copy_id aren't reset
        # by deepcopy and would otherwise keep pointing at the predecessor
        # unit (Heavy Scorpion, 542). Not known to be hero/campaign-linked
        # like Gendarme's base, but reset for consistency/correctness.
        u.base_id = _IMP_SCORPION
        u.copy_id = _IMP_SCORPION
        u.name = "IMPBAL"
        # Without these, the unit keeps showing "Heavy Scorpion" (the
        # predecessor's inherited dll fields) everywhere in the UI even
        # after a successful upgrade — same bug class as km_custom_uu's
        # units, fixed there first.
        # creation/help MUST sit at name+1000/name+100000 — this is the
        # vanilla engine convention the Castle hover-tooltip actually keys
        # off (see _creation_sid/_help_sid docstring). language_dll_hotkey_text
        # deliberately left untouched — same reasoning as km_custom_uu.py.
        u.language_dll_name     = IMP_SCORPION_NAME_SID
        u.language_dll_help     = _help_sid(IMP_SCORPION_NAME_SID)
        u.language_dll_creation = _creation_sid(IMP_SCORPION_NAME_SID)
        e = CARD_UPGRADE_UNITS[308]["edits"]
        u.hit_points = e["hp"]
        if u.type_50:
            u.type_50.displayed_attack = e["attack"]
            for atk in u.type_50.attacks:
                if atk.class_ == 3:   # ranged/pierce damage class
                    atk.amount = e["attack"]
            u.type_50.projectile_unit_id = _IMP_SCORPION_PROJECTILE
        if u.creatable:
            u.creatable.secondary_projectile_unit = _IMP_SCORPION_PROJECTILE
        u.enabled = 0
        civ.units[_IMP_SCORPION] = u

        for proj_id, label in ((_IMP_SCORPION_PROJECTILE, "Projectile Imperial Scorpion"),
                                (_IMP_SCORPION_PROJECTILE_FIRE, "Projectile Imperial Scorpion (Fire)")):
            p = civ.units[proj_id]
            if p is None or p.type_50 is None:
                continue
            p.name = label
            p.type_50.displayed_attack = 14
            for atk in p.type_50.attacks:
                if atk.class_ == 3:
                    atk.amount = 14


def _setup_royal_battle_elephant_unit(dat: DatFile) -> None:
    """Write Royal Battle Elephant unit data into slot 1180 for every civ.

    Matches civ.Units[UNIT_ROYAL_ELEPHANT] = civ.Units[1134] in KM's source.
    KM left the cosmetic graphic overrides commented out ("seem wrong"), so we
    keep Elite Battle Elephant's graphics as-is, same as upstream.
    """
    # Idempotency guard — only run once per DAT regardless of how many civs
    # have bonus 309.
    if dat.civs[0].units[_ROYAL_ELEPHANT] is not None and dat.civs[0].units[_ROYAL_ELEPHANT].name == "RBATELE":
        return
    for civ in _every_civ(dat):           # kept originals too (_original_civs)
        src = civ.units[_ELITE_BATTLE_ELEPHANT]
        if src is None:
            continue
        u = deepcopy(src)
        u.id = _ROYAL_ELEPHANT
        u.base_id = _ROYAL_ELEPHANT
        u.copy_id = _ROYAL_ELEPHANT
        u.name = "RBATELE"
        u.language_dll_name     = ROYAL_ELEPHANT_NAME_SID
        u.language_dll_help     = _help_sid(ROYAL_ELEPHANT_NAME_SID)
        u.language_dll_creation = _creation_sid(ROYAL_ELEPHANT_NAME_SID)
        e = CARD_UPGRADE_UNITS[309]["edits"]
        u.hit_points = e["hp"]
        if u.type_50:
            u.type_50.displayed_attack = e["attack"]
            for atk in u.type_50.attacks:
                if atk.class_ == 4:   # melee damage class
                    atk.amount = e["attack"]
            for arm in u.type_50.armours:
                if arm.class_ == 3:   # pierce armour class
                    arm.amount = e["pierce"]
        if u.creatable:
            u.creatable.displayed_pierce_armour = e["pierce"]
        u.enabled = 0
        civ.units[_ROYAL_ELEPHANT] = u


def _setup_royal_lancer_unit(dat: DatFile) -> None:
    """Write Royal Lancer unit data into slot 1181 for every civ.

    Matches civ.Units[UNIT_ROYAL_LANCER] = civ.Units[1372] in KM's source,
    including the Cuman Chief graphic reskin (graphic IDs 10508-10513 are
    vanilla DE assets, verified present in the dat).
    """
    # Idempotency guard — only run once per DAT regardless of how many civs
    # have bonus 310.
    if dat.civs[0].units[_ROYAL_LANCER] is not None and dat.civs[0].units[_ROYAL_LANCER].name == "RSLANCER":
        return
    for civ in _every_civ(dat):           # kept originals too (_original_civs)
        src = civ.units[_ELITE_STEPPE_LANCER]
        if src is None:
            continue
        u = deepcopy(src)
        u.id = _ROYAL_LANCER
        u.base_id = _ROYAL_LANCER
        u.copy_id = _ROYAL_LANCER
        u.name = "RSLANCER"
        u.language_dll_name     = ROYAL_LANCER_NAME_SID
        u.language_dll_help     = _help_sid(ROYAL_LANCER_NAME_SID)
        u.language_dll_creation = _creation_sid(ROYAL_LANCER_NAME_SID)
        e = CARD_UPGRADE_UNITS[310]["edits"]
        u.hit_points = e["hp"]
        u.standing_graphic = (10510, 10511)
        u.dying_graphic = 10509
        if u.type_50:
            u.type_50.displayed_attack = e["attack"]
            u.type_50.attack_graphic = 10508
            for atk in u.type_50.attacks:
                if atk.class_ == 4:   # melee damage class
                    atk.amount = e["attack"]
        if u.dead_fish:
            u.dead_fish.walking_graphic = 10513
        u.enabled = 0
        civ.units[_ROYAL_LANCER] = u


def _card_upgrade_costs(bonus_id: int) -> list[tuple[int, int]]:
    res = {"food": 0, "wood": 1, "stone": 2, "gold": 3}
    return [(res[r], a) for r, a in CARD_UPGRADE_UNITS[bonus_id]["upgrade"]["cost"].items()]


def _add_upgrade_tier_tech(dat: DatFile, civ_index: int, *, name: str,
                           from_units: list[int], to_unit: int,
                           prereq_tech: int, location: int, button: int,
                           research_time: int, icon_id: int,
                           costs: list[tuple[int, int]],
                           hot_key_id: int, name_sid: int) -> int:
    """Create a civ-owned "next tier" unit-upgrade tech (KM Royal/Imperial pattern).

    Upgrades both from_units (e.g. base + elite tier) into to_unit, gated on
    prereq_tech (the elite/make-avail tech), reusing the predecessor's
    building/button slot — exactly one of the unit-line techs sharing that
    button is ever active for a given civ, so this never collides in-game.
    Returns the new tech ID.

    name_sid is an EXISTING vanilla id from CAMPAIGN_STRING_POOL; description/
    help/tech-tree ids are all DERIVED from it via the fixed vanilla offset
    convention (_creation_sid/_help_sid/_tech_tree_sid) — NOT independent pool
    slots. The Castle hover tooltip turned out to key off this exact
    arithmetic relationship, not just "any pre-existing id" (see those
    helpers' docstring for how this was confirmed).
    """
    eff = Effect(
        name=name,
        effect_commands=[
            EffectCommand(type=EC_UPGRADE, a=fu, b=to_unit, c=-1, d=0.0)
            for fu in from_units
        ],
    )
    eff_id = _append_effect(dat, eff)
    tech = _make_tech(
        name=name, effect_id=eff_id, civ_index=civ_index,
        age_req=prereq_tech, location=location, button=button,
        research_time=research_time, icon_id=icon_id,
        lang_name=name_sid, lang_desc=_creation_sid(name_sid),
        lang_help=_help_sid(name_sid), lang_tech_tree=_tech_tree_sid(name_sid),
        hot_key_id=hot_key_id,
    )
    n = min(len(costs), 3)
    tech.resource_costs = tuple(
        ResearchResourceCost(type=t, amount=a, flag=1) for t, a in costs[:n]
    ) + tuple(ResearchResourceCost(type=-1, amount=0, flag=0) for _ in range(3 - n))
    # _make_tech defaults repeatable=0, but every comparable vanilla "next
    # tier" upgrade tech (Paladin, Elite Battle Elephant, Elite Steppe
    # Lancer) has repeatable=1. Without it the engine appears to evaluate
    # this tech's eligibility once and never reconsider it — exactly the
    # bug behind Royal Battle Elephant never showing a button even after
    # its prerequisite (Elite Battle Elephant) completes via a free-tech
    # bonus fired well after this tech was created. Same class of fix as
    # _append_unique_tech_stubs' repeatable=1 override below.
    tech.repeatable = 1
    _append_tech(dat, tech)
    return len(dat.techs) - 1


def _free_tech_cmds(tech_ids: list[int]) -> list[EffectCommand]:
    """EffectCommands to zero all costs and research time for given tech IDs."""
    cmds = []
    for tid in tech_ids:
        for res in range(4):
            cmds.append(EffectCommand(type=EC_TECH_COST, a=tid, b=res, c=0, d=0.0))
        cmds.append(EffectCommand(type=EC_TECH_TIME, a=tid, b=-1, c=0, d=0.0))
    return cmds


def _add_auto_fire_tech(dat: DatFile, civ_index: int, cmds: list[EffectCommand],
                        age_req: int = -1, name: str = "C-Bonus",
                        reqs: tuple[int, ...] | None = None) -> int:
    """Append a civ-owned auto-fire tech+effect with given commands; its id.

    `reqs` replaces the single age gate with several prerequisites, all
    required — vanilla's start-resource bonuses wait on 639 "Town Center
    Spawn" and 307 "Shadow TC Annex", then a second tech on the first."""
    eff = Effect(name=name, effect_commands=cmds)
    dat.effects.append(eff)
    eff_id = len(dat.effects) - 1
    tech = _make_tech(name=name, effect_id=eff_id,
                      civ_index=civ_index, age_req=age_req)
    # _make_tech defaults repeatable=0, but vanilla's own free-tech auto-fire
    # wrappers (e.g. Bulgarians' tech 693, Lithuanians'/Poles' 790/791) are
    # all repeatable=1 — matches the same fix applied to the "next tier"
    # upgrade techs themselves in _add_upgrade_tier_tech.
    tech.repeatable = 1
    if reqs:
        tech.required_techs = tuple(list(reqs)[:6] + [-1] * (6 - min(len(reqs), 6)))
        tech.required_tech_count = min(len(reqs), 6)
    dat.techs.append(tech)
    return len(dat.techs) - 1


def _set_relic_cost(tech, n: int) -> None:
    """Make an auto-fire tech wait for `n` relics, as the Lithuanians' 699-702
    do: a first cost slot of (resource 7, n, flag 1), the rest empty."""
    import custom_bonus
    costs = list(tech.resource_costs)
    first = deepcopy(costs[0])
    first.type, first.amount, first.flag = custom_bonus.RELIC_RESOURCE, n, 1
    tech.resource_costs = tuple([first] + [_empty_cost(c) for c in costs[1:]])


def _empty_cost(c):
    c = deepcopy(c)
    c.type, c.amount, c.flag = -1, 0, 0
    return c


_UT_EFFECT_CHUNK = 180


def _split_oversized_ut(dat: DatFile, civ_index: int, ut_tid: int | None) -> int:
    """Keep a UT's effect under the engine's ~189-command cap by moving the
    overflow into hidden auto-fire techs that require the UT.

    The vanilla shape: Imperial Nomads (641) is a Mongol auto-fire tech that
    requires the Mongol UT, and Thalassocracy chains three more off the Malay
    UT.  Chunks keep their order, so an add-then-multiply on one stat still
    applies in that order.  Returns how many techs now carry the UT (1 = no
    split was needed).
    """
    if ut_tid is None or not 0 <= ut_tid < len(dat.techs):
        return 0
    ut = dat.techs[ut_tid]
    if not 0 <= ut.effect_id < len(dat.effects):
        return 0
    cmds = list(dat.effects[ut.effect_id].effect_commands)
    if len(cmds) <= _UT_EFFECT_CHUNK:
        return 1
    dat.effects[ut.effect_id].effect_commands = cmds[:_UT_EFFECT_CHUNK]
    parts = 1
    for start in range(_UT_EFFECT_CHUNK, len(cmds), _UT_EFFECT_CHUNK):
        dat.effects.append(Effect(name=f"{ut.name} (cont.)",
                                  effect_commands=cmds[start:start + _UT_EFFECT_CHUNK]))
        tech = _make_tech(name=f"{ut.name} (cont.)", effect_id=len(dat.effects) - 1,
                          civ_index=civ_index, age_req=ut_tid)
        # A trickle in the spilled half needs the same flag the UT has (quirk 1).
        tech.repeatable = ut.repeatable
        dat.techs.append(tech)
        parts += 1
    return parts


def _upgrade_line(neighbours: dict[int, set[int]], unit_id: int) -> set[int]:
    """unit_id plus everything an EC_UPGRADE chain connects it to.

    Deliberately includes alternate upgrades (Knight line reaches Savar, Militia
    line reaches Legionary) — a civ that has one wants the bonus on it too, and
    one that doesn't never trains it.
    """
    seen, stack = {unit_id}, [unit_id]
    while stack:
        for nxt in neighbours.get(stack.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


# ── Generating buildings (custom effect "trickle") ───────────────────────────
# The Feitoria generates with action-151 tasks, each scaled by a civ resource
# (205-208): a civ whose resource is 0 makes nothing.  Generate tasks only run
# if they are on civ 0, in unit_headers AND on every civ's unit
# (llm/known_limitations.md), so they can't belong to one civ — the resource
# does.  A card's buildings get one task per resource, scaled by a resource of
# their own from _TRICKLE_RESOURCES, at 1 per minute; the card ADDS its rate
# to that resource for its own civ (a team bonus: for each ally).  Civs that
# give the same buildings different rates each set their own.
#
# The rate assumes work_value_1 is per second, from the Mint in Unhinged
# Empires' build.py (0.333 x resource 1.0 ~= 20 gold a minute) — unmeasured
# here; in-game check owed.
#
# "Unused Resource 103-133" in the UGC guide's table: unreferenced by any
# effect, task, cost or storage in the shipped DAT and 0 for every civ
# (checked 2026-10-24; re-checked per build below).
# Aura tasks (#103): the Caravanserai's is the template (action 155); the
# fields that make one aura are set per card.  combat_level_flag bits: 1 =
# multiply, 2 = circular, 4 = show the range, 32 = the advanced range
# indicator (UGC xsAddAura constants); target_diplomacy 1 = your own units.
# Ours are 2+4+32 as the Three Kingdoms heroes' (39 with multiply): without 2
# the range is the Caravanserai's square box (qa_32, 2026-12-02).
# The aura's button in the unit panel: gather_type is its icon
# (custom_bonus.AURA_STATS "icon") and the two Wwise sound fields hold its
# hover text's string id (XS: cTaskAttrGatheringSoundInt32 / DepositSoundInt32),
# on the aura's FIRST task only — the game's twin tasks carry 0, or the panel
# shows one button per task.  Copied as they were, every aura of ours showed
# the Caravanserai's speed foot and "Nearby Trade units move faster".
_AURA_ACTION = 155
_CARAVANSERAI = 1754
_AURA_MULTIPLY, _AURA_SHOWN = 1, 2 | 4 | 32
# Combat Ability bit 64 turns every aura on the unit inward, to boost itself
# (the Monaspa; the Hoplites, Hippeus and Pattiyodha ship with it): the bit is
# the unit's, not a task's, so a card's aura there reached the unit, not the
# villagers it named (#174).  Ours point outward, so a unit taking one drops
# its own inward auras and the bit.
_SELF_AURA_BIT = 64


def aura_aims(target: dict, line_of, resolve) -> list[tuple[int, int]]:
    """(class, unit) pairs an aura's tasks aim at: the affected group's
    classes, then its units."""
    import custom_bonus
    aff_classes, aff_ids = custom_bonus._target_selectors(target, line_of, resolve)
    return [(c, -1) for c in aff_classes] + [(-1, u) for u in sorted(aff_ids)]


def aura_string(dat: DatFile, civ_index: int, aura: dict) -> int:
    """A string id for this aura's hover text, written by every build route
    (apply_civ_with_overrides moves it into extra_unit_strings)."""
    import custom_bonus
    sid = _editor_sid(dat)
    text = custom_bonus.aura_tooltip(aura)
    _OWN_STRING_NAMES[sid] = text
    pending = getattr(dat, "_ef_aura_strings", None)
    if pending is None:
        pending = dat._ef_aura_strings = {}
    pending.setdefault(civ_index, []).append({"sid": sid, "name": text})
    return sid


def add_aura_tasks(unit, template, aura: dict, aims, sid: int | None = None, gate: int = -1) -> None:
    """Append one aura task per aim to `unit` (custom_bonus.norm_aura's
    shape): its stat, amount, range and whose units it reaches; the first
    carries the panel button (its icon, and `sid`'s text).  `gate` is the
    resource that holds it back (_aura_gate); -1 runs whenever the unit's
    auras do.  Doesn't touch the switch (Combat Ability bit 32)."""
    import custom_bonus
    enemy = aura.get("who") == "enemy"
    value, mult = custom_bonus.aura_task_value(aura["stat"], float(aura["value"]), enemy)
    icon = custom_bonus.AURA_STATS[aura["stat"]].get("icon", 0)
    tasks = unit.bird.tasks
    for k, (cls, uid) in enumerate(aims):
        t = deepcopy(template)
        shown = k == 0 and sid is not None
        t.gather_type = icon if shown else 0
        t.wwise_resource_gathering_sound_id = t.wwise_resource_deposit_sound_id = sid if shown else 0
        t.id = len(tasks)
        t.class_id, t.unit_id = cls, uid
        t.work_value_1 = value
        t.work_value_2 = 1.0                              # one unit in range turns it on
        t.work_range = float(aura["range"])
        t.search_wait_time = float(custom_bonus.AURA_STATS[aura["stat"]]["attr"])
        t.combat_level_flag = _AURA_SHOWN | (_AURA_MULTIPLY if mult else 0)
        t.target_diplomacy = custom_bonus.AURA_WHO["enemy" if enemy else "own"]
        t.enabled = gate
        tasks.append(t)


def drop_dormant_auras(unit) -> None:
    """Sources often carry auras the game keeps switched off — the Town
    Center's +15 HP/min, a Chu Ko Nu's hero aura.  Bit 32 wakes all of them,
    so a unit that lacks it drops them before ours go on."""
    import custom_bonus
    ca = int(unit.type_50.break_off_combat or 0)
    if ca & custom_bonus._AURA_BIT and not ca & _SELF_AURA_BIT:
        return
    if ca & _SELF_AURA_BIT:
        print(f"       Unit {unit.id}: its own auras boosted itself (Combat Ability 64); "
              "they give way to the new one, which reaches the units it names (#174)")
    unit.bird.tasks[:] = [t for t in unit.bird.tasks if t.action_type != _AURA_ACTION]
    for k, t in enumerate(unit.bird.tasks):
        t.id = k
    unit.type_50.break_off_combat = ca & ~_SELF_AURA_BIT


def _aura_template(dat: DatFile):
    units = dat.civs[0].units
    u = units[_CARAVANSERAI] if _CARAVANSERAI < len(units) else None
    return next((t for t in (u.bird.tasks if u is not None and u.bird else ())
                 if t.action_type == _AURA_ACTION), None)


# Aura gates (#201).  A task's `enabled` names a player resource, and the task
# runs only while that resource isn't 0.  The game holds an aura back this way
# beside one that runs from the start — the Fortified Outpost ships with bit 32
# and a task on 560, which Ends of the World sets to 1 — and swaps one aura
# for another: Agoge sets 522 to 0 and 523 to 1 (the Hoplite's), Leaf-Headed
# Shafts 561/562 (the Pattiyodha's).  So a card's aura gets a gate its tech
# sets to 1, and the unit carries bit 32 from the start: no ADD, which on a
# unit that already had the bit (a unique unit's own aura) carried into bit
# 64 and turned every aura inward.  An aura the unit already has, of the same
# stat on the same side — its own, or the unique unit's trait — gets a gate
# that starts at 1 for this civ, and the card sets it to 0: the card is the
# truth, stronger or weaker (the user, 2026-12-13).  Cards don't replace
# each other.  The gates come from the trickle's unused resources.
# Per civ (#205): a player's resources are its own, only this civ's techs set
# its gates (a team bonus can't carry an aura), and the tasks are on this
# civ's units only, so another civ may use the same resource for its own.
# Mod-wide, the 31 ran out at the 16th civ with two aura cards, and every aura
# after that ran from the Dark Age.  The trickle's are mod-wide (its task is on
# every civ's unit), so it keeps clear of every civ's gates (_ef_res_gates).
def _aura_gate(dat: DatFile, civ_index: int, start: float) -> int | None:
    """A spare resource for an aura gate, `start` for this civ; None when
    this civ has used them all."""
    gates = getattr(dat, "_ef_res_gates", None)
    if gates is None:
        gates = dat._ef_res_gates = set()
    by_civ = getattr(dat, "_ef_civ_gates", None)
    if by_civ is None:
        by_civ = dat._ef_civ_gates = {}
    mine = by_civ.setdefault(civ_index, set())
    taken = mine | set((getattr(dat, "_ef_trickle", None) or {}).values())
    # Another civ's gate starts at 1 on that civ; any other start is the game's.
    r = next((r for r in _TRICKLE_RESOURCES if r not in taken
              and all(r < len(c.resources) and (c.resources[r] == 0 or r in by_civ.get(i, ()))
                      for i, c in enumerate(dat.civs))), None)
    if r is None:
        return None
    gates.add(r)
    mine.add(r)
    dat.civs[civ_index].resources[r] = float(start)
    return r


def _aura_side(t) -> tuple[int, bool]:
    """(stat attribute, on enemies) of an aura task."""
    import custom_bonus
    return int(t.search_wait_time), t.target_diplomacy == custom_bonus.AURA_WHO["enemy"]


def aura_tasks_to_replace(unit, stat_attr: int, enemy: bool) -> list:
    """The ungated aura tasks of `unit` a card's aura of this stat and side
    replaces (the game's gated ones it leaves alone)."""
    return [t for t in (unit.bird.tasks if unit.bird else ()) if t.action_type == _AURA_ACTION
            and t.enabled == -1 and _aura_side(t) == (stat_attr, enemy)]


def aura_yield_to_cards(dat: DatFile, civ_index: int, uid: int, tasks: list) -> bool:
    """A unique unit's own aura `tasks` on `uid` (written after the cards)
    give way to a card's aura of the same stat and side: they get a gate that
    starts at 1, and each such card's tech sets it to 0.  True when one did."""
    if not tasks:
        return False
    side = _aura_side(tasks[0])
    ons = [on for stat, enemy, on in (getattr(dat, "_ef_aura_cards", None) or {}).get((civ_index, uid), ())
           if (stat, enemy) == side and on is not None]
    if not ons:
        return False
    shared = getattr(dat, "_ef_aura_yield", None)          # one gate for the line (base, elite)
    if shared is None:
        shared = dat._ef_aura_yield = {}
    key = (civ_index, side, tuple(sorted(ons)))
    off = shared.get(key) or _aura_gate(dat, civ_index, 1.0)
    if off is None:
        print("       WARNING: aura: no spare resource left to switch the unit's own aura off — both run")
        return False
    shared[key] = off
    for t in tasks:
        t.enabled = off
    for t in dat.techs:
        if t.civ != civ_index or not 0 <= t.effect_id < len(dat.effects):
            continue
        cmds = dat.effects[t.effect_id].effect_commands
        if any(c.type == 1 and int(c.a) in ons and int(c.b) == 0 and c.d == 1.0 for c in cmds) \
                and not any(c.type == 1 and int(c.a) == off for c in cmds):
            cmds.append(EffectCommand(type=1, a=off, b=0, c=-1, d=0.0))
    return True


def drop_ability_adds(dat: DatFile, civ_index: int, uid: int, bit: int) -> None:
    """Remove this civ's cards' ADDs of Combat Ability `bit` to `uid`, for a
    unit given the bit in its data after the cards were written: ADDing a bit
    it has carries into the next one (#201: 128 + 128 = 256)."""
    for t in dat.techs:
        if t.civ != civ_index or not 0 <= t.effect_id < len(dat.effects):
            continue
        cmds = dat.effects[t.effect_id].effect_commands
        cmds[:] = [c for c in cmds if not (c.type == EC_ADD and int(c.a) == uid
                                           and int(c.c) == 63 and int(c.d) == bit)]


# On-hit tasks (#133): copied from the game's own — the Liao Dao's bleed, the
# White Feather Guard's slow (custom_bonus.STINGERS) — with the amount and the
# seconds set.  Switched on by Combat Ability bit 128.
_STINGER_ACTION = 157


def add_stinger_task(dat: DatFile, unit, kind: str, value: float, secs: float) -> bool:
    """Append an on-hit task of `kind` ("dot"/"slow") to `unit`; False when the
    game has no template to copy.  Doesn't touch the switch (bit 128)."""
    import custom_bonus
    spec = custom_bonus.STINGERS[kind]
    units = dat.civs[0].units
    src = units[spec["template"]] if spec["template"] < len(units) else None
    template = next((t for t in (src.bird.tasks if src is not None and src.bird else ())
                     if t.action_type == _STINGER_ACTION
                     and int(t.search_wait_time) == spec["attr"]), None)
    if template is None or unit is None or unit.bird is None:
        return False
    t = deepcopy(template)
    t.id = len(unit.bird.tasks)
    t.work_value_1 = custom_bonus.stinger_task_value(kind, value, secs)
    t.work_value_2 = float(secs)
    unit.bird.tasks.append(t)
    return True


_TRICKLE_RESOURCES = tuple(range(103, 134))
_GENERATE_ACTION = 151
_FEITORIA = 1021
# A villager job's template is the Puru stone miner's (#113): a generate task
# aimed at the stone it mines, scaled by resource 512, which only the Puru set.
# Copied once per thing the job gathers from — the job's own gather (5) and
# hunt/chop (110) tasks — so it runs only while working.
_STONE_MINER = 124
_GATHER_ACTIONS = (5, 110)
_VILLAGER_CLASS = 4


def _made_marker(dat: DatFile, civ_index: int, bid: int) -> int:
    """A "built" marker for a building the game gives none (a Tower, the
    Outpost; custom_bonus.MADE_TRIGGERS): vanilla's shape — "Castle built"
    (266) has no effect and needs one of no prerequisites, so only the
    building's initiates-tech can fire it — owned by this civ, and set as the
    initiates-tech of this civ's buildings of the group (#123).  Once per
    group and civ.  Returns the tech id, or -1."""
    import custom_bonus
    units = dat.civs[civ_index].units
    group = [u for u in custom_bonus.MADE_TRIGGERS.get(bid, ()) if u < len(units)
             and units[u] is not None and units[u].building is not None]
    have = next((units[u].building.tech_id for u in group if units[u].building.tech_id >= 0), -1)
    if have >= 0 or not group:
        return have
    t = deepcopy(dat.techs[266])
    t.civ, t.effect_id = civ_index, -1
    t.name = f"{custom_bonus.TRIGGER_BUILDINGS[bid][0]} built"
    tid = _append_tech(dat, t)
    for u in group:
        units[u].building.tech_id = tid
    return tid


def _generate_template(dat: DatFile, uid: int):
    """The first generate task on civ 0's unit `uid`, or None."""
    units = dat.civs[0].units
    u = units[uid] if uid < len(units) else None
    return next((t for t in (u.bird.tasks if u is not None and u.bird else ())
                 if t.action_type == _GENERATE_ACTION), None)


def _trickle_rate_resource(dat: DatFile, unit_ids: set[int], res_index: int,
                           villager: bool = False) -> int | None:
    """The resource that scales `unit_ids`' generate task for `res_index`
    (0 food, 1 wood, 2 stone, 3 gold), adding the task the first time.
    Buildings generate all the time (the Feitoria's task); a villager job
    while it works (the Puru stone miner's, aimed at each of its targets)."""
    reg = getattr(dat, "_ef_trickle", None)
    if reg is None:
        reg = dat._ef_trickle = {}
    key = (frozenset(unit_ids), res_index)
    if key in reg:
        return reg[key]
    taken = set(reg.values()) | (getattr(dat, "_ef_res_gates", None) or set())      # aura gates
    free = [r for r in _TRICKLE_RESOURCES if r not in taken
            and all(r < len(c.resources) and c.resources[r] == 0 for c in dat.civs)]
    template = _generate_template(dat, _STONE_MINER if villager else _FEITORIA)
    if not free or template is None:
        what = "villager job" if villager else "building"
        print(f"       WARNING: generating {what}: no free rate resource or no task to copy — skipped")
        return None
    rate_res = free[0]

    def task_for(tasks, aim=None):
        t = deepcopy(template)
        t.id = len(tasks)
        t.resource_out = res_index
        t.resource_multiplier = rate_res
        t.work_value_1 = 1.0 / 60.0          # x the resource = per minute
        if aim is not None:
            t.class_id, t.unit_id = aim
        return t

    def aims(tasks):
        """What a villager job works on: (class, unit) of each gather task."""
        return list(dict.fromkeys((t.class_id, t.unit_id) for t in tasks
                                  if t.action_type in _GATHER_ACTIONS and t.resource_in >= 0))

    for uid in sorted(unit_ids):
        for civ in _every_civ(dat):
            u = civ.units[uid] if uid < len(civ.units) else None
            if u is not None and u.bird is not None:
                for aim in (aims(u.bird.tasks) if villager else [None]):
                    u.bird.tasks.append(task_for(u.bird.tasks, aim))
        if uid < len(dat.unit_headers) and dat.unit_headers[uid] is not None:
            hdr = dat.unit_headers[uid]
            for aim in (aims(hdr.task_list or []) if villager else [None]):
                hdr.task_list = [*(hdr.task_list or []), task_for(hdr.task_list or [], aim)]
    reg[key] = rate_res
    return rate_res


def _cost_slot_warning(text: str, names: list[str]) -> str:
    """A replaced-cost card that some units couldn't take (resolve "cost_slots")."""
    return (f"Custom bonus \"{text}\": {', '.join(sorted(set(names)))} can't change to that cost "
            "mid-game — a unit has only two cost slots, and a new resource needs one that is "
            "empty. Left at its normal cost. From the start of the game it would work.")


def _custom_bonus_resolver(dat: DatFile, civ_index: int, civ_def: dict,
                           uu_ids: tuple[int, ...] = (), ut_ids: tuple = (),
                           team: bool = False, timed: bool = False):
    """(line_of, resolve) — the build-time answers custom_bonus.card_commands
    needs for this civ.  `uu_ids` is this civ's unique unit, base and elite, for
    the "Unique unit" group; `ut_ids` its Castle and Imperial unique techs, for
    "Unique techs".

    `team` builds for a team bonus (#54), which every ally runs: "trained at"
    means everything trained there, not just what THIS civ trains, and nothing
    is resolved to our own unique unit or readied on our own buildings
    (custom_bonus.team_problem keeps those cards out in the first place).

    `timed` builds for a unique tech: its cards take effect mid-game, not from
    the start.  `resolve.problems` collects what a card couldn't do, for the
    caller to warn about.
    """
    import custom_bonus
    neighbours = _upgrade_neighbours(dat)
    units = dat.civs[civ_index].units
    n_units = len(units)

    # A building exists as many same-named copies that no upgrade links: the
    # game's own "TC Wood cost" names 20 Town Center ids, "Super Dock" 8 Docks.
    # The upgrade walk alone found 7 of those Town Centers.  Same name AND same
    # class, so the packed Town Center (class 51) and rubble (14) stay out.
    copies: dict[tuple[int, int], set[int]] = {}
    for i, u in enumerate(units):
        if u is not None and u.type == 80 and u.language_dll_name > 0:
            copies.setdefault((u.language_dll_name, u.class_), set()).add(i)

    # The parts a building is assembled from: the Town Center's quadrants
    # (618-620, and each age's 614-616/481-483/611-613 that age-ups swap in)
    # and its foundations (621/617/484/597, which stack 109 on top) share its
    # name and class, so same_building takes them in — right for costs and
    # productivity, which the game's own TC bonuses write on every part, wrong
    # for what each built copy carries once.  An aura on all of them stacked
    # four times (+20 HP/min gave +80, #182); population space would too.  The
    # game's own TC auras, population and garrison sit on 71/109/141/142 only;
    # the parts have no tasks at all, and are an annex or name another unit
    # as their head or stack.
    listed_annexes = {a.unit_id for u in units
                      if u is not None and u.type == 80 and u.building is not None
                      for a in u.building.annexes if a.unit_id >= 0}

    def _is_part(i: int, u) -> bool:
        if u is None or u.type != 80 or u.building is None or (u.bird and u.bird.tasks):
            return False
        b = u.building
        return (i in listed_annexes or b.head_unit not in (-1, i)
                or b.stack_unit_id not in (-1, i))

    annex_parts = {i for i, u in enumerate(units) if _is_part(i, u)}

    def same_building(uid: int) -> set[int]:
        u = units[uid] if uid < n_units else None
        if u is None or u.type != 80:
            return {uid}
        return copies.get((u.language_dll_name, u.class_), {uid})

    def line_of(uid: int) -> set[int]:
        # Upgrades, alternate forms (packed Trebuchet, dismounted Konnik) and
        # building copies each reach ids the others miss, so expand until
        # none of them adds one.
        ids: set[int] = {uid}
        while True:
            grown = custom_bonus.with_forms(
                set().union(*(_upgrade_line(neighbours, u) for u in ids)))
            grown = set().union(*(same_building(u) for u in grown))
            if grown == ids:
                break
            ids = grown
        return {u for u in ids if u < n_units and units[u] is not None}

    # "Long Swordsman and up" (#63): the unit, its alternate forms, and every
    # unit its upgrades lead to — never the ones before it.
    forward = custom_bonus.upgrade_edges(dat)

    def up_of(uid: int) -> set[int]:
        ids: set[int] = {uid}
        while True:
            grown = custom_bonus.with_forms(
                set().union(*(custom_bonus.upgrades_after(forward, u) for u in ids)))
            if grown == ids:
                break
            ids = grown
        return {u for u in ids if u < n_units and units[u] is not None}

    # Population space (#64): the buildings a card's selectors reach — class
    # pairs expanded, since the effect is written per building — that can hold
    # population.  An empty first storage slot (Market, Blacksmith, Monastery,
    # University, Wonder) is turned into a population slot at 0 on this civ's
    # own unit, so the +N lands as population and nothing else changes.
    def pop_space_units(selectors) -> list[int]:
        ids = {a for a, _ in selectors if a >= 0}
        classes = {b for a, b in selectors if a < 0 and b >= 0}
        ids |= {i for i, u in enumerate(units) if u is not None and u.type == 80 and u.class_ in classes}
        out = []
        for uid in sorted(ids - annex_parts):
            u = units[uid] if uid < n_units else None
            if not custom_bonus.pop_space_ok(u):
                continue
            first = u.resource_storages[0]
            if first.type == -1:
                u.resource_storages = (ResourceStorage(type=custom_bonus._POP_STORAGE,
                                                       amount=0.0, flag=4),
                                       *u.resource_storages[1:])
            out.append(uid)
        return out

    # Minimum range / blast radius (#67): every unit the card's selectors
    # reach — class pairs expanded — that has the stat, with this civ's
    # current value, so the card can write a clamped per-unit SET.
    def unit_values(attr, selectors) -> list[tuple[int, float]]:
        spec = custom_bonus.ATTRS[attr]
        ok = custom_bonus._CAPABLE[attr]
        ids = {a for a, _ in selectors if a >= 0}
        classes = {b for a, b in selectors if a < 0 and b >= 0}
        ids |= {i for i, u in enumerate(units) if u is not None and u.class_ in classes}
        out = []
        for uid in sorted(ids):
            u = units[uid] if uid < n_units else None
            if u is not None and u.type_50 and ok(u):
                part = getattr(u, spec.get("unit_part", "type_50"))
                out.append((uid, float(getattr(part, spec["unit_field"]))))
        return out

    # A generating building (custom effect "trickle"): the buildings the
    # selectors reach get a generate task, and the resource that scales it.
    def trickle_resource(selectors, res: str):
        ids = {a for a, _ in selectors if a >= 0}
        classes = {b for a, b in selectors if a < 0 and b >= 0}
        ids |= {i for i, u in enumerate(units) if u is not None and u.type == 80 and u.class_ in classes}
        jobs = {i for i in ids if i < n_units and units[i] is not None and units[i].class_ == _VILLAGER_CLASS}
        if jobs:
            return _trickle_rate_resource(dat, jobs, custom_bonus._RES_INDEX[res], villager=True)
        ids = {i for i in ids if i < n_units and units[i] is not None and units[i].type == 80}
        return _trickle_rate_resource(dat, ids, custom_bonus._RES_INDEX[res]) if ids else None

    # A replaced cost (custom effect "cost_set").  The engine only writes a
    # cost slot that already holds the resource — Hussite Reforms works because
    # the Monk ships (gold 100, food 0, pop 1) — and a unit has 3 slots, one
    # usually population.  From the start, the build simply writes the new
    # cost.  Mid-game (an age, a building, a unique tech, an ally's team bonus)
    # the unit keeps its old cost until then, so each new resource needs a slot
    # that is empty or holds a 0: retyped here to that resource at 0, as the
    # Monk's food is.  A unit with no room is left out: the Knight (food, gold,
    # pop) can't go mid-game to wood + stone, and zeroing it made it free.
    problems: list[str] = []

    def cost_slots(selectors, named: dict, gated: bool):
        want = {custom_bonus._RES_INDEX[r]: v for r, v in named.items()}
        mid_game = gated or timed or team
        civs = _every_civ(dat) if team else [dat.civs[civ_index]]

        def plan(u):
            """The unit's new cost tuple, or None when it can't take the card."""
            costs = list(u.creatable.resource_costs)
            spend = [i for i, r in enumerate(costs) if r.type == -1 or 0 <= r.type <= 3]
            if not mid_game:
                if len(spend) < len(want):
                    return None
                Cost = type(costs[0])
                fill = list(want.items())
                for n, i in enumerate(spend):
                    costs[i] = (Cost(type=fill[n][0], amount=int(fill[n][1]), flag=1) if n < len(fill)
                                else Cost(type=-1, amount=0, flag=0))
                return tuple(costs)
            have = {r.type for r in costs}
            free = [i for i in spend if costs[i].type == -1
                    or (costs[i].amount == 0 and costs[i].type not in want)]
            need = [res for res in want if res not in have]
            if len(need) > len(free):
                return None
            for res, i in zip(need, free):
                costs[i] = type(costs[i])(type=res, amount=0, flag=1)
            return tuple(costs)

        out = []
        for a, b in selectors:
            uids = ([a] if a >= 0 else
                    [i for i, u in enumerate(units) if u is not None and u.class_ == b and u.creatable])
            fits, bad = [], []
            for uid in uids:
                # The Mercenaries' unit is paid in its own token (resource
                # 214); a cost card would add a price to the free units.
                if uid == _MERCENARY_UU_SLOT and has_mercenary_unit(dat, civ_index):
                    continue
                plans = [(c.units[uid], plan(c.units[uid])) for c in civs
                         if uid < len(c.units) and c.units[uid] is not None and c.units[uid].creatable]
                if not plans:
                    continue
                if any(p is None for _, p in plans):
                    bad.append(uid)
                    continue
                for u, p in plans:
                    u.creatable.resource_costs = p
                fits.append(uid)
            if bad:
                problems.extend(unit_label(dat, civ_index, uid) for uid in bad)
            if a < 0 and not bad:
                out.append((a, b))
            else:
                out.extend((uid, -1) for uid in fits)
        return out

    # Build-time answers the library can't know: what this civ trains at a
    # building, and which unit is its UU.  Both keep alternate forms.
    present = _civ_present_units(civ_def, dat, civ_index) | {u for u in uu_ids if u >= 0}

    # "Once a Mill is built": the marker tech the civ's own building fires when
    # it completes (custom_bonus.TRIGGER_BUILDINGS).  Any building the tree
    # holds that fires the same marker counts — a Folwark civ's Mill card.
    def marker_of(uid: int):
        u = units[uid] if 0 <= uid < n_units else None
        t = u.building.tech_id if u is not None and u.building is not None else -1
        if t < 0 and uid in custom_bonus.MADE_TRIGGERS:
            t = _made_marker(dat, civ_index, uid)
        return t if t >= 0 else None

    tree_buildings = _tree_building_ids(civ_def)

    # An aura (custom effect "aura", #103): tasks on this civ's own copies of
    # the sources, once per card effect, behind a gate of its own (#201,
    # _aura_gate); returns [(source, Combat Ability)].  The bit goes into the
    # unit; the card sets the gate (aura_gates).  Only this civ's units carry
    # them, as the Centurion's and Caravanserai's live on the civ units alone.
    def aura_sources(selectors, eff):
        return aura_entry(selectors, eff)["units"]

    def aura_gates(selectors, eff):
        e = aura_entry(selectors, eff)
        return e["on"], e["off"]

    def aura_entry(selectors, eff):
        reg = getattr(dat, "_ef_auras", None)
        if reg is None:
            reg = dat._ef_auras = {}
        ids = {a for a, _ in selectors if a >= 0}
        classes = {b for a, b in selectors if a < 0 and b >= 0}
        ids |= {i for i, u in enumerate(units) if u is not None and u.class_ in classes}
        ids = sorted(i for i in ids - annex_parts if i < n_units and units[i] is not None
                     and units[i].bird is not None and units[i].type_50 is not None)
        key = (civ_index, tuple(ids), eff["stat"], eff["affects"], eff["range"], eff["value"], eff.get("who"))
        if key in reg:
            return reg[key]
        template = _aura_template(dat)
        target = custom_bonus._aura_target(eff["affects"])
        if template is None or target is None:
            print("       WARNING: aura: no aura task in this game to copy — skipped")
            reg[key] = {"units": [], "on": None, "off": None}
            return reg[key]
        aims = aura_aims(target, line_of, resolve)
        sid = aura_string(dat, civ_index, eff) if aims and ids else None
        on = off = None
        if aims and ids:
            on = _aura_gate(dat, civ_index, 0.0)
            if on is None:
                print("       WARNING: aura: no spare resource left to hold it back — it runs from the start")
        side = (int(custom_bonus.AURA_STATS[eff["stat"]]["attr"]), eff.get("who") == "enemy")
        cards = getattr(dat, "_ef_aura_cards", None)
        if cards is None:
            cards = dat._ef_aura_cards = {}
        out = []
        cleared = getattr(dat, "_ef_aura_cleared", None)
        if cleared is None:
            cleared = dat._ef_aura_cleared = set()
        for uid in ids:
            # Sources often carry auras the game keeps switched off — the Town
            # Center's +15 HP/min, a Chu Ko Nu's hero aura, the Ports' before
            # Delian League.  The bit wakes all of them, so this civ's copy
            # drops them first: only the aura on the card comes on.  Once per
            # source, or a second card would drop the first's.
            # A unit whose auras boost itself (bit 64) gives them up too (#174).
            if (civ_index, uid) not in cleared:
                drop_dormant_auras(units[uid])
            cleared.add((civ_index, uid))
            # The aura it already has of this stat gives way when the card's
            # tech runs (_aura_gate): the card is the truth.
            old = aura_tasks_to_replace(units[uid], *side) if on is not None else []
            if old and off is None:
                off = _aura_gate(dat, civ_index, 1.0)
            for t in old if off is not None else ():
                t.enabled = off
            add_aura_tasks(units[uid], template, eff, aims, sid, -1 if on is None else on)
            ca = (int(units[uid].type_50.break_off_combat or 0) | custom_bonus._AURA_BIT) & ~_SELF_AURA_BIT
            units[uid].type_50.break_off_combat = ca
            cards.setdefault((civ_index, uid), []).append((*side, on))
            out.append((uid, ca))
        reg[key] = {"units": out, "on": on, "off": off}
        return reg[key]

    # An on-hit effect (custom effects "dot" and "slow", #133): its task on
    # this civ's own copies of the units, once per card effect; returns the
    # units for the card to switch on (bit 128).  As with auras, a unit with
    # the bit off has any task the bit would wake dropped first — none ship
    # that way, but a dormant one would come on with ours.
    # No drop-off (#164): Combat Level Flag 1 on this civ's gather tasks, as
    # the game's script writes the Khmer farmers' (patchKhmerNoDropsite).
    def no_drop_off(selectors):
        ids = {a for a, _ in selectors if a >= 0}
        classes = {b for a, b in selectors if a < 0 and b >= 0}
        ids |= {i for i, u in enumerate(units) if u is not None and u.class_ in classes}
        out = []
        for uid in sorted(i for i in ids if i < n_units and units[i] is not None and units[i].bird):
            tasks = [t for t in units[uid].bird.tasks
                     if t.action_type in custom_bonus.GATHER_ACTIONS and t.resource_in >= 0]
            for t in tasks:
                t.combat_level_flag = 1
            if tasks:
                out.append(uid)
        return out

    def stinger_sources(selectors, eff):
        reg = getattr(dat, "_ef_stingers", None)
        if reg is None:
            reg = dat._ef_stingers = {}
        ids = {a for a, _ in selectors if a >= 0}
        classes = {b for a, b in selectors if a < 0 and b >= 0}
        ids |= {i for i, u in enumerate(units) if u is not None and u.class_ in classes}
        ids = sorted(i for i in ids if i < n_units and units[i] is not None
                     and units[i].bird is not None and units[i].type_50 is not None
                     and units[i].type != 80)                       # units only
        key = (civ_index, tuple(ids), json.dumps(eff, sort_keys=True))
        if key in reg:
            return reg[key]
        cleared = getattr(dat, "_ef_stinger_cleared", None)
        if cleared is None:
            cleared = dat._ef_stinger_cleared = set()
        out = []
        for uid in ids:
            u = units[uid]
            if not int(u.type_50.break_off_combat or 0) & custom_bonus._STINGER_BIT \
                    and (civ_index, uid) not in cleared:
                u.bird.tasks[:] = [t for t in u.bird.tasks if t.action_type != _STINGER_ACTION]
                for k, t in enumerate(u.bird.tasks):
                    t.id = k
            cleared.add((civ_index, uid))
            if not add_stinger_task(dat, u, eff["attr"], eff["value"], eff["secs"]):
                print("       WARNING: on-hit effect: no task in this game to copy — skipped")
                break
            out.append(uid)
        reg[key] = out
        return out

    # A Combat Ability bit a card switches on (auras 32, volleys 16): ADDed
    # once per unit, by the first card that asks, and never when the unit
    # already carries it — an ADD of a bit it has would carry into the next.
    # The same effect asking again (a second pass over one card) still gets it.
    def ability_bit(uid, bit, eff):
        claimed = getattr(dat, "_ef_ability_bits", None)
        if claimed is None:
            claimed = dat._ef_ability_bits = {}
        u = units[uid] if 0 <= uid < n_units else None
        if u is None or u.type_50 is None or int(u.type_50.break_off_combat or 0) & bit:
            return False
        owner = json.dumps(eff, sort_keys=True)
        return claimed.setdefault((civ_index, uid, bit), owner) == owner

    def resolve(kind: str, arg):
        if kind == "trigger":
            return marker_of(arg)
        if kind == "ability_bit":
            return False if team else ability_bit(*arg)
        if kind == "is_building":
            u = units[arg] if 0 <= arg < n_units else None
            return u is not None and u.type == 80
        if kind == "blast_level":
            u = units[arg] if 0 <= arg < n_units else None
            return u.type_50.blast_attack_level if u is not None and u.type_50 is not None else None
        if kind == "aura":
            return [] if team else aura_sources(*arg)
        if kind == "aura_gates":
            return (None, None) if team else aura_gates(*arg)
        if kind == "stinger":
            return [] if team else stinger_sources(*arg)
        if kind == "no_drop_off":
            return [] if team else no_drop_off(arg)
        if kind == "has_building":
            marker = marker_of(arg)
            return not tree_buildings or any(marker is not None and marker_of(b) == marker
                                             for b in tree_buildings)
        if kind == "class_of":
            u = units[arg] if 0 <= arg < n_units else None
            return u.class_ if u is not None else None
        if kind == "up":
            return up_of(arg)
        if kind == "pop_space":
            return [] if team else pop_space_units(arg)
        if kind == "trickle":
            return trickle_resource(*arg)
        if kind == "unit_values":
            return unit_values(*arg)
        if kind == "cost_slots":
            return cost_slots(*arg)
        if kind == "units":
            return {u for u in custom_bonus.with_forms(set(arg))
                    if u < n_units and units[u] is not None}
        if kind == "uu":
            if team:
                return set()
            # The Mercenaries' free Elites are the Elite too (#142).
            merc = {_MERCENARY_UU_SLOT} if has_mercenary_unit(dat, civ_index) else set()
            return custom_bonus.with_forms({u for u in uu_ids if u >= 0}) | merc
        if kind == "added_line":
            return set() if team else set(getattr(dat, "_ef_added_lines", {}).get((civ_index, arg), ()))
        if kind == "techs":
            return tech_copies(arg)
        if kind == "researched_at":
            sites = line_of(arg)
            return {i for i, t in enumerate(dat.techs)
                    if t.civ in (-1, civ_index) and i not in custom_bonus.TECH_AGES
                    and any(rl.location_id in sites for rl in t.research_locations)}
        if kind == "uts":
            return {t for t in ut_ids if t is not None and t >= 0}
        if kind == "tech_costs":
            if arg in upgrade_of:                      # the price the tree gave it, else the game's
                from civ_schema import norm_building_upgrades
                key = upgrade_of[arg]
                cost = next((e["cost"] for e in norm_building_upgrades((civ_def or {}).get("building_upgrades"))
                             if e["id"] == key), BUILDING_UPGRADES[key]["cost"])
                return {custom_bonus._RES_INDEX[r]: int(v) for r, v in cost.items() if v > 0}
            return {int(c.type): int(c.amount) for c in dat.techs[arg].resource_costs
                    if c.amount > 0 and 0 <= c.type <= 3}
        if kind == "trained_at":
            sites = line_of(arg)                       # every copy of the building
            here = {i for i, u in enumerate(units)
                    if u is not None and u.creatable is not None
                    and any(tl.unit_id in sites for tl in u.creatable.train_locations)}
            # Only what this civ has — every civ's units sit in the array.  A
            # tree that names nothing (a bare test civ) falls back to all.
            mine = here & present if present and not team else here
            return custom_bonus.with_forms(mine)
        return set()

    # A civ researches copies of some techs rather than the originals: a
    # Pasture civ's Mill upgrades are civ-gated Khitan techs that bonus 356
    # copies to fresh ids, and _allocate_tech copies others.  A card naming the
    # original must reach the copy — the 345/356 bug class.  Copies keep the
    # name and string id, so match on both.
    by_name: dict[tuple[str, int], set[int]] = {}
    for i, t in enumerate(dat.techs):
        if t.civ == civ_index:
            by_name.setdefault((t.name, t.language_dll_name), set()).add(i)

    from added_lines import BUILDING_UPGRADES, UPGRADE_CARD_TECHS
    upgrade_of = {v: k for k, v in UPGRADE_CARD_TECHS.items()}

    def tech_copies(tids) -> set[int]:
        out: set[int] = set()
        for tid in tids:
            if tid in upgrade_of:                      # made later: civ_overrides swaps it (#173)
                out.add(tid)
                continue
            if not (0 <= tid < len(dat.techs)):
                continue
            t = dat.techs[tid]
            if t.civ in (-1, civ_index):
                out.add(tid)
            out |= by_name.get((t.name, t.language_dll_name), set())
        return out

    resolve.problems = problems
    return line_of, resolve


def _apply_custom_bonuses(dat: DatFile, civ_index: int, civ_def: dict,
                          warnings: list[str], uu_ids: tuple[int, ...] = (),
                          ut_ids: tuple = (), labels: dict | None = None) -> int:
    """Build each custom bonus card as its own civ-owned auto-fire tech.

    Each card is its own tech (or several, if it outgrows one Effect), so the
    ~189-command ceiling never reaches the player.
    """
    import custom_bonus
    cards = card_homes(civ_def)["civ"]
    if not cards:
        return 0
    line_of, resolve = _custom_bonus_resolver(dat, civ_index, civ_def, uu_ids, ut_ids)

    # The engine crashes on an Effect over ~189 commands.  A card is ours to
    # split, so a big one becomes several techs, chunked in card order so an
    # add-then-multiply on one stat still applies in that order.
    CHUNK = 180
    applied = 0
    for card in cards:
        text = custom_bonus.card_text(card)
        n_problems = len(resolve.problems)
        steps = custom_bonus.card_steps(card, line_of, resolve)
        cost_skipped = len(resolve.problems) > n_problems
        if cost_skipped:
            _msg = _cost_slot_warning(text, resolve.problems[n_problems:])
            print(f"  WARNING: {_msg}")
            warnings.append(_msg)
        wrote = custom_bonus.dat_only_units(card, line_of, resolve)
        if not steps and wrote:
            # Written onto this civ's units (no drop-off), nothing to research.
            applied += 1
            print(f"       Custom bonus: {text} (written onto {len(wrote)} units)")
            continue
        if not steps:
            if not cost_skipped:          # already said why: one warning per card
                _msg = _empty_card_message("Custom bonus", card, resolve)
                print(f"  WARNING: {_msg}")
                warnings.append(_msg)
            continue
        if any(-1 in step["reqs"] for step in steps):
            # The building has no "built" marker in this game version.
            _msg = (f"Custom bonus \"{text}\" waits for a building this game version "
                    "doesn't mark as built — skipped.")
            print(f"  WARNING: {_msg}")
            warnings.append(_msg)
            continue
        # Once a tech is researched (#144): one this civ's tree leaves out never is.
        tid = (card.get("when") or {}).get("tech")
        tree_techs = _tree_tech_ids(civ_def)
        if tid is not None and tree_techs and tid in _editor_nodes()["techs"] and tid not in tree_techs:
            _msg = (f"Custom bonus \"{text}\" waits for {card['when'].get('tech_name', 'a tech')}, "
                    "which this civ's tech tree leaves out — it will never take effect.")
            print(f"  WARNING: {_msg}")
            warnings.append(_msg)
        bid = (card.get("when") or {}).get("building")
        if bid is not None and not resolve("has_building", bid):
            _msg = (f"Custom bonus \"{text}\" waits for a {card['when'].get('building_name', 'building')}, "
                    "which this civ can't build — it will never take effect.")
            print(f"  WARNING: {_msg}")
            warnings.append(_msg)
        # Each step is one tech with its gate (an age, a building's marker, a
        # Town Center for start resources — see card_steps / civ_steps).  A step
        # past the Effect cap splits, every part keeping the step's gate.
        made: list[int] = []
        n_techs = n_cmds = 0
        for step in steps:
            reqs = list(step["reqs"]) + ([made[step["after"]]] if step["after"] is not None else [])
            cmds = step["cmds"]
            first = None
            for start in range(0, len(cmds), CHUNK):
                tid = _add_auto_fire_tech(dat, civ_index, cmds[start:start + CHUNK], reqs=tuple(reqs),
                                          name="C-Bonus, Custom")
                if step.get("relics"):
                    _set_relic_cost(dat.techs[tid], step["relics"])
                if labels is not None:      # the card's text, for the stats preview
                    labels[tid] = text
                first = tid if first is None else first
                n_techs += 1
            made.append(first)
            n_cmds += len(cmds)
        print(f"       Custom bonus: {text} ({n_cmds} cmds, {n_techs} tech{'s' if n_techs > 1 else ''})")
        applied += 1
    return applied


def _empty_card_message(what: str, card: dict, resolve=None) -> str:
    import custom_bonus
    text = custom_bonus.card_text(card)
    ids = {t.get("id") for t in card["targets"]}
    if ids <= {"unique_unit", "unique_techs"} and "unique_unit" in ids:
        if resolve is not None and resolve("uu", None):
            # #210: the composer can't judge "Unique unit" (it differs per civ),
            # so a stat the unit doesn't have (a blast radius on a unit whose
            # attack hits one target) is only found out here.
            labels = ", ".join(dict.fromkeys(custom_bonus.ATTRS.get(e.get("attr"), {}).get("label", e.get("attr", "?"))
                                             for e in card.get("effects") or []))
            return (f"{what} \"{text}\" does nothing: this civ's unique unit can't take "
                    f"{labels} — skipped.")
        return f"{what} \"{text}\" targets the unique unit, but this civ has none — skipped."
    if ids == {"unique_techs"}:
        return f"{what} \"{text}\" targets unique techs, but this civ has none — skipped."
    return f"{what} \"{text}\" targets nothing this civ or game version has — skipped."


def get_team_cards(civ_def: dict) -> list:
    """Library cards picked as team bonuses (#54), as stored — normalise before use.
    The same key in every civ_def shape: draft, saved file and wizard civ_def."""
    raw = civ_def.get("custom_team_bonuses")
    return raw if isinstance(raw, list) else []


def team_card_texts(civ_def: dict) -> list[str]:
    """Card text of the team cards the build will apply, for the civ-selection
    screen's Team Bonus line — all three build routes write that line."""
    import custom_bonus
    return [custom_bonus.card_text(c) for c in card_homes(civ_def)["team"]]


# Where a library card can be used, in the order that decides which use wins
# when a civ holds the same card more than once (see card_homes).
CARD_HOMES = (("civ", "civ bonuses"), ("team", "team bonus"),
              ("castle_ut", "Castle UT"), ("imperial_ut", "Imperial UT"))


def card_homes(civ_def: dict) -> dict:
    """Every library card this civ uses, by home, exactly as the build applies
    them — the ONE reader of the four card lists, so the build, the UT stubs and
    the civ-selection text can't disagree.

    Returns {"civ": [...], "team": [...], "castle_ut": [...], "imperial_ut": [...],
             "refused": [(home, card, reason)], "duplicates": [(home, card, kept_in)]}.

    A card may live in one home only: the team bonus also applies to us, so a
    card that is both a civ and a team bonus would fire twice, and multiplied
    effects compound.  The wizard prevents that; this catches what it can't — a
    hand-edited file, a draft from before the rule, someone else's civ.  The
    first use wins, in CARD_HOMES order and then list order (so a card listed
    twice in one home counts once).  A card is the same card by its library id,
    or, without one, by content.  Refusals run first, so a tech card refused as
    a team bonus doesn't take a slot from anywhere."""
    import custom_bonus
    raw = {"civ": civ_def.get("custom_bonuses"), "team": get_team_cards(civ_def),
           "castle_ut": get_ut_cards(civ_def, "castle_ut"),
           "imperial_ut": get_ut_cards(civ_def, "imperial_ut")}
    problem = {"civ": lambda c: None, "team": custom_bonus.team_problem,
               "castle_ut": custom_bonus.ut_problem, "imperial_ut": custom_bonus.ut_problem}
    out: dict = {"refused": [], "duplicates": []}
    seen: dict = {}                              # card key -> home it was kept in
    for home, _label in CARD_HOMES:
        ok, refused = custom_bonus.placed_cards(raw[home], problem[home])
        out["refused"] += [(home, c, why) for c, why in refused]
        kept = []
        for card in ok:
            key = custom_bonus.card_key(card)
            if key in seen:
                out["duplicates"].append((home, card, seen[key]))
                continue
            seen[key] = home
            kept.append(card)
        out[home] = kept
    return out


def get_ut_cards(civ_def: dict, which: str) -> list:
    """Library cards folded into a Custom unique tech (#75), as stored.

    which: 'castle_ut' or 'imperial_ut'.  Only a UT in Build Custom mode has
    them: the Pick Vanilla grid replaces the UT's effects and hides this list,
    so cards left over from an earlier visit to Build Custom must not fire.
    No mode reads as "vanilla", as civ_schema does."""
    ut = civ_def.get(which)
    if not isinstance(ut, dict) or ut.get("mode", "vanilla") != "custom":
        return []
    raw = ut.get("custom_bonuses")
    return raw if isinstance(raw, list) else []


# Any Effect over ~189 commands crashes the game at startup; ours warn at 185.
_EFFECT_COMMAND_SOFT_LIMIT = 185


def _apply_placed_cards(dat: DatFile, civ_index: int, civ_def: dict, warnings: list[str],
                        uu_ids: tuple[int, ...], ut_ids: tuple, tb_eff_id: int,
                        soft_limit: int) -> dict:
    """Library cards picked as team bonuses (#54) or into a unique tech (#75).

    A unique tech's cards are appended to the tech's own Effect, so they fire
    when it is researched; _split_oversized_ut, which runs after this, spills
    any overflow into follow-on techs as it does for the catalog effects.

    Team cards go into the team bonus Effect, which can't be split — the
    engine reads one Effect id per civ — so a card that would take it past the
    soft limit is skipped with a warning rather than crashing the game.

    Returns {"team": n applied, "castle_ut": n, "imperial_ut": n}.
    """
    import custom_bonus
    out = {"team": 0, "castle_ut": 0, "imperial_ut": 0}
    homes = card_homes(civ_def)
    labels = dict(CARD_HOMES)
    where = {"civ": "Custom bonus", "team": "Team bonus",
             "castle_ut": "Castle UT bonus", "imperial_ut": "Imperial UT bonus"}
    for home, card, why in homes["refused"]:
        _msg = f"{where[home]} \"{custom_bonus.card_text(card)}\" skipped: {why}"
        print(f"  WARNING: {_msg}")
        warnings.append(_msg)
    for home, card, kept_in in homes["duplicates"]:
        _msg = (f"{where[home]} \"{custom_bonus.card_text(card)}\" skipped: it's already in your "
                f"{labels[kept_in]}, and a bonus can only be used once.")
        print(f"  WARNING: {_msg}")
        warnings.append(_msg)

    for which, label, tid in (("castle_ut", "Castle UT", ut_ids[0]),
                              ("imperial_ut", "Imperial UT", ut_ids[1])):
        cards = homes[which]
        if not cards:
            continue
        if tid is None or not (0 <= tid < len(dat.techs)):
            continue                      # no UT tech — _append_unique_tech_stubs makes one for cards
        line_of, resolve = _custom_bonus_resolver(dat, civ_index, civ_def, uu_ids, ut_ids, timed=True)
        eff = dat.effects[dat.techs[tid].effect_id]
        for card in cards:
            n_problems = len(resolve.problems)
            cmds = custom_bonus.card_commands(card, line_of, resolve)
            cost_skipped = len(resolve.problems) > n_problems
            if cost_skipped:
                _msg = _cost_slot_warning(custom_bonus.card_text(card), resolve.problems[n_problems:])
                print(f"  WARNING: {_msg}")
                warnings.append(_msg)
            if not cmds and custom_bonus.dat_only_units(card, line_of, resolve):
                # In the units already (an aura on a unit whose auras were on):
                # from the start, not when the tech is researched.
                _msg = (f"{label} bonus \"{custom_bonus.card_text(card)}\" is built into the units, "
                        "so it works from the start rather than once researched.")
                print(f"  WARNING: {_msg}")
                warnings.append(_msg)
                out[which] += 1
                continue
            if not cmds:
                if not cost_skipped:
                    _msg = _empty_card_message(f"{label} bonus", card, resolve)
                    print(f"  WARNING: {_msg}")
                    warnings.append(_msg)
                continue
            # Civ-gated by the tech itself: only this civ researches it.
            eff.effect_commands = [*eff.effect_commands, *cmds]
            out[which] += 1
            print(f"       {label} bonus: {custom_bonus.card_text(card)} ({len(cmds)} cmds)")

    cards = homes["team"]
    if cards:
        line_of, resolve = _custom_bonus_resolver(dat, civ_index, civ_def, team=True)
        eff = dat.effects[tb_eff_id]
        for card in cards:
            text = custom_bonus.card_text(card)
            n_problems = len(resolve.problems)
            cmds = custom_bonus.card_commands(card, line_of, resolve)
            cost_skipped = len(resolve.problems) > n_problems
            if cost_skipped:
                _msg = _cost_slot_warning(text, resolve.problems[n_problems:])
                print(f"  WARNING: {_msg}")
                warnings.append(_msg)
            if not cmds:
                if not cost_skipped:
                    _msg = _empty_card_message("Team bonus", card)
                    print(f"  WARNING: {_msg}")
                    warnings.append(_msg)
                continue
            have = len(eff.effect_commands)
            if have + len(cmds) > soft_limit:
                _msg = (f"Team bonus \"{text}\" skipped: it needs {len(cmds)} effect commands and "
                        f"the team bonus already has {have} (limit {soft_limit}). Every team bonus "
                        f"shares one effect the game can't split — drop a team bonus or narrow this card.")
                print(f"  WARNING: {_msg}")
                warnings.append(_msg)
                continue
            eff.effect_commands = [*eff.effect_commands, *cmds]
            out["team"] += 1
            print(f"       Team bonus: {text} ({len(cmds)} cmds)")
    return out


def _blacksmith_tech_ids(dat: DatFile) -> list[int]:
    """Return IDs of all techs whose primary research location is the Blacksmith."""
    out = []
    for i, t in enumerate(dat.techs):
        locs = getattr(t, 'research_locations', [])
        if locs and locs[0].location_id == BUILDING_BLACKSMITH:
            out.append(i)
    return out


def _stable_tech_ids(dat: DatFile) -> list[int]:
    """Return IDs of all techs whose primary research location is the Stable."""
    BUILDING_STABLE = 101
    out = []
    for i, t in enumerate(dat.techs):
        locs = getattr(t, 'research_locations', [])
        if locs and locs[0].location_id == BUILDING_STABLE:
            out.append(i)
    return out


def _siege_workshop_tech_ids(dat: DatFile) -> list[int]:
    """Return IDs of all techs whose primary research location is the Siege Workshop."""
    BUILDING_SIEGE_WORKSHOP = 49
    out = []
    for i, t in enumerate(dat.techs):
        locs = getattr(t, 'research_locations', [])
        if locs and locs[0].location_id == BUILDING_SIEGE_WORKSHOP:
            out.append(i)
    return out


def _market_tech_ids(dat: DatFile) -> list[int]:
    """Return IDs of all techs whose primary research location is the Market."""
    BUILDING_MARKET = 84
    out = []
    for i, t in enumerate(dat.techs):
        locs = getattr(t, 'research_locations', [])
        if locs and locs[0].location_id == BUILDING_MARKET:
            out.append(i)
    return out


def _dock_and_univ_tech_ids(dat: DatFile) -> list[int]:
    """Return IDs of all global techs at the Dock or University."""
    BUILDING_DOCK = 45
    BUILDING_UNIV = 209
    out = []
    for i, t in enumerate(dat.techs):
        if t.civ != -1:
            continue
        locs = getattr(t, 'research_locations', [])
        if locs and locs[0].location_id in (BUILDING_DOCK, BUILDING_UNIV):
            out.append(i)
    return out


def _barracks_tech_ids(dat: DatFile) -> list[int]:
    """Return IDs of all techs whose primary research location is the Barracks."""
    BUILDING_BARRACKS = 12
    out = []
    for i, t in enumerate(dat.techs):
        locs = getattr(t, 'research_locations', [])
        if locs and locs[0].location_id == BUILDING_BARRACKS:
            out.append(i)
    return out


def _find_upgrade_tech(dat: DatFile, from_unit: int, to_unit: int,
                       civ_filter: int | None = None) -> int | None:
    """Return the tech ID whose effect upgrades from_unit → to_unit, or None.

    civ_filter restricts the search to a specific civ's tech. Required for
    upgrade techs that are civ-specific (e.g. the Royal Battle Elephant tech
    created per-civ by bonus 309) rather than global — without it, a
    multi-civ build could match a DIFFERENT civ's copy of the tech.
    """
    for i, tech in enumerate(dat.techs):
        if civ_filter is not None and tech.civ != civ_filter:
            continue
        eid = tech.effect_id
        if eid < 0 or eid >= len(dat.effects):
            continue
        for ec in dat.effects[eid].effect_commands:
            if ec.type == EC_UPGRADE and int(ec.a) == from_unit and int(ec.b) == to_unit:
                return i
    return None


# Thracian bonuses from Chronicles (#74), both read from the player's own DAT.
_ELEVATION_BONUS = 458
_FORT_AURA_BONUS = 459
# Castle, Watch Tower, Guard Tower, Keep, Bombard Tower.
_FORT_AURA_BUILDINGS = (82, 79, 234, 235, 236)
_WORK_RATE_ATTR = 13
_AURA_ACTION = 155
# Attribute 63 is the unit's "Combat Ability" bitfield; bit 32 switches task
# 155 auras on.  Without it the copied tasks do nothing and the game draws no
# square aura outline (found in game, 2026-10-19).  The Thracians' static bonus
# (tech 1292) sets their Castle and Fort to 34 = 32 + 2.
_COMBAT_ABILITY_ATTR = 63
_AURA_ENABLE_BIT = 32


# Wooden Castles (card 460, the user's design 2026-10-24): the civ's Castle
# wears the campaign Wooden Fort (unit 2600, added with the Mapuche/Tupi/Muisca
# DLC; scenario-only, no civ builds it) and is cheaper in stone, weaker, and
# quicker to build.  It stays unit 82, so the UU, unique techs, Trebuchets,
# Castle bonuses and the AI all still find it.  Same 4x4 footprint.
_WOODEN_CASTLE_BONUS = 460
# The Romans' card 305 (infantry, their 889-891) for the other armoured lines
# (#196): each Blacksmith armour tech's own commands again, on a civ tech that
# waits for it — the shape of the Romans' "C-Bonus, Double Scale Mail".  Read
# from the game at build time, so a patch to Barding or Archer Armor carries.
# Incendiaries (tech 910, named "Clinker Construction" in the DAT): Fire Ships
# explode when sunk — attribute 57 (the dead unit, 2624's blast) and 73 on each.
# Card 467 (#192): the Trade Cog too, the same two commands on a civ tech that
# waits for Incendiaries, read from the game at build time.
_INCENDIARIES, _INCENDIARIES_BONUS, _TRADE_COG = 910, 467, 17
_DOUBLE_ARMOR_BONUSES = {
    465: ("Barding", (81, 82, 80)),             # Scale, Chain, Plate Barding Armor
    466: ("Archer Armor", (211, 212, 219)),     # Padded, Leather, Ring Archer Armor
}
_WOODEN_FORT = 2600
_WOODEN_CASTLE_HP = 3000
_WOODEN_CASTLE_COST = ((2, 300), (1, 500))    # stone, wood
_WOODEN_CASTLE_BUILD_TIME = 175


def _wooden_fort(dat: DatFile):
    """The campaign Wooden Fort, or None when this game has no 4x4 one."""
    units = dat.civs[0].units
    fort = units[_WOODEN_FORT] if _WOODEN_FORT < len(units) else None
    if fort is None or fort.type != 80 or fort.clearance_size != units[BUILDING_CASTLE].clearance_size:
        return None
    return fort


def _wear_wooden_fort(castle, fort) -> None:
    """Every picture the Fort has, on a Castle: standing, damaged, destroyed,
    its rubble (an undead graphic over the generic 4x4 rubble unit, where the
    Castle has its own rubble unit), snow and garrisoned.  The construction
    site is shared."""
    castle.standing_graphic   = fort.standing_graphic
    castle.dying_graphic      = fort.dying_graphic
    castle.undead_graphic     = fort.undead_graphic
    castle.dead_unit_id       = fort.dead_unit_id
    castle.damage_graphics    = deepcopy(fort.damage_graphics)
    castle.building.snow_graphic_id = fort.building.snow_graphic_id
    castle.creatable.garrison_graphic = fort.creatable.garrison_graphic


def _wooden_castle_cost(castle) -> None:
    """A complete replacement, not a merge (quirk 14): the Castle's two
    spendable slots become stone + wood; the third (no population) stays."""
    for slot, (res, amount) in zip(castle.creatable.resource_costs, _WOODEN_CASTLE_COST):
        slot.type, slot.amount, slot.flag = res, amount, 1


def _wooden_castle(dat: DatFile, civ_index: int) -> bool:
    """Card 460 on this civ's own Castle: the Fort's art, the card's numbers.
    False when this game has no Wooden Fort, or it is not a 4x4 like the Castle."""
    units = dat.civs[civ_index].units
    fort = _wooden_fort(dat)
    castle = units[BUILDING_CASTLE] if BUILDING_CASTLE < len(units) else None
    if fort is None or castle is None:
        return False
    _wear_wooden_fort(castle, fort)
    castle.hit_points = _WOODEN_CASTLE_HP
    _wooden_castle_cost(castle)
    for loc in castle.creatable.train_locations:
        loc.train_time = _WOODEN_CASTLE_BUILD_TIME
    return True


# Wooden Castles, the unique tech (Castle preset 69; the user's idea, 2026-10-24,
# after the Slavs' Detinets): on research every Castle — built and to come —
# becomes a Wooden Fort costing 300 stone + 500 wood, with the Castle's HP,
# arrows and build time.  The Thracians' own bonus is the precedent: it
# upgrades the Castle (EC_UPGRADE 82 -> 2418) into a Castle copy, and units and
# techs still train and research at "82" — as at every age-up's building
# upgrade (Barracks 12 -> 498 -> 20).  The copy is per civ: this civ's own
# Castle as it stands (its castle pick, its cards), wearing the Fort.
_WOODEN_CASTLE_UT = 69


def _wooden_castle_ut_cmds(dat: DatFile, civ_index: int) -> list:
    fort = _wooden_fort(dat)
    if fort is None:
        print("       WARNING: Wooden Castles: no 4x4 Wooden Fort (unit 2600) in this game — the tech does nothing")
        return []
    new_id = getattr(dat, "_ef_wooden_castle_unit", None)
    if new_id is None:
        new_id = len(dat.civs[0].units)
        for civ in _every_civ(dat):
            u = deepcopy(civ.units[BUILDING_CASTLE])
            u.id = u.base_id = u.copy_id = new_id
            u.enabled = 0
            civ.units.append(u)
        dat.unit_headers.append(deepcopy(dat.unit_headers[BUILDING_CASTLE]))
        dat._ef_wooden_castle_unit = new_id
    units = dat.civs[civ_index].units
    u = deepcopy(units[BUILDING_CASTLE])
    u.id = u.base_id = u.copy_id = new_id
    u.enabled = 0
    _wear_wooden_fort(u, fort)
    _wooden_castle_cost(u)
    units[new_id] = u
    return [EffectCommand(type=EC_UPGRADE, a=BUILDING_CASTLE, b=new_id, c=-1, d=0.0)]


# Presets built here rather than copied from a vanilla tech: (tier, preset) ->
#   cmds       function(dat, civ_index) -> the effect commands
#   available  function(dat) -> whether this game can do it (the catalog asks)
#   like       the vanilla tech it stands in for where one is needed (the
#              picker's cost display, the research hotkey): Detinets, 455
_UT_BUILT: dict[tuple[str, int], dict] = {
    ("castle", _WOODEN_CASTLE_UT): {"cmds": _wooden_castle_ut_cmds,
                                    "available": lambda dat: _wooden_fort(dat) is not None,
                                    "like": 455},
}


def _thracian_civ(dat: DatFile) -> int | None:
    return next((i for i, c in enumerate(dat.civs) if c.name == "Thracians"), None)


def _thracian_fort_auras(dat: DatFile) -> list:
    """The work-rate aura tasks of the unit the Thracians upgrade the Castle
    into (their Fort, 2418 today), found the way the game wires it."""
    thr = _thracian_civ(dat)
    if thr is None:
        return []
    fort = None
    for t in dat.techs:
        if t.civ != thr or not 0 <= t.effect_id < len(dat.effects):
            continue
        for c in dat.effects[t.effect_id].effect_commands:
            if c.type == EC_UPGRADE and int(c.a) == 82:
                fort = int(c.b)
    if fort is None or fort >= len(dat.civs[thr].units):
        return []
    u = dat.civs[thr].units[fort]
    return [t for t in (u.bird.tasks if u is not None and u.bird else [])
            if t.action_type == _AURA_ACTION and int(t.search_wait_time) == _WORK_RATE_ATTR]


# Bonus IDs dispatched by _create_bonus_handler below. Keep in sync with the
# `if bonus_id == ...` blocks — used by the "Known Limitations" page to know
# which createCivBonus-style bonuses are actually covered.
HANDLED_BONUS_IDS = {
    156, 157, 158, 152, 155, 261, 189, 210, 208, 120, 125, 234, 137, 138,
    290, 131, 103, 247, 283, 81, 352, 221, 133, 330, 332, 308, 309, 310,
    123, 209, 325,
    195, 258, 277, 278, 279,
    239, 400,
    222, 356, 401,
    286,
    339,   # Military buildings + Docks give food (vanilla hit every building)
    140,   # Wonders: no wood, +50 population and limit, one at a time (#172)
    403,   # Settlement unlock (handled via Step 5b of _apply_tree_wiring)
    404,   # Mining Camp techs free (Bohemians)
    _ELEVATION_BONUS, _FORT_AURA_BONUS,   # 458/459: Thracians (Chronicles, #74)
    _WOODEN_CASTLE_BONUS,                 # 460: the Castle is the campaign Wooden Fort
    *_DOUBLE_ARMOR_BONUSES,               # 465/466: cavalry, archers double Blacksmith armour (#196)
    _INCENDIARIES_BONUS,                  # 467: Incendiaries reach Trade Cogs (#192)
    *_UNLOCK_UNIT_BONUSES,   # 405-416: regional / second unique unit unlocks
    *_UNIT_SKIN_BONUSES,     # 457: Palintonon (Chronicles skin of the Trebuchet)
}


def ready_city_wall(city_wall, fort_wall) -> None:
    """The City Wall (370) made a buildable stand-in for this civ's Fortified
    Wall (155): its button, build time, price, construction art and stats.
    city_wall_commands' prep, and what the tree editor shows for it."""
    if city_wall.creatable and fort_wall.creatable and fort_wall.creatable.train_locations:
        src_loc = fort_wall.creatable.train_locations[0]
        if city_wall.creatable.train_locations:
            dst_loc = city_wall.creatable.train_locations[0]
            dst_loc.unit_id    = src_loc.unit_id      # 118 = Villager build menu
            dst_loc.button_id  = src_loc.button_id    # 8  = wall slot
            dst_loc.hot_key_id = src_loc.hot_key_id
            # Vanilla City Wall carries a 30 s build time left over from being
            # an unused unit; a wall segment has to build as fast as the tier
            # it replaces or walling off becomes unusable.
            dst_loc.train_time = src_loc.train_time
        else:
            city_wall.creatable.train_locations = [deepcopy(src_loc)]
        # Cost parity with Fortified Wall (5 stone) so walling stays affordable.
        for dst_rc, src_rc in zip(city_wall.creatable.resource_costs,
                                  fort_wall.creatable.resource_costs):
            dst_rc.type   = src_rc.type
            dst_rc.amount = src_rc.amount
            dst_rc.flag   = src_rc.flag
    # A wall takes its piece for each direction from its graphics' angles,
    # and vanilla City Wall is placed and built on the palisade foundation
    # (graphic 214), which has ONE: walls went up facing one way only
    # (#152).  Fortified Wall's construction graphic has five, as both
    # walls' standing graphics do; this civ's copy carries its architecture.
    if city_wall.building and fort_wall.building:
        city_wall.building.construction_graphic_id = fort_wall.building.construction_graphic_id
    # Its damage stages are the scenario wall's one-angle art (TWAL0D1-3):
    # a damaged City Wall would turn to face one way.  The game has no
    # five-angle damaged City Wall, so it shows none, as the scenario
    # editor's own City Wall (the user's call, 2026-12-04).  The City
    # Gates have their own, in every direction, and keep them.
    city_wall.damage_graphics = []
    city_wall.hit_points          = 4800   # vs Fortified Wall 3000
    city_wall.blast_defense_level = 2
    if city_wall.type_50 and fort_wall.type_50:
        city_wall.type_50.armours = deepcopy(fort_wall.type_50.armours)
        # Vanilla City Wall ships with 100 pierce armour (effectively immune),
        # so its armour list is replaced wholesale with Fortified Wall's and the
        # three armour classes a wall actually uses are raised 12 -> 16.
        for armour in city_wall.type_50.armours:
            if armour.class_ in (4, 3, 31):   # melee / pierce / fire
                armour.amount = 16
        city_wall.type_50.displayed_melee_armour = 16
    if city_wall.creatable:
        city_wall.creatable.displayed_pierce_armour = 16


def city_wall_commands(dat: DatFile, civ_index: int, extra_unit_strings: list | None = None) -> list:
    """City Walls' work, shared by the tree's building upgrade (civ_overrides,
    added_lines.BUILDING_UPGRADES["city_walls"]) and cards 239/400 on a civ
    with no tree: this civ's City Wall and Gates readied, and the 34
    EC_UPGRADEs from the Stone and Fortified tiers.  With `extra_unit_strings`,
    the City Wall gets a name of our own and its tooltip goes there.
    Returns the commands; the City Wall's new name id is in
    `extra_unit_strings[-1]["sid"]`."""
    # City Wall (370) and the 16 City Gate variants (1579-1594) are real vanilla
    # units that no shipped civ can build.  The upgrade works exactly the way
    # tech 194 (Fortified Wall) does: one EC_UPGRADE per wall/gate orientation,
    # from BOTH the Stone-Wall-tier and Fortified-Wall-tier source unit onto the
    # city-tier unit.  EC_UPGRADE converts placed instances AND redirects the
    # villager build button, because the target unit's train_location points at
    # the same (villager 118, button) slot as the unit it replaces — which is why
    # the prep block below is required: vanilla City Wall has no train location
    # at all, so without it the upgrade fires and nothing becomes buildable.
    # Source: KM civbuilder.cpp "Create City Walls" + CIV_BONUS_239.
    _WALL_UPGRADES = (
        # (stone-wall tier, fortified tier, city tier)
        (117, 155, 370),    # WALL2  / WALL3  -> CWAL
        ( 64,  63, 1579),   # GTAA2  / GTAA3  -> CGTAA
        ( 78,  67, 1580),   # GTAB2  / GTAB3  -> CGTAB
        ( 81,  80, 1581),   # GTAC2  / GTAC3  -> CGTAC
        (487, 488, 1582),   # GTAX2  / GTAX3  -> CGTAX
        ( 88,  85, 1583),   # GTBA2  / GTBA3  -> CGTBA
        ( 91,  90, 1584),   # GTBB2  / GTBB3  -> CGTBB
        ( 95,  92, 1585),   # GTBC2  / GTBC3  -> CGTBC
        (490, 491, 1586),   # GTBX2  / GTBX3  -> CGTBX
        (659, 660, 1587),   # GTCA2  / GTCA3  -> CGTCA
        (661, 662, 1588),   # GTCB2  / GTCB3  -> CGTCB
        (663, 664, 1589),   # GTCC2  / GTCC3  -> CGTCC
        (665, 666, 1590),   # GTCX2  / GTCX3  -> CGTCX
        (667, 668, 1591),   # GTDA2  / GTDA3  -> CGTDA
        (669, 670, 1592),   # GTDB2  / GTDB3  -> CGTDB
        (671, 672, 1593),   # GTDC2  / GTDC3  -> CGTDC
        (673, 674, 1594),   # GTDX2  / GTDX3  -> CGTDX
    )
    _CITY_WALL_UNIT      = 370
    _FORTIFIED_WALL_UNIT = 155
    _CITY_GATE_X         = 1582   # X-orientation gate — the one with a build button
    _GATE_X_SRC          = 488    # GTAX3, the Fortified Gate it replaces

    # ── Prep: make City Wall a buildable stand-in for Fortified Wall ──────
    civ_units  = dat.civs[civ_index].units
    city_wall  = civ_units[_CITY_WALL_UNIT]
    fort_wall  = civ_units[_FORTIFIED_WALL_UNIT]
    ready_city_wall(city_wall, fort_wall)

    # City Gate X keeps whatever button the Fortified Gate it replaces sits on,
    # otherwise the gate button jumps slots the moment the upgrade fires.
    gate_x, gate_x_src = civ_units[_CITY_GATE_X], civ_units[_GATE_X_SRC]
    if (gate_x.creatable and gate_x.creatable.train_locations
            and gate_x_src.creatable and gate_x_src.creatable.train_locations):
        gate_x.creatable.train_locations[0].button_id = \
            gate_x_src.creatable.train_locations[0].button_id

    # Tooltips (qa_34: blank in game and F2).  The game builds a hover from
    # language_dll_help - 79000, and has none for the unused City Wall
    # (26000) or City Gates (26044..): the gates take the Fortified Gate's
    # "Build Gate", as every vanilla gate tier shares one, and the wall a
    # name of our own with the Fortified Wall's tooltip, as the Fort Wall.
    for i in range(16):
        gate, fort_gate = civ_units[1579 + i], civ_units[_WALL_UPGRADES[i + 1][1]]
        gate.language_dll_creation = fort_gate.language_dll_creation
        gate.language_dll_help = fort_gate.language_dll_help
    if extra_unit_strings is not None:
        from build_civ import rich_unit_tooltip
        sid = _editor_sid(dat)
        _OWN_STRING_NAMES[sid] = "City Wall"
        city_wall.language_dll_name, city_wall.language_dll_creation, city_wall.language_dll_help = (
            sid, _creation_sid(sid), _help_sid(sid))
        rich = rich_unit_tooltip(dat, _FORTIFIED_WALL_UNIT, "City Wall")
        if rich:
            rich = rich.replace("Fortified stone wall", "Massive stone wall")
        extra_unit_strings.append({
            "sid": sid, "name": "City Wall", "desc_sid": _help_sid(sid),
            "help_text": rich or format_unit_tooltip_help(city_wall, "City Wall"),
            "ext_sid": _extended_tooltip_sid(sid),
            "ext_text": rich or format_unit_extended_tooltip(city_wall, "City Wall"),
        })

    cmds: list[EffectCommand] = []
    for stone_tier, fort_tier, city_tier in _WALL_UPGRADES:
        cmds.append(EffectCommand(type=EC_UPGRADE, a=stone_tier, b=city_tier, c=-1, d=0.0))
        cmds.append(EffectCommand(type=EC_UPGRADE, a=fort_tier,  b=city_tier, c=-1, d=0.0))

    return cmds


def _create_bonus_handler(dat: DatFile, bonus_id: int, civ_index: int,
                          multiplier: int, extra_strings: list[dict],
                          extra_unit_strings: list[dict] | None = None,
                          tech_remaps: dict | None = None,
                          civ_def: dict | None = None) -> bool:
    """
    Handle a single createCivBonus-style bonus.  Returns True if handled.

    Source: fritz-net/AoE2-Civbuilder modding/civbuilder.cpp createCivBonuses().
    Only implements bonuses that have a direct effect mapping; complex structural
    bonuses (farm layouts, mill requirements) are still skipped.

    extra_strings collects {"sid", "name"} entries for any new player-visible
    research button this call creates, so the caller can write matching
    key-value string text (button label / hover / help / tech-tree) — mirrors
    how _append_unique_tech_stubs' castle/imperial UT strings are surfaced.

    extra_unit_strings (optional) collects {"sid", "name", "help_text"}
    entries for any new player-visible UNIT this call creates (distinct from
    extra_strings, which is research-button text) — used by bonuses
    308/309/310 to attach a proper "Train <b>Name<b> (<cost>) \\nstats"
    tooltip instead of the bare-name fallback in FIXED_UNIT_NAME_STRINGS.
    """
    mult = multiplier

    if bonus_id == _INCENDIARIES_BONUS:
        src = dat.techs[_INCENDIARIES] if _INCENDIARIES < len(dat.techs) else None
        cmds = dat.effects[src.effect_id].effect_commands if src is not None and src.effect_id >= 0 else []
        first = next((int(c.a) for c in cmds if c.type == EC_SET), None)
        mine = [EffectCommand(type=c.type, a=_TRADE_COG, b=c.b, c=c.c, d=c.d)
                for c in cmds if c.type == EC_SET and int(c.a) == first]
        if not mine:
            print("       WARNING: card 467: no Incendiaries in this game to copy — skipped")
            return True
        _add_auto_fire_tech(dat, civ_index, mine, age_req=_INCENDIARIES, name="C-Bonus, Incendiary Trade Cogs")
        return True

    if bonus_id in _DOUBLE_ARMOR_BONUSES:
        label, armour_techs = _DOUBLE_ARMOR_BONUSES[bonus_id]
        for tid in armour_techs:
            src = dat.techs[tid]
            if not 0 <= src.effect_id < len(dat.effects):
                continue
            cmds = [deepcopy(c) for _ in range(mult) for c in dat.effects[src.effect_id].effect_commands]
            _add_auto_fire_tech(dat, civ_index, cmds, age_req=tid, name=f"C-Bonus, Double {src.name}")
        return True

    # ── Free monastery tech sets ──────────────────────────────────────────────
    if bonus_id == 156:          # {SANCTITY, FERVOR} free
        _add_auto_fire_tech(dat, civ_index,
                            _free_tech_cmds([_SANCTITY, _FERVOR]),
                            name="C-Bonus, free Sanctity+Fervor")
        return True

    if bonus_id == 157:          # {ATONEMENT, ILLUMINATION} free
        _add_auto_fire_tech(dat, civ_index,
                            _free_tech_cmds([_ATONEMENT, _ILLUMINATION]),
                            name="C-Bonus, free Atonement+Illumination")
        return True

    if bonus_id == 158:          # {THEOCRACY, BLOCK_PRINTING} free
        _add_auto_fire_tech(dat, civ_index,
                            _free_tech_cmds([_THEOCRACY, _BLOCK_PRINTING]),
                            name="C-Bonus, free Theocracy+BlockPrinting")
        return True

    if bonus_id == 152:          # {REDEMPTION} free
        _add_auto_fire_tech(dat, civ_index,
                            _free_tech_cmds([_REDEMPTION]),
                            name="C-Bonus, free Redemption")
        return True

    if bonus_id == 339:          # Military production buildings and Docks provide food
        # Vanilla tech 1084 does `ADD class 3 Building attr 27 += 55`, i.e. EVERY
        # building including Houses, Mills and Farms.  Scope it to the buildings
        # the card names instead.
        #
        # Attribute 27 is AmountThirdStorage — resource_storages[2].  On every
        # military building and Dock that slot already ships as (type 0 = food,
        # amount 0, flag 8), so adding to it yields food.  Two exceptions ship
        # the slot EMPTY (type -1), and an EffectCommand can only change a slot's
        # amount, never its type — so the Krepost and the Harbor need the slot
        # opened by hand first, on this civ's own unit copies.
        amount = 55.0 * mult
        for uid in _FOOD_BUILDING_SLOT_FIXUPS:
            if uid >= len(dat.civs[civ_index].units):
                continue
            u = dat.civs[civ_index].units[uid]
            if u is None or len(u.resource_storages) < 3:
                continue
            if u.resource_storages[2].type == -1:
                slots = list(u.resource_storages)
                slots[2] = ResourceStorage(type=0, amount=0.0, flag=8)
                u.resource_storages = tuple(slots)
        cmds = [EffectCommand(type=EC_ADD, a=uid, b=-1, c=27, d=amount)
                for uid in _FOOD_BUILDINGS]
        _add_auto_fire_tech(dat, civ_index, cmds,
                            name="C-Bonus, military buildings + Docks give food")
        print(f"       Food buildings: {len(cmds)} buildings give +{amount:g} food "
              f"({len(_FOOD_BUILDING_SLOT_FIXUPS)} storage slots opened)")
        return True

    if bonus_id == 140:          # Wonders cost no wood and provide +50 population
        # The catalog's EC_ADD attribute 21 +50 changed an EMPTY storage slot:
        # every Wonder ships with all three typed -1, and an effect can't type
        # one, so the card did nothing (#172).  Written on this civ's own
        # Wonders as the game's Rock Church holds its population: type 4 (room,
        # like a House) and type 32 (bonus population cap, Goths' +10), flag 4
        # = while it stands.  One Wonder counts, as in KM's original: the civ
        # starts with 1.1 of the unused resource 56, a Wonder needs 1 of it
        # where its wood was (flag 0: checked, not paid — the card's "no
        # wood"), and holds -1 from its foundation on (flag 2), given back if
        # it falls.  The user chose room + cap and one Wonder (2026-12-04).
        amount = 50.0 * multiplier
        civ = dat.civs[civ_index]
        for uid in _WONDER_UNITS:
            u = civ.units[uid] if uid < len(civ.units) else None
            if u is None or u.creatable is None or len(u.resource_storages) < 3:
                continue
            u.resource_storages = (ResourceStorage(type=4, amount=amount, flag=4),
                                   ResourceStorage(type=32, amount=amount, flag=4),
                                   ResourceStorage(type=_ONE_WONDER_RES, amount=-1.0, flag=2))
            costs = [c for c in u.creatable.resource_costs if c.type != 1]      # no wood
            costs = [ResourceCost(type=_ONE_WONDER_RES, amount=1, flag=0), *costs]
            costs += [ResourceCost(type=-1, amount=0, flag=0)] * (3 - len(costs))
            u.creatable.resource_costs = tuple(costs[:3])
        civ.resources[_ONE_WONDER_RES] = 1.1
        print(f"       Wonders: +{amount:g} population and population limit, no wood, one at a time")
        return True

    if bonus_id == _ELEVATION_BONUS:     # Buildings on any elevation (Thracians, #74)
        # No effect command does this: it is each building's own hill_mode
        # (0 = any elevation), set on the Thracians' copies.  Read from the
        # player's DAT, so buildings a patch adds or moves follow along; the
        # Thracians leave Town Centers and wonders alone, and so do we.
        thr = _thracian_civ(dat)
        if thr is None:
            print("       WARNING: bonus 458: no Thracian civ in this game's data — skipped")
            return True
        ours, theirs = dat.civs[civ_index].units, dat.civs[thr].units
        changed = 0
        for uid in range(min(len(ours), len(theirs))):
            u, t = ours[uid], theirs[uid]
            if u is None or t is None or u.type != 80:
                continue
            if t.hill_mode == 0 and u.hill_mode != 0:
                u.hill_mode = 0
                changed += 1
        print(f"       Any elevation: {changed} buildings (as the Thracians')")
        return True

    if bonus_id == _FORT_AURA_BONUS:     # Castles/towers speed up miners + lumberjacks (Thracians, #74)
        # The Thracian Fort (their Castle upgrade) carries six aura tasks
        # (action 155, attribute 13 work rate, x1.15 in 10 tiles) on
        # Lumberjacks and Stone/Gold Miners.  Copy them onto this civ's own
        # Castle and towers, as Unhinged Empires appends Cao Cao's aura.
        src = _thracian_fort_auras(dat)
        if not src:
            print("       WARNING: bonus 459: no Thracian Fort aura in this game's data — skipped")
            return True
        added = 0
        for uid in _FORT_AURA_BUILDINGS:
            if uid >= len(dat.civs[civ_index].units):
                continue
            u = dat.civs[civ_index].units[uid]
            if u is None or not getattr(u, "bird", None):
                continue
            for t in src:
                task = deepcopy(t)
                task.id = len(u.bird.tasks)
                task.work_value_1 = t.work_value_1 * mult
                u.bird.tasks.append(task)
            added += 1
        # ...and switch the aura on.  ADD rather than SET keeps each building's
        # other Combat Ability bits (Bessian Metalworking adds bit 4 the same
        # way); on a Castle it lands on the Thracians' own 34.  The bit is not
        # scaled by the multiplier.
        _add_auto_fire_tech(
            dat, civ_index,
            [EffectCommand(type=EC_ADD, a=uid, b=-1, c=_COMBAT_ABILITY_ATTR, d=float(_AURA_ENABLE_BIT))
             for uid in _FORT_AURA_BUILDINGS],
            name="C-Bonus 459, castle/tower aura on")
        print(f"       Work-rate aura: {len(src)} tasks (+{src[0].work_value_1 * mult:.0%} in "
              f"{src[0].work_range:g} tiles) on {added} buildings, aura bit {_AURA_ENABLE_BIT} added")
        return True

    if bonus_id == _WOODEN_CASTLE_BONUS:  # Wooden Castles (the user's design, 2026-10-24)
        if _wooden_castle(dat, civ_index):
            print(f"       Wooden Castles: the Wooden Fort's look, {_WOODEN_CASTLE_HP} HP, "
                  f"300 stone + 500 wood, {_WOODEN_CASTLE_BUILD_TIME} s")
        else:
            print("       WARNING: bonus 460: no 4x4 Wooden Fort (unit 2600) in this game's data — skipped")
        return True

    if bonus_id == 404:          # Mining Camp technologies free (Bohemians)
        _add_auto_fire_tech(dat, civ_index,
                            _free_tech_cmds(_MINING_CAMP_TECHS),
                            name="C-Bonus, free Mining Camp techs")
        return True

    if bonus_id in _UNIT_SKIN_BONUSES:
        return _apply_unit_skin(dat, civ_index, _UNIT_SKIN_BONUSES[bonus_id], extra_unit_strings)

    if bonus_id in _UNLOCK_UNIT_BONUSES and _UNLOCK_UNIT_BONUSES[bonus_id].get("rebuild"):
        spec = _UNLOCK_UNIT_BONUSES[bonus_id]
        made = _rebuild_unlock_techs(dat, civ_index, spec)
        _card_tech_copies(dat, civ_index).update(made)
        print(f"       {spec['name']} unlocked: techs rebuilt for this civ {made}")
        _name_chronicles_units(dat, civ_index, spec, made, extra_strings, extra_unit_strings)
        return True

    if bonus_id in _UNLOCK_UNIT_BONUSES:
        spec = _UNLOCK_UNIT_BONUSES[bonus_id]
        if _CHRONICLES_UU_CARDS.get(get_km_uu_index(civ_def or {})) == bonus_id:
            print(f"       {spec['name']}: already this civ's unique unit — card skipped")
            return True
        seen: dict = {}
        allocated = [
            new_tid
            for tid in spec["techs"]
            if (new_tid := _allocate_tech(dat, tid, civ_index, seen, tech_remaps)) != -1
        ]
        if not allocated:
            print(f"       WARNING: {spec['name']} unlock allocated no techs "
                  f"(bonus {bonus_id}) — unit will not appear")
            return True
        _card_tech_copies(dat, civ_index).update(
            {o: c for o, c in seen.items() if c != o and c != -1})
        print(f"       {spec['name']} unlocked: {len(allocated)} techs allocated "
              f"{spec['techs']}→{tuple(allocated)}")
        for uid, hp in spec.get("hp", {}).items():
            unit = dat.civs[civ_index].units[uid]
            if unit is not None:
                unit.hit_points = hp
        if spec.get("names"):
            _name_chronicles_units(dat, civ_index, spec, seen,
                                   extra_strings, extra_unit_strings)
        return True

    if bonus_id == 155:          # {ELITE_BATTLE_ELEPHANT, Royal Battle Elephant} free
        # Royal Battle Elephant is a civ-specific tech created by bonus 309 —
        # only meaningful (and only present in the DAT) if 309 is also on
        # this civ's bonus list and was applied first. civ_def bonus order
        # matters here: 309 must come before 155 in bonuses[0].
        #
        # Staged on purpose (two auto-fire techs, not one): vanilla's
        # telescoping free-tech chains (e.g. Bulgarians' free Man-at-Arms ->
        # Long Swordsman -> Two-Handed Swordsman, tech 693) work because each
        # tier has its OWN age gate strictly higher than the previous tier's,
        # so each tier's "now eligible" moment always lands on a fresh age
        # transition — the engine's natural recheck point. Royal Battle
        # Elephant has no age gate of its own (only "Elite Battle Elephant
        # done"), so zeroing both techs' cost unconditionally from turn 0
        # gives the engine no later event to notice Royal became eligible
        # once Elite finishes mid-Imperial-Age. Gating the second wrapper on
        # tech 631 itself makes ITS firing (and therefore its EC_TECH_COST/
        # TIME application to Royal) a discrete event correlated with
        # Elite's actual completion, instead of speculative turn-0 state.
        _ELITE_BATTLE_ELEPHANT_TECH = 631
        _add_auto_fire_tech(dat, civ_index,
                            _free_tech_cmds([_ELITE_BATTLE_ELEPHANT_TECH]),
                            name="C-Bonus, free Elite Battle Elephant")
        royal_tid = _find_upgrade_tech(dat, _BATTLE_ELEPHANT, _ROYAL_ELEPHANT,
                                       civ_filter=civ_index)
        if royal_tid is not None:
            _add_auto_fire_tech(dat, civ_index,
                                _free_tech_cmds([royal_tid]),
                                age_req=_ELITE_BATTLE_ELEPHANT_TECH,
                                name="C-Bonus, free Royal Battle Elephant")
        else:
            print("       WARNING: bonus 155 fired without a Royal Battle Elephant "
                  "tech for this civ (bonus 309 missing or applied after 155) — "
                  "only Elite Battle Elephant made free")
        return True

    if bonus_id == 261:          # Elite Steppe Lancer (+ Royal Lancer) upgrade free
        # KM's original source frees BOTH Elite Steppe Lancer and Royal
        # Lancer from one combined effect (mirrors bonus 155's
        # ELITE_BATTLE_ELEPHANT+royalElephantTech pairing). Royal Lancer
        # didn't exist in this codebase when 261 was first implemented here,
        # so it only freed the elite tier — same gap 155 had, same staged
        # fix: the second wrapper is gated on tid itself, not unconditional,
        # so its cost-zeroing lands as a fresh event correlated with the
        # elite tier's completion (see _add_upgrade_tier_tech's repeatable
        # comment for the other half of this fix).
        tid = _find_upgrade_tech(dat, _STEPPE_LANCER, _ELITE_STEPPE_LANCER)
        if tid is not None:
            _add_auto_fire_tech(dat, civ_index,
                                _free_tech_cmds([tid]),
                                name="C-Bonus, Elite Steppe Lancer free")
            royal_tid = _find_upgrade_tech(dat, _STEPPE_LANCER, _ROYAL_LANCER,
                                           civ_filter=civ_index)
            if royal_tid is not None:
                _add_auto_fire_tech(dat, civ_index,
                                    _free_tech_cmds([royal_tid]),
                                    age_req=tid,
                                    name="C-Bonus, Royal Lancer free")
        return True

    # ── Economic resource bonuses ─────────────────────────────────────────────
    if bonus_id == 189:          # +500 gold in Imperial Age
        amount = 500.0 * mult
        cmds = [EffectCommand(type=EC_RESOURCE, a=3, b=1, c=-1, d=amount)]
        _add_auto_fire_tech(dat, civ_index, cmds, age_req=103,
                            name=f"C-Bonus, +{int(amount)} gold Imperial")
        return True

    if bonus_id == 210:          # +50 each resource per age advance (Feudal/Castle/Imperial)
        amount = 50.0 * mult
        for age_req in [101, 102, 103]:
            cmds = [EffectCommand(type=EC_RESOURCE, a=res, b=1, c=-1, d=amount)
                    for res in range(4)]
            _add_auto_fire_tech(dat, civ_index, cmds, age_req=age_req,
                                name=f"C-Bonus, +{int(amount)} each res age{age_req}")
        return True

    # ── Unit combat bonuses ───────────────────────────────────────────────────
    if bonus_id == 208:          # Elephants +25% attack speed (reload_time × 0.8)
        d_val = 0.8 ** mult
        cmds = [EffectCommand(type=EC_MULTIPLY, a=uid, b=-1, c=10, d=d_val)
                for uid in _ELEPHANT_UNITS]
        _add_auto_fire_tech(dat, civ_index, cmds,
                            name="C-Bonus, elephants +25% attack speed")
        return True

    # ── Villager/eco bonuses ──────────────────────────────────────────────────
    if bonus_id == 120:          # Farmers work 15% faster (work_rate attr 13)
        cmds = [EffectCommand(type=EC_MULTIPLY, a=uid, b=-1, c=13, d=rate ** mult)
                for uid, rate in _FARMER_WORK_RATES]
        _add_auto_fire_tech(dat, civ_index, cmds,
                            name="C-Bonus, farmers 15% faster")
        return True

    # ── Technology cost bonuses ───────────────────────────────────────────────
    if bonus_id == 125:          # Blacksmith upgrades cost no gold
        bs_ids = _blacksmith_tech_ids(dat)
        cmds = [EffectCommand(type=EC_TECH_COST, a=tid, b=3, c=0, d=0.0)
                for tid in bs_ids]
        if cmds:
            _add_auto_fire_tech(dat, civ_index, cmds,
                                name="C-Bonus, blacksmith no gold")
        return True

    if bonus_id == 234:          # Market techs cost no gold
        mkt_ids = _market_tech_ids(dat)
        cmds = [EffectCommand(type=EC_TECH_COST, a=tid, b=3, c=0, d=0.0)
                for tid in mkt_ids]
        if cmds:
            _add_auto_fire_tech(dat, civ_index, cmds,
                                name="C-Bonus, market no gold")
        return True

    if bonus_id == 137:          # -50% food cost on Blacksmith + Siege Workshop techs
        factor = 0.5 ** mult
        tids = _blacksmith_tech_ids(dat) + _siege_workshop_tech_ids(dat)
        cmds = [
            EffectCommand(type=EC_TECH_COST, a=tid, b=0, c=0, d=rc.amount * factor)
            for tid in tids
            for rc in dat.techs[tid].resource_costs
            if rc.flag == 1 and rc.type == 0
        ]
        if cmds:
            _add_auto_fire_tech(dat, civ_index, cmds,
                                name="C-Bonus, -50% food blacksmith+siege techs")
        return True

    if bonus_id == 138:          # -50% cost on all Stable techs
        factor = 0.5 ** mult
        cmds = [
            EffectCommand(type=EC_TECH_COST, a=tid, b=rc.type, c=0, d=rc.amount * factor)
            for tid in _stable_tech_ids(dat)
            for rc in dat.techs[tid].resource_costs
            if rc.flag == 1
        ]
        if cmds:
            _add_auto_fire_tech(dat, civ_index, cmds,
                                name="C-Bonus, -50% cost stable techs")
        return True

    if bonus_id == 290:          # Barracks technologies cost -50%
        factor = 0.5 ** mult
        cmds = [
            EffectCommand(type=EC_TECH_COST, a=tid, b=rc.type, c=0, d=rc.amount * factor)
            for tid in _barracks_tech_ids(dat)
            for rc in dat.techs[tid].resource_costs
            if rc.flag == 1
        ]
        if cmds:
            _add_auto_fire_tech(dat, civ_index, cmds,
                                name="C-Bonus, -50% barracks tech cost")
        return True

    # ── No houses + −100 starting wood (Huns iconic bonus) ───────────────────
    if bonus_id == 131:
        _TECH_MINUS100_WOOD = 225    # "C-Bonus, -100w" — fires after TC spawn
        _TECH_REMOVE_HOUSES = 289    # "[EW] Remove hun houses" — EC_SET on house units
        for tid in (_TECH_MINUS100_WOOD, _TECH_REMOVE_HOUSES):
            new_tid = _allocate_tech(dat, tid, civ_index)
            if new_tid >= 0:
                _multiply_effect(dat, dat.techs[new_tid].effect_id, multiplier)
        # The vanilla Huns TT effect hardcodes EC_RESOURCE a=4 b=1 d=2000
        # (population headroom) which is what actually removes the house cap.
        # Techs 225/289 do not contain this command, so we add it to the TT effect.
        # The same effect's type=2 on the House is what hides the build button;
        # 289 only rewrites house stats, so without it the pop cap went but the
        # House stayed buildable (issue #40).
        tt_eff_id = dat.civs[civ_index].tech_tree_id
        dat.effects[tt_eff_id].effect_commands += [
            EffectCommand(type=1, a=4, b=1, c=-1, d=2000.0),
            EffectCommand(type=EC_ENABLE, a=70, b=0, c=-1, d=0.0),
        ]
        return True

    # ── Cavalier in Castle Age ────────────────────────────────────────────────
    if bonus_id == 103:          # Cavalier upgrade available in Castle Age
        _TECH_CAVALIER = 209
        _TECH_PALADIN = 265
        _KNIGHT_MAKE_AVAIL = 166   # "Knight (make avail)" — fires at Castle Age
        src = dat.techs[_TECH_CAVALIER]
        new_tech = deepcopy(src)
        new_tech.civ = civ_index
        # Require Castle Age (102) + Knight make-avail (166), count=2.
        # Since 166 fires automatically when Castle Age is reached, Cavalier
        # becomes researchable the moment the civ enters Castle Age.
        new_tech.required_techs = (102, _KNIGHT_MAKE_AVAIL, -1, -1, -1, -1)
        new_tech.required_tech_count = 2
        eid = src.effect_id
        if 0 <= eid < len(dat.effects):
            new_eff = deepcopy(dat.effects[eid])
            dat.effects.append(new_eff)
            new_tech.effect_id = len(dat.effects) - 1
        dat.techs.append(new_tech)
        new_cav_id = len(dat.techs) - 1

        # Allocate a civ-specific Paladin tech whose prerequisite points to
        # new_cav_id instead of 209, so it unlocks after the Castle-Age Cavalier.
        pal_src = dat.techs[_TECH_PALADIN]
        new_pal = deepcopy(pal_src)
        new_pal.civ = civ_index
        reqs = list(new_pal.required_techs)
        if _TECH_CAVALIER in reqs:
            reqs[reqs.index(_TECH_CAVALIER)] = new_cav_id
        new_pal.required_techs = tuple(reqs)
        pal_eid = pal_src.effect_id
        if 0 <= pal_eid < len(dat.effects):
            new_pal_eff = deepcopy(dat.effects[pal_eid])
            dat.effects.append(new_pal_eff)
            new_pal.effect_id = len(dat.effects) - 1
        dat.techs.append(new_pal)

        # Disable both originals so neither renders a duplicate button.
        tt_eff_id = dat.civs[civ_index].tech_tree_id
        dat.effects[tt_eff_id].effect_commands.extend([
            EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(_TECH_CAVALIER)),
            EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(_TECH_PALADIN)),
        ])
        return True

    if bonus_id == 247:          # Parthian Tactics available in Castle Age
        # Parthian Tactics only.  This used to move EVERY Imperial Archery Range
        # tech, assuming Parthian Tactics was the only one: Arbalester, Heavy
        # Cavalry Archer, Imperial Skirmisher, Elite Genitour, Heavy Mounted
        # Crossbowman (even with the unit unticked) and more all came a whole
        # age early, and a copy whose original the tree had unlocked with
        # type=8 showed as a second button (reported 2026-10-10).
        _ARCHERY_RANGE = 87
        _TECH_PARTHIAN_TACTICS = 436
        tt_eff_id = dat.civs[civ_index].tech_tree_id
        t = dat.techs[_TECH_PARTHIAN_TACTICS]
        locs = getattr(t, 'research_locations', [])
        if not locs or locs[0].location_id != _ARCHERY_RANGE or 103 not in t.required_techs:
            print(f"       WARNING: bonus 247: tech {_TECH_PARTHIAN_TACTICS} is no longer the "
                  f"Imperial Archery Range Parthian Tactics — Parthian Tactics stays Imperial")
            return True
        new_tech = deepcopy(t)
        new_tech.civ = civ_index
        reqs = list(new_tech.required_techs)
        reqs[reqs.index(103)] = 102        # shift: Imperial → Castle Age
        new_tech.required_techs = tuple(reqs)
        eid = t.effect_id
        if 0 <= eid < len(dat.effects):
            new_eff = deepcopy(dat.effects[eid])
            dat.effects.append(new_eff)
            new_tech.effect_id = len(dat.effects) - 1
        dat.techs.append(new_tech)
        dat.effects[tt_eff_id].effect_commands.append(
            EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(_TECH_PARTHIAN_TACTICS))
        )
        return True

    if bonus_id == 286:          # Can upgrade Bombard Cannons to Houfnice (Imperial Age gated)
        # Tech 787 (Houfnice) requires Chemistry (47) as its prerequisite in vanilla.
        # If bonus 283 is also present, Chemistry becomes Castle-Age — without an
        # explicit Imperial Age gate, Houfnice would unlock immediately after Castle-Age
        # Chemistry fires.  We add Imperial Age (103) as an additional required tech
        # so Houfnice stays gated behind Imperial Age regardless of Chemistry's age.
        _HOUFNICE_TECH = 787
        _IMPERIAL_AGE  = 103
        seen_h: dict[int, int] = {}
        new_tid = _allocate_tech(dat, _HOUFNICE_TECH, civ_index, seen_h, tech_remaps)
        if new_tid < 0:
            return False
        _multiply_effect(dat, dat.techs[new_tid].effect_id, multiplier)
        t = dat.techs[new_tid]
        reqs = list(t.required_techs)
        if _IMPERIAL_AGE not in reqs:
            free_slot = next((i for i, r in enumerate(reqs) if r < 0), None)
            if free_slot is not None:
                reqs[free_slot] = _IMPERIAL_AGE
                t.required_techs = reqs
                t.required_tech_count = sum(1 for r in reqs if r >= 0)
        return True

    if bonus_id == 283:          # Chemistry and Hand Cannoneer available in Castle Age
        # Mirror the actual Bohemian mechanism rather than creating a Chemistry clone.
        #
        # How Bohemians work (from DAT inspection):
        #   Chemistry (47): required_techs=[103, 800], count=1  ← OR-logic
        #   Tech 800 ('C-Bonus, Earlier Chemistry', civ=39): fires at Castle Age (102).
        #     Its firing satisfies Chemistry's OR-prereq, making Chemistry researchable
        #     at Castle Age.  Chemistry itself is NOT auto-fire — the player still pays
        #     for it; it just becomes available one age early.
        #   Tech 801 ('C-Bonus, Earlier Hand Cannon', civ=39): required_techs=[113, 47]
        #     count=2 — fires when Castle Age (via tech 113 'Dupl. Castle Age') AND
        #     Chemistry are both done.
        #   HC make-avail (85): required_techs=[103, 47, 285, 801], count=2.
        #     For Bohemians in Castle Age: 47 + 801 = count 2 → HC unlocked.
        #     For all other civs in Imperial Age: 103 + 47 = count 2 → HC unlocked.
        #
        # We clone 800 and 801 for our civ; then clone HC make-avail pointing to our
        # 801 clone.  Chemistry (47) is NOT disabled — it stays global, fires via
        # OR-logic, and all Chemistry-dependent techs (Bombard Cannon tech 188,
        # Bombard Tower 64, Cannon Galleon 37, etc.) remain intact.
        _EARLIER_CHEMISTRY = 800
        _EARLIER_HC_PREREQ = 801
        _HC_MAKE_AVAIL     = 85
        _CHEMISTRY         = 47

        seen_283: dict[int, int] = {}
        new_800_id = _allocate_tech(dat, _EARLIER_CHEMISTRY, civ_index, seen_283, tech_remaps)
        new_801_id = _allocate_tech(dat, _EARLIER_HC_PREREQ, civ_index, seen_283, tech_remaps)

        # Chemistry (47) already has required_techs=[103, 800, -1, -1, -1, -1], count=1
        # (OR-logic: Imperial Age or Bohemian Castle-Age trigger).  The engine checks
        # specific tech IDs, so our clone (new_800_id) must be added to a free slot —
        # otherwise Chemistry only unlocks for the original Bohemian civ (ID 800).
        if new_800_id >= 0:
            chem = dat.techs[_CHEMISTRY]
            reqs = list(chem.required_techs)
            free = next((i for i, r in enumerate(reqs) if r < 0), None)
            if free is not None:
                reqs[free] = new_800_id
                chem.required_techs = reqs
                # required_tech_count stays 1 — OR-logic already set

        # Clone HC make-avail wired to our 801 clone so it fires at Castle Age.
        if new_801_id >= 0:
            hc_src = dat.techs[_HC_MAKE_AVAIL]
            new_hc = deepcopy(hc_src)
            new_hc.civ = civ_index
            new_hc.required_techs = (_CHEMISTRY, new_801_id, -1, -1, -1, -1)
            new_hc.required_tech_count = 2
            hc_eid = hc_src.effect_id
            if 0 <= hc_eid < len(dat.effects):
                new_hc_eff = deepcopy(dat.effects[hc_eid])
                dat.effects.append(new_hc_eff)
                new_hc.effect_id = len(dat.effects) - 1
            dat.techs.append(new_hc)
        return True

    if bonus_id == 81:           # No buildings required to advance ages or unlock buildings
        # Mirrors the Khmer mechanism: tech 638 (civ=28, req_count=0) auto-fires
        # at game start for the Khmer, and every building requirement they skip
        # lists it as one OR-option (required_tech_count=1): the three Shadow
        # Node+ age gates 659/660/661, and the Mill (666), Barracks/Donjon (667),
        # Blacksmith (668) and Farms (216) nodes.  Linking only the age gates
        # left a Barracks needed for the Stable and Range (#126).  So: a copy of
        # 638 for this civ, standing in for it everywhere through the shared
        # alt-prereq gate, which takes one slot per dependent however many civs
        # in the mod have the card (directly, the fourth one ran out of slots).
        n_before = len(dat.techs)
        new_req = deepcopy(dat.techs[638])   # Khmer requirement (req_count=0, no effect)
        new_req.civ = civ_index
        new_req.name = 'C-Bonus, No building requirement'
        dat.techs.append(new_req)
        n = _add_alt_prereq(dat, 638, len(dat.techs) - 1, limit=n_before)
        print(f"       No building requirements: {n} requirements open to this civ")
        return True

    if bonus_id == 352:          # Siege Engineers available in Castle Age
        # Jurchens (civ 52) use this same pattern: civ-specific tech 978 fires
        # when Castle Age (102) is reached; tech 377 (Siege Engineers) already
        # has OR semantics (count=1) with [103, 978, ...] — satisfying either
        # Imperial Age OR tech 978 makes the button appear.
        # We clone tech 978 for our civ and add the new ID to a free slot in 377.
        _SIEGE_ENG   = 377
        _JURCHEN_REQ = 978   # template: civ=52, req=[102], fires at Castle Age

        # Pre-flight: verify tech 377 still has a free slot before we try to fill it.
        _free = sum(1 for r in dat.techs[_SIEGE_ENG].required_techs if r == -1)
        if _free == 0:
            raise RuntimeError(
                "bonus 352: tech 377 (Siege Engineers) has no free required_techs slots — "
                "too many civs with bonus 352 in this batch."
            )

        template = dat.techs[_JURCHEN_REQ]
        new_req = deepcopy(template)
        new_req.civ = civ_index
        new_req.name = 'C-Bonus, Siege Engineers Castle Age'
        dat.techs.append(new_req)
        new_req_id = len(dat.techs) - 1

        siege_eng = dat.techs[_SIEGE_ENG]
        req_list = list(siege_eng.required_techs)
        filled = False
        for i, r in enumerate(req_list):
            if r == -1:
                req_list[i] = new_req_id
                filled = True
                break
        if not filled:
            raise RuntimeError('bonus 352: no free slot in required_techs for tech 377')
        siege_eng.required_techs = tuple(req_list)

        return True

    if bonus_id == 221:          # Spearman/Militia upgrades one age earlier (except Man-at-Arms)
        # Shift Castle Age (102) Barracks techs to Feudal Age (101), and
        # Imperial Age (103) Barracks techs to Castle Age (102).
        # Man-at-Arms (gated on Feudal Age 101) is intentionally excluded.
        #
        # Only techs that upgrade one Spearman/Militia-line unit into another.
        # Every age-gated Barracks tech used to move: Squires and Gambesons
        # came in Feudal, and Elite Varangian Guard in Castle Age as a second
        # button beside its type=8-unlocked original (reported 2026-10-10).
        _SHIFT = {103: 102, 102: 101}
        _LINE_UNITS = {74, 75, 77, 473, 567,   # Militia line
                       93, 358, 359}           # Spearman line
        tt_eff_id = dat.civs[civ_index].tech_tree_id
        barracks_ids = set(_barracks_tech_ids(dat))
        tree_units = _tree_unit_ids(civ_def or {})
        # Collect techs already disabled for this civ (used in Filter A below)
        tt_disabled = {int(ec.d) for ec in dat.effects[tt_eff_id].effect_commands if ec.type == 102}
        orig_to_new: dict[int, int] = {}   # orig_tid → new tech index
        for orig_tid in _barracks_tech_ids(dat):
            t = dat.techs[orig_tid]
            if t.civ != -1:
                continue   # skip civ-specific techs (e.g. Legionary civ=43); only clone globals
            reqs = list(t.required_techs)
            shift_idx = next((j for j, r in enumerate(reqs) if r in _SHIFT), None)
            if shift_idx is None:
                continue   # no age gate to shift (or Feudal Age gate = Man-at-Arms)
            # Filter A: skip if any non-barracks prereq is already disabled for this civ.
            # This excludes DLC/Chronicles shadow techs (e.g. 'Paphos Shadow Tech' 1138)
            # that are type=102 disabled for all vanilla civs, which would otherwise create
            # an unresearchable duplicate tech at the same button slot as the real one.
            if any(r not in (-1, 101, 102, 103) and r not in barracks_ids and r in tt_disabled
                   for r in reqs):
                continue
            # Filter B: skip if the tech upgrades units that aren't in this civ's tree.
            # This excludes DLC units (Elite War Dog, Fire Lancer, Hoplite, Champi Warrior, etc.)
            # that would otherwise get cloned and appear as researchable at the Barracks.
            eid_check = t.effect_id
            if not 0 <= eid_check < len(dat.effects):
                continue
            upgrades = [(int(ec.a), int(ec.b)) for ec in dat.effects[eid_check].effect_commands
                        if ec.type == EC_UPGRADE]
            if not any(a in _LINE_UNITS and b in _LINE_UNITS for a, b in upgrades):
                continue
            upgrade_srcs = {a for a, _ in upgrades}
            if not upgrade_srcs.intersection(tree_units):
                continue
            new_tech = deepcopy(t)
            new_tech.civ = civ_index
            new_reqs = list(new_tech.required_techs)
            new_reqs[shift_idx] = _SHIFT[reqs[shift_idx]]
            new_tech.required_techs = tuple(new_reqs)
            eid = t.effect_id
            if 0 <= eid < len(dat.effects):
                new_eff = deepcopy(dat.effects[eid])
                dat.effects.append(new_eff)
                new_tech.effect_id = len(dat.effects) - 1
            new_idx = len(dat.techs)
            dat.techs.append(new_tech)
            orig_to_new[orig_tid] = new_idx
            dat.effects[tt_eff_id].effect_commands.append(
                EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(orig_tid))
            )
        # Fix prerequisite chains: new copies of upper-tier techs (e.g. Two-Handed
        # Swordsman, Champion) still reference the original lower-tier tech IDs which
        # are now disabled.  Replace those references with the newly-created copies so
        # the entire upgrade chain remains researchable one age earlier.
        for orig_tid, new_idx in orig_to_new.items():
            nt = dat.techs[new_idx]
            new_reqs = list(nt.required_techs)
            changed = False
            for j, r in enumerate(new_reqs):
                if r in orig_to_new:
                    new_reqs[j] = orig_to_new[r]
                    changed = True
            if changed:
                nt.required_techs = tuple(new_reqs)
        # Disable civ-specific barracks techs that this civ should never see.
        # The engine ignores tech.civ for building-display purposes (it only
        # controls auto-fire), so a civ-specific tech like Legionary (civ=43)
        # will appear for any civ whose prerequisites happen to be satisfied.
        # Our type=102 commands above also mark disabled techs as "done" for
        # prereq checking, which can inadvertently satisfy e.g. Legionary's
        # requirement for Long Swordsman.  Explicitly disable them all.
        for btid in barracks_ids:
            bt = dat.techs[btid]
            if bt.civ not in (-1, civ_index) and btid not in orig_to_new:
                dat.effects[tt_eff_id].effect_commands.append(
                    EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(btid))
                )
        return True

    # ── Archer cost reductions ────────────────────────────────────────────────
    if bonus_id == 133:          # Foot archers and skirmishers cost -10/20/30%
        # Three compounding multipliers applied per age advance.
        # 0.9 × 0.889 × 0.875 ≈ 0.7  (i.e. -30% total in Imperial Age)
        all_units = _FOOT_ARCHER_UNITS + _SKIRMISHER_UNITS
        for age_req, factor in [(101, 0.9 ** mult), (102, 0.889 ** mult), (103, 0.875 ** mult)]:
            cmds = [EffectCommand(type=EC_MULTIPLY, a=uid, b=-1, c=100, d=factor)
                    for uid in all_units]
            _add_auto_fire_tech(dat, civ_index, cmds, age_req=age_req,
                                name=f"C-Bonus, foot archers+skirms cost -{10 + (age_req - 101) * 10}%")
        return True

    # ── 2×2 Farms ─────────────────────────────────────────────────────────────
    if bonus_id == 330:          # Farms are 2×2 instead of 3×3 tile footprint
        # Directly resize this civ's farm units from clearance 1.5 (3×3 tiles)
        # to 1.0 (2×2 tiles). Affects collision, clearance, and outline sizes.
        for uid in _FARM_UNITS:
            if uid >= len(dat.civs[civ_index].units):
                continue
            u = dat.civs[civ_index].units[uid]
            if u is None:
                continue
            if abs(u.collision_size_x - 1.5) < 0.01:
                u.collision_size_x = 1.0
            if abs(u.collision_size_y - 1.5) < 0.01:
                u.collision_size_y = 1.0
            cx, cy = u.clearance_size
            u.clearance_size = (
                1.0 if abs(cx - 1.5) < 0.01 else cx,
                1.0 if abs(cy - 1.5) < 0.01 else cy,
            )
            if abs(u.outline_size_x - 1.5) < 0.01:
                u.outline_size_x = 1.0
            if abs(u.outline_size_y - 1.5) < 0.01:
                u.outline_size_y = 1.0
        return True

    # ── Feudal Age Knights ────────────────────────────────────────────────────
    if bonus_id == 332:          # Knights available in Feudal Age (30HP version → upgrades to Knight)
        # Step 0: copy Knight (38) data into unit slot 1262 for this civ.
        # Slot 1262 is vanilla "Ekeshik" which has train_location.unit_id=-1 so it
        # can't be trained from anywhere. Copying Knight data gives it the Stable
        # train location (btn 2) and correct graphics, then we reduce the stats.
        knight = dat.civs[civ_index].units[_KNIGHT]
        if knight is not None and _FEUDAL_KNIGHT < len(dat.civs[civ_index].units):
            feudal_knight = deepcopy(knight)
            feudal_knight.id        = _FEUDAL_KNIGHT
            feudal_knight.enabled   = 0    # starts hidden; EC_ENABLE fires at Feudal Age
            feudal_knight.hit_points = 30
            feudal_knight.speed      = 1.25
            feudal_knight.line_of_sight = 3.0
            if feudal_knight.bird is not None:
                feudal_knight.bird.search_radius = 3.0
            if feudal_knight.creatable and feudal_knight.creatable.train_locations:
                feudal_knight.creatable.train_locations[0].train_time = 45
            dat.civs[civ_index].units[_FEUDAL_KNIGHT] = feudal_knight

        # Tech 1: make Feudal Knight available at Feudal Age
        avail_cmds = [EffectCommand(type=EC_ENABLE, a=_FEUDAL_KNIGHT, b=1, c=-1, d=0.0)]
        avail_eff = Effect(name="Feudal Knight (make avail)", effect_commands=avail_cmds)
        dat.effects.append(avail_eff)
        avail_tech = _make_tech("Feudal Knight (make avail)",
                                effect_id=len(dat.effects) - 1,
                                civ_index=civ_index,
                                age_req=101)  # fires at Feudal Age
        dat.techs.append(avail_tech)
        avail_tech_id = len(dat.techs) - 1

        # Tech 2: upgrade Feudal Knights → Knights when Castle Age is reached
        upgrade_cmds = [EffectCommand(type=EC_UPGRADE, a=_FEUDAL_KNIGHT, b=_KNIGHT, c=-1, d=0.0)]
        upgrade_eff = Effect(name="Feudal Knight → Knight (Castle Age)", effect_commands=upgrade_cmds)
        dat.effects.append(upgrade_eff)
        upgrade_tech = Tech(
            name="Feudal Knight → Knight (Castle Age)",
            required_techs=(102, avail_tech_id, -1, -1, -1, -1),
            required_tech_count=2,
            resource_costs=_zero_costs(),
            civ=civ_index,
            full_tech_mode=0,
            language_dll_name=-1,
            language_dll_description=-1,
            effect_id=len(dat.effects) - 1,
            type=0,
            icon_id=-1,
            language_dll_help=-1,
            language_dll_tech_tree=-1,
            # See _add_upgrade_tier_tech's comment — vanilla's comparable
            # tech-gated-on-another-tech upgrades (Paladin, Elite Battle
            # Elephant) all use repeatable=1, not the repeatable=0 default.
            # Applied here defensively for the same dependency shape (gated
            # on avail_tech_id completing, not just an age).
            repeatable=1,
            research_locations=[ResearchLocation(location_id=-1, research_time=0,
                                                 button_id=0, hot_key_id=-1)],
        )
        dat.techs.append(upgrade_tech)
        return True

    # ── Elite-tier "next step" upgrades ───────────────────────────────────────
    if bonus_id == 308:          # Heavy Scorpion → Imperial Scorpion
        _setup_imperial_scorpion_unit(dat)
        # name_sid/desc_sid reused from the unit's own fixed pool sids — the
        # tech conceptually represents "Imperial Scorpion" too, same pattern
        # as km_custom_uu.py's elite tech reusing the elite unit's strings.
        # No separate extra_strings entry needed: the extra_unit_strings
        # entry below already writes both ids.
        _add_upgrade_tier_tech(
            dat, civ_index, name="Imperial Scorpion",
            from_units=[_SCORPION, _HEAVY_SCORPION], to_unit=_IMP_SCORPION,
            prereq_tech=239, location=49, button=8, research_time=CARD_UPGRADE_UNITS[308]["upgrade"]["time"],
            icon_id=38, costs=_card_upgrade_costs(308),
            hot_key_id=_HEAVY_SCORPION_HOTKEY,
            name_sid=IMP_SCORPION_NAME_SID,
        )
        if extra_unit_strings is not None:
            unit_obj = dat.civs[civ_index].units[_IMP_SCORPION]
            extra_unit_strings.append({
                "sid": IMP_SCORPION_NAME_SID, "name": "Imperial Scorpion",
                "desc_sid": _help_sid(IMP_SCORPION_NAME_SID),
                "help_text": format_unit_tooltip_help(
                    unit_obj, "Imperial Scorpion", extra="Trainable at Siege Workshop."),
                "ext_sid": _extended_tooltip_sid(IMP_SCORPION_NAME_SID),
                "ext_text": format_unit_extended_tooltip(
                    unit_obj, "Imperial Scorpion", tag="unique unit"),
            })
        # Cosmetic fire-arrow reskin once the civ researches Chemistry (47).
        # KM appends this to the global Chemistry effect; we scope it to a
        # civ-owned auto-fire tech instead so a civ=-1 effect shared by every
        # other civ in the DAT is never mutated.
        _add_auto_fire_tech(
            dat, civ_index,
            [EffectCommand(type=EC_UPGRADE, a=_IMP_SCORPION_PROJECTILE,
                           b=_IMP_SCORPION_PROJECTILE_FIRE, c=-1, d=0.0)],
            age_req=47, name="Imperial Scorpion fire arrow (Chemistry)",
        )
        return True

    if bonus_id == 309:          # Elite Battle Elephant → Royal Battle Elephant
        _setup_royal_battle_elephant_unit(dat)
        _add_upgrade_tier_tech(
            dat, civ_index, name="Royal Battle Elephant",
            from_units=[_BATTLE_ELEPHANT, _ELITE_BATTLE_ELEPHANT], to_unit=_ROYAL_ELEPHANT,
            prereq_tech=631, location=101, button=9, research_time=CARD_UPGRADE_UNITS[309]["upgrade"]["time"],
            icon_id=121, costs=_card_upgrade_costs(309),
            hot_key_id=_ELITE_BATTLE_ELEPHANT_HOTKEY,
            name_sid=ROYAL_ELEPHANT_NAME_SID,
        )
        if extra_unit_strings is not None:
            unit_obj = dat.civs[civ_index].units[_ROYAL_ELEPHANT]
            extra_unit_strings.append({
                "sid": ROYAL_ELEPHANT_NAME_SID, "name": "Royal Battle Elephant",
                "desc_sid": _help_sid(ROYAL_ELEPHANT_NAME_SID),
                "help_text": format_unit_tooltip_help(
                    unit_obj, "Royal Battle Elephant", extra="Trainable at Stable."),
                "ext_sid": _extended_tooltip_sid(ROYAL_ELEPHANT_NAME_SID),
                "ext_text": format_unit_extended_tooltip(
                    unit_obj, "Royal Battle Elephant", tag="unique unit"),
            })
        return True

    if bonus_id == 310:          # Elite Steppe Lancer → Royal Lancer
        _setup_royal_lancer_unit(dat)
        _add_upgrade_tier_tech(
            dat, civ_index, name="Royal Lancer",
            from_units=[_STEPPE_LANCER, _ELITE_STEPPE_LANCER], to_unit=_ROYAL_LANCER,
            prereq_tech=715, location=101, button=9, research_time=CARD_UPGRADE_UNITS[310]["upgrade"]["time"],
            icon_id=123, costs=_card_upgrade_costs(310),
            hot_key_id=_ELITE_STEPPE_LANCER_HOTKEY,
            name_sid=ROYAL_LANCER_NAME_SID,
        )
        if extra_unit_strings is not None:
            unit_obj = dat.civs[civ_index].units[_ROYAL_LANCER]
            extra_unit_strings.append({
                "sid": ROYAL_LANCER_NAME_SID, "name": "Royal Lancer",
                "desc_sid": _help_sid(ROYAL_LANCER_NAME_SID),
                "help_text": format_unit_tooltip_help(
                    unit_obj, "Royal Lancer", extra="Trainable at Stable."),
                "ext_sid": _extended_tooltip_sid(ROYAL_LANCER_NAME_SID),
                "ext_text": format_unit_extended_tooltip(
                    unit_obj, "Royal Lancer", tag="unique unit"),
            })
        return True

    if bonus_id == 400:          # City Walls — researchable Imperial Age upgrade for Fortified Walls/Gates
        _FORTIFIED_WALL_TECH = 194  # cloned for button/hotkey/icon/location inheritance

        cmds = city_wall_commands(dat, civ_index, extra_unit_strings)
        eff = Effect(name="City Walls", effect_commands=cmds)
        dat.effects.append(eff)
        eff_id = len(dat.effects) - 1

        src = dat.techs[_FORTIFIED_WALL_TECH]
        new_tech = deepcopy(src)
        new_tech.name                     = "City Walls"
        new_tech.civ                      = civ_index
        new_tech.effect_id                = eff_id
        new_tech.required_techs           = (103, 194, -1, -1, -1, -1)  # Imperial Age + Fortified Wall
        new_tech.required_tech_count      = 2
        new_tech.resource_costs           = (
            ResearchResourceCost(type=2, amount=350, flag=1),   # 350 stone
            ResearchResourceCost(type=-1, amount=0, flag=0),
            ResearchResourceCost(type=-1, amount=0, flag=0),
        )
        new_tech.language_dll_name        = CITY_WALLS_NAME_SID
        new_tech.language_dll_description = CITY_WALLS_NAME_SID + 1000
        new_tech.language_dll_help        = CITY_WALLS_NAME_SID + 21000
        new_tech.language_dll_tech_tree   = CITY_WALLS_NAME_SID + 150000
        dat.techs.append(new_tech)
        if extra_strings is not None:
            extra_strings.append({
                "sid":       CITY_WALLS_NAME_SID,
                "name":      "City Walls",
                "help_sid":  CITY_WALLS_HELP_SID,
            })
        return True

    if bonus_id == 195:          # Blacksmith upgrades free one age after they're available
        # Feudal-age Blacksmith techs → free in Castle Age; Castle-age → free in Imperial Age.
        _FEUDAL, _CASTLE, _IMPERIAL = 101, 102, 103
        feudal_bs, castle_bs = [], []
        for i, t in enumerate(dat.techs):
            if t.civ != -1 or not t.name:
                continue
            locs = getattr(t, 'research_locations', [])
            if not locs or locs[0].location_id != BUILDING_BLACKSMITH:
                continue
            reqs = list(t.required_techs)
            if _FEUDAL in reqs:
                feudal_bs.append(i)
            elif _CASTLE in reqs:
                castle_bs.append(i)
        if feudal_bs:
            _add_auto_fire_tech(dat, civ_index, _free_tech_cmds(feudal_bs),
                                age_req=_CASTLE, name="C-Bonus 195, Feudal BS free at Castle")
        if castle_bs:
            _add_auto_fire_tech(dat, civ_index, _free_tech_cmds(castle_bs),
                                age_req=_IMPERIAL, name="C-Bonus 195, Castle BS free at Imperial")
        return True

    if bonus_id == 239:          # "Upgrade Fortified Walls to City Walls" — same handler as 400
        return _create_bonus_handler(dat, 400, civ_index, multiplier,
                                     extra_strings, extra_unit_strings, tech_remaps, civ_def)

    if bonus_id == 258:          # Villagers +1 carry capacity per Town Center tech
        _BUILDING_TC    = 109
        _VILLAGER_CLASS = 4
        _CARRY_CAP_ATTR = 14
        for i, t in enumerate(dat.techs):
            if t.civ != -1:
                continue
            locs = getattr(t, 'research_locations', [])
            if locs and locs[0].location_id == _BUILDING_TC:
                _add_auto_fire_tech(
                    dat, civ_index,
                    [EffectCommand(type=EC_ADD, a=-1, b=_VILLAGER_CLASS,
                                   c=_CARRY_CAP_ATTR, d=1.0)],
                    age_req=i, name=f"C-Bonus 258, carry cap {t.name}")
        return True

    if bonus_id == 277:          # Gunpowder units +1 base attack per University tech
        _BUILDING_UNIV = 209
        _GUNPOWDER = [5, 36, 420, 691, 46, 557, 1001, 1003,
                      771, 773, 1709, 1704, 1706, 1911, 831, 832, 1904, 1907]
        cmds = []
        for uid in _GUNPOWDER:
            if uid >= len(dat.civs[0].units):
                continue
            t50 = getattr(dat.civs[0].units[uid], 'type_50', None)
            if t50 is None:
                continue
            for atk in getattr(t50, 'attacks', []):
                if atk.class_ in (3, 4) and atk.amount != 0:
                    d = float(atk.class_ * 256 + 1)  # +1 bonus vs base attack class
                    cmds.append(EffectCommand(type=EC_ADD, a=uid, b=-1, c=9, d=d))
                    break
        if cmds:
            for i, t in enumerate(dat.techs):
                if t.civ != -1:
                    continue
                locs = getattr(t, 'research_locations', [])
                if locs and locs[0].location_id == _BUILDING_UNIV:
                    _add_auto_fire_tech(dat, civ_index,
                                        [deepcopy(c) for c in cmds],
                                        age_req=i, name=f"C-Bonus 277, GP atk {t.name}")
        return True

    if bonus_id == 278:          # Buildings +3% HP per University tech (cumulative)
        _BUILDING_UNIV   = 209
        _BUILDING_CLASSES = [3, 27, 39, 49, 52]
        cmds = [EffectCommand(type=EC_MULTIPLY, a=-1, b=cls, c=0, d=1.03)
                for cls in _BUILDING_CLASSES]
        for i, t in enumerate(dat.techs):
            if t.civ != -1:
                continue
            locs = getattr(t, 'research_locations', [])
            if locs and locs[0].location_id == _BUILDING_UNIV:
                _add_auto_fire_tech(dat, civ_index,
                                    [deepcopy(c) for c in cmds],
                                    age_req=i, name=f"C-Bonus 278, bldg HP {t.name}")
        return True

    if bonus_id == 279:          # Each Monastery tech researched spawns a free Monk
        _MONASTERY          = 104   # CRCH
        _FORTIFIED_MONASTERY = 1806  # FORTCRCH
        _MONK               = 125   # MONKX
        _SPAWN_RES          = 234   # flag resource used by the spawn mechanism
        cmds = [
            EffectCommand(type=EC_RESOURCE, a=_SPAWN_RES, b=0, c=-1, d=1.0),
            EffectCommand(type=7, a=_MONK, b=_MONASTERY,          c=1, d=0.0),
            EffectCommand(type=7, a=_MONK, b=_FORTIFIED_MONASTERY, c=1, d=0.0),
        ]
        for i, t in enumerate(dat.techs):
            if t.civ != -1:
                continue
            locs = getattr(t, 'research_locations', [])
            if locs and locs[0].location_id == _MONASTERY:
                _add_auto_fire_tech(dat, civ_index,
                                    [deepcopy(c) for c in cmds],
                                    age_req=i, name=f"C-Bonus 279, monk on {t.name}")
        return True

    if bonus_id == 123:          # Dock and University techs cost -33%
        cmds = []
        for tid in _dock_and_univ_tech_ids(dat):
            t = dat.techs[tid]
            for rc in t.resource_costs:
                if rc.flag and rc.amount > 0:
                    discount = -round(rc.amount / 3)
                    cmds.append(EffectCommand(type=EC_TECH_COST,
                                             a=tid, b=rc.type, c=1, d=float(discount)))
        if cmds:
            _add_auto_fire_tech(dat, civ_index, cmds,
                                name="C-Bonus, Dock+Univ techs -33%")
        return True

    if bonus_id == 209:          # Stone Walls available in Dark Age
        _STONE_WALL_TECH = 189  # "Wall 2 (make avail)", global, requires Feudal Age (101)
        src = dat.techs[_STONE_WALL_TECH]
        new_tech = deepcopy(src)
        new_tech.civ = civ_index
        reqs = list(new_tech.required_techs)
        for j, r in enumerate(reqs):
            if r == 101:        # remove Feudal Age prereq so it fires from Dark Age
                reqs[j] = -1
                break
        new_tech.required_techs = tuple(reqs)
        new_tech.required_tech_count = max(0, new_tech.required_tech_count - 1)
        eid = src.effect_id
        if 0 <= eid < len(dat.effects):
            new_eff = deepcopy(dat.effects[eid])
            dat.effects.append(new_eff)
            new_tech.effect_id = len(dat.effects) - 1
        dat.techs.append(new_tech)
        return True

    if bonus_id == 325:          # Husbandry (tech 39) also boosts attack reload time
        _HUSBANDRY = 39
        husb_eff = dat.effects[dat.techs[_HUSBANDRY].effect_id]
        cmds = []
        for ec in husb_eff.effect_commands:
            if ec.type == EC_MULTIPLY and ec.c == 5:  # c=5 is move speed
                new_ec = deepcopy(ec)
                new_ec.c = 10                          # c=10 is attack reload time
                new_ec.d = round(1.0 / ec.d, 7)       # invert: faster attack = lower reload
                cmds.append(new_ec)
        if cmds:
            _add_auto_fire_tech(dat, civ_index, cmds,
                                age_req=_HUSBANDRY,
                                name="C-Bonus, Husbandry attack speed")
        return True

    if bonus_id == 222:          # Cows trainable from Mills
        _COW_A = 705
        _MILL  = 68
        civ_cow = dat.civs[civ_index].units[_COW_A]
        if not (civ_cow and civ_cow.creatable and civ_cow.creatable.train_locations):
            return False
        civ_cow.creatable.train_locations[0].unit_id  = _MILL
        civ_cow.creatable.train_locations[0].button_id = 3
        tt_eff_id = dat.civs[civ_index].tech_tree_id
        dat.effects[tt_eff_id].effect_commands.append(
            EffectCommand(type=EC_ENABLE, a=_COW_A, b=1, c=-1, d=0.0)
        )
        return True

    if bonus_id == 401:          # Blacksmith attack upgrades also add +1/+2 vs buildings
        _FORGING      = 67
        _IRON_CASTING = 68
        _BLAST_FURN   = 75
        _BL_CLASSES   = [6, 12, 45, 46, 47, 50]
        _VS_BUILDINGS = 21
        for src_tid, delta in [(_FORGING, 1), (_IRON_CASTING, 1), (_BLAST_FURN, 2)]:
            d_bonus = float(_VS_BUILDINGS * 256 + delta)
            cmds = [
                EffectCommand(type=EC_ADD, a=-1, b=cls, c=9, d=d_bonus)
                for cls in _BL_CLASSES
            ]
            _add_auto_fire_tech(dat, civ_index, cmds,
                                age_req=src_tid,
                                name=f"C-Bonus, Blacksmith Bonus Dmg {dat.techs[src_tid].name}")
        return True

    if bonus_id == 356:          # Pastures replace Farms
        _PASTURE         = 1889
        _FARM_MAKE_AVAIL = 216   # "Farms (make avail)"
        _HORSE_COLLAR    = 14
        _HEAVY_PLOW      = 13
        _CROP_ROTATION   = 12
        # …and what replaces them at the same Mill button for a Pasture civ
        # (the game names them Domestication, Pastoralism and Transhumance).
        _LIVESTOCK_HUSBANDRY = 1014   # Feudal
        _ENCLOSURES          = 1013   # Castle
        _GRAZING_GRASSLANDS  = 1012   # Imperial
        tt_eff_id = dat.civs[civ_index].tech_tree_id
        tt_eff = dat.effects[tt_eff_id]
        tt_eff.effect_commands.append(
            EffectCommand(type=EC_ENABLE, a=_PASTURE, b=1, c=-1, d=0.0)
        )
        # From the tree (#162) the node sweep has already switched these off;
        # a second copy only spends the ~189-command budget.
        have = {int(c.d) for c in tt_eff.effect_commands if c.type == 102}
        for tid in [_FARM_MAKE_AVAIL, _HORSE_COLLAR, _HEAVY_PLOW, _CROP_ROTATION]:
            if tid not in have:
                tt_eff.effect_commands.append(
                    EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(tid))
                )
        # Disabling the Mill line without granting its replacement left the civ
        # with no Mill economy upgrades at all.  The Khitan substitutes ship as
        # Livestock Husbandry (Feudal) → Enclosures (Castle) → Grazing Grasslands
        # (Imperial), all on Mill button 1 where Horse Collar/Heavy Plow/Crop
        # Rotation used to sit — and all civ=53, so they can never fire for us
        # until they are copied (CLAUDE.md quirk 9).  Allocating the Imperial one
        # pulls the other two through its required_techs chain; the shared `seen`
        # keeps that to one copy each.
        seen_p: dict[int, int] = {}
        for tid in (_GRAZING_GRASSLANDS, _ENCLOSURES, _LIVESTOCK_HUSBANDRY):
            _allocate_tech(dat, tid, civ_index, seen_p, tech_remaps)
        # Publish the clones so later work can find them.  Bonus 345 ("a free
        # Villager for each economic upgrade") needs them by id: the Pasture
        # upgrades replace Horse Collar / Heavy Plow / Crop Rotation on the same
        # Mill button, so a Pasture civ researches the clone, and any tech that
        # wants to fire "when the player researches Enclosures" must name the
        # clone rather than the civ=53 original.
        if tech_remaps is not None:
            tech_remaps.update(seen_p)
        # The farm upgrades are researched at the Mill OR the Settlement
        # (building 2556, button 11); the Khitan ones only at the Mill, since
        # no Khitan has a Settlement.  Give the copies the farm upgrade's
        # Settlement slot, at their own research time (#209).
        for src, farm_tid in ((_LIVESTOCK_HUSBANDRY, _HORSE_COLLAR), (_ENCLOSURES, _HEAVY_PLOW),
                              (_GRAZING_GRASSLANDS, _CROP_ROTATION)):
            clone = dat.techs[seen_p[src]] if src in seen_p else None
            if clone is None or any(rl.location_id == SETTLEMENT for rl in clone.research_locations):
                continue
            slot = next((rl for rl in dat.techs[farm_tid].research_locations if rl.location_id == SETTLEMENT), None)
            own = next((rl for rl in clone.research_locations if rl.location_id >= 0), None)
            if slot is not None:
                clone.research_locations = list(clone.research_locations) + [ResearchLocation(
                    location_id=SETTLEMENT, research_time=own.research_time if own else slot.research_time,
                    button_id=slot.button_id, hot_key_id=slot.hot_key_id)]
        if seen_p:
            print(f"       Pastures: {len(seen_p)} Khitan Mill upgrades allocated "
                  f"{tuple(sorted(seen_p))}")
        return True

    return False  # not handled


# ── Format-agnostic civ_def accessors ─────────────────────────────────────────
# Wizard format uses named top-level keys with flat lists of {"id","multiplier"}
# dicts.  Old KM format packs everything into a single nested bonuses list.
# All internal code uses these helpers so neither format needs special-casing
# at each call site.

def _norm_entry(e) -> list:
    """Convert {"id": X, "multiplier": Y} or [X, Y] to [X, Y]."""
    if isinstance(e, dict):
        return [int(e["id"]), int(e.get("multiplier", 1))]
    return [int(e[0]), int(e[1]) if len(e) > 1 else 1]

def _tree_unit_ids(civ_def: dict) -> set[int]:
    """Trainable unit IDs from the civ's tree, for either civ_def format.

    Wizard format stores the tree as {"units": [...], "buildings": [...],
    "techs": [...]}; the old KM format as [units, buildings, techs].  Returns
    an empty set for anything else (absent or malformed tree).
    """
    tree = civ_def.get("tree") or []
    if isinstance(tree, dict):
        return _apply_unit_replacements({int(u) for u in (tree.get("units") or [])}, civ_def)
    if tree and isinstance(tree[0], (list, tuple)):
        return _apply_unit_replacements({int(u) for u in tree[0]}, civ_def)
    return set()


def _tree_building_ids(civ_def: dict) -> set[int]:
    """Buildable building IDs from the civ's tree, for either civ_def format."""
    tree = civ_def.get("tree") or []
    if isinstance(tree, dict):
        return {int(b) for b in (tree.get("buildings") or [])}
    if len(tree) > 1 and isinstance(tree[1], (list, tuple)):
        return {int(b) for b in tree[1]}
    return set()


def tree_trains_at(civ_def: dict) -> set[int]:
    """The tree's buildings, plus each one an upgrade-only building stands in
    for: the Fortified Church IS the Monastery upgraded, so whatever trains at
    the Monastery trains in it, as the Armenians' Monks do (#186).  For "is
    this line's building in the tree?" — not the disable sweep."""
    have = _tree_building_ids(civ_def)
    return have | {f for b, spec in _UPGRADE_ONLY_BUILDINGS.items() if b in have for f in spec["from"]}


def _tree_tech_ids(civ_def: dict) -> set[int]:
    """Tech IDs from the civ's tree, for either civ_def format."""
    tree = civ_def.get("tree") or []
    if isinstance(tree, dict):
        return {int(t) for t in (tree.get("techs") or [])}
    if len(tree) > 2 and isinstance(tree[2], (list, tuple)):
        return {int(t) for t in tree[2]}
    return set()


def get_civ_bonuses(civ_def: dict) -> list:
    """Return civ bonus entries as [[id, mult], ...] from either format.

    The "Unlock ..." bonuses (_UNLOCK_UNIT_BONUSES) are *derived* from tree[0]
    rather than stored independently: a civ whose tree contains Bolas Rider
    gets bonus 405 whether or not the card was ticked.  Deriving here — the one
    accessor every code path reads bonuses through — means the wizard, the KM
    importer and civs saved before these bonuses existed all behave the same,
    and switching tech-tree templates can never leave a stale unlock behind.
    """
    raw = civ_def.get("bonuses") or []
    if not raw:
        entries = []
    elif isinstance(raw[0], dict):
        entries = [_norm_entry(e) for e in raw]
    else:
        # list() is load-bearing: the KM format's raw[0] IS the caller's list,
        # and appending a derived unlock straight into it would write the
        # derivation back into civ_def — making it sticky across tree changes,
        # which is the exact staleness this design exists to avoid.
        entries = list(raw[0]) if isinstance(raw[0], list) else []
    # Withdrawn cards (civ_schema.RETIRED_CIV_BONUSES) drop out here, on every path.
    entries = [e for e in entries
               if not (isinstance(e, (list, tuple)) and e and e[0] in RETIRED_CIV_BONUSES)]

    units = _tree_unit_ids(civ_def)
    if units:
        # Tolerate a malformed entry rather than crashing this accessor — it is
        # on every read path, and a bad hand-edited JSON should degrade to "no
        # derived unlocks", not take the whole build down.
        have = {e[0] for e in entries if isinstance(e, (list, tuple)) and e}
        for bid, spec in _UNLOCK_UNIT_BONUSES.items():
            if bid not in have and units.intersection(spec["units"]):
                entries.append([bid, 1])
        for bid, ids in KM_UNIT_CARDS.items():
            if bid not in have and units.intersection(ids):
                entries.append([bid, 1])
        for bid, spec in LINE_REPLACEMENTS.items():
            dupes = {a for a, b in REPLACEMENT_CARD_ALIASES.items() if b == bid}
            if bid not in have and not dupes & have and units.intersection(spec["units"]) \
                    and bid not in _UNLOCK_UNIT_BONUSES:
                entries.append([bid, 1])
    if PASTURE in _tree_building_ids(civ_def) and not any(
            isinstance(e, (list, tuple)) and e and e[0] == 356 for e in entries):
        entries.append([356, 1])                     # Pastures, from the tree (#162)
    if FORTIFIED_CHURCH in _tree_building_ids(civ_def) and not any(
            isinstance(e, (list, tuple)) and e and e[0] == 316 for e in entries):
        entries.append([316, 1])                     # the Fortified Church, from the tree (#171)
    have = {e[0] for e in entries if isinstance(e, (list, tuple)) and e}
    for bld, bid in TREE_BUILDING_CARDS.items():     # the Krepost, Donjon, ... from the tree (2.8.0)
        if bld in _tree_building_ids(civ_def) and bid not in have:
            entries.append([bid, 1])
    return entries

def get_team_bonuses(civ_def: dict) -> list:
    """Return team bonus entries as [[id, mult], ...] from either format."""
    if "team_bonuses" in civ_def:
        return [_norm_entry(e) for e in civ_def["team_bonuses"]]
    raw = civ_def.get("bonuses") or []
    return raw[4] if len(raw) > 4 and isinstance(raw[4], list) else []

# The Castle and Imperial preset pools number their techs independently — castle
# preset 1 is tech 578, imperial preset 1 is tech 579 — so a preset id means
# nothing without its pool.  Either slot may draw from either pool (a Castle UT
# can be an Imperial preset, firing in the Castle Age), so every UT entry
# carries its pool as a third element; an entry without one is from the slot's
# own pool, which is every civ saved before the pools merged and every KM file.
UT_SLOT_TIER = {"castle_ut": "castle", "imperial_ut": "imperial"}
UT_TIERS = ("castle", "imperial")


def _norm_ut_entry(e, default_tier: str) -> list | None:
    """{"id", "multiplier", "tier"} or [id, mult(, tier)] -> [id, mult, tier]."""
    try:
        if isinstance(e, dict):
            bid, mult, tier = int(e["id"]), int(e.get("multiplier", 1)), e.get("tier")
        elif isinstance(e, (list, tuple)) and e:
            bid = int(e[0])
            mult = int(e[1]) if len(e) > 1 else 1
            tier = e[2] if len(e) > 2 else None
        else:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return [bid, mult, tier if tier in UT_TIERS else default_tier]


def ut_source_tech(bonus_id: int, tier: str) -> int | None:
    """The vanilla tech a UT preset copies, from its own pool.  None for a
    preset built here (_UT_BUILT) — ut_like_tech names its stand-in."""
    pool = _KM_CASTLE_UT_TECHS if tier == "castle" else _KM_IMP_UT_TECHS
    return pool.get(int(bonus_id))


def ut_like_tech(bonus_id: int, tier: str) -> int | None:
    """The vanilla tech a preset is, or stands in for: its source, or a built
    preset's `like` (its hotkey, the picker's cost)."""
    built = _UT_BUILT.get((tier, int(bonus_id)))
    return built["like"] if built else ut_source_tech(bonus_id, tier)


def get_ut_entries(civ_def: dict, which: str) -> list:
    """Return UT bonus entries as [[id, mult, tier], ...] — see UT_SLOT_TIER.

    which: 'castle_ut' or 'imperial_ut'
    Wizard format: civ_def[which]["effects"] list of dicts.
    Old KM format: bonuses[2] for castle, bonuses[3] for imperial.
    """
    default = UT_SLOT_TIER[which]
    if which in civ_def:
        raw_list = (civ_def[which] or {}).get("effects", [])
    else:
        raw = civ_def.get("bonuses") or []
        idx = 2 if which == "castle_ut" else 3
        raw_list = raw[idx] if len(raw) > idx and isinstance(raw[idx], list) else []
    return [n for n in (_norm_ut_entry(e, default) for e in raw_list) if n is not None]

def get_km_uu_index(civ_def: dict) -> int | None:
    """Return KM UU index from either format, or None if absent."""
    uu = civ_def.get("unique_unit")
    if isinstance(uu, dict) and uu.get("km_idx") is not None:
        return int(uu["km_idx"])
    raw = civ_def.get("bonuses") or []
    if len(raw) > 1 and isinstance(raw[1], list) and raw[1] and isinstance(raw[1][0], int):
        return raw[1][0]
    return None


def _apply_bonuses(dat: DatFile, civ_index: int, civ_def: dict,
                   tb_eff_id: int) -> dict:
    """
    Apply civ bonuses and team bonus from civ_def to the DAT.

    Reads bonuses via get_civ_bonuses / get_team_bonuses — handles both
    wizard format (flat dicts) and old KM format (nested lists).

    Each civ bonus is implemented by allocating a civ-owned copy of the
    corresponding vanilla auto-fire tech(s) and applying the multiplier.
    Team bonuses go directly into the team_bonus effect as EC_ENABLE commands
    targeting the tech's own effect commands.
    """
    # ── Civ bonuses ───────────────────────────────────────────────────────────
    civ_bonuses = get_civ_bonuses(civ_def)

    # Enforce dependency ordering: some bonuses must run before their dependents.
    # 309 (create Royal Battle Elephant tech) must precede 155 (make it free).
    # 310 (create Royal Lancer tech)          must precede 261 (make it free).
    _BONUS_FIRST = {309: 0, 310: 0}
    civ_bonuses = sorted(
        civ_bonuses,
        key=lambda e: _BONUS_FIRST.get(int(e[0]) if isinstance(e, (list, tuple)) and e else 0, 1),
    )

    skipped = []
    unavailable: list[int] = []   # cards whose vanilla techs this game lacks
    applied = 0
    extra_strings: list[dict] = []
    extra_unit_strings: list[dict] = []
    bonus_tech_map: dict[int, int] = {}  # template_id → allocated_id for all bonus techs
    # Maps a global tech ID to a civ-specific clone allocated by a bonus handler.
    # Passed to _allocate_tech so prerequisite chains on cloned techs stay intact.
    tech_remaps: dict[int, int] = {}
    # Which card made each tech, for anything that reports back to the player
    # (the stats preview).  Every handler only appends techs, so whatever
    # appears while a card is being applied is that card's, however the
    # handler built it (catalog copy, EC-list, bespoke).
    tech_cards: dict[int, int] = {}
    _card_open: tuple[int, int] | None = None     # (bonus id, tech count at its start)

    def _close_card() -> None:
        if _card_open is not None:
            for t in range(_card_open[1], len(dat.techs)):
                tech_cards.setdefault(t, _card_open[0])

    for entry in civ_bonuses:
        _close_card()
        _card_open = None
        if not isinstance(entry, (list, tuple)) or len(entry) < 1:
            continue
        bonus_id   = int(entry[0])
        multiplier = int(entry[1]) if len(entry) > 1 else 1
        _card_open = (bonus_id, len(dat.techs))

        tech_ids = civ_bonus_techs(bonus_id)
        if tech_ids and all(_tech_missing_from_game(dat, t) for t in tech_ids):
            # A card for content this game version lacks would copy empty
            # placeholders and do nothing; say so and leave it out instead.
            unavailable.append(bonus_id)
            continue
        if tech_ids:
            # Share _seen across the list so an elite tech's required_tech pointer
            # reuses the already-allocated make-avail copy instead of creating a
            # duplicate (e.g. bonus 69 [596, 597]: without sharing, _allocate_tech(597)
            # recursively copies 596 again → two make-avail techs, orphaned elite chain).
            seen_bonus: dict[int, int] = {}
            for tech_id in tech_ids:
                new_tid = _allocate_tech(dat, tech_id, civ_index, seen_bonus, tech_remaps)
                if new_tid < 0:
                    continue

                is_global = (new_tid == tech_id)
                eff_id = dat.techs[new_tid].effect_id

                if is_global:
                    # Global tech (civ=-1): never modify the shared effect.
                    # Build a stripped, multiplied copy as a new civ-specific tech.
                    if 0 <= eff_id < len(dat.effects):
                        src_cmds = [
                            ec for ec in dat.effects[eff_id].effect_commands
                            if ec.type not in (EC_ENABLE, EC_UPGRADE)
                        ]
                        # For multiplier=1 the global already fires for our civ —
                        # UNLESS the tech is opt-in (enabled=0 globally, activated
                        # by type=8 in individual civs' TT effects, like Slinger
                        # tech 528). Detect this by checking whether any vanilla
                        # civ's TT effect has a type=8 pointing to this tech_id.
                        # If so, add the same type=8 to our civ's TT effect so the
                        # unit actually becomes available.
                        tt_eff = dat.effects[dat.civs[civ_index].tech_tree_id]
                        already_ec8 = any(
                            c.type == 8 and int(c.a) == tech_id
                            for c in tt_eff.effect_commands
                        )
                        if not already_ec8:
                            ec8_tmpl = None
                            for vc in dat.civs:
                                vtti = vc.tech_tree_id
                                if 0 <= vtti < len(dat.effects):
                                    for vc_cmd in dat.effects[vtti].effect_commands:
                                        if vc_cmd.type == 8 and int(vc_cmd.a) == tech_id:
                                            ec8_tmpl = vc_cmd
                                            break
                                if ec8_tmpl:
                                    break
                            if ec8_tmpl:
                                tt_eff.effect_commands.append(
                                    EffectCommand(type=8, a=ec8_tmpl.a, b=ec8_tmpl.b,
                                                  c=ec8_tmpl.c, d=ec8_tmpl.d)
                                )
                                print(f"       Bonus {bonus_id}: added type=8 opt-in unlock for tech {tech_id}")
                        # For multiplier>1 build a scaled supplement that fires
                        # the *additional* delta (d scaled by multiplier-1) so
                        # total effect across both firings equals multiplier*base.
                        extra = []
                        if multiplier > 1:
                            for ec in src_cmds:
                                extra.extend(_scale_ec_cmds(ec, multiplier - 1))
                        if extra:
                            new_eff = Effect(name=f"C-Bonus extra {bonus_id}",
                                             effect_commands=extra)
                            dat.effects.append(new_eff)
                            extra_tech = shipped_tech_copy(dat, tech_id, civ_index)
                            extra_tech.effect_id = len(dat.effects) - 1
                            dat.techs.append(extra_tech)
                else:
                    # Civ-specific copy: keep all commands (EC_ENABLE and
                    # EC_UPGRADE must stay so upgrades/enables actually fire).
                    _multiply_effect(dat, eff_id, multiplier)
                applied += 1
            bonus_tech_map.update(seen_bonus)
            _remap_sibling_tech_refs(dat, seen_bonus)
            # The copied trigger tech has to be threaded back into its dependent's
            # prerequisites, or the dependent never fires.  See _ALT_PREREQ_BONUSES.
            if bonus_id in _ALT_PREREQ_BONUSES:
                _triggers, _what = _ALT_PREREQ_BONUSES[bonus_id]
                _wired = 0
                for _trigger in _triggers:
                    _copy = seen_bonus.get(_trigger)
                    if _copy is not None:
                        _wired += _add_alt_prereq(dat, _trigger, _copy)
                if bonus_id == _FEUDAL_SIEGE_BONUS:
                    _wired += _add_feudal_siege_unlocks(dat, civ_index, civ_def)
                if _wired:
                    print(f"       Bonus {bonus_id}: {_wired} tech(s) re-pointed "
                          f"at this civ's copy of trigger {_triggers}")
                else:
                    print(f"       WARNING: bonus {bonus_id} trigger tech was not "
                          f"copied — {_what}")
            # Half catalog, half hand-written: the techs cover the upgrade
            # effectiveness, the buildings need commands vanilla never wrote.
            if bonus_id == _DROPOFF_DISCOUNT_BONUS:
                _apply_dropoff_discount(dat, civ_index, multiplier)
            _apply_unit_set_extensions(dat, civ_index, tech_ids, multiplier)
            continue

        # A hand-written handler that replaces the catalog's commands: run as
        # well, 140's attribute-21 +50 would double the Wonder's new room.
        ec_entries = [] if bonus_id in _HANDLER_OVER_CATALOG else civ_bonus_ec_list(bonus_id)
        if ec_entries:
            for ec_entry in ec_entries:
                _apply_ec_list_entry(dat, civ_index, ec_entry, multiplier)
            applied += len(ec_entries)
            # Bonus 105 is half catalog, half structural: the ec_list carries the
            # -40% food (x0.6, the game's Burgundian value — it was -33%
            # until the user matched it, 2026-10-23), but "one age earlier" is
            # a prerequisite rewrite no EffectCommand can express, so only the
            # discount ever landed (issue #26).
            if bonus_id == _EARLY_ECO_BONUS:
                _apply_early_eco_shims(dat, civ_index)
            continue

        if _create_bonus_handler(dat, bonus_id, civ_index, multiplier, extra_strings, extra_unit_strings, tech_remaps, civ_def):
            applied += 1
        else:
            skipped.append(bonus_id)

    _close_card()

    # Cross-bonus wiring, after every bonus has had its turn: 345 pays a free
    # Villager per eco upgrade, and 356 replaces three of those upgrades with
    # Pasture ones at fresh tech ids.  Neither branch can see the other while
    # the loop is running, because bonus order is whatever the user clicked.
    _picked = {int(e[0]) for e in civ_bonuses
               if isinstance(e, (list, tuple)) and len(e) >= 1}
    if {_FREE_VILL_BONUS, _PASTURE_BONUS} <= _picked:
        _mult = next((int(e[1]) if len(e) > 1 else 1 for e in civ_bonuses
                      if isinstance(e, (list, tuple)) and int(e[0]) == _FREE_VILL_BONUS), 1)
        _n = _apply_pasture_free_villagers(dat, civ_index, _mult, tech_remaps)
        if _n:
            applied += _n
            print(f"       Bonus {_FREE_VILL_BONUS} + {_PASTURE_BONUS}: "
                  f"{_n} free-Villager tech(s) added for the Pasture Mill upgrades")

    print(f"       Bonuses: {applied} techs applied, "
          f"{len(skipped)} bonus IDs skipped (not in catalog): {skipped[:8]}"
          + ("…" if len(skipped) > 8 else ""))

    bonus_result = {"applied": applied, "skipped": skipped, "unavailable": unavailable,
                    "extra_tech_strings": extra_strings,
                    "extra_unit_strings": extra_unit_strings, "bonus_tech_map": bonus_tech_map,
                    "tech_cards": tech_cards,
                    # Global tech -> this civ's copy (the Pasture Mill upgrades: civ_overrides.pasture_ai).
                    "tech_remaps": dict(tech_remaps)}

    # ── Team bonus ────────────────────────────────────────────────────────────
    # Every picked team bonus is merged into ONE effect, so the per-entry command
    # counts add up against the engine's ~189-command ceiling.  Track them so
    # apply_civ can name the expensive ones when the total gets close.
    team_entries = get_team_bonuses(civ_def)
    team_applied = 0
    team_cmd_counts: list[tuple[int, int]] = []   # (team_bonus_id, commands added)
    team_skipped: list[int] = []                  # ids with no implementation at all
    team_unavailable: list[int] = []              # ids for content this game lacks
    for entry in team_entries:
        if not isinstance(entry, (list, tuple)) or len(entry) < 1:
            continue
        tb_id      = int(entry[0])
        multiplier = int(entry[1]) if len(entry) > 1 else 1

        # catalog value is an effect index (not a tech index) — matches KM's C++:
        #   tbEffect.EffectCommands += df->Effects[teamBonuses[teamBonusIndex]]
        eff_idx = team_bonus_tech(tb_id)
        safe_cmds = []
        # The SHIPPED count, not len(dat.effects): an index past an older
        # game's end is filled by whatever an earlier civ appended.
        if eff_idx is not None and 0 <= eff_idx < _shipped_counts(dat)[1]:
            safe_cmds = list(dat.effects[eff_idx].effect_commands)

        if safe_cmds:
            # The player's own DAT is the source of truth whenever it still has
            # one, so a balance patch to a vanilla team bonus rides along free.
            for ec in safe_cmds:
                dat.effects[tb_eff_id].effect_commands.extend(
                    _scale_ec_cmds(ec, multiplier))
            team_cmd_counts.append((tb_id, len(safe_cmds)))
            team_applied += 1
            continue

        # No vanilla effect, or the game shipped it EMPTY.  Viking Sagas
        # (2026-09-22) emptied three — Genitour (1), Llama (14), Condottiero
        # (16) — when it moved them onto a different gating mechanism, so an
        # effect that had commands last patch may have none this patch.  Falling
        # through rather than skipping is what keeps a bonus alive across a DLC.
        ec_dicts = team_bonus_ec_list(tb_id)
        if not ec_dicts:
            if eff_idx is not None and eff_idx >= _shipped_counts(dat)[1]:
                team_unavailable.append(tb_id)    # newer than this game
            else:
                team_skipped.append(tb_id)
            continue
        for ec_dict in ec_dicts:
            cmd = EffectCommand(type=ec_dict["type"], a=ec_dict["A"],
                                b=ec_dict["B"], c=ec_dict["C"], d=float(ec_dict["D"]))
            dat.effects[tb_eff_id].effect_commands.extend(
                _scale_ec_cmds(cmd, multiplier))
        team_cmd_counts.append((tb_id, len(ec_dicts)))
        team_applied += 1

    print(f"       Team bonus: {team_applied}/{len(team_entries)} entries applied")

    bonus_result["team_applied"]     = team_applied
    bonus_result["team_total"]       = len(team_entries)
    bonus_result["team_cmd_counts"]  = team_cmd_counts
    bonus_result["team_skipped"]     = team_skipped
    bonus_result["team_unavailable"] = team_unavailable
    return bonus_result


# Bonus 339 — "Military production buildings and Docks provide +55 food".
# Every age of every building the card names: missing one leaves that age giving
# nothing (see _DROPOFF_BUILDINGS for why ages get their own ids).
_FOOD_BUILDINGS = (
    45, 133, 47, 51, 1189,   # Dock (4 ages) + Harbor
    12, 498, 132, 20,        # Barracks
    101, 86, 153,            # Stable
    87, 10, 14,              # Archery Range
    49, 150,                 # Siege Workshop
    82,                      # Castle
    1251,                    # Krepost
)

# …of those, the two that ship resource_storages[2] as type -1 (an unused slot).
# EffectCommands can set a slot's amount but never its type, so these need the
# slot opened directly on the civ's unit copy before attribute 27 means anything.
_FOOD_BUILDING_SLOT_FIXUPS = (1189, 1251)
# Bonus 140 (#172): every Wonder the catalog names, and the unused resource
# ("Ore Storage") KM's original spends to let one stand at a time.
_WONDER_UNITS = (182, 276, 1096, 1367, 1368, 1369, 1622)
_ONE_WONDER_RES = 56
# Catalog bonuses whose _create_bonus_handler block replaces their ec_list.
_HANDLER_OVER_CATALOG = {140}


# Bonus 312 — "Wood and mining upgrades are 40% more effective, economic
# drop-off buildings cost -25%".  The catalog's eight techs cover the upgrade
# half plus the Mule Cart's own discount (tech 958); the buildings were never
# touched, so the card's second line did nothing for a civ that builds Mills
# rather than Mule Carts.  Vanilla has no tech for it, so we emit our own.
#
# Four ids per building because each age has its own art: all four Mills share
# language_dll_name 5157 and differ only in standing_graphic, and only the Dark
# Age one ships enabled.  Missing one leaves that age at full price.
_DROPOFF_DISCOUNT_BONUS = 312
_DROPOFF_BUILDINGS = (
    68, 129, 130, 131,      # Mill        (Dark/Feudal/Castle/Imperial)
    562, 563, 564, 565,     # Lumber Camp
    584, 585, 586, 587,     # Mining Camp
    1734, 1711, 1720,       # Folwark     (replaces the Mill for some civs)
    2556, 2558, 2560,       # Settlement  (125 wood, not 100)
)


_FREE_VILL_BONUS   = 345
_PASTURE_BONUS     = 356
_FREE_VILL_TEMPLATE = 1039    # 'C-Bonus, Fre vill + Bit Axe' — req (202, 639), count 2
_TC_SPAWN_TECH      = 639     # 'Town Center Spawn', global; the engine hook
_PASTURE_MILL_TECHS = (1014, 1013, 1012)   # Livestock Husbandry → Enclosures → Grazing Grasslands


def _apply_pasture_free_villagers(dat: DatFile, civ_index: int, multiplier: int,
                                  tech_remaps: dict) -> int:
    """Give bonus 345 its three missing Pasture upgrades.

    345 pays a free Villager for each economic upgrade, and its fourteen vanilla
    techs cover the Mill line as Horse Collar / Heavy Plow / Crop Rotation.  A
    civ that also takes bonus 356 does not have those — Pastures replace them
    with Livestock Husbandry / Enclosures / Grazing Grasslands on the same Mill
    button — so the two bonuses together silently paid nothing for three of the
    player's eco upgrades (reported in-game 2026-09-18).

    Has to run after the whole bonus loop rather than inside 345's branch: the
    Pasture upgrades are civ=53, so 356 copies them to fresh ids, and the tech
    that fires "when the player researches Enclosures" must name *that copy*.
    Bonus order in a civ_def is whatever the user clicked, so 356 may not have
    run yet when 345 does.  Returns the number of techs created.
    """
    created = 0
    for original in _PASTURE_MILL_TECHS:
        clone = tech_remaps.get(original)
        if clone is None:          # 356 did not run, or did not copy this one
            continue
        new_tid = _allocate_tech(dat, _FREE_VILL_TEMPLATE, civ_index, {}, tech_remaps)
        if new_tid < 0:
            continue
        tech = dat.techs[new_tid]
        tech.name = f"C-Bonus, Fre vill + {dat.techs[original].name}"
        # Same shape as every sibling: (the upgrade, the Town Center spawn hook).
        reqs = [-1] * len(tech.required_techs)
        reqs[0], reqs[1] = clone, _TC_SPAWN_TECH
        tech.required_techs = reqs
        tech.required_tech_count = 2
        if multiplier > 1 and 0 <= tech.effect_id < len(dat.effects):
            _multiply_effect(dat, tech.effect_id, multiplier)
        created += 1
    return created


def _apply_dropoff_discount(dat: DatFile, civ_index: int, multiplier: int) -> None:
    """Bonus 312's second line: -25% on every economic drop-off building.

    EC_MULTIPLY on attribute 100 (whole resource cost) rather than 104 (wood),
    so the Settlement's non-wood cost is discounted too if it ever gains one.
    Compounds with the multiplier the same way every other EC_MULTIPLY does.
    """
    factor = 0.75 ** max(1, multiplier)
    cmds = [EffectCommand(type=EC_MULTIPLY, a=uid, b=-1, c=100, d=factor)
            for uid in _DROPOFF_BUILDINGS]
    _add_auto_fire_tech(dat, civ_index, cmds,
                        name="C-Bonus, -25% drop-off buildings")
    print(f"       Drop-off buildings: {len(cmds)} discounted to {factor:.4f}")


# Unit-set bonuses that DE wrote for one line — mostly elephants.  The cards say elephant units
# (or melee elephant units), and the user chose all of them (issue #60,
# 2026-10-08), so each vanilla template tech below is extended to the rest of
# its set: its per-unit commands are copied onto every unit it leaves out.
#   640  card 303  +1/+1 armour          Battle Elephant only (Khmer)
#   672  card 79   +10% speed            Battle Elephant only, card says melee
#   662  card 83   -25% cost, Castle     Battle Elephant only
#   663  card 83   -35% cost, Imperial   Battle Elephant only
#   846  card 292  bonus-damage and conversion resistance — every vanilla
#                  elephant, not our Royal Battle Elephant or the Sannahya
#   626  Howdah    +1/+1 armour          Battle and War Elephant (Burmese UT)
#   622  Tusk Swords  +3 attack          Battle and War Elephant (Khmer UT); its
#                  text says melee elephant units, so the Armored and Siege
#                  Elephant too (#97)
# The same shape outside elephants:
#   1068/1072  card 336  Siege Weapons and Siege Warships +10/15% speed — Shu's
#                  own effect reaches the ships through the Lou Chuan alone,
#                  the only one Shu has (#93)
# Civ cards get a civ-owned auto-fire tech gated like the template (the
# half-catalog pattern bonus 312 uses); Howdah's commands join the UT itself.
_MELEE_ELEPHANT_UNITS = [239, 558, 1132, 1134, 1180, 1744, 1746, 2390, 2391]
# "Siege Warships" as Siege Engineers (377) uses the term, limited to the ships a
# civ here can have: Cannon Galleon line, Catapult Galleon, Dromon, Lou Chuan,
# Turtle Ships.  Siege Engineers names Demolition units separately, so they
# are not siege warships; the Chronicles and scenario ships are out of reach.
_SIEGE_WARSHIP_UNITS = [1948, 420, 691, 2633, 1795, 831, 832]
_UNIT_SET_EXTENSIONS: dict[int, list[int]] = {
    640: _ELEPHANT_UNITS, 672: _MELEE_ELEPHANT_UNITS, 662: _ELEPHANT_UNITS,
    663: _ELEPHANT_UNITS, 846: _ELEPHANT_UNITS, 626: _ELEPHANT_UNITS,
    622: _MELEE_ELEPHANT_UNITS,
    1068: _SIEGE_WARSHIP_UNITS, 1072: _SIEGE_WARSHIP_UNITS,
}


def _unit_set_extension_cmds(dat: DatFile, template_tid: int,
                             multiplier: int) -> list[EffectCommand]:
    """The template's per-unit commands, copied onto the units of its set it misses.

    Every template here gives each of its units the same commands, so the
    first covered unit in the set is the pattern.  Scaled like the copy of the
    template itself, so a x2 card is x2 on every line."""
    units = _UNIT_SET_EXTENSIONS[template_tid]
    by_unit: dict[int, list] = defaultdict(list)
    for c in dat.effects[dat.techs[template_tid].effect_id].effect_commands:
        if c.type in (EC_SET, EC_ADD, EC_MULTIPLY) and c.a >= 0:
            by_unit[int(c.a)].append(c)
    pattern = next((by_unit[u] for u in units if u in by_unit), [])
    return [scaled
            for uid in units if uid not in by_unit
            for c in pattern
            for scaled in _scale_ec_cmds(
                EffectCommand(type=c.type, a=uid, b=c.b, c=c.c, d=c.d), multiplier)]


def _apply_unit_set_extensions(dat: DatFile, civ_index: int, techs, multiplier: int) -> None:
    """Civ cards: one auto-fire tech per extended template, same age gate."""
    for tid in techs:
        if tid not in _UNIT_SET_EXTENSIONS:
            continue
        cmds = _unit_set_extension_cmds(dat, tid, multiplier)
        age = next((r for r in dat.techs[tid].required_techs if r in (101, 102, 103)), -1)
        _add_auto_fire_tech(dat, civ_index, cmds, age_req=age,
                            name=f"C-Bonus, whole unit set ({tid})")
        print(f"       Unit set: tech {tid} extended with {len(cmds)} commands")


# Bonus 105 — "Economic upgrades cost -40% food and available one age earlier".
# The catalog's ec_list covers the discount; the other half is structural.
_EARLY_ECO_BONUS = 105

# Vanilla implements "one age earlier" with effect-less shim techs owned by the
# Burgundians (civ=36).  Each auto-fires one age before the upgrade it unlocks
# and is listed as an ALTERNATIVE prerequisite on that upgrade — e.g. Wheelbarrow
# (213) requires 1 of [101 Feudal, 758], so a civ that can research 758 in the
# Dark Age gets Wheelbarrow in the Dark Age.  Nothing an EffectCommand can do.
_EARLY_ECO_SHIM_TECHS = (
    758,  # Feudal-tier eco techs   (Wheelbarrow, Gold/Stone Mining, Horse Collar,
          #                          Double-Bit Axe, Fishing Lines)
    759,  # Castle-tier             (Caravan)
    760,  # Imperial-tier           (Guilds)
    761,  # Heavy Plow
    766,  # Crop Rotation           (issue #80: missing, so it stayed Imperial)
    762,  # Bow Saw
    763,  # Hand Cart
    764,  # Gold Shaft Mining
    765,  # Stone Shaft Mining
    767,  # Two-Man Saw
    912,  # Gillnets
)


def _add_alt_prereq(dat: DatFile, original_tid: int, new_tid: int,
                    limit: int | None = None) -> int:
    """Let `new_tid` stand in for `original_tid` wherever it is a prerequisite.

    _allocate_tech copies a civ-gated tech to a NEW id, but every tech that
    named the original still names the original — and the original is gated to
    the civ we copied it from, so it never fires for us (CLAUDE.md quirk 9).
    Writing the copy into a spare required_techs slot fixes that without
    touching required_tech_count: the copy reads as one more way to satisfy the
    same requirement.  Other civs are unaffected, since they cannot research a
    tech gated to ours and their own route is left intact.

    The copy does not go into the dependent directly, though: it joins an
    OR-gate (see _alt_prereq_gate), and only the gate takes the dependent's
    spare slot.  Written directly, every civ in a mod spent one of the
    dependent's six slots, so the third civ with Winged Hussar (786 has two
    spare) or the fourth with early eco upgrades silently lost the bonus.

    `limit` caps how far into dat.techs to scan, so freshly appended copies are
    not themselves rewired.  Returns the number of techs re-pointed.
    """
    gate = _alt_prereq_gate(dat, original_tid, limit)
    if gate == -1:
        return 0
    _gate_add(dat, gate, new_tid)
    return sum(1 for tech in dat.techs[:limit] if gate in tech.required_techs)


_ALT_GATE_PREFIX = "EF alt-prereq gate "


def _alt_prereq_gate(dat: DatFile, original_tid: int,
                     limit: int | None = None) -> int:
    """Return the OR-gate standing in for `original_tid`, creating it on first use.

    The gate is a global (civ=-1) invisible auto-fire tech with
    required_tech_count=1 whose slots hold every civ's private copy of the
    original, so it fires for any player whose civ owns one.  It is written
    once into each tech that names the original.  Keyed on its name so a
    DatFile reused across civs (build_all) finds the same gate.  Returns -1
    when no dependent had a free slot for it.
    """
    name = f"{_ALT_GATE_PREFIX}{original_tid}"
    for i, t in enumerate(dat.techs):
        if t.name == name:
            return i
    dependents = [t for t in dat.techs[:limit]
                  if original_tid in t.required_techs
                  and not t.name.startswith(_ALT_GATE_PREFIX)]
    gate_tid = len(dat.techs)
    placed = 0
    for tech in dependents:
        reqs = list(tech.required_techs)
        if -1 not in reqs:
            print(f"       WARNING: tech {tech.name!r} has no free required_techs "
                  f"slot — prerequisite {original_tid} could not be re-pointed")
            continue
        reqs[reqs.index(-1)] = gate_tid
        tech.required_techs = tuple(reqs)
        placed += 1
    if not placed:
        return -1
    dat.techs.append(_make_gate_tech(dat, original_tid, name))
    return gate_tid


def _make_gate_tech(dat: DatFile, template_tid: int, name: str):
    gate = deepcopy(dat.techs[template_tid])
    gate.name = name
    gate.civ = -1
    gate.effect_id = -1
    gate.required_techs = (-1,) * 6
    gate.required_tech_count = 1
    gate.research_locations = [ResearchLocation(location_id=-1, research_time=0,
                                                button_id=0, hot_key_id=-1)]
    gate.resource_costs = _zero_costs()
    return gate


def _gate_add(dat: DatFile, gate_tid: int, member_tid: int) -> None:
    """Add member_tid to the gate, chaining into a child gate when full.
    The last slot is kept for the child, so a gate never runs out."""
    reqs = list(dat.techs[gate_tid].required_techs)
    if member_tid in reqs:
        return
    free = reqs.count(-1)
    if free >= 2:
        reqs[reqs.index(-1)] = member_tid
        dat.techs[gate_tid].required_techs = tuple(reqs)
        return
    child = next((r for r in reqs if r != -1
                  and dat.techs[r].name.startswith(_ALT_GATE_PREFIX)), None)
    if child is None:
        child = len(dat.techs)
        dat.techs.append(_make_gate_tech(dat, gate_tid,
                                         f"{dat.techs[gate_tid].name}+"))
        reqs[reqs.index(-1)] = child
        dat.techs[gate_tid].required_techs = tuple(reqs)
    _gate_add(dat, child, member_tid)


# Bonuses whose catalog tech is a civ-gated *trigger* that some other tech names
# as a prerequisite.  _allocate_tech copies the trigger to a new id, but the
# dependent still names the original — gated to a civ that is not ours, so it
# never fires (CLAUDE.md quirk 9).  Maps bonus id → (trigger tech ids, what
# breaks when the copy is missing).
#
#   282 "Winged Hussar replaces Hussar" — the catalog copies the Poles' trigger
#       (789), but the Winged Hussar tech (786) is global and demands 3 of
#       [115 Imperial, 254 Light Cavalry, 788 Lithuanian trigger, 789 Polish
#       trigger].  A custom civ satisfies only 115 and 254, so 786 never fired
#       while the copied 789 had already disabled the Hussar (issue #27).
#   360 "Heavy Cavalry Archer available in Castle Age, -50% cost" — tech 218
#       demands 2 of [103 Imperial, 192 Cav Archer (Castle), 1004 Khitan
#       trigger].  Without the re-point our civ only ever reaches 192 + 103, so
#       the upgrade stayed Imperial-only and the card's headline did nothing.
#       With it, the auto-fire copy of 1004 pairs with 192 in the Castle Age.
#    99 "Siege Workshop and Battering Ram in the Feudal Age" — the Cumans'
#       copies stood behind global techs naming the originals: Siege Workshop
#       149 wants 2 of [102, 668 Blacksmith, 705], Capped Ram 96 wants 103 or
#       706, and 135's Castle Age building count takes 1218, which wants 295 (a
#       Siege Workshop counts).  So the card did nothing at all (#109).  The
#       Workshop and Ram themselves are unlocked directly instead; see
#       _add_feudal_siege_unlocks.
#   109 "Can build Donjon" — Arrowslits for the Guard Tower and Keep (610,
#       611) want 2 of [608 Arrowslits, the tower tech, 775 the Sicilian Donjon
#       trigger]; that pair is what lets them reach the Donjon too.
#   316 "Fortified Church replaces Monastery" — every upgrade to its arrows
#       (Fletching, Bodkin, Bracer, Chemistry, Murder Holes, Svan Towers: 931,
#       943-947) and its Imperial Age armour (942) wants 2 of [the tech, 930
#       Georgian, 941 Armenian], so a custom civ's church never improved.
_ALT_PREREQ_BONUSES: dict[int, tuple[tuple[int, ...], str]] = {
    99: ((295, 706),
         "the Siege Workshop and Capped Ram keep their usual ages"),
    109: ((775,),
          "Arrowslits will not reach the Donjon"),
    316: ((930,),
          "the Fortified Church gets no arrow or armour upgrades"),
    282: ((789, 788),   # Poles first — the catalog copies that one
          "the Hussar will be disabled with no replacement"),
    360: ((1004,),
          "the Heavy Cavalry Archer upgrade stays Imperial-only"),
}

# Card 99's Siege Workshop and Battering Ram come from techs of the civ's own
# that carry the enable, as the regional unit cards do.  Round 1 of #109 went
# through the gates instead (an effect-less copy of 705 into Siege Workshop
# 149, an empty Feudal trigger into Ram 162 where the Cumans' cavalry speed
# 711 stands); the Capped Ram's gate worked in game, but no Feudal Workshop
# appeared (2026-10-31).  Which link failed is unknown; this route has no gate.
_FEUDAL_SIEGE_BONUS = 99
_FEUDAL_SIEGE_UNLOCKS = (
    # (name, the vanilla make-avail whose effect it copies, prerequisites)
    ("EF Feudal Siege Workshop", 149, (101, 668)),     # 668: a Blacksmith stands
    ("EF Feudal Battering Ram",  162, (101,)),
)


def _add_feudal_siege_unlocks(dat: DatFile, civ_index: int, civ_def: dict) -> int:
    """This civ's own Feudal Age unlocks for the Siege Workshop and Battering
    Ram; a tree that leaves either out keeps it out.  Returns how many."""
    units, buildings = _tree_unit_ids(civ_def), _tree_building_ids(civ_def)
    has_tree = bool(units or buildings)
    wanted = {149: not has_tree or 49 in buildings,
              162: not has_tree or 1258 in units}
    made = 0
    for name, make_avail, reqs in _FEUDAL_SIEGE_UNLOCKS:
        if not wanted[make_avail]:
            continue
        src = dat.techs[make_avail]
        dat.effects.append(Effect(name=name, effect_commands=[
            deepcopy(ec) for ec in dat.effects[src.effect_id].effect_commands]))
        tech = _make_tech(name, len(dat.effects) - 1, civ_index)
        tech.required_techs = tuple(reqs) + (-1,) * (6 - len(reqs))
        tech.required_tech_count = len(reqs)
        dat.techs.append(tech)
        made += 1
    return made



def _apply_early_eco_shims(dat: DatFile, civ_index: int) -> int:
    """Give this civ its own copies of the Burgundian eco shims, and point the
    upgrades at them.

    _allocate_tech alone is not enough: it copies a shim to a NEW tech id, but
    Wheelbarrow still names the original 758 in its required_techs, and 758 is
    civ-gated to the Burgundians so it never fires for us (CLAUDE.md quirk 9).
    The copy therefore has to be threaded back into every upgrade that referenced
    the original — written into a spare required_techs slot, leaving
    required_tech_count alone so the copy reads as one more way to satisfy the
    same requirement.  Other civs are unaffected: they cannot research a tech
    gated to civ_index, and their own route (the age advance) is untouched.
    """
    n_techs_before = len(dat.techs)          # never wire into our own new copies
    seen: dict[int, int] = {}
    n_alloc = n_wired = 0

    for shim in _EARLY_ECO_SHIM_TECHS:
        if not (0 <= shim < len(dat.techs)):
            continue
        new_tid = _allocate_tech(dat, shim, civ_index, seen)
        if new_tid == -1 or new_tid == shim:
            continue                          # out of range, or already global
        n_alloc += 1
        n_wired += _add_alt_prereq(dat, shim, new_tid, limit=n_techs_before)

    print(f"       Early eco upgrades: {n_alloc} shim techs allocated, "
          f"{n_wired} upgrades re-pointed")
    return n_alloc


def _lock_unclaimed_optin_techs(dat: DatFile, civ_index: int, civ_def: dict) -> int:
    """Explicitly disable every global opt-in tech this civ did not unlock.

    Opt-in make-avail techs (Settlement 1353, Eagle Warrior 433, Elephant Archer
    480, Steppe Lancer 714, Rocket Cart 979, the Champi line, camels, ...) are
    `civ=-1` and gated only on an age, and vanilla never puts them in ANY civ's
    type=102 list — the engine keeps them locked until a civ's TT effect opts in
    with a type=8.  Human players therefore never see a button for them, because
    the per-civ tech tree JSON has no node.  The AI does not build from that
    JSON, so for any civ that neither unlocked nor disabled the tech, the AI can
    still build/train the unit — Settlements alongside Mills being the reported
    case (issues #15, #24).

    Writing the type=102 makes the intent explicit instead of relying on the
    engine's implicit lock.  It is a no-op where the engine already locks them.

    Must run AFTER bonuses: several bonus handlers add their own type=8 opt-ins,
    and a tech carrying both commands would be disabled rather than unlocked.

    Keyed on stable tech properties (referenced by a type=8 anywhere + civ=-1)
    rather than on the vanilla type=102 pool, so processing many civs against one
    DatFile can't feed this civ's freshly written disables back into the next
    civ's risky set.  Returns the number of commands added.
    """
    tt_eff_id = dat.civs[civ_index].tech_tree_id
    if not (0 <= tt_eff_id < len(dat.effects)):
        return 0

    optin: set[int] = set()
    for civ in dat.civs:
        tti = civ.tech_tree_id
        if 0 <= tti < len(dat.effects):
            for c in dat.effects[tti].effect_commands:
                if c.type == 8:
                    tid = int(c.a)
                    if 0 <= tid < len(dat.techs) and dat.techs[tid].civ == -1:
                        optin.add(tid)

    cmds      = dat.effects[tt_eff_id].effect_commands
    unlocked  = {int(c.a) for c in cmds if c.type == 8}
    disabled  = {int(c.d) for c in cmds if c.type == 102}

    # The starting scout is spawned by the engine, but its unit still needs its
    # make-avail tech (Incas start with a Champi Runner and do unlock tech 1350).
    # Never disable the tech that enables the scout this civ starts with.
    scout = civ_def.get("starting_scout")
    if scout in STARTING_SCOUT_UNITS or starting_scout_ok(dat, scout):
        for tid in list(optin):
            eid = dat.techs[tid].effect_id
            if not (0 <= eid < len(dat.effects)):
                continue
            for c in dat.effects[eid].effect_commands:
                if _is_enable(c) and int(c.a) == scout:
                    unlocked.add(tid)
                    break

    to_lock = sorted(optin - unlocked - disabled)
    cmds.extend(EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(tid))
                for tid in to_lock)
    return len(to_lock)


# Bonus 102 "Each garrisoned relic gives +1 attack to Knights and Unique Unit".
# The Lithuanian techs it copies (699-702) name the Leitis by id, and add
# MELEE attack (class 4) — so for any other civ the Unique Unit half went to a
# unit it doesn't have, and a ranged UU (Mangudai) would ignore melee anyway.
_RELIC_ATTACK_TECHS = (699, 700, 701, 702)
_LEITIS, _ELITE_LEITIS = 1234, 1236


def _uu_attack_class(dat: DatFile, civ_index: int, unit_id: int) -> int:
    """3 (pierce) or 4 (melee) — whichever base attack the unit deals more of."""
    try:
        attacks = dat.civs[civ_index].units[unit_id].type_50.attacks
    except (IndexError, AttributeError):
        return 4
    amounts = {a.class_: a.amount for a in attacks if a.class_ in (3, 4)}
    return 3 if amounts.get(3, 0) > amounts.get(4, 0) else 4


def _retarget_relic_attack_to_uu(dat: DatFile, civ_index: int,
                                 bonus_tech_map: dict[int, int],
                                 uu_id: int, elite_uu_id: int, second: tuple = ()) -> int:
    """Point bonus 102's Leitis commands at this civ's own UU (issue #48).

    Only touches the civ's private copies of 699-702 (they are civ-gated, so
    _allocate_tech gave them their own effects).  Returns commands rewritten.
    """
    targets = {_LEITIS: uu_id, _ELITE_LEITIS: elite_uu_id if elite_uu_id >= 0 else uu_id}
    if uu_id < 0:
        return 0
    rewritten = 0
    for tid in _RELIC_ATTACK_TECHS:
        new_tid = bonus_tech_map.get(tid)
        if new_tid is None or new_tid == tid:
            continue
        eff_id = dat.techs[new_tid].effect_id
        if not 0 <= eff_id < len(dat.effects):
            continue
        cmds = dat.effects[eff_id].effect_commands
        for ec in list(cmds):
            if ec.type == EC_ADD and int(ec.c) == 9 and int(ec.a) in targets:
                was = int(ec.a)
                ec.a = targets[was]
                cls = _uu_attack_class(dat, civ_index, int(ec.a))
                ec.d = float(cls * 256 + (int(ec.d) & 255))
                rewritten += 1
                # The second unique unit too (the user, 2026-11-13).
                # A built one (an added Castle line): its base tiers, and the top one.
                for uid2 in ((second[:-1] or second) if was == _LEITIS else second[-1:]):
                    ec2 = deepcopy(ec)
                    ec2.a = uid2
                    ec2.d = float(_uu_attack_class(dat, civ_index, uid2) * 256 + (int(ec.d) & 255))
                    cmds.append(ec2)
    return rewritten


def _restore_elite_upgrade_location(dat: DatFile, tech_id: int, civ_index: int) -> None:
    """Fix a cloned elite-upgrade tech whose research_location building was wiped
    to -1 by step-0 nullification. Derives the correct building from the base
    unit's own train_locations (e.g. Castle=82 for Organ Gun, Dock=45 for Caravel).
    No-ops if the tech already has a valid location or is auto-fire (time==0)."""
    if not (0 <= tech_id < len(dat.techs)):
        return
    t = dat.techs[tech_id]
    if not (t.research_locations
            and t.research_locations[0].location_id == -1
            and t.research_locations[0].research_time > 0):
        return
    eid = t.effect_id
    if not (0 <= eid < len(dat.effects)):
        return
    for ec in dat.effects[eid].effect_commands:
        if ec.type == EC_UPGRADE:
            base_uid = int(ec.a)
            if base_uid < len(dat.civs[civ_index].units):
                u = dat.civs[civ_index].units[base_uid]
                if u and u.creatable and u.creatable.train_locations:
                    bldg = u.creatable.train_locations[0].unit_id
                    if bldg > 0:
                        t.research_locations[0].location_id = bldg
                        print(f"       Restored elite-upgrade location: tech {tech_id} → building {bldg}")
            break


def _own_renamed_uu_strings(dat: DatFile, civ_index: int, civ_def: dict,
                            uu_id: int, elite_id: int, elite_tech_id: int) -> None:
    """Give a renamed or re-described VANILLA unique unit string ids of its own.

    A vanilla UU's strings are the game's, shared with the civ that really owns
    it, so writing the new name over them renamed that civ's unit too — a
    Ghulam renamed "Qurchi" was Qurchi for the Hindustanis as well, while the
    Elite upgrade (its own vanilla ids, which nothing wrote) still said "Elite
    Ghulam" (a Discord user's Safavids, 2026-10-10).

    This civ's copies of the unit, the elite unit and its private elite-upgrade
    tech move to the civ's KM-UU pool slots, exactly as a KM-custom UU's do (a
    civ has one or the other, never both).  The elite tech shares the elite
    unit's ids, as km_custom_uu's does.  The routes write text to whatever ids
    _resolve_uu_info reads here, and always write the name once the unit owns
    pool ids (uu_owns_strings) — a pool id with nothing written shows campaign
    dialogue.  An unchanged vanilla UU keeps the game's strings and tooltip.
    """
    uu = civ_def.get("unique_unit")
    uu = uu if isinstance(uu, dict) else {}
    if not ((uu.get("name") or "").strip() or (uu.get("description") or "").strip()):
        return
    units = dat.civs[civ_index].units
    for uid, sid in ((uu_id, _km_uu_sid(civ_index, 0)),
                     (elite_id, _km_uu_sid(civ_index, 1))):
        if 0 <= uid < len(units) and units[uid] is not None:
            # For logs and warnings (unit_label): the name the routes will write.
            old = _display_name(units[uid].language_dll_name, units[uid].name)
            new = (uu.get("name") or "").strip()
            _OWN_STRING_NAMES[sid] = (new if uid == uu_id else f"Elite {new}") if new else old
            units[uid].language_dll_name = sid
            units[uid].language_dll_creation = _creation_sid(sid)
            units[uid].language_dll_help = _help_sid(sid)
    if 0 <= elite_tech_id < len(dat.techs) and dat.techs[elite_tech_id].civ == civ_index:
        sid = _km_uu_sid(civ_index, 1)
        tech = dat.techs[elite_tech_id]
        tech.language_dll_name = sid
        tech.language_dll_description = _creation_sid(sid)
        tech.language_dll_help = _help_sid(sid)
        tech.language_dll_tech_tree = -1
    print(f"       KM UU (vanilla, renamed): units {uu_id}/{elite_id} and elite tech "
          f"{elite_tech_id} use pool string ids from {_km_uu_sid(civ_index, 0)}")


def _apply_km_uu(dat: DatFile, civ_index: int, km_uu_index: int) -> tuple[int, int]:
    """Allocate make-avail + elite upgrade techs for a vanilla KM UU index.

    Returns (new_make_avail_tech_id, new_elite_tech_id) — the DAT indices of
    the freshly allocated civ-specific copies. Both are -1 if the index is
    unknown. Pass these IDs to _patch_per_civ_techtree via civ_result so the
    CivTechTrees JSON Trigger Tech ID field can be updated correctly.
    """
    pair = _KM_UU_TECHS.get(km_uu_index)
    if pair is None:
        return -1, -1
    make_avail_id, elite_id = pair
    # Share _seen so the elite tech's required-tech pointer to make_avail
    # reuses the already-allocated copy instead of creating a duplicate.
    seen: dict[int, int] = {}
    new_ma = _allocate_tech(dat, make_avail_id, civ_index, seen)
    new_el = _allocate_tech(dat, elite_id,      civ_index, seen)
    print(f"       KM UU index {km_uu_index}: make-avail {make_avail_id}→{new_ma}, elite {elite_id}→{new_el}")
    return new_ma, new_el


# ── The second unique unit ────────────────────────────────────────────────────
# A civ may train a second unique unit at the Castle (the user, 2026-11-13): the
# same pick as the first, from the same pool, built by the same two paths, on
# the first free column of the Castle — button 4, its Elite upgrade on 9, one
# row below as every UU's is.  The hero leaves button 4 for page 2 then.
SECOND_UU_BUTTON, SECOND_UU_ELITE_BUTTON = 4, 9
SECOND_UU_HOTKEY = 16730                       # Castle button 4's own (the hero's)
DONJON = 1665
_DONJON_UU_HOTKEY = 16408                      # the Serjeant's Donjon button 1


def _castle_twins(dat: DatFile, civ_index: int, civ_def: dict, unit_ids, has_krepost: bool) -> None:
    """The Krepost and the Donjon train the civ's unique units on their Castle
    buttons, as the Bulgarians' Krepost trains the Konnik and the Sicilians'
    Donjon the Serjeant — the second one and every tier of one built at the
    Castle too (#132).

    The Donjon stands in the Feudal Age, but a unique unit only from the
    Castle Age (the user, 2026-11-17): every unique unit's make-available
    tech waits for the Castle Age, so the slot is idle until then.  The
    Serjeant is the exception, as in the game — Feudal, with his own slot.
    The Elite takes the same slot, so the upgrade at the Castle moves the
    Donjon's button to it too (quirk 3)."""
    has_donjon = DONJON in _tree_building_ids(civ_def) or any(
        isinstance(e, (list, tuple)) and e and int(e[0]) == 109 for e in get_civ_bonuses(civ_def))
    sites = ([km_custom_uu.BUILDING_KREPOST] if has_krepost else []) + ([DONJON] if has_donjon else [])
    if not sites:
        return
    units = dat.civs[civ_index].units
    for uid in dict.fromkeys(unit_ids):
        u = units[uid] if 0 <= uid < len(units) else None
        cre = u.creatable if u is not None else None
        castle = next((tl for tl in (cre.train_locations if cre is not None else ())
                       if tl.unit_id == BUILDING_CASTLE), None)
        if castle is None:
            continue
        for site in sites:
            if any(tl.unit_id == site for tl in cre.train_locations):
                continue
            tl = deepcopy(castle)
            tl.unit_id = site
            if site == DONJON and tl.button_id == 1:
                tl.hot_key_id = _DONJON_UU_HOTKEY
            cre.train_locations.append(tl)


HARBOR, _THALASSOCRACY, _DOCK = 1189, 624, 45
VILLAGER_BUILDER = 118                         # the villager every build button names
_WATCH_TOWER = 79


def _apply_harbor(dat: DatFile, civ_index: int, civ_def: dict) -> int | None:
    """The Harbor in the Dock's place (2.8.0).  The Malay get it from their
    Castle Age UT Thalassocracy (624): an upgrade of the Dock's four age copies
    into the Harbor.  A tree holding it gets that upgrade from the start, in a
    tech of the civ's own, and every tech that waits for Thalassocracy (the
    Harbor's arrows, 669-671 and 734-736) takes it too.  The Dock stays enabled
    under it (_UPGRADE_ONLY_BUILDINGS) and keeps its ships and techs, as the
    Malay's do; the later age upgrades of the Dock find no Dock to convert.
    Inferred from the DAT, as the Fortified Church's was.  The new tech id."""
    if HARBOR not in _tree_building_ids(civ_def):
        return None
    src = dat.techs[_THALASSOCRACY]
    eff = deepcopy(dat.effects[src.effect_id])
    eff.name = "EF Harbor replaces Dock"
    tid = len(dat.techs)
    dat.techs.append(_make_tech("EF Harbor replaces Dock", _append_effect(dat, eff), civ_index))
    _add_alt_prereq(dat, _THALASSOCRACY, tid, limit=tid)
    return tid


def _donjon_tower_button(dat: DatFile, civ_index: int, civ_def: dict) -> bool:
    """The Donjon replaces the tower line (2.8.0, the user): with no Watch
    Tower in the tree it takes the Watch Tower's villager button (9, military
    page).  Its own is 5, the Krepost's too, so a civ with both had one button
    for two buildings."""
    tree = _tree_building_ids(civ_def)
    if DONJON not in tree or _WATCH_TOWER in tree:
        return False
    units = dat.civs[civ_index].units
    tower, donjon = units[_WATCH_TOWER], units[DONJON]
    for tl in donjon.creatable.train_locations:
        if tl.unit_id == VILLAGER_BUILDER:
            src = next((t for t in tower.creatable.train_locations if t.unit_id == VILLAGER_BUILDER), None)
            tl.button_id = src.button_id if src is not None else 9
            if src is not None:
                tl.hot_key_id = src.hot_key_id
    return True


# The unique unit at the Donjon (2.8.0, the user's choice): "castle" (the
# default since 2026-11-17: the slot waits for the Castle Age), "feudal", or
# "feudal_weaker" — Feudal, weaker until the Castle Age as the Serjeant is
# (Feudal 50 HP, 2/1 armour, 5 attack; Castle 75, 4/2, 8): a third less HP,
# 37.5% less attack, half the armour, never below 0, given back by a tech of
# the civ's own when the Castle Age arrives.
DONJON_UU_MODES = ("castle", "feudal", "feudal_weaker")
_FEUDAL_HP, _FEUDAL_ATTACK = 2 / 3, 0.625
_ATTACK_ATTR, _ARMOUR_ATTR, _HP_ATTR = 9, 8, 0


def _donjon_uu_feudal(dat: DatFile, civ_index: int, civ_def: dict, make_avails) -> list[int]:
    """Unique units at the Donjon from the Feudal Age: for each (make-avail
    tech, unit), a Feudal tech of the civ's own with the make-avail's enable.
    A unit already available in the Feudal Age (the Serjeant) is left alone.
    The techs written."""
    mode = civ_def.get("donjon_uu")
    if mode not in ("feudal", "feudal_weaker") or DONJON not in _tree_building_ids(civ_def) and not any(
            isinstance(e, (list, tuple)) and e and int(e[0]) == 109 for e in get_civ_bonuses(civ_def)):
        return []
    units = dat.civs[civ_index].units
    out = []
    for tid, uid in make_avails:
        if tid is None or not 0 <= tid < len(dat.techs) or not 0 <= uid < len(units) or units[uid] is None:
            continue
        t = dat.techs[tid]
        if 101 in t.required_techs:
            continue
        cmds = [deepcopy(c) for c in dat.effects[t.effect_id].effect_commands
                if c.type == EC_ENABLE and int(c.a) == uid and c.b != 0]
        if not cmds:
            continue
        early = len(dat.techs)
        dat.techs.append(_make_tech(f"EF Donjon {uid} Feudal", _append_effect(dat, Effect(
            name=f"EF Donjon {uid} Feudal", effect_commands=cmds)), civ_index, age_req=101))
        out.append(early)
        if mode != "feudal_weaker":
            continue
        u = units[uid]
        back = []
        hp = int(round(u.hit_points * _FEUDAL_HP))
        if 0 < hp < u.hit_points:
            back.append(EffectCommand(type=EC_ADD, a=uid, b=-1, c=_HP_ATTR, d=float(u.hit_points - hp)))
            u.hit_points = hp
        if u.type_50 is not None:
            for a in u.type_50.attacks:
                if a.class_ in (3, 4) and a.amount > 0:
                    new = int(round(a.amount * _FEUDAL_ATTACK))
                    if new < a.amount:
                        back.append(EffectCommand(type=EC_ADD, a=uid, b=-1, c=_ATTACK_ATTR,
                                                  d=float(a.class_ * 256 + a.amount - new)))
                        a.amount = new
            for a in u.type_50.armours:
                if a.class_ in (3, 4) and a.amount > 0:
                    new = a.amount // 2
                    if new < a.amount:
                        back.append(EffectCommand(type=EC_ADD, a=uid, b=-1, c=_ARMOUR_ATTR,
                                                  d=float(a.class_ * 256 + a.amount - new)))
                        a.amount = new
        if back:
            dat.techs.append(_make_tech(f"EF Donjon {uid} Castle Age", _append_effect(dat, Effect(
                name=f"EF Donjon {uid} Castle Age", effect_commands=back)), civ_index, age_req=102))
            out.append(len(dat.techs) - 1)
    return out


def _uu_unit_pair(dat: DatFile, make_avail: int, elite_tech: int) -> tuple[int, int]:
    """(unit, elite) for a unique unit's two techs: the unit its make-avail
    tech enables, and what the Elite upgrade turns THAT unit into.  Not the
    upgrade's first command: the Konnik's lists the dismounted Konnik first and
    the Ratha's its melee form, so taking it aimed Anarchy and the like at a
    form nobody trains.  (-1, -1) when the techs say nothing."""
    def cmds(tid):
        if 0 <= tid < len(dat.techs) and 0 <= dat.techs[tid].effect_id < len(dat.effects):
            return dat.effects[dat.techs[tid].effect_id].effect_commands
        return []
    ups = [(int(c.a), int(c.b)) for c in cmds(elite_tech) if c.type == EC_UPGRADE]
    uu = next((int(c.a) for c in cmds(make_avail) if c.type == EC_ENABLE and c.b != 0), -1)
    if uu < 0:
        return ups[0] if ups else (-1, -1)
    return uu, next((b for a, b in ups if a == uu), uu)


def get_second_uu_index(civ_def: dict) -> int | None:
    uu = civ_def.get("second_uu")
    if isinstance(uu, dict) and uu.get("km_idx") is not None:
        try:
            return int(uu["km_idx"])
        except (TypeError, ValueError):
            return None
    return None


def _apply_second_uu(dat: DatFile, civ_index: int, civ_def: dict, has_krepost: bool,
                     warnings: list) -> dict | None:
    """Build the civ's second unique unit.  Returns
    {km_idx, unit_id, elite_id, make_avail, elite_tech, sids, names, strings}.

    A game unit (Huskarl, Konnik, a Chronicles unit) gets this civ's copies of
    its civ-gated techs, as the first does (_apply_km_uu); a preset or scenario
    unit is appended new (km_custom_uu).  Either way the two units and the
    Elite upgrade take string ids of their own (_editor_sid), so the routes
    write the names and Castle hovers from extra_unit_strings alone and a game
    unit's strings stay its owner's.  Its button moves to the Castle's (and
    Krepost's) button 4 and the Elite upgrade to 9.
    """
    km = get_second_uu_index(civ_def)
    if km is None:
        return None
    if km == get_km_uu_index(civ_def):
        warnings.append("The second unique unit is the same as the first — left out.")
        return None
    spec = civ_def.get("second_uu") or {}
    units = dat.civs[civ_index].units
    s_uu, s_el = _editor_sid(dat), _editor_sid(dat)
    if km in _KM_UU_TECHS:
        ma, et = _apply_km_uu(dat, civ_index, km)
        _restore_elite_upgrade_location(dat, et, civ_index)
        uu_id, elite_id = _uu_unit_pair(dat, ma, et)
        if uu_id < 0:
            warnings.append(f"The second unique unit ({_KM_UU_NAMES.get(km, km)}) couldn't be found "
                            "in this game version — left out.")
            return None
        if elite_id < 0:
            elite_id = uu_id
        if has_krepost:
            for uid in {uu_id, elite_id}:
                cre = units[uid].creatable if units[uid] is not None else None
                tls = cre.train_locations if cre is not None else []
                if tls and not any(tl.unit_id == km_custom_uu.BUILDING_KREPOST for tl in tls):
                    k = deepcopy(tls[0])
                    k.unit_id = km_custom_uu.BUILDING_KREPOST
                    cre.train_locations.append(k)
        default = _KM_UU_NAMES.get(km) or _display_name(units[uu_id].language_dll_name, units[uu_id].name)
        elite_default = (_display_name(units[elite_id].language_dll_name, None) if elite_id != uu_id else None)
    elif km in km_custom_uu.PRESETS:
        uu_id, elite_id, ma, et = km_custom_uu.append_km_custom_uu(
            dat, civ_index, km, s_uu, _help_sid(s_uu), s_el, _help_sid(s_el), has_krepost=has_krepost)
        units = dat.civs[civ_index].units
        default, elite_default = km_custom_uu.PRESETS[km]["name"], None
    else:
        warnings.append(f"The second unique unit (index {km}) isn't one Empire Forge knows — left out.")
        return None

    name = (spec.get("name") or "").strip() or default
    elite_name = (f"Elite {name}" if (spec.get("name") or "").strip() or not elite_default
                  else elite_default)
    names = [name, elite_name]
    for uid, sid, nm in ((uu_id, s_uu, name), (elite_id, s_el, elite_name)):
        _OWN_STRING_NAMES[sid] = nm
        u = units[uid]
        u.language_dll_name, u.language_dll_creation, u.language_dll_help = sid, _creation_sid(sid), _help_sid(sid)
        if uid == elite_id == uu_id:
            names[1] = name
            break
    if 0 <= et < len(dat.techs) and dat.techs[et].civ == civ_index:
        t = dat.techs[et]
        t.language_dll_name, t.language_dll_description = s_el, _creation_sid(s_el)
        t.language_dll_help, t.language_dll_tech_tree = _help_sid(s_el), -1

    # Castle (Krepost, Donjon) button 4; the Elite upgrade one row below.
    # A Serjeant brings his own Donjon slot on button 1, the first unit's there.
    _, by_pos = _grid_hotkeys(dat)
    elite_hk = by_pos.get(SECOND_UU_ELITE_BUTTON)
    for uid in {uu_id, elite_id}:
        for tl in units[uid].creatable.train_locations:
            if tl.unit_id in (BUILDING_CASTLE, km_custom_uu.BUILDING_KREPOST, DONJON):
                tl.button_id, tl.hot_key_id = SECOND_UU_BUTTON, SECOND_UU_HOTKEY
    if 0 <= et < len(dat.techs) and dat.techs[et].civ == civ_index:
        for rl in dat.techs[et].research_locations:
            if rl.location_id in (BUILDING_CASTLE, km_custom_uu.BUILDING_KREPOST, DONJON):
                rl.button_id = SECOND_UU_ELITE_BUTTON
                if elite_hk:
                    rl.hot_key_id = elite_hk

    desc = (spec.get("description") or "").strip()
    extra = "Trainable at Castle and Krepost." if has_krepost else "Trainable at Castle."
    regen = {"extra": extra, "tag": f"{civ_def.get('alias', '')} unique unit".strip(), "desc": desc}
    strings = []
    for uid, sid, nm in ((uu_id, s_uu, names[0]), (elite_id, s_el, names[1])):
        u = units[uid]
        strings.append({"sid": sid, "name": nm, "desc_sid": _help_sid(sid), "unit_id": uid, "regen": regen,
                        "help_text": format_unit_tooltip_help(u, nm, extra=extra),
                        "ext_sid": _extended_tooltip_sid(sid),
                        "ext_text": format_unit_extended_tooltip(u, nm, tag=regen["tag"], desc=desc)})
        if uid == elite_id == uu_id:
            break
    print(f"       Second UU {km} ({name}): units {uu_id}/{elite_id}, make-avail {ma}, "
          f"elite tech {et}, Castle button {SECOND_UU_BUTTON}")
    return {"km_idx": km, "unit_id": uu_id, "elite_id": elite_id, "make_avail": ma, "elite_tech": et,
            "sids": [s_uu, s_el], "names": names, "strings": strings}


_VOICE_MAP_PATH = Path(__file__).parent / "voice_wwise_map.json"


def _voice_line_rebuilds() -> dict[int, dict[int, list[str]]]:
    """voice value -> {sound id: [file stems]} for voices whose DAT names are broken.

    Written by scripts/voice_wwise.py, which flags a civ when its DAT points
    several lines at one file or borrows another civ's files (the South
    American and Viking Sagas civs, and Khitans).  Missing file = no rebuilds,
    so a checkout without the map behaves exactly as before.
    """
    try:
        civs = json.loads(_VOICE_MAP_PATH.read_text(encoding="utf-8"))["civs"]
    except (OSError, ValueError, KeyError):
        return {}
    return {e["value"]: {int(sid): stems for sid, stems in e["lines"].items()}
            for e in civs.values() if e.get("lines")}


def assign_all_languages(dat: DatFile, assignments: list[tuple[int, int]]) -> None:
    """Remap DAT sound items for all custom civs using KM's 3-phase algorithm.

    assignments: list of (civ_index, language_value) pairs, one per custom civ.
      language_value is the 0-based KM civ index (0 = Britons, 1 = Franks, …).

    Phase 1: Copy source-language items to a temp slot (civ_index + CIV_OFFSET)
             to avoid re-matching them in subsequent passes.
    Phase 2: Delete every vanilla sound item (0 < civilization < CIV_OFFSET).
    Phase 3: Subtract CIV_OFFSET from all temp items so they land at civ_index.

    This mirrors KM's civbuilder.cpp assignLanguages() exactly, adapted so each
    civ can occupy any user-chosen slot instead of always starting at slot 1.
    """
    CIV_OFFSET = 100
    rebuilt = _voice_line_rebuilds()

    # Phase 1: copy source sounds to temporary high-range slots
    for civ_index, language_value in assignments:
        src_civ = language_value + 1
        temp_civ = civ_index + CIV_OFFSET
        lines = rebuilt.get(language_value, {})
        for sound in dat.sounds:
            size = len(sound.items)
            new_items = []
            for k in range(size):
                if sound.items[k].civilization == src_civ:
                    copy = deepcopy(sound.items[k])
                    copy.civilization = temp_civ
                    new_items.append(copy)
            stems = lines.get(sound.id)
            if stems and sound.items:
                # This voice's DAT filenames are FE placeholders (one name for
                # six lines, other civs' files) that the unmodded game never
                # reads, so write the line from voice_wwise_map.json instead.
                template = new_items[0] if new_items else sound.items[0]
                share, extra = divmod(100, len(stems))
                new_items = []
                for i, stem in enumerate(stems):
                    item = deepcopy(template)
                    item.civilization = temp_civ
                    item.filename = f"{stem}.wav"
                    item.probability = share + (extra if i == len(stems) - 1 else 0)
                    new_items.append(item)
            sound.items.extend(new_items)

    # Phase 2: delete all original vanilla civ sound items (0 < civ < CIV_OFFSET)
    for sound in dat.sounds:
        sound.items = [item for item in sound.items
                       if not (0 < item.civilization < CIV_OFFSET)]

    # Phase 3: move temp items back to their final civ_index slots
    for sound in dat.sounds:
        for item in sound.items:
            if item.civilization >= CIV_OFFSET:
                item.civilization -= CIV_OFFSET

    # Diagnostic spot-check
    snd295 = next((s for s in dat.sounds if s.id == 295), None)
    if snd295:
        print(f"  [lang] Sound 295 after remap: {len(snd295.items)} items")
        for item in snd295.items:
            if item.civilization > 0:
                print(f"         civ={item.civilization:>3}  res={item.resource_id}  file={item.filename!r}")


def _copy_architecture(src_civ, dst_civ) -> None:
    """Copy building and regional-unit graphics from one civ to another.

    Mirrors KM's copyArchitecture() from helpers.cpp.  Castle (unit slot 82)
    and Wonder (unit slot 276) are intentionally skipped so the castle/wonder
    graphic choices stay independent of the architecture set.

    Takes Civ objects rather than slot indices on purpose.  The source must be
    captured BEFORE apply_civ overwrites the target slot: when a civ replaces
    the very civ that represents its architecture (e.g. replacing Byzantines
    while choosing Mediterranean), looking the source up by index afterwards
    finds the half-built replacement and copies it onto itself — a silent
    no-op that leaves the Britons clone's architecture in place.
    """
    src_units = src_civ.units
    dst_units = dst_civ.units
    buildings = []

    for i, (src, dst) in enumerate(zip(src_units, dst_units)):
        if src is None or dst is None:
            continue
        cls = src.class_

        if cls in _ARCH_BUILDING_CLASSES and i != BUILDING_CASTLE and i != BUILDING_WONDER:
            buildings.append(i)
            dst.standing_graphic = src.standing_graphic
            dst.dying_graphic    = src.dying_graphic
            dst.undead_graphic   = src.undead_graphic
            dst.damage_graphics  = deepcopy(src.damage_graphics)
            dst.building         = deepcopy(src.building)
            if src.creatable is not None and dst.creatable is not None:
                dst.creatable.garrison_graphic = src.creatable.garrison_graphic

        elif cls in _ARCH_MOBILE_CLASSES:
            dst.standing_graphic = src.standing_graphic
            dst.dying_graphic    = src.dying_graphic
            dst.undead_graphic   = src.undead_graphic
            if src.dead_fish is not None and dst.dead_fish is not None:
                dst.dead_fish.walking_graphic = src.dead_fish.walking_graphic
            if src.type_50 is not None and dst.type_50 is not None:
                dst.type_50.attack_graphic = src.type_50.attack_graphic
            if src.creatable is not None and dst.creatable is not None:
                dst.creatable.garrison_graphic = src.creatable.garrison_graphic   # a loaded Transport Ship
            if src.bird is not None and dst.bird is not None:
                if cls == 19:
                    for st, dt in zip(src.bird.tasks, dst.bird.tasks):
                        dt.carrying_graphic_id = st.carrying_graphic_id
                elif cls == 18:
                    for st, dt in zip(src.bird.tasks, dst.bird.tasks):
                        dt.proceeding_graphic_id = st.proceeding_graphic_id

    # The Castle's and Wonder's rubble follow their own picks, copied before
    # this pass — and the Castle's (1430) is shared with the Thracian Fort,
    # which this pass does copy.
    own = {u.dead_unit_id for u in (dst_units[BUILDING_CASTLE], dst_units[BUILDING_WONDER]) if u is not None}
    _copy_rubble(src_units, dst_units, buildings, skip=own)

    # Units with regional art that no class filter reaches (see _ARCH_EXTRA_UNITS).
    for i in _ARCH_EXTRA_UNITS:
        if i < len(src_units) and i < len(dst_units):
            src, dst = src_units[i], dst_units[i]
            if src is not None and dst is not None:
                dst.standing_graphic = src.standing_graphic
                dst.dying_graphic    = src.dying_graphic
                dst.undead_graphic   = src.undead_graphic

    dst_civ.icon_set = src_civ.icon_set


# A civ's Monk voice has one gender, the voice civ's: the 13 civs whose vanilla
# Monk is a woman (Vikings, Incas, Mapuche, ...) select with priestess sound
# 597, and their Monk lines (423/424, which our voices are extracted onto) are
# female recordings; every other civ's are male.  Neither has the other gender.
# So a skin of the other gender — a female Monk speaking British, a male one
# speaking Mapuche (#58) — takes the villager lines of its own gender in the
# same language instead, as vanilla does for Jadwiga, a female missionary hero
# voiced with the female villager sound (435).  The Monk carrying a relic (286)
# speaks too; 134 is silent.  User's design, 2026-10-08.
_PRIESTESS_SELECT = 597
_MONK_VOICE_UNITS = (125, 286)
_VILLAGER_BY_GENDER = {False: 83, True: 293}       # male / female Villager


def _original_civs(dat: DatFile) -> dict:
    """{slot: the vanilla Civ object an earlier apply_civ overwrote} for this
    DatFile.

    build_all builds several civs on one DAT, and a later civ reads other
    slots as SOURCES: the Britons as its template, a vanilla civ for its
    architecture, castle, wonder and monk skin.  Reading `dat.civs[i]` after
    an earlier civ replaced slot i reads that custom civ instead — a plain civ
    built after a Britons-slot civ with card 330 came out with its big farms.
    Overwriting rebinds the slot, so the original object survives; it is kept
    here, and _every_civ keeps it in step with the edits made to every civ."""
    kept = getattr(dat, "_ef_original_civs", None)
    if kept is None:
        kept = dat._ef_original_civs = {}
    return kept


def _shipped_counts(dat: DatFile) -> tuple[int, int]:
    """(techs, effects) as the game shipped them, cached on the DatFile.

    apply_civ calls this before it appends anything, so on a multi-civ build
    the later civs still see the first civ's starting counts.  Without it, a
    catalog id past the end of an OLDER game's tables only looks missing for
    the first civ: an earlier civ's appended effects fill the gap, and a team
    bonus reading effect 1455 by index on a pre-Viking-Sagas DAT copied some
    other civ's bonus instead."""
    kept = getattr(dat, "_ef_shipped_counts", None)
    if kept is None:
        kept = dat._ef_shipped_counts = (len(dat.techs), len(dat.effects))
    return kept


def _tech_missing_from_game(dat: DatFile, tid: int) -> bool:
    """Is vanilla tech `tid` absent from this game version?

    DE reserves tech ids before it fills them: on a pre-Viking-Sagas DAT the
    Varangian Guard bonus techs (1478, 1488) are unnamed placeholders with no
    effect, so a card copying them builds and does nothing (reported
    2026-11-15).  A real tech with no effect of its own (295, a trigger) has a
    name, which is what tells the two apart."""
    if not 0 <= tid < _shipped_counts(dat)[0]:
        return True
    t = dat.techs[tid]
    return t.effect_id < 0 and not t.name


def catalog_cards_missing(dat: DatFile) -> list[int]:
    """Civ bonus cards whose vanilla techs this game version does not have —
    nonempty means the player's game is older than the catalog.  All of a
    card's techs, the same rule the wizard's picker hides cards by
    (api_builder_bonuses_catalog), so a card it offers always builds."""
    from bonus_catalog import _load
    out = []
    for bid, tids in _load()["civ"].items():
        if (isinstance(tids, list) and tids
                and all(_tech_missing_from_game(dat, int(t)) for t in tids)):
            out.append(int(bid))
    return sorted(out)


def _original_civ(dat: DatFile, idx: int):
    """Slot `idx` as the game shipped it: the kept original if an earlier civ
    in this build replaced it, else the slot itself."""
    return _original_civs(dat).get(idx, dat.civs[idx])


def shipped_tech_copy(dat: DatFile, tid: int, civ_index: int):
    """A copy of tech `tid` for `civ_index`, as the game shipped it: replacing
    a slot sends that civ's own techs to civ 99 AND takes them off their
    buildings, so a plain deepcopy of one (the Romans' Legionary, for a civ in
    the Romans' slot) could be researched nowhere (#180).  The effect is the
    caller's to copy or replace."""
    copy = deepcopy(dat.techs[tid])
    copy.civ = civ_index
    shipped = getattr(dat, "_ef_original_tech_locations", {}).get(tid)
    if shipped is not None:
        for loc, where in zip(copy.research_locations or [], shipped):
            loc.location_id = where
    return copy


def _shipped_tech_civ(dat: DatFile, tid: int) -> int:
    """The civ tech `tid` was gated to as the game shipped it.

    Replacing a slot sets that civ's leftover techs to civ 99 so they never
    fire.  A later civ in the same build that reads one as a SOURCE (a UT
    copied from the Goths' Anarchy, whose UU it must swap for its own) then
    saw civ 99 — and _src_civ_uu_ids(99) answered with whichever replaced
    civ's UU came first, so Anarchy kept training Huskarls (QA 2026-10-23)."""
    return getattr(dat, "_ef_original_tech_civs", {}).get(tid, dat.techs[tid].civ)


def _attack_classes_added(dat: DatFile, effect_ids, units=None) -> dict[int, set[int]]:
    """unit -> the attack classes these effects change on it.

    A command names one unit (a) or a whole unit class (a=-1, b=class) — the
    custom cards' groups ("Infantry" is classes 6/45/46/50) are written by
    class, so with `units` (a civ's unit list) a class target becomes every
    unit of that class in it.  Without, class targets are left out."""
    from dat_lazy import indices_of_class
    out: dict[int, set[int]] = {}
    for eid in effect_ids:
        if not 0 <= eid < len(dat.effects):
            continue
        for ec in dat.effects[eid].effect_commands:
            if ec.type not in (EC_SET, EC_ADD, EC_MULTIPLY) or int(ec.c) != 9:
                continue
            cls = (abs(int(ec.d)) >> 8) & 0xFF
            if ec.a >= 0:
                out.setdefault(int(ec.a), set()).add(cls)
            elif ec.b >= 0 and units is not None:
                for uid in indices_of_class(units, int(ec.b)):
                    out.setdefault(uid, set()).add(cls)
    return out


def _add_missing_attack_classes(dat: DatFile, civ_index: int, team_eff_id: int) -> int:
    """Give each unit a 0 entry for every attack class this civ's effects change.

    The engine only changes an attack class the unit already has: "+1 vs
    infantry" on a Skirmisher, which has no infantry entry, does nothing (card
    243 at x4, reported 2026-10-30).  Vanilla never hits this because its
    units carry 0-value entries for the classes their techs touch, and the one
    vanilla bonus that targets a missing class (the Varangian team bonus, +1 vs
    infantry for the Knight line) first creates it with attribute 161, "Add
    Attack Type".  Ten cards target a missing class (206 213 243 253 254 255
    256 263 268 275), so this runs after every bonus, UT and card rather than
    in any one handler.

    The team bonus reaches allies, whose units are any civ's, so its classes
    go on every civ; a 0 attack entry adds no damage.  Armour is left alone:
    a unit with no armour entry for a class takes no bonus damage from it at
    all, and a 0 entry would make it vulnerable.
    """
    own = [dat.civs[civ_index].tech_tree_id]
    own += [t.effect_id for t in dat.techs if t.civ == civ_index]
    added = 0
    for civs, effects in (([dat.civs[civ_index]], own), (_every_civ(dat), [team_eff_id])):
        for civ in civs:
            for uid, want in _attack_classes_added(dat, effects, civ.units).items():
                unit = civ.units[uid] if uid < len(civ.units) else None
                if unit is None or unit.type_50 is None:
                    continue
                have = {a.class_ for a in unit.type_50.attacks}
                for cls in sorted(want - have):
                    unit.type_50.attacks.append(AttackOrArmor(class_=cls, amount=0))
                    added += 1
    return added


_CIVILIAN_CLASS = 4            # unit.class_ of every villager variant (28 units)
_VILLAGER_ARMOUR_CLASS = 10


def _villager_armour_class(dat: DatFile) -> int:
    """Give every civ's villagers a 0 armour entry for the villager class.

    Bonus damage needs the target to carry the attacker's class, and no unit in
    current DE has armour class 10: cards 206 and 253 ("+attack vs villagers")
    could never land.  Nothing in vanilla attacks with class 10 either, so a 0
    entry changes no vanilla matchup (the Gurjaras' mounted-unit multiplier
    names class 10, but no cavalry has a class-10 attack).  Every civ and every
    build, not only a civ with such a card: enemy villagers are any civ's, and
    doing it always keeps the result independent of build order.
    """
    from dat_lazy import indices_of_class
    added = 0
    for civ in _every_civ(dat):
        # By index, so a lazily loaded civ parses only its villagers.
        for i in list(indices_of_class(civ.units, _CIVILIAN_CLASS)):
            unit = civ.units[i]
            if unit is None or unit.type_50 is None:
                continue
            if not any(a.class_ == _VILLAGER_ARMOUR_CLASS for a in unit.type_50.armours):
                unit.type_50.armours.append(AttackOrArmor(class_=_VILLAGER_ARMOUR_CLASS, amount=0))
                added += 1
    return added


def _every_civ(dat: DatFile) -> list:
    """Every civ's data for an edit that must reach ALL civs (a unit appended
    or a spare slot filled in each civ): the slots, plus the kept originals,
    so a civ later cloned from one lines up with the rest.  Reads that only
    scan the tech trees iterate dat.civs as before."""
    return [*dat.civs, *_original_civs(dat).values()]


def _female_monk_civs(dat: DatFile) -> set[int]:
    """DAT civ indices whose vanilla Monk is a woman, read once per DatFile.

    Cached on the DatFile on the first build, before any slot is overwritten:
    build_all reuses one DAT for several civs, and a slot an earlier civ
    replaced is a Britons clone with a male Monk (quirk 10's lesson)."""
    cached = getattr(dat, "_ef_female_monk_civs", None)
    if cached is None:
        cached = {i for i, c in enumerate(dat.civs)
                  if len(c.units) > 125 and c.units[125] is not None
                  and c.units[125].selection_sound == _PRIESTESS_SELECT}
        dat._ef_female_monk_civs = cached
    return cached


def _match_monk_voice(dat: DatFile, dst_civ, skin_units: list | None,
                      voice_idx: int | None) -> None:
    """Give a Monk skin whose gender the voice civ lacks the villager lines of
    its own gender.  The skin's gender is its Monk's own select sound; the
    voice civ's comes from the cache of vanilla civs."""
    if not skin_units or skin_units[0] is None or voice_idx is None:
        return
    skin_f = skin_units[0].selection_sound == _PRIESTESS_SELECT
    voice_f = voice_idx in _female_monk_civs(dat)
    if skin_f == voice_f:
        return
    src = dst_civ.units[_VILLAGER_BY_GENDER[skin_f]]
    for uid in _MONK_VOICE_UNITS:
        u = dst_civ.units[uid]
        if u is None:
            continue
        u.selection_sound          = src.selection_sound
        u.wwise_selection_sound_id = src.wwise_selection_sound_id
        if u.bird is not None and src.bird is not None:
            for f in ("attack_sound", "move_sound", "wwise_attack_sound_id",
                      "wwise_move_sound_id"):
                setattr(u.bird, f, getattr(src.bird, f))
    g = "female" if skin_f else "male"
    print(f"       Monk voice: {g} skin, {'female' if voice_f else 'male'} voice-civ "
          f"Monks — using the {g} villager lines")


def _copy_monk_skin(src_units: list, dst_civ) -> None:
    """Copy the three Monk-appearance units onto a civ.  `src_units` is
    monk_skin_units(): a vanilla civ's Monk trio, or a scenario Monk's.

    Runs after _copy_architecture, which sets a Monk matching the architecture
    set; this overrides it when the user picked a Monk skin explicitly.
    Same capture-before-overwrite rule as _copy_architecture.

    Copies the FULL visual set, not just the standing pose.  Diffing all 45
    pairs of the 10 skin representatives, exactly these fields differ in every
    pair — they are the Monk's visual identity:

        standing_graphic, dying_graphic, icon_id,
        dead_fish.walking_graphic, type_50.attack_graphic,
        bird.tasks[*].proceeding_graphic_id

    Copying only standing/dying (the old behaviour) produced a chimera: the Monk
    idled in the chosen skin but walked in the architecture set's skin and kept
    the wrong Monastery button icon, because _copy_architecture had already
    written the walking graphic and this pass overwrote only the standing one.
    Confirmed in-game 2026-09-04.

    Deliberately NOT copied: the sound fields (selection_sound, bird.move_sound,
    wwise_*) and unit 134's name/language_dll_* fields.  Those also vary between
    skin representatives, but they belong to the voice axis that
    assign_all_languages owns, and to naming — copying them here would fight it.
    """
    dst_units = dst_civ.units
    for i, src in zip(_MONK_SKIN_UNITS, src_units):
        dst = dst_units[i] if i < len(dst_units) else None
        if src is None or dst is None:
            continue
        copy_monk_look(src, dst)


def copy_monk_look(src, dst) -> None:
    """One unit of a Monk skin onto another (_copy_monk_skin's fields): a
    civ's Monk trio, or an added Monk tier and its relic carrier (#139)."""
    dst.standing_graphic = src.standing_graphic
    dst.dying_graphic    = src.dying_graphic
    dst.undead_graphic   = src.undead_graphic
    # Monastery training-panel button.  _copy_architecture deliberately does
    # not touch icon_id (it would repaint every mobile unit in the set); the
    # Monk is the one unit whose icon really is per-skin.
    dst.icon_id          = src.icon_id
    if src.dead_fish is not None and dst.dead_fish is not None:
        dst.dead_fish.walking_graphic = src.dead_fish.walking_graphic
    if src.type_50 is not None and dst.type_50 is not None:
        dst.type_50.attack_graphic = src.type_50.attack_graphic
    if src.bird is not None and dst.bird is not None:
        for st, dt in zip(src.bird.tasks, dst.bird.tasks):
            dt.proceeding_graphic_id = st.proceeding_graphic_id


# ── Unique unit appearance ────────────────────────────────────────────────────
# A UU can wear another unit's look — a hero's, a scenario unit's — keeping its
# own stats (2026-10-22, the user's design: KM dressed invented units as heroes;
# here the player picks stats and look separately).  The fields are what differs
# between same-kind units in a full diff (Knight/Lancelot, Archer/Einar,
# Militia/Wallace, Cavalry Archer/Genghis Khan), plus the selection box.  Not
# copied: sounds (the voice axis, assign_all_languages), the collision box,
# projectile and every stat — except a look from the other ranged kind (an
# archer dressed as a gunner fires a bullet, #159).
# Kind -> the kinds whose looks it may wear.  The ranged kinds share (#159, the
# user's call 2026-12-01: a Hand Cannoneer line may look like any ranged unit);
# the selection box below still keeps a foot archer off a horse.
# The Scout Cavalry is class 47, the only unit in it, and a rider like any
# cavalry: with no group of its own it could wear only its civ versions (#136).
_APPEARANCE_GROUPS = {6: (6,), 12: (12, 47), 47: (12, 47), 0: (0, 44, 36, 23), 44: (0, 44, 36, 23),
                      36: (0, 44, 36, 23), 23: (0, 44, 36, 23)}
APPEARANCE_KINDS = tuple(_APPEARANCE_GROUPS)   # infantry, cavalry (scouts too), archers, gunners, cav archers, mounted gunners
APPEARANCE_SIZE_SLACK = 0.05         # selection box: a Knight can't wear an elephant


# Units whose selection box understates their art, sized here as what they
# look like.  Lautaro (#187) rides a horse as big as a Knight's (his idle
# sprite 115x184 px to the Knight's 107x137) in a 0.3 box, the only cavalry
# unit narrower than 0.4, so no cavalry look fitted him.
_APPEARANCE_SIZE_AS = {2637: 0.4}


def _look_size(u) -> float:
    return _APPEARANCE_SIZE_AS.get(u.id, u.outline_size_x)


def appearance_ok(src, dst) -> bool:
    """May `dst` (a UU) wear `src`'s look?  A kind it may wear
    (_APPEARANCE_GROUPS: any ranged look on any ranged unit) and art of the
    same size, so it fits the hitbox it is drawn over.  Size is the selection
    box (outline): an elephant's collision radius is a horse's 0.25, but its
    box is 0.6 to a horse's 0.4.  `src` may be another civ's version of `dst`'s
    own unit (the Athenians' Hand Cannoneer, the Gastraphetoros), so a look is
    refused for being the same unit only when it is the same object."""
    return bool(src is not None and dst is not None and src is not dst
                and src.class_ in _APPEARANCE_GROUPS.get(dst.class_, ())
                and abs(_look_size(src) - _look_size(dst)) <= APPEARANCE_SIZE_SLACK + 1e-6
                and src.dead_fish is not None and src.type_50 is not None
                and src.dead_fish.walking_graphic >= 0 and src.type_50.attack_graphic >= 0)


# ── Building looks by age (#146) ─────────────────────────────────────────────
# A building is a different unit in each age: the shared age-up techs 101-103
# EC_UPGRADE it (Barracks 12 -> 498 -> 132 -> 20; the Town Center's back, main,
# centre, front and preview pieces each have their own chain).  The age units
# share footprint and obstruction; what differs is art, plus HP.  Each civ's
# copy of them carries its own art, so a civ keeps one age's look by giving the
# later ages' units that age's art, and its buildings still gain HP each age.
# Option -> the age whose look each age shows, Dark to Imperial.
from civ_schema import BUILDING_AGE_LOOKS, building_age_plan      # noqa: E402  (#146: presets and custom)
_AGE_UP_TECHS = (101, 102, 103)
_AGE_LOOK_FIELDS = ("standing_graphic", "dying_graphic", "undead_graphic", "icon_id", "dead_unit_id",
                    "damage_graphics")
_AGE_LOOK_BUILDING_FIELDS = ("snow_graphic_id", "foundation_terrain_id")


def building_age_chains(dat: DatFile) -> list[list[int]]:
    """Every building the age-ups change, as its unit in each age [Dark,
    Feudal, Castle, Imperial].  An age-up names the original unit (12 -> 132)
    or, for a few, the last age's (Port 2143 -> 2142); one it skips keeps the
    last age's unit (the Shipyard has no Feudal one)."""
    ups: dict[int, dict[int, int]] = {}
    for age, tid in enumerate(_AGE_UP_TECHS, start=2):
        for c in dat.effects[dat.techs[tid].effect_id].effect_commands:
            if c.type == 3:
                ups.setdefault(age, {})[int(c.a)] = int(c.b)
    targets = {b for m in ups.values() for b in m.values()}
    chains = []
    for base in sorted({a for m in ups.values() for a in m} - targets):
        chain = [base]
        for age in (2, 3, 4):
            m = ups.get(age, {})
            chain.append(m.get(base, m.get(chain[-1], chain[-1])))
        chains.append(chain)
    return chains


def _apply_building_age_looks(dat: DatFile, civ_index: int, option) -> int:
    """Give each age's building units the look of the age BUILDING_AGE_LOOKS
    names, on this civ's own units: art only (_AGE_LOOK_FIELDS), so HP still
    rises each age.  Read before written, so "Castle look from the Feudal Age"
    copies the Castle art as it was.  Returns the number of units changed."""
    plan = building_age_plan(option)
    if plan is None:
        return 0
    from copy import deepcopy
    units = dat.civs[civ_index].units
    look = {}
    for chain in building_age_chains(dat):
        for uid in chain:
            u = units[uid] if 0 <= uid < len(units) else None
            if u is not None and uid not in look:
                look[uid] = ({f: deepcopy(getattr(u, f)) for f in _AGE_LOOK_FIELDS},
                             {f: getattr(u.building, f) for f in _AGE_LOOK_BUILDING_FIELDS} if u.building else {})
    n = 0
    for chain in building_age_chains(dat):
        for age, uid in enumerate(chain):
            src = chain[plan[age] - 1]
            if src == uid or uid not in look or src not in look:
                continue
            u = units[uid]
            for f, v in look[src][0].items():
                setattr(u, f, deepcopy(v))
            if u.building:
                for f, v in look[src][1].items():
                    setattr(u.building, f, v)
            n += 1
    print(f"       Building looks: {option} ({n} age units)")
    return n


_BUILD_TASK_ACTIONS = (101, 106)          # build, repair (civ_overrides._BUILD_TASKS)


def copy_unit_look(src, dst, graphics=None, keep_projectile: bool = False) -> None:
    """Dress `dst` in `src`'s look (see APPEARANCE_KINDS's note).  With
    `graphics`, its attack delay stays the same in seconds: it is counted in
    frames of the attack animation, which the look replaces (#148).
    `keep_projectile`: it fires its own shot whatever the look (#200)."""
    from civ_overrides import attack_delay, write_attack_delay
    delay = attack_delay(dst, graphics)
    dst.standing_graphic = src.standing_graphic
    dst.dying_graphic    = src.dying_graphic
    dst.undead_graphic   = src.undead_graphic
    dst.icon_id          = src.icon_id
    dst.dead_unit_id     = src.dead_unit_id
    if src.id not in _APPEARANCE_SIZE_AS:     # a box that understates its art isn't passed on
        dst.outline_size_x, dst.outline_size_y, dst.outline_size_z = (
            src.outline_size_x, src.outline_size_y, src.outline_size_z)
    dst.dead_fish.walking_graphic = src.dead_fish.walking_graphic
    dst.dead_fish.running_graphic = src.dead_fish.running_graphic
    dst.type_50.attack_graphic    = src.type_50.attack_graphic
    dst.type_50.attack_graphic_2  = src.type_50.attack_graphic_2
    # Where an archer's arrow leaves the sprite: the bow is drawn elsewhere.
    dst.type_50.graphic_displacement = src.type_50.graphic_displacement
    # A bow fires arrows and a gun bullets: across the two ranged kinds the
    # missile goes with the look (#159; within one kind it stays the unit's own).
    # Unless the player keeps the unit's own (#200): an archer line dressed as the
    # Gastraphetoros, a gunpowder slot, took its gunpowder-slot bolt.
    if (not keep_projectile and (src.class_ in (44, 23)) != (dst.class_ in (44, 23))
            and src.class_ in _APPEARANCE_GROUPS[0]):
        dst.type_50.projectile_unit_id = src.type_50.projectile_unit_id
        if src.creatable is not None and dst.creatable is not None:
            dst.creatable.secondary_projectile_unit = src.creatable.secondary_projectile_unit
    if src.creatable is not None and dst.creatable is not None:
        dst.creatable.idle_attack_graphic = src.creatable.idle_attack_graphic
        # A second attack (the Fire Archer's volley at buildings is a charge
        # attack) plays creatable.special_graphic.  Left alone it kept the
        # UU's own art mid-look (QA 2026-10-23); a look with no special attack
        # of its own lends its normal one.
        if dst.creatable.special_graphic >= 0:
            dst.creatable.special_graphic = (src.creatable.special_graphic
                                             if src.creatable.special_graphic >= 0
                                             else src.type_50.attack_graphic)
    # A task's own body animation — the Champi and Serjeant build, the Warrior
    # Priest heals, Sun Ce converts — takes the look's for that task, or its
    # attack (walk, for moving and carrying) when the look has none (#204, the
    # user's call 2026-12-16: never another unit's body mid-action).  Body
    # animations face 16 ways; the overlays a task plays on top (a charge's
    # UnitLevelup, an aura's PowerupGlow, the Jian Swordsman's switch) face
    # one or none, and stay.
    if src.bird is not None and dst.bird is not None:
        def body(g):
            if g < 0:
                return False
            if graphics is None:                 # no graphics: the build tasks, as before
                return True
            return g < len(graphics) and graphics[g] is not None and graphics[g].angle_count > 1
        walk = src.dead_fish.walking_graphic
        fallback = {"moving_graphic_id": walk, "carrying_graphic_id": walk,
                    "proceeding_graphic_id": src.type_50.attack_graphic,
                    "working_graphic_id": src.type_50.attack_graphic}
        own: dict = {}
        for t in src.bird.tasks:
            for f in _TASK_ART:
                if body(getattr(t, f)):
                    own.setdefault((t.action_type, f), getattr(t, f))
        for t in dst.bird.tasks:
            if graphics is None and t.action_type not in _BUILD_TASK_ACTIONS:
                continue
            for f in _TASK_ART:
                if body(getattr(t, f)):
                    setattr(t, f, own.get((t.action_type, f), fallback[f]))
    if delay is not None:
        write_attack_delay(dst, graphics, delay)


def look_elite(dat: DatFile, src_id: int) -> int | None:
    """The Elite of a look, if the game has one: a unit the look upgrades to
    whose display name is "Elite <its name>" (Chu Ko Nu -> Elite Chu Ko Nu,
    Qizilbash Warrior -> Elite Qizilbash Warrior).  Heroes have none."""
    units = dat.civs[0].units
    name = _string_table().get(units[src_id].language_dll_name) if units[src_id] else None
    if not name:
        return None
    want = f"Elite {name}"
    for tech in dat.techs:
        if 0 <= tech.effect_id < len(dat.effects):
            for c in dat.effects[tech.effect_id].effect_commands:
                if c.type == EC_UPGRADE and int(c.a) == src_id and 0 <= c.b < len(units):
                    b = units[int(c.b)]
                    if b is not None and _string_table().get(b.language_dll_name) == want:
                        return int(c.b)
    return None


def _apply_uu_appearance(dat: DatFile, civ_index: int, civ_def: dict,
                         uu_ids: tuple[int, int], warnings: list, key: str = "unique_unit") -> None:
    uu = civ_def.get(key) if isinstance(civ_def.get(key), dict) else {}
    src_id = uu.get("appearance")
    if src_id is None:
        return
    template = dat.civs[0].units                 # Gaia: never a build target
    # One civ's version of the look (the tree pane's look picker, #159/#202).
    if uu.get("appearance_civ"):
        template = look_units(dat, uu["appearance_civ"]) or template
    src = template[src_id] if 0 <= src_id < len(template) else None
    units = dat.civs[civ_index].units
    # The Elite wears the look's own Elite when the game has one (the user's
    # call, QA 2026-10-23), so it changes at the upgrade as vanilla units do.
    elite_src_id = look_elite(dat, src_id) if src is not None else None
    for n, uid in enumerate(uu_ids):
        dst = units[uid] if 0 <= uid < len(units) else None
        if n == 1 and elite_src_id is not None and appearance_ok(template[elite_src_id], dst):
            copy_unit_look(template[elite_src_id], dst, dat.graphics, bool(uu.get("keep_projectile")))
            print(f"       UU appearance: {unit_label(dat, civ_index, uid)} wears {unit_label(dat, 0, elite_src_id)}")
            continue
        if not appearance_ok(src, dst):
            msg = (f"Unique unit appearance {unit_label(dat, 0, src_id)} doesn't fit "
                   f"{unit_label(dat, civ_index, uid)} (not the same kind and size) — kept its own look")
            print(f"       WARNING: {msg}")
            warnings.append(msg)
            continue
        copy_unit_look(src, dst, dat.graphics, bool(uu.get("keep_projectile")))
        print(f"       UU appearance: {unit_label(dat, civ_index, uid)} wears {unit_label(dat, 0, src_id)}")


# ── Main entry point ──────────────────────────────────────────────────────────

def apply_civ(dat: DatFile, civ_def: dict, target_slot: int | None = None) -> dict:
    """
    Apply a custom civ to dat.  Returns the civ's index.

    target_slot — if given, overwrite that civ slot (keeps total count stable).
                  If None, append a new slot (may fail if already at engine limit).

    civ_def follows the KM JSON schema:
        alias, architecture, wonder, castle, language,
        tree (units/buildings/techs arrays),
        bonuses, unique_unit (Phase 2 additions).
    """
    overwrite = target_slot is not None
    civ_index = target_slot if overwrite else len(dat.civs)

    if not overwrite and civ_index >= MAX_TOTAL_CIVS:
        raise ValueError(
            f"Cannot exceed {MAX_TOTAL_CIVS} total civs — "
            f"already at {civ_index}. Use --replace to overwrite a vanilla civ slot."
        )

    alias    = civ_def.get("alias", f"Custom Civ {civ_index}")
    warnings = []
    # Before anything is appended — the first civ of a build fixes the counts.
    _shipped_counts(dat)
    # Once per build: a game older than the catalog means a mod built now will
    # break when the game updates (the 2026-11-15 report: stale DAT, AI script
    # failure, a civ name showing "ERROR ... LocString").
    if not getattr(dat, "_ef_age_checked", False):
        dat._ef_age_checked = True
        _missing_cards = catalog_cards_missing(dat)
        if _missing_cards:
            _msg = (f"Your game files are older than Empire Forge's bonus list — "
                    f"{len(_missing_cards)} bonus cards need content your game doesn't have "
                    f"yet. Update Age of Empires II, then build again: a mod built from "
                    f"older game files breaks once the game updates (AI script failures, "
                    f"garbled civ names).")
            print(f"  WARNING: {_msg}")
            warnings.append(_msg)
    mode     = "Overwriting" if overwrite else "Appending"
    print(f"  [{civ_index}] {mode} civ: {alias!r}")

    # 0. When overwriting, neutralize existing civ-specific techs for this slot
    #    so they don't bleed into the new civ (ghost Castle buttons, old bonuses).
    # Detect KM vanilla UU index. Vanilla indices (0-38, 78-87) fully supported;
    # KM-custom indices (39-77, 88+) fall back to vanilla UU preserve.
    km_uu_index = get_km_uu_index(civ_def)
    km_uu_is_vanilla = km_uu_index is not None and km_uu_index in _KM_UU_TECHS
    km_uu_is_custom = km_uu_index is not None and km_uu_index in km_custom_uu.PRESETS

    # For nullification: don't preserve the original civ's UU techs when a
    # recognised vanilla/custom KM UU will be allocated later.
    suppress_preserve = km_uu_is_vanilla or km_uu_is_custom

    # Capture the original civ's UT tech IDs BEFORE nullification so the
    # CivTechTrees JSON patcher can find the vanilla Yeomen / Warwolf nodes
    # by Node ID and retarget them to our new tech IDs. The sids captured
    # here are no longer used for naming — UT name strings now live in a
    # fresh high-range (STR_UT_BASE), see _append_unique_tech_stubs.
    #
    # A button can hold a retired UT beside the current one (the Franks keep
    # Bearded Axe 83 with Ordonnance Companies 1496 on Castle 7; Saracens,
    # Italians, Slavs and Portuguese likewise), and the F2 tree names only the
    # current one — so every tech on the button is kept, and the patcher
    # retargets whichever node it finds (the first alone missed Ordonnance
    # Companies, left crossed out beside a custom UT, 2026-11-18).
    orig_castle_ut_tech_ids: list[int] = []
    orig_imp_ut_tech_ids:    list[int] = []
    if overwrite:
        for ti, tech in enumerate(dat.techs):
            if tech.civ == civ_index:
                for loc in (tech.research_locations or []):
                    if loc.location_id == BUILDING_CASTLE:
                        if loc.button_id == 7:
                            orig_castle_ut_tech_ids.append(ti)
                        elif loc.button_id == 8:
                            orig_imp_ut_tech_ids.append(ti)
    orig_castle_ut_tech_id = orig_castle_ut_tech_ids[0] if orig_castle_ut_tech_ids else None
    orig_imp_ut_tech_id = orig_imp_ut_tech_ids[0] if orig_imp_ut_tech_ids else None

    if overwrite:
        # When no UU is being set, preserve the vanilla UU make-avail techs,
        # their elite upgrade techs, AND any civ-specific prerequisite techs in
        # that chain (e.g. an effect-less gate tech that the elite upgrade requires).
        preserve_indices: set[int] = set()
        if not suppress_preserve:
            vanilla_uu_ids: set[int] = set()
            for i, t in enumerate(dat.techs):
                if t.civ != civ_index:
                    continue
                eid = t.effect_id
                if 0 <= eid < len(dat.effects):
                    for ec in dat.effects[eid].effect_commands:
                        if _is_enable(ec):
                            vanilla_uu_ids.add(ec.a)
                            preserve_indices.add(i)

            for i, t in enumerate(dat.techs):
                if t.civ != civ_index:
                    continue
                eid = t.effect_id
                if 0 <= eid < len(dat.effects):
                    cmds = dat.effects[eid].effect_commands
                    if any(ec.type == EC_UPGRADE and ec.a in vanilla_uu_ids
                           for ec in cmds):
                        preserve_indices.add(i)

            # Follow prerequisite chains: if a preserved tech requires another
            # civ-specific tech, preserve that one too (even if it has no effect).
            changed = True
            while changed:
                changed = False
                for i in list(preserve_indices):
                    for req_id in dat.techs[i].required_techs:
                        if req_id < 0 or req_id >= len(dat.techs):
                            continue
                        if dat.techs[req_id].civ == civ_index and req_id not in preserve_indices:
                            preserve_indices.add(req_id)
                            changed = True

        n_nullified = 0
        for i, t in enumerate(dat.techs):
            if t.civ != civ_index:
                continue
            if i in preserve_indices:
                continue
            if not hasattr(dat, "_ef_original_tech_civs"):
                dat._ef_original_tech_civs = {}
            dat._ef_original_tech_civs.setdefault(i, t.civ)   # see _shipped_tech_civ
            t.civ = 99  # civ 99 never exists → tech silently never fires
            # Also remove from all research location panels to prevent ghost buttons.
            # Kept as shipped for a copy of it (shipped_tech_copy): the Romans'
            # own Legionary, copied for a civ in the Romans' slot, came out
            # researchable nowhere (#180).
            dat.__dict__.setdefault("_ef_original_tech_locations", {}).setdefault(
                i, [loc.location_id for loc in (t.research_locations or [])])
            for loc in (t.research_locations or []):
                loc.location_id = -1
            n_nullified += 1
        print(f"       Nullified {n_nullified} existing civ={civ_index} techs")

    # 1. Clone from civ 1 (first playable vanilla civ — full standard unit set)
    # AS SHIPPED: when an earlier civ in this build took the Britons slot, its
    # edits must not become every later civ's starting point (_original_civs).
    new_civ = deepcopy(_original_civ(dat, 1))
    # Preserve the slot's vanilla DAT name ("British", "French", ...). The engine
    # appears to key civ-description lookup off this field, so renaming it to the
    # alias makes the picker fall back to the base game's vanilla description.
    # User-visible name is handled by the string override at 10271+i.
    if overwrite:
        new_civ.name = dat.civs[civ_index].name
    else:
        new_civ.name = alias
    # Architecture's representative civ, resolved up front so the castle and
    # wonder defaults below can fall back to it.
    arch_val = civ_def.get("architecture", 2)
    arch_src = (_ARCH_REP_CIVS[arch_val - 1]
                if isinstance(arch_val, int) and 1 <= arch_val <= len(_ARCH_REP_CIVS)
                else None)

    def _graphic_src(raw) -> int:
        """DAT civ index to copy a castle/wonder model from.

        An explicit pick is a 0-based KM civ index, so DAT civ = raw + 1.
        Unset (-1) follows the chosen architecture rather than doing nothing:
        apply_civ clones Britons, so "leave it alone" used to mean "European
        castle", which looks wrong on a Mesoamerican or South American town.
        """
        if isinstance(raw, int) and raw >= 0:
            return raw + 1
        return arch_src if arch_src is not None else 0

    # Castle graphic: copy units[82] from the chosen source civ.
    # Falls back to "castle_model" so raw civbuilder_v1 files (before _schema_to_draft) also work.
    castle_raw = civ_def.get("castle") if "castle" in civ_def else civ_def.get("castle_model", -1)
    castle_src = _graphic_src(castle_raw)
    if castle_src > 1 and castle_src < len(dat.civs):
        src_units = _original_civ(dat, castle_src).units
        castle_civ_name = _original_civ(dat, castle_src).name
        origin = "explicit" if isinstance(castle_raw, int) and castle_raw >= 0 else "architecture default"
        print(f"       Castle: copying from DAT civ {castle_src} ({castle_civ_name!r}) [{origin}]")
        if len(src_units) > 82 and src_units[82] is not None:
            new_civ.units[82] = deepcopy(src_units[82])
            _copy_rubble(src_units, new_civ.units, (82,))

    # Wonder graphic: copy units[276] from the chosen source civ.
    wonder_raw = civ_def.get("wonder") if "wonder" in civ_def else civ_def.get("wonder_model", -1)
    wonder_src = _graphic_src(wonder_raw)
    if wonder_src > 1 and wonder_src < len(dat.civs):
        src_units = _original_civ(dat, wonder_src).units
        origin = "explicit" if isinstance(wonder_raw, int) and wonder_raw >= 0 else "architecture default"
        print(f"       Wonder: copying from DAT civ {wonder_src} "
              f"({_original_civ(dat, wonder_src).name!r}) [{origin}]")
        if len(src_units) > 276 and src_units[276] is not None:
            new_civ.units[276] = deepcopy(src_units[276])
            _copy_rubble(src_units, new_civ.units, (276,))

    # Graphic sources are the vanilla civs as shipped (_original_civ), captured
    # BEFORE this slot is overwritten below — "replace Byzantines and choose
    # Mediterranean" must not copy the half-built replacement onto itself, and
    # "Western European" must not copy whatever civ took the Britons slot
    # earlier in this build.
    arch_src_civ = (_original_civ(dat, arch_src)
                    if arch_src is not None and arch_src < len(dat.civs) else None)

    monk_src = civ_def.get("monk_skin", -1)
    monk_src_units = monk_skin_units(dat, monk_src)
    if monk_src not in (-1, None) and monk_src_units is None:
        print(f"       WARNING: Monk skin {monk_src} isn't in this game — the architecture's Monk instead")
    monastery_src = civ_def.get("monastery_skin_building", -1)
    monastery_src_civ = (_original_civ(dat, monastery_src)
                         if isinstance(monastery_src, int) and 0 < monastery_src < len(dat.civs)
                         else None)
    # Read the vanilla Monk genders before this slot is overwritten (cached).
    _female_monk_civs(dat)
    _voice_idx = int(civ_def.get("language", 0) or 0) + 1

    if overwrite:
        _original_civs(dat).setdefault(civ_index, dat.civs[civ_index])   # first replacement keeps vanilla
        dat.civs[civ_index] = new_civ
    else:
        dat.civs.append(new_civ)

    # Architecture: copy building graphics from the representative vanilla civ.
    # KM architecture value is 1-based into _ARCH_REP_CIVS; default 2 = Britons
    # (Western European), matching the deepcopy base above.
    if arch_src_civ is not None:
        _copy_architecture(arch_src_civ, dat.civs[civ_index])
        print(f"       Architecture: style {arch_val} (from DAT civ {arch_src})")

    # Waypoint flag: resource 73, "Waypoint Sprite Graphic ID" — every civ has
    # its own, and a custom civ inherited the Britons' from the template (#87).
    # Chosen, or the architecture's civ's, as the Monk defaults.
    _flag_src = civ_def.get("waypoint_flag")
    _flag_civ = (_original_civ(dat, _flag_src) if isinstance(_flag_src, int) and 0 < _flag_src < len(dat.civs)
                 else arch_src_civ)
    if _flag_civ is not None and len(_flag_civ.resources) > 73 and _flag_civ.resources[73] > 0:
        dat.civs[civ_index].resources[73] = _flag_civ.resources[73]
        print(f"       Waypoint flag: {_flag_civ.name!r}'s ({int(_flag_civ.resources[73])})")

    # Monk skin: independent of architecture (see MONK_SKIN_OPTIONS).  Unset
    # falls back to the architecture's own Monk, which is the coherent default.
    # That fallback still goes through _copy_monk_skin rather than relying on
    # _copy_architecture alone, because the Monastery button icon is the one
    # per-skin field the architecture pass deliberately leaves alone.
    _monk_from = (monk_src_units if monk_src_units is not None
                  else monk_skin_units(dat, arch_src) if arch_src_civ is not None else None)
    if _monk_from is not None:
        _copy_monk_skin(_monk_from, dat.civs[civ_index])
        if monk_src_units is not None:
            print(f"       Monk skin: {monk_src} ({_monk_from[0].name!r})")
        else:
            print(f"       Monk skin: architecture default ({arch_src_civ.name!r})")
        _match_monk_voice(dat, dat.civs[civ_index], _monk_from, _voice_idx)

    # Trade Cart, King, Villager (#157): one civ's look, picked; unset is the
    # architecture's, which _copy_architecture already gave.
    for _axis, _spec in UNIT_SKIN_AXES.items():
        _src = civ_def.get(_axis)
        if not isinstance(_src, int) or _src < 0:
            continue
        if not 0 < _src < len(dat.civs):
            print(f"       WARNING: {_spec['label']} look {_src} isn't in this game — the architecture's instead")
            continue
        _n = copy_skin_axis(_original_civ(dat, _src), dat.civs[civ_index], _axis)
        print(f"       {_spec['label']} look: {_original_civ(dat, _src).name!r}'s ({_n} units)")

    # Monastery: independent of architecture too (MONASTERY_SKIN_OPTIONS).
    _monastery_from = monastery_src_civ if monastery_src_civ is not None else arch_src_civ
    if _monastery_from is not None:
        _copy_monastery_skin(_monastery_from, dat.civs[civ_index])
        if monastery_src_civ is not None:
            print(f"       Monastery: from DAT civ {monastery_src} ({monastery_src_civ.name!r})")
    if monastery_src in SCENARIO_MONASTERY_SKINS:
        if _copy_scenario_monastery_skin(dat, monastery_src, dat.civs[civ_index]):
            print(f"       Monastery: the scenario editor's {unit_label(dat, 0, monastery_src)}")
        else:
            print(f"       WARNING: Monastery look {monastery_src} isn't in this game — the architecture's instead")

    # Buildings that keep one age's look (#146), after every other building art.
    _apply_building_age_looks(dat, civ_index, civ_def.get("building_ages"))

    # Starting scout: the deepcopy base (civ 1) starts with a Scout Cavalry, so
    # leaving this unset keeps vanilla behaviour.
    scout_val = civ_def.get("starting_scout")
    if scout_val in STARTING_SCOUT_UNITS or starting_scout_ok(dat, scout_val):
        # Any land unit, owned or not (#134): the engine spawns it.
        dat.civs[civ_index].resources[STARTING_SCOUT_RESOURCE] = float(scout_val)
        print(f"       Starting scout: {unit_label(dat, civ_index, scout_val)}")
    elif scout_val is not None:
        print(f"       WARNING: unknown starting_scout {scout_val!r} — keeping Scout Cavalry")

    # Snapshot the unit count before we append UU slots so _apply_tree_wiring
    # can skip our custom units (they're managed by the elite upgrade tech, not tree[]).
    base_unit_count = len(dat.civs[0].units)

    # 2. A vanilla KM UU reuse (km_uu_is_vanilla, e.g. bonuses[1]=[0] →
    #    Longbowman) or a from-scratch KM-custom UU (km_uu_is_custom) is handled
    #    later by _apply_km_uu / km_custom_uu.append_km_custom_uu, which print
    #    their own accurate line. Anything else means no UU is being set at all.
    #
    # These two MUST be initialised unconditionally: only the KM UU branches
    # assign them, but the UT substitution blocks and the result dict read them
    # on every path, so a civ with no unique unit at all would raise
    # UnboundLocalError. Every saved civ in the corpus has a UU, so no test
    # covers it — see tests/test_no_uu_civ.py.
    uu_id, elite_uu_id = -1, -1
    if not (km_uu_is_vanilla or km_uu_is_custom):
        print("       UU: none selected")

    # 4. Castle UT and Imperial UT.
    castle_ut_entries   = get_ut_entries(civ_def, "castle_ut")
    imperial_ut_entries = get_ut_entries(civ_def, "imperial_ut")
    # A Custom UT made only of library cards (#75) has no catalog entries but
    # still needs its tech; _apply_placed_cards fills it in at step 7a.
    # card_homes, not the raw lists: a UT whose only card is a duplicate or a
    # refused card would otherwise get a tech with nothing in it.
    _homes = card_homes(civ_def)
    castle_ut_has_cards   = bool(_homes["castle_ut"])
    imperial_ut_has_cards = bool(_homes["imperial_ut"])
    _ut_pool_base      = UT_POOL_OFFSET      + civ_index * UT_POOL_SLOTS_PER_CIV
    _ut_help_pool_base = UT_HELP_POOL_OFFSET + civ_index * UT_HELP_SLOTS_PER_CIV
    castle_ut_sid      = _campaign_sid(_ut_pool_base + 0)
    imp_ut_sid         = _campaign_sid(_ut_pool_base + 1)
    # desc_sid = name_sid (not name+100000 — the 170000s range is live lobby UI).
    castle_ut_desc_sid = castle_ut_sid
    imp_ut_desc_sid    = imp_ut_sid
    # help_sid from UT_HELP_POOL_OFFSET (60000s, safe existing vanilla IDs).
    castle_ut_help_sid = _campaign_sid(_ut_help_pool_base + 0)
    imp_ut_help_sid    = _campaign_sid(_ut_help_pool_base + 1)
    castle_ut_tech_id: int | None = None
    imp_ut_tech_id:    int | None = None
    castle_ut_pending_uu_subs: list = []
    imp_ut_pending_uu_subs:    list = []
    castle_ut_pending_base_uu_subs: list = []
    imp_ut_pending_base_uu_subs:    list = []
    if castle_ut_entries or imperial_ut_entries or castle_ut_has_cards or imperial_ut_has_cards:
        (castle_ut_sid, imp_ut_sid, castle_ut_tech_id, imp_ut_tech_id,
         castle_ut_desc_sid, imp_ut_desc_sid,
         castle_ut_help_sid, imp_ut_help_sid,
         castle_ut_pending_uu_subs, imp_ut_pending_uu_subs,
         castle_ut_pending_base_uu_subs, imp_ut_pending_base_uu_subs,
         _ut_warnings) = (
            _append_unique_tech_stubs(
                dat, civ_index, alias,
                castle_ut_entries, imperial_ut_entries,
                castle_ut_has_cards, imperial_ut_has_cards)
        )
        warnings.extend(_ut_warnings)

    # 5. Team bonus and tech tree effects.
    # tech_tree_id and team_bonus_id are EFFECT indices (not tech indices).
    # Vanilla civs point these directly at entries in dat.effects.
    tb_eff_id = _append_effect(dat, Effect(name=f"{alias} Team Bonus", effect_commands=[]))
    tt_eff_id = _append_effect(dat, Effect(name=f"{alias} Tech Tree",  effect_commands=[]))

    new_civ.team_bonus_id = tb_eff_id
    new_civ.tech_tree_id  = tt_eff_id

    # 6. Apply tech tree wiring: set unit.enabled based on tree[0]/tree[1].
    if "tree" in civ_def:
        _apply_tree_wiring(dat, civ_index, civ_def, base_unit_count)

    # 6b. KM vanilla UU: allocate make-avail + elite techs AFTER tree wiring so
    #     the freshly-appended techs aren't in all_disableable and won't be disabled.
    km_uu_make_avail_tech_id: int = -1
    km_uu_elite_tech_id:      int = -1
    km_uu_custom_unit_strings: list[dict] = []
    km_uu_extra_tech_strings: list[dict] = []
    # Krepost-presence signal applies to both vanilla and custom KM UU paths:
    # bonus 93 ("Can build Krepost") maps to tech 695, which is deepcopied
    # per-civ by _apply_bonuses below.  tree[1] membership is a secondary
    # signal.  Computed here so both km_uu_is_vanilla and km_uu_is_custom can
    # use it (previously only the custom path checked).
    has_krepost_bonus = any(
        isinstance(e, (list, tuple)) and e and int(e[0]) == 93
        for e in get_civ_bonuses(civ_def)
    )
    has_krepost_tree = 1251 in _tree_building_ids(civ_def)
    has_krepost = has_krepost_bonus or has_krepost_tree
    if km_uu_is_vanilla:
        km_uu_make_avail_tech_id, km_uu_elite_tech_id = _apply_km_uu(dat, civ_index, km_uu_index)
        # Extract the actual elite UNIT id (not just the tech id) from the
        # elite-upgrade tech's own EC_UPGRADE command (a=base, b=elite) — the
        # standard vanilla elite-upgrade convention — so deferred UU
        # substitutions (see UU_SUBSTITUTION_TYPES) can use this civ's real
        # elite UU rather than the catalog source civ's hardcoded one.
        _restore_elite_upgrade_location(dat, km_uu_elite_tech_id, civ_index)
        _pair = _uu_unit_pair(dat, km_uu_make_avail_tech_id, km_uu_elite_tech_id)
        if _pair[0] >= 0:
            uu_id, elite_uu_id = _pair
        if has_krepost and uu_id >= 0:
            # Vanilla KM UU units only have Castle in their train_locations.
            # Add a Krepost slot to this civ's own unit copy so the UU trains
            # there when the civ has bonus 93.
            for uid in (uu_id, elite_uu_id):
                if uid < 0 or uid >= len(dat.civs[civ_index].units):
                    continue
                u = dat.civs[civ_index].units[uid]
                cre = getattr(u, 'creatable', None)
                if cre is None:
                    continue
                tls = getattr(cre, 'train_locations', [])
                if tls and not any(tl.unit_id == km_custom_uu.BUILDING_KREPOST for tl in tls):
                    krepost_tl = deepcopy(tls[0])
                    krepost_tl.unit_id = km_custom_uu.BUILDING_KREPOST
                    cre.train_locations.append(krepost_tl)
            print(f"       KM UU {km_uu_index} (vanilla): added Krepost train location to units {uu_id}, {elite_uu_id}")
        if km_uu_index in _CHRONICLES_UU_CARDS:
            # The Chronicles string table may not load in a normal match, so the
            # unit, its alternate forms and its elite upgrade get our own
            # strings — exactly what the unlock card does.
            _ma, _el = _KM_UU_TECHS[km_uu_index]
            _name_chronicles_units(
                dat, civ_index, _UNLOCK_UNIT_BONUSES[_CHRONICLES_UU_CARDS[km_uu_index]],
                {_ma: km_uu_make_avail_tech_id, _el: km_uu_elite_tech_id},
                km_uu_extra_tech_strings, km_uu_custom_unit_strings)
        _own_renamed_uu_strings(dat, civ_index, civ_def, uu_id, elite_uu_id, km_uu_elite_tech_id)
    elif km_uu_is_custom:
        # Pool-based allocation (see CAMPAIGN_STRING_POOL docstring) for the
        # two "name" ids; desc/help ids are DERIVED via _help_sid (name+
        # 100000) — the vanilla engine convention the Castle hover tooltip
        # actually keys off, not an independent pool slot (confirmed live —
        # see _help_sid's docstring for how this was tracked down).
        uu_name_sid    = _km_uu_sid(civ_index, 0)
        elite_name_sid = _km_uu_sid(civ_index, 1)
        uu_desc_sid    = _help_sid(uu_name_sid)
        elite_desc_sid = _help_sid(elite_name_sid)
        result = km_custom_uu.append_km_custom_uu(
            dat, civ_index, km_uu_index, uu_name_sid, uu_desc_sid,
            elite_name_sid, elite_desc_sid, has_krepost=has_krepost)
        uu_unit_id, elite_unit_id, km_uu_make_avail_tech_id, km_uu_elite_tech_id = result
        uu_id       = uu_unit_id
        elite_uu_id = elite_unit_id
        preset_name = km_custom_uu.PRESETS[km_uu_index]["name"]
        # Use wizard's custom name/description if provided, else fall back to preset.
        _uu_custom_name = ((civ_def.get("unique_unit") or {}).get("name") or "").strip()
        _uu_custom_desc = ((civ_def.get("unique_unit") or {}).get("description") or "").strip()
        uu_display_name    = _uu_custom_name or preset_name
        elite_display_name = f"Elite {uu_display_name}"
        # No separate extra_tech_strings entry for the elite tech — it
        # reuses elite_name_sid/elite_desc_sid directly (same ids as the
        # elite unit's own strings below), so writing the unit strings
        # already covers the tech's button text too.
        _trainable_extra = "Trainable at Castle and Krepost." if has_krepost else "Trainable at Castle."
        uu_obj    = dat.civs[civ_index].units[uu_unit_id]
        elite_obj = dat.civs[civ_index].units[elite_unit_id]
        # "regen" carries everything needed to re-render these two strings from
        # the unit as it stands later on.  Both texts quote the unit's cost and
        # stats, but _apply_uu_overrides does not run until apply_civ has
        # returned — so rendering once here published the PRESET cost and left
        # the user's overridden cost showing nowhere (issue #34).
        # civ_overrides._refresh_uu_tooltips re-renders them after the overrides
        # land; the values below are the correct fallback if it never runs.
        _regen = {"extra": _trainable_extra, "tag": f"{alias} unique unit",
                  "desc": _uu_custom_desc}
        km_uu_custom_unit_strings = [
            {"sid": uu_name_sid, "name": uu_display_name, "desc_sid": uu_desc_sid,
             "unit_id": uu_unit_id, "regen": _regen,
             "help_text": format_unit_tooltip_help(uu_obj, uu_display_name, extra=_trainable_extra),
             "ext_sid": _extended_tooltip_sid(uu_name_sid),
             "ext_text": format_unit_extended_tooltip(uu_obj, uu_display_name,
                                                      tag=f"{alias} unique unit",
                                                      desc=_uu_custom_desc)},
            {"sid": elite_name_sid, "name": elite_display_name, "desc_sid": elite_desc_sid,
             "unit_id": elite_unit_id, "regen": _regen,
             "help_text": format_unit_tooltip_help(elite_obj, elite_display_name, extra=_trainable_extra),
             "ext_sid": _extended_tooltip_sid(elite_name_sid),
             "ext_text": format_unit_extended_tooltip(elite_obj, elite_display_name,
                                                      tag=f"{alias} unique unit",
                                                      desc=_uu_custom_desc)},
        ]
        print(f"       KM-custom UU index {km_uu_index} ({preset_name}): "
              f"make-avail tech {km_uu_make_avail_tech_id}, elite tech {km_uu_elite_tech_id}"
              + (", Krepost-trainable" if has_krepost else ""))
    elif km_uu_index is not None:
        msg = (f"KM UU index {km_uu_index} is a KM-custom unit "
               f"— not supported in standalone builder; vanilla UU preserved")
        print(f"       WARNING: {msg}")
        warnings.append(msg)

    # 6b'. The second unique unit, before the UT substitutions below so a
    #      tech naming "the unique unit" reaches both (the user, 2026-11-13).
    second_uu = _apply_second_uu(dat, civ_index, civ_def, has_krepost, warnings)
    uu2_ids = (second_uu["unit_id"], second_uu["elite_id"]) if second_uu else ()

    # 6b''. The tree page's "+ Add Unit" lines — before the cards, so class and
    #      "Trained at" cards reach the new units, and before the substitutions,
    #      because a line built at the Castle IS the second unique unit (the
    #      user, 2026-11-14): Anarchy and unique-unit cards reach every tier.
    import added_lines
    # "Also train at" on the tree's own lines first, so an upgrade added
    # after one of them trains wherever its unit does.
    _also = added_lines.apply_also_train_at(dat, civ_index, civ_def, warnings)
    _added = added_lines.apply_added_lines(dat, civ_index, civ_def, warnings)
    uu2_line = next((ln["units"] for ln in _added if ln["building"] == 82
                     and ln.get("from") is None and ln.get("replaces") is None), ())
    if uu2_line and not second_uu:
        uu2_ids = tuple(uu2_line)
    # Which second-UU unit takes what "the unique unit" names: the base tiers,
    # and the top one as "the Elite".
    uu2_base = uu2_ids[:-1] or uu2_ids
    uu2_elite = uu2_ids[-1:]
    _castle_twins(dat, civ_index, civ_def, (uu_id, elite_uu_id, *uu2_ids), has_krepost)
    # 2.8.0: the Harbor in the Dock's place, the Donjon on the Watch Tower's
    # button, and the unique units at the Donjon in the Feudal Age if picked.
    _apply_harbor(dat, civ_index, civ_def)
    _donjon_tower_button(dat, civ_index, civ_def)
    _donjon_uu_feudal(dat, civ_index, civ_def, [
        (km_uu_make_avail_tech_id, uu_id),
        *([(second_uu["make_avail"], second_uu["unit_id"])] if second_uu else [])])

    # 6c. Patch deferred UU-substitution effect commands (see
    #     UU_SUBSTITUTION_TYPES / _build_ut_effect_cmds) now that this civ's
    #     own elite UU id is fully resolved across all 3 possible paths above.

    # (button, hot_key_id) the UU takes in each target building.
    # Verified against vanilla units: Huskarl → Barracks 16748, Tarkan → Stable 16741.
    # Archery Range 4 is the Hand Cannoneer's, so Ambuscade uses 10 (G), empty
    # for every civ; 16176 is grid position 10's hotkey (see _grid_hotkeys).
    _ANARCHY_SLOTS: dict[int, tuple[int, int]] = {
        12:  (4, 16748),    # Barracks btn4 (R)
        101: (4, 16741),    # Stable btn4 (R)
        87:  (10, 16176),   # Archery Range btn10 (G)
    }

    def _ensure_anarchy_train_slot(uid: int, target_building: int = 12) -> None:
        """Add a (-1, button) train_location to the civ's unit copy so the unit
        appears at its _ANARCHY_SLOTS button at whatever building attribute 42
        points to after Anarchy/Marauders/Ambuscade fires.  Without this slot
        the engine falls back to button 1, overwriting the militia/cavalry line
        button.  target_building is the EC_SET c=42 d value (e.g. 12=Barracks,
        101=Stable, 87=Archery Range)."""
        if uid < 0 or uid >= len(dat.civs[civ_index].units):
            return
        u = dat.civs[civ_index].units[uid]
        cre = getattr(u, 'creatable', None)
        if cre is None:
            return
        tls = getattr(cre, 'train_locations', [])
        if not tls or any(tl.unit_id == -1 for tl in tls):
            return  # already has dynamic slot or no train_locations
        button, hot_key = _ANARCHY_SLOTS.get(target_building, (4, 16748))
        dyn = deepcopy(tls[0])
        dyn.unit_id    = -1
        dyn.button_id  = button
        dyn.hot_key_id = hot_key
        # Insert at index 1 so the -1 placeholder sits right after the Castle
        # slot (matching Huskarl/Tarkan's vanilla layout). EC_SET c=42 only
        # activates index-1 for the dynamic mechanism; index 2+ is ignored.
        cre.train_locations.insert(1, dyn)

    mercenary_slot_ready = False
    for pending in (castle_ut_pending_uu_subs, imp_ut_pending_uu_subs):
        for eff_id, ec in pending:
            if elite_uu_id < 0:
                continue
            if ec.type == 12:
                # Castle-btn4 "free train" mechanic needs the dedicated
                # _MERCENARY_UU_SLOT clone, not the civ's real elite UU
                # directly (see _setup_mercenary_uu_unit's docstring).
                if not mercenary_slot_ready:
                    _setup_mercenary_uu_unit(dat, civ_index, elite_uu_id)
                    mercenary_slot_ready = True
                ec.a = _MERCENARY_UU_SLOT
            else:
                ec.a = elite_uu_id
            if ec.type == EC_SET and int(ec.c) == 42:
                _ensure_anarchy_train_slot(elite_uu_id, int(ec.d))
            if not _already_targets(dat.effects[eff_id], ec):
                dat.effects[eff_id].effect_commands.append(ec)
            if uu2_ids and ec.type == 12:
                msg = ("The free Elite unique units at the Castle (Mercenaries) are the first "
                       "unique unit's: the second has no free-unit slot of its own.")
                if msg not in warnings:
                    warnings.append(msg)
            elif uu2_ids:
                for uid2 in uu2_elite:
                    ec2 = deepcopy(ec)
                    ec2.a = uid2
                    if ec2.type == EC_SET and int(ec2.c) == 42:
                        _ensure_anarchy_train_slot(uid2, int(ec2.d))
                    if not _already_targets(dat.effects[eff_id], ec2):
                        dat.effects[eff_id].effect_commands.append(ec2)
    if (castle_ut_pending_uu_subs or imp_ut_pending_uu_subs) and elite_uu_id < 0:
        msg = ("Castle/Imperial UT references this civ's own elite unique "
               "unit, but this civ has no UU defined — effect left as a no-op.")
        print(f"       WARNING: {msg}")
        warnings.append(msg)

    # Patch deferred base-UU substitution commands (e.g. Anarchy / Marauders UT
    # which redirect the base UU's training building to Barracks or Stable).
    for pending in (castle_ut_pending_base_uu_subs, imp_ut_pending_base_uu_subs):
        for eff_id, ec in pending:
            if uu_id < 0:
                continue
            ec.a = uu_id
            if ec.type == EC_SET and int(ec.c) == 42:
                _ensure_anarchy_train_slot(uu_id, int(ec.d))
            if not _already_targets(dat.effects[eff_id], ec):
                dat.effects[eff_id].effect_commands.append(ec)
            for uid2 in uu2_base:
                ec2 = deepcopy(ec)
                ec2.a = uid2
                if ec2.type == EC_SET and int(ec2.c) == 42:
                    _ensure_anarchy_train_slot(uid2, int(ec2.d))
                if not _already_targets(dat.effects[eff_id], ec2):
                    dat.effects[eff_id].effect_commands.append(ec2)
    if (castle_ut_pending_base_uu_subs or imp_ut_pending_base_uu_subs) and uu_id < 0:
        msg = ("Castle/Imperial UT references this civ's own base unique "
               "unit (e.g. Anarchy train-at-Barracks), but this civ has no "
               "UU defined — effect left as a no-op.")
        print(f"       WARNING: {msg}")
        warnings.append(msg)

    _apply_uu_appearance(dat, civ_index, civ_def,
                         tuple(u for u in (uu_id, elite_uu_id) if u is not None and u >= 0), warnings)
    if second_uu:
        _apply_uu_appearance(dat, civ_index, civ_def, uu2_ids, warnings, key="second_uu")

    # 7. Apply bonuses from catalog.
    bonus_results: dict = {"applied": 0, "skipped": [], "team_applied": 0, "team_total": 0,
                           "extra_tech_strings": [], "extra_unit_strings": []}
    if "bonuses" in civ_def:
        bonus_results = _apply_bonuses(dat, civ_index, civ_def, tb_eff_id)
        bonus_results.setdefault("extra_unit_strings", [])
        # The added lines were built first, against the game's unlock techs.
        if added_lines.relink_card_techs(dat, civ_index):
            print("       Added lines: requirements moved to this civ's unlock copies")
        # Bonus-allocated elite upgrade techs (e.g. Elite Caravel from bonus 69)
        # also have their research_location wiped by step 0; restore them now.
        for _clone_tid in bonus_results.get("bonus_tech_map", {}).values():
            _restore_elite_upgrade_location(dat, _clone_tid, civ_index)
        _retarget_relic_attack_to_uu(dat, civ_index, bonus_results.get("bonus_tech_map", {}),
                                     uu_id, elite_uu_id, uu2_ids)
    bonus_results["extra_unit_strings"].extend(km_uu_custom_unit_strings)
    if second_uu:
        bonus_results["extra_unit_strings"].extend(second_uu["strings"])
    bonus_results.setdefault("extra_tech_strings", []).extend(km_uu_extra_tech_strings)
    for _line in _added:
        bonus_results["extra_unit_strings"].extend(_line["strings"][0])
        bonus_results["extra_tech_strings"].extend(_line["strings"][1])

    # 6b. Tree units whose unlock techs are locked to another civ in THIS DAT.
    #     A tree node only opts in (type=8), which can't reach a civ-gated tech
    #     (quirk 9), so the techs are copied to the civ — what the retired card
    #     did.  The Longship's are open to every civ since Viking Sagas, so on
    #     current game data this does nothing; before it they were Vikings-only.
    _tree_now = _tree_unit_ids(civ_def)
    for _uid, _techs in _CIV_LOCKED_TREE_UNITS.items():
        if _uid not in _tree_now or not any(dat.techs[t].civ not in (-1, civ_index) for t in _techs):
            continue
        _seen_locked: dict[int, int] = {}
        for _t in _techs:
            _copy = _allocate_tech(dat, _t, civ_index, _seen_locked)
            if _copy >= 0:
                _restore_elite_upgrade_location(dat, _copy, civ_index)
        print(f"       Tree unit {_uid}: unlock techs {list(_techs)} are another civ's "
              f"in this game version — copied to this civ")

    # 7a. Player-composed bonus cards — one auto-fire tech each — and the
    #     library cards picked as team bonuses or into a Custom UT.
    bonus_results["custom_applied"] = _apply_custom_bonuses(
        dat, civ_index, civ_def, warnings, (uu_id, elite_uu_id, *uu2_ids),
        (castle_ut_tech_id, imp_ut_tech_id), bonus_results.setdefault("custom_labels", {}))
    bonus_results["placed_cards"] = _apply_placed_cards(
        dat, civ_index, civ_def, warnings, (uu_id, elite_uu_id, *uu2_ids),
        (castle_ut_tech_id, imp_ut_tech_id), tb_eff_id, _EFFECT_COMMAND_SOFT_LIMIT)

    # 7a'. The Imperial Scorpion is our unit, so no tech names it: give it
    #      everything aimed at the Heavy Scorpion (#92).  After every bonus,
    #      UT and card, so their copies of vanilla techs are covered too.
    if any(c.type == EC_UPGRADE and int(c.b) == _IMP_SCORPION
           for t in dat.techs if t.civ == civ_index and t.effect_id >= 0
           for c in dat.effects[t.effect_id].effect_commands):
        _n_imp = _extend_to_imperial_scorpion(dat)
        if _n_imp:
            print(f"       Imperial Scorpion: {_n_imp} Heavy Scorpion commands extended to it")

    # 7a''. An attack bonus only lands on a class the unit already has (#243).
    _n_cls = _add_missing_attack_classes(dat, civ_index, tb_eff_id)
    _villager_armour_class(dat)
    if _n_cls:
        print(f"       Attack classes: {_n_cls} missing entries added at 0")

    # 8. Language audio is handled in a single batch call to assign_all_languages()
    #    after all civs are processed — see app.py / build_all.py.
    lang_val = civ_def.get("language", 0)

    # 7b. Lock every global opt-in tech this civ never claimed.  After bonuses,
    #     so bonus-added type=8 opt-ins are already visible and stay exempt.
    _n_locked = _lock_unclaimed_optin_techs(dat, civ_index, civ_def)
    # 7b'. Added lines join their role's line for effects too: whatever names
    #      the Spearman line by id (cards, UTs, Supplies...) reaches them.
    if _added:
        _n_member = added_lines.extend_line_membership(dat, civ_index, _added)
        if _n_member:
            print(f"       Added lines: {_n_member} command(s) copied from their AI lines' targets")
    if _also and (_n_monk := added_lines.also_as_monk(dat, civ_index, _also, _added)):
        print(f"       Also trained at the Monastery: {_n_monk} Monk command(s) copied")
    if _n_locked:
        print(f"       Opt-in lockdown: {_n_locked} unclaimed regional techs disabled")

    # 7c. Two lines on one training button: keep one, move the rest to page 2.
    #     Last, so every unit the tree and bonuses enabled is already in place.
    _place_hero(dat, civ_index, civ_def)
    button_layout = _resolve_button_collisions(
        dat, civ_index, civ_def,
        frozenset(u for u in (uu_id, elite_uu_id, *uu2_ids) if u is not None and u >= 0)
        | _replacement_units(civ_def))
    for _entry in button_layout:
        if _entry["to"] is None:
            # A player-visible warning, not just a log line: the unit silently
            # vanishing from the building is exactly what pages exist to prevent.
            _msg = (f"{unit_labels(dat, civ_index, _entry['units'])} can't be trained: "
                    f"both pages of the {unit_label(dat, civ_index, _entry['building'])} "
                    f"are full. Drop another unit trained there to make room.")
            print(f"  WARNING: {_msg}")
            warnings.append(_msg)

    # 7d. A Custom UT merges several catalog effects into one, and stacking
    #     multipliers grows it further (a packed attack multiply at x10 needs
    #     three commands).  Spill the overflow into hidden techs that fire once
    #     the UT is researched, so the next guard has nothing to say about it.
    for _ut_tid in (castle_ut_tech_id, imp_ut_tech_id):
        _parts = _split_oversized_ut(dat, civ_index, _ut_tid)
        if _parts > 1:
            print(f"       {dat.techs[_ut_tid].name}: split across {_parts} techs")

    # Guard: ANY effect exceeding ~189 commands crashes the game at startup.
    # Two of ours accumulate without bound — the tech tree effect (a command per
    # unticked node) and the team bonus effect (every picked team bonus merged
    # into one) — so both are checked against the same soft limit.
    _tt_cmd_count = len(dat.effects[tt_eff_id].effect_commands)
    if _tt_cmd_count > _EFFECT_COMMAND_SOFT_LIMIT:
        # Surfaced to the user, not just the console: the tree sweep now emits a
        # command per unticked node, so a heavily-pruned civ can reach the cap,
        # and the failure mode is a startup crash with no clue attached.
        _msg = (f"Tech tree effect has {_tt_cmd_count} commands "
                f"(soft limit {_EFFECT_COMMAND_SOFT_LIMIT}, engine limit ~189). "
                f"The game may crash at startup — re-enable some tech tree nodes "
                f"or drop a bonus.")
        print(f"  WARNING: {_msg}")
        warnings.append(_msg)

    # Same guard for the TEAM BONUS effect.  Every picked team bonus is merged
    # into this one effect, so a civ with many of them overruns the same ceiling
    # — and the failure mode is identical: the game crashes before the main menu
    # with nothing to point at.  A reporter's 15-team-bonus civ landed at 246.
    _tb_cmd_count = len(dat.effects[tb_eff_id].effect_commands)
    if _tb_cmd_count > _EFFECT_COMMAND_SOFT_LIMIT:
        _worst = sorted(bonus_results.get("team_cmd_counts", []),
                        key=lambda p: -p[1])[:3]
        _worst_txt = ", ".join(f"{team_bonus_label(i)} — {n} cmds" for i, n in _worst)
        _msg = (f"Team bonus effect has {_tb_cmd_count} commands "
                f"(soft limit {_EFFECT_COMMAND_SOFT_LIMIT}, engine limit ~189). "
                f"The game will likely crash at startup — drop a team bonus. "
                f"Biggest contributors: {_worst_txt}.")
        print(f"  WARNING: {_msg}")
        warnings.append(_msg)

    # Same guard for every OTHER effect this civ owns.  The two above have their
    # own messages; this catches the rest — chiefly a Castle/Imperial UT built in
    # "Build Custom" mode, which merges several catalog effects into one and was
    # never measured.  Custom bonus cards split themselves and never trip it.
    _checked = {tt_eff_id, tb_eff_id}
    for _tech in dat.techs:
        _eid = _tech.effect_id
        if _tech.civ != civ_index or _eid in _checked or not (0 <= _eid < len(dat.effects)):
            continue
        _checked.add(_eid)
        _n = len(dat.effects[_eid].effect_commands)
        if _n > _EFFECT_COMMAND_SOFT_LIMIT:
            _msg = (f"Tech '{_tech.name}' has {_n} effect commands "
                    f"(soft limit {_EFFECT_COMMAND_SOFT_LIMIT}, engine limit ~189). "
                    f"The game will likely crash at startup — trim what feeds it "
                    f"(for a unique tech, drop one of its effects).")
            print(f"  WARNING: {_msg}")
            warnings.append(_msg)

    # Cards for content the player's game doesn't have yet — left out of the
    # build and (in all three routes, build_all.drop_unavailable) the civ text.
    if bonus_results.get("unavailable") or bonus_results.get("team_unavailable"):
        from bonus_names import bonus_name
        _names = ([f'"{bonus_name(i)}"' for i in bonus_results.get("unavailable", [])]
                  + [f"team bonus {team_bonus_label(i)}"
                     for i in bonus_results.get("team_unavailable", [])])
        _msg = (f"Left out — your game version doesn't have what "
                f"{'this card needs' if len(_names) == 1 else 'these cards need'}: "
                f"{'; '.join(_names)}. Update Age of Empires II and build again "
                f"to include {'it' if len(_names) == 1 else 'them'}.")
        print(f"  WARNING: {_msg}")
        warnings.append(_msg)

    if bonus_results.get("team_skipped"):
        _ids = ", ".join(team_bonus_label(i) for i in bonus_results["team_skipped"])
        _msg = (f"Team bonus {_ids} has no implementation in the catalog and was "
                f"skipped. Pick a different team bonus if you want one.")
        print(f"  WARNING: {_msg}")
        warnings.append(_msg)

    print(f"       tech_tree_id(eff)={tt_eff_id}  team_bonus_id(eff)={tb_eff_id}  "
          f"TT_commands={_tt_cmd_count}  TB_commands={_tb_cmd_count}")
    refresh_mercenary_unit(dat, civ_index)
    return {
        "civ_index":             civ_index,
        "lang_val":              lang_val,
        "alias":                 alias,
        "bonus_results":         bonus_results,
        "warnings":              warnings,
        "castle_ut_sid":         castle_ut_sid,
        "imp_ut_sid":            imp_ut_sid,
        "castle_ut_desc_sid":    castle_ut_desc_sid,
        "imp_ut_desc_sid":       imp_ut_desc_sid,
        "castle_ut_help_sid":    castle_ut_help_sid,
        "imp_ut_help_sid":       imp_ut_help_sid,
        "castle_ut_tech_id":     castle_ut_tech_id,
        "imp_ut_tech_id":        imp_ut_tech_id,
        "orig_castle_ut_tech_id":  orig_castle_ut_tech_id,
        "orig_imp_ut_tech_id":    orig_imp_ut_tech_id,
        "orig_castle_ut_tech_ids": orig_castle_ut_tech_ids,
        "orig_imp_ut_tech_ids":    orig_imp_ut_tech_ids,
        "km_uu_make_avail_tech_id": km_uu_make_avail_tech_id,
        "km_uu_elite_tech_id":      km_uu_elite_tech_id,
        "second_uu":                second_uu,
        "bonus_tech_map":           bonus_results.get("bonus_tech_map", {}),
        "uu_id":                    uu_id,
        "elite_uu_id":              elite_uu_id,
        "button_layout":            button_layout,
        # "+ Add Unit" lines: units, techs, names, AI role — read by the F2
        # tree patch and the AI files (added_lines module docstring).
        "added_lines":              [{k: v for k, v in ln.items() if k != "strings"} for ln in _added],
        # The two effects that can't be split, for the results page's red alert.
        "command_counts":           {"tech_tree": _tt_cmd_count, "team_bonus": _tb_cmd_count,
                                     "soft_limit": _EFFECT_COMMAND_SOFT_LIMIT},
    }


# Keep old name as alias for backwards compatibility.
def append_civ(dat: DatFile, civ_def: dict) -> int:
    return apply_civ(dat, civ_def, target_slot=None)["civ_index"]


# ── Tech helpers ──────────────────────────────────────────────────────────────

# KM bonus index → vanilla DAT tech ID, for castle and imperial UTs.
# Auto-extracted from Fritz's civbuilder.cpp `castleUniqueTechIDs[]` /
# `impUniqueTechIDs[]` arrays cross-referenced against enums/tech_ids.h.
# These are the techs whose effect commands KM cloned to implement each
# preset UT. We copy their effects into our newly-created UT stub so that
# researching it actually does what the name advertises.
_KM_CASTLE_UT_TECHS: dict[int, int] = {
    0: 460, 1: 578, 2: 3, 3: 685, 4: 754, 5: 627, 6: 464, 7: 482,
    8: 462, 9: 689, 10: 574, 11: 83, 12: 16, 13: 483, 14: 516,
    15: 506, 16: 494, 17: 484, 18: 622, 19: 486, 20: 691, 21: 514,
    22: 624, 23: 576, 24: 485, 25: 487, 26: 488, 27: 572, 28: 490,
    29: 756, 30: 512, 31: 492, 32: 687, 33: 489, 34: 491, 35: 628,
    36: 463, 37: 782, 38: 784, 44: 831, 45: 833, 46: 835, 47: 455,
    48: 9, 49: 883, 50: 28, 51: 922, 52: 923, 54: 499, 55: 1070,
    56: 1080, 57: 1061, 58: 996, 59: 1006,
    # Mesoamerican DLC — Mapuche: Malon, Tupi: Caciques, Muisca: Herbalism
    60: 1379, 61: 1392, 62: 1365,
    # Naval rework — Portuguese: Circumnavigation (reveal map + ships -25% train time)
    63: 1404,
    # Viking Sagas — Franks: Ordonnance Companies (Mounted Crossbowmen -40% gold).
    # EC_MULTIPLY attribute 105 (Gold Costs) x0.6 on units 2700 and 2701, so it
    # is inert unless the civ also took the Mounted Crossbowman line.
    64: 1496,
    # Viking Sagas — the three new civs' CASTLE unique techs.
    65: 1491,   # Clerical Recruitment (Saxons)
    66: 1473,   # Vendel Legacy (Varangians)
    67: 1484,   # Hamask (Danes) — resource 33, EffectFunction 30
    # Ours, not DE's: Ambuscade, "create Unique Unit at Archery Ranges" (issue
    # #81).  No vanilla tech does this, so it is Marauders with the building
    # rewritten — see _UT_SOURCE_REWRITES.
    68: 483,
}

# Presets that copy a vanilla tech but write a different value into one of its
# EC_SET attributes: (tier, preset) -> {attribute: new d}.  Ambuscade is
# Marauders pointed at the Archery Range (attr 42 = the train location's
# building) instead of the Stable.
_UT_SOURCE_REWRITES: dict[tuple[str, int], dict[int, float]] = {
    ("castle", 68): {42: 87.0},
}

_KM_IMP_UT_TECHS: dict[int, int] = {
    0: 24, 1: 579, 2: 461, 3: 686, 4: 755, 5: 626, 6: 61, 7: 5,
    8: 52, 9: 690, 10: 575, 11: 493, 12: 457, 13: 21, 14: 517,
    15: 507, 16: 902, 17: 59, 18: 623, 19: 445, 20: 692, 21: 515,
    22: 625, 23: 577, 24: 4, 25: 6, 26: 7, 27: 573, 28: 454, 29: 757,
    30: 513, 31: 440, 32: 688, 33: 11, 34: 10, 35: 629, 36: 49,
    37: 783, 38: 785, 44: 832, 45: 834, 46: 836, 47: 884, 48: 921,
    49: 924, 54: 1069, 55: 1081, 56: 1062, 57: 997, 58: 1007,
    # Mesoamerican DLC — Mapuche: Butalmapu, Tupi: Curare, Muisca: Huaracas
    59: 1380, 60: 1393, 61: 1366,
    # Viking Sagas — the three new civs' IMPERIAL unique techs.
    62: 1464,   # Shield Wall (Saxons) — resource 33, EffectFunction 31
    63: 1474,   # Gothikon (Varangians) — targets the Varangian Guard only
    64: 1483,   # Northmen's Fury (Danes)
}


# Effect types that hardcode a reference to the SOURCE civ's own unique unit
# rather than a generic/universal unit or attribute — team-scoped variants of
# EC_ENABLE (type 7, used by First Crusade/bonus 29 castle UT) and (type 12,
# used by Cuman Mercenaries/bonus 9 imperial UT). Confirmed by inspecting the
# vanilla DAT: tech 690 (Cuman Mercenaries) type=12 command's `a` is unit 1260
# = Cumans' own Elite Kipchak; tech 756 (First Crusade) type=7 command's `a`
# is unit 1658 = Sicilians' own Serjeant. Blindly copying these to another
# civ references the WRONG unit and was confirmed live to also corrupt the
# Castle research-button tooltip (falls back to a vanilla Scenario Editor
# placeholder string, "Click to enter a filename..."). In both cases only the
# `a` field is civ-specific — `b`/`c`/`d` reference universal infrastructure
# (e.g. b=109 = Town Center, the same unit id for every civ) and are safe to
# keep as-is once `a` is substituted with the CURRENT civ's own elite UU id.
UU_SUBSTITUTION_TYPES = (7, 12)


def _already_targets(effect, ec) -> bool:
    """Does `effect` already change this unit's stat the way the retargeted
    `ec` would?  A UT naming the source civ's UU, retargeted onto ours, doubled
    up when ours is already in its list: Zealotry gave the Camel Archer +20 HP
    twice, once as itself and once as the Mameluke (#99)."""
    if ec.type not in (EC_SET, EC_ADD, EC_MULTIPLY):
        return False

    def key(c):
        # Attack (9) and armour (8) pack the armour class into d: +2 melee and
        # +2 pierce are two different changes.
        part = int(c.d) >> 8 if int(c.c) in (8, 9) else None
        return c.type, int(c.a), int(c.b), int(c.c), part
    return any(key(c) == key(ec) for c in effect.effect_commands)

# Unit enables a UT preset deliberately leaves out.  Timurid Siegecraft enables
# the Flaming Camel; an enable alone shows the unit without making it trainable
# (that needs its make-avail tech, CLAUDE.md quirk 2), and the "Flaming Camels
# available in Siege Workshops" card covers it.  User's call, 2026-10-12.
_UT_DROPPED_ENABLES = frozenset({1263})

# type=12 (Cuman Mercenaries-style "team gets free trains at the Castle")
# specifically needs a DEDICATED unit slot, not just a substituted unit id —
# Cumans' own MKIPCHAK (1260) is a SEPARATE unit from the normally-trained
# Elite Kipchak (1233), because resource_costs/train_locations live on the
# unit object itself: reusing the civ's real elite UU directly would make its
# NORMAL training (e.g. at the Stable) also require resource 214, breaking it
# for everyone who hasn't researched this UT. _MERCENARY_UU_SLOT (1261,
# "CUMANDISABLED" in the base dat) is an unused-everywhere spare slot already
# shaped for exactly this purpose — confirmed via a full 60-civ scan that no
# civ currently wires its train_locations to a real building. We overwrite
# its resource_costs/train_locations with MKIPCHAK's own EXACT, confirmed-
# shipping values (not this slot's pre-existing ones, which differ slightly —
# e.g. reference resource 215 — and were likely an abandoned dev iteration,
# given the slot's own name). type=7 (First Crusade) does NOT need this: it
# makes Town Centers passively spawn the unit (a separate production path
# from training/resource_costs entirely), so direct substitution is correct
# and sufficient — confirmed Sicilians' own Serjeant (1658) is literally the
# SAME unit used for normal training, no dedicated duplicate exists for it.
_MERCENARY_UU_SLOT = 1261


def _setup_mercenary_uu_unit(dat: DatFile, civ_index: int, elite_uu_id: int) -> None:
    """Clone this civ's own elite UU into _MERCENARY_UU_SLOT for the Castle
    btn4 "free unit" mechanic (Cuman Mercenaries/bonus 9), preserving its
    name/graphics/combat stats but giving it MKIPCHAK's own train_location
    (Castle, btn4) and resource_costs (1 unit of resource 214 — the "free
    token" tech 707 sets to 5 per Castle, copied verbatim/unmodified).
    """
    elite = dat.civs[civ_index].units[elite_uu_id]
    clone = deepcopy(elite)
    clone.id = _MERCENARY_UU_SLOT
    # Stay hidden until the type=12 "team enable" command fires at research
    # time — matches MKIPCHAK's own baseline (enabled=0 in the vanilla dat).
    clone.enabled = 0
    clone.creatable.train_locations = [
        TrainLocation(train_time=12, unit_id=BUILDING_CASTLE, button_id=4, hot_key_id=16730),
    ]
    clone.creatable.resource_costs = (
        ResourceCost(type=214, amount=1, flag=1),
        ResourceCost(type=-1, amount=0, flag=0),
        ResourceCost(type=4, amount=1, flag=0),
    )
    dat.civs[civ_index].units[_MERCENARY_UU_SLOT] = clone
    if not hasattr(dat, "_ef_mercenary_src"):
        dat._ef_mercenary_src = {}
    dat._ef_mercenary_src[civ_index] = elite_uu_id


def has_mercenary_unit(dat: DatFile, civ_index: int) -> bool:
    return civ_index in getattr(dat, "_ef_mercenary_src", {})


def refresh_mercenary_unit(dat: DatFile, civ_index: int) -> None:
    """Copy the finished Elite unique unit into the Mercenaries' slot again.

    The slot is made when the UT is wired, before the unit's look, the unique
    unit tab's stats and its name are written, so the free units at the
    Castle came out as the Elite before any of that: a Gbeto dressed as the
    Chakram Thrower trained as a plain Elite Gbeto (#142).  Called at the end
    of apply_civ and of apply_civ_with_overrides."""
    src = getattr(dat, "_ef_mercenary_src", {}).get(civ_index)
    if src is not None:
        _setup_mercenary_uu_unit(dat, civ_index, src)


def _src_civ_uu_ids(dat: DatFile, civ_idx: int) -> tuple[set[int], set[int]]:
    """Return (base_unit_ids, elite_unit_ids) for a vanilla civ's unique unit.

    Resolves by scanning _KM_UU_TECHS for the make-avail tech that belongs to
    civ_idx, then reading EC_ENABLE(b=1) for the base UU and EC_UPGRADE.b for
    the elite UU. Used by _build_ut_effect_cmds to identify UU unit IDs in
    stat-buff UTs (Bearded Axe, Royal Heirs, Corvinian Army) that lack their
    own EC_ENABLE commands.
    """
    base_ids:  set[int] = set()
    elite_ids: set[int] = set()
    for make_avail_id, elite_tech_id in _KM_UU_TECHS.values():
        if make_avail_id < 0 or make_avail_id >= len(dat.techs):
            continue
        if _shipped_tech_civ(dat, make_avail_id) != civ_idx:
            continue
        eff_id = dat.techs[make_avail_id].effect_id
        if 0 <= eff_id < len(dat.effects):
            for ec in dat.effects[eff_id].effect_commands:
                if _is_enable(ec):
                    base_ids.add(int(ec.a))
        if 0 <= elite_tech_id < len(dat.techs):
            eff2_id = dat.techs[elite_tech_id].effect_id
            if 0 <= eff2_id < len(dat.effects):
                for ec in dat.effects[eff2_id].effect_commands:
                    if ec.type == EC_UPGRADE:
                        elite_ids.add(int(ec.b))
        break
    return base_ids, elite_ids


KEEP_UNIT, DONJON_UNIT = 235, 1665


def _donjon_like_keep(cmds: list) -> list:
    """The Donjon gets whatever stat change a tech gives the Keep.

    Bonus cards reach it through the tower class (52), but the vanilla techs a
    unique tech is copied from name the towers one by one — Yasama, Eupseong,
    Great Wall, Stronghold, Detinets list Watch Tower, Guard Tower and Keep and
    stop there (reported: the Donjon missed tower UTs, 2026-10-10).  The Donjon
    is the Castle Age arrow tower, the Keep's counterpart, so each SET / ADD /
    MULTIPLY on the Keep is copied onto it, unless the tech already writes that
    attribute for the Donjon (Svan Towers does).  Bombard-only effects never
    touch the Keep, so they stay off it.
    """
    stat = (EC_SET, EC_ADD, EC_MULTIPLY)
    has = {(ec.type, int(ec.c)) for ec in cmds if ec.type in stat and int(ec.a) == DONJON_UNIT}
    out = []
    for ec in cmds:
        if ec.type in stat and int(ec.a) == KEEP_UNIT and (ec.type, int(ec.c)) not in has:
            twin = deepcopy(ec)
            twin.a = DONJON_UNIT
            out.append(twin)
    return out


def _build_ut_effect_cmds(dat: DatFile, entries: list, label: str,
                          default_tier: str, civ_index: int | None = None,
                          missing: list | None = None) -> tuple[list, list, list]:
    """Collect effect commands for a UT's bonus entries.

    `entries` is get_ut_entries' [id, mult, tier]; each preset is looked up in
    ITS OWN pool (ut_source_tech), which need not be the slot's — a Castle UT
    may be an Imperial preset.  An entry with no tier is from `default_tier`,
    the slot's own pool.  We then copy that tech's effect commands into
    our new UT stub so research actually fires the right behavior. Previously this called civ_bonus_techs() which uses an
    entirely different bonus-ID namespace and produced wrong effects (e.g.
    Stirrups would research Britons' "Castle 15% cheaper" tech).

    Returns (cmds, pending_elite_uu_subs, pending_base_uu_subs).

    `pending_elite_uu_subs` holds EffectCommand templates whose `.a` needs to
    be set to THIS civ's own ELITE UU unit id (UU_SUBSTITUTION_TYPES plus
    civ-specific commands referencing the source civ's elite UU).

    `pending_base_uu_subs` holds EffectCommand templates whose `.a` needs to
    be set to THIS civ's own BASE UU unit id.  Used for Anarchy / Marauders
    style UTs that redirect the UU's training building.

    Both lists are deferred because the UU may not be allocated until after
    the UT stubs are created (e.g. KM-custom UU presets).  Until patched the
    UT silently omits these commands (better than referencing the wrong unit).

    `missing`, when given, collects the source tech of each preset this game
    version doesn't have yet (a Viking Sagas UT on an older DAT) — the UT
    builds without it, and the caller tells the player.
    """
    cmds: list = []
    pending_elite_uu_subs: list = []
    pending_base_uu_subs: list  = []
    for entry in entries:
        entry = _norm_ut_entry(entry, default_tier)
        if entry is None:
            continue
        bonus_id, multiplier, tier = entry
        built = _UT_BUILT.get((tier, int(bonus_id)))
        if built is not None:
            if civ_index is not None:
                cmds.extend(built["cmds"](dat, civ_index))
            continue
        tech_id    = ut_source_tech(bonus_id, tier)
        if tech_id is None:
            print(f"       {label} bonus {bonus_id} ({tier} pool): not in UT catalog — skipped")
            continue
        if _tech_missing_from_game(dat, tech_id):
            if missing is not None:
                missing.append(tech_id)
            continue
        source_tech = dat.techs[tech_id]
        eid = source_tech.effect_id
        if eid < 0 or eid >= len(dat.effects):
            continue
        all_cmds = dat.effects[eid].effect_commands
        rewrite = _UT_SOURCE_REWRITES.get((tier, int(bonus_id)))
        if rewrite:
            # Copies: the commands below are appended as-is, and the originals
            # still belong to the vanilla tech.
            all_cmds = [deepcopy(ec) for ec in all_cmds]
            for ec in all_cmds:
                if ec.type == EC_SET and int(ec.c) in rewrite:
                    ec.d = rewrite[int(ec.c)]

        # For civ-specific techs (e.g. Anarchy, Marauders) that contain an
        # EC_ENABLE(b=1) command targeting their own UU: identify the source
        # civ's base and elite UU unit IDs so we can substitute them with the
        # destination civ's own UU ids rather than blindly copying wrong ids.
        # For stat-buff UTs with no EC_ENABLE (Bearded Axe, Royal Heirs,
        # Corvinian Army), fall back to _src_civ_uu_ids which reads the source
        # civ's UU from the make-avail tech in _KM_UU_TECHS.
        src_base_uu_ids: set[int] = set()
        src_elite_uu_ids: set[int] = set()
        source_civ = _shipped_tech_civ(dat, tech_id)
        if source_civ != -1:
            # Only an enable of the source civ's REAL unique unit marks the
            # Anarchy/Marauders shape.  Timurid Siegecraft enables the Flaming
            # Camel and Flemish Revolution the Flemish Militia; read as "the
            # UU", every other unit the tech touches became "the elite UU", so
            # Timurid Siegecraft's five trebuchet +2 range commands landed on
            # this civ's Elite UU — a melee unit with +10 range that never hit
            # anything, and trebuchets with no bonus (reported 2026-10-12).
            real_base, _ = _src_civ_uu_ids(dat, source_civ)
            src_base_uu_ids = {int(ec.a) for ec in all_cmds if _is_enable(ec)} & real_base
            if src_base_uu_ids:
                # Anarchy/Marauders style: derive elite as remainder of unit refs
                all_unit_refs = {int(ec.a) for ec in all_cmds
                                 if ec.type in (EC_SET, EC_ADD, EC_MULTIPLY) and ec.a >= 0}
                src_elite_uu_ids = all_unit_refs - src_base_uu_ids
            else:
                # Stat-buff UT: look up source civ's UU from _KM_UU_TECHS.
                src_base_uu_ids, src_elite_uu_ids = _src_civ_uu_ids(dat, source_civ)
                # Only log when at least one effect command actually targets a
                # UU unit ID (i.e. will be deferred). Avoids false-positive
                # messages for UTs like Ordo Cavalry (EC_RESOURCE only).
                if src_base_uu_ids:
                    targeted = {int(ec.a) for ec in all_cmds
                                if ec.type in (EC_SET, EC_ADD, EC_MULTIPLY) and ec.a >= 0}
                    if targeted & (src_base_uu_ids | src_elite_uu_ids):
                        print(f"       {label} bonus {bonus_id}: UU retargeting "
                              f"base={sorted(src_base_uu_ids)} elite={sorted(src_elite_uu_ids)}"
                              f" → will substitute with dest civ's UU")

        entry_start = len(cmds)
        src_uu_ids = src_base_uu_ids | src_elite_uu_ids
        for ec in all_cmds:
            a = int(ec.a)
            if ec.type == EC_ENABLE:
                if a in src_base_uu_ids and _is_enable(ec):
                    # Enable the destination civ's own base UU (e.g. Anarchy)
                    print(f"       {label} bonus {bonus_id}: deferring base-UU "
                          f"enable (type=2 a={a}) for substitution")
                    pending_base_uu_subs.extend(_scale_ec_cmds(ec, multiplier))
                elif a not in src_uu_ids and a not in _UT_DROPPED_ENABLES:
                    # Flemish Revolution's Flemish Militia.  Hiding (b=0) and
                    # another civ's UU stay skipped.
                    cmds.append(ec)
                continue
            if ec.type == EC_UPGRADE:
                # Eight presets are built on upgrades: Flemish Revolution
                # (Villagers -> Flemish Militia), Thalassocracy (Docks ->
                # Harbors), Nomads, Madrasah, Svan Towers, Greek Fire,
                # Rocketry, Citadels.  All were skipped, so those halves never
                # fired for a custom civ.  One that touches the source civ's
                # unique unit (its elite upgrade) still is.
                if a not in src_uu_ids and int(ec.b) not in src_uu_ids:
                    cmds.append(ec)
                continue
            if ec.type in UU_SUBSTITUTION_TYPES:
                print(f"       {label} bonus {bonus_id}: deferring unit "
                      f"substitution for type={ec.type} command (needs this "
                      f"civ's own elite UU)")
                pending_elite_uu_subs.extend(_scale_ec_cmds(ec, multiplier))
                continue
            scaled = _scale_ec_cmds(ec, multiplier)
            if ec.type in (EC_SET, EC_ADD, EC_MULTIPLY):
                if a in src_base_uu_ids:
                    pending_base_uu_subs.extend(scaled)
                    continue
                if a in src_elite_uu_ids:
                    pending_elite_uu_subs.extend(scaled)
                    continue
            cmds.extend(scaled)
        cmds.extend(_donjon_like_keep(cmds[entry_start:]))
        # Howdah reaches every elephant, not just the two lines DE wrote.
        if tech_id in _UNIT_SET_EXTENSIONS:
            cmds.extend(_unit_set_extension_cmds(dat, tech_id, multiplier))
    return cmds, pending_elite_uu_subs, pending_base_uu_subs


def _wire_ut_companions(dat: DatFile, civ_index: int, stub_tid: int,
                        source_tids: list) -> int:
    """Let the vanilla companions of a preset UT fire for our copy of it.

    Many unique techs have a second, auto-fire half that waits for the UT AND
    an ordinary upgrade: Svan Towers + Chemistry, the six Thalassocracy techs
    (Fletching ... Heated Shot), Greek Fire, Citadels, Rocketry and Ming-Kuang
    Armor + Chemistry, Kshatriyas + Supplies.  They name the vanilla UT, and
    our UT is a new tech, so none of them ever fired (Svan Towers gave the
    Fortified Church nothing, seen in game 2026-10-31).  A global companion
    gets our UT through the alt-prereq gate; one gated to the UT's own civ
    (Imperial Nomads, Torsion + Chemistry, Paper Money's lumber halves) is
    copied for this civ with our UT in place of the original.  Returns how
    many companions now accept it."""
    limit = len(dat.techs)
    n = 0
    for src in {t for t in source_tids if t is not None and 0 <= t < limit}:
        deps = [i for i in range(limit) if src in dat.techs[i].required_techs
                and not dat.techs[i].name.startswith(_ALT_GATE_PREFIX)]
        if any(dat.techs[i].civ == -1 for i in deps):
            n += _add_alt_prereq(dat, src, stub_tid, limit)
        for i in deps:
            orig = dat.techs[i]
            if orig.civ in (-1, civ_index) or orig.effect_id < 0:
                continue
            tech = deepcopy(orig)
            dat.effects.append(deepcopy(dat.effects[orig.effect_id]))
            tech.effect_id = len(dat.effects) - 1
            tech.civ = civ_index
            tech.required_techs = tuple(stub_tid if r == src else r for r in orig.required_techs)
            dat.techs.append(tech)
            n += 1
    return n


def _append_unique_tech_stubs(dat: DatFile, civ_index: int, alias: str,
                               castle_ut_entries: list,
                               imperial_ut_entries: list,
                               castle_has_cards: bool = False,
                               imperial_has_cards: bool = False,
                               ) -> tuple[int, int, int | None, int | None, int, int,
                                          int, int, list, list, list, list]:
    """Create Castle UT (btn7) and Imperial UT (btn8) from bonus catalog entries.

    Returns (castle_name_sid, imp_name_sid, castle_tech_id, imp_tech_id,
    castle_desc_sid, imp_desc_sid, castle_help_sid, imp_help_sid,
    castle_pending_uu_subs, imp_pending_uu_subs,
    castle_pending_base_uu_subs, imp_pending_base_uu_subs).
    name_sid comes from CAMPAIGN_STRING_POOL (UT_POOL_OFFSET block) — an
    EXISTING vanilla id used for the button label, tech-tree display, and
    lang_desc. help_sid comes from UT_HELP_POOL_OFFSET (60000-68999 range,
    also existing vanilla ids) and is set DIRECTLY as language_dll_help so
    the Castle UT hover tooltip shows cost detail without touching the
    170000-170999 live multiplayer lobby UI range. The pending_uu_subs lists
    (elite UU) and pending_base_uu_subs lists (base UU) must be patched in by
    the caller once the civ's UU ids are resolved.
    """
    # Default costs: Castle UT = 300 food + 300 gold; Imperial UT = 450 food + 225 stone
    # icon_id 33 = vanilla Castle UT icon; 107 = vanilla Imperial UT icon
    pool_base      = UT_POOL_OFFSET      + civ_index * UT_POOL_SLOTS_PER_CIV
    help_pool_base = UT_HELP_POOL_OFFSET + civ_index * UT_HELP_SLOTS_PER_CIV
    ut_configs = [
        (7,  "Castle UT",   102, castle_ut_entries,   300, 3, 300,  33,
         _campaign_sid(pool_base + 0), _campaign_sid(help_pool_base + 0),
         castle_has_cards),
        (8,  "Imperial UT", 103, imperial_ut_entries, 450, 2, 225, 107,
         _campaign_sid(pool_base + 1), _campaign_sid(help_pool_base + 1),
         imperial_has_cards),
    ]
    used_name_sids: list[int] = []
    used_desc_sids: list[int] = []
    used_help_sids: list[int] = []
    used_tech_ids: list[int | None] = []
    pending_subs_per_slot: list[list] = []
    pending_base_subs_per_slot: list[list] = []
    ut_warnings: list[str] = []
    for (btn, label, age_req, entries, cost_food, cost_b_type, cost_b, icon,
         name_sid, help_sid, has_cards) in ut_configs:
        # String slots for a UT, and what each one actually drives.  For civ 24's
        # Castle UT the concrete ids are:
        #
        #   name_sid            44209   language_dll_name        the name
        #   name_sid + 1000     45209   language_dll_description Castle research
        #                                                        button LABEL
        #   name_sid + 21000    65209   language_dll_help        hover tooltip
        #   name_sid + 150000  194209   language_dll_tech_tree   F2 viewer
        #
        # Two traps here, both of which have already cost time:
        #
        #   * `desc_sid` is name_sid+1000 — the BUTTON LABEL, not a roomy
        #     description slot.  wizard_build.py and app.py used to write the full
        #     "Research <b>X<b> (<cost>)\n<desc>" tooltip there on top of the short
        #     label, giving one id two conflicting definitions.  Write only the
        #     short label; the tooltip belongs at +21000.
        #   * `help_sid` (from UT_HELP_POOL_OFFSET, a 60000s id — 60051 for civ 24)
        #     is NOT where language_dll_help points.  _make_tech below sets
        #     lang_help=name_sid+21000, a different id entirely.  build_all.py still
        #     writes help_sid; that write is inert but harmless, and help_sid is
        #     kept in the return tuple so callers that pass it around keep working.
        desc_sid = name_sid + DLL_CREATION_OFFSET
        used_name_sids.append(name_sid)
        used_desc_sids.append(desc_sid)
        used_help_sids.append(help_sid)
        if not entries and not has_cards:
            used_tech_ids.append(None)
            pending_subs_per_slot.append([])
            pending_base_subs_per_slot.append([])
            continue
        _missing_src: list[int] = []
        cmds, pending_uu_subs, pending_base_uu_subs = _build_ut_effect_cmds(
            dat, entries, label, "castle" if btn == 7 else "imperial", civ_index,
            _missing_src)
        if _missing_src:
            _msg = (f"{label}: {len(_missing_src)} of its effects "
                    f"{'is' if len(_missing_src) == 1 else 'are'} left out — your game "
                    f"version doesn't have {'it' if len(_missing_src) == 1 else 'them'} "
                    f"yet (vanilla tech {', '.join(map(str, _missing_src))}). Update "
                    f"Age of Empires II and build again to include "
                    f"{'it' if len(_missing_src) == 1 else 'them'}.")
            print(f"  WARNING: {_msg}")
            ut_warnings.append(_msg)
        eff_id = _append_effect(dat, Effect(name=f"{alias} {label}", effect_commands=cmds))
        pending_subs_per_slot.append([(eff_id, ec) for ec in pending_uu_subs])
        pending_base_subs_per_slot.append([(eff_id, ec) for ec in pending_base_uu_subs])
        # Copy hotkey from first entry's vanilla tech so S/D keys work in-game.
        hotkey = -1
        first = _norm_ut_entry(entries[0], "castle" if btn == 7 else "imperial") if entries else None
        if first is not None:
            src_tid  = ut_like_tech(first[0], first[2])
            if src_tid is not None and 0 <= src_tid < len(dat.techs):
                src_locs = getattr(dat.techs[src_tid], 'research_locations', [])
                if src_locs:
                    hotkey = src_locs[0].hot_key_id
        if hotkey == -1:
            # Custom effects have no vanilla tech to copy from: use the Castle /
            # Imperial UT actions the Burgundians, Bohemians and Chinese share.
            hotkey = UT_CASTLE_HOTKEY if btn == 7 else UT_IMPERIAL_HOTKEY
        tech = _make_tech(
            name=f"{alias} {label}",
            effect_id=eff_id,
            civ_index=civ_index,
            age_req=age_req,
            location=BUILDING_CASTLE,
            button=btn,
            research_time=60,
            icon_id=icon,
            lang_name=name_sid,
            lang_desc=desc_sid,
            # +21000, NOT _help_sid()'s +100000, and this is evidence-backed
            # rather than a convention guess.  Commit 4943c6a moved the whole UT
            # pool from the 70000 range to 44000 precisely because name+21000
            # was then landing in 91000-91734 — the civ-picker DLL strings — and
            # UT hovers were showing "Click to play as the Burmese".  A tooltip
            # could only pick that up if the engine reads name+21000 for UT
            # hovers, so the symptom doubles as the proof.  44000+21000 = 65000s,
            # empty in vanilla and overridable.
            #
            # If a UT tooltip ever misbehaves, check in this order:
            #   1. is text actually written at name_sid+21000 in the strings file?
            #      (all three builders write it; grep the built key-value file)
            #   2. does name_sid+21000 collide with something live?  It must stay
            #      inside 65000-68999.  Changing UT_POOL_OFFSET moves this.
            #   3. only then consider _help_sid(name_sid) (+100000) — that is the
            #      convention for OTHER techs (elite upgrades, bonuses 308/309/310),
            #      and switching UTs to it would re-break what 4943c6a fixed.
            lang_help=name_sid + 21000,
            lang_tech_tree=_tech_tree_sid(name_sid),
            hot_key_id=hotkey,
        )
        # Apply costs (food + gold for castle UT; food + stone for imperial UT).
        tech.resource_costs = (
            ResearchResourceCost(type=0, amount=cost_food, flag=1),
            ResearchResourceCost(type=cost_b_type, amount=cost_b, flag=1),
            ResearchResourceCost(type=-1, amount=0, flag=0),
        )
        # KM's allocateTech() does a full struct copy of vanilla techs, which preserves
        # repeatable=1. EC_RESOURCE with b=-1 (trickle/rate type) requires repeatable=1
        # to sustain the effect (e.g. Vineyards farm gold, Paper Money market gold).
        tech.repeatable = 1
        _append_tech(dat, tech)
        used_tech_ids.append(len(dat.techs) - 1)
        print(f"       {label}: {len(cmds)} effect commands (sid={name_sid})")
        _n_comp = _wire_ut_companions(dat, civ_index, len(dat.techs) - 1, [
            ut_source_tech(e[0], e[2]) for e in
            (_norm_ut_entry(x, "castle" if btn == 7 else "imperial") for x in entries)
            if e is not None and _UT_BUILT.get((e[2], int(e[0]))) is None])
        if _n_comp:
            print(f"       {label}: {_n_comp} companion tech(s) take this UT")
        # Some unique techs are not implemented in the DAT at all.  Writing
        # resource 33, "Effect Function Number", tells the engine to run
        # EffectFunction<N> from its own Effects.xs script, and that script — not
        # anything we ship — decides which units the tech affects.  24 vanilla
        # effects work this way and 10 of them are offered as UT presets here.
        # Coiled Serpent Array is the confirmed case (in-game 2026-09-18): the
        # spearman half worked and the unique-unit half did not, because the
        # script names the Shu unique unit by id and we cannot edit the script.
        _xs = [c for c in cmds if c.type in (EC_RESOURCE, EC_MUL_RESOURCE)
               and int(c.a) == RES_EFFECT_FUNCTION]
        if _xs:
            _fn = int(_xs[0].d)
            _note = _XS_UT_NOTES.get(_fn)
            if _note:
                _msg = f"{label}: {_note}"
                print(f"       WARNING: {_msg}")
                ut_warnings.append(_msg)
    return (
        used_name_sids[0], used_name_sids[1],
        used_tech_ids[0] if len(used_tech_ids) > 0 else None,
        used_tech_ids[1] if len(used_tech_ids) > 1 else None,
        used_desc_sids[0], used_desc_sids[1],
        used_help_sids[0], used_help_sids[1],
        pending_subs_per_slot[0] if len(pending_subs_per_slot) > 0 else [],
        pending_subs_per_slot[1] if len(pending_subs_per_slot) > 1 else [],
        pending_base_subs_per_slot[0] if len(pending_base_subs_per_slot) > 0 else [],
        pending_base_subs_per_slot[1] if len(pending_base_subs_per_slot) > 1 else [],
        ut_warnings,
    )
