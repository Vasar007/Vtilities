#requires -Version 7.0
[CmdletBinding()]
param(
    [string[]] $TestPath = @($PSScriptRoot),
    [switch] $SkipAnalysis
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$cache = Join-Path $root '.local/Modules'

function Get-TestModulePath {
    param([string] $Name, [string] $Version)

    $manifest = Join-Path $cache "$Name/$Version/$Name.psd1"
    if (-not (Test-Path -LiteralPath $manifest)) {
        New-Item -ItemType Directory -Force -Path $cache | Out-Null
        Save-PSResource -Name $Name -Version $Version -Path $cache -Repository PSGallery -TrustRepository -Quiet
    }
    return $manifest
}

Import-Module -Name (Get-TestModulePath Pester 5.7.1) -Scope Local
if (-not $SkipAnalysis) {
    Import-Module -Name (Get-TestModulePath PSScriptAnalyzer 1.25.0) -Scope Local
    $settings = Join-Path $PSScriptRoot 'PSScriptAnalyzerSettings.psd1'
    $files = @(
        Get-ChildItem -LiteralPath $root -File
        foreach ($folder in 'Sources', 'Tests', 'Templates') {
            $path = Join-Path $root $folder
            if (Test-Path -LiteralPath $path) {
                Get-ChildItem -LiteralPath $path -File -Recurse
            }
        }
    )
    $issues = @(
        foreach ($file in $files) {
            if ($file.Extension -in '.ps1', '.psm1', '.psd1') {
                Invoke-ScriptAnalyzer -Path $file.FullName -Settings $settings
            }
        }
    )
    if ($issues.Count) {
        $issues | Format-Table ScriptName, Line, RuleName, Message -Wrap | Out-Host
        throw "PSScriptAnalyzer reported $($issues.Count) issues."
    }
}

$result = Invoke-Pester -Path $TestPath -Output Detailed -PassThru
if ($result.Result -ne 'Passed' -or $result.PassedCount -eq 0) {
    throw 'Pester failed or no test passed.'
}
