"""Run both release profiles against local archives and an in-memory feed."""

from contextlib import chdir, redirect_stderr, redirect_stdout
from http.client import IncompleteRead
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from zipfile import ZipFile

from Sources.NuGet import release


STEAM = ["--package", "SteamWebApiLib"]
ACOLYTE = ["--package", "Acolyte.CSharp", "--package", "Acolyte.FSharp", "--bundle", "Acolyte.NET"]
SHA = "a" * 40


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.dict(os.environ, GITHUB_SHA=SHA, GITHUB_OUTPUT="output", clear=True))
        self.folder = Path("packages")
        self.folder.mkdir()
        self.remote = {}
        self.read = self.enterContext(patch.object(release, "urlopen", side_effect=self.download))
        self.push = self.enterContext(patch.object(release.subprocess, "run", side_effect=self.upload))
        self.enterContext(patch.object(release.time, "sleep"))

    def fixtures(self, single=False):
        self.args = STEAM if single else ACOLYTE
        self.version = "2.0.0" if single else "3.0.0"
        os.environ["GITHUB_REF_NAME"] = f"v{self.version}"
        names = ["SteamWebApiLib"] if single else ["Acolyte.CSharp", "Acolyte.FSharp", "Acolyte.NET"]
        self.paths = []
        self.urls = {}
        for suffix in ("nupkg", "snupkg"):
            for name in names:
                path = self.folder / f"{name}.{self.version}.{suffix}"
                self.paths.append(path)
                self.archive(path)
                if suffix == "nupkg":
                    url = f"https://api.nuget.org/v3-flatcontainer/{name}/{self.version}/{path.name}".lower()
                else:
                    url = f"https://www.nuget.org/api/v2/symbolpackage/{name}/{self.version}"
                self.urls[path] = url

    def archive(self, path, *, commit=SHA, version=None, identity=None, dependencies=None, groups=None):
        name = path.stem.removesuffix("." + self.version)
        package_type = ""
        if path.suffix == ".snupkg":
            package_type = '<packageTypes><packageType name="SymbolsPackage"/></packageTypes>'
        if dependencies is None and name == "Acolyte.NET":
            dependencies = [("Acolyte.CSharp", "3.0.0"), ("Acolyte.FSharp", "3.0.0")]
        links = "".join(f'<dependency id="{key}" version="{v}"/>' for key, v in dependencies or [])
        if groups is None:
            groups = f"<group>{links}</group>"
        with ZipFile(path, "w") as archive:
            archive.writestr(f"{name}.nuspec", f"""
<package xmlns="urn:example"><metadata>
<id>{identity or name}</id><version>{version or self.version}</version>
<repository commit="{commit}"/>{package_type}
<dependencies>{groups}</dependencies>
</metadata></package>""")

    def download(self, url, timeout):
        if url not in self.urls.values():
            self.fail(f"Unexpected URL {url}")
        if url not in self.remote:
            raise HTTPError(url, 404, "Missing", {}, None)
        return io.BytesIO(self.remote[url])

    def upload(self, command):
        path = Path(command[3])
        self.assertEqual(command[:3], ["dotnet", "nuget", "push"])
        self.assertEqual(command[-4:], ["--source", "https://api.nuget.org/v3/index.json", "--api-key", "fixture"])
        self.assertEqual("--no-symbols" in command, path.suffix == ".nupkg")
        self.assertNotIn("--skip-duplicate", command)
        self.assertNotIn(self.urls[path], self.remote)
        self.remote[self.urls[path]] = path.read_bytes()
        return subprocess.CompletedProcess(command, 0)

    def inspect(self):
        release.main(self.args)
        self.read.assert_not_called()
        self.push.assert_not_called()
        key, digest = Path("output").read_text().strip().split("=")
        self.assertEqual(key, "digest")
        os.environ.update(PACKAGE_DIGEST=digest, NUGET_API_KEY="fixture")

    def publish(self):
        release.main([*self.args, "--publish"])

    def uploads(self):
        return [Path(call.args[0][3]) for call in self.push.call_args_list]

    def test_single_pair_then_signed_rerun(self):
        self.fixtures(single=True)
        self.inspect()
        self.publish()
        self.assertEqual(self.uploads(), self.paths)
        url = self.urls[self.paths[0]]
        signed = io.BytesIO(self.remote[url])
        with ZipFile(signed, "a") as archive:
            archive.writestr(".signature.p7s", b"repository signature")
        self.remote[url] = signed.getvalue()
        self.push.reset_mock()
        self.publish()
        self.push.assert_not_called()

    def test_all_libraries_before_symbols_then_repair_only_missing_symbol(self):
        self.fixtures()
        self.inspect()
        self.publish()
        self.assertEqual(self.uploads(), self.paths)
        del self.remote[self.urls[self.paths[4]]]
        self.push.reset_mock()
        self.publish()
        self.assertEqual(self.uploads(), [self.paths[4]])

    def test_conflict_on_last_symbol_prevents_first_upload(self):
        self.fixtures()
        self.inspect()
        self.remote[self.urls[self.paths[-1]]] = self.paths[0].read_bytes()
        with self.assertRaisesRegex(SystemExit, "different contents"):
            self.publish()
        self.push.assert_not_called()

    def test_changed_bytes_after_inspection_prevent_network_access(self):
        self.fixtures(single=True)
        self.inspect()
        with ZipFile(self.paths[-1], "a") as archive:
            archive.writestr("extra", b"changed")
        with self.assertRaisesRegex(SystemExit, "changed"):
            self.publish()
        self.read.assert_not_called()
        self.push.assert_not_called()

    def test_invalid_archive_sets(self):
        self.fixtures(single=True)
        library, symbols = self.paths
        symbols.unlink()
        with self.assertRaisesRegex(SystemExit, "symbol package"):
            release.main(self.args)
        symbols.write_bytes(library.read_bytes())
        with self.assertRaisesRegex(SystemExit, "package type"):
            release.main(self.args)
        self.archive(symbols)
        (self.folder / "other.nupkg").touch()
        with self.assertRaisesRegex(SystemExit, "symbol package"):
            release.main(self.args)

    def test_wrong_identity_or_commit_in_either_archive(self):
        self.fixtures(single=True)
        for path in self.paths:
            for change in (dict(identity="Other"), dict(version="2.1.0"), dict(commit="0" * 40)):
                with self.subTest(path=path, change=change):
                    self.archive(path, **change)
                    with self.assertRaisesRegex(SystemExit, "identity|commit"):
                        release.main(self.args)
                    self.archive(path)

    def test_bundle_dependencies_in_both_manifests(self):
        self.fixtures()
        for path in (self.paths[2], self.paths[5]):
            for second in ([], [("Acolyte.Other", "3.0.0")], [("Acolyte.FSharp", "2.0.0")]):
                with self.subTest(path=path, second=second):
                    self.archive(path, dependencies=[("Acolyte.CSharp", "3.0.0"), *second])
                    with self.assertRaisesRegex(SystemExit, "bundle dependencies"):
                        release.main(self.args)
                    self.archive(path)

    def test_invalid_inputs_stop_before_inspection(self):
        self.fixtures(single=True)
        for args in (["--package", "../Library"], [*STEAM, "--bundle", "steamwebapilib"], [*STEAM, "--pub"]):
            with self.subTest(args=args), self.assertRaises(SystemExit) as error:
                release.main(args)
            self.assertEqual(error.exception.code, 2)
        for tag in ("2.0.0", "v2.0.0-rc", "v02.0.0"):
            os.environ["GITHUB_REF_NAME"] = tag
            with self.subTest(tag=tag), self.assertRaises(SystemExit) as error:
                release.main(self.args)
            self.assertEqual(error.exception.code, 2)

    def test_each_target_needs_both_dependencies(self):
        self.fixtures()
        csharp = '<dependency id="Acolyte.CSharp" version="3.0.0"/>'
        fsharp = '<dependency id="Acolyte.FSharp" version="3.0.0"/>'
        for path in (self.paths[2], self.paths[5]):
            with self.subTest(path=path):
                self.archive(path, groups=f'<group targetFramework="net10.0">{csharp}</group>'
                                          f'<group targetFramework="net11.0">{fsharp}</group>')
                with self.assertRaisesRegex(SystemExit, "bundle dependencies"):
                    release.main(self.args)
                self.archive(path, groups=f'<group targetFramework="net10.0">{csharp}{fsharp}</group>'
                                          f'<group targetFramework="net11.0">{csharp}{fsharp}</group>')
        self.inspect()

    def test_missing_key_stops_before_preflight(self):
        self.fixtures(single=True)
        self.inspect()
        del os.environ["NUGET_API_KEY"]
        with self.assertRaisesRegex(SystemExit, "NUGET_API_KEY"):
            self.publish()
        self.read.assert_not_called()
        self.push.assert_not_called()

    def test_retry_only_reads_after_successful_push(self):
        self.fixtures(single=True)
        self.inspect()
        failures = iter([HTTPError("url", 503, "", {}, None), IncompleteRead(b""), b"cut zip"])

        def interrupted(url, timeout):
            failure = next(failures, None) if self.remote else None
            if isinstance(failure, Exception):
                raise failure
            if failure:
                return io.BytesIO(failure)
            return self.download(url, timeout)

        self.read.side_effect = interrupted
        self.publish()
        self.assertEqual(self.uploads(), self.paths)

    def test_forbidden_read_after_push_stops_the_release(self):
        self.fixtures(single=True)
        self.inspect()

        def denied(url, timeout):
            if self.remote:
                raise HTTPError(url, 403, "", {}, None)
            return self.download(url, timeout)

        self.read.side_effect = denied
        with self.assertRaises(HTTPError):
            self.publish()
        self.assertEqual(self.uploads(), self.paths[:1])

    def test_failed_preflight_is_not_a_missing_package(self):
        self.fixtures(single=True)
        self.inspect()
        self.read.side_effect = HTTPError("url", 503, "Unavailable", {}, None)
        with self.assertRaises(HTTPError):
            self.publish()
        self.push.assert_not_called()

    def test_lost_push_reply_stops_until_explicit_retry(self):
        self.fixtures()
        self.inspect()

        def lost_reply(command):
            self.upload(command)
            return subprocess.CompletedProcess(command, 1)

        self.push.side_effect = lost_reply
        with self.assertRaisesRegex(SystemExit, "Push failed"):
            self.publish()
        self.assertEqual(self.uploads(), self.paths[:1])
        self.push.side_effect = self.upload
        self.publish()
        self.assertEqual(self.uploads(), self.paths)

    def test_unindexed_symbol_stops_without_another_push(self):
        self.fixtures()
        self.inspect()

        def slow_symbols(command):
            result = self.upload(command)
            if Path(command[3]).suffix == ".snupkg":
                self.remote.pop(self.urls[Path(command[3])])
            return result

        self.push.side_effect = slow_symbols
        with self.assertRaisesRegex(SystemExit, "did not index"):
            self.publish()
        self.assertEqual(self.uploads(), self.paths[:4])
