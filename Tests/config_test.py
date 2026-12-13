import runpy
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "Sources/AiCli/Setup/Set-CodexAccess.py"
configure = runpy.run_path(str(SCRIPT))["configure"]


class ConfigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "config.toml"

    def test_preview_and_policy_conflict_leave_bytes_untouched(self):
        self.path.write_bytes(b"model = 'example'\n")
        configure(self.path)
        self.assertEqual(self.path.read_bytes(), b"model = 'example'\n")
        for key in ("approval_policy", "sandbox_mode", "default_permissions", "sandbox_workspace_write"):
            original = f"{key} = 'custom'\n".encode()
            self.path.write_bytes(original)
            with self.assertRaises(SystemExit):
                configure(self.path, apply=True)
            self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_preserve_tables_and_make_only_one_backup(self):
        for newline in ("\n", "\r\n"):
            for name in ("alpha", "Δ", "テスト", "🐍"):
                original = f"[tools]{newline}name = '{name}'{newline}".encode()
                self.path.write_bytes(original)
                configure(self.path, apply=True)
                configure(self.path, apply=True)
                data = self.path.read_bytes()
                self.assertTrue(data.endswith(original))
                self.assertEqual(tomllib.loads(data.decode())["tools"]["name"], name)
                self.assertEqual(tomllib.loads(data.decode())["sandbox_mode"], "danger-full-access")
                backup, = self.path.parent.glob("*.bak")
                self.assertEqual(backup.read_bytes(), original)
                backup.unlink()

    def test_concurrent_edit_wins(self):
        self.path.write_bytes(b"model = 'a'\n")
        with (
            patch.object(Path, "read_bytes", side_effect=[b"model = 'a'\n", b"model = 'b'\n"]),
            self.assertRaisesRegex(SystemExit, "changed"),
        ):
            configure(self.path, apply=True)
        self.assertEqual(self.path.read_bytes(), b"model = 'a'\n")
