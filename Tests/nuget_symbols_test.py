"""Compile a consumer and test the file-based verifier without a package feed."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


VERIFIER = Path(__file__).resolve().parents[1] / "Sources/NuGet/VerifySymbols.cs"
REPOSITORY = "example/Library"


class SymbolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.repo = root / "consumer"
        cls.repo.mkdir()
        cls.tool = shutil.copy(VERIFIER, root)
        cls.env = dict(
            os.environ,
            DOTNET_CLI_TELEMETRY_OPTOUT="1",
            DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="true",
            DOTNET_NOLOGO="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GITHUB_REPOSITORY=REPOSITORY,
            TMP=str(root),
            TEMP=str(root),
            TMPDIR=str(root),
        )
        (root / "NuGet.Config").write_text(
            "<configuration><packageSources><clear/></packageSources></configuration>",
            encoding="utf-8",
        )

        def run(*command):
            result = subprocess.run(command, cwd=cls.repo, env=cls.env, text=True, stdout=subprocess.PIPE)
            if result.returncode:
                raise RuntimeError(f"{command} failed\n{result.stdout}")
            return result.stdout.strip()

        major = run("dotnet", "--version").split(".")[0]
        (cls.repo / "Library.csproj").write_text(f"""
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net{major}.0</TargetFramework>
    <ContinuousIntegrationBuild>true</ContinuousIntegrationBuild>
    <EmbedUntrackedSources>true</EmbedUntrackedSources>
    <IncludeSymbols>true</IncludeSymbols>
    <SymbolPackageFormat>snupkg</SymbolPackageFormat>
  </PropertyGroup>
  <ItemGroup>
    <EmbeddedFiles Include="Extra.cs" Condition="Exists('Extra.cs')" />
  </ItemGroup>
</Project>
""", encoding="utf-8")
        cls.source = cls.repo / "Library.cs"
        cls.source.write_bytes(b"public class Library { public int Value => 1; }\n")
        (cls.repo / ".gitignore").write_bytes(b"bin/\nobj/\n")
        run("git", "init", "-q")
        run("git", "remote", "add", "origin", f"https://github.com/{REPOSITORY}.git")
        run("git", "add", "Library.cs", "Library.csproj", ".gitignore")
        run(
            "git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
            "commit", "-m", "Build the fixture",
        )
        cls.env["GITHUB_SHA"] = run("git", "rev-parse", "HEAD")
        run("git", "tag", "v3.1.0-RC.1")
        run("dotnet", "pack", "-c", "Release", "-o", "packages", "-p:Version=3.1.0-RC.1")
        run("dotnet", "pack", "-c", "Release", "-o", "library")
        run(
            "dotnet", "pack", "-c", "Release", "-o", "bundle",
            "-p:AssemblyName=Bundle", "-p:EnableDefaultCompileItems=false",
        )
        cls.original = cls.source.read_bytes()
        cls.modified = b"public class Library { public int Value => 123; }\n"
        cls.source.write_bytes(cls.modified)
        run("dotnet", "pack", "-c", "Release", "-o", "modified")
        cls.source.write_bytes(cls.original)
        extra = cls.repo / "Extra.cs"
        extra.write_bytes(b"public class Extra { public int Value => 2; }\n")
        run("dotnet", "pack", "-c", "Release", "-o", "extra")
        extra.unlink()
        cls.library, = (cls.repo / "library").glob("*.nupkg")
        cls.symbols = cls.library.with_suffix(".snupkg")

    def verify(self, folder="library", *options, **env):
        return subprocess.run(
            ["dotnet", "run", "--file", self.tool, "--", folder, *options],
            cwd=self.repo, env=self.env | env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )

    def rejected(self, message, *args, **env):
        result = self.verify(*args, **env)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stdout)

    def test_tracked_source(self):
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_release_cli_inspects_the_actual_prerelease_pair(self):
        result = self.verify("packages")
        self.assertEqual(result.returncode, 0, result.stdout)
        event = self.repo / "release.json"
        event.write_text(json.dumps({
            "action": "published",
            "release": {"tag_name": "v3.1.0-RC.1", "draft": False, "prerelease": True},
        }), encoding="utf-8")
        output = self.repo / "output"
        env = dict(
            self.env, GITHUB_EVENT_NAME="release", GITHUB_EVENT_PATH=str(event),
            GITHUB_REF="refs/tags/v3.1.0-RC.1", GITHUB_REF_NAME="v3.1.0-RC.1", GITHUB_OUTPUT=str(output),
        )
        command = [sys.executable, "-B", VERIFIER.with_name("release.py"), "--package", "Library"]
        result = subprocess.run(command, cwd=self.repo, env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(output.read_text().strip(), r"^digest=[0-9a-f]{64}$")
        env["GITHUB_EVENT_NAME"] = "push"
        rejected = subprocess.run(command, cwd=self.repo, env=env, text=True, capture_output=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("release event", rejected.stderr)

    def test_only_the_named_bundle_can_have_no_tracked_source(self):
        self.rejected("No tracked sources", "bundle", "--bundle", "Other")
        result = self.verify("bundle", "--bundle", "Bundle")
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_wrong_repository(self):
        self.rejected("Wrong Source Link mapping", GITHUB_REPOSITORY="example/Other")

    def test_wrong_checkout(self):
        self.rejected("GITHUB_SHA", GITHUB_SHA="0" * 40)

    def test_pdb_disagrees_with_clean_checkout(self):
        self.rejected("Source checksum mismatch", "modified")

    def test_sources_match_pdb_but_disagree_with_git(self):
        self.addCleanup(self.source.write_bytes, self.original)
        self.source.write_bytes(self.modified)
        self.rejected("Source checksum mismatch", "modified")

    def test_untracked_input_outside_generated_files(self):
        self.rejected("Source unavailable", "extra")

    def test_pdb_in_library(self):
        folder = self.repo / "mixed"
        folder.mkdir()
        shutil.copy(self.symbols, folder)
        with ZipFile(shutil.copy(self.library, folder), "a") as archive:
            archive.writestr("lib/Library.pdb", b"unexpected")
        self.rejected("Unexpected symbol layout", "mixed")

    def test_missing_symbols(self):
        folder = self.repo / "missing"
        folder.mkdir()
        shutil.copy(self.library, folder)
        self.rejected("one symbol package", "missing")

    def replace_pdb(self, directory, replacement):
        folder = self.repo / directory
        folder.mkdir()
        shutil.copy(self.library, folder)
        with ZipFile(self.symbols) as source, ZipFile(folder / self.symbols.name, "x") as output:
            for name in source.namelist():
                data = source.read(name)
                output.writestr(name, replacement(data) if name.endswith(".pdb") else data)

    def test_swapped_pdb(self):
        bundle, = (self.repo / "bundle").glob("*.snupkg")
        with ZipFile(bundle) as archive:
            pdb, = (name for name in archive.namelist() if name.endswith(".pdb"))
            self.replace_pdb("swapped", lambda _: archive.read(pdb))
        self.rejected("The PDB does not match", "swapped")

    def test_tampered_pdb_with_original_id(self):
        self.replace_pdb("tampered", lambda data: data.replace(b"githubusercontent", b"gitHubusercontent"))
        self.rejected("Wrong PDB checksum", "tampered")
