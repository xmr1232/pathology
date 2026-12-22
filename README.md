# pathology

**Diagnose your PATH.** `which` tells you *what* runs. pathology tells you *why*: every executable that matches, in the order your shell tries them, which one wins, and what is wrong with the PATH that got you there.

Zero dependencies. Pure Python standard library. Windows, macOS, Linux.

## The problem

"Wrong Node version." "Python opens the Microsoft Store." "Works in one terminal, not in another."

These are all PATH problems, and the built-in tools stop at printing a path. `where` happily reports a 0-byte Microsoft Store stub as your `python.exe`. Nothing tells you that three other `python`s are being shadowed, that the winner is a symlink into a version manager's shim directory, that `tool.cmd` beats `tool.exe` because of `PATHEXT` order, or that two directories on your PATH no longer exist.

## What makes it different

- **`why`** lists *every* candidate in true resolution order and explains the winner:
  - Windows: the current directory is searched before PATH, each `PATHEXT` extension is tried in order, and 0-byte app-execution aliases are flagged as Store stubs instead of real programs.
  - POSIX: only files with the executable bit count; scripts and binaries are told apart.
  - Symlinked shims are resolved to their real target.
- **`doctor`** audits PATH itself: missing directories, duplicates (case-insensitive on Windows), files instead of directories, relative entries, unset variables, and empty entries (which mean *current directory* on POSIX: a shadowing risk). Exits non-zero when it finds something, so it belongs in CI and dotfile bootstrap scripts.
- **`--json`** on every command. No dependencies, no network.

## Install

```sh
pip install git+https://github.com/xmr1232/pathology
```

Or without installing anything:

```sh
python -m pathology why python    # from a clone of this repository
```

## Usage

```sh
pathology why python node git     # one or more commands
pathology doctor                  # audit PATH
pathology why python --json       # machine-readable
```

Real output from a Windows 11 machine where `python` was "installed" but only opened the Store:

```
> pathology why python gh
python -> C:\Users\lolse\AppData\Local\Microsoft\WindowsApps\python.exe  [alias]
   Windows app execution alias: a 0-byte Store stub, not a real program. If the app is not installed it just opens the Microsoft Store.
   searched 16 directories
gh -> C:\Program Files\GitHub CLI\gh.exe  [binary]
   searched 16 directories
```

```
> pathology doctor
PATH audit (windows): 15 entries, 2 problems

   1  ok       C:\Users\lolse\.zcode\preinstalled-tools\production\bin
   ...
   9  MISSING  C:\Program Files (x86)\Windows Kits\10\Windows Performance Toolkit\
   ...
  12  MISSING  C:\Users\lolse\AppData\Local\Unity\bin
   ...
What the flags mean:
  MISSING:       Directory does not exist. Dead entries slow down every command lookup.
```

(Trimmed. Exit code 1, because problems were found.)

When more than one match exists you see exactly what is being shadowed and from which PATH entry (two directories were prepended to PATH for this):

```
> pathology why node
node -> C:\Users\lolse\AppData\Local\Temp\pathology-demo\new\node.exe  [binary]
   shadowed by it (1):
     #2    C:\Users\lolse\AppData\Local\Temp\pathology-demo\old\node.exe  [binary]
   searched 18 directories
```

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | every command resolved / PATH is clean |
| 1 | a command was not found / PATH has problems |
| 2 | usage error |

## Tests

```sh
python -m unittest discover -s tests -t . -v
```

- **Locally (Windows 11, Python 3.12.16 and 3.15):** 25 tests, 24 passed, 1 skipped (the POSIX executable-bit test only runs on POSIX).
- **CI (Ubuntu / macOS / Windows, Python 3.10 and 3.13):** 5 of 6 jobs green (Ubuntu and Windows on both versions, macOS 3.10); macOS 3.13 was still in GitHub's runner queue at release time — see the [Actions page](https://github.com/xmr1232/pathology/actions) for the live status. Green jobs include the install + `pathology --version` / `why` / `doctor` smoke test.
- **Install from this repo verified:** `uvx --from https://github.com/xmr1232/pathology/archive/refs/tags/v0.1.0.tar.gz pathology why python` builds and runs.

The resolution logic takes the platform as an argument, so Windows semantics are tested on any OS and vice versa. Two real portability bugs were caught by CI and fixed:

1. The Windows Store-alias detection matched a backslash path pattern, which never matched when a `windows`-platform audit ran on POSIX-style paths.
2. Python 3.13 changed `ntpath.isabs()` to stop treating a leading `/` as absolute, which wrongly flagged drive-relative entries as `relative` — only visible on Python 3.13 + POSIX, i.e. only on CI.

## Limitations

- Models the OS-level search (`PATH` + `PATHEXT`, current directory first on Windows). Shell-specific precedence such as PowerShell aliases/functions/cmdlets or the bash command hash cache is not modeled.
- Does not look at the Windows registry (`App Paths`) or the calling process's own directory.
- `doctor` reports; it does not edit your PATH.

## License

MIT
