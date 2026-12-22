import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO

from pathology import cli, core

HERE = os.path.dirname(os.path.abspath(__file__))


def make_file(directory, name, content=b""):
    path = os.path.join(directory, name)
    with open(path, "wb") as handle:
        handle.write(content)
    return path


class FakePath(unittest.TestCase):
    """Temp directory tree with fake executables, used by both platforms' tests."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.a = os.path.join(self.tmp.name, "a")
        self.b = os.path.join(self.tmp.name, "b")
        os.mkdir(self.a)
        os.mkdir(self.b)

    def tearDown(self):
        self.tmp.cleanup()


class SplitTests(unittest.TestCase):
    def test_windows_uses_semicolon_and_keeps_empty_entries(self):
        self.assertEqual(core.split_path("C:\\a;;C:\\b", core.WINDOWS), ["C:\\a", "", "C:\\b"])

    def test_posix_uses_colon(self):
        self.assertEqual(core.split_path("/a:/b", core.POSIX), ["/a", "/b"])

    def test_current_platform_matches_os(self):
        expected = core.WINDOWS if os.name == "nt" else core.POSIX
        self.assertEqual(core.current_platform(), expected)


class AuditTests(unittest.TestCase):
    def test_reports_missing_duplicate_empty_and_file(self):
        existing = tempfile.gettempdir()
        a_file = __file__
        path_value = ";".join([existing, existing, r"C:\no\such\dir", "", a_file])
        entries = core.audit(path_value, core.WINDOWS)
        self.assertEqual(entries[0].problems, [])
        self.assertEqual(entries[1].problems, ["duplicate"])
        self.assertEqual(entries[1].duplicate_of, 1)
        self.assertEqual(entries[2].problems, ["missing"])
        self.assertEqual(entries[3].problems, ["empty"])
        self.assertEqual(entries[4].problems, ["not-directory"])

    def test_windows_duplicates_ignore_case(self):
        entries = core.audit(r"C:\Tools\Bin;C:\tools\bin", core.WINDOWS)
        self.assertIn("duplicate", entries[1].problems)
        self.assertEqual(entries[1].duplicate_of, 1)

    def test_posix_duplicates_are_case_sensitive(self):
        entries = core.audit("/tools/bin:/Tools/bin", core.POSIX)
        self.assertNotIn("duplicate", entries[0].problems)
        self.assertNotIn("duplicate", entries[1].problems)

    def test_empty_posix_entry_is_flagged_as_risky(self):
        entries = core.audit("/usr/bin::/bin", core.POSIX)
        self.assertEqual(entries[1].problems, ["empty"])
        self.assertIn("CURRENT", core.explain("empty", core.POSIX))
        self.assertNotIn("CURRENT", core.explain("empty", core.WINDOWS))

    def test_relative_and_unexpanded_entries(self):
        entries = core.audit("tools/bin;%NOPE_VAR%", core.WINDOWS)
        self.assertEqual(entries[0].problems, ["relative", "missing"])
        self.assertIn("unexpanded", entries[1].problems)

    def test_quoted_entry_is_handled(self):
        existing = tempfile.gettempdir()
        entries = core.audit('"%s"' % existing, core.WINDOWS)
        self.assertEqual(entries[0].problems, [])

    def test_clean_path_has_no_problems(self):
        entries = core.audit(tempfile.gettempdir(), core.WINDOWS)
        self.assertFalse(any(e.problems for e in entries))


class ResolveWindowsTests(FakePath):
    PATHEXT = ".COM;.EXE;.BAT;.CMD"

    def test_first_directory_on_path_wins(self):
        make_file(self.a, "tool.exe", b"MZ")
        make_file(self.b, "tool.exe", b"MZ")
        result = core.resolve("tool", [self.b, self.a], core.WINDOWS, self.PATHEXT)
        self.assertEqual([os.path.dirname(c.path) for c in result.candidates], [self.b, self.a])
        self.assertEqual(result.searched, 2)
        self.assertEqual(result.extensions, [".COM", ".EXE", ".BAT", ".CMD"])

    def test_pathext_order_decides_within_a_directory(self):
        make_file(self.a, "tool.cmd")
        make_file(self.a, "tool.exe", b"MZ")
        result = core.resolve("tool", [self.a], core.WINDOWS, self.PATHEXT)
        self.assertEqual(len(result.candidates), 1)
        self.assertTrue(result.winner.path.endswith("tool.exe"))
        self.assertEqual(result.winner.kind, "binary")

    def test_bat_and_cmd_are_scripts(self):
        make_file(self.a, "tool.bat")
        result = core.resolve("tool", [self.a], core.WINDOWS, self.PATHEXT)
        self.assertEqual(result.winner.kind, "script")

    def test_zero_byte_exe_in_windowsapps_is_a_store_alias(self):
        aliases = os.path.join(self.tmp.name, "WindowsApps")
        os.mkdir(aliases)
        make_file(aliases, "tool.exe")  # app-execution aliases are 0-byte reparse points
        result = core.resolve("tool", [aliases], core.WINDOWS, self.PATHEXT)
        self.assertEqual(result.winner.kind, "alias")
        self.assertEqual(result.winner.path, os.path.join(aliases, "tool.exe"))

    def test_command_with_extension_skips_pathext(self):
        make_file(self.a, "tool.cmd")
        result = core.resolve("tool.cmd", [self.a], core.WINDOWS, self.PATHEXT)
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(result.extensions, [])

    def test_missing_command(self):
        result = core.resolve("nope", [self.a, self.b, ""], core.WINDOWS, self.PATHEXT)
        self.assertIsNone(result.winner)
        self.assertEqual(result.searched, 2)

    def test_current_directory_is_searched_first_on_windows(self):
        make_file(self.a, "tool.exe", b"MZ")
        make_file(self.b, "tool.exe", b"MZ")
        result = core.resolve("tool", [self.a], core.WINDOWS, self.PATHEXT, cwd=self.b)
        self.assertEqual(result.winner.order, "<cwd>")
        self.assertEqual(result.candidates[1].order, 1)


    def test_patext_spelling_is_corrected_to_the_file_on_disk(self):
        make_file(self.a, "tool.exe", b"MZ")
        result = core.resolve("tool", [self.a], core.WINDOWS, ".COM;.EXE;.BAT;.CMD")
        self.assertTrue(result.winner.path.endswith("tool.exe"))


class ResolvePosixTests(FakePath):
    def test_only_executable_files_are_candidates(self):
        if os.name == "nt":
            self.skipTest("executable bit does not exist on Windows")
        good = make_file(self.a, "tool", b"#!/bin/sh\n")
        make_file(self.b, "tool", b"#!/bin/sh\n")
        os.chmod(good, 0o755)
        result = core.resolve("tool", [self.b, self.a], core.POSIX)
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(result.winner.kind, "script")
        self.assertEqual(result.extensions, [])

    def test_shebang_script_and_binary_are_distinguished(self):
        script = make_file(self.a, "s", b"#!/usr/bin/env python\n")
        binary = make_file(self.a, "b", b"\x7fELF")
        for path in (script, binary):
            os.chmod(path, 0o755)
        kinds = {os.path.basename(c.path): c.kind for c in core.resolve("s", [self.a], core.POSIX).candidates}
        self.assertEqual(kinds["s"], "script")
        kinds = {os.path.basename(c.path): c.kind for c in core.resolve("b", [self.a], core.POSIX).candidates}
        self.assertEqual(kinds["b"], "binary")


class CliTests(FakePath):
    def run_cli(self, argv):
        out = StringIO()
        with redirect_stdout(out):
            code = cli.main(argv)
        return code, out.getvalue().rstrip("\n")

    def test_why_json_output_and_exit_code(self):
        if os.name == "nt":
            path = os.path.join(self.a, "tool.exe")
            open(path, "wb").close()
        else:
            path = make_file(self.a, "tool", b"#!/bin/sh\n")
            os.chmod(path, 0o755)
        old = os.environ.get("PATH")
        os.environ["PATH"] = self.a
        try:
            code, out = self.run_cli(["why", "--json", "tool", "missing"])
        finally:
            if old is None:
                os.environ.pop("PATH", None)
            else:
                os.environ["PATH"] = old
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data[0]["winner"]["path"], path)
        self.assertEqual(data[1]["candidates"], [])
        self.assertEqual(data[1]["winner"], None)

    def test_doctor_reports_missing_dir_and_exit_code(self):
        old = os.environ.get("PATH")
        os.environ["PATH"] = os.path.join(self.tmp.name, "gone")
        try:
            code, out = self.run_cli(["doctor"])
        finally:
            if old is None:
                os.environ.pop("PATH", None)
            else:
                os.environ["PATH"] = old
        self.assertEqual(code, 1)
        self.assertIn("1 problems", out)
        self.assertIn("MISSING", out)

    def test_doctor_json(self):
        old = os.environ.get("PATH")
        os.environ["PATH"] = self.a
        try:
            code, out = self.run_cli(["doctor", "--json"])
        finally:
            if old is None:
                os.environ.pop("PATH", None)
            else:
                os.environ["PATH"] = old
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["problems"], 0)

    def test_unknown_command_is_usage_error(self):
        out = StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as ctx:
            cli.main(["frobnicate"])
        self.assertEqual(ctx.exception.code, 2)

    def test_module_runs_as_script(self):
        code = subprocess.run([sys.executable, "-m", "pathology", "--version"], capture_output=True,
                              text=True, cwd=os.path.dirname(HERE))
        self.assertEqual(code.returncode, 0)
        self.assertIn("pathology", code.stdout)


if __name__ == "__main__":
    unittest.main()
