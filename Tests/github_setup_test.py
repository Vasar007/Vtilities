"""Exercise setup with temporary files and no account, SSH or WSL connection."""

import base64
import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / "Sources/GitHubBot"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def fingerprint(value):
    return base64.b64encode(hashlib.sha256(value).digest()).decode()


def load_setup(root, merge=False):
    profile = {
        "owner": "example",
        "app_name": "Example Tools",
        "slug": "example-tools",
        "bot_id": 42,
        "install_dir": ".local/share/example-tools",
        "merge_repos": ["example/repo"] if merge else [],
        "hosts": {
            "guest": {"hostname": "linux", "user": "worker", "distribution": "ExampleLinux"},
            "server": {
                "hostname": "host",
                "user": "worker",
                "recovery": {
                    "admin": "control",
                    "uid": 501,
                    "service": "restore-key",
                    "credential": "app.cred",
                },
            },
        },
    }
    bot = SimpleNamespace(
        ROOT=root,
        PROFILE=profile,
        require=require,
        fingerprint=fingerprint,
        github=Mock(side_effect=AssertionError("Unexpected network request")),
        signed=Mock(return_value="dummy"),
        installation_token=Mock(return_value=nullcontext("dummy")),
        secret=Mock(return_value=b"pc"),
        activate=Mock(),
        verify_server=Mock(),
        node_path=Mock(),
        gh_path=Mock(return_value=Path(__file__)),
        changes=Mock(),
        atomic=lambda p, data, *args: p.write_bytes(data),
    )
    spec = importlib.util.spec_from_file_location("test_setup", SOURCE / "setup.py")
    setup = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"bot": bot}), patch.object(sys, "path", sys.path.copy()):
        spec.loader.exec_module(setup)
    return setup


class SetupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.setup = load_setup(self.root)
        for name in ("bot.py", "merge_gate.py", "release_gate.py", "profile_config.py"):
            (self.root / name).write_bytes(name.encode())
        self.app = {"app": 1, "slug": "example-tools"}
        self.setup.APP.write_text(json.dumps(self.app))
        self.target = {
            "id": 5,
            "account": {"login": "example"},
            "app_id": 1,
            "app_slug": "example-tools",
            "repository_selection": "all",
            "permissions": dict(self.setup.RIGHTS, metadata="read"),
        }
        self.viewer = {"data": {"viewer": {"login": "example-tools[bot]", "databaseId": 42}}}
        self.repo = {"name": "repo", "owner": {"login": "example"}}
        self.start = self.enterContext(patch("subprocess.run", side_effect=AssertionError("Live process")))
        self.enterContext(patch("webbrowser.open", side_effect=AssertionError("Live browser")))
        self.enterContext(patch("builtins.print"))

    def test_registration_rejects_another_app_before_storing_a_key(self):
        self.setup.APP.unlink()
        self.setup.github.side_effect = [{"owner": {"login": "example"}, "slug": "other"}]
        with (
            patch.object(self.setup, "HTTPServer") as server,
            patch("webbrowser.open", return_value=True),
            self.assertRaisesRegex(RuntimeError, "app name"),
        ):
            server.return_value.__enter__.return_value.code = "dummy"
            self.setup.register()
        self.setup.bot.secret.assert_not_called()
        self.assertTrue(self.setup.APP.with_suffix(".pending").exists())
        self.assertFalse(self.setup.APP.exists())

    def test_both_repository_selections_skip_archived_pages(self):
        for selection in ("selected", "all"):
            self.setup.github.side_effect = [
                dict(self.target, repository_selection=selection),
                self.viewer,
                {"repositories": [dict(self.repo, archived=True)] * 100, "total_count": 101},
                {"repositories": [self.repo], "total_count": 101},
            ]
            self.assertEqual(self.setup.installation(self.app, b"pc")["repo"], "repo")
            self.assertTrue(self.setup.github.call_args.args[0].endswith("page=2"))

    def test_missing_or_wrong_bot_id_stops_before_activation(self):
        for value in (None, 99):
            self.setup.bot.PROFILE["bot_id"] = value
            self.setup.github.side_effect = [self.target, self.viewer]
            with self.assertRaisesRegex(RuntimeError, "Set bot_id to 42"):
                self.setup.installation(self.app, b"pc")
            self.assertEqual(self.setup.bot.PROFILE["bot_id"], value)

    def test_existing_host_updates_instructions_after_approval_without_an_import(self):
        self.setup.remember("guest", fingerprint(b"guest"))
        with (
            patch.object(sys, "argv", ["setup.py", "--hosts", "guest"]),
            patch.object(self.setup, "remote", return_value=fingerprint(b"guest")) as remote,
            patch.object(self.setup, "installation", return_value={"installation": 5}),
            patch("builtins.input", return_value="YES"),
        ):
            self.setup.main()
        self.assertEqual(
            [call.args for call in remote.call_args_list],
            [("guest",), ("guest", "configure"), ("guest", "status")],
        )

    def test_write_access_requires_an_explicit_merge_repository(self):
        write = dict(self.target, permissions=dict(self.target["permissions"], contents="write"))
        self.setup.github.side_effect = [write]
        with self.assertRaisesRegex(RuntimeError, "permissions"):
            self.setup.installation(self.app, b"pc")
        self.setup.bot.installation_token.assert_not_called()
        enabled = load_setup(self.root, merge=True)
        self.assertEqual(enabled.RIGHTS["contents"], "write")
        for target in (write, self.target):
            enabled.github.side_effect = [target, self.viewer, {"repositories": [self.repo]}]
            self.assertEqual(enabled.installation(self.app, b"pc")["installation"], 5)

    def test_explicit_extra_permissions_do_not_hide_missing_grants(self):
        self.setup.bot.PROFILE["approved_permissions"] = {"actions": "write", "deployments": "write"}
        perms = dict(self.target["permissions"], actions="write", deployments="write")
        self.setup.github.side_effect = [
            dict(self.target, permissions=perms),
            self.viewer,
            {"repositories": [self.repo]},
        ]
        self.assertEqual(self.setup.installation(self.app, b"pc")["installation"], 5)
        del perms["pull_requests"]
        self.setup.github.side_effect = [dict(self.target, permissions=perms)]
        with self.assertRaisesRegex(RuntimeError, "permissions"):
            self.setup.installation(self.app, b"pc")

    def test_wrong_owner_scope_and_identity_fail_before_repository_access(self):
        for target in (
            dict(self.target, account={"login": "other"}),
            dict(self.target, repository_selection="unknown"),
            dict(self.target, permissions=dict(self.target["permissions"], administration="write")),
            dict(self.target, suspended_at="yesterday"),
        ):
            self.setup.github.side_effect = [target]
            with self.assertRaises(RuntimeError):
                self.setup.installation(self.app, b"pc")
        self.setup.github.side_effect = [self.target, {"data": {"viewer": {"login": "example"}}}]
        with self.assertRaisesRegex(RuntimeError, "expected bot"):
            self.setup.installation(self.app, b"pc")

    def test_duplicate_keys_fail_before_the_first_request(self):
        key = self.root / "sample"
        for value, hosts in ((b"pc", ["guest"]), (b"example", ["guest", "server"])):
            key.write_bytes(value)
            with self.assertRaises(RuntimeError):
                self.setup.plan_keys(self.app, b"pc", [(h, key) for h in hosts])
        self.setup.github.assert_not_called()

    def test_rotation_cannot_transfer_an_existing_key_to_another_host(self):
        self.setup.remember("server", fingerprint(b"assigned"))
        first = self.root / "sample"
        second = self.root / "replacement"
        first.write_bytes(b"assigned")
        second.write_bytes(b"new")
        imports = [("server", second), ("guest", first)]
        with self.assertRaisesRegex(RuntimeError, "already belongs"):
            self.setup.plan_keys(self.app, b"pc", imports)
        self.setup.github.assert_not_called()

    def test_remote_checks_every_import_before_it_receives_a_key(self):
        modules = ["bot.py", "merge_gate.py", "release_gate.py", "profile_config.py"]
        self.start.side_effect = None
        self.start.return_value = SimpleNamespace(returncode=0, stdout=b"ok")
        for host in ("guest", "server"):
            self.setup.remote(host, "receive", b"sample-key")
            launch = self.start.call_args
            argv = launch.args[0]
            self.assertEqual(launch.kwargs["input"], b"sample-key")
            self.assertNotIn("sample-key", str(argv))
            self.assertIn("ExampleLinux" if host == "guest" else "StrictHostKeyChecking=yes", argv)
            command = argv[-1]
            for name in modules:
                digest = hashlib.sha256(name.encode()).hexdigest()
                self.assertLess(command.index(digest + "  " + name), command.index("bot.py receive"))
        self.start.return_value = SimpleNamespace(returncode=255)
        with self.assertRaisesRegex(RuntimeError, "exit 255"):
            self.setup.remote("server", "receive", b"sample-key")
        self.assertEqual(self.start.call_count, 3)

    def test_restore_rejects_an_unconfigured_target_bad_alias_or_fingerprint(self):
        with self.assertRaises(RuntimeError):
            self.setup.recovery("guest", "restore", expected=fingerprint(b"test"))
        with self.assertRaises(RuntimeError):
            self.setup.recovery("server", "restore", expected="'injected'")
        self.setup.HOSTS["server"]["recovery"]["admin"] = "-oOtherOption"
        with self.assertRaises(RuntimeError):
            self.setup.recovery("server", "restore", expected=fingerprint(b"test"))
        self.start.assert_not_called()

    def test_restore_uses_the_service_only_for_the_recorded_key(self):
        fp = fingerprint(b"assigned")
        self.setup.remember("server", fp)
        self.start.side_effect = [
            SimpleNamespace(returncode=0),
            SimpleNamespace(returncode=0, stdout=f"status\n{fp}\n".encode()),
        ]
        with patch.object(sys, "argv", ["setup.py", "--restore", "server"]):
            self.setup.main()
        restore, status = self.start.call_args_list
        argv = restore.args[0]
        self.assertIn("control", argv)
        self.assertIn("service=restore-key.service", argv[-1])
        self.assertIn("/etc/credstore.encrypted/app.cred", argv[-1])
        self.assertIn(fp, argv[-1])
        self.assertNotIn("sample-key", str(argv))
        self.assertIn("bot.py status", status.args[0][-1])
        self.assertIn("bot.py fingerprint", status.args[0][-1])
        self.setup.bot.secret.assert_not_called()

    def test_check_does_not_activate_or_distribute_a_key(self):
        self.setup.remember("server", fingerprint(b"server"))
        with (
            patch.object(sys, "argv", ["setup.py", "--check", "--hosts", "server"]),
            patch.object(self.setup, "remote", return_value=fingerprint(b"server")) as remote,
            patch("builtins.input", return_value="NO") as prompt,
        ):
            self.setup.main()
        prompt.assert_not_called()
        remote.assert_called_once_with("server", read_key=True)
        self.setup.bot.activate.assert_not_called()
        self.setup.github.assert_not_called()
