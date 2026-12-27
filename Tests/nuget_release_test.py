"""Run both release profiles against local archives and an in-memory feed."""

from contextlib import chdir, redirect_stderr, redirect_stdout
from http.client import IncompleteRead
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

from Sources.NuGet import release


STEAM = ["--package", "SteamWebApiLib"]
ACOLYTE = ["--package", "Acolyte.CSharp", "--package", "Acolyte.FSharp", "--bundle", "Acolyte.NET"]
SHA = "a" * 40


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.dict(
            os.environ, GITHUB_SHA=SHA, GITHUB_OUTPUT="output", GITHUB_RUN_ID="42",
            GITHUB_EVENT_NAME="release", GITHUB_EVENT_PATH="event.json", clear=True,
        ))
        self.enterContext(patch("Sources.NuGet.release_context._require_unique_tag"))
        self.folder = Path("packages")
        self.folder.mkdir()
        self.remote = {}
        self.read = self.enterContext(patch.object(release, "urlopen", side_effect=self.download))
        self.push = self.enterContext(patch.object(release.subprocess, "run", side_effect=self.upload))
        self.now = 0
        self.attempt = 0
        self.enterContext(patch.object(release.time, "monotonic", new=lambda: self.now))
        self.enterContext(patch.object(release.time, "sleep", new=self.advance))

    def advance(self, seconds):
        self.assertGreater(seconds, 0)
        self.now += seconds
        self.assertLess(self.now, 7200)

    def fixtures(self, single=False, version=None):
        self.args = STEAM if single else ACOLYTE
        self.version = version or ("2.0.0" if single else "3.0.0")
        os.environ["GITHUB_REF_NAME"] = f"v{self.version}"
        os.environ["GITHUB_REF"] = f"refs/tags/v{self.version}"
        Path("event.json").write_text(json.dumps({
            "action": "published",
            "release": {"tag_name": f"v{self.version}", "draft": False, "prerelease": "-" in self.version},
        }))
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
                    url = f"https://www.nuget.org/api/v2/symbolpackage/{name}/{self.version.lower()}"
                self.urls[path] = url

    def archive(self, path, *, commit=SHA, version=None, identity=None, dependencies=None, groups=None):
        name = path.stem.removesuffix("." + self.version)
        package_type = ""
        if path.suffix == ".snupkg":
            package_type = '<packageTypes><packageType name="SymbolsPackage"/></packageTypes>'
        if dependencies is None and name == "Acolyte.NET":
            dependencies = [("Acolyte.CSharp", self.version), ("Acolyte.FSharp", self.version)]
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

    def slow_index(self, delays):
        """Hide each accepted file for its delay in seconds. Return the times of the pushes and of visibility."""
        visible = {}
        pushed = []

        def accept(command):
            path = Path(command[3])
            visible[self.urls[path]] = self.now + delays[self.paths.index(path)]
            pushed.append(self.now)
            return self.upload(command)

        def delayed(url, timeout):
            if url in visible and self.now < visible[url]:
                raise HTTPError(url, 404, "Pending", {}, None)
            return self.download(url, timeout)

        self.push.side_effect = accept
        self.read.side_effect = delayed
        return pushed, visible

    def inspect(self):
        release.main(self.args)
        self.read.assert_not_called()
        self.push.assert_not_called()
        key, digest = Path("output").read_text().strip().split("=")
        self.assertEqual(key, "digest")
        os.environ.update(PACKAGE_DIGEST=digest, NUGET_API_KEY="fixture")

    def publish(self, *options):
        self.attempt += 1
        os.environ["GITHUB_RUN_ATTEMPT"] = str(self.attempt)
        release.main([*self.args, "--publish", *options])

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

    def test_repair_only_missing_symbol(self):
        self.fixtures()
        self.inspect()
        for path in self.paths:
            if path != self.paths[4]:
                self.remote[self.urls[path]] = path.read_bytes()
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
                    with self.assertRaisesRegex(SystemExit, "package dependencies"):
                        release.main(self.args)
                    self.archive(path)

    def test_invalid_inputs_stop_before_inspection(self):
        self.fixtures(single=True)
        for args in (["--package", "../Library"], [*STEAM, "--bundle", "steamwebapilib"], [*STEAM, "--pub"]):
            with self.subTest(args=args), self.assertRaises(SystemExit) as error:
                release.main(args)
            self.assertEqual(error.exception.code, 2)
        os.environ["GITHUB_REF_NAME"] = "v2.0.1"
        with self.assertRaises(SystemExit) as error:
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
                with self.assertRaisesRegex(SystemExit, "package dependencies"):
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
        os.environ["NUGET_API_KEY"] = "fixture"
        self.publish()
        self.assertEqual(self.uploads(), self.paths)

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
        with self.assertRaisesRegex(SystemExit, "did not index"):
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
        self.assertEqual(self.uploads(), self.paths)
        with self.assertRaisesRegex(SystemExit, "did not index"):
            self.publish()
        self.assertEqual(self.uploads(), self.paths)

    def test_slow_prerelease_groups_share_the_wait_and_preserve_order(self):
        self.fixtures(version="3.1.0-RC.1")
        self.urls[self.paths[0]] = (
            "https://api.nuget.org/v3-flatcontainer/acolyte.csharp/3.1.0-rc.1/acolyte.csharp.3.1.0-rc.1.nupkg"
        )
        self.urls[self.paths[3]] = "https://www.nuget.org/api/v2/symbolpackage/Acolyte.CSharp/3.1.0-rc.1"
        self.inspect()
        pushed, visible = self.slow_index([600, 480, 420, 360, 540, 600])
        self.publish()
        self.assertEqual(self.uploads(), self.paths)
        self.assertLess(pushed[1], visible[self.urls[self.paths[0]]])
        self.assertGreaterEqual(pushed[2], max(visible[self.urls[p]] for p in self.paths[:2]))
        self.assertGreaterEqual(pushed[3], visible[self.urls[self.paths[2]]])
        self.assertGreaterEqual(self.now, max(visible.values()))
        self.assertLess(self.now, 45 * 60)
        self.push.reset_mock()
        self.publish()
        self.push.assert_not_called()

    def test_twenty_minutes_of_indexing_in_every_group_fit_in_one_run(self):
        self.fixtures()
        self.inspect()
        self.slow_index([20 * 60] * 6)
        self.publish()
        self.assertEqual(self.uploads(), self.paths)

    def test_prerelease_bundle_rejects_stable_dependency_and_wrong_case(self):
        self.fixtures(version="3.1.0-preview.7")
        for path in (self.paths[2], self.paths[5]):
            for version in ("3.1.0", "3.1.0-Preview.7", "3.1.0-preview.7+other"):
                with self.subTest(path=path, version=version):
                    self.archive(path, dependencies=[("Acolyte.CSharp", self.version), ("Acolyte.FSharp", version)])
                    with self.assertRaisesRegex(SystemExit, "package dependencies"):
                        release.main(self.args)
                    self.archive(path)

    def test_temporary_absence_does_not_hide_last_symbol_conflict(self):
        self.fixtures(version="3.1.0-beta.2")
        self.inspect()
        last = self.urls[self.paths[-1]]
        self.remote[last] = self.paths[0].read_bytes()
        failures = iter([404, 429, 404, 503, 404])

        def intermittent(url, timeout):
            if url == last and (code := next(failures, None)):
                raise HTTPError(url, code, "Temporary", {}, None)
            return self.download(url, timeout)

        self.read.side_effect = intermittent
        with self.assertRaisesRegex(SystemExit, "different contents"):
            self.publish()
        self.push.assert_not_called()
        self.assertGreater(self.now, 0)

    def test_retry_after_lost_reply_waits_for_visibility_before_any_write(self):
        self.fixtures(version="3.1.0-beta.2")
        self.inspect()
        first = self.paths[0]

        def interrupted(command):
            self.upload(command)
            raise ConnectionResetError

        self.push.side_effect = interrupted
        with self.assertRaises(ConnectionResetError):
            self.publish()
        ready = self.now + 8 * 60

        def delayed(url, timeout):
            if url == self.urls[first] and self.now < ready:
                raise HTTPError(url, 404, "Pending", {}, None)
            return self.download(url, timeout)

        def resumed(command):
            self.assertGreaterEqual(self.now, ready)
            return self.upload(command)

        self.read.side_effect = delayed
        self.push.side_effect = resumed
        self.publish()
        self.assertEqual(self.uploads(), self.paths)

    def test_missing_or_unrelated_recovery_journal_stops_publication(self):
        self.fixtures(single=True)
        self.inspect()
        self.attempt = 1
        with self.assertRaisesRegex(SystemExit, "Restore"):
            self.publish()
        self.attempt = 0
        self.read.side_effect = HTTPError("url", 403, "", {}, None)
        with self.assertRaises(HTTPError):
            self.publish()
        os.environ["GITHUB_RUN_ID"] = "43"
        with self.assertRaisesRegex(SystemExit, "journal does not match"):
            self.publish()
        self.push.assert_not_called()

    def test_no_new_write_at_key_deadline_and_retry_with_fresh_key(self):
        self.fixtures()
        self.inspect()

        def stalled(command):
            result = self.upload(command)
            # The next file needs two 15-second pauses to establish absence.
            self.now = 50 * 60 - 30
            return result

        self.push.side_effect = stalled
        with self.assertRaisesRegex(SystemExit, "fresh key"):
            self.publish()
        self.assertEqual(self.now, 50 * 60)
        self.assertEqual(self.uploads(), self.paths[:1])
        self.push.side_effect = self.upload
        self.publish()
        self.assertEqual(self.uploads(), self.paths)

    def test_two_very_slow_groups_leave_the_symbols_to_a_retry(self):
        self.fixtures()
        self.inspect()
        self.slow_index([28 * 60] * 6)
        with self.assertRaisesRegex(SystemExit, "fresh key"):
            self.publish()
        self.assertEqual(self.uploads(), self.paths[:3])
        self.publish()
        self.assertEqual(self.uploads(), self.paths)

    def skipped_report(self, attempt, **changes):
        job = dict(
            name="publish", run_id=42, run_attempt=attempt, head_sha=SHA, status="completed",
            steps=[dict(name="Publish missing packages", status="completed", conclusion="skipped")],
        )
        report = Path(f"jobs-{attempt}.json")
        report.write_text(json.dumps({"jobs": [job | changes], "total_count": 1}))
        return str(report)

    def test_skipped_attempt_preserves_prior_uncertain_upload(self):
        self.fixtures()
        self.inspect()
        self.push.side_effect = ConnectionResetError
        with self.assertRaises(ConnectionResetError):
            self.publish()
        self.attempt = 2
        with self.assertRaisesRegex(SystemExit, "Restore"):
            self.publish()
        self.attempt = 2
        self.push.side_effect = self.upload
        first = self.paths[0]
        ready = self.now + 8 * 60

        def delayed(url, timeout):
            if url == self.urls[first] and self.now >= ready:
                return io.BytesIO(first.read_bytes())
            return self.download(url, timeout)

        self.read.side_effect = delayed
        self.publish("--skipped-jobs", self.skipped_report(2))
        self.assertEqual(self.uploads(), self.paths)

    def test_skipped_job_without_steps_allows_the_first_upload(self):
        self.fixtures(single=True)
        self.inspect()
        self.attempt = 1
        self.publish("--skipped-jobs", self.skipped_report(1, conclusion="skipped", steps=[]))
        self.assertEqual(self.uploads(), self.paths)

    def test_skipped_job_does_not_clear_an_earlier_attempt(self):
        self.fixtures(single=True)
        self.inspect()
        self.push.side_effect = ConnectionResetError
        with self.assertRaises(ConnectionResetError):
            self.publish()
        self.attempt = 2
        self.push.side_effect = self.upload
        with self.assertRaisesRegex(SystemExit, "did not index"):
            self.publish("--skipped-jobs", self.skipped_report(2, conclusion="skipped", steps=[]))
        self.assertEqual(self.uploads(), self.paths[:1])

    def test_partial_or_ambiguous_jobs_report_cannot_prove_a_skip(self):
        self.fixtures(single=True)
        self.inspect()
        report = Path(self.skipped_report(1, conclusion="skipped", steps=[]))
        job, = json.loads(report.read_bytes())["jobs"]
        for jobs in ([job], [job, job]):
            self.attempt = 1
            report.write_text(json.dumps({"jobs": jobs, "total_count": 2}))
            with self.subTest(jobs=jobs), self.assertRaisesRegex(SystemExit, "skipped"):
                self.publish("--skipped-jobs", str(report))
        self.read.assert_not_called()
        self.push.assert_not_called()

    def test_job_skip_requires_complete_matching_evidence(self):
        self.fixtures(single=True)
        self.inspect()
        ran = dict(name="Publish missing packages", status="completed", conclusion="success")
        for change in (
            dict(conclusion="cancelled"), dict(conclusion="failure"), dict(conclusion="success"),
            dict(status="in_progress"), dict(run_id=43), dict(run_attempt=2), dict(head_sha="0" * 40),
            dict(name="build"), dict(steps=[ran]), dict(steps=None),
        ):
            self.attempt = 1
            report = self.skipped_report(1, **({"conclusion": "skipped", "steps": []} | change))
            with self.subTest(change=change), self.assertRaisesRegex(SystemExit, "skipped"):
                self.publish("--skipped-jobs", report)
        self.push.assert_not_called()
        self.read.assert_not_called()

    def test_only_complete_skip_evidence_for_this_attempt_can_bridge_a_gap(self):
        self.fixtures(single=True)
        self.inspect()
        failed = dict(name="Publish missing packages", status="completed", conclusion="failure")
        for change in (dict(run_id=43), dict(run_attempt=2), dict(run_attempt=True), dict(head_sha="0" * 40),
                       dict(steps=[]), dict(steps=[failed]), dict(name="build")):
            self.attempt = 1
            with self.subTest(change=change), self.assertRaisesRegex(SystemExit, "skipped"):
                self.publish("--skipped-jobs", self.skipped_report(1, **change))
        self.push.assert_not_called()
        self.read.assert_not_called()
        self.attempt = 2
        self.publish("--skipped-jobs", self.skipped_report(2), "--skipped-jobs", self.skipped_report(1))
        self.assertEqual(self.uploads(), self.paths)
        with self.assertRaisesRegex(SystemExit, "existing journal"):
            self.publish("--skipped-jobs", self.skipped_report(3))

    def test_late_conflict_during_indexing_is_fatal(self):
        self.fixtures(single=True)
        self.inspect()

        def replaced(command):
            result = self.upload(command)
            self.remote[self.urls[self.paths[0]]] = self.paths[-1].read_bytes()
            return result

        self.push.side_effect = replaced
        with self.assertRaisesRegex(SystemExit, "different contents"):
            self.publish()
        self.assertEqual(self.uploads(), self.paths[:1])

    def test_conflict_then_persistent_404_never_allows_upload(self):
        self.fixtures()
        self.inspect()
        self.remote[self.urls[self.paths[-1]]] = self.paths[0].read_bytes()
        with self.assertRaisesRegex(SystemExit, "different contents"):
            self.publish()
        self.remote.clear()
        for _ in range(2):
            with self.assertRaisesRegex(SystemExit, "did not index"):
                self.publish()
        self.push.assert_not_called()

    def test_journal_failure_is_not_a_retryable_network_error(self):
        self.fixtures(single=True)
        self.inspect()
        self.remote[self.urls[self.paths[0]]] = self.paths[0].read_bytes()
        with patch.object(os, "fsync", side_effect=OSError("disk full")), self.assertRaisesRegex(OSError, "disk full"):
            self.publish()
        self.push.assert_not_called()

    def test_cannot_drop_bundle_role_after_inspection(self):
        self.fixtures()
        self.inspect()
        self.args = [*ACOLYTE[:-2], "--package", "Acolyte.NET"]
        with self.assertRaisesRegex(SystemExit, "changed"):
            self.publish()
        self.read.assert_not_called()
        self.push.assert_not_called()

    def test_partial_download_then_404_is_not_absence(self):
        self.fixtures(single=True)
        self.inspect()
        original = self.urls[self.paths[0]]
        attempts = 0

        def interrupted(url, timeout):
            nonlocal attempts
            if url == original:
                attempts += 1
                if attempts == 1:
                    return io.BytesIO(b"cut archive")
                if attempts > 9:
                    return io.BytesIO(self.paths[0].read_bytes())
            return self.download(url, timeout)

        self.read.side_effect = interrupted
        self.publish()
        self.assertEqual(self.uploads(), self.paths[1:])
