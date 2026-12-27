# NuGet releases

- [Pin the tools](#pin-the-tools) to the same commit in every job.
- [Select a release](#select-a-release) from a stable or prerelease tag.
- [Release selected packages](#release-selected-packages) with a version for each.
- [Build and inspect](#build-and-inspect) the exact archives before login.
- [Publish and recover](#publish-and-recover) with the original artifact and an upload journal.

Use the [symbol verifier](../Sources/NuGet/VerifySymbols.cs) in the build
and the [release tool](../Sources/NuGet/release.py) in separate inspection and publication jobs.
Git and the .NET SDK 10 or later let the verifier read the actual DLL, portable PDB and tracked sources.
Python 3.11 or later handles ZIP files, XML and HTTP with its standard library.
The tools need no extra packages or PowerShell installation on a release runner.

## Pin the tools

Keep the library checkout at the workspace root. In each job, add a second checkout after it.
Replace the placeholder with the same full, reviewed Vtilities commit SHA in each job.

```yaml
- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
  with:
    repository: Vasar007/Vtilities
    ref: <full Vtilities commit SHA>
    path: .tools
    sparse-checkout: Sources/NuGet
    persist-credentials: false
```

The pin fixes the code that runs with the temporary key. A second checkout keeps
the release workflow and its identity in the library repository.
Review each pin update in a pull request. To roll back, restore the previous pin for future releases.

## Select a release

Use the [published event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#release).
It also covers a prerelease that starts as a draft. A tag push alone must never start publication.

```yaml
on:
  release:
    types: [published]
```

In the release workflow, remove the stable-only tag expression and the condition that excludes prereleases.
Keep the draft guard. For inspection and publication, fetch the library with `fetch-depth: 0` and all tags.
The [release guard](../Sources/NuGet/release_context.py) reads the payload at `GITHUB_EVENT_PATH`.
It compares the event, tag, `GITHUB_REF`, `GITHUB_REF_NAME`, `GITHUB_SHA` and local Git history.
Resolve the full tag ref in the caller. Never interpolate a tag into shell code.

| GitHub prerelease flag | Examples |
| --- | --- |
| False | `v3.1.0` |
| True | `v3.1.0-alpha`, `v3.1.0-beta.2`, `v3.1.0-rc.1`, `v3.1.0-preview.7`, `v3.1.0-Test-X.0` |

Use lowercase `v` and three numbers. Each must fit a signed 32-bit integer.
Follow [SemVer 2](https://semver.org/spec/v2.0.0.html#spec-item-9) for suffixes.
Use nonempty identifiers with ASCII letters, digits or hyphens. Separate them with dots.
Core numbers and numeric identifiers cannot have leading zeros.
Use a valid Git ref and keep the [version](https://learn.microsoft.com/nuget/reference/nuspec#version) within 64 characters.

Set [MinVerTagPrefix](https://github.com/adamralph/minver) to `v`.
Use one version tag per commit. To promote a release candidate to stable, tag a new commit
after its push build passes. MinVer can select a different version on a commit with two tags.
Match the exact spelling from the tag in filenames,
both manifests and bundle dependencies. For example, `RC.1` stays uppercase in the build.
[NuGet normalization](https://learn.microsoft.com/nuget/concepts/package-versioning) removes build metadata.
[Package downloads](https://learn.microsoft.com/nuget/api/package-base-address-resource) use lowercase versions.
The tool rejects `+metadata` and other tags that alias the same version.

## Release selected packages

Use a plan if a repository has several packages with versions of their own.
List the packages and groups in a JSON file in that repository, for example `.github/nuget-packages.json`.

```json
{
  "packages": {
    "Some.Core": { "tag": "v", "external": ["Newtonsoft.Json"] },
    "Some.Extensions": { "tag": "v", "dependencies": ["Some.Core"] },
    "Some.Analyzers": {
      "tag": "Some.Analyzers-v",
      "symbols": false,
      "project": "Sources/Some.Analyzers/Some.Analyzers.csproj"
    }
  },
  "groups": {
    "main": { "packages": ["Some.Core", "Some.Extensions"], "together": true }
  }
}
```

| Key | Meaning |
| --- | --- |
| `dependencies` | Packages of this file that the package depends on. Each of them must be in the same release with the same version. |
| `external` | IDs of all other dependencies in the package manifest. |
| `tag` | Prefix of the Git tag for the package version, the same as `MinVerTagPrefix`. The plan holds the full tag. |
| `symbols` | `false` for a package without a `.snupkg` file. |
| `project` | A value for your workflow. The tool copies it to the plan. |
| `together` | `true` if the packages of the group must always share a release and a version. |

The [plan tool](../Sources/NuGet/release_plan.py) reads a selection with spaces, commas or line breaks between entries.

| Entry | Meaning |
| --- | --- |
| `Some.Analyzers=1.0.1` | One package |
| `main=5.0.0` | All packages of a group |
| `all=5.0.0` | All packages of the file |
| `-Some.Analyzers` or `-main` | Leave out a package or a group |

A package entry wins over a group, and a group wins over `all`.
For example, `all=5.0.0 Some.Analyzers=1.2.0` releases everything and gives the analyzers a version of their own.
An unknown name, a missing version, a conflict or an entry without effect stops the tool.

```powershell
python .tools/Sources/NuGet/release_plan.py --packages .github/nuget-packages.json --select="main=5.0.0" --output plan.json
```

Name every dependency from the manifest. The inspection stops on any other one, because a project reference
can take the version of the package that you pack instead of the version that you release.

The tool reads the published versions from nuget.org and stops if one of the selected versions exists.
In a manual run, it also stops if a planned tag points at another commit.
A `v` tag must be the only version tag of the commit. The release tool repeats this check before publication.
The workflow creates the tags after publication.

It writes the plan and a table with the latest versions. In GitHub Actions the table also goes to the run summary.

For a published GitHub release, use `--release main` instead of `--select`.
The group takes the version of the tag. If NuGet already has the whole group from the same commit,
with all symbol packages, the tool writes `published=true` to `GITHUB_OUTPUT`.
The workflow can then end without an upload. If symbols are missing, finish the run that sent the packages.

Build each package with the version from the plan. MinVer accepts it as `-p:MinVerVersionOverride=<version>`.
Save the plan as an artifact. Pass `--plan plan.json` to the release tool for inspection and publication.
The digest also covers the plan. The tool accepts a plan only from a published release or a manual run,
and only for the commit in `GITHUB_SHA`.
Use one concurrency group for all runs that publish. In a manual run, the workflow must check the branch and the builds of that commit.

## Build and inspect

Run commands from the library root. GitHub supplies `GITHUB_REPOSITORY` and `GITHUB_SHA`.
Use a full Git SHA-1 checkout with the same source bytes as Git and a deterministic Release build.
Target one framework and pack one assembly per library with the package ID as its name.
Keep generated sources under `obj/Release/` and embed them in the PDB.
Put each portable PDB in a separate `.snupkg` next to its `.nupkg`.

1. After packing, run the verifier on the build output in `artifacts`.
   It compares the checkout, DLL, PDB identity and checksum, Source Link mapping and source hashes.
   Only the named bundle can lack tracked sources.
2. Save both file types together as the `packages` artifact of this run.
3. Before login, download the artifact into an empty `packages` directory.
   Run the Python command for the same profile. It compares the release with the package metadata
   and writes `digest` to `GITHUB_OUTPUT`. The digest covers the ordered files, their versions and dependencies.
   Pass this step output to the next job.

The verifier needs a `.snupkg` for each `.nupkg`. Keep packages without symbols in another folder at this step.

For SteamWebApiLib, use one library.

```powershell
dotnet run --file .tools/Sources/NuGet/VerifySymbols.cs -- artifacts
python .tools/Sources/NuGet/release.py --package SteamWebApiLib
```

For Acolyte.NET, list the language packages in upload order.
The bundle must depend on exactly those libraries at the release version in both manifests.

```powershell
dotnet run --file .tools/Sources/NuGet/VerifySymbols.cs -- artifacts --bundle Acolyte.NET
python .tools/Sources/NuGet/release.py --package Acolyte.CSharp --package Acolyte.FSharp --bundle Acolyte.NET
```

## Publish and recover

Keep the branch and build gates in the caller for both release types.
The tag and the tip of `master` must point to the same commit.
Require a successful push build for that commit. Rebuild the tag before inspection.
Serialize all runs that publish. Recheck the tag before login.
Grant OIDC access only to the publish job in the protected `nuget` environment.

Download the same artifact again. Restore the [journal](#restore-the-journal) before a retry.
Set `PACKAGE_DIGEST` from inspection and
`NUGET_API_KEY` from NuGet login for the upload step only.
Repeat the Python command with `--publish`. This sends real packages to nuget.org.
The tool compares the digest and all existing archives before the first write.
Only the repository signature can differ. A conflict stops the run.
Send independent libraries in order with `--no-symbols`, then the packages that depend on them,
then the separate symbol packages.
Each group waits together for the index before the next group starts.
An accepted upload still needs a matching download.

Each group gets 30 minutes for visibility. In six releases of the two libraries, most groups needed 3 to 12 minutes.
One [release](https://github.com/Vasar007/SteamWebApiLib/actions/runs/52156196552) needed about 17 minutes.
If a file is still missing after the limit, the run stops. [Recover the run](#restore-the-journal) later. The retry waits for the file again.
The tool pauses 15 seconds between reads on 404, 429, server errors and interrupted downloads.
Only a file with no prior attempt or evidence on the feed can qualify after three consecutive 404 responses.
The tool repeats the lookup before upload. A temporary 404 after acceptance triggers reads only.

Request the [one-hour key](https://learn.microsoft.com/nuget/nuget-org/trusted-publishing) immediately before publication.
The tool stops new uploads after 50 minutes to leave time for the last request.
This limit covers all groups. If the libraries and the bundle need about 48 minutes together, no time remains for the symbols.
The run then stops, and a retry of the publish job sends the rest with a fresh key.
Allow time for the remaining reads and journal upload in the job timeout.

## Restore the journal

The tool creates `nuget-publish-N.jsonl` in the workspace root, where N is `GITHUB_RUN_ATTEMPT`.
It records each attempt before the push and acceptance after success. It stores no key.
Keep it separate from the package artifact.

1. In a step with `if: always()`, save the journal as an artifact unique to the run and attempt.
2. Rerun only the failed publish job with the original artifact, digest and a fresh key.
   Download the preceding attempt's journal from the same run to the workspace root.
3. If the journal is missing or the run or digest differs, stop and investigate.
   A lost reply can mean that NuGet accepted the upload. The tool only reads files with a recorded attempt.
   If NuGet rejected a file, get evidence from the registry before any manual recovery.

Never rebuild a partial release, move its tag or reuse its version.
Stay in the same workflow run. A new run starts without the history of previous uploads.

### Recover after a skipped step

Name the job `publish` and the upload step `Publish missing packages`.
If the step never ran, the attempt can lack a journal. Fetch the complete
[jobs response for that attempt](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run-attempt)
with `actions: read` before login. Use a fresh file in the runner's temporary directory.

```bash
gh api "repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/attempts/2/jobs?per_page=100" > "$RUNNER_TEMP/jobs-2.json"
```

If attempt 2 skipped the upload step, restore journal 1 on attempt 3.
Add `--skipped-jobs "$RUNNER_TEMP/jobs-2.json"` to the publish command.
For consecutive gaps, repeat the option from newest to oldest.
Use only the response from GitHub for the current run. Never use a report from the source tree or a package.
The run, attempt and commit must match. The job must be complete.
If an earlier build failed and the job has an empty step list, the job itself must have the result `skipped`.
Otherwise the upload step must have that result.
A missing job, a failed upload or a lost reply cannot authorize a skip.

## Move an existing workflow

Compare the pinned tools with the local scripts on the same stable artifacts without login.
Compare the package hashes, Source Link results and offline recovery tests.
The digest format changed. Finish any partial release with its original tool revision.
Move one library at a time in separate pull requests.
Keep the release gates and switch all jobs to the same pin together.
Remove local copies only after the comparison passes.
