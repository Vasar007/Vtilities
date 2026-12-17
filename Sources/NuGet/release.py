import argparse
import hashlib
from http.client import HTTPException
import io
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import urlopen
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

STABLE_TAG = re.compile(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")


def bundle_matches(metadata, packages, version):
    dependencies = metadata.findall("{*}dependencies")
    if len(dependencies) != 1:
        return False
    root = dependencies[0]
    groups = root.findall("{*}group")
    if groups and root.findall("{*}dependency"):
        return False
    expected = sorted((name, version) for name in packages)
    for group in groups or [root]:
        links = group.findall("{*}dependency")
        if sorted((item.get("id", ""), item.get("version", "")) for item in links) != expected:
            return False
    return True


def inspect_packages(version, commit, packages, bundle, folder=Path("packages")):
    names = [*packages, bundle] if bundle else packages
    paths = [
        (name, folder / f"{name}.{version}.{suffix}")
        for suffix in ("nupkg", "snupkg") for name in names
    ]
    if {p.name for p in folder.iterdir()} != {path.name for _, path in paths}:
        raise SystemExit("Expected one package and one symbol package for each library.")

    digest = hashlib.sha256()
    for name, path in paths:
        with ZipFile(path) as archive:
            manifests = [item for item in archive.namelist() if item.lower().endswith(".nuspec")]
            if manifests != [f"{name}.nuspec"]:
                raise SystemExit(f"Unexpected manifest in {path}")
            metadata, = ET.fromstring(archive.read(manifests[0])).findall("{*}metadata")
            if ([item.text for item in metadata.findall("{*}id")] != [name] or
                    [item.text for item in metadata.findall("{*}version")] != [version]):
                raise SystemExit(f"Package identity mismatch in {path}")
            if [repo.get("commit") for repo in metadata.findall("{*}repository")] != [commit]:
                raise SystemExit(f"Wrong source commit in {path}")
            if name == bundle and not bundle_matches(metadata, packages, version):
                raise SystemExit(f"Invalid bundle dependencies in {path}")
            symbols = metadata.find("{*}packageTypes/{*}packageType[@name='SymbolsPackage']") is not None
            if symbols != (path.suffix == ".snupkg"):
                raise SystemExit(f"Wrong package type in {path}")
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        print(f"{checksum}  {path}")
        digest.update(checksum.encode())
    return paths, digest.hexdigest()


def contents(package):
    # NuGet adds a repository signature. Every other entry must match.
    with ZipFile(package) as archive:
        return sorted(
            (entry.filename, hashlib.sha256(archive.read(entry)).digest())
            for entry in archive.infolist() if entry.filename != ".signature.p7s"
        )


def published(path, version, name):
    if path.suffix == ".snupkg":
        url = f"https://www.nuget.org/api/v2/symbolpackage/{name}/{version}"
    else:
        url = f"https://api.nuget.org/v3-flatcontainer/{name}/{version}/{path.name}".lower()
    try:
        with urlopen(url, timeout=30) as response:
            remote = io.BytesIO(response.read())
    except HTTPError as error:
        if error.code == 404:
            return False
        raise

    if contents(path) != contents(remote):
        raise SystemExit(f"NuGet already has different contents for {path.name}")
    return True


def publish(paths, version):
    key = os.environ.get("NUGET_API_KEY")
    if not key:
        raise SystemExit("Set NUGET_API_KEY for publication.")
    # Check every existing version before writing anything. A retry can repair
    # a missing symbol upload without resending the main package.
    missing = [(name, path) for name, path in paths if not published(path, version, name)]
    for name, path in missing:
        options = ["--no-symbols"] if path.suffix == ".nupkg" else []
        result = subprocess.run([
            "dotnet", "nuget", "push", str(path),
            *options,
            "--source", "https://api.nuget.org/v3/index.json",
            "--api-key", key,
        ])
        if result.returncode:
            raise SystemExit(f"Push failed for {path.name}. Wait for indexing and inspect NuGet before a retry.")
        for _ in range(30):
            time.sleep(10)
            try:
                if published(path, version, name):
                    break
            except HTTPError as error:
                if error.code < 500 and error.code != 429:
                    raise
            except (OSError, HTTPException, BadZipFile):
                # Retry only the read after a successful push.
                continue
        else:
            raise SystemExit(f"NuGet did not index {path.name}. Retry the publish job later.")


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--package", required=True, action="append", help="Library ID, in upload order")
    parser.add_argument("--bundle", help="Package that depends on all and only the listed libraries")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args(argv)
    names = args.package + ([] if args.bundle is None else [args.bundle])
    if any(not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name) for name in names):
        parser.error("Expected package IDs without paths.")
    if len(set(name.lower() for name in names)) != len(names):
        parser.error("Expected distinct package IDs.")
    tag = os.environ["GITHUB_REF_NAME"]
    commit = os.environ["GITHUB_SHA"]
    if not STABLE_TAG.fullmatch(tag) or not re.fullmatch("[0-9a-f]{40}", commit):
        parser.error("Expected a stable vMAJOR.MINOR.PATCH tag and a full commit SHA.")
    version = tag[1:]
    print(f"Release {version} from {commit}")
    paths, digest = inspect_packages(version, commit, args.package, args.bundle)
    if args.publish:
        if digest != os.environ["PACKAGE_DIGEST"]:
            raise SystemExit("Package files changed after inspection.")
        publish(paths, version)
    elif "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print(f"digest={digest}", file=output)


if __name__ == "__main__":
    main()
