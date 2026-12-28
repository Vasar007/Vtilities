# Vtilities testing

## Run the tests

Use PowerShell 7 with PSResourceGet, FFmpeg and ffprobe on PATH.
Use Python 3.11 or later for the Python tests.
The client tests [build the Rust worker](Vtilities%20-%20Installation.md#build-the-client-worker) once per test run.
The [NuGet tests](Vtilities%20-%20NuGet.md) also need Git and the .NET SDK 10 or later.
They build a temporary library with no package feed and simulate NuGet reads and uploads.
The [GitHub bot tests](Vtilities%20-%20GitHub%20Bot.md) use fake profiles, command results and API replies.
They need no GitHub account, network access or private key.

```powershell
./Tests/Run.ps1
python -m unittest discover -s Tests -p '*_test.py'
```

The runner downloads Pester and PSScriptAnalyzer from the PowerShell Gallery into `.local/Modules` on first use.
It runs the analyzer before Pester. To investigate a client issue, run the focused tests.

```powershell
./Tests/Run.ps1 -TestPath ./Tests/Worker.Tests.ps1 -SkipAnalysis
```

Tests use temporary files, fake clients and generated video.
The [video tests](../Tests/Video.Tests.ps1) need FFmpeg with libx264, libx265 and AAC.
They compare audio packet hashes with ffprobe and test the MP4 index and HEVC tag.
A progress callback creates a competing file before the command publishes the result.
On Linux a local FFmpeg substitute also simulates an empty result and a missing encoder.
The Linux transport test drops a reply after an update. It verifies that the next request only reads the version.
Do not use a real host or an account token in a test.

## Client worker tests

On Windows, the tests compile a [transport fixture](../Tests/ClientTransport.rs) to stand in for SSH and WSL.
It records each request and simulates a timeout, a lost reply and a version mismatch.

For changes to the worker, check the Rust code from the repository root.

```powershell
cargo fmt --manifest-path Sources/AiCli/Cargo.toml --check
rustfmt --edition 2024 --check Tests/ClientTransport.rs
cargo clippy --locked --manifest-path Sources/AiCli/Cargo.toml --target-dir .local/AiCli --all-targets -- -D warnings
```

## Client command parameters

[Wrapper.Tests.ps1](../Tests/Wrapper.Tests.ps1) reads the four client commands and
[the shared runner](../Sources/AiCli/Run.ps1) without running them.
It compares parameter names, types, ranges and allowed values.
If a command deliberately omits an option, list it in that command's `Omit` array.
Keep tests for defaults and argument forwarding separate.

## Required checks

| Job | Scope |
| --- | --- |
| Windows | PowerShell, Python, FFmpeg and Windows paths |
| Linux | PowerShell, Python, FFmpeg and the Bash session |
| Quality | Markdown, ShellCheck, Ruff and a scan of Git history for secrets |

The [workflow](../.github/workflows/CI.yml) lists the exact commands.
For each new test, name the bug that makes it fail. Test the behavior with a small incorrect change in a disposable copy.

## Advisory workflow reports

The Quality job runs two extra tools. A finding in either report leaves the job status unchanged.
Use the versions in [CI.yml](../.github/workflows/CI.yml) to repeat the reports from the repository root.

- Run [`actionlint`](https://github.com/rhysd/actionlint) for workflow errors.
  In a disposable copy, change `runs-on` to `run-on` and expect an error.
- Run [`zizmor --offline .github`](https://docs.zizmor.sh/) for action pins and other safety issues.
  In a fresh copy, replace the commit ID of `actions/checkout` with `main`.
  The workflow still parses, but zizmor reports `unpinned-uses`.

The offline audit reads the local files. Review each new commit ID before you trust it.
