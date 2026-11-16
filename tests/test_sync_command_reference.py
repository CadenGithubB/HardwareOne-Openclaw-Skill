"""Regression coverage for firmware schema changes and release snapshots."""

import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest


SPEC = importlib.util.spec_from_file_location(
    "sync_command_reference",
    Path(__file__).resolve().parents[1] / "tools" / "sync_command_reference.py",
)
sync = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync)


class CommandMetadataTests(unittest.TestCase):
    def test_privileges_across_registry_generations(self):
        for suffix in ("true", '"voice", nullptr, true', '"voice", nullptr, nullptr, true'):
            with self.subTest(suffix=suffix):
                command = sync._parse_command(
                    '"reset", "Reset", true, handler, "reset confirm", ' + suffix
                )
                self.assertTrue(command["superadmin"])
                self.assertIn("*(super admin)*", sync._command_line(command))
        for suffix in ("", ", false", ', "voice", nullptr'):
            with self.subTest(suffix=suffix):
                command = sync._parse_command(
                    '"status", "Status", false, handler, nullptr' + suffix
                )
                self.assertFalse(command["superadmin"])


class FirmwareSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.src = self.root / "components" / "hardwareone"
        self.src.mkdir(parents=True)
        (self.root / "main").mkdir()
        (self.root / "main" / "main.cpp").write_text("// main\n")
        self.production = self.src / "System_Utils.cpp"
        self.production.write_text('''
const CommandEntry coreCommands[] = {
  {"status", "Read status", false, handler, "status"},
};
const SettingEntry coreSettings[] = {
  {"enabled", SETTING_BOOL, &state, 1, 0, nullptr, 0, 1,
   "Enabled", nullptr, false, "core", "status", false},
};
const CommandModule gCommandModules[] = {
  {"core", "Core", nullptr, coreCommands, &count, 0},
};
''')
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-qm", "Release")
        self.git("tag", "v1")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.root), *args], text=True, stderr=subprocess.PIPE,
        ).strip()

    def test_host_fixtures_cannot_add_settings_or_replace_command_tables(self):
        for directory in ("test/host", "tests"):
            fixture = self.src / directory / "fixture.cpp"
            fixture.parent.mkdir(parents=True)
            fixture.write_text('''
const CommandEntry coreCommands[] = {
  {"fake1", "", false, handler}, {"fake2", "", false, handler},
};
const SettingEntry entries[] = {
  {"fake", SETTING_BOOL, &state, 0, 0, nullptr, 0, 1},
};
''')
        modules, settings, warnings, stats = sync.collect(self.root)
        self.assertEqual([c["name"] for c in modules[0]["commands"]], ["status"])
        self.assertEqual([s["key"] for s in settings], ["enabled"])
        self.assertEqual(stats["settings"], 1)
        self.assertEqual(warnings, [])

    def test_release_ref_ignores_edits_and_preserves_checkout(self):
        commit = self.git("rev-parse", "HEAD")
        self.production.write_text(self.production.read_text().replace('"status"', '"changed"'))
        before = self.git("status", "--porcelain")
        with sync.firmware_snapshot(self.root, "v1") as (source, revision):
            modules, _, _, _ = sync.collect(source)
            self.assertEqual(revision, commit[:12])
            self.assertEqual(modules[0]["commands"][0]["name"], "status")
            snapshot_path = source
        self.assertFalse(snapshot_path.exists())
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertIn('"changed"', self.production.read_text())

    def test_test_only_changes_do_not_change_source_digest(self):
        before = sync._source_digest(self.root)
        fixture = self.src / "test" / "fixture.cpp"
        fixture.parent.mkdir()
        fixture.write_text("// unrelated host harness\n")
        self.assertEqual(sync._source_digest(self.root), before)
        self.production.write_text(self.production.read_text() + "// production change\n")
        self.assertNotEqual(sync._source_digest(self.root), before)

    def test_unknown_ref_fails_without_using_working_tree(self):
        with self.assertRaisesRegex(SystemExit, "cannot read firmware ref"):
            with sync.firmware_snapshot(self.root, "missing-tag"):
                self.fail("Unknown release must not fall back to local source")


if __name__ == "__main__":
    unittest.main()
