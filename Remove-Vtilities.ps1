#requires -Version 7.0
[CmdletBinding()]
param()

Get-Module -Name Vtilities | Where-Object {
    $_.ModuleBase -eq (Join-Path $PSScriptRoot 'Sources/Vtilities')
} | Remove-Module -ErrorAction Stop
