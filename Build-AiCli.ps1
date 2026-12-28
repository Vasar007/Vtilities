#requires -Version 7.0
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$manifest = Join-Path $PSScriptRoot 'Sources/AiCli/Cargo.toml'
$output = Join-Path $PSScriptRoot '.local/AiCli'
$target = if ($IsWindows) { 'x86_64-pc-windows-msvc' }
          elseif ($IsLinux) { if ($env:VTILITIES_MUSL -eq '1') { 'x86_64-unknown-linux-musl' } else { 'x86_64-unknown-linux-gnu' } }
          else { throw 'Build on Windows or Linux.' }
$options = @('build','--locked','--release','--manifest-path',$manifest,'--target-dir',$output,'--target',$target)
if ($IsWindows) {
    $options += '--config','target.x86_64-pc-windows-msvc.rustflags=["-C","target-feature=+crt-static"]'
}
cargo @options
if ($LASTEXITCODE) { throw 'Could not build vtilities-ai.' }
$name = if ($IsWindows) { 'vtilities-ai.exe' } else { 'vtilities-ai' }
$null = [IO.Directory]::CreateDirectory("$output/release")
Copy-Item -LiteralPath "$output/$target/release/$name" -Destination "$output/release/$name" -Force
