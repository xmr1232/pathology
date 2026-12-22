"""Command-line interface."""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from typing import List, Optional

from . import __version__
from .core import (
    WINDOWS, Entry, Resolution, audit, current_platform, explain, resolve, split_path,
)

EXIT_OK = 0
EXIT_PROBLEM = 1
EXIT_USAGE = 2

ALIAS_HELP = ("Windows app execution alias: a 0-byte Store stub, not a real program. "
              "If the app is not installed it just opens the Microsoft Store.")


def _path_entries(platform: str) -> List[str]:
    return split_path(os.environ.get("PATH", ""), platform)


# ------------------------------------------------------------------------------ why

def format_resolution(result: Resolution) -> str:
    lines = []
    winner = result.winner
    if winner is None:
        lines.append("%s -> not found" % result.command)
        detail = "searched %d directories" % result.searched
        if result.extensions:
            detail += " (extensions tried, in order: %s)" % " ".join(result.extensions)
        lines.append("   " + detail)
        return "\n".join(lines)

    lines.append("%s -> %s  [%s]" % (result.command, winner.path, winner.kind))
    if winner.kind == "alias":
        lines.append("   " + ALIAS_HELP)
    if winner.link_target:
        lines.append("   symlink -> %s" % winner.link_target)
    shadowed = result.candidates[1:]
    if shadowed:
        lines.append("   shadowed by it (%d):" % len(shadowed))
        for cand in shadowed:
            where = "cwd" if cand.order == "<cwd>" else "#%s" % cand.order
            lines.append("     %-5s %s  [%s]" % (where, cand.path, cand.kind))
    lines.append("   searched %d directories" % result.searched)
    return "\n".join(lines)


def cmd_why(args: argparse.Namespace) -> int:
    platform = current_platform()
    entries = _path_entries(platform)
    cwd = os.getcwd() if platform == WINDOWS else None
    results = [resolve(c, entries, platform, cwd=cwd) for c in args.commands]
    if args.json:
        print(json.dumps([r.to_dict() for r in results], indent=2))
    else:
        for result in results:
            print(format_resolution(result))
    return EXIT_PROBLEM if any(r.winner is None for r in results) else EXIT_OK


# --------------------------------------------------------------------------- doctor

def format_audit(entries: List[Entry], platform: str) -> str:
    problems = sum(len(e.problems) for e in entries)
    lines = ["PATH audit (%s): %d entries, %d problems" % (platform, len(entries), problems), ""]
    width = len(str(len(entries)))
    for entry in entries:
        flags = []
        for code in entry.problems:
            flags.append(code.upper() + (" of #%d" % entry.duplicate_of if code == "duplicate" else ""))
        mark = ("; ".join(flags)) if flags else "ok"
        shown = entry.path if entry.path else "(empty)"
        lines.append("  %*d  %s  %s" % (width, entry.index, mark, shown))
    codes = []
    for entry in entries:
        for code in entry.problems:
            if code not in codes:
                codes.append(code)
    if codes:
        lines.append("")
        lines.append("What the flags mean:")
        for code in codes:
            lines.append("  %-14s %s" % (code.upper() + ":", explain(code, platform)))
    return "\n".join(lines)


def cmd_doctor(args: argparse.Namespace) -> int:
    platform = current_platform()
    entries = audit(os.environ.get("PATH", ""), platform)
    if args.json:
        print(json.dumps({
            "platform": platform,
            "entries": [asdict(e) for e in entries],
            "problems": sum(len(e.problems) for e in entries),
        }, indent=2))
    else:
        print(format_audit(entries, platform))
    return EXIT_PROBLEM if any(e.problems for e in entries) else EXIT_OK


# -------------------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pathology",
        description="Diagnose your PATH: see which executable wins and why, and audit PATH for problems.")
    parser.add_argument("--version", action="version", version="pathology " + __version__)
    # --json is accepted before or after the subcommand.
    parser.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="machine-readable output")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    why = sub.add_parser("why", aliases=["which"], parents=[common],
                         help="show every <command> on PATH and which one wins")
    why.add_argument("commands", nargs="+", metavar="COMMAND")
    why.set_defaults(func=cmd_why)

    doctor = sub.add_parser("doctor", aliases=["audit"], parents=[common],
                            help="audit PATH for dead, duplicate and risky entries")
    doctor.set_defaults(func=cmd_doctor)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except OSError as error:  # e.g. stdout closed, unreadable directory
        print("pathology: %s" % error, file=sys.stderr)
        return EXIT_PROBLEM


if __name__ == "__main__":
    sys.exit(main())
