"""Select packages of one repository and a version for each, then compare the plan with NuGet."""

import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
from typing import NamedTuple
from urllib.error import HTTPError
from urllib.request import urlopen
import xml.etree.ElementTree as ET

if __package__:
    from .release_context import release_version, require_available_tag, require_version
else:
    from release_context import release_version, require_available_tag, require_version


FEED = "https://api.nuget.org/v3-flatcontainer"
PACKAGE_ID = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*")
ALL = "all"


class Package(NamedTuple):
    id: str
    version: str
    symbols: bool = True
    dependencies: tuple = ()
    external: tuple | None = None
    project: str | None = None
    tag: str | None = None


class Group(NamedTuple):
    packages: tuple
    together: bool


class Catalog(NamedTuple):
    packages: dict
    groups: dict

    def find(self, text):
        """Return the exact name for user input in any case."""
        names = {name.lower(): name for name in (ALL, *self.groups, *self.packages)}
        name = names.get(text.lower())
        if name is None:
            raise ValueError(f"Unknown package or group {text!r}. Use one of: {', '.join(names.values())}.")
        return name


def _fields(name, value, types):
    if not isinstance(value, dict) or value.keys() - types.keys():
        raise ValueError(f"{name}: expected an object with only these keys: {', '.join(types)}.")
    for key, item in value.items():
        if type(item) is not types[key] or (
                types[key] is list and not all(isinstance(entry, str) for entry in item)):
            raise ValueError(f"{name}: wrong type of {key}.")
    return value


def _unique_keys(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError(f"Repeated key in a package file or plan: {', '.join(key for key, _ in pairs)}.")
    return dict(pairs)


def read_catalog(path):
    data = json.loads(Path(path).read_bytes(), object_pairs_hook=_unique_keys)
    _fields("Package file", data, {"packages": dict, "groups": dict})
    packages = {}
    for name, value in data.get("packages", {}).items():
        value = _fields(name, value, {"symbols": bool, "dependencies": list, "external": list, "project": str, "tag": str})
        packages[name] = Package(
            name, "", value.get("symbols", True), tuple(value.get("dependencies", ())),
            tuple(value.get("external", ())), value.get("project"), value.get("tag"))
    groups = {}
    for name, value in data.get("groups", {}).items():
        value = _fields(name, value, {"packages": list, "together": bool})
        groups[name] = Group(tuple(value.get("packages", ())), value.get("together", False))

    names = [ALL, *groups, *packages]
    if not packages or not all(PACKAGE_ID.fullmatch(name) for name in names):
        raise ValueError("The package file needs packages, and each name must be a package ID without a path.")
    if len({name.lower() for name in names}) != len(names):
        raise ValueError(f"Use each name once, and do not use {ALL!r}.")
    for name, members in [*((name, group.packages) for name, group in groups.items()),
                          *((name, package.dependencies) for name, package in packages.items())]:
        if len(set(members)) != len(members) or not packages.keys() >= set(members):
            raise ValueError(f"{name} lists an unknown package or the same package twice.")
        if name in groups and not members:
            raise ValueError(f"{name} has no packages.")
    if not all(PACKAGE_ID.fullmatch(package.tag) for package in packages.values() if package.tag is not None):
        raise ValueError("Expected a tag prefix such as v or Some.Package-v.")
    known = {name.lower() for name in packages}
    for package in packages.values():
        if not known.isdisjoint(name.lower() for name in package.external):
            raise ValueError(f"{package.id}: list packages of this file under dependencies, not under external.")
    upload_order(list(packages.values()))
    return Catalog(packages, groups)


def upload_order(packages):
    """Split the packages into stages. Each stage depends only on the stages before it."""
    waiting = list(packages)
    stages = []
    while waiting:
        names = {package.id for package in waiting}
        stage = [package for package in waiting if names.isdisjoint(package.dependencies)]
        if not stage:
            raise ValueError(f"These packages depend on each other: {', '.join(sorted(names))}.")
        stages.append(stage)
        waiting = [package for package in waiting if package not in stage]
    return stages


def select(catalog, text):
    """Read NAME=VERSION and -NAME entries. A package wins over a group, and a group over all."""
    chosen = {}
    excluded = set()
    for entry in re.findall(r"[^\s,]+", text):
        if entry.startswith("-"):
            name = catalog.find(entry[1:])
            if name == ALL or name in excluded:
                raise ValueError(f"Remove {entry!r}. Exclude each package or group once.")
            excluded.add(name)
            continue
        name, separator, version = entry.partition("=")
        if not separator:
            raise ValueError(f"Expected NAME=VERSION or -NAME, but got {entry!r}.")
        name = catalog.find(name)
        if name in chosen:
            raise ValueError(f"{name} has more than one version.")
        chosen[name] = require_version(version)
    both = sorted(excluded & chosen.keys())
    if both:
        raise ValueError(f"{both[0]} is both selected and excluded.")

    used = set()
    result = []
    for name, package in catalog.packages.items():
        groups = [key for key, group in catalog.groups.items() if name in group.packages]
        # From the narrowest rule to the widest. The first level with a rule decides.
        for level in ([name], groups, [ALL]):
            removed = [key for key in level if key in excluded]
            versions = {chosen[key] for key in level if key in chosen}
            if removed:
                if chosen.keys() & {*groups, ALL}:
                    used.update(removed)
                break
            if len(versions) > 1:
                raise ValueError(f"The groups of {name} give it different versions: {', '.join(sorted(versions))}.")
            if versions:
                used.update(key for key in level if key in chosen)
                result.append(package._replace(version=versions.pop()))
                break
    unused = [key for key in (*chosen, *sorted(excluded)) if key not in used]
    if unused:
        raise ValueError(f"The entry for {unused[0]} has no effect.")
    if not result:
        raise ValueError("The selection is empty.")

    versions = {package.id: package.version for package in result}
    for name, group in catalog.groups.items():
        found = [versions.get(member) for member in group.packages]
        if group.together and any(found) and len(set(found)) != 1:
            raise ValueError(f"Release all packages of {name} with one version: {', '.join(group.packages)}.")
    for package in result:
        for dependency in package.dependencies:
            if versions.get(dependency) != package.version:
                raise ValueError(f"{package.id} needs {dependency} with the same version in this release.")
    return [
        package if package.tag is None else package._replace(tag=package.tag + package.version)
        for stage in upload_order(result) for package in stage
    ]


def require_available_tags(packages, commit):
    for tag in sorted({package.tag for package in packages if package.tag is not None}):
        require_available_tag(tag, commit)


def _download(url):
    """Return None only if NuGet reports that the file does not exist."""
    try:
        with urlopen(url, timeout=30) as response:
            return response.read()
    except HTTPError as error:
        if error.code == 404:
            return None
        raise SystemExit(f"Cannot read {url}: {error}") from error
    except (OSError, HTTPException) as error:
        raise SystemExit(f"Cannot read {url}: {error}") from error


def feed_versions(name):
    body = _download(f"{FEED}/{name.lower()}/index.json")
    return [] if body is None else json.loads(body)["versions"]


def symbol_url(package):
    return f"https://www.nuget.org/api/v2/symbolpackage/{package.id}/{package.version.lower()}"


def published_commit(package):
    name, version = package.id.lower(), package.version.lower()
    body = _download(f"{FEED}/{name}/{version}/{name}.nuspec")
    repository = None if body is None else ET.fromstring(body).find("{*}metadata/{*}repository")
    return None if repository is None else repository.get("commit")


def compare_with_feed(packages, commit, allow_published):
    """Return the latest version of each package and whether NuGet already has the whole plan."""
    versions = {package.id: feed_versions(package.id) for package in packages}
    existing = [package for package in packages if package.version.lower() in map(str.lower, versions[package.id])]
    if existing:
        names = ", ".join(f"{package.id} {package.version}" for package in existing)
        if not allow_published or len(existing) != len(packages):
            raise SystemExit(f"NuGet already has {names}.")
        if any(published_commit(package) != commit for package in packages):
            raise SystemExit(f"NuGet has {names} from another commit.")
        missing = [package.id for package in packages if package.symbols and _download(symbol_url(package)) is None]
        if missing:
            raise SystemExit(f"NuGet has no symbols for {', '.join(missing)}. Finish the run that sent the packages.")
    return {name: found[-1] if found else "new package" for name, found in versions.items()}, bool(existing)


def write_plan(path, commit, packages):
    data = {"commit": commit, "packages": [package._asdict() for package in packages]}
    with Path(path).open("x", encoding="utf-8") as output:
        print(json.dumps(data, indent=2), file=output)


def read_plan(path, commit):
    data = json.loads(Path(path).read_bytes(), object_pairs_hook=_unique_keys)
    if data["commit"] != commit:
        raise ValueError("The plan belongs to another commit.")
    packages = [
        Package(**dict(item, dependencies=tuple(item["dependencies"]), external=tuple(item["external"])))
        for item in data["packages"]
    ]
    # The values become file names and URLs.
    if not packages or not all(PACKAGE_ID.fullmatch(package.id) for package in packages):
        raise ValueError("The plan needs package IDs without paths.")
    if len({package.id.lower() for package in packages}) != len(packages):
        raise ValueError("The plan lists a package twice.")
    for package in packages:
        require_version(package.version)
    return packages


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--packages", type=Path, required=True, help="JSON file with the packages and groups")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--select", help="For example: all=5.0.0 my-group=1.2.0 Some.Package=1.0.1 -Other.Package")
    source.add_argument("--release", metavar="NAME", help="Give this group or package the version of the GitHub release")
    parser.add_argument("--output", type=Path, required=True, help="New file for the plan")
    args = parser.parse_args(argv)
    commit = os.environ["GITHUB_SHA"]
    try:
        catalog = read_catalog(args.packages)
        text = args.select if args.release is None else f"{args.release}={release_version(commit)}"
        packages = select(catalog, text)
        if args.release is None:
            require_available_tags(packages, commit)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    # A release page can follow a manual publication of the same commit.
    latest, published = compare_with_feed(packages, commit, allow_published=args.release is not None)
    write_plan(args.output, commit, packages)

    lines = [f"Commit `{commit}`", "", "| Package | Version | Latest on NuGet |", "| --- | --- | --- |"]
    lines += [f"| {package.id} | {package.version} | {latest[package.id]} |" for package in packages]
    if published:
        lines += ["", "NuGet already has these packages from this commit."]
    print("\n".join(lines))
    for variable, content in (("GITHUB_STEP_SUMMARY", "\n".join(lines)),
                              ("GITHUB_OUTPUT", f"published={str(published).lower()}")):
        if variable in os.environ:
            with open(os.environ[variable], "a", encoding="utf-8") as output:
                print(content, file=output)


if __name__ == "__main__":
    main()
