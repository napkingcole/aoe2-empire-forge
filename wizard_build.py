"""
wizard_build.py — build pipeline for the single-civ New Civ wizard.

Mirrors the per-civ logic in build_all.py's big loop, but reads everything
from a wizard draft dict instead of a KM JSON file on disk.
"""

import io
import json
import re
import zipfile
from pathlib import Path

import build_report
from build_all import (
    _kv_text, hero_string_lines, civ_tip_lines, civ_description, drop_unavailable, age_move_texts,
    ut_name_and_desc, ut_selection_text, ut_research_label,
    _build_combined_data_zip, dat_json_files,
    _build_combined_ui_zip,
    ai_script_files,
    _ut_name,
    _BONUS_NAMES,
    _TEAM_BONUS_NAMES,
    vanilla_civ_descriptions,
    DLL_CREATION_OFFSET,
    DLL_HELP_OFFSET,
    DLL_TECH_TREE_OFFSET,
)
from build_civ import (
    AI_PER_STUB,
    LANGUAGES,
    KM_TECHTREE_ORDER,
    _find_civ_slot,
    _civ_techtree_index,
    _canonical_techtree_id,
    civ_name_sid,
    civ_roster,
    keeps_vanilla_hover, rich_unit_tooltip, renamed_uu_tooltip, uu_owns_strings,
    _patch_per_civ_techtree,
    _find_civ_techtrees_folder,
    _decode_flag,
    uu_cost_text,
)
from civ_appender import (
    assign_all_languages, get_civ_bonuses, get_team_bonuses, team_card_texts, card_homes,
    get_km_uu_index, _KM_UU_NAMES,
)
from civ_overrides import apply_civ_with_overrides
from civ_schema import norm_added_lines, norm_building_ages, norm_building_upgrades, norm_donjon_uu, norm_second_uu
from dat_reader import load_dat
import custom_bonus


# ── Draft → civ_def ──────────────────────────────────────────────────────────

def _draft_to_civ_def(draft: dict) -> dict:
    """Convert wizard draft JSON to the civ_def format expected by apply_civ."""
    civ_bonuses = [
        [b["id"], b.get("multiplier", 1)]
        for b in draft.get("bonuses", [])
    ]

    uu = draft.get("unique_unit") or {}
    km_idx   = uu.get("km_idx")
    uu_slot  = [km_idx] if km_idx is not None else []

    # [id, mult, pool]: either slot may hold either pool's presets, and the
    # preset ids only mean something within their pool (civ_appender.UT_SLOT_TIER).
    castle_effects = [
        [e["id"], e.get("multiplier", 1), e.get("tier") or "castle"]
        for e in (draft.get("castle_ut") or {}).get("effects", [])
    ]
    imp_effects = [
        [e["id"], e.get("multiplier", 1), e.get("tier") or "imperial"]
        for e in (draft.get("imperial_ut") or {}).get("effects", [])
    ]

    # Support both new array form (team_bonuses) and old single form (team_bonus)
    team_bonuses_list = draft.get("team_bonuses") or []
    if not team_bonuses_list and draft.get("team_bonus"):
        team_bonuses_list = [draft["team_bonus"]]
    team_slot = [[tb["id"], tb.get("multiplier", 1)] for tb in team_bonuses_list]

    civ_def: dict = {
        "alias":        draft.get("alias", "Custom Civ"),
        "description":  draft.get("tagline", ""),
        "architecture": draft.get("architecture", 2),
        "language":     draft.get("language", 0),
        # Drafts saved before the wizard renamed these carry only the *_model
        # keys.  apply_civ has its own *_model fallback, but writing "wonder"
        # unconditionally here shadowed it, so those older drafts silently lost
        # their Castle/Wonder choice and got the Britons clone's graphics.
        "wonder":       draft.get("wonder",  draft.get("wonder_model", -1)),
        "castle":       draft.get("castle",  draft.get("castle_model", -1)),
        "bonuses": [civ_bonuses, uu_slot, castle_effects, imp_effects, team_slot],
        "tree": [
            (draft.get("tree") or {}).get("units", []),
            (draft.get("tree") or {}).get("buildings", []),
            (draft.get("tree") or {}).get("techs", []),
        ],
        "long_range_ship":       draft.get("long_range_ship"),
        "long_range_ship_elite": draft.get("long_range_ship_elite", True),
        "starting_scout":        draft.get("starting_scout"),
        "monk_skin":             draft.get("monk_skin"),
        "monastery_skin_building": draft.get("monastery_skin_building"),
        "waypoint_flag":         draft.get("waypoint_flag"),
        # DAT civ indexes whose Trade Cart / King / Villager are copied (#157; civ_appender.UNIT_SKIN_AXES).
        "trade_cart_skin":        draft.get("trade_cart_skin"),
        "king_skin":              draft.get("king_skin"),
        "villager_skin":          draft.get("villager_skin"),
        "building_ages":           norm_building_ages(draft.get("building_ages")),       # #146 (civ_appender.BUILDING_AGE_LOOKS)
        # Which line keeps page 1 where two share a training button — read by
        # civ_appender._resolve_button_collisions; absent means the default table.
        "button_moves":          draft.get("button_moves") or [],
        # Player-composed cards — civ_appender._apply_custom_bonuses.
        "custom_bonuses":        draft.get("custom_bonuses") or [],
        # Library cards picked as team bonuses (#54) — _apply_placed_cards.
        "custom_team_bonuses":   draft.get("custom_team_bonuses") or [],
        # The tree page's "+ Add Unit" lines — added_lines.apply_added_lines.
        "added_lines":           norm_added_lines(draft.get("added_lines")),
        # Read by added_lines.apply_also_train_at ("Also train at" on a tree
        # line); the stat edits themselves go through the draft as overrides.
        "unit_edits":            draft.get("unit_edits") or {},
        # The game's own building upgrades (Revetments, #141) — civ_overrides._apply_building_upgrades.
        "building_upgrades":     norm_building_upgrades(draft.get("building_upgrades")),
        # A second unique unit at the Castle — civ_appender._apply_second_uu.
        "second_uu":             norm_second_uu(draft.get("second_uu")),
        # When the Donjon trains the unique units — civ_appender._donjon_uu_feudal (2.8.0).
        "donjon_uu":             norm_donjon_uu(draft.get("donjon_uu")),
        # Past retired_cards' one-time tree cleanup (its TREE_VERSION).
        "tree_version":          draft.get("tree_version"),
    }
    # A Custom UT's library cards (#75), read by civ_appender.get_ut_cards.  The
    # same shape the draft and saved files use; `effects` mirrors bonuses[2]/[3]
    # so get_ut_entries reads the same list on either branch.
    for key, effects in (("castle_ut", castle_effects), ("imperial_ut", imp_effects)):
        ut = draft.get(key) or {}
        if ut.get("custom_bonuses"):
            civ_def[key] = {"mode": ut.get("mode", "vanilla"),
                            "effects": [{"id": e[0], "multiplier": e[1], "tier": e[2]} for e in effects],
                            "custom_bonuses": ut["custom_bonuses"]}

    # UU name/description override — passed under unique_unit so km_custom_uu can
    # pick it up for custom presets; vanilla UU names come from the DAT.
    # The description matters here as well as in the string block: apply_civ
    # bakes it into the KM-custom UU's Castle hover tooltip, and dropping it
    # left that tooltip with stats but no flavour text (issue #34).
    if uu.get("name") or uu.get("description") or uu.get("appearance") is not None:
        civ_def["unique_unit"] = {
            k: uu[k] for k in ("name", "description", "appearance", "keep_projectile", "no_elite", "builds")   # #200, #179, #194
            if uu.get(k) not in (None, "", False)
        }

    # Hero unit is NOT added to tree[0] — adding it would create a vanilla type=8
    # in the TT effect, making the hero immediately trainable from Castle Age.
    # Instead, _apply_hero_unit creates an Imperial Age auto-fire tech (full_tech_mode=1)
    # that fires EC_ENABLE(hero_id, 1) only when Imperial Age is reached.
    #
    # It still has to reach apply_civ: civ_appender._place_hero moves it to its
    # own Castle button and the button planner counts it.  Without this key the
    # wizard route left the hero on its vanilla button — the Trebuchet's.
    if draft.get("hero_unit"):
        civ_def["hero_unit"] = draft["hero_unit"]

    # Emblem: wizard stores a data-URI under draft.emblem;
    # _decode_flag expects it under civ_def["customFlagData"].
    emblem = draft.get("emblem", "")
    if emblem and emblem.startswith("data:image"):
        civ_def["customFlagData"] = emblem

    return civ_def


# ── Main build function ──────────────────────────────────────────────────────

def build_wizard_mod(draft: dict, dat_path: str, replace_civ: str) -> bytes:
    """
    Build a complete mod zip from a wizard draft.

    Returns the outer zip bytes containing two inner zips:
        {prefix}-data.zip  — DAT + CivTechTrees + civilizations.json
        {prefix}-ui.zip    — language strings + emblems + voice files + AI stubs
    and {prefix}-build-report.txt (build_report.py).
    """
    civ_def  = _draft_to_civ_def(draft)
    alias    = civ_def["alias"]
    mod_name = f"{alias}"
    prefix   = re.sub(r"[^A-Za-z0-9_-]", "_", alias).lower() or "custom_civ"

    dat_path_obj = Path(dat_path)
    ct_folder    = _find_civ_techtrees_folder(dat_path_obj)

    dat = load_dat(dat_path)

    # ── Find replacement slot ────────────────────────────────────────────────
    slot = _find_civ_slot(dat, replace_civ)
    if slot is None:
        raise ValueError(f"Cannot find a civ named {replace_civ!r} in the DAT file.")

    ui_civ_name = dat.civs[slot].name
    # Slot-keyed, so a DLC that appends civs needs no code change and a civ
    # replacing Saxons no longer writes its name over Britons (sid 10271).
    name_sid    = civ_name_sid(ui_civ_name, dat_path, slot=slot) or 10271

    # ── Apply civ to DAT ────────────────────────────────────────────────────
    # UT costs, UU stat overrides and the hero read the draft itself.
    with build_report.capture() as civ_log:
        civ_result, uu_info = apply_civ_with_overrides(dat, civ_def, slot, draft)
    print(f"       UU overrides: uu_info={uu_info}", flush=True)

    # ── Language (voice) assignment ─────────────────────────────────────────
    lang_val = civ_result["lang_val"]
    assign_all_languages(dat, [(civ_result["civ_index"], lang_val)])

    # ── String building ──────────────────────────────────────────────────────
    string_lines: dict[str, list[str]] = {lang: [] for lang in LANGUAGES}

    # UT display names and descriptions — prefer wizard draft, fall back to _ut_name default
    castle_ut_name = (
        ((draft.get("castle_ut") or {}).get("name") or "").strip()
        or _ut_name(None, castle=True)
    )
    imp_ut_name = (
        ((draft.get("imperial_ut") or {}).get("name") or "").strip()
        or _ut_name(None, castle=False)
    )
    # The raw names go to the CivTechTrees JSON (json.dumps escapes for itself);
    # everything below is written into strings lines, so it goes through _kv_text.
    castle_ut_name_raw, imp_ut_name_raw = castle_ut_name, imp_ut_name
    castle_ut_name, imp_ut_name = _kv_text(castle_ut_name), _kv_text(imp_ut_name)
    castle_ut_desc_text = _kv_text(((draft.get("castle_ut") or {}).get("description") or "").strip())
    imp_ut_desc_text    = _kv_text(((draft.get("imperial_ut") or {}).get("description") or "").strip())

    # UU info for icon + string IDs (resolved earlier, before _apply_uu_overrides)
    # `or ""` rather than a .get default: the wizard stores an untouched field as
    # null, not as a missing key, so the default never fires and .strip() blew up
    # on None for any civ whose UU name/description was left blank.
    uu_override_name = _kv_text(((draft.get("unique_unit") or {}).get("name") or "").strip())
    uu_override_desc = _kv_text(((draft.get("unique_unit") or {}).get("description") or "").strip())

    # Extract training cost from the UU units after apply_civ AND after
    # _apply_uu_overrides, so the tooltip quotes the cost the player will
    # actually be charged rather than the vanilla one.  Done for the elite tier
    # too: its hover used to be a bare "Create <b>Elite X<b>" with no cost or
    # description at all, which is half of what issue #34 describes.
    _uu_cost_str: str = uu_cost_text(dat, slot, uu_info.get("unit_id")) if uu_info else ""
    _uu_elite_cost_str: str = uu_cost_text(dat, slot, uu_info.get("elite_id")) if uu_info else ""
    uu_display = (
        uu_override_name or (uu_info["name"] if uu_info else "Unique Unit")
    )

    # civilizations.json override metadata
    civs_overrides: dict[int, dict] = {
        slot: {
            "name_sid":           name_sid,
            "icon_id":            uu_info["icon_id"] if uu_info else None,
            "uu_unit_id":         uu_info["unit_id"]  if uu_info else None,
            "uu_elite_id":        uu_info["elite_id"] if uu_info else None,
            "uu_upgrade_tech_id": civ_result.get("km_uu_elite_tech_id"),
            # The civ's own UTs, for civilizations.json (patch_civilizations_list).
            "castle_ut_tech_id": civ_result.get("castle_ut_tech_id"),
            "imp_ut_tech_id":    civ_result.get("imp_ut_tech_id"),
            # "+ Add Unit" lines: their AI role (added_lines.patch_unitline_roles).
            "added_lines":       civ_result.get("added_lines") or [],
            # Drop-off buildings, for dropsites.json (civ_overrides.patch_dropsites).
            "drop_offs":         civ_result.get("drop_offs") or [],
            # Its Pasture Mill upgrades, for the AI script (civ_overrides.patch_ai_pastures).
            "pastures":          __import__("civ_overrides").pasture_ai(civ_result),
            "uu_name_sid":        uu_info["dll_name"] if uu_info else None,
            "uu_desc_sid":        uu_info["dll_help"] if uu_info else None,
        }
    }

    # Build civ-picker description string
    tagline      = _kv_text(civ_def.get("description", "") or "")
    alias_kv     = _kv_text(alias)
    civ_bonuses  = drop_unavailable(get_civ_bonuses(civ_def), civ_result)
    team_entries = drop_unavailable(get_team_bonuses(civ_def), civ_result, team=True)

    bullets = []
    for entry in civ_bonuses:
        if not isinstance(entry, list):
            continue
        txt  = _BONUS_NAMES.get(str(entry[0]), "")
        mult = entry[1] if len(entry) > 1 else 1
        if txt:
            bullets.append(txt + (f" [x{mult}]" if mult > 1 else ""))
    bullets += [custom_bonus.card_text(card) for card in card_homes(civ_def)["civ"]]
    bullets += age_move_texts(civ_result)                   # #149
    # Team bonus ids are their own namespace, not civ bonus ids — every one
    # of the 83 resolves to different text in _BONUS_NAMES, and none are
    # missing, so reading the civ table here printed a confidently wrong
    # team bonus on the civ-selection screen with nothing to make it obvious.
    tb_lines = [
        _TEAM_BONUS_NAMES.get(str(e[0]), "")
        for e in team_entries if isinstance(e, list)
    ]
    tb_lines = [t for t in tb_lines if t] + team_card_texts(civ_def)
    # Name AND description of each UT (issue #36); one writer for all routes.
    full_desc = civ_description(tagline or alias_kv, bullets, uu_display,
                                [(castle_ut_name, castle_ut_desc_text),
                                 (imp_ut_name, imp_ut_desc_text)], tb_lines)

    castle_ut_sid      = civ_result["castle_ut_sid"]
    imp_ut_sid         = civ_result["imp_ut_sid"]
    castle_ut_desc_sid = civ_result["castle_ut_desc_sid"]
    imp_ut_desc_sid    = civ_result["imp_ut_desc_sid"]
    castle_ut_help_sid = civ_result.get("castle_ut_help_sid")
    imp_ut_help_sid    = civ_result.get("imp_ut_help_sid")

    # Elite UU label for string writes
    uu_elite_dll:  int | None = None
    uu_elite_name: str | None = None
    if uu_info:
        elite_uid = uu_info.get("elite_id")
        if elite_uid is not None and elite_uid != uu_info["unit_id"]:
            try:
                uu_elite_dll  = dat.civs[slot].units[elite_uid].language_dll_name
                uu_elite_name = f"Elite {uu_display}"
            except (IndexError, AttributeError):
                pass

    # Hero name / tooltips: one helper for all three routes (build_all).
    hero_lines = hero_string_lines(dat, slot, draft.get("hero_unit"))
    hero_lines += civ_tip_lines(slot, bullets, uu_display,
                                [ut_name_and_desc(castle_ut_name, castle_ut_desc_text),
                                 ut_name_and_desc(imp_ut_name, imp_ut_desc_text)], tb_lines)

    for lang in LANGUAGES:
        # Civ name + click-to-play + description
        string_lines[lang].append(f'{name_sid} "{alias_kv}"')
        string_lines[lang].append(f'{name_sid + 80000} "Click to play as {alias_kv}."')
        string_lines[lang].append(f'{name_sid + 109879} "{full_desc}"')

        string_lines[lang].extend(hero_lines)

        # UT name + tooltip strings
        for ut_sid, desc_sid, ut_help_sid, full_name, ut_desc_text in (
            (castle_ut_sid, castle_ut_desc_sid, castle_ut_help_sid, castle_ut_name, castle_ut_desc_text),
            (imp_ut_sid,    imp_ut_desc_sid,    imp_ut_help_sid,    imp_ut_name,    imp_ut_desc_text),
        ):
            short, desc = ut_name_and_desc(full_name, ut_desc_text)
            string_lines[lang].append(f'{ut_sid} "{short}"')
            # +1000 is where the game keeps "Research Name (description)" — 116
            # of its 116 real unique techs do.  The civ selection pane reads the
            # unique techs from it, so writing the bare name left our civs
            # listing "Upgrade 1, Upgrade 2" where the Romans list "Ballistas
            # (Scorpions attack +33% faster; ...)".
            string_lines[lang].append(
                f'{ut_sid + DLL_CREATION_OFFSET} "{ut_research_label(short, desc)}"')
            help_body = f"Research <b>{short}<b> (<cost>)"
            if desc:
                help_body += f"\\n{desc}"
            # language_dll_help = name_sid+21000 (same slot KM uses; 60xxx pool range
            # is overwritten by campaign string files that load after the mod).
            string_lines[lang].append(f'{ut_sid + 21000} "{help_body}"')
            # NOTE: do not also write help_body to desc_sid.  desc_sid IS
            # ut_sid+DLL_CREATION_OFFSET (see _append_unique_tech_stubs), i.e. the
            # short Castle research-button LABEL written three lines up — sending
            # the full paragraph there gave that one id two conflicting
            # definitions and could render the whole tooltip on the button.
            string_lines[lang].append(f'{ut_sid + DLL_TECH_TREE_OFFSET} "{short}"')

        # Extra tech strings (e.g. bonus-specific research buttons)
        for ext in civ_result["bonus_results"].get("extra_tech_strings", []):
            sid, name = ext["sid"], ext["name"]
            string_lines[lang].append(f'{sid} "{name}"')
            _ext_label = ext.get("label") or f"Research {name}"
            string_lines[lang].append(f'{sid + DLL_CREATION_OFFSET} "{_ext_label}"')
            _ext_help = ext.get("hover") or f"Research <b>{name}<b> (<cost>)"
            string_lines[lang].append(f'{sid + DLL_HELP_OFFSET} "{_ext_help}"')
            string_lines[lang].append(f'{sid + 150000} "{name}"')
            # Some bonus techs (e.g. City Walls) use a separate help_sid from
            # UT_HELP_POOL_OFFSET so that language_dll_help points to a valid,
            # overridable vanilla string ID in the 60000s range.
            # language_dll_help = name+21000 (same slot as UTs; 60xxx pool is
            # overwritten by campaign files).
            string_lines[lang].append(f'{sid + 21000} "{_ext_help}"')

        # Extra unit strings (KM-custom UU names / Castle train-button text).
        # These are the richest version of the UU's text — real stats, the real
        # cost, the user's description — so the sids they claim are recorded and
        # the generic block below must not write over them.  It used to emit the
        # same ids a second time with a bare "Create <b>Elite X<b>", leaving the
        # engine to pick between two conflicting definitions of one string
        # (issue #34: a custom UU's cost and text not showing on hover).
        _owned_sids: set[int] = set()
        for ext in civ_result["bonus_results"].get("extra_unit_strings", []):
            sid, name = ext["sid"], ext["name"]
            string_lines[lang].append(f'{sid} "{name}"')
            string_lines[lang].append(f'{sid + DLL_CREATION_OFFSET} "Create {name}"')
            help_text = ext.get("help_text", name)
            desc_sid_u = ext.get("desc_sid", sid)
            string_lines[lang].append(f'{desc_sid_u} "{help_text}"')
            _owned_sids |= {sid, sid + DLL_CREATION_OFFSET, desc_sid_u}
            if "ext_sid" in ext:
                string_lines[lang].append(
                    f'{ext["ext_sid"]} "{ext.get("ext_text", name)}"')
                _owned_sids.add(ext["ext_sid"])

        def _put(sid: int, text: str) -> None:
            """Write a string unless extra_unit_strings already owns that id."""
            if sid not in _owned_sids:
                string_lines[lang].append(f'{sid} "{text}"')

        # UU display name strings
        if uu_info:
            dll = uu_info["dll_name"]
            _ext_sid_taken = (dll + 21000) in _owned_sids
            # Tech-tree viewer (cosmetic)
            _put(dll + 10000, uu_display)
            # Same rename test as the upload door: an explicit override, OR a
            # resolved name that no longer matches KM's table — which is how a
            # custom preset reads. Without the second half the unit kept its
            # original DAT name in game while the wizard showed the new one.
            # A renamed vanilla UU owns pool ids (_own_renamed_uu_strings):
            # always name it, or its pool id shows campaign text.
            _owns = bool(uu_info.get("vanilla") and uu_owns_strings(dll))
            _is_renamed = bool(uu_override_name) or (
                uu_display != _KM_UU_NAMES.get(get_km_uu_index(civ_def), uu_display)) or _owns
            if _is_renamed:
                # In-game overrides: base name, create button text, castle hover tooltip, help.
                # language_dll_help points to dll+100000; the game reads that for hover content.
                # Also write to dll+21000 unless extra_unit_strings already put stats there.
                desc_body = uu_override_desc or ""
                if _uu_cost_str:
                    desc_body = (desc_body + "\\n" + _uu_cost_str) if desc_body else _uu_cost_str
                _uu_hover = renamed_uu_tooltip(
                    dat, slot, uu_info, uu_info.get("unit_id"), uu_display, uu_override_desc or "",
                    f"Create <b>{uu_display}<b>" + (f"\\n{desc_body}" if desc_body else ""))
                _put(dll, uu_display)
                _put(dll + DLL_CREATION_OFFSET, f"Create {uu_display}")
                if not _ext_sid_taken:
                    _put(dll + 21000, _uu_hover)
                _put(dll + DLL_HELP_OFFSET, _uu_hover)
            elif keeps_vanilla_hover(uu_info, dll, False, uu_override_desc or "",
                                     dat, slot, uu_info.get("unit_id")):
                pass        # an unchanged vanilla UU keeps the game's richer tooltip
            elif _uu_cost_str:
                # No name override but write cost to Castle hover tooltip.
                _uu_hover = f"Create <b>{uu_display}<b>\\n{_uu_cost_str}"
                if not _ext_sid_taken:
                    _put(dll + 21000, _uu_hover)
                _put(dll + DLL_HELP_OFFSET, _uu_hover)
            else:
                _put(dll + DLL_HELP_OFFSET, f"Create <b>{uu_display}<b>")
        if uu_elite_dll and uu_elite_name:
            # Same ownership rule as the base UU above.  This block's texts are
            # deliberately plain — a bare "Create <b>Elite X<b>" with no cost or
            # stats — so letting it re-write ids that extra_unit_strings already
            # filled with the real tooltip was strictly a downgrade.
            _elite_body = uu_override_desc or ""
            if _uu_elite_cost_str:
                _elite_body = (f"{_elite_body}\\n{_uu_elite_cost_str}"
                               if _elite_body else _uu_elite_cost_str)
            _elite_hover = (f"Create <b>{uu_elite_name}<b>"
                            + (f"\\n{_elite_body}" if _elite_body else ""))
            _elite_hover = renamed_uu_tooltip(dat, slot, uu_info, (uu_info or {}).get("elite_id"),
                                              uu_elite_name, uu_override_desc or "", _elite_hover)
            _put(uu_elite_dll + 10000, uu_elite_name)
            if uu_override_name or (uu_info and uu_info.get("vanilla")
                                    and uu_owns_strings(uu_elite_dll)):
                _put(uu_elite_dll, uu_elite_name)
                _put(uu_elite_dll + DLL_CREATION_OFFSET, f"Create {uu_elite_name}")
                _put(uu_elite_dll + 21000, _elite_hover)
            if not keeps_vanilla_hover(uu_info, uu_elite_dll, bool(uu_override_name),
                                       uu_override_desc or "",
                                       dat, slot, (uu_info or {}).get("elite_id")):
                _put(uu_elite_dll + DLL_HELP_OFFSET, _elite_hover)

    # Vanilla civ-name + description fallbacks for all unmodified civs.
    # Driven by the live roster, so civs a DLC added keep their real names
    # instead of being skipped (the frozen list stopped at 59).
    # AoE2 DE key-value files are first-definition-wins, which is why the civ we
    # replaced has to be left out rather than overwritten later.
    roster = civ_roster(dat_path)
    for entry in roster[1:]:                       # slot 0 is Gaia
        sid = entry["name_sid"]
        if sid is None or sid == name_sid:
            continue
        vanilla_name = entry["name"]
        for lang in LANGUAGES:
            string_lines[lang].append(f'{sid} "{vanilla_name}"')
            string_lines[lang].append(f'{sid + 80000} "Click to play as {vanilla_name}."')
    # Descriptions exist only for the original 45 civs (sids 120150-120194),
    # indexed from Britons = 0, i.e. DAT slot - 1.
    replaced_pos = {name_sid - 10271}
    civ_descriptions = vanilla_civ_descriptions(dat_path)
    for i in range(45):
        if i in replaced_pos:
            continue
        sid  = 120150 + i
        text = civ_descriptions.get(sid)
        if text:
            for lang in LANGUAGES:
                string_lines[lang].append(f'{sid} "{text}"')

    # Sort strings: numeric ID ascending, insertion-order tie-break
    def _sort_key(indexed_line: tuple[int, str]) -> tuple[int, int]:
        idx, line = indexed_line
        try:
            return (int(line.split(" ", 1)[0]), idx)
        except ValueError:
            return (10**9, idx)

    combined_strings = {
        lang: "\n".join(line for _, line in sorted(enumerate(lines), key=_sort_key)) + "\n"
        for lang, lines in string_lines.items()
        if lines
    }

    # ── Button PNGs (emblem) ─────────────────────────────────────────────────
    button_pngs: dict[str, bytes] = {}
    flag_png = _decode_flag(civ_def)
    if flag_png:
        fn = _canonical_techtree_id(ui_civ_name, dat_path, slot=slot).lower()
        for variant in ("", "_hover", "_pressed"):
            button_pngs[f"menu_techtree_{fn}{variant}.png"] = flag_png

    # ── AI stubs ────────────────────────────────────────────────────────────
    ai_stubs: dict[str, bytes] = {
        f"resources/_common/ai/{alias} AI (pre-alpha).ai":  b"",
        f"resources/_common/ai/{alias} AI (pre-alpha).per": AI_PER_STUB,
    }

    # ── CivTechTrees JSON ────────────────────────────────────────────────────
    per_civ_tt: dict[str, bytes] = {}
    if ct_folder:
        vanilla_tt_name = _canonical_techtree_id(ui_civ_name, dat_path, slot=slot)
        per_civ_path    = ct_folder / f"{vanilla_tt_name}.json"
        if per_civ_path.exists():
            civ_result["castle_ut_name"] = castle_ut_name_raw
            civ_result["imp_ut_name"]    = imp_ut_name_raw
            patched = _patch_per_civ_techtree(
                per_civ_path, civ_def, dat=dat, slot=slot, civ_result=civ_result
            )
            if patched:
                per_civ_tt[f"{vanilla_tt_name}.json"] = patched
        for json_file in sorted(ct_folder.glob("*.json")):
            if json_file.name not in per_civ_tt:
                per_civ_tt[json_file.name] = json_file.read_bytes()

    # ── civilizations.json + unitlines.json ─────────────────────────────────
    dat_jsons = dat_json_files(dat_path, civs_overrides, per_civ_tt)

    # ── Package ──────────────────────────────────────────────────────────────
    data_zip = _build_combined_data_zip(
        dat, button_pngs, per_civ_tt,
        mod_name=mod_name, dat_jsons=dat_jsons,
    )
    ai_stubs.update(ai_script_files(dat_path, civs_overrides))       # the game's AI, patched (Pastures)
    ui_zip = _build_combined_ui_zip(
        ai_stubs, button_pngs, combined_strings,
        mod_name=mod_name, lang_values={lang_val}, dat_path=dat_path,
        icon_ids={ov.get("icon_id") for ov in civs_overrides.values()},
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as outer:
        outer.writestr(f"{prefix}-data.zip", data_zip)
        outer.writestr(f"{prefix}-ui.zip",   ui_zip)
        outer.writestr(f"{prefix}-build-report.txt", build_report.make_report(
            mod_name, dat_path, [build_report.civ_entry(alias, replace_civ, civ_result,
                                                        log=civ_log.getvalue())]))
    return buf.getvalue()
