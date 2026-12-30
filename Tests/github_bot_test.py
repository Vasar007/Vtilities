"""Offline checks for identity selection, local settings and token permissions."""

import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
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
        self.bot = self.load_bot()
        self.info = {"slug": self.bot.PROFILE["slug"], "installation": 5}
        self.launch = self.enterContext(patch.object(self.bot, "gh_path", return_value=Path("fixture-gh")))
        self.proc = self.enterContext(patch.object(subprocess, "run"))
        self.proc.side_effect = self.fake_cli
        self.viewer = self.bot.BOT_LOGIN
        self.calls = []
        self.enterContext(
            patch.dict(os.environ, GH_TOKEN="ambient", GITHUB_TOKEN="ambient", GH_DEBUG="api")
        )

    def load_bot(self, **settings):
        """
        Load a launcher for the test profile. A value of None removes that setting.
        """
        path = self.home / ".vtilities/GitHubBot.json"
        data = {**json.loads(path.read_bytes()), **settings}
        path.write_text(json.dumps({k: v for k, v in data.items() if v is not None}))
        with (
            patch.object(Path, "home", return_value=self.home),
            patch.dict(sys.modules, {"profile_config": self.settings}),
            patch.object(sys, "path", list(sys.path)),
        ):
            return load("bot")

    def client_files(self):
        for folder in (".claude", ".codex"):
            (self.home / folder).mkdir()
        (self.home / ".claude.json").write_text("{}")
        (self.home / ".claude/settings.json").write_text("{}")
        (self.home / ".codex/config.toml").write_text("")
        return self.home / ".claude/CLAUDE.md", self.home / ".codex/AGENTS.md"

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

    def test_auth_status_checks_the_bot_without_forwarding_auth(self):
        info = {**self.info, "app": 1, "fingerprint": "fp"}
        self.bot.RECORD.parent.mkdir(parents=True, exist_ok=True)
        self.bot.RECORD.write_text(json.dumps(info))
        for flags in (
            [],
            ["--active"],
            ["--hostname", "github.com"],
            ["--active", "--hostname", "github.com"],
            ["--hostname", "github.com", "--active"],
        ):
            self.calls.clear()
            with (
                self.subTest(flags=flags),
                patch.object(sys, "argv", ["bot.py", "gh", "auth", "status", *flags]),
                patch.object(self.bot, "secret", return_value=b"dummy"),
                patch.object(self.bot, "fingerprint", return_value="fp"),
                patch.object(self.bot, "installation_token", return_value=nullcontext("mock-app")) as mint,
                redirect_stdout(io.StringIO()) as output,
            ):
                with self.assertRaises(SystemExit) as result:
                    self.bot.main()
                self.assertEqual(result.exception.code, 0)
                self.assertEqual(output.getvalue(), self.bot.BOT_LOGIN + "\n")
                mint.assert_called_once_with(info, 5, b"dummy", merge_repo=None)
                [(command, env)] = self.calls
                self.assertIn(".data.viewer.login", command)
                self.assertEqual(env["GH_TOKEN"], "mock-app")

    def test_auth_status_rejects_a_wrong_login_and_a_failed_query(self):
        for code, login in ((0, self.bot.PERSONAL), (1, self.bot.BOT_LOGIN)):
            self.proc.reset_mock()
            self.proc.side_effect = None
            self.proc.return_value = subprocess.CompletedProcess([], code, login.encode())
            with (
                self.subTest(code=code),
                patch.object(self.bot, "installation_token", return_value=nullcontext("mock-app")),
                redirect_stdout(io.StringIO()) as output,
            ):
                with self.assertRaisesRegex(RuntimeError, "could not confirm"):
                    self.bot.run_gh(self.info, b"dummy", ["auth", "status"])
                self.proc.assert_called_once()
                self.assertEqual(output.getvalue(), "")

    def test_auth_status_does_not_enable_other_auth_commands_or_flags(self):
        with patch.object(self.bot, "installation_token") as mint:
            for tail in (
                ["token"],
                ["login"],
                ["logout"],
                ["switch"],
                ["refresh"],
                ["setup-git"],
                ["status", "--show-token"],
                ["status", "-t"],
                ["status", "--json", "hosts"],
                ["status", "--hostname", "example.org"],
                ["status", "--active", "--hostname=github.com"],
                ["status", "-h", "github.com"],
                ["status", "-a"],
                ["status", "--active", "--active"],
                ["status", "--active", "--hostname", "github.com", "--show-token"],
            ):
                with self.subTest(tail=tail), self.assertRaises(RuntimeError):
                    self.bot.run_gh(self.info, b"dummy", ["auth", *tail])
            mint.assert_not_called()
        self.proc.assert_not_called()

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
            ["--as", owner, "auth", "status"],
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

    def external_api(self):
        self.info["app"] = 17
        self.bot.PROFILE["external_repos"] = ["Other/Tool"]
        installation = {
            "id": 42,
            "app_id": self.info["app"],
            "app_slug": self.info["slug"],
            "account": {"login": "Other"},
            "suspended_at": None,
        }
        issued = {
            "token": "mock-external",
            "permissions": {
                "contents": "read",
                "issues": "write",
                "pull_requests": "write",
                "checks": "read",
                "actions": "read",
                "statuses": "read",
                "metadata": "read",
            },
            "repositories": [{"full_name": "Other/Tool"}],
        }
        self.enterContext(patch.object(self.bot, "signed", return_value="mock"))
        api = self.enterContext(patch.object(self.bot, "github"))
        api.side_effect = [installation, issued, None]
        return api, installation, issued

    def test_cli_selects_the_installation_and_limits_the_token_to_one_repository(self):
        api, installation, issued = self.external_api()
        for args in (
            ["pr", "create", "--head", "topic", "--repo", "OTHER/tool"],
            ["issue", "list", "--repo=other/tool"],
            ["pr", "-R", "other/tool", "list"],
            ["pr", "list", "-Rother/tool"],
            ["issue", "list", "-R=other/tool"],
            ["api", "repos/other/tool"],
            ["api", "/repos/other/tool/pulls?state=open"],
            ["api", "-X", "GET", "repos/other/tool"],
            ["api", "-iX", "GET", "repos/other/tool"],
            ["api", "--paginate", "repos/other/tool/issues"],
            ["pr", "comment", "1", "--body", "--", "--repo", "other/tool"],
            ["pr", "comment", "1", "-b", "-Release status", "--repo", "other/tool"],
            ["pr", "create", "--draft", "--repo", "other/tool", "--head", "topic"],
        ):
            with self.subTest(args=args):
                api.reset_mock()
                api.side_effect = [installation, issued, None]
                self.assertEqual(self.bot.run_gh(self.info, b"dummy", args), 7)
                lookup, mint, revoke = api.call_args_list
                self.assertEqual(lookup.args[0], "/repos/other/tool/installation")
                self.assertEqual(mint.args[0], "/app/installations/42/access_tokens")
                payload = mint.kwargs["payload"]
                self.assertEqual(payload["repositories"], ["tool"])
                self.assertEqual(payload["permissions"]["contents"], "read")
                self.assertEqual(payload["permissions"]["pull_requests"], "write")
                self.assertEqual(self.calls[-1][1]["GH_TOKEN"], issued["token"])
                self.assertEqual(self.calls[-1][0][1:], args)
                self.assertEqual(revoke.args, ("/installation/token", issued["token"]))
                self.assertTrue(revoke.kwargs["revoke"])
                self.assertEqual(self.info["installation"], 5)

    def test_external_owner_pattern_still_scopes_the_token_to_one_repository(self):
        api, _, _ = self.external_api()
        self.bot.PROFILE["external_repos"] = ["other/*"]
        self.settings.validate(self.bot.PROFILE)
        self.bot.run_gh(self.info, b"dummy", ["issue", "list", "-R", "other/tool"])
        self.assertEqual(api.call_args_list[1].kwargs["payload"]["repositories"], ["tool"])

    def test_untrusted_or_ambiguous_targets_stop_before_lookup(self):
        api, _, _ = self.external_api()
        for args in (
            ["pr", "list", "--repo", "other/toolbox"],
            ["api", "repos/other-team/tool/issues"],
            ["pr", "list", "-R", "other/tool", "--repo=other/tool"],
            ["issue", "list", "--repo", "other/tool", "-R", "example-owner/tool"],
            ["pr", "list", "--unknown", "--repo=other/tool"],
            ["issue", "create", "-l", "--body", "--repo", "other/tool"],
        ):
            with self.subTest(args=args), self.assertRaises(RuntimeError):
                self.bot.run_gh(self.info, b"dummy", args)
        api.assert_not_called()
        self.assertFalse(self.calls)

    def test_legacy_and_owner_commands_keep_the_default_installation(self):
        with (
            patch.object(self.bot, "PERSONAL", "Example-Owner"),
            patch.object(self.bot, "installation_token", return_value=nullcontext("mock-app")) as mint,
        ):
            for repos, args in (
                (None, ["pr", "list", "--repo", "other/tool"]),
                ([], ["pr", "list", "--repo", "other/tool"]),
                (["other/tool"], ["pr", "list", "--repo", "Example-Owner/tool"]),
                (["other/tool"], ["pr", "list", "--", "--repo", "other/tool"]),
                (["other/tool"], ["issue", "create", "--body", "Try --repo other/tool"]),
                (["other/tool"], ["pr", "comment", "1", "--body", "--repo=other/tool"]),
                (["other/tool"], ["issue", "create", "--title", "-Rother/tool"]),
                (["other/tool"], ["pr", "edit", "1", "--body-file", "--repo=other/tool"]),
            ):
                with self.subTest(repos=repos, args=args):
                    if repos is None:
                        self.bot.PROFILE.pop("external_repos", None)
                    else:
                        self.bot.PROFILE["external_repos"] = repos
                    self.bot.run_gh(self.info, b"dummy", args)
                    self.assertEqual(mint.call_args.args[1], self.info["installation"])
                    self.assertEqual(self.calls[-1][1]["GH_TOKEN"], "mock-app")

    def test_api_option_values_cannot_select_an_installation(self):
        for flag in ("--jq", "-F", "-f", "-p", "-t", "--cache", "--input"):
            with self.subTest(flag=flag):
                args = ["api", flag, "repos/other/tool", "repos/example-owner/tool"]
                self.assertEqual(self.bot.explicit_repository(args), "example-owner/tool")

    def test_owner_policy_ignores_case(self):
        profile = self.bot.PROFILE | {"owner": "Example-Owner", "merge_repos": ["example-owner/tool"]}
        self.settings.validate(profile)
        with self.assertRaises(ValueError):
            self.settings.validate(profile | {"external_repos": ["example-owner/tool"]})

    def test_external_access_never_grants_a_merge_or_release(self):
        api, _, _ = self.external_api()
        merge, release = Mock(), Mock()
        merge.target_repo.return_value = "other/tool"
        release.parse.return_value.repo = "other/tool"
        with patch.dict(sys.modules, {"merge_gate": merge, "release_gate": release}):
            for command in (["pr", "merge", "3"], ["release", "create", "v1.0.0"]):
                args = ["--mode", "full", *command, "--repo", "other/tool"]
                with self.subTest(command=command), self.assertRaises(RuntimeError):
                    self.bot.run_gh(self.info, b"dummy", args)
        api.assert_not_called()
        merge.merge.assert_not_called()
        release.publish.assert_not_called()

    def test_external_pattern_requires_a_concrete_repository(self):
        api, _, _ = self.external_api()
        self.bot.PROFILE["external_repos"] = ["other/*"]
        for target in ("other/..", "other/.", "other/*", "other/tool/extra"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.bot.run_gh(self.info, b"dummy", ["pr", "list", "--repo", target])
            self.run_mcp(["--repo", target], windows=True, error=ValueError)
        for path in ("repos/other/../installation", "repos/other/*"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.bot.run_gh(self.info, b"dummy", ["api", path])
        api.assert_not_called()
        self.assertFalse(self.calls)

    def test_unavailable_or_mismatched_installation_never_uses_the_owner(self):
        api, installation, _ = self.external_api()
        for change in (
            {"id": 0},
            {"id": True},
            {"id": self.info["installation"]},
            {"account": {"login": "another"}},
            {"app_id": 99},
            {"app_slug": "another-app"},
            {"suspended_at": "2026-01-01T00:00:00Z"},
            None,
        ):
            with self.subTest(change=change):
                api.reset_mock()
                api.side_effect = [RuntimeError("No installation") if change is None else installation | change]
                with self.assertRaises(RuntimeError):
                    self.bot.run_gh(self.info, b"dummy", ["pr", "list", "--repo", "other/tool"])
                api.assert_called_once()
                self.assertEqual(api.call_args.args[0], "/repos/other/tool/installation")
                self.assertFalse(self.calls)

    def test_external_token_with_excess_access_is_revoked_before_cli_use(self):
        api, installation, issued = self.external_api()
        for token in (
            {key: value for key, value in issued.items() if key != "repositories"},
            issued | {"repositories": [{"full_name": "another/tool"}]},
            issued | {"repositories": [*issued["repositories"], {"full_name": "other/extra"}]},
            issued | {"permissions": {"contents": "read"}},
            issued | {"permissions": issued["permissions"] | {"contents": "write"}},
            issued | {"permissions": issued["permissions"] | {"pull_requests": "read"}},
            issued | {"permissions": issued["permissions"] | {"administration": "write"}},
        ):
            with self.subTest(token=token):
                api.side_effect = [installation, token, None]
                with self.assertRaises(RuntimeError):
                    self.bot.run_gh(self.info, b"dummy", ["pr", "list", "--repo", "other/tool"])
                api.assert_called_with("/installation/token", issued["token"], revoke=True)
                self.assertFalse(self.calls)

    def run_mcp(self, args, *, windows, error=SystemExit, on_start=None):
        self.bot.RECORD.parent.mkdir(parents=True, exist_ok=True)
        self.bot.RECORD.write_text(json.dumps(self.info))
        with (
            patch.object(sys, "argv", ["bot.py", "serve", *args]),
            patch.object(self.bot, "WIN", windows),
            patch.object(self.bot, "secret", return_value=b"dummy"),
            patch.object(self.bot, "fingerprint", return_value="fp"),
            patch.object(self.bot, "verify_server"),
            patch.object(os, "chdir"),
            patch.object(os, "execve") as replace,
            patch.object(subprocess, "call", return_value=7, side_effect=on_start) as serve,
            self.assertRaises(error) as result,
        ):
            self.bot.main()
        replace.assert_not_called()
        if error is not SystemExit:
            serve.assert_not_called()
            return None
        self.assertEqual(result.exception.code, 7)
        serve.assert_called_once()
        return serve.call_args.kwargs["env"]

    def test_default_mcp_keeps_the_owner_installation(self):
        api, _, _ = self.external_api()
        env = self.run_mcp([], windows=True)
        api.assert_not_called()
        self.assertEqual(env["GITHUB_APP_INSTALLATION_ID"], str(self.info["installation"]))
        self.assertNotIn("GITHUB_PERSONAL_ACCESS_TOKEN", env)

    def test_external_mcp_gets_only_the_scoped_token_and_revokes_it_on_exit(self):
        api, _, issued = self.external_api()

        def start(*args, **kwargs):
            self.assertEqual(api.call_count, 2)
            self.assertEqual(api.call_args.args[0], "/app/installations/42/access_tokens")
            return 7

        env = self.run_mcp(["--repo", "other/tool"], windows=False, on_start=start)
        self.assertEqual(env["GITHUB_PERSONAL_ACCESS_TOKEN"], issued["token"])
        self.assertFalse(any(key.startswith("GITHUB_APP_") for key in env))
        self.assertEqual(api.call_args_list[1].kwargs["payload"]["repositories"], ["tool"])
        api.assert_called_with("/installation/token", issued["token"], revoke=True)

    def test_external_mcp_rejects_untrusted_or_duplicate_targets(self):
        api, _, _ = self.external_api()
        for args in (
            ["--repo", "example-owner/tool"],
            ["--repo", "other/unknown"],
            ["--repo", "other/tool", "--repo", "other/tool"],
        ):
            with self.subTest(args=args):
                self.run_mcp(args, windows=True, error=RuntimeError)
        api.assert_not_called()

    def test_reject_unsafe_host_and_path_values(self):
        for key, value in (
            ("owner", "foo;echo"),
            ("install_dir", "../repo"),
            ("install_dir", "/etc"),
            ("merge_repos", ["user/*"]),
            ("external_repos", "other/tool"),
            ("external_repos", {"other/tool": True}),
            ("external_repos", ["example-owner/tool"]),
            ("external_repos", ["other/tool*"]),
            ("external_repos", ["other/."]),
            ("external_repos", ["other/.."]),
            ("external_repos", ["*/tool"]),
            ("bot_id", True),
            ("default_identity", "personal"),
            ("default_identity", ["owner"]),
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
                {"merge_repo": repo, "external_repo": "other/tool"},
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

    def test_configure_removes_only_managed_servers_and_is_repeatable(self):
        self.client_files()
        cfg = self.home / ".codex/config.toml"
        client = self.home / ".claude.json"
        cfg.write_text('[mcp_servers.other]\ncommand = "keep"\n')
        spec, add, edits = self.bot.changes()
        self.assertTrue(add)
        for path, data, original in edits:
            self.bot.atomic(path, data, original)
        client.write_text(json.dumps({"mcpServers": {"github": spec, "other": {}}, "x": 1}))
        self.launch.return_value = Path(__file__)
        self.bot.configure()
        self.bot.configure()
        self.assertEqual(json.loads(client.read_bytes()), {"mcpServers": {"other": {}}, "x": 1})
        self.assertEqual(self.bot.tomllib.loads(cfg.read_text())["mcp_servers"], {"other": {"command": "keep"}})
        self.proc.assert_not_called()

    def test_cli_present_rejects_mcp_before_reading_credentials(self):
        self.launch.return_value = Path(__file__)
        self.bot.RECORD.parent.mkdir(parents=True, exist_ok=True)
        self.bot.RECORD.write_text("{}")
        with patch.object(sys, "argv", ["bot.py", "serve"]), patch.object(self.bot, "secret") as secret:
            self.assertRaisesRegex(RuntimeError, "CLI is installed", self.bot.main)
            secret.assert_not_called()

    def test_only_absent_cli_selects_mcp(self):
        info = dict(self.info, repo="tool")
        with patch.object(self.bot, "probe") as probe, patch.object(self.bot, "run_gh") as cli:
            self.bot.check_access(info, b"dummy")
            probe.assert_called_once()
            cli.assert_not_called()
            probe.reset_mock()
            self.launch.return_value = Path(__file__)
            cli.return_value = 0
            self.bot.check_access(info, b"dummy")
            self.assertEqual(cli.call_args.args[2][0], "api")
            cli.return_value = 1
            self.assertRaises(RuntimeError, self.bot.check_access, info, b"dummy")
            cli.side_effect = PermissionError
            self.assertRaises(PermissionError, self.bot.check_access, info, b"dummy")
            self.launch.side_effect = RuntimeError("integrity")
            self.assertRaises(RuntimeError, self.bot.check_access, info, b"dummy")
            probe.assert_not_called()

    def test_custom_mcp_configuration_stays_intact(self):
        self.client_files()
        self.launch.return_value = Path(__file__)
        cfg = self.home / ".codex/config.toml"
        cfg.write_text('[mcp_servers.github]\ncommand = "custom"\n')
        self.assertRaisesRegex(RuntimeError, "different Codex", self.bot.configure)
        self.assertIn("custom", cfg.read_text())

    def test_instruction_upgrade_preserves_other_text(self):
        claude, codex = self.client_files()
        for path, rule in ((claude, self.bot.PREVIOUS_RULE), (codex, self.bot.BASE_RULE)):
            path.write_bytes(("keep\n" + rule + "end\n").replace("\n", "\r\n").encode())
        for path, data, original in self.bot.changes()[2]:
            if path.suffix == ".md":
                self.assertEqual(data, ("keep\n" + self.bot.POINTER + "end\n").replace("\n", "\r\n").encode())
            self.bot.atomic(path, data, original)
        self.assertFalse(self.bot.changes()[2])

    def test_instructions_follow_the_profile_without_rewriting_clients_or_loading_keys(self):
        claude, codex = self.client_files()
        owner = self.load_bot(default_identity="owner")
        unset = self.load_bot(default_identity=None)
        claude.write_bytes(("keep\r\n" + owner.OWNER_RULE.replace("\n", "\r\n") + "end\r\n").encode())
        codex.write_bytes(unset.BOT_RULE.encode())
        for launcher in (owner, unset, owner):
            for path, data, before in launcher.changes()[2]:
                launcher.atomic(path, data, before)
            self.assertFalse(launcher.changes()[2])
            self.assertEqual(claude.read_bytes(), ("keep\n" + owner.POINTER + "end\n").replace("\n", "\r\n").encode())
            self.assertEqual(codex.read_bytes(), owner.POINTER.encode())
            self.assertIn('bot.py" instructions', launcher.POINTER)
            output = io.StringIO()
            with patch.object(sys, "argv", ["bot.py", "instructions"]), redirect_stdout(output):
                launcher.main()
            expected = owner.OWNER_RULE if launcher is owner else unset.BOT_RULE
            self.assertEqual(output.getvalue().strip(), expected.strip())

    def test_rules_that_setup_did_not_write_stop_both_defaults(self):
        claude, codex = self.client_files()
        owner = self.load_bot(default_identity="owner")
        for launcher in (self.bot, owner):
            codex.write_text(launcher.RULE)
            for text in (
                "## GitHub bot\ncustom text\n",
                "## GitHub identity\ncustom text\n",
                owner.BOT_RULE + owner.OWNER_RULE,
                launcher.RULE + launcher.RULE,
                launcher.POINTER + launcher.POINTER,
                launcher.POINTER + launcher.RULE,
                launcher.POINTER.replace("Stop and report any failure.", "Retry."),
                launcher.RULE + "\n## GitHub identity\nmy own rules\n",
                launcher.RULE.replace("Never repeat an uncertain write.", "Retry once."),
            ):
                claude.write_text(text)
                with self.subTest(text=text[:40]):
                    self.assertRaisesRegex(RuntimeError, "instructions changed", launcher.changes)

    def test_generated_rules_keep_the_text_that_hosts_already_store(self):
        # Hosts store this text. For new wording, keep the old text in MANAGED, then update the digest.
        for rule, digest in (
            (self.bot.OLD_BOT_RULE, "fdff378d88762bfac8a37e1301261bbee0adbfa819f4fe7b210c8bf007559651"),
            (self.bot.OLD_OWNER_RULE, "ad233214dddea1f635d2d326f00d3b2639a585ca1b0c90fb4681a36d57c37382"),
        ):
            self.assertEqual(hashlib.sha256(rule.encode()).hexdigest(), digest)

    def test_status_reports_the_default_identity_of_this_host(self):
        for default, expected in (("bot", "example-agent[bot]"), ("owner", "example-owner")):
            launcher = self.load_bot(default_identity=default)
            launcher.RECORD.parent.mkdir(parents=True, exist_ok=True)
            launcher.RECORD.write_text(json.dumps({"slug": "example-agent", "app": 1, "fingerprint": "fp"}))
            output = io.StringIO()
            with (
                patch.object(sys, "argv", ["bot.py", "status"]),
                patch.object(launcher, "secret", return_value=b"dummy"),
                patch.object(launcher, "fingerprint", return_value="fp"),
                patch.object(launcher, "probe"),
                patch.object(launcher, "check_access"),
                patch.object(launcher, "changes", return_value=({}, False, [])),
                redirect_stdout(output),
            ):
                launcher.main()
            self.assertIn("Default identity in instructions: " + expected, output.getvalue())
