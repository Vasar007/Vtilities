import argparse
import hashlib
from http.client import HTTPException
import io
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import urlopen
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

if __package__:
    from .release_context import release_version
else:
    from release_context import release_version


INDEX_WAIT = 15 * 60
WRITE_WINDOW = 50 * 60
POLL_INTERVAL = 15
ABSENCE_READS = 3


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

    # The same ordered files can represent a different dependency graph.
    digest = hashlib.sha256(json.dumps([packages, bundle]).encode())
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


def published(path, version, name, timeout, state, protected):
    """Return True for a match, False for a 404 and None for an inconclusive read."""
    if path.suffix == ".snupkg":
        url = f"https://www.nuget.org/api/v2/symbolpackage/{name}/{version.lower()}"
    else:
        url = f"https://api.nuget.org/v3-flatcontainer/{name}/{version}/{path.name}".lower()
    try:
        response = urlopen(url, timeout=timeout)
    except HTTPError as error:
        if error.code == 404:
            return False
        if error.code == 429 or 500 <= error.code < 600:
            return None
        raise
    except (OSError, HTTPException):
        return None

    with response:
        if path.name not in protected:
            record(state, path, "observed")
            protected.add(path.name)
        try:
            remote = contents(io.BytesIO(response.read()))
        except (OSError, HTTPException, BadZipFile):
            # A response body is evidence of an existing package, even when cut.
            return None
    if contents(path) != remote:
        raise SystemExit(f"NuGet already has different contents for {path.name}")
    return True


def reconcile(paths, version, state, protected):
    """Only unattempted files can become candidates for upload."""
    deadline = time.monotonic() + INDEX_WAIT
    pending = dict.fromkeys(paths, 0)
    missing = set()
    while pending:
        for name, path in list(pending):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SystemExit(f"NuGet did not index or return {path.name}. Keep the artifact and journal.")
            item = (name, path)
            found = published(path, version, name, min(30, remaining), state, protected)
            if found:
                print(f"Verified {path.name}")
                del pending[item]
            elif found is None or path.name in protected:
                pending[item] = 0
            else:
                pending[item] += 1
                if pending[item] >= ABSENCE_READS:
                    missing.add(path)
                    del pending[item]
        if pending:
            time.sleep(max(0, min(POLL_INTERVAL, deadline - time.monotonic())))
    return missing


def require_skipped_publish(report, run, attempt):
    """GitHub must explicitly mark the job or its upload step as skipped."""
    try:
        page = json.loads(report.read_bytes())
        jobs = page["jobs"]
        job, = (item for item in jobs if item["name"] == "publish")
        if job["steps"] == []:
            skipped = job.get("conclusion") == "skipped"
        else:
            step, = (item for item in job["steps"] if item["name"] == "Publish missing packages")
            skipped = step["status"] == "completed" and step["conclusion"] == "skipped"
        if (type(page["total_count"]) is int and page["total_count"] == len(jobs)
                and type(job["run_id"]) is int and str(job["run_id"]) == run
                and type(job["run_attempt"]) is int and job["run_attempt"] == attempt
                and job["head_sha"] == os.environ["GITHUB_SHA"]
                and job["status"] == "completed" and skipped):
            return
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise SystemExit(f"Cannot establish skipped publication from {report}.") from error
    raise SystemExit(f"No proof of a skipped publish job or upload step in attempt {attempt}.")


def journal(paths, digest, skipped_jobs):
    run = os.environ["GITHUB_RUN_ID"]
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"])
    if not run.isdecimal() or attempt < 1:
        raise SystemExit("Invalid GitHub run or attempt.")
    identity = {"run": run, "digest": digest}
    protected = set()
    prior = attempt - 1
    for report in skipped_jobs:
        if prior < 1 or Path(f"nuget-publish-{prior}.jsonl").exists():
            raise SystemExit("Cannot skip an existing journal or cross the first attempt.")
        require_skipped_publish(report, run, prior)
        prior -= 1
    if prior:
        previous = Path(f"nuget-publish-{prior}.jsonl")
        if not previous.is_file():
            raise SystemExit("Restore the previous publication journal before retrying.")
        lines = previous.read_text(encoding="utf-8").splitlines()
        header = json.loads(lines[0]) if lines else {}
        protected = set(header.pop("previous", []))
        if header != dict(identity, attempt=prior):
            raise SystemExit("Publication journal does not match this run and artifact.")
        protected.update(json.loads(line)["file"] for line in lines[1:])
        if not protected.issubset({path.name for _, path in paths}):
            raise SystemExit("Unexpected file in publication journal.")
    state = Path(f"nuget-publish-{attempt}.jsonl")
    with state.open("x", encoding="utf-8") as output:
        print(json.dumps(dict(identity, attempt=attempt, previous=sorted(protected))), file=output)
    return state, protected


def record(state, path, status):
    with state.open("a", encoding="utf-8") as output:
        print(json.dumps({"file": path.name, "status": status}), file=output)
        output.flush()
        os.fsync(output.fileno())
    print(f"{status}: {path.name}", flush=True)


def publish(paths, version, bundle, digest, skipped_jobs):
    stop_writes = time.monotonic() + WRITE_WINDOW
    state, protected = journal(paths, digest, skipped_jobs)
    key = os.environ.get("NUGET_API_KEY")
    if not key:
        raise SystemExit("Set NUGET_API_KEY for publication.")
    missing = reconcile(paths, version, state, protected)

    libraries = [item for item in paths if item[1].suffix == ".nupkg"]
    groups = (
        [item for item in libraries if item[0] != bundle],
        [item for item in libraries if item[0] == bundle],
        [item for item in paths if item[1].suffix == ".snupkg"],
    )
    for group in groups:
        accepted = []
        for name, path in group:
            if path not in missing:
                continue
            # Another job may have finished while dependencies were indexing.
            if not reconcile([(name, path)], version, state, protected):
                continue
            if time.monotonic() >= stop_writes:
                raise SystemExit("Upload window ended. Resume with a fresh key and the journal.")
            record(state, path, "attempted")
            options = ["--no-symbols"] if path.suffix == ".nupkg" else []
            result = subprocess.run([
                "dotnet", "nuget", "push", str(path),
                *options,
                "--source", "https://api.nuget.org/v3/index.json",
                "--api-key", key,
            ])
            if result.returncode:
                raise SystemExit(f"Push failed for {path.name}. Reconcile before any retry.")
            record(state, path, "accepted")
            protected.add(path.name)
            accepted.append((name, path))
        reconcile(accepted, version, state, protected)


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--package", required=True, action="append", help="Library ID, in upload order")
    parser.add_argument("--bundle", help="Package that depends on all and only the listed libraries")
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--skipped-jobs", type=Path, action="append", default=[],
                        help="GitHub jobs response for a skipped job or upload step, newest attempt first")
    args = parser.parse_args(argv)
    if args.skipped_jobs and not args.publish:
        parser.error("--skipped-jobs requires --publish.")
    names = args.package + ([] if args.bundle is None else [args.bundle])
    if any(not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name) for name in names):
        parser.error("Expected package IDs without paths.")
    if len(set(name.lower() for name in names)) != len(names):
        parser.error("Expected distinct package IDs.")
    commit = os.environ["GITHUB_SHA"]
    try:
        version = release_version(commit)
    except ValueError as error:
        parser.error(str(error))
    print(f"Release {version} from {commit}")
    paths, digest = inspect_packages(version, commit, args.package, args.bundle)
    if args.publish:
        if digest != os.environ["PACKAGE_DIGEST"]:
            raise SystemExit("Package files or release profile changed after inspection.")
        publish(paths, version, args.bundle, digest, args.skipped_jobs)
    elif "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print(f"digest={digest}", file=output)


if __name__ == "__main__":
    main()
