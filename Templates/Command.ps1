#requires -Version 7.0
[CmdletBinding(SupportsShouldProcess)]
param([Parameter(Mandatory)][string]$Path)

$ErrorActionPreference = 'Stop'
Import-Module "$PSScriptRoot/../Sources/Vtilities/Vtilities.psd1" -Scope Local -DisableNameChecking
if ($PSCmdlet.ShouldProcess($Path, 'Create directory')) {
    Initialize-Directory -EnableLogging $false -Path $Path
}
