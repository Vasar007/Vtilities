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
    try {
        $lines = Invoke-ToolkitProcess 'ffmpeg' @('-hide_banner', '-encoders')
    } catch [System.Management.Automation.CommandNotFoundException] {
        throw 'Cannot find ffmpeg on PATH.'
    }
    if (!($lines -match "^\s*V\S*\s+$([regex]::Escape($Encoder))\s")) {
        throw "FFmpeg does not list $Encoder. Install an FFmpeg build with this encoder or choose another encoder."
    }
    $true
}

function Invoke-VideoOutput {
    param([string]$InputFile, [string]$OutputFile, [string]$Encoder, [string[]]$Options, [bool]$EnableLogging)
    Write-HostIf $EnableLogging "Convert $InputFile to $OutputFile."
    $arguments = @('-nostdin', '-n', '-loglevel', 'error', '-xerror', '-abort_on', 'empty_output_stream',
        '-nostats', '-progress', 'pipe:1', '-i', $InputFile, '-map', '0:V:0', '-c:v', $Encoder) + $Options
    if ([IO.Path]::GetExtension($OutputFile) -eq '.mp4') {
        $arguments += '-movflags', '+faststart'
        if ($Encoder -in 'libx265', 'hevc_nvenc') { $arguments += '-tag:v', 'hvc1' }
    }
    Invoke-FileOutput $OutputFile {
        param($Temp)
        $activity = "Encode $([IO.Path]::GetFileName($InputFile))"
        try {
            Invoke-ToolkitProcess -Program 'ffmpeg' -Arguments ($arguments + $Temp) -OnOutput {
                param($Line)
                if ($Line -match '^out_time=(\d+:\d+:\d+)') {
                    Write-Progress -Id 1 -Activity $activity -Status "Encoded $($Matches[1])"
                }
            }
        } finally {
            Write-Progress -Id 1 -Activity $activity -Completed
        }
    }
    Write-HostIf $EnableLogging "Saved $OutputFile."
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
    if (!$PSCmdlet.ShouldProcess($destination, "Compress $source with $encoder at $Bitrate")) { return }
    $null = Test-FfmpegVideoEncoder $EnableLogging $encoder
    $options = @('-b:v', $Bitrate)
    if ($MergeAudioTracks) {
        $options += '-filter_complex', '[0:a:0][0:a:1]amix=inputs=2:duration=longest[mix]', '-map', '[mix]', '-c:a', 'aac'
    } else {
        $options += '-map', '0:a?', '-c:a', 'copy'
    }
    Invoke-VideoOutput $source $destination $encoder $options $EnableLogging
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
    if ($Resolution -notmatch '^([1-9]\d{0,4}):([1-9]\d{0,4})$' -or [int]$Matches[1] % 2 -or [int]$Matches[2] % 2) {
        throw 'Specify an even width and height, for example 1920:1080.'
    }

    $extensions = Get-ValidVideoFileExtension
    # Get-ChildItem can omit unreadable names on Linux. Keep them for the failure report.
    $files = @([IO.DirectoryInfo]::new($source).EnumerateFiles() | Where-Object {
        $_.Extension -in $extensions -and (!$_.Exists -or !($_.Attributes -band [IO.FileAttributes]::Hidden))
    } | Sort-Object Name)
    if (!$files.Count) { Write-Warning "No video files in $source."; return }
    $encoder = Get-FfmpegVideoEncoder $EnableLogging $UseH264 $UseCpu
    $format = if ($UseCpu -or $UseH264) { 'yuv420p' } else { 'p010le' }
    $options = @('-map', '0:a?', '-vf', "scale=${Resolution}:flags=lanczos,setsar=1",
        '-c:a', 'copy', '-pix_fmt', $format)
    if ($UseCpu) {
        $options += '-crf', '16', '-preset', 'veryslow'
        if ($UseH264) {
            $options += '-tune', 'film', '-x264-params', 'ref=5:bframes=8:me=umh:subme=9:trellis=2:rc-lookahead=60'
        } else {
            $options += '-tune', 'grain', '-x265-params',
                'aq-mode=3:aq-strength=1.2:psy-rd=2:psy-rdoq=1.5:rd=6:bframes=8:ref=6:ctu=32:subme=4:merange=64:rc-lookahead=60'
        }
    } else {
        $options += '-rc', 'vbr', '-cq', '16', '-b:v', '0'
    }

    $ready = $false
    $failures = [Collections.Generic.List[string]]::new()
    try {
        for ($i = 0; $i -lt $files.Count; $i++) {
            $file = $files[$i]
            if (!$file.Exists) {
                $failures.Add("$($file.Name): Cannot read the input file. Check its name and permissions.")
                continue
            }
            $destination = Join-Path $target "Resized $($file.Name)"
            if (Test-Path -LiteralPath $destination -PathType Leaf) {
                Write-Warning "Skipped existing output: $destination."
                continue
            }
            if (!$PSCmdlet.ShouldProcess($destination, "Resize to $Resolution with $encoder")) { continue }
            if (!$ready) {
                $null = Test-FfmpegVideoEncoder $EnableLogging $encoder
                $ready = $true
            }
            Write-Progress -Activity 'Resize videos' -Status $file.Name -PercentComplete (100 * $i / $files.Count)
            try {
                Invoke-VideoOutput $file.FullName $destination $encoder $options $EnableLogging
            } catch {
                $failures.Add("$($file.Name): $($_.Exception.Message)")
            }
        }
    } finally {
        if ($ready) { Write-Progress -Activity 'Resize videos' -Completed }
    }
    if ($failures.Count) {
        throw "Failed to resize $($failures.Count) video(s).$([Environment]::NewLine)$($failures -join [Environment]::NewLine)"
    }
}
