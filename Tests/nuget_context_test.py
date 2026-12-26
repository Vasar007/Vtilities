"""Use only local event files and Git repositories with no remote."""

from contextlib import chdir
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from Sources.NuGet.release_context import release_version, require_available_tag


class ReleaseContextTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch.dict(os.environ))
        for key in list(os.environ):
            if key.startswith("GIT_"):
                del os.environ[key]
        os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                          GITHUB_EVENT_NAME="release", GITHUB_EVENT_PATH="event.json")
        self.git("init", "--quiet")
        self.commit = self.new_commit()

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args], text=True
        ).strip()

    def new_commit(self):
        self.git("commit", "--quiet", "--allow-empty", "-m", "Build package")
        return self.git("rev-parse", "HEAD")

    def event(self, tag, *, action="published", draft=False, prerelease=False):
        os.environ.update(GITHUB_REF_NAME=tag, GITHUB_REF=f"refs/tags/{tag}")
        payload = {"action": action, "release": {"tag_name": tag, "draft": draft, "prerelease": prerelease}}
        Path("event.json").write_text(json.dumps(payload), encoding="utf-8")

    def test_published_versions_keep_the_spelling_used_by_the_build(self):
        for suffix in ("", "-alpha", "-beta.2", "-rc.1", "-preview.7", "-RC.0", "-04x.X-3", "--", "-other.abc"):
            with self.subTest(suffix=suffix):
                version = "3.1.0" + suffix
                self.event("v" + version, prerelease=bool(suffix))
                commit = self.new_commit()
                self.git("tag", "v" + version)
                self.assertEqual(release_version(commit), version)

    def test_annotated_tag_and_branch_with_the_same_name(self):
        self.event("v1.0.0")
        self.git("tag", "-a", "v1.0.0", "-m", "Version one")
        self.git("branch", "v1.0.0")
        self.assertEqual(release_version(self.commit), "1.0.0")

    def test_only_a_published_release_can_select_the_tag(self):
        self.git("tag", "v1.0.0")
        self.event("v1.0.0")
        with patch.dict(os.environ, GITHUB_EVENT_NAME="push"), self.assertRaisesRegex(ValueError, "release event"):
            release_version(self.commit)
        for override in (dict(action="created"), dict(action="released"), dict(draft=True), dict(draft=0)):
            with self.subTest(override=override), self.assertRaisesRegex(ValueError, "published"):
                self.event("v1.0.0", **override)
                release_version(self.commit)
        for ref in (dict(GITHUB_REF="refs/heads/v1.0.0"), dict(GITHUB_REF_NAME="v2.0.0")):
            self.event("v1.0.0")
            with self.subTest(ref=ref), patch.dict(os.environ, **ref), self.assertRaisesRegex(ValueError, "ref"):
                release_version(self.commit)

    def test_release_flag_must_be_boolean_and_match_the_tag(self):
        for tag, flag in (("v1.0.0", True), ("v1.0.0-alpha", False), ("v1.0.0", 0), ("v1.0.0-alpha", "true")):
            with self.subTest(tag=tag, flag=flag), self.assertRaisesRegex(ValueError, "flag"):
                self.event(tag, prerelease=flag)
                release_version(self.commit)

    def test_a_missing_or_malformed_payload_cannot_authorize_publication(self):
        self.event("v1.0.0")
        self.git("tag", "v1.0.0")
        for content in ("{", "{}", '{"release":null}'):
            with self.subTest(content=content), self.assertRaisesRegex(ValueError, "release event"):
                Path("event.json").write_text(content, encoding="utf-8")
                release_version(self.commit)
        Path("event.json").unlink()
        with self.assertRaisesRegex(ValueError, "release event"):
            release_version(self.commit)

    def test_git_abbreviations_and_ref_expressions_are_not_commit_ids(self):
        self.event("v1.0.0")
        self.git("tag", "v1.0.0")
        for commit in (self.commit[:12], "HEAD", "v1.0.0^{}", "0" * 39 + "g"):
            with self.subTest(commit=commit), self.assertRaisesRegex(ValueError, "SHA"):
                release_version(commit)

    def test_invalid_or_ambiguous_versions_fail_before_git(self):
        for tag in (
            "1.0.0", "V1.0.0", "v1.2", "v1.2.3.0", "v1.0.0+build", "v1.0.0-alpha+build",
            "v01.0.0", "v1.01.0", "v1.2.03", "v1.0.0-01", "v1.0.0-rc.001", "v1.0.0-a.b.00",
            "v1.0.0-", "v1.0.0-.a", "v1.0.0-a.", "v1.0.0-a..b", "v1.0.0-a_b", "v1.0.0-α",
            "v1.0.0-a/b", "v1.0.0-rc\n", "v1.2.3-rc.lock", "v2147483648.0.0", "v1.0.0-" + "x" * 59,
        ):
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, "Expected MAJOR|Expected a v|leading zeroes"):
                self.event(tag, prerelease="-" in tag)
                release_version(self.commit)

    def test_exact_package_version_limits(self):
        version = "2147483647.0.0-" + "x" * 49
        self.assertEqual(len(version), 64)
        self.event("v" + version, prerelease=True)
        self.git("tag", "v" + version)
        self.assertEqual(release_version(self.commit), version)

    def test_tag_name_must_be_text(self):
        self.event("v1.0.0")
        payload = json.loads(Path("event.json").read_bytes())
        payload["release"]["tag_name"] = 100
        Path("event.json").write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Expected a v tag"):
            release_version(self.commit)

    def test_tag_on_another_commit_or_a_wrong_checkout_stops_inspection(self):
        self.event("v1.0.0")
        self.git("tag", "v1.0.0")
        current = self.new_commit()
        with self.assertRaisesRegex(ValueError, "exact release tag"):
            release_version(current)
        with self.assertRaisesRegex(ValueError, "full checkout"):
            release_version(self.commit)

    def test_shallow_history_cannot_rule_out_aliases(self):
        self.event("v1.0.0")
        self.git("tag", "v1.0.0")
        Path(".git/shallow").write_bytes((self.commit + "\n").encode())
        with self.assertRaisesRegex(ValueError, "full checkout"):
            release_version(self.commit)

    def test_a_checkout_without_tags_must_have_the_full_history(self):
        require_available_tag("v1.0.0", self.commit)
        Path(".git/shallow").write_bytes((self.commit + "\n").encode())
        with self.assertRaisesRegex(ValueError, "full checkout"):
            require_available_tag("v1.0.0", self.commit)

    def test_other_version_on_the_same_commit_is_ambiguous(self):
        self.event("v1.0.0")
        self.git("tag", "v1.0.0")
        self.git("tag", "-a", "V2.0.0-rc.1", "-m", "Release candidate")
        with self.assertRaisesRegex(ValueError, "Multiple version tags"):
            release_version(self.commit)

    def test_old_tags_cannot_alias_the_new_version(self):
        old = self.commit
        current = self.new_commit()
        self.event("v1.0.0-RC.1", prerelease=True)
        self.git("tag", "v1.0.0-RC.1")
        # Packed refs allow Git to store case variants on Windows.
        self.git("pack-refs", "--all")
        for alias in ("v1.0.0-RC.1+build", "v01.0.0-RC.1", "v1.0.0.0-RC.1", "v1.0.0-rc.1"):
            with self.subTest(alias=alias):
                self.git("tag", alias, old)
                with self.assertRaisesRegex(ValueError, "same NuGet identity"):
                    release_version(current)
                self.git("tag", "-d", alias)
