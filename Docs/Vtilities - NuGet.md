# NuGet releases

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
   Run the Python command for the same profile. It reads the stable tag from `GITHUB_REF_NAME`
   and writes `digest` to `GITHUB_OUTPUT`. Pass this step output to the next job.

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

Keep the release gates in the caller. Require a published stable release with a `vMAJOR.MINOR.PATCH` tag.
The tag and the tip of `master` must point to the same commit.
Require a successful push build for that commit. Rebuild the tag before inspection.
Serialize runs per tag. Recheck the tag before login.
Grant OIDC access only to the publish job in the protected `nuget` environment.

Download the same artifact again. Set `PACKAGE_DIGEST` from inspection and
`NUGET_API_KEY` from NuGet login for the upload step only.
Repeat the Python command with `--publish`. This sends real packages to nuget.org.
The tool compares the digest and all existing archives before the first write.
Only the repository signature can differ. Libraries go first with `--no-symbols`,
then the separate symbol packages. Each upload waits for the index.

After an ambiguous result, wait for indexing and inspect NuGet.
Rerun only the failed publish job with its original artifact and digest.
A retry sends only missing files. If contents differ, stop.
Never rebuild a partial release, move its tag or reuse its version.

## Move an existing workflow

After both libraries publish successfully with their current scripts,
compare the pinned tools with the local scripts on the same artifacts without login.
Compare the digest, Source Link results and offline recovery tests.
Move one library at a time in separate pull requests.
Keep the release gates and switch all jobs to the same pin together.
Remove local copies only after the comparison passes.
