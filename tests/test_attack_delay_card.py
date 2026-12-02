#!/usr/bin/env python3
"""Attack delay as a bonus or unique tech (#148): a percentage on attribute
41, Frame Delay, which counts frames of each unit's own attack animation, so
one multiply fits every unit.  No game effect writes 41; the game decides
whether a multiply reaches it (in-game probe owed).

    venv/bin/python tests/test_attack_delay_card.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import custom_bonus as cb                                    # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


def card(value, target=None):
    out = cb.normalize([{"targets": [target or {"type": "group", "id": "archers"}],
                         "effects": [{"attr": "attack_delay", "op": "mul", "value": value}]}])
    return out[0] if out else None


c = card(-25)
check("kept", c is not None and c["effects"][0]["value"] == -25, c)
check("its text", c and cb.card_text(c) == "Archers: -25% attack delay", c and cb.card_text(c))
cmds = [(x.type, x.a, x.b, x.c, round(x.d, 3)) for x in cb.card_commands(c, lambda u: {u})]
check("a multiply of attribute 41 per archer class",
      cmds == [(5, -1, k, 41, 0.75) for k in (0, 23, 36, 44)], cmds)
check("a team bonus can hold it", cb.team_problem(c) is None, cb.team_problem(c))
check("a unique tech can hold it", cb.ut_problem(c) is None, cb.ut_problem(c))
check("-100% (no delay at all, x0) is refused", card(-100) is None)
check("only offered for units", "unit" in cb.ATTRS["attack_delay"]["kinds"]
      and "building" not in cb.ATTRS["attack_delay"]["kinds"])

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
