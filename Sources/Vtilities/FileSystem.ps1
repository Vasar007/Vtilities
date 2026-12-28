function Get-ToolkitPath {
    param([Parameter(Mandatory)][string]$Path)
    $provider = $null
    $drive = $null
    $result = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path, [ref]$provider, [ref]$drive)
    if ($provider.Name -ne 'FileSystem') { throw "Use a file system path. Received $Path." }
    [IO.Path]::TrimEndingDirectorySeparator($result)
}

function New-TempName {
    param([Parameter(Mandatory)][IO.FileInfo]$File)
    "$([guid]::NewGuid().ToString('N'))-$($File.Name)"
}

function New-FileNameWithSuffix {
    param([Parameter(Mandatory)][string]$Path)
    $name = [IO.Path]::TrimEndingDirectorySeparator($Path)
    $extension = [IO.Path]::GetExtension($name)
    $stem = $name.Substring(0, $name.Length - $extension.Length)
    $number = 1
    do {
        $candidate = "$stem-$number$extension"
        $number++
    } while (Test-Path -LiteralPath $candidate)
    $candidate
}

function Compare-AndSwapNames {
    [CmdletBinding(SupportsShouldProcess)]
    param(
        [Parameter(Mandatory)][bool]$EnableLogging,
        [Parameter(Mandatory)]$File1,
        [Parameter(Mandatory)]$File2
    )
    if ($File1 -isnot [IO.FileInfo]) { $File1 = [IO.FileInfo]::new((Get-ToolkitPath $File1)) }
    if ($File2 -isnot [IO.FileInfo]) { $File2 = [IO.FileInfo]::new((Get-ToolkitPath $File2)) }
    Assert-DirectPath $File1
    Assert-DirectPath $File2
    $first = $File1.FullName
    $second = $File2.FullName
    if (!$File1.Exists -or !$File2.Exists -or $File1.DirectoryName -cne $File2.DirectoryName) {
        throw 'Choose two files in the same folder.'
    }
    if ($first -ceq $second -or ($IsWindows -and $first -eq $second)) { throw 'Choose two different files.' }
    if (!$PSCmdlet.ShouldProcess("$first, $second", 'Swap file names')) { return }
    $temp = Join-Path $File1.DirectoryName (New-TempName $File1)
    Write-HostIf $EnableLogging "Swap $first and $second."
    [IO.File]::Move($first, $temp)
    try {
        [IO.File]::Move($second, $first)
        try { [IO.File]::Move($temp, $second) }
        catch {
            [IO.File]::Move($first, $second)
            throw
        }
    } catch {
        [IO.File]::Move($temp, $first)
        throw
    }
}

function Add-DirectorySeparatorCharIfNeeded {
    param([Parameter(Mandatory)][string]$Path)
    if ([IO.Path]::EndsInDirectorySeparator($Path)) { return $Path }
    $Path + [IO.Path]::DirectorySeparatorChar
}

function Remove-DirectorySeparatorCharIfNeeded {
    param([Parameter(Mandatory)][string]$Path)
    [IO.Path]::TrimEndingDirectorySeparator($Path)
}

function Get-FolderName {
    param([Parameter(Mandatory)][string]$Path)
    [IO.Path]::GetFileName([IO.Path]::TrimEndingDirectorySeparator($Path))
}

function Get-ParentFolderPath {
    param([Parameter(Mandatory)][string]$Path)
    [IO.Path]::GetDirectoryName([IO.Path]::TrimEndingDirectorySeparator($Path))
}

function Remove-LastPathPart {
    param([Parameter(Mandatory)][string]$Path)
    Get-ParentFolderPath (Get-ToolkitPath $Path)
}

function Merge-LastPathPartIfNeeded {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$LastPathPart)
    if ([IO.Path]::GetFileName($LastPathPart) -cne $LastPathPart -or $LastPathPart -in '.', '..') {
        throw 'Specify a single folder name.'
    }
    $name = Get-FolderName $Path
    if ($name -ceq $LastPathPart -or ($IsWindows -and $name -eq $LastPathPart)) { return $Path }
    [IO.Path]::Combine((Get-ParentFolderPath $Path), $LastPathPart)
}

function Merge-AndCheckLastPathPartIfNeeded {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$LastPathPart)
    $other = Merge-LastPathPartIfNeeded $Path $LastPathPart
    if (Test-Path -LiteralPath $other -PathType Container) { return $other }
    $Path
}

function New-TemporaryDirectory {
    [CmdletBinding(SupportsShouldProcess)]
    param()
    $path = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N'))
    if ($PSCmdlet.ShouldProcess($path, 'Create a temporary folder')) {
        (New-Item -Path $path -ItemType Directory -ErrorAction Stop).FullName
    }
}

function Initialize-Directory {
    [CmdletBinding(SupportsShouldProcess)]
    param([bool]$EnableLogging, [Parameter(Mandatory)][string]$Path)
    $full = Get-ToolkitPath $Path
    if (![IO.Directory]::Exists($full) -and $PSCmdlet.ShouldProcess($full, 'Create folder')) {
        Write-HostIf $EnableLogging "Create $full."
        $null = [IO.Directory]::CreateDirectory($full)
    }
}

function Test-DirectoryIsEmpty {
    param([Parameter(Mandatory)][string]$Path)
    $items = [IO.Directory]::EnumerateFileSystemEntries((Get-ToolkitPath $Path)).GetEnumerator()
    try { !$items.MoveNext() }
    finally { $items.Dispose() }
}

function Assert-DirectPath {
    param([IO.FileSystemInfo]$Entry)
    while ($Entry) {
        if ($Entry.Exists -and ($Entry.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Cannot use a path through a link: $Entry."
        }
        $Entry = if ($Entry -is [IO.FileInfo]) { $Entry.Directory } else { $Entry.Parent }
    }
}

function Remove-ItemSafe {
    [CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
    param([bool]$EnableLogging, [Parameter(Mandatory)][string]$Path, [switch]$Recurse)
    $full = Get-ToolkitPath $Path
    if ($IsWindows -and ($full -notmatch '^[A-Za-z]:\\' -or $full -match '(?:[. ]|~\d+(?:\.[^\\]*)?)(?:\\|$)')) {
        throw "Cannot remove an ambiguous path. Use the full local name: $full."
    }
    try { $item = Get-Item -LiteralPath $full -Force -ErrorAction Stop }
    catch [System.Management.Automation.ItemNotFoundException] { return }
    Assert-DirectPath $item
    $full = $item.FullName
    if ($item.PSIsContainer) {
        foreach ($base in $HOME, $PWD.ProviderPath) {
            for ($dir = [IO.DirectoryInfo]$base; $dir; $dir = $dir.Parent) {
                if ($dir.FullName -eq $full) { throw "Cannot remove a protected folder: $full." }
            }
        }
        if (!$item.Parent) { throw "Cannot remove a drive root: $full." }
        if (!$Recurse -and !(Test-DirectoryIsEmpty $full)) { throw 'Specify -Recurse to remove a folder with content.' }
    }
    if ($PSCmdlet.ShouldProcess($full, 'Remove item')) {
        Write-HostIf $EnableLogging "Remove $full."
        Remove-Item -LiteralPath $full -Recurse:$Recurse -Force -ErrorAction Stop
    }
}

function Invoke-FileOutput {
    param([string]$Destination, [scriptblock]$WriteFile)
    if (Test-Path -LiteralPath $Destination) { throw "Output already exists: $Destination." }
    $parent = [IO.Path]::GetDirectoryName($Destination)
    Assert-DirectPath ([IO.DirectoryInfo]$parent)
    $null = [IO.Directory]::CreateDirectory($parent)
    $staging = Join-Path $parent ('.vtilities-' + [guid]::NewGuid().ToString('N'))
    $null = New-Item -ItemType Directory -Path $staging -ErrorAction Stop
    $temp = Join-Path $staging ('output' + [IO.Path]::GetExtension($Destination))
    try {
        & $WriteFile $temp
        if ((Get-Item -LiteralPath $temp -Force).Length -eq 0) { throw "The output file is empty: $Destination." }
        try {
            [IO.File]::Move($temp, $Destination)
        } catch [IO.IOException] {
            throw "Cannot save $Destination. $($_.Exception.Message)"
        }
    } finally {
        try {
            [IO.File]::Delete($temp)
            [IO.Directory]::Delete($staging)
        } catch {
            Write-Warning "Could not clean up $staging. $($_.Exception.Message)" -WarningAction Continue
        }
    }
}
