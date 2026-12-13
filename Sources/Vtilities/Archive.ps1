function New-ToolkitArchive {
    param([string]$SourcePath, [string]$TargetFileName, [bool]$EnableLogging, [switch]$SevenZip)
    $source = Get-ToolkitPath $SourcePath
    $destination = Get-ToolkitPath $TargetFileName
    if ([IO.Path]::GetExtension($destination) -ne '.zip') { throw 'Specify a .zip output file.' }
    $item = Get-Item -LiteralPath $source -Force
    Assert-DirectPath $item
    if ($item.PSIsContainer) {
        $prefix = Add-DirectorySeparatorCharIfNeeded $source
        if ($destination.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Save the ZIP file outside the source folder.'
        }
        $link = Get-ChildItem -LiteralPath $source -Force -Recurse -Attributes ReparsePoint | Select-Object -First 1
        if ($link) { throw "The source contains a link: $link." }
    }
    Write-HostIf $EnableLogging "Archive $source to $destination."
    Invoke-FileOutput $destination {
        param($Temp)
        if ($SevenZip) {
            $null = Invoke-ToolkitProcess '7z' @('a', '-tzip', '-ssw', '-spd', '--', $Temp, $source)
            $null = Invoke-ToolkitProcess '7z' @('t', '--', $Temp)
        } elseif ($item.PSIsContainer) {
            [IO.Compression.ZipFile]::CreateFromDirectory($source, $Temp, [IO.Compression.CompressionLevel]::Optimal, $true)
        } else {
            $zip = [IO.Compression.ZipFile]::Open($Temp, 'Create')
            try { $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $source, $item.Name) }
            finally { $zip.Dispose() }
        }
    }
}

function Compress-ArchiveSafe {
    [CmdletBinding(SupportsShouldProcess)]
    param(
        [Parameter(Mandatory)][bool]$EnableLogging,
        [Parameter(Mandatory)][string]$SourcePath,
        [Parameter(Mandatory)][string]$TargetFileName
    )
    if ($PSCmdlet.ShouldProcess($TargetFileName, "Archive $SourcePath")) {
        New-ToolkitArchive $SourcePath $TargetFileName $EnableLogging
    }
}

function Compress-Archive7zSafe {
    [CmdletBinding(SupportsShouldProcess)]
    param(
        [Parameter(Mandatory)][bool]$EnableLogging,
        [Parameter(Mandatory)][string]$SourcePath,
        [Parameter(Mandatory)][string]$TargetFileName
    )
    if ($PSCmdlet.ShouldProcess($TargetFileName, "Archive $SourcePath with 7-Zip")) {
        New-ToolkitArchive $SourcePath $TargetFileName $EnableLogging -SevenZip
    }
}
