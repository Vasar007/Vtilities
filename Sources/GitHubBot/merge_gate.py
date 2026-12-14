"""Squash one approved pull request with a repository-scoped GitHub App token."""

import argparse
import json
import re
import subprocess
from pathlib import Path


_QUERY = """
query MergeState($owner: String!, $name: String!, $number: Int!,
                 $checks: String, $reviews: String, $threads: String) {
  repository(owner: $owner, name: $name) {
    nameWithOwner
    pullRequest(number: $number) {
      number state isDraft headRefOid mergeStateStatus mergeable
      isInMergeQueue autoMergeRequest { enabledAt } reviewDecision
      statusCheckRollup {
        state
        contexts(first: 100, after: $checks) {
          nodes {
            __typename
            ... on CheckRun { status conclusion }
            ... on StatusContext { state }
          }
          pageInfo { hasNextPage endCursor }
        }
      }
      latestOpinionatedReviews(first: 100, after: $reviews) {
        nodes { state }
        pageInfo { hasNextPage endCursor }
      }
      reviewThreads(first: 100, after: $threads) {
        nodes { isResolved }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
"""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise RuntimeError(
            "Use pr merge NUMBER --repo OWNER/REPO --squash --match-head-commit SHA. "
            "Only --subject and --body-file are optional."
        )


def _parse(args):
    parser = _Parser(add_help=False, allow_abbrev=False)
    if args[:2] != ["pr", "merge"]:
        parser.error("Expected pr merge.")
    parser.add_argument("number")
    parser.add_argument("--squash", action="count", required=True)
    parser.add_argument("--repo", "-R", action="append", required=True)
    parser.add_argument("--match-head-commit", action="append", required=True)
    parser.add_argument("--subject", action="append", default=[])
    parser.add_argument("--body-file", action="append", default=[])
    options = parser.parse_args(args[2:])
    if options.squash != 1 or any(
        len(v) > 1 for v in (options.repo, options.match_head_commit, options.subject, options.body_file)
    ):
        parser.error("Duplicate option.")
    if not re.fullmatch(r"[1-9][0-9]{0,9}", options.number) or int(options.number) > 2**31 - 1:
        parser.error("Expected a positive pull request number.")
    repo = options.repo[0]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", repo) or repo.endswith(("/.", "/..")):
        parser.error("Expected OWNER/REPO.")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", options.match_head_commit[0]):
        parser.error("Expected a full head SHA.")
    return options


def target_repo(args):
    """Validate the entire command before the launcher requests a write token."""
    return _parse(args).repo[0].lower()


def _api(binary, env, endpoint, payload, method):
    command = [str(binary), "api", "--hostname", "github.com", "--method", method, endpoint, "--input", "-"]
    try:
        result = subprocess.run(
            command,
            env=env,
            input=json.dumps(payload).encode(),
            capture_output=True,
            timeout=60,
            check=True,
        )
        data = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        if method == "PUT":
            raise RuntimeError(
                "GitHub did not confirm the merge. Check the PR before another attempt."
            ) from error
        raise RuntimeError("Could not read the merge conditions from GitHub.") from error
    if not isinstance(data, dict) or data.get("errors"):
        raise RuntimeError("GitHub returned an incomplete response. Check the pull request.")
    return data


def _passed(check):
    if check["__typename"] == "StatusContext":
        return check["state"] == "SUCCESS"
    return (
        check["__typename"] == "CheckRun"
        and check["status"] == "COMPLETED"
        and check["conclusion"] in ("SUCCESS", "NEUTRAL", "SKIPPED")
    )


def _preflight(binary, env, repo, number, sha):
    owner, name = repo.split("/")
    variables = {"owner": owner, "name": name, "number": number}
    seen = set()
    success = False
    while True:
        result = _api(binary, env, "graphql", {"query": _QUERY, "variables": variables}, "POST")
        repository = result["data"]["repository"]
        pr = repository["pullRequest"]
        if repository["nameWithOwner"].lower() != repo or pr["number"] != number or pr["headRefOid"] != sha:
            raise RuntimeError("The repository, pull request or head SHA changed.")
        if pr["state"] != "OPEN" or pr["isDraft"] is not False:
            raise RuntimeError("The pull request must be open and ready for review.")
        if pr["isInMergeQueue"] is not False or pr["autoMergeRequest"] is not None:
            raise RuntimeError("A merge queue or automatic merge already controls the pull request.")
        if pr["mergeStateStatus"] != "CLEAN" or pr["mergeable"] != "MERGEABLE":
            raise RuntimeError("GitHub did not report a clean, mergeable pull request.")
        checks = pr["statusCheckRollup"]
        if not checks or checks["state"] != "SUCCESS":
            raise RuntimeError("The head commit needs successful checks.")
        contexts = checks["contexts"]
        if not contexts["nodes"] or not all(_passed(node) for node in contexts["nodes"]):
            raise RuntimeError("A check failed, is missing or is still running.")
        success |= any(c.get("conclusion", c.get("state")) == "SUCCESS" for c in contexts["nodes"])
        reviews = pr["latestOpinionatedReviews"]
        if pr["reviewDecision"] not in (None, "APPROVED") or any(
            node["state"] not in ("APPROVED", "DISMISSED") for node in reviews["nodes"]
        ):
            raise RuntimeError("A review blocks the merge.")
        threads = pr["reviewThreads"]
        if any(node["isResolved"] is not True for node in threads["nodes"]):
            raise RuntimeError("A review thread is still open.")
        more = False
        for field, page in (("checks", contexts), ("reviews", reviews), ("threads", threads)):
            info = page["pageInfo"]
            if info["hasNextPage"] is False:
                continue
            cursor = info["endCursor"]
            if info["hasNextPage"] is not True or not cursor or (field, cursor) in seen:
                raise RuntimeError("GitHub did not return a valid next page.")
            seen.add((field, cursor))
            variables[field] = cursor
            more = True
        if not more:
            if not success:
                raise RuntimeError("At least one check must succeed.")
            return


def merge(binary, env, args):
    """The launcher must verify full mode, repository access and the app identity first."""
    options = _parse(args)
    if not env.get("GH_TOKEN", "").strip():
        raise RuntimeError("The merge requires a GitHub App token.")
    repo = options.repo[0].lower()
    number = int(options.number)
    sha = options.match_head_commit[0].lower()
    payload = {"merge_method": "squash", "sha": sha}
    if options.subject:
        payload["commit_title"] = options.subject[0]
    if options.body_file:
        path = Path(options.body_file[0])
        if not path.is_file() or path.is_symlink():
            raise RuntimeError("Use a regular file for the commit message.")
        payload["commit_message"] = path.read_text(encoding="utf-8-sig")
    try:
        _preflight(binary, env, repo, number, sha)
    except (KeyError, TypeError, AttributeError) as error:
        raise RuntimeError("GitHub returned incomplete merge conditions.") from error
    result = _api(binary, env, f"repos/{repo}/pulls/{number}/merge", payload, "PUT")
    commit = result.get("sha")
    if (
        result.get("merged") is not True
        or not isinstance(commit, str)
        or not re.fullmatch("[0-9a-f]{40}", commit)
    ):
        raise RuntimeError("GitHub did not confirm the merge. Check branch rules and app permissions.")
    print(f"GitHub merged {repo}#{number} at {commit}.")
    return 0
