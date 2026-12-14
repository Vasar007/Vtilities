"""Use offline fixtures to test release checks, a lost response and tag verification."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from Sources.GitHubBot import merge_gate, release_gate


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.notes = Path(tmp.name) / "notes.md"
        self.notes.write_text("Test notes\n", encoding="utf-8")
        self.sha = "ff00" * 10
        self.args = [
            "release",
            "create",
            "v1.2.3",
            "--repo",
            "Example/Tool",
            "--target",
            self.sha,
            "--title",
            "A release",
            "--notes-file",
            str(self.notes),
        ]
        self.options = release_gate.parse(self.args)
        self.actor = "sample[bot]"
        self.contexts = {
            "nodes": [{"__typename": "StatusContext", "state": "SUCCESS"}],
            "pageInfo": {"hasNextPage": False},
        }
        self.commit = {
            "oid": self.sha,
            "checkSuites": {
                "nodes": [
                    {"app": {"slug": "github-actions"}, "status": "COMPLETED", "conclusion": "SUCCESS"}
                ],
                "pageInfo": {"hasNextPage": False},
            },
            "statusCheckRollup": {"state": "SUCCESS", "contexts": self.contexts},
        }
        self.repo = {
            "nameWithOwner": "Example/Tool",
            "ref": None,
            "release": None,
            "defaultBranchRef": {"target": self.commit},
        }
        self.status = {"data": {"repository": self.repo}}
        self.published = {
            "id": 3,
            "tag_name": "v1.2.3",
            "name": "A release",
            "body": "Test notes\n",
            "author": {"login": self.actor},
            "prerelease": False,
            "draft": False,
            "html_url": "fixture",
        }
        self.tag = {"ref": "refs/tags/v1.2.3", "object": {"type": "commit", "sha": self.sha}}
        self.request = Mock()

    def publish(self):
        with patch("builtins.print"):
            return release_gate.publish(self.request, merge_gate._passed, self.options, self.actor)

    def test_reserve_tag_and_publish_once(self):
        self.request.side_effect = [self.status, self.tag, {"id": 3}, self.published, self.tag]
        self.assertEqual(self.publish(), 0)
        calls = self.request.call_args_list
        self.assertEqual(
            [x.args[0] for x in calls],
            [
                "/graphql",
                "/repos/example/tool/git/refs",
                "/repos/example/tool/releases",
                "/repos/example/tool/releases/3",
                "/repos/example/tool/git/ref/tags/v1.2.3",
            ],
        )
        self.assertEqual(calls[1].kwargs["payload"], {"ref": "refs/tags/v1.2.3", "sha": self.sha})
        self.assertEqual(calls[2].kwargs["payload"]["target_commitish"], self.sha)
        self.assertEqual(calls[2].kwargs["payload"]["body"], "Test notes\n")

    def test_tag_conflict_prevents_publication(self):
        for result in (
            TimeoutError(),
            RuntimeError("409"),
            dict(self.tag, object={"type": "commit", "sha": "0" * 40}),
        ):
            self.request.reset_mock()
            self.request.side_effect = [self.status, result]
            with self.assertRaisesRegex(RuntimeError, "Do not retry"):
                self.publish()
            self.assertEqual(self.request.call_count, 2)
            self.assertTrue(self.request.call_args.args[0].endswith("/git/refs"))

    def test_preflight_refuses_duplicate_wrong_sha_and_red_ci(self):
        for changed in (
            {"ref": {"target": {"oid": self.sha}}},
            {"release": {"url": "fixture"}},
            {"nameWithOwner": "other/repo"},
            {"defaultBranchRef": {"target": dict(self.commit, oid="0" * 40)}},
            {"defaultBranchRef": {"target": dict(self.commit, statusCheckRollup={"state": "FAILURE"})}},
            {"defaultBranchRef": {"target": dict(self.commit, statusCheckRollup=None)}},
        ):
            with self.subTest(changed=changed), self.assertRaises(RuntimeError):
                self.request.reset_mock()
                self.request.return_value = {"data": {"repository": dict(self.repo, **changed)}}
                self.publish()
            self.assertEqual(self.request.call_count, 1)

    def test_red_check_on_later_page(self):
        self.contexts["pageInfo"] = {"hasNextPage": True, "endCursor": "next"}
        second = {
            "nodes": [{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}],
            "pageInfo": {"hasNextPage": False},
        }
        head = dict(self.commit, statusCheckRollup={"state": "SUCCESS", "contexts": second})
        repo = dict(self.repo, defaultBranchRef={"target": head})
        self.request.side_effect = [self.status, {"data": {"repository": repo}}]
        with self.assertRaises(RuntimeError):
            self.publish()
        self.assertEqual(self.request.call_count, 2)
        self.assertEqual(self.request.call_args.kwargs["payload"]["variables"]["cursor"], "next")

    def test_no_retry_after_lost_reply_or_wrong_tag(self):
        for results in (
            [self.status, self.tag, TimeoutError()],
            [
                self.status,
                self.tag,
                {"id": 3},
                self.published,
                {"object": {"type": "commit", "sha": "0" * 40}},
            ],
        ):
            self.request.reset_mock()
            self.request.side_effect = results
            with self.assertRaisesRegex(RuntimeError, "Do not retry"):
                self.publish()
            self.assertEqual(
                sum(call.args[0].endswith("/releases") for call in self.request.call_args_list), 1
            )

    def test_incomplete_or_absent_actions_suites_and_skipped_checks(self):
        self.request.return_value = self.status
        suites = self.commit["checkSuites"]
        for nodes in ([], [{"app": {"slug": "github-actions"}, "status": "QUEUED", "conclusion": None}]):
            with patch.dict(suites, nodes=nodes), self.assertRaises(RuntimeError):
                self.publish()
        with patch.dict(self.repo, defaultBranchRef=None), self.assertRaises(RuntimeError):
            self.publish()
        with (
            patch.dict(
                self.contexts,
                nodes=[{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SKIPPED"}],
            ),
            self.assertRaises(RuntimeError),
        ):
            self.publish()
        self.assertTrue(all(call.args[0] == "/graphql" for call in self.request.call_args_list))

    def test_no_branch_or_duplicate_target(self):
        for args in (
            self.args + ["--target", self.sha],
            ["main" if x == self.sha else x for x in self.args],
        ):
            with self.assertRaises(RuntimeError):
                release_gate.parse(args)
