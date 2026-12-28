function Test-ValidExtension {
    param([Parameter(Mandatory)][string[]]$Extensions)
    foreach ($extension in $Extensions) {
        if ($extension -notmatch '^\.[^.\\/]+$') { throw "Invalid extension: $extension. Use a value such as .mp4." }
    }
    $true
}

function Test-FileExtension {
    param([bool]$EnableLogging, [Parameter(Mandatory)][string]$InputFile, [Parameter(Mandatory)][string[]]$ValidExtensions)
    $null = Test-ValidExtension $ValidExtensions
    Write-HostIf $EnableLogging "Read the extension of $InputFile."
    if ([IO.Path]::GetExtension($InputFile) -notin $ValidExtensions) {
        throw "Unsupported file: $InputFile. Use one of these extensions: $($ValidExtensions -join ', ')."
    }
    $true
}

function Get-ValidVideoFileExtension {
    param([bool]$EnableLogging)
    $extensions = '.mp4', '.mkv', '.avi'
    Write-HostIf $EnableLogging "Video formats: $extensions"
    $extensions
}

function Test-VideoFileExtension {
    param([bool]$EnableLogging, [Parameter(Mandatory)][string]$InputFile)
    Test-FileExtension $EnableLogging $InputFile (Get-ValidVideoFileExtension)
}

function Get-FfmpegVideoEncoder {
    param([bool]$EnableLogging, [bool]$UseH264, [bool]$UseCpu)
    $encoder = if ($UseCpu) {
        if ($UseH264) { 'libx264' } else { 'libx265' }
    } else {
        if ($UseH264) { 'h264_nvenc' } else { 'hevc_nvenc' }
    }
    Write-HostIf $EnableLogging "Encoder: $encoder"
    $encoder
}

function Test-FfmpegVideoEncoder {
    param([bool]$EnableLogging, [Parameter(Mandatory)][string]$Encoder)
    Write-HostIf $EnableLogging "Look for $Encoder in FFmpeg."
    $lines = Invoke-ToolkitProcess 'ffmpeg' @('-hide_banner', '-encoders')
    if (!($lines -match "^\s*V\S*\s+$([regex]::Escape($Encoder))\s")) {
        throw "FFmpeg does not list $Encoder. Install an FFmpeg build with this encoder or choose another encoder."
    }
    $true
}

function Invoke-VideoJob {
    param([Management.Automation.PSCmdlet]$Caller, [bool]$EnableLogging, [string]$Encoder, [string[]]$Arguments)

    $name = if ($IsWindows) { 'vtilities-video.exe' } else { 'vtilities-video' }
    $worker = Join-Path $PSScriptRoot "../Video/target/release/$name"
    if (![IO.File]::Exists($worker)) {
        throw 'Build the video worker from the repository root with cargo build --release --locked --manifest-path Sources/Video/Cargo.toml --target-dir Sources/Video/target'
    }

    $ffmpeg = Get-Command -Name ffmpeg -CommandType Application -ErrorAction Ignore | Select-Object -First 1 -ExpandProperty Source
    $start = [Diagnostics.ProcessStartInfo]::new($worker)
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardInputEncoding = [Text.UTF8Encoding]::new($false)
    $start.StandardOutputEncoding = $start.StandardErrorEncoding = [Text.Encoding]::UTF8
    $start.ArgumentList.Add("$ffmpeg")
    $start.ArgumentList.Add($Encoder)
    foreach ($argument in $Arguments) { $start.ArgumentList.Add($argument) }

    $batch = $false
    $activity = $null
    $process = [Diagnostics.Process]::Start($start)
    try {
        $errors = $process.StandardError.ReadToEndAsync()
        while ($null -ne ($line = $process.StandardOutput.ReadLine())) {
            $message = ConvertFrom-Json -InputObject $line
            switch ($message.event) {
                'confirm' {
                    $source = $message.input
                    $target = $message.output
                    $file = [IO.Path]::GetFileName($source)
                    $answer = if ($Caller.ShouldProcess($target, $message.action)) { 'yes' } else { 'no' }
                    $process.StandardInput.WriteLine($answer)
                }
                'probe' { Write-HostIf $EnableLogging "Look for $Encoder in FFmpeg." }
                'warning' { Write-Warning $message.message }
                'batch' {
                    $batch = $true
                    Write-Progress -Activity 'Resize videos' -Status $file -PercentComplete (100 * $message.index / $message.count)
                }
                'start' {
                    $activity = "Encode $file"
                    Write-HostIf $EnableLogging "Convert $source to $target."
                }
                'progress' {
                    Write-Progress -Id 1 -Activity $activity -Status "Encoded $($message.time)"
                    $process.StandardInput.WriteLine('continue')
                }
                'finish' {
                    Write-Progress -Id 1 -Activity $activity -Completed
                    $activity = $null
                    if ($message.saved) { Write-HostIf $EnableLogging "Saved $target." }
                }
                default { throw "Unknown video event: $($message.event)." }
            }
        }
        $process.WaitForExit()
        $details = $errors.GetAwaiter().GetResult().TrimEnd()
        if ($process.ExitCode) {
            if ($details) { throw $details }
            throw "Video worker failed (exit $($process.ExitCode))."
        }
    } finally {
        if (!$process.HasExited) {
            # A closed pipe lets Rust stop FFmpeg and remove the staged file.
            $process.StandardInput.Close()
            $process.StandardOutput.Close()
            if (!$process.WaitForExit(5000)) { $process.Kill($true) }
        }
        $process.Dispose()
        if ($activity) { Write-Progress -Id 1 -Activity $activity -Completed }
        if ($batch) { Write-Progress -Activity 'Resize videos' -Completed }
    }
}

function Compress-Video {
    [CmdletBinding(SupportsShouldProcess)]
    param(
        [Parameter(Mandatory, Position = 0)][string]$InputFile,
        [Parameter(Mandatory, Position = 1)][string]$OutputFile,
        [Parameter(Position = 2)][ValidatePattern('^[1-9]\d*[kM]$')][string]$Bitrate = '20M',
        [switch]$MergeAudioTracks,
        [switch]$UseH264,
        [switch]$UseCpu,
        [bool]$EnableLogging
    )
    $source = Get-ToolkitPath $InputFile
    if (![IO.File]::Exists($source)) { throw "No input file at $source." }
    $null = Test-VideoFileExtension $EnableLogging $source
    $null = Test-VideoFileExtension $EnableLogging $OutputFile
    $destination = if ([IO.Path]::IsPathRooted($OutputFile) -or $OutputFile -match '^[^/\\]+:') {
        Get-ToolkitPath $OutputFile
    } else {
        Get-ToolkitPath (Join-Path ([IO.Path]::GetDirectoryName($source)) $OutputFile)
    }
    $encoder = Get-FfmpegVideoEncoder $EnableLogging $UseH264 $UseCpu
    $mode = if ($MergeAudioTracks) { 'mix' } else { 'compress' }
    Invoke-VideoJob $PSCmdlet $EnableLogging $encoder @($mode, $source, $destination, $Bitrate)
}

function Convert-VideoFolder {
    [CmdletBinding(SupportsShouldProcess)]
    param(
        [Parameter(Mandatory, Position = 0)][string]$FolderPath,
        [string]$OutputFolderPath,
        [string]$Resolution,
        [switch]$UseH264,
        [switch]$UseCpu,
        [bool]$EnableLogging
    )
    $source = Get-ToolkitPath $FolderPath
    if (![IO.Directory]::Exists($source)) { throw "No input folder at $source." }
    $target = if ($OutputFolderPath) { Get-ToolkitPath $OutputFolderPath } else { Join-Path $source 'Converted' }
    if (!$Resolution) { $Resolution = Get-DisplayResolution }
    $encoder = Get-FfmpegVideoEncoder $EnableLogging $UseH264 $UseCpu
    $extensions = (Get-ValidVideoFileExtension).TrimStart('.')
    Invoke-VideoJob $PSCmdlet $EnableLogging $encoder (@('resize', $source, $target, $Resolution) + $extensions)
}
