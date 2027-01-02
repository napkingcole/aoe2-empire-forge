"""The build report: what was built, with which versions, and what went wrong.

A short text a player can paste into Discord or a GitHub issue.  Every build
route puts it in the mod zip as `<prefix>-build-report.txt`; the Build Mod page
also offers it to copy, including after a failed build, which has no zip.

It is made to be shared, so everything goes through `scrub`: a path on the
player's disk usually holds their account name.

    python build_report.py <empires2_x2_p1.dat>     # that DAT's fingerprint
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import platform
import re
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

from version import __version__

# "       WARNING: msg", "  ERROR: msg", "       Hero unit: WARNING — msg"
_LOG_PROBLEM = re.compile(r"^\s*(?:Hero unit: )?(?:WARNING|ERROR)\b[\s:—-]*(.+)$")

_HOME = re.compile(r"(?:(?<![A-Za-z])[A-Za-z]:)?[\\/]+(?:Users|home|Documents and Settings)"
                   r"[\\/]+[^\\/\n\"'<>|*?:]+(?=[\\/])", re.I)
# Each folder must end in a slash: with the slash optional, a "~" in plain text
# ("~40% more HP ...") backtracked for hours.
_FOLDERS = re.compile(r"(?:~(?=[\\/])|(?<![A-Za-z])[A-Za-z]:(?=[\\/])"
                      r"|(?<![\w:\\])\\\\(?=\w[^\\/\n\"<>|*?:]*[\\/])"
                      r"|(?<![\w/])/(?=(?:Volumes|private|tmp|var|mnt|media|opt|run|Applications)/))"
                      r"[\\/]*(?:[^\\/\n\"<>|*?:]+[\\/]+)*")


def scrub(text: object) -> str:
    """`text` with every folder on the player's disk taken out, file names kept."""
    s = str(text)
    home = str(Path.home())
    if len(home) > 3:
        s = s.replace(home.replace("\\", "\\\\"), "~").replace(home, "~")
    return _FOLDERS.sub("…/", _HOME.sub("~", s))


def game_fingerprint(dat_path: str | Path | None) -> str:
    """Ten characters that tell one game version's DAT from another ("" if unreadable)."""
    try:
        return hashlib.sha1(Path(dat_path).read_bytes()).hexdigest()[:10] if dat_path else ""
    except OSError:
        return ""


def saved_with(dat_path: str | Path | None) -> dict:
    """The stamp a saved civ file carries: the versions its player had."""
    stamp = {"app": __version__}
    fp = game_fingerprint(dat_path)
    if fp:
        stamp["game"] = fp
    return stamp


class _Tee(io.StringIO):
    def __init__(self, out):
        super().__init__()
        self._out = out

    def write(self, s: str) -> int:
        if self._out is not None:           # a windowed exe has no stdout
            self._out.write(s)
        return super().write(s)

    def flush(self) -> None:
        if self._out is not None:
            self._out.flush()


@contextlib.contextmanager
def capture():
    """Keep a copy of what is printed, still printing it."""
    tee = _Tee(sys.stdout)
    with contextlib.redirect_stdout(tee):
        yield tee


def problems(result: dict | None, log: str = "") -> list[str]:
    """A build result's warnings, then those the build only printed.

    About half the build's warnings are printed and never returned."""
    out = [str(w) for w in (result or {}).get("warnings") or []]
    for line in log.splitlines():
        m = _LOG_PROBLEM.match(line)
        if m and m.group(1).strip() not in out:
            out.append(m.group(1).strip())
    return out


def civ_entry(name: str, replace: str, result: dict | None = None, *, log: str = "",
              file: str = "", saved: object = None, error: str = "") -> dict:
    """One civ's part of the report."""
    result = result or {}
    return {"name": name, "replace": replace, "file": file, "error": error,
            "saved": saved if isinstance(saved, dict) else {},
            "counts": result.get("command_counts") or {},
            "skipped": (result.get("bonus_results") or {}).get("skipped") or [],
            "warnings": problems(result, log)}


def _where(exc: BaseException) -> list[str]:
    """The last few calls of a crash: file name, line, function."""
    return [f"  {Path(f.filename).name}:{f.lineno} {f.name}"
            for f in traceback.extract_tb(exc.__traceback__)[-8:]]


def make_report(mod_name: str, dat_path: str | Path | None, civs: list[dict], *,
                log: str = "", exc: BaseException | None = None,
                last_lines: list[str] | None = None) -> str:
    """The report.  `log` is what the packaging printed; `exc` and `last_lines`
    are for a build that failed."""
    system = {"Darwin": "macOS"}.get(platform.system(), platform.system())
    how = "packaged app" if getattr(sys, "frozen", False) else "from source"
    out = ["EMPIRE FORGE BUILD REPORT",
           f"Result: {'FAILED' if exc else 'built'}",
           f"Mod: {mod_name}",
           f"Empire Forge: {__version__} ({how}, {system})",
           f"Game data: {game_fingerprint(dat_path) or 'could not be read'}",
           f"Built: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC"]
    if exc:
        out += ["", f"ERROR: {type(exc).__name__}: {exc}", *_where(exc)]
    for i, c in enumerate(civs, 1):
        out += ["", f"{i}. {c['name']} (replaces {c['replace']})"]
        if c["file"]:
            out.append(f"   File: {c['file']}")
        if c["saved"]:
            game = str(c["saved"].get("game") or "")[:10]
            out.append(f"   Saved with: Empire Forge {str(c['saved'].get('app') or '?')[:20]}"
                       + (f", game data {game}" if game else ""))
        if c["counts"]:
            out.append(f"   Effect commands: tech tree {c['counts'].get('tech_tree')}, "
                       f"team bonus {c['counts'].get('team_bonus')} "
                       f"(the game crashes above about 189)")
        if c["skipped"]:
            out.append("   Skipped bonuses: " + ", ".join(str(b) for b in c["skipped"]))
        if c["error"]:
            out.append(f"   ERROR: {c['error']}")
        out += [f"   WARNING: {w}" for w in c["warnings"]]
        if not (c["error"] or c["warnings"] or exc):
            out.append("   No warnings")
    packaging = problems(None, log)
    if packaging:
        out += ["", "Packaging", *(f"   WARNING: {w}" for w in packaging)]
    if last_lines:
        out += ["", "Last lines of the build log", *(f"   {ln.strip()}" for ln in last_lines)]
    return "\n".join(scrub(ln) for ln in out) + "\n"


if __name__ == "__main__":
    print(game_fingerprint(sys.argv[1]) if len(sys.argv) > 1 else __doc__)
