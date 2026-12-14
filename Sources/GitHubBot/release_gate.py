"""Publish one release on a tested default-branch commit."""

import argparse
import http.client
import re
from pathlib import Path

_QUERY = """
query ReleaseState($owner: String!, $name: String!, $tag: String!, $ref: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    nameWithOwner
    release(tagName: $tag) { url }
    ref(qualifiedName: $ref) { target { oid } }
    defaultBranchRef {
      target {
        oid
        ... on Commit {
          checkSuites(first: 100) {
            nodes { status conclusion app { slug } }
            pageInfo { hasNextPage }
          }
          statusCheckRollup {
            state
            contexts(first: 100, after: $cursor) {
              nodes {
                __typename
                ... on CheckRun { status conclusion }
                ... on StatusContext { state }
              }
              pageInfo { hasNextPage endCursor }
            }
          }
        }
      }
    }
  }
}
"""


def parse(args):
    parser = argparse.ArgumentParser(prog="gh --mode full release create", allow_abbrev=False)
    if args[:2] != ["release", "create"]:
        raise RuntimeError("Use release create with an explicit target SHA.")
    parser.add_argument("tag")
    parser.add_argument("--repo", "-R", required=True, action="append")
    for option in ("--target", "--title", "--notes-file"):
        parser.add_argument(option, required=True, action="append")
    options = parser.parse_args(args[2:])
    for name in ("repo", "target", "title", "notes_file"):
        values = getattr(options, name)
        if len(values) != 1 or not values[0].strip():
            raise RuntimeError("Provide each release option exactly once.")
        setattr(options, name, values[0])
    options.repo = options.repo.casefold()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*/[a-z0-9_.-]+", options.repo) or options.repo.endswith(
        ("/.", "/..")
    ):
        raise RuntimeError("Expected owner/repository.")
    if not re.fullmatch(r"[0-9a-f]{40}", options.target):
        raise RuntimeError("Provide the full lowercase commit SHA.")
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", options.tag, flags=re.ASCII):
        raise RuntimeError("Use a stable version tag, such as v1.2.3.")
    return options


def preflight(request, passed, options):
    try:
        _check_head(request, passed, options)
    except (AttributeError, KeyError, TypeError) as error:
        raise RuntimeError("GitHub did not return complete release information.") from error


def _check_head(request, passed, options):
    owner, name = options.repo.split("/")
    variables = dict(owner=owner, name=name, tag=options.tag, ref="refs/tags/" + options.tag)
    seen = set()
    success = False
    while True:
        reply = request("/graphql", payload={"query": _QUERY, "variables": variables})
        if reply.get("errors"):
            raise RuntimeError("GitHub did not return complete release information.")
        repo = reply["data"]["repository"]
        if repo["nameWithOwner"].casefold() != options.repo:
            raise RuntimeError("The repository name changed.")
        if repo["ref"] is not None or repo["release"] is not None:
            raise RuntimeError("This tag or release already exists. Inspect it before another attempt.")
        head = repo["defaultBranchRef"]["target"]
        if head["oid"] != options.target:
            raise RuntimeError("The default branch does not point to the requested commit.")
        suites = head["checkSuites"]
        actions = [s for s in suites["nodes"] if (s["app"] or {}).get("slug") == "github-actions"]
        if (
            suites["pageInfo"]["hasNextPage"] is not False
            or not actions
            or any(
                s["status"] != "COMPLETED" or s["conclusion"] not in ("SUCCESS", "SKIPPED", "NEUTRAL")
                for s in actions
            )
            or not any(s["conclusion"] == "SUCCESS" for s in actions)
        ):
            raise RuntimeError("The release requires complete and successful GitHub Actions checks.")
        rollup = head["statusCheckRollup"]
        if not rollup or rollup["state"] != "SUCCESS":
            raise RuntimeError("The target commit needs successful CI.")
        contexts = rollup["contexts"]
        if not contexts["nodes"] or not all(passed(check) for check in contexts["nodes"]):
            raise RuntimeError("A target check failed or did not finish.")
        success |= any(c.get("conclusion", c.get("state")) == "SUCCESS" for c in contexts["nodes"])
        page = contexts["pageInfo"]
        if page["hasNextPage"] is False:
            if not success:
                raise RuntimeError("At least one check must succeed.")
            return
        cursor = page["endCursor"]
        if page["hasNextPage"] is not True or not cursor or cursor in seen:
            raise RuntimeError("Invalid check pagination.")
        seen.add(cursor)
        variables["cursor"] = cursor


def publish(request, passed, options, actor):
    notes = Path(options.notes_file)
    if notes.is_symlink() or not notes.is_file():
        raise RuntimeError("Use a regular release notes file.")
    body = notes.read_text(encoding="utf-8-sig")
    if not body.strip():
        raise RuntimeError("The release notes are empty.")
    preflight(request, passed, options)
    base = "/repos/" + options.repo
    payload = {
        "tag_name": options.tag,
        "target_commitish": options.target,
        "name": options.title,
        "body": body,
        "draft": False,
        "prerelease": False,
    }
    try:
        return _publish_once(request, base, payload, options, actor, body)
    except (
        OSError,
        http.client.HTTPException,
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
        RuntimeError,
    ) as error:
        raise RuntimeError(
            "GitHub did not confirm the release and tag. Inspect both. Do not retry the write."
        ) from error


def _publish_once(request, base, payload, options, actor, body):
    # GitHub ignores target_commitish if another publisher already took this tag.
    name = "refs/tags/" + options.tag
    created = request(base + "/git/refs", payload={"ref": name, "sha": options.target})
    if (
        created["ref"] != name
        or created["object"]["type"] != "commit"
        or created["object"]["sha"] != options.target
    ):
        raise RuntimeError("The tag does not match the requested commit.")
    result = request(base + "/releases", payload=payload)
    release = request(base + "/releases/" + str(int(result["id"])))
    ref = request(base + "/git/ref/tags/" + options.tag)
    if (
        release["id"] != result["id"]
        or release["author"]["login"] != actor
        or release["tag_name"] != options.tag
        or release["name"] != options.title
        or release["body"].replace("\r\n", "\n").strip() != body.strip()
        or release["draft"] is not False
        or release["prerelease"] is not False
        or ref["object"]["type"] != "commit"
        or ref["object"]["sha"] != options.target
    ):
        raise RuntimeError("Check the published release and tag manually. Do not retry the write.")
    print(release["html_url"])
    return 0
