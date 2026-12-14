#requires -Version 7.0
[CmdletBinding(SupportsShouldProcess)]
param([switch]$Update)

$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'Sources/GitHubBot'
$plan = & "$source/Resolve-InstallPath.ps1" -CheckSources
$directory = $plan.Directory

$changes = foreach ($name in $plan.Files) {
    $inputPath = Join-Path $source $name
    $target = Join-Path $directory $name
    $hash = (Get-FileHash -LiteralPath $inputPath -Algorithm SHA256).Hash
    $before = $null
    if ([IO.File]::Exists($target)) {
        $before = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
        if ($hash -eq $before) { continue }
        if (!$Update) { throw "The installed '$name' differs. Use -Update to replace it." }
    }
    [pscustomobject]@{ Source = $inputPath; Target = $target; Hash = $hash; Before = $before }
}
if (!$changes -or !$PSCmdlet.ShouldProcess($directory, "Install GitHub bot scripts ($($changes.Count))")) { return }

if ((& "$source/Resolve-InstallPath.ps1" -CheckSources).Directory -cne $directory) {
    throw 'The installation path changed. Review GitHubBot.json and try again.'
}
$null = [IO.Directory]::CreateDirectory($directory)
foreach ($change in $changes) {
    $stage = Join-Path $directory ([IO.Path]::GetRandomFileName())
    [IO.File]::Copy($change.Source, $stage, $false)
    try {
        if ((Get-FileHash -LiteralPath $stage -Algorithm SHA256).Hash -ne $change.Hash) {
            throw "The source changed during installation. Inspect '$($change.Source)'."
        }
        if ($change.Before -and (Get-FileHash -LiteralPath $change.Target -Algorithm SHA256).Hash -ne $change.Before) {
            throw "The installed file changed. Inspect '$($change.Target)'."
        }
        [IO.File]::Move($stage, $change.Target, [bool]$change.Before)
    } finally {
        if ([IO.File]::Exists($stage)) { [IO.File]::Delete($stage) }
    }
}
