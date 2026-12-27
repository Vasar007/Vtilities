import argparse
import hashlib
from http.client import HTTPException
import io
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import urlopen
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

if __package__:
    from .release_context import release_version
    from .release_plan import PACKAGE_ID, Package, read_plan, require_available_tags, symbol_url, upload_order
else:
    from release_context import release_version
    from release_plan import PACKAGE_ID, Package, read_plan, require_available_tags, symbol_url, upload_order


# Per wait for a group or a lookup. NuGet needed 17 minutes for one release.
INDEX_WAIT = 30 * 60
# Per run, because the temporary key expires after an hour.
WRITE_WINDOW = 50 * 60
POLL_INTERVAL = 15
ABSENCE_READS = 3


def dependencies_match(metadata, package):
    """Require each planned dependency at the same version, and nothing that the plan does not name."""
    roots = metadata.findall("{*}dependencies")
    if not roots:
        return not package.dependencies
    if len(roots) != 1:
        return False
    root, = roots
    groups = root.findall("{*}group")
    if groups and root.findall("{*}dependency"):
        return False
    external = {name.lower() for name in package.external}
    expected = sorted((name, package.version) for name in package.dependencies)
    for group in groups or [root]:
        links = [(item.get("id", ""), item.get("version", "")) for item in group.findall("{*}dependency")]
        if sorted(link for link in links if link[0].lower() not in external) != expected:
            return False
    return True


def inspect_packages(commit, packages, folder=Path("packages")):
    """Return each package with its file, and a digest of the plan and the files."""
    files = [
        (package, folder / f"{package.id}.{package.version}.{suffix}")
        for suffix in ("nupkg", "snupkg") for package in packages
        if suffix == "nupkg" or package.symbols
    ]
    if {p.name for p in folder.iterdir()} != {path.name for _, path in files}:
        raise SystemExit("Expected one package for each ID, and one symbol package unless the plan excludes it.")

    # The same ordered files can represent a different plan.
    digest = hashlib.sha256(json.dumps([commit, packages]).encode())
    for package, path in files:
        with ZipFile(path) as archive:
            manifests = [item for item in archive.namelist() if item.lower().endswith(".nuspec")]
            if manifests != [f"{package.id}.nuspec"]:
                raise SystemExit(f"Unexpected manifest in {path}")
            metadata, = ET.fromstring(archive.read(manifests[0])).findall("{*}metadata")
            if ([item.text for item in metadata.findall("{*}id")] != [package.id] or
                    [item.text for item in metadata.findall("{*}version")] != [package.version]):
                raise SystemExit(f"Package identity mismatch in {path}")
            if [repo.get("commit") for repo in metadata.findall("{*}repository")] != [commit]:
                raise SystemExit(f"Wrong source commit in {path}")
            if package.external is not None and not dependencies_match(metadata, package):
                raise SystemExit(f"Invalid package dependencies in {path}")
            symbols = metadata.find("{*}packageTypes/{*}packageType[@name='SymbolsPackage']") is not None
            if symbols != (path.suffix == ".snupkg"):
                raise SystemExit(f"Wrong package type in {path}")
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        print(f"{checksum}  {path}")
        digest.update(checksum.encode())
    return files, digest.hexdigest()


def contents(package):
    # NuGet adds a repository signature. Every other entry must match.
    with ZipFile(package) as archive:
        return sorted(
            (entry.filename, hashlib.sha256(archive.read(entry)).digest())
            for entry in archive.infolist() if entry.filename != ".signature.p7s"
        )


def published(package, path, timeout, state, protected):
    """Return True for a match, False for a 404 and None for an inconclusive read."""
    if path.suffix == ".snupkg":
        url = symbol_url(package)
    else:
        url = f"https://api.nuget.org/v3-flatcontainer/{package.id}/{package.version}/{path.name}".lower()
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


def reconcile(files, state, protected):
    """Only unattempted files can become candidates for upload."""
    deadline = time.monotonic() + INDEX_WAIT
    pending = dict.fromkeys(files, 0)
    missing = set()
    while pending:
        for package, path in list(pending):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SystemExit(f"NuGet did not index or return {path.name}. Keep the artifact and journal.")
            item = (package, path)
            found = published(package, path, min(30, remaining), state, protected)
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


def journal(files, digest, skipped_jobs):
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
        if not protected.issubset({path.name for _, path in files}):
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


def publish(files, digest, skipped_jobs):
    stop_writes = time.monotonic() + WRITE_WINDOW
    state, protected = journal(files, digest, skipped_jobs)
    key = os.environ.get("NUGET_API_KEY")
    if not key:
        raise SystemExit("Set NUGET_API_KEY for publication.")
    missing = reconcile(files, state, protected)

    libraries = {package: path for package, path in files if path.suffix == ".nupkg"}
    groups = [[(package, libraries[package]) for package in stage] for stage in upload_order(libraries)]
    groups.append([item for item in files if item[1].suffix == ".snupkg"])
    for group in groups:
        accepted = []
        for package, path in group:
            if path not in missing:
                continue
            # Another job may have finished while dependencies were indexing.
            if not reconcile([(package, path)], state, protected):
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
            accepted.append((package, path))
        reconcile(accepted, state, protected)


def listed_packages(args, commit):
    names = args.package + ([] if args.bundle is None else [args.bundle])
    if not all(PACKAGE_ID.fullmatch(name) for name in names):
        raise ValueError("Expected package IDs without paths.")
    if len(set(name.lower() for name in names)) != len(names):
        raise ValueError("Expected distinct package IDs.")
    version = release_version(commit)
    # Only the bundle has a known set of dependencies.
    libraries = [Package(name, version) for name in args.package]
    bundle = [] if args.bundle is None else [Package(args.bundle, version, True, tuple(args.package), ())]
    return libraries + bundle


def planned_packages(path, commit):
    packages = read_plan(path, commit)
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        # A tag can appear after the plan, while the run waits for approval.
        require_available_tags(packages, commit)
        return packages
    version = release_version(commit)
    if any(package.version != version for package in packages):
        raise ValueError("The plan and the GitHub release have different versions.")
    return packages


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--plan", type=Path, help="Plan from release_plan.py for a release or a manual run")
    source.add_argument("--package", action="append", help="Library ID, in upload order")
    parser.add_argument("--bundle", help="Package that depends on all and only the listed libraries")
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--skipped-jobs", type=Path, action="append", default=[],
                        help="GitHub jobs response for a skipped job or upload step, newest attempt first")
    args = parser.parse_args(argv)
    if args.skipped_jobs and not args.publish:
        parser.error("--skipped-jobs requires --publish.")
    if args.plan and args.bundle is not None:
        parser.error("--bundle requires --package.")
    commit = os.environ["GITHUB_SHA"]
    try:
        packages = planned_packages(args.plan, commit) if args.plan else listed_packages(args, commit)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
    for package in packages:
        print(f"Release {package.id} {package.version} from {commit}")
    files, digest = inspect_packages(commit, packages)
    if args.publish:
        if digest != os.environ["PACKAGE_DIGEST"]:
            raise SystemExit("Package files or release plan changed after inspection.")
        publish(files, digest, args.skipped_jobs)
    elif "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print(f"digest={digest}", file=output)


if __name__ == "__main__":
    main()
