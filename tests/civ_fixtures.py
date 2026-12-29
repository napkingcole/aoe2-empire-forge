"""The civs the tests build, committed so a fresh clone runs the same checks.

  base_tree()     a plain tech tree for a test that builds its own small draft
  showcase()      the full example civs in fixtures/*.civbuilder.json
  km_civ()        a civ in KrakenMeister's list format

Never read my_civs/ or ignore/ in a test: both are gitignored, so the test
would only check anything on one machine.
"""
import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def base_tree(*units: int) -> tuple[list[int], list[int], list[int]]:
    """(units, buildings, techs): every tech tree node that more than half of
    the game's civs have, so a typical civ and nobody's in particular.

    `units` are added to it: what a test depends on and a typical civ may lack
    (base_tree(5) for the Hand Cannoneer), named where the test needs it."""
    t = json.loads((FIXTURES / "base_tree.json").read_text(encoding="utf-8"))
    return sorted(set(t["units"]) | set(units)), t["buildings"], t["techs"]


def showcase_files() -> list[Path]:
    return sorted(FIXTURES.glob("*.civbuilder.json"))


def showcase() -> dict[str, dict]:
    """{alias: civ} for every showcase civ."""
    civs = (json.loads(p.read_text(encoding="utf-8")) for p in showcase_files())
    return {c["alias"]: c for c in civs}


def km_civ() -> dict:
    """The base tree as KrakenMeister's builder saves a civ: `tree` a list of
    three lists, `bonuses` a list of [civ, unique unit, castle UT, imperial UT, team]."""
    return json.loads((FIXTURES / "km_format.json").read_text(encoding="utf-8"))
