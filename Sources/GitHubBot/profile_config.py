"""Validate local policy before using it in shell commands or client instructions."""

import json
import re
from pathlib import Path


def field(obj, name, pattern):
    value = obj.get(name)
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f"Invalid GitHub bot profile field: {name}")
    return value


def positive(obj, name):
    if type(obj.get(name)) is not int or obj[name] <= 0:
        raise ValueError(f"Expected a positive integer for {name}")


def repository_name(value, *, allow_pattern=False):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/(?:[A-Za-z0-9_.-]+|\*)", value):
        raise ValueError("Expected owner/repository.")
    name = value.split("/")[1]
    if name in (".", "..") or (name == "*" and not allow_pattern):
        raise ValueError("Use a repository name or an explicit owner/* rule.")
    return value.casefold()


def validate(data):
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    identifier = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
    login = r"[A-Za-z0-9][A-Za-z0-9-]*"
    field(data, "owner", login)
    field(data, "slug", r"[a-z0-9][a-z0-9-]*")
    field(data, "app_name", r"[a-zA-Z0-9][a-zA-Z0-9 ._-]*")
    if "bot_id" in data:
        positive(data, "bot_id")
    field(data, "credential_prefix", identifier)
    field(data, "connector_id", r"connector_[A-Za-z0-9_-]+")
    approved = data.get("approved_permissions", {})
    if not isinstance(approved, dict) or any(
        not re.fullmatch(r"[a-z0-9_]+", k) or v not in ("read", "write", "admin")
        for k, v in approved.items()
    ):
        raise ValueError("Check approved_permissions in the controller profile.")
    field(data, "install_dir", r"(?:[.]?[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[.]?[A-Za-z0-9_][A-Za-z0-9_.-]*")
    if "default_identity" in data:
        field(data, "default_identity", r"bot|owner")
    if "kernel" in data:
        kernel = data["kernel"]
        field(kernel, "hostname", identifier)
        positive(kernel, "uid")
        positive(kernel, "app_id")
    for policy in ("merge_repos", "release_repos", "external_repos"):
        repos = data.get(policy, [])
        if not isinstance(repos, list):
            raise ValueError(f"Expected a repository list in {policy}.")
        for value in repos:
            owner = repository_name(value, allow_pattern=True).split("/")[0]
            local = owner == data["owner"].casefold()
            if policy == "external_repos" and local:
                raise ValueError("Use external_repos only for other accounts.")
            if policy != "external_repos" and not local:
                raise ValueError(f"Use only the configured owner in {policy}.")
    targets = data.get("hosts", {})
    if not isinstance(targets, dict):
        raise ValueError("Expected a host map")
    recoveries = 0
    for alias, target in targets.items():
        if alias == "windows" or not re.fullmatch(identifier, alias) or not isinstance(target, dict):
            raise ValueError("Invalid host entry")
        field(target, "hostname", identifier)
        field(target, "user", r"[a-z_][a-z0-9_-]*")
        if "distribution" in target:
            field(target, "distribution", identifier)
        if "recovery" in target:
            recoveries += 1
            if recoveries > 1 or "distribution" in target:
                raise ValueError("Use one SSH host for boot recovery")
            recovery = target["recovery"]
            field(recovery, "admin", identifier)
            field(recovery, "service", identifier)
            field(recovery, "credential", identifier + r"\.cred")
            positive(recovery, "uid")
    return data


def load():
    path = Path.home() / ".vtilities/GitHubBot.json"
    try:
        if path.is_symlink():
            raise ValueError("Expected a regular file")
        return validate(json.loads(path.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise SystemExit("Check ~/.vtilities/GitHubBot.json against the example profile.") from exc
