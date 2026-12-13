function Get-RegValue {
    param([Parameter(Mandatory)][string]$KeyPath, [Parameter(Mandatory)][string]$ValueName)
    if (!$IsWindows) { throw 'The registry requires Windows.' }
    Get-ItemPropertyValue -LiteralPath $KeyPath -Name $ValueName
}

function Find-Service {
    param([Parameter(Mandatory)][string]$Name)
    if (!$IsWindows) { throw 'Service lookup requires Windows.' }
    if (!$Name.Contains('*')) { $Name += '*' }
    Get-Service -Name $Name
}

function Get-DisplayResolution {
    if ($IsWindows) {
        $display = Get-CimInstance CIM_VideoController |
            Where-Object { $_.CurrentHorizontalResolution -and $_.CurrentVerticalResolution } |
            Select-Object -First 1
        if ($display) { return "$($display.CurrentHorizontalResolution):$($display.CurrentVerticalResolution)" }
    }
    throw 'No display size is available. Specify -Resolution, for example 1920:1080.'
}
