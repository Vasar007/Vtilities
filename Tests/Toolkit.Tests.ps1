BeforeAll {
    Import-Module "$PSScriptRoot/../Sources/Vtilities/Vtilities.psd1" -Force
}

Describe 'Toolkit paths and scoped operations' {
    It 'rejects alternate spellings of a protected folder before confirmation' -Skip:(!$IsWindows) {
        Push-Location -LiteralPath $TestDrive
        try {
            foreach ($path in @($TestDrive, "$TestDrive.", "$TestDrive ", "\\?\$TestDrive")) {
                { Remove-ItemSafe $false $path -Recurse -WhatIf } | Should -Throw '*Cannot remove*'
            }
        } finally { Pop-Location }
    }

    It 'swaps relative names inside the active PowerShell folder' {
        $folder = Join-Path $TestDrive 'relative'
        Initialize-Directory $false $folder
        Push-Location -LiteralPath $folder
        try {
            $left = [guid]::NewGuid().ToString()
            $right = [guid]::NewGuid().ToString()
            Set-Content -LiteralPath $left -Value 'a'
            Set-Content -LiteralPath $right -Value 'b'
            Compare-AndSwapNames $false $left $right
            Get-Content -LiteralPath $left | Should -Be 'b'
            Get-Content -LiteralPath $right | Should -Be 'a'
        } finally { Pop-Location }
    }

    It 'keeps the last character and separates a folder name from its suffix' {
        $path = Join-Path $TestDrive 'other-src'
        $withSeparator = Add-DirectorySeparatorCharIfNeeded $path
        Remove-DirectorySeparatorCharIfNeeded $withSeparator | Should -BeExactly $path
        Merge-LastPathPartIfNeeded $withSeparator 'src' | Should -BeExactly (Join-Path $TestDrive 'src')
        Get-ParentFolderPath $withSeparator | Should -BeExactly $TestDrive
    }

    It 'restores the original folder after an exception' {
        $initial = (Get-Location).Path
        $dir = Join-Path $TestDrive '[tmp]'
        Initialize-Directory $false $dir
        $scope = New-CurrentFolderLocationScope $false $dir
        try {
            (Get-Location).Path | Should -BeExactly $dir
            { Use-Object $scope { throw 'stop' } } | Should -Throw '*stop*'
            (Get-Location).Path | Should -BeExactly $initial
        } finally { $scope.Dispose() }
    }

    It 'treats brackets as text and never removes sibling files' {
        $exact = Join-Path $TestDrive '[a].txt'
        $other = Join-Path $TestDrive 'a.txt'
        Set-Content -LiteralPath $exact -Value 'one'
        Set-Content -LiteralPath $other -Value 'two'
        Compare-AndSwapNames $false (Get-Item -LiteralPath $exact) (Get-Item -LiteralPath $other)
        Get-Content -LiteralPath $exact | Should -Be 'two'
        Remove-ItemSafe $false $exact -WhatIf
        Get-Content -LiteralPath $exact | Should -Be 'two'
        Remove-ItemSafe $false $exact -Confirm:$false
        Test-Path -LiteralPath $exact | Should -BeFalse
        { Remove-ItemSafe $false $exact -Confirm:$false } | Should -Not -Throw
        Get-Content -LiteralPath $other | Should -Be 'one'
    }

    It 'does not confuse a missing directory with an empty directory' {
        { Test-DirectoryIsEmpty (Join-Path $TestDrive 'absent') } | Should -Throw
        $dir = Join-Path $TestDrive 'empty'
        Initialize-Directory $false $dir
        Test-DirectoryIsEmpty $dir | Should -BeTrue
        Set-Content -LiteralPath (Join-Path $dir '.hidden') -Value 'content'
        Test-DirectoryIsEmpty $dir | Should -BeFalse
        { Remove-ItemSafe $false $dir -Confirm:$false } | Should -Throw '*-Recurse*'
    }

    It 'handles empty collections and keeps a custom separator' {
        Convert-ToSingleString @() -EmptyCollectionMessage 'empty' | Should -Be 'empty'
        $reverse = @(Convert-ToReversedOrder @(1, 2, 3))
        Convert-ToSingleString $reverse -Separator '>' | Should -Be '3>2>1'
    }

    It 'refuses a file through a folder link and a ZIP file inside a linked target' {
        $folder = Join-Path $TestDrive 'data'
        $link = Join-Path $TestDrive 'link'
        $kind = if ($IsWindows) { 'Junction' } else { 'SymbolicLink' }
        Initialize-Directory $false $folder
        $source = Join-Path $folder 'example.txt'
        Set-Content -LiteralPath $source -Value 'untouched'
        $null = New-Item -ItemType $kind -Path $link -Target $folder
        try {
            $aliasFile = Join-Path $link 'example.txt'
            { Remove-ItemSafe $false $aliasFile -Confirm:$false } | Should -Throw '*through a link*'
            { Compress-ArchiveSafe $false $folder (Join-Path $link 'test.zip') } | Should -Throw '*through a link*'
            Get-Content -LiteralPath $source | Should -BeExactly 'untouched'
        } finally { Remove-Item -LiteralPath $link -Force }
    }

    It 'preserves an existing module after a temporary import' {
        $file = Join-Path $TestDrive 'TestScope.psm1'
        Set-Content -LiteralPath $file -Value 'function Get-ScopeMarker { 42 }'
        Import-Module $file -Global
        try {
            $scope = New-ModuleScope $false $TestDrive 'TestScope.psm1'
            $scope.Dispose()
            Get-ScopeMarker | Should -Be 42
        } finally { Remove-Module TestScope }
    }
}

Describe 'Archive safety' {
    It 'includes hidden content and archives only the literal path' {
        $folder = Join-Path $TestDrive 'logs [1]'
        $target = Join-Path $TestDrive 'snapshot [1].zip'
        Initialize-Directory $false $folder
        $file = Join-Path $folder '.settings'
        Set-Content -LiteralPath $file -Value 'first'
        Compress-ArchiveSafe $false $folder $target -WhatIf
        Test-Path -LiteralPath $target | Should -BeFalse
        Compress-ArchiveSafe $false $folder $target
        $zip = [IO.Compression.ZipFile]::OpenRead($target)
        try { $zip.Entries.FullName | Should -Contain 'logs [1]/.settings' }
        finally { $zip.Dispose() }
        $hash = (Get-FileHash -LiteralPath $target).Hash
        { Compress-ArchiveSafe $false $folder $target } | Should -Throw '*already exists*'
        (Get-FileHash -LiteralPath $target).Hash | Should -BeExactly $hash
        Get-Content -LiteralPath $file | Should -Be 'first'
    }

    It 'refuses a ZIP file inside the source folder' {
        $target = Join-Path $TestDrive 'bad.zip'
        { Compress-ArchiveSafe $false $TestDrive $target } | Should -Throw '*outside*'
        Test-Path -LiteralPath $target | Should -BeFalse
    }

    It 'keeps the input after an archiver error' {
        $file = Join-Path $TestDrive 'source.txt'
        Set-Content -LiteralPath $file -Value 'safe'
        $target = Join-Path $TestDrive 'output.zip'
        Mock Invoke-ToolkitProcess -ModuleName Vtilities { throw '7z failed (exit 2)' }
        { Compress-Archive7zSafe $false $file $target } | Should -Throw '*7z failed*'
        Test-Path -LiteralPath $target | Should -BeFalse
        Get-Content -LiteralPath $file | Should -BeExactly 'safe'
    }

    It 'archives a log that a writer keeps open' -Skip:(!(Get-Command 7z -ErrorAction Ignore)) {
        $file = Join-Path $TestDrive 'open log.txt'
        $target = Join-Path $TestDrive 'logs.zip'
        $writer = [IO.File]::Open($file, 'CreateNew', 'Write', 'ReadWrite')
        try {
            $writer.WriteByte(42)
            $writer.Flush()
            Compress-Archive7zSafe $false $file $target
            $zip = [IO.Compression.ZipFile]::OpenRead($target)
            try {
                $entry = $zip.GetEntry('open log.txt').Open()
                try { $entry.ReadByte() | Should -Be 42 }
                finally { $entry.Dispose() }
            } finally { $zip.Dispose() }
        } finally { $writer.Dispose() }
    }

    It 'leaves unrelated files and reports the original error after a cleanup failure' {
        $parent = Join-Path $TestDrive 'leftover'
        $target = Join-Path $parent 'sample.zip'
        $module = Get-Module Vtilities
        {
            & $module {
                param($Path)
                Invoke-FileOutput $Path {
                    param($Temp)
                    [IO.File]::WriteAllText("$Temp.extra", 'other')
                    throw 'original failure'
                }
            } $target 3>$null
        } | Should -Throw '*original failure*'
        $extra = Get-ChildItem -LiteralPath $parent -File -Recurse -Force -Filter '*.extra'
        Get-Content -LiteralPath $extra.FullName | Should -BeExactly 'other'
    }

    It 'does not leave partial output on a write failure' {
        $target = Join-Path $TestDrive 'partial.zip'
        $module = Get-Module Vtilities
        {
            & $module {
                param($Path)
                Invoke-FileOutput $Path {
                    param($Temp)
                    [IO.File]::WriteAllText($Temp, 'partial')
                    throw 'write failed'
                }
            } $target
        } | Should -Throw '*write failed*'
        Test-Path -LiteralPath $target | Should -BeFalse
        Get-ChildItem -LiteralPath $TestDrive -Filter '.vtilities-*' -Force | Should -BeNullOrEmpty
    }
}
