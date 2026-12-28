#requires -Version 7.0
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$manifest = Join-Path $PSScriptRoot 'Sources/AiCli/Cargo.toml'
$output = Join-Path $PSScriptRoot '.local/AiCli'
cargo build --locked --release --manifest-path $manifest --target-dir $output
if ($LASTEXITCODE) { throw 'Could not build the AI client worker.' }
