"""PATH resolution and audit logic.

Every function takes the platform and the PATH value as arguments instead of
reading them from the process, so Windows semantics can be tested on any OS and
the other way round.
"""
from __future__ import annotations

import ntpath
import os
import posixpath
import re
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple

WINDOWS = "windows"
POSIX = "posix"
DEFAULT_PATHEXT = [".COM", ".EXE", ".BAT", ".CMD"]

# Problem code -> one-line explanation. "(posix)" / "(windows)" only apply there.
PROBLEM_HELP = {
    "missing": "Directory does not exist. Dead entries slow down every command lookup.",
    "not-directory": "Entry points to a file, not a directory.",
    "duplicate": "Same directory listed more than once.",
    "empty (posix)": "Empty entry means the CURRENT directory: any executable there can shadow a real command. Remove it.",
    "empty (windows)": "Empty entry (';;' or a trailing ';'). Harmless noise, but remove it.",
    "blank": "Entry is whitespace only.",
    "relative": "Relative entry: what it resolves to changes with the current directory.",
    "unexpanded": "References an environment variable that is not set.",
}


def current_platform() -> str:
    return WINDOWS if os.name == "nt" else POSIX


def split_path(value: str, platform: str) -> List[str]:
    """Split a PATH value into raw entries. Empty entries are kept: they are a finding."""
    return value.split(";" if platform == WINDOWS else ":")


def _pm(platform: str):
    return ntpath if platform == WINDOWS else posixpath


def _expand(entry: str, platform: str) -> str:
    """Strip quotes and expand ~ and environment variables (%VAR% / $VAR)."""
    entry = entry.strip()
    if len(entry) >= 2 and entry[0] == entry[-1] and entry[0] in "\"'":
        entry = entry[1:-1]
    return os.path.expanduser(os.path.expandvars(entry))


def _is_abs(path: str, platform: str) -> bool:
    # ntpath.isabs() stopped treating a leading slash as absolute in Python 3.13,
    # but a drive-relative "\foo" or "/foo" is still resolved against the drive.
    if platform == WINDOWS:
        return (len(path) >= 1 and path[0] in "/\\") or (len(path) >= 2 and path[1] == ":")
    return path.startswith("/")


def normalize(entry: str, platform: str) -> str:
    """Canonical form used to detect duplicates: absolute, normalized, case-folded on Windows."""
    expanded = _expand(entry, platform)
    if not expanded:
        return ""
    pm = _pm(platform)
    return pm.normcase(pm.normpath(pm.abspath(expanded)))


def _is_unexpanded(raw: str, expanded: str, platform: str) -> bool:
    pattern = r"%[^%]+%" if platform == WINDOWS else r"\$\{?[A-Za-z_][A-Za-z0-9_]*\}?"
    return bool(re.search(pattern, raw)) and bool(re.search(pattern, expanded))


# --------------------------------------------------------------------------- audit

@dataclass
class Entry:
    index: int
    raw: str
    path: str
    problems: List[str] = field(default_factory=list)
    duplicate_of: Optional[int] = None


def audit(value: str, platform: str) -> List[Entry]:
    """Inspect every PATH entry and report what is wrong with it."""
    entries: List[Entry] = []
    seen: Dict[str, int] = {}
    for index, raw in enumerate(split_path(value, platform), 1):
        problems: List[str] = []
        duplicate_of = None
        path = raw
        if raw == "":
            problems.append("empty")
        elif raw.strip() == "":
            problems.append("blank")
        else:
            path = _expand(raw, platform)
            pm = _pm(platform)
            if _is_unexpanded(raw, path, platform):
                problems.append("unexpanded")
            if not _is_abs(path, platform):
                problems.append("relative")
            key = normalize(raw, platform)
            if key in seen:
                problems.append("duplicate")
                duplicate_of = seen[key]
            else:
                seen[key] = index
            if not os.path.exists(path):
                problems.append("missing")
            elif not os.path.isdir(path):
                problems.append("not-directory")
        entries.append(Entry(index, raw, path, problems, duplicate_of))
    return entries


def explain(code: str, platform: str) -> str:
    key = code + " (" + platform + ")"
    return PROBLEM_HELP.get(key, PROBLEM_HELP.get(code, code))


# ------------------------------------------------------------------------- resolve

@dataclass
class Candidate:
    order: object  # 1-based PATH position, or "<cwd>"
    directory: str
    path: str
    real_path: str
    kind: str  # binary | script | alias
    link_target: Optional[str] = None  # set when the file is a symlink


@dataclass
class Resolution:
    command: str
    candidates: List[Candidate]
    searched: int
    extensions: List[str] = field(default_factory=list)

    @property
    def winner(self) -> Optional[Candidate]:
        return self.candidates[0] if self.candidates else None

    def to_dict(self) -> dict:
        winner = self.winner
        return {
            "command": self.command,
            "winner": asdict(winner) if winner else None,
            "candidates": [asdict(c) for c in self.candidates],
            "searched": self.searched,
            "extensions": self.extensions,
        }


def _kind(path: str, platform: str) -> str:
    if platform == WINDOWS:
        # Windows app-execution aliases: 0-byte .exe reparse points in a WindowsApps folder.
        if os.path.basename(os.path.dirname(path)).casefold() == "windowsapps" and os.path.getsize(path) == 0:
            return "alias"
        ext = ntpath.splitext(path)[1].upper()
        return "script" if ext in (".BAT", ".CMD") else "binary"
    try:
        with open(path, "rb") as handle:
            return "script" if handle.read(2) == b"#!" else "binary"
    except OSError:
        return "binary"


def _match_case(directory: str, name: str, cache: Dict[str, List[str]]) -> Optional[str]:
    """Return the on-disk spelling of a case-insensitive match, e.g. tool.EXE -> tool.exe."""
    if directory not in cache:
        try:
            cache[directory] = os.listdir(directory)
        except OSError:
            cache[directory] = []
    folded = name.casefold()
    for listed in cache[directory]:
        if listed.casefold() == folded:
            found = os.path.join(directory, listed)
            if os.path.isfile(found):
                return found
    return None


def resolve(command: str, entries: List[str], platform: str, patext: Optional[str] = None,
            cwd: Optional[str] = None) -> Resolution:
    """Find every executable named `command` on PATH, in the order the shell would try them.

    The first candidate is the one that runs. Windows searches the current directory
    before PATH when `cwd` is given, and tries each PATHEXT extension in order.
    """
    pm = _pm(platform)
    names = [command]
    extensions: List[str] = []
    if platform == WINDOWS and not pm.splitext(command)[1]:
        raw = patext if patext is not None else os.environ.get("PATHEXT", "")
        extensions = [e for e in raw.split(";") if e.strip()] or list(DEFAULT_PATHEXT)
        names = [command + ext for ext in extensions]

    search: List[Tuple[object, str]] = []
    if platform == WINDOWS and cwd:
        search.append(("<cwd>", cwd))
    for index, raw in enumerate(entries, 1):
        directory = _expand(raw, platform)
        if directory:
            search.append((index, directory))

    listing: Dict[str, List[str]] = {}
    candidates: List[Candidate] = []
    for order, directory in search:
        for name in names:
            path = pm.join(directory, name)
            if platform == WINDOWS:
                path = _match_case(directory, name, listing)  # isfile() would accept any spelling
                if path is None:
                    continue
            elif not os.path.isfile(path):
                continue
            if platform == POSIX and not os.access(path, os.X_OK):
                continue
            candidates.append(Candidate(
                order=order,
                directory=directory,
                path=path,
                real_path=os.path.realpath(path),
                kind=_kind(path, platform),
                link_target=os.path.realpath(path) if os.path.islink(path) else None,
            ))
            break  # only the first matching extension in a directory is ever tried
    return Resolution(command, candidates, len(search), extensions)
