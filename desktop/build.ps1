param(
    [string]$OutputPath = (Join-Path $PSScriptRoot '../opencomputeruse.exe')
)
$ErrorActionPreference = 'Stop'
$framework = Join-Path $env:SystemRoot 'Microsoft.NET/Framework64/v4.0.30319'
$csc = Join-Path $framework 'csc.exe'
$wpf = Join-Path $framework 'WPF'
$assemblyPaths = @(
    (Join-Path $wpf 'WindowsBase.dll'),
    (Join-Path $wpf 'PresentationCore.dll'),
    (Join-Path $wpf 'PresentationFramework.dll'),
    (Join-Path $framework 'System.Xaml.dll'),
    (Join-Path $framework 'System.Drawing.dll'),
    (Join-Path $framework 'System.Windows.Forms.dll'),
    (Join-Path $framework 'System.IO.Compression.FileSystem.dll'),
    (Join-Path $framework 'System.IO.Compression.dll'),
    (Join-Path $framework 'System.Security.dll'),
    (Join-Path $framework 'System.Net.Http.dll'),
    (Join-Path $framework 'System.Web.Extensions.dll')
)
$icon = Join-Path $PSScriptRoot 'App.ico'
$view = Join-Path $PSScriptRoot 'View.xaml'
$manifest = Join-Path $PSScriptRoot 'application.manifest'
$output = [IO.Path]::GetFullPath($OutputPath)
$sources = Get-ChildItem -LiteralPath $PSScriptRoot -Filter '*.cs' -File | ForEach-Object FullName
$references = foreach ($assembly in $assemblyPaths) { "/reference:$assembly" }
$localeResources = @()
$localesDir = Join-Path $PSScriptRoot 'locales'
if (Test-Path -LiteralPath $localesDir) {
    $localeResources = Get-ChildItem -LiteralPath $localesDir -Filter '*.json' -File | ForEach-Object {
        "/resource:$($_.FullName),OpenComputerUseDesktop.locales.$($_.Name)"
    }
}
$assetResources = @()
$assetsDir = Join-Path $PSScriptRoot 'assets'
if (Test-Path -LiteralPath $assetsDir) {
    $assetResources = Get-ChildItem -LiteralPath $assetsDir -Filter '*.png' -File | ForEach-Object {
        "/resource:$($_.FullName),OpenComputerUseDesktop.assets.$($_.Name)"
    }
}
$options = @(
    '/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/langversion:5', '/codepage:65001', '/utf8output',
    "/out:$output", "/win32manifest:$manifest", "/win32icon:$icon",
    "/resource:$view,OpenComputerUseDesktop.View.xaml", "/resource:$icon,OpenComputerUseDesktop.App.ico",
    "/resource:$(Join-Path $PSScriptRoot '../src/open_computeruse/update-worker.ps1'),OpenComputerUseDesktop.update-worker.ps1"
) + $localeResources + $assetResources
& $csc @options @references @sources
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Get-Item -LiteralPath $output
