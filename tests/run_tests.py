#!/usr/bin/env python3
"""Run the test files, several at a time.  Called by tests/run_all.sh.

    ./tests/run_all.sh                 everything, 6 at a time
    ./tests/run_all.sh --quick         data checks + build smoke + changed tests
    ./tests/run_all.sh --quick test_ambuscade.py   ...plus the files named
    ./tests/run_all.sh -j 1            one at a time (the old behaviour)

Deliberately dependency-free — plain scripts, no pytest, no node_modules.
Adding a test means adding a line to TESTS below.

Each file runs in its own process, and every test writes only inside its own
temp dir (checked 2026-10-21), so they are safe side by side.  A test that
prints a "  skip  <reason>" line is reported as SKIP, not PASS.  One build test
peaks around 400 MB, which is what the default of 6 is sized against.

Timings are kept in tests/.timings.json (not committed): the slowest files
start first, so one long test doesn't begin last and hold up the whole run.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMINGS = ROOT / "tests" / ".timings.json"
PY = str(ROOT / "venv" / "bin" / "python") if (ROOT / "venv" / "bin" / "python").exists() else sys.executable

# (label, file, group).  Groups:
#   node       the editor's JavaScript (needs node)
#   data       pure data checks that never build a civ — seconds each
#   build      build at least one civ against the game DAT (SKIP_SMOKE=1 skips)
#   roundtrip  opt-in (ROUNDTRIP=1): all saved civs down both routes, ~80s
TESTS: list[tuple[str, str, str]] = [
    ("editor layout (node)",            "test_editor_layout.js",        "node"),
    ("blank-civ seed tree (node)",      "test_seed_tree.js",            "node"),
    ("unit exclusivity (node)",         "test_unit_exclusivity.js",     "node"),
    ("unit picker errors (node)",       "test_unit_picker_errors.js",   "node"),

    ("in-game tech tree (python)",      "test_civtechtrees.py",         "data"),
    ("civ_def formats (python)",        "test_civ_def_formats.py",      "data"),
    ("no direct civ_def reads",         "test_no_direct_civdef_reads.py", "data"),
    ("cache hygiene (startup prune, browser)", "test_cache_hygiene.py", "data"),
    ("catalog resource ids",            "test_resource_ids.py",         "data"),
    ("civ roster",                      "test_civ_roster.py",           "data"),
    ("card source civs (#95)",          "test_card_sources.py",         "data"),
    ("String ids clear of the lobby",   "test_string_pool.py",          "data"),
    ("game strings + exe bundle",       "test_game_strings.py",         "data"),
    ("no blank unit icons",             "test_blank_uniticons.py",      "data"),
    ("button pages",                    "test_button_pages.py",         "build"),
    ("UT cost override",                "test_ut_cost_override.py",     "data"),
    ("multiplier scaling",              "test_multiplier_scaling.py",   "data"),
    ("explicit file encodings",         "test_explicit_encoding.py",    "data"),
    ("voices from the player's banks",  "test_voice_source.py",         "data"),
    ("armour class vs card text",       "test_armor_class_text.py",     "data"),
    ("relic bonus reaches the UU",      "test_relic_bonus_uu.py",       "build"),
    ("chronicles bonus cards",          "test_chronicles_bonuses.py",   "build"),
    ("bonus 54 fishermen",              "test_bonus_54_fishermen.py",   "data"),
    ("audit fixes (python)",            "test_audit_fixes.py",          "build"),
    ("team bonus catalog",              "test_team_bonus_catalog.py",   "build"),
    ("cards a pre-DLC game lacks",      "test_old_game_cards.py",       "build"),
    ("spawn scaling + UU flags",        "test_spawn_and_flags.py",      "build"),
    ("UT multiplier flags",             "test_ut_multiplier_flags.py",  "data"),
    ("hero catalog from the DAT",       "test_hero_catalog.py",         "data"),
    ("unit previews (SLD decoder)",     "test_game_sprites.py",         "data"),

    # Build tests: each builds at least one civ.  Build smoke runs in --quick
    # too, because a NameError that broke every build once reached the branch
    # with every data check still green.  Six of these sat in the data group
    # until 2026-10-21, when timings showed them setting the length of --quick.
    # Each skips itself cleanly when no DAT is found.
    ("lazy DAT loading",                "test_lazy_dat.py",             "build"),
    ("vanilla UU tooltips",             "test_uu_vanilla_hover.py",     "build"),
    ("renamed vanilla UU is this civ's only", "test_renamed_vanilla_uu.py", "build"),
    ("Donjon gets tower bonuses",       "test_donjon_towers.py",        "build"),
    ("Chronicles unique units",         "test_chronicles_uu.py",        "build"),
    ("build smoke (python)",            "test_build_smoke.py",          "build"),
    ("civ with no UU (python)",         "test_no_uu_civ.py",            "build"),
    ("unlock unit bonuses",             "test_unlock_unit_bonuses.py",  "build"),
    ("shared prereq bonuses",           "test_shared_prereq_bonuses.py", "build"),
    ("age-shift cards 221/247",         "test_age_shift_cards.py",      "build"),
    ("UT enable not misread as UU",     "test_ut_enable_misread.py",    "build"),
    ("Ambuscade: UU at the Archery Range", "test_ambuscade.py",         "build"),
    ("Wooden Castles unique tech",      "test_wooden_castles_ut.py",    "build"),
    ("scenario units as UUs",           "test_scenario_uus.py",         "build"),
    ("custom UUs cost population",      "test_preset_population.py",    "build"),
    ("UU appearance (another's look)",  "test_uu_appearance.py",        "build"),
    ("bonus 105: every eco upgrade one age earlier", "test_early_eco_shims.py", "build"),
    ("retired cards are listed for removal (#78)", "test_retired_cards.py", "build"),
    ("Thracian bonuses 458/459",        "test_thracian_bonuses.py",     "build"),
    ("card 460: Wooden Castles",        "test_wooden_castle.py",        "build"),
    ("KM import tree gaps",             "test_km_import_gaps.py",       "build"),
    ("elephant bonuses",                "test_elephant_bonuses.py",     "build"),
    ("monk voice gender",               "test_monk_voice.py",           "build"),
    ("monastery skin",                  "test_monastery_skin.py",       "build"),
    ("building rubble follows architecture", "test_building_rubble.py", "build"),
    ("scenario Monk skins (Priest, Pagan Priest)", "test_scenario_monk_skins.py", "build"),
    ("replaced civ leftovers",          "test_replaced_civ_leftovers.py", "build"),
    ("custom bonus targets",            "test_custom_bonus_targets.py", "build"),
    ("custom bonus: replace a unit's cost", "test_cost_set_bonus.py",     "build"),
    ("custom bonus: generating buildings and jobs", "test_trickle_bonus.py", "build"),
    ("custom bonus: auras",                "test_aura_bonus.py",        "build"),
    ("custom bonus: on-hit effects",       "test_on_hit.py",            "build"),
    ("minimum range and damage reflection", "test_min_range_reflect.py", "build"),
    ("City Walls build in every direction", "test_city_walls.py",    "build"),
    ("building upgrades (Revetments)",   "test_building_upgrades.py", "build"),
    ("no drop-off (#164)",              "test_no_drop_off.py", "build"),
    ("Pastures in the tech tree (#162)", "test_pastures_tree.py", "build"),
    ("Fortified Church in the tech tree (#171)", "test_fortified_church_tree.py", "build"),
    ("per-age stat gains (#160)",       "test_age_gains.py", "build"),
    ("drop-off buildings (#165)",       "test_drop_off.py", "build"),
    ("attack delay as a bonus (#148)",  "test_attack_delay_card.py", "data"),
    ("Trade Cart, King and Villager looks (#157)", "test_unit_skin_axes.py", "build"),
    ("the Monk line: tiers, relics, conversion", "test_monk_line.py", "build"),
    ("Chronicles versions as lines",     "test_chronicles_lines.py", "build"),
    ("charge or dodge on any unit",      "test_charge_any_unit.py", "build"),
    ("any unit as the starting scout",   "test_starting_scout_any.py", "build"),
    ("attack delay as a stat (#148)",    "test_attack_delay.py",       "build"),
    ("building looks by age (#146)",     "test_building_age_looks.py", "build"),
    ("architecture ships (Cog, Transport)", "test_arch_ships.py",       "build"),
    ("looks from civ versions (#159)",   "test_look_civ_versions.py", "build"),
    ("added line waits for a tech (#161)", "test_added_line_needs.py", "build"),
    ("waiting on a researched tech",     "test_research_gates.py",  "build"),
    ("the unit library",                 "test_unit_library.py",    "build"),
    ("Monks heal from range",              "test_monk_heal_range.py",   "build"),
    ("Headhunter kidnaps villagers",       "test_headhunter_kidnap.py", "build"),
    ("loading-screen civ tips",            "test_civ_tips.py",          "data"),
    ("DAT install detection",              "test_dat_detection.py",     "data"),
    ("UU reload and range edits are real", "test_uu_reload_override.py", "build"),
    ("UT retarget never doubles a unit",   "test_ut_uu_retarget.py",    "build"),
    ("scorpion techs reach every scorpion", "test_imperial_scorpion_techs.py", "build"),
    ("attack bonuses reach a missing class", "test_attack_class_targets.py", "build"),
    ("Feudal Siege Workshop and Ram (card 99)", "test_feudal_siege.py", "build"),
    ("UT companion techs fire for our UT",   "test_ut_companions.py",   "build"),
    ("Legionary and Savar replace upgrades", "test_upgrade_replacements.py", "build"),
    ("multi-target, team & UT cards",   "test_custom_bonus_multi.py",   "build"),
    ("UT preset pools",                 "test_ut_pools.py",             "build"),
    ("elite upgrade cost",              "test_elite_upgrade_cost.py",   "build"),
    ("unit line targets",               "test_unit_line_targets.py",    "build"),
    ("population limit bonus",          "test_pop_cap_bonus.py",        "build"),
    ("population space bonus",          "test_pop_space_bonus.py",      "build"),
    ("range, blast, conversion",        "test_range_blast_conversion.py", "build"),
    ("civ share summary",               "test_civ_summary.py",          "build"),
    ("dat_path fallback",               "test_dat_path_fallback.py",    "build"),
    ("issues 38-44 batch",              "test_issues_40_44.py",         "build"),
    ("custom bonus composer",           "test_custom_bonus.py",         "build"),
    ("custom bonus gating",             "test_custom_bonus_when.py",    "build"),
    ("civ build order",                 "test_civ_build_order.py",      "build"),
    ("fully-upgraded stats",            "test_fu_stats.py",             "build"),
    ("tree page unit/tech edits",       "test_tree_edits.py",           "build"),
    ("UU bonus damage + armour",        "test_uu_class_overrides.py",   "build"),
    ("UU in the tree's unit pane (#202)", "test_uu_tier_edits.py",      "build"),
    ("Edits reach private tech copies, Elite upgrade text", "test_tech_copy_edits.py", "build"),
    ("replacement with later tiers",    "test_replacement_tiers.py",    "build"),
    ("second unique unit",              "test_second_uu.py",            "build"),
    ("Khmer card 81 (#126)",            "test_khmer_card.py",           "build"),
    ("Donjon/Krepost/Settlement (#132)", "test_donjon_training.py",     "build"),
    ("unit population (#121)",          "test_unit_population.py",      "build"),
    ("camel riders without scouts (#110)", "test_camel_riders.py",      "build"),
    ("buildings an age earlier (#122)", "test_building_ages.py",        "build"),
    ("villager build menus (#129)",     "test_villager_menus.py",       "build"),
    ("waypoint flag (#87)",             "test_waypoint_flag.py",        "build"),
    ("tree panel upgrade filter",       "test_tree_steps_filter.py",    "build"),
    ("+ Add Unit lines",                "test_added_lines.py",          "build"),
    ("Real units in the tree",          "test_real_units.py",           "build"),
    ("Units that switch modes (#143)",  "test_switch_modes.py",         "build"),
    ("A Monastery line counts as Monks (#154)", "test_monastery_as_monk.py", "build"),
    ("Also train at: one unit at more buildings", "test_also_train_at.py", "build"),
    ("Added lines on regional units",   "test_regional_extensions.py",  "build"),
    ("Chronicles names in pickers",     "test_chronicles_names.py",     "build"),
    ("Cuman Mercenaries' free Elites",  "test_mercenary_unit.py",       "build"),
    ("Regional upgrades in their own slot (#180)", "test_own_slot_copies.py", "build"),
    ("Unticked walls, kept gates (#176)", "test_shared_make_avail.py", "build"),
    ("Accuracy and projectile speed (#189, #181)", "test_accuracy_proj_speed.py", "build"),
    ("A look keeps the unit's own projectile (#200)", "test_keep_projectile.py", "build"),
    ("Double Blacksmith armour for cavalry and archers (#196)", "test_double_armor.py", "build"),
    ("A unique unit without its Elite (#179)", "test_no_elite.py", "build"),
    ("Available from a later age", "test_age_later.py", "build"),
    ("A builder unit's building (#194)", "test_builder_unit.py", "build"),
    ("Krepost, Donjon, Harbor and the other buildings in the tree (2.8.0)", "test_tree_buildings.py", "build"),
    ("Hero range, reload, accuracy, sight (#177)", "test_hero_stats.py", "build"),
    ("showcase civs: whole civs, one mod", "test_showcase_civs.py", "build"),
    ("build report", "test_build_report.py", "build"),
    ("blank-civ seed (python)",         "test_full_seed.py",            "build"),
    ("Longship in the tree",            "test_longship_tree.py",        "build"),
    ("AI unique unit lines",            "test_unit_lines.py",           "build"),
    ("update check order",              "test_update_check.py",         "build"),
    ("Fortified Outpost target",        "test_fortified_outpost.py",    "build"),
    ("UT text, both routes",            "test_ut_description_routes.py", "build"),

    ("route round-trip (python)",       "test_route_roundtrip.py",      "roundtrip"),
]

# Always in --quick: every data check, plus one end-to-end build.
_QUICK_BUILD = {"test_build_smoke.py"}


def _changed_tests() -> set[str]:
    """Test files git sees as changed or new — the ones a change just touched."""
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--", "tests/"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return set()
    return {Path(line[3:].strip()).name for line in out.splitlines() if line[3:].strip()}


def _load_timings() -> dict[str, float]:
    try:
        return json.loads(TIMINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _skips(output: str) -> list[str]:
    """What a test left unchecked: the reason on each "  skip  ..." line it printed."""
    return [m.group(1).strip() for m in re.finditer(r"^\s*skip\b[\s:]*(.*)$", output, re.M | re.I)]


def _run(label: str, file: str) -> tuple[str, str, bool, float, str]:
    cmd = ["node" if file.endswith(".js") else PY, str(Path("tests") / file)]
    start = time.monotonic()
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return label, file, p.returncode == 0, time.monotonic() - start, p.stdout + p.stderr


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-j", "--jobs", type=int, default=int(os.environ.get("TEST_JOBS", 6)))
    ap.add_argument("--quick", action="store_true",
                    help="data checks + build smoke + changed and named test files")
    ap.add_argument("files", nargs="*", help="test files to add (with --quick) or to run alone")
    args = ap.parse_args()

    known = {f for _, f, _ in TESTS}
    named = {Path(f).name for f in args.files}
    if unknown := named - known:
        print(f"!! not in tests/run_tests.py TESTS: {', '.join(sorted(unknown))}")
        return 1

    has_node = subprocess.run(["which", "node"], capture_output=True).returncode == 0
    skipped: list[str] = []
    chosen: list[tuple[str, str]] = []
    for label, file, group in TESTS:
        if group == "node" and not has_node:
            continue
        if named and not args.quick:
            keep = file in named
        elif args.quick:
            keep = group in ("node", "data") or file in _QUICK_BUILD or file in named \
                   or file in _changed_tests()
        elif group == "build" and os.environ.get("SKIP_SMOKE") == "1":
            skipped.append("build tests (SKIP_SMOKE=1 was set)")
            keep = False
        elif group == "roundtrip" and os.environ.get("ROUNDTRIP") != "1":
            skipped.append("route round-trip (ROUNDTRIP=1 to run, needs game DAT, ~80s)")
            keep = False
        else:
            keep = True
        if keep:
            chosen.append((label, file))

    # Slowest first, from the last run; unknown files count as slow.
    timings = _load_timings()
    chosen.sort(key=lambda t: -timings.get(t[1], 60.0))

    mode = "quick" if args.quick else "named" if named else "full"
    print(f"Running {len(chosen)} test files ({mode}), {args.jobs} at a time…\n")
    start = time.monotonic()
    results = []
    incomplete: list[str] = []      # passed, but left checks out
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for fut in as_completed([pool.submit(_run, label, file) for label, file in chosen]):
            label, file, ok, secs, output = fut.result()
            results.append((label, file, ok, secs))
            skips = _skips(output) if ok else []
            if skips:
                incomplete.append(label)
            print(f"  {'SKIP' if skips else 'PASS' if ok else 'FAIL'}  {secs:5.1f}s  {label}"
                  + (f"  ({skips[0]})" if skips else ""), flush=True)
            if not ok:
                print("\n".join(f"      │ {line}" for line in output.rstrip().splitlines()[-60:]), flush=True)
    wall = time.monotonic() - start

    timings.update({file: round(secs, 1) for _, file, _, secs in results})
    try:
        TIMINGS.write_text(json.dumps(timings, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass

    print()
    if not has_node:
        print("!! node not found — the three editor tests were not run")
    for s in sorted(set(skipped)):
        print(f"──── {s}: SKIPPED")
    slowest = sorted(results, key=lambda r: -r[3])[:8]
    print("Slowest: " + ", ".join(f"{Path(f).stem.removeprefix('test_')} {s:.0f}s" for _, f, _, s in slowest))
    failed = [label for label, _, ok, _ in results if not ok]
    print(f"{len(results) - len(failed) - len(incomplete)}/{len(results)} passed, {len(incomplete)} skipped "
          f"some or all checks, {len(failed)} failed in {wall:.0f}s "
          f"(the files' own times add up to {sum(r[3] for r in results):.0f}s)")
    if failed:
        print("FAILED: " + "; ".join(failed))
        print("Some test files FAILED.")
        return 1
    if not has_node:
        return 1
    if incomplete:
        print("No failures, but the SKIP files above did not check everything.")
    else:
        print("All test files passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
