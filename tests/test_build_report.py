#!/usr/bin/env python3
"""The build report (build_report.py): in the mod zip, on the results page, and
for a build that failed, with nothing personal in it.

The last part runs the Build Mod job for real, so it needs the game.

    venv/bin/python tests/test_build_report.py
"""
import contextlib
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import app as webapp                                         # noqa: E402
import build_report as br                                    # noqa: E402
from civ_fixtures import showcase, showcase_files            # noqa: E402
from civ_schema import to_draft                              # noqa: E402
from dat_reader import find_game_dat                         # noqa: E402
from version import __version__                              # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


print("=== no folders ===")
for text, want in [
    (r"can't read C:\Users\Bob Smith\Games\x.dat: gone", "can't read …/x.dat: gone"),
    (r"[Errno 2] No such file: 'C:\\Users\\Bob\\AppData\\Local\\a.json'", "[Errno 2] No such file: '…/a.json'"),
    (r"D:\SteamLibrary\steamapps\common\AoE2DE\empires2_x2_p1.dat", "…/empires2_x2_p1.dat"),
    (r"\\nas\bob\civs\a.json is missing", "…/a.json is missing"),
    ("/Users/bob/Sites/a.json not found", "…/a.json not found"),
    ("/home/bob/.steam/a.dat", "…/a.dat"),
    ("/Volumes/Bob's Disk/game/a.dat", "…/a.dat"),
    (f"{Path.home()}/civs/a.json", "…/a.json"),
    # ...and ordinary text is left alone
    ("Shieldbearers +10/+20/+30 HP; HP 70/90/110", "Shieldbearers +10/+20/+30 HP; HP 70/90/110"),
    ("Mill/Lumber Camp and https://empireforge.app/extend/", "Mill/Lumber Camp and https://empireforge.app/extend/"),
    ("WARNING: Range/LOS: 5/7", "WARNING: Range/LOS: 5/7"),
    ("about ~40% more HP/LOS", "about ~40% more HP/LOS"),
    # ...and quickly: these hung the build for good (2026-12-31)
    ("WARNING: Tech tree effect has 195 commands (soft limit 185, engine limit ~189). The game may crash at startup",
     "WARNING: Tech tree effect has 195 commands (soft limit 185, engine limit ~189). The game may crash at startup"),
    ("C:/" + "a long name with no folder after it " * 20, "…/" + "a long name with no folder after it " * 20),
]:
    check(repr(text), br.scrub(text) == want, repr(br.scrub(text)))

print("\n=== warnings ===")
log = "  applied 3\n       WARNING: returned one\n  WARNING: only printed\n       Hero unit: WARNING — no hero\n"
got = br.problems({"warnings": ["returned one"]}, log)
check("the returned ones, then those only printed, once each",
      got == ["returned one", "only printed", "no hero"], got)

print("\n=== the saved civ file ===")
client = webapp.app.test_client()
draft = to_draft(showcase()["Fenwardens"])
saved = client.post("/api/builder/export", json={"draft": draft}).get_json(force=True)
stamp = saved.get("saved_with") or {}
check("it says which Empire Forge saved it", stamp.get("app") == __version__, stamp)
dat_path = find_game_dat()
check("...and which game data, when there is any",
      stamp.get("game", "") == br.game_fingerprint(dat_path), stamp)
again = client.post("/api/builder/export", json={"draft": to_draft({**saved, "saved_with": {"app": "1.0"}})})
check("saving again stamps it again", again.get_json(force=True)["saved_with"] == stamp)

print("\n=== the Build Mod page ===")
if dat_path is None:
    print("  skip  no game DAT — the builds were not checked")
else:
    paths = {json.loads(p.read_text(encoding="utf-8"))["alias"]: p for p in showcase_files()}

    def run(job, sd, civs, replaces):
        """One job, as the page runs it: `civs` = {file: saved civ or None (missing)}."""
        for fn, civ in civs.items():
            if civ is not None:
                (sd / fn).write_text(json.dumps(civ), encoding="utf-8")
        webapp._BUILD_JOBS[job] = {"lines": [], "done": False, "error": None}
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            webapp._run_build_job(job, sd, str(dat_path), {fn: {"name": fn[:-5]} for fn in civs},
                                  list(civs), replaces, "Report Test")
        return webapp._BUILD_JOBS[job]

    fen = json.loads(paths["Fenwardens"].read_text(encoding="utf-8"))
    fen["saved_with"] = {"app": "2.7.9", "game": "abc"}
    with tempfile.TemporaryDirectory() as tmp:
        sd = Path(tmp)
        job = run("report-ok", sd, {"fen.json": fen, "gone.json": None},
                  {"fen.json": "Britons", "gone.json": "Franks"})
        check("one missing civ doesn't stop the others", not job.get("error"), job.get("error"))
        if not job.get("error"):
            with zipfile.ZipFile(job["out_file"]) as z:
                names = z.namelist()
                report = z.read("report_test-build-report.txt").decode("utf-8")
            check("the zip still holds the two mods", {"report_test-data.zip", "report_test-ui.zip"} <= set(names), names)
            check("it names the civ, its slot and the versions",
                  all(t in report for t in ("Fenwardens (replaces Britons)", f"Empire Forge: {__version__}",
                                            "Saved with: Empire Forge 2.7.9, game data abc",
                                            br.game_fingerprint(dat_path))), report)
            check("...and the civ that was missing", "ERROR: uploaded file missing" in report, report)
            check("no folder of this computer is in it",
                  str(Path.home()) not in report and tmp not in report, report)
            with client.session_transaction() as s:
                s.update(results_path=job["results_path"], out_file=job["out_file"],
                         out_name=job["out_name"], mod_name=job["mod_name"])
            page = client.get("/results").get_data(as_text=True)
            check("the results page offers it to copy", "btn-copy-report" in page and "2.7.9" in page)

    with tempfile.TemporaryDirectory() as tmp:
        sd = Path(tmp)
        real = webapp.apply_civ_with_overrides

        def crash(*_a, **_k):
            raise KeyError(f"{sd}/secret/thing.json")
        webapp.apply_civ_with_overrides = crash
        try:
            job = run("report-crash", sd, {"fen.json": fen}, {"fen.json": "Britons"})
        finally:
            webapp.apply_civ_with_overrides = real
        report = job.get("report") or ""
        check("a failed build has a report too", "Result: FAILED" in report and "KeyError" in report, report)
        check("...with the civ it stopped on, and where", "fen (replaces Britons)" in report
              and "app.py:" in report, report)
        check("...and no folders", tmp not in report and "thing.json" in report, report)
        with client.session_transaction() as s:
            s["sid"] = "report-crash"
        check("the build page is sent it",
              client.get("/build/progress").get_json().get("report") == report)

print(f"\n{'PASS' if not failures else 'FAILED'} ({failures} failure(s))")
sys.exit(1 if failures else 0)
