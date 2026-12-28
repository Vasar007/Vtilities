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

    It 'rejects invalid frame dimensions before it invokes FFmpeg' {
        foreach ($size in '641:480', '640:481', '0:480', '64:48,x') {
            { Convert-VideoFolder $TestDrive -Resolution $size } | Should -Throw '*even width*'
        }
    }

    It 'previews without FFmpeg and fails before creating a folder on a real run' {
        $source = Join-Path $TestDrive 'preview.mkv'
        Set-Content -LiteralPath $source -Value 'unused'
        $oldPath = $env:PATH
        try {
            $env:PATH = $TestDrive
            Compress-Video $source 'absent/out.mkv' -WhatIf
            Convert-VideoFolder $TestDrive -Resolution 64:48 -WhatIf
            { Compress-Video $source 'absent/out.mkv' } | Should -Throw '*ffmpeg*PATH*'
            { Convert-VideoFolder $TestDrive -Resolution 64:48 } | Should -Throw '*ffmpeg*PATH*'
        } finally {
            $env:PATH = $oldPath
        }
        Test-Path -LiteralPath "$TestDrive/absent" | Should -BeFalse
        Test-Path -LiteralPath "$TestDrive/Converted" | Should -BeFalse
    }
}

Describe 'FFmpeg output failures' -Skip:(!$IsLinux) {
    BeforeAll {
        $bin = Join-Path $TestDrive 'ffmpeg'
        @'
#!/bin/sh
set -eu
if [ "$2" = "-encoders" ]; then
    echo " V..... h264_nvenc fixture"
    exit 0
fi
for last do :; done
: > "$last"
'@ | Set-Content -LiteralPath $bin
        & chmod +x $bin
        $source = Join-Path $TestDrive 'in.mp4'
        Set-Content -LiteralPath $source -Value 'unused'
    }

    BeforeEach {
        $oldPath = $env:PATH
        $env:PATH = "${TestDrive}:$oldPath"
    }

    AfterEach { $env:PATH = $oldPath }

    It 'refuses a missing encoder before creating a folder' {
        { Compress-Video $source 'absent/out.mp4' } | Should -Throw '*does not list hevc_nvenc*'
        Test-Path -LiteralPath "$TestDrive/absent" | Should -BeFalse
    }

    It 'rejects empty output after a successful exit' {
        { Compress-Video $source 'empty.mp4' -UseH264 } | Should -Throw '*empty*'
        Test-Path -LiteralPath "$TestDrive/empty.mp4" | Should -BeFalse
        Get-ChildItem -LiteralPath $TestDrive -Force -Filter '.vtilities-*' | Should -BeNullOrEmpty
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
        & ffprobe -v error -select_streams v:0 -show_entries stream=pix_fmt -of csv=p=0 $converted |
            Should -BeExactly 'yuv420p'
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
        Get-ChildItem -LiteralPath $folder -Force -Filter '.vtilities-*' | Should -BeNullOrEmpty
    }

    It 'refuses the input itself and a linked output folder' {
        $hash = (Get-FileHash -LiteralPath $clip).Hash
        { Compress-Video $clip $clip -UseCpu -UseH264 } | Should -Throw '*already exists*'
        (Get-FileHash -LiteralPath $clip).Hash | Should -BeExactly $hash
        $link = Join-Path $TestDrive 'link'
        $kind = if ($IsWindows) { 'Junction' } else { 'SymbolicLink' }
        $null = New-Item -Path $link -ItemType $kind -Target $folder
        try {
            { Compress-Video $clip "$link/new/out.mkv" -UseCpu -UseH264 } | Should -Throw '*through a link*'
            Test-Path -LiteralPath "$folder/new" | Should -BeFalse
        } finally {
            [IO.Directory]::Delete($link)
        }
    }

    It 'copies every audio stream or mixes only the first two into AAC' {
        $tracks = Join-Path $TestDrive 'tracks'
        Initialize-Directory $false $tracks
        $audio = Join-Path $tracks 'tracks.mkv'
        & ffmpeg -nostdin -loglevel error -i $clip -f lavfi -i 'sine=frequency=440:duration=1' `
            -f lavfi -i 'sine=frequency=880:duration=1' -f lavfi -i 'sine=frequency=220:duration=2' `
            -map 0:v -map 1:a -map 2:a -map 3:a -c:v copy -c:a pcm_s16le $audio
        if ($LASTEXITCODE) { throw 'Cannot create the audio fixture.' }
        Compress-Video $audio 'copy.mkv' 500k -UseCpu -UseH264
        $probe = @('-v', 'error', '-select_streams', 'a', '-show_packets', '-show_data_hash', 'sha256',
            '-show_entries', 'packet=stream_index,data_hash', '-of', 'csv=p=0')
        $packets = & ffprobe @probe $audio | Sort-Object -Stable -Property { $_.Split(',')[0] }
        $packets.Count | Should -BeGreaterThan 0
        Convert-VideoFolder $tracks -UseCpu -UseH264 -Resolution 64:48
        foreach ($copy in "$tracks/copy.mkv", "$tracks/Converted/Resized tracks.mkv") {
            (& ffprobe @probe $copy | Sort-Object -Stable -Property { $_.Split(',')[0] }) | Should -BeExactly $packets
        }

        Compress-Video $audio 'mix.mp4' -UseCpu -UseH264 -MergeAudioTracks
        $streams = & ffprobe -v error -select_streams a -show_entries stream=codec_name,duration -of json "$tracks/mix.mp4" |
            ConvertFrom-Json
        $streams.streams.Count | Should -Be 1
        $streams.streams[0].codec_name | Should -BeExactly 'aac'
        [double]$streams.streams[0].duration | Should -BeLessThan 1.5
        & ffmpeg -nostdin -loglevel error -i $audio -filter_complex '[0:a:0][0:a:1]amix' -vn -c:a aac "$TestDrive/reference.m4a"
        if ($LASTEXITCODE) { throw 'Cannot create the reference mix.' }
        $hashes = @('-v', 'error', '-select_streams', 'a', '-show_packets', '-show_data_hash', 'sha256',
            '-show_entries', 'packet=data_hash', '-of', 'csv=p=0')
        $expected = & ffprobe @hashes "$TestDrive/reference.m4a"
        $expected.Count | Should -BeGreaterThan 0
        (& ffprobe @hashes "$tracks/mix.mp4") | Should -BeExactly $expected
    }

    It 'keeps the longer track in a mix and rejects a single track' {
        $audio = Join-Path $TestDrive 'unequal.mp4'
        & ffmpeg -nostdin -loglevel error -i $clip -f lavfi -i 'sine=frequency=440:duration=1' `
            -f lavfi -i 'sine=frequency=880:duration=2' -map 0:v -map 1:a -map 2:a -c:v copy -c:a aac $audio
        if ($LASTEXITCODE) { throw 'Cannot create unequal tracks.' }
        Compress-Video $audio 'long.mp4' -UseCpu -UseH264 -MergeAudioTracks
        $duration = & ffprobe -v error -select_streams a:0 -show_entries stream=duration -of csv=p=0 "$TestDrive/long.mp4"
        [double]$duration | Should -BeGreaterThan 1.9
        { Compress-Video "$TestDrive/long.mp4" 'single.mp4' -UseCpu -UseH264 -MergeAudioTracks } |
            Should -Throw '*ffmpeg failed*'
        Test-Path -LiteralPath "$TestDrive/single.mp4" | Should -BeFalse
    }

    It 'uses the current folder for a relative output folder and encodes HEVC' {
        $inputFolder = Join-Path $TestDrive 'hevc'
        Initialize-Directory $false $inputFolder
        Copy-Item -LiteralPath $clip -Destination "$inputFolder/source.MP4"
        Push-Location -LiteralPath $TestDrive
        try {
            Convert-VideoFolder ./hevc -OutputFolderPath './out [1]' -UseCpu -Resolution 128:96
        } finally {
            Pop-Location
        }
        $output = Join-Path $TestDrive 'out [1]/Resized source.MP4'
        & ffprobe -v error -select_streams v -show_entries stream=codec_name,codec_tag_string,pix_fmt -of csv=p=0 $output |
            Should -BeExactly 'hevc,hvc1,yuv420p'
    }

    It 'places the MP4 index before the media for streaming' {
        Compress-Video $clip 'stream.mp4' -UseCpu -UseH264
        $boxes = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes("$folder/stream.mp4"))
        $boxes.IndexOf('moov') | Should -BeGreaterThan 0
        $boxes.IndexOf('moov') | Should -BeLessThan $boxes.IndexOf('mdat')
    }

    It 'rejects a copy that loses an empty audio stream' {
        $source = Join-Path $TestDrive 'empty-track.mkv'
        & ffmpeg -nostdin -loglevel error -i $clip -f lavfi -i 'sine=duration=1' -af 'atrim=end=0' -c:v copy -c:a aac $source
        if ($LASTEXITCODE) { throw 'Cannot create the empty track.' }
        & ffprobe -v error -count_packets -select_streams a -show_entries stream=codec_name,nb_read_packets -of csv=p=0 $source |
            Should -BeExactly 'aac,N/A'
        { Compress-Video $source 'lost.mp4' -UseCpu -UseH264 } | Should -Throw '*ffmpeg failed*'
        Test-Path -LiteralPath "$TestDrive/lost.mp4" | Should -BeFalse
    }

    It 'does not turn attached cover art into video' {
        $source = Join-Path $TestDrive 'cover.mp4'
        & ffmpeg -nostdin -loglevel error -f lavfi -i 'sine=duration=1' -f lavfi -i 'color=size=128x96:rate=1:duration=1' `
            -map 0:a -map 1:v -c:v mjpeg -c:a aac -disposition:v attached_pic $source
        if ($LASTEXITCODE) { throw 'Cannot create the cover fixture.' }
        { Compress-Video $source 'art.mkv' -UseCpu -UseH264 } | Should -Throw '*ffmpeg failed*'
        Test-Path -LiteralPath "$TestDrive/art.mkv" | Should -BeFalse
    }

    It 'does not publish when the final progress update fails' {
        Mock Write-Progress -ModuleName Vtilities {
            if ($Completed) { throw 'Stopped at completion.' }
        }
        { Compress-Video $clip 'stopped.mp4' -UseCpu -UseH264 } | Should -Throw '*Stopped at completion*'
        Test-Path -LiteralPath "$folder/stopped.mp4" | Should -BeFalse
        Get-ChildItem -LiteralPath $folder -Force -Filter '.vtilities-*' | Should -BeNullOrEmpty
    }

    It 'passes the requested bitrate to the encoder' {
        $moving = Join-Path $TestDrive 'motion.mp4'
        & ffmpeg -nostdin -loglevel error -f lavfi -i 'testsrc2=size=320x240:rate=15:duration=2' -c:v libx264 $moving
        if ($LASTEXITCODE) { throw 'Cannot create the motion fixture.' }
        Compress-Video $moving 'low.mp4' 100k -UseCpu -UseH264
        Compress-Video $moving 'high.mp4' 1M -UseCpu -UseH264
        (Get-Item -LiteralPath "$TestDrive/high.mp4").Length | Should -BeGreaterThan (Get-Item -LiteralPath "$TestDrive/low.mp4").Length
    }

    It 'preserves a file that appears while FFmpeg runs and removes staging' {
        $competing = Join-Path $TestDrive 'race.mp4'
        Mock Write-Progress -ModuleName Vtilities {
            if (!$Completed -and ![IO.File]::Exists($competing)) {
                [IO.File]::WriteAllText($competing, 'original')
            }
        }
        { Compress-Video $clip $competing -UseH264 -UseCpu } | Should -Throw '*race.mp4*'
        Get-Content -LiteralPath $competing -Raw | Should -BeExactly 'original'
        Get-ChildItem -LiteralPath $TestDrive -Force -Filter '.vtilities-*' | Should -BeNullOrEmpty
    }

    It 'does not publish or leave a temporary file when progress stops the command' {
        Mock Write-Progress -ModuleName Vtilities {
            if (!$Completed) { throw 'Stopped during encoding.' }
        }
        { Compress-Video $clip 'cancelled.mp4' -UseH264 -UseCpu } | Should -Throw '*Stopped during encoding*'
        Test-Path -LiteralPath "$folder/cancelled.mp4" | Should -BeFalse
        Get-ChildItem -LiteralPath $folder -Force -Filter '.vtilities-*' | Should -BeNullOrEmpty
    }

    It 'accepts a file name that consists of the extension alone' {
        Compress-Video $clip '.mp4' -UseCpu -UseH264
        Test-Path -LiteralPath "$folder/.mp4" -PathType Leaf | Should -BeTrue
    }

    It 'skips hidden files and does not descend into subfolders' {
        $batch = Join-Path $TestDrive 'visible'
        Initialize-Directory $false "$batch/nested"
        Copy-Item -LiteralPath $clip -Destination "$batch/clip.mp4"
        Set-Content -LiteralPath "$batch/nested/bad.mp4" -Value 'not a video'
        $hidden = Join-Path $batch '.hidden.mp4'
        Set-Content -LiteralPath $hidden -Value 'not a video'
        if ($IsWindows) { [IO.File]::SetAttributes($hidden, [IO.FileAttributes]::Hidden) }
        Convert-VideoFolder $batch -Resolution 64:48 -UseCpu -UseH264
        (Get-ChildItem -LiteralPath "$batch/Converted" -File -Force).Name | Should -BeExactly 'Resized clip.mp4'
    }

    It 'reports an invalid UTF-8 name after processing the other files' -Skip:(!$IsLinux) {
        $batch = Join-Path $TestDrive 'invalid'
        Initialize-Directory $false $batch
        Copy-Item -LiteralPath $clip -Destination "$batch/good.mp4"
        $fixture = 'import os, sys; path = os.fsencode(sys.argv[1]) + b"/bad\xff.mp4"'
        & python -c "$fixture; open(path, 'xb').close()" $batch
        if ($LASTEXITCODE) { throw 'Cannot create the invalid name.' }
        try {
            { Convert-VideoFolder $batch -Resolution 64:48 -UseCpu -UseH264 } | Should -Throw '*bad*.mp4: Cannot read*'
            Test-Path -LiteralPath "$batch/Converted/Resized good.mp4" | Should -BeTrue
            (Get-ChildItem -LiteralPath "$batch/Converted" -File).Count | Should -Be 1
        } finally {
            & python -c "$fixture; os.unlink(path)" $batch
        }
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
