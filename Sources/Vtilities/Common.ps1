function Use-Object {
    param([Parameter(Mandatory)][AllowNull()]$InputObject, [Parameter(Mandatory)][scriptblock]$ScriptBlock)
    try { & $ScriptBlock $InputObject }
    finally {
        if ($InputObject -is [IDisposable]) { $InputObject.Dispose() }
    }
}

class LocationPathScope : System.IDisposable {
    hidden [string] $ReturnPath

    LocationPathScope([string]$InitialPath, [string]$TargetPath) {
        Set-Location -LiteralPath $TargetPath -ErrorAction Stop
        $this.ReturnPath = $InitialPath
    }

    [void] Dispose() {
        if ($this.ReturnPath) {
            Set-Location -LiteralPath $this.ReturnPath -ErrorAction Stop
            $this.ReturnPath = $null
        }
    }
}

function New-LocationScope {
    [CmdletBinding(SupportsShouldProcess)]
    param([bool]$EnableLogging, [string]$InitialPath, [string]$TargetPath)
    if (!$PSCmdlet.ShouldProcess($TargetPath, 'Change folder')) { return }
    Write-HostIf $EnableLogging "Open $TargetPath."
    [LocationPathScope]::new((Resolve-Path -LiteralPath $InitialPath).Path, $TargetPath)
}

function New-CurrentFolderLocationScope {
    [CmdletBinding(SupportsShouldProcess)]
    param([bool]$EnableLogging, [string]$TargetPath)
    if ($PSCmdlet.ShouldProcess($TargetPath, 'Change folder')) {
        New-LocationScope -EnableLogging $EnableLogging -InitialPath (Get-Location).Path -TargetPath $TargetPath -Confirm:$false
    }
}

class ModuleScope : System.IDisposable {
    hidden [System.Management.Automation.PSModuleInfo] $OwnedModule

    ModuleScope([string]$Path) {
        $loaded = @(Get-Module -All)
        $module = Import-Module -Name $Path -PassThru -Global -ErrorAction Stop
        if ($module -notin $loaded) { $this.OwnedModule = $module }
    }

    [void] Dispose() {
        if ($this.OwnedModule) {
            Remove-Module -ModuleInfo $this.OwnedModule -ErrorAction Stop
            $this.OwnedModule = $null
        }
    }
}

function New-ModuleScope {
    [CmdletBinding(SupportsShouldProcess)]
    param([bool]$EnableLogging, [string]$ModulePath, [string]$FullModuleName)
    $path = Join-Path $ModulePath $FullModuleName
    if (!$PSCmdlet.ShouldProcess($path, 'Import module')) { return }
    Write-HostIf $EnableLogging "Import $path."
    [ModuleScope]::new((Resolve-Path -LiteralPath $path).ProviderPath)
}

function New-CurrentFolderModuleScope {
    [CmdletBinding(SupportsShouldProcess)]
    param([bool]$EnableLogging, [string]$FullModuleName)
    if ($PSCmdlet.ShouldProcess($FullModuleName, 'Import module')) {
        New-ModuleScope -EnableLogging $EnableLogging -ModulePath (Get-Location).Path -FullModuleName $FullModuleName -Confirm:$false
    }
}

function Remove-ModuleSafe {
    [CmdletBinding(SupportsShouldProcess)]
    param([Parameter(Mandatory)][string]$ModuleName)
    foreach ($module in Get-Module -All | Where-Object Name -EQ $ModuleName) {
        if ($PSCmdlet.ShouldProcess($module.Path, 'Remove module')) {
            Remove-Module -ModuleInfo $module
        }
    }
}

function Write-OutputIf {
    param([bool]$EnableLogging, [string]$Message)
    if ($EnableLogging) { Write-Output $Message }
}

function Write-HostIf {
    param([bool]$EnableLogging, [string]$Message)
    if ($EnableLogging) { Write-Information $Message -InformationAction Continue }
}

function Convert-ToSingleString {
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()][System.Collections.IEnumerable]$Enumerable,
        [string]$EmptyCollectionMessage = 'None',
        [string]$Separator = ', ',
        [scriptblock]$Expression = { param($Value) [string]$Value }
    )
    $values = @(foreach ($item in $Enumerable.GetEnumerator()) {
        if ($item -is [System.Collections.DictionaryEntry]) {
            & $Expression "[$($item.Key), $($item.Value)]"
        } else { & $Expression $item }
    })
    if ($values.Count -eq 0) { return $EmptyCollectionMessage }
    $values -join $Separator
}

function Convert-ToReversedOrder {
    param([Parameter(Mandatory)][AllowEmptyCollection()][object[]]$Collection)
    for ($i = $Collection.Count - 1; $i -ge 0; $i--) { $Collection[$i] }
}

function Get-ValidBuildPlatform {
    param([bool]$EnableLogging)
    $values = 'AnyCPU', 'x64', 'x86'
    Write-HostIf $EnableLogging "Platforms: $values"
    $values
}

function Get-ValidBuildConfiguration {
    param([bool]$EnableLogging)
    $values = 'Debug', 'Release'
    Write-HostIf $EnableLogging "Configurations: $values"
    $values
}

function Invoke-ToolkitProcess {
    param([string]$Program, [string[]]$Arguments, [scriptblock]$OnOutput)
    $command = Get-Command -Name $Program -CommandType Application -ErrorAction Stop | Select-Object -First 1
    $PSNativeCommandUseErrorActionPreference = $false
    $tail = [Collections.Generic.Queue[string]]::new()
    & $command.Source @Arguments 2>&1 | ForEach-Object {
        if ($OnOutput -and $_ -is [string]) {
            & $OnOutput $_
        } else {
            if ($tail.Count -eq 8) { $null = $tail.Dequeue() }
            $line = [string]$_
            $tail.Enqueue($line.Substring(0, [Math]::Min(1024, $line.Length)))
            if (!$OnOutput) { $line }
        }
    }
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        $details = $tail -join [Environment]::NewLine
        throw "$Program failed (exit $code). $details"
    }
}
