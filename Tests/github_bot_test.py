"""Offline checks for identity selection, local settings and token permissions."""

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Sources/GitHubBot"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SOURCE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LauncherTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = self.home = Path(temp.name)
        profile = home / ".vtilities/GitHubBot.json"
        profile.parent.mkdir()
        profile.write_bytes((ROOT / "Templates/GitHubBot.example.json").read_bytes())
        self.settings = load("profile_config")
        with (
            patch.object(Path, "home", return_value=home),
            patch.dict(sys.modules, {"profile_config": self.settings}),
            patch.object(sys, "path", list(sys.path)),
        ):
            self.bot = load("bot")
        self.info = {"slug": self.bot.PROFILE["slug"], "installation": 5}
        self.launch = self.enterContext(patch.object(self.bot, "gh_path", return_value=Path("fixture-gh")))
        self.proc = self.enterContext(patch.object(subprocess, "run"))
        self.proc.side_effect = self.fake_cli
        self.viewer = self.bot.BOT_LOGIN
        self.calls = []
        self.enterContext(
            patch.dict(os.environ, GH_TOKEN="ambient", GITHUB_TOKEN="ambient", GH_DEBUG="api")
        )

    def fake_cli(self, command, **options):
        self.calls.append((command, options["env"]))
        if command[1:3] == ["api", "graphql"] and ".data.viewer.login" in command:
            return subprocess.CompletedProcess(command, 0, (self.viewer + "\n").encode())
        return subprocess.CompletedProcess(command, 7)

    def test_one_personal_action_does_not_change_default(self):
        args = ["pr", "create", "--head", "topic", "--title", "A test"]
        with patch.object(self.bot, "installation_token", return_value=nullcontext("mock-app")) as mint:
            self.viewer = self.bot.PERSONAL
            self.assertEqual(self.bot.personal_gh(["--as", self.viewer, *args]), 7)
            mint.assert_not_called()
            self.assertNotIn("GH_TOKEN", self.calls[-1][1])
            self.viewer = self.bot.BOT_LOGIN
            self.assertEqual(self.bot.run_gh(self.info, b"dummy", args), 7)
            self.assertEqual(self.calls[-1][1]["GH_TOKEN"], "mock-app")
            self.assertFalse(Path(self.calls[-1][1]["GH_CONFIG_DIR"]).exists())
        self.assertEqual(os.environ["GH_TOKEN"], "ambient")
        for _, env in self.calls:
            self.assertNotIn("GITHUB_TOKEN", env)
            self.assertNotIn("GH_DEBUG", env)

    def test_wrong_actor_stops_before_requested_command(self):
        self.viewer = "unrelated-user"
        with self.assertRaises(RuntimeError):
            self.bot.personal_gh(["--as", self.bot.PERSONAL, "issue", "create"])
        with (
            patch.object(self.bot, "installation_token", return_value=nullcontext("mock-app")),
            self.assertRaises(RuntimeError),
        ):
            self.bot.run_gh(self.info, b"dummy", ["issue", "create"])
        self.assertEqual(len(self.calls), 2)
        for command, _ in self.calls:
            self.assertIn(".data.viewer.login", command)

    def test_personal_mode_refuses_other_identities_and_raw_requests(self):
        owner = self.bot.PERSONAL
        for args in (
            ["--as", "other", "issue", "create"],
            ["--as", owner, "api", "graphql"],
            ["--as", owner, "api", "repos/tmp/demo/pulls/3/merge", "-X", "PUT"],
            ["--as", owner, "pr", "merge", "3"],
            ["--as", owner, "pr", "new", "-fw"],
            ["--as", owner, "auth", "token"],
            ["--as", owner, "--mode", "full", "pr", "merge", "3"],
        ):
            with self.subTest(args=args), self.assertRaises(RuntimeError):
                self.bot.personal_gh(args)
        self.proc.assert_not_called()

    def test_discussion_body_is_data(self):
        self.viewer = self.bot.PERSONAL
        title = 'test") { unrelated }'
        self.bot.personal_gh(
            [
                "--as",
                self.viewer,
                "discussion",
                "create",
                "--repository-id",
                "r",
                "--category-id",
                "c",
                "--title",
                title,
                "--body",
                "test",
            ]
        )
        command = self.calls[-1][0]
        self.assertIn("title=" + title, command)
        query = next(a for a in command if a.startswith("query="))
        self.assertNotIn(title, query)

    def test_ordinary_commands_cannot_request_a_merge(self):
        with patch.object(self.bot, "installation_token") as mint:
            for args in (
                ["pr", "merge", "2"],
                ["release", "create", "v1.0.0"],
                ["pr", "-R", "x/y", "merge", "2"],
                ["api", "graphql", "-iH", "custom"],
                ["api", "--hostname=other", "test"],
                ["pr", "create"],
                ["pr", "checkout", "2"],
            ):
                with self.subTest(args=args), self.assertRaises(RuntimeError):
                    self.bot.run_gh(self.info, b"dummy", args)
            mint.assert_not_called()

    def test_merge_requires_the_gate_and_a_single_repository_token(self):
        gate = Mock()
        gate.target_repo.return_value = "example-owner/tool"
        gate.merge.return_value = 0
        args = [
            "pr",
            "merge",
            "3",
            "--repo",
            "example-owner/tool",
            "--squash",
            "--match-head-commit",
            "a" * 40,
        ]
        with (
            patch.dict(sys.modules, {"merge_gate": gate}),
            patch.object(self.bot, "installation_token", return_value=nullcontext("mock-app")) as mint,
        ):
            result = self.bot.run_gh(self.info, b"dummy", ["--mode", "full", *args])
        self.assertEqual(result, 0)
        mint.assert_called_once_with(self.info, 5, b"dummy", merge_repo="example-owner/tool")
        gate.target_repo.assert_called_once_with(args)
        gate.merge.assert_called_once()
        self.assertEqual(gate.merge.call_args.args[2], args)
        self.assertEqual(gate.merge.call_args.args[1]["GH_TOKEN"], "mock-app")
        self.assertEqual(len(self.calls), 1)
        self.assertIn(".data.viewer.login", self.calls[0][0])

    def test_reject_approval_and_unexpected_mcp_writes(self):
        for flag in ["--approve", "-a", "-ab"]:
            args = ["pr", "review", "3", flag]
            with self.assertRaises(RuntimeError):
                self.bot.personal_gh(["--as", self.bot.PERSONAL, *args])
            with self.assertRaises(RuntimeError):
                self.bot.check_gh_args(args)
        allowed = set(self.bot.command()[-1].split(","))
        self.bot.check_tools(allowed)
        for tool in ["merge_pull_request", "push_files", "delete_repository", "new_command"]:
            self.assertNotIn(tool, allowed)
            with self.assertRaises(RuntimeError):
                self.bot.check_tools(allowed | {tool})

    def test_token_permissions_and_revocation(self):
        owner = self.bot.PERSONAL.lower()
        repo = owner + "/tool"
        with patch.object(self.bot, "signed", return_value="mock"), patch.object(self.bot, "github") as api:
            with (
                self.assertRaises(RuntimeError),
                self.bot.installation_token({}, 5, b"dummy", merge_repo=repo),
            ):
                self.fail("Unexpected token")
            api.assert_not_called()
            self.bot.PROFILE["merge_repos"] = [repo]
            for target, access in ((None, "read"), (repo, "write")):
                api.reset_mock()
                api.return_value = {
                    "token": "mock",
                    "permissions": {"contents": access},
                    "repositories": [{"full_name": repo}],
                }
                with (
                    self.assertRaisesRegex(RuntimeError, "test failure"),
                    self.bot.installation_token({}, 5, b"dummy", merge_repo=target),
                ):
                    raise RuntimeError("test failure")
                payload = api.call_args_list[0].kwargs["payload"]
                self.assertEqual(payload["permissions"]["contents"], access)
                self.assertEqual(payload.get("repositories"), ["tool"] if target else None)
                api.assert_called_with("/installation/token", "mock", revoke=True)
            api.return_value["repositories"] = [{"full_name": "other/tool"}]
            with (
                self.assertRaises(RuntimeError),
                self.bot.installation_token({}, 5, b"dummy", merge_repo=repo),
            ):
                self.fail("Unexpected repository")
            api.assert_called_with("/installation/token", "mock", revoke=True)

    def test_reject_unsafe_host_and_path_values(self):
        for key, value in (
            ("owner", "foo;echo"),
            ("install_dir", "../repo"),
            ("install_dir", "/etc"),
            ("merge_repos", ["user/*"]),
            ("bot_id", True),
            ("hosts", {"-oProxy": {}}),
            ("hosts", {"target": {"user": "a", "hostname": "$(command)"}}),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.settings.validate({**self.bot.PROFILE, key: value})

    def test_owner_pattern_is_separate_for_each_operation(self):
        owner = self.bot.PERSONAL.lower()
        repo = owner + "/tool"
        self.bot.PROFILE["merge_repos"] = [owner + "/*"]
        self.settings.validate(self.bot.PROFILE)
        with patch.object(self.bot, "signed", return_value="mock"), patch.object(self.bot, "github") as api:
            for kw in [
                {"merge_repo": "other/tool"},
                {"release_repo": repo},
                {"merge_repo": repo, "release_repo": repo},
                {"merge_repo": owner + "/*"},
            ]:
                with self.assertRaises(RuntimeError), self.bot.installation_token({}, 5, b"dummy", **kw):
                    self.fail("Unexpected token")
            api.assert_not_called()
            self.bot.PROFILE["release_repos"] = [owner + "/*"]
            api.return_value = {
                "token": "mock",
                "permissions": {"contents": "write"},
                "repositories": [{"full_name": repo}],
            }
            for key in ["merge_repo", "release_repo"]:
                with self.bot.installation_token({}, 5, b"dummy", **{key: repo}):
                    payload = api.call_args.kwargs["payload"]
                    self.assertEqual(payload["repositories"], ["tool"])
                    self.assertEqual(payload["permissions"]["contents"], "write")
                    self.assertNotIn("issues", payload["permissions"])
                    self.assertNotIn("workflows", payload["permissions"])
                api.assert_called_with("/installation/token", "mock", revoke=True)

    def test_release_routes_only_to_the_scoped_gate(self):
        gate = Mock()
        gate.parse.return_value.repo = "example-owner/tool"
        gate.publish.return_value = 0
        args = ["release", "create", "v1.2.3"]
        with (
            patch.dict(sys.modules, {"release_gate": gate, "merge_gate": Mock()}),
            patch.object(self.bot, "installation_token", return_value=nullcontext("mock-app")) as mint,
        ):
            self.assertEqual(self.bot.run_gh(self.info, b"dummy", ["--mode", "full", *args]), 0)
        mint.assert_called_once_with(self.info, 5, b"dummy", release_repo="example-owner/tool")
        gate.publish.assert_called_once()
        self.assertEqual(len(self.calls), 1)

    def test_real_parser_selects_one_release_repository_and_never_uses_merge(self):
        release = load("release_gate")
        merge = Mock()
        with (
            patch.dict(sys.modules, {"merge_gate": merge, "release_gate": release}),
            patch.object(release, "publish", return_value=0) as publish,
            patch.object(self.bot, "installation_token", return_value=nullcontext("mock-app")) as mint,
        ):
            result = self.bot.run_gh(
                self.info,
                b"dummy",
                [
                    "--mode",
                    "full",
                    "release",
                    "create",
                    "v1.0.0",
                    "--repo",
                    "Example-Owner/Tool",
                    "--target",
                    "a" * 40,
                    "--title",
                    "Sample",
                    "--notes-file",
                    "notes.md",
                ],
            )
        self.assertEqual(result, 0)
        mint.assert_called_once_with(self.info, 5, b"dummy", release_repo="example-owner/tool")
        merge.merge.assert_not_called()
        publish.assert_called_once()
        self.assertEqual(publish.call_args.args[2].repo, "example-owner/tool")

    def test_instruction_upgrade_preserves_other_text(self):
        home = self.home
        (home / ".claude").mkdir()
        (home / ".codex").mkdir()
        (home / ".claude.json").write_text("{}")
        (home / ".claude/settings.json").write_text("{}")
        (home / ".codex/config.toml").write_text("")
        for rel, rule in (
            (".claude/CLAUDE.md", self.bot.PREVIOUS_RULE),
            (".codex/AGENTS.md", self.bot.BASE_RULE),
        ):
            (home / rel).write_bytes(("keep\n" + rule + "end\n").replace("\n", "\r\n").encode())
        for path, data, original in self.bot.changes()[2]:
            if path.suffix == ".md":
                self.assertEqual(data, ("keep\n" + self.bot.RULE + "end\n").replace("\n", "\r\n").encode())
            self.bot.atomic(path, data, original)
        self.assertFalse(self.bot.changes()[2])
        (home / ".codex/AGENTS.md").write_text("## GitHub bot\ncustom text")
        with self.assertRaises(RuntimeError):
            self.bot.changes()
