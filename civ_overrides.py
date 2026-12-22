"""
civ_overrides.py — Post-apply_civ DAT patches for civbuilder_v1 civ defs.

Extracted from wizard_build.py into a standalone module so both wizard_build
and build_all can import them without creating a circular dependency.

Two public functions:
  _override_ut_costs(dat, civ_result, draft)
  _apply_uu_overrides(dat, slot, uu_info, draft)

Both accept the wizard draft dict OR a civbuilder_v1-to_draft()-converted dict
since they share the same key schema.  KM-format civ_defs have none of these
keys so both functions are safe no-ops when called on them.
"""

import math
from copy import deepcopy
import re

from genieutils.effect import Effect, EffectCommand
from genieutils.tech import ResearchLocation, ResearchResourceCost, Tech

from civ_schema import norm_elite_upgrade
from civ_appender import (HERO_POOL_OFFSET, _campaign_sid,
                          format_unit_tooltip_help, format_unit_extended_tooltip)


# ── UT cost / time override ───────────────────────────────────────────────────

def _override_ut_costs(dat, civ_result: dict, draft: dict) -> None:
    """
    After apply_civ creates Castle/Imperial UT techs, patch their costs and
    research time from the wizard draft (or civbuilder_v1 converted draft) —
    and the Elite unique-unit upgrade's, from unique_unit.elite_upgrade.
    """
    for draft_key, result_key in (
        ("castle_ut",  "castle_ut_tech_id"),
        ("imperial_ut","imp_ut_tech_id"),
    ):
        ut_data = draft.get(draft_key) or {}
        if not ut_data:
            continue
        tech_id = civ_result.get(result_key)
        if tech_id is None or tech_id >= len(dat.techs):
            continue

        _set_tech_cost_time(dat.techs[tech_id], ut_data.get("cost"), ut_data.get("time"))

    # The Elite UU upgrade (#68).  km_uu_elite_tech_id is this civ's own copy of
    # the upgrade tech — for a vanilla UU too (Teutonic Knight: 364 -> 1514) —
    # so changing it touches no other civ.
    elite_up = norm_elite_upgrade((draft.get("unique_unit") or {}).get("elite_upgrade"))
    elite_tid = civ_result.get("km_uu_elite_tech_id")
    if elite_up and isinstance(elite_tid, int) and 0 <= elite_tid < len(dat.techs):
        _set_tech_cost_time(dat.techs[elite_tid], elite_up["cost"], elite_up["time"])
    if (draft.get("unique_unit") or {}).get("no_elite"):
        switch_off_tech(dat, civ_result.get("civ_index"), elite_tid, "the Elite unique unit")


def _own_elite_upgrade_strings(dat, slot: int, civ_result: dict, uu_info: dict | None) -> int:
    """Give a renamed unique unit's Elite upgrade its own string id (qa_38).

    A renamed vanilla unique unit, a KM-custom one and the second unique unit
    all point their private Elite upgrade at the Elite unit's ids, so the
    research button showed the unit's "Create Elite X, Costs: <the unit's>"
    hover.  The game keeps them apart: 28386 "Upgrade to <b>Elite Huskarl<b>
    (<cost>)" for the tech, 26454 "Create <b>Elite Huskarl<b> (<cost>)" for
    the unit, each drawn with its own price.  The tech moves to a tree-editor
    id with that "Upgrade to" text (added_lines' upgrade techs do the same),
    into extra_tech_strings, which all three routes write.  Returns how many."""
    from civ_appender import (_OWN_STRING_NAMES, _creation_sid, _display_name, _editor_sid, _help_sid)
    from build_civ import uu_owns_strings
    from build_all import _kv_text
    units = dat.civs[slot].units
    pairs = [((uu_info or {}).get("unit_id"), (uu_info or {}).get("elite_id"), civ_result.get("km_uu_elite_tech_id"))]
    if second := civ_result.get("second_uu"):
        pairs.append((second.get("unit_id"), second.get("elite_id"), second.get("elite_tech")))
    name = lambda u: _OWN_STRING_NAMES.get(u.language_dll_name) or _display_name(u.language_dll_name, u.name)   # noqa: E731
    out = civ_result.setdefault("bonus_results", {}).setdefault("extra_tech_strings", [])
    n = 0
    for base, elite, tid in pairs:
        if not all(isinstance(x, int) and x >= 0 for x in (base, elite, tid)) or base == elite:
            continue
        if not (tid < len(dat.techs) and elite < len(units) and units[elite] is not None):
            continue
        tech, eu = dat.techs[tid], units[elite]
        if tech.civ != slot or tech.language_dll_name != eu.language_dll_name \
                or not uu_owns_strings(eu.language_dll_name):
            continue
        sid = _editor_sid(dat)
        el, bn = _kv_text(name(eu)), _kv_text(name(units[base]))
        _OWN_STRING_NAMES[sid] = name(eu)
        tech.language_dll_name, tech.language_dll_description = sid, _creation_sid(sid)
        tech.language_dll_help, tech.language_dll_tech_tree = _help_sid(sid), -1
        out.append({"sid": sid, "name": el, "label": f"Upgrade to {el}",
                    "hover": f"Upgrade to <b>{el}<b> (<cost>)\\nUpgrades your {bn} to {el}."})
        n += 1
    return n


def switch_off_tech(dat, slot, tid, what: str) -> bool:
    """No `tid` for this civ (#179: a unique unit without its Elite): a
    type=102 in its tech-tree effect, its type=8 dropped first — a 102 doesn't
    undo an 8 (CLAUDE.md quirk 10).  The upgrade is this civ's own copy, so no
    other civ loses it."""
    if not (isinstance(slot, int) and isinstance(tid, int) and 0 <= tid < len(dat.techs)):
        return False
    tt = dat.effects[dat.civs[slot].tech_tree_id]
    tt.effect_commands = [c for c in tt.effect_commands if not (c.type == 8 and int(c.a) == tid)]
    if not any(c.type == 102 and int(c.d) == tid for c in tt.effect_commands):
        tt.effect_commands.append(EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(tid)))
    print(f"       No Elite: {what} (tech {tid}) switched off")
    return True


def _set_tech_cost_time(tech, cost: dict | None, time_val) -> None:
    """Write a player-set cost and research time onto a tech.

    Zero means "unset", not "free".  Nothing can currently express the
    difference: the wizard seeds a new UT with an all-zero cost, KM import
    emits zeros, and from_draft/to_draft both write `int(x or 0)` on every
    save round-trip.  Applying those zeros stripped the real cost and
    research time off a copied vanilla tech, so a KM-imported UT was free
    and instant.  Skipping them leaves what apply_civ produced — a vanilla
    copy keeps its own cost/time, a synthesised custom UT keeps
    _make_tech's free/60s default — which is right in both modes.
    A deliberately free UT stays inexpressible until normalize() can carry
    absent and zero apart (PLAN-canonical-schema, finding 5).

    The time lives on each ResearchLocation; genieutils' Tech has no
    research_time field.  This used to write `tech.research_time`, which
    Python accepted as a stray attribute and the DAT never saw, so every
    custom UT research time was silently ignored (found 2026-10-08).
    """
    if time_val is not None and int(time_val) > 0:
        for loc in tech.research_locations:
            if loc.location_id >= 0:            # -1 is an auto-fire placeholder
                loc.research_time = int(time_val)

    cost = cost or {}
    wanted = [(res_type, int(cost.get(res_name) or 0))
              for res_name, res_type in (("food", 0), ("wood", 1),
                                         ("stone", 2), ("gold", 3))]
    if any(amount > 0 for _, amount in wanted):
        slots = [ResearchResourceCost(type=res_type, amount=amount, flag=1)
                 for res_type, amount in wanted if amount > 0]
        while len(slots) < 3:
            slots.append(ResearchResourceCost(type=-1, amount=0, flag=0))
        tech.resource_costs = tuple(slots[:3])


# ── UU stat overrides + advanced flags ───────────────────────────────────────

_CASTLE_BUILDING     = 82
_KREPOST_BUILDING    = 1251
_CASTLE_BTN1_HOTKEY  = 16101   # Q key, Castle/Krepost button 1
_SECOND_UU_BUTTON, _SECOND_UU_HOTKEY = 4, 16730   # civ_appender.SECOND_UU_BUTTON / _HOTKEY


def _refresh_uu_tooltips(dat, slot: int, civ_result: dict | None) -> None:
    """Re-render the KM-custom UU's Castle tooltips from the unit's CURRENT stats.

    apply_civ builds these strings while it is still assembling the civ, which
    is before _apply_uu_overrides has touched the unit — so a UU with a cost or
    stat override published the preset numbers and the user's own values showed
    up nowhere (issue #34).  Re-rendering here is cheap and keeps one copy of
    the formatting logic, in civ_appender, rather than a second one per caller.

    No-op for vanilla KM UUs: those strings are written by the caller after this
    point and already read the overridden unit.
    """
    if not civ_result:
        return
    entries = (civ_result.get("bonus_results") or {}).get("extra_unit_strings") or []
    for ext in entries:
        regen = ext.get("regen")
        uid   = ext.get("unit_id")
        if not regen or uid is None:
            continue
        try:
            unit = dat.civs[slot].units[uid]
        except (IndexError, KeyError, TypeError):
            continue
        if unit is None:
            continue
        ext["help_text"] = format_unit_tooltip_help(
            unit, ext["name"], extra=regen.get("extra", ""))
        ext["ext_text"] = format_unit_extended_tooltip(
            unit, ext["name"], tag=regen.get("tag", ""), desc=regen.get("desc", ""))


_RES = {"food": 0, "wood": 1, "stone": 2, "gold": 3}
_SPENDABLE = set(_RES.values())


def _dominant_attack(u):
    cls4 = next((a for a in u.type_50.attacks if a.class_ == 4), None)
    cls3 = next((a for a in u.type_50.attacks if a.class_ == 3), None)
    return cls4 if (cls4 and (not cls3 or cls4.amount >= cls3.amount)) else cls3


def attack_delay(u, graphics) -> float | None:
    """Seconds from the start of the attack animation to the shot (#148), at
    game speed 1.0 as reload time is: frame_delay counts frames of the attack
    graphic, so it means nothing without that graphic's frame duration (the
    Archer's 15 frames x 0.023 s = 0.35 s; Cavalry Archer 35 x 0.026 = 0.91 s).
    None when the unit has no attack graphic to count in."""
    if u.type_50 is None or graphics is None:
        return None
    g = u.type_50.attack_graphic
    gr = graphics[g] if 0 <= g < len(graphics) else None
    if gr is None or not gr.frame_duration or not gr.frame_count:
        return None
    return round(u.type_50.frame_delay * gr.frame_duration, 3)


def attack_delay_max(u, graphics) -> float | None:
    """The longest delay its attack animation can hold: its last frame."""
    if attack_delay(u, graphics) is None:
        return None
    gr = graphics[u.type_50.attack_graphic]
    return round((gr.frame_count - 1) * gr.frame_duration, 3)


def write_attack_delay(u, graphics, secs: float) -> None:
    """The shot `secs` into the attack animation, in whole frames of it.  No
    vanilla effect writes attribute 41, so this is unit data only (the
    Mangudai's own 23 frames against the Cavalry Archer's 35); never past the
    animation's last frame."""
    if attack_delay(u, graphics) is None:
        return
    gr = graphics[u.type_50.attack_graphic]
    u.type_50.frame_delay = max(0, min(gr.frame_count - 1, round(float(secs) / gr.frame_duration)))


def write_unit_stats(u, stats: dict, graphics=None) -> None:
    """Write player-set stats onto one unit: hp, speed, range, min_range,
    reload, attack delay (with `graphics`), attack, melee, pierce, los, reflect
    (%), pop, train.  Absent (or None) means "keep the game's".
    Shared by the unique unit's overrides and the tech tree's unit edits."""
    stats = {k: v for k, v in stats.items() if v is not None}

    if "attack_delay" in stats and graphics is not None:
        write_attack_delay(u, graphics, stats["attack_delay"])

    if "hp" in stats:
        u.hit_points = int(stats["hp"])

    if "speed" in stats:
        u.speed = float(stats["speed"])

    if "los" in stats:
        u.line_of_sight = float(stats["los"])

    if u.type_50 is not None:
        # Each stat has a real field and a displayed one, and KM writes both.
        # Writing only the displayed reload left the unit attacking at its
        # vanilla speed (issues #98, #104); only max_range left the tooltip
        # on the old range.
        if "range" in stats:
            u.type_50.max_range = u.type_50.displayed_range = float(stats["range"])

        if "reload" in stats:
            u.type_50.reload_time = u.type_50.displayed_reload_time = float(stats["reload"])

        # #135.  Minimum range has no displayed copy: the panel reads min_range.
        # Only on a unit with a range — a melee unit given one couldn't strike.
        if "min_range" in stats and u.type_50.max_range > 0:
            u.type_50.min_range = float(stats["min_range"])
        # #189.  No displayed copy; a ranged unit only, as the card's.
        if "accuracy" in stats and u.type_50.max_range > 0:
            u.type_50.accuracy_percent = int(stats["accuracy"])

        # #138.  Melee damage reflected, in percent; the field is a fraction,
        # as Lamellar Armor ADDs 0.25 to attribute 118 for 25%.
        if "reflect" in stats:
            u.type_50.damage_reflection = float(stats["reflect"]) / 100.0

        if "attack" in stats:
            v = int(stats["attack"])
            u.type_50.displayed_attack = v
            dominant = _dominant_attack(u)
            if dominant:
                dominant.amount = v
            elif u.type_50.attacks:
                u.type_50.attacks[0].amount = v

        if "melee" in stats:
            v = int(stats["melee"])
            for a in u.type_50.armours:
                if a.class_ == 4:
                    a.amount = v
                    break
            u.type_50.displayed_melee_armour = v

        if "pierce" in stats:
            v = int(stats["pierce"])
            for a in u.type_50.armours:
                if a.class_ == 3:
                    a.amount = v
                    break
            if u.creatable:
                u.creatable.displayed_pierce_armour = v

    # #139.  Seconds a Monk needs before it can convert this unit, both ends
    # of the window, as the game's War Elephant (2 and 2); "can't be
    # converted" is both at 32767, the unique unit's trait.
    if u.creatable is not None:
        if "convert_resist" in stats:
            u.creatable.min_conversion_time_mod = u.creatable.max_conversion_time_mod = float(stats["convert_resist"])
        if stats.get("no_convert"):
            u.creatable.min_conversion_time_mod = u.creatable.max_conversion_time_mod = 32767.0

    if "pop" in stats:
        write_unit_pop(u, float(stats["pop"]))

    # A charge attack or a dodge on any unit (#137), as the unique unit's.
    if stats.get("charge_pool") is not None or stats.get("defense_charge"):
        write_charge(u, stats)

    if "train" in stats and u.creatable:
        # train_time is a field of each TrainLocation, not of the unit, so a
        # UU that trains in more than one building has one copy per slot.
        # Writing only [0] left the Anarchy Barracks slot and the Krepost
        # slot on the vanilla time while the Castle showed the override
        # (issue #29).  apply_civ appends those extra slots before we run,
        # so every one of them is already here.
        for tl in u.creatable.train_locations:
            tl.train_time = int(stats["train"])


def write_unit_cost(u, cost: dict, label: str = "unit") -> None:
    """Make {food, wood, stone, gold} the unit's complete spendable cost.

    `resource_costs` is a fixed 3-slot tuple, and most trainable units spend
    one slot on population (type 4, flag 0), which leaves room for just TWO
    spendable resources.  The old code merged into whatever slots happened to
    be free, so asking a Samurai (food + gold + population — all three slots
    full) for wood silently dropped the wood and left the vanilla cost intact
    (issue #35).

    The cost is therefore read as the complete spendable cost, not as a patch
    over the vanilla one: "wood 65, gold 30" means the unit costs 65 wood and
    30 gold, with the unmentioned food gone.  Non-spendable slots (population,
    and the rarer 214/215/501/514 counters) are preserved.  Writing the slots
    directly can retype them, which an EC_SET cannot (CLAUDE.md quirk 14).
    """
    if not u.creatable:
        return
    _NAME  = {v: k for k, v in _RES.items()}
    wanted = [(_RES[r], int(a)) for r, a in sorted(cost.items(), key=lambda kv: _RES[kv[0]])
              if r in _RES and int(a or 0) > 0]
    rc = u.creatable.resource_costs
    free = [i for i, s in enumerate(rc) if s.type in _SPENDABLE or s.type == -1]

    if len(wanted) > len(free):
        dropped = ", ".join(f"{_NAME[t]} {a}" for t, a in wanted[len(free):])
        print(f"       WARNING: {label} cost needs {len(wanted)} resource "
              f"slots but only {len(free)} are spendable (a unit has 3 slots "
              f"total and this one reserves "
              f"{len(rc) - len(free)} for population) — dropped: {dropped}")

    for i, (res_type, amount) in zip(free, wanted):
        rc[i].type   = res_type
        rc[i].amount = amount
        rc[i].flag   = 1
    for i in free[len(wanted):]:          # clear any slot we no longer use
        rc[i].type   = -1
        rc[i].amount = 0
        rc[i].flag   = 0


def _apply_uu_overrides(dat, slot: int, uu_info: dict | None, draft: dict,
                        key: str = "unique_unit", button: int = 1, civ_result: dict | None = None) -> None:
    """
    Apply wizard stat overrides and advanced flags to UU unit objects in the DAT.
    Called after apply_civ so the base unit data is already in place.

    Always forces vanilla UUs to Castle btn1 so they don't conflict with the
    existing militia/other unit lines at their native Barracks/Stable/etc. buttons.
    KM-custom UUs are already placed at Castle by append_km_custom_uu, so the
    train_location guard is a no-op for them.
    """
    if uu_info is None:
        return
    # #202: an old civ's overrides as tier edits, whichever door it came in by.
    from civ_schema import migrate_uu
    from copy import deepcopy
    uu = migrate_uu(deepcopy(draft.get(key) or {}))
    # Every read below is a membership test ("cost_food" in overrides), which an
    # explicit null passes before reaching int(None).  to_draft strips nulls, so
    # the wizard door could never hit that; the upload door hands us the raw
    # schema, which keeps them — a hand-authored file with `"cost_food": null`
    # crashed the build.  Restore the absence == "no override" contract here so
    # both doors read the same thing.
    flags     = {k: v for k, v in (uu.get("advanced_flags") or {}).items() if v is not None}

    base_id  = uu_info.get("unit_id")
    elite_id = uu_info.get("elite_id")

    def _unit(uid):
        if uid is None:
            return None
        try:
            return dat.civs[slot].units[uid]
        except (IndexError, KeyError, TypeError):
            return None

    base_unit  = _unit(base_id)
    elite_unit = _unit(elite_id) if elite_id != base_id else None

    # Force any vanilla UU that naturally trains outside the Castle to Castle btn1.
    # This prevents button conflicts (e.g. militia line at Barracks btn1).
    for u in (base_unit, elite_unit):
        if u is None or not u.creatable or not u.creatable.train_locations:
            continue
        tl = u.creatable.train_locations[0]
        if tl.unit_id not in (_CASTLE_BUILDING, _KREPOST_BUILDING):
            tl.unit_id    = _CASTLE_BUILDING
            tl.button_id  = button
            tl.hot_key_id = _CASTLE_BTN1_HOTKEY if button == 1 else _SECOND_UU_HOTKEY

    # Its stats, cost, what it builds and the Elite's own look: the tree's own
    # writers, by the units' ids (#202).  Cost, train time and builds flow from
    # the base to the Elite there, as down any tree line.
    if tier_edits := _uu_tier_edits(uu, uu_info):
        _apply_unit_edits(dat, slot, {"unit_edits": tier_edits})
        _apply_unit_skins(dat, slot, {"unit_edits": tier_edits}, civ_result if civ_result is not None else {})

    if not flags:
        return

    tiers = [(base_unit, "_base"), (elite_unit, "_elite")]

    # ── Traits ──────────────────────────────────────────────────────────────
    # (Can't be converted, +X per age and the charges are the tree pane's
    # boxes now: civ_schema.migrate_uu moves an old civ's into its tier edits.)

    if flags.get("trample"):
        for u, _ in tiers:
            if u and u.type_50:
                u.type_50.blast_attack_level = 2
                if not u.type_50.blast_width:
                    u.type_50.blast_width = 0.5

    # DISABLED — this flag cannot be expressed in the DAT, and the previous
    # implementation reduced the unit to 1 damage against everything.
    #
    # It replaced the unit's Base Melee/Base Pierce attacks with a single attack
    # on armour class 50.  **No unit in the game has armour class 50** (checked:
    # 0 of 421 trainable attacking units), and the damage formula is
    #     dmg = max( Σ max(At_i − Ar_i, 0), 1 )
    # where a missing armour class on the defender means Ar_i = the base armour
    # value, "almost always 1000" (UGC guide, damage_calculation.md).  So the one
    # remaining attack line resolved to max(25 − 1000, 0) = 0 and the unit dealt
    # the engine minimum of 1.  Confirmed in-game 2026-09-18 on a 25-attack
    # Janissary that was hitting for 1.
    #
    # There is no correct replacement available to us.  Armour class 31 looks
    # like a candidate (99.3% of units carry it, 96% at zero) but it is the
    # cavalry-vs-buildings class — every cavalry unit attacks it, and the only
    # non-zero holders are Castles, towers and Docks, so using it would give the
    # unit nothing and penalise it against exactly the targets it should beat.
    # And diffing the Leitis, the game's own armour-ignoring unit, against a
    # Knight across every scalar field on unit/type_50/creatable turns up only
    # graphics and stats — its behaviour is hardcoded in the engine by unit id,
    # not something the DAT can grant to an arbitrary unit.
    if flags.get("ignore_armor"):
        print("       WARNING: the unique unit's 'ignore armor' flag is not "
              "supported and was ignored. AoE2 has no data-level way to grant "
              "it — the unit keeps its normal attack. (The previous behaviour "
              "was worse: it reduced the unit to 1 damage.)")

    # Attack Ignores Armor, as the Leitis: Combat Ability (attribute 63, the
    # unit's break_off_combat) flag 1, "ignore melee and pierce armours of the
    # targeted unit".  Wootz Steel ADDs 1 to it for infantry and cavalry; a bit
    # OR here, so a unit that has the flag already keeps one.  The retired
    # "ignore_armor" above is a different key on purpose: it was ticked under
    # the broken version, and must not switch this on unasked.
    if flags.get("ignores_armor"):
        for u, _ in tiers:
            if u and u.type_50:
                u.type_50.break_off_combat = int(u.type_50.break_off_combat or 0) | 1
    # The other way (#210): a unit that ships with it (the Composite Bowman,
    # the Leitis) keeps it unless the box is unticked, which saves
    # "no_ignore_armor" — a separate key, as the schema drops False flags.
    elif flags.get("no_ignore_armor"):
        for u, _ in tiers:
            if u and u.type_50:
                u.type_50.break_off_combat = int(u.type_50.break_off_combat or 0) & ~1

    # On hit (#133): damage over time and a slow, the Liao Dao's and the White
    # Feather Guard's — a task on the unit (action 157) and Combat Ability bit
    # 128, from the start.  The bit wakes every such task on the unit, so a
    # card that waits (an age, a unique tech) to give it one comes on early.
    hits = []
    if flags.get("dot_damage"):
        hits.append(("dot", flags["dot_damage"], flags.get("dot_secs"), flags.get("dot_kind")))
    if flags.get("slow_pct"):
        hits.append(("slow", flags["slow_pct"], flags.get("slow_secs"), None))
    if hits:
        from civ_appender import add_stinger_task
        import custom_bonus
        for u, _ in tiers:
            if not (u and u.type_50 and u.bird):
                continue
            ca = int(u.type_50.break_off_combat or 0)
            if not ca & custom_bonus._STINGER_BIT and any(t.action_type == 157 for t in u.bird.tasks):
                print("       WARNING: the unique unit's on-hit trait also switches on an on-hit "
                      "card that waits for an age or a tech: it works from the start.")
                # ...whose ADD of the bit, on top of this one, would carry into
                # the next bit and switch both off (#201).
                from civ_appender import drop_ability_adds
                drop_ability_adds(dat, slot, u.id, custom_bonus._STINGER_BIT)
            for kind, value, secs, word in hits:
                hit = custom_bonus.norm_stinger(kind, value, secs, word)
                if hit:
                    add_stinger_task(dat, u, kind, hit["value"], hit["secs"])
            u.type_50.break_off_combat = ca | custom_bonus._STINGER_BIT

    # An aura (#167), as the KM era's Rajput (camel riders faster) and
    # Landsknecht (pikemen and hand gunners attack faster) had built in; on
    # nearby enemies too (#170).  The card aura's tasks and switch
    # (civ_appender.add_aura_tasks), from the start.
    import custom_bonus
    aura = custom_bonus.norm_aura(flags.get("aura"))
    if aura:
        from civ_appender import (_aura_template, _custom_bonus_resolver, add_aura_tasks, aura_aims,
                                  aura_string, aura_yield_to_cards, drop_dormant_auras)
        template = _aura_template(dat)
        line_of, resolve = _custom_bonus_resolver(dat, slot, draft)
        aims = aura_aims(custom_bonus._aura_target(aura["affects"]), line_of, resolve)
        if template is None or not aims:
            print("       WARNING: the unique unit's aura reaches nothing in this game — skipped")
        else:
            # Once per unit, shared with the card auras (civ_appender's
            # aura_sources), so a card's aura on this unit stays.
            cleared = getattr(dat, "_ef_aura_cleared", None)
            if cleared is None:
                cleared = dat._ef_aura_cleared = set()
            sid = aura_string(dat, slot, aura)
            for uid in dict.fromkeys(x for x in (base_id, elite_id) if x is not None):
                u = _unit(uid)
                if not (u and u.type_50 and u.bird):
                    continue
                if (slot, uid) not in cleared:
                    drop_dormant_auras(u)
                    cleared.add((slot, uid))
                n = len(u.bird.tasks)
                add_aura_tasks(u, template, aura, aims, sid)
                u.type_50.break_off_combat = int(u.type_50.break_off_combat or 0) | custom_bonus._AURA_BIT
                # A card's aura of the same stat (a unique tech's, say) takes
                # its place when the card's tech runs (#201): the card is the truth.
                if aura_yield_to_cards(dat, slot, uid, u.bird.tasks[n:]):
                    print("       ...and gives way to a card's aura of the same stat when that card's tech runs")
            print(f"       Unique unit aura: {custom_bonus.aura_text(aura)}")

    if flags.get("bonus_dmg_resist") is not None:
        pct = float(flags["bonus_dmg_resist"])
        resistance = max(0.0, min(1.0, 1.0 - pct / 100.0))
        for u, _ in tiers:
            if u and u.type_50:
                u.type_50.bonus_damage_resistance = resistance

    if flags.get("regen_hp"):
        regen_amount   = float(flags.get("regen_amount")   or 1)
        regen_interval = float(flags.get("regen_interval") or 5)
        regen_per_min  = (regen_amount / regen_interval) * 60.0
        tt_eff = dat.effects[dat.civs[slot].tech_tree_id]
        for uid in [base_id, elite_id]:
            if uid is not None:
                tt_eff.effect_commands.append(
                    EffectCommand(type=0, a=uid, b=-1, c=109, d=regen_per_min)
                )


# Defensive Charge: kind -> (charge type, charges stored, seconds per charge).
_DEFENSE_CHARGES = {"melee": (5, 1, 40.0), "ranged": (4, 5, 4.0)}


def write_charge(u, spec: dict) -> None:
    """A unit's charge, from a unique unit's flags or a tree unit edit (#137).

    Charge Attack is the Comitatenses / Coustillier charge: event 1 (attacking
    spends it), type 1 "attack charge", `charge_pool` the bonus damage at full
    charge, `charge_rate` the energy back per second.  This wrote type 2 until
    2026-10-08 — undocumented ("??? charge" in the UGC guide) and used by no
    vanilla unit.  Type 1 is not melee-only: Alexander's Mercenary Archer and
    Harald are ranged units that carry it.

    Defensive Charge (#125), as the game's own: type 5 "ignore melee attack" is
    the Iron Pagoda (1 stored, back every 40 s), type 4 "agility" the Shrivamsha
    Rider's projectile dodge (5 stored, one back every 4 s); `defense_recharge`
    the seconds per charge, `defense_stored` how many it holds at most (#158:
    the dodges in a row; max_charge, 1 and 5 in vanilla).  Charging is passive
    (event 0).  A unit has one
    charge, so a Defensive Charge wins over a Charge Attack in the same spec."""
    if u.creatable is None:
        return
    if spec.get("charge_pool") is not None:
        u.creatable.max_charge    = float(spec["charge_pool"])
        u.creatable.recharge_rate = float(spec.get("charge_rate") or 0.25)
        u.creatable.charge_event  = 1
        u.creatable.charge_type   = 1
    kind = spec.get("defense_charge")
    if kind in _DEFENSE_CHARGES:
        ctype, stored, secs = _DEFENSE_CHARGES[kind]
        secs = float(spec.get("defense_recharge") or secs)
        stored = int(spec.get("defense_stored") or stored)
        u.creatable.max_charge    = float(stored)
        u.creatable.recharge_rate = 1.0 / max(secs, 0.1)
        u.creatable.charge_event  = 0
        u.creatable.charge_type   = ctype


# ── Hero unit ─────────────────────────────────────────────────────────────────

_HERO_HP_FLOOR    = 300
_HERO_TRAIN_TIME  = 60
_HERO_COST_FOOD   = 500
_HERO_COST_GOLD   = 500

def _apply_hero_unit(dat, slot: int, draft: dict) -> None:
    """
    Enable and configure a hero unit for the civ.

    Standard defaults applied to every hero (matching Liu Bei / Three Kingdoms hero):
      - Castle btn 4 (placed by civ_appender._place_hero), 60 s train time
      - 500 Food / 500 Gold cost
      - 300 HP floor
      - hero_mode 1 (one-at-a-time + passive regen, Liu Bei pattern)
      - language_dll_creation / language_dll_help set explicitly on the unit
    Enhanced regen (draft flags.regen_hp): adds EC_SET attr 109 = 60 HP/min explicitly.
    User stat overrides are applied last and always win.
    """
    hero    = draft.get("hero_unit") or {}
    base_id = hero.get("base_unit_id")
    print(f"       Hero unit: hero_unit key present={bool(draft.get('hero_unit'))} base_unit_id={base_id!r}")
    if base_id is None:
        return

    unit_count = len(dat.civs[slot].units)
    if base_id >= unit_count:
        print(f"       Hero unit: base_unit_id={base_id} out of range (civ has {unit_count} units) — skipping")
        return
    unit = dat.civs[slot].units[base_id]
    if unit is None:
        print(f"       Hero unit: unit slot {base_id} is None — skipping")
        return

    print(f"       Hero unit: applying base_unit_id={base_id} ({getattr(unit, 'name', '?')!r})"
          f"  creatable={'yes' if unit.creatable else 'NO — will be invisible'}")

    tt_eff = dat.effects[dat.civs[slot].tech_tree_id]

    # Hide hero from tech tree panel in Castle Age.  The auto-fire imp_tech below
    # fires EC_ENABLE b=1 when Imperial Age is reached, showing it there and in the
    # Castle training panel.  Note: hero is NOT in tree[0], so no vanilla type=8
    # for it lands in the TT — the hero is not trainable until imp_tech fires.
    tt_eff.effect_commands.append(EffectCommand(type=2, a=base_id, b=0, c=-1, d=0.0))

    # Gate hero to Imperial Age (tech 103).  full_tech_mode=1 + repeatable=1 makes
    # this fire automatically (like km_custom_uu._make_avail_tech) without needing a
    # type=8 in the TT.  EC_ENABLE b=1 both shows the hero in the tech tree panel
    # and makes it appear in the Castle training panel.
    zero_costs = (
        ResearchResourceCost(type=-1, amount=0, flag=0),
        ResearchResourceCost(type=-1, amount=0, flag=0),
        ResearchResourceCost(type=-1, amount=0, flag=0),
    )
    # One-at-a-time enforcement (attributes 126 / 127).  This — NOT creatable.hero_mode —
    # is what caps a hero at a single live instance.  Vanilla effect 1066 "Liu Bei
    # (make avail)" consists of exactly these two commands and nothing else:
    #   attr 126 "Available Unit Flag"  = number of trainable units (1)
    #   attr 127 "Disabled Unit Flag"   = 1 disabled
    #                                     2 limited, CANNOT be retrained after death
    #                                     4 limited, CAN be retrained after death
    # Attribute 126 is only honoured once flag 2 or 4 is present on 127, so both
    # commands are required.  EC_ADD on 127 mirrors vanilla; unit.disabled is forced
    # to 0 below so the add lands on a clean base.
    imp_eff = Effect(
        name=f"__hero_imp_enable_{slot}",
        effect_commands=[
            EffectCommand(type=2, a=base_id, b=1,  c=-1,  d=0.0),    # EC_ENABLE — show in Castle panel
            EffectCommand(type=0, a=base_id, b=-1, c=126, d=1.0),    # EC_SET  — 1 trainable at a time
            EffectCommand(type=4, a=base_id, b=-1, c=127, d=4.0),    # EC_ADD  — limited, retrainable on death
        ],
    )
    new_eff_id = len(dat.effects)
    dat.effects.append(imp_eff)

    imp_tech = Tech(
        required_techs=(103, -1, -1, -1, -1, -1),   # 103 = Imperial Age
        resource_costs=zero_costs,
        required_tech_count=1,
        civ=slot,
        full_tech_mode=1,   # auto-fire when requirements met (no type=8 needed)
        language_dll_name=-1,
        language_dll_description=-1,
        effect_id=new_eff_id,
        type=0,
        icon_id=-1,
        language_dll_help=-1,
        language_dll_tech_tree=-1,
        name=f"__hero_imp_enable_{slot}",
        repeatable=1,   # matches km_custom_uu._make_avail_tech pattern
        research_locations=[ResearchLocation(location_id=-1, research_time=0, button_id=0, hot_key_id=-1)],
    )
    new_tech_id = len(dat.techs)
    dat.techs.append(imp_tech)
    print(f"       Hero unit: Imperial Age auto-fire enable tech id={new_tech_id} eff_id={new_eff_id}")

    # The hero used to share Castle button 2 with the Trebuchet, so this
    # disabled tech 256 (the Trebuchet's Imperial unlock) to make room — which
    # is why picking a hero cost the civ its Trebuchet.  The hero now trains on
    # button 4 (civ_appender._place_hero), so the Trebuchet stays (2026-10-05).

    # ── Language string DAT fields — assign a pool-allocated ID as language_dll_name
    # so wizard_build.py can write custom strings to it reliably.  Campaign heroes
    # carry their own (possibly 0 or campaign-specific) language_dll_name; we replace
    # it with a known-good CAMPAIGN_STRING_POOL entry in the 44000-range so the
    # +21000 Castle hover slot (65000-range, safe and overridable) works correctly.
    # Also sever the base_id/copy_id chain: campaign heroes point at a source unit,
    # making the engine show campaign bio text instead of our strings.
    hero_name_sid = _campaign_sid(HERO_POOL_OFFSET + slot)
    unit.base_id = base_id
    unit.copy_id = base_id
    # unit.enabled is deliberately left at its vanilla value (0 for every campaign
    # hero).  Liu Bei — the shipped one-at-a-time hero — is enabled=0 too; the cap
    # comes from attributes 126/127 in imp_eff above, not from the enabled flag.
    unit.disabled = 0   # clean base for the EC_ADD on attribute 127

    # Only claim the pool SIDs when the caller will actually write text to them.
    # The pool holds *existing* campaign strings, so repointing without writing
    # does not blank the name — it swaps the hero's name for whatever campaign
    # line happens to live at that id ("The English castle at Falkirk is no
    # more!").  An unnamed hero keeps its vanilla strings instead, which is
    # always a sane fallback.  wizard_build.py / app.py gate their string writes
    # on the same non-empty name, so the two stay in step.
    if (hero.get("name") or "").strip():
        unit.language_dll_name     = hero_name_sid
        unit.language_dll_creation = hero_name_sid + 1000
        unit.language_dll_help     = hero_name_sid + 100000
    else:
        print("       Hero unit: no name given — keeping vanilla strings "
              "(a pool SID with no text written shows campaign dialogue)")

    if unit.creatable:
        # ── Train location: placed by apply_civ (civ_appender._place_hero) ──
        # Castle button 4, or wherever the button planner moved it — button 2
        # is the Trebuchet's, and forcing it here took the Trebuchet away.
        # Only the train time is the hero's own default.
        if unit.creatable.train_locations:
            unit.creatable.train_locations[0].train_time = _HERO_TRAIN_TIME

        # ── Cost: 500 Food / 500 Gold ─────────────────────────────────────────
        rc = unit.creatable.resource_costs
        for rc_slot in rc:
            rc_slot.type   = -1
            rc_slot.amount = 0
            rc_slot.flag   = 0
        if len(rc) >= 1:
            rc[0].type = 0; rc[0].amount = _HERO_COST_FOOD; rc[0].flag = 1
        if len(rc) >= 2:
            rc[1].type = 3; rc[1].amount = _HERO_COST_GOLD; rc[1].flag = 1

        # ── hero_mode 1 = hero status: gold portrait border, passive regen, ──
        # conversion immunity.  It does NOT cap the unit count — that is the
        # 126/127 attribute pair in imp_eff.  creatable_type is left alone: it
        # is the unit's combat class (1 cavalry / 2 infantry / 3 archer / 5 monk)
        # and overwriting it breaks bonus-damage matchups for the chosen base.
        unit.creatable.hero_mode = 1
    else:
        print(f"       Hero unit: WARNING — unit {base_id} has no Creatable data; "
              "train location, cost, and hero_mode cannot be set. "
              "Choose a trainable military unit as the hero base.", flush=True)

    # ── HP floor ──────────────────────────────────────────────────────────────
    if unit.hit_points < _HERO_HP_FLOOR:
        unit.hit_points = _HERO_HP_FLOOR

    # ── Enhanced regen (optional) ─────────────────────────────────────────────
    flags = hero.get("flags") or {}
    if flags.get("regen_hp"):
        # 60 HP/min = 1 HP/sec, visibly stronger than the automatic hero regen
        tt_eff.effect_commands.append(
            EffectCommand(type=0, a=base_id, b=-1, c=109, d=60.0)
        )

    # ── Stat overrides (applied last — always win over defaults) ──────────────
    overrides = hero.get("overrides") or {}
    if overrides.get("hp") is not None:
        unit.hit_points = int(overrides["hp"])
    if overrides.get("speed") is not None:
        unit.speed = float(overrides["speed"])
    if unit.type_50 is not None:
        if overrides.get("attack") is not None:
            v = int(overrides["attack"])
            unit.type_50.displayed_attack = v
            cls4 = next((a for a in unit.type_50.attacks if a.class_ == 4), None)
            cls3 = next((a for a in unit.type_50.attacks if a.class_ == 3), None)
            dominant = cls4 if (cls4 and (not cls3 or cls4.amount >= cls3.amount)) else cls3
            if dominant:
                dominant.amount = v
        if overrides.get("melee_armor") is not None:
            v = int(overrides["melee_armor"])
            unit.type_50.displayed_melee_armour = v
            for a in unit.type_50.armours:
                if a.class_ == 4:
                    a.amount = v
                    break
        if overrides.get("pierce_armor") is not None:
            v = int(overrides["pierce_armor"])
            if unit.creatable:
                unit.creatable.displayed_pierce_armour = v
            for a in unit.type_50.armours:
                if a.class_ == 3:
                    a.amount = v
                    break
    if overrides.get("train_time") is not None and unit.creatable:
        if unit.creatable.train_locations:
            unit.creatable.train_locations[0].train_time = int(overrides["train_time"])
    # #177: range, rate of fire, accuracy and sight, written as the tree editor's
    # unit values are (real and displayed range and reload both).
    more = {k: overrides[k] for k in ("range", "reload", "accuracy", "los") if overrides.get(k) is not None}
    if more:
        write_unit_stats(unit, more, dat.graphics)


# ── Tech-tree edits (the tree page's side panel) ─────────────────────────────

# Age-ups swap every building for its next-age unit (Barracks 12 -> 498 -> 132
# -> 20) by EC_UPGRADE, so an edit on the node id alone is gone at Feudal.
_AGE_TECHS = (101, 102, 103)

# One thing in the game, several units in the DAT.  The tree shows one node;
# an edit has to reach every form, or a packed Trebuchet keeps the old HP the
# moment it unpacks.  Vanilla's own effects disagree on which form to target
# (Trade Cart and Ram effects hit both, Trebuchet effects mostly the unpacked
# 42, Monk effects only 125), so the forms are listed rather than inferred.
_UNIT_FORMS: dict[int, tuple[int, ...]] = {
    331:  (42,),     # Trebuchet: packed (trained) / unpacked
    125:  (286,),    # Monk / Monk carrying a relic (CLAUDE.md quirk 12)
    128:  (204,),    # Trade Cart: empty / full
    1258: (35,),     # Battering Ram: the trained orphan / the upgraded (quirk 4)
    1105: (885,),    # Siege Tower
}
_VILLAGER, _CIVILIAN_CLASS = 83, 4    # Loom reaches every villager by class 4


def switch_partner(units, uid: int) -> int | None:
    """The unit `uid` switches into and back: the War Chariot's Focus Fire and
    Barrage (1962/1980), the Ratha's melee and ranged, the Immortal's, the Jian
    Swordsman's.  The DAT keeps it in unit.nothing on both units; a one-way
    link is something else (the Serjeant names the Donjon it builds, a Champi
    the Outpost), so only a pair naming each other counts (#143)."""
    u = units[uid] if 0 <= uid < len(units) else None
    p = u.nothing if u is not None else -1
    if p == uid or not 0 <= p < len(units) or units[p] is None or units[p].nothing != uid:
        return None
    return p


_RELIC = 285
_PICK_UP, _DROP_OFF = 132, 136


def relic_partner(units, uid: int) -> int | None:
    """The unit `uid` becomes while it carries a relic (#139): the Monk's Monk
    with Relic (125/286), the Warrior Priest's (1811/1831).  The DAT keeps it
    as a number, not a unit field: the pick-up task (132, aimed at the relic)
    holds the carrier in work_value_1, and the carrier's drop-off task (136)
    the unit it turns back into.  Only a pair naming each other counts — the
    Missionary picks up into the Monk's carrier, which drops off as a Monk."""
    u = units[uid] if 0 <= uid < len(units) else None
    t = next((t for t in (u.bird.tasks if u is not None and u.bird else ())
              if t.action_type == _PICK_UP and t.unit_id == _RELIC), None)
    c = int(t.work_value_1) if t is not None else -1
    if c == uid or not 0 <= c < len(units) or units[c] is None or units[c].bird is None:
        return None
    if not any(d.action_type == _DROP_OFF and int(d.work_value_1) == uid for d in units[c].bird.tasks):
        return None
    return c


def link_relic_pair(unit, carrier, uid: int, cid: int) -> None:
    """Point a unit's pick-up at its carrier and the carrier's drop-off back."""
    for t in unit.bird.tasks:
        if t.action_type == _PICK_UP and t.unit_id == _RELIC:
            t.work_value_1 = float(cid)
    for t in carrier.bird.tasks:
        if t.action_type == _DROP_OFF:
            t.work_value_1 = float(uid)


def form_partner(units, uid: int) -> int | None:
    """A unit's other form: the mode it switches into, or its relic carrier."""
    p = switch_partner(units, uid)
    return p if p is not None else relic_partner(units, uid)


def form_look(units, look: int) -> int:
    """The look a unit's other form wears: the look's own other form when it
    has one (an Immortal's ranged form on a ranged mode), else the same."""
    p = switch_partner(units, look)
    return look if p is None else p

# Fields a form only takes if it already has that stat: the packed Trebuchet
# neither attacks nor stands still, the unpacked one never moves.
_COMBAT_FIELDS = ("attack", "range", "reload", "min_range", "attack_delay")


def upgrade_successors(dat) -> dict[int, set[int]]:
    """unit -> the units a researchable upgrade turns it into (Knight -> Cavalier,
    Cavalier -> Paladin and Savar).  Age techs are left out: what they swap are
    building forms, see unit_forms.  So are upgrades that change the unit's
    class: Flemish Revolution turns Villagers into Flemish Militia, which is not
    the next Villager, and must not inherit a Villager's cost."""
    units = dat.civs[1].units
    succ: dict[int, set[int]] = {}

    def same_class(a, b):
        return (a < len(units) and b < len(units) and units[a] is not None
                and units[b] is not None and units[a].class_ == units[b].class_)

    for tid, t in enumerate(dat.techs):
        if tid in _AGE_TECHS or not 0 <= t.effect_id < len(dat.effects):
            continue
        if not any(rl.location_id >= 0 for rl in t.research_locations):
            continue
        for c in dat.effects[t.effect_id].effect_commands:
            if c.type == 3 and c.a >= 0 and c.b >= 0 and c.a != c.b and same_class(c.a, c.b):
                succ.setdefault(c.a, set()).add(c.b)
    return succ


def unit_forms(dat, units, uid: int) -> list[int]:
    """Every DAT unit that is the tree node `uid` in the game, uid first."""
    forms = [uid]
    if uid == _VILLAGER:
        forms += [i for i, u in enumerate(units)
                  if u is not None and i != uid and u.class_ == _CIVILIAN_CLASS]
    forms += [f for f in _UNIT_FORMS.get(uid, ()) if f not in forms]
    # Its other form: a mode it switches into, or the unit it becomes while
    # carrying a relic (a Monk's HP edit reaches the Monk with Relic, #139).
    p = form_partner(units, uid)
    if p is not None and p not in forms:
        forms.append(p)
    # Each age tech upgrades from the ORIGINAL building (12 -> 498, 12 -> 132,
    # 12 -> 20), and a later one may start from an earlier variant, so walk all.
    age_up: dict[int, set[int]] = {}
    for tid in _AGE_TECHS:
        if tid < len(dat.techs):
            for c in dat.effects[dat.techs[tid].effect_id].effect_commands:
                if c.type == 3:
                    age_up.setdefault(c.a, set()).add(c.b)
    i = 0
    while i < len(forms):
        forms += [b for b in sorted(age_up.get(forms[i], ())) if b not in forms]
        i += 1
    return [f for f in forms if 0 <= f < len(units) and units[f] is not None]


def _descendants(succ: dict[int, set[int]], root: int, stop=()) -> set[int]:
    out, todo = set(), [root]
    while todo:
        for v in succ.get(todo.pop(), ()):
            if v not in out and v != root:
                out.add(v)
                if v not in stop:
                    todo.append(v)
    return out


def _flow_down(succ: dict[int, set[int]], own: dict) -> dict:
    """Each unit's value: its own, else its latest edited upgrade ancestor's.

    "Latest", not "fewest steps": the Paladin tech upgrades the Knight AND the
    Cavalier straight to Paladin, so with both edited the Paladin is one step
    from each, and it is the Cavalier's cost it should get."""
    reach = {r: _descendants(succ, r, stop=own) for r in own}
    every = {r: _descendants(succ, r) for r in own}
    out = dict(own)
    for v in set().union(*reach.values()) - set(own):
        cands = [r for r in own if v in reach[r]]
        latest = [r for r in cands if not any(o != r and o in every[r] for o in cands)]
        out[v] = own[min(latest or cands)]
    return out


# Population, as the game writes it (#121): the room a unit takes is resource
# storage 4 "Population Headroom" at -N and 11 "Current Population" at +N
# (both flag 2), and its cost holds population at ceil(N), the room needed to
# train it.  Karambit Warrior 0.5 (cost 1), Sannahya 2, Feitoria 20 (cost 1:
# a building only needs room for one).  Storage 4 at a POSITIVE amount is a
# building's housing (House, Castle): those have no population of their own.
_HEADROOM, _CUR_POP = 4, 11


def _houses(u) -> bool:
    return any(s.type == _HEADROOM and s.amount > 0 for s in u.resource_storages)


def unit_pop(u) -> float | None:
    """The population `u` takes, or None when it can't take any: it houses
    others, or it has no storage slots left to hold one."""
    if _houses(u):
        return None
    have = {s.type for s in u.resource_storages}
    if not {_HEADROOM, _CUR_POP} <= have and \
            sum(1 for s in u.resource_storages if s.type == -1) < len({_HEADROOM, _CUR_POP} - have):
        return None
    return float(next((s.amount for s in u.resource_storages if s.type == _CUR_POP), 0.0))


def write_unit_pop(u, n: float) -> None:
    """Make `u` take `n` population (0 = none, as the Mule Cart)."""
    if unit_pop(u) is None:
        return
    for typ, amount in ((_HEADROOM, -n), (_CUR_POP, n)):
        s = next((s for s in u.resource_storages if s.type == typ), None) \
            or next(s for s in u.resource_storages if s.type == -1)
        s.type, s.amount, s.flag = typ, float(amount), 2
    if u.creatable is None:
        return
    need = math.ceil(n) if n > 0 else 0
    rc = u.creatable.resource_costs
    slot = next((c for c in rc if c.type == _HEADROOM), None)
    if slot is None and need:
        slot = next((c for c in rc if c.type == -1), None)
    if slot is None:
        return          # two resources and no room: it trains whatever the room
    slot.type, slot.amount, slot.flag = (_HEADROOM, need, 0) if need else (-1, 0, 0)


def read_unit_stats(u, graphics=None, units=None) -> dict:
    """The values write_unit_stats writes, as the unit has them now (and,
    given the civ's `units`, its projectile's speed — write_projectile_speed)."""
    out = {"hp": u.hit_points, "speed": u.speed, "los": u.line_of_sight}
    delay = attack_delay(u, graphics)
    if delay is not None:
        out["attack_delay"] = delay
    pop = unit_pop(u)
    if pop is not None:
        out["pop"] = pop
    if u.type_50 is not None:
        dom = _dominant_attack(u)
        out.update(range=u.type_50.max_range, reload=u.type_50.reload_time,
                   min_range=u.type_50.min_range, reflect=round(u.type_50.damage_reflection * 100, 2),
                   attack=dom.amount if dom else u.type_50.displayed_attack,
                   melee=u.type_50.displayed_melee_armour)
        if u.bird is not None and _fights(u):
            hp_mod = [t for t in u.bird.tasks if t.action_type == _HP_MODIFIER_TASK]
            out["injured_bonus"] = round(hp_mod[0].work_value_1 * 100) if hp_mod else 0
        if u.type_50.max_range > 0:
            out["accuracy"] = u.type_50.accuracy_percent
            pid = u.type_50.projectile_unit_id
            if units is not None and 0 <= pid < len(units) and units[pid] is not None:
                out["proj_speed"] = units[pid].speed
    if u.creatable is not None:
        out["pierce"] = u.creatable.displayed_pierce_armour
        out["convert_resist"] = u.creatable.min_conversion_time_mod
    return out


# "Deals increasing damage to injured units" (the Kona's and War Dog's text):
# task 160, the game's HP Modifier, on attack (attribute 9, in search_wait_time
# as auras name theirs), work_value_1 the most it adds (1.0 = +100%).
_HP_MODIFIER_TASK = 160
_HP_MODIFIER_TEMPLATE = 2612                 # the War Dog


# A unit that builds one building names it in its own tasks — the Serjeant's
# Build (101) and Repair (106) both name the Donjon (1665); the Donjon lists
# only the Villager as its builder.  Villagers build by class, not by id.
# The button is the unit's trait: bit 4 ("builds") with the building in
# unit.nothing (the trait piece) — the Serjeant 4/1665, the Champi 20/598.
# The game shows it at slot 15 only while the civ can build that building
# (qa_36 probe: tasks retargeted, piece left alone = the old building's
# button, or none for a civ without it).
_BUILD_TASKS = (101, 106)
_TRAIT_BUILDS = 4
# Any other land soldier can be given a building too (2.8.0, the user
# 2026-12-12): the Serjeant's two tasks, copied, with the soldier's attack
# animation while it works (only the Champi line and the Serjeants have a
# build animation of their own).  Not a ship, and not a unit whose trait
# piece already names its other mode (the Ratha's, trait 8, #143).
_BUILD_TEMPLATE = 1658                       # the Serjeant
_SHIP_CLASSES = frozenset((2, 20, 21, 22, 53))
_TRAIT_SWITCHES = 8


def own_building(u) -> int | None:
    """The one building unit `u` builds, or None (a Villager builds by class)."""
    if u is None or u.bird is None or u.class_ == _CIVILIAN_CLASS:
        return None
    return next((t.unit_id for t in u.bird.tasks if t.action_type == 101 and t.unit_id >= 0), None)


def can_build(u) -> bool:
    """Can `u` be given a building it puts up (a soldier with none of its own)?"""
    return (u is not None and u.type == 70 and u.bird is not None and _fights(u)
            and u.class_ != _CIVILIAN_CLASS and u.class_ not in _SHIP_CLASSES
            and not u.trait & _TRAIT_SWITCHES and own_building(u) is None)


def write_builds(u, building: int, units) -> bool:
    """Builder unit `u` puts up `building` instead of its own (#194): its build
    and repair tasks retargeted, and its trait piece, which is the button.  A
    soldier with none gets the Serjeant's tasks, working in its attack
    animation (inferred from the DAT; not yet seen in game)."""
    old = own_building(u)
    if not 0 <= building < len(units) or units[building] is None or units[building].type != 80:
        return False
    if old is None:
        tmpl = units[_BUILD_TEMPLATE] if _BUILD_TEMPLATE < len(units) else None
        if not can_build(u) or tmpl is None or tmpl.bird is None:
            return False
        look = u.type_50.attack_graphic if u.type_50.attack_graphic >= 0 else -1
        nxt = max((t.id for t in u.bird.tasks), default=-1) + 1
        for t in tmpl.bird.tasks:
            if t.action_type in _BUILD_TASKS:
                t = deepcopy(t)
                t.id, nxt = nxt, nxt + 1
                t.working_graphic_id = t.proceeding_graphic_id = look
                u.bird.tasks.append(t)
                old = t.unit_id
    for t in u.bird.tasks:
        if t.action_type in _BUILD_TASKS and t.unit_id == old:
            t.unit_id = building
    u.trait |= _TRAIT_BUILDS
    u.nothing = building
    return True


def write_injured_bonus(dat, u, pct: int) -> bool:
    """Damage vs injured units (#193): 0 takes the task away (a War Dog
    without it), more sets its strength, or gives it to a unit that had none
    (a copy of the War Dog's).  True when the unit changed."""
    if u.bird is None or not _fights(u):
        return False
    tasks = u.bird.tasks
    mine = [t for t in tasks if t.action_type == _HP_MODIFIER_TASK]
    if not pct:
        if not mine:
            return False
        tasks[:] = [t for t in tasks if t.action_type != _HP_MODIFIER_TASK]
        for k, t in enumerate(tasks):
            t.id = k
        return True
    if not mine:
        src = dat.civs[0].units[_HP_MODIFIER_TEMPLATE] if _HP_MODIFIER_TEMPLATE < len(dat.civs[0].units) else None
        tpl = next((t for t in (src.bird.tasks if src is not None and src.bird else ())
                    if t.action_type == _HP_MODIFIER_TASK), None)
        if tpl is None:
            print("       WARNING: no HP Modifier task in this game to copy (the War Dog's) — skipped")
            return False
        t = deepcopy(tpl)
        t.id = len(tasks)
        tasks.append(t)
        mine = [t]
    for t in mine:
        t.work_value_1 = pct / 100
    return True


def write_projectile_speed(dat, slot: int, u, speed: float) -> int | None:
    """How fast `u`'s shots fly (#181): its own copy of its projectile, at
    `speed`.  A projectile is shared — the Crossbowman's flies for 16 units —
    so the copy is a new unit in every civ (ids must line up), each civ's own
    art, the speed on this civ's alone.  Its extra arrows (the Chu Ko Nu's
    secondary projectile, the same unit) move with it.  One copy per
    projectile and speed, so a line edited alike shares one.  Returns the new
    projectile id, or None when the unit fires nothing."""
    from civ_appender import _every_civ
    t50 = u.type_50
    units = dat.civs[slot].units
    pid = t50.projectile_unit_id if t50 is not None and t50.max_range > 0 else -1
    if not (0 <= pid < len(units)) or units[pid] is None:
        return None
    reg = dat.__dict__.setdefault("_ef_own_projectiles", {})
    key = (slot, pid, round(float(speed), 3))
    new = reg.get(key)
    if new is None:
        new = len(units)
        for civ in _every_civ(dat):
            src = civ.units[pid] if pid < len(civ.units) and civ.units[pid] is not None else units[pid]
            p = deepcopy(src)
            p.id = p.base_id = p.copy_id = new
            civ.units.append(p)
        if pid < len(dat.unit_headers):
            dat.unit_headers.append(deepcopy(dat.unit_headers[pid]))
        units[new].speed = float(speed)
        reg[key] = new
    t50.projectile_unit_id = new
    if u.creatable is not None and u.creatable.secondary_projectile_unit == pid:
        u.creatable.secondary_projectile_unit = new
    return new


def write_bonus_attacks(u, bonus: dict) -> None:
    """{armour class: amount}: set the unit's attack against each class, adding
    the class when the unit lacks it; 0 removes it."""
    if u.type_50 is None:
        return
    from genieutils.unit import AttackOrArmor
    for cls, amount in bonus.items():
        cls, amount = int(cls), int(amount)
        have = next((a for a in u.type_50.attacks if a.class_ == cls), None)
        if amount <= 0:
            if have is not None:
                u.type_50.attacks.remove(have)
        elif have is not None:
            have.amount = amount
        else:
            u.type_50.attacks.append(AttackOrArmor(class_=cls, amount=amount))


def write_armours(u, armour: dict) -> None:
    """{armour class: amount | "immune"}: set the unit's armour in each class,
    adding the class when the unit lacks it.  "immune" removes the class, so
    no attacker's bonus against it reaches the unit (a missing class counts as
    the base armour, ~1000).  0 is a real value: the full bonus.  Classes 3
    and 4 are the melee and pierce armour stats, written by write_unit_stats."""
    if u.type_50 is None:
        return
    from genieutils.unit import AttackOrArmor
    for cls, amount in armour.items():
        cls = int(cls)
        if cls in (3, 4):
            continue
        have = next((a for a in u.type_50.armours if a.class_ == cls), None)
        if amount == "immune":
            if have is not None:
                u.type_50.armours.remove(have)
        elif have is not None:
            have.amount = int(amount)
        else:
            u.type_50.armours.append(AttackOrArmor(class_=cls, amount=int(amount)))


def _fights(u) -> bool:
    return u.type_50 is not None and any(a.amount > 0 for a in u.type_50.attacks)


def _apply_unit_edits(dat, slot: int, overrides: dict) -> int:
    """The tree page's unit and building edits, written onto this civ's own
    units (no effect commands).  Cost and train time flow down the upgrade line
    unless a later tier has its own; everything else is per tier.  Returns the
    number of units written."""
    from civ_schema import norm_unit_edits
    edits = {int(k): e for k, e in norm_unit_edits(overrides.get("unit_edits")).items()}
    if not edits:
        return 0
    units = dat.civs[slot].units
    succ = upgrade_successors(dat)
    touched: set[int] = set()

    def each_form(uid):
        if 0 <= uid < len(units) and units[uid] is not None:
            for f in unit_forms(dat, units, uid):
                touched.add(f)
                yield f, units[f], f == uid

    for uid, cost in _flow_down(succ, {u: e["cost"] for u, e in edits.items() if "cost" in e}).items():
        for f, u, _ in each_form(uid):
            write_unit_cost(u, cost, f"unit {f}")
    # #194: what a builder unit puts up, down its line (the Elite Serjeant too).
    for uid, b in _flow_down(succ, {u: e["builds"] for u, e in edits.items() if "builds" in e}).items():
        for f, u, _ in each_form(uid):
            write_builds(u, b, dat.civs[slot].units)
    for uid, t in _flow_down(succ, {u: e["train"] for u, e in edits.items() if "train" in e}).items():
        for _, u, _ in each_form(uid):
            write_unit_stats(u, {"train": t})

    # The node takes the player's number; its other forms take the same
    # difference, so they keep their own (a Barracks gains 300 HP and 1 armour
    # an age: edited to 2000 in the Dark Age, it is 2900 in Imperial).
    for uid, e in sorted(edits.items()):
        if e.get("age_gains"):
            write_age_gains(dat, slot, [f for f, _, _ in each_form(uid)], e["age_gains"], f"unit {uid}")
        if e.get("drop_off"):
            write_drop_off(dat, slot, uid, e["drop_off"])
        stats = {k: v for k, v in e.items()
                 if k not in ("cost", "train", "bonus", "armour", "name", "age", "skin", "appearance", "form",
                              "age_gains", "drop_off", "builds")}
        if not (0 <= uid < len(units) and units[uid] is not None):
            continue
        node_now = read_unit_stats(units[uid], dat.graphics)
        delta = {k: v - node_now[k] for k, v in stats.items() if k in node_now}
        for _, u, is_node in each_form(uid):
            if is_node:
                write_unit_stats(u, stats, dat.graphics)
                if "proj_speed" in stats:
                    write_projectile_speed(dat, slot, u, stats["proj_speed"])
                if "injured_bonus" in stats:                       # #193
                    write_injured_bonus(dat, u, stats["injured_bonus"])
                if e.get("bonus"):
                    write_bonus_attacks(u, e["bonus"])
                if e.get("armour"):
                    write_armours(u, e["armour"])
            else:
                carry_to_form(u, delta, e, dat.graphics)
                # #155: the switching form's own numbers, where set, over the difference.
                if e.get("form") and u.id == switch_partner(units, uid):
                    write_unit_stats(u, e["form"], dat.graphics)
    return len(touched)


def write_drop_off(dat, slot: int, building: int, resources) -> list[int]:
    """A building villagers drop these resources at (#165): it joins the
    drop-off list of this civ's gatherers for each (civ_schema.DROP_OFF_JOBS),
    as the game lists the Folwark for farmers and the Mule Cart for miners and
    lumberjacks.  The list names a building by its first id (the Mill is 68 in
    every age).  The game pads some lists with repeats of the Town Center; a
    repeat is used before the list grows.  Returns the units written."""
    import custom_bonus
    from civ_schema import DROP_OFF_JOBS
    units = dat.civs[slot].units
    out = []
    for res in resources:
        for job in DROP_OFF_JOBS.get(res, ()):
            for uid in custom_bonus.JOBS[job]["units"]:
                u = units[uid] if 0 <= uid < len(units) else None
                if u is None or u.bird is None or building in u.bird.drop_sites:
                    continue
                sites = list(u.bird.drop_sites)
                spare = next((k for k, b in enumerate(sites) if b in sites[:k]), None)
                if spare is None:
                    sites.append(building)
                else:
                    sites[spare] = building
                u.bird.drop_sites = sites
                out.append(uid)
    return out


def drop_offs(dat, slot: int, overrides: dict) -> list[dict]:
    """The buildings this civ's villagers drop resources at (#165), for
    dropsites.json: [{building, name, resources}]."""
    from civ_appender import unit_label
    from civ_schema import norm_unit_edits
    return [{"building": int(k), "name": unit_label(dat, slot, int(k)), "resources": e["drop_off"]}
            for k, e in norm_unit_edits(overrides.get("unit_edits")).items() if e.get("drop_off")]


# What a drop site takes, as dropsites.json's attribute_type: food is four
# (sheep 0, meat 15, berries and farms 16, fish 17).
_DROP_ATTRS = {"food": (0, 15, 16, 17), "wood": (1,), "stone": (2,), "gold": (3,)}
_DROP_RES = {"food": 0, "wood": 1, "stone": 2, "gold": 3}


# The game's AIs farm with Pastures only in the Khitans' slot: each script
# decides it as it compiles, from the slot's civ symbol (civilizations.json's
# data_name), inside `#load-if-defined KHITANS-CIV`.  A Pasture civ in any
# other slot had an AI that never built one (a Discord report, 2026-12-04),
# and a farming civ over the Khitans one that tried.  The Default AI is
# Promi's (drs/gamedata_x2/PromiDE.per2 loads ai/Promisory/*): its constants
# point the Mill upgrades at the Khitans' (1014-1012), and one Khitans-only
# rule each builds Pastures (buildings.per) and researches their upgrades
# (researches.per).  The elite and HD scripts instead rename `farm` to the
# Pasture.  qa_35: patching only those two did nothing, nobody loads them by
# default.  patch_ai_pastures rewrites all of them per slot; paths from _common.
AI_SCRIPTS = ("ai/Promisory/customConstants.per", "ai/Promisory/buildings.per", "ai/Promisory/researches.per",
              "drs/gamedata_x2/elite petersen constants.per2", "ai/AI (HD version).per")
_KHITAN_MILL = (1014, 1013, 1012)            # ri-horse-collar, ri-heavy-plow, ri-crop-rotation
_KHITANS_SLOT = 53
_KHITANS_BLOCK = re.compile(r"#load-if-defined KHITANS-CIV\b(.*?)#end-if", re.S)
_FARM_LINE = re.compile(r"[ \t]*\((?:defconst (?:ri-horse-collar 1014|ri-heavy-plow 1013|ri-crop-rotation 1012)"
                        r"|defconst farm pasture)\)[^\n]*\n")
_FARM_ELSE = re.compile(r"#load-if-not-defined KHITANS-CIV\s*\(defconst pasture farm\)\s*#end-if")
_PASTURE_RULE = re.compile(r"\(defrule\b.*?\b(?:pasture|ri-horse-collar|ri-heavy-plow|ri-crop-rotation)\b", re.S)


def pasture_ai(civ_result: dict) -> list[int] | None:
    """This civ's own Pasture Mill upgrades, as the AI's ri-horse-collar,
    ri-heavy-plow and ri-crop-rotation (bonus 356's copies of 1014-1012);
    None for a civ that farms."""
    remaps = ((civ_result or {}).get("bonus_results") or {}).get("tech_remaps") or {}
    if not all(t in remaps for t in _KHITAN_MILL):
        return None
    return [remaps[t] for t in _KHITAN_MILL]


def _pasture_slots(civ_list: list, civs_overrides: dict) -> dict[str, list[int]] | None:
    """{civ symbol: its Mill upgrades} for every slot that farms with
    Pastures in this mod, or None when that is just the game's (no custom
    Pasture civ, the Khitans' slot not replaced)."""
    slots: dict[int, list[int]] = {int(s): ov["pastures"] for s, ov in civs_overrides.items() if ov.get("pastures")}
    # The Khitans keep theirs unless a civ of ours took the slot.
    if _KHITANS_SLOT not in {int(s) for s in civs_overrides}:
        slots[_KHITANS_SLOT] = list(_KHITAN_MILL)
    if set(slots) == {_KHITANS_SLOT} and slots[_KHITANS_SLOT] == list(_KHITAN_MILL):
        return None
    return {civ_list[s]["data_name"]: slots[s] for s in sorted(slots)
            if 0 <= s < len(civ_list) and civ_list[s].get("data_name")}


def patch_ai_pastures(text: str, civ_list: list, civs_overrides: dict) -> str | None:
    """An AI script with its Pastures per slot.  Constants: the farm lines
    come out of every Khitans block (its other aliases stay) and one block
    per Pasture slot takes their first place, with that civ's own Mill
    upgrades and, where the game's had it, `farm` renamed; "every other civ
    farms" names all those slots.  Rules: a Khitans block of Pasture rules
    is repeated for each Pasture slot.  None when nothing changes, or the
    script has neither shape."""
    symbols = _pasture_slots(civ_list, civs_overrides)
    if symbols is None:
        return None
    nl = "\r\n" if "\r\n" in text else "\n"
    blocks = list(_KHITANS_BLOCK.finditer(text))
    if any("#load-if" in m.group(1) for m in blocks):
        return None
    consts = [m for m in blocks if _FARM_LINE.search(m.group(1))]
    rules = [m for m in blocks if m not in consts and _PASTURE_RULE.search(m.group(1))]
    if not consts and not rules:
        return None
    if consts and len(_FARM_ELSE.findall(text)) > 1:
        return None
    renames = any("(defconst farm pasture)" in m.group(1) for m in consts)
    mine = ["; Empire Forge: Pastures per slot, not only the Khitans' (civ_overrides.patch_ai_pastures)"]
    for sym, (hc, hp, cr) in symbols.items():
        mine += [f"#load-if-defined {sym}", f"(defconst ri-horse-collar {hc})", f"(defconst ri-heavy-plow {hp})",
                 f"(defconst ri-crop-rotation {cr})"] + (["(defconst farm pasture)"] if renames else []) + ["#end-if"]
    out, at = [], 0
    for m in blocks:
        if m not in consts and m not in rules:
            continue
        out.append(text[at:m.start()])
        if m in consts:
            if m is consts[0]:
                out.append(nl.join(mine) + nl)
            body = _FARM_LINE.sub("", m.group(1))
            if body.strip():                     # its unit aliases stay the Khitans'
                out.append(m.group(0).replace(m.group(1), body))
        else:                                    # the same rules, for each Pasture slot
            out.append("".join(f"#load-if-defined {sym}{m.group(1)}#end-if{nl}" for sym in symbols))
        at = m.end()
    out.append(text[at:])
    result = "".join(out)
    if consts:
        farm_else = ([f"#load-if-not-defined {sym}" for sym in symbols] + ["(defconst pasture farm)"]
                     + ["#end-if"] * len(symbols))
        result = _FARM_ELSE.sub(lambda _: nl.join(farm_else), result, count=1)
    return result


def patch_dropsites(doc: dict, civs_overrides: dict) -> int:
    """dropsites.json for the drop-off buildings (#165).  The villagers' DAT
    drop-off list alone does nothing in game (qa_32: the Castle and Market were
    ignored); the game reads its drop sites from this file, which a data mod
    may carry (the Return of Rome mod update).  One entry per building, for
    this civ only (target_civs: the game's own Castle and towers are wood,
    stone and gold drop sites for the Thracians, civ 55), with the Town
    Center's targets for those resources.  Returns the entries added."""
    sites = doc.setdefault("drop_site_list", [])
    tc = next((e for e in sites if e.get("building_id") == 109 and not e.get("target_civs")), None)
    if tc is None:
        return 0
    n = 0
    for slot, ov in civs_overrides.items():
        for d in ov.get("drop_offs") or []:
            res = sorted({r for r in d["resources"] if r in _DROP_RES}, key=_DROP_RES.get)
            attrs = {a for r in res for a in _DROP_ATTRS[r]}
            targets = [deepcopy(t) for t in tc.get("target_list", []) if t.get("attribute_type") in attrs]
            if not targets:
                continue
            entry = {"name": f"{d.get('name') or d['building']} (custom civ {slot})",
                     "building_id": d["building"], "worker_object_group": 4}
            if "food" in res:
                entry["accepts_livestock"] = True
            entry["target_list"] = targets
            entry["update_ai_resource_types"] = [{"resource_type": _DROP_RES[r]} for r in res]
            entry["target_civs"] = [int(slot)]
            sites.append(entry)
            n += 1
    return n


# A unit's per-age gain -> the custom-card attribute that writes it.
_AGE_GAIN_ATTRS = {"hp": "hp", "melee": "melee_armor", "pierce": "pierce_armor", "range": "range", "los": "los"}


def write_age_gains(dat, slot: int, unit_ids, gains: dict, label: str) -> list[int]:
    """"+X per age reached" (#160): on reaching Feudal, Castle and Imperial,
    this civ's `unit_ids` gain `gains` (civ_schema.AGE_GAIN_FIELDS) — one
    auto-fire tech per age owned by this civ, the shape of the game's own
    "Auto upgrade Scout Feudal Age" (tech 20: global, waiting on 101).  The
    commands are the custom cards' (packed armour and attack included).
    Attack is the unit's own: pierce for one that shoots, melee otherwise.
    Returns the techs."""
    import custom_bonus
    from civ_appender import _add_auto_fire_tech
    units = dat.civs[slot].units
    ids = [u for u in unit_ids if 0 <= u < len(units) and units[u] is not None]
    if not ids:
        return []
    cmds = []
    for stat, v in gains.items():
        if stat == "attack":
            for uid in ids:
                t50 = units[uid].type_50
                attr = "pierce_attack" if t50 is not None and t50.projectile_unit_id >= 0 else "melee_attack"
                cmds += custom_bonus.effect_commands({"attr": attr, "op": "add", "value": v}, [(uid, -1)])
        elif stat in _AGE_GAIN_ATTRS:
            cmds += custom_bonus.effect_commands({"attr": _AGE_GAIN_ATTRS[stat], "op": "add", "value": v},
                                                 [(uid, -1) for uid in ids])
    if not cmds:
        return []
    return [_add_auto_fire_tech(dat, slot, [EffectCommand(c.type, c.a, c.b, c.c, c.d) for c in cmds], age_req=age,
                                name=f"Age gains, {label}, {name}")
            for age, name in ((101, "Feudal"), (102, "Castle"), (103, "Imperial"))]


def carry_to_form(u, delta: dict, e: dict, graphics=None) -> None:
    """A node's edit on another of its forms: the same difference, so the form
    keeps its own (the War Chariot's Barrage keeps its own attack when the
    Focus Fire gains 2).  A stat the form lacks stays unset."""
    now = read_unit_stats(u, graphics)
    own = {k: now[k] + d for k, d in delta.items() if k in now}
    for k in _COMBAT_FIELDS:
        if k in own and not _fights(u):
            own.pop(k)
    if "speed" in own and not u.speed:
        own.pop("speed")
    if "hp" in own:
        own["hp"] = max(1, int(own["hp"]))
    if e.get("no_convert"):
        own["no_convert"] = True                  # a Monk with Relic as its Monk
    if own.get("attack_delay", 0) < 0:
        own["attack_delay"] = 0
    write_unit_stats(u, own, graphics)
    if e.get("bonus") and _fights(u):
        write_bonus_attacks(u, e["bonus"])
    # Armour on every form: a packed Trebuchet takes the same bonuses.
    if e.get("armour"):
        write_armours(u, e["armour"])


def edited_fields(dat, units, raw_edits) -> dict[int, set[str]]:
    """Which fields the tree edits set on each DAT unit, as _apply_unit_edits
    writes them: stats and bonus classes ("bonus:<cls>") on the node and its
    forms, "train" and "cost" down the line too.  The stats preview uses it to
    tell an edit from the game's own value."""
    from civ_schema import norm_unit_edits
    edits = {int(k): e for k, e in norm_unit_edits(raw_edits).items()}
    out: dict[int, set[str]] = {}

    def mark(uid, field):
        if 0 <= uid < len(units) and units[uid] is not None:
            for f in unit_forms(dat, units, uid):
                out.setdefault(f, set()).add(field)

    succ = upgrade_successors(dat) if any("cost" in e or "train" in e for e in edits.values()) else {}
    for field in ("cost", "train"):
        for uid in _flow_down(succ, {u: 1 for u, e in edits.items() if field in e}):
            mark(uid, field)
    for uid, e in edits.items():
        for k, v in e.items():
            if k in ("bonus", "armour"):
                for cls in v:
                    mark(uid, f"{k}:{cls}")
            elif k not in ("cost", "train"):
                mark(uid, k)
    return out


def _tech_time(tech) -> int:
    return next((int(rl.research_time) for rl in tech.research_locations
                 if rl.location_id >= 0), 0)


def civ_tech_ids(dat, slot: int) -> "callable":
    """tid -> [tid and every private copy this civ researches instead].

    A civ researches copies of some shared techs: a line moved to page 2 takes
    its upgrades along as private copies (_resolve_button_collisions), and
    _allocate_tech and the unlock cards copy others.  An edit keyed on the
    game's id must reach the copy too — the Champi upgrades stayed priced
    because the free/instant edit went to the originals (qa_38, #203).
    Copies keep the name and string id; custom cards match the same way
    (civ_appender's tech_copies)."""
    by_name: dict[tuple, list[int]] = {}
    for i, t in enumerate(dat.techs):
        if t.civ == slot:
            by_name.setdefault((t.name, t.language_dll_name), []).append(i)

    def ids(tid: int) -> list[int]:
        t = dat.techs[tid]
        return [tid] + [c for c in by_name.get((t.name, t.language_dll_name), []) if c != tid]
    return ids


def _apply_tech_edits(dat, slot: int, overrides: dict, warnings: list) -> int:
    """The tree page's tech cost and research-time edits.

    A tech is shared by every civ, so it can't be written directly.  Each edit
    becomes a "ghost" command in one civ-owned auto-fire tech: EC_TECH_COST /
    EC_TECH_TIME in multiply mode (c=2), scaling the game's value to the
    player's.  Vanilla writes exactly this (Byzantine Imperial Age gold x0.67,
    Turkish Chemistry food and wood x0.5, Vietnamese time x0.5).  Multiplies
    commute, so a "-50% gold" card gives the same result before or after.

    A multiply can't add a resource the tech doesn't already cost, so that is
    skipped with a warning (the panel only offers the tech's own resources).
    An edit to 0 is a set (c=0), not a multiply: the game ignores x0 (#203),
    and every free tech in vanilla is written as a set to 0 (Magyars Forging).
    Returns the number of commands written."""
    from civ_schema import norm_tech_edits
    from civ_appender import _append_effect, _append_tech, _make_tech
    edits = norm_tech_edits(overrides.get("tech_edits"))
    cmds: list[EffectCommand] = []
    copies = civ_tech_ids(dat, slot)
    for key, e in sorted(edits.items(), key=lambda kv: int(kv[0])):
        if 0 <= int(key) < len(dat.techs):
            cmds += _tech_edit_commands(dat, copies(int(key)), e, warnings)
    if not cmds:
        return 0
    eff = Effect(name="Tech tree edits", effect_commands=cmds)
    eid = _append_effect(dat, eff)
    _append_tech(dat, _make_tech("Tech tree edits", eid, slot))
    return len(cmds)


def _tech_edit_commands(dat, tids: list[int], e: dict, warnings: list) -> list[EffectCommand]:
    """One tree tech edit as ghost commands, on the tech and each copy of it."""
    cmds: list[EffectCommand] = []
    for n, tid in enumerate(tids):
        tech = dat.techs[tid]
        have = {rc.type: rc.amount for rc in tech.resource_costs
                if rc.type in _SPENDABLE and rc.amount > 0}
        for res, amount in (e.get("cost") or {}).items():
            rtype = _RES[res]
            if rtype not in have:
                if amount > 0 and n == 0:
                    warnings.append(f"{tech.name}: can't add a {res} cost to a tech that "
                                    f"doesn't already cost {res}; left as the game's.")
                continue
            if amount == 0:
                cmds.append(EffectCommand(type=101, a=tid, b=rtype, c=0, d=0.0))
            elif amount != have[rtype]:
                cmds.append(EffectCommand(type=101, a=tid, b=rtype, c=2,
                                          d=amount / have[rtype]))
        if e.get("time") is not None and (now := _tech_time(tech)) > 0 and e["time"] != now:
            cmds.append(EffectCommand(type=103, a=tid, b=-1, c=0, d=0.0) if e["time"] == 0 else
                        EffectCommand(type=103, a=tid, b=-1, c=2, d=e["time"] / now))
    return cmds


def _apply_unit_names(dat, slot: int, overrides: dict, civ_result: dict,
                      uu_info: dict | None) -> int:
    """The tree page's renames.  A unit's name is its language_dll_name, and
    units are per civ, so pointing this civ's copy at a fresh pool id renames
    it here only.  The id comes from the mod-wide editor block (_editor_sid);
    the name, "Create …" label and both tooltips go out through
    extra_unit_strings, which all three routes write, and `renamed_units`
    {unit: sid} lets the F2 tree viewer name the node the same way.

    Every form named after the node is renamed with it, keeping what tells
    the forms apart: the node's name less any "(…)" is the stem, and a form
    whose name starts with it keeps the rest ("Trebuchet (Packed)" and
    "Trebuchet" -> "Siege Engine (Packed)" and "Siege Engine"; "Monk with
    Relic" -> "Priest with Relic").  Forms named otherwise (the villager jobs)
    keep their names.  Each distinct new name takes one pool id.  The civ's unique unit and
    hero are named on their own wizard steps, so they are left alone here.
    Runs after the stat edits, so the tooltips quote the edited numbers.

    The upgrade tech that leads to a renamed unit is renamed for this civ by
    _name_upgrade_techs, without copying it."""
    from civ_appender import (_OWN_STRING_NAMES, _creation_sid, _display_name, _editor_sid,
                              _extended_tooltip_sid, _help_sid)
    from civ_schema import norm_unit_edits
    from build_civ import rich_unit_tooltip
    names = {int(k): e["name"] for k, e in norm_unit_edits(overrides.get("unit_edits")).items()
             if e.get("name")}
    own = {uu_info.get("unit_id"), uu_info.get("elite_id")} if uu_info else set()
    units = dat.civs[slot].units
    template = dat.civs[1].units
    renamed = civ_result.setdefault("renamed_units", {})
    extra = civ_result.setdefault("bonus_results", {}).setdefault("extra_unit_strings", [])
    import re
    shown = lambda u: _display_name(u.language_dll_name, u.name) or ""   # noqa: E731
    was: dict[int, str] = {}                             # form -> the game's name
    for uid, name in sorted(names.items()):
        node = units[uid] if 0 <= uid < len(units) else None
        if node is None or uid in own or uid in renamed:
            continue
        stem = re.sub(r"\s*\(.*\)$", "", shown(node)).strip()
        texts: dict[int, str] = {}                       # form -> its new name
        for f in unit_forms(dat, units, uid):
            u = units[f]
            if u is None:
                continue
            t = shown(u)
            if f == uid or (stem and t.startswith(stem)):
                texts[f] = name + (t[len(stem):] if stem and t.startswith(stem) else "")
                was[f] = t
        sids: dict[str, int] = {}
        for f, text in texts.items():                    # node first: unit_forms order
            if text not in sids:
                sids[text] = _editor_sid(dat)
                _OWN_STRING_NAMES[sids[text]] = text     # what logs and previews show
            sid = sids[text]
            u = units[f]
            u.language_dll_name = sid
            u.language_dll_creation = _creation_sid(sid)
            u.language_dll_help = _help_sid(sid)
            renamed[f] = sid
        kv = lambda t: t.replace('"', '\\"')                    # noqa: E731
        for text, sid in sids.items():
            f = next(f for f, t in texts.items() if t == text)
            u = units[f]
            # The game's own tooltip for this form, renamed: description,
            # upgrades, and the <hp> <attack> … tokens the engine fills from
            # the unit with stat icons.  Plain text only where it has none.
            rich = rich_unit_tooltip(dat, f, kv(name))
            where = ""
            if u.creatable and u.creatable.train_locations:
                b = u.creatable.train_locations[0].unit_id
                bu = template[b] if 0 <= b < len(template) else None
                where = shown(bu) if bu else ""
            extra.append({
                "sid": sid, "name": kv(text), "desc_sid": _help_sid(sid),
                "help_text": rich or format_unit_tooltip_help(
                    u, kv(name), extra=f"Trainable at {where}." if where else ""),
                "ext_sid": _extended_tooltip_sid(sid),
                "ext_text": rich or format_unit_extended_tooltip(u, kv(name)),
            })
    _name_upgrade_techs(dat, slot, {f: (was[f], _OWN_STRING_NAMES[sid])
                                    for f, sid in renamed.items() if f in was},
                        civ_result)
    return len(renamed)


def _name_upgrade_techs(dat, slot: int, names: dict, civ_result: dict) -> int:
    """Give the research button that upgrades into a renamed unit the new name,
    for this civ only: "Upgrade to Holy Paladin" on the Stable.

    The tech is shared by every civ, but a type=8 Modify Tech command with b=7
    (Set Name) or b=8 (Set Description) points one player's copy of it at
    another string, the way vanilla's "Dark Age" and "Rename Units" effects
    rename tech 1151 and Veteran Chiliarchs rewrites its doctrines' text.  The
    tech keeps its id, so the AI (which researches by id) and cards that
    discount it still find it.

    A new description is the whole hover: the game's generated tooltip (cost,
    and with Extended Tooltips on, time and effects) goes, leaving "Upgrade to
    Sergeant (Hotkey: A)" (in-game 2026-11-09).  So the description carries the
    engine's (<cost>) token, which it fills in the same way: "Upgrade to Holy
    Paladin (Cost: 1300f, 750g)" (confirmed in game 2026-11-09).  The extended
    effect lines are not replaced.  description+20000 (= name+21000) is written
    as well, matching vanilla's own rename strings.

    names: {unit form: (the game's name, its new name)}.  Returns the number of
    techs renamed."""
    from civ_appender import (_OWN_STRING_NAMES, _append_effect, _append_tech, _editor_sid,
                              _make_tech, _string_table)
    import re
    if not names:
        return 0
    table = _string_table()
    # Every renamed unit, in one pass so a new name is never renamed again:
    # "Upgrades your Militia and lets you create ..." names this civ's Footman.
    # Plurals too ("create Paladins"); whole words, longest name first.
    pairs = {o: n for o, n in names.values() if o and o != n}
    for o, n in list(pairs.items()):                     # Men-at-Arms, Spearmen
        if (many := re.sub(r"([Mm])an\b", r"\1en", o)) != o:
            pairs.setdefault(many, n + "s")
    pattern = re.compile(r"\b(" + "|".join(re.escape(o) for o in sorted(pairs, key=len, reverse=True))
                         + r")(?=s?\b)") if pairs else None
    swap_all = lambda text, esc=lambda t: t: pattern.sub(          # noqa: E731
        lambda m: esc(pairs[m.group(1)]), text) if pattern else text
    kv = lambda t: t.replace('"', '\\"')                                       # noqa: E731
    extra = civ_result.setdefault("bonus_results", {}).setdefault("extra_tech_strings", [])
    cmds: list[EffectCommand] = []
    for tid, tech in enumerate(dat.techs):
        if tech.civ not in (-1, slot) or not any(
                rl.location_id >= 0 for rl in tech.research_locations):
            continue
        eff = dat.effects[tech.effect_id] if 0 <= tech.effect_id < len(dat.effects) else None
        into = next((c.b for c in (eff.effect_commands if eff else [])
                     if c.type == 3 and c.b in names), None)
        if into is None:
            continue
        old, new = names[into]
        game_name = table.get(tech.language_dll_name) or old
        label = table.get(tech.language_dll_description) or f"Upgrade to {old}"
        hover = table.get(tech.language_dll_description + 20000) or ""
        if "(<cost>)" in hover:
            hover = swap_all(hover, kv)
            hover = re.sub(r"<b>.*?<b>", lambda _m: f"<b>{kv(new)}<b>", hover, count=1)
        else:
            hover = f"Upgrade to <b>{kv(new)}<b> (<cost>)"
        sid = _editor_sid(dat)
        text = swap_all(game_name) if old in game_name else new
        _OWN_STRING_NAMES[sid] = text
        label = swap_all(label) + " (<cost>)"
        extra.append({"sid": sid, "name": kv(text), "label": kv(label), "hover": hover})
        cmds += [EffectCommand(type=8, a=tid, b=7, c=-1, d=float(sid)),
                 EffectCommand(type=8, a=tid, b=8, c=-1, d=float(sid + 1000))]
    if cmds:
        eid = _append_effect(dat, Effect(name="Upgrade names", effect_commands=cmds))
        _append_tech(dat, _make_tech("Upgrade names", eid, slot))
    return len(cmds) // 2


# ── "Available from": units and techs an age earlier ─────────────────────────

AGE_TECH = {1: 104, 2: 101, 3: 102, 4: 103}          # Dark .. Imperial Age


def _age_of_req(dat, tid: int) -> int | None:
    """The age a requirement stands for: an age tech, or one of the game's
    "Dupl. Imperial Age" stand-ins (a global, effect-less tech on one age)."""
    for age, t in AGE_TECH.items():
        if tid == t:
            return age
    if not 0 <= tid < len(dat.techs):
        return None
    t = dat.techs[tid]
    reqs = [r for r in t.required_techs if r >= 0]
    if (t.civ == -1 and len(reqs) == 1 and t.required_tech_count == 1
            and not any(rl.location_id >= 0 for rl in t.research_locations)
            and not (0 <= t.effect_id < len(dat.effects) and dat.effects[t.effect_id].effect_commands)):
        return next((a for a, at in AGE_TECH.items() if at == reqs[0]), None)
    return None


def enabling_tech(dat, slot: int | None, unit: int) -> int | None:
    """The tech that gives a unit: its make-available tech, or the upgrade
    into it.  None for a unit the building trains from the start (Militia).
    slot None: any civ's (the Portuguese' Feitoria tech, for the tree page)."""
    found = []
    for tid, t in enumerate(dat.techs):
        if (slot is not None and t.civ not in (-1, slot)) or not 0 <= t.effect_id < len(dat.effects):
            continue
        for c in dat.effects[t.effect_id].effect_commands:
            if (c.type == 2 and int(c.a) == unit and c.b == 1) or (c.type == 3 and int(c.b) == unit):
                found.append((t.civ == -1, tid))
                break
    return min(found)[1] if found else None


def age_move_plan(dat, tid: int) -> dict:
    """How tech `tid` can be made available earlier, or why it can't:
    {ok, age (its age now), needs (what the trigger must also require), why}."""
    t = dat.techs[tid]
    reqs = [r for r in t.required_techs if r >= 0]
    ages = [r for r in reqs if _age_of_req(dat, r) is not None]
    if len(ages) != 1:
        return {"ok": False, "age": None, "why": "it isn't held back by an age"}
    others = [r for r in reqs if r not in ages and dat.techs[r].civ == -1]
    k = t.required_tech_count
    if k > 1 + len(others):
        return {"ok": False, "age": _age_of_req(dat, ages[0]), "why": "its requirements are too tangled"}
    if all(r >= 0 for r in t.required_techs):
        return {"ok": False, "age": _age_of_req(dat, ages[0]), "why": "it has no requirement slot left"}
    return {"ok": True, "age": _age_of_req(dat, ages[0]), "needs": [] if k == 1 else others, "why": ""}


def unit_age(dat, slot: int | None, uid: int) -> int:
    """The age a unit or building comes in, as the game has it: its
    make-available tech's age, the Dark Age for one there from the start."""
    tid = enabling_tech(dat, slot, uid)
    if tid is None:
        return 1
    ages = [a for r in dat.techs[tid].required_techs if r >= 0 and (a := _age_of_req(dat, r)) is not None]
    return max(ages) if ages else 1


def _apply_unit_skins(dat, slot: int, overrides: dict, civ_result: dict) -> int:
    """A unit edit's "skin": another civ's version of the same unit, its art
    on every form of it (the Athenians' Palintonon on the Trebuchet, packed
    and unpacked).  Same unit ids, so every tech, card and AI rule that names
    the unit still does.  The name is the edit's own "name" (the page sets it
    with the look).  Returns the number of units dressed."""
    from civ_appender import (appearance_ok, copy_task_art, copy_unit_look, copy_unit_skin, look_units,
                              skin_source_civ, unit_label)
    from civ_schema import norm_unit_edits
    units, n = dat.civs[slot].units, 0
    _shown = lambda u: unit_label(dat, slot, u.id)   # noqa: E731
    for uid, e in sorted((int(k), e) for k, e in norm_unit_edits(overrides.get("unit_edits")).items()):
        if not 0 <= uid < len(units) or units[uid] is None:
            continue
        if "appearance" in e and "skin" not in e:
            # Another unit's look (the Crusader Knight on the Knight), as an
            # added line wears one: same kind and size, or it doesn't fit.
            look = e["appearance"]
            lu = look_units(dat, e.get("appearance_civ"))     # one civ's version of it (#159)
            src = lu[look] if lu is not None and look < len(lu) else None
            if src is not None and appearance_ok(src, units[uid]):
                keep = bool(e.get("keep_projectile"))
                copy_unit_look(src, units[uid], dat.graphics, keep)
                n += 1
                p = switch_partner(units, uid)
                if p is not None:
                    other = lu[form_look(lu, look)]
                    if appearance_ok(other, units[p]):
                        copy_unit_look(other, units[p], dat.graphics, keep)
                        n += 1
                print(f"       {_shown(units[uid])}: {unit_label(dat, 0, look)}'s look"
                      + (f" (the {e['appearance_civ']}' version)" if e.get("appearance_civ") else ""))
            else:
                civ_result.setdefault("warnings", []).append(
                    f"{_shown(units[uid])}: unit {look}'s look doesn't fit (not the same kind and size) — kept its own")
            continue
        if "skin" not in e:
            continue
        src = skin_source_civ(dat, e["skin"])
        if src is None:
            civ_result.setdefault("warnings", []).append(
                f"{_shown(units[uid])}: no {e['skin']} civ in this game to take its look from — kept its own")
            continue
        for f in unit_forms(dat, units, uid):
            ref = src.units[f] if f < len(src.units) else None
            if ref is not None:
                copy_unit_skin(ref, units[f])
                copy_task_art(ref, units[f])
                n += 1
        print(f"       {_shown(units[uid])}: the {e['skin']}' look")
    # A new look brings its own attack animation; the player's attack delay
    # is in seconds, so it is counted again in the new one's frames (#148).
    for uid, e in norm_unit_edits(overrides.get("unit_edits")).items():
        uid = int(uid)
        if not ("skin" in e or "appearance" in e) or not (0 <= uid < len(units) and units[uid] is not None):
            continue
        if "attack_delay" in e:
            write_attack_delay(units[uid], dat.graphics, e["attack_delay"])
        p = switch_partner(units, uid)
        if p is not None and "attack_delay" in (e.get("form") or {}):
            write_attack_delay(units[p], dat.graphics, e["form"]["attack_delay"])
    return n


def _node_name(dat, slot: int, unit: int | None = None, tech: int | None = None) -> str:
    """A moved node's name for the civ text (#149), as the game's own lines
    write it: "Battering Ram", "Cavalier upgrade" (a tech that upgrades a unit)."""
    from civ_appender import _display_name
    if unit is not None:
        u = dat.civs[slot].units[unit]
        return _display_name(u.language_dll_name, u.name) or u.name
    t = dat.techs[tech]
    name = _display_name(t.language_dll_name, t.name) or t.name
    eff = dat.effects[t.effect_id] if 0 <= t.effect_id < len(dat.effects) else None
    if eff is not None and any(c.type == 3 for c in eff.effect_commands) and "upgrade" not in name.lower():
        name += " upgrade"
    return name


def _apply_age_moves(dat, slot: int, overrides: dict, civ_result: dict) -> int:
    """The tree page's "Available from" (an "age" in a unit or tech edit):
    the unit's enabling tech, or the tech itself, an age or more earlier for
    this civ only.

    Vanilla's own shape (the Armenians' 950 / 955 "Pikeman requirement"): a
    civ-owned trigger with no effect fires at the earlier age (and after the
    tech's other requirements), and goes in a spare slot of the tech's
    requirements, where it stands in for the age.  The tech keeps its id, so
    the AI still researches it by name and nothing that requires it changes.
    A unit or building may also come LATER (Mahazona, 2026-12-08: an
    Elephant Archer in the Imperial Age): that is "Also needs" with the age's
    own tech (add_unit_need) — a private copy of a shared make-available tech,
    or this civ's own enable for one there from the start.  A tech can't come
    later: the computer player researches by the game's ids.
    Returns the number of techs moved."""
    from civ_schema import norm_tech_edits, norm_unit_edits
    from civ_appender import _append_effect, _append_tech, _make_tech
    warnings = civ_result.setdefault("warnings", [])
    wants: dict[int, tuple[int, str, int]] = {}             # tech -> (age, kind, node id)
    shown: dict[int, str | None] = {}                        # tech -> its name for the civ text, None = hidden
    later: dict[int, int] = {}                               # unit -> later age
    for k, e in norm_unit_edits(overrides.get("unit_edits")).items():
        if "age" in e:
            tid = enabling_tech(dat, slot, int(k))
            if e["age"] > unit_age(dat, slot, int(k)):
                later[int(k)] = e["age"]
                continue
            if tid is None:
                from civ_appender import unit_label
                warnings.append(f"{unit_label(dat, slot, int(k))}: available from the start "
                                "at its building, so its age can't change.")
                continue
            u = dat.civs[slot].units[int(k)] if int(k) < len(dat.civs[slot].units) else None
            # The F2 tree keeps buildings apart from units (build_civ).
            wants[tid] = (e["age"], "Building" if u is not None and u.type == 80 else "Unit", int(k))
            shown[tid] = (e.get("name") or _node_name(dat, slot, unit=int(k))) if e.get("show_bonus", True) else None
    copies = civ_tech_ids(dat, slot)
    for k, e in norm_tech_edits(overrides.get("tech_edits")).items():
        if "age" in e and 0 <= int(k) < len(dat.techs):
            # The copies this civ researches move too (civ_tech_ids); the bonus
            # line is written once, for the node.
            for n, tid in enumerate(copies(int(k))):
                wants[tid] = (e["age"], "Tech", int(k))
                shown[tid] = (_node_name(dat, slot, tech=int(k)) if e.get("show_bonus", True) and n == 0
                              else None)
    moved = civ_result.setdefault("age_moves", {})
    for tid, (age, kind, node) in sorted(wants.items()):
        t = dat.techs[tid]
        plan = age_move_plan(dat, tid)
        if not plan["ok"]:
            warnings.append(f"{t.name}: can't change its age ({plan['why']}).")
            continue
        if age >= plan["age"]:
            continue                                         # not earlier: nothing to do
        trig = _make_tech(f"{t.name} requirement (earlier)",
                          _append_effect(dat, Effect(name=f"{t.name} requirement (earlier)", effect_commands=[])),
                          slot)
        need = [AGE_TECH[age]] + plan["needs"]
        trig.required_techs = tuple(need + [-1] * (6 - len(need)))
        trig.required_tech_count = len(need)
        new = _append_tech(dat, trig)
        reqs = list(t.required_techs)
        reqs[reqs.index(-1)] = new
        t.required_techs = tuple(reqs)
        moved[f"{kind}:{node}"] = age
        if shown.get(tid):
            civ_result.setdefault("age_move_bonuses", []).append((age, shown[tid]))
        print(f"       Available earlier: {t.name} ({tid}) in age {age}, via tech {new}")
    from civ_appender import unit_label
    for uid, age in sorted(later.items()):
        u = dat.civs[slot].units[uid] if uid < len(dat.civs[slot].units) else None
        why = add_unit_need(dat, slot, uid, AGE_TECH[age]) if u is not None else "not in this game"
        if why:
            warnings.append(f"{unit_label(dat, slot, uid)}: can't come later ({why}).")
            continue
        moved[f"{'Building' if u.type == 80 else 'Unit'}:{uid}"] = age
        print(f"       Available later: {unit_label(dat, slot, uid)} from age {age}")
    return len(moved)


def needs_plan(dat, slot: int | None, unit: int) -> dict:
    """Can a tree unit or building be made to need a tech (#144), and how:
    {ok, tech (its make-available tech, or None when it is there from the
    start), why}.  A unit an upgrade gives, or one a researched tech gives, is
    left out: a private copy of a researched tech is one the computer player,
    which researches by the game's ids, never would."""
    tid = enabling_tech(dat, slot, unit)
    if tid is None:
        return {"ok": True, "tech": None, "why": ""}
    t = dat.techs[tid]
    if any(rl.location_id >= 0 for rl in t.research_locations):
        return {"ok": False, "tech": tid,
                "why": "an upgrade or a researched tech gives it — the computer player researches those by "
                       "the game's own, so a copy needing more would leave it behind"}
    return {"ok": True, "tech": tid, "why": ""}


def _with_need(dat, slot: int, t, need: int) -> None:
    """Add `need` to tech `t`'s requirements, all of them still needed.  A tech
    that needs ALL its requirements takes one more; one that needs only some
    (an OR, required_tech_count below the slots in use) gets a trigger of this
    civ's standing for the old ones, then needs both."""
    from civ_appender import _append_effect, _append_tech, _make_tech
    reqs = [r for r in t.required_techs if r >= 0]
    if t.required_tech_count >= len(reqs) and len(reqs) < 6:
        new = reqs + [need]
        t.required_techs = tuple(new + [-1] * (6 - len(new)))
        t.required_tech_count = len(new)
        return
    trig = _make_tech(f"{t.name} requirement (as the game's)",
                      _append_effect(dat, Effect(name=f"{t.name} requirement", effect_commands=[])), slot)
    trig.required_techs = tuple(reqs + [-1] * (6 - len(reqs)))
    trig.required_tech_count = t.required_tech_count
    gate = _append_tech(dat, trig)
    t.required_techs = (gate, need, -1, -1, -1, -1)
    t.required_tech_count = 2


def add_unit_need(dat, slot: int, uid: int, need: int) -> str:
    """Make tree unit or building `uid` wait for tech `need` too, for this
    civ only: "" when done, else why not (needs_plan).  See _apply_node_needs;
    a later "Available from" age is the same with the age's tech."""
    from civ_appender import _add_alt_prereq, _add_auto_fire_tech, _append_tech, shipped_tech_copy
    units = dat.civs[slot].units
    plan = needs_plan(dat, slot, uid)
    if not plan["ok"]:
        return plan["why"]
    tid = plan["tech"]
    if tid is None:
        for f in unit_forms(dat, units, uid):
            units[f].enabled = 0
        _add_auto_fire_tech(dat, slot, [EffectCommand(type=2, a=uid, b=1, c=-1, d=0.0)],
                            name=f"{units[uid].name} (needs {dat.techs[need].name})", reqs=(need,))
    elif dat.techs[tid].civ == slot:
        _with_need(dat, slot, dat.techs[tid], need)
    else:
        tt = dat.effects[dat.civs[slot].tech_tree_id]
        copy = shipped_tech_copy(dat, tid, slot)
        _with_need(dat, slot, copy, need)
        new = _append_tech(dat, copy)
        tt.effect_commands = [c for c in tt.effect_commands if not (c.type == 8 and int(c.a) == tid)]
        tt.effect_commands.append(EffectCommand(type=102, a=-1, b=-1, c=-1, d=float(tid)))
        _add_alt_prereq(dat, tid, new)
    return ""


def _apply_node_needs(dat, slot: int, overrides: dict, civ_result: dict) -> int:
    """The tree page's "Also needs" (#144): a unit or building that waits for a
    tech, as the game's Hand Cannoneer waits for Chemistry.  Techs are shared
    by every civ, so this civ gets a private copy of the make-available tech
    needing the tech too, and the original is switched off for it (the
    private-copy step in _resolve_button_collisions: the type=8 dropped, a
    type=102 added); whatever needed the original takes the copy.  A unit there
    from the start (no make-available tech) is switched off and given one of
    this civ's own.  Returns the number of nodes changed."""
    from copy import deepcopy
    from civ_schema import norm_unit_edits
    from civ_appender import _add_alt_prereq, _add_auto_fire_tech, _append_tech, unit_label
    warnings = civ_result.setdefault("warnings", [])
    tt = dat.effects[dat.civs[slot].tech_tree_id]
    n = 0
    for k, e in sorted(norm_unit_edits(overrides.get("unit_edits")).items(), key=lambda kv: int(kv[0])):
        need = e.get("needs")
        if need is None:
            continue
        uid = int(k)
        units = dat.civs[slot].units
        if not 0 <= need < len(dat.techs) or not 0 <= uid < len(units) or units[uid] is None:
            continue
        name = unit_label(dat, slot, uid)
        why = add_unit_need(dat, slot, uid, need)
        if why:
            warnings.append(f"{name}: can't wait for {dat.techs[need].name} ({why}).")
            continue
        civ_result.setdefault("node_needs", {})[uid] = need
        print(f"       {name}: waits for {dat.techs[need].name} ({need})")
        n += 1
    return n


def _apply_building_upgrades(dat, slot: int, overrides: dict, civ_def: dict, civ_result: dict) -> int:
    """The game's own building upgrades a tree "+" added (#141): Revetments,
    Palisade Wall to Fortified Palisade Wall, as a tech of this civ's own at the
    Town Center.  Its effect is a copy of the game's (580: the upgrade, and the
    Palisade Gates' HP doubled), its name and tooltips the game's strings, as
    Fortified Wall does for stone walls (tech 194 at the University).  The
    upgrade redirects the build button because 119 trains from the Villager's
    palisade slot, as 72 does.  Returns the number added."""
    from civ_schema import norm_building_upgrades
    from copy import deepcopy
    from added_lines import BUILDING_UPGRADES, AGE_TECHS, _RES, _costs, _hotkey, _occupied, _ANY_BUTTONS
    from civ_appender import (_OWN_STRING_NAMES, _append_effect, _append_tech, _editor_sid, _make_tech,
                              _grid_hotkeys, _tree_building_ids)
    warnings = civ_result.setdefault("warnings", [])
    done = civ_result.setdefault("building_upgrades", [])
    tree = _tree_building_ids(civ_def)                   # empty: every building
    made: dict[str, tuple[int, int]] = {}                # id -> (its tech, its button), for one that comes after
    taken: set[int] = set()                              # buttons these upgrades took (_occupied misses them)
    for e in norm_building_upgrades(overrides.get("building_upgrades")):
        spec = BUILDING_UPGRADES[e["id"]]
        units = dat.civs[slot].units
        first = spec.get("upgrades", (spec["from"],))[0]
        if tree and first not in tree:
            warnings.append(f"{spec['name']}: this civ has no {units[first].name}, so it was left out.")
            continue
        after = spec.get("after")
        if after and after not in made:
            warnings.append(f"{spec['tech']}: it needs {BUILDING_UPGRADES[after]['tech']}, so it was left out.")
            continue
        used = _occupied(dat, slot, civ_def, spec["at"]) | taken
        # One that comes after takes the button of the one it needs, which is
        # gone by then, as Fortified Wall follows Stone Wall (qa_32: a button
        # of its own landed under the Imperial Age's).
        # Or the game tech it follows, whose button it takes (City Walls after
        # Fortified Wall).
        frees = spec.get("button_of")
        btn = made[after][1] if after else next(
            (rl.button_id for rl in dat.techs[frees].research_locations if rl.location_id == spec["at"]), None) \
            if frees is not None else next(
            (b for b in _ANY_BUTTONS if b not in used and (b - 1) % 20 >= 5), None)
        if btn is None:
            warnings.append(f"{spec['tech']}: no free button at the Town Center, so it was left out.")
            continue
        if spec.get("city_walls"):
            from civ_appender import city_wall_commands
            names = civ_result.setdefault("bonus_results", {}).setdefault("extra_unit_strings", [])
            cmds = city_wall_commands(dat, slot, names)
            civ_result.setdefault("renamed_units", {})[spec["to"]] = names[-1]["sid"]
        elif "effect" in spec:
            cmds = [deepcopy(c) for c in dat.effects[spec["effect"]].effect_commands]
        else:
            cmds = [EffectCommand(type=3, a=a, b=spec["to"], c=-1, d=0.0) for a in spec["upgrades"]]
        gates = spec.get("gates")
        if gates:
            cmds = _gates_to_fort_gates(dat, slot, gates, cmds, civ_result)
        if spec.get("wall"):
            _ready_wall(dat, slot, spec, civ_result)
        g = spec.get("gate_hp")
        if g:
            # Up from what the step before set (Revetments' 500), as the game's
            # own effect 580 raises the Palisade Gates: x HP on every part.
            cmds += [EffectCommand(type=5, a=g["from"] + i, b=-1, c=0,
                                   d=g["hp"] / units[g["from"] + i].hit_points) for i in range(g["parts"])]
        eff = _append_effect(dat, Effect(name=f"{spec['tech']} (civ {slot})", effect_commands=cmds))
        if "template" in spec:
            name_sid = dat.techs[spec["template"]].language_dll_name
        else:
            # No tech for it in the game: a name of our own, the way an added
            # line's upgrade gets one.
            name_sid = _editor_sid(dat)
            _OWN_STRING_NAMES[name_sid] = spec["tech"]
            civ_result.setdefault("bonus_results", {}).setdefault("extra_tech_strings", []).append({
                "sid": name_sid, "name": spec["tech"], "label": f"Research {spec['tech']}",
                "hover": f"Research <b>{spec['tech']}<b> (<cost>)\\n{spec['hover']}"})
        tech = _make_tech(spec["tech"], eff, slot, age_req=AGE_TECHS[e["age"]], location=spec["at"],
                          button=btn, research_time=e["time"], icon_id=dat.techs[194].icon_id,
                          lang_name=name_sid, lang_desc=name_sid + 1000, lang_help=name_sid + 21000,
                          hot_key_id=_hotkey(_grid_hotkeys(dat), spec["at"], btn, -1))
        need = made[after][0] if after else spec.get("needs")
        if need is not None:
            tech.required_techs = (AGE_TECHS[e["age"]], need, -1, -1, -1, -1)
            tech.required_tech_count = 2
        tech.resource_costs = _costs({_RES[r]: a for r, a in e["cost"].items()})
        tid = _append_tech(dat, tech)
        made[e["id"]] = (tid, btn)
        taken.add(btn)
        done.append({"id": e["id"], "tech": tid, "from": spec["from"], "to": spec["to"],
                     "name": spec["name"], "age": e["age"], "at": spec["at"]})
        print(f"       {spec['tech']}: {spec['name']} at building {spec['at']} (age {e['age']}), tech {tid}")
    return len(done)


def retarget_upgrade_cards(dat, civ_result: dict) -> int:
    """A custom bonus card on Revetments or Fort Walls (#173) was built before
    their techs existed, naming added_lines.UPGRADE_CARD_TECHS' placeholder:
    point its cost and time commands at this civ's own tech, or drop them
    when the tree has no such upgrade — a command on a tech id the game
    doesn't have must never reach it.  Cards are built per civ just before
    this, so any placeholder left is this civ's.  Returns commands changed."""
    from added_lines import BUILDING_UPGRADES, UPGRADE_CARD_TECHS
    made = {UPGRADE_CARD_TECHS[d["id"]]: d["tech"] for d in civ_result.get("building_upgrades", [])
            if d["id"] in UPGRADE_CARD_TECHS}
    key_of = {v: k for k, v in UPGRADE_CARD_TECHS.items()}
    changed, missing = 0, set()
    for eff in dat.effects:
        cmds = getattr(eff, "effect_commands", None)
        if not cmds or not any(c.type in (101, 103) and c.a in key_of for c in cmds):
            continue
        kept = []
        for c in cmds:
            if c.type in (101, 103) and c.a in key_of:
                changed += 1
                if c.a not in made:
                    missing.add(key_of[c.a])
                    continue
                c.a = made[c.a]
            kept.append(c)
        eff.effect_commands = kept
    for key in sorted(missing):
        civ_result.setdefault("warnings", []).append(
            f"A custom bonus changes {BUILDING_UPGRADES[key]['tech']}, but this civ's tree doesn't have it, "
            f"so that part does nothing. Add it from the tech tree's \"+\".")
    return changed


def _ready_wall(dat, slot: int, spec: dict, civ_result: dict) -> None:
    """Fort Walls' wall (BUILDING_UPGRADES' note): this civ's Fort Wall takes
    `wall`'s HP, armour and price, and a name of our own with the Fortified
    Palisade Wall's tooltip — the game names it (21297) but has no tooltip
    for it.  It already trains from the palisade's Villager slot."""
    from civ_appender import (_OWN_STRING_NAMES, _creation_sid, _editor_sid, _extended_tooltip_sid,
                              _help_sid)
    from build_civ import rich_unit_tooltip
    w, unit = spec["wall"], dat.civs[slot].units[spec["to"]]
    _wall_stats(unit, w)
    sid = _editor_sid(dat)
    _OWN_STRING_NAMES[sid] = spec["name"]
    unit.language_dll_name, unit.language_dll_creation, unit.language_dll_help = (
        sid, _creation_sid(sid), _help_sid(sid))
    rich = rich_unit_tooltip(dat, spec["from"], spec["name"])
    if rich:
        rich = re.sub(r"(\(<cost>\)\\n).*?(<i>)", lambda m: m.group(1) + w["help"] + m.group(2), rich, count=1)
    civ_result.setdefault("bonus_results", {}).setdefault("extra_unit_strings", []).append({
        "sid": sid, "name": spec["name"], "desc_sid": _help_sid(sid),
        "help_text": rich or format_unit_tooltip_help(unit, spec["name"]),
        "ext_sid": _extended_tooltip_sid(sid),
        "ext_text": rich or format_unit_extended_tooltip(unit, spec["name"]),
    })
    civ_result.setdefault("renamed_units", {})[spec["to"]] = sid


_RES_IDS = {"food": 0, "wood": 1, "stone": 2, "gold": 3}


def _wall_stats(unit, w: dict) -> None:
    """A `wall` spec's HP, armour and price on the unit (the Fort Wall's)."""
    unit.hit_points = w["hp"]
    for a in unit.type_50.armours:
        if a.class_ in w["armour"]:
            a.amount = w["armour"][a.class_]
    unit.type_50.displayed_melee_armour = w["armour"][4]
    unit.creatable.displayed_pierce_armour = w["armour"][3]
    res = {_RES_IDS[r]: a for r, a in w["cost"].items()}
    for rc in unit.creatable.resource_costs:
        if rc.type in res:
            rc.amount = res.pop(rc.type)


def upgraded_wall(dat, slot: int, uid: int):
    """A copy of the wall a building upgrade readies (the Fort Wall, the City
    Wall) as the build leaves it, for the tree editor's stats; None for any
    other unit."""
    from copy import deepcopy
    from added_lines import BUILDING_UPGRADES
    spec = next((v for v in BUILDING_UPGRADES.values() if v["to"] == uid), None)
    if spec is None:
        return None
    units = dat.civs[slot].units
    unit = deepcopy(units[uid])
    if spec.get("wall"):
        _wall_stats(unit, spec["wall"])
    elif spec.get("city_walls"):
        from civ_appender import ready_city_wall
        ready_city_wall(unit, units[spec["from"]])
    return unit


def _gates_to_fort_gates(dat, slot: int, gates: dict, cmds: list, civ_result: dict) -> list:
    """Revetments' gates (BUILDING_UPGRADES' note): every Palisade Gate part
    upgrades to its Fort Gate part, in place of the game's HP x2.  The Fort
    Gate parts are this civ's own data: the Palisade Gate's price and train
    locations (so the Villager's gate button moves to it, as quirk 3 needs),
    `hp`, and a name of our own with the Palisade Gate's tooltip.  Returns the
    effect's commands."""
    from civ_appender import (_OWN_STRING_NAMES, _creation_sid, _editor_sid, _extended_tooltip_sid,
                              _help_sid)
    from copy import deepcopy
    from build_civ import rich_unit_tooltip
    units = dat.civs[slot].units
    pairs = [(gates["from"] + i, gates["to"] + i) for i in range(gates["parts"])]
    olds = {a for a, _ in pairs}
    out = [c for c in cmds if not (c.type in (4, 5) and int(c.a) in olds)]
    sid = _editor_sid(dat)
    _OWN_STRING_NAMES[sid] = gates["name"]
    for a, b in pairs:
        old, new = units[a], units[b]
        out.append(EffectCommand(type=3, a=a, b=b, c=-1, d=0.0))
        new.hit_points = gates["hp"]
        new.creatable.resource_costs = deepcopy(old.creatable.resource_costs)
        new.creatable.train_locations = deepcopy(old.creatable.train_locations)
        new.language_dll_name, new.language_dll_creation, new.language_dll_help = (
            sid, _creation_sid(sid), _help_sid(sid))
    head = units[pairs[3][1]]                           # the one on the Villager's button (792 -> 2682)
    rich = rich_unit_tooltip(dat, pairs[3][0], gates["name"])
    if rich:
        rich = rich.replace("Fragile wooden gate", "Reinforced wooden gate")
    civ_result.setdefault("bonus_results", {}).setdefault("extra_unit_strings", []).append({
        "sid": sid, "name": gates["name"], "desc_sid": _help_sid(sid),
        "help_text": rich or format_unit_tooltip_help(head, gates["name"]),
        "ext_sid": _extended_tooltip_sid(sid),
        "ext_text": rich or format_unit_extended_tooltip(head, gates["name"]),
    })
    civ_result.setdefault("renamed_units", {}).update({b: sid for _, b in pairs})
    return out


# ── The whole DAT write for one civ ───────────────────────────────────────────

def _uu_tier_edits(uu: dict, info: dict) -> dict:
    """{"<unit id>": edit} for a unique unit's tiers (civ_schema.norm_uu_edits),
    for _apply_unit_edits and _apply_unit_skins."""
    from civ_schema import norm_uu_edits
    ids = {"base": info.get("unit_id"), "elite": info.get("elite_id")}
    return {str(ids[tier]): e for tier, e in norm_uu_edits(uu.get("edits")).items()
            if isinstance(ids.get(tier), int) and not (tier == "elite" and ids["elite"] == ids["base"])}


def apply_civ_with_overrides(dat, civ_def: dict, slot: int,
                             overrides: dict | None = None) -> tuple[dict, dict | None]:
    """apply_civ plus every post-apply patch, in the order all three build
    routes run them.  Returns (civ_result, uu_info).

    overrides — the dict the UU/UT/hero patches read: the wizard passes its
    draft, the other routes the civ_def itself (the default).  One function so
    the stats preview (fu_stats) sees exactly the DAT a build writes."""
    from civ_appender import apply_civ
    from build_civ import _resolve_uu_info
    from retired_cards import retire_cards
    # Retired unit cards move to their home in the tree, hero panel or a Look
    # before anything reads the civ, so a saved file or KM import keeps what it
    # had.  In place: the routes read the civ again after this (the hero's
    # strings come from its hero_unit).
    overrides = civ_def if overrides is None else overrides
    for n in retire_cards(civ_def, dat):
        print(f"       {n}")
    if overrides is not civ_def:
        retire_cards(overrides, dat)
    civ_result = apply_civ(dat, civ_def, target_slot=slot)
    uu_info = _resolve_uu_info(civ_def, dat, slot, civ_result)
    _override_ut_costs(dat, civ_result, overrides)
    _apply_uu_overrides(dat, slot, uu_info, overrides, civ_result=civ_result)
    second = civ_result.get("second_uu")
    if second:
        _apply_uu_overrides(dat, slot, {"unit_id": second["unit_id"], "elite_id": second["elite_id"]},
                            overrides, key="second_uu", button=_SECOND_UU_BUTTON, civ_result=civ_result)
        elite_up = norm_elite_upgrade((overrides.get("second_uu") or {}).get("elite_upgrade"))
        et = second.get("elite_tech")
        if elite_up and isinstance(et, int) and 0 <= et < len(dat.techs):
            _set_tech_cost_time(dat.techs[et], elite_up["cost"], elite_up["time"])
        if (overrides.get("second_uu") or {}).get("no_elite") and et != second.get("make_avail"):
            switch_off_tech(dat, slot, et, "the second unique unit's Elite")
    _refresh_uu_tooltips(dat, slot, civ_result)
    _own_elite_upgrade_strings(dat, slot, civ_result, uu_info)
    _apply_hero_unit(dat, slot, overrides)
    _apply_unit_edits(dat, slot, overrides)
    civ_result["drop_offs"] = drop_offs(dat, slot, overrides)
    _apply_tech_edits(dat, slot, overrides, civ_result.setdefault("warnings", []))
    _apply_age_moves(dat, slot, overrides, civ_result)
    _apply_node_needs(dat, slot, overrides, civ_result)
    _apply_building_upgrades(dat, slot, overrides, civ_def, civ_result)
    # Those ready their walls (the City Wall's 4800 HP) over the edits above;
    # the tree's edits on one come after, so they win.
    walls = {str(d["to"]) for d in civ_result.get("building_upgrades", [])}
    own = {k: v for k, v in (overrides.get("unit_edits") or {}).items() if str(k) in walls}
    if own:
        _apply_unit_edits(dat, slot, {"unit_edits": own})
    retarget_upgrade_cards(dat, civ_result)
    _apply_unit_skins(dat, slot, overrides, civ_result)
    _apply_unit_names(dat, slot, overrides, civ_result, uu_info)
    from civ_appender import refresh_mercenary_unit
    refresh_mercenary_unit(dat, slot)       # after the unique unit's look, stats and name (#142)
    # The auras' hover texts (civ_appender.aura_string), into the strings
    # every route writes.
    auras = (getattr(dat, "_ef_aura_strings", None) or {}).pop(slot, [])
    civ_result.setdefault("bonus_results", {}).setdefault("extra_unit_strings", []).extend(auras)
    return civ_result, uu_info
