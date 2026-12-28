#requires -Version 7.0
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateNotNullOrEmpty()][string[]]$Target,
    [ValidateNotNullOrEmpty()][ValidateSet('claude','codex')]
    [string[]]$Tool = @('claude','codex'),
    [ValidateSet('Version','Update','Install')]
    [string]$Action = 'Version',
    [switch]$InstallMissingCodex,
    [ValidateNotNullOrEmpty()][string]$ConfigPath,
    [switch]$Sequential,
    [ValidateRange(1,32)][int]$ThrottleLimit = 4,
    [ValidateRange(1,3600)][int]$TimeoutSeconds = 600,
    [switch]$Plain,
    [switch]$PassThru
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/Targets.ps1"
. "$PSScriptRoot/Display.ps1"

$sites = @(Get-ClientTarget $ConfigPath $Target)
$clients = @('claude','codex' | Where-Object { $_ -in $Tool })
if (!$sites.Count -or !$clients.Count) { throw 'Select at least one target and one client.' }
if ($Sequential) { $ThrottleLimit = 1 }
$rows = [ordered]@{}
$queue = [Collections.Generic.Queue[object]]::new()
$active = @{}
$approval = "$Action $($clients -join ', ')"
if ($InstallMissingCodex) { $approval += ' and install Codex if missing' }
foreach ($site in $sites) {
    $mode = $Action
    if ($Action -ne 'Version' -and !$PSCmdlet.ShouldProcess($site.Name, $approval)) { $mode = 'Version' }
    $queue.Enqueue(@{
        Site=$site; Tool=$clients; Action=$mode; TimeoutSeconds=$TimeoutSeconds
        InstallMissingCodex=($mode -ne 'Version' -and $InstallMissingCodex.IsPresent)
    })
    foreach ($client in $clients) {
        $rows["$($site.Name)/$client"] = [pscustomobject]@{
            Target=$site.Name; Tool=$client; Status='Pending'; Before=''; Version=''; Message=''; Detail=''
        }
    }
}

# Confirmation applies to the update. The job still reads versions for a preview.
$WhatIfPreference = $false
$ConfirmPreference = 'None'
$interactive = !$Plain -and !$PassThru -and ![Console]::IsOutputRedirected -and $Host.UI.SupportsVirtualTerminal
$width = if ($interactive) { [Console]::WindowWidth - 2 } else { 100 }
$live = $interactive -and $width -ge 60 -and $sites.Count * ($clients.Count+1) + 3 -lt [Console]::WindowHeight
$render = @{Sites=$sites; Clients=$clients; Rows=$rows; Width=$width; Ascii=!$interactive; Color=($interactive -and !$env:NO_COLOR)}
$done = 'OK','Unchanged','Updated','Installed','Missing','Unverified','Failed','Skipped'
$percent = 0
$height = 0
$dirty = $true
$clock = [Diagnostics.Stopwatch]::StartNew()
$nextFrame = 0
$worker = "$PSScriptRoot/Worker.ps1"
$previousEncoding = [Console]::OutputEncoding
try {
    if ($interactive) { [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false) }
    while ($queue.Count -or $active.Count) {
        while ($queue.Count -and $active.Count -lt $ThrottleLimit) {
            $request = $queue.Dequeue()
            $job = Start-ThreadJob -ThrottleLimit $ThrottleLimit -ScriptBlock {
                $options = $using:request
                & $using:worker @options
            }
            $active[$job.Id] = @{Job=$job; Request=$request; Writes=@{}}
        }
        foreach ($id in @($active.Keys)) {
            $item = $active[$id]
            $job = $item.Job
            $finished = $job.State -in 'Completed','Stopped','Failed'
            foreach ($eventRow in @(Receive-Job -Job $job -ErrorAction SilentlyContinue)) {
                if ($eventRow.Status -in 'Updating','Installing','Verifying') {
                    $item.Writes[$eventRow.Tool] = $true
                }
                if ($item.Request.Action -ne $Action) {
                    $canInstall = $eventRow.Tool -eq 'codex' -and ($InstallMissingCodex -or $Action -eq 'Install') -and
                        !($IsWindows -and $item.Request.Site.Kind -eq 'Local')
                    if ($eventRow.Status -eq 'OK' -or ($canInstall -and $eventRow.Status -eq 'Missing')) {
                        $eventRow.Status = 'Skipped'
                    }
                }
                $rows["$($eventRow.Target)/$($eventRow.Tool)"] = $eventRow
                $dirty = $true
            }
            if ($finished) {
                foreach ($client in $clients) {
                    $row = $rows["$($item.Request.Site.Name)/$client"]
                    if ($row.Status -notin $done) {
                        $row.Version = ''
                        $row.Status = if ($item.Writes[$client]) { 'Unverified' } else { 'Failed' }
                        $row.Message = 'The worker stopped.'
                        if ($job.JobStateInfo.Reason) { $row.Message += " $($job.JobStateInfo.Reason.Message)" }
                        $dirty = $true
                    }
                }
                Remove-Job -Job $job
                $active.Remove($id)
            }
        }
        if ($interactive -and $active.Count -and $dirty -and $clock.ElapsedMilliseconds -ge $nextFrame) {
            $percent = [math]::Max([int]$percent,[int](Get-ProgressValue $rows.Values))
            if ($live) {
                $frame = @(Get-ClientFrame @render -Percent $percent -Live)
                $prefix = if ($height) { "`e[${height}A`r" } else { '' }
                $suffix = if ($height -gt $frame.Count) { "`e[J" } else { "`e[K" }
                $Host.UI.WriteLine($prefix + ($frame -join "`e[K`r`n") + $suffix)
                $height = $frame.Count
            } else {
                Write-Progress -Activity 'Client operations' -PercentComplete $percent
            }
            $nextFrame = $clock.ElapsedMilliseconds + 100
            $dirty = $false
        }
        if ($active.Count) { Start-Sleep -Milliseconds 50 }
    }
    if ($PassThru) {
        $rows.Values | Select-Object Target, Tool, Before, Version, Status, Message
    } elseif ($height) {
        $Host.UI.Write("`e[${height}A`r`e[J")
    }
    $failed = $false
    foreach ($row in $rows.Values) {
        if ($row.Status -in 'Failed','Unverified','Missing') {
            $failed = $true
            if (!$PassThru) { Write-Warning "$($row.Target) / $($row.Tool) - $($row.Message)" }
        }
        if ($row.Detail) { Write-Verbose "$($row.Target) / $($row.Tool)`n$($row.Detail)" }
    }
    if (!$PassThru) { Get-ClientFrame @render -Percent 100 | Out-Host }
    if ($failed) { exit 1 }
} finally {
    if ($interactive -and !$live) { Write-Progress -Activity 'Client operations' -Completed }
    foreach ($item in $active.Values) { Remove-Job -Job $item.Job -Force -ErrorAction Continue }
    if ($interactive) { [Console]::OutputEncoding = $previousEncoding }
}
exit 0
