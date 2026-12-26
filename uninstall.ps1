param(
    [switch]$RemoveState,
    [switch]$RemoveUserData,
    [switch]$RemoveShortcuts,
    [switch]$RemoveNativeHost,
    [switch]$RemoveDshConsent,
    [switch]$RemoveAll,
    [switch]$Force
)
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath $PSScriptRoot).ProviderPath
if ($RemoveAll) {
    $RemoveState = $true
    $RemoveUserData = $true
    $RemoveShortcuts = $true
    $RemoveNativeHost = $true
    $RemoveDshConsent = $true
}

$localAppData = [Environment]::GetFolderPath('LocalApplicationData')
$userDataDir = Join-Path $localAppData 'OpenComputerUse'
$listenPort = 8001
$endpointPath = '/mcp'
$endpointCandidates = @(
    (Join-Path $project 'mcp-endpoint.json'),
    (Join-Path $project 'src\open_computeruse\mcp-endpoint.json'),
    (Join-Path $userDataDir 'mcp-endpoint.json')
)
foreach ($endpointFile in $endpointCandidates) {
    if (-not (Test-Path -LiteralPath $endpointFile -PathType Leaf)) { continue }
    try {
        $ep = Get-Content -LiteralPath $endpointFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($ep.bind_port -and ([int]$ep.bind_port -gt 0)) { $listenPort = [int]$ep.bind_port }
        elseif ($ep.port -and ([int]$ep.port -gt 0)) { $listenPort = [int]$ep.port }
        if ($ep.path -is [string] -and $ep.path.Trim().Length -gt 0) { $endpointPath = $ep.path.Trim() }
        break
    } catch { }
}
if (Get-NetTCPConnection -State Listen -LocalPort $listenPort -ErrorAction SilentlyContinue) {
    throw "Stop the listener on port $listenPort ($endpointPath) before removal."
}

$relativeTargets = @('.venv', '.state/playwright')
if ($RemoveState) { $relativeTargets = @('.venv', '.state') }

$stateParent = Get-Item -LiteralPath (Join-Path $project '.state') -Force -ErrorAction SilentlyContinue
if ($stateParent -and $stateParent.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
    throw 'The state directory is redirected.'
}

$plan = New-Object System.Collections.Generic.List[string]
$prefix = $project.TrimEnd('\') + '\'
$safeRelPaths = New-Object System.Collections.Generic.List[string]
foreach ($relative in $relativeTargets) {
    $expected = [IO.Path]::GetFullPath((Join-Path $project $relative))
    if (-not (Test-Path -LiteralPath $expected)) { continue }
    $item = Get-Item -LiteralPath $expected -Force
    if (-not $item.FullName.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -or
        $item.FullName -ne $expected -or $item.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint) -or
        (Get-ChildItem -LiteralPath $item.FullName -Force -Recurse -Attributes ReparsePoint | Select-Object -First 1)) {
        throw "Unexpected removal target $relative"
    }
    $safeRelPaths.Add($item.FullName)
    $plan.Add("Directory: $($item.FullName)")
}

$userDataTargets = New-Object System.Collections.Generic.List[string]
if ($RemoveUserData) {
    foreach ($candidate in @($userDataDir, (Join-Path $localAppData 'OpenComputerUse-FullAccess'))) {
        if (-not (Test-Path -LiteralPath $candidate)) { continue }
        $item = Get-Item -LiteralPath $candidate -Force
        if ($item.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
            throw "Refusing redirected user data directory: $candidate"
        }
        $userDataTargets.Add($item.FullName)
        $plan.Add("User data: $($item.FullName)")
    }
    $cacheWarmMarker = Join-Path $localAppData 'uv\cache\.ocu-open-computeruse-warmup-v1'
    if (Test-Path -LiteralPath $cacheWarmMarker -PathType Leaf) {
        $userDataTargets.Add($cacheWarmMarker)
        $plan.Add("Warmup marker: $cacheWarmMarker")
    }
}

$shortcutTargets = New-Object System.Collections.Generic.List[string]
if ($RemoveShortcuts) {
    $folders = @(
        [Environment]::GetFolderPath('DesktopDirectory'),
        [Environment]::GetFolderPath('Programs')
    )
    $names = @('opencomputeruse.lnk', 'open-computer-use.lnk', 'Open Computer Use.lnk', 'Gemini MCP.lnk')
    foreach ($folder in $folders) {
        if ([string]::IsNullOrWhiteSpace($folder)) { continue }
        foreach ($name in $names) {
            $lnk = Join-Path $folder $name
            if (Test-Path -LiteralPath $lnk -PathType Leaf) {
                $shortcutTargets.Add($lnk)
                $plan.Add("Shortcut: $lnk")
            }
        }
    }
}

$nativeHostKeys = New-Object System.Collections.Generic.List[string]
if ($RemoveNativeHost) {
    $prefixes = @(
        'HKCU:\Software\Google\Chrome\NativeMessagingHosts',
        'HKCU:\Software\Microsoft\Edge\NativeMessagingHosts',
        'HKCU:\Software\WOW6432Node\Google\Chrome\NativeMessagingHosts',
        'HKCU:\Software\WOW6432Node\Microsoft\Edge\NativeMessagingHosts'
    )
    $hostNames = @(
        'com.gemini_mcp.tab_fixture',
        'com.open_computeruse.tab_bridge',
        'com.open_computeruse.tab_bridge_full'
    )
    foreach ($p in $prefixes) {
        foreach ($h in $hostNames) {
            $k = "$p\$h"
            if (Test-Path -LiteralPath $k) {
                $nativeHostKeys.Add($k)
                $plan.Add("Registry key: $k")
            }
        }
    }
}

$dshConsentKeys = New-Object System.Collections.Generic.List[string]
$dshConsentDirs = New-Object System.Collections.Generic.List[string]
if ($RemoveDshConsent) {
    $dshKey = 'HKCU:\Software\OpenComputerUse\DshHostConsent'
    if (Test-Path -LiteralPath $dshKey) {
        $dshConsentKeys.Add($dshKey)
        $plan.Add("Registry key: $dshKey")
    }
    $dshDir = Join-Path $userDataDir 'dsh-ocu-consent'
    if (Test-Path -LiteralPath $dshDir) {
        $dshDirItem = Get-Item -LiteralPath $dshDir -Force
        if (-not $dshDirItem.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
            $dshConsentDirs.Add($dshDirItem.FullName)
            $plan.Add("DSH consent dir: $($dshDirItem.FullName)")
        }
    }
}

if ($plan.Count -eq 0) {
    Write-Host 'Nothing to remove.'
    exit 0
}

Write-Host 'The following items will be removed:' -ForegroundColor Yellow
foreach ($entry in $plan) { Write-Host "  - $entry" }
if (-not $Force) {
    $answer = Read-Host 'Type YES to confirm removal'
    if ($answer -cne 'YES') {
        Write-Host 'Cancelled; nothing was deleted.'
        exit 0
    }
}

foreach ($dir in $safeRelPaths) { Remove-Item -LiteralPath $dir -Recurse -Force }
foreach ($p in $userDataTargets) {
    if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Recurse -Force }
}
foreach ($lnk in $shortcutTargets) {
    if (Test-Path -LiteralPath $lnk -PathType Leaf) { Remove-Item -LiteralPath $lnk -Force }
}
foreach ($k in $nativeHostKeys) {
    if (Test-Path -LiteralPath $k) { Remove-Item -LiteralPath $k -Recurse -Force }
}
foreach ($k in $dshConsentKeys) {
    if (Test-Path -LiteralPath $k) { Remove-Item -LiteralPath $k -Recurse -Force }
}
foreach ($d in $dshConsentDirs) {
    if (Test-Path -LiteralPath $d) { Remove-Item -LiteralPath $d -Recurse -Force }
}
Write-Host 'Cleanup complete.'
