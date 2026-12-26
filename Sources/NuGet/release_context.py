"""Match a published GitHub release to a unique version in the local tag set."""

import json
import os
from pathlib import Path
import re
import subprocess


CORE = r"(?:0|[1-9][0-9]*)"
LABEL = r"[0-9A-Za-z-]+"
VERSION = re.compile(rf"({CORE}\.{CORE}\.{CORE})(?:-({LABEL}(?:\.{LABEL})*))?")


def require_version(version):
    """Return a version that the build, the tag and NuGet spell in the same way."""
    match = VERSION.fullmatch(version)
    if not match or len(version) > 64 or version.endswith(".lock") or any(int(part) > 2**31 - 1 for part in match[1].split(".")):
        raise ValueError(
            f"Expected MAJOR.MINOR.PATCH with an optional prerelease and no build metadata, but got {version!r}.")
    if any(part.isdigit() and part.startswith("0") and len(part) > 1 for part in (match[2] or "").split(".")):
        raise ValueError("Numeric prerelease identifiers cannot have leading zeroes.")
    return version


def _identity(tag):
    # Older tags can use spelling that NuGet normalizes to the same package.
    version = tag.split("+", 1)[0].lower().removeprefix("v")
    core, separator, label = version.partition("-")
    parts = core.split(".")
    if not all(re.fullmatch("[0-9]+", part) for part in parts):
        return None
    fields = [part.lstrip("0") or "0" for part in parts]
    if len(fields) == 2:
        fields.append("0")
    elif len(fields) == 4 and fields[-1] == "0":
        fields.pop()
    if len(fields) != 3:
        return None
    return ".".join(fields) + separator + label


def _git(*args):
    try:
        return subprocess.check_output(
            ["git", *args], encoding="utf-8", errors="surrogateescape", stderr=subprocess.PIPE
        ).split("\n")
    except (OSError, subprocess.CalledProcessError) as error:
        raise ValueError("Cannot read the release checkout and its tags.") from error


def _tags(commit):
    """Map each tag to the commit behind it."""
    if _git("rev-parse", "--is-shallow-repository", "HEAD")[:2] != ["false", commit]:
        raise ValueError("Use a full checkout at the release commit.")
    # Git lists an annotated tag twice. The second line, with ^{}, holds the commit.
    # Without any tag, show-ref fails.
    output = _git("show-ref", "--tags", "--dereference") if any(_git("tag", "--list")) else []
    lines = [line.split(" ", 1) for line in output if line]
    return {ref.removeprefix("refs/tags/").removesuffix("^{}"): sha for sha, ref in lines}


def _require_only_version(tag, commit, tags):
    for other, sha in tags.items():
        if other == tag:
            continue
        identity = _identity(other)
        if identity == tag[1:].lower():
            raise ValueError("Another tag has the same NuGet identity.")
        if sha == commit and other.startswith(("v", "V")) and identity is not None:
            raise ValueError("Multiple version tags point at the release commit.")


def _require_unique_tag(tag, commit):
    tags = _tags(commit)
    _require_only_version(tag, commit, tags)
    if tags.get(tag) != commit:
        raise ValueError("The exact release tag must point at the release commit.")


def require_available_tag(tag, commit):
    """Make sure that a tag for this commit can follow the publication."""
    tags = _tags(commit)
    if tags.get(tag, commit) != commit:
        raise ValueError(f"The tag {tag} points at another commit.")
    if VERSION.fullmatch(tag.removeprefix("v")):
        _require_only_version(tag, commit, tags)


def release_version(commit: str) -> str:
    if not re.fullmatch("[0-9a-f]{40}", commit or ""):
        raise ValueError("Expected the full release commit SHA.")
    if os.environ.get("GITHUB_EVENT_NAME") != "release":
        raise ValueError("Expected a GitHub release event.")
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
        release = event["release"]
        tag = release["tag_name"]
    except (KeyError, TypeError, OSError, ValueError) as error:
        raise ValueError("Cannot read the GitHub release event.") from error
    if event.get("action") != "published" or release.get("draft") is not False:
        raise ValueError("Expected a published release.")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise ValueError("Expected a v tag with a NuGet version.")
    version = require_version(tag[1:])
    if release.get("prerelease") is not ("-" in version):
        raise ValueError("GitHub prerelease flag disagrees with the release tag.")
    if os.environ.get("GITHUB_REF_NAME") != tag or os.environ.get("GITHUB_REF") != f"refs/tags/{tag}":
        raise ValueError("The GitHub ref must match the release tag.")
    _require_unique_tag(tag, commit)
    return version
