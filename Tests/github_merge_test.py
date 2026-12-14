import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from Sources.GitHubBot import merge_gate


SHA = "abcdef01" * 5
ARGS = ["pr", "merge", "8", "--repo", "Example/Tool", "--squash", "--match-head-commit", SHA]


def page(*nodes, cursor=None):
    return {"nodes": list(nodes), "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor}}


def ready(**changes):
    return {
        "number": 8,
        "state": "OPEN",
        "isDraft": False,
        "headRefOid": SHA,
        "mergeStateStatus": "CLEAN",
        "mergeable": "MERGEABLE",
        "isInMergeQueue": False,
        "autoMergeRequest": None,
        "reviewDecision": None,
        "statusCheckRollup": {
            "state": "SUCCESS",
            "contexts": page(
                {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"},
                {"__typename": "StatusContext", "state": "SUCCESS"},
            ),
        },
        "latestOpinionatedReviews": page(),
        "reviewThreads": page(),
        **changes,
    }


def response(pr, **extra):
    return {"data": {"repository": {"nameWithOwner": "Example/Tool", "pullRequest": pr}}, **extra}


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.env = {"GH_TOKEN": "fixture"}
        self.requests = []
        self.responses = []
        mock = patch.object(merge_gate.subprocess, "run", self.run_cli)
        mock.start()
        self.addCleanup(mock.stop)

    def run_cli(self, command, **options):
        self.assertEqual(options["env"], self.env)
        self.assertEqual(command[:5], ["gh", "api", "--hostname", "github.com", "--method"])
        self.assertEqual(command[7:], ["--input", "-"])
        self.assertTrue(options["check"])
        self.requests.append((command[5], command[6], json.loads(options["input"])))
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(result).encode())

    def test_only_one_sha_locked_squash_after_success(self):
        self.responses = [response(ready()), {"merged": True, "sha": "1" * 40}]
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            body = Path(folder) / "message with spaces.txt"
            body.write_text("Test message Ω", encoding="utf-8-sig")
            args = [*ARGS, "--subject", "Example", "--body-file", str(body)]
            self.assertEqual(merge_gate.target_repo(args), "example/tool")
            self.assertEqual(merge_gate.merge("gh", self.env, args), 0)
        preflight, merge = self.requests
        self.assertEqual(preflight[:2], ("POST", "graphql"))
        self.assertEqual(preflight[2]["variables"], {"owner": "example", "name": "tool", "number": 8})
        self.assertEqual(
            merge,
            (
                "PUT",
                "repos/example/tool/pulls/8/merge",
                {
                    "sha": SHA,
                    "merge_method": "squash",
                    "commit_title": "Example",
                    "commit_message": "Test message Ω",
                },
            ),
        )

    def test_unsafe_options_fail_before_authentication(self):
        for args in (
            ["pr", "merge", "8"],
            [*ARGS, "--admin"],
            [*ARGS, "--auto"],
            [*ARGS, "--squash"],
            [*ARGS, "-R", "other/repo"],
            [*ARGS, "--repo=other/repo"],
            [*ARGS, "--merge"],
            [*ARGS, "--match-head-commit", SHA],
            [*ARGS[:-1], SHA[:7]],
            [*ARGS[:4], "../tool", *ARGS[5:]],
            [*ARGS[:4], "x/..", *ARGS[5:]],
            [*ARGS[:4], "example/tool?query", *ARGS[5:]],
            ["pr", "merge", "0", *ARGS[3:]],
            ["pr", "merge", "8", "--repo", "example/tool", "--squash", "--match-head", SHA],
        ):
            with self.subTest(args=args), self.assertRaises(RuntimeError):
                merge_gate.target_repo(args)
        with self.assertRaises(RuntimeError):
            merge_gate.merge("gh", {}, ARGS)
        self.assertFalse(self.requests)

    def test_missing_data_or_failed_conditions_prevent_the_write(self):
        for values in (
            {"headRefOid": "0" * 40},
            {"number": 7},
            {"state": "CLOSED"},
            {"isDraft": True},
            {"mergeable": "CONFLICTING"},
            {"mergeStateStatus": "BEHIND"},
            {"mergeStateStatus": "BLOCKED"},
            {"isInMergeQueue": True},
            {"autoMergeRequest": {"enabledAt": "now"}},
            {"reviewDecision": "CHANGES_REQUESTED"},
            {"reviewDecision": "REVIEW_REQUIRED"},
            {"latestOpinionatedReviews": page({"state": "CHANGES_REQUESTED"})},
            {"latestOpinionatedReviews": page({"state": None})},
            {"reviewThreads": page({"isResolved": False})},
            {"statusCheckRollup": None},
            {"statusCheckRollup": {"state": "PENDING"}},
            {"statusCheckRollup": {"state": "SUCCESS", "contexts": page()}},
            {
                "statusCheckRollup": {
                    "state": "SUCCESS",
                    "contexts": page(
                        {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SKIPPED"}
                    ),
                }
            },
            {
                "statusCheckRollup": {
                    "state": "SUCCESS",
                    "contexts": page({"__typename": "StatusContext", "state": "FAILURE"}),
                }
            },
            {
                "statusCheckRollup": {
                    "state": "SUCCESS",
                    "contexts": page(
                        {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "CANCELLED"}
                    ),
                }
            },
        ):
            with self.subTest(values=values), self.assertRaises(RuntimeError):
                self.responses = [response(ready(**values))]
                merge_gate.merge("gh", self.env, ARGS)
        for bad in (response(None), response(ready(), errors=[{"message": "partial"}]), {}):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                self.responses = [bad]
                merge_gate.merge("gh", self.env, ARGS)
        self.assertTrue(all(method == "POST" for method, _, _ in self.requests))

    def test_reviews_on_later_pages_can_block_a_merge(self):
        first = ready(latestOpinionatedReviews=page({"state": "APPROVED"}, cursor="next"))
        for last in (ready(latestOpinionatedReviews=page({"state": "CHANGES_REQUESTED"})), first):
            with self.subTest(last=last), self.assertRaises(RuntimeError):
                self.responses = [response(first), response(last)]
                merge_gate.merge("gh", self.env, ARGS)
            self.assertEqual(self.requests[-1][2]["variables"]["reviews"], "next")
        self.assertTrue(all(method == "POST" for method, _, _ in self.requests))

    def test_later_pages_of_checks_and_threads_block_merges(self):
        good = {"__typename": "StatusContext", "state": "SUCCESS"}
        bad = {"__typename": "StatusContext", "state": "FAILURE"}
        for field, first, last in (
            (
                "checks",
                ready(statusCheckRollup={"state": "SUCCESS", "contexts": page(good, cursor="c")}),
                ready(statusCheckRollup={"state": "SUCCESS", "contexts": page(bad)}),
            ),
            (
                "threads",
                ready(reviewThreads=page({"isResolved": True}, cursor="c")),
                ready(reviewThreads=page({"isResolved": False})),
            ),
        ):
            self.responses = [response(first), response(last)]
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                merge_gate.merge("gh", self.env, ARGS)
            self.assertEqual(self.requests[-1][2]["variables"][field], "c")
        self.assertTrue(all(method == "POST" for method, _, _ in self.requests))

    def test_lost_reply_and_server_rejection_never_retry_the_merge(self):
        for result in (
            subprocess.TimeoutExpired("gh", 60),
            subprocess.CalledProcessError(1, "gh"),
            {"merged": False, "sha": "1" * 40},
            {"merged": True},
        ):
            with self.subTest(result=result), self.assertRaisesRegex(RuntimeError, "did not confirm"):
                self.requests.clear()
                self.responses = [response(ready()), result]
                merge_gate.merge("gh", self.env, ARGS)
            self.assertEqual([r[0] for r in self.requests], ["POST", "PUT"])
