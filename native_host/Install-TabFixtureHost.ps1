param([Parameter(Mandatory)][string]$Directory, [ValidateSet('chrome','edge','both')][string]$Browser='chrome',
      [switch]$Prepare, [string]$PreviousDirectory)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $Directory).Path
$manifest = Join-Path $root 'host.json'
$descriptor = Join-Path $root 'instance.json'
if (-not $Prepare -and -not (Test-Path -LiteralPath $descriptor -PathType Leaf)) { throw 'Start the private fixture first.' }
$name = 'com.gemini_mcp.tab_fixture'
$previous = if ($PreviousDirectory) { Join-Path $PreviousDirectory 'host.json' }
# A previous-brand registration can be reclaimed only for the known, same-user
# full-access directory. The old executable is never copied or executed.
function Test-LegacyHostRegistration([string]$registered, [string]$destination, [string]$localBase) {
    if (-not $localBase) { return $false }
    $newRoot = Join-Path $localBase 'OpenComputerUse-FullAccess\tab-native'
    $oldRoot = Join-Path $localBase 'GeminiComputerUse-FullAccess\tab-native'
    $oldManifest = Join-Path $oldRoot 'host.json'
    $oldExe = Join-Path $oldRoot 'TabFixtureHost.exe'
    if ($destination -ne $newRoot -or $registered -ne $oldManifest) { return $false }
    try {
        foreach ($path in @($oldManifest, $oldExe, $oldRoot, (Split-Path -Parent $oldRoot), $localBase)) {
            $item = Get-Item -LiteralPath $path -Force -ErrorAction Stop
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
        }
        $parent = Split-Path -Parent $localBase
        while ($parent) {
            $ancestor = Get-Item -LiteralPath $parent -Force -ErrorAction Stop
            if ($ancestor.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
            $parent = Split-Path -Parent $parent
        }
        if ((Get-Item -LiteralPath $oldManifest).Length -gt 16384 -or -not (Test-Path -LiteralPath $oldExe -PathType Leaf)) { return $false }
        $record = Get-Content -LiteralPath $oldManifest -Raw -ErrorAction Stop | ConvertFrom-Json
        return ($record.name -ceq 'com.gemini_mcp.tab_fixture' -and
                $record.type -ceq 'stdio' -and $record.path -eq $oldExe -and
                @($record.allowed_origins).Count -eq 1 -and
                $record.allowed_origins[0] -ceq 'chrome-extension://mlpbfolfbhdcgikodafakfpgbcghgmgf/')
    } catch { return $false }
}
$localBase = [Environment]::GetFolderPath([Environment+SpecialFolder]::LocalApplicationData)
function Test-AllowedRegistration([string]$value) {
    return ($value -eq $manifest -or ($previous -and $value -eq $previous) -or
        (Test-LegacyHostRegistration $value $root $localBase))
}
foreach ($file in 'host.json','TabFixtureHost.exe') {
    $target = Get-Item -LiteralPath (Join-Path $root $file) -Force -ErrorAction SilentlyContinue
    if ($target -and ($target.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Redirected host file.' }
}
$keyNames = @()
if ($Browser -in 'chrome','both') { $keyNames += "Software\Google\Chrome\NativeMessagingHosts\$name" }
if ($Browser -in 'edge','both') { $keyNames += "Software\Microsoft\Edge\NativeMessagingHosts\$name" }
foreach ($view in ('Registry32', 'Registry64')) {
    $base = [Microsoft.Win32.RegistryKey]::OpenBaseKey('CurrentUser', $view)
    try {
        foreach ($keyName in $keyNames) {
            $key = $base.OpenSubKey($keyName)
            if ($null -ne $key) {
                try { if (-not (Test-AllowedRegistration ($key.GetValue('')))) { throw "Conflicting Native Messaging registration in $view for $keyName." } }
                finally { $key.Dispose() }
            }
        }
    } finally { $base.Dispose() }
}
$exe = Join-Path $root 'TabFixtureHost.exe'
$framework = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319'
$compiler = Join-Path $framework 'csc.exe'
$reference = Join-Path $framework 'System.Web.Extensions.dll'
& $compiler /nologo /target:exe /platform:x64 "/out:$exe" "/reference:$reference" (Join-Path $PSScriptRoot 'TabFixtureHost.cs')
if ($LASTEXITCODE -ne 0) { throw 'Native Host compilation failed.' }
$extension = Get-Content -LiteralPath (Join-Path $PSScriptRoot '..\extension\manifest.json') -Raw | ConvertFrom-Json
$sha = [Security.Cryptography.SHA256]::Create()
try { $bytes = $sha.ComputeHash([Convert]::FromBase64String($extension.key)) }
finally { $sha.Dispose() }
$extensionId = -join ($bytes[0..15] | ForEach-Object {[char](97 + ($_ -shr 4)); [char](97 + ($_ -band 15))})
if ($extensionId -cne 'mlpbfolfbhdcgikodafakfpgbcghgmgf') { throw 'Unexpected companion extension ID.' }
$json = @{
    name = $name
    description = 'Open Computer Use Chromium companion'
    path = $exe
    type = 'stdio'
    allowed_origins = @("chrome-extension://$extensionId/")
} | ConvertTo-Json
[IO.File]::WriteAllText($manifest, $json, [Text.UTF8Encoding]::new($false))
# Update the canonical Registry32 registration and any pre-existing Registry64
# entries after rechecking their identity. Do not create a new 64-bit entry.
foreach ($view in ('Registry32', 'Registry64')) {
    $base = [Microsoft.Win32.RegistryKey]::OpenBaseKey('CurrentUser', $view)
    try {
        foreach ($keyName in $keyNames) {
            $key = $base.OpenSubKey($keyName, $true)
            if ($null -eq $key) {
                if ($view -ne 'Registry32') { continue }
                $key = $base.CreateSubKey($keyName)
            }
            try {
                $value = $key.GetValue('')
                if ($null -ne $value -and -not (Test-AllowedRegistration $value)) {
                    throw "Conflicting Native Messaging registration in $view for $keyName."
                }
                $key.SetValue('', $manifest, [Microsoft.Win32.RegistryValueKind]::String)
            } finally { $key.Dispose() }
        }
    } finally { $base.Dispose() }
}
