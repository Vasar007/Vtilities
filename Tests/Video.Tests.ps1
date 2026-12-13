BeforeAll {
    Import-Module "$PSScriptRoot/../Sources/Vtilities/Vtilities.psd1" -Force
}

Describe 'Video file selection' {
    It 'does not create an output folder in preview mode' {
        $source = Join-Path $TestDrive 'demo.mp4'
        Set-Content -LiteralPath $source -Value 'unused'
        Compress-Video $source 'preview/clip.mp4' -WhatIf
        $convert = Get-Command -Name Convert-Videos -Module Vtilities
        & $convert $TestDrive -Resolution 1280:720 -WhatIf
        Test-Path -LiteralPath (Join-Path $TestDrive 'preview') | Should -BeFalse
        Test-Path -LiteralPath (Join-Path $TestDrive 'Converted') | Should -BeFalse
    }

    It 'rejects odd frame dimensions before it invokes FFmpeg' {
        { Convert-VideoFolder $TestDrive -Resolution 641:480 } | Should -Throw '*even width*'
    }
}

Describe 'FFmpeg integration' -Skip:(!(Get-Command ffmpeg -ErrorAction Ignore) -or !(Get-Command ffprobe -ErrorAction Ignore)) {
    BeforeAll {
        $folder = Join-Path $TestDrive 'source [1]'
        Initialize-Directory $false $folder
        $clip = Join-Path $folder 'тест $(1+2).mp4'
        & ffmpeg -nostdin -loglevel error -f lavfi -i 'color=size=128x96:rate=5:duration=1' -c:v libx264 $clip
        if ($LASTEXITCODE) { throw 'Cannot create the video fixture.' }
    }

    It 'converts the video, skips text files and sets the requested size' {
        Set-Content -LiteralPath (Join-Path $folder 'ignore.txt') -Value 'skip'
        Convert-VideoFolder $folder -UseCpu -UseH264 -Resolution 64:48
        $converted = Join-Path $folder 'Converted/Resized тест $(1+2).mp4'
        $size = & ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of 'csv=p=0:s=x' $converted
        $size | Should -BeExactly '64x48'
        (Get-ChildItem -LiteralPath (Join-Path $folder 'Converted')).Count | Should -Be 1
    }

    It 'uses the input directory for a relative output path and preserves existing files' {
        Mock Write-Progress -ModuleName Vtilities {}
        Compress-Video $clip 'out [1].mp4' -UseH264 -UseCpu
        Should -Invoke Write-Progress -ModuleName Vtilities -ParameterFilter { $Id -eq 1 -and $Status -like 'Encoded *' }
        Should -Invoke Write-Progress -ModuleName Vtilities -ParameterFilter { $Id -eq 1 -and $Completed }
        $target = Join-Path $folder 'out [1].mp4'
        $hash = (Get-FileHash -LiteralPath $target).Hash
        { Compress-Video $clip 'out [1].mp4' -UseH264 -UseCpu } | Should -Throw '*already exists*'
        (Get-FileHash -LiteralPath $target).Hash | Should -BeExactly $hash
    }

    It 'fails if audio tracks are missing and leaves no output' {
        $failure = { Compress-Video $clip 'invalid.mp4' -MergeAudioTracks -UseCpu -UseH264 } | Should -Throw -PassThru
        $failure.Exception.Message | Should -Match 'ffmpeg failed \(exit -?[1-9]\d*\)\. \S'
        Test-Path -LiteralPath (Join-Path $folder 'invalid.mp4') | Should -BeFalse
    }

    It 'finishes valid clips after failures, then retries only the missing outputs' {
        $batch = Join-Path $TestDrive 'mixed'
        Initialize-Directory $false $batch
        foreach ($name in 'a.mp4', 'b.mp4') {
            Set-Content -LiteralPath (Join-Path $batch $name) -Value 'bad input'
        }
        Copy-Item -LiteralPath $clip -Destination (Join-Path $batch 'c.mp4')
        $options = @{ FolderPath = $batch; UseCpu = $true; UseH264 = $true; Resolution = '64:48' }
        $failure = { Convert-VideoFolder @options } | Should -Throw -PassThru
        $failure.Exception.Message | Should -Match 'a\.mp4: ffmpeg failed'
        $failure.Exception.Message | Should -Match 'b\.mp4: ffmpeg failed'
        $successful = Join-Path $batch 'Converted/Resized c.mp4'
        Test-Path -LiteralPath $successful -PathType Leaf | Should -BeTrue
        $hash = (Get-FileHash -LiteralPath $successful).Hash
        foreach ($name in 'a.mp4', 'b.mp4') {
            Copy-Item -LiteralPath $clip -Destination (Join-Path $batch $name) -Force
        }
        Convert-VideoFolder @options -WarningVariable skipped -WarningAction SilentlyContinue
        $skipped.Count | Should -Be 1
        $skipped[0].Message | Should -BeLike '*Resized c.mp4*'
        (Get-FileHash -LiteralPath $successful).Hash | Should -BeExactly $hash
        (Get-ChildItem -LiteralPath (Join-Path $batch 'Converted') -File).Count | Should -Be 3
    }
}
