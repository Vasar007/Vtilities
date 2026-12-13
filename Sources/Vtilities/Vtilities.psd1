@{
    RootModule = 'Vtilities.psm1'
    ModuleVersion = '1.0.0'
    GUID = '9bbdec27-c32b-45d2-920b-44899a9250b1'
    PowerShellVersion = '7.0'
    Author = 'Vtilities contributors'
    Description = 'Tools for files, archives and video on Windows and Linux.'
    FunctionsToExport = @(
        'Use-Object', 'New-LocationScope', 'New-CurrentFolderLocationScope',
        'New-ModuleScope', 'New-CurrentFolderModuleScope', 'Remove-ModuleSafe',
        'Write-OutputIf', 'Write-HostIf', 'Convert-ToSingleString', 'Convert-ToReversedOrder',
        'Get-RegValue', 'Find-Service', 'Get-ValidBuildPlatform', 'Get-ValidBuildConfiguration',
        'New-TempName', 'New-FileNameWithSuffix', 'Compare-AndSwapNames',
        'Add-DirectorySeparatorCharIfNeeded', 'Remove-DirectorySeparatorCharIfNeeded',
        'Get-FolderName', 'Get-ParentFolderPath', 'Remove-LastPathPart',
        'Merge-LastPathPartIfNeeded', 'Merge-AndCheckLastPathPartIfNeeded',
        'Initialize-Directory', 'New-TemporaryDirectory', 'Test-DirectoryIsEmpty', 'Remove-ItemSafe',
        'Compress-ArchiveSafe', 'Compress-Archive7zSafe', 'Test-ValidExtension', 'Test-FileExtension',
        'Get-ValidVideoFileExtension', 'Test-VideoFileExtension', 'Get-FfmpegVideoEncoder',
        'Test-FfmpegVideoEncoder', 'Compress-Video', 'Convert-VideoFolder'
    )
    AliasesToExport = @(
        'Convert-Videos', 'Get-ValidBuildPlatforms', 'Get-ValidBuildConfigurations',
        'Get-ValidVideoFileExtensions', 'Test-ValidExtensions'
    )
    CmdletsToExport = @()
    VariablesToExport = @()
}
