"""Select packages with fixtures and compare the plan with an in-memory feed."""

from contextlib import chdir, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from zipfile import ZipFile

from Sources.NuGet import release, release_context, release_plan


SHA = "a" * 40
CATALOG = {
    "packages": {
        "Lib.All": {"dependencies": ["Lib.One", "Lib.Two"]},
        "Lib.One": {"external": ["Other.Lib"]},
        "Lib.Two": {"tag": "v"},
        "Tool.One": {"symbols": False, "project": "Tools/One.csproj", "tag": "Tool.One-v"},
        "Tool.Two": {"symbols": False},
        "Extra": {"symbols": False},
    },
    "groups": {
        "main": {"packages": ["Lib.One", "Lib.Two", "Lib.All"], "together": True},
        "tools": {"packages": ["Tool.One", "Tool.Two"]},
        "small": {"packages": ["Tool.Two", "Extra"]},
    },
}


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.dict(
            os.environ, GITHUB_SHA=SHA, GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_OUTPUT="output",
            GITHUB_STEP_SUMMARY="summary", GITHUB_RUN_ID="42", GITHUB_RUN_ATTEMPT="1", clear=True,
        ))
        self.feed = {}
        self.read = self.enterContext(patch.object(release_plan, "urlopen", side_effect=self.download))
        self.tags = {}
        self.enterContext(patch.object(release_context, "_git", side_effect=self.git))
        # A broken check must never reach the real feed.
        self.enterContext(patch.object(release, "urlopen", side_effect=AssertionError("network")))
        self.enterContext(patch.object(release.subprocess, "run", side_effect=AssertionError("push")))
        self.write(CATALOG)

    def git(self, *args):
        if args[0] == "rev-parse":
            return ["false", SHA, ""]
        if args[0] == "tag":
            return [*self.tags, ""]
        return [*(f"{sha} refs/tags/{tag}" for tag, sha in self.tags.items()), ""]

    def write(self, catalog):
        Path("packages.json").write_text(json.dumps(catalog))

    def download(self, url, timeout):
        if url not in self.feed:
            raise HTTPError(url, 404, "Missing", {}, None)
        return io.BytesIO(self.feed[url])

    def publish_fixture(self, name, *versions, commit=SHA, symbols=True):
        folder = f"https://api.nuget.org/v3-flatcontainer/{name.lower()}"
        self.feed[f"{folder}/index.json"] = json.dumps({"versions": versions}).encode()
        for version in versions:
            if symbols:
                self.feed[f"https://www.nuget.org/api/v2/symbolpackage/{name}/{version}"] = b"symbols"
            self.feed[f"{folder}/{version}/{name.lower()}.nuspec"] = (
                f'<package xmlns="urn:example"><metadata><repository commit="{commit}"/></metadata></package>').encode()

    def select(self, text):
        catalog = release_plan.read_catalog("packages.json")
        return {package.id: package.version for package in release_plan.select(catalog, text)}

    def test_selections(self):
        main = dict.fromkeys(["Lib.One", "Lib.Two", "Lib.All"], "5.0.0")
        cases = {
            "Tool.One=1.0.1": {"Tool.One": "1.0.1"},
            "tools=1.0.0-rc.1": {"Tool.One": "1.0.0-rc.1", "Tool.Two": "1.0.0-rc.1"},
            "all=5.0.0": {**main, "Tool.One": "5.0.0", "Tool.Two": "5.0.0", "Extra": "5.0.0"},
            "all=5.0.0 tools=1.2.0 tool.two=2.0.0": {
                **main, "Tool.One": "1.2.0", "Tool.Two": "2.0.0", "Extra": "5.0.0"},
            "MAIN=5.0.0,\nTool.One=1.0.0": {**main, "Tool.One": "1.0.0"},
            "all=5.0.0 -tools": {**main, "Extra": "5.0.0"},
            "all=5.0.0 -tools Tool.One=1.0.0": {**main, "Tool.One": "1.0.0", "Extra": "5.0.0"},
            "tools=1.0.0 -Tool.Two": {"Tool.One": "1.0.0"},
            "tools=1.0.0 small=1.0.0": {"Tool.One": "1.0.0", "Tool.Two": "1.0.0", "Extra": "1.0.0"},
            "tools=1.0.0 small=2.0.0 Tool.Two=3.0.0": {"Tool.One": "1.0.0", "Tool.Two": "3.0.0", "Extra": "2.0.0"},
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.select(text), expected)

    def test_a_mistake_in_the_selection_stops_before_the_feed(self):
        cases = {
            "": "empty",
            " , ": "empty",
            "Tool.Three=1.0.0": "Unknown package or group",
            "-Tool.Three tools=1.0.0": "Unknown package or group",
            "Tool.One": "Expected NAME=VERSION",
            "Tool.One=": "MAJOR.MINOR.PATCH",
            "Tool.One=v1.0.0": "MAJOR.MINOR.PATCH",
            "Tool.One=1.0": "MAJOR.MINOR.PATCH",
            "Tool.One=1.0.0+build": "MAJOR.MINOR.PATCH",
            "Tool.One=1.0.0-rc.01": "leading zeroes",
            "Tool.One=1.0.0 tool.one=1.0.0": "more than one version",
            "tools=1.0.0 small=2.0.0": "different versions",
            "Tool.One=1.0.0 -Tool.One": "both selected and excluded",
            "tools=1.0.0 -Extra": "no effect",
            "-Tool.One": "no effect",
            "tools=1.0.0 Tool.One=2.0.0 Tool.Two=2.0.0": "tools has no effect",
            "tools=1.0.0 -Tool.One -Tool.Two": "no effect",
            "all=1.0.0 -all": "Exclude each package",
            "all=1.0.0 -tools -tools": "Exclude each package",
            "Lib.One=5.0.0": "Release all packages of main",
            "main=5.0.0 -Lib.Two": "Release all packages of main",
            "main=5.0.0 Lib.Two=5.0.1": "Release all packages of main",
        }
        for text, message in cases.items():
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, message):
                self.select(text)
            with self.subTest(text=text), self.assertRaises(SystemExit):
                self.plan(f"--select={text}")
        self.read.assert_not_called()
        self.assertFalse(Path("plan.json").exists())

    def test_a_dependency_needs_the_same_version_without_a_group(self):
        self.write({"packages": CATALOG["packages"]})
        self.assertEqual(self.select("Lib.One=1.0.0"), {"Lib.One": "1.0.0"})
        for text in ("Lib.All=1.0.0 Lib.One=1.0.0", "all=1.0.0 Lib.One=1.0.1"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "Lib.All needs"):
                self.select(text)

    def test_invalid_package_files(self):
        package = {"A": {}, "B": {}}
        cases = [
            {}, [], {"packages": {}}, {"packages": package, "other": {}},
            {"packages": {"../A": {}}}, {"packages": {"A": {}, "a": {}}}, {"packages": {"All": {}}},
            {"packages": {"A": {"symbol": False}}}, {"packages": {"A": {"symbols": "false"}}},
            {"packages": {"A": {"dependencies": ["B"]}}}, {"packages": {"A": {"dependencies": [1]}}},
            {"packages": {"A": {"external": ["b"]}, "B": {}}}, {"packages": {"A": {"external": "B"}}},
            {"packages": {"A": {"dependencies": ["B"]}, "B": {"dependencies": ["A"]}}},
            {"packages": package, "groups": {"a": {"packages": ["B"]}}},
            {"packages": package, "groups": {"g": {"packages": ["C"]}}},
            {"packages": package, "groups": {"g": {"packages": ["A", "A"]}}},
            {"packages": package, "groups": {"g": {}}},
            {"packages": {"A": {"tag": "refs/v"}}}, {"packages": {"A": {"tag": ""}}},
        ]
        for catalog in cases:
            self.write(catalog)
            with self.subTest(catalog=catalog), self.assertRaises(ValueError):
                release_plan.read_catalog("packages.json")

    def test_a_repeated_key_cannot_replace_a_rule(self):
        Path("packages.json").write_text('{"packages": {"A": {"symbols": false}, "A": {}}}')
        with self.assertRaisesRegex(ValueError, "Repeated key"):
            release_plan.read_catalog("packages.json")

    def test_the_plan_never_replaces_a_file(self):
        with self.assertRaises(FileExistsError):
            release_plan.main(["--packages", "packages.json", "--select", "tools=1.0.0", "--output", "packages.json"])
        self.assertEqual(json.loads(Path("packages.json").read_text()), CATALOG)

    def plan(self, *options):
        Path("plan.json").unlink(missing_ok=True)
        release_plan.main(["--packages", "packages.json", *options, "--output", "plan.json"])

    def test_the_plan_shows_the_latest_versions(self):
        self.publish_fixture("Tool.One", "1.0.0", "1.1.0")
        self.plan("--select", "tools=1.2.0")
        summary = Path("summary").read_text()
        self.assertIn("| Tool.One | 1.2.0 | 1.1.0 |", summary)
        self.assertIn("| Tool.Two | 1.2.0 | new package |", summary)
        self.assertEqual(Path("output").read_text(), "published=false\n")
        first, second = release_plan.read_plan("plan.json", SHA)
        self.assertEqual(first, release_plan.Package("Tool.One", "1.2.0", False, (), (), "Tools/One.csproj", "Tool.One-v1.2.0"))
        self.assertEqual(second.id, "Tool.Two")

    def test_a_used_version_stops_a_manual_release(self):
        self.publish_fixture("Tool.One", "1.0.0-rc.1")
        with self.assertRaisesRegex(SystemExit, "already has Tool.One 1.0.0-RC.1"):
            self.plan("--select", "tools=1.0.0-RC.1")
        self.assertFalse(Path("plan.json").exists())

    def test_an_unreadable_feed_is_not_a_new_package(self):
        self.read.side_effect = HTTPError("url", 503, "Busy", {}, None)
        with self.assertRaisesRegex(SystemExit, "Cannot read"):
            self.plan("--select", "tools=1.0.0")

    def test_a_tag_conflict_stops_a_manual_release_before_publication(self):
        other = "b" * 40
        cases = [
            ("Tool.One=1.0.0", {"Tool.One-v1.0.0": other}, "Tool.One-v1.0.0 points at another commit"),
            ("main=5.0.0", {"v5.0.0": other}, "v5.0.0 points at another commit"),
            ("main=5.0.0", {"v4.0.0": SHA}, "Multiple version tags"),
            ("main=5.0.0", {"5.0": other}, "same NuGet identity"),
        ]
        for text, tags, message in cases:
            self.tags = {}
            self.plan("--select", text)
            self.archives()
            self.inspect()
            self.tags = tags
            for run in (lambda text=text: self.plan("--select", text),
                        lambda: release.main(["--plan", "plan.json", "--publish"])):
                self.stderr.truncate(0)
                with self.subTest(text=text, tags=tags), self.assertRaises(SystemExit):
                    run()
                self.assertIn(message, self.stderr.getvalue())
                if run.__defaults__:
                    self.tags = {}
                    self.plan("--select", text)
                    self.tags = tags
            for path in Path("packages").iterdir():
                path.unlink()
        self.tags = {"v4.0.0": other, "Tool.One-v1.0.0": SHA, "Tool.One-v0.9.0": SHA}
        self.plan("--select", "main=5.0.0 Tool.One=1.0.0")

    def release_event(self, tag="v5.0.0"):
        os.environ.update(GITHUB_EVENT_NAME="release", GITHUB_EVENT_PATH="event.json",
                          GITHUB_REF_NAME=tag, GITHUB_REF=f"refs/tags/{tag}")
        Path("event.json").write_text(json.dumps({
            "action": "published", "release": {"tag_name": tag, "draft": False, "prerelease": False}}))
        self.enterContext(patch("Sources.NuGet.release_context._require_unique_tag"))

    def test_a_github_release_gives_its_version_to_one_group(self):
        self.release_event()
        self.plan("--release", "main")
        packages = release_plan.read_plan("plan.json", SHA)
        self.assertEqual([(package.id, package.version) for package in packages],
                         [("Lib.One", "5.0.0"), ("Lib.Two", "5.0.0"), ("Lib.All", "5.0.0")])

    def test_a_github_release_after_a_manual_publication(self):
        self.release_event()
        names = CATALOG["groups"]["main"]["packages"]
        for name in names[:-1]:
            self.publish_fixture(name, "5.0.0")
        with self.assertRaisesRegex(SystemExit, "already has Lib.One 5.0.0, Lib.Two 5.0.0"):
            self.plan("--release", "main")
        self.publish_fixture(names[-1], "5.0.0", commit="b" * 40, symbols=False)
        with self.assertRaisesRegex(SystemExit, "another commit"):
            self.plan("--release", "main")
        self.publish_fixture(names[-1], "5.0.0", symbols=False)
        with self.assertRaisesRegex(SystemExit, "no symbols for Lib.All. Finish"):
            self.plan("--release", "main")
        self.publish_fixture(names[-1], "5.0.0")
        self.plan("--release", "main")
        self.assertEqual(Path("output").read_text(), "published=true\n")

    def archives(self, *, dependency="5.0.0", extra=None):
        """Create the files of the current plan."""
        folder = Path("packages")
        folder.mkdir(exist_ok=True)
        for package in release_plan.read_plan("plan.json", SHA):
            links = "".join(f'<dependency id="{name}" version="{dependency}"/>' for name in package.dependencies)
            links += '<dependency id="Other.Lib" version="13.0.1"/>' if package.id == "Lib.One" else ""
            links += f'<dependency id="{extra}" version="{package.version}"/>' if extra and not package.symbols else ""
            for suffix in ("nupkg", "snupkg")[:1 + package.symbols]:
                kind = '<packageTypes><packageType name="SymbolsPackage"/></packageTypes>' if suffix == "snupkg" else ""
                with ZipFile(folder / f"{package.id}.{package.version}.{suffix}", "w") as archive:
                    archive.writestr(f"{package.id}.nuspec", f"""
<package xmlns="urn:example"><metadata><id>{package.id}</id><version>{package.version}</version>
<repository commit="{SHA}"/>{kind}<dependencies><group>{links}</group></dependencies></metadata></package>""")

    def inspect(self):
        Path("output").unlink(missing_ok=True)
        release.main(["--plan", "plan.json"])
        os.environ.update(PACKAGE_DIGEST=Path("output").read_text().strip().removeprefix("digest="),
                          NUGET_API_KEY="fixture")

    def test_different_versions_leave_in_dependency_order(self):
        self.plan("--select", "main=5.0.0 Tool.One=1.0.1")
        self.archives()
        self.inspect()
        remote = {}

        def download(url, timeout):
            if url not in remote:
                raise HTTPError(url, 404, "Missing", {}, None)
            return io.BytesIO(remote[url])

        def upload(command):
            path = Path(command[3])
            uploads.append(path.name)
            name, version = next(item for item in versions.items() if path.name.startswith(f"{item[0]}.{item[1]}."))
            url = (f"https://www.nuget.org/api/v2/symbolpackage/{name}/{version}" if path.suffix == ".snupkg" else
                   f"https://api.nuget.org/v3-flatcontainer/{name}/{version}/{path.name}".lower())
            remote[url] = path.read_bytes()
            return subprocess.CompletedProcess(command, 0)

        uploads = []
        versions = {"Lib.One": "5.0.0", "Lib.Two": "5.0.0", "Lib.All": "5.0.0", "Tool.One": "1.0.1"}
        with patch.object(release, "urlopen", side_effect=download), \
                patch.object(release.subprocess, "run", side_effect=upload), patch.object(release.time, "sleep"):
            release.main(["--plan", "plan.json", "--publish"])
        self.assertEqual(uploads, [
            "Lib.One.5.0.0.nupkg", "Lib.Two.5.0.0.nupkg", "Tool.One.1.0.1.nupkg", "Lib.All.5.0.0.nupkg",
            "Lib.One.5.0.0.snupkg", "Lib.Two.5.0.0.snupkg", "Lib.All.5.0.0.snupkg"])

    def test_the_files_must_match_the_plan(self):
        self.plan("--select", "main=5.0.0 Tool.One=1.0.1")
        self.archives(dependency="4.0.0")
        with self.assertRaisesRegex(SystemExit, "package dependencies"):
            self.inspect()
        for name in ("Lib.One", "Unknown.Lib"):
            self.archives(extra=name)
            with self.subTest(name=name), self.assertRaisesRegex(SystemExit, "package dependencies.*Tool.One"):
                self.inspect()
        self.archives()
        self.inspect()
        extra = Path("packages/Tool.One.1.0.1.snupkg")
        extra.write_bytes(b"")
        with self.assertRaisesRegex(SystemExit, "one symbol package"):
            self.inspect()
        extra.unlink()
        Path("packages/Tool.One.1.0.1.nupkg").rename("packages/Tool.One.1.0.2.nupkg")
        with self.assertRaisesRegex(SystemExit, "one package"):
            self.inspect()

    def test_a_changed_plan_stops_publication(self):
        self.plan("--select", "Tool.One=1.0.1")
        self.archives()
        self.inspect()
        data = json.loads(Path("plan.json").read_text())
        data["packages"][0]["project"] = "Other.csproj"
        Path("plan.json").write_text(json.dumps(data))
        with self.assertRaisesRegex(SystemExit, "plan changed"):
            release.main(["--plan", "plan.json", "--publish"])

    def test_a_damaged_plan_stops_inspection(self):
        self.plan("--select", "Tool.One=1.0.1")
        self.archives()
        plan = json.loads(Path("plan.json").read_text())
        item, = plan["packages"]
        for packages in ([], [item, item], [dict(item, id="../Tool.One")], [dict(item, version="../1.0.1")],
                         [dict(item, version=None)], [dict(item, other=1)], [{}], None):
            Path("plan.json").write_text(json.dumps(dict(plan, packages=packages)))
            with self.subTest(packages=packages), self.assertRaises(SystemExit) as error:
                self.inspect()
            self.assertEqual(error.exception.code, 2)

    def test_a_plan_belongs_to_one_commit_and_one_event(self):
        self.plan("--select", "Tool.One=1.0.1")
        self.archives()
        self.release_event()
        with self.assertRaises(SystemExit):
            release.main(["--plan", "plan.json"])
        self.assertIn("different versions", self.stderr.getvalue())
        os.environ.update(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_SHA="b" * 40)
        with self.assertRaises(SystemExit):
            release.main(["--plan", "plan.json"])
        self.assertIn("another commit", self.stderr.getvalue())
        os.environ.update(GITHUB_EVENT_NAME="push", GITHUB_SHA=SHA)
        with self.assertRaises(SystemExit):
            release.main(["--plan", "plan.json"])
        self.assertIn("GitHub release event", self.stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
