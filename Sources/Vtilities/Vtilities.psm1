Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. "$PSScriptRoot/Common.ps1"
. "$PSScriptRoot/Windows.ps1"
. "$PSScriptRoot/FileSystem.ps1"
. "$PSScriptRoot/Archive.ps1"
. "$PSScriptRoot/Video.ps1"

Set-Alias -Name Convert-Videos -Value Convert-VideoFolder
Set-Alias -Name Get-ValidBuildPlatforms -Value Get-ValidBuildPlatform
Set-Alias -Name Get-ValidBuildConfigurations -Value Get-ValidBuildConfiguration
Set-Alias -Name Get-ValidVideoFileExtensions -Value Get-ValidVideoFileExtension
Set-Alias -Name Test-ValidExtensions -Value Test-ValidExtension
