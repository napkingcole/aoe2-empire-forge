"""
civ_schema.py — empireforge_v2 JSON schema normalizer.

Two public functions:
  from_draft(draft)  → empireforge_v2 dict  (wizard → saveable file)
  to_draft(schema)   → wizard draft dict    (saveable file → build pipeline)

empireforge_v2 (SCHEMA_VER 2) is the only format written.  civbuilder_v1 is
accepted on read and never emitted; is_empireforge() covers both.

The wizard draft format is a superset of the schema: it adds UI-only keys
(dat_path) that don't belong in a shareable civ file.  _draftVer IS included
in the schema to prevent stale builder.js migrations when a saved file is
loaded back into localStorage as the live draft.  Everything else maps 1-to-1,
so the two formats stay tightly coupled by design.

build_all.py detects a "format" key via is_civbuilder_v1() and calls to_draft()
before passing the file through the wizard_build pipeline.
"""

from __future__ import annotations

import custom_bonus

FORMAT_KEY   = "empireforge_v2"
SCHEMA_VER   = 2
_DRAFT_VER   = 4   # current wizard draft version

# Legacy format key accepted on read (but never written)
_FORMAT_KEY_V1 = "civbuilder_v1"

# Unique-unit advanced flags that were offered once and have been withdrawn.
# Dropped silently on both doors so an older saved civ keeps loading, rather
# than carrying a flag nothing implements.
#   ignore_armor — removed 2026-09-18.  AoE2 has no data-level way to grant it;
#     the implementation aimed the attack at armour class 50, which no unit has,
#     so the unit dealt the engine minimum of 1 damage to everything.
#     Back since 2026-11-18 under a NEW key, "ignores_armor" (Combat Ability
#     flag 1, the Leitis's); the old key stays retired so a civ saved with the
#     broken flag doesn't gain the working one without asking.
RETIRED_UU_FLAGS = frozenset({"ignore_armor"})

# Civ bonus cards withdrawn because they cannot do what they say.  Filtered in
# civ_appender.get_civ_bonuses, the accessor every build path, the in-game
# description and the View Civ page read through, so an old civ or a KM import
# that carries one still loads but no longer claims it.
#   333 "Siege Towers can fire arrows" — withdrawn 2026-10-09 (issue #69).  KM's
#     card only ADDS attack; the Siege Tower has no range, projectile, reload or
#     attack at all, so nothing ever fired (reported in-game).  Making it shoot
#     means building a ranged attack from scratch — not done, so not offered.
#   51 "Train Longboats at Docks" — retired 2026-10-16 into the tech tree (see
#     RETIRED_INTO_TREE): it still does what it says, but it has a better home.
RETIRED_CIV_BONUSES = frozenset({333, 51})

# KM's custom unique units (km_custom_uu.PRESETS 39-77) were all retired from
# the picker 2026-10-22 and brought back 2026-10-24 (the user's call, after
# players asked for them — the Headhunter, the Jaridah and the rest are what
# their civs were built on).  Retired now are only the seven whose game unit
# the picker already offers under the same name, as a scenario unit with the
# game's own stats (118-124): there the game's version wins.  Hidden, not
# deleted: a saved civ or KM import that carries one still builds it.
#   40 Xolotl Warrior, 42 Ninja, 43 Flamethrower, 44 Photonman,
#   48 Amazon Warrior, 49 Amazon Archer, 50 Iroquois Warrior
RETIRED_UUS = frozenset({40, 42, 43, 44, 48, 49, 50})

# Cards whose choice moved into the tech tree.  A civ that picked one reads as
# if its tree held `add` and not `remove`, derived on every read (as the Unlock
# cards are) so an old civ or a KM import keeps building what it built before.
#   51 Longboats — since Viking Sagas the Longship is a regional Dock line
#     (Vikings, Danes, Saxons, Varangians), sharing button 8 with the
#     Demolition line it replaced on the card.
RETIRED_INTO_TREE: dict[int, dict[str, frozenset]] = {
    51: {"add": frozenset({250, 533}), "remove": frozenset({1104, 527, 528})},
}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _ut_effect(e: dict, own_tier: str) -> dict:
    """One UT effect, always with its preset pool.  Either slot may draw from
    either pool and the ids clash between them (castle 1 is not imperial 1), so
    the pool is written out every time; a file from before the pools merged has
    none, which means the slot's own — see civ_appender.UT_SLOT_TIER."""
    tier = e.get("tier")
    return {"id": int(e["id"]), "multiplier": int(e.get("multiplier", 1)),
            "tier": tier if tier in ("castle", "imperial") else own_tier}


def _clean(d: dict) -> dict:
    """Remove _doc / _doc_example / _section_* annotation keys."""
    return {k: v for k, v in d.items() if not k.startswith("_")}


def _cost_dict(d: dict | None) -> dict:
    d = d or {}
    return {
        "food":  int(d.get("food",  0) or 0),
        "wood":  int(d.get("wood",  0) or 0),
        "stone": int(d.get("stone", 0) or 0),
        "gold":  int(d.get("gold",  0) or 0),
    }


# ── The second unique unit ────────────────────────────────────────────────────

def norm_second_uu(raw) -> dict | None:
    """The civ's second unique unit (civ_appender._apply_second_uu): the same
    fields as unique_unit, or None when there is none."""
    raw = _clean(raw) if isinstance(raw, dict) else {}
    try:
        km = int(raw["km_idx"])
    except (KeyError, TypeError, ValueError):
        return None
    out: dict = {"km_idx": km,
                 "name": norm_unit_name(raw.get("name")) or "",
                 "description": " ".join(str(raw.get("description") or "").split())[:200]}
    flags = {k: v for k, v in _clean(raw.get("advanced_flags") or {}).items()
             if v is not None and v is not False and k not in RETIRED_UU_FLAGS}
    if flags:
        out["advanced_flags"] = flags
    moved = migrate_uu({"overrides": raw.get("overrides"), "builds": raw.get("builds"),
                        "advanced_flags": flags, "edits": raw.get("edits")})
    if moved.get("edits"):
        out["edits"] = moved["edits"]
    if not flags:
        out.pop("advanced_flags", None)
    elite_up = norm_elite_upgrade(raw.get("elite_upgrade"))
    if elite_up:
        out["elite_upgrade"] = elite_up
    if isinstance(raw.get("appearance"), int):
        out["appearance"] = raw["appearance"]
        if raw.get("keep_projectile") is True:          # #200: fires its own shot under the look
            out["keep_projectile"] = True
        if wc := _civ_name(raw.get("appearance_civ")):  # one civ's version of the look (#159, #202)
            out["appearance_civ"] = wc
    if raw.get("no_elite") is True:                     # #179: no Elite upgrade
        out["no_elite"] = True
    return out


# ── civbuilder_v1 → wizard draft ──────────────────────────────────────────────

def to_draft(schema: dict) -> dict:
    """
    Convert a civbuilder_v1 JSON dict into the wizard draft format expected by
    _draft_to_civ_def, _apply_uu_overrides, and _override_ut_costs.

    Unknown / Phase-Two keys (unit_overrides, button_moves, free_techs) are
    passed through unchanged so future handlers can act on them without schema
    changes.  second_uu is a second unique unit (norm_second_uu), built by
    civ_appender._apply_second_uu.
    """
    s = _clean(schema)

    # ── UU ───────────────────────────────────────────────────────────────────
    raw_uu   = _clean(s.get("unique_unit") or {})
    adv_flags = _clean(raw_uu.get("advanced_flags") or {})

    # Strip null values so the build functions treat absence == "no override"
    overrides = norm_uu_overrides(raw_uu.get("overrides"))
    adv_flags = {k: v for k, v in adv_flags.items()
                 if v is not None and v is not False and k not in RETIRED_UU_FLAGS}

    uu = {
        "km_idx":      raw_uu.get("km_idx"),
        "vanilla_id":  raw_uu.get("vanilla_id"),
        "name":        raw_uu.get("name",        ""),
        "description": raw_uu.get("description", ""),
    }
    if overrides:
        uu["overrides"] = overrides
    if adv_flags:
        uu["advanced_flags"] = adv_flags
    if raw_uu.get("edits"):
        uu["edits"] = raw_uu["edits"]
    elite_up = norm_elite_upgrade(raw_uu.get("elite_upgrade"))
    if elite_up:
        uu["elite_upgrade"] = elite_up
    if isinstance(raw_uu.get("appearance"), int):         # another unit's look (civ_appender)
        uu["appearance"] = raw_uu["appearance"]
        if raw_uu.get("keep_projectile") is True:
            uu["keep_projectile"] = True
        if wc := _civ_name(raw_uu.get("appearance_civ")):
            uu["appearance_civ"] = wc
    if raw_uu.get("no_elite") is True:
        uu["no_elite"] = True
    if isinstance(raw_uu.get("builds"), int) and raw_uu["builds"] >= 0:
        uu["builds"] = raw_uu["builds"]
    migrate_uu(uu)                                        # #202: the tree pane's edits

    # ── UTs ──────────────────────────────────────────────────────────────────
    def _ut(raw: dict | None, own_tier: str) -> dict:
        raw = _clean(raw or {})
        ut: dict = {
            "mode":            raw.get("mode", "vanilla"),
            "vanilla_km_idx":  raw.get("vanilla_km_idx"),
            "name":            raw.get("name",        ""),
            "description":     raw.get("description", ""),
            "cost":            _cost_dict(raw.get("cost")),
            "time":            int(raw.get("time") or 0),
            "effects": [_ut_effect(e, own_tier) for e in (raw.get("effects") or [])
                        if isinstance(e, dict) and "id" in e],
            # Library cards in a Build Custom UT (#75).
            "custom_bonuses": custom_bonus.normalize(raw.get("custom_bonuses")),
        }
        return ut

    # ── Bonuses ──────────────────────────────────────────────────────────────
    def _bonus_list(raw: list | None) -> list:
        out = []
        for b in (raw or []):
            if isinstance(b, dict) and "id" in b:
                out.append({"id": int(b["id"]), "multiplier": int(b.get("multiplier", 1))})
        return out

    # ── Tree ─────────────────────────────────────────────────────────────────
    raw_tree = _clean(s.get("tree") or {})
    tree = {
        "units":     [int(x) for x in (raw_tree.get("units")     or [])],
        "buildings": [int(x) for x in (raw_tree.get("buildings") or [])],
        "techs":     [int(x) for x in (raw_tree.get("techs")     or [])],
    }

    # ── Hero unit ────────────────────────────────────────────────────────────
    raw_hero = _clean(s.get("hero_unit") or {})
    if raw_hero and raw_hero.get("base_unit_id") is not None:
        hero: dict | None = {
            "base_unit_id": raw_hero["base_unit_id"],
            "name":         raw_hero.get("name", ""),
            "description":  raw_hero.get("description", ""),
            "overrides": {k: v for k, v in _clean(raw_hero.get("overrides") or {}).items() if v is not None},
            "flags":     {k: v for k, v in _clean(raw_hero.get("flags")     or {}).items() if v not in (None, False)},
        }
    else:
        hero = None

    draft: dict = {
        "_draftVer":   _DRAFT_VER,

        # Identity
        "alias":       s.get("alias",       "Custom Civ"),
        "tagline":     s.get("tagline",      ""),
        "description": s.get("description", ""),
        # View Civ only (#57); no build route reads it.
        "share_description": s.get("share_description", ""),

        # Appearance
        "architecture": s.get("architecture", 2),
        "language":     s.get("language",     0),
        "wonder": s["wonder"] if "wonder" in s else s.get("wonder_model", -1),
        "castle": s["castle"] if "castle" in s else s.get("castle_model", -1),
        "emblem":       s.get("emblem",       ""),

        # Core content
        "hero_unit":    hero,
        "unique_unit":  uu,
        "bonuses":      _bonus_list(s.get("bonuses")),
        "custom_bonuses": custom_bonus.normalize(s.get("custom_bonuses")),
        "team_bonuses": _bonus_list(s.get("team_bonuses")),
        "custom_team_bonuses": custom_bonus.normalize(s.get("custom_team_bonuses")),
        "castle_ut":    _ut(s.get("castle_ut"), "castle"),
        "imperial_ut":  _ut(s.get("imperial_ut"), "imperial"),
        "tree":         tree,
        "tree_version": s.get("tree_version"),
        "long_range_ship":       s.get("long_range_ship"),
        "long_range_ship_elite": s.get("long_range_ship_elite", True),
        "starting_scout":        s.get("starting_scout"),
        "monk_skin":             s.get("monk_skin"),
        # DAT civ index whose Monastery is copied (civ_appender.MONASTERY_SKIN_OPTIONS).
        "monastery_skin_building": s.get("monastery_skin_building"),
        "waypoint_flag":           s.get("waypoint_flag"),
        # DAT civ indexes whose Trade Cart / King / Villager are copied (#157; civ_appender.UNIT_SKIN_AXES).
        "trade_cart_skin":        s.get("trade_cart_skin"),
        "king_skin":              s.get("king_skin"),
        "villager_skin":          s.get("villager_skin"),
        "building_ages":           norm_building_ages(s.get("building_ages")),       # #146

        "second_uu":              norm_second_uu(s.get("second_uu")),
        "donjon_uu":              norm_donjon_uu(s.get("donjon_uu")),                # 2.8.0
        # Phase Two pass-throughs (not yet consumed by build pipeline)
        "unit_edits":             norm_unit_edits(s.get("unit_edits")),
        "tech_edits":             norm_tech_edits(s.get("tech_edits")),
        "added_lines":            norm_added_lines(s.get("added_lines")),
        "building_upgrades":      norm_building_upgrades(s.get("building_upgrades")),
        "unit_overrides":         s.get("unit_overrides",         []),
        "button_moves":           s.get("button_moves",           []),
        "free_techs":             s.get("free_techs",             []),
    }
    return draft


# ── wizard draft → civbuilder_v1 ──────────────────────────────────────────────

def from_draft(draft: dict) -> dict:
    """
    Convert a wizard draft dict into a clean civbuilder_v1 JSON dict suitable
    for saving to disk and sharing.  UI-only keys (_draftVer, dat_path) are
    stripped; null-override fields are collapsed.
    """
    uu_raw   = draft.get("unique_unit") or {}
    overrides = uu_raw.get("overrides") or {}
    adv_flags = {k: v for k, v in (uu_raw.get("advanced_flags") or {}).items()
                 if k not in RETIRED_UU_FLAGS}

    def _ut_out(ut_raw: dict | None, own_tier: str) -> dict:
        ut_raw = ut_raw or {}
        return {
            "mode":           ut_raw.get("mode",        "vanilla"),
            "vanilla_km_idx": ut_raw.get("vanilla_km_idx"),
            "name":           ut_raw.get("name",        ""),
            "description":    ut_raw.get("description", ""),
            "cost":           _cost_dict(ut_raw.get("cost")),
            "time":           int(ut_raw.get("time") or 0),
            "effects": [_ut_effect(e, own_tier) for e in (ut_raw.get("effects") or [])
                        if isinstance(e, dict) and "id" in e],
            "custom_bonuses": custom_bonus.normalize(ut_raw.get("custom_bonuses")),
        }

    def _bonus_out(lst: list | None) -> list:
        out = []
        for b in (lst or []):
            if isinstance(b, dict) and "id" in b:
                out.append({"id": int(b["id"]), "multiplier": int(b.get("multiplier", 1))})
        return out

    raw_tree = draft.get("tree") or {}
    tree_out = {
        "units":     [int(x) for x in (raw_tree.get("units")     or [])],
        "buildings": [int(x) for x in (raw_tree.get("buildings") or [])],
        "techs":     [int(x) for x in (raw_tree.get("techs")     or [])],
    }

    raw_hero_d = draft.get("hero_unit") or {}
    if raw_hero_d and raw_hero_d.get("base_unit_id") is not None:
        hero_out: dict | None = {
            "base_unit_id": raw_hero_d["base_unit_id"],
            "name":         raw_hero_d.get("name", ""),
            "description":  raw_hero_d.get("description", ""),
            "overrides":    raw_hero_d.get("overrides", {}),
            "flags":        raw_hero_d.get("flags", {}),
        }
    else:
        hero_out = None

    uu_out: dict = {
        "km_idx":      uu_raw.get("km_idx"),
        "vanilla_id":  uu_raw.get("vanilla_id"),
        "name":        uu_raw.get("name",        ""),
        "description": uu_raw.get("description", ""),
        "overrides":   norm_uu_overrides(overrides),
        "advanced_flags": {k: v for k, v in adv_flags.items() if v is not None},
        "edits":       uu_raw.get("edits"),
    }
    elite_up = norm_elite_upgrade(uu_raw.get("elite_upgrade"))
    if elite_up:
        uu_out["elite_upgrade"] = elite_up
    if isinstance(uu_raw.get("appearance"), int):
        uu_out["appearance"] = uu_raw["appearance"]
        if uu_raw.get("keep_projectile") is True:
            uu_out["keep_projectile"] = True
        if wc := _civ_name(uu_raw.get("appearance_civ")):
            uu_out["appearance_civ"] = wc
    if uu_raw.get("no_elite") is True:
        uu_out["no_elite"] = True
    if isinstance(uu_raw.get("builds"), int) and uu_raw["builds"] >= 0:
        uu_out["builds"] = uu_raw["builds"]
    migrate_uu(uu_out)                                    # #202: the tree pane's edits

    schema: dict = {
        "format":         FORMAT_KEY,
        "schema_version": SCHEMA_VER,
        "_draftVer":      _DRAFT_VER,   # prevents stale builder.js migrations on reload

        "alias":       draft.get("alias",       ""),
        "tagline":     draft.get("tagline",      ""),
        "description": draft.get("description", ""),
        "share_description": (draft.get("share_description") or "").strip(),

        "architecture": draft.get("architecture", 2),
        "language":     draft.get("language",     0),
        # wonder_model / castle_model: canonical schema names (for build pipeline via to_draft).
        # wonder / castle:             wizard draft names (for direct localStorage load in browser).
        "wonder_model": draft.get("wonder",  -1),
        "castle_model": draft.get("castle",  -1),
        "wonder":       draft.get("wonder",  -1),
        "castle":       draft.get("castle",  -1),
        "emblem":       draft.get("emblem",  ""),

        "hero_unit":    hero_out,
        "unique_unit":  uu_out,
        "second_uu":    norm_second_uu(draft.get("second_uu")),
        "donjon_uu":    norm_donjon_uu(draft.get("donjon_uu")),

        "bonuses":      _bonus_out(draft.get("bonuses")),
        "custom_bonuses": custom_bonus.normalize(draft.get("custom_bonuses")),
        "team_bonuses": _bonus_out(draft.get("team_bonuses")),
        "custom_team_bonuses": custom_bonus.normalize(draft.get("custom_team_bonuses")),

        "castle_ut":    _ut_out(draft.get("castle_ut"), "castle"),
        "imperial_ut":  _ut_out(draft.get("imperial_ut"), "imperial"),

        "tree": tree_out,
        "tree_version": draft.get("tree_version"),
        "long_range_ship":         draft.get("long_range_ship"),
        "long_range_ship_elite":   draft.get("long_range_ship_elite", True),
        "starting_scout":          draft.get("starting_scout"),
        "monk_skin":               draft.get("monk_skin"),
        "monastery_skin_building": draft.get("monastery_skin_building"),
        "waypoint_flag":           draft.get("waypoint_flag"),
        # DAT civ indexes whose Trade Cart / King / Villager are copied (#157; civ_appender.UNIT_SKIN_AXES).
        "trade_cart_skin":        draft.get("trade_cart_skin"),
        "king_skin":              draft.get("king_skin"),
        "villager_skin":          draft.get("villager_skin"),
        "building_ages":           norm_building_ages(draft.get("building_ages")),   # #146

        "unit_edits":              norm_unit_edits(draft.get("unit_edits")),
        "tech_edits":              norm_tech_edits(draft.get("tech_edits")),
        "added_lines":             norm_added_lines(draft.get("added_lines")),
        "building_upgrades":       norm_building_upgrades(draft.get("building_upgrades")),
        "unit_overrides":          draft.get("unit_overrides",          []),
        "button_moves":            draft.get("button_moves",            []),
        "free_techs":              draft.get("free_techs",              []),
    }
    return schema


# ── Format detection ──────────────────────────────────────────────────────────

def norm_donjon_uu(raw) -> str | None:
    """When the Donjon trains the unique units (2.8.0): "feudal",
    "feudal_weaker", or None for the Castle Age (civ_appender.DONJON_UU_MODES)."""
    return raw if raw in ("feudal", "feudal_weaker") else None


def norm_elite_upgrade(raw) -> dict | None:
    """The Elite UU upgrade's custom cost and research time, or None if unset.

    {"cost": {"food", "wood", "stone", "gold"}, "time": seconds}.  Zero means
    "keep the game's", exactly as for the UT cost (civ_overrides.
    _set_tech_cost_time), so an all-zero entry is dropped rather than saved.
    Issue #68.
    """
    if not isinstance(raw, dict):
        return None

    def num(v):
        try:
            return max(0, int(float(v or 0)))
        except (TypeError, ValueError):
            return 0
    cost = raw.get("cost") if isinstance(raw.get("cost"), dict) else {}
    out = {"cost": {r: num(cost.get(r)) for r in ("food", "wood", "stone", "gold")},
           "time": num(raw.get("time"))}
    return out if out["time"] or any(out["cost"].values()) else None


# ── Building Age Art (#146) ──────────────────────────────────────────────────
#
# building_ages — which age's art the buildings wear in each age, as
# (Dark, Feudal, Castle, Imperial): a preset's name, or a custom list of four
# ages (1-4).  Any order works: it is art only, and HP still rises each age
# (civ_appender._apply_building_age_looks).  A custom list that is a preset is
# saved as the preset's name; every age its own is no choice at all.
BUILDING_AGE_LOOKS: dict[str, tuple[int, int, int, int]] = {
    "keep_dark":            (1, 1, 1, 1),
    "keep_feudal":          (1, 2, 2, 2),
    "keep_castle":          (1, 2, 3, 3),
    "feudal_from_start":    (2, 2, 2, 2),
    "castle_from_feudal":   (1, 3, 3, 3),
    "castle_from_start":    (3, 3, 3, 3),
    "imperial_from_castle": (1, 2, 4, 4),
    "imperial_from_feudal": (1, 4, 4, 4),
    "imperial_from_start":  (4, 4, 4, 4),
}
_EVERY_AGE_OWN = (1, 2, 3, 4)
_AGE_WORDS = ("Dark", "Feudal", "Castle", "Imperial")


def building_age_plan(option) -> tuple[int, int, int, int] | None:
    """The four ages' art for a building_ages value, or None for "change with
    each age" (and anything unreadable)."""
    if isinstance(option, str):
        return BUILDING_AGE_LOOKS.get(option)
    if (isinstance(option, (list, tuple)) and len(option) == 4
            and all(isinstance(a, int) and not isinstance(a, bool) and 1 <= a <= 4 for a in option)):
        plan = tuple(option)
        return None if plan == _EVERY_AGE_OWN else plan
    return None


def norm_building_ages(raw):
    plan = building_age_plan(raw)
    if plan is None:
        return None
    return next((k for k, v in BUILDING_AGE_LOOKS.items() if v == plan), list(plan))


def building_ages_text(raw) -> str:
    """The choice in words, for the civ view and the Review step (builder.js
    _buildingAgesText says the same)."""
    plan = building_age_plan(raw)
    if plan is None:
        return ""
    preset = next((k for k, v in BUILDING_AGE_LOOKS.items() if v == plan), None)
    if preset is not None:
        return _BUILDING_AGES_PRESET_TEXT[preset]
    return "Buildings wear " + ", ".join(
        f"{_AGE_WORDS[a - 1]} Age art in the {_AGE_WORDS[i]} Age" for i, a in enumerate(plan) if a != i + 1
    ) + " (other ages their own)"


_BUILDING_AGES_PRESET_TEXT = {
    "keep_dark":            "Buildings keep their Dark Age look",
    "keep_feudal":          "Buildings keep their Feudal Age look",
    "keep_castle":          "Buildings keep their Castle Age look",
    "feudal_from_start":    "Buildings have their Feudal Age look from the start",
    "castle_from_feudal":   "Buildings have their Castle Age look from the Feudal Age",
    "castle_from_start":    "Buildings have their Castle Age look from the start",
    "imperial_from_castle": "Buildings have their Imperial Age look from the Castle Age",
    "imperial_from_feudal": "Buildings have their Imperial Age look from the Feudal Age",
    "imperial_from_start":  "Buildings have their Imperial Age look from the start",
}


# ── Tech-tree edits (the tree page's side panel) ─────────────────────────────
#
# unit_edits — {unit id: fields}, written straight onto the civ's own copy of
#   the unit (civ_overrides._apply_unit_edits), so they cost no effect commands.
#   A cost is the COMPLETE spendable cost: unlisted or 0 resources are not
#   charged.  Cost and train time flow down the unit's upgrade line.
# tech_edits — {tech id: {"cost": {...}, "time": s}}, applied as multiply
#   "ghost" commands, since a tech is shared by every civ.
#
# Each field is clamped to what its DAT field holds; anything unreadable is
# dropped rather than guessed at.

_SHORT = 32767
# What a switching unit's other form may set of its own (#155): how it fights.
FORM_FIELDS = ("attack", "range", "min_range", "reload", "attack_delay")
_UNIT_EDIT_FIELDS: dict[str, tuple[type, float, float]] = {
    "hp":     (int,   1,   _SHORT),
    "attack": (int,   0,   _SHORT),
    # Armour can be negative: the Dark Age House has -2 melee.
    "melee":  (int,   -_SHORT, _SHORT),
    "pierce": (int,   -_SHORT, _SHORT),
    "range":  (float, 0,   100),
    "reload": (float, 0.1, 100),
    "min_range": (float, 0, 100),        # #135
    # Chance a shot hits, percent (#189; the Archer's 80, Thumb Ring's 100).
    "accuracy": (int, 0, 100),
    # How fast its shot flies (#181; an arrow's 7, a Mangonel's rock 4.5).
    # On a projectile of its own (civ_overrides.write_projectile_speed).
    "proj_speed": (float, 0.5, 50),
    # More damage the more hurt the target, as the Kona and War Dog deal (#193):
    # the most it adds, percent (theirs 100).  0 takes it away.
    "injured_bonus": (int, 0, 300),
    # Seconds into the attack animation before the shot (#148; Archer 0.35).
    "attack_delay": (float, 0, 10),
    # Melee damage reflected, percent (#138; Lamellar Armor's 25).
    "reflect": (float, 0, 100),
    # Seconds before a Monk can convert it (#139; the War Elephant's 2).
    "convert_resist": (float, 0, 100),
    # A charge (#137), as the unique unit's: bonus damage and energy back per
    # second (the Comitatenses' 5 and 0.25), or a dodge's seconds per charge.
    "charge_pool": (float, 1, 1000),
    "charge_rate": (float, 0.01, 100),
    "defense_recharge": (float, 0.5, 600),
    "defense_stored": (int, 1, 100),          # the most a dodge holds (#158)
    "speed":  (float, 0,   10),
    "los":    (float, 0,   100),
    "train":  (int,   1,   _SHORT),
    # Population taken: 0.5 as the Karambit Warrior, 2 as the Sannahya (#121).
    "pop":    (float, 0,   100),
}
_RESOURCES = ("food", "wood", "stone", "gold")

# Stats a unit gains on reaching each age (#160): "+X per age reached", as the
# game's own Scout and Camel Scout grow (tech 20 "Auto upgrade Scout Feudal
# Age" adds attack, speed and line of sight).  Written by
# civ_overrides.write_age_gains.
AGE_GAIN_FIELDS: dict[str, tuple[type, float, float]] = {
    "hp": (int, 1, 1000), "attack": (int, 1, 50), "melee": (int, 1, 20), "pierce": (int, 1, 20),
    "range": (int, 1, 5), "los": (int, 1, 10),
}


# Resources a building takes in (#165): the villager jobs whose drop-off
# list (unit.bird.drop_sites) it joins — how the game's own Folwark, Mule Cart
# and Settlement are drop-offs.  civ_overrides.write_drop_off.
DROP_OFF_JOBS: dict[str, tuple[str, ...]] = {
    "food": ("farmer", "forager", "hunter", "shepherd", "herder", "fisherman"),
    "wood": ("lumberjack",),
    "gold": ("gold_miner", "pearler"),
    "stone": ("stone_miner",),
}


def norm_age_gains(raw) -> dict:
    """{stat: amount} gained at each of Feudal, Castle and Imperial; empty or
    unreadable stats are dropped."""
    if not isinstance(raw, dict):
        return {}
    return {f: v for f, (kind, lo, hi) in AGE_GAIN_FIELDS.items()
            if raw.get(f) is not None and (v := _num(raw[f], kind, 0, hi)) and v >= lo}


def _civ_name(v) -> str:
    """A civ's name as a look names it (a skin's, an appearance's), or ""."""
    return "".join(c for c in v if c.isprintable()).strip()[:40] if isinstance(v, str) else ""


def _num(v, kind, lo, hi):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x or x in (float("inf"), float("-inf")):
        return None
    x = min(max(x, lo), hi)
    return int(round(x)) if kind is int else round(x, 3)


def _norm_cost(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    out = {r: _num(raw.get(r) or 0, int, 0, _SHORT) for r in _RESOURCES}
    return {r: (v or 0) for r, v in out.items()}


def _id_key(k) -> str | None:
    try:
        i = int(k)
    except (TypeError, ValueError):
        return None
    return str(i) if i >= 0 else None


UNIT_NAME_MAX = 40


def norm_unit_name(raw) -> str:
    """A unit's new name: one line, no control characters, at most 40 long."""
    if not isinstance(raw, str):
        return ""
    text = " ".join("".join(c if c.isprintable() else " " for c in raw).split())
    return text[:UNIT_NAME_MAX].strip()


def norm_class_map(raw) -> dict:
    """{"<armour class>": amount} for bonus damage (civ_overrides.
    write_bonus_attacks): 0 removes the class.  Classes 3 and 4 are the unit's
    own pierce and melee ("attack", "melee", "pierce"), so they are left out."""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for c, a in raw.items():
        ck = _id_key(c)
        if ck is None or int(ck) in (3, 4):
            continue
        if (v := _num(a, int, 0, _SHORT)) is not None:
            out[ck] = v
    return out


def norm_armour_map(raw) -> dict:
    """{"<armour class>": amount | "immune"} (civ_overrides.write_armours).
    Unlike bonus damage, 0 is a value (the full bonus) and a negative one is
    allowed; "immune" removes the class.  3 and 4 are the melee and pierce
    armour stats, so they are left out."""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for c, a in raw.items():
        ck = _id_key(c)
        if ck is None or int(ck) in (3, 4):
            continue
        if a == "immune":
            out[ck] = "immune"
        elif (v := _num(a, int, -_SHORT, _SHORT)) is not None:
            out[ck] = v
    return out


# The unique unit's bonus damage and armour classes, per tier, in its
# overrides beside the stats.
UU_CLASS_OVERRIDES = {"bonus_base": norm_class_map, "bonus_elite": norm_class_map,
                      "armour_base": norm_armour_map, "armour_elite": norm_armour_map}


def norm_uu_overrides(raw) -> dict:
    """The unique unit's overrides with nulls dropped and its class maps cleaned."""
    out = {k: v for k, v in (raw or {}).items() if v is not None and not k.startswith("_")}
    for k, norm in UU_CLASS_OVERRIDES.items():
        if k in out:
            if m := norm(out[k]):
                out[k] = m
            else:
                del out[k]
    return out


# ── The unique unit's edits, as a tree unit's (#202) ─────────────────────────
# A unique unit is edited in the tech tree's own unit pane, one tier per tile:
# "edits": {"base": <unit edit>, "elite": <unit edit>}, each what
# norm_unit_edits keeps for one unit, built by the tree's own writers
# (civ_overrides._apply_unit_edits, keyed by the units' ids at build time).
# Its name, description, look (the base's; the Elite's own look is an edit),
# Elite upgrade, No Elite and traits keep their own keys.
UU_TIERS = ("base", "elite")
# The old Unique Unit step's per-tier boxes: overrides["<field>_base"|"_elite"].
_UU_OLD_STATS = ("hp", "attack", "melee", "pierce", "range", "min_range", "reload", "attack_delay",
                 "speed", "train", "pop", "reflect")
# Traits the tree pane has its own box for, written to both tiers as before.
_UU_OLD_FLAG_FIELDS = ("no_convert", "age_gains", "charge_pool", "charge_rate",
                       "defense_charge", "defense_recharge", "defense_stored")
# What a unique unit's tier edit leaves out: named, aged, placed elsewhere.
_UU_TIER_DROP = ("name", "age", "show_bonus", "also_at", "as_monk", "needs", "drop_off", "skin")


def norm_uu_edits(raw) -> dict:
    """{"base": {...}, "elite": {...}}, each cleaned as one unit edit."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for tier in UU_TIERS:
        e = norm_unit_edits({"0": raw.get(tier)}).get("0") or {}
        e = {k: v for k, v in e.items() if k not in _UU_TIER_DROP}
        if e:
            out[tier] = e
    return out


def migrate_uu(uu: dict) -> dict:
    """The unique unit with the old step's overrides, builds and pane-covered
    traits folded into its tier edits (an edit already there wins), and those
    old keys gone.  A saved civ, a KM import or a library unit keeps what it
    had; the build reads only the edits.  In place, and returns it."""
    if not isinstance(uu, dict):
        return uu
    edits = norm_uu_edits(uu.get("edits"))
    old = {}
    ov = norm_uu_overrides(uu.pop("overrides", None))
    for tier in UU_TIERS:
        sfx = f"_{tier}"
        e = {f: ov[f + sfx] for f in _UU_OLD_STATS if ov.get(f + sfx) is not None}
        if isinstance(ov.get(f"bonus{sfx}"), dict):
            e["bonus"] = ov[f"bonus{sfx}"]
        if isinstance(ov.get(f"armour{sfx}"), dict):
            e["armour"] = ov[f"armour{sfx}"]
        old[tier] = e
    # One cost for both tiers: the base's, which the Elite inherits.
    cost = {r: ov[f"cost_{r}"] for r in ("food", "wood", "stone", "gold") if ov.get(f"cost_{r}") is not None}
    if cost:
        old["base"]["cost"] = cost
    builds = uu.pop("builds", None)
    if isinstance(builds, int) and builds >= 0:
        old["base"]["builds"] = builds
    flags = uu.get("advanced_flags")
    if isinstance(flags, dict):
        moved = {f: flags.pop(f) for f in _UU_OLD_FLAG_FIELDS if flags.get(f) not in (None, False)}
        for f in _UU_OLD_FLAG_FIELDS:
            flags.pop(f, None)
        for tier in UU_TIERS:
            old[tier].update(moved)
        if not flags:
            uu.pop("advanced_flags", None)
    for tier in UU_TIERS:
        old[tier] = {**old[tier], **edits.get(tier, {})}
    edits = norm_uu_edits(old)
    if edits:
        uu["edits"] = edits
    else:
        uu.pop("edits", None)
    return uu


def norm_unit_edits(raw) -> dict:
    """{"<unit id>": {name, hp, attack, melee, pierce, range, reload, speed, los,
    train, cost: {food, wood, stone, gold}, bonus: {"<class>": amount},
    armour: {"<class>": amount | "immune"}, age: 1-4, skin: "<civ>", appearance: <unit id>}}."""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for k, e in raw.items():
        key = _id_key(k)
        if key is None or not isinstance(e, dict):
            continue
        clean: dict = {}
        name = norm_unit_name(e.get("name"))
        if name:
            clean["name"] = name
        for f, (kind, lo, hi) in _UNIT_EDIT_FIELDS.items():
            if e.get(f) is not None and (v := _num(e[f], kind, lo, hi)) is not None:
                clean[f] = v
        cost = _norm_cost(e.get("cost"))
        if cost is not None:
            clean["cost"] = cost
        # A look: another civ's version of the same unit (civ_overrides._apply_unit_skins).
        skin = e.get("skin")
        if isinstance(skin, str) and (skin := "".join(ch for ch in skin if ch.isprintable()).strip()[:40]):
            clean["skin"] = skin
        # Or another unit's look on it (the Crusader Knight on the Knight).
        if e.get("appearance") is not None and (look := _num(e["appearance"], int, 0, _SHORT)) is not None:
            clean["appearance"] = look
            # ...as one civ's version of that unit (#159: the Gastraphetoros).
            if wc := _civ_name(e.get("appearance_civ")):
                clean["appearance_civ"] = wc
            if e.get("keep_projectile") is True:          # #200: its own shot under the look
                clean["keep_projectile"] = True
        if e.get("no_convert") is True:
            clean["no_convert"] = True            # can't be converted (#139)
        # Its line also trains at these buildings (on the line's first unit;
        # added_lines.apply_also_train_at), and there at the Monastery counts
        # as Monks unless unticked (#154; only the opt-out is kept).
        if also := norm_also_at(e.get("also_at")):
            clean["also_at"] = also
            if e.get("as_monk") is False and 104 in also:
                clean["as_monk"] = False
        # Also needs a tech (#144), as the Hand Cannoneer needs Chemistry.
        if e.get("needs") is not None and (nd := _num(e["needs"], int, 0, _SHORT)) is not None:
            clean["needs"] = nd
        # The building a builder unit puts up (#194: the Serjeant's Donjon).
        if e.get("builds") is not None and (bd := _num(e["builds"], int, 0, _SHORT)) is not None:
            clean["builds"] = bd
        if e.get("defense_charge") in ("melee", "ranged"):
            clean["defense_charge"] = e["defense_charge"]       # a dodge (#137)
            clean.pop("charge_pool", None)                       # a unit has one charge
            clean.pop("charge_rate", None)
        # "Available from": the age it becomes available in (civ_overrides._apply_age_moves).
        if e.get("age") is not None and (a := _num(e["age"], int, 1, 4)) is not None:
            clean["age"] = a
            # #149: the move is listed among the civ bonuses in game unless
            # unticked ("Show as a civ bonus in-game"); only the opt-out is kept.
            if e.get("show_bonus") is False:
                clean["show_bonus"] = False
        if isinstance(e.get("drop_off"), list):
            if drop := [r for r in DROP_OFF_JOBS if r in e["drop_off"]]:
                clean["drop_off"] = drop          # a building takes these in (#165)
        if gains := norm_age_gains(e.get("age_gains")):
            clean["age_gains"] = gains
        if bonus := norm_class_map(e.get("bonus")):
            clean["bonus"] = bonus
        if armour := norm_armour_map(e.get("armour")):
            clean["armour"] = armour
        # #155: the other form's own combat stats (the Ratha's melee mode),
        # where the node's edits would reach it only as the same difference.
        if isinstance(e.get("form"), dict):
            form = {f: v for f in FORM_FIELDS if e["form"].get(f) is not None
                    and (v := _num(e["form"][f], *_UNIT_EDIT_FIELDS[f])) is not None}
            if form:
                clean["form"] = form
        if clean:
            out[key] = clean
    return out


def norm_tech_edits(raw) -> dict:
    """{"<tech id>": {"cost": {food, wood, stone, gold}, "time": seconds, "age": 1-4}}."""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for k, e in raw.items():
        key = _id_key(k)
        if key is None or not isinstance(e, dict):
            continue
        clean: dict = {}
        cost = _norm_cost(e.get("cost"))
        if cost is not None:
            clean["cost"] = cost
        if e.get("time") is not None and (t := _num(e["time"], int, 0, _SHORT)) is not None:
            clean["time"] = t
        if e.get("age") is not None and (a := _num(e["age"], int, 1, 4)) is not None:
            clean["age"] = a
            # #149: the move is listed among the civ bonuses in game unless
            # unticked ("Show as a civ bonus in-game"); only the opt-out is kept.
            if e.get("show_bonus") is False:
                clean["show_bonus"] = False
        if clean:
            out[key] = clean
    return out


# ── Added lines (the tree page's "+ Add Unit") ──────────────────────────────
#
# added_lines — [{id, building, base, role, appearance, description, tiers: [{age, name,
#   edits, upgrade, base?}]}].  A line is 1-4 tiers, each a copy of a unit — the
#   line's base, or a tier's own `base` (which the tiers after it continue) —
#   each in a later age than the one before; tier 1 is made available at its age,
#   every later tier has its own upgrade tech (cost/time in `upgrade`).  `edits`
#   is one unit_edits entry, and a tier's edit carries to the later tiers of the
#   same unit unless they set that field themselves (stats never fall back with
#   an upgrade); a tier that switches unit starts from that unit's own stats.
#   `role` is the AI's unit line it joins (a unitlines.json LineID, None = the
#   one holding the base unit).  Built by added_lines.apply_added_lines.

ADDED_LINE_BUILDINGS = (12, 87, 101, 49, 45, 104, 109, 82, 1251, 1665)  # Barracks .. Castle, Krepost, Donjon (2.8.0)
# A building that is another one upgraded trains on that one's slots: the
# Fortified Church is the Monastery (#186), the Harbor the Dock (2.8.0), so a
# line or "Also train at" the editor puts there is kept as the other's.
TRAINS_AS = {1806: 104, 1189: 45}
ADDED_LINE_MAX_TIERS = 4
ADDED_LINE_DESC_MAX = 300


def norm_building_upgrades(raw) -> list:
    """[{id, age, cost: {...}, time}] — the game's own building upgrades a tree
    "+" added (added_lines.BUILDING_UPGRADES: Revetments, #141; Fort Walls).  An unknown
    id is dropped; age, cost and time fall back to the catalog's."""
    from added_lines import BUILDING_UPGRADES
    out, seen = [], set()
    for e in raw if isinstance(raw, list) else []:
        spec = BUILDING_UPGRADES.get(e.get("id")) if isinstance(e, dict) else None
        if spec is None or e["id"] in seen:
            continue
        seen.add(e["id"])
        age = _num(e.get("age"), int, 1, 4)
        time = _num(e.get("time"), int, 1, _SHORT)
        cost = _norm_cost(e.get("cost")) if isinstance(e.get("cost"), dict) else None
        if cost is not None:
            cost = {r: v for r, v in cost.items() if v}       # a tech has three cost slots
        out.append({"id": e["id"], "age": age or spec["age"],
                    "cost": cost if cost is not None else dict(spec["cost"]),
                    "time": time or spec["time"]})
    order = list(BUILDING_UPGRADES)                       # one that comes after another builds after it
    return sorted(out, key=lambda e: order.index(e["id"]))


def norm_added_lines(raw) -> list:
    out: list = []
    if not isinstance(raw, list):
        return out
    seen: set[int] = set()
    for line in raw:
        if not isinstance(line, dict):
            continue
        lid = _num(line.get("id"), int, 1, 1_000_000)
        building = _num(line.get("building"), int, -1, _SHORT)
        building = TRAINS_AS.get(building, building)
        base = _id_key(line.get("base"))
        if lid is None or lid in seen or building not in ADDED_LINE_BUILDINGS or base is None:
            continue
        # An extension: its tiers upgrade on from this unit (Halberdier ->
        # Elite Halberdier), rather than starting a line of their own.
        frm = _id_key(line.get("from")) if line.get("from") is not None else None
        # A replacement: the unit a vanilla upgrade gives (Paladin) becomes this
        # line's tier 1 (Savar), its upgrade the vanilla one.  Later tiers are
        # our own upgrades, as an added line's (Heavy Pikeman for the
        # Halberdier, then a custom Halberdier after it).
        rep = _id_key(line.get("replaces")) if line.get("replaces") is not None else None
        if rep is not None:
            frm = None
        tiers: list = []
        for t in line.get("tiers") or []:
            if not isinstance(t, dict) or len(tiers) == ADDED_LINE_MAX_TIERS:
                continue
            age = _num(t.get("age"), int, 1, 4)
            # Ages never go back; two tiers may share one (Cavalier and Paladin
            # are both Imperial) — an age has two rows on the tree, so no third.
            if age is None or (tiers and age < tiers[-1]["age"]) \
                    or (len(tiers) >= 2 and tiers[-2]["age"] == age):
                continue
            tier: dict = {"age": age, "name": norm_unit_name(t.get("name"))}
            # This tier's own unit (Berserk -> Elite Berserk after a Norse
            # Warrior); without one it continues the unit of the tier before.
            # Tier 1's unit is the line's base.
            if tiers and t.get("base") is not None and (own := _id_key(t["base"])) is not None:
                tier["base"] = int(own)
            if t.get("appearance") is not None and (wear := _id_key(t["appearance"])) is not None:
                tier["appearance"] = int(wear)           # this tier's own look (else the line's)
                if wc := _civ_name(t.get("appearance_civ")):
                    tier["appearance_civ"] = wc          # one civ's version of it (#159)
            # A Monk tier's look: a Monk skin (civ_appender.MONK_SKIN_OPTIONS
            # value — a civ index or a scenario priest's unit id), #139.
            if t.get("monk_skin") is not None and (ms := _num(t["monk_skin"], int, 1, _SHORT)) is not None:
                tier["monk_skin"] = ms
            edits = norm_unit_edits({"0": dict(t.get("edits") or {}, name=None, age=None, skin=None, also_at=None)}).get("0")
            if edits:
                tier["edits"] = edits
            if tiers or frm is not None:                 # a new line's tier 1 has no upgrade
                up = norm_tech_edits({"0": t.get("upgrade") or {}}).get("0")
                if up:
                    tier["upgrade"] = up
            tiers.append(tier)
        if not tiers:
            continue
        # unitlines.json's LineIDs are -400..-199; anything else is no role, not
        # the nearest real line (clamping 7 to -199 would join an unrelated one).
        role = _num(line.get("role"), int, -_SHORT, _SHORT) if line.get("role") is not None else None
        role = role if role is not None and -400 <= role <= -199 else None
        look = _id_key(line.get("appearance")) if line.get("appearance") is not None else None
        # A Chronicles civ's version of the unit (#145): its art and names on
        # every tier, as a tree node's "skin" (the Achaemenids' Bowman).
        skin = line.get("skin")
        skin = "".join(c for c in skin if c.isprintable()).strip()[:40] if isinstance(skin, str) else ""
        seen.add(lid)
        desc = line.get("description")
        desc = " ".join("".join(c if c.isprintable() else " " for c in desc).split())[:ADDED_LINE_DESC_MAX] \
            if isinstance(desc, str) else ""
        out.append({"id": lid, "building": building, "base": int(base), "role": role,
                    "appearance": int(look) if look is not None else None,
                    "description": desc, "tiers": tiers})
        if frm is not None:
            out[-1]["from"] = int(frm)
        if rep is not None:
            out[-1]["replaces"] = int(rep)
        if skin:
            out[-1]["skin"] = skin
        if look is not None and (wc := _civ_name(line.get("appearance_civ"))):
            out[-1]["appearance_civ"] = wc               # one civ's version of the look (#159)
        # Every tier fires its own unit's shot under a look of the other
        # ranged kind (#200: an archer line dressed as the Gastraphetoros).
        if line.get("keep_projectile") is True:
            out[-1]["keep_projectile"] = True
        # A Monastery line counts as Monks for HP, speed and armour unless
        # unticked (#154); only the opt-out is saved.
        if line.get("as_monk") is False:
            out[-1]["as_monk"] = False
        # "Also train at": the same units from more buildings, Anarchy-style.
        if frm is None and rep is None and (also := norm_also_at(line.get("also_at"), building)):
            out[-1]["also_at"] = also
    return out


# "Also train at" — the buildings that train a unit besides its own, as the
# Huskarl is trained at the Barracks too.  The same unit, not a copy: one more
# train location (added_lines.apply_also_train_at).  Not the Castle: it takes
# one unit beside its unique unit (the user, 2026-11-13).
ALSO_AT_BUILDINGS = tuple(b for b in ADDED_LINE_BUILDINGS if b not in (82, 1251, 1665))


def norm_also_at(raw, home: int | None = None) -> list[int]:
    out: list[int] = []
    for b in raw if isinstance(raw, list) else []:
        try:
            b = int(b)
        except (TypeError, ValueError):
            continue
        b = TRAINS_AS.get(b, b)
        if b in ALSO_AT_BUILDINGS and b != home and b not in out:
            out.append(b)
    return out


def is_empireforge(data: dict) -> bool:
    """Return True for any Empire Forge format (current v2 or legacy v1)."""
    fmt = data.get("format", "")
    return fmt in (FORMAT_KEY, _FORMAT_KEY_V1)

def is_civbuilder_v1(data: dict) -> bool:
    """Backward-compat alias for build_all.py."""
    return is_empireforge(data)

def is_km_format(data: dict) -> bool:
    """Return True if data looks like a KrakenMeister civ JSON (no 'format' key)."""
    return not is_empireforge(data) and "bonuses" in data and isinstance(data.get("bonuses"), list)


# Tech-tree nodes KM's builder never offered, keyed tech → the node whose
# presence implies it.  A KM tree can't tick them, so their absence carries no
# intent — but the tree sweep reads absence as "unticked" (CLAUDE.md quirk 15)
# and disabled them for every imported civ.  Diffing KM's aoe2techtree data
# against _editor_nodes() gives 8 such techs.  Two are implied here:
#   35  Galleon — has no effect of its own since the naval rework, so the sweep
#       cannot tie it to the Galleon unit (442); KM civs with Galleons lost them.
#   906 Fishing Lines — added after KM; Gillnets (65) now requires it.
# Carvel Hull / Clinker Construction (907-910) are a per-civ naval choice, and
# Cranequins (1452) only touches the Mounted Crossbowman, which KM cannot pick.
#
# The build no longer needs this: civ_appender._apply_tree_wiring keeps the
# unticked prerequisites of every ticked node, for any format (2026-10-08).
# It remains for app.py's KM import, so the editor shows the imported tree
# as the build will make it.
KM_IMPLIED_TECHS: dict[int, tuple[str, int]] = {
    35:  ("units", 442),
    906: ("techs", 65),
}


def km_implied_techs(units, techs) -> set[int]:
    """Techs a KM tree implies but could not express.  See KM_IMPLIED_TECHS."""
    have = {"units": set(units), "techs": set(techs)}
    return {tid for tid, (kind, node) in KM_IMPLIED_TECHS.items()
            if node in have[kind]}
