#requires -Version 7.0
param([switch]$CheckSources)

$ErrorActionPreference = 'Stop'
function Assert-PlainPath {
    param([string]$Path)
    while ($Path) {
        $attributes = [IO.FileInfo]::new($Path).Attributes
        if ($attributes -ne -1 -and ($attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "A link or reparse point is not allowed at '$Path'."
        }
        $Path = [IO.Path]::GetDirectoryName($Path)
    }
}

$userRoot = if ($IsWindows) { $env:USERPROFILE } else { $env:HOME }
if (![IO.Path]::IsPathFullyQualified($userRoot)) { throw 'Set an absolute home directory.' }
$config = Join-Path $userRoot '.vtilities/GitHubBot.json'
Assert-PlainPath $config
$profileData = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($config)) -AsHashtable -NoEnumerate
if ($profileData -isnot [Collections.IDictionary] -or $profileData['install_dir'] -isnot [string]) {
    throw 'Set install_dir to a relative folder in GitHubBot.json.'
}

$directory = $userRoot
$checkout = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
foreach ($part in $profileData['install_dir'].Split('/')) {
    if ($part -cnotmatch '\A[.]?[A-Za-z0-9_][A-Za-z0-9._-]*\z' -or $part.EndsWith('.')) {
        throw 'Use plain relative folder names in install_dir.'
    }
    $directory = Join-Path $directory $part
    Assert-PlainPath $directory
    if ($directory -eq $checkout -or (Test-Path -LiteralPath (Join-Path $directory '.git'))) {
        throw 'Choose an install_dir outside the repository.'
    }
}
$files = @('bot.py', 'setup.py', 'merge_gate.py', 'release_gate.py', 'profile_config.py')
foreach ($name in $files) {
    $target = Join-Path $directory $name
    Assert-PlainPath $target
    if ([IO.Directory]::Exists($target)) { throw "A directory occupies '$target'." }
    if ($CheckSources) { Assert-PlainPath (Join-Path $PSScriptRoot $name) }
}
return [pscustomobject]@{ Directory = $directory; Files = $files }
